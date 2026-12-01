"""监视页状态：GET / POST /v1/monitor（假设备），ops、命令行、MCP。"""
import json

import pytest

from stick import ops
from stick.cli import main
from stick.client import StickError


def test_get_empty(client):
    r = ops.monitor_get(client)
    assert r["visible"] is False and r["status"] is None and r["owner"] is None


def test_set_get_clear(client):
    ops.monitor_set(client, {"name": "自动填单", "mode": "LOOP", "source": "Lua", "state": "running",
                             "line1": "第 12 轮", "line2": "3/7 保存", "progress": 43}, ttl_s=30)
    r = ops.monitor_get(client)
    assert r["visible"] is True and r["owner"] == "host" and 1 <= r["ttl_s"] <= 30
    st = r["status"]
    assert st["name"] == "自动填单" and st["mode"] == "LOOP" and st["state"] == "running" and st["progress"] == 43
    assert st["title"] == ""
    ops.monitor_clear(client)
    assert ops.monitor_get(client)["status"] is None


def test_defaults(client):
    ops.monitor_set(client, {"line1": "x"})
    st = ops.monitor_get(client)["status"]
    assert st["state"] == "running" and st["progress"] is None


def test_visible_when_armed(client):
    ops.hid_arm(client, 10)
    assert ops.monitor_get(client)["visible"] is True


@pytest.mark.parametrize("status,ttl", [
    ({"nope": 1}, 60),
    ({"name": 5}, 60),
    ({"mode": "M" * 13}, 60),
    ({"line1": "汉" * 17}, 60),          # 51 字节 > 48
    ({"state": "paused"}, 60),
    ({"progress": 101}, 60),
    ({"progress": True}, 60),
    ({}, 0),
    ({}, 3601),
    ("x", 60),
])
def test_host_checks(client, status, ttl):
    with pytest.raises(StickError) as e:
        ops.monitor_set(client, status, ttl_s=ttl)
    assert e.value.code == "bad_args"


def test_device_checks(client):
    for body in ({"nope": 1}, {"state": "x"}, {"ttl_s": 0}, {"clear": "yes"}, {"line2": "x" * 49}):
        with pytest.raises(StickError) as e:
            client.monitor_set(body)
        assert e.value.code == "bad_args", body


def test_cli(fake, key, capsys):
    base = ["--url", fake.url, "--key", key.hex()]
    assert main(base + ["monitor", '{"name":"填单","mode":"单次","state":"ready","line1":"4 步"}', "--ttl", "20"]) == 0
    assert main(base + ["monitor"]) == 0
    out = capsys.readouterr().out
    assert "填单" in out and "ready" in out and "host" in out
    assert main(base + ["--json", "monitor"]) == 0
    r = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert r["status"]["mode"] == "单次"
    assert main(base + ["monitor", "--clear"]) == 0
    assert main(base + ["--json", "monitor"]) == 0
    assert json.loads(capsys.readouterr().out.strip().splitlines()[-1])["status"] is None
    assert main(base + ["monitor", '{"state":"paused"}']) != 0


# ---- BOOT 事件 ----
def test_button_events(fake, client):
    assert ops.button_events(client)["events"] == []
    fake.dev.press("down", "up", "click")
    fake.dev.press("down", stop=True)
    r = ops.button_events(client)
    assert [e["ev"] for e in r["events"]] == ["down", "up", "click", "down"] and r["next"] == 4
    assert r["events"][-1]["stop"] is True
    assert [e["ev"] for e in ops.button_events(client, since=2)["events"]] == ["click", "down"]
    assert len(ops.button_events(client, max_=1)["events"]) == 1
    with pytest.raises(StickError):
        ops.button_events(client, max_=0)


def test_button_wait(fake, client):
    import threading
    t = threading.Timer(0.3, lambda: (fake.dev.press("down", "up", "click", stop=True),
                                      fake.dev.press("down", "up", "double")))
    t.start()
    e = ops.button_wait(client, timeout=5, poll=0.05)
    assert e["ev"] == "double" and e["stop"] is False      # 急停那一按的 click 跳过
    with pytest.raises(StickError) as x:
        ops.button_wait(client, timeout=0.3, poll=0.05)
    assert x.value.code == "timeout"
    with pytest.raises(StickError):
        ops.button_wait(client, events=("tap",), timeout=0.1)


def test_button_cli(fake, key, capsys):
    fake.dev.press("down", "up", "long")
    base = ["--url", fake.url, "--key", key.hex()]
    assert main(base + ["button"]) == 0
    out = capsys.readouterr().out
    assert "long" in out and "next 3" in out
