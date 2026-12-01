"""相对指向：增益模型与闭环策略（docs/sdk.md 第 5 节「指向策略」第二阶段）。

用在两种场合：目标在绝对指针覆盖范围外（副屏），或设备没有绝对指针。只在能读本机光标时可用。
Windows 鼠标加速让「屏幕像素 / HID 计数」随每帧计数变化（11-30 实测：每帧 ≤ 3 计数约 0.72；
拟人速度约 0.5–1.0；单帧 100 计数约 2.5），所以按每帧计数分档记增益，每次实测后更新。
纯函数与数据，不碰设备与屏幕。
"""
from __future__ import annotations

import math
import random
from dataclasses import dataclass, field
from typing import Optional

from stick.client import StickError
from stick.hidtl import DT_MAX, FRAME_MIN_MS, OP_MOVE, OP_NOP, Rec

from . import humanize
from .screen import Rect

# 策略参数
BALLISTIC_PER_FRAME = 8     # Robot 大幅移动：每帧最多几个计数
FINE_PER_FRAME = 3          # 修正：每帧最多几个计数
FRAME_MS = 8
TOL_PX = 1                  # 到达容差（像素，两轴各自）
MAX_STEPS = 6               # 一次指向最多几步（大幅 + 修正）
EDGE_INSET = 2              # 从绝对区域出发时，边缘点往里收几个像素
HUMAN_FIT_TRIES = 4         # Human 大幅移动：计数与所在档增益对齐最多试几次
STEP_MAX = 127              # 单帧单轴计数上限（hidtl.check）


@dataclass
class GainModel:
    """按每帧计数分档的增益（像素 / 计数）。bounds[i] 是第 i 档每帧计数的上限（含），最后一档无上限。"""
    bounds: tuple[int, ...] = (3, 8, 20)
    gains: list[float] = field(default_factory=lambda: [0.72, 0.9, 1.6, 2.5])
    alpha: float = 0.4          # 指数平均的新值权重
    min_counts: int = 8         # 这一步计数（欧氏长度）至少这么多才用来更新
    lo: float = 0.2
    hi: float = 5.0

    def bucket(self, per_frame: float) -> int:
        """per_frame ≤ bounds[i] 的第一个 i；都超过就是最后一档。"""
        for i, b in enumerate(self.bounds):
            if per_frame <= b:
                return i
        return len(self.bounds)

    def gain(self, per_frame: float) -> float:
        return self.gains[self.bucket(per_frame)]

    def update(self, per_frame: float, counts: tuple[int, int], moved_px: tuple[int, int]) -> None:
        """只在 |counts| ≥ min_counts、且实际位移与计数同向（点积 > 0）时更新：g_new = |moved| / |counts|，
        夹到 [lo, hi]，再按 alpha 平滑进该档。"""
        n = math.hypot(*counts)
        if n < self.min_counts or counts[0] * moved_px[0] + counts[1] * moved_px[1] <= 0:
            return
        g = min(max(math.hypot(*moved_px) / n, self.lo), self.hi)
        i = self.bucket(per_frame)
        self.gains[i] = (1 - self.alpha) * self.gains[i] + self.alpha * g

    def to_dict(self) -> dict:
        return {"bounds": list(self.bounds), "gains": list(self.gains), "alpha": self.alpha,
                "min_counts": self.min_counts, "lo": self.lo, "hi": self.hi}

    @staticmethod
    def from_dict(d: dict) -> "GainModel":
        """to_dict 的逆；缺的键用默认值。档数对不上报 bad_args。"""
        m = GainModel()
        bounds = tuple(int(b) for b in d.get("bounds", m.bounds))
        gains = [float(g) for g in d.get("gains", m.gains)]
        if len(gains) != len(bounds) + 1:
            raise StickError("bad_args", f"gains 要比 bounds 多一档（{len(gains)} vs {len(bounds)}）")
        return GainModel(bounds=bounds, gains=gains, alpha=float(d.get("alpha", m.alpha)),
                         min_counts=int(d.get("min_counts", m.min_counts)),
                         lo=float(d.get("lo", m.lo)), hi=float(d.get("hi", m.hi)))


def edge_point(area: Rect, target: tuple[int, int]) -> tuple[int, int]:
    """area 里离 target 最近的点，再往 area 内收 EDGE_INSET 像素（target 在 area 内就原样返回）。
    right / bottom 不含；某轴太窄收不下就取该轴中心。"""
    x, y = target
    if area.contains(x, y):
        return (int(x), int(y))

    def axis(v: float, lo: int, hi: int) -> int:       # hi 不含
        a, b = lo + EDGE_INSET, hi - 1 - EDGE_INSET
        if a > b:
            return (lo + hi) // 2
        return int(min(max(round(v), a), b))

    return (axis(x, area.left, area.right), axis(y, area.top, area.bottom))


def _to_counts(px: float, g: float) -> int:
    """像素 → 计数：四舍五入，非零位移至少 1 计数。"""
    c = round(px / g)
    if c == 0 and px != 0:
        c = 1 if px > 0 else -1
    return int(c)


def _lead(recs: list[Rec], extra: int) -> list[Rec]:
    """第一条记录前再等 extra 毫秒（超过 DT_MAX 拆 NOP）。"""
    if not recs or extra <= 0:
        return recs
    dt = recs[0].dt + extra
    out: list[Rec] = []
    while dt > DT_MAX:
        out.append(Rec(DT_MAX, OP_NOP))
        dt -= DT_MAX
    r = recs[0]
    out.append(Rec(dt, r.op, r.a, r.b, r.c))
    return out + recs[1:]


def _split(cx: int, cy: int, per_frame: int, frame_ms: int, first_dt: int) -> list[Rec]:
    """总计数 (cx, cy) 均分成每帧两轴各 ≤ per_frame 的 OP_MOVE；整数增量为 0 的帧不发、时间并入下一帧。"""
    n = -(-max(abs(cx), abs(cy)) // per_frame)
    out: list[Rec] = []
    wait = 0
    for j in range(n):
        ix = cx * (j + 1) // n - cx * j // n
        iy = cy * (j + 1) // n - cy * j // n
        wait += frame_ms if j else 0
        if ix == 0 and iy == 0:
            continue
        out.append(Rec(wait, OP_MOVE, 0, ix, iy))
        wait = 0
    return _lead(out, first_dt)


def rel_moves(dx_px: float, dy_px: float, gain: GainModel, per_frame: int, frame_ms: int = FRAME_MS,
              first_dt: int = 0) -> tuple[list[Rec], tuple[int, int]]:
    """Robot：像素位移 → 计数（÷ gain.gain(per_frame)，四舍五入；非零位移至少 1 计数），按每帧不超过 per_frame 均分成
    OP_MOVE 记录（第一条 dt=first_dt，其余 frame_ms；整数增量为 0 的帧不发、时间并入下一帧）。
    返回 (记录, 总计数)。位移为 0 → ([], (0, 0))。per_frame 夹到 1–127，frame_ms 至少 FRAME_MIN_MS。"""
    per_frame = min(max(int(per_frame), 1), STEP_MAX)
    frame_ms = max(int(frame_ms), FRAME_MIN_MS)
    g = gain.gain(per_frame)
    cx, cy = _to_counts(dx_px, g), _to_counts(dy_px, g)
    if cx == 0 and cy == 0:
        return [], (0, 0)
    return _split(cx, cy, per_frame, frame_ms, first_dt), (cx, cy)


def _human_plan(cx: int, cy: int, seed: int) -> list[Rec]:
    ev: list = []
    humanize._move(ev, 0, cx, cy, None, random.Random(seed))
    return humanize._finish(ev)


def _avg_per_frame(recs: list[Rec], counts: tuple[int, int]) -> float:
    frames = sum(1 for r in recs if r.op == OP_MOVE)
    return math.hypot(*counts) / frames if frames else 0.0


def human_rel_moves(dx_px: float, dy_px: float, gain: GainModel, rng: random.Random,
                    first_dt: int = 0) -> tuple[list[Rec], tuple[int, int], float]:
    """Human：用 stick_sdk.humanize 的移动模型（Fitts 时长、最小加加速度、弧度、微抖、过冲）在计数空间生成轨迹。
    计数 = 像素 ÷ 该轨迹平均每帧计数所在档的增益：先按 gain.gain(BALLISTIC_PER_FRAME) 估，生成后用实际平均每帧计数
    重算，直到所用的档与轨迹实际所在的档一致（最多 HUMAN_FIT_TRIES 次；每次用同一个子种子，只有计数在变）。
    返回 (记录, 总计数, 平均每帧计数 = 总计数欧氏长度 / 发帧数)——平均每帧计数给 GainModel.update 定档用。"""
    seed = rng.getrandbits(64)
    b = gain.bucket(BALLISTIC_PER_FRAME)
    tried: set[int] = set()
    recs: list[Rec] = []
    counts, avg = (0, 0), 0.0
    for _ in range(HUMAN_FIT_TRIES):
        g = gain.gains[b]
        counts = (_to_counts(dx_px, g), _to_counts(dy_px, g))
        if counts == (0, 0):
            return [], (0, 0), 0.0
        recs = _human_plan(*counts, seed)
        avg = _avg_per_frame(recs, counts)
        tried.add(b)
        nb = gain.bucket(avg)
        if nb == b or nb in tried:     # 对齐了，或在两档间来回（取当前这一档）
            break
        b = nb
    return _lead(recs, first_dt), counts, avg


@dataclass
class PointStep:
    """一步相对移动的规划，执行后由调用方回填实测光标。"""
    records: list[Rec]
    counts: tuple[int, int]
    per_frame: float
    target: tuple[int, int]


def next_step(cur: tuple[int, int], target: tuple[int, int], gain: GainModel, k: int,
              human: bool = False, rng: Optional[random.Random] = None, first_dt: int = 0) -> Optional[PointStep]:
    """闭环的下一步：两轴误差都 ≤ TOL_PX 返回 None；k 是第几步（0 = 大幅移动）。
    k=0：Robot 用 BALLISTIC_PER_FRAME，Human 用 human_rel_moves；k ≥ 1：修正，Robot / Human 都用 FINE_PER_FRAME
    （Human 修正也慢而短，帧间隔取 humanize.FRAME_MS 内的随机值）。k ≥ MAX_STEPS 抛 StickError("not_reached")。
    PointStep.per_frame：Robot 是每帧上限（定档与规划用的是同一档），Human 大幅移动是实际平均每帧计数。"""
    ex, ey = target[0] - cur[0], target[1] - cur[1]
    if abs(ex) <= TOL_PX and abs(ey) <= TOL_PX:
        return None
    if k >= MAX_STEPS:
        raise StickError("not_reached", f"{MAX_STEPS} 步后还差 {round(math.hypot(ex, ey))} 像素",
                         data={"cursor": list(cur), "target": list(target)})
    if human and rng is None:
        rng = random.Random()
    if k == 0 and human:
        recs, counts, pf = human_rel_moves(ex, ey, gain, rng, first_dt=first_dt)
    else:
        pf = BALLISTIC_PER_FRAME if k == 0 else FINE_PER_FRAME
        frame_ms = rng.randint(*humanize.FRAME_MS) if human else FRAME_MS
        recs, counts = rel_moves(ex, ey, gain, pf, frame_ms=frame_ms, first_dt=first_dt)
    return PointStep(recs, counts, float(pf), (int(target[0]), int(target[1])))

