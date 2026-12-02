"""编译：计划 → 时间线分段（docs/sdk.md 第 5、5a 节）。

指向：目标在 caps.abs_area（主屏，即主显示器）里用绝对指针；在别的显示器且能读本机光标（caps.cursor）时，先绝对移到主屏
边缘再相对闭环（stick_sdk.pointing），没有绝对指针就从当前光标直接相对闭环；都不行 no_pointing。
编译器是生成器（iter_compile）：逐段产出时间线，闭环处产出 Sync，调用方回填实测光标后继续。

时刻一律按「理想时刻」排（毫秒，从段开始算）：每条记录的 dt = 与上一条理想时刻之差，帧间隔不小于
hidtl.FRAME_MIN_MS，超过 DT_MAX 的停顿拆 NOP。所以 hidtl.duration_ms 就是设备上的执行时长。
同步点之后设备是空闲的，下一段的时刻从 0 重新算。
"""
from __future__ import annotations

import bisect
import math
import random
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from stick import hidtl
from stick.client import StickError
from stick.hidtl import (ABS_MAX, ASCII, DT_MAX, FRAME_MIN_MS, FRAME_OPS, KEYS, OP_ABS_X, OP_BTN_DOWN, OP_BTN_UP,
                         OP_CONSUMER, OP_KEY_DOWN, OP_KEY_UP, OP_MOVE, OP_MOVETO, OP_NOP, OP_RELEASE_ALL, OP_WHEEL, Rec)

from . import humanize, pointing
from .plan import Click, Drag, Human, Key, Media, MoveTo, Plan, Scroll, Timeline, Type, Wait, parse_keys, parse_mods
from .pointing import GainModel
from .screen import Rect, Screen

# Robot 风格的时序（毫秒）
ROBOT_FRAME_MS = 8        # 移动每帧间隔
ROBOT_HOLD_MS = 30        # 按键、鼠标键按住
ROBOT_GAP_MS = 30         # 相邻按键之间
ROBOT_SPEED = 3000        # move_to / click / scroll 等不按键移动的速度（像素/秒）；画线用 drag 自己的 speed（默认 750）
ROBOT_MOD_MS = ROBOT_FRAME_MS   # 鼠标步骤带 mods：修饰键按下到鼠标动作、鼠标动作到松开修饰键各隔 1 帧
MAX_SEG = 4096

# Human 风格里 humanize 没有的少量参数（毫秒）
HUMAN_WHEEL_GAP = (40, 110)   # 滚轮每格之间
HUMAN_KEY_GAP = (120, 300)    # 一个 key 步骤里相邻组合之间
SEED_MAX = 1 << 31
MOD_KEY0 = KEYS["LCTRL"]      # 修饰位 bit i ↔ 用途码 0xE0 + i


@dataclass
class Caps:
    """执行器能力（run.connect 按设备与本机情况填）。"""
    abs_area: Optional[Rect]    # 绝对指针覆盖的屏幕框（Windows：主屏）；None = 没有绝对指针
    cursor: bool                # 能读本机光标（设备插在本机）


@dataclass
class Segment:
    records: list[Rec]
    planned_ms: int
    steps: tuple[int, int]      # 覆盖的步骤下标 [起, 止)
    checkpoint: Optional[dict] = None   # 保留（巡检按时间做，不再绑在段上）
    stats: dict = field(default_factory=dict)
    sync: bool = False          # 这段后面是同步点（执行完要读光标）
    owners: list[int] = field(default_factory=list)   # 与 records 等长：每条记录属于第几步（从 0 起；收尾松开记到最后一步）


@dataclass
class Compiled:
    segments: list[Segment]
    planned_ms: int
    end_cursor: Optional[tuple[int, int]]   # 结束光标（屏幕像素）：绝对移动是编译估计，闭环后是实测；未知为 None
    seed: Optional[int]                     # Human 用到的种子（自动生成时回报）
    points: list[tuple[int, int]]           # 计划里所有指向点（屏幕像素），给 guard 的 within 检查
    stats: dict = field(default_factory=dict)
    syncs: int = 0                          # 同步点个数（闭环往返次数）
    pointing: list = field(default_factory=list)   # 每个闭环目标：{step, target, from, steps, error_px, gain}

    @property
    def records(self) -> list[Rec]:
        """全部段的记录接起来。"""
        return [r for s in self.segments for r in s.records]


def _round(v: float) -> int:
    """四舍五入（与 screen 一致，不用银行家舍入）。"""
    return int(math.floor(v + 0.5))


def screen_to_device(x: int, y: int, area: Rect) -> tuple[int, int]:
    """屏幕像素 → 绝对指针设备坐标 0–32767：round((x - area.left) * 32767 / (area.w - 1))，y 同理（Windows 映射实测）。"""
    def conv(v: float, lo: int, n: int) -> int:
        if n <= 1:
            return 0
        return min(ABS_MAX, max(0, _round((v - lo) * ABS_MAX / (n - 1))))
    return conv(x, area.left, area.w), conv(y, area.top, area.h)


def device_to_screen(dx: int, dy: int, area: Rect) -> tuple[float, float]:
    """screen_to_device 的反向（浮点，统计用）。"""
    return (area.left + dx * (area.w - 1) / ABS_MAX, area.top + dy * (area.h - 1) / ABS_MAX)


_STEP_RE = re.compile(r"第 (\d+) 步")


def step_one_based(e: StickError) -> StickError:
    """错误里的 step 统一成第几步（从 1 起）：消息里有「第 N 步」就以它为准。"""
    m = _STEP_RE.match(e.message or "")
    if m:
        e.data["step"] = int(m.group(1))
    return e


# ---- 记录生成 ----
class _Out:
    """按理想时刻追加记录。now 是上一条记录的理想时刻，last_frame 是上一帧的。"""

    def __init__(self):
        self.recs: list[Rec] = []
        self.now = 0
        self.last_frame: Optional[int] = None

    def _at(self, t: float, frame: bool) -> int:
        t = max(_round(t), self.now)
        if frame and self.last_frame is not None:
            t = max(t, self.last_frame + FRAME_MIN_MS)
        while t - self.now > DT_MAX:
            self.recs.append(Rec(DT_MAX, OP_NOP))
            self.now += DT_MAX
        return t

    def emit(self, t: float, op: int, a: int = 0, b: int = 0, c: int = 0) -> int:
        frame = op in FRAME_OPS
        t = self._at(t, frame)
        self.recs.append(Rec(t - self.now, op, a, b, c))
        self.now = t
        if frame:
            self.last_frame = t
        return t

    def moveto(self, t: float, dx: int, dy: int) -> int:
        """ABS_X + MOVETO：同一时刻，算一帧。"""
        t = self._at(t, True)
        self.recs += hidtl.moveto(dx, dy, t - self.now)
        self.now = self.last_frame = t
        return t

    def pause_to(self, t: int) -> None:
        """补 NOP 一直等到 t。"""
        while t > self.now:
            n = min(DT_MAX, t - self.now)
            self.recs.append(Rec(n, OP_NOP))
            self.now += n

    def raw(self, recs: list[Rec]) -> None:
        """原样接上一段时间线（timeline 步骤），按设备语义推进 now。"""
        for r in recs:
            self.recs.append(r)
            self.now += r.dt
            if r.op in FRAME_OPS:
                if self.last_frame is not None and self.now - self.last_frame < FRAME_MIN_MS:
                    self.now = self.last_frame + FRAME_MIN_MS
                self.last_frame = self.now


def _robot_type_recs(text: str) -> list[Rec]:
    """Robot 打字的参考记录（自检用来求「应该打出的文字」）。"""
    out = []
    for ch in text:
        code, shift = ASCII[ch]
        out += [Rec(ROBOT_GAP_MS, OP_KEY_DOWN, code, hidtl.MODS["shift"] if shift else 0),
                Rec(ROBOT_HOLD_MS, OP_KEY_UP, code)]
    return out


def _combo_codes(mods: int, code: int) -> list[int]:
    """组合 → 依次按下的用途码：修饰键（ctrl shift alt gui，再右侧的）在前，主键最后。"""
    return [MOD_KEY0 + i for i in range(8) if mods >> i & 1 and MOD_KEY0 + i != code] + [code]


def _robot_key_recs(combos: list[tuple[int, int]]) -> list[Rec]:
    out = []
    for mods, code in combos:
        codes = _combo_codes(mods, code)
        out += [Rec(ROBOT_GAP_MS, OP_KEY_DOWN, k) for k in codes]
        out += [Rec(ROBOT_HOLD_MS, OP_KEY_UP, k) for k in reversed(codes)]
    return out


def _dwell(rng: random.Random) -> int:
    """普通键按住时长：沿用 humanize 的对数正态参数。"""
    v = round(rng.lognormvariate(math.log(humanize.DWELL_MEDIAN), humanize.DWELL_SIGMA))
    return min(max(v, humanize.DWELL_MIN), humanize.DWELL_MAX)


def _inv_minjerk(s: float) -> float:
    """最小加加速度位置剖面的反函数（s ∈ [0,1] → τ），二分。"""
    lo, hi = 0.0, 1.0
    for _ in range(40):
        mid = (lo + hi) / 2
        if humanize._minjerk(mid) < s:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


@dataclass
class Sync:
    """同步点：编译器在这里停下，要调用方等已下发的段执行完、读本机光标，再 send(光标) 回来继续。"""
    target: tuple[int, int]     # 这一步想到达的屏幕像素
    step: int                   # 计划步骤下标（从 0 起）
    k: int                      # 闭环第几步（0 = 大幅移动）；-1 = 起点光标未知，先读一次


class _Compiler:
    def __init__(self, plan: Plan, screen: Screen, caps: Caps, start_cursor: Optional[tuple[int, int]],
                 gain: Optional[GainModel] = None, seed: Optional[int] = None):
        self.plan = plan
        self.screen = screen
        self.caps = caps
        self.area = caps.abs_area
        self.gain = gain if gain is not None else GainModel()
        self.out = _Out()                         # 当前段（同步点处切走，新段时刻从 0 起）
        self.owner: list[int] = []                # 当前段每条记录属于第几步
        self.segments: list[Segment] = []         # 已切出的段
        self.nsteps = len(plan.steps)
        self.t = 0                                # 下一个动作最早的理想时刻（当前段的时刻）
        self.cursor = tuple(int(v) for v in start_cursor) if start_cursor is not None else None   # 光标估计，未知 None
        self.last_px: Optional[tuple[int, int]] = None   # 上一次 MOVETO 的像素（相对移动后作废）
        self.rel_last = False                     # 最后一次指向是相对闭环（自检不核终点）
        self.syncs = 0
        self.pointing: list[dict] = []
        self.points: list[tuple[int, int]] = []
        self.ref: list[Rec] = []                  # 键盘参考记录（Robot 写法 + timeline 原样），自检用
        self.frame = None
        if isinstance(plan.frame, dict):
            self.frame = screen.frame_from_json(plan.frame)
        elif plan.frame is not None:
            self.frame = plan.frame
        self.seed: Optional[int] = seed           # 外部给的（执行时沿用预编译自动生成的种子）
        self.seed_used = False
        if isinstance(plan.style, Human) and plan.style.seed is not None:
            self.seed = plan.style.seed

    # ---- 坐标 ----
    def _in_abs(self, p) -> bool:
        return self.area is not None and self.area.contains(*p)

    def _abs_cur(self) -> bool:
        """光标已知且在绝对指针范围内（绝对移动可以从它出发插值）。"""
        return self.cursor is not None and self._in_abs(self.cursor)

    def _px(self, p, i: int) -> tuple[int, int]:
        """计划坐标 → 屏幕像素，并检查可达；记进 points。"""
        x, y = self.frame(p[0], p[1]) if self.frame is not None else (_round(p[0]), _round(p[1]))
        if self.screen.display_at(x, y) is None:
            raise StickError("unreachable_point", f"第 {i + 1} 步：点 ({x}, {y}) 不在任何显示器内",
                             data={"step": i + 1, "point": [x, y]})
        if not self._in_abs((x, y)) and not self.caps.cursor:
            if self.area is None:
                why = "设备没有绝对指针，也读不到本机光标（设备不在本机），无法按坐标指向"
            else:
                why = (f"点 ({x}, {y}) 不在绝对指针覆盖范围 {self.area.to_json()}（只覆盖主屏），"
                       "设备也不在本机（读不到光标），无法相对闭环")
            raise StickError("no_pointing", f"第 {i + 1} 步：{why}", data={"step": i + 1, "point": [x, y]})
        self.points.append((x, y))
        return x, y

    def _clamp(self, x: float, y: float) -> tuple[int, int]:
        a = self.area
        return min(max(_round(x), a.left), a.right - 1), min(max(_round(y), a.top), a.bottom - 1)

    def _abs(self, t: float, p: tuple[int, int]) -> int:
        """绝对移到像素 p（与上一次相同就不发）。返回实际时刻。"""
        self.cursor = p
        self.rel_last = False
        if p == self.last_px:
            return max(_round(t), self.out.now)
        self.last_px = p
        return self.out.moveto(t, *screen_to_device(p[0], p[1], self.area))

    # ---- 风格与种子 ----
    def _style(self, s):
        st = getattr(s, "style", None)
        return st if st is not None else self.plan.style

    def _rng(self, style, i: int) -> random.Random:
        """步骤 i 的随机源：种子 = 步骤风格的 seed，没有就用计划的（或自动生成的），再加步骤下标。"""
        if style.seed is not None:
            base = style.seed
            if style.seed == self.seed:
                self.seed_used = True
        else:
            if self.seed is None:
                self.seed = random.randrange(SEED_MAX)
            base = self.seed
            self.seed_used = True
        return random.Random(base + i)

    # ---- 移动 ----
    def _trace(self, t0: float, pts: list[tuple[int, int]], T: float, times: list[float],
               profile: Callable[[float], float], inverse: Callable[[float], float]) -> int:
        """沿折线 pts（pts[0] 是当前位置）走 T 毫秒：times 是普通帧的相对时刻，位置按 profile(τ) × 总长取；
        每个顶点按 inverse 求出时刻单独成帧（路径的拐点一定落到）。帧太挤（< 4 ms）时顶点优先、终点必留。"""
        cum = [0.0]
        for a, b in zip(pts, pts[1:]):
            cum.append(cum[-1] + math.hypot(b[0] - a[0], b[1] - a[1]))
        L = cum[-1]
        if L == 0:
            return max(_round(t0), self.out.now)
        T = max(T, 1.0)

        def at(s: float) -> tuple[int, int]:
            k = min(max(bisect.bisect_right(cum, s) - 1, 0), len(pts) - 2)
            seg = cum[k + 1] - cum[k]
            f = (s - cum[k]) / seg if seg else 0.0
            a, b = pts[k], pts[k + 1]
            return _round(a[0] + (b[0] - a[0]) * f), _round(a[1] + (b[1] - a[1]) * f)

        final = (_round(t0 + T), 1, pts[-1])
        items = [(_round(t0 + tt), 0, at(profile(tt / T) * L)) for tt in times if 0 < tt < T]
        items += [(_round(t0 + inverse(cum[k] / L) * T), 1, pts[k])
                  for k in range(1, len(pts) - 1) if cum[k] > cum[k - 1] and cum[k] < L]
        items = [it for it in items if it[0] < final[0]]
        items.sort(key=lambda it: (it[0], -it[1]))
        kept: list = []
        for it in items:
            if kept and it[0] - kept[-1][0] < FRAME_MIN_MS:
                if it[1] > kept[-1][1] and (len(kept) < 2 or it[0] - kept[-2][0] >= FRAME_MIN_MS):
                    kept[-1] = it
                continue
            kept.append(it)
        while kept and final[0] - kept[-1][0] < FRAME_MIN_MS:
            kept.pop()
        kept.append(final)
        for tt, _, p in kept:
            self._abs(tt, p)
        self.cursor = pts[-1]
        return self.out.now

    def _robot_path(self, t: float, pts: list[tuple[int, int]], speed: float) -> int:
        """Robot：从当前位置沿 pts 等速走（像素/秒），每帧不超过 ROBOT_FRAME_MS。光标未知（或不在绝对范围）时先跳到 pts[0]。"""
        if not self._abs_cur():
            t = self._abs(t, pts[0])
            if len(pts) == 1:
                return t
            t += ROBOT_FRAME_MS
        # 顶点太密（相邻不到 4 ms 的路程）就并掉中间的，免得帧被挤开、整体变慢；终点必留
        min_len = speed * FRAME_MIN_MS / 1000
        keep = [self.cursor]
        for k, p in enumerate(pts):
            d = math.hypot(p[0] - keep[-1][0], p[1] - keep[-1][1])
            if k == len(pts) - 1:
                if 0 < d < min_len and len(keep) > 1:
                    keep.pop()
                if p != keep[-1]:
                    keep.append(p)
            elif d >= min_len:
                keep.append(p)
        # 每段内等分：每帧间隔 ≤ ROBOT_FRAME_MS（所以每帧位移 ≤ speed × 8 ms），顶点正好落到
        for a, b in zip(keep, keep[1:]):
            T = math.hypot(b[0] - a[0], b[1] - a[1]) / speed * 1000
            n = max(1, math.ceil(T / ROBOT_FRAME_MS - 1e-9))
            for j in range(1, n + 1):
                f = j / n
                self._abs(t + T * f, (_round(a[0] + (b[0] - a[0]) * f), _round(a[1] + (b[1] - a[1]) * f)))
            t += T
        return self.out.now

    def _human_move(self, t: float, p: tuple[int, int], rng: random.Random) -> int:
        """Human：humanize 的移动模型（Fitts 定时、最小加加速度、弧线、微抖、远距离过冲），位移换成绝对点。"""
        if not self._abs_cur():
            return self._abs(t, p)
        x0, y0 = self.cursor
        dx, dy = p[0] - x0, p[1] - y0
        if not dx and not dy:
            return max(_round(t), self.out.now)
        ev: list = []
        end = humanize._move(ev, _round(t), dx, dy, None, rng)
        ev.sort(key=lambda e: (e[0], e[1]))
        cx = cy = 0
        k = 0
        while k < len(ev):
            tt = ev[k][0]
            while k < len(ev) and ev[k][0] == tt:
                cx += ev[k][4]
                cy += ev[k][5]
                k += 1
            self._abs(tt, p if (cx, cy) == (dx, dy) else self._clamp(x0 + cx, y0 + cy))
        self.cursor = p
        return max(end, self.out.now)

    def _human_trace(self, t: float, pts: list[tuple[int, int]], speed: float, rng: random.Random) -> int:
        """Human 拖动：沿路径（不加弧线与抖动，画出来的就是给的路径），最小加加速度剖面；时长按 Fitts × DRAG_SLOW，
        多点路径不快于 speed。光标不在绝对范围（刚从副屏回来）就先跳到 pts[0]。"""
        if not self._abs_cur():
            t = self._abs(t, pts[0]) + ROBOT_FRAME_MS
            pts = pts[1:]
            if not pts:
                return self.out.now
        full = [self.cursor] + list(pts)
        L = sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(full, full[1:]))
        if L == 0:
            return max(_round(t), self.out.now)
        T = humanize._fitts(L, rng) * rng.uniform(*humanize.DRAG_SLOW)
        T = min(max(T, humanize.DRAG_MS_MIN), humanize.DRAG_MS_MAX)
        if len(full) > 2:
            T = max(T, L / speed * 1000)
        times, tt = [], 0
        while True:
            tt += rng.randint(*humanize.FRAME_MS)
            if tt >= T:
                break
            times.append(tt)
        return self._trace(t, full, T, times, humanize._minjerk, _inv_minjerk)

    def _goto(self, t: float, p: Optional[tuple[int, int]], human: bool, rng, i: int):
        """生成器：移到 p（None 不动），返回下一个动作的时刻。p 不在绝对范围就相对闭环（会产出 Segment / Sync）。"""
        if p is None or p == self.cursor:
            return t
        if not self._in_abs(p):
            t = yield from self._rel_to(t, p, human, rng, i)
            return t + (rng.randint(*humanize.CORRECT_GAP) if human else ROBOT_FRAME_MS)
        if human:
            end = self._human_move(t, p, rng)
            return end + rng.randint(*humanize.CORRECT_GAP)
        return self._robot_path(t, [p], ROBOT_SPEED) + ROBOT_FRAME_MS

    # ---- 相对闭环与同步点 ----
    def _flush(self, i: int, sync: bool) -> list[Segment]:
        """把当前段按 MAX_SEG 切出来（记录归第 i 步），开新段（时刻从 0 起）。sync：最后一段后面是同步点。"""
        recs = self.out.recs
        if not recs:
            return []
        self.owner += [i] * (len(recs) - len(self.owner))
        segs = _split(recs, self.owner, self.nsteps, self.area)
        for s in segs:
            for k, r in enumerate(s.records):
                why = hidtl.check(r)
                if why:
                    raise StickError("bad_plan", f"编译自检失败：第 {k + 1} 条记录：{why}")
        if sync:
            segs[-1].sync = True
        self.segments += segs
        self.out = _Out()
        self.owner = []
        self.t = 0
        return segs

    def _sync(self, target: tuple[int, int], i: int, k: int):
        """生成器：先产出已有的段，再产出 Sync，收回实测光标 (x, y) 并返回。"""
        for seg in self._flush(i, True):
            yield seg
        got = yield Sync(target, i, k)
        if got is None:
            raise StickError("bad_args", "同步点要 send((x, y)) 回填光标")
        self.syncs += 1
        return (_round(got[0]), _round(got[1]))

    def _rel_to(self, t: float, p: tuple[int, int], human: bool, rng, i: int, drag_speed: Optional[float] = None):
        """生成器：相对闭环到 p，返回到达后的时刻（新段里的）。
        光标在绝对范围（或未知）且有绝对指针：先绝对移到主屏边缘点（Robot 直接跳、Human 自然移动、拖动按 speed 走）；
        光标已在副屏：从它直接相对走。每步 pointing.next_step → 一段 → Sync → 按实测更新增益，直到到达。"""
        off = self.cursor is not None and not self._in_abs(self.cursor)
        if self.area is not None and not off:
            e = pointing.edge_point(self.area, p)
            if e != self.cursor:
                if drag_speed is not None:
                    t = self._human_trace(t, [e], drag_speed, rng) if human else self._robot_path(t, [e], drag_speed)
                elif human:
                    t = self._human_move(t, e, rng)
                else:
                    t = self._abs(t, e)
                t += ROBOT_FRAME_MS
        cur = self.cursor
        if cur is None:
            cur = yield from self._sync(p, i, -1)
            t = self.out.now
        start, k = cur, 0
        while True:
            ps = pointing.next_step(cur, p, self.gain, k, human, rng)
            if ps is None:
                break
            self._feed_recs(max(_round(t), self.out.now), ps.records)
            self.rel_last = True
            self.last_px = None
            got = yield from self._sync(p, i, k)
            if got == cur and math.hypot(*ps.counts) >= self.gain.min_counts:
                raise StickError("not_reached", f"相对移动 {list(ps.counts)} 计数后光标没动（停在 {list(cur)}）："
                                 "设备可能不在本机，或目标方向上没有相连的显示器",
                                 data={"cursor": list(cur), "target": list(p)})
            self.gain.update(ps.per_frame, ps.counts, (got[0] - cur[0], got[1] - cur[1]))
            cur, k = got, k + 1
            t = self.out.now
        self.cursor = cur
        self.pointing.append({"step": i + 1, "target": list(p), "from": list(start), "steps": k,
                              "error_px": round(math.hypot(cur[0] - p[0], cur[1] - p[1]), 2),
                              "gain": [round(g, 3) for g in self.gain.gains]})
        return t

    def _path(self, t: float, pts: list[tuple[int, int]], speed: float, human: bool, rng, i: int):
        """生成器：拖动时从当前位置沿 pts 走（按住的键保持）。连续落在绝对范围的点一次走完，范围外的点逐个闭环。"""
        k = 0
        while k < len(pts):
            if self._in_abs(pts[k]):
                j = k
                while j < len(pts) and self._in_abs(pts[j]):
                    j += 1
                run = pts[k:j]
                t = self._human_trace(t, run, speed, rng) if human else self._robot_path(t, run, speed)
                k = j
            else:
                t = yield from self._rel_to(t, pts[k], human, rng, i, drag_speed=speed)
                k += 1
        return t

    # ---- 步骤 ----
    def step(self, i: int, s):
        """生成器：编译第 i 步；闭环处产出 Segment / Sync（见 iter_compile）。"""
        style = self._style(s)
        human = isinstance(style, Human) and not isinstance(s, (Wait, Timeline))
        rng = self._rng(style, i) if human else None
        t = self.t
        if human and i > 0:
            t += rng.randint(*style.think)
        if isinstance(s, MoveTo):
            p = self._px(s.at, i)
            if not self._in_abs(p):
                self.t = yield from self._rel_to(t, p, human, rng, i)
            elif human:
                self.t = self._human_move(t, p, rng)
            else:
                self.t = self._robot_path(t, [p], ROBOT_SPEED) + ROBOT_FRAME_MS if p != self.cursor else t
        elif isinstance(s, Click):
            p = self._px(s.at, i) if s.at is not None else None
            if p is None and self.cursor is not None:
                self.points.append(self.cursor)
            t = yield from self._goto(t, p, human, rng, i)     # 先指向，再按修饰键
            code = hidtl.BUTTONS[s.button]
            mods = parse_mods(s.mods)
            t = self._mods_down(t, mods, human, rng)
            if human:
                ev: list = []
                up = humanize._click(ev, _round(t), code, rng)
                for _ in range(s.count - 1):                     # 双击、三击：连击间隔同双击
                    up = humanize._click(ev, up + rng.randint(*humanize.DOUBLE_GAP), code, rng)
                t = up = self._feed(ev)
            else:
                for _ in range(s.count):
                    t = self.out.emit(t, OP_BTN_DOWN, code) + ROBOT_HOLD_MS
                    up = self.out.emit(t, OP_BTN_UP, code)
                    t = up + ROBOT_GAP_MS
            if mods:
                t = self._mods_up(up + self._mod_lag(human, rng), mods, human, rng)
                if not human:
                    t += ROBOT_GAP_MS
            self.t = t
        elif isinstance(s, Drag):
            pts = [self._px(p, i) for p in s.path]
            code = hidtl.BUTTONS[s.button]
            mods = parse_mods(s.mods)
            t = yield from self._goto(t, pts[0], human, rng, i)
            t = self._mods_down(t, mods, human, rng)
            if human:
                t = self.out.emit(t, OP_BTN_DOWN, code) + rng.randint(*humanize.DRAG_PRESS)
                t = (yield from self._path(t, pts[1:], s.speed, True, rng, i)) + rng.randint(*humanize.DRAG_RELEASE)
                up = self.out.emit(t, OP_BTN_UP, code)
            else:
                t = self.out.emit(t, OP_BTN_DOWN, code)
                t = (yield from self._path(t, pts[1:], s.speed, False, None, i)) + ROBOT_FRAME_MS
                up = self.out.emit(t, OP_BTN_UP, code)
            if mods:
                up = self._mods_up(up + self._mod_lag(human, rng), mods, human, rng)
            self.t = up + (rng.randint(*humanize.CORRECT_GAP) if human else ROBOT_GAP_MS)
        elif isinstance(s, Type):
            self.ref += _robot_type_recs(s.text)
            if human:
                recs = humanize.plan_type(s.text, wpm=float(style.wpm), typos=float(style.typos),
                                          seed=rng.randrange(SEED_MAX))
                self.t = self._feed_recs(t, recs)
            else:
                for ch in s.text:
                    code, shift = ASCII[ch]
                    t = self.out.emit(t, OP_KEY_DOWN, code, hidtl.MODS["shift"] if shift else 0) + ROBOT_HOLD_MS
                    t = self.out.emit(t, OP_KEY_UP, code) + ROBOT_GAP_MS
                self.t = t
        elif isinstance(s, Key):
            combos = parse_keys(s.keys, self.plan.keyset)
            self.ref += _robot_key_recs(combos)
            o = self.out
            for n, (mods, code) in enumerate(combos):
                codes = _combo_codes(mods, code)
                if human and n:
                    t += rng.randint(*HUMAN_KEY_GAP)
                for k, c in enumerate(codes):
                    t = o.emit(t, OP_KEY_DOWN, c)
                    if k < len(codes) - 1:
                        t += rng.randint(*humanize.SHIFT_LEAD) if human else ROBOT_FRAME_MS
                t += _dwell(rng) if human else ROBOT_HOLD_MS
                for k, c in enumerate(reversed(codes)):
                    t = o.emit(t, OP_KEY_UP, c)
                    t += rng.randint(*humanize.SHIFT_LAG) if human else ROBOT_FRAME_MS
                if not human:
                    t += ROBOT_GAP_MS - ROBOT_FRAME_MS
            self.t = t
        elif isinstance(s, Scroll):
            p = self._px(s.at, i) if s.at is not None else None
            t = yield from self._goto(t, p, human, rng, i)
            o = self.out
            mods = parse_mods(s.mods)
            t = self._mods_down(t, mods, human, rng)
            dy, dx = s.dy, s.dx
            if human:
                for b, c in [(1 if dy > 0 else -1, 0)] * abs(dy) + [(0, 1 if dx > 0 else -1)] * abs(dx):
                    t = o.emit(t, OP_WHEEL, 0, b, c) + rng.randint(*HUMAN_WHEEL_GAP)
                if mods:
                    t = self._mods_up(o.now + self._mod_lag(True, rng), mods, True, rng)
            else:
                while dy or dx:
                    b, c = max(-127, min(127, dy)), max(-127, min(127, dx))
                    t = o.emit(t, OP_WHEEL, 0, b, c) + ROBOT_FRAME_MS
                    dy, dx = dy - b, dx - c
                if mods:                                         # 最后一格之后已隔 1 帧（ROBOT_MOD_MS）
                    t = self._mods_up(t, mods, False, None) + ROBOT_FRAME_MS
                t += ROBOT_GAP_MS - ROBOT_FRAME_MS
            self.t = t
        elif isinstance(s, Media):
            code = hidtl.MEDIA[s.name.lower()]
            o = self.out
            t = o.emit(t, OP_CONSUMER, code & 0xFF, code >> 8) + (_dwell(rng) if human else ROBOT_HOLD_MS)
            t = o.emit(t, OP_CONSUMER)                           # Consumer 0 = 松开
            self.t = t + (0 if human else ROBOT_GAP_MS)
        elif isinstance(s, Wait):
            o = self.out
            o.pause_to(max(_round(t), o.now) + s.ms)
            self.t = o.now
        elif isinstance(s, Timeline):
            recs = self._timeline_recs(s, i)
            self.ref += recs
            o = self.out
            o.pause_to(max(_round(t), o.now))
            o.raw(recs)
            if any(r.op in (OP_MOVE, OP_ABS_X, OP_MOVETO) for r in recs):
                self.cursor = self.last_px = None
            self.t = o.now + ROBOT_GAP_MS
        else:   # validate 已挡住
            raise StickError("bad_plan", f"第 {i + 1} 步：不认得的步骤 {type(s).__name__}", data={"step": i + 1})

    # ---- 鼠标步骤的修饰键（mods） ----
    @staticmethod
    def _mod_codes(bits: int) -> list[int]:
        """修饰位 → 依次按下的用途码（ctrl shift alt gui，再右侧的）。"""
        return [MOD_KEY0 + i for i in range(8) if bits >> i & 1]

    def _mods_down(self, t: float, bits: int, human: bool, rng) -> float:
        """按下修饰键，返回鼠标动作的时刻。Robot：相邻修饰键、最后一个到鼠标动作各隔 1 帧；
        Human：相邻修饰键隔 SHIFT_LEAD，最后一个到鼠标动作隔 MOD_LEAD。没有修饰键原样返回。"""
        codes = self._mod_codes(bits)
        for k, c in enumerate(codes):
            t = self.out.emit(t, OP_KEY_DOWN, c)
            if k < len(codes) - 1:
                t += rng.randint(*humanize.SHIFT_LEAD) if human else ROBOT_FRAME_MS
            else:
                t += rng.randint(*humanize.MOD_LEAD) if human else ROBOT_MOD_MS
        return t

    def _mods_up(self, t: float, bits: int, human: bool, rng) -> float:
        """反序松开修饰键（t 是第一个松开的时刻），返回最后一个松开的时刻。相邻之间 Robot 隔 1 帧、Human 隔 SHIFT_LAG。"""
        codes = self._mod_codes(bits)
        for k, c in enumerate(reversed(codes)):
            if k:
                t += rng.randint(*humanize.SHIFT_LAG) if human else ROBOT_FRAME_MS
            t = self.out.emit(t, OP_KEY_UP, c)
        return t

    @staticmethod
    def _mod_lag(human: bool, rng) -> int:
        """鼠标动作结束到松开修饰键的间隔。"""
        return rng.randint(*humanize.MOD_LAG) if human else ROBOT_MOD_MS

    def _feed(self, ev: list) -> int:
        """humanize 格式的事件（绝对时刻）按序写出，返回最后时刻。"""
        ev.sort(key=lambda e: (e[0], e[1]))
        for t, _, op, a, b, c in ev:
            self.out.emit(t, op, a, b, c)
        return self.out.now

    def _feed_recs(self, t0: float, recs: list[Rec]) -> int:
        """一段 dt 记录（从 0 起）平移到 t0 写出；NOP 由 _Out 自己按需补。"""
        for ts, r in zip(hidtl.schedule_ms(recs), recs):
            if r.op != OP_NOP:
                self.out.emit(t0 + ts, r.op, r.a, r.b, r.c)
        return self.out.now

    @staticmethod
    def _timeline_recs(s: Timeline, i: int) -> list[Rec]:
        if s.records is not None:
            recs = list(s.records)
        else:
            try:
                recs = hidtl.decode(Path(s.file).read_bytes())
            except (OSError, ValueError) as e:
                raise StickError("bad_plan", f"第 {i + 1} 步：读不了时间线文件 {s.file}：{e}", data={"step": i + 1})
        for k, r in enumerate(recs):
            why = hidtl.check(r)
            if why:
                raise StickError("bad_plan", f"第 {i + 1} 步：第 {k + 1} 条记录：{why}", data={"step": i + 1})
        if not recs:
            raise StickError("bad_plan", f"第 {i + 1} 步：时间线是空的", data={"step": i + 1})
        return recs

    def finish(self) -> None:
        """补松开还按着的键与鼠标键（按全部已切出的段 + 当前段回放），最后一条 RELEASE_ALL。"""
        sim = humanize.simulate([r for s in self.segments for r in s.records] + self.out.recs)
        t = self.t
        for name in sim["held_keys"]:
            code = KEYS[name] if name in KEYS else int(name, 16)
            t = self.out.emit(t, OP_KEY_UP, code) + ROBOT_FRAME_MS
        if sim["held_buttons"]:
            t = self.out.emit(t, OP_BTN_UP, sim["held_buttons"]) + ROBOT_FRAME_MS
        self.out.emit(t, OP_RELEASE_ALL)


def _self_check(recs: list[Rec], ref: list[Rec], end_cursor, area: Optional[Rect]) -> None:
    """拟人只改时间与轨迹，不改结果：回放后文字与 Robot 写法一致、没有残留按键、终点对得上。"""
    def bad(why: str):
        raise StickError("bad_plan", f"编译自检失败：{why}")

    for k, r in enumerate(recs):
        why = hidtl.check(r)
        if why:
            bad(f"第 {k + 1} 条记录：{why}")
    sim = humanize.simulate(recs)
    want = humanize.simulate(ref)["text"]
    if sim["text"] != want:
        bad(f"打出的文字 {sim['text']!r} 与计划 {want!r} 不一致")
    if sim["held_keys"] or sim["held_buttons"]:
        bad(f"结束时还按着 {sim['held_keys']} / 鼠标键 0x{sim['held_buttons']:02X}")
    if end_cursor is not None and area is not None:
        x = last = None
        for r in recs:
            if r.op == OP_ABS_X:
                x = r.a | r.b << 8
            elif r.op == OP_MOVETO:
                last = (x, r.a | r.b << 8)
        if last is not None and last != screen_to_device(*end_cursor, area):
            bad(f"终点 {last} 与计划终点 {list(end_cursor)} 对不上")


def _abs_peak(recs: list[Rec], area: Optional[Rect]) -> Optional[float]:
    """绝对指针的峰值速度（像素/毫秒）。"""
    if area is None:
        return None
    peak = None
    x = prev = None
    for t, r in zip(hidtl.schedule_ms(recs), recs):
        if r.op == OP_ABS_X:
            x = r.a | r.b << 8
        elif r.op == OP_MOVETO and x is not None:
            p = device_to_screen(x, r.a | r.b << 8, area)
            if prev is not None and t > prev[0]:
                v = math.hypot(p[0] - prev[1][0], p[1] - prev[1][1]) / (t - prev[0])
                peak = v if peak is None else max(peak, v)
            prev = (t, p)
    return None if peak is None else round(peak, 3)


def _stats(recs: list[Rec], area: Optional[Rect]) -> dict:
    d = humanize.stats(recs)
    d["peak_speed_px"] = _abs_peak(recs, area)
    return d


def _split(recs: list[Rec], owner: list[int], nsteps: int, area: Optional[Rect]) -> list[Segment]:
    """按 MAX_SEG 拆段：段能保持半满以上就切在步骤边界，否则切满；不把 ABS_X 与 MOVETO 拆开。"""
    bounds = [k for k in range(1, len(recs)) if owner[k] != owner[k - 1]]
    segs = []
    start = 0
    while start < len(recs):
        end = min(len(recs), start + MAX_SEG)
        if end < len(recs):
            j = bisect.bisect_right(bounds, end) - 1
            if j >= 0 and bounds[j] - start >= MAX_SEG // 2:
                end = bounds[j]
            elif recs[end - 1].op == OP_ABS_X:
                end -= 1
        part = recs[start:end]
        segs.append(Segment(part, hidtl.duration_ms(part), (owner[start], min(nsteps, owner[end - 1] + 1)),
                            None, _stats(part, area), owners=list(owner[start:end])))
        start = end
    return segs




def iter_compile(plan: Plan, screen: Screen, caps: Caps, start_cursor: Optional[tuple[int, int]] = None,
                 gain: Optional[GainModel] = None, seed: Optional[int] = None):
    """生成器版编译：逐个 yield Segment（可立即下发）或 Sync（需要回填光标）；return Compiled（汇总，segments 为全部段）。

    协议：
        gen = iter_compile(...); item = next(gen)
        Segment → 下发，item = next(gen)；Sync → 等执行完、读光标，item = gen.send((x, y))；StopIteration.value 是 Compiled。
    指向策略（每个移动目标）：
        - 在 caps.abs_area 内：绝对移动（同第一阶段），不产生 Sync。
        - 在别的显示器、caps.cursor 为真：光标在主屏（或未知）且有 abs_area 时，先绝对移到 pointing.edge_point(abs_area, 目标)
          （Robot 直接跳，Human 自然移动，拖动按 speed 走）；光标已在副屏就从它出发。然后相对闭环：每一步
          pointing.next_step(...) 生成记录 → 作为一段 yield → yield Sync → 收到光标后 gain.update(...) → 下一步，
          直到 next_step 返回 None。没有 abs_area 时从当前光标直接相对闭环；光标未知先 yield Sync(k=-1) 读一次。
        - 都不行：no_pointing（同第一阶段）。
    相对闭环期间按住的鼠标键保持（拖到副屏也可以：drag 的路径点逐个这样走，Robot 修正步也算在路径里）。
    gain：pointing.GainModel，None 时新建；调用方（Session）跨次运行持有同一个，越用越准。
    seed：计划没写种子时用它（执行沿用预编译自动生成的种子，两遍编出同样的拟人时间线）。
    段：Sync 前后必然切段；其余仍按 MAX_SEG 切。最后一批段在自检通过后才产出（没有同步点的计划自检不过就什么都不发）。
    自检（simulate）对整份记录做：最后一次指向是相对闭环时不核对终点坐标，只核对按键配对与文字。
    """
    try:
        plan.validate()
    except StickError as e:
        raise step_one_based(e)
    c = _Compiler(plan, screen, caps, start_cursor, gain, seed)
    for i, s in enumerate(plan.steps):
        try:
            yield from c.step(i, s)
        except StickError as e:
            e.data.setdefault("step", i + 1)
            raise
        c.owner += [i] * (len(c.out.recs) - len(c.owner))
    c.finish()
    tail = c._flush(max(0, len(plan.steps) - 1), False)
    recs = [r for s in c.segments for r in s.records]
    _self_check(recs, c.ref, None if c.rel_last else c.cursor, c.area)
    for seg in tail:
        yield seg
    stats = _stats(recs, c.area)
    stats["segments"] = len(c.segments)
    return Compiled(c.segments, sum(s.planned_ms for s in c.segments), c.cursor, c.seed if c.seed_used else None,
                    c.points, stats, c.syncs, c.pointing)


def compile_plan(plan: Plan, screen: Screen, caps: Caps, start_cursor: Optional[tuple[int, int]] = None,
                 gain: Optional[GainModel] = None, seed: Optional[int] = None) -> Compiled:
    """计划 → 分段的时间线（不碰设备）。dry_run、预编译与测试用：驱动 iter_compile 编完整份计划，
    遇到同步点假设光标恰好到达目标（有同步点时规划时长是估计，stats 标 approx）。
    错误抛 StickError，步骤错误的 data["step"] 是第几步（从 1 起）。

    1. plan.validate()；frame 是 dict 就 screen.frame_from_json()，把 at / path 换成屏幕像素。
    2. 每个点：不在任何显示器 → unreachable_point；不在 caps.abs_area 且读不到本机光标 → no_pointing；
       在副屏且能读光标 → 先绝对移到主屏边缘，再相对闭环（同步点）。
    3. 逐步生成记录：Robot 等速直线 / 固定时序；Human 用 humanize 的模型，种子 = 步骤风格的 seed（或计划的 / 自动生成的）+ 步骤下标。
    4. 结尾补松开还按着的并加一条 RELEASE_ALL。
    5. 自检（humanize.simulate）：文字与 Robot 写法一致、无残留按键、终点对得上，否则 bad_plan「编译自检失败」。
    6. 按 MAX_SEG 拆段（同步点处也切）；planned_ms 用 hidtl.duration_ms（有同步点时是估计）。
    gain 只读：在它的副本上编译，不改调用方的增益。seed：计划没写种子时用它（执行沿用预编译自动生成的种子）。
    """
    g = GainModel.from_dict(gain.to_dict()) if gain is not None else GainModel()
    gen = iter_compile(plan, screen, caps, start_cursor, g, seed)
    send = None
    while True:
        try:
            item = gen.send(send)
        except StopIteration as e:
            comp = e.value
            break
        send = item.target if isinstance(item, Sync) else None
    if comp.syncs:
        comp.stats["approx"] = True
    return comp


compile_plan_s2 = compile_plan   # 旧名，保留兼容
