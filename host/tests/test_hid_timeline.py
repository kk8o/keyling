"""时间线（docs/interfaces.md 第 8 节「时间线」）：客户端、假设备、ops 分批续传、命令行、MCP。拟人模型与意图级接口在 esp-stick-sdk。
"""
import asyncio
import json
import threading

import pytest

from stick import hidtl, ops
from stick.client import StickError
from stick.hidtl import OP_BTN_DOWN, OP_BTN_UP, OP_KEY_DOWN, OP_KEY_UP, OP_MOVE, OP_NOP, Rec


def _moves(n: int, dt: int = 4) -> list[Rec]:
    """n 条来回 ±1 的移动（n 为偶数时净位移为零）。"""
    return [Rec(dt, OP_MOVE, 0, 1 if i % 2 == 0 else -1, 0) for i in range(n)]


# ---- 客户端 / 假设备 ----
def test_roundtrip(client, fake):
    ops.hid_arm(client, 30)
    recs = [Rec(0, OP_KEY_DOWN, hidtl.KEYS["F13"], 0x02), Rec(80, OP_KEY_UP, hidtl.KEYS["F13"]),
            Rec(10, OP_MOVE, 0, 5, -3), Rec(100, OP_NOP), Rec(5, OP_BTN_DOWN, 1), Rec(70, OP_BTN_UP, 1),
            Rec(0, OP_KEY_DOWN, hidtl.KEYS["LSHIFT"], 0xFF), Rec(4, OP_KEY_UP, 0)]
    r = client.hid_timeline(hidtl.encode(recs))
    assert r["ok"] and r["queued"] == len(recs)
    assert fake.dev.timeline_recs(r["seq"]) == recs
    assert fake.dev.hid_timeline[0] == {"seq": r["seq"], "record": recs[0].to_dict()}
    st = ops.hid_state(client)
    assert st["queue_max"] == 4096 and st["done_seq"] == r["seq"] and st["sent"] == 7  # NOP 不发帧
    r = client.hid_timeline(hidtl.encode(_moves(2)), tag="run_x:1")
    assert "done" not in r and fake.dev.hid_tags[r["seq"]] == "run_x:1"
    assert fake.dev.hid_log == []  # JSON 动作的记录不混进来


def test_wait_is_gone(client, fake):
    """第二版取消了 wait：带了就 400 bad_args，整批不入队。"""
    ops.hid_arm(client)
    for uri in ("/v1/hid/timeline?wait=1", "/v1/hid/timeline?wait=0"):
        with pytest.raises(StickError) as e:
            client.request("POST", uri, body=hidtl.encode(_moves(2)))
        assert (e.value.status, e.value.code) == (400, "bad_args") and "done_seq" in e.value.message
    with pytest.raises(StickError) as e:
        client.post_json("/v1/hid", {"actions": [{"tap": "F5"}], "wait": False})
    assert (e.value.status, e.value.code) == (400, "bad_args")
    assert fake.dev.hid_timeline == [] and fake.dev.hid_log == []


@pytest.mark.parametrize("tag", ["", "a" * 33, "有中文", "a b", "a/b", "x?y"])
def test_bad_tag(client, fake, tag):
    ops.hid_arm(client)
    with pytest.raises(StickError) as e:
        client.hid_timeline(hidtl.encode(_moves(2)), tag=tag)
    assert e.value.code == "bad_args"
    with pytest.raises(StickError) as e:
        ops.hid_send(client, [{"tap": "F5"}], tag=tag)
    assert e.value.code == "bad_args"
    assert not [r for r in fake.dev.requests if r.startswith("POST /v1/hid/timeline") or r == "POST /v1/hid"]  # 主机先拦下


def test_tag_checked_by_device_too(client, fake):
    ops.hid_arm(client)
    with pytest.raises(StickError) as e:
        client.request("POST", "/v1/hid/timeline?tag=a%20b", body=hidtl.encode(_moves(2)))
    assert e.value.code == "bad_args"
    with pytest.raises(StickError) as e:
        client.post_json("/v1/hid", {"actions": [{"tap": "F5"}], "tag": "x" * 33})
    assert e.value.code == "bad_args"
    r = ops.hid_send(client, [{"tap": "F5"}], tag="A-z_0.9:")
    assert fake.dev.hid_tags[r["seq"]] == "A-z_0.9:"


@pytest.mark.parametrize("body, status, code, hint", [
    (b"", 400, "bad_action", "6"),
    (b"\x00" * 7, 400, "bad_action", "6"),
    (hidtl.encode(_moves(1)) + hidtl.REC_STRUCT.pack(0, 11, 0, 0, 0), 400, "bad_action", "第 2 条记录"),
    (hidtl.REC_STRUCT.pack(6000, OP_NOP, 0, 0, 0), 400, "bad_action", "第 1 条记录：dt"),
])
def test_bad_body(client, fake, body, status, code, hint):
    ops.hid_arm(client)
    with pytest.raises(StickError) as e:
        client.hid_timeline(body)
    assert (e.value.status, e.value.code) == (status, code) and hint in e.value.message
    assert fake.dev.hid_timeline == []  # 整批不入队


def test_gates(client, fake):
    data = hidtl.encode(_moves(2))
    with pytest.raises(StickError) as e:
        client.hid_timeline(data)
    assert (e.value.status, e.value.code) == (403, "hid_locked")
    ops.hid_arm(client)
    fake.dev.usb_plugged = False
    with pytest.raises(StickError) as e:
        client.hid_timeline(data)
    assert (e.value.status, e.value.code) == (503, "not_mounted")
    fake.dev.usb_plugged = True
    fake.dev.queue_max = 10
    with pytest.raises(StickError) as e:
        client.hid_timeline(hidtl.encode(_moves(11)))
    assert (e.value.status, e.value.code) == (429, "queue_full")
    assert client.hid_timeline(hidtl.encode(_moves(10)))["queued"] == 10


def test_rescue_has_no_timeline(client, fake):
    fake.dev.running = "rescue"
    with pytest.raises(StickError) as e:
        client.hid_timeline(hidtl.encode(_moves(2)))
    assert e.value.status == 404


# ---- hid_play ----
def test_play_locked_is_passed_through(client, fake):
    with pytest.raises(StickError) as e:
        ops.hid_play(client, _moves(4))
    assert e.value.code == "hid_locked"


def test_play_bad_records_not_sent(client, fake):
    ops.hid_arm(client)
    with pytest.raises(StickError) as e:
        ops.hid_play(client, _moves(2) + [Rec(0, OP_MOVE, 0, 200, 0)])
    assert e.value.code == "bad_action" and "第 3 条记录" in e.value.message
    with pytest.raises(StickError) as e:
        ops.hid_play(client, b"\x00" * 5)
    assert e.value.code == "bad_action"
    assert not any("timeline" in r for r in fake.dev.requests)


def test_play_batches(client, fake):
    ops.hid_arm(client)
    fake.dev.queue_max = 100
    recs = _moves(250)
    r = ops.hid_play(client, recs)
    assert r["ok"] and r["done"] and r["records"] == 250 and r["batches"] == 3
    assert r["planned_ms"] == hidtl.duration_ms(recs) == 250 * 4
    assert fake.dev.timeline_recs() == recs
    assert [len(fake.dev.timeline_recs(s)) for s in range(r["seq"] - 2, r["seq"] + 1)] == [100, 100, 50]
    r = ops.hid_play(client, hidtl.encode(recs), chunk=40)  # bytes 也行
    assert r["batches"] == 7 and fake.dev.timeline_recs()[250:] == recs


def test_play_waits_for_space(client, fake):
    """模拟实时执行：队列只有 100，第一批占满后要等它发掉一部分再续传，不能撞 429。"""
    ops.hid_arm(client)
    fake.dev.queue_max = 100
    fake.dev.hid_speed = 0.5         # 规划 1.2 秒 → 实际约 0.6 秒
    recs = _moves(300)
    r = ops.hid_play(client, recs, poll=0.05)
    assert r["ok"] and r["done"] and r["batches"] >= 3
    assert r["elapsed_ms"] >= 400
    posts = [x for x in fake.dev.requests if x.startswith("POST /v1/hid/timeline")]
    assert len(posts) == r["batches"]  # 没有被拒后重发
    assert fake.dev.timeline_recs() == recs
    st = ops.hid_state(client)
    assert st["queue"] == 0 and st["done_seq"] == r["seq"]


def test_play_no_wait(client, fake):
    ops.hid_arm(client)
    fake.dev.hid_speed = 1.0
    r = ops.hid_play(client, _moves(100, dt=10), wait=False)
    assert r["ok"] and r["done"] is False and r["elapsed_ms"] < 900
    assert ops.hid_state(client)["queue"] > 0


def test_play_emergency_stop(client, fake):
    ops.hid_arm(client)
    fake.dev.hid_speed = 1.0
    t = threading.Timer(0.3, lambda: fake.dev.hid_stop("boot"))
    t.start()
    try:
        with pytest.raises(StickError) as e:
            ops.hid_play(client, _moves(200, dt=10), poll=0.05)  # 2 秒
    finally:
        t.cancel()
    assert e.value.code == "hid_stopped" and "boot" in e.value.message


def test_play_old_firmware(client, fake, monkeypatch):
    ops.hid_arm(client)
    real = client.hid

    def old_hid():
        d = real()
        d.pop("queue_max")
        return d

    monkeypatch.setattr(client, "hid", old_hid)
    r = ops.hid_play(client, _moves(600))
    assert r["batches"] == 2  # 没有 queue_max 时按 512

    def not_found(data, tag=None):
        raise StickError("not_found", "/v1/hid/timeline", 404)

    monkeypatch.setattr(client, "hid_timeline", not_found)
    with pytest.raises(StickError) as e:
        ops.hid_play(client, _moves(2))
    assert e.value.code == "unsupported" and "stick deploy" in e.value.message

    def dropped(data, tag=None):
        raise StickError("unreachable", "ConnectionAbortedError")

    monkeypatch.setattr(client, "hid_timeline", dropped)
    with pytest.raises(StickError) as e:
        ops.hid_play(client, _moves(2))
    assert e.value.code == "unsupported"  # 没有 queue_max + 连接被断 = 旧固件
    monkeypatch.setattr(client, "hid", real)
    with pytest.raises(StickError) as e:
        ops.hid_play(client, _moves(2))
    assert e.value.code == "unreachable"  # 新固件上断线照实报


# ---- 命令行 ----
def test_cli_play_file(fake, key, tmp_path, capsys):
    from stick.cli import main

    f = tmp_path / "t.bin"
    f.write_bytes(hidtl.encode(_moves(20)))
    base = ["--url", fake.url, "--key", key.hex()]
    assert main(base + ["--json", "hid-play", str(f)]) == 1  # 没 arm
    assert json.loads(capsys.readouterr().out)["error"] == "hid_locked"
    assert main(base + ["hid-arm", "10"]) == 0
    capsys.readouterr()
    assert main(base + ["--json", "hid-play", str(f)]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] and out["records"] == 20 and out["done"]
    assert main(base + ["hid-play", str(f)]) == 0
    assert "20 条记录" in capsys.readouterr().out
    assert main(base + ["--json", "hid-play", str(tmp_path / "nope.bin")]) == 1
    assert json.loads(capsys.readouterr().out)["error"] == "bad_args"


# ---- MCP ----
def _mcp(name, args):
    from mcp import Client as McpClient
    from stick.mcp_server import mcp

    async def go():
        async with McpClient(mcp) as c:
            return await c.call_tool(name, args)
    res = asyncio.run(go())
    return res, json.loads(next(x for x in res.content if x.type == "text").text)


def test_mcp_play(fake, key, tmp_path):
    f = tmp_path / "t.bin"
    f.write_bytes(hidtl.encode(_moves(8)))
    dev = {"url": fake.url, "key": key.hex()}
    res, d = _mcp("stick_hid_play", {"file": str(f), **dev})
    assert res.is_error and d["error"] == "hid_locked"
    fake.dev.armed_until = 1e12
    res, d = _mcp("stick_hid_play", {"file": str(f), **dev})
    assert not res.is_error and d["records"] == 8 and d["done"]


def test_mcp_play_inline(fake, key):
    """stick_hid_play 不经文件：records 或 actions；三种给法只能选一种；默认只认 87 键。"""
    dev = {"url": fake.url, "key": key.hex()}
    fake.dev.armed_until = 1e12
    res, d = _mcp("stick_hid_play", {"records": [r.to_dict() for r in _moves(6)], **dev})
    assert not res.is_error and d["records"] == 6 and d["done"]
    res, d = _mcp("stick_hid_play", {"actions": [{"tap": "A"}, {"tap": "B"}], **dev})
    assert not res.is_error and d["records"] == 4
    res, d = _mcp("stick_hid_play", {"actions": [{"tap": "F13"}], **dev})
    assert res.is_error and d["error"] == "bad_action"
    res, d = _mcp("stick_hid_play", {"actions": [{"tap": "F13"}], "extended": True, **dev})
    assert not res.is_error
    res, d = _mcp("stick_hid_play", dev)
    assert res.is_error and d["error"] == "bad_args"
