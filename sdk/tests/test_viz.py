"""计划可视化：Segment.owners、trace 的内容（键配对、点击位置、步骤时段、同步点）、render_html 的 SVG 与自包含、show 写文件。
替身屏幕（FakeBackend），不碰设备。"""
import re
import xml.etree.ElementTree as ET

import pytest

from stick.hidtl import OP_RELEASE_ALL
from stick_sdk import compile as C
from stick_sdk import viz
from stick_sdk.compile import Caps, compile_plan_s2
from stick_sdk.plan import Human, Plan
from stick_sdk.run import Session
from stick_sdk.screen import Display, FakeBackend, Rect, Screen, WinInfo

PRIMARY = Rect(0, 0, 1920, 1080)
SECOND = Rect(1920, 0, 3200, 1024)
NOTE = WinInfo(0x20, "无标题 - 记事本", "Notepad", "notepad.exe", Rect(320, 160, 1400, 860), Rect(328, 211, 1392, 852))


@pytest.fixture
def one():
    return Screen(FakeBackend(displays_=[Display(PRIMARY, True)], windows_=[NOTE], foreground_=0x20,
                              cursor_=(960, 540)))


@pytest.fixture
def two():
    return Screen(FakeBackend(displays_=[Display(PRIMARY, True), Display(SECOND, False)], windows_=[NOTE],
                              foreground_=0x20, cursor_=(960, 540)))


def robot_plan() -> Plan:
    return (Plan().click((100, 100)).drag([(200, 200), (400, 300), (500, 200)]).type("Hi!")
            .key("ctrl+s").scroll(dy=-3, at=(800, 500)))


def second_plan() -> Plan:
    return (Plan().move_to((2500, 400)).click((2600, 500), style=Human(seed=3)).click((300, 300), count=2)
            .type("ok"))


def pos_at(tr, t):
    """trace 路径在 t 时刻（含）的位置。"""
    last = None
    for p in tr["path"]:
        if p[0] > t:
            break
        last = (p[1], p[2])
    return last


def check_common(tr, comp, nsteps):
    """所有 trace 都该满足的：时刻单调、步骤时段单调、键 / 鼠标键配对、duration 与规划一致。"""
    assert tr["duration_ms"] == comp.planned_ms
    ts = [p[0] for p in tr["path"]]
    assert ts == sorted(ts)
    st = tr["steps"]
    assert [s["i"] for s in st] == list(range(1, nsteps + 1))
    for a, b in zip(st, st[1:]):
        assert a["start"] <= a["end"] <= b["start"] <= b["end"]
    assert st[-1]["end"] <= tr["duration_ms"]
    for k in tr["keys"] + tr["buttons"]:
        assert k["up"] is not None and k["up"] >= k["down"], k
        s = st[k["step"] - 1]
        assert s["start"] <= k["down"] <= s["end"], (k, s)
    for w in tr["wheel"]:
        assert st[w["step"] - 1]["start"] <= w["t"] <= st[w["step"] - 1]["end"]


# ---- Segment.owners ----
@pytest.mark.parametrize("make", [robot_plan, second_plan])
def test_owners_match_records(two, make, monkeypatch):
    monkeypatch.setattr(C, "MAX_SEG", 40)          # 逼出多段，检查拆段后仍对齐
    plan = make()
    comp = compile_plan_s2(plan, two, Caps(PRIMARY, True), (960, 540))
    assert len(comp.segments) > 2
    allo = []
    for seg in comp.segments:
        assert len(seg.owners) == len(seg.records)
        assert seg.owners[0] == seg.steps[0] and seg.owners[-1] == seg.steps[1] - 1
        allo += seg.owners
    assert allo == sorted(allo)
    assert set(allo) <= set(range(len(plan.steps)))
    assert comp.records[-1].op == OP_RELEASE_ALL and allo[-1] == len(plan.steps) - 1   # 收尾记到最后一步


def test_owners_default_compile_unchanged(one):
    """owners 只是附加：记录与旧行为一致（同一计划两次编译完全相同，段数不变）。"""
    a = compile_plan_s2(robot_plan(), one, Caps(PRIMARY, False), (960, 540))
    b = compile_plan_s2(robot_plan(), one, Caps(PRIMARY, False), (960, 540))
    assert a.records == b.records and len(a.segments) == 1
    assert a.segments[0].owners == b.segments[0].owners


# ---- trace ----
def test_trace_robot(one):
    plan = robot_plan()
    caps = Caps(PRIMARY, False)
    comp = compile_plan_s2(plan, one, caps, (960, 540))
    tr = viz.trace(comp, one, caps, (960, 540), plan=plan)
    check_common(tr, comp, 5)
    assert [s["do"] for s in tr["steps"]] == ["click", "drag", "type", "key", "scroll"]
    assert tr["path"][0] == [0, 960, 540, False]
    assert not any(p[3] for p in tr["path"])                    # 单屏绝对移动：全是精确位置
    assert tuple(tr["path"][-1][1:3]) == comp.end_cursor
    # 点击与拖动
    b1, b2 = tr["buttons"]
    assert (b1["button"], b1["at"], b1["step"]) == ("left", [100, 100], 1)
    assert pos_at(tr, b1["up"]) == (100, 100)
    assert (b2["at"], b2["step"]) == ([200, 200], 2)
    assert pos_at(tr, b2["up"]) == (500, 200)
    assert (400, 300) in {(p[1], p[2]) for p in tr["path"] if b2["down"] <= p[0] <= b2["up"]}   # 拐点落到
    # 打字（Robot 用 KEY_DOWN 的修饰位带 Shift）与组合键
    assert [k["key"] for k in tr["keys"] if k["step"] == 3] == ["shift+H", "I", "shift+1"]
    ks = {k["key"]: k for k in tr["keys"] if k["step"] == 4}
    assert set(ks) == {"LCTRL", "S"}
    assert ks["LCTRL"]["down"] < ks["S"]["down"] < ks["S"]["up"] < ks["LCTRL"]["up"]
    # 滚轮
    assert tr["wheel"] == [{"t": tr["wheel"][0]["t"], "dx": 0, "dy": -3, "at": [800, 500], "step": 5}]
    assert tr["syncs"] == []


def test_trace_without_plan_and_cursor(one):
    """不给 plan：do 为 None，步数按段推；不给起点光标：路径从第一次绝对移动开始。"""
    caps = Caps(PRIMARY, False)
    comp = compile_plan_s2(robot_plan(), one, caps, None)
    tr = viz.trace(comp, one, caps)
    assert len(tr["steps"]) == 5 and all(s["do"] is None for s in tr["steps"])
    assert tr["path"][0][1:3] == [100, 100]
    assert tr["buttons"][0]["at"] == [100, 100]


def test_trace_human(one):
    plan = (Plan(style=Human(wpm=70, seed=5)).click((300, 400)).type("Hello World").key("ctrl+a")
            .drag([(500, 500), (700, 520)]))
    caps = Caps(PRIMARY, False)
    comp = compile_plan_s2(plan, one, caps, (960, 540))
    tr = viz.trace(comp, one, caps, (960, 540), plan=plan)
    check_common(tr, comp, 4)
    assert comp.seed == 5
    b1, b2 = tr["buttons"]
    assert b1["at"] == [300, 400] and pos_at(tr, b1["up"]) == (300, 400)
    assert b2["at"] == [500, 500] and pos_at(tr, b2["up"]) == (700, 520)
    typed = [k["key"].split("+")[-1] for k in tr["keys"] if k["step"] == 2 and "SHIFT" not in k["key"]]
    assert typed == list("HELLO") + ["SPACE"] + list("WORLD")
    # 同一种子，同一份 trace
    again = viz.trace(compile_plan_s2(plan, one, caps, (960, 540)), one, caps, (960, 540), plan=plan)
    assert again == tr


def test_trace_second_screen_sync(two):
    plan = second_plan()
    caps = Caps(PRIMARY, True)
    comp = compile_plan_s2(plan, two, caps, (960, 540))
    assert comp.syncs >= 2
    tr = viz.trace(comp, two, caps, (960, 540), plan=plan)
    check_common(tr, comp, 4)
    targets = [s["target"] for s in tr["syncs"]]
    assert [2500, 400] in targets and [2600, 500] in targets
    assert [s["step"] for s in tr["syncs"]] == sorted(s["step"] for s in tr["syncs"])
    for s in tr["syncs"]:                          # 同步点时刻到达目标，且落在本步时段里
        assert pos_at(tr, s["t"]) == tuple(s["target"])
        st = tr["steps"][s["step"] - 1]
        assert st["start"] <= s["t"] <= st["end"]
    est = [p for p in tr["path"] if p[3]]
    assert est and all(SECOND.left - 10 <= p[1] < SECOND.right for p in est)   # 估计点都在副屏一侧
    clicks = [b for b in tr["buttons"]]
    assert clicks[0]["at"] == [2600, 500] and clicks[0]["step"] == 2
    assert [b["at"] for b in clicks[1:]] == [[300, 300], [300, 300]]            # 双击
    assert all(b["step"] == 3 for b in clicks[1:])
    assert not tr["path"][-1][3] and tuple(tr["path"][-1][1:3]) == (300, 300)


def test_trace_unknown_cursor_read_sync(two):
    """没有绝对指针、起点光标未知：先读一次光标（同步段里没有相对移动），估计在目标。"""
    caps = Caps(None, True)
    plan = Plan().move_to((500, 500)).click()
    comp = compile_plan_s2(plan, two, caps, None)
    tr = viz.trace(comp, two, caps, None, plan=plan)
    assert tr["syncs"][0]["target"] == [500, 500] and tr["syncs"][0]["step"] == 1
    assert tr["path"][0][1:] == [500, 500, True]
    assert tr["buttons"][0]["at"] == [500, 500] and tr["buttons"][0]["step"] == 2


# ---- render_html ----
SVG_RE = re.compile(r"<svg\b.*?</svg>", re.S)


def svgs_of(html: str) -> list:
    parts = SVG_RE.findall(html)
    assert parts
    return [ET.fromstring(p) for p in parts]          # 每个 SVG 都是合法 XML


@pytest.mark.parametrize("which", ["robot", "second", "human"])
def test_render_html_valid_selfcontained(one, two, which):
    if which == "robot":
        scr, caps, plan = one, Caps(PRIMARY, False), robot_plan()
    elif which == "second":
        scr, caps, plan = two, Caps(PRIMARY, True), second_plan()
    else:
        scr, caps = one, Caps(PRIMARY, False)
        plan = Plan(style=Human(seed=9)).click((300, 400)).type('<a & "b">\n').scroll(dy=2, dx=-1)
    comp = compile_plan_s2(plan, scr, caps, (960, 540))
    html = viz.render_html(plan, comp, scr, caps, (960, 540), title="预览 <测试>")
    assert html.startswith("<!doctype html>")
    low = html.lower()
    assert "http://" not in low and "https://" not in low
    assert "<script" not in low and "<link" not in low and "@import" not in low and "url(" not in low
    assert ":root{" in html and "prefers-color-scheme: dark" in html
    assert "<title>预览 &lt;测试&gt;</title>" in html
    desk, tl = [t for t in svgs_of(html) if t.get("class") == "chart"]
    for t in (desk, tl):
        assert t.get("viewBox") and t.get("class") == "chart"
    titles = [e.text or "" for e in desk.iter("title")]
    assert any("主屏" in x for x in titles) and any("绝对指针范围" in x for x in titles)
    assert any("第 1 步" in x for x in titles)
    lanes = [e.text for e in tl.iter("text") if e.get("class") == "lane"]
    assert lanes == ["步骤", "键", "鼠标键", "滚轮", "同步点"]
    assert sum(1 for e in tl.iter("title") if (e.text or "").startswith("第 ")) == len(plan.steps)
    if which == "second":
        assert any("同步点" in (e.text or "") for e in desk.iter("title"))
        assert any("显示器 2" in (e.text or "") for e in desk.iter("title"))
        assert "规划时长 · 估计" in html


def test_render_html_windows_and_frame(one):
    q = {"class": "Notepad"}
    plan = Plan.from_json({"plan": 1, "guard": {"foreground": q, "within": {"window": {"class": "Nope"}}},
                           "frame": {"window": q, "units": [100, 100], "fit": "stretch"},
                           "steps": [{"do": "click", "at": [50, 50]}, {"do": "key", "keys": "ctrl+end"}]})
    caps = Caps(PRIMARY, False)
    comp = compile_plan_s2(plan, one, caps, (960, 540))
    html = viz.render_html(plan.to_json(), comp, one, caps, (960, 540))   # dict 计划也收
    desk = svgs_of(html)[0]
    titles = " ".join(e.text or "" for e in desk.iter("title"))
    assert "窗口 · Notepad" in titles and "前台条件" in titles and "坐标框" in titles
    assert "未找到窗口" in html and "Nope" in html


# ---- show ----
def test_show_writes_file(two, tmp_path):
    s = Session(None, two, Caps(PRIMARY, True))
    out = viz.show(second_plan(), s, tmp_path / "sub" / "plan.html")
    assert out == tmp_path / "sub" / "plan.html" and out.is_file()
    text = out.read_text(encoding="utf-8")
    assert text.startswith("<!doctype html>") and "起点光标 (960, 540)" in text
    svgs_of(text)
    out2 = viz.show(robot_plan().to_json(), Session(None, two, Caps(PRIMARY, False)), str(tmp_path / "r.html"))
    assert out2.is_file()


def test_trace_wait_and_timeline(one):
    """wait 的时段从上一步结束算起；timeline 原样的相对移动按 1 像素/计数估计。"""
    from stick.hidtl import OP_MOVE, Rec
    plan = Plan().move_to((100, 100)).wait(300).timeline(records=[Rec(0, OP_MOVE, 0, 10, 5)]).click()
    caps = Caps(PRIMARY, False)
    comp = compile_plan_s2(plan, one, caps, (960, 540))
    tr = viz.trace(comp, one, caps, (960, 540), plan=plan)
    check_common(tr, comp, 4)
    s1, s2 = tr["steps"][0], tr["steps"][1]
    assert s2["start"] == s1["end"] and s2["end"] - s2["start"] >= 300
    assert tr["path"][-1][1:] == [110, 105, True]
    assert tr["buttons"][0]["at"] == [110, 105] and tr["buttons"][0]["step"] == 4
