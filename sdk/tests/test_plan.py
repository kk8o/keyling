"""计划：编排器、风格、键名解析、校验、JSON 往返（不碰设备与屏幕）。"""
import copy
import json
import re
from dataclasses import fields
from pathlib import Path

import pytest

from stick import hidtl
from stick.client import StickError
from stick_sdk.plan import (STEP_NAMES, Click, Drag, Human, Key, Media, MoveTo, Plan, Robot, Scroll, Timeline, Type,
                            Wait, parse_key, parse_keys, style_from_json)

ROOT = Path(__file__).resolve().parents[1]

# docs/sdk.md 第 3 节的示例
DOC_EXAMPLE = {
    "plan": 1,
    "style": {"kind": "robot"},
    "guard": {"foreground": {"class": "MSPaintApp"}},
    "frame": {"window": {"class": "MSPaintApp"}, "area": "client", "units": [400, 300], "fit": "contain"},
    "steps": [
        {"do": "move_to", "at": [95, 225]},
        {"do": "drag", "path": [[95, 225], [185, 225], [160, 150]], "speed": 750},
        {"do": "click", "at": [200, 120], "button": "left", "count": 2},
        {"do": "click", "at": [240, 120], "mods": ["ctrl"]},
        {"do": "type", "text": "hello", "style": {"kind": "human", "wpm": 60, "seed": 1}},
        {"do": "key", "keys": "ctrl+s"},
        {"do": "scroll", "dy": -3, "at": [300, 200]},
        {"do": "media", "name": "volume_up"},
        {"do": "wait", "ms": 200},
        {"do": "timeline", "file": "x.bin"},
    ],
}


def _full_plan() -> Plan:
    recs = [hidtl.Rec(0, hidtl.OP_KEY_DOWN, hidtl.KEYS["A"], 0x02), hidtl.Rec(30, hidtl.OP_KEY_UP)]
    return (Plan(style=Human(wpm=70, typos=0.05, think=(100, 300), seed=3),
                 guard={"foreground": {"class": "Notepad"}, "within": {"window": {"title": "x", "match": "contains"}}},
                 frame={"rect": [0, 0, 800, 600], "units": [1, 1], "fit": "stretch", "margin": 10},
                 dry_run=True, checkpoint_ms=0, verify=True)
            .move_to((10, 20))
            .move_to((1.5, 2.5), style=Robot())
            .click()
            .click((5, 5), button="right", count=2, style=Human(seed=9))
            .drag([(0, 0), (10, 10), (20, 0)])
            .drag([(0, 0), (1, 1)], button="middle", speed=300.5)
            .type("Hello, World!\n\t~")
            .key("ctrl+shift+s")
            .key(["alt+f4", "enter", "a"])
            .scroll(dy=-3)
            .scroll(dx=2, at=(100, 100))
            .scroll(dy=1, mods=["rctrl"], style=Human(seed=2))
            .media("mute")
            .media("next", style=Human(seed=4))
            .wait(0)
            .wait(600000)
            .timeline(file="x.bin")
            .click((6, 6), count=3, mods=["ctrl", "shift"])
            .drag([(0, 0), (5, 5)], mods=["alt"])
            .timeline(records=recs))


def _err(fn, code="bad_plan"):
    with pytest.raises(StickError) as ei:
        fn()
    assert ei.value.code == code, ei.value
    return ei.value


# ---- 风格 ----

def test_style_json():
    assert Robot().to_json() == {"kind": "robot"}
    assert Human().to_json() == {"kind": "human", "wpm": 55, "typos": 0.0, "think": [150, 600]}
    assert Human(seed=0).to_json()["seed"] == 0
    for s in (Robot(), Human(), Human(wpm=5, typos=0.2, think=(0, 0), seed=42), Human(wpm=250)):
        assert style_from_json(s.to_json()) == s
    assert style_from_json(None) is None
    assert style_from_json({"kind": "human"}) == Human()
    assert style_from_json({"kind": "human", "think": [1, 2], "seed": None}) == Human(think=(1, 2))


@pytest.mark.parametrize("d", [
    {"kind": "robo"}, {}, "robot", {"kind": "robot", "wpm": 50}, {"kind": "human", "speed": 1},
    {"kind": "human", "wpm": 4}, {"kind": "human", "wpm": 251}, {"kind": "human", "wpm": "60"},
    {"kind": "human", "wpm": True}, {"kind": "human", "typos": -0.01}, {"kind": "human", "typos": 0.21},
    {"kind": "human", "think": [600, 150]}, {"kind": "human", "think": [-1, 5]}, {"kind": "human", "think": [1.5, 5]},
    {"kind": "human", "think": [1]}, {"kind": "human", "think": 100}, {"kind": "human", "seed": 1.5},
])
def test_style_bad(d):
    with pytest.raises(ValueError):
        style_from_json(d)


# ---- 键名 ----

@pytest.mark.parametrize("combo, want", [
    ("s", (0, hidtl.KEYS["S"])),
    ("S", (0, hidtl.KEYS["S"])),
    ("ctrl+s", (0x01, hidtl.KEYS["S"])),
    ("Ctrl+Shift+S", (0x03, hidtl.KEYS["S"])),
    (" ctrl + alt + delete ", (0x05, hidtl.KEYS["DELETE"])),
    ("gui+r", (0x08, hidtl.KEYS["R"])),
    ("rctrl+rshift+ralt+rgui+x", (0xF0, hidtl.KEYS["X"])),
    ("enter", (0, 0x28)), ("ESC", (0, 0x29)), ("f5", (0, 0x3E)), ("F12", (0, 0x45)), ("pause", (0, 0x48)), ("menu", (0, 0x65)), ("pgdn", (0, 0x4E)),
    ("1", (0, 0x1E)), ("0", (0, 0x27)),
    ("lshift", (0, 0xE1)), ("ctrl+lgui", (0x01, 0xE3)),
    ("/", (0, hidtl.KEYS["SLASH"])), ("ctrl+/", (0x01, hidtl.KEYS["SLASH"])),
    ("?", (0x02, hidtl.KEYS["SLASH"])), ("!", (0x02, 0x1E)), ("[", (0, 0x2F)), ("\\", (0, 0x31)),
    ("+", (0x02, hidtl.KEYS["EQUAL"])), ("ctrl++", (0x03, hidtl.KEYS["EQUAL"])),
    ("ctrl+shift++", (0x03, hidtl.KEYS["EQUAL"])), ("ctrl+-", (0x01, hidtl.KEYS["MINUS"])),
    ("ctrl+ctrl+a", (0x01, 0x04)),
    # 别名：win / cmd / super / meta = gui，control = ctrl，option = alt；单键 win、return、escape、del、pageup
    ("win+r", (0x08, hidtl.KEYS["R"])), ("Cmd+S", (0x08, hidtl.KEYS["S"])), ("control+s", (0x01, hidtl.KEYS["S"])),
    ("option+tab", (0x04, hidtl.KEYS["TAB"])), ("win", (0, hidtl.KEYS["LGUI"])), ("return", (0, 0x28)),
    ("escape", (0, 0x29)), ("ctrl+alt+del", (0x05, hidtl.KEYS["DELETE"])), ("pageup", (0, hidtl.KEYS["PGUP"])),
])
def test_parse_key(combo, want):
    assert parse_key(combo) == want


@pytest.mark.parametrize("combo", [
    "", "  ", "ctrl+", "ctrl", "shift", "foo", "ctrl+foo", "hyper+s", "ctrl+shift+", "+a", "a+b",
    "++", "é", "ctrl+é", "\n", "space bar", 5, None,
])
def test_parse_key_bad(combo):
    with pytest.raises(ValueError):
        parse_key(combo)


def test_parse_keys():
    assert parse_keys("ctrl+c") == [(0x01, hidtl.KEYS["C"])]
    assert parse_keys(["ctrl+a", "delete"]) == [(0x01, 0x04), (0, 0x4C)]
    for bad in ([], (), "", ["a", "nope"], 3, [3]):
        with pytest.raises(ValueError):
            parse_keys(bad)


def test_shift_hint():
    with pytest.raises(ValueError, match="lshift"):
        parse_key("ctrl+shift")


# ---- 编排器 ----

def test_builder_appends_and_chains():
    p = Plan()
    assert p.move_to((1, 2)) is p
    assert p.click() is p and p.drag([(0, 0), (1, 1)]) is p and p.type("x") is p and p.key("a") is p
    assert p.scroll(dy=1) is p and p.wait(5) is p and p.timeline(file="f") is p
    assert p.steps == [MoveTo((1, 2)), Click(), Drag([(0, 0), (1, 1)]), Type("x"), Key("a"), Scroll(dy=1),
                       Wait(5), Timeline(file="f")]
    assert p.style == Robot() and p.guard is None and p.frame is None and not p.dry_run and p.checkpoint_ms == 200
    assert p.verify is False
    p.validate()
    _full_plan().validate()


def test_step_names_cover_all():
    assert set(STEP_NAMES.values()) == {MoveTo, Click, Drag, Type, Key, Scroll, Media, Wait, Timeline}


# ---- JSON ----

def test_to_json_omits_defaults():
    p = Plan().move_to((1, 2)).click().click((3, 4), button="left", count=1).drag([(0, 0), (1, 1)], speed=750)
    p.scroll(dy=2).timeline(file="t.bin").type("a", style=Human(seed=1))
    assert p.to_json() == {"plan": 1, "style": {"kind": "robot"}, "steps": [
        {"do": "move_to", "at": [1, 2]},
        {"do": "click"},
        {"do": "click", "at": [3, 4]},
        {"do": "drag", "path": [[0, 0], [1, 1]]},
        {"do": "scroll", "dy": 2},
        {"do": "timeline", "file": "t.bin"},
        {"do": "type", "text": "a", "style": {"kind": "human", "wpm": 55, "typos": 0.0, "think": [150, 600], "seed": 1}},
    ]}


def test_roundtrip_full():
    p = _full_plan()
    j = p.to_json()
    assert j["dry_run"] is True and j["checkpoint_ms"] == 0 and j["verify"] is True
    assert j["steps"][-1]["records"] == [{"dt": 0, "op": "key_down", "a": 4, "b": 2, "c": 0},
                                         {"dt": 30, "op": "key_up", "a": 0, "b": 0, "c": 0}]
    q = Plan.from_json(j)
    assert q == p
    assert q.to_json() == j
    # 经过真正的 JSON 文本也一样
    assert Plan.from_json(json.loads(json.dumps(j))).to_json() == j
    assert isinstance(q.steps[-1].records[0], hidtl.Rec) and q.steps[-1].records[0].op == hidtl.OP_KEY_DOWN
    assert q.steps[0].at == (10, 20) and q.steps[4].path == [(0, 0), (10, 10), (20, 0)]


@pytest.mark.parametrize("i", range(20))
def test_roundtrip_each_step(i):
    s = _full_plan().steps[i]
    p = Plan(steps=[s])
    j = p.to_json()
    assert Plan.from_json(j) == p and Plan.from_json(j).to_json() == j


def test_to_json_does_not_alias():
    g = {"foreground": {"class": "A"}}
    p = Plan(guard=g)
    p.to_json()["guard"]["foreground"]["class"] = "B"
    assert g["foreground"]["class"] == "A"
    d = Plan(guard=g).to_json()
    q = Plan.from_json(d)
    d["guard"]["foreground"]["class"] = "C"
    assert q.guard["foreground"]["class"] == "A"


def test_frame_object_becomes_dict():
    class FakeFrame:
        def to_json(self):
            return {"rect": [0, 0, 100, 100], "units": [10, 10]}
    p = Plan(frame=FakeFrame()).move_to((1, 1))
    p.validate()
    j = p.to_json()
    assert j["frame"] == {"rect": [0, 0, 100, 100], "units": [10, 10]}
    q = Plan.from_json(j)
    assert isinstance(q.frame, dict) and q.to_json() == j


def test_doc_example():
    p = Plan.from_json(copy.deepcopy(DOC_EXAMPLE))
    assert p.guard == DOC_EXAMPLE["guard"] and p.frame == DOC_EXAMPLE["frame"]
    assert isinstance(p.guard, dict) and isinstance(p.frame, dict)
    assert [type(s) for s in p.steps] == [MoveTo, Drag, Click, Click, Type, Key, Scroll, Media, Wait, Timeline]
    assert p.steps[3].mods == ["ctrl"] and p.steps[7] == Media("volume_up")
    assert p.steps[4].style == Human(wpm=60, seed=1)
    assert p.steps[2] == Click((200, 120), "left", 2)
    j = p.to_json()
    assert "speed" not in j["steps"][1] and "button" not in j["steps"][2]       # 默认值省略
    assert Plan.from_json(j).to_json() == j


def test_doc_example_matches_sdk_md():
    """sdk.md 第 3 节的 JSON 代码块与本文件的 DOC_EXAMPLE 一致（文档改了测试会提醒）。"""
    md = (ROOT / "docs" / "sdk.md").read_text(encoding="utf-8")
    sec = md.split("## 3.", 1)[1]
    block = re.search(r"```json\n(.*?)```", sec, re.S).group(1)
    assert json.loads(block) == DOC_EXAMPLE


def test_from_json_minimal_and_defaults():
    p = Plan.from_json({"plan": 1, "steps": []})
    assert p == Plan()
    assert p.to_json() == {"plan": 1, "style": {"kind": "robot"}, "steps": []}
    p = Plan.from_json({"$schema": "x", "plan": 1, "steps": [{"do": "click", "at": None, "style": None}]})
    assert p.steps == [Click()]


# ---- 坏计划 ----

def _plan(*steps, **top):
    return {"plan": 1, **top, "steps": list(steps)}


@pytest.mark.parametrize("d, frag", [
    ("x", "计划必须是对象"),
    ({"steps": []}, "plan 必须是 1"),
    ({"plan": 2, "steps": []}, "plan 必须是 1"),
    ({"plan": True, "steps": []}, "plan 必须是 1"),
    ({"plan": 1}, "steps"),
    ({"plan": 1, "steps": {}}, "steps"),
    (_plan(extra=1), "没有字段"),
    (_plan(style={"kind": "fast"}), "style"),
    (_plan(style={"kind": "human", "wpm": 1000}), "wpm"),
    (_plan(guard="x"), "guard"),
    (_plan(guard={}), "guard"),
    (_plan(guard={"background": {}}), "guard"),
    (_plan(guard={"foreground": {}}), "guard.foreground"),
    (_plan(guard={"foreground": {"cls": "A"}}), "guard.foreground"),
    (_plan(guard={"foreground": {"class": "A", "match": "regex"}}), "match"),
    (_plan(guard={"within": {"area": "client"}}), "window"),
    (_plan(guard={"within": {"window": {"class": "A"}, "area": "screen"}}), "area"),
    (_plan(frame={"units": [1, 1]}), "frame"),
    (_plan(frame={"window": {"class": "A"}, "rect": [0, 0, 1, 1], "units": [1, 1]}), "frame"),
    (_plan(frame={"window": {"class": "A"}}), "units"),
    (_plan(frame={"window": {"class": "A"}, "units": [0, 1]}), "units"),
    (_plan(frame={"window": {"class": "A"}, "units": [1, 1], "fit": "cover"}), "fit"),
    (_plan(frame={"window": {"class": "A"}, "units": [1, 1], "margin": -1}), "margin"),
    (_plan(frame={"window": {"class": "A"}, "units": [1, 1], "zoom": 2}), "frame"),
    (_plan(frame={"rect": [0, 0, 0, 10], "units": [1, 1]}), "rect"),
    (_plan(frame={"rect": [0, 0, 10, 10], "area": "client", "units": [1, 1]}), "area"),
    (_plan(dry_run="yes"), "dry_run"),
    (_plan(checkpoint_ms=-1), "checkpoint_ms"),
    (_plan(verify="yes"), "verify"),
    (_plan(verify=1), "verify"),
    (_plan(verify=None), "verify"),
])
def test_bad_plan_level(d, frag):
    e = _err(lambda: Plan.from_json(d))
    assert frag in e.message and "第" not in e.message.split("：")[0]


BAD_STEPS = [
    ("x", "步骤必须是对象"),
    ({"at": [1, 2]}, "do"),
    ({"do": "jump"}, "do"),
    ({"do": "move_to"}, "缺 at"),
    ({"do": "move_to", "at": [1, 2], "button": "left"}, "没有字段"),
    ({"do": "move_to", "at": [1]}, "at"),
    ({"do": "move_to", "at": [1, "2"]}, "at"),
    ({"do": "move_to", "at": [1, True]}, "at"),
    ({"do": "move_to", "at": "1,2"}, "at"),
    ({"do": "move_to", "at": [1, 2], "style": {"kind": "human", "typos": 1}}, "style"),
    ({"do": "click", "button": "middle-ish"}, "button"),
    ({"do": "click", "count": 4}, "count"),
    ({"do": "click", "count": True}, "count"),
    ({"do": "click", "at": [None, 1]}, "at"),
    ({"do": "drag", "path": [[0, 0]]}, "path"),
    ({"do": "drag", "path": [[0, 0], [1]]}, "path[1]"),
    ({"do": "drag", "path": "abc"}, "path"),
    ({"do": "drag", "path": [[0, 0], [1, 1]], "speed": 0}, "speed"),
    ({"do": "drag", "path": [[0, 0], [1, 1]], "button": "wheel"}, "button"),
    ({"do": "type", "text": 5}, "text"),
    ({"do": "type"}, "缺 text"),
    ({"do": "key", "keys": "ctrl+nope"}, "nope"),
    ({"do": "key", "keys": "hyper+a"}, "hyper"),
    ({"do": "key", "keys": []}, "keys"),
    ({"do": "key", "keys": ["a", 1]}, "按键"),
    ({"do": "scroll"}, "都是 0"),
    ({"do": "scroll", "dy": 1.5}, "整数"),
    ({"do": "scroll", "dy": 1, "at": [1]}, "at"),
    ({"do": "wait", "ms": -1}, "ms"),
    ({"do": "wait", "ms": 600001}, "ms"),
    ({"do": "wait", "ms": 1.5}, "ms"),
    ({"do": "wait", "ms": 5, "style": {"kind": "robot"}}, "没有字段"),
    ({"do": "timeline"}, "二选一"),
    ({"do": "timeline", "file": "a", "records": []}, "二选一"),
    ({"do": "timeline", "file": ""}, "file"),
    ({"do": "timeline", "records": []}, "records"),
    ({"do": "timeline", "records": "x"}, "records"),
    ({"do": "timeline", "records": [{"dt": 0}]}, "records[0]"),
    ({"do": "timeline", "records": [{"dt": 0, "op": "jump"}]}, "records[0].op"),
    ({"do": "timeline", "records": [{"dt": 0, "op": "nop", "z": 1}]}, "records[0]"),
    ({"do": "timeline", "records": [{"dt": "0", "op": "nop"}]}, "整数"),
    ({"do": "timeline", "records": [{"dt": 0, "op": "nop"}, {"dt": 6000, "op": "nop"}]}, "records[1]"),
    ({"do": "timeline", "records": [{"dt": 0, "op": "key_down", "a": 0xFF}]}, "键码"),
    ({"do": "timeline", "records": [{"dt": 0, "op": 99}]}, "op"),
]


@pytest.mark.parametrize("step, frag", BAD_STEPS)
def test_bad_step(step, frag):
    good = {"do": "wait", "ms": 1}
    e = _err(lambda: Plan.from_json(_plan(good, good, step)))
    assert e.message.startswith("第 3 步："), e.message
    assert frag in e.message, e.message
    assert e.data == {"step": 2}


def test_bad_text():
    e = _err(lambda: Plan.from_json(_plan({"do": "type", "text": "ok"}, {"do": "type", "text": "héllo\r中"})), "bad_text")
    assert e.message.startswith("第 2 步：") and "'é'" in e.message and "'\\r'" in e.message
    assert e.data == {"step": 1}
    Plan().type("".join(hidtl.ASCII)).validate()
    Plan().type("").validate()


def test_validate_python_objects():
    _err(lambda: Plan(style="robot").validate())
    _err(lambda: Plan(style=Human(wpm=0)).validate())
    _err(lambda: Plan(steps=["click"]).validate())
    _err(lambda: Plan(frame=object()).validate())
    e = _err(lambda: Plan().wait(1).click(count=0).validate())
    assert e.message.startswith("第 2 步：")
    e = _err(lambda: Plan().timeline(records=[hidtl.Rec(0, hidtl.OP_NOP, 1)]).validate())
    assert "records[0]" in e.message
    e = _err(lambda: Plan().timeline(records=[{"dt": 0, "op": "nop"}]).validate())
    assert "hidtl.Rec" in e.message
    e = _err(lambda: Plan().type("✓").validate(), "bad_text")
    assert e.message.startswith("第 1 步：")
    # 坐标可以是列表
    Plan().move_to([1, 2]).drag([[0, 0], (1, 1)]).validate()


# ---- schema ----

def _schema():
    return json.loads((ROOT / "docs" / "plan-schema.json").read_text(encoding="utf-8"))


def test_schema_steps_match_code():
    s = _schema()
    assert s["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    defs = s["$defs"]
    assert defs["step"]["properties"]["do"]["enum"] == list(STEP_NAMES)
    refs = [r["$ref"].rsplit("/", 1)[1] for r in defs["step"]["oneOf"]]
    assert refs == list(STEP_NAMES)
    for name, cls in STEP_NAMES.items():
        props = defs[name]["properties"]
        assert props["do"] == {"const": name}
        assert set(props) - {"do"} == {f.name for f in fields(cls)}, name
        assert defs[name]["additionalProperties"] is False
    assert set(s["properties"]) == {"$schema", "plan", "style", "guard", "frame", "dry_run", "verify", "checkpoint_ms", "keyset",
                                    "steps"}
    assert s["properties"]["verify"]["type"] == "boolean" and s["properties"]["verify"]["default"] is False


def test_schema_enums_match_hidtl():
    defs = _schema()["$defs"]
    assert defs["button"]["enum"] == list(hidtl.BUTTONS)
    assert defs["record"]["properties"]["op"]["oneOf"][0]["enum"] == list(hidtl.OP_NAMES.values())
    h = defs["human"]["properties"]
    assert (h["wpm"]["minimum"], h["wpm"]["maximum"]) == (5, 250)
    assert (h["typos"]["minimum"], h["typos"]["maximum"]) == (0, 0.2)
    pat = re.compile(defs["type"]["properties"]["text"]["pattern"])
    assert {chr(i) for i in range(256) if pat.match(chr(i))} == set(hidtl.ASCII)


# ---- verify ----

def test_verify_field():
    """verify：默认 False 且 JSON 里省略；true 时写 "verify": true，往返不丢；Session.plan 之外也能直接构造。"""
    assert "verify" not in Plan().to_json()
    assert Plan.from_json({"plan": 1, "steps": []}).verify is False
    assert Plan.from_json({"plan": 1, "verify": False, "steps": []}).to_json() == Plan().to_json()
    p = Plan(verify=True).click((1, 2))
    p.validate()
    j = p.to_json()
    assert j["verify"] is True
    q = Plan.from_json(json.loads(json.dumps(j)))
    assert q == p and q.verify is True and q.to_json() == j
    _err(lambda: Plan(verify="yes").validate())
    _err(lambda: Plan(verify=1).validate())


# ---- 示例计划文件 ----

PLAN_FILES = sorted((ROOT / "examples" / "plans").glob("*.json"))


def test_plan_files_exist():
    assert ROOT / "examples" / "plans" / "notepad_hello.json" in PLAN_FILES


@pytest.mark.parametrize("path", PLAN_FILES, ids=lambda p: p.name)
def test_plan_file_valid(path):
    d = json.loads(path.read_text(encoding="utf-8"))
    p = Plan.from_json(d)
    p.validate()
    j = p.to_json()
    assert Plan.from_json(j).to_json() == j
    jsonschema = pytest.importorskip("jsonschema")
    jsonschema.validate(d, _schema())


def test_notepad_hello():
    d = json.loads((ROOT / "examples" / "plans" / "notepad_hello.json").read_text(encoding="utf-8"))
    p = Plan.from_json(d)
    assert p.guard == {"foreground": {"class": "Notepad"}}
    assert p.frame["window"] == {"class": "Notepad"} and p.frame["area"] == "client" and p.frame["units"] == [100, 100]
    assert p.verify is True and p.style == Robot()
    assert [type(s) for s in p.steps] == [Click, Type, Key]
    assert p.steps[0].at == (50, 50)
    assert isinstance(p.steps[1].style, Human) and p.steps[1].text
    assert p.steps[2].keys == "ctrl+end"


def test_keyset_87_default():
    for k in ("f13", "ctrl+F24", "numlock"):
        with pytest.raises(ValueError, match="87"):
            parse_key(k)
        parse_key(k, "full")
    assert parse_keys(["f13", "shift+f14"], "full") == [(0, 0x68), (0x02, 0x69)]
    with pytest.raises(ValueError, match="keyset"):
        parse_key("a", "104")


def test_plan_keyset():
    with pytest.raises(StickError) as e:
        Plan().key("f13").validate()
    assert e.value.code == "bad_plan" and "87" in str(e.value)
    p = Plan(keyset="full").key("f13")
    p.validate()
    d = p.to_json()
    assert d["keyset"] == "full" and Plan.from_json(d).keyset == "full"
    assert "keyset" not in Plan().key("f12").to_json()
    with pytest.raises(StickError):
        Plan.from_json({"plan": 1, "keyset": "full", "steps": [{"do": "key", "keys": "f13"}]} | {"keyset": "all"})
