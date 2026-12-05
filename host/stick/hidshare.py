"""HID 共用租约：同一台电脑上几个程序共用一台键灵的网络来源，谁都不把别人踢掉（docs/hid-share.md）。

设备只有一份网络来源的租约，不认持有者：任何带密钥的请求都能 arm、lock，arm 把剩余时间「改成」新值
（可能缩短别人的），lock 松开全部键并上锁（别人按着的键也松了，再发就 403 hid_locked）。
本模块在主机上补一层「借用登记」，规则只有四条：

1. 借用（acquire）：在登记目录写一条自己的登记，再确保设备租约剩余 ≥ 要的秒数——只延长、不缩短。
2. 续期（renew，默认后台每 10 秒）：刷新登记；按着键时照常续设备租约，免得设备按「按着键空等 30 秒」处理。
3. 归还（release）：删掉自己的登记；还有别的活着的持有者就只松开自己按住的键、不上锁；只剩自己才上锁。
4. 被外部上锁（没走登记的程序 lock、租约到期、按着键空等）：发送时遇到 403 hid_locked 就重拿一次租约再发、
   通知 on_lost；10 秒内超过 3 次就报 hid_contended，不再循环。急停（BOOT、disarm、USB）不自动重拿：
   报 hid_stopped，要调用方重新 acquire（人按了急停，程序不能悄悄接着按键）。

登记按设备编号分目录：~/.esp-stick/holds/<设备编号>/（STICK_HOLDS 可改），一个持有者一个 JSON 文件，
改动都在同目录的 .lock 文件锁里做。持有者进程没了、或登记过期超过 5 秒，就当不在了。

本文件只用标准库、不引用本包别的模块：第三方程序（如无限工坊的本机扩展）可以直接复制这一个文件使用，
用 SharedHid.from_devices(...) 读配对文件自己签名；在本包里传 stick.client.Client 即可（鸭子类型：hid()、
hid_arm(s)、hid_lock()、hid_send(actions, tag)、info()，出错抛带 code 属性的异常）。
"""
from __future__ import annotations

import contextlib
import hashlib
import hmac
import json
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
from collections import deque
from pathlib import Path
from typing import Callable, Optional

__all__ = ["SharedHid", "HidShareError", "HttpTransport", "holds_dir", "list_holds", "EMERGENCY"]

PROTOCOL = 1            # 登记文件的格式版本
HOLD_GRACE_S = 5.0      # 登记的 until 过了这么久才算过期
KEEPALIVE_S = 10.0      # 后台续期间隔（设备「按着键空等」是 30 秒）
ARM_MIN_S, ARM_MAX_S = 1, 600
LOST_MAX = 3            # LOST_WINDOW_S 秒内被外部上锁超过这么多次就报 hid_contended
LOST_WINDOW_S = 10.0
EMERGENCY = frozenset({"boot", "host", "usb"})   # stopped.why：BOOT 急停、主机 disarm、USB 断开——不自动重拿
_NAME = re.compile(r"^[A-Za-z0-9_.:-]{1,32}$")
_MOD_KEYS = {"ctrl": "LCTRL", "shift": "LSHIFT", "alt": "LALT", "gui": "LGUI",
             "rctrl": "RCTRL", "rshift": "RSHIFT", "ralt": "RALT", "rgui": "RGUI"}


class HidShareError(Exception):
    """code：hid_stopped（急停，要重新 acquire）、hid_contended（被反复上锁）、not_acquired、bad_args、
    no_device、unreachable，或设备回的 error（hid_locked、bad_action…）。"""

    def __init__(self, code: str, message: str = "", status: int = 0, data: Optional[dict] = None):
        super().__init__(f"{code}: {message}" if message else code)
        self.code = code
        self.message = message
        self.status = status
        self.data = data or {}


def _code(e: BaseException) -> str:
    return getattr(e, "code", "") or ""


# ---- 登记目录 ----
def holds_dir(device_id: str, base: Optional[os.PathLike] = None) -> Path:
    root = Path(base or os.environ.get("STICK_HOLDS") or Path.home() / ".esp-stick" / "holds")
    return root / re.sub(r"[^A-Za-z0-9_.-]", "_", device_id or "unknown")


def _pid_alive(pid: int) -> bool:
    if not isinstance(pid, int) or pid <= 0:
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


@contextlib.contextmanager
def _file_lock(d: Path):
    """跨进程互斥：登记目录里的 .lock 文件（Windows msvcrt.locking，其它 fcntl.flock）。"""
    d.mkdir(parents=True, exist_ok=True)
    f = open(d / ".lock", "a+b")
    try:
        if sys.platform == "win32":
            import msvcrt

            f.seek(0)
            deadline = time.monotonic() + 10
            while True:
                try:
                    msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    if time.monotonic() > deadline:
                        raise HidShareError("busy", f"登记目录被占用超过 10 秒：{d}")
                    time.sleep(0.01)
            try:
                yield
            finally:
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(f.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(f.fileno(), fcntl.LOCK_UN)
    finally:
        f.close()


def _read_holds(d: Path, now: float, clean: bool = False) -> list[dict]:
    out = []
    if not d.is_dir():
        return out
    for p in sorted(d.glob("*.json")):
        try:
            h = json.loads(p.read_text(encoding="utf-8"))
            live = _pid_alive(int(h.get("pid") or 0)) and now <= float(h.get("until") or 0) + HOLD_GRACE_S
        except (OSError, ValueError, TypeError):
            h, live = None, False
        if live:
            out.append(h)
        elif clean:
            with contextlib.suppress(OSError):
                p.unlink()
    return out


def list_holds(device_id: str, base: Optional[os.PathLike] = None) -> list[dict]:
    """这台设备现在活着的登记：[{"holder","pid","token","since","until","held"}]（只读，不清理过期的）。"""
    return _read_holds(holds_dir(device_id, base), time.time())


# ---- 不依赖本包的 HTTP 签名（第三方单文件用） ----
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

    def _request(self, method: str, uri: str, obj=None, auth: bool = True) -> dict:
        body = json.dumps(obj).encode("utf-8") if obj is not None else b""
        sha = hashlib.sha256(body).hexdigest()
        with self._mu:
            for attempt in (0, 1):
                headers = {"Content-Type": "application/json", "X-Stick-Sha256": sha}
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

    def info(self) -> dict:
        return self._request("GET", "/v1/info", auth=False)

    def hid(self) -> dict:
        return self._request("GET", "/v1/hid")

    def hid_arm(self, seconds: int = 60) -> dict:
        return self._request("POST", "/v1/hid/arm", {"seconds": int(seconds)})

    def hid_lock(self) -> dict:
        return self._request("POST", "/v1/hid/lock")

    def hid_send(self, actions: list, tag: Optional[str] = None) -> dict:
        body = {"actions": actions}
        if tag is not None:
            body["tag"] = tag
        return self._request("POST", "/v1/hid", body)


def _devices_file() -> Path:
    return Path(os.environ.get("STICK_DEVICES") or Path.home() / ".esp-stick" / "secrets" / "devices.json")


# ---- 共用租约 ----
class SharedHid:
    """一个持有者（一个程序里的一个使用方）。线程安全。

        hid = SharedHid("pathdrive", client)          # 或 SharedHid.from_devices("pathdrive", url=...)
        with hid.borrow(60):                           # = acquire(60) … release()
            hid.send([{"down": "W"}])
            ...
            hid.send([{"up": "W"}])

    on_lost(why) 在自己按住的键被别人松掉时调（why：lock 外部上锁、lease 租约到期、idle 按着键空等、
    released 被 RELEASE_ALL 之类松开、boot / host / usb 急停），调之前 held 已清空：调用方按自己的状态重新按下。
    keepalive=False 时不起后台线程，由调用方自己按时 renew()（软件层 SDK 执行器就是这样：它自己续期）。"""

    def __init__(self, holder: str, transport, *, device_id: Optional[str] = None,
                 holds_base: Optional[os.PathLike] = None, keepalive: bool = True,
                 on_lost: Optional[Callable[[str], None]] = None,
                 lock_fn: Optional[Callable[[], dict]] = None):
        if not isinstance(holder, str) or not _NAME.match(holder):
            raise HidShareError("bad_args", "holder 要是 1–32 个 [A-Za-z0-9_.:-]")
        self.holder = holder
        self.t = transport
        self._device_id = device_id
        self._base = holds_base
        self.keepalive = keepalive
        self.on_lost = on_lost
        self._lock_fn = lock_fn or (lambda: self.t.hid_lock())
        self.token = uuid.uuid4().hex[:12]
        self.seconds = 60
        self.acquired = False
        self.stopped: Optional[dict] = None          # 急停后的 stopped（要重新 acquire）
        self.lost = 0                                # 被别人松掉 / 上锁的次数
        self.last_lost: Optional[str] = None
        self._lost_at: deque = deque()
        self._stopped0 = None                        # acquire 时设备的 stopped（变了才算新的停下）
        self._keys: set = set()                      # 自己按住的键（键名大写）
        self._buttons: set = set()                   # 自己按住的鼠标键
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
    def dir(self) -> Path:
        return holds_dir(self.device_id, self._base)

    @property
    def held(self) -> frozenset:
        """自己按住、还没松开的键与鼠标键（键名大写；鼠标键写 button:left）。"""
        with self._mu:
            return frozenset(self._keys | {f"button:{b}" for b in self._buttons})

    def holders(self, others_only: bool = False) -> list[dict]:
        hs = list_holds(self.device_id, self._base)
        return [h for h in hs if h.get("token") != self.token] if others_only else hs

    # ---- 登记 ----
    def _record_path(self) -> Path:
        return self.dir / f"{self.holder.replace(':', '_')}-{self.token}.json"

    def _write_record(self, now: float) -> None:
        rec = {"v": PROTOCOL, "holder": self.holder, "pid": os.getpid(), "token": self.token,
               "since": round(now, 3), "until": round(self._until, 3), "held": sorted(self.held)}
        p = self._record_path()
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, p)

    def touch(self, min_left_s: float) -> None:
        """登记剩余不到 min_left_s 秒就延到 min_left_s + 15 秒（执行期间由调用方顺手调，几乎不写盘）。"""
        with self._mu:
            if not self.acquired:
                return
            now = time.time()
            if self._until - now >= min_left_s:
                return
            self._until = now + min_left_s + 15
            with _file_lock(self.dir):
                self._write_record(now)

    # ---- 设备 ----
    def _arm_at_least(self, seconds: int, st: dict, force: bool = False) -> bool:
        """设备租约剩余 < seconds（或 force）才 arm，且取 max(seconds, 剩余)：只延长不缩短。返回 arm 了没有。"""
        left = int(float(st.get("armed_left_s") or 0)) if st.get("armed") else 0
        if not force and left >= seconds:
            return False
        self.t.hid_arm(max(ARM_MIN_S, min(ARM_MAX_S, max(int(seconds), left))))
        return True

    def acquire(self, seconds: int = 60) -> dict:
        """借用：登记、确保设备租约剩余 ≥ seconds（只延长）。可重复调（就是续期并改要的秒数）。
        返回 {"ok", "armed", "holders"（含自己的活着的登记数）, "hid"（arm 之前查到的 GET /v1/hid）}。"""
        seconds = int(seconds)
        if not ARM_MIN_S <= seconds <= ARM_MAX_S:
            raise HidShareError("bad_args", f"seconds 要是 {ARM_MIN_S}–{ARM_MAX_S}")
        with self._mu:
            now = time.time()
            st = self.t.hid()
            if self.acquired:
                self._check(st)                     # 再次借用：先认一下这期间设备有没有被停下
            else:
                self._stopped0 = st.get("stopped")
                self._clear_held()
            self.seconds = seconds
            self._until = now + seconds
            with _file_lock(self.dir):
                self._write_record(now)
                self.acquired = True
                try:
                    armed = self._arm_at_least(seconds, st)
                except BaseException:
                    self._drop_record()
                    self.acquired = False
                    raise
                n = len(_read_holds(self.dir, now, clean=True))
            self.stopped = None
            self._start_keepalive()
            return {"ok": True, "armed": armed, "holders": n, "hid": st}

    def renew(self) -> dict:
        """续期：刷新登记；自己按着键时一定续设备租约（防「按着键空等」），否则剩余不到 seconds 的一半才续。
        顺带看设备有没有被别人停下或松掉自己按的键（on_lost）。急停抛 hid_stopped，被反复上锁抛 hid_contended。"""
        with self._mu:
            if not self.acquired:
                raise HidShareError("not_acquired", "还没 acquire")
            st = self.t.hid()
            why = self._check(st)
            now = time.time()
            self._until = now + self.seconds
            left = float(st.get("armed_left_s") or 0) if st.get("armed") else 0.0
            with _file_lock(self.dir):
                self._write_record(now)
                if not st.get("armed"):              # 被外部上锁或租约到期：自己还在借用，重拿
                    if why is None:
                        self._lost("lock")
                    armed = self._arm_at_least(self.seconds, {}, force=True)
                elif self._keys or self._buttons:
                    armed = self._arm_at_least(self.seconds, st, force=True)
                elif left < self.seconds / 2:
                    armed = self._arm_at_least(self.seconds, st)
                else:
                    armed = False
            return {"ok": True, "armed": armed, "hid": st}

    def _check(self, st: dict) -> Optional[str]:
        """看 GET /v1/hid：stopped 变了——急停就进入 stopped 并抛 hid_stopped，租约到期 / 空等记 lost；
        设备还解锁着、自己按着键而设备一个也没按着，记 lost("released")。返回记下的原因（没有为 None）。"""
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
        if (st.get("armed") and isinstance(h, dict) and (self._keys or self._buttons)
                and not h.get("keys") and not h.get("buttons")):
            self._lost("released")
            return "released"
        return None

    def _halt(self, stopped: dict) -> None:
        self.stopped = stopped
        self._clear_held()
        self.acquired = False
        self._stop_evt.set()
        with contextlib.suppress(Exception), _file_lock(self.dir):
            self._drop_record()
        self._notify((stopped or {}).get("why", "host"))

    def _clear_held(self) -> None:
        self._keys.clear()
        self._buttons.clear()

    def _notify(self, why: str) -> None:
        self.last_lost = why
        if self.on_lost:
            try:
                self.on_lost(why)
            except Exception:
                pass

    def _lost(self, why: str) -> None:
        now = time.monotonic()
        self.lost += 1
        self._lost_at.append(now)
        while self._lost_at and now - self._lost_at[0] > LOST_WINDOW_S:
            self._lost_at.popleft()
        self._clear_held()
        self._notify(why)
        if len(self._lost_at) > LOST_MAX:
            raise HidShareError("hid_contended",
                                f"{LOST_WINDOW_S:.0f} 秒内被别的程序上锁或松开 {len(self._lost_at)} 次，不再重拿："
                                "看 stick hid-holds，让别的程序也用共用租约（docs/hid-share.md）",
                                data={"lost": self.lost, "why": why})

    def _track(self, actions: list) -> None:
        for a in actions:
            if not isinstance(a, dict):
                continue
            if "down" in a:
                self._keys.add(str(a["down"]).upper())
                for m in a.get("mods") or []:
                    if str(m).lower() in _MOD_KEYS:
                        self._keys.add(_MOD_KEYS[str(m).lower()])
            elif "up" in a:
                v = str(a["up"]).upper()
                if v == "ALL":
                    self._keys.clear()
                else:
                    self._keys.discard(v)
            elif "press" in a:
                self._buttons.add(str(a["press"]).lower())
            elif "release" in a:
                self._buttons.discard(str(a["release"]).lower())

    def send(self, actions: list, tag: Optional[str] = None) -> dict:
        """发 JSON 动作（同 POST /v1/hid）并记下自己按住的键。设备回 hid_locked 时：急停抛 hid_stopped；
        别人上锁 / 租约到期就重拿一次租约再发（结果带 relocked: 原因，on_lost 已调、held 已清空），
        被反复上锁抛 hid_contended。"""
        if not isinstance(actions, list) or not actions:
            raise HidShareError("bad_args", "actions 要是非空列表")
        with self._mu:
            if self.stopped is not None:
                raise HidShareError("hid_stopped", "HID 被急停过：重新 acquire 才能再发", data={"stopped": self.stopped})
            if not self.acquired:
                raise HidShareError("not_acquired", "先 acquire（借用）再发")
            relocked = None
            for attempt in (0, 1):
                try:
                    r = self.t.hid_send(actions, tag)
                    break
                except Exception as e:
                    if _code(e) != "hid_locked" or attempt:
                        raise
                st = self.t.hid()
                why = self._check(st)                # 急停在这里抛
                if st.get("armed"):                  # 这期间别人又解锁了：直接再发
                    continue
                if why is None:
                    self._lost("lock")
                    why = "lock"
                relocked = why
                with _file_lock(self.dir):
                    self._arm_at_least(self.seconds, {}, force=True)
            self._track(actions)
            out = dict(r) if isinstance(r, dict) else {"ok": True}
            if relocked:
                out["relocked"] = relocked
            return out

    def release(self, lock: bool = True) -> dict:
        """归还：停后台续期、删登记。还有别的活着的持有者：只松开自己按住的键（JSON up / release），不上锁；
        只剩自己（且 lock）：正常上锁（lock_fn，默认 POST /v1/hid/lock）。没 acquire 过也能调（照同样规则收尾）。
        返回 {"ok","locked","others"（别的持有者名）, "lock"（上锁的回复）, "released"（松开的键）}。"""
        self._stop_evt.set()
        t = self._thread
        if t is not None and t is not threading.current_thread():
            t.join(timeout=3)
        with self._mu:
            self._thread = None
            keys, buttons = sorted(self._keys), sorted(self._buttons)
            out: dict = {"ok": True, "locked": False, "others": [], "released": []}
            with _file_lock(self.dir):
                self._drop_record()
                self.acquired = False
                others = _read_holds(self.dir, time.time(), clean=True)
                out["others"] = [h.get("holder") for h in others]
                if others:
                    acts = [{"up": k} for k in keys] + [{"release": b} for b in buttons]
                    if acts:
                        try:
                            self.t.hid_send(acts)
                            out["released"] = keys + [f"button:{b}" for b in buttons]
                        except Exception as e:   # 已被上锁 = 设备已松开全部
                            out["release_error"] = _code(e) or str(e)
                elif lock:
                    out["lock"] = self._lock_fn()
                    out["locked"] = True
            self._clear_held()
            return out

    def _drop_record(self) -> None:
        with contextlib.suppress(OSError):
            self._record_path().unlink()

    @contextlib.contextmanager
    def borrow(self, seconds: int = 60):
        self.acquire(seconds)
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
        while not evt.wait(KEEPALIVE_S):
            try:
                self.renew()
            except HidShareError as e:
                if e.code in ("hid_stopped", "not_acquired", "hid_contended"):
                    return                          # 急停、已归还、被反复上锁：不再在后台重拿
            except Exception:
                pass                                # 断网等：下一轮再试；设备那边最多一个租约后自己停下
