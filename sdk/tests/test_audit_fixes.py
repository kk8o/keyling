"""审计修复的回归：设备不在本机时 guard / 窗口 frame 报 not_local、结果带 device_local；MCP run_plan 先校验、惰性连设备；
段号从 1 起；Screen.windows；checkpoint_ms 下限。假设备 + 替身屏幕，不碰真机、不动真光标。"""
import asyncio
import json
import time

import pytest

from stick_sdk import mcp_server, run
from stick_sdk.plan import Plan
from stick_sdk.run import connect, run_plan
from stick_sdk.screen import Display, FakeBackend, Frame, Rect, Screen, WinInfo, WindowQuery

PRIMARY = Rect(0, 0, 1920, 1080)
SECOND = Rect(1920, 0, 3840, 1080)
NOTE = WinInfo(0x10, "无标题 - 记事本", "Notepad", "notepad.exe", Rect(100, 100, 900, 700), Rect(108, 150, 892, 692))
PAINT = WinInfo(0x20, "无标题 - 画图", "MSPaintApp", "mspaint.exe", Rect(2000, 100, 2800, 700), Rect(2008, 150, 2792, 692))
HIDDEN = WinInfo(0x30, "最小化", "Hidden", "x.exe", Rect(-32000, -32000, -31840, -31970), Rect(-32000, -32000, -31840, -31970))
GUARD = {"foreground": {"class": "Notepad"}}
WFRAME = {"window": {"class": "Notepad"}, "units": [100, 100], "fit": "stretch"}


def _backend():
    return FakeBackend(displays_=[Display(PRIMARY, True), Display(SECOND, False)], windows_=[NOTE, PAINT, HIDDEN],
                       foreground_=0x10, cursor_=(5, 5))


@pytest.fixture
def scr():
    return Screen(_backend())


# ---- 1. 设备不在本机 ----
@pytest.mark.parametrize("plan, uses", [
    (Plan(guard=GUARD).click((500, 400)), ["guard"]),
    (Plan(frame=WFRAME).click((50, 50)), ["frame.window"]),
    (Plan(guard=GUARD, frame=WFRAME).click((50, 50)), ["guard", "frame.window"]),
])
def test_not_local_refuses_guard_and_window_frame(fake, client, scr, plan, uses):
    with connect(screen=scr, client=client, local=False) as s:
        r = s.run(plan)
        assert not r["ok"] and r["error"] == "not_local" and r["uses"] == uses, r
        assert r["device_local"] is False and "插" in r["message"] and "rect" in r["message"]
    assert fake.dev.timeline_recs() == [] and not fake.dev.armed     # 什么都没发


def test_not_local_python_window_frame(fake, client, scr):
    """经 Window.frame() 建的 Frame 带窗口来源：同样拒；rect 建的 Frame 只是坐标换算，照常执行。"""
    with connect(screen=scr, client=client, local=False) as s:
        canvas = s.screen.window(cls="Notepad").frame((100, 100))
        r = s.plan(frame=canvas, check=False).click((50, 50)).run()
        assert r["error"] == "not_local" and r["uses"] == ["frame.window"]
        r = s.plan(frame=Frame(Rect(100, 100, 900, 700), (100, 100))).click((50, 50)).run()
        assert r["ok"] and r["device_local"] is False, r


def test_not_local_dry_run_and_bad_plan(fake, client, scr):
    with connect(screen=scr, client=client, local=False) as s:
        r = s.run(Plan(guard=GUARD, dry_run=True).click((500, 400)))
        assert r["error"] == "not_local", r                          # dry_run 也先报出来
        r = s.run(Plan(guard=GUARD).click((1, 2), count=9))
        assert r["error"] == "bad_plan", r                           # 坏计划优先于 not_local
    assert fake.dev.timeline_recs() == []


def test_not_local_plain_primary_coords_still_run(fake, client, scr):
    with connect(screen=scr, client=client, local=False) as s:
        assert not s.caps.cursor
        r = s.run(Plan().click((500, 400)).type("hi"))
        assert r["ok"] and r["device_local"] is False, r
        r = s.run(Plan().move_to((2500, 400)))
        assert r["error"] == "no_pointing" and r["device_local"] is False   # 副屏照旧不行


def test_local_true_and_unknown_run_guard(fake, client, scr):
    for local in (True, None):
        with connect(screen=scr, client=client, local=local) as s:
            r = s.run(Plan(guard=GUARD, frame=WFRAME).click((50, 50)))
            assert r["ok"] and r["device_local"] is local, r
            assert s.run(Plan(dry_run=True).click((5, 5)))["device_local"] is local


def test_local_only():
    assert run.local_only(Plan()) == []
    assert run.local_only(Plan(frame={"rect": [0, 0, 100, 100], "units": [10, 10]})) == []
    assert run.local_only(Plan(guard=GUARD, frame=WFRAME)) == ["guard", "frame.window"]


# ---- 2. MCP run_plan：先校验、惰性连接 ----
def _call(name, args):
    from mcp import Client as McpClient

    async def go():
        async with McpClient(mcp_server.mcp) as c:
            return await c.call_tool(name, args)
    res = asyncio.run(go())
    return res, json.loads(next(x for x in res.content if x.type == "text").text)


@pytest.fixture
def mcp_env(monkeypatch, scr):
    """替身屏幕；记下 MCP 连设备的次数（连接函数照旧，连不上的地址会真的去连）。"""
    monkeypatch.setattr(mcp_server, "SCREEN", lambda: scr)
    calls = []
    orig = mcp_server._client

    def client_for(*a):
        calls.append(a)
        return orig(*a)
    monkeypatch.setattr(mcp_server, "_client", client_for)
    return calls


DEAD = {"url": "http://10.255.255.1", "key": "00" * 32}     # 不可路由：真去连要等到超时


def test_mcp_dry_run_does_not_connect(mcp_env):
    t0 = time.monotonic()
    res, r = _call("run_plan", {"plan": {"plan": 1, "dry_run": True, "steps": [{"do": "click", "at": [100, 100]}]},
                                **DEAD})
    assert not res.is_error and r["ok"] and r["dry_run"], r
    assert time.monotonic() - t0 < 2 and mcp_env == [] and "app_paused" not in r


def test_mcp_bad_plan_is_bad_plan_not_unreachable(mcp_env):
    t0 = time.monotonic()
    res, r = _call("run_plan", {"plan": {"plan": 1, "steps": [{"do": "click", "count": 9}]}, **DEAD})
    assert res.is_error and r["error"] == "bad_plan", r
    res, r = _call("run_plan", {"plan": {"plan": 1, "steps": [{"do": "move_to", "at": [9000, 1]}]}, **DEAD})
    assert r["error"] == "unreachable_point" and "app_paused" not in r, r   # 编译就失败：也不连
    assert time.monotonic() - t0 < 2 and mcp_env == []


def test_mcp_not_local(mcp_env, monkeypatch):
    monkeypatch.setattr(run, "device_local", lambda screen=None: False)
    res, r = _call("run_plan", {"plan": {"plan": 1, "guard": GUARD, "steps": [{"do": "click", "at": [500, 400]}]},
                                **DEAD})
    assert res.is_error and r["error"] == "not_local" and r["device_local"] is False, r
    assert mcp_env == []


def test_mcp_executes_and_connects_once(fake, key, mcp_env):
    res, r = _call("run_plan", {"plan": {"plan": 1, "steps": [{"do": "click", "at": [500, 400]}]},
                                "url": fake.url, "key": key.hex()})
    assert r["ok"] and len(mcp_env) == 1 and "device_local" in r, r
    assert r["segments"][0]["tag"] == r["run"] + ".1" and r["segments"][0]["steps"] == [1, 1]
    assert "app_paused" not in r and not fake.dev.armed           # 正常收尾不暂停应用


def test_mcp_unreachable_when_executing(mcp_env, monkeypatch):
    """要执行才连：连不上报 unreachable（不是 bad_plan），不带 app_paused。"""
    from stick.client import StickError

    def boom(*a):
        mcp_env.append(a)
        raise StickError("unreachable", "连不上")
    monkeypatch.setattr(mcp_server, "_client", boom)
    res, r = _call("run_plan", {"plan": {"plan": 1, "steps": [{"do": "click", "at": [500, 400]}]}, **DEAD})
    assert r["error"] == "unreachable" and len(mcp_env) == 1 and "app_paused" not in r, r


# ---- 3. 段号从 1 起 ----
def test_segments_one_based(fake, client, scr):
    with connect(screen=scr, client=client) as s:
        r = s.run(Plan(dry_run=True).click((5, 5)).type("ab").key("ctrl+s"))
        assert r["segments"][0]["steps"] == [1, 3], r
        r = s.run(Plan().click((5, 5)).type("ab"))
        assert r["segments"][0]["tag"] == r["run"] + ".1" and r["segments"][0]["steps"] == [1, 2]


# ---- 4. Screen.windows ----
def test_screen_windows(scr):
    ws = scr.windows()
    assert [w["class"] for w in ws] == ["Notepad", "MSPaintApp", "Hidden"]
    assert [w["display"] for w in ws] == ["primary", "secondary", None]
    assert ws[0]["foreground"] and not ws[1]["foreground"]
    assert ws[0]["client"] == [108, 150, 892, 692] and ws[0]["process"] == "notepad.exe"
    assert scr.windows(limit=1) == ws[:1]
    assert scr.windows({"process": "MSPAINT.EXE"}) == [ws[1]]
    assert scr.windows(WindowQuery(title="画图", match="contains")) == [ws[1]]
    for bad in ({}, {"nope": 1}):
        with pytest.raises(ValueError):
            scr.windows(bad)
    with pytest.raises(ValueError):
        scr.windows(limit=0)


def test_mcp_windows_uses_screen_windows(mcp_env):
    res, r = _call("windows", {"limit": 2})
    assert r["total"] == 3 and r["truncated"] and [w["display"] for w in r["windows"]] == ["primary", "secondary"]


# ---- 7. checkpoint_ms 下限 ----
def test_checkpoint_ms_bounds():
    for ok in (0, 20, 200, 600000):
        Plan(checkpoint_ms=ok).wait(1).validate()
    from stick.client import StickError
    for bad in (1, 19, -1, 600001):
        with pytest.raises(StickError) as e:
            Plan(checkpoint_ms=bad).wait(1).validate()
        assert e.value.code == "bad_plan" and "20" in e.value.message
