import json
import sys
import time

import pytest

from stick import ops, rawinput
from stick.client import Client, StickError


def test_hid_state_and_info(client):
    st = ops.hid_state(client)
    assert st["ok"] and st["usb"] == "hid" and st["mounted"] and not st["armed"]
    assert client.info()["hid"] == {"usb": "hid", "mounted": True, "armed": False,
                                    "play": {"state": "idle", "path": None, "done": 0, "records": 0}}


def test_send_locked(client):
    with pytest.raises(StickError) as e:
        ops.hid_send(client, [{"tap": "F5"}])
    assert e.value.status == 403 and e.value.code == "hid_locked"


def test_arm_send_disarm(client, fake):
    r = ops.hid_arm(client, 30)
    assert r["armed_left_s"] == 30 and ops.hid_state(client)["armed"]
    r = ops.hid_send(client, '[{"tap":"F5","mods":["ctrl","shift"]},{"move":[40,0]},{"text":"hi\\n"}]', wait=True)
    assert r["ok"] and r["queued"] == 3 and r["done"] is True
    assert [x["action"] for x in fake.dev.hid_log][0] == {"tap": "F5", "mods": ["ctrl", "shift"]}
    st = ops.hid_state(client)
    assert st["last_seq"] == r["seq"] and st["sent"] == 1 + 1 + 3
    ops.hid_disarm(client)
    st = ops.hid_state(client)
    assert not st["armed"] and st["stopped"]["why"] == "host"


@pytest.mark.parametrize("action, hint", [
    ({"tap": "F25"}, "键名"),
    ({"tap": "A", "click": "left"}, "只有一种"),
    ({"tap": "A", "mods": ["hyper"]}, "mods"),
    ({"up": "A", "mods": ["ctrl"]}, "多余字段"),
    ({"text": "你好"}, "ASCII"),
    ({"move": [2001, 0]}, "2000"),
    ({"click": "side"}, "click"),
    ({"wheel": 128}, "127"),
    ({"media": "eject"}, "media"),
    ({"wait": 6000}, "5000"),
])
def test_bad_action(client, fake, action, hint):
    ops.hid_arm(client)
    with pytest.raises(StickError) as e:
        ops.hid_send(client, [{"tap": "F5"}, action])
    assert e.value.code == "bad_action" and "第 2 个" in e.value.message and hint in e.value.message
    assert fake.dev.hid_log == []  # 整批不入队


def test_keys_case_insensitive(client):
    ops.hid_arm(client)
    assert ops.hid_send(client, [{"tap": "enter"}, {"up": "ALL"}, {"down": "lctrl"}, {"click": "Left"}])["ok"]


def test_queue_full(client):
    ops.hid_arm(client)
    with pytest.raises(StickError) as e:
        ops.hid_send(client, [{"text": "a" * 256}, {"text": "b" * 256}, {"tap": "F5"}])
    assert e.value.status == 429 and e.value.code == "queue_full"


def test_not_mounted(client, fake):
    fake.dev.usb_plugged = False
    ops.hid_arm(client)
    with pytest.raises(StickError) as e:
        ops.hid_send(client, [{"tap": "F5"}])
    assert e.value.status == 503 and e.value.code == "not_mounted"


def test_parse_actions_local():
    assert ops.parse_actions({"tap": "F5"}) == [{"tap": "F5"}]
    assert ops.parse_actions('{"actions":[{"tap":"F6"}]}') == [{"tap": "F6"}]
    for bad in ("[", "[]", "[1]"):
        with pytest.raises(StickError) as e:
            ops.parse_actions(bad)
        assert e.value.code == "bad_action"


def test_usb_serial_then_hid(fake, key, client):
    r = ops.usb_mode(client, "serial")
    assert r["ok"] and r["reboot"]
    time.sleep(0.6)
    c = Client(fake.url, key, timeout=5)
    st = ops.hid_state(c)
    assert st["usb"] == "serial" and st["mounted"] is False
    with pytest.raises(StickError):
        ops.usb_mode(c, "cdc")


def test_rescue_has_no_hid(fake, key, client):
    client.boot("rescue")
    time.sleep(0.6)
    c = Client(fake.url, key, timeout=5)
    with pytest.raises(StickError) as e:
        c.hid()
    assert e.value.status == 404
    assert "hid" not in c.info()


# ---- hid-check ----
def _perfect_events():
    evs = []
    for k in rawinput.TEST_KEYS:
        evs.append({"kind": "key", "vkey": rawinput.VK[k], "make": rawinput.SCAN[k], "up": False})
        evs.append({"kind": "key", "vkey": rawinput.VK[k], "make": rawinput.SCAN[k], "up": True})
    evs += [{"kind": "mouse", "dx": 40, "dy": 0, "abs": False}, {"kind": "mouse", "dx": -40, "dy": 0, "abs": False}]
    return evs


def test_analyze_ok():
    r = rawinput.analyze(_perfect_events())
    assert r["ok"] and all(k["ok"] for k in r["keys"]) and r["mouse"]["net"] == [0, 0]


def test_analyze_missing_up_and_drift():
    evs = [e for e in _perfect_events() if not (e["kind"] == "key" and e["vkey"] == rawinput.VK["F20"] and e["up"])]
    evs[-1]["dx"] = -39
    r = rawinput.analyze(evs)
    assert not r["ok"]
    f20 = next(k for k in r["keys"] if k["key"] == "F20")
    assert f20 == {"key": "F20", "down": 1, "up": 0, "ok": False}
    assert r["mouse"]["net"] == [1, 0] and not r["mouse"]["ok"]


def test_analyze_stray_key():
    evs = _perfect_events() + [{"kind": "key", "vkey": 0x41, "make": 0x1E, "up": False}]
    r = rawinput.analyze(evs)
    assert not r["ok"] and r["stray_keys"] == 1


def test_test_actions_follow_rule():
    acts = rawinput.test_actions()
    assert [a["tap"] for a in acts if "tap" in a] == [f"F{n}" for n in range(13, 25)]
    assert sum(a["move"][0] for a in acts if "move" in a) == 0


class _FakeListener:
    """代替 Raw Input：进 with 时什么都不做，出 with 时假装收到了设备的输入。"""

    def __init__(self, events):
        self._events = events
        self.devices = {r"\\?\HID#VID_303A&PID_82F0&Col01#x"}
        self.other = 3

    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass

    def snapshot(self):
        return list(self._events)


def test_hid_check_flow(client, fake, monkeypatch):
    monkeypatch.setattr(rawinput, "require_windows", lambda: None)
    monkeypatch.setattr(rawinput, "Listener", lambda: _FakeListener(_perfect_events()))
    r = ops.hid_check(client, settle=0)
    assert r["ok"] and r["other_input"] == 3 and r["send"]["done"]
    sent = [x["action"] for x in fake.dev.hid_log]
    assert sent == rawinput.test_actions()
    assert not ops.hid_state(client)["armed"]  # 结束时上锁


def test_hid_check_no_input(client, monkeypatch):
    monkeypatch.setattr(rawinput, "require_windows", lambda: None)
    monkeypatch.setattr(rawinput, "Listener", lambda: _FakeListener([]))
    with pytest.raises(StickError) as e:
        ops.hid_check(client, settle=0)
    assert e.value.code == "no_input"


def test_hid_check_not_mounted(client, fake, monkeypatch):
    monkeypatch.setattr(rawinput, "require_windows", lambda: None)
    fake.dev.usb_plugged = False
    with pytest.raises(StickError) as e:
        ops.hid_check(client, settle=0)
    assert e.value.code == "not_mounted"


@pytest.mark.skipif(sys.platform == "win32", reason="非 Windows 才测")
def test_hid_check_unsupported(client):
    with pytest.raises(StickError) as e:
        ops.hid_check(client)
    assert e.value.code == "unsupported"


@pytest.mark.skipif(sys.platform != "win32", reason="Raw Input 只在 Windows")
def test_listener_starts_and_stops():
    """只注册监听再撤掉，不发任何输入。"""
    lis = rawinput.Listener()
    lis.start()
    time.sleep(0.2)
    lis.stop()
    assert not lis._thread.is_alive()
    assert all(rawinput.DEVICE_TAG in d.upper() for d in lis.devices)


def test_cli_hid_send(fake, key, capsys):
    from stick.cli import main

    base = ["--url", fake.url, "--key", key.hex(), "--json"]
    assert main(base + ["hid-arm", "5"]) == 0
    capsys.readouterr()
    assert main(base + ["hid-send", '[{"tap":"F5"}]', "--wait"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] and out["done"]
    assert main(base + ["hid-send", '[{"tap":"nope"}]']) == 1
    out = json.loads(capsys.readouterr().out)
    assert out["error"] == "bad_action"
