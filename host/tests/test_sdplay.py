"""卡上的时间线（docs/interfaces.md 第 9 节「卡上的时间线与应用素材」）：hidtl 时长与校验、客户端、ops、命令行、
MCP 与假设备。"""
import asyncio
import json
import threading

import pytest

from stick import hidtl, ops
from stick.client import StickError
from stick.hidtl import Rec

P = "/stick/macros/a.tl"


def _recs(n: int) -> list:
    """n 条：F13 按下 / 松开交替，dt 5。"""
    return [Rec(5, hidtl.OP_KEY_DOWN if i % 2 == 0 else hidtl.OP_KEY_UP, hidtl.KEYS["F13"]) for i in range(n)]


def _put(client, recs_or_bytes, path: str = P) -> bytes:
    data = recs_or_bytes if isinstance(recs_or_bytes, bytes) else hidtl.encode(recs_or_bytes)
    client.sd_put_chunk(path, data)
    return data


def _later(fake, seconds: float, fn, *args) -> threading.Timer:
    def go():
        with fake.dev.lock:
            fn(*args)
    t = threading.Timer(seconds, go)
    t.start()
    return t


def _err(fn) -> StickError:
    with pytest.raises(StickError) as e:
        fn()
    return e.value


# ---- hidtl ----
def test_play_duration():
    recs = [Rec(0, hidtl.OP_KEY_DOWN, 0x68),        # 发帧，dt 不足 4 按 4
            Rec(10, hidtl.OP_NOP),                  # 不发帧：10
            Rec(2, hidtl.OP_KEY_UP, 0x68),          # 4
            Rec(0, hidtl.OP_RELEASE_ALL),           # 4 + 8
            Rec(1, hidtl.OP_ABS_X, 0x10),           # 不发帧：1
            Rec(0, hidtl.OP_MOVETO, 0x10),          # 4
            Rec(0, hidtl.OP_NOP),                   # 0
            Rec(100, hidtl.OP_MOVE, 0, 5, 0)]       # 100
    assert hidtl.play_duration_ms(recs) == 4 + 10 + 4 + 12 + 1 + 4 + 0 + 100
    assert hidtl.play_duration_ms([]) == 0


def test_check_play_file():
    recs, why = hidtl.check_play_file(hidtl.encode(_recs(3)))
    assert why is None and recs == _recs(3)
    assert hidtl.check_play_file(b"") == (None, "空文件")
    assert "不是 6 的倍数" in hidtl.check_play_file(b"\0" * 7)[1]
    assert "超过 16 MB" in hidtl.check_play_file(bytes(hidtl.PLAY_FILE_MAX + 6))[1]
    bad = hidtl.encode(_recs(2)) + hidtl.REC_STRUCT.pack(0, 99, 0, 0, 0)
    assert hidtl.check_play_file(bad) == (None, "第 3 条记录：op 99 认不出")


# ---- 开播、记录、info ----
def test_play_records_and_info(client, fake):
    recs = _recs(1000) + [Rec(0, hidtl.OP_RELEASE_ALL)]
    _put(client, recs)
    client.hid_arm(60)
    r = ops.sd_play(client, P)
    assert r == {"ok": True, "path": P, "tag": None, "records": 1001, "duration_ms": hidtl.play_duration_ms(recs)}
    assert fake.dev.timeline_recs() == recs                  # 记进时间线记录器，同 /v1/hid/timeline
    seqs = sorted({x["seq"] for x in fake.dev.hid_timeline})
    assert len(seqs) == 2 and all(fake.dev.hid_tags[s] == "sdplay" for s in seqs)   # 每批 ≤ 512，默认标签
    st = ops.sd_play_status(client)
    assert st["ok"] and st["state"] == "done" and st["src"] == "net" and st["tag"] == "sdplay"
    assert st["records"] == st["sent"] == st["done"] == 1001 and st["why"] is None and st["path"] == P
    assert set(st) == {"ok", "state", "path", "src", "tag", "records", "sent", "done", "duration_ms", "elapsed_ms",
                       "why", "message"}
    assert client.info()["hid"]["play"] == {"state": "done", "path": P, "done": 1001, "records": 1001}


def test_status_idle_and_tag(client, fake):
    st = ops.sd_play_status(client)
    assert st["state"] == "idle" and st["path"] is None and st["src"] is None
    _put(client, _recs(4))
    client.hid_arm(60)
    ops.sd_play(client, P, tag="mac.ro-1")
    assert ops.sd_play_status(client)["tag"] == "mac.ro-1"
    assert set(fake.dev.hid_tags.values()) == {"mac.ro-1"}


# ---- 错误码 ----
def test_errors(client, fake):
    _put(client, _recs(4))
    e = _err(lambda: ops.sd_play(client, P))
    assert (e.status, e.code) == (403, "hid_locked")
    client.hid_arm(60)
    e = _err(lambda: ops.sd_play(client, "/stick/none.tl"))
    assert (e.status, e.code) == (404, "not_found")
    e = _err(lambda: ops.sd_play(client, "/stick/macros"))
    assert (e.status, e.code) == (409, "is_dir")
    for data, msg in [(b"", "空文件"), (b"\0" * 9, "不是 6 的倍数"), (bytes(hidtl.PLAY_FILE_MAX + 6), "超过 16 MB"),
                      (hidtl.encode(_recs(2)) + hidtl.REC_STRUCT.pack(6000, 0, 0, 0, 0), "第 3 条记录：dt 6000")]:
        fake.dev.sd_files["/bad.tl"] = data
        e = _err(lambda: ops.sd_play(client, "/bad.tl"))
        assert (e.status, e.code) == (400, "bad_action") and msg in e.message, msg
    assert fake.dev.hid_timeline == []                       # 不合法的整个不播
    fake.dev.usb_plugged = False
    e = _err(lambda: ops.sd_play(client, P))
    assert (e.status, e.code) == (503, "not_mounted")
    fake.dev.usb_plugged = True
    fake.dev.sd_present = False
    e = _err(lambda: ops.sd_play(client, P))
    assert (e.status, e.code) == (503, "no_card")


def test_bad_args_and_path(client, fake):
    client.hid_arm(60)
    # 主机端先查：路径同 /v1/sd、标签同 /v1/hid/timeline
    assert _err(lambda: ops.sd_play(client, "a.tl")).code == "bad_path"
    assert _err(lambda: ops.sd_play(client, "/a?.tl")).code == "bad_path"
    assert _err(lambda: ops.sd_play(client, P, tag="有空格 x")).code == "bad_args"
    assert not any("play_file" in r for r in fake.dev.requests)
    # 设备端（绕过主机的检查直接发）
    for body, code in [({}, "bad_args"), ({"path": P, "tag": "a b"}, "bad_args"), ({"path": P, "tag": ""}, "bad_args"),
                       ({"path": 5}, "bad_args"), ({"path": P, "tag": 3}, "bad_args"), ({"path": "x/../y"}, "bad_path")]:
        e = _err(lambda: client.post_json("/v1/hid/play_file", body))
        assert (e.status, e.code) == (400, code), body


def test_unsupported_old_firmware():
    class Old:
        def _nf(self, *a, **k):
            raise StickError("not_found", "/v1/hid/play_file", 404)
        hid_play_file = hid_play_status = hid_play_stop = _nf

    assert _err(lambda: ops.sd_play(Old(), P)).code == "unsupported"
    assert _err(lambda: ops.sd_play_status(Old())).code == "unsupported"
    assert _err(lambda: ops.sd_play_stop(Old())).code == "unsupported"


# ---- busy、stop、flushed ----
def test_busy_and_stop(client, fake):
    _put(client, _recs(10))
    client.hid_arm(60)
    fake.dev.play_hold = True
    r = ops.sd_play(client, P)
    assert r["records"] == 10
    st = ops.sd_play_status(client)
    assert st["state"] == "playing" and st["done"] == 0 and st["sent"] == 0
    e = _err(lambda: ops.sd_play(client, P))
    assert (e.status, e.code) == (409, "busy")
    fake.dev.held_keys = [0x68]
    assert ops.sd_play_stop(client) == {"ok": True}
    st = ops.sd_play_status(client)
    assert st["state"] == "stopped" and st["why"] == "stop"
    assert fake.dev.held_keys == [] and client.hid()["armed"]    # 松开全部，不上锁
    assert ops.sd_play_stop(client) == {"ok": True}              # 没在播也回 ok
    fake.dev.play_hold = False
    assert ops.sd_play(client, P)["records"] == 10              # 停了能再播


def test_flushed_by_disarm_and_lease(client, fake):
    import time

    _put(client, _recs(4))
    fake.dev.play_hold = True
    client.hid_arm(60)
    ops.sd_play(client, P)
    ops.hid_disarm(client)
    st = ops.sd_play_status(client)
    assert st["state"] == "stopped" and st["why"] == "flushed"
    client.hid_arm(1)
    ops.sd_play(client, P)
    time.sleep(1.1)
    st = ops.sd_play_status(client)
    assert st["state"] == "stopped" and st["why"] == "flushed"
    assert client.hid()["stopped"]["why"] == "lease"


# ---- wait ----
def test_wait_progress_and_renew(client, fake, monkeypatch):
    monkeypatch.setattr(ops, "PLAY_POLL_S", 0.1)
    monkeypatch.setattr(ops, "LEASE_POLL_S", 0.1)
    recs = _recs(600)                    # 规划约 3 秒，hid_speed 0.3 → 约 0.9 秒，分两批
    _put(client, recs)
    fake.dev.hid_speed = 0.3
    client.hid_arm(2)
    seen = []
    r = ops.sd_play(client, P, wait=True, progress=lambda d, n: seen.append((d, n)))
    assert r["state"] == "done" and r["completed"] and r["done"] == r["sent"] == 600 and r["why"] is None
    assert r["renewals"] >= 1 and client.hid()["armed_left_s"] > 2    # 租约剩不到 15 秒：续了
    assert seen[-1] == (600, 600) and len(seen) >= 2 and all(n == 600 for _, n in seen)
    assert [d for d, _ in seen] == sorted(d for d, _ in seen)


def test_wait_ends_when_stopped(client, fake, monkeypatch):
    monkeypatch.setattr(ops, "PLAY_POLL_S", 0.05)
    _put(client, _recs(4))
    client.hid_arm(60)
    fake.dev.play_hold = True
    t = _later(fake, 0.3, fake.dev.play_abort, "file_changed")
    r = ops.sd_play(client, P, wait=True, renew=False)
    t.join()
    assert r["state"] == "stopped" and r["why"] == "file_changed" and not r["completed"] and r["renewals"] == 0


def test_wait_timeout(client, fake, monkeypatch):
    monkeypatch.setattr(ops, "PLAY_POLL_S", 0.05)
    monkeypatch.setattr(ops, "PLAY_GRACE_S", 0.2)
    _put(client, _recs(2))
    client.hid_arm(60)
    fake.dev.play_hold = True
    e = _err(lambda: ops.sd_play(client, P, wait=True))
    assert e.code == "timeout" and e.data["play"]["state"] == "playing"


# ---- 命令行 ----
def test_cli(fake, key, client, capsys, monkeypatch):
    from stick.cli import main

    monkeypatch.setattr(ops, "PLAY_POLL_S", 0.05)
    base = ["--url", fake.url, "--key", key.hex()]
    recs = _recs(100)
    _put(client, recs)
    assert main(base + ["sd", "play", P]) == 1
    assert "hid_locked" in capsys.readouterr().out
    client.hid_arm(60)
    assert main(base + ["sd", "play", P]) == 0
    assert capsys.readouterr().out.strip() == f"已开播 100 条，预计 {hidtl.play_duration_ms(recs) / 1000:.1f} 秒"
    assert main(base + ["sd", "play", "--status"]) == 0
    out = capsys.readouterr().out.strip()
    assert out.startswith(f"{P}（主机开播，标签 sdplay）：播完 100 条") and "\n" not in out
    assert main(base + ["sd", "play", P, "--wait", "--tag", "t1"]) == 0
    cap = capsys.readouterr()
    assert "播放 100 / 100 条（100%）" in cap.err and "播完 100 条，用时" in cap.out
    assert main(base + ["--json", "sd", "play", P, "--wait"]) == 0
    cap = capsys.readouterr()
    d = json.loads(cap.out)
    assert d["ok"] and d["completed"] and d["state"] == "done" and cap.err == ""
    assert main(base + ["--json", "sd", "play", "--status"]) == 0
    assert json.loads(capsys.readouterr().out)["state"] == "done"

    # 被停：--wait 写原因，退出码 1
    fake.dev.play_hold = True
    t = _later(fake, 0.3, fake.dev.play_abort, "sd_read")
    assert main(base + ["sd", "play", P, "--wait"]) == 1
    t.join()
    assert "已停（读卡出错），执行完 0 / 100 条" in capsys.readouterr().out
    fake.dev.play_hold = True
    assert main(base + ["sd", "play", P]) == 0
    capsys.readouterr()
    assert main(base + ["sd", "play", "--status"]) == 0
    assert "正在播 0 / 100 条（0%）" in capsys.readouterr().out
    assert main(base + ["sd", "play", "--stop"]) == 0
    assert capsys.readouterr().out.strip() == "已停播"
    assert main(base + ["sd", "play", "--status"]) == 0
    assert "已停（停播）" in capsys.readouterr().out

    # 参数组合
    for argv in (["--status", "--stop"], ["--status", P], ["--stop", "--wait"], ["--status", "--tag", "x"], []):
        assert main(base + ["--json", "sd", "play"] + argv) == 1, argv
        assert json.loads(capsys.readouterr().out)["error"] == "bad_args", argv


def test_wait_continues_while_checking(monkeypatch):
    monkeypatch.setattr(ops, "PLAY_POLL_S", 0.01)

    class Dev:
        states = ["checking", "playing", "stopped"]

        def hid_play_file(self, path, tag):
            return {"ok": True, "records": 3, "duration_ms": 12}

        def hid_play_status(self):
            st = self.states.pop(0)
            return {"ok": True, "state": st, "records": 3, "done": 0, "why": "bad_action" if st == "stopped" else None,
                    "message": "第 2 条记录：op 99 认不出" if st == "stopped" else None}

    r = ops.sd_play(Dev(), P, wait=True, renew=False)
    assert r["state"] == "stopped" and r["why"] == "bad_action" and r["message"] == "第 2 条记录：op 99 认不出"
    from stick.cli import h_play_status, play_end_text
    assert "已停（文件校验不过：第 2 条记录：op 99 认不出）" in play_end_text(r)
    assert h_play_status({"state": "checking", "path": P, "src": "app", "tag": "x", "records": 9}).endswith("校验中（9 条）")


class _Checking:
    """固件对大文件先回 checking（校验超过 1 秒），之后状态变 playing 或 stopped。"""

    def __init__(self, states):
        self.states = list(states)

    def hid_play_file(self, path, tag):
        return {"ok": True, "state": "checking", "records": 9}

    def hid_play_status(self):
        st = self.states.pop(0)
        return {"ok": True, "state": st, "records": 9, "done": 0, "duration_ms": 45 if st != "checking" else 0,
                "why": "bad_action" if st == "stopped" else None,
                "message": "第 3 条记录：op 99 认不出" if st == "stopped" else None}


def test_start_replied_checking(monkeypatch):
    monkeypatch.setattr(ops, "PLAY_POLL_S", 0.01)
    r = ops.sd_play(_Checking(["checking", "checking", "playing"]), P)
    assert r["records"] == 9 and r["duration_ms"] == 45
    e = _err(lambda: ops.sd_play(_Checking(["checking", "stopped"]), P))
    assert e.code == "bad_action" and e.status == 400 and "第 3 条" in e.message


def test_why_texts():
    from stick.cli import play_end_text

    assert set(ops.PLAY_WHY) == {"stop", "flushed", "locked", "not_mounted", "sd_read", "file_changed", "bad_action"}
    r = {"state": "stopped", "records": 4, "done": 1, "elapsed_ms": 200}
    assert "已停（闸门没开）" in play_end_text({**r, "why": "locked"})
    assert "已停（电脑没枚举）" in play_end_text({**r, "why": "not_mounted"})
    assert "已停（weird）" in play_end_text({**r, "why": "weird"})


def test_cli_status_idle_and_flushed(fake, key, client, capsys):
    from stick.cli import h_play_status, main

    assert main(["--url", fake.url, "--key", key.hex(), "sd", "play", "--status"]) == 0
    assert capsys.readouterr().out.strip() == "没在播（开机后还没播过）"
    s = h_play_status({"state": "stopped", "path": P, "src": "app", "tag": "x", "records": 9, "done": 3,
                       "elapsed_ms": 1500, "why": "flushed"})
    assert s == f"{P}（应用开播，标签 x）：已停（闸门清了队列（急停、租约到期、应用停止）），执行完 3 / 9 条，用时 1.5 秒"


# ---- MCP ----
def test_mcp(fake, key, client):
    from mcp import Client as McpClient

    from stick.mcp_server import mcp

    _put(client, _recs(8))
    auth = {"url": fake.url, "key": key.hex()}

    async def go():
        async with McpClient(mcp) as c:
            tools = {t.name: t for t in (await c.list_tools()).tools}
            locked = await c.call_tool("stick_sd_play", {"path": P, **auth})
            client.hid_arm(60)
            ok = await c.call_tool("stick_sd_play", {"path": P, "wait": True, "tag": "m1", **auth})
            fake.dev.play_hold = True
            await c.call_tool("stick_sd_play", {"path": P, **auth})
            busy = await c.call_tool("stick_sd_play", {"path": P, **auth})
            st = await c.call_tool("stick_sd_play_status", auth)
            stop = await c.call_tool("stick_sd_play_stop", auth)
            st2 = await c.call_tool("stick_sd_play_status", auth)
            return tools, locked, ok, busy, st, stop, st2

    tools, locked, ok, busy, st, stop, st2 = asyncio.run(go())

    def js(res):
        return json.loads(next(x for x in res.content if x.type == "text").text)

    assert tools["stick_sd_play"].annotations.destructive_hint is True
    assert not tools["stick_sd_play"].annotations.read_only_hint
    assert tools["stick_sd_play_status"].annotations.read_only_hint is True
    assert not tools["stick_sd_play_stop"].annotations.read_only_hint
    assert "stick_hid_arm" in tools["stick_sd_play"].description and "6 字节" in tools["stick_sd_play"].description
    assert {"path", "tag", "wait", "device", "url", "key"} <= set(tools["stick_sd_play"].input_schema["properties"])
    assert locked.is_error and js(locked)["error"] == "hid_locked"
    d = js(ok)
    assert not ok.is_error and d["completed"] and d["records"] == 8 and d["tag"] == "m1"
    assert busy.is_error and js(busy)["error"] == "busy"
    assert js(st)["state"] == "playing"
    assert not stop.is_error and js(stop)["ok"]
    assert js(st2)["state"] == "stopped" and js(st2)["why"] == "stop"
