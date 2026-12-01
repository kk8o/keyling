"""故障演练（stick.drills）：判定纯函数 + 假设备上能跑的演练（替身事件源代替 Raw Input）。不碰真设备。"""
import random
import threading
import time

import pytest

from stick import drills, hidtl, rawinput
from stick.client import Client, StickError
from stick.hidtl import OP_KEY_DOWN, OP_KEY_UP, OP_NOP, Rec


class HeldPoller:
    """替身事件源：盯着假设备的按住表，变化时按 Raw Input 的格式记键盘事件（只记 F13–F24）。"""

    def __init__(self, dev, every: float = 0.001):
        self.dev = dev
        self.every = every
        self.events: list[dict] = []
        self._stop = threading.Event()
        self._th = None
        self.started = self.stopped = False

    def start(self):
        self.started = True
        self._th = threading.Thread(target=self._run, daemon=True)
        self._th.start()

    def stop(self):
        self.stopped = True
        self._stop.set()
        if self._th:
            self._th.join(2)

    def snapshot(self):
        return list(self.events)

    def _emit(self, k: int, up: bool, t: float):
        n = drills.fkey_of_usage(k)
        if n is not None:
            self.events.append({"t": t, "kind": "key", "vkey": drills.vkey(n), "make": rawinput.SCAN[f"F{n}"], "up": up})

    def _run(self):
        prev: list[int] = []
        while not self._stop.is_set():
            with self.dev.lock:
                self.dev.hid_tick()
                keys = list(self.dev.held_keys)
            now = time.time()
            for k in prev:
                if k not in keys:
                    self._emit(k, True, now)
            for k in keys:
                if k not in prev:
                    self._emit(k, False, now)
            prev = keys
            time.sleep(self.every)


def _ev(t, n, up):
    return {"t": t, "kind": "key", "vkey": drills.vkey(n), "make": 0, "up": up}


@pytest.fixture
def live(fake):
    """假设备按规划时长实时执行。"""
    fake.dev.hid_speed = 1.0
    return fake


# ==== 纯函数 ====
def test_codes():
    assert drills.usage(13) == 0x68 and drills.usage(24) == 0x73
    assert drills.vkey(13) == 0x7C and drills.vkey(24) == 0x87
    assert drills.fkey_of_usage(0x6B) == 16 and drills.fkey_of_usage(0x04) is None


def test_key_edges_drop_autorepeat():
    ev = [_ev(1.0, 13, False), _ev(1.5, 13, False), _ev(1.53, 13, False), _ev(2.0, 13, True),
          _ev(2.1, 14, False), {"t": 2.2, "kind": "mouse", "dx": 1, "dy": 0}, _ev(3.0, 13, False), _ev(3.1, 13, True)]
    e = drills.key_edges(ev, 13)
    assert e == [(1.0, False), (2.0, True), (3.0, False), (3.1, True)]
    assert drills.first_edge(e, up=True) == 2.0
    assert drills.first_edge(e, up=False, after=2.5) == 3.0
    assert drills.count_edges(e, False) == 2 and drills.count_edges(e, False, after=2.5) == 1
    assert drills.count_edges(e, False, before=2.5) == 1
    # 按扫描码也认（vkey 不对时）
    assert drills.key_edges([{"t": 0, "kind": "key", "vkey": 0, "make": rawinput.SCAN["F13"], "up": False}], 13)


def test_planned_frames_and_stats():
    recs = [Rec(0, OP_KEY_DOWN, drills.usage(16)), Rec(50, OP_KEY_UP, drills.usage(16)), Rec(300, OP_NOP),
            Rec(20, OP_KEY_DOWN, drills.usage(17)), Rec(2, OP_KEY_UP, drills.usage(17))]
    pf = drills.planned_frames(recs)
    assert pf == [(0, 16, False), (50, 16, True), (370, 17, False), (374, 17, True)]   # 帧间隔下限 4 ms
    jitter = [0.0, 1.0, -2.0, 0.5]
    t0 = 100.0
    actual = [(t0 + (ms + j) / 1000, n, up) for (ms, n, up), j in zip(pf, jitter)]
    fs = drills.frame_stats(actual, pf, t0, period=0.2)
    assert fs["frames"] == fs["planned"] == fs["matched"] == 4 and fs["mismatch_at"] is None
    # 间隔误差 = 1.0、-3.0、2.5
    assert fs["total"] == {"n": 3, "med_ms": 2.5, "p95_ms": 3.0, "max_ms": 3.0}
    assert [b["frames"] for b in fs["per_period"]] == [2, 2]
    # 少一帧：对齐到第一次对不上为止
    fs = drills.frame_stats(actual[:2] + actual[3:], pf, t0)
    assert fs["matched"] == 2 and fs["mismatch_at"] == 2


def test_pct_monotonic_held():
    assert drills.pct([], 0.5) is None
    assert drills.pct([5, 1, 3, 2, 4], 0.95) == 5 and drills.pct([5, 1, 3, 2, 4], 0.5) == 3
    assert drills.monotonic([1, 1, 2]) and not drills.monotonic([1, 3, 2])
    assert drills.held_empty({"held": {"keys": [], "buttons": 0, "consumer": 0}})
    assert drills.held_empty({"held": {"keys": [0x68], "buttons": 0, "consumer": 0}}) is False
    assert drills.held_empty(None) is None


def test_soak_batch_shape():
    rng = random.Random(7)
    for _ in range(20):
        recs = drills.soak_batch(rng, 5000)
        hidtl.encode(recs)                                   # 合法
        assert 5000 <= hidtl.duration_ms(recs) < 6500
        held: dict[int, int] = {}
        t = 0
        for r, ms in zip(recs, hidtl.schedule_ms(recs)):
            t = ms
            if r.op == OP_KEY_DOWN:
                assert drills.fkey_of_usage(r.a) in drills.SOAK_KEYS and r.a not in held
                held[r.a] = ms
            elif r.op == OP_KEY_UP:
                assert ms - held.pop(r.a) <= 200            # 不触发 Windows 自动重复
            else:
                assert r.op == OP_NOP
        assert not held and recs[-1].op == OP_KEY_UP and recs[0].dt >= 15
        assert any(r.op == OP_NOP for r in recs) or t


def test_hold_and_tap_recs():
    r = drills.hold_recs(13, 12.5)
    assert r[0] == Rec(0, OP_KEY_DOWN, 0x68) and r[-1] == Rec(0, OP_KEY_UP, 0x68)
    assert hidtl.duration_ms(r) == 12500
    t = drills.tap_recs(14, 3, 50, 200)
    assert hidtl.duration_ms(t) == 50 * 3 + 200 * 2 and len(t) == 6


def test_judge_kill():
    st = {"stopped": {"why": "lease", "ms": 1}, "held": {"keys": [], "buttons": 0, "consumer": 0}, "queue": 0,
          "armed": False}
    assert drills.judge_kill(4, 3.6, 3.7, st) == (True, [])
    assert drills.judge_kill(4, 3.6, 5.2, st)[0] is False          # 超过剩余 + 1.5
    assert drills.judge_kill(4, None, 5.4, st)[0] is True          # 剩余不明按整个租约
    assert drills.judge_kill(4, 3.6, None, st)[0] is False
    bad = dict(st, stopped={"why": "host"}, queue=3, held={"keys": [0x68]})
    ok, p = drills.judge_kill(4, 3.6, 3.7, bad)
    assert not ok and len(p) == 3


def _rows(n, mem=180000, mem_step=0, lat=20.0, lat_step=0.0, period=60):
    return [{"i": i, "t_s": i * period, "latency_ms": lat + i * lat_step, "internal_free": mem - i * mem_step,
             "internal_min": 150000, "rssi": -60, "uptime_s": 1000 + i * period} for i in range(n)]


def test_judge_soak():
    ok, p, s = drills.judge_soak(_rows(31), 900, 900)
    assert ok and s["mem_drop"] == 0 and s["reboot_at"] is None
    ok, p, s = drills.judge_soak(_rows(31, mem_step=200), 900, 900)   # 30 分钟掉约 5.6 KB
    assert not ok and "内部内存" in p[0]
    assert drills.judge_soak(_rows(31, mem_step=100), 900, 900)[0]    # 约 2.6 KB，允许
    ok, p, _ = drills.judge_soak(_rows(31, lat_step=1.5), 900, 900)   # 20 → 63 ms
    assert not ok and "延迟" in p[0]
    assert drills.judge_soak(_rows(31, lat=2.0, lat_step=0.2), None, 900)[0]   # 基数小时有 10 ms 余量；frames None 不判
    ok, p, _ = drills.judge_soak(_rows(5), 899, 900)
    assert not ok and "帧" in p[0]
    rows = _rows(5)
    rows[3]["uptime_s"] = 12.0
    ok, p, s = drills.judge_soak(rows, 900, 900)
    assert not ok and s["reboot_at"] == 3
    rows = _rows(5)
    rows[2] = {"i": 2, "t_s": 120, "error": "unreachable"}
    ok, p, s = drills.judge_soak(rows, 900, 900, run_error="第 3 批下发失败")
    assert not ok and s["sample_errors"] == 1 and p[0] == "第 3 批下发失败"


def test_detect_reboot():
    assert drills.detect_reboot(_rows(4)) is None
    rows = _rows(4)
    rows[1]["uptime_s"] -= 30              # 落后墙钟 30 秒
    assert drills.detect_reboot(rows) == 1
    assert drills.detect_reboot([{"i": 0, "t_s": 0, "error": "x"}]) is None


def test_judge_usb_wifi_none_branches():
    assert drills.judge_usb({"unplugged": False})[0] is None
    assert drills.judge_usb({"unplugged": True, "replugged": False})[0] is None
    good = {"unplugged": True, "replugged": True, "how": "usb", "queue_cleared": True, "f17_released": True,
            "mounted_back": True, "held_empty_back": True, "f17_repressed": 0}
    assert drills.judge_usb(good) == (True, [])
    ok, p = drills.judge_usb(dict(good, queue_cleared=False, f17_repressed=2))
    assert ok is False and len(p) == 2
    assert drills.judge_usb(dict(good, how="power", queue_cleared=None, rebooted=True))[0] is True
    assert drills.judge_wifi({"down": False})[0] is None
    assert drills.judge_wifi({"down": True, "restored": False})[0] is None
    st = {"stopped": {"why": "lease"}, "held": {"keys": []}, "queue": 0, "armed": False}
    w = {"down": True, "restored": True, "failed_requests": 3, "release_t": 108.2, "window": (108.0, 110.0),
         "first_request_ok": True, "after": st, "rebooted": False}
    assert drills.judge_wifi(w) == (True, [])
    assert drills.judge_wifi(dict(w, release_t=112.0))[0] is False
    assert drills.judge_wifi(dict(w, release_t=None))[0] is False
    assert drills.judge_wifi(dict(w, after=dict(st, stopped={"why": "host"})))[0] is False


def test_judge_concurrent():
    st = {"stopped": {"why": "host"}, "queue": 0, "batch": None, "held": {"keys": []}}
    o = {"after_stop": st, "sent_grew": False, "a_after_stop": "hid_locked", "f15_after_stop": 0,
         "seqs": {"A": [3, 5, 7], "B": [4, 6, 8]}, "errors": [], "rounds": 3, "all_done": True,
         "samples_monotonic": True, "f15_phase2": 6, "f16_phase2": 6, "taps_each": 6}
    assert drills.judge_concurrent(o) == (True, [])
    assert not drills.judge_concurrent(dict(o, seqs={"A": [3, 5, 7], "B": [4, 5, 8]}))[0]   # 重复
    assert not drills.judge_concurrent(dict(o, seqs={"A": [3, 7, 5], "B": [4, 6, 8]}))[0]   # 不单调
    assert not drills.judge_concurrent(dict(o, a_after_stop="accepted"))[0]
    assert not drills.judge_concurrent(dict(o, f15_after_stop=2))[0]
    assert not drills.judge_concurrent(dict(o, samples_monotonic=False))[0]
    assert drills.judge_concurrent(dict(o, f15_phase2=None, f16_phase2=None, f15_after_stop=None))[0]


def test_judge_reboot():
    o = {"came_back": True, "first_request_ok": True, "build_before": "ab", "build_after": "ab", "ota_state": "valid",
         "mode": "kernel", "held_empty": True, "armed": False, "mounted": True, "f14_after_reboot": 0}
    assert drills.judge_reboot(o) == (True, [])
    assert not drills.judge_reboot(dict(o, build_after="cd"))[0]
    assert not drills.judge_reboot(dict(o, ota_state="pending"))[0]
    assert not drills.judge_reboot(dict(o, f14_after_reboot=3))[0]
    assert not drills.judge_reboot(dict(o, came_back=False))[0]


def test_usb_present_safe():
    assert drills.usb_present() in (True, False, None)       # 只查设备列表，不发任何东西


# ==== 入口与收尾 ====
def test_run_bad_name(client):
    with pytest.raises(StickError) as e:
        drills.run(client, "nope")
    assert e.value.code == "bad_args"


def test_run_not_mounted_still_disarms(client, fake):
    fake.dev.usb_plugged = False
    client.hid_arm(30)
    r = drills.run(client, "kill-host", events=None)
    assert r["ok"] is False and "not_mounted" in r["detail"] and r["name"] == "kill-host"
    assert r["observed"]["final"]["disarmed"] and not client.hid()["armed"]
    assert set(r) == {"ok", "name", "detail", "observed", "elapsed_ms"}


def test_counted_sends(client):
    from stick import client as cl
    cl.reset_pool()
    st, n, err = drills._counted(client, client.hid)
    assert st and n == 2 and err is None              # 取 nonce + 请求
    st, n, err = drills._counted(client, client.hid)
    assert n == 1                                      # 回复带的 nonce 直接用
    assert "_send_on" not in vars(client)


# ==== 假设备上的演练 ====
def test_kill_host(client, live):
    poller = HeldPoller(live.dev)
    msgs = []
    r = drills.run(client, "kill-host", lease=2, progress=msgs.append, events=poller)
    o = r["observed"]
    assert r["ok"] is True, r["detail"]
    assert poller.started and poller.stopped
    assert o["rawinput"] is True and 0 < o["left_at_kill_s"] <= 2
    assert 0 <= o["release_delay_ms"] <= (o["left_at_kill_s"] + 1.5) * 1000
    assert o["stopped"]["why"] == "lease" and o["queue"] == 0
    assert o["final"]["held_empty"] and msgs


def test_kill_host_device_side_only(client, live):
    r = drills.run(client, "kill-host", lease=1, events=None)
    assert r["ok"] is True, r["detail"]
    assert r["observed"]["release_delay_ms"] is None and r["observed"]["release_delay_device_ms"] is not None
    assert "Raw Input 观测记 None" in r["detail"]


def test_reboot_recovers(client, live, monkeypatch):
    dev = live.dev
    orig = dev._reboot

    def reboot_and_forget(then):               # 真设备重启后 nonce 全没了（假设备默认不清）
        def then2():
            dev.nonces.clear()
            then()
        orig(then2)

    monkeypatch.setattr(dev, "_reboot", reboot_and_forget)
    r = drills.run(client, "reboot", events=HeldPoller(dev), present=None, lead_s=0.8)
    o = r["observed"]
    assert r["ok"] is True, r["detail"]
    assert o["first_request_ok"] and o["first_request_retried"]       # bad_nonce 换新的重发了一次
    assert o["build_before"] == o["build_after"] and o["ota_state"] == "valid"
    assert o["f14_before_reboot"] > 0 and o["f14_after_reboot"] == 0
    assert o["usb_gone"] is None and not o["armed"] and o["held_empty"]


def test_reboot_detects_kept_queue(client, live, monkeypatch):
    """模拟一个重启后还在执行旧队列的坏设备：判定要抓到 F14。"""
    dev = live.dev
    monkeypatch.setattr(dev, "_reboot", lambda then: None)    # 回了 reboot:true 却没重启
    monkeypatch.setattr(dev, "uptime_ms", lambda: 0)          # 但运行时长看着像重启过
    r = drills.drill_reboot(client, {}, events=HeldPoller(dev), present=None, up_timeout=3, lead_s=0.8)
    assert r[0] is False and "F14" in r[1]


def test_concurrent(client, live):
    r = drills.run(client, "concurrent", events=HeldPoller(live.dev))
    o = r["observed"]
    assert r["ok"] is True, r["detail"]
    assert o["a_after_stop"] == "hid_locked" and o["after_stop"]["stopped"]["why"] == "host"
    assert 0 < o["f15_before_stop"] < 20 and o["f15_after_stop"] == 0
    assert o["f15_phase2"] == o["f16_phase2"] == 6
    allseq = o["seqs"]["A"] + o["seqs"]["B"]
    assert len(set(allseq)) == 6 and o["samples"] > 0


def test_soak_short(client, live):
    msgs = []
    r = drills.run(client, "soak", minutes=0.08, events=HeldPoller(live.dev), progress=msgs.append,
                   period=1.5, batch_s=1.0, seed=3)
    o = r["observed"]
    s = o["summary"]
    assert r["ok"] is True, r["detail"]
    assert s["frames"] == s["planned_frames"] > 20 and s["mismatch_at"] is None
    assert s["batches"] >= 4 and s["reboot_at"] is None
    rows = o["table"]
    assert len(rows) >= 4 and rows[0]["i"] == 0
    assert all(k in rows[1] for k in ("latency_ms", "internal_free", "internal_min", "rssi", "uptime_s", "frames",
                                      "err_med_ms", "err_p95_ms", "err_max_ms"))
    assert sum(1 for m in msgs if "采样" in m) >= 3
    assert o["final"]["held_empty"]


def test_soak_sees_reboot(client, live):
    """中途重启：下发回 hid_locked，采样看到运行时长倒退。"""
    dev = live.dev
    threading.Timer(1.5, lambda: dev._reboot(lambda: None)).start()
    r = drills.run(client, "soak", minutes=0.1, events=None, period=1.0, batch_s=1.0, seed=1)
    assert r["ok"] is False
    assert "重启" in r["detail"] or "下发失败" in r["detail"]


def test_usb_timeout(client, live):
    msgs = []
    r = drills.run(client, "usb", events=None, present=None, window=0.6, replug_wait=0.5, progress=msgs.append)
    assert r["ok"] is None and "没观测到拔出" in r["detail"]
    assert any("拔掉设备 USB" in m for m in msgs)
    assert r["observed"]["final"]["held_empty"] and not client.hid()["armed"]


def _unplug(dev, after: float, replug_after: float, clear: bool = True):
    def go():
        time.sleep(after)
        with dev.lock:
            dev.usb_plugged = False
            if clear:
                dev._hid_halt("usb")              # 固件：断开时清队列、松开
        time.sleep(replug_after)
        with dev.lock:
            dev.usb_plugged = True
    threading.Thread(target=go, daemon=True).start()


def test_usb_unplug_replug(client, live):
    _unplug(live.dev, 0.5, 0.8)
    r = drills.run(client, "usb", events=HeldPoller(live.dev), present=lambda: live.dev.usb_plugged,
                   window=5, replug_wait=5, poll=0.1)
    o = r["observed"]
    assert r["ok"] is True, r["detail"]
    assert o["how"] == "usb" and o["queue_cleared"] and o["stopped_after_unplug"]["why"] == "usb"
    assert o["f17_released"] and o["f17_repressed"] == 0 and o["usb_gone"] is True
    assert o["mounted_back"] and o["held_empty_back"]


def test_usb_unplug_without_clear_fails(client, live):
    _unplug(live.dev, 0.5, 0.8, clear=False)
    r = drills.run(client, "usb", events=HeldPoller(live.dev), present=None, window=5, replug_wait=5, poll=0.1)
    assert r["ok"] is False and "队列没清" in r["detail"]


def test_wifi_timeout(client, live):
    r = drills.run(client, "wifi", events=None, window=0.8, renew_every=0.2, inject=None)
    assert r["ok"] is None and "没观测到断网" in r["detail"]
    assert r["observed"]["final"]["held_empty"]


def test_wifi_outage(client, live):
    dev = live.dev

    def outage():
        time.sleep(0.6)
        dev.online = False
        time.sleep(3.0)
        dev.online = True
    threading.Thread(target=outage, daemon=True).start()
    msgs = []
    r = drills.run(client, "wifi", lease=2, events=HeldPoller(dev), window=5, restore_wait=10, renew_every=0.2,
                   progress=msgs.append, inject=None)
    o = r["observed"]
    assert r["ok"] is True, r["detail"]
    assert o["down"] and o["restored"] and o["failed_requests"] >= 1
    assert o["release_source"] == "rawinput" and abs(o["release_vs_lease_ms"]) < 600
    assert o["after"]["stopped"]["why"] == "lease" and o["first_request_ok"]
    assert o["release_device_vs_lease_ms"] is not None
    assert any("断网" in m for m in msgs)


def test_wifi_device_side_only(client, live):
    dev = live.dev

    def outage():
        time.sleep(0.5)
        dev.online = False
        time.sleep(2.8)
        dev.online = True
    threading.Thread(target=outage, daemon=True).start()
    r = drills.run(client, "wifi", lease=2, events=None, window=5, restore_wait=10, renew_every=0.2, inject=None)
    assert r["ok"] is True, r["detail"]
    assert r["observed"]["release_source"] == "device"


def test_new_client_shares_pool(fake, key):
    """concurrent 的两个 Client 是同一进程里的两个实例：连接池与 nonce 缓存按地址共用。"""
    a, b = Client(fake.url, key), Client(fake.url, key)
    a.hid()
    assert drills._cache_state(b)["nonces"] >= 1


def test_wifi_injected(client, live):
    """故障注入：主机让设备断网 3 秒，全自动；F18 在租约到期附近松开，恢复后自动重连。"""
    msgs = []
    r = drills.run(client, "wifi", lease=2, events=HeldPoller(live.dev), window=5, restore_wait=10, renew_every=0.2,
                   progress=msgs.append, inject=3)
    o = r["observed"]
    assert r["ok"] is True, r["detail"]
    assert o["injected"] == 3 and o["down"] and o["restored"]
    assert o["after"]["stopped"]["why"] == "lease" and o["first_request_ok"]
    assert any("故障注入" in m for m in msgs) and not any("请在" in m for m in msgs)


def test_crash_injected(client, live):
    """故障注入崩溃：按住 F19 时崩溃，重启后开机原因、转储、黑匣子上一次的结束方式都对，转储存下并清掉。"""
    dev = live.dev
    dev.seed_log(7, build=dev.slots[dev.running]["build"])
    msgs = []
    r = drills.run(client, "crash", events=HeldPoller(dev), settle_s=0, keep_dump=False, progress=msgs.append)
    o = r["observed"]
    assert r["ok"] is True, r["detail"]
    assert o["reset_reason"] == "panic" and o["crash_present"] and o["running_after"] == o["running_before"]
    assert o["blackbox"]["ended"] == "panic" and o["blackbox"]["mark_found"]
    assert o["f19_released"] is True and dev.crash is None


def test_crash_wdt_without_card(client, live):
    live.dev.sd_present = False
    r = drills.run(client, "crash-wdt", events=None, settle_s=0, keep_dump=False)
    assert r["ok"] is True, r["detail"]
    assert r["observed"]["reset_reason"] == "int_wdt" and r["observed"]["blackbox"] is None
    assert "黑匣子这一项没测" in r["detail"]


def test_judge_crash():
    base = dict(kind="panic", came_back=True, reset_reason="panic", crash_present=True, crash_build="b", build_before="b",
                mode="kernel", running_before="kernel_a", running_after="kernel_a", ota_state="valid", held_empty=True,
                armed=False, f19_released=True, blackbox={"ended": "panic", "mark_found": True})
    assert drills.judge_crash(base) == (True, [])
    ok, p = drills.judge_crash({**base, "running_after": "rescue", "reset_reason": "sw", "f19_released": False,
                                "blackbox": {"ended": None, "mark_found": False}})
    assert not ok and len(p) == 5


def test_crash_inject_bad_kind(client):
    with pytest.raises(StickError) as e:
        client.crash_inject("oops")
    assert e.value.code == "bad_args"


def test_wifi_inject_bad_seconds(client):
    with pytest.raises(StickError) as e:
        client.net_drop(0)
    assert e.value.code == "bad_args"
