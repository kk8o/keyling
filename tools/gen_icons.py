"""生成系统界面的线性图标（LVGL A8 图，运行时按样式 image_recolor 上色）。

画法与样张同源（tools/ui_mockup.py 的 Canvas.icon，24 格、圆头线），4 倍超采样，只取亮度 × 透明度当 A8。
Wi-Fi 分 0–3 格：没亮的弧按 30% 透明度保留，同一种颜色就能表示信号强弱。
标志字形（K 与星芒）照 tools/ui_brand.py 的 mark()（键帽 + 星芒在 K 上斜笔的延长线上）：开机页的键帽本体用
LVGL 对象画（ui_page_boot.c），这里只出白色字形的 A8 小图，K 与星芒分开（开机动效里星芒单独弹出、旋转）；
C「仪器」的线描标志另有一张细笔的 K（ui_logo_k_thin）。
输出 components/stick_ui/icons/ui_icons.c，枚举顺序与 ui_priv.h 的 ui_icon_t 一致（改了这里要同步那里）。

用法（仓库根目录）：uv run --with pillow python tools/gen_icons.py
"""
from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ui_brand as ub  # noqa: E402
import ui_mockup as mk  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "components" / "stick_ui" / "icons" / "ui_icons.c"
SIZES = (18, 24)
LOGO_S = 42                             # 整个字形（K + 星芒）ui_logo_mark 的边长（42 px 键帽用）
MARK_S = 56                             # 开机页键帽边长 = ui_page_boot.c 的 MARK_S
# 开机页的两张小图在 56 px 键帽里的裁切框 (x, y, w, h)，与 ui_page_boot.c 的 K_X、K_Y、STAR_X、STAR_Y 同值
K_BOX = (14, 10, 25, 33)
STAR_BOX = (32, 4, 15, 15)              # 星芒中心 (39.1, 11.1) 落在框内 (7, 7) 附近，旋转、缩放绕它
DIM = 0.30
# (枚举名后缀, 画法名, Wi-Fi 格数)；顺序 = ui_icon_t（UI_IC_NONE 之后）
ICONS = [
    ("WIFI0", "wifi", 0), ("WIFI1", "wifi", 1), ("WIFI2", "wifi", 2), ("WIFI3", "wifi", 3),
    ("LOCK", "lock", 3), ("UNLOCK", "unlock", 3), ("KEYBOARD", "keyboard", 3), ("DOWNLOAD", "download", 3),
    ("REFRESH", "refresh", 3), ("POWER", "power", 3), ("TARGET", "target", 3), ("CHECK", "check", 3),
    ("ALERT", "alert", 3), ("STOP", "stop", 3), ("GLOBE", "globe", 3), ("MOUSE", "mouse", 3), ("BOLT", "bolt", 3),
    ("GAMEPAD", "gamepad", 3),
]


def render(name: str, size: int, level: int, dim_color: int) -> Image.Image:
    c = mk.Canvas(bg=False)
    c.im = Image.new("RGBA", (mk.W, mk.H), (0, 0, 0, 0))
    c.icon(name, 40, 40, size, 0xFFFFFF, level=level, dim=dim_color)
    im = c.im.crop((40 - size // 2, 40 - size // 2, 40 - size // 2 + size, 40 - size // 2 + size))
    lum = im.convert("RGB").convert("L")
    return ImageChops.multiply(lum, im.getchannel("A"))


def alpha_of(name: str, size: int, level: int) -> Image.Image:
    lit = render(name, size, level, 0x000000)        # 没亮的弧画成黑色 → 亮度 0
    if name != "wifi" or level >= 3:
        return lit
    full = render(name, size, 3, 0xFFFFFF).point(lambda v: int(v * DIM))
    return ImageChops.lighter(lit, full)


def glyph(size: int, k: bool = True, star: bool = True, thin: bool = False) -> Image.Image:
    """标志字形的覆盖度（L，size × size，与键帽对齐）。坐标、笔宽与 ui_brand.mark() 同值（48 格设计网格）；
    thin = C「仪器」线描标志的细笔（3.6u，其它风格 4.4u）。"""
    n = size * ub.SS
    u = n / ub.U
    im = Image.new("L", (n, n), 0)
    d = ImageDraw.Draw(im)
    if k:
        sw = (3.6 if thin else 4.4) * u
        for (x0, y0), (x1, y1) in (((16.5, 12.5), (16.5, 33)), ((18, 24.5), (27.5, 15)), ((21.5, 21.5), (30, 33))):
            d.line((x0 * u, y0 * u, x1 * u, y1 * u), fill=255, width=int(sw))
            for x, y in ((x0, y0), (x1, y1)):   # 圆头
                d.ellipse((x * u - sw / 2, y * u - sw / 2, x * u + sw / 2, y * u + sw / 2), fill=255)
    if star:   # 星芒：在上斜笔的延长线上
        d.polygon(ub.star_pts(33.5 * u, 9.5 * u, 5.2 * u, 1.35 * u), fill=255)
    return im.resize((size, size), Image.LANCZOS)


def crop(im: Image.Image, box: tuple) -> Image.Image:
    x, y, w, h = box
    bb = im.point(lambda v: 255 if v > 3 else 0).getbbox()   # LANCZOS 的振铃（≤ 3/255）看不见，裁掉
    assert bb and bb[0] >= x and bb[1] >= y and bb[2] <= x + w and bb[3] <= y + h, f"裁切框 {box} 装不下 {bb}"
    return im.crop((x, y, x + w, y + h))


def a8(out: list, var: str, im: Image.Image, static: bool = False) -> int:
    w, h = im.size
    data = im.tobytes()
    rows = [", ".join(f"0x{b:02x}" for b in data[i:i + w]) for i in range(0, len(data), w)]
    nl = chr(10)
    out.append(f"static const uint8_t {var}_px[] = {{{nl}    " + f",{nl}    ".join(rows) + f"{nl}}};")
    out.append(f"{'static ' if static else ''}const lv_image_dsc_t {var} = {{{nl}"
               f"    .header = {{.magic = LV_IMAGE_HEADER_MAGIC, .cf = LV_COLOR_FORMAT_A8, .w = {w}, .h = {h}, .stride = {w}}},{nl}"
               f"    .data_size = sizeof({var}_px), .data = {var}_px}};")
    return len(data)


def main() -> None:
    out = ["// 由 tools/gen_icons.py 生成，别手改。线性图标，LV_COLOR_FORMAT_A8，按 image_recolor 上色。",
           '#include "ui_priv.h"', ""]
    table = {s: [] for s in SIZES}
    total = 0
    for suffix, name, level in ICONS:
        for s in SIZES:
            a = alpha_of(name, s, level)
            var = f"ic_{suffix.lower()}_{s}"
            total += a8(out, var, a, static=True)
            table[s].append(f"&{var}")
    for s in SIZES:
        out.append(f"const lv_image_dsc_t *const ui_icons_{s}[UI_IC__COUNT] = {{NULL, " + ", ".join(table[s]) + "};")
    # 标志字形：整个（K + 星芒，42 px 键帽用）；开机页 56 px 键帽的 K、星芒各一张（只在内核链接，恢复固件不引用、链接时丢掉）
    total += a8(out, "ui_logo_mark", glyph(LOGO_S))
    out.append("// 开机页：K 与星芒，56 px 键帽里的位置见 gen_icons.py 的 K_BOX、STAR_BOX")
    total += a8(out, "ui_logo_k", crop(glyph(MARK_S, star=False), K_BOX))
    total += a8(out, "ui_logo_star", crop(glyph(MARK_S, k=False), STAR_BOX))
    out.append("// C「仪器」的线描标志：K 用细笔（同一裁切框）")
    total += a8(out, "ui_logo_k_thin", crop(glyph(MARK_S, star=False, thin=True), K_BOX))
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text("\n".join(out) + "\n", encoding="utf-8", newline="\n")
    print(f"{len(ICONS)} 个图标 × {len(SIZES)} 档，像素 {total} 字节 → {OUT}")


if __name__ == "__main__":
    main()
