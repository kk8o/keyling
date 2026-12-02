"""本机核对（docs/sdk.md 第 8 节）：执行期间用 stick.rawinput.Listener 记下本设备（VID 303A / PID 82F0）
实际发出的输入，结束后与编译出的记录比对。

expected(记录)：按设备语义回放（与固件 send_keyboard 一致：报告 = 按住的普通键 + 修饰位，修饰位来自按住的
修饰键与各键按下时带的修饰位），相邻两份报告求差得到键的按下 / 松开；鼠标键按 s_btn 求差；绝对点去掉
Windows 会丢的连续重复，(0,0) 按固件改成 (0,1)；相对位移求和；可观察的帧带规划时刻（hidtl.schedule_ms）。
compare(期望, 事件)：键先去掉自动连发（已按下的键又按下）再逐项比，同一帧内的几个事件不论先后；
鼠标键按 usButtonFlags 解；绝对点误差按设备单位（Raw Input 0–65535 = 设备坐标 × 2），≤ 2 算对；
相对位移总和要相等；时序只报不判。
鼠标步骤的修饰键（mods）就是普通的修饰键按下 / 松开，照样进键序列。多媒体键（CONSUMER）Raw Input 收不到
（只注册了键盘与鼠标），不比对：期望里只数个数，收到的多媒体虚拟键（Windows 把 Consumer 转成的音量、播放等）去掉，
都在 note 里写一句，不因此判不一致。
"""
from __future__ import annotations

import logging
import statistics
import sys
import time
from collections import Counter
from dataclasses import dataclass, field
from typing import Iterable, Optional

from stick import hidtl
from stick.hidtl import (FRAME_MIN_MS, MOD_MAX, MOD_MIN, OP_ABS_X, OP_BTN_DOWN, OP_BTN_UP, OP_CONSUMER, OP_KEY_DOWN,
                         OP_KEY_UP, OP_MOVE, OP_MOVETO, OP_RELEASE_ALL, OP_WHEEL, Rec)

log = logging.getLogger(__name__)

SETTLE_S = 0.15           # 执行完再等这么久才停止记录（等系统送完最后几帧）
ABS_TOL = 2               # 绝对点误差上限（设备单位）
HELD_MAX = 16             # 固件：按住的键（含修饰键）上限
PLAIN_MAX = 6             # 报告里普通键最多 6 个
KEY_GROUP_S = 0.001       # 收到的相邻键事件间隔不超过这么久算同一帧（时序统计用）
NO_DEVICE = "设备不在本机，无法核对"

# ---- 用途码 → Windows 虚拟键（美式布局；修饰键是 Raw Input 的通用码，左右不分） ----
NAME_VK: dict[str, int] = {
    **{chr(ord("A") + i): 0x41 + i for i in range(26)},
    **{str(i): 0x30 + i for i in range(10)},
    **{f"F{i}": 0x70 + i - 1 for i in range(1, 25)},
    "ENTER": 0x0D, "ESC": 0x1B, "BACKSPACE": 0x08, "TAB": 0x09, "SPACE": 0x20,
    "MINUS": 0xBD, "EQUAL": 0xBB, "LBRACKET": 0xDB, "RBRACKET": 0xDD, "BACKSLASH": 0xDC,
    "SEMICOLON": 0xBA, "QUOTE": 0xDE, "GRAVE": 0xC0, "COMMA": 0xBC, "PERIOD": 0xBE, "SLASH": 0xBF,
    "CAPSLOCK": 0x14, "PRINTSCREEN": 0x2C, "SCROLLLOCK": 0x91, "PAUSE": 0x13,
    "INSERT": 0x2D, "HOME": 0x24, "PGUP": 0x21, "DELETE": 0x2E, "END": 0x23, "PGDN": 0x22,
    "RIGHT": 0x27, "LEFT": 0x25, "DOWN": 0x28, "UP": 0x26, "NUMLOCK": 0x90, "MENU": 0x5D,
    "LCTRL": 0x11, "RCTRL": 0x11, "LSHIFT": 0x10, "RSHIFT": 0x10, "LALT": 0x12, "RALT": 0x12,
    "LGUI": 0x5B, "RGUI": 0x5C,
}
USAGE_VK: dict[int, int] = {hidtl.KEYS[n]: vk for n, vk in NAME_VK.items()}
VK_NAME: dict[int, str] = {vk: n for n, vk in NAME_VK.items()}
VK_NAME.update({0x10: "SHIFT", 0x11: "CTRL", 0x12: "ALT"})
IGNORED_VK = frozenset({0x00, 0xFF})   # Raw Input 的假 Shift（E0 2A 等）与认不出的键
# Windows 把 Consumer（多媒体）用途转成的虚拟键：静音、音量减、音量加、下一曲、上一曲、停止、播放暂停。
# 期望里没有（多媒体不比对），收到了就去掉
MEDIA_VK = frozenset(range(0xAD, 0xB4))

# 鼠标键位（BTN_DOWN 的 a）→ 名字；usButtonFlags 的按下 / 松开位
BUTTON_BITS = [(0x01, "left"), (0x02, "right"), (0x04, "middle"), (0x08, "back"), (0x10, "forward")]
BUTTON_FLAGS = [("left", 0x001, 0x002), ("right", 0x004, 0x008), ("middle", 0x010, 0x020),
                ("back", 0x040, 0x080), ("forward", 0x100, 0x200)]
RI_WHEEL = 0x400 | 0x800       # RI_MOUSE_WHEEL / RI_MOUSE_HWHEEL


@dataclass
class Frame:
    seg: int        # 第几段（段之间可能有同步点的空档，不算间隔）
    ms: int         # 段内规划时刻
    kind: str       # "key" | "mouse"


@dataclass
class Expected:
    keys: list[tuple[int, bool]] = field(default_factory=list)        # (vkey, up)
    key_groups: list[int] = field(default_factory=list)               # 每个键事件属于哪一帧（同帧不论先后）
    buttons: list[tuple[str, bool]] = field(default_factory=list)     # (键名, up)
    button_groups: list[int] = field(default_factory=list)
    abs_points: list[tuple[int, int]] = field(default_factory=list)   # 设备坐标 0–32767
    rel: tuple[int, int] = (0, 0)
    frames: list[Frame] = field(default_factory=list)                 # 电脑能看到的帧（时序统计用）
    media: int = 0                                                    # 多媒体键按下次数（Consumer，不比对）

    def empty(self) -> bool:
        return not (self.keys or self.buttons or self.abs_points or self.rel != (0, 0) or self.frames)


def _segments(x) -> list[list[Rec]]:
    """Compiled / [Segment] / [[Rec]] / [Rec] → 每段的记录。"""
    if hasattr(x, "segments"):
        x = x.segments
    x = list(x)
    if not x or isinstance(x[0], Rec):
        return [x]
    return [list(s.records) if hasattr(s, "records") else list(s) for s in x]


def _visible(held: list[list[int]]) -> set[int]:
    """当前报告里电脑看到按着的用途码：普通键 + 修饰位折算的修饰键。"""
    mods = 0
    out = set()
    for code, m in held:
        mods |= m
        if MOD_MIN <= code <= MOD_MAX:
            mods |= 1 << (code - MOD_MIN)
        else:
            out.add(code)
    return out | {MOD_MIN + i for i in range(8) if mods >> i & 1}


def expected(records) -> Expected:
    """按设备语义回放编译记录（可以是 Compiled、段列表或记录列表），得到电脑应当看到的输入。"""
    e = Expected()
    held: list[list[int]] = []          # [用途码, 按下时带的修饰位]
    vis: set[int] = set()
    btn = 0
    abs_x = 0
    last_abs: Optional[tuple[int, int]] = None
    rx = ry = 0
    frame_no = 0

    def keyboard(seg: int, ms: int) -> None:
        nonlocal vis, frame_no
        now = _visible(held)
        downs = sorted(now - vis, key=lambda u: (u < MOD_MIN, u))     # 修饰键先按
        ups = sorted(vis - now, key=lambda u: (u >= MOD_MIN, u))      # 主键先放
        vis = now
        evs = [(USAGE_VK[u], False) for u in downs if u in USAGE_VK] + [(USAGE_VK[u], True) for u in ups if u in USAGE_VK]
        if evs:
            e.keys += evs
            e.key_groups += [frame_no] * len(evs)
            e.frames.append(Frame(seg, ms, "key"))
            frame_no += 1

    def buttons(seg: int, ms: int, new: int, moved: bool = False) -> None:
        nonlocal btn, frame_no
        evs = [(name, False) for bit, name in BUTTON_BITS if new & bit and not btn & bit]
        evs += [(name, True) for bit, name in BUTTON_BITS if btn & bit and not new & bit]
        btn = new
        if evs:
            e.buttons += evs
            e.button_groups += [frame_no] * len(evs)
        if evs or moved:
            e.frames.append(Frame(seg, ms, "mouse"))
            frame_no += 1

    for seg, recs in enumerate(_segments(records)):
        for r, ms in zip(recs, hidtl.schedule_ms(recs)):
            if r.op == OP_KEY_DOWN:
                ent = next((h for h in held if h[0] == r.a), None)
                plain = sum(1 for h in held if not MOD_MIN <= h[0] <= MOD_MAX)
                if ent is not None:
                    ent[1] = r.b
                elif len(held) >= HELD_MAX or (not MOD_MIN <= r.a <= MOD_MAX and plain >= PLAIN_MAX):
                    continue                                   # 固件忽略，不发帧
                else:
                    held.append([r.a, r.b])
                keyboard(seg, ms)
            elif r.op == OP_KEY_UP:
                if r.a == 0:
                    held.clear()
                else:
                    held[:] = [h for h in held if h[0] != r.a]
                keyboard(seg, ms)
            elif r.op in (OP_BTN_DOWN, OP_BTN_UP):
                buttons(seg, ms, btn | r.a if r.op == OP_BTN_DOWN else btn & ~r.a)
            elif r.op == OP_MOVE:
                rx += r.b
                ry += r.c
                buttons(seg, ms, btn, moved=bool(r.b or r.c))
            elif r.op == OP_WHEEL:
                buttons(seg, ms, btn, moved=bool(r.b or r.c))
            elif r.op == OP_ABS_X:
                abs_x = r.a | r.b << 8
            elif r.op == OP_MOVETO:
                p = (abs_x, r.a | r.b << 8)
                if p == (0, 0):
                    p = (0, 1)                                 # 固件：Windows 忽略 (0,0)，改发 (0,1)
                if p != last_abs:                              # Windows 丢掉相同位置的重复报告
                    e.abs_points.append(p)
                    e.frames.append(Frame(seg, ms, "mouse"))
                    frame_no += 1
                last_abs = p
            elif r.op == OP_CONSUMER:
                if r.a or r.b:
                    e.media += 1                               # Raw Input 收不到，只数个数
            elif r.op == OP_RELEASE_ALL:                       # 三帧：键盘、鼠标、Consumer，各隔帧间隔下限
                held.clear()
                keyboard(seg, ms - 2 * FRAME_MIN_MS)
                buttons(seg, ms - FRAME_MIN_MS, 0)
    e.rel = (rx, ry)
    return e


# ---- 比对 ----
def _collapse(seq: list, groups: Optional[list] = None) -> tuple[list, list]:
    """去掉已按下的键又按下（自动连发；左右修饰键同一个通用码时期望里也同样处理）。"""
    down: set = set()
    out, og = [], []
    for i, (k, up) in enumerate(seq):
        if up:
            down.discard(k)
        elif k in down:
            continue
        else:
            down.add(k)
        out.append((k, up))
        og.append(groups[i] if groups is not None else i)
    return out, og


def _first_diff(exp: list, groups: list, seen: list) -> Optional[int]:
    """逐帧比：同一帧里的几个事件不论先后。返回第一个对不上的下标，全对上返回 None。"""
    i, n = 0, len(exp)
    while i < n:
        j = i
        while j < n and groups[j] == groups[i]:
            j += 1
        left = Counter(exp[i:j])
        for k in range(i, j):
            if k >= len(seen) or left[seen[k]] <= 0:
                return k
            left[seen[k]] -= 1
        i = j
    return n if len(seen) > n else None


def _key_str(ev) -> Optional[str]:
    if ev is None:
        return None
    k, up = ev
    name = VK_NAME.get(k, f"0x{k:02X}") if isinstance(k, int) else k
    return f"{name} {'up' if up else 'down'}"


def _seq_result(exp: list, groups: list, seen: list) -> dict:
    k = _first_diff(exp, groups, seen)
    diff = None
    if k is not None:
        diff = {"index": k, "planned": _key_str(exp[k] if k < len(exp) else None),
                "seen": _key_str(seen[k] if k < len(seen) else None)}
    return {"ok": k is None, "planned": len(exp), "seen": len(seen), "first_diff": diff}


def _decode_buttons(flags: int) -> list[tuple[str, bool]]:
    out = []
    for name, down, up in BUTTON_FLAGS:
        if flags & down:
            out.append((name, False))
        if flags & up:
            out.append((name, True))
    return out


def _spread(xs: list[float]) -> dict:
    if not xs:
        return {"median_ms": None, "p95_ms": None, "max_ms": None}
    s = sorted(xs)
    p95 = s[min(len(s) - 1, max(0, int(round(0.95 * (len(s) - 1)))))]
    return {"median_ms": round(statistics.median(s), 1), "p95_ms": round(p95, 1), "max_ms": round(s[-1], 1)}


def _seen_frames(events: list[dict]) -> list[float]:
    """收到的帧的到达时刻：相邻（≤ 1 ms）的键事件算一帧；鼠标事件没位移、没键、没滚轮的不算。"""
    out: list[float] = []
    last_key = None
    for ev in events:
        t = float(ev.get("t", 0.0))
        if ev.get("kind") == "key":
            if last_key is not None and t - last_key <= KEY_GROUP_S:
                last_key = t
                continue
            out.append(t)
            last_key = t
        else:
            last_key = None
            if ev.get("dx") or ev.get("dy") or int(ev.get("buttons") or 0) & (0x3FF | RI_WHEEL):
                out.append(t)
    return out


def compare(exp: Expected, events: list[dict]) -> dict:
    """期望与 Raw Input 事件 → docs/sdk.md 第 8 节的 verify dict。"""
    ignored = 0
    media_seen = 0
    keys_raw: list[tuple[int, bool]] = []
    timing_evs: list[dict] = []
    down_ids: set = set()
    btns: list[tuple[str, bool]] = []
    abs_seen: list[tuple[float, float]] = []
    last_abs = None
    sx = sy = 0
    for ev in events:
        if ev.get("kind") == "key":
            vk = int(ev.get("vkey") or 0)
            if vk in IGNORED_VK:
                ignored += 1
                continue
            if vk in MEDIA_VK:
                media_seen += 1
                continue
            up = bool(ev.get("up"))
            keys_raw.append((vk, up))
            ident = (vk, ev.get("make"))
            if up:
                down_ids.discard(ident)
            elif ident in down_ids:
                continue                                    # 自动连发不算一帧
            else:
                down_ids.add(ident)
            timing_evs.append(ev)
        elif ev.get("kind") == "mouse":
            timing_evs.append(ev)
            btns += _decode_buttons(int(ev.get("buttons") or 0))
            if ev.get("abs"):
                raw = (int(ev.get("dx") or 0), int(ev.get("dy") or 0))
                if raw != last_abs:
                    abs_seen.append((raw[0] / 2, raw[1] / 2))
                last_abs = raw
            else:
                sx += int(ev.get("dx") or 0)
                sy += int(ev.get("dy") or 0)

    pk, pg = _collapse(exp.keys, exp.key_groups)
    sk, _ = _collapse(keys_raw)
    keys = _seq_result(pk, pg, sk)
    buttons = _seq_result(exp.buttons, exp.button_groups, btns)
    errs = [max(abs(a - x), abs(b - y)) for (x, y), (a, b) in zip(exp.abs_points, abs_seen)]
    abs_err = round(max(errs), 1) if errs else 0
    rel_seen = [sx, sy]
    pointer = {"ok": len(abs_seen) == len(exp.abs_points) and abs_err <= ABS_TOL and list(exp.rel) == rel_seen,
               "abs_points": len(exp.abs_points), "abs_seen": len(abs_seen), "abs_max_err": abs_err,
               "rel_planned": list(exp.rel), "rel_seen": rel_seen}

    seen_t = _seen_frames(timing_evs)
    m = min(len(exp.frames), len(seen_t))
    gaps = [abs((seen_t[i] - seen_t[i - 1]) * 1000 - (exp.frames[i].ms - exp.frames[i - 1].ms))
            for i in range(1, m) if exp.frames[i].seg == exp.frames[i - 1].seg]
    timing = {"frames": m, "planned_frames": len(exp.frames), "seen_frames": len(seen_t), **_spread(gaps)}

    notes = []
    if len(exp.frames) != len(seen_t):
        notes.append(f"帧数对不上（计划 {len(exp.frames)}，收到 {len(seen_t)}），时序按顺序对齐到较短的")
    if ignored:
        notes.append(f"忽略了 {ignored} 个 vkey 0x00/0xFF 的键事件（假 Shift 等）")
    if exp.media:
        notes.append(f"多媒体键 {exp.media} 次不核对（Raw Input 只收键盘与鼠标）")
    if media_seen:
        notes.append(f"去掉了 {media_seen} 个多媒体虚拟键事件")
    return {"ok": keys["ok"] and buttons["ok"] and pointer["ok"], "keys": keys, "buttons": buttons,
            "pointer": pointer, "timing": timing, "note": "；".join(notes) or None}


# ---- 记录 ----
class Recorder:
    """包住 stick.rawinput.Listener（或注入的事件源：有 start() / stop() / snapshot()）。
    非 Windows 或监听起不来时不抛错，记下 skipped 原因，verify() 返回 {"ok": null, "skipped": 原因}。"""

    def __init__(self, source=None, settle_s: float = SETTLE_S):
        self.source = source
        self.settle_s = settle_s
        self.skipped: Optional[str] = None
        self.events: list[dict] = []
        self._on = False

    def start(self) -> "Recorder":
        if self.source is None:
            if sys.platform != "win32":
                self.skipped = "非 Windows，无法用 Raw Input 核对"
                return self
            from stick import rawinput
            self.source = rawinput.Listener()
        try:
            self.source.start()
            self._on = True
        except Exception as e:                      # noqa: BLE001  起不来只记原因
            self.skipped = f"Raw Input 监听起不来：{e}"
        return self

    def stop(self, settle_s: Optional[float] = None) -> list[dict]:
        if self._on:
            wait = self.settle_s if settle_s is None else settle_s
            if wait > 0:
                time.sleep(wait)
            try:
                self.source.stop()
            except Exception as e:                  # noqa: BLE001
                log.warning("停止 Raw Input 监听失败（忽略）：%s", e)
            self._on = False
            try:
                self.events = list(self.source.snapshot())
            except Exception as e:                  # noqa: BLE001
                self.skipped = f"读不到 Raw Input 记录：{e}"
        return self.events

    def __enter__(self) -> "Recorder":
        return self.start()

    def __exit__(self, et, ev, tb) -> bool:
        self.stop(None if et is None else 0)
        return False

    def verify(self, records: Iterable) -> dict:
        """与发出的记录（段列表或记录列表）比对。"""
        if self.skipped:
            return {"ok": None, "skipped": self.skipped}
        exp = expected(records)
        if not self.events and not exp.empty():
            return {"ok": None, "skipped": f"没收到本设备（{_device_tag()}）的输入：设备可能不在本机"}
        return compare(exp, self.events)


def _device_tag() -> str:
    try:
        from stick.rawinput import DEVICE_TAG
        return DEVICE_TAG
    except Exception:                               # noqa: BLE001
        return "VID_303A&PID_82F0"
