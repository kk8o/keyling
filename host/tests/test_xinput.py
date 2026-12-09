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
                         "rumble": [0, 0], "led": 0, "probe": None}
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


# ---- 轮询探针与轮询率统计 ----

def test_pad_probe_needs_xinput(client):
    ops.hid_arm(client)
    with pytest.raises(StickError) as e:          # hid 模式没有手柄
        client.pad_probe(1000)
    assert e.value.code == "wrong_usb_mode"


def test_pad_probe_route(xclient):
    with pytest.raises(StickError) as e:          # 没解锁
        xclient.pad_probe(1000)
    assert e.value.code == "hid_locked"
    ops.hid_arm(xclient)
    for bad in (99, 10001):
        with pytest.raises(StickError) as e:
            xclient.pad_probe(bad)
        assert e.value.code == "bad_args"
    r = xclient.pad_probe(2000)
    assert r["ok"] and r["ms"] == 2000
    assert pad.state(xclient)["probe"] == {"seq": r["seq"], "sent": 2000, "ms": 2000}


def test_rate_stats():
    ms = 1_000_000
    stamps = [i * ms for i in range(1001)]                      # 1000 个 1 毫秒的间隔
    stamps[500:] = [t + 9 * ms for t in stamps[500:]]           # 中间一次 10 毫秒的卡顿
    stamps.insert(200, stamps[199] + 200_000)                  # 一个 0.2 毫秒的短间隔（不计）
    r = pad.rate_stats(stamps, 200_000, 1.0)
    assert r["reports"] == 1002 and r["filtered_short"] == 1 and r["intervals"] == 1000
    assert r["p50_ms"] == 1.0 and r["max_ms"] == 10.0 and r["outliers"] == 1 and r["worst_outlier_ms"] == 10.0
    assert 980 < r["hz"] < 1000 and r["poll_hz"] == 200_000
    assert pad.rate_stats([1, 2], 10, 1.0)["hz"] is None


def test_pad_rate_bad_args(client):
    for kw in ({"mode": "bluetooth"}, {"seconds": 0.5}, {"seconds": 12}, {"interval_ms": 2}):
        with pytest.raises(StickError) as e:
            pad.pad_rate(client, **kw)
        assert e.value.code == "bad_args"


def test_switch_refused_while_armed(client):
    ops.hid_arm(client)
    with pytest.raises(StickError) as e:
        ops.usb_mode(client, "xinput")
    assert e.value.code == "busy"
    ops.hid_lock(client)
    assert ops.usb_mode(client, "xinput")["ok"]


def test_switch_back_to_hid(xclient, fake, key):
    ops.usb_mode(xclient, "hid")
    time.sleep(0.6)
    st = ops.hid_state(Client(fake.url, key, timeout=5))
    assert st["usb"] == "hid" and st["pad"] is None


# ---- 手柄动作 JSON（hidtl.from_pad_actions，stick pad-send / MCP stick_pad_send 用；12-09） ----

def test_from_pad_actions_records():
    recs = hidtl.from_pad_actions([{"btn": "A", "ms": 80}, {"trigger": "rt", "value": 1},
                                   {"stick": "left", "x": 1, "y": 0, "ms": 32}, {"neutral": True}])
    ops_ = [r.op for r in recs]
    assert ops_[0] == hidtl.OP_PAD_DOWN and recs[0].dt == 0 and recs[0].a == hidtl.PAD_BUTTONS["a"]
    up = ops_.index(hidtl.OP_PAD_UP)
    assert sum(r.dt for r in recs[1:up + 1]) == 80            # 松开在按下之后 80 ms
    trig = recs[ops_.index(hidtl.OP_PAD_TRIGGER)]
    assert (trig.a, trig.b & 0xFF) == (1, 255)
    sx = [r for r in recs if r.op == hidtl.OP_PAD_STICK_X]
    assert len(sx) == 4 and [r.dt for r in sx[1:]] == [8, 8, 8]   # 32 ms 滑过去：每 8 ms 一步
    assert hidtl.stick_value(sx[-1].b, sx[-1].c) == 32767
    assert recs[-1].op == hidtl.OP_RELEASE_ALL
    assert all(hidtl.check(r) is None for r in recs)        # 每条都过固件同款的记录校验


def test_from_pad_actions_glide_starts_where_stick_was():
    recs = hidtl.from_pad_actions([{"stick": "left", "x": 1, "y": 0}, {"stick": "left", "x": -1, "y": 0, "ms": 16}])
    xs = [hidtl.stick_value(r.b, r.c) for r in recs if r.op == hidtl.OP_PAD_STICK_X]
    assert xs == [32767, 0, -32768]                           # 从 1 滑到 −1：中点 0


@pytest.mark.parametrize("bad, hint", [
    ([{"btn": "z"}], "第 1 个动作"), ([{"trigger": "rt", "value": 2}], "第 1 个动作"),
    ([{"stick": "left", "x": 0}], "第 1 个动作"), ([{"btn": "a", "ms": 6000}], "5000"),
    ([{"tap": "A"}], "第 1 个动作"), ("a", "列表"),
])
def test_from_pad_actions_rejects(bad, hint):
    with pytest.raises(ValueError, match=hint):
        hidtl.from_pad_actions(bad)


def test_pad_send_drives_fake(xclient):
    ops.hid_arm(xclient)
    r = pad.send(xclient, [{"btn_down": "x"}, {"trigger": "lt", "value": 0.5}, {"stick": "right", "x": 0, "y": 1}])
    assert r["actions"] == 3
    st = pad.state(xclient)
    assert st["buttons"] == ["x"] and st["lt"] == 128 and st["ry"] == 32767
    with pytest.raises(StickError) as e:
        pad.send(xclient, [{"btn": "nope"}])
    assert e.value.code == "bad_action"


def test_pad_send_needs_xinput(client):
    ops.hid_arm(client)
    with pytest.raises(StickError) as e:
        pad.send(client, [{"btn": "a"}])
    assert e.value.code == "wrong_usb_mode"
