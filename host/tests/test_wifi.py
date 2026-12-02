"""记住的 Wi-Fi 网络：GET /v1/wifi、POST /v1/wifi、POST /v1/wifi/forget（假设备），命令行、MCP。"""
import json

import pytest

from stick.cli import main
from stick.client import StickError


def _save(client, ssid: str, password: str) -> dict:
    """POST /v1/wifi 只在测试里用：主机工具与 Agent 不经手 Wi-Fi 密码，所以 Client 不提供这个方法。"""
    return client.post_json("/v1/wifi", {"ssid": ssid, "pass": password})


def test_list_default(client):
    r = client.wifi_list()
    assert r["ok"] and r["max"] == 3 and r["current"] == "fake"
    assert [n["ssid"] for n in r["networks"]] == ["fake"]
    assert "pass" not in r["networks"][0]
    assert client.info()["wifi"]["known"] == 1


def test_save_promotes_and_evicts_oldest(client):
    for s in ("home", "office", "phone"):
        _save(client, s, "password1")
    r = client.wifi_list()
    assert [n["ssid"] for n in r["networks"]] == ["phone", "office", "home"]   # fake 被挤掉
    assert r["current"] == "phone"
    _save(client, "home", "password1")                                            # 记住过的：排回第一
    assert [n["ssid"] for n in client.wifi_list()["networks"]] == ["home", "phone", "office"]


@pytest.mark.parametrize("ssid,pw", [("", ""), ("x" * 33, ""), ("ok", "short"), ("ok", "p" * 65)])
def test_save_bad(client, ssid, pw):
    with pytest.raises(StickError) as e:
        _save(client, ssid, pw)
    assert e.value.code == "bad_wifi"


def test_forget_one(client):
    _save(client, "home", "password1")
    client.wifi_forget("fake")
    r = client.wifi_list()
    assert [n["ssid"] for n in r["networks"]] == ["home"] and r["current"] == "home"
    with pytest.raises(StickError) as e:
        client.wifi_forget("nope")
    assert e.value.code == "not_found"


def test_forget_all_enters_provisioning(client):
    client.wifi_forget()
    r = client.wifi_list()
    assert r["networks"] == [] and r["current"] is None
    assert "PROVISIONING" in {s["id"] for s in client.status()["active"]}


def test_cli(fake, key, capsys):
    base = ["--url", fake.url, "--key", key.hex()]
    assert main(base + ["wifi"]) == 0
    out = capsys.readouterr().out
    assert "● fake" in out and "记住 1 / 3" in out
    assert main(base + ["wifi-forget", "fake"]) == 0
    assert "已忘记 fake" in capsys.readouterr().out
    assert main(base + ["--json", "wifi"]) == 0
    assert json.loads(capsys.readouterr().out.strip().splitlines()[-1])["networks"] == []
    assert main(base + ["wifi"]) == 0
    assert "没有记住的网络" in capsys.readouterr().out
    assert main(base + ["wifi-forget", "nope"]) == 1
