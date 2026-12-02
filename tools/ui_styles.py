"""B 柔光风格的系统页样张（docs/ui-arch.md 第 7 节工作包 H）。

照现行系统页（out/ui/crystal/、ui_pages.c、ui_pair.c、stick_ui.c）的信息项与文字，只换成 B 风格：
系统页保留顶部 24 px 状态栏（不画实心条，和柔光背景融合）；一套版式（以后 A、C 只换样式）；安全标识琥珀不变；
文字不小于 20 号，字号只用 20 / 24 / 32 / 48（数字展示字号另算）。
主屏（主页、监视页）去掉状态栏：提示条、急停面板画在主屏上。

用法（仓库根目录）：uv run --with pillow python tools/ui_styles.py
输出 out/ui/styles/B/ 与 out/ui/styles/B-en/：各页 PNG（320×172）与 sheet.png（2 倍拼版）。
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
from ui_directions import Canvas, W, H, rgb, mix, sans  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
T1, T2, T3 = ud.B_T1, ud.B_T2, ud.B_T3
ICE, VIO, AMBER = ub.ICE, ub.VIO, ud.AMBER
OK, RED = 0x3EE08F, 0xFF5A5F
BAR = 24
EN = False
DEV = "stick-cb1fd4"


def T(zh: str, en: str) -> str:
    return en if EN else zh


# ---------------- 小图标（线描，按色） ----------------
def ic_wifi(c: Canvas, cx, cy, col=T2, level=3):
    """cy 是底下圆点的圆心。"""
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
    c.rrect(x, y, w, h, h / 2, fill=rgb(fill, fill_a))
    c.rrect(x, y, w, h, h / 2, outline=rgb(edge, edge_a), width=1)


# ---------------- 状态栏（不画实心条） ----------------
def status_bar(c: Canvas, name: str = DEV, name_col=T2, badge: str | None = None, hid: str | None = None):
    x = 12
    if badge:   # 恢复模式徽章：琥珀
        f = sans(20, 600)
        w = c.width(badge, f) + 16
        pill(c, x - 2, 2, w, 20, fill=AMBER, fill_a=46, edge=AMBER, edge_a=150)
        c.text(x - 2 + w / 2, 18, badge, f, AMBER, anchor="ms")
        x += w + 6
    c.text(x, 18, name, sans(20, 500), name_col)
    ic_wifi(c, 300, 17, T2)
    if hid:
        ic_keyboard(c, 274, 12, AMBER if hid == "active" else T2)


# ---------------- 页面 ----------------
def boot():
    c = ud.b_bg()
    size = 56
    mk = ub.mark(size, "B")
    c.glow(160, 58 + 18, 34, VIO, 70, 16)
    c.im.alpha_composite(mk, (160 - size // 2, 58 - size // 2))
    if EN:
        c.text(160, 116, "Keyling", sans(32, 600), T1, anchor="ms")
    else:
        f1, f2 = sans(32, 600), sans(24, 400)
        w1, w2 = c.width("键灵", f1), c.width("Keyling", f2)
        x0 = 160 - (w1 + 10 + w2) / 2
        c.text(x0, 116, "键灵", f1, T1)
        c.text(x0 + w1 + 10, 116, "Keyling", f2, T2)
    # 版本放右上角（开机页整屏、没有状态栏），底行只放提示，英文长句也放得下
    c.text(306, 20, T("内核 0.1.0", "Kernel 0.1.0"), sans(20, 400), T3, anchor="rs")
    c.text(160, 150, T("按 BOOT 进入恢复", "Press BOOT for rescue"), sans(20, 400), T2, anchor="ms")
    grad_bar(c, 16, 160, 304, 163, 0.62)
    return c


def qr_tile(c: Canvas, x, y, size=128):
    """配网二维码：29 格（版本 3，配网串的实际大小）× 每格 4 px = 116，白底方块 128，每边只留 6 px（约 1.5 格）。
    固件里 lv_qrcode 按整数倍放大、余数变成内部留白：画布要取「格数 × 最大整数倍」，别再给一个凑不整的尺寸
    （现行 108 px 画布只能放大 3 倍 = 87 px，每边白约 20 px，站长 12-02 嫌留白太多、不好对焦）。"""
    c.rrect(x, y + 3, size, size, 12, fill=rgb(0x000000, 80), blur=6)
    c.rrect(x, y, size, size, 12, fill=rgb(0xFFFFFF))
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
    c = ud.b_bg()
    status_bar(c)
    qr_tile(c, 12, 34)
    x = 152
    c.text(x, 56, T("扫码连接", "Scan to join"), sans(24, 600), T1)
    ic_wifi(c, x + 8, 80, T2)
    c.text(x + 22, 82, DEV, sans(20, 400), T2)
    c.text(x, 106, T("密码", "Password"), sans(20, 400), T3)
    c.text(x - 1, 136, "12345678", sans(32, 600), ICE)
    if exit_hint:
        ic_power(c, x + 8, 155, ICE)
        c.text(x + 22, 162, T("按住 5 秒退出", "Hold 5s to exit"), sans(20, 400), T2)
    else:
        ic_globe(c, x + 8, 155, T3)
        c.text(x + 22, 162, "192.168.4.1", sans(20, 400), T3)
    return c


def ota():
    c = ud.b_bg()
    status_bar(c)
    cx, cy, r, w = 74, 98, 46, 8
    pct = 0.62
    c.shape(lambda d, s: d.arc(((cx - r) * s, (cy - r) * s, (cx + r) * s, (cy + r) * s), 0, 360,
                               fill=rgb(0xFFFFFF, 30), width=w * s))
    steps = 60
    for i in range(steps):   # 渐变弧：分段画
        a0 = -90 + 360 * pct * i / steps
        a1 = -90 + 360 * pct * (i + 1) / steps + 0.6
        col = mix(ICE, VIO, i / steps)
        c.shape(lambda d, s, a0=a0, a1=a1, col=col: d.arc(((cx - r) * s, (cy - r) * s, (cx + r) * s, (cy + r) * s),
                                                          a0, a1, fill=rgb(col), width=w * s))
    f = sans(32, 600)
    wv = c.width("62", f)
    wu = c.width("%", sans(20, 500))
    c.text(cx - (wv + wu + 2) / 2, cy + 11, "62", f, T1)
    c.text(cx - (wv + wu + 2) / 2 + wv + 2, cy + 11, "%", sans(20, 500), T2)
    x = 140
    c.text(x, 70, T("正在更新", "Updating"), sans(32, 600), T1)
    c.text(x, 98, T("写入 内核 B", "Kernel B"), sans(20, 400), T2)
    c.text(x, 122, "1.12 / 1.80 MB", sans(20, 400), T3)
    warn = T("请勿断电", "Don't unplug")
    fw = sans(20, 600)
    pw = c.width(warn, fw) + 40
    pill(c, x, 134, pw, 28, fill=AMBER, fill_a=40, edge=AMBER, edge_a=170)
    ic_bolt(c, x + 15, 148, AMBER)
    c.text(x + 28, 155, warn, fw, AMBER)
    return c


def pair(name="Chrome · Windows", code="4821", left=0.72):
    c = ud.b_bg()
    status_bar(c)
    ud.b_card(c, 10, 30, 300, 136, r=18)
    grad_ball(c, 36, 58, 16)
    ic_lock(c, 36, 59, 0xFFFFFF)
    c.text(62, 54, T("配对请求", "Pairing request"), sans(20, 600), T1)
    c.text(62, 78, name, sans(20, 400), T2)
    c.text(294, 124, code, sans(48, 600), ICE, anchor="rs")
    c.text(24, 116, T("单击 BOOT 允许", "Click to allow"), sans(20, 600), T1)
    c.text(24, 144, T("双击拒绝", "Double-click to deny"), sans(20, 400), T3)
    grad_bar(c, 24, 154, 296, 157, left)
    return c


def home_under():
    """主屏（B1）作提示条的底：时钟主页。"""
    c = ud.b_bg()
    c.text(160, 92, "14:32", sans(72, 500), T1, anchor="ms", track=-1)
    c.text(160, 120, T("12月2日 星期三", "Wednesday, Dec 2"), sans(20, 400), T2, anchor="ms")
    return c


def toast(c: Canvas, text: str, icon: str, col: int):
    f = sans(20, 600)
    w = c.width(text, f) + 56
    x, y, h = 160 - w / 2, 130, 34
    c.rrect(x, y + 3, w, h, h / 2, fill=rgb(0x000000, 90), blur=6)
    pill(c, x, y, w, h, fill_a=36, edge=col, edge_a=120)
    c.shape(lambda d, s: d.ellipse(((x + 8) * s, (y + 6) * s, (x + 30) * s, (y + 28) * s), fill=rgb(col)))
    if icon == "check":
        ic_check(c, x + 19, y + 17, 0x0A0E15, 0.85)
    else:
        ic_keyboard(c, x + 19, y + 17, 0x0A0E15)
    c.text(x + 40, y + 24, text, f, T1)
    return c


def paired():
    return toast(home_under(), T("已配对 · Chrome", "Paired · Chrome"), "check", OK)


def hid_stopped():
    return toast(home_under(), T("HID 已急停 · 主机", "Emergency stop · Host"), "key", AMBER)


def identify():
    c = ud.b_bg()
    status_bar(c)
    # 光圈淡一些、往外扩，别压住文字（设备上是向外扩散的动画）
    for r, a in ((76, 30), (62, 45), (48, 60)):
        c.shape(lambda d, s, r=r, a=a: d.ellipse(((160 - r) * s, (98 - r) * s, (160 + r) * s, (98 + r) * s),
                                                 outline=rgb(ICE, a), width=int(1.5 * s)))
    c.glow(160, 98, 44, ICE, 36, 20)
    c.text(160, 74, T("找设备", "Find device"), sans(20, 400), T2, anchor="ms")
    c.text(160, 112, DEV, sans(32, 600), T1, anchor="ms")
    c.text(160, 148, T("设备正在闪灯", "LED is flashing"), sans(20, 400), T3, anchor="ms")
    return c


def reboot():
    c = ud.b_bg()
    status_bar(c)
    cx, cy, r = 160, 88, 22
    c.shape(lambda d, s: d.arc(((cx - r) * s, (cy - r) * s, (cx + r) * s, (cy + r) * s), 0, 360,
                               fill=rgb(0xFFFFFF, 24), width=5 * s))
    for i in range(30):
        a0, a1 = -60 + 200 * i / 30, -60 + 200 * (i + 1) / 30 + 0.5
        col = mix(ICE, VIO, i / 30)
        c.shape(lambda d, s, a0=a0, a1=a1, col=col: d.arc(((cx - r) * s, (cy - r) * s, (cx + r) * s, (cy + r) * s),
                                                          a0, a1, fill=rgb(col), width=5 * s))
    c.text(160, 142, T("正在重启", "Restarting"), sans(24, 600), T1, anchor="ms")
    return c


def stopped():
    """急停面板（主屏，不画状态栏）：宏名在卡片右上。"""
    c = ud.b_bg()
    ud.b_card(c, 8, 10, 304, 152, r=20, edge=RED, edge_a=110)
    c.shape(lambda d, s: d.ellipse((22 * s, 30 * s, 58 * s, 66 * s), fill=rgb(RED)))
    c.shape(lambda d, s: d.rounded_rectangle((34 * s, 42 * s, 46 * s, 54 * s), 2 * s, fill=rgb(0xFFFFFF)))
    c.text(70, 58, T("已停止", "Stopped"), sans(32, 600), T1)
    c.text(296, 34, T("填单", "Fill form"), sans(20, 500), T3, anchor="rs")
    c.text(71, 84, T("主机急停 · 键已松开", "Host · Keys released"), sans(20, 500), mix(RED, 0xFFFFFF, 0.25))
    c.shape(lambda d, s: d.rectangle((22 * s, 98 * s, 298 * s, 99 * s - 1), fill=rgb(0xFFFFFF, 28)))
    c.text(22, 124, T("停在第 12 轮 3/7 保存", "Stopped at round 12, 3/7 Save"), sans(20, 400), T2)
    c.text(22, 150, T("再单击 BOOT 从第 1 步开始", "Click BOOT to start over"), sans(20, 600), T1)
    return c


def rescue_home():
    c = ud.b_bg()
    status_bar(c, badge=T("恢复模式", "Rescue mode"))
    c.text(14, 86, "14:32", sans(48, 600), T1, track=-1)
    # 右栏：日期（含星期）一行、恢复固件版本一行（卡片里只留「等待推送内核」，英文放得下）
    c.text(306, 60, T("12月2日 星期三", "Wed, Dec 2"), sans(20, 400), T2, anchor="rs")
    c.text(306, 84, T("恢复 0.1.0", "Rescue 0.1.0"), sans(20, 400), T3, anchor="rs")
    ud.b_card(c, 10, 100, 300, 64, r=16, edge=AMBER, edge_a=110)
    ic_wifi(c, 28, 128, ICE)
    c.text(42, 130, "192.168.4.31", sans(24, 600), T1)
    on = T("在线", "Online")
    fo = sans(20, 400)
    c.text(296, 128, on, fo, T2, anchor="rs")
    dx = 296 - c.width(on, fo) - 12
    c.shape(lambda d, s: d.ellipse(((dx - 4) * s, (121 - 4) * s, (dx + 4) * s, (121 + 4) * s), fill=rgb(OK)))
    c.text(24, 154, T("等待推送内核", "Waiting for kernel push"), sans(20, 500), AMBER)
    return c


def generic():
    """通用系统页（没挂专门页时，如恢复固件里的配对请求）：图标 + 标题 + 细节。"""
    c = ud.b_bg()
    status_bar(c)
    grad_ball(c, 160, 70, 22)
    ic_lock(c, 160, 72, 0xFFFFFF, 1.3)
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


def run(lang: str):
    global EN
    EN = lang == "en"
    out = ROOT / "out" / "ui" / "styles" / ("B-en" if EN else "B")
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
    run("zh")
    run("en")
