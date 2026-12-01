"""SDK 体检（stick_sdk.selftest）：离线项直接跑；verify_run / gain 用假设备 + 替身屏幕 + 会动的假光标 +
按假设备收到的时间线合成的 Raw Input 事件源。不碰真设备、不动真光标。"""
import json
import math

import pytest

from stick.hidtl import OP_ABS_X, OP_BTN_DOWN, OP_KEY_DOWN, OP_MOVE, OP_MOVETO, OP_NAMES
from stick_sdk import humanize, selftest
from stick_sdk import verify as V
from stick_sdk.compile import Caps, device_to_screen
from stick_sdk.run import Session
from stick_sdk.screen import Display, FakeBackend, Rect, Screen, WinInfo

PRIMARY = Rect(0, 0, 1920, 1080)
SECOND = Rect(1920, 0, 3840, 1080)
VIRTUAL = Rect(0, 0, 3840, 1080)
NOTEPAD = WinInfo(10, "无标题 - 记事本", "Notepad", "notepad.exe", Rect(100, 100, 900, 700), Rect(108, 150, 892, 692))
OPS = {v: k for k, v in OP_NAMES.items()}
ACCEL = [(0, 0.7), (3, 0.75), (8, 1.05), (20, 1.7), (100, 2.6)]   # 每帧计数 → 像素/计数（模拟 Windows 鼠标加速）
NAMES = ["compile_examples", "human_repro", "screen", "verify_run", "gain"]


def accel(n: float) -> float:
    for (a, ga), (b, gb) in zip(ACCEL, ACCEL[1:]):
        if n <= b:
            return ga + (gb - ga) * (n - a) / (b - a)
    return ACCEL[-1][1]


class LiveCursor(FakeBackend):
    """会动的替身光标：每次读光标时回放假设备新收到的记录（绝对移动落在主屏，相对移动按 accel 放大）。"""

    def __init__(self, dev, start, gain=accel, **kw):
        super().__init__(cursor_=start, **kw)
        self.dev, self.gain = dev, gain
        self.x, self.y = float(start[0]), float(start[1])
        self.n = self.ax = 0

    def cursor(self):
        with self.dev.lock:
            new = self.dev.hid_timeline[self.n:]
            self.n += len(new)
        for item in new:
            r = item["record"]
            op = OPS[r["op"]]
            if op == OP_ABS_X:
                self.ax = r["a"] | r["b"] << 8
            elif op == OP_MOVETO:
                fx, fy = device_to_screen(self.ax, r["a"] | r["b"] << 8, PRIMARY)
                self.x, self.y = float(round(fx)), float(round(fy))
            elif op == OP_MOVE:
                g = self.gain(math.hypot(r["b"], r["c"]))
                self.x = min(max(self.x + r["b"] * g, VIRTUAL.left), VIRTUAL.right - 1)
                self.y = min(max(self.y + r["c"] * g, VIRTUAL.top), VIRTUAL.bottom - 1)
        return (int(math.floor(self.x + 0.5)), int(math.floor(self.y + 0.5)))


# ---- 合成 Raw Input（同 test_verify） ----
def _key(vk, up, t):
    return {"t": t, "kind": "key", "vkey": vk, "make": 0, "up": up}


def _mouse(dx=0, dy=0, buttons=0, absolute=False, t=0.0):
    return {"t": t, "kind": "mouse", "dx": dx, "dy": dy, "abs": absolute, "buttons": buttons}


def synth(exp: V.Expected, t0=1000.0) -> list:
    flags = {name: (d, u) for name, d, u in V.BUTTON_FLAGS}
    evs = [_key(vk, up, t0 + exp.frames[g].ms / 1000) for (vk, up), g in zip(exp.keys, exp.key_groups)]
    evs += [_mouse(buttons=flags[n][up], t=t0 + exp.frames[g].ms / 1000)
            for (n, up), g in zip(exp.buttons, exp.button_groups)]
    evs += [_mouse(x * 2, y * 2, absolute=True, t=t0) for x, y in exp.abs_points]
    if exp.rel != (0, 0):
        evs.append(_mouse(*exp.rel, t=t0))
    return sorted(evs, key=lambda e: e["t"])


class Source:
    """假事件源：停止时按假设备实际收到的时间线合成事件；drop_key=True 时丢一个键事件。"""

    def __init__(self, dev, drop_key=False):
        self.dev, self.drop_key = dev, drop_key

    def start(self):
        pass

    def stop(self):
        pass

    def snapshot(self):
        evs = synth(V.expected(self.dev.timeline_recs()))
        if self.drop_key:
            k = next(i for i, e in enumerate(evs) if e["kind"] == "key")
            evs = evs[:k] + evs[k + 1:]
        return evs


def local_session(client, fake, displays=(PRIMARY, SECOND), start=(500, 500), drop_key=False, gain=accel) -> Session:
    ds = [Display(r, i == 0) for i, r in enumerate(displays)]
    live = LiveCursor(fake.dev, start, gain=gain, displays_=ds, windows_=[NOTEPAD], foreground_=10)
    s = Session(client, Screen(live), Caps(PRIMARY, True))
    s.recorder = lambda: V.Recorder(Source(fake.dev, drop_key), settle_s=0)
    return s


def by_name(r):
    assert [c["name"] for c in r["checks"]] == NAMES
    for c in r["checks"]:
        assert set(c) == {"name", "ok", "value", "detail", "ms"} and isinstance(c["ms"], int), c
    return {c["name"]: c for c in r["checks"]}


# ---- 离线项 ----
def test_compile_examples():
    c = selftest.check_compile_examples()
    assert c["ok"] is True, c
    assert c["value"]["plans"] == {"notepad_hello.json": 3}
    pe = c["value"]["pelican"]
    assert pe["strokes"] == 23 and pe["records"] > 1000 and pe["planned_ms"] > 5000 and pe["segments"] >= 1


def test_compile_examples_bad_and_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(selftest, "EXAMPLES", tmp_path / "nope")
    c = selftest.check_compile_examples()
    assert c["ok"] is None and "找不到" in c["detail"]
    (tmp_path / "plans").mkdir()
    (tmp_path / "plans" / "bad.json").write_text(json.dumps({"plan": 1, "steps": [{"do": "fly"}]}), encoding="utf-8")
    (tmp_path / "pelican.py").write_text((selftest.ROOT / "examples" / "pelican.py").read_text(encoding="utf-8"),
                                         encoding="utf-8")
    monkeypatch.setattr(selftest, "EXAMPLES", tmp_path)
    c = selftest.check_compile_examples()
    assert c["ok"] is False and "bad.json" in c["detail"] and "bad_plan" in c["detail"]
    assert c["value"]["pelican"]["strokes"] == 23                 # 别的照样检查


def test_human_repro():
    c = selftest.check_human_repro()
    assert c["ok"] is True and c["value"]["records"] > 50, c
    assert c["value"]["same_seed_equal"] and c["value"]["other_seed_differs"]


def test_human_repro_detects_nondeterminism(monkeypatch):
    import random
    real = selftest._human_plan
    monkeypatch.setattr(selftest, "_human_plan", lambda seed: real(random.randrange(1 << 30)))
    c = selftest.check_human_repro()
    assert c["ok"] is False and "编两次结果不同" in c["detail"]


# ---- 没有会话 / 设备不在本机 ----
def test_run_without_session_offline_only(monkeypatch):
    monkeypatch.setattr(selftest.sys, "platform", "linux")
    seen = []
    r = selftest.run(progress=lambda n, c: seen.append((n, c is None)))
    c = by_name(r)
    assert c["compile_examples"]["ok"] and c["human_repro"]["ok"]
    assert c["screen"]["ok"] is None and c["verify_run"]["ok"] is None and c["gain"]["ok"] is None
    assert r["ok"] is True and r["elapsed_ms"] >= 0                 # 跳过不算失败
    assert seen == [x for n in NAMES for x in ((n, True), (n, False))]   # 每项开始、结束各一次


def test_not_local_skips(fake, client):
    """替身屏幕 = 设备不在本机：screen 照常，verify_run / gain 跳过，设备上什么都没发。"""
    s = Session(client, Screen(FakeBackend(displays_=[Display(PRIMARY, True)], cursor_=(5, 5))), Caps(PRIMARY, False))
    c = by_name(selftest.run(s))
    assert c["screen"]["ok"] is True and c["screen"]["value"]["foreground"] is None and "没有前台" in c["screen"]["detail"]
    assert c["verify_run"]["ok"] is None and "不在本机" in c["verify_run"]["detail"]
    assert c["gain"]["ok"] is None
    assert fake.dev.timeline_recs() == []
    s.close()


def test_no_device_skips(fake):
    """读得到光标但连不上设备：verify_run 跳过并写明原因。"""
    scr = Screen(FakeBackend(displays_=[Display(PRIMARY, True)], cursor_=(5, 5)))
    s = Session(None, scr, Caps(PRIMARY, True))
    c = by_name(selftest.run(s))
    assert c["verify_run"]["ok"] is None and "连不上设备" in c["verify_run"]["detail"]
    assert c["gain"]["ok"] is None


def test_screen_abs_area_mismatch(fake, client):
    s = Session(client, Screen(FakeBackend(displays_=[Display(PRIMARY, True)])), Caps(Rect(0, 0, 800, 600), False))
    c = selftest.check_screen(s)
    assert c["ok"] is False and "abs_area" in c["detail"]


# ---- 实跑（假设备） ----
def test_verify_plan_shape():
    scr = Screen(FakeBackend(displays_=[Display(PRIMARY, True), Display(SECOND, False)]))
    p, second = selftest.verify_plan(scr, (2700, 900))
    j = p.to_json()
    assert j["verify"] is True and second == SECOND.center
    assert [s["do"] for s in j["steps"]] == ["key", "key", "move_to", "move_to", "move_to", "move_to"]
    assert j["steps"][0]["keys"] == ["f13", "f14", "shift+f15", "f16"] and j["steps"][1]["style"]["kind"] == "human"
    assert all(PRIMARY.contains(*s["at"]) for s in j["steps"][2:4])
    assert j["steps"][4]["at"] == list(SECOND.center) and j["steps"][5]["at"] == [2700, 900]
    p, second = selftest.verify_plan(scr, (0, 0), pointer=False)
    assert [s["do"] for s in p.to_json()["steps"]] == ["key", "key"] and second is None


def test_verify_run_with_second_screen(fake, client):
    s = local_session(client, fake)
    r = selftest.run(s)
    c = by_name(r)
    assert r["ok"] is True, r
    v = c["verify_run"]
    assert v["ok"] is True, v
    assert v["value"]["verify"]["ok"] is True and v["value"]["second"] == list(SECOND.center)
    assert v["value"]["pointing_err_px"] and all(e <= selftest.POINT_TOL_PX for e in v["value"]["pointing_err_px"])
    assert v["value"]["end"] == [500, 500] and v["value"]["home_err_px"] == 0        # 放回原处
    assert c["gain"]["ok"] is True and c["gain"]["value"]["before"] != c["gain"]["value"]["after"]
    recs = fake.dev.timeline_recs()
    sim = humanize.simulate(recs)
    assert sim["text"] == "" and sim["clicks"] == [] and not sim["held_keys"] and not sim["held_buttons"]
    assert not any(x.op == OP_BTN_DOWN for x in recs)                                  # 不点击
    assert sum(x.op == OP_KEY_DOWN for x in recs) >= 5 and any(x.op == OP_MOVE for x in recs)
    s.close()
    assert not fake.dev.armed


def test_verify_run_single_display(fake, client):
    s = local_session(client, fake, displays=(PRIMARY,), start=(700, 400))
    c = by_name(selftest.run(s))
    assert c["verify_run"]["ok"] is True and c["verify_run"]["value"]["second"] is None
    assert not any(x.op == OP_MOVE for x in fake.dev.timeline_recs())                  # 全是绝对移动
    assert c["gain"]["ok"] is None and "没有副屏" in c["gain"]["detail"]
    s.close()


def test_verify_run_no_pointer(fake, client):
    s = local_session(client, fake)
    c = by_name(selftest.run(s, pointer=False))
    assert c["verify_run"]["ok"] is True
    recs = fake.dev.timeline_recs()
    assert not any(x.op in (OP_MOVE, OP_MOVETO, OP_ABS_X) for x in recs)              # 只按键
    assert c["gain"]["ok"] is None
    s.close()


def test_verify_run_mismatch_fails(fake, client):
    s = local_session(client, fake, drop_key=True)
    r = selftest.run(s, pointer=False)
    c = by_name(r)
    assert r["ok"] is False and c["verify_run"]["ok"] is False and "核对不一致" in c["verify_run"]["detail"]
    s.close()


def test_verify_run_not_reached_fails(fake, client):
    """副屏方向推不动：执行失败 not_reached，verify_run 失败、gain 失败或跳过都不影响松开上锁。"""
    s = local_session(client, fake, gain=lambda n: 0.0)
    r = selftest.run(s)
    c = by_name(r)
    assert r["ok"] is False and c["verify_run"]["ok"] is False and "not_reached" in c["verify_run"]["detail"]
    s.close()
    assert not fake.dev.armed and fake.dev.held_buttons == 0
