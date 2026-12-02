"""屏幕设置（interfaces.md 第 4 节「屏幕设置」）：/v1/display、ops.display、stick display。"""
import pytest

from stick import ops
from stick.client import StickError


def test_display_defaults(client):
    r = ops.display(client)
    assert {k: r[k] for k in ("ok", "brightness", "dim_s", "off_s", "dim_pct", "style")} == \
        {"ok": True, "brightness": 80, "dim_s": 60, "off_s": 300, "dim_pct": 20, "style": "b"}
    assert [s["id"] for s in r["styles"]][0] == "b"


def test_display_set_partial_keeps_others(client):
    r = ops.display(client, brightness=50)
    assert r["brightness"] == 50 and r["dim_s"] == 60 and r["off_s"] == 300 and r["changed"]
    assert ops.display(client)["brightness"] == 50


def test_display_always_on(client):
    r = ops.display(client, dim_s=0, off_s=0)
    assert r["dim_s"] == 0 and r["off_s"] == 0


def test_display_same_value_not_changed(client):
    assert ops.display(client, brightness=80)["changed"] is False


@pytest.mark.parametrize("fields,why", [
    ({"brightness": 5}, "brightness"),
    ({"brightness": 101}, "brightness"),
    ({"dim_s": 5}, "dim_s"),
    ({"off_s": 86401}, "非负整数"),
    ({"dim_s": 120, "off_s": 60}, "off_s 要大于 dim_s"),
])
def test_display_rejects(client, fields, why):
    with pytest.raises(StickError) as e:
        ops.display(client, **fields)
    assert e.value.code == "bad_display" and why in e.value.message
    assert ops.display(client)["brightness"] == 80   # 什么也没改


def test_display_rejects_non_integer(client):
    with pytest.raises(StickError) as e:
        client.post_json("/v1/display", {"brightness": "80"})
    assert e.value.code == "bad_display"


def test_cli_idle_arg():
    from stick.cli import _idle_arg
    assert _idle_arg("never") == 0 and _idle_arg("90") == 90 and _idle_arg("5m") == 300 and _idle_arg("1h") == 3600


def test_cli_display_text(client):
    from stick.cli import h_display
    assert h_display(ops.display(client)).split("\n")[0] == "亮度 80%  ·  空闲 1 分钟调暗到 20%  ·  空闲 5 分钟关背光"
    assert "不关背光（常亮）" in h_display(ops.display(client, dim_s=0, off_s=0))


def test_display_style_switch(client):
    r = ops.display(client, style="c")
    assert r["style"] == "c" and r["changed"] and r["brightness"] == 80
    assert ops.display(client, style="c")["changed"] is False
    assert ops.display(client)["style"] == "c"


def test_display_style_unknown(client):
    with pytest.raises(StickError) as e:
        ops.display(client, style="nope", brightness=50)
    assert e.value.code == "bad_display" and "b" in e.value.message
    r = ops.display(client)
    assert r["style"] == "b" and r["brightness"] == 80   # 先校验全部，什么也没改


def test_cli_display_shows_style(client):
    from stick.cli import h_display
    txt = h_display(ops.display(client))
    assert "界面风格 b（柔光）" in txt and "c（仪器）" in txt