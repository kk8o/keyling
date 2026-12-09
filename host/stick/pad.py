"""手柄（USB 模式 xinput，docs/interfaces.md 第 8 节「XInput 模式」）：拼时间线记录、下发，Windows 上用 XInput 回读核对。

设备只当一个 XInput 手柄（与 Xbox 360 有线手柄兼容）时没有键盘鼠标；手柄只经时间线的手柄记录发：
pad_down / pad_up / pad_trigger / pad_stick 是「跳到并保持」，pad_seg + pad_data 是片段（过渡、振荡），
release_all 让手柄回中。记录只改设备上手柄引擎的状态，报告由引擎在电脑每次来取时求值后交出（docs/pad-actions.md）。
下发走 ops.hid_play，要先解锁（stick hid-arm）。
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
        if action == "circle" and len(args) in (3, 4):   # circle <left|right> <圈数> <毫秒> [半径 0–1]
            a = {"circle": args[0], "turns": float(args[1]), "dur": float(args[2])}
            if len(args) == 4:
                a["r"] = float(args[3])
            return hidtl.from_pad_actions([a])
        if action == "mash" and len(args) == 3:          # mash <键> <每秒几次> <毫秒>
            return hidtl.from_pad_actions([{"mash": args[0], "hz": float(args[1]), "dur": float(args[2])}])
    except ValueError as e:
        raise StickError("bad_action", str(e)) from None
    raise StickError("bad_args", "用法：press|down|up <键>，trigger <lt|rt> <值>，stick <left|right> <x> <y>，neutral，"
                                 "circle <left|right> <圈数> <毫秒> [半径]，mash <键> <每秒几次> <毫秒>；"
                                 f"键：{' '.join(hidtl.PAD_BUTTONS)}")


SEG_POLL_S = 0.05       # 等片段做完时多久查一次
SEG_RENEW_S = 30        # 等的时候租约剩不到 10 秒就续这么久


def wait_segs(c: Client, timeout_s: float) -> dict:
    """等设备上会自己结束的片段（过渡、有时长的振荡）都做完：记录执行完只说明片段开始了。
    返回最后一次 GET /v1/hid。"一直做下去"的片段不等。期间被急停 / 租约到期抛错。"""
    end = time.monotonic() + timeout_s
    while True:
        st = c.hid()
        segs = [s for s in ((st.get("pad") or {}).get("segs") or []) if s.get("left_ms") is not None]
        if not segs:
            return st
        if not st.get("armed"):
            why = (st.get("stopped") or {}).get("why")
            raise StickError("hid_stopped" if why not in ("lease", "idle") else "hid_lease_expired",
                             f"片段还没做完设备就停了（{why}）", data={"hid": st})
        if time.monotonic() >= end:
            raise StickError("timeout", f"等了 {timeout_s:.1f} 秒片段还没做完：{segs}", data={"hid": st})
        if st.get("armed_left_s", 0) < 10:
            c.hid_arm(SEG_RENEW_S)
        time.sleep(min(SEG_POLL_S, max(0.005, min(s["left_ms"] for s in segs) / 1000)))


def play(c: Client, recs: list, tag: str = "pad", replace=None) -> dict:
    """下发手柄记录并等执行完、等片段做完（不替用户解锁）。先查 USB 模式，免得发到 hid 模式被 409。
    replace：True 替换（设备扔掉排着的、正在变化的片段停在当前值，这一批从现在开始），"keep" 正在变化的接着跑。"""
    _require_xinput(c)
    if replace:
        if len(recs) > hidtl.MAX_RECORDS:
            raise StickError("too_large", f"替换的一批最多 {hidtl.MAX_RECORDS} 条记录，这批有 {len(recs)} 条")
        t0 = time.monotonic()
        r = c.hid_timeline(hidtl.encode(recs), tag=tag, replace=replace)
        seq, plan = r.get("seq"), sum(x.dt for x in recs) / 1000
        time.sleep(max(0.0, plan - (time.monotonic() - t0)))
        res = {"ok": True, "seq": seq, "records": len(recs), "replace": "keep" if replace == "keep" else True,
               "hid": ops.hid_wait(c, seq, time.monotonic(), deadline=time.monotonic() + 10)}
    else:
        res = ops.hid_play(c, recs, wait=True, tag=tag)
    res["hid"] = wait_segs(c, hidtl.PAD_DUR_MAX_MS / 1000 + 5)
    return res


# ---- 「一直做下去」的持有（docs/pad-actions.md 第 6.3 节） ----
# 设备的安全规则不放松：租约到期，或按着键 / 推着摇杆 30 秒没有新的入队与续期，就全部回中。所以以 "until" 结束的动作
# 要有常驻的进程替它续租约；续租有上限 hold_max：这么久没有新的发送就停止续租、上锁回中（模型忘了收尾，最多再跑这么久）。
HOLD_MAX_S = 60         # 省略时最长保持多久
HOLD_MAX_LIMIT_S = 600
HOLD_RENEW_S = 20       # 每次续这么久，剩一半时再续
_holders: dict = {}


class _Holder:
    def __init__(self, c: Client, hold_max: float) -> None:
        import threading

        self.c, self.stop = c, threading.Event()
        self.deadline = time.monotonic() + hold_max
        self.thread = threading.Thread(target=self._run, daemon=True, name="pad-hold")

    def _run(self) -> None:
        while not self.stop.wait(HOLD_RENEW_S / 2):
            if time.monotonic() >= self.deadline:
                break
            try:
                if not self.c.hid().get("armed"):   # 已经上锁了（急停、别人收尾、租约到期）：不再续，免得停下之后又被解锁
                    _holders.pop(self.c.url, None)
                    return
                self.c.hid_arm(max(1, int(HOLD_RENEW_S)))
            except StickError:
                return                    # 设备没了：不用管了
        else:
            return                        # 被 release 叫停：别的发送接手了
        ops._quiet_lock(self.c)           # 到了最长保持：上锁回中
        _holders.pop(self.c.url, None)


def hold(c: Client, hold_max: float = HOLD_MAX_S) -> None:
    """替一个以 "until" 结束的动作续租约，最长 hold_max 秒；再次调用就是重新计时。"""
    if not 1 <= hold_max <= HOLD_MAX_LIMIT_S:
        raise StickError("bad_args", f"hold_max 要在 1–{HOLD_MAX_LIMIT_S} 秒")
    release(c)
    c.hid_arm(max(1, int(HOLD_RENEW_S)))
    h = _holders[c.url] = _Holder(c, hold_max)
    h.thread.start()


def release(c: Client) -> bool:
    """不再替它续租约（不上锁、不回中）。返回原来有没有在持有。"""
    h = _holders.pop(c.url, None)
    if h is None:
        return False
    h.stop.set()
    return True


def holding(c: Client) -> Optional[float]:
    """还会持有多少秒；没在持有返回 None。"""
    h = _holders.get(c.url)
    return None if h is None else max(0.0, h.deadline - time.monotonic())


def send(c: Client, actions, tag: str = "pad", replace=None, fps: int = 60, deadzone: str = "none",
         hold_max: float = HOLD_MAX_S, dry_run: bool = False) -> dict:
    """手柄动作（JSON，hidtl.from_pad_actions 的写法）→ 时间线，下发并等做完。要先解锁（不会自动解锁）。
    以 "until"（一直做下去）结束的动作不等它，改为替它续租约，最长 hold_max 秒（期间每次再 send 重新计时）；
    它做到被替换、回中、上锁或到了最长保持为止。dry_run 只算不发：时长、记录数、每条通道做什么。"""
    try:
        recs = hidtl.from_pad_actions(actions, fps=fps, deadzone=deadzone)
        plan = hidtl.pad_plan(actions, fps=fps, deadzone=deadzone)
    except ValueError as e:
        raise StickError("bad_action", str(e)) from None
    if not recs and not plan["until"]:
        raise StickError("bad_action", "动作列表是空的")
    if dry_run:
        return {"ok": True, "dry_run": True, "actions": len(actions), **plan}
    if plan["until"] and not 1 <= hold_max <= HOLD_MAX_LIMIT_S:
        raise StickError("bad_args", f"hold_max 要在 1–{HOLD_MAX_LIMIT_S} 秒")
    r = play(c, recs, tag=tag, replace=replace) if recs else {"ok": True, "hid": c.hid()}
    r.update(actions=len(actions), ms=plan["ms"], until=plan["until"])
    if plan["until"]:
        hold(c, hold_max)
        r["hold_s"] = hold_max
    elif replace is True:                 # 换掉了：原来一直做的已经停在当前值，不用再替它续
        release(c)
    elif c.url in _holders:               # 排在后面 / keep：原来的还在做，重新计时
        left = _holders[c.url].deadline - time.monotonic()
        hold(c, max(1.0, min(HOLD_MAX_LIMIT_S, max(left, hold_max))))
        r["hold_s"] = round(holding(c) or 0, 1)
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


# ---- 引擎验收与延迟（docs/pad-actions.md 第 13 节第一步「引擎验证」；Windows，XInput 回读） ----

def capture(xi: "XInput", slot: int, seconds: float, out: Optional[list] = None, stop=None) -> list:
    """紧读 XInput seconds 秒（或到 stop 置位）：每份新报告（包号变了）记 (时刻 ns, (buttons, lt, rt, lx, ly, rx, ry))。
    第一项是开始时的状态。out 给了就边读边往里放（别的线程可以看）。"""
    s = _State()
    ref = ctypes.byref(s)
    get = xi._get
    end = time.perf_counter_ns() + int(seconds * 1e9)
    last = None
    out = [] if out is None else out
    while True:
        now = time.perf_counter_ns()
        if now >= end or (stop is not None and stop.is_set()):
            break
        if get(slot, ref) == 0:
            pn = s.dwPacketNumber
            if pn != last:
                g = s.Gamepad
                out.append((now, (g.wButtons, g.bLeftTrigger, g.bRightTrigger,
                                  g.sThumbLX, g.sThumbLY, g.sThumbRX, g.sThumbRY)))
                last = pn
    return out


def _during(xi: "XInput", slot: int, seconds: float, fn) -> tuple[list, int]:
    """一边紧读 XInput 一边做 fn()；返回（读到的报告, fn 开始的时刻 ns）。"""
    import threading

    box: list = []
    th = threading.Thread(target=capture, args=(xi, slot, seconds, box))
    th.start()
    time.sleep(0.03)
    t0 = time.perf_counter_ns()
    fn()
    th.join()
    return box, t0


def _raw(c: Client, recs: list, replace=None) -> dict:
    return c.hid_timeline(hidtl.encode(recs), tag="padeng", replace=replace)


def _neutral(c: Client, xi: "XInput", slot: int) -> None:
    _raw(c, [hidtl.Rec(0, hidtl.OP_RELEASE_ALL)], replace=True)
    _wait_state(xi, slot, _expect(), 0.5)


def engine_check(c: Client, rounds: int = 100, ramp_s: float = 5.0) -> dict:
    """引擎验收（实机，Windows）：自己解锁，做完回中、上锁。
    same_report  同一时刻的两摇杆 + 扳机 + 按钮在同一份报告里变（rounds 次，中间不许出现只变了一部分的报告）
    edge         同一时刻按下又松开，电脑要看得到这一下
    slow_ramp    ramp_s 秒慢速过渡：单调、到终点、中间不断流
    osc_rate     转圈时的上报频率
    replace      替换：不回中，正在转的圈停在当时的位置；replace=keep 时接着转"""
    xi = XInput()
    _require_xinput(c)
    c.hid_arm(120)
    results: list = []
    slot = None

    def add(name: str, ok: bool, **kw) -> None:
        results.append({"name": name, "ok": bool(ok), **kw})

    try:
        slot = find_slot(c, xi)
        # 1. 同一份报告
        full = (0x1000, 0, 200, 20000, -15000, -9000, 12000)
        batch = (hidtl.pad_stick("left", 20000, -15000) + hidtl.pad_stick("right", -9000, 12000)
                 + [hidtl.pad_trigger("rt", 200), hidtl.pad_down("a")])
        # 窗口里什么都没变 = 这一批来得晚（Wi-Fi 尖峰，12-09 实测约 1–2%）：接着再读一会儿。晚不是「只变了一部分」，另记 late
        zero = (0, 0, 0, 0, 0, 0, 0)

        def watch(window: float, recs: list) -> tuple[list, bool]:
            cap, _t0 = _during(xi, slot, window, lambda: _raw(c, recs))
            states = [st for _t, st in cap]
            if any(st != zero for st in states):
                return states, False
            return states + [st for _t, st in capture(xi, slot, 0.6)], True

        good, partial, late = 0, [], 0
        for _ in range(rounds):
            _neutral(c, xi, slot)
            states, was_late = watch(0.12, batch)
            late += was_late
            changed = [st for st in states if st != zero]
            if changed and all(st == full for st in changed):
                good += 1
            elif len(partial) < 3:
                partial.append(states[:6])
        add("same_report", good == rounds, good=good, rounds=rounds, late=late, partial=partial)
        # 2. 不丢边
        # 这一下只有一份报告（约 1 毫秒）；来得晚的那一轮要换一次读取才接得上，中间可能正好漏掉——晚的不算、重做（最多多做 10 轮）
        seen, late, done = 0, 0, 0
        while done < 20 and done + late < 30:
            _neutral(c, xi, slot)
            states, was_late = watch(0.1, [hidtl.pad_down("x"), hidtl.pad_up("x")])
            if was_late:
                late += 1
                continue
            done += 1
            b = [st[0] for st in states]
            seen += 0x4000 in b and b[-1] == 0
        add("edge", done == 20 and seen == 20, seen=seen, rounds=done, late=late)
        # 3. 慢速过渡
        _neutral(c, xi, slot)
        ms = int(ramp_s * 1000)
        cap, t0 = _during(xi, slot, ramp_s + 0.6, lambda: _raw(c, hidtl.pad_ramp("left", (32767, 0), ms)))
        lx = [(t, st[3]) for t, st in cap if t >= t0]
        mono = all(b[1] >= a[1] for a, b in zip(lx, lx[1:]))
        moving = [t for t, v in lx if 0 < v < 32767]
        gaps = [(b - a) / 1e6 for a, b in zip(moving, moving[1:])]
        add("slow_ramp", bool(lx) and mono and lx[-1][1] == 32767 and len(moving) > ms * 0.5 and max(gaps, default=99) < 20,
            reports=len(moving), last=lx[-1][1] if lx else None, monotonic=mono,
            max_gap_ms=round(max(gaps), 2) if gaps else None, ramp_ms=ms)
        # 4. 转圈时的上报频率
        _neutral(c, xi, slot)
        circle = hidtl.from_pad_actions([{"circle": "right", "turns": 6, "dur": 3000}])
        cap, t0 = _during(xi, slot, 3.3, lambda: _raw(c, circle))
        stamps = [t for t, st in cap if st[5] or st[6]]
        rs = rate_stats(stamps, 0, 3.0)
        add("osc_rate", (rs.get("hz") or 0) >= 900, **{k: rs.get(k) for k in ("hz", "p50_ms", "p95_ms", "max_ms", "reports")})
        # 5. 替换
        for keep in (False, True):
            _neutral(c, xi, slot)
            circle = hidtl.from_pad_actions([{"circle": "right", "turns": 4, "dur": 4000}])
            tap = [hidtl.pad_down("a"), hidtl.pad_up("a", dt=67)]

            def go():
                _raw(c, circle)
                time.sleep(1.0)
                _raw(c, tap, replace="keep" if keep else True)

            cap, t0 = _during(xi, slot, 2.2, go)
            press = next((i for i, (_t, st) in enumerate(cap) if st[0] & 0x1000), None)
            after = [st for _t, st in cap[press:]] if press is not None else []
            sticks = {(st[5], st[6]) for st in after}
            centered = any(st[5] == 0 and st[6] == 0 for st in after)
            if keep:
                add("replace_keep", press is not None and len(sticks) > 100 and not centered,
                    pressed=press is not None, distinct_after=len(sticks))
            else:
                add("replace", press is not None and len(sticks) == 1 and not centered,
                    pressed=press is not None, distinct_after=len(sticks), frozen_at=list(sticks)[:1])
    finally:
        try:
            _raw(c, [hidtl.Rec(0, hidtl.OP_RELEASE_ALL)], replace=True)
        except StickError:
            pass
        locked = ops._quiet_lock(c) is not None
    return {"ok": all(r["ok"] for r in results), "slot": slot, "results": results, "locked": locked}


def pad_latency(c: Client, count: int = 40, gap_ms: int = 50) -> dict:
    """命令发出 → 电脑读到，多久（Windows）。同一台电脑既发命令又紧读 XInput，一个时钟，不用对时。
    每次把右摇杆 X 在 0 与 4000 之间换一下（在死区里，游戏不会当成输入），记两段：
    reply 发出 → 设备回复；seen 发出 → XInput 读到新状态。自己解锁，做完回中、上锁。"""
    import threading

    if not 5 <= count <= 500:
        raise StickError("bad_args", "count 要在 5–500")
    xi = XInput()
    _require_xinput(c)
    c.hid_arm(max(30, int(2 * count * (gap_ms + 60) / 1000) + 20))
    reply, seen, missed = [], [], 0
    try:
        slot = find_slot(c, xi)
        _neutral(c, xi, slot)
        # 先单独量「发出 → 设备回复」：紧读 XInput 的线程会和主线程抢解释器，掺在一起量回复会偏大
        for i in range(count):
            data = hidtl.encode(hidtl.pad_stick("right", 4000 if i % 2 == 0 else 0, 0))
            t0 = time.perf_counter_ns()
            c.hid_timeline(data, tag="padlat")
            reply.append((time.perf_counter_ns() - t0) / 1e6)
            time.sleep(gap_ms / 1000)
        _neutral(c, xi, slot)
        box: list = []
        stop = threading.Event()
        th = threading.Thread(target=capture, args=(xi, slot, 3600, box, stop))
        th.start()
        try:
            time.sleep(0.05)
            for i in range(count):
                v = 4000 if i % 2 == 0 else 0
                data = hidtl.encode(hidtl.pad_stick("right", v, 0))
                mark = len(box)
                t0 = time.perf_counter_ns()
                c.hid_timeline(data, tag="padlat")
                end = t0 + int(0.5e9)
                hit = None
                while hit is None and time.perf_counter_ns() < end:
                    hit = next((t for t, st in box[mark:] if st[5] == v), None)
                    if hit is None:
                        time.sleep(0.001)
                if hit is None:
                    missed += 1
                else:
                    seen.append((hit - t0) / 1e6)
                time.sleep(gap_ms / 1000)
        finally:
            stop.set()
            th.join()
    finally:
        try:
            _raw(c, [hidtl.Rec(0, hidtl.OP_RELEASE_ALL)], replace=True)
        except StickError:
            pass
        locked = ops._quiet_lock(c) is not None

    def stats(xs: list) -> Optional[dict]:
        if not xs:
            return None
        srt = sorted(xs)
        pick = lambda q: srt[min(len(srt) - 1, int(q * len(srt)))]   # noqa: E731
        r2 = lambda x: round(x, 2)   # noqa: E731
        return {"n": len(xs), "min_ms": r2(srt[0]), "p50_ms": r2(pick(0.5)), "p95_ms": r2(pick(0.95)),
                "p99_ms": r2(pick(0.99)), "max_ms": r2(srt[-1]), "p50_frames": r2(pick(0.5) * 60 / 1000),
                "p95_frames": r2(pick(0.95) * 60 / 1000)}

    return {"ok": missed == 0 and bool(seen), "count": count, "missed": missed, "reply": stats(reply),
            "seen": stats(seen), "locked": locked}
