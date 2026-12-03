import hashlib

import pytest

from stick.client import Client, StickError, sign
from stick.fake import FakeServer


def test_open_endpoints_without_key(fake):
    c = Client(fake.url)
    info = c.info()
    assert info["ok"] and info["id"] == "stick-fake01" and info["mode"] == "kernel"
    assert len(c.nonce()) == 32


def test_auth_ok(client):
    st = client.status()
    assert st["ok"] and any(a["id"] == "WIFI_UP" for a in st["active"])


def test_wrong_key(fake):
    c = Client(fake.url, b"\x01" * 32)
    with pytest.raises(StickError) as e:
        c.status()
    assert e.value.status == 401 and e.value.code == "bad_mac"


def test_no_auth_header(fake):
    c = Client(fake.url, b"\x01" * 32)
    with pytest.raises(StickError) as e:
        c.request("GET", "/v1/status", auth=False)
    assert e.value.code == "auth_required"


def test_replayed_nonce(client):
    n = client.nonce()
    client.request("GET", "/v1/status", nonce=n)
    with pytest.raises(StickError) as e:
        client.request("GET", "/v1/status", nonce=n)
    assert e.value.code == "bad_nonce"


def test_body_mismatch(client):
    wrong = hashlib.sha256(b"something else").hexdigest()
    with pytest.raises(StickError) as e:
        client.request("POST", "/v1/wifi", json_body={"ssid": "x", "pass": "y"}, body_sha=wrong)
    assert e.value.status == 400 and e.value.code == "body_mismatch"


def test_uri_is_signed(client, key):
    """mac 覆盖查询串：拿 /v1/logs 的签名去请求 /v1/logs?since=0 会被拒。"""
    n = client.nonce()
    empty = hashlib.sha256(b"").hexdigest()
    mac = sign(key, "GET", "/v1/logs", n, empty)
    with pytest.raises(StickError) as e:
        client._check(client._send("GET", "/v1/logs?since=0",
                                   {"X-Stick-Sha256": empty, "Authorization": f"Stick {n}:{mac}"},
                                   None, 0, 5, None))
    assert e.value.code == "bad_mac"


def test_unpaired():
    with FakeServer(key=None) as fs:
        c = Client(fs.url, b"\x02" * 32)
        with pytest.raises(StickError) as e:
            c.status()
        assert e.value.status == 403 and e.value.code == "unpaired"


def test_unreachable():
    c = Client("http://127.0.0.1:1", b"\0" * 32, timeout=1)
    with pytest.raises(StickError) as e:
        c.info()
    assert e.value.code == "unreachable"


def test_logs_since(client, fake):
    for i in range(5):
        fake.dev.log(f"test line {i}")
    r = client.logs()
    assert len(r["boot"]) == 8
    assert r["lines"] and r["next"] == r["lines"][-1]["seq"] + 1
    r2 = client.logs(since=r["next"])
    # 只多了这次请求自己那一行 http 日志
    assert all(x["seq"] >= r["next"] for x in r2["lines"])
    assert any("test line 4" in x["text"] for x in r["lines"])


def test_crash_none(client):
    assert client.crash() is None


def test_snap(client, tmp_path):
    from stick import ops

    r = ops.snap(client, str(tmp_path / "s.png"))
    assert r["width"] == 320 and r["height"] == 172
    assert (tmp_path / "s.png").read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"


def test_confirm_not_pending(client):
    with pytest.raises(StickError) as e:
        client.confirm()
    assert e.value.status == 409 and e.value.code == "not_pending"


def test_long_cjk_log_cut_on_char_boundary(fake, client):
    fake.dev.log("x" + "中" * 90)
    text = next(x["text"] for x in client.logs(max_lines=50)["lines"] if "x中" in x["text"])
    assert text.endswith("…") and len(text.encode("utf-8")) <= 240
    assert "�" not in text


def test_bad_utf8_in_reply_does_not_fail():
    from stick.client import Response
    r = Response(200, {}, '{"ok":true,"lines":[{"text":"已停'.encode("utf-8")[:-1] + b'"}]}')
    assert r.json()["lines"][0]["text"].startswith("已")


# ---- nonce 随回复下发、缓存与重试 ----
def _nonce_gets(fake) -> int:
    return sum(1 for r in fake.dev.requests if r == "GET /v1/nonce")


def test_piggyback_nonce_saves_round_trip(client, fake):
    from stick.client import reset_pool
    reset_pool()
    for _ in range(5):
        client.status()
    assert _nonce_gets(fake) == 1   # 只有第一次要单独取，之后用回复里带的


def test_old_firmware_without_piggyback(client, fake):
    from stick.client import reset_pool
    reset_pool()
    fake.dev.piggyback_nonce = False
    for _ in range(3):
        client.status()
    assert _nonce_gets(fake) == 3


def test_stale_cached_nonce_retried_once(client, fake):
    from stick.client import reset_pool
    reset_pool()
    client.status()                     # 缓存里有一个回复带来的 nonce
    with fake.dev.lock:
        fake.dev.nonces.clear()         # 模拟被设备挤掉或重启
    assert client.status()["ok"]        # bad_nonce → 换新的重发一次
    n0 = len(fake.dev.requests)
    with pytest.raises(StickError) as e:
        client.request("GET", "/v1/status", nonce="0" * 32)   # 调用方给的 nonce 不重试
    assert e.value.code == "bad_nonce" and len(fake.dev.requests) == n0 + 1


def test_status_explains_auth_rejected(fake, client):
    """状态快照里设备拒收鉴权的事件带一句说明（bad_nonce 是常态、主机自己重发；bad_mac 要重新配对）。"""
    from stick import ops
    dev = fake.dev
    dev.event("AUTH_REJECTED", detail="bad_nonce")
    dev.event("AUTH_REJECTED", detail="bad_mac")
    dev.event("AUTH_REJECTED", detail="something_new")
    rec = [e for e in ops.status(client)["recent"] if e["id"] == "AUTH_REJECTED"]
    assert "自动换新的重发" in rec[0]["note"]
    assert "重新配对" in rec[1]["note"]
    assert "note" not in rec[2]   # 不认识的原因不乱解释
