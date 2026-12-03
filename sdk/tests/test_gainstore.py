"""增益持久化（docs/sdk.md 第 10.3 节）：存档读写、签名、会话接入。

STICK_SDK_HOME 由 conftest 指到临时目录；鼠标设置一律 monkeypatch 掉，不依赖本机设置。不碰真设备、不动真光标。
"""
import json
import logging

import pytest

from stick_sdk import gainstore
from stick_sdk.compile import Caps
from stick_sdk.plan import Plan
from stick_sdk.pointing import GainModel
from stick_sdk.run import Session, connect
from stick_sdk.screen import Display, FakeBackend, Rect, Screen

try:                                   # 会动的替身光标（另一个工作包正把它挪进 stick_sdk/sim.py）
    from test_run_s2 import LiveCursor
except ImportError:                    # pragma: no cover - 只在 test_run_s2 不可用时
    import math

    from stick import hidtl
    from stick.hidtl import OP_ABS_X, OP_MOVE, OP_MOVETO

    from stick_sdk.compile import device_to_screen

    _OPS = {v: k for k, v in hidtl.OP_NAMES.items()}
    _ACCEL = [(0, 0.7), (3, 0.75), (8, 1.05), (20, 1.7), (100, 2.6)]
    _PRIMARY, _VIRTUAL = Rect(0, 0, 1920, 1080), Rect(0, 0, 3840, 1080)

    def _accel(n: float) -> float:
        for (a, ga), (b, gb) in zip(_ACCEL, _ACCEL[1:]):
            if n <= b:
                return ga + (gb - ga) * (n - a) / (b - a)
        return _ACCEL[-1][1]

    class LiveCursor(FakeBackend):     # 最小副本：只回放移动
        def __init__(self, dev, start, **kw):
            super().__init__(cursor_=start, **kw)
            self.dev, self.n, self.ax = dev, 0, 0
            self.x, self.y = float(start[0]), float(start[1])

        def cursor(self):
            with self.dev.lock:
                new = self.dev.hid_timeline[self.n:]
                self.n += len(new)
            for x in new:
                r = x["record"]
                op = _OPS[r["op"]]
                if op == OP_ABS_X:
                    self.ax = r["a"] | r["b"] << 8
                elif op == OP_MOVETO:
                    fx, fy = device_to_screen(self.ax, r["a"] | r["b"] << 8, _PRIMARY)
                    self.x, self.y = float(round(fx)), float(round(fy))
                elif op == OP_MOVE:
                    g = _accel(math.hypot(r["b"], r["c"]))
                    self.x = min(max(self.x + r["b"] * g, _VIRTUAL.left), _VIRTUAL.right - 1)
                    self.y = min(max(self.y + r["c"] * g, _VIRTUAL.top), _VIRTUAL.bottom - 1)
            return (int(math.floor(self.x + 0.5)), int(math.floor(self.y + 0.5)))

PRIMARY = Rect(0, 0, 1920, 1080)
SECOND = Rect(1920, 0, 3840, 1080)
DISPLAYS = [Display(PRIMARY, True), Display(SECOND, False)]
MOUSE = {"speed": 10, "accel": [6, 10, 1]}


@pytest.fixture(autouse=True)
def _mouse(monkeypatch):
    monkeypatch.setattr(gainstore, "_mouse", lambda: dict(MOUSE, accel=list(MOUSE["accel"])))


def sig(speed=10):
    return {"displays": [[0, 0, 1920, 1080, True]], "mouse": {"speed": speed, "accel": [6, 10, 1]}}


def model(*gains):
    return GainModel(gains=list(gains or (0.75, 1.0, 1.7, 2.6)))


# ---- 存档 ----

def test_path_follows_env(tmp_path):
    assert gainstore.path() == tmp_path / "sdk-home" / "gain.json"


def test_save_load_roundtrip():
    s = sig()
    assert gainstore.load(s) is None and not gainstore.path().exists()
    m = model(0.71, 0.93, 1.66, 2.48)
    gainstore.save(s, m)
    got = gainstore.load(s)
    assert got is not None and got.to_dict() == m.to_dict()
    assert gainstore.load(sig(speed=11)) is None                     # 别的签名没有
    doc = json.loads(gainstore.path().read_text(encoding="utf-8"))
    e = doc["entries"][gainstore.key_of(s)]
    assert doc["version"] == 1 and e["sig"] == s and e["gain"] == m.to_dict() and e["updates"] == 1
    assert "T" in e["updated"]
    assert [p.name for p in gainstore.path().parent.iterdir()] == ["gain.json"]   # 临时文件不留


def test_updates_accumulate():
    s = sig()
    for k in range(3):
        gainstore.save(s, model(0.7 + k / 100, 1.0, 1.7, 2.6))
    (e,) = gainstore.entries()
    assert e["updates"] == 3 and e["gain"]["gains"][0] == pytest.approx(0.72)
    gainstore.save(sig(speed=5), model())
    assert {x["key"]: x["updates"] for x in gainstore.entries()} == {gainstore.key_of(s): 3,
                                                                       gainstore.key_of(sig(speed=5)): 1}


@pytest.mark.parametrize("text", ["{not json", "[]", json.dumps({"version": 2, "entries": {}}),
                                  json.dumps({"version": 1, "entries": []})])
def test_bad_file_returns_none(text, caplog):
    p = gainstore.path()
    p.parent.mkdir(parents=True)
    p.write_text(text, encoding="utf-8")
    with caplog.at_level(logging.WARNING, logger="stick_sdk.gainstore"):
        assert gainstore.load(sig()) is None
        assert gainstore.entries() == []
    assert caplog.records
    gainstore.save(sig(), model())                                    # 坏文件：重写
    assert gainstore.load(sig()) is not None


def test_bucket_mismatch_returns_none(caplog):
    s = sig()
    gainstore.save(s, model())
    p = gainstore.path()
    doc = json.loads(p.read_text(encoding="utf-8"))
    k = gainstore.key_of(s)
    doc["entries"][k]["gain"]["gains"] = [0.7, 1.0]                   # 档数与 bounds 对不上
    p.write_text(json.dumps(doc), encoding="utf-8")
    with caplog.at_level(logging.WARNING, logger="stick_sdk.gainstore"):
        assert gainstore.load(s) is None
    doc["entries"][k]["gain"] = {"bounds": [3, 8], "gains": [0.7, 1.0, 1.6]}   # 自洽但与当前分档不同
    p.write_text(json.dumps(doc), encoding="utf-8")
    assert gainstore.load(s) is None
    assert len(caplog.records) >= 1


def test_reset_one_and_all():
    assert gainstore.reset() == 0 and gainstore.reset("nope") == 0    # 没有文件
    a, b, c = sig(1), sig(2), sig(3)
    for s in (a, b, c):
        gainstore.save(s, model())
    assert gainstore.reset("000000000000") == 0
    assert gainstore.reset(gainstore.key_of(b)) == 1
    assert {e["key"] for e in gainstore.entries()} == {gainstore.key_of(a), gainstore.key_of(c)}
    assert gainstore.load(b) is None and gainstore.load(a) is not None
    assert gainstore.reset() == 2 and gainstore.entries() == []


def test_entries_newest_first(monkeypatch):
    times = iter(["2026-11-30T10:00:00+08:00", "2026-11-30T12:00:00+08:00", "2026-11-30T11:00:00+08:00"])
    monkeypatch.setattr(gainstore, "_now", lambda: next(times))
    a, b, c = sig(1), sig(2), sig(3)
    for s in (a, b, c):
        gainstore.save(s, model())
    es = gainstore.entries()
    assert [e["key"] for e in es] == [gainstore.key_of(b), gainstore.key_of(c), gainstore.key_of(a)]
    assert all({"key", "sig", "gain", "updated", "updates"} <= set(e) for e in es)


# ---- 签名 ----

def test_key_of_stable():
    s = sig()
    k = gainstore.key_of(s)
    assert len(k) == 12 and all(ch in "0123456789abcdef" for ch in k)
    reordered = {"mouse": {"accel": [6, 10, 1], "speed": 10}, "displays": [[0, 0, 1920, 1080, True]]}
    assert gainstore.key_of(reordered) == k == gainstore.key_of(json.loads(json.dumps(s)))
    assert gainstore.key_of(sig(speed=11)) != k


def test_signature_fake_screen():
    scr = Screen(FakeBackend(displays_=[Display(SECOND, False), Display(PRIMARY, True)]))
    s = gainstore.signature(scr)
    assert s == {"displays": [[0, 0, 1920, 1080, True], [1920, 0, 3840, 1080, False]], "mouse": MOUSE}
    json.dumps(s)                                                     # 可序列化
    same = gainstore.signature(Screen(FakeBackend(displays_=list(DISPLAYS))))
    assert gainstore.key_of(same) == gainstore.key_of(s)              # 枚举顺序不影响
    single = gainstore.signature(Screen(FakeBackend()))
    assert gainstore.key_of(single) != gainstore.key_of(s)


def test_signature_mouse_none(monkeypatch):
    monkeypatch.setattr(gainstore, "_mouse", lambda: None)
    assert gainstore.signature(Screen(FakeBackend()))["mouse"] is None


# ---- 会话 ----

def live_session(fake, client, persist=True) -> tuple[Session, LiveCursor]:
    live = LiveCursor(fake.dev, (500, 500), displays_=list(DISPLAYS))
    return Session(client, Screen(live), Caps(PRIMARY, True), persist_gain=persist), live


def test_session_persists_and_reloads(fake, client):
    s, _ = live_session(fake, client)
    assert s.persist_gain and s.gain.to_dict() == GainModel().to_dict()
    r = s.run(Plan().click((2500, 600)))
    assert r["ok"], r
    assert s.gain.gains != GainModel().gains
    (e,) = gainstore.entries()                                        # run 后立即写，不等关会话
    assert e["key"] == gainstore.key_of(s.gain_sig) and e["updates"] == 1
    assert e["gain"] == s.gain.to_dict()
    learned = s.gain.to_dict()
    s.close()

    s2, _ = live_session(fake, client)                                # 新会话读回同样增益
    assert s2.gain.to_dict() == learned
    d = s2.run(Plan(dry_run=True).click((2600, 700)))                 # dry_run 不写
    assert d["ok"] and d["dry_run"] and gainstore.entries()[0]["updates"] == 1
    s2.close()


def test_session_saves_on_failure(fake, client):
    s, _ = live_session(fake, client)
    before = s.gain.to_dict()
    called = []

    def boom(*a, **kw):                                               # 指向学到增益后执行出错（硬件层的码）
        s.gain.gains[1] = 0.97
        called.append(1)
        return {"ok": False, "error": "hid_stopped"}

    s._run = boom
    r = s.run(Plan().click((2500, 600)))
    assert not r["ok"] and called
    (e,) = gainstore.entries()
    assert e["gain"]["gains"][1] == pytest.approx(0.97) and e["gain"] != before


def test_session_unchanged_gain_not_written(fake, client):
    s, _ = live_session(fake, client)
    assert s.run(Plan().click((300, 300)))["ok"]                     # 主屏绝对移动：增益不变
    assert gainstore.entries() == [] and not gainstore.path().exists()
    s.close()


def test_session_no_persist_by_default(fake, client):
    s, _ = live_session(fake, client, persist=False)
    assert not s.persist_gain
    assert s.run(Plan().click((2500, 600)))["ok"]
    assert s.gain.gains != GainModel().gains
    assert not gainstore.path().exists()
    s.close()


def test_session_ignores_bad_store(fake, client):
    p = gainstore.path()
    p.parent.mkdir(parents=True)
    p.write_text("garbage", encoding="utf-8")
    s, _ = live_session(fake, client)
    assert s.persist_gain and s.gain.to_dict() == GainModel().to_dict()
    assert s.run(Plan().click((2500, 600)))["ok"]
    assert len(gainstore.entries()) == 1                              # 坏文件被重写
    s.close()


def test_session_signature_failure_means_no_persist(fake, client, monkeypatch, caplog):
    def bad(screen):
        raise RuntimeError("没有显示器")

    monkeypatch.setattr(gainstore, "signature", bad)
    with caplog.at_level(logging.WARNING, logger="stick_sdk.run"):
        s, _ = live_session(fake, client)
    assert not s.persist_gain and caplog.records
    assert s.run(Plan().click((2500, 600)))["ok"]
    assert not gainstore.path().exists()
    s.close()


def test_connect_with_fake_screen_does_not_persist(client):
    scr = Screen(FakeBackend(displays_=list(DISPLAYS)))
    with connect(screen=scr, client=client) as s:
        assert not s.persist_gain


def test_connect_real_screen_persists(client, monkeypatch):
    import sys
    if sys.platform != "win32":
        pytest.skip("只有 Windows 能读本机光标")
    with connect(client=client, local=True) as s:                     # 只建会话、读显示器，不执行；local=True：不看设备插在哪
        assert s.persist_gain and s.caps.cursor
        assert s.gain_sig["mouse"] == MOUSE
