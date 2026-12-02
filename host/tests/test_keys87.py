"""标准 87 键：主机端默认只认这 87 个，F13–F24、NUMLOCK 要 extended / keyset="full"。"""
import pytest

from stick import hidtl, ops
from stick.cli import main
from stick.client import StickError


def test_keys87_set():
    assert len(hidtl.KEYS_87) == 87
    assert len(set(hidtl.KEYS_87_NAMES)) == 87
    for n in ("A", "0", "F1", "F12", "ESC", "PRINTSCREEN", "PAUSE", "PGDN", "UP", "RGUI", "MENU"):
        assert hidtl.KEYS[n] in hidtl.KEYS_87
    for n in ["F%d" % i for i in range(13, 25)] + ["NUMLOCK"]:
        assert hidtl.KEYS[n] not in hidtl.KEYS_87


def test_from_actions_keyset():
    acts = [{"tap": "F13"}]
    with pytest.raises(ValueError, match="87"):
        hidtl.from_actions(acts)                          # 默认 87：同主机与 SDK 的日常输入
    assert hidtl.from_actions(acts, keyset="full")
    with pytest.raises(ValueError, match="87"):
        hidtl.from_actions(acts, keyset="87")
    with pytest.raises(ValueError, match="87"):
        hidtl.from_actions([{"down": "NUMLOCK"}], keyset="87")
    assert hidtl.from_actions([{"tap": "F12", "mods": ["ctrl"]}, {"text": "Hi!\n"}, {"up": "all"}], keyset="87")
    with pytest.raises(ValueError):
        hidtl.from_actions(acts, keyset="104")


def test_hid_send_rejects_extended_by_default(client):
    with pytest.raises(StickError) as e:
        ops.hid_send(client, [{"tap": "F13"}])
    assert e.value.code == "bad_action"


def test_hid_send_extended(client):
    ops.hid_arm(client, 30)
    assert ops.hid_send(client, [{"tap": "F13"}], extended=True)["ok"]


def test_cli_extended(fake, key, capsys):
    base = ["--url", fake.url, "--key", key.hex(), "--json"]
    assert main(base + ["hid-arm", "30"]) == 0
    assert main(base + ["hid-send", '[{"tap":"F14"}]']) != 0
    assert main(base + ["hid-send", '[{"tap":"F14"}]', "--extended"]) == 0


def test_hid_play_keys87(client, fake):
    """时间线下发默认也只认 87 键：有 F13 报 bad_action、什么也不发；extended 放开。"""
    from stick import ops
    from stick.client import StickError

    recs = hidtl.from_actions([{"tap": "F13"}], keyset="full")
    ops.hid_arm(client, 30)
    with pytest.raises(StickError) as e:
        ops.hid_play(client, recs)
    assert e.value.code == "bad_action" and "F13" in e.value.message
    assert ops.hid_play(client, recs, extended=True)["ok"]


def test_hid_play_json(client, fake):
    from stick import ops
    from stick.client import StickError

    ops.hid_arm(client, 30)
    r = ops.hid_play_json(client, records=[{"dt": 0, "op": "key_down", "a": 4}, {"dt": 8, "op": "key_up", "a": 4}])
    assert r["ok"] and r["records"] == 2
    r = ops.hid_play_json(client, actions=[{"tap": "A"}, {"wait": 20}, {"tap": "B"}])
    assert r["ok"] and r["records"] == 5           # 按下、松开、等待（NOP）、按下、松开
    for kw in ({}, {"records": [{"dt": 0, "op": "key_down", "a": 4}], "actions": [{"tap": "A"}]}):
        with pytest.raises(StickError) as e:
            ops.hid_play_json(client, **kw)
        assert e.value.code == "bad_args"
    with pytest.raises(StickError) as e:
        ops.hid_play_json(client, records=[{"dt": 0, "op": "jump"}])
    assert e.value.code == "bad_action" and "jump" in e.value.message
    with pytest.raises(StickError) as e:
        ops.hid_play_json(client, actions=[{"tap": "F13"}])
    assert e.value.code == "bad_action"
