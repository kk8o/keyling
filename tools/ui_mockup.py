"""系统界面样张：按真实像素（320×172）画新设计的各页，供站长在电脑上看、再用 `stick preview` 推到设备上整屏看。

字体与设备同源（Noto Sans SC 可变字体，tools/fontsrc.py 找），形状 4 倍超采样再缩小（近似 LVGL 的抗锯齿），
文字按基线定位、原尺寸直接画（近似 lv_font_conv 4 bpp）。设计令牌（颜色、圆角、字号）就是固件要照抄的值。

用法（仓库根目录）：uv run --with pillow python tools/ui_mockup.py
输出 out/ui/：各页 PNG（原尺寸，推设备用）、sheet.png（2 倍拼版）、motion.gif（2 倍动效演示）。
--crystal 是现行样式（out/ui/crystal/）；加 --lang en 画英文界面（out/ui/crystal-en/），文字与固件的
L("中文", "English") 同值（docs/interfaces.md 第 4 节「界面语言」，英文名照 site/i18n/glossary.md「界面文字」）。
04c / 04d 是还没人选过语言时的配网页（中英都显示，两种语言下一样）。
"""
from __future__ import annotations

import math
import re
import sys
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fontsrc import find_src_font  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "out" / "ui"
GLASS = "--glass" in sys.argv          # 玻璃拟态：极光底 + 磨砂卡片
CRYSTAL = "--crystal" in sys.argv      # 水晶按钮：干净深色底，元素本身有立体高光
LANG = sys.argv[sys.argv.index("--lang") + 1] if "--lang" in sys.argv else "zh"
EN = LANG == "en"
if LANG not in ("zh", "en"):
    sys.exit("--lang 只认 zh / en")
if GLASS:
    OUT = OUT / "glass"
elif CRYSTAL:
    OUT = OUT / "crystal"
if EN:
    OUT = OUT.with_name(OUT.name + "-en") if OUT.name != "ui" else OUT / "en"


def T(zh: str, en: str) -> str:
    """同固件的 L(zh, en)：按 --lang 取一句。"""
    return en if EN else zh

def load_tokens() -> dict[str, int]:
    """设计令牌：解析固件的 components/stick_ui/src/ui_tokens.def（唯一来源），名字 → 默认值。"""
    src = (ROOT / "components" / "stick_ui" / "src" / "ui_tokens.def").read_text(encoding="utf-8")
    row = re.compile(r'^UI_TOKEN\(\s*(\w+)\s*,\s*\w+\s*,\s*([^,]+?)\s*,\s*"', re.M)
    tok = {m[1]: int(m[2], 0) for m in row.finditer(src)}
    if len(tok) < 20:
        sys.exit("ui_tokens.def 里没找到足够的令牌")
    return tok


TOK = load_tokens()
CARD_C = TOK["card"]                    # 水晶卡片本色（中性石板蓝）
W, H, BAR = 320, 172, 24
SS = 4

# ---------------- 设计令牌（ui_tokens.def；水晶画法 crystal() 的比例是样张自己的近似，不读令牌） ----------------
BG_TOP, BG_BOT = TOK["bg_top"], TOK["bg_bot"]     # 底：竖向渐变
SURF, SURF2, LINE = TOK["surf"], TOK["surf2"], TOK["line"]
T1, T2, T3 = TOK["t1"], TOK["t2"], TOK["t3"]
INK = TOK["ink"]                        # 亮色水晶上的深字
ACCENT, ACCENT2 = TOK["accent"], TOK["accent2"]   # 冰蓝 → 靛紫
OK, AMBER, RED = TOK["ok"], TOK["amber"], TOK["red"]
TOAST, GROOVE = TOK["toast"], TOK["groove"]       # 提示条本色、进度管凹槽底
R_CARD, R_SMALL = TOK["r_card"], TOK["r_small"]
M = 12                                  # 页边距
# 极光色块：中心、半径、颜色、不透明度
AURORA = [(20, 14, 78, 0x2E56E8, 150), (304, 166, 92, 0x6A36E0, 160),
          (258, 10, 46, 0x0AA6E0, 120), (70, 176, 52, 0x089C8C, 105)]
GLASS_DARK, GLASS_FILL, GLASS_EDGE, GLASS_HI = 70, 18, 60, 140
if GLASS:                               # 玻璃上的次要文字要亮一档才看得清
    T2, T3 = 0xC0C9D8, 0x8C97AC   # 白色叠加、描边、顶边高光的不透明度（0–255）


def rgb(c: int, a: int = 255) -> tuple:
    return (c >> 16 & 255, c >> 8 & 255, c & 255, a)


def mix(a: int, b: int, t: float) -> int:
    ca, cb = rgb(a), rgb(b)
    return sum(round(ca[i] + (cb[i] - ca[i]) * t) << (16 - 8 * i) for i in range(3))


def tint(c: int, t: float, base: int = SURF) -> int:
    """c 按 t 混到 base 上（做浅色底）。"""
    return mix(base, c, t)


_fonts: dict = {}


def font(size: int, wght: int = 500) -> ImageFont.FreeTypeFont:
    k = (size, wght)
    if k not in _fonts:
        f = ImageFont.truetype(str(find_src_font()), size)
        f.set_variation_by_axes([wght])
        _fonts[k] = f
    return _fonts[k]


class Canvas:
    def __init__(self, bg: bool = True):
        self.im = Image.new("RGBA", (W, H), rgb(0))
        if bg:
            if GLASS:
                self.aurora()
            else:
                self.vgrad(0, 0, W, H, BG_TOP, BG_BOT)
        # 磨砂用的底：只有背景、没有内容的模糊副本（设备上开机算一次放 PSRAM）
        self.bgblur = self.im.filter(ImageFilter.GaussianBlur(14)) if GLASS else None

    def aurora(self):
        """极光底：深色渐变上压几团大而软的色块（设备上开机按同样参数生成，不占 flash）。"""
        self.vgrad(0, 0, W, H, 0x0B0E1C, 0x05060C)
        for cx, cy, r, col, a in AURORA:
            self.circle(cx, cy, r, fill=col, a=a, blur=r * 0.24)

    # ---- 基础 ----
    def _layer(self, box, draw_fn, blur: float = 0, opacity: float = 1.0):
        x0, y0, x1, y1 = [int(math.floor(v)) for v in box[:2]] + [int(math.ceil(v)) for v in box[2:]]
        pad = int(blur * 3) + 2
        x0, y0, x1, y1 = x0 - pad, y0 - pad, x1 + pad, y1 + pad
        w, h = x1 - x0, y1 - y0
        L = Image.new("RGBA", (w * SS, h * SS), (0, 0, 0, 0))
        d = ImageDraw.Draw(L)
        P = lambda x, y: ((x - x0) * SS, (y - y0) * SS)  # noqa: E731
        draw_fn(d, P, L)
        L = L.resize((w, h), Image.LANCZOS)
        if blur:
            L = L.filter(ImageFilter.GaussianBlur(blur))
        if opacity < 1:
            a = L.getchannel("A").point(lambda v: int(v * opacity))
            L.putalpha(a)
        self.im.alpha_composite(L, (x0, y0))

    def vgrad(self, x, y, w, h, c0, c1, radius=0, opacity=1.0):
        g = Image.new("RGBA", (1, h))
        for i in range(h):
            g.putpixel((0, i), rgb(mix(c0, c1, i / max(1, h - 1))))
        g = g.resize((w, h))
        self._paste_masked(g, x, y, w, h, radius, opacity)

    def hgrad(self, x, y, w, h, c0, c1, radius=0, opacity=1.0):
        g = Image.new("RGBA", (w, 1))
        for i in range(w):
            g.putpixel((i, 0), rgb(mix(c0, c1, i / max(1, w - 1))))
        g = g.resize((w, h))
        self._paste_masked(g, x, y, w, h, radius, opacity)

    def _paste_masked(self, g, x, y, w, h, radius, opacity):
        m = Image.new("L", (w * SS, h * SS), 0)
        ImageDraw.Draw(m).rounded_rectangle((0, 0, w * SS - 1, h * SS - 1), radius * SS, fill=int(255 * opacity))
        m = m.resize((w, h), Image.LANCZOS)
        g = g.copy()
        g.putalpha(m)
        self.im.alpha_composite(g, (int(x), int(y)))

    def rrect(self, x, y, w, h, r, fill=None, outline=None, width=1, a=255, blur=0, opacity=1.0):
        def fn(d, P, L):
            d.rounded_rectangle((*P(x, y), *P(x + w, y + h)), r * SS,
                                fill=rgb(fill, a) if fill is not None else None,
                                outline=rgb(outline, a) if outline is not None else None, width=int(width * SS))
        self._layer((x, y, x + w, y + h), fn, blur, opacity)

    def circle(self, cx, cy, r, fill=None, outline=None, width=1, a=255, blur=0, opacity=1.0):
        def fn(d, P, L):
            d.ellipse((*P(cx - r, cy - r), *P(cx + r, cy + r)), fill=rgb(fill, a) if fill is not None else None,
                      outline=rgb(outline, a) if outline is not None else None, width=int(width * SS))
        self._layer((cx - r, cy - r, cx + r, cy + r), fn, blur, opacity)

    def arc(self, cx, cy, r, a0, a1, width, color, color2=None, caps=True, opacity=1.0):
        """角度：0 = 12 点，顺时针。color2 给了就沿弧渐变。"""
        def fn(d, P, L):
            steps = max(2, int(abs(a1 - a0) / 2))
            for i in range(steps):
                t0, t1 = a0 + (a1 - a0) * i / steps, a0 + (a1 - a0) * (i + 1) / steps
                c = mix(color, color2, i / steps) if color2 is not None else color
                d.arc((*P(cx - r, cy - r), *P(cx + r, cy + r)), t0 - 90, t1 - 90 + 0.6, fill=rgb(c), width=int(width * SS))
            if caps:
                for ang, c in ((a0, color), (a1, color2 if color2 is not None else color)):
                    px = cx + (r - width / 2) * math.sin(math.radians(ang))
                    py = cy - (r - width / 2) * math.cos(math.radians(ang))
                    d.ellipse((*P(px - width / 2, py - width / 2), *P(px + width / 2, py + width / 2)), fill=rgb(c))
        self._layer((cx - r, cy - r, cx + r, cy + r), fn, 0, opacity)

    def lines(self, pts, width, color, a=255, closed=False):
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]

        def fn(d, P, L):
            q = [P(*p) for p in pts] + ([P(*pts[0])] if closed else [])
            d.line(q, fill=rgb(color, a), width=int(width * SS), joint="curve")
            for p in (q if not closed else []):
                pass
            for p in (q[0], q[-1]):
                rr = width * SS / 2
                d.ellipse((p[0] - rr, p[1] - rr, p[0] + rr, p[1] + rr), fill=rgb(color, a))
        self._layer((min(xs) - width, min(ys) - width, max(xs) + width, max(ys) + width), fn)

    # ---- 文字（按基线；anchor l / m / r） ----
    def text(self, x, base, s, size, color, wght=500, anchor="l", a=255):
        f = font(size, wght)
        d = ImageDraw.Draw(self.im)
        d.text((x, base), s, font=f, fill=rgb(color, a), anchor={"l": "ls", "m": "ms", "r": "rs"}[anchor])

    @staticmethod
    def tw(s, size, wght=500) -> int:
        return int(font(size, wght).getlength(s))

    # ---- 图标（24 格线性图标，线宽 2） ----
    def icon(self, name, cx, cy, size, color, level=3, dim=T3, stroke=2.0):
        k = size / 24
        sw = stroke * k * (1.15 if size <= 20 else 1.0)
        X = lambda u: cx + (u - 12) * k  # noqa: E731
        Y = lambda v: cy + (v - 12) * k  # noqa: E731

        def ln(*uv, c=color):
            self.lines([(X(u), Y(v)) for u, v in uv], sw, c)

        def ar(u, v, r, a0, a1, c=color):
            self.arc(X(u), Y(v), r * k + sw / 2, a0, a1, sw, c)

        if name == "wifi":
            for i, r in enumerate((4.5, 9, 13.5)):
                ar(12, 19.5, r, -48, 48, c=color if level > i else dim)
            self.circle(X(12), Y(19.5), 1.9 * k, fill=color if level > 0 else dim)
        elif name in ("lock", "unlock"):
            self.rrect(X(5), Y(11), 14 * k, 10 * k, 2.5 * k, outline=color, width=sw)
            if name == "lock":
                ar(12, 11, 5, -90, 90)
                ln((7, 11), (7, 8.6))
                ln((17, 11), (17, 8.6))
            else:
                ar(12, 8, 5, -90, 90)
                ln((17, 8), (17, 11))
            self.circle(X(12), Y(16), 1.4 * k, fill=color)
        elif name == "keyboard":
            self.rrect(X(2.5), Y(5.5), 19 * k, 13 * k, 2.5 * k, outline=color, width=sw)
            for u in (7, 10.3, 13.7, 17):
                self.circle(X(u), Y(9.6), 0.95 * k, fill=color)
            ln((8, 14.3), (16, 14.3))
        elif name == "download":
            ln((12, 3.5), (12, 14.5))
            ln((7.5, 10), (12, 14.5), (16.5, 10))
            ln((4, 16), (4, 19.5), (20, 19.5), (20, 16))
        elif name == "refresh":
            ar(12, 12, 7.5, 30, 300)
            ln((19, 3.8), (19, 8.7), (14.2, 8.7))
        elif name == "power":
            ar(12, 13, 8, 40, 320)
            ln((12, 3), (12, 11))
        elif name == "target":
            self.circle(X(12), Y(12), 8.5 * k, outline=color, width=sw)
            self.circle(X(12), Y(12), 2.6 * k, fill=color)
        elif name == "check":
            ln((5.5, 12.5), (10, 17), (18.5, 7.5))
        elif name == "alert":
            self.lines([(X(12), Y(3.5)), (X(21.5), Y(20)), (X(2.5), Y(20)), (X(12), Y(3.5))], sw, color)
            ln((12, 9.5), (12, 14))
            self.circle(X(12), Y(17.2), 1.2 * k, fill=color)
        elif name == "stop":
            self.rrect(X(7), Y(7), 10 * k, 10 * k, 2 * k, fill=color)
        elif name == "globe":
            self.circle(X(12), Y(12), 9 * k, outline=color, width=sw)
            ln((3.5, 12), (20.5, 12))
            self.lines([(X(12), Y(3)), (X(15.5), Y(12)), (X(12), Y(21))], sw, color)
            self.lines([(X(12), Y(3)), (X(8.5), Y(12)), (X(12), Y(21))], sw, color)
        elif name == "mouse":
            self.rrect(X(6), Y(3), 12 * k, 18 * k, 6 * k, outline=color, width=sw)
            ln((12, 6.5), (12, 9.5))
        elif name == "bolt":
            self.lines([(X(13), Y(2.5)), (X(5.5), Y(13.5)), (X(11.5), Y(13.5)), (X(10.5), Y(21.5)),
                        (X(18.5), Y(10.5)), (X(12.5), Y(10.5)), (X(13), Y(2.5))], sw, color)
        elif name == "gamepad":   # 手柄（USB 模式 xinput，12-09 样张 out/ui/xinput/）：机身 = 圆角横条 ∪ 两个握把，描边取外轮廓
            q = 4                                         # 4 倍画好再缩，描边 = 机身 − 腐蚀后的机身
            n = max(1, round(size * q))
            body = Image.new("L", (n, n), 0)
            d = ImageDraw.Draw(body)
            u = n / 24
            d.rounded_rectangle([2 * u, 6.5 * u, 22 * u, 15 * u], radius=4.2 * u, fill=255)
            for gx in (6.6, 17.4):
                d.ellipse([(gx - 4.4) * u, 10.4 * u, (gx + 4.4) * u, 19.2 * u], fill=255)
            w = max(1, round(sw * q / 2))
            a = ImageChops.subtract(body, body.filter(ImageFilter.MinFilter(2 * w + 1)))
            d = ImageDraw.Draw(a)
            lw = max(1, round(sw * q * 0.95))
            d.line([5.6 * u, 10.8 * u, 9.6 * u, 10.8 * u], fill=255, width=lw)   # 十字键
            d.line([7.6 * u, 8.8 * u, 7.6 * u, 12.8 * u], fill=255, width=lw)
            r = 1.15 * u
            for bx, by in ((15.4, 10.0), (17.6, 12.0)):                          # 两个按键
                d.ellipse([bx * u - r, by * u - r, bx * u + r, by * u + r], fill=255)
            a = a.resize((size, size), Image.LANCZOS)
            col = Image.new("RGBA", (size, size), ((color >> 16) & 255, (color >> 8) & 255, color & 255, 0))
            col.putalpha(a)
            self.im.alpha_composite(col, (round(cx - size / 2), round(cy - size / 2)))


# ---------------- 部件 ----------------
def status_bar(c: Canvas, name="stick-cb1fd4", wifi=3, hid=None, ota=None, badge=None, name_color=T2):
    """状态栏：不铺底，左名字，右图标（从右往左：Wi-Fi、HID、待确认）。"""
    x = M
    if badge:
        bw = Canvas.tw(badge, 20) + 14
        if CRYSTAL:
            crystal(c, x, 2, bw, 21, 10.5, AMBER, glow=0.35)
            c.text(x + bw / 2, 19, badge, 20, on_text(AMBER), anchor="m")
        else:
            c.rrect(x, 3, bw, 19, 9.5, fill=tint(AMBER, 0.22), outline=tint(AMBER, 0.55))
            c.text(x + bw / 2, 19, badge, 20, AMBER, anchor="m")
        x += bw + 8
    c.text(x, 19, name, 20, name_color)
    rx = W - M - 9
    c.icon("wifi", rx, 12, 18, ACCENT if wifi else T3, level=wifi)
    rx -= 26
    if hid:
        col = AMBER
        c.icon("unlock" if hid == "armed" else "keyboard", rx, 12, 18, col)
        rx -= 26
    if ota is not None:
        pw = Canvas.tw(f"{ota}s", 20) + 30
        c.rrect(rx - pw + 9, 3, pw, 19, 9.5, fill=tint(ACCENT, 0.18))
        c.icon("refresh", rx - pw + 21, 12.5, 14, ACCENT, stroke=2.2)
        c.text(rx + 3, 19, f"{ota}s", 20, ACCENT, anchor="r")


def glass(c: Canvas, x, y, w, h, r=R_CARD, tint_c=None, tint_a=0, fill_a=GLASS_FILL, opacity=1.0, edge=None):
    """磨砂玻璃：投影 + 背景模糊副本裁一块 + 白色薄层 + 发丝描边 + 顶边高光。"""
    xi, yi, w, h = int(round(x)), int(round(y)), int(w), int(h)
    c.rrect(xi + 2, yi + 5, w - 4, h, r, fill=0x000000, a=150, blur=7, opacity=opacity)
    crop = c.bgblur.crop((xi, yi, xi + w, yi + h))
    c._paste_masked(crop, xi, yi, w, h, r, opacity)
    c.rrect(xi, yi, w, h, r, fill=0x080A14, a=GLASS_DARK, opacity=opacity)
    c.rrect(xi, yi, w, h, r, fill=0xFFFFFF, a=fill_a, opacity=opacity)
    if tint_c is not None:
        c.rrect(xi, yi, w, h, r, fill=tint_c, a=tint_a, opacity=opacity)
    c.rrect(xi, yi, w, h, r, outline=edge if edge is not None else 0xFFFFFF,
            a=GLASS_EDGE if edge is None else 200, width=1, opacity=opacity)
    c.hgrad(xi + r, yi, max(2, w - 2 * r), 1, 0xFFFFFF, 0xFFFFFF, opacity=opacity * GLASS_HI / 255)


def agrad(c: Canvas, x, y, w, h, color, a0, a1, r):
    """竖向透明度渐变（顶 a0 → 底 a1），圆角遮罩。"""
    xi, yi = int(round(x)), int(round(y))
    w, h = max(1, int(round(w))), max(1, int(round(h)))
    g = Image.new("RGBA", (1, h))
    for i in range(h):
        g.putpixel((0, i), rgb(color, int(a0 + (a1 - a0) * i / max(1, h - 1))))
    g = g.resize((w, h))
    m = Image.new("L", (w * SS, h * SS), 0)
    ImageDraw.Draw(m).rounded_rectangle((0, 0, w * SS - 1, h * SS - 1), r * SS, fill=255)
    m = m.resize((w, h), Image.LANCZOS)
    g.putalpha(ImageChops.multiply(g.getchannel("A"), m))
    c.im.alpha_composite(g, (xi, yi))


def crystal(c: Canvas, x, y, w, h, r, color, glow=0.5, gloss=1.0, rim=0.6, rim_color=None, refract=True):
    """水晶按钮：同色投光 + 上亮下深的本体 + 底部回光 + 上半截镜面高光 + 亮边。"""
    if glow:
        c.rrect(x + 1, y + 3, w - 2, h, r, fill=color, a=int(150 * glow), blur=max(3, h * 0.15))
    c.vgrad(int(round(x)), int(round(y)), int(round(w)), int(round(h)),
            mix(color, 0xFFFFFF, 0.16), mix(color, 0x000000, 0.42), radius=r)
    if refract:
        c.rrect(x + w * 0.15, y + h * 0.6, w * 0.7, h * 0.34, min(r, h * 0.17),
                fill=mix(color, 0xFFFFFF, 0.35), a=80, blur=max(2, h * 0.12))
    gi = max(1.0, min(2.0, h * 0.06))
    agrad(c, x + gi, y + gi, w - 2 * gi, h * 0.48, 0xFFFFFF, int(150 * gloss), int(22 * gloss), max(1, r - gi))
    c.rrect(x, y, w, h, r, outline=rim_color if rim_color is not None else mix(color, 0xFFFFFF, 0.55),
            a=int(255 * rim), width=1)


def on_text(color: int) -> int:
    """水晶色块上的字：亮色块用深字，暗色块用白字。"""
    r_, g_, b_, _ = rgb(color)
    return INK if (0.299 * r_ + 0.587 * g_ + 0.114 * b_) / 255 > 0.55 else T1


def ball(c: Canvas, cx, cy, r, color, glow=0.6):
    crystal(c, cx - r, cy - r, 2 * r, 2 * r, r, color, glow=glow, rim=0.5, refract=r >= 8)


def card(c: Canvas, x, y, w, h, border=LINE, fill=SURF, r=R_CARD):
    if CRYSTAL:
        base = CARD_C if fill == SURF else mix(fill, 0xFFFFFF, 0.06)
        crystal(c, x, y, w, h, r, base, glow=0, gloss=0.32, rim=0.45 if border == LINE else 0.9,
                rim_color=None if border == LINE else border, refract=False)
        return
    if GLASS:
        tinted = fill != SURF
        glass(c, x, y, w, h, r, tint_c=fill if tinted else None, tint_a=110 if tinted else 0,
              edge=None if border == LINE else border)
        return
    c.vgrad(x, y, w, h, mix(fill, 0xFFFFFF, 0.03), fill, radius=r)
    c.rrect(x, y, w, h, r, outline=border, width=1)


def chip(c: Canvas, x, base, s, color, size=20, fill_t=0.2):
    w = Canvas.tw(s, size) + 16
    if CRYSTAL:
        crystal(c, x, base - 17, w, 22, 11, color, glow=0.45)
        c.text(x + w / 2, base, s, size, on_text(color), anchor="m")
        return w
    c.rrect(x, base - 17, w, 22, 11, fill=tint(color, fill_t))
    c.text(x + w / 2, base, s, size, color, anchor="m")
    return w


def hid_glow(c: Canvas, k: float = 1.0):
    """HID 输出中：四边琥珀色描边 + 向内的柔光（k 0–1 呼吸）。"""
    for i in range(1, 9):
        a = int(110 * k * (1 - i / 9) ** 2)
        c.rrect(i, i, W - 2 * i, H - 2 * i, 12, outline=AMBER, width=1, a=a)
    c.rrect(0, 0, W, H, 12, outline=AMBER, width=1.5, a=int(150 + 105 * k))


# ---------------- 各页 ----------------
def home(c: Canvas, t=0.0, rescue=False):
    status_bar(c, badge=T("恢复模式", "Rescue mode") if rescue else None, wifi=3)
    colon = (int(t * 2) % 2 == 0)
    c.text(M + 2, 84, "14", 48, T1, wght=600)
    x = M + 2 + Canvas.tw("14", 48, 600)
    c.text(x + 2, 80, ":", 48, T1 if colon else T3, wght=600)
    c.text(x + 2 + Canvas.tw(":", 48, 600) + 2, 84, "32", 48, T1, wght=600)
    c.text(W - M - 2, 56, T("12月1日", "Dec 1"), 20, T2, anchor="r")
    c.text(W - M - 2, 80, T("星期一", "Monday"), 20, T3, anchor="r")
    y = 96
    card(c, 10, y, W - 20, 66, border=tint(AMBER, 0.6) if rescue else LINE)
    c.icon("wifi", 30, y + 19, 20, ACCENT)
    c.text(46, y + 28, "192.168.4.31", 24, T1)
    dot_x = W - 24 - Canvas.tw(T("在线", "Online"), 20) - 12   # 同固件：状态点在文字左边 12 px
    if CRYSTAL:
        ball(c, dot_x, y + 19, 5, OK)
    else:
        c.circle(dot_x, y + 19, 4, fill=OK)
        c.circle(dot_x, y + 19, 8, fill=OK, opacity=0.25)
    c.text(W - 24, y + 26, T("在线", "Online"), 20, T2, anchor="r")
    if rescue:
        # 同固件：左「等待推送内核」，右版本；放不下版本（英文）就只留左边
        wait, ver = T("等待推送内核", "Waiting for kernel push"), T("恢复 0.1.0", "Rescue 0.1.0")
        c.text(22, y + 54, wait, 20, AMBER)
        if Canvas.tw(wait, 20) + 12 + Canvas.tw(ver, 20) <= W - 44:
            c.text(W - 22, y + 54, ver, 20, T3, anchor="r")
    else:
        c.text(22, y + 54, "0.1.0", 20, T2)
        c.text(22 + Canvas.tw("0.1.0", 20) + 8, y + 54, "4626a557", 20, T3)
        c.text(W - 22, y + 54, T("运行 0:13", "Up 0:13"), 20, T3, anchor="r")


TOAST_TEXT_W, TOAST_LH = 240, 30       # 同固件：一行放不下折两行（24 号行高 30）


def wrap(s: str, size: int, width: int) -> list:
    """按空格折行（近似 LVGL：放得下就不折；最多两行）。"""
    if Canvas.tw(s, size) <= width:
        return [s]
    words, line = s.split(" "), ""
    for i, wd in enumerate(words):
        cand = (line + " " + wd) if line else wd
        if Canvas.tw(cand, size) > width and line:
            return [line, " ".join(words[i:])]
        line = cand
    return [line]


def toast(c: Canvas, s=None, icon="keyboard", color=AMBER, t=1.0, left=0.6):
    """提示条：底部浮起的胶囊；t 0–1 入场（上浮 + 淡入，带回弹），left 剩余时长比例。"""
    if s is None:
        s = T("HID 已急停 · 主机", "Emergency stop · Host")
    e = 1 - (1 - min(1, t)) ** 3
    over = math.sin(min(1, t) * math.pi) * 3 if t < 1 else 0
    dy = (1 - e) * 22 - over
    op = min(1.0, t * 1.6)
    lines = wrap(s, 24, TOAST_TEXT_W)
    tw = TOAST_TEXT_W if len(lines) > 1 else Canvas.tw(s, 24)
    w, h = tw + 64, 42 + (len(lines) - 1) * TOAST_LH
    x, y = (W - w) / 2, H - h - 8 + dy
    if CRYSTAL:
        c.rrect(x + 2, y + 6, w - 4, h, 21, fill=0x000000, a=200, blur=6, opacity=op)
        crystal(c, x, y, w, h, 21, TOAST, glow=0, gloss=0.5, rim=0.5, refract=False)
        ball(c, x + 22, y + h / 2, 14, color, glow=0.4)
        c.icon(icon, x + 22, y + h / 2, 18, on_text(color))
        for i, ln in enumerate(lines):
            c.text(x + 44, y + 29 + i * TOAST_LH, ln, 24, T1, a=int(255 * op))
        if left > 0:
            c.rrect(x + 21, y + h - 3, (w - 42) * left, 2, 1, fill=color, opacity=op * 0.8)
        return
    if GLASS:
        # 压在卡片上的玻璃：底下的内容设备上不模糊，所以加深一层盖住
        c.rrect(x, y, w, h, 21, fill=0x0A0D18, a=150, opacity=op)
        glass(c, x, y, w, h, 21, fill_a=30, opacity=op)
        c.circle(x + 22, y + h / 2, 14, fill=color, a=70, opacity=op)
    else:
        c.rrect(x + 2, y + 6, w - 4, h, 21, fill=0x000000, a=200, blur=6, opacity=op)
        c.rrect(x, y, w, h, 21, fill=SURF2, outline=LINE, opacity=op)
        c.circle(x + 22, y + h / 2, 14, fill=tint(color, 0.28, SURF2), opacity=op)
    c.icon(icon, x + 22, y + h / 2, 18, color)
    c.text(x + 44, y + 29, s, 24, T1, a=int(255 * op))
    if left > 0:
        c.rrect(x + 21, y + h - 3, (w - 42) * left, 2, 1, fill=color, opacity=op * 0.8)


# 标志字形：K + 右上一颗四角星。坐标以键帽中心为原点、键帽边长记 42；网页（web/src/core/base.css 的 .logo 与 web/src/index.html 的图标）用同一组坐标
LOGO_K = [((-7, -10), (-7, 10)), ((-6, 2), (6, -10)), ((-2.5, -1.5), (7, 10))]
LOGO_K_W = 4.2
LOGO_STAR = (11.5, -10.5, 4.0)          # 中心 x、y，半径；凹角半径取 0.3 倍


def logo_glyph(s: int) -> Image.Image:
    """标志字形的覆盖度（L 通道，s×s，与键帽对齐）。设备上的 A8 图由 tools/gen_icons.py 用它生成。"""
    n = 16
    big = Image.new("L", (s * n, s * n), 0)
    d = ImageDraw.Draw(big)
    u = s * n / 42
    P = lambda x, y: ((x + 21) * u, (y + 21) * u)  # noqa: E731
    w = LOGO_K_W * u
    for a, b in LOGO_K:
        d.line((*P(*a), *P(*b)), fill=255, width=round(w))
        for x, y in (a, b):
            px, py = P(x, y)
            d.ellipse((px - w / 2, py - w / 2, px + w / 2, py + w / 2), fill=255)
    sx, sy, r = LOGO_STAR
    pts = []
    for i in range(8):
        ang = math.pi / 4 * i - math.pi / 2
        rr = r if i % 2 == 0 else r * 0.3
        pts.append(P(sx + rr * math.cos(ang), sy + rr * math.sin(ang)))
    d.polygon(pts, fill=255)
    return big.resize((s, s), Image.LANCZOS)


def logo(c: Canvas, cx, cy, s=40, k=1.0):
    """标志：渐变键帽（圆角方块）+ 字形（K 与一颗四角星）。"""
    o = s * (1 - k) / 2
    ss = s * k
    c.rrect(cx - ss / 2 + 2, cy - ss / 2 + 5, ss - 4, ss, ss * 0.28, fill=ACCENT2, a=120, blur=7)
    g = Image.new("RGBA", (int(ss), int(ss)))
    for yy in range(int(ss)):
        for xx in range(int(ss)):
            g.putpixel((xx, yy), rgb(mix(ACCENT, ACCENT2, (xx + yy) / (2 * ss))))
    c._paste_masked(g, cx - ss / 2, cy - ss / 2, int(ss), int(ss), ss * 0.28, 1.0)
    if CRYSTAL:
        agrad(c, cx - ss / 2 + 2, cy - ss / 2 + 2, ss - 4, ss * 0.46, 0xFFFFFF, 170, 30, ss * 0.28 - 2)
        c.rrect(cx - ss / 2, cy - ss / 2, ss, ss, ss * 0.28, outline=0xFFFFFF, a=120, width=1)
    c.rrect(cx - ss * 0.3, cy - ss * 0.3, ss * 0.6, ss * 0.42, ss * 0.14, fill=0xFFFFFF, a=0 if CRYSTAL else 70)
    n = max(1, round(ss))
    g = Image.new("RGBA", (n, n), rgb(0xFFFFFF))
    g.putalpha(logo_glyph(n).point(lambda v: v * 235 // 255))
    c.im.alpha_composite(g, (round(cx - n / 2), round(cy - n / 2)))


def tube(c: Canvas, x, y, w, h, frac, color):
    """水晶进度条：凹槽（上沿内阴影）+ 水晶填充。"""
    c.rrect(x, y, w, h, h / 2, fill=GROOVE)
    agrad(c, x, y, w, h * 0.6, 0x000000, 160, 0, h / 2)
    c.rrect(x, y, w, h, h / 2, outline=0xFFFFFF, a=28, width=1)
    fw = max(h, w * frac)
    crystal(c, x, y, fw, h, h / 2, color, glow=0.5, gloss=1.0, rim=0.4, refract=False)


def boot(c: Canvas, t=0.5, left=0.6):
    """开机：整屏（状态栏不显示）。标志 + 字标，底部 BOOT 提示与倒计时条。"""
    k = min(1.0, 0.85 + t * 0.3)
    op = min(1.0, t * 2)
    mark = T("键灵", "Keyling")
    lx = W // 2 - (42 + 9 + Canvas.tw(mark, 32)) // 2 + 21   # 标志 42 + 间隔 9 + 字标，整组居中（同固件）
    logo(c, lx, 62, 42, k)
    c.text(lx + 30, 74, mark, 32, T1, a=int(255 * op))
    c.text(W / 2, 118, T("按 BOOT 进入恢复", "Press BOOT for rescue"), 20, T2, anchor="m")
    bw = 150
    if CRYSTAL:
        tube(c, (W - bw) / 2, 128, bw, 8, left, ACCENT)
    else:
        c.rrect((W - bw) / 2, 130, bw, 4, 2, fill=SURF2)
        c.hgrad(int((W - bw) / 2), 130, max(4, int(bw * left)), 4, ACCENT, ACCENT2, radius=2)
    c.text(W / 2, 162, T("内核 0.1.0", "Kernel 0.1.0"), 20, T3, anchor="m")


def provisioning(c: Canvas, t=0.0, hint=False, both=False):
    """配网页。both：还没人选过语言（中英都显示）；hint 是底行的退出提示（both 时 "zh" / "en" 选哪种语言的）。"""
    status_bar(c, wifi=0)
    tx, ty, ts = 12, 32, 128
    c.rrect(tx, ty, ts, ts, 12, fill=0xFFFFFF)
    qr_fake(c, tx + 10, ty + 10, ts - 20)
    x = 156
    if GLASS:
        glass(c, 148, 30, 162, 136)
        x = 160
    if both:   # 同固件 build_provisioning：标题下加一行英文，「密码」后跟「Password」，往下错开
        c.text(x, 50, "扫码连接", 24, T1)
        c.text(x, 70, "Scan to join", 20, T2)
        c.text(x, 118, "密码", 20, T3)
        c.text(x + Canvas.tw("密码", 20) + 8, 118, "Password", 20, T3)
        y_ssid, y_pass, y_hint = 94, 147, 167
        exit_txt = "按住 5 秒退出" if hint == "zh" else "Hold 5s to exit"
    else:
        c.text(x, 54, T("扫码连接", "Scan to join"), 24, T1)
        c.text(x, 106, T("密码", "Password"), 20, T3)
        y_ssid, y_pass, y_hint = 81, 140, 163
        exit_txt = T("按住 5 秒退出", "Hold 5s to exit")
    c.icon("wifi", x + 10, y_ssid - 7, 18, ACCENT, level=int(t * 3) % 4)
    c.text(x + 26, y_ssid, "stick-cb1fd4", 20, T2)
    c.text(x, y_pass, "12345678", 32, ACCENT)
    if hint:   # 底行每 3 秒和地址轮换：配网中再按住 BOOT 5 秒退出
        c.icon("power", x + 9, y_hint - 7, 16, ACCENT)
        c.text(x + 24, y_hint, exit_txt, 20, T2)
    else:
        c.icon("globe", x + 9, y_hint - 7, 16, T3)
        c.text(x + 24, y_hint, "192.168.4.1", 20, T3)


def qr_fake(c: Canvas, x, y, s):
    import random
    rnd = random.Random(7)
    n = 29
    cell = s / n
    d = ImageDraw.Draw(c.im)
    for i in range(n):
        for j in range(n):
            finder = any(i0 <= i < i0 + 7 and j0 <= j < j0 + 7 for i0, j0 in ((0, 0), (0, n - 7), (n - 7, 0)))
            if finder:
                ii = min(i, i - (n - 7) if i >= n - 7 else i)
                jj = min(j, j - (n - 7) if j >= n - 7 else j)
                on = ii in (0, 6) or jj in (0, 6) or (2 <= ii <= 4 and 2 <= jj <= 4)
            else:
                on = rnd.random() < 0.5
            if on:
                d.rectangle((x + j * cell, y + i * cell, x + (j + 1) * cell - 1, y + (i + 1) * cell - 1), fill=(10, 14, 22, 255))


def ota(c: Canvas, pct=62, t=0.0):
    status_bar(c, wifi=3)
    cx, cy, r = 74, 98, 56
    if GLASS:
        glass(c, 10, 32, 128, 132, 18)
        r = 52
    c.arc(cx, cy, r, 0, 360, 9, SURF2, caps=False)
    a1 = 360 * pct / 100
    c.circle(cx + (r - 4.5) * math.sin(math.radians(a1)), cy - (r - 4.5) * math.cos(math.radians(a1)), 9,
             fill=ACCENT2, blur=4, opacity=0.8)
    c.arc(cx, cy, r, 0, a1, 9, ACCENT, ACCENT2)
    if CRYSTAL:
        c.arc(cx, cy, r - 1.5, 4, max(5, a1 - 4), 2.5, 0xFFFFFF, opacity=0.45)
    num = f"{pct}"
    nw = Canvas.tw(num, 32)
    pw = Canvas.tw("%", 20)
    c.text(cx - (nw + pw) / 2, cy + 12, num, 32, T1)
    c.text(cx - (nw + pw) / 2 + nw + 1, cy + 12, "%", 20, T2)
    x = 148
    c.text(x, 66, T("正在更新", "Updating"), 32, T1)
    c.text(x, 98, T("写入 内核 B", "Kernel B"), 20, T2)
    c.text(x, 122, "1.12 / 1.80 MB", 20, T3)
    warn = T("请勿断电", "Don't unplug")
    chip_w = Canvas.tw(warn, 20) + 36
    if CRYSTAL:
        crystal(c, x, 136, chip_w, 26, 13, AMBER, glow=0.45)
        c.icon("bolt", x + 15, 149, 16, on_text(AMBER))
        c.text(x + 28, 156, warn, 20, on_text(AMBER))
    else:
        c.rrect(x, 136, chip_w, 26, 13, fill=tint(AMBER, 0.18))
        c.icon("bolt", x + 15, 149, 16, AMBER)
        c.text(x + 28, 156, warn, 20, AMBER)


def identify(c: Canvas, t=0.0):
    status_bar(c, wifi=3)
    cx, cy = W / 2, 98
    for i in range(3):
        p = (t / 1.6 + i / 3) % 1.0
        r = 14 + p * 95
        c.circle(cx, cy, r, outline=ACCENT, width=1.5, a=int(150 * (1 - p) ** 1.8))
    if GLASS:
        glass(c, cx - 112, cy - 52, 224, 110, 22)
    else:
        c.rrect(cx - 105, cy - 46, 210, 88, 30, fill=BG_BOT, blur=14, opacity=0.85)
    c.text(cx, 74, T("找设备", "Find device"), 20, T2, anchor="m")
    c.text(cx, 116, "stick-cb1fd4", 32, T1, anchor="m")
    c.text(cx, 150, T("设备正在闪灯", "LED is flashing"), 20, T3, anchor="m")


def rebooting(c: Canvas, t=0.0):
    status_bar(c, wifi=3)
    cx, cy, r = W / 2, 82, 24
    if GLASS:
        glass(c, cx - 40, cy - 40, 80, 80, 22)
    c.arc(cx, cy, r, 0, 360, 4, SURF2, caps=False)
    a0 = (t * 360 * 1.2) % 360
    span = 70 + 50 * math.sin(t * 4)
    c.arc(cx, cy, r, a0, a0 + span, 4, ACCENT, ACCENT2)
    c.text(cx, 140, T("正在重启", "Restarting"), 24, T1, anchor="m")


def monitor(c: Canvas, t=0.0, press=1.0, glow=1.0, key="S"):
    """监视页（定稿排法）：左卡上半大键帽 + 右侧修饰键四行，下半最近按键；右边状态。"""
    status_bar(c, name=T("填单", "Fill form"), name_color=T1, wifi=3, hid="active")
    card(c, 10, 30, 146, 132)
    kx, ky, ks = 22, 42, 62
    dn = 3 * press
    c.rrect(kx, ky + 5, ks, ks, 12, fill=0x07090D)
    if press > 0.05:
        c.rrect(kx - 3, ky + dn - 3, ks + 6, ks + 6, 15, fill=ACCENT, blur=6, opacity=press * 0.45)
    if CRYSTAL:
        crystal(c, kx, ky + dn, ks, ks, 12, mix(0x2A3548, 0x1F8FD0, press), glow=0.8 * press, gloss=0.9, rim=0.7)
    else:
        c.rrect(kx, ky + dn, ks, ks, 12, fill=mix(SURF2, ACCENT, 0.18 * press), outline=mix(LINE, ACCENT, press), width=1.5)
    c.text(kx + ks / 2, ky + dn + 44, key, 32, T1, anchor="m")
    mods = [("Ctrl", True), ("Shift", False), ("Alt", False), ("Win", False)]
    for i, (m, on) in enumerate(mods):
        y = 40 + i * 18
        x = 94
        if on and CRYSTAL:
            crystal(c, x - 4, y + 1, 58, 18, 9, ACCENT, glow=0.4)
            c.circle(x + 4, y + 10, 3, fill=INK)
            c.text(x + 12, y + 17, m, 16, INK)
            continue
        if on:
            c.rrect(x - 4, y + 1, 58, 18, 9, fill=tint(ACCENT, 0.3, SURF))
        c.circle(x + 4, y + 10, 3, fill=ACCENT if on else T3)
        c.text(x + 12, y + 17, m, 20 if False else 16, T1 if on else T3)
    c.rrect(22, 118, 122, 1, 0, fill=LINE)
    c.text(22, 146, "^S ab F13", 20, T2)
    # 右：状态
    x = 166
    if GLASS:
        glass(c, 160, 30, 150, 132)
        x = 170
    bw = chip(c, x, 52, "LOOP", OK)
    c.text(x + bw + 8, 52, "Lua", 20, T3)
    pulse = 0.5 + 0.5 * math.sin(t * 2 * math.pi / 1.4)
    c.circle(x + 6, 80, 8, fill=OK, opacity=0.15 + 0.3 * pulse)
    if CRYSTAL:
        ball(c, x + 6, 80, 5, OK)
    else:
        c.circle(x + 6, 80, 4, fill=OK)
    c.text(x + 18, 92, T("运行中", "Running"), 32, T1)
    c.text(x, 120, T("第 12 轮", "Round 12"), 20, T1)
    c.text(W - M, 120, "3/7", 20, T2, anchor="r")
    bw2 = W - M - x
    fill_w = int(bw2 * 0.4)
    if CRYSTAL:
        tube(c, x, 130, bw2, 9, 0.4, OK)
    else:
        c.rrect(x, 132, bw2, 6, 3, fill=SURF2)
        c.hgrad(x, 132, fill_w, 6, OK, mix(OK, ACCENT, 0.7), radius=3)
    sx = x - 20 + ((t * 70) % (fill_w + 20))
    if x <= sx and sx + 14 <= x + fill_w:
        c.rrect(sx, 132, 14, 6, 3, fill=0xFFFFFF, a=110, blur=2)
    c.text(x, 158, "40%", 20, T3)
    c.text(W - M, 158, T("剩 2 分", "2 min left"), 20, T3, anchor="r")
    if glow:
        hid_glow(c, 0.5 + 0.5 * glow)


def stopped(c: Canvas, t=1.0):
    status_bar(c, name=T("填单", "Fill form"), name_color=T1, wifi=3)
    e = 1 - (1 - min(1, t)) ** 3
    y = 30 + (1 - e) * 10
    card(c, 10, y, W - 20, 82, border=tint(RED, 0.7), fill=tint(RED, 0.16, BG_TOP))
    if CRYSTAL:
        ball(c, 44, y + 41, 20, RED, glow=0.5)
        c.icon("stop", 44, y + 41, 20, T1)
    else:
        c.circle(44, y + 41, 20, fill=tint(RED, 0.35, BG_TOP))
        c.icon("stop", 44, y + 41, 22, RED)
    c.text(74, y + 38, T("已停止", "Stopped"), 32, T1)
    c.text(74, y + 66, T("主机急停 · 键已松开", "Host · Keys released"), 20, tint(RED, 0.75, T1))
    c.text(M + 2, 140, T("停在第 12 轮 3/7 保存", "Stopped at round 12, 3/7 Save"), 20, T2)
    c.text(M + 2, 164, T("再单击 BOOT 从第 1 步开始", "Click BOOT to start over"), 20, T1)


def rescue_home(c: Canvas, t=0.0):
    home(c, t, rescue=True)


def pair(c: Canvas, left=0.7, name="Chrome · Windows", code="4821"):
    """配对请求（docs/web.md 第 6 节）：谁在请求、4 位数字（和网页 / Agent 上的一致）、单击允许 / 双击拒绝、30 秒倒计时。"""
    status_bar(c, wifi=3)
    x, y, w, h = M, BAR + 8, W - 2 * M, H - BAR - 16
    card(c, x, y, w, h)
    crystal(c, x + 12, y + 14, 36, 36, 11, ACCENT, glow=0.6)
    c.icon("lock", x + 30, y + 32, 20, on_text(ACCENT))
    c.text(x + 58, y + 30, T("配对请求", "Pairing request"), 20, T1, wght=600)
    c.text(x + 58, y + 50, name, 20, T2)
    c.text(x + w - 14, y + 96, code, 48, ACCENT, wght=700, anchor="r")
    if EN:   # 同固件 ui_pair.c：第一行左边只有 150 px，第二行放到数字基线下面，倒计时管下移 6 px
        c.text(x + 14, y + 86, "Click to allow", 20, T1)
        c.text(x + 14, y + 113, "Double-click to deny", 20, T3)
    else:
        c.text(x + 14, y + 82, "单击 BOOT 允许", 20, T1)
        c.text(x + 14, y + 104, "双击拒绝", 20, T3)
    tube(c, x + 14, y + h - (10 if EN else 16), w - 28, 6, left, ACCENT)


def paired(c: Canvas):
    home(c, 0.0)
    toast(c, s=T("已配对 · Chrome", "Paired · Chrome"), icon="check", color=OK, t=1.0, left=0.7)


SCREENS = [
    ("01-home", "主页", lambda c: home(c, 0.0)),
    ("02-toast", "提示条", lambda c: (home(c, 0.0), toast(c))),
    ("03-boot", "开机", lambda c: boot(c, 1.0, 0.6)),
    ("04-provision", "配网", lambda c: provisioning(c, 0.7)),
    ("04b-provision-exit", "配网 · 退出提示（与地址轮换）", lambda c: provisioning(c, 0.7, hint=True)),
    ("04c-provision-both", "配网 · 没选过语言（中英）", lambda c: provisioning(c, 0.7, both=True)),
    ("04d-provision-both-exit", "配网 · 没选过语言 · 英文退出提示", lambda c: provisioning(c, 0.7, hint="en", both=True)),
    ("05-ota", "接收更新", lambda c: ota(c, 62)),
    ("06-identify", "找设备", lambda c: identify(c, 0.5)),
    ("07-reboot", "正在重启", lambda c: rebooting(c, 0.3)),
    ("08-monitor", "监视页 · HID 输出中", lambda c: monitor(c, 0.3, 1.0, 1.0)),
    ("09-stopped", "停止面板", lambda c: stopped(c)),
    ("10-rescue", "恢复固件主页", lambda c: rescue_home(c)),
    ("11-pair", "配对请求", lambda c: pair(c, 0.7)),
    ("12-pair-agent", "配对请求 · Agent", lambda c: pair(c, 0.35, name="Claude Code", code="0937")),
    ("13-paired", "已配对", lambda c: paired(c)),
]
if EN:   # 英文样张多几张：最长的提示条、恢复模式下的提示条
    SCREENS += [
        ("14-toast-long", "提示条 · 最长（两行）",
         lambda c: (home(c, 0.0), toast(c, s="Update failed · Checksum mismatch", icon="alert", color=RED))),
        ("15-rescue-toast", "恢复固件 · 更新已写入",
         lambda c: (rescue_home(c), toast(c, s="Update written · Rescue firmware", icon="check", color=OK))),
    ]


def render(fn, bg=True) -> Image.Image:
    c = Canvas(bg)
    fn(c)
    return c.im.convert("RGB")


def sheet(images, labels, cols=2, scale=2) -> Image.Image:
    pad, lab = 24, 40
    cw, ch = W * scale, H * scale
    rows = (len(images) + cols - 1) // cols
    S = Image.new("RGB", (cols * (cw + pad) + pad, rows * (ch + pad + lab) + pad), (30, 32, 38))
    d = ImageDraw.Draw(S)
    for i, (im, lb) in enumerate(zip(images, labels)):
        x = pad + (i % cols) * (cw + pad)
        y = pad + (i // cols) * (ch + pad + lab)
        d.text((x, y + 28), lb, font=font(24, 500), fill=(200, 205, 215), anchor="ls")
        S.paste(im.resize((cw, ch), Image.NEAREST), (x, y + lab))
    return S


def motion(scale=2) -> list:
    """动效演示帧（每帧 50 ms）：开机 → 主页 + 提示条进出 → 接收更新 → 找设备 → 监视页按键与呼吸光 → 停止面板。"""
    frames = []

    def add(fn, n):
        for i in range(n):
            frames.append(render(lambda c, i=i: fn(c, i / n)).resize((W * scale, H * scale), Image.NEAREST))

    add(lambda c, p: boot(c, min(1, p * 2.5), 1 - p), 40)
    add(lambda c, p: (home(c, p * 2), toast(c, t=min(1, p * 4), left=max(0, 1 - p * 1.2))
                      if p < 0.85 else None, (home(c, p * 2), toast(c, t=1 - (p - 0.85) * 6.6, left=0))
                      if p >= 0.85 else None), 50)
    add(lambda c, p: ota(c, int(20 + 80 * p)), 40)
    add(lambda c, p: identify(c, p * 3.2), 48)
    add(lambda c, p: monitor(c, p * 3, press=max(0, 1 - abs(((p * 3) % 1) - 0.2) * 5),
                                glow=0.5 + 0.5 * math.sin(p * 2 * math.pi * 1.5), key="S"), 60)
    add(lambda c, p: stopped(c, min(1, p * 3)), 24)
    return frames


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    ims, labels = [], []
    for name, label, fn in SCREENS:
        im = render(fn)
        im.save(OUT / f"{name}.png")
        ims.append(im)
        labels.append(f"{name[:2]}  {label}")
    sheet(ims, labels).save(OUT / "sheet.png")
    fr = motion()
    fr[0].save(OUT / "motion.gif", save_all=True, append_images=fr[1:], duration=50, loop=0, optimize=False)
    print(f"写出 {len(ims)} 页 + sheet.png + motion.gif（{len(fr)} 帧）→ {OUT}")


if __name__ == "__main__":
    main()
