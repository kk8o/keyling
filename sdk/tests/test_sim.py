"""测试替身 stick_sdk.sim（docs/sdk.md 第 10.1 节）：假设备 + 替身桌面，整条执行链离线跑。"""
import pytest

from stick_sdk import pointing
from stick_sdk.plan import Human, Plan
from stick_sdk.run import Session
from stick_sdk.screen import Display, FakeBackend, Rect, Screen, WinInfo
from stick_sdk.sim import ACCEL, Sim, SimBackend

TWO = [(0, 0, 1920, 1080), (1920, 0, 3840, 1080)]
PAINT = WinInfo(0x10, "无标题 - 画图", "MSPaintApp", "mspaint.exe", Rect(100, 50, 1100, 850), Rect(110, 100, 1090, 840))
NOTE = WinInfo(0x20, "记事本", "Notepad", "notepad.exe", Rect(2000, 100, 3000, 900), Rect(2010, 140, 2990, 890))
TOL = pointing.TOL_PX


def near(p, q, tol=TOL):
    return abs(p[0] - q[0]) <= tol and abs(p[1] - q[1]) <= tol


def test_defaults_and_layout():
    with Sim() as sim:
        assert [d.rect for d in sim.screen.displays()] == [Rect(0, 0, 1920, 1080)]
        assert sim.screen.cursor() == (960, 540)
        assert isinstance(sim.backend, SimBackend) and sim.device is sim.backend.dev
        assert sim.summary() == {"cursor": [960, 540], "text": "", "keys": [], "clicks": [], "drags": [],
                                 "wheel": [0, 0], "media": [], "held": {"keys": [], "buttons": []}, "records": 0}
    with Sim(displays=TWO) as sim:
        ds = sim.screen.displays()
        assert ds[0] == Display(Rect(*TWO[0]), True) and ds[1] == Display(Rect(*TWO[1]), False)
        s = sim.connect()
        assert isinstance(s, Session) and s.caps.cursor and s.caps.abs_area == Rect(*TWO[0])
    assert ACCEL[0] == (0, 0.7) and ACCEL[-1] == (100, 2.6)


def test_click_and_type_on_primary():
    with Sim() as sim:
        with sim.connect() as dev:
            with dev.plan() as p:
                p.click((100, 200))
                p.type("Hello, World!")
                p.key("backspace")
                p.type("?\n\tA_b")
            assert p.result["ok"], p.result
        sm = sim.summary()
        assert sm["text"] == "Hello, World?\n\tA_b"
        assert sm["keys"] == []                                         # 退格、Shift 字符都算打字
        assert sm["clicks"] == [{"at": [100, 200], "button": "left", "count": 1}]
        assert sm["cursor"] == [100, 200] and sm["drags"] == [] and sm["wheel"] == [0, 0]
        assert sm["held"] == {"keys": [], "buttons": []}
        assert sm["records"] == len(sim.device.timeline_recs())
        assert not sim.device.armed and sim.device.held_keys == []      # 关会话：松开、上锁


def test_human_shift_typing():
    with Sim() as sim:
        with sim.connect() as dev:
            with dev.plan(style=Human(seed=3)) as p:
                p.type("Hi, Bob! (OK)")
            assert p.result["ok"], p.result
        sm = sim.summary()
        assert sm["text"] == "Hi, Bob! (OK)" and sm["keys"] == []       # 先按 LSHIFT 再按字母：不算单按修饰键


def test_second_screen_click_closed_loop():
    with Sim(displays=TWO, cursor=(500, 500)) as sim:
        with sim.connect() as dev:
            r = dev.run(Plan().click((2500, 400)))
        assert r["ok"], r
        assert r["syncs"] >= 1 and len(r["pointing"]) == 1
        sm = sim.summary()
        assert near(sm["cursor"], (2500, 400))
        assert len(sm["clicks"]) == 1 and near(sm["clicks"][0]["at"], (2500, 400))
        assert sm["clicks"][0]["count"] == 1 and sm["drags"] == []


def test_drag():
    with Sim() as sim:
        with sim.connect() as dev:
            r = dev.run(Plan().drag([(300, 300), (600, 300), (600, 400)], speed=3000))
        assert r["ok"], r
        sm = sim.summary()
        assert sm["drags"] == [{"button": "left", "from": [300, 300], "to": [600, 400]}]
        assert sm["clicks"] == [] and sm["cursor"] == [600, 400] and sm["held"]["buttons"] == []


def test_combo_keys_and_double_click():
    with Sim() as sim:
        with sim.connect() as dev:
            r = dev.run(Plan().key(["ctrl+s", "alt+f4", "esc", "ctrl+shift+z", "shift+tab", "f5", "up", "lctrl"])
                        .type("x").click((50, 60), count=2).click((50, 60), button="right"))
        assert r["ok"], r
        sm = sim.summary()
        assert sm["keys"] == ["ctrl+s", "alt+f4", "esc", "ctrl+shift+z", "shift+tab", "f5", "up", "lctrl"]
        assert sm["text"] == "x"
        assert sm["clicks"] == [{"at": [50, 60], "button": "left", "count": 2},
                                {"at": [50, 60], "button": "right", "count": 1}]


def test_clicks_not_merged_across_runs_or_points():
    with Sim() as sim:
        with sim.connect() as dev:
            assert dev.run(Plan().click((10, 10)).click((20, 20)))["ok"]
            assert dev.run(Plan().click((20, 20)))["ok"]               # 另一次执行：不跟上一次合并
        assert [(c["at"], c["count"]) for c in sim.summary()["clicks"]] == [([10, 10], 1), ([20, 20], 1),
                                                                            ([20, 20], 1)]


def test_wheel():
    with Sim() as sim:
        with sim.connect() as dev:
            r = dev.run(Plan().scroll(dy=-3, dx=2, at=(400, 300)).scroll(dy=200))
        assert r["ok"], r
        sm = sim.summary()
        assert sm["wheel"] == [2, 197] and sm["cursor"] == [400, 300]


def test_guard_on_sim_windows():
    with Sim(displays=TWO, windows=[NOTE, PAINT], foreground=0x10) as sim:
        w = sim.screen.window(cls="MSPaintApp")
        with sim.connect() as dev:
            r = dev.run(Plan(guard={**w.foreground(), **w.within()}).click(w.point(0.5, 0.5)))
            assert r["ok"], r
            r = dev.run(Plan(guard=w.within()).click((2500, 500)))      # 点在记事本上，不在画图里
            assert not r["ok"] and r["error"] == "guard_failed", r
            sim.backend.foreground_ = 0x20
            r = dev.run(Plan(guard=w.foreground()).type("x"))
            assert not r["ok"] and r["error"] == "guard_failed" and "MSPaintApp" in r["message"], r
        sm = sim.summary()
        assert len(sm["clicks"]) == 1 and sm["text"] == ""              # guard 不过的什么都没发


def test_from_screen_with_fake_backend():
    src = Screen(FakeBackend(displays_=[Display(Rect(-1280, 0, 0, 1024), False), Display(Rect(0, 0, 2560, 1440), True)],
                             windows_=[PAINT, NOTE], foreground_=0x10, cursor_=(700, 300)))
    sim = Sim.from_screen(src)
    assert sim.screen.displays() == src.displays() and sim.screen.primary().rect == Rect(0, 0, 2560, 1440)
    assert sim.backend.windows() == [PAINT, NOTE] and sim.backend.foreground() == 0x10
    assert sim.screen.cursor() == (700, 300)
    r = sim.run_plan({"plan": 1, "guard": {"foreground": {"class": "MSPaintApp"}},
                      "steps": [{"do": "click", "at": [500, 500]}, {"do": "type", "text": "ok"},
                                {"do": "click", "at": [-600, 500]}]})
    assert r["ok"], r
    assert r["sim"]["text"] == "ok" and r["sim"]["clicks"][0] == {"at": [500, 500], "button": "left", "count": 1}
    assert near(r["sim"]["clicks"][1]["at"], (-600, 500)) and near(r["cursor"], (-600, 500))   # 左边副屏闭环
    with pytest.raises(RuntimeError):                                    # run_plan 自己起的，跑完已关
        sim.start()


def test_run_plan_bad_plan():
    sim = Sim()
    r = sim.run_plan({"plan": 1, "steps": [{"do": "nope"}]})
    assert r["ok"] is False and r["error"] == "bad_plan" and r["step"] == 1, r
    assert r["sim"]["records"] == 0
    assert Sim().run_plan("不是计划")["error"] == "bad_plan"
    r = Sim().run_plan({"plan": 1, "steps": [{"do": "click", "at": [5000, 5000]}]})
    assert r["ok"] is False and r["error"] == "unreachable_point" and r["sim"]["clicks"] == []


def test_unstarted_close_and_accel_function():
    Sim().close()                                                        # 没起过也能关，不卡住
    with Sim(displays=TWO, cursor=(100, 100), accel=lambda n: 1.0) as sim:
        assert sim.backend.gain(50) == 1.0
        sim.backend.accel = ACCEL
        assert sim.backend.gain(0) == 0.7 and sim.backend.gain(14) == pytest.approx(1.375)
        assert sim.backend.gain(1000) == 2.6
