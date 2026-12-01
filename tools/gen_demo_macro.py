"""生成演示宏「画图测试」（examples/macros/画图测试.json）：打开画图 → 画鹈鹕骑自行车 → 鸟嘴涂橙色 → 写一行英文。

操作全走快捷键与画图的按键提示（Alt → H → …）；画线用绝对指针（moveto 主屏百分比）+ 按住 / 松开左键。
前提：主屏 1920×1080、100% 缩放；画图（Windows 10 经典版）开出来最大化、默认画布 1152×648；
输入法是英文（任务栏显示「英」），否则 mspaint 与英文句子会被拼音输入法吞掉。键盘设备打不了中文，宏里只写英文。

用法：uv run --project host python tools/gen_demo_macro.py   → 写文件并用 macro.check 自查（宏 JSON v2）
上设备：stick macro put examples/macros/画图测试.json，再 stick macro select 画图测试，单击 BOOT。
"""
import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "host"))
from stick import macro  # noqa: E402

SW, SH = 1920, 1080      # 主屏
OX, OY = 5, 144          # 画图最大化后画布左上角（屏幕像素）


def pct(cx, cy):
    return [round((OX + cx) * 100 / (SW - 1), 2), round((OY + cy) * 100 / (SH - 1), 2)]


steps = []


def key(k, label=None, wait=0):
    s = macro.parse_combo(k)          # "gui+r" → {"tap": "R", "mods": ["gui"]}
    if label:
        s["label"] = label
    steps.append(s)
    if wait:
        steps.append({"wait": wait})


def keytips(*keys, wait=300):
    """画图的按键提示：Alt 亮出提示，再依次按字母。"""
    key("lalt", wait=400)
    for k in keys:
        key(k)
    steps.append({"wait": wait})


def stroke(pts, label=None):
    first = {"moveto": pct(*pts[0])}
    if label:
        first["label"] = label
    steps.append(first)
    steps.append({"press": "left"})
    steps.extend({"moveto": pct(*p)} for p in pts[1:])
    steps.append({"release": "left"})


def click(p):
    steps.append({"moveto": pct(*p)})
    steps.append({"click": "left"})


def ring(cx, cy, rx, ry, n=24):
    return [(cx + rx * math.cos(2 * math.pi * i / n), cy + ry * math.sin(2 * math.pi * i / n)) for i in range(n + 1)]


def bez(p0, p1, p2, n=6):
    return [((1 - t) ** 2 * p0[0] + 2 * (1 - t) * t * p1[0] + t * t * p2[0],
             (1 - t) ** 2 * p0[1] + 2 * (1 - t) * t * p1[1] + t * t * p2[1]) for t in (i / n for i in range(n + 1))]


def set_color(r, g, b):
    """编辑颜色对话框：Alt+R / G / U 是红绿蓝三栏（经典 ChooseColor 对话框的加速键）。"""
    keytips("h", "e", "c", wait=900)
    for k, v in (("r", r), ("g", g), ("u", b)):
        key(f"alt+{k}", wait=150)
        key("ctrl+a")
        steps.append({"text": str(v)})
    key("enter", wait=500)


# ---- 打开画图 ----
key("gui+r", "打开画图", wait=700)
steps.append({"text": "mspaint"})
key("enter", wait=2500)
key("gui+up", "最大化", wait=800)
# ---- 笔刷 5 px：Alt H SZ ↓ 回车 ----
keytips("h", "s", "z", wait=400)
key("down")
key("enter", wait=300)
# ---- 自行车 ----
stroke(ring(260, 430, 110, 110), "画车轮")
stroke(ring(600, 430, 110, 110))
stroke([(260, 430), (420, 430), (370, 300), (260, 430)], "画车架")
stroke([(370, 300), (560, 290), (420, 430)])
stroke([(560, 290), (600, 430)])
stroke([(560, 290), (548, 252), (592, 244)])
stroke([(340, 296), (402, 296)])
# ---- 鹈鹕 ----
stroke(ring(388, 232, 82, 54), "画鹈鹕")
stroke(bez((338, 214), (380, 262), (436, 238)))            # 翅膀
stroke(bez((420, 216), (500, 228), (586, 246)))            # 翅尖搭车把
stroke(bez((446, 196), (476, 160), (474, 120)))            # 脖子
stroke(bez((428, 186), (452, 152), (458, 118)))
stroke(ring(476, 96, 30, 26, n=16))                        # 头
stroke(ring(482, 88, 4, 4, n=6))                           # 眼睛
stroke([(500, 82), (672, 104), (506, 106)])                # 上喙
stroke(bez((506, 106), (560, 168), (672, 104)))            # 喉囊
stroke([(400, 282), (446, 350), (452, 466)])               # 腿
stroke([(372, 282), (380, 352), (400, 398)])
# ---- 鸟嘴涂橙色：编辑颜色 → 油漆桶（Alt H K）→ 点嘴里 ----
steps.append({"wait": 200, "label": "涂鸟嘴"})
set_color(255, 150, 0)
keytips("h", "k")
click((585, 118))
click((590, 99))
# ---- 写字：颜色改回黑 → 文字工具（Alt H T）→ 拖出文字框 → 打字 ----
steps.append({"wait": 200, "label": "写字"})
set_color(0, 0, 0)
keytips("h", "t")
stroke([(110, 556), (1130, 640)])
steps.append({"wait": 500})
steps.append({"text": "A quick fox jump over a lazy dog."})

out = ROOT / "examples" / "macros" / "画图测试.json"
try:      # 留着已有文件的 rev（stick macro put 会写回 rev，重新生成别把它打回 1，免得和设备上的冲突）
    REV = max(1, int(json.loads(out.read_text(encoding="utf-8")).get("rev", 1)))
except (OSError, ValueError, AttributeError, TypeError):
    REV = 1
doc = {"v": 2, "name": "画图测试", "mode": "once", "author": "hand", "rev": REV,
       "note": "演示与回归测试：打开画图，画鹈鹕骑自行车，鸟嘴涂橙色，写一行英文。前提：主屏 1920×1080、100% 缩放，"
               "输入法是英文，运行时别碰鼠标键盘。由 tools/gen_demo_macro.py 生成。",
       "steps": steps}

errs = macro.check(doc)
if errs:
    sys.exit("\n".join(errs))
out.parent.mkdir(parents=True, exist_ok=True)
out.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
print(f"{out.relative_to(ROOT)}：{macro.count_steps(doc)} 步（展开 {macro.expand_count(doc)}），"
      f"{len(macro.compact(doc))} 字节，校验通过")
