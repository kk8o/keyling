"""会话的手柄（Session.pad）与 USB 模式（Session.usb）：硬件层假设备切到 xinput，不碰真机。"""
import time

import pytest

from stick import pad as hpad
from stick.client import StickError
from stick.hidshare import SharedHid
from stick_sdk import Pad, PlanFailed, connect
from stick_sdk.plan import Plan
from stick_sdk.run import HOLDER, Session
from stick_sdk.screen import Display, FakeBackend, Rect, Screen
from stick_sdk.sim import Sim

PRIMARY = Rect(0, 0, 1920, 1080)


@pytest.fixture
def scr():
    return Screen(FakeBackend(displays_=[Display(PRIMARY, True)]))


@pytest.fixture
def xfake(fake):
    """假设备在手柄模式（USB 模式 xinput）。"""
    fake.dev.usb_mode = fake.dev.usb_nvs = "xinput"
    return fake


@pytest.fixture
def dev(xfake, client, scr):
    with connect(screen=scr, client=client) as s:
        yield s
    assert hpad.holding(client) is None           # 收尾后不再有人替它给租约续期


def sticks(st):
    return st["lx"], st["ly"], st["rx"], st["ry"]


def settle(pad, done, timeout=2.0):
    """假设备（hid_speed 0）一收到就报「执行完」，手柄记录却按真实时刻生效：带时刻的松开要再等一下才读得到。
    真设备是到时刻才报执行完，没有这个差别。
    读回直到 done(状态) 成立或超时，返回最后读到的状态；固定睡一段在计时粗（约 15 毫秒）的机器上会偶尔不够。"""
    end = time.monotonic() + timeout
    while True:
        st = pad.state()
        if done(st) or time.monotonic() >= end:
            return st
        time.sleep(0.02)


# ---- 发送与读回 ----
def test_send_and_state(xfake, client, scr):
    d = xfake.dev
    with connect(screen=scr, client=client) as s:
        assert isinstance(s.pad, Pad) and s.pad is s.pad and s.pad.session is s
        assert not d.armed
        r = s.pad.send([{"btn_down": "x"}, {"trigger": "lt", "value": 0.5}, {"stick": "right", "x": 0, "y": 1}])
        assert r["ok"] and r["actions"] == 3 and r["until"] is False
        assert d.armed                                          # 会话自己解锁（共用租约）
        assert [h["holder"] for h in s.share.holders()] == [HOLDER]
        st = s.pad.state()
        assert st["ok"] and st["mounted"] and st["armed"]
        assert st["buttons"] == ["x"] and st["lt"] == 128 and st["rt"] == 0
        assert sticks(st) == (0, 0, 0, 32767) and st["segs"] == []
        t0 = time.monotonic()
        r = s.pad.send([{"stick": "left", "dir": "up", "dur": 200}, {"btn": "b"}])     # 等片段做完才返回
        assert time.monotonic() - t0 >= 0.18 and r["ms"] == 200 + 67
        st = settle(s.pad, lambda st: st["buttons"] == ["x"])
        assert st["ly"] == 32767 and st["buttons"] == ["x"]     # 推住、按住的保持着
    # 退出会话：正常上锁，手柄回中，不是急停
    assert not d.armed and d.hid_stopped is None and s.last_lock["ok"]
    st = hpad.state(client)
    assert st["buttons"] == [] and st["lt"] == 0 and sticks(st) == (0, 0, 0, 0)


def test_conveniences(dev):
    p = dev.pad
    assert p.press("a")["ms"] == 67                                       # 默认 "4f"：60 帧下 67 毫秒
    assert p.press("b", dur=20)["ms"] == 20
    assert settle(p, lambda st: st["buttons"] == [])["buttons"] == []
    p.hold("lb")
    p.hold("y")
    assert p.state()["buttons"] == ["lb", "y"]
    p.release("lb")
    assert p.state()["buttons"] == ["y"]
    p.stick("left", dir="up")
    assert sticks(p.state())[:2] == (0, 32767)
    p.stick("left", dir="right", r=0.5)
    assert sticks(p.state())[:2] == (16384, 0)
    p.stick("right", x=-1)                                                # 只给 x：y 是 0
    assert sticks(p.state())[2:] == (-32768, 0)
    p.stick("left", x=0.5, y=-0.5, dur="6f", ease="smooth")               # 滑过去：等它滑完
    assert sticks(p.state())[:2] == (16384, -16384)
    p.stick("left")                                                       # 都不给：回中
    assert sticks(p.state())[:2] == (0, 0)
    p.trigger("rt", 1)
    p.trigger("lt", 0.5, dur=50)
    st = p.state()
    assert st["rt"] == 255 and st["lt"] == 128
    p.trigger("rt", 0)
    assert p.state()["rt"] == 0
    r = p.neutral()
    st = p.state()
    assert r["ok"] and st["buttons"] == [] and st["lt"] == 0 and sticks(st) == (0, 0, 0, 0)
    assert st["armed"]                                                    # 回中不上锁


def test_bad_action_sends_nothing(xfake, dev):
    for bad in ([{"btn": "nope"}], [{"stick": "left", "dir": "up", "x": 0}], []):
        with pytest.raises(StickError) as e:
            dev.pad.send(bad)
        assert e.value.code == "bad_action"
    with pytest.raises(StickError) as e:
        dev.pad.stick("left", dir="up", x=0.5)                            # dir 和 x、y 二选一：照硬件层的话报
    assert e.value.code == "bad_action" and "二选一" in e.value.message
    assert not xfake.dev.armed and xfake.dev.hid_timeline == []           # 写错的不解锁、一条都不发


def test_dry_run_does_not_connect(scr):
    calls = []
    s = Session(screen=scr, connect=lambda: calls.append(1))
    r = s.pad.send([{"btn": "a"}, {"mash": "b", "dur": "until"}], dry_run=True)
    assert r["ok"] and r["dry_run"] and r["until"] and r["ms"] == 67 and r["actions"] == 2
    assert [e["ch"] for e in r["steps"]] == ["a", "a", "b"]
    with pytest.raises(StickError) as e:
        s.pad.send([{"btn": "nope"}], dry_run=True)
    assert e.value.code == "bad_action"
    with pytest.raises(StickError) as e:
        s.pad.send([{"btn": "nope"}])                                     # 写错的先报，不连设备
    assert e.value.code == "bad_action"
    s.close()
    assert calls == []


def test_replace(client, dev, monkeypatch):
    monkeypatch.setattr(hpad, "HOLD_RENEW_S", 1)
    p = dev.pad
    p.send([{"circle": "right", "period": 400, "dur": "until"}], hold_max=30)
    time.sleep(0.15)
    assert p.state()["segs"] and hpad.holding(client) is not None
    r = p.send([{"btn_down": "a"}], replace="keep")                       # keep：圈接着转，重新计时
    st1 = p.state()
    time.sleep(0.1)
    st2 = p.state()
    assert r["replace"] == "keep" and st1["segs"] and st1["buttons"] == ["a"] and sticks(st1) != sticks(st2)
    assert hpad.holding(client) is not None
    r = p.send([{"btn_up": "a"}], replace=True)                           # 换掉：圈停在当时的位置，不回中，也不再给租约续期
    st1 = p.state()
    time.sleep(0.1)
    st2 = p.state()
    assert r["replace"] is True and st1["segs"] == [] and st1["buttons"] == []
    assert sticks(st1)[2:] == sticks(st2)[2:] != (0, 0)
    assert hpad.holding(client) is None


# ---- 「一直做下去」与停下 ----
def test_until_circle_and_stop(xfake, client, dev, monkeypatch):
    monkeypatch.setattr(hpad, "HOLD_RENEW_S", 1)
    r = dev.pad.send([{"circle": "right", "period": 300, "dur": "until"}], hold_max=30)
    assert r["until"] and r["hold_s"] == 30 and hpad.holding(client) is not None
    time.sleep(0.2)
    st = dev.pad.state()
    assert st["segs"] == [{"ch": "right", "curve": "osc", "left_ms": None}] and sticks(st)[2:] != (0, 0)
    r = dev.pad.stop()
    assert r["ok"] and r["locked"] is True and hpad.holding(client) is None
    st = dev.pad.state()
    assert not st["armed"] and st["segs"] == [] and sticks(st) == (0, 0, 0, 0)
    assert xfake.dev.hid_stopped is None                                  # 正常上锁，不是急停
    time.sleep(0.7)
    assert not xfake.dev.armed                                            # 没人再替它给租约续期
    dev.pad.press("a")                                                    # 停下之后再发：重新解锁
    assert xfake.dev.armed


def test_until_is_renewed_then_times_out(xfake, client, dev, monkeypatch):
    monkeypatch.setattr(hpad, "HOLD_RENEW_S", 1)
    dev.pad.send([{"btn_down": "a"}, {"wait": "until"}], hold_max=1.2)    # 按住到被停下，最长 1.2 秒
    time.sleep(0.6)
    st = dev.pad.state()
    assert st["armed"] and st["buttons"] == ["a"]
    time.sleep(1.4)
    st = dev.pad.state()
    assert not st["armed"] and st["buttons"] == [] and hpad.holding(client) is None   # 到了最长保持：上锁回中


def test_close_ends_until(xfake, client, scr, monkeypatch):
    monkeypatch.setattr(hpad, "HOLD_RENEW_S", 1)
    with connect(screen=scr, client=client) as s:
        s.pad.send([{"mash": "a", "dur": "until"}], hold_max=30)
        assert hpad.holding(client) is not None
    assert hpad.holding(client) is None and not xfake.dev.armed
    assert hpad.state(client)["segs"] == []
    time.sleep(0.7)
    assert not xfake.dev.armed


def test_session_stop_is_emergency_stop(xfake, client, dev, monkeypatch):
    monkeypatch.setattr(hpad, "HOLD_RENEW_S", 1)
    dev.pad.send([{"circle": "left", "period": 300, "dur": "until"}], hold_max=30)
    dev.stop()                                                            # 急停：手柄回中，也不再给租约续期
    assert hpad.holding(client) is None and xfake.dev.hid_stopped["why"] == "host"
    st = dev.pad.state()
    assert not st["armed"] and st["segs"] == [] and sticks(st) == (0, 0, 0, 0)
    time.sleep(0.7)
    assert not xfake.dev.armed


def test_stop_keeps_other_holder(xfake, client, dev):
    other = SharedHid("pathdrive", client, keepalive=False)
    other.acquire(120)
    try:
        dev.pad.send([{"btn_down": "a"}, {"stick": "left", "dir": "up"}])
        r = dev.pad.stop()
        assert r == {"ok": True, "locked": False, "others": ["pathdrive"]}
        st = dev.pad.state()
        assert st["armed"] and st["buttons"] == [] and sticks(st) == (0, 0, 0, 0)   # 不上锁，只回中
    finally:
        other.release()


# ---- 不在手柄模式 ----
def test_needs_xinput(fake, client, scr):
    with connect(screen=scr, client=client) as s:
        for call in (lambda: s.pad.press("a"), lambda: s.pad.send([{"neutral": True}]), s.pad.state):
            with pytest.raises(StickError) as e:
                call()
            assert e.value.code == "wrong_usb_mode" and e.value.data["usb"] == "hid"
            m = e.value.message
            assert "hid" in m and 'session.usb("xinput")' in m and "重启" in m and 'usb("hid")' in m
        assert fake.dev.hid_timeline == [] and not fake.dev.armed         # 一条都没发，也没解锁
        assert s.pad.send([{"btn": "a"}], dry_run=True)["ok"]             # 只算不发：不看模式
        assert s.run(Plan().type("hi"))["ok"]                             # 键盘鼠标照常
        with pytest.raises(StickError) as e:
            s.pad.press("a")                                              # 会话已经解锁着：照样报，不发
        assert e.value.code == "wrong_usb_mode"
    assert not fake.dev.armed


def test_keyboard_plan_in_xinput(xfake, client, scr):
    with connect(screen=scr, client=client) as s:
        r = s.run(Plan().move_to((200, 200)).click().type("hi"))
        assert r["ok"] is False and r["error"] == "wrong_usb_mode" and r["usb"] == "xinput"
        assert 'session.usb("hid")' in r["message"] and "手柄" in r["message"] and "session.pad" in r["message"]
        assert r["segments"] == [] and xfake.dev.hid_timeline == []       # 一条都没发
        with pytest.raises(PlanFailed) as e:
            with s.plan() as p:
                p.key("ctrl+s")
        assert e.value.code == "wrong_usb_mode" and 'usb("hid")' in e.value.message
        assert s.run(Plan(dry_run=True).type("hi"))["ok"]                 # 只编译：不看模式
        assert s.pad.press("a")["ok"]                                     # 手柄照常能用
    assert not xfake.dev.armed


# ---- USB 模式 ----
def test_usb_report_and_switch(fake, client, scr):
    d = fake.dev
    with connect(screen=scr, client=client) as s:
        assert s.usb() == {"ok": True, "usb": "hid", "mounted": True, "armed": False}
        r = s.usb("hid")
        assert r["ok"] and r["changed"] is False and r["reboot"] is False and d.usb_mode == "hid"
        r = s.usb("xinput")                                               # 等设备重启好才返回
        assert r["ok"] and r["usb"] == "xinput" and r["changed"] and r["reboot"] and r["mounted"] is True
        assert d.usb_mode == "xinput" and s.usb()["usb"] == "xinput"
        s.pad.hold("a")
        assert d.armed and s.pad.state()["buttons"] == ["a"]
        r = s.usb("hid")                                                  # 解锁着设备不让切：会话先收尾上锁再切
        assert r["changed"] and d.usb_mode == "hid" and not d.armed
        assert s.run(Plan().type("hi"))["ok"]                             # 切回来键盘鼠标照常
        with pytest.raises(StickError) as e:
            s.usb("bluetooth")
        assert e.value.code == "bad_mode"


def test_usb_no_wait(fake, client, scr):
    with connect(screen=scr, client=client) as s:
        r = s.usb("xinput", wait=False)
        assert r["changed"] and r["reboot"] and r["mounted"] is None
    time.sleep(0.6)
    assert fake.dev.usb_mode == "xinput"


def test_usb_busy_from_another_program(fake, client, scr):
    client.hid_arm(30)                                                    # 别的程序（没走共用租约）解锁着
    with connect(screen=scr, client=client) as s:
        with pytest.raises(StickError) as e:
            s.usb("xinput")
        assert e.value.code == "busy"
    assert fake.dev.usb_mode == "hid" and fake.dev.armed                  # 没借用过的会话不替别人上锁


# ---- 替身 ----
def test_sim_xinput():
    with Sim(usb="xinput") as sim, sim.connect() as dev:
        dev.pad.send([{"btn_down": "b"}, {"trigger": "rt", "value": 1}])
        st = dev.pad.state()
        assert st["buttons"] == ["b"] and st["rt"] == 255
        r = dev.run(Plan().type("x"))
        assert r["error"] == "wrong_usb_mode"
    assert sim.device.pad_state()["buttons"] == [] and not sim.device.armed
    with pytest.raises(ValueError):
        Sim(usb="serial")
