"""SDK 会话走共用租约（stick.hidshare，docs/hid-share.md）：别的程序按着键时，执行计划、收尾都不把它踢掉。"""
import time

import pytest

from stick import hidtl, ops
from stick.client import StickError
from stick.hidshare import SharedHid
from stick_sdk.compile import Caps
from stick_sdk.plan import Plan
from stick_sdk.run import HOLDER, Session, connect, run_plan
from stick_sdk.screen import Display, FakeBackend, Rect, Screen

PRIMARY = Rect(0, 0, 1920, 1080)
W = hidtl.KEYS["W"]


@pytest.fixture
def scr():
    return Screen(FakeBackend(displays_=[Display(PRIMARY, True)]))


@pytest.fixture
def walker(client):
    """另一个程序（如无限工坊的本机扩展）：借用着、按着 W。"""
    h = SharedHid("pathdrive", client, keepalive=False)
    h.acquire(120)
    h.send([{"down": "W"}])
    yield h
    h._stop_evt.set()


def test_plan_keeps_other_holder(fake, client, scr, walker):
    with connect(screen=scr, client=client) as s:
        r = s.run(Plan().move_to((200, 200)).click().type("hi"))
        assert r["ok"], r
        assert [h["holder"] for h in s.share.holders()] == sorted(["pathdrive", HOLDER])
    assert s.last_lock == {"ok": True, "locked": False, "others": ["pathdrive"]}
    time.sleep(0.05)
    assert fake.dev.armed and fake.dev.held_keys == [W] and fake.dev.armed_until - time.time() > 100   # 没缩短
    assert [h["holder"] for h in walker.holders()] == ["pathdrive"]
    assert walker.send([{"tap": "F5"}]).get("relocked") is None                 # 没被锁过
    walker.release()
    assert not fake.dev.armed                                                  # 最后一个归还才上锁


def test_run_plan_alone_locks(fake, client, scr):
    r = run_plan(Plan().move_to((10, 10)).to_json(), screen=scr, client=client)
    assert r["ok"] and not fake.dev.armed and "app_paused" in r


def test_sdk_keys_tracked_and_released(fake, client, scr, walker):
    s = Session(client, scr, Caps(PRIMARY, False))
    assert s.run(Plan().move_to((10, 10)))["ok"]
    s._note(hidtl.encode([hidtl.Rec(0, hidtl.OP_KEY_DOWN, hidtl.KEYS["Q"])]))   # 假装本会话还按着 Q
    client.hid_timeline(hidtl.encode([hidtl.Rec(0, hidtl.OP_KEY_DOWN, hidtl.KEYS["Q"])]))
    r = s._release_mine(client)                                                # 出错收尾：只松自己的
    assert r["others"] == ["pathdrive"]
    time.sleep(0.05)
    assert fake.dev.held_keys == [W] and s.share.held["keys"] == []
    s.close()


def test_exclusive_session_busy(fake, client, scr, walker):
    s = Session(client, scr, Caps(PRIMARY, False), share_mode="exclusive")
    r = s.run(Plan().move_to((10, 10)))
    assert not r["ok"] and r["error"] == "busy" and fake.dev.held_keys == [W]
    s.close()
    assert fake.dev.armed                                                      # 没借到，收尾也不上锁


def test_exclusive_blocks_others(fake, client, scr):
    s = Session(client, scr, Caps(PRIMARY, False), share_mode="exclusive")
    assert s.run(Plan().move_to((10, 10)))["ok"]
    with pytest.raises(Exception) as e:
        SharedHid("pathdrive", client, keepalive=False).acquire(30)
    assert getattr(e.value, "code", "") == "busy"
    s.close()
    assert not fake.dev.armed
