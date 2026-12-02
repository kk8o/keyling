"""12-03 MCP 三档测试的修复（out/mcp-test-1202/fix-plan.md 的 E 包）：对假设备核对新接口与新旧固件兼容。"""
import asyncio
import json
import time

import pytest
from mcp import Client as McpClient

from stick import hidtl, ops, rawinput, webops
from stick.client import Client, StickError
from stick.mcp_server import mcp
from stick.paths import ROOT


def _run(coro_fn):
    async def go():
        async with McpClient(mcp) as c:
            return await coro_fn(c)
    return asyncio.run(go())


def _call(name, args):
    res = _run(lambda c: c.call_tool(name, args))
    return res, json.loads(next(x for x in res.content if x.type == "text").text)


def _dev(fake, key):
    return {"url": fake.url, "key": key.hex()}


def _hidapp(tmp_path, client):
    d = tmp_path / "hidapp"
    d.mkdir()
    (d / "manifest.json").write_text(json.dumps({"id": "hidapp", "name": "h", "version": "0.1.0", "main": "main.lua",
                                                 "perms": ["hid"]}), encoding="utf-8")
    (d / "main.lua").write_text("app.on_message(function(d) end)\n", encoding="utf-8")
    ops.push(client, str(d), settle=0)


# ---- 高 1：hid_check 收尾上锁，不急停 ----
class _Lis:
    def __init__(self, events):
        self._e, self.devices, self.other = events, {"VID_303A&PID_82F0"}, 0

    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass

    def snapshot(self):
        return list(self._e)


def test_hid_check_locks_not_disarms(client, fake, tmp_path, monkeypatch):
    _hidapp(tmp_path, client)
    monkeypatch.setattr(rawinput, "require_windows", lambda: None)
    monkeypatch.setattr(rawinput, "Listener", lambda: _Lis([{"kind": "key"}]))
    monkeypatch.setattr(rawinput, "analyze", lambda ev: {"ok": True})
    r = ops.hid_check(client, settle=0)
    st = client.hid()
    assert r["locked"] and not r.get("app_paused") and "fallback" not in r
    assert not st["armed"] and st["stopped"] is None and st["app_allowed"] and not st["app_paused"]


def test_hid_check_bad_settle_sends_nothing(client, fake, monkeypatch):
    monkeypatch.setattr(rawinput, "require_windows", lambda: None)
    for bad in (-1, 11, True):
        with pytest.raises(StickError) as e:
            ops.hid_check(client, settle=bad)
        assert e.value.code == "bad_args"
    assert fake.dev.hid_log == [] and not client.hid()["armed"]


# ---- 高 3 / 中 8：executed / dropped / last_drop ----
def test_lease_expired_carries_counts(client, fake):
    fake.dev.hid_speed = 1.0
    ops.hid_arm(client, 1)
    with pytest.raises(StickError) as e:
        ops.hid_send(client, [{"tap": "A"}, {"wait": 3000}, {"tap": "B"}], wait=True)
    assert e.value.code == "hid_lease_expired"
    d = e.value.data
    assert d["executed"] >= 1 and d["dropped"] >= 1 and d["last_drop"]["why"] == "lease"
    assert "已执行" in e.value.message and "丢弃" in e.value.message
    st = client.hid()
    assert st["done_seq"] == st["last_seq"] and st["dropped"] == d["dropped"]   # done_seq 照旧前进


def test_old_firmware_without_counts(client, fake):
    fake.dev.hid_counts = False
    fake.dev.hid_speed = 1.0
    ops.hid_arm(client, 1)
    with pytest.raises(StickError) as e:
        ops.hid_send(client, [{"tap": "A"}, {"wait": 3000}], wait=True)
    assert e.value.code == "hid_lease_expired" and "executed" not in e.value.data and "dropped" not in e.value.data


def test_send_wait_counts_and_lock_drop(client, fake):
    ops.hid_arm(client, 30)
    r = ops.hid_send(client, [{"tap": "A"}, {"tap": "B"}], wait=True)
    assert r["executed"] == 2 and r["dropped"] == 0
    fake.dev.hid_speed = 1.0
    ops.hid_send(client, [{"tap": "A"}, {"wait": 5000}, {"tap": "B"}])
    ops.hid_lock(client)
    st = client.hid()
    assert st["last_drop"]["why"] == "lock" and st["last_drop"]["items"] >= 1 and st["dropped"] >= 1


def test_send_nowait_warns_past_lease(client, fake):
    fake.dev.hid_speed = 1.0
    ops.hid_arm(client, 2)
    r = ops.hid_send(client, [{"wait": 5000}, {"tap": "A"}])
    assert "warning" in r and r["planned_ms"] >= 5000 and "stick_hid_arm" in r["warning"]
    ops.hid_lock(client)


def test_play_lock_after_and_no_renew(client, fake):
    ops.hid_arm(client, 30)
    recs = hidtl.from_actions([{"tap": "A"}, {"tap": "B"}])
    r = ops.hid_play(client, recs, lock_after=True)
    assert r["locked"] and not client.hid()["armed"] and r["renew"] is True and r["executed"] >= 1
    with pytest.raises(StickError) as e:
        ops.hid_play(client, recs, wait=False, lock_after=True)
    assert e.value.code == "bad_args"
    fake.dev.hid_speed = 1.0
    ops.hid_arm(client, 1)
    with pytest.raises(StickError) as e:          # 不续：到期就停，带这次的执行与丢弃
        ops.hid_play(client, hidtl.from_actions([{"tap": "A"}, {"wait": 3000}, {"tap": "B"}]), renew=False)
    assert e.value.code == "hid_lease_expired" and e.value.data["dropped"] >= 1


def test_sd_play_done_counts_executed(client, fake):
    fake.dev.hid_speed = 1.0
    recs = hidtl.from_actions([{"tap": "A"}, {"wait": 5000}, {"tap": "B"}])
    fake.dev.sd_dirs.update({"/stick"})
    fake.dev.sd_files["/stick/a.tl"] = hidtl.encode(recs)
    ops.hid_arm(client, 30)
    ops.sd_play(client, "/stick/a.tl")
    time.sleep(0.1)
    ops.sd_play_stop(client)
    st = ops.sd_play_status(client)
    assert st["state"] == "stopped" and st["sent"] == len(recs) and 0 < st["done"] < len(recs)


# ---- 高 4：stick_msg ----
def test_mcp_msg_errors_have_next(fake, key, client, tmp_path):
    d = tmp_path / "noh"
    d.mkdir()
    (d / "manifest.json").write_text(json.dumps({"id": "noh", "name": "n", "version": "0.1.0", "main": "main.lua"}),
                                     encoding="utf-8")
    (d / "main.lua").write_text('print("x")\n', encoding="utf-8")
    ops.push(client, str(d), settle=0)
    res, r = _call("stick_msg", {"data": {"a": 1}, **_dev(fake, key)})
    assert res.is_error and r["error"] == "no_handler" and "app.on_message" in r["next"]
    (d / "main.lua").write_text('app.on_message(function(x) end)\nerror("坏了")\n', encoding="utf-8")
    ops.push(client, str(d), settle=0)
    res, r = _call("stick_msg", {"data": 1, **_dev(fake, key)})
    assert r["error"] == "app_error" and "坏了" in r["message"] and "stick_start id=noh" in r["next"]


# ---- 中 5 / 中 6：异常兜底与 next ----
def test_do_catches_everything(fake, key, monkeypatch):
    def boom_value(c):
        raise ValueError("负数不行")

    def boom_other(c):
        raise RuntimeError("意外")

    monkeypatch.setattr(ops, "hid_state", boom_value)
    res, r = _call("stick_hid", _dev(fake, key))
    assert res.is_error and r == {"ok": False, "error": "bad_args", "message": "参数或本地文件不对：负数不行",
                                  "type": "ValueError"}
    monkeypatch.setattr(ops, "hid_state", boom_other)
    _, r = _call("stick_hid", _dev(fake, key))
    assert r["error"] == "internal" and r["type"] == "RuntimeError" and "意外" in r["message"]


def test_next_in_mcp_form(fake, key):
    res, r = _call("stick_hid_send", {"actions": [{"tap": "A"}], **_dev(fake, key)})
    assert res.is_error and r["error"] in ("hid_locked", "not_armed") and "stick_hid_arm seconds=" in r["next"]
    _, r = _call("stick_sd_rm", {"path": "/photos/a.jpg", **_dev(fake, key)})
    assert r["error"] == "outside_stick" and "outside=true" in r["next"]


@pytest.mark.parametrize("tool,args", [("stick_logs", {"follow_seconds": -1}), ("stick_logs", {"max": 0}),
                                       ("stick_events", {"max": 100}), ("stick_button", {"wait_s": -1}),
                                       ("stick_hid_check", {"settle": -1}), ("stick_eval", {"code": "return 1",
                                                                                         "timeout_ms": 0}),
                                       ("stick_monitor", {"status": {"state": "running"}, "ttl_s": 0})])
def test_numbers_checked_first(fake, key, tool, args):
    res, r = _call(tool, {**args, **_dev(fake, key)})
    assert res.is_error and r["error"] == "bad_args"
    assert fake.dev.hid_log == []


# ---- 中 7：黑匣子 ----
def _seed_calib(fake):
    d = fake.dev
    d.seed_log(1, reason="poweron", text=["# 头 1", "# 校时 2026-12-02 17:17:05 = 开机后 2000 ms", "I (1) a: x"])
    d.seed_log(2, reason="sw_ota",
               text=["# 头 2", "# 校时 2026-12-03T07:12:05+11:00 Australia/Sydney = 开机后 5000 ms",
                     "I (1) wifi: up", "E (2) app: boom", "I (3) WIFI again"], mtime=1796250000)
    d.seed_log(3, reason="sw_switch", text=["# 头 3"], mtime=1796260000)
    cur = d.seed_log(4, reason="panic_crash_test", text=["# 头 4"])
    d.blackbox = {"state": "writing", "file": cur, "bytes": 10, "lost": 0}


def test_boots_started_at_and_causes(client, fake):
    _seed_calib(fake)
    r = ops.log_boots(client)
    b1, b2, b3, b4 = r["boots"]
    assert r["tz"]["zone"] == "Asia/Shanghai" and r["tz"]["offset"] == "+08:00" and "旧固件" in r["tz"]["note"]
    assert b1["started_from"] == "calib_old" and b1["started_at"] == "2026-12-02T17:17:03+08:00"
    assert b2["started_from"] == "calib" and b2["started_at"] == "2026-12-03T04:12:00+08:00"   # 换算到设备现在的时区
    assert b3["started_from"] == "mtime" and b3["modified_at"] == b3["started_at"]
    assert b4["started_from"] == "uptime" and b4["started_at"]
    assert (b1["ended"], b1["ended_cause"]) == ("sw", "ota") and (b2["reason"], b2["cause"]) == ("sw", "ota")
    assert (b2["ended"], b2["ended_cause"]) == ("sw", "switch") and (b3["ended"], b3["ended_cause"]) == ("panic", "crash_test")
    assert b4["ended"] == "running" and (b4["reason"], b4["cause"]) == ("panic", "crash_test")


def test_boots_limit(client, fake):
    for n in range(1, 31):
        fake.dev.seed_log(n)
    r = ops.log_boots(client)
    assert r["total"] == 30 and [b["n"] for b in r["boots"]] == list(range(11, 31)) and "limit" in r["note"]
    assert len(ops.log_boots(client, limit=None, started=False)["boots"]) == 30
    assert [b["n"] for b in ops.log_boots(client, limit=3)["boots"]] == [28, 29, 30]


def test_boot_head_grep(client, fake):
    _seed_calib(fake)
    r = ops.log_boot(client, 2, head=2)
    assert r["lines"][0] == "# 头 2" and len(r["lines"]) == 2 and r["started_from"] == "calib"
    r = ops.log_boot(client, 2, grep="wifi")
    assert r["matched"] == 2 and r["lines"] == ["I (1) wifi: up", "I (3) WIFI again"]
    assert ops.log_boot(client, 2, grep="wifi", tail=1)["lines"] == ["I (3) WIFI again"]
    with pytest.raises(StickError):
        ops.log_boot(client, 2, head=1, tail=1)


def test_mcp_boots_without_name_path(fake, key):
    _seed_calib(fake)
    res, r = _call("stick_logs", {"boots": True, "limit": 2, **_dev(fake, key)})
    assert not res.is_error and [b["n"] for b in r["boots"]] == [3, 4] and r["total"] == 4
    assert all("name" not in b and "path" not in b for b in r["boots"])
    _, r = _call("stick_logs", {"boot": 2, "grep": "boom", **_dev(fake, key)})
    assert r["lines"] == ["E (2) app: boom"]
    res, r = _call("stick_logs", {"boots": True, "grep": "x", **_dev(fake, key)})
    assert res.is_error and r["error"] == "bad_args"


def test_follow_respects_max(fake, key):
    for i in range(10):
        fake.dev.log(f"line {i}")
    res, r = _call("stick_logs", {"follow_seconds": 3, "since": 0, "max": 3, **_dev(fake, key)})
    assert not res.is_error and len(r["lines"]) == 3 and r["truncated"]


def test_parse_calib_formats():
    import zoneinfo
    t, src = ops.parse_calib("# 校时 2026-12-03T07:12:05+11:00 Australia/Sydney = 开机后 12345 ms\n")
    assert src == "calib" and t == pytest.approx(1796242325 - 12.345)
    t2, src2 = ops.parse_calib("# 校时 2026-12-03 07:12:05 = 开机后 12345 ms", zoneinfo.ZoneInfo("Australia/Sydney"))
    assert src2 == "calib_old" and t2 == pytest.approx(t)
    assert ops.parse_calib("没有校时行") is None


# ---- 中 9：宏 ----
@pytest.fixture
def player(fake, client):
    ops.push(client, str(ROOT / "apps" / "macro"), start=False)
    webops.macro_put(client, doc={"name": "m", "mode": "loop", "steps": [{"tap": "F5"}]})
    return fake


def test_macro_rounds(player, client):
    r = webops.macro_run(client, "m", rounds=3)
    assert r["ok"] and r["event"]["rounds"] == 3 and r["rounds"] == 3
    player.dev.macro_finish()
    done = [e["data"] for e in ops.events(client)["events"] if e["data"].get("ev") == "done"][-1]
    assert done["rounds"] == 3 and done["sent_keys"] == 3
    for bad in (0, 21, "3"):
        with pytest.raises(StickError) as e:
            webops.macro_run(client, "m", rounds=bad)
        assert e.value.code == "bad_args"


def test_macro_paused_error_names_resume(player, client):
    webops.macro_select(client, "m")
    player.dev.app_allowed = True
    player.dev.hid_stop("host")
    with pytest.raises(StickError) as e:
        webops.macro_run(client)
    assert e.value.code == "macro_error" and "长按 BOOT" in e.value.message and "stick_start macro" in e.value.message
    assert e.value.data["app_paused"] and e.value.data["resume"]


def test_macro_stop_was_running(player, client):
    r = webops.macro_stop(client)
    assert r["running"] is False and r["was_running"] is False          # 播放器没在跑
    webops.macro_select(client, "m")
    r = webops.macro_stop(client)
    assert r["running"] is True and r["was_running"] is False and r["sent_keys"] == 0   # 播放器在跑，但空闲
    webops.macro_run(client)
    r = webops.macro_stop(client)
    assert r["running"] is True and r["was_running"] is True and "sent_keys" in r


# ---- 中 10：监视页 ----
def test_monitor_done_and_echo(client, fake):
    r = ops.monitor_set(client, {"name": "任务", "state": "done", "line1": "全部完成"}, ttl_s=120)
    assert r["visible"] and r["owner"] == "host" and r["status"]["state"] == "done" and r["status"]["line2"] == ""
    assert 100 <= r["ttl_s"] <= 120
    fake.dev.mon_states = ("ready", "running", "stopped", "error")       # 旧固件不认 done
    r = ops.monitor_set(client, {"name": "任务", "state": "done"})
    assert r["status"]["state"] == "ready" and r["status"]["progress"] == 100 and "done" in r["note"]


# ---- 中 11：卡上时间线 ----
def test_sd_put_actions(client, fake, tmp_path, monkeypatch):
    monkeypatch.setattr(ops, "out_dir", lambda: tmp_path / "out")
    r = ops.sd_put_timeline(client, "/stick/macros/a.tl", actions=[{"tap": "A"}, {"wait": 100}])
    data = fake.dev.sd_files["/stick/macros/a.tl"]
    assert r["records"] == len(data) // 6 and r["duration_ms"] >= 100
    with pytest.raises(StickError) as e:
        ops.sd_put_timeline(client, "/stick/macros/b.tl", actions=[{"tap": "F15"}])
    assert e.value.code == "bad_action" and "extended" in e.value.message
    assert ops.sd_put_timeline(client, "/stick/macros/b.tl", actions=[{"tap": "F15"}], extended=True)["ok"]
    with pytest.raises(StickError) as e:
        ops.sd_put_timeline(client, "/photos/c.tl", records=[{"dt": 0, "op": "key_down", "a": 4}])
    assert e.value.code == "outside_stick"


def test_mcp_sd_put_one_of(fake, key, tmp_path):
    res, r = _call("stick_sd_put", {"path": "/stick/a.tl", **_dev(fake, key)})
    assert res.is_error and r["error"] == "bad_args"


# ---- 中 13：MCP 的 stick_tz 不带参数只看 ----
def test_mcp_tz_view_only(fake, key):
    fake.dev.tz, fake.dev.zone = "UTC0", "UTC"
    res, r = _call("stick_tz", _dev(fake, key))
    assert not res.is_error and "same" in r and "changed" not in r and fake.dev.zone == "UTC"
    _, r = _call("stick_tz", {"zone": "Australia/Sydney", **_dev(fake, key)})
    assert r["changed"] and fake.dev.zone == "Australia/Sydney"
    res, r = _call("stick_tz", {"zone": "Asia/Tokyo", "local": True, **_dev(fake, key)})
    assert res.is_error and r["error"] == "bad_args" and fake.dev.zone == "Australia/Sydney"


# ---- 低 ----
def test_display_has_lang(client, fake):
    fake.dev.lang = "en"
    assert ops.display(client)["lang"] == "en"


def test_snap_name_has_ms(client, fake, tmp_path, monkeypatch):
    monkeypatch.setattr(ops, "out_dir", lambda: tmp_path / "out")
    a, b = ops.snap(client)["path"], ops.snap(client)["path"]
    assert a != b and a.rsplit("-", 1)[-1][:3].isdigit()


def test_info_restart_cause_and_key(fake, key, client):
    from stick import release
    fake.dev.sign_key = release.OFFICIAL_KEY_DIGEST
    _, r = _call("stick_info", _dev(fake, key))
    assert r["ota"]["sign_key_official"] is True and "官方" in r["ota"]["sign_key_label"]
    assert "restart_cause" in r and r["restart_cause"] is None
    client.reboot()
    for _ in range(50):
        time.sleep(0.1)
        try:
            if client.info()["restart_cause"] == "net":
                break
        except StickError:
            pass
    assert client.info()["restart_cause"] == "net"


def test_no_app_sentence(client):
    with pytest.raises(StickError) as e:
        ops.start(client, "nope")
    assert e.value.code == "no_app" and "nope" in e.value.message and "stick_apps" in e.value.message


def test_not_found_sentence(client):
    with pytest.raises(StickError) as e:
        ops.fs_get(client, "/data/nope.txt")
    assert e.value.code == "not_found" and "stick_fs_ls" in e.value.message
