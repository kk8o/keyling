"""HID 共用租约：同一台电脑上任意几个程序共用一台键灵的网络来源，谁都不把别人踢掉、不留下卡住的键。

协议（语言无关，docs/hid-share.md；登记文件格式 docs/hid-share.schema.json）是一个登记目录加六条规则，
本文件是 Python 参考实现。设备只有一份不认持有者的租约（arm 改写剩余、lock 松开全部并上锁），
登记目录补上「谁在借用、各按着什么」：

    <根>/<设备编号>/<持有者>-<token>.json   一个持有者一份登记（held 用设备 GET /v1/hid 的 held 格式）
    <根>/<设备编号>/.lock                    互斥：独占创建（O_EXCL），超过 30 秒算残留、可删

    根 = 环境变量 STICK_HOLDS，否则 ~/.esp-stick/holds

1. 借用：互斥内查冲突（独占模式）、写登记；设备租约不够才 arm，取 max(要的, 剩余)——只延长不缩短。
2. 续期：刷新登记的 until；自己按着键时一定续设备租约（设备「按着键空等 30 秒」会松开上锁）。
3. 发键：发成功就把按住表写回登记（一次性的命令行也能接着收尾）。
4. 归还：互斥内删登记；还有活着的持有者只松开自己按住的键（时间线 KEY_UP / BTN_UP），不上锁；只剩自己才上锁。
5. 收尸：登记过期（until 过了 5 秒）或进程不在了就不算；清它时它登记里还按着的键由清理者松开，
   免得别人一直续期、死掉那个按下的键永远按着。
6. 被停下：急停（boot / host / usb）不自动重拿；别人上锁、租约到期、空等，按策略重拿一次，
   10 秒内超过 3 次报 hid_contended。

本文件只用标准库、没有相对导入：别的 Python 项目可以直接复制这一个文件；在本包里传 stick.client.Client。
传输层是鸭子类型：hid()、hid_arm(s)、hid_lock()、hid_send(actions, tag)、hid_timeline(data, tag)、info()，
出错抛带 code 属性的异常。
"""
from __future__ import annotations

import contextlib
import hashlib
import hmac
import json
import os
import random
import re
import struct
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
from collections import deque
from pathlib import Path
from typing import Callable, Iterable, Optional

__all__ = ["SharedHid", "Registry", "HidShareError", "HttpTransport", "holds_dir", "list_holds", "EMERGENCY",
           "PROTOCOL", "KEYS", "BUTTONS", "held_minus", "release_records", "polite", "names_of"]

PROTOCOL = 2
HOLD_GRACE_S = 5.0      # 登记的 until 过了这么久才算过期
LOCK_STALE_S = 30.0     # .lock 存在超过这么久算残留（互斥里最多一个 HTTP 请求）
LOCK_WAIT_S = 40.0      # 等互斥最多这么久
KEEPALIVE_S = 10.0      # 后台续期间隔
ARM_MIN_S, ARM_MAX_S = 1, 600
LOST_MAX = 3            # LOST_WINDOW_S 秒内被停下超过这么多次就报 hid_contended
LOST_WINDOW_S = 10.0
EMERGENCY = frozenset({"boot", "host", "usb"})   # stopped.why：BOOT 急停、主机 disarm、USB 断开——不自动重拿
MODES = ("shared", "exclusive")
_NAME = re.compile(r"^[A-Za-z0-9_.-]{1,32}$")

# 键码表（USB HID 键盘页 0x07，与 stick.hidtl.KEYS 一致；host/tests/test_hidshare.py 核对）
KEYS: dict = {
    **{chr(ord("A") + i): 0x04 + i for i in range(26)},
    **{str(i): 0x1E + i - 1 for i in range(1, 10)}, "0": 0x27,
    "ENTER": 0x28, "ESC": 0x29, "BACKSPACE": 0x2A, "TAB": 0x2B, "SPACE": 0x2C,
    "MINUS": 0x2D, "EQUAL": 0x2E, "LBRACKET": 0x2F, "RBRACKET": 0x30, "BACKSLASH": 0x31,
    "SEMICOLON": 0x33, "QUOTE": 0x34, "GRAVE": 0x35, "COMMA": 0x36, "PERIOD": 0x37,
    "SLASH": 0x38, "CAPSLOCK": 0x39,
    **{f"F{i}": 0x3A + i - 1 for i in range(1, 13)},
    "PRINTSCREEN": 0x46, "SCROLLLOCK": 0x47, "PAUSE": 0x48,
    "INSERT": 0x49, "HOME": 0x4A, "PGUP": 0x4B, "DELETE": 0x4C, "END": 0x4D, "PGDN": 0x4E,
    "RIGHT": 0x4F, "LEFT": 0x50, "DOWN": 0x51, "UP": 0x52,
    "NUMLOCK": 0x53, "MENU": 0x65,
    **{f"F{i}": 0x68 + i - 13 for i in range(13, 25)},
    "LCTRL": 0xE0, "LSHIFT": 0xE1, "LALT": 0xE2, "LGUI": 0xE3,
    "RCTRL": 0xE4, "RSHIFT": 0xE5, "RALT": 0xE6, "RGUI": 0xE7,
}
BUTTONS = {"left": 0x01, "right": 0x02, "middle": 0x04, "back": 0x08, "forward": 0x10}
_REC = struct.Struct("<HBBbb")          # 时间线记录：dt op a b c
OP_KEY_DOWN, OP_KEY_UP, OP_BTN_DOWN, OP_BTN_UP, OP_RELEASE_ALL = 1, 2, 4, 5, 7


class HidShareError(Exception):
    """code：hid_stopped（急停，要重新 acquire）、hid_contended（被反复停下）、busy（独占冲突）、not_acquired、
    bad_args、no_device、unreachable，或设备回的 error（hid_locked、bad_action…）。"""

    def __init__(self, code: str, message: str = "", status: int = 0, data: Optional[dict] = None):
        super().__init__(f"{code}: {message}" if message else code)
        self.code = code
        self.message = message
        self.status = status
        self.data = data or {}


def _code(e: BaseException) -> str:
    return getattr(e, "code", "") or ""


def _pid_alive(pid) -> bool:
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return False
    if pid == os.getpid():
        return True
    if sys.platform == "win32":
        import ctypes

        k32 = ctypes.windll.kernel32
        h = k32.OpenProcess(0x1000, False, pid)        # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return ctypes.GetLastError() == 5          # 拒绝访问 = 进程在，只是别的用户的
        try:
            code = ctypes.c_ulong()
            return bool(k32.GetExitCodeProcess(h, ctypes.byref(code))) and code.value == 259   # STILL_ACTIVE
        finally:
            k32.CloseHandle(h)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def names_of(held) -> list:
    """按住表 {"keys":[用途码],"buttons":位} → 键名列表（鼠标键写 button:left；认不出的用途码写 0x1A）。"""
    if not isinstance(held, dict):
        return []
    names = {v: k for k, v in KEYS.items()}
    out = []
    for k in held.get("keys") or []:
        with contextlib.suppress(TypeError, ValueError):
            out.append(names.get(int(k), f"0x{int(k):02X}"))
    try:
        b = int(held.get("buttons") or 0)
    except (TypeError, ValueError):
        b = 0
    return out + [f"button:{n}" for n, bit in BUTTONS.items() if b & bit]


def empty_held() -> dict:
    return {"keys": [], "buttons": 0}


def held_minus(held: dict, others: Iterable[dict]) -> dict:
    """held 去掉别的活着的持有者也按着的（同一个键两人都按着时，归还的一方不能把它松开）。"""
    keys = set()
    buttons = 0
    for o in others:
        h = o.get("held") if isinstance(o, dict) else None
        if isinstance(h, dict):
            keys |= {int(k) for k in h.get("keys") or []}
            buttons |= int(h.get("buttons") or 0)
    return {"keys": [k for k in held.get("keys") or [] if int(k) not in keys],
            "buttons": int(held.get("buttons") or 0) & ~buttons}


def polite(data: bytes, held: dict, others: Iterable[dict]) -> bytes:
    """时间线里的 RELEASE_ALL 换成「只松开自己按住、别人没按着的」（KEY_UP 逐键、BTN_UP），第一条沿用原来的 dt。
    held 是这段之前自己按住的；边走边按 KEY_DOWN / KEY_UP / BTN_* 更新。有别的持有者时发时间线前用它，
    免得一段计划收尾的 RELEASE_ALL 把别人按着的键也松了。没有 RELEASE_ALL 时原样返回。"""
    data = bytes(data)
    if not any(op == OP_RELEASE_ALL for _, op, _, _, _ in _REC.iter_unpack(data)):
        return data
    others = list(others)
    keys, buttons = list(held.get("keys") or []), int(held.get("buttons") or 0)
    out = bytearray()
    for dt, op, a, b, c in _REC.iter_unpack(data):
        if op == OP_RELEASE_ALL:
            ups = release_records(held_minus({"keys": keys, "buttons": buttons}, others))
            if ups:
                first = bytearray(ups[:_REC.size])
                first[0:2] = struct.pack("<H", dt)
                out += first + ups[_REC.size:]
            elif dt:
                out += _REC.pack(dt, 0, 0, 0, 0)  # NOP 保住间隔
            keys, buttons = [], 0
            continue
        if op == OP_KEY_DOWN and a not in keys:
            keys.append(a)
        elif op == OP_KEY_UP:
            keys = [] if a == 0 else [k for k in keys if k != a]
        elif op == OP_BTN_DOWN:
            buttons |= a
        elif op == OP_BTN_UP:
            buttons &= ~a
        out += _REC.pack(dt, op, a, b, c)
    return bytes(out)


def release_records(held: dict) -> bytes:
    """按住表 → 松开它们的时间线记录（KEY_UP 逐键、BTN_UP 一条）。空表回 b""。"""
    out = bytearray()
    for k in held.get("keys") or []:
        out += _REC.pack(0, OP_KEY_UP, int(k), 0, 0)
    if int(held.get("buttons") or 0):
        out += _REC.pack(0, OP_BTN_UP, int(held["buttons"]) & 0xFF, 0, 0)
    return bytes(out)


# ---- 登记目录（协议本身，与语言无关） ----
def holds_dir(device_id: str, base: Optional[os.PathLike] = None) -> Path:
    root = Path(base or os.environ.get("STICK_HOLDS") or Path.home() / ".esp-stick" / "holds")
    return root / re.sub(r"[^A-Za-z0-9_.-]", "_", device_id or "unknown")


def _live(rec: dict, now: float) -> bool:
    try:
        if now > float(rec["until"]) + HOLD_GRACE_S:
            return False
    except (KeyError, TypeError, ValueError):
        return False
    pid = rec.get("pid")
    return pid is None or _pid_alive(pid)


class Registry:
    """一台设备的登记目录：互斥、读、写、删。只碰文件，不碰设备。"""

    def __init__(self, device_id: str, base: Optional[os.PathLike] = None):
        self.device_id = device_id
        self.dir = holds_dir(device_id, base)

    @contextlib.contextmanager
    def mutex(self):
        """独占创建 .lock（各语言都有：O_CREAT|O_EXCL、Node 'wx'、Go O_EXCL、.NET CreateNew）。
        存在超过 LOCK_STALE_S 秒的当残留删掉重来。"""
        self.dir.mkdir(parents=True, exist_ok=True)
        p = self.dir / ".lock"
        deadline = time.monotonic() + LOCK_WAIT_S
        while True:
            try:
                fd = os.open(p, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError:
                with contextlib.suppress(OSError):
                    if time.time() - p.stat().st_mtime > LOCK_STALE_S:
                        p.unlink()
                        continue
                if time.monotonic() > deadline:
                    raise HidShareError("busy", f"登记目录的互斥被占用超过 {LOCK_WAIT_S:.0f} 秒：{p}")
                time.sleep(0.005 + random.random() * 0.01)
                continue
            except PermissionError:              # Windows：别人正在删这个文件
                time.sleep(0.005)
                continue
            try:
                os.write(fd, json.dumps({"pid": os.getpid(), "at": time.time()}).encode())
            finally:
                os.close(fd)
            break
        try:
            yield
        finally:
            with contextlib.suppress(OSError):
                p.unlink()

    def path(self, holder: str, token: str) -> Path:
        return self.dir / f"{holder}-{token}.json"

    def read_all(self) -> list[tuple[Path, Optional[dict]]]:
        out = []
        if not self.dir.is_dir():
            return out
        for p in sorted(self.dir.glob("*.json")):
            try:
                d = json.loads(p.read_text(encoding="utf-8"))
                out.append((p, d if isinstance(d, dict) else None))
            except (OSError, ValueError):
                out.append((p, None))
        return out

    def holds(self, now: Optional[float] = None) -> list[dict]:
        now = time.time() if now is None else now
        return [d for _, d in self.read_all() if d is not None and _live(d, now)]

    def reap(self, now: Optional[float] = None) -> list[dict]:
        """删掉过期 / 进程不在的登记（要在互斥里调），返回被删的里面还按着键的那些（由调用方松开）。"""
        now = time.time() if now is None else now
        dead = []
        for p, d in self.read_all():
            if d is not None and _live(d, now):
                continue
            with contextlib.suppress(OSError):
                p.unlink()
            h = (d or {}).get("held") or {}
            if isinstance(h, dict) and (h.get("keys") or h.get("buttons")):
                dead.append(d)
        return dead

    def write(self, rec: dict) -> None:
        p = self.path(rec["holder"], rec["token"])
        tmp = p.with_name(p.name + f".{os.getpid()}.tmp")
        tmp.write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")
        for i in range(20):
            try:
                os.replace(tmp, p)
                return
            except PermissionError:              # Windows：别人正在读
                time.sleep(0.005 * (i + 1))
        os.replace(tmp, p)

    def read(self, holder: str, token: str) -> Optional[dict]:
        with contextlib.suppress(OSError, ValueError):
            d = json.loads(self.path(holder, token).read_text(encoding="utf-8"))
            return d if isinstance(d, dict) else None
        return None

    def remove(self, holder: str, token: str) -> None:
        with contextlib.suppress(OSError):
            self.path(holder, token).unlink()


def list_holds(device_id: str, base: Optional[os.PathLike] = None) -> list[dict]:
    """这台设备现在活着的登记（只读，不清理）。"""
    return Registry(device_id, base).holds()


# ---- 不依赖本包的 HTTP 签名（单文件用） ----
class HttpTransport:
    """最小的设备客户端：HMAC 签名（stick-v1）、复用回复里的 X-Stick-Nonce、bad_nonce 换一个重发。"""

    def __init__(self, url: str, key, timeout: float = 6.0):
        if "://" not in url:
            url = "http://" + url
        self.url = url.rstrip("/")
        self.key = bytes.fromhex(key) if isinstance(key, str) else bytes(key)
        self.timeout = timeout
        self._nonce: Optional[str] = None
        self._mu = threading.Lock()

    def _raw(self, method: str, uri: str, body: bytes, headers: dict) -> tuple[int, dict, Optional[str]]:
        req = urllib.request.Request(self.url + uri, data=body if method != "GET" else None, method=method,
                                     headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                status, data, n = r.status, r.read(), r.headers.get("X-Stick-Nonce")
        except urllib.error.HTTPError as e:
            status, data, n = e.code, e.read(), e.headers.get("X-Stick-Nonce") if e.headers else None
        except (urllib.error.URLError, OSError) as e:
            raise HidShareError("unreachable", f"{self.url}：{e}") from e
        try:
            d = json.loads(data.decode("utf-8", "replace")) if data else {}
        except ValueError:
            d = {}
        return status, d if isinstance(d, dict) else {}, n

    def request(self, method: str, uri: str, body: bytes = b"", ctype: str = "application/json",
                auth: bool = True) -> dict:
        sha = hashlib.sha256(body).hexdigest()
        with self._mu:
            for attempt in (0, 1):
                headers = {"Content-Type": ctype, "X-Stick-Sha256": sha}
                cached = False
                if auth:
                    n, self._nonce = self._nonce, None
                    cached = n is not None
                    if n is None:
                        st, d, _ = self._raw("GET", "/v1/nonce", b"", {})
                        n = d.get("nonce")
                        if not n:
                            raise HidShareError("bad_response", "没有 nonce", st)
                    msg = f"stick-v1\n{method}\n{uri}\n{n}\n{sha}".encode("utf-8")
                    headers["Authorization"] = f"Stick {n}:{hmac.new(self.key, msg, hashlib.sha256).hexdigest()}"
                st, d, nn = self._raw(method, uri, body, headers)
                if nn:
                    self._nonce = nn
                if cached and attempt == 0 and st == 401 and d.get("error") == "bad_nonce":
                    continue
                if st >= 400:
                    raise HidShareError(d.get("error") or f"http_{st}", d.get("message", ""), st, d)
                return d
        raise AssertionError("unreachable")

    def _json(self, method: str, uri: str, obj=None) -> dict:
        return self.request(method, uri, json.dumps(obj).encode("utf-8") if obj is not None else b"")

    def info(self) -> dict:
        return self.request("GET", "/v1/info", auth=False)

    def hid(self) -> dict:
        return self._json("GET", "/v1/hid")

    def hid_arm(self, seconds: int = 60) -> dict:
        return self._json("POST", "/v1/hid/arm", {"seconds": int(seconds)})

    def hid_lock(self) -> dict:
        return self._json("POST", "/v1/hid/lock")

    def hid_send(self, actions: list, tag: Optional[str] = None) -> dict:
        body = {"actions": actions}
        if tag is not None:
            body["tag"] = tag
        return self._json("POST", "/v1/hid", body)

    def hid_timeline(self, data: bytes, tag: Optional[str] = None) -> dict:
        return self.request("POST", "/v1/hid/timeline" + (f"?tag={tag}" if tag is not None else ""), bytes(data),
                            "application/octet-stream")


def _devices_file() -> Path:
    return Path(os.environ.get("STICK_DEVICES") or Path.home() / ".esp-stick" / "secrets" / "devices.json")


# ---- 持有者 ----
class SharedHid:
    """一个持有者。线程安全。

        hid = SharedHid("my-tool", client)            # 或 SharedHid.from_devices("my-tool", url=...)
        with hid.borrow(60):                           # = acquire(60) … release()
            hid.send([{"down": "W"}])

    参数：
      token      登记的身份；省略时每个实例随机。一次性进程（命令行）用固定 token 接上上次的登记与按住表。
      pid        登记里的进程号，进程没了登记就不算；默认本进程。一次性进程传 None，只按 until 过期。
      mode       shared（默认）或 exclusive：独占时别人借不到（busy），有别人在借时自己也借不到。
      keepalive  后台每 keepalive_s 秒 renew；False 时由调用方自己续（如执行器）。
      relock     send 遇到别人上锁 / 租约到期时重拿一次再发（默认 True）；False 只记 lost、原样抛错。
      on_lost    自己按住的键被别人松掉时调（why：lock lease idle released boot host usb），调之前按住表已清空。
      lock_fn    最后一个归还时怎么上锁（默认 transport.hid_lock()）。
    """

    def __init__(self, holder: str, transport, *, token: Optional[str] = None, pid="self", mode: str = "shared",
                 device_id: Optional[str] = None, holds_base: Optional[os.PathLike] = None,
                 keepalive: bool = True, keepalive_s: float = KEEPALIVE_S, relock: bool = True,
                 on_lost: Optional[Callable[[str], None]] = None, lock_fn: Optional[Callable[[], dict]] = None):
        if not isinstance(holder, str) or not _NAME.match(holder):
            raise HidShareError("bad_args", "holder 要是 1–32 个 [A-Za-z0-9_.-]")
        if token is not None and (not isinstance(token, str) or not _NAME.match(token)):
            raise HidShareError("bad_args", "token 要是 1–32 个 [A-Za-z0-9_.-]")
        if mode not in MODES:
            raise HidShareError("bad_args", f"mode 只认 {' '.join(MODES)}")
        self.holder = holder
        self.t = transport
        self.token = token or uuid.uuid4().hex[:12]
        self.pid = os.getpid() if pid == "self" else pid
        self.mode = mode
        self._device_id = device_id
        self._base = holds_base
        self._reg: Optional[Registry] = None
        self.keepalive = keepalive
        self.keepalive_s = keepalive_s
        self.relock = relock
        self.on_lost = on_lost
        self._lock_fn = lock_fn or (lambda: self.t.hid_lock())
        self.seconds = 60
        self.acquired = False
        self.stopped: Optional[dict] = None
        self.lost = 0
        self.last_lost: Optional[str] = None
        self._lost_at: deque = deque()
        self._stopped0 = None
        self._keys: list = []                    # 自己按住的键（用途码，按下的先后）
        self._buttons = 0                        # 自己按住的鼠标键位
        self._since = 0.0
        self._until = 0.0
        self._mu = threading.RLock()
        self._stop_evt = threading.Event()
        self._thread: Optional[threading.Thread] = None

    @classmethod
    def from_devices(cls, holder: str, device: Optional[str] = None, url: Optional[str] = None,
                     devices_file: Optional[os.PathLike] = None, timeout: float = 6.0, **kw) -> "SharedHid":
        """读配对文件（默认 ~/.esp-stick/secrets/devices.json，STICK_DEVICES 可改）取密钥；url 省略用记录的
        last_ip。只配对了一台时 device 可省。"""
        path = Path(devices_file) if devices_file else _devices_file()
        try:
            devs = (json.loads(path.read_text(encoding="utf-8")).get("devices") or {})
        except (OSError, ValueError) as e:
            raise HidShareError("no_device", f"读不了配对文件 {path}：{e}") from e
        if device is None:
            if len(devs) != 1:
                raise HidShareError("no_device", f"配对文件里有 {len(devs)} 台设备：给 device")
            device = next(iter(devs))
        d = devs.get(device)
        if not d or not d.get("key"):
            raise HidShareError("no_device", f"配对文件里没有 {device} 的密钥")
        if not url:
            ip = (d.get("last_ip") or "").strip()
            if not ip:
                raise HidShareError("no_device", f"{device} 没有记录地址：给 url")
            url = "http://" + ip
        return cls(holder, HttpTransport(url, d["key"], timeout), device_id=device, **kw)

    # ---- 属性 ----
    @property
    def device_id(self) -> str:
        if self._device_id is None:
            try:
                self._device_id = str(self.t.info().get("id") or "") or None
            except Exception:
                self._device_id = None
            if not self._device_id:
                self._device_id = re.sub(r"^https?://", "", str(getattr(self.t, "url", "unknown")))
        return self._device_id

    @property
    def registry(self) -> Registry:
        if self._reg is None:
            self._reg = Registry(self.device_id, self._base)
        return self._reg

    @property
    def dir(self) -> Path:
        return self.registry.dir

    @property
    def held(self) -> dict:
        """自己按住的：{"keys": [用途码], "buttons": 位}（同设备 GET /v1/hid 的 held）。"""
        with self._mu:
            return {"keys": list(self._keys), "buttons": self._buttons}

    @property
    def held_names(self) -> frozenset:
        return frozenset(names_of(self.held))

    def holders(self, others_only: bool = False) -> list[dict]:
        hs = self.registry.holds()
        return [h for h in hs if not self._mine(h)] if others_only else hs

    def _mine(self, rec: dict) -> bool:
        return rec.get("holder") == self.holder and rec.get("token") == self.token

    # ---- 登记 ----
    def _record(self) -> dict:
        return {"v": PROTOCOL, "holder": self.holder, "token": self.token, "pid": self.pid, "mode": self.mode,
                "since": round(self._since, 3), "until": round(self._until, 3), "held": self.held}

    def _save(self) -> None:
        if self.acquired:
            self.registry.write(self._record())

    def touch(self, min_left_s: float) -> None:
        """登记剩余不到 min_left_s 秒就延到 min_left_s + 15 秒（执行期间由调用方顺手调，几乎不写盘）。"""
        with self._mu:
            if not self.acquired or self._until - time.time() >= min_left_s:
                return
            self._until = time.time() + min_left_s + 15
            self._save()

    # ---- 设备 ----
    def _arm_at_least(self, seconds: int, st: dict, force: bool = False) -> bool:
        """租约剩余 < seconds（或 force）才 arm，取 max(seconds, 剩余)：只延长不缩短。"""
        left = int(float(st.get("armed_left_s") or 0)) if st.get("armed") else 0
        if not force and left >= seconds:
            return False
        self.t.hid_arm(max(ARM_MIN_S, min(ARM_MAX_S, max(int(seconds), left))))
        return True

    def _reap(self, st: Optional[dict] = None) -> list[str]:
        """（互斥里）清掉死掉的登记；设备还解锁着就替它们松开还按着的键。返回被清的持有者名。"""
        dead = self.registry.reap()
        if not dead:
            return []
        if st is None or st.get("armed"):
            live = self.registry.holds()
            data = b"".join(release_records(held_minus(d.get("held") or {}, live)) for d in dead)
            if data:
                with contextlib.suppress(Exception):
                    self.t.hid_timeline(data, None)
        return [d.get("holder") for d in dead]

    def acquire(self, seconds: int = 60, wait: float = 0.0) -> dict:
        """借用：（独占冲突时最多等 wait 秒，等不到报 busy）登记、确保设备租约剩余 ≥ seconds（只延长）。
        可重复调（续期并改要的秒数）。返回 {"ok","armed","holders","hid"（arm 之前的 GET /v1/hid）,"reaped"}。"""
        seconds = int(seconds)
        if not ARM_MIN_S <= seconds <= ARM_MAX_S:
            raise HidShareError("bad_args", f"seconds 要是 {ARM_MIN_S}–{ARM_MAX_S}")
        deadline = time.monotonic() + max(0.0, wait)
        with self._mu:
            st = self.t.hid()
            if self.acquired:
                self._check(st)
            else:
                self._stopped0 = st.get("stopped")
                old = self.registry.read(self.holder, self.token)        # 固定 token：接上上次的按住表
                h = (old or {}).get("held") if old and _live(old, time.time()) else None
                self._keys = [int(k) for k in (h or {}).get("keys") or []]
                self._buttons = int((h or {}).get("buttons") or 0)
                self._since = float((old or {}).get("since") or 0) if h is not None else 0.0
            while True:
                with self.registry.mutex():
                    reaped = self._reap(st)
                    others = self.holders(others_only=True)
                    clash = [h for h in others if h.get("mode") == "exclusive" or self.mode == "exclusive"]
                    if not clash:
                        now = time.time()
                        self._since = self._since or now
                        self._until = now + seconds
                        self.seconds = seconds
                        self.acquired = True
                        self._save()
                        break
                if time.monotonic() >= deadline:
                    raise HidShareError("busy", "设备正被独占使用" if any(h.get("mode") == "exclusive" for h in clash)
                                        else "要独占，但还有别的程序在借用",
                                        data={"holders": [{"holder": h.get("holder"), "mode": h.get("mode")}
                                                          for h in clash]})
                time.sleep(0.2)
            try:
                armed = self._arm_at_least(seconds, st)
            except BaseException:
                self.registry.remove(self.holder, self.token)
                self.acquired = False
                raise
            self.stopped = None
            self._start_keepalive()
            return {"ok": True, "armed": armed, "holders": len(others) + 1, "hid": st, "reaped": reaped}

    def attach(self) -> bool:
        """一次性进程接上自己上次的登记（固定 token）：登记还活着就读回 until、按住表，算作已借用（不 arm、
        不起后台续期）；没有或已过期回 False。"""
        with self._mu:
            old = self.registry.read(self.holder, self.token)
            if not old or not _live(old, time.time()):
                return False
            h = old.get("held") if isinstance(old.get("held"), dict) else {}
            self._keys = [int(k) for k in h.get("keys") or []]
            self._buttons = int(h.get("buttons") or 0)
            self._since = float(old.get("since") or 0)
            self._until = float(old.get("until") or 0)
            self.seconds = max(ARM_MIN_S, min(ARM_MAX_S, int(self._until - self._since) or 60))
            self.mode = old.get("mode") if old.get("mode") in MODES else self.mode
            self.acquired = True
            return True

    def renew(self) -> dict:
        """续期：刷新登记；按着键时一定续设备租约，否则剩余不到 seconds 的一半才续；顺带收尸。
        急停抛 hid_stopped；被停下而 relock=False 时只记 lost 不重拿；被反复停下抛 hid_contended。"""
        with self._mu:
            if not self.acquired:
                raise HidShareError("not_acquired", "还没 acquire")
            st = self.t.hid()
            why = self._check(st)
            self._until = time.time() + self.seconds
            self._save()
            with self.registry.mutex():
                self._reap(st)
            left = float(st.get("armed_left_s") or 0) if st.get("armed") else 0.0
            if not st.get("armed"):
                if why is None:
                    self._lost("lock")
                armed = self.relock and self._arm_at_least(self.seconds, {}, force=True)
            elif self._keys or self._buttons:
                armed = self._arm_at_least(self.seconds, st, force=True)
            elif left < self.seconds / 2:
                armed = self._arm_at_least(self.seconds, st)
            else:
                armed = False
            return {"ok": True, "armed": bool(armed), "hid": st}

    def _check(self, st: dict) -> Optional[str]:
        """看 GET /v1/hid：stopped 变了——急停进入 stopped 并抛 hid_stopped，租约到期 / 空等记 lost；
        设备解锁着而自己按着的键不全在设备的 held 里，记 lost("released")。返回记下的原因。"""
        s = st.get("stopped")
        if s != self._stopped0:
            self._stopped0 = s
            why = (s or {}).get("why", "")
            if why in EMERGENCY:
                self._halt(s)
                raise HidShareError("hid_stopped", f"HID 被急停（{why}）：重新 acquire 才能再发", data={"hid": st})
            if why:
                self._lost(why)
                return why
        h = st.get("held")
        if st.get("armed") and isinstance(h, dict) and (self._keys or self._buttons):
            if not set(self._keys) <= set(h.get("keys") or []) or self._buttons & ~int(h.get("buttons") or 0):
                self._lost("released")
                return "released"
        return None

    def _halt(self, stopped: dict) -> None:
        self.stopped = stopped
        self._keys, self._buttons = [], 0
        self.acquired = False
        self._stop_evt.set()
        self.registry.remove(self.holder, self.token)
        self._notify((stopped or {}).get("why", "host"))

    def _notify(self, why: str) -> None:
        self.last_lost = why
        if self.on_lost:
            with contextlib.suppress(Exception):
                self.on_lost(why)

    def _lost(self, why: str) -> None:
        now = time.monotonic()
        self.lost += 1
        self._lost_at.append(now)
        while self._lost_at and now - self._lost_at[0] > LOST_WINDOW_S:
            self._lost_at.popleft()
        self._keys, self._buttons = [], 0
        self._save()
        self._notify(why)
        if len(self._lost_at) > LOST_MAX:
            raise HidShareError("hid_contended",
                                f"{LOST_WINDOW_S:.0f} 秒内被停下或松开 {len(self._lost_at)} 次，不再重拿："
                                "stick hid-holds 看谁在用，让它也走共用租约（docs/hid-share.md）",
                                data={"lost": self.lost, "why": why})

    # ---- 按住表 ----
    def _key_down(self, code: int) -> None:
        if code not in self._keys:
            self._keys.append(code)

    def _key_up(self, code: int) -> None:
        if code in self._keys:
            self._keys.remove(code)

    def _note_actions(self, actions: Iterable) -> None:
        for a in actions:
            if not isinstance(a, dict):
                continue
            if "down" in a and str(a["down"]).upper() in KEYS:
                self._key_down(KEYS[str(a["down"]).upper()])
            elif "up" in a:
                v = str(a["up"]).upper()
                if v == "ALL":
                    self._keys = []
                elif v in KEYS:
                    self._key_up(KEYS[v])
            elif "press" in a and str(a["press"]).lower() in BUTTONS:
                self._buttons |= BUTTONS[str(a["press"]).lower()]
            elif "release" in a and str(a["release"]).lower() in BUTTONS:
                self._buttons &= ~BUTTONS[str(a["release"]).lower()]

    def _note_timeline(self, data: bytes) -> None:
        for _dt, op, a, _b, _c in _REC.iter_unpack(bytes(data)[: len(data) - len(data) % _REC.size]):
            if op == OP_KEY_DOWN:
                self._key_down(a)
            elif op == OP_KEY_UP:
                self._keys = [] if a == 0 else [k for k in self._keys if k != a]
            elif op == OP_BTN_DOWN:
                self._buttons |= a
            elif op == OP_BTN_UP:
                self._buttons &= ~a
            elif op == OP_RELEASE_ALL:
                self._keys, self._buttons = [], 0

    def note(self, actions: Optional[list] = None, timeline: Optional[bytes] = None) -> None:
        """不经本对象、自己发出去的动作或时间线：记进按住表并写回登记（如命令行经 ops.hid_send 发、SDK 自己传段）。"""
        with self._mu:
            if actions:
                self._note_actions(actions)
            if timeline:
                self._note_timeline(timeline)
            self._save()

    # ---- 发送 ----
    def _deliver(self, fn: Callable[[], dict], relock: bool) -> tuple[dict, Optional[str]]:
        if self.stopped is not None:
            raise HidShareError("hid_stopped", "HID 被急停过：重新 acquire 才能再发", data={"stopped": self.stopped})
        if not self.acquired:
            raise HidShareError("not_acquired", "先 acquire（借用）再发")
        relocked = None
        for attempt in (0, 1):
            try:
                return fn(), relocked
            except Exception as e:
                if _code(e) != "hid_locked" or attempt:
                    raise
                st = self.t.hid()
                why = self._check(st)                # 急停在这里抛
                if st.get("armed"):                  # 这期间别人又解锁了
                    continue
                if why is None:
                    self._lost("lock")
                    why = "lock"
                if not relock:
                    raise
                relocked = why
                self._arm_at_least(self.seconds, {}, force=True)
        raise AssertionError("unreachable")

    def send(self, actions: list, tag: Optional[str] = None, relock: Optional[bool] = None) -> dict:
        """发 JSON 动作（同 POST /v1/hid）并记进按住表。hid_locked 时：急停抛 hid_stopped；别人上锁 / 租约到期，
        relock 就重拿一次再发（结果带 relocked: 原因，on_lost 已调），被反复停下抛 hid_contended。"""
        if not isinstance(actions, list) or not actions:
            raise HidShareError("bad_args", "actions 要是非空列表")
        with self._mu:
            r, relocked = self._deliver(lambda: self.t.hid_send(actions, tag), self.relock if relock is None else relock)
            self._note_actions(actions)
            self._save()
            out = dict(r) if isinstance(r, dict) else {"ok": True}
            if relocked:
                out["relocked"] = relocked
            return out

    def polite(self, data: bytes) -> bytes:
        """有别的活着的持有者时，把时间线里的 RELEASE_ALL 换成只松开自己按住的（模块函数 polite）；没有别人原样返回。"""
        with self._mu:
            others = self.holders(others_only=True)
            return polite(data, self.held, others) if others else bytes(data)

    def timeline(self, data: bytes, tag: Optional[str] = None, relock: bool = False) -> dict:
        """发时间线（同 POST /v1/hid/timeline）并记进按住表。默认不自动重拿：一段时间线常依赖前一段，
        前面的被清掉后接着播后面的不安全。"""
        with self._mu:
            r, relocked = self._deliver(lambda: self.t.hid_timeline(bytes(data), tag), relock)
            self._note_timeline(data)
            self._save()
            out = dict(r) if isinstance(r, dict) else {"ok": True}
            if relocked:
                out["relocked"] = relocked
            return out

    def release(self, lock: bool = True, force: bool = False) -> dict:
        """归还：停后台续期、删登记、收尸。还有别的活着的持有者：只松开自己按住的键，不上锁（force 时照样上锁）；
        只剩自己（且 lock）：上锁（lock_fn）。没 acquire 过也能调（固定 token 时会接上上次的按住表）。
        返回 {"ok","locked","others","lock","released"（松开的按住表）,"reaped"}。"""
        self._stop_evt.set()
        t = self._thread
        if t is not None and t is not threading.current_thread():
            t.join(timeout=3)
        with self._mu:
            self._thread = None
            if not self.acquired:                # 一次性进程：接上登记里的按住表
                old = self.registry.read(self.holder, self.token)
                if old and isinstance(old.get("held"), dict):
                    self._keys = [int(k) for k in old["held"].get("keys") or []]
                    self._buttons = int(old["held"].get("buttons") or 0)
            held = self.held
            out: dict = {"ok": True, "locked": False, "others": [], "released": empty_held(), "reaped": []}
            with self.registry.mutex():
                self.registry.remove(self.holder, self.token)
                self.acquired = False
                out["reaped"] = self._reap()
                others = self.registry.holds()
                out["others"] = [h.get("holder") for h in others]
                if others and not force:
                    mine = held_minus(held, others)
                    data = release_records(mine)
                    if data:
                        try:
                            self.t.hid_timeline(data, None)
                            out["released"] = mine
                        except Exception as e:   # 已被上锁 = 设备已松开全部
                            out["release_error"] = _code(e) or str(e)
                elif lock:
                    out["lock"] = self._lock_fn()
                    out["locked"] = True
            self._keys, self._buttons = [], 0
            return out

    @contextlib.contextmanager
    def borrow(self, seconds: int = 60, wait: float = 0.0):
        self.acquire(seconds, wait)
        try:
            yield self
        finally:
            self.release()

    def __enter__(self) -> "SharedHid":
        if not self.acquired:
            self.acquire(self.seconds)
        return self

    def __exit__(self, *exc) -> bool:
        self.release()
        return False

    # ---- 后台续期 ----
    def _start_keepalive(self) -> None:
        if not self.keepalive or (self._thread is not None and self._thread.is_alive()):
            return
        self._stop_evt = threading.Event()
        evt = self._stop_evt
        self._thread = threading.Thread(target=self._run_keepalive, args=(evt,), daemon=True,
                                        name=f"hidshare-{self.holder}")
        self._thread.start()

    def _run_keepalive(self, evt: threading.Event) -> None:
        while not evt.wait(self.keepalive_s):
            try:
                self.renew()
            except HidShareError as e:
                if e.code in ("hid_stopped", "not_acquired", "hid_contended"):
                    return                       # 急停、已归还、被反复停下：不再在后台重拿
            except Exception:
                pass                             # 断网等：下一轮再试；设备那边最多一个租约后自己停下
