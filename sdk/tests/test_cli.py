"""stick-sdk 命令行：各子命令的输出（人看的 / --json）与退出码。屏幕用替身（cli.SCREEN），设备用假设备（--url / --key），
selftest 的实跑用 test_selftest 的会动的假光标与合成事件源。不碰真设备、不动真光标。"""
import json
import runpy
import sys

import pytest

from stick.hidtl import OP_BTN_DOWN
from stick_sdk import cli, humanize
from stick_sdk import run as R
from stick_sdk import verify as V
from stick_sdk.compile import Caps
from stick_sdk.screen import Display, FakeBackend, Rect, Screen, WinInfo

from test_selftest import NOTEPAD, PRIMARY, SECOND, Source, local_session

PAINT = WinInfo(20, "无标题 - 画图", "MSPaintApp", "mspaint.exe", Rect(2000, 100, 2800, 700), Rect(2008, 150, 2792, 692))


@pytest.fixture
def backend(monkeypatch):
    b = FakeBackend(displays_=[Display(PRIMARY, True), Display(SECOND, False)], windows_=[NOTEPAD, PAINT],
                    foreground_=10, cursor_=(500, 500))
    monkeypatch.setattr(cli, "SCREEN", lambda: Screen(b))
    for k in ("STICK_DEVICE", "STICK_URL", "STICK_KEY"):
        monkeypatch.delenv(k, raising=False)
    return b


@pytest.fixture
def dev(fake, key):
    return ["--url", fake.url, "--key", key.hex()]


def call(capsys, *argv):
    code = cli.main(list(argv))
    out = capsys.readouterr()
    return code, out.out, out.err


def plan_file(tmp_path, d, name="p.json"):
    p = tmp_path / name
    p.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    return str(p)


TYPE_PLAN = {"plan": 1, "guard": {"foreground": {"class": "Notepad"}},
             "steps": [{"do": "click", "at": [500, 400]}, {"do": "type", "text": "hi"}]}


# ---- screen / windows ----
def test_screen(capsys, backend):
    code, out, _ = call(capsys, "screen")
    assert code == 0
    assert "显示器 2 台" in out and "主屏 [0, 0, 1920, 1080]" in out and "绝对指针覆盖" in out and "副屏" in out
    assert "前台：Notepad" in out and "光标：(500, 500)" in out
    code, out, _ = call(capsys, "screen", "--json")
    d = json.loads(out)
    assert code == 0 and d["ok"] and d["abs_area"] == [0, 0, 1920, 1080] and d["foreground"]["class"] == "Notepad"
    code, out, _ = call(capsys, "--json", "screen")                     # --json 写在前面也行
    assert json.loads(out)["cursor"] == [500, 500]


def test_windows(capsys, backend):
    code, out, _ = call(capsys, "windows")
    lines = out.strip().splitlines()
    assert code == 0 and len(lines) == 3
    assert lines[0].startswith("* 0xa  Notepad  notepad.exe  主屏") and "副屏" in lines[1] and "共 2 个" in lines[2]
    code, out, _ = call(capsys, "windows", "--class", "MSPaintApp", "--json")
    d = json.loads(out)
    assert [w["hwnd"] for w in d["windows"]] == [20] and d["windows"][0]["display"] == "secondary"
    _, out, _ = call(capsys, "windows", "--title", "记事本", "--match", "contains", "--json")
    assert [w["hwnd"] for w in json.loads(out)["windows"]] == [10]
    _, out, _ = call(capsys, "windows", "--title", "记事本", "--json")   # 默认 exact（同计划与 MCP）
    assert json.loads(out)["windows"] == []
    _, out, _ = call(capsys, "windows", "--limit", "1", "--json")
    d = json.loads(out)
    assert len(d["windows"]) == 1 and d["total"] == 2 and d["truncated"] is True
    _, out, _ = call(capsys, "windows", "--class", "Nope")
    assert "没有匹配的窗口" in out
    code, out, err = call(capsys, "windows", "--limit", "0")
    assert code == 1 and "bad_args" in err


# ---- preview ----
def test_preview(capsys, backend, tmp_path, fake, local_verify):
    """副屏一步（会话当作设备在本机）：预览里有同步点估计与闭环目标。"""
    f = plan_file(tmp_path, {**TYPE_PLAN, "steps": TYPE_PLAN["steps"] + [{"do": "move_to", "at": [2500, 500]}]})
    code, out, _ = call(capsys, "preview", f)
    assert code == 0, out
    assert "规划" in out and "段 0：步骤 1–" in out and "条记录" in out and "同步点" in out and "编译" in out
    assert "按住 ms" in out and "同步点 1 个" in out and "含闭环，估计" in out and "副屏闭环：第 3 步 → [2500, 500]" in out
    code, out, _ = call(capsys, "preview", f, "--json")
    d = json.loads(out)
    assert d["ok"] and d["dry_run"] and d["planned_ms"] > 0 and "compile_ms" in d and d["segments"][0]["records"] > 0
    assert fake.dev.timeline_recs() == []                               # 只编译


def test_preview_errors(capsys, backend, tmp_path):
    code, out, _ = call(capsys, "preview", plan_file(tmp_path, {"plan": 1, "steps": [{"do": "fly"}]}))
    assert code == 1 and "bad_plan" in out
    code, _, err = call(capsys, "preview", str(tmp_path / "missing.json"))
    assert code == 1 and "找不到计划文件" in err
    (tmp_path / "x.json").write_text("{坏", encoding="utf-8")
    code, out, _ = call(capsys, "--json", "preview", str(tmp_path / "x.json"))
    assert code == 1 and json.loads(out)["error"] == "bad_plan"


# ---- run ----
def test_run(capsys, backend, tmp_path, fake, dev):
    code, out, _ = call(capsys, "run", plan_file(tmp_path, TYPE_PLAN), *dev)
    assert code == 0, out
    assert out.startswith("完成：实际") and "光标停在" in out
    sim = humanize.simulate(fake.dev.timeline_recs())
    assert sim["text"] == "hi" and sim["clicks"] == [{"button": "left", "count": 1}]
    assert not fake.dev.armed


def test_run_json_and_args_first(capsys, backend, tmp_path, fake, dev):
    code, out, _ = call(capsys, *dev, "--json", "run", plan_file(tmp_path, TYPE_PLAN))
    d = json.loads(out)
    assert code == 0 and d["ok"] and d["segments"] and d["run"].startswith("r_")


def test_run_env_vars(capsys, backend, tmp_path, fake, key, monkeypatch):
    monkeypatch.setenv("STICK_URL", fake.url)
    monkeypatch.setenv("STICK_KEY", key.hex())
    code, out, _ = call(capsys, "run", plan_file(tmp_path, TYPE_PLAN))
    assert code == 0, out
    assert humanize.simulate(fake.dev.timeline_recs())["text"] == "hi"


def test_run_dry_run(capsys, backend, tmp_path, fake, dev):
    code, out, _ = call(capsys, "run", plan_file(tmp_path, TYPE_PLAN), "--dry-run", *dev)
    assert code == 0 and "规划" in out and "段 0" in out
    assert fake.dev.timeline_recs() == []


def test_run_failures(capsys, backend, tmp_path, fake, dev):
    bad_guard = {**TYPE_PLAN, "guard": {"foreground": {"class": "MSPaintApp"}}}
    code, out, _ = call(capsys, "run", plan_file(tmp_path, bad_guard), *dev)
    assert code == 1 and out.startswith("失败：guard_failed")
    assert not any(x.op == OP_BTN_DOWN for x in fake.dev.timeline_recs())
    code, out, _ = call(capsys, "run", plan_file(tmp_path, {"plan": 1, "steps": [{"do": "type", "text": "你好"}]}),
                        "--json", *dev)
    assert code == 1 and json.loads(out)["error"] == "bad_text"
    code, out, _ = call(capsys, "run", plan_file(tmp_path, {"plan": 1, "steps": [{"do": "move_to", "at": [9000, 1]}]}),
                        *dev)
    assert code == 1 and "unreachable_point" in out


def test_run_verify_skipped(capsys, backend, tmp_path, fake, dev):
    """替身屏幕 = 设备不在本机：照常执行，核对跳过，退出码 0。"""
    code, out, _ = call(capsys, "run", plan_file(tmp_path, TYPE_PLAN), "--verify", *dev)
    assert code == 0 and "核对：跳过" in out


@pytest.fixture
def local_verify(monkeypatch, fake):
    """run_plan 建的会话当作设备在本机，核对用合成事件源；drop["key"]=True 时丢一个键事件。"""
    drop = {"key": False}
    orig = R.connect

    def connect(*a, **kw):
        s = orig(*a, **kw)
        s.caps = Caps(s.caps.abs_area, True)
        s.recorder = lambda: V.Recorder(Source(fake.dev, drop["key"]), settle_s=0)
        return s
    monkeypatch.setattr(R, "connect", connect)
    return drop


def test_run_verify_ok_and_mismatch(capsys, backend, tmp_path, fake, dev, local_verify):
    plan = {"plan": 1, "keyset": "full", "steps": [{"do": "key", "keys": ["f13", "shift+f14"]}]}
    code, out, _ = call(capsys, "run", plan_file(tmp_path, plan), "--verify", *dev)
    assert code == 0 and "核对：一致" in out, out
    local_verify["key"] = True
    code, out, _ = call(capsys, "run", plan_file(tmp_path, plan), "--verify", *dev)
    assert code == 1 and "核对：不一致" in out, out                     # 执行成功但核对不一致也算失败
    code, out, _ = call(capsys, "run", plan_file(tmp_path, plan), "--verify", "--json", *dev)
    d = json.loads(out)
    assert code == 1 and d["ok"] is True and d["verify"]["ok"] is False


def test_example_script_uses_cli(capsys, backend, tmp_path, fake, dev, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["run_plan_file.py", plan_file(tmp_path, TYPE_PLAN), "--dry-run", *dev])
    with pytest.raises(SystemExit) as e:
        runpy.run_path(str(cli.Path(R.__file__).parent.parent / "examples" / "run_plan_file.py"), run_name="__main__")
    assert e.value.code == 0 and "规划" in capsys.readouterr().out
    assert fake.dev.timeline_recs() == []


# ---- selftest ----
@pytest.fixture
def selftest_session(monkeypatch, fake, client):
    made = []

    def make(a):
        made.append(a)
        return local_session(client, fake)
    monkeypatch.setattr(cli, "_session", make)
    return made


def test_selftest(capsys, selftest_session, fake):
    code, out, _ = call(capsys, "selftest")
    assert code == 0, out
    lines = out.strip().splitlines()
    assert "F13–F17" in lines[0] and "放回原处" in lines[0]
    for n in ("compile_examples", "human_repro", "screen", "verify_run", "gain"):
        assert any(l.strip().startswith("[通过] " + n) for l in lines), (n, out)
    assert lines[-1].startswith("通过：5 通过、0 失败、0 跳过")
    assert not fake.dev.armed


def test_selftest_json_no_pointer(capsys, selftest_session, fake):
    code, out, _ = call(capsys, "selftest", "--no-pointer", "--json")
    d = json.loads(out)                                                 # 只有一行 JSON，没有进度
    assert code == 0 and d["ok"] is True
    c = {x["name"]: x for x in d["checks"]}
    assert c["verify_run"]["ok"] is True and c["gain"]["ok"] is None
    assert not any(x.op == OP_BTN_DOWN for x in fake.dev.timeline_recs())


def test_selftest_failure_exit_code(capsys, monkeypatch, fake, client):
    monkeypatch.setattr(cli, "_session", lambda a: local_session(client, fake, drop_key=True))
    code, out, _ = call(capsys, "selftest", "--no-pointer")
    assert code == 1 and "[失败] verify_run" in out and "有失败项" in out


def test_selftest_skips_when_not_local(capsys, monkeypatch, backend, fake, dev):
    """设备参数传给会话；替身屏幕（不在本机）时实跑项跳过，退出码 0。"""
    code, out, _ = call(capsys, "selftest", *dev)
    assert code == 0, out
    assert "[跳过] verify_run" in out and "[跳过] gain" in out and "2 跳过" in out
    assert fake.dev.timeline_recs() == []


def test_gain(capsys, backend, monkeypatch):
    from stick_sdk import gainstore
    from stick_sdk.pointing import GainModel
    monkeypatch.setattr(gainstore, "_mouse", lambda: {"speed": 10, "accel": [6, 10, 1]})
    code, out, _ = call(capsys, "gain")
    assert code == 0 and "暂无存档" in out
    sig = gainstore.signature(Screen(backend))
    m = GainModel()
    m.gains[2] = 1.75
    gainstore.save(sig, m)
    gainstore.save({"displays": [[0, 0, 800, 600, True]], "mouse": None}, GainModel())
    code, out, _ = call(capsys, "gain")
    assert code == 0 and f"* {gainstore.key_of(sig)}" in out and "≤20 1.75" in out and "2 台显示器" in out
    code, out, _ = call(capsys, "--json", "gain")
    r = json.loads(out)
    assert r["current"] == gainstore.key_of(sig) and len(r["entries"]) == 2
    code, out, _ = call(capsys, "gain", "--reset", gainstore.key_of(sig))
    assert code == 0 and "已删除 1 条" in out
    code, out, _ = call(capsys, "gain", "--reset")
    assert "已删除 1 条" in out and gainstore.entries() == []


def test_run_sim(capsys, backend, tmp_path):
    """--sim：照替身屏幕的布局建替身执行，不要设备参数。"""
    p = plan_file(tmp_path, dict(TYPE_PLAN, steps=TYPE_PLAN["steps"] + [{"do": "key", "keys": "ctrl+s"}]))
    code, out, _ = call(capsys, "run", p, "--sim")
    assert code == 0 and "替身：光标停在 (500, 400)" in out and '打出："hi"' in out and "ctrl+s" in out
    code, out, _ = call(capsys, "--json", "run", p, "--sim")
    r = json.loads(out)
    assert r["ok"] and r["sim"]["text"] == "hi" and r["sim"]["clicks"][0]["at"] == [500, 400]
    bad = plan_file(tmp_path, dict(TYPE_PLAN, guard={"foreground": {"class": "MSPaintApp"}}), "bad.json")
    code, out, _ = call(capsys, "run", bad, "--sim")
    assert code == 1 and "guard_failed" in out + _


def test_show(capsys, backend, tmp_path):
    p = plan_file(tmp_path, TYPE_PLAN)
    code, out, _ = call(capsys, "show", p)
    html = tmp_path / "p.html"
    assert code == 0 and str(html.resolve()) in out and "<svg" in html.read_text(encoding="utf-8")
    code, out, _ = call(capsys, "--json", "show", p, "-o", str(tmp_path / "x" / "v.html"))
    assert json.loads(out)["ok"] and (tmp_path / "x" / "v.html").exists()
    bad = plan_file(tmp_path, {"plan": 1, "steps": [{"do": "nope"}]}, "bad.json")
    code, _, err = call(capsys, "show", bad)
    assert code == 1 and "bad_plan" in err
