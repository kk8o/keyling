import pytest

from stick import ops, tz
from stick.client import StickError


def test_posix_from_tzif():
    assert tz.posix_of("Asia/Shanghai") == "CST-8"
    assert tz.posix_of("Australia/Sydney") == "AEST-10AEDT,M10.1.0,M4.1.0/3"
    assert tz.posix_of("UTC") == "UTC0"


@pytest.mark.parametrize("bad", ["Mars/Base", "", "../etc/passwd", "/etc/localtime", "Australia"])
def test_bad_zone(bad):
    with pytest.raises(StickError) as e:
        tz.posix_of(bad)
    assert e.value.code == "bad_zone"


def test_host_zone_is_usable():
    name, posix = tz.host_zone()
    assert posix and len(posix) <= 63
    if name:
        assert tz.posix_of(name) == posix


def test_sync_and_show(client, monkeypatch):
    monkeypatch.setattr(tz, "host_zone", lambda: ("Australia/Sydney", "AEST-10AEDT,M10.1.0,M4.1.0/3"))
    s = ops.tz_show(client)
    assert s["zone"] == "Asia/Shanghai" and s["tz"] == "CST-8" and not s["same"]
    r = ops.tz_sync(client)
    assert r["changed"] and r["zone"] == "Australia/Sydney" and r["tz"].startswith("AEST-10")
    assert ops.tz_show(client)["same"]
    assert ops.tz_sync(client, only_if_differs=True)["changed"] is False
    r = ops.tz_sync(client, "Asia/Shanghai")
    assert r["tz"] == "CST-8"


def test_device_rejects_bad_tz(client):
    with pytest.raises(StickError) as e:
        client.set_time("CST 8; rm", "x")
    assert e.value.code == "bad_tz"
