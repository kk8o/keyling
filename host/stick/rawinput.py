"""Windows Raw Input 监听：只收 esp-stick（VID 303A / PID 82F0）的键盘与鼠标输入，给 hid-check 核对用。

消息专用窗口 + RegisterRawInputDevices（RIDEV_INPUTSINK，不在前台也收），消息循环跑在后台线程。
别的设备的输入只计数，不记内容。非 Windows 上 import 不报错，Listener.start 抛 unsupported。
"""
from __future__ import annotations

import ctypes
import sys
import threading
import time
from typing import Optional

from .client import StickError

DEVICE_TAG = "VID_303A&PID_82F0"
TEST_KEYS = [f"F{n}" for n in range(13, 25)]
TEST_MOVES = [(40, 0), (-40, 0)]
VK = {f"F{13 + i}": 0x7C + i for i in range(12)}  # VK_F13 = 0x7C … VK_F24 = 0x87
SCAN = {"F13": 0x64, "F14": 0x65, "F15": 0x66, "F16": 0x67, "F17": 0x68, "F18": 0x69,
        "F19": 0x6A, "F20": 0x6B, "F21": 0x6C, "F22": 0x6D, "F23": 0x6E, "F24": 0x76}


def test_actions() -> list[dict]:
    """自动测试只发 F13–F24 与净位移为零的鼠标动作（docs/interfaces.md 第 8 节）。"""
    return [{"tap": k} for k in TEST_KEYS] + [{"move": [dx, dy]} for dx, dy in TEST_MOVES]


def analyze(events: list[dict], keys: Optional[list[str]] = None,
            moves: Optional[list[tuple[int, int]]] = None) -> dict:
    """逐个核对：每个键按下、松开各一次；鼠标净位移为零、正向位移等于发出的总和。"""
    keys = keys or TEST_KEYS
    moves = moves or TEST_MOVES
    items = []
    for k in keys:
        evs = [e for e in events if e["kind"] == "key" and (e.get("vkey") == VK[k] or e.get("make") == SCAN[k])]
        downs = sum(1 for e in evs if not e["up"])
        ups = sum(1 for e in evs if e["up"])
        order = bool(evs) and not evs[0]["up"] and evs[-1]["up"]
        items.append({"key": k, "down": downs, "up": ups, "ok": downs >= 1 and downs == ups and order})
    known = {VK[k] for k in keys} | {SCAN[k] for k in keys}
    stray = sum(1 for e in events if e["kind"] == "key" and e.get("vkey") not in known and e.get("make") not in known)
    ms = [e for e in events if e["kind"] == "mouse"]
    rel_ms = [e for e in ms if not e.get("abs")]
    dx = sum(e["dx"] for e in rel_ms)
    dy = sum(e["dy"] for e in rel_ms)
    pos = sum(e["dx"] for e in rel_ms if e["dx"] > 0)
    want_pos = sum(x for x, _ in moves if x > 0)
    mouse = {"events": len(ms), "net": [dx, dy], "dx_pos": pos, "want_pos": want_pos,
             "absolute": len(ms) - len(rel_ms),
             "ok": bool(rel_ms) and dx == 0 and dy == 0 and pos == want_pos and len(rel_ms) == len(ms)}
    return {"ok": all(i["ok"] for i in items) and mouse["ok"] and stray == 0,
            "keys": items, "mouse": mouse, "stray_keys": stray, "device_events": len(events)}


def require_windows() -> None:
    if sys.platform != "win32":
        raise StickError("unsupported", "hid-check 只在 Windows 上能跑（用 Raw Input 收设备输入）")


if sys.platform == "win32":
    from ctypes import wintypes

    _u32 = ctypes.WinDLL("user32", use_last_error=True)
    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)

    LRESULT = ctypes.c_ssize_t
    WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

    WM_INPUT = 0x00FF
    WM_QUIT = 0x0012
    RID_INPUT = 0x10000003
    RIDI_DEVICENAME = 0x20000007
    RIDEV_REMOVE = 0x00000001
    RIDEV_INPUTSINK = 0x00000100
    RIM_TYPEMOUSE = 0
    RIM_TYPEKEYBOARD = 1
    RI_KEY_BREAK = 0x01
    MOUSE_MOVE_ABSOLUTE = 0x01
    HWND_MESSAGE = wintypes.HWND(-3)

    class WNDCLASSEXW(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.UINT), ("style", wintypes.UINT), ("lpfnWndProc", WNDPROC),
                    ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int),
                    ("hInstance", wintypes.HINSTANCE), ("hIcon", wintypes.HICON), ("hCursor", wintypes.HANDLE),
                    ("hbrBackground", wintypes.HANDLE), ("lpszMenuName", wintypes.LPCWSTR),
                    ("lpszClassName", wintypes.LPCWSTR), ("hIconSm", wintypes.HICON)]

    class RAWINPUTDEVICE(ctypes.Structure):
        _fields_ = [("usUsagePage", wintypes.USHORT), ("usUsage", wintypes.USHORT),
                    ("dwFlags", wintypes.DWORD), ("hwndTarget", wintypes.HWND)]

    class RAWINPUTHEADER(ctypes.Structure):
        _fields_ = [("dwType", wintypes.DWORD), ("dwSize", wintypes.DWORD),
                    ("hDevice", wintypes.HANDLE), ("wParam", wintypes.WPARAM)]

    class _BTN(ctypes.Structure):
        _fields_ = [("usButtonFlags", wintypes.USHORT), ("usButtonData", wintypes.USHORT)]

    class _BTNU(ctypes.Union):
        _anonymous_ = ("s",)
        _fields_ = [("ulButtons", wintypes.ULONG), ("s", _BTN)]

    class RAWMOUSE(ctypes.Structure):
        _anonymous_ = ("u",)
        _fields_ = [("usFlags", wintypes.USHORT), ("u", _BTNU), ("ulRawButtons", wintypes.ULONG),
                    ("lLastX", wintypes.LONG), ("lLastY", wintypes.LONG), ("ulExtraInformation", wintypes.ULONG)]

    class RAWKEYBOARD(ctypes.Structure):
        _fields_ = [("MakeCode", wintypes.USHORT), ("Flags", wintypes.USHORT), ("Reserved", wintypes.USHORT),
                    ("VKey", wintypes.USHORT), ("Message", wintypes.UINT), ("ExtraInformation", wintypes.ULONG)]

    class _DATA(ctypes.Union):
        _fields_ = [("mouse", RAWMOUSE), ("keyboard", RAWKEYBOARD)]

    class RAWINPUT(ctypes.Structure):
        _fields_ = [("header", RAWINPUTHEADER), ("data", _DATA)]

    def _sig(fn, args, res):
        fn.argtypes = args
        fn.restype = res
        return fn

    _GetModuleHandleW = _sig(_k32.GetModuleHandleW, [wintypes.LPCWSTR], wintypes.HMODULE)
    _GetCurrentThreadId = _sig(_k32.GetCurrentThreadId, [], wintypes.DWORD)
    _RegisterClassExW = _sig(_u32.RegisterClassExW, [ctypes.POINTER(WNDCLASSEXW)], wintypes.ATOM)
    _UnregisterClassW = _sig(_u32.UnregisterClassW, [wintypes.LPCWSTR, wintypes.HINSTANCE], wintypes.BOOL)
    _CreateWindowExW = _sig(_u32.CreateWindowExW,
                            [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                             ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                             wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID], wintypes.HWND)
    _DestroyWindow = _sig(_u32.DestroyWindow, [wintypes.HWND], wintypes.BOOL)
    _DefWindowProcW = _sig(_u32.DefWindowProcW,
                           [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM], LRESULT)
    _GetMessageW = _sig(_u32.GetMessageW, [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT,
                                           wintypes.UINT], wintypes.BOOL)
    _TranslateMessage = _sig(_u32.TranslateMessage, [ctypes.POINTER(wintypes.MSG)], wintypes.BOOL)
    _DispatchMessageW = _sig(_u32.DispatchMessageW, [ctypes.POINTER(wintypes.MSG)], LRESULT)
    _PostThreadMessageW = _sig(_u32.PostThreadMessageW,
                               [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM], wintypes.BOOL)
    _RegisterRawInputDevices = _sig(_u32.RegisterRawInputDevices,
                                    [ctypes.POINTER(RAWINPUTDEVICE), wintypes.UINT, wintypes.UINT], wintypes.BOOL)
    _GetRawInputData = _sig(_u32.GetRawInputData,
                            [wintypes.HANDLE, wintypes.UINT, wintypes.LPVOID, ctypes.POINTER(wintypes.UINT),
                             wintypes.UINT], wintypes.UINT)
    class RAWINPUTDEVICELIST(ctypes.Structure):
        _fields_ = [("hDevice", wintypes.HANDLE), ("dwType", wintypes.DWORD)]

    _GetRawInputDeviceList = _sig(_u32.GetRawInputDeviceList,
                                  [ctypes.c_void_p, ctypes.POINTER(wintypes.UINT), wintypes.UINT], wintypes.UINT)
    _GetRawInputDeviceInfoW = _sig(_u32.GetRawInputDeviceInfoW,
                                   [wintypes.HANDLE, wintypes.UINT, wintypes.LPVOID, ctypes.POINTER(wintypes.UINT)],
                                   wintypes.UINT)


def device_present(tag: str = DEVICE_TAG) -> Optional[bool]:
    """本机有没有插着键灵（Raw Input 设备列表里有名字含 VID_303A&PID_82F0 的键盘或鼠标）。
    非 Windows、或列不出设备时返回 None（不知道）。只看 VID / PID，同时插两台分不出是哪一台。"""
    if sys.platform != "win32":
        return None
    try:
        n = wintypes.UINT(0)
        size = ctypes.sizeof(RAWINPUTDEVICELIST)
        if _GetRawInputDeviceList(None, ctypes.byref(n), size) == 0xFFFFFFFF:
            return None
        arr = (RAWINPUTDEVICELIST * max(n.value, 1))()
        got = _GetRawInputDeviceList(arr, ctypes.byref(n), size)
        if got == 0xFFFFFFFF:
            return None
        want = tag.upper()
        for d in arr[:got]:
            if d.dwType not in (RIM_TYPEMOUSE, RIM_TYPEKEYBOARD):
                continue
            k = wintypes.UINT(0)
            _GetRawInputDeviceInfoW(d.hDevice, RIDI_DEVICENAME, None, ctypes.byref(k))
            buf = ctypes.create_unicode_buffer(k.value + 1)
            if _GetRawInputDeviceInfoW(d.hDevice, RIDI_DEVICENAME, buf, ctypes.byref(k)) in (0, 0xFFFFFFFF):
                continue
            if want in buf.value.upper():
                return True
        return False
    except Exception:  # noqa: BLE001  列不出就当不知道
        return None


class Listener:
    """with Listener() as lis: …；lis.events 是本设备的输入，lis.other 是别的设备的输入条数。"""

    def __init__(self, tag: str = DEVICE_TAG):
        self.tag = tag.upper()
        self.events: list[dict] = []
        self.other = 0
        self.devices: set[str] = set()
        self._names: dict[int, str] = {}
        self._lock = threading.Lock()
        self._ready = threading.Event()
        self._err: Optional[BaseException] = None
        self._tid: Optional[int] = None
        self._thread: Optional[threading.Thread] = None
        self._proc = None

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, *a):
        self.stop()

    def start(self, timeout: float = 3.0) -> None:
        require_windows()
        self._thread = threading.Thread(target=self._run, name="stick-rawinput", daemon=True)
        self._thread.start()
        if not self._ready.wait(timeout):
            raise StickError("rawinput_failed", "Raw Input 监听线程没有就绪")
        if self._err:
            raise StickError("rawinput_failed", f"注册 Raw Input 失败：{self._err}")

    def stop(self) -> None:
        if self._thread and self._thread.is_alive() and self._tid:
            _PostThreadMessageW(self._tid, WM_QUIT, 0, 0)
            self._thread.join(3.0)

    def snapshot(self) -> list[dict]:
        with self._lock:
            return list(self.events)

    # ---- 监听线程 ----
    def _run(self) -> None:
        cls = f"StickRawInput{id(self)}"
        hinst = _GetModuleHandleW(None)
        hwnd = None
        try:
            self._tid = _GetCurrentThreadId()
            self._proc = WNDPROC(self._wndproc)
            wc = WNDCLASSEXW()
            wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
            wc.lpfnWndProc = self._proc
            wc.hInstance = hinst
            wc.lpszClassName = cls
            if not _RegisterClassExW(ctypes.byref(wc)):
                raise ctypes.WinError(ctypes.get_last_error())
            hwnd = _CreateWindowExW(0, cls, "stick-rawinput", 0, 0, 0, 0, 0, HWND_MESSAGE, None, hinst, None)
            if not hwnd:
                raise ctypes.WinError(ctypes.get_last_error())
            devs = (RAWINPUTDEVICE * 2)(RAWINPUTDEVICE(1, 6, RIDEV_INPUTSINK, hwnd),   # 键盘
                                        RAWINPUTDEVICE(1, 2, RIDEV_INPUTSINK, hwnd))   # 鼠标
            if not _RegisterRawInputDevices(devs, 2, ctypes.sizeof(RAWINPUTDEVICE)):
                raise ctypes.WinError(ctypes.get_last_error())
        except BaseException as e:  # noqa: BLE001  交回主线程
            self._err = e
            self._ready.set()
            self._cleanup(hwnd, cls, hinst, registered=False)
            return
        self._ready.set()
        msg = wintypes.MSG()
        while _GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            _TranslateMessage(ctypes.byref(msg))
            _DispatchMessageW(ctypes.byref(msg))
        self._cleanup(hwnd, cls, hinst, registered=True)

    @staticmethod
    def _cleanup(hwnd, cls, hinst, registered: bool) -> None:
        if registered:
            devs = (RAWINPUTDEVICE * 2)(RAWINPUTDEVICE(1, 6, RIDEV_REMOVE, None),
                                        RAWINPUTDEVICE(1, 2, RIDEV_REMOVE, None))
            _RegisterRawInputDevices(devs, 2, ctypes.sizeof(RAWINPUTDEVICE))
        if hwnd:
            _DestroyWindow(hwnd)
        _UnregisterClassW(cls, hinst)

    def _wndproc(self, hwnd, msg, wparam, lparam):
        if msg == WM_INPUT:
            try:
                self._on_input(lparam)
            except Exception:  # noqa: BLE001  回调里不能抛
                pass
        return _DefWindowProcW(hwnd, msg, wparam, lparam)

    def _device_name(self, h) -> str:
        if not h:
            return ""
        if h in self._names:
            return self._names[h]
        n = wintypes.UINT(0)
        _GetRawInputDeviceInfoW(h, RIDI_DEVICENAME, None, ctypes.byref(n))
        buf = ctypes.create_unicode_buffer(n.value + 1)
        r = _GetRawInputDeviceInfoW(h, RIDI_DEVICENAME, buf, ctypes.byref(n))
        name = buf.value if r not in (0, 0xFFFFFFFF) else ""
        self._names[h] = name
        return name

    def _on_input(self, lparam) -> None:
        hsz = ctypes.sizeof(RAWINPUTHEADER)
        size = wintypes.UINT(0)
        _GetRawInputData(lparam, RID_INPUT, None, ctypes.byref(size), hsz)
        if not size.value:
            return
        buf = ctypes.create_string_buffer(max(size.value, ctypes.sizeof(RAWINPUT)))
        if _GetRawInputData(lparam, RID_INPUT, buf, ctypes.byref(size), hsz) in (0, 0xFFFFFFFF):
            return
        ri = ctypes.cast(buf, ctypes.POINTER(RAWINPUT)).contents
        name = self._device_name(ri.header.hDevice)
        if self.tag not in name.upper():
            with self._lock:
                self.other += 1
            return
        t = time.time()
        if ri.header.dwType == RIM_TYPEKEYBOARD:
            kb = ri.data.keyboard
            e = {"t": t, "kind": "key", "vkey": kb.VKey, "make": kb.MakeCode, "up": bool(kb.Flags & RI_KEY_BREAK)}
        elif ri.header.dwType == RIM_TYPEMOUSE:
            m = ri.data.mouse
            e = {"t": t, "kind": "mouse", "dx": m.lLastX, "dy": m.lLastY,
                 "abs": bool(m.usFlags & MOUSE_MOVE_ABSOLUTE), "buttons": m.usButtonFlags}
        else:
            return
        with self._lock:
            self.devices.add(name)
            self.events.append(e)
