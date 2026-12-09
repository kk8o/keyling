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


def send(c: Client, actions, tag: str = "pad") -> dict:
    """手柄动作（JSON，hidtl.from_pad_actions 的写法）→ 时间线，下发并等执行完。要先解锁（不会自动解锁）。"""
    try:
        recs = hidtl.from_pad_actions(actions)
    except ValueError as e:
        raise StickError("bad_action", str(e)) from None
    if not recs:
        raise StickError("bad_action", "动作列表是空的")
    r = play(c, recs, tag=tag)
    r["actions"] = len(actions)
    return r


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


def find_slot(c: Client, xi: "XInput", timeout: float = CHECK_TIMEOUT_S) -> int:
    """按一下 a 认出设备在哪个 XInput 槽（电脑上还接着别的手柄也认得出），松开后返回槽号。要先解锁。"""
    ops.hid_play(c, [hidtl.Rec(0, hidtl.OP_RELEASE_ALL)], wait=True, tag="padslot")
    time.sleep(CHECK_SETTLE_S)
    before = xi.slots()
    ops.hid_play(c, [hidtl.pad_down("a")], wait=True, tag="padslot")
    end, slot = time.time() + timeout, None
    while slot is None and time.time() < end:
        hits = [i for i, st in xi.slots().items()
                if st["buttons"] == 0x1000 and before.get(i, {}).get("buttons") != 0x1000]
        if len(hits) == 1:
            slot = hits[0]
        else:
            time.sleep(0.02)
    ops.hid_play(c, [hidtl.pad_up("a")], wait=True, tag="padslot")
    if slot is None:
        raise StickError("no_xinput_pad", "XInput 里没找到这个手柄：确认设备插在这台电脑上、设备管理器里认成了 Xbox 360 手柄",
                         data={"slots": xi.slots()})
    return slot


# ---- 轮询率（参考 XInputTest 的测法，自写：GPL 代码不进本仓库） ----
# 紧循环读 XInputGetState，包号（dwPacketNumber）变了就是一份新报告，记下它第一次被读到的时刻；
# 相邻两份的间隔 → 更新率（Hz = 1000 / 平均间隔）、最小 / 最大 / 分位、抖动（标准差）与「卡顿」（离群的长间隔）。
# 手柄只有状态变了才出新报告，所以要有东西一直在改它：
#   usb      设备轮询探针（POST /v1/hid/pad_probe）：电脑每取走一份就换一个值 → 量的是 USB 轮询率（端点 1 毫秒，名义 1000 Hz）
#   timeline 时间线每 interval 毫秒推一次摇杆（下限 4 毫秒）→ 量的是经时间线控制时游戏看到的更新率（名义 250 Hz）
#   passive  不驱动，只听（人自己摇手柄；也能量别的 XInput 手柄，给 slot）
RATE_MODES = ("usb", "timeline", "passive")
RATE_MIN_MS = 0.5        # 比这短的间隔不算（同 XInputTest 1.2：读到同一帧里的两次更新）
OUTLIER_K = 3.0          # 比中位数长这么多倍的间隔算一次「卡顿」


def poll_reports(xi: "XInput", slot: int, seconds: float) -> tuple[list[int], int]:
    """读 seconds 秒：返回每份新报告第一次读到的时刻（纳秒，perf_counter_ns）与读了多少次。"""
    s = _State()
    ref = ctypes.byref(s)
    get = xi._get
    end = time.perf_counter_ns() + int(seconds * 1e9)
    last, stamps, polls = None, [], 0
    while True:
        now = time.perf_counter_ns()
        if now >= end:
            break
        if get(slot, ref) == 0:
            pn = s.dwPacketNumber
            if pn != last:
                if last is not None:
                    stamps.append(now)
                last = pn
        polls += 1
    return stamps, polls


def rate_stats(stamps: list[int], polls: int, seconds: float) -> dict:
    """新报告时刻 → 更新率统计（毫秒、Hz）。样本不够时 hz 为 None。"""
    iv = [(b - a) / 1e6 for a, b in zip(stamps, stamps[1:])]
    short = sum(1 for x in iv if x < RATE_MIN_MS)
    iv = [x for x in iv if x >= RATE_MIN_MS]
    out = {"reports": len(stamps), "intervals": len(iv), "filtered_short": short,
           "poll_hz": round(polls / seconds) if seconds else 0}
    if len(iv) < 2:
        return {**out, "hz": None}
    srt = sorted(iv)
    pick = lambda q: srt[min(len(srt) - 1, int(q * len(srt)))]   # noqa: E731
    mean = sum(iv) / len(iv)
    med = pick(0.5)
    jitter = (sum((x - mean) ** 2 for x in iv) / len(iv)) ** 0.5
    outl = [x for x in iv if x > OUTLIER_K * med]
    r3 = lambda x: round(x, 3)   # noqa: E731
    return {**out, "hz": round(1000 / mean, 1), "avg_ms": r3(mean), "min_ms": r3(srt[0]), "max_ms": r3(srt[-1]),
            "p50_ms": r3(med), "p95_ms": r3(pick(0.95)), "p99_ms": r3(pick(0.99)), "jitter_ms": r3(jitter),
            "outliers": len(outl), "worst_outlier_ms": r3(max(outl)) if outl else None}


def _sweep(seconds: float, interval_ms: int) -> list:
    """时间线：每 interval_ms 毫秒把左摇杆 X 换一个值（PAD_STICK_X + PAD_STICK 一帧），共 seconds 秒。"""
    n = max(2, int(seconds * 1000 / interval_ms))
    recs = []
    for i in range(n):
        v = (i * 997) % 60000 - 30000
        recs += hidtl.pad_stick("left", v, 0, dt=interval_ms if i else 0)
    return recs


def pad_rate(c: Client, mode: str = "usb", seconds: float = 5.0, interval_ms: int = hidtl.FRAME_MIN_MS,
             slot: Optional[int] = None) -> dict:
    """手柄轮询率 / 更新率（Windows）。usb、timeline 要设备在 xinput 模式且插在本机：自己解锁、测完回中上锁；
    passive 只读，不碰设备，slot 不给就读第一个接着的手柄。"""
    import threading

    if mode not in RATE_MODES:
        raise StickError("bad_args", f"mode 只认 {' / '.join(RATE_MODES)}")
    if not 1 <= seconds <= 9.5:
        raise StickError("bad_args", "seconds 要在 1–9.5 秒（探针一次最长 10 秒）")
    if interval_ms < hidtl.FRAME_MIN_MS or interval_ms > 1000:
        raise StickError("bad_args", f"interval_ms 要在 {hidtl.FRAME_MIN_MS}–1000（设备时间线帧间隔下限 {hidtl.FRAME_MIN_MS} 毫秒）")
    xi = XInput()
    res: dict = {"ok": True, "mode": mode, "seconds": seconds}
    if mode == "passive":
        if slot is None:
            slots = list(xi.slots())
            if not slots:
                raise StickError("no_xinput_pad", "没有接着的 XInput 手柄")
            slot = slots[0]
        stamps, polls = poll_reports(xi, slot, seconds)
        res.update(slot=slot, **rate_stats(stamps, polls, seconds))
        if res["hz"] is None:   # 手柄状态没变就没有新报告：旁听要有人一直摇着
            res.update(ok=False, error="no_reports", message="旁听期间手柄状态几乎没变：passive 只听，要有人一直摇摇杆")
        return res

    _require_xinput(c)
    c.hid_arm(int(seconds) + 20)
    try:
        slot = find_slot(c, xi) if slot is None else slot
        box: dict = {}
        th = threading.Thread(target=lambda: box.update(zip(("stamps", "polls"), poll_reports(xi, slot, seconds))))
        th.start()
        time.sleep(0.05)
        if mode == "usb":
            c.pad_probe(int(seconds * 1000) + 100)
        else:
            ops.hid_play(c, _sweep(seconds, interval_ms), wait=True, tag="padrate")
        th.join()
        if mode == "usb":
            time.sleep(0.2)
            probe = (c.hid().get("pad") or {}).get("probe") or {}
            if probe.get("ms"):
                res["device"] = {"sent": probe.get("sent"), "ms": probe.get("ms"),
                                 "hz": round(probe["sent"] * 1000 / probe["ms"], 1)}
        else:
            res["interval_ms"] = interval_ms
            res["expected_hz"] = round(1000 / interval_ms, 1)
    finally:
        try:
            ops.hid_play(c, [hidtl.Rec(0, hidtl.OP_RELEASE_ALL)], wait=True, tag="padrate")
        except StickError:
            pass
        res["locked"] = ops._quiet_lock(c) is not None
    stats = rate_stats(box.get("stamps", []), box.get("polls", 0), seconds)
    res.update(slot=slot, **stats)
    if stats["hz"] is None:
        res.update(ok=False, error="no_reports", message="几乎没读到新报告：确认设备插在本机、在 xinput 模式")
    return res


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
