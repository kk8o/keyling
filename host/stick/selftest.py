"""硬件层一键体检（stick selftest / MCP stick_selftest）：改完固件后一条命令核对连通、延迟、内存、HID 回环、
时间线节奏、绝对指针、租约到期、网络急停。各项阈值是本模块常量（基线见 docs/m2-m4.md），报告里给出实测值与阈值。

run(c) 返回 {"ok","build","elapsed_ms","checks":[{"name","ok","value","limit","detail","ms","data"}...]}：
ok 为 True 通过、False 失败、None 跳过（不算失败）。任一项失败不中断后面的，连不上设备才停。结束时一定 hid_disarm。
依赖 Raw Input 的项（hid_loop、timing、pointer、lease、estop）在非 Windows 或设备不在本机时跳过。
只按 F13–F24、只移动绝对指针（不点击），光标最后放回原处。主机侧（Raw Input、光标）经 HostIO，测试换成替身。
"""
from __future__ import annotations

import contextlib
import math
import random
import statistics
import sys
import time
from typing import Callable, Optional

from . import hidtl, ops, rawinput
from .client import Client, StickError
from .hidtl import OP_KEY_DOWN, OP_KEY_UP, OP_NOP, Rec

Progress = Optional[Callable[[str], None]]

# ---- 阈值（实测基线：签名请求中位约 20 ms；内部内存可用约 60 KB、最低约 35 KB；帧间隔误差中位 < 1 ms；
#      租约到期约准时松开；网络急停约 20 ms；绝对指针同一坐标重复落在同一像素） ----
LAT_N = 30                    # 连续几次签名 GET /v1/status
LAT_MEDIAN_MS = 60
LAT_P95_MS = 150
MEM_FREE_MIN = 40 * 1024      # 内部内存可用下限
MEM_LOW_MIN = 25 * 1024       # 开机以来最低下限
MEM_LEAK_MAX = 4 * 1024       # 体检结束时可用比开始时少不超过这个
MEM_SETTLE_S = 0.5            # 结束时先等这么久再查（HID 刚停下）
TIMING_TAPS = 40              # F13–F24 轮流点按
TIMING_SEED = 20261130
TIMING_GAP_MS = (60, 250)     # 松开到下一次按下
TIMING_HOLD_MS = (50, 120)    # 按住时长
TIMING_ERR_MEDIAN_MS = 2.0    # 相邻帧间隔误差 |实测 − 规划|
TIMING_ERR_P95_MS = 5.0
TIMING_DRIFT_MS = 10.0        # 首帧到末帧总时长漂移
SETTLE_S = 0.3                # 执行完再等这么久收 Raw Input
POINTER_POINTS = ((0.2, 0.2), (0.8, 0.2), (0.8, 0.8), (0.2, 0.8))   # 主屏上的比例位置
POINTER_TOL_PX = 1
POINTER_SETTLE_S = 0.1
LEASE_S = 2                   # 解锁秒数
LEASE_RELEASE_S = (1.8, 3.5)  # 解锁后多久内 F13 要松开
ESTOP_TAPS = 50               # F14 点按（按 50 ms、停 50 ms），共 5 秒
ESTOP_AFTER_S = 1.0           # 开始后多久 disarm
ESTOP_REQ_MS = 200            # disarm 请求耗时上限
ESTOP_WATCH_S = 1.0           # disarm 之后再看这么久
ESTOP_SLACK_S = 0.03          # disarm 回复之后这么久内到的事件算之前的（USB 报告比 HTTP 回复先到）
ARM_S = 60

NAMES = ("info", "latency", "memory", "hid_loop", "timing", "pointer", "lease", "estop")
QUICK = ("info", "latency", "memory", "hid_loop")
RAW_CHECKS = ("hid_loop", "timing", "pointer", "lease", "estop")
LABELS = {"info": "设备信息", "latency": "签名请求延迟", "memory": "内部内存", "hid_loop": "HID 回环",
          "timing": "时间线节奏", "pointer": "绝对指针", "lease": "租约到期", "estop": "网络急停"}


class Skip(Exception):
    """这一项跳过（ok 为 None），参数是原因。"""


class _Fail(Exception):
    """这一项失败，参数是原因（不是设备错误）。"""


# ==== 主机侧：Raw Input 与光标 ====
if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    _u32 = ctypes.WinDLL("user32", use_last_error=True)

    class _RIDL(ctypes.Structure):
        _fields_ = [("hDevice", wintypes.HANDLE), ("dwType", wintypes.DWORD)]

    _GetRawInputDeviceList = _u32.GetRawInputDeviceList
    _GetRawInputDeviceList.argtypes = [ctypes.POINTER(_RIDL), ctypes.POINTER(wintypes.UINT), wintypes.UINT]
    _GetRawInputDeviceList.restype = wintypes.UINT
    _GetRawInputDeviceInfoW = _u32.GetRawInputDeviceInfoW
    _GetRawInputDeviceInfoW.argtypes = [wintypes.HANDLE, wintypes.UINT, wintypes.LPVOID, ctypes.POINTER(wintypes.UINT)]
    _GetRawInputDeviceInfoW.restype = wintypes.UINT
    _GetCursorPos = _u32.GetCursorPos
    _GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
    _GetCursorPos.restype = wintypes.BOOL
    _SetCursorPos = _u32.SetCursorPos
    _SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
    _SetCursorPos.restype = wintypes.BOOL
    _GetSystemMetrics = _u32.GetSystemMetrics
    _GetSystemMetrics.argtypes = [ctypes.c_int]
    _GetSystemMetrics.restype = ctypes.c_int
    _SetThreadDpiAwarenessContext = getattr(_u32, "SetThreadDpiAwarenessContext", None)
    if _SetThreadDpiAwarenessContext is not None:
        _SetThreadDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        _SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
    _RIDI_DEVICENAME = 0x20000007
    _DPI_PER_MONITOR_V2 = -4
    _ERR = 0xFFFFFFFF

    def raw_device_names() -> list[str]:
        """Raw Input 设备列表里各设备的名字（含 VID/PID）。"""
        sz = ctypes.sizeof(_RIDL)
        n = wintypes.UINT(0)
        if _GetRawInputDeviceList(None, ctypes.byref(n), sz) == _ERR:
            raise ctypes.WinError(ctypes.get_last_error())
        n.value += 8   # 两次调用之间可能有设备插上
        arr = (_RIDL * n.value)()
        got = _GetRawInputDeviceList(arr, ctypes.byref(n), sz)
        if got == _ERR:
            raise ctypes.WinError(ctypes.get_last_error())
        names = []
        for d in arr[:got]:
            m = wintypes.UINT(0)
            _GetRawInputDeviceInfoW(d.hDevice, _RIDI_DEVICENAME, None, ctypes.byref(m))
            buf = ctypes.create_unicode_buffer(m.value + 1)
            if _GetRawInputDeviceInfoW(d.hDevice, _RIDI_DEVICENAME, buf, ctypes.byref(m)) not in (0, _ERR):
                names.append(buf.value)
        return names


class HostIO:
    """真主机（Windows）：Raw Input 监听、光标、主屏尺寸。测试换成同样接口的替身。"""

    def rawinput_missing(self) -> Optional[str]:
        """能用 Raw Input 收本设备输入返回 None，否则返回原因。"""
        if sys.platform != "win32":
            return "不是 Windows，没有 Raw Input"
        try:
            names = raw_device_names()
        except OSError as e:
            return f"列不出 Raw Input 设备：{e}"
        if not any(rawinput.DEVICE_TAG in n.upper() for n in names):
            return f"设备不在本机（Raw Input 设备里没有 {rawinput.DEVICE_TAG}）"
        return None

    def pointer_missing(self) -> Optional[str]:
        return None if sys.platform == "win32" else "不是 Windows，读不了光标"

    def listener(self):
        return rawinput.Listener()

    @contextlib.contextmanager
    def dpi_aware(self):
        """本线程按物理像素读写光标与屏幕尺寸（系统缩放不是 100% 时也准）。"""
        prev = None
        if sys.platform == "win32" and _SetThreadDpiAwarenessContext is not None:
            prev = _SetThreadDpiAwarenessContext(_DPI_PER_MONITOR_V2)
        try:
            yield
        finally:
            if prev:
                _SetThreadDpiAwarenessContext(prev)

    def screen(self) -> tuple[int, int]:
        return _GetSystemMetrics(0), _GetSystemMetrics(1)   # SM_CXSCREEN / SM_CYSCREEN：主显示器

    def cursor(self) -> tuple[int, int]:
        p = wintypes.POINT()
        if not _GetCursorPos(ctypes.byref(p)):
            raise StickError("cursor_failed", f"GetCursorPos 失败：{ctypes.get_last_error()}")
        return p.x, p.y

    def set_cursor(self, x: int, y: int) -> None:
        _SetCursorPos(int(x), int(y))


def default_io() -> HostIO:
    return HostIO()


# ==== 小工具 ====
def _median(xs: list[float]) -> float:
    return float(statistics.median(xs)) if xs else float("nan")


def _p95(xs: list[float]) -> float:
    if not xs:
        return float("nan")
    s = sorted(xs)
    return float(s[max(0, math.ceil(0.95 * len(s)) - 1)])


def _kb(n) -> str:
    return f"{n / 1024:.0f} KB" if isinstance(n, (int, float)) else "-"


def key_name(e: dict) -> Optional[str]:
    """Raw Input 键盘事件 → F13–F24 名字（先按虚拟键码，再按扫描码）；别的键返回 None。"""
    if e.get("kind") != "key":
        return None
    for k in rawinput.TEST_KEYS:
        if e.get("vkey") == rawinput.VK[k]:
            return k
    for k in rawinput.TEST_KEYS:
        if e.get("make") == rawinput.SCAN[k]:
            return k
    return None


def _key_events(events: list[dict], k: str) -> list[dict]:
    return [e for e in events if key_name(e) == k]


def _disarm(c: Client) -> bool:
    try:
        c.hid_disarm()
        return True
    except StickError:
        return False


def _uptime(ms) -> str:
    s = int(ms or 0) // 1000
    return f"{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}"


def _held_empty(st: dict) -> bool:
    h = st.get("held")
    if not isinstance(h, dict):
        return True   # 旧固件没有 held
    return not h.get("keys") and not h.get("buttons") and not h.get("consumer")


# ==== 时间线节奏 ====
def timing_plan(n: Optional[int] = None, seed: Optional[int] = None) -> list[Rec]:
    """固定种子的 F13–F24 轮流点按：n 次，按住 TIMING_HOLD_MS、松开到下次按下 TIMING_GAP_MS（均匀随机）。"""
    n = TIMING_TAPS if n is None else n
    rnd = random.Random(TIMING_SEED if seed is None else seed)
    recs = []
    for i in range(n):
        code = hidtl.KEYS[rawinput.TEST_KEYS[i % len(rawinput.TEST_KEYS)]]
        recs.append(Rec(0 if i == 0 else rnd.randint(*TIMING_GAP_MS), OP_KEY_DOWN, code))
        recs.append(Rec(rnd.randint(*TIMING_HOLD_MS), OP_KEY_UP, code))
    return recs


def analyze_timing(recs: list[Rec], events: list[dict]) -> dict:
    """规划（按键时间线）对 Raw Input 事件：帧数与顺序一致，相邻帧间隔误差中位 / p95，总时长漂移（毫秒）。"""
    names = {v: k for k, v in hidtl.KEYS.items()}
    sched = hidtl.schedule_ms(recs)
    want = [(names.get(r.a), r.op == OP_KEY_UP) for r in recs]
    got = [(key_name(e), bool(e["up"]), e["t"]) for e in events if key_name(e)]
    stray = sum(1 for e in events if e.get("kind") == "key" and not key_name(e))
    out = {"frames": len(got), "want_frames": len(want), "stray_keys": stray}
    bad = next((i for i, (g, w) in enumerate(zip(got, want)) if g[:2] != w), None)
    if len(got) != len(want) or bad is not None:
        i = bad if bad is not None else min(len(got), len(want))
        g = f"{got[i][0]} {'松开' if got[i][1] else '按下'}" if i < len(got) else "没有"
        w = f"{want[i][0]} {'松开' if want[i][1] else '按下'}" if i < len(want) else "没有"
        out.update(ok=False, reason=f"帧对不上：收到 {len(got)} / 规划 {len(want)}，第 {i + 1} 帧收到 {g}、应为 {w}")
        return out
    obs = [(t - got[0][2]) * 1000 for _, _, t in got]
    errs = [abs((obs[i + 1] - obs[i]) - (sched[i + 1] - sched[i])) for i in range(len(obs) - 1)]
    med, p95 = _median(errs), _p95(errs)
    drift = (obs[-1] - obs[0]) - (sched[-1] - sched[0])
    out.update(err_median_ms=round(med, 2), err_p95_ms=round(p95, 2), err_max_ms=round(max(errs), 2) if errs else 0,
               drift_ms=round(drift, 1), planned_ms=sched[-1] - sched[0], measured_ms=round(obs[-1] - obs[0], 1))
    reasons = []
    if med > TIMING_ERR_MEDIAN_MS:
        reasons.append(f"间隔误差中位 {med:.2f} ms > {TIMING_ERR_MEDIAN_MS:g}")
    if p95 > TIMING_ERR_P95_MS:
        reasons.append(f"间隔误差 p95 {p95:.2f} ms > {TIMING_ERR_P95_MS:g}")
    if abs(drift) > TIMING_DRIFT_MS:
        reasons.append(f"总时长漂移 {drift:+.1f} ms 超过 ±{TIMING_DRIFT_MS:g}")
    if stray:
        reasons.append(f"多出 {stray} 个别的键")
    out.update(ok=not reasons, reason="；".join(reasons))
    return out


# ==== 各项 ====
class _Ctx:
    def __init__(self, c: Client, io, pointer: bool):
        self.c = c
        self.io = io
        self.pointer = pointer
        self.info: Optional[dict] = None
        self.mem0: Optional[dict] = None
        self._raw: Optional[str] = None
        self._raw_done = False

    def need_hid(self, raw: bool = True) -> dict:
        """要 HID 已枚举（否则失败）；raw 时还要 Raw Input 能收本设备（否则跳过）。返回 GET /v1/hid。"""
        if raw:
            if not self._raw_done:
                self._raw, self._raw_done = self.io.rawinput_missing(), True
            if self._raw:
                raise Skip(self._raw)
        st = self.c.hid()
        if st.get("usb") != "hid" or not st.get("mounted"):
            raise _Fail(f"设备没有作为 HID 枚举（usb {st.get('usb')}，mounted {st.get('mounted')}）："
                        "确认 USB 已插、USB 模式是 hid")
        return st


def _info(x: _Ctx) -> dict:
    info = x.c.info()
    x.info = info
    fw, wifi, cr = info.get("fw") or {}, info.get("wifi") or {}, info.get("crash") or {}
    problems = []
    if info.get("mode") != "kernel":
        problems.append(f"模式 {info.get('mode')}（要 kernel）")
    if cr.get("present"):
        problems.append(f"有崩溃转储（构建 {cr.get('build') or '?'}，{cr.get('task')} pc {cr.get('pc')}）："
                        "stick crash --decode 看完再 --delete")
    return {"ok": not problems,
            "value": f"构建 {fw.get('build')} · 运行 {_uptime(info.get('uptime_ms'))} · RSSI {wifi.get('rssi')} dBm",
            "limit": "能连、模式 kernel、无崩溃转储", "detail": "；".join(problems),
            "data": {"id": info.get("id"), "mode": info.get("mode"), "build": fw.get("build"),
                     "version": fw.get("version"), "uptime_ms": info.get("uptime_ms"), "rssi": wifi.get("rssi"),
                     "crash": bool(cr.get("present"))}}


def _latency(x: _Ctx) -> dict:
    times, fails = [], []
    for _ in range(LAT_N):
        t = time.perf_counter()
        try:
            x.c.status()
            times.append((time.perf_counter() - t) * 1000)
        except StickError as e:
            fails.append(e.code)
    if not times and fails and all(f == "unreachable" for f in fails):
        raise StickError("unreachable", f"连续 {LAT_N} 次签名请求都连不上")
    med, p95 = _median(times), _p95(times)
    reasons = []
    if fails:
        reasons.append(f"失败 {len(fails)} 次（{', '.join(sorted(set(fails)))}）")
    if times and med > LAT_MEDIAN_MS:
        reasons.append(f"中位 {med:.0f} ms > {LAT_MEDIAN_MS}")
    if times and p95 > LAT_P95_MS:
        reasons.append(f"p95 {p95:.0f} ms > {LAT_P95_MS}")
    return {"ok": not reasons,
            "value": (f"中位 {med:.0f} ms / p95 {p95:.0f} ms" if times else "全部失败") + f" / 失败 {len(fails)}",
            "limit": f"{LAT_N} 次，中位 ≤ {LAT_MEDIAN_MS} ms、p95 ≤ {LAT_P95_MS} ms、无失败",
            "detail": "；".join(reasons),
            "data": {"n": LAT_N, "median_ms": round(med, 1) if times else None,
                     "p95_ms": round(p95, 1) if times else None,
                     "max_ms": round(max(times), 1) if times else None, "failures": fails}}


def _memory_start(x: _Ctx) -> dict:
    info = x.info if x.info is not None else x.c.info()
    heap = info.get("heap") or {}
    free, low = heap.get("internal_free"), heap.get("internal_min")
    if not isinstance(free, int) or not isinstance(low, int):
        raise _Fail("info 里没有 heap.internal_free / internal_min")
    x.mem0 = {"free": free, "low": low}
    reasons = []
    if free < MEM_FREE_MIN:
        reasons.append(f"可用 {_kb(free)} < {_kb(MEM_FREE_MIN)}")
    if low < MEM_LOW_MIN:
        reasons.append(f"最低 {_kb(low)} < {_kb(MEM_LOW_MIN)}")
    return {"ok": not reasons, "value": f"可用 {_kb(free)} / 最低 {_kb(low)}",
            "limit": f"可用 ≥ {_kb(MEM_FREE_MIN)}、最低 ≥ {_kb(MEM_LOW_MIN)}、结束时少 ≤ {_kb(MEM_LEAK_MAX)}",
            "detail": "；".join(reasons), "data": {"internal_free": free, "internal_min": low}}


def _memory_end(x: _Ctx, chk: dict) -> None:
    """体检结束时再查一次：可用不少于开始时 − MEM_LEAK_MAX。结果并进 memory 那一项。"""
    t = time.perf_counter()
    reasons = [chk["detail"]] if chk.get("detail") else []
    try:
        time.sleep(MEM_SETTLE_S)
        heap = x.c.info().get("heap") or {}
        free1, low1 = heap.get("internal_free"), heap.get("internal_min")
        drop = x.mem0["free"] - int(free1)
        chk["value"] += f" / 结束 {_kb(free1)}（{-drop / 1024:+.0f} KB）"
        chk["data"].update(end_free=free1, end_min=low1, drop=drop)
        if drop > MEM_LEAK_MAX:
            reasons.append(f"结束时可用少了 {_kb(drop)} > {_kb(MEM_LEAK_MAX)}（泄漏？）")
            chk["ok"] = False
    except (StickError, TypeError, ValueError) as e:
        reasons.append(f"结束时查不到内存：{getattr(e, 'code', e)}")
        chk["ok"] = False
    chk["detail"] = "；".join(reasons)
    chk["ms"] += int((time.perf_counter() - t) * 1000)


def _hid_loop(x: _Ctx) -> dict:
    x.need_hid()
    r = ops.hid_check(x.c)
    keys = r.get("keys", [])
    m = r.get("mouse", {})
    bad = [k["key"] for k in keys if not k["ok"]]
    reasons = []
    if bad:
        reasons.append("键不对：" + " ".join(f"{k['key']}({k['down']}/{k['up']})" for k in keys if not k["ok"]))
    if not m.get("ok"):
        reasons.append(f"鼠标不对：净位移 {m.get('net')}，正向 {m.get('dx_pos')}/{m.get('want_pos')}")
    if r.get("stray_keys"):
        reasons.append(f"多出 {r['stray_keys']} 个别的键")
    return {"ok": bool(r.get("ok")),
            "value": f"{len(keys) - len(bad)}/{len(keys)} 键、鼠标净位移 {m.get('net')}",
            "limit": "F13–F24 各按下松开一次、鼠标 ±40 净位移 0、无多余输入", "detail": "；".join(reasons),
            "data": {k: r.get(k) for k in ("keys", "mouse", "stray_keys", "device_events", "other_input")}}


def _timing(x: _Ctx) -> dict:
    x.need_hid()
    recs = timing_plan()
    with x.io.listener() as lis:
        x.c.hid_arm(ARM_S)
        try:
            ops.hid_play(x.c, recs, wait=True, extended=True, tag="selftest.timing")
        finally:
            _disarm(x.c)
        time.sleep(SETTLE_S)
        events = lis.snapshot()
    a = analyze_timing(recs, events)
    limit = (f"{len(recs)} 帧全到、间隔误差中位 ≤ {TIMING_ERR_MEDIAN_MS:g} ms、p95 ≤ {TIMING_ERR_P95_MS:g} ms、"
             f"漂移 ≤ {TIMING_DRIFT_MS:g} ms")
    if "err_median_ms" not in a:
        return {"ok": False, "value": f"{a['frames']}/{a['want_frames']} 帧", "limit": limit,
                "detail": a["reason"], "data": a}
    return {"ok": a["ok"],
            "value": (f"{a['frames']} 帧，误差中位 {a['err_median_ms']:.1f} / p95 {a['err_p95_ms']:.1f} ms，"
                      f"漂移 {int(round(a['drift_ms'])):+d} ms"),
            "limit": limit, "detail": a["reason"], "data": a}


def _pointer(x: _Ctx) -> dict:
    if not x.pointer:
        raise Skip("--no-pointer")
    why = x.io.pointer_missing()
    if why:
        raise Skip(why)
    x.need_hid()
    with x.io.dpi_aware():
        w, h = x.io.screen()
        if w < 2 or h < 2:
            raise _Fail(f"主屏尺寸不对：{w}×{h}")
        orig = x.io.cursor()
        targets = [(round(fx * (w - 1)), round(fy * (h - 1))) for fx, fy in POINTER_POINTS]
        home = 0 <= orig[0] < w and 0 <= orig[1] < h   # 原处在主屏才能用绝对指针回去（副屏到不了）
        if home:
            targets.append(tuple(orig))
        pts = []
        try:
            x.c.hid_arm(ARM_S)
            for px, py in targets:
                dx = min(hidtl.ABS_MAX, round(px * hidtl.ABS_MAX / (w - 1)))
                dy = min(hidtl.ABS_MAX, round(py * hidtl.ABS_MAX / (h - 1)))
                ops.hid_play(x.c, hidtl.moveto(dx, dy), wait=True, extended=True, tag="selftest.pointer")
                time.sleep(POINTER_SETTLE_S)
                gx, gy = x.io.cursor()
                pts.append({"want": [px, py], "dev": [dx, dy], "got": [gx, gy],
                            "err": max(abs(gx - px), abs(gy - py))})
        finally:
            _disarm(x.c)
            x.io.set_cursor(*orig)
    worst = max(p["err"] for p in pts)
    bad = [p for p in pts if p["err"] > POINTER_TOL_PX]
    return {"ok": not bad,
            "value": f"{len(pts)} 点最大误差 {worst} px（主屏 {w}×{h}）",
            "limit": f"主屏 4 点{'＋原处' if home else ''}，误差 ≤ {POINTER_TOL_PX} px",
            "detail": "；".join(f"目标 {tuple(p['want'])} 到了 {tuple(p['got'])}" for p in bad)
                      + ("" if home else "（原光标不在主屏，最后用 SetCursorPos 放回）"),
            "data": {"screen": [w, h], "origin": list(orig), "points": pts, "restored": True}}


def _lease(x: _Ctx) -> dict:
    x.need_hid()
    f13 = hidtl.KEYS["F13"]
    recs = [Rec(0, OP_KEY_DOWN, f13), Rec(hidtl.DT_MAX, OP_NOP), Rec(hidtl.DT_MAX, OP_NOP)]   # 按住 F13 后 10 秒 NOP
    with x.io.listener() as lis:
        try:
            a0 = time.time()
            x.c.hid_arm(LEASE_S)
            t_arm = (a0 + time.time()) / 2
            ops.hid_play(x.c, recs, wait=False, renew=False, extended=True, tag="selftest.lease")   # 不续期
            deadline = t_arm + LEASE_RELEASE_S[1] + 1.0
            while time.time() < deadline:
                evs = _key_events(lis.snapshot(), "F13")
                if any(not e["up"] for e in evs) and evs[-1]["up"]:
                    break
                time.sleep(0.05)
            time.sleep(0.2)
            st = x.c.hid()
        finally:
            _disarm(x.c)   # 租约没生效时 F13 还按着：松开
        evs = _key_events(lis.snapshot(), "F13")
    downs = [e for e in evs if not e["up"]]
    ups = [e for e in evs if e["up"] and downs and e["t"] >= downs[0]["t"]]
    rel = ups[-1]["t"] - t_arm if ups else None
    why = (st.get("stopped") or {}).get("why")
    reasons = []
    if not downs:
        reasons.append("没收到 F13 按下")
    elif rel is None:
        reasons.append(f"F13 解锁后 {LEASE_RELEASE_S[1] + 1:g} 秒内没松开")
    elif not LEASE_RELEASE_S[0] <= rel <= LEASE_RELEASE_S[1]:
        reasons.append(f"F13 在 {rel:.2f} 秒松开，不在 {LEASE_RELEASE_S[0]:g}–{LEASE_RELEASE_S[1]:g} 秒")
    if why != "lease":
        reasons.append(f"stopped.why 是 {why}（要 lease）")
    if not _held_empty(st):
        reasons.append(f"held 不空：{st.get('held')}")
    if st.get("queue"):
        reasons.append(f"队列还有 {st.get('queue')}")
    return {"ok": not reasons,
            "value": (f"{rel:.2f} 秒松开" if rel is not None else "没松开")
                     + f"，why {why}，held {'空' if _held_empty(st) else '不空'}，队列 {st.get('queue')}",
            "limit": f"解锁 {LEASE_S} 秒，{LEASE_RELEASE_S[0]:g}–{LEASE_RELEASE_S[1]:g} 秒内松开、why lease、held 空、队列 0",
            "detail": "；".join(reasons),
            "data": {"release_s": round(rel, 3) if rel is not None else None, "why": why, "held": st.get("held"),
                     "queue": st.get("queue"), "downs": len(downs)}}


def _estop(x: _Ctx) -> dict:
    x.need_hid()
    f14 = hidtl.KEYS["F14"]
    recs = []
    for i in range(ESTOP_TAPS):
        recs += [Rec(0 if i == 0 else 50, OP_KEY_DOWN, f14), Rec(50, OP_KEY_UP, f14)]
    with x.io.listener() as lis:
        x.c.hid_arm(30)
        try:
            ops.hid_play(x.c, recs, wait=False, renew=False, extended=True, tag="selftest.estop")
            time.sleep(ESTOP_AFTER_S)
            t = time.perf_counter()
            x.c.hid_disarm()
            req_ms = (time.perf_counter() - t) * 1000
            t_done = time.time()
            time.sleep(ESTOP_WATCH_S)
            st = x.c.hid()
        finally:
            _disarm(x.c)
        evs = _key_events(lis.snapshot(), "F14")
    cut = t_done + ESTOP_SLACK_S
    before = sum(1 for e in evs if not e["up"] and e["t"] <= cut)
    after = sum(1 for e in evs if not e["up"] and e["t"] > cut)
    still = bool(evs) and not evs[-1]["up"]
    reasons = []
    if req_ms > ESTOP_REQ_MS:
        reasons.append(f"disarm 请求 {req_ms:.0f} ms > {ESTOP_REQ_MS}")
    if not before:
        reasons.append("disarm 之前没收到 F14（序列没在跑）")
    if after:
        reasons.append(f"disarm 之后又收到 {after} 次 F14 按下")
    if still:
        reasons.append("F14 最后没松开")
    if not _held_empty(st):
        reasons.append(f"held 不空：{st.get('held')}")
    return {"ok": not reasons,
            "value": f"请求 {req_ms:.0f} ms，之前 {before} 次、之后 {after} 次 F14，held {'空' if _held_empty(st) else '不空'}",
            "limit": f"请求 ≤ {ESTOP_REQ_MS} ms、之后不再有 F14、held 空",
            "detail": "；".join(reasons),
            "data": {"request_ms": round(req_ms, 1), "before": before, "after": after,
                     "why": (st.get("stopped") or {}).get("why"), "held": st.get("held")}}


CHECKS = {"info": _info, "latency": _latency, "memory": _memory_start, "hid_loop": _hid_loop, "timing": _timing,
          "pointer": _pointer, "lease": _lease, "estop": _estop}


def _one(name: str, fn, x: _Ctx) -> tuple[dict, bool]:
    """跑一项，返回 (结果, 是否连不上)。"""
    t = time.perf_counter()
    lost = False
    try:
        r = fn(x)
    except Skip as e:
        r = {"ok": None, "value": "", "detail": str(e)}
    except _Fail as e:
        r = {"ok": False, "value": "", "detail": str(e)}
    except StickError as e:
        lost = e.code == "unreachable"
        r = {"ok": False, "value": "", "detail": f"{e.code}：{e.message}".rstrip("：")}
    except Exception as e:  # noqa: BLE001  主机侧的意外（Raw Input、ctypes……）只算这一项失败
        r = {"ok": False, "value": "", "detail": f"{e.__class__.__name__}：{e}"}
    r = {"name": name, "ok": r["ok"], "value": r.get("value", ""), "limit": r.get("limit", ""),
         "detail": r.get("detail", ""), "ms": int((time.perf_counter() - t) * 1000), "data": r.get("data", {})}
    return r, lost


def mark(ok) -> str:
    return "✓" if ok else ("跳过" if ok is None else "✗")


def _say(progress: Progress, r: dict) -> None:
    if progress:
        tail = r["value"] or r["detail"]
        progress(f"{r['name']:<8} {mark(r['ok'])}  {tail}")


def run(c: Client, pointer: bool = True, quick: bool = False, progress: Progress = None, io=None) -> dict:
    """体检。quick 只跑 info、latency、memory、hid_loop；pointer=False 跳过绝对指针。io 默认真主机（HostIO）。"""
    io = io if io is not None else default_io()
    x = _Ctx(c, io, pointer)
    t0 = time.perf_counter()
    checks: list[dict] = []
    lost = False
    mem = None
    disarmed = False
    try:
        for name in (QUICK if quick else NAMES):
            if lost:
                checks.append({"name": name, "ok": None, "value": "", "limit": "", "detail": "连不上设备，没跑",
                               "ms": 0, "data": {}})
                continue
            r, lost = _one(name, CHECKS[name], x)
            checks.append(r)
            if name == "memory" and x.mem0 is not None:
                mem = r
                if progress:
                    progress(f"memory   开始 {r['value']}（结束时再查）")
            else:
                _say(progress, r)
    finally:
        disarmed = _disarm(c)
    if mem is not None and not lost:
        _memory_end(x, mem)
        _say(progress, mem)
    ok = bool(checks) and all(ch["ok"] is not False for ch in checks)
    build = ((x.info or {}).get("fw") or {}).get("build")
    return {"ok": ok, "id": (x.info or {}).get("id"), "build": build, "quick": quick,
            "elapsed_ms": int((time.perf_counter() - t0) * 1000), "disarmed": disarmed,
            "passed": sum(1 for ch in checks if ch["ok"]), "failed": [ch["name"] for ch in checks if ch["ok"] is False],
            "skipped": [ch["name"] for ch in checks if ch["ok"] is None], "checks": checks}
