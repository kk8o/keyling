"""日志黑匣子（docs/interfaces.md 第 9 节「日志黑匣子」）：列各次开机、取某次的日志，命令行与 MCP。"""
import asyncio
import json

import pytest

from stick import ops
from stick.client import StickError

B1, B2 = "d801ac74aaaaaaaa", "1234abcd00000000"


def _seed(fake):
    """三次开机：1 上电、2 崩溃后（1 崩了）、3 看门狗后（2 卡死），3 是当前这次。"""
    d = fake.dev
    d.seed_log(1, B1, "poweron", ["# 头 1", "I (1) a: one"])
    d.seed_log(2, B1, "panic", ["# 头 2", "I (1) a: two", "E (9) a: bad"])
    cur = d.seed_log(3, B2, "task_wdt", ["# 头 3", "I (1) a: three"])
    d.blackbox = {"state": "writing", "file": cur, "bytes": 30, "lost": 0}
    return cur


# ---- 列表 ----
def test_boots_list_and_ended(client, fake):
    _seed(fake)
    r = ops.log_boots(client)
    assert r["ok"] and r["current"] == 3 and r["blackbox"]["state"] == "writing"
    assert [b["n"] for b in r["boots"]] == [1, 2, 3]
    b1, b2, b3 = r["boots"]
    assert b1 == {"n": 1, "name": "000001-d801ac74-poweron.log", "path": "/stick/logs/000001-d801ac74-poweron.log",
                  "build": "d801ac74", "reason": "poweron", "cause": None,
                  "size": len("# 头 1\nI (1) a: one\n".encode()), "ended": "panic", "ended_cause": None,
                  "started_at": None, "started_from": None, "modified_at": None}   # 没有校时行、没有文件时间
    assert b2["ended"] == "task_wdt" and b3["ended"] == "running" and b3["build"] == "1234abcd"


def test_boots_last_not_current_is_null(client, fake):
    fake.dev.seed_log(7, B1, "sw")
    fake.dev.seed_log(8, B1, "brownout")
    fake.dev.blackbox = {"state": "waiting", "file": None, "bytes": 0, "lost": 0}
    r = ops.log_boots(client)
    assert r["current"] is None and [b["ended"] for b in r["boots"]] == ["brownout", None]


def test_boots_gap_means_unknown(client, fake):
    """编号 = 开机计数：5 之后跳到 8，说明 6、7 两次开机全程没卡，5 的结束方式不能拿 8 的开机原因。"""
    fake.dev.seed_log(5, B1, "poweron")
    fake.dev.seed_log(8, B1, "panic")
    fake.dev.seed_log(9, B1, "sw")
    fake.dev.blackbox = {"state": "waiting", "file": None, "bytes": 0, "lost": 0}
    b5, b8, b9 = ops.log_boots(client)["boots"]
    assert b5["ended"] is None and b5["unlogged_after"] == 2
    assert b8["ended"] == "sw" and "unlogged_after" not in b8 and b9["ended"] is None
    from stick.cli import h_boots
    assert "之后 2 次开机没有日志" in h_boots(ops.log_boots(client))


def test_boots_ignore_junk(client, fake):
    _seed(fake)
    d = fake.dev
    for name in ("000004-d801ac74-poweron.log~", "4-d801ac74-poweron.log", "000005-D801AC74-poweron.log",
                 "000006-d801ac7-poweron.log", "000007-d801ac74-Panic.log", "notes.txt", "000008-d801ac74-sw.txt"):
        d.sd_files[f"/stick/logs/{name}"] = b"x"
    d.sd_dirs.add("/stick/logs/000009-d801ac74-sw.log")     # 同名目录也不算
    assert [b["n"] for b in ops.log_boots(client)["boots"]] == [1, 2, 3]


def test_boots_sorted_by_number(client, fake):
    for n in (12, 3, 100):
        fake.dev.seed_log(n)
    assert [b["n"] for b in ops.log_boots(client)["boots"]] == [3, 12, 100]


def test_fake_blackbox_default(client, fake):
    assert client.info()["blackbox"] == {"state": "waiting", "file": None, "bytes": 0, "lost": 0}
    p = fake.dev.seed_log(5)
    bb = client.info()["blackbox"]
    assert bb["state"] == "writing" and bb["file"] == p and bb["bytes"] == len(fake.dev.sd_files[p])
    assert ops.log_boots(client)["current"] == 5


def test_no_card_empty_with_note(client, fake):
    fake.dev.sd_present = False
    r = ops.log_boots(client)
    assert r["ok"] and r["boots"] == [] and r["current"] is None and "TF 卡" in r["note"]
    assert r["blackbox"]["state"] == "waiting"
    with pytest.raises(StickError) as e:
        ops.log_boot(client, 0)
    assert e.value.code == "no_boot"


def test_no_dir_empty_with_note(client, fake):
    r = ops.log_boots(client)
    assert r["ok"] and r["boots"] == [] and "/stick/logs" in r["note"]


# ---- 取某次 ----
def test_boot_relative_and_absolute(client, fake):
    _seed(fake)
    r = ops.log_boot(client, 0)
    assert r["n"] == 3 and r["ended"] == "running" and r["lines"] == ["# 头 3", "I (1) a: three"]
    assert "saved" not in r and "truncated" not in r
    r = ops.log_boot(client, -1)
    assert r["n"] == 2 and r["ended"] == "task_wdt" and r["lines"][-1] == "E (9) a: bad"
    assert r["size"] == len(fake.dev.sd_files[r["path"]])
    assert ops.log_boot(client, -2)["n"] == 1
    assert ops.log_boot(client, 1)["reason"] == "poweron"


def test_boot_zero_without_current_is_newest(client, fake):
    fake.dev.seed_log(4)
    fake.dev.seed_log(9)
    fake.dev.blackbox = {"state": "waiting", "file": None, "bytes": 0, "lost": 0}
    assert ops.log_boot(client, 0)["n"] == 9 and ops.log_boot(client, -1)["n"] == 4


def test_no_boot(client, fake):
    _seed(fake)
    with pytest.raises(StickError) as e:
        ops.log_boot(client, 42)
    assert e.value.code == "no_boot" and "42" in e.value.message and "000001–000003" in e.value.message
    with pytest.raises(StickError) as e:
        ops.log_boot(client, -3)
    assert e.value.code == "no_boot" and "往前只有 2 次" in e.value.message
    with pytest.raises(StickError) as e:
        ops.log_boot(client, 0, tail=0)
    assert e.value.code == "bad_args"


def test_tail(client, fake):
    _seed(fake)
    r = ops.log_boot(client, 2, tail=2)
    assert r["lines"] == ["I (1) a: two", "E (9) a: bad"] and r["n"] == 2
    assert ops.log_boot(client, 2, tail=50)["lines"] == ["# 头 2", "I (1) a: two", "E (9) a: bad"]


def test_tail_reads_only_the_end(client, fake):
    lines = [f"I ({i}) big: 第 {i} 行 " + "x" * 80 for i in range(12000)]     # 约 1.1 MB
    fake.dev.seed_log(1, text=lines)
    fake.dev.requests.clear()
    r = ops.log_boot(client, 1, tail=3)
    assert r["lines"] == lines[-3:]
    gets = [x for x in fake.dev.requests if x.startswith("GET /v1/sd?")]
    assert len(gets) == 1          # 一块就够，不把整个文件读下来（这是当前这次：开机时刻按运行时长推，不读开头）


def test_tail_across_chunks(client, fake):
    lines = [f"I ({i}) big: " + "y" * 100 for i in range(6000)]              # 约 700 KB
    fake.dev.seed_log(1, text=lines)
    r = ops.log_boot(client, 1, tail=4000)
    assert r["lines"] == lines[-4000:]


def test_large_saved_and_truncated(client, fake, tmp_path, monkeypatch):
    monkeypatch.setattr(ops, "out_dir", lambda: tmp_path / "out")
    lines = [f"I ({i}) big: 第 {i} 行 " + "z" * 60 for i in range(9000)]      # > 512 KB，多块
    p = fake.dev.seed_log(2, B1, "panic", lines)
    data = fake.dev.sd_files[p]
    assert len(data) > ops.LOG_INLINE_MAX
    r = ops.log_boot(client, 2)
    assert r["truncated"] is True and r["lines"] == lines[-200:] and r["size"] == len(data)
    saved = tmp_path / "out" / "logs" / "000002-d801ac74-panic.log"
    assert saved.read_bytes() == data and r["saved"].endswith("000002-d801ac74-panic.log")


def test_small_with_out_saves_all(client, fake, tmp_path):
    _seed(fake)
    r = ops.log_boot(client, 1, out=str(tmp_path))
    assert r["lines"] == ["# 头 1", "I (1) a: one"] and "truncated" not in r
    assert (tmp_path / "000001-d801ac74-poweron.log").read_text(encoding="utf-8") == "# 头 1\nI (1) a: one\n"


def test_growing_current_file_is_snapshot(client, fake, monkeypatch, tmp_path):
    """当前这次的文件边读边长：只读到第一块回复时的大小，不报 changed。"""
    monkeypatch.setattr(ops, "out_dir", lambda: tmp_path / "out")
    lines = [f"I ({i}) g: " + "w" * 100 for i in range(6000)]
    p = fake.dev.seed_log(3, text=lines)
    real = client.sd_get_chunk
    data0 = fake.dev.sd_files[p]

    def grow(path, offset=0, length=None):
        r = real(path, offset, length)
        fake.dev.sd_files[p] += b"I (9) g: more\n"
        return r

    monkeypatch.setattr(client, "sd_get_chunk", grow)
    r = ops.log_boot(client, 3, out=None)
    assert r["size"] == len(data0) and r["lines"][-1] == lines[-1]


# ---- 命令行 ----
def test_cli_boots_table(fake, key, capsys):
    from stick.cli import ended_text, main

    _seed(fake)
    fake.dev.seed_log(4, B2, "brownout")      # 编号比当前大的不是当前：结束方式未知
    base = ["--url", fake.url, "--key", key.hex()]
    assert main(base + ["logs", "--boots"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0].split() == ["编号", "开机时刻", "构建", "大小", "开机原因", "结束方式"]
    assert out[1].split()[:3] == ["000001", "-", "d801ac74"] and out[1].split()[-1] == "崩溃"
    assert out[2].split()[-1] == "看门狗" and out[3].split()[-1] == "运行中" and out[4].split()[-1] == "未知"
    assert "B" in out[1]
    assert [ended_text(x) for x in ("poweron", "sw", "brownout", "int_wdt", "wdt", "deepsleep", None)] == \
        ["断电", "软件重启", "欠压", "看门狗", "看门狗", "deepsleep", "未知"]
    assert ended_text("sw_ota") == ended_text("sw", "ota") == "软件重启（OTA 更新）"
    assert ended_text("int_wdt_crash_test") == "看门狗（崩溃演练）"
    fake.dev.sd_present = False
    assert main(base + ["logs", "--boots"]) == 0
    assert "TF 卡" in capsys.readouterr().out


def test_cli_boot_negative_and_tail(fake, key, capsys):
    from stick.cli import build_parser, main

    a = build_parser().parse_args(["logs", "--boot", "-1", "--tail", "5"])
    assert a.boot == -1 and a.tail == 5 and not a.follow
    _seed(fake)
    base = ["--url", fake.url, "--key", key.hex()]
    assert main(base + ["logs", "--boot", "-1"]) == 0
    assert capsys.readouterr().out.splitlines() == ["# 头 2", "I (1) a: two", "E (9) a: bad"]
    assert main(base + ["--json", "logs", "--boot", "-1", "--tail", "1"]) == 0
    r = json.loads(capsys.readouterr().out)
    assert r["n"] == 2 and r["lines"] == ["E (9) a: bad"]
    assert main(base + ["--json", "logs", "--boot", "99"]) == 1
    assert json.loads(capsys.readouterr().out)["error"] == "no_boot"


@pytest.mark.parametrize("args", [["--boot", "0", "-f"], ["--boots", "-f"], ["--boots", "--boot", "1"],
                                  ["--boots", "--tail", "3"], ["--tail", "3"], ["--boot", "0", "--since", "5"]])
def test_cli_bad_combos(fake, key, capsys, args):
    from stick.cli import main

    assert main(["--url", fake.url, "--key", key.hex(), "--json", "logs"] + args) == 1
    assert json.loads(capsys.readouterr().out)["error"] == "bad_args"


def test_cli_plain_logs_unchanged(fake, key, capsys):
    from stick.cli import main

    assert main(["--url", fake.url, "--key", key.hex(), "--json", "logs", "--max", "3"]) == 0
    r = json.loads(capsys.readouterr().out)
    assert r["ok"] and "boot" in r and len(r["lines"]) <= 3


def test_cli_saved_hint(fake, key, capsys, tmp_path, monkeypatch):
    from stick.cli import main

    monkeypatch.setattr(ops, "out_dir", lambda: tmp_path / "out")
    fake.dev.seed_log(1, text=[f"I ({i}) big: " + "q" * 100 for i in range(6000)])
    assert main(["--url", fake.url, "--key", key.hex(), "logs", "--boot", "1"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert len(out) == 201 and "只列最后 200 行" in out[-1] and "000001-a0a0a0a0-poweron.log" in out[-1]


# ---- MCP ----
def test_mcp_params(fake, key):
    from mcp import Client as McpClient

    from stick.mcp_server import mcp

    _seed(fake)
    auth = {"url": fake.url, "key": key.hex()}

    async def go():
        async with McpClient(mcp) as c:
            tool = next(t for t in (await c.list_tools()).tools if t.name == "stick_logs")
            boots = await c.call_tool("stick_logs", {"boots": True, **auth})
            prev = await c.call_tool("stick_logs", {"boot": -1, "tail": 1, **auth})
            bad = await c.call_tool("stick_logs", {"boot": 0, "follow_seconds": 1, **auth})
            live = await c.call_tool("stick_logs", {"max": 2, **auth})
            return tool, boots, prev, bad, live

    tool, boots, prev, bad, live = asyncio.run(go())

    def js(res):
        return json.loads(next(x for x in res.content if x.type == "text").text)

    props = tool.input_schema["properties"]
    assert {"boot", "boots", "tail"} <= set(props) and "boot=-1" in tool.description
    assert not boots.is_error and [b["ended"] for b in js(boots)["boots"]] == ["panic", "task_wdt", "running"]
    assert js(prev)["n"] == 2 and js(prev)["lines"] == ["E (9) a: bad"]
    assert bad.is_error and js(bad)["error"] == "bad_args"
    assert not live.is_error and "boot" in js(live)
