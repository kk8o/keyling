"""假设备：照 docs/interfaces.md 实现第 4、8、9 节的 /v1 接口，给主机工具和 Agent 离线测试用。

模拟的行为：HMAC + 一次性 nonce、OTA 写另一槽后重启进待确认、确认、超时回滚、
崩溃回滚（behavior=crash_on_boot）、新版本带故障（behavior=fault）、日志序号、截屏测试图（整屏样张预览 /v1/ui/preview 显示期间回预览图）；
HID 闸门与动作校验（第 8 节第二版：没有 wait、批次标签记在 hid_tags、解锁是租约、按住表 held 与执行中的 batch；
收到的动作记在 hid_log，时间线记录记在 hid_timeline；默认立即算执行完，hid_speed > 0 时按规划时长 × hid_speed
逐条模拟执行，queue / done_seq / held / batch 跟着变）；内存文件系统、应用启停与自启动；
TF 卡（内存里的 FAT 卷：分块读写、临时文件 P~、sd_present=False 模拟拔卡、sd_fail_in 注入 I/O 错）；
卡上的时间线（/v1/hid/play_file：开播即按批入队、记进 hid_timeline；play_hold=True 停在 playing；
play_abort(why) 模拟停播、读卡出错、文件被改）；
日志黑匣子只有 info 的 blackbox 段（可设 blackbox），文件用 seed_log() 放到卡上；
应用「运行」只认 main 文件里整行的 print("..") / app.emit(<JSON>) / error("..")；
eval 只认 return <JSON 字面量>（或 nil）；ui 回固定的树。
设备网页（docs/web.md 第 5 节）：不是 /v1/* 的 GET 按路径发存储区 /www/<路径>.gz（gzip、缓存头、ETag 取清单哈希、304），
没装时 / 回兜底页；/v1/info 的 www 段读 /www/manifest.json。
按 BOOT 配对（第 6 节）：POST /v1/pair 后默认等 press("click") 允许（"double" 拒绝），pair_auto="approve"/"deny" 直接决定。
宏播放器（第 7 节）的最小模拟：应用 macro 在跑时 apps/msg 的 select / run / stop / reload 改状态、写 /data/macro/_current.json
与 kv.json、设监视页（owner app）、发同样的事件；不真的执行步骤，run 之后一直是 running，macro_finish() 模拟跑完。
"""
from __future__ import annotations

import hashlib
import hmac
import json
import math
import os
import re
import struct
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Optional

from . import hidtl, macro as macromod
from .builds import APP_DESC_MAGIC, APP_DESC_OFFSET, app_desc
from .client import EMPTY_SHA, StickError, sign

SNAP_W, SNAP_H = 320, 172
PREVIEW_BYTES = SNAP_W * SNAP_H * 2   # PUT /v1/ui/preview 的体：整屏 RGB565 小端
PREVIEW_MAX_S = 600
LOG_KEEP = 1000
LOG_LINE_MAX = 240  # 与 stick_log.c 的 LINE_MAX_LEN 一致：按字节截到字符边界，加「…」
NONCE_MAX = 16
NONCE_TTL = 60
JSON_MAX = 64 * 1024
FILE_MAX = 2 * 1024 * 1024
FS_TOTAL = 8 * 1024 * 1024
EVENTS_KEEP = 64
QUEUE_MAX = 512
PATH_MAX = 96
SD_CHUNK_MAX = 1024 * 1024
SD_PATH_MAX = 160
SD_LIST_MAX = 256
SD_TOTAL = 4_026_531_840      # 约 3.75 GB 的 FAT 卷
PAIR_NAME_MAX = 32
APP_MACRO = macromod.APP_ID
MACRO_PAUSED = "应用按键已被急停暂停：长按 BOOT 约 1 秒恢复，或 stick_start macro 重启播放器"   # 同 apps/macro/main.lua
# 设备网页（docs/web.md 第 5 节）
# 同固件 components/stick_apps/apps_www.c
WWW_TYPES = {"html": "text/html; charset=utf-8", "js": "text/javascript; charset=utf-8",
             "css": "text/css; charset=utf-8", "svg": "image/svg+xml", "json": "application/json",
             "txt": "text/plain; charset=utf-8", "md": "text/markdown; charset=utf-8",
             "whl": "application/octet-stream", "png": "image/png", "ico": "image/x-icon"}
WWW_HASHED = re.compile(r"-[A-Z0-9]{8}\..")   # 文件名里有 -<8 位 A-Z0-9>.（esbuild 的 [name]-[hash]）：永久缓存

# ---- HID 名字表（docs/interfaces.md 第 8 节） ----
HID_KEYS = ({chr(c) for c in range(ord("A"), ord("Z") + 1)} | {str(d) for d in range(10)}
            | {f"F{n}" for n in range(1, 25)}
            | set("ENTER ESC BACKSPACE TAB SPACE MINUS EQUAL LBRACKET RBRACKET BACKSLASH SEMICOLON QUOTE GRAVE "
                  "COMMA PERIOD SLASH CAPSLOCK PRINTSCREEN SCROLLLOCK PAUSE INSERT HOME PGUP DELETE END PGDN "
                  "RIGHT LEFT DOWN UP NUMLOCK MENU LCTRL LSHIFT LALT LGUI RCTRL RSHIFT RALT RGUI".split()))
HID_MODS = {"ctrl", "shift", "alt", "gui", "rctrl", "rshift", "ralt", "rgui"}
HID_BUTTONS = {"left", "right", "middle", "back", "forward"}
HID_MEDIA = {"volume_up", "volume_down", "mute", "play_pause", "next", "prev", "stop",
             "brightness_up", "brightness_down"}
HID_KINDS = ("tap", "down", "up", "text", "move", "click", "press", "release", "wheel", "hwheel", "media", "wait")
TAG_RE = re.compile(r"[A-Za-z0-9_.:-]{1,32}")
WAIT_GONE = "wait 已取消，查 GET /v1/hid 的 done_seq"


def _int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def validate_action(a) -> tuple[Optional[str], int]:
    """返回（错误说明或 None，占队列的个数）。"""
    if not isinstance(a, dict):
        return "不是对象", 0
    kinds = [k for k in HID_KINDS if k in a]
    if len(kinds) != 1:
        return "要有且只有一种写法（tap down up text move click press release wheel hwheel media wait）", 0
    k = kinds[0]
    extra = set(a) - {k} - ({"mods"} if k in ("tap", "down") else set())
    if extra:
        return f"多余字段 {', '.join(sorted(extra))}", 0
    v = a[k]
    if k in ("tap", "down", "up"):
        if not isinstance(v, str) or not (v.upper() in HID_KEYS or (k == "up" and v.lower() == "all")):
            return f"{k} 的键名不认识：{v!r}", 0
        mods = a.get("mods", [])
        if not isinstance(mods, list) or any(not isinstance(m, str) or m.lower() not in HID_MODS for m in mods):
            return f"mods 只认 {' '.join(sorted(HID_MODS))}：{mods!r}", 0
        return None, 1
    if k == "text":
        if not isinstance(v, str) or not 1 <= len(v) <= 256:
            return "text 要是 1–256 字符的字符串", 0
        bad = [ch for ch in v if not (" " <= ch <= "~" or ch in "\n\t")]
        if bad:
            return f"text 只认 ASCII 可打印字符与 \\n \\t：{bad[0]!r}", 0
        return None, max(1, len(v))
    if k == "move":
        if not (isinstance(v, list) and len(v) == 2 and all(_int(x) and abs(x) <= 2000 for x in v)):
            return "move 要是 [dx, dy]，各在 ±2000 以内的整数", 0
        return None, 1
    if k in ("click", "press", "release"):
        if not isinstance(v, str) or v.lower() not in HID_BUTTONS:
            return f"{k} 只认 {' '.join(sorted(HID_BUTTONS))}：{v!r}", 0
        return None, 1
    if k in ("wheel", "hwheel"):
        if not (_int(v) and abs(v) <= 127):
            return f"{k} 要是 ±127 以内的整数", 0
        return None, 1
    if k == "media":
        if not isinstance(v, str) or v.lower() not in HID_MEDIA:
            return f"media 不认识：{v!r}", 0
        return None, 1
    if not (_int(v) and 0 <= v <= 5000):  # wait
        return "wait 要是 0–5000 的整数毫秒", 0
    return None, 1


def check_fs_path(p: Optional[str]) -> bool:
    return bool(p) and p.startswith("/") and ".." not in p.split("/") and "//" not in p and "\\" not in p \
        and len(p.encode("utf-8")) <= PATH_MAX


def check_sd_path(p: Optional[str]) -> bool:
    return bool(p) and p.startswith("/") and ".." not in p.split("/") and "//" not in p \
        and not any(ch in ':*?"<>|\\' or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in p) \
        and len(p.encode("utf-8")) <= SD_PATH_MAX


UI_APP = [{"type": "box", "x": 0, "y": 24, "w": 320, "h": 148, "hidden": False, "children": [
    {"type": "label", "x": 8, "y": 32, "w": 110, "h": 28, "text": "12:00", "hidden": False, "children": []},
    {"type": "bar", "x": 8, "y": 70, "w": 200, "h": 10, "value": 40, "hidden": False, "children": []}]}]
UI_TOP = [{"type": "box", "x": 0, "y": 0, "w": 320, "h": 24, "hidden": False, "children": [
    {"type": "label", "x": 4, "y": 0, "w": 130, "h": 24, "text": "stick-fake01", "hidden": False, "children": []}]}]

_RE_PRINT = re.compile(r'^\s*print\(\s*"([^"\\]*)"\s*\)\s*$')
_RE_EMIT = re.compile(r"^\s*app\.emit\((.*)\)\s*$")
_RE_ERROR = re.compile(r'^\s*error\(\s*"([^"\\]*)"')
_RE_RETURN = re.compile(r"^\s*return\s+(.*?)\s*;?\s*$", re.S)


def make_image(project: str = "stick_kernel", version: str = "0.1.0", build: Optional[str] = None,
               size: int = 64 * 1024) -> bytes:
    """造一个带 esp_app_desc_t 的假镜像（只为测试；不能真烧）。"""
    sha = bytes.fromhex(build) + os.urandom(24) if build else os.urandom(32)
    head = bytearray(APP_DESC_OFFSET)
    head[0] = 0xE9
    head[1] = 1
    desc = bytearray(256)
    struct.pack_into("<I", desc, 0, APP_DESC_MAGIC)

    def put(off, n, s):
        b = s.encode()[: n - 1]
        desc[off:off + len(b)] = b

    put(16, 32, version)
    put(48, 32, project)
    put(80, 16, "12:00:00")
    put(96, 16, "Nov 29 2026")
    put(112, 32, "v6.1.1")
    desc[144:176] = sha
    body = bytes(head) + bytes(desc)
    return body + os.urandom(max(0, size - len(body)))


def _test_pattern() -> bytes:
    out = bytearray()
    for y in range(SNAP_H):
        for x in range(SNAP_W):
            if y < 20:
                r, g, b = 4, 8, 6
            else:
                r, g, b = x * 31 // (SNAP_W - 1), (y - 20) * 63 // (SNAP_H - 21), 12
            v = (r << 11) | (g << 5) | b
            out += struct.pack("<H", v)
    return bytes(out)


class FakeDevice:
    def __init__(self, key: Optional[bytes] = None, dev_id: str = "stick-fake01",
                 reboot_delay: float = 1.0, confirm_timeout: float = 60.0):
        self.lock = threading.RLock()
        self.key = key
        self.id = dev_id
        self.reboot_delay = reboot_delay
        self.confirm_timeout = confirm_timeout
        self.behavior = "ok"  # ok | crash_on_boot | fault
        self.online = True
        self.boot_t = time.time()
        self.boot_id = os.urandom(4).hex()
        self.reset_reason = "poweron"
        self.restart_cause: Optional[str] = None   # info 的 restart_cause：上次软件重启是谁发起的（新固件；None = 没有）
        self.crash_build: Optional[str] = None
        self.slots = {
            "rescue": {"project": "stick_rescue", "version": "0.1.0", "build": "5e5c0e0000000001", "state": "valid"},
            "kernel_a": {"project": "stick_kernel", "version": "0.1.0", "build": "a0a0a0a000000001", "state": "valid"},
            "kernel_b": None,
        }
        self.running = "kernel_a"
        self.boot_label = "kernel_a"
        self.prev_kernel: Optional[str] = None
        self.pending_deadline: Optional[float] = None
        self.last = {"result": "none", "build": "", "detail": ""}
        self.sign_key = ""             # 设备认的签名公钥摘要（info 的 ota.sign_key）；空 = 像旧固件不报、也不比
        self.nonces: dict[str, float] = {}
        self.piggyback_nonce = True    # 鉴权过的回复带 X-Stick-Nonce（关掉 = 模拟旧固件）
        self.logs: list[tuple[int, int, str]] = []
        self.seq = 0
        self.active: dict[str, dict] = {"WIFI_UP": {"value": -1, "detail": "127.0.0.1", "since_ms": 0}}
        self.recent: list[dict] = []
        self.crash: Optional[bytes] = None
        self.ota_busy = False
        self.requests: list[str] = []
        # HID
        self.usb_nvs = "hid"          # NVS 里的 USB 模式，重启生效
        self.tz, self.zone = "CST-8", "Asia/Shanghai"  # NVS 里的时区，立即生效
        self.lang, self.lang_chosen = "zh", False       # NVS ui/lang（界面语言）
        self.display = {"brightness": 80, "dim_s": 60, "off_s": 300}   # NVS ui/bl、dim、off（屏幕设置）
        self.style = "b"                                                # NVS ui/style（界面风格）
        self.styles = [{"id": "b", "name": "柔光", "name_en": "Soft glow"},
                       {"id": "a", "name": "极简", "name_en": "Minimal"},
                       {"id": "c", "name": "仪器", "name_en": "Instrument"}]   # 同固件登记表（ui_theme_reg.c）
        self.usb_mode = "hid"
        self.usb_plugged = True       # 电脑是否枚举（测试可改）
        self.armed_until = 0.0
        self.app_allowed = False
        self.app_paused = False        # 急停关了开着的应用来源（重启应用或单击 BOOT 恢复）
        self.buttons: list[dict] = []           # BOOT 事件（测试用 press() 造）
        # 记住的 Wi-Fi（同固件：最多 3 个，最近连上的在前；假设备上提交的网络总是马上连上）
        self.wifi_known: list[dict] = [{"ssid": "fake", "pass": "", "channel": 6, "last_ok": int(time.time())}]
        self.wifi_current: Optional[str] = "fake"
        self.monitor: Optional[dict] = None       # 监视页状态 {"status":..,"owner":..,"until":时刻或 None}
        self.mon_states = ("ready", "running", "done", "stopped", "error")   # 旧固件没有 done（测试可改）
        self.preview: Optional[dict] = None       # 整屏样张预览 {"px":bytes,"until":时刻}；显示时 snap 回它
        self.hid_sent = 0
        self.hid_seq = 0
        self.hid_log: list[dict] = []  # {"seq":n,"action":{..}}
        self.hid_timeline: list[dict] = []  # {"seq":n,"record":Rec.to_dict()}
        self.queue_max = 4096         # 队列上限（测试可调小）
        self.hid_speed = 0.0          # 0 = 立即发完；> 0 = 按规划时长 × 这个系数模拟执行
        self.hid_done = 0
        # 执行计数（新固件 GET /v1/hid 的 executed / dropped / last_drop，按队列项算）；hid_counts=False 像旧固件不报
        self.hid_counts = True
        self.hid_executed = 0          # 已执行完出队的批次项数（在队里的批次另按进度算）
        self.hid_dropped = 0
        self.hid_last_drop: Optional[dict] = None
        self._hid_q: list[dict] = []  # 待执行的批次：seq tag recs times t0 t1 count done（时刻为 time.time()）
        self.hid_stopped: Optional[dict] = None
        self.hid_tags: dict[int, Optional[str]] = {}   # seq → 批次标签
        self.held_keys: list[int] = []  # 按住表（GET /v1/hid 的 held）
        self.held_buttons = 0
        self.held_consumer = 0
        self.padsim = hidtl.PadSim()    # 手柄引擎的参考实现（USB 模式 xinput，GET /v1/hid 的 pad）：按真实时刻求值
        self.pad_rumble, self.pad_led = [0, 0], 0   # 电脑发来的震动与玩家灯（测试可直接改）
        self.pad_probe: Optional[dict] = None       # 最近一次轮询探针 {seq, sent, ms}
        # 卡上的时间线（POST /v1/hid/play_file）：开播时按 512 条一批全部入队（hid_speed 为 0 时立即执行完 → done）；
        # play_hold=True 时只记 state=playing、sent=done=0，不入队（测 status / stop / busy 用）
        self.play_hold = False
        self.play = {"state": "idle", "path": None, "src": None, "tag": None, "records": 0, "sent": 0, "done": 0,
                     "duration_ms": 0, "elapsed_ms": 0, "why": None, "message": None}
        self._play_t0 = 0.0
        self._play_seqs: list[tuple[int, int]] = []   # (seq, 条数)
        # 存储区与应用
        self.files: dict[str, bytes] = {}
        self.dirs: set[str] = {"/", "/apps", "/data", "/fonts"}
        self.app_running: Optional[str] = None
        self.app_state = "stopped"
        self.app_error: Optional[str] = None
        self.app_started_ms = 0                 # 应用启动时的开机毫秒数（GET /v1/apps 的 started_ms）
        self.app_auto: Optional[str] = None
        self.app_events: list[dict] = []
        self.ev_seq = 0
        self.messages: list = []
        self.msg_checks = True        # apps/msg 在应用出错 / 没注册 on_message 时回 409（新固件）；False 像旧固件
        # TF 卡（第 9 节「TF 卡」）：内存里的 FAT 卷；临时文件 P~ 也在 sd_files 里（同真卡，列目录看得见）
        self.sd_present = True        # 插着卡（测试设 False 模拟拔卡：下一个请求起 503 no_card）
        self.sd_fat = True            # False = 不是 FAT，挂不上
        self.sd_mounted = True        # 开机探测时挂上
        self.sd_reason = "no_card"    # 没挂上的原因（info 的 reason）
        self.sd_retry_s = 2.0         # 两次挂载尝试至少隔这么久
        self.sd_try_at = 0.0
        self.sd_fail_in: Optional[int] = None   # 第几个 /v1/sd* 请求出 I/O 错（1 = 下一个），出完清掉
        self.sd_total = SD_TOTAL
        self.sd_files: dict[str, bytes] = {}
        self.sd_dirs: set[str] = {"/"}
        # 列目录每项的 mtime（新固件：UTC 秒，没校时或早于 2020 为 null）；sd_mtime=False 像旧固件不报
        self.sd_mtime = True
        self.sd_mtimes: dict[str, Optional[int]] = {}
        # 日志黑匣子：info 的 blackbox 段。None = 按卡现算（有卡 writing、file 是 /stick/logs 里编号最大的；
        # 没卡 waiting）；测试可直接设成 dict。不真的往卡上写日志，文件用 seed_log() 放
        self.blackbox: Optional[dict] = None
        # 按 BOOT 配对（docs/web.md 第 6 节）：同一时间一个请求；pair_auto None = 等 press("click") / press("double")
        self.pair: Optional[dict] = None          # {"id","code","name","until","state"}
        self.pair_auto: Optional[str] = None      # None / "approve" / "deny"
        self.pair_ttl = 30.0
        # 宏播放器模拟（应用 macro 在跑时）：cur = {"where","name"}；state ready / running / stopped / error
        self.macro: dict = {"cur": None, "state": "ready", "run": None}
        self._stop = threading.Event()
        threading.Thread(target=self._ticker, daemon=True).start()
        self._boot_logs()

    # ---- 状态 ----
    def uptime_ms(self) -> int:
        return int((time.time() - self.boot_t) * 1000)

    @property
    def mode(self) -> str:
        return "rescue" if self.running == "rescue" else "kernel"

    @property
    def pending(self) -> bool:
        s = self.slots.get(self.running)
        return bool(s and s["state"] == "pending")

    def log(self, text: str, level: str = "I") -> None:
        with self.lock:
            ms = self.uptime_ms()
            line = f"{level} ({ms}) {text}"
            b = line.encode("utf-8")
            if len(b) > LOG_LINE_MAX:
                line = b[: LOG_LINE_MAX - 3].decode("utf-8", "ignore") + "…"
            self.logs.append((self.seq, ms, line))
            self.seq += 1
            if len(self.logs) > LOG_KEEP:
                del self.logs[: len(self.logs) - LOG_KEEP]

    def event(self, sid: str, value: int = -1, detail: str = "") -> None:
        with self.lock:
            self.recent.append({"id": sid, "value": value, "detail": detail, "t_ms": self.uptime_ms()})
            self.recent = self.recent[-16:]
        self.log(f"status: event {sid} {value} {detail}")

    def _boot_logs(self) -> None:
        s = self.slots[self.running]
        self.log(f"boot: running {self.running} {s['project']} {s['version']} build {s['build']}")
        self.log("wifi: connected, ip 127.0.0.1")

    def stop(self) -> None:
        self._stop.set()

    def _ticker(self) -> None:
        while not self._stop.wait(0.05):
            with self.lock:
                self.hid_tick()   # 租约到期不必等下一个请求
                if self.online and self.pending_deadline and time.time() > self.pending_deadline:
                    self.pending_deadline = None
                    self.log("ota: confirm timeout, rolling back", "W")
                    self._restart(self._rollback_boot, "unconfirmed")

    # ---- 重启模拟 ----
    def _restart(self, then, cause: Optional[str]) -> None:
        """带发起方的软件重启：下次开机 info 的 restart_cause 是 cause（同固件存在 RTC 不掉电变量里）。"""
        self._cause_next = cause
        self._reboot(then)

    def _reboot(self, then) -> None:
        self.online = False
        cause, self._cause_next = getattr(self, "_cause_next", None), None

        def done():
            with self.lock:
                self.logs.clear()  # 日志在 RAM 里，重启就没了，序号从 0 重来
                self.seq = 0
                self.boot_id = os.urandom(4).hex()
                self.active = {"WIFI_UP": {"value": -1, "detail": "127.0.0.1", "since_ms": 0}}
                self.recent = []
                self.boot_t = time.time()
                self.reset_reason = "sw"
                self.restart_cause = cause
                self.usb_mode = self.usb_nvs
                self.armed_until = 0.0
                self.app_allowed = False
                self._hid_q.clear()
                self.hid_done = self.hid_seq
                self.hid_executed = self.hid_dropped = 0     # 计数在 RAM 里，重启从 0 起
                self.hid_last_drop = None
                self.hid_release()
                self.app_running, self.app_state, self.app_error = None, "stopped", None
                self.app_events, self.ev_seq = [], 0
                then()
                self._boot_logs()
                if self.mode == "kernel" and self.app_auto:
                    self.start_app(self.app_auto)
                if self.running == "rescue":
                    self.active["RESCUE_MODE"] = {"value": -1, "detail": "", "since_ms": 0}
                self.online = True

        threading.Timer(self.reboot_delay, done).start()

    def _best_kernel(self, exclude: Optional[str] = None) -> Optional[str]:
        for lab in ("kernel_a", "kernel_b"):
            s = self.slots.get(lab)
            if lab != exclude and s and s["state"] == "valid":
                return lab
        return None

    def _rollback_boot(self) -> None:
        """待确认的新内核回滚：标 aborted，回上一个有效内核（没有就恢复固件）。"""
        bad = self.running
        if self.slots.get(bad):
            self.slots[bad]["state"] = "aborted"
        b = self.slots[bad]["build"] if self.slots.get(bad) else ""
        self.running = self._best_kernel(exclude=bad) or "rescue"
        self.boot_label = self.running
        self.pending_deadline = None
        self.last = {"result": "rolled_back", "build": b, "detail": ""}
        self.event("ROLLED_BACK", -1, b)

    def _boot_new(self, label: str) -> None:
        """OTA 后的重启：进新槽（待确认），或按 behavior 模拟崩溃回滚。"""
        s = self.slots[label]
        self.prev_kernel = self.running if self.running != "rescue" else None
        self.running = label
        s["state"] = "pending"
        if self.behavior == "crash_on_boot":
            self.crash = b"\x7fELF" + b"\0" * 60 + f"app_elf_sha256={s['build']}".encode() + os.urandom(256)
            self.crash_build = s["build"]
            self._rollback_boot()
            self.last["detail"] = "panic"
            self.log("Guru Meditation Error: Core 1 panic'ed (LoadProhibited) -- previous boot", "E")
            self.event("CRASH_RECOVERED", -1, "panic")
            self.reset_reason = "panic"
            return
        self.pending_deadline = time.time() + self.confirm_timeout
        self.active["OTA_PENDING"] = {"value": int(self.confirm_timeout), "detail": "", "since_ms": 0}
        if self.behavior == "fault":
            self.active["FAULT"] = {"value": -1, "detail": "display init failed", "since_ms": 0}
            self.log("display: init failed", "E")

    # ---- HID ----
    @property
    def hid_mounted(self) -> bool:
        return self.usb_mode in ("hid", "xinput") and self.usb_plugged

    @staticmethod
    def _now_us() -> int:
        return int(time.time() * 1e6)

    def pad_feed(self, recs: list) -> None:
        """xinput：手柄记录交给引擎，按理想时刻生效（不跟 hid_speed：片段本来就是按真实时间走的）。"""
        if self.usb_mode == "xinput":
            self.padsim.feed(recs, self._now_us())

    @property
    def armed(self) -> bool:
        return time.time() < self.armed_until

    def hid_tick(self) -> None:
        """推进模拟：到时刻的记录作用到按住表，执行完的批次出队（done_seq 跟上）；租约到期就停。"""
        now = time.time()
        if self.armed_until and now >= self.armed_until:
            self._hid_advance(self.armed_until)
            self.hid_lease_expire()
        self._hid_advance(now)

    def _hid_advance(self, now: float) -> None:
        while self._hid_q:
            b = self._hid_q[0]
            while b["done"] < len(b["recs"]) and b["times"][b["done"]] <= now:
                self._hid_apply(b["recs"][b["done"]])
                b["done"] += 1
            if b["t1"] > now:
                break
            self._hid_q.pop(0)
            self.hid_executed += b["count"]
            self.hid_done = b["seq"]

    @staticmethod
    def _left(b: dict) -> int:
        """批次还剩几项（JSON 动作按占队列的项数折算）。"""
        m = len(b["recs"])
        return -(-b["count"] * (m - b["done"]) // m) if m else b["count"]

    # 清队列的原因 → last_drop.why（同固件：lease idle disarm stop lock cancel app_off usb reboot）
    DROP_WHY = {"host": "disarm", "boot": "stop", "lease": "lease", "idle": "idle", "usb": "usb"}

    def _hid_flush(self, why: str) -> None:
        """清掉队列里没执行的项：执行了的记进 executed，没执行的记进 dropped 与 last_drop；done_seq 跟到最后一批。"""
        items, first, last = 0, None, None
        for b in self._hid_q:
            left = self._left(b)
            self.hid_executed += b["count"] - left
            if left:
                items += left
                first = b["seq"] if first is None else first
                last = b["seq"]
        if items:
            self.hid_dropped += items
            self.hid_last_drop = {"why": why, "seq_from": first, "seq_to": last, "items": items}
        self._hid_q.clear()
        self.hid_done = self.hid_seq

    def hid_executed_now(self) -> int:
        return self.hid_executed + sum(b["count"] - self._left(b) for b in self._hid_q)

    def hid_queue(self) -> int:
        self.hid_tick()
        return sum(self._left(b) for b in self._hid_q)

    def hid_enqueue(self, seq: int, recs: list, count: int, tag: Optional[str] = None) -> float:
        """入队一批（recs 用于模拟按住状态与执行进度，count 是占队列的项数），返回预计执行完的时刻。
        hid_speed 为 0 时立即执行完；否则按规划时长 × hid_speed 逐条执行。"""
        self.hid_tick()
        self.hid_tags[seq] = tag
        sched = hidtl.schedule_ms(recs)
        seconds = (sched[-1] if sched else 0) / 1000 * self.hid_speed
        t0 = max([time.time()] + [b["t1"] for b in self._hid_q])
        if seconds <= 0 and not self._hid_q:
            for r in recs:
                self._hid_apply(r)
            self.hid_executed += count
            self.hid_done = seq
            return t0
        times = [t0 + ms / 1000 * self.hid_speed for ms in sched]
        self._hid_q.append({"seq": seq, "tag": tag, "recs": list(recs), "times": times, "t0": t0,
                            "t1": max([t0 + max(seconds, 1e-3)] + times), "count": count, "done": 0})
        return t0 + seconds

    def _hid_apply(self, r) -> None:
        """一条记录作用到按住表（与固件的 held 一致：普通键最多 6 个，超了忽略）。"""
        if r.op == hidtl.OP_KEY_DOWN:
            if r.a not in self.held_keys:
                if r.a < hidtl.MOD_MIN and sum(1 for k in self.held_keys if k < hidtl.MOD_MIN) >= 6:
                    self.log(f"hid: 同时按住的键超过 6 个，忽略 0x{r.a:02X}", "W")
                else:
                    self.held_keys.append(r.a)
        elif r.op == hidtl.OP_KEY_UP:
            if r.a == 0:
                self.held_keys = []
            elif r.a in self.held_keys:
                self.held_keys.remove(r.a)
        elif r.op == hidtl.OP_BTN_DOWN:
            self.held_buttons |= r.a
        elif r.op == hidtl.OP_BTN_UP:
            self.held_buttons &= ~r.a
        elif r.op == hidtl.OP_CONSUMER:
            self.held_consumer = r.a | r.b << 8
        elif r.op == hidtl.OP_RELEASE_ALL:   # 手柄那一半由 padsim 在这条记录的时刻回中
            self.held_keys, self.held_buttons, self.held_consumer = [], 0, 0
        # 手柄记录不在这里：入队时交给 padsim（pad_feed），按理想时刻生效

    def press(self, *events: str, stop: bool = False) -> None:
        """测试用：造 BOOT 事件（down up click double long hold）。有配对请求在等时，非急停的单击 = 允许、
        双击 = 拒绝，这两下不进事件环（同固件：不交给应用）。"""
        with self.lock:
            for ev in events:
                if not stop and ev in ("click", "double") and self.pair_waiting():
                    self.pair_decide("approved" if ev == "click" else "denied")
                    continue
                seq = len(self.buttons) + 1
                self.buttons.append({"seq": seq, "ms": int((time.time() - self.boot_t) * 1000), "ev": ev, "stop": stop})

    def hid_release(self) -> None:
        """松开全部（同 RELEASE_ALL；xinput 里手柄回中）。"""
        self.held_keys, self.held_buttons, self.held_consumer = [], 0, 0
        self.padsim.clear()

    def pad_state(self) -> Optional[dict]:
        """GET /v1/hid 的 pad：只在 xinput 模式，其余为 None。"""
        if self.usb_mode != "xinput":
            return None
        names = {bit: n for n, bit in hidtl.PAD_BUTTONS.items()}
        now = self._now_us()
        p = self.padsim.state(now)
        return {"buttons": [names[b] for b in sorted(names) if p["buttons"] & (1 << b)],
                **{k: p[k] for k in ("lt", "rt", "lx", "ly", "rx", "ry")},
                "segs": self.padsim.eng.segs(now),
                "rumble": list(self.pad_rumble), "led": self.pad_led, "probe": self.pad_probe}

    def hid_state(self) -> dict:
        queue = self.hid_queue()
        left = max(0, int(self.armed_until - time.time() + 0.999)) if self.armed else 0
        batch = None
        if self._hid_q and self._hid_q[0]["t0"] <= time.time():
            b = self._hid_q[0]
            batch = {"seq": b["seq"], "tag": b["tag"], "started_ms": int((b["t0"] - self.boot_t) * 1000),
                     "done": b["count"] - self._left(b), "count": b["count"]}
        return {"usb": self.usb_mode, "mounted": self.hid_mounted, "armed": self.armed, "armed_left_s": left,
                "app_allowed": self.app_allowed, "app_paused": self.app_paused, "active": queue > 0, "queue": queue, "queue_max": self.queue_max,
                "sent": self.hid_sent, "last_seq": self.hid_seq, "done_seq": self.hid_done,
                "leds": {"num": False, "caps": False, "scroll": False}, "stopped": self.hid_stopped,
                "held": {"keys": list(self.held_keys), "buttons": self.held_buttons, "consumer": self.held_consumer},
                "pad": self.pad_state(),
                "batch": batch,
                **({"executed": self.hid_executed_now(), "dropped": self.hid_dropped, "last_drop": self.hid_last_drop}
                   if self.hid_counts else {})}

    def timeline_recs(self, seq: Optional[int] = None) -> list:
        """收到的时间线记录还原成 hidtl.Rec（seq 给了只要那一批）。"""
        ops = {v: k for k, v in hidtl.OP_NAMES.items()}
        return [hidtl.Rec(r["dt"], ops[r["op"]], r["a"], r["b"], r["c"])
                for x in self.hid_timeline if seq is None or x["seq"] == seq for r in [x["record"]]]

    # ---- 卡上的时间线 ----
    PLAY_BATCH = 512

    def play_refresh(self) -> None:
        """按 done_seq 更新 done；全部执行完 → done。"""
        p = self.play
        if p["state"] != "playing" or not self._play_seqs:
            return
        inq = {b["seq"]: b["done"] for b in self._hid_q}     # 在队里的批次按已执行的记录数算
        p["done"] = sum(inq[s] if s in inq else (n if s <= self.hid_done else 0) for s, n in self._play_seqs)
        if p["done"] >= p["records"]:
            p["state"] = "done"
            p["elapsed_ms"] = int((time.time() - self._play_t0) * 1000)

    def _play_finish(self, why: str) -> None:
        self.play.update(state="stopped", why=why, elapsed_ms=int((time.time() - self._play_t0) * 1000))
        self.log(f"sdplay: stopped ({why})")

    def play_start(self, path: str, tag: str, recs: list) -> None:
        n = len(recs)
        self.play = {"state": "playing", "path": path, "src": "net", "tag": tag, "records": n, "sent": 0, "done": 0,
                     "duration_ms": hidtl.play_duration_ms(recs), "elapsed_ms": 0, "why": None, "message": None}
        self._play_t0 = time.time()
        self._play_seqs = []
        if self.play_hold:
            return
        for i in range(0, n, self.PLAY_BATCH):
            chunk = recs[i:i + self.PLAY_BATCH]
            self.hid_seq += 1
            seq = self.hid_seq
            self.hid_timeline += [{"seq": seq, "record": r.to_dict()} for r in chunk]
            self.hid_sent += sum(hidtl.FRAMES[r.op] for r in chunk)
            self._play_seqs.append((seq, len(chunk)))
            self.hid_enqueue(seq, chunk, len(chunk), tag)
            self.pad_feed(chunk)
        self.play["sent"] = n
        self.play_refresh()

    def play_status(self) -> dict:
        self.hid_tick()
        self.play_refresh()
        d = dict(self.play)
        if d["state"] == "playing":
            d["elapsed_ms"] = int((time.time() - self._play_t0) * 1000)
        return d

    def play_abort(self, why: str = "stop") -> None:
        """停播（同 hid_cancel：清掉网络来源没发的项、松开全部，不上锁）。测试也用它模拟 sd_read / file_changed。"""
        self.hid_tick()
        self.play_refresh()
        if self.play["state"] != "playing":
            return
        self._hid_flush("cancel")
        self.hid_release()
        self._play_finish(why)

    def _hid_halt(self, why: str) -> None:
        if self.play["state"] == "playing" and self.play["src"] == "net":
            self.play_refresh()
            if self.play["state"] == "playing":
                self._play_finish("flushed")
        self._hid_flush(self.DROP_WHY.get(why, why))  # 与固件一样：停下时没执行的批次都算结束（done_seq 跟上）
        self.armed_until = 0.0
        self.hid_release()
        self.hid_stopped = {"why": why, "ms": self.uptime_ms()}
        self.event("HID_STOPPED", -1, why)

    def hid_stop(self, why: str) -> None:
        """急停（BOOT / disarm）：清队列、松开全部、上锁、关应用来源（开着的就记成暂停，重启应用恢复）。"""
        self.app_paused = self.app_paused or self.app_allowed
        self.app_allowed = False
        self._hid_halt(why)

    def hid_lock(self) -> None:
        """正常收尾上锁（POST /v1/hid/lock）：同租约到期，清网络来源、松开全部、上锁；不记 stopped、不发 HID_STOPPED、
        不碰应用来源。"""
        if self.play["state"] == "playing" and self.play["src"] == "net":
            self.play_refresh()
            if self.play["state"] == "playing":
                self._play_finish("flushed")
        self._hid_flush("lock")
        if self.armed_until:
            self.armed_until = 0.0
        self.hid_release()

    def hid_lease_expire(self) -> None:
        """租约到期：清掉网络来源的待执行项（假设备只有网络来源的队列）、松开全部、上锁；应用来源不受影响。"""
        self._hid_halt("lease")

    # ---- 整屏样张预览 ----
    def preview_live(self) -> Optional[dict]:
        """在显示的预览；到时就撤掉（同设备的定时器）。"""
        p = self.preview
        if p and time.time() >= p["until"]:
            p = self.preview = None
        return p

    def preview_state(self) -> dict:
        p = self.preview_live()
        left = max(1, math.ceil(p["until"] - time.time())) if p else 0
        return {"active": bool(p), "left_s": left}

    # ---- 文件 ----
    def fs_used(self) -> int:
        return sum(len(v) for v in self.files.values())

    def mkdirs(self, path: str) -> None:
        parts = path.strip("/").split("/")
        for i in range(1, len(parts) + 1):
            self.dirs.add("/" + "/".join(parts[:i]))

    def children(self, d: str) -> list[dict]:
        pre = d.rstrip("/") + "/"
        out = {}
        for x in self.dirs:
            if x != d and x.startswith(pre) and "/" not in x[len(pre):]:
                out[x[len(pre):]] = {"name": x[len(pre):], "dir": True}
        for f, b in self.files.items():
            if f.startswith(pre) and "/" not in f[len(pre):]:
                out[f[len(pre):]] = {"name": f[len(pre):], "dir": False, "size": len(b)}
        return [out[k] for k in sorted(out)]

    def rmtree(self, d: str) -> None:
        pre = d.rstrip("/") + "/"
        for f in [f for f in self.files if f.startswith(pre)]:
            del self.files[f]
        for x in [x for x in self.dirs if x == d or x.startswith(pre)]:
            self.dirs.discard(x)

    # ---- TF 卡 ----
    def sd_used(self) -> int:
        return sum(len(v) for v in self.sd_files.values())

    def sd_mount(self) -> Optional[str]:
        """没挂上就试着挂一次（两次尝试至少隔 sd_retry_s 秒）；返回挂不上的原因，挂上了返回 None。"""
        if not self.sd_present:
            self.sd_mounted = False
        if self.sd_mounted:
            return None
        now = time.time()
        if now - self.sd_try_at < self.sd_retry_s:
            return f"刚试过，{self.sd_retry_s:g} 秒后再试"
        self.sd_try_at = now
        if not self.sd_present:
            self.sd_reason = "no_card"
            return "没检测到卡"
        if not self.sd_fat:
            self.sd_reason = "not_fat"
            return "不是 FAT（不会自动格式化）"
        self.sd_mounted = True
        self.log("sd: mounted")
        return None

    def sd_io_fail(self) -> bool:
        """注入的 I/O 错：到点就卸载（下一个请求重挂）并返回 True。"""
        if self.sd_fail_in is None:
            return False
        self.sd_fail_in -= 1
        if self.sd_fail_in > 0:
            return False
        self.sd_fail_in = None
        self.sd_mounted, self.sd_reason, self.sd_try_at = False, "io_error", 0.0
        self.log("sd: I/O error, unmounted", "E")
        return True

    def sd_children(self, d: str) -> list[dict]:
        pre = d.rstrip("/") + "/"
        out = {}
        mt = (lambda p: {"mtime": self.sd_mtimes.get(p)}) if self.sd_mtime else (lambda p: {})
        for x in self.sd_dirs:
            if x != d and x.startswith(pre) and "/" not in x[len(pre):]:
                out[x[len(pre):]] = {"name": x[len(pre):], "dir": True, **mt(x)}
        for f, b in self.sd_files.items():
            if f.startswith(pre) and "/" not in f[len(pre):]:
                out[f[len(pre):]] = {"name": f[len(pre):], "dir": False, "size": len(b), **mt(f)}
        return [out[k] for k in sorted(out)]

    # ---- 日志黑匣子 ----
    def seed_log(self, n: int, build: str = "a0a0a0a000000001", reason: str = "poweron", text=None,
                 mtime: Optional[int] = None) -> str:
        """往卡上放一个黑匣子文件 /stick/logs/<编号>-<构建号前 8 位>-<原因>.log，返回卡上路径。
        text 是 str / bytes / 行列表；省略时写头行与两行日志。mtime 是列目录时这个文件的 mtime（UTC 秒）。"""
        name = f"{n:06d}-{build[:8]}-{reason}.log"
        if text is None:
            text = [f"# stick 黑匣子 {n:06d} {self.id} stick_kernel 0.1.0 {build} 重启原因 {reason} 开机标识 {n:08x}",
                    "I (100) stick: boot", f"I (200) stick: run {n}"]
        if isinstance(text, list):
            text = "".join(x + "\n" for x in text)
        data = text.encode("utf-8") if isinstance(text, str) else bytes(text)
        with self.lock:
            self.sd_dirs.update({"/stick", "/stick/logs"})
            self.sd_files[f"/stick/logs/{name}"] = data
            self.sd_mtimes[f"/stick/logs/{name}"] = mtime
        return f"/stick/logs/{name}"

    def blackbox_info(self) -> dict:
        if self.blackbox is not None:
            return dict(self.blackbox)
        if not (self.sd_present and self.sd_mounted):
            return {"state": "waiting", "file": None, "bytes": 0, "lost": 0}
        logs = sorted(f for f in self.sd_files if re.fullmatch(r"/stick/logs/\d{6}-[0-9a-f]{8}-[a-z_]+\.log", f))
        if not logs:
            return {"state": "waiting", "file": None, "bytes": 0, "lost": 0}
        return {"state": "writing", "file": logs[-1], "bytes": len(self.sd_files[logs[-1]]), "lost": 0}

    # ---- 应用 ----
    def manifest(self, app_id: str) -> tuple[Optional[dict], Optional[str]]:
        raw = self.files.get(f"/apps/{app_id}/manifest.json")
        if raw is None:
            return None, "没有 manifest.json"
        try:
            m = json.loads(raw)
        except ValueError:
            return None, "manifest.json 不是 JSON"
        if not isinstance(m, dict) or m.get("id") != app_id:
            return None, "清单 id 与目录名不一致"
        if not isinstance(m.get("perms", []), list):
            return None, "perms 要是列表"
        return m, None

    def emit(self, app_id: str, data) -> None:
        self.app_events.append({"seq": self.ev_seq, "ms": self.uptime_ms(), "app": app_id, "data": data})
        self.ev_seq += 1
        del self.app_events[:-EVENTS_KEEP]

    def stop_app(self) -> None:
        if self.app_running:
            self.log(f"apps: stop {self.app_running}")
        if self.monitor and self.monitor.get("owner") == "app":   # 应用停止时清掉它设的监视页状态
            self.monitor = None
        if self.app_running == APP_MACRO:
            self.macro.update(state="ready", run=None)
        self.app_running, self.app_state, self.app_error = None, "stopped", None
        if self.app_allowed:   # 应用来源关闭：松开全部
            self.hid_release()
        self.app_allowed = self.app_paused = False

    def start_app(self, app_id: str) -> tuple[int, dict]:
        if f"/apps/{app_id}" not in self.dirs:
            return 404, {"ok": False, "error": "no_app", "message": f"没有应用 {app_id}"}
        m, err = self.manifest(app_id)
        if err:
            return 400, {"ok": False, "error": "bad_manifest", "message": err}
        self.stop_app()
        main = m.get("main", "main.lua")
        self.app_running, self.app_state = app_id, "running"
        self.app_started_ms = self.uptime_ms()
        self.app_allowed = "hid" in m.get("perms", [])
        self.app_paused = False
        self.log(f"apps: start {app_id}")
        src = self.files.get(f"/apps/{app_id}/{main}")
        if src is None:
            return 200, self._app_fail(app_id, f"cannot open {main}")
        for n, line in enumerate(src.decode("utf-8", "replace").splitlines(), 1):
            if mt := _RE_PRINT.match(line):
                self.log(f"app:{app_id}: {mt.group(1)}")
            elif mt := _RE_EMIT.match(line):
                try:
                    self.emit(app_id, json.loads(mt.group(1)))
                except ValueError:
                    pass
            elif mt := _RE_ERROR.match(line):
                return 200, self._app_fail(app_id, f"{main}:{n}: {mt.group(1)}")
        if app_id == APP_MACRO:
            self.macro_boot()
        return 200, {"ok": True, "running": app_id}

    # ---- 宏播放器模拟（docs/web.md 第 7 节；真的播放器是 apps/macro/main.lua） ----
    def _macro_raw(self, where: str, name: str) -> Optional[bytes]:
        if where == "sd":
            if not (self.sd_present and self.sd_mounted):
                return None
            return self.sd_files.get(f"{macromod.SD_DIR}/{name}.json")
        return self.files.get(f"{macromod.FS_DIR}/{name}.json")

    def _macro_load(self, where: str, name: str) -> tuple[Optional[dict], Optional[str]]:
        raw = self._macro_raw(where, name)
        if raw is None:
            return None, f"{'TF 卡' if where == 'sd' else '设备'}上读不到 {name}（not_found）"
        try:
            doc = json.loads(raw)
        except ValueError:
            return None, f"{name} 不是合法 JSON"
        errs = macromod.validate(doc)
        if errs:
            return None, f"{name}：{errs[0]}"
        return doc, None

    def macro_list(self) -> list[dict]:
        out = []
        for e in self.children(macromod.FS_DIR):
            if not e["dir"] and macromod.is_macro_file(e["name"]):
                out.append({"where": "fs", "name": e["name"][:-5]})
        if self.sd_present and self.sd_mounted and macromod.SD_DIR in self.sd_dirs:
            for e in self.sd_children(macromod.SD_DIR):
                if not e["dir"] and macromod.is_macro_file(e["name"]):
                    out.append({"where": "sd", "name": e["name"][:-5]})
        return out

    def _macro_show(self, state: str, line1: str = "", line2: str = "", progress=None, doc=None) -> None:
        # 同 apps/macro/main.lua 的 show()：在跑的宏（试跑的那个）优先，徽章试跑时写「试跑」
        run = self.macro.get("run")
        tgt = run if run and state in ("running", "stopped") else self.macro["cur"]
        mode = (doc or {}).get("mode", "once")
        badge = "试跑" if run and run.get("trial") and tgt is run else ("LOOP" if mode == "loop" else "单次")
        st = {"name": (tgt or {}).get("name", "宏播放器")[:10], "mode": badge,
              "source": "TF 卡" if (tgt or {}).get("where") == "sd" else "设备", "state": state, "title": "",
              "line1": line1, "line2": line2, "progress": progress}
        self.monitor = {"status": st, "owner": "app", "until": None}

    def _macro_kind(self) -> str:
        return "gamepad" if self.usb_mode == "xinput" else "keyboard"

    def _macro_save(self, cur: Optional[dict]) -> None:
        """同 main.lua 的 save_current / save_none：kv 按种类记（cur 键盘宏、cur_pad 手柄宏），_current.json 顶层是
        这个模式的当前宏（带 kind），slots 是两种各自记着的。"""
        kind = self._macro_kind()
        self.mkdirs(macromod.FS_DIR)
        kvp = f"{macromod.FS_DIR}/{macromod.KV_FILE}"
        try:
            kv = json.loads(self.files.get(kvp, b"{}"))
        except ValueError:
            kv = {}
        if cur:
            kv["cur_pad" if kind == "gamepad" else "cur"] = {"where": cur["where"], "name": cur["name"]}
        self.files[kvp] = json.dumps(kv, ensure_ascii=False).encode("utf-8")
        slots = {k: kv[key] for k, key in (("keyboard", "cur"), ("gamepad", "cur_pad")) if isinstance(kv.get(key), dict)}
        body = {**({"where": cur["where"], "name": cur["name"]} if cur else {}), "kind": kind, "slots": slots}
        self.files[f"{macromod.FS_DIR}/{macromod.CURRENT_FILE}"] = json.dumps(body, ensure_ascii=False).encode("utf-8")

    def macro_boot(self) -> None:
        """播放器启动（同 main.lua）：读 kv 里这个模式记着的当前宏（键盘宏 cur、手柄宏 cur_pad）；没有、读不了或已经
        不是这一种，就选同种的第一个；一个同种的都没有就没有当前宏。_current.json 跟着这次的模式写一遍。"""
        kind = self._macro_kind()
        try:
            kv = json.loads(self.files.get(f"{macromod.FS_DIR}/{macromod.KV_FILE}", b"{}"))
        except ValueError:
            kv = {}
        c = kv.get("cur_pad" if kind == "gamepad" else "cur") if isinstance(kv, dict) else None
        cur = None
        if isinstance(c, dict) and isinstance(c.get("name"), str):
            cur = {"where": "sd" if c.get("where") == "sd" else "fs", "name": c["name"]}

        def same_kind(e) -> bool:
            doc = self._macro_load(e["where"], e["name"])[0]
            return doc is not None and macromod.kind_of(doc) == kind

        if cur is not None and self._macro_load(cur["where"], cur["name"])[0] is not None and not same_kind(cur):
            cur = None
        if cur is None:
            cur = next((e for e in self.macro_list() if same_kind(e)), None)
        self._macro_save(cur)
        self.macro.update(cur=cur, state="ready", run=None)
        doc = self._macro_load(cur["where"], cur["name"])[0] if cur else None
        none = "没有手柄宏：在网页上新建" if kind == "gamepad" else "没有键盘宏：在网页上新建"
        self._macro_show("ready", "单击运行 · 双击换下一个" if cur else none, doc=doc)

    def macro_msg(self, d) -> None:
        """apps/msg 送到播放器：同 main.lua 的命令与事件（不真的按键）。"""
        m = self.macro
        if not isinstance(d, dict) or not isinstance(d.get("cmd"), str):
            return self.emit(APP_MACRO, {"ev": "error", "sent_keys": 0, "message": "消息要是 {\"cmd\":\"select|run|stop|reload\", ...}"})
        cmd, name, where = d["cmd"], d.get("name"), d.get("where") or "fs"
        if (cmd == "select" or (cmd == "run" and name is not None)) and (
                not isinstance(name, str) or where not in ("fs", "sd")):
            return self.emit(APP_MACRO, {"ev": "error", "sent_keys": 0, "message": f"{cmd} 要带 name（字符串），where 只认 fs / sd"})
        if cmd == "plan":   # 试走：不发 HID、不改当前宏、不停正在跑的（同 main.lua 的 plan；trace 只给步骤摘要）
            if "doc" in d:
                doc = d["doc"]
                if isinstance(doc, str):
                    try:
                        doc = json.loads(doc)
                    except ValueError:
                        return self.emit(APP_MACRO, {"ev": "plan", "ok": False, "message": "doc 不是合法 JSON"})
                errs = macromod.validate(doc)
                if errs:
                    return self.emit(APP_MACRO, {"ev": "plan", "ok": False, "name": doc.get("name") if isinstance(doc, dict) else None,
                                                 "message": errs[0]})
                pname, pwhere = doc.get("name"), None
            else:
                if not isinstance(name, str) or where not in ("fs", "sd"):
                    return self.emit(APP_MACRO, {"ev": "plan", "ok": False, "message": "plan 要带 name（字符串）或 doc"})
                doc, err = self._macro_load(where, name)
                if err:
                    return self.emit(APP_MACRO, {"ev": "plan", "ok": False, "name": name, "message": err})
                pname, pwhere = name, where
            limit = d.get("trace", 20)
            steps = doc.get("steps") or []
            ev = {"ev": "plan", "ok": True, "name": pname, "where": pwhere, "mode": doc.get("mode", "once"),
                  "objects": macromod.count_steps(doc), "total": macromod.expand_count(doc), "est_ms": 0,
                  "trace": [f"{i + 1} {json.dumps(s, ensure_ascii=False)}" for i, s in enumerate(steps[:limit])]}
            if d.get("json"):
                js = json.dumps(doc, ensure_ascii=False)
                ev.update(json=js, json_bytes=len(js.encode()))
            return self.emit(APP_MACRO, ev)
        if cmd in ("select", "reload") and m["state"] == "running":
            self.macro_halt("host" if cmd == "select" else "reload")
        if cmd == "select" or cmd == "reload":
            cur = {"where": where, "name": name} if cmd == "select" else m["cur"]
            if cur is None:
                return self.emit(APP_MACRO, {"ev": "error", "sent_keys": 0, "message": "没有当前宏"})
            doc, err = self._macro_load(cur["where"], cur["name"])
            if err:
                return self.emit(APP_MACRO, {"ev": "error", "sent_keys": 0, "name": cur["name"], "where": cur["where"], "message": err})
            if macromod.kind_of(doc) != self._macro_kind():   # 另一种的宏不能当这个模式的当前宏
                msg = ("这是手柄宏，现在是键盘鼠标模式：切到手柄模式后再设为当前" if macromod.kind_of(doc) == "gamepad"
                       else "这是键盘宏，现在是手柄模式：切回键盘鼠标模式后再设为当前")
                return self.emit(APP_MACRO, {"ev": "error", "sent_keys": 0, "name": cur["name"], "where": cur["where"],
                                             "kind": macromod.kind_of(doc), "message": msg})
            m["cur"] = cur
            self._macro_save(cur)
            ev = {"ev": "selected", "name": cur["name"], "where": cur["where"], "kind": macromod.kind_of(doc),
                  "mode": doc.get("mode", "once"),
                  "total": macromod.expand_count(doc)}
            ev.update({"by": "host"} if cmd == "select" else {"reload": True})
            self._macro_show("ready", "单击运行 · 双击换下一个", doc=doc)
            return self.emit(APP_MACRO, ev)
        if cmd == "run":
            if m["state"] == "running":
                r = m["run"]
                return self.emit(APP_MACRO, {"ev": "started", "name": r["name"], "where": r["where"], "already": True})
            rounds = d.get("rounds")
            if rounds is not None and (isinstance(rounds, bool) or not isinstance(rounds, int) or not 1 <= rounds <= 20):
                return self.emit(APP_MACRO, {"ev": "error", "sent_keys": 0,
                                             "message": f"rounds 要是 1–20 的整数（跑几轮后停），现在是 {json.dumps(rounds)}"})
            if self.app_paused:
                return self.emit(APP_MACRO, {"ev": "error", "sent_keys": 0, "message": MACRO_PAUSED})
            trial = name is not None
            target = {"where": where, "name": name} if trial else m["cur"]
            if target is None:
                return self.emit(APP_MACRO, {"ev": "error", "sent_keys": 0, "message": "没有宏：先 stick macro put，或在网页上新建"})
            doc, err = self._macro_load(target["where"], target["name"])
            if err:
                return self.emit(APP_MACRO, {"ev": "error", "sent_keys": 0, "name": target["name"], "where": target["where"],
                                             "message": err})
            mode = "once" if trial else doc.get("mode", "once")
            total = macromod.expand_count(doc)
            m.update(state="running", run={**target, "mode": mode, "trial": trial, "total": total, "rounds": rounds})
            self._macro_show("running", ("试跑 · " if trial else "") + f"第 0/{total} 步", progress=0, doc=doc)
            ev = {"ev": "started", "name": target["name"], "where": target["where"], "mode": mode, "total": total,
                  "by": "host"}
            if trial:
                ev["trial"] = True
            if rounds is not None:
                ev["rounds"] = rounds
            return self.emit(APP_MACRO, ev)
        if cmd == "stop":
            if m["state"] == "running":
                return self.macro_halt("host")
            return self.emit(APP_MACRO, {"ev": "stopped", "why": "host", "idle": True, "sent_keys": 0})
        return self.emit(APP_MACRO, {"ev": "error", "sent_keys": 0, "message": f"不认识的命令 {cmd}"})

    def macro_halt(self, why: str) -> None:
        r = self.macro["run"]
        self.macro["state"] = "stopped"
        self._macro_show("stopped", "停在第 1 步", "单击从第 1 步重新开始")   # 先显示（还认得是哪个宏）再清 run
        self.macro["run"] = None
        ev = {"ev": "stopped", "name": r["name"], "where": r["where"], "why": why, "round": 1,
              "step": 1, "total": r["total"], "sent_keys": 0}
        if r.get("rounds") is not None:
            ev["rounds"] = r["rounds"]
        self.emit(APP_MACRO, ev)

    def macro_finish(self) -> None:
        """测试用：正在跑的宏跑完（once / 试跑）。"""
        with self.lock:
            r = self.macro["run"]
            if not r:
                return
            self.macro.update(state="ready", run=None)
            self._macro_show("ready", f"跑完 {r['total']} 步")
            ev = {"ev": "done", "name": r["name"], "where": r["where"], "steps": r["total"], "ms": 0,
                  "sent_keys": r["total"] * (r.get("rounds") or 1)}
            if r["trial"]:
                ev["trial"] = True
            if r.get("rounds") is not None:
                ev["rounds"] = r["rounds"]
            self.emit(APP_MACRO, ev)

    # ---- 按 BOOT 配对 ----
    def pair_waiting(self) -> bool:
        p = self.pair
        if p and p["state"] == "waiting" and time.time() > p["until"]:
            p["state"] = "expired"
            self.log("pair: expired")
        return bool(p and p["state"] == "waiting")

    def pair_decide(self, state: str) -> None:
        self.pair["state"] = state
        if state == "approved" and self.key is None:
            self.key = os.urandom(32)    # 没有密钥就先生成（同固件）
        self.log(f"pair: {state} {self.pair['name']}")

    # ---- 设备网页 ----
    def www_manifest(self) -> Optional[dict]:
        raw = self.files.get("/www/manifest.json")
        if raw is None:
            return None
        try:
            m = json.loads(raw)
        except ValueError:
            return None
        return m if isinstance(m, dict) else None

    def _app_fail(self, app_id: str, message: str) -> dict:
        self.app_state, self.app_error = "error", message
        if self.app_allowed:
            self.hid_release()
        self.app_allowed = False
        self.log(f"app:{app_id}: {message}", "E")
        self.event("APP_ERROR", -1, app_id)
        return {"ok": False, "error": "app_error", "message": message}

    def apps_state(self) -> dict:
        out = []
        for e in self.children("/apps"):
            if not e["dir"]:
                continue
            app_id = e["name"]
            pre = f"/apps/{app_id}/"
            size = sum(len(b) for f, b in self.files.items() if f.startswith(pre))
            m, err = self.manifest(app_id)
            if err:
                out.append({"id": app_id, "error": "bad_manifest", "size": size, "auto": self.app_auto == app_id})
            else:
                out.append({"id": app_id, "name": m.get("name", app_id), "version": m.get("version", ""),
                            "perms": m.get("perms", []), "auto": self.app_auto == app_id, "size": size})
        return {"apps": out, "running": self.app_running, "state": self.app_state, "error": self.app_error,
                "mem": 34567 if self.app_running else 0, "mem_max": 2097152, "auto": self.app_auto,
                "started_ms": self.app_started_ms if self.app_running else 0}

    # ---- info ----
    def info(self) -> dict:
        with self.lock:
            run = self.slots[self.running]
            slots = []
            for lab in ("rescue", "kernel_a", "kernel_b"):
                s = self.slots.get(lab)
                slots.append({"label": lab, **s} if s else {"label": lab, "state": "empty"})
            left = None
            if self.pending_deadline:
                left = max(0, int(self.pending_deadline - time.time()))
            d = {
                "ok": True, "api": 1, "id": self.id, "mode": self.mode,
                "fw": {"project": run["project"], "version": run["version"], "build": run["build"],
                       "idf": "v6.1.1", "date": "Nov 29 2026 12:00:00"},
                "uptime_ms": self.uptime_ms(),
                "reset_reason": self.reset_reason,
                "restart_cause": self.restart_cause,
                "heap": {"internal_free": 180000, "internal_min": 150000, "psram_free": 7800000},
                "wifi": {"ssid": self.wifi_current, "rssi": -50, "ip": "127.0.0.1", "provisioning": False,
                         "known": len(self.wifi_known)},
                "paired": self.key is not None,
                "lang": self.lang,
                "ota": {"running": self.running, "boot": self.boot_label,
                        "state": run["state"], "confirm_left_s": left, "sign_key": self.sign_key,
                        "slots": slots, "last": dict(self.last)},
                "crash": {"present": True, "build": self.crash_build, "size": len(self.crash), "task": "main", "pc": "0x42001234",
                          "backtrace": ["0x42001234", "0x42005678"]} if self.crash else {"present": False},
            }
            if self.mode == "kernel":
                pl = self.play_status()
                d["hid"] = {"usb": self.usb_mode, "mounted": self.hid_mounted, "armed": self.armed,
                            "play": {k: pl[k] for k in ("state", "path", "done", "records")}}
                d["apps"] = {"running": self.app_running, "state": self.app_state, "auto": self.app_auto,
                             "fs_used": self.fs_used(), "fs_total": FS_TOTAL,
                             "fonts": [20, 24, 32, 48] if "/fonts/cjk.ttf" in self.files else [],
                             "time_synced": True}
                if self.sd_present and self.sd_mounted:
                    d["sd"] = {"present": True, "card": "USD", "kind": "SDHC/SDXC", "bus_khz": 40000,
                               "total": self.sd_total, "used": self.sd_used()}
                else:
                    d["sd"] = {"present": False, "reason": "no_card" if not self.sd_present else self.sd_reason}
                d["blackbox"] = self.blackbox_info()
                m = self.www_manifest()
                d["www"] = {"version": m.get("version"), "api": m.get("api")} if m else None
            return d


class _Handler(BaseHTTPRequestHandler):
    server_version = "stick-fake/1"
    dev: FakeDevice  # 由 make_server 绑定

    def log_message(self, fmt, *args):  # 不往 stderr 打
        pass

    # ---- 回复 ----
    def _json(self, status: int, obj: dict) -> None:
        b = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        if getattr(self, "_next_nonce", None):
            self.send_header("X-Stick-Nonce", self._next_nonce)
        self.end_headers()
        self.wfile.write(b)

    def _err(self, status: int, code: str, msg: str = "") -> None:
        self._json(status, {"ok": False, "error": code, "message": msg})

    def _ok(self, **kw) -> None:
        self._json(200, {"ok": True, **kw})

    # ---- 鉴权 ----
    def _new_nonce(self) -> str:
        dev = self.dev
        n = os.urandom(16).hex()
        with dev.lock:
            now = time.time()
            for k in [k for k, e in dev.nonces.items() if e < now]:
                del dev.nonces[k]
            while len(dev.nonces) >= NONCE_MAX:
                dev.nonces.pop(next(iter(dev.nonces)))
            dev.nonces[n] = now + NONCE_TTL
        return n

    def _auth(self) -> Optional[str]:
        """返回声称的体哈希；失败时已回复并返回 None。鉴权过的 JSON 回复带下一个 nonce（X-Stick-Nonce）。"""
        dev = self.dev
        if dev.key is None:
            self._err(403, "unpaired", "设备没配对")
            return None
        if dev.piggyback_nonce:
            self._next_nonce = self._new_nonce()
        auth = self.headers.get("Authorization", "")
        claimed = self.headers.get("X-Stick-Sha256", "")
        m = re.fullmatch(r"Stick ([0-9a-f]{32}):([0-9a-f]{64})", auth)
        if not m or not re.fullmatch(r"[0-9a-f]{64}", claimed):
            self._err(401, "auth_required", "缺少或格式不对的 Authorization / X-Stick-Sha256")
            return None
        nonce, mac = m.groups()
        with dev.lock:
            exp = dev.nonces.pop(nonce, None)
        if exp is None or exp < time.time():
            dev.event("AUTH_REJECTED", -1, "bad_nonce")
            self._err(401, "bad_nonce", "nonce 无效、已用过或过期")
            return None
        want = sign(dev.key, self.command, self.path, nonce, claimed)
        if not hmac.compare_digest(want, mac):
            dev.event("AUTH_REJECTED", -1, "bad_mac")
            self._err(401, "bad_mac", "mac 不对")
            return None
        return claimed

    def _body(self, claimed: Optional[str], max_len: int) -> Optional[bytes]:
        n = int(self.headers.get("Content-Length", "0") or 0)
        if n > max_len:
            self._err(413, "too_large", f"请求体超过 {max_len} 字节")
            return None
        data = self.rfile.read(n) if n else b""
        if claimed is not None and hashlib.sha256(data).hexdigest() != claimed:
            self._err(400, "body_mismatch", "请求体哈希不符")
            return None
        return data

    # ---- 分发 ----
    def _dispatch(self) -> None:
        dev = self.dev
        self._next_nonce = None
        if not dev.online:
            self.close_connection = True
            return  # 不回复，等同于连不上
        u = urllib.parse.urlsplit(self.path)
        q = {k: v[-1] for k, v in urllib.parse.parse_qs(u.query).items()}
        route = (self.command, u.path)
        dev.requests.append(f"{self.command} {self.path}")
        dev.log(f"http: {self.command} {u.path}")

        if route == ("GET", "/v1/info"):
            return self._json(200, dev.info())
        if route == ("GET", "/v1/nonce"):
            return self._ok(nonce=self._new_nonce(), ttl_s=NONCE_TTL)
        if u.path == "/v1/pair" and self.command in ("GET", "POST"):
            return self._pair(q)
        if self.command == "GET" and not u.path.startswith(("/v1/", "/prov/")):
            return self._www(u.path)

        known = {("GET", "/v1/status"), ("GET", "/v1/logs"), ("GET", "/v1/crash"), ("DELETE", "/v1/crash"),
                 ("POST", "/v1/ota"), ("POST", "/v1/ota/confirm"), ("POST", "/v1/ota/rollback"),
                 ("POST", "/v1/boot"), ("POST", "/v1/reboot"), ("POST", "/v1/identify"),
                 ("GET", "/v1/wifi"), ("POST", "/v1/wifi"), ("POST", "/v1/wifi/forget"), ("GET", "/v1/snap"),
                 ("GET", "/v1/lang"), ("POST", "/v1/lang"),
                 ("POST", "/v1/debug/net_drop"), ("POST", "/v1/debug/crash"), ("POST", "/v1/debug/status")}
        kernel_only = {("GET", "/v1/hid"), ("POST", "/v1/hid/arm"), ("POST", "/v1/hid/disarm"), ("POST", "/v1/hid/lock"),
                       ("POST", "/v1/hid"),
                       ("POST", "/v1/hid/timeline"), ("POST", "/v1/hid/play_file"), ("GET", "/v1/hid/play_file"),
                       ("POST", "/v1/hid/play_file/stop"), ("POST", "/v1/hid/pad_probe"),
                       ("POST", "/v1/usb"), ("GET", "/v1/apps"), ("POST", "/v1/apps/start"),
                       ("GET", "/v1/display"), ("POST", "/v1/display"),
                       ("POST", "/v1/apps/stop"), ("POST", "/v1/apps/auto"), ("POST", "/v1/apps/delete"),
                       ("POST", "/v1/apps/msg"), ("GET", "/v1/apps/events"), ("GET", "/v1/fs"), ("PUT", "/v1/fs"),
                       ("DELETE", "/v1/fs"), ("GET", "/v1/fs/list"), ("POST", "/v1/eval"), ("GET", "/v1/ui"),
                       ("GET", "/v1/time"), ("POST", "/v1/time"), ("GET", "/v1/monitor"), ("POST", "/v1/monitor"),
                       ("GET", "/v1/button"), ("GET", "/v1/sd"), ("PUT", "/v1/sd"), ("DELETE", "/v1/sd"),
                       ("GET", "/v1/sd/list"), ("GET", "/v1/ui/preview"), ("PUT", "/v1/ui/preview"),
                       ("DELETE", "/v1/ui/preview")}
        if route not in known and (route not in kernel_only or dev.mode == "rescue"):
            n = int(self.headers.get("Content-Length", "0") or 0)
            if 0 < n <= FILE_MAX:
                self.rfile.read(n)  # 读掉请求体再回，免得连接被重置
            return self._err(404, "not_found", u.path)
        claimed = self._auth()
        if claimed is None:
            return
        if route == ("POST", "/v1/ota"):
            return self._ota(claimed, q)
        if route == ("PUT", "/v1/ui/preview"):
            return self._preview_put(claimed, q)
        if route == ("PUT", "/v1/sd"):
            n = int(self.headers.get("Content-Length", "0") or 0)
            if n > SD_CHUNK_MAX:
                if n <= 4 * SD_CHUNK_MAX:
                    self.rfile.read(n)  # 读掉再回，免得连接被重置
                else:
                    self.close_connection = True
                return self._err(413, "too_large", f"一块最多 {SD_CHUNK_MAX} 字节")
            body = self._body(claimed, SD_CHUNK_MAX)
            if body is None:
                return
            with dev.lock:
                return self._sd(route, q, body)
        body = self._body(claimed, FILE_MAX if route == ("PUT", "/v1/fs") else JSON_MAX)
        if body is None:
            return
        if route == ("PUT", "/v1/fs"):
            return self._fs_put(q, body)
        if route == ("POST", "/v1/hid/timeline"):
            return self._timeline(q, body)
        try:
            js = json.loads(body) if body else {}
        except ValueError:
            return self._err(400, "bad_json", "请求体不是 JSON")
        if route in kernel_only:
            with dev.lock:
                return self._kernel(route, q, js)

        with dev.lock:
            # ---- 界面语言 ----
            if route == ("POST", "/v1/lang"):
                if js.get("lang") not in ("zh", "en"):
                    return self._err(400, "bad_lang", "lang 要是 zh 或 en")
                dev.lang, dev.lang_chosen = js["lang"], True
                dev.log(f"ui_lang: 界面语言 {dev.lang}")
            if route in (("GET", "/v1/lang"), ("POST", "/v1/lang")):
                return self._ok(lang=dev.lang, chosen=dev.lang_chosen, langs=["zh", "en"])
            if route == ("GET", "/v1/status"):
                active = [{"id": k, **v} for k, v in dev.active.items()]
                return self._json(200, {"ok": True, "active": active, "recent": list(dev.recent)})
            if route == ("GET", "/v1/logs"):
                return self._logs(q)
            if route == ("GET", "/v1/crash"):
                if not dev.crash:
                    return self._err(404, "no_crash", "没有崩溃转储")
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(len(dev.crash)))
                self.end_headers()
                self.wfile.write(dev.crash)
                return
            if route == ("DELETE", "/v1/crash"):
                dev.crash = None
                dev.crash_build = None
                return self._ok()
            if route == ("POST", "/v1/ota/confirm"):
                if not dev.pending or dev.mode == "rescue":
                    return self._err(409, "not_pending", "当前不在待确认")
                dev.slots[dev.running]["state"] = "valid"
                dev.pending_deadline = None
                dev.active.pop("OTA_PENDING", None)
                dev.last = {"result": "confirmed", "build": dev.slots[dev.running]["build"], "detail": ""}
                dev.event("OTA_CONFIRMED")
                return self._ok(build=dev.slots[dev.running]["build"])
            if route == ("POST", "/v1/ota/rollback"):
                if dev.mode == "rescue":
                    return self._err(409, "no_fallback", "恢复固件不能回滚")
                if dev.pending:
                    self._ok(target=dev._best_kernel(exclude=dev.running) or "rescue")
                    dev._restart(dev._rollback_boot, "rollback")
                    return
                other = dev._best_kernel(exclude=dev.running)
                if not other:
                    return self._err(409, "no_fallback", "没有另一个有效内核")
                self._ok(target=other)

                def go(lab=other):
                    dev.running = dev.boot_label = lab
                dev._restart(go, "rollback")
                return
            if route == ("POST", "/v1/boot"):
                t = js.get("target")
                if t == "rescue":
                    lab = "rescue"
                elif t == "kernel":
                    lab = dev._best_kernel()
                elif t in ("kernel_a", "kernel_b"):
                    s = dev.slots.get(t)
                    lab = t if s and s["state"] in ("valid", "new", "pending") else None
                else:
                    return self._err(400, "bad_target", "target 只认 rescue / kernel / kernel_a / kernel_b")
                if not lab:
                    return self._err(409, "no_image", f"{t} 没有可引导的镜像")
                self._ok(target=lab)

                def go(lab=lab):
                    dev.running = dev.boot_label = lab
                dev.event("REBOOTING")
                dev._restart(go, "switch")
                return
            if route == ("POST", "/v1/reboot"):
                self._ok()   # 同固件：只回 {"ok":true}
                dev.event("REBOOTING")
                if dev.pending:
                    dev._restart(dev._rollback_boot, "net")  # 待确认时重启 = 回滚
                else:
                    dev._restart(lambda: None, "net")
                return
            if route == ("POST", "/v1/identify"):
                dev.event("IDENTIFY", 5)
                return self._ok()
            if route == ("GET", "/v1/wifi"):
                with dev.lock:
                    nets = [{"ssid": n["ssid"], "last_ok": n["last_ok"], "channel": n["channel"]} for n in dev.wifi_known]
                return self._ok(current=dev.wifi_current, max=3, networks=nets)
            if route == ("POST", "/v1/wifi"):
                ssid, pw = (js.get("ssid"), js.get("pass", "")) if isinstance(js, dict) else (None, "")
                if not isinstance(ssid, str) or not 1 <= len(ssid.encode()) <= 32 or not isinstance(pw, str) \
                        or (pw and not 8 <= len(pw.encode()) <= 64):
                    return self._err(400, "bad_wifi", "ssid 1–32 字节；密码为空或 8–64 字节")
                dev.event("WIFI_SAVED")
                with dev.lock:          # 假设备：马上连上，进表排第一，满了挤掉最久没用的
                    rest = [n for n in dev.wifi_known if n["ssid"] != ssid]
                    dev.wifi_known = ([{"ssid": ssid, "pass": pw, "channel": 6, "last_ok": int(time.time())}] + rest)[:3]
                    dev.wifi_current = ssid
                return self._ok()
            if route == ("POST", "/v1/debug/net_drop"):
                n = js.get("seconds", 20) if isinstance(js, dict) else None   # 同固件：体要是对象，10.0 也算整数
                if not isinstance(n, (int, float)) or isinstance(n, bool) or n != int(n) or not 1 <= n <= 60:
                    return self._err(400, "bad_args", "seconds 要写 1–60 的整数")
                n = int(n)
                if dev.wifi_current is None:
                    return self._err(409, "not_connected", "Wi-Fi 没连上")

                def drop(dev=dev, n=n):        # 同固件：约 300 ms 后断开，n 秒后恢复
                    time.sleep(0.3)
                    dev.online = False
                    time.sleep(n)
                    dev.online = True
                threading.Thread(target=drop, daemon=True).start()
                return self._json(200, {"ok": True, "seconds": n})
            if route == ("POST", "/v1/debug/crash"):
                kind = js.get("kind", "panic") if isinstance(js, dict) else None
                if kind not in ("panic", "int_wdt"):
                    return self._err(400, "bad_args", "kind 要写 panic 或 int_wdt")
                if getattr(dev, "crash_scheduled", False):     # 同固件：一次开机只安排一次
                    return self._err(409, "busy", "已经安排过一次崩溃")
                dev.crash_scheduled = True
                dev.log(f"故障注入：{kind}，约 500 ms 后崩溃", "E")
                bb = dev.blackbox_info() if dev.blackbox is None else {}
                if bb.get("state") == "writing":      # 同固件：E 行 100 ms 内进卡
                    dev.sd_files[bb["file"]] += f"E (1) debug: 故障注入：{kind}，约 500 ms 后崩溃\n".encode()

                def crashed(dev=dev, kind=kind, bb=bb):
                    b = dev.slots[dev.running]["build"] if dev.slots.get(dev.running) else "0" * 16
                    dev.crash = b"\x7fELF" + b"\0" * 60 + f"app_elf_sha256={b}".encode() + os.urandom(64)
                    dev.crash_build = b
                    dev.reset_reason = kind
                    dev.crash_scheduled = False
                    dev.event("CRASH_RECOVERED", -1, kind)
                    if bb.get("state") == "writing":
                        n = int(bb["file"].rsplit("/", 1)[-1][:6]) + 1
                        name = f"{n:06d}-{b[:8]}-{kind}.log"
                        dev.sd_files[f"/stick/logs/{name}"] = f"# stick 黑匣子 {n:06d}\n".encode()

                def later(dev=dev, crashed=crashed):
                    time.sleep(0.5)
                    with dev.lock:
                        dev._restart(crashed, "crash_test")
                threading.Thread(target=later, daemon=True).start()
                return self._json(200, {"ok": True, "kind": kind})
            if route == ("POST", "/v1/wifi/forget"):
                if not isinstance(js, dict):          # 同固件：体要是 JSON 对象
                    return self._err(400, "bad_args", "ssid 要写 1–32 字节的网络名称")
                one = js.get("ssid")
                if one is not None:
                    if not isinstance(one, str) or not 1 <= len(one.encode()) <= 32:
                        return self._err(400, "bad_args", "ssid 要写 1–32 字节的网络名称")
                    with dev.lock:
                        if not any(n["ssid"] == one for n in dev.wifi_known):
                            return self._err(404, "not_found", "没记住这个网络")
                        dev.wifi_known = [n for n in dev.wifi_known if n["ssid"] != one]
                    return self._ok()
                with dev.lock:
                    dev.wifi_known, dev.wifi_current = [], None
                dev.active["PROVISIONING"] = {"value": -1, "detail": f"{dev.id}\t12345678", "since_ms": 0}
                return self._ok()
            if route == ("POST", "/v1/debug/status"):
                return self._status_inject(js if isinstance(js, dict) else {})
            if route == ("GET", "/v1/snap"):
                pv = dev.preview_live()
                px = pv["px"] if pv else _test_pattern()
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(len(px)))
                self.send_header("X-Width", str(SNAP_W))
                self.send_header("X-Height", str(SNAP_H))
                self.send_header("X-Format", "rgb565le")
                self.end_headers()
                self.wfile.write(px)
                return

    # ---- 界面调试：注入一条状态（同固件 net_api.c 的 h_status_inject；假设备只查状态名的写法，不查是否存在） ----
    def _status_inject(self, js: dict) -> None:
        dev = self.dev
        sid, op, val, sec, detail = js.get("id"), js.get("op"), js.get("value"), js.get("seconds"), js.get("detail")
        op = op if isinstance(op, str) else "set"
        num = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool)
        val = int(val) if num(val) else -1
        sec = int(sec) if num(sec) else 10
        detail = detail.encode()[:63].decode("utf-8", "ignore") if isinstance(detail, str) else ""
        if not (isinstance(sid, str) and re.fullmatch(r"[A-Z][A-Z0-9_]*", sid)) or op not in ("set", "clear", "event") \
                or not 1 <= sec <= 120:
            return self._err(400, "bad_args", "id 写状态名（如 PROVISIONING），op 写 set / clear / event，seconds 1–120")
        with dev.lock:
            if op == "event":
                dev.event(sid, val, detail)
            elif op == "clear":
                dev.active.pop(sid, None)
            else:                               # set：到时自动清掉，同一时间只留最近注入的一条
                prev = getattr(dev, "status_injected", None)
                if prev:
                    prev[1].cancel()
                    if prev[0] != sid:
                        dev.active.pop(prev[0], None)
                dev.active[sid] = {"value": val, "detail": detail, "since_ms": dev.uptime_ms()}

                def clear(dev=dev, sid=sid):
                    with dev.lock:
                        dev.active.pop(sid, None)
                        dev.status_injected = None
                t = threading.Timer(sec, clear)
                t.daemon = True
                t.start()
                dev.status_injected = (sid, t)
        return self._ok()

    # ---- 按 BOOT 配对（docs/web.md 第 6 节，开放接口） ----
    def _pair(self, q: dict) -> None:
        dev = self.dev
        if self.command == "POST":
            n = int(self.headers.get("Content-Length", "0") or 0)
            if n > JSON_MAX:
                self.close_connection = True
                return self._err(413, "too_large", "请求体太大")
            try:
                js = json.loads(self.rfile.read(n) or b"{}")
            except ValueError:
                js = None    # 同固件：不是 JSON 也按 name 不对回 bad_args
            name = js.get("name") if isinstance(js, dict) else None
            if (not isinstance(name, str) or not 1 <= len(name.encode("utf-8")) <= PAIR_NAME_MAX
                    or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in name)):
                return self._err(400, "bad_args", f"name 要写 1–{PAIR_NAME_MAX} 字节、不含控制字符")
            with dev.lock:
                if dev.pair_waiting():
                    return self._err(409, "busy", "已有一个配对请求在等")
                dev.pair = {"id": os.urandom(8).hex(), "code": f"{int.from_bytes(os.urandom(2), 'big') % 10000:04d}",
                            "name": name, "until": time.time() + dev.pair_ttl, "state": "waiting"}
                dev.log(f"pair: request from {name}")
                if dev.pair_auto:
                    dev.pair_decide("approved" if dev.pair_auto == "approve" else "denied")
                p = dev.pair
                return self._ok(id=p["id"], code=p["code"], expires_s=int(dev.pair_ttl))
        if len(q.get("id") or "") != 16:
            return self._err(400, "bad_args", "要带 id（POST /v1/pair 给的 16 位十六进制）")
        with dev.lock:
            dev.pair_waiting()
            p = dev.pair
            if not p or q.get("id") != p["id"]:
                return self._err(404, "not_found", "没有这个配对请求（或已作废）")
            if p["state"] == "approved":
                dev.pair = None              # key 只给第一次，之后这个 id 作废
                return self._ok(state="approved", key=dev.key.hex())
            if p["state"] == "waiting":   # 同固件：等待中带剩余秒数（向上取整）
                return self._ok(state="waiting", left_s=max(0, math.ceil(p["until"] - time.time())))
            return self._ok(state=p["state"])

    # ---- 设备网页的静态托管（docs/web.md 第 5 节） ----
    def _www(self, raw_path: str) -> None:
        dev = self.dev
        path = urllib.parse.unquote(raw_path)
        if "PROVISIONING" in dev.active and path in ("/", "/index.html"):
            return self._html(f"<!doctype html><meta charset=utf-8><title>{dev.id} 配网</title><h1>配网</h1>")
        if dev.mode == "kernel":
            rel_path = path.lstrip("/")
            if rel_path == "" or rel_path.endswith("/"):
                rel_path += "index.html"
            ok = ".." not in rel_path.split("/") and "\\" not in rel_path and "//" not in rel_path
            data = dev.files.get(f"/www/{rel_path}.gz") if ok else None
            plain = dev.files.get(f"/www/{rel_path}") if ok and data is None else None
            if plain is not None:   # 同固件：没有 .gz 就原样发（安装包、manifest.json）
                ext = rel_path.rsplit(".", 1)[-1].lower() if "." in rel_path else ""
                self.send_response(200)
                self.send_header("Content-Type", WWW_TYPES.get(ext, "application/octet-stream"))
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Content-Length", str(len(plain)))
                self.end_headers()
                self.wfile.write(plain)
                return
            if data is not None:
                ext = rel_path.rsplit(".", 1)[-1].lower() if "." in rel_path else ""
                base = rel_path.rsplit("/", 1)[-1]
                hashed = bool(WWW_HASHED.search(base))
                ent = ((dev.www_manifest() or {}).get("files") or {}).get(rel_path) or {}
                # 同固件 apps_www.c：ETag = 清单 sha256 的前 16 位；.gz 大小与清单不符（正在推送）就不发
                etag = (f'"{ent["sha256"][:16]}"' if isinstance(ent, dict) and isinstance(ent.get("sha256"), str)
                        and ent.get("gz") == len(data) else None)
                hdrs = {"Cache-Control": "public, max-age=31536000, immutable" if hashed else "no-cache"}
                if etag:
                    hdrs["ETag"] = etag
                if etag and etag in (self.headers.get("If-None-Match") or ""):
                    self.send_response(304)
                    for k, v in hdrs.items():
                        self.send_header(k, v)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Type", WWW_TYPES.get(ext, "application/octet-stream"))
                self.send_header("Content-Encoding", "gzip")
                self.send_header("Content-Length", str(len(data)))
                for k, v in hdrs.items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(data)
                return
        if path in ("/", "/index.html"):
            ver = dev.slots[dev.running]["version"]
            return self._html(f"<!doctype html><meta charset=utf-8><title>{dev.id}</title><h1>{dev.id}</h1>"
                              f"<p>IP 127.0.0.1 · 固件 {ver}</p><p>网页工具未安装：<code>stick www push</code></p>")
        return self._err(404, "not_found", path)

    def _html(self, text: str) -> None:
        b = text.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    # ---- 第 8、9 节 ----
    def _raw(self, data: bytes, headers: Optional[dict] = None) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(len(data)))
        for k, v in (headers or {}).items():
            self.send_header(k, str(v))
        self.end_headers()
        self.wfile.write(data)

    def _preview_put(self, claimed: Optional[str], q: dict) -> None:
        """PUT /v1/ui/preview?seconds=N：先查 seconds 与长度（同设备，不对 400 bad_args），再读体核哈希。"""
        dev = self.dev
        n = int(self.headers.get("Content-Length", "0") or 0)
        err = None
        seconds = 30
        if "seconds" in q:
            v = q["seconds"]
            if not v.isdigit() or not 1 <= int(v) <= PREVIEW_MAX_S:
                err = f"seconds 要是 1–{PREVIEW_MAX_S} 的整数"
            else:
                seconds = int(v)
        if err is None and n != PREVIEW_BYTES:
            err = f"请求体要是 {SNAP_W}×{SNAP_H} RGB565 小端原始像素，{PREVIEW_BYTES} 字节"
        if err is not None:
            if 0 < n <= FILE_MAX:
                self.rfile.read(n)  # 读掉请求体再回，免得连接被重置
            else:
                self.close_connection = True
            return self._err(400, "bad_args", err)
        body = self._body(claimed, PREVIEW_BYTES)
        if body is None:
            return
        with dev.lock:
            dev.preview = {"px": body, "until": time.time() + seconds}
            return self._ok(**dev.preview_state())

    def _fs_put(self, q: dict, body: bytes) -> None:
        dev = self.dev
        p = q.get("path")
        if not check_fs_path(p) or p.endswith("/"):
            return self._err(400, "bad_path", f"路径不合规：{p}")
        with dev.lock:
            if p in dev.dirs:
                return self._err(409, "is_dir", "同名目录已存在")
            if dev.fs_used() - len(dev.files.get(p, b"")) + len(body) > FS_TOTAL:
                return self._err(507, "no_space", "存储区满了")
            dev.mkdirs(p.rsplit("/", 1)[0] or "/")
            dev.files[p] = body
        return self._ok(path=p, size=len(body))

    def _sd(self, route: tuple, q: dict, body: bytes) -> None:
        """/v1/sd*（第 9 节「TF 卡」），持 dev.lock 调用。"""
        dev = self.dev
        method, path = route
        p = q.get("path", "/" if route == ("GET", "/v1/sd/list") else None)
        if not check_sd_path(p):
            return self._err(400, "bad_path", f"路径不合规：{p}")
        why = dev.sd_mount()
        if why:
            return self._err(503, "no_card", why)
        if route in (("PUT", "/v1/sd"), ("DELETE", "/v1/sd")) and p != "/" and not p.endswith("/") \
                and not (p.lower().startswith("/stick/") and len(p) > 7) and q.get("outside") != "1":
            return self._err(403, "outside_stick", "卡上 /stick/ 以外是站长自己的东西：写与删默认只许 /stick/ 下，确实要动别处带 outside=1")
        if dev.sd_io_fail():
            return self._err(500, "io_error", "读写出错，已卸载，下一个请求重挂")
        if p != "/":
            p = p.rstrip("/")

        def num(name: str) -> Optional[int]:
            v = q.get(name)
            if v is None:
                return None
            if not re.fullmatch(r"\d{1,12}", v):
                raise ValueError(name)
            return int(v)

        try:
            offset, length = num("offset"), num("length")
        except ValueError as e:
            return self._err(400, "bad_args", f"{e} 要是非负整数")
        if route == ("GET", "/v1/sd/list"):
            if p in dev.sd_files:
                return self._err(400, "not_dir", "不是目录")
            if p not in dev.sd_dirs:
                return self._err(404, "not_found", p)
            entries = dev.sd_children(p)
            extra = {"truncated": True} if len(entries) > SD_LIST_MAX else {}
            return self._ok(path=p, entries=entries[:SD_LIST_MAX], total=dev.sd_total, used=dev.sd_used(), **extra)
        if route == ("GET", "/v1/sd"):
            if p in dev.sd_dirs:
                return self._err(400, "is_dir", f"{p} 是目录")
            data = dev.sd_files.get(p)
            if data is None:
                return self._err(404, "not_found", p)
            off = offset or 0
            if off > len(data):
                return self._err(416, "bad_offset", f"offset {off} 超过文件大小 {len(data)}")
            n = SD_CHUNK_MAX if length is None else min(length, SD_CHUNK_MAX)
            return self._raw(data[off:off + n], {"X-Size": len(data), "X-Offset": off})
        if route == ("PUT", "/v1/sd"):
            if q["path"] == "/" or q["path"].endswith("/"):
                return self._err(400, "bad_path", "path 要指向文件")
            if p in dev.sd_dirs:
                return self._err(409, "is_dir", "同名目录已存在")
            parent = p.rsplit("/", 1)[0] or "/"
            parts = parent.strip("/").split("/") if parent != "/" else []
            if any("/" + "/".join(parts[:i]) in dev.sd_files for i in range(1, len(parts) + 1)):
                return self._err(409, "bad_parent", "上级目录建不了（路径上有同名文件）")
            if q.get("final", "0") not in ("0", "1"):
                return self._err(400, "bad_args", "final 只能是 0 或 1")
            tmp = p + "~"
            whole = offset is None and "final" not in q
            final = whole or q.get("final") == "1"
            off = offset or 0
            cur = dev.sd_files.get(tmp)
            if off != 0 and off != len(cur or b""):
                return self._json(409, {"ok": False, "error": "bad_offset", "size": len(cur or b""),
                                        "message": f"offset {off} 与临时文件大小 {len(cur or b'')} 不符"})
            new = body if off == 0 else cur + body
            if dev.sd_used() - len(cur or b"") + len(new) > dev.sd_total:
                return self._err(507, "no_space", "卡满了")
            dev.sd_dirs.update("/" + "/".join(parts[:i]) for i in range(1, len(parts) + 1))
            dev.sd_files[tmp] = new
            if final:
                dev.sd_files[p] = dev.sd_files.pop(tmp)
                dev.sd_mtimes[p] = int(time.time())
            return self._ok(path=p, size=len(new), done=final)
        # DELETE
        if p == "/":
            return self._err(400, "bad_path", "不能删根目录")
        if p in dev.sd_files:
            del dev.sd_files[p]
            return self._ok()
        if p not in dev.sd_dirs:
            return self._err(404, "not_found", p)
        if dev.sd_children(p) and q.get("recursive") != "1":
            return self._err(409, "not_empty", "目录不空：加 recursive=1")
        pre = p + "/"
        for f in [f for f in dev.sd_files if f.startswith(pre)]:
            del dev.sd_files[f]
        for x in [x for x in dev.sd_dirs if x == p or x.startswith(pre)]:
            dev.sd_dirs.discard(x)
        return self._ok()

    def _timeline(self, q: dict, body: bytes) -> None:
        dev = self.dev
        if "wait" in q:
            return self._err(400, "bad_args", WAIT_GONE)
        tag = q.get("tag")
        if tag is not None and not TAG_RE.fullmatch(tag):
            return self._err(400, "bad_args", f"tag 要是 1–32 字节 [A-Za-z0-9_.:-]：{tag!r}")
        replace = q.get("replace")
        if replace is not None and replace not in ("1", "keep"):
            return self._err(400, "bad_args", "replace 只认 1（正在变化的手柄片段停在当前值）或 keep（接着跑）")
        with dev.lock:
            dev.hid_tick()
            if not dev.armed:
                return self._err(403, "hid_locked", "网络来源没解锁或租约已到期：先解锁（命令行 stick hid-arm，MCP stick_hid_arm，接口 POST /v1/hid/arm）")
            if not dev.hid_mounted:
                return self._err(503, "not_mounted", "电脑没有枚举这个 HID 设备")
            if not body or len(body) % hidtl.REC_SIZE:
                return self._err(400, "bad_action", f"体长 {len(body)} 不是 {hidtl.REC_SIZE} 的正整数倍")
            recs = hidtl.decode(body)
            bad = hidtl.scan(recs)
            if bad:
                return self._err(400, "bad_action", f"第 {bad[0] + 1} 条记录：{bad[1]}")
            why = hidtl.mode_error(recs, dev.usb_mode)
            if why:
                return self._err(409, "wrong_usb_mode", why)
            free = dev.queue_max - (0 if replace else dev.hid_queue())
            if len(recs) > free:
                return self._err(429, "queue_full", f"队列上限 {dev.queue_max}，剩 {free}，这批占 {len(recs)}")
            if replace:   # 同固件：扔掉排着的（不松开）；不 keep 就把正在变化的手柄片段停在当前值；这一批从现在开始
                dev._hid_flush("replace")
                dev.padsim.replace(dev._now_us(), keep=replace == "keep")
            dev.hid_seq += 1
            seq = dev.hid_seq
            dev.hid_timeline += [{"seq": seq, "record": r.to_dict()} for r in recs]
            dev.hid_sent += sum(hidtl.FRAMES[r.op] for r in recs)
            dev.hid_enqueue(seq, recs, len(recs), tag)
            dev.pad_feed(recs)
        return self._ok(seq=seq, queued=len(recs))

    def _play(self, route: tuple, js: dict) -> None:
        """/v1/hid/play_file*（第 9 节「卡上的时间线与应用素材」），持 dev.lock 调用。"""
        dev = self.dev
        if route == ("GET", "/v1/hid/play_file"):
            return self._ok(**dev.play_status())
        if route == ("POST", "/v1/hid/play_file/stop"):
            dev.play_abort("stop")
            return self._ok()
        # 检查顺序同固件 sd_play_start：path、tag → busy → 闸门 → 枚举 → 卡 → 文件
        p, tag = js.get("path"), js.get("tag")
        if not isinstance(p, str) or (tag is not None and not isinstance(tag, str)):
            return self._err(400, "bad_args", '请求体要写 {"path":"/卡上路径","tag":"可省"}')
        if not check_sd_path(p):
            return self._err(400, "bad_path", f"路径不合规：{p!r}")
        if tag is not None and not TAG_RE.fullmatch(tag):
            return self._err(400, "bad_args", f"tag 要是 1–32 字节 [A-Za-z0-9_.:-]：{tag!r}")
        dev.play_refresh()
        if dev.play["state"] == "playing":
            return self._err(409, "busy", f"正在播 {dev.play['path']}")
        if not dev.armed:
            return self._err(403, "hid_locked", "网络来源没解锁或租约已到期：先解锁（命令行 stick hid-arm，MCP stick_hid_arm，接口 POST /v1/hid/arm）")
        if not dev.hid_mounted:
            return self._err(503, "not_mounted", "电脑没有枚举这个 HID 设备")
        why = dev.sd_mount()
        if why:
            return self._err(503, "no_card", why)
        if dev.sd_io_fail():
            return self._err(500, "io_error", "读写出错，已卸载，下一个请求重挂")
        if p != "/":
            p = p.rstrip("/")
        if p in dev.sd_dirs:
            return self._err(409, "is_dir", f"{p} 是目录")
        data = dev.sd_files.get(p)
        if data is None:
            return self._err(404, "not_found", p)
        recs, bad = hidtl.check_play_file(data)
        if bad:
            return self._err(400, "bad_action", bad)
        why = hidtl.mode_error(recs, dev.usb_mode)
        if why:   # 同固件：开播后第一批入队时才发现，停在 wrong_usb_mode
            dev.play_start(p, tag or "sdplay", [])
            dev.play.update(state="stopped", why="wrong_usb_mode", message=why, records=len(recs))
            return self._ok(records=len(recs), duration_ms=hidtl.play_duration_ms(recs))
        dev.play_start(p, tag or "sdplay", recs)
        return self._ok(records=len(recs), duration_ms=dev.play["duration_ms"])

    def _kernel(self, route: tuple, q: dict, js) -> None:
        dev = self.dev
        method, path = route
        if not isinstance(js, dict):
            return self._err(400, "bad_json", "请求体要是对象")
        # ---- 屏幕设置（规则同固件 ui_display.c）----
        if route == ("POST", "/v1/display"):
            ids = [s["id"] for s in dev.styles]
            if "style" in js and js["style"] not in ids:
                return self._err(400, "bad_display", "style 要是这几个之一：" + "、".join(ids))
            cfg = dict(dev.display)
            for k in ("brightness", "dim_s", "off_s"):
                if k in js:
                    v = js[k]
                    if not isinstance(v, int) or isinstance(v, bool) or v < 0 or v > 86400:
                        return self._err(400, "bad_display", "brightness、dim_s、off_s 要是非负整数")
                    cfg[k] = v
            ok_idle = lambda s: s == 0 or 10 <= s <= 86400  # noqa: E731
            why = ("brightness 要在 10–100" if not 10 <= cfg["brightness"] <= 100 else
                   "dim_s 要是 0（不调暗）或 10–86400" if not ok_idle(cfg["dim_s"]) else
                   "off_s 要是 0（不关）或 10–86400" if not ok_idle(cfg["off_s"]) else
                   "off_s 要大于 dim_s" if cfg["dim_s"] and cfg["off_s"] and cfg["off_s"] <= cfg["dim_s"] else None)
            if why:
                return self._err(400, "bad_display", why)
            dev.display = cfg
            dev.log(f"ui_display: 屏幕设置：亮度 {cfg['brightness']}%，{cfg['dim_s']} 秒调暗，{cfg['off_s']} 秒关")
            if "style" in js and js["style"] != dev.style:
                dev.style = js["style"]
                dev.log(f"ui_theme: 界面风格 {dev.style}")
        if path == "/v1/display":
            return self._ok(dim_pct=20, style=dev.style, styles=[dict(s) for s in dev.styles], **dev.display)
        # ---- HID ----
        if path.startswith("/v1/hid"):
            dev.hid_tick()
        if route == ("GET", "/v1/hid"):
            return self._ok(**dev.hid_state())
        if route == ("POST", "/v1/hid/arm"):
            s = js.get("seconds", 60)
            if not _int(s) or not 1 <= s <= 600:
                return self._err(400, "bad_seconds", "seconds 要写 1–600 的整数")
            dev.armed_until = time.time() + s   # 开始或续期：剩余时间改为新值
            dev.event("HID_ARMED", s)
            return self._ok(armed_left_s=s)
        if route == ("POST", "/v1/hid/disarm"):
            dev.hid_stop("host")
            return self._ok(app_paused=dev.app_paused)
        if route == ("POST", "/v1/hid/lock"):
            dev.hid_lock()
            return self._ok(app_paused=dev.app_paused)
        if route == ("POST", "/v1/hid"):
            if "wait" in js:
                return self._err(400, "bad_args", WAIT_GONE)
            tag = js.get("tag")
            if tag is not None and not (isinstance(tag, str) and TAG_RE.fullmatch(tag)):
                return self._err(400, "bad_args", f"tag 要是 1–32 字节 [A-Za-z0-9_.:-]：{tag!r}")
            if not dev.armed:
                return self._err(403, "hid_locked", "网络来源没解锁或租约已到期：先解锁（命令行 stick hid-arm，MCP stick_hid_arm，接口 POST /v1/hid/arm）")
            if not dev.hid_mounted:
                return self._err(503, "not_mounted", "电脑没有枚举这个 HID 设备")
            acts = js.get("actions")
            if not isinstance(acts, list) or not acts:
                return self._err(400, "bad_action", "actions 要是非空列表")
            cost = 0
            for i, a in enumerate(acts):
                err, n = validate_action(a)
                if err:
                    return self._err(400, "bad_action", f"第 {i + 1} 个动作：{err}")
                cost += n
            if dev.usb_mode == "xinput" and any(set(a) != {"wait"} for a in acts):
                return self._err(409, "wrong_usb_mode",
                                 "USB 模式是 xinput：只有手柄，没有键盘鼠标（切回：stick usb hid，会重启）")
            if cost > QUEUE_MAX or cost > dev.queue_max - dev.hid_queue():
                return self._err(429, "queue_full", f"队列上限 {QUEUE_MAX}，这批占 {cost}")
            try:
                recs = hidtl.from_actions(acts, keyset="full")   # 只用来模拟执行时长与按住状态（设备认全键表）
            except ValueError as e:
                return self._err(400, "bad_action", str(e))
            dev.hid_seq += 1
            for a in acts:
                dev.hid_log.append({"seq": dev.hid_seq, "action": a})
            dev.hid_sent += cost
            dev.hid_enqueue(dev.hid_seq, recs, cost, tag)
            return self._ok(seq=dev.hid_seq, queued=len(acts))
        if path.startswith("/v1/hid/play_file"):
            return self._play(route, js)
        if route == ("POST", "/v1/hid/pad_probe"):   # 同固件 h_pad_probe：假设备没有 USB，只记下「发了」
            ms = js.get("ms")
            if not (isinstance(ms, int) and not isinstance(ms, bool) and 100 <= ms <= 10000):
                return self._err(400, "bad_args", "ms 要写 100–10000 的整数")
            if dev.usb_mode != "xinput":
                return self._err(409, "wrong_usb_mode", "USB 模式不是 xinput：没有手柄（切换：stick usb xinput，会重启）")
            if not dev.armed:
                return self._err(403, "hid_locked", "网络来源没解锁或租约已到期：先解锁（命令行 stick hid-arm，MCP stick_hid_arm，接口 POST /v1/hid/arm）")
            if not dev.hid_mounted:
                return self._err(503, "not_mounted", "电脑没有枚举这个 HID 设备")
            dev.hid_seq += 1
            dev.pad_probe = {"seq": dev.hid_seq, "sent": ms, "ms": ms}   # 假设备当成每毫秒一份
            dev.hid_done = dev.hid_seq
            return self._ok(seq=dev.hid_seq, ms=ms)
        if route == ("POST", "/v1/usb"):
            m = js.get("mode")
            if m not in hidtl.USB_MODES:
                return self._err(400, "bad_mode", "mode 只能是 hid、serial 或 xinput")
            dev.hid_tick()
            if dev.armed or dev.hid_queue() or dev.padsim.busy(dev._now_us()):   # 同固件：HID 正在用时不切
                return self._err(409, "busy", "HID 正在用（已解锁或还有没发完的动作）：先上锁（stick hid-lock）或等发完再切换")
            dev.usb_nvs = m
            self._ok(usb=m)
            dev.event("REBOOTING")
            dev._restart(lambda: None, "usb")
            return
        # ---- 时区 ----
        if route == ("POST", "/v1/time"):
            tz, zone = js.get("tz"), js.get("zone")
            zone = zone if isinstance(zone, str) else ""   # 同固件：zone 不是字符串按空串
            if (not isinstance(tz, str) or not re.fullmatch(r"[A-Za-z0-9<>+\-,.:/]{1,63}", tz)
                    or not re.fullmatch(r"[!-~]{0,63}", zone)):   # 同固件：zone 只许可打印 ASCII、不含空格
                return self._err(400, "bad_tz", "tz 要是 1–63 字节的 POSIX TZ 串，zone ≤ 63 字节")
            dev.tz, dev.zone = tz, zone
            dev.log(f"apps_time: 时区改为 {zone or '-'}（{tz}）")
        if route in (("GET", "/v1/time"), ("POST", "/v1/time")):
            now = int(time.time())
            return self._ok(synced=True, epoch=now, local=time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(now)),
                            tz=dev.tz, zone=dev.zone)
        # ---- 应用 ----
        if route == ("GET", "/v1/apps"):
            return self._ok(**dev.apps_state())
        if route == ("POST", "/v1/apps/start"):
            app_id = js.get("id")
            if not isinstance(app_id, str) or not re.fullmatch(r"[a-z0-9_-]{1,24}", app_id):
                return self._err(400, "bad_id", f"应用编号不合规：{app_id!r}")
            st, r = dev.start_app(app_id)
            return self._json(st, r)
        if route == ("POST", "/v1/apps/stop"):
            dev.stop_app()
            return self._ok()
        if route == ("POST", "/v1/apps/auto"):
            app_id = js.get("id")
            if app_id is None:
                dev.app_auto = None
                return self._ok(auto=None)
            if not isinstance(app_id, str) or not re.fullmatch(r"[a-z0-9-][a-z0-9_-]{0,23}", app_id):
                return self._err(400, "bad_id", "应用编号不合规；_ 开头的不能自启动")
            if f"/apps/{app_id}" not in dev.dirs:
                return self._err(404, "no_app", f"没有应用 {app_id}")
            if dev.manifest(app_id)[1]:
                return self._err(400, "bad_manifest", "manifest.json 不对")
            dev.app_auto = app_id
            return self._ok(auto=app_id)
        if route == ("POST", "/v1/apps/delete"):
            app_id = js.get("id")
            if not isinstance(app_id, str) or not re.fullmatch(r"[a-z0-9_-]{1,24}", app_id):
                return self._err(400, "bad_id", "id 要是 [a-z0-9_-]{1,24}")
            if f"/apps/{app_id}" not in dev.dirs:
                return self._err(404, "no_app", f"没有应用 {app_id}")
            if dev.app_running == app_id:
                dev.stop_app()
            if dev.app_auto == app_id:
                dev.app_auto = None
            dev.rmtree(f"/apps/{app_id}")
            return self._ok()
        if route == ("POST", "/v1/apps/msg"):
            if "data" not in js:
                return self._err(400, "bad_json", "缺少 data")
            if not dev.app_running:
                return self._err(409, "no_app_running", "没有应用在跑")
            if dev.msg_checks and dev.app_state == "error":
                return self._err(409, "app_error", f"应用出错停着，消息没送到：{dev.app_error}（stick_start 重启应用）")
            if dev.msg_checks and dev.app_running != APP_MACRO:
                m, _ = dev.manifest(dev.app_running)
                src = dev.files.get(f"/apps/{dev.app_running}/{(m or {}).get('main', 'main.lua')}", b"")
                if b"on_message" not in src:
                    return self._err(409, "no_handler", f"应用 {dev.app_running} 没注册 app.on_message，收不了消息")
            dev.messages.append(js.get("data"))
            dev.log(f"app:{dev.app_running}: message {json.dumps(js.get('data'), ensure_ascii=False)[:80]}")
            if dev.app_running == APP_MACRO and dev.app_state == "running":
                dev.macro_msg(js.get("data"))
            return self._ok()
        if route == ("GET", "/v1/apps/events"):
            try:
                mx = min(EVENTS_KEEP, int(q.get("max", "0")) or EVENTS_KEEP)
                since = int(q.get("since", "0"))   # 同固件：省略即 0，从环里最早的一条起
            except ValueError:
                return self._err(400, "bad_args", "since / max 要是整数")
            evs = dev.app_events
            first = evs[0]["seq"] if evs else dev.ev_seq
            sel = [e for e in evs if e["seq"] >= since][:mx]
            if sel:
                nxt = sel[-1]["seq"] + 1
            else:
                nxt = min(max(since, first), dev.ev_seq)
            return self._ok(next=nxt, events=sel)
        # ---- 文件 ----
        if path in ("/v1/sd", "/v1/sd/list"):
            return self._sd(route, q, b"")
        if path in ("/v1/fs", "/v1/fs/list"):
            p = q.get("path", "/" if route == ("GET", "/v1/fs/list") else None)
            if not check_fs_path(p):
                return self._err(400, "bad_path", f"路径不合规：{p}")
            if p != "/":
                p = p.rstrip("/")
            if route == ("GET", "/v1/fs"):
                if p in dev.dirs:
                    return self._err(400, "is_dir", "是目录，用 /v1/fs/list")
                if p not in dev.files:
                    return self._err(404, "not_found", p)
                return self._raw(dev.files[p])
            if route == ("GET", "/v1/fs/list"):
                if p in dev.files:
                    return self._err(400, "not_dir", "不是目录")
                if p not in dev.dirs:
                    return self._err(404, "not_found", p)
                return self._ok(path=p, entries=dev.children(p), total=FS_TOTAL, used=dev.fs_used())
            # DELETE
            if p in dev.files:
                del dev.files[p]
                return self._ok()
            if p not in dev.dirs:
                return self._err(404, "not_found", p)
            if p == "/":
                return self._err(400, "bad_path", "不能删根目录")
            if dev.children(p) and q.get("recursive") != "1":
                return self._err(409, "not_empty", "目录不空：加 recursive=1")
            dev.rmtree(p)
            return self._ok()
        if route == ("POST", "/v1/eval"):
            code = js.get("code")
            if not isinstance(code, str):
                return self._err(400, "bad_json", "缺少 code")
            m = _RE_RETURN.match(code)
            if m:
                lit = m.group(1)
                if lit == "nil":
                    return self._ok(result=None, prints=[])
                try:
                    return self._ok(result=json.loads(lit), prints=[])
                except ValueError:
                    pass
            return self._json(200, {"ok": False, "error": "lua_error",
                                    "message": "[fake] 假设备只认 return <JSON 字面量>", "prints": []})
        if route == ("GET", "/v1/button"):
            try:
                since, mx = int(q.get("since", "0")), int(q.get("max", "32"))
            except ValueError:
                return self._err(400, "bad_args", "since / max 要是整数")
            mx = mx if 1 <= mx <= 32 else 32
            last = len(dev.buttons)
            evs = [e for e in dev.buttons[-32:] if e["seq"] > since][-mx:]
            return self._ok(next=last, down=False, press_stop=bool(dev.buttons and dev.buttons[-1]["stop"]),
                            events=[dict(e) for e in evs])
        if route == ("GET", "/v1/monitor"):
            m = dev.monitor
            if m and m["until"] is not None and time.time() >= m["until"]:
                m = dev.monitor = None
            res = {"visible": bool(m) or dev.armed, "owner": m["owner"] if m else None,
                   "status": dict(m["status"]) if m else None,
                   "ttl_s": (max(1, int(m["until"] - time.time() + 0.999)) if m and m["until"] else None)}
            return self._ok(**res)
        if route == ("POST", "/v1/monitor"):
            if not isinstance(js, dict):
                return self._err(400, "bad_json", "请求体要是 JSON 对象")
            limits = {"name": 48, "mode": 12, "source": 24, "title": 48, "line1": 48, "line2": 48}
            st = {k: "" for k in limits}
            st.update(state="running", progress=None)
            ttl, clear = 60, False
            for k, v in js.items():
                if k in limits:
                    if not isinstance(v, str):
                        return self._err(400, "bad_args", f"{k} 要是字符串")
                    if len(v.encode("utf-8")) > limits[k]:
                        return self._err(400, "bad_args", f"{k} 最长 {limits[k]} 字节")
                    st[k] = v
                elif k == "state":
                    if v not in dev.mon_states:
                        return self._err(400, "bad_args", f"state 只能是 {' '.join(dev.mon_states)}")
                    st[k] = v
                elif k == "progress":
                    if v is not None and (isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 <= v <= 100):
                        return self._err(400, "bad_args", "progress 要是 0–100 或 null")
                    st[k] = None if v is None else int(v + 0.5)
                elif k == "ttl_s":
                    if isinstance(v, bool) or not isinstance(v, (int, float)) or not 1 <= v <= 3600:
                        return self._err(400, "bad_args", "ttl_s 要是 1–3600")
                    ttl = int(v)
                elif k == "clear":
                    if not isinstance(v, bool):
                        return self._err(400, "bad_args", "clear 要是 true / false")
                    clear = v
                else:
                    return self._err(400, "bad_args", f"没有字段 {k}")
            dev.monitor = None if clear else {"status": st, "owner": "host", "until": time.time() + ttl}
            return self._ok()
        if route == ("GET", "/v1/ui/preview"):
            return self._ok(**dev.preview_state())
        if route == ("DELETE", "/v1/ui/preview"):
            dev.preview = None
            return self._ok(**dev.preview_state())
        if route == ("GET", "/v1/ui"):
            layer = q.get("layer", "app")
            root = lambda name, y, h, ch: {"type": "box", "x": 0, "y": y, "w": 320, "h": h, "hidden": False,
                                           "children": ch, "layer": name}
            # 同固件：all 是三层各一个根节点（应用区、顶层、系统层），带 layer 字段
            trees = {"app": UI_APP, "top": UI_TOP,
                     "all": [root("app", 24, 148, UI_APP), root("top", 0, 172, UI_TOP), root("sys", 0, 172, [])]}
            if layer not in trees:
                return self._err(400, "bad_layer", "layer 只能是 app / top / all")
            count = lambda ns: sum(1 + count(n.get("children", [])) for n in ns)
            return self._ok(tree=trees[layer], nodes=count(trees[layer]))
        return self._err(404, "not_found", path)

    def _logs(self, q: dict) -> None:
        dev = self.dev
        try:
            mx = min(500, int(q.get("max", "200")))
            since = int(q["since"]) if "since" in q else None
        except ValueError:
            return self._err(400, "bad_args", "since / max 要是整数")
        lines = dev.logs
        first = lines[0][0] if lines else dev.seq
        if since is None:
            sel = lines[-200:][-mx:]
            dropped = 0
        else:
            dropped = max(0, first - since)
            sel = [x for x in lines if x[0] >= since][:mx]
        if sel:
            nxt = sel[-1][0] + 1
        elif since is None:
            nxt = dev.seq
        else:
            nxt = min(max(since, first), dev.seq)
        self._json(200, {"ok": True, "boot": dev.boot_id, "next": nxt, "dropped": dropped,
                         "lines": [{"seq": s, "ms": ms, "text": t} for s, ms, t in sel]})

    def _ota(self, claimed: str, q: dict) -> None:
        dev = self.dev
        slot = q.get("slot", "kernel")
        reboot = q["reboot"] != "0" if "reboot" in q else slot != "rescue"   # 省略：kernel 重启、rescue 不重启
        if slot not in ("kernel", "rescue"):
            return self._err(400, "bad_slot", "slot 只认 kernel / rescue")
        if slot == "rescue" and dev.mode == "rescue":
            return self._err(400, "bad_slot", "恢复固件不能写自己")
        with dev.lock:
            if dev.pending:
                return self._err(409, "pending", "当前内核待确认，先确认或回滚")
            if dev.ota_busy:
                return self._err(409, "busy", "正在写入")
            dev.ota_busy = True
        try:
            data = self._body(claimed, 3 * 1024 * 1024)
            if data is None:
                return
            try:
                desc = app_desc(data)
            except StickError as e:
                dev.event("OTA_FAILED", -1, "bad_image")
                return self._err(400, "bad_image", e.message)
            want = "stick_rescue" if slot == "rescue" else "stick_kernel"
            if desc["project"] != want:
                dev.event("OTA_FAILED", -1, "wrong_project")
                return self._err(400, "wrong_project", f"镜像是 {desc['project']}，这个槽要 {want}")
            if dev.sign_key:   # 真设备收完验签：没签名 → bad_image；另一把密钥签的 → wrong_key
                from .release import key_digest
                try:
                    k = key_digest(data)
                except StickError:
                    dev.event("OTA_FAILED", -1, "bad_image")
                    return self._err(400, "bad_image", "ESP_ERR_OTA_VALIDATE_FAILED")
                if k != dev.sign_key:
                    dev.event("OTA_FAILED", -1, "wrong_key")
                    return self._err(400, "wrong_key",
                                     f"设备认签名密钥 {dev.sign_key[:8]}…，镜像是 {k[:8]}… 签的；换钥要经 USB 重刷")
            with dev.lock:
                if slot == "rescue":
                    label = "rescue"
                    dev.slots["rescue"] = {"project": want, "version": desc["version"],
                                           "build": desc["build"], "state": "valid"}
                else:
                    if dev.running == "rescue":
                        good = dev._best_kernel()
                        label = "kernel_b" if good == "kernel_a" else "kernel_a"
                    else:
                        label = "kernel_b" if dev.running == "kernel_a" else "kernel_a"
                    dev.slots[label] = {"project": want, "version": desc["version"],
                                        "build": desc["build"], "state": "new"}
                    dev.boot_label = label
                dev.last = {"result": "written", "build": desc["build"], "detail": label}
                dev.event("OTA_WRITTEN", -1, desc["build"])
                self._ok(slot=label, version=desc["version"], build=desc["build"], reboot=reboot)
                if reboot:
                    if slot == "rescue":
                        dev._restart(lambda: None, "ota")
                    else:
                        dev._restart(lambda lab=label: dev._boot_new(lab), "ota")
        finally:
            dev.ota_busy = False

    do_GET = do_POST = do_DELETE = do_PUT = lambda self: self._dispatch()


def make_server(dev: FakeDevice, host: str = "127.0.0.1", port: int = 0) -> ThreadingHTTPServer:
    handler = type("Handler", (_Handler,), {"dev": dev})
    srv = ThreadingHTTPServer((host, port), handler)
    srv.daemon_threads = True
    return srv


class FakeServer:
    """测试用：后台线程跑假设备。with FakeServer(key=...) as fs: fs.url"""

    def __init__(self, key: Optional[bytes] = None, **kw):
        self.dev = FakeDevice(key=key, **kw)
        self.srv = make_server(self.dev)
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"
        self.thread = threading.Thread(target=self.srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *a):
        self.srv.shutdown()
        self.srv.server_close()
        self.dev.stop()


def serve(port: int = 8765, key: Optional[bytes] = None, dev_id: str = "stick-fake01",
          behavior: str = "ok", reboot_delay: float = 1.0, confirm_timeout: float = 60.0,
          pair_auto: Optional[str] = None) -> None:
    dev = FakeDevice(key=key, dev_id=dev_id, reboot_delay=reboot_delay, confirm_timeout=confirm_timeout)
    dev.behavior = behavior
    dev.pair_auto = pair_auto   # 单独起的假设备没人按 BOOT：配对直接允许 / 拒绝（调网页用）
    srv = make_server(dev, port=port)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
        dev.stop()


_ = EMPTY_SHA  # 供测试 import
