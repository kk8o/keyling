"""生成应用用的完整中文字库（TrueType，放存储区 /fs/fonts/cjk.ttf）。

字符集：ASCII 可见字符 + GB2312 一二级汉字（6763 个）+ GB2312 第 1 区（常用符号与全角标点）+ 第 3 区（全角 ASCII）。
从 Noto Sans SC 可变字体（OFL）切子集、固定字重 500、upm 减到 500，只留 TrueType 轮廓（glyf）与渲染必需的表，
去掉 hinting、字形名、布局表与名称表。一份文件供所有字号用：开机由 stick_apps 整个读进 PSRAM，
用 LVGL tiny_ttf（stb_truetype）按 20、24、32、48 各建一个字体，经 ui_font_register 挂到内置子集后面。

用法（仓库根目录）：uv run --with fonttools python tools/gen_appfont.py
推送到设备：uv run --project host stick fonts push
"""
import sys
from pathlib import Path

from fontTools import subset
from fontTools.ttLib import TTFont
from fontTools.ttLib.scaleUpem import scale_upem
from fontTools.varLib import instancer

from fontsrc import find_src_font, missing_message

ROOT = Path(__file__).resolve().parent.parent
SRC_FONT = find_src_font()
OUT_DIR = ROOT / "out" / "fonts"
OUT = OUT_DIR / "cjk.ttf"
WGHT = 500
# 每 em 单位数从 1000 减半：坐标差多半落进单字节，文件小约 4%，才压到 PUT 上限以内；
# 48 px 时一个单位约 0.1 px，取整误差看不出。升降部（1000 / −200 → 500 / −100）比例不变
UPEM = 500
FILE_MAX = 2 * 1024 * 1024          # PUT /v1/fs 上限（components/stick_apps/apps_priv.h）
# stb_truetype 只读 cmap、glyf/loca、hmtx/hhea、head、maxp；OS/2、post 留着让桌面工具也能打开（post 用格式 3，不带字形名）
KEEP_TABLES = {"cmap", "glyf", "loca", "head", "hhea", "hmtx", "maxp", "OS/2", "post"}
SIZES = (20, 24, 32, 48)            # 与 stick_ui.h 的字号阶梯一致，用来报行高


def gb2312_rows(rows) -> list[str]:
    """按区号遍历 GB2312（每区 0xA1–0xFE 共 94 位），跳过没定义的码位。"""
    out = []
    for hi in rows:
        for lo in range(0xA1, 0xFF):
            try:
                out.append(bytes([hi, lo]).decode("gb2312"))
            except UnicodeDecodeError:
                pass
    return out


def collect_chars() -> tuple[str, int]:
    hanzi = gb2312_rows(range(0xB0, 0xF8))            # 16–87 区：一级 3755 + 二级 3008
    symbols = gb2312_rows([0xA1, 0xA3])                # 1 区符号与标点、3 区全角 ASCII
    ascii_ = [chr(c) for c in range(0x20, 0x7F)]
    chars = sorted(set(ascii_ + symbols + hanzi))
    return "".join(chars), len(hanzi)


def build(chars: str) -> tuple[TTFont, int]:
    """切子集、固定字重、精简表；返回字体与实际有字形的字符数。"""
    font = TTFont(SRC_FONT)
    cmap = font.getBestCmap()
    have = "".join(c for c in chars if ord(c) in cmap)
    opts = subset.Options()
    opts.layout_features = []        # 不要 GSUB/GPOS 特性
    opts.name_IDs = []
    opts.name_languages = []
    opts.hinting = False             # 去掉字形指令与 fpgm/prep/cvt
    opts.glyph_names = False
    opts.notdef_outline = False
    opts.drop_tables += ["BASE", "GDEF", "GPOS", "GSUB", "STAT", "gasp", "vhea", "vmtx", "VORG", "DSIG"]
    sub = subset.Subsetter(opts)
    sub.populate(text=have)
    sub.subset(font)
    font = instancer.instantiateVariableFont(font, {"wght": WGHT})
    for tag in list(font.keys()):
        if tag != "GlyphOrder" and tag not in KEEP_TABLES:
            del font[tag]
    font["post"].formatType = 3.0
    scale_upem(font, UPEM)
    return font, len(have)


def check(path: Path) -> None:
    """确认是静态 TrueType 轮廓：有 glyf、没有 CFF、不再可变；报各档行高。"""
    f = TTFont(path)
    tags = {t for t in f.keys() if t != "GlyphOrder"}
    if not {"glyf", "loca"} <= tags:
        sys.exit(f"{path.name} 没有 glyf 表")
    if {"CFF ", "CFF2"} & tags:
        sys.exit(f"{path.name} 带 CFF 表")
    if {"fvar", "gvar"} & tags:
        sys.exit(f"{path.name} 仍是可变字体")
    hh, upm = f["hhea"], f["head"].unitsPerEm
    print(f"表：{' '.join(sorted(t.strip() for t in tags))}")
    print(f"字形 {f['maxp'].numGlyphs} 个，upm {upm}，hhea ascender {hh.ascent} descender {hh.descent} lineGap {hh.lineGap}")
    # tiny_ttf 的行高 = (int)(字号 / upm × (ascender − descender + lineGap))
    em = (hh.ascent - hh.descent + hh.lineGap) / upm
    print("行高：" + "，".join(f"{s} px → {int(s * em)} px" for s in SIZES))


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")  # 管道输出时也用 UTF-8
    if not SRC_FONT.exists():
        sys.exit(missing_message())
    chars, n_hanzi = collect_chars()
    print(f"字符 {len(chars)} 个（汉字 {n_hanzi}）")
    font, have = build(chars)
    if have < len(chars):
        print(f"  源字体缺 {len(chars) - have} 个字符，已跳过")
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    font.save(OUT)
    check(OUT)
    size = OUT.stat().st_size
    print(f"{OUT.relative_to(ROOT)}  字重 {WGHT}  {size:,} 字节（{size / 1024 / 1024:.2f} MB）")
    if size > FILE_MAX:
        sys.exit(f"超过 PUT /v1/fs 上限 {FILE_MAX:,} 字节，stick fonts push 推不上去")


if __name__ == "__main__":
    main()
