"""stick macro ls / get / put / rm / select / run / stop 对假设备（宏播放器的最小模拟，不真的按键）。"""
import json

import pytest

from stick import macro, ops, webops
from stick.cli import main
from stick.client import StickError
from stick.paths import ROOT

FILL = {"name": "填单", "mode": "once", "author": "hand", "rev": 2,
        "steps": [{"tap": "A", "mods": ["ctrl"]}, {"repeat": 3, "steps": [{"tap": "TAB"}]}, {"text": "hi"}]}
OLD = {"v": 1, "name": "旧", "steps": [{"key": "ctrl+a"}, {"type": "hi"}]}      # 不认识的旧写法：拒收，不自动改
LOOP = {"mode": "loop", "steps": [{"tap": "F5"}, {"wait": [300, 800]}]}


def write(p, doc, pretty=True):
    p.write_text(json.dumps(doc, ensure_ascii=False, indent=2 if pretty else None), encoding="utf-8")
    return str(p)


@pytest.fixture
def player(fake, client):
    ops.push(client, str(ROOT / "apps" / "macro"), start=False)
    return fake


def test_put_get_ls(player, client, tmp_path):
    f = write(tmp_path / "填单.json", FILL)
    r = webops.macro_put(client, file=f)
    assert r["ok"] and r["rev"] == 3 and r["where"] == "fs" and r["path"] == "/data/macro/填单.json"
    assert r["steps"] == 4 and r["expanded"] == 5 and not r["replaced"] and r["local_rev"] == 3
    on_dev = json.loads(player.dev.files["/data/macro/填单.json"])
    assert on_dev == {**FILL, "rev": 3} and b"\n" not in player.dev.files["/data/macro/填单.json"]
    local = (tmp_path / "填单.json").read_text(encoding="utf-8")
    assert json.loads(local) == {**FILL, "rev": 3} and '"rev": 3' in local
    # 再 put 一次：照常，rev 4，只改 rev 那一处
    r = webops.macro_put(client, file=f)
    assert r["rev"] == 4
    assert (tmp_path / "填单.json").read_text(encoding="utf-8") == local.replace('"rev": 3', '"rev": 4')
    # 卡上一个，名字取文件名
    r = webops.macro_put(client, file=write(tmp_path / "刷新.json", LOOP), sd=True)
    assert r["where"] == "sd" and r["rev"] == 1 and player.dev.sd_files["/stick/data/macro/刷新.json"]
    player.dev.files["/data/macro/kv.json"] = b'{"cur":{"where":"sd","name":"\xe5\x88\xb7\xe6\x96\xb0"}}'
    player.dev.files["/data/macro/_current.json"] = b"{}"           # 坏的：退回 kv.json 里备份的 cur
    player.dev.files["/data/macro/notes.txt"] = b"x"
    ls = webops.macro_ls(client)
    assert [x["name"] for x in ls["fs"]] == ["填单"] and [x["name"] for x in ls["sd"]] == ["刷新"]
    assert ls["fs"][0]["rev"] == 4 and ls["fs"][0]["expanded"] == 5 and ls["sd"][0]["mode"] == "loop"
    assert ls["current"] == {"where": "sd", "name": "刷新", "kind": "keyboard", "from": "kv.json"} and ls["sd"][0]["current"]
    assert ls["player"] == {"installed": True, "running": False, "app": None, "state": "stopped"}
    g = webops.macro_get(client, "刷新", sd=True, out=str(tmp_path))
    assert g["doc"]["rev"] == 1 and g["saved"].endswith("刷新.json")
    assert json.loads((tmp_path / "刷新.json").read_text(encoding="utf-8"))["name"] == "刷新"
    assert "v" not in ls["sd"][0] and "note" not in g and "errors" not in g
    with pytest.raises(StickError) as e:
        webops.macro_get(client, "没有")
    assert e.value.code == "not_found"
    # 设备上留着旧写法的（老版本传的）：原样取回，带 errors（每处改法）；ls 标出有错
    player.dev.files["/data/macro/旧.json"] = json.dumps(OLD, ensure_ascii=False).encode()
    g = webops.macro_get(client, "旧")
    assert g["doc"] == OLD and g["errors"][0] == "v：宏 JSON 不带版本字段，删掉 v"
    assert 'steps[0]：没有 key 这种步骤，写 {"tap":"A","mods":["ctrl"]}' in g["errors"]
    it = next(x for x in webops.macro_ls(client)["fs"] if x["name"] == "旧")
    assert it["error"] == "v：宏 JSON 不带版本字段，删掉 v"


def test_sd_missing_card(player, client):
    player.dev.sd_present = False
    ls = webops.macro_ls(client)
    assert ls["sd"] is None and "no_card" in ls["sd_error"] and ls["fs"] == []


def test_put_conflict_and_force(player, client, tmp_path):
    f = write(tmp_path / "a.json", {**FILL, "name": "a", "rev": 5})
    webops.macro_put(client, file=f, write_back=False)               # 设备上 rev 6，本地还是 5
    with pytest.raises(StickError) as e:
        webops.macro_put(client, file=f)
    assert e.value.code == "conflict" and e.value.data["remote_rev"] == 6 and e.value.data["local_rev"] == 5
    r = webops.macro_put(client, file=f, force=True)
    assert r["rev"] == 7 and r["replaced"]
    # doc 直接给（MCP 用）：不写回
    r = webops.macro_put(client, doc={"steps": [{"tap": "A"}]}, name="b")
    assert r["rev"] == 1 and "local_rev" not in r


def test_put_rejects_bad(player, client, tmp_path):
    bad = {"steps": [{"tap": "A"}, {"repeat": 2, "steps": [{"tap": "F25"}, {"text": "中文"}]}]}
    with pytest.raises(StickError) as e:
        webops.macro_put(client, file=write(tmp_path / "x.json", bad))
    assert e.value.code == "bad_macro" and e.value.data["errors"][0].startswith("steps[1].steps[0]：未知键名 F25")
    assert len(e.value.data["errors"]) == 2
    with pytest.raises(StickError) as e:                       # 旧写法：拒收，错误里给出改法
        webops.macro_put(client, file=write(tmp_path / "旧.json", OLD))
    assert e.value.code == "bad_macro" and e.value.message.startswith("v：宏 JSON 不带版本字段，删掉 v；")
    assert json.loads((tmp_path / "旧.json").read_text(encoding="utf-8")) == OLD          # 本地文件不动
    with pytest.raises(StickError) as e:
        webops.macro_put(client, doc={"steps": [{"tap": "A"}]}, name="kv")
    assert e.value.code == "bad_name"
    with pytest.raises(StickError) as e:
        webops.macro_put(client, doc={"name": "_current", "steps": [{"tap": "A"}]})
    assert e.value.code == "bad_name" and "_ 开头" in e.value.message
    (tmp_path / "y.json").write_text("{", encoding="utf-8")
    with pytest.raises(StickError) as e:
        webops.macro_put(client, file=str(tmp_path / "y.json"))
    assert e.value.code == "bad_macro"
    assert not any(k.startswith("/data/macro/") for k in player.dev.files)


def test_select_run_stop(player, client, tmp_path):
    webops.macro_put(client, file=write(tmp_path / "填单.json", FILL))
    webops.macro_put(client, file=write(tmp_path / "刷新.json", LOOP), sd=True)
    r = webops.macro_select(client, "刷新", sd=True)                # 播放器没在跑：先启动
    assert r["ok"] and r["confirmed"] and r["player_started"] and r["event"]["name"] == "刷新"
    assert json.loads(player.dev.files["/data/macro/_current.json"]) == {
        "where": "sd", "name": "刷新", "kind": "keyboard", "slots": {"keyboard": {"where": "sd", "name": "刷新"}}}
    assert webops.macro_ls(client)["current"]["from"] == "_current.json"
    mon = client.monitor()
    assert mon["owner"] == "app" and mon["status"]["source"] == "TF 卡" and mon["status"]["mode"] == "LOOP"
    r = webops.macro_run(client)
    assert r["event"]["name"] == "刷新" and r["event"]["mode"] == "loop" and not r["trial"]
    assert "player_started" not in r and client.monitor()["status"]["state"] == "running"
    assert webops.macro_ls(client)["player"]["monitor"]["state"] == "running"
    assert webops.macro_run(client)["event"]["already"] is True
    s = webops.macro_stop(client)
    assert s["was_running"] and s["event"]["why"] == "host" and client.monitor()["status"]["state"] == "stopped"
    assert webops.macro_stop(client)["was_running"] is False
    # 试跑：不改当前宏，loop 的也按 once
    r = webops.macro_run(client, "填单")
    assert r["trial"] and r["event"]["trial"] and r["event"]["mode"] == "once" and r["event"]["total"] == 5
    player.dev.macro_finish()
    assert json.loads(player.dev.files["/data/macro/_current.json"])["name"] == "刷新"
    assert player.dev.messages[-1] == {"cmd": "run", "name": "填单", "where": "fs"}
    with pytest.raises(StickError) as e:
        webops.macro_select(client, "没有")
    assert e.value.code == "macro_error" and "读不到" in e.value.message
    with pytest.raises(StickError) as e:
        webops.macro_run(client, sd=True)
    assert e.value.code == "bad_args"
    # 播放器停了：stop 什么都不做
    ops.stop(client)
    assert webops.macro_stop(client) == {"ok": True, "running": False, "was_running": False,
                                         "note": "宏播放器没在跑，也就没有宏在跑"}


def test_put_reloads_current(player, client, tmp_path):
    f = write(tmp_path / "填单.json", FILL)
    webops.macro_put(client, file=f)
    webops.macro_select(client, "填单")
    r = webops.macro_put(client, file=f)
    assert r["reloaded"] is True and player.dev.messages[-1] == {"cmd": "reload"}
    webops.macro_run(client)
    r = webops.macro_put(client, file=f)
    assert "reloaded" not in r and "正在跑" in r["note"]


def test_rm(player, client, tmp_path):
    webops.macro_put(client, file=write(tmp_path / "a.json", {**FILL, "name": "a"}))
    webops.macro_select(client, "a")
    r = webops.macro_rm(client, "a")
    assert r["ok"] and "当前宏" in r["note"] and "/data/macro/a.json" not in player.dev.files
    with pytest.raises(StickError) as e:
        webops.macro_rm(client, "a")
    assert e.value.code == "not_found"


def test_no_player(fake, client):
    with pytest.raises(StickError) as e:
        webops.macro_select(client, "a")
    assert e.value.code == "no_player" and "stick push apps/macro" in e.value.message


def test_player_replaces_other_app(player, client, tmp_path):
    ops.push(client, str(ROOT / "apps" / "hello"))
    webops.macro_put(client, file=write(tmp_path / "a.json", {**FILL, "name": "a"}))
    r = webops.macro_select(client, "a")
    assert r["stopped_app"] == "hello" and client.apps()["running"] == "macro"


def test_cli(player, key, tmp_path, capsys):
    base = ["--url", player.url, "--key", key.hex()]
    f = write(tmp_path / "填单.json", FILL)
    assert main(base + ["macro", "put", f]) == 0
    out = capsys.readouterr().out
    assert out.startswith("已上传 填单")
    assert main(base + ["macro", "put", f, "--sd", "--name", "卡上"]) == 0
    capsys.readouterr()
    assert main(base + ["macro", "select", "填单"]) == 0
    assert "先启动了宏播放器" in capsys.readouterr().out
    assert main(base + ["macro", "ls"]) == 0
    out = capsys.readouterr().out
    assert "● 填单" in out and "卡上" in out and "播放器 就绪" in out
    assert main(base + ["macro", "run"]) == 0
    assert "开始跑 填单" in capsys.readouterr().out
    assert main(base + ["macro", "stop"]) == 0
    assert "已停" in capsys.readouterr().out
    assert main(base + ["--json", "macro", "get", "卡上", "--sd"]) == 0
    assert json.loads(capsys.readouterr().out)["doc"]["name"] == "卡上"
    assert main(base + ["macro", "rm", "卡上", "--sd"]) == 0
    capsys.readouterr()
    assert main(base + ["macro", "put", str(tmp_path / "none.json")]) == 1


def test_mcp(player, key, tmp_path):
    from test_mcp import _json, _run

    dev = {"url": player.url, "key": key.hex()}
    res = _run(lambda c: c.call_tool("stick_macro_put", {"doc": FILL, **dev}))
    assert not res.is_error and _json(res)["rev"] == 3
    assert json.loads(player.dev.files["/data/macro/填单.json"]) == {**FILL, "rev": 3}
    res = _run(lambda c: c.call_tool("stick_macro_put", {"doc": OLD, "name": "x", **dev}))
    assert res.is_error and _json(res)["error"] == "bad_macro" and "删掉 v" in _json(res)["errors"][0]
    res = _run(lambda c: c.call_tool("stick_macro_put", {"doc": {"steps": [{"media": "mute"}]}, "name": "y",
                                                         **dev}))
    assert not res.is_error
    res = _run(lambda c: c.call_tool("stick_macro_ls", dev))
    assert "填单" in [x["name"] for x in _json(res)["fs"]]
    res = _run(lambda c: c.call_tool("stick_macro_select", {"name": "填单", **dev}))
    assert _json(res)["confirmed"]
    res = _run(lambda c: c.call_tool("stick_macro_run", {"name": "填单", **dev}))
    assert _json(res)["trial"]
    res = _run(lambda c: c.call_tool("stick_macro_stop", dev))
    assert _json(res)["ok"]
    res = _run(lambda c: c.call_tool("stick_macro_get", {"name": "填单", **dev}))
    assert _json(res)["doc"]["rev"] == 3
    res = _run(lambda c: c.call_tool("stick_macro_rm", {"name": "填单", **dev}))
    assert _json(res)["ok"]
    assert macro.APP_ID == "macro"


def test_current_macro_follows_usb_mode(player, client):
    # 两种模式各记各的当前宏：手柄模式下的当前宏是手柄宏，键盘宏那个留着，切回去还是它
    c, dev = client, player.dev
    webops.macro_put(c, doc={"name": "保存", "steps": [{"tap": "S", "mods": ["ctrl"]}]})
    webops.macro_put(c, doc={"name": "连招", "kind": "gamepad", "steps": [{"btn": "a"}]})
    webops.macro_select(c, "保存")
    with pytest.raises(StickError) as ei:
        webops.macro_select(c, "连招")                          # 手柄宏不能当键盘鼠标模式的当前宏
    assert "手柄宏" in ei.value.message
    assert webops.macro_current(c)["name"] == "保存"
    dev.usb_mode = dev.usb_nvs = "xinput"                   # 切到手柄模式：播放器重启
    dev.macro_boot()
    cur = webops.macro_current(c)
    assert (cur["name"], cur["kind"]) == ("连招", "gamepad")
    assert webops.macro_current(c, "keyboard")["name"] == "保存"   # 另一种记着的还查得到
    ls = webops.macro_ls(c)
    assert ls["current"]["name"] == "连招" and [m["name"] for m in ls["fs"]] == ["连招"]
    dev.usb_mode = dev.usb_nvs = "hid"
    dev.macro_boot()
    assert webops.macro_current(c)["name"] == "保存"
