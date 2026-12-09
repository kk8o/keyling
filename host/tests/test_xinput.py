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
    assert st["pad"] == {"buttons": [], "lt": 0, "rt": 0, "lx": 0, "ly": 0, "rx": 0, "ry": 0, "segs": [],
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


# ---- 手柄动作 JSON（hidtl.from_pad_actions；docs/pad-actions.md 第 3、4、7 节，第一步的基本动作） ----

def test_from_pad_actions_records():
    recs = hidtl.from_pad_actions([{"btn": "A", "dur": 80}, {"trigger": "rt", "value": 1},
                                   {"stick": "left", "x": 1, "y": 0, "dur": 32}, {"neutral": True}])
    ops_ = [r.op for r in recs]
    assert ops_[0] == hidtl.OP_PAD_DOWN and recs[0].dt == 0 and recs[0].a == hidtl.PAD_BUTTONS["a"]
    up = ops_.index(hidtl.OP_PAD_UP)
    assert recs[up].dt == 80                                  # 松开在按下之后 80 ms
    trig = recs[ops_.index(hidtl.OP_PAD_TRIGGER)]
    assert (trig.dt, trig.a, trig.b) == (0, 1, 255)           # 和松开同一毫秒：dt 0，设备放进同一份报告
    k = ops_.index(hidtl.OP_PAD_SEG)                          # 32 ms 滑过去：一个 ramp 片段，不再逐点采样
    assert (recs[k].a, recs[k].b, recs[k].c) == (hidtl.PAD_CH_LEFT, hidtl.CURVE_RAMP, 3)
    assert [d.a | d.b << 8 for d in recs[k + 1:k + 4]] == [32767, 0, 32]
    assert recs[-1].op == hidtl.OP_RELEASE_ALL and recs[-1].dt == 32
    assert hidtl.scan(recs) is None and hidtl.decode(hidtl.encode(recs)) == recs


def test_from_pad_actions_frames_do_not_drift():
    # 60 帧的一帧 = 50 拍 = 16.67 ms：按绝对时刻五入，6 次 1 帧正好 100 ms（各自取整会是 102）
    recs = hidtl.from_pad_actions([x for _ in range(6) for x in ({"btn_down": "a"}, {"wait": "1f"})] + [{"btn_up": "a"}])
    edges = [r for r in recs if r.op in (hidtl.OP_PAD_DOWN, hidtl.OP_PAD_UP)]
    assert [r.dt for r in edges] == [0, 17, 16, 17, 17, 16, 17] and sum(r.dt for r in recs) == 100
    assert hidtl.from_pad_actions([{"btn": "a"}])[1].dt == 67            # 默认按 4 帧
    assert hidtl.from_pad_actions([{"btn": "a"}], fps=30)[1].dt == 133   # 帧随 fps 走


def test_from_pad_actions_circle_and_mash():
    recs = hidtl.from_pad_actions([{"circle": "right", "turns": 2, "dur": 1000, "r": 0.5},
                                   {"mash": "x", "hz": 10, "dur": 300}])
    seg = recs[0]
    assert (seg.a, seg.b & 0x0F, seg.c) == (hidtl.PAD_CH_RIGHT, hidtl.CURVE_OSC, 8)
    p = [d.a | d.b << 8 for d in recs[1:9]]
    assert p[0] == 500 and p[1] == 1000 and p[3] == p[6] == 16384        # 周期 = 时长 / 圈数；半径 0.5
    mash = recs[9]
    assert (mash.dt, mash.a, mash.b, mash.c) == (1000, hidtl.PAD_BUTTONS["x"], hidtl.CURVE_OSC, 2)
    assert recs[10].a | recs[10].b << 8 == 100 and recs[11].a | recs[11].b << 8 == 300
    assert recs[-1].op == hidtl.OP_NOP and recs[-1].dt == 300            # 末尾补等待：执行完 = 动作做完
    until = hidtl.from_pad_actions([{"circle": "left", "period": 800, "dur": "until"}])
    assert until[2].a | until[2].b << 8 == hidtl.DUR_UNTIL
    assert hidtl.pad_plan([{"mash": "a", "dur": "until"}])["until"] is True


@pytest.mark.parametrize("bad, hint", [
    ([{"btn": "z"}], "第 1 个动作"), ([{"trigger": "rt", "value": 2}], "第 1 个动作"),
    ([{"stick": "left", "x": 0}], "第 1 个动作"), ([{"btn": "a", "dur": 70000}], "65534"),
    ([{"tap": "A"}], "第 1 个动作"), ("a", "列表"), ([{"btn": "a", "ms": 60}], "没有字段"),
    ([{"stick": "left", "dir": "up", "x": 0, "y": 1}], "二选一"), ([{"stick": "left", "dir": "upp"}], "没有方向"),
    ([{"mash": "a", "hz": 40, "dur": 100}], "hz"), ([{"mash": "a", "dur": "until"}, {"btn": "b"}], "最后一步"),
    ([{"circle": "left", "dur": "until"}], "period"), ([{"wait": "2x"}], "帧数"),
])
def test_from_pad_actions_rejects(bad, hint):
    with pytest.raises(ValueError, match=hint):
        hidtl.from_pad_actions(bad)


def test_pad_action_options():
    with pytest.raises(ValueError, match="fps"):
        hidtl.from_pad_actions([{"btn": "a"}], fps=50)
    with pytest.raises(ValueError, match="deadzone"):
        hidtl.from_pad_actions([{"btn": "a"}], deadzone="big")
    dz = hidtl.from_pad_actions([{"stick": "left", "dir": "up", "r": 0.5}], deadzone="xinput")
    assert dz[0].op == hidtl.OP_PAD_SEG and dz[0].b == hidtl.CURVE_HOLD + 16 * hidtl.SEG_DEADZONE


# ---- 片段记录的成组校验（同固件 hid_timeline_scan） ----

def test_scan_groups():
    ramp = hidtl.pad_ramp("left", (1000, -1000), 100)
    assert hidtl.scan(ramp) is None
    assert "前面要有 pad_seg" in hidtl.scan(ramp[1:])[1]
    assert "不够" in hidtl.scan(ramp[:-1])[1]
    assert hidtl.scan([Rec(0, hidtl.OP_PAD_SEG, 12, hidtl.CURVE_RAMP, 3)] + ramp[1:])[1] == "按钮不能 ramp"
    assert "条数" in hidtl.check(Rec(0, hidtl.OP_PAD_SEG, hidtl.PAD_CH_LEFT, hidtl.CURVE_OSC, 3))
    assert "dt" in hidtl.check(Rec(5, hidtl.OP_PAD_DATA, 1, 2, 3))
    short = [Rec(0, hidtl.OP_PAD_SEG, 12, hidtl.CURVE_OSC, 2), Rec(0, hidtl.OP_PAD_DATA, 1), Rec(0, hidtl.OP_PAD_DATA, 10)]
    assert "周期" in hidtl.scan(short)[1]
    with pytest.raises(ValueError, match="扳机"):
        hidtl.pad_ramp("lt", 300, 10)
    with pytest.raises(ValueError, match="第 1 条记录"):
        hidtl.encode(ramp[:-1])


def test_batch_len_keeps_segment_group():
    recs = [Rec(0, hidtl.OP_NOP)] + hidtl.pad_ramp("left", (1, 2), 50) + [Rec(0, hidtl.OP_NOP)]
    assert ops.batch_len(recs, 0, 2) == 1          # 停在 pad_seg 上：整组留到下一批
    assert ops.batch_len(recs, 0, 3) == 1 and ops.batch_len(recs, 0, 4) == 1
    assert ops.batch_len(recs, 0, 5) == 5 and ops.batch_len(recs, 1, 4) == 4


# ---- 引擎的参考实现（同固件 hid_pad.c） ----

def _state_at(recs, t_ms):
    sim = hidtl.PadSim()
    sim.feed(recs, 0)
    return sim.state(t_ms * 1000)


def test_engine_ramp_linear_and_smooth():
    lin = hidtl.pad_ramp("left", (32767, -32768), 100)
    assert _state_at(lin, 0)["lx"] == 0
    assert (_state_at(lin, 50)["lx"], _state_at(lin, 50)["ly"]) == (16384, -16384)
    assert _state_at(lin, 100)["lx"] == 32767 and _state_at(lin, 5000)["ly"] == -32768
    smooth = hidtl.pad_ramp("left", (32000, 0), 100, smooth=True)
    assert _state_at(smooth, 25)["lx"] < 8000 and _state_at(smooth, 50)["lx"] == 16000 and _state_at(smooth, 75)["lx"] > 24000
    trig = hidtl.pad_ramp("rt", 200, 40)
    assert _state_at(trig, 20)["rt"] == 100 and _state_at(trig, 40)["rt"] == 200


def test_engine_ramp_starts_from_current_value():
    recs = hidtl.pad_stick("left", 20000, 0) + hidtl.pad_ramp("left", (0, 0), 100, dt=10)
    assert _state_at(recs, 5)["lx"] == 20000 and _state_at(recs, 60)["lx"] == 10000   # 从接管那一刻的值出发


def test_engine_circle():
    cw = hidtl.from_pad_actions([{"circle": "right", "turns": 1, "dur": 1000}])
    q = lambda t: (_state_at(cw, t)["rx"], _state_at(cw, t)["ry"])   # noqa: E731
    assert q(0) == (32767, 0) and q(250) == (0, -32767) and q(500) == (-32767, 0) and q(750) == (0, 32767)   # 顺时针：右 → 下
    assert q(1000) == (32767, 0) and q(3000) == (32767, 0)           # 结束停在终点
    ccw = hidtl.from_pad_actions([{"circle": "left", "turns": 0.5, "cw": False, "dur": 400, "from": "up", "r": 0.5}])
    assert (_state_at(ccw, 0)["lx"], _state_at(ccw, 0)["ly"]) == (0, 16384)
    assert (_state_at(ccw, 200)["lx"], _state_at(ccw, 200)["ly"]) == (-16384, 0)   # 逆时针：上 → 左


def test_engine_mash_and_until():
    one = hidtl.PadSim()                         # 同一个引擎按时间往后读（每读一次算交出一份报告）
    one.feed(hidtl.from_pad_actions([{"mash": "a", "hz": 10, "dur": 250}]), 0)
    seen = [bool(one.state(t * 1000)["buttons"] & 0x1000) for t in (0, 40, 60, 99, 100, 149, 150, 240, 250, 400)]
    assert seen == [True, True, False, False, True, True, False, True, False, False]
    sim = hidtl.PadSim()
    sim.feed(hidtl.from_pad_actions([{"mash": "b", "hz": 5, "dur": "until"}]), 0)
    assert sim.state(60_000_050)["buttons"] == 0x2000
    assert sim.eng.segs(60_000_050) == [{"ch": "b", "curve": "osc", "left_ms": None}]


def test_engine_deadzone_mapping():
    recs = hidtl.from_pad_actions([{"stick": "left", "dir": "right", "r": 0.5}, {"stick": "right", "x": 0, "y": 0}],
                                  deadzone="xinput")
    st = _state_at(recs, 1)
    dz = hidtl.PAD_DEADZONE[0]
    assert st["lx"] == dz + 16384 * (32767 - dz) // 32767 and st["ly"] == 0   # |v| → dz + |v|(1 − dz)
    assert (st["rx"], st["ry"]) == (0, 0)                                      # 0 还是 0
    assert _state_at(hidtl.from_pad_actions([{"stick": "left", "dir": "right", "r": 0.5}]), 1)["lx"] == 16384


def test_engine_same_moment_and_edge():
    sim = hidtl.PadSim()
    sim.feed(hidtl.pad_stick("left", 100, 200) + [hidtl.pad_down("a"), hidtl.pad_trigger("rt", 9)], 0)
    assert sim.state(0) == {"buttons": 0x1000, "lt": 0, "rt": 9, "lx": 100, "ly": 200, "rx": 0, "ry": 0}   # 同一刻：一份报告
    sim.feed([hidtl.pad_down("x"), hidtl.pad_up("x")], 1000)
    assert sim.state(1000)["buttons"] == 0x5000      # 两份报告之间按下又松开：先出按下
    assert sim.state(2000)["buttons"] == 0x1000      # 下一份再松开


def test_fake_replace_freezes_or_keeps(xclient):
    ops.hid_arm(xclient)
    circle = hidtl.encode(hidtl.from_pad_actions([{"circle": "right", "turns": 4, "dur": 4000}]))
    xclient.hid_timeline(circle)
    time.sleep(0.15)
    assert pad.state(xclient)["segs"] == [{"ch": "right", "curve": "osc", "left_ms": pytest.approx(3850, abs=150)}]
    xclient.hid_timeline(hidtl.encode([hidtl.pad_down("a")]), replace=True)      # 替换：正在转的圈停在当时的位置
    st1 = pad.state(xclient)
    time.sleep(0.1)
    st2 = pad.state(xclient)
    assert st1["segs"] == [] and st1["buttons"] == ["a"] and (st1["rx"], st1["ry"]) == (st2["rx"], st2["ry"]) != (0, 0)
    xclient.hid_timeline(circle)
    time.sleep(0.05)
    xclient.hid_timeline(hidtl.encode([hidtl.pad_up("a")]), replace="keep")      # keep：接着转
    st1 = pad.state(xclient)
    time.sleep(0.1)
    st2 = pad.state(xclient)
    assert st1["segs"] and st1["buttons"] == [] and (st1["rx"], st1["ry"]) != (st2["rx"], st2["ry"])
    with pytest.raises(StickError) as e:
        xclient.request("POST", "/v1/hid/timeline?replace=2", body=hidtl.encode([hidtl.pad_up("a")]))
    assert e.value.code == "bad_args"
    ops.hid_lock(xclient)
    assert pad.state(xclient)["segs"] == [] and pad.state(xclient)["rx"] == 0


def test_pad_send_waits_for_segments(xclient):
    ops.hid_arm(xclient)
    t0 = time.monotonic()
    r = pad.send(xclient, [{"stick": "left", "dir": "up", "dur": 300}])
    assert time.monotonic() - t0 >= 0.28 and r["ms"] == 300 and r["until"] is False
    assert pad.state(xclient)["ly"] == 32767 and pad.state(xclient)["segs"] == []
    r = pad.send(xclient, [{"btn": "b"}], replace=True)
    assert r["replace"] is True and pad.state(xclient)["buttons"] == []


def test_engine_matches_formula_spotchecks():
    # 对照样例的种子：改引擎算式（固件 hid_pad.c 与 hidtl.PadEngine）必须两边一起改
    recs = hidtl.pad_osc_stick("left", 800, 3200, x=(100, 30000, 1, 0), y=(-200, 20000, 2, 8192), fade=(0, 255))
    got = [(_state_at(recs, t)["lx"], _state_at(recs, t)["ly"]) for t in (0, 137, 800, 1601, 3199, 3200)]
    # t = 800：相位回到 0，渐变到 1/4 → y = −200 + 20000 × sin 45° × 0.25 = 3336；t = 3200：渐变满 → 13942
    assert got == [(100, -200), (1228, -26), (100, 3336), (215, 6982), (-176, 13695), (100, 13942)], got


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


def test_sin_table_in_sync():
    """设备的 hid_pad_sin.inc 与主机的 pad_sin.py 是同一张表（tools/gen_pad_tables.py 生成）。"""
    import subprocess
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    r = subprocess.run([sys.executable, str(root / "tools" / "gen_pad_tables.py"), "--check"], capture_output=True)
    assert r.returncode == 0, r.stdout.decode("utf-8", "replace")
    from stick.pad_sin import SIN_Q

    assert len(SIN_Q) == 1025 and SIN_Q[0] == 0 and SIN_Q[512] == 23170 and SIN_Q[1024] == 32767


# ---- 动作全集、对照样例、「一直做下去」的持有（docs/pad-actions.md 第 3–7、11 节） ----

def test_pad_vectors_up_to_date():
    """web/test/pad_vectors.json 与 pad_eval_vectors.json 由 tools/gen_pad_vectors.py 从 hidtl 生成：改了展开或引擎要重新生成。"""
    import subprocess
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    r = subprocess.run([sys.executable, str(root / "tools" / "gen_pad_vectors.py"), "--check"], capture_output=True)
    assert r.returncode == 0, r.stdout.decode("utf-8", "replace")


def test_async_is_together():
    a = [{"stick": "left", "dir": "up"}, {"circle": "right", "turns": 1, "dur": 4000, "r": 0.6, "async": True},
         {"mash": "a", "hz": 2, "dur": 4000}, {"stick": "left", "x": 0, "y": 0}]
    b = [{"together": [[{"stick": "left", "dir": "up"}, {"wait": 4000}, {"stick": "left", "x": 0, "y": 0}],
                       [{"circle": "right", "turns": 1, "dur": 4000, "r": 0.6}], [{"mash": "a", "hz": 2, "dur": 4000}]]}]
    assert hidtl.encode(hidtl.from_pad_actions(a)) == hidtl.encode(hidtl.from_pad_actions(b))
    assert hidtl.pad_plan(a)["ms"] == 4000


def test_motion_hit_lands_on_last_step():
    plan = hidtl.pad_plan([{"motion": "left", "seq": "236", "hit": "x"}])
    steps = [(e["t"], e["ch"], e.get("value", (e.get("x"), e.get("y")))) for e in plan["steps"]]
    assert steps == [(0, "left", (0, -32768)), (33, "left", (23170, -23170)), (67, "left", (32767, 0)), (67, "x", 1),
                     (100, "left", (0, 0)), (133, "x", 0)]          # → 和 X 同一毫秒：同一份报告
    assert plan["ms"] == 133


def test_takeover_and_until_in_background():
    recs = hidtl.from_pad_actions([{"circle": "right", "period": 400, "dur": "until", "async": True},
                                   {"wait": 250}, {"stick": "right", "dir": "left"}])
    sim = hidtl.PadSim()
    sim.feed(recs, 0)
    assert sim.state(100_000)["ry"] == -32767 and sim.eng.segs(100_000)[0]["left_ms"] is None   # 顺时针转了四分之一圈
    st = sim.state(300_000)
    assert (st["rx"], st["ry"]) == (-32768, 0) and sim.eng.segs(300_000) == []                  # 后开始的接管
    assert hidtl.pad_plan([{"circle": "right", "period": 400, "dur": "until", "async": True}, {"btn": "a"}])["until"] is True


def test_macro_steps_repeat_and_label():
    recs = hidtl.from_pad_actions([{"repeat": 3, "steps": [{"flick": "left", "dir": "down", "label": "下一格"}, {"wait": "9f"}]}],
                                  macro=True)
    assert sum(r.dt for r in recs) == 750 and sum(r.op == hidtl.OP_PAD_STICK for r in recs) == 6
    assert hidtl.pad_action_error({"btn": "a", "label": "x"}) is not None
    assert hidtl.pad_action_error({"btn": "a", "label": "x"}, macro=True) is None


def test_send_dry_run_and_hold(xclient, monkeypatch):
    monkeypatch.setattr(pad, "HOLD_RENEW_S", 1)
    r = pad.send(xclient, [{"btn": "a"}, {"mash": "b", "dur": "until"}], dry_run=True)
    assert r["dry_run"] and r["until"] and r["ms"] == 67 and [e["ch"] for e in r["steps"]] == ["a", "a", "b"]
    ops.hid_arm(xclient, 2)
    r = pad.send(xclient, [{"circle": "right", "period": 300, "dur": "until"}], hold_max=1.2)
    assert r["until"] and r["hold_s"] == 1.2 and pad.holding(xclient) is not None
    time.sleep(0.6)
    st = pad.state(xclient)
    assert st["armed"] and st["segs"] == [{"ch": "right", "curve": "osc", "left_ms": None}]    # 持有者在续租约
    time.sleep(1.4)
    st = pad.state(xclient)
    assert not st["armed"] and st["segs"] == [] and (st["rx"], st["ry"]) == (0, 0)             # 到了最长保持：上锁回中
    assert pad.holding(xclient) is None


def test_replace_ends_hold(xclient, monkeypatch):
    monkeypatch.setattr(pad, "HOLD_RENEW_S", 1)
    ops.hid_arm(xclient, 30)
    pad.send(xclient, [{"mash": "a", "dur": "until"}], hold_max=30)
    assert pad.holding(xclient) is not None
    pad.send(xclient, [{"btn": "b"}], replace=True)          # 换掉：连发已停，不再替它续
    assert pad.holding(xclient) is None and pad.state(xclient)["segs"] == []
    pad.send(xclient, [{"mash": "a", "dur": "until"}], hold_max=30)
    pad.send(xclient, [{"btn": "b"}], replace="keep")        # keep：连发还在，重新计时
    assert pad.holding(xclient) is not None
    pad.release(xclient)
    ops.hid_lock(xclient)


def test_hold_stops_after_emergency_stop(xclient, monkeypatch):
    # 急停（或别人上了锁）之后，替「一直」续租约的线程不能再把设备解锁
    monkeypatch.setattr(pad, "HOLD_RENEW_S", 1)
    ops.hid_arm(xclient, 30)
    pad.send(xclient, [{"circle": "right", "period": 300, "dur": "until"}], hold_max=30)
    assert pad.holding(xclient) is not None
    xclient.hid_disarm()
    time.sleep(1.3)                                          # 等过两次续期的时刻
    st = pad.state(xclient)
    assert not st["armed"] and st["segs"] == [] and pad.holding(xclient) is None


# ---- 设备上的展开（apps/macro/pad.lua）与主机逐字节相同（对照样例 web/test/pad_vectors.json） ----

def _lua_pad():
    lupa = pytest.importorskip("lupa")
    from pathlib import Path

    from lupa import lua54

    lua = lua54.LuaRuntime(unpack_returned_tuples=True)
    lua.execute("json = {object = {}, null = setmetatable({}, {__tostring = function() return 'null' end})}")
    root = Path(__file__).resolve().parents[2]
    pad_mod = lua.execute((root / "apps" / "macro" / "pad.lua").read_text(encoding="utf-8"))
    g = lua.globals()

    def to_lua(o):
        if o is None:
            return g.json.null
        if isinstance(o, dict):
            t = lua.table()
            for k, v in o.items():
                t[k] = to_lua(v)
            if not o:
                g.setmetatable(t, g.json.object)
            return t
        if isinstance(o, list):
            return lua.table(*[to_lua(x) for x in o])
        if isinstance(o, float) and o.is_integer() and abs(o) < 2 ** 53:
            return int(o)          # 同设备：整数值的小数读成 Lua 整数
        return o

    # 记录是二进制串，交给 Python 会按 UTF-8 解坏：在 Lua 里转成十六进制
    tohex = lua.eval("function(m, c) return (m.records(c):gsub('.', function(x) return string.format('%02x', x:byte()) end)) end")

    both = lua.eval("function(m, a, o) local c, e = m.compile(a, o) return c, e end")   # 成功时也回两个值

    def compile_(actions, **opt):
        c, err = both(pad_mod, to_lua(actions), to_lua(opt))
        if c is None:
            return None, err
        return {"hex": tohex(pad_mod, c), "ms": c.ms, "until": c["until"]}, None

    return compile_


def test_lua_pad_matches_vectors():
    import json
    from pathlib import Path

    compile_ = _lua_pad()
    cases = json.loads((Path(__file__).resolve().parents[2] / "web" / "test" / "pad_vectors.json").read_text(encoding="utf-8"))["cases"]
    assert len(cases) > 60
    for c in cases:
        opt = {k: c[k] for k in ("fps", "deadzone", "macro") if k in c}
        got, err = compile_(c["actions"], **opt)
        if c.get("error"):
            assert got is None, f"{c['name']}：设备上的展开本该拒绝"
        else:
            assert err is None, f"{c['name']}：{err}"
            assert (got["hex"], got["ms"], got["until"]) == (c["hex"], c["ms"], c["until"]), c["name"]
