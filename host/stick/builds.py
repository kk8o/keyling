"""构建与归档：out/builds/<project>/<build>/，latest.json 指向最近一次。

build 号 = ELF 文件 SHA-256 前 16 位十六进制 = 镜像里 esp_app_desc_t.app_elf_sha256 前 8 字节。
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import struct
import time
from pathlib import Path
from typing import Optional, Union

from .client import StickError
from .paths import ROOT, builds_dir, rel

# target → (项目目录, project_name, 写入的分区)
TARGETS = {
    "kernel": ("firmware/kernel", "stick_kernel", "kernel_a"),
    "rescue": ("firmware/rescue", "stick_rescue", "rescue"),
}
PROJECT_TARGET = {v[1]: k for k, v in TARGETS.items()}

NO_KEY_HINT = ("没有固件签名密钥 secrets/signing_key.pem：先跑 stick keygen 生成一把（只生成一次；"
               "设备只认这把钥签的固件，丢了只能 USB 重刷恢复固件）")


def signing_key_path() -> Path:
    """firmware/common.defaults 的 CONFIG_SECURE_BOOT_SIGNING_KEY 指向这里。"""
    return ROOT / "secrets" / "signing_key.pem"


def keygen(path: Optional[Path] = None) -> dict:
    """生成固件签名密钥（RSA-3072，PEM），与 espsecure generate_signing_key --version 2 --scheme rsa3072 等价。
    已有就拒绝：换钥后设备不再接受经 Wi-Fi 的更新，只能 USB 重刷恢复固件。"""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    p = Path(path) if path else signing_key_path()
    if p.exists():
        raise StickError("key_exists", f"{rel(p)} 已经存在，不覆盖（换钥后设备只认 USB 重刷）；真要换就先自己挪走它")
    key = rsa.generate_private_key(public_exponent=65537, key_size=3072)
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL,
                            serialization.NoEncryption())
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(pem)
    return {"ok": True, "path": rel(p), "bits": 3072}


APP_DESC_OFFSET = 0x20  # esp_image_header_t(24) + esp_image_segment_header_t(8)
APP_DESC_MAGIC = 0xABCD5432


def _cstr(b: bytes) -> str:
    return b.split(b"\0", 1)[0].decode("utf-8", "replace")


def app_desc(image: Union[bytes, str, Path]) -> dict:
    """读镜像里的 esp_app_desc_t：project、version、build、idf、date、time。"""
    if isinstance(image, (str, Path)):
        with open(image, "rb") as f:
            data = f.read(APP_DESC_OFFSET + 256)
    else:
        data = image[:APP_DESC_OFFSET + 256]
    if len(data) < APP_DESC_OFFSET + 176 or data[0] != 0xE9:
        raise StickError("bad_image", "不是 ESP 应用镜像（头字节不是 0xE9）")
    d = data[APP_DESC_OFFSET:]
    magic = struct.unpack_from("<I", d, 0)[0]
    if magic != APP_DESC_MAGIC:
        raise StickError("bad_image", f"应用描述魔数不对：0x{magic:08X}")
    return {
        "version": _cstr(d[16:48]),
        "project": _cstr(d[48:80]),
        "time": _cstr(d[80:96]),
        "date": _cstr(d[96:112]),
        "idf": _cstr(d[112:144]),
        "build": d[144:152].hex(),
    }


def _parse_size(s: str) -> int:
    s = s.strip()
    m = re.fullmatch(r"(0x[0-9a-fA-F]+|\d+)([kKmM]?)", s)
    if not m:
        raise ValueError(s)
    n = int(m.group(1), 0)
    return n * {"": 1, "k": 1024, "m": 1024 * 1024}[m.group(2).lower()]


def partition_sizes(csv: Optional[Path] = None) -> dict[str, int]:
    out = {}
    for line in (csv or ROOT / "partitions.csv").read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        cols = [c.strip() for c in line.split(",")]
        if len(cols) >= 5 and cols[4]:
            out[cols[0]] = _parse_size(cols[4])
    return out


def file_sha16(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()[:16]


def target_of(name: str) -> tuple[str, str, str]:
    if name not in TARGETS:
        raise StickError("bad_target", f"只认 {', '.join(TARGETS)}")
    return TARGETS[name]


def archive(target: str, project_dir: Optional[Path] = None) -> dict:
    """把 <项目>/build 的产物收进 out/builds/<project>/<build>/，写 latest.json。"""
    pdir, project, part = target_of(target)
    pdir = Path(project_dir) if project_dir else ROOT / pdir
    bdir = pdir / "build"
    desc_file = bdir / "project_description.json"
    if not desc_file.exists():
        raise StickError("no_build", f"{rel(bdir)} 里没有 project_description.json：先构建")
    pd = json.loads(desc_file.read_text(encoding="utf-8"))
    bin_path = bdir / pd["app_bin"]
    elf_path = bdir / pd["app_elf"]
    desc = app_desc(bin_path)
    if desc["project"] != project:
        raise StickError("wrong_project", f"{rel(bin_path)} 是 {desc['project']}，不是 {project}")
    elf16 = file_sha16(elf_path)
    build = desc["build"]
    dest = builds_dir() / project / build
    dest.mkdir(parents=True, exist_ok=True)
    shutil.copy2(bin_path, dest / bin_path.name)
    shutil.copy2(elf_path, dest / elf_path.name)
    for src, name in ((pdir / "sdkconfig", "sdkconfig"),
                      (bdir / "partition_table" / "partition-table.bin", "partition-table.bin"),
                      (bdir / "bootloader" / "bootloader.bin", "bootloader.bin"),
                      (bdir / "flash_args", "flash_args"),
                      (ROOT / "partitions.csv", "partitions.csv")):
        if src.exists():
            shutil.copy2(src, dest / name)
    size = bin_path.stat().st_size
    psize = partition_sizes().get(part, 0)
    rec = {
        "ok": True,
        "target": target,
        "project": project,
        "version": desc["version"],
        "build": build,
        "elf_sha_match": elf16 == build,
        "idf": desc["idf"],
        "built": f"{desc['date']} {desc['time']}",
        "archived": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "size": size,
        "partition": part,
        "partition_size": psize,
        "free_pct": round(100 * (psize - size) / psize, 1) if psize else None,
        "dir": rel(dest),
        "bin": rel(dest / bin_path.name),
        "elf": rel(dest / elf_path.name),
    }
    (dest / "build.json").write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
    (builds_dir() / project / "latest.json").write_text(json.dumps(rec, ensure_ascii=False, indent=2),
                                                         encoding="utf-8")
    return rec


def build(target: str) -> dict:
    from .idfenv import run_idf

    pdir, _, _ = target_of(target)
    if not signing_key_path().is_file():
        raise StickError("no_signing_key", NO_KEY_HINT)
    t0 = time.time()
    r = run_idf(pdir, ["build"])
    if not r["ok"]:
        raise StickError("build_failed", f"构建失败，日志：{r['log']}", data={"log": r["log"], "tail": r["tail"]})
    rec = archive(target)
    rec["seconds"] = round(time.time() - t0, 1)
    rec["log"] = r["log"]
    return rec


def latest(target: str) -> dict:
    _, project, _ = target_of(target)
    p = builds_dir() / project / "latest.json"
    if not p.exists():
        raise StickError("no_build", f"还没有 {target} 的构建：先 stick build {target}")
    return json.loads(p.read_text(encoding="utf-8"))


def find(build_id: str, project: Optional[str] = None) -> Optional[dict]:
    root = builds_dir()
    projects = [project] if project else [p.name for p in root.iterdir() if p.is_dir()] if root.exists() else []
    for proj in projects:
        f = root / proj / build_id / "build.json"
        if f.exists():
            return json.loads(f.read_text(encoding="utf-8"))
    return None


def all_builds() -> list[dict]:
    root = builds_dir()
    out = []
    if root.exists():
        for f in root.glob("*/*/build.json"):
            out.append(json.loads(f.read_text(encoding="utf-8")))
    return out


def abs_path(p: str) -> Path:
    q = Path(p)
    return q if q.is_absolute() else ROOT / q
