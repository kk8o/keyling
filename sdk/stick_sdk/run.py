"""会话与执行（docs/sdk.md 第 4、6 节）。

with connect() as dev:  —— 按需解锁；退出（正常、异常、Ctrl+C）一定 RELEASE_ALL + disarm。
设备连接是惰性的：只编译（dry_run）不碰设备。

执行（Session.run）：
    1. 预编译（compile_plan_s2，同步点假设到达目标）：先挡住坏计划、算规划时长与全部指向点、定下自动种子。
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
from stick.client import Client, StickError

from . import gainstore
from .compile import Caps, Compiled, Segment, Sync, compile_plan_s2, iter_compile, step_one_based
from .plan import Plan, Robot, Style
from .pointing import GainModel
from .screen import Screen
from .verify import NO_DEVICE, Recorder

log = logging.getLogger(__name__)

ARM_MARGIN_S = 15     # 解锁时长 = 规划时长 + 这么多秒
ARM_MAX_S = 600
RENEW_BELOW_S = 15    # 执行中租约剩余少于这个就续到 min(600, 剩余规划 + ARM_MARGIN_S)
POLL_S = 0.1          # 执行中查 GET /v1/hid 的间隔
DONE_POLL_S = 0.02    # 过了规划结束时刻还没执行完，每隔这么久查一次
WAIT_GRACE_S = 10.0   # 规划结束后再等这么久还没执行完算超时
SYNC_SETTLE_S = 0.02  # 同步点：设备报执行完后再等这么久才读光标（等系统处理完最后一帧）


def new_run_id() -> str:
    """r_YYYYMMDD_HHMMSS_<4 位随机>。"""
    tail = "".join(random.choices(string.ascii_lowercase + string.digits, k=4))
    return time.strftime("r_%Y%m%d_%H%M%S_") + tail


def _fail(e: StickError, **extra) -> dict:
    """StickError → {"ok":false,"error","message",..}；硬件层附带的整份 hid 状态不往外带，只取 stopped。"""
    d = step_one_based(e).to_dict()
    hid = d.pop("hid", None)
    if isinstance(hid, dict) and "stopped" not in d:
        d["stopped"] = hid.get("stopped")
    for k, v in extra.items():
        d.setdefault(k, v)
    return d


class PlanContext(Plan):
    """dev.plan(...) 返回的编排器：with 块正常结束时自动 run()，结果放在 .result。"""
    session: "Session" = None
    result: Optional[dict] = None

    def __enter__(self) -> "PlanContext":
        return self

    def __exit__(self, et, ev, tb) -> bool:     # 有异常就不执行、原样抛出
        if et is None:
            self.result = self.run()
        return False

    def run(self) -> dict:                       # = session.run(self)
        self.result = self.session.run(self)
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
        self.renewals = 0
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
        st = ops._hid_poll(self.c, self.stopped0, deadline, "" if n is None else f"（执行到第 {n} 段）",
                           {"segment": n})
        self.last_poll = time.monotonic()
        self.done_seq = int(st.get("done_seq") or 0)
        self.qmax = int(st.get("queue_max") or self.qmax)
        if st.get("armed"):
            have = float(st.get("armed_left_s") or 0)
            if have < RENEW_BELOW_S:
                left = max(self.expected_end - self.last_poll, self.planned_end - self.last_poll, 0.0)
                want = min(ARM_MAX_S, math.ceil(left) + ARM_MARGIN_S)
                if want > have:
                    ops.hid_arm(self.c, want)
                    self.renewals += 1
        return st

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
        """按最近一次查到的 done_seq，正在执行（或刚执行完）的是第几段（从 0 起）。"""
        if not self.seqs:
            return None
        return next((k for k, q in enumerate(self.seqs) if q > self.done_seq), len(self.seqs) - 1)

    def pending(self) -> bool:
        return self.last_seq is not None and self.done_seq < self.last_seq

    # ---- 上传 ----
    def upload(self, seg: Segment) -> None:
        """一段 → POST /v1/hid/timeline（tag = run_id.段号）。比队列上限还大就分批（不拆 ABS_X 与 MOVETO）；
        queue_full 就等空间再传。"""
        i = len(self.segs)
        tag = f"{self.run_id}.{i}"
        recs = seg.records
        k, seq, started = 0, None, None
        while k < len(recs):
            n = min(len(recs) - k, self.qmax, hidtl.MAX_RECORDS)
            if k + n < len(recs) and n > 1 and recs[k + n - 1].op == hidtl.OP_ABS_X:
                n -= 1
            self._guard(time.monotonic())
            try:
                r = self.c.hid_timeline(hidtl.encode(recs[k:k + n]), tag=tag)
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
                          "steps": list(seg.steps), "checkpoint": seg.checkpoint, "sync": seg.sync})


class Session:
    """设备会话：screen、caps、client（第一次用到设备时才连）、增益模型（跨次运行复用）。

    persist_gain=True：建会话时按当前签名（显示器布局 + 鼠标设置，gainstore.signature）读回增益，
    每次 run 结束后增益有变化就立即写回（docs/sdk.md 第 10.3 节）。签名算不出来只记日志、当作不持久。"""
    recorder: Optional[Callable[[], Recorder]] = None   # plan.verify 用的记录器工厂（测试注入假事件源）；None = Recorder

    def __init__(self, client: Optional[Client] = None, screen: Optional[Screen] = None,
                 caps: Optional[Caps] = None, connect: Optional[Callable[[], Client]] = None,
                 persist_gain: bool = False):
        self._client = client
        self._connect = connect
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

    def __enter__(self) -> "Session":
        return self

    def __exit__(self, et, ev, tb) -> bool:      # close()，不吞异常
        self.close()
        return False

    def plan(self, style: Optional[Style] = None, guard: Optional[dict] = None, frame=None,
             checkpoint_ms: int = 200, verify: bool = False, keyset: str = "87") -> PlanContext:
        p = PlanContext(style=style if style is not None else Robot(), guard=guard, frame=frame,
                        checkpoint_ms=checkpoint_ms, verify=verify, keyset=keyset)
        p.session = self
        p.result = None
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
        """compile_plan_s2(plan, screen, caps, 当前光标, 增益)：只编译，同步点假设到达目标，不改增益。"""
        return compile_plan_s2(plan, self.screen, self.caps, cursor if cursor is not None else self._cursor(),
                               gain=self.gain)

    def _ensure_armed(self, planned_ms: int) -> dict:
        """租约剩余不够（规划时长 + 15 秒）才解锁，时长 ≤ 600；执行中自己续期。返回解锁前查到的状态。"""
        need = math.ceil(planned_ms / 1000) + ARM_MARGIN_S
        st = ops.hid_state(self.client)
        if st.get("armed") and float(st.get("armed_left_s") or 0) >= need:
            return st
        ops.hid_arm(self.client, min(ARM_MAX_S, need))
        return st

    def run(self, plan: Plan) -> dict:
        """预编译 → guard → 按需解锁 → 边编译边下发（同步点处读光标闭环）。结果见 docs/sdk.md 第 6 节；
        失败返回 ok:false（不抛 StickError）。持久化增益时：结束后（成功、失败都算；dry_run 除外）增益变了就写回。"""
        if self.gain_sig is None or plan.dry_run:
            return self._run(plan)
        before = self.gain.to_dict()
        try:
            return self._run(plan)
        finally:
            self._save_gain(before)

    def _run(self, plan: Plan) -> dict:
        run_id = new_run_id()
        cursor = self._cursor()
        try:
            pre = self.compile(plan, cursor)
        except StickError as e:
            return _fail(e, run=run_id)
        if plan.dry_run:
            return {"ok": True, "dry_run": True, "run": run_id, "planned_ms": pre.planned_ms,
                    "segments": [{"records": len(s.records), "planned_ms": s.planned_ms, "steps": list(s.steps),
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
                    self._safe("RELEASE_ALL", ops.hid_release_all)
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

    def stop(self) -> dict:                      # stick.ops.hid_disarm（立即急停）
        return ops.hid_disarm(self.client)

    def _safe(self, what: str, fn) -> None:
        try:
            fn(self._client)
        except Exception as e:
            log.warning("%s 失败（忽略）：%s", what, e)

    def close(self) -> None:
        """尽力：RELEASE_ALL + disarm；没连过设备就什么都不做；任何异常只记日志。"""
        if self._client is None:
            return
        try:
            ops.hid_release_all(self._client)
        except StickError as e:
            if e.code != "hid_locked":   # 已上锁（急停或租约到期）时设备已经松开过，不算问题
                log.warning("RELEASE_ALL 失败（忽略）：%s", e)
        except Exception as e:
            log.warning("RELEASE_ALL 失败（忽略）：%s", e)
        self._safe("disarm", ops.hid_disarm)


def connect(device: Optional[str] = None, url: Optional[str] = None, key: Optional[str] = None,
            screen: Optional[Screen] = None, client: Optional[Client] = None) -> Session:
    """建会话。设备按硬件层 stick.ops.make_connect 解析（第一次用到时才连）；给了 client 就直接用（测试用）。
    caps：abs_area = 主显示器；cursor = Windows 且没传替身 screen。不在这里解锁（run 时按需解锁）。
    能读本机光标时持久化增益（persist_gain=True，按显示器布局 + 鼠标设置跨会话复用），替身屏幕不读不写。"""
    can_cursor = sys.platform == "win32" and screen is None
    scr = screen if screen is not None else Screen()
    caps = Caps(abs_area=scr.primary().rect, cursor=can_cursor)
    conn = None if client is not None else (lambda: ops.make_connect(device, url, key)())
    return Session(client=client, screen=scr, caps=caps, connect=conn, persist_gain=can_cursor)


def run_plan(d: dict, device: Optional[str] = None, url: Optional[str] = None, key: Optional[str] = None,
             screen: Optional[Screen] = None, client: Optional[Client] = None) -> dict:
    """MCP 用：Plan.from_json(d) → with connect(...) as s: s.run(plan)。bad_plan 等也以 {"ok":false,..} 返回。"""
    try:
        plan = Plan.from_json(d)
    except StickError as e:
        return _fail(e)
    try:
        with connect(device, url, key, screen=screen, client=client) as s:
            return s.run(plan)
    except StickError as e:
        return _fail(e)
