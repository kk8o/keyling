"""stick release：浏览器可刷的发布包（docs/web-flash.md）。用临时目录里造的假归档，不碰真的 out/。"""
import binascii
import gzip
import json
import shutil
import struct
from pathlib import Path

import pytest

from stick import builds, release
from stick.client import StickError

REPO = Path(__file__).resolve().parents[2]
KEY_A, KEY_B = b"\xA1" * 776, b"\xB2" * 776


def _app(project: str, build: str, key: bytes = KEY_A, version: str = "0.1.0", body: int = 8192) -> bytes:
    """最小的签名应用镜像：0xE9 头、0x20 处的 esp_app_desc_t、补到整扇区，末尾一个签名块。"""
    img = bytearray(b"\xFF" * body)
    img[0] = 0xE9
    desc = bytearray(256)
    struct.pack_into("<I", desc, 0, builds.APP_DESC_MAGIC)
    desc[16:16 + len(version)] = version.encode()
    desc[48:48 + len(project)] = project.encode()
    desc[144:152] = bytes.fromhex(build)
    img[builds.APP_DESC_OFFSET:builds.APP_DESC_OFFSET + 256] = desc
    sig = bytearray(b"\xFF" * release.SIG_BLOCK)
    sig[0:4] = b"\xE7\x02\x00\x00"
    sig[release.SIG_KEY] = key
    return bytes(img + sig)


def _archive(root: Path, target: str, build: str, key: bytes = KEY_A, csv: bytes = None, version: str = "0.1.0") -> dict:
    _, project, part = builds.TARGETS[target]
    d = root / project / build
    d.mkdir(parents=True)
    (d / f"{project}.bin").write_bytes(_app(project, build, key, version))
    (d / "bootloader.bin").write_bytes(b"\xE9" + b"\x00" * 1023)
    (d / "partition-table.bin").write_bytes(b"\xAA\x50" + b"\x00" * 30 + b"\xFF" * 3040)
    (d / "partitions.csv").write_bytes(csv or (REPO / "partitions.csv").read_bytes())
    rec = {"ok": True, "target": target, "project": project, "version": version, "build": build, "idf": "v6.1.1",
           "partition": part, "dir": str(d), "bin": str(d / f"{project}.bin")}
    (d / "build.json").write_text(json.dumps(rec), encoding="utf-8")
    (root / project / "latest.json").write_text(json.dumps(rec), encoding="utf-8")
    return rec


@pytest.fixture
def archives(tmp_path):
    root = tmp_path / "builds"   # conftest 把 STICK_BUILDS 指到这里
    _archive(root, "rescue", "11" * 8)
    _archive(root, "kernel", "aa" * 8)
    return root


def test_otadata_points_at_kernel_a_and_is_confirmed():
    img = release.otadata_image(0)
    assert len(img) == 0x2000
    seq, label, state, crc = struct.unpack_from("<I20sII", img, 0)
    assert (seq, state) == (1, 2) and label == b"\xFF" * 20   # 槽 = (seq - 1) % 2 = ota_0；2 = ESP_OTA_IMG_VALID
    assert crc == binascii.crc32(struct.pack("<I", 1), 0xFFFFFFFF) == 0x4743989A   # 与 ESP-IDF otatool.py 写出来的一致
    assert set(img[32:]) == {0xFF}                             # 第二份留空 = 无效，引导程序取第一份
    assert struct.unpack_from("<I", release.otadata_image(1), 0)[0] == 2


def test_partition_table_offsets_match_design():
    pt = release.partition_table(REPO / "partitions.csv")
    assert pt["otadata"] == {"type": "data", "subtype": "ota", "offset": 0xF000, "size": 0x2000}
    assert (pt["rescue"]["offset"], pt["rescue"]["subtype"]) == (0x20000, "factory")
    assert (pt["kernel_a"]["offset"], pt["kernel_a"]["subtype"]) == (0x1A0000, "ota_0")
    assert pt["storage"]["offset"] == 0x7B0000


def test_key_digest_rejects_unsigned():
    with pytest.raises(StickError) as e:
        release.key_digest(b"\xE9" + b"\x00" * 8191)
    assert e.value.code == "unsigned_image"
    assert release.key_digest(_app("stick_kernel", "aa" * 8)) != release.key_digest(_app("stick_kernel", "aa" * 8, KEY_B))


def test_make_writes_images_manifests_and_latest(archives, tmp_path):
    out = tmp_path / "fw"
    r = release.make(out=str(out), storage=False)
    assert r["ok"] and r["version"] == "0.1.0" and r["kernel"] == "aa" * 8 and r["rescue"] == "11" * 8
    d = out / Path(r["dir"]).name
    assert d.name.startswith("0.1.0-") and d.is_dir()
    names = [f["name"] for f in r["files"]]
    assert names == ["bootloader.bin", "partition-table.bin", "otadata.bin", "rescue.bin", "kernel.bin"]
    assert [f["offset"] for f in r["files"]] == [0x0, 0x8000, 0xF000, 0x20000, 0x1A0000]
    for f in r["files"]:
        data = (d / f["name"]).read_bytes()
        assert len(data) == f["size"] and release.sha256(data) == f["sha256"]
    assert (d / "kernel.bin").read_bytes() == _app("stick_kernel", "aa" * 8)
    assert (d / "otadata.bin").read_bytes() == release.otadata_image(0)

    full = json.loads((d / "manifest-full.json").read_text(encoding="utf-8"))
    upd = json.loads((d / "manifest-update.json").read_text(encoding="utf-8"))
    assert full["builds"][0]["chipFamily"] == "ESP32-S3" and full["new_install_improv_wait_time"] == 0
    assert "new_install_prompt_erase" not in full            # 全新安装：ESP Web Tools 总是先擦除整片
    assert upd["new_install_prompt_erase"] is True           # 只更新固件：让用户选不擦
    assert [p["path"] for p in full["builds"][0]["parts"]] == names
    assert all(p["offset"] == f["offset"] for p, f in zip(full["builds"][0]["parts"], r["files"]))

    rel_json = json.loads((d / "release.json").read_text(encoding="utf-8"))
    assert rel_json["channel"] == "beta" and rel_json["verified"] is False
    assert rel_json["dir"] == f"/firmware/{d.name}/" and rel_json["key_digest"] == r["key_digest"]
    assert "storage" not in rel_json

    latest = json.loads((out / "latest" / "manifest-full.json").read_text(encoding="utf-8"))
    for p in latest["builds"][0]["parts"]:                   # latest/ 里的路径指回版本目录
        assert p["path"].startswith(f"../{d.name}/") and (out / "latest" / p["path"]).resolve().is_file()
    assert json.loads((out / "latest" / "release.json").read_text(encoding="utf-8")) == rel_json

    again = release.make(out=str(out), storage=False, verified=True, channel="stable")   # 内容没变，目录名不变
    assert again["dir"] == r["dir"]
    assert json.loads((out / "latest" / "release.json").read_text(encoding="utf-8"))["verified"] is True


def test_make_picks_build_by_prefix(archives, tmp_path):
    _archive(archives, "kernel", "bb" * 8)                   # latest.json 现在指向 bb…
    assert release.make(out=str(tmp_path / "fw"), storage=False)["kernel"] == "bb" * 8
    assert release.make(out=str(tmp_path / "fw"), storage=False, kernel="aaaa")["kernel"] == "aa" * 8
    with pytest.raises(StickError) as e:
        release.make(out=str(tmp_path / "fw"), storage=False, kernel="cc")
    assert e.value.code == "no_build"


def test_make_refuses_mixed_keys(tmp_path):
    root = tmp_path / "builds"
    _archive(root, "rescue", "11" * 8, KEY_A)
    _archive(root, "kernel", "aa" * 8, KEY_B)
    with pytest.raises(StickError) as e:
        release.make(out=str(tmp_path / "fw"), storage=False)
    assert e.value.code == "key_mismatch"
    assert not list((tmp_path / "fw").glob("0.1.0-*"))


def test_make_refuses_different_partition_tables(tmp_path):
    root = tmp_path / "builds"
    _archive(root, "rescue", "11" * 8)
    _archive(root, "kernel", "aa" * 8, csv=(REPO / "partitions.csv").read_bytes() + b"\n# changed\n")
    with pytest.raises(StickError) as e:
        release.make(out=str(tmp_path / "fw"), storage=False)
    assert e.value.code == "partition_mismatch"


def _fs_root(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    (root / "out" / "fonts").mkdir(parents=True)
    (root / "out" / "fonts" / "cjk.ttf").write_bytes(b"font" * 5000)
    dist = root / "web" / "dist"
    (dist / "sdk").mkdir(parents=True)
    page = gzip.compress(b"<!doctype html>hello")
    (dist / "index.html.gz").write_bytes(page)
    (dist / "sdk" / "stick-0.1.0-py3-none-any.whl").write_bytes(b"wheel")
    (dist / "manifest.json").write_text(json.dumps({"version": "1.0.0+test", "files": {
        "index.html": {"size": 20, "gz": len(page)},
        "sdk/stick-0.1.0-py3-none-any.whl": {"size": 5, "gz": None, "plain": True}}}), encoding="utf-8")
    (root / "apps" / "hello").mkdir(parents=True)
    (root / "apps" / "hello" / "manifest.json").write_text('{"id":"hello"}', encoding="utf-8")
    (root / "apps" / "hello" / "main.lua").write_text("print('hi')", encoding="utf-8")
    (root / "apps" / "notes").mkdir()                        # 没有 manifest.json 的目录不算应用
    (root / "examples" / "macros").mkdir(parents=True)
    shutil.copyfile(REPO / "examples" / "macros" / "画图测试.json", root / "examples" / "macros" / "画图测试.json")
    return root


def test_storage_image_holds_factory_files_with_utf8_names(tmp_path):
    littlefs = pytest.importorskip("littlefs")
    root = _fs_root(tmp_path)
    size = 0x850000
    img = tmp_path / "storage.bin"
    info = release.storage_image(img, size, root)
    assert info["apps"] == ["hello"] and info["macros"] == ["画图测试"] and info["www"] == "1.0.0+test"
    assert set(info["files"]) == {"fonts/cjk.ttf", "www/index.html.gz", "www/sdk/stick-0.1.0-py3-none-any.whl",
                                  "www/manifest.json", "apps/hello/manifest.json", "apps/hello/main.lua",
                                  "data/macro/画图测试.json"}
    data = img.read_bytes()
    assert 0 < len(data) < 0x40000 and len(data) % 4096 == 0     # 只留用到的块，不补到分区大小

    fs = littlefs.LittleFS(block_size=4096, block_count=size // 4096, name_max=64, mount=False)
    fs.context.buffer = bytearray(data + b"\xFF" * (size - len(data)))   # 设备上：擦除过的 Flash + 这段镜像
    fs.mount()
    assert fs.fs_stat().block_count == size // 4096              # 文件系统是整个分区那么大
    assert sorted(fs.listdir("/")) == ["apps", "data", "fonts", "www"]
    assert fs.listdir("/data/macro") == ["画图测试.json"]
    with fs.open("fonts/cjk.ttf", "rb") as h:
        assert h.read() == b"font" * 5000


def test_storage_image_needs_www_build(tmp_path):
    pytest.importorskip("littlefs")
    root = _fs_root(tmp_path)
    shutil.rmtree(root / "web" / "dist")
    with pytest.raises(StickError) as e:
        release.storage_image(tmp_path / "s.bin", 0x850000, root)
    assert e.value.code == "not_found"
