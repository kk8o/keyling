"""硬件层体检（stick.selftest）、selftest / drill 命令与 MCP 工具。

Raw Input 与光标都用替身（Bus 把假设备执行的记录变成 Raw Input 事件，时刻取规划时刻），不动真光标、不碰真设备。
"""
import asyncio
import json
import sys
import time
import types

import pytest
from mcp import Client as McpClient

from stick import cli, hidtl, ops, rawinput, selftest
from stick.client import StickError
from stick.hidtl import OP_ABS_X, OP_KEY_DOWN, OP_KEY_UP, OP_MOVE, OP_MOVETO
from stick.mcp_server import mcp

NAME_OF = {v: k for k, v in hidtl.KEYS.items()}
DEV_NAME = r"\\?\HID#VID_303A&PID_82F0&Col01#x"


# ==== 替身 ====
class FakeListener:
    def __init__(self, bus):
        self.bus = bus
        self.events = []
        self.devices = {DEV_NAME}
        self.other = 0

    def __enter__(self):
        self.bus.listeners.append(self)
        return self

    def __exit__(self, *a):
        self.bus.listeners.remove(self)

    def snapshot(self):
        return list(self.events)


class Bus:
    """接在假设备上：执行的记录 → Raw Input 事件（键用 F13–F24 的虚拟键码与扫描码）、绝对指针 → 光标位置。"""

    def __init__(self, dev, screen=(1920, 1080), cursor=(100, 200)):
        self.dev = dev
        self.listeners = []
        self.screen = screen
        self.cursor = list(cursor)
        self.offset = 0          # 绝对指针落点偏几个像素（测误差判断）
        self.abs_x = 0
        apply0, release0 = dev._hid_apply, dev.hid_release

        def apply(r):
            self._rec(r, self._when(r))
            apply0(r)

        def release():
            t = time.time()
            for k in list(dev.held_keys):
                self._key(k, True, t)
            release0()

        dev._hid_apply = apply
        dev.hid_release = release

    def _when(self, r) -> float:
        q = self.dev._hid_q
        if q and q[0]["done"] < len(q[0]["recs"]) and q[0]["recs"][q[0]["done"]] is r:
            return q[0]["times"][q[0]["done"]]
        return time.time()

    def _emit(self, e: dict) -> None:
        for lis in list(self.listeners):
            lis.events.append(e)

    def _key(self, code: int, up: bool, t: float) -> None:
        name = NAME_OF.get(code, "")
        self._emit({"t": t, "kind": "key", "vkey": rawinput.VK.get(name, 0), "make": rawinput.SCAN.get(name, code),
                    "up": up})

    def _rec(self, r, t: float) -> None:
        held = self.dev.held_keys
        if r.op == OP_KEY_DOWN:
            self._key(r.a, False, t)
        elif r.op == OP_KEY_UP:
            for k in (list(held) if r.a == 0 else [r.a] if r.a in held else []):
                self._key(k, True, t)
        elif r.op == OP_MOVE:
            self._emit({"t": t, "kind": "mouse", "dx": r.b, "dy": r.c, "abs": False, "buttons": 0})
        elif r.op == OP_ABS_X:
            self.abs_x = r.a | r.b << 8
        elif r.op == OP_MOVETO:
            y = r.a | r.b << 8
            w, h = self.screen
            self.cursor = [round(self.abs_x * (w - 1) / hidtl.ABS_MAX) + self.offset, round(y * (h - 1) / hidtl.ABS_MAX)]
            self._emit({"t": t, "kind": "mouse", "dx": self.abs_x * 2, "dy": y * 2, "abs": True, "buttons": 0})


class FakeIO:
    def __init__(self, bus=None, raw=None, ptr=None):
        self.bus = bus
        self.raw = raw
        self.ptr = ptr
        self.set_calls = []

    def rawinput_missing(self):
        return self.raw

    def pointer_missing(self):
        return self.ptr

    def listener(self):
        return FakeListener(self.bus)

    def dpi_aware(self):
        import contextlib
        return contextlib.nullcontext()

    def screen(self):
        return self.bus.screen

    def cursor(self):
        return tuple(self.bus.cursor)

    def set_cursor(self, x, y):
        self.set_calls.append((x, y))
        self.bus.cursor = [x, y]


@pytest.fixture
def rig(fake, client, monkeypatch):
    fake.dev.hid_speed = 1.0
    bus = Bus(fake.dev)
    io = FakeIO(bus)
    monkeypatch.setattr(rawinput, "Listener", lambda: FakeListener(bus))   # ops.hid_check 用
    monkeypatch.setattr(rawinput, "require_windows", lambda: None)
    monkeypatch.setattr(selftest, "default_io", lambda: io)
    monkeypatch.setattr(selftest, "TIMING_TAPS", 8)
    monkeypatch.setattr(selftest, "LAT_N", 10)
    monkeypatch.setattr(selftest, "MEM_SETTLE_S", 0)
    monkeypatch.setattr(selftest, "ESTOP_WATCH_S", 0.4)
    return types.SimpleNamespace(bus=bus, io=io, dev=fake.dev, c=client, fake=fake)


def _hid_posts(dev) -> list[str]:
    return [r.split("?")[0] for r in dev.requests if r.startswith("POST /v1/hid")]


def _by(r: dict) -> dict:
    return {ch["name"]: ch for ch in r["checks"]}


# ==== 整套（假设备） ====
def test_full_run_passes(rig):
    msgs = []
    r = selftest.run(rig.c, progress=msgs.append)
    assert [ch["name"] for ch in r["checks"]] == list(selftest.NAMES)
    assert r["ok"], [(ch["name"], ch["detail"]) for ch in r["checks"] if not ch["ok"]]
    assert r["build"] == "a0a0a0a000000001" and r["disarmed"] and r["failed"] == [] and r["skipped"] == []
    for ch in r["checks"]:
        assert set(ch) >= {"name", "ok", "value", "detail", "ms", "limit"} and ch["ok"] is True
        assert ch["value"] and ch["limit"]
    by = _by(r)
    assert by["timing"]["data"]["frames"] == 16 and by["timing"]["data"]["err_median_ms"] < 0.5
    assert 1.8 <= by["lease"]["data"]["release_s"] <= 3.5 and by["lease"]["data"]["why"] == "lease"
    assert by["estop"]["data"]["before"] > 3 and by["estop"]["data"]["after"] == 0
    assert len(by["pointer"]["data"]["points"]) == 5            # 4 点 + 回原处
    assert rig.io.set_calls[-1] == (100, 200) and rig.bus.cursor == [100, 200]
    assert "end_free" in by["memory"]["data"]
    assert _hid_posts(rig.dev)[-1] == "POST /v1/hid/disarm"      # 结束时一定 disarm
    assert not rig.dev.armed and rig.dev.held_keys == []
    assert any(m.startswith("estop") for m in msgs) and msgs[-1].startswith("memory")
    # 只发 F13–F24 与绝对指针（不点击）
    for x in rig.dev.hid_timeline:
        rec = x["record"]
        if rec["op"] in ("key_down", "key_up"):
            assert NAME_OF[rec["a"]] in rawinput.TEST_KEYS
        assert rec["op"] not in ("btn_down", "btn_up")


def test_quick_runs_four(rig):
    r = selftest.run(rig.c, quick=True)
    assert [ch["name"] for ch in r["checks"]] == list(selftest.QUICK) and r["ok"]
    assert not any(x["record"]["op"] == "moveto" for x in rig.dev.hid_timeline)


def test_no_rawinput_skips(rig):
    io = FakeIO(rig.bus, raw="不是 Windows，没有 Raw Input")
    r = selftest.run(rig.c, io=io)
    by = _by(r)
    for n in selftest.RAW_CHECKS:
        assert by[n]["ok"] is None and "Windows" in by[n]["detail"], n
    assert r["ok"] and set(r["skipped"]) == set(selftest.RAW_CHECKS)
    assert rig.dev.hid_timeline == [] and rig.dev.hid_log == []    # 没按任何键
    assert io.set_calls == []


def test_no_pointer_skips(rig):
    x = selftest._Ctx(rig.c, rig.io, pointer=False)
    r, _ = selftest._one("pointer", selftest._pointer, x)
    assert r["ok"] is None and r["detail"] == "--no-pointer" and rig.io.set_calls == []


def test_not_mounted_fails(rig):
    rig.dev.usb_plugged = False
    r = selftest.run(rig.c, quick=True)
    assert not r["ok"] and r["failed"] == ["hid_loop"] and "枚举" in _by(r)["hid_loop"]["detail"]


def test_failure_does_not_stop_and_disarms(rig, monkeypatch):
    def boom(*a, **k):
        raise StickError("hid_stopped", "测试")
    monkeypatch.setattr(ops, "hid_play", boom)
    r = selftest.run(rig.c)
    assert [ch["name"] for ch in r["checks"]] == list(selftest.NAMES)
    assert set(r["failed"]) == {"timing", "pointer", "lease", "estop"}
    assert all(ch["ok"] for ch in r["checks"] if ch["name"] not in r["failed"])
    assert "hid_stopped" in _by(r)["estop"]["detail"]
    assert rig.io.set_calls[-1] == (100, 200)                    # 光标照样放回
    assert _hid_posts(rig.dev)[-1] == "POST /v1/hid/disarm" and r["disarmed"]


def test_interrupt_still_disarms(rig, monkeypatch):
    def stop(*a, **k):
        rig.c.hid_arm(30)
        raise KeyboardInterrupt
    monkeypatch.setattr(ops, "hid_check", stop)
    with pytest.raises(KeyboardInterrupt):
        selftest.run(rig.c, quick=True)
    assert _hid_posts(rig.dev)[-1] == "POST /v1/hid/disarm" and not rig.dev.armed


# ==== 单项（假设备） ====
def test_pointer_error_detected_and_restored(rig):
    rig.bus.offset = 3
    r, _ = selftest._one("pointer", selftest._pointer, selftest._Ctx(rig.c, rig.io, True))
    assert r["ok"] is False and "最大误差 3 px" in r["value"] and "到了" in r["detail"]
    assert rig.io.set_calls[-1] == (100, 200)


def test_pointer_origin_off_primary(rig):
    rig.bus.cursor = [-500, 300]                                  # 副屏
    r, _ = selftest._one("pointer", selftest._pointer, selftest._Ctx(rig.c, rig.io, True))
    assert r["ok"] and len(r["data"]["points"]) == 4 and "不在主屏" in r["detail"]
    assert rig.io.set_calls[-1] == (-500, 300)
    pts = [tuple(p["want"]) for p in r["data"]["points"]]
    assert pts == [(384, 216), (1535, 216), (1535, 863), (384, 863)]


def test_lease_not_released_fails(rig, monkeypatch):
    monkeypatch.setattr(rig.dev, "hid_lease_expire", lambda: None)   # 模拟租约到期不松手的固件
    r, _ = selftest._one("lease", selftest._lease, selftest._Ctx(rig.c, rig.io, True))
    assert r["ok"] is False
    assert "why" in r["detail"] and ("没松开" in r["detail"] or "不在" in r["detail"])
    assert rig.dev.held_keys == []                                # 结尾 disarm 松开了


def test_estop_late_keys_fail(rig, monkeypatch):
    orig = rig.dev.hid_stop

    def stop_late(why):        # 模拟急停没清队列：之后还在发 F14
        if why == "host" and rig.dev._hid_q:
            rig.dev.hid_stop = orig
            return
        orig(why)
    monkeypatch.setattr(rig.dev, "hid_stop", stop_late)
    r, _ = selftest._one("estop", selftest._estop, selftest._Ctx(rig.c, rig.io, True))
    assert r["ok"] is False and r["data"]["after"] > 0 and "之后又收到" in r["detail"]


# ==== 时间线分析（纯函数） ====
def _events_for(recs, stretch=1.0, jitter=None, t0=1000.0):
    sched = hidtl.schedule_ms(recs)
    out = []
    for i, (r, ms) in enumerate(zip(recs, sched)):
        name = NAME_OF[r.a]
        t = t0 + ms * stretch / 1000 + (jitter(i) if jitter else 0) / 1000
        out.append({"t": t, "kind": "key", "vkey": rawinput.VK[name], "make": rawinput.SCAN[name],
                    "up": r.op == OP_KEY_UP})
    return out


def test_timing_plan_fixed():
    recs = selftest.timing_plan()
    assert recs == selftest.timing_plan() and len(recs) == 2 * selftest.TIMING_TAPS
    assert {NAME_OF[r.a] for r in recs} == set(rawinput.TEST_KEYS)
    downs, ups = recs[0::2], recs[1::2]
    assert downs[0].dt == 0 and all(60 <= r.dt <= 250 for r in downs[1:]) and all(r.op == OP_KEY_DOWN for r in downs)
    assert all(50 <= r.dt <= 120 for r in ups) and all(r.op == OP_KEY_UP for r in ups)
    assert len({r.dt for r in downs[1:]}) > 10                     # 间隔真的在变
    assert selftest.timing_plan(seed=1) != recs


def test_analyze_timing_perfect_and_mouse_ignored():
    recs = selftest.timing_plan()
    evs = _events_for(recs)
    evs.insert(3, {"t": 0, "kind": "mouse", "dx": 1, "dy": 0, "abs": False, "buttons": 0})
    a = selftest.analyze_timing(recs, evs)
    assert a["ok"] and a["err_median_ms"] == 0 and a["drift_ms"] == 0 and a["frames"] == 80


def test_analyze_timing_jitter_fails():
    recs = selftest.timing_plan()
    a = selftest.analyze_timing(recs, _events_for(recs, jitter=lambda i: 4 if i % 2 else 0))
    assert not a["ok"] and "中位" in a["reason"] and abs(a["drift_ms"]) < 10
    a = selftest.analyze_timing(recs, _events_for(recs, jitter=lambda i: 1.0 if i % 2 else 0))
    assert a["ok"]                                                  # 1 ms 抖动在阈值内


def test_analyze_timing_drift_fails():
    recs = selftest.timing_plan()
    a = selftest.analyze_timing(recs, _events_for(recs, stretch=1.003))   # 约 10 秒慢 3‰ ≈ 29 ms
    assert not a["ok"] and "漂移" in a["reason"] and a["err_median_ms"] < 2


def test_analyze_timing_missing_frame():
    recs = selftest.timing_plan()
    evs = _events_for(recs)
    del evs[10]
    a = selftest.analyze_timing(recs, evs)
    assert not a["ok"] and "帧对不上" in a["reason"] and "第 11 帧" in a["reason"]
    a = selftest.analyze_timing(recs, _events_for(recs)[:-1])
    assert not a["ok"] and "79 / 规划 80" in a["reason"]


# ==== info / latency / memory（替身客户端） ====
class Stub:
    def __init__(self, heaps=((60_000, 35_000),), mode="kernel", crash=False, status_fail=(), info_error=None):
        self.heaps = list(heaps)
        self.mode = mode
        self.crash = crash
        self.status_fail = list(status_fail)
        self.info_error = info_error
        self.calls = []

    def info(self):
        self.calls.append("info")
        if self.info_error:
            raise StickError(self.info_error, "连不上")
        free, low = self.heaps.pop(0) if len(self.heaps) > 1 else self.heaps[0]
        return {"ok": True, "id": "stick-x", "mode": self.mode, "uptime_ms": 3_725_000,
                "fw": {"build": "b1be0e87", "version": "0.1.0"}, "wifi": {"rssi": -72},
                "heap": {"internal_free": free, "internal_min": low},
                "crash": {"present": True, "build": "ede0f027", "task": "button", "pc": "0x4200"} if self.crash
                else {"present": False}}

    def status(self):
        self.calls.append("status")
        if self.status_fail:
            code = self.status_fail.pop(0)
            if code:
                raise StickError(code, "x")
        return {"ok": True, "active": []}

    def hid(self):
        return {"usb": "hid", "mounted": True}

    def hid_disarm(self):
        self.calls.append("disarm")
        if self.info_error:
            raise StickError(self.info_error, "连不上")
        return {"ok": True}


NO_RAW = FakeIO(raw="不是 Windows，没有 Raw Input")


@pytest.fixture
def fast(monkeypatch):
    monkeypatch.setattr(selftest, "MEM_SETTLE_S", 0)


def test_stub_quick_ok(fast):
    s = Stub()
    r = selftest.run(s, quick=True, io=NO_RAW)
    by = _by(r)
    assert r["ok"] and by["hid_loop"]["ok"] is None and r["build"] == "b1be0e87"
    assert by["info"]["value"] == "构建 b1be0e87 · 运行 1:02:05 · RSSI -72 dBm"
    assert by["latency"]["data"]["n"] == selftest.LAT_N and s.calls.count("status") == selftest.LAT_N
    assert "中位 ≤ 60 ms" in by["latency"]["limit"] and "p95 ≤ 150 ms" in by["latency"]["limit"]
    assert by["memory"]["value"].startswith("可用 59 KB / 最低 34 KB / 结束 59 KB")
    assert "≥ 40 KB" in by["memory"]["limit"] and "≥ 25 KB" in by["memory"]["limit"]
    assert s.calls[-2:] == ["disarm", "info"] and s.calls.count("info") == 2   # disarm 后再查一次内存


def test_stub_crash_and_rescue_fail(fast):
    r = selftest.run(Stub(mode="rescue", crash=True), quick=True, io=NO_RAW)
    d = _by(r)["info"]
    assert not r["ok"] and r["failed"] == ["info"] and "rescue" in d["detail"] and "崩溃转储" in d["detail"]
    assert [ch["name"] for ch in r["checks"]] == list(selftest.QUICK)        # 后面照跑


def test_stub_memory_thresholds(fast):
    r = selftest.run(Stub(heaps=[(30_000, 20_000)]), quick=True, io=NO_RAW)
    d = _by(r)["memory"]
    assert d["ok"] is False and "可用 29 KB < 40 KB" in d["detail"] and "最低 20 KB < 25 KB" in d["detail"]
    r = selftest.run(Stub(heaps=[(60_000, 35_000), (54_000, 35_000)]), quick=True, io=NO_RAW)
    d = _by(r)["memory"]
    assert d["ok"] is False and "泄漏" in d["detail"] and d["data"]["drop"] == 6000
    r = selftest.run(Stub(heaps=[(60_000, 35_000), (57_000, 35_000)]), quick=True, io=NO_RAW)
    assert _by(r)["memory"]["ok"] is True                                    # 少 3 KB 不算


def test_stub_latency_failures(fast, monkeypatch):
    r = selftest.run(Stub(status_fail=["bad_nonce", None, "bad_nonce"]), quick=True, io=NO_RAW)
    d = _by(r)["latency"]
    assert d["ok"] is False and "失败 2 次（bad_nonce）" in d["detail"] and d["value"].endswith("失败 2")
    monkeypatch.setattr(selftest, "LAT_MEDIAN_MS", -1)
    d = _by(selftest.run(Stub(), quick=True, io=NO_RAW))["latency"]
    assert d["ok"] is False and "中位" in d["detail"]


def test_stub_unreachable_stops(fast):
    s = Stub(info_error="unreachable")
    r = selftest.run(s, io=NO_RAW)
    assert not r["ok"] and r["failed"] == ["info"] and not r["disarmed"] and "disarm" in s.calls
    assert all(ch["ok"] is None and "没跑" in ch["detail"] for ch in r["checks"][1:])
    assert "status" not in s.calls


# ==== 命令行 ====
def test_cli_table_and_exit_code(rig, key, capsys):
    base = ["--url", rig.fake.url, "--key", key.hex()]
    assert cli.main(base + ["selftest", "--quick"]) == 0
    cap = capsys.readouterr()
    lines = cap.out.strip().splitlines()
    assert lines[0].split() == ["项目", "结果", "实测值", "阈值"]
    rows = lines[1:1 + len(selftest.QUICK)]
    assert [r.split()[0] for r in rows] == list(selftest.QUICK)
    cols = [cli._width(r[:r.index(m)]) for r, m in zip(lines[:5], ["结果", "✓", "✓", "✓", "✓"])]
    assert len(set(cols)) == 1                                   # 结果一列对齐（按显示宽度）
    assert lines[-1].startswith("体检通过：4 项通过") and "a0a0a0a000000001" in lines[-1]
    assert "latency" in cap.err                                   # 进度打在 stderr


def test_cli_json_and_failure(rig, key, capsys, monkeypatch):
    monkeypatch.setattr(selftest, "LAT_MEDIAN_MS", -1)
    base = ["--url", rig.fake.url, "--key", key.hex()]
    assert cli.main(base + ["selftest", "--quick", "--json"]) == 1   # --json 也可写在命令后
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is False and out["failed"] == ["latency"] and len(out["checks"]) == 4
    assert cli.main(base + ["selftest", "--quick"]) == 1
    text = capsys.readouterr().out
    assert "✗" in text and "体检不通过：3 项通过，1 项失败（latency）" in text and "  latency：中位" in text


def test_h_selftest_skip_marks():
    r = {"ok": True, "build": "b", "elapsed_ms": 1500, "passed": 1, "failed": [], "skipped": ["timing"],
         "checks": [{"name": "info", "ok": True, "value": "构建 b", "limit": "能连", "detail": ""},
                    {"name": "timing", "ok": None, "value": "", "limit": "", "detail": "不是 Windows"}]}
    text = cli.h_selftest(r)
    assert "跳过" in text and "  timing：不是 Windows" in text and text.endswith("1 项通过，1 项跳过（构建 b，用时 1.5 秒）")


@pytest.fixture
def drills_stub(monkeypatch):
    calls = []
    mod = types.ModuleType("stick.drills")
    mod.NAMES = ["lease_kill", "estop_storm"]

    def run(c, name, minutes=None, lease=None, progress=None):
        calls.append({"name": name, "minutes": minutes, "lease": lease, "progress": progress is not None})
        if name not in mod.NAMES:
            raise StickError("bad_args", name)
        return {"ok": True, "name": name, "detail": "松开 1 次", "observed": {"release_s": 2.01}}
    mod.run = run
    monkeypatch.setitem(sys.modules, "stick.drills", mod)
    return calls


def test_cli_drill(fake, key, capsys, drills_stub):
    base = ["--url", fake.url, "--key", key.hex()]
    assert cli.main(base + ["drill", "lease_kill", "--minutes", "2", "--lease", "5", "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] and out["name"] == "lease_kill"
    assert drills_stub == [{"name": "lease_kill", "minutes": 2.0, "lease": 5, "progress": True}]
    assert cli.main(base + ["drill", "estop_storm"]) == 0
    assert capsys.readouterr().out.splitlines() == ["演练 estop_storm 通过：松开 1 次", "  release_s: 2.01"]
    assert cli.main(base + ["--json", "drill", "nope"]) == 1
    out = json.loads(capsys.readouterr().out)
    assert out["error"] == "bad_args" and "lease_kill" in out["message"] and len(drills_stub) == 2


def test_cli_drill_module_missing(fake, key, capsys, monkeypatch):
    monkeypatch.setitem(sys.modules, "stick.drills", None)
    assert cli.main(["--url", fake.url, "--key", key.hex(), "--json", "drill", "x"]) == 1
    out = json.loads(capsys.readouterr().out)
    assert out["error"] == "unsupported" and "stick.drills" in out["message"]


# ==== MCP ====
def _mcp(coro_fn):
    async def go():
        async with McpClient(mcp) as c:
            return await coro_fn(c)
    return asyncio.run(go())


def _json(res):
    return json.loads(next(x for x in res.content if x.type == "text").text)


def test_mcp_tools_registered():
    by = {t.name: t for t in _mcp(lambda c: c.list_tools()).tools}
    for n, params in (("stick_selftest", {"quick", "pointer"}), ("stick_drill", {"name", "minutes", "lease"})):
        t = by[n]
        assert t.annotations.destructive_hint is True and not t.annotations.read_only_hint
        assert params | {"device", "url", "key"} <= set(t.input_schema["properties"])
        assert "F13" in t.description and "危险" in t.description
    assert "光标" in by["stick_selftest"].description
    assert by["stick_drill"].input_schema["required"] == ["name"]


def test_mcp_selftest_quick(rig, key):
    res = _mcp(lambda c: c.call_tool("stick_selftest", {"quick": True, "url": rig.fake.url, "key": key.hex()}))
    d = _json(res)
    assert not res.is_error and d["ok"] and [ch["name"] for ch in d["checks"]] == list(selftest.QUICK)


def test_mcp_drill(fake, key, drills_stub):
    res = _mcp(lambda c: c.call_tool("stick_drill", {"name": "lease_kill", "lease": 3, "url": fake.url,
                                                     "key": key.hex()}))
    assert not res.is_error and _json(res)["observed"] == {"release_s": 2.01}
    assert drills_stub[0]["lease"] == 3 and drills_stub[0]["minutes"] is None
    res = _mcp(lambda c: c.call_tool("stick_drill", {"name": "nope", "url": fake.url, "key": key.hex()}))
    assert res.is_error and _json(res)["error"] == "bad_args"
