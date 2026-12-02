"""拟人输入模型（sdk/docs/sdk.md 第 5a 节）：把意图（打一段字、移到某处、点一下、拖一下）规划成硬件层的时间线记录
（docs/interfaces.md 第 8 节「时间线」）。对外的入口只有计划的 style（Human）；本模块的函数也可以单独调用、单独测试。

纯函数：给了种子结果完全相同（只用 random.Random(seed)）。时间单位毫秒，鼠标位移单位 HID 计数（不是像素）。
做法：先按绝对时刻生成事件，排好序再转成 dt；相邻帧间隔不小于 hidtl.FRAME_MIN_MS，超过 DT_MAX 的停顿拆 NOP，
所以规划时长 = hidtl.duration_ms = 设备实际执行时长。
"""
from __future__ import annotations

import math
import random
import statistics
from typing import Iterator, Optional

from stick import hidtl
from stick.client import StickError
from stick.hidtl import (ASCII, BUTTONS, CHAR_OF, DT_MAX, FRAME_MIN_MS, FRAME_OPS, KEYS, MOD_MAX, MOD_MIN,
                    OP_BTN_DOWN, OP_BTN_UP, OP_KEY_DOWN, OP_KEY_UP, OP_MOVE, OP_NOP, OP_WHEEL, Rec)

# ---- 键盘模型（毫秒） ----
DWELL_MEDIAN, DWELL_SIGMA = 90.0, 0.25     # 按住时长：对数正态
DWELL_MIN, DWELL_MAX = 40, 200
FLIGHT_SIGMA = 0.35                        # 键间隔（按下到下一键按下）：对数正态，均值由 wpm 定
FLIGHT_MIN, FLIGHT_MAX = 30, 2000
CHARS_PER_WORD = 5
WPM_MIN, WPM_MAX = 5.0, 250.0
AFTER_SPACE = 1.25                         # 词边界后（空格、Tab）键间隔放大倍数
AFTER_PUNCT = 1.6                          # 标点后
AFTER_NEWLINE = 2.2                        # 换行后
SHIFT_SLOW = 1.15                          # 要先按 Shift 的字符
PUNCT = frozenset(".,;:!?")
THINK_P, THINK_MS = 0.03, (200, 600)       # 偶尔的思考停顿
SHIFT_LEAD = (20, 60)                      # Shift 先于字母按下
SHIFT_LAG = (10, 50)                       # 字母松开后再松 Shift
SHIFT_GAP = 8                              # Shift 松开到下一键按下至少
SAME_KEY_GAP = (20, 45)                    # 同一个键连按：松开到再按下
MAX_HELD = 2                               # 同时按住的普通键上限
TYPOS_MAX = 0.2
TYPO_PAUSE = (150, 400)                    # 打错键松开后发现、再退格
TYPO_RESUME = (1.0, 1.3)                   # 退格后接着打的键间隔倍数
# 双字母节奏（按美式 QWERTY 指法；DIGRAPH = False 关掉）
DIGRAPH = True
ALT_HAND = 0.87                            # 左右手交替
SAME_FINGER = (1.3, 1.4, 1.5)              # 同一根手指按不同的键：按跨排数 0 / 1 / ≥2
COMMON_BIGRAM = 0.85                       # 常见英文双字母再乘
BIGRAMS = frozenset("th he in er an re on at en nd ti es or te of ed is it al ar st to nt ng se ha as ou io "
                    "le ve co me de hi ri ro ic ne ea ra ce".split())
# 晚发现的打错（LATE_P = 0 关掉）：打错后先再打几个正确字符（不跨换行）才发现，再连删重打
LATE_P = 0.35
LATE_EXTRA = (1, 3)                        # 发现前多打的正确字符数
LATE_PAUSE = (200, 500)                    # 发现前的停顿
BS_GAP = (60, 110)                         # 连删：退格按下到下一次按下
BS_HOLD = (40, 70)                         # 连删：退格按住
BS_RELEASE = 15                            # 连删：松开到再按下至少

# ---- 鼠标模型（毫秒 / HID 计数） ----
FITTS_A, FITTS_B, FITTS_W = 90.0, 130.0, 20.0
MOVE_MS_MIN, MOVE_MS_MAX = 120, 1500
MOVE_MS_VAR = (0.9, 1.12)                  # Fitts 时长的随机倍数
MS_RANGE = (10, 10000)                     # plan_move 的 ms 参数范围
MOVE_LIMIT = 32767                         # plan_move 的 |dx|、|dy| 上限
FRAME_MS = (7, 9)                          # 移动帧间隔
FRAME_STEP = 120                           # 自适应帧间隔时每帧目标位移（再大就拆帧，单帧 ≤ 127）
ARC = (0.05, 0.15)                         # 贝塞尔控制点垂直偏移 / 距离
CORRECT_ARC = (0.0, 0.05)
JITTER_REL, JITTER_MIN, JITTER_MAX = 0.003, 0.2, 1.5   # 位置抖动标准差（计数），两端为 0
# 相关抖动（JITTER_CORRELATED = False 退回逐帧独立的白噪声）：生理震颤 + 缓慢漂移，总标准差仍是上面的 sig
JITTER_CORRELATED = True
TREMOR_N = (2, 3)                          # 每个轴的震颤分量数
TREMOR_HZ = (8.0, 12.0)
TREMOR_SHARE = 0.6                         # 震颤占的标准差比例（方差 0.36）
DRIFT_HZ = (1.0, 3.0)                      # 漂移：一阶低通的截止频率
DRIFT_SHARE = 0.8                          # 漂移占的标准差比例（方差 0.64）
OVERSHOOT_D, OVERSHOOT_P = 300, 0.6        # 远距离过冲：距离门槛、概率
OVERSHOOT = (0.03, 0.08)                   # 过冲比例
CORRECT_GAP = (30, 90)                     # 过冲后停顿再修正
STEP_MAX = 127

# ---- 鼠标键（毫秒） ----
CLICK_HOLD = (60, 130)
DOUBLE_GAP = (70, 180)                     # 双击：第一次松开到第二次按下
DOUBLE_CLICK_MS = 500                      # simulate 判双击（Windows 默认）
DRAG_PRESS = (80, 150)                     # 按下后停顿再拖
DRAG_RELEASE = (50, 120)                   # 拖到后停顿再松开
DRAG_SLOW = (1.3, 1.6)                     # 拖动比普通移动慢
DRAG_MS_MIN, DRAG_MS_MAX = 200, 2500
MOD_LEAD = (40, 90)                        # 鼠标步骤带修饰键（ctrl+点击等）：最后一个修饰键按下到鼠标动作
MOD_LAG = (30, 80)                         # 鼠标动作结束到松开修饰键

LSHIFT = KEYS["LSHIFT"]
BACKSPACE = KEYS["BACKSPACE"]
SHIFT_BITS = hidtl.MODS["shift"] | hidtl.MODS["rshift"]
KEY_NAME = {v: k for k, v in KEYS.items()}
BUTTON_NAME = {v: k for k, v in BUTTONS.items()}

# QWERTY 相邻键（按用途码）：同排左右，上排同位与右一位，下排左一位与同位
_ROWS = ["1234567890-=", "qwertyuiop[]", "asdfghjkl;'", "zxcvbnm,./"]
NEIGHBORS: dict[int, tuple[int, ...]] = {}
for _r, _row in enumerate(_ROWS):
    for _j, _ch in enumerate(_row):
        _near = [(_r, _j - 1), (_r, _j + 1), (_r - 1, _j), (_r - 1, _j + 1), (_r + 1, _j - 1), (_r + 1, _j)]
        NEIGHBORS[ASCII[_ch][0]] = tuple(ASCII[_ROWS[r][j]][0] for r, j in _near
                                         if 0 <= r < len(_ROWS) and 0 <= j < len(_ROWS[r]))

# 美式 QWERTY 指法（按用途码）：(手 L/R, 手指 0 小指…3 食指, 排 0 数字…3 下排)；空格是拇指，不在表里
_FINGER_KEYS = {("L", 0): "`1qaz", ("L", 1): "2wsx", ("L", 2): "3edc", ("L", 3): "45rtfgvb",
                ("R", 3): "67yuhjnm", ("R", 2): "8ik,", ("R", 1): "9ol.", ("R", 0): "0-=p[]\\;'/"}
FINGER: dict[int, tuple[str, int, int]] = {KEYS["TAB"]: ("L", 0, 1), KEYS["ENTER"]: ("R", 0, 2)}
for (_hand, _f), _chars in _FINGER_KEYS.items():
    for _ch in _chars:
        _row = next((r for r, row in enumerate(_ROWS) if _ch in row), 0 if _ch == "`" else 1)
        FINGER[ASCII[_ch][0]] = (_hand, _f, _row)


# ---- 公共 ----

def _rng(seed: Optional[int]) -> random.Random:
    if seed is not None and (isinstance(seed, bool) or not isinstance(seed, int)):
        raise StickError("bad_args", "seed 要是整数")
    return random.Random(seed)


def _num(v, name: str, lo: float, hi: float) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not lo <= v <= hi:
        raise StickError("bad_args", f"{name} 要在 {lo:g}–{hi:g}")
    return float(v)


def _int(v, name: str, lo: int, hi: int) -> int:
    if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
        raise StickError("bad_args", f"{name} 要是 {lo}–{hi} 的整数")
    return v


def _button(name: str) -> int:
    code = BUTTONS.get(name.lower()) if isinstance(name, str) else None
    if code is None:
        raise StickError("bad_action", f"鼠标键 {name!r} 认不出，只认 {' / '.join(BUTTONS)}")
    return code


def _emit(ev: list, t: float, op: int, a: int = 0, b: int = 0, c: int = 0) -> None:
    ev.append((round(t), len(ev), op, a, b, c))


def _finish(ev: list) -> list[Rec]:
    """事件（绝对时刻）→ 记录（dt）：排序、帧间隔补到下限、长停顿拆 NOP。"""
    if not ev:
        return []
    ev.sort(key=lambda e: (e[0], e[1]))
    now = min(0, ev[0][0])
    last_frame = None
    out: list[Rec] = []
    for t, _, op, a, b, c in ev:
        t = max(t, now)
        if op != OP_NOP and last_frame is not None:
            t = max(t, last_frame + FRAME_MIN_MS)
        dt = t - now
        while dt > DT_MAX:
            out.append(Rec(DT_MAX, OP_NOP))
            dt -= DT_MAX
        out.append(Rec(dt, op, a, b, c))
        now = t
        if op != OP_NOP:
            last_frame = t
    return out


def _timeline(recs: list[Rec]) -> Iterator[tuple[int, Rec]]:
    """按设备语义给每条记录算执行时刻（与 hidtl.duration_ms 同一套）。"""
    t = 0
    last_frame = None
    for r in recs:
        t += r.dt
        if r.op in FRAME_OPS:
            if last_frame is not None and t - last_frame < FRAME_MIN_MS:
                t = last_frame + FRAME_MIN_MS
            last_frame = t
        yield t, r


# ---- 键盘 ----

def _flight_factor(text: str, keys: list[tuple[int, bool]], i: int) -> float:
    prev = text[i - 1]
    f = 1.0
    if prev == "\n":
        f = AFTER_NEWLINE
    elif prev in PUNCT:
        f = AFTER_PUNCT
    elif prev in " \t":
        f = AFTER_SPACE
    if keys[i][1] and not keys[i - 1][1]:
        f *= SHIFT_SLOW
    if DIGRAPH:
        f *= _digraph(text, keys, i)
    return f


def _digraph(text: str, keys: list[tuple[int, bool]], i: int) -> float:
    """相邻两键的指法倍数：交替手更快、同指不同键更慢（跨排越多越慢），常见双字母再快一点；同一个键连按另有规则。"""
    ka, kb = keys[i - 1][0], keys[i][0]
    a, b = FINGER.get(ka), FINGER.get(kb)
    f = 1.0
    if a and b and ka != kb:
        if a[0] != b[0]:
            f = ALT_HAND
        elif a[1] == b[1]:
            f = SAME_FINGER[min(abs(a[2] - b[2]), len(SAME_FINGER) - 1)]
    if text[i - 1:i + 1].lower() in BIGRAMS:
        f *= COMMON_BIGRAM
    return f


def _late_extra(text: str, i: int, rng: random.Random) -> int:
    """第 i 个字符打错后，发现前再多打几个正确字符（不跨换行、不过末尾）；0 = 立刻发现。"""
    if not LATE_P or rng.random() >= LATE_P:
        return 0
    k = rng.randint(*LATE_EXTRA)
    n = 0
    while n < k and i + 1 + n < len(text) and text[i + 1 + n] != "\n":
        n += 1
    return n


def plan_type(text: str, *, wpm: float = 55.0, typos: float = 0.0, seed: Optional[int] = None) -> list[Rec]:
    """打一段字：按住时长、键间隔（含指法双字母节奏）、词间停顿、真按 Shift、快打时键重叠；
    typos > 0 时偶尔打错再退格改正，部分打错晚几个字符才发现、连删重打。"""
    if not isinstance(text, str):
        raise StickError("bad_args", "text 要是字符串")
    for i, ch in enumerate(text):
        if ch not in ASCII:
            raise StickError("bad_action", f"第 {i + 1} 个字符 {ch!r} 打不出（只认 ASCII 可打印字符、\\n、\\t，美式布局）。{hidtl.TEXT_HINT}")
    wpm = _num(wpm, "wpm", WPM_MIN, WPM_MAX)
    typos = _num(typos, "typos", 0.0, TYPOS_MAX)
    rng = _rng(seed)
    if not text:
        return []

    keys = [ASCII[ch] for ch in text]
    factors = [1.0] + [_flight_factor(text, keys, i) for i in range(1, len(text))]
    mean_f = sum(factors[1:]) / (len(text) - 1) if len(text) > 1 else 1.0
    base = 60000.0 / (wpm * CHARS_PER_WORD) / mean_f       # 让整体节奏对得上 wpm（不含思考停顿与打错）
    lognorm_mean = math.exp(FLIGHT_SIGMA ** 2 / 2)

    def flight(f: float) -> int:
        v = rng.lognormvariate(math.log(base * f / lognorm_mean), FLIGHT_SIGMA)
        v = min(max(v, FLIGHT_MIN), FLIGHT_MAX)
        if rng.random() < THINK_P:
            v += rng.randint(*THINK_MS)
        return round(v)

    def dwell() -> int:
        return min(max(round(rng.lognormvariate(math.log(DWELL_MEDIAN), DWELL_SIGMA)), DWELL_MIN), DWELL_MAX)

    ev: list = []
    st = {"shift": False, "code": None, "down": None, "ups": []}

    def press(code: int, shift: bool, d: int, hold: Optional[int] = None) -> tuple[int, int]:
        """hold 给定 = 连删的退格：用给的按住时长，同键连按只要求松开后 BS_RELEASE 毫秒。"""
        if shift and not st["shift"]:
            sd = d - rng.randint(*SHIFT_LEAD)
            if st["down"] is not None and sd < st["down"] + FRAME_MIN_MS:
                d += st["down"] + FRAME_MIN_MS - sd
                sd = st["down"] + FRAME_MIN_MS
            _emit(ev, sd, OP_KEY_DOWN, LSHIFT)
            st["shift"] = True
        elif not shift and st["shift"]:
            su = max(st["ups"][-MAX_HELD:]) + rng.randint(*SHIFT_LAG)
            _emit(ev, su, OP_KEY_UP, LSHIFT)
            st["shift"] = False
            d = max(d, su + SHIFT_GAP)
        if code == st["code"]:
            d = max(d, st["ups"][-1] + (BS_RELEASE if hold is not None else rng.randint(*SAME_KEY_GAP)))
        if len(st["ups"]) >= MAX_HELD:
            d = max(d, st["ups"][-MAX_HELD] + FRAME_MIN_MS)
        if st["down"] is not None:
            d = max(d, st["down"] + FRAME_MIN_MS)
        u = d + (hold if hold is not None else dwell())
        _emit(ev, d, OP_KEY_DOWN, code)
        _emit(ev, u, OP_KEY_UP, code)
        st.update(code=code, down=d)
        st["ups"].append(u)
        return d, u

    t = 0
    for i, (code, shift) in enumerate(keys):
        if i:
            t = st["down"] + flight(factors[i])
        near = NEIGHBORS.get(code)
        if typos and near and rng.random() < typos:
            _, u = press(rng.choice(near), shift, t)
            extra = _late_extra(text, i, rng)
            if extra:                                 # 晚发现：先接着打对的，停一下，连删（更快），再从错处重打
                for j in range(i + 1, i + 1 + extra):
                    press(keys[j][0], keys[j][1], st["down"] + flight(factors[j]))
                bt = max(st["ups"][-MAX_HELD:]) + rng.randint(*LATE_PAUSE)
                for _ in range(extra + 1):
                    hold = rng.randint(*BS_HOLD)
                    press(BACKSPACE, False, bt, hold)
                    bt = st["down"] + rng.randint(max(BS_GAP[0], hold + BS_RELEASE), BS_GAP[1])
            else:
                press(BACKSPACE, False, u + rng.randint(*TYPO_PAUSE))
            t = st["down"] + round(flight(1.0) * rng.uniform(*TYPO_RESUME))
        press(code, shift, t)
    if st["shift"]:
        _emit(ev, max(st["ups"][-MAX_HELD:]) + rng.randint(*SHIFT_LAG), OP_KEY_UP, LSHIFT)
    return _finish(ev)


# ---- 鼠标 ----

def _minjerk(tau: float) -> float:
    return tau ** 3 * (10 - 15 * tau + 6 * tau * tau)


def _fitts(d: float, rng: random.Random) -> int:
    t = (FITTS_A + FITTS_B * math.log2(d / FITTS_W + 1)) * rng.uniform(*MOVE_MS_VAR)
    return round(min(max(t, MOVE_MS_MIN), MOVE_MS_MAX))


def _jitter(times: list[int], T: int, sig: float, rng: random.Random) -> list[tuple[float, float]]:
    """每帧的位置抖动偏移（计数），乘包络 sin(πτ)，t ≥ T 处为 0。
    相关噪声：每轴 2–3 个 8–12 Hz 震颤正弦（随机相位）+ 1–3 Hz 一阶低通漂移（平稳标准差 1 的 AR(1)），
    两部分标准差 TREMOR_SHARE·sig、DRIFT_SHARE·sig，合起来约 sig。JITTER_CORRELATED = False 为逐帧独立高斯。"""
    out: list[tuple[float, float]] = []
    if not JITTER_CORRELATED:
        for t in times:
            env = math.sin(math.pi * t / T) if t < T else 0.0
            out.append((rng.gauss(0, sig) * env, rng.gauss(0, sig) * env) if t < T else (0.0, 0.0))
        return out
    axes = []
    for _ in range(2):
        w = [rng.uniform(0.5, 1.0) for _ in range(rng.randint(*TREMOR_N))]
        k = sig * TREMOR_SHARE / math.sqrt(sum(x * x for x in w) / 2)    # 正弦和的标准差 = √(ΣA²/2)
        tremor = [(k * x, 2 * math.pi * rng.uniform(*TREMOR_HZ) / 1000, rng.uniform(0, 2 * math.pi)) for x in w]
        axes.append([tremor, 2 * math.pi * rng.uniform(*DRIFT_HZ) / 1000, rng.gauss(0, 1)])
    prev = 0
    for t in times:
        dt, prev = t - prev, t
        env = math.sin(math.pi * t / T) if t < T else 0.0
        off = []
        for ax in axes:
            tremor, wc, _ = ax
            a = 1 - math.exp(-wc * dt) if dt > 0 else 0.0
            if a:
                ax[2] += a * (rng.gauss(0, math.sqrt((2 - a) / a)) - ax[2])
            v = sum(A * math.sin(w * t + ph) for A, w, ph in tremor) + sig * DRIFT_SHARE * ax[2]
            off.append(v * env)
        out.append((off[0], off[1]))
    return out


def _segment(ev: list, t0: int, dx: int, dy: int, T: int, rng: random.Random, arc=ARC) -> int:
    """一段移动：最小加加速度速度剖面 + 二次贝塞尔弧线 + 小抖动，量化余量累加，总和精确。返回结束时刻。"""
    D = math.hypot(dx, dy)
    if D == 0:
        return t0
    T = max(T, FRAME_MIN_MS)
    off = D * rng.uniform(*arc) * rng.choice((-1, 1))
    cx, cy = dx / 2 - dy / D * off, dy / 2 + dx / D * off
    peak = 1.875 * D * 1.15 / T                       # 最小加加速度峰值速度（计数/毫秒，含弧线余量）
    times = []
    t = 0
    while True:
        step = rng.randint(*FRAME_MS)
        if peak * step > FRAME_STEP:
            step = max(FRAME_MIN_MS, int(FRAME_STEP / peak))
        t += step
        if t >= T:
            if times and T - times[-1] < FRAME_MIN_MS:
                times.pop()
            times.append(T)
            break
        times.append(t)
    sig = min(max(D * JITTER_REL, JITTER_MIN), JITTER_MAX)
    jit = _jitter(times, T, sig, rng)
    ex = ey = 0
    for t, (jx, jy) in zip(times, jit):
        s = _minjerk(t / T)
        x = 2 * (1 - s) * s * cx + s * s * dx + jx
        y = 2 * (1 - s) * s * cy + s * s * dy + jy
        if t >= T:
            x, y = dx, dy
        ix, iy = round(x) - ex, round(y) - ey
        if ix == 0 and iy == 0:
            continue                                  # 不发，时间并入下一帧
        ex += ix
        ey += iy
        n = -(-max(abs(ix), abs(iy)) // STEP_MAX)     # 超过 ±127 拆成几帧（_finish 按 4 毫秒排开）
        for j in range(n):
            _emit(ev, t0 + t, OP_MOVE, 0, ix * (j + 1) // n - ix * j // n, iy * (j + 1) // n - iy * j // n)
    return t0 + T


def _move(ev: list, t0: int, dx: int, dy: int, ms: Optional[int], rng: random.Random, overshoot: bool = True,
          slow: Optional[tuple[float, float]] = None) -> int:
    D = math.hypot(dx, dy)
    if D == 0:
        return t0
    if ms:
        T = ms
    elif slow:
        T = round(min(max(_fitts(D, rng) * rng.uniform(*slow), DRAG_MS_MIN), DRAG_MS_MAX))
    else:
        T = _fitts(D, rng)
    if overshoot and D > OVERSHOOT_D and (ms is None or ms >= 300) and rng.random() < OVERSHOOT_P:
        r = rng.uniform(*OVERSHOOT)
        ox, oy = round(dx * (1 + r)), round(dy * (1 + r))
        cx, cy = dx - ox, dy - oy
        if ms:
            T1, gap = round(ms * 0.8), round(ms * 0.06)
            T2 = ms - T1 - gap
        else:
            T1, gap, T2 = T, rng.randint(*CORRECT_GAP), _fitts(math.hypot(cx, cy), rng)
        t = _segment(ev, t0, ox, oy, T1, rng)
        return _segment(ev, t + gap, cx, cy, T2, rng, CORRECT_ARC)
    return _segment(ev, t0, dx, dy, T, rng)


def plan_move(dx: int, dy: int, *, ms: Optional[int] = None, seed: Optional[int] = None) -> list[Rec]:
    """鼠标相对移动 (dx, dy) HID 计数：先快后慢、略带弧度、微抖，远距离可能先过冲再修正；总和精确。"""
    dx = _int(dx, "dx", -MOVE_LIMIT, MOVE_LIMIT)
    dy = _int(dy, "dy", -MOVE_LIMIT, MOVE_LIMIT)
    if ms is not None:
        ms = _int(ms, "ms", *MS_RANGE)
    rng = _rng(seed)
    ev: list = []
    _move(ev, 0, dx, dy, ms, rng)
    return _finish(ev)


def _click(ev: list, t: int, code: int, rng: random.Random) -> int:
    _emit(ev, t, OP_BTN_DOWN, code)
    t += rng.randint(*CLICK_HOLD)
    _emit(ev, t, OP_BTN_UP, code)
    return t


def plan_click(button: str = "left", *, double: bool = False, seed: Optional[int] = None) -> list[Rec]:
    """单击：按下 60–130 毫秒再松开；双击：第二次按下距第一次松开 70–180 毫秒。"""
    code = _button(button)
    rng = _rng(seed)
    ev: list = []
    t = _click(ev, 0, code, rng)
    if double:
        _click(ev, t + rng.randint(*DOUBLE_GAP), code, rng)
    return _finish(ev)


def plan_drag(dx: int, dy: int, *, button: str = "left", seed: Optional[int] = None) -> list[Rec]:
    """拖动：按下，停一下，较慢地移动（不过冲），停一下，松开。"""
    dx = _int(dx, "dx", -MOVE_LIMIT, MOVE_LIMIT)
    dy = _int(dy, "dy", -MOVE_LIMIT, MOVE_LIMIT)
    code = _button(button)
    rng = _rng(seed)
    ev: list = []
    _emit(ev, 0, OP_BTN_DOWN, code)
    t = _move(ev, rng.randint(*DRAG_PRESS), dx, dy, None, rng, overshoot=False, slow=DRAG_SLOW)
    _emit(ev, t + rng.randint(*DRAG_RELEASE), OP_BTN_UP, code)
    return _finish(ev)


# ---- 回放与统计 ----

def simulate(recs: list[Rec]) -> dict:
    """按设备语义回放：键盘按住表 + 修饰键 → 打出的文字（BACKSPACE 删一个），鼠标累计位移、单击 / 双击 / 拖动。"""
    held: set[int] = set()
    text: list[str] = []
    mx = my = wv = wh = 0
    buttons = 0
    downs: dict[int, tuple[int, int, int]] = {}
    last_up: dict[int, int] = {}
    clicks: list[dict] = []
    drags: list[dict] = []
    end = 0
    for t, r in _timeline(recs):
        end = t
        if r.op == OP_KEY_DOWN:
            if r.a in held:
                continue                              # 报告不变，不出字
            normal = not MOD_MIN <= r.a <= MOD_MAX
            if normal and sum(1 for k in held if not MOD_MIN <= k <= MOD_MAX) >= 6:
                continue                              # 设备忽略第 7 个普通键
            held.add(r.a)
            if not normal:
                continue
            mods = r.b
            for k in held:
                if MOD_MIN <= k <= MOD_MAX:
                    mods |= 1 << (k - MOD_MIN)
            if mods & ~SHIFT_BITS:
                continue                              # Ctrl / Alt / GUI 组合键不出字
            if r.a == BACKSPACE:
                if text:
                    text.pop()
            else:
                ch = CHAR_OF.get((r.a, bool(mods & SHIFT_BITS)))
                if ch is not None:
                    text.append(ch)
        elif r.op == OP_KEY_UP:
            if r.a == 0:
                held.clear()
            else:
                held.discard(r.a)
        elif r.op == OP_MOVE:
            mx += r.b
            my += r.c
        elif r.op == OP_WHEEL:
            wv += r.b
            wh += r.c
        elif r.op in (OP_BTN_DOWN, OP_BTN_UP):
            for bit in range(5):
                code = 1 << bit
                if not r.a & code:
                    continue
                name = BUTTON_NAME.get(code, str(code))
                if r.op == OP_BTN_DOWN:
                    if not buttons & code:
                        buttons |= code
                        downs[code] = (t, mx, my)
                elif buttons & code:
                    buttons &= ~code
                    t0, x0, y0 = downs.pop(code)
                    if (mx, my) != (x0, y0):
                        drags.append({"button": name, "move": [mx - x0, my - y0]})
                        last_up.pop(code, None)
                        continue
                    prev = last_up.get(code)
                    if prev is not None and t0 - prev < DOUBLE_CLICK_MS and clicks and clicks[-1]["button"] == name:
                        clicks[-1]["count"] += 1
                    else:
                        clicks.append({"button": name, "count": 1})
                    last_up[code] = t
    return {"text": "".join(text), "move": [mx, my], "clicks": clicks, "drags": drags, "wheel": [wv, wh],
            "held_keys": sorted(KEY_NAME.get(k, f"0x{k:02X}") for k in held), "held_buttons": buttons,
            "ms": end}


def _spread(xs: list[float]) -> Optional[dict]:
    if not xs:
        return None
    xs = sorted(xs)

    def pct(p: float) -> float:
        k = (len(xs) - 1) * p
        lo = math.floor(k)
        hi = min(lo + 1, len(xs) - 1)
        return round(xs[lo] + (xs[hi] - xs[lo]) * (k - lo), 1)

    return {"median": round(statistics.median(xs), 1), "p10": pct(0.1), "p90": pct(0.9)}


AC_HALF = 12                               # 抖动自相关：局部三次拟合的半窗（帧）
AC_GAP = 50                                # 相邻移动帧间隔超过这么多毫秒算另一段
AC_MAX_FRAMES = 2000                       # 只看前这么多个移动帧


def _jitter_ac1(pts: list[tuple[int, int, int]]) -> Optional[float]:
    """抖动的滞后 1 帧自相关：每段移动的累计位置减去按时刻的局部三次拟合（±AC_HALF 帧），残差两轴合并求。
    逐帧独立的白噪声约 ≤ 0，低频相关抖动明显为正；帧太少返回 None。"""
    runs: list[list] = [[]]
    for p in pts[:AC_MAX_FRAMES]:
        if runs[-1] and p[0] - runs[-1][-1][0] > AC_GAP:
            runs.append([])
        runs[-1].append(p)
    m = AC_HALF
    num = den = 0.0
    for run in runs:
        if len(run) < 2 * m + 3:
            continue
        res: tuple[list, list] = ([], [])
        for k in range(m, len(run) - m):
            win = run[k - m:k + m + 1]
            tt = [(p[0] - run[k][0]) / 50 for p in win]
            A = [[sum(t ** (i + j) for t in tt) for j in range(4)] + [1.0 if i == 0 else 0.0] for i in range(4)]
            for c in range(4):                        # 解 A z = e0（A 对称，z 即 A⁻¹ 第一行）
                piv = max(range(c, 4), key=lambda r: abs(A[r][c]))
                A[c], A[piv] = A[piv], A[c]
                for r in range(4):
                    if r != c:
                        f = A[r][c] / A[c][c]
                        for q in range(c, 5):
                            A[r][q] -= f * A[c][q]
            z = [A[i][4] / A[i][i] for i in range(4)]
            w = [z[0] + t * (z[1] + t * (z[2] + t * z[3])) for t in tt]
            for ax in (0, 1):
                res[ax].append(run[k][ax + 1] - sum(wi * p[ax + 1] for wi, p in zip(w, win)))
        for rr in res:
            mu = sum(rr) / len(rr)
            den += sum((a - mu) ** 2 for a in rr)
            num += sum((a - mu) * (b - mu) for a, b in zip(rr, rr[1:]))
    return round(num / den, 3) if den > 1e-9 else None


def stats(recs: list[Rec]) -> dict:
    """规划摘要：记录数、帧数、时长、普通键按住时长与键间隔分布、鼠标峰值速度（计数/毫秒）、
    抖动滞后 1 帧自相关（jitter_ac1，见 _jitter_ac1；没有足够的相对移动帧为 None）。"""
    downs: dict[int, int] = {}
    dwell: list[float] = []
    flight: list[float] = []
    last_down = None
    last_frame = None
    frames = 0
    peak = None
    end = 0
    pts: list[tuple[int, int, int]] = []              # 移动帧：(时刻, 累计 x, 累计 y)，同一时刻合并
    mx = my = 0
    for t, r in _timeline(recs):
        end = t
        if r.op == OP_MOVE:
            mx += r.b
            my += r.c
            if pts and pts[-1][0] == t:
                pts[-1] = (t, mx, my)
            else:
                pts.append((t, mx, my))
        if r.op == OP_KEY_DOWN and not MOD_MIN <= r.a <= MOD_MAX:
            if last_down is not None:
                flight.append(t - last_down)
            last_down = t
            downs[r.a] = t
        elif r.op == OP_KEY_UP and r.a in downs:
            dwell.append(t - downs.pop(r.a))
        if r.op == OP_MOVE:
            gap = t - (last_frame if last_frame is not None else 0)
            if gap > 0:
                v = math.hypot(r.b, r.c) / gap
                peak = v if peak is None else max(peak, v)
        if r.op in FRAME_OPS:
            frames += 1
            last_frame = t
    return {"records": len(recs), "frames": frames, "ms": end, "dwell_ms": _spread(dwell),
            "flight_ms": _spread(flight), "peak_speed": None if peak is None else round(peak, 3),
            "jitter_ac1": _jitter_ac1(pts)}
