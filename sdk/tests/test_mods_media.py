"""修饰键 + 鼠标（mods）、多媒体步骤（media）、三击：计划、编译、拟人、替身、可视化、核对（不碰设备与真屏幕）。"""
import json
from pathlib import Path

import pytest

from stick import hidtl
from stick.client import StickError
from stick.hidtl import (KEYS, OP_ABS_X, OP_BTN_DOWN, OP_BTN_UP, OP_CONSUMER, OP_KEY_DOWN, OP_KEY_UP, OP_MOVETO,
                         OP_NOP, OP_WHEEL, Rec)
import stick_sdk
from stick_sdk import humanize, viz
from stick_sdk import verify as V
from stick_sdk.compile import ROBOT_MOD_MS, Caps, compile_plan, compile_plan_s2
from stick_sdk.plan import Click, Media, Plan, Robot, Human, parse_mods
from stick_sdk.screen import Display, FakeBackend, Rect, Screen
from stick_sdk.sim import Sim

ROOT = Path(__file__).resolve().parents[1]
PRIMARY = Rect(0, 0, 1920, 1080)
LCTRL, LSHIFT, LALT, LGUI = KEYS["LCTRL"], KEYS["LSHIFT"], KEYS["LALT"], KEYS["LGUI"]


@pytest.fixture
def scr():
    return Screen(FakeBackend())


CAPS = Caps(PRIMARY, False)


def timed(recs):
    """[(规划时刻, Rec)]，去掉 NOP。"""
    return [(t, r) for t, r in zip(hidtl.schedule_ms(recs), recs) if r.op != OP_NOP]


def first(tr, op, a=None, start=0):
    return next(k for k in range(start, len(tr)) if tr[k][1].op == op and (a is None or tr[k][1].a == a))


# ---- 计划：JSON 往返、整理、报错 ----
def test_mods_roundtrip_and_normalize():
    p = Plan().click((1, 2), mods=["Win", "ctrl", "CTRL"]).drag([(0, 0), (5, 5)], mods="shift")
    p.scroll(dy=1, mods=("cmd", "alt")).click(mods=[])
    assert [s.mods for s in p.steps] == [["ctrl", "gui"], ["shift"], ["alt", "gui"], None]
    d = p.to_json()
    assert d["steps"][0] == {"do": "click", "at": [1, 2], "mods": ["ctrl", "gui"]}
    assert d["steps"][1] == {"do": "drag", "path": [[0, 0], [5, 5]], "mods": ["shift"]}
    assert d["steps"][3] == {"do": "click"}                   # 空数组等于不写
    assert Plan.from_json(d) == p
    assert Plan.from_json(json.loads(json.dumps(d))).to_json() == d
    q = Plan.from_json({"plan": 1, "steps": [{"do": "click", "mods": ["RSHIFT", "option", "shift"]},
                                             {"do": "scroll", "dx": 1, "mods": []}]})
    assert q.steps[0].mods == ["shift", "alt", "rshift"] and q.steps[1].mods is None
    assert parse_mods(["ctrl", "Shift", "ctrl"]) == 0x03 and parse_mods(None) == parse_mods([]) == 0


@pytest.mark.parametrize("mods", [["hyper"], ["ctrl", ""], [1], "ctrl+shift", 5])
def test_mods_bad_names(mods):
    with pytest.raises(StickError) as e:
        Plan.from_json({"plan": 1, "steps": [{"do": "type", "text": "a"}, {"do": "click", "mods": mods}]})
    assert e.value.code == "bad_plan" and e.value.data["step"] == 1
    assert e.value.message.startswith("第 2 步：mods")
    if isinstance(mods, list):
        assert "ctrl shift alt gui rctrl rshift ralt rgui" in e.value.message
    with pytest.raises(ValueError):
        parse_mods(mods if isinstance(mods, list) else [mods])


def test_mods_bad_in_python_reported_by_validate():
    p = Plan().scroll(dy=1, mods=["meta", "hyper"])
    assert p.steps[0].mods == ["meta", "hyper"]                # 认不出就原样留着
    with pytest.raises(StickError) as e:
        p.validate()
    assert e.value.code == "bad_plan" and "'hyper'" in e.value.message
    for bad in ({"do": "move_to", "at": [1, 1], "mods": ["ctrl"]}, {"do": "key", "keys": "a", "mods": ["ctrl"]}):
        with pytest.raises(StickError, match="没有字段"):
            Plan.from_json({"plan": 1, "steps": [bad]})


def test_media_step_json():
    p = Plan().media("Volume_Up").media("mute", style=Human(seed=1))
    assert p.steps == [Media("volume_up"), Media("mute", Human(seed=1))]
    d = p.to_json()
    assert d["steps"][0] == {"do": "media", "name": "volume_up"}
    assert Plan.from_json(d) == p
    assert Plan.from_json({"plan": 1, "steps": [{"do": "media", "name": "PLAY_PAUSE"}]}).steps[0].name == "play_pause"
    for bad in ({"do": "media"}, {"do": "media", "name": "louder"}, {"do": "media", "name": 3},
                {"do": "media", "name": "mute", "at": [1, 1]}):
        with pytest.raises(StickError) as e:
            Plan.from_json({"plan": 1, "steps": [bad]})
        assert e.value.code == "bad_plan"
    with pytest.raises(StickError, match="volume_up"):
        Plan().media("louder").validate()


def test_click_count_range():
    Plan().click(count=3).validate()
    for n in (0, 4, True, 2.0):
        with pytest.raises(StickError, match="count"):
            Plan().click(count=n).validate()


def test_schema_new_fields():
    s = json.loads((ROOT / "docs" / "plan-schema.json").read_text(encoding="utf-8"))
    defs = s["$defs"]
    assert defs["media_name"]["enum"] == list(hidtl.MEDIA)
    assert defs["media"]["properties"]["name"] == {"$ref": "#/$defs/media_name"}
    assert defs["click"]["properties"]["count"]["enum"] == [1, 2, 3]
    for name in ("click", "drag", "scroll"):
        assert defs[name]["properties"]["mods"] == {"$ref": "#/$defs/mods"}
    d = Plan().click((1, 1), count=3, mods=["ctrl"]).drag([(0, 0), (1, 1)], mods=["shift"]) \
        .scroll(dy=1, mods=["gui"]).media("next").to_json()
    jsonschema = pytest.importorskip("jsonschema")
    jsonschema.validate(d, s)
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate({"plan": 1, "steps": [{"do": "media", "name": "louder"}]}, s)


# ---- 编译：顺序与时序 ----
def test_robot_click_with_mods_order(scr):
    c = compile_plan(Plan().click((100, 100), mods=["shift", "ctrl"]), scr, CAPS, (500, 500))
    tr = timed(c.records)
    ops = [(r.op, r.a) for _, r in tr if r.op not in (OP_ABS_X,)]
    k_move = max(k for k, (_, r) in enumerate(tr) if r.op == OP_MOVETO)
    k_ctrl, k_shift = first(tr, OP_KEY_DOWN, LCTRL), first(tr, OP_KEY_DOWN, LSHIFT)
    k_down, k_up = first(tr, OP_BTN_DOWN), first(tr, OP_BTN_UP)
    k_shift_up, k_ctrl_up = first(tr, OP_KEY_UP, LSHIFT), first(tr, OP_KEY_UP, LCTRL)
    assert k_move < k_ctrl < k_shift < k_down < k_up < k_shift_up < k_ctrl_up      # 先指向，修饰键包住点击，反序松开
    assert tr[k_down][0] - tr[k_shift][0] == ROBOT_MOD_MS == 8
    assert tr[k_shift_up][0] - tr[k_up][0] == ROBOT_MOD_MS
    assert tr[k_ctrl_up][0] - tr[k_shift_up][0] == 8
    assert (OP_KEY_DOWN, LCTRL) in ops and humanize.simulate(c.records)["clicks"] == [{"button": "left", "count": 1}]
    # 不带 mods 的时间线不变：只少了修饰键
    plain = compile_plan(Plan().click((100, 100)), scr, CAPS, (500, 500))
    assert [r for r in plain.records if r.op in (OP_BTN_DOWN, OP_BTN_UP)] == \
        [Rec(8, OP_BTN_DOWN, 1), Rec(30, OP_BTN_UP, 1)]


def test_robot_drag_and_scroll_with_mods_order(scr):
    c = compile_plan(Plan().drag([(100, 100), (300, 100)], mods=["alt"]).scroll(dy=-2, at=(50, 50), mods=["ctrl"]),
                     scr, CAPS, (500, 500))
    tr = timed(c.records)
    ka, kd, ku, kau = first(tr, OP_KEY_DOWN, LALT), first(tr, OP_BTN_DOWN), first(tr, OP_BTN_UP), \
        first(tr, OP_KEY_UP, LALT)
    moves = [k for k, (_, r) in enumerate(tr) if r.op == OP_MOVETO]
    assert moves[0] < ka < kd < ku < kau                       # 移到起点后才按 alt；拖完松开鼠标键再松 alt
    assert any(kd < k < ku for k in moves) and not any(ka < k < kd for k in moves)
    kc = first(tr, OP_KEY_DOWN, LCTRL, kau)
    kw = first(tr, OP_WHEEL, None, kc)
    kcu = first(tr, OP_KEY_UP, LCTRL, kw)
    assert max(k for k in moves) < kc < kw < kcu               # 移到 at 之后按 ctrl，滚完再松
    assert tr[kw][0] - tr[kc][0] == 8 and tr[kcu][0] - tr[kw][0] == 8
    sim = humanize.simulate(c.records)
    assert sim["wheel"] == [-2, 0] and not sim["held_keys"] and not sim["held_buttons"]


def test_human_mods_gaps_and_repro(scr):
    def plan(seed):
        return (Plan(style=Human(seed=seed)).click((100, 100), mods=["ctrl"])
                .drag([(200, 200), (400, 300)], mods=["shift", "alt"]).scroll(dy=3, mods=["ctrl"])
                .click((600, 400), count=3).media("volume_down"))
    a, b, c = (compile_plan(plan(s), scr, CAPS, (500, 500)) for s in (7, 7, 8))
    assert a.records == b.records and a.records != c.records
    tr = timed(a.records)
    kc, kd, ku, kcu = first(tr, OP_KEY_DOWN, LCTRL), first(tr, OP_BTN_DOWN), first(tr, OP_BTN_UP), \
        first(tr, OP_KEY_UP, LCTRL)
    assert kc < kd < ku < kcu
    assert humanize.MOD_LEAD[0] <= tr[kd][0] - tr[kc][0] <= humanize.MOD_LEAD[1]
    assert humanize.MOD_LAG[0] <= tr[kcu][0] - tr[ku][0] <= humanize.MOD_LAG[1]
    # 拖动：shift、alt 依次按下（间隔 SHIFT_LEAD），反序松开（间隔 SHIFT_LAG）
    ks, ka = first(tr, OP_KEY_DOWN, LSHIFT), first(tr, OP_KEY_DOWN, LALT)
    kau, ksu = first(tr, OP_KEY_UP, LALT), first(tr, OP_KEY_UP, LSHIFT)
    assert ks < ka < kau < ksu
    assert humanize.SHIFT_LEAD[0] <= tr[ka][0] - tr[ks][0] <= humanize.SHIFT_LEAD[1]
    assert humanize.SHIFT_LAG[0] <= tr[ksu][0] - tr[kau][0] <= humanize.SHIFT_LAG[1]
    sim = humanize.simulate(a.records)
    assert sim["clicks"][-1] == {"button": "left", "count": 3} and sim["text"] == "" and not sim["held_keys"]
    r = humanize.simulate(compile_plan(Plan(steps=plan(7).steps), scr, CAPS, (500, 500)).records)
    assert sim["wheel"] == r["wheel"] == [3, 0]


def test_triple_click(scr):
    for style in (Robot(), Human(seed=3)):
        c = compile_plan(Plan(style=style).click((300, 300), count=3), scr, CAPS, (300, 300))
        tr = timed(c.records)
        downs = [t for t, r in tr if r.op == OP_BTN_DOWN]
        ups = [t for t, r in tr if r.op == OP_BTN_UP]
        assert len(downs) == len(ups) == 3
        gaps = [d - u for u, d in zip(ups, downs[1:])]
        if isinstance(style, Robot):
            assert gaps == [30, 30]
        else:
            assert all(humanize.DOUBLE_GAP[0] <= g <= humanize.DOUBLE_GAP[1] for g in gaps)
        assert humanize.simulate(c.records)["clicks"] == [{"button": "left", "count": 3}]


def test_media_compile(scr):
    c = compile_plan(Plan().type("a").media("VOLUME_UP").media("brightness_down"), scr, CAPS)
    tr = timed(c.records)
    cons = [(t, r.a | r.b << 8) for t, r in tr if r.op == OP_CONSUMER]
    up, down = hidtl.MEDIA["volume_up"], hidtl.MEDIA["brightness_down"]
    assert [code for _, code in cons] == [up, 0, down, 0]
    assert cons[1][0] - cons[0][0] == 30                       # Robot 按住 30 ms
    assert all(hidtl.check(r) is None for r in c.records)
    assert humanize.simulate(c.records)["text"] == "a"
    h = compile_plan(Plan(style=Human(seed=5)).media("mute"), scr, CAPS)
    hc = [(t, r.a | r.b << 8) for t, r in timed(h.records) if r.op == OP_CONSUMER]
    assert [x for _, x in hc] == [hidtl.MEDIA["mute"], 0]
    assert humanize.DWELL_MIN <= hc[1][0] - hc[0][0] <= humanize.DWELL_MAX
    assert compile_plan(Plan(style=Human(seed=5)).media("mute"), scr, CAPS).records == h.records


def test_compile_plan_name():
    assert compile_plan_s2 is compile_plan
    assert "compile_plan" in stick_sdk.__all__ and stick_sdk.compile_plan is compile_plan


# ---- 替身 ----
def test_sim_summary_mods_and_media():
    with Sim(displays=[(0, 0, 1920, 1080), (1920, 0, 3840, 1080)]) as sim, sim.connect() as dev:
        with dev.plan() as p:
            p.click((200, 200), mods=["ctrl"]).click((200, 200), mods=["ctrl"])
            p.click((400, 200), count=3)
            p.drag([(500, 500), (2400, 500)], mods=["shift"])           # 按着 shift 拖到副屏（闭环）
            p.scroll(dy=2, at=(800, 800), mods=["ctrl"])
            p.media("play_pause").key("ctrl+s")
        assert p.result["ok"], p.result
        s = sim.summary()
    assert s["clicks"] == [{"at": [200, 200], "button": "left", "count": 2, "mods": ["ctrl"]},
                           {"at": [400, 200], "button": "left", "count": 3}]
    assert s["drags"][0]["mods"] == ["shift"] and s["drags"][0]["to"][0] >= 2398
    assert s["wheel"] == [0, 2] and s["media"] == ["play_pause"]
    assert s["keys"] == ["ctrl+s"]                             # 配鼠标的修饰键不算单按
    assert s["held"] == {"keys": [], "buttons": []}


# ---- 可视化 ----
def test_viz_media_and_mods(scr):
    plan = Plan().click((100, 100), count=3, mods=["ctrl"]).scroll(dy=1, mods=["shift"]).media("mute")
    comp = compile_plan(plan, scr, CAPS, (500, 500))
    tr = viz.trace(comp, scr, CAPS, (500, 500), plan=plan)
    names = [k["key"] for k in tr["keys"]]
    assert "media:mute" in names and names.count("LCTRL") == 1 and "LSHIFT" in names
    m = next(k for k in tr["keys"] if k["key"] == "media:mute")
    assert m["step"] == 3 and m["up"] is not None and m["up"] > m["down"]
    assert [s["do"] for s in tr["steps"]] == ["click", "scroll", "media"]
    html = viz.render_html(plan, comp, scr, CAPS, (500, 500))
    assert "三击" in html and "多媒体" in html and "ctrl+左键" in html and "media:mute" in html


# ---- 核对 ----
def _synth(exp, t0=1000.0):
    flags = {name: (d, u) for name, d, u in V.BUTTON_FLAGS}
    evs = [{"t": t0 + exp.frames[g].ms / 1000, "kind": "key", "vkey": vk, "make": 0, "up": up}
           for (vk, up), g in zip(exp.keys, exp.key_groups)]
    evs += [{"t": t0 + exp.frames[g].ms / 1000, "kind": "mouse", "dx": 0, "dy": 0, "abs": False,
             "buttons": flags[name][up]} for (name, up), g in zip(exp.buttons, exp.button_groups)]
    evs += [{"t": t0, "kind": "mouse", "dx": x * 2, "dy": y * 2, "abs": True, "buttons": 0} for x, y in exp.abs_points]
    return sorted(evs, key=lambda e: e["t"])


def test_verify_mods_and_media(scr):
    plan = (Plan().click((100, 100), mods=["ctrl", "shift"]).drag([(200, 200), (300, 200)], mods=["alt"])
            .media("volume_up").media("mute"))
    recs = compile_plan(plan, scr, CAPS, (500, 500)).records
    exp = V.expected(recs)
    assert exp.media == 2
    assert exp.keys == [(0x11, False), (0x10, False), (0x10, True), (0x11, True), (0x12, False), (0x12, True)]
    assert exp.buttons == [("left", False), ("left", True), ("left", False), ("left", True)]
    evs = _synth(exp)
    v = V.compare(exp, evs)
    assert v["ok"] is True and "多媒体键 2 次不核对" in v["note"]
    # Windows 把 Consumer 转成的音量虚拟键：去掉，不判不一致
    t = evs[-1]["t"] + 0.01
    extra = [{"t": t, "kind": "key", "vkey": 0xAF, "make": 0x30, "up": False},
             {"t": t, "kind": "key", "vkey": 0xAF, "make": 0x30, "up": True}]
    v = V.compare(exp, evs + extra)
    assert v["ok"] is True and v["keys"]["seen"] == 6 and "去掉了 2 个多媒体虚拟键事件" in v["note"]
    # 少了修饰键松开：判不一致
    lossy = [e for e in evs if not (e["kind"] == "key" and e["vkey"] == 0x12 and e["up"])]
    v = V.compare(exp, lossy)
    assert v["ok"] is False and v["keys"]["first_diff"]["planned"] == "ALT up"


def test_verify_media_only_no_events():
    recs = [hidtl.consumer(hidtl.MEDIA["next"]), hidtl.consumer(0, 30), Rec(8, hidtl.OP_RELEASE_ALL)]
    exp = V.expected(recs)
    assert exp.empty() and exp.media == 1

    class Src:
        def start(self):
            pass

        def stop(self):
            pass

        def snapshot(self):
            return []
    with V.Recorder(Src(), settle_s=0) as r:
        pass
    v = r.verify(recs)
    assert v["ok"] is True and "多媒体键 1 次不核对" in v["note"]
