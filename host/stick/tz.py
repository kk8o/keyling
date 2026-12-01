"""本机时区 → 设备用的 POSIX TZ 串。

设备（newlib）只认 POSIX TZ 串，如 "AEST-10AEDT,M10.1.0,M4.1.0/3"。IANA 时区的 TZif 文件（第 2 版起）
末尾一行就是这个串，带夏令时规则；从 tzdata 包（Windows 没有系统时区库）或系统 zoneinfo 目录读。
"""
from __future__ import annotations

import importlib.resources
import os
import time
import zoneinfo
from typing import Optional

from .client import StickError

TZ_MAX = 63


def _tzif_bytes(zone: str) -> Optional[bytes]:
    if not zone or zone.startswith("/") or ".." in zone.split("/"):
        return None
    try:
        return importlib.resources.files("tzdata.zoneinfo").joinpath(*zone.split("/")).read_bytes()
    except (ModuleNotFoundError, FileNotFoundError, IsADirectoryError, NotADirectoryError, OSError):
        pass
    for root in zoneinfo.TZPATH:
        p = os.path.join(root, *zone.split("/"))
        if os.path.isfile(p):
            with open(p, "rb") as f:
                return f.read()
    return None


def posix_of(zone: str) -> str:
    """IANA 名 → POSIX TZ 串；不认识或文件没有尾串时抛 bad_zone。"""
    b = _tzif_bytes(zone)
    if not b or not b.startswith(b"TZif"):
        raise StickError("bad_zone", f"不认识的时区：{zone!r}（要 IANA 名，如 Asia/Shanghai、Australia/Sydney）")
    tail = b.rstrip(b"\n").rsplit(b"\n", 1)
    s = tail[-1].decode("ascii", "replace") if len(tail) == 2 else ""
    if not s or len(s) > TZ_MAX or b"\n" in tail[-1]:
        raise StickError("bad_zone", f"{zone} 的时区文件没有 POSIX 规则串")
    return s


def _fixed_offset() -> str:
    """拿不到 IANA 名时用当前的 UTC 偏移（不带夏令时规则）。POSIX 的符号与常说的相反：UTC+11 写成 -11。"""
    off = time.localtime().tm_gmtoff or 0
    sign = "-" if off >= 0 else "+"
    a = abs(off)
    h, m = a // 3600, a % 3600 // 60
    hm = f"{h:02d}" + (f"{m:02d}" if m else "")
    return f"<{'+' if off >= 0 else '-'}{hm}>{sign}{h}" + (f":{m:02d}" if m else "")


def host_zone() -> tuple[str, str]:
    """本机时区：(IANA 名, POSIX 串)。拿不到名字时返回 ("", 固定偏移)。"""
    try:
        import tzlocal
        name = tzlocal.get_localzone_name()
    except Exception:  # tzlocal 在少数系统上认不出，退回固定偏移
        name = None
    if name:
        try:
            return name, posix_of(name)
        except StickError:
            pass
    return "", _fixed_offset()
