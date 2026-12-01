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
        {"key": "ctrl+s", "label": "保存"},
        {"wait": 500},
        {"key": "alt+f4", "label": "关闭窗口"},
    ]),
    ("填单", "loop", "每轮填一行：姓名、编号，回车到下一行。运行前把光标放在第一格。", "fs", [
        {"type": "Zhang San", "label": "姓名"},
        {"key": "tab"},
        {"type": "A-1024", "label": "编号"},
        {"key": "tab"},
        {"repeat": 3, "label": "三个选项", "steps": [
            {"key": "space"},
            {"key": "tab"},
        ]},
        {"key": "enter", "label": "下一行"},
        {"wait": [800, 1500], "label": "等页面"},
    ]),
    ("截图到剪贴板", "once", "Win+Shift+S 框选整屏。", "fs", [
        {"key": "gui+shift+s", "label": "截图工具"},
        {"wait": 600},
        {"moveto": [2, 4]},
        {"press": "left"},
        {"moveto": [98, 96], "label": "框选"},
        {"release": "left"},
    ]),
    ("每周报表", "once", "放在 TF 卡上的长宏示例。", "sd", [
        {"key": "gui+r"},
        {"wait": 500},
        {"type": "excel\n", "label": "打开表格"},
        {"wait": 3000},
        {"repeat": 12, "label": "逐行", "steps": [
            {"key": "down"},
            {"key": "ctrl+c"},
            {"wait": 200},
        ]},
    ]),
]


def seed(url: str, key: bytes) -> None:
    c = Client(url, key, timeout=10)
    ops.push(c, "apps/macro", start=True, settle=0.2)             # 宏播放器装上并启动
    ops.auto(c, macro.APP_ID)                                     # 开机自动启动
    webops.macro_put(c, file=str(ROOT / "examples" / "macros" / "画图测试.json"), write_back=False)   # 不改仓库里的文件
    for name, mode, note, where, steps in SAMPLES:
        doc = {"v": 1, "name": name, "mode": mode, "author": "blocks", "rev": 1, "note": note, "steps": steps}
        webops.macro_put(c, doc=doc, sd=(where == "sd"))
    webops.macro_select(c, "填单")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8790)
    ap.add_argument("--key", required=True, help="64 位十六进制；截图脚本把同一把写进浏览器")
    a = ap.parse_args()
    key = bytes.fromhex(a.key)

    dev = fake.FakeDevice(key=key, dev_id=DEV_ID)
    dev.pair_auto = "approve"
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
        seed(f"http://127.0.0.1:{a.port}", key)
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
