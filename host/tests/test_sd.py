"""TF 卡文件服务 /v1/sd*（docs/interfaces.md 第 9 节「TF 卡」）：客户端、ops、命令行、MCP 与假设备。"""
import asyncio
import hashlib
import json
import os

import pytest

from stick import ops
from stick.client import StickError
from stick.fake import SD_CHUNK_MAX


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _sd_reqs(fake, method: str) -> list[str]:
    return [r for r in fake.dev.requests if r.startswith(f"{method} /v1/sd?")]


# ---- 往返 ----
def test_roundtrip_multi_chunk(client, fake, tmp_path):
    data = os.urandom(600 * 1024)
    src = tmp_path / "big.bin"
    src.write_bytes(data)
    said = []
    r = ops.sd_put(client, str(src), "/media/big.bin", progress=said.append)
    assert r["ok"] and r["size"] == len(data) and r["seconds"] >= 0 and "kbps" in r
    puts = _sd_reqs(fake, "PUT")
    assert len(puts) == 3      # 256 + 256 + 88 KB
    assert "offset=0" in puts[0] and "final=1" not in puts[0] and "final=1" in puts[2]
    assert fake.dev.sd_files["/media/big.bin"] == data
    assert "/media/big.bin~" not in fake.dev.sd_files       # 改名后临时文件不在
    assert said and "100%" in said[-1]

    out = tmp_path / "got.bin"
    g = ops.sd_get(client, "/media/big.bin", str(out))
    assert g["ok"] and g["size"] == len(data) and g["resumed"] == 0 and g["saved"]
    assert _sha(out.read_bytes()) == _sha(data)
    assert not (tmp_path / "got.bin.part").exists()
    gets = _sd_reqs(fake, "GET")
    assert len(gets) == 3 and all(f"length={ops.SD_CHUNK}" in x for x in gets)


def test_get_into_dir_and_default_out(client, fake, tmp_path, monkeypatch):
    fake.dev.sd_files["/a/photo.jpg"] = b"\xff\xd8" + os.urandom(1000)
    fake.dev.sd_dirs.add("/a")
    r = ops.sd_get(client, "/a/photo.jpg", str(tmp_path))
    assert (tmp_path / "photo.jpg").read_bytes() == fake.dev.sd_files["/a/photo.jpg"]
    monkeypatch.setattr(ops, "out_dir", lambda: tmp_path / "out")
    r = ops.sd_get(client, "/a/photo.jpg")          # 不是文本：存 out/sd/<路径>
    assert "text" not in r and (tmp_path / "out" / "sd" / "a" / "photo.jpg").is_file()


def test_small_text_inline(client, fake):
    text = "你好，TF 卡"
    n = len(text.encode("utf-8"))
    r = client.sd_put_chunk("/notes/a.txt", text.encode("utf-8"))
    assert r == {"ok": True, "path": "/notes/a.txt", "size": n, "done": True}
    g = ops.sd_get(client, "/notes/a.txt")
    assert g["ok"] and g["text"] == text and "saved" not in g
    ls = ops.sd_ls(client, "/notes")
    assert ls["entries"] == [{"name": "a.txt", "dir": False, "size": n}]
    assert ls["total"] == fake.dev.sd_total and ls["used"] >= n


def test_empty_file_single_request(client, fake, tmp_path):
    src = tmp_path / "empty"
    src.write_bytes(b"")
    r = ops.sd_put(client, str(src), "/e/empty")
    assert r["size"] == 0 and fake.dev.sd_files["/e/empty"] == b""
    puts = _sd_reqs(fake, "PUT")
    assert len(puts) == 1 and "offset" not in puts[0] and "final" not in puts[0]
    assert ops.sd_get(client, "/e/empty")["text"] == ""


# ---- 续传 ----
def test_get_resume_from_part(client, fake, tmp_path):
    data = os.urandom(700 * 1024)
    fake.dev.sd_files["/v.bin"] = data
    out = tmp_path / "v.bin"
    (tmp_path / "v.bin.part").write_bytes(data[:300 * 1024])
    r = ops.sd_get(client, "/v.bin", str(out))
    assert r["resumed"] == 300 * 1024 and out.read_bytes() == data
    assert "offset=307200" in _sd_reqs(fake, "GET")[0]


def test_get_restart_when_part_bigger(client, fake, tmp_path):
    data = os.urandom(10 * 1024)
    fake.dev.sd_files["/s.bin"] = data
    out = tmp_path / "s.bin"
    (tmp_path / "s.bin.part").write_bytes(os.urandom(20 * 1024))    # 比远端大：不是同一份
    r = ops.sd_get(client, "/s.bin", str(out))
    assert r["resumed"] == 0 and out.read_bytes() == data


def test_get_io_error_then_resume(client, fake, tmp_path):
    data = os.urandom(600 * 1024)
    fake.dev.sd_files["/r.bin"] = data
    out = tmp_path / "r.bin"
    fake.dev.sd_fail_in = 2           # 第二块出 I/O 错
    with pytest.raises(StickError) as e:
        ops.sd_get(client, "/r.bin", str(out))
    assert e.value.code == "io_error" and e.value.status == 500
    assert (tmp_path / "r.bin.part").stat().st_size == ops.SD_CHUNK and not out.exists()
    assert client.info()["sd"] == {"present": False, "reason": "io_error"}
    r = ops.sd_get(client, "/r.bin", str(out))        # 下一个请求重挂，从 .part 续传
    assert r["resumed"] == ops.SD_CHUNK and out.read_bytes() == data
    assert client.info()["sd"]["present"] is True


# ---- 目录树 ----
def test_put_tree(client, fake, tmp_path):
    d = tmp_path / "site"
    (d / "img").mkdir(parents=True)
    (d / "index.html").write_text("<h1>hi</h1>", encoding="utf-8")
    (d / "img" / "a.png").write_bytes(os.urandom(300 * 1024))
    (d / ".git").mkdir()
    (d / ".git" / "HEAD").write_text("x", encoding="utf-8")
    r = ops.sd_put(client, str(d), "/www/")
    assert r["ok"] and r["path"] == "/www"
    assert [f["path"] for f in r["files"]] == ["/www/img/a.png", "/www/index.html"]
    assert r["bytes"] == 300 * 1024 + 11
    assert fake.dev.sd_files["/www/img/a.png"] == (d / "img" / "a.png").read_bytes()
    assert not any(".git" in f for f in fake.dev.sd_files)
    assert {"name": "img", "dir": True} in ops.sd_ls(client, "/www")["entries"]
    r = ops.sd_put(client, str(d), "/")
    assert "/index.html" in fake.dev.sd_files


def test_put_missing_local(client, tmp_path):
    with pytest.raises(StickError) as e:
        ops.sd_put(client, str(tmp_path / "nope"), "/x")
    assert e.value.code == "not_found"


# ---- bad_offset ----
def test_bad_offset_carries_size(client):
    client.sd_put_chunk("/b.bin", b"abc", offset=0)
    with pytest.raises(StickError) as e:
        client.sd_put_chunk("/b.bin", b"def", offset=10)
    assert e.value.status == 409 and e.value.code == "bad_offset" and e.value.data["size"] == 3
    r = client.sd_put_chunk("/b.bin", b"def", offset=3, final=True)
    assert r == {"ok": True, "path": "/b.bin", "size": 6, "done": True}
    data, total = client.sd_get_chunk("/b.bin", 2, 3)
    assert data == b"cde" and total == 6
    with pytest.raises(StickError) as e:
        client.sd_get_chunk("/b.bin", 7)
    assert e.value.status == 416 and e.value.code == "bad_offset"


def test_put_recovers_from_bad_offset(client, fake, tmp_path, monkeypatch):
    """一块写进去了但回复丢了、主机重发：设备回 bad_offset 带现在的大小，主机从那里接着传。"""
    data = os.urandom(600 * 1024)
    src = tmp_path / "d.bin"
    src.write_bytes(data)
    real = client.sd_put_chunk
    calls = []

    def flaky(path, chunk, offset=None, final=False):
        calls.append(offset)
        if len(calls) == 2:
            real(path, chunk, offset=offset, final=final)     # 写进去了……
        return real(path, chunk, offset=offset, final=final)  # ……又重发一次 → bad_offset

    monkeypatch.setattr(client, "sd_put_chunk", flaky)
    r = ops.sd_put(client, str(src), "/d.bin")
    assert r["ok"] and fake.dev.sd_files["/d.bin"] == data
    assert calls == [0, ops.SD_CHUNK, 2 * ops.SD_CHUNK]


def test_chunk_too_large(client):
    with pytest.raises(StickError) as e:
        client.sd_put_chunk("/big", b"\0" * (SD_CHUNK_MAX + 1), offset=0)
    assert e.value.status == 413 and e.value.code == "too_large"


def test_no_space(client, fake):
    fake.dev.sd_total = 100
    with pytest.raises(StickError) as e:
        client.sd_put_chunk("/x", b"\0" * 200)
    assert e.value.status == 507 and e.value.code == "no_space"


# ---- 没卡 ----
def test_no_card(client, fake):
    fake.dev.sd_present = False
    with pytest.raises(StickError) as e:
        ops.sd_ls(client)
    assert e.value.code == "no_card" and e.value.status == 503 and "没检测到卡" in e.value.message
    with pytest.raises(StickError) as e:
        ops.sd_get(client, "/a.txt")
    assert e.value.code == "no_card" and "再试" in e.value.message    # 2 秒内不再试
    assert client.info()["sd"] == {"present": False, "reason": "no_card"}
    fake.dev.sd_present, fake.dev.sd_retry_s = True, 0
    assert ops.sd_ls(client)["ok"]


def test_not_fat(client, fake):
    fake.dev.sd_mounted, fake.dev.sd_fat = False, False
    with pytest.raises(StickError) as e:
        ops.sd_ls(client)
    assert e.value.code == "no_card" and "FAT" in e.value.message
    assert client.info()["sd"]["reason"] == "not_fat"


# ---- 路径 ----
@pytest.mark.parametrize("path", ["a", "/a/../b", "/a//b", "/a\\b", "/a:b", "/a*b", "/a?b", '/a"b', "/a<b",
                                  "/a>b", "/a|b", "/a\x01b", "/a\x7fb", "/" + "x" * 160, "/" + "卡" * 54])
def test_bad_path_local(client, path):
    with pytest.raises(StickError) as e:
        ops.sd_ls(client, path)
    assert e.value.code == "bad_path"


def test_path_limits(client, fake):
    ok = "/" + "x" * 159          # 正好 160 字节
    assert ops.check_sd_path(ok) == ok
    client.sd_put_chunk(ok, b"1")
    assert ok in fake.dev.sd_files
    for bad in ("/a:b", "/" + "x" * 160, "/a//b"):
        with pytest.raises(StickError) as e:
            client.sd_list(bad)
        assert e.value.status == 400 and e.value.code == "bad_path", bad


def test_dir_errors(client, fake):
    client.sd_put_chunk("/d/f.txt", b"x")
    with pytest.raises(StickError) as e:
        client.sd_get_chunk("/d")
    assert e.value.status == 400 and e.value.code == "is_dir"
    with pytest.raises(StickError) as e:
        client.sd_get_chunk("/d/nope")
    assert e.value.status == 404 and e.value.code == "not_found"
    with pytest.raises(StickError) as e:
        ops.sd_rm(client, "/")
    assert e.value.code == "bad_path"


# ---- 删除 ----
def test_rm_recursive(client, fake):
    client.sd_put_chunk("/t/a/1.txt", b"1")
    client.sd_put_chunk("/t/2.txt", b"2")
    with pytest.raises(StickError) as e:
        ops.sd_rm(client, "/t")
    assert e.value.status == 409 and e.value.code == "not_empty"
    assert ops.sd_rm(client, "/t/2.txt") == {"ok": True, "path": "/t/2.txt"}
    assert ops.sd_rm(client, "/t", recursive=True)["ok"]
    assert not fake.dev.sd_files and fake.dev.sd_dirs == {"/"}
    with pytest.raises(StickError) as e:
        ops.sd_rm(client, "/t")
    assert e.value.code == "not_found"


def test_list_truncated(client, fake):
    for i in range(300):
        fake.dev.sd_files[f"/many/{i:03d}"] = b""
    fake.dev.sd_dirs.add("/many")
    r = ops.sd_ls(client, "/many")
    assert len(r["entries"]) == 256 and r["truncated"] is True


def test_rescue_has_no_sd(fake, key, client):
    import time

    from stick.client import Client

    client.boot("rescue")
    time.sleep(0.6)
    with pytest.raises(StickError) as e:
        Client(fake.url, key, timeout=5).sd_list("/")
    assert e.value.status == 404
    assert "sd" not in Client(fake.url, key, timeout=5).info()


# ---- info 一行 ----
def test_info_line(fake, key, capsys):
    from stick.cli import h_info, main, sd_line

    assert sd_line({"present": True, "kind": "SDHC/SDXC", "total": 4_327_473_152, "used": 1_258_291}) \
        == "TF 卡 SDHC/SDXC 4.03 GB · 已用 1.2 MB / 4.03 GB"
    assert sd_line({"present": False, "reason": "no_card"}) == "TF 卡 没插"
    assert "不是 FAT" in sd_line({"present": False, "reason": "not_fat"})
    assert main(["--url", fake.url, "--key", key.hex(), "info"]) == 0
    assert "TF 卡 SDHC/SDXC 3.75 GB · 已用 0 B / 3.75 GB" in capsys.readouterr().out
    fake.dev.sd_present = False
    assert main(["--url", fake.url, "--key", key.hex(), "info"]) == 0
    assert "TF 卡 没插" in capsys.readouterr().out
    assert "TF 卡" not in h_info({"fw": {}, "ota": {}, "wifi": {}})


# ---- 命令行 ----
def test_cli_sd(fake, key, tmp_path, capsys):
    from stick.cli import main

    base = ["--url", fake.url, "--key", key.hex()]
    src = tmp_path / "big.bin"
    data = os.urandom(600 * 1024)
    src.write_bytes(data)
    assert main(base + ["sd", "put", str(src), "/x/big.bin"]) == 0
    cap = capsys.readouterr()
    assert "614400 字节 → /x/big.bin" in cap.out and "上传 /x/big.bin" in cap.err and "100%" in cap.err
    assert main(base + ["--json", "sd", "ls", "/x"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["entries"] == [{"name": "big.bin", "dir": False, "size": len(data)}]
    dst = tmp_path / "back.bin"
    assert main(base + ["--json", "sd", "get", "/x/big.bin", str(dst)]) == 0
    cap = capsys.readouterr()
    assert json.loads(cap.out)["size"] == len(data) and cap.err == "" and dst.read_bytes() == data
    assert main(base + ["--json", "sd", "rm", "/x"]) == 1
    assert json.loads(capsys.readouterr().out)["error"] == "not_empty"
    assert main(base + ["sd", "rm", "-r", "/x"]) == 0
    assert "已删 /x" in capsys.readouterr().out


# ---- MCP ----
def test_mcp_sd(fake, key, tmp_path):
    from mcp import Client as McpClient

    from stick.mcp_server import mcp

    src = tmp_path / "a.txt"
    src.write_text("卡上的字", encoding="utf-8")
    auth = {"url": fake.url, "key": key.hex()}

    async def go():
        async with McpClient(mcp) as c:
            names = {t.name for t in (await c.list_tools()).tools}
            assert {"stick_sd_ls", "stick_sd_get", "stick_sd_put", "stick_sd_rm"} <= names
            put = await c.call_tool("stick_sd_put", {"local": str(src), "path": "/m/a.txt", **auth})
            get = await c.call_tool("stick_sd_get", {"path": "/m/a.txt", **auth})
            fake.dev.sd_present = False
            bad = await c.call_tool("stick_sd_ls", {"path": "/", **auth})
            return put, get, bad

    put, get, bad = asyncio.run(go())

    def js(res):
        return json.loads(next(x for x in res.content if x.type == "text").text)

    assert not put.is_error and js(put)["size"] == 12
    assert js(get)["text"] == "卡上的字"
    assert bad.is_error and js(bad)["error"] == "no_card"
