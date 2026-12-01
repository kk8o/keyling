"""拟人输入模型：纯函数，不碰网络和设备。"""
import math

import pytest

from stick import hidtl
from stick_sdk import humanize as h
from stick.client import StickError
from stick.hidtl import OP_BTN_DOWN, OP_BTN_UP, OP_KEY_DOWN, OP_KEY_UP, OP_MOVE, OP_NOP

TEXTS = ["hello world", "Hello, World!\n", "ABC DEF", "aaa bbb oo ll", "Tab\there\nnew line.",
         'Shift: !@#$%^&*()_+{}|:"<>? ~', "x", "MiXeD CaSe 123 -=[]\\;',./`"]


def _check_all(recs):
    for i, r in enumerate(recs):
        assert hidtl.check(r) is None, (i, r, hidtl.check(r))
    hidtl.encode(recs)


def _frame_times(recs):
    t, out = 0, []
    for r in recs:
        t += r.dt
        if r.op != OP_NOP:
            out.append(t)
    return out


def _assert_spacing(recs):
    ts = _frame_times(recs)
    assert all(b - a >= hidtl.FRAME_MIN_MS for a, b in zip(ts, ts[1:]))
    assert hidtl.duration_ms(recs) == sum(r.dt for r in recs) == h.simulate(recs)["ms"]


def _all_plans(seed):
    yield h.plan_type(TEXTS[1], typos=0.1, seed=seed)
    yield h.plan_move(1234, -567, seed=seed)
    yield h.plan_move(-5, 3, ms=500, seed=seed)
    yield h.plan_click("right", double=True, seed=seed)
    yield h.plan_drag(300, 120, seed=seed)


# ---- 通用 ----

@pytest.mark.parametrize("seed", range(5))
def test_reproducible(seed):
    for a, b in zip(_all_plans(seed), _all_plans(seed)):
        assert a == b
    assert h.plan_type("hello world", seed=1) != h.plan_type("hello world", seed=2)


def test_seed_none_random():
    assert any(h.plan_move(500, 200) != h.plan_move(500, 200) for _ in range(5))


@pytest.mark.parametrize("seed", range(10))
def test_records_valid_and_spacing(seed):
    for recs in _all_plans(seed):
        _check_all(recs)
        _assert_spacing(recs)
        assert all(0 <= r.dt <= hidtl.DT_MAX for r in recs)


def test_long_pause_split_nop():
    recs = h._finish([(0, 0, OP_KEY_DOWN, 4, 0, 0), (12345, 1, OP_KEY_UP, 4, 0, 0)])
    assert [r.op for r in recs] == [OP_KEY_DOWN, OP_NOP, OP_NOP, OP_KEY_UP]
    assert [r.dt for r in recs] == [0, 5000, 5000, 2345]
    _check_all(recs)
    assert hidtl.duration_ms(recs) == 12345


# ---- 键盘 ----

@pytest.mark.parametrize("text", TEXTS)
@pytest.mark.parametrize("seed", [0, 7])
def test_type_text_exact(text, seed):
    recs = h.plan_type(text, seed=seed)
    _check_all(recs)
    _assert_spacing(recs)
    sim = h.simulate(recs)
    assert sim["text"] == text
    assert sim["held_keys"] == [] and sim["held_buttons"] == 0


@pytest.mark.parametrize("seed", range(30))
def test_type_typos_exact(seed):
    text = "The quick brown fox jumps over the lazy dog. HELLO, World!\n1234 [x]"
    recs = h.plan_type(text, wpm=80, typos=0.2, seed=seed)
    _check_all(recs)
    _assert_spacing(recs)
    assert h.simulate(recs)["text"] == text


def test_typos_actually_happen():
    text = "the quick brown fox jumps over the lazy dog " * 3
    recs = h.plan_type(text, typos=0.2, seed=3)
    bs = sum(1 for r in recs if r.op == OP_KEY_DOWN and r.a == hidtl.KEYS["BACKSPACE"])
    assert bs > 5
    assert not any(r.a == hidtl.KEYS["BACKSPACE"] for r in h.plan_type(text, seed=3))


def _replay_keys(recs):
    """逐条回放，核对按键约束；返回 (最多同时按住的普通键数, 事件列表)。"""
    held, worst, t, events = set(), 0, 0, []
    for r in recs:
        t += r.dt
        if r.op == OP_KEY_DOWN:
            assert r.a not in held, "同一个键没松开又按"
            assert r.b == 0
            held.add(r.a)
            worst = max(worst, sum(1 for k in held if k < hidtl.MOD_MIN))
        elif r.op == OP_KEY_UP:
            assert r.a in held
            held.discard(r.a)
        events.append((t, r))
    assert not held
    return worst, events


@pytest.mark.parametrize("seed", range(10))
def test_type_overlap_rules(seed):
    worst, _ = _replay_keys(h.plan_type("the theory of everything is here " * 2, wpm=140, typos=0.1, seed=seed))
    assert worst <= 2
    # 快打确实有重叠
    worsts = [_replay_keys(h.plan_type("abcdefghij klmnop", wpm=160, seed=s))[0] for s in range(5)]
    assert max(worsts) == 2


@pytest.mark.parametrize("seed", range(5))
def test_type_shift_timing(seed):
    shift = hidtl.KEYS["LSHIFT"]
    _, events = _replay_keys(h.plan_type("aB", seed=seed))
    ops = [(r.op, r.a) for _, r in events]
    b = hidtl.KEYS["B"]
    i_sd, i_bd = ops.index((OP_KEY_DOWN, shift)), ops.index((OP_KEY_DOWN, b))
    i_bu, i_su = ops.index((OP_KEY_UP, b)), ops.index((OP_KEY_UP, shift))
    assert i_sd < i_bd < i_bu < i_su
    t = [e[0] for e in events]
    assert 20 <= t[i_bd] - t[i_sd]
    assert 10 <= t[i_su] - t[i_bu] <= 50
    # 连续大写 Shift 保持按住：只按一次
    recs = h.plan_type("HELLO", seed=seed)
    assert sum(1 for r in recs if r.op == OP_KEY_DOWN and r.a == shift) == 1


def test_type_newline_tab_keys():
    recs = h.plan_type("a\nb\tc", seed=1)
    codes = [r.a for r in recs if r.op == OP_KEY_DOWN]
    assert hidtl.KEYS["ENTER"] in codes and hidtl.KEYS["TAB"] in codes


def test_type_dwell_range():
    st = h.stats(h.plan_type("the quick brown fox jumps over the lazy dog " * 4, seed=5))
    assert h.DWELL_MIN <= st["dwell_ms"]["p10"] <= st["dwell_ms"]["median"] <= st["dwell_ms"]["p90"] <= h.DWELL_MAX
    assert 70 <= st["dwell_ms"]["median"] <= 110


def test_wpm_faster_shorter():
    text = "the quick brown fox jumps over the lazy dog"
    ms = [hidtl.duration_ms(h.plan_type(text, wpm=w, seed=4)) for w in (30, 55, 90, 150)]
    assert ms == sorted(ms, reverse=True) and ms[0] > ms[-1] * 2
    # wpm 大致对得上（每词 5 字符，思考停顿另算，留宽余量）
    n = len(text)
    assert 0.8 < ms[1] / (n * 60000 / (55 * 5)) < 1.6


def test_type_empty_and_errors():
    assert h.plan_type("") == []
    with pytest.raises(StickError) as e:
        h.plan_type("中文")
    assert e.value.code in ("bad_args", "bad_action") and "第 1 个字符" in e.value.message
    for kw in ({"wpm": 0}, {"wpm": 1000}, {"typos": -0.1}, {"typos": 0.5}, {"wpm": float("nan")}, {"seed": "x"}):
        with pytest.raises(StickError) as e:
            h.plan_type("abc", **kw)
        assert e.value.code in ("bad_args", "bad_action")


# ---- 鼠标 ----

MOVES = [(1, 0), (0, -1), (3, 4), (-7, 2), (100, 0), (0, 250), (-640, 0), (0, -480), (800, -300),
         (-1500, 900), (5000, 5000), (-20000, 3), (32767, -32767)]


@pytest.mark.parametrize("dx, dy", MOVES)
@pytest.mark.parametrize("seed", [0, 1, 2])
def test_move_exact_sum(dx, dy, seed):
    recs = h.plan_move(dx, dy, seed=seed)
    _check_all(recs)
    _assert_spacing(recs)
    assert all(r.op == OP_MOVE for r in recs)
    assert all(abs(r.b) <= 127 and abs(r.c) <= 127 and (r.b, r.c) != (0, 0) for r in recs)
    assert h.simulate(recs)["move"] == [dx, dy]


@pytest.mark.parametrize("ms", [100, 400, 2000])
def test_move_ms_given(ms):
    recs = h.plan_move(600, 200, ms=ms, seed=1)
    assert h.simulate(recs)["move"] == [600, 200]
    _assert_spacing(recs)
    assert ms * 0.9 <= hidtl.duration_ms(recs) <= ms + 12     # 末尾增量为 0 的帧不发，可能略早结束


def test_move_ms_too_short_still_exact():
    recs = h.plan_move(600, 200, ms=10, seed=1)           # 单帧装不下：拆帧，按 4 毫秒排开，时长会超过 ms
    assert h.simulate(recs)["move"] == [600, 200]
    assert all(abs(r.b) <= 127 and abs(r.c) <= 127 for r in recs)
    _assert_spacing(recs)


def test_move_zero():
    assert h.plan_move(0, 0) == [] and h.plan_move(0, 0, ms=300, seed=1) == []


def test_move_fitts_duration():
    near = [hidtl.duration_ms(h.plan_move(40, 0, seed=s)) for s in range(10)]
    far = [hidtl.duration_ms(h.plan_move(1200, 0, seed=s)) for s in range(10)]
    assert all(h.MOVE_MS_MIN - 10 <= x <= h.MOVE_MS_MAX for x in near)
    assert sum(far) > sum(near) * 1.5


@pytest.mark.parametrize("seed", range(8))
def test_move_speed_profile(seed):
    recs = h.plan_move(280, 90, ms=600, seed=seed)       # D < 300：不过冲
    t = 0
    pts = []
    for r in recs:
        t += r.dt
        pts.append((t, r))
    total = t

    def disp(lo, hi):
        return sum(math.hypot(r.b, r.c) for tt, r in pts if lo < tt <= hi)

    third = total / 3
    head, mid, tail = disp(0, third * 0.5), disp(third, 2 * third), disp(total - third * 0.5, total)
    assert mid > 2 * head and mid > 2 * tail              # 中段同样时长走得远得多


def test_move_overshoot_sometimes():
    hits = 0
    for s in range(20):
        recs = h.plan_move(1000, 0, seed=s)
        x = peak = 0
        for r in recs:
            x += r.b
            peak = max(peak, x)
        if peak > 1000:
            hits += 1
            assert peak <= 1000 * 1.09 + 3
    assert 3 <= hits <= 19
    # 近距离不过冲（抖动只在中段，终点前不越过目标太多）
    for s in range(20):
        x = peak = 0
        for r in h.plan_move(200, 0, seed=s):
            x += r.b
            peak = max(peak, x)
        assert peak <= 203


def test_move_arc():
    # 纯水平移动中途会偏离直线（控制点偏移 5–15%）
    devs = []
    for s in range(5):
        y = worst = 0
        for r in h.plan_move(400, 0, ms=500, seed=s):
            y += r.c
            worst = max(worst, abs(y))
        devs.append(worst)
    assert min(devs) >= 400 * 0.05 / 2 - 3


def test_move_errors():
    for args, kw in [((1.5, 0), {}), ((0, 40000), {}), ((10, 10), {"ms": 0}), ((10, 10), {"ms": 99999}),
                     ((True, 0), {})]:
        with pytest.raises(StickError) as e:
            h.plan_move(*args, **kw)
        assert e.value.code == "bad_args"


# ---- 鼠标键 ----

@pytest.mark.parametrize("seed", range(10))
def test_click_single(seed):
    recs = h.plan_click("left", seed=seed)
    _check_all(recs)
    assert [r.op for r in recs] == [OP_BTN_DOWN, OP_BTN_UP]
    assert 60 <= recs[1].dt <= 130
    assert h.simulate(recs)["clicks"] == [{"button": "left", "count": 1}]


@pytest.mark.parametrize("seed", range(20))
def test_click_double(seed):
    recs = h.plan_click("right", double=True, seed=seed)
    _check_all(recs)
    assert [r.op for r in recs] == [OP_BTN_DOWN, OP_BTN_UP] * 2
    assert all(r.a == hidtl.BUTTONS["right"] for r in recs)
    assert 70 <= recs[2].dt <= 180
    assert 60 <= recs[1].dt <= 130 and 60 <= recs[3].dt <= 130
    sim = h.simulate(recs)
    assert sim["clicks"] == [{"button": "right", "count": 2}] and sim["held_buttons"] == 0


def test_simulate_separate_clicks():
    a = h.plan_click(seed=1)
    recs = a + [hidtl.Rec(600, OP_NOP)] + h.plan_click(seed=2)
    assert h.simulate(recs)["clicks"] == [{"button": "left", "count": 1}] * 2


def test_click_errors():
    with pytest.raises(StickError) as e:
        h.plan_click("thumb")
    assert e.value.code in ("bad_args", "bad_action")
    for b in hidtl.BUTTONS:
        assert h.simulate(h.plan_click(b, seed=0))["clicks"][0]["button"] == b


@pytest.mark.parametrize("dx, dy", [(300, 120), (-50, 0), (0, 0), (2000, -1000)])
@pytest.mark.parametrize("seed", range(3))
def test_drag(dx, dy, seed):
    recs = h.plan_drag(dx, dy, button="left", seed=seed)
    _check_all(recs)
    _assert_spacing(recs)
    assert recs[0].op == OP_BTN_DOWN and recs[-1].op == OP_BTN_UP
    assert recs[-1].dt >= 50                               # 末尾增量为 0 的帧不发，停顿只会更长
    sim = h.simulate(recs)
    assert sim["move"] == [dx, dy] and sim["held_buttons"] == 0
    if (dx, dy) != (0, 0):
        assert recs[1].op == OP_MOVE and recs[1].dt >= 80
        assert sim["drags"] == [{"button": "left", "move": [dx, dy]}] and sim["clicks"] == []
    # 比普通移动慢
    if math.hypot(dx, dy) > 100:
        assert hidtl.duration_ms(recs) > hidtl.duration_ms(h.plan_move(dx, dy, seed=seed)) * 0.9


# ---- stats ----

def test_stats_fields():
    keys = {"records", "frames", "ms", "dwell_ms", "flight_ms", "peak_speed", "jitter_ac1"}
    st = h.stats(h.plan_type("Hello there", seed=1))
    assert keys <= set(st)
    assert set(st["dwell_ms"]) == set(st["flight_ms"]) == {"median", "p10", "p90"}
    assert st["peak_speed"] is None and st["frames"] == st["records"]
    assert st["ms"] == hidtl.duration_ms(h.plan_type("Hello there", seed=1))
    st = h.stats(h.plan_move(500, 0, seed=1))
    assert keys <= set(st) and st["dwell_ms"] is None and st["flight_ms"] is None and st["peak_speed"] > 0
    st = h.stats([])
    assert st == {"records": 0, "frames": 0, "ms": 0, "dwell_ms": None, "flight_ms": None, "peak_speed": None,
                  "jitter_ac1": None}
    assert h.stats(h.plan_type("Hello there", seed=1))["jitter_ac1"] is None


# ---- 细化：双字母节奏 ----

BS = hidtl.KEYS["BACKSPACE"]


def _normal_downs(recs):
    """普通键（非修饰键）的 (按下时刻, 用途码)。"""
    t, out = 0, []
    for r in recs:
        t += r.dt
        if r.op == OP_KEY_DOWN and not hidtl.MOD_MIN <= r.a <= hidtl.MOD_MAX:
            out.append((t, r.a))
    return out


def _pair_kind(a, b):
    fa, fb = h.FINGER[hidtl.ASCII[a][0]], h.FINGER[hidtl.ASCII[b][0]]
    if a == b:
        return "same_key"
    if fa[0] != fb[0]:
        return "alt"
    return "same_finger" if fa[1] == fb[1] else "same_hand"


def _flights_by_kind(seeds=range(8), n=400):
    import random
    out = {}
    for s in seeds:
        rng = random.Random(1000 + s)
        text = "".join(rng.choice("abcdefghijklmnopqrstuvwxyz") for _ in range(n))
        d = _normal_downs(h.plan_type(text, seed=s))
        assert len(d) == len(text)
        for i in range(1, n):
            common = text[i - 1:i + 1] in h.BIGRAMS
            out.setdefault((_pair_kind(text[i - 1], text[i]), common), []).append(d[i][0] - d[i - 1][0])
    return out


def _mean(xs):
    return sum(xs) / len(xs)


def test_finger_table():
    assert h.FINGER[hidtl.ASCII["f"][0]] == ("L", 3, 2) and h.FINGER[hidtl.ASCII["j"][0]] == ("R", 3, 2)
    assert h.FINGER[hidtl.ASCII["p"][0]] == ("R", 0, 1) and h.FINGER[hidtl.ASCII["`"][0]] == ("L", 0, 0)
    assert h.FINGER[hidtl.ASCII["\\"][0]] == ("R", 0, 1) and hidtl.ASCII[" "][0] not in h.FINGER
    for ch in "abcdefghijklmnopqrstuvwxyz0123456789-=[];',./`\\\t\n":
        assert hidtl.ASCII[ch][0] in h.FINGER, ch


def test_digraph_factors():
    def f(pair):
        return h._digraph(pair, [hidtl.ASCII[c] for c in pair], 1)
    assert f("fj") == h.ALT_HAND                           # 交替手
    assert f("sa") == 1.0                                  # 同手不同指
    assert f("fv") == h.SAME_FINGER[1] and f("rv") == h.SAME_FINGER[2] and f("fg") == h.SAME_FINGER[0]
    assert f("aa") == 1.0                                  # 同一个键另有规则
    assert f("th") == pytest.approx(h.ALT_HAND * h.COMMON_BIGRAM)
    assert f("Th") == f("th") and f("ed") == pytest.approx(h.SAME_FINGER[1] * h.COMMON_BIGRAM)
    assert f("a ") == 1.0 and f(" a") == 1.0               # 空格是拇指
    assert 0.85 <= h.ALT_HAND <= 0.9 and all(1.3 <= x <= 1.5 for x in h.SAME_FINGER)


def test_digraph_off(monkeypatch):
    text = "the theory of everything"
    on = h.plan_type(text, seed=3)
    monkeypatch.setattr(h, "DIGRAPH", False)
    off = h.plan_type(text, seed=3)
    assert on != off and h.simulate(off)["text"] == text


def test_alternating_faster_than_same_finger():
    fl = _flights_by_kind()
    alt, same_finger, same_hand = fl[("alt", False)], fl[("same_finger", False)], fl[("same_hand", False)]
    assert len(alt) > 500 and len(same_finger) > 200
    assert _mean(alt) < _mean(same_hand) < _mean(same_finger)
    assert _mean(alt) < 0.75 * _mean(same_finger)          # 期望约 0.87 / 1.4 ≈ 0.62


def test_common_bigram_faster():
    fl = _flights_by_kind()
    common, rare = fl[("alt", True)], fl[("alt", False)]
    assert len(common) > 50
    assert _mean(common) < 0.95 * _mean(rare)              # 期望约 0.85


def test_digraph_keeps_wpm():
    text = "the quick brown fox jumps over the lazy dog " * 3
    for wpm in (40, 90):
        ms = _mean([hidtl.duration_ms(h.plan_type(text, wpm=wpm, seed=s)) for s in range(6)])
        assert 0.9 < ms / (len(text) * 60000 / (wpm * 5)) < 1.25    # 思考停顿另算


# ---- 细化：晚发现的打错 ----

def _bs_runs(recs):
    """连续退格段：[(起始下标, 长度)]，下标是普通键按下序列里的位置。"""
    codes = [c for _, c in _normal_downs(recs)]
    runs, i = [], 0
    while i < len(codes):
        if codes[i] == BS:
            j = i
            while j < len(codes) and codes[j] == BS:
                j += 1
            runs.append((i, j - i))
            i = j
        else:
            i += 1
    return codes, runs


@pytest.mark.parametrize("seed", range(20))
def test_late_typo_exact(seed):
    text = "the quick brown fox\njumps over the lazy dog.\nEnd Of Line\nx"
    recs = h.plan_type(text, wpm=70, typos=0.2, seed=seed)
    _check_all(recs)
    _assert_spacing(recs)
    _replay_keys(recs)
    assert h.simulate(recs)["text"] == text
    codes, runs = _bs_runs(recs)
    for i, n in runs:
        assert 1 <= n <= 1 + h.LATE_EXTRA[1]
        assert hidtl.KEYS["ENTER"] not in codes[i - n:i]  # 不跨换行


def test_late_typo_happens():
    text = "the quick brown fox jumps over the lazy dog " * 2
    late = sum(1 for s in range(20) for _, n in _bs_runs(h.plan_type(text, typos=0.2, seed=s))[1] if n >= 2)
    total = sum(len(_bs_runs(h.plan_type(text, typos=0.2, seed=s))[1]) for s in range(20))
    assert late > 10 and 0.15 < late / total < 0.55        # 约 LATE_P = 0.35（末尾附近会退回立刻发现）


@pytest.mark.parametrize("text", ["ab", "x", "abc\nd", "a\nb\nc", "word.\n", "zz\nzz"])
def test_late_typo_boundaries(text, monkeypatch):
    """错在末尾、错在换行前：没有可多打的字符，退回立刻发现；文字仍精确。"""
    monkeypatch.setattr(h, "LATE_P", 1.0)
    seen = 0
    for s in range(60):
        recs = h.plan_type(text, typos=0.2, seed=s)
        _replay_keys(recs)
        assert h.simulate(recs)["text"] == text, s
        codes, runs = _bs_runs(recs)
        for i, n in runs:
            assert hidtl.KEYS["ENTER"] not in codes[i - n:i]
        seen += len(runs)
    assert seen > 0


def test_late_typo_at_end_single_backspace(monkeypatch):
    monkeypatch.setattr(h, "LATE_P", 1.0)
    hits = 0
    for s in range(200):
        recs = h.plan_type("ab", typos=0.2, seed=s)
        codes, runs = _bs_runs(recs)
        assert h.simulate(recs)["text"] == "ab"
        if runs and runs[-1][0] + runs[-1][1] == len(codes) - 1:   # 最后一个字符打错
            hits += 1
            assert runs[-1][1] == 1
    assert hits > 0


def test_late_typo_off(monkeypatch):
    monkeypatch.setattr(h, "LATE_P", 0)
    for s in range(10):
        assert all(n == 1 for _, n in _bs_runs(h.plan_type("hello world again", typos=0.2, seed=s))[1])


def _presses(recs):
    """普通键按下顺序的 [(按下时刻, 松开时刻, 用途码)]。"""
    t, out, open_ = 0, [], {}
    for r in recs:
        t += r.dt
        if r.op == OP_KEY_DOWN and not hidtl.MOD_MIN <= r.a <= hidtl.MOD_MAX:
            open_[r.a] = len(out)
            out.append([t, None, r.a])
        elif r.op == OP_KEY_UP and r.a in open_:
            out[open_.pop(r.a)][1] = t
    return out


def test_backspace_burst_faster():
    gaps, holds, normal, flights = [], [], [], []
    for s in range(30):
        recs = h.plan_type("the quick brown fox jumps over the lazy dog", typos=0.2, seed=s)
        ps = _presses(recs)
        _, runs = _bs_runs(recs)
        burst = {k for i, n in runs if n >= 2 for k in range(i, i + n)}
        for k, (d, u, c) in enumerate(ps):
            (holds if k in burst else normal).append(u - d)
            if k in burst and k - 1 in burst:
                gaps.append(d - ps[k - 1][0])
            elif k and k not in burst and c != BS and ps[k - 1][2] != BS:
                flights.append(d - ps[k - 1][0])
    assert len(gaps) > 10
    assert all(h.BS_GAP[0] <= g <= h.BS_GAP[1] for g in gaps)
    assert all(h.BS_HOLD[0] <= x <= h.BS_HOLD[1] for x in holds)
    assert _mean(holds) < 0.8 * _mean(normal) and _mean(gaps) < 0.6 * _mean(flights)


# ---- 细化：相关抖动 ----

def _ac1(xs):
    mu = _mean(xs)
    v = sum((x - mu) ** 2 for x in xs)
    return sum((a - mu) * (b - mu) for a, b in zip(xs, xs[1:])) / v


@pytest.mark.parametrize("seed", range(10))
def test_jitter_raw_correlated(seed):
    import random
    times = list(range(8, 800, 8)) + [800]
    jit = h._jitter(times, 800, 1.5, random.Random(seed))
    assert jit[-1] == (0.0, 0.0)
    for ax in (0, 1):
        xs = [p[ax] for p in jit]
        assert _ac1(xs) > 0.5
        rms = math.sqrt(_mean([x * x for x in xs]))
        assert 0.3 < rms < 3.0                             # 量级与 sig 相当（包络使均方根略小）
    assert abs(jit[0][0]) < 0.5 and abs(jit[-2][0]) < 0.5  # 两端包络趋于 0


def test_jitter_stats_autocorr(monkeypatch):
    on = [h.stats(h.plan_move(D, -D // 2, seed=s))["jitter_ac1"] for D in (500, 1500, 5000) for s in range(4)]
    assert all(v is not None for v in on) and _mean(on) > 0.5 and min(on) > 0.3
    monkeypatch.setattr(h, "JITTER_CORRELATED", False)
    off = [h.stats(h.plan_move(D, -D // 2, seed=s))["jitter_ac1"] for D in (500, 1500, 5000) for s in range(4)]
    assert _mean(off) < 0.2 and _mean(off) < _mean(on) - 0.4


@pytest.mark.parametrize("corr", [True, False])
@pytest.mark.parametrize("dx, dy", [(3, 4), (280, 90), (1000, 0), (-1500, 900), (32767, -32767)])
def test_jitter_exact_end(corr, dx, dy, monkeypatch):
    monkeypatch.setattr(h, "JITTER_CORRELATED", corr)
    for s in range(3):
        recs = h.plan_move(dx, dy, seed=s)
        _check_all(recs)
        _assert_spacing(recs)
        assert h.simulate(recs)["move"] == [dx, dy]
        recs = h.plan_drag(dx, dy, seed=s)
        assert h.simulate(recs)["drags"] == [{"button": "left", "move": [dx, dy]}]


def test_jitter_off_white(monkeypatch):
    monkeypatch.setattr(h, "JITTER_CORRELATED", False)
    import random
    times = list(range(8, 800, 8)) + [800]
    jit = h._jitter(times, 800, 1.5, random.Random(0))
    assert abs(_ac1([p[0] for p in jit])) < 0.3


@pytest.mark.parametrize("seed", range(5))
def test_refinements_reproducible(seed):
    text = "the quick brown fox\njumps over the lazy dog"
    assert h.plan_type(text, typos=0.2, seed=seed) == h.plan_type(text, typos=0.2, seed=seed)
    assert h.plan_move(1500, -700, seed=seed) == h.plan_move(1500, -700, seed=seed)
    assert h.stats(h.plan_move(1500, -700, seed=seed)) == h.stats(h.plan_move(1500, -700, seed=seed))
