"""生成系统界面的线性图标（LVGL A8 图，运行时按样式 image_recolor 上色）。

画法与样张同源（tools/ui_mockup.py 的 Canvas.icon，24 格、圆头线），4 倍超采样，只取亮度 × 透明度当 A8。
Wi-Fi 分 0–3 格：没亮的弧按 30% 透明度保留，同一种颜色就能表示信号强弱。
输出 components/stick_ui/icons/ui_icons.c，枚举顺序与 ui_priv.h 的 ui_icon_t 一致（改了这里要同步那里）。

用法（仓库根目录）：uv run --with pillow python tools/gen_icons.py
"""
from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image, ImageChops

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ui_mockup as mk  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "components" / "stick_ui" / "icons" / "ui_icons.c"
SIZES = (18, 24)
LOGO_S = 42                             # 标志字形 ui_logo_mark 的边长 = ui_page_boot.c 的 LOGO_S
DIM = 0.30
# (枚举名后缀, 画法名, Wi-Fi 格数)；顺序 = ui_icon_t（UI_IC_NONE 之后）
ICONS = [
    ("WIFI0", "wifi", 0), ("WIFI1", "wifi", 1), ("WIFI2", "wifi", 2), ("WIFI3", "wifi", 3),
    ("LOCK", "lock", 3), ("UNLOCK", "unlock", 3), ("KEYBOARD", "keyboard", 3), ("DOWNLOAD", "download", 3),
    ("REFRESH", "refresh", 3), ("POWER", "power", 3), ("TARGET", "target", 3), ("CHECK", "check", 3),
    ("ALERT", "alert", 3), ("STOP", "stop", 3), ("GLOBE", "globe", 3), ("MOUSE", "mouse", 3), ("BOLT", "bolt", 3),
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


def main() -> None:
    out = ["// 由 tools/gen_icons.py 生成，别手改。线性图标，LV_COLOR_FORMAT_A8，按 image_recolor 上色。",
           '#include "ui_priv.h"', ""]
    table = {s: [] for s in SIZES}
    total = 0
    for suffix, name, level in ICONS:
        for s in SIZES:
            a = alpha_of(name, s, level)
            data = a.tobytes()
            total += len(data)
            var = f"ic_{suffix.lower()}_{s}"
            rows = [", ".join(f"0x{b:02x}" for b in data[i:i + s]) for i in range(0, len(data), s)]
            out.append(f"static const uint8_t {var}_px[] = {{\n    " + ",\n    ".join(rows) + "\n};")
            out.append(f"static const lv_image_dsc_t {var} = {{\n"
                       f"    .header = {{.magic = LV_IMAGE_HEADER_MAGIC, .cf = LV_COLOR_FORMAT_A8, .w = {s}, .h = {s}, .stride = {s}}},\n"
                       f"    .data_size = sizeof({var}_px), .data = {var}_px}};")
            table[s].append(f"&{var}")
    for s in SIZES:
        out.append(f"const lv_image_dsc_t *const ui_icons_{s}[UI_IC__COUNT] = {{NULL, " + ", ".join(table[s]) + "};")
    # 标志字形（K + 四角星），与开机页 42 像素的键帽对齐
    s = LOGO_S
    data = mk.logo_glyph(s).tobytes()
    total += len(data)
    rows = [", ".join(f"0x{b:02x}" for b in data[i:i + s]) for i in range(0, len(data), s)]
    out.append("static const uint8_t ui_logo_mark_px[] = {\n    " + ",\n    ".join(rows) + "\n};")
    out.append("const lv_image_dsc_t ui_logo_mark = {\n"
               f"    .header = {{.magic = LV_IMAGE_HEADER_MAGIC, .cf = LV_COLOR_FORMAT_A8, .w = {s}, .h = {s}, .stride = {s}}},\n"
               "    .data_size = sizeof(ui_logo_mark_px), .data = ui_logo_mark_px};")
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text("\n".join(out) + "\n", encoding="utf-8", newline="\n")
    print(f"{len(ICONS)} 个图标 × {len(SIZES)} 档，像素 {total} 字节 → {OUT}")


if __name__ == "__main__":
    main()
