"""会话与执行（docs/sdk.md 第 4、6 节）。

with connect() as dev:  —— 建会话不解锁；执行计划时按需解锁，执行中出错或巡检不满足才急停（disarm）；
退出（正常、异常、Ctrl+C）一定收尾：只剩本会话在用设备时正常上锁（POST /v1/hid/lock：松开全部、上锁，不急停）。
解锁走共用租约（stick.hidshare，docs/hid-share.md）：执行时登记为持有者 stick-sdk、租约只延长不缩短；
收尾时还有别的程序（如无限工坊的本机扩展）登记在用，就只删自己的登记、不上锁，不把它按着的键松掉。
设备连接是惰性的：只编译（dry_run）、坏计划都不碰设备。
设备不在本机（device_local 为 False）时，用了 guard 或窗口 frame 的计划一律先报 not_local（查的是本机窗口，不是设备那台）。
按屏幕坐标的计划要设备的 USB 模式是 hid（键盘鼠标）；手柄模式（xinput）下报 wrong_usb_mode，手柄走 Session.pad（pad.py），
设备上的宏走 Session.macros（macros.py），切换模式用 Session.usb。

执行（Session.run）：
    0. 设备不在本机而计划用了 guard / 窗口 frame：报 not_local，什么都不做。
    1. 预编译（compile_plan，同步点假设到达目标）：先挡住坏计划、算规划时长与全部指向点、定下自动种子。
    2. guard 查一次（不满足什么都不发），按规划时长解锁。
    3. 驱动 iter_compile：Segment 一产出就上传（队列满才等，流水线）；Sync 等到已传的段执行完、读本机光标、send 回去。
    4. 所有等待都在 _Exec._wait 里：每 min(checkpoint_ms, 100) ms 一轮，按期巡检 guard（不满足立即急停）、
       约每 100 ms 查一次 GET /v1/hid（停下、租约续期、done_seq）。
"""
from __future__ import annotations

import logging
import math
import random
import string
import sys
import time
from typing import Callable, Optional

from stick import hidtl, ops
from stick import pad as hpad
from stick.client import Client, StickError
from stick.hidshare import HidShareError, SharedHid

from . import gainstore
from .compile import Caps, Compiled, Segment, Sync, compile_plan, iter_compile, step_one_based
from .macros import Macros
from .pad import Pad
from .plan import Plan, Robot, Style
from .pointing import GainModel
from .screen import Frame, Screen
from .verify import NO_DEVICE, Recorder

log = logging.getLogger(__name__)

ARM_MARGIN_S = 15     # 解锁时长 = 规划时长 + 这么多秒（执行中的续期规则同硬件层 stick.ops.Lease）
ARM_MAX_S = 600
HOLDER = "stick-sdk"  # 共用租约里的持有者名（stick hid-holds 看得到）
POLL_S = 0.1          # 执行中查 GET /v1/hid 的间隔
DONE_POLL_S = 0.02    # 过了规划结束时刻还没执行完，每隔这么久查一次
WAIT_GRACE_S = 10.0   # 规划结束后再等这么久还没执行完算超时
SYNC_SETTLE_S = 0.02  # 同步点：设备报执行完后再等这么久才读光标（等系统处理完最后一帧）
USB_WAIT_S = 40.0     # 切 USB 模式后等设备重新上线最多这么久
USB_MOUNT_S = 8.0     # 重新上线后再等电脑认到它（mounted）最多这么久
USB_POLL_S = 0.2


def new_run_id() -> str:
    """r_YYYYMMDD_HHMMSS_<4 位随机>。"""
    tail = "".join(random.choices(string.ascii_lowercase + string.digits, k=4))
    return time.strftime("r_%Y%m%d_%H%M%S_") + tail


NOT_LOCAL_MSG = ("设备没插在跑本程序的这台电脑上（插在另一台电脑上），而计划用了 {what}：guard 与 frame.window 查的是这台电脑的"
                 "窗口，不是设备那台电脑的，前台检查会在这里「通过」、按键却打进那台电脑的前台窗口，所以这份计划不执行。"
                 "改法：把设备插到跑 SDK 的这台电脑上，或在设备插着的那台电脑上运行 SDK；"
                 "或者去掉 guard 与窗口 frame，改用设备那台电脑主屏上的物理像素坐标（frame 可用 rect 形式），执行前自己确认那台电脑的前台窗口。")


NEED_HID_MSG = ('设备现在是手柄模式（USB 模式 xinput）：只当一个 XInput 手柄，没有键盘鼠标，按屏幕坐标的计划发不出去。'
                '先切回键盘鼠标：session.usb("hid")（设备会重启；命令行 stick usb hid，MCP 是 stick-mcp 的 stick_usb mode=hid）。'
                "手柄动作用 session.pad（MCP：stick-mcp 的 stick_pad_send）")


def local_only(plan: Plan) -> list[str]:
    """计划里只有设备插在本机时才有意义的部分：guard（查本机窗口）、窗口 frame（按本机窗口换算坐标）。
    返回用到的项（"guard"、"frame.window"）；rect 形式的 frame 只是坐标换算，不算。"""
    used = []
    if plan.guard:
        used.append("guard")
    f = plan.frame
    if (isinstance(f, dict) and "window" in f) or (isinstance(f, Frame) and f.source):
        used.append("frame.window")
    return used


def _seg_steps(seg: Segment) -> list[int]:
    """结果里段覆盖的步骤：[第一步, 最后一步]，从 1 起、含两端（Segment.steps 是从 0 起的 [起, 止)）。"""
    a, b = seg.steps
    return [a + 1, max(a + 1, b)]


def _fail(e: StickError, **extra) -> dict:
    """StickError → {"ok":false,"error","message",..}；硬件层附带的整份 hid 状态不往外带，只取 stopped。"""
    d = step_one_based(e).to_dict()
    hid = d.pop("hid", None)
    if isinstance(hid, dict) and "stopped" not in d:
        d["stopped"] = hid.get("stopped")
    for k, v in extra.items():
        d.setdefault(k, v)
    return d


class PlanFailed(StickError):
    """dev.plan(check=True)（默认）执行失败时抛出：code、message 同结果里的 error、message，完整结果在 .result。"""

    def __init__(self, result: dict):
        super().__init__(result.get("error") or "failed", result.get("message") or "", data=result)
        self.result = result


class PlanContext(Plan):
    """dev.plan(...) 返回的编排器：with 块正常结束时自动 run()，结果放在 .result。
    check=True（默认）时执行失败（ok 为 false，如 guard_failed、hid_stopped）抛 PlanFailed，免得失败被悄悄忽略；
    check=False 时只把结果放进 .result，由调用方看 ok。"""
    session: "Session" = None
    result: Optional[dict] = None
    check: bool = True

    def __enter__(self) -> "PlanContext":
        return self

    def __exit__(self, et, ev, tb) -> bool:     # 有异常就不执行、原样抛出
        if et is None:
            self.run()
        return False

    def run(self) -> dict:                       # = session.run(self)，check 时失败抛 PlanFailed
        self.result = self.session.run(self)
        if self.check and self.result.get("ok") is False:
            raise PlanFailed(self.result)
        return self.result

    def compile(self) -> Compiled:               # = session.compile(self)
        return self.session.compile(self)


class _GuardFailed(Exception):
    def __init__(self, why: str):
        super().__init__(why)
        self.why = why


class _Exec:
    """一次执行的设备侧状态：上传、等待、巡检、续期。"""

    def __init__(self, s: "Session", plan: Plan, run_id: str, planned_ms: int, points, st0: dict, checks: int):
        self.s = s
        self.c = s.client
        self.plan = plan
        self.run_id = run_id
        self.points = points
        self.t0 = time.monotonic()
        self.planned_end = self.t0 + planned_ms / 1000
        self.expected_end = self.t0               # 已上传的段预计执行完的时刻
        self.stopped0 = st0.get("stopped")
        self.qmax = int(st0.get("queue_max") or 4096)
        self.done_seq = int(st0.get("done_seq") or 0)
        self.segs: list[dict] = []
        self.seqs: list[int] = []
        self.last_seq: Optional[int] = None
        self.guard_checks = checks
        self.lease = ops.Lease(self.c, st0 if st0.get("armed") else {"armed": True})   # 刚解锁过：一定在租约里
        self.cp = plan.checkpoint_ms / 1000 if plan.guard and plan.checkpoint_ms else None
        self.tick = min(self.cp, POLL_S) if self.cp else POLL_S
        self.next_guard = self.t0 + (self.cp or 0)
        self.last_poll = -math.inf

    # ---- 巡检、查状态、续期 ----
    def _guard(self, now: float) -> None:
        if self.cp is None or now < self.next_guard:
            return
        self.next_guard = now + self.cp
        self.guard_checks += 1
        why = self.s.screen.check_guard(self.plan.guard, self.points)
        if why:
            self.s._safe("急停", ops.hid_disarm)  # 先停（连同已传的段一起清掉），再整理结果
            raise _GuardFailed(why)

    def _poll(self, deadline: float) -> dict:
        n = self.executing()
        st = ops.hid_poll(self.c, self.stopped0, deadline, "" if n is None else f"（执行到第 {n} 段）",
                          {"segment": n})
        self.last_poll = time.monotonic()
        self.done_seq = int(st.get("done_seq") or 0)
        self.qmax = int(st.get("queue_max") or self.qmax)
        left = max(self.expected_end, self.planned_end) - self.last_poll
        self.lease.feed(st, left)
        self.s._touch(left)
        return st

    @property
    def renewals(self) -> int:
        return self.lease.renewals

    def _wait(self, done: Callable[[dict], bool], need_end: bool = True) -> dict:
        """等到 done(状态) 成立（need_end 时还要过了已传段的规划结束时刻）。期间巡检与续期。"""
        deadline = max(self.expected_end, time.monotonic()) + WAIT_GRACE_S
        while True:
            now = time.monotonic()
            self._guard(now)
            past = now >= self.expected_end - 0.002
            if now - self.last_poll >= POLL_S or (past and now - self.last_poll >= DONE_POLL_S):
                st = self._poll(deadline)
                if done(st) and (past or not need_end):
                    return st
            now = time.monotonic()
            left = self.expected_end - now
            time.sleep(min(self.tick, max(0.002, left)) if left > 0 else min(self.tick, DONE_POLL_S))

    def wait_done(self) -> None:
        """等最后上传的段执行完（没传过就只等到规划时刻）。"""
        seq = self.last_seq
        self._wait(lambda st: seq is None or int(st.get("done_seq") or 0) >= seq)

    def executing(self) -> Optional[int]:
        """按最近一次查到的 done_seq，正在执行（或刚执行完）的是第几段（从 1 起，同 segments 里的次序与 tag 的段号）。"""
        if not self.seqs:
            return None
        return next((k for k, q in enumerate(self.seqs, 1) if q > self.done_seq), len(self.seqs))

    def pending(self) -> bool:
        return self.last_seq is not None and self.done_seq < self.last_seq

    # ---- 上传 ----
    def upload(self, seg: Segment) -> None:
        """一段 → POST /v1/hid/timeline（tag = run_id.段号，段号从 1 起）。比队列上限还大就分批（不拆 ABS_X 与 MOVETO）；
        queue_full 就等空间再传。"""
        i = len(self.segs) + 1
        tag = f"{self.run_id}.{i}"
        recs = seg.records
        k, seq, started = 0, None, None
        while k < len(recs):
            n = ops.batch_len(recs, k, min(len(recs) - k, self.qmax, hidtl.MAX_RECORDS))
            self._guard(time.monotonic())
            try:
                data = self.s._polite(hidtl.encode(recs[k:k + n]))
                r = self.c.hid_timeline(data, tag=tag)
                self.s._note(data)
            except StickError as e:
                if e.code != "queue_full":
                    raise
                need = n
                self._wait(lambda st: int(st.get("queue_max") or self.qmax) - int(st.get("queue") or 0) >= need,
                           need_end=False)
                continue
            if started is None:
                started = time.monotonic()
            seq = r.get("seq")
            k += n
        self.expected_end = max(started, self.expected_end) + seg.planned_ms / 1000
        self.last_seq = seq
        self.seqs.append(seq)
        self.segs.append({"seq": seq, "tag": tag, "records": len(recs), "planned_ms": seg.planned_ms,
                          "steps": _seg_steps(seg), "checkpoint": seg.checkpoint, "sync": seg.sync})


class Session:
    """设备会话：screen、caps、client（第一次用到设备时才连）、增益模型（跨次运行复用）。

    persist_gain=True：建会话时按当前签名（显示器布局 + 鼠标设置，gainstore.signature）读回增益，
    每次 run 结束后增益有变化就立即写回（docs/sdk.md 第 10.3 节）。签名算不出来只记日志、当作不持久。"""
    recorder: Optional[Callable[[], Recorder]] = None   # plan.verify 用的记录器工厂（测试注入假事件源）；None = Recorder
    device_local: Optional[bool] = None                 # 设备是否插在本机（connect 填；None = 不知道）
    last_lock: Optional[dict] = None                    # 最近一次收尾的回复（close 填；别人还在用时 locked: false）

    def __init__(self, client: Optional[Client] = None, screen: Optional[Screen] = None,
                 caps: Optional[Caps] = None, connect: Optional[Callable[[], Client]] = None,
                 persist_gain: bool = False, share_mode: str = "shared"):
        self._client = client
        self.share_mode = share_mode              # 共用租约的模式：shared，或 exclusive（独占：别人借不到）
        self._connect = connect
        self._share: Optional[SharedHid] = None
        self._pad: Optional[Pad] = None
        self._macros: Optional[Macros] = None
        self.screen = screen if screen is not None else Screen()
        self.caps = caps if caps is not None else Caps(self.screen.primary().rect, False)
        self.gain = GainModel()
        self.gain_sig: Optional[dict] = None     # 持久化用的签名；None = 不持久
        if persist_gain:
            self._load_gain()

    @property
    def persist_gain(self) -> bool:
        """实际是否在持久化增益（要求了但签名算不出来时为 False）。"""
        return self.gain_sig is not None

    def _load_gain(self) -> None:
        try:
            self.gain_sig = gainstore.signature(self.screen)
        except Exception as e:
            log.warning("算增益签名失败，本会话不持久化增益：%s", e)
            self.gain_sig = None
            return
        try:
            m = gainstore.load(self.gain_sig)
        except Exception as e:                    # load 本身不抛；这里只防意外
            log.warning("读增益存档失败（用默认增益）：%s", e)
            m = None
        if m is not None:
            self.gain = m

    def _save_gain(self, before: dict) -> None:
        """增益相对 before（运行前的 to_dict）变了就写回；失败只记日志。"""
        if self.gain_sig is None:
            return
        try:
            if self.gain.to_dict() == before:
                return
            gainstore.save(self.gain_sig, self.gain)
        except Exception as e:
            log.warning("写增益存档失败（忽略）：%s", e)

    @property
    def client(self) -> Client:
        if self._client is None:
            if self._connect is None:
                raise StickError("no_device", "会话没有设备")
            self._client = self._connect()
        return self._client

    @property
    def share(self) -> SharedHid:
        """本会话在共用租约里的登记（持有者 stick-sdk；不起后台续期，执行器自己续）。第一次用到时建。"""
        if self._share is None:
            c = self.client
            self._share = SharedHid(HOLDER, c, mode=self.share_mode, keepalive=False,
                                    lock_fn=lambda: ops.hid_lock(c))
        return self._share

    @property
    def pad(self) -> Pad:
        """手柄（USB 模式 xinput）：send / press / hold / release / stick / trigger / neutral / state / stop，见 pad.py。"""
        if self._pad is None:
            self._pad = Pad(self)
        return self._pad

    @property
    def macros(self) -> Macros:
        """设备上的宏：list / get / check / put / plan / select / run / stop / delete，见 macros.py。"""
        if self._macros is None:
            self._macros = Macros(self)
        return self._macros

    def usb(self, mode: Optional[str] = None, wait: bool = True, timeout: float = USB_WAIT_S) -> dict:
        """USB 模式。不给 mode：只看，返回 {"ok","usb","mounted","armed"}。
        给 hid（键盘鼠标）/ xinput（只当一个 XInput 手柄，没有键盘鼠标）/ serial（调试用的串口，没有 HID）：
        已经是这个模式就什么都不做（changed: false）；否则先正常收尾（归还租约、上锁：设备解锁着不让切），再切换，
        设备立即重启。wait=True（默认）等它重新上线、电脑重新认到它再返回（最多 timeout 秒，等不到抛 timeout）；
        wait=False 发出就返回（mounted 为 None）。返回 {"ok","usb","changed","reboot","mounted","note"}，
        usb 是设备现在的模式。设备被别的程序解锁着（没走共用租约）时切不了，抛 busy。"""
        c = self.client
        st = c.hid()
        if mode is None:
            return {"ok": True, "usb": st.get("usb"), "mounted": st.get("mounted"), "armed": st.get("armed")}
        if mode not in hidtl.USB_MODES:
            raise StickError("bad_mode", f"USB 模式只认 {' / '.join(hidtl.USB_MODES)}")
        if st.get("usb") == mode:
            return {"ok": True, "usb": mode, "changed": False, "reboot": False, "mounted": st.get("mounted")}
        hpad.release(c)
        if self._share is not None:
            self._give_back()
        u0, t0 = int(c.info().get("uptime_ms") or 0), time.time()
        r = ops.usb_mode(c, mode)
        res = {"ok": True, "usb": mode, "changed": True, "reboot": True, "mounted": None, "note": r.get("note")}
        if not wait:
            return res
        end = time.monotonic() + timeout
        c2, _info = ops.wait_reboot(self._connect or (lambda: c), c, u0, t0, timeout, poll=USB_POLL_S)
        if c2 is not c:                              # 地址变了：换客户端，共用租约的登记跟着重建
            self._client, self._share = c2, None
        st = c2.hid()
        if mode != "serial":
            stop = min(end, time.monotonic() + USB_MOUNT_S)
            while not st.get("mounted") and time.monotonic() < stop:
                time.sleep(USB_POLL_S)
                st = c2.hid()
        res.update(usb=st.get("usb") or mode, mounted=st.get("mounted"))
        return res

    def _note(self, data: bytes) -> None:
        """传上去的段记进共用租约的按住表（归还或进程死后，别人能只松开本会话按下的键）。"""
        if self._share is None:
            return
        try:
            self._share.note(timeline=data)
        except Exception as e:
            log.warning("记按住表失败（忽略）：%s", e)

    def _polite(self, data: bytes) -> bytes:
        """有别的程序登记在用时，段里的 RELEASE_ALL（计划收尾的保险）换成只松本会话按住的键，不松别人的。"""
        if self._share is None:
            return data
        try:
            return self._share.polite(data)
        except Exception as e:
            log.warning("改写 RELEASE_ALL 失败（照原样发）：%s", e)
            return data

    def _release_mine(self, c: Client) -> dict:
        """出错收尾：没有别的程序登记在用就 RELEASE_ALL（同原来）；有就只松开本会话按住的键，不碰别人的。"""
        sh = self._share
        others = sh.holders(others_only=True) if sh is not None else []
        if not others:
            return ops.hid_release_all(c)
        from stick.hidshare import held_minus, release_records

        data = release_records(held_minus(sh.held, others))
        if data:
            c.hid_timeline(data)
            sh.note(timeline=data)
        return {"ok": True, "others": [h.get("holder") for h in others]}

    def _touch(self, left_s: float) -> None:
        """执行中顺手延长登记（剩余不够 left_s + 15 秒才写盘）；失败只记日志。"""
        if self._share is None:
            return
        try:
            self._share.touch(max(0.0, left_s) + ARM_MARGIN_S)
        except Exception as e:
            log.warning("延长共用租约登记失败（忽略）：%s", e)

    def __enter__(self) -> "Session":
        return self

    def __exit__(self, et, ev, tb) -> bool:      # close()，不吞异常
        self.close()
        return False

    def plan(self, style: Optional[Style] = None, guard: Optional[dict] = None, frame=None,
             checkpoint_ms: int = 200, verify: bool = False, keyset: str = "87", check: bool = True) -> PlanContext:
        """新建绑定本会话的计划编排器。check=True（默认）时执行失败抛 PlanFailed；False 时看 .result["ok"]。"""
        p = PlanContext(style=style if style is not None else Robot(), guard=guard, frame=frame,
                        checkpoint_ms=checkpoint_ms, verify=verify, keyset=keyset)
        p.session = self
        p.result = None
        p.check = check
        return p

    def _cursor(self) -> Optional[tuple[int, int]]:
        if not self.caps.cursor:
            return None
        try:
            x, y = self.screen.cursor()
            return int(x), int(y)
        except Exception as e:   # 读不到光标不算错：当作未知
            log.warning("读光标失败：%s", e)
            return None

    def _sync_cursor(self) -> tuple[int, int]:
        """同步点读光标：读不到就不能闭环。"""
        try:
            x, y = self.screen.cursor()
            return int(x), int(y)
        except Exception as e:
            raise StickError("no_pointing", f"同步点读不到本机光标：{e}") from e

    def compile(self, plan: Plan, cursor: Optional[tuple[int, int]] = None) -> Compiled:
        """compile_plan(plan, screen, caps, 当前光标, 增益)：只编译，同步点假设到达目标，不改增益。"""
        return compile_plan(plan, self.screen, self.caps, cursor if cursor is not None else self._cursor(),
                               gain=self.gain)

    def _ensure_armed(self, planned_ms: int, margin_s: Optional[int] = None) -> dict:
        """借用共用租约：登记，租约剩余不够（规划时长 + margin_s 秒，省略 = ARM_MARGIN_S，≤ 600）才解锁，只延长不缩短；
        执行中自己续期。返回解锁前查到的状态。"""
        need = min(ARM_MAX_S, math.ceil(planned_ms / 1000) + (ARM_MARGIN_S if margin_s is None else margin_s))
        try:
            return self.share.acquire(need)["hid"]
        except HidShareError as e:
            raise StickError(e.code, e.message, e.status, e.data) from e

    def run(self, plan: Plan) -> dict:
        """预编译 → guard → 按需解锁 → 边编译边下发（同步点处读光标闭环）。结果见 docs/sdk.md 第 6 节；
        失败返回 ok:false（不抛 StickError）。持久化增益时：结束后（成功、失败都算；dry_run 除外）增益变了就写回。"""
        if self.gain_sig is None or plan.dry_run:
            r = self._run(plan)
        else:
            before = self.gain.to_dict()
            try:
                r = self._run(plan)
            finally:
                self._save_gain(before)
        r.setdefault("device_local", self.device_local)
        return r

    def _run(self, plan: Plan) -> dict:
        run_id = new_run_id()
        if self.device_local is False:
            try:
                plan.validate()                      # 坏计划先报 bad_plan
            except StickError as e:
                return _fail(e, run=run_id)
            used = local_only(plan)
            if used:
                return {"ok": False, "error": "not_local", "message": NOT_LOCAL_MSG.format(what=" 与 ".join(used)),
                        "uses": used, "run": run_id}
        cursor = self._cursor()
        try:
            pre = self.compile(plan, cursor)
        except StickError as e:
            return _fail(e, run=run_id)
        if plan.dry_run:
            return {"ok": True, "dry_run": True, "run": run_id, "planned_ms": pre.planned_ms,
                    "segments": [{"records": len(s.records), "planned_ms": s.planned_ms, "steps": _seg_steps(s),
                                  "stats": s.stats, "sync": s.sync} for s in pre.segments],
                    "stats": pre.stats, "seed": pre.seed, "syncs": pre.syncs, "pointing": pre.pointing,
                    "cursor": list(pre.end_cursor) if pre.end_cursor else None}
        if not getattr(plan, "verify", False):
            return self._execute(plan, run_id, cursor, pre)
        if not self.caps.cursor:                     # 替身屏幕 / 设备不在本机：照常执行，不核对
            res = self._execute(plan, run_id, cursor, pre)
            res["verify"] = {"ok": None, "skipped": NO_DEVICE}
            return res
        sent: list[Segment] = []
        rec = (self.recorder or Recorder)().start()
        try:
            res = self._execute(plan, run_id, cursor, pre, sent)
        except BaseException:
            rec.stop(0)
            raise
        rec.stop()                                   # 等 ~150 ms 让系统送完最后几帧
        res["verify"] = rec.verify(sent)
        return res

    def _execute(self, plan: Plan, run_id: str, cursor, pre: Compiled,
                 sent: Optional[list] = None) -> dict:
        """run 的执行部分（从 guard 起）。sent 给了就把上传的段依次记进去（核对用）。"""
        base = {"run": run_id, "planned_ms": pre.planned_ms, "seed": pre.seed}
        checks = 0
        if plan.guard:
            checks = 1
            why = self.screen.check_guard(plan.guard, pre.points)
            if why:
                return {"ok": False, "error": "guard_failed", "message": why, "checkpoint": 0, "segment": None,
                        "guard_checks": 1, "elapsed_ms": 0, "segments": [], **base}
        t0 = time.monotonic()
        ex: Optional[_Exec] = None
        gen = None

        def elapsed() -> int:
            return int((time.monotonic() - t0) * 1000)

        try:
            st0 = self._ensure_armed(pre.planned_ms)
            if st0.get("usb") == "xinput" and hidtl.mode_error(pre.records, "xinput"):
                raise StickError("wrong_usb_mode", NEED_HID_MSG, data={"usb": "xinput"})
            ex = _Exec(self, plan, run_id, pre.planned_ms, pre.points, st0, checks)
            gen = iter_compile(plan, self.screen, self.caps, cursor, gain=self.gain, seed=pre.seed)
            send = None
            while True:
                try:
                    item = gen.send(send)
                except StopIteration as e:
                    final: Compiled = e.value
                    break
                send = None
                if isinstance(item, Sync):
                    ex.wait_done()
                    time.sleep(SYNC_SETTLE_S)
                    send = self._sync_cursor()
                else:
                    if sent is not None:
                        sent.append(item)
                    ex.upload(item)
            ex.wait_done()
        except _GuardFailed as g:
            return {"ok": False, "error": "guard_failed", "message": g.why, "checkpoint": ex.guard_checks - 1,
                    "segment": ex.executing(), "guard_checks": ex.guard_checks, "elapsed_ms": elapsed(),
                    "segments": ex.segs, "stopped": {"why": "host"}, **base}
        except StickError as e:
            if ex is not None and e.code not in ("hid_stopped", "hid_lease_expired"):
                if ex.pending():                     # 还有已传未执行的段：急停（清队列、松开、上锁）
                    self._safe("急停", ops.hid_disarm)
                else:
                    self._safe("松开", self._release_mine)
            extra = {"segments": ex.segs if ex else [], "elapsed_ms": elapsed(), **base}
            if ex is not None:
                extra.update(guard_checks=ex.guard_checks, segment=ex.executing())
            d = _fail(e, **extra)
            d.setdefault("stopped", None)
            return d
        except BaseException:                        # Ctrl+C、程序错误：立即急停再抛
            if ex is not None:
                self._safe("急停", ops.hid_disarm)
            raise
        finally:
            if gen is not None:
                gen.close()
        cur = self._cursor() if self.caps.cursor else None
        if cur is None:
            cur = final.end_cursor
        return {"ok": True, **base, "elapsed_ms": elapsed(), "segments": ex.segs,
                "cursor": list(cur) if cur is not None else None, "stopped": None,
                "syncs": final.syncs, "pointing": final.pointing, "guard_checks": ex.guard_checks,
                "renewals": ex.renewals}

    def stop(self) -> dict:                      # stick.ops.hid_disarm（立即急停；手柄也回中）
        c = self.client
        hpad.release(c)                          # 不再替「一直做下去」的手柄动作给租约续期
        return ops.hid_disarm(c)

    def _safe(self, what: str, fn) -> None:
        try:
            fn(self._client)
        except Exception as e:
            log.warning("%s 失败（忽略）：%s", what, e)

    def close(self) -> None:
        """尽力收尾，归还共用租约：没有别的程序登记在用时正常上锁（stick.ops.hid_lock：清网络来源、松开全部、上锁，
        一次请求；不急停，所以不暂停设备上应用的 HID，宏播放器照常响应 BOOT；旧固件回落到 disarm），回复存进 last_lock；
        还有别人在用就只删自己的登记、不上锁，last_lock = {"ok": true, "locked": false, "others": [持有者名]}。
        手柄模式下上锁就是手柄回中；「一直做下去」的手柄动作到此为止。
        没连过设备、或连过但没借用过租约（只看状态、只管宏：设备上正在播的宏不该被这次上锁打断）就不上锁；
        任何异常只记日志。"""
        if self._client is None:
            return
        try:
            hpad.release(self._client)
            if self._share is not None:
                self._give_back()
        except Exception as e:
            log.warning("上锁失败（忽略）：%s", e)

    def _give_back(self) -> dict:
        """归还共用租约（没有别的程序登记在用就上锁），结果记进 last_lock 并返回。"""
        r = self.share.release()
        self.last_lock = r["lock"] if r.get("locked") else {"ok": True, "locked": False, "others": r["others"]}
        return self.last_lock


def device_local(screen: Optional[Screen] = None) -> Optional[bool]:
    """设备是不是插在跑本程序的这台电脑上：Windows 上查 Raw Input 设备列表（VID_303A&PID_82F0）；
    传了替身 screen、或不是 Windows 时为 None（不知道）。"""
    if screen is not None or sys.platform != "win32":
        return None
    from stick import rawinput

    return rawinput.device_present()


def connect(device: Optional[str] = None, url: Optional[str] = None, key: Optional[str] = None,
            screen: Optional[Screen] = None, client: Optional[Client] = None,
            local: Optional[bool] = None, connector: Optional[Callable[[], Client]] = None,
            share_mode: str = "shared") -> Session:
    """建会话。设备按硬件层 stick.ops.make_connect 解析（第一次用到时才连；没给的取 STICK_DEVICE / STICK_URL /
    STICK_KEY）；给了 client 就直接用（测试用），给了 connector 就在第一次用到设备时调它（MCP 用：沿用 stick-mcp 的
    连接方式，又不在 dry_run、坏计划时连设备）。不在这里解锁（run 时按需解锁）。
    caps：abs_area = 主屏；cursor = 能读本机光标且设备插在本机——local 省略时自动判断（device_local：Windows 上查
    Raw Input 设备列表；查不出当作在本机），设备不在本机时不做副屏闭环（报 no_pointing）、verify 跳过，
    用了 guard 或窗口 frame 的计划报 not_local。
    能读本机光标时持久化增益（persist_gain=True，按显示器布局 + 鼠标设置跨会话复用），替身屏幕不读不写。
    share_mode：共用租约的模式（docs/hid-share.md），shared（默认）或 exclusive（独占：有别人在借时 run 报 busy，
    执行期间别的程序借不到）。"""
    if local is None:
        local = device_local(screen)
    can_cursor = sys.platform == "win32" and screen is None and local is not False
    scr = screen if screen is not None else Screen()
    caps = Caps(abs_area=scr.primary().rect, cursor=can_cursor)
    conn = None if client is not None else (connector or (lambda: ops.make_connect(device, url, key)()))
    s = Session(client=client, screen=scr, caps=caps, connect=conn, persist_gain=can_cursor, share_mode=share_mode)
    s.device_local = local
    return s


def run_plan(d: dict, device: Optional[str] = None, url: Optional[str] = None, key: Optional[str] = None,
             screen: Optional[Screen] = None, client: Optional[Client] = None,
             connector: Optional[Callable[[], Client]] = None) -> dict:
    """MCP 用：Plan.from_json(d) → with connect(...) as s: s.run(plan)。bad_plan 等也以 {"ok":false,..} 返回。
    先校验计划再建会话；设备惰性连接，dry_run 与坏计划不碰网络。连过设备时结果带 app_paused（收尾后设备上应用的 HID
    是否处于急停暂停）。"""
    try:
        plan = Plan.from_json(d)
    except StickError as e:
        return _fail(e)
    try:
        with connect(device, url, key, screen=screen, client=client, connector=connector) as s:
            r = s.run(plan)
    except StickError as e:
        return _fail(e)
    lk = s.last_lock
    if isinstance(lk, dict) and "app_paused" in lk and not plan.dry_run:
        r["app_paused"] = bool(lk["app_paused"])   # 执行中急停过才会是 true
    return r
