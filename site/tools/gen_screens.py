"""官网用的设备界面图：生成到 site/public/assets/img/screens/（进 git；out/ 不进 git，所以成品要提交）。

来源（12-02 起默认风格 B 柔光，图都换成真机截屏）：
1. 真机截屏：site/tools/device_shots.py 截到 out/ui/site/<语言>/ 的各页（设备编号、地址、热点名是占位值，
   做法见那个文件开头）。三种风格：B 截全套，A 极简、C 仪器只截主屏四张（首页「三种风格」用）。
   Lua 应用的截屏裁掉状态栏，只留 320×148 的应用区。
2. 样张：恢复固件主页（恢复固件不能换占位编号，用 tools/ui_styles.py 的 B 样张，编号、地址换成占位值）。
3. 示例宏的结果：out/ui/demo-pelican.png（示例宏「画图测试」在画图里画完后的窗口截图）。

设备屏幕的图一律放大 2 倍（最近邻，不糊），页面上按一半尺寸显示，高分屏下仍是清晰的像素。
英文页（/en/）用英文界面的截屏，放 screens/en/（同名文件）；en/ 里没有的回落到中文那张。

用法（仓库根目录，先跑 device_shots.py）：
    uv run --project host python site/tools/gen_screens.py
"""
from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
BASE = ROOT / "site" / "public" / "assets" / "img" / "screens"
SHOTS = ROOT / "out" / "ui" / "site"
SCALE = 2
BAR = 24   # 状态栏高度

# 截屏文件（out/ui/site/<语言>/）→ (输出文件名, 是否裁掉状态栏)
REAL = {
    "home": ("home", False), "macro-idle": ("real-macro-idle", False), "monitor": ("monitor", False),
    "stopped": ("stopped", False), "toast": ("toast", False), "paired": ("paired", False), "boot": ("boot", False),
    "ota": ("ota", False), "pair": ("pair", False), "pair-agent": ("pair-agent", False),
    "provision": ("provision", False), "provision-exit": ("provision-exit", False),
    "identify": ("identify", False), "reboot": ("reboot", False),
    "app-clock": ("real-app-clock", True), "app-hello": ("real-app-hello", True),
}
# 同一张截屏另存的名字（文档里「真机截屏」的说法沿用旧文件名）
ALIAS = {"monitor": "real-macro-running", "stopped": "real-stopped"}
STYLES = ("a", "c")
STYLE_SHOTS = ("home", "monitor")   # 首页「三种界面风格」用的两页（device_shots.py 截了四页）
# 恢复固件主页的样张：占位值
REPLACE = {"stick-cb1fd4": "stick-a1b2c3", "192.168.4.31": "192.168.1.50"}
PELICAN = "ui/demo-pelican.png"


def up(im: Image.Image) -> Image.Image:
    return im.convert("RGB").resize((im.width * SCALE, im.height * SCALE), Image.NEAREST)


def save(im: Image.Image, path: Path) -> None:
    up(im).save(path, optimize=True)


def shots(lang: str, out: Path) -> int:
    src = SHOTS / lang
    names = dict(REAL)
    names.update({f"style-{s}-{n}": (f"style-{s}-{n}", False) for s in STYLES for n in STYLE_SHOTS})
    n = 0
    for name, (dst, crop) in names.items():
        p = src / f"{name}.png"
        if not p.is_file():
            raise SystemExit(f"没有 {p.relative_to(ROOT)}：先跑 site/tools/device_shots.py（provision-exit 从 provision-<n> 里挑一张改名）")
        im = Image.open(p)
        if im.size != (320, 172):
            raise SystemExit(f"{p} 不是 320×172 的整屏截图")
        if crop:
            im = im.crop((0, BAR, 320, 172))
        save(im, out / f"{dst}.png")
        if name in ALIAS:
            save(im, out / f"{ALIAS[name]}.png")
        n += 1
    return n


def rescue(lang: str, out: Path) -> None:
    sys.path.insert(0, str(ROOT / "tools"))
    import ui_styles as us

    orig = us.Canvas.text

    def text(self, *a, **k):                         # 画字之前换成占位值
        a = tuple(REPLACE.get(x, x) if isinstance(x, str) else x for x in a)
        k = {n: REPLACE.get(v, v) if isinstance(v, str) else v for n, v in k.items()}
        return orig(self, *a, **k)

    us.Canvas.text = text
    us.use_style("B")
    us.EN = lang == "en"
    us.DEV = REPLACE["stick-cb1fd4"]
    save(us.rescue_home().im, out / "rescue.png")
    us.Canvas.text = orig


def main() -> None:
    total = 0
    for lang in ("zh", "en"):
        out = BASE / "en" if lang == "en" else BASE
        out.mkdir(parents=True, exist_ok=True)
        n = shots(lang, out)
        rescue(lang, out)
        print(f"{lang}：截屏 {n} 张、恢复固件样张 1 张 → {out.relative_to(ROOT)}")
    p = ROOT / "out" / PELICAN
    if p.is_file():
        im = Image.open(p).convert("RGBA")
        flat = Image.new("RGB", im.size, (255, 255, 255))
        flat.paste(im, mask=im.split()[3])
        flat.save(BASE.parent / "demo-pelican.png", optimize=True)
    for f in [*BASE.glob("*.png"), *(BASE / "en").glob("*.png")]:
        total += f.stat().st_size
    print(f"共 {total // 1024} KB")


if __name__ == "__main__":
    main()
