"""屏幕：显示器、窗口、区域与坐标系（docs/sdk.md 第 3、4 节）。

坐标一律是虚拟桌面的物理像素（每显示器 DPI 感知 v2，导入本模块时设置）。
系统调用都经 ScreenBackend；测试用 FakeBackend 替身，不碰真屏幕。
"""
from __future__ import annotations

import math
import os
import sys
from dataclasses import dataclass, field
from typing import Optional, Protocol

from stick.client import StickError


def _set_dpi_awareness() -> None:
    """每显示器 DPI 感知：先试 v2（Win10 1703+），再退 shcore 的每显示器、最后退系统级。已设过就保持。"""
    if sys.platform != "win32":
        return
    import ctypes
    try:
        u32 = ctypes.WinDLL("user32")
        f = u32.SetProcessDpiAwarenessContext
        f.restype = ctypes.c_int
        f.argtypes = [ctypes.c_void_p]
        if f(ctypes.c_void_p(-4)):          # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2
            return
    except (AttributeError, OSError):
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)   # PROCESS_PER_MONITOR_DPI_AWARE
    except (AttributeError, OSError):
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except (AttributeError, OSError):
            pass


_set_dpi_awareness()


def _round(v: float) -> int:
    """四舍五入（不用银行家舍入）。"""
    return int(math.floor(v + 0.5))


@dataclass(frozen=True)
class Rect:
    left: int
    top: int
    right: int       # 不含
    bottom: int      # 不含

    @property
    def w(self) -> int:
        return self.right - self.left

    @property
    def h(self) -> int:
        return self.bottom - self.top

    @property
    def center(self) -> tuple[int, int]:
        return ((self.left + self.right) // 2, (self.top + self.bottom) // 2)

    def contains(self, x: float, y: float) -> bool:
        return self.left <= x < self.right and self.top <= y < self.bottom

    def to_json(self) -> list[int]:   # [left, top, right, bottom]
        return [self.left, self.top, self.right, self.bottom]


@dataclass(frozen=True)
class Display:
    rect: Rect
    primary: bool


@dataclass(frozen=True)
class WinInfo:
    """后端给出的窗口原始信息。"""
    hwnd: int
    title: str
    cls: str
    process: str          # 小写 exe 名，如 "mspaint.exe"
    rect: Rect            # 整个窗口
    client: Rect          # 客户区（屏幕坐标）
    visible: bool = True


class ScreenBackend(Protocol):
    def displays(self) -> list[Display]: ...
    def windows(self) -> list[WinInfo]: ...          # 可见的顶层窗口，Z 序从上到下
    def foreground(self) -> Optional[int]: ...        # 前台窗口 hwnd
    def cursor(self) -> tuple[int, int]: ...
    def root_at(self, x: int, y: int) -> Optional[int]: ...   # 该点最上层的顶层窗口 hwnd


# ---- Windows（ctypes） ----
_W = None


def _win():
    """一次性声明用到的 Win32 函数（独立的 WinDLL 实例，不影响别处的 windll 设置）。"""
    global _W
    if _W is not None:
        return _W
    import ctypes
    from ctypes import wintypes as wt

    class MONITORINFO(ctypes.Structure):
        _fields_ = [("cbSize", wt.DWORD), ("rcMonitor", wt.RECT), ("rcWork", wt.RECT), ("dwFlags", wt.DWORD)]

    u32 = ctypes.WinDLL("user32", use_last_error=True)
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    try:
        dwm = ctypes.WinDLL("dwmapi")
    except OSError:
        dwm = None

    MONITORENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HANDLE, wt.HDC, ctypes.POINTER(wt.RECT), wt.LPARAM)
    WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

    def sig(f, res, *args):
        f.restype = res
        f.argtypes = list(args)
        return f

    sig(u32.EnumDisplayMonitors, wt.BOOL, wt.HDC, ctypes.POINTER(wt.RECT), MONITORENUMPROC, wt.LPARAM)
    sig(u32.GetMonitorInfoW, wt.BOOL, wt.HANDLE, ctypes.POINTER(MONITORINFO))
    sig(u32.EnumWindows, wt.BOOL, WNDENUMPROC, wt.LPARAM)
    sig(u32.IsWindowVisible, wt.BOOL, wt.HWND)
    sig(u32.GetWindowTextLengthW, ctypes.c_int, wt.HWND)
    sig(u32.GetWindowTextW, ctypes.c_int, wt.HWND, wt.LPWSTR, ctypes.c_int)
    sig(u32.GetClassNameW, ctypes.c_int, wt.HWND, wt.LPWSTR, ctypes.c_int)
    sig(u32.GetWindowRect, wt.BOOL, wt.HWND, ctypes.POINTER(wt.RECT))
    sig(u32.GetClientRect, wt.BOOL, wt.HWND, ctypes.POINTER(wt.RECT))
    sig(u32.ClientToScreen, wt.BOOL, wt.HWND, ctypes.POINTER(wt.POINT))
    sig(u32.GetWindowThreadProcessId, wt.DWORD, wt.HWND, ctypes.POINTER(wt.DWORD))
    sig(u32.GetForegroundWindow, wt.HWND)
    sig(u32.GetCursorPos, wt.BOOL, ctypes.POINTER(wt.POINT))
    sig(u32.WindowFromPoint, wt.HWND, wt.POINT)
    sig(u32.GetAncestor, wt.HWND, wt.HWND, wt.UINT)
    sig(k32.OpenProcess, wt.HANDLE, wt.DWORD, wt.BOOL, wt.DWORD)
    sig(k32.QueryFullProcessImageNameW, wt.BOOL, wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD))
    sig(k32.CloseHandle, wt.BOOL, wt.HANDLE)
    if dwm is not None:
        try:
            sig(dwm.DwmGetWindowAttribute, ctypes.c_long, wt.HWND, wt.DWORD, ctypes.c_void_p, wt.DWORD)
        except AttributeError:
            dwm = None

    class NS:
        pass
    ns = NS()
    ns.ctypes, ns.wt, ns.u32, ns.k32, ns.dwm = ctypes, wt, u32, k32, dwm
    ns.MONITORINFO, ns.MONITORENUMPROC, ns.WNDENUMPROC = MONITORINFO, MONITORENUMPROC, WNDENUMPROC
    _W = ns
    return ns


MONITORINFOF_PRIMARY = 1
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
GA_ROOT = 2
DWMWA_CLOAKED = 14


class WindowsBackend:
    """ctypes 实现（只在 Windows 上可用）。"""

    def __init__(self):
        if sys.platform != "win32":
            raise RuntimeError("WindowsBackend 只能在 Windows 上用")
        self._w = _win()

    def displays(self) -> list[Display]:
        w = self._w
        out: list[Display] = []

        def cb(hmon, hdc, lprect, lparam):
            mi = w.MONITORINFO()
            mi.cbSize = w.ctypes.sizeof(w.MONITORINFO)
            if w.u32.GetMonitorInfoW(hmon, w.ctypes.byref(mi)):
                r = mi.rcMonitor
                out.append(Display(Rect(r.left, r.top, r.right, r.bottom), bool(mi.dwFlags & MONITORINFOF_PRIMARY)))
            return True

        w.u32.EnumDisplayMonitors(None, None, w.MONITORENUMPROC(cb), 0)
        return out

    def _text(self, hwnd) -> str:
        w = self._w
        n = w.u32.GetWindowTextLengthW(hwnd)
        if n <= 0:
            return ""
        buf = w.ctypes.create_unicode_buffer(n + 1)
        w.u32.GetWindowTextW(hwnd, buf, n + 1)
        return buf.value

    def _class(self, hwnd) -> str:
        w = self._w
        buf = w.ctypes.create_unicode_buffer(256)
        w.u32.GetClassNameW(hwnd, buf, 256)
        return buf.value

    def _cloaked(self, hwnd) -> bool:
        w = self._w
        if w.dwm is None:
            return False
        v = w.wt.DWORD(0)
        if w.dwm.DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED, w.ctypes.byref(v), w.ctypes.sizeof(v)) != 0:
            return False
        return bool(v.value)

    def _process(self, hwnd, cache: dict) -> str:
        w = self._w
        pid = w.wt.DWORD(0)
        w.u32.GetWindowThreadProcessId(hwnd, w.ctypes.byref(pid))
        if pid.value in cache:
            return cache[pid.value]
        name = ""
        h = w.k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
        if h:
            try:
                size = w.wt.DWORD(1024)
                buf = w.ctypes.create_unicode_buffer(size.value)
                if w.k32.QueryFullProcessImageNameW(h, 0, buf, w.ctypes.byref(size)):
                    name = os.path.basename(buf.value).lower()
            finally:
                w.k32.CloseHandle(h)
        cache[pid.value] = name
        return name

    def _info(self, hwnd, cache: dict) -> Optional[WinInfo]:
        w = self._w
        title, cls = self._text(hwnd), self._class(hwnd)
        if not title and not cls:
            return None
        r = w.wt.RECT()
        if not w.u32.GetWindowRect(hwnd, w.ctypes.byref(r)):
            return None
        rect = Rect(r.left, r.top, r.right, r.bottom)
        if rect.w <= 0 or rect.h <= 0:
            return None
        if self._cloaked(hwnd):
            return None
        c = w.wt.RECT()
        client = rect
        if w.u32.GetClientRect(hwnd, w.ctypes.byref(c)):
            p = w.wt.POINT(0, 0)
            if w.u32.ClientToScreen(hwnd, w.ctypes.byref(p)):
                client = Rect(p.x, p.y, p.x + c.right - c.left, p.y + c.bottom - c.top)
        return WinInfo(int(hwnd), title, cls, self._process(hwnd, cache), rect, client, True)

    def windows(self) -> list[WinInfo]:
        w = self._w
        hwnds: list[int] = []

        def cb(hwnd, lparam):
            if hwnd and w.u32.IsWindowVisible(hwnd):
                hwnds.append(hwnd)
            return True

        w.u32.EnumWindows(w.WNDENUMPROC(cb), 0)
        cache: dict = {}
        out = []
        for h in hwnds:
            info = self._info(h, cache)
            if info is not None:
                out.append(info)
        return out

    def foreground(self) -> Optional[int]:
        h = self._w.u32.GetForegroundWindow()
        return int(h) if h else None

    def cursor(self) -> tuple[int, int]:
        w = self._w
        p = w.wt.POINT()
        if not w.u32.GetCursorPos(w.ctypes.byref(p)):
            raise OSError(w.ctypes.get_last_error(), "GetCursorPos 失败")
        return (p.x, p.y)

    def root_at(self, x: int, y: int) -> Optional[int]:
        w = self._w
        h = w.u32.WindowFromPoint(w.wt.POINT(int(x), int(y)))
        if not h:
            return None
        r = w.u32.GetAncestor(h, GA_ROOT)
        return int(r or h)


@dataclass
class FakeBackend:
    """测试替身：显示器、窗口、前台、光标都由测试设定。root_at 按 windows 的 Z 序找第一个包含该点的窗口。"""
    displays_: list[Display] = field(default_factory=lambda: [Display(Rect(0, 0, 1920, 1080), True)])
    windows_: list[WinInfo] = field(default_factory=list)
    foreground_: Optional[int] = None
    cursor_: tuple[int, int] = (0, 0)

    def displays(self) -> list[Display]:
        return list(self.displays_)

    def windows(self) -> list[WinInfo]:
        return [w for w in self.windows_ if w.visible]

    def foreground(self) -> Optional[int]:
        return self.foreground_

    def cursor(self) -> tuple[int, int]:
        return tuple(self.cursor_)

    def root_at(self, x: int, y: int) -> Optional[int]:
        for w in self.windows():
            if w.rect.contains(x, y):
                return w.hwnd
        return None


# ---- 窗口查找 ----
_MATCHES = ("exact", "contains")


@dataclass(frozen=True)
class WindowQuery:
    """找窗口的条件（与计划 JSON 的 {"class","process","title","match"} 一一对应）。"""
    cls: Optional[str] = None
    process: Optional[str] = None
    title: Optional[str] = None
    match: str = "exact"     # title 的匹配方式：exact / contains

    def to_json(self) -> dict:                       # 只含给了的键，cls 写作 "class"
        d: dict = {}
        if self.cls is not None:
            d["class"] = self.cls
        if self.process is not None:
            d["process"] = self.process
        if self.title is not None:
            d["title"] = self.title
        if self.match != "exact":
            d["match"] = self.match
        return d

    @staticmethod
    def from_json(d: dict) -> "WindowQuery":         # 未知键、全空 → ValueError
        if not isinstance(d, dict):
            raise ValueError("窗口条件要是对象")
        bad = set(d) - {"class", "process", "title", "match"}
        if bad:
            raise ValueError(f"窗口条件认不出 {', '.join(sorted(bad))}")
        for k, v in d.items():
            if not isinstance(v, str):
                raise ValueError(f"窗口条件 {k} 要是字符串")
        q = WindowQuery(d.get("class"), d.get("process"), d.get("title"), d.get("match", "exact"))
        q.check()
        return q

    def check(self) -> None:
        """全空或 match 不认得 → ValueError。"""
        if self.cls is None and self.process is None and self.title is None:
            raise ValueError("窗口条件至少给 class / process / title 之一")
        if self.match not in _MATCHES:
            raise ValueError(f"match 只能是 exact / contains，不是 {self.match!r}")

    def matches(self, w: WinInfo) -> bool:
        """cls 精确（区分大小写）；process 不分大小写；title 按 match，不分大小写。"""
        if self.cls is not None and w.cls != self.cls:
            return False
        if self.process is not None and w.process.lower() != self.process.lower():
            return False
        if self.title is not None:
            t, want = w.title.casefold(), self.title.casefold()
            if (t != want) if self.match == "exact" else (want not in t):
                return False
        return True

    def describe(self) -> str:
        """给人看的简短描述，如 MSPaintApp、notepad.exe、标题含「无标题」。"""
        parts = []
        if self.cls is not None:
            parts.append(self.cls)
        if self.process is not None:
            parts.append(self.process)
        if self.title is not None:
            parts.append(f"标题{'含' if self.match == 'contains' else '为'}「{self.title}」")
        return " / ".join(parts) or "（空条件）"


def _describe(w: WinInfo) -> str:
    return f"{w.cls or '?'}「{w.title}」（{w.process or '?'}）"


# ---- 坐标系 ----
def _display_of(r: Rect, displays: list[Display]) -> Optional[str]:
    """窗口所在显示器：与窗口矩形重叠面积最大的那块（同 MonitorFromWindow 的思路）；一块都不重叠（如最小化）→ None。"""
    best, area = None, 0
    for d in displays:
        w = min(r.right, d.rect.right) - max(r.left, d.rect.left)
        h = min(r.bottom, d.rect.bottom) - max(r.top, d.rect.top)
        if w > 0 and h > 0 and w * h > area:
            best, area = d, w * h
    return None if best is None else ("primary" if best.primary else "secondary")


_FITS = ("contain", "stretch")
_AREAS = ("client", "window")


class Frame:
    """单位坐标系：把 units（如 (400, 300)）映射到某块屏幕区域。fit: contain（等比居中）/ stretch；margin 像素边距。

    先从区域四边各扣 margin，再在剩下的框里映射：单位 0 → 框的第一个像素，units → 最后一个像素（都在框内）。
    """
    def __init__(self, area: Rect, units: tuple[float, float], fit: str = "contain", margin: int = 0,
                 source: Optional[dict] = None):
        try:
            ux, uy = (float(units[0]), float(units[1]))
            if len(units) != 2:
                raise ValueError
        except (TypeError, ValueError, IndexError):
            raise ValueError(f"units 要是两个数，不是 {units!r}") from None
        if not (ux > 0 and uy > 0 and math.isfinite(ux) and math.isfinite(uy)):
            raise ValueError(f"units 要是正数，不是 {units!r}")
        if fit not in _FITS:
            raise ValueError(f"fit 只能是 contain / stretch，不是 {fit!r}")
        if isinstance(margin, bool) or not isinstance(margin, int) or margin < 0:
            raise ValueError(f"margin 要是非负整数，不是 {margin!r}")
        iw, ih = area.w - 2 * margin, area.h - 2 * margin
        if iw < 1 or ih < 1:
            raise ValueError(f"区域 {area.to_json()} 扣掉 margin {margin} 后没有空间")
        self.region = area                  # 原始区域（扣 margin 前）
        self.units = (units[0], units[1])
        self.fit = fit
        self.margin = margin
        self.source = source                # {"window": {...}, "area": "client|window"}，经 Window.frame() 建时有
        sx, sy = (iw - 1) / ux, (ih - 1) / uy
        if fit == "contain":
            sx = sy = min(sx, sy)
        self._s = (sx, sy)
        self._o = (area.left + margin + (iw - 1 - sx * ux) / 2, area.top + margin + (ih - 1 - sy * uy) / 2)

    def __call__(self, x: float, y: float) -> tuple[int, int]:   # 单位 → 屏幕像素（四舍五入）
        return (_round(self._o[0] + x * self._s[0]), _round(self._o[1] + y * self._s[1]))

    @property
    def area(self) -> Rect:          # 实际映射到的像素框（contain 时是居中后的框）
        l, t = self(0, 0)
        r, b = self(*self.units)
        return Rect(l, t, r + 1, b + 1)

    def to_json(self) -> dict:
        # 计划 JSON 的 frame：{"window":{..},"area":"client|window","units":[..],"fit":..,"margin":..}；
        # 只有经 Window.frame() 建的才有 window；否则 {"rect":[l,t,r,b],"units",..}
        d = dict(self.source) if self.source else {"rect": self.region.to_json()}
        d.update(units=list(self.units), fit=self.fit, margin=self.margin)
        return d

    def __eq__(self, other) -> bool:
        return isinstance(other, Frame) and self.region == other.region and self.to_json() == other.to_json()

    def __repr__(self) -> str:
        return f"Frame({self.to_json()!r})"


class Window:
    def __init__(self, info: WinInfo, query: WindowQuery, screen: "Screen"):
        self.info = info
        self.query = query
        self.screen = screen

    info: WinInfo
    query: WindowQuery

    @property
    def rect(self) -> Rect:
        return self.info.rect

    @property
    def client(self) -> Rect:
        return self.info.client

    def _area(self, area: str) -> Rect:
        if area not in _AREAS:
            raise ValueError(f"area 只能是 client / window，不是 {area!r}")
        return self.info.client if area == "client" else self.info.rect

    def is_foreground(self) -> bool:
        return self.screen.backend.foreground() == self.info.hwnd

    def frame(self, units: tuple[float, float], fit: str = "contain", margin: int = 0, area: str = "client") -> Frame:
        return Frame(self._area(area), units, fit, margin, source={"window": self.query.to_json(), "area": area})

    def point(self, fx: float, fy: float, area: str = "client") -> tuple[int, int]:   # 比例坐标 → 像素
        r = self._area(area)
        return (_round(r.left + fx * (r.w - 1)), _round(r.top + fy * (r.h - 1)))

    def foreground(self) -> dict:    # 计划 guard 片段：{"foreground": query.to_json()}
        return {"foreground": self.query.to_json()}

    def within(self, area: str = "client") -> dict:   # {"within": {"window": query.to_json(), "area": area}}
        self._area(area)
        return {"within": {"window": self.query.to_json(), "area": area}}

    def __repr__(self) -> str:
        return f"Window({self.info.hwnd:#x}, {_describe(self.info)})"


class Screen:
    """设备会话里的 dev.screen。"""
    def __init__(self, backend: Optional[ScreenBackend] = None):   # 省略：Windows 上用 WindowsBackend
        if backend is None:
            if sys.platform != "win32":
                raise RuntimeError("非 Windows 上要传 backend（如 FakeBackend）")
            backend = WindowsBackend()
        self.backend = backend

    def displays(self) -> list[Display]:
        return self.backend.displays()

    def primary(self) -> Display:
        ds = self.displays()
        if not ds:
            raise RuntimeError("没有显示器")
        return next((d for d in ds if d.primary), ds[0])

    def virtual(self) -> Rect:                                     # 所有显示器的外接框
        ds = self.displays()
        if not ds:
            raise RuntimeError("没有显示器")
        return Rect(min(d.rect.left for d in ds), min(d.rect.top for d in ds),
                    max(d.rect.right for d in ds), max(d.rect.bottom for d in ds))

    def display_at(self, x: float, y: float) -> Optional[Display]:
        return next((d for d in self.displays() if d.rect.contains(x, y)), None)

    def window(self, cls: Optional[str] = None, process: Optional[str] = None, title: Optional[str] = None,
               match: str = "exact") -> Optional[Window]:         # Z 序最上的匹配项；没有返回 None
        q = WindowQuery(cls, process, title, match)
        q.check()
        return self.find(q)

    def find(self, query: WindowQuery) -> Optional[Window]:
        for w in self.backend.windows():
            if query.matches(w):
                return Window(w, query, self)
        return None

    def windows(self, query=None, limit: Optional[int] = None) -> list[dict]:
        """可见的顶层窗口，Z 序从上到下（第一个最靠前）。query：WindowQuery、计划 JSON 的窗口条件 dict，或 None（全部）；
        limit：最多几个（None = 全部）。每项 {"hwnd","title","class","process","rect","client","foreground","display"}，
        rect / client 是屏幕物理像素 [l,t,r,b]；display 是所在显示器 "primary" / "secondary"，不在任何显示器上（如最小化）为 None。
        条件格式不对抛 ValueError。MCP 的 windows 工具与命令行 stick-sdk windows 用它。"""
        if isinstance(query, dict):
            query = WindowQuery.from_json(query)
        elif query is not None:
            query.check()
        if limit is not None and (isinstance(limit, bool) or not isinstance(limit, int) or limit < 1):
            raise ValueError(f"limit 要是正整数，不是 {limit!r}")
        displays = self.displays()
        fg = self.backend.foreground()
        out = []
        for w in self.backend.windows():
            if query is not None and not query.matches(w):
                continue
            if limit is not None and len(out) >= limit:
                break
            out.append({"hwnd": w.hwnd, "title": w.title, "class": w.cls, "process": w.process,
                        "rect": w.rect.to_json(), "client": w.client.to_json(), "foreground": w.hwnd == fg,
                        "display": _display_of(w.rect, displays)})
        return out

    def foreground(self) -> Optional[Window]:
        h = self.backend.foreground()
        if h is None:
            return None
        for w in self.backend.windows():
            if w.hwnd == h:
                return Window(w, WindowQuery(cls=w.cls), self)
        return None

    def cursor(self) -> tuple[int, int]:
        return self.backend.cursor()

    def root_at(self, x: float, y: float) -> Optional[int]:
        return self.backend.root_at(_round(x), _round(y))

    def frame_from_json(self, d: dict) -> Frame:
        """计划 JSON 的 frame → Frame；窗口找不到抛 StickError("guard_failed")，格式不对抛 StickError("bad_plan")。"""
        if not isinstance(d, dict):
            raise StickError("bad_plan", "frame 要是对象")
        bad = set(d) - {"window", "rect", "area", "units", "fit", "margin"}
        if bad:
            raise StickError("bad_plan", f"frame 认不出 {', '.join(sorted(bad))}")
        if ("window" in d) == ("rect" in d):
            raise StickError("bad_plan", "frame 要给 window 或 rect 之一")
        if "units" not in d:
            raise StickError("bad_plan", "frame 缺 units")
        units = d["units"]
        if not isinstance(units, (list, tuple)) or len(units) != 2 or \
                not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in units):
            raise StickError("bad_plan", f"frame.units 要是两个数，不是 {units!r}")
        fit, margin = d.get("fit", "contain"), d.get("margin", 0)
        try:
            if "rect" in d:
                if "area" in d:
                    raise ValueError("rect 形式的 frame 不能带 area")
                r = d["rect"]
                if not isinstance(r, (list, tuple)) or len(r) != 4 or \
                        not all(isinstance(v, int) and not isinstance(v, bool) for v in r):
                    raise ValueError(f"frame.rect 要是四个整数 [l,t,r,b]，不是 {r!r}")
                return Frame(Rect(*r), tuple(units), fit, margin)
            q = WindowQuery.from_json(d["window"])
            area = d.get("area", "client")
            if area not in _AREAS:
                raise ValueError(f"frame.area 只能是 client / window，不是 {area!r}")
        except ValueError as e:
            raise StickError("bad_plan", str(e)) from None
        w = self.find(q)
        if w is None:
            raise StickError("guard_failed", f"找不到窗口 {q.describe()}")
        try:
            return w.frame(tuple(units), fit, margin, area)
        except ValueError as e:
            raise StickError("bad_plan", str(e)) from None

    def check_guard(self, guard: Optional[dict], points: list[tuple[int, int]] = ()) -> Optional[str]:
        """guard 满足返回 None，否则返回中文原因。foreground：前台窗口匹配 query；within：每个点都在该窗口区域内，
        且 root_at(点) 就是这个窗口（没被别的窗口挡住）。"""
        if not guard:
            return None
        if not isinstance(guard, dict):
            return "guard 要是对象"
        bad = set(guard) - {"foreground", "within"}
        if bad:
            return f"guard 认不出 {', '.join(sorted(bad))}"
        if "foreground" in guard:
            try:
                q = WindowQuery.from_json(guard["foreground"])
            except ValueError as e:
                return f"guard.foreground 格式不对：{e}"
            fg = self.foreground()
            if fg is None:
                return f"前台不是 {q.describe()}（现在没有前台窗口）"
            if not q.matches(fg.info):
                return f"前台不是 {q.describe()}（现在是 {_describe(fg.info)}）"
        if "within" in guard:
            wd = guard["within"]
            try:
                if not isinstance(wd, dict) or set(wd) - {"window", "area"} or "window" not in wd:
                    raise ValueError('要是 {"window": {..}, "area": "client|window"}')
                q = WindowQuery.from_json(wd["window"])
                area = wd.get("area", "client")
                if area not in _AREAS:
                    raise ValueError(f"area 只能是 client / window，不是 {area!r}")
            except ValueError as e:
                return f"guard.within 格式不对：{e}"
            w = self.find(q)
            if w is None:
                return f"找不到窗口 {q.describe()}"
            r = w._area(area)
            name = "客户区" if area == "client" else "窗口"
            for i, (x, y) in enumerate(points, 1):
                if not r.contains(x, y):
                    return f"第 {i} 个点 ({x}, {y}) 不在 {q.describe()} 的{name} {r.to_json()} 里"
                top = self.root_at(x, y)
                if top != w.info.hwnd:
                    cover = next((v for v in self.backend.windows() if v.hwnd == top), None)
                    who = _describe(cover) if cover else ("没有窗口" if top is None else f"hwnd {top:#x}")
                    return f"第 {i} 个点 ({x}, {y}) 被别的窗口挡住（最上面是 {who}）"
        return None

    def to_json(self) -> dict:
        # MCP screen 工具：{"displays":[{"rect":[..],"primary":bool}],"abs_area":[..主显示器..],
        # "foreground":{"hwnd","title","class","process","rect","client"}|null,"cursor":[x,y]}
        fg = self.foreground()
        return {
            "displays": [{"rect": d.rect.to_json(), "primary": d.primary} for d in self.displays()],
            "abs_area": self.primary().rect.to_json(),
            "foreground": None if fg is None else {
                "hwnd": fg.info.hwnd, "title": fg.info.title, "class": fg.info.cls, "process": fg.info.process,
                "rect": fg.info.rect.to_json(), "client": fg.info.client.to_json()},
            "cursor": list(self.cursor()),
        }
