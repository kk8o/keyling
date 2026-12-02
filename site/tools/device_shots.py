"""官网用的设备屏幕真机截屏：在设备上逐页叫出界面、截屏，存到 out/ui/site/<语言>/（320×172 原尺寸），
再由 site/tools/gen_screens.py 放大 2 倍放进官网。不按键、不动鼠标：输出中的画面靠 `stick monitor` 与
POST /v1/debug/status 注入状态叫出来，不真的跑宏。

官网上不出现真实设备的编号与局域网地址：
- 设备编号：系统页的状态栏与「找设备」页画的是开机时传给 ui_init 的名字。截图前临时把
  components/stick_core/stick_core.c 里 `ui_init(..., net_device_id())` 改成 `"stick-a1b2c3"`，`stick deploy` 上机，
  截完改回来再部署一次（这个改动不提交）。脚本开头会核对屏幕上的名字，不是占位值就停。
- 地址：主页的地址来自 WIFI_UP 状态，截主页前注入 192.168.1.50。注入到期会连真实的 WIFI_UP 一起清掉
  （网络照常，只是屏幕不再显示地址），所以截完要重启一次（改回编号再部署时顺带重启了）。
- 配网页的热点名、密码也是注入的占位值。

截三种风格：B 柔光（默认）截全套，A 极简、C 仪器只截主屏四张（主页、宏就绪、输出中、急停）给首页对比用。
中英文各一套（截英文时把设备界面切成英文，截完切回开始时的语言、风格，并重新打开开始时在前台的应用）。

用法（仓库根目录）：uv run --project host python site/tools/device_shots.py [--lang zh|en]
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

from PIL import Image

from stick import ops

ROOT = Path(__file__).resolve().parents[2]
NAME = "stick-a1b2c3"
IP = "192.168.1.50"
LINGER = 4.5   # 监视页清掉之后还会留 3 秒（LINGER_MS），等它走完才是主页

c = ops.make_connect()()
LANGS = [sys.argv[sys.argv.index("--lang") + 1]] if "--lang" in sys.argv else ["zh", "en"]


def stick(*a: str) -> None:
    subprocess.run(["uv", "run", "--project", str(ROOT / "host"), "--no-sync", "stick", *a], check=True,
                   capture_output=True)


def inject(id_: str, op: str = "set", value: int = -1, detail: str = "", seconds: int = 15) -> None:
    c.post_json("/v1/debug/status", {"id": id_, "op": op, "value": value, "detail": detail, "seconds": seconds})


def mon(obj: dict, ttl: int = 30) -> None:
    ops.monitor_set(c, obj, ttl_s=ttl)


def grab() -> Image.Image:
    w, h, fmt, data = c.snap()
    assert fmt == "rgb565le", fmt
    px = bytearray(w * h * 3)
    for i in range(w * h):
        v = data[2 * i] | data[2 * i + 1] << 8
        r, g, b = v >> 11, (v >> 5) & 63, v & 31
        px[3 * i:3 * i + 3] = bytes(((r * 527 + 23) >> 6, (g * 259 + 33) >> 6, (b * 527 + 23) >> 6))
    return Image.frombytes("RGB", (w, h), bytes(px))


class Shots:
    def __init__(self, lang: str):
        self.dir = ROOT / "out" / "ui" / "site" / lang
        self.dir.mkdir(parents=True, exist_ok=True)
        self.en = lang == "en"

    def snap(self, name: str) -> Image.Image:
        im = grab()
        im.save(self.dir / f"{name}.png")
        print(" ", name, flush=True)
        return im

    def snap_still(self, name: str, timeout: float = 12.0) -> Image.Image:
        """放不下而在滚动的字：等到它停在开头（滚动每轮开头停 1.5 秒）——连着两帧一样才存。"""
        prev, t0 = grab(), time.monotonic()
        while time.monotonic() - t0 < timeout:
            time.sleep(0.3)
            im = grab()
            if im.tobytes() == prev.tobytes():
                break
            prev = im
        im.save(self.dir / f"{name}.png")
        print(" ", name, flush=True)
        return im

    def snap_bright(self, name: str) -> Image.Image:
        """主页：时钟冒号每 500 ms 亮暗一次，隔 0.5 秒连拍两帧，存亮的那张。"""
        a = grab()
        time.sleep(0.5)
        b = grab()
        im = a if sum(a.convert("L").getdata()) >= sum(b.convert("L").getdata()) else b
        im.save(self.dir / f"{name}.png")
        print(" ", name, flush=True)
        return im

    def T(self, zh: str, en: str) -> str:
        return en if self.en else zh


def check_name() -> None:
    """找设备页上画的是开机时的名字：不是占位值说明没换临时内核，停下。"""
    c.post_json("/v1/identify")
    time.sleep(0.8)
    tree = json.dumps(c.ui("all"), ensure_ascii=False)
    time.sleep(5)   # 找设备页停 5 秒
    if NAME not in tree:
        raise SystemExit(f"屏幕上的设备编号不是占位值 {NAME}：先按本文件开头的说明换临时内核")


def home_clean() -> None:
    """真正的主页：停掉前台应用、清掉监视页，注入占位地址。"""
    stick("monitor", "--clear")
    stick("stop")
    inject("WIFI_UP", detail=IP, seconds=30)
    time.sleep(LINGER)


def main_screens(s: Shots, prefix: str = "") -> None:
    """主屏四张：主页、宏就绪、输出中、急停。
    宏就绪：开着宏播放器，用 `stick eval` 在应用里调 monitor.set（应用设的就绪状态才有 BOOT 键帽；宏播放器自己的
    文字只有中文，英文版靠这一步换成英文）。"""
    T = s.T
    home_clean()
    s.snap_bright(f"{prefix}home")
    stick("start", "macro")
    time.sleep(2.0)
    lua = ('monitor.set{name="%s", mode="%s", source="%s", state="ready", line1="%s", line2="%s"}'
           % (T("画图测试", "Paint test"), T("单次", "Once"), T("设备", "Device"), T("271 步", "271 steps"),
              T("单击运行 · 双击切换", "Click: run · Double: next")))
    stick("eval", lua)
    time.sleep(1.0)
    s.snap_still(f"{prefix}macro-idle")
    mon({"name": T("画图测试", "Paint test"), "mode": T("单次", "Once"), "source": T("设备", "Device"),
         "state": "running", "line1": T("第 128/271 步", "Step 128/271"), "line2": "Ctrl + S", "progress": 47})
    inject("HID_ACTIVE", seconds=8)
    time.sleep(1.0)
    s.snap(f"{prefix}monitor")
    inject("HID_ACTIVE", "clear")
    mon({"name": T("填单", "Fill form"), "mode": "LOOP", "state": "stopped",
         "line1": T("停在第 12 轮 3/7 保存", "Loop 12, step 3/7"),
         "line2": T("再单击 BOOT 从第 1 步开始", "Click BOOT to restart")})
    time.sleep(1.2)
    s.snap(f"{prefix}stopped")
    stick("monitor", "--clear")
    time.sleep(LINGER)


def system_pages(s: Shots) -> None:
    T = s.T
    home_clean()
    inject("HID_STOPPED", "event", detail="host")   # 提示条叠在主页上
    time.sleep(0.9)
    s.snap("toast")
    time.sleep(8.5)   # 提示条停 8 秒
    inject("PAIRED", "event", detail="Chrome")   # 名字长到折两行时提示条有毛病（第二行不显示），另修
    time.sleep(0.9)
    s.snap("paired")
    time.sleep(8.5)
    for name, id_, value, detail in [
        ("boot", "BOOT_HINT", 3, ""),
        ("ota", "OTA_RECEIVING", 62, "kernel_b"),
        ("pair", "PAIRING", -1, "3256\tChrome · Windows"),
        ("pair-agent", "PAIRING", -1, "0937\tClaude Code"),
    ]:
        inject(id_, value=value, detail=detail, seconds=6)
        time.sleep(1.0)
        s.snap(name)
        inject(id_, "clear")
        time.sleep(0.8)
    # 配网页：底行每 3 秒在地址、退出提示（中英都显示时还有英文退出提示）间轮换，连截几帧，按底行分开存
    inject("PROVISIONING", detail=f"{NAME}\t12345678", seconds=15)
    time.sleep(1.0)
    seen: list[Image.Image] = []
    for _ in range(10):
        im = grab()
        tail = im.crop((0, 140, 320, 172)).tobytes()
        if all(tail != x.crop((0, 140, 320, 172)).tobytes() for x in seen):
            seen.append(im)
        time.sleep(1.0)
    for i, im in enumerate(seen):
        im.save(s.dir / f"provision-{i}.png")
        print(" ", f"provision-{i}", flush=True)
    inject("PROVISIONING", "clear")
    time.sleep(1.0)
    c.post_json("/v1/identify")
    time.sleep(0.8)
    s.snap("identify")
    time.sleep(5)
    inject("REBOOTING", "event")
    time.sleep(0.8)
    s.snap("reboot")
    time.sleep(9.5)   # 正在重启页停 9 秒（只是画面，不会真重启）
    # Lua 应用：裁掉状态栏，只留应用区
    for app in ("clock", "hello"):
        stick("start", app)
        time.sleep(2.5)
        s.snap(f"app-{app}")
    stick("stop")


def main() -> None:
    lang0 = c.get_json("/v1/lang").get("lang") or "zh"
    style0 = c.get_json("/v1/display").get("style") or "b"
    app0 = (c.info().get("apps") or {}).get("running") or ""
    try:
        c.post_json("/v1/display", {"style": "b"})
        check_name()
        for lang in LANGS:
            stick("lang", lang)
            time.sleep(1.0)
            s = Shots(lang)
            print(lang, "B", flush=True)
            c.post_json("/v1/display", {"style": "b"})
            main_screens(s)
            system_pages(s)
            for st in ("a", "c"):
                print(lang, st.upper(), flush=True)
                c.post_json("/v1/display", {"style": st})
                time.sleep(1.0)
                main_screens(s, f"style-{st}-")
    finally:
        c.post_json("/v1/display", {"style": style0})
        stick("lang", lang0)
        stick("monitor", "--clear")
        if app0:
            stick("stop")
            stick("start", app0)
    print("截屏：", ROOT / "out" / "ui" / "site")


if __name__ == "__main__":
    main()
