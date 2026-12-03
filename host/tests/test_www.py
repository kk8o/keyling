"""stick www build / push / status 与假设备的静态托管（docs/web.md 第 5 节）。"""
import gzip
import hashlib
import http.client
import json
import shutil
import urllib.parse

import pytest

from stick import webops
from stick.cli import main
from stick.client import StickError


def make_dist(d, version="1.0.0", files=None):
    """造一个 web/dist：<路径>.gz 与 manifest.json（docs/web.md 第 5 节的格式）。"""
    files = files or {"index.html": b"<!doctype html><title>stick</title>",
                      "assets/app-1A2B3C4D.js": b"console.log('hi')", "llms.txt": "说明\n".encode()}
    man = {"version": version, "api": 1, "built": "2026-12-01T10:00:00", "files": {}}
    for p, body in files.items():
        gz = gzip.compress(body, 9)
        f = d / f"{p}.gz"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(gz)
        man["files"][p] = {"sha256": hashlib.sha256(body).hexdigest(), "size": len(body), "gz": len(gz)}
    (d / "manifest.json").write_text(json.dumps(man, ensure_ascii=False), encoding="utf-8")
    return man


def get(url, path, headers=None):
    u = urllib.parse.urlsplit(url)
    c = http.client.HTTPConnection(u.hostname, u.port, timeout=5)
    c.request("GET", path, headers=headers or {})
    r = c.getresponse()
    body = r.read()
    c.close()
    return r.status, {k.lower(): v for k, v in r.getheaders()}, body


def test_fallback_page_and_info_without_www(fake, client):
    st, h, body = get(fake.url, "/")
    assert st == 200 and h["content-type"].startswith("text/html") and "stick www push" in body.decode()
    assert client.info()["www"] is None
    assert get(fake.url, "/nope.js")[0] == 404


def test_push_plain_wheel(fake, client, tmp_path):
    """安装包（清单里 plain）原样推、原样发：pip / uv 不解 gzip。"""
    man = make_dist(tmp_path)
    whl = b"PK\x03\x04fake-wheel" * 100
    (tmp_path / "sdk").mkdir()
    (tmp_path / "sdk" / "stick-0.1.0-py3-none-any.whl").write_bytes(whl)
    man["files"]["sdk/stick-0.1.0-py3-none-any.whl"] = {"sha256": hashlib.sha256(whl).hexdigest(), "size": len(whl),
                                                         "gz": None, "plain": True}
    (tmp_path / "manifest.json").write_text(json.dumps(man), encoding="utf-8")
    r = webops.www_push(client, str(tmp_path))
    assert r["ok"] and r["uploaded"] == 5
    assert fake.dev.files["/www/sdk/stick-0.1.0-py3-none-any.whl"] == whl
    assert "/www/sdk/stick-0.1.0-py3-none-any.whl.gz" not in fake.dev.files
    st, h, body = get(fake.url, "/sdk/stick-0.1.0-py3-none-any.whl")
    assert st == 200 and body == whl and "content-encoding" not in h
    r2 = webops.www_push(client, str(tmp_path))                 # 再推一次：安装包不会被当成旧文件删掉
    assert "sdk/stick-0.1.0-py3-none-any.whl" not in r2["deleted"] and not r2["deleted"]


def test_push_serves_files(fake, client, tmp_path):
    man = make_dist(tmp_path)
    fake.dev.files["/www/old-DEADBEEF.js.gz"] = b"x"
    fake.dev.files["/www/stale/a.css.gz"] = b"x"
    fake.dev.mkdirs("/www/stale")
    said = []
    r = webops.www_push(client, str(tmp_path), progress=said.append)
    assert r["ok"] and r["uploaded"] == 4 and r["version"] == "1.0.0"
    assert sorted(r["deleted"]) == ["old-DEADBEEF.js.gz", "stale"]
    assert said[-1].startswith("[4/4] manifest.json") and "共" in said[0]
    assert set(f for f in fake.dev.files if f.startswith("/www/")) == {
        "/www/index.html.gz", "/www/assets/app-1A2B3C4D.js.gz", "/www/llms.txt.gz", "/www/manifest.json"}
    assert client.info()["www"] == {"version": "1.0.0", "api": 1}
    # 静态托管：gzip 原样发、类型按扩展名、带哈希的永久缓存、ETag 命中 304
    st, h, body = get(fake.url, "/")
    assert st == 200 and h["content-encoding"] == "gzip" and h["content-type"].startswith("text/html")
    assert gzip.decompress(body).startswith(b"<!doctype html>") and h["cache-control"] == "no-cache"
    etag = h["etag"]
    assert etag == f'"{man["files"]["index.html"]["sha256"][:16]}"'      # 同固件：sha256 前 16 位
    st, h, body = get(fake.url, "/", {"If-None-Match": etag})
    assert st == 304 and body == b""
    fake.dev.files["/www/llms.txt.gz"] += b"x"                             # 大小与清单不符（正在推送）：不发 ETag
    assert "etag" not in get(fake.url, "/llms.txt")[1]
    st, h, _ = get(fake.url, "/assets/app-1A2B3C4D.js")
    assert st == 200 and "immutable" in h["cache-control"] and h["content-type"].startswith("text/javascript")
    st, h, _ = get(fake.url, "/llms.txt?x=1")
    assert st == 200 and h["content-type"].startswith("text/plain") and h["cache-control"] == "no-cache"
    assert get(fake.url, "/../www/index.html")[0] == 404
    st, h, body = get(fake.url, "/manifest.json")          # 同固件：没有 .gz 就原样发（清单、安装包）
    assert st == 200 and "content-encoding" not in h and json.loads(body)["version"] == "1.0.0"
    # 配网期间 / 仍是配网页
    fake.dev.active["PROVISIONING"] = {"value": -1, "detail": "", "since_ms": 0}
    st, h, body = get(fake.url, "/")
    assert st == 200 and "配网" in body.decode() and "content-encoding" not in h


def test_status(fake, client, tmp_path):
    make_dist(tmp_path, "2.0.0")
    r = webops.www_status(client, str(tmp_path))
    assert r["local"]["version"] == "2.0.0" and r["device"] is None and r["same"] is False
    webops.www_push(client, str(tmp_path))
    r = webops.www_status(client, str(tmp_path))
    assert r["same"] is True and r["device"]["version"] == "2.0.0" and r["local"]["files"] == 3
    r = webops.www_status(client, str(tmp_path / "none"))
    assert r["local"] is None and "www build" in r["local_error"]


def test_manifest_checks(tmp_path, client):
    with pytest.raises(StickError) as e:
        webops.www_push(client, str(tmp_path))
    assert e.value.code == "not_found" and "www build" in e.value.message
    make_dist(tmp_path)
    (tmp_path / "llms.txt.gz").unlink()
    with pytest.raises(StickError) as e:
        webops.read_www_manifest(tmp_path)
    assert e.value.code == "bad_manifest" and "llms.txt" in e.value.message
    make_dist(tmp_path, files={"index.html": b"x", "../evil.js": b"y"})
    with pytest.raises(StickError) as e:
        webops.read_www_manifest(tmp_path)
    assert e.value.code == "bad_manifest"
    d2 = tmp_path / "long"
    d2.mkdir()
    make_dist(d2, files={"index.html": b"x", "a/" + "b" * 90 + ".js": b"y"})
    with pytest.raises(StickError) as e:
        webops.read_www_manifest(d2)
    assert e.value.code == "bad_path"


def test_build_without_script(tmp_path):
    with pytest.raises(StickError) as e:
        webops.www_build(root=tmp_path)
    assert e.value.code == "not_found" and "build.mjs" in e.value.message


@pytest.mark.skipif(not shutil.which("node"), reason="没有 node")
def test_build_runs_node(tmp_path):
    (tmp_path / "web" / "tools").mkdir(parents=True)
    (tmp_path / "web" / "tools" / "build.mjs").write_text(r"""
import {mkdirSync, writeFileSync} from 'node:fs';
import {gzipSync} from 'node:zlib';
mkdirSync('web/dist', {recursive: true});
const body = Buffer.from('<!doctype html>');
const gz = gzipSync(body, {level: 9});
writeFileSync('web/dist/index.html.gz', gz);
writeFileSync('web/dist/manifest.json', JSON.stringify({version: '9.9.9', api: 1, built: 'now',
  files: {'index.html': {sha256: 'x', size: body.length, gz: gz.length}}}));
console.log('built');
""", encoding="utf-8")
    r = webops.www_build(root=tmp_path)
    assert r["ok"] and r["version"] == "9.9.9" and r["files"] == 1 and r["tail"] == ["built"]
    (tmp_path / "web" / "tools" / "build.mjs").write_text("process.exit(3)", encoding="utf-8")
    with pytest.raises(StickError) as e:
        webops.www_build(root=tmp_path)
    assert e.value.code == "build_failed"


def test_cli(fake, key, tmp_path, capsys):
    make_dist(tmp_path, "3.1.0")
    base = ["--url", fake.url, "--key", key.hex()]
    assert main(base + ["www", "push", "--dir", str(tmp_path)]) == 0
    assert "已推设备网页 3.1.0" in capsys.readouterr().out
    assert main(base + ["--json", "www", "status", "--dir", str(tmp_path)]) == 0
    assert json.loads(capsys.readouterr().out)["same"] is True
    assert main(base + ["www", "status", "--dir", str(tmp_path)]) == 0
    assert "一致" in capsys.readouterr().out


def test_llms_zh_en_match():
    """web/src/llms.txt 与英文版 llms.en.txt 逐节对应：命令、代码块、接口一致，开头互相指（docs/web.md 第 5 节）。"""
    import re
    from pathlib import Path
    src = Path(__file__).resolve().parents[2] / "web" / "src"
    zh = (src / "llms.txt").read_text(encoding="utf-8")
    en = (src / "llms.en.txt").read_text(encoding="utf-8")
    assert "/llms.en.txt" in zh.split("##")[0] and "/llms.txt" in en.split("##")[0]
    assert zh.count("{{wheel}}") == en.count("{{wheel}}") == 4          # 主机工具：配对、试一下、stick-mcp、stick-sdk 的 --with
    assert zh.count("{{sdk_wheel}}") == en.count("{{sdk_wheel}}") == 1  # 软件层 SDK（12-03 起随设备网页）
    assert zh.count("\n## ") == en.count("\n## ") and zh.count("\n### ") == en.count("\n### ")
    cmds = lambda t: [l.strip().replace("<设备地址>", "<device-address>") for l in t.splitlines() if re.match(r"^ {7}\S", l)]
    assert cmds(zh) == cmds(en) and len(cmds(en)) == 3
    fence = lambda t: re.findall(r"```python\n(.*?)```", t, re.S)
    assert fence(zh) == fence(en) and fence(en)
    eps = lambda t: sorted(set(re.findall(r"`(?:GET|POST|PUT|DELETE)? ?(/v1/[a-z/]+)", t)))
    assert eps(zh) == eps(en)
    tools = lambda t: sorted(set(re.findall(r"`(stick_[a-z_]+)`", t)))
    assert tools(zh) == tools(en)
