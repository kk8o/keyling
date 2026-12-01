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
    assert hidtl.from_actions(acts)                       # 默认 full：时间线格式本身不限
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
