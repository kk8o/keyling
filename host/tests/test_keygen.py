"""stick keygen 与构建前的签名密钥检查（从零构建：docs/getting-started.md）。"""
import pytest
from cryptography.hazmat.primitives import serialization

from stick import builds
from stick.client import StickError


def test_keygen_writes_rsa3072_pem(tmp_path):
    p = tmp_path / "secrets" / "signing_key.pem"
    r = builds.keygen(p)
    assert r["ok"] and r["bits"] == 3072
    key = serialization.load_pem_private_key(p.read_bytes(), password=None)
    assert key.key_size == 3072
    assert p.read_bytes().startswith(b"-----BEGIN RSA PRIVATE KEY-----")


def test_keygen_refuses_to_overwrite(tmp_path):
    p = tmp_path / "signing_key.pem"
    p.write_bytes(b"old")
    with pytest.raises(StickError) as e:
        builds.keygen(p)
    assert e.value.code == "key_exists"
    assert p.read_bytes() == b"old"


def test_idf_refuses_path_with_space(monkeypatch, tmp_path):
    from stick import idfenv

    monkeypatch.setattr(idfenv, "ROOT", tmp_path / "with space")
    with pytest.raises(StickError) as e:
        idfenv.run_idf("firmware/kernel", ["build"])
    assert e.value.code == "path_has_space"


def test_build_without_key_says_how(tmp_path, monkeypatch):
    monkeypatch.setattr(builds, "signing_key_path", lambda: tmp_path / "missing.pem")

    def no_idf(*a, **k):
        raise AssertionError("没有密钥时不该调 ESP-IDF")

    monkeypatch.setattr("stick.idfenv.run_idf", no_idf)
    with pytest.raises(StickError) as e:
        builds.build("kernel")
    assert e.value.code == "no_signing_key"
    assert "stick keygen" in str(e.value)
