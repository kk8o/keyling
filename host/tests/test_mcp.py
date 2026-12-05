import asyncio
import json

from mcp import Client as McpClient

from stick.cli import build_parser
from stick.mcp_server import mcp

READ_ONLY = {"stick_ls", "stick_info", "stick_status", "stick_logs", "stick_snap", "stick_hid", "stick_hid_holds", "stick_apps",
             "stick_events", "stick_ui", "stick_fs_ls", "stick_fs_get", "stick_button", "stick_sd_ls", "stick_sd_get",
             "stick_sd_play_status", "stick_wifi", "stick_www_status", "stick_macro_ls", "stick_macro_get"}
DANGER = {"stick_wifi_forget", "stick_usb", "stick_rm_app", "stick_usb_flash", "stick_fs_rm", "stick_sd_rm",
          "stick_hid_send",
          "stick_hid_check", "stick_rollback", "stick_hid_play", "stick_sd_play", "stick_macro_rm", "stick_macro_run"}
# 命令的开关做成单独的工具：stick sd play --status / --stop → stick_sd_play_status / stick_sd_play_stop
FLAG_TOOLS = {"sd_play": ("status", "stop")}


def _run(coro_fn):
    async def go():
        async with McpClient(mcp) as c:
            return await coro_fn(c)
    return asyncio.run(go())


def _json(res):
    return json.loads(next(x for x in res.content if x.type == "text").text)


def test_tools_match_commands():
    tools = _run(lambda c: c.list_tools()).tools
    names = {t.name for t in tools}
    cmds = set()
    for a in build_parser()._subparsers._group_actions[0].choices.items():
        name, sp = a
        if name == "fake":
            continue  # 起服务的命令，不做成工具
        sub = [x for x in sp._actions if x.__class__.__name__ == "_SubParsersAction"]
        if sub:
            cmds |= {f"{name}_{s}" for s in sub[0].choices}
        else:
            cmds.add(name)
    for base, flags in FLAG_TOOLS.items():
        cmds |= {f"{base}_{f}" for f in flags}
    assert {"stick_" + n.replace("-", "_") for n in cmds} == names
    by = {t.name: t for t in tools}
    for n in READ_ONLY:
        assert by[n].annotations.read_only_hint is True, n
    for n in DANGER:
        assert by[n].annotations.destructive_hint is True, n
    for n in names - READ_ONLY:
        assert not by[n].annotations.read_only_hint, n
    for n in ("stick_info", "stick_push", "stick_snap"):
        assert {"device", "url", "key"} <= set(by[n].input_schema["properties"])
    assert all(t.description for t in tools)


def test_call_info(fake, key):
    res = _run(lambda c: c.call_tool("stick_info", {"url": fake.url, "key": key.hex()}))
    d = _json(res)
    assert not res.is_error and d["ok"] and d["id"] == "stick-fake01"


def test_call_error_is_flagged(fake, key):
    res = _run(lambda c: c.call_tool("stick_hid_send", {"actions": [{"tap": "F5"}], "url": fake.url,
                                                        "key": key.hex()}))
    assert res.is_error and _json(res)["error"] == "hid_locked"


def test_call_snap_returns_png(fake, key, tmp_path):
    res = _run(lambda c: c.call_tool("stick_snap", {"path": str(tmp_path / "s.png"), "url": fake.url,
                                                    "key": key.hex()}))
    img = next(x for x in res.content if x.type == "image")
    assert img.mime_type == "image/png" and len(img.data) > 100
    d = _json(res)
    assert d["width"] == 320 and d["height"] == 172 and "状态栏" in d["note"]


def test_call_try_with_env_defaults(fake, key, monkeypatch):
    monkeypatch.setenv("STICK_URL", fake.url)
    monkeypatch.setenv("STICK_KEY", key.hex())
    res = _run(lambda c: c.call_tool("stick_try", {"code": 'app.emit("x")', "seconds": 0, "snap": False}))
    d = _json(res)
    assert not res.is_error and d["events"][0]["data"] == "x"
    res = _run(lambda c: c.call_tool("stick_events", {"follow_seconds": 0.3}))
    assert _json(res)["ok"]


def test_call_button_wait_timeout_is_not_error(fake, key):
    res = _run(lambda c: c.call_tool("stick_button", {"wait_s": 0.3, "url": fake.url, "key": key.hex()}))
    d = _json(res)
    assert not res.is_error and d["ok"] and d["timed_out"] and d["ev"] is None and isinstance(d["next"], int)


def test_call_boot_waits_for_device(fake, key):
    res = _run(lambda c: c.call_tool("stick_boot", {"target": "rescue", "url": fake.url, "key": key.hex()}))
    d = _json(res)
    assert not res.is_error and d["ok"] and d["mode"] == "rescue"


def test_call_info_check_latest(fake, key, monkeypatch):
    from stick import builds, ops
    info = _json(_run(lambda c: c.call_tool("stick_info", {"url": fake.url, "key": key.hex()})))
    assert "firmware" not in info
    kb = (info.get("fw") or {}).get("build", "")
    monkeypatch.setattr(ops, "_release_latest", lambda *a, **k: {"version": "0.1.0-x", "kernel": kb, "rescue": None})
    monkeypatch.setattr(builds, "latest", lambda t: {"build": "ffffffff"})
    d = _json(_run(lambda c: c.call_tool("stick_info", {"check_latest": True, "url": fake.url, "key": key.hex()})))
    f = d["firmware"]
    assert f["release"]["version"] == "0.1.0-x" and f["archive"] == {"kernel": "ffffffff", "rescue": "ffffffff"}
    assert f["latest"] is (True if kb else None) and f["same_as_archive"] is (False if kb else None)

    def down(*a, **k):
        from stick.client import StickError
        raise StickError("unreachable", "官网连不上")
    monkeypatch.setattr(ops, "_release_latest", down)
    f = _json(_run(lambda c: c.call_tool("stick_info", {"check_latest": True, "url": fake.url, "key": key.hex()})))["firmware"]
    assert f["release"] is None and f["latest"] is None and f["release_error"]


def test_call_hid_disarm_marks_app_paused(fake, key, tmp_path):
    from stick import ops
    from stick.client import Client
    d = tmp_path / "hidapp"
    d.mkdir()
    (d / "manifest.json").write_text(json.dumps({"id": "hidapp", "name": "h", "version": "0.1.0", "main": "main.lua",
                                                 "perms": ["hid"]}), encoding="utf-8")
    (d / "main.lua").write_text("print(1)\n", encoding="utf-8")
    dev = {"url": fake.url, "key": key.hex()}
    r = _json(_run(lambda c: c.call_tool("stick_hid_disarm", dev)))
    assert r["ok"] and "app_paused" not in r          # 没有应用来源：不写
    ops.push(Client(fake.url, key, timeout=5), str(d), settle=0)
    r = _json(_run(lambda c: c.call_tool("stick_hid_disarm", dev)))
    assert r["app_paused"] and "BOOT" in r["resume"]
    assert _json(_run(lambda c: c.call_tool("stick_hid", dev)))["app_paused"]
    _run(lambda c: c.call_tool("stick_start", {"id": "hidapp", "settle": 0, **dev}))
    assert not _json(_run(lambda c: c.call_tool("stick_hid", dev)))["app_paused"]


def test_hid_lock_keeps_app_source(fake, key, tmp_path):
    """stick_hid_lock 是正常收尾：松开并上锁，但不急停、不暂停应用来源；旧固件（404）回落到 disarm。"""
    from stick import ops
    from stick.client import Client
    d = tmp_path / "hidapp"
    d.mkdir()
    (d / "manifest.json").write_text(json.dumps({"id": "hidapp", "name": "h", "version": "0.1.0", "main": "main.lua",
                                                 "perms": ["hid"]}), encoding="utf-8")
    (d / "main.lua").write_text("print(1)\n", encoding="utf-8")
    c = Client(fake.url, key, timeout=5)
    ops.push(c, str(d), settle=0)
    ops.hid_arm(c, 30)
    dev = {"url": fake.url, "key": key.hex()}
    r = _json(_run(lambda m: m.call_tool("stick_hid_lock", dev)))
    assert r["ok"] and "app_paused" not in r and "fallback" not in r
    st = c.hid()
    assert not st["armed"] and st["app_allowed"] and not st["app_paused"] and st["stopped"] is None


def test_hid_lock_falls_back_on_old_firmware(client, monkeypatch):
    from stick import ops
    from stick.client import StickError

    def gone():
        raise StickError("not_found", "/v1/hid/lock", 404)
    monkeypatch.setattr(client, "hid_lock", gone)
    r = ops.hid_lock(client)
    assert r["ok"] and r["fallback"] == "disarm"
