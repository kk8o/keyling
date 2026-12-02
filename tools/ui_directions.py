"""默认界面重设计的三个方向样张（2026-12-02 站长：现在偏功能、偏极客，要有设计美感）。

三个方向 × 三屏，按真实像素 320×172 画，推到设备上整屏看（stick preview）：
  A 极简排版   黑底白字、一个主色、不用框，靠字号与留白分层
  B 柔光质感   深色柔光背景、一张大的半透明卡片、圆润
  C 仪器感     等宽数字、细线、刻度、点阵底，「设计过的极客感」
三屏：1 闲时主页（时钟）、2 宏播放器就绪、3 HID 输出中（必须带琥珀色安全标识）。

文字不小于 20 px（站长 11-30 定的可读下限）。形状 4 倍超采样再缩小，文字原尺寸直接画（近似设备）。
用法（仓库根目录）：uv run --with pillow python tools/ui_directions.py
输出 out/ui/directions/：A1.png … C3.png（原尺寸，推设备用）、sheet.png（2 倍拼版）；英文版在 out/ui/directions/en/。
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fontsrc import find_src_font  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "out" / "ui" / "directions"
W, H, SS = 320, 172, 4
MONO_PATH = Path(r"C:\Windows\Fonts\CascadiaMono.ttf")   # SIL OFL；真用时打包子集
AMBER = 0xFFB020                                          # 安全色：三个方向都不改

# 样张里的数据（12-02 是星期三）
TIME, DATE_ZH, DATE_ISO = "14:32", "12月2日 星期三", "2026-12-02"
MACRO, MODE, STEPS = "画图测试", "单次", 271
DONE = 128
EN = False   # 英文版（main 里第二遍跑）


def T(zh: str, en: str) -> str:
    return en if EN else zh


def mac() -> str:
    """宏名是用户内容：英文样张用英文名。"""
    return T(MACRO, "Paint test")


def rgb(c: int, a: int = 255) -> tuple:
    return (c >> 16 & 255, c >> 8 & 255, c & 255, a)


def mix(a: int, b: int, t: float) -> int:
    ca, cb = rgb(a), rgb(b)
    return sum(round(ca[i] + (cb[i] - ca[i]) * t) << (16 - 8 * i) for i in range(3))


_fonts: dict = {}


def sans(size: int, wght: int = 500) -> ImageFont.FreeTypeFont:
    k = ("s", size, wght)
    if k not in _fonts:
        f = ImageFont.truetype(str(find_src_font()), size)
        f.set_variation_by_axes([wght])
        _fonts[k] = f
    return _fonts[k]


def mono(size: int, wght: int = 400) -> ImageFont.FreeTypeFont:
    k = ("m", size, wght)
    if k not in _fonts:
        f = ImageFont.truetype(str(MONO_PATH), size)
        try:
            f.set_variation_by_axes([wght])
        except OSError:
            pass
        _fonts[k] = f
    return _fonts[k]


class Canvas:
    def __init__(self, bg: int = 0x000000):
        self.im = Image.new("RGBA", (W, H), rgb(bg))

    # ---- 形状（4 倍超采样） ----
    def shape(self, fn, blur: float = 0, opacity: float = 1.0):
        L = Image.new("RGBA", (W * SS, H * SS), (0, 0, 0, 0))
        fn(ImageDraw.Draw(L), SS)
        L = L.resize((W, H), Image.LANCZOS)
        if blur:
            L = L.filter(ImageFilter.GaussianBlur(blur))
        if opacity < 1:
            L.putalpha(L.getchannel("A").point(lambda v: int(v * opacity)))
        self.im.alpha_composite(L)

    def rrect(self, x, y, w, h, r, fill=None, outline=None, width=1, blur=0):
        def f(d, s):
            d.rounded_rectangle((x * s, y * s, (x + w) * s - 1, (y + h) * s - 1), r * s,
                                fill=fill, outline=outline, width=int(width * s))
        self.shape(f, blur)

    def glow(self, cx, cy, r, color: int, alpha: int, blur: float):
        """一团柔光（大半径模糊圆）。"""
        self.shape(lambda d, s: d.ellipse(((cx - r) * s, (cy - r) * s, (cx + r) * s, (cy + r) * s),
                                          fill=rgb(color, alpha)), blur)

    def vgrad(self, c0: int, c1: int):
        g = Image.new("RGBA", (1, H))
        for y in range(H):
            g.putpixel((0, y), rgb(mix(c0, c1, y / (H - 1))))
        self.im.alpha_composite(g.resize((W, H)))

    # ---- 文字（原尺寸，按基线） ----
    def text(self, x, base, s, font, color: int, a: int = 255, anchor: str = "ls", track: float = 0):
        L = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(L)
        if not track:
            d.text((x, base), s, font=font, fill=rgb(color, a), anchor=anchor)
        else:   # 字距：逐字画
            total = sum(font.getlength(ch) for ch in s) + track * (len(s) - 1)
            cx = x - (total if anchor[0] == "r" else total / 2 if anchor[0] == "m" else 0)
            for ch in s:
                d.text((cx, base), ch, font=font, fill=rgb(color, a), anchor="l" + anchor[1])
                cx += font.getlength(ch) + track
        self.im.alpha_composite(L)

    def width(self, s, font, track: float = 0) -> float:
        return sum(font.getlength(ch) for ch in s) + track * (len(s) - 1) if track else font.getlength(s)

    def save(self, name: str):
        out = OUT / "en" if EN else OUT
        out.mkdir(parents=True, exist_ok=True)
        self.im.convert("RGB").save(out / f"{name}.png")
        return self.im


# ======================= A 极简排版 =======================
A_BG, A_T1, A_T2, A_T3, A_ACC = 0x0A0A0B, 0xF4F4F2, 0x8C8C8A, 0x4A4A48, 0x4CC9FF


def a1():
    c = Canvas(A_BG)
    f = sans(92, 300)
    c.text(16, 108, TIME, f, A_T1, track=-2)
    c.text(20, 146, T(DATE_ZH, "Wednesday, Dec 2"), sans(20, 400), A_T2)
    c.shape(lambda d, s: d.ellipse((298 * s, 14 * s, 304 * s, 20 * s), fill=rgb(A_ACC)))   # 在线：一个点
    return c.save("A1")


def a2():
    c = Canvas(A_BG)
    c.text(20, 36, T("就绪", "Ready"), sans(20, 400), A_T2)
    c.text(18, 92, mac(), sans(48, 500), A_T1)
    c.text(20, 122, T(f"{MODE} · {STEPS} 步", f"Once · {STEPS} steps"), sans(20, 400), A_T2)
    c.shape(lambda d, s: d.rectangle((20 * s, 136 * s, 300 * s, 137 * s - 1), fill=rgb(0x1E1E1E)))
    f = sans(20, 500)
    x = 20
    pre, post = T("单击", "Click"), T("运行", "to run")
    c.text(x, 160, pre, f, A_T2)
    x += c.width(pre + " ", f)
    c.text(x, 160, "BOOT", f, A_ACC)
    x += c.width("BOOT ", f)
    c.text(x, 160, post, f, A_T2)
    c.text(300, 160, T("双击换下一个", "2× next"), f, A_T3, anchor="rs")
    return c.save("A2")


def a3():
    c = Canvas(A_BG)
    c.rrect(1, 1, W - 2, H - 2, 12, outline=rgb(AMBER), width=2)          # 安全标识：琥珀细框
    c.text(18, 34, T("● 正在运行", "● Running"), sans(20, 500), AMBER)
    c.text(302, 34, T("按 BOOT 停止", "BOOT to stop"), sans(20, 400), A_T2, anchor="rs")
    f = sans(76, 300)
    c.text(14, 112, str(DONE), f, A_T1, track=-2)
    w = c.width(str(DONE), f, -2)
    c.text(14 + w + 8, 112, f"/ {STEPS}", sans(24, 400), A_T2)
    c.text(18, 142, mac(), sans(24, 500), A_T1)
    c.text(302, 142, "Ctrl + S", sans(20, 400), A_T2, anchor="rs")
    pct = DONE / STEPS
    c.shape(lambda d, s: d.rounded_rectangle((18 * s, 154 * s, 302 * s, 157 * s), 2 * s, fill=rgb(0x222222)))
    c.shape(lambda d, s: d.rounded_rectangle((18 * s, 154 * s, (18 + 284 * pct) * s, 157 * s), 2 * s,
                                             fill=rgb(A_T1)))
    return c.save("A3")


# ======================= B 柔光质感 =======================
# 配色对齐官网深色主题（site/src/styles/site.css）：底 #0A0E15，冰蓝 / 靛紫两团柔光，文字三级
B_T1, B_T2, B_T3 = 0xF1F4F8, 0xAAB4C5, 0x8591A6
B_ACC0, B_ACC1 = 0x5CCBFF, 0xA397FF


# 官网首页 hero 的背景（site/src/components/pages/Home.astro）：底 --bg #0A0E15 上两层 radial-gradient
#   radial-gradient(48% 60% at 82% 18%, --glow-b rgba(139,124,255,.16), transparent 70%)
#   radial-gradient(40% 50% at 60% 70%, --glow-a rgba(76,201,255,.14),  transparent 70%)
# 按同样的位置、半径、不透明度、70% 处淡到透明逐像素画（设备上开机按同样参数现画一次放 PSRAM）。
SITE_BG = 0x0A0E15
SITE_GLOWS = [  # (中心 x, 中心 y, 半径 x, 半径 y, 颜色, 不透明度)，位置与半径是相对整屏的比例
    (0.82, 0.18, 0.48, 0.60, 0x8B7CFF, 0.16),
    (0.60, 0.70, 0.40, 0.50, 0x4CC9FF, 0.14),
]
# 设备上不透明度是官网的 3 倍（ui_theme_b.def；RGB565 屏暗部被压扁，原值真机看不出颜色，站长 12-02 选定）
DEVICE_GLOW_GAIN = 3


def site_bg_image() -> Image.Image:
    im = Image.new("RGB", (W, H), rgb(SITE_BG)[:3])
    px = im.load()
    for y in range(H):
        for x in range(W):
            r, g, b = px[x, y]
            for gx, gy, rx, ry, col, op in reversed(SITE_GLOWS):   # CSS 里先写的在上层
                d = math.hypot((x + 0.5 - gx * W) / (rx * W), (y + 0.5 - gy * H) / (ry * H))
                a = min(1.0, op * DEVICE_GLOW_GAIN) * max(0.0, 1 - d / 0.7)
                if a > 0:
                    cr, cg, cb = col >> 16 & 255, col >> 8 & 255, col & 255
                    r, g, b = r + (cr - r) * a, g + (cg - g) * a, b + (cb - b) * a
            px[x, y] = (round(r), round(g), round(b))
    return im


_site_bg = None


def b_bg() -> Canvas:
    global _site_bg
    if _site_bg is None:
        _site_bg = site_bg_image().convert("RGBA")
    c = Canvas(SITE_BG)
    c.im = _site_bg.copy()
    return c


def b_card(c: Canvas, x, y, w, h, r=22, edge: int = 0xFFFFFF, edge_a: int = 40):
    c.rrect(x, y + 4, w, h, r, fill=rgb(0x000000, 70), blur=8)            # 投影
    c.rrect(x, y, w, h, r, fill=rgb(0xFFFFFF, 18))                        # 半透明面
    c.rrect(x, y, w, h, r, outline=rgb(edge, edge_a), width=1)            # 细亮边
    c.shape(lambda d, s: d.rounded_rectangle(((x + r) * s, y * s + 1 * s, (x + w - r) * s, y * s + 2 * s),
                                             s, fill=rgb(0xFFFFFF, 60)))   # 顶边高光（只在直边上）


def b_grad_circle(c: Canvas, cx, cy, r):
    """主色渐变圆（冰蓝 → 靛紫）。"""
    g = Image.new("RGBA", (2 * r * SS, 2 * r * SS))
    for yy in range(2 * r * SS):
        t = yy / (2 * r * SS - 1)
        ImageDraw.Draw(g).line((0, yy, 2 * r * SS, yy), fill=rgb(mix(B_ACC0, B_ACC1, t)))
    m = Image.new("L", g.size, 0)
    ImageDraw.Draw(m).ellipse((0, 0, g.size[0] - 1, g.size[1] - 1), fill=255)
    g.putalpha(m)
    g = g.resize((2 * r, 2 * r), Image.LANCZOS)
    c.im.alpha_composite(g, (cx - r, cy - r))


def b1():
    c = b_bg()
    c.text(160, 98, TIME, sans(72, 500), B_T1, anchor="ms", track=-1)
    c.text(160, 128, T(DATE_ZH, "Wednesday, Dec 2"), sans(20, 400), B_T2, anchor="ms")
    f = sans(20, 500)
    label = f"▶  {mac()}"
    w = c.width(label, f) + 28
    x = 160 - w / 2
    c.rrect(x, 140, w, 26, 13, fill=rgb(0xFFFFFF, 26))
    c.rrect(x, 140, w, 26, 13, outline=rgb(0xFFFFFF, 50), width=1)
    c.text(160, 159, label, f, B_T1, anchor="ms")
    return c.save("B1")


def b2():
    c = b_bg()
    b_card(c, 12, 12, 296, 148)
    b_grad_circle(c, 52, 58, 24)
    c.shape(lambda d, s: d.polygon([(46 * s, 47 * s), (46 * s, 69 * s), (64 * s, 58 * s)], fill=rgb(0xFFFFFF)))
    c.text(90, 56, mac(), sans(32, 600), B_T1)
    c.text(91, 82, T(f"{MODE} · {STEPS} 步 · 就绪", f"Once · {STEPS} steps"), sans(20, 400), B_T2)
    c.shape(lambda d, s: d.rectangle((28 * s, 104 * s, 292 * s, 105 * s - 1), fill=rgb(0xFFFFFF, 30)))
    # BOOT 键帽 + 提示
    f = sans(20, 600)
    kw = c.width("BOOT", f) + 16
    c.rrect(28, 116, kw, 28, 9, fill=rgb(0xFFFFFF, 30))
    c.rrect(28, 116, kw, 28, 9, outline=rgb(0xFFFFFF, 70), width=1)
    c.text(28 + kw / 2, 137, "BOOT", f, B_T1, anchor="ms")
    c.text(28 + kw + 10, 137, T("单击运行 · 双击切换", "1× run · 2× next"), sans(20, 400), B_T2)
    return c.save("B2")


def b3():
    c = b_bg()
    # 安全标识：屏幕四边琥珀柔光向内
    for box in ((0, -14, W, 20), (0, H - 6, W, 20), (-14, 0, 20, H), (W - 6, 0, 20, H)):
        c.rrect(*box, 0, fill=rgb(AMBER, 150), blur=7)
    b_card(c, 12, 12, 296, 148, edge=AMBER, edge_a=90)
    cx, cy, r, wdt = 62, 84, 40, 8
    pct = DONE / STEPS
    c.shape(lambda d, s: d.arc(((cx - r) * s, (cy - r) * s, (cx + r) * s, (cy + r) * s), 0, 360,
                               fill=rgb(0xFFFFFF, 35), width=wdt * s))
    c.shape(lambda d, s: d.arc(((cx - r) * s, (cy - r) * s, (cx + r) * s, (cy + r) * s), -90, -90 + 360 * pct,
                               fill=rgb(B_ACC0), width=wdt * s))
    c.text(cx, cy + 8, f"{round(pct * 100)}%", sans(24, 600), B_T1, anchor="ms")
    c.text(120, 54, mac(), sans(24, 600), B_T1)
    c.text(121, 80, T(f"第 {DONE} / {STEPS} 步", f"Step {DONE} / {STEPS}"), sans(20, 400), B_T2)
    f = sans(20, 600)
    x = 121
    for k in ("Ctrl", "S"):
        kw = c.width(k, f) + 16
        c.rrect(x, 92, kw, 28, 8, fill=rgb(0xFFFFFF, 30))
        c.rrect(x, 92, kw, 28, 8, outline=rgb(0xFFFFFF, 60), width=1)
        c.text(x + kw / 2, 113, k, f, B_T1, anchor="ms")
        x += kw + 6
    c.text(121, 148, T("按 BOOT 急停", "BOOT to stop"), sans(20, 500), AMBER)
    return c.save("B3")


# ======================= C 仪器感 =======================
C_BG, C_T1, C_T2, C_T3, C_LINE, C_ACC = 0x050807, 0xE4F1EA, 0x7E978A, 0x3E5247, 0x1C2A23, 0x6EF2B0


def c_bg() -> Canvas:
    c = Canvas(C_BG)

    def dots(d, s):
        for y in range(6, H, 8):
            for x in range(4, W, 8):
                d.ellipse((x * s - s // 2, y * s - s // 2, x * s + s // 2, y * s + s // 2), fill=rgb(0x0E1813))
    c.shape(dots)
    return c


def hline(c: Canvas, y, x0=12, x1=W - 12, color=C_LINE):
    c.shape(lambda d, s: d.rectangle((x0 * s, y * s, x1 * s, (y + 1) * s - 1), fill=rgb(color)))


def c1():
    c = c_bg()
    m20 = mono(20)
    c.text(12, 24, "TIME", m20, C_T2)
    c.text(308, 24, "UTC+10", m20, C_T2, anchor="rs")
    xn = 308 - c.width("UTC+10", m20) - 20 - c.width("NET", m20)
    c.text(xn, 24, "NET", m20, C_ACC)
    c.shape(lambda d, s: d.ellipse(((xn - 14) * s, 13 * s, (xn - 6) * s, 21 * s), fill=rgb(C_ACC)))
    hline(c, 32)
    c.text(10, 106, TIME, mono(78, 300), C_T1)
    c.text(12, 132, DATE_ISO, mono(20), C_T2)
    wd = T("周三", "Wed")
    c.text(12 + c.width(DATE_ISO, m20) + 12, 132, wd, m20 if EN else sans(20, 400), C_T2)
    # 秒刻度：60 格，走到 37 秒
    sec = 37

    def ticks(d, s):
        for i in range(60):
            x = 12 + i * (296 / 59)
            h = 10 if i % 5 == 0 else 6
            col = rgb(C_ACC) if i <= sec else rgb(C_T3)
            d.rectangle((x * s - s // 2, (160 - h) * s, x * s + s // 2, 160 * s), fill=col)
    c.shape(ticks)
    return c.save("C1")


def c2():
    c = c_bg()
    m20 = mono(20)
    c.text(12, 24, "MACRO", m20, C_T2)
    c.text(308, 24, "01/03", m20, C_T2, anchor="rs")
    hline(c, 32)
    c.text(12, 72, mac(), sans(32, 500), C_T1)
    cols = [(12, "MODE", T(MODE, "Once")), (112, "STEPS", str(STEPS)), (212, "SRC", T("设备", "Device"))]
    for x, k, v in cols:
        c.text(x, 100, k, m20, C_T3)
        c.text(x, 124, v, mono(20) if v.isascii() else sans(20, 500), C_T1)
    hline(c, 134)
    c.text(12, 160, "[BOOT]", m20, C_ACC)
    c.text(90, 160, T("单击 RUN · 双击 NEXT", "1× RUN  2× NEXT"), m20 if EN else sans(20, 400), C_T2)
    return c.save("C2")


def c3():
    c = c_bg()
    # 安全标识：琥珀四角括号 + LIVE
    L, t = 16, 2

    def corners(d, s):
        for (x, y, dx, dy) in ((1, 1, 1, 1), (W - 2, 1, -1, 1), (1, H - 2, 1, -1), (W - 2, H - 2, -1, -1)):
            d.rectangle((min(x, x + dx * L) * s, min(y, y + dy * t) * s, max(x, x + dx * L) * s, max(y, y + dy * t) * s),
                        fill=rgb(AMBER))
            d.rectangle((min(x, x + dx * t) * s, min(y, y + dy * L) * s, max(x, x + dx * t) * s, max(y, y + dy * L) * s),
                        fill=rgb(AMBER))
    c.shape(corners)
    m20 = mono(20)
    c.text(14, 26, "● LIVE", m20, AMBER)
    c.text(306, 26, T("BOOT = 急停", "BOOT = STOP"), m20 if EN else sans(20, 400), C_T2, anchor="rs")
    hline(c, 34, 14, W - 14)
    c.text(14, 62, mac(), sans(24, 500), C_T1)
    f = mono(48, 300)
    c.text(14, 112, f"{DONE}", f, C_T1)
    w = c.width(f"{DONE}", f)
    c.text(14 + w + 6, 112, f"/{STEPS}", mono(24), C_T2)
    c.text(306, 112, f"{round(DONE / STEPS * 100)}%", mono(24), C_ACC, anchor="rs")
    # 分段进度：48 格
    n, on = 48, round(48 * DONE / STEPS)

    def seg(d, s):
        x0, ww, gap = 14, (W - 28 - 47 * 2) / 48, 2
        for i in range(n):
            x = x0 + i * (ww + gap)
            d.rectangle((x * s, 124 * s, (x + ww) * s, 132 * s), fill=rgb(C_ACC if i < on else C_T3))
    c.shape(seg)
    c.text(14, 158, "> KEY  Ctrl+S", m20, C_T2)
    return c.save("C3")


def sheet(ims: list, labels: list, out: Path = OUT):
    """2 倍拼版：三行（方向）× 三列（屏），带标题。"""
    sc, pad, top = 2, 16, 34
    cols, rows = 3, 3
    SW = cols * W * sc + (cols + 1) * pad
    SH = rows * (H * sc + top) + (rows + 1) * pad
    S = Image.new("RGB", (SW, SH), (28, 28, 30))
    d = ImageDraw.Draw(S)
    f = sans(22, 500)
    for i, (im, lab) in enumerate(zip(ims, labels)):
        r, col = divmod(i, cols)
        x = pad + col * (W * sc + pad)
        y = pad + r * (H * sc + top + pad)
        d.text((x, y + 24), lab, font=f, fill=(230, 230, 230), anchor="ls")
        S.paste(im.convert("RGB").resize((W * sc, H * sc), Image.NEAREST), (x, y + top))
    S.save(out / "sheet.png")


def main():
    fns = [a1, a2, a3, b1, b2, b3, c1, c2, c3]
    names = ["A1 极简 · 闲时", "A2 极简 · 宏就绪", "A3 极简 · 输出中",
             "B1 柔光 · 闲时", "B2 柔光 · 宏就绪", "B3 柔光 · 输出中",
             "C1 仪器 · 闲时", "C2 仪器 · 宏就绪", "C3 仪器 · 输出中"]
    global EN
    EN = False
    sheet([fn() for fn in fns], names)
    EN = True
    sheet([fn() for fn in fns], names, OUT / "en")
    print("样张：", OUT, "与", OUT / "en")


if __name__ == "__main__":
    main()
