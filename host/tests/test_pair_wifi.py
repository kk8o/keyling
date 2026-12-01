"""stick pair --wifi：POST /v1/pair → 人单击 BOOT 允许 → 取 key 存 secrets/devices.json（docs/web.md 第 6 节）。"""
import json
import threading
import time

import pytest

from stick import devices, webops
from stick.cli import main
from stick.client import Client, StickError
from stick.fake import FakeServer


def press_later(dev, ev="click", after=0.3, stop=False):
    def go():
        deadline = time.time() + 5
        while time.time() < deadline and not dev.pair_waiting():
            time.sleep(0.02)
        time.sleep(after)
        dev.press(ev, stop=stop)
    t = threading.Thread(target=go, daemon=True)
    t.start()
    return t


def test_approve_by_click(fake, key):
    said = []
    press_later(fake.dev)
    r = webops.pair_wifi(fake.url, "测试 · pytest", progress=said.append, poll=0.05)
    assert r["ok"] and r["id"] == "stick-fake01" and r["via"] == "wifi"
    assert said and f"屏幕上会出现 {r['code']}" in said[0] and "单击 BOOT 允许" in said[0]
    e = devices.get("stick-fake01")
    assert e["key"] == key.hex() and e["last_ip"] == fake.url.split("://")[1]
    assert not fake.dev.buttons                    # 允许的那一下不进事件环（不交给应用）
    assert fake.dev.pair is None                   # key 给过一次，id 作废
    assert Client(fake.url, key).status()["ok"]


def test_key_only_once_and_states(fake):
    c = Client(fake.url)
    r = c.request("POST", "/v1/pair", json_body={"name": "a"}, auth=False).json()
    assert len(r["id"]) == 16 and len(r["code"]) == 4 and r["expires_s"] == 30
    with pytest.raises(StickError) as e:
        c.request("POST", "/v1/pair", json_body={"name": "b"}, auth=False)
    assert e.value.code == "busy" and e.value.status == 409
    q = f"/v1/pair?id={r['id']}"
    assert c.request("GET", q, auth=False).json()["state"] == "waiting"
    fake.dev.press("click", stop=True)             # 急停的那一按不算允许
    assert c.request("GET", q, auth=False).json()["state"] == "waiting" and fake.dev.buttons
    fake.dev.press("click")
    d = c.request("GET", q, auth=False).json()
    assert d["state"] == "approved" and len(d["key"]) == 64
    with pytest.raises(StickError) as e:
        c.request("GET", q, auth=False)
    assert e.value.status == 404
    with pytest.raises(StickError) as e:
        c.request("POST", "/v1/pair", json_body={"name": "x" * 33}, auth=False)
    assert e.value.code == "bad_args"


def test_denied_and_expired(fake):
    press_later(fake.dev, "double")
    with pytest.raises(StickError) as e:
        webops.pair_wifi(fake.url, "x", poll=0.05)
    assert e.value.code == "denied"
    fake.dev.pair_ttl = 0.3
    with pytest.raises(StickError) as e:
        webops.pair_wifi(fake.url, "x", poll=0.05)
    assert e.value.code == "expired"
    assert devices.load()["devices"] == {}


def test_unpaired_device_generates_key():
    with FakeServer(key=None, reboot_delay=0.3) as fs:
        fs.dev.pair_auto = "approve"
        r = webops.pair_wifi(fs.url, poll=0.05)
        k = devices.get(r["id"])["key"]
        assert fs.dev.key is not None and fs.dev.key.hex() == k


def test_default_name_fits():
    n = webops.default_pair_name()
    assert 1 <= len(n.encode()) <= 32 and "·" in n


def test_find_url(monkeypatch):
    assert webops.find_url(url="1.2.3.4") == "http://1.2.3.4"
    monkeypatch.setattr(webops.discover, "browse", lambda timeout=2.0: [])
    with pytest.raises(StickError) as e:
        webops.find_url()
    assert e.value.code == "unreachable"
    monkeypatch.setattr(webops.discover, "browse", lambda timeout=2.0: [{"id": "a", "url": "http://x"},
                                                                         {"id": "b", "url": "http://y"}])
    with pytest.raises(StickError) as e:
        webops.find_url()
    assert e.value.code == "ambiguous_device" and "a, b" in e.value.message
    monkeypatch.setattr(webops.discover, "browse", lambda timeout=2.0: [{"id": "a", "url": "http://x"}])
    assert webops.find_url() == "http://x"


def test_cli_wifi(fake, capsys):
    fake.dev.pair_auto = "approve"
    assert main(["--url", fake.url, "--json", "pair", "--wifi", "--name", "命令行"]) == 0
    out, err = capsys.readouterr()
    r = json.loads(out)
    assert r["ok"] and r["id"] == "stick-fake01" and "单击 BOOT 允许" in err   # --json 时提示也打到 stderr
    assert fake.dev.requests and any(x.startswith("POST /v1/pair") for x in fake.dev.requests)
    assert main(["--url", fake.url, "pair", "--name", "x"]) == 1
    assert "--name 只和 --wifi" in capsys.readouterr().out
    assert main(["--url", fake.url, "pair", "--wifi", "--port", "COM3"]) == 1


def test_mcp_pair_wifi(fake):
    from test_mcp import _json, _run

    fake.dev.pair_auto = "approve"
    res = _run(lambda c: c.call_tool("stick_pair", {"wifi": True, "url": fake.url, "name": "mcp"}))
    assert not res.is_error and _json(res)["via"] == "wifi"
    res = _run(lambda c: c.call_tool("stick_pair", {"url": fake.url}))
    assert res.is_error and _json(res)["error"] == "bad_args"
