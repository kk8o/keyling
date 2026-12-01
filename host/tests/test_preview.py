"""整屏样张预览：PUT / DELETE / GET /v1/ui/preview（假设备），图片转 RGB565、ops、命令行、MCP。"""
import asyncio
import json
import time

import pytest
from mcp import Client as McpClient
from PIL import Image

from stick import ops
from stick.cli import main
from stick.client import StickError
from stick.mcp_server import mcp

W, H = 320, 172


def _png(path, size=(W, H), color=(255, 0, 0), mode="RGB"):
    Image.new(mode, size, color).save(path)
    return path


def test_rgb565_conversion(tmp_path):
    im = Image.new("RGB", (W, H), (0, 0, 0))
    im.putpixel((0, 0), (255, 0, 0))       # 红 0xF800
    im.putpixel((1, 0), (0, 255, 0))       # 绿 0x07E0
    im.putpixel((2, 0), (0, 0, 255))       # 蓝 0x001F
    im.putpixel((W - 1, H - 1), (255, 255, 255))
    p = tmp_path / "a.png"
    im.save(p)
    px = ops.image_to_rgb565le(p)
    assert len(px) == W * H * 2 == 110080
    assert px[0:6] == bytes([0x00, 0xF8, 0xE0, 0x07, 0x1F, 0x00])   # 小端
    assert px[6:8] == b"\x00\x00"
    assert px[-2:] == b"\xff\xff"


def test_alpha_on_black(tmp_path):
    p = _png(tmp_path / "t.png", color=(255, 255, 255, 0), mode="RGBA")
    assert set(ops.image_to_rgb565le(p)) == {0}


def test_wrong_size_not_scaled(tmp_path, client):
    p = _png(tmp_path / "small.png", size=(160, 86))
    with pytest.raises(StickError) as e:
        ops.ui_preview(client, p)
    assert e.value.code == "bad_size" and "160×86" in e.value.message


def test_bad_files(tmp_path):
    with pytest.raises(StickError) as e:
        ops.image_to_rgb565le(tmp_path / "nope.png")
    assert e.value.code == "not_found"
    bad = tmp_path / "x.png"
    bad.write_bytes(b"not an image")
    with pytest.raises(StickError) as e:
        ops.image_to_rgb565le(bad)
    assert e.value.code == "bad_image"


def test_show_status_stop(tmp_path, fake, client):
    assert ops.ui_preview_status(client) == {"ok": True, "active": False, "left_s": 0}
    p = _png(tmp_path / "s.png", color=(0, 0, 255))
    r = ops.ui_preview(client, p, seconds=20)
    assert r["ok"] and r["active"] is True and 19 <= r["left_s"] <= 20
    st = ops.ui_preview_status(client)
    assert st["active"] is True and 1 <= st["left_s"] <= 20
    # 显示期间截屏就是这张图
    w, h, fmt, data = client.snap()
    assert (w, h) == (W, H) and data == ops.image_to_rgb565le(p)
    r = ops.ui_preview_stop(client)
    assert r == {"ok": True, "active": False, "left_s": 0}
    assert client.snap()[3] != data
    assert ops.ui_preview_stop(client)["active"] is False      # 没在显示也能撤


def test_replace_and_default_seconds(tmp_path, fake, client):
    client.ui_preview_put(ops.image_to_rgb565le(_png(tmp_path / "a.png")), 5)
    r = client.ui_preview_put(ops.image_to_rgb565le(_png(tmp_path / "b.png", color=(0, 255, 0))))
    assert r["active"] is True and 29 <= r["left_s"] <= 30   # 省略 seconds = 30，换图重新计时
    assert fake.dev.preview["px"][:2] == bytes([0xE0, 0x07])


def test_expires(tmp_path, fake, client):
    ops.ui_preview(client, _png(tmp_path / "a.png"), seconds=1)
    fake.dev.preview["until"] = time.time() - 0.01
    assert ops.ui_preview_status(client)["active"] is False
    assert fake.dev.preview is None


@pytest.mark.parametrize("seconds", [0, 601, True, 1.5])
def test_host_checks_seconds(tmp_path, client, seconds):
    with pytest.raises(StickError) as e:
        ops.ui_preview(client, _png(tmp_path / "a.png"), seconds=seconds)
    assert e.value.code == "bad_args"


def test_device_checks(client):
    good = bytes(W * H * 2)
    for body, sec in ((good[:-2], None), (good + b"\0\0", None), (b"", None), (good, 0), (good, 601)):
        with pytest.raises(StickError) as e:
            client.ui_preview_put(body, sec)
        assert e.value.code == "bad_args" and e.value.status == 400, (len(body), sec)
    with pytest.raises(StickError) as e:
        client.request("PUT", "/v1/ui/preview?seconds=abc", body=good)
    assert e.value.code == "bad_args"
    with pytest.raises(StickError) as e:
        client.request("PUT", "/v1/ui/preview", body=good, body_sha="0" * 64)
    assert e.value.code == "body_mismatch"
    assert client.ui_preview_status()["active"] is False


def test_rescue_404(fake, client):
    fake.dev.running = "rescue"
    with pytest.raises(StickError) as e:
        client.ui_preview_status()
    assert e.value.status == 404


def test_cli(tmp_path, fake, key, capsys):
    base = ["--url", fake.url, "--key", key.hex()]
    p = str(_png(tmp_path / "c.png"))
    assert main(base + ["preview", p, "--seconds", "15"]) == 0
    assert "秒后自动撤掉" in capsys.readouterr().out
    assert main(base + ["--json", "preview"]) == 0
    r = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert r["active"] is True and r["left_s"] <= 15
    assert main(base + ["preview", "--stop"]) == 0
    assert "已撤掉" in capsys.readouterr().out
    assert main(base + ["preview"]) == 0
    assert "没在显示" in capsys.readouterr().out
    assert main(base + ["preview", str(_png(tmp_path / "w.png", size=(W, H + 1)))]) != 0
    assert "bad_size" in capsys.readouterr().out


def test_mcp(tmp_path, fake, key):
    p = str(_png(tmp_path / "m.png"))
    args = {"url": fake.url, "key": key.hex()}

    async def go():
        async with McpClient(mcp) as c:
            a = await c.call_tool("stick_preview", dict(args, image=p, seconds=12))
            b = await c.call_tool("stick_preview", args)
            s = await c.call_tool("stick_preview", dict(args, stop=True))
            return a, b, s
    a, b, s = asyncio.run(go())
    ja, jb, js = (json.loads(next(x for x in r.content if x.type == "text").text) for r in (a, b, s))
    assert ja["active"] is True and ja["left_s"] <= 12 and not a.is_error
    assert jb["active"] is True
    assert js["active"] is False
