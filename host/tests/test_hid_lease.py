"""第 8 节第二版的设备行为（假设备）与主机端：租约、按住表 held、执行中的 batch、主机端等待、hid_play 续租约、
RELEASE_ALL（hid-release / stick_hid_release）。"""
import asyncio
import json
import threading
import time

import pytest

from stick import hidtl, ops
from stick.client import StickError
from stick.hidtl import OP_BTN_DOWN, OP_BTN_UP, OP_CONSUMER, OP_KEY_DOWN, OP_KEY_UP, OP_MOVE, OP_RELEASE_ALL, Rec

A, SHIFT = hidtl.KEYS["A"], hidtl.KEYS["LSHIFT"]


def _moves(n: int, dt: int = 10) -> list[Rec]:
    return [Rec(dt, OP_MOVE, 0, 1 if i % 2 == 0 else -1, 0) for i in range(n)]


def _posts(fake, path: str) -> list[int]:
    """fake.dev.requests 里 POST path 的下标。"""
    return [i for i, r in enumerate(fake.dev.requests) if r.split("?")[0] == f"POST {path}"]


# ---- 租约（假设备） ----
def test_arm_sets_remaining(client):
    assert ops.hid_arm(client, 5)["armed_left_s"] == 5
    ops.hid_arm(client, 100)
    assert ops.hid_state(client)["armed_left_s"] == 100
    ops.hid_arm(client, 2)                       # 续期是改成新值，不是累加或取大
    assert ops.hid_state(client)["armed_left_s"] == 2


def test_lease_expiry_idle(client, fake):
    fake.dev.app_allowed = True
    ops.hid_arm(client, 1)
    ops.hid_send(client, [{"down": "A"}, {"press": "left"}])
    assert ops.hid_state(client)["held"] == {"keys": [A], "buttons": 1, "consumer": 0}
    time.sleep(1.2)
    st = ops.hid_state(client)
    assert not st["armed"] and st["stopped"]["why"] == "lease"
    assert st["held"] == {"keys": [], "buttons": 0, "consumer": 0}
    assert st["app_allowed"]                     # 应用来源不受影响
    assert any(e["id"] == "HID_STOPPED" and e["detail"] == "lease" for e in client.status()["recent"])
    with pytest.raises(StickError) as e:
        ops.hid_send(client, [{"tap": "F5"}])
    assert e.value.code == "hid_locked"


def test_lease_expiry_clears_queue(client, fake):
    fake.dev.hid_speed = 1.0
    ops.hid_arm(client, 1)
    seq = client.hid_timeline(hidtl.encode([Rec(0, OP_KEY_DOWN, A)] + _moves(300)))["seq"]   # 3 秒
    time.sleep(0.3)
    st = ops.hid_state(client)
    assert st["held"]["keys"] == [A] and st["queue"] > 0
    time.sleep(1.0)
    st = ops.hid_state(client)
    assert st["stopped"]["why"] == "lease" and st["queue"] == 0 and st["batch"] is None
    assert st["done_seq"] == seq and st["held"]["keys"] == []


# ---- 按住表与批次 ----
def test_held_from_records(client):
    ops.hid_arm(client)
    client.hid_timeline(hidtl.encode([Rec(0, OP_KEY_DOWN, A), Rec(0, OP_KEY_DOWN, SHIFT, 0x02),
                                      Rec(0, OP_BTN_DOWN, 5), hidtl.consumer(0xE9)]))
    assert ops.hid_state(client)["held"] == {"keys": [A, SHIFT], "buttons": 5, "consumer": 0xE9}
    client.hid_timeline(hidtl.encode([Rec(0, OP_KEY_UP, A), Rec(0, OP_BTN_UP, 1)]))
    assert ops.hid_state(client)["held"] == {"keys": [SHIFT], "buttons": 4, "consumer": 0xE9}
    client.hid_timeline(hidtl.encode([Rec(0, OP_RELEASE_ALL)]))
    assert ops.hid_state(client)["held"] == {"keys": [], "buttons": 0, "consumer": 0}


def test_held_from_actions(client, fake):
    ops.hid_arm(client)
    ops.hid_send(client, [{"down": "F5"}, {"press": "right"}, {"tap": "B"}, {"click": "left"}, {"media": "mute"},
                          {"text": "hi"}])
    assert ops.hid_state(client)["held"] == {"keys": [hidtl.KEYS["F5"]], "buttons": 2, "consumer": 0}
    ops.hid_send(client, [{"up": "all"}])
    assert ops.hid_state(client)["held"] == {"keys": [], "buttons": 2, "consumer": 0}   # up all 只管键盘
    ops.hid_send(client, [{"release": "right"}] + [{"down": k} for k in "ABCDEFG"] + [{"down": "LCTRL"}])
    held = ops.hid_state(client)["held"]
    assert held["buttons"] == 0 and held["keys"] == [hidtl.KEYS[k] for k in "ABCDEF"] + [hidtl.KEYS["LCTRL"]]
    assert any("超过 6 个" in line for _, _, line in fake.dev.logs)


def test_held_released_on_stop_and_app_close(client, fake):
    ops.hid_arm(client)
    ops.hid_send(client, [{"down": "A"}])
    ops.hid_disarm(client)
    assert ops.hid_state(client)["held"]["keys"] == []
    ops.hid_arm(client)
    ops.hid_send(client, [{"down": "A"}])
    fake.dev.app_allowed = True                   # 有 hid 权限的应用在跑
    fake.dev.stop_app()                           # 应用来源关闭：松开全部
    assert ops.hid_state(client)["held"]["keys"] == []


def test_batch_progress(client, fake):
    ops.hid_arm(client)
    assert ops.hid_state(client)["batch"] is None
    client.hid_timeline(hidtl.encode(_moves(4)))
    assert ops.hid_state(client)["batch"] is None    # 立即执行完
    fake.dev.hid_speed = 1.0
    seq = client.hid_timeline(hidtl.encode(_moves(100)), tag="slow")["seq"]   # 1 秒
    time.sleep(0.4)
    st = ops.hid_state(client)
    b = st["batch"]
    assert b["seq"] == seq and b["tag"] == "slow" and b["count"] == 100 and 10 < b["done"] < 90
    assert st["queue"] == 100 - b["done"] and 0 <= b["started_ms"] <= fake.dev.uptime_ms()
    time.sleep(0.8)
    st = ops.hid_state(client)
    assert st["batch"] is None and st["done_seq"] == seq


# ---- 主机端等待 ----
def test_send_wait_host_side(client, fake):
    ops.hid_arm(client)
    fake.dev.hid_speed = 1.0
    n0 = len(fake.dev.requests)
    r = ops.hid_send(client, [{"tap": "F5"}, {"wait": 300}, {"tap": "F6"}], wait=True)
    assert r["ok"] and r["done"] and r["planned_ms"] == 316 and r["elapsed_ms"] >= 300
    reqs = fake.dev.requests[n0:]
    assert reqs[0] == "GET /v1/hid" and reqs[1] == "POST /v1/hid"
    assert 1 <= reqs[2:].count("GET /v1/hid") <= 4      # 睡到规划结束再查，不在执行期间反复问
    assert ops.hid_state(client)["done_seq"] == r["seq"]


def test_send_wait_local_bad_action(client, fake):
    ops.hid_arm(client)
    with pytest.raises(StickError) as e:
        ops.hid_send(client, [{"tap": "F5"}, {"tap": "nope"}], wait=True)
    assert e.value.code == "bad_action" and "第 2 个动作" in e.value.message
    assert not _posts(fake, "/v1/hid")


def test_send_wait_lease_expired(client, fake):
    ops.hid_arm(client, 1)
    fake.dev.hid_speed = 1.0
    with pytest.raises(StickError) as e:
        ops.hid_send(client, [{"wait": 2000}, {"tap": "F5"}], wait=True)
    assert e.value.code == "hid_lease_expired" and "租约" in e.value.message


def test_send_wait_stopped(client, fake):
    ops.hid_arm(client)
    fake.dev.hid_speed = 1.0
    t = threading.Timer(0.3, lambda: fake.dev.hid_stop("boot"))
    t.start()
    try:
        with pytest.raises(StickError) as e:
            ops.hid_send(client, [{"wait": 1500}, {"tap": "F5"}], wait=True)
    finally:
        t.cancel()
    assert e.value.code == "hid_stopped" and "boot" in e.value.message


def test_send_wait_timeout_is_not_done(client, fake, monkeypatch):
    monkeypatch.setattr(ops, "WAIT_GRACE_S", 0.2)
    ops.hid_arm(client)
    fake.dev.hid_speed = 5.0                          # 规划 0.2 秒，实际 1 秒
    r = ops.hid_send(client, [{"wait": 200}, {"tap": "F5"}], wait=True)
    assert r["ok"] and r["done"] is False


# ---- hid_play 续租约 ----
def test_play_renews_short_lease(client, fake):
    ops.hid_arm(client, 2)
    fake.dev.hid_speed = 3.0                          # 规划 1 秒，实际 3 秒，比租约长
    r = ops.hid_play(client, _moves(100))
    assert r["ok"] and r["done"] and r["renewals"] >= 1
    st = ops.hid_state(client)
    assert st["stopped"] is None and st["armed"] and st["armed_left_s"] > 2


def test_play_renews_mid_wait(client, fake, monkeypatch):
    """开始时租约够用，等待途中剩余掉到门限以下再续。"""
    monkeypatch.setattr(ops, "LEASE_MIN_S", 19.5)
    monkeypatch.setattr(ops, "LEASE_POLL_S", 0.2)
    ops.hid_arm(client, 20)
    fake.dev.hid_speed = 2.0                          # 规划 1 秒，实际 2 秒
    r = ops.hid_play(client, _moves(100))
    assert r["done"] and r["renewals"] == 1
    arms, tl = _posts(fake, "/v1/hid/arm"), _posts(fake, "/v1/hid/timeline")
    assert len(arms) == 2 and arms[1] > tl[0]
    assert ops.hid_state(client)["armed_left_s"] >= 25   # 续到 max(30, 剩余规划 + 门限)


def test_play_no_renewal_means_lease_expires(client, fake):
    ops.hid_arm(client, 1)
    fake.dev.hid_speed = 1.0
    with pytest.raises(StickError) as e:
        ops.hid_play(client, _moves(200), renew=False, poll=0.05)
    assert e.value.code == "hid_lease_expired" and e.value.data["sent_records"] == 200


def test_play_does_not_arm_for_you(client, fake):
    with pytest.raises(StickError) as e:
        ops.hid_play(client, _moves(4))
    assert e.value.code == "hid_locked" and not _posts(fake, "/v1/hid/arm")


def test_play_long_lease_not_renewed(client, fake):
    ops.hid_arm(client, 60)
    r = ops.hid_play(client, _moves(10))
    assert r["renewals"] == 0 and len(_posts(fake, "/v1/hid/arm")) == 1


def test_play_tag(client, fake):
    ops.hid_arm(client)
    fake.dev.queue_max = 100
    r = ops.hid_play(client, _moves(150), tag="t1")
    assert [fake.dev.hid_tags[s] for s in (r["seq"] - 1, r["seq"])] == ["t1", "t1"]


# ---- RELEASE_ALL ----
def test_release_all(client, fake):
    with pytest.raises(StickError) as e:
        ops.hid_release_all(client)
    assert e.value.code == "hid_locked"
    ops.hid_arm(client)
    ops.hid_send(client, [{"down": "A"}, {"press": "left"}])
    client.hid_timeline(hidtl.encode([hidtl.consumer(0xCD)]))
    sent0 = ops.hid_state(client)["sent"]
    r = ops.hid_release_all(client)
    assert r["ok"] and r["queued"] == 1
    st = ops.hid_state(client)
    assert st["held"] == {"keys": [], "buttons": 0, "consumer": 0} and st["sent"] == sent0 + 3
    assert st["armed"]                                # 只是松开，不上锁
    assert fake.dev.timeline_recs(r["seq"]) == [Rec(0, OP_RELEASE_ALL)]


def test_release_all_old_firmware(client, monkeypatch):
    def old(data, tag=None):
        raise StickError("bad_action", "第 1 条记录：op 认不出", 400)

    monkeypatch.setattr(client, "hid_timeline", old)
    with pytest.raises(StickError) as e:
        ops.hid_release_all(client)
    assert e.value.code == "unsupported"


# ---- 命令行与 MCP ----
def test_cli_release_and_held(fake, key, capsys):
    from stick.cli import main

    base = ["--url", fake.url, "--key", key.hex()]
    assert main(base + ["--json", "hid-release"]) == 1
    assert json.loads(capsys.readouterr().out)["error"] == "hid_locked"
    assert main(base + ["hid-arm", "10"]) == 0
    assert main(base + ["hid-send", '[{"down":"lshift"},{"press":"left"},{"down":"F5"}]', "--tag", "c1"]) == 0
    capsys.readouterr()
    assert main(base + ["hid"]) == 0
    assert "按住：LSHIFT F5 鼠标 left" in capsys.readouterr().out
    assert main(base + ["hid-release"]) == 0
    assert "松开全部" in capsys.readouterr().out
    assert main(base + ["hid"]) == 0
    assert "按住：无" in capsys.readouterr().out
    fake.dev.hid_speed = 1.0
    client_seq = fake.dev.hid_seq + 1
    assert main(base + ["hid-send", '[{"wait":800}]', "--tag", "slow"]) == 0
    capsys.readouterr()
    assert main(base + ["hid"]) == 0
    assert f"执行中：批次 {client_seq}（slow）" in capsys.readouterr().out


def _mcp(name, args):
    from mcp import Client as McpClient
    from stick.mcp_server import mcp

    async def go():
        async with McpClient(mcp) as c:
            tools = {t.name: t for t in (await c.list_tools()).tools}
            return tools, await c.call_tool(name, args)
    tools, res = asyncio.run(go())
    return tools, res, json.loads(next(x for x in res.content if x.type == "text").text)


def test_mcp_release_and_send_wait(fake, key):
    dev = {"url": fake.url, "key": key.hex()}
    tools, res, d = _mcp("stick_hid_release", dev)
    assert res.is_error and d["error"] == "hid_locked"
    assert tools["stick_hid_release"].annotations.destructive_hint is False
    fake.dev.armed_until = time.time() + 30
    fake.dev.held_keys = [A]
    _, res, d = _mcp("stick_hid_release", dev)
    assert not res.is_error and d["ok"] and fake.dev.held_keys == []
    fake.dev.hid_speed = 1.0
    _, res, d = _mcp("stick_hid_send", {"actions": [{"tap": "F5"}, {"wait": 200}], "wait": True, "tag": "m1", **dev})
    assert not res.is_error and d["done"] and d["planned_ms"] == 208 and fake.dev.hid_tags[d["seq"]] == "m1"
