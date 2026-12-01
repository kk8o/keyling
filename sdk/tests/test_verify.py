"""本机核对（stick_sdk.verify）：合成 Raw Input 事件测 expected / compare；run 接入用假设备 + 注入的事件源。"""
import sys

import pytest

from stick import hidtl
from stick.client import StickError
from stick.hidtl import (KEYS, MODS, OP_BTN_DOWN, OP_BTN_UP, OP_KEY_DOWN, OP_KEY_UP, OP_MOVE, OP_NOP,
                         OP_RELEASE_ALL, Rec)
from stick_sdk import verify as V
from stick_sdk.compile import Caps
from stick_sdk.plan import Plan
from stick_sdk.run import Session
from stick_sdk.screen import Display, FakeBackend, Rect, Screen

PRIMARY = Rect(0, 0, 1920, 1080)
SHIFT, CTRL, A, B, S = 0x10, 0x11, 0x41, 0x42, 0x53


def key(vk, up, t=0.0, make=0):
    return {"t": t, "kind": "key", "vkey": vk, "make": make, "up": up}


def mouse(dx=0, dy=0, buttons=0, absolute=False, t=0.0):
    return {"t": t, "kind": "mouse", "dx": dx, "dy": dy, "abs": absolute, "buttons": buttons}


def synth(exp: V.Expected, t0=1000.0) -> list[dict]:
    """期望 → 理想的 Raw Input 事件（键、鼠标键按帧时刻；绝对点 × 2；相对位移一次给总和）。"""
    flags = {name: (d, u) for name, d, u in V.BUTTON_FLAGS}
    evs = []
    for (vk, up), g in zip(exp.keys, exp.key_groups):
        evs.append(key(vk, up, t0 + exp.frames[g].ms / 1000))
    for (name, up), g in zip(exp.buttons, exp.button_groups):
        evs.append(mouse(buttons=flags[name][up], t=t0 + exp.frames[g].ms / 1000))
    evs += [mouse(x * 2, y * 2, absolute=True, t=t0) for x, y in exp.abs_points]
    if exp.rel != (0, 0):
        evs.append(mouse(*exp.rel, t=t0))
    return sorted(evs, key=lambda e: e["t"])


def shift_a():
    return [Rec(0, OP_KEY_DOWN, KEYS["A"], MODS["shift"]), Rec(30, OP_KEY_UP, KEYS["A"])]


# ---- 映射表 ----
def test_usage_to_vk_table():
    assert V.USAGE_VK[KEYS["A"]] == 0x41 and V.USAGE_VK[KEYS["Z"]] == 0x5A
    assert V.USAGE_VK[KEYS["0"]] == 0x30 and V.USAGE_VK[KEYS["9"]] == 0x39
    assert V.USAGE_VK[KEYS["F1"]] == 0x70 and V.USAGE_VK[KEYS["F12"]] == 0x7B
    assert V.USAGE_VK[KEYS["F13"]] == 0x7C and V.USAGE_VK[KEYS["F24"]] == 0x87
    assert V.USAGE_VK[KEYS["LSHIFT"]] == V.USAGE_VK[KEYS["RSHIFT"]] == 0x10
    assert V.USAGE_VK[KEYS["RCTRL"]] == 0x11 and V.USAGE_VK[KEYS["RALT"]] == 0x12
    assert V.USAGE_VK[KEYS["LGUI"]] == 0x5B and V.USAGE_VK[KEYS["RGUI"]] == 0x5C
    assert V.USAGE_VK[KEYS["SLASH"]] == 0xBF and V.USAGE_VK[KEYS["MENU"]] == 0x5D
    assert set(V.USAGE_VK) == set(KEYS.values())          # 键名表里的键都有虚拟键


# ---- expected ----
def test_expected_shift_modifier_first():
    e = V.expected(shift_a())
    assert e.keys == [(SHIFT, False), (A, False), (A, True), (SHIFT, True)]
    assert e.key_groups == [0, 0, 1, 1]                    # 修饰位与主键同一帧
    assert [f.ms for f in e.frames] == [0, 30]


def test_expected_release_all_and_key_up_0():
    recs = [Rec(0, OP_KEY_DOWN, KEYS["LCTRL"]), Rec(30, OP_KEY_DOWN, KEYS["S"]), Rec(30, OP_KEY_UP, 0),
            Rec(10, OP_KEY_DOWN, KEYS["B"]), Rec(10, OP_BTN_DOWN, 0x02), Rec(10, OP_RELEASE_ALL)]
    e = V.expected(recs)
    assert e.keys == [(CTRL, False), (S, False), (S, True), (CTRL, True), (B, False), (B, True)]
    assert e.buttons == [("right", False), ("right", True)]
    assert [f.kind for f in e.frames] == ["key", "key", "key", "key", "mouse", "key", "mouse"]
    rel_all = hidtl.schedule_ms(recs)[-1]
    assert [f.ms for f in e.frames[-2:]] == [rel_all - 8, rel_all - 4]


def test_expected_held_modifier_does_not_repeat():
    """按住 LSHIFT 时再按带 shift 修饰位的键：修饰位不变，不出 Shift 事件。"""
    recs = [Rec(0, OP_KEY_DOWN, KEYS["LSHIFT"])] + shift_a() + [Rec(30, OP_KEY_UP, KEYS["LSHIFT"])]
    assert V.expected(recs).keys == [(SHIFT, False), (A, False), (A, True), (SHIFT, True)]


def test_expected_segments_and_abs_points():
    seg1 = hidtl.moveto(100, 200) + hidtl.moveto(100, 200, 8) + hidtl.moveto(0, 0, 8)
    seg2 = [Rec(0, OP_MOVE, 0, 5, -3), Rec(8, OP_MOVE, 0, -1, 0)]
    e = V.expected([seg1, seg2])
    assert e.abs_points == [(100, 200), (0, 1)]           # 重复的去掉，(0,0) → (0,1)
    assert e.rel == (4, -3)
    assert [(f.seg, f.ms) for f in e.frames] == [(0, 0), (0, 16), (1, 0), (1, 8)]


# ---- compare：键 ----
def test_keys_ok_with_autorepeat_and_same_frame_order():
    e = V.expected(shift_a())
    evs = [key(A, False, 0.0), key(SHIFT, False, 0.0),           # 同一帧，顺序不同
           key(A, False, 0.5), key(A, False, 0.53),              # 自动连发
           key(SHIFT, True, 0.6), key(A, True, 0.6)]
    v = V.compare(e, evs)
    assert v["ok"] is True
    assert v["keys"] == {"ok": True, "planned": 4, "seen": 4, "first_diff": None}


def test_keys_missing_one_first_diff():
    recs = []
    for ch in "ab":
        recs += [Rec(30, OP_KEY_DOWN, KEYS[ch.upper()]), Rec(30, OP_KEY_UP, KEYS[ch.upper()])]
    e = V.expected(recs)
    v = V.compare(e, [key(A, False), key(A, True), key(B, True)])
    assert v["ok"] is False and v["keys"]["ok"] is False
    assert v["keys"]["planned"] == 4 and v["keys"]["seen"] == 3
    assert v["keys"]["first_diff"] == {"index": 2, "planned": "B down", "seen": "B up"}


def test_keys_extra_and_ignored_fake_shift():
    e = V.expected(shift_a())
    evs = synth(e) + [key(0xFF, False), key(B, False, 2000.0)]
    v = V.compare(e, evs)
    assert v["keys"]["first_diff"] == {"index": 4, "planned": None, "seen": "B down"}
    assert "0xFF" in v["note"]


# ---- compare：鼠标键、指针 ----
def test_buttons():
    recs = [Rec(0, OP_BTN_DOWN, 0x01), Rec(30, OP_BTN_UP, 0x01), Rec(30, OP_BTN_DOWN, 0x08), Rec(30, OP_RELEASE_ALL)]
    e = V.expected(recs)
    assert e.buttons == [("left", False), ("left", True), ("back", False), ("back", True)]
    good = [mouse(buttons=0x001), mouse(buttons=0x002), mouse(buttons=0x040), mouse(buttons=0x080)]
    assert V.compare(e, good)["buttons"] == {"ok": True, "planned": 4, "seen": 4, "first_diff": None}
    bad = V.compare(e, [mouse(buttons=0x001), mouse(buttons=0x002), mouse(buttons=0x004)])
    assert bad["ok"] is False and bad["buttons"]["first_diff"] == {"index": 2, "planned": "back down",
                                                                    "seen": "right down"}


def test_abs_points_error():
    recs = hidtl.moveto(1000, 2000) + hidtl.moveto(0, 0, 8) + hidtl.moveto(32767, 32767, 8)
    e = V.expected(recs)
    evs = [mouse(2002, 3998, absolute=True), mouse(0, 2, absolute=True), mouse(65535, 65534, absolute=True)]
    p = V.compare(e, evs)["pointer"]
    assert p["ok"] is True and p["abs_points"] == p["abs_seen"] == 3 and p["abs_max_err"] == 1
    far = V.compare(e, [mouse(2010, 4000, absolute=True)] + evs[1:])["pointer"]
    assert far["ok"] is False and far["abs_max_err"] == 5
    short = V.compare(e, evs[:2])["pointer"]
    assert short["ok"] is False and short["abs_seen"] == 2


def test_abs_repeat_dropped_on_seen_side_too():
    e = V.expected(hidtl.moveto(10, 10) + hidtl.moveto(20, 20, 8))
    evs = [mouse(20, 20, absolute=True), mouse(20, 20, absolute=True), mouse(40, 40, absolute=True)]
    assert V.compare(e, evs)["pointer"]["ok"] is True


def test_relative_sum():
    e = V.expected([Rec(0, OP_MOVE, 0, 100, -20), Rec(8, OP_MOVE, 0, 27, 7)])
    ok = V.compare(e, [mouse(60, -10), mouse(67, -3)])["pointer"]
    assert ok["ok"] and ok["rel_planned"] == ok["rel_seen"] == [127, -13]
    bad = V.compare(e, [mouse(60, -10)])
    assert bad["ok"] is False and bad["pointer"]["rel_seen"] == [60, -10]


# ---- compare：时序 ----
def test_timing_stats():
    recs = []
    for _ in range(5):
        recs += [Rec(10, OP_MOVE, 0, 1, 0)]
    e = V.expected(recs)
    assert [f.ms for f in e.frames] == [10, 20, 30, 40, 50]
    lag = [0, 0, 1, 1, 4]                                     # 到达时刻比计划晚多少（ms）
    evs = [mouse(1, 0, t=(f.ms + d) / 1000) for f, d in zip(e.frames, lag)]
    t = V.compare(e, evs)["timing"]
    assert t["frames"] == 5 and t["planned_frames"] == t["seen_frames"] == 5
    assert t["median_ms"] == 0.5 and t["max_ms"] == 3.0       # 间隔误差 0 1 0 3
    assert t["p95_ms"] == 3.0


def test_timing_groups_key_events_and_skips_segment_gap():
    seg1 = shift_a()
    seg2 = [Rec(0, OP_KEY_DOWN, KEYS["B"]), Rec(30, OP_KEY_UP, KEYS["B"])]
    e = V.expected([seg1, seg2])
    evs = [key(SHIFT, False, 0.0), key(A, False, 0.0002), key(A, True, 0.031), key(SHIFT, True, 0.0312),
           key(B, False, 5.0), key(B, True, 5.032)]                # 段间有同步点的空档
    v = V.compare(e, evs)
    assert v["ok"] and v["timing"]["frames"] == 4
    assert v["timing"]["max_ms"] == 2.0 and v["timing"]["median_ms"] == 1.5   # 段间间隔不算
    assert v["note"] is None


def test_timing_count_mismatch_aligns_to_shorter():
    e = V.expected([Rec(10, OP_MOVE, 0, 1, 0) for _ in range(4)])
    v = V.compare(e, [mouse(1, 0, t=0.01), mouse(3, 0, t=0.02)])
    assert v["timing"]["frames"] == 2 and "帧数对不上" in v["note"]
    assert v["pointer"]["rel_seen"] == [4, 0]


# ---- Recorder ----
class FakeSource:
    def __init__(self, events=None, fail=None, make=None):
        self.events = events or []
        self.fail = fail
        self.make = make
        self.started = self.stopped = False

    def start(self):
        if self.fail:
            raise StickError("rawinput_failed", self.fail)
        self.started = True

    def stop(self):
        self.stopped = True

    def snapshot(self):
        return self.make() if self.make else list(self.events)


def test_recorder_skipped_non_windows(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    with V.Recorder() as r:
        pass
    assert r.verify(shift_a()) == {"ok": None, "skipped": "非 Windows，无法用 Raw Input 核对"}


def test_recorder_skipped_listener_fails():
    r = V.Recorder(FakeSource(fail="注册失败")).start()
    r.stop()
    v = r.verify(shift_a())
    assert v["ok"] is None and "注册失败" in v["skipped"]


def test_recorder_no_events_is_skipped():
    with V.Recorder(FakeSource(), settle_s=0) as r:
        pass
    v = r.verify(shift_a())
    assert v["ok"] is None and "没收到" in v["skipped"]
    assert V.Recorder(FakeSource(), settle_s=0).start().verify([])["ok"] is True   # 什么都没发也没收到


def test_recorder_compares():
    src = FakeSource(synth(V.expected(shift_a())))
    with V.Recorder(src, settle_s=0) as r:
        pass
    assert src.started and src.stopped and r.verify(shift_a())["ok"] is True


# ---- run 接入 ----
@pytest.fixture
def scr():
    return Screen(FakeBackend(displays_=[Display(PRIMARY, True)], windows_=[], foreground_=None, cursor_=(5, 5)))


def device_source(dev):
    """假事件源：停止时按假设备实际收到的时间线合成 Raw Input 事件。"""
    return FakeSource(make=lambda: synth(V.expected(dev.timeline_recs())))


def plan(**kw):
    return Plan(**kw).move_to((200, 200)).click().type("Hi!").key("ctrl+s").drag([(300, 300), (400, 320)])


def test_run_verify_ok(fake, client, scr):
    s = Session(client, scr, Caps(PRIMARY, True))
    srcs = []
    s.recorder = lambda: V.Recorder(srcs.append(device_source(fake.dev)) or srcs[-1], settle_s=0)
    r = s.run(plan(verify=True))
    assert r["ok"], r
    v = r["verify"]
    assert v["ok"] is True, v
    assert v["keys"]["planned"] == v["keys"]["seen"] > 0
    assert v["buttons"]["planned"] == 4 and v["pointer"]["abs_points"] > 2
    assert srcs[0].started and srcs[0].stopped
    s.close()


def test_run_verify_detects_mismatch(fake, client, scr):
    s = Session(client, scr, Caps(PRIMARY, True))

    def lossy():
        evs = synth(V.expected(fake.dev.timeline_recs()))
        k = next(i for i, e in enumerate(evs) if e["kind"] == "key")
        return evs[:k] + evs[k + 1:]
    s.recorder = lambda: V.Recorder(FakeSource(make=lossy), settle_s=0)
    r = s.run(plan(verify=True))
    assert r["ok"] and r["verify"]["ok"] is False and r["verify"]["keys"]["first_diff"] is not None
    s.close()


def test_run_verify_skipped_without_cursor(fake, client, scr):
    s = Session(client, scr, Caps(PRIMARY, False))
    s.recorder = lambda: pytest.fail("不该开记录器")
    r = s.run(plan(verify=True))
    assert r["ok"] and r["verify"] == {"ok": None, "skipped": "设备不在本机，无法核对"}
    s.close()


def test_run_no_verify_by_default_and_dry_run(fake, client, scr):
    s = Session(client, scr, Caps(PRIMARY, True))
    s.recorder = lambda: pytest.fail("不该开记录器")
    assert "verify" not in s.run(plan())
    assert "verify" not in s.run(plan(verify=True, dry_run=True))
    s.close()


def test_run_failed_still_has_verify(fake, client, scr, monkeypatch):
    s = Session(client, scr, Caps(PRIMARY, True))
    s.recorder = lambda: V.Recorder(device_source(fake.dev), settle_s=0)
    real = client.hid_timeline
    n = []

    def flaky(data, tag=None):
        n.append(1)
        if len(n) > 1:
            raise StickError("hid_stopped", "急停")
        return real(data, tag=tag)
    monkeypatch.setattr(client, "hid_timeline", flaky)
    p = Plan(verify=True).move_to((200, 200)).timeline(records=[Rec(10, OP_NOP)] * 10)
    from stick_sdk import compile as C
    monkeypatch.setattr(C, "MAX_SEG", 3)                      # 切成几段，第二段上传失败
    r = s.run(p)
    assert r["ok"] is False and r["error"] == "hid_stopped"
    v = r["verify"]                                           # 记的是上传过（含失败那段）的段：看得出发到了哪
    assert v["ok"] is False and v["pointer"]["abs_seen"] == 1 < v["pointer"]["abs_points"]
    s.close()
