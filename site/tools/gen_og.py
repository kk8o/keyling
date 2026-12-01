# 生成分享卡片 og.png（1200×630）与 apple-touch-icon.png（180×180）。
# 不属于日常构建：只在改了标志或标语时重跑，产物进 git。需要 Pillow 与 Noto Sans SC 可变字体。
#   python site/tools/gen_og.py site/public/assets/img/og.png site/public/apple-touch-icon.png [字体.ttf]
import sys
from PIL import Image, ImageDraw, ImageFont, ImageFilter

OUT_OG, OUT_ICON = sys.argv[1], sys.argv[2]
FONT = sys.argv[3] if len(sys.argv) > 3 else r"C:\Windows\Fonts\NotoSansSC-VF.ttf"
A, B = (0x4C, 0xC9, 0xFF), (0x8B, 0x7C, 0xFF)

def font(size, w):
    f = ImageFont.truetype(FONT, size)
    f.set_variation_by_axes([w])
    return f

def lerp(a, b, t):
    return tuple(round(a[i] + (b[i] - a[i]) * t) for i in range(3))

def diag(size, a, b):
    w, h = size
    img = Image.new("RGB", size)
    px = img.load()
    for y in range(h):
        for x in range(w):
            px[x, y] = lerp(a, b, (x / w + y / h) / 2)
    return img

def logo(s):
    """s：边长像素。按 viewBox -21..21 画。"""
    S = s * 4
    k = S / 42
    def p(x, y): return ((x + 21) * k, (y + 21) * k)
    base = diag((S, S), A, B).convert("RGBA")
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, S - 1, S - 1), radius=12 * k, fill=255)
    hi = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    ImageDraw.Draw(hi).rounded_rectangle((*p(-19, -19.5), *p(19, -1.5)), radius=10 * k, fill=(255, 255, 255, 76))
    base = Image.alpha_composite(base, hi)
    d = ImageDraw.Draw(base)
    w = round(4.2 * k)
    def line(a, b):
        d.line((*p(*a), *p(*b)), fill="white", width=w)
        for q in (a, b):
            x, y = p(*q)
            d.ellipse((x - w / 2, y - w / 2, x + w / 2, y + w / 2), fill="white")
    line((-7, -10), (-7, 10)); line((-6, 2), (6, -10)); line((-2.5, -1.5), (7, 10))
    star = [(11.5, -14.5), (12.35, -11.35), (15.5, -10.5), (12.35, -9.65), (11.5, -6.5), (10.65, -9.65), (7.5, -10.5), (10.65, -11.35)]
    d.polygon([p(*q) for q in star], fill="white")
    out = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    out.paste(base, (0, 0), mask)
    return out.resize((s, s), Image.LANCZOS)

# ---- og
W, H = 1200, 630
bg = Image.new("RGB", (W, H))
px = bg.load()
for y in range(H):
    c = lerp((0x0D, 0x12, 0x1B), (0x07, 0x0A, 0x10), y / H)
    for x in range(W):
        px[x, y] = c
glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
gd = ImageDraw.Draw(glow)
gd.ellipse((720, -260, 1380, 400), fill=(*B, 70))
gd.ellipse((520, 300, 1040, 820), fill=(*A, 40))
glow = glow.filter(ImageFilter.GaussianBlur(140))
bg = Image.alpha_composite(bg.convert("RGBA"), glow)
d = ImageDraw.Draw(bg)
bg.alpha_composite(logo(104), (88, 92))
d.text((216, 100), "键灵", font=font(60, 700), fill=(0xF1, 0xF4, 0xF8))
d.text((348, 108), "Keyling", font=font(52, 500), fill=(0xAA, 0xB4, 0xC5))
d.text((84, 262), "给 Agent 一双手", font=font(108, 800), fill=(0xF1, 0xF4, 0xF8))
d.text((88, 420), "开源的 USB 键盘鼠标固件与主机工具", font=font(40, 500), fill=(0xAA, 0xB4, 0xC5))
d.text((88, 478), "插上电脑免驱可用，由脚本或 AI Agent 经 Wi-Fi 驱动", font=font(32, 400), fill=(0x85, 0x91, 0xA6))
d.text((88, 548), "keyling.dev", font=font(30, 600), fill=A)
bar = diag((1200, 8), A, B)
bg.paste(bar, (0, H - 8))
bg.convert("RGB").save(OUT_OG, optimize=True)

# ---- apple-touch-icon：不透明底，四周留边
icon = Image.new("RGB", (180, 180), (0x0B, 0x0F, 0x16)).convert("RGBA")
icon.alpha_composite(logo(148), (16, 16))
icon.convert("RGB").save(OUT_ICON, optimize=True)
print("ok")
