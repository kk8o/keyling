"""发布包（docs/web-flash.md）：把归档的恢复固件与内核，连同引导程序、分区表、otadata、存储区镜像，
打成浏览器可刷的一组文件：release.json（官网在线安装页按它下载、核对、写入）与兼容 ESP Web Tools 的 manifest。只在仓库里用，不碰设备。

产物（默认 out/release/firmware/，不进 git；官网构建时拷进站点的 /firmware/）：
  <版本>-<内容哈希前 8 位>/   bootloader.bin partition-table.bin otadata.bin rescue.bin kernel.bin [storage.bin]
                             manifest-full.json manifest-update.json release.json NOTICE.txt
  latest/                    三个 json 的副本，镜像路径指回上面的版本目录（发版只换这三个小文件）

版本目录按内容取名，内容变了目录名就变，所以服务器上可以长缓存；latest/ 不缓存。
"""
from __future__ import annotations

import binascii
import hashlib
import json
import shutil
import struct
import tempfile
import time
from pathlib import Path
from typing import Optional

from . import builds, macro as mac
from .client import StickError
from .paths import ROOT, out_dir, rel

NAME = "键灵 Keyling"
CHIP_FAMILY = "ESP32-S3"
BOOTLOADER_OFFSET = 0x0          # ESP32-S3 的二级引导程序在 Flash 开头
PARTITION_TABLE_OFFSET = 0x8000  # CONFIG_PARTITION_TABLE_OFFSET 的默认值
SECTOR = 0x1000
OTA_IMG_VALID = 0x2              # esp_ota_img_states_t：已确认，引导程序不走「待确认 → 回滚」
SIG_BLOCK = 4096                 # 签名块占镜像末尾一个扇区（Secure Boot V2 格式，本项目只验签、不烧 eFuse）
SIG_MAGIC = b"\xE7\x02"
SIG_KEY = slice(36, 36 + 384 + 4 + 384 + 4)   # 公钥：模数、指数、预计算的 R 与 M'；它的 SHA-256 就是设备认的密钥摘要
# 官方签名密钥的公钥摘要（keyling.dev 发布包 release.json 的 key_digest，公开信息）：报错时认出「设备在跑官方固件」
OFFICIAL_KEY_DIGEST = "14a007743c0df020c746675c09c758270d12b1dc94253a3920ec9c78206e9427"
FS_BLOCK = 4096
FS_NAME_MAX = 64                 # CONFIG_LITTLEFS_OBJ_NAME_LEN
FONT_SRC = "fonts/cjk.ttf"       # out/ 下；设备上是 /fs/fonts/cjk.ttf
WWW_DIST = "web/dist"
APPS_DIR = "apps"
MACROS_DIR = "examples/macros"
NOTICE = """键灵 Keyling 固件发布包
https://keyling.dev  ·  https://github.com/kk8o/keyling

固件（bootloader.bin、rescue.bin、kernel.bin）按 MIT 许可证发布，其中用到的第三方组件见仓库的 THIRD_PARTY.md。
存储区镜像 storage.bin 里的 /fonts/cjk.ttf 是 Noto Sans SC 的子集，按 SIL Open Font License 1.1 发布：
https://openfontlicense.org
"""


# ---- 分区表 ----
def partition_table(csv: Optional[Path] = None) -> dict[str, dict]:
    """partitions.csv → {名字: {type, subtype, offset, size}}（本项目的分区表每行都写明偏移）。"""
    out: dict[str, dict] = {}
    for line in Path(csv or ROOT / "partitions.csv").read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        cols = [c.strip() for c in line.split(",")]
        if len(cols) < 5 or not cols[3] or not cols[4]:
            raise StickError("bad_partitions", f"分区表这一行没写全偏移与大小：{line}")
        out[cols[0]] = {"type": cols[1], "subtype": cols[2], "offset": int(cols[3], 0),
                        "size": builds._parse_size(cols[4])}
    return out


# ---- otadata ----
def otadata_image(slot: int = 0, size: int = 2 * SECTOR) -> bytes:
    """指向 ota_<slot>、状态「已确认」的 otadata 分区镜像。

    分区是两个扇区，各放一份 esp_ota_select_entry_t（32 字节：ota_seq、seq_label[20]、ota_state、crc）；
    引导程序取 crc 对且序号最大的一份，槽 = (ota_seq - 1) % OTA 槽数。crc 只算 ota_seq 四个字节，
    算法同 ESP-IDF 的 otatool.py（等于引导程序里的 esp_rom_crc32_le(UINT32_MAX, …)）。第二份留空（全 0xFF = 无效）。
    """
    if slot < 0 or size < 2 * SECTOR:
        raise ValueError("slot / size")
    seq = struct.pack("<I", slot + 1)
    crc = binascii.crc32(seq, 0xFFFFFFFF) & 0xFFFFFFFF
    entry = seq + b"\xFF" * 20 + struct.pack("<II", OTA_IMG_VALID, crc)
    return entry + b"\xFF" * (size - len(entry))


# ---- 镜像检查 ----
def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def key_digest(image: bytes) -> str:
    """签名镜像末尾签名块里公钥的 SHA-256（设备验签时认的就是它）。没签名就报错。"""
    blk = image[-SIG_BLOCK:]
    if len(image) < 2 * SIG_BLOCK or len(image) % SIG_BLOCK or blk[:2] != SIG_MAGIC:
        raise StickError("unsigned_image", "镜像末尾没有签名块：发布包只收 stick build 签过名的固件")
    return sha256(blk[SIG_KEY])


def pick_build(target: str, build_id: Optional[str] = None) -> dict:
    """归档里的一次构建：不给构建号用最近一次；给了按前缀找，必须唯一。"""
    _, project, _ = builds.target_of(target)
    if not build_id:
        return builds.latest(target)
    hits = [b for b in builds.all_builds() if b.get("project") == project and b.get("build", "").startswith(build_id)]
    if not hits:
        raise StickError("no_build", f"out/builds/{project}/ 里没有构建号以 {build_id} 开头的归档")
    if len(hits) > 1:
        raise StickError("ambiguous", f"构建号前缀 {build_id} 对上了 {len(hits)} 个：{', '.join(b['build'] for b in hits)}")
    return hits[0]


def _read_app(rec: dict, project: str, part: dict) -> bytes:
    data = builds.abs_path(rec["bin"]).read_bytes()
    desc = builds.app_desc(data)
    if desc["project"] != project or desc["build"] != rec["build"]:
        raise StickError("wrong_project", f"{rec['bin']} 里是 {desc['project']} {desc['build']}，与归档记录不符")
    if len(data) > part["size"]:
        raise StickError("too_large", f"{rec['bin']} {len(data)} 字节，超过分区的 {part['size']} 字节")
    return data


# ---- 存储区镜像 ----
def storage_tree(stage: Path, root: Optional[Path] = None) -> dict:
    """把出厂内容摆进 stage/（= 设备上的 /fs）：完整字库、设备网页、仓库里的应用、示例宏。返回清单。"""
    root = Path(root) if root else ROOT
    from .ops import FILE_MAX, _local_files
    from .webops import read_www_manifest

    files: list[str] = []

    def put(src: Path, dst: str) -> None:
        if src.stat().st_size > FILE_MAX:
            raise StickError("too_large", f"{rel(src)} 超过单文件上限 {FILE_MAX} 字节")
        if any(len(p.encode("utf-8")) > FS_NAME_MAX - 1 for p in dst.split("/")):
            raise StickError("bad_path", f"{dst} 里有超过 {FS_NAME_MAX - 1} 字节的文件名")
        to = stage / dst
        to.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, to)
        files.append(dst)

    font = root / "out" / FONT_SRC
    if not font.is_file():
        raise StickError("not_found", f"缺 out/{FONT_SRC}：先 uv run --with fonttools python tools/gen_appfont.py")
    put(font, FONT_SRC)

    dist = root / WWW_DIST
    m, _ = read_www_manifest(dist)                      # 没构建过会报「先 stick www build」
    for p in sorted(m["files"]):
        stored = p if (m["files"][p] or {}).get("plain") else f"{p}.gz"
        put(dist / stored, f"www/{stored}")
    put(dist / "manifest.json", "www/manifest.json")

    apps = []
    for d in sorted((root / APPS_DIR).iterdir()) if (root / APPS_DIR).is_dir() else []:
        if (d / "manifest.json").is_file():
            apps.append(d.name)
            for f in _local_files(d):
                put(d / f, f"apps/{d.name}/{f}")

    macros = []
    for f in sorted((root / MACROS_DIR).glob("*.json")) if (root / MACROS_DIR).is_dir() else []:
        name = f.stem
        why = mac.check_name(name) or next(iter(mac.validate(json.loads(f.read_text(encoding="utf-8")))), None)
        if why:
            raise StickError("bad_macro", f"{rel(f)} 不合规：{why}")
        put(f, mac.remote_path(name, "fs").lstrip("/"))
        macros.append(name)

    return {"files": files, "www": m.get("version"), "apps": apps, "macros": macros}


def _lfs():
    """littlefs-python。文件名按 UTF-8 存（库默认 ASCII；设备上的 C 字符串就是 UTF-8 字节，中文宏名要这样才对得上）。"""
    try:
        import littlefs
        import littlefs.lfs as raw
    except ImportError as e:
        raise StickError("no_littlefs", "缺 littlefs-python：在仓库里 uv sync --project host（它在开发依赖里）") from e
    raw.FILENAME_ENCODING = "utf-8"
    return littlefs.LittleFS


def storage_image(dest: Path, size: int, root: Optional[Path] = None) -> dict:
    """生成存储区（littlefs）镜像：参数与 esp_littlefs 组件自己造镜像时一致（块 4096、文件名上限 64），
    做法同 `python -m littlefs create --compact --no-pad`：先按整个分区造一遍，再按用到的块数重排到开头、
    把文件系统长回分区大小，只留用到的块（没用到的块在擦除过的 Flash 上本来就是 0xFF）。造完挂载读回逐个核对。"""
    if size % FS_BLOCK:
        raise StickError("bad_partitions", "存储区大小不是 4096 的整数倍")
    LittleFS = _lfs()
    blocks = size // FS_BLOCK
    with tempfile.TemporaryDirectory(prefix="stick-fs-") as tmp:
        stage = Path(tmp)
        info = storage_tree(stage, root)

        def fill(fs) -> None:
            for f in info["files"]:
                if "/" in f:
                    fs.makedirs(f.rsplit("/", 1)[0], exist_ok=True)
                with fs.open(f, "wb") as h:
                    h.write((stage / f).read_bytes())

        try:
            full = LittleFS(block_size=FS_BLOCK, block_count=blocks, name_max=FS_NAME_MAX)
            fill(full)
            compact = LittleFS(block_size=FS_BLOCK, block_count=full.used_block_count, name_max=FS_NAME_MAX)
            fill(compact)
            compact.fs_grow(blocks)
            data = bytes(compact.context.buffer)
        except Exception as e:   # littlefs.errors.LittleFSError、放不下等
            raise StickError("storage_failed", f"生成存储区镜像失败：{e}") from e
        if not data or len(data) % FS_BLOCK or len(data) > size:
            raise StickError("storage_failed", f"镜像 {len(data)} 字节，不是整块或超过分区")
        check = LittleFS(block_size=FS_BLOCK, block_count=blocks, name_max=FS_NAME_MAX, mount=False)
        check.context.buffer = bytearray(data + b"\xFF" * (size - len(data)))
        check.mount()
        for f in info["files"]:
            with check.open(f, "rb") as h:
                if h.read() != (stage / f).read_bytes():
                    raise StickError("storage_failed", f"镜像里读回的 {f} 与源文件不一致")
    dest.write_bytes(data)
    info.update({"size": len(data), "partition_size": size})
    return info


# ---- 发布包 ----
def _manifest(version: str, parts: list[dict], prefix: str = "", ask_erase: bool = False) -> dict:
    m = {"name": NAME, "version": version,
         "new_install_improv_wait_time": 0,      # 固件不带 Improv，刷完不用等
         "builds": [{"chipFamily": CHIP_FAMILY,
                     "parts": [{"path": prefix + p["name"], "offset": p["offset"]} for p in parts]}]}
    if ask_erase:
        m["new_install_prompt_erase"] = True     # 让用户自己选擦不擦；不带这一项时 ESP Web Tools 总是先擦除整片
    return m


def _dump(path: Path, obj: dict) -> None:
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")


def make(kernel: Optional[str] = None, rescue: Optional[str] = None, out: Optional[str] = None,
         storage: bool = True, channel: str = "beta", verified: bool = False, build: bool = False,
         progress=None) -> dict:
    """打一个发布包。kernel / rescue 是归档里的构建号（或前缀），省略用最近一次；build=True 先各构建一次。

    全新安装（manifest-full.json）：擦除整片 Flash，烧引导程序、分区表、otadata、恢复固件、内核、存储区。
    只更新固件（manifest-update.json）：不擦除，烧前五项，保留 NVS（Wi-Fi、配对、设置）与存储区。
    otadata 指向 kernel_a、状态「已确认」：刷完开机直接进内核，不进「60 秒内等主机确认」的回滚流程。
    """
    def say(msg: str) -> None:
        if progress:
            progress(msg)

    if build:
        for t in ("rescue", "kernel"):
            say(f"构建 {t}")
            builds.build(t)
    k_rec, r_rec = pick_build("kernel", kernel), pick_build("rescue", rescue)
    k_dir, r_dir = builds.abs_path(k_rec["dir"]), builds.abs_path(r_rec["dir"])

    csv = r_dir / "partitions.csv"
    if not csv.is_file() or not (k_dir / "partitions.csv").is_file():
        raise StickError("no_build", "归档里缺 partitions.csv：用现在的 stick build 重新构建一次")
    if csv.read_bytes() != (k_dir / "partitions.csv").read_bytes():
        raise StickError("partition_mismatch", f"内核 {k_rec['build']} 与恢复固件 {r_rec['build']} 是按不同的分区表构建的")
    pt = partition_table(csv)
    for need in ("otadata", "rescue", "kernel_a", "storage"):
        if need not in pt:
            raise StickError("bad_partitions", f"分区表里没有 {need}")
    if pt["kernel_a"]["subtype"] != "ota_0" or pt["rescue"]["subtype"] != "factory":
        raise StickError("bad_partitions", "kernel_a 应是 ota_0、rescue 应是 factory（otadata 按这个生成）")

    boot = (r_dir / "bootloader.bin").read_bytes()       # 引导程序与分区表取恢复固件那次构建的，和 stick usb-flash 一致
    table = (r_dir / "partition-table.bin").read_bytes()
    if boot[:1] != b"\xE9" or len(boot) > PARTITION_TABLE_OFFSET - BOOTLOADER_OFFSET:
        raise StickError("bad_image", "bootloader.bin 不对（头字节不是 0xE9，或放不进 0x8000 之前）")
    if table[:2] != b"\xAA\x50" or len(table) > min(p["offset"] for p in pt.values()) - PARTITION_TABLE_OFFSET:
        raise StickError("bad_image", "partition-table.bin 不对（魔数不是 AA 50，或超出分区表区域）")
    rescue_bin = _read_app(r_rec, "stick_rescue", pt["rescue"])
    kernel_bin = _read_app(k_rec, "stick_kernel", pt["kernel_a"])
    digest = key_digest(kernel_bin)
    if key_digest(rescue_bin) != digest:
        raise StickError("key_mismatch", "内核与恢复固件不是同一把密钥签的：刷上去之后恢复固件不会接受这个内核的更新")
    if k_rec["version"] != r_rec["version"]:
        say(f"注意：内核版本 {k_rec['version']} 与恢复固件 {r_rec['version']} 不同，发布包按内核的版本号")
    version = k_rec["version"]

    base = Path(out) if out else out_dir() / "release" / "firmware"
    if not base.is_absolute():
        base = ROOT / base
    base.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix=".new-", dir=base))
    try:
        blobs = [("bootloader.bin", BOOTLOADER_OFFSET, boot),
                 ("partition-table.bin", PARTITION_TABLE_OFFSET, table),
                 ("otadata.bin", pt["otadata"]["offset"], otadata_image(0, pt["otadata"]["size"])),
                 ("rescue.bin", pt["rescue"]["offset"], rescue_bin),
                 ("kernel.bin", pt["kernel_a"]["offset"], kernel_bin)]
        fs_info = None
        if storage:
            say("生成存储区镜像")
            fs_info = storage_image(work / "storage.bin", pt["storage"]["size"])
            blobs.append(("storage.bin", pt["storage"]["offset"], (work / "storage.bin").read_bytes()))
        parts = []
        for name, offset, data in blobs:
            if name != "storage.bin":
                (work / name).write_bytes(data)
            parts.append({"name": name, "offset": offset, "size": len(data), "sha256": sha256(data)})
        for a, b in zip(parts, parts[1:]):               # 偏移递增且互不重叠
            if a["offset"] + a["size"] > b["offset"]:
                raise StickError("overlap", f"{a['name']} 盖到了 {b['name']} 的位置")

        tag = sha256("".join(p["name"] + p["sha256"] for p in parts).encode())[:8]
        dirname = f"{version}-{tag}"
        update_parts = [p for p in parts if p["name"] != "storage.bin"]
        release = {
            "name": NAME, "version": version, "channel": channel, "released": time.strftime("%Y-%m-%d"),
            "verified": bool(verified),
            "kernel": {"build": k_rec["build"], "size": len(kernel_bin)},
            "rescue": {"build": r_rec["build"], "size": len(rescue_bin)},
            "idf": k_rec.get("idf"),
            "key_digest": digest,
            "dir": f"/firmware/{dirname}/",
            "files": parts,
        }
        if fs_info:
            release["storage"] = {"size": fs_info["size"], "www": fs_info["www"], "apps": fs_info["apps"],
                                  "macros": fs_info["macros"], "files": len(fs_info["files"])}
        _dump(work / "manifest-full.json", _manifest(version, parts))
        _dump(work / "manifest-update.json", _manifest(version, update_parts, ask_erase=True))
        _dump(work / "release.json", release)
        (work / "NOTICE.txt").write_text(NOTICE, encoding="utf-8", newline="\n")

        dest = base / dirname
        if dest.exists():
            shutil.rmtree(dest)
        work.rename(dest)
    except BaseException:
        shutil.rmtree(work, ignore_errors=True)
        raise

    latest = base / "latest"
    latest.mkdir(exist_ok=True)
    prefix = f"../{dirname}/"
    _dump(latest / "manifest-full.json", _manifest(version, parts, prefix))
    _dump(latest / "manifest-update.json", _manifest(version, update_parts, prefix, ask_erase=True))
    _dump(latest / "release.json", release)

    return {"ok": True, "version": version, "channel": channel, "verified": bool(verified),
            "kernel": k_rec["build"], "rescue": r_rec["build"], "key_digest": digest,
            "dir": rel(dest), "latest": rel(latest), "files": parts,
            "size": sum(p["size"] for p in parts), "storage": release.get("storage")}
