"""相对指向：增益模型、边缘点、相对移动记录、闭环下一步。纯函数，不碰设备与光标。"""
import math
import random

import pytest

from stick import hidtl
from stick.client import StickError
from stick.hidtl import OP_MOVE, OP_NOP
from stick_sdk import humanize as h
from stick_sdk import pointing as P
from stick_sdk.screen import Rect


def _total(recs):
    return (sum(r.b for r in recs if r.op == OP_MOVE), sum(r.c for r in recs if r.op == OP_MOVE))


def _valid(recs):
    for i, r in enumerate(recs):
        assert hidtl.check(r) is None, (i, r, hidtl.check(r))
    hidtl.encode(recs)


# ---- GainModel ----

def test_bucket_and_gain():
    g = P.GainModel()
    assert [g.bucket(v) for v in (0, 1, 3, 3.01, 8, 8.5, 20, 21, 500)] == [0, 0, 0, 1, 1, 2, 2, 3, 3]
    assert g.gain(2) == 0.72 and g.gain(100) == 2.5


def test_update_conditions():
    g = P.GainModel()
    g.update(2, (5, 0), (50, 0))                      # |counts| < min_counts：不更新
    assert g.gains == P.GainModel().gains
    g.update(2, (10, 0), (-7, 0))                     # 反向：不更新
    g.update(2, (10, 0), (0, 7))                      # 垂直（点积 0）：不更新
    assert g.gains == P.GainModel().gains
    g.update(2, (6, 6), (6, 6))                       # |counts| = 8.49 ≥ 8：g_new = 1.0
    assert g.gains[0] == pytest.approx(0.6 * 0.72 + 0.4 * 1.0)
    assert g.gains[1:] == P.GainModel().gains[1:]


def test_update_clamp_and_smoothing():
    g = P.GainModel()
    g.update(100, (10, 0), (1000, 0))                 # 100 → 夹到 hi = 5
    assert g.gains[3] == pytest.approx(0.6 * 2.5 + 0.4 * 5.0)
    g.update(5, (100, 0), (1, 0))                     # 0.01 → 夹到 lo = 0.2
    assert g.gains[1] == pytest.approx(0.6 * 0.9 + 0.4 * 0.2)
    g = P.GainModel()
    for _ in range(30):
        g.update(10, (100, 0), (120, 0))
    assert g.gains[2] == pytest.approx(1.2, abs=1e-4)  # 反复同样的实测收敛到该值


def test_dict_roundtrip():
    g = P.GainModel()
    g.update(10, (100, 30), (130, 40))
    d = g.to_dict()
    g2 = P.GainModel.from_dict(d)
    assert g2 == g and g2.to_dict() == d and isinstance(g2.bounds, tuple)
    g2.gains[0] = 9                                   # 不共享列表
    assert g.gains[0] != 9
    assert P.GainModel.from_dict({}) == P.GainModel()
    with pytest.raises(StickError) as e:
        P.GainModel.from_dict({"bounds": [3], "gains": [1.0]})
    assert e.value.code == "bad_args"


# ---- edge_point ----

AREA = Rect(0, 0, 1920, 1080)


@pytest.mark.parametrize("target,want", [
    ((2500, 700), (1917, 700)),        # 右
    ((-300, 500), (2, 500)),           # 左
    ((800, -50), (800, 2)),            # 上
    ((800, 1080), (800, 1077)),        # 下（bottom 不含）
    ((1920, 1079), (1917, 1077)),      # 右下角外
    ((5000, -5000), (1917, 2)),        # 右上角外
    ((2500, 1079), (1917, 1077)),      # 夹到边上的那一轴也往里收
])
def test_edge_point_outside(target, want):
    p = P.edge_point(AREA, target)
    assert p == want and AREA.contains(*p)


def test_edge_point_inside_and_tiny():
    assert P.edge_point(AREA, (0, 0)) == (0, 0)
    assert P.edge_point(AREA, (1919, 1079)) == (1919, 1079)
    assert P.edge_point(Rect(10, 10, 13, 100), (50, 200)) == (11, 97)   # 宽 3 收不下：x 取中心
    assert P.edge_point(Rect(-1920, 0, 0, 1080), (100, 500)) == (-3, 500)


# ---- rel_moves ----

@pytest.mark.parametrize("dx,dy,pf", [(100, 0, 8), (-250, 37, 8), (17, -230, 3), (1, 1, 3), (0.3, -0.2, 3),
                                      (4000, -3000, 127), (-5, 0, 200)])
def test_rel_moves_exact_and_capped(dx, dy, pf):
    g = P.GainModel()
    recs, counts = P.rel_moves(dx, dy, g, pf, first_dt=17)
    cap = min(pf, 127)
    gg = g.gain(cap)
    want = tuple(int(round(v / gg)) or (0 if v == 0 else (1 if v > 0 else -1)) for v in (dx, dy))
    assert counts == want and _total(recs) == counts
    assert all(r.op == OP_MOVE and abs(r.b) <= cap and abs(r.c) <= cap and (r.b or r.c) for r in recs)
    assert recs[0].dt == 17 and all(r.dt == P.FRAME_MS for r in recs[1:])
    _valid(recs)


def test_rel_moves_zero_and_frame_floor():
    assert P.rel_moves(0, 0, P.GainModel(), 8) == ([], (0, 0))
    recs, _ = P.rel_moves(100, 0, P.GainModel(), 3, frame_ms=1)
    assert all(r.dt >= hidtl.FRAME_MIN_MS for r in recs[1:])
    recs, _ = P.rel_moves(10, 0, P.GainModel(), 3, first_dt=12000)  # 超过 DT_MAX 拆 NOP
    assert [r.op for r in recs[:3]] == [OP_NOP, OP_NOP, OP_MOVE] and sum(r.dt for r in recs[:3]) == 12000
    _valid(recs)


# ---- human_rel_moves ----

@pytest.mark.parametrize("dx,dy", [(2400, 600), (-300, 40), (12, -5), (1, 0)])
def test_human_rel_moves_reproducible_exact(dx, dy):
    g = P.GainModel()
    a = P.human_rel_moves(dx, dy, g, random.Random(7), first_dt=30)
    b = P.human_rel_moves(dx, dy, g, random.Random(7), first_dt=30)
    assert a == b
    recs, counts, pf = a
    assert _total(recs) == counts == tuple(h.simulate(recs)["move"])
    assert all(abs(r.b) <= 127 and abs(r.c) <= 127 for r in recs)
    frames = sum(1 for r in recs if r.op == OP_MOVE)
    assert pf == pytest.approx(math.hypot(*counts) / frames)
    assert recs[0].dt >= 30
    _valid(recs)
    c = P.human_rel_moves(dx, dy, g, random.Random(8))
    assert abs(dx) < 50 or c[0] != recs


def test_human_rel_moves_bucket_consistent():
    """计数按轨迹实际所在档的增益算（长距离不会用错档）。"""
    g = P.GainModel()
    for seed in range(10):
        recs, counts, pf = P.human_rel_moves(2400, 600, g, random.Random(seed))
        gg = g.gain(pf)
        assert counts == (round(2400 / gg), round(600 / gg))


def test_human_rel_moves_zero():
    assert P.human_rel_moves(0, 0, P.GainModel(), random.Random(1)) == ([], (0, 0), 0.0)


# ---- next_step ----

def test_next_step_arrived():
    g = P.GainModel()
    assert P.next_step((100, 100), (100, 100), g, 0) is None
    assert P.next_step((100, 100), (101, 99), g, 3, human=True) is None
    assert P.next_step((100, 100), (101, 99), g, P.MAX_STEPS) is None    # 到了就不算超步
    assert P.next_step((100, 100), (102, 100), g, 0) is not None


@pytest.mark.parametrize("human", [False, True])
def test_next_step_caps(human):
    g = P.GainModel()
    s0 = P.next_step((0, 0), (800, -300), g, 0, human=human, rng=random.Random(3))
    assert s0.target == (800, -300) and _total(s0.records) == s0.counts
    lim = 127 if human else P.BALLISTIC_PER_FRAME
    assert all(abs(r.b) <= lim and abs(r.c) <= lim for r in s0.records if r.op == OP_MOVE)
    if not human:
        assert s0.per_frame == P.BALLISTIC_PER_FRAME
        assert any(abs(r.b) == P.BALLISTIC_PER_FRAME for r in s0.records)
    for k in (1, 2, P.MAX_STEPS - 1):
        s = P.next_step((0, 0), (40, -25), g, k, human=human, rng=random.Random(3), first_dt=50)
        assert s.per_frame == P.FINE_PER_FRAME and s.records[0].dt == 50
        assert all(abs(r.b) <= P.FINE_PER_FRAME and abs(r.c) <= P.FINE_PER_FRAME for r in s.records)
        assert _total(s.records) == s.counts
        _valid(s.records)


def test_next_step_not_reached():
    with pytest.raises(StickError) as e:
        P.next_step((0, 0), (10, 0), P.GainModel(), P.MAX_STEPS)
    assert e.value.code == "not_reached" and f"{P.MAX_STEPS} 步后还差 10 像素" in e.value.message


# ---- 模拟闭环 ----

class FakeCursor:
    """带非线性加速的假光标：每帧位移 × f(该帧计数欧氏长度)，内部保留亚像素，读出取整。"""

    def __init__(self, x, y):
        self.x, self.y = float(x), float(y)

    @staticmethod
    def accel(m):
        return 0.72 if m <= 3 else min(0.72 + 0.09 * (m - 3), 2.5)

    def play(self, recs):
        for r in recs:
            if r.op == OP_MOVE:
                f = self.accel(math.hypot(r.b, r.c))
                self.x += r.b * f
                self.y += r.c * f

    def read(self):
        return (round(self.x), round(self.y))


def _point(gain, start, target, human, seed):
    cur = FakeCursor(*start)
    pos = cur.read()
    rng = random.Random(seed)
    for k in range(P.MAX_STEPS + 1):
        step = P.next_step(pos, target, gain, k, human=human, rng=rng)
        if step is None:
            return k, pos
        cur.play(step.records)
        new = cur.read()
        gain.update(step.per_frame, step.counts, (new[0] - pos[0], new[1] - pos[1]))
        pos = new
    raise AssertionError("next_step 应在超步时抛 not_reached")


@pytest.mark.parametrize("human", [False, True])
def test_closed_loop_to_secondary(human):
    gain = P.GainModel()
    target = (2500, 700)
    k1, p1 = _point(gain, (100, 100), target, human, seed=1)
    k2, p2 = _point(gain, (100, 100), target, human, seed=1)
    for k, p in ((k1, p1), (k2, p2)):
        assert k <= P.MAX_STEPS
        assert abs(p[0] - target[0]) <= P.TOL_PX and abs(p[1] - target[1]) <= P.TOL_PX
    assert k2 <= k1
    gain2 = P.GainModel.from_dict(gain.to_dict())                     # 存下来再用同样有效
    k3, _ = _point(gain2, (100, 100), target, human, seed=1)
    assert k3 <= k1
    print(f"human={human} steps: {k1} -> {k2} -> {k3}, gains={[round(g, 3) for g in gain.gains]}")
