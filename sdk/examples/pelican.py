"""在画图（Win10 mspaint）里画鹈鹕骑自行车：意图层的 S1 回归示例（绝对指针 + Robot，一条时间线）。

会真的操作电脑：先打开画图、放在主显示器（绝对指针只覆盖主屏）、留在前台，再 `uv run python examples/pelican.py`。
几何是 400×300 的单位坐标，由 frame 等比映射到白色画布上。画布矩形是 Win10 画图在主屏最大化、
新建默认图像时实测的（客户区还含功能区与状态栏，不能直接用）；窗口或图像大小不同就改 CANVAS。
"""
import math

from stick_sdk import connect
from stick_sdk.screen import Frame, Rect

CANVAS = Rect(5, 144, 1157, 796)   # 白色画布（屏幕像素，11-30 实测）


# ---- 几何（400×300 单位坐标） ----
def circle(cx, cy, r, n=36):
    return [(cx + r * math.cos(2 * math.pi * i / n), cy + r * math.sin(2 * math.pi * i / n)) for i in range(n + 1)]


def ellipse(cx, cy, rx, ry, n=36):
    return [(cx + rx * math.cos(2 * math.pi * i / n), cy + ry * math.sin(2 * math.pi * i / n)) for i in range(n + 1)]


R, B, S, Hh, F = (95, 225), (185, 225), (160, 150), (265, 150), (305, 225)
STROKES = [
    circle(95, 225, 48), circle(305, 225, 48),
    circle(95, 225, 4, 10), circle(305, 225, 4, 10),                       # 花鼓
    [R, B, S, R], [S, Hh, B], [Hh, F], [Hh, (258, 128), (285, 122)], [(145, 146), (178, 146)],
    [B, (200, 245)], [(190, 245), (212, 245)], [(40, 276), (370, 276)],
    ellipse(170, 108, 48, 30),
    [(124, 100), (104, 92), (112, 108), (124, 112)],
    [(205, 92), (215, 70), (221, 53)],
    circle(230, 42, 13, 24), circle(233, 38, 2.5, 8),
    [(242, 38), (300, 46), (332, 52)],
    [(241, 48), (262, 66), (294, 68), (332, 53)],
    [(145, 100), (168, 90), (195, 98), (210, 112), (180, 118), (150, 112)],
    [(207, 106), (242, 118), (279, 124)],
    [(182, 136), (197, 190), (200, 243)],
    [(196, 245), (215, 252), (203, 252)],
]


# ---- 画 ----
def main():
    with connect() as dev:
        paint = dev.screen.window(cls="MSPaintApp")
        if paint is None:
            raise SystemExit("没找到画图（MSPaintApp）")
        canvas = Frame(CANVAS, (400, 300), fit="contain", margin=40)
        with dev.plan(guard={**paint.foreground(), **paint.within()}, frame=canvas) as p:
            for stroke in STROKES:
                p.drag(stroke)
        r = p.result
    if not r["ok"]:
        raise SystemExit(f"没画完：{r}")
    print(f"{len(STROKES)} 笔：规划 {r['planned_ms'] / 1000:.1f} 秒，实际 {r['elapsed_ms'] / 1000:.1f} 秒，"
          f"{len(r['segments'])} 段，光标停在 {r['cursor']}")


if __name__ == "__main__":
    main()
