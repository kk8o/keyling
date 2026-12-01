"""官网用的设备界面图：生成到 site/public/assets/img/screens/（进 git；out/ 不进 git，所以成品要提交）。

三类来源：
1. 界面样张：tools/ui_mockup.py --crystal 按 320×172 真实像素画的各页（设计令牌与固件同值）。
   这里把设备编号与地址换成占位值再画，官网上不出现真实设备的编号与局域网地址。
2. 真机截屏：out/ui/shots/ 等目录里 `stick snap` 截下来的画面，只挑不含编号、地址的；
   Lua 应用的截屏裁掉状态栏（那一行有设备编号），只留 320×148 的应用区。
3. 示例宏的结果：out/ui/demo-pelican.png（示例宏「画图测试」在画图里画完后的窗口截图）。

设备屏幕的图一律放大 2 倍（最近邻，不糊），页面上按一半尺寸显示，高分屏下仍是清晰的像素。

英文页（/en/）用英文界面的样张，放 screens/en/（同名文件）；官网按语言取，en/ 里没有的（真机截屏：
应用与宏的画面，文字由应用决定）回落到中文那张。默认两种语言都生成；`--lang zh|en` 只生成一种。

用法（仓库根目录；要有 out/fonts 里的源字体与 out/ui 的截屏）：
    uv run --project host python site/tools/gen_screens.py
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
LANG = sys.argv[sys.argv.index("--lang") + 1] if "--lang" in sys.argv else None
BASE = ROOT / "site" / "public" / "assets" / "img" / "screens"
OUT = BASE / "en" if LANG == "en" else BASE
SCALE = 2
BAR = 24   # 状态栏高度

# 占位：设备编号、局域网地址
REPLACE = {"stick-cb1fd4": "stick-a1b2c3", "192.168.4.31": "192.168.1.50"}

# 样张页 → 输出文件名
MOCK = {
    "01-home": "home", "02-toast": "toast", "03-boot": "boot", "04-provision": "provision",
    "04b-provision-exit": "provision-exit", "05-ota": "ota", "06-identify": "identify", "07-reboot": "reboot",
    "08-monitor": "monitor", "09-stopped": "stopped", "10-rescue": "rescue", "11-pair": "pair",
    "12-pair-agent": "pair-agent", "13-paired": "paired",
}
# 真机截屏（相对 out/）→ (输出文件名, 是否裁掉状态栏)
REAL = {
    "ui/shots/bar-0.png": ("real-macro-running", False),
    "ui/shots/scroll-2.png": ("real-macro-idle", False),
    "ui/shots/stop.png": ("real-stopped", False),
    "ui/real-pair.png": ("real-pair", False),
    "m3-clock2.png": ("real-app-clock", True),
    "ui2-hello.png": ("real-app-hello", True),
}
PELICAN = "ui/demo-pelican.png"


def up(im: Image.Image) -> Image.Image:
    return im.convert("RGB").resize((im.width * SCALE, im.height * SCALE), Image.NEAREST)


def mockups() -> int:
    sys.argv = [sys.argv[0], "--crystal", "--lang", LANG or "zh"]   # ui_mockup 在导入时看这些开关
    sys.path.insert(0, str(ROOT / "tools"))
    import ui_mockup as mk

    orig = mk.Canvas.text

    def text(self, *a, **k):                         # 画字之前换成占位值
        a = tuple(REPLACE.get(x, x) if isinstance(x, str) else x for x in a)
        k = {n: REPLACE.get(v, v) if isinstance(v, str) else v for n, v in k.items()}
        return orig(self, *a, **k)

    mk.Canvas.text = text
    n = 0
    for name, _label, fn in mk.SCREENS:
        if name in MOCK:
            up(mk.render(fn)).save(OUT / f"{MOCK[name]}.png", optimize=True)
            n += 1
    missing = set(MOCK) - {s[0] for s in mk.SCREENS}
    if missing:
        raise SystemExit(f"样张里没有这些页：{sorted(missing)}")
    return n


def real() -> int:
    n = 0
    for src, (name, crop) in REAL.items():
        p = ROOT / "out" / src
        if not p.is_file():
            print(f"跳过（没有 {p.relative_to(ROOT)}）")
            continue
        im = Image.open(p)
        if im.size != (320, 172):
            raise SystemExit(f"{src} 不是 320×172 的整屏截图")
        if crop:
            im = im.crop((0, BAR, 320, 172))
        up(im).save(OUT / f"{name}.png", optimize=True)
        n += 1
    p = ROOT / "out" / PELICAN
    if p.is_file():
        im = Image.open(p).convert("RGBA")
        flat = Image.new("RGB", im.size, (255, 255, 255))
        flat.paste(im, mask=im.split()[3])
        flat.save(OUT.parent / "demo-pelican.png", optimize=True)
        n += 1
    return n


def main() -> None:
    if LANG not in (None, "zh", "en"):
        raise SystemExit("--lang 只认 zh / en")
    OUT.mkdir(parents=True, exist_ok=True)
    if LANG == "en":                                  # 英文只出样张；真机截屏是应用的画面，回落到中文那张
        a = mockups()
        total = sum(f.stat().st_size for f in OUT.glob("*.png"))
        print(f"英文样张 {a} 张 → {OUT.relative_to(ROOT)}（共 {total // 1024} KB）")
        return
    a, b = mockups(), real()
    total = sum(f.stat().st_size for f in [*OUT.glob("*.png"), OUT.parent / "demo-pelican.png"] if f.is_file())
    print(f"样张 {a} 张、真机与示例 {b} 张 → {OUT.relative_to(ROOT)}（共 {total // 1024} KB）")
    if LANG is None:                                  # ui_mockup 导入时定语言，英文版另起一个进程
        subprocess.run([sys.executable, __file__, "--lang", "en"], check=True)


if __name__ == "__main__":
    main()
