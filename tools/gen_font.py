"""生成系统界面的中文字体子集（LVGL 格式）。

收集 status_map.def 与 components/stick_ui/src/*.c 字符串常量里的全部非 ASCII 字符，加上 ASCII 可见字符，
从 Noto Sans SC 可变字体（OFL）切出固定字重，再用 lv_font_conv 生成 components/stick_ui/fonts/ui_font_{20,24,32,48}.c。
字号阶梯见 components/stick_ui/include/stick_ui.h。图标（LV_SYMBOL_*）不进子集，运行时回落到 Montserrat 20 / 24。
另有一档「展示数字」ui_font_72.c（主屏时钟，docs/ui-arch.md 第 9 节第 2 问）：只含 DISPLAY_CHARS，只在内核用
（ui_font_display()，只有内核的主屏视图引用它，恢复固件不链接）。

C「仪器」风格的等宽字体（docs/ui-arch.md 第 9 节第 3 问）：Cascadia Mono（SIL OFL 1.1，Windows 自带
C:/Windows/Fonts/CascadiaMono.ttf，可变字体），ui_font_mono_{20,24,32,48}.c 收可打印 ASCII（字重 400），
ui_font_mono_78.c 是等宽展示数字（字重 300，字符同 DISPLAY_CHARS）。只在内核：ui_font_mono() 只经风格登记表
（ui_theme_reg.c）挂上，恢复固件不链接。没有这个字体文件时跳过、留着现有的生成文件。

用法（仓库根目录）：uv run --with fonttools python tools/gen_font.py
界面加了新文字就重跑一次。

字号标记（恢复固件分区按 64 KB 补齐、很紧，24 / 32 号每个汉字约多 0.3–0.5 KB）：
  UI_T20("…")  只用 20 号显示的文字，其中独有的字只进 20 号子集
  UI_T24("…")  最大用到 24 号的文字（提示条、正文），独有的字不进 32 号
  （宏在 components/stick_ui/src/ui_priv.h，原样展开成字面量）
  其余字面量三档都进。标错字号的后果：大字号回落到完整字库，恢复固件里没有完整字库，显示方框。

界面语言（docs/interfaces.md 第 4 节）：系统界面写成 L("中文", "English")，可以套字号标记：L(UI_T20("中文"), "English")。
英文只用 ASCII（内置子集本来就有，不增字）；status_map.def 的 STATUS(id, kind, view, prio, led, icon, text, text_en)
最后一列是英文，这里核对它只含 ASCII。
"""
import re
import subprocess
import sys
from pathlib import Path

from fontTools import subset
from fontTools.ttLib import TTFont
from fontTools.varLib import instancer

from fontsrc import find_src_font, missing_message

ROOT = Path(__file__).resolve().parent.parent
SRC_FONT = find_src_font()
OUT_DIR = ROOT / "components" / "stick_ui" / "fonts"
CACHE = ROOT / "out" / "fonts"
SOURCES = [ROOT / "components" / "stick_status" / "include" / "status_map.def",
           *sorted((ROOT / "components" / "stick_ui" / "src").glob("*.c"))]
# 尺寸 → 字重：与应用用的完整字库（tools/gen_appfont.py，字重 500）一致，同一行里混用不出现粗细不一；
# 48 号只给大数字用（时钟、计数、进度），只收 HUGE_CHARS，其它字靠完整字库
SIZES = {20: 500, 24: 500, 32: 500, 48: 600, 72: 500}
HUGE_CHARS = "0123456789:%.-+/ "
# 展示数字（72 号，字重同样张 tools/ui_directions.py 的 B1）：时钟、步数这类大数字；「-」给没对时的「--:--」
DISPLAY_SIZE = 72
DISPLAY_CHARS = "0123456789:/%- "
# 只用 20 号字的文件：整个文件的字面量都当 UI_T20 处理（不用逐个标）。
# 这些文件里的文字一律要用 UI_FONT_SMALL；用别的字号会回落到完整字库（没有时显示方框）。
SMALL_ONLY_FILES = {"ui_pair.c"}
# 等宽（C 仪器）：字号 → 字重。32 号给系统页的配网密码、更新百分比、找设备的设备编号（样张 tools/ui_styles.py 的 C）
MONO_FONT = Path(r"C:\Windows\Fonts\CascadiaMono.ttf")
MONO_SIZES = {20: 400, 24: 400, 32: 400, 48: 400}
MONO_DISPLAY = (78, 300)   # 等宽展示数字（样张 tools/ui_directions.py 的 c1：mono(78, 300)）
LV_FONT_CONV = "lv_font_conv@1.5.3"

COMMENT = re.compile(r"//[^\n]*|/\*.*?\*/", re.S)
LITERAL = re.compile(r'"((?:[^"\\\n]|\\.)*)"')


TAGGED = re.compile(r'\bUI_T(20|24)\(\s*"((?:[^"\\\n]|\\.)*)"\s*\)')
# 不上屏幕的字面量不收：日志（ESP_LOGx 的格式串）、编译期断言的说明
NOT_SHOWN = re.compile(r'\bESP_LOG[EWIDV]\s*\(\s*\w+\s*,\s*"(?:[^"\\\n]|\\.)*"|\b_Static_assert\s*\([^;]*\)\s*;')


STATUS_ROW = re.compile(r'^STATUS\((.*)\)\s*$', re.M)


def check_status_en() -> None:
    """status_map.def 每行 8 列，英文标题（最后一列）只用 ASCII。"""
    text = COMMENT.sub("", SOURCES[0].read_text(encoding="utf-8"))
    for row in STATUS_ROW.findall(text):
        lits = LITERAL.findall(row)
        cols = [c.strip() for c in LITERAL.sub('""', row).split(",")]
        if len(cols) != 8 or len(lits) != 2:
            sys.exit(f"status_map.def 这一行要 8 列（最后两列是中文、英文标题）：STATUS({row})")
        if any(ord(c) > 0x7E for c in lits[1]):
            sys.exit(f"status_map.def 的英文标题只用 ASCII：{lits[1]}")


def collect_chars() -> dict[int, str]:
    """返回 字号 → 该字号子集要收的非 ASCII 字（20 号收全部）。"""
    need: dict[str, int] = {}   # 字 → 用到的最大字号

    def add(lit: str, size: int) -> None:
        for c in lit:
            if ord(c) > 0x7E:
                need[c] = max(need.get(c, 0), size)

    for p in SOURCES:
        text = NOT_SHOWN.sub("", COMMENT.sub("", p.read_text(encoding="utf-8")))
        whole = 20 if p.name in SMALL_ONLY_FILES else None
        for tag, lit in TAGGED.findall(text):
            add(lit, whole or int(tag))
        for lit in LITERAL.findall(TAGGED.sub("", text)):
            add(lit, whole or 32)
    return {size: "".join(sorted(c for c, m in need.items() if m >= size)) for size in (20, 24, 32)}


def make_instance(chars: str, wght: int) -> Path:
    CACHE.mkdir(parents=True, exist_ok=True)
    out = CACHE / f"noto-sc-{wght}.ttf"
    font = TTFont(SRC_FONT)
    opts = subset.Options()
    opts.layout_features = []
    opts.name_IDs = ["*"]
    sub = subset.Subsetter(opts)
    sub.populate(text=chars + "".join(chr(c) for c in range(0x20, 0x7F)))
    sub.subset(font)
    static = instancer.instantiateVariableFont(font, {"wght": wght})
    static.save(out)
    return out


def conv(ttf: Path, size: int, name: str, args: list) -> Path:
    out = OUT_DIR / f"{name}.c"
    cmd = ["npx", "--yes", LV_FONT_CONV, "--font", str(ttf), "--size", str(size), "--bpp", "4",
           "--format", "lvgl", "--no-compress", "--lv-font-name", name,
           "--lv-include", "lvgl.h", "-o", str(out), *args]
    subprocess.run(cmd, check=True, shell=(sys.platform == "win32"))
    return out


def run_mono() -> None:
    """Cascadia Mono 子集：可打印 ASCII 各字号 + 等宽展示数字。"""
    if not MONO_FONT.exists():
        print(f"没有 {MONO_FONT}，跳过等宽字体（留着现有的 ui_font_mono_*.c）")
        return
    CACHE.mkdir(parents=True, exist_ok=True)
    for size, wght in [*MONO_SIZES.items(), MONO_DISPLAY]:
        disp = (size, wght) == MONO_DISPLAY
        ttf = CACHE / f"cascadia-mono-{wght}.ttf"
        font = TTFont(MONO_FONT)
        if "fvar" in font:
            font = instancer.instantiateVariableFont(font, {"wght": wght})
        font.save(ttf)
        name = f"ui_font_mono_{size}"
        out = conv(ttf, size, name, ["--symbols", DISPLAY_CHARS] if disp else ["--range", "0x20-0x7E"])
        head = (f"// 生成文件，勿手改：uv run --with fonttools python tools/gen_font.py\n"
                f"// Cascadia Mono（SIL OFL 1.1），{size} px，字重 {wght}，4 bpp，"
                f"{'等宽展示数字' if disp else '可打印 ASCII'}；C「仪器」风格用，只在内核\n")
        out.write_text(head + out.read_text(encoding="utf-8"), encoding="utf-8", newline="\n")
        print(f"{out.relative_to(ROOT)}  {out.stat().st_size // 1024} KB")


def run_conv(ttf: Path, size: int, chars: str) -> Path:
    name = f"ui_font_{size}"
    out = OUT_DIR / f"{name}.c"
    cmd = ["npx", "--yes", LV_FONT_CONV, "--font", str(ttf), "--size", str(size), "--bpp", "4",
           "--format", "lvgl", "--no-compress", "--lv-font-name", name,
           "--lv-include", "lvgl.h", "-o", str(out)]
    if size == 48:
        cmd += ["--symbols", HUGE_CHARS]
    elif size == DISPLAY_SIZE:
        cmd += ["--symbols", DISPLAY_CHARS]
    else:
        cmd += ["--range", "0x20-0x7E"]
        if chars:
            cmd += ["--symbols", chars]
    subprocess.run(cmd, check=True, shell=(sys.platform == "win32"))
    text = out.read_text(encoding="utf-8")
    # fallback 留空：stick_ui 运行时挂（子集 → 完整字库 → Montserrat 图标）
    head = (f"// 生成文件，勿手改：uv run --with fonttools python tools/gen_font.py\n"
            f"// Noto Sans SC（SIL OFL 1.1），{size} px，字重 {SIZES[size]}，4 bpp"
            f"{'，只含大数字字符' if size == 48 else '，展示数字，只在内核' if size == DISPLAY_SIZE else ''}\n")
    out.write_text(head + text, encoding="utf-8", newline="\n")
    return out


def main() -> None:
    if not SRC_FONT.exists():
        sys.exit(missing_message())
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    check_status_en()
    by_size = collect_chars()
    chars = by_size[20]
    print(f"非 ASCII 字符 {len(chars)} 个：{chars}")
    for size in (24, 32):
        print(f"{size} 号不收：{''.join(c for c in chars if c not in by_size[size])}")
    for size, wght in SIZES.items():
        sc = by_size.get(size, "")
        ttf = make_instance(sc, wght)
        out = run_conv(ttf, size, sc)
        print(f"{out.relative_to(ROOT)}  {out.stat().st_size // 1024} KB")
    run_mono()


if __name__ == "__main__":
    main()
