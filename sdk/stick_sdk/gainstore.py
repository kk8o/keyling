"""增益持久化（docs/sdk.md 第 10.3 节）。

增益（屏幕像素 / HID 计数，按每帧计数分档，pointing.GainModel）是本机鼠标设置与显示器的属性，与是哪一台设备无关。
所以按「显示器布局 + 鼠标设置」的签名记在一个 JSON 文件里，跨会话、跨 MCP 调用复用。

文件 <目录>/gain.json：
    {"version": 1, "entries": {key: {"sig": 签名, "gain": GainModel.to_dict(), "updated": ISO 时间, "updates": 累计次数}}}
读坏文件不抛（返回 None / 空表并记日志）；写是先写同目录临时文件再 os.replace（原子替换）。
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path
from typing import Optional

from .pointing import GainModel
from .screen import Screen

log = logging.getLogger(__name__)

__all__ = ["HOME_ENV", "VERSION", "path", "signature", "key_of", "load", "save", "entries", "reset"]

HOME_ENV = "STICK_SDK_HOME"
VERSION = 1
FILE_NAME = "gain.json"

SPI_GETMOUSE = 0x0003
SPI_GETMOUSESPEED = 0x0070

REPLACE_TRIES = 5          # Windows 上目标文件正被别的进程读时 os.replace 会失败，稍等重试
REPLACE_WAIT_S = 0.05


# ---- 位置 ----

def _home() -> Path:
    v = os.environ.get(HOME_ENV)
    if v:
        return Path(v)
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA")
        if base:
            return Path(base) / "stick-sdk"
        return Path.home() / "AppData" / "Local" / "stick-sdk"
    return Path.home() / ".local" / "share" / "stick-sdk"


def path() -> Path:
    """<目录>/gain.json；目录按 STICK_SDK_HOME，默认 Windows %LOCALAPPDATA%\\stick-sdk，别处 ~/.local/share/stick-sdk。"""
    return _home() / FILE_NAME


# ---- 签名 ----

def _mouse() -> Optional[dict]:
    """本机鼠标设置：{"speed": 1–20, "accel": [阈值1, 阈值2, 加速开关]}；非 Windows 或调用失败返回 None。"""
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        from ctypes import wintypes as wt

        u32 = ctypes.WinDLL("user32", use_last_error=True)   # 独立实例，不改别处 windll 的声明
        f = u32.SystemParametersInfoW
        f.restype = wt.BOOL
        f.argtypes = [wt.UINT, wt.UINT, ctypes.c_void_p, wt.UINT]
        speed = ctypes.c_int(0)
        if not f(SPI_GETMOUSESPEED, 0, ctypes.byref(speed), 0):
            raise OSError(ctypes.get_last_error(), "SPI_GETMOUSESPEED 失败")
        acc = (ctypes.c_int * 3)()
        if not f(SPI_GETMOUSE, 0, acc, 0):
            raise OSError(ctypes.get_last_error(), "SPI_GETMOUSE 失败")
        return {"speed": int(speed.value), "accel": [int(acc[0]), int(acc[1]), int(acc[2])]}
    except Exception as e:
        log.warning("读鼠标设置失败（签名里 mouse 记为 null）：%s", e)
        return None


def signature(screen: Screen) -> dict:
    """{"displays": [[l,t,r,b,primary],...], "mouse": {"speed", "accel"} | None}。
    显示器取 screen.displays() 的物理像素矩形，按 (left, top) 排序，使枚举顺序不影响签名。"""
    ds = sorted(([d.rect.left, d.rect.top, d.rect.right, d.rect.bottom, bool(d.primary)]
                 for d in screen.displays()), key=lambda v: (v[0], v[1], v[2], v[3]))
    return {"displays": ds, "mouse": _mouse()}


def key_of(sig: dict) -> str:
    """sha1(json.dumps(sig, sort_keys=True)) 的前 12 位十六进制。"""
    return hashlib.sha1(json.dumps(sig, sort_keys=True).encode("utf-8")).hexdigest()[:12]


# ---- 文件读写 ----

def _read() -> Optional[dict]:
    """读整个文件：不存在返回 {"version":1,"entries":{}}；坏文件、版本不对返回 None（记日志）。"""
    p = path()
    try:
        text = p.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {"version": VERSION, "entries": {}}
    except OSError as e:
        log.warning("读增益存档失败 %s：%s", p, e)
        return None
    try:
        doc = json.loads(text)
    except ValueError as e:
        log.warning("增益存档不是合法 JSON %s：%s", p, e)
        return None
    if not isinstance(doc, dict) or doc.get("version") != VERSION or not isinstance(doc.get("entries"), dict):
        log.warning("增益存档版本或格式不对 %s（version=%r）", p,
                    doc.get("version") if isinstance(doc, dict) else None)
        return None
    return doc


def _write(doc: dict) -> None:
    """原子写：同目录临时文件 → os.replace。"""
    p = path()
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".gain-", suffix=".tmp", dir=str(p.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            json.dump(doc, f, ensure_ascii=False, indent=1, sort_keys=True)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        for k in range(REPLACE_TRIES):
            try:
                os.replace(tmp, p)
                return
            except PermissionError:
                if k == REPLACE_TRIES - 1:
                    raise
                time.sleep(REPLACE_WAIT_S)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _parse_time(s) -> float:
    try:
        return datetime.fromisoformat(str(s)).timestamp()
    except (TypeError, ValueError):
        return float("-inf")


# ---- 公开接口 ----

def load(sig: dict) -> Optional[GainModel]:
    """按签名取增益。没有、文件坏、版本不对、档数与当前 GainModel 对不上都返回 None（只记日志，不抛）。"""
    doc = _read()
    if doc is None:
        return None
    key = key_of(sig)
    e = doc["entries"].get(key)
    if e is None:
        return None
    try:
        m = GainModel.from_dict(e["gain"])
    except Exception as ex:
        log.warning("增益存档条目 %s 读不出来（忽略）：%s", key, ex)
        return None
    default = GainModel()
    if tuple(m.bounds) != tuple(default.bounds):
        log.warning("增益存档条目 %s 的分档 %s 与当前 %s 对不上（忽略）", key, list(m.bounds), list(default.bounds))
        return None
    return m


def save(sig: dict, model: GainModel) -> None:
    """写入（或更新）这个签名的条目：updates 累加、updated = 当前时间。原文件坏了就丢掉旧内容重写（记日志）。
    写失败抛 OSError（会话里只记日志）。"""
    doc = _read()
    if doc is None:
        log.warning("增益存档坏了，重写 %s", path())
        doc = {"version": VERSION, "entries": {}}
    key = key_of(sig)
    old = doc["entries"].get(key)
    n = 0
    if isinstance(old, dict):
        try:
            n = int(old.get("updates") or 0)
        except (TypeError, ValueError):
            n = 0
    doc["entries"][key] = {"sig": sig, "gain": model.to_dict(), "updated": _now(), "updates": n + 1}
    _write(doc)


def entries() -> list[dict]:
    """全部条目（每条带 "key"），按 updated 新到旧。文件坏返回 []。"""
    doc = _read()
    if doc is None:
        return []
    out = [{"key": k, **v} for k, v in doc["entries"].items() if isinstance(v, dict)]
    out.sort(key=lambda e: _parse_time(e.get("updated")), reverse=True)
    return out


def reset(key: Optional[str] = None) -> int:
    """删一条（key）或全部（key=None），返回删了几条。文件不存在或坏了：全部删除时删掉文件并按 0 条计。"""
    p = path()
    doc = _read()
    if doc is None:
        if key is None and p.exists():
            p.unlink()
        return 0
    if key is None:
        n = len(doc["entries"])
        if p.exists():
            doc["entries"] = {}
            _write(doc)
        return n
    if key not in doc["entries"]:
        return 0
    del doc["entries"][key]
    _write(doc)
    return 1
