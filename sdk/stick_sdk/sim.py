"""测试替身（docs/sdk.md 第 10.1 节）：整条执行链离线跑。

硬件层的假设备（stick.fake.FakeServer，hid_speed 0，立即执行完）+ 替身桌面（SimBackend：光标跟着假设备收到的
时间线走）。计划照常编译、分段、同步点闭环、巡检，只是不碰真设备、不动真光标。

    with Sim(displays=[(0, 0, 1920, 1080), (1920, 0, 3840, 1080)], cursor=(960, 540)) as sim:
        with sim.connect() as dev:
            with dev.plan() as p:
                p.click((2500, 400))
                p.type("hi")
        print(sim.summary())

回放规则（SimBackend._advance）：
    - ABS_X + MOVETO：按 compile.device_to_screen 落到主屏（四舍五入）。
    - MOVE：位移 × accel(每帧计数)，再夹进显示器（先夹进虚拟桌面外接框，不在任何显示器里就贴到最近的显示器）。
    - KEY_DOWN / KEY_UP、BTN_DOWN / BTN_UP、WHEEL、CONSUMER、RELEASE_ALL：按设备语义维护按住表，记下打出的文字、
      组合键、点击、拖动（按下鼠标键时按着的修饰键记进 mods）、滚轮、多媒体键。
      每条记录的时刻按时间线规划时刻（hidtl.schedule_ms 同一套规则）跨段累加。
    - 假设备队列里还没执行到的记录（hid_speed > 0 时）先不回放，执行到了再回放。
"""
from __future__ import annotations

import math
import os
import threading
from typing import Callable, Optional, Sequence, Union

from stick import hidtl
from stick.client import Client, StickError
from stick.fake import FakeDevice, FakeServer
from stick.hidtl import (BUTTONS, CHAR_OF, FRAME_MIN_MS, KEYS, MEDIA, MOD_MAX, MOD_MIN, MODS, OP_ABS_X,
                         OP_BTN_DOWN, OP_BTN_UP, OP_CONSUMER, OP_KEY_DOWN, OP_KEY_UP, OP_MOVE, OP_MOVETO,
                         OP_RELEASE_ALL, OP_WHEEL)

from .compile import Caps, device_to_screen, step_one_based
from .plan import Plan
from .run import Session
from .screen import Display, FakeBackend, Rect, Screen, WinInfo

__all__ = ["ACCEL", "SimBackend", "Sim"]

# 默认加速曲线：每帧计数 → 像素/计数，分段线性（近似 Windows「提高指针精确度」）
ACCEL: list[tuple[float, float]] = [(0, 0.7), (3, 0.75), (8, 1.05), (20, 1.7), (100, 2.6)]

DOUBLE_CLICK_MS = 500          # 同一点这么久之内的连点合成 count（Windows 默认双击间隔）
_OPS = {v: k for k, v in hidtl.OP_NAMES.items()}
_KEY_NAME = {v: k.lower() for k, v in KEYS.items()}
_BUTTON_NAME = {v: k for k, v in BUTTONS.items()}
_MEDIA_NAME = {v: k for k, v in MEDIA.items()}
_MOD_NAMES = list(MODS)        # 修饰位从低到高：ctrl shift alt gui rctrl rshift ralt rgui
_SHIFT_BITS = MODS["shift"] | MODS["rshift"]
_BACKSPACE = KEYS["BACKSPACE"]
_MAX_NORMAL_HELD = 6           # 设备同时按住的普通键上限（超了忽略）

Accel = Union[Sequence[tuple[float, float]], Callable[[float], float]]
DisplayLike = Union[Display, Sequence[int]]


def _floor_round(v: float) -> int:
    return int(math.floor(v + 0.5))


def _displays(ds: Sequence[DisplayLike]) -> list[Display]:
    """Display 或 (l,t,r,b) → Display 列表；元组里第一个是主屏；一个主屏都没有就把第一个当主屏。"""
    out: list[Display] = []
    for i, d in enumerate(ds):
        if isinstance(d, Display):
            out.append(d)
        else:
            l, t, r, b = (int(v) for v in d)
            out.append(Display(Rect(l, t, r, b), i == 0))
    if not out:
        raise ValueError("至少要一个显示器")
    if not any(d.primary for d in out):
        out[0] = Display(out[0].rect, True)
    return out


def _mods_text(bits: int) -> str:
    return "".join(f"{n}+" for i, n in enumerate(_MOD_NAMES) if bits >> i & 1)


def _mods_list(bits: int) -> list[str]:
    return [n for i, n in enumerate(_MOD_NAMES) if bits >> i & 1]


class SimBackend(FakeBackend):
    """ScreenBackend 替身：显示器、窗口、前台由测试设定，光标跟着假设备收到的时间线走。

    每次读光标（cursor()）先回放假设备新收到的记录。测试可以随时改 displays_ / windows_ / foreground_（巡检照读），
    改 accel（曲线或函数）模拟别的鼠标设置。另外记下：downs / ups（每次鼠标键按下、松开时的光标）、
    reads（每次读光标：{"at": (x, y), "buttons": 当时按住的鼠标键位}）。
    """

    def __init__(self, dev: FakeDevice, displays: Sequence[DisplayLike], windows: Sequence[WinInfo] = (),
                 foreground: Optional[int] = None, cursor: tuple[int, int] = (0, 0), accel: Accel = ACCEL):
        start = (int(cursor[0]), int(cursor[1]))
        super().__init__(displays_=_displays(displays), windows_=list(windows), foreground_=foreground,
                         cursor_=start)
        self.dev = dev
        self.accel = accel
        self._lock = threading.RLock()
        self.x, self.y = float(start[0]), float(start[1])
        self._n = 0                      # 已回放到 dev.hid_timeline 的第几项
        self._per_seq: dict[int, int] = {}   # 每批已回放几条
        self._ax = 0                     # 最近一条 ABS_X
        self._t = 0                      # 规划时刻（毫秒，跨段累加）
        self._last_frame: Optional[int] = None
        self._run: Optional[str] = None  # 上一批的 run_id（标签 run_id.段号 的前半）
        # 记录
        self.records = 0
        self.keys_held: list[int] = []   # 按住的键（用途码，按按下顺序）
        self.buttons = 0                 # 按住的鼠标键位
        self._text: list[str] = []
        self._keys: list[str] = []
        self._clicks: list[dict] = []
        self._drags: list[dict] = []
        self._wheel = [0, 0]             # [dx, dy]
        self._media: list[str] = []      # 按下过的多媒体键（hidtl.MEDIA 的名字，认不出的写 0x 用途码）
        self.consumer = 0                # 当前按住的 Consumer 用途码（0 = 没有）
        self._btn_down: dict[int, tuple[int, tuple[int, int], int]] = {}   # 键位 → (按下时刻, 位置, 修饰位)
        self._last_up: dict[int, int] = {}                             # 键位 → 上次单击松开的时刻
        self._lone: dict[int, bool] = {}                               # 修饰键 → 按下后还没按过普通键
        self.downs: list[tuple[int, int]] = []
        self.ups: list[tuple[int, int]] = []
        self.reads: list[dict] = []

    # ---- 光标 ----
    def gain(self, n: float) -> float:
        """每帧计数 n（位移长度）→ 像素/计数。"""
        a = self.accel
        if callable(a):
            return float(a(n))
        pts = list(a)
        if n <= pts[0][0]:
            return float(pts[0][1])
        for (x0, g0), (x1, g1) in zip(pts, pts[1:]):
            if n <= x1:
                return g0 + (g1 - g0) * (n - x0) / (x1 - x0)
        return float(pts[-1][1])

    def pos(self) -> tuple[int, int]:
        return (_floor_round(self.x), _floor_round(self.y))

    def cursor(self) -> tuple[int, int]:
        with self._lock:
            self._advance()
            p = self.pos()
            self.cursor_ = p
            self.reads.append({"at": p, "buttons": self.buttons})
            return p

    def _primary(self) -> Rect:
        ds = self.displays_
        return next((d for d in ds if d.primary), ds[0]).rect

    def _clamp(self, x: float, y: float) -> tuple[float, float]:
        """夹进显示器：先夹进外接框（right、bottom 不含），不在任何显示器里就贴到最近的显示器。"""
        ds = [d.rect for d in self.displays_]
        vl, vt = min(r.left for r in ds), min(r.top for r in ds)
        vr, vb = max(r.right for r in ds), max(r.bottom for r in ds)
        x, y = min(max(x, vl), vr - 1), min(max(y, vt), vb - 1)
        px, py = _floor_round(x), _floor_round(y)
        if any(r.contains(px, py) for r in ds):
            return x, y
        best = None
        for r in ds:
            cx, cy = min(max(x, r.left), r.right - 1), min(max(y, r.top), r.bottom - 1)
            d = (cx - x) ** 2 + (cy - y) ** 2
            if best is None or d < best[0]:
                best = (d, cx, cy)
        return best[1], best[2]

    # ---- 回放 ----
    def _advance(self) -> None:
        """回放假设备新收到、且已执行的记录。"""
        dev = self.dev
        with dev.lock:
            dev.hid_tick()
            pending = {b["seq"]: b["done"] for b in dev._hid_q}   # 还在队列里的批：已执行到第几条
            new = dev.hid_timeline[self._n:]
            tags = dict(dev.hid_tags)
        for x in new:
            seq = x["seq"]
            k = self._per_seq.get(seq, 0)
            if seq in pending and k >= pending[seq]:
                break                        # 这一条设备还没执行到
            if k == 0:
                self._new_batch(tags.get(seq))
            self._per_seq[seq] = k + 1
            self._n += 1
            r = x["record"]
            self._apply(hidtl.Rec(r["dt"], _OPS[r["op"]], r["a"], r["b"], r["c"]))

    def _new_batch(self, tag: Optional[str]) -> None:
        """换了一次执行（标签的 run_id 变了）：两次执行之间按隔开处理，连点不跨执行合并。"""
        run = tag.rsplit(".", 1)[0] if tag else None
        if self._run is not None and run != self._run and self.records:
            self._t += DOUBLE_CLICK_MS
        self._run = run

    def _clock(self, r: hidtl.Rec) -> int:
        """这条记录执行完的规划时刻（与 hidtl.schedule_ms 同一套：帧间不足 4 ms 按 4 ms，RELEASE_ALL 三帧）。"""
        self._t += r.dt
        for _ in range(hidtl.FRAMES.get(r.op, 1)):
            if self._last_frame is not None and self._t - self._last_frame < FRAME_MIN_MS:
                self._t = self._last_frame + FRAME_MIN_MS
            self._last_frame = self._t
        return self._t

    def _apply(self, r: hidtl.Rec) -> None:
        t = self._clock(r)
        self.records += 1
        op = r.op
        if op == OP_ABS_X:
            self._ax = r.a | r.b << 8
        elif op == OP_MOVETO:
            fx, fy = device_to_screen(self._ax, r.a | r.b << 8, self._primary())
            self.x, self.y = float(_floor_round(fx)), float(_floor_round(fy))
        elif op == OP_MOVE:
            g = self.gain(math.hypot(r.b, r.c))
            self.x, self.y = self._clamp(self.x + r.b * g, self.y + r.c * g)
        elif op == OP_KEY_DOWN:
            self._key_down(r.a, r.b)
        elif op == OP_KEY_UP:
            if r.a == 0:
                self.keys_held = []
                self._lone.clear()
            else:
                self._key_up(r.a)
        elif op in (OP_BTN_DOWN, OP_BTN_UP):
            for bit in range(5):
                code = 1 << bit
                if r.a & code:
                    (self._btn_press if op == OP_BTN_DOWN else self._btn_release)(code, t)
        elif op == OP_WHEEL:
            self._wheel[0] += r.c
            self._wheel[1] += r.b
            self._not_lone()
        elif op == OP_CONSUMER:
            code = r.a | r.b << 8
            if code and code != self.consumer:
                self._media.append(_MEDIA_NAME.get(code, f"0x{code:x}"))
            self.consumer = code
        elif op == OP_RELEASE_ALL:
            for bit in range(5):
                if self.buttons & 1 << bit:
                    self._btn_release(1 << bit, t)
            self.keys_held = []
            self._lone.clear()
            self.consumer = 0

    # ---- 键盘 ----
    def _held_mods(self) -> int:
        bits = 0
        for k in self.keys_held:
            if MOD_MIN <= k <= MOD_MAX:
                bits |= 1 << (k - MOD_MIN)
        return bits

    def _not_lone(self) -> None:
        """按着的修饰键配上了别的动作（键、鼠标键、滚轮）：松开时不再算单按。"""
        for m in self._lone:
            self._lone[m] = False

    def _key_down(self, code: int, mod_byte: int) -> None:
        if code in self.keys_held:
            return                               # 已按住：报告不变
        is_mod = MOD_MIN <= code <= MOD_MAX
        if not is_mod and sum(1 for k in self.keys_held if not MOD_MIN <= k <= MOD_MAX) >= _MAX_NORMAL_HELD:
            return                               # 设备忽略第 7 个普通键
        mods = self._held_mods() | mod_byte
        self.keys_held.append(code)
        if is_mod:
            self._lone[code] = True
            return
        self._not_lone()
        shift = bool(mods & _SHIFT_BITS)
        if not mods & ~_SHIFT_BITS:              # 没有 Ctrl / Alt / GUI：可能是打字
            if code == _BACKSPACE:
                if self._text:
                    self._text.pop()
                return
            ch = CHAR_OF.get((code, shift))
            if ch is not None:
                self._text.append(ch)
                return
        self._keys.append(_mods_text(mods) + _KEY_NAME.get(code, f"0x{code:02x}"))

    def _key_up(self, code: int) -> None:
        if code not in self.keys_held:
            return
        self.keys_held.remove(code)
        if self._lone.pop(code, False):          # 单按修饰键（按下到松开之间没按别的键）
            others = self._held_mods() & ~(1 << (code - MOD_MIN))
            self._keys.append(_mods_text(others) + _KEY_NAME[code])

    # ---- 鼠标键 ----
    def _btn_press(self, code: int, t: int) -> None:
        if self.buttons & code:
            return
        self.buttons |= code
        p = self.pos()
        self._btn_down[code] = (t, p, self._held_mods())
        self.downs.append(p)
        self._not_lone()

    def _btn_release(self, code: int, t: int) -> None:
        if not self.buttons & code:
            return
        self.buttons &= ~code
        p = self.pos()
        self.ups.append(p)
        t0, p0, mods = self._btn_down.pop(code)
        name = _BUTTON_NAME.get(code, str(code))
        extra = {"mods": _mods_list(mods)} if mods else {}
        if p != p0:
            self._drags.append({"button": name, "from": list(p0), "to": list(p), **extra})
            self._last_up.pop(code, None)
            return
        prev = self._last_up.get(code)
        last = self._clicks[-1] if self._clicks else None
        if prev is not None and t0 - prev < DOUBLE_CLICK_MS and last is not None and \
                last["button"] == name and last["at"] == list(p) and last.get("mods") == extra.get("mods"):
            last["count"] += 1
        else:
            self._clicks.append({"at": list(p), "button": name, "count": 1, **extra})
        self._last_up[code] = t

    # ---- 汇总 ----
    def summary(self) -> dict:
        """见 Sim.summary。"""
        with self._lock:
            self._advance()
            p = self.pos()
            self.cursor_ = p
            return {"cursor": list(p), "text": "".join(self._text), "keys": list(self._keys),
                    "clicks": [dict(c, at=list(c["at"])) for c in self._clicks],
                    "drags": [dict(d, **{"from": list(d["from"]), "to": list(d["to"])}) for d in self._drags],
                    "wheel": list(self._wheel), "media": list(self._media),
                    "held": {"keys": [_KEY_NAME.get(k, f"0x{k:02x}") for k in self.keys_held],
                             "buttons": [n for c, n in _BUTTON_NAME.items() if self.buttons & c]},
                    "records": self.records}


class Sim:
    """替身环境：假设备 + 替身桌面。上下文管理器起停假设备的服务；connect() / run_plan() 没起也会自动起。

    displays：Display 列表或 (l,t,r,b) 元组列表（元组里第一个是主屏），省略 = 单屏 1920×1080；
    windows：WinInfo 列表（Z 序从上到下）；foreground：前台 hwnd；cursor：起始光标，省略 = 主屏中心。
    usb：假设备的 USB 模式，hid（默认，键盘鼠标）或 xinput（手柄：dev.pad 能用，按屏幕坐标的计划报 wrong_usb_mode）。
    手柄动作在假设备里按真实时间走（转一秒的圈就要一秒），手柄状态用 dev.pad.state() 看，summary() 只管键盘鼠标。
    """

    def __init__(self, displays: Optional[Sequence[DisplayLike]] = None, windows: Sequence[WinInfo] = (),
                 foreground: Optional[int] = None, cursor: Optional[tuple[int, int]] = None, accel: Accel = ACCEL,
                 usb: str = "hid"):
        if usb not in ("hid", "xinput"):
            raise ValueError("usb 只认 hid / xinput")
        ds = _displays(displays if displays is not None else [(0, 0, 1920, 1080)])
        primary = next(d for d in ds if d.primary).rect
        self._key = os.urandom(32)
        self._server = FakeServer(key=self._key)          # hid_speed 默认 0：立即执行完
        self._started = False
        self._closed = False
        self.device: FakeDevice = self._server.dev
        self.device.usb_mode = self.device.usb_nvs = usb
        self.backend = SimBackend(self.device, ds, windows, foreground,
                                  cursor if cursor is not None else primary.center, accel)
        self.screen = Screen(self.backend)

    @classmethod
    def from_screen(cls, screen: Screen, accel: Accel = ACCEL) -> "Sim":
        """拍下 screen 的布局建替身：显示器、窗口（hwnd、类名、标题、进程、矩形照抄）、前台、光标。"""
        b = screen.backend
        return cls(displays=list(screen.displays()), windows=list(b.windows()), foreground=b.foreground(),
                   cursor=tuple(screen.cursor()), accel=accel)

    # ---- 起停 ----
    @property
    def url(self) -> str:
        return self._server.url

    def start(self) -> "Sim":
        if self._closed:
            raise RuntimeError("Sim 已关闭，不能再起")
        if not self._started:
            self._server.__enter__()
            self._started = True
        return self

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._started:
            self._server.__exit__(None, None, None)
        else:                                  # 没起过服务线程：shutdown() 会一直等，只关套接字
            self._server.srv.server_close()
            self.device.stop()

    def __enter__(self) -> "Sim":
        return self.start()

    def __exit__(self, et, ev, tb) -> bool:
        self.close()
        return False

    # ---- 会话与执行 ----
    def connect(self) -> Session:
        """Session：client 连假设备，screen = 替身，caps = Caps(主屏, cursor=True)（能闭环），不存增益。"""
        self.start()
        return Session(client=Client(self._server.url, self._key, timeout=5), screen=self.screen,
                       caps=Caps(self.screen.primary().rect, True))

    def run_plan(self, d: dict) -> dict:
        """同 run.run_plan（坏计划也返回 ok:false），结果多一个 "sim": summary()。没起就起、跑完关。"""
        own = not self._started
        try:
            try:
                plan = Plan.from_json(d)
            except StickError as e:
                res = _fail(e)
            else:
                try:
                    with self.connect() as s:
                        res = s.run(plan)
                except StickError as e:
                    res = _fail(e)
            res["sim"] = self.summary()
            return res
        finally:
            if own:
                self.close()

    def summary(self) -> dict:
        """{"cursor":[x,y], "text", "keys", "clicks":[{"at","button","count","mods"?}],
        "drags":[{"button","from","to","mods"?}], "wheel":[dx,dy], "media":[名字…], "held":{"keys","buttons"},
        "records":N}。text 是打出的可见 ASCII（含 \\n \\t，美式布局，退格删前一个字）；keys 是不出字的按键
        （带 ctrl/alt/gui 修饰、功能键、方向键、esc、单按修饰键等），写法同计划的 key（如 "ctrl+s"）；
        同一点 500 ms（规划时刻）内的连点合成 count；按鼠标键时按着修饰键才有 mods（如 ["ctrl"]），
        这样的修饰键不再记进 keys；media 是按过的多媒体键（hidtl.MEDIA 的名字）。"""
        return self.backend.summary()


def _fail(e: StickError) -> dict:
    """StickError → {"ok":false,"error","message",..}（同 run.run_plan 的失败格式）。"""
    d = step_one_based(e).to_dict()
    hid = d.pop("hid", None)
    if isinstance(hid, dict) and "stopped" not in d:
        d["stopped"] = hid.get("stopped")
    return d
