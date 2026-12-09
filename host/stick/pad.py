"""手柄（USB 模式 xinput，docs/interfaces.md 第 8 节「XInput 模式」）：拼时间线记录、下发，Windows 上用 XInput 回读核对。

设备只当一个 XInput 手柄（与 Xbox 360 有线手柄兼容）时没有键盘鼠标；手柄只经时间线的 pad_* 记录发
（hidtl.pad_down / pad_up / pad_trigger / pad_stick），release_all 让手柄回中。下发走 ops.hid_play，要先解锁（stick hid-arm）。
"""
from __future__ import annotations

import ctypes
import sys
import time
from typing import Optional

from . import hidtl, ops
from .client import Client, StickError

HOLD_MS = 100           # press 默认按住多久
CHECK_SETTLE_S = 0.06   # 发完一步后等电脑那边更新 XInput 状态
CHECK_TIMEOUT_S = 1.0


def _require_xinput(c: Client) -> dict:
    st = c.hid()
    if st.get("usb") != "xinput":
        raise StickError("wrong_usb_mode", f"USB 模式是 {st.get('usb')}，不是 xinput：先 stick usb xinput（会重启）",
                         data={"hid": st})
    if not st.get("mounted"):
        raise StickError("not_mounted", "电脑没枚举这个手柄：确认 USB 插着", data={"hid": st})
    return st


def stick_value(v: float) -> int:
    """摇杆值：−1.0–1.0 按满量程换算（1.0 → 32767，−1.0 → −32768）；绝对值大于 1 的当成原始值（−32768–32767）。"""
    if isinstance(v, bool):
        raise ValueError("摇杆值不能是布尔")
    if -1.0 <= v <= 1.0 and (isinstance(v, float) or v in (-1, 0, 1)):
        return int(round(v * 32767)) if v >= 0 else int(round(v * 32768))
    iv = int(v)
    if iv != v or not hidtl.STICK_MIN <= iv <= hidtl.STICK_MAX:
        raise ValueError(f"摇杆值 {v} 要是 −1.0–1.0 或 {hidtl.STICK_MIN}–{hidtl.STICK_MAX} 的整数")
    return iv


def trigger_value(v: float) -> int:
    """扳机值：0.0–1.0 按满量程换算（1.0 → 255）；大于 1 的当成原始值（0–255）。"""
    if isinstance(v, bool):
        raise ValueError("扳机值不能是布尔")
    if 0 <= v <= 1.0 and (isinstance(v, float) or v in (0, 1)):
        return int(round(v * hidtl.TRIGGER_MAX))
    iv = int(v)
    if iv != v or not 0 <= iv <= hidtl.TRIGGER_MAX:
        raise ValueError(f"扳机值 {v} 要是 0.0–1.0 或 0–{hidtl.TRIGGER_MAX} 的整数")
    return iv


def press(button: str, hold_ms: int = HOLD_MS) -> list:
    return [hidtl.pad_down(button), hidtl.pad_up(button, dt=hold_ms)]


def build(action: str, args: list, hold_ms: Optional[int] = None) -> list:
    """命令行的动作 → 时间线记录。hold_ms 给了就在最后回到松开 / 回中（press 默认 HOLD_MS）。
    press <键> / down <键> / up <键> / trigger <lt|rt> <值> / stick <left|right> <x> <y> / neutral"""
    try:
        if action == "press" and len(args) == 1:
            return press(args[0], HOLD_MS if hold_ms is None else hold_ms)
        if action == "down" and len(args) == 1:
            return [hidtl.pad_down(args[0])]
        if action == "up" and len(args) == 1:
            return [hidtl.pad_up(args[0])]
        if action == "trigger" and len(args) == 2:
            recs = [hidtl.pad_trigger(args[0], trigger_value(float(args[1])))]
            return recs + ([hidtl.pad_trigger(args[0], 0, dt=hold_ms)] if hold_ms is not None else [])
        if action == "stick" and len(args) == 3:
            recs = hidtl.pad_stick(args[0], stick_value(float(args[1])), stick_value(float(args[2])))
            return recs + (hidtl.pad_stick(args[0], 0, 0, dt=hold_ms) if hold_ms is not None else [])
        if action == "neutral" and not args:
            return [hidtl.Rec(0, hidtl.OP_RELEASE_ALL)]
    except ValueError as e:
        raise StickError("bad_action", str(e)) from None
    raise StickError("bad_args", "用法：press|down|up <键>，trigger <lt|rt> <值>，stick <left|right> <x> <y>，neutral；"
                                 f"键：{' '.join(hidtl.PAD_BUTTONS)}")


def play(c: Client, recs: list, tag: str = "pad") -> dict:
    """下发手柄记录并等执行完（ops.hid_play；不替用户解锁）。先查 USB 模式，免得发到 hid 模式被 409。"""
    _require_xinput(c)
    return ops.hid_play(c, recs, wait=True, tag=tag)


def state(c: Client) -> dict:
    """设备上的手柄状态（GET /v1/hid 的 pad）：按着的键、扳机、摇杆，以及电脑发来的震动与玩家灯。"""
    st = c.hid()
    if st.get("usb") != "xinput":
        raise StickError("wrong_usb_mode", f"USB 模式是 {st.get('usb')}，没有手柄", data={"hid": st})
    return {"ok": True, "mounted": st.get("mounted"), "armed": st.get("armed"), **(st.get("pad") or {})}


# ---- Windows：XInput 回读（xinput1_4.dll） ----

class _Gamepad(ctypes.Structure):
    _fields_ = [("wButtons", ctypes.c_ushort), ("bLeftTrigger", ctypes.c_ubyte), ("bRightTrigger", ctypes.c_ubyte),
                ("sThumbLX", ctypes.c_short), ("sThumbLY", ctypes.c_short),
                ("sThumbRX", ctypes.c_short), ("sThumbRY", ctypes.c_short)]


class _State(ctypes.Structure):
    _fields_ = [("dwPacketNumber", ctypes.c_uint), ("Gamepad", _Gamepad)]


class XInput:
    """XInputGetState 的薄封装。guide 键 XInput 不报（只有未公开的序号 100 才有），核对时跳过。"""

    def __init__(self):
        if sys.platform != "win32":
            raise StickError("not_windows", "XInput 回读只在 Windows 上能用")
        dll = None
        for name in ("xinput1_4", "xinput1_3", "xinput9_1_0"):
            try:
                dll = ctypes.WinDLL(name)
                break
            except OSError:
                continue
        if dll is None:
            raise StickError("no_xinput", "找不到 XInput 动态库（xinput1_4.dll）")
        self._get = dll.XInputGetState
        self._get.argtypes = [ctypes.c_uint, ctypes.POINTER(_State)]
        self._get.restype = ctypes.c_uint

    def read(self, slot: int) -> Optional[dict]:
        s = _State()
        if self._get(slot, ctypes.byref(s)) != 0:   # ERROR_SUCCESS = 0；没接是 ERROR_DEVICE_NOT_CONNECTED
            return None
        g = s.Gamepad
        return {"buttons": g.wButtons, "lt": g.bLeftTrigger, "rt": g.bRightTrigger,
                "lx": g.sThumbLX, "ly": g.sThumbLY, "rx": g.sThumbRX, "ry": g.sThumbRY}

    def slots(self) -> dict:
        return {i: st for i in range(4) if (st := self.read(i)) is not None}


def _expect(button_bits: int = 0, **kw) -> dict:
    d = {"buttons": button_bits, "lt": 0, "rt": 0, "lx": 0, "ly": 0, "rx": 0, "ry": 0}
    d.update(kw)
    return d


# 核对步骤：(名字, 记录, 期望的 XInput 状态)；guide 跳过（XInput 不报）
def check_steps() -> list:
    steps = []
    for name, bit in hidtl.PAD_BUTTONS.items():
        if name == "guide":
            continue
        steps.append((name, [hidtl.pad_down(name)], _expect(1 << bit)))
        steps.append((f"{name} 松开", [hidtl.pad_up(name)], _expect()))
    steps += [
        ("lt", [hidtl.pad_trigger("lt", 255)], _expect(lt=255)),
        ("rt", [hidtl.pad_trigger("lt", 0), hidtl.pad_trigger("rt", 128)], _expect(rt=128)),
        ("左摇杆", [hidtl.pad_trigger("rt", 0)] + hidtl.pad_stick("left", 32767, -32768), _expect(lx=32767, ly=-32768)),
        ("右摇杆", hidtl.pad_stick("left", 0, 0) + hidtl.pad_stick("right", -12345, 23456), _expect(rx=-12345, ry=23456)),
        ("回中", [hidtl.Rec(0, hidtl.OP_RELEASE_ALL)], _expect()),
    ]
    return steps


def _wait_state(xi: XInput, slot: int, want: dict, timeout: float) -> Optional[dict]:
    end = time.time() + timeout
    got = xi.read(slot)
    while got != want and time.time() < end:
        time.sleep(0.01)
        got = xi.read(slot)
    return got


def pad_check(c: Client, arm_seconds: int = 30) -> dict:
    """Windows：自己解锁 arm_seconds 秒，逐个按手柄键、压扳机、推摇杆，用 XInput 回读核对，最后回中、上锁。
    先按 a 找出是哪个 XInput 槽（0–3；电脑上还接着别的手柄也认得出）。"""
    xi = XInput()
    _require_xinput(c)
    c.hid_arm(arm_seconds)
    results, slot = [], None
    try:
        ops.hid_play(c, [hidtl.Rec(0, hidtl.OP_RELEASE_ALL)], wait=True, tag="padcheck")
        time.sleep(CHECK_SETTLE_S)
        before = xi.slots()
        ops.hid_play(c, [hidtl.pad_down("a")], wait=True, tag="padcheck")
        end = time.time() + CHECK_TIMEOUT_S
        while slot is None and time.time() < end:
            now = xi.slots()
            hits = [i for i, st in now.items() if st["buttons"] == 0x1000 and before.get(i, {}).get("buttons") != 0x1000]
            if len(hits) == 1:
                slot = hits[0]
            else:
                time.sleep(0.02)
        if slot is None:
            raise StickError("no_xinput_pad", "XInput 里没找到这个手柄：确认设备插在这台电脑上、设备管理器里认成了 Xbox 360 手柄",
                             data={"slots": xi.slots()})
        ops.hid_play(c, [hidtl.pad_up("a")], wait=True, tag="padcheck")
        _wait_state(xi, slot, _expect(), CHECK_TIMEOUT_S)
        for name, recs, want in check_steps():
            ops.hid_play(c, recs, wait=True, tag="padcheck")
            got = _wait_state(xi, slot, want, CHECK_TIMEOUT_S)
            results.append({"step": name, "ok": got == want, **({} if got == want else {"want": want, "got": got})})
    finally:
        try:
            ops.hid_play(c, [hidtl.Rec(0, hidtl.OP_RELEASE_ALL)], wait=True, tag="padcheck")
        except StickError:
            pass
        lock = ops._quiet_lock(c)
    ok = bool(results) and all(r["ok"] for r in results)
    res = {"ok": ok, "slot": slot, "steps": results, "passed": sum(r["ok"] for r in results), "total": len(results),
           "locked": lock is not None}
    if not ok:
        res.update(error="mismatch", message="XInput 读回的状态与发出的对不上")
    return res
