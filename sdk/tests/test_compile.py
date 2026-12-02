"""编译：Robot / Human 的记录序列、坐标换算、指向检查、自检、拆段。不碰设备与真屏幕。"""
import math

import pytest

from stick import hidtl
from stick.client import StickError
from stick.hidtl import (OP_ABS_X, OP_BTN_DOWN, OP_BTN_UP, OP_KEY_DOWN, OP_KEY_UP, OP_MOVETO, OP_NOP,
                         OP_RELEASE_ALL, OP_WHEEL, Rec)
from stick_sdk import compile as C
from stick_sdk import humanize
from stick_sdk.compile import Caps, compile_plan, screen_to_device
from stick_sdk.plan import Human, Plan
from stick_sdk.screen import Display, FakeBackend, Rect, Screen, WinInfo

PRIMARY = Rect(0, 0, 1920, 1080)
SECOND = Rect(1920, 0, 3200, 1024)
CAPS = Caps(PRIMARY, False)
K = hidtl.KEYS


@pytest.fixture
def scr():
    paint = WinInfo(0x10, "无标题 - 画图", "MSPaintApp", "mspaint.exe", Rect(100, 50, 1100, 850),
                    Rect(110, 100, 1090, 840))
    return Screen(FakeBackend(displays_=[Display(PRIMARY, True), Display(SECOND, False)], windows_=[paint],
                              foreground_=0x10))


def recs_of(plan, scr, start=None, caps=CAPS):
    return compile_plan(plan, scr, caps, start).records


def timed(recs):
    """[(执行时刻, Rec)]，NOP 去掉。"""
    return [(t, r) for t, r in zip(hidtl.schedule_ms(recs), recs) if r.op != OP_NOP]


def moves(recs, area=PRIMARY):
    """绝对移动 → [(时刻, (像素 x, 像素 y))]。"""
    out, x = [], None
    for t, r in zip(hidtl.schedule_ms(recs), recs):
        if r.op == OP_ABS_X:
            x = r.a | r.b << 8
        elif r.op == OP_MOVETO:
            fx, fy = C.device_to_screen(x, r.a | r.b << 8, area)
            out.append((t, (round(fx), round(fy))))
    return out


def ops_of(recs, skip=(OP_NOP, OP_ABS_X, OP_MOVETO)):
    return [(r.op, r.a, r.b, r.c) for r in recs if r.op not in skip]


def check_valid(recs):
    for r in recs:
        assert hidtl.check(r) is None, r
    ts = [t for t, r in timed(recs) if r.op in hidtl.FRAME_OPS]
    assert all(b - a >= hidtl.FRAME_MIN_MS for a, b in zip(ts, ts[1:]))
    assert recs[-1].op == OP_RELEASE_ALL


# ---- 坐标 ----

def test_screen_to_device():
    assert screen_to_device(0, 0, PRIMARY) == (0, 0)
    assert screen_to_device(1919, 1079, PRIMARY) == (32767, 32767)
    assert screen_to_device(960, 540, PRIMARY) == (round(960 * 32767 / 1919), round(540 * 32767 / 1079))
    a = Rect(-1280, 0, 0, 1024)
    assert screen_to_device(-1280, 1023, a) == (0, 32767)
    assert screen_to_device(5000, -5, PRIMARY) == (32767, 0)      # 越界夹住


def test_unknown_cursor_jumps(scr):
    recs = recs_of(Plan().move_to((100, 200)), scr)
    assert [r.op for r in recs] == [OP_ABS_X, OP_MOVETO, OP_RELEASE_ALL]
    assert hidtl.moveto(*screen_to_device(100, 200, PRIMARY)) == recs[:2]
    check_valid(recs)


def test_robot_move_constant_speed(scr):
    recs = recs_of(Plan().move_to((160, 100)), scr, start=(100, 100))
    m = moves(recs)
    ms = 60 * 1000 / C.ROBOT_SPEED                    # 60 px 按 ROBOT_SPEED 等速
    n = math.ceil(ms / C.ROBOT_FRAME_MS)               # 每帧间隔 ≤ ROBOT_FRAME_MS
    assert [p for _, p in m] == [(round(100 + 60 * k / n), 100) for k in range(1, n + 1)]
    ts = [t for t, _ in m]
    assert ts[-1] == round(ms) and all(0 < b - a <= C.ROBOT_FRAME_MS for a, b in zip([0] + ts, ts))
    c = compile_plan(Plan().move_to((160, 100)), scr, CAPS, (100, 100))
    assert c.end_cursor == (160, 100) and c.points == [(160, 100)]


def test_start_cursor_off_abs_area_is_unknown(scr):
    recs = recs_of(Plan().move_to((160, 100)), scr, start=(2500, 100))
    assert len(moves(recs)) == 1


def test_robot_click_and_double(scr):
    recs = recs_of(Plan().click((50, 50)).click(count=2, button="right"), scr)
    t = timed(recs)
    btn = [(tt, r.op, r.a) for tt, r in t if r.op in (OP_BTN_DOWN, OP_BTN_UP)]
    assert [(op, a) for _, op, a in btn] == [(OP_BTN_DOWN, 1), (OP_BTN_UP, 1), (OP_BTN_DOWN, 2), (OP_BTN_UP, 2),
                                             (OP_BTN_DOWN, 2), (OP_BTN_UP, 2)]
    ts = [tt for tt, _, _ in btn]
    assert ts[1] - ts[0] == C.ROBOT_HOLD_MS
    assert ts[3] - ts[2] == ts[5] - ts[4] == C.ROBOT_HOLD_MS
    assert ts[4] - ts[3] == C.ROBOT_GAP_MS
    assert ts[0] - moves(recs)[0][0] == C.ROBOT_FRAME_MS        # 移到后一帧再按
    check_valid(recs)


def test_robot_type(scr):
    recs = recs_of(Plan().type("aA\n"), scr)
    assert ops_of(recs) == [(OP_KEY_DOWN, 0x04, 0, 0), (OP_KEY_UP, 0x04, 0, 0), (OP_KEY_DOWN, 0x04, 0x02, 0),
                            (OP_KEY_UP, 0x04, 0, 0), (OP_KEY_DOWN, 0x28, 0, 0), (OP_KEY_UP, 0x28, 0, 0),
                            (OP_RELEASE_ALL, 0, 0, 0)]
    ts = [t for t, _ in timed(recs)]
    assert [b - a for a, b in zip(ts, ts[1:5])] == [30, 30, 30, 30]
    assert humanize.simulate(recs)["text"] == "aA\n"


def test_robot_key_combo_order(scr):
    recs = recs_of(Plan().key(["ctrl+shift+s", "f5"]), scr)
    assert [(op, a) for op, a, _, _ in ops_of(recs)] == [
        (OP_KEY_DOWN, K["LCTRL"]), (OP_KEY_DOWN, K["LSHIFT"]), (OP_KEY_DOWN, K["S"]),
        (OP_KEY_UP, K["S"]), (OP_KEY_UP, K["LSHIFT"]), (OP_KEY_UP, K["LCTRL"]),
        (OP_KEY_DOWN, K["F5"]), (OP_KEY_UP, K["F5"]), (OP_RELEASE_ALL, 0)]
    t = [tt for tt, _ in timed(recs)]
    assert t[3] - t[2] == C.ROBOT_HOLD_MS                    # 主键按住
    assert humanize.simulate(recs)["text"] == ""             # Ctrl 组合不出字


def test_robot_key_shifted_char(scr):
    recs = recs_of(Plan().key("?"), scr)                     # parse_key："?" → shift + SLASH
    assert [(op, a) for op, a, _, _ in ops_of(recs)][:2] == [(OP_KEY_DOWN, K["LSHIFT"]), (OP_KEY_DOWN, K["SLASH"])]
    assert humanize.simulate(recs)["text"] == "?"


def test_robot_scroll_split(scr):
    recs = recs_of(Plan().scroll(dy=-300, dx=5, at=(10, 10)), scr)
    wheel = [(r.b, r.c) for r in recs if r.op == OP_WHEEL]
    assert wheel == [(-127, 5), (-127, 0), (-46, 0)]
    ts = [t for t, r in timed(recs) if r.op == OP_WHEEL]
    assert [b - a for a, b in zip(ts, ts[1:])] == [8, 8]


def test_robot_wait_split(scr):
    recs = recs_of(Plan().wait(12000), scr)
    assert recs == [Rec(5000, OP_NOP), Rec(5000, OP_NOP), Rec(2000, OP_NOP), Rec(0, OP_RELEASE_ALL)]
    recs = recs_of(Plan().type("a").wait(100).type("b"), scr)
    t = [tt for tt, r in timed(recs) if r.op == OP_KEY_DOWN]
    assert t[1] - t[0] == C.ROBOT_HOLD_MS + C.ROBOT_GAP_MS + 100


def test_robot_drag_path(scr):
    path = [(100, 100), (400, 100), (400, 400), (100, 400)]
    c = compile_plan(Plan().drag(path, speed=1000), scr, CAPS)
    recs = c.records
    m = moves(recs)
    pts = [p for _, p in m]
    assert pts[0] == (100, 100) and pts[-1] == (100, 400)
    for v in path[1:]:
        assert v in pts                                       # 拐点一定落到
    down = next(t for t, r in timed(recs) if r.op == OP_BTN_DOWN)
    up = next(t for t, r in timed(recs) if r.op == OP_BTN_UP)
    during = [(t, p) for t, p in m if down < t <= up]
    assert len(during) == len(m) - 1                          # 跳到起点后按下，路径全在按住期间
    step = 1000 * C.ROBOT_FRAME_MS / 1000
    for (t0, a), (t1, b) in zip(m[1:], m[2:]):
        assert abs(b[0] - a[0]) + abs(b[1] - a[1]) <= step + 1
        assert t1 - t0 <= C.ROBOT_FRAME_MS
    assert 900 - 8 <= up - down <= 900 + 16                   # 900 px / 1000 px/s
    assert c.end_cursor == (100, 400) and c.points == path
    sim = humanize.simulate(recs)
    assert sim["held_buttons"] == 0 and not sim["held_keys"]
    check_valid(recs)


def test_robot_dense_path_keeps_speed(scr):
    path = [(100 + k, 100) for k in range(301)]              # 1 像素一个点
    c = compile_plan(Plan().drag(path), scr, CAPS)
    t = timed(c.records)
    down = next(tt for tt, r in t if r.op == OP_BTN_DOWN)
    up = next(tt for tt, r in t if r.op == OP_BTN_UP)
    assert 400 - 8 <= up - down <= 400 + 16                   # 300 px / 750 px/s，不因点密而变慢
    assert c.end_cursor == (400, 100)


# ---- frame 与指向检查 ----

def test_frame_rect_dict(scr):
    p = Plan(frame={"rect": [100, 100, 500, 400], "units": [400, 300], "fit": "stretch"})
    c = compile_plan(p.move_to((0, 0)).move_to((400, 300)), scr, CAPS)
    assert c.points == [(100, 100), (499, 399)]
    assert c.end_cursor == (499, 399)


def test_frame_window_and_object(scr):
    w = scr.window(cls="MSPaintApp")
    f = w.frame(units=(100, 100), fit="stretch")
    c1 = compile_plan(Plan(frame=f).click((0, 0)).click((100, 100)), scr, CAPS)
    assert c1.points == [(110, 100), (1089, 839)]
    c2 = compile_plan(Plan(frame=f.to_json()).click((0, 0)).click((100, 100)), scr, CAPS)
    assert c2.records == c1.records
    gone = Screen(FakeBackend())
    with pytest.raises(StickError) as e:
        compile_plan(Plan(frame=f.to_json()).click((0, 0)), gone, CAPS)
    assert e.value.code == "guard_failed"


def test_no_pointing_and_unreachable(scr):
    with pytest.raises(StickError) as e:
        compile_plan(Plan().move_to((10, 10)).click((2000, 100)), scr, CAPS)   # 副屏
    assert e.value.code == "no_pointing" and e.value.data["step"] == 2
    with pytest.raises(StickError) as e:
        compile_plan(Plan().drag([(10, 10), (5000, 5000)]), scr, CAPS)
    assert e.value.code == "unreachable_point" and e.value.data["step"] == 1
    with pytest.raises(StickError) as e:
        compile_plan(Plan().move_to((10, 10)), scr, Caps(None, False))
    assert e.value.code == "no_pointing"
    compile_plan(Plan().type("ok"), scr, Caps(None, False))   # 不指向就不需要绝对指针


def test_validate_step_is_one_based(scr):
    with pytest.raises(StickError) as e:
        compile_plan(Plan().type("a").click(count=4), scr, CAPS)
    assert e.value.code == "bad_plan" and e.value.data["step"] == 2
    with pytest.raises(StickError) as e:
        compile_plan(Plan().type("中文"), scr, CAPS)
    assert e.value.code == "bad_text" and e.value.data["step"] == 1


# ---- Human ----

def human_plan(seed=None, **kw):
    return (Plan(style=Human(seed=seed, **kw)).move_to((100, 100)).move_to((1500, 900)).click(count=2)
            .drag([(1500, 900), (1200, 700), (1300, 500)]).type("Hello, World!\n").key("ctrl+a")
            .scroll(dy=-3, at=(300, 200)))


def test_human_same_seed_same_result(scr):
    a = compile_plan(human_plan(7), scr, CAPS)
    b = compile_plan(human_plan(7), scr, CAPS)
    c = compile_plan(human_plan(8), scr, CAPS)
    assert a.records == b.records and a.seed == 7
    assert a.records != c.records
    check_valid(a.records)


def test_human_auto_seed_reproducible(scr):
    a = compile_plan(human_plan(), scr, CAPS)
    assert isinstance(a.seed, int)
    assert compile_plan(human_plan(a.seed), scr, CAPS).records == a.records
    assert compile_plan(Plan().type("x"), scr, CAPS).seed is None           # 没用 Human 就没有种子


def test_human_result_matches_robot(scr):
    for seed in range(5):
        h = compile_plan(human_plan(seed, typos=0.1), scr, CAPS)
        r = compile_plan(Plan(steps=human_plan(seed).steps), scr, CAPS)
        sh, sr = humanize.simulate(h.records), humanize.simulate(r.records)
        assert sh["text"] == sr["text"] == "Hello, World!\n"
        assert not sh["held_keys"] and sh["held_buttons"] == 0
        assert h.end_cursor == r.end_cursor == (300, 200)
        assert moves(h.records)[-1][1] == moves(r.records)[-1][1] == (300, 200)
        assert h.planned_ms > r.planned_ms
        assert sh["wheel"] == sr["wheel"] == [-3, 0]
        check_valid(h.records)


def test_human_drag_keeps_path(scr):
    path = [(500, 500), (800, 500), (800, 800)]
    c = compile_plan(Plan(style=Human(seed=3)).move_to((100, 100)).drag(path), scr, CAPS)
    t = timed(c.records)
    down = next(tt for tt, r in t if r.op == OP_BTN_DOWN)
    up = next(tt for tt, r in t if r.op == OP_BTN_UP)
    during = [p for tt, p in moves(c.records) if down < tt <= up]
    assert (800, 500) in during and during[-1] == (800, 800)
    for x, y in during:                                        # 拖动不加弧线：都在折线上
        assert y == 500 or x == 800
    first = next(tt for tt, _ in moves(c.records) if tt > down)
    assert first - down >= humanize.DRAG_PRESS[0]


def test_human_style_per_step(scr):
    p = Plan().move_to((10, 10)).type("hi", style=Human(seed=1, wpm=80)).click((20, 20))
    c = compile_plan(p, scr, CAPS)
    keys = [tt for tt, r in timed(c.records) if r.op in (OP_KEY_DOWN, OP_KEY_UP)]
    assert keys[1] - keys[0] != C.ROBOT_HOLD_MS or keys[2] - keys[1] != C.ROBOT_GAP_MS
    assert c.seed is None                                      # 只用了步骤自带的种子
    assert humanize.simulate(c.records)["text"] == "hi"


def test_self_check_catches_bad_humanize(scr, monkeypatch):
    real = humanize.plan_type
    monkeypatch.setattr(humanize, "plan_type", lambda text, **kw: real(text[:-1], **kw))
    with pytest.raises(StickError) as e:
        compile_plan(Plan(style=Human(seed=1)).type("abc"), scr, CAPS)
    assert e.value.code == "bad_plan" and "编译自检失败" in e.value.message
    held = lambda text, **kw: [Rec(0, OP_KEY_DOWN, 0x04)]
    monkeypatch.setattr(humanize, "plan_type", held)
    with pytest.raises(StickError) as e:
        compile_plan(Plan(style=Human(seed=1)).type("a").type("b"), scr, CAPS)
    assert "编译自检失败" in e.value.message


# ---- timeline、收尾 ----

def test_timeline_raw_and_auto_release(scr, tmp_path):
    raw = [Rec(0, OP_KEY_DOWN, K["A"]), Rec(20, OP_BTN_DOWN, 1)]
    c = compile_plan(Plan().type("x").timeline(records=raw), scr, CAPS)
    recs = c.records
    i = recs.index(raw[0])
    assert recs[i:i + 2] == raw
    tail = ops_of(recs[i + 2:])
    assert tail == [(OP_KEY_UP, K["A"], 0, 0), (OP_BTN_UP, 1, 0, 0), (OP_RELEASE_ALL, 0, 0, 0)]
    assert humanize.simulate(recs)["text"] == "xa"
    f = tmp_path / "t.bin"
    f.write_bytes(hidtl.encode(raw))
    assert compile_plan(Plan().type("x").timeline(file=str(f)), scr, CAPS).records == recs
    with pytest.raises(StickError) as e:
        compile_plan(Plan().timeline(file=str(tmp_path / "nope.bin")), scr, CAPS)
    assert e.value.code == "bad_plan" and e.value.data["step"] == 1


# ---- 拆段 ----

def test_split_at_step_boundaries(scr):
    p = Plan().type("a" * 1500).type("b" * 1500).type("c" * 1500)     # 每步 3000 条
    c = compile_plan(p, scr, CAPS)
    assert [len(s.records) for s in c.segments] == [3000, 3000, 3001]
    assert [s.steps for s in c.segments] == [(0, 1), (1, 2), (2, 3)]
    assert c.planned_ms == sum(s.planned_ms for s in c.segments)
    assert all(s.stats["records"] == len(s.records) for s in c.segments)
    assert c.stats["segments"] == 3


def test_split_inside_long_step(scr):
    c = compile_plan(Plan().type("x").type("a" * 5000), scr, CAPS)
    assert [len(s.records) for s in c.segments] == [C.MAX_SEG, C.MAX_SEG, 10003 - 2 * C.MAX_SEG]
    assert [s.steps for s in c.segments] == [(0, 2), (1, 2), (1, 2)]
    assert humanize.simulate(c.records)["text"] == "x" + "a" * 5000


def test_split_keeps_moveto_pair():
    recs = [Rec(1, OP_NOP)] * (C.MAX_SEG - 1) + hidtl.moveto(5, 5) + [Rec(0, OP_RELEASE_ALL)]
    segs = C._split(recs, [0] * len(recs), 1, PRIMARY)
    assert [len(s.records) for s in segs] == [C.MAX_SEG - 1, 3]
    assert segs[1].records[0].op == OP_ABS_X


# ==== 第二阶段：iter_compile、同步点、相对闭环 ====
from stick.hidtl import OP_MOVE  # noqa: E402
from stick_sdk import pointing  # noqa: E402
from stick_sdk.compile import Segment, Sync, compile_plan_s2, iter_compile  # noqa: E402
from stick_sdk.pointing import GainModel  # noqa: E402

LOCAL = Caps(PRIMARY, True)


def drive(gen, respond):
    """驱动 iter_compile：Sync 时 respond(sync, 已产出的段) 给光标。返回 (产出序列, Compiled)。"""
    items, send = [], None
    while True:
        try:
            it = gen.send(send)
        except StopIteration as e:
            return items, e.value
        items.append(it)
        send = respond(it, items) if isinstance(it, Sync) else None


def test_secondary_target_yields_syncs(scr):
    items, c = drive(iter_compile(Plan().click((2500, 600)), scr, LOCAL, (500, 500)), lambda s, _: s.target)
    kinds = [type(x).__name__ for x in items]
    assert kinds[:2] == ["Segment", "Sync"] and kinds[-1] == "Segment"
    for a, b in zip(items, items[1:]):                         # Sync 前一项必是带 sync 标记的段
        if isinstance(b, Sync):
            assert isinstance(a, Segment) and a.sync
    first = items[0].records
    assert moves(first)[0][1] == pointing.edge_point(PRIMARY, (2500, 600)) == (1917, 600)   # Robot 直接跳到边缘
    assert any(r.op == OP_MOVE for r in first)
    s = items[1]
    assert s.target == (2500, 600) and s.step == 0 and s.k == 0
    assert c.syncs == 1 and c.pointing[0]["steps"] == 1 and c.pointing[0]["error_px"] == 0
    assert c.segments == [x for x in items if isinstance(x, Segment)] and not c.segments[-1].sync
    tail = ops_of(c.segments[-1].records)
    assert tail[:2] == [(OP_BTN_DOWN, 1, 0, 0), (OP_BTN_UP, 1, 0, 0)]   # 到了才点
    assert c.end_cursor == (2500, 600)


def test_unknown_cursor_reads_first(scr):
    items, c = drive(iter_compile(Plan().move_to((2500, 600)), scr, Caps(None, True)),
                     lambda s, _: (2400, 600) if s.k < 0 else s.target)
    assert isinstance(items[0], Sync) and items[0].k == -1          # 没有段可发，先读光标
    recs = c.records
    assert not any(r.op in (OP_ABS_X, OP_MOVETO) for r in recs)     # 没有绝对指针：全程相对
    assert any(r.op == OP_MOVE and r.b > 0 for r in recs)


def test_s2_dry_compile_is_estimate(scr):
    g = GainModel()
    before = g.to_dict()
    c = compile_plan_s2(Plan().move_to((100, 100)).click((3000, 900)).type("x"), scr, LOCAL, (100, 100), gain=g)
    assert c.syncs == 1 and c.stats["approx"] and c.planned_ms > 0
    assert g.to_dict() == before                                    # 预编译不改调用方的增益
    assert humanize.simulate(c.records)["text"] == "x"
    plain = compile_plan(Plan().move_to((100, 100)).type("x"), scr, LOCAL, (100, 100))
    assert plain.syncs == 0 and "approx" not in plain.stats and not any(s.sync for s in plain.segments)


def test_s1_plans_unchanged_by_local_caps(scr):
    p = human_plan(5)
    assert compile_plan(p, scr, LOCAL).records == compile_plan(p, scr, CAPS).records


def test_cursor_never_moves_is_not_reached(scr):
    with pytest.raises(StickError) as e:
        drive(iter_compile(Plan().type("a").move_to((2500, 600)), scr, LOCAL, (500, 500)),
              lambda s, _: (1917, 600))                             # 推了也不动
    assert e.value.code == "not_reached" and e.value.data["step"] == 2


def test_max_steps_not_reached(scr):
    with pytest.raises(StickError) as e:                            # 总差 5 像素，修正步太小又不更新增益
        drive(iter_compile(Plan().move_to((2500, 600)), scr, LOCAL, (500, 500)), lambda s, _: (2505, 600))
    assert e.value.code == "not_reached" and str(pointing.MAX_STEPS) in e.value.message


def test_drag_across_keeps_button(scr):
    path = [(1800, 500), (2300, 500), (2300, 700)]
    items, c = drive(iter_compile(Plan().drag(path), scr, LOCAL, (500, 500)), lambda s, _: s.target)
    syncs = [x for x in items if isinstance(x, Sync)]
    assert [s.target for s in syncs] == [(2300, 500), (2300, 700)]
    segs = c.segments
    first = humanize.simulate(segs[0].records)
    assert segs[0].sync and first["held_buttons"] == 1             # 第一段结束时还按着
    btn = [(r.op, k) for k, s in enumerate(segs) for r in s.records if r.op in (OP_BTN_DOWN, OP_BTN_UP)]
    assert btn == [(OP_BTN_DOWN, 0), (OP_BTN_UP, len(segs) - 1)]
    d = moves(segs[0].records)
    down = next(t for t, r in timed(segs[0].records) if r.op == OP_BTN_DOWN)
    to_edge = [p for t, p in d if t > down]
    assert to_edge[-1] == (1917, 500) and len(to_edge) > 1         # 按住后按 speed 走到边缘（不是跳）
    assert [p["target"] for p in c.pointing] == [[2300, 500], [2300, 700]]
    assert humanize.simulate(c.records)["held_buttons"] == 0


def test_human_secondary_reproducible(scr):
    p = Plan(style=Human(seed=4)).move_to((300, 300)).click((2600, 400)).type("ok")
    a = compile_plan_s2(p, scr, LOCAL, (100, 100))
    b = compile_plan_s2(p, scr, LOCAL, (100, 100))
    assert a.records == b.records and a.seed == 4 and a.syncs >= 1
    assert humanize.simulate(a.records)["clicks"] == [{"button": "left", "count": 1}]
    auto = compile_plan_s2(Plan(style=Human()).click((2600, 400)), scr, LOCAL, (100, 100))
    again = compile_plan_s2(Plan(style=Human()).click((2600, 400)), scr, LOCAL, (100, 100), seed=auto.seed)
    assert again.records == auto.records                           # 外部给的种子补上自动种子
