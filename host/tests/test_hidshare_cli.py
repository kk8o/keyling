"""命令行 stick 与 MCP stick-mcp 自己的 HID 命令走共用租约（ops.hid_arm_shared / hid_send_shared / hid_lock_shared /
hid_release_all_shared，docs/hid-share.md）：arm 只延长不缩短；别的程序在用时 hid-lock 只松开自己按的键、不上锁。"""
import asyncio
import json

import pytest
from mcp import Client as McpClient

from stick import hidtl, ops
from stick.cli import main
from stick.hidshare import SharedHid
from stick.mcp_server import mcp

W, Q = hidtl.KEYS["W"], hidtl.KEYS["Q"]


def _run(coro_fn):
    async def go():
        async with McpClient(mcp) as c:
            return await coro_fn(c)
    return asyncio.run(go())


def _json(res):
    return json.loads(next(x for x in res.content if x.type == "text").text)


@pytest.fixture
def cli(fake, key, capsys):
    """跑一条 stick 命令：返回 (退出码, 结果 dict)；human=True 时返回 (退出码, 人看的文本)。"""
    def run(*args, human=False):
        capsys.readouterr()
        code = main(["--url", fake.url, "--key", key.hex()] + ([] if human else ["--json"]) + list(args))
        out = capsys.readouterr().out.strip()
        return code, (out if human else json.loads(out.splitlines()[-1]))
    return run


@pytest.fixture
def tool(fake, key):
    """调一个 MCP 工具：返回 (是否出错, 结果 dict)。"""
    def call(name, **kw):
        res = _run(lambda c: c.call_tool(name, {**kw, "url": fake.url, "key": key.hex()}))
        return res.is_error, _json(res)
    return call


@pytest.fixture
def other(client):
    """另一个走共用租约的程序（如本机扩展 pathdrive）：借用并按住 W。"""
    h = SharedHid("other", client, keepalive=False)
    h.acquire(60)
    h.send([{"down": "W"}])
    return h


def _keys(client) -> list:
    return sorted(client.hid()["held"]["keys"])


# ---- hid-arm / stick_hid_arm：只延长不缩短 ----
def test_cli_arm_does_not_shorten(cli, client):
    ops.hid_arm(client, 600)
    code, r = cli("hid-arm", "60")
    assert code == 0 and r["ok"] and r["armed"] and r["armed_left_s"] >= 595 and not r["arm_sent"]
    assert r["holder"] == "stick-cli" and r["holders"] == ["stick-cli"]
    assert client.hid()["armed_left_s"] >= 595


def test_cli_arm_extends_and_lists_others(cli, client, other):
    code, r = cli("hid-arm", "120")
    assert code == 0 and r["arm_sent"] and 115 <= r["armed_left_s"] <= 120
    assert sorted(r["holders"]) == ["other", "stick-cli"]
    code, text = cli("hid-arm", "30", human=True)
    assert code == 0 and "没有改短" in text and "other" in text


def test_mcp_arm_does_not_shorten(tool, client):
    ops.hid_arm(client, 600)
    err, r = tool("stick_hid_arm", seconds=60)
    assert not err and r["armed_left_s"] >= 595 and not r["arm_sent"] and r["holders"] == ["stick-mcp"]
    assert client.hid()["armed_left_s"] >= 595


def test_arm_busy_when_exclusive(cli, tool, client):
    ex = SharedHid("solo", client, keepalive=False, mode="exclusive")
    ex.acquire(60)
    code, r = cli("hid-arm", "60")
    assert code == 1 and r["error"] == "busy" and r["holders"] == [{"holder": "solo", "mode": "exclusive"}]
    err, r = tool("stick_hid_arm", seconds=60)
    assert err and r["error"] == "busy" and "hid_holds" in r["next"]


def test_arm_bad_seconds(cli, client):
    code, r = cli("hid-arm", "0")
    assert code == 1 and r["error"] == "bad_seconds" and not client.hid()["armed"]


# ---- hid-send：按下的键记进登记 ----
def test_cli_send_shows_in_holds(cli, client):
    cli("hid-arm", "60")
    code, r = cli("hid-send", '[{"down":"Q"},{"press":"left"}]')
    assert code == 0 and r["ok"] and "share_error" not in r
    code, r = cli("hid-holds")
    h = next(x for x in r["holds"] if x["holder"] == "stick-cli")
    assert h["pid"] is None and h["mode"] == "shared" and h["held"] == {"keys": [Q], "buttons": 1}
    assert h["held_names"] == ["Q", "button:left"]
    code, text = cli("hid-holds", human=True)
    assert "stick-cli  一次性" in text and "按着 Q button:left" in text


def _arms(fake) -> int:
    return sum(1 for r in fake.dev.requests if r.split("?")[0] == "POST /v1/hid/arm")


def test_cli_send_without_own_arm_registers(cli, client, fake):
    """设备是别人解锁的（没走 hid-arm）：hid-send 之后按设备租约剩余登记，不 arm、不改剩余。"""
    ops.hid_arm(client, 40)
    arms = _arms(fake)
    code, r = cli("hid-send", '[{"down":"Q"}]')
    assert code == 0 and _arms(fake) == arms
    h = next(x for x in ops.hid_holds(client)["holds"] if x["holder"] == "stick-cli")
    assert h["held_names"] == ["Q"] and h["left_s"] <= 40


def test_cli_send_locked_records_nothing(cli, client):
    code, r = cli("hid-send", '[{"down":"Q"}]')
    assert code == 1 and r["error"] == "hid_locked" and ops.hid_holds(client)["holds"] == []


def test_cli_send_up_clears_held(cli, client):
    cli("hid-arm", "60")
    cli("hid-send", '[{"down":"Q"}]')
    cli("hid-send", '[{"up":"Q"}]')
    h = next(x for x in ops.hid_holds(client)["holds"] if x["holder"] == "stick-cli")
    assert h["held_names"] == []


# ---- hid-lock / stick_hid_lock：别人在用就不上锁 ----
def test_cli_lock_keeps_other(cli, client, fake, other):
    cli("hid-arm", "60")
    cli("hid-send", '[{"down":"Q"}]')
    assert _keys(client) == sorted([W, Q])
    code, r = cli("hid-lock")
    assert code == 0 and r["ok"] and r["locked"] is False and r["others"] == ["other"] and r["released"] == ["Q"]
    st = client.hid()
    assert st["armed"] and st["held"]["keys"] == [W]
    assert [h["holder"] for h in ops.hid_holds(client)["holds"]] == ["other"]
    other.send([{"tap": "F5"}])                   # 别人照常发，不用重拿
    assert other.lost == 0


def test_cli_lock_human_text(cli, other):
    cli("hid-arm", "60")
    cli("hid-send", '[{"down":"Q"}]')
    code, text = cli("hid-lock", human=True)
    assert code == 0 and "还有 other 在用，没上锁" in text and "Q" in text and "--force" in text


def test_cli_lock_force(cli, client, other):
    cli("hid-arm", "60")
    cli("hid-send", '[{"down":"Q"}]')
    code, r = cli("hid-lock", "--force")
    assert code == 0 and r["locked"] is True and r["forced"] and r["others"] == ["other"]
    st = client.hid()
    assert not st["armed"] and st["held"]["keys"] == []


def test_cli_lock_alone_locks(cli, client):
    cli("hid-arm", "60")
    cli("hid-send", '[{"down":"Q"}]')
    code, r = cli("hid-lock")
    assert code == 0 and r["ok"] and r["locked"] is True and "others" not in r and "fallback" not in r
    st = client.hid()
    assert not st["armed"] and st["held"]["keys"] == [] and st["stopped"] is None
    assert ops.hid_holds(client)["holds"] == []
    code, text = cli("hid-lock", human=True)       # 没借用过也照旧上锁
    assert code == 0 and text == "已松开并上锁"


def test_cli_lock_old_firmware_fallback(cli, client, monkeypatch):
    from stick.client import Client, StickError

    def gone(self):
        raise StickError("not_found", "/v1/hid/lock", 404)
    monkeypatch.setattr(Client, "hid_lock", gone)
    cli("hid-arm", "60")
    code, r = cli("hid-lock")
    assert code == 0 and r["locked"] and r["fallback"] == "disarm"


# ---- hid-release：全局的，有别人时提醒 ----
def test_cli_release_warns_about_others(cli, client, other):
    cli("hid-arm", "60")
    cli("hid-send", '[{"down":"Q"}]')
    code, r = cli("hid-release")
    assert code == 0 and r["others"] == ["other"] and "other" in r["warning"]
    assert _keys(client) == []                    # 语义不变：全部松开
    h = next(x for x in ops.hid_holds(client)["holds"] if x["holder"] == "stick-cli")
    assert h["held_names"] == []                  # 自己的按住表也清了


def test_cli_release_alone_no_warning(cli):
    cli("hid-arm", "60")
    code, r = cli("hid-release")
    assert code == 0 and "warning" not in r and "others" not in r


# ---- MCP ----
def test_mcp_lock_keeps_other(tool, client, other):
    tool("stick_hid_arm", seconds=60)
    err, r = tool("stick_hid_send", actions=[{"down": "Q"}])
    assert not err
    err, r = tool("stick_hid_holds")
    h = next(x for x in r["holds"] if x["holder"] == "stick-mcp")
    assert h["held_names"] == ["Q"] and h["pid"] is None
    err, r = tool("stick_hid_lock")
    assert not err and r["locked"] is False and r["others"] == ["other"] and r["released"] == ["Q"]
    assert "resume" not in r and "app_paused" not in r
    st = client.hid()
    assert st["armed"] and st["held"]["keys"] == [W]


def test_mcp_lock_force(tool, client, other):
    tool("stick_hid_arm", seconds=60)
    err, r = tool("stick_hid_lock", force=True)
    assert not err and r["locked"] and r["forced"] and r["others"] == ["other"]
    assert not client.hid()["armed"]


def test_mcp_lock_alone(tool, client):
    tool("stick_hid_arm", seconds=60)
    tool("stick_hid_send", actions=[{"down": "Q"}])
    err, r = tool("stick_hid_lock")
    assert not err and r["ok"] and r["locked"] and "others" not in r and "app_paused" not in r
    assert not client.hid()["armed"]


def test_cli_and_mcp_are_separate_holders(cli, tool, client):
    """命令行与 MCP 是两个持有者：MCP 还登记着时命令行的 hid-lock 不上锁。"""
    tool("stick_hid_arm", seconds=60)
    cli("hid-arm", "60")
    code, r = cli("hid-lock")
    assert r["locked"] is False and r["others"] == ["stick-mcp"]
    err, r = tool("stick_hid_lock")
    assert r["locked"] is True and not client.hid()["armed"]
