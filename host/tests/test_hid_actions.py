"""第 8 节第二版的纯函数：新指令 RELEASE_ALL / CONSUMER 的编解码与校验、计时，JSON 动作 → 记录（hidtl.from_actions）。"""
import re

import pytest

from stick import hidtl, rawinput
from stick.hidtl import (OP_BTN_DOWN, OP_BTN_UP, OP_CONSUMER, OP_KEY_DOWN, OP_KEY_UP, OP_MOVE, OP_NOP,
                         OP_RELEASE_ALL, OP_WHEEL, Rec)
from stick.paths import ROOT

KD, KU = OP_KEY_DOWN, OP_KEY_UP


# ---- 新指令 ----
def test_new_ops_roundtrip():
    recs = [Rec(0, OP_RELEASE_ALL), hidtl.consumer(0xE9, dt=5), hidtl.consumer(0), Rec(3, OP_CONSUMER, 0xFF, 0x03)]
    assert recs[1] == Rec(5, OP_CONSUMER, 0xE9, 0)
    data = hidtl.encode(recs)
    assert data[:6] == hidtl.REC_STRUCT.pack(0, 7, 0, 0, 0) and data[6:12] == hidtl.REC_STRUCT.pack(5, 8, 0xE9, 0, 0)
    assert hidtl.decode(data) == recs
    assert hidtl.OP_NAMES[7] == "release_all" and hidtl.OP_NAMES[8] == "consumer"
    assert Rec(0, OP_RELEASE_ALL).to_dict()["op"] == "release_all"


def test_consumer_b_is_u8():
    """CONSUMER 的 b 和 KEY_DOWN 一样按 u8 存：线上的 -1 读回 255（合成码超 0x3FF，校验不过）。"""
    r = hidtl.decode(hidtl.REC_STRUCT.pack(0, OP_CONSUMER, 0, -1, 0))[0]
    assert r.b == 255 and "超出" in hidtl.check(r)
    with pytest.raises(ValueError):
        hidtl.encode([Rec(0, OP_CONSUMER, 0, 200)])
    assert hidtl.check(Rec(0, OP_CONSUMER, 0, 256)) is not None


@pytest.mark.parametrize("rec, hint", [
    (Rec(0, OP_RELEASE_ALL, 1), "a b c 必须为 0"),
    (Rec(0, OP_RELEASE_ALL, 0, 1), "a b c 必须为 0"),
    (Rec(0, OP_RELEASE_ALL, 0, 0, -1), "a b c 必须为 0"),
    (Rec(0, OP_CONSUMER, 0, 4), "0x400"),
    (Rec(0, OP_CONSUMER, 0xE9, 0, 1), "c 必须为 0"),
    (Rec(0, 18), "op 18 认不出"),
])
def test_new_ops_check(rec, hint):
    assert hint in hidtl.check(rec)


def test_duration_release_all():
    assert hidtl.duration_ms([Rec(0, OP_RELEASE_ALL)]) == 8                           # 3 帧，帧间 4
    assert hidtl.schedule_ms([Rec(0, OP_MOVE, 0, 1), Rec(0, OP_RELEASE_ALL), Rec(0, OP_MOVE, 0, -1)]) == [0, 12, 16]
    assert hidtl.duration_ms([Rec(0, OP_RELEASE_ALL), Rec(10, OP_NOP), Rec(0, OP_MOVE, 0, 1)]) == 18
    assert hidtl.duration_ms([Rec(0, OP_RELEASE_ALL), Rec(1, OP_CONSUMER)]) == 12
    assert hidtl.duration_ms([hidtl.consumer(0xE9), hidtl.consumer(0)]) == 4         # CONSUMER 1 帧
    assert hidtl.FRAMES[OP_NOP] == 0 and OP_RELEASE_ALL in hidtl.FRAME_OPS and OP_NOP not in hidtl.FRAME_OPS


def test_media_table_matches_firmware():
    src = ROOT / "components" / "stick_hid" / "hid_tables.c"
    if not src.is_file():
        pytest.skip("没有固件源码")
    block = re.search(r"MEDIA\[\] = \{(.*?)\};", src.read_text(encoding="utf-8"), re.S).group(1)
    fw = {k: int(v, 16) for k, v in re.findall(r'\{"(\w+)", (0x[0-9A-Fa-f]+)\}', block)}
    assert fw == hidtl.MEDIA


# ---- from_actions ----
def test_tap_with_mods():
    f13 = hidtl.KEYS["F13"]
    assert hidtl.from_actions([{"tap": "F13", "mods": ["ctrl", "shift"]}], keyset="full") == [Rec(0, KD, f13, 0x03), Rec(8, KU, f13)]
    assert hidtl.from_actions([{"tap": "f13", "mods": ["RGUI", "ralt"]}], keyset="full")[0].b == 0xC0


def test_down_up_all():
    sh = hidtl.KEYS["LSHIFT"]
    assert hidtl.from_actions([{"down": "lshift", "mods": ["alt"]}, {"up": "LSHIFT"}, {"down": "A"}, {"up": "ALL"}]) == [
        Rec(0, KD, sh, 0x04), Rec(8, KU, sh), Rec(8, KD, 0x04), Rec(8, KU, 0)]


def test_text_uses_shift_bit():
    recs = hidtl.from_actions([{"text": "aA!\n"}])
    assert recs == [Rec(0, KD, 0x04), Rec(8, KU, 0x04), Rec(8, KD, 0x04, 0x02), Rec(8, KU, 0x04),
                    Rec(8, KD, 0x1E, 0x02), Rec(8, KU, 0x1E), Rec(8, KD, 0x28), Rec(8, KU, 0x28)]
    assert all(r.dt == 8 for r in recs[1:])


def test_move_split():
    assert hidtl.from_actions([{"move": [300, -130]}]) == [
        Rec(0, OP_MOVE, 0, 127, -127), Rec(8, OP_MOVE, 0, 127, -3), Rec(8, OP_MOVE, 0, 46, 0)]
    recs = hidtl.from_actions([{"move": [-2000, 0]}])
    assert len(recs) == 16 and sum(r.b for r in recs) == -2000 and all(abs(r.b) <= 127 for r in recs)
    assert hidtl.from_actions([{"move": [0, 0]}]) == []   # 设备也不发帧


def test_mouse_buttons_wheel_media():
    assert hidtl.from_actions([{"click": "right"}, {"press": "Middle"}, {"release": "middle"},
                               {"wheel": -3}, {"hwheel": 2.0}, {"media": "volume_up"}]) == [
        Rec(0, OP_BTN_DOWN, 2), Rec(8, OP_BTN_UP, 2), Rec(8, OP_BTN_DOWN, 4), Rec(8, OP_BTN_UP, 4),
        Rec(8, OP_WHEEL, 0, -3, 0), Rec(8, OP_WHEEL, 0, 0, 2), Rec(8, OP_CONSUMER, 0xE9), Rec(8, OP_CONSUMER)]


def test_wait():
    a = hidtl.KEYS["A"]
    # 停顿短于帧间隔：下一帧只补足 8 ms
    assert hidtl.from_actions([{"tap": "A"}, {"wait": 3}, {"tap": "A"}]) == [
        Rec(0, KD, a), Rec(8, KU, a), Rec(3, OP_NOP), Rec(5, KD, a), Rec(8, KU, a)]
    assert hidtl.from_actions([{"tap": "A"}, {"wait": 100}, {"tap": "A"}])[2:4] == [Rec(100, OP_NOP), Rec(0, KD, a)]
    assert hidtl.from_actions([{"wait": 12000}]) == [Rec(5000, OP_NOP), Rec(5000, OP_NOP), Rec(2000, OP_NOP)]
    assert hidtl.from_actions([{"wait": 0}]) == []
    assert hidtl.from_actions([{"wait": 50}, {"tap": "A"}])[:2] == [Rec(50, OP_NOP), Rec(0, KD, a)]
    assert hidtl.duration_ms(hidtl.from_actions([{"tap": "A"}, {"wait": 300}, {"tap": "B"}])) == 316


def test_records_are_valid_and_timed_like_json():
    recs = hidtl.from_actions(rawinput.test_actions(), keyset="full")
    hidtl.encode(recs)   # 全部合法
    ts = hidtl.schedule_ms(recs)
    assert all(b - a >= hidtl.JSON_FRAME_MS for a, b in zip(ts, ts[1:]))
    assert hidtl.duration_ms(recs) == 8 * (len(recs) - 1)


@pytest.mark.parametrize("action, hint", [
    ("x", "不是对象"),
    ({}, "只有一种"),
    ({"jump": 1}, "认不出"),
    ({"tap": "F25"}, "键名"),
    ({"tap": "A", "click": "left"}, "只有一种"),
    ({"tap": "A", "mods": ["hyper"]}, "mods"),
    ({"tap": "A", "mods": "ctrl"}, "mods"),
    ({"up": "A", "mods": ["ctrl"]}, "mods"),
    ({"down": "all"}, "键名"),
    ({"text": "你好"}, "ASCII"),
    ({"text": ""}, "1–256"),
    ({"text": "a" * 257}, "1–256"),
    ({"move": [2001, 0]}, "2000"),
    ({"move": [1]}, "move"),
    ({"move": [1.5, 0]}, "move"),
    ({"click": "side"}, "click"),
    ({"wheel": 128}, "127"),
    ({"wheel": True}, "wheel"),
    ({"media": "eject"}, "media"),
    ({"wait": -1}, "wait"),
    ({"wait": 1.5}, "wait"),
])
def test_bad_actions(action, hint):
    with pytest.raises(ValueError) as e:
        hidtl.from_actions([{"tap": "F13"}, action], keyset="full")
    assert str(e.value).startswith("第 2 个动作：") and hint in str(e.value)


def test_not_a_list():
    with pytest.raises(ValueError):
        hidtl.from_actions({"tap": "A"})
