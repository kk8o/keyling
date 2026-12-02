"""系统页样张：三种风格一套版式（docs/ui-arch.md 第 0.1 节「系统页一套版式三套样式」、第 7 节工作包 H）。

照现行系统页（out/ui/crystal/、ui_pages.c、ui_pair.c、stick_ui.c）的信息项与文字。版式与坐标以 B 定稿为准，
A、C 只换画法（底、面板、进度、胶囊、标志、字体）：
  B 柔光（默认）：官网同款柔光底、半透明玻璃卡片、冰蓝 → 靛紫渐变
  A 极简：纯黑底、几乎不用框（面板只是一条极淡的 1 px 线）、白色细线进度、细描边胶囊、冰蓝只做点缀
  C 仪器：近黑点阵底、1 px 线框不填充、薄荷绿、分段格子进度、方角细框胶囊，英文标签与数字用等宽字体
系统页保留顶部 24 px 状态栏（不画实心条）；安全语义三种风格一样（琥珀只给 HID 安全、恢复模式、「请勿断电」，
红给错误 / 急停）；配网二维码一律白底；文字不小于 20 号，字号只用 20 / 24 / 32 / 48（数字展示字号另算）。
主屏（主页、监视页）去掉状态栏：提示条、急停面板画在主屏上。

用法（仓库根目录）：uv run --with pillow python tools/ui_styles.py [--style A|B|C ...]（默认三种都出）
输出 out/ui/styles/<风格>/ 与 <风格>-en/：各页 PNG（320×172）与 sheet.png（2 倍拼版）。
"""
from __future__ import annotations

import math
import random
import sys
from pathlib import Path

from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ui_brand as ub  # noqa: E402
import ui_directions as ud  # noqa: E402
from ui_directions import Canvas, W, H, rgb, mix, sans, mono  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
T1, T2, T3 = ud.B_T1, ud.B_T2, ud.B_T3
ICE, VIO, AMBER = ub.ICE, ub.VIO, ud.AMBER
OK, RED = 0x3EE08F, 0xFF5A5F
BAR = 24
EN = False
DEV = "stick-cb1fd4"
STYLE = "B"
ACC, ACC2, INK = ICE, VIO, 0x0A0E15   # 主色、第二主色、实心色块上的深字（随风格换）

PALETTE = {
    "B": dict(T1=ud.B_T1, T2=ud.B_T2, T3=ud.B_T3, ACC=ICE, ACC2=VIO, INK=0x0A0E15),
    "A": dict(T1=ud.A_T1, T2=ud.A_T2, T3=0x6E6E6C, ACC=ud.A_ACC, ACC2=ud.A_ACC, INK=ud.A_BG),
    "C": dict(T1=ud.C_T1, T2=ud.C_T2, T3=0x5E7569, ACC=ud.C_ACC, ACC2=ud.C_ACC, INK=ud.C_BG),
}
A_LINE = 0x262626   # A 的面板线：极淡


def use_style(st: str):
    global STYLE, T1, T2, T3, ACC, ACC2, INK
    STYLE = st
    p = PALETTE[st]
    T1, T2, T3, ACC, ACC2, INK = p["T1"], p["T2"], p["T3"], p["ACC"], p["ACC2"], p["INK"]


def T(zh: str, en: str) -> str:
    return en if EN else zh


def tf(s: str, size: int, wght: int = 400):
    """字体：C 风格里 20 号的短英文标签、以及纯数字串用等宽字体；标题、长句、中文用 Noto（等宽字宽，英文标题放不下）。"""
    if STYLE == "C" and s.isascii() and len(s) <= 14 and (size <= 20 or not any(ch.isalpha() for ch in s)):
        return mono(size, 400)
    return sans(size, wght)


# ---------------- 底与面板（按风格） ----------------
def bg() -> Canvas:
    if STYLE == "A":
        return Canvas(ud.A_BG)
    if STYLE == "C":
        return ud.c_bg()
    return ud.b_bg()


def card(c: Canvas, x, y, w, h, r=22, edge: int = 0xFFFFFF, edge_a: int = 40):
    """面板。edge 不是白色时是有语义的边（琥珀、红），三种风格都画出来。"""
    semantic = edge != 0xFFFFFF
    if STYLE == "B":
        ud.b_card(c, x, y, w, h, r=r, edge=edge, edge_a=edge_a)
    elif STYLE == "A":   # 几乎不用框：一条极淡的 1 px 线；有语义时用语义色细线
        c.rrect(x, y, w, h, r, outline=rgb(edge, 150) if semantic else rgb(A_LINE), width=1)
    else:                # C：1 px 线框，不填充，方角小圆角
        c.rrect(x, y, w, h, 3, outline=rgb(edge, 190) if semantic else rgb(ud.C_LINE + 0x0C140F), width=1)


def badge_ball(c: Canvas, cx, cy, r):
    """标题前的圆形徽记（配对页、通用页的锁）。"""
    if STYLE == "B":
        grad_ball(c, cx, cy, r)
    elif STYLE == "A":
        c.shape(lambda d, s: d.ellipse(((cx - r) * s, (cy - r) * s, (cx + r) * s, (cy + r) * s), fill=rgb(0x1E1E20)))
    else:
        c.shape(lambda d, s: d.rectangle(((cx - r) * s, (cy - r) * s, (cx + r) * s, (cy + r) * s),
                                         outline=rgb(ACC), width=int(1.4 * s)))


def badge_ink() -> int:
    return 0xFFFFFF if STYLE == "B" else (T1 if STYLE == "A" else ACC)


# ---------------- 小图标（线描，按色） ----------------
def ic_wifi(c: Canvas, cx, cy, col=None, level=3):
    """cy 是底下圆点的圆心。"""
    col = T2 if col is None else col

    def f(d, s):
        for i, r in enumerate((5, 9, 13)):
            a = 255 if i < level else 70
            d.arc(((cx - r) * s, (cy - r) * s, (cx + r) * s, (cy + r) * s), 225, 315, fill=rgb(col, a), width=int(2.2 * s))
        d.ellipse(((cx - 1.8) * s, (cy - 1.8) * s, (cx + 1.8) * s, (cy + 1.8) * s), fill=rgb(col))
    c.shape(f)


def ic_lock(c: Canvas, cx, cy, col=0xFFFFFF, k=1.0):
    def f(d, s):
        w, h = 12 * k, 9 * k
        d.rounded_rectangle(((cx - w / 2) * s, (cy - 1 * k) * s, (cx + w / 2) * s, (cy - 1 * k + h) * s), 2 * k * s, fill=rgb(col))
        r = 4 * k
        d.arc(((cx - r) * s, (cy - 1 * k - 2 * r) * s, (cx + r) * s, (cy - 1 * k + 0.5 * r) * s), 180, 360, fill=rgb(col),
              width=int(2 * k * s))
        d.rectangle(((cx - r) * s, (cy - 4 * k) * s, (cx - r + 2 * k) * s, (cy) * s), fill=rgb(col))
        d.rectangle(((cx + r - 2 * k) * s, (cy - 4 * k) * s, (cx + r) * s, (cy) * s), fill=rgb(col))
    c.shape(f)


def ic_bolt(c: Canvas, cx, cy, col):
    c.shape(lambda d, s: d.polygon([((cx + x) * s, (cy + y) * s) for x, y in
                                    ((1.5, -8), (-5, 1.5), (-0.5, 1.5), (-1.5, 8), (5, -1.5), (0.5, -1.5))], fill=rgb(col)))


def ic_check(c: Canvas, cx, cy, col, k=1.0):
    c.shape(lambda d, s: d.line([((cx - 5 * k) * s, (cy) * s), ((cx - 1.5 * k) * s, (cy + 3.5 * k) * s),
                                 ((cx + 5.5 * k) * s, (cy - 4 * k) * s)], fill=rgb(col), width=int(2.6 * k * s), joint="curve"))


def ic_globe(c: Canvas, cx, cy, col, r=7):
    def f(d, s):
        d.ellipse(((cx - r) * s, (cy - r) * s, (cx + r) * s, (cy + r) * s), outline=rgb(col), width=int(1.6 * s))
        d.ellipse(((cx - r * 0.45) * s, (cy - r) * s, (cx + r * 0.45) * s, (cy + r) * s), outline=rgb(col), width=int(1.4 * s))
        d.line(((cx - r) * s, cy * s, (cx + r) * s, cy * s), fill=rgb(col), width=int(1.4 * s))
    c.shape(f)


def ic_power(c: Canvas, cx, cy, col, r=7):
    def f(d, s):
        d.arc(((cx - r) * s, (cy - r) * s, (cx + r) * s, (cy + r) * s), 300, 240, fill=rgb(col), width=int(2 * s))
        d.line((cx * s, (cy - r - 1) * s, cx * s, (cy - 1) * s), fill=rgb(col), width=int(2 * s))
    c.shape(f)


def ic_keyboard(c: Canvas, cx, cy, col):
    def f(d, s):
        d.rounded_rectangle(((cx - 8) * s, (cy - 5.5) * s, (cx + 8) * s, (cy + 5.5) * s), 2 * s, outline=rgb(col), width=int(1.6 * s))
        for i in range(4):
            x = cx - 5 + i * 3.4
            d.rectangle(((x - 0.8) * s, (cy - 2.5) * s, (x + 0.8) * s, (cy - 0.9) * s), fill=rgb(col))
        d.rectangle(((cx - 4) * s, (cy + 1.2) * s, (cx + 4) * s, (cy + 2.6) * s), fill=rgb(col))
    c.shape(f)


def grad_ball(c: Canvas, cx, cy, r, c0=ICE, c1=VIO):
    g = Image.new("RGBA", (2 * r * 4, 2 * r * 4))
    d = ImageDraw.Draw(g)
    for y in range(g.size[1]):
        d.line((0, y, g.size[0], y), fill=rgb(mix(c0, c1, y / (g.size[1] - 1))))
    m = Image.new("L", g.size, 0)
    ImageDraw.Draw(m).ellipse((0, 0, g.size[0] - 1, g.size[1] - 1), fill=255)
    g.putalpha(m)
    c.im.alpha_composite(g.resize((2 * r, 2 * r), Image.LANCZOS), (cx - r, cy - r))


def grad_bar(c: Canvas, x0, y0, x1, y1, pct, track_a=26):
    """进度条：B 渐变；A 白色细线；C 分段格子。"""
    if STYLE == "A":
        c.shape(lambda d, s: d.rounded_rectangle((x0 * s, (y1 - 2) * s, x1 * s, y1 * s), s, fill=rgb(0x262626)))
        c.shape(lambda d, s: d.rounded_rectangle((x0 * s, (y1 - 2) * s, (x0 + (x1 - x0) * pct) * s, y1 * s), s, fill=rgb(T1)))
        return
    if STYLE == "C":
        n = max(8, int((x1 - x0) // 8))
        on = round(n * pct)

        def seg(d, s):
            ww = (x1 - x0 - (n - 1) * 2) / n
            for i in range(n):
                x = x0 + i * (ww + 2)
                d.rectangle((x * s, (y0 - 1) * s, (x + ww) * s, (y1 + 1) * s), fill=rgb(ACC if i < on else 0x22332A))
        c.shape(seg)
        return
    c.shape(lambda d, s: d.rounded_rectangle((x0 * s, y0 * s, x1 * s, y1 * s), (y1 - y0) / 2 * s, fill=rgb(0xFFFFFF, track_a)))
    xe = x0 + (x1 - x0) * pct

    def bar(d, s):
        m = Image.new("L", (W * s, H * s), 0)
        ImageDraw.Draw(m).rounded_rectangle((x0 * s, y0 * s, xe * s, y1 * s), (y1 - y0) / 2 * s, fill=255)
        for i in range(int(x0 * s), int(xe * s) + 1):
            d.line((i, y0 * s, i, y1 * s), fill=rgb(mix(ICE, VIO, (i / s - x0) / max(1, xe - x0))))
        return m
    L = Image.new("RGBA", (W * 4, H * 4), (0, 0, 0, 0))
    m = bar(ImageDraw.Draw(L), 4)
    L.putalpha(Image.composite(L.getchannel("A"), Image.new("L", L.size, 0), m))
    c.im.alpha_composite(L.resize((W, H), Image.LANCZOS))


def pill(c: Canvas, x, y, w, h, fill_a=26, edge=0xFFFFFF, edge_a=60, fill=0xFFFFFF):
    """胶囊：B 半透明填充 + 细边；A 只有细描边（深底）；C 方角细框。"""
    if STYLE == "A":
        c.rrect(x, y, w, h, h / 2, fill=rgb(0x141414))
        c.rrect(x, y, w, h, h / 2, outline=rgb(edge, max(edge_a, 110) if edge != 0xFFFFFF else 70), width=1)
        return
    if STYLE == "C":
        c.rrect(x, y, w, h, 1, fill=rgb(ud.C_BG))
        c.rrect(x, y, w, h, 1, outline=rgb(edge, 200) if edge != 0xFFFFFF else rgb(0x3A5246), width=1)
        return
    c.rrect(x, y, w, h, h / 2, fill=rgb(fill, fill_a))
    c.rrect(x, y, w, h, h / 2, outline=rgb(edge, edge_a), width=1)


def ring(c: Canvas, cx, cy, r, w, a0, span, track_a=30, steps=60):
    """弧形进度（更新、重启）：B 冰蓝 → 靛紫渐变弧；A 白色细弧；C 刻度环。a0、span 度（0 = 3 点，顺时针）。"""
    if STYLE == "A":
        c.shape(lambda d, s: d.arc(((cx - r) * s, (cy - r) * s, (cx + r) * s, (cy + r) * s), 0, 360,
                                   fill=rgb(0x262626), width=3 * s))
        c.shape(lambda d, s: d.arc(((cx - r) * s, (cy - r) * s, (cx + r) * s, (cy + r) * s), a0, a0 + span,
                                   fill=rgb(T1), width=3 * s))
        return
    if STYLE == "C":
        def ticks(d, s):
            n = 48
            for i in range(n):
                ang = math.radians(-90 + i * 360 / n)
                on = (i * 360 / n - (a0 + 90)) % 360 < span
                r0, r1 = r - w / 2, r + w / 2
                d.line(((cx + r0 * math.cos(ang)) * s, (cy + r0 * math.sin(ang)) * s,
                        (cx + r1 * math.cos(ang)) * s, (cy + r1 * math.sin(ang)) * s),
                       fill=rgb(ACC if on else 0x22332A), width=int(2 * s))
        c.shape(ticks)
        return
    c.shape(lambda d, s: d.arc(((cx - r) * s, (cy - r) * s, (cx + r) * s, (cy + r) * s), 0, 360,
                               fill=rgb(0xFFFFFF, track_a), width=w * s))
    for i in range(steps):   # 渐变弧：分段画
        b0 = a0 + span * i / steps
        b1 = a0 + span * (i + 1) / steps + (0.6 if steps == 60 else 0.5)
        col = mix(ICE, VIO, i / steps)
        c.shape(lambda d, s, b0=b0, b1=b1, col=col: d.arc(((cx - r) * s, (cy - r) * s, (cx + r) * s, (cy + r) * s),
                                                          b0, b1, fill=rgb(col), width=w * s))


# ---------------- 状态栏（不画实心条） ----------------
def status_bar(c: Canvas, name: str = DEV, name_col=None, badge: str | None = None, hid: str | None = None):
    name_col = T2 if name_col is None else name_col
    x = 12
    if badge:   # 恢复模式徽章：琥珀
        f = sans(20, 600)
        w = c.width(badge, f) + 16
        pill(c, x - 2, 2, w, 20, fill=AMBER, fill_a=46, edge=AMBER, edge_a=150)
        c.text(x - 2 + w / 2, 18, badge, f, AMBER, anchor="ms")
        x += w + 6
    f = tf(name, 20, 500)
    if x + c.width(name, f) > 284:   # 等宽放不下（如恢复模式徽章之后），退回 Noto，别压住右边图标
        f = sans(20, 500)
    c.text(x, 18, name, f, name_col)
    ic_wifi(c, 300, 17, T2)
    if hid:
        ic_keyboard(c, 274, 12, AMBER if hid == "active" else T2)


# ---------------- 页面 ----------------
def boot():
    c = bg()
    size = 56
    mk = ub.mark(size, STYLE)
    if STYLE == "B":
        c.glow(160, 58 + 18, 34, VIO, 70, 16)
    c.im.alpha_composite(mk, (160 - size // 2, 58 - size // 2))
    if STYLE == "C":   # 字标：键灵 + 等宽 KEYLING（ui_brand.py 的 boot-C）
        f1, f2 = sans(24, 500), mono(24, 400)
        if EN:
            c.text(160, 116, "KEYLING", f2, ACC, anchor="ms", track=3)
        else:
            w1, w2 = c.width("键灵", f1), c.width("KEYLING", f2, 3)
            x0 = 160 - (w1 + 12 + w2) / 2
            c.text(x0, 116, "键灵", f1, T1)
            c.text(x0 + w1 + 12, 116, "KEYLING", f2, ACC, track=3)
    elif EN:
        c.text(160, 116, "Keyling", sans(32, 600 if STYLE == "B" else 500), T1, anchor="ms")
    else:
        f1, f2 = sans(32, 600 if STYLE == "B" else 500), sans(24, 400 if STYLE == "B" else 300)
        w1, w2 = c.width("键灵", f1), c.width("Keyling", f2)
        x0 = 160 - (w1 + 10 + w2) / 2
        c.text(x0, 116, "键灵", f1, T1)
        c.text(x0 + w1 + 10, 116, "Keyling", f2, T2)
    # 版本放右上角（开机页整屏、没有状态栏），底行只放提示，英文长句也放得下
    ver = T("内核 0.1.0", "Kernel 0.1.0") if STYLE != "C" else "v0.1.0"
    c.text(306, 20, ver, tf(ver, 20), T3, anchor="rs")
    hint = T("按 BOOT 进入恢复", "Press BOOT for rescue") if STYLE != "C" else T("[BOOT] 进入恢复", "[BOOT] rescue")
    c.text(160, 150, hint, tf(hint, 20) if STYLE != "C" else (mono(20) if EN else sans(20, 400)), T2, anchor="ms")
    grad_bar(c, 16, 160, 304, 163, 0.62)
    return c


def qr_tile(c: Canvas, x, y, size=128):
    """配网二维码：29 格（版本 3，配网串的实际大小）× 每格 4 px = 116，白底方块 128，每边只留 6 px（约 1.5 格）。
    固件里 lv_qrcode 按整数倍放大、余数变成内部留白：画布要取「格数 × 最大整数倍」，别再给一个凑不整的尺寸
    （现行 108 px 画布只能放大 3 倍 = 87 px，每边白约 20 px，站长 12-02 嫌留白太多、不好对焦）。
    三种风格都是白底（扫码要），只有外框画法不同：B 圆角 + 投影，A 圆角无投影，C 方角 + 一圈主色细框。"""
    if STYLE == "B":
        c.rrect(x, y + 3, size, size, 12, fill=rgb(0x000000, 80), blur=6)
        c.rrect(x, y, size, size, 12, fill=rgb(0xFFFFFF))
    elif STYLE == "A":
        c.rrect(x, y, size, size, 12, fill=rgb(0xFFFFFF))
    else:
        c.rrect(x - 3, y - 3, size + 6, size + 6, 2, outline=rgb(ACC, 200), width=1)
        c.rrect(x, y, size, size, 1, fill=rgb(0xFFFFFF))
    n, m = 29, 4
    ox, oy = x + (size - n * m) / 2, y + (size - n * m) / 2
    rnd = random.Random(7)
    cells = [[rnd.random() < 0.48 for _ in range(n)] for _ in range(n)]

    def finder(r0, c0):
        for r in range(7):
            for k in range(7):
                on = r in (0, 6) or k in (0, 6) or (2 <= r <= 4 and 2 <= k <= 4)
                cells[r0 + r][c0 + k] = on
        for r in range(-1, 8):
            for k in range(-1, 8):
                if 0 <= r0 + r < n and 0 <= c0 + k < n and not (0 <= r < 7 and 0 <= k < 7):
                    cells[r0 + r][c0 + k] = False
    finder(0, 0)
    finder(0, n - 7)
    finder(n - 7, 0)

    def f(d, s):
        for r in range(n):
            for k in range(n):
                if cells[r][k]:
                    d.rectangle(((ox + k * m) * s, (oy + r * m) * s, (ox + k * m + m) * s - 1, (oy + r * m + m) * s - 1),
                                fill=rgb(0x0A0E15))
    c.shape(f)


def provision(exit_hint: bool = False):
    c = bg()
    status_bar(c)
    qr_tile(c, 12, 34)
    x = 152
    c.text(x, 56, T("扫码连接", "Scan to join"), tf(T("扫码连接", "Scan to join"), 24, 600), T1)
    ic_wifi(c, x + 8, 80, T2)
    c.text(x + 22, 82, DEV, sans(20, 400), T2)   # 热点名：等宽字体在 C 里会顶到屏幕右沿
    c.text(x, 106, T("密码", "Password"), tf(T("密码", "Password"), 20), T3)
    c.text(x - 1, 136, "12345678", tf("12345678", 32, 600) if STYLE != "C" else mono(32, 400), ACC)
    if exit_hint:
        ic_power(c, x + 8, 155, ACC)
        c.text(x + 22, 162, T("按住 5 秒退出", "Hold 5s to exit"), sans(20, 400), T2)
    else:
        ic_globe(c, x + 8, 155, T3)
        c.text(x + 22, 162, "192.168.4.1", tf("192.168.4.1", 20), T3)
    return c


def ota():
    c = bg()
    status_bar(c)
    cx, cy, r, w = 74, 98, 46, 8
    pct = 0.62
    ring(c, cx, cy, r, w, -90, 360 * pct)
    f = sans(32, 600) if STYLE != "C" else mono(32, 400)
    fu = sans(20, 500) if STYLE != "C" else mono(20)
    wv = c.width("62", f)
    wu = c.width("%", fu)
    c.text(cx - (wv + wu + 2) / 2, cy + 11, "62", f, T1)
    c.text(cx - (wv + wu + 2) / 2 + wv + 2, cy + 11, "%", fu, T2)
    x = 140
    c.text(x, 70, T("正在更新", "Updating"), tf(T("正在更新", "Updating"), 32, 600), T1)
    c.text(x, 98, T("写入 内核 B", "Kernel B"), tf(T("写入 内核 B", "Kernel B"), 20), T2)
    c.text(x, 122, "1.12 / 1.80 MB", tf("1.12 / 1.80 MB", 20), T3)
    warn = T("请勿断电", "Don't unplug")
    fw = sans(20, 600)   # 胶囊里的字一律 Noto（C 的等宽英文会撑出屏幕）
    pw = c.width(warn, fw) + 40
    pill(c, x, 134, pw, 28, fill=AMBER, fill_a=40, edge=AMBER, edge_a=170)
    ic_bolt(c, x + 15, 148, AMBER)
    c.text(x + 28, 155, warn, fw, AMBER)
    return c


def pair(name="Chrome · Windows", code="4821", left=0.72):
    c = bg()
    status_bar(c)
    card(c, 10, 30, 300, 136, r=18)
    badge_ball(c, 36, 58, 16)
    ic_lock(c, 36, 59, badge_ink())
    c.text(62, 54, T("配对请求", "Pairing request"), sans(20, 600), T1)
    c.text(62, 78, name, tf(name, 20), T2)
    c.text(294, 124, code, sans(48, 600) if STYLE != "C" else mono(48, 400), ACC, anchor="rs")
    c.text(24, 116, T("单击 BOOT 允许", "Click to allow"), sans(20, 600), T1)
    c.text(24, 144, T("双击拒绝", "Double-click to deny"), sans(20, 400), T3)
    grad_bar(c, 24, 154, 296, 157, left)
    return c


def home_under():
    """主屏作提示条的底：各风格自己的闲时主页（B1 / A1 / C1）。"""
    if STYLE == "B":
        c = ud.b_bg()
        c.text(160, 92, "14:32", sans(72, 500), T1, anchor="ms", track=-1)
        c.text(160, 120, T("12月2日 星期三", "Wednesday, Dec 2"), sans(20, 400), T2, anchor="ms")
        return c
    ud.EN = EN
    c = Canvas()
    c.im = (ud.a1() if STYLE == "A" else ud.c1()).copy()
    return c


def toast(c: Canvas, text: str, icon: str, col: int):
    f = sans(20, 600)
    w = c.width(text, f) + 56
    x, y, h = 160 - w / 2, 130, 34
    if STYLE == "B":
        c.rrect(x, y + 3, w, h, h / 2, fill=rgb(0x000000, 90), blur=6)
        pill(c, x, y, w, h, fill_a=36, edge=col, edge_a=120)
    elif STYLE == "A":   # A1 的日期在屏幕下部：提示条带一条底色带盖住主屏底部，免得和日期叠在一起
        c.shape(lambda d, s: d.rectangle((0, (y - 8) * s, W * s, H * s), fill=rgb(ud.A_BG)))
        c.rrect(x, y, w, h, h / 2, fill=rgb(0x161616))
        c.rrect(x, y, w, h, h / 2, outline=rgb(col, 150), width=1)
    else:                # C1 的日期与秒刻度也在下部（日期顶在 y≈114）：底色带从时钟下面开始，带顶一条细线
        c.shape(lambda d, s: d.rectangle((0, (y - 20) * s, W * s, H * s), fill=rgb(ud.C_BG)))
        c.shape(lambda d, s: d.rectangle((12 * s, (y - 20) * s, (W - 12) * s, (y - 19) * s - 1), fill=rgb(ud.C_LINE)))
        c.rrect(x, y, w, h, 2, fill=rgb(ud.C_BG))
        c.rrect(x, y, w, h, 2, outline=rgb(col, 210), width=1)
    if STYLE == "C":
        c.shape(lambda d, s: d.rectangle(((x + 8) * s, (y + 6) * s, (x + 30) * s, (y + 28) * s), fill=rgb(col)))
    else:
        c.shape(lambda d, s: d.ellipse(((x + 8) * s, (y + 6) * s, (x + 30) * s, (y + 28) * s), fill=rgb(col)))
    if icon == "check":
        ic_check(c, x + 19, y + 17, INK, 0.85)
    else:
        ic_keyboard(c, x + 19, y + 17, INK)
    c.text(x + 40, y + 24, text, f, T1)
    return c


def paired():
    return toast(home_under(), T("已配对 · Chrome", "Paired · Chrome"), "check", OK)


def hid_stopped():
    return toast(home_under(), T("HID 已急停 · 主机", "Emergency stop · Host"), "key", AMBER)


def identify():
    c = bg()
    status_bar(c)
    # 光圈淡一些、往外扩，别压住文字（设备上是向外扩散的动画）
    rc = ICE if STYLE == "B" else (T1 if STYLE == "A" else ACC)
    for r, a in ((76, 30), (62, 45), (48, 60)):
        if STYLE == "C":   # 虚线圈
            c.shape(lambda d, s, r=r, a=a: [d.arc(((160 - r) * s, (98 - r) * s, (160 + r) * s, (98 + r) * s), k, k + 5,
                                                  fill=rgb(rc, a + 20), width=int(1.5 * s)) for k in range(0, 360, 10)])
        else:
            c.shape(lambda d, s, r=r, a=a: d.ellipse(((160 - r) * s, (98 - r) * s, (160 + r) * s, (98 + r) * s),
                                                     outline=rgb(rc, a if STYLE == "B" else a // 2), width=int(1.5 * s)))
    if STYLE == "B":
        c.glow(160, 98, 44, ICE, 36, 20)
    c.text(160, 74, T("找设备", "Find device"), tf(T("找设备", "Find device"), 20), T2, anchor="ms")
    c.text(160, 112, DEV, sans(32, 600) if STYLE != "C" else mono(32, 400), T1, anchor="ms")
    c.text(160, 148, T("设备正在闪灯", "LED is flashing"), tf(T("设备正在闪灯", "LED is flashing"), 20), T3, anchor="ms")
    return c


def reboot():
    c = bg()
    status_bar(c)
    ring(c, 160, 88, 22, 5, -60, 200, track_a=24, steps=30)
    c.text(160, 142, T("正在重启", "Restarting"), tf(T("正在重启", "Restarting"), 24, 600), T1, anchor="ms")
    return c


def stopped():
    """急停面板（主屏，不画状态栏）：宏名在卡片右上。"""
    c = bg()
    card(c, 8, 10, 304, 152, r=20, edge=RED, edge_a=110)
    if STYLE == "C":
        c.shape(lambda d, s: d.rectangle((22 * s, 30 * s, 58 * s, 66 * s), fill=rgb(RED)))
    else:
        c.shape(lambda d, s: d.ellipse((22 * s, 30 * s, 58 * s, 66 * s), fill=rgb(RED)))
    c.shape(lambda d, s: d.rounded_rectangle((34 * s, 42 * s, 46 * s, 54 * s), 2 * s, fill=rgb(0xFFFFFF)))
    c.text(70, 58, T("已停止", "Stopped"), tf(T("已停止", "Stopped"), 32, 600), T1)
    c.text(296, 34, T("填单", "Fill form"), sans(20, 500), T3, anchor="rs")
    c.text(71, 84, T("主机急停 · 键已松开", "Host · Keys released"), sans(20, 500), mix(RED, 0xFFFFFF, 0.25))
    line = rgb(0xFFFFFF, 28) if STYLE == "B" else rgb(A_LINE if STYLE == "A" else 0x28392F)
    c.shape(lambda d, s: d.rectangle((22 * s, 98 * s, 298 * s, 99 * s - 1), fill=line))
    c.text(22, 124, T("停在第 12 轮 3/7 保存", "Stopped at round 12, 3/7 Save"), sans(20, 400), T2)
    c.text(22, 150, T("再单击 BOOT 从第 1 步开始", "Click BOOT to start over"), sans(20, 600), T1)
    return c


def rescue_home():
    c = bg()
    status_bar(c, badge=T("恢复模式", "Rescue mode"))
    c.text(14, 86, "14:32", sans(48, 600) if STYLE != "C" else mono(48, 300), T1, track=-1 if STYLE != "C" else 0)
    # 右栏：日期（含星期）一行、恢复固件版本一行（卡片里只留「等待推送内核」，英文放得下）
    c.text(306, 60, T("12月2日 星期三", "Wed, Dec 2"), tf(T("12月2日 星期三", "Wed, Dec 2"), 20), T2, anchor="rs")
    c.text(306, 84, T("恢复 0.1.0", "Rescue 0.1.0"), tf(T("恢复 0.1.0", "Rescue 0.1.0"), 20), T3, anchor="rs")
    card(c, 10, 100, 300, 64, r=16, edge=AMBER, edge_a=110)
    ic_wifi(c, 28, 128, ACC)
    c.text(42, 130, "192.168.4.31", sans(24, 600) if STYLE != "C" else mono(20, 400), T1)
    on = T("在线", "Online")
    fo = tf(on, 20)
    c.text(296, 128, on, fo, T2, anchor="rs")
    dx = 296 - c.width(on, fo) - 12
    c.shape(lambda d, s: d.ellipse(((dx - 4) * s, (121 - 4) * s, (dx + 4) * s, (121 + 4) * s), fill=rgb(OK)))
    c.text(24, 154, T("等待推送内核", "Waiting for kernel push"), sans(20, 500), AMBER)
    return c


def generic():
    """通用系统页（没挂专门页时，如恢复固件里的配对请求）：图标 + 标题 + 细节。"""
    c = bg()
    status_bar(c)
    badge_ball(c, 160, 70, 22)
    ic_lock(c, 160, 72, badge_ink(), 1.3)
    c.text(160, 122, T("配对请求", "Pairing request"), sans(24, 600), T1, anchor="ms")
    c.text(160, 150, "Chrome · Windows", sans(20, 400), T2, anchor="ms")
    return c


PAGES = [
    ("03-boot", T, "开机", "Boot", boot),
    ("04-provision", T, "配网（地址）", "Wi-Fi setup (address)", provision),
    ("04b-provision-exit", T, "配网（退出提示，与地址轮换）", "Wi-Fi setup (exit hint)", lambda: provision(True)),
    ("05-ota", T, "接收更新", "Receiving update", ota),
    ("11-pair", T, "配对请求", "Pairing request", pair),
    ("12-pair-agent", T, "配对请求 · Agent", "Pairing request · Agent", lambda: pair("Claude Code", "0937", 0.32)),
    ("13-paired", T, "已配对（提示条）", "Paired (toast)", paired),
    ("06-identify", T, "找设备", "Find device", identify),
    ("07-reboot", T, "正在重启", "Restarting", reboot),
    ("02-toast", T, "提示条 · HID 急停", "Toast · emergency stop", hid_stopped),
    ("09-stopped", T, "急停面板（主屏）", "Stop panel (main screen)", stopped),
    ("10-rescue", T, "恢复固件主页", "Rescue home", rescue_home),
    ("14-generic", T, "通用系统页", "Generic page", generic),
]


def run(style: str, lang: str):
    global EN
    use_style(style)
    EN = lang == "en"
    out = ROOT / "out" / "ui" / "styles" / (f"{style}-en" if EN else style)
    out.mkdir(parents=True, exist_ok=True)
    ims = []
    for name, _, zh, en, fn in PAGES:
        im = fn().im.convert("RGB")
        im.save(out / f"{name}.png")
        ims.append((f"{name}  {en if EN else zh}", im))
    sc, pad, top, cols = 2, 16, 34, 3
    rows = math.ceil(len(ims) / cols)
    S = Image.new("RGB", (cols * W * sc + (cols + 1) * pad, rows * (H * sc + top + pad) + pad), (28, 28, 30))
    d = ImageDraw.Draw(S)
    for i, (lab, im) in enumerate(ims):
        r, k = divmod(i, cols)
        x, y = pad + k * (W * sc + pad), pad + r * (H * sc + top + pad)
        d.text((x, y + 24), lab, font=sans(22, 500), fill=(230, 230, 230), anchor="ls")
        S.paste(im.resize((W * sc, H * sc), Image.NEAREST), (x, y + top))
    S.save(out / "sheet.png")
    print("样张：", out)


if __name__ == "__main__":
    args = sys.argv[1:]
    styles = [args[i + 1] for i, a in enumerate(args) if a == "--style"] or ["B", "A", "C"]
    for st in styles:
        run(st, "zh")
        run(st, "en")
