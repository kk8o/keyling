"""USB 模式 xinput：手柄时间线记录、模式闸门、假设备的手柄状态（docs/interfaces.md 第 8 节「XInput 模式」）。"""
import time

import pytest

from stick import hidtl, ops, pad
from stick.client import Client, StickError
from stick.hidtl import Rec


@pytest.fixture
def xclient(fake, key, client):
    """切到 xinput 并等假设备重启好。"""
    ops.usb_mode(client, "xinput")
    time.sleep(0.6)
    return Client(fake.url, key, timeout=5)


# ---- hidtl：编码与校验（与固件 hid_timeline_check 同一套） ----

def test_pad_records_roundtrip():
    recs = [hidtl.pad_down("A"), hidtl.pad_up("dpad_left", dt=50), hidtl.pad_trigger("rt", 255),
            *hidtl.pad_stick("left", -32768, 32767), *hidtl.pad_stick("right", 1, -1)]
    assert all(hidtl.check(r) is None for r in recs)
    back = hidtl.decode(hidtl.encode(recs))
    assert back == recs
    sx, sy = back[3], back[4]
    assert sx.op == hidtl.OP_PAD_STICK_X and hidtl.stick_value(sx.b, sx.c) == -32768
    assert sy.op == hidtl.OP_PAD_STICK and hidtl.stick_value(sy.b, sy.c) == 32767
    assert hidtl.stick_value(back[6].b, back[6].c) == -1


@pytest.mark.parametrize("rec, hint", [
    (Rec(0, hidtl.OP_PAD_DOWN, 11), "11 不用"),
    (Rec(0, hidtl.OP_PAD_UP, 16), "0–15"),
    (Rec(0, hidtl.OP_PAD_DOWN, 12, 1), "b c 必须为 0"),
    (Rec(0, hidtl.OP_PAD_TRIGGER, 2, 10), "0 左 / 1 右"),
    (Rec(0, hidtl.OP_PAD_TRIGGER, 0, 10, 1), "c 必须为 0"),
    (Rec(0, hidtl.OP_PAD_STICK, 2), "0 左 / 1 右"),
])
def test_pad_check_rejects(rec, hint):
    assert hint in hidtl.check(rec)


def test_pad_builders_reject():
    with pytest.raises(ValueError):
        hidtl.pad_down("home")
    with pytest.raises(ValueError):
        hidtl.pad_trigger("lt", 256)
    with pytest.raises(ValueError):
        hidtl.pad_stick("up", 0, 0)
    with pytest.raises(ValueError):
        hidtl.pad_stick("left", 40000, 0)


def test_mode_error():
    pads = [hidtl.pad_down("a"), Rec(0, hidtl.OP_RELEASE_ALL)]
    keys = [Rec(0, hidtl.OP_KEY_DOWN, hidtl.KEYS["A"]), Rec(0, hidtl.OP_NOP)]
    assert hidtl.mode_error(pads, "xinput") is None and hidtl.mode_error(keys, "hid") is None
    assert "第 1 条记录" in hidtl.mode_error(pads, "hid")
    assert "第 1 条记录" in hidtl.mode_error(keys, "xinput")
    assert hidtl.mode_error([Rec(0, hidtl.OP_NOP), Rec(0, hidtl.OP_RELEASE_ALL)], "xinput") is None


def test_batch_len_keeps_stick_pair():
    recs = [hidtl.pad_down("a")] + hidtl.pad_stick("left", 5, 5) + [hidtl.pad_up("a")]
    assert ops.batch_len(recs, 0, 2) == 1     # 不停在 PAD_STICK_X 上
    assert ops.batch_len(recs, 0, 3) == 3


@pytest.mark.parametrize("v, want", [(1.0, 32767), (-1.0, -32768), (0.5, 16384), (0, 0), (1, 32767),
                                     (500.0, 500), (-32768, -32768)])
def test_stick_value(v, want):
    assert pad.stick_value(v) == want


@pytest.mark.parametrize("v, want", [(1.0, 255), (0.5, 128), (0, 0), (200.0, 200)])
def test_trigger_value(v, want):
    assert pad.trigger_value(v) == want


def test_build():
    assert pad.build("press", ["b"]) == [hidtl.pad_down("b"), hidtl.pad_up("b", dt=pad.HOLD_MS)]
    assert pad.build("trigger", ["lt", "1.0"], hold_ms=200) == [hidtl.pad_trigger("lt", 255),
                                                                  hidtl.pad_trigger("lt", 0, dt=200)]
    assert pad.build("stick", ["right", "0", "1.0"]) == hidtl.pad_stick("right", 0, 32767)
    assert pad.build("neutral", []) == [Rec(0, hidtl.OP_RELEASE_ALL)]
    with pytest.raises(StickError) as e:
        pad.build("press", [])
    assert e.value.code == "bad_args"
    with pytest.raises(StickError) as e:
        pad.build("press", ["home"])
    assert e.value.code == "bad_action"


# ---- 假设备：模式切换、闸门、手柄状态 ----

def test_usb_xinput_mode(xclient):
    st = ops.hid_state(xclient)
    assert st["usb"] == "xinput" and st["mounted"] is True
    assert st["pad"] == {"buttons": [], "lt": 0, "rt": 0, "lx": 0, "ly": 0, "rx": 0, "ry": 0,
                         "rumble": [0, 0], "led": 0}
    assert xclient.info()["hid"]["usb"] == "xinput"


def test_hid_mode_has_no_pad(client):
    assert ops.hid_state(client)["pad"] is None


def test_pad_records_rejected_in_hid_mode(client):
    ops.hid_arm(client)
    with pytest.raises(StickError) as e:
        ops.hid_play(client, [hidtl.pad_down("a")])
    assert e.value.code == "wrong_usb_mode" and "xinput" in str(e.value)


def test_keyboard_rejected_in_xinput(xclient):
    ops.hid_arm(xclient)
    with pytest.raises(StickError) as e:
        ops.hid_play(xclient, [Rec(0, hidtl.OP_KEY_DOWN, hidtl.KEYS["A"])])
    assert e.value.code == "wrong_usb_mode"
    with pytest.raises(StickError) as e:
        ops.hid_send(xclient, [{"tap": "A"}])
    assert e.value.code == "wrong_usb_mode"
    ops.hid_send(xclient, [{"wait": 10}])   # wait 两边都行


def test_pad_state_follows_records(xclient):
    ops.hid_arm(xclient)
    pad.play(xclient, [hidtl.pad_down("a"), hidtl.pad_down("lb"), hidtl.pad_trigger("rt", 200)]
             + hidtl.pad_stick("left", 1000, -2000) + hidtl.pad_stick("right", -5, 7))
    st = pad.state(xclient)
    assert st["buttons"] == ["lb", "a"] and st["rt"] == 200 and st["lt"] == 0
    assert (st["lx"], st["ly"], st["rx"], st["ry"]) == (1000, -2000, -5, 7)
    pad.play(xclient, pad.build("neutral", []))
    st = pad.state(xclient)
    assert st["buttons"] == [] and (st["rt"], st["lx"], st["ry"]) == (0, 0, 0)


def test_pad_play_needs_xinput(client):
    with pytest.raises(StickError) as e:
        pad.play(client, [hidtl.pad_down("a")])
    assert e.value.code == "wrong_usb_mode"
    with pytest.raises(StickError) as e:
        pad.state(client)
    assert e.value.code == "wrong_usb_mode"


def test_lock_centres_pad(xclient):
    ops.hid_arm(xclient)
    pad.play(xclient, [hidtl.pad_down("y")] + hidtl.pad_stick("left", 30000, 0))
    ops.hid_lock(xclient)
    st = pad.state(xclient)
    assert st["buttons"] == [] and st["lx"] == 0 and not st["armed"]


def test_switch_back_to_hid(xclient, fake, key):
    ops.usb_mode(xclient, "hid")
    time.sleep(0.6)
    st = ops.hid_state(Client(fake.url, key, timeout=5))
    assert st["usb"] == "hid" and st["pad"] is None
