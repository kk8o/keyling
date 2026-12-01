"""调 ESP-IDF：tools/idf.ps1（构建、烧录）与 eim run（esp-coredump 等）。"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from typing import Optional

from .paths import ROOT


def _decode(b: bytes) -> str:
    for enc in ("utf-8", "mbcs" if sys.platform == "win32" else "latin-1"):
        try:
            return b.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return b.decode("utf-8", "replace")


def run_idf(project: str, args: list[str], timeout: float = 1800) -> dict:
    """powershell -File tools/idf.ps1 <project> <args...>，以 RESULT 行判断成败。"""
    if " " in str(ROOT):   # eim run 把整条命令当一个字符串再切分，路径里的空格会把它拆断（报「Version … not installed」）
        from .client import StickError
        raise StickError("path_has_space", f"仓库路径 {ROOT} 含空格，ESP-IDF 的 eim run 处理不了；"
                         "把仓库放到不含空格的目录，如 C:\\Projects\\keyling")
    cmd = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
           str(ROOT / "tools" / "idf.ps1"), project, *args]
    p = subprocess.run(cmd, cwd=ROOT, capture_output=True, timeout=timeout)
    out = _decode(p.stdout) + _decode(p.stderr)
    m = re.search(r"^LOG: (.+)$", out, re.M)
    ok = bool(re.search(r"^RESULT: OK", out, re.M))
    return {"ok": ok, "log": m.group(1).strip() if m else None, "tail": out.strip().splitlines()[-30:]}


def _registry_path() -> str:
    if sys.platform != "win32":
        return os.environ.get("PATH", "")
    import winreg

    parts = []
    for root, sub in ((winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
                      (winreg.HKEY_CURRENT_USER, r"Environment")):
        try:
            with winreg.OpenKey(root, sub) as k:
                v, _ = winreg.QueryValueEx(k, "Path")
                parts.append(os.path.expandvars(v))
        except OSError:
            pass
    return ";".join(parts) or os.environ.get("PATH", "")


def eim_env() -> dict:
    env = dict(os.environ)
    env["PATH"] = _registry_path() + os.pathsep + env.get("PATH", "")
    for v in ("MSYSTEM", "MSYSTEM_PREFIX", "MINGW_PREFIX"):
        env.pop(v, None)
    return env


def run_eim(command: str, timeout: float = 300, cwd: Optional[str] = None) -> dict:
    """eim run "<command>"。eim 的退出码不可信，调用方自己看输出。"""
    env = eim_env()
    exe = shutil.which("eim", path=env["PATH"]) or "eim"
    p = subprocess.run([exe, "run", command], cwd=cwd or ROOT, env=env, capture_output=True, timeout=timeout)
    return {"rc": p.returncode, "output": _decode(p.stdout) + _decode(p.stderr)}
