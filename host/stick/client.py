"""设备 HTTP 客户端：/v1 协议 + HMAC 鉴权（docs/interfaces.md 第 3、4 节）。只用标准库。"""
from __future__ import annotations

import hashlib
import hmac
import http.client
import json
import os
import re
import threading
import time
import urllib.parse
from pathlib import Path
from typing import Callable, Optional, Union

EMPTY_SHA = hashlib.sha256(b"").hexdigest()
CHUNK = 16 * 1024

Body = Union[bytes, str, Path, None]


class StickError(Exception):
    """设备或主机工具的错误。code 与设备协议的 error 字段一致，主机侧另有 unreachable、no_key 等。"""

    def __init__(self, code: str, message: str = "", status: int = 0, data: Optional[dict] = None):
        super().__init__(f"{code}: {message}" if message else code)
        self.code = code
        self.message = message
        self.status = status
        self.data = data or {}

    def to_dict(self) -> dict:
        d = {"ok": False, "error": self.code, "message": self.message}
        if self.status:
            d["status"] = self.status
        for k, v in self.data.items():
            if k not in ("ok", "error", "message"):
                d.setdefault(k, v)
        return d


class Response:
    def __init__(self, status: int, headers: dict, body: bytes):
        self.status = status
        self.headers = headers
        self.body = body

    def json(self) -> dict:
        if not self.body:
            return {}
        try:
            # 坏字节换成 �，不让一行日志拖垮整个回复（旧固件截断日志会切在汉字中间）
            return json.loads(self.body.decode("utf-8", "replace"))
        except ValueError as e:
            raise StickError("bad_response", f"不是 JSON：{self.body[:80]!r}", self.status) from e


def sign(key: bytes, method: str, uri: str, nonce: str, body_sha: str) -> str:
    msg = f"stick-v1\n{method.upper()}\n{uri}\n{nonce}\n{body_sha}".encode("utf-8")
    return hmac.new(key, msg, hashlib.sha256).hexdigest()


# ---- 连接池与 nonce 缓存（按设备地址，跨 Client 实例共用；MCP 每次调用都新建 Client 也能复用） ----
# 新建 TCP 连接约 30 ms，复用约 0；设备在鉴权过的回复里带 X-Stick-Nonce，下一个请求直接用，省掉 GET /v1/nonce。
IDLE_MAX_S = 20.0          # 空闲连接超过这么久不再复用（设备可能已回收）
NONCE_MAX_AGE_S = 50.0     # 设备 nonce 60 秒过期，留余量
NONCE_KEEP = 8             # 每个设备缓存几个（设备最多存 16 个）
_lock = threading.Lock()
_pool: dict[tuple[str, int], list[tuple[http.client.HTTPConnection, float]]] = {}
_nonces: dict[tuple[str, int], list[tuple[str, float]]] = {}
# 复用的连接被设备关了：请求没送到，可以换新连接重发一次
_STALE = (http.client.RemoteDisconnected, ConnectionResetError, ConnectionAbortedError, BrokenPipeError,
          http.client.CannotSendRequest)


def _conn_take(addr: tuple[str, int], timeout: float) -> tuple[http.client.HTTPConnection, bool]:
    now = time.monotonic()
    with _lock:
        idle = _pool.get(addr, [])
        while idle:
            conn, at = idle.pop()
            if now - at <= IDLE_MAX_S:
                conn.timeout = timeout
                if conn.sock:
                    conn.sock.settimeout(timeout)
                return conn, True
            conn.close()
    return http.client.HTTPConnection(addr[0], addr[1], timeout=timeout), False


def _conn_give(addr: tuple[str, int], conn: http.client.HTTPConnection) -> None:
    with _lock:
        idle = _pool.setdefault(addr, [])
        if len(idle) < 4:
            idle.append((conn, time.monotonic()))
            return
    conn.close()


def _nonce_put(addr: tuple[str, int], n: str) -> None:
    with _lock:
        lst = _nonces.setdefault(addr, [])
        lst.append((n, time.monotonic()))
        del lst[:-NONCE_KEEP]


def _nonce_take(addr: tuple[str, int]) -> Optional[str]:
    now = time.monotonic()
    with _lock:
        lst = _nonces.get(addr, [])
        while lst:
            n, at = lst.pop()          # 最新的最不容易被设备挤掉
            if now - at <= NONCE_MAX_AGE_S:
                return n
    return None


def reset_pool() -> None:
    """关掉所有空闲连接、清空 nonce 缓存（测试与设备重启后用）。"""
    with _lock:
        for idle in _pool.values():
            for conn, _ in idle:
                conn.close()
        _pool.clear()
        _nonces.clear()


def _error_code(r: "Response") -> str:
    try:
        return r.json().get("error") or ""
    except StickError:
        return ""


def file_sha256(path: Union[str, Path]) -> tuple[str, int]:
    h = hashlib.sha256()
    n = 0
    with open(path, "rb") as f:
        while True:
            b = f.read(1 << 20)
            if not b:
                break
            h.update(b)
            n += len(b)
    return h.hexdigest(), n


class Client:
    def __init__(self, url: str, key: Optional[bytes] = None, timeout: float = 10.0):
        if "://" not in url:
            url = "http://" + url
        p = urllib.parse.urlsplit(url)
        if not p.hostname:
            raise StickError("bad_url", url)
        self.host = p.hostname
        self.port = p.port or 80
        self.url = f"http://{self.host}:{self.port}"
        self.key = key
        self.timeout = timeout

    def __repr__(self) -> str:
        return f"Client({self.url})"

    # ---- 底层 ----
    def _send(self, method: str, uri: str, headers: dict, body: Body, length: int,
              timeout: float, progress: Optional[Callable[[int, int], None]]) -> Response:
        addr = (self.host, self.port)
        for attempt in (0, 1):
            conn, reused = _conn_take(addr, timeout)
            try:
                r = self._send_on(conn, method, uri, headers, body, length, progress)
            except _STALE as e:
                conn.close()
                if reused and attempt == 0:
                    continue
                raise StickError("unreachable", f"{self.url}：{e.__class__.__name__} {e}") from e
            except (OSError, http.client.HTTPException) as e:
                conn.close()
                raise StickError("unreachable", f"{self.url}：{e.__class__.__name__} {e}") from e
            resp, will_close = r
            if will_close:
                conn.close()
            else:
                _conn_give(addr, conn)
            n = resp.headers.get("x-stick-nonce")
            if n:
                _nonce_put(addr, n)
            return resp
        raise AssertionError("unreachable")

    @staticmethod
    def _send_on(conn: http.client.HTTPConnection, method: str, uri: str, headers: dict, body: Body, length: int,
                 progress: Optional[Callable[[int, int], None]]) -> tuple[Response, bool]:
        """在一条连接上发请求、读完回复；返回 (回复, 这条连接是否要关)。"""
        conn.putrequest(method, uri, skip_accept_encoding=True)
        for k, v in headers.items():
            conn.putheader(k, v)
        conn.endheaders()
        if isinstance(body, (bytes, bytearray)):
            for i in range(0, len(body), CHUNK):
                conn.send(body[i:i + CHUNK])
                if progress:
                    progress(min(i + CHUNK, length), length)
        elif body is not None:
            sent = 0
            with open(body, "rb") as f:
                while True:
                    b = f.read(CHUNK)
                    if not b:
                        break
                    conn.send(b)
                    sent += len(b)
                    if progress:
                        progress(sent, length)
        r = conn.getresponse()
        data = r.read()
        return Response(r.status, {k.lower(): v for k, v in r.getheaders()}, data), bool(r.will_close)

    def nonce(self) -> str:
        r = self._send("GET", "/v1/nonce", {}, None, 0, self.timeout, None)
        self._check(r)
        n = r.json().get("nonce")
        if not n:
            raise StickError("bad_response", "没有 nonce", r.status)
        return n

    @staticmethod
    def _check(r: Response) -> None:
        if r.status < 400:
            return
        try:
            d = r.json()
        except StickError:
            d = {}
        raise StickError(d.get("error") or f"http_{r.status}", d.get("message", ""), r.status, d)

    def request(self, method: str, uri: str, body: Body = None, json_body=None, auth: bool = True,
                timeout: Optional[float] = None, progress=None, headers: Optional[dict] = None,
                nonce: Optional[str] = None, body_sha: Optional[str] = None) -> Response:
        """发一个请求。body 可以是 bytes 或文件路径（流式上传）。nonce / body_sha 只给测试用。"""
        method = method.upper()
        hdrs = dict(headers or {})
        if json_body is not None:
            body = json.dumps(json_body, ensure_ascii=False).encode("utf-8")
            hdrs["Content-Type"] = "application/json"
        if body is None:
            sha, length = EMPTY_SHA, 0
        elif isinstance(body, (bytes, bytearray)):
            sha, length = hashlib.sha256(body).hexdigest(), len(body)
        else:
            sha, length = file_sha256(body)
            hdrs.setdefault("Content-Type", "application/octet-stream")
        if body is not None or method in ("POST", "PUT", "DELETE"):
            hdrs["Content-Length"] = str(length)
        claimed = body_sha or sha
        hdrs["X-Stick-Sha256"] = claimed
        if auth and not self.key:
            raise StickError("no_key", "没有这台设备的密钥：先 stick pair，或用 --key")
        # 缓存里的 nonce 可能已被设备挤掉或过期：回 bad_nonce 时设备还没动请求体，换一个重发一次
        for attempt in (0, 1):
            cached = False
            if auth:
                n = nonce
                if n is None:
                    n = _nonce_take((self.host, self.port))
                    cached = n is not None
                    n = n or self.nonce()
                hdrs["Authorization"] = f"Stick {n}:{sign(self.key, method, uri, n, claimed)}"
            r = self._send(method, uri, hdrs, body, length, timeout or self.timeout, progress)
            if cached and attempt == 0 and r.status == 401 and _error_code(r) == "bad_nonce":
                continue
            self._check(r)
            return r
        raise AssertionError("unreachable")

    def get_json(self, uri: str, auth: bool = True, timeout: Optional[float] = None) -> dict:
        return self.request("GET", uri, auth=auth, timeout=timeout).json()

    def post_json(self, uri: str, obj=None, timeout: Optional[float] = None) -> dict:
        return self.request("POST", uri, json_body=obj, timeout=timeout).json()

    # ---- 接口 ----
    def info(self, timeout: Optional[float] = None) -> dict:
        return self.get_json("/v1/info", auth=False, timeout=timeout)

    def status(self) -> dict:
        return self.get_json("/v1/status")

    def logs(self, since: Optional[int] = None, max_lines: Optional[int] = None) -> dict:
        q = {}
        if since is not None:
            q["since"] = str(since)
        if max_lines is not None:
            q["max"] = str(max_lines)
        uri = "/v1/logs" + ("?" + urllib.parse.urlencode(q) if q else "")
        return self.get_json(uri)

    def crash(self) -> Optional[bytes]:
        try:
            return self.request("GET", "/v1/crash", timeout=30).body
        except StickError as e:
            if e.code == "no_crash" or e.status == 404:
                return None
            raise

    def crash_delete(self) -> dict:
        return self.request("DELETE", "/v1/crash").json()

    def ota(self, image: Body, slot: str = "kernel", reboot: bool = True, progress=None,
            timeout: float = 180) -> dict:
        uri = f"/v1/ota?slot={slot}&reboot={1 if reboot else 0}"
        return self.request("POST", uri, body=image, timeout=timeout, progress=progress).json()

    def confirm(self) -> dict:
        return self.post_json("/v1/ota/confirm")

    def rollback(self) -> dict:
        return self.post_json("/v1/ota/rollback")

    def boot(self, target: str) -> dict:
        return self.post_json("/v1/boot", {"target": target})

    def reboot(self) -> dict:
        return self.post_json("/v1/reboot")

    def identify(self) -> dict:
        return self.post_json("/v1/identify")

    def net_drop(self, seconds: int = 20) -> dict:
        """故障注入（演练用）：设备约 300 ms 后断开 Wi-Fi，seconds 秒（1–60）后自动重连。"""
        return self.post_json("/v1/debug/net_drop", {"seconds": int(seconds)})

    def crash_inject(self, kind: str = "panic") -> dict:
        """故障注入（演练用）：设备约 500 ms 后崩溃；kind panic（abort）或 int_wdt（中断看门狗）。"""
        return self.post_json("/v1/debug/crash", {"kind": kind})

    def wifi_forget(self, ssid: Optional[str] = None) -> dict:
        """不带 ssid：全部清掉并进配网；带 ssid：只忘记这一个（连着的先连着）。"""
        return self.post_json("/v1/wifi/forget", {"ssid": ssid} if ssid else None)

    def wifi_list(self) -> dict:
        """记住的网络（最多 max 个，最近连上的在前，不含密码）与正连着的 current。"""
        return self.get_json("/v1/wifi")

    def snap(self) -> tuple[int, int, str, bytes]:
        r = self.request("GET", "/v1/snap", timeout=30)
        try:
            w = int(r.headers.get("x-width", "0"))
            h = int(r.headers.get("x-height", "0"))
        except ValueError as e:
            raise StickError("bad_response", "X-Width / X-Height 不是数字") from e
        fmt = r.headers.get("x-format", "rgb565le")
        if w <= 0 or h <= 0 or len(r.body) != w * h * 2:
            raise StickError("bad_response", f"截屏尺寸不符：{w}×{h}，{len(r.body)} 字节")
        return w, h, fmt, r.body

    # ---- HID（第 8 节） ----
    def hid(self) -> dict:
        return self.get_json("/v1/hid")

    def hid_arm(self, seconds: int = 60) -> dict:
        return self.post_json("/v1/hid/arm", {"seconds": seconds})

    def hid_lock(self) -> dict:
        """POST /v1/hid/lock：正常收尾上锁（清网络来源、松开全部、上锁；不急停、不暂停应用来源）。"""
        return self.post_json("/v1/hid/lock")

    def hid_disarm(self) -> dict:
        return self.post_json("/v1/hid/disarm")

    def hid_send(self, actions: list, tag: Optional[str] = None) -> dict:
        """JSON 动作 → {"ok","seq","queued"}。设备不再等执行完（第二版取消了 wait），要等用 ops.hid_wait。"""
        body = {"actions": actions}
        if tag is not None:
            body["tag"] = check_tag(tag)
        return self.post_json("/v1/hid", body)

    def hid_timeline(self, data: bytes, tag: Optional[str] = None, replace=None) -> dict:
        """时间线记录（hidtl.encode 的结果）→ {"ok","seq","queued"}。replace：True / "1" 替换（先扔掉网络来源排着
        还没执行的项、正在变化的手柄片段停在当前值，这一批从现在开始）；"keep" 只扔排着的，正在变化的片段接着跑。"""
        q = []
        if tag is not None:
            q.append(f"tag={check_tag(tag)}")
        if replace:
            q.append("replace=keep" if replace == "keep" else "replace=1")
        uri = "/v1/hid/timeline" + ("?" + "&".join(q) if q else "")
        return self.request("POST", uri, body=bytes(data),
                            headers={"Content-Type": "application/octet-stream"}).json()

    # ---- 卡上的时间线（第 9 节「卡上的时间线与应用素材」） ----
    def hid_play_file(self, path: str, tag: Optional[str] = None) -> dict:
        """设备从 TF 卡上的时间线文件边读边发（网络来源，要先 arm）→ {"ok","records","duration_ms"}。"""
        body = {"path": path}
        if tag is not None:
            body["tag"] = check_tag(tag)
        return self.post_json("/v1/hid/play_file", body)

    def hid_play_status(self) -> dict:
        """{"state":"idle|playing|done|stopped","path","src","tag","records","sent","done","duration_ms",
        "elapsed_ms","why"}。"""
        return self.get_json("/v1/hid/play_file")

    def hid_play_stop(self) -> dict:
        """停播（清掉该来源队列里没发的项、松开全部，不上锁）；没在播也回 ok。"""
        return self.post_json("/v1/hid/play_file/stop")

    def usb(self, mode: str) -> dict:
        return self.post_json("/v1/usb", {"mode": mode})

    def pad_probe(self, ms: int) -> dict:
        """手柄轮询探针（只在 USB 模式 xinput，要先解锁）：ms 毫秒内电脑每取走一份报告就换一个值。"""
        return self.post_json("/v1/hid/pad_probe", {"ms": ms})

    # ---- 应用（第 9 节） ----
    def apps(self) -> dict:
        return self.get_json("/v1/apps")

    def app_start(self, app_id: str) -> dict:
        """顶层出错时设备回 HTTP 200 + ok:false（app_error），这里原样返回，不抛。"""
        return self.post_json("/v1/apps/start", {"id": app_id}, timeout=20)

    def app_stop(self) -> dict:
        return self.post_json("/v1/apps/stop")

    def app_auto(self, app_id: Optional[str]) -> dict:
        return self.post_json("/v1/apps/auto", {"id": app_id})

    def app_delete(self, app_id: str) -> dict:
        return self.post_json("/v1/apps/delete", {"id": app_id})

    def app_msg(self, data) -> dict:
        return self.post_json("/v1/apps/msg", {"data": data})

    def app_events(self, since: Optional[int] = None, max_n: Optional[int] = None) -> dict:
        q = {}
        if since is not None:
            q["since"] = str(since)
        if max_n is not None:
            q["max"] = str(max_n)
        return self.get_json("/v1/apps/events" + ("?" + urllib.parse.urlencode(q) if q else ""))

    def app_events_mark(self) -> int:
        """事件环当前的末尾：之后 app_events(since=它) 只拿到这以后的新事件。
        省略 since 是从环里最早的一条读起，不是末尾；since 超过末尾时设备按末尾算。"""
        return int(self.app_events(since=0xFFFFFFFF, max_n=1)["next"])

    # ---- 文件 ----
    @staticmethod
    def _fs_uri(base: str, path: str, **extra) -> str:
        uri = f"{base}?path={urllib.parse.quote(path, safe='/')}"
        for k, v in extra.items():
            uri += f"&{k}={v}"
        return uri

    def fs_get(self, path: str) -> bytes:
        return self.request("GET", self._fs_uri("/v1/fs", path), timeout=60).body

    def fs_put(self, path: str, data: Body) -> dict:
        return self.request("PUT", self._fs_uri("/v1/fs", path), body=data if data is not None else b"",
                            timeout=60).json()

    def fs_delete(self, path: str, recursive: bool = False) -> dict:
        uri = self._fs_uri("/v1/fs", path, **({"recursive": 1} if recursive else {}))
        return self.request("DELETE", uri).json()

    def fs_list(self, path: str = "/") -> dict:
        return self.get_json(self._fs_uri("/v1/fs/list", path))

    # ---- TF 卡（第 9 节「TF 卡」）：每个请求的数据 ≤ 1 MB，分块由 ops.sd_get / sd_put 做 ----
    def sd_get_chunk(self, path: str, offset: int = 0, length: Optional[int] = None) -> tuple[bytes, int]:
        """读 [offset, offset+length) → (数据, 文件总大小 X-Size)。length 省略时设备取到 1 MB 为止。
        offset 超过文件大小抛 bad_offset（416）。"""
        extra = {"offset": int(offset)}
        if length is not None:
            extra["length"] = int(length)
        r = self.request("GET", self._fs_uri("/v1/sd", path, **extra), timeout=60)
        try:
            total = int(r.headers.get("x-size", ""))
        except ValueError as e:
            raise StickError("bad_response", "回复缺 X-Size", r.status) from e
        return r.body, total

    def sd_put_chunk(self, path: str, data: bytes, offset: Optional[int] = None, final: bool = False,
                     outside: bool = False) -> dict:
        """写进临时文件 P~ 的 offset 处；final 时改名为 P。offset 省略 = 小文件一次传完（offset 0 + final）。
        回 {"ok","path","size"（已写总大小）,"done"（是否已改名）}。offset 与临时文件大小不符抛 bad_offset（409），
        设备现在的大小在 StickError.data["size"]。"""
        extra: dict = {}
        if offset is not None:
            extra["offset"] = int(offset)
            if final:
                extra["final"] = 1
        if outside:
            extra["outside"] = 1
        return self.request("PUT", self._fs_uri("/v1/sd", path, **extra), body=bytes(data), timeout=60).json()

    def sd_delete(self, path: str, recursive: bool = False, outside: bool = False) -> dict:
        """outside：/stick/ 以外的位置（卡上原有的东西）要显式带上，否则设备回 403 outside_stick。"""
        uri = self._fs_uri("/v1/sd", path, **({"recursive": 1} if recursive else {}), **({"outside": 1} if outside else {}))
        return self.request("DELETE", uri, timeout=60).json()

    def sd_list(self, path: str = "/") -> dict:
        return self.get_json(self._fs_uri("/v1/sd/list", path), timeout=30)

    def eval(self, code: str, timeout_ms: int = 2000) -> dict:
        """结果原样返回（HTTP 200）：{"ok":true,"result":..,"prints":[..]} 或 ok:false + error。"""
        return self.post_json("/v1/eval", {"code": code, "timeout_ms": timeout_ms},
                              timeout=max(self.timeout, timeout_ms / 1000 + 5))

    def ui(self, layer: str = "app") -> dict:
        return self.get_json(f"/v1/ui?layer={layer}")

    def button(self, since: int = 0, max_: int = 32) -> dict:
        return self.get_json(f"/v1/button?since={int(since)}&max={int(max_)}")

    def monitor(self) -> dict:
        return self.get_json("/v1/monitor")

    def monitor_set(self, body: dict) -> dict:
        return self.post_json("/v1/monitor", body)

    # ---- 整屏样张预览（第 4 节 /v1/ui/preview，只在内核） ----
    def ui_preview_put(self, rgb565le: bytes, seconds: Optional[int] = None) -> dict:
        """320×172 RGB565 小端原始像素（110080 字节）盖在屏幕最上层显示 seconds 秒（1–600，省略 30）。
        回 {"ok","active","left_s"}。"""
        uri = "/v1/ui/preview" + (f"?seconds={int(seconds)}" if seconds is not None else "")
        return self.request("PUT", uri, body=bytes(rgb565le), timeout=max(self.timeout, 30)).json()

    def ui_preview_delete(self) -> dict:
        return self.request("DELETE", "/v1/ui/preview").json()

    def ui_preview_status(self) -> dict:
        return self.get_json("/v1/ui/preview")

    def time(self) -> dict:
        return self.get_json("/v1/time")

    def set_time(self, tz: str, zone: str = "") -> dict:
        return self.post_json("/v1/time", {"tz": tz, "zone": zone})

    def lang(self) -> dict:
        return self.get_json("/v1/lang")

    def set_lang(self, lang: str) -> dict:
        return self.post_json("/v1/lang", {"lang": lang})

    # ---- 屏幕设置（第 4 节「屏幕设置」，只在内核） ----
    def display(self) -> dict:
        return self.get_json("/v1/display")

    def set_display(self, **fields) -> dict:
        """只改给了的字段：brightness、dim_s、off_s、style。"""
        return self.post_json("/v1/display", {k: v for k, v in fields.items() if v is not None})


TAG_RE = re.compile(r"[A-Za-z0-9_.:-]{1,32}")


def check_tag(tag: str) -> str:
    """HID 批次标签：1–32 字节 [A-Za-z0-9_.:-]（只用于对照，不参与执行）。不合法抛 bad_args。"""
    if not isinstance(tag, str) or not TAG_RE.fullmatch(tag):
        raise StickError("bad_args", f"标签要是 1–32 个 [A-Za-z0-9_.:-] 字符：{tag!r}")
    return tag


def new_key() -> bytes:
    return os.urandom(32)
