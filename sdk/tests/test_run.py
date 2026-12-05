"""会话与执行：假设备（stick.fake）+ Screen(FakeBackend)，不碰真机、不动真光标。"""
import re

import time

import pytest

from stick import hidtl, ops
from stick.client import Client
from stick.hidtl import OP_RELEASE_ALL
from stick_sdk import run as R
from stick_sdk.compile import Caps, compile_plan
from stick_sdk.plan import Human, Plan
from stick_sdk.run import Session, connect, run_plan
from stick_sdk.screen import Display, FakeBackend, Rect, Screen, WinInfo

PRIMARY = Rect(0, 0, 1920, 1080)
PAINT = WinInfo(0x10, "无标题 - 画图", "MSPaintApp", "mspaint.exe", Rect(100, 50, 1100, 850), Rect(110, 100, 1090, 840))


@pytest.fixture
def scr():
    return Screen(FakeBackend(displays_=[Display(PRIMARY, True)], windows_=[PAINT], foreground_=0x10,
                              cursor_=(5, 5)))


def small_plan():
    return Plan().move_to((200, 200)).click().type("hi").key("ctrl+s")


def sent(dev):
    return dev.timeline_recs()


def test_run_id_format():
    assert re.fullmatch(r"r_\d{8}_\d{6}_[a-z0-9]{4}", R.new_run_id())


def test_run_arms_plays_and_closes(fake, client, scr):
    dev = fake.dev
    assert not dev.armed
    with connect(screen=scr, client=client) as s:
        assert s.caps == Caps(PRIMARY, False)
        plan = small_plan()
        r = s.run(plan)
        assert r["ok"], r
        assert dev.armed                                       # 自动解锁
        assert r["stopped"] is None and r["cursor"] == [200, 200]
        assert r["planned_ms"] == compile_plan(plan, scr, s.caps).planned_ms
        seg = r["segments"][0]
        assert seg["tag"] == f"{r['run']}.1" and dev.hid_tags[seg["seq"]] == seg["tag"]
        recs = dev.timeline_recs(seg["seq"])
        assert recs == compile_plan(plan, scr, s.caps).records
        assert recs[-1].op == OP_RELEASE_ALL
        assert dev.held_keys == [] and dev.held_buttons == 0
    # 退出：只一次 disarm（计划本身以 RELEASE_ALL 结尾，收尾不再另发一批）
    assert sent(dev)[-1].op == OP_RELEASE_ALL
    assert len({x["seq"] for x in dev.hid_timeline}) == 1
    assert not dev.armed and dev.hid_stopped is None          # 正常收尾是 lock：不急停、不记 stopped


def test_arm_only_when_needed(fake, client, scr):
    def arms() -> int:
        return sum(1 for q in fake.dev.requests if q.split("?")[0] == "POST /v1/hid/arm")

    s = Session(client, scr, Caps(PRIMARY, False))
    r = s.run(small_plan())
    assert r["ok"] and arms() == 1
    assert fake.dev.armed_until - time.time() > -(-r["planned_ms"] // 1000) + R.ARM_MARGIN_S - 2
    ops.hid_arm(client, 600)
    n = arms()
    assert s.run(small_plan())["ok"] and arms() == n           # 租约够长就不再解锁
    assert fake.dev.armed_until - time.time() > 590            # 也不缩短别人的租约
    s.close()


def test_guard_failed_sends_nothing(fake, client, scr):
    scr.backend.foreground_ = None
    with connect(screen=scr, client=client) as s:
        r = s.run(Plan(guard={"foreground": {"class": "MSPaintApp"}}).click((200, 200)))
        assert not r["ok"] and r["error"] == "guard_failed" and "MSPaintApp" in r["message"]
        assert not fake.dev.armed
    assert sent(fake.dev) == []


def test_guard_within_uses_points(fake, client, scr):
    w = scr.window(cls="MSPaintApp")
    s = Session(client, scr, Caps(PRIMARY, False))
    r = s.run(Plan(guard=w.within()).click((50, 50)))
    assert r["error"] == "guard_failed" and "(50, 50)" in r["message"]
    assert s.run(Plan(guard={**w.foreground(), **w.within()}).click((500, 500)))["ok"]
    s.close()


def test_dry_run_sends_nothing(fake, client, scr):
    with connect(screen=scr, client=client) as s:
        r = s.run(Plan(dry_run=True, style=Human(seed=3)).move_to((10, 10)).type("abc"))
        assert r["ok"] and r["dry_run"] and r["seed"] == 3
        assert r["segments"][0]["records"] > 0 and r["segments"][0]["stats"]["dwell_ms"]
        assert r["planned_ms"] == r["segments"][0]["planned_ms"]
    assert sent(fake.dev) == [] and not fake.dev.armed


def test_run_plan_dry_run_without_device(scr):
    r = run_plan(small_plan().to_json() | {"dry_run": True}, screen=scr)   # 没有设备也能只编译
    assert r["ok"] and r["dry_run"]


def test_exception_still_closes(fake, client, scr):
    with pytest.raises(RuntimeError):
        with connect(screen=scr, client=client) as s:
            assert s.run(Plan().type("a"))["ok"]
            assert fake.dev.armed
            raise RuntimeError("boom")
    assert not fake.dev.armed and sent(fake.dev)[-1].op == OP_RELEASE_ALL


def test_plan_context(fake, client, scr):
    with connect(screen=scr, client=client) as s:
        with s.plan(style=Human(seed=1)) as p:
            p.move_to((300, 300)).type("ok")
        assert p.result["ok"] and p.result["seed"] == 1
        assert p.compile().records == compile_plan(p, scr, s.caps).records
        with pytest.raises(ValueError):
            with s.plan() as q:
                q.type("nope")
                raise ValueError("x")
        assert q.result is None
        assert len({x["seq"] for x in fake.dev.hid_timeline}) == 1   # 只有第一个计划下发了


def test_run_plan_json_roundtrip(fake, client, scr):
    plan = (Plan(guard={"foreground": {"class": "MSPaintApp"}},
                 frame={"window": {"class": "MSPaintApp"}, "units": [400, 300], "fit": "contain"})
            .drag([(10, 10), (390, 10), (200, 290)], speed=1500).click((200, 150), count=2).type("Hi!"))
    d = plan.to_json()
    r = run_plan(d, screen=scr, client=client)
    assert r["ok"], r
    want = compile_plan(Plan.from_json(d), scr, Caps(PRIMARY, False)).records
    assert fake.dev.timeline_recs(r["segments"][0]["seq"]) == want
    assert not fake.dev.armed                                  # run_plan 结束已上锁


def test_run_plan_errors(fake, client, scr):
    r = run_plan({"plan": 1, "steps": [{"do": "type", "text": "a"}, {"do": "click", "count": 4}]},
                 screen=scr, client=client)
    assert r == {**r, "ok": False, "error": "bad_plan", "step": 2}
    r = run_plan({"plan": 1, "steps": [{"do": "move_to", "at": [10, 10]}, {"do": "click", "at": [5000, 10]}]},
                 screen=scr, client=client)
    assert r["error"] == "unreachable_point" and r["step"] == 2
    assert sent(fake.dev) == []


def test_hardware_error_passes_through(fake, client, scr):
    fake.dev.usb_plugged = False
    with connect(screen=scr, client=client) as s:
        r = s.run(small_plan())
        assert not r["ok"] and r["error"] == "not_mounted" and r["segments"] == []
        assert "hid" not in r
    assert not fake.dev.armed


def test_cursor_read_when_local(fake, client, scr):
    s = Session(client, scr, Caps(PRIMARY, True))
    c = s.compile(Plan().move_to((65, 5)))                     # 起点读光标 (5, 5)：等速移过去，不是跳
    assert len([r for r in c.records if r.op == hidtl.OP_MOVETO]) > 1   # 等速移过去（多帧），不是一跳
    r = s.run(Plan().type("x"))
    assert r["cursor"] == [5, 5]                               # 本机能读就读（替身光标没动）
    s.close()


def test_close_swallows_errors(key, scr):
    s = Session(Client("http://127.0.0.1:9", key, timeout=0.5), scr, Caps(PRIMARY, False))
    s.close()                                                  # 连不上也不抛
    Session(None, scr, Caps(PRIMARY, False)).close()           # 没连过设备：什么都不做


def test_plan_check_raises_on_failure(fake, client, scr):
    """dev.plan() 默认 check=True：执行失败抛 PlanFailed（带完整结果）；check=False 只放进 .result。"""
    with connect(screen=scr, client=client) as s:
        with pytest.raises(R.PlanFailed) as e:
            with s.plan(guard={"foreground": {"class": "Notepad"}}) as p:
                p.type("a")
        assert e.value.code == "guard_failed" and e.value.result["ok"] is False
        assert p.result is e.value.result
        with s.plan(guard={"foreground": {"class": "Notepad"}}, check=False) as q:
            q.type("a")
        assert q.result["ok"] is False and q.result["error"] == "guard_failed"
        with s.plan() as ok:
            ok.type("a")
        assert ok.result["ok"]
    assert fake.dev.held_keys == []


def test_device_local_detection(monkeypatch, scr):
    """替身屏幕不判断（None）；local=False 时不读本机光标（不做副屏闭环、verify 跳过）。"""
    assert R.device_local(scr) is None
    s = connect(screen=scr, local=False)
    assert s.device_local is False and not s.caps.cursor
    monkeypatch.setattr(R, "device_local", lambda screen=None: False)
    assert connect(screen=scr).device_local is False
