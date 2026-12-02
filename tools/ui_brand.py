"""标志与开机画面样张（2026-12-02 站长：把标志、开机画面在三种风格里统一）。

标志改良：圆角渐变方块 → **键帽**（顶面 + 侧裙，扣「键」）；四角星从角落挪到 K 上斜笔的延长线上，
像 K 发出的灵光（扣「灵」）。同一个形状三种画法：
  B 柔光（默认、官网）：冰蓝 → 靛紫渐变键帽，白色 K 与星芒
  A 极简：白色键帽、深色 K
  C 仪器：薄荷绿线描
开机画面三种风格同一版式（系统页「一套版式三套样式」，docs/ui-arch.md 第 0.1 节）。

用法（仓库根目录）：uv run --with pillow python tools/ui_brand.py
输出 out/ui/brand/：logo-sheet.png（标志各尺寸对照，含现行标志）、boot-A/B/C.png（320×172，推设备用）、
boot-B.gif（B 的开机动效，2 倍）、boot-B-NN.png（动效分帧，推设备逐帧看）。
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ui_directions as ud  # noqa: E402
from ui_directions import Canvas, W, H, rgb, mix, sans, mono  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "out" / "ui" / "brand"
SS = 4
U = 48                     # 标志的设计网格：48 × 48

ICE, VIO = 0x5CCBFF, 0xA397FF   # 官网深色主题的两个主色


def diag_grad(n: int, c0: int, c1: int) -> Image.Image:
    """n × n 的左上 → 右下渐变。"""
    g = Image.new("RGBA", (n, n))
    px = g.load()
    for y in range(n):
        for x in range(n):
            px[x, y] = rgb(mix(c0, c1, (x + y) / (2 * n - 2)))
    return g


_grad_cache: dict = {}


def star_pts(cx, cy, r, ri, rot=0.0):
    pts = []
    for i in range(8):
        a = math.radians(rot + i * 45 - 90)
        rr = r if i % 2 == 0 else ri
        pts.append((cx + rr * math.cos(a), cy + rr * math.sin(a)))
    return pts


def mark(size: int, style: str, spark: float = 1.0, rot: float = 0.0, press: float = 0.0) -> Image.Image:
    """标志：size × size 的 RGBA。spark 0–1 星芒大小，rot 星芒转角（度），press 0–1 键帽按下。"""
    n = size * SS
    u = n / U
    L = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    d = ImageDraw.Draw(L)
    dy = press * 2.2                                  # 按下：顶面下沉
    body = (0, 0, n - 1, n - 1)
    face = (4 * u, (3 + dy) * u, 44 * u, (40 + dy) * u)

    def rr_mask(box, r):
        m = Image.new("L", (n, n), 0)
        ImageDraw.Draw(m).rounded_rectangle(box, r * u, fill=255)
        return m

    if style == "B":
        key = (n, "B")
        if key not in _grad_cache:
            _grad_cache[key] = (diag_grad(n, mix(ICE, 0x173A8C, 0.5), mix(VIO, 0x2B1F7A, 0.5)),
                                diag_grad(n, mix(ICE, 0xFFFFFF, 0.06), VIO))
        skirt, top = _grad_cache[key]
        L.paste(skirt, (0, 0), rr_mask(body, 13))
        L.paste(top, (0, 0), rr_mask(face, 10))
        # 顶面上沿一道细亮边（单独一层再叠，直接画半透明会把底下的像素换掉）
        hl = Image.new("RGBA", (n, n), (0, 0, 0, 0))
        ImageDraw.Draw(hl).rounded_rectangle((face[0] + 7 * u, face[1] + 0.7 * u, face[2] - 7 * u, face[1] + 1.5 * u),
                                             u, fill=rgb(0xFFFFFF, 110))
        L.alpha_composite(hl)
        ink, ink_a = 0xFFFFFF, 255
    elif style == "A":
        d.rounded_rectangle(body, 13 * u, fill=rgb(0x3A3A3C))
        d.rounded_rectangle(face, 10 * u, fill=rgb(0xF4F4F2))
        ink, ink_a = 0x0A0A0B, 255
    else:   # C 线描
        d.rounded_rectangle((1 * u, 1 * u, n - 1 - u, n - 1 - u), 13 * u, outline=rgb(ud.C_ACC), width=int(2 * u))
        d.rounded_rectangle(face, 10 * u, outline=rgb(ud.C_ACC, 110), width=int(1.3 * u))
        ink, ink_a = ud.C_ACC, 255

    sw = (4.4 if style != "C" else 3.6) * u
    k = [((16.5, 12.5), (16.5, 33)), ((18, 24.5), (27.5, 15)), ((21.5, 21.5), (30, 33))]
    for (x0, y0), (x1, y1) in k:
        d.line((x0 * u, (y0 + dy) * u, x1 * u, (y1 + dy) * u), fill=rgb(ink, ink_a), width=int(sw))
        for (x, y) in ((x0, y0), (x1, y1)):   # 圆头
            r = sw / 2
            d.ellipse((x * u - r, (y + dy) * u - r, x * u + r, (y + dy) * u + r), fill=rgb(ink, ink_a))
    if spark > 0:   # 星芒：在上斜笔的延长线上
        cx, cy = 33.5 * u, (9.5 + dy) * u
        d.polygon(star_pts(cx, cy, 5.2 * u * spark, 1.35 * u * spark, rot), fill=rgb(ink, ink_a))
    return L.resize((size, size), Image.LANCZOS)


def mark_old(size: int) -> Image.Image:
    """现行标志（site/public/favicon.svg 的画法），对照用。"""
    n = size * SS
    u = n / 42
    L = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    m = Image.new("L", (n, n), 0)
    ImageDraw.Draw(m).rounded_rectangle((0, 0, n - 1, n - 1), 12 * u, fill=255)
    L.paste(diag_grad(n, 0x4CC9FF, 0x8B7CFF), (0, 0), m)
    d = ImageDraw.Draw(L)
    hl = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    ImageDraw.Draw(hl).rounded_rectangle((2 * u, 1.5 * u, 40 * u, 19.5 * u), 10 * u, fill=(255, 255, 255, 77))
    L.alpha_composite(hl)
    P = lambda x, y: ((x + 21) * u, (y + 21) * u)  # noqa: E731
    sw = int(4.2 * u)
    for a, b in (((-7, -10), (-7, 10)), ((-6, 2), (6, -10)), ((-2.5, -1.5), (7, 10))):
        d.line((*P(*a), *P(*b)), fill=(255, 255, 255, 255), width=sw)
        for p in (a, b):
            x, y = P(*p)
            d.ellipse((x - sw / 2, y - sw / 2, x + sw / 2, y + sw / 2), fill=(255, 255, 255, 255))
    d.polygon([P(x, y) for x, y in ((11.5, -14.5), (12.35, -11.35), (15.5, -10.5), (12.35, -9.65), (11.5, -6.5),
                                     (10.65, -9.65), (7.5, -10.5), (10.65, -11.35))], fill=(255, 255, 255, 255))
    return L.resize((size, size), Image.LANCZOS)


# ---------------- 开机画面（三种风格同一版式） ----------------
STY = {
    "B": dict(bg=ud.b_bg, t1=ud.B_T1, t2=ud.B_T2, t3=ud.B_T3, bar=(ICE, VIO), track=(0xFFFFFF, 26)),
    "A": dict(bg=lambda: Canvas(ud.A_BG), t1=ud.A_T1, t2=ud.A_T2, t3=ud.A_T3, bar=(ud.A_T1, ud.A_T1),
              track=(0xFFFFFF, 30)),
    "C": dict(bg=ud.c_bg, t1=ud.C_T1, t2=ud.C_T2, t3=ud.C_T3, bar=(ud.C_ACC, ud.C_ACC), track=(ud.C_T3, 255)),
}


def boot(style: str, t: float = 99.0) -> Image.Image:
    """t 是开机动效的时刻（秒）；默认取动效结束后的静止画面。
    0–0.35 键帽淡入放大，0.35–0.55 按下回弹，0.45–0.8 星芒弹出旋转，0.6–0.95 字标上移淡入，0.9–1.15 底行淡入。"""
    s = STY[style]
    c = s["bg"]()
    ease = lambda x: 1 - (1 - max(0.0, min(1.0, x))) ** 3          # noqa: E731
    k_in = ease(t / 0.35)
    press = math.sin(math.pi * max(0.0, min(1.0, (t - 0.35) / 0.2))) if 0.35 <= t <= 0.55 else 0.0
    sp = max(0.0, min(1.0, (t - 0.45) / 0.35))
    spark = 0.0 if sp <= 0 else (1.25 * math.sin(sp * math.pi / 2 * 1.2) if sp < 0.75 else 1.0 + 0.25 * (1 - sp) / 0.25)
    rot = 45 * (1 - ease(sp))
    w_in = ease((t - 0.6) / 0.35)
    f_in = ease((t - 0.9) / 0.25)

    size = round(56 * (0.88 + 0.12 * k_in))
    mk = mark(size, style, spark=min(spark, 1.3), rot=rot, press=press)
    if k_in < 1:
        mk.putalpha(mk.getchannel("A").point(lambda v: int(v * k_in)))
    cx, cy = W // 2, 58
    if style == "B" and k_in > 0:   # 键帽下面一团淡淡的同色光
        c.glow(cx, cy + 18, 34, VIO, int(70 * k_in), 16)
    c.im.alpha_composite(mk, (cx - size // 2, cy - size // 2))

    if w_in > 0:
        a = int(255 * w_in)
        yb = 116 + round(6 * (1 - w_in))
        if style == "C":
            f1, f2 = sans(24, 500), mono(24, 400)
            w1, w2 = c.width("键灵", f1), c.width("KEYLING", f2, 3)
            x0 = cx - (w1 + 12 + w2) / 2
            c.text(x0, yb, "键灵", f1, s["t1"], a)
            c.text(x0 + w1 + 12, yb, "KEYLING", f2, ud.C_ACC, a, track=3)
        else:
            f1, f2 = sans(32, 600 if style == "B" else 500), sans(24, 400 if style == "B" else 300)
            w1, w2 = c.width("键灵", f1), c.width("Keyling", f2)
            x0 = cx - (w1 + 10 + w2) / 2
            c.text(x0, yb, "键灵", f1, s["t1"], a)
            c.text(x0 + w1 + 10, yb, "Keyling", f2, s["t2"], a)

    if f_in > 0:
        a = int(255 * f_in)
        if style == "C":
            c.text(16, 150, "[BOOT] 进入恢复", sans(20, 400), s["t2"], a)
            c.text(304, 150, "v0.1.0", mono(20), s["t3"], a, anchor="rs")
        else:
            hint = s["t2"] if style == "A" else s["t3"]
            c.text(16, 150, "按 BOOT 进入恢复", sans(20, 400), hint, a)
            c.text(304, 150, "0.1.0", sans(20, 400), hint, a, anchor="rs")
        pct = 0.62     # 开机提示的倒计时（样张取一个中间值）
        tc, ta = s["track"]
        if style == "C":
            def seg(d, k):
                for i in range(36):
                    x = 16 + i * 8
                    d.rectangle((x * k, 160 * k, (x + 5) * k, 164 * k),
                                fill=rgb(ud.C_ACC if i < 36 * pct else ud.C_T3, a))
            c.shape(seg)
        else:
            c.shape(lambda d, k: d.rounded_rectangle((16 * k, 160 * k, 304 * k, 163 * k), 2 * k, fill=rgb(tc, ta * a // 255)))
            b0, b1 = s["bar"]

            def bar(d, k):
                x1 = 16 + 288 * pct
                for i in range(int(16 * k), int(x1 * k)):
                    tt = (i / k - 16) / (288 * pct)
                    d.line((i, 160 * k, i, 163 * k), fill=rgb(mix(b0, b1, tt), a))
            c.shape(bar)
    return c.im


def label(d, x, y, s, f, col=(220, 220, 224)):
    d.text((x, y), s, font=f, fill=col, anchor="ls")


def logo_sheet():
    """标志对照：上面一行现行与新标志并排，下面三行三种风格各尺寸 + 字标。"""
    SW, SH = 1240, 900
    S = Image.new("RGB", (SW, SH), (26, 26, 28))
    d = ImageDraw.Draw(S)
    f = sans(24, 500)
    fs = sans(20, 400)
    label(d, 40, 50, "现行（favicon.svg）", f)
    label(d, 420, 50, "改良：键帽 + 星芒长在 K 的上斜笔上", f)
    bg_dark = Image.new("RGBA", (340, 170), rgb(0x0A0E15))
    S.paste(bg_dark.convert("RGB"), (40, 70))
    S.paste(bg_dark.convert("RGB"), (420, 70))
    for img, x in ((mark_old(128), 40), (mark("B", 128) if False else mark(128, "B"), 420)):
        S.paste(img, (x + 106, 91), img)
    label(d, 800, 110, "· 顶面 + 侧裙：一颗键帽（键）", fs)
    label(d, 800, 145, "· 星芒在上斜笔延长线上：K 发出的灵光（灵）", fs)
    label(d, 800, 180, "· 同一形状三种画法，小到 18 px 仍可辨", fs)
    label(d, 800, 215, "· 去掉镜面高光，单色也成立", fs)

    rows = [("B 柔光（默认、官网）", "B", 0x0A0E15), ("A 极简", "A", ud.A_BG), ("C 仪器", "C", ud.C_BG)]
    y = 290
    for name, st, bgc in rows:
        label(d, 40, y, name, f)
        strip = Image.new("RGBA", (1160, 170), rgb(bgc))
        x = 20
        for sz in (128, 56, 42, 24, 18):
            m = mark(sz, st)
            strip.alpha_composite(m, (x, 85 - sz // 2))
            x += sz + 36
        # 字标
        cv = Canvas(bgc)
        cv.im = strip
        if st == "C":
            cv.text(x + 10, 98, "键灵", sans(32, 500), ud.C_T1)
            cv.text(x + 84, 98, "KEYLING", mono(30, 400), ud.C_ACC, track=4)
        else:
            cv.text(x + 10, 98, "键灵", sans(40, 600 if st == "B" else 500), STY[st]["t1"])
            cv.text(x + 100, 98, "Keyling", sans(30, 400 if st == "B" else 300), STY[st]["t2"])
        S.paste(strip.convert("RGB"), (40, y + 14))
        y += 200
    S.save(OUT / "logo-sheet.png")


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    logo_sheet()
    for st in ("B", "A", "C"):
        boot(st).convert("RGB").save(OUT / f"boot-{st}.png")
    # B 的开机动效：30 帧/秒，1.3 秒
    frames = [boot("B", i / 30).convert("RGB") for i in range(40)]
    big = [fr.resize((W * 2, H * 2), Image.LANCZOS) for fr in frames]
    big[0].save(OUT / "boot-B.gif", save_all=True, append_images=big[1:] + [big[-1]] * 30, duration=33, loop=0)
    for i in (6, 13, 18, 24, 39):
        frames[i].save(OUT / f"boot-B-{i:02d}.png")
    # 三种风格的开机画面拼一张，便于对照
    sc = 2
    sheet = Image.new("RGB", (3 * W * sc + 4 * 16, H * sc + 2 * 16 + 34), (28, 28, 30))
    d = ImageDraw.Draw(sheet)
    for i, st in enumerate(("B", "A", "C")):
        x = 16 + i * (W * sc + 16)
        d.text((x, 40), {"B": "B 柔光（默认）", "A": "A 极简", "C": "C 仪器"}[st], font=sans(22, 500),
               fill=(230, 230, 230), anchor="ls")
        sheet.paste(Image.open(OUT / f"boot-{st}.png").resize((W * sc, H * sc), Image.NEAREST), (x, 50))
    sheet.save(OUT / "boot-sheet.png")
    print("样张：", OUT)


if __name__ == "__main__":
    main()
