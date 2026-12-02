"""MCP 意图层工具（docs/sdk.md 第 7 节）：工具列表与注解、screen 在替身屏幕下的输出、run_plan 与单步工具经假设备执行，
设备收到的时间线用 humanize.simulate 回放核对。屏幕用 FakeBackend 替身（mcp_server.SCREEN 注入），不碰真屏幕与真鼠标。
副屏闭环用「跟着时间线走的假光标」（_replay）：绝对移动落在主屏，相对移动按每帧计数分档放大（模拟 Windows 鼠标加速）。"""
import asyncio
import json
import time

import pytest

from stick import ops
from stick.hidtl import OP_ABS_X, OP_BTN_DOWN, OP_BTN_UP, OP_KEY_DOWN, OP_MOVE, OP_MOVETO, OP_RELEASE_ALL
from stick_sdk import humanize, mcp_server, run
from stick_sdk.compile import Caps, device_to_screen
from stick_sdk.plan import Plan
from stick_sdk.screen import Display, FakeBackend, Rect, Screen, WinInfo

PRIMARY = Rect(0, 0, 1920, 1080)
SECOND = Rect(1920, 0, 3840, 1080)
VIRTUAL = Rect(0, 0, 3840, 1080)
NOTEPAD = WinInfo(hwnd=10, title="无标题 - 记事本", cls="Notepad", process="notepad.exe",
                  rect=Rect(100, 100, 900, 700), client=Rect(108, 150, 892, 692))
PAINT = WinInfo(hwnd=20, title="无标题 - 画图", cls="MSPaintApp", process="mspaint.exe",
                rect=Rect(1000, 100, 1800, 700), client=Rect(1008, 150, 1792, 692))
NEW = {"screen", "windows", "run_plan", "move_to", "click_at", "drag_path", "type_text", "press_keys", "scroll", "stop"}
OLD = {"stick_sdk_type", "stick_sdk_move", "stick_sdk_point", "stick_sdk_click", "stick_sdk_drag"}


def _call(name, args):
    from mcp import Client as McpClient

    async def go():
        async with McpClient(mcp_server.mcp) as c:
            return await c.call_tool(name, args)
    res = asyncio.run(go())
    return res, json.loads(next(x for x in res.content if x.type == "text").text)


def _tools():
    from mcp import Client as McpClient

    async def go():
        async with McpClient(mcp_server.mcp) as c:
            return (await c.list_tools()).tools
    return {t.name: t for t in asyncio.run(go())}


@pytest.fixture
def fake_screen(monkeypatch):
    """主屏 1920×1080 + 右侧副屏；记事本在主屏、在前台。"""
    backend = FakeBackend(displays_=[Display(PRIMARY, True), Display(Rect(1920, 0, 3840, 1080), False)],
                          windows_=[NOTEPAD], foreground_=10, cursor_=(500, 500))
    monkeypatch.setattr(mcp_server, "SCREEN", lambda: Screen(backend))
    return backend


@pytest.fixture
def dev(fake, key):
    """连到假设备的参数（未解锁：run_plan 要自己解锁）。"""
    return {"url": fake.url, "key": key.hex()}


def _abs(x, y):
    """屏幕像素 → 绝对指针设备坐标（主屏，同 compile.screen_to_device）。"""
    return round(x * 32767 / (PRIMARY.w - 1)), round(y * 32767 / (PRIMARY.h - 1))


def _buttons_at(recs):
    """回放绝对指针位置，返回每次按下 / 松开鼠标键时的 (op, (设备 x, 设备 y))。"""
    x = y = None
    out = []
    for r in recs:
        if r.op == OP_ABS_X:
            x = r.a | (r.b << 8)
        elif r.op == OP_MOVETO:
            y = r.a | (r.b << 8)
        elif r.op in (OP_BTN_DOWN, OP_BTN_UP):
            out.append((r.op, (x, y)))
    return out


# ---- 工具列表与注解 ----
def test_tools_and_annotations():
    tools = _tools()
    assert set(tools) == NEW and not OLD & set(tools)              # 旧工具已删
    assert not hasattr(mcp_server, "intents")
    for n in ("screen", "windows"):
        assert tools[n].annotations.read_only_hint and not tools[n].annotations.destructive_hint, n
    assert all(tools[n].annotations.destructive_hint for n in NEW - {"screen", "windows"})
    for n in ("move_to", "click_at", "drag_path", "type_text", "press_keys", "scroll", "run_plan"):
        d = tools[n].description
        assert "只在用户要求时用" in d and "副屏" in d and "主屏边缘" in d and "闭环" in d, n
        assert "no_pointing" in d and "不在本机" in d and "unreachable_point" in d, n
        assert "旧接口" not in d and "stick_sdk_" not in d, n
    d = tools["run_plan"].description
    assert "checkpoint_ms" in d and "默认 200" in d and "急停" in d and "guard_failed" in d
    assert "syncs" in d and "pointing" in d and "not_reached" in d
    ins = mcp_server.INSTRUCTIONS
    assert "run_plan" in ins and "副屏" in ins and "checkpoint_ms" in ins and "guard_failed" in ins
    assert "stick_sdk_" not in ins and "只覆盖主显示器" not in ins
    style = tools["type_text"].input_schema["properties"]["style"]
    assert "human" in json.dumps(style, ensure_ascii=False)


def test_verify_and_flow_documented():
    """run_plan 讲清 verify 与 dry_run 预览；单步工具有可选 verify；INSTRUCTIONS 写了 Agent 推荐流程；windows 讲清字段。"""
    tools = _tools()
    d = tools["run_plan"].description
    assert '"verify"' in d and "Raw Input" in d and "skipped" in d and "本机" in d and "Windows" in d
    for k in ("keys", "buttons", "pointer", "timing", "first_diff", "abs_max_err"):
        assert k in d, k
    assert "dry_run" in d and "planned_ms" in d and "去掉 dry_run" in d
    for n in ("move_to", "click_at", "drag_path", "type_text", "press_keys", "scroll"):
        props = tools[n].input_schema["properties"]
        assert "verify" in props and props["verify"].get("default") is False, n
        assert "verify" not in tools[n].input_schema.get("required", []), n
        assert "skipped" in json.dumps(props["verify"], ensure_ascii=False), n
    ins = mcp_server.INSTRUCTIONS
    order = [ins.index(k) for k in ("windows", "guard", "foreground", "within", "dry_run", '"verify": true', "cursor",
                                    "pointing")]
    assert order == sorted(order), order
    w = tools["windows"].description
    for k in ("Z 序", "limit", "30", "hwnd", "client", "foreground", "primary", "secondary", "guard", "不碰设备"):
        assert k in w, k
    props = tools["windows"].input_schema["properties"]
    assert set(props) == {"cls", "process", "title", "match", "limit"} and props["limit"]["default"] == 30


# ---- screen ----
def test_screen_tool(fake_screen):
    res, d = _call("screen", {})
    assert not res.is_error and d["ok"]
    assert d["displays"] == [{"rect": [0, 0, 1920, 1080], "primary": True},
                             {"rect": [1920, 0, 3840, 1080], "primary": False}]
    assert d["abs_area"] == [0, 0, 1920, 1080] and d["cursor"] == [500, 500]
    assert d["foreground"]["class"] == "Notepad" and d["foreground"]["client"] == [108, 150, 892, 692]
    assert "window" not in d

    _, d = _call("screen", {"cls": "Notepad"})
    w = d["window"]
    assert w["hwnd"] == 10 and w["process"] == "notepad.exe" and w["foreground"]
    assert w["rect"] == [100, 100, 900, 700] and w["client"] == [108, 150, 892, 692]

    _, d = _call("screen", {"title": "记事本", "match": "contains"})
    assert d["window"]["hwnd"] == 10
    _, d = _call("screen", {"cls": "MSPaintApp"})
    assert d["window"] is None


# ---- windows ----
EXPLORER = WinInfo(hwnd=30, title="下载", cls="CabinetWClass", process="explorer.exe",
                   rect=Rect(2000, 100, 2800, 700), client=Rect(2008, 150, 2792, 692))
STRADDLE = WinInfo(hwnd=40, title="无标题 - 记事本 2", cls="Notepad", process="Notepad.exe",   # 大半在副屏
                   rect=Rect(1800, 200, 2600, 800), client=Rect(1808, 250, 2592, 792))
MINIMIZED = WinInfo(hwnd=50, title="最小化的", cls="Chrome_WidgetWin_1", process="chrome.exe",
                    rect=Rect(-32000, -32000, -31840, -31972), client=Rect(-32000, -32000, -31840, -31972))
HIDDEN = WinInfo(hwnd=60, title="看不见", cls="Notepad", process="notepad.exe",
                 rect=Rect(0, 0, 100, 100), client=Rect(0, 0, 100, 100), visible=False)


@pytest.fixture
def many_windows(fake_screen):
    fake_screen.windows_ = [NOTEPAD, PAINT, EXPLORER, STRADDLE, MINIMIZED, HIDDEN]
    return fake_screen


def test_windows_tool(many_windows):
    res, d = _call("windows", {})
    assert not res.is_error and d["ok"]
    assert [w["hwnd"] for w in d["windows"]] == [10, 20, 30, 40, 50]          # Z 序从上到下，不可见的不列
    assert d["total"] == 5 and d["truncated"] is False
    n = d["windows"][0]
    assert n == {"hwnd": 10, "title": "无标题 - 记事本", "class": "Notepad", "process": "notepad.exe",
                 "rect": [100, 100, 900, 700], "client": [108, 150, 892, 692], "foreground": True, "display": "primary"}
    assert [w["foreground"] for w in d["windows"]] == [True, False, False, False, False]
    assert [w["display"] for w in d["windows"]] == ["primary", "primary", "secondary", "secondary", None]
    assert d["windows"][2]["client"] == [2008, 150, 2792, 692]


def test_windows_tool_filters(many_windows):
    _, d = _call("windows", {"cls": "Notepad"})
    assert [w["hwnd"] for w in d["windows"]] == [10, 40] and d["total"] == 2
    _, d = _call("windows", {"cls": "notepad"})                              # class 精确、区分大小写
    assert d["windows"] == [] and d["total"] == 0
    _, d = _call("windows", {"process": "NOTEPAD.EXE"})                      # process 不分大小写
    assert [w["hwnd"] for w in d["windows"]] == [10, 40]
    _, d = _call("windows", {"title": "记事本", "match": "contains"})
    assert [w["hwnd"] for w in d["windows"]] == [10, 40]
    _, d = _call("windows", {"title": "下载"})
    assert [w["hwnd"] for w in d["windows"]] == [30]
    _, d = _call("windows", {"title": "下"})                                 # 默认 exact
    assert d["windows"] == []
    _, d = _call("windows", {"cls": "Notepad", "process": "notepad.exe", "title": "无标题 - 记事本"})
    assert [w["hwnd"] for w in d["windows"]] == [10]


def test_windows_tool_limit(many_windows):
    _, d = _call("windows", {"limit": 2})
    assert [w["hwnd"] for w in d["windows"]] == [10, 20] and d["total"] == 5 and d["truncated"] is True
    _, d = _call("windows", {"process": "notepad.exe", "limit": 1})
    assert [w["hwnd"] for w in d["windows"]] == [10] and d["total"] == 2 and d["truncated"] is True
    from mcp import Client as McpClient

    async def go():
        async with McpClient(mcp_server.mcp) as c:
            return await c.call_tool("windows", {"limit": 0})
    assert asyncio.run(go()).is_error                                       # limit ≥ 1


def test_windows_matches_guard(many_windows):
    """windows 给出的 class 直接写进 guard / frame 就能用（与 screen.window 的匹配规则一致）。"""
    _, d = _call("windows", {"process": "explorer.exe"})
    w = d["windows"][0]
    _, s = _call("screen", {"cls": w["class"]})
    assert s["window"]["hwnd"] == w["hwnd"] and s["window"]["client"] == w["client"]


# ---- run_plan 经假设备 ----
def test_run_plan_click_and_type(fake, dev, fake_screen):
    assert not fake.dev.armed
    cx, cy = 500, 421
    plan = {"plan": 1,
            "guard": {"foreground": {"class": "Notepad"}, "within": {"window": {"class": "Notepad"}, "area": "client"}},
            "steps": [{"do": "click", "at": [cx, cy]}, {"do": "type", "text": "Hi there\n"}]}
    res, r = _call("run_plan", {"plan": plan, **dev})
    assert not res.is_error and r["ok"], r
    assert r["planned_ms"] > 0 and r["elapsed_ms"] >= 0 and len(r["segments"]) >= 1
    assert all(s["tag"].startswith(r["run"]) for s in r["segments"])

    recs = fake.dev.timeline_recs()
    sim = humanize.simulate(recs)
    assert sim["text"] == "Hi there\n"
    assert sim["clicks"] == [{"button": "left", "count": 1}]
    assert not sim["held_keys"] and not sim["held_buttons"]
    assert _buttons_at(recs) == [(OP_BTN_DOWN, _abs(cx, cy)), (OP_BTN_UP, _abs(cx, cy))]
    assert any(x.op == OP_RELEASE_ALL for x in recs)
    assert not fake.dev.armed                      # 自动解锁，结束时上锁


def test_run_plan_frame_units(fake, dev, fake_screen):
    """带 frame：单位坐标按客户区换算（stretch，无边距：单位 (0,0) 是客户区左上）。"""
    plan = {"plan": 1, "frame": {"window": {"class": "Notepad"}, "area": "client", "units": [100, 100], "fit": "stretch"},
            "steps": [{"do": "click", "at": [0, 0]}]}
    res, r = _call("run_plan", {"plan": plan, **dev})
    assert r["ok"], r
    assert _buttons_at(fake.dev.timeline_recs())[0] == (OP_BTN_DOWN, _abs(108, 150))


def test_single_step_tools(fake, dev, fake_screen):
    res, r = _call("click_at", {"x": 300, "y": 300, "count": 2, **dev})
    assert r["ok"], r
    assert humanize.simulate(fake.dev.timeline_recs())["clicks"] == [{"button": "left", "count": 2}]

    n0 = len(fake.dev.timeline_recs())
    res, r = _call("type_text", {"text": "Hello, World!", "style": {"kind": "human", "wpm": 120, "seed": 3}, **dev})
    assert r["ok"] and r.get("seed") == 3, r
    sim = humanize.simulate(fake.dev.timeline_recs()[n0:])
    assert sim["text"] == "Hello, World!" and not sim["held_keys"]

    n0 = len(fake.dev.timeline_recs())
    res, r = _call("drag_path", {"path": [[200, 200], [300, 260], [400, 200]], "speed": 2000, **dev})
    assert r["ok"], r
    assert _buttons_at(fake.dev.timeline_recs()[n0:]) == [(OP_BTN_DOWN, _abs(200, 200)), (OP_BTN_UP, _abs(400, 200))]

    n0 = len(fake.dev.timeline_recs())
    res, r = _call("press_keys", {"keys": ["ctrl+a", "backspace"], **dev})
    assert r["ok"], r
    sim = humanize.simulate(fake.dev.timeline_recs()[n0:])
    assert sim["text"] == "" and not sim["held_keys"]

    n0 = len(fake.dev.timeline_recs())
    res, r = _call("scroll", {"dy": -3, "x": 500, "y": 400, **dev})
    assert r["ok"], r
    assert humanize.simulate(fake.dev.timeline_recs()[n0:])["wheel"] == [-3, 0]

    res, r = _call("move_to", {"x": 10, "y": 20, **dev})
    assert r["ok"] and not fake.dev.armed, r


# ---- 失败 ----
def test_errors(fake, dev, fake_screen):
    res, r = _call("click_at", {"x": 2500, "y": 500, **dev})   # 副屏 + 替身屏幕读不到光标（= 设备不在本机）
    assert res.is_error and r["error"] == "no_pointing", r
    res, r = _call("click_at", {"x": 9000, "y": 500, **dev})          # 不在任何显示器
    assert res.is_error and r["error"] == "unreachable_point", r
    res, r = _call("run_plan", {"plan": {"plan": 1, "steps": [{"do": "fly"}]}, **dev})
    assert res.is_error and r["error"] == "bad_plan", r
    res, r = _call("type_text", {"text": "你好", **dev})
    assert res.is_error and r["error"] == "bad_text", r
    res, r = _call("run_plan", {"plan": {"plan": 1, "guard": {"foreground": {"class": "MSPaintApp"}},
                                         "steps": [{"do": "click", "at": [500, 400]}]}, **dev})
    assert res.is_error and r["error"] == "guard_failed", r
    assert not any(x.op in (OP_BTN_DOWN, OP_KEY_DOWN) for x in fake.dev.timeline_recs())   # 什么都没执行
    assert not fake.dev.armed


def test_dry_run(fake, dev, fake_screen):
    res, r = _call("run_plan", {"plan": {"plan": 1, "dry_run": True, "steps": [{"do": "type", "text": "abc"}]}, **dev})
    assert r["ok"] and r["dry_run"] and r["planned_ms"] > 0, r
    assert fake.dev.timeline_recs() == []


def test_stop(fake, client, dev):
    ops.hid_arm(client, 60)
    assert fake.dev.armed
    res, r = _call("stop", dev)
    assert not res.is_error and not fake.dev.armed
    assert "app_paused" not in r


def test_stop_and_run_report_app_paused(fake, client, dev, fake_screen):
    """应用来源开着时急停会暂停它：结果里写 app_paused 与恢复办法。执行正常结束是普通上锁（POST /v1/hid/lock），
    不暂停应用来源、不写 app_paused；dry_run 不碰设备不写。"""
    fake.dev.app_allowed = True
    res, r = _call("stop", dev)
    assert r["app_paused"] and "BOOT" in r["resume"]
    fake.dev.app_paused, fake.dev.app_allowed = False, True
    res, r = _call("run_plan", {"plan": {"plan": 1, "steps": [{"do": "type", "text": "a"}]}, **dev})
    assert r["ok"] and "app_paused" not in r, r
    assert fake.dev.app_allowed and not fake.dev.app_paused and not fake.dev.armed
    res, r = _call("run_plan", {"plan": {"plan": 1, "dry_run": True, "steps": [{"do": "type", "text": "a"}]}, **dev})
    assert "app_paused" not in r


# ---- checkpoint_ms ----
def test_run_plan_checkpoint_ms_roundtrip(fake, dev, fake_screen, monkeypatch):
    """run_plan 的 checkpoint_ms 原样进 Plan，to_json / from_json 往返不丢；坏值报 bad_plan。"""
    seen = []
    orig = run.Session.run
    monkeypatch.setattr(run.Session, "run", lambda self, plan: (seen.append(plan), orig(self, plan))[1])
    for ms in (50, 0):
        plan = {"plan": 1, "checkpoint_ms": ms, "guard": {"foreground": {"class": "Notepad"}},
                "steps": [{"do": "click", "at": [500, 400]}]}
        res, r = _call("run_plan", {"plan": plan, **dev})
        assert not res.is_error and r["ok"], r
        p = seen[-1]
        assert p.checkpoint_ms == ms and p.to_json()["checkpoint_ms"] == ms
        assert Plan.from_json(p.to_json()).to_json() == p.to_json()
    res, r = _call("run_plan", {"plan": {"plan": 1, "steps": [{"do": "wait", "ms": 10}]}, **dev})
    assert r["ok"] and seen[-1].checkpoint_ms == 200 and "checkpoint_ms" not in seen[-1].to_json()   # 默认 200
    for bad in (-1, "x", 600001):
        res, r = _call("run_plan", {"plan": {"plan": 1, "checkpoint_ms": bad, "steps": [{"do": "wait", "ms": 10}]}, **dev})
        assert res.is_error and r["error"] == "bad_plan", (bad, r)


def _switch_foreground(backend, after_s):
    """after_s 秒后前台从记事本换成画图。"""
    t = time.monotonic() + after_s
    backend.windows_ = [NOTEPAD, PAINT]
    backend.foreground = lambda: 10 if time.monotonic() < t else 20


def test_guard_checked_during_run(fake, dev, fake_screen):
    """执行期间每 checkpoint_ms 巡检：前台中途换了就立即急停、报 guard_failed，不等计划走完。（依赖工作包 C）"""
    _switch_foreground(fake_screen, 0.3)
    plan = {"plan": 1, "checkpoint_ms": 50, "guard": {"foreground": {"class": "Notepad"}},
            "steps": [{"do": "wait", "ms": 1500}, {"do": "type", "text": "x"}]}
    t0 = time.monotonic()
    res, r = _call("run_plan", {"plan": plan, **dev})
    took = time.monotonic() - t0
    assert res.is_error and r["error"] == "guard_failed", r
    assert took < 1.2, took                                   # 没等 1.5 秒的 wait 走完
    assert not fake.dev.armed                                 # 急停 + 上锁


def test_guard_checkpoint_0_only_at_start(fake, dev, fake_screen):
    """checkpoint_ms=0 只在开始前查：中途换前台不影响。"""
    _switch_foreground(fake_screen, 0.2)
    plan = {"plan": 1, "checkpoint_ms": 0, "guard": {"foreground": {"class": "Notepad"}},
            "steps": [{"do": "wait", "ms": 600}, {"do": "type", "text": "x"}]}
    res, r = _call("run_plan", {"plan": plan, **dev})
    assert not res.is_error and r["ok"], r
    assert humanize.simulate(fake.dev.timeline_recs())["text"] == "x"


# ---- 副屏：先到主屏边缘再相对闭环（依赖工作包 C 的 iter_compile 与 run） ----
def _gain(n: int) -> float:
    """假的 Windows 鼠标加速：每帧计数越大，像素 / 计数越大（比 pointing.GainModel 的初值偏大约一成，逼它修正）。"""
    return 1.1 * (0.72 if n <= 3 else 0.9 if n <= 8 else 1.6 if n <= 20 else 2.5)


def _replay(recs, start, gain=_gain):
    """回放时间线，返回每条记录之后的光标（屏幕像素）：绝对移动落在主屏，相对移动按 gain 放大，夹在虚拟桌面里。"""
    x, y = start
    ax = 0
    out = []
    for r in recs:
        if r.op == OP_ABS_X:
            ax = r.a | (r.b << 8)
        elif r.op == OP_MOVETO:
            x, y = device_to_screen(ax, r.a | (r.b << 8), PRIMARY)
        elif r.op == OP_MOVE:
            g = gain(max(abs(r.b), abs(r.c)))
            x = min(max(x + r.b * g, VIRTUAL.left), VIRTUAL.right - 1)
            y = min(max(y + r.c * g, VIRTUAL.top), VIRTUAL.bottom - 1)
        out.append((round(x), round(y)))
    return out


@pytest.fixture
def local(fake, fake_screen, monkeypatch):
    """设备「插在本机」：假光标跟着设备收到的时间线走；会话的 caps.cursor 打开（替身屏幕默认当作不在本机）。"""
    start = fake_screen.cursor_
    state = {"gain": _gain}

    def cursor():
        pos = _replay(fake.dev.timeline_recs(), start, state["gain"])
        return pos[-1] if pos else start
    fake_screen.cursor = cursor
    orig = run.connect

    def connect(*a, **kw):
        s = orig(*a, **kw)
        s.caps = Caps(s.caps.abs_area, True)
        return s
    monkeypatch.setattr(run, "connect", connect)
    state["start"] = start
    return state


def _near(p, q, tol=2):
    return abs(p[0] - q[0]) <= tol and abs(p[1] - q[1]) <= tol


def test_second_screen_move_to(fake, dev, local):
    target = (2700, 300)
    res, r = _call("move_to", {"x": target[0], "y": target[1], **dev})
    assert not res.is_error and r["ok"], r
    assert _near(r["cursor"], target), r["cursor"]
    assert r.get("syncs", 0) >= 1 and r.get("pointing"), r     # 闭环有往返，结果带明细
    recs = fake.dev.timeline_recs()
    pos = _replay(recs, local["start"])
    first_move = next(i for i, x in enumerate(recs) if x.op in (OP_MOVETO, OP_MOVE))
    assert recs[first_move].op == OP_MOVETO and PRIMARY.right - 10 <= pos[first_move][0] < PRIMARY.right   # 先到主屏右缘
    assert any(x.op == OP_MOVE for x in recs[first_move:])    # 再相对移动
    assert not fake.dev.armed


def test_second_screen_click_at(fake, dev, local):
    target = (3000, 800)
    res, r = _call("click_at", {"x": target[0], "y": target[1], **dev})
    assert not res.is_error and r["ok"], r
    recs = fake.dev.timeline_recs()
    pos = _replay(recs, local["start"])
    downs = [pos[i] for i, x in enumerate(recs) if x.op == OP_BTN_DOWN]
    assert len(downs) == 1 and _near(downs[0], target), downs  # 到了才按
    sim = humanize.simulate(recs)
    assert sim["clicks"] == [{"button": "left", "count": 1}] and not sim["held_buttons"]


def test_drag_onto_second_screen(fake, dev, local):
    """从主屏拖到副屏：按住期间跨屏闭环，松开在副屏目标上。"""
    a, b = (1700, 500), (2300, 500)
    res, r = _call("drag_path", {"path": [list(a), list(b)], "speed": 3000, **dev})
    assert not res.is_error and r["ok"], r
    recs = fake.dev.timeline_recs()
    pos = _replay(recs, local["start"])
    ev = [(x.op, pos[i]) for i, x in enumerate(recs) if x.op in (OP_BTN_DOWN, OP_BTN_UP)]
    assert [e[0] for e in ev] == [OP_BTN_DOWN, OP_BTN_UP], ev
    assert _near(ev[0][1], a) and _near(ev[1][1], b), ev
    assert not humanize.simulate(recs)["held_buttons"]


def test_second_screen_not_reached(fake, dev, local):
    """光标在副屏方向推不动（相对移动不生效）：闭环上限步数后报 not_reached，松开并上锁。"""
    local["gain"] = lambda n: 0.0
    res, r = _call("move_to", {"x": 2700, "y": 300, **dev})
    assert res.is_error and r["error"] == "not_reached", r
    assert not fake.dev.armed and not humanize.simulate(fake.dev.timeline_recs())["held_buttons"]


def test_second_screen_dry_run(fake, dev, local):
    """dry_run 不碰设备；副屏闭环的规划时长是估计。"""
    res, r = _call("run_plan", {"plan": {"plan": 1, "dry_run": True, "steps": [{"do": "move_to", "at": [2700, 300]}]},
                                **dev})
    assert r["ok"] and r["dry_run"] and r["planned_ms"] > 0, r
    assert fake.dev.timeline_recs() == []


# ---- verify（依赖工作包 V 的 run.py 接入） ----
def test_single_step_verify_param(fake, dev, fake_screen, monkeypatch):
    """单步工具的 verify 原样进计划；不给就是 False、JSON 里省略。"""
    seen = []
    orig = run.Session.run
    monkeypatch.setattr(run.Session, "run", lambda self, plan: (seen.append(plan), orig(self, plan))[1])
    calls = [("move_to", {"x": 10, "y": 20}), ("click_at", {"x": 300, "y": 300}),
             ("drag_path", {"path": [[200, 200], [300, 200]], "speed": 3000}), ("type_text", {"text": "a"}),
             ("press_keys", {"keys": "enter"}), ("scroll", {"dy": 1})]
    for name, args in calls:
        _call(name, {**args, "verify": True, **dev})
        assert seen[-1].verify is True and seen[-1].to_json()["verify"] is True, name
        _call(name, {**args, **dev})
        assert seen[-1].verify is False and "verify" not in seen[-1].to_json(), name


def test_run_plan_verify_skipped_when_not_local(fake, dev, fake_screen):
    """替身屏幕 = 设备不在本机：照常执行，verify 段是 {"ok": null, "skipped": 原因}。（依赖工作包 V）"""
    plan = {"plan": 1, "verify": True, "guard": {"foreground": {"class": "Notepad"}},
            "steps": [{"do": "click", "at": [500, 400]}, {"do": "type", "text": "ok"}]}
    res, r = _call("run_plan", {"plan": plan, **dev})
    assert not res.is_error and r["ok"], r
    assert humanize.simulate(fake.dev.timeline_recs())["text"] == "ok"
    v = r.get("verify")
    assert isinstance(v, dict) and v.get("ok") is None, r
    assert isinstance(v.get("skipped"), str) and v["skipped"], v
    assert not fake.dev.armed

    res, r = _call("click_at", {"x": 300, "y": 300, "verify": True, **dev})
    assert r["ok"] and r["verify"]["ok"] is None and r["verify"]["skipped"], r


def test_run_plan_without_verify_has_no_verify(fake, dev, fake_screen):
    res, r = _call("run_plan", {"plan": {"plan": 1, "steps": [{"do": "type", "text": "x"}]}, **dev})
    assert r["ok"] and "verify" not in r, r


def test_screen_device_local_and_scroll_args(fake_screen, dev):
    """screen 带 device_local（替身屏幕时不知道：null）；scroll 的 x、y 要一起给。"""
    res, d = _call("screen", {})
    assert d["device_local"] is None
    res, d = _call("scroll", {"dy": -2, "x": 100, **dev})
    assert res.is_error and d["error"] == "bad_args"
    tools = _tools()
    assert "back" in json.dumps(tools["click_at"].input_schema)
    assert "stick_stop" in tools["stop"].description


def test_run_plan_input_schema():
    """run_plan 的 plan 参数带计划的 JSON Schema（引用改到参数下），示例计划能按它校验通过、坏计划不通过。"""
    jsonschema = pytest.importorskip("jsonschema")
    schema = _tools()["run_plan"].input_schema
    plan_s = schema["properties"]["plan"]
    assert "$ref" not in json.dumps(plan_s) and "steps" in plan_s["properties"]
    v = jsonschema.Draft202012Validator(schema)
    good = {"plan": 1, "steps": [{"do": "click", "at": [10, 10], "count": 3, "mods": ["ctrl"]},
                                 {"do": "media", "name": "mute"}, {"do": "type", "text": "hi"}]}
    assert not list(v.iter_errors({"plan": good}))
    assert list(v.iter_errors({"plan": {"plan": 1, "steps": [{"move_to": {"at": [1, 2]}}]}}))


def test_click_at_mods_count3(fake_screen, dev):
    res, d = _call("click_at", {"x": 300, "y": 300, "count": 3, "mods": ["shift"], **dev})
    assert not res.is_error and d["ok"], d
