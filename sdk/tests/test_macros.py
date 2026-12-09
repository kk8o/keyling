"""会话的宏（Session.macros）：硬件层假设备 + 它的宏播放器最小模拟（不真的按键），不碰真机。"""
import json

import pytest

from stick import ops
from stick.client import StickError
from stick.paths import ROOT
from stick_sdk import Macros, connect
from stick_sdk.run import Session
from stick_sdk.screen import Display, FakeBackend, Rect, Screen

PAD = {"name": "连跳", "kind": "gamepad", "mode": "once",
       "steps": [{"btn": "a", "label": "跳"}, {"wait": "10f"}, {"repeat": 2, "steps": [{"flick": "left", "dir": "up"}]},
                 {"neutral": True}]}
PAD_LOOP = {"name": "绕圈", "kind": "gamepad", "mode": "loop", "fps": 60,
            "steps": [{"circle": "right", "turns": 1, "dur": 400}]}
KB = {"name": "填单", "mode": "once", "steps": [{"tap": "A", "mods": ["ctrl"]}, {"text": "hi"}]}


@pytest.fixture
def scr():
    return Screen(FakeBackend(displays_=[Display(Rect(0, 0, 1920, 1080), True)]))


@pytest.fixture
def xfake(fake):
    """假设备在手柄模式（USB 模式 xinput）。"""
    fake.dev.usb_mode = fake.dev.usb_nvs = "xinput"
    return fake


@pytest.fixture
def dev(xfake, client, scr):
    with connect(screen=scr, client=client) as s:
        yield s


@pytest.fixture
def player(xfake, client):
    """装上宏播放器（应用 macro）：select / run / plan / stop 要它。"""
    ops.push(client, str(ROOT / "apps" / "macro"), start=False)
    return xfake


def names(group):
    return sorted(x["name"] for x in group)


# ---- 本机校验 ----
def test_check_is_local(scr):
    calls = []
    s = Session(screen=scr, connect=lambda: calls.append(1))
    m = s.macros
    assert isinstance(m, Macros) and s.macros is m and m.session is s
    assert m.check(PAD) == [] and m.check(PAD_LOOP) == [] and m.check(KB) == []
    errs = m.check({"name": "坏", "kind": "gamepad", "steps": [{"btn": "nope"}]})
    assert len(errs) == 1 and errs[0].startswith("steps") and "nope" in errs[0]
    errs = m.check({"kind": "gamepad", "fps": 50, "steps": [{"tap": "A"}]})          # 手柄宏里写键盘步骤
    assert any(e.startswith("fps") for e in errs) and any(e.startswith("steps") for e in errs)
    errs = m.check({"steps": [{"btn": "a"}]})                                         # 键盘宏里写手柄步骤
    assert errs and "gamepad" in errs[0]
    assert m.check({"kind": "gamepad", "steps": []}) == ["steps：要是非空数组"]
    assert m.check([1, 2]) == ["宏要是 JSON 对象"]
    s.close()
    assert calls == []                                                                # 没连设备


# ---- 上传、取回、列出、删除；按 USB 模式分种类 ----
def test_put_get_list_delete(xfake, dev):
    m = dev.macros
    r = m.put(PAD)
    assert r["ok"] and r["name"] == "连跳" and r["where"] == "fs" and r["rev"] == 1 and not r["replaced"]
    assert json.loads(xfake.dev.files["/data/macro/连跳.json"]) == {**PAD, "rev": 1}
    m.put(KB)
    m.put(PAD_LOOP, name="转圈", sd=True)                                              # 名字另给；放 TF 卡
    assert "/stick/data/macro/转圈.json" in xfake.dev.sd_files

    ls = m.list()                                                                      # 手柄模式：只列手柄宏
    assert ls["ok"] and ls["usb"] == "xinput" and ls["kind"] == "gamepad" and ls["hidden"] == 1
    assert names(ls["fs"]) == ["连跳"] and names(ls["sd"]) == ["转圈"]
    it = ls["fs"][0]
    assert it["kind"] == "gamepad" and it["mode"] == "once" and it["rev"] == 1 and it["steps"] == 5
    ls = m.list(all_kinds=True)
    assert names(ls["fs"]) == ["填单", "连跳"] and ls["kind"] is None and ls["hidden"] == 0

    g = m.get("连跳")
    assert g["ok"] and g["where"] == "fs" and g["doc"] == {**PAD, "rev": 1} and "errors" not in g
    assert m.get("转圈", sd=True)["doc"]["name"] == "转圈"
    with pytest.raises(StickError) as e:
        m.get("没有")
    assert e.value.code == "not_found"

    # 更新已有的宏：带着设备上的 rev 才收；不带报 conflict，force 覆盖
    with pytest.raises(StickError) as e:
        m.put(PAD)
    assert e.value.code == "conflict" and e.value.data == {"remote_rev": 1, "local_rev": 0}
    doc = g["doc"]
    doc["steps"].append({"wait": 100})
    r = m.put(doc)
    assert r["rev"] == 2 and r["replaced"] and m.get("连跳")["doc"]["steps"][-1] == {"wait": 100}
    assert m.put(PAD, force=True)["rev"] == 3

    # 不合规的不上传
    with pytest.raises(StickError) as e:
        m.put({"name": "坏", "kind": "gamepad", "steps": [{"btn": "nope"}]})
    assert e.value.code == "bad_macro" and e.value.data["errors"] and "/data/macro/坏.json" not in xfake.dev.files

    r = m.delete("连跳")
    assert r["ok"] and "/data/macro/连跳.json" not in xfake.dev.files
    assert m.delete("转圈", sd=True)["where"] == "sd"
    with pytest.raises(StickError) as e:
        m.delete("连跳")
    assert e.value.code == "not_found"
    assert m.list()["fs"] == [] and m.list()["hidden"] == 1

    # 换到键盘鼠标模式：列的是键盘宏
    xfake.dev.usb_mode = xfake.dev.usb_nvs = "hid"
    ls = m.list()
    assert ls["usb"] == "hid" and ls["kind"] == "keyboard" and names(ls["fs"]) == ["填单"] and ls["hidden"] == 0
    assert not xfake.dev.armed                                                         # 管宏不解锁


# ---- 播放器：试走、设为当前、运行、停 ----
def test_plan_select_run_stop(player, dev):
    m = dev.macros
    m.put(PAD)
    m.put(PAD_LOOP)
    m.put(KB)

    r = m.plan(PAD)                                                                    # 宏对象，不上传；不按键
    assert r["ok"] and r["confirmed"] and r["player_started"] and r["mode"] == "once"
    assert r["objects"] == 5 and r["total"] == 5 and len(r["trace"]) == 4
    r = m.plan(name="绕圈", trace=0)
    assert r["name"] == "绕圈" and r["mode"] == "loop" and r["trace"] == []
    with pytest.raises(StickError) as e:
        m.plan({"kind": "gamepad", "steps": [{"btn": "nope"}]})
    assert e.value.code == "bad_macro"
    for bad in (lambda: m.plan(), lambda: m.plan(PAD, name="连跳"), lambda: m.plan(PAD, trace=999)):
        with pytest.raises(StickError) as e:
            bad()
        assert e.value.code == "bad_args"
    assert player.dev.macro["state"] != "running" and player.dev.hid_timeline == []    # 试走不发 HID

    r = m.select("绕圈")
    assert r["ok"] and r["confirmed"] and r["name"] == "绕圈" and r["where"] == "fs"
    assert r["event"]["kind"] == "gamepad" and r["event"]["mode"] == "loop"
    ls = m.list()
    assert ls["current"]["name"] == "绕圈" and ls["player"]["running"]
    assert next(x for x in ls["fs"] if x["name"] == "绕圈")["current"]
    with pytest.raises(StickError) as e:
        m.select("填单")                                                               # 键盘宏在手柄模式里设不了
    assert e.value.code == "macro_error" and "键盘宏" in e.value.message
    with pytest.raises(StickError) as e:
        m.select("没有")
    assert e.value.code == "macro_error"

    r = m.run()                                                                        # 跑当前宏
    assert r["ok"] and r["name"] == "绕圈" and r["trial"] is False and r["event"]["mode"] == "loop"
    assert player.dev.macro["state"] == "running"
    assert m.run()["event"]["already"] is True
    r = m.stop()
    assert r["ok"] and r["running"] and r["was_running"] and player.dev.macro["state"] != "running"
    assert m.stop()["was_running"] is False

    r = m.run("连跳", rounds=2)                                                        # 试运行：不改当前宏
    assert r["trial"] and r["name"] == "连跳" and r["rounds"] == 2
    assert m.list()["current"]["name"] == "绕圈"
    m.stop()
    with pytest.raises(StickError) as e:
        m.run(rounds=99)
    assert e.value.code == "bad_args"


def test_no_player(dev):
    dev.macros.put(PAD)
    for call in (lambda: dev.macros.select("连跳"), lambda: dev.macros.run(), lambda: dev.macros.plan(PAD)):
        with pytest.raises(StickError) as e:
            call()
        assert e.value.code == "no_player"
    r = dev.macros.stop()                                                              # 播放器没在跑：什么都不做
    assert r["ok"] and r["running"] is False and r["was_running"] is False


def test_running_macro_survives_session_close(player, client, scr):
    """宏由设备上的播放器自己播：只管宏的会话不借用租约，收尾也就不上锁，不打断正在播的宏。"""
    with connect(screen=scr, client=client) as s:
        s.macros.put(PAD_LOOP)
        s.macros.select("绕圈")
        s.macros.run()
    assert s.last_lock is None and s._share is None
    assert player.dev.macro["state"] == "running" and not player.dev.armed
    with connect(screen=scr, client=client) as s:
        assert s.macros.stop()["was_running"]
