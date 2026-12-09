"""给官网截设备网页用的假设备：身份用占位值（编号 stick-a1b2c3、地址 192.168.1.50、Wi-Fi MyWiFi），
配对请求直接允许，预先装好宏播放器与几个示例宏。只在本机 127.0.0.1 上监听，不碰真机。

用法见 site/tools/web_shots.mjs（它会起这个脚本）。单独跑：
    uv run --project host python site/tools/shots_fake.py --port 8790 --key <64 位十六进制>
"""
from __future__ import annotations

import argparse
import json
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "host"))

from stick import fake, macro, ops, webops  # noqa: E402
from stick.client import Client  # noqa: E402

DEV_ID, DEV_IP, WIFI = "stick-a1b2c3", "192.168.1.50", "MyWiFi"

# 示例宏：名字、模式、备注、步骤、放哪（fs 设备 / sd TF 卡）
SAMPLES = [
    ("保存并关闭", "once", "保存当前文档，等半秒再关窗口。", "fs", [
        {"tap": "S", "mods": ["ctrl"], "label": "保存"},
        {"wait": 500},
        {"tap": "F4", "mods": ["alt"], "label": "关闭窗口"},
    ]),
    ("填单", "loop", "每轮填一行：姓名、编号，回车到下一行。运行前把光标放在第一格。", "fs", [
        {"text": "Zhang San", "label": "姓名"},
        {"tap": "TAB"},
        {"text": "A-1024", "label": "编号"},
        {"tap": "TAB"},
        {"repeat": 3, "label": "三个选项", "steps": [
            {"tap": "SPACE"},
            {"tap": "TAB"},
        ]},
        {"tap": "ENTER", "label": "下一行"},
        {"wait": [800, 1500], "label": "等页面"},
    ]),
    ("截图到剪贴板", "once", "Win+Shift+S 框选整屏。", "fs", [
        {"tap": "S", "mods": ["gui", "shift"], "label": "截图工具"},
        {"wait": 600},
        {"moveto": [2, 4]},
        {"press": "left"},
        {"moveto": [98, 96], "label": "框选"},
        {"release": "left"},
    ]),
    ("每周报表", "once", "放在 TF 卡上的长宏示例。", "sd", [
        {"tap": "R", "mods": ["gui"]},
        {"wait": 500},
        {"text": "excel\n", "label": "打开表格"},
        {"wait": 3000},
        {"repeat": 12, "label": "逐行", "steps": [
            {"tap": "DOWN"},
            {"tap": "C", "mods": ["ctrl"]},
            {"wait": 200},
        ]},
    ]),
]

# 英文页截图用的示例宏（--lang en）：同样的步骤，名字、备注、标签换成英文
SAMPLES_EN = [
    ("Save and close", "once", "Save the current document, wait half a second, then close the window.", "fs", [
        {"tap": "S", "mods": ["ctrl"], "label": "Save"},
        {"wait": 500},
        {"tap": "F4", "mods": ["alt"], "label": "Close window"},
    ]),
    ("Fill form", "loop", "Fills one row per run: name and ID, then Enter to the next row. Put the cursor in the first cell first.", "fs", [
        {"text": "Zhang San", "label": "Name"},
        {"tap": "TAB"},
        {"text": "A-1024", "label": "ID"},
        {"tap": "TAB"},
        {"repeat": 3, "label": "Three options", "steps": [
            {"tap": "SPACE"},
            {"tap": "TAB"},
        ]},
        {"tap": "ENTER", "label": "Next row"},
        {"wait": [800, 1500], "label": "Wait for page"},
    ]),
    ("Screenshot to clipboard", "once", "Win+Shift+S, select the whole screen.", "fs", [
        {"tap": "S", "mods": ["gui", "shift"], "label": "Snipping tool"},
        {"wait": 600},
        {"moveto": [2, 4]},
        {"press": "left"},
        {"moveto": [98, 96], "label": "Select"},
        {"release": "left"},
    ]),
    ("Weekly report", "once", "A long macro kept on the microSD card.", "sd", [
        {"tap": "R", "mods": ["gui"]},
        {"wait": 500},
        {"text": "excel\n", "label": "Open spreadsheet"},
        {"wait": 3000},
        {"repeat": 12, "label": "Row by row", "steps": [
            {"tap": "DOWN"},
            {"tap": "C", "mods": ["ctrl"]},
            {"wait": 200},
        ]},
    ]),
]
PAINT_EN = {"name": "Paint test",
            "note": "Demo and regression test: opens Paint, draws a pelican riding a bicycle, colors the beak orange, "
                    "writes a line of English. Needs a 1920×1080 primary display at 100% and an English input method.",
            "labels": {"写字": "Write text", "打开画图": "Open Paint", "最大化": "Maximize", "涂鸟嘴": "Color the beak",
                       "画车架": "Draw frame", "画车轮": "Draw wheels", "画鹈鹕": "Draw pelican"}}
CURRENT = {"zh": "填单", "en": "Fill form"}

# 手柄模式的截图（--usb xinput）用的手柄宏：名字、备注、标签按语言
PAD_TEXT = {"zh": ("绕圈走", "左摇杆往前走、右摇杆转视角，同时连按 A。", "起手", "跳一下"),
            "en": ("Walk in a circle", "Walk forward with the left stick, turn the camera with the right, and tap A.", "Opener", "Jump")}
PAD_CURRENT = {"zh": "绕圈走", "en": "Walk in a circle"}


def pad_samples(lang: str) -> list:
    name, note, l1, l2 = PAD_TEXT[lang]
    walk = {"name": name, "kind": "gamepad", "mode": "once", "author": "blocks", "rev": 1, "note": note, "steps": [
        {"motion": "left", "seq": "236", "step": "2f", "hit": "x", "label": l1}, {"wait": "20f"},
        {"together": [
            [{"stick": "left", "dir": "up", "r": 0.8, "dur": "5f", "ease": "smooth"}, {"wait": 2000},
             {"flick": "left", "dir": "down", "dur": "6f"}],
            [{"circle": "right", "turns": 2, "dur": 2000, "r": 0.6}],
            [{"mash": "a", "hz": 10, "dur": 1500}, {"trigger": "rt", "value": 1, "dur": 300}]]},
        {"btn": "b", "dur": "4f", "label": l2}, {"neutral": True}]}
    combo = {"name": "连招" if lang == "zh" else "Combo", "kind": "gamepad", "mode": "loop", "author": "agent", "rev": 3, "steps": [
        {"motion": "left", "seq": "236", "hit": "x"}, {"wait": "12f"}, {"motion": "left", "seq": "623", "hit": "y"},
        {"wait": "30f"}, {"neutral": True}]}
    return [walk, combo]


def _relabel(steps: list, names: dict) -> None:
    for st in steps:
        if st.get("label") in names:
            st["label"] = names[st["label"]]
        if "steps" in st:
            _relabel(st["steps"], names)


def seed(url: str, key: bytes, lang: str = "zh", dev=None, usb: str = "hid") -> None:
    c = Client(url, key, timeout=10)
    ops.push(c, "apps/macro", start=True, settle=0.2)             # 宏播放器装上并启动
    ops.auto(c, macro.APP_ID)                                     # 开机自动启动
    paint = ROOT / "examples" / "macros" / "画图测试.json"
    if lang == "en":
        doc = json.loads(paint.read_text(encoding="utf-8"))
        doc["name"], doc["note"] = PAINT_EN["name"], PAINT_EN["note"]
        _relabel(doc["steps"], PAINT_EN["labels"])
        webops.macro_put(c, doc=doc)
    else:
        webops.macro_put(c, file=str(paint), write_back=False)   # 不改仓库里的文件
    for name, mode, note, where, steps in (SAMPLES_EN if lang == "en" else SAMPLES):
        doc = {"name": name, "mode": mode, "author": "blocks", "rev": 1, "note": note, "steps": steps}
        webops.macro_put(c, doc=doc, sd=(where == "sd"))
    webops.macro_select(c, CURRENT[lang])
    for doc in pad_samples(lang):                                 # 手柄宏哪种模式下都能放上去
        webops.macro_put(c, doc=doc)
    if usb == "xinput":                                           # 手柄模式：相当于切过去重启了一次，再选手柄宏
        dev.usb_mode = dev.usb_nvs = "xinput"
        dev.macro_boot()
        webops.macro_select(c, PAD_CURRENT[lang])


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8790)
    ap.add_argument("--key", required=True, help="64 位十六进制；截图脚本把同一把写进浏览器")
    ap.add_argument("--lang", choices=["zh", "en"], default="zh", help="示例宏与设备屏幕语言")
    ap.add_argument("--usb", choices=["hid", "xinput"], default="hid", help="USB 模式：xinput 截手柄模式的页面")
    a = ap.parse_args()
    key = bytes.fromhex(a.key)

    dev = fake.FakeDevice(key=key, dev_id=DEV_ID)
    dev.pair_auto = "approve"
    dev.lang, dev.lang_chosen = a.lang, True
    dev.wifi_known = [{"ssid": WIFI, "pass": "", "channel": 6, "last_ok": int(time.time())},
                      {"ssid": "Office-5F", "pass": "", "channel": 11, "last_ok": int(time.time()) - 86400 * 3}]
    dev.wifi_current = WIFI
    info = dev.info

    def info_with_ip():
        d = info()
        d["wifi"]["ip"] = DEV_IP
        return d

    dev.info = info_with_ip
    srv = fake.make_server(dev, port=a.port)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        seed(f"http://127.0.0.1:{a.port}", key, a.lang, dev, a.usb)
        print(json.dumps({"ready": True, "port": a.port, "id": DEV_ID}), flush=True)
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        pass
    finally:
        srv.shutdown()
        srv.server_close()
        dev.stop()


if __name__ == "__main__":
    main()
