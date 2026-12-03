"""第二阶段执行：副屏相对闭环、拖动跨屏、纯相对、巡检、流水线、续期。

假设备（stick.fake）+ Screen(sim.SimBackend)：替身光标跟着假设备收到的时间线走——ABS 记录按 device_to_screen 落到主屏，
相对 MOVE 按非线性加速（sim.ACCEL，模拟 Windows 鼠标加速）放大，夹在虚拟桌面里。不碰真机、不动真光标。
"""
import math
import threading
import time

import pytest

from stick.hidtl import OP_ABS_X, OP_MOVE, OP_MOVETO, OP_NOP, Rec
from stick_sdk import humanize, pointing
from stick_sdk import run as R
from stick_sdk.compile import Caps
from stick_sdk.plan import Human, Plan
from stick_sdk.pointing import GainModel
from stick_sdk.run import Session
from stick_sdk.screen import Display, Rect, Screen, WinInfo
from stick_sdk.sim import SimBackend

PRIMARY = Rect(0, 0, 1920, 1080)
SECOND = Rect(1920, 0, 3840, 1080)
PAINT = WinInfo(0x10, "无标题 - 画图", "MSPaintApp", "mspaint.exe", Rect(100, 50, 1100, 850), Rect(110, 100, 1090, 840))
TOL = pointing.TOL_PX


@pytest.fixture
def live(fake):
    return SimBackend(fake.dev, [Display(PRIMARY, True), Display(SECOND, False)], windows=[PAINT],
                      foreground=0x10, cursor=(500, 500))


def session(client, live, caps=Caps(PRIMARY, True)) -> Session:
    return Session(client, Screen(live), caps)


def near(p, q, tol=TOL):
    return abs(p[0] - q[0]) <= tol and abs(p[1] - q[1]) <= tol


# ---- 副屏闭环 ----

def test_second_screen_click(fake, client, live):
    s = session(client, live)
    target = (2500, 600)
    r = s.run(Plan().click(target))
    assert r["ok"], r
    assert r["syncs"] >= 2 and len(r["pointing"]) == 1                  # 加速偏差让第一步打不准，要修正
    pt = r["pointing"][0]
    assert pt["steps"] <= pointing.MAX_STEPS and pt["error_px"] <= TOL * math.sqrt(2) and pt["target"] == list(target)
    assert live.downs == live.ups and len(live.downs) == 1 and near(live.downs[0], target)   # 到了才点
    assert near(r["cursor"], target)
    recs = fake.dev.timeline_recs()
    first = next(k for k, x in enumerate(recs) if x.op in (OP_MOVETO, OP_MOVE))
    assert recs[first].op == OP_MOVETO and any(x.op == OP_MOVE for x in recs)
    segs = r["segments"]
    assert [x["sync"] for x in segs] == [True] * (len(segs) - 1) + [False]
    assert all(fake.dev.hid_tags[x["seq"]] == x["tag"] == f"{r['run']}.{k}" for k, x in enumerate(segs, 1))
    assert s.gain.gains != GainModel().gains                           # 增益按实测更新
    s.close()
    assert not fake.dev.armed and fake.dev.held_buttons == 0


def test_gain_learned_across_runs(fake, client, live):
    s = session(client, live)
    g0 = abs(s.gain.gain(pointing.BALLISTIC_PER_FRAME) - live.gain(pointing.BALLISTIC_PER_FRAME))
    assert s.run(Plan().move_to((2600, 300)))["ok"]
    g1 = abs(s.gain.gain(pointing.BALLISTIC_PER_FRAME) - live.gain(pointing.BALLISTIC_PER_FRAME))
    assert s.run(Plan().move_to((100, 100)).move_to((2900, 900)))["ok"]
    g2 = abs(s.gain.gain(pointing.BALLISTIC_PER_FRAME) - live.gain(pointing.BALLISTIC_PER_FRAME))
    assert g0 > g1 > g2                                                 # 同一会话越用越准
    s.close()


def test_drag_onto_second_screen_keeps_button(fake, client, live):
    s = session(client, live)
    path = [(1800, 500), (2300, 500), (2300, 700)]
    r = s.run(Plan().drag(path, speed=2000))
    assert r["ok"], r
    assert len(live.downs) == 1 and near(live.downs[0], path[0])
    assert len(live.ups) == 1 and near(live.ups[0], path[-1])
    held = [x["buttons"] for x in live.reads]
    assert held[0] == 0 and held[-1] == 0                               # 开始前、结束后都没按着
    assert len(held) >= 4 and all(h == 1 for h in held[1:-1])           # 每个同步点读光标时左键都按着
    assert [p["target"] for p in r["pointing"]] == [[2300, 500], [2300, 700]]
    assert humanize.simulate(fake.dev.timeline_recs())["held_buttons"] == 0
    s.close()


def test_human_second_screen(fake, client, live):
    s = session(client, live)
    r = s.run(Plan(style=Human(seed=2)).move_to((1500, 400)).click((2300, 200)))
    assert r["ok"], r
    assert r["seed"] == 2 and near(live.downs[0], (2300, 200))
    assert r["pointing"][0]["steps"] <= pointing.MAX_STEPS
    s.close()


def test_pure_relative_without_abs(fake, client, live):
    s = session(client, live, Caps(None, True))
    r = s.run(Plan().move_to((900, 300)).click((2100, 800)))
    assert r["ok"], r
    recs = fake.dev.timeline_recs()
    assert not any(x.op in (OP_ABS_X, OP_MOVETO) for x in recs)         # 全程相对
    assert len(r["pointing"]) == 2 and near(live.downs[0], (2100, 800))
    s.close()


def test_no_cursor_no_pointing(fake, client, live):
    s = session(client, live, Caps(PRIMARY, False))
    r = s.run(Plan().move_to((10, 10)).click((2500, 600)))
    assert not r["ok"] and r["error"] == "no_pointing" and r["step"] == 2
    r = session(client, live, Caps(None, False)).run(Plan().move_to((10, 10)))
    assert r["error"] == "no_pointing"
    assert fake.dev.timeline_recs() == [] and not fake.dev.armed


def test_not_reached_releases(fake, client, live):
    live.accel = lambda n: 0.0                                          # 相对移动不生效（如设备插在别的电脑上）
    s = session(client, live)
    t0 = time.monotonic()
    r = s.run(Plan().drag([(1800, 500), (2500, 500)]))
    assert not r["ok"] and r["error"] == "not_reached" and r["step"] == 1, r
    assert time.monotonic() - t0 < 3                                    # 光标不动就早停，不推满 MAX_STEPS
    assert fake.dev.held_buttons == 0                                   # 拖到一半出错：松开
    s.close()


# ---- 巡检 ----

def test_guard_fails_mid_run(fake, client, live):
    fake.dev.hid_speed = 1.0
    s = session(client, live)
    threading.Timer(0.3, lambda: setattr(live, "foreground_", None)).start()
    plan = Plan(guard={"foreground": {"class": "MSPaintApp"}}, checkpoint_ms=50).wait(2000).type("x")
    t0 = time.monotonic()
    r = s.run(plan)
    took = time.monotonic() - t0
    assert not r["ok"] and r["error"] == "guard_failed" and "MSPaintApp" in r["message"], r
    assert r["segment"] == 1 and r["checkpoint"] >= 1 and r["guard_checks"] == r["checkpoint"] + 1
    assert took < 1.0 and r["elapsed_ms"] < 1000                        # 没等 2 秒的 wait 走完
    assert not fake.dev.armed and fake.dev.hid_stopped["why"] == "host"  # 急停 + 上锁
    assert fake.dev.hid_queue() == 0 and fake.dev.held_keys == []       # 已传的段一起清掉
    s.close()


def test_guard_checkpoint_0(fake, client, live):
    fake.dev.hid_speed = 1.0
    s = session(client, live)
    threading.Timer(0.1, lambda: setattr(live, "foreground_", None)).start()
    r = s.run(Plan(guard={"foreground": {"class": "MSPaintApp"}}, checkpoint_ms=0).wait(400))
    assert r["ok"] and r["guard_checks"] == 1, r                         # 只在开始前查
    s.close()


def test_guard_within_rechecked_with_all_points(fake, client, live):
    w = Screen(live).window(cls="MSPaintApp")
    s = session(client, live)
    fake.dev.hid_speed = 1.0
    moved = WinInfo(0x10, PAINT.title, PAINT.cls, PAINT.process, Rect(600, 50, 1600, 850), Rect(610, 100, 1590, 840))
    threading.Timer(0.2, lambda: setattr(live, "windows_", [moved])).start()
    r = s.run(Plan(guard=w.within(), checkpoint_ms=50).move_to((200, 200)).wait(1000).click((300, 300)))
    assert r["error"] == "guard_failed" and "(200, 200)" in r["message"], r   # 窗口挪走了，计划里的点不在里面
    s.close()


# ---- 流水线与续期 ----

def test_pipeline_uploads_without_waiting(fake, client, live, monkeypatch):
    dev = fake.dev
    dev.queue_max = 16384
    dev.hid_speed = 1.0
    calls = []
    real = client.hid_timeline

    def spy(data, tag=None):
        with dev.lock:
            calls.append((tag, dev.hid_queue()))
        return real(data, tag=tag)
    monkeypatch.setattr(client, "hid_timeline", spy)
    chunk = [Rec(0, OP_NOP)] * 2999 + [Rec(100, OP_NOP)]                # 每步 3000 条、100 ms
    plan = Plan().timeline(records=chunk).timeline(records=chunk).timeline(records=chunk)
    s = session(client, live, Caps(PRIMARY, False))
    r = s.run(plan)
    assert r["ok"], r
    assert len(r["segments"]) == 3 and r["syncs"] == 0 and not any(x["sync"] for x in r["segments"])
    assert [c[0] for c in calls] == [x["tag"] for x in r["segments"]]
    assert calls[1][1] > 0 and calls[2][1] > 0                          # 前一段还没执行完就传下一段
    assert r["elapsed_ms"] >= 280
    s.close()


def test_queue_full_waits_for_space(fake, client, live):
    dev = fake.dev
    dev.queue_max = 4000
    dev.hid_speed = 1.0
    chunk = [Rec(0, OP_NOP)] * 2999 + [Rec(100, OP_NOP)]
    s = session(client, live, Caps(PRIMARY, False))
    r = s.run(Plan().timeline(records=chunk).timeline(records=chunk))
    assert r["ok"], r
    assert len(r["segments"]) == 2 and dev.hid_done == r["segments"][-1]["seq"]
    s.close()


def test_lease_renewed_during_slow_run(fake, client, live, monkeypatch):
    monkeypatch.setattr(R, "ARM_MARGIN_S", 2)                          # 续期规则同硬件层 stick.ops.Lease
    fake.dev.hid_speed = 12.0                                           # 300 ms 的计划实际跑 3.6 秒，比初始租约 3 秒长
    s = session(client, live, Caps(PRIMARY, False))
    r = s.run(Plan().wait(300).type("a"))
    assert r["ok"], r
    assert r["renewals"] >= 1 and r["elapsed_ms"] > 3000
    s.close()


def test_lease_expires_without_renewal(fake, client, live, monkeypatch):
    monkeypatch.setattr(R, "ARM_MARGIN_S", 1)
    monkeypatch.setattr(R.ops, "LEASE_MIN_S", 0)                       # 不续
    fake.dev.hid_speed = 10.0
    s = session(client, live, Caps(PRIMARY, False))
    r = s.run(Plan().wait(300))
    assert not r["ok"] and r["error"] == "hid_lease_expired", r
    assert r["stopped"]["why"] == "lease"
    s.close()


def test_dry_run_reports_syncs(fake, client, live):
    s = session(client, live)
    r = s.run(Plan(dry_run=True).click((2500, 600)))
    assert r["ok"] and r["dry_run"] and r["syncs"] == 1 and r["stats"]["approx"]
    assert [x["sync"] for x in r["segments"]] == [True, False]
    assert fake.dev.timeline_recs() == [] and s.gain.gains == GainModel().gains
