"""两套设备截屏逐像素比对（docs/ui-arch.md 第 8 节：重构前后截屏必须一致）。

用法（仓库根目录）：uv run --with pillow python tools/ui_diff.py <基准目录> <新目录> [--tree]
对两边同名的 PNG 逐像素比：一致打 ✓；不一致打出差异像素数与包围框，并存 <新目录>/diff-<名>.png
（差异处标红，其余变暗）。时钟、运行时长这类每秒在变的地方会天然不同，看包围框落在哪里判断。
已知本来就会变的（12-02 同一固件截两遍比出来的）：identify（光圈动画）、provision 底行（地址与「按住 5 秒退出」
每 3 秒轮换）、home / idle / ready 的对象树（时钟与运行时长的文字）。
--tree 另比同名的对象树 JSON（ui_shots.py --tree 存的），忽略对象地址类字段。
退出码：全部一致 0，否则 1。
"""
import json
import sys
from pathlib import Path

from PIL import Image, ImageChops

IGNORE_KEYS = {"id", "ptr", "addr"}


def strip(o):
    if isinstance(o, dict):
        return {k: strip(v) for k, v in o.items() if k not in IGNORE_KEYS}
    if isinstance(o, list):
        return [strip(v) for v in o]
    return o


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    tree = "--tree" in sys.argv
    if len(args) != 2:
        sys.exit(__doc__)
    a, b = Path(args[0]), Path(args[1])
    bad = 0
    for pa in sorted(a.glob("*.png")):
        if pa.name.startswith(("diff-", "compare")):
            continue
        pb = b / pa.name
        if not pb.exists():
            print(f"缺   {pa.name}")
            bad += 1
            continue
        ia, ib = Image.open(pa).convert("RGB"), Image.open(pb).convert("RGB")
        if ia.size != ib.size:
            print(f"✗   {pa.name} 尺寸不同 {ia.size} / {ib.size}")
            bad += 1
            continue
        d = ImageChops.difference(ia, ib).convert("L").point(lambda v: 255 if v else 0)
        box = d.getbbox()
        if not box:
            print(f"✓   {pa.name}")
        else:
            n = d.histogram()[255]
            print(f"✗   {pa.name} {n} 个像素不同，范围 {box}")
            red = Image.new("RGB", ia.size, (255, 40, 40))
            Image.composite(red, ib.point(lambda v: v // 3), d).save(b / f"diff-{pa.stem}.png")
            bad += 1
        if tree:
            ja, jb = pa.with_suffix(".json"), pb.with_suffix(".json")
            if ja.exists() and jb.exists():
                ta = strip(json.loads(ja.read_text(encoding="utf-8")))
                tb = strip(json.loads(jb.read_text(encoding="utf-8")))
                print(f"    对象树 {'一致' if ta == tb else '不同'}")
                bad += ta != tb
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
