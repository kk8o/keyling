"""在设备上逐页叫出系统界面并截屏，和样张（out/ui/crystal/）并排拼成对照图。改了界面、部署之后跑。

靠 POST /v1/debug/status 注入状态、/v1/identify、`stick monitor` 叫出各页，不碰 HID 输出。
用法（仓库根目录）：uv run --project host python tools/ui_shots.py [--out 目录] [--tree] [场景 ...]
场景：home idle ready toast boot provision ota identify monitor stopped pair reboot
  （默认除 reboot 外全部；reboot 页会停 9 秒；idle 先停掉前台应用、截真正的主页，截完再开回来）
输出：out/ui/shots/<场景>.png 与 compare.png（左设备、右样张）；设备是英文时放 out/ui/shots-en/、对照 crystal-en。
--out 目录：截屏放到这个目录（重构前后各存一套，用 tools/ui_diff.py 逐像素比）；--tree 每个场景另存
  /v1/ui?layer=all 的对象树为 <场景>.json。
样张先用 tools/ui_mockup.py --crystal（英文加 --lang en）生成。
刚部署完会有 5 秒「新版本已确认」提示条，等它走完再跑。跑完会把开始时在前台的应用重新开起来
（stopped 场景的 `stick monitor --clear` 会清掉应用自己的监视页状态）。
"""
import json
import subprocess
import sys
import time
from pathlib import Path

from PIL import Image, ImageDraw

from stick import ops

ROOT = Path(__file__).resolve().parent.parent
c = ops.make_connect()()
ARGS = sys.argv[1:]
TREE = "--tree" in ARGS
if TREE:
    ARGS.remove("--tree")
OUT_DIR = None
if "--out" in ARGS:
    i = ARGS.index("--out")
    OUT_DIR = Path(ARGS[i + 1])
    del ARGS[i:i + 2]
# 按设备当前的界面语言对照：英文用 ui_mockup.py --crystal --lang en 的样张，截屏放 shots-en/
EN = c.get_json("/v1/lang").get("lang") == "en"
SHOTS = OUT_DIR or ROOT / "out" / "ui" / ("shots-en" if EN else "shots")
MOCK = ROOT / "out" / "ui" / ("crystal-en" if EN else "crystal")
SHOTS.mkdir(parents=True, exist_ok=True)
APP0 = (c.info().get("apps") or {}).get("running") or ""


def inject(id_, op="set", value=-1, detail="", seconds=15):
    return c.post_json("/v1/debug/status", {"id": id_, "op": op, "value": value, "detail": detail, "seconds": seconds})


def snap(name):
    w, h, fmt, data = c.snap()
    assert fmt == "rgb565le", fmt
    px = bytearray(w * h * 3)
    for i in range(w * h):
        v = data[2 * i] | data[2 * i + 1] << 8
        r, g, b = v >> 11, (v >> 5) & 63, v & 31
        px[3 * i:3 * i + 3] = bytes(((r * 527 + 23) >> 6, (g * 259 + 33) >> 6, (b * 527 + 23) >> 6))
    im = Image.frombytes("RGB", (w, h), bytes(px))
    im.save(SHOTS / f"{name}.png")
    if TREE:
        (SHOTS / f"{name}.json").write_text(json.dumps(c.ui("all"), ensure_ascii=False, indent=1), encoding="utf-8")
    return im


def stick(*args):
    # --no-sync：stick-mcp 正在运行时同步环境会因 stick-mcp.exe 被占用失败
    subprocess.run(["uv", "run", "--project", str(ROOT / "host"), "--no-sync", "stick", *args], check=True,
                   capture_output=True)


def monitor_set(obj, ttl):
    stick("monitor", "--ttl", str(ttl), json.dumps(obj, ensure_ascii=False))


SCEN = {}


def scen(mock):
    def deco(fn):
        SCEN[fn.__name__] = (fn, mock)
        return fn
    return deco


@scen("01-home")
def home():
    time.sleep(1.2)
    return snap("home")


@scen("01-home")
def idle():
    """真正的主页：先停掉前台应用（宏播放器开着时主页被它盖住），截完开回来。"""
    if APP0:
        stick("stop")
        time.sleep(1.5)
    im = snap("idle")
    if APP0:
        stick("start", APP0)
        time.sleep(1.5)
    return im


@scen("08-monitor")
def ready():
    """宏就绪（监视页 ready 状态，宏播放器平时就是这一屏）。"""
    monitor_set({"name": "画图测试", "mode": "单次", "source": "设备", "state": "ready", "line1": "271 步",
                 "line2": "单击运行 · 双击换下一个"}, 30)
    time.sleep(1.0)
    return snap("ready")


@scen("11-pair")
def pair():
    inject("PAIRING", detail="3256\tChrome · Windows", seconds=6)
    time.sleep(1.0)
    im = snap("pair")
    inject("PAIRING", "clear")
    time.sleep(0.8)
    return im


@scen("02-toast")
def toast():
    inject("HID_STOPPED", "event", detail="host")
    time.sleep(0.9)
    im = snap("toast")
    time.sleep(8)   # 提示条停 8 秒
    return im


@scen("03-boot")
def boot():
    inject("BOOT_HINT", value=3, seconds=6)
    time.sleep(0.8)
    im = snap("boot")
    inject("BOOT_HINT", "clear")
    return im


@scen("04-provision")
def provision():
    inject("PROVISIONING", detail="stick-cb1fd4\t12345678", seconds=6)
    time.sleep(1.0)
    im = snap("provision")
    inject("PROVISIONING", "clear")
    return im


@scen("05-ota")
def ota():
    inject("OTA_RECEIVING", value=62, detail="kernel_b", seconds=6)
    time.sleep(1.0)
    im = snap("ota")
    inject("OTA_RECEIVING", "clear")
    return im


@scen("06-identify")
def identify():
    c.post_json("/v1/identify")
    time.sleep(0.8)
    im = snap("identify")
    time.sleep(5)   # 找设备页停 5 秒
    return im


@scen("08-monitor")
def monitor():
    monitor_set({"name": "填单", "mode": "LOOP", "source": "Lua", "state": "running", "line1": "第 12 轮",
                 "line2": "剩 2 分", "progress": 40}, 30)
    inject("HID_ACTIVE", seconds=8)
    time.sleep(1.0)
    im = snap("monitor")
    inject("HID_ACTIVE", "clear")
    return im


@scen("09-stopped")
def stopped():
    monitor_set({"name": "填单", "mode": "LOOP", "state": "stopped", "line1": "停在第 12 轮 3/7 保存",
                 "line2": "再单击 BOOT 从第 1 步开始"}, 30)
    time.sleep(1.0)
    im = snap("stopped")
    stick("monitor", "--clear")
    return im


@scen("07-reboot")
def reboot():
    inject("REBOOTING", "event")
    time.sleep(0.8)
    return snap("reboot")


def main():
    names = ARGS or [n for n in SCEN if n != "reboot"]
    pairs = []
    try:
        for n in names:
            fn, mock = SCEN[n]
            im = fn()
            mp = MOCK / f"{mock}.png"
            m = Image.open(mp).convert("RGB") if mp.exists() else Image.new("RGB", im.size, (0, 0, 0))
            pairs.append((n, im, m))
            print(n, "ok", flush=True)
    finally:
        # 监视页场景会盖掉、清掉应用自己的监视页状态：重开开始时在前台的应用恢复
        if APP0 and ({"ready", "monitor", "stopped"} & set(names)):
            stick("stop")
            stick("start", APP0)
    sc = 2
    W, H = 320 * sc, 172 * sc
    S = Image.new("RGB", (W * 2 + 30, len(pairs) * (H + 34) + 10), (30, 32, 38))
    d = ImageDraw.Draw(S)
    for i, (n, im, m) in enumerate(pairs):
        y = 10 + i * (H + 34)
        d.text((10, y), f"{n}: device (left) / mockup (right)", fill=(200, 200, 200))
        S.paste(im.resize((W, H), Image.NEAREST), (10, y + 16))
        S.paste(m.resize((W, H), Image.NEAREST), (W + 20, y + 16))
    S.save(SHOTS / "compare.png")
    print("compare:", SHOTS / "compare.png")


if __name__ == "__main__":
    main()
