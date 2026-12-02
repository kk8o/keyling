import json
import time

import pytest

from stick import ops
from stick.client import Client, StickError


def _app(tmp_path, app_id="clock", main='print("hello")\napp.emit({"n": 1})\n', manifest=None, extra=None):
    d = tmp_path / app_id
    d.mkdir(parents=True, exist_ok=True)
    m = manifest if manifest is not None else {"id": app_id, "name": "时钟", "version": "0.1.0", "main": "main.lua"}
    (d / "manifest.json").write_text(json.dumps(m, ensure_ascii=False), encoding="utf-8")
    (d / "main.lua").write_text(main, encoding="utf-8")
    for name, text in (extra or {}).items():
        (d / name).parent.mkdir(parents=True, exist_ok=True)
        (d / name).write_text(text, encoding="utf-8")
    return d


# ---- push / start ----
def test_push_and_start(client, fake, tmp_path):
    d = _app(tmp_path, extra={"lib/util.lua": "return {}", ".hidden": "x"})
    r = ops.push(client, str(d), settle=0)
    assert r["ok"], r
    assert r["uploaded"][-1] == "manifest.json" and "lib/util.lua" in r["uploaded"] and ".hidden" not in r["uploaded"]
    assert r["start"] == {"ok": True, "running": "clock"} and r["state"] == "running"
    assert any("app:clock: hello" in t for t in r["logs"])
    assert [e["data"] for e in r["events"]] == [{"n": 1}]
    assert fake.dev.files["/apps/clock/lib/util.lua"] == b"return {}"
    apps = ops.apps_list(client)
    assert apps["running"] == "clock" and apps["apps"][0]["name"] == "时钟"


def test_push_deletes_stale(client, fake, tmp_path):
    d = _app(tmp_path, extra={"old.lua": "x", "assets/a.bin": "y"})
    ops.push(client, str(d), start=False)
    (d / "old.lua").unlink()
    (d / "assets" / "a.bin").unlink()
    (d / "assets").rmdir()
    r = ops.push(client, str(d), start=False)
    assert sorted(r["deleted"]) == ["assets", "old.lua"]
    assert set(fake.dev.files) == {"/apps/clock/manifest.json", "/apps/clock/main.lua"}
    assert "/apps/clock/assets" not in fake.dev.dirs


def test_push_top_level_error(client, tmp_path):
    d = _app(tmp_path, main='print("a")\nerror("boom")\n')
    r = ops.push(client, str(d), settle=0)
    assert not r["ok"] and r["error"] == "app_error" and "boom" in r["message"]
    assert r["state"] == "error" and any("boom" in t for t in r["errors"])


@pytest.mark.parametrize("manifest, word", [
    ({"id": "other"}, "不一致"),
    ({"id": "Bad"}, "[a-z0-9_-]"),
    ({"id": "clock", "main": "nope.lua"}, "入口"),
    ({"id": "clock", "perms": ["net"]}, "perms"),
])
def test_push_bad_manifest(client, tmp_path, manifest, word):
    d = _app(tmp_path, manifest=manifest)
    with pytest.raises(StickError) as e:
        ops.push(client, str(d))
    assert e.value.code == "bad_manifest" and word in e.value.message


def test_push_reserved_id(client, tmp_path):
    d = _app(tmp_path, app_id="_mine")
    with pytest.raises(StickError) as e:
        ops.push(client, str(d))
    assert e.value.code == "bad_manifest"


def test_start_missing(client):
    with pytest.raises(StickError) as e:
        ops.start(client, "ghost")
    assert e.value.status == 404 and e.value.code == "no_app"


def test_stop_auto_rm(client, fake, key, tmp_path):
    ops.push(client, str(_app(tmp_path)), settle=0)
    assert ops.stop(client)["ok"] and ops.apps_list(client)["running"] is None
    with pytest.raises(StickError) as e:
        ops.auto(client, "_try")
    assert e.value.code == "bad_id"
    assert ops.auto(client, "clock")["auto"] == "clock"
    client.reboot()
    time.sleep(0.6)
    c = Client(fake.url, key, timeout=5)
    assert ops.apps_list(c)["running"] == "clock"  # 自启动
    assert c.info()["apps"]["auto"] == "clock"
    ops.rm_app(c, "clock")
    st = ops.apps_list(c)
    assert st["apps"] == [] and st["auto"] is None and st["running"] is None


def test_msg(client, fake, tmp_path):
    with pytest.raises(StickError) as e:
        ops.msg(client, '{"x":1}')
    assert e.value.status == 409 and e.value.code == "no_app_running"
    ops.push(client, str(_app(tmp_path)), settle=0)
    with pytest.raises(StickError) as e:                 # 没注册 app.on_message：409 no_handler，说清怎么写
        ops.msg(client, '{"x":1}')
    assert e.value.status == 409 and e.value.code == "no_handler" and "app.on_message" in e.value.message
    assert e.value.data["app"] == "clock" and fake.dev.messages == []
    ops.push(client, str(_app(tmp_path, main='app.on_message(function(d) print(d) end)\n')), settle=0)
    assert ops.msg(client, '{"x":1}')["ok"]
    assert fake.dev.messages == [{"x": 1}]
    ops.push(client, str(_app(tmp_path, main='app.on_message(function(d) end)\nerror("boom")\n')), settle=0)
    with pytest.raises(StickError) as e:                 # 应用出错停着：409 app_error，带报错与重启办法
        ops.msg(client, '{"x":2}')
    assert e.value.code == "app_error" and "boom" in e.value.message and "stick start clock" in e.value.message
    fake.dev.msg_checks = False                          # 旧固件：照样回 ok
    assert ops.msg(client, '{"x":3}')["ok"]


def test_events_since_and_follow(client, fake):
    for i in range(3):
        fake.dev.emit("clock", i)
    r = ops.events(client)
    assert [e["data"] for e in r["events"]] == [0, 1, 2] and r["next"] == 3
    assert ops.events(client, since=3)["events"] == []
    assert ops.events(client, since=1, max_n=1)["events"][0]["data"] == 1
    gen = ops.follow_events(client, since=3, poll=0.05)
    fake.dev.emit("clock", "later")
    assert next(gen)["data"] == "later"


# ---- try / eval / ui ----
def test_try_code(client, fake, tmp_path):
    snap = tmp_path / "try.png"
    r = ops.try_(client, code='print("hi")\napp.emit("done")', seconds=0.1, snap_path=str(snap))
    assert r["ok"] and r["id"] == "_try" and r["state"] == "running"
    assert [e["data"] for e in r["events"]] == ["done"]
    assert any("app:_try: hi" in t for t in r["logs"])
    assert snap.read_bytes()[:4] == b"\x89PNG" and r["snap"]
    m = json.loads(fake.dev.files["/apps/_try/manifest.json"])
    assert m["id"] == "_try" and m["perms"] == []


def test_try_file_with_hid_and_error(client, fake, tmp_path):
    f = tmp_path / "t.lua"
    f.write_text('error("bad thing")\n', encoding="utf-8")
    fake.dev.files["/apps/_try/stale.lua"] = b"x"
    r = ops.try_(client, file=str(f), seconds=0, snap_path=False, hid=True)
    assert not r["ok"] and r["error"] == "app_error" and "bad thing" in r["message"]
    assert "/apps/_try/stale.lua" not in fake.dev.files
    assert json.loads(fake.dev.files["/apps/_try/manifest.json"])["perms"] == ["hid"]
    with pytest.raises(StickError):
        ops.try_(client, seconds=0)


def test_eval(client):
    r = ops.eval_(client, 'return {"a": [1, 2]}')
    assert r == {"ok": True, "result": {"a": [1, 2]}, "prints": []}
    assert ops.eval_(client, "return nil")["result"] is None
    r = ops.eval_(client, "return 1+1")
    assert r["ok"] is False and r["error"] == "lua_error"


def test_ui(client):
    assert ops.ui_tree(client)["tree"][0]["y"] == 24     # 状态栏 24 px，应用区 320×148
    assert ops.ui_tree(client)["tree"][0]["h"] == 148
    assert ops.ui_tree(client, "top")["tree"][0]["h"] == 24
    assert [n["layer"] for n in ops.ui_tree(client, "all")["tree"]] == ["app", "top", "sys"]
    with pytest.raises(StickError):
        ops.ui_tree(client, "nope")


# ---- 文件 ----
def test_fs_roundtrip(client, fake, tmp_path):
    src = tmp_path / "a.txt"
    src.write_text("你好", encoding="utf-8")
    r = ops.fs_put(client, str(src), "/data/x/a.txt")
    assert r["ok"] and r["size"] == 6
    assert ops.fs_get(client, "/data/x/a.txt")["text"] == "你好"
    ls = ops.fs_ls(client, "/data/x")
    assert ls["entries"] == [{"name": "a.txt", "dir": False, "size": 6}] and ls["used"] >= 6
    assert {"name": "x", "dir": True} in ops.fs_ls(client, "/data")["entries"]
    fake.dev.files["/data/x/b.bin"] = b"\xff\xfe\x00"
    out = tmp_path / "b.bin"
    r = ops.fs_get(client, "/data/x/b.bin", str(out))
    assert out.read_bytes() == b"\xff\xfe\x00" and r["saved"]
    with pytest.raises(StickError) as e:
        ops.fs_rm(client, "/data/x")
    assert e.value.code == "not_empty"
    ops.fs_rm(client, "/data/x", recursive=True)
    with pytest.raises(StickError) as e:
        ops.fs_get(client, "/data/x/a.txt")
    assert e.value.status == 404 and e.value.code == "not_found"


@pytest.mark.parametrize("path", ["apps", "/apps/../x", "/a//b", "/a\\b", "/" + "x" * 96])
def test_fs_bad_path_local(client, path):
    with pytest.raises(StickError) as e:
        ops.fs_ls(client, path)
    assert e.value.code == "bad_path"


def test_fs_bad_path_device(client):
    with pytest.raises(StickError) as e:
        client.fs_list("/a//b")
    assert e.value.status == 400 and e.value.code == "bad_path"


def test_fonts_push(client, fake, tmp_path):
    with pytest.raises(StickError) as e:
        ops.fonts_push(client, str(tmp_path))
    assert e.value.code == "not_found" and "gen_appfont" in e.value.message
    assert client.info()["apps"]["fonts"] == []
    # 设备上留着旧的 lv_binfont 字库（只有 14 号那份）：推新字库时删掉，没有的跳过
    client.fs_put("/fonts/cjk14.bin", b"\1" * 100)
    (tmp_path / "cjk.ttf").write_bytes(b"\2" * 300)
    r = ops.fonts_push(client, str(tmp_path))
    assert r["ok"] and r["reboot_needed"] and r["files"] == [{"name": "cjk.ttf", "size": 300}]
    assert r["removed"] == ["cjk14.bin"]
    assert len(fake.dev.files["/fonts/cjk.ttf"]) == 300
    assert not any(p.endswith(".bin") for p in fake.dev.files if p.startswith("/fonts/"))
    assert client.info()["apps"]["fonts"] == [20, 24, 32, 48]
    # 再推一次：旧字库已不在，照常成功
    assert ops.fonts_push(client, str(tmp_path))["removed"] == []


def test_rescue_has_no_apps(fake, key, client):
    client.boot("rescue")
    time.sleep(0.6)
    with pytest.raises(StickError) as e:
        Client(fake.url, key, timeout=5).apps()
    assert e.value.status == 404


# ---- 命令行 ----
def test_cli_push_try_fs(fake, key, tmp_path, capsys):
    from stick.cli import main

    base = ["--url", fake.url, "--key", key.hex(), "--json"]
    d = _app(tmp_path)
    assert main(base + ["push", str(d), "--settle", "0"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] and out["id"] == "clock"
    assert main(base + ["try", "-e", 'app.emit(7)', "--seconds", "0", "--no-snap"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert [e["data"] for e in out["events"]] == [7]
    assert main(base + ["fs", "ls", "/apps"]) == 0
    names = {e["name"] for e in json.loads(capsys.readouterr().out)["entries"]}
    assert names == {"clock", "_try"}
    assert main(base + ["eval", "return [1]"]) == 0
    assert json.loads(capsys.readouterr().out)["result"] == [1]
    assert main(base + ["auto", "--off"]) == 0
    capsys.readouterr()
    assert main(["--url", fake.url, "--key", key.hex(), "apps"]) == 0
    assert "clock" in capsys.readouterr().out
