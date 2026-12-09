"""多步操作：部署、健康检查、配对、首刷、崩溃转储、截屏、跟日志、HID（含时间线下发、等执行完、租约续期）、应用、文件。命令行与 MCP 共用。

每个函数返回 dict（含 ok），出错抛 StickError。connect 是无参函数，返回 Client（重启后 IP 变了可以重新解析）。
"""
from __future__ import annotations

import contextlib
import json
import math
import os
import re
import time
from pathlib import Path
from typing import Callable, Iterator, Optional

from . import builds, devices, png, tz as tzmod
from .client import Client, StickError, check_tag
from .paths import ROOT, out_dir, rel

Connect = Callable[[], Client]
Progress = Optional[Callable[[str], None]]

BAD_LOG = re.compile(r"Guru Meditation|panic'ed|abort\(\) was called|assert failed|Backtrace:|"
                     r"stack overflow|Task watchdog got triggered", re.I)


def _say(cb: Progress, msg: str) -> None:
    if cb:
        cb(msg)


def recent_logs(c: Client, n: int = 40) -> list[str]:
    try:
        return [x["text"] for x in c.logs(max_lines=n).get("lines", [])]
    except StickError:
        return []


def health(c: Client) -> dict:
    """新内核是否健康：状态里没有 FAULT，日志里没有崩溃痕迹。"""
    problems = []
    try:
        st = c.status()
        for a in st.get("active", []):
            if a.get("id") == "FAULT":
                problems.append(f"FAULT {a.get('detail', '')}".strip())
    except StickError as e:
        problems.append(f"status 读不到：{e.code}")
    try:
        for x in c.logs(since=0, max_lines=500).get("lines", []):
            if BAD_LOG.search(x["text"]):
                problems.append(x["text"][:160])
                break
    except StickError as e:
        problems.append(f"logs 读不到：{e.code}")
    return {"ok": not problems, "problems": problems}


def wait_reboot(connect: Connect, client: Client, u0: int, t0: float, timeout: float,
                poll: float = 0.5, progress: Progress = None) -> tuple[Client, dict]:
    """等设备重启并重新上线。判据：连不上过，或运行时长比墙钟落后 1 秒以上。"""
    deadline = time.time() + timeout
    went_down = False
    down_since = None
    while time.time() < deadline:
        try:
            info = client.info(timeout=2)
            lag = u0 + (time.time() - t0) * 1000 - info.get("uptime_ms", 0)
            if went_down or lag > 1000:
                return client, info
        except StickError:
            if not went_down:
                _say(progress, "设备重启中…")
            went_down = True
            down_since = down_since or time.time()
            if time.time() - down_since > 8:  # IP 可能变了
                try:
                    client = connect()
                except StickError:
                    pass
                down_since = time.time()
        time.sleep(poll)
    raise StickError("timeout", f"{timeout:.0f} 秒内设备没有重新上线")


RELEASE_URL = "https://keyling.dev/firmware/latest/release.json"   # 官网在线安装用的发布包（docs/web-flash.md）


def _release_latest(url: str = RELEASE_URL, timeout: float = 5.0) -> dict:
    """官网发布包的版本与构建号；取不到抛 StickError(unreachable)。只是 GET 一个公开的 json，不带任何本机信息。"""
    import urllib.request

    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "keyling-host"}),
                                    timeout=timeout) as r:
            d = json.loads(r.read().decode("utf-8"))
    except Exception as e:  # noqa: BLE001  网络、证书、格式错一律当取不到
        raise StickError("unreachable", f"{url}：{e.__class__.__name__} {e}") from e
    return {"version": d.get("version"), "channel": d.get("channel"), "released": d.get("released"),
            "kernel": (d.get("kernel") or {}).get("build"), "rescue": (d.get("rescue") or {}).get("build")}


def firmware_latest(info: dict, release: bool = True) -> dict:
    """设备上的固件是不是最新：对比本机归档里最近一次构建（开发这台电脑才有）与官网发布包（release=False 不联网）。
    latest：内核与恢复固件都和官网发布包一致为 true，有一个不一致为 false，两边都比不了为 null；
    same_as_archive 是跟本机归档比（开发中常比发布包新）；release_error 说明官网取不到的原因。"""
    ota = info.get("ota") or {}
    dev = {"kernel": "", "rescue": ""}
    for s in ota.get("slots") or []:
        lab = s.get("label", "")
        if lab == "rescue":
            dev["rescue"] = s.get("build", "")
        elif lab == ota.get("running") and lab.startswith("kernel"):
            dev["kernel"] = s.get("build", "")
    if info.get("mode") == "kernel" and not dev["kernel"]:
        dev["kernel"] = (info.get("fw") or {}).get("build", "")
    out: dict = {"device": dev}
    arch = {}
    for t in ("kernel", "rescue"):
        try:
            arch[t] = builds.latest(t).get("build")
        except (StickError, OSError, ValueError):
            arch[t] = None
    out["archive"] = arch if any(arch.values()) else None
    rel_ = None
    if release:
        try:
            rel_ = _release_latest()
        except StickError as e:
            out["release_error"] = e.message
    out["release"] = rel_

    def same(ref: Optional[dict]) -> Optional[bool]:
        if not ref:
            return None
        pairs = [(dev[t], ref.get(t)) for t in ("kernel", "rescue") if ref.get(t) and dev[t]]
        return all(a.startswith(b[:8]) or b.startswith(a[:8]) for a, b in pairs) if pairs else None
    out["same_as_release"] = same(rel_)
    out["same_as_archive"] = same(out["archive"])
    out["latest"] = out["same_as_release"]
    return out


def boot(connect: Connect, target: str, timeout: float = 40, poll: float = 0.5, progress: Progress = None) -> dict:
    """切固件并等设备回来，按设备实际在跑的核对是否切成。
    切换请求偶尔收不到回复（设备已在切）：不直接报 unreachable，照样等它回来再核对；设备根本没重启才报原来的错。"""
    c = connect()
    info0 = c.info(timeout=5)
    u0, t0 = info0.get("uptime_ms", 0), time.time()
    lost = None
    try:
        r = c.boot(target)
    except StickError as e:
        if e.code != "unreachable":
            raise
        r, lost = {}, e
    try:
        c, info = wait_reboot(connect, c, u0, t0, timeout, poll=poll, progress=progress)
    except StickError:
        if lost:   # 没回复、也没重启：请求多半没送到
            raise lost
        raise
    note = f"切换请求没收到回复（{lost.message}），按设备回来后的实际状态判断" if lost else None
    running = (info.get("ota") or {}).get("running", "")
    mode = info.get("mode", "")
    want = r.get("target") or ("rescue" if target == "rescue" else target if target.startswith("kernel_") else None)
    ok = mode == "rescue" if target == "rescue" else (mode == "kernel" and (want is None or running == want))
    out = {"ok": ok, "target": target, "mode": mode, "running": running,
           "build": (info.get("fw") or {}).get("build", "")}
    if note:
        out["note"] = note
    if not ok:
        out["error"] = "boot_failed"
        out["message"] = f"要切到 {target}，设备回来后在跑 {mode} {running}"
    return out


def wrong_key_message(dev: str, img: str = "") -> str:
    """设备认的签名密钥与镜像的不同时给人看的说明：是哪把、为什么、怎么换。"""
    from . import release

    local = local_key_digest() if dev or img else ""

    def name(d: str) -> str:
        if d == release.OFFICIAL_KEY_DIGEST:
            return "官方签名密钥"
        if d == local:
            return f"本机签名密钥（{d[:8]}…）"
        return f"签名密钥 {d[:8]}…"

    who = (f"{name(dev)}签的固件" + ("（官网在线安装的就是这种）" if dev == release.OFFICIAL_KEY_DIGEST else "")
           if dev else "另一把密钥签的固件")
    mine = f"，这个镜像是{name(img)}签的" if img else ""
    return (f"这台设备认的是另一把签名密钥：它在跑{who}{mine}。经 Wi-Fi 只收同一把密钥签的更新，这次什么也没写入。"
            "要换成本机的密钥：按住 BOOT 插上 USB，stick usb-flash（刷入本机签名的恢复固件并配对），再 stick deploy；"
            "要回到官方固件：在 https://keyling.dev/install 在线安装。")


def local_key_digest() -> str:
    """本机签名密钥的公钥摘要：取最近归档的内核镜像末尾签名块算（没有归档或没签名返回空串）。"""
    from . import release
    try:
        return release.key_digest(builds.abs_path(builds.latest("kernel")["bin"]).read_bytes())
    except (StickError, OSError, KeyError):
        return ""


def sign_key_label(dev: str) -> str:
    """info 里的 ota.sign_key → 「官方（14a00774…）」「本机（…）」或「另一把（…）：stick deploy 推不进去」。"""
    from . import release
    short = f"{dev[:8]}…"
    if dev == release.OFFICIAL_KEY_DIGEST:
        who = "官方"
    elif dev == local_key_digest():
        who = "本机"
    else:
        return f"另一把（{short}）：本机构建经 Wi-Fi 推不进去，换钥要经 USB 重刷"
    mine = local_key_digest()
    tail = "" if not mine or mine == dev else "：与本机密钥不同，stick deploy 推不进去"
    return f"{who}（{short}）{tail}"


def check_sign_key(info: dict, image: str) -> str:
    """上传前比签名：设备报了它认的公钥摘要（ota.sign_key）且与镜像不同就报 wrong_key，不上传。
    旧固件不报这一项时返回空串，交给设备验签。"""
    from . import release

    dev = (info.get("ota") or {}).get("sign_key") or ""
    if not dev:
        return ""
    img = release.key_digest(Path(image).read_bytes())
    if img != dev:
        raise StickError("wrong_key", wrong_key_message(dev, img), data={"device_key": dev, "image_key": img})
    return img


def _ota(c: Client, image: str, **kw) -> dict:
    """上传镜像；设备验签不过时把报错补成能照着做的说明。"""
    try:
        return c.ota(image, **kw)
    except StickError as e:
        if e.code == "wrong_key":
            raise StickError("wrong_key", f"{wrong_key_message('', '')}（设备：{e.message}）", e.status) from e
        if e.code == "copy_failed":
            raise StickError("copy_failed", "恢复固件已损坏：设备验过镜像，但拷进恢复固件分区时失败（内核照常运行，"
                                            "只是少了恢复固件这道保险）。再跑一次 stick deploy rescue；还不行就经 USB 重刷："
                                            "按住 BOOT 插上 USB，官网安装页选「只更新固件」，或 stick usb-flash", e.status) from e
        if e.code == "bad_image" and "VALIDATE" in (e.message or ""):
            raise StickError("bad_image", f"{e.message}：设备校验或验签没通过，什么也没写入。若设备在跑另一把密钥签的固件"
                                          "（比如官网安装的官方固件），经 Wi-Fi 推不进去，要经 USB 重刷换钥：按住 BOOT 插上 USB，"
                                          "stick usb-flash，再 stick deploy", e.status) from e
        raise


def deploy(connect: Connect, target: str = "kernel", image: Optional[str] = None, build: bool = True,
           confirm: bool = True, timeout: float = 40, poll: float = 0.5, settle: float = 3.0,
           progress: Progress = None) -> dict:
    """构建（可选）→ 上传 → 等重启 → 核对 → 健康检查 → 确认。"""
    t_start = time.time()
    rec = None
    if image is None:
        if build:
            _say(progress, f"构建 {target}…")
            rec = builds.build(target)
        else:
            rec = builds.latest(target)
        image = str(builds.abs_path(rec["bin"]))
    desc = builds.app_desc(image)
    _, want_project, _ = builds.target_of(target)
    if desc["project"] != want_project:
        raise StickError("wrong_project", f"{image} 是 {desc['project']}，不是 {want_project}")
    new = desc["build"]
    size = Path(image).stat().st_size

    c = connect()
    before = c.info()
    check_sign_key(before, image)
    old = before["fw"]["build"]
    result = {"ok": False, "target": target, "id": before.get("id"), "build": new, "version": desc["version"],
              "previous_build": old, "size": size}
    if rec:
        result["free_pct"] = rec.get("free_pct")

    if target == "rescue":
        if before.get("mode") == "rescue":
            raise StickError("bad_mode", "恢复固件不能写自己：先 stick boot kernel")
        _say(progress, f"上传恢复固件 {new}（{size // 1024} KB）…")
        r = _ota(c, image, slot="rescue", reboot=False)
        after = c.info()
        slot = next((s for s in after["ota"]["slots"] if s["label"] == "rescue"), {})
        result.update(ok=slot.get("build") == new, slot=r.get("slot"), rescue=slot,
                      seconds=round(time.time() - t_start, 1))
        if not result["ok"]:
            result["error"] = "verify_failed"
            result["message"] = (f"写完核对：恢复固件槽是 {slot.get('build') or '空'}（{slot.get('state')}），不是 {new}；"
                                 "再跑一次 stick deploy rescue")
        return result

    u0, t0 = before.get("uptime_ms", 0), time.time()
    _say(progress, f"上传内核 {new}（{size // 1024} KB）…")
    r = _ota(c, image, slot="kernel", reboot=True)
    result["slot"] = r.get("slot")
    c, info = wait_reboot(connect, c, u0, t0, timeout, poll, progress)
    now = info["fw"]["build"]
    result["mode"] = info.get("mode")
    if now != new:
        result.update(error="rolled_back", message=f"设备回来运行的是 {now}，新版本没起来",
                      running=now, ota_last=info["ota"].get("last"), crash=info.get("crash"),
                      reset_reason=info.get("reset_reason"), logs=recent_logs(c),
                      seconds=round(time.time() - t_start, 1))
        return result
    state = info["ota"].get("state")
    if settle:
        time.sleep(settle)
    h = health(c)
    result["health"] = h
    if state == "pending":
        if not h["ok"]:
            _say(progress, "新版本不健康，回滚…")
            u1, t1 = c.info().get("uptime_ms", 0), time.time()
            try:
                c.rollback()
                c, info2 = wait_reboot(connect, c, u1, t1, timeout, poll, progress)
                result["running"] = info2["fw"]["build"]
                result["ota_last"] = info2["ota"].get("last")
            except StickError as e:
                result["rollback_error"] = e.code
            result.update(error="unhealthy", message="；".join(h["problems"]), logs=recent_logs(c),
                          seconds=round(time.time() - t_start, 1))
            return result
        if confirm:
            _say(progress, "健康检查通过，确认…")
            c.confirm()
            state = c.info()["ota"].get("state")
            result["confirmed"] = state == "valid"
        else:
            result["confirmed"] = False
            result["confirm_left_s"] = c.info()["ota"].get("confirm_left_s")
    else:
        result["confirmed"] = state == "valid"
    result.update(ok=h["ok"] and (result["confirmed"] or not confirm), state=state,
                  seconds=round(time.time() - t_start, 1))
    if not result["ok"]:
        result.setdefault("error", "unhealthy")
    elif result.get("mode") == "kernel":
        try:  # 时区跟本机走：不一致就顺手改（失败不影响部署结果）
            t = tz_sync(c, only_if_differs=True)
            result["tz"] = {k: t.get(k) for k in ("zone", "tz", "changed")}
        except StickError as e:
            result["tz"] = {"error": e.code, "message": e.message}
    return result


# ---- 界面语言 ----

LANGS = ("zh", "en")


DISPLAY_DEFAULT = {"brightness": 80, "dim_s": 60, "off_s": 300}


# 状态总线里 AUTH_REJECTED 事件的 detail（设备鉴权拒收的原因，net_auth.c）→ 说明。bad_nonce 是常态：主机重发时自己换新的
AUTH_REJECT_NOTES = {
    "bad_nonce": "一次性 nonce 过期或已用过（常见于刚重启、隔了一阵才发、几个主机同时用）：主机工具会自动换新的重发，不用管",
    "bad_mac": "签名对不上：这台主机的配对密钥和设备认的不一样（设备另配对过）。stick pair --wifi 重新配对",
    "unpaired": "设备没配对过（或配对被清了）：stick pair --wifi",
    "auth_required": "请求没带签名头：一般是浏览器或脚本直接调了要鉴权的接口；配对后经主机工具或设备网页调",
}


def status(c: Client) -> dict:
    """状态总线快照（GET /v1/status）；最近事件里的 AUTH_REJECTED 按 detail 加一句说明 note。"""
    r = _ok(c.status())
    for e in r.get("recent") or []:
        if isinstance(e, dict) and e.get("id") == "AUTH_REJECTED" and e.get("detail") in AUTH_REJECT_NOTES:
            e["note"] = AUTH_REJECT_NOTES[e["detail"]]
    return r


def display(c: Client, brightness: Optional[int] = None, dim_s: Optional[int] = None,
            off_s: Optional[int] = None, style: Optional[str] = None) -> dict:
    """屏幕设置（interfaces.md 第 4 节「屏幕设置」）：常亮亮度、多久调暗、多久关背光（0 = 不调暗 / 不关）、
    界面风格 style（id，可选的见回复的 styles；立即重建、不重启）。都不给只看；给了的才改，设备校验（不合规 400 bad_display）。"""
    if brightness is None and dim_s is None and off_s is None and style is None:
        return _with_lang(c, _ok(c.display()))
    before = _ok(c.display())
    r = _ok(c.set_display(brightness=brightness, dim_s=dim_s, off_s=off_s, style=style))
    r["changed"] = any(before.get(k) != r.get(k) for k in (*DISPLAY_DEFAULT, "style"))
    return _with_lang(c, r)


def _with_lang(c: Client, r: dict) -> dict:
    """屏幕设置的回复带上界面语言（lang；读不到就不写），看屏幕时不用另查。"""
    try:
        lg = c.lang()
        if lg.get("lang"):
            r["lang"] = lg["lang"]
    except StickError:
        pass
    return r


def lang(c: Client, code: Optional[str] = None) -> dict:
    """设备屏幕的语言（interfaces.md 第 4 节「界面语言」）。给 code 就设（zh / en，立即生效），不给只看。"""
    if code is None:
        return _ok(c.lang())
    if code not in LANGS:
        raise StickError("bad_lang", f"lang 要是 {' / '.join(LANGS)}")
    before = _ok(c.lang()).get("lang")
    r = _ok(c.set_lang(code))
    r["changed"] = before != r.get("lang")
    return r


# ---- 时区 ----

def tz_show(c: Client) -> dict:
    r = _ok(c.time())
    zone, posix = tzmod.host_zone()
    r["host"] = {"zone": zone, "tz": posix}
    r["same"] = r.get("tz") == posix
    return r


def tz_sync(c: Client, zone: Optional[str] = None, only_if_differs: bool = False) -> dict:
    """设备时区设成 zone（IANA 名）；省略就用本机时区。返回设备回的时间信息，加 changed。"""
    if zone:
        name, posix = zone, tzmod.posix_of(zone)
    else:
        name, posix = tzmod.host_zone()
    if only_if_differs:
        cur = c.time()
        if cur.get("tz") == posix:
            return _ok(dict(cur, changed=False))
    r = _ok(c.set_time(posix, name))
    r["changed"] = True
    return r


def snap(c: Client, path: Optional[str] = None) -> dict:
    w, h, fmt, data = c.snap()
    if fmt != "rgb565le":
        raise StickError("bad_response", f"截屏格式 {fmt} 不认识")
    if path:
        p = Path(path)
    else:
        now = time.time()
        stem = time.strftime("snap-%Y%m%d-%H%M%S", time.localtime(now)) + f"-{int(now * 1000) % 1000:03d}"
        p = out_dir() / "snap" / f"{stem}.png"
        k = 1
        while p.exists():   # 同一毫秒截了两张：不覆盖前一张
            p = out_dir() / "snap" / f"{stem}-{k}.png"
            k += 1
    p.parent.mkdir(parents=True, exist_ok=True)
    png.write(p, w, h, data)
    return {"ok": True, "path": rel(p), "width": w, "height": h}


def follow_logs(c: Client, since: Optional[int] = None, poll: float = 0.3,
                until: Optional[float] = None) -> Iterator[dict]:
    """一直产出日志行（给 until 就到这个时刻为止）；设备重启后从 0 接着读。

    回复里的 boot 是开机随机编号：变了就是重启过，序号从 0 重来，丢掉这次按旧序号读到的行，从 0 重读。
    """
    nxt = since
    boot = None
    while until is None or time.time() < until:
        try:
            r = c.logs(since=nxt, max_lines=500)
        except StickError as e:
            yield {"seq": None, "ms": None, "text": f"[stick] {e.code}：{e.message}", "gap": True}
            time.sleep(1.0)
            continue
        b = r.get("boot")
        if boot is not None and b != boot:
            boot = b
            yield {"seq": None, "ms": None, "text": "[stick] 设备重启了，从头读", "gap": True}
            nxt = 0
            continue
        boot = b
        if r.get("dropped"):
            yield {"seq": None, "ms": None, "text": f"[stick] 丢了 {r['dropped']} 行", "gap": True}
        for x in r.get("lines", []):
            yield x
        nxt = r.get("next", nxt)
        time.sleep(poll)


def crash(c: Client, decode: bool = False, elf: Optional[str] = None, delete: bool = False) -> dict:
    data = c.crash()
    if data is None:
        return {"ok": True, "present": False}
    info = c.info()
    d = out_dir() / "crash"
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"{info.get('id', 'stick')}-{time.strftime('%Y%m%d-%H%M%S')}.bin"
    p.write_bytes(data)
    res = {"ok": True, "present": True, "path": rel(p), "size": len(data), "summary": info.get("crash")}
    # 认出是哪个构建：先看 info.crash.build，再搜转储原文里的构建号，最后退回当前运行版本
    match = None
    summary = info.get("crash") or {}
    if elf:
        match = {"elf": elf, "build": summary.get("build")}
    elif summary.get("build") and builds.find(summary["build"]):
        match = builds.find(summary["build"])
        res["build_source"] = "info"
    else:
        for b in builds.all_builds():
            if b["build"].encode() in data:
                match = b
                res["build_source"] = "core"
                break
        if match is None:
            match = builds.find(info["fw"]["build"])
            if match:
                res["build_source"] = "running"
    res["build"] = match.get("build") if match else None
    if decode:
        if not match:
            raise StickError("no_elf", "归档里找不到对应的 ELF：用 --elf 指定", data=res)
        from .idfenv import run_eim

        elf_path = builds.abs_path(match["elf"])
        r = run_eim(f'esp-coredump info_corefile --core "{p}" --core-format raw "{elf_path}"', timeout=300)
        res["decode"] = r["output"]
        res["ok"] = "Traceback" not in r["output"] and "error:" not in r["output"].lower()
    if delete:
        c.crash_delete()
        res["deleted"] = True
    return res


def pair(port: Optional[str] = None) -> dict:
    from .client import new_key
    from .serial_link import SerialLink

    key = new_key().hex()
    with SerialLink(port) as s:
        txt = s.command(f"key {key}", timeout=5)
        if not txt.startswith("key"):
            raise StickError("serial_err", f"key 命令回复不对：{txt}")
        info = s.info()
        used = s.port
    dev_id = info.get("id")
    if not dev_id:
        raise StickError("bad_response", "info 里没有 id")
    devices.add(dev_id, key, info.get("ip") or None)
    return {"ok": True, "id": dev_id, "port": used, "mode": info.get("mode"), "version": info.get("version"),
            "build": info.get("build"), "ip": info.get("ip")}


def usb_flash(port: Optional[str] = None, do_pair: bool = True, build: bool = False) -> dict:
    from .idfenv import run_idf
    from .serial_link import find_port

    port = port or find_port()
    res = {"ok": False, "port": port}
    if build:
        res["build"] = builds.build("rescue")
    r = run_idf("firmware/rescue", ["-p", port, "flash"])
    res["log"] = r["log"]
    if not r["ok"]:
        raise StickError("flash_failed", f"烧录失败，日志：{r['log']}", data={"tail": r["tail"], "log": r["log"]})
    try:
        res["archive"] = builds.archive("rescue")
    except StickError:
        pass
    res["ok"] = True
    if do_pair:
        time.sleep(3.0)  # 等它开机
        last = None
        for _ in range(5):
            try:
                res["pair"] = pair(port)
                break
            except StickError as e:
                last = e
                time.sleep(2.0)
        else:
            raise StickError("pair_failed", f"烧好了但配对失败：{last}", data=res)
    return res


# ==== 连接 ====
def make_connect(device: Optional[str] = None, url: Optional[str] = None, key: Optional[str] = None) -> Connect:
    """按 -d / --url / --key 的语义造 connect。命令行、MCP 与 SDK 共用。
    没给的取环境变量 STICK_DEVICE / STICK_URL / STICK_KEY（空串当没给），所以每个入口都认同一套设置。"""
    from . import discover

    env = os.environ.get
    device = device or env("STICK_DEVICE") or None
    url = url or env("STICK_URL") or None
    key = key or env("STICK_KEY") or None

    k = bytes.fromhex(key) if key else None
    if url:
        if k is None and device:
            e = devices.get(device)
            k = bytes.fromhex(e["key"]) if e else None
        if k is None:   # 只给了地址：按记下的 IP 找；只配对过一台就用它（stick pair --wifi 之后不用再带 --key）
            host = url.split("://", 1)[-1].split("/", 1)[0]
            db = devices.load()["devices"]
            hit = [e for e in db.values() if e.get("last_ip") and e["last_ip"].split(":")[0] == host.split(":")[0]]
            if not hit and len(db) == 1:
                hit = list(db.values())
            k = bytes.fromhex(hit[0]["key"]) if hit else None
        return lambda: Client(url, k)
    dev_id, entry = devices.select(device)
    k = k or bytes.fromhex(entry["key"])

    def connect() -> Client:
        e = devices.get(dev_id) or entry
        u = discover.resolve(dev_id, e.get("last_ip"))
        devices.update_ip(dev_id, u.split("://", 1)[1])
        return Client(u, k)

    return connect


# ==== HID（第 8 节） ====
def _ok(r: dict) -> dict:
    r.setdefault("ok", True)
    return r


SIMPLE = ("identify", "reboot", "rollback", "confirm")


def simple(c: Client, method: str) -> dict:
    """不带参数的设备操作（POST /v1/identify、/v1/reboot、/v1/ota/rollback、/v1/ota/confirm），命令行与 MCP 共用。"""
    if method not in SIMPLE:
        raise StickError("bad_args", f"没有操作 {method!r}")
    return _ok(getattr(c, method)())


def hid_state(c: Client) -> dict:
    return _ok(c.hid())


def hid_arm(c: Client, seconds: int = 60) -> dict:
    if not 1 <= int(seconds) <= 600:
        raise StickError("bad_seconds", "解锁时长要是 1–600 秒的整数")
    return _ok(c.hid_arm(int(seconds)))


def hid_disarm(c: Client) -> dict:
    """急停（POST /v1/hid/disarm）：清队列、松开全部、上锁，并暂停应用来源（回复的 app_paused 说明）。"""
    return _ok(c.hid_disarm())


def hid_lock(c: Client) -> dict:
    """正常收尾上锁（POST /v1/hid/lock）：同租约到期，清网络来源、松开全部、上锁，不急停、不暂停应用来源
    （宏播放器照常响应 BOOT）。旧固件没有这个接口（404）时回落到 hid_disarm，结果带 fallback: "disarm"。"""
    try:
        return _ok(c.hid_lock())
    except StickError as e:
        if e.status == 404 or e.code == "not_found":
            r = hid_disarm(c)
            r["fallback"] = "disarm"
            return r
        raise


def held_names(held) -> list:
    """登记里的按住表 → 键名列表（hidshare.names_of）；旧格式（键名列表）原样。"""
    from . import hidshare

    if isinstance(held, list):
        return [str(x) for x in held]
    return hidshare.names_of(held)


def _held_dict(held) -> dict:
    """登记里的 held 规整成 {"keys":[用途码],"buttons":位}（旧格式的键名列表也认）。"""
    from . import hidshare

    if isinstance(held, dict):
        return {"keys": [int(k) for k in held.get("keys") or [] if isinstance(k, int)],
                "buttons": int(held.get("buttons") or 0) if isinstance(held.get("buttons"), int) else 0}
    keys, buttons = [], 0
    for n in held if isinstance(held, list) else []:
        n = str(n)
        if n.startswith("button:") and n[7:] in hidshare.BUTTONS:
            buttons |= hidshare.BUTTONS[n[7:]]
        elif n.upper() in hidshare.KEYS:
            keys.append(hidshare.KEYS[n.upper()])
    return {"keys": keys, "buttons": buttons}


def hid_holds(c: Client) -> dict:
    """共用租约里这台设备现在的持有者（stick.hidshare，docs/hid-share.md）：谁登记借用着网络来源、按着什么键。
    只读本机登记目录，不改设备；顺带带上设备此刻是否解锁、剩余秒数。
    每个持有者：holder、pid（一次性进程如命令行、MCP 的为 null，只按登记剩余过期）、mode（shared / exclusive）、
    held（同设备 GET /v1/hid 的 held：{"keys":[用途码],"buttons":位}）、held_names（键名）、left_s（登记剩余秒数）。"""
    from . import hidshare

    dev = _share_probe(c).device_id               # 与 SharedHid 同一个设备编号（登记目录名）
    holds = hidshare.list_holds(dev)
    st = c.hid()
    now = time.time()
    return {"ok": True, "device": dev, "dir": str(hidshare.holds_dir(dev)), "armed": bool(st.get("armed")),
            "armed_left_s": st.get("armed_left_s"),
            "holds": [{"holder": h.get("holder"), "pid": h.get("pid"), "mode": h.get("mode") or "shared",
                       "held": _held_dict(h.get("held")), "held_names": held_names(h.get("held")),
                       "left_s": max(0, int(float(h.get("until") or 0) - now))} for h in holds]}


# ---- 共用租约：命令行与 MCP 自己的 HID 命令（docs/hid-share.md） ----
# 命令行（stick）与 MCP（stick-mcp）各是一个持有者，token 固定：一次性的进程（或一次工具调用）接上上次的登记与按住表。
# pid=None：进程不常驻，登记只按 until 过期；keepalive=False：不起后台续期（租约由 hid-arm 的秒数定）。
SHARE_HOLDERS = {"cli": ("stick-cli", "cli"), "mcp": ("stick-mcp", "mcp")}


@contextlib.contextmanager
def _share_errors():
    """hidshare 的 HidShareError → StickError（命令行与 MCP 只认 StickError；code、message、data 原样）。
    busy（有程序独占）另带 next：MCP 的 busy 默认提示说的是 TF 卡播放，这里不对。"""
    from . import hidshare

    try:
        yield
    except hidshare.HidShareError as e:
        data = dict(e.data)
        if e.code == "busy":
            data.setdefault("next", "看谁在用：stick hid-holds / stick_hid_holds；等独占的程序归还后再借用")
        raise StickError(e.code, e.message, e.status, data) from e


def share_for(c: Client, who: str):
    """命令行（who="cli"，持有者 stick-cli）或 MCP（who="mcp"，持有者 stick-mcp）在共用租约里的持有者。
    最后一个归还时上锁走 hid_lock（旧固件回落到 disarm、结果带 fallback）。"""
    from . import hidshare

    if who not in SHARE_HOLDERS:
        raise StickError("bad_args", f"who 只认 {' '.join(SHARE_HOLDERS)}")
    holder, token = SHARE_HOLDERS[who]
    return hidshare.SharedHid(holder, c, token=token, pid=None, keepalive=False, lock_fn=lambda: hid_lock(c))


def _share_probe(c: Client):
    """只用来读设备编号、登记目录与别的持有者的 SharedHid（不 acquire、不写登记）。"""
    return share_for(c, "cli")


def _uniq(names) -> list:
    return list(dict.fromkeys(n for n in names if n))


def hid_arm_shared(c: Client, seconds: int, who: str) -> dict:
    """命令行 hid-arm / MCP stick_hid_arm：借用（acquire）——登记自己，设备租约剩余不到 seconds 才 arm，
    且取 max(seconds, 剩余)：只延长、不缩短别的程序的租约。原始的「剩余改为新值」是 hid_arm（自检、演练在用）。
    结果：armed_left_s（之后再查的 GET /v1/hid）、arm_sent（这次有没有真的发 arm）、holders（登记里的持有者名，含自己）。"""
    if isinstance(seconds, bool) or not 1 <= int(seconds) <= 600:
        raise StickError("bad_seconds", "解锁时长要是 1–600 秒的整数")
    h = share_for(c, who)
    with _share_errors():
        r = h.acquire(int(seconds))
        holders = _uniq(x.get("holder") for x in h.holders())
    st = c.hid()
    out = {"ok": True, "armed": bool(st.get("armed")), "armed_left_s": st.get("armed_left_s"),
           "arm_sent": bool(r.get("armed")), "holder": h.holder, "holders": holders}
    if r.get("reaped"):
        out["reaped"] = _uniq(r["reaped"])
    return out


def _share_note(c: Client, who: str, actions: Optional[list] = None, timeline: Optional[bytes] = None) -> None:
    """发出去之后记进自己的登记：接上上次的登记（attach）；接不上而设备正解锁着，就按设备租约剩余借用
    （秒数不超过剩余，不会 arm），再记按住表。设备已上锁就不记（这时也按不住键）。"""
    h = share_for(c, who)
    with _share_errors():
        if not h.attach():
            if actions is None and timeline is not None:
                return                               # 只是松开（RELEASE_ALL）又没登记：没什么要记的
            left = _lease_left(c.hid())
            if left is None:
                return
            # 少算一秒：两次查询之间剩余可能跳一秒，免得 acquire 觉得不够又去 arm
            h.acquire(max(1, min(600, int(left) - 1)))
        h.note(actions=actions, timeline=timeline)


def hid_send_shared(c: Client, actions, who: str, wait: bool = False, tag: Optional[str] = None,
                    extended: bool = False) -> dict:
    """命令行 hid-send / MCP stick_hid_send：照旧经 hid_send 发（校验、wait、警告都不变），发成功后把按下 / 松开
    记进自己的登记（stick hid-holds 看得到；之后 hid-lock 归还时别人还在用就只松开这些键）。
    记登记出错不影响发键结果，只在结果里带 share_error。"""
    acts = parse_actions(actions)
    r = hid_send(c, acts, wait=wait, tag=tag, extended=extended)
    try:
        _share_note(c, who, actions=acts)
    except StickError as e:
        r["share_error"] = f"{e.code}: {e.message}" if e.message else e.code
    return r


def hid_lock_shared(c: Client, who: str, force: bool = False) -> dict:
    """命令行 hid-lock / MCP stick_hid_lock：归还（release）。
    还有别的持有者登记在用（且不 force）：只松开自己登记里按住的键（别人也按着的不松），不上锁，
    结果 {"ok":true,"locked":false,"others":[持有者名],"released":[键名]}。
    只剩自己，或 force：照旧 hid_lock 上锁，结果同 hid_lock（含 fallback、app_paused），另带 locked:true；
    force 时还有别人的话带 others 与 forced:true（它们按着的键也被松开了）。"""
    h = share_for(c, who)
    with _share_errors():
        r = h.release(force=force)
    others = _uniq(r.get("others") or [])
    if r.get("locked"):
        out = dict(r.get("lock") or {})
        out.setdefault("ok", True)
        out["locked"] = True
        if others:
            out.update(others=others, forced=True)
        return out
    out = {"ok": True, "locked": False, "others": others, "released": held_names(r.get("released"))}
    if r.get("release_error"):
        out["release_error"] = r["release_error"]
    return out


def hid_release_all_shared(c: Client, who: str, tag: Optional[str] = None) -> dict:
    """命令行 hid-release / MCP stick_hid_release：照旧发 RELEASE_ALL（全局：松开所有来源按着的键）。
    还有别的持有者登记在用时结果带 others 与 warning（它们按着的键也会被松开，它们续期时会发现）；
    自己登记里的按住表随之清空。"""
    from . import hidtl

    with _share_errors():
        others = _uniq(x.get("holder") for x in share_for(c, who).holders(others_only=True))
    r = hid_release_all(c, tag=tag)
    try:
        _share_note(c, who, timeline=hidtl.encode([hidtl.Rec(0, hidtl.OP_RELEASE_ALL)]))
    except StickError:
        pass                                         # 只是清自己的按住表，失败不影响结果
    if others:
        r["others"] = others
        r["warning"] = (f"还有 {'、'.join(others)} 在用：RELEASE_ALL 是全局的，它们按着的键也松开了。"
                        "只松开自己按的键用 hid-lock / stick_hid_lock（别人在用时不上锁）")
    return r


def parse_actions(actions) -> list:
    """接受动作列表、单个动作、{"actions":[..]}，或它们的 JSON 文本。"""
    if isinstance(actions, (str, bytes)):
        try:
            actions = json.loads(actions)
        except ValueError as e:
            raise StickError("bad_action", f"动作不是合法 JSON：{e}") from e
    if isinstance(actions, dict):
        actions = actions["actions"] if "actions" in actions else [actions]
    if not isinstance(actions, list) or not actions or not all(isinstance(a, dict) for a in actions):
        raise StickError("bad_action", "动作要是非空的对象列表")
    return actions


def hid_counts(st0: Optional[dict], st: Optional[dict]) -> dict:
    """两次 GET /v1/hid 之间设备执行与丢弃了多少项（新固件的累计计数 executed / dropped 之差；队列项，wait 也算一项，
    其间别的来源执行的也算进去）。st 的 last_drop 变了就带上。旧固件没有这些字段时返回 {}。"""
    if not isinstance(st0, dict) or not isinstance(st, dict):
        return {}
    out: dict = {}
    for k in ("executed", "dropped"):
        a, b = st0.get(k), st.get(k)
        if isinstance(a, int) and isinstance(b, int) and not isinstance(a, bool) and not isinstance(b, bool):
            out[k] = max(0, b - a)
    if out and st.get("last_drop") and st.get("last_drop") != st0.get("last_drop"):
        out["last_drop"] = st["last_drop"]
    return out


def counts_text(n: dict) -> str:
    """hid_counts 的结果 → 「（这批已执行 x 项、丢弃 y 项）」；没有计数返回空串。"""
    if "executed" not in n and "dropped" not in n:
        return ""
    parts = []
    if "executed" in n:
        parts.append(f"已执行 {n['executed']} 项")
    if "dropped" in n:
        parts.append(f"丢弃 {n['dropped']} 项")
    return "（这批" + "、".join(parts) + "；wait 也算一项）"


def _lease_left(st: Optional[dict]) -> Optional[float]:
    """GET /v1/hid 的租约剩余秒数；没解锁或读不到返回 None。"""
    if not isinstance(st, dict) or not st.get("armed"):
        return None
    try:
        return float(st.get("armed_left_s"))
    except (TypeError, ValueError):
        return None


def hid_send(c: Client, actions, wait: bool = False, tag: Optional[str] = None, extended: bool = False) -> dict:
    """发 JSON 动作（POST /v1/hid）。键名默认只认标准 87 键（hidtl.KEYS_87）；extended=True 放开 F13–F24、NUMLOCK
    （自检与演练用）。wait 时由主机等（设备不再替主机等）：按 hidtl.from_actions 估规划时长，
    睡到结束再查 done_seq；规划结束后 10 秒还没执行完回 done:false。期间急停抛 hid_stopped，租约到期抛 hid_lease_expired
    （新固件时 data 带这批的 executed / dropped）。wait=False 时规划时长超过租约剩余就在结果里带 warning。"""
    from . import hidtl

    acts = parse_actions(actions)
    if tag is not None:
        check_tag(tag)
    try:
        planned = hidtl.duration_ms(hidtl.from_actions(acts, keyset="full" if extended else "87"))
    except ValueError as e:
        raise StickError("bad_action", str(e)) from e
    try:
        st0 = c.hid()
    except StickError:
        if wait:
            raise
        st0 = None
    if not wait:
        r = _ok(c.hid_send(acts, tag=tag))
        left = _lease_left(st0)
        if left is not None and planned / 1000 > left:
            r["planned_ms"] = planned
            r["warning"] = (f"规划 {planned / 1000:.1f} 秒，租约只剩 {left:.0f} 秒：到期时设备会清掉没执行的部分并上锁。"
                            f"先续租约（stick hid-arm {min(600, math.ceil(planned / 1000) + 15)} / stick_hid_arm "
                            f"seconds={min(600, math.ceil(planned / 1000) + 15)}），或改用时间线下发（hid-play / "
                            "stick_hid_play，等待期间会自己续期）")
        return r
    stopped0 = st0.get("stopped")
    t0 = time.monotonic()
    r = _ok(c.hid_send(acts, tag=tag))
    try:
        st = hid_wait(c, r.get("seq"), t0 + planned / 1000, stopped0, base=st0)
        r["done"] = True
        r.update(hid_counts(st0, st))
    except StickError as e:
        if e.code != "timeout":
            raise
        r["done"] = False
    r.update(planned_ms=planned, elapsed_ms=int((time.monotonic() - t0) * 1000))
    return r


def hid_release_all(c: Client, tag: Optional[str] = None) -> dict:
    """发一条 RELEASE_ALL 时间线记录：松开所有键、鼠标键与多媒体键（键盘、鼠标、Consumer 各 1 帧），不上锁。
    走网络来源，要先解锁（没解锁 hid_locked），排在队列已有项之后执行；要立即停下并清队列用 hid_disarm。"""
    from . import hidtl

    try:
        r = c.hid_timeline(hidtl.encode([hidtl.Rec(0, hidtl.OP_RELEASE_ALL)]), tag=tag)
    except StickError as e:
        if e.status == 404 or e.code == "not_found" or (
                e.code == "bad_action" and "op" in e.message and "认不出" in e.message):
            raise StickError("unsupported", "固件不支持 RELEASE_ALL，先 stick deploy", e.status) from e
        raise
    return _ok(r)


USB_MODE_NOTES = {
    "hid": "重启后作为 HID 设备，USB 串口消失",
    "serial": "重启后保留 USB 串口，HID 不枚举（mounted 恒为 false）",
    "xinput": "重启后只当 XInput 手柄（VID 045E PID 028E，与 Xbox 360 有线手柄兼容），没有键盘鼠标；"
              "手柄用 stick pad 发，切回用 stick usb hid",
}


def usb_mode(c: Client, mode: str) -> dict:
    if mode not in USB_MODE_NOTES:
        raise StickError("bad_mode", "USB 模式只认 hid / serial / xinput")
    r = _ok(c.usb(mode))
    r.update(mode=mode, reboot=True)
    r["note"] = USB_MODE_NOTES[mode]
    return r


HID_CHECK_SETTLE_MAX = 10.0


def hid_check(c: Client, settle: float = 0.8, arm_seconds: int = 30) -> dict:
    """Windows：Raw Input 只收本设备的输入，自己解锁 arm_seconds 秒，发 F13–F24 各一次与 move ±40，逐项核对。
    结束时正常上锁（hid_lock：松开全部、上锁，不急停、不暂停设备上应用的 HID）；旧固件没有 lock 时回落到急停，
    结果带 fallback 与 app_paused。settle（0–10 秒）在发键之前就查。"""
    from . import rawinput

    if isinstance(settle, bool) or not isinstance(settle, (int, float)) or not 0 <= settle <= HID_CHECK_SETTLE_MAX:
        raise StickError("bad_args", f"settle 要是 0–{HID_CHECK_SETTLE_MAX:g} 秒，现在是 {settle!r}（什么也没发）")
    rawinput.require_windows()
    st = c.hid()
    if st.get("usb") != "hid" or not st.get("mounted"):
        raise StickError("not_mounted", "设备没有作为 HID 枚举：确认 USB 已插、USB 模式是 hid"
                                        "（stick usb hid / stick_usb mode=hid）", data={"hid": st})
    actions = rawinput.test_actions()
    lock = None
    with rawinput.Listener() as lis:
        c.hid_arm(arm_seconds)
        try:
            sent = hid_send(c, actions, wait=True, extended=True)   # 主机端等执行完；F13–F24 只在自检里用
            time.sleep(settle)
        finally:
            try:
                lock = hid_lock(c)
            except StickError:
                pass
    events = lis.snapshot()
    res = rawinput.analyze(events)
    res.update(send=sent, devices=sorted(lis.devices), other_input=lis.other, locked=lock is not None)
    if lock and lock.get("fallback"):
        res["fallback"] = lock["fallback"]
    if lock and "app_paused" in lock:
        res["app_paused"] = bool(lock["app_paused"])
    if not events:
        raise StickError("no_input", f"没收到 {rawinput.DEVICE_TAG} 的输入：确认设备插在这台电脑上", data=res)
    if not res["ok"]:
        res["error"] = "mismatch"
        res["message"] = "收到的输入与发出的动作对不上"
    return res


# ==== 等执行完与租约续期（第 8 节第二版） ====
DONE_POLL_S = 0.05    # 过了规划结束时刻还没执行完，每隔这么久查一次
WAIT_GRACE_S = 10.0   # 规划结束后再等这么久还没完成算超时
LEASE_MIN_S = 15      # 租约剩余少于这个（或少于剩余规划时长）就续
LEASE_FLOOR_S = 30    # 续到 max(这个, 剩余规划 + LEASE_MIN_S) 秒，不超过 600
LEASE_GAIN_S = 10     # 续了也多不出这么久就不续（剩余规划超过 600 秒时免得每次查都续）
LEASE_POLL_S = 5.0    # 要续期时，等待期间至少每隔这么久查一次


def hid_poll(c: Client, stopped0, deadline: float, what: str = "", data: Optional[dict] = None,
             base: Optional[dict] = None) -> dict:
    """查 GET /v1/hid：stopped 变了抛 hid_lease_expired（why lease）或 hid_stopped；过了 deadline 抛 timeout。
    base 是开始前查到的 GET /v1/hid：新固件有 executed / dropped 计数时，报错的 data 与 message 带上这批执行与丢弃了
    多少项（hid_counts）；旧固件没有就不写。hid_play、hid_wait 与软件层的执行器共用。"""
    st = c.hid()
    extra = {"hid": st, **(data or {})}
    if st.get("stopped") != stopped0:
        why = (st.get("stopped") or {}).get("why", "?")
        n = hid_counts(base, st)
        extra.update(n)
        cnt = counts_text(n)
        if why == "lease":
            raise StickError("hid_lease_expired", f"HID 解锁租约到期，设备已清队列、松开全部并上锁{what}{cnt}", data=extra)
        if why == "idle":   # 按着键太久没有新动作，设备按租约到期处理（12-02 固件）
            raise StickError("hid_lease_expired", f"按着键太久没有新动作，设备按租约到期处理：已清队列、松开全部并上锁"
                                                  f"{what}{cnt}", data=extra)
        raise StickError("hid_stopped", f"HID 被急停（{why}）{what}{cnt}", data=extra)
    if time.monotonic() > deadline:
        raise StickError("timeout", f"等 HID 执行超时{what}", data=extra)
    return st


def hid_wait(c: Client, seq: int, end: float, stopped0=None, deadline: Optional[float] = None,
             on_poll: Optional[Callable[[dict], None]] = None, poll_every: Optional[float] = None,
             what: str = "", data: Optional[dict] = None, base: Optional[dict] = None) -> dict:
    """等批次 seq 执行完：睡到规划结束时刻 end（time.monotonic() 刻度）再查 GET /v1/hid，done_seq ≥ seq 即完成，
    返回最后查到的状态；没完成每 DONE_POLL_S 再查。stopped0 是发之前查到的 stopped：变了就抛
    hid_lease_expired（why 为 lease）或 hid_stopped；过了 deadline（默认 end + 10 秒）抛 timeout。
    注意 done_seq 是「执行完或已丢弃」：被清队列时它照样前进，所以先看 stopped（这里会抛错）。base 见 hid_poll。
    poll_every 给了就在睡的期间也每隔这么久查一次；每次查完调 on_poll(st)（续期用）。"""
    if deadline is None:
        deadline = end + WAIT_GRACE_S
    while True:
        left = end - time.monotonic()
        if left > 0.03:
            time.sleep(min(left - 0.02, poll_every) if poll_every else left - 0.02)
        st = hid_poll(c, stopped0, deadline, what, data, base=base)
        if on_poll:
            on_poll(st)
        if seq is not None and int(st.get("done_seq") or 0) >= seq:
            return st
        if end - time.monotonic() <= 0.03:
            time.sleep(DONE_POLL_S)


class Lease:
    """执行期间的租约续期（hid_play 与软件层的执行器共用）：开始时设备已解锁才续
    （没解锁不替用户解锁，原样让设备回 hid_locked）。"""

    def __init__(self, c: Client, st: dict, on: bool = True):
        self.c = c
        self.on = on and bool(st.get("armed"))
        self.renewals = 0

    def feed(self, st: dict, left_s: float) -> None:
        """st 是刚查到的 GET /v1/hid，left_s 是离规划结束还有几秒。"""
        if not self.on or not st.get("armed"):
            return
        have = float(st.get("armed_left_s") or 0)
        left_s = max(0.0, left_s)
        want = int(min(600, max(LEASE_FLOOR_S, math.ceil(left_s + LEASE_MIN_S))))
        if (have < LEASE_MIN_S or have < left_s) and want - have >= LEASE_GAIN_S:
            self.c.hid_arm(want)
            self.renewals += 1


# ==== HID 时间线（第 8 节「时间线」）：分批下发、续传 ====
OLD_QUEUE_MAX = 512   # 旧固件的 GET /v1/hid 没有 queue_max
MIN_BATCH = 64        # 剩余空间小于这个（且不够整批）就先等，免得碎成很多小批


def batch_len(recs: list, k: int, n: int) -> int:
    """从第 k 条起最多发 n 条时，这一批实际发几条：不让一批停在 ABS_X 上（ABS_X 与随后的 MOVETO 是一对，
    拆在两批之间光标会在批间停在半路）。hid_play 与软件层的执行器共用。"""
    from . import hidtl

    # 手柄的 PAD_STICK_X 与随后的 PAD_STICK 也是一对（拆开会让摇杆在批间只动了 Y）
    if k + n < len(recs) and n > 1 and recs[k + n - 1].op in (hidtl.OP_ABS_X, hidtl.OP_PAD_STICK_X):
        return n - 1
    # 手柄片段：PAD_SEG 与它后面的 PAD_DATA 是一组，设备整组校验，不能拆在两批
    if k + n < len(recs) and n > 1 and recs[k + n].op == hidtl.OP_PAD_DATA:
        j = k + n - 1
        while j > k and recs[j].op == hidtl.OP_PAD_DATA:
            j -= 1
        if recs[j].op == hidtl.OP_PAD_SEG and j > k:
            return j - k
    return n


def _quiet_lock(c: Client) -> Optional[dict]:
    try:
        return hid_lock(c)
    except StickError:
        return None


def hid_play(c: Client, recs_or_bytes, wait: bool = True, chunk: Optional[int] = None,
             poll: float = 0.2, tag: Optional[str] = None, renew: bool = True, extended: bool = False,
             lock_after: bool = False) -> dict:
    """下发时间线：按设备 queue_max 与队列剩余空间分批，批间轮询 GET /v1/hid 续传；
    wait 时睡到规划结束再查到 done_seq ≥ 最后一批的 seq（hid_wait）。期间急停抛 hid_stopped，租约到期抛 hid_lease_expired
    （新固件时 data 带这批的 executed / dropped）。
    不替用户解锁；开始时已解锁（且 renew）就在下发与等待期间自己续期：剩余不到 15 秒或不到剩余规划时长时
    续到 max(30, 剩余规划 + 15) 秒（≤ 600），返回 renewals 次数；播完不改回原来的租约（仍是解锁状态）。
    renew=False 不续：租约到期设备清掉没执行的部分并上锁。wait=False 入队就返回，之后不再续。
    lock_after=True（要和 wait 一起用）播完上锁（hid_lock，不急停），出错也上锁；结果带 locked。
    键默认只认标准 87 键（hidtl.keys87_error，有别的键报 bad_action、什么也不发）；extended=True 放开 F13–F24、NUMLOCK
    （自检与演练用）。"""
    if lock_after and not wait:
        raise StickError("bad_args", "lock_after 要和 wait 一起用（不等执行完就上锁会清掉还没执行的部分）")
    sent: dict = {}
    try:
        r = _hid_play(c, recs_or_bytes, wait, chunk, poll, tag, renew, extended, sent)
    except StickError:
        if lock_after and sent:   # 已经发出去了才收尾；没发（校验不过、没解锁）不动设备
            _quiet_lock(c)
        raise
    if lock_after:
        lk = _quiet_lock(c)
        r["locked"] = lk is not None
        if lk and lk.get("fallback"):
            r["lock_fallback"] = lk["fallback"]
            if "app_paused" in lk:
                r["app_paused"] = bool(lk["app_paused"])
    return r


def _hid_play(c: Client, recs_or_bytes, wait: bool, chunk: Optional[int], poll: float, tag: Optional[str],
              renew: bool, extended: bool, sent: dict) -> dict:
    from . import hidtl

    if isinstance(recs_or_bytes, (bytes, bytearray)):
        try:
            recs = hidtl.decode(bytes(recs_or_bytes))
        except ValueError as e:
            raise StickError("bad_action", str(e)) from e
    else:
        recs = list(recs_or_bytes)
    try:
        data = hidtl.encode(recs)
    except ValueError as e:
        raise StickError("bad_action", str(e)) from e
    if not extended:
        why = hidtl.keys87_error(recs)
        if why:
            raise StickError("bad_action", why)
    total = len(recs)
    if not total:
        raise StickError("bad_args", "时间线是空的")
    if tag is not None:
        check_tag(tag)
    planned = hidtl.duration_ms(recs)
    t0 = time.monotonic()
    deadline = t0 + planned / 1000 + WAIT_GRACE_S
    st = c.hid()
    st0 = st
    stopped0 = st.get("stopped")
    lease = Lease(c, st, renew)
    t_first: Optional[float] = None

    def left_s() -> float:   # 离规划结束还有几秒（第一批入队前按整段算）
        return (t_first or time.monotonic()) + planned / 1000 - time.monotonic()

    lease.feed(st, left_s())
    qmax = int(st.get("queue_max") or OLD_QUEUE_MAX)
    limit = max(1, min(qmax, hidtl.MAX_RECORDS, chunk or qmax))
    queue = int(st.get("queue") or 0)
    i = batches = 0
    seq = None
    while i < total:
        want = min(limit, total - i)
        n = min(want, qmax - queue)
        if n < min(want, MIN_BATCH):
            time.sleep(poll)
            st = hid_poll(c, stopped0, deadline, f"，已下发 {i}/{total} 条记录", {"sent_records": i}, base=st0)
            lease.feed(st, left_s())
            queue = int(st.get("queue") or 0)
            continue
        n = batch_len(recs, i, n)
        if t_first is None:
            t_first = time.monotonic()
        try:
            r = c.hid_timeline(data[i * hidtl.REC_SIZE:(i + n) * hidtl.REC_SIZE], tag=tag)
        except StickError as e:
            # 旧固件没有这个路由：404；它回 404 时可能不读请求体就断开，没有 queue_max 时连接断了也算
            if e.status == 404 or e.code == "not_found" or (
                    e.code == "unreachable" and not batches and "queue_max" not in st0):
                raise StickError("unsupported", "固件不支持时间线，先 stick deploy", e.status) from e
            if e.code == "queue_full":   # 别处也在发：等空间
                queue = qmax
                continue
            raise
        seq = r.get("seq")
        sent["any"] = True
        batches += 1
        i += n
        queue += n
    done = False
    counts: dict = {}
    if wait:
        # 设备从第一批入队起执行：睡到规划的结束时刻再查，不在执行期间反复占设备的 HTTP 任务（要续期时才中途查）
        end = t_first + planned / 1000
        st_end = hid_wait(c, seq, end, stopped0, deadline, on_poll=lambda s: lease.feed(s, end - time.monotonic()),
                          poll_every=LEASE_POLL_S if lease.on else None,
                          what=f"，已下发 {total}/{total} 条记录", data={"sent_records": total}, base=st0)
        done = True
        counts = hid_counts(st0, st_end)
    return {"ok": True, "records": total, "batches": batches, "planned_ms": planned,
            "elapsed_ms": int((time.monotonic() - t0) * 1000), "seq": seq, "done": done,
            "renewals": lease.renewals, "renew": bool(renew), **counts}


def hid_play_file(c: Client, path: str, wait: bool = True, tag: Optional[str] = None,
                  extended: bool = False, renew: bool = True, lock_after: bool = False) -> dict:
    """读本地二进制时间线文件再 hid_play（相对路径先按当前目录，找不到再按仓库根）。"""
    try:
        data = _local_path(path).read_bytes()
    except OSError as e:
        raise StickError("bad_args", f"读不了时间线文件 {path}：{e}") from e
    r = hid_play(c, data, wait=wait, tag=tag, extended=extended, renew=renew, lock_after=lock_after)
    r["file"] = str(path)
    return r


def hid_play_json(c: Client, records=None, actions=None, wait: bool = True, tag: Optional[str] = None,
                  extended: bool = False, renew: bool = True, lock_after: bool = False) -> dict:
    """不经文件下发时间线（MCP 用）：records 是记录对象列表 [{"dt","op","a","b","c"}]（op 写名字如 key_down，
    同 hidtl.Rec.to_dict），或 actions 是 JSON 动作列表（同 hid_send，经 hidtl.from_actions 按 8 ms 帧排好）。二选一。"""
    from . import hidtl

    if (records is None) == (actions is None):
        raise StickError("bad_args", "records 与 actions 给一个")
    try:
        if records is not None:
            if not isinstance(records, list) or not records:
                raise ValueError("records 要是非空数组")
            recs = [hidtl.rec_from_dict(d, i) for i, d in enumerate(records)]
        else:
            recs = hidtl.from_actions(parse_actions(actions), keyset="full" if extended else "87")
    except ValueError as e:
        raise StickError("bad_action", str(e)) from e
    return hid_play(c, recs, wait=wait, tag=tag, extended=extended, renew=renew, lock_after=lock_after)


# ==== 应用（第 9 节） ====
APP_ID = re.compile(r"[a-z0-9_-]{1,24}")
PATH_MAX = 96
TRY_ID = "_try"
FILE_MAX = 2 * 1024 * 1024


def check_path(path: str) -> str:
    """存储区路径：以 / 开头，不许 ..、//、反斜杠，最长 96 字节。"""
    if (not path.startswith("/") or ".." in path.split("/") or "//" in path or "\\" in path
            or len(path.encode("utf-8")) > PATH_MAX):
        raise StickError("bad_path", f"路径不合规（要以 / 开头、不含 .. // 反斜杠、≤ {PATH_MAX} 字节）：{path}")
    return path


def check_app_id(app_id: str, allow_tmp: bool = False) -> str:
    if not isinstance(app_id, str) or not APP_ID.fullmatch(app_id) or (app_id.startswith("_") and not allow_tmp):
        raise StickError("bad_id", f"应用编号要是 [a-z0-9_-]{{1,24}}，_ 开头留给主机临时用：{app_id!r}")
    return app_id


def apps_list(c: Client) -> dict:
    return _ok(c.apps())


def _marks(c: Client) -> tuple[Optional[int], Optional[int]]:
    try:
        lg = c.logs(max_lines=1).get("next")
    except StickError:
        lg = None
    try:
        ev = c.app_events_mark()
    except StickError:
        ev = None
    return lg, ev


def _collect(c: Client, marks: tuple[Optional[int], Optional[int]], app_id: str, limit: int = 200) -> dict:
    lg, ev = marks
    lines: list[str] = []
    events: list = []
    try:
        lines = [x["text"] for x in c.logs(since=lg, max_lines=500).get("lines", [])][-limit:]
    except StickError:
        pass
    try:
        events = [{"seq": e.get("seq"), "ms": e.get("ms"), "data": e.get("data")}
                  for e in c.app_events(since=ev, max_n=64).get("events", []) if e.get("app") == app_id]
    except StickError:
        pass
    tag = re.compile(r"^E \(\d+\) app:" + re.escape(app_id) + r":")
    return {"logs": lines, "events": events, "errors": [t for t in lines if tag.match(t)]}


SNAP_MIN_S = 1.5   # 启动应用后最早什么时候截图
SNAP_MON_WAIT_S = 3.0   # 上一个应用的监视页还在收起时，最多再等这么久
SNAP_ANIM_S = 0.4       # 监视页收起后再等这么久（切换动画）


def _wait_monitor_gone(c: Client) -> None:
    """截屏前：上一个应用（如宏播放器）的监视页还在收起（visible 而没人设状态）就等它收完，最多 SNAP_MON_WAIT_S 秒；
    新应用自己设了状态（owner 不空）不等。网络来源解锁时监视页一直显示「实时控制」，不等。"""
    try:
        if c.hid().get("armed"):
            return
    except StickError:
        return
    end = time.monotonic() + SNAP_MON_WAIT_S
    waited = False
    while time.monotonic() < end:
        try:
            m = c.monitor()
        except StickError:
            return
        if not m.get("visible") or m.get("owner"):
            break
        waited = True
        time.sleep(0.2)
    if waited:
        time.sleep(SNAP_ANIM_S)


def _run_app(c: Client, app_id: str, settle: float, snap_path=None) -> dict:
    """启动 → 等 settle 秒 → 带回启动结果、新日志、本应用事件、当前状态、可选截屏。"""
    marks = _marks(c)
    r = c.app_start(app_id)
    t_start = time.monotonic()
    if settle:
        time.sleep(settle)
    res = {"ok": bool(r.get("ok")), "id": app_id, "start": r}
    if not r.get("ok"):
        res["error"] = r.get("error", "app_error")
        res["message"] = r.get("message", "")
    res.update(_collect(c, marks, app_id))
    try:
        st = c.apps()
        mine = st.get("running") == app_id
        res["state"] = st.get("state") if mine else "stopped"
        if mine and st.get("state") == "error":
            res.update(ok=False, error="app_error", message=st.get("error") or res.get("message", ""))
    except StickError:
        pass
    if snap_path:
        # 刚启动时上一个界面（如宏播放器的状态页）可能还没换掉：截图前至少等启动后 SNAP_MIN_S 秒
        rest = SNAP_MIN_S - (time.monotonic() - t_start)
        if rest > 0:
            time.sleep(rest)
        _wait_monitor_gone(c)
        res["snap"] = snap(c, None if snap_path is True else str(snap_path))["path"]
    return res


def _local_path(p: str) -> Path:
    q = Path(p)
    if not q.is_absolute() and not q.exists() and (ROOT / q).exists():
        q = ROOT / q
    return q


def _local_files(d: Path) -> list[str]:
    out = []
    for f in sorted(d.rglob("*")):
        parts = f.relative_to(d).parts
        if any(x.startswith(".") or x == "__pycache__" for x in parts):
            continue
        if f.is_file():
            out.append("/".join(parts))
    return out


def _remote_tree(c: Client, base: str) -> tuple[list[str], list[str]]:
    """远端 base 下的文件与目录（相对 base）；目录不存在返回空。"""
    files: list[str] = []
    dirs: list[str] = []

    def walk(rel_dir: str) -> None:
        path = base + ("/" + rel_dir if rel_dir else "")
        try:
            r = c.fs_list(path)
        except StickError as e:
            if e.code == "not_found" or e.status == 404:
                return
            raise
        for e in r.get("entries", []):
            rp = f"{rel_dir}/{e['name']}" if rel_dir else e["name"]
            if e.get("dir"):
                dirs.append(rp)
                walk(rp)
            else:
                files.append(rp)

    walk("")
    return files, dirs


def read_manifest(d: Path, allow_tmp: bool = False) -> dict:
    mf = d / "manifest.json"
    if not mf.is_file():
        raise StickError("bad_manifest", f"{rel(d)} 下没有 manifest.json")
    try:
        m = json.loads(mf.read_text(encoding="utf-8"))
    except ValueError as e:
        raise StickError("bad_manifest", f"manifest.json 不是合法 JSON：{e}") from e
    if not isinstance(m, dict):
        raise StickError("bad_manifest", "manifest.json 要是对象")
    app_id = m.get("id")
    try:
        check_app_id(app_id, allow_tmp)
    except StickError as e:
        raise StickError("bad_manifest", e.message) from e
    if app_id != d.name:
        raise StickError("bad_manifest", f"清单 id {app_id!r} 与目录名 {d.name!r} 不一致")
    main = m.get("main", "main.lua")
    if not (d / main).is_file():
        raise StickError("bad_manifest", f"入口文件 {main} 不在 {rel(d)}")
    perms = m.get("perms", [])
    if not isinstance(perms, list) or any(p != "hid" for p in perms):
        raise StickError("bad_manifest", "perms 目前只认 \"hid\"")
    return m


def push(c: Client, app_dir: str, start: bool = True, settle: float = 1.0, snap_path=None,
         allow_tmp: bool = False) -> dict:
    """本地应用目录 → /apps/<id>/：校验清单 → 逐个上传 → 删掉本地已没有的 → 启动 → 带回结果。"""
    _check_settle("settle", settle)
    d = _local_path(app_dir)
    if not d.is_dir():
        raise StickError("not_found", f"没有这个目录：{app_dir}")
    m = read_manifest(d, allow_tmp)
    app_id = m["id"]
    base = f"/apps/{app_id}"
    files = _local_files(d)
    for f in files:
        check_path(f"{base}/{f}")
        if (d / f).stat().st_size > FILE_MAX:
            raise StickError("too_large", f"{f} 超过 2 MB")
    # 清单最后传：中途失败时设备上不会出现新清单配旧文件
    order = [f for f in files if f != "manifest.json"] + ["manifest.json"]
    total = 0
    for f in order:
        c.fs_put(f"{base}/{f}", d / f)
        total += (d / f).stat().st_size
    r_files, r_dirs = _remote_tree(c, base)
    local_dirs = {"/".join(f.split("/")[:i]) for f in files for i in range(1, f.count("/") + 1)}
    deleted = []
    for rd in sorted(r_dirs, key=len):
        if rd not in local_dirs and not any(rd.startswith(x + "/") for x in deleted):
            c.fs_delete(f"{base}/{rd}", recursive=True)
            deleted.append(rd)
    for rf in r_files:
        if rf not in files and not any(rf.startswith(x + "/") for x in deleted):
            c.fs_delete(f"{base}/{rf}")
            deleted.append(rf)
    res = {"ok": True, "id": app_id, "uploaded": order, "bytes": total, "deleted": deleted}
    if start:
        run = _run_app(c, app_id, settle, snap_path)
        res.update({k: v for k, v in run.items() if k != "id"})
    elif snap_path:
        res["snap"] = snap(c, None if snap_path is True else str(snap_path))["path"]
    return res


def _no_app(e: StickError, app_id: str) -> StickError:
    """设备的 no_app（message 只有编号）→ 完整的一句话。"""
    return StickError("no_app", f"设备上没有应用 {app_id}：看已装的应用用 stick apps（MCP stick_apps），"
                                f"装新应用用 stick push <目录>（MCP stick_push）", e.status, e.data)


def _check_settle(name: str, v, hi: float = 60.0) -> None:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 <= v <= hi:
        raise StickError("bad_args", f"{name} 要是 0–{hi:g} 秒，现在是 {v!r}")


def start(c: Client, app_id: str, settle: float = 1.0, snap_path=None) -> dict:
    check_app_id(app_id, allow_tmp=True)
    _check_settle("settle", settle)
    try:
        return _run_app(c, app_id, settle, snap_path)
    except StickError as e:
        if e.code == "no_app":
            raise _no_app(e, app_id) from e
        raise


def stop(c: Client) -> dict:
    return _ok(c.app_stop())


def auto(c: Client, app_id: Optional[str]) -> dict:
    if app_id is not None:
        check_app_id(app_id)
    try:
        r = _ok(c.app_auto(app_id))
    except StickError as e:
        if e.code == "no_app":
            raise _no_app(e, app_id) from e
        raise
    r["auto"] = app_id
    return r


def rm_app(c: Client, app_id: str) -> dict:
    check_app_id(app_id, allow_tmp=True)
    try:
        r = _ok(c.app_delete(app_id))
    except StickError as e:
        if e.code == "no_app":
            raise _no_app(e, app_id) from e
        raise
    r["id"] = app_id
    return r


def msg(c: Client, data) -> dict:
    if isinstance(data, (str, bytes)):
        try:
            data = json.loads(data)
        except ValueError as e:
            raise StickError("bad_args", f"消息不是合法 JSON：{e}") from e
    try:
        return _ok(c.app_msg(data))
    except StickError as e:
        if e.code not in ("app_error", "no_handler"):
            raise
        app_id = None
        try:
            app_id = c.apps().get("running")
        except StickError:
            pass
        who = f"应用 {app_id}" if app_id else "当前应用"
        sid = app_id or "<应用>"
        if e.code == "app_error":
            raise StickError("app_error", f"{who}出错停着（error 态），消息没送到"
                             + (f"：{e.message}" if e.message else "")
                             + f"。先看原因：stick apps（MCP stick_apps）的 error 与日志里的回溯；改好后重启应用："
                               f"stick start {sid}（MCP stick_start id={sid}）", e.status,
                             dict(e.data, app=app_id)) from e
        raise StickError("no_handler", f"{who}没注册 app.on_message，收不了消息：在 main.lua 里写 "
                                       "app.on_message(function(data) … end)（docs/lua.md），再推上去（stick push / stick_push）",
                         e.status, dict(e.data, app=app_id)) from e


def events(c: Client, since: Optional[int] = None, max_n: Optional[int] = None) -> dict:
    return _ok(c.app_events(since=since, max_n=max_n))


def follow_events(c: Client, since: Optional[int] = None, poll: float = 0.3,
                  until: Optional[float] = None) -> Iterator[dict]:
    """一直产出 app.emit 事件（给 until 就到这个时刻为止）；序号倒退（设备重启过）就从 0 接着读。"""
    nxt = since
    while until is None or time.time() < until:
        try:
            r = c.app_events(since=nxt, max_n=64)
        except StickError as e:
            yield {"seq": None, "app": None, "data": None, "note": f"[stick] {e.code}：{e.message}"}
            time.sleep(1.0)
            continue
        n = r.get("next", nxt)
        if nxt is not None and n is not None and n < nxt:
            yield {"seq": None, "app": None, "data": None, "note": "[stick] 设备重启了，从头读"}
            nxt = 0
            continue
        for e in r.get("events", []):
            yield e
        nxt = n
        time.sleep(poll)


def _try_manifest(perms: list[str]) -> bytes:
    return json.dumps({"id": TRY_ID, "name": "试运行", "version": "0.0.0", "main": "main.lua", "perms": perms},
                      ensure_ascii=False).encode("utf-8")


def try_(c: Client, code: Optional[str] = None, file: Optional[str] = None, seconds: float = 3.0,
         snap_path=True, hid: bool = False) -> dict:
    """把一段代码（或一个 .lua 文件）作为 _try 应用推上去跑 seconds 秒，带回事件、日志、截屏。跑完不停。"""
    if (code is None) == (file is None):
        raise StickError("bad_args", "代码和文件给一个")
    _check_settle("seconds", seconds)
    if file is not None:
        p = _local_path(file)
        if not p.is_file():
            raise StickError("not_found", f"没有这个文件：{file}")
        src = p.read_bytes()
    else:
        src = code.encode("utf-8")
    base = f"/apps/{TRY_ID}"
    c.fs_put(f"{base}/main.lua", src)
    c.fs_put(f"{base}/manifest.json", _try_manifest(["hid"] if hid else []))
    r_files, r_dirs = _remote_tree(c, base)
    for rd in r_dirs:
        c.fs_delete(f"{base}/{rd}", recursive=True)
    for rf in r_files:
        if rf not in ("main.lua", "manifest.json") and "/" not in rf:
            c.fs_delete(f"{base}/{rf}")
    res = _run_app(c, TRY_ID, seconds, snap_path)
    res["seconds"] = seconds
    return res


EVAL_TIMEOUT_MAX = 10000


def eval_(c: Client, code: str, timeout_ms: int = 2000) -> dict:
    """在当前应用的 Lua 状态里跑（没有应用就用临时状态）；结果原样回。跑超时（error=timeout）把 message 写成一句话，
    设备原话放 detail。"""
    if isinstance(timeout_ms, bool) or not isinstance(timeout_ms, int) or not 1 <= timeout_ms <= EVAL_TIMEOUT_MAX:
        raise StickError("bad_args", f"timeout_ms 要是 1–{EVAL_TIMEOUT_MAX} 的整数，现在是 {timeout_ms!r}")
    r = c.eval(code, timeout_ms)
    if isinstance(r, dict) and r.get("ok") is False and r.get("error") == "timeout":
        r["detail"] = r.get("message")
        r["message"] = (f"代码跑了 {timeout_ms} 毫秒还没跑完，设备已中止它（多半是死循环或等得太久）：检查代码，"
                        f"或加大 timeout_ms（上限 {EVAL_TIMEOUT_MAX}）")
    return r


def ui_tree(c: Client, layer: str = "app") -> dict:
    if layer not in ("app", "top", "all"):
        raise StickError("bad_layer", "layer 只认 app / top / all")
    return _ok(c.ui(layer))


MON_FIELDS = {"name": 48, "mode": 12, "source": 24, "title": 48, "line1": 48, "line2": 48}
MON_STATES = ("ready", "running", "done", "stopped", "error")   # done：12-03 起的固件（中性色「完成」）
MON_TTL_MAX = 3600


def monitor_check(status: dict) -> dict:
    """监视页状态字段先在主机查一遍（与设备同规则），返回要发的体（不含 ttl_s）。"""
    if not isinstance(status, dict):
        raise StickError("bad_args", "状态要是对象")
    out = {}
    for k, v in status.items():
        if k in MON_FIELDS:
            if not isinstance(v, str):
                raise StickError("bad_args", f"{k} 要是字符串")
            if len(v.encode("utf-8")) > MON_FIELDS[k]:
                raise StickError("bad_args", f"{k} 最长 {MON_FIELDS[k]} 字节（UTF-8）")
        elif k == "state":
            if v not in MON_STATES:
                raise StickError("bad_args", "state 只能是 " + " ".join(MON_STATES))
        elif k == "progress":
            if v is not None and (isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 <= v <= 100):
                raise StickError("bad_args", "progress 要是 0–100 或 null")
        else:
            raise StickError("bad_args", f"没有字段 {k}")
        out[k] = v
    return out


BUTTON_EVENTS = ("down", "up", "click", "double", "long", "hold")


def button_events(c: Client, since: int = 0, max_: int = 32) -> dict:
    """BOOT 事件（GET /v1/button）：since 之后的，最多 max_ 条（1–32）。每条 seq、ms（设备开机毫秒）、
    ev（down up click double long hold）、stop（这一按是急停）；next 给下次的 since；down 现在是否按着。"""
    if isinstance(since, bool) or not isinstance(since, int) or since < 0:
        raise StickError("bad_args", "since 要是非负整数")
    if isinstance(max_, bool) or not isinstance(max_, int) or not 1 <= max_ <= 32:
        raise StickError("bad_args", "max 要在 1–32")
    return _ok(c.button(since, max_))


def button_wait(c: Client, events=("click", "double", "long"), timeout: float = 30.0, since: Optional[int] = None,
                poll: float = 0.1, skip_stop: bool = True) -> dict:
    """等下一个 BOOT 手势（默认单击、双击、长按）：返回那条事件（加 next）；超时抛 timeout。
    since 省略时从现在起算；skip_stop 时急停的那一按的手势不算。"""
    want = set(events)
    bad = want - set(BUTTON_EVENTS)
    if bad:
        raise StickError("bad_args", f"不认识的事件 {sorted(bad)}，可选：{' '.join(BUTTON_EVENTS)}")
    if since is None:
        since = button_events(c, 0, 1)["next"]
    end = time.monotonic() + timeout
    while True:
        r = button_events(c, since)
        for e in r.get("events", []):
            if e["ev"] in want and not (skip_stop and e.get("stop")):
                return dict(e, next=e["seq"])
        since = r.get("next", since)
        if time.monotonic() >= end:
            raise StickError("timeout", f"{timeout:g} 秒内没有 BOOT 手势")
        time.sleep(poll)


def monitor_get(c: Client) -> dict:
    """监视页：是否在显示、显示的状态、谁设的（app / host）、剩余秒数。"""
    return _ok(c.monitor())


def monitor_set(c: Client, status: dict, ttl_s: int = 60, echo: bool = True) -> dict:
    """设监视页显示的状态（整体替换），ttl_s 秒后自动清（1–3600，没有「不过期」；长任务给大的 ttl_s，或每次更新时
    重设）。state 省略为 running。旧固件不认 state=done 时改用 ready（progress 没给就 100），结果带 note。
    echo 时再查一次 GET /v1/monitor，回显生效的内容（visible、owner、status、ttl_s）。"""
    body = monitor_check(status)
    if isinstance(ttl_s, bool) or not isinstance(ttl_s, int) or not 1 <= ttl_s <= MON_TTL_MAX:
        raise StickError("bad_args", f"ttl_s 要在 1–{MON_TTL_MAX}（秒；没有「不过期」，长任务给大的值或每次更新时重设）")
    body["ttl_s"] = ttl_s
    note = None
    try:
        r = _ok(c.monitor_set(body))
    except StickError as e:
        if not (body.get("state") == "done" and e.code == "bad_args" and "state" in (e.message or "")):
            raise
        body["state"] = "ready"
        body.setdefault("progress", 100)
        r = _ok(c.monitor_set(body))
        note = "这版固件还不认 state=done：改用 ready 显示（progress 100）"
    if echo:
        try:
            m = c.monitor()
            r.update({k: m.get(k) for k in ("visible", "owner", "status", "ttl_s")})
        except StickError:
            pass
    if note:
        r["note"] = note
    return r


def monitor_clear(c: Client) -> dict:
    return _ok(c.monitor_set({"clear": True}))


# ---- 整屏样张预览（/v1/ui/preview） ----
PREVIEW_W, PREVIEW_H = 320, 172
PREVIEW_MAX_S = 600


def image_to_rgb565le(path, width: int = PREVIEW_W, height: int = PREVIEW_H) -> bytes:
    """图片（PNG 等 Pillow 认得的格式）→ RGB565 小端原始像素。尺寸必须正好 width×height，不缩放；
    带透明的按黑底合成（屏幕底色是黑）。"""
    try:
        from PIL import Image, UnidentifiedImageError
    except ImportError as e:  # pragma: no cover - Pillow 是依赖
        raise StickError("no_pillow", "需要 Pillow：uv sync --project host") from e
    p = Path(path)
    if not p.is_file():
        raise StickError("not_found", f"没有这个文件：{path}")
    try:
        with Image.open(p) as im:
            im.load()
            if im.size != (width, height):
                raise StickError("bad_size", f"图片是 {im.size[0]}×{im.size[1]}，要正好 {width}×{height}（不缩放）")
            im = im.convert("RGBA")
    except (UnidentifiedImageError, OSError) as e:
        raise StickError("bad_image", f"读不了图片 {path}：{e}") from e
    bg = Image.new("RGBA", im.size, (0, 0, 0, 255))
    rgb = Image.alpha_composite(bg, im).convert("RGB").tobytes()
    out = bytearray(width * height * 2)
    o = 0
    for i in range(0, len(rgb), 3):
        v = ((rgb[i] >> 3) << 11) | ((rgb[i + 1] >> 2) << 5) | (rgb[i + 2] >> 3)
        out[o] = v & 0xFF
        out[o + 1] = v >> 8
        o += 2
    return bytes(out)


def ui_preview(c: Client, png_path, seconds: int = 30) -> dict:
    """把一张 320×172 的图（PNG 等）盖在设备屏幕最上层（layer_sys，连状态栏、安全描边一起盖住）显示 seconds 秒，
    到时设备自动撤掉；再推一张就换图并重新计时。回 {"ok","active","left_s","path"}。只在内核。"""
    if isinstance(seconds, bool) or not isinstance(seconds, int) or not 1 <= seconds <= PREVIEW_MAX_S:
        raise StickError("bad_args", f"seconds 要在 1–{PREVIEW_MAX_S}")
    px = image_to_rgb565le(png_path)
    r = _ok(c.ui_preview_put(px, seconds))
    r["path"] = str(png_path)
    return r


def ui_preview_stop(c: Client) -> dict:
    """立即撤掉预览（没在显示也行）。"""
    return _ok(c.ui_preview_delete())


def ui_preview_status(c: Client) -> dict:
    """预览是否在显示（active）、还剩几秒（left_s）。"""
    return _ok(c.ui_preview_status())


def _nf(f, where: str, path: str):
    """调 f()；设备回 not_found（message 只有路径）时换成完整的一句话。where：存储区 / TF 卡。"""
    try:
        return f()
    except StickError as e:
        if e.code == "not_found":
            raise StickError("not_found", f"{where}上没有 {path}：先列上级目录看看"
                                          f"（{'stick sd ls / stick_sd_ls' if where == 'TF 卡' else 'stick fs ls / stick_fs_ls'}）",
                             e.status, e.data) from e
        raise


def fs_ls(c: Client, path: str = "/") -> dict:
    return _ok(_nf(lambda: c.fs_list(check_path(path)), "设备存储区", path))


def fs_get(c: Client, path: str, out: Optional[str] = None) -> dict:
    """取文件。给 out 就存下来；不给时 64 KB 以内的 UTF-8 文本直接放进 text，否则存 out/fs/。"""
    data = _nf(lambda: c.fs_get(check_path(path)), "设备存储区", path)
    res = {"ok": True, "path": path, "size": len(data)}
    if out is None and len(data) <= 64 * 1024:
        try:
            res["text"] = data.decode("utf-8")
            return res
        except UnicodeDecodeError:
            pass
    p = Path(out) if out else out_dir() / "fs" / path.lstrip("/")
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)
    res["saved"] = rel(p)
    return res


def fs_put(c: Client, local: str, path: str) -> dict:
    p = _local_path(local)
    if not p.is_file():
        raise StickError("not_found", f"没有这个文件：{local}")
    size = p.stat().st_size
    if size > FILE_MAX:
        raise StickError("too_large", f"{local} 超过 2 MB")
    r = _ok(c.fs_put(check_path(path), p))
    r.update(path=path, size=size)
    return r


def fs_rm(c: Client, path: str, recursive: bool = False) -> dict:
    r = _ok(_nf(lambda: c.fs_delete(check_path(path), recursive), "设备存储区", path))
    r["path"] = path
    return r


# ==== TF 卡（第 9 节「TF 卡」） ====
SD_CHUNK = 256 * 1024        # 主机每块大小（设备上限 1 MB）
SD_PATH_MAX = 160
SD_TEXT_MAX = 64 * 1024      # 不给 out 时这么大以内的 UTF-8 文本直接放进 text
SD_BAD_CHARS = set(':*?"<>|\\')
SD_RETRY_OFFSET = 3          # 连续几次 bad_offset 就放弃
PROGRESS_EVERY_S = 1.0


def check_sd_path(path: str) -> str:
    """卡上路径：以 / 开头，不许 ..、//、反斜杠、控制字符与 FAT 不认的 : * ? " < > |，最长 160 字节（UTF-8）。"""
    if (not isinstance(path, str) or not path.startswith("/") or ".." in path.split("/") or "//" in path
            or any(ch in SD_BAD_CHARS or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in path)
            or len(path.encode("utf-8")) > SD_PATH_MAX):
        raise StickError("bad_path", f"路径不合规（要以 / 开头、不含 .. // 反斜杠、控制字符与 : * ? \" < > |、"
                                     f"≤ {SD_PATH_MAX} 字节）：{path!r}")
    return path


SD_OWN = "/stick/"   # 设备自己的目录：写与删默认只许这下面（卡上原有的东西是站长的）


def check_sd_own(path: str, outside: bool) -> None:
    """写与删的目标在 /stick/ 外又没说 outside：先在本机拦下（同设备的 403 outside_stick）。"""
    if not outside and not (path.lower().startswith(SD_OWN) and len(path) > len(SD_OWN)):
        raise StickError("outside_stick", f"{path} 不在 /stick/ 下：卡上 /stick/ 以外是站长自己的东西，写与删默认只许 /stick/ 下；"
                                          "确实要动别处，命令行加 --outside（MCP 传 outside=true）", 403)


def fmt_size(n: Optional[int]) -> str:
    if n is None:
        return "-"
    if n < 1024:
        return f"{n} B"
    if n < 1024 ** 2:
        return f"{n / 1024:.0f} KB"
    if n < 1024 ** 3:
        return f"{n / 1024 ** 2:.1f} MB"
    return f"{n / 1024 ** 3:.2f} GB"


def _rate(moved: int, seconds: float) -> dict:
    """计时：seconds 秒，kbps 是 KB/s（千字节每秒，按这次实际传的字节算）。"""
    return {"seconds": round(seconds, 2), "kbps": round(moved / 1024 / seconds, 1) if seconds > 0 else None}


class _Meter:
    """按块传输的进度：每秒最多报一次，传完（多于一块时）再报一次。"""

    def __init__(self, cb: Progress, verb: str, total: int, done: int = 0):
        self.cb, self.verb, self.total = cb, verb, total
        self.done, self.moved = done, 0
        self.t0 = time.monotonic()
        self.last = self.t0
        self.chunks = 0
        self.said = -1   # 上次报到的字节数，传完时不重复报

    def add(self, n: int) -> None:
        self.done += n
        self.moved += n
        self.chunks += 1
        now = time.monotonic()
        if now - self.last >= PROGRESS_EVERY_S:
            self.last = now
            self._say(now)

    def end(self) -> None:
        if self.chunks > 1 and self.said != self.done:
            self._say(time.monotonic())

    def _say(self, now: float) -> None:
        if not self.cb:
            return
        self.said = self.done
        pct = self.done * 100 // self.total if self.total else 100
        dt = now - self.t0
        speed = f"，{self.moved / 1024 / dt:.0f} KB/s" if dt > 0 else ""
        self.cb(f"{self.verb} {fmt_size(self.done)} / {fmt_size(self.total)}（{pct}%{speed}）")

    def elapsed(self) -> float:
        return time.monotonic() - self.t0


def sd_ls(c: Client, path: str = "/") -> dict:
    return _ok(_nf(lambda: c.sd_list(check_sd_path(path)), "TF 卡", path))


def sd_get(c: Client, path: str, out: Optional[str] = None, progress: Progress = None) -> dict:
    """取卡上的文件，按 SD_CHUNK 分块读。先写 <目标>.part，读完再改名；.part 已在就从它的大小续传
    （远端比它小就从 0 重来）。不给 out 时 64 KB 以内的 UTF-8 文本直接放进 text，否则存 out/sd/<路径>；
    out 是已有目录就存到它下面（用原文件名）。返回 size、saved、resumed（续传起点）与计时 seconds、kbps。"""
    check_sd_path(path)
    if out:
        target = Path(out)
        if target.is_dir():
            target = target / path.rstrip("/").rsplit("/", 1)[-1]
    else:
        target = out_dir() / "sd" / path.lstrip("/")
    part = target.with_name(target.name + ".part")
    have = part.stat().st_size if part.is_file() else 0
    t0 = time.monotonic()
    try:
        data, total = _nf(lambda: c.sd_get_chunk(path, have, SD_CHUNK), "TF 卡", path)
    except StickError as e:
        if not have or (e.code != "bad_offset" and e.status != 416):
            raise
        have = 0     # .part 比远端文件大：不是同一份，从头来
        data, total = c.sd_get_chunk(path, 0, SD_CHUNK)
    res = {"ok": True, "path": path, "size": total}
    if out is None and not have and total <= SD_TEXT_MAX and len(data) == total:
        try:
            res["text"] = data.decode("utf-8")
            res.update(_rate(total, time.monotonic() - t0))
            return res
        except UnicodeDecodeError:
            pass
    target.parent.mkdir(parents=True, exist_ok=True)
    meter = _Meter(progress, f"下载 {path}", total, have)
    meter.t0 = t0
    res["resumed"] = have
    with open(part, "r+b" if have else "wb") as f:
        f.seek(have)
        f.truncate()
        while True:
            f.write(data)
            meter.add(len(data))
            have += len(data)
            if have >= total:
                break
            if not data:
                raise StickError("bad_response", f"读到 {have} 字节就没有数据了（文件 {total} 字节）")
            data, now_total = c.sd_get_chunk(path, have, SD_CHUNK)
            if now_total != total:
                f.close()
                part.unlink(missing_ok=True)
                raise StickError("changed", f"传输中远端文件大小变了（{total} → {now_total}），已删 .part，再取一次")
    if have != total:
        raise StickError("bad_response", f"收到 {have} 字节，文件是 {total} 字节")
    os.replace(part, target)
    meter.end()
    res["saved"] = rel(target)
    res.update(_rate(meter.moved, meter.elapsed()))
    return res


def _sd_put_file(c: Client, src: Path, remote: str, meter: _Meter, outside: bool = False) -> int:
    """传一个文件：offset 0 起按块写，最后一块 final=1；空文件一个请求。bad_offset 时按设备回的 size 接着传。"""
    size = src.stat().st_size
    if size == 0:
        c.sd_put_chunk(remote, b"", outside=outside)
        return 0
    off = fails = 0
    with open(src, "rb") as f:
        while True:
            f.seek(off)
            data = f.read(SD_CHUNK)
            final = off + len(data) >= size
            try:
                r = c.sd_put_chunk(remote, data, offset=off, final=final, outside=outside)
            except StickError as e:
                n = e.data.get("size")
                if (e.code != "bad_offset" or isinstance(n, bool) or not isinstance(n, int)
                        or not 0 <= n <= size or fails >= SD_RETRY_OFFSET):
                    raise
                fails += 1
                meter.done += n - off   # 按设备已有的大小接着传（可能比 off 小：从更早处重写）
                off = n
                continue
            fails = 0
            off += len(data)
            meter.add(len(data))
            if final:
                if r.get("size") not in (None, size) or r.get("done") is False:
                    raise StickError("bad_response", f"{remote} 传完设备回 size={r.get('size')} done={r.get('done')}，"
                                                     f"本地 {size} 字节")
                return size


def sd_put(c: Client, local: str, path: str, progress: Progress = None, outside: bool = False) -> dict:
    """传到卡上，按 SD_CHUNK 分块写（设备先写 P~，最后一块改名）。local 是目录时整棵树逐个文件传到 path 下
    （跳过 . 开头的与 __pycache__），返回 files 与 bytes；是文件时返回 size。都带计时 seconds、kbps。
    目标默认要在 /stick/ 下；卡上别处（站长自己的东西）要 outside=True。"""
    check_sd_path(path)
    p = _local_path(local)
    if p.is_dir():
        base = path.rstrip("/")
        names = _local_files(p)
        plan = [(p / f, check_sd_path(f"{base}/{f}")) for f in names]
        for _, remote in plan:
            check_sd_own(remote, outside)
        total = sum(src.stat().st_size for src, _ in plan)
        meter = _Meter(progress, f"上传 {len(plan)} 个文件", total)
        files = []
        for src, remote in plan:
            files.append({"path": remote, "size": _sd_put_file(c, src, remote, meter, outside)})
        meter.end()
        return {"ok": True, "path": base or "/", "files": files, "bytes": total,
                **_rate(meter.moved, meter.elapsed())}
    if not p.is_file():
        raise StickError("not_found", f"没有这个文件或目录：{local}")
    if path.endswith("/"):
        raise StickError("bad_path", f"传文件要给完整的目标文件路径：{path}")
    check_sd_own(path, outside)
    size = p.stat().st_size
    meter = _Meter(progress, f"上传 {path}", size)
    _sd_put_file(c, p, path, meter, outside)
    meter.end()
    return {"ok": True, "path": path, "size": size, **_rate(meter.moved, meter.elapsed())}


def sd_put_timeline(c: Client, path: str, records=None, actions=None, extended: bool = False,
                    outside: bool = False, progress: Progress = None) -> dict:
    """在主机把动作列表（同 hid_send 的 actions，经 hidtl.from_actions 按 8 ms 帧排好）或记录数组（同 hidtl.Rec.to_dict）
    编成卡上时间线（6 字节一条，没有文件头），存一份到 out/tl/，再传到卡上 path。二选一。
    设备播卡上的时间线不分 87 键（F13–F24 照放）；这里编码时默认仍只认标准 87 键，要 F13–F24、NUMLOCK 传 extended。
    返回 records、duration_ms（规划时长）、local（本机那份）与 sd_put 的结果。"""
    from . import hidtl

    if (records is None) == (actions is None):
        raise StickError("bad_args", "records 与 actions 给一个")
    try:
        if records is not None:
            if not isinstance(records, list) or not records:
                raise ValueError("records 要是非空数组")
            recs = [hidtl.rec_from_dict(d, i) for i, d in enumerate(records)]
        else:
            recs = hidtl.from_actions(parse_actions(actions), keyset="full" if extended else "87")
    except ValueError as e:
        raise StickError("bad_action", str(e)) from e
    if not extended:
        why = hidtl.keys87_error(recs)
        if why:
            raise StickError("bad_action", why)
    try:
        data = hidtl.encode(recs)
    except ValueError as e:
        raise StickError("bad_action", str(e)) from e
    _, bad = hidtl.check_play_file(data)
    if bad:
        raise StickError("bad_action", bad)
    check_sd_path(path)
    if path.endswith("/"):
        raise StickError("bad_path", f"要给完整的目标文件路径，如 /stick/macros/a.tl：{path}")
    check_sd_own(path, outside)
    local = out_dir() / "tl" / path.rstrip("/").rsplit("/", 1)[-1]
    local.parent.mkdir(parents=True, exist_ok=True)
    local.write_bytes(data)
    r = sd_put(c, str(local), path, progress=progress, outside=outside)
    r.update(records=len(recs), duration_ms=hidtl.play_duration_ms(recs), local=rel(local))
    return r


def sd_rm(c: Client, path: str, recursive: bool = False, outside: bool = False) -> dict:
    if check_sd_path(path).rstrip("/") == "":
        raise StickError("bad_path", "不能删卡的根目录")
    check_sd_own(path.rstrip("/"), outside)
    r = _ok(_nf(lambda: c.sd_delete(path, recursive, outside), "TF 卡", path))
    r["path"] = path
    return r


# ==== 卡上的时间线（第 9 节「卡上的时间线与应用素材」） ====
PLAY_POLL_S = 0.5      # sd_play wait 时每隔这么久查一次播放状态
PLAY_GRACE_S = 30.0    # 过了预计时长再等这么久还在播算超时（done 按批次算，最多落后一批）
# GET /v1/hid/play_file 的 why → 人看的说明
PLAY_WHY = {"stop": "停播", "flushed": "闸门清了队列（急停、租约到期、应用停止）",
            "sd_read": "读卡出错", "file_changed": "播放中文件被改", "bad_action": "文件校验不过",
            "locked": "闸门没开", "not_mounted": "电脑没枚举"}
PLAY_ACTIVE = ("checking", "playing")   # 固件开播前整个校验时是 checking（应用开播时 GET 看得到）
PlayProgress = Optional[Callable[[int, int], None]]


def _play_call(f, what: str) -> dict:
    """GET / stop：旧固件没有这个路由回 404，换成 unsupported。"""
    try:
        return _ok(f())
    except StickError as e:
        if e.status == 404:
            raise StickError("unsupported", f"固件不支持卡上播放（{what}），先 stick deploy", e.status) from e
        raise


def sd_play_status(c: Client) -> dict:
    """播放状态：state（idle 开机后没播过 / checking 开播前校验中 / playing / done / stopped）、path、src（net / app）、tag、records、
    sent（已交给 HID）、done（已执行完，最多落后一批）、duration_ms、elapsed_ms、why（stopped 的原因）。"""
    return _play_call(c.hid_play_status, "GET /v1/hid/play_file")


def sd_play_stop(c: Client) -> dict:
    """停播：送料停止，清掉该来源队列里没发的项、松开全部；不算急停（不上锁）。没在播也回 ok。"""
    return _play_call(c.hid_play_stop, "POST /v1/hid/play_file/stop")


CHECK_WAIT_S = 120   # 大文件校验（16 MB 约十几秒）最多等这么久


def _wait_checked(c: Client) -> dict:
    """设备回 checking（大文件校验超过 3 秒，先回了）：查状态直到不是 checking。校验不过照开播出错的样子抛。"""
    deadline = time.monotonic() + CHECK_WAIT_S
    while True:
        st = c.hid_play_status()
        state = st.get("state")
        if state != "checking":
            break
        if time.monotonic() > deadline:
            raise StickError("timeout", f"设备校验文件超过 {CHECK_WAIT_S} 秒还没完", data={"play": st})
        time.sleep(PLAY_POLL_S)
    if state == "stopped" and st.get("why") not in (None, "stop"):
        why = st["why"]
        raise StickError(why, st.get("message") or why, 400 if why == "bad_action" else 503, data={"play": st})
    return st


def sd_play(c: Client, path: str, tag: Optional[str] = None, wait: bool = False,
            progress: PlayProgress = None, renew: bool = True) -> dict:
    """让设备播 TF 卡上的时间线文件（6 字节记录首尾相接，同 hid-play 的文件）：设备先整个校验，再边读边送进 HID 队列。
    网络来源：要先 hid_arm（不替用户解锁），没解锁 hid_locked。返回 records 与 duration_ms（设备估的预计时长）。
    大文件设备校验超过 3 秒时先回 checking，这里接着查状态等校验完（校验不过同样抛 bad_action）。
    wait 时每 PLAY_POLL_S 秒查一次状态，直到 state 不是 playing，把最后的状态并进结果（state、done、sent、
    elapsed_ms、why），completed = 播完；state 是 checking 也接着等；progress(done, records) 在 done 变了时调。等待期间开始时已解锁（且 renew）
    就自己续期（同 hid_play，返回 renewals）；过了预计时长 + 30 秒还在播抛 timeout（data 带 play）。"""
    check_sd_path(path)
    if tag is not None:
        check_tag(tag)
    try:
        r = c.hid_play_file(path, tag)
    except StickError as e:
        # 文件不在也是 404 not_found：再查一次状态，状态也 404 才是旧固件
        if e.status == 404:
            try:
                c.hid_play_status()
            except StickError as e2:
                if e2.status == 404:
                    raise StickError("unsupported", "固件不支持卡上播放，先 stick deploy", 404) from e
            raise
        raise
    if r.get("state") == "checking":
        r = _wait_checked(c)
    records = int(r.get("records") or 0)
    duration = int(r.get("duration_ms") or 0)
    res = {"ok": True, "path": path, "tag": tag, "records": records, "duration_ms": duration}
    if not wait:
        return res
    t0 = time.monotonic()
    deadline = t0 + duration / 1000 + PLAY_GRACE_S
    lease = Lease(c, c.hid() if renew else {}, renew)
    next_lease = t0
    last_done = None
    while True:
        st = c.hid_play_status()
        done = int(st.get("done") or 0)
        if progress and done != last_done:
            progress(done, int(st.get("records") or records))
        last_done = done
        if st.get("state") not in PLAY_ACTIVE:
            break
        now = time.monotonic()
        if lease.on and now >= next_lease:
            left = (int(st.get("duration_ms") or duration) - int(st.get("elapsed_ms") or 0)) / 1000
            lease.feed(c.hid(), left)
            next_lease = now + LEASE_POLL_S
        if now > deadline:
            raise StickError("timeout", f"过了预计时长 {duration / 1000:.1f} 秒 + {PLAY_GRACE_S:g} 秒还在播",
                             data={"play": st})
        time.sleep(PLAY_POLL_S)
    res.update(state=st.get("state"), why=st.get("why"), sent=st.get("sent"), done=st.get("done"),
               elapsed_ms=st.get("elapsed_ms"), completed=st.get("state") == "done", renewals=lease.renewals)
    if st.get("message"):
        res["message"] = st["message"]
    return res


# ==== 日志黑匣子（第 9 节「日志黑匣子」） ====
LOG_DIR = "/stick/logs"
LOG_NAME = re.compile(r"^(\d{6})-([0-9a-f]{8})-([a-z_]+)\.log$")
LOG_INLINE_MAX = 512 * 1024   # 不给 tail 时这么大以内全部放进 lines，更大的存 out/logs/
LOG_KEEP_LINES = 200          # 存盘后 lines 只放最后这么多行


BOOTS_LIMIT = 20              # log_boots 默认只回最近这么多次（0 / None = 全部）
CALIB_SCAN = 32 * 1024        # 找校时行最多读文件开头这么多字节
# 校时行：新固件 「# 校时 2026-12-03T07:12:05+11:00 Australia/Sydney = 开机后 12345 ms」（带偏移与时区名）；
# 旧固件 「# 校时 2026-12-02 17:17:05 = 开机后 12345 ms」（当时时区的本地时间，没写是哪个时区）。
# 分组：1 日期、2 时刻、3 偏移（旧格式没有）、4 时区名（可能没有）、5 毫秒；开机时刻 = 校时时刻 − 毫秒
CALIB = re.compile(r"^# 校时 (\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2}:\d{2})(?:([+-]\d{2}:\d{2})(?: (\S+))?)? = 开机后 (\d+) ms\r?$",
                   re.M)
CALIB_OLD_NOTE = "旧固件的校时行没写时区：started_from=calib_old 的开机时刻按设备现在的时区推算，那次开机时时区不同就会差几个小时"
MTIME_NOTE = ("started_from=mtime 的是卡上文件的修改时间（日志没找到校时行时的退路）：FAT 按本地时间存、精度 2 秒，"
              "改过时区会偏，而且多半是最后一次写入的时刻，不一定是开机时刻")
# 文件名里的开机原因：基础原因 + 可选的发起方（新固件，如 sw_ota、panic_crash_test、int_wdt_crash_test）
REASON = re.compile(r"^(poweron|sw|panic|int_wdt|task_wdt|wdt|brownout|deepsleep|other)(?:_([a-z_]+))?$")


def split_reason(s: Optional[str]) -> tuple[Optional[str], Optional[str]]:
    """「sw_ota」→ ("sw", "ota")；「poweron」→ ("poweron", None)；认不出的原样当基础原因。"""
    if not s:
        return s, None
    m = REASON.match(s)
    return (m.group(1), m.group(2)) if m else (s, None)


def _fmt_offset(td) -> str:
    s = int(td.total_seconds()) if td is not None else 0
    sign = "+" if s >= 0 else "-"
    s = abs(s)
    return f"{sign}{s // 3600:02d}:{s % 3600 // 60:02d}"


def device_tz(c: Client) -> tuple:
    """设备现在的时区 → (tzinfo, {"zone","offset"}, 设备时间 epoch 或 None)。有 IANA 名用 zoneinfo；没有就按
    /v1/time 的本地时间与 epoch 之差当固定偏移；都拿不到用 UTC。"""
    import zoneinfo
    from datetime import datetime, timedelta, timezone

    try:
        t = c.time()
    except StickError:
        t = {}
    zone = t.get("zone") or ""
    epoch = t.get("epoch") if isinstance(t.get("epoch"), (int, float)) and not isinstance(t.get("epoch"), bool) else None
    tz = None
    if zone:
        try:
            tz = zoneinfo.ZoneInfo(zone)
        except (zoneinfo.ZoneInfoNotFoundError, ValueError, OSError):
            tz = None
    if tz is None and epoch is not None and isinstance(t.get("local"), str):
        try:
            loc = datetime.fromisoformat(t["local"]).replace(tzinfo=timezone.utc).timestamp()
            tz = timezone(timedelta(minutes=round((loc - epoch) / 60)))
        except ValueError:
            tz = None
    if tz is None:
        tz = timezone.utc
    now = datetime.fromtimestamp(epoch if epoch is not None else time.time(), tz)
    return tz, {"zone": zone or None, "offset": _fmt_offset(now.utcoffset())}, epoch


def _iso(epoch: float, tz) -> str:
    from datetime import datetime

    return datetime.fromtimestamp(epoch, tz).isoformat(timespec="seconds")


def parse_calib(text: str, tz=None) -> Optional[tuple[float, str]]:
    """日志里的第一条校时行 → (开机时刻 epoch, 来源 calib / calib_old)。带偏移的（新固件）是准的；旧格式没有偏移，
    按 tz（设备现在的时区）解释本地时间（calib_old，不确定）。没有校时行返回 None。"""
    from datetime import datetime, timezone

    for m in CALIB.finditer(text):
        try:
            dt = datetime.fromisoformat(f"{m.group(1)} {m.group(2)}")
        except ValueError:
            continue
        ms = int(m.group(5)) / 1000
        if m.group(3):
            sign = 1 if m.group(3)[0] == "+" else -1
            hh, mm = m.group(3)[1:].split(":")
            from datetime import timedelta
            off = timezone(sign * timedelta(hours=int(hh), minutes=int(mm)))
            return dt.replace(tzinfo=off).timestamp() - ms, "calib"
        dt = dt.replace(tzinfo=tz or timezone.utc)   # zoneinfo 按那一刻的规则（夏令时）算偏移
        return dt.timestamp() - ms, "calib_old"
    return None


def _mtime(b: dict) -> Optional[float]:
    mt = b.get("mtime")
    return float(mt) if isinstance(mt, (int, float)) and not isinstance(mt, bool) and mt > 0 else None


def _boot_started(c: Client, b: dict, tz, cur_epoch: Optional[float], uptime_ms: Optional[int],
                  is_current: bool, head_text: Optional[str] = None) -> tuple[Optional[float], Optional[str]]:
    """一次开机的开机时刻（epoch）与来源，按可靠程度：当前这次用设备时间减运行时长（uptime）> 文件开头带偏移的校时行
    （calib，读前 CALIB_SCAN 字节；head_text 是已经读到的开头）> 卡上文件的修改时间（mtime：FAT 存本地时间、
    精度 2 秒、改时区会偏，且多半是最后写入时刻）> 旧固件不带时区的校时行（calib_old）；都没有 (None, None)。"""
    if is_current and cur_epoch is not None and isinstance(uptime_ms, int):
        return cur_epoch - uptime_ms / 1000, "uptime"
    hit = None
    if head_text is None:
        try:
            data, _ = c.sd_get_chunk(b["path"], 0, CALIB_SCAN)
            head_text = data.decode("utf-8", "replace")
        except StickError:
            head_text = ""
    hit = parse_calib(head_text, tz)
    if hit and hit[1] == "calib":
        return hit
    mt = _mtime(b)
    if mt is not None:
        return mt, "mtime"
    return hit if hit else (None, None)


def _list_boots(c: Client) -> dict:
    """黑匣子目录 → {"ok","boots"(全部，按 n 升序),"current","blackbox", 可能有 "note"}，另带 _info（内部用）。"""
    info = c.info()
    bb = info.get("blackbox") if isinstance(info.get("blackbox"), dict) else None
    res = {"ok": True, "boots": [], "current": None, "blackbox": bb, "_info": info}
    if info.get("mode") == "rescue":
        res["note"] = "恢复固件没有 TF 卡接口：先切回内核（stick boot kernel / stick_boot target=kernel）再看"
        return res
    try:
        ls = c.sd_list(LOG_DIR)
    except StickError as e:
        if e.code == "no_card":
            res["note"] = f"没有 TF 卡：{e.message}" if e.message else "没有 TF 卡"
            return res
        if e.status == 404 or e.code == "not_found":
            res["note"] = f"卡上还没有 {LOG_DIR}（黑匣子还没写过）"
            return res
        raise
    cur_name = (bb or {}).get("file")
    cur_name = cur_name.rsplit("/", 1)[-1] if isinstance(cur_name, str) else None
    boots = []
    for e in ls.get("entries", []):
        m = LOG_NAME.match(e.get("name", ""))
        if e.get("dir") or not m:
            continue
        base, cause = split_reason(m.group(3))
        b = {"n": int(m.group(1)), "name": e["name"], "path": f"{LOG_DIR}/{e['name']}",
             "build": m.group(2), "reason": base, "cause": cause, "size": e.get("size")}
        if "mtime" in e:
            b["mtime"] = e.get("mtime")
        boots.append(b)
    boots.sort(key=lambda b: b["n"])
    for i, b in enumerate(boots):
        b["ended_cause"] = None
        if b["name"] == cur_name:
            b["ended"] = "running"
            res["current"] = b["n"]
        elif i + 1 < len(boots):
            gap = boots[i + 1]["n"] - b["n"] - 1   # 编号 = 开机计数；断开 = 中间几次开机没留日志（全程没卡）
            if gap == 0:     # 下一个文件的开机原因，同样拆成基础原因与发起方（新固件 sw_ota → sw + ota）
                b["ended"], b["ended_cause"] = boots[i + 1]["reason"], boots[i + 1]["cause"]
            else:
                b["ended"] = None
                b["unlogged_after"] = gap
        else:
            b["ended"] = None
    res["boots"] = boots
    if ls.get("truncated"):
        res["note"] = f"{LOG_DIR} 超过 256 项，只列了前 256 项"
    return res


def _add_started(c: Client, lst: dict, boots: list) -> dict:
    """给 boots 里每条加 started_at（设备现在时区的 ISO 时间，带偏移；推不出为 null）与 started_from；
    返回 {"zone","offset"}。"""
    tz, tzinfo, epoch = device_tz(c)
    info = lst.get("_info") or {}
    up = info.get("uptime_ms") if isinstance(info.get("uptime_ms"), int) else None
    srcs = set()
    for b in boots:
        t, src = _boot_started(c, b, tz, epoch, up, b["n"] == lst.get("current"))
        _put_times(b, t, src, tz)
        srcs.add(src)
    return _tz_notes(tzinfo, srcs)


def _put_times(b: dict, t: Optional[float], src: Optional[str], tz) -> None:
    b["started_at"] = _iso(t, tz) if t is not None else None
    b["started_from"] = src
    mt = _mtime(b)
    b["modified_at"] = _iso(mt, tz) if mt is not None else None   # 文件最后修改时刻（新固件，FAT 精度 2 秒）
    b.pop("mtime", None)


def _tz_notes(tzinfo: dict, srcs: set) -> dict:
    notes = [n for s, n in (("calib_old", CALIB_OLD_NOTE), ("mtime", MTIME_NOTE)) if s in srcs]
    return dict(tzinfo, note="；".join(notes)) if notes else tzinfo


def log_boots(c: Client, limit: Optional[int] = BOOTS_LIMIT, started: bool = True) -> dict:
    """各次开机的黑匣子日志：编号 n、构建 build、开机原因 reason（基础原因 poweron / sw / panic / *wdt / brownout …）
    与 cause（发起方，新固件文件名带的，如 sw_ota 的 ota；没有为 null）、大小 size、结束方式 ended 与 ended_cause
    （下一个文件的开机原因，同样拆开；当前这次 running；最后一个且不是当前的 null；编号断开时 null，并带
    unlogged_after = 中间没留日志的开机次数），按 n 升序；current 是当前这次的编号，blackbox 是 info 的同名段；
    name、path 是卡上文件。没卡、没目录、恢复固件时 boots 为空并带 note。
    limit：只回最近几次（默认 20；0 或 None = 全部），total 是总数。started 时每条加 started_at（开机时刻，换算到设备
    现在的时区、带偏移，tz 段说明时区）、started_from（uptime / calib / mtime / calib_old；推不出为 null）与
    modified_at（文件修改时刻，新固件）。"""
    if limit is not None and (isinstance(limit, bool) or not isinstance(limit, int) or limit < 0):
        raise StickError("bad_args", "limit 要是非负整数（0 = 全部）")
    lst = _list_boots(c)
    allb = lst["boots"]
    res = {k: v for k, v in lst.items() if not k.startswith("_")}
    res["total"] = len(allb)
    shown = allb[-limit:] if limit else allb
    if limit and len(allb) > limit:
        more = f"共 {len(allb)} 次开机，只列了最近 {limit} 次（要更多给 limit，0 = 全部）"
        res["note"] = f"{res['note']}；{more}" if res.get("note") else more
    if started and shown:
        res["tz"] = _add_started(c, lst, shown)
    res["boots"] = shown
    return res


def _resolve_boot(lst: dict, boot: int) -> dict:
    boots = lst["boots"]
    if not boots:
        raise StickError("no_boot", "没有开机日志" + (f"：{lst['note']}" if lst.get("note") else ""))
    span = (f"现有 {boots[0]['n']:06d}–{boots[-1]['n']:06d}（列表：stick logs --boots / stick_logs boots=true）")
    if boot > 0:
        for b in boots:
            if b["n"] == boot:
                return b
        raise StickError("no_boot", f"没有编号 {boot} 的开机日志；{span}")
    cur = next((i for i, b in enumerate(boots) if b["n"] == lst["current"]), len(boots) - 1)
    i = cur + boot
    if i < 0:
        raise StickError("no_boot", f"往前只有 {cur} 次开机的日志，没有 {boot}；{span}")
    return boots[i]


def _log_read(c: Client, path: str, hint: Optional[int], tail: Optional[int] = None,
              head: Optional[int] = None) -> tuple[bytes, int, bool]:
    """按 SD_CHUNK 分块读日志 → (数据, 读到的大小, 是否从头读)。当前这次的文件还在长：只读到第一块回复时的
    大小（快照），之后长出来的不算，也不当作出错。给 tail 时从列表里的大小 hint 往前读，够 tail 行就停；
    给 head 时从头读，够 head 行就停（返回的大小是读到的字节数）。"""
    if tail is not None:
        start = max(0, (hint or 0) - SD_CHUNK)
        buf, _ = c.sd_get_chunk(path, start, SD_CHUNK)
        end = start + len(buf)
        off = start
        while off > 0 and buf.count(b"\n") <= tail:
            s = max(0, off - SD_CHUNK)
            data, _ = c.sd_get_chunk(path, s, off - s)
            if len(data) != off - s:
                raise StickError("bad_response", f"{path} 在 {s} 处读到 {len(data)} 字节，要 {off - s}")
            buf = data + buf
            off = s
        return buf, end, off == 0
    data, size = c.sd_get_chunk(path, 0, SD_CHUNK)
    parts, have = [data[:size]], min(len(data), size)
    while have < size and (head is None or b"".join(parts).count(b"\n") < head):
        data, _ = c.sd_get_chunk(path, have, min(SD_CHUNK, size - have))
        if not data:
            raise StickError("bad_response", f"读到 {have} 字节就没有数据了（文件 {size} 字节）")
        data = data[:size - have]
        parts.append(data)
        have += len(data)
    return b"".join(parts), size, True


def _split_lines(data: bytes, whole: bool) -> list[str]:
    lines = data.decode("utf-8", "replace").split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    if not whole and lines:
        lines.pop(0)    # 从中间读起：第一行不完整
    return lines


def _pos_int(name: str, v) -> None:
    if v is not None and (isinstance(v, bool) or not isinstance(v, int) or v < 1):
        raise StickError("bad_args", f"{name} 要是正整数")


def log_boot(c: Client, boot: int, tail: Optional[int] = None, out: Optional[str] = None,
             head: Optional[int] = None, grep: Optional[str] = None, started: bool = True) -> dict:
    """取某次开机的黑匣子日志。boot > 0 按编号；≤ 0 相对当前这次（0 = 当前，没有当前文件就是最新的；-1 = 上一次）。
    给 tail 只取最后 tail 行（从文件尾往前读）；给 head 只取开头 head 行（从头读，够了就停）；两个只能给一个。
    给 grep 只要含这个关键字的行（不分大小写；读整个文件），matched 是命中行数，再按 head / tail 截；都没给时最多回
    最后 200 行（truncated）。不给 tail / head / grep 时 512 KB 以内全部放进 lines；更大的存 out/logs/<文件名>
    （给 out 就存到那里，是目录就存到它下面），lines 只放最后 200 行并标 truncated。
    started 时带 started_at 与 started_from（同 log_boots）。"""
    if isinstance(boot, bool) or not isinstance(boot, int):
        raise StickError("bad_args", "boot 要是整数")
    _pos_int("tail", tail)
    _pos_int("head", head)
    if tail is not None and head is not None:
        raise StickError("bad_args", "tail 与 head 只能给一个")
    if grep is not None and (not isinstance(grep, str) or not grep.strip()):
        raise StickError("bad_args", "grep 要是非空的关键字")
    lst = _list_boots(c)
    b = _resolve_boot(lst, boot)
    if grep is not None:
        data, size, whole = _log_read(c, b["path"], b.get("size"))
    else:
        data, size, whole = _log_read(c, b["path"], b.get("size"), tail, head)
    res = {"ok": True, "n": b["n"], "name": b["name"], "path": b["path"], "build": b["build"],
           "reason": b["reason"], "cause": b.get("cause"), "ended": b["ended"], "ended_cause": b.get("ended_cause"),
           "size": b.get("size") if head is not None else size}
    if started:
        tz, tzinfo, epoch = device_tz(c)
        info = lst.get("_info") or {}
        up = info.get("uptime_ms") if isinstance(info.get("uptime_ms"), int) else None
        cur = b["n"] == lst.get("current")
        head_text = data[:CALIB_SCAN].decode("utf-8", "replace") if whole else None   # 已经从头读了就不再读
        t, src = _boot_started(c, b, tz, epoch, up, cur, head_text)
        tb = dict(b)
        _put_times(tb, t, src, tz)
        res.update({k: tb[k] for k in ("started_at", "started_from", "modified_at")})
        res["tz"] = _tz_notes(tzinfo, {src})
    lines = _split_lines(data, whole)
    if grep is not None:
        key = grep.lower()
        lines = [x for x in lines if key in x.lower()]
        res["grep"] = grep
        res["matched"] = len(lines)
        if head is not None:
            res["lines"] = lines[:head]
        elif tail is not None:
            res["lines"] = lines[-tail:]
        else:
            res["lines"] = lines[-LOG_KEEP_LINES:]
            if len(lines) > LOG_KEEP_LINES:
                res["truncated"] = True
        return res
    if head is not None:
        res["lines"] = lines[:head]
        return res
    if tail is not None:
        res["lines"] = lines[-tail:]
        return res
    if out is None and size <= LOG_INLINE_MAX:
        res["lines"] = lines
        return res
    if out:
        p = Path(out)
        if p.is_dir():
            p = p / b["name"]
    else:
        p = out_dir() / "logs" / b["name"]
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)
    res["saved"] = rel(p)
    if len(lines) > LOG_KEEP_LINES:
        res["lines"] = lines[-LOG_KEEP_LINES:]
        res["truncated"] = True
    else:
        res["lines"] = lines
    return res


FONT = "cjk.ttf"
FONTS_OLD = ("cjk14.bin", "cjk20.bin")   # 改用 tiny_ttf 前的 lv_binfont 字库，推新字库时顺手删掉


def fonts_push(c: Client, src_dir: Optional[str] = None) -> dict:
    """推 out/fonts/cjk.ttf 到 /fonts/，删掉旧的 cjk14.bin、cjk20.bin；开机才载入，重启后生效。"""
    d = Path(src_dir) if src_dir else out_dir() / "fonts"
    src = d / FONT
    if not src.is_file():
        raise StickError("not_found", f"{rel(d)} 下缺 {FONT}：先 "
                         "uv run --with fonttools python tools/gen_appfont.py")
    size = src.stat().st_size
    if size > FILE_MAX:
        raise StickError("too_large", f"{FONT} {size} 字节，超过 2 MB")
    c.fs_put(f"/fonts/{FONT}", src)
    removed = []
    for f in FONTS_OLD:
        try:
            c.fs_delete(f"/fonts/{f}")
        except StickError as e:
            if e.code != "not_found":
                raise
            continue
        removed.append(f)
    return {"ok": True, "files": [{"name": FONT, "size": size}], "removed": removed,
            "reboot_needed": True, "note": "字库开机载入：stick reboot 后生效"}


_ = ROOT
