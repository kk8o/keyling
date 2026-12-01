"""屏幕层：用 FakeBackend 替身核对显示器、窗口查找、Frame 换算与 guard；另有只读的 Windows 冒烟测试。"""
import sys

import pytest

from stick.client import StickError
from stick_sdk.screen import (Display, FakeBackend, Frame, Rect, Screen, WindowQuery, WinInfo,
                              WindowsBackend)

PAINT = WinInfo(0x10, "无标题 - 画图", "MSPaintApp", "mspaint.exe",
                Rect(100, 100, 900, 700), Rect(108, 140, 892, 692))
NOTE = WinInfo(0x20, "笔记.txt - 记事本", "Notepad", "notepad.exe",
               Rect(50, 50, 450, 350), Rect(58, 80, 442, 342))
NOTE2 = WinInfo(0x21, "另一个 - 记事本", "Notepad", "Notepad.EXE",
                Rect(1000, 0, 1400, 300), Rect(1008, 30, 1392, 292))
HIDDEN = WinInfo(0x30, "藏起来", "MSPaintApp", "mspaint.exe",
                 Rect(0, 0, 1920, 1080), Rect(0, 0, 1920, 1080), visible=False)


def make(windows=(PAINT,), fg=0x10, displays=None, cursor=(5, 6)):
    b = FakeBackend(windows_=list(windows), foreground_=fg, cursor_=cursor)
    if displays is not None:
        b.displays_ = displays
    return Screen(b)


# ---- Rect ----
def test_rect():
    r = Rect(10, 20, 110, 70)
    assert (r.w, r.h, r.center) == (100, 50, (60, 45))
    assert r.contains(10, 20) and r.contains(109.5, 69.9)
    assert not r.contains(110, 30) and not r.contains(50, 70) and not r.contains(9.9, 30)
    assert r.to_json() == [10, 20, 110, 70]


# ---- 显示器 ----
def test_displays_multi():
    left = Display(Rect(-1280, 100, 0, 1124), False)
    main = Display(Rect(0, 0, 1920, 1080), True)
    s = make(displays=[left, main])
    assert s.primary() == main
    assert s.virtual() == Rect(-1280, 0, 1920, 1124)
    assert s.display_at(-5, 500) == left
    assert s.display_at(1919, 1079) == main
    assert s.display_at(-5, 50) is None and s.display_at(1920, 10) is None
    assert make(displays=[left]).primary() == left      # 没有标主显示器时取第一个
    assert s.cursor() == (5, 6)


# ---- 窗口查找 ----
def test_window_find():
    s = make([NOTE, PAINT, NOTE2, HIDDEN])
    assert s.window(cls="MSPaintApp").info == PAINT             # 隐藏的不算
    assert s.window(cls="mspaintapp") is None                   # class 区分大小写
    assert s.window(process="NOTEPAD.exe").info == NOTE         # Z 序最上的
    assert s.window(process="notepad.exe", title="另一个 - 记事本").info == NOTE2   # 大小写不敏感的 process
    assert s.window(title="笔记.TXT - 记事本").info == NOTE       # title 不分大小写
    assert s.window(title="记事本") is None                      # exact
    assert s.window(title="记事本", match="contains").info == NOTE
    assert s.window(cls="Notepad", title="另一个", match="contains").info == NOTE2
    assert s.window(cls="Notepad", process="mspaint.exe") is None
    with pytest.raises(ValueError):
        s.window()
    with pytest.raises(ValueError):
        s.window(title="x", match="regex")
    assert s.find(WindowQuery(cls="Notepad")).info == NOTE
    w = s.window(cls="MSPaintApp")
    assert w.rect == PAINT.rect and w.client == PAINT.client


def test_window_query_json():
    q = WindowQuery(cls="Notepad", title="记事本", match="contains")
    assert q.to_json() == {"class": "Notepad", "title": "记事本", "match": "contains"}
    assert WindowQuery.from_json(q.to_json()) == q
    assert WindowQuery(process="a.exe").to_json() == {"process": "a.exe"}
    for bad in ({}, {"klass": "x"}, {"class": 3}, {"title": "x", "match": "glob"}, [], {"match": "exact"}):
        with pytest.raises(ValueError):
            WindowQuery.from_json(bad)


def test_foreground_and_guard_fragments():
    s = make([NOTE, PAINT], fg=0x10)
    paint, note = s.window(cls="MSPaintApp"), s.window(cls="Notepad")
    assert paint.is_foreground() and not note.is_foreground()
    assert s.foreground().info == PAINT
    assert paint.foreground() == {"foreground": {"class": "MSPaintApp"}}
    assert paint.within() == {"within": {"window": {"class": "MSPaintApp"}, "area": "client"}}
    assert paint.within("window")["within"]["area"] == "window"
    with pytest.raises(ValueError):
        paint.within("canvas")
    assert make([NOTE], fg=None).foreground() is None
    assert make([NOTE], fg=0x99).foreground() is None


def test_window_point():
    w = make().window(cls="MSPaintApp")
    c = PAINT.client
    assert w.point(0, 0) == (c.left, c.top)
    assert w.point(1, 1) == (c.right - 1, c.bottom - 1)
    assert w.point(0.5, 0.5, area="window") == (500, 400)   # 100 + 0.5*799 = 499.5 → 500


# ---- Frame ----
def test_frame_stretch():
    f = Frame(Rect(0, 0, 101, 51), (10, 5), fit="stretch")
    assert f(0, 0) == (0, 0) and f(10, 5) == (100, 50) and f(5, 2.5) == (50, 25)
    assert f.area == Rect(0, 0, 101, 51)
    f = Frame(Rect(0, 0, 201, 51), (10, 10), fit="stretch")
    assert f(10, 10) == (200, 50) and f(5, 5) == (100, 25)


def test_frame_contain_centered():
    # 区域 401×101，单位 10×10：等比 → 比例 10，宽 100 像素，水平居中
    f = Frame(Rect(0, 0, 401, 101), (10, 10))
    assert f(0, 0) == (150, 0) and f(10, 10) == (250, 100) and f(5, 5) == (200, 50)
    assert f.area == Rect(150, 0, 251, 101)
    # 竖长的区域：垂直居中
    f = Frame(Rect(10, 20, 111, 421), (10, 10))
    assert f(0, 0) == (10, 170) and f(10, 10) == (110, 270)


def test_frame_margin_and_rounding():
    f = Frame(Rect(0, 0, 141, 141), (10, 10), margin=20)
    assert f(0, 0) == (20, 20) and f(10, 10) == (120, 120)
    assert f.area == Rect(20, 20, 121, 121)
    f = Frame(Rect(0, 0, 4, 4), (2, 2), fit="stretch")          # 比例 1.5
    assert f(1, 1) == (2, 2)                                     # 1.5 四舍五入 → 2（不是银行家舍入）
    assert all(isinstance(v, int) for v in f(0.3, 0.7))
    with pytest.raises(ValueError):
        Frame(Rect(0, 0, 40, 40), (10, 10), margin=20)
    for kw in ({"fit": "cover"}, {"margin": -1}):
        with pytest.raises(ValueError):
            Frame(Rect(0, 0, 100, 100), (10, 10), **kw)
    for units in ((0, 10), (10,), ("a", 1)):
        with pytest.raises(ValueError):
            Frame(Rect(0, 0, 100, 100), units)


def test_frame_json_roundtrip_window():
    s = make([NOTE, PAINT])
    paint = s.window(cls="MSPaintApp")
    f = paint.frame((400, 300), margin=40)
    d = f.to_json()
    assert d == {"window": {"class": "MSPaintApp"}, "area": "client", "units": [400, 300],
                 "fit": "contain", "margin": 40}
    g = s.frame_from_json(d)
    assert g == f and g.to_json() == d
    assert all(g(*p) == f(*p) for p in [(0, 0), (400, 300), (123, 45)])
    assert f.area.left >= PAINT.client.left + 40 and f.area.right <= PAINT.client.right - 40
    # 省略 area / fit / margin 用默认值
    g = s.frame_from_json({"window": {"class": "MSPaintApp"}, "units": [400, 300]})
    assert g == paint.frame((400, 300))
    g = s.frame_from_json({"window": {"process": "MSPAINT.EXE"}, "area": "window", "units": [1, 1], "fit": "stretch"})
    assert g(0, 0) == (100, 100) and g(1, 1) == (899, 699)


def test_frame_json_roundtrip_rect():
    s = make()
    f = Frame(Rect(0, 0, 1920, 1080), (16, 9), fit="stretch")
    d = f.to_json()
    assert d == {"rect": [0, 0, 1920, 1080], "units": [16, 9], "fit": "stretch", "margin": 0}
    assert s.frame_from_json(d) == f


def test_frame_from_json_errors():
    s = make()
    with pytest.raises(StickError) as e:
        s.frame_from_json({"window": {"class": "Nope"}, "units": [1, 1]})
    assert e.value.code == "guard_failed" and "找不到窗口" in e.value.message
    bads = [
        "x",
        {"units": [1, 1]},
        {"window": {"class": "MSPaintApp"}, "rect": [0, 0, 1, 1], "units": [1, 1]},
        {"window": {"class": "MSPaintApp"}},
        {"window": {"class": "MSPaintApp"}, "units": [1]},
        {"window": {"class": "MSPaintApp"}, "units": [1, True]},
        {"window": {"class": "MSPaintApp"}, "units": [1, 1], "area": "canvas"},
        {"window": {"class": "MSPaintApp"}, "units": [1, 1], "fit": "cover"},
        {"window": {"class": "MSPaintApp"}, "units": [1, 1], "margin": 1000},
        {"window": {"klass": "MSPaintApp"}, "units": [1, 1]},
        {"window": {"class": "MSPaintApp"}, "units": [1, 1], "extra": 1},
        {"rect": [0, 0, 10], "units": [1, 1]},
        {"rect": [0, 0, 10, 10.5], "units": [1, 1]},
        {"rect": [0, 0, 10, 10], "units": [1, 1], "area": "client"},
    ]
    for d in bads:
        with pytest.raises(StickError) as e:
            s.frame_from_json(d)
        assert e.value.code == "bad_plan", d


# ---- guard ----
def test_guard_foreground():
    s = make([NOTE, PAINT], fg=0x10)
    assert s.check_guard(None) is None and s.check_guard({}) is None
    assert s.check_guard({"foreground": {"class": "MSPaintApp"}}) is None
    assert s.check_guard({"foreground": {"title": "画图", "match": "contains"}}) is None
    r = s.check_guard({"foreground": {"class": "Notepad"}})
    assert r.startswith("前台不是 Notepad（现在是 MSPaintApp") and "mspaint.exe" in r
    r = make([NOTE], fg=None).check_guard({"foreground": {"class": "MSPaintApp"}})
    assert r == "前台不是 MSPaintApp（现在没有前台窗口）"
    assert "格式不对" in s.check_guard({"foreground": {}})
    assert s.check_guard({"foreground": {"class": "x"}, "visible": True}) == "guard 认不出 visible"


def test_guard_within():
    s = make([NOTE, PAINT], fg=0x10)
    g = s.window(cls="MSPaintApp").within()
    assert s.check_guard(g, [(500, 500), (891, 691)]) is None
    assert s.check_guard(g) is None
    # 不在客户区（在窗口边框上）
    r = s.check_guard(g, [(500, 500), (104, 500)])
    assert r.startswith("第 2 个点 (104, 500) 不在 MSPaintApp 的客户区")
    # 用整个窗口就可以
    assert s.check_guard({"within": {"window": {"class": "MSPaintApp"}, "area": "window"}}, [(104, 500)]) is None
    # 被记事本挡住
    r = s.check_guard(g, [(500, 500), (200, 200)])
    assert r.startswith("第 2 个点 (200, 200) 被别的窗口挡住") and "Notepad" in r
    # 找不到窗口
    r = s.check_guard({"within": {"window": {"class": "Nope"}}}, [(1, 1)])
    assert r == "找不到窗口 Nope"
    assert "格式不对" in s.check_guard({"within": {"class": "MSPaintApp"}})
    assert "格式不对" in s.check_guard({"within": {"window": {"class": "MSPaintApp"}, "area": "x"}})


def test_guard_both():
    s = make([NOTE, PAINT], fg=0x20)
    g = {**s.window(cls="MSPaintApp").foreground(), **s.window(cls="MSPaintApp").within()}
    assert s.check_guard(g, [(500, 500)]).startswith("前台不是 MSPaintApp")
    s.backend.foreground_ = 0x10
    assert s.check_guard(g, [(500, 500)]) is None
    assert s.check_guard(g, [(200, 200)]).startswith("第 1 个点")


# ---- Screen.to_json ----
def test_screen_to_json():
    left = Display(Rect(-1280, 0, 0, 1024), False)
    main = Display(Rect(0, 0, 2560, 1440), True)
    s = make([NOTE, PAINT], fg=0x10, displays=[left, main], cursor=(-3, 4))
    assert s.to_json() == {
        "displays": [{"rect": [-1280, 0, 0, 1024], "primary": False}, {"rect": [0, 0, 2560, 1440], "primary": True}],
        "abs_area": [0, 0, 2560, 1440],
        "foreground": {"hwnd": 0x10, "title": PAINT.title, "class": "MSPaintApp", "process": "mspaint.exe",
                       "rect": [100, 100, 900, 700], "client": [108, 140, 892, 692]},
        "cursor": [-3, 4],
    }
    assert make(fg=None).to_json()["foreground"] is None


def test_fake_root_at():
    b = FakeBackend(windows_=[NOTE, HIDDEN, PAINT])
    assert b.root_at(200, 200) == NOTE.hwnd
    assert b.root_at(800, 600) == PAINT.hwnd
    assert b.root_at(1500, 900) is None                # 隐藏窗口不算
    assert b.windows() == [NOTE, PAINT]


# ---- 本机冒烟（只读） ----
@pytest.mark.skipif(sys.platform != "win32", reason="只在 Windows 上")
def test_windows_backend_smoke():
    b = WindowsBackend()
    ds = b.displays()
    assert ds and all(d.rect.w > 0 and d.rect.h > 0 for d in ds)
    assert sum(d.primary for d in ds) == 1
    x, y = b.cursor()
    assert isinstance(x, int) and isinstance(y, int)
    ws = b.windows()
    assert all(w.rect.w > 0 and w.rect.h > 0 and (w.title or w.cls) for w in ws)
    s = Screen(b)
    j = s.to_json()
    assert j["abs_area"] == s.primary().rect.to_json()
    if ws:
        assert isinstance(b.root_at(*ws[0].rect.center), (int, type(None)))
