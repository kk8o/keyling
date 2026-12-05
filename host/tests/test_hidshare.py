"""共用租约（stick.hidshare，docs/hid-share.md）：几个持有者共用设备的网络来源，谁都不把别人踢掉。
全部对假设备；跨进程那条起一个子进程，用单文件方式（只靠 hidshare.py 本身 + 配对文件）借用。"""
import ast
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from stick import hidshare, hidtl, ops
from stick.hidshare import HidShareError, SharedHid

W, Q = hidtl.KEYS["W"], hidtl.KEYS["Q"]


def arms(fake) -> int:
    return sum(1 for q in fake.dev.requests if q.split("?")[0] == "POST /v1/hid/arm")


def left(fake) -> float:
    return fake.dev.armed_until - time.time()


@pytest.fixture
def mk(client):
    made = []

    def _mk(holder="a", **kw):
        kw.setdefault("keepalive", False)
        h = SharedHid(holder, client, **kw)
        made.append(h)
        return h

    yield _mk
    for h in made:
        h._stop_evt.set()


# ---- 借用：只延长不缩短 ----
def test_acquire_arms_when_locked(fake, mk):
    a = mk()
    r = a.acquire(60)
    assert r["armed"] and r["holders"] == 1 and fake.dev.armed and 58 < left(fake) <= 60
    assert [h["holder"] for h in a.holders()] == ["a"] and a.holders()[0]["pid"] == os.getpid()


def test_acquire_never_shortens(fake, client, mk):
    ops.hid_arm(client, 600)
    n = arms(fake)
    assert not mk().acquire(60)["armed"] and arms(fake) == n and left(fake) > 590


def test_bad_args(mk):
    with pytest.raises(HidShareError) as e:
        SharedHid("坏 名字", None)
    assert e.value.code == "bad_args"
    with pytest.raises(HidShareError) as e:
        mk().acquire(0)
    assert e.value.code == "bad_args"
    with pytest.raises(HidShareError) as e:
        mk().send([{"tap": "A"}])
    assert e.value.code == "not_acquired"


# ---- 归还：别人还在用就不上锁 ----
def test_release_keeps_others(fake, mk):
    a, b = mk("pathdrive"), mk("stick-sdk")
    a.acquire(60)
    a.send([{"down": "W"}])
    b.acquire(30)
    b.send([{"down": "Q"}, {"press": "left"}])
    assert sorted(fake.dev.held_keys) == sorted([W, Q]) and fake.dev.held_buttons == 1
    r = b.release()
    assert not r["locked"] and r["others"] == ["pathdrive"] and sorted(r["released"]) == ["Q", "button:left"]
    time.sleep(0.05)
    st = ops.hid_state(a.t)
    assert st["armed"] and st["held"]["keys"] == [W] and st["held"]["buttons"] == 0   # 只松了自己的
    assert a.held == frozenset({"W"}) and b.held == frozenset()
    r = a.release()                                                                 # 最后一个：上锁
    assert r["locked"] and r["others"] == [] and not fake.dev.armed and fake.dev.held_keys == []
    assert a.holders() == []


def test_release_without_acquire_locks_when_alone(fake, client, mk):
    ops.hid_arm(client, 60)
    assert mk().release()["locked"] and not fake.dev.armed


def test_lock_fn_used(fake, mk):
    calls = []
    a = mk(lock_fn=lambda: calls.append(1) or {"ok": True, "app_paused": False})
    a.acquire(10)
    assert a.release()["lock"] == {"ok": True, "app_paused": False} and calls == [1]


def test_track_mods_and_up_all(fake, mk):
    a = mk()
    a.acquire(30)
    a.send([{"down": "a", "mods": ["ctrl"]}, {"down": "w"}])
    assert a.held == frozenset({"A", "LCTRL", "W"})
    a.send([{"up": "w"}])
    assert a.held == frozenset({"A", "LCTRL"})
    a.send([{"up": "all"}, {"press": "right"}])
    assert a.held == frozenset({"button:right"})


# ---- 被外部上锁 / 租约到期：重拿一次、通知 on_lost ----
def test_foreign_lock_relocks_once(fake, client, mk):
    lost = []
    a = mk(on_lost=lost.append)
    a.acquire(60)
    a.send([{"down": "W"}])
    ops.hid_lock(client)                          # 没走登记的程序收尾：松开全部、上锁
    assert not fake.dev.armed and fake.dev.held_keys == []
    r = a.send([{"tap": "F5"}])
    assert r["ok"] and r["relocked"] == "lock" and lost == ["lock"] and a.lost == 1
    assert fake.dev.armed and a.held == frozenset()        # W 已被别人松掉：held 清空，调用方自己重按
    a.send([{"down": "W"}])
    assert a.held == frozenset({"W"})


def test_lease_expiry_relocks(fake, mk):
    lost = []
    a = mk(on_lost=lost.append)
    a.acquire(1)
    time.sleep(1.2)
    r = a.send([{"tap": "F5"}])
    assert r["relocked"] == "lease" and lost == ["lease"] and fake.dev.armed


def test_contended_stops_loop(fake, client, mk):
    a = mk()
    a.acquire(60)
    for _ in range(hidshare.LOST_MAX):
        ops.hid_lock(client)
        assert a.send([{"tap": "F5"}])["relocked"] == "lock"
    ops.hid_lock(client)
    n = arms(fake)
    with pytest.raises(HidShareError) as e:
        a.send([{"tap": "F5"}])
    assert e.value.code == "hid_contended" and arms(fake) == n and not fake.dev.armed   # 不再重拿


def test_emergency_not_overridden(fake, client, mk):
    lost = []
    a = mk(on_lost=lost.append)
    a.acquire(60)
    a.send([{"down": "W"}])
    ops.hid_disarm(client)                        # 急停：人按 BOOT 同理
    n = arms(fake)
    with pytest.raises(HidShareError) as e:
        a.send([{"tap": "F5"}])
    assert e.value.code == "hid_stopped" and arms(fake) == n and not fake.dev.armed
    assert lost == ["host"] and a.stopped["why"] == "host" and a.holders() == [] and not a.acquired
    with pytest.raises(HidShareError) as e:       # 不重新借用就一直报
        a.send([{"tap": "F5"}])
    assert e.value.code == "hid_stopped"
    a.acquire(30)                                 # 显式重新借用才恢复
    assert a.send([{"tap": "F5"}])["ok"] and a.stopped is None


# ---- 续期 ----
def test_renew_forces_arm_while_holding(fake, client, mk):
    a = mk()
    a.acquire(60)
    n = arms(fake)
    assert not a.renew()["armed"] and arms(fake) == n          # 没按键、租约够：不续
    a.send([{"down": "W"}])
    assert a.renew()["armed"] and arms(fake) == n + 1          # 按着键：一定续（设备「按着键空等」30 秒）
    ops.hid_arm(client, 600)
    a.renew()
    assert left(fake) > 590                                    # 续也不缩短


def test_renew_detects_released(fake, client, mk):
    lost = []
    a = mk(on_lost=lost.append)
    a.acquire(60)
    a.send([{"down": "W"}])
    ops.hid_release_all(client)                   # 别人发 RELEASE_ALL：没上锁，但 W 没了
    time.sleep(0.05)
    a.renew()
    assert lost == ["released"] and a.held == frozenset()


def test_renew_relocks_after_foreign_lock(fake, client, mk):
    lost = []
    a = mk(on_lost=lost.append)
    a.acquire(60)
    ops.hid_lock(client)
    assert a.renew()["armed"] and lost == ["lock"] and fake.dev.armed


def test_keepalive_thread(fake, mk, monkeypatch):
    monkeypatch.setattr(hidshare, "KEEPALIVE_S", 0.05)
    a = mk(keepalive=True)
    a.acquire(60)
    a.send([{"down": "W"}])
    n = arms(fake)
    time.sleep(0.4)
    assert arms(fake) > n                         # 后台按时续
    a.release()
    assert not a._thread


def test_touch_extends_record(mk):
    a = mk()
    a.acquire(5)
    u0 = a.holders()[0]["until"]
    a.touch(1)                                    # 还够：不写
    assert a.holders()[0]["until"] == u0
    a.touch(100)
    assert a.holders()[0]["until"] > u0 + 100


# ---- 登记：过期与死进程不算 ----
def test_stale_holds_ignored(fake, mk, tmp_path):
    a = mk()
    a.acquire(30)
    d = a.dir
    p = subprocess.run([sys.executable, "-c", "import os; print(os.getpid())"], capture_output=True, text=True)
    dead = int(p.stdout)
    (d / "ghost-1.json").write_text(json.dumps({"holder": "ghost", "pid": dead, "token": "1",
                                                "until": time.time() + 600}), encoding="utf-8")
    (d / "old-2.json").write_text(json.dumps({"holder": "old", "pid": os.getpid(), "token": "2",
                                              "until": time.time() - 60}), encoding="utf-8")
    (d / "junk-3.json").write_text("{", encoding="utf-8")
    assert [h["holder"] for h in a.holders()] == ["a"]
    r = a.release()
    assert r["locked"] and r["others"] == [] and sorted(x.name for x in d.glob("*.json")) == []   # 顺手清掉


# ---- 单文件用法：HttpTransport + 配对文件 ----
def _devices(tmp_path, fake, key) -> Path:
    p = tmp_path / "devices.json"
    host = fake.url.split("://")[1]
    p.write_text(json.dumps({"devices": {fake.dev.id: {"key": key.hex(), "last_ip": host}}}), encoding="utf-8")
    return p


def test_from_devices_http(fake, key, tmp_path, client):
    a = SharedHid.from_devices("pathdrive", devices_file=_devices(tmp_path, fake, key), keepalive=False)
    assert a.device_id == fake.dev.id
    a.acquire(20)
    a.send([{"down": "W"}])
    a.send([{"up": "W"}, {"tap": "F5"}])          # 第二次用回复里的 nonce
    assert fake.dev.armed
    with pytest.raises(HidShareError) as e:
        a.send([{"tap": "NOPE"}])
    assert e.value.code == "bad_action" and e.value.status == 400
    # 与本包 Client 共用同一份登记（同一台设备编号）
    b = SharedHid("stick-sdk", client, keepalive=False)
    assert b.device_id == fake.dev.id and [h["holder"] for h in b.holders()] == ["pathdrive"]
    a.release()


def test_from_devices_errors(tmp_path):
    with pytest.raises(HidShareError) as e:
        SharedHid.from_devices("x", devices_file=tmp_path / "none.json")
    assert e.value.code == "no_device"
    p = tmp_path / "d.json"
    p.write_text(json.dumps({"devices": {"a": {"key": "00"}, "b": {"key": "00"}}}), encoding="utf-8")
    with pytest.raises(HidShareError) as e:
        SharedHid.from_devices("x", devices_file=p)
    assert e.value.code == "no_device" and "2 台" in e.value.message
    with pytest.raises(HidShareError) as e:
        SharedHid.from_devices("x", device="a", devices_file=p)
    assert "地址" in e.value.message


def test_vendorable_stdlib_only():
    """第三方直接复制这一个文件用：只能 import 标准库，不能有相对导入。"""
    src = Path(hidshare.__file__).read_text(encoding="utf-8")
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, ast.ImportFrom):
            assert node.level == 0, "不许相对导入"
            mods = [node.module]
        elif isinstance(node, ast.Import):
            mods = [a.name for a in node.names]
        else:
            continue
        for m in mods:
            top = m.split(".")[0]
            assert top in sys.stdlib_module_names or top == "__future__", m


# ---- 跨进程 ----
CHILD = r"""
import sys, importlib.util
spec = importlib.util.spec_from_file_location("hidshare_copy", sys.argv[1])   # 当作复制出去的单文件
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
h = m.SharedHid.from_devices("pathdrive", devices_file=sys.argv[2], keepalive=False)
h.acquire(60)
h.send([{"down": "W"}])
print("ready", flush=True)
sys.stdin.read()
r = h.release()
print("locked" if r["locked"] else "kept", flush=True)
"""


def test_cross_process(fake, key, tmp_path, client, monkeypatch):
    dev = _devices(tmp_path, fake, key)
    env = {**os.environ, "STICK_HOLDS": os.environ["STICK_HOLDS"], "PYTHONIOENCODING": "utf-8"}
    p = subprocess.Popen([sys.executable, "-c", CHILD, hidshare.__file__, str(dev)], stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE, text=True, env=env)
    try:
        assert p.stdout.readline().strip() == "ready"
        sdk = SharedHid("stick-sdk", client, keepalive=False)
        sdk.acquire(30)
        sdk.send([{"tap": "F5"}])
        r = sdk.release()                          # 子进程还按着 W：不上锁
        assert not r["locked"] and r["others"] == ["pathdrive"]
        time.sleep(0.05)
        assert fake.dev.armed and fake.dev.held_keys == [W]
        p.stdin.close()
        assert p.stdout.readline().strip() == "locked"                  # 子进程最后走：它来上锁
        assert not fake.dev.armed and fake.dev.held_keys == []
    finally:
        p.kill()
        p.wait()


# ---- stick hid-holds / stick_hid_holds ----
def test_ops_hid_holds(fake, client, mk):
    r = ops.hid_holds(client)
    assert r["ok"] and r["device"] == fake.dev.id and r["holds"] == [] and not r["armed"]
    a = mk("pathdrive")
    a.acquire(60)
    a.send([{"down": "W"}])
    a.touch(1)
    r = ops.hid_holds(client)
    assert r["armed"] and [(h["holder"], h["pid"]) for h in r["holds"]] == [("pathdrive", os.getpid())]
    assert 50 < r["holds"][0]["left_s"] <= 60
    a.renew()                                     # 登记里的 held 随续期刷新
    assert ops.hid_holds(client)["holds"][0]["held"] == ["W"]
    from stick.cli import h_hid_holds
    assert "pathdrive" in h_hid_holds(ops.hid_holds(client)) and "按着 W" in h_hid_holds(ops.hid_holds(client))
