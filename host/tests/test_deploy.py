import json
import time

import pytest

from stick import builds, ops
from stick.client import Client, StickError
from stick.fake import FakeServer, make_image


def _img(tmp_path, project="stick_kernel", build="b1b2b3b4b5b6b7b8", version="0.2.0"):
    p = tmp_path / f"{project}-{build}.bin"
    p.write_bytes(make_image(project, version, build))
    return str(p)


def _deploy(fake, key, image, **kw):
    kw.setdefault("timeout", 10)
    kw.setdefault("poll", 0.05)
    kw.setdefault("settle", 0)
    return ops.deploy(lambda: Client(fake.url, key, timeout=5), image=image, **kw)


def test_app_desc_roundtrip(tmp_path):
    d = builds.app_desc(_img(tmp_path))
    assert d == {"version": "0.2.0", "project": "stick_kernel", "time": "12:00:00", "date": "Nov 29 2026",
                 "idf": "v6.1.1", "build": "b1b2b3b4b5b6b7b8"}


def test_deploy_ok(fake, key, tmp_path):
    r = _deploy(fake, key, _img(tmp_path))
    assert r["ok"], r
    assert r["confirmed"] and r["state"] == "valid" and r["slot"] == "kernel_b"
    info = Client(fake.url).info()
    assert info["fw"]["build"] == "b1b2b3b4b5b6b7b8"
    assert info["ota"]["last"]["result"] == "confirmed"


def test_deploy_twice_alternates_slots(fake, key, tmp_path):
    assert _deploy(fake, key, _img(tmp_path, build="1111111111111111"))["slot"] == "kernel_b"
    assert _deploy(fake, key, _img(tmp_path, build="2222222222222222"))["slot"] == "kernel_a"


def test_deploy_crash_rolls_back(fake, key, tmp_path):
    fake.dev.behavior = "crash_on_boot"
    r = _deploy(fake, key, _img(tmp_path))
    assert not r["ok"] and r["error"] == "rolled_back"
    assert r["running"] == "a0a0a0a000000001"
    assert r["ota_last"]["result"] == "rolled_back"
    assert r["crash"]["present"]
    assert any("panic" in t for t in r["logs"])


def test_deploy_unhealthy_rolls_back(fake, key, tmp_path):
    fake.dev.behavior = "fault"
    r = _deploy(fake, key, _img(tmp_path))
    assert not r["ok"] and r["error"] == "unhealthy"
    assert "FAULT" in r["message"]
    assert r["running"] == "a0a0a0a000000001"


def test_deploy_no_confirm_times_out(key, tmp_path):
    with FakeServer(key=key, reboot_delay=0.2, confirm_timeout=0.6) as fs:
        r = _deploy(fs, key, _img(tmp_path), confirm=False)
        assert r["ok"] and r["confirmed"] is False
        time.sleep(1.5)
        info = Client(fs.url).info()
        assert info["fw"]["build"] == "a0a0a0a000000001"
        assert info["ota"]["last"]["result"] == "rolled_back"


def test_deploy_wrong_project_local(fake, key, tmp_path):
    with pytest.raises(StickError) as e:
        _deploy(fake, key, _img(tmp_path, project="stick_rescue"), target="kernel")
    assert e.value.code == "wrong_project"


def test_device_rejects_wrong_project(client, tmp_path):
    with pytest.raises(StickError) as e:
        client.ota(_img(tmp_path, project="stick_rescue"), slot="kernel")
    assert e.value.code == "wrong_project"


def _signed_img(tmp_path, key_byte: int, project="stick_kernel", build="c1c2c3c4c5c6c7c8"):
    """末尾带一个签名扇区（Secure Boot V2 格式：魔数 E7 02、偏移 36 起是公钥）的假镜像，公钥全填 key_byte。"""
    from stick import release
    data = bytearray(make_image(project, "0.2.0", build))
    data += b"\xFF" * (-len(data) % release.SIG_BLOCK)
    blk = bytearray(release.SIG_BLOCK)
    blk[:2] = release.SIG_MAGIC
    blk[release.SIG_KEY] = bytes([key_byte]) * (release.SIG_KEY.stop - release.SIG_KEY.start)
    p = tmp_path / f"{project}-{build}-k{key_byte}.bin"
    p.write_bytes(bytes(data + blk))
    return str(p)


def _key_of(image):
    from pathlib import Path
    from stick import release
    return release.key_digest(Path(image).read_bytes())


def test_deploy_same_sign_key_ok(fake, key, tmp_path):
    img = _signed_img(tmp_path, 1)
    fake.dev.sign_key = _key_of(img)
    r = _deploy(fake, key, img)
    assert r["ok"] and r["confirmed"], r


def test_deploy_wrong_key_stops_before_upload(fake, key, tmp_path):
    fake.dev.sign_key = _key_of(_signed_img(tmp_path, 1))
    with pytest.raises(StickError) as e:
        _deploy(fake, key, _signed_img(tmp_path, 2))
    assert e.value.code == "wrong_key"
    assert "usb-flash" in e.value.message and "另一把签名密钥" in e.value.message
    assert e.value.data["device_key"] == fake.dev.sign_key
    assert Client(fake.url).info()["ota"]["last"]["result"] == "none"   # 没上传


def test_wrong_key_names_official_firmware(fake, key, tmp_path):
    from stick import release
    fake.dev.sign_key = release.OFFICIAL_KEY_DIGEST
    with pytest.raises(StickError) as e:
        _deploy(fake, key, _signed_img(tmp_path, 3))
    assert "官方签名密钥签的固件" in e.value.message and "keyling.dev/install" in e.value.message


def test_wrong_key_names_local_key(fake, key, tmp_path, monkeypatch):
    img = _signed_img(tmp_path, 4)
    monkeypatch.setattr(ops, "local_key_digest", lambda: _key_of(img))
    fake.dev.sign_key = _key_of(_signed_img(tmp_path, 5))
    with pytest.raises(StickError) as e:
        _deploy(fake, key, img)
    assert "这个镜像是本机签名密钥" in e.value.message
    assert ops.sign_key_label(fake.dev.sign_key).startswith("另一把")
    assert ops.sign_key_label(_key_of(img)).startswith("本机")


def test_device_rejects_wrong_key(client, fake, tmp_path):
    fake.dev.sign_key = _key_of(_signed_img(tmp_path, 1))
    with pytest.raises(StickError) as e:
        client.ota(_signed_img(tmp_path, 2), slot="kernel")
    assert e.value.code == "wrong_key" and e.value.status == 400


def test_device_side_wrong_key_gets_hint(fake, key, tmp_path, monkeypatch):
    """主机没先比（比如设备没报 sign_key）时，设备验签报的 wrong_key 也补上怎么换钥。"""
    fake.dev.sign_key = _key_of(_signed_img(tmp_path, 1))
    monkeypatch.setattr(ops, "check_sign_key", lambda info, image: "")
    with pytest.raises(StickError) as e:
        _deploy(fake, key, _signed_img(tmp_path, 2))
    assert e.value.code == "wrong_key" and "usb-flash" in e.value.message and "设备：" in e.value.message


def test_bad_image_validate_failed_gets_hint(fake, key, tmp_path, monkeypatch):
    fake.dev.sign_key = _key_of(_signed_img(tmp_path, 1))
    monkeypatch.setattr(ops, "check_sign_key", lambda info, image: "")
    with pytest.raises(StickError) as e:
        _deploy(fake, key, _img(tmp_path))   # 没签名
    assert e.value.code == "bad_image" and "usb-flash" in e.value.message


def test_deploy_rescue(fake, key, tmp_path):
    r = _deploy(fake, key, _img(tmp_path, project="stick_rescue", build="5e5c0e0000000002"), target="rescue")
    assert r["ok"] and r["rescue"]["build"] == "5e5c0e0000000002"


def test_boot_rescue_and_back(fake, key, client):
    client.boot("rescue")
    time.sleep(0.6)
    info = Client(fake.url).info()
    assert info["mode"] == "rescue" and info["ota"]["running"] == "rescue"
    Client(fake.url, key).boot("kernel")
    time.sleep(0.6)
    assert Client(fake.url).info()["mode"] == "kernel"


def test_deploy_from_rescue(fake, key, client, tmp_path):
    client.boot("rescue")
    time.sleep(0.6)
    r = _deploy(fake, key, _img(tmp_path))
    assert r["ok"] and r["slot"] == "kernel_b"


def test_follow_logs_survives_reboot(key):
    with FakeServer(key=key, reboot_delay=0.3) as fs:
        client = Client(fs.url, key, timeout=5)
        gen = ops.follow_logs(client, poll=0.05)
        first = next(gen)
        assert first["seq"] is not None
        client.reboot()
        texts = []
        deadline = time.time() + 8
        while time.time() < deadline:
            x = next(gen)
            texts.append(x["text"])
            if "boot: running" in x["text"] and any("从头读" in t for t in texts):
                break
        assert any("从头读" in t for t in texts)
        assert "boot: running" in texts[-1]


def test_archive(tmp_path, monkeypatch):
    proj = tmp_path / "kernel"
    b = proj / "build"
    b.mkdir(parents=True)
    elf = b / "stick_kernel.elf"
    elf.write_bytes(b"\x7fELF fake elf")
    build_id = builds.file_sha16(elf)
    (b / "stick_kernel.bin").write_bytes(make_image("stick_kernel", "0.1.0", build_id, size=100_000))
    (b / "project_description.json").write_text(json.dumps({"app_bin": "stick_kernel.bin",
                                                            "app_elf": "stick_kernel.elf"}))
    (proj / "sdkconfig").write_text("CONFIG_X=y\n")
    rec = builds.archive("kernel", proj)
    assert rec["build"] == build_id and rec["elf_sha_match"]
    assert rec["partition_size"] == 0x300000 and 96 < rec["free_pct"] < 97
    assert builds.latest("kernel")["build"] == build_id
    assert builds.find(build_id)["project"] == "stick_kernel"


def test_cli_json(fake, key, capsys):
    from stick.cli import main

    rc = main(["--url", fake.url, "--key", key.hex(), "--json", "info"])
    out = json.loads(capsys.readouterr().out)
    assert rc == 0 and out["ok"] and out["id"] == "stick-fake01"
    rc = main(["--url", fake.url, "--key", "00" * 32, "--json", "status"])
    out = json.loads(capsys.readouterr().out)
    assert rc == 1 and out["ok"] is False and out["error"] == "bad_mac"


def test_cli_human(fake, key, capsys):
    from stick.cli import main

    assert main(["--url", fake.url, "--key", key.hex(), "info"]) == 0
    text = capsys.readouterr().out
    assert "stick-fake01" in text and "kernel_a" in text


def test_device_select(tmp_path):
    from stick import devices

    with pytest.raises(StickError) as e:
        devices.select()
    assert e.value.code == "no_device"
    devices.add("stick-a1b2c3", "00" * 32)
    assert devices.select()[0] == "stick-a1b2c3"
    assert devices.select("b2c3")[0] == "stick-a1b2c3"
    devices.add("stick-ffffff", "11" * 32)
    with pytest.raises(StickError):
        devices.select()


def test_crash_build_from_info(fake, key, tmp_path, monkeypatch):
    fake.dev.behavior = "crash_on_boot"
    _deploy(fake, key, _img(tmp_path, build="dead00000000beef"))
    d = tmp_path / "builds" / "stick_kernel" / "dead00000000beef"
    d.mkdir(parents=True)
    (d / "build.json").write_text(json.dumps({"project": "stick_kernel", "build": "dead00000000beef",
                                              "elf": str(d / "stick_kernel.elf")}))
    c = Client(fake.url, key, timeout=5)
    assert c.info()["crash"]["build"] == "dead00000000beef"
    r = ops.crash(c, delete=True)
    assert r["present"] and r["build"] == "dead00000000beef" and r["build_source"] == "info"
    assert r["deleted"] and not c.info()["crash"]["present"]


def test_deploy_syncs_tz(fake, key, tmp_path, monkeypatch):
    from stick import tz
    monkeypatch.setattr(tz, "host_zone", lambda: ("Australia/Sydney", "AEST-10AEDT,M10.1.0,M4.1.0/3"))
    r = _deploy(fake, key, _img(tmp_path))
    assert r["ok"] and r["tz"]["changed"] and fake.dev.zone == "Australia/Sydney"
    r = _deploy(fake, key, _img(tmp_path, build="3333333333333333"))
    assert r["tz"]["changed"] is False


def test_ops_boot_waits_and_checks(fake, key):
    connect = ops.make_connect(url=fake.url, key=key.hex())
    r = ops.boot(connect, "rescue", poll=0.1)
    assert r["ok"] and r["mode"] == "rescue" and r["running"] == "rescue" and "note" not in r
    r = ops.boot(connect, "kernel", poll=0.1)
    assert r["ok"] and r["mode"] == "kernel" and r["running"].startswith("kernel_")


def test_ops_boot_lost_reply_still_checks(fake, key, monkeypatch):
    """切换请求的回复丢了（设备其实已在切）：等它回来核对，切成了就 ok 并带 note。"""
    real = Client.boot

    def lossy(self, target):
        real(self, target)
        raise StickError("unreachable", "TimeoutError timed out")
    monkeypatch.setattr(Client, "boot", lossy)
    r = ops.boot(ops.make_connect(url=fake.url, key=key.hex()), "rescue", poll=0.1)
    assert r["ok"] and r["mode"] == "rescue" and "没收到回复" in r["note"]


def test_ops_boot_unreachable_without_reboot(fake, key, monkeypatch):
    """请求根本没送到、设备也没重启：报原来的 unreachable，不假装成功。"""
    def dead(self, target):
        raise StickError("unreachable", "ConnectionRefusedError")
    monkeypatch.setattr(Client, "boot", dead)
    with pytest.raises(StickError) as e:
        ops.boot(ops.make_connect(url=fake.url, key=key.hex()), "rescue", timeout=1.5, poll=0.1)
    assert e.value.code == "unreachable"
