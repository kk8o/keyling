"""故障演练（工作包 F）：kill-host、reboot、concurrent、soak、usb、wifi、crash、crash-wdt。规格见 docs/interfaces.md 第 3、8 节。

- 只发 F13–F24（前台程序不响应），不点鼠标。每个演练结束时都急停上锁（disarm）并核对 held 为空。
- Windows 上用 Raw Input（stick.rawinput.Listener）看电脑实际收到的键；不是 Windows、监听起不来或收不到本设备的输入时，
  这部分观测记 None 并在 detail 里说明，判定退回设备端（GET /v1/hid 的 held、stopped.ms 换算到主机时钟）。
- run(c, name, minutes=None, lease=None, progress=None) 给命令行与 MCP 用；各 drill_* 的时长参数可调短，测试用假设备与替身事件源。
- 判定都拆成纯函数（judge_*、key_edges、frame_stats 等），不依赖真设备也能测。
"""
from __future__ import annotations

import ctypes
import http.client
import json
import math
import os
import queue
import random
import signal
import statistics
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Callable, Optional

from . import client as _client
from . import hidtl, ops, rawinput
from .client import Client, StickError
from .hidtl import OP_KEY_DOWN, OP_KEY_UP, OP_NOP, Rec

NAMES = ["kill-host", "reboot", "concurrent", "soak", "usb", "wifi", "crash", "crash-wdt"]
AUTO = "auto"                       # events / present 的默认值：自动打开 Raw Input / 查 Windows 设备列表
Progress = Optional[Callable[[str], None]]


def _say(cb: Progress, msg: str) -> None:
    if cb:
        cb(msg)


# ==== 键码与事件（纯函数） ====
def usage(n: int) -> int:
    """F13–F24 的键盘用途码（0x68–0x73）。"""
    return hidtl.KEYS[f"F{n}"]


def vkey(n: int) -> int:
    """F13–F24 的 Windows 虚拟键码（0x7C–0x87）。"""
    return rawinput.VK[f"F{n}"]


def fkey_of_usage(u: int) -> Optional[int]:
    return 13 + u - 0x68 if 0x68 <= u <= 0x73 else None


def _is_key(e: dict, n: int) -> bool:
    return e.get("kind") == "key" and (e.get("vkey") == vkey(n) or e.get("make") == rawinput.SCAN[f"F{n}"])


def key_edges(events: list[dict], n: int) -> list[tuple[float, bool]]:
    """某个 Fn 键的按下 / 松开沿 [(t, up)]，按住时 Windows 的自动重复（连续按下）只留第一个。"""
    out = []
    down = False
    for e in events:
        if not _is_key(e, n):
            continue
        if not e["up"]:
            if down:
                continue
            down = True
        else:
            down = False
        out.append((e["t"], bool(e["up"])))
    return out


def first_edge(edges: list[tuple[float, bool]], up: bool, after: float = -math.inf) -> Optional[float]:
    for t, u in edges:
        if u == up and t >= after:
            return t
    return None


def count_edges(edges: list[tuple[float, bool]], up: bool, after: float = -math.inf,
                before: float = math.inf) -> int:
    return sum(1 for t, u in edges if u == up and after <= t < before)


def frames_from_events(events: list[dict], keys: list[int]) -> list[tuple[float, int, bool]]:
    """多个 Fn 键的帧 [(t, n, up)]，按到达顺序；每个键的自动重复去掉。"""
    down: dict[int, bool] = {}
    out = []
    for e in events:
        if e.get("kind") != "key":
            continue
        n = next((k for k in keys if _is_key(e, k)), None)
        if n is None:
            continue
        if not e["up"]:
            if down.get(n):
                continue
            down[n] = True
        else:
            down[n] = False
        out.append((e["t"], n, bool(e["up"])))
    return out


def planned_frames(recs: list[Rec]) -> list[tuple[int, int, bool]]:
    """时间线里 F13–F24 的按下 / 松开帧 [(规划毫秒, n, up)]（hidtl.schedule_ms 的时刻）。"""
    out = []
    for r, ms in zip(recs, hidtl.schedule_ms(recs)):
        if r.op in (OP_KEY_DOWN, OP_KEY_UP):
            n = fkey_of_usage(r.a)
            if n is not None:
                out.append((ms, n, r.op == OP_KEY_UP))
    return out


def pct(vals: list[float], q: float) -> Optional[float]:
    """最近秩百分位（q 0–1）；空列表 None。"""
    s = sorted(vals)
    if not s:
        return None
    return s[min(len(s) - 1, max(0, math.ceil(q * len(s)) - 1))]


def _stats(errs: list[float]) -> dict:
    a = [abs(x) for x in errs]
    r = lambda v: None if v is None else round(v, 2)  # noqa: E731
    return {"n": len(a), "med_ms": r(statistics.median(a)) if a else None, "p95_ms": r(pct(a, 0.95)),
            "max_ms": r(max(a)) if a else None}


def frame_stats(actual: list[tuple[float, int, bool]], planned: list[tuple[int, int, bool]],
                t0: float, period: float = 60.0) -> dict:
    """实际帧与规划帧按顺序对齐（键与方向要一致，第一次对不上就停），算相邻间隔误差（实际间隔 − 规划间隔，毫秒）；
    按实际时刻离 t0 的 period 秒分桶汇总（中位、p95、最大，取绝对值）。"""
    m = 0
    mismatch = None
    for i in range(min(len(actual), len(planned))):
        if actual[i][1:] != planned[i][1:]:
            mismatch = i
            break
        m = i + 1
    if mismatch is None and len(actual) != len(planned):
        mismatch = m
    errs: list[tuple[float, float]] = []
    for i in range(1, m):
        da = (actual[i][0] - actual[i - 1][0]) * 1000
        dp = planned[i][0] - planned[i - 1][0]
        errs.append((actual[i][0], da - dp))
    buckets: dict[int, list[float]] = {}
    counts: dict[int, int] = {}
    for t, _, _ in actual:
        k = max(0, int((t - t0) // period))
        counts[k] = counts.get(k, 0) + 1
    for t, e in errs:
        buckets.setdefault(max(0, int((t - t0) // period)), []).append(e)
    per = [{"i": k, "frames": counts.get(k, 0), **_stats(buckets.get(k, []))}
           for k in range(max(list(counts) + list(buckets) + [-1]) + 1)]
    return {"frames": len(actual), "planned": len(planned), "matched": m, "mismatch_at": mismatch,
            "total": _stats([e for _, e in errs]), "per_period": per}


def monotonic(vals: list) -> bool:
    """不减。"""
    return all(b >= a for a, b in zip(vals, vals[1:]))


def held_empty(st: Optional[dict]) -> Optional[bool]:
    if not st or "held" not in st:
        return None
    h = st.get("held") or {}
    return not h.get("keys") and not h.get("buttons") and not h.get("consumer")


def _why(st: Optional[dict]) -> Optional[str]:
    return ((st or {}).get("stopped") or {}).get("why")


# ==== 时间线 ====
def hold_recs(n: int, seconds: float) -> list[Rec]:
    """按住 Fn，NOP 撑 seconds 秒，最后松开（兜底：租约 / 急停没生效时也会松开）。"""
    recs = [Rec(0, OP_KEY_DOWN, usage(n))]
    ms = int(seconds * 1000)
    while ms > 0:
        d = min(ms, hidtl.DT_MAX)
        recs.append(Rec(d, OP_NOP))
        ms -= d
    recs.append(Rec(0, OP_KEY_UP, usage(n)))
    return recs


def tap_recs(n: int, count: int, hold_ms: int = 50, gap_ms: int = 200) -> list[Rec]:
    """Fn 点按 count 次：按下、按住 hold_ms、松开、隔 gap_ms 再按。"""
    recs = []
    for i in range(count):
        recs += [Rec(0 if i == 0 else gap_ms, OP_KEY_DOWN, usage(n)), Rec(hold_ms, OP_KEY_UP, usage(n))]
    return recs


SOAK_KEYS = list(range(16, 25))      # F16–F24


def soak_batch(rng: random.Random, ms: int = 5000) -> list[Rec]:
    """约 ms 毫秒的节奏时间线：单键点按（按住 30–200 ms）、两键交叠按住、偶尔长 NOP。
    按住不超过 200 ms（Windows 自动重复最短 250 ms 起）；每条只改一个键，一条记录对应 Raw Input 的一个事件；批尾全部松开。"""
    recs: list[Rec] = []
    t = 0
    while t < ms:
        x = rng.random()
        gap = rng.randint(20, 180)
        if x < 0.12:
            d = rng.randint(150, 600)
            recs.append(Rec(d, OP_NOP))
            t += d
        if x < 0.3:
            k1, k2 = rng.sample(SOAK_KEYS, 2)
            d1, d2, d3 = rng.randint(15, 60), rng.randint(20, 80), rng.randint(15, 60)
            recs += [Rec(gap, OP_KEY_DOWN, usage(k1)), Rec(d1, OP_KEY_DOWN, usage(k2)),
                     Rec(d2, OP_KEY_UP, usage(k1)), Rec(d3, OP_KEY_UP, usage(k2))]
            t += gap + d1 + d2 + d3
        else:
            k = rng.choice(SOAK_KEYS)
            hold = rng.randint(30, 200)
            recs += [Rec(gap, OP_KEY_DOWN, usage(k)), Rec(hold, OP_KEY_UP, usage(k))]
            t += gap + hold
    return recs


# ==== 观测：Raw Input 与 Windows 设备列表 ====
class _Raw:
    """Raw Input 观测（或测试替身：有 start / stop / snapshot 的对象）。on 为 False 时这部分观测记 None。"""

    def __init__(self, src, why: str = ""):
        self.src = src
        self.why = why

    @classmethod
    def open(cls, events) -> "_Raw":
        if events is None:
            return cls(None, "没开 Raw Input 观测")
        if events == AUTO:
            if sys.platform != "win32":
                return cls(None, "不是 Windows，没有 Raw Input")
            try:
                lis = rawinput.Listener()
                lis.start()
                return cls(lis)
            except StickError as e:
                return cls(None, f"Raw Input 起不来：{e.message or e.code}")
        try:
            events.start()
        except StickError as e:
            return cls(None, f"Raw Input 起不来：{e.message or e.code}")
        return cls(events)

    @property
    def on(self) -> bool:
        return self.src is not None

    def deaf(self, why: str = "收不到本设备的输入（设备没插在这台电脑上？）") -> None:
        """有监听但没收到本设备的输入：之后的 Raw Input 观测都记 None。"""
        self.close()
        self.src = None
        self.why = why

    def events(self) -> list[dict]:
        return self.src.snapshot() if self.src else []

    def close(self) -> None:
        if self.src:
            try:
                self.src.stop()
            except Exception:  # noqa: BLE001
                pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


_win_list = None


def usb_present(tag: str = rawinput.DEVICE_TAG) -> Optional[bool]:
    """Windows：Raw Input 设备列表里有没有 VID 303A / PID 82F0（拔出 / 重新枚举看这个）。非 Windows 或查不了 None。"""
    global _win_list
    if sys.platform != "win32":
        return None
    try:
        from ctypes import wintypes
        if _win_list is None:
            class RIDL(ctypes.Structure):
                _fields_ = [("hDevice", wintypes.HANDLE), ("dwType", wintypes.DWORD)]

            u32 = ctypes.WinDLL("user32", use_last_error=True)
            gl = u32.GetRawInputDeviceList
            gl.argtypes = [ctypes.POINTER(RIDL), ctypes.POINTER(wintypes.UINT), wintypes.UINT]
            gl.restype = wintypes.UINT
            gi = u32.GetRawInputDeviceInfoW
            gi.argtypes = [wintypes.HANDLE, wintypes.UINT, wintypes.LPVOID, ctypes.POINTER(wintypes.UINT)]
            gi.restype = wintypes.UINT
            _win_list = (RIDL, gl, gi)
        RIDL, gl, gi = _win_list
        bad = 0xFFFFFFFF
        n = wintypes.UINT(0)
        if gl(None, ctypes.byref(n), ctypes.sizeof(RIDL)) == bad:
            return None
        cap = wintypes.UINT(n.value + 8)
        arr = (RIDL * cap.value)()
        got = gl(arr, ctypes.byref(cap), ctypes.sizeof(RIDL))
        if got == bad:
            return None
        for i in range(got):
            sz = wintypes.UINT(0)
            gi(arr[i].hDevice, 0x20000007, None, ctypes.byref(sz))   # RIDI_DEVICENAME
            buf = ctypes.create_unicode_buffer(sz.value + 1)
            if gi(arr[i].hDevice, 0x20000007, buf, ctypes.byref(sz)) not in (0, bad) and tag.upper() in buf.value.upper():
                return True
        return False
    except Exception:  # noqa: BLE001
        return None


class _Presence:
    """后台每隔 every 秒查一次设备在不在（usb_present 或测试替身），记下变化 [(t, 在不在)]。查不了（None）就不起线程。"""

    def __init__(self, present, every: float = 0.1):
        self.fn = usb_present if present == AUTO else (present or (lambda: None))
        self.every = every
        self.log: list[tuple[float, bool]] = []
        self.known = False
        self._stop = threading.Event()
        self._th: Optional[threading.Thread] = None

    def __enter__(self):
        v = self.fn()
        if v is not None:
            self.known = True
            self.log.append((time.time(), v))
            self._th = threading.Thread(target=self._run, daemon=True)
            self._th.start()
        return self

    def __exit__(self, *a):
        self._stop.set()
        if self._th:
            self._th.join(2)

    def _run(self) -> None:
        while not self._stop.wait(self.every):
            v = self.fn()
            if v is not None and v != self.log[-1][1]:
                self.log.append((time.time(), v))

    def first(self, value: bool, after: float = -math.inf) -> Optional[float]:
        return next((t for t, v in self.log if v == value and t >= after), None)

    def gone_back(self, after: float) -> tuple[Optional[float], Optional[float]]:
        """after 之后第一次消失、之后第一次重新出现的时刻。"""
        g = self.first(False, after)
        return g, (self.first(True, g) if g is not None else None)


# ==== 设备侧小工具 ====
def _need_mounted(c: Client) -> dict:
    st = c.hid()
    if st.get("usb") != "hid" or not st.get("mounted"):
        raise StickError("not_mounted", "设备没有作为 HID 枚举：确认 USB 已插、USB 模式是 hid（stick usb hid）",
                         data={"hid": st})
    return st


def _clock(c: Client) -> Optional[float]:
    """设备开机时刻在主机时钟（time.time()）上的位置：主机时刻 = 它 + 设备毫秒 / 1000。误差约半个请求。"""
    try:
        t0 = time.time()
        info = c.info(timeout=3)
        t1 = time.time()
        return (t0 + t1) / 2 - info.get("uptime_ms", 0) / 1000
    except StickError:
        return None


def _dev_time(clock: Optional[float], stopped: Optional[dict]) -> Optional[float]:
    if clock is None or not stopped or stopped.get("ms") is None:
        return None
    return clock + stopped["ms"] / 1000


def _probe_info(host: str, port: int, timeout: float = 2.0) -> Optional[dict]:
    """新开一条连接查 /v1/info（不经连接池，免得把别的 Client 池里的旧连接用掉）；连不上 None。"""
    conn = http.client.HTTPConnection(host, port, timeout=timeout)
    try:
        conn.request("GET", "/v1/info")
        r = conn.getresponse()
        data = r.read()
        return json.loads(data.decode("utf-8", "replace")) if r.status == 200 else None
    except (OSError, http.client.HTTPException, ValueError):
        return None
    finally:
        conn.close()


def _cache_state(c: Client) -> dict:
    """连接池里这台设备的空闲连接数、nonce 缓存数（跨 Client 共用）。"""
    addr = (c.host, c.port)
    with _client._lock:
        return {"pooled": len(_client._pool.get(addr, [])), "nonces": len(_client._nonces.get(addr, []))}


def _counted(c: Client, fn: Callable[[], dict]) -> tuple[Optional[dict], int, Optional[str]]:
    """调 fn()，数这期间在线上真发了几个 HTTP 请求（含取 nonce、连接失效重发、bad_nonce 重发）。返回 (结果, 次数, 错误码)。"""
    n = [0]
    orig = Client._send_on

    def wrapped(*a, **k):
        n[0] += 1
        return orig(*a, **k)

    c._send_on = wrapped   # 实例属性盖过静态方法，只影响这个 Client
    try:
        return fn(), n[0], None
    except StickError as e:
        return None, n[0], e.code
    finally:
        del c._send_on


def _poll(fn: Callable[[], Optional[dict]], until: Callable[[dict], bool], timeout: float,
          every: float = 0.05) -> tuple[Optional[dict], Optional[float]]:
    """反复调 fn 直到 until(结果) 为真；返回 (最后的结果, 满足时的 time.time())，超时第二项为 None。"""
    deadline = time.monotonic() + timeout
    last = None
    while True:
        try:
            last = fn()
        except StickError:
            last = None
        if last is not None and until(last):
            return last, time.time()
        if time.monotonic() >= deadline:
            return last, None
        time.sleep(every)


def _held_has(st: dict, n: int) -> bool:
    return usage(n) in ((st.get("held") or {}).get("keys") or [])


def _ms(dt: Optional[float]) -> Optional[int]:
    return None if dt is None else int(round(dt * 1000))


def _raw_note(raw: _Raw, obs: dict) -> str:
    if raw.on:
        obs["rawinput"] = True
        return ""
    obs["rawinput"] = None
    obs["rawinput_why"] = raw.why
    return f"（Raw Input 观测记 None：{raw.why}；按设备端状态判定）"


# ==== 1. kill-host ====
CHILD = r'''
import json, os, sys, time
from stick import hidtl
from stick.client import Client
url, lease, hold_s, u = sys.argv[1], int(sys.argv[2]), float(sys.argv[3]), int(sys.argv[4])
try:
    c = Client(url, bytes.fromhex(os.environ.pop("STICK_DRILL_KEY")), timeout=10)
    recs = [hidtl.Rec(0, hidtl.OP_KEY_DOWN, u)]
    ms = int(hold_s * 1000)
    while ms > 0:
        d = min(ms, hidtl.DT_MAX)
        recs.append(hidtl.Rec(d, hidtl.OP_NOP))
        ms -= d
    recs.append(hidtl.Rec(0, hidtl.OP_KEY_UP, u))
    t0 = time.time()
    c.hid_arm(lease)
    t1 = time.time()
    r = c.hid_timeline(hidtl.encode(recs), tag="drill-kill-host")
    print(json.dumps({"ok": True, "pid": os.getpid(), "t_arm": (t0 + t1) / 2, "seq": r.get("seq")}), flush=True)
except Exception as e:
    print(json.dumps({"ok": False, "error": f"{type(e).__name__}: {e}"}), flush=True)
    sys.exit(1)
while True:
    time.sleep(60)
'''


def _spawn_child(c: Client, lease: int, hold_s: float, n: int, python: Optional[str]) -> subprocess.Popen:
    env = dict(os.environ)
    env["STICK_DRILL_KEY"] = c.key.hex()           # 走环境变量，不上命令行
    pkg_parent = str(Path(__file__).resolve().parent.parent)
    env["PYTHONPATH"] = pkg_parent + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    env["PYTHONIOENCODING"] = "utf-8"
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
    return subprocess.Popen([python or sys.executable, "-c", CHILD, c.url, str(lease), str(hold_s), str(usage(n))],
                            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            env=env, creationflags=flags)


def _read_hello(proc: subprocess.Popen, timeout: float) -> dict:
    q: queue.Queue = queue.Queue()

    def reader():
        for line in iter(proc.stdout.readline, b""):
            q.put(line.decode("utf-8", "replace").strip())
        q.put(None)

    threading.Thread(target=reader, daemon=True).start()
    other = []
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            line = q.get(timeout=max(0.01, deadline - time.monotonic()))
        except queue.Empty:
            break
        if line is None:
            break
        try:
            d = json.loads(line)
            if isinstance(d, dict) and "ok" in d:
                return d
        except ValueError:
            other.append(line)
    return {"ok": False, "error": " / ".join(other[-5:]) or f"{timeout:.0f} 秒内子进程没回话"}


def _kill(proc: subprocess.Popen, pid: Optional[int]) -> None:
    """杀子进程：先杀真正的解释器进程（Windows 的 venv python.exe 是启动器，真进程是它的子进程），再杀启动器。
    Windows 上 os.kill / Popen.kill 都是 TerminateProcess。"""
    if pid and pid != proc.pid:
        try:
            os.kill(pid, getattr(signal, "SIGKILL", signal.SIGTERM))
        except OSError:
            pass
    try:
        proc.kill()
    except OSError:
        pass


def judge_kill(lease: float, left_s: Optional[float], delay_s: Optional[float], st: Optional[dict],
               slack: float = 1.5) -> tuple[bool, list[str]]:
    """kill 后 F13 松开距 kill 的时间应在租约剩余之内（≤ 剩余 + slack，剩余不明按整个租约）；之后 why lease、held 空、queue 0。"""
    p = []
    limit = (lease if left_s is None else min(lease, max(0.0, left_s))) + slack
    if delay_s is None:
        p.append("没观测到 F13 松开")
    elif delay_s > limit:
        p.append(f"F13 在 kill 后 {delay_s:.2f} 秒才松开，超过租约剩余 + {slack} 秒（{limit:.2f}）")
    if st is None:
        p.append("kill 后读不到设备状态")
    else:
        if _why(st) != "lease":
            p.append(f"stopped.why 是 {_why(st)!r}，应为 lease")
        if not held_empty(st):
            p.append(f"held 不空：{st.get('held')}")
        if int(st.get("queue") or 0) != 0:
            p.append(f"queue 还有 {st.get('queue')}")
        if st.get("armed"):
            p.append("还在解锁")
    return not p, p


def drill_kill_host(c: Client, obs: dict, lease: int = 4, events=AUTO, progress: Progress = None,
                    python: Optional[str] = None) -> tuple[Optional[bool], str]:
    if not 1 <= int(lease) <= 60:
        raise StickError("bad_args", "kill-host 的租约要在 1–60 秒")
    if not c.key:
        raise StickError("no_key", "没有这台设备的密钥")
    lease = int(lease)
    st0 = _need_mounted(c)
    stopped0 = st0.get("stopped")
    clock = _clock(c)
    obs["lease_s"] = lease
    _say(progress, f"kill-host：子进程解锁 {lease} 秒并按住 F13，确认按下后杀掉它，看设备在租约到期时松开")
    with _Raw.open(events) as raw:
        proc = _spawn_child(c, lease, lease + 20, 13, python)
        pid = None
        try:
            hello = _read_hello(proc, 20)
            if not hello.get("ok"):
                raise StickError("drill_failed", f"子进程没把时间线发出去：{hello.get('error')}")
            pid, t_arm = hello.get("pid"), float(hello["t_arm"])
            obs["child_seq"] = hello.get("seq")
            st, t_dev_down = _poll(c.hid, lambda s: _held_has(s, 13), 3.0)
            if t_dev_down is None:
                raise StickError("drill_failed", "子进程下发后 3 秒内设备没按住 F13", data={"hid": st})
            t_raw_down = None
            if raw.on:
                deadline = time.monotonic() + 0.5
                while t_raw_down is None and time.monotonic() < deadline:
                    t_raw_down = first_edge(key_edges(raw.events(), 13), up=False)
                    if t_raw_down is None:
                        time.sleep(0.02)
                if t_raw_down is None:
                    raw.deaf()
            st_k = c.hid()
            t_kill = time.time()
            _kill(proc, pid)
            left = lease - (t_kill - t_arm)
            obs.update(left_at_kill_s=round(left, 3), armed_left_s_device=st_k.get("armed_left_s"))
            _say(progress, f"已杀掉子进程（租约剩余约 {left:.1f} 秒），等设备自己松开…")
            st_rel, t_poll_rel = _poll(c.hid, lambda s: not _held_has(s, 13) or s.get("stopped") != stopped0,
                                       lease + 5.0)
            time.sleep(0.3)
            st_after = c.hid()
        finally:
            _kill(proc, pid)
            try:
                proc.wait(5)
            except subprocess.TimeoutExpired:
                pass
        t_dev_rel = _dev_time(clock, st_after.get("stopped") if st_after.get("stopped") != stopped0 else None)
        delay_dev = (t_dev_rel if t_dev_rel is not None else t_poll_rel)
        delay_dev = None if delay_dev is None else delay_dev - t_kill
        delay_raw = None
        if raw.on:
            t_up = first_edge(key_edges(raw.events(), 13), up=True, after=t_raw_down)
            delay_raw = None if t_up is None else t_up - t_kill
        note = _raw_note(raw, obs)
    obs.update(release_delay_ms=_ms(delay_raw) if raw.on else None, release_delay_device_ms=_ms(delay_dev),
               stopped=st_after.get("stopped"), held=st_after.get("held"), queue=st_after.get("queue"),
               armed=st_after.get("armed"))
    delay = delay_raw if raw.on else delay_dev
    ok, p = judge_kill(lease, left, delay, st_after)
    if not ok:
        return False, "不通过：" + "；".join(p) + note
    src = "Raw Input" if raw.on else "设备端"
    return True, f"通过：kill 时租约剩余 {left:.2f} 秒，F13 在 kill 后 {delay:.2f} 秒松开（{src}），why lease、held 空、队列 0{note}"


# ==== 2. reboot ====
def judge_reboot(o: dict) -> tuple[bool, list[str]]:
    p = []
    if not o.get("came_back"):
        p.append("设备没有重新上线")
        return False, p
    if not o.get("first_request_ok"):
        p.append(f"原来那个 Client 重启后第一次请求失败（{o.get('first_request_error')}）")
    if o.get("build_before") != o.get("build_after"):
        p.append(f"构建号变了：{o.get('build_before')} → {o.get('build_after')}")
    if o.get("ota_state") != "valid":
        p.append(f"otadata 状态是 {o.get('ota_state')!r}，应为 valid")
    if o.get("mode") not in (None, "kernel"):
        p.append(f"重启后跑的是 {o.get('mode')}")
    if o.get("held_empty") is False:
        p.append(f"held 不空：{o.get('held')}")
    if o.get("armed"):
        p.append("重启后还是解锁状态")
    if o.get("mounted") is False:
        p.append("重启后 USB 没重新枚举（mounted false）")
    if o.get("f14_after_reboot") not in (None, 0):
        p.append(f"重启后还收到 {o['f14_after_reboot']} 次 F14")
    return not p, p


def drill_reboot(c: Client, obs: dict, lease: int = 30, events=AUTO, present=AUTO, progress: Progress = None,
                 up_timeout: float = 60.0, mount_timeout: float = 15.0, after_s: float = 1.5,
                 lead_s: float = 2.0) -> tuple[Optional[bool], str]:
    _need_mounted(c)
    t_i = time.time()
    info0 = c.info()
    obs["build_before"] = (info0.get("fw") or {}).get("build")
    _say(progress, f"reboot：解锁并下发 10 秒 F14 点按，{lead_s:g} 秒后经另一个 Client 重启设备")
    with _Raw.open(events) as raw, _Presence(present) as pres:
        c.hid_arm(int(lease))
        ops.hid_play(c, tap_recs(14, 40, 50, 200), wait=False, extended=True, tag="drill-reboot")
        time.sleep(lead_s)
        c2 = Client(c.url, c.key, timeout=5)
        obs["cache_before"] = _cache_state(c)
        u_at = info0.get("uptime_ms", 0) + (time.time() - t_i) * 1000
        t_reboot = time.time()
        c2.reboot()
        t_reply = time.time()
        _say(progress, "已请求重启，等设备重新上线…")
        went_down = False
        info1 = None
        deadline = time.monotonic() + up_timeout
        while time.monotonic() < deadline:
            inf = _probe_info(c.host, c.port, 2.0)
            if inf is None:
                went_down = True
            elif went_down or inf.get("uptime_ms", 0) < u_at:
                info1 = inf
                break
            time.sleep(0.2)
        obs["came_back"] = info1 is not None
        if info1 is None:
            return False, f"不通过：{up_timeout:.0f} 秒内设备没有重新上线"
        t_up = time.time()
        obs["reboot_ms"] = _ms(t_up - t_reboot)
        # 原来那个 Client：池里可能还有重启前的连接，缓存的 nonce 已失效；看第一次请求能不能自己恢复
        base = 1 if obs["cache_before"]["nonces"] else 2
        st, n, err = _counted(c, c.hid)
        obs.update(first_request_ok=st is not None, first_request_error=err, first_request_sends=n,
                   first_request_retried=n > base)
        if st is None:
            st = c.hid()
        st, t_m = _poll(c.hid, lambda s: bool(s.get("mounted")), mount_timeout, 0.3)
        info2 = c.info()
        time.sleep(max(0.5, t_reply + after_s + 1.0 - time.time()))   # 至少看到「回复 + after_s」之后一秒的输入
        gone, back = pres.gone_back(t_reboot)
        obs.update(build_after=(info2.get("fw") or {}).get("build"), ota_state=(info2.get("ota") or {}).get("state"),
                   mode=info2.get("mode"), held=(st or {}).get("held"), held_empty=held_empty(st),
                   armed=(st or {}).get("armed"), mounted=(st or {}).get("mounted"),
                   usb_gone=(gone is not None) if pres.known else None,
                   usb_gone_ms=_ms(gone - t_reboot) if gone else None, usb_back_ms=_ms(back - t_reboot) if back else None)
        if raw.on:
            edges = key_edges(raw.events(), 14)
            before = count_edges(edges, False, before=t_reboot)
            if not before:
                raw.deaf()
            else:
                obs["f14_before_reboot"] = before
                obs["f14_after_reboot"] = count_edges(edges, False, after=t_reply + after_s)
                last = max((t for t, _ in edges), default=None)
                obs["last_f14_after_reply_ms"] = _ms(last - t_reply) if last else None
        note = _raw_note(raw, obs)
        if not raw.on:
            obs["f14_after_reboot"] = None
    ok, p = judge_reboot(obs)
    usb = {True: f"，Windows 端设备断开 {obs['usb_gone_ms']} ms、重新出现 {obs['usb_back_ms']} ms（距重启请求）",
           False: "，Windows 设备列表里没看到设备断开（重新枚举可能太快，没采到）", None: ""}[obs["usb_gone"]]
    if not ok:
        return False, "不通过：" + "；".join(p) + usb + note
    retry = "需要" if obs["first_request_retried"] else "不需要"
    return True, (f"通过：重启 {obs['reboot_ms'] / 1000:.1f} 秒后上线，原 Client 第一次请求成功（{retry}重试，"
                  f"线上 {n} 次），构建号 {obs['build_after']} 不变、otadata valid、held 空、未解锁{usb}{note}")


# ==== 3. concurrent ====
def judge_concurrent(o: dict) -> tuple[bool, list[str]]:
    p = []
    if _why(o.get("after_stop")) != "host":
        p.append(f"B 急停后 stopped.why 是 {_why(o.get('after_stop'))!r}，应为 host")
    st = o.get("after_stop") or {}
    if int(st.get("queue") or 0) or st.get("batch") or not held_empty(st):
        p.append(f"B 急停后 A 的队列没清 / 还按着：queue {st.get('queue')}、held {st.get('held')}")
    if o.get("sent_grew"):
        p.append("B 急停后设备还在发帧（sent 增加）")
    if o.get("a_after_stop") != "hid_locked":
        p.append(f"B 急停后 A 再发应回 hid_locked，实际 {o.get('a_after_stop')!r}")
    if o.get("f15_after_stop") not in (None, 0):
        p.append(f"B 急停后还收到 {o['f15_after_stop']} 次 F15 按下")
    seqs = o.get("seqs") or {}
    allseq = [s for v in seqs.values() for s in v]
    if o.get("errors"):
        p.append("交替提交出错：" + "，".join(o["errors"]))
    if len(set(allseq)) != len(allseq):
        p.append(f"seq 有重复：{seqs}")
    for k, v in seqs.items():
        if v != sorted(v):
            p.append(f"{k} 的 seq 不单调：{v}")
        if len(v) != o.get("rounds"):
            p.append(f"{k} 只完成 {len(v)}/{o.get('rounds')} 批")
    if not o.get("all_done", False):
        p.append("有批次没等到执行完")
    if not o.get("samples_monotonic", True):
        p.append("采样到的 last_seq / done_seq 有回退或 done_seq > last_seq")
    for k in ("f15_phase2", "f16_phase2"):
        if o.get(k) is not None and o[k] != o.get("taps_each"):
            p.append(f"{k} 收到 {o[k]} 次，应为 {o.get('taps_each')}")
    return not p, p


def drill_concurrent(c: Client, obs: dict, lease: int = 30, events=AUTO, progress: Progress = None,
                     rounds: int = 3) -> tuple[Optional[bool], str]:
    _need_mounted(c)
    a, b = c, Client(c.url, c.key, timeout=c.timeout)
    _say(progress, "concurrent：A 解锁并下发 4 秒 F15 点按，1 秒后 B 急停；再 A、B 并发各发几段短序列")
    with _Raw.open(events) as raw:
        a.hid_arm(int(lease))
        r = ops.hid_play(a, tap_recs(15, 20, 40, 160), wait=False, extended=True, tag="drill-conc-a")
        obs["seq_long"] = r.get("seq")
        time.sleep(1.0)
        t_s0 = time.time()
        b.hid_disarm()
        t_s1 = time.time()
        obs["disarm_ms"] = _ms(t_s1 - t_s0)
        time.sleep(0.3)
        st1 = a.hid()
        time.sleep(0.5)
        st2 = a.hid()
        obs["after_stop"] = {k: st2.get(k) for k in ("stopped", "queue", "batch", "held", "armed", "done_seq",
                                                      "last_seq")}
        obs["sent_grew"] = int(st2.get("sent") or 0) > int(st1.get("sent") or 0)
        try:
            a.hid_timeline(hidtl.encode(tap_recs(15, 1, 30)), tag="drill-conc-a2")
            obs["a_after_stop"] = "accepted"
        except StickError as e:
            obs["a_after_stop"] = e.code
        t_p2 = time.time()
        # 交替 / 并发提交：两个线程各用自己的 Client，另一个线程采样 last_seq / done_seq
        a.hid_arm(int(lease))
        seqs: dict[str, list[int]] = {"A": [], "B": []}
        done: list[bool] = []
        errors: list[str] = []
        samples: list[tuple[int, int]] = []
        stop = threading.Event()

        def sampler():
            cc = Client(c.url, c.key, timeout=5)
            while not stop.is_set():
                try:
                    s = cc.hid()
                    samples.append((int(s.get("last_seq") or 0), int(s.get("done_seq") or 0)))
                except StickError:
                    pass
                time.sleep(0.05)

        def worker(name: str, cl: Client, n: int):
            for i in range(rounds):
                try:
                    rr = ops.hid_play(cl, tap_recs(n, 2, 40, 60), wait=True, extended=True, tag=f"drill-conc-{name}{i}")
                    seqs[name].append(int(rr["seq"]))
                    done.append(bool(rr.get("done")))
                except StickError as e:
                    errors.append(f"{name}{i} {e.code}")
                time.sleep(random.uniform(0, 0.05))

        th = [threading.Thread(target=sampler, daemon=True),
              threading.Thread(target=worker, args=("A", a, 15), daemon=True),
              threading.Thread(target=worker, args=("B", b, 16), daemon=True)]
        for t in th:
            t.start()
        for t in th[1:]:
            t.join(60)
        stop.set()
        th[0].join(2)
        time.sleep(0.3)
        obs.update(rounds=rounds, taps_each=2 * rounds, seqs=seqs, errors=errors,
                   all_done=len(done) == 2 * rounds and all(done),
                   samples=len(samples),
                   samples_monotonic=monotonic([s[0] for s in samples]) and monotonic([s[1] for s in samples])
                   and all(d <= l for l, d in samples))
        if raw.on:
            ev = raw.events()
            e15 = key_edges(ev, 15)
            if not count_edges(e15, False, before=t_s0):
                raw.deaf()
            else:
                obs["f15_before_stop"] = count_edges(e15, False, before=t_s0)
                obs["f15_after_stop"] = count_edges(e15, False, after=t_s1 + 0.05, before=t_p2)
                last = max((t for t, _ in e15 if t < t_p2), default=None)
                obs["stop_to_last_f15_ms"] = _ms(last - t_s0) if last else None
                obs["f15_phase2"] = count_edges(e15, False, after=t_p2)
                obs["f16_phase2"] = count_edges(key_edges(ev, 16), False, after=t_p2)
        note = _raw_note(raw, obs)
        if not raw.on:
            obs.update(f15_after_stop=None, f15_phase2=None, f16_phase2=None, stop_to_last_f15_ms=None)
    ok, p = judge_concurrent(obs)
    gap = obs.get("stop_to_last_f15_ms")
    gap_s = f"，急停到最后一个 F15 {gap} ms" if gap is not None else ""
    return (True, f"通过：B 急停 {obs['disarm_ms']} ms 生效{gap_s}，A 再发回 hid_locked；"
                  f"A、B 各 {rounds} 批全部完成，seq {seqs['A']} / {seqs['B']} 单调不重复，done_seq 不回退{note}") if ok \
        else (False, "不通过：" + "；".join(p) + note)


# ==== 4. soak ====
def detect_reboot(rows: list[dict], slack_s: float = 5.0) -> Optional[int]:
    """采样行里运行时长比墙钟落后 slack 秒以上（或倒退）的第一行下标；没有 None。"""
    base = None
    prev = None
    for i, r in enumerate(rows):
        u = r.get("uptime_s")
        if u is None:
            continue
        if base is None:
            base = r
        elif u < base["uptime_s"] + (r["t_s"] - base["t_s"]) - slack_s or (prev is not None and u < prev):
            return i
        prev = u
    return None


def judge_soak(rows: list[dict], frames: Optional[int], planned: int, run_error: Optional[str] = None,
               mem_drop_max: int = 4096, lat_floor_ms: float = 10.0) -> tuple[bool, list[str], dict]:
    """没有重启；内部内存可用（前 3 次中位 vs 后 3 次中位）下降不超过 4 KB；签名请求延迟中位不劣化超过一倍
    （另给 lat_floor_ms 余量，防止基数小时抖动误判）；Raw Input 帧数与规划一致（frames 为 None 不判）。"""
    p = []
    s: dict = {}
    if run_error:
        p.append(run_error)
    rb = detect_reboot(rows)
    s["reboot_at"] = rb
    if rb is not None:
        p.append(f"第 {rows[rb].get('i')} 次采样发现设备重启过（运行时长 {rows[rb].get('uptime_s')} 秒）")
    mem = [r["internal_free"] for r in rows if r.get("internal_free") is not None]
    if len(mem) >= 2:
        first, last = statistics.median(mem[:3]), statistics.median(mem[-3:])
        s.update(mem_first=first, mem_last=last, mem_drop=first - last,
                 mem_min=min(r["internal_min"] for r in rows if r.get("internal_min") is not None))
        if first - last > mem_drop_max:
            p.append(f"内部内存可用下降 {first - last} 字节（{first} → {last}），超过 {mem_drop_max}")
    lat = [r["latency_ms"] for r in rows if r.get("latency_ms") is not None]
    if len(lat) >= 2:
        first, last = statistics.median(lat[:3]), statistics.median(lat[-3:])
        s.update(lat_first_ms=first, lat_last_ms=last)
        if last > max(2 * first, first + lat_floor_ms):
            p.append(f"签名请求延迟中位从 {first} ms 劣化到 {last} ms")
    fails = sum(1 for r in rows if r.get("error"))
    s["sample_errors"] = fails
    if fails:
        p.append(f"{fails} 次采样请求失败")
    s.update(frames=frames, planned_frames=planned)
    if frames is not None and frames != planned:
        p.append(f"Raw Input 收到 {frames} 帧，规划 {planned} 帧")
    return not p, p, s


def _sample(c: Client, i: int, t_s: float, n_lat: int = 3) -> dict:
    row: dict = {"i": i, "t_s": round(t_s, 1)}
    try:
        lats = []
        for _ in range(n_lat):
            t = time.perf_counter()
            c.status()
            lats.append((time.perf_counter() - t) * 1000)
        info = c.info()
        heap, wifi = info.get("heap") or {}, info.get("wifi") or {}
        row.update(latency_ms=round(statistics.median(lats), 1), internal_free=heap.get("internal_free"),
                   internal_min=heap.get("internal_min"), rssi=wifi.get("rssi"),
                   uptime_s=round(info.get("uptime_ms", 0) / 1000, 1))
    except StickError as e:
        row["error"] = e.code
    return row


def drill_soak(c: Client, obs: dict, minutes: float = 30, lease: int = 30, events=AUTO, progress: Progress = None,
               period: float = 60.0, batch_s: float = 5.0, seed: Optional[int] = None) -> tuple[Optional[bool], str]:
    if minutes <= 0:
        raise StickError("bad_args", "soak 的时长要大于 0 分钟")
    _need_mounted(c)
    rng = random.Random(seed)
    dur = minutes * 60
    _say(progress, f"soak：{minutes:g} 分钟，每批约 {batch_s:g} 秒 F16–F24 节奏无缝续传，每 {period:g} 秒采样一次")
    all_recs: list[Rec] = []
    rows: list[dict] = []
    run_error = None
    with _Raw.open(events) as raw:
        c.hid_arm(int(lease))
        stopped0 = c.hid().get("stopped")
        t0 = time.monotonic()
        t0_wall = time.time()
        rows.append(_sample(c, 0, 0.0))
        next_sample = t0 + period
        queue_end = None              # 已下发部分的规划结束时刻（monotonic）
        seq = None
        renewals = batches = 0
        while True:
            now = time.monotonic()
            if now >= next_sample:
                row = _sample(c, len(rows), now - t0)
                rows.append(row)
                next_sample += period
                _say(progress, _row_text(row))
                try:
                    now_stopped = c.hid().get("stopped")
                except StickError:
                    now_stopped = stopped0
                if now_stopped != stopped0:
                    run_error = f"中途被停下：{now_stopped}"
                    break
            if now - t0 >= dur:
                break
            if queue_end is None or queue_end - now < batch_s + 1.0:
                recs = soak_batch(rng, int(batch_s * 1000))
                try:
                    r = ops.hid_play(c, recs, wait=False, extended=True, tag=f"drill-soak-{batches}")
                except StickError as e:
                    run_error = f"第 {batches + 1} 批下发失败：{e.code} {e.message}"
                    rows.append(_sample(c, len(rows), time.monotonic() - t0))
                    break
                if queue_end is None:
                    t0_wall = time.time()
                    queue_end = time.monotonic()
                queue_end = max(queue_end, time.monotonic()) + hidtl.duration_ms(recs) / 1000
                all_recs += recs
                seq = r.get("seq")
                renewals += r.get("renewals", 0)
                batches += 1
                continue
            time.sleep(min(0.2, max(0.01, min(next_sample, queue_end - batch_s - 1.0) - now)))
        if run_error is None and seq is not None:
            try:
                ops.hid_wait(c, seq, queue_end, stopped0)
            except StickError as e:
                run_error = f"等最后一批执行完失败：{e.code} {e.message}"
        time.sleep(0.4)
        rows.append(_sample(c, len(rows), time.monotonic() - t0))
        _say(progress, _row_text(rows[-1]) + "（结束）")
        planned = planned_frames(all_recs)
        fs = None
        if raw.on:
            actual = frames_from_events(raw.events(), SOAK_KEYS)
            if not actual and planned:
                raw.deaf()
            else:
                fs = frame_stats(actual, planned, t0_wall, period)
        note = _raw_note(raw, obs)
    if fs:
        for row in rows[1:]:
            k = row["i"] - 1
            if k < len(fs["per_period"]):
                b = fs["per_period"][k]
                row.update(frames=b["frames"], err_med_ms=b["med_ms"], err_p95_ms=b["p95_ms"], err_max_ms=b["max_ms"])
    ok, p, summary = judge_soak(rows, fs["frames"] if fs else None, len(planned), run_error)
    summary.update(batches=batches, records=len(all_recs), renewals=renewals,
                   interval_error=fs["total"] if fs else None, mismatch_at=fs["mismatch_at"] if fs else None)
    obs.update(minutes=minutes, period_s=period, table=rows, summary=summary)
    if not ok:
        return False, "不通过：" + "；".join(p) + note
    err = summary.get("interval_error")
    err_s = f"，间隔误差中位 {err['med_ms']} / p95 {err['p95_ms']} / 最大 {err['max_ms']} ms" if err and err["n"] else ""
    return True, (f"通过：{minutes:g} 分钟 {batches} 批 {len(planned)} 帧无缝续传（续期 {renewals} 次），没有重启，"
                  f"内部内存可用 {summary.get('mem_first')} → {summary.get('mem_last')}，"
                  f"延迟中位 {summary.get('lat_first_ms')} → {summary.get('lat_last_ms')} ms{err_s}{note}")


def _row_text(r: dict) -> str:
    if r.get("error"):
        return f"soak 第 {r['i']} 次采样（{r['t_s']:.0f} 秒）：请求失败 {r['error']}"
    kb = lambda v: "?" if v is None else f"{v / 1024:.1f} KB"  # noqa: E731
    return (f"soak 第 {r['i']} 次采样（{r['t_s']:.0f} 秒）：延迟 {r.get('latency_ms')} ms、内部可用 {kb(r.get('internal_free'))}"
            f"（最低 {kb(r.get('internal_min'))}）、RSSI {r.get('rssi')}、运行 {r.get('uptime_s')} 秒")


# ==== 5. usb（人工） ====
def judge_usb(o: dict) -> tuple[Optional[bool], list[str]]:
    """unplug 没观测到 / 没重新插上 → None；否则核对：断开时队列清空（掉电重启的不算）、F17 在电脑端松开（或设备消失）、
    重新插上后 mounted、held 空、F17 没有再被按下。"""
    if not o.get("unplugged"):
        return None, ["没观测到拔出"]
    if not o.get("replugged"):
        return None, ["没观测到重新插上"]
    p = []
    if o.get("how") == "usb":
        if o.get("queue_cleared") is False:
            p.append(f"断开后队列没清：{o.get('queue_after_unplug')}")
    elif o.get("how") == "power" and o.get("rebooted") is False:
        p.append("设备连不上了，但重新上线后不像重启过")
    if o.get("f17_released") is False:
        p.append("拔出后电脑端没收到 F17 松开，设备也没从设备列表消失")
    if not o.get("mounted_back"):
        p.append("重新插上后 mounted 没恢复")
    if o.get("held_empty_back") is False:
        p.append(f"重新插上后 held 不空：{o.get('held_back')}")
    if o.get("f17_repressed") not in (None, 0):
        p.append(f"重新插上后 F17 又被按下 {o['f17_repressed']} 次")
    return not p, p


def drill_usb(c: Client, obs: dict, lease: int = 30, events=AUTO, present=AUTO, progress: Progress = None,
              window: float = 60.0, replug_wait: float = 60.0, poll: float = 0.3) -> tuple[Optional[bool], str]:
    _need_mounted(c)
    lease = int(lease)
    rc = Client(c.url, c.key, timeout=2)
    with _Raw.open(events) as raw, _Presence(present) as pres:
        c.hid_arm(lease)
        ops.hid_play(c, hold_recs(17, window + replug_wait + 30), wait=False, extended=True, tag="drill-usb")
        st, t_down = _poll(c.hid, lambda s: _held_has(s, 17), 3.0)
        if t_down is None:
            raise StickError("drill_failed", "下发后 3 秒内设备没按住 F17", data={"hid": st})
        _say(progress, f"请在 {window:.0f} 秒内拔掉设备 USB（保持供电的话拔数据线即可；设备若掉电会重启），然后重新插上")
        t_unplug = how = None
        unreach_since = None
        st_unplug: dict = {}
        deadline = time.monotonic() + window
        while time.monotonic() < deadline:
            try:
                s = rc.hid()
            except StickError:
                s = None
            if s is None:
                unreach_since = unreach_since or time.time()
                if time.time() - unreach_since > 3:
                    how, t_unplug = "power", unreach_since
                    break
            else:
                unreach_since = None
                if not s.get("mounted"):
                    how, t_unplug, st_unplug = "usb", time.time(), s
                    break
                if float(s.get("armed_left_s") or 0) < lease / 2:   # 等人的时候续着，免得租约先到期混淆
                    try:
                        rc.hid_arm(lease)
                    except StickError:
                        pass
            time.sleep(poll)
        obs.update(unplugged=t_unplug is not None, how=how)
        if t_unplug is None:
            return None, f"没做成：{window:.0f} 秒内没观测到拔出（mounted 一直是 true）{_raw_note(raw, obs)}"
        _say(progress, "已检测到拔出" + ("（设备连不上，可能掉电重启了）" if how == "power" else "") + "，请重新插上 USB")
        if how == "usb":
            qs = [st_unplug.get("queue")]
            t_end = time.monotonic() + 1.0
            while time.monotonic() < t_end:
                time.sleep(0.25)
                try:
                    st_unplug = rc.hid()
                    qs.append(st_unplug.get("queue"))
                except StickError:
                    break
            obs.update(queue_after_unplug=qs, queue_cleared=int(qs[-1] or 0) == 0 and not st_unplug.get("batch"),
                       stopped_after_unplug=st_unplug.get("stopped"), armed_after_unplug=st_unplug.get("armed"),
                       held_after_unplug=st_unplug.get("held"))
        st_back, t_back = _poll(rc.hid, lambda s: bool(s.get("mounted")), replug_wait, poll)
        obs["replugged"] = t_back is not None
        if t_back is None:
            return None, f"没做成：拔出已观测到，但 {replug_wait:.0f} 秒内没观测到重新插上（mounted 没恢复）{_raw_note(raw, obs)}"
        if how == "power":   # 重新上线后运行时长比拔出以来的时间短 = 掉电重启过
            inf = _probe_info(c.host, c.port, 3.0)
            obs["rebooted"] = None if inf is None else inf.get("uptime_ms", 0) < (time.time() - t_unplug) * 1000 + 5000
        time.sleep(0.5)
        st_back = c.hid()
        gone, back = pres.gone_back(t_unplug - 5)
        obs.update(mounted_back=bool(st_back.get("mounted")), held_back=st_back.get("held"),
                   held_empty_back=held_empty(st_back), armed_back=st_back.get("armed"),
                   usb_gone=(gone is not None) if pres.known else None,
                   usb_gone_ms=_ms(gone - t_unplug) if gone else None, usb_back_ms=_ms(back - t_unplug) if back else None,
                   unplug_to_mounted_ms=_ms(t_back - t_unplug))
        if raw.on:
            edges = key_edges(raw.events(), 17)
            t_d = first_edge(edges, up=False)
            if t_d is None:
                raw.deaf()
            else:
                t_up = first_edge(edges, up=True, after=t_d)
                obs["f17_up_after_unplug_ms"] = _ms(t_up - t_unplug) if t_up else None
                obs["f17_released"] = True if (t_up is not None or gone is not None) else (False if pres.known else None)
                obs["f17_repressed"] = count_edges(edges, False, after=t_back)
        if not raw.on:
            obs.update(f17_released=True if gone is not None else None, f17_repressed=None)
        note = _raw_note(raw, obs)
    ok, p = judge_usb(obs)
    if ok is None:
        return None, f"没做成：{'；'.join(p)}{note}"
    if not ok:
        return False, "不通过：" + "；".join(p) + note
    if how == "power":
        return True, f"通过：拔出时设备掉电重启（断开清队列这一条没测到，要测就保持供电只拔数据线），重新插上后 mounted、held 空{note}"
    rel = "F17 在电脑端松开、" if obs.get("f17_released") else ""
    return True, (f"通过：拔出后 mounted 变 false、队列清空（stopped {obs.get('stopped_after_unplug')}），"
                  f"{rel}重新插上后 mounted 恢复、held 空{note}")


# ==== 6. wifi（人工） ====
def judge_wifi(o: dict, slack: float = 0.5) -> tuple[Optional[bool], list[str]]:
    """没观测到断网 / 没恢复 → None；否则：断网期间请求失败、F18 在租约到期附近松开
    （[最后一次续期发出 + 租约 − slack, 第一次失败的续期发出 + 其超时 + 租约 + slack]）、恢复后原 Client 请求成功、why lease、held 空。"""
    if not o.get("down"):
        return None, ["没观测到断网"]
    if not o.get("restored"):
        return None, ["没观测到恢复"]
    p = []
    if not o.get("failed_requests"):
        p.append("断网期间没有请求失败")
    t = o.get("release_t")
    lo, hi = o.get("window")
    if t is None:
        p.append("没观测到 F18 松开")
    elif not lo - slack <= t <= hi + slack:
        p.append(f"F18 松开时刻偏离租约到期：比最后一次续期 + 租约 {o.get('release_vs_lease_ms')} ms")
    if not o.get("first_request_ok"):
        p.append(f"恢复后原 Client 第一次请求失败（{o.get('first_request_error')}）")
    st = o.get("after") or {}
    if _why(st) != "lease":
        p.append(f"stopped.why 是 {_why(st)!r}，应为 lease")
    if not held_empty(st):
        p.append(f"held 不空：{st.get('held')}")
    if int(st.get("queue") or 0):
        p.append(f"queue 还有 {st.get('queue')}")
    if st.get("armed"):
        p.append("恢复后还是解锁状态")
    if o.get("rebooted"):
        p.append("断网期间设备重启过")
    return not p, p


def drill_wifi(c: Client, obs: dict, lease: int = 8, events=AUTO, progress: Progress = None,
               window: float = 60.0, restore_wait: float = 120.0, renew_every: float = 1.0,
               req_timeout: float = 2.0, inject: Optional[int] = 20) -> tuple[Optional[bool], str]:
    """inject：用设备的故障注入接口（POST /v1/debug/net_drop）断网这么多秒，全自动；None 或旧固件没有这个接口时
    退回人工（提示人在 window 秒内让设备断网）。"""
    _need_mounted(c)
    lease = int(lease)
    rc = Client(c.url, c.key, timeout=req_timeout)
    clock = _clock(c)
    obs["lease_s"] = lease
    with _Raw.open(events) as raw:
        c.hid_arm(lease)
        ops.hid_play(c, hold_recs(18, window + lease + 30), wait=False, renew=False, extended=True, tag="drill-wifi")
        st, t_down = _poll(c.hid, lambda s: _held_has(s, 18), 3.0)
        if t_down is None:
            raise StickError("drill_failed", "下发后 3 秒内设备没按住 F18", data={"hid": st})
        obs["injected"] = None
        if inject:
            try:
                rc.hid_arm(lease)
                rc.net_drop(int(inject))
                obs["injected"] = int(inject)
                _say(progress, f"已让设备断网 {inject} 秒（故障注入）；主机续不上租约，设备应在 {lease} 秒内自己松开 F18")
            except StickError as e:
                if e.status != 404 and e.code != "not_found":
                    raise
                _say(progress, "设备固件没有故障注入接口，改为人工断网")
        if obs["injected"] is None:
            _say(progress, f"请在 {window:.0f} 秒内让设备断网（比如关掉路由器 Wi-Fi 或拔路由器电源）约 20 秒后恢复；"
                           f"网通着时主机每 {renew_every:g} 秒把租约续成 {lease} 秒，断网后续不上，设备应在 {lease} 秒内自己松开 F18")
        last_ok = None              # (发出, 回复) 时刻
        fail_send = None
        deadline = time.monotonic() + window
        while time.monotonic() < deadline:
            t_s = time.time()
            try:
                rc.hid_arm(lease)
                last_ok = (t_s, time.time())
            except StickError:
                fail_send = t_s
                break
            time.sleep(renew_every)
        obs["down"] = fail_send is not None
        if fail_send is None:
            return None, f"没做成：{window:.0f} 秒内没观测到断网（续期请求一直成功）{_raw_note(raw, obs)}"
        _say(progress, "已检测到断网，主机停止续期；网络恢复后会自动继续")
        fails = 1
        t_back = None
        deadline = time.monotonic() + restore_wait
        while time.monotonic() < deadline:
            if _probe_info(c.host, c.port, req_timeout) is not None:
                t_back = time.time()
                break
            fails += 1
            time.sleep(1.0)
        obs.update(restored=t_back is not None, failed_requests=fails,
                   outage_ms=_ms((t_back or time.time()) - fail_send))
        if t_back is None:
            return None, f"没做成：断网已观测到，但 {restore_wait:.0f} 秒内网络没恢复{_raw_note(raw, obs)}"
        _say(progress, "网络已恢复，核对设备状态")
        st, n, err = _counted(c, c.hid)
        obs.update(first_request_ok=st is not None, first_request_error=err, first_request_sends=n)
        if st is None:
            st = c.hid()
        obs["after"] = {k: st.get(k) for k in ("stopped", "held", "queue", "armed", "batch")}
        inf = _probe_info(c.host, c.port, 3.0)
        obs["rebooted"] = None if inf is None or clock is None else \
            abs(clock + inf.get("uptime_ms", 0) / 1000 - time.time()) > 3
        expect = (last_ok[0] + last_ok[1]) / 2 + lease if last_ok else fail_send + lease
        obs["window"] = ((last_ok[0] if last_ok else fail_send - req_timeout) + lease, fail_send + req_timeout + lease)
        t_dev = _dev_time(clock, st.get("stopped")) if _why(st) == "lease" and not obs["rebooted"] else None
        t_raw = None
        if raw.on:
            edges = key_edges(raw.events(), 18)
            t_d = first_edge(edges, up=False)
            if t_d is None:
                raw.deaf()
            else:
                t_raw = first_edge(edges, up=True, after=t_d)
        note = _raw_note(raw, obs)
        rel = t_raw if raw.on else t_dev
        obs.update(release_t=rel, release_source="rawinput" if raw.on else "device",
                   release_vs_lease_ms=_ms(rel - expect) if rel else None,
                   release_device_vs_lease_ms=_ms(t_dev - expect) if t_dev else None,
                   release_after_fail_ms=_ms(rel - fail_send) if rel else None)
    ok, p = judge_wifi(obs)
    obs["window"] = [round(x - fail_send, 3) for x in obs["window"]]   # 相对第一次失败，给人看
    obs["release_t"] = None if rel is None else round(rel - fail_send, 3)
    if ok is None:
        return None, f"没做成：{'；'.join(p)}{note}"
    if not ok:
        return False, "不通过：" + "；".join(p) + note
    return True, (f"通过：断网 {obs['outage_ms'] / 1000:.0f} 秒期间请求失败 {fails} 次；F18 在最后一次续期 + 租约"
                  f"{obs['release_vs_lease_ms']:+d} ms 松开（{'Raw Input' if raw.on else '设备端'}）；恢复后原 Client 自动重连"
                  f"（线上 {n} 次），why lease、held 空{note}")


# ==== 7. crash / crash-wdt（全自动） ====
CRASH_MARK = "故障注入："


def judge_crash(o: dict) -> tuple[bool, list[str]]:
    """崩溃后：重新上线、开机原因 = 注入的种类、转储在且属于这个构建、仍跑原内核且 otadata valid（启动保护没误切）、
    held 空、未解锁；电脑端 F19 松开（Raw Input 在时）；黑匣子（有卡时）上一次的结束方式 = 种类、末尾有注入那行。"""
    p = []
    k = o.get("kind")
    if not o.get("came_back"):
        return False, ["设备没有重新上线"]
    if o.get("reset_reason") != k:
        p.append(f"开机原因是 {o.get('reset_reason')!r}，应为 {k}")
    if not o.get("crash_present"):
        p.append("没有崩溃转储")
    elif o.get("crash_build") not in (None, o.get("build_before")):
        p.append(f"转储的构建号 {o.get('crash_build')} 不是崩溃前的 {o.get('build_before')}")
    if o.get("mode") not in (None, "kernel"):
        p.append(f"重启后跑的是 {o.get('mode')}")
    if o.get("running_after") != o.get("running_before"):
        p.append(f"运行分区变了：{o.get('running_before')} → {o.get('running_after')}")
    if o.get("ota_state") != "valid":
        p.append(f"otadata 状态是 {o.get('ota_state')!r}，应为 valid")
    if o.get("held_empty") is False:
        p.append(f"held 不空：{o.get('held')}")
    if o.get("armed"):
        p.append("重启后还是解锁状态")
    if o.get("f19_released") is False:
        p.append("电脑端没看到 F19 松开（键卡住）")
    bb = o.get("blackbox")
    if isinstance(bb, dict):
        if bb.get("ended") != k:
            p.append(f"黑匣子上一次开机的结束方式是 {bb.get('ended')!r}，应为 {k}")
        if not bb.get("mark_found"):
            p.append("黑匣子上一次的日志末尾没有注入那行")
    return not p, p


def drill_crash(c: Client, obs: dict, kind: str = "panic", lease: int = 30, events=AUTO, progress: Progress = None,
                up_timeout: float = 60.0, mount_timeout: float = 15.0, settle_s: float = 31.0,
                keep_dump: bool = True) -> tuple[Optional[bool], str]:
    """按住 F19 时经故障注入接口让设备崩溃（panic / int_wdt），核对崩溃之后的现场。之前已有转储先存下再清掉
    （存到 out/crash/），这次的转储也存下再清掉（keep_dump=False 不存）。结束前等到开机满 settle_s 秒
    （启动保护在稳定 30 秒后清零连续崩溃计数，免得接着再跑一次被当成连续崩溃切进恢复固件）。"""
    _need_mounted(c)
    obs["kind"] = kind
    if c.crash() is not None:
        obs["old_dump"] = ops.crash(c).get("path")
        c.crash_delete()
        _say(progress, f"设备上已有一份旧转储，已存到 {obs['old_dump']} 并清掉")
    t_i = time.time()
    info0 = c.info()
    ota0 = info0.get("ota") or {}
    bb0 = info0.get("blackbox") if isinstance(info0.get("blackbox"), dict) else None
    obs.update(build_before=(info0.get("fw") or {}).get("build"), running_before=ota0.get("running"))
    bb_file = (bb0 or {}).get("file") if (bb0 or {}).get("state") == "writing" else None
    with _Raw.open(events) as raw:
        c.hid_arm(int(lease))
        ops.hid_play(c, hold_recs(19, 60), wait=False, renew=False, extended=True, tag="drill-crash")
        st, t_down = _poll(c.hid, lambda s: _held_has(s, 19), 3.0)
        if t_down is None:
            raise StickError("drill_failed", "下发后 3 秒内设备没按住 F19", data={"hid": st})
        u_at = info0.get("uptime_ms", 0) + (time.time() - t_i) * 1000
        _say(progress, f"已按住 F19，让设备崩溃（{kind}，约 0.5 秒后）…")
        t_inj = time.time()
        Client(c.url, c.key, timeout=5).crash_inject(kind)
        went_down = False
        info1 = None
        deadline = time.monotonic() + up_timeout
        while time.monotonic() < deadline:
            inf = _probe_info(c.host, c.port, 2.0)
            if inf is None:
                went_down = True
            elif went_down or inf.get("uptime_ms", 0) < u_at:
                info1 = inf
                break
            time.sleep(0.2)
        obs["came_back"] = info1 is not None
        if info1 is None:
            return False, f"不通过：{up_timeout:.0f} 秒内设备没有重新上线"
        obs["back_ms"] = _ms(time.time() - t_inj)
        _say(progress, f"设备 {obs['back_ms'] / 1000:.1f} 秒后重新上线，核对现场")
        st, _ = _poll(c.hid, lambda s: bool(s.get("mounted")), mount_timeout, 0.3)
        info2 = c.info()
        ota2 = info2.get("ota") or {}
        cr = info2.get("crash") or {}
        obs.update(reset_reason=info2.get("reset_reason"), mode=info2.get("mode"), running_after=ota2.get("running"),
                   ota_state=ota2.get("state"), crash_present=bool(cr.get("present")), crash_build=cr.get("build"),
                   crash_task=cr.get("task"), held=(st or {}).get("held"), held_empty=held_empty(st),
                   armed=(st or {}).get("armed"))
        if raw.on:
            edges = key_edges(raw.events(), 19)
            d = first_edge(edges, up=False)
            if d is None:
                raw.deaf()
            else:
                up = first_edge(edges, up=True, after=d)
                obs["f19_released"] = up is not None
                obs["f19_release_ms"] = _ms(up - t_inj) if up else None
        note = _raw_note(raw, obs)
    # 黑匣子：崩溃前那个文件的结束方式与末尾
    if bb_file:
        name = bb_file.rsplit("/", 1)[-1]
        try:
            lst = ops.log_boots(c, limit=None, started=False)
            b = next((x for x in lst["boots"] if x["name"] == name), None)
            if b is None:
                obs["blackbox"] = {"file": name, "ended": None, "mark_found": False, "note": "卡上找不到崩溃前的日志文件"}
            else:
                lg = ops.log_boot(c, b["n"], tail=20, started=False)
                tail = lg.get("lines") or []
                obs["blackbox"] = {"file": name, "ended": b.get("ended"),
                                   "mark_found": any(CRASH_MARK in str(ln) for ln in tail),
                                   "last_line": str(tail[-1]) if tail else None}
        except StickError as e:
            obs["blackbox"] = {"file": name, "ended": None, "mark_found": False, "error": e.code}
    else:
        obs["blackbox"] = None
    if obs.get("crash_present"):
        if keep_dump:
            obs["dump"] = ops.crash(c).get("path")
        c.crash_delete()
    up_s = (c.info().get("uptime_ms") or 0) / 1000
    if up_s < settle_s:
        _say(progress, f"等开机满 {settle_s:.0f} 秒（启动保护清零连续崩溃计数）…")
        time.sleep(settle_s - up_s)
    ok, p = judge_crash(obs)
    bbn = "" if obs["blackbox"] else "；没有卡（或黑匣子没在写），黑匣子这一项没测"
    if not ok:
        return False, "不通过：" + "；".join(p) + bbn + note
    rel = f"，电脑端 F19 在注入后 {obs['f19_release_ms']} ms 松开" if obs.get("f19_released") else ""
    bbt = f"，黑匣子上一次结束方式 {kind}、末尾有注入那行" if obs["blackbox"] else ""
    return True, (f"通过：{obs['back_ms'] / 1000:.1f} 秒后重新上线，开机原因 {kind}、转储属于 {obs['build_before']}"
                  f"（任务 {obs.get('crash_task')}），仍跑 {obs['running_after']}、otadata valid、held 空、未解锁"
                  f"{rel}{bbt}{bbn}{note}")


def drill_crash_wdt(c: Client, obs: dict, **kw) -> tuple[Optional[bool], str]:
    return drill_crash(c, obs, kind="int_wdt", **kw)


# ==== 入口 ====
def _finish(c: Client) -> dict:
    """演练结束：急停上锁（disarm），核对 held 为空。连不上时重试几次；不抛。"""
    fc = Client(c.url, c.key, timeout=3)
    out: dict = {"disarmed": False}
    for i in range(4):
        try:
            fc.hid_disarm()
            out["disarmed"] = True
            break
        except StickError as e:
            out["error"] = e.code
            if e.code != "unreachable":
                break
            time.sleep(1.0)
    try:
        st = fc.hid()
        out.update(armed=st.get("armed"), held=st.get("held"), queue=st.get("queue"), held_empty=held_empty(st))
        out.pop("error", None)
    except StickError as e:
        out.update(error=e.code, held_empty=None)
    return out


DRILLS = {"kill-host": drill_kill_host, "reboot": drill_reboot, "concurrent": drill_concurrent,
          "soak": drill_soak, "usb": drill_usb, "wifi": drill_wifi, "crash": drill_crash, "crash-wdt": drill_crash_wdt}


def run(c: Client, name: str, minutes: Optional[float] = None, lease: Optional[int] = None,
        progress: Progress = None, **kw) -> dict:
    """跑一个演练 → {"ok": True/False/None, "name", "detail": 中文结论, "observed": {...}, "elapsed_ms"}。
    ok None = 人工演练超时没观测到要的动作。lease 覆盖默认租约（kill-host 4、wifi 8、其余 30 秒）；minutes 只给 soak（默认 30）。
    kw 原样传给 drill_*（测试与调参用）。不管成败，结束时都 disarm 并核对 held。"""
    if name not in DRILLS:
        raise StickError("bad_args", f"没有这个演练：{name!r}（可选 {' / '.join(NAMES)}）")
    if lease is not None:
        kw["lease"] = int(lease)
    if minutes is not None and name == "soak":
        kw["minutes"] = float(minutes)
    obs: dict = {}
    t0 = time.monotonic()
    try:
        ok, detail = DRILLS[name](c, obs, progress=progress, **kw)
    except StickError as e:
        ok, detail = False, f"演练出错：{e.code}" + (f" {e.message}" if e.message else "")
    finally:
        fin = _finish(c)
    obs["final"] = fin
    if fin.get("held_empty") is False:
        ok = False
        detail += f"；结束时 disarm 后 held 不空：{fin.get('held')}"
    elif fin.get("held_empty") is None:
        detail += f"；结束时连不上设备（{fin.get('error')}），没能急停与核对 held（租约到期后设备会自己松开）"
        if ok:
            ok = None
    return {"ok": ok, "name": name, "detail": detail, "observed": obs, "elapsed_ms": int((time.monotonic() - t0) * 1000)}
