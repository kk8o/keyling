"""README 与微雪固件社区用的封面（1920×1080，配色照官网深色主题）：左边标题，右边设备与「输出中」的真机截屏，
下面一排三种界面风格。主要内容都在中间 4:3 区域里（手机端按 4:3 裁剪）。

用法（仓库根目录）：uv run --project host python tools/readme_cover.py zh|en [大屏截屏.png] [输出.png]
默认大屏用官网的真机截屏（site/public/assets/img/screens/[en/]monitor.png），输出 docs/img/cover[.en].png。
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ui_directions as ud  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
W, H = 1920, 1080
SAFE_L, SAFE_R = 280, 1650   # 手机端 4:3 裁剪（中间 1440 宽）的安全区

TEXT = {
    "zh": dict(chip="开源 · MIT · 微雪 ESP32-S3-LCD-1.47", title="键灵 Keyling", title_px=90,
               tag=("给 Agent ", "一双手"), tag_px=66, tag_lines=1,
               lines=["Wi-Fi 可编程的 USB 键盘鼠标", "插上电脑免驱，脚本或 Agent 驱动", "屏幕看得见，按 BOOT 就停"],
               line_px=30, styles=["柔光（默认）", "极简", "仪器"]),
    "en": dict(chip="Open source · MIT · ESP32-S3-LCD-1.47", title="Keyling", title_px=104,
               tag=("Give your agent", "a pair of hands"), tag_px=54, tag_lines=2,
               lines=["A Wi-Fi-programmable USB keyboard and mouse", "No drivers; driven by scripts or AI agents",
                      "See it on screen, stop it with BOOT"],
               line_px=25, styles=["Soft glow", "Minimal", "Instrument"]),
}


def rounded(img: Image.Image, r: int) -> Image.Image:
    m = Image.new("L", img.size, 0)
    ImageDraw.Draw(m).rounded_rectangle((0, 0, img.width - 1, img.height - 1), r, fill=255)
    return m


def gradient_text(im: Image.Image, xy, text: str, font) -> None:
    d = ImageDraw.Draw(im)
    bw = int(d.textlength(text, font=font)) + 6
    mask = Image.new("L", (bw, 120), 0)
    ImageDraw.Draw(mask).text((0, 92), text, font=font, fill=255, anchor="ls")
    grad = Image.new("RGBA", (bw, 120))
    gp = grad.load()
    for x in range(bw):
        t = x / max(1, bw - 1)
        c = tuple(int(p + (q - p) * t) for p, q in zip((92, 203, 255), (163, 151, 255)))
        for y in range(120):
            gp[x, y] = c + (255,)
    im.paste(grad, (xy[0], xy[1] - 92), mask)


def main() -> None:
    lang = sys.argv[1] if len(sys.argv) > 1 else "zh"
    t = TEXT[lang]
    scr_dir = ROOT / "site" / "public" / "assets" / "img" / "screens" / ("en" if lang == "en" else "")
    hero = Path(sys.argv[2]) if len(sys.argv) > 2 else scr_dir / "monitor.png"
    out = Path(sys.argv[3]) if len(sys.argv) > 3 else ROOT / "docs" / "img" / ("cover.en.png" if lang == "en" else "cover.png")

    def shot(p, w):
        s = Image.open(p).convert("RGB")
        return s.resize((w, round(w * 172 / 320)), Image.LANCZOS)

    # 底：官网 hero 的两团柔光（浓一些，大图上才看得出）
    small = Image.new("RGB", (W // 4, H // 4))
    px = small.load()
    w4, h4 = small.size
    glows = [(0.78, 0.22, 0.46, 0.60, (139, 124, 255), 0.30), (0.60, 0.74, 0.40, 0.50, (76, 201, 255), 0.26)]
    for y in range(h4):
        for x in range(w4):
            r, g, b = 10, 14, 21
            for gx, gy, rx, ry, col, op in reversed(glows):
                a = op * max(0, 1 - math.hypot((x - gx * w4) / (rx * w4), (y - gy * h4) / (ry * h4)) / 0.7)
                if a > 0:
                    r, g, b = r + (col[0] - r) * a, g + (col[1] - g) * a, b + (col[2] - b) * a
            px[x, y] = (int(r), int(g), int(b))
    im = small.resize((W, H), Image.BICUBIC).convert("RGBA")

    # 设备：插头、板身、屏
    sw = 640
    sh = round(sw * 172 / 320)
    sx, sy = SAFE_R - 32 - sw, 230
    board = (sx - 32, sy - 32, sx + sw + 32, sy + sh + 32)
    shadow = Image.new("RGBA", im.size, (0, 0, 0, 0))
    ImageDraw.Draw(shadow).rounded_rectangle((board[0], board[1] + 22, board[2], board[3] + 22), 46, fill=(0, 0, 0, 180))
    im = Image.alpha_composite(im, shadow.filter(ImageFilter.GaussianBlur(32)))
    d = ImageDraw.Draw(im)
    cy, plug_l = sy + sh // 2, board[0] - 84
    d.rounded_rectangle((plug_l, cy - 106, board[0] + 14, cy + 106), 12, fill=(150, 158, 172), outline=(110, 118, 132), width=3)
    for yy in (cy - 70, cy + 34):
        d.rounded_rectangle((plug_l + 22, yy, plug_l + 58, yy + 36), 5, fill=(24, 30, 42))
    d.rounded_rectangle(board, 46, fill=(27, 34, 48), outline=(52, 62, 82), width=3)
    d.rounded_rectangle((sx - 10, sy - 10, sx + sw + 10, sy + sh + 10), 24, fill=(5, 7, 11))
    s = shot(hero, sw)
    im.paste(s, (sx, sy), rounded(s, 16))

    # 三种风格
    d = ImageDraw.Draw(im)
    tw, gap = 200, 20
    ty, tx0 = board[3] + 56, board[2] - (3 * tw + 2 * gap)
    for i, (n, lab) in enumerate(zip(("home.png", "style-a-monitor.png", "style-c-monitor.png"), t["styles"])):
        s = shot(scr_dir / n, tw)
        x = tx0 + i * (tw + gap)
        d.rounded_rectangle((x - 2, ty - 2, x + tw + 2, ty + s.height + 2), 10, outline=(52, 62, 82), width=2)
        im.paste(s, (x, ty), rounded(s, 9))
        d = ImageDraw.Draw(im)
        d.text((x + tw // 2, ty + s.height + 38), lab, font=ud.sans(24, 500), fill=(170, 180, 197), anchor="ms")

    # 左栏文字
    x0 = SAFE_L
    fc = ud.sans(22 if lang == "en" else 24, 500)
    cw = d.textlength(t["chip"], font=fc) + 40
    chip = Image.new("RGBA", im.size, (0, 0, 0, 0))
    ImageDraw.Draw(chip).rounded_rectangle((x0, 282, x0 + cw, 326), 22, fill=(92, 203, 255, 30), outline=(92, 203, 255, 200), width=2)
    im = Image.alpha_composite(im, chip)
    d = ImageDraw.Draw(im)
    d.text((x0 + 20, 312), t["chip"], font=fc, fill=(150, 220, 255), anchor="ls")
    d.text((x0, 440), t["title"], font=ud.sans(t["title_px"], 700), fill=(241, 244, 248), anchor="ls")
    ft = ud.sans(t["tag_px"], 700)
    a, b = t["tag"]
    d.text((x0, 525), a, font=ft, fill=(241, 244, 248), anchor="ls")
    if t["tag_lines"] == 1:
        gradient_text(im, (int(x0 + d.textlength(a, font=ft)), 525), b, ft)
    else:
        gradient_text(im, (x0, 525 + int(t["tag_px"] * 1.45)), b, ft)
    d = ImageDraw.Draw(im)
    lf = ud.sans(t["line_px"], 400)
    y0 = 640 if t["tag_lines"] == 1 else 700
    for i, line in enumerate(t["lines"]):
        d.text((x0, y0 + i * (t["line_px"] + 21)), line, font=lf, fill=(170, 180, 197), anchor="ls")
    d.text((x0, 880 if lang == "en" else 830), "keyling.dev", font=ud.sans(30, 600), fill=(92, 203, 255), anchor="ls")

    right = max([x0 + cw] + [x0 + d.textlength(line, font=lf) for line in t["lines"]])
    if right > plug_l - 10:
        raise SystemExit(f"左栏文字右端 {right:.0f} 碰到插头（{plug_l}）：缩短文字或调小字号")
    out.parent.mkdir(parents=True, exist_ok=True)
    im.convert("RGB").save(out, optimize=True)
    print(f"{out}（左栏右端 {right:.0f}，插头 {plug_l}）")


if __name__ == "__main__":
    main()
