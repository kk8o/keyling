import os

import pytest

from stick.client import Client
from stick.fake import FakeServer


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    """测试不碰真的 secrets/ 与 out/builds/。"""
    monkeypatch.setenv("STICK_DEVICES", str(tmp_path / "devices.json"))
    monkeypatch.setenv("STICK_BUILDS", str(tmp_path / "builds"))
    monkeypatch.setenv("STICK_HOLDS", str(tmp_path / "holds"))         # 共用租约的登记目录（stick.hidshare）
    monkeypatch.setenv("STICK_SDK_HOME", str(tmp_path / "sdk-home"))   # 增益存档（gainstore）
    yield


@pytest.fixture
def key():
    return os.urandom(32)


@pytest.fixture
def fake(key):
    with FakeServer(key=key, reboot_delay=0.3, confirm_timeout=60) as fs:
        yield fs


@pytest.fixture
def client(fake, key):
    return Client(fake.url, key, timeout=5)
