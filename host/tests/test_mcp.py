import asyncio
import json

from mcp import Client as McpClient

from stick.cli import build_parser
from stick.mcp_server import mcp

READ_ONLY = {"stick_ls", "stick_info", "stick_status", "stick_logs", "stick_snap", "stick_hid", "stick_apps",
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
