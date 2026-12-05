"""共用租约协议 v2（stick.hidshare，docs/hid-share.md）：几个持有者共用设备的网络来源，谁都不把别人踢掉、
不留下卡住的键。全部对假设备；跨进程两条起子进程，用「复制出去的单文件」与「照协议手写的登记」两种外人。"""
import ast
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import jsonschema
import pytest

from stick import hidshare, hidtl, ops
from stick.hidshare import HidShareError, Registry, SharedHid

W, Q, A = hidtl.KEYS["W"], hidtl.KEYS["Q"], hidtl.KEYS["A"]
SCHEMA = json.loads((Path(__file__).resolve().parents[2] / "docs" / "hid-share.schema.json").read_text(encoding="utf-8"))


def arms(fake) -> int:
    return sum(1 for q in fake.dev.requests if q.split("?")[0] == "POST /v1/hid/arm")


def left(fake) -> float:
    return fake.dev.armed_until - time.time()


def settle():
    time.sleep(0.08)        # 让假设备执行完排队的帧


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


# ---- 协议的边界：键表、单文件、登记格式 ----
def test_tables_match_hidtl():
    assert hidshare.KEYS == hidtl.KEYS and hidshare.BUTTONS == hidtl.BUTTONS
    assert hidshare._REC.format == hidtl.REC_STRUCT.format
    assert (hidshare.OP_KEY_DOWN, hidshare.OP_KEY_UP, hidshare.OP_BTN_DOWN, hidshare.OP_BTN_UP,
            hidshare.OP_RELEASE_ALL) == (hidtl.OP_KEY_DOWN, hidtl.OP_KEY_UP, hidtl.OP_BTN_DOWN, hidtl.OP_BTN_UP,
                                         hidtl.OP_RELEASE_ALL)


def test_vendorable_stdlib_only():
    """别的项目直接复制这一个文件用：只能 import 标准库，不能有相对导入。"""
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
            assert m.split(".")[0] in sys.stdlib_module_names or m == "__future__", m


def test_record_matches_schema(mk):
    a = mk("pathdrive", mode="exclusive")
    a.acquire(30)
    a.send([{"down": "W"}, {"press": "left"}])
    rec = a.registry.read("pathdrive", a.token)
    jsonschema.validate(rec, SCHEMA)
    assert rec["v"] == hidshare.PROTOCOL and rec["held"] == {"keys": [W], "buttons": 1} and rec["mode"] == "exclusive"
    jsonschema.validate({**rec, "pid": None, "app": "x"}, SCHEMA)           # 一次性进程不填 pid；多余字段允许
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate({**rec, "holder": "坏 名字"}, SCHEMA)


def test_bad_args(mk):
    for kw in ({"holder": "坏 名字"}, {"holder": "a:b"}, {"holder": "a", "token": "x y"}, {"holder": "a", "mode": "x"}):
        with pytest.raises(HidShareError) as e:
            SharedHid(transport=None, **kw)
        assert e.value.code == "bad_args"
    with pytest.raises(HidShareError) as e:
        mk().acquire(0)
    assert e.value.code == "bad_args"
    with pytest.raises(HidShareError) as e:
        mk().send([{"tap": "A"}])
    assert e.value.code == "not_acquired"


# ---- 规则 1：借用只延长不缩短 ----
def test_acquire_arms_when_locked(fake, mk):
    a = mk()
    r = a.acquire(60)
    assert r["armed"] and r["holders"] == 1 and fake.dev.armed and 58 < left(fake) <= 60
    assert [h["holder"] for h in a.holders()] == ["a"] and a.holders()[0]["pid"] == os.getpid()


def test_acquire_never_shortens(fake, client, mk):
    ops.hid_arm(client, 600)
    n = arms(fake)
    assert not mk().acquire(60)["armed"] and arms(fake) == n and left(fake) > 590


# ---- 独占 ----
def test_exclusive(fake, mk):
    a, b, c = mk("sdk", mode="exclusive"), mk("pathdrive"), mk("other", mode="exclusive")
    a.acquire(30)
    with pytest.raises(HidShareError) as e:
        b.acquire(30)                             # 有人独占：共用的也借不到
    assert e.value.code == "busy" and e.value.data["holders"] == [{"holder": "sdk", "mode": "exclusive"}]
    a.release()
    b.acquire(30)
    with pytest.raises(HidShareError) as e:
        c.acquire(30)                             # 有人在借：独占借不到
    assert e.value.code == "busy"
    t0 = time.monotonic()
    import threading
    threading.Timer(0.3, b.release).start()
    c.acquire(30, wait=3)                         # 等别人归还
    assert 0.25 < time.monotonic() - t0 < 2 and c.acquired


# ---- 规则 4：归还 ----
def test_release_keeps_others(fake, mk):
    a, b = mk("pathdrive"), mk("stick-sdk")
    a.acquire(60)
    a.send([{"down": "W"}])
    b.acquire(30)
    b.send([{"down": "Q"}, {"press": "left"}])
    settle()
    assert sorted(fake.dev.held_keys) == sorted([W, Q]) and fake.dev.held_buttons == 1
    r = b.release()
    assert not r["locked"] and r["others"] == ["pathdrive"] and r["released"] == {"keys": [Q], "buttons": 1}
    settle()
    st = ops.hid_state(a.t)
    assert st["armed"] and st["held"]["keys"] == [W] and st["held"]["buttons"] == 0   # 只松了自己的
    assert a.held_names == frozenset({"W"}) and b.held == {"keys": [], "buttons": 0}
    r = a.release()                                                                 # 最后一个：上锁
    assert r["locked"] and r["others"] == [] and not fake.dev.armed and fake.dev.held_keys == []
    assert a.holders() == []


def test_release_spares_key_both_hold(fake, mk):
    a, b = mk("a"), mk("b")
    a.acquire(60)
    b.acquire(60)
    a.send([{"down": "W"}])
    b.send([{"down": "W"}, {"down": "Q"}])
    r = b.release()
    assert r["released"] == {"keys": [Q], "buttons": 0}                              # W 还有 a 按着，不松
    settle()
    assert fake.dev.held_keys == [W]


def test_release_force_and_alone(fake, client, mk):
    a, b = mk("a"), mk("b")
    a.acquire(60)
    b.acquire(60)
    assert b.release(force=True)["locked"] and not fake.dev.armed
    ops.hid_arm(client, 60)
    r = mk("c").release()                                                        # 没借过，但 a 还登记着：不上锁
    assert not r["locked"] and r["others"] == ["a"] and fake.dev.armed
    a.release()
    ops.hid_arm(client, 60)
    assert mk("d").release()["locked"] and not fake.dev.armed                     # 没借过、也没别人：上锁


def test_lock_fn_used(fake, mk):
    calls = []
    a = mk(lock_fn=lambda: calls.append(1) or {"ok": True, "app_paused": False})
    a.acquire(10)
    assert a.release()["lock"] == {"ok": True, "app_paused": False} and calls == [1]


# ---- 按住表 ----
def test_track_actions(fake, mk):
    a = mk()
    a.acquire(30)
    a.send([{"down": "a", "mods": ["ctrl"]}, {"down": "w"}])
    assert a.held == {"keys": [A, W], "buttons": 0}                               # mods 是这一帧的修饰位，不进按住表
    a.send([{"up": "w"}, {"press": "right"}, {"press": "left"}])
    assert a.held == {"keys": [A], "buttons": 3}
    a.send([{"up": "all"}, {"release": "left"}])
    assert a.held == {"keys": [], "buttons": 2} and a.held_names == frozenset({"button:right"})


def test_track_timeline(fake, mk):
    from stick.hidtl import OP_BTN_DOWN, OP_KEY_DOWN, OP_KEY_UP, Rec
    a = mk()
    a.acquire(30)
    a.timeline(hidtl.encode([Rec(0, OP_KEY_DOWN, W), Rec(0, OP_KEY_DOWN, Q), Rec(0, OP_KEY_UP, Q),
                             Rec(0, OP_BTN_DOWN, 4)]))
    assert a.held == {"keys": [W], "buttons": 4}
    a.note(timeline=hidtl.encode([hidtl.Rec(0, hidtl.OP_RELEASE_ALL)]))         # 别的路径发的也能记
    assert a.held == {"keys": [], "buttons": 0}
    a.note(actions=[{"down": "Q"}])
    assert a.registry.read("a", a.token)["held"]["keys"] == [Q]                  # 写回登记


# ---- 规则 6：被停下 ----
def test_foreign_lock_relocks_once(fake, client, mk):
    lost = []
    a = mk(on_lost=lost.append)
    a.acquire(60)
    a.send([{"down": "W"}])
    ops.hid_lock(client)                          # 没走登记的程序收尾：松开全部、上锁
    r = a.send([{"tap": "F5"}])
    assert r["ok"] and r["relocked"] == "lock" and lost == ["lock"] and a.lost == 1
    assert fake.dev.armed and a.held["keys"] == []                              # W 已被别人松掉，调用方自己重按
    assert a.registry.read("a", a.token)["held"]["keys"] == []


def test_relock_off(fake, client, mk):
    lost = []
    a = mk(on_lost=lost.append, relock=False)
    a.acquire(60)
    ops.hid_lock(client)
    with pytest.raises(Exception) as e:
        a.send([{"tap": "F5"}])
    assert getattr(e.value, "code", "") == "hid_locked" and lost == ["lock"] and not fake.dev.armed
    b = mk("b")
    b.acquire(60)
    ops.hid_lock(client)
    with pytest.raises(Exception) as e:           # 时间线默认不自动重拿
        b.timeline(hidtl.encode([hidtl.Rec(0, hidtl.OP_KEY_DOWN, W)]))
    assert getattr(e.value, "code", "") == "hid_locked"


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
    assert e.value.code == "hid_contended" and arms(fake) == n and not fake.dev.armed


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
    with pytest.raises(HidShareError) as e:
        a.send([{"tap": "F5"}])
    assert e.value.code == "hid_stopped"
    a.acquire(30)                                 # 显式重新借用才恢复
    assert a.send([{"tap": "F5"}])["ok"] and a.stopped is None


# ---- 规则 2：续期 ----
def test_renew_forces_arm_while_holding(fake, client, mk):
    a = mk()
    a.acquire(60)
    n = arms(fake)
    assert not a.renew()["armed"] and arms(fake) == n
    a.send([{"down": "W"}])
    assert a.renew()["armed"] and arms(fake) == n + 1                            # 按着键：一定续
    ops.hid_arm(client, 600)
    a.renew()
    assert left(fake) > 590


def test_renew_detects_released(fake, client, mk):
    lost = []
    a = mk(on_lost=lost.append)
    a.acquire(60)
    a.send([{"down": "W"}, {"down": "Q"}])
    settle()
    client.hid_timeline(hidtl.encode([hidtl.Rec(0, hidtl.OP_KEY_UP, Q)]))        # 别人只松了 Q
    settle()
    a.renew()
    assert lost == ["released"] and a.held["keys"] == []


def test_renew_relocks_after_foreign_lock(fake, client, mk):
    lost = []
    a = mk(on_lost=lost.append)
    a.acquire(60)
    ops.hid_lock(client)
    assert a.renew()["armed"] and lost == ["lock"] and fake.dev.armed


def test_keepalive_thread(fake, mk):
    a = mk(keepalive=True, keepalive_s=0.05)
    a.acquire(60)
    a.send([{"down": "W"}])
    n = arms(fake)
    time.sleep(0.4)
    assert arms(fake) > n
    a.release()
    assert not a._thread


def test_touch_extends_record(mk):
    a = mk()
    a.acquire(5)
    u0 = a.holders()[0]["until"]
    a.touch(1)
    assert a.holders()[0]["until"] == u0
    a.touch(100)
    assert a.holders()[0]["until"] > u0 + 100


# ---- 一次性进程：固定 token、不填 pid ----
def test_oneshot_attach(fake, client):
    def cli():
        return SharedHid("stick-cli", client, token="cli", pid=None, keepalive=False)

    cli().acquire(30)
    x = cli()
    assert x.attach() and x.acquired and x.seconds == 30
    x.send([{"down": "Q"}])
    other = SharedHid("pathdrive", client, keepalive=False)
    other.acquire(60)
    other.send([{"down": "W"}])
    y = cli()                                     # 下一个命令行进程：不 attach 也能收尾自己的键
    r = y.release()
    assert not r["locked"] and r["released"] == {"keys": [Q], "buttons": 0}
    settle()
    assert fake.dev.held_keys == [W]
    assert not cli().attach()                     # 已归还
    other.release()


# ---- 规则 5：收尸 ----
def _dead_pid() -> int:
    p = subprocess.run([sys.executable, "-c", "import os; print(os.getpid())"], capture_output=True, text=True)
    return int(p.stdout)


def test_reap_releases_dead_keys(fake, client, mk):
    a = mk("alive")
    a.acquire(60)
    a.send([{"down": "W"}])
    reg = a.registry
    now = time.time()
    reg.write({"v": 2, "holder": "crashed", "token": "1", "pid": _dead_pid(), "mode": "shared", "since": now,
               "until": now + 600, "held": {"keys": [Q, W], "buttons": 2}})
    client.hid_send([{"down": "Q"}, {"press": "right"}])     # 死掉那个按下的
    settle()
    reg.write({"v": 2, "holder": "expired", "token": "2", "pid": None, "mode": "shared", "since": now - 99,
               "until": now - 60, "held": {"keys": [], "buttons": 0}})
    (reg.dir / "junk-3.json").write_text("{", encoding="utf-8")
    assert [h["holder"] for h in a.holders()] == ["alive"]
    a.renew()                                     # 活着的人续期时收尸
    settle()
    assert fake.dev.held_keys == [W] and fake.dev.held_buttons == 0               # Q 与右键松了，W 是 alive 的
    assert sorted(p.name for p in reg.dir.glob("*.json")) == [f"alive-{a.token}.json"]


def test_stale_mutex_broken(mk):
    a = mk()
    reg = a.registry
    reg.dir.mkdir(parents=True, exist_ok=True)
    lk = reg.dir / ".lock"
    lk.write_text("{}", encoding="utf-8")
    old = time.time() - hidshare.LOCK_STALE_S - 5
    os.utime(lk, (old, old))
    a.acquire(10)                                 # 残留的锁被删掉
    assert a.acquired and not lk.exists()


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
    a.send([{"up": "W"}, {"tap": "F5"}])
    a.timeline(hidtl.encode([hidtl.Rec(0, hidtl.OP_KEY_DOWN, Q)]), tag="t1")
    assert fake.dev.armed and a.held["keys"] == [Q]
    with pytest.raises(HidShareError) as e:
        a.send([{"tap": "NOPE"}])
    assert e.value.code == "bad_action" and e.value.status == 400
    b = SharedHid("stick-sdk", client, keepalive=False)                          # 与本包 Client 共用同一份登记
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


def test_cross_process(fake, key, tmp_path, client):
    dev = _devices(tmp_path, fake, key)
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    p = subprocess.Popen([sys.executable, "-c", CHILD, hidshare.__file__, str(dev)], stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE, text=True, env=env)
    try:
        assert p.stdout.readline().strip() == "ready"
        sdk = SharedHid("stick-sdk", client, keepalive=False)
        sdk.acquire(30)
        sdk.send([{"tap": "F5"}])
        r = sdk.release()
        assert not r["locked"] and r["others"] == ["pathdrive"]
        settle()
        assert fake.dev.armed and fake.dev.held_keys == [W]
        p.stdin.close()
        assert p.stdout.readline().strip() == "locked"
        assert not fake.dev.armed and fake.dev.held_keys == []
    finally:
        p.kill()
        p.wait()


# 照协议文档手写的外人（模拟别的语言）：只用 O_EXCL 互斥与 JSON 文件，不 import hidshare
FOREIGN = r"""
import json, os, sys, time
d = sys.argv[1]
os.makedirs(d, exist_ok=True)
lock = os.path.join(d, ".lock")
while True:
    try:
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY); os.close(fd); break
    except FileExistsError:
        time.sleep(0.01)
now = time.time()
rec = {"v": 2, "holder": "node-bot", "token": "n1", "pid": os.getpid(), "mode": "shared",
       "since": now, "until": now + 60, "held": {"keys": [], "buttons": 0}}
with open(os.path.join(d, "node-bot-n1.json"), "w", encoding="utf-8") as f:
    json.dump(rec, f)
os.remove(lock)
print("ready", flush=True)
sys.stdin.read()
"""


def test_foreign_writer_interop(fake, client, mk):
    a = mk("stick-sdk")
    p = subprocess.Popen([sys.executable, "-c", FOREIGN, str(a.registry.dir)], stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE, text=True)
    try:
        assert p.stdout.readline().strip() == "ready"
        a.acquire(30)
        assert sorted(h["holder"] for h in a.holders()) == ["node-bot", "stick-sdk"]
        assert a.release()["others"] == ["node-bot"] and fake.dev.armed             # 认得外人的登记：不上锁
        p.stdin.close()
        p.wait(5)
        assert a.holders() == []                                                     # 外人进程没了：不算
        assert mk("b").release()["locked"]
    finally:
        p.kill()
        p.wait()


# ---- 时间线收尾的 RELEASE_ALL ----
def test_polite_rewrites_release_all(fake, mk):
    from stick.hidtl import OP_BTN_DOWN, OP_KEY_DOWN, OP_KEY_UP, OP_NOP, OP_RELEASE_ALL, Rec
    data = hidtl.encode([Rec(0, OP_KEY_DOWN, Q), Rec(5, OP_KEY_DOWN, W), Rec(5, OP_BTN_DOWN, 1),
                         Rec(9, OP_RELEASE_ALL), Rec(3, OP_RELEASE_ALL)])
    others = [{"held": {"keys": [W], "buttons": 0}}]
    out = hidtl.decode(hidshare.polite(data, {"keys": [A], "buttons": 0}, others))
    assert [(r.dt, r.op, r.a) for r in out] == [
        (0, OP_KEY_DOWN, Q), (5, OP_KEY_DOWN, W), (5, OP_BTN_DOWN, 1),
        (9, OP_KEY_UP, A), (0, OP_KEY_UP, Q), (0, hidtl.OP_BTN_UP, 1),         # W 别人也按着：不松
        (3, OP_NOP, 0)]                                                        # 已经没东西可松：保住间隔
    plain = hidtl.encode([Rec(0, OP_KEY_DOWN, Q), Rec(0, OP_KEY_UP, Q)])
    assert hidshare.polite(plain, {"keys": []}, others) == plain
    a, b = mk("a"), mk("b")
    a.acquire(30)
    assert a.polite(data) == data                                              # 没有别人：原样
    b.acquire(30)
    assert a.polite(data) != data
