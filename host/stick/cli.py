"""stick 命令行。人看的输出默认；--json 输出一行 JSON（含 ok），给 Agent。失败退出码 1。"""
from __future__ import annotations

import argparse
import importlib
import json
import time
import sys
import unicodedata
from typing import Callable, Optional

from . import builds, devices, discover, ops
from .client import Client, StickError

EPILOG = "协议见 docs/interfaces.md；用法见 host/README.md。"


# ---- 设备连接 ----
def make_connect(args) -> Callable[[], Client]:
    return ops.make_connect(args.device, args.url, args.key)


# ---- 输出 ----
class Out:
    def __init__(self, as_json: bool):
        self.json = as_json

    def progress(self, msg: str) -> None:
        if not self.json:
            print(msg, file=sys.stderr, flush=True)

    def emit(self, res: dict, human: Optional[Callable[[dict], str]] = None) -> int:
        ok = bool(res.get("ok"))
        if self.json:
            print(json.dumps(res, ensure_ascii=False))
        else:
            text = human(res) if human else _default_human(res)
            if text:
                print(text)
        return 0 if ok else 1


def _default_human(res: dict) -> str:
    if not res.get("ok"):
        return f"失败：{res.get('error')} {res.get('message', '')}".strip()
    rest = {k: v for k, v in res.items() if k != "ok"}
    return "完成" + ("：" + json.dumps(rest, ensure_ascii=False) if rest else "")


def _kb(n) -> str:
    return f"{n / 1024:.0f} KB" if n is not None else "-"


def h_build(r: dict) -> str:
    return (f"{r['project']} {r['version']}  build {r['build']}\n"
            f"大小 {_kb(r['size'])}，{r['partition']} 分区剩 {r['free_pct']}%  ·  归档 {r['dir']}"
            + ("" if r.get("elf_sha_match", True) else "\n注意：ELF 哈希与镜像里的构建号不一致"))


def h_info(r: dict) -> str:
    fw, ota, wifi = r.get("fw", {}), r.get("ota", {}), r.get("wifi", {})
    known = f"  记住 {wifi['known']} 个网络" if wifi.get("known") else ""
    lines = [f"{r.get('id')}  {r.get('mode')}  {fw.get('project')} {fw.get('version')}  build {fw.get('build')}",
             f"IP {wifi.get('ip')}  {wifi.get('ssid')} {wifi.get('rssi')} dBm"
             f"{'  配网中' if wifi.get('provisioning') else ''}"
             f"{known}  ·  运行 {r.get('uptime_ms', 0) // 1000} 秒"
             f"  ·  上次重启 {r.get('reset_reason')}",
             f"内存 {_kb(r.get('heap', {}).get('internal_free'))} 内部 / {_kb(r.get('heap', {}).get('psram_free'))} PSRAM"
             f"  ·  {'已配对' if r.get('paired') else '未配对'}"]
    st = ota.get("state")
    lines.append(f"运行 {ota.get('running')}（{st}）  引导 {ota.get('boot')}"
                 + (f"  待确认剩 {ota.get('confirm_left_s')} 秒" if st == "pending" else ""))
    for s in ota.get("slots", []):
        if s.get("state") == "empty":
            lines.append(f"  {s['label']:<9} 空")
        else:
            lines.append(f"  {s['label']:<9} {s.get('project')} {s.get('version')}  {s.get('build')}  {s.get('state')}")
    last = ota.get("last") or {}
    if last.get("result") not in (None, "none"):
        lines.append(f"上次更新 {last.get('result')} {last.get('build', '')} {last.get('detail', '')}".rstrip())
    if ota.get("sign_key"):
        lines.append(f"签名密钥 {ops.sign_key_label(ota['sign_key'])}")
    if isinstance(r.get("sd"), dict):
        lines.append(sd_line(r["sd"]))
    cr = r.get("crash") or {}
    if cr.get("present"):
        lines.append(f"有崩溃转储：{cr.get('task')} pc {cr.get('pc')}（stick crash --decode）")
    return "\n".join(lines)


SD_REASONS = {"no_card": "没插", "not_fat": "不是 FAT（不会自动格式化）", "io_error": "读写出错，下次访问重挂"}


def sd_line(sd: dict) -> str:
    """/v1/info 的 sd 段 → 一行：TF 卡 SDHC/SDXC 4.03 GB · 已用 x / y，或 TF 卡 没插（或原因）。"""
    if not sd.get("present"):
        why = sd.get("reason") or "no_card"
        return f"TF 卡 {SD_REASONS.get(why, why)}"
    total = ops.fmt_size(sd.get("total"))
    return f"TF 卡 {sd.get('kind') or '-'} {total} · 已用 {ops.fmt_size(sd.get('used'))} / {total}"


def h_status(r: dict) -> str:
    lines = ["当前："] + [f"  {a['id']}  {a.get('detail', '')}{'  ' + str(a['value']) if a.get('value', -1) != -1 else ''}"
                         for a in r.get("active", [])]
    if r.get("recent"):
        lines.append("最近事件：")
        lines += [f"  {e.get('t_ms', 0) / 1000:8.1f}s  {e['id']}  {e.get('detail', '')}"
                  + (f"（{e['note']}）" if e.get("note") else "") for e in r["recent"]]
    return "\n".join(lines)


def h_deploy(r: dict) -> str:
    if r.get("ok"):
        if r["target"] == "rescue":
            return f"恢复固件已写入：{r['build']}（{r.get('seconds')} 秒）"
        tail = "已确认" if r.get("confirmed") else f"未确认，剩 {r.get('confirm_left_s')} 秒自动回滚"
        s = f"内核 {r['version']} {r['build']} 已上线 {r.get('slot')}，{tail}（{r.get('seconds')} 秒）"
        t = r.get("tz") or {}
        if t.get("changed"):
            s += f"\n时区已按本机改为 {t.get('zone') or t.get('tz')}"
        elif t.get("error"):
            s += f"\n时区没同步：{t['error']} {t.get('message', '')}"
        return s
    lines = [f"失败：{r.get('error')}  {r.get('message', '')}"]
    if r.get("ota_last"):
        lines.append(f"设备记录：{r['ota_last']}")
    if r.get("running"):
        lines.append(f"现在运行 {r['running']}")
    for t in r.get("logs", [])[-15:]:
        lines.append("  " + t)
    return "\n".join(lines)


def h_ls(r: dict) -> str:
    if not r["devices"]:
        return "没找到设备"
    return "\n".join(f"{d['id']:<14} {d.get('mode') or '-':<7} {d.get('ver') or '-':<8} {d.get('build') or '-':<17} "
                     f"{d.get('ip') or '-':<15} {'已配对' if d.get('paired') else '未配对'}"
                     f"{'' if d.get('online') else '  离线'}" for d in r["devices"])


# ---- 命令 ----
def cmd_build(a, out):
    return out.emit(builds.build(a.target), h_build)


def cmd_keygen(a, out):
    return out.emit(builds.keygen(), lambda r: f"已生成固件签名密钥 {r['path']}（RSA-{r['bits']}）。"
                    "它不进 git；另存一份备份，丢了只能 USB 重刷恢复固件")


def h_release(r: dict) -> str:
    lines = [f"发布包 {r['version']}（{r['channel']}{'' if r['verified'] else '，未在真机验证'}）  内核 {r['kernel']}  "
             f"恢复固件 {r['rescue']}",
             f"签名密钥摘要 {r['key_digest'][:16]}…"]
    for f in r["files"]:
        lines.append(f"  0x{f['offset']:06X}  {f['name']:<20} {_kb(f['size']):>9}")
    st = r.get("storage")
    if st:
        lines.append(f"存储区：{st['files']} 个文件，网页 {st['www']}，应用 {'、'.join(st['apps']) or '无'}，"
                     f"宏 {'、'.join(st['macros']) or '无'}")
    else:
        lines.append("没有存储区镜像：全新安装后设备上没有网页、完整字库与应用")
    lines.append(f"目录 {r['dir']}  ·  最新版指针 {r['latest']}")
    return "\n".join(lines)


def cmd_release(a, out):
    from . import release
    r = release.make(kernel=a.kernel, rescue=a.rescue, out=a.out, storage=not a.no_storage, channel=a.channel,
                     verified=a.verified, build=a.build, progress=out.progress)
    return out.emit(r, h_release)


def cmd_deploy(a, out):
    r = ops.deploy(make_connect(a), target=a.target, image=a.image, build=not a.no_build,
                   confirm=not a.no_confirm, timeout=a.timeout, settle=a.settle, progress=out.progress)
    return out.emit(r, h_deploy)


def cmd_ls(a, out):
    found = {d["id"]: dict(d, online=True) for d in discover.browse(a.timeout)}
    for dev_id, e in devices.load()["devices"].items():
        d = found.setdefault(dev_id, {"id": dev_id, "ip": e.get("last_ip"), "online": False})
        d["paired"] = True
    return out.emit({"ok": True, "devices": sorted(found.values(), key=lambda d: d["id"])}, h_ls)


def cmd_info(a, out):
    r = make_connect(a)().info()
    if a.latest:
        r["firmware"] = ops.firmware_latest(r)
    return out.emit(r, lambda r: h_info(r) + (("\n" + h_latest(r["firmware"])) if a.latest else ""))


def h_latest(f: dict) -> str:
    rel_, arch = f.get("release"), f.get("archive")
    lines = ["固件是不是最新："]
    if rel_:
        verdict = {True: "是（与官网发布包一致）", False: "不是（与官网发布包不同）", None: "比不了"}[f.get("latest")]
        lines.append(f"  官网发布包 {rel_.get('version')}  内核 {str(rel_.get('kernel'))[:8]}  "
                     f"恢复 {str(rel_.get('rescue'))[:8]}  →  {verdict}")
    else:
        lines.append(f"  官网发布包取不到：{f.get('release_error', '')}")
    if arch:
        lines.append(f"  本机归档最近构建  内核 {str(arch.get('kernel'))[:8]}  恢复 {str(arch.get('rescue'))[:8]}  →  "
                     + ("一致" if f.get("same_as_archive") else "不一致" if f.get("same_as_archive") is False else "比不了"))
    return "\n".join(lines)


def cmd_status(a, out):
    return out.emit(ops.status(make_connect(a)()), h_status)


ENDED = {"running": "运行中", "poweron": "断电", "panic": "崩溃", "sw": "软件重启", "brownout": "欠压"}
CAUSES = {"ota": "OTA 更新", "switch": "切固件", "rollback": "回滚", "unconfirmed": "没确认自动回滚",
          "crash_loop": "连续崩溃保护", "net": "网络请求重启", "console": "串口命令", "usb": "换 USB 模式",
          "crash_test": "崩溃演练"}


def ended_text(e: Optional[str], cause: Optional[str] = None) -> str:
    """结束方式（下一次开机的重启原因，基础原因 + 可选的发起方）→ 中文。旧写法 sw_ota 这类也认。"""
    if e is None:
        return "未知"
    if cause is None:
        e, cause = ops.split_reason(e)
    base = "看门狗" if e.endswith("wdt") else ENDED.get(e, e)
    return f"{base}（{CAUSES.get(cause, cause)}）" if cause else base


def h_boots(r: dict) -> str:
    if not r.get("boots"):
        return r.get("note") or "没有开机日志"
    rows = [("编号", "开机时刻", "构建", "大小", "开机原因", "结束方式")]
    def ended(b: dict) -> str:
        gap = b.get("unlogged_after")
        return f"未知（之后 {gap} 次开机没有日志）" if gap else ended_text(b.get("ended"), b.get("ended_cause"))

    def started(b: dict) -> str:
        s = b.get("started_at")
        if not s:
            return "-"
        s = s[5:16].replace("T", " ")           # MM-DD HH:MM（时区见下方）
        return s + ("?" if b.get("started_from") in ("calib_old", "mtime") else "")

    rows += [(f"{b['n']:06d}", started(b), b["build"], ops.fmt_size(b.get("size")),
              b["reason"] + (f"_{b['cause']}" if b.get("cause") else ""), ended(b))
             for b in r["boots"]]
    ws = [max(_width(row[i]) for row in rows) for i in range(len(rows[0]))]
    lines = ["  ".join(_pad(x, w) for x, w in zip(row, ws)).rstrip() for row in rows]
    tz = r.get("tz") or {}
    if tz:
        lines.append(f"开机时刻按设备时区 {tz.get('zone') or ''} UTC{tz.get('offset')}".replace("  ", " ")
                     + ("；带 ? 的是推算：" + tz["note"] if tz.get("note") else ""))
    if r.get("note"):
        lines.append(r["note"])
    return "\n".join(lines)


def h_boot(r: dict) -> str:
    lines = list(r.get("lines", []))
    if r.get("grep") is not None:
        lines.append(f"（含「{r['grep']}」的 {r.get('matched')} 行" + ("，这里只列最后 200 行）" if r.get("truncated") else "）"))
    if r.get("saved"):
        lines.append(f"（{r['name']} {ops.fmt_size(r['size'])} → {r['saved']}"
                     + (f"，这里只列最后 {len(r['lines'])} 行）" if r.get("truncated") else "）"))
    return "\n".join(lines)


def cmd_logs(a, out):
    if a.boot is not None or a.boots:
        if a.follow:
            raise StickError("bad_args", "--boot / --boots 不能和 -f 一起用")
        if a.boot is not None and a.boots:
            raise StickError("bad_args", "--boot 与 --boots 只能给一个")
        if a.since is not None or a.max is not None:
            raise StickError("bad_args", "--since / --max 只用于实时日志，不能和 --boot / --boots 一起用")
        if a.boots and (a.tail is not None or a.head is not None or a.grep is not None):
            raise StickError("bad_args", "--tail / --head / --grep 要和 --boot 一起用（--boots 用 --limit）")
        if a.boot is not None and a.limit is not None:
            raise StickError("bad_args", "--limit 要和 --boots 一起用")
        c = make_connect(a)()
        if a.boots:
            return out.emit(ops.log_boots(c, limit=ops.BOOTS_LIMIT if a.limit is None else (a.limit or None)), h_boots)
        return out.emit(ops.log_boot(c, a.boot, tail=a.tail, head=a.head, grep=a.grep), h_boot)
    if a.tail is not None or a.head is not None or a.grep is not None or a.limit is not None:
        raise StickError("bad_args", "--tail / --head / --grep 要和 --boot 一起用，--limit 和 --boots（实时日志用 --max）")
    c = make_connect(a)()
    if not a.follow:
        r = c.logs(since=a.since, max_lines=a.max)
        return out.emit(r, lambda r: "\n".join(x["text"] for x in r["lines"]))
    try:
        for x in ops.follow_logs(c, since=a.since):
            if out.json:
                print(json.dumps(x, ensure_ascii=False), flush=True)
            else:
                print(x["text"], flush=True)
    except KeyboardInterrupt:
        pass
    return 0


def cmd_snap(a, out):
    r = ops.snap(make_connect(a)(), a.path)
    return out.emit(r, lambda r: f"截屏 {r['width']}×{r['height']} → {r['path']}")


def cmd_crash(a, out):
    r = ops.crash(make_connect(a)(), decode=a.decode, elf=a.elf, delete=a.delete)

    def h(r):
        if not r.get("present"):
            return "没有崩溃转储"
        s = f"崩溃转储 {r['size']} 字节 → {r['path']}（构建 {r.get('build') or '未知'}）"
        return s + ("\n" + r["decode"] if r.get("decode") else "")

    return out.emit(r, h)


def _simple(method: str, done: str):
    def run(a, out):
        return out.emit(ops.simple(make_connect(a)(), method), lambda r: done)

    return run


def h_wifi(r: dict) -> str:
    nets = r.get("networks") or []
    if not nets:
        return "没有记住的网络（设备要配网：按住 BOOT 5 秒，手机连设备热点打开 192.168.4.1）"
    lines = []
    for n in nets:
        cur = n["ssid"] == r.get("current")
        when = time.strftime("%m-%d %H:%M", time.localtime(n["last_ok"])) if n.get("last_ok") else "—"
        ch = f"信道 {n['channel']}" if n.get("channel") else ""
        lines.append(f"{'●' if cur else ' '} {n['ssid']:<24} 上次 {when:<11} {ch}")
    lines.append(f"记住 {len(nets)} / {r.get('max', 3)} 个；● 正连着")
    return "\n".join(lines)


def cmd_wifi(a, out):
    return out.emit(make_connect(a)().wifi_list(), h_wifi)


def cmd_wifi_forget(a, out):
    r = make_connect(a)().wifi_forget(a.ssid)
    r.setdefault("ok", True)
    return out.emit(r, lambda r: f"已忘记 {a.ssid}" if a.ssid else "已清 Wi-Fi，设备进配网")


def cmd_boot(a, out):
    r = ops.boot(make_connect(a), a.target, progress=out.progress)
    return out.emit(r, lambda r: (f"已切到 {r['mode']}（{r['running']}，构建 {r['build'][:8]}）" if r["ok"]
                                  else f"没切成：{r.get('message', '')}") + (f"\n{r['note']}" if r.get("note") else ""))


def cmd_pair(a, out):
    if not a.wifi:
        if a.name is not None:
            raise StickError("bad_args", "--name 只和 --wifi 一起用")
        r = ops.pair(a.port)
        return out.emit(r, lambda r: f"已配对 {r['id']}（{r['mode']} {r.get('version')}，IP {r.get('ip') or '未联网'}）")
    if a.port:
        raise StickError("bad_args", "--port 是 USB 串口配对用的，不和 --wifi 一起用")
    from . import webops

    def say(msg: str) -> None:   # 要人去按 BOOT：--json 时也打到 stderr
        print(msg, file=sys.stderr, flush=True)

    url = webops.find_url(a.device, a.url)
    r = webops.pair_wifi(url, a.name, progress=say)
    return out.emit(r, lambda r: f"已配对 {r['id']}（经 Wi-Fi，{r['mode']} {r.get('version')}，{r['url']}）")


# ---- 设备网页（docs/web.md 第 5、10 节） ----
def cmd_www_build(a, out):
    from . import webops

    r = webops.www_build(progress=out.progress)
    return out.emit(r, lambda r: f"设备网页 {r.get('version')}：{r['files']} 个文件，gzip 后 {ops.fmt_size(r['gz'])}"
                                 f"（原 {ops.fmt_size(r['size'])}）→ {r['dir']}（{r['seconds']} 秒）")


def cmd_www_push(a, out):
    from . import webops

    r = webops.www_push(make_connect(a)(), a.dir, progress=out.progress)
    return out.emit(r, lambda r: f"已推设备网页 {r.get('version')}：{r['uploaded']} 个文件 {ops.fmt_size(r['bytes'])}"
                                 f"（{r['seconds']} 秒）" + (f"，删掉旧的 {', '.join(r['deleted'])}" if r["deleted"] else ""))


def h_www_status(r: dict) -> str:
    loc, dev = r.get("local"), r.get("device")
    lines = [f"本地 {loc['version']}（{loc['files']} 个文件，{ops.fmt_size(loc['gz'])}，{loc.get('built') or '-'}）"
             if loc else f"本地 没有构建（{r.get('local_error')}）",
             f"设备 {dev.get('version')}（api {dev.get('api')}）" if dev else "设备 没装设备网页"]
    if r.get("note"):
        lines.append(r["note"])
    elif loc:
        lines.append("一致" if r.get("same") else "不一致：stick www push")
    return "\n".join(lines)


def cmd_www_status(a, out):
    from . import webops

    return out.emit(webops.www_status(make_connect(a)(), a.dir), h_www_status)


# ---- 宏（docs/web.md 第 7、10 节） ----
def h_macro_ls(r: dict) -> str:
    lines = []

    def group(title: str, items) -> None:
        if items is None:
            lines.append(f"{title}：读不了（{r.get('sd_error')}）")
            return
        lines.append(f"{title}：" + ("" if items else "没有"))
        for it in items:
            mark = "● " if it.get("current") else "  "
            if it.get("error"):
                lines.append(f"{mark}{it['name']}  有错：{it['error']}")
                continue
            info = (("手柄  " if it.get("kind") == "gamepad" else "键盘  " if r.get("kind") is None else "")
                    + f"{'LOOP' if it.get('mode') == 'loop' else '单次'}  {it.get('steps')} 步"
                    + (f"（展开 {it['expanded']}）" if it.get("expanded") not in (None, it.get("steps")) else "")
                    + f"  rev {it.get('rev') if it.get('rev') is not None else '-'}"
                    + (f"  {it['author']}" if it.get("author") else ""))
            lines.append(f"{mark}{_pad(it['name'], 24)}  {info}")

    if r.get("kind"):
        lines.append(f"USB 模式 {r.get('usb')}：只列{'手柄宏' if r['kind'] == 'gamepad' else '键盘宏'}"
                     + (f"（另有 {r['hidden']} 个{'键盘宏' if r['kind'] == 'gamepad' else '手柄宏'}，--all 全列）" if r.get("hidden") else ""))
    group("设备", r.get("fs"))
    group("TF 卡", r.get("sd"))
    pl = r.get("player") or {}
    if not pl.get("installed"):
        state = "没装（stick push apps/macro）"
    elif not pl.get("running"):
        state = "没在跑" + (f"（当前应用 {pl['app']}）" if pl.get("app") else "")
    else:
        mon = pl.get("monitor") or {}
        state = {"running": "正在跑", "done": "完成", "stopped": "已停", "error": "出错"}.get(mon.get("state"), "就绪")
        state += "".join(f"  {mon[k]}" for k in ("line1", "line2") if mon.get(k))
    lines.append(f"● 当前宏；播放器 {state}")
    return "\n".join(lines)


def cmd_macro_ls(a, out):
    from . import webops

    return out.emit(webops.macro_ls(make_connect(a)(), all_kinds=getattr(a, "all", False)), h_macro_ls)


def cmd_macro_get(a, out):
    from . import webops

    r = webops.macro_get(make_connect(a)(), a.name, sd=a.sd, out=a.out)
    return out.emit(r, lambda r: (f"已存 {r['saved']}" if r.get("saved")
                                  else json.dumps(r["doc"], ensure_ascii=False, indent=2))
                    + ("\n有错：" + "；".join(r["errors"]) if r.get("errors") else "")
                    + (f"\n{r['note']}" if r.get("note") else ""))


def cmd_macro_put(a, out):
    from . import webops

    r = webops.macro_put(make_connect(a)(), file=a.file, sd=a.sd, name=a.name, force=a.force)
    return out.emit(r, lambda r: f"{'已更新' if r['replaced'] else '已上传'} {r['name']} → "
                                 f"{'TF 卡' if r['where'] == 'sd' else '设备'} {r['path']}，rev {r['rev']}，"
                                 f"{r['steps']} 步（展开 {r['expanded']}），{r['size']} 字节"
                                 + ("；本地文件 rev 已改" if r.get("local_rev") else "")
                                 + ("；播放器已重新载入" if r.get("reloaded") else "")
                                 + (f"\n{r['note']}" if r.get("note") else ""))


def cmd_macro_rm(a, out):
    from . import webops

    r = webops.macro_rm(make_connect(a)(), a.name, sd=a.sd)
    return out.emit(r, lambda r: f"已删 {r['path']}" + (f"\n{r['note']}" if r.get("note") else ""))


def _macro_done(r: dict, what: str) -> str:
    s = what
    if r.get("player_started"):
        s += "（先启动了宏播放器" + (f"，停掉了 {r['stopped_app']}" if r.get("stopped_app") else "") + "）"
    if r.get("note"):
        s += "\n" + r["note"]
    return s


def cmd_macro_select(a, out):
    from . import webops

    r = webops.macro_select(make_connect(a)(), a.name, sd=a.sd)
    return out.emit(r, lambda r: _macro_done(r, f"当前宏：{r['name']}（{'TF 卡' if r['where'] == 'sd' else '设备'}）"))


def cmd_macro_run(a, out):
    from . import webops

    r = webops.macro_run(make_connect(a)(), a.name, sd=a.sd, rounds=a.rounds)
    ev = r.get("event") or {}

    def h(r):
        if ev.get("already"):
            return _macro_done(r, f"{ev.get('name')} 已经在跑")
        rounds = f"跑 {a.rounds} 轮" if a.rounds else ""
        what = (f"试运行 {r['name']}（{rounds or '按 once 跑一遍'}）" if r["trial"]
                else f"开始跑 {r.get('name') or '当前宏'}"
                + (f"（{rounds or ('LOOP' if ev.get('mode') == 'loop' else '单次')}）" if ev or rounds else ""))
        return _macro_done(r, what + (f"，{ev['total']} 步" if ev.get("total") is not None else "")
                           + "；停：stick macro stop 或单击 BOOT")
    return out.emit(r, h)


def cmd_macro_plan(a, out):
    from . import webops

    r = webops.macro_plan(make_connect(a)(), a.name, sd=a.sd, file=a.file, trace=a.trace)

    def h(r):
        mode = "LOOP" if r.get("mode") == "loop" else "单次"
        est = f"，一轮约 {r['est_ms'] / 1000:.1f} 秒" if r.get("est_ms") else ""
        lines = [f"试走 {r.get('name') or a.file or '宏'}（{mode}）：{r.get('objects', '?')} 个步骤对象，"
                 f"展开后一轮 {r.get('total', '?')} 步{est}。没有按键"]
        lines += [f"  {t}" for t in r.get("trace") or []]
        if r.get("trace_cut"):
            lines.append("  …（事件放不下，后面的步骤没带回）")
        return _macro_done(r, "\n".join(lines))
    return out.emit(r, h)


def cmd_macro_stop(a, out):
    from . import webops

    r = webops.macro_stop(make_connect(a)())
    return out.emit(r, lambda r: r.get("note") or ("已停" if r.get("was_running") else "本来就没在跑宏")
                    + ("" if r.get("confirmed") else "（没收到播放器的回音）"))


def cmd_usb_flash(a, out):
    r = ops.usb_flash(a.port, do_pair=not a.no_pair, build=a.build)
    return out.emit(r, lambda r: f"恢复固件已烧进 {r['port']}"
                    + (f"，已配对 {r['pair']['id']}" if r.get("pair") else ""))


def cmd_fake(a, out):
    from . import fake
    from .client import new_key

    key = bytes.fromhex(a.key) if a.key else new_key()
    if not out.json:
        print(f"假设备 {a.id} 在 http://127.0.0.1:{a.port}  密钥 {key.hex()}", flush=True)
        print(f"试：stick --url http://127.0.0.1:{a.port} --key {key.hex()} info", flush=True)
    else:
        print(json.dumps({"ok": True, "url": f"http://127.0.0.1:{a.port}", "key": key.hex(), "id": a.id}), flush=True)
    fake.serve(a.port, key, a.id, a.behavior, a.reboot_delay, a.confirm_timeout, pair_auto=a.pair_auto)
    return 0


# ---- HID ----
def _read_arg(s: str) -> str:
    """@文件 读文件，- 读标准输入，其它原样。"""
    if s == "-":
        return sys.stdin.read()
    if s.startswith("@"):
        with open(s[1:], encoding="utf-8") as f:
            return f.read()
    return s


def _held_text(h: dict) -> str:
    from . import hidtl

    names = {v: k for k, v in hidtl.KEYS.items()}
    media = {v: k for k, v in hidtl.MEDIA.items()}
    parts = [names.get(k, f"0x{k:02X}") for k in h.get("keys") or []]
    btn = int(h.get("buttons") or 0)
    parts += [f"鼠标 {n}" for n, bit in hidtl.BUTTONS.items() if btn & bit]
    if btn & ~sum(hidtl.BUTTONS.values()):
        parts.append(f"鼠标键位 0x{btn:02X}")
    cons = int(h.get("consumer") or 0)
    if cons:
        parts.append("多媒体 " + media.get(cons, f"0x{cons:03X}"))
    return " ".join(parts) or "无"


def h_hid(r: dict) -> str:
    st = r.get("stopped")
    lines = [f"USB {r.get('usb')}  {'已枚举' if r.get('mounted') else '未枚举'}  "
             f"{'已解锁 剩 ' + str(r.get('armed_left_s')) + ' 秒' if r.get('armed') else '已上锁'}  "
             f"应用来源{'开' if r.get('app_allowed') else '关'}  队列 {r.get('queue')}  已发 {r.get('sent')}"]
    if isinstance(r.get("held"), dict):
        lines.append("按住：" + _held_text(r["held"]))
    b = r.get("batch")
    if b:
        lines.append(f"执行中：批次 {b.get('seq')}" + (f"（{b['tag']}）" if b.get("tag") else "")
                     + f"  {b.get('done')}/{b.get('count')}")
    if st:
        lines.append(f"上次急停：{st.get('why')}（{st.get('ms')} ms）")
    return "\n".join(lines)


def cmd_hid(a, out):
    return out.emit(ops.hid_state(make_connect(a)()), h_hid)


def _others_text(r: dict) -> str:
    return "、".join(r.get("others") or [])


def h_hid_arm(r: dict) -> str:
    s = f"已解锁，剩 {r.get('armed_left_s')} 秒" + ("" if r.get("arm_sent") else "（剩余已够，没有改短）")
    others = [h for h in r.get("holders") or [] if h != r.get("holder")]
    return s + (f"；共用租约里还有 {'、'.join(others)} 在用" if others else "")


def cmd_hid_arm(a, out):
    return out.emit(ops.hid_arm_shared(make_connect(a)(), a.seconds, "cli"), h_hid_arm)


def cmd_hid_disarm(a, out):
    return out.emit(ops.hid_disarm(make_connect(a)()), lambda r: "已急停并上锁" + (
        "；设备上应用的 HID 已暂停：长按 BOOT 约 1 秒恢复（单击也能恢复，但会同时运行当前宏），"
        "或 stick start 那个应用（如 macro）" if r.get("app_paused") else ""))


def h_hid_lock(r: dict) -> str:
    if not r.get("locked"):
        rel = " ".join(r.get("released") or [])
        return (f"还有 {_others_text(r)} 在用，没上锁" + (f"；已松开自己按的 {rel}" if rel else "")
                + (f"（松开失败：{r['release_error']}）" if r.get("release_error") else "")
                + "。要强制上锁加 --force（它们按着的键也会松开）")
    return ("已松开并上锁" + ("（旧固件：用的是急停）" if r.get("fallback") else "")
            + (f"；强制：{_others_text(r)} 按着的键也松开了" if r.get("forced") else ""))


def cmd_hid_lock(a, out):
    return out.emit(ops.hid_lock_shared(make_connect(a)(), "cli", force=a.force), h_hid_lock)


def h_hid_holds(r: dict) -> str:
    head = f"{r['device']}  {'已解锁 剩 ' + str(r.get('armed_left_s')) + ' 秒' if r.get('armed') else '已上锁'}"
    if not r["holds"]:
        return head + "\n没有程序登记借用（共用租约）"
    rows = [f"  {h['holder']}  " + (f"进程 {h['pid']}" if h.get("pid") is not None else "一次性")
            + ("  独占" if h.get("mode") == "exclusive" else "") + f"  登记剩 {h['left_s']} 秒"
            + (f"  按着 {' '.join(h['held_names'])}" if h.get("held_names") else "") for h in r["holds"]]
    return "\n".join([head, f"{len(rows)} 个程序在借用："] + rows)


def cmd_hid_holds(a, out):
    return out.emit(ops.hid_holds(make_connect(a)()), h_hid_holds)


def cmd_hid_send(a, out):
    r = ops.hid_send_shared(make_connect(a)(), _read_arg(a.actions), "cli", wait=a.wait, tag=a.tag,
                            extended=getattr(a, "extended", False))
    return out.emit(r, lambda r: f"已入队 {r.get('queued')} 个动作（批次 {r.get('seq')}）"
                    + ("" if "done" not in r else ("，已发完" if r["done"] else "，规划结束后 10 秒内没发完"))
                    + (f"，实际执行 {r['executed']} 项" if "executed" in r else "")
                    + (f"，丢弃 {r['dropped']} 项" if r.get("dropped") else "")
                    + (f"\n注意：{r['warning']}" if r.get("warning") else ""))


def cmd_hid_release(a, out):
    r = ops.hid_release_all_shared(make_connect(a)(), "cli")
    return out.emit(r, lambda r: f"已排入松开全部（键、鼠标键、多媒体键；批次 {r.get('seq')}）"
                    + (f"\n注意：{r['warning']}" if r.get("warning") else ""))


def h_hid_check(r: dict) -> str:
    lines = [("通过" if r.get("ok") else "不通过") + f"：收到 {r.get('device_events')} 条本设备输入"]
    lines.append("  " + "  ".join(f"{k['key']}{'✓' if k['ok'] else '✗(' + str(k['down']) + '/' + str(k['up']) + ')'}"
                                  for k in r.get("keys", [])))
    m = r.get("mouse", {})
    lines.append(f"  鼠标 {m.get('events')} 条，净位移 {m.get('net')}，正向 {m.get('dx_pos')}/{m.get('want_pos')}"
                 f" {'✓' if m.get('ok') else '✗'}")
    if r.get("stray_keys"):
        lines.append(f"  多出 {r['stray_keys']} 个不在测试里的按键")
    if r.get("app_paused"):
        lines.append("  设备上应用的 HID 已暂停（旧固件收尾用了急停）：长按 BOOT 约 1 秒恢复，或 stick start macro")
    return "\n".join(lines)


def cmd_hid_check(a, out):
    return out.emit(ops.hid_check(make_connect(a)(), settle=a.settle), h_hid_check)


def h_play(r: dict) -> str:
    s = (f"{r.get('records')} 条记录，{r.get('batches')} 批，规划 {r.get('planned_ms', 0) / 1000:.2f} 秒"
         + (f"，实际 {r.get('elapsed_ms', 0) / 1000:.2f} 秒" if r.get("done") else "，已入队未等完")
         + (f"，续期 {r['renewals']} 次" if r.get("renewals") else "")
         + (f"，实际执行 {r['executed']} 项" if "executed" in r else "")
         + (f"，丢弃 {r['dropped']} 项" if r.get("dropped") else "")
         + ("，已上锁" if r.get("locked") else ""))
    return s + (f"，种子 {r['seed']}" if "seed" in r else "")


def cmd_hid_play(a, out):
    return out.emit(ops.hid_play_file(make_connect(a)(), a.file, wait=not a.no_wait, tag=a.tag,
                                      extended=a.extended, renew=not a.no_renew, lock_after=a.lock_after), h_play)


# ---- 体检与演练 ----
def _width(s: str) -> int:
    return sum(2 if unicodedata.east_asian_width(ch) in "WF" else 1 for ch in s)


def _pad(s: str, n: int) -> str:
    return s + " " * max(0, n - _width(s))


def h_selftest(r: dict) -> str:
    from . import selftest

    if "checks" not in r:   # 出错（StickError）
        return f"失败：{r.get('error')}  {r.get('message', '')}".rstrip()
    rows = [("项目", "结果", "实测值", "阈值")]
    for ch in r["checks"]:
        rows.append((f"{ch['name']} {selftest.LABELS.get(ch['name'], '')}".rstrip(), selftest.mark(ch["ok"]),
                     ch.get("value") or "-", ch.get("limit") or "-"))
    widths = [max(_width(row[i]) for row in rows) for i in range(3)]
    lines = ["  ".join([_pad(row[0], widths[0]), _pad(row[1], widths[1]), _pad(row[2], widths[2]), row[3]]).rstrip()
             for row in rows]
    notes = [f"  {ch['name']}：{ch['detail']}" for ch in r["checks"] if ch.get("detail") and ch["ok"] is not True]
    if notes:
        lines += [""] + notes
    n_fail, n_skip = len(r.get("failed", [])), len(r.get("skipped", []))
    head = "体检通过" if r.get("ok") else "体检不通过"
    parts = [f"{r.get('passed', 0)} 项通过"]
    if n_fail:
        parts.append(f"{n_fail} 项失败（{'、'.join(r['failed'])}）")
    if n_skip:
        parts.append(f"{n_skip} 项跳过")
    tail = f"构建 {r.get('build') or '?'}，用时 {r.get('elapsed_ms', 0) / 1000:.1f} 秒"
    if not r.get("disarmed", True):
        tail += "，结束时 disarm 失败"
    lines.append(f"{head}：{'，'.join(parts)}（{tail}）")
    return "\n".join(lines)


def cmd_selftest(a, out):
    from . import selftest

    r = selftest.run(make_connect(a)(), pointer=not a.no_pointer, quick=a.quick, progress=out.progress)
    return out.emit(r, h_selftest)


def _drills():
    try:
        return importlib.import_module(f"{__package__}.drills")
    except ImportError as e:
        raise StickError("unsupported", f"演练模块 stick.drills 不可用（host/stick/drills.py 还没装上？）：{e}") from e


def h_drill(r: dict) -> str:
    if "name" not in r:
        return f"失败：{r.get('error')}  {r.get('message', '')}".rstrip()
    verdict = "通过" if r.get("ok") else ("没有结论" if r.get("ok") is None else "不通过")
    lines = [f"演练 {r['name']} {verdict}" + (f"：{r['detail']}" if r.get("detail") else "")]
    for k, v in (r.get("observed") or {}).items():
        lines.append(f"  {k}: {v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)}")
    return "\n".join(lines)


def cmd_drill(a, out):
    drills = _drills()
    names = list(getattr(drills, "NAMES", []))
    if names and a.name not in names:
        raise StickError("bad_args", f"没有演练 {a.name!r}，可选：{' '.join(names)}")
    r = drills.run(make_connect(a)(), a.name, minutes=a.minutes, lease=a.lease, progress=out.progress)
    return out.emit(r, h_drill)


def h_tz(r: dict) -> str:
    when = r.get("local") or "未校时"
    head = f"设备时区 {r.get('zone') or '-'}（{r.get('tz')}），设备时间 {when}"
    if "host" in r:
        h = r["host"]
        return head + ("\n与本机一致" if r.get("same") else f"\n本机是 {h.get('zone') or '-'}（{h.get('tz')}），`stick tz` 同步")
    return ("已改为：" if r.get("changed") else "已一致：") + head


def cmd_tz(a, out):
    c = make_connect(a)()
    if a.show:
        return out.emit(ops.tz_show(c), h_tz)
    return out.emit(ops.tz_sync(c, a.zone), h_tz)


def h_lang(r: dict) -> str:
    name = {"zh": "中文", "en": "English"}.get(r.get("lang"), r.get("lang"))
    if "changed" in r:
        return ("已改为 " if r["changed"] else "已经是 ") + name
    return f"界面语言 {name}" + ("" if r.get("chosen") else "（没人选过，按默认）")


def cmd_lang(a, out):
    return out.emit(ops.lang(make_connect(a)(), a.lang), h_lang)


def _idle_text(s: int) -> str:
    return f"{s // 3600} 小时" if s and s % 3600 == 0 else f"{s // 60} 分钟" if s and s % 60 == 0 else f"{s} 秒"


def h_display(r: dict) -> str:
    dim = f"空闲 {_idle_text(r['dim_s'])}调暗到 {min(r['dim_pct'], r['brightness'])}%" if r["dim_s"] else "不调暗"
    off = f"空闲 {_idle_text(r['off_s'])}关背光" if r["off_s"] else "不关背光（常亮）"
    head = ("已改：" if r.get("changed") else "没变：") if "changed" in r else ""
    line = f"{head}亮度 {r['brightness']}%  ·  {dim}  ·  {off}"
    if r.get("style"):
        styles = r.get("styles") or []
        name = next((s.get("name") for s in styles if s.get("id") == r["style"]), r["style"])
        others = "、".join(f"{s.get('id')}（{s.get('name')}）" for s in styles if s.get("id") != r["style"])
        line += f"\n界面风格 {r['style']}（{name}）" + (f"  ·  可选：{others}" if others else "")
    if r.get("lang"):
        line += f"\n界面语言 {r['lang']}（stick lang zh|en 改）"
    return line


def _idle_arg(v: str) -> int:
    """「never」/「0」= 不调暗 / 不关；也认 90、5m、1h。"""
    v = v.strip().lower()
    if v in ("never", "0", "off", "no"):
        return 0
    mult = {"s": 1, "m": 60, "h": 3600}.get(v[-1:], 0)
    try:
        return int(v[:-1]) * mult if mult else int(v)
    except ValueError:
        raise argparse.ArgumentTypeError(f"要是秒数、5m / 1h 或 never：{v}")


def cmd_display(a, out):
    b, dim, off = a.brightness, a.dim, a.off
    if a.always_on:
        dim, off = 0, 0
    if a.default:
        b, dim, off = (ops.DISPLAY_DEFAULT[k] for k in ("brightness", "dim_s", "off_s"))
    return out.emit(ops.display(make_connect(a)(), b, dim, off, a.style), h_display)


def cmd_usb(a, out):
    return out.emit(ops.usb_mode(make_connect(a)(), a.mode), lambda r: f"USB 模式设为 {r['mode']}，重启中：{r['note']}")


def h_pad_state(r: dict) -> str:
    btn = " ".join(r.get("buttons") or []) or "无"
    return (f"手柄 {'已枚举' if r.get('mounted') else '未枚举'}  {'已解锁' if r.get('armed') else '已上锁'}\n"
            f"按着：{btn}  扳机 LT {r.get('lt')} RT {r.get('rt')}\n"
            f"左摇杆 ({r.get('lx')}, {r.get('ly')})  右摇杆 ({r.get('rx')}, {r.get('ry')})\n"
            f"电脑发来：震动 {r.get('rumble')}  玩家灯 {r.get('led')}")


def cmd_pad(a, out):
    from . import pad

    c = make_connect(a)()
    if a.action == "state":
        return out.emit(pad.state(c), h_pad_state)
    recs = pad.build(a.action, a.args, a.hold)
    return out.emit(pad.play(c, recs), lambda r: f"手柄 {a.action}：{h_play(r)}")


def cmd_pad_send(a, out):
    from . import pad

    try:
        acts = json.loads(_read_arg(a.actions))
    except json.JSONDecodeError as e:
        return out.emit({"ok": False, "error": "bad_json", "message": f"动作不是 JSON：{e}"})
    c = make_connect(a)()
    r = pad.send(c, acts, replace=a.replace, fps=a.fps, deadzone=a.deadzone, hold_max=a.hold_max, dry_run=a.dry)

    def human(r: dict) -> str:
        if r.get("dry_run"):
            lines = [f"试走：{r['actions']} 个动作 → {r['records']} 条记录，{r['ms']} 毫秒" + ("，之后一直做下去" if r["until"] else "")]
            for e in r["steps"]:
                rest = "  ".join(f"{k}={v}" for k, v in e.items() if k not in ("t", "ch", "do"))
                lines.append(f"  {e['t']:>6} ms  {e['ch']:<10} {e['do']:<7} {rest}")
            return "\n".join(lines)
        return (f"手柄 {r.get('actions')} 个动作，{r.get('ms')} 毫秒"
                + (f"；最后一个一直做下去，替它续租约最长 {r.get('hold_s'):g} 秒（Ctrl+C 停下并上锁回中）" if r.get("until") else ""))

    code = out.emit(r, human)
    if r.get("until") and not r.get("dry_run"):    # 命令行没有常驻进程：挂着替它续租约，直到 Ctrl+C 或到了最长保持
        try:
            while pad.holding(c) is not None:
                time.sleep(0.2)
        except KeyboardInterrupt:
            pad.release(c)
            ops._quiet_lock(c)
    return code


def h_pad_engine(r: dict) -> str:
    lines = [("通过" if r.get("ok") else "不通过") + f"：引擎验收，XInput 槽 {r.get('slot')}"]
    for x in r.get("results", []):
        rest = {k: v for k, v in x.items() if k not in ("name", "ok") and v not in (None, [], "")}
        lines.append(f"  {'✓' if x['ok'] else '✗'} {x['name']}  " + "  ".join(f"{k}={v}" for k, v in rest.items()))
    return "\n".join(lines)


def cmd_pad_engine(a, out):
    from . import pad

    return out.emit(pad.engine_check(make_connect(a)(), rounds=a.rounds, ramp_s=a.ramp), h_pad_engine)


def h_pad_latency(r: dict) -> str:
    def line(name: str, s) -> str:
        if not s:
            return f"  {name}：没有样本"
        return (f"  {name}：中位 {s['p50_ms']} ms（{s['p50_frames']} 帧）  p95 {s['p95_ms']} ms（{s['p95_frames']} 帧）  "
                f"p99 {s['p99_ms']}  最小 {s['min_ms']}  最大 {s['max_ms']}  共 {s['n']} 次")

    return "\n".join([f"手柄延迟（{r.get('count')} 次，没读到 {r.get('missed')} 次；帧按 60 帧算）",
                      line("发出 → 设备回复", r.get("reply")), line("发出 → 电脑读到", r.get("seen"))])


def cmd_pad_latency(a, out):
    from . import pad

    return out.emit(pad.pad_latency(make_connect(a)(), count=a.count, gap_ms=a.gap), h_pad_latency)


def h_pad_check(r: dict) -> str:
    lines = [("通过" if r.get("ok") else "不通过") + f"：{r.get('passed')}/{r.get('total')} 项，XInput 槽 {r.get('slot')}"]
    bad = [s for s in r.get("steps", []) if not s["ok"]]
    for s in bad:
        lines.append(f"  ✗ {s['step']}：想要 {s.get('want')}，读到 {s.get('got')}")
    return "\n".join(lines)


def cmd_pad_check(a, out):
    from . import pad

    return out.emit(pad.pad_check(make_connect(a)()), h_pad_check)


RATE_LABEL = {"usb": "USB 轮询率（设备探针）", "timeline": "时间线更新率", "passive": "旁听"}


def h_pad_rate(r: dict) -> str:
    if r.get("hz") is None:
        return f"失败：{r.get('message') or r.get('error')}"
    lines = [f"{RATE_LABEL.get(r['mode'], r['mode'])}：{r['hz']} Hz（XInput 槽 {r.get('slot')}，{r['seconds']} 秒，"
             f"新报告 {r['reports']} 份）",
             f"  间隔 平均 {r['avg_ms']} ms · 最小 {r['min_ms']} · 中位 {r['p50_ms']} · p95 {r['p95_ms']} · "
             f"p99 {r['p99_ms']} · 最大 {r['max_ms']}",
             f"  抖动 {r['jitter_ms']} ms · 卡顿 {r['outliers']} 次" + (f"（最长 {r['worst_outlier_ms']} ms）" if r.get("outliers") else "")
             + f" · 读取 {r['poll_hz']} 次/秒" + (f" · 短于 0.5 ms 的不计 {r['filtered_short']} 个" if r.get("filtered_short") else "")]
    if r.get("device"):
        d = r["device"]
        lines.append(f"  设备端：{d['ms']} 毫秒发了 {d['sent']} 份（{d['hz']} Hz）")
    if r.get("expected_hz"):
        lines.append(f"  时间线每 {r['interval_ms']} 毫秒推一次，名义 {r['expected_hz']} Hz")
    return "\n".join(lines)


def cmd_pad_rate(a, out):
    from . import pad

    c = None if a.mode == "passive" else make_connect(a)()
    return out.emit(pad.pad_rate(c, mode=a.mode, seconds=a.seconds, interval_ms=a.interval, slot=a.slot), h_pad_rate)


# ---- 应用 ----
def h_apps(r: dict) -> str:
    lines = []
    for x in r.get("apps", []):
        mark = ("▶ " if x["id"] == r.get("running") else "  ") + ("自启 " if x.get("auto") else "     ")
        if x.get("error"):
            lines.append(f"{mark}{x['id']:<24} 清单坏了（{x['error']}）")
        else:
            lines.append(f"{mark}{x['id']:<24} {x.get('name', '')} {x.get('version', '')}  {_kb(x.get('size'))}"
                         + (f"  perms {','.join(x['perms'])}" if x.get("perms") else ""))
    lines.append(f"当前：{r.get('running') or '主页'}（{r.get('state')}）"
                 + (f"  错误：{r['error']}" if r.get("error") else ""))
    return "\n".join(lines) if lines else "没有应用"


def h_run(r: dict) -> str:
    lines = []
    if "uploaded" in r:
        lines.append(f"已传 {len(r['uploaded'])} 个文件（{r.get('bytes')} 字节）"
                     + (f"，删掉 {', '.join(r['deleted'])}" if r.get("deleted") else ""))
    if "start" in r:
        lines.append(f"{r['id']} 已启动（{r.get('state')}）" if r.get("ok")
                     else f"{r['id']} 启动失败：{r.get('error')} {r.get('message', '')}")
    for e in r.get("events", []):
        lines.append(f"  事件 {json.dumps(e.get('data'), ensure_ascii=False)}")
    for t in r.get("logs", [])[-20:]:
        lines.append("  " + t)
    if r.get("snap"):
        lines.append(f"截屏 → {r['snap']}")
    return "\n".join(lines)


def cmd_apps(a, out):
    return out.emit(ops.apps_list(make_connect(a)()), h_apps)


def _snap_arg(a):
    return a.snap if a.snap else None


def cmd_push(a, out):
    r = ops.push(make_connect(a)(), a.dir, start=not a.no_start, settle=a.settle, snap_path=_snap_arg(a))
    return out.emit(r, h_run)


def cmd_start(a, out):
    return out.emit(ops.start(make_connect(a)(), a.id, settle=a.settle, snap_path=_snap_arg(a)), h_run)


def cmd_stop(a, out):
    return out.emit(ops.stop(make_connect(a)()), lambda r: "已停，回主页")


def cmd_auto(a, out):
    if (a.id is None) == (not a.off):
        raise StickError("bad_args", "给应用编号，或用 --off 取消自启动")
    r = ops.auto(make_connect(a)(), None if a.off else a.id)
    return out.emit(r, lambda r: f"自启动：{r['auto'] or '无'}")


def cmd_rm_app(a, out):
    return out.emit(ops.rm_app(make_connect(a)(), a.id), lambda r: f"已删 {r['id']}（/data/{r['id']}/ 保留）")


def cmd_msg(a, out):
    return out.emit(ops.msg(make_connect(a)(), _read_arg(a.data)), lambda r: "已送达")


def cmd_events(a, out):
    c = make_connect(a)()
    if not a.follow:
        r = ops.events(c, since=a.since, max_n=a.max)
        return out.emit(r, lambda r: "\n".join(f"{e['seq']:>5} {e.get('app')}  "
                                               f"{json.dumps(e.get('data'), ensure_ascii=False)}"
                                               for e in r.get("events", [])))
    try:
        for e in ops.follow_events(c, since=a.since):
            if out.json:
                print(json.dumps(e, ensure_ascii=False), flush=True)
            else:
                print(e.get("note") or f"{e['seq']:>5} {e.get('app')}  {json.dumps(e.get('data'), ensure_ascii=False)}",
                      flush=True)
    except KeyboardInterrupt:
        pass
    return 0


def cmd_try(a, out):
    if (a.file is None) == (a.code is None):
        raise StickError("bad_args", "给一个 .lua 文件，或用 -e 给代码")
    r = ops.try_(make_connect(a)(), code=a.code, file=a.file, seconds=a.seconds,
                 snap_path=False if a.no_snap else (a.snap or True), hid=a.hid)
    return out.emit(r, h_run)


def cmd_eval(a, out):
    r = ops.eval_(make_connect(a)(), _read_arg(a.code), a.timeout_ms)

    def h(r):
        prints = "".join(p + "\n" for p in r.get("prints", []))
        if r.get("ok"):
            return prints + json.dumps(r.get("result"), ensure_ascii=False)
        return prints + f"失败：{r.get('error')} {r.get('message', '')}".rstrip()

    return out.emit(r, h)


def _tree_lines(nodes, depth=0) -> list[str]:
    lines = []
    for n in nodes:
        text = f" {n['text']!r}" if n.get("text") is not None else ""
        hid = " 隐藏" if n.get("hidden") else ""
        lines.append(f"{'  ' * depth}{n.get('type')} ({n.get('x')},{n.get('y')}) {n.get('w')}×{n.get('h')}{text}{hid}")
        lines += _tree_lines(n.get("children", []), depth + 1)
    return lines


def cmd_ui(a, out):
    return out.emit(ops.ui_tree(make_connect(a)(), a.layer), lambda r: "\n".join(_tree_lines(r.get("tree", []))))


def cmd_button(a, out):
    c = make_connect(a)()
    if a.wait:
        r = ops.button_wait(c, timeout=a.timeout)
        return out.emit(r, lambda r: f"{r['ev']}（seq {r['seq']}）")
    since = a.since if a.since is not None else 0
    if not a.follow:
        r = ops.button_events(c, since)
        lines = [f"{e['seq']:>5} {e['ms'] / 1000:>10.3f} s  {e['ev']}{'  (急停)' if e.get('stop') else ''}"
                 for e in r.get("events", [])]
        return out.emit(r, lambda r: "\n".join(lines + [f"next {r.get('next')}，现在{'按着' if r.get('down') else '松开'}"]))
    since = ops.button_events(c, 0, 1)["next"] if a.since is None else since
    try:
        while True:
            r = ops.button_events(c, since)
            for e in r.get("events", []):
                out.emit(e, lambda e: f"{e['ev']}{'  (急停)' if e.get('stop') else ''}")
            since = r.get("next", since)
            time.sleep(0.1)
    except KeyboardInterrupt:
        return 0


MON_STATE_TEXT = {"ready": "就绪", "running": "运行中", "done": "完成", "stopped": "已停止", "error": "出错"}


def cmd_monitor(a, out):
    c = make_connect(a)()
    if a.clear:
        r = ops.monitor_clear(c)
    elif a.status is not None:
        r = ops.monitor_set(c, json.loads(_read_arg(a.status)), ttl_s=a.ttl)
    else:
        r = ops.monitor_get(c)

    def h(r):
        if "visible" not in r:
            return "已清除" if a.clear else "已设置"
        st = r.get("status")
        head = "显示中" if r.get("visible") else "未显示"
        if not st:
            return head + "，没有设状态"
        ttl = r.get("ttl_s")
        lines = [f"{head}，状态由 {r.get('owner')} 设" + (f"，{ttl} 秒后清" if ttl else "")]
        lines += [f"  {k}: {st[k]}（{MON_STATE_TEXT[st[k]]}）" if k == "state" and st[k] in MON_STATE_TEXT
                  else f"  {k}: {st[k]}"
                  for k in ("name", "mode", "source", "state", "title", "line1", "line2", "progress")
                  if st.get(k) not in (None, "")]
        if r.get("note"):
            lines.append(r["note"])
        return "\n".join(lines)
    return out.emit(r, h)


def cmd_preview(a, out):
    c = make_connect(a)()
    if a.stop:
        r = ops.ui_preview_stop(c)
    elif a.image:
        r = ops.ui_preview(c, a.image, seconds=a.seconds)
    else:
        r = ops.ui_preview_status(c)

    def h(r):
        if a.stop:
            return "已撤掉"
        if r.get("active"):
            return ("已显示" if a.image else "显示中") + f"，{r.get('left_s')} 秒后自动撤掉"
        return "没在显示"
    return out.emit(r, h)


# ---- 文件 ----
def cmd_fs_ls(a, out):
    def h(r):
        lines = [f"{e['name']}/" if e.get("dir") else f"{e['name']:<32} {e.get('size', 0):>9}"
                 for e in r.get("entries", [])]
        return "\n".join(lines + [f"已用 {_kb(r.get('used'))} / {_kb(r.get('total'))}"])

    return out.emit(ops.fs_ls(make_connect(a)(), a.path), h)


def cmd_fs_get(a, out):
    r = ops.fs_get(make_connect(a)(), a.path, a.out)
    return out.emit(r, lambda r: r["text"] if "text" in r else f"{r['size']} 字节 → {r['saved']}")


def cmd_fs_put(a, out):
    r = ops.fs_put(make_connect(a)(), a.local, a.path)
    return out.emit(r, lambda r: f"{r['size']} 字节 → {r['path']}")


def cmd_fs_rm(a, out):
    return out.emit(ops.fs_rm(make_connect(a)(), a.path, a.recursive), lambda r: f"已删 {r['path']}")


def _took(r: dict) -> str:
    return f"（{r['seconds']} 秒" + (f"，{r['kbps']} KB/s）" if r.get("kbps") is not None else "）")


def cmd_sd_ls(a, out):
    def h(r):
        lines = [f"{e['name']}/" if e.get("dir") else f"{e['name']:<32} {e.get('size', 0):>12}"
                 for e in r.get("entries", [])]
        if r.get("truncated"):
            lines.append("……（只列前 256 项）")
        return "\n".join(lines + [f"已用 {ops.fmt_size(r.get('used'))} / {ops.fmt_size(r.get('total'))}"])

    return out.emit(ops.sd_ls(make_connect(a)(), a.path), h)


def cmd_sd_get(a, out):
    r = ops.sd_get(make_connect(a)(), a.path, a.out, progress=out.progress)

    def h(r):
        if "text" in r:
            return r["text"]
        resumed = f"，从 {ops.fmt_size(r['resumed'])} 处续传" if r.get("resumed") else ""
        return f"{r['size']} 字节 → {r['saved']}{_took(r)}{resumed}"

    return out.emit(r, h)


def cmd_sd_put(a, out):
    r = ops.sd_put(make_connect(a)(), a.local, a.path, progress=out.progress, outside=a.outside)

    def h(r):
        if "files" in r:
            return f"{len(r['files'])} 个文件，{r['bytes']} 字节 → {r['path']}{_took(r)}"
        return f"{r['size']} 字节 → {r['path']}{_took(r)}"

    return out.emit(r, h)


def cmd_sd_rm(a, out):
    return out.emit(ops.sd_rm(make_connect(a)(), a.path, a.recursive, a.outside), lambda r: f"已删 {r['path']}")


def _secs(ms) -> str:
    return f"{(ms or 0) / 1000:.1f} 秒"


def play_end_text(r: dict) -> str:
    """播完 / 被停的一句话（sd play --wait 的结果与 --status 共用）。"""
    n, total = r.get("done") or 0, r.get("records") or 0
    if r.get("state") == "done":
        return f"播完 {total} 条，用时 {_secs(r.get('elapsed_ms'))}"
    why = r.get("why")
    msg = f"：{r['message']}" if r.get("message") else ""
    return (f"已停（{ops.PLAY_WHY.get(why, why or '原因不明')}{msg}），执行完 {n} / {total} 条，"
            f"用时 {_secs(r.get('elapsed_ms'))}")


def h_play_status(r: dict) -> str:
    st = r.get("state")
    if st == "idle" or not r.get("path"):
        return "没在播（开机后还没播过）"
    src = {"net": "主机", "app": "应用"}.get(r.get("src"), r.get("src") or "?")
    head = f"{r['path']}（{src}开播，标签 {r.get('tag') or '-'}）："
    if st == "checking":
        return head + f"校验中（{r.get('records') or 0} 条）"
    if st == "playing":
        n, total = r.get("done") or 0, r.get("records") or 0
        pct = n * 100 // total if total else 0
        return (head + f"正在播 {n} / {total} 条（{pct}%），已 {_secs(r.get('elapsed_ms'))} / 预计 "
                f"{_secs(r.get('duration_ms'))}")
    return head + play_end_text(r)


def cmd_sd_play(a, out):
    if a.status and a.stop:
        raise StickError("bad_args", "--status 与 --stop 只能给一个")
    if a.status or a.stop:
        if a.path is not None or a.tag is not None or a.wait:
            raise StickError("bad_args", "--status / --stop 不带卡上路径、--tag、--wait")
        c = make_connect(a)()
        if a.status:
            return out.emit(ops.sd_play_status(c), h_play_status)
        return out.emit(ops.sd_play_stop(c), lambda r: "已停播")
    if a.path is None:
        raise StickError("bad_args", "给卡上的时间线文件路径，或用 --status / --stop")
    c = make_connect(a)()
    last = [-1]

    def prog(done: int, total: int) -> None:
        pct = done * 100 // total if total else 100
        if pct != last[0]:
            last[0] = pct
            out.progress(f"播放 {done} / {total} 条（{pct}%）")

    r = ops.sd_play(c, a.path, tag=a.tag, wait=a.wait, progress=prog)

    def h(r):
        s = f"已开播 {r['records']} 条，预计 {_secs(r['duration_ms'])}"
        if "state" not in r:
            return s
        return s + "\n" + play_end_text(r) + (f"，续期 {r['renewals']} 次" if r.get("renewals") else "")

    code = out.emit(r, h)
    return code or (1 if a.wait and not r.get("completed") else 0)


def cmd_fonts_push(a, out):
    r = ops.fonts_push(make_connect(a)())
    return out.emit(r, lambda r: "已推 " + "、".join(f"{f['name']}（{_kb(f['size'])}）" for f in r["files"])
                    + ("；已删旧字库 " + "、".join(r["removed"]) if r["removed"] else "") + f"；{r['note']}")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="stick", description="esp-stick 主机工具", epilog=EPILOG)
    p.add_argument("-d", "--device", help="设备编号（或唯一前缀 / 后缀）；只有一台时可省")
    p.add_argument("--url", help="直接指定设备地址，如 http://192.168.1.20（跳过查找）")
    p.add_argument("--key", help="直接指定密钥（64 位十六进制）")
    p.add_argument("--json", action="store_true", help="输出一行 JSON")
    sub = p.add_subparsers(dest="cmd", required=True, metavar="命令")

    def add(name, fn, help_):
        s = sub.add_parser(name, help=help_, description=help_)
        if fn:
            s.set_defaults(fn=fn)
        return s

    add("keygen", cmd_keygen, "生成固件签名密钥 secrets/signing_key.pem（第一次构建前跑一次；已有就拒绝）")
    s = add("build", cmd_build, "构建并归档")
    s.add_argument("target", choices=list(builds.TARGETS))
    s = add("release", cmd_release, "打发布包：浏览器可刷的镜像与 manifest，给官网在线安装用（docs/web-flash.md）")
    s.add_argument("--kernel", help="归档里的内核构建号或前缀；省略用最近一次构建")
    s.add_argument("--rescue", help="归档里的恢复固件构建号或前缀；省略用最近一次构建")
    s.add_argument("--build", action="store_true", help="先各构建一次再打包")
    s.add_argument("--no-storage", action="store_true", help="不带存储区镜像（网页、完整字库、应用、示例宏）")
    s.add_argument("--channel", default="beta", choices=["beta", "stable"], help="写进 release.json（默认 beta）")
    s.add_argument("--verified", action="store_true", help="这组构建已在真机上经网页刷机验证过（官网不再显示测试版提示）")
    s.add_argument("--out", help="输出目录（默认 out/release/firmware）")
    s = add("deploy", cmd_deploy, "构建、经 Wi-Fi 更新、健康检查、确认")
    s.add_argument("target", nargs="?", default="kernel", choices=list(builds.TARGETS))
    s.add_argument("--no-build", action="store_true", help="用最近一次构建")
    s.add_argument("--image", help="直接上传这个镜像")
    s.add_argument("--no-confirm", action="store_true", help="不确认（60 秒后自动回滚）")
    s.add_argument("--timeout", type=float, default=40, help="等重启的秒数")
    s.add_argument("--settle", type=float, default=3.0, help="上线后等几秒再做健康检查")
    s = add("ls", cmd_ls, "列出设备（mDNS + 已配对）")
    s.add_argument("--timeout", type=float, default=2.0)
    s = add("info", cmd_info, "设备信息")
    s.add_argument("--latest", action="store_true", help="另查固件是不是最新（对比官网发布包与本机归档）")
    add("status", cmd_status, "状态总线快照")
    s = add("logs", cmd_logs, "日志；--boots / --boot 看 TF 卡上的黑匣子（重启、断电、崩溃前的日志）")
    s.add_argument("-f", "--follow", action="store_true", help="一直跟")
    s.add_argument("--since", type=int)
    s.add_argument("--max", type=int)
    s.add_argument("--boots", action="store_true",
                   help="列各次开机的黑匣子日志（编号、开机时刻、构建、大小、开机原因、结束方式；默认最近 20 次）")
    s.add_argument("--boot", type=int, metavar="N",
                   help="取某次开机的日志：N > 0 按编号；0 = 这次；-1 = 上一次，依此类推")
    s.add_argument("--tail", type=int, metavar="M", help="配 --boot：只看最后 M 行")
    s.add_argument("--head", type=int, metavar="M", help="配 --boot：只看开头 M 行")
    s.add_argument("--grep", metavar="字", help="配 --boot：只看含这段文字的行（不分大小写）")
    s.add_argument("--limit", type=int, metavar="K", help="配 --boots：只列最近 K 次（默认 20，0 = 全部）")
    s = add("snap", cmd_snap, "截屏存 PNG")
    s.add_argument("path", nargs="?")
    s = add("crash", cmd_crash, "取崩溃转储")
    s.add_argument("--decode", action="store_true", help="用归档的 ELF 解码")
    s.add_argument("--elf", help="指定 ELF")
    s.add_argument("--delete", action="store_true", help="取完清掉")
    add("identify", _simple("identify", "设备在闪"), "让设备闪 5 秒")
    add("reboot", _simple("reboot", "重启中"), "重启")
    add("rollback", _simple("rollback", "回滚中"), "回到另一个内核槽")
    add("confirm", _simple("confirm", "已确认"), "确认待确认的内核")
    add("wifi", cmd_wifi, "记住的 Wi-Fi 网络（最多 3 个，最近连上的在前）")
    s = add("wifi-forget", cmd_wifi_forget, "忘记一个 Wi-Fi 网络；不写名字就全部清掉并进配网")
    s.add_argument("ssid", nargs="?", help="网络名称；省略 = 全部清掉，设备离线进配网")
    s = add("boot", cmd_boot, "切到恢复固件或内核")
    s.add_argument("target", choices=["rescue", "kernel", "kernel_a", "kernel_b"])
    s = add("pair", cmd_pair, "配对（存密钥）：默认经 USB 串口写新密钥；--wifi 经 Wi-Fi 请求，人在设备上单击 BOOT 允许")
    s.add_argument("--port", help="USB 串口，如 COM3；省略自动找")
    s.add_argument("--wifi", action="store_true",
                   help="经 Wi-Fi 配对：设备屏幕弹 4 位数字，单击 BOOT 允许（-d / --url 指设备，省略时 mDNS 只找到一台就用它）")
    s.add_argument("--name", help="--wifi 时显示在设备屏幕上的请求方名字（≤ 32 字节），默认 本机名 · stick")
    s = add("usb-flash", cmd_usb_flash, "USB 首刷：引导程序 + 分区表 + 恢复固件，然后配对")
    s.add_argument("--port")
    s.add_argument("--build", action="store_true", help="先构建恢复固件")
    s.add_argument("--no-pair", action="store_true")
    s = add("fake", cmd_fake, "起假设备（离线测试）")
    s.add_argument("--port", type=int, default=8765)
    s.add_argument("--key")
    s.add_argument("--id", default="stick-fake01")
    s.add_argument("--behavior", choices=["ok", "crash_on_boot", "fault"], default="ok")
    s.add_argument("--reboot-delay", type=float, default=1.0)
    s.add_argument("--confirm-timeout", type=float, default=60.0)
    s.add_argument("--pair-auto", choices=["approve", "deny"],
                   help="按 BOOT 配对的请求直接允许 / 拒绝（没人能按假设备的 BOOT；调网页用）")

    # HID（第 8 节）
    add("hid", cmd_hid, "HID 状态")
    s = add("hid-arm", cmd_hid_arm, "解锁网络来源的 HID 输出（共用租约：只延长不缩短，别的程序的租约不受影响）")
    s.add_argument("seconds", nargs="?", type=int, default=60, help="1–600 秒，默认 60；剩余已够就不改")
    s = add("hid-lock", cmd_hid_lock, "正常收尾：清队列、松开全部、上锁（不急停，不影响设备上的应用）；"
            "共用租约里还有别的程序在用时只松开自己按的键、不上锁")
    s.add_argument("--force", action="store_true", help="别的程序在用也上锁（它们按着的键也松开）")
    add("hid-disarm", cmd_hid_disarm, "急停：清队列、松开全部键、上锁（并暂停设备上应用的 HID）")
    add("hid-holds", cmd_hid_holds, "共用租约：本机哪些程序在借用网络来源的 HID、各按着什么键（只读）")
    s = add("hid-send", cmd_hid_send, "发 HID 动作（要先 hid-arm；按下的键记进共用租约的登记，hid-holds 看得到）")
    s.add_argument("actions", help='动作 JSON，如 \'[{"tap":"S","mods":["ctrl"]}]\'；@文件 或 - 读标准输入；'
                                   '键默认只认标准 87 键')
    s.add_argument("--wait", action="store_true", help="等执行完再返回（主机按规划时长等，再查 done_seq）")
    s.add_argument("--tag", help="批次标签（1–32 个 [A-Za-z0-9_.:-]），GET /v1/hid 的 batch 里对照")
    s.add_argument("--extended", action="store_true",
                   help="放开 F13–F24、NUMLOCK（标准 87 键以外，自检与演练用）")
    add("hid-release", cmd_hid_release, "松开所有键、鼠标键与多媒体键（发一条 RELEASE_ALL；要先 hid-arm，不上锁；"
        "全局的，别的程序按着的键也松开）")
    s = add("hid-check", cmd_hid_check, "Windows：真的发 F13–F24 与鼠标来回移动，用 Raw Input 逐项核对")
    s.add_argument("--settle", type=float, default=0.8, help="发完后等几秒再核对")

    s = add("hid-play", cmd_hid_play, "下发二进制时间线文件（6 字节一条，见 docs/interfaces.md 第 8 节；要先 hid-arm）")
    s.add_argument("file")
    s.add_argument("--no-wait", action="store_true", help="入队就返回，不等执行完（之后也不续期）")
    s.add_argument("--tag", help="批次标签（1–32 个 [A-Za-z0-9_.:-]）")
    s.add_argument("--extended", action="store_true",
                   help="放开 F13–F24、NUMLOCK（默认只认标准 87 键；自检与演练用）")
    s.add_argument("--no-renew", action="store_true", help="不自动续租约（到期设备就停）")
    s.add_argument("--lock-after", action="store_true", help="播完上锁收尾（同 hid-lock）")
    s = add("selftest", cmd_selftest, "硬件层一键体检：连通、延迟、内存、HID 回环、时间线节奏、绝对指针、租约、急停"
            "（会真的按 F13–F24、移动光标；改固件后跑）")
    s.add_argument("--quick", action="store_true", help="只跑 info、latency、memory、hid_loop")
    s.add_argument("--no-pointer", action="store_true", help="不测绝对指针（不动光标）")
    s.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="输出一行 JSON（同全局 --json）")
    s = add("drill", cmd_drill, "可靠性演练（stick.drills；会真的按 F13–F24）")
    s.add_argument("name", help="演练名（stick.drills.NAMES：kill-host reboot concurrent soak usb wifi crash crash-wdt）")
    s.add_argument("--minutes", type=float, help="演练时长（分钟，soak 用）")
    s.add_argument("--lease", type=int, help="解锁租约秒数（覆盖演练默认）")
    s.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="输出一行 JSON（同全局 --json）")
    s = add("usb", cmd_usb, "设 USB 模式并重启（hid 时 USB 串口消失；xinput 只当 XInput 手柄，没有键盘鼠标）")
    s.add_argument("mode", choices=["hid", "serial", "xinput"])
    s = add("pad", cmd_pad, "手柄（USB 模式 xinput；要先 hid-arm）：press|down|up <键>、trigger <lt|rt> <值>、"
            "stick <left|right> <x> <y>、circle <left|right> <圈数> <毫秒> [半径]、mash <键> <每秒几次> <毫秒>、"
            "neutral 回中、state 看状态")
    s.add_argument("action", choices=["press", "down", "up", "trigger", "stick", "circle", "mash", "neutral", "state"])
    s.add_argument("args", nargs="*", help="键：a b x y lb rb ls rs start back guide dpad_up dpad_down dpad_left "
                                           "dpad_right；扳机 0.0–1.0 或 0–255；摇杆 −1.0–1.0 或 −32768–32767（向右、向上为正）")
    s.add_argument("--hold", type=int, metavar="毫秒", help="按住 / 压住 / 推住多久再松开回中（press 默认 100）")
    s = add("pad-send", cmd_pad_send, "发手柄动作（JSON，USB 模式 xinput；要先 hid-arm）：btn / btn_down / btn_up / mash / "
            "trigger / stick / circle / neutral / wait（docs/pad-actions.md），主机展开成时间线下发并等做完")
    s.add_argument("actions", help='动作 JSON，如 \'[{"btn":"a"},{"stick":"left","dir":"up","dur":"5f"},'
                                   '{"circle":"right","turns":1,"dur":2000},{"neutral":true}]\'；@文件 或 - 读标准输入。'
                                   '时长：数字是毫秒，"2f" 是帧')
    s.add_argument("--replace", nargs="?", const=True, default=None, choices=[True, "keep"],
                   help="替换：扔掉设备上排着的、正在变化的片段停在当前值，这一批从现在开始；--replace keep 让正在变化的接着跑")
    s.add_argument("--fps", type=int, default=60, choices=[30, 60, 120], help="帧数按每秒几帧换算（默认 60）")
    s.add_argument("--dry", action="store_true", help="试走：只算不发，列出时长与每条通道在什么时刻做什么")
    s.add_argument("--hold-max", type=float, default=60, metavar="秒",
                   help='以 "until"（一直做下去）结束时最长替它续租约多久（1–600，默认 60）：命令会挂着，Ctrl+C 或到时间就上锁回中')
    s.add_argument("--deadzone", default="none", choices=["none", "xinput"],
                   help="xinput：摇杆值按 XInput 死区映射（力度 0.5 在游戏里约等于推一半）；默认原样发")
    s = add("pad-engine", cmd_pad_engine, "Windows：手柄引擎验收（XInput 回读）：同一刻的变化在同一份报告、不丢按键、慢速过渡不断流、"
            "转圈时的上报频率、替换不回中（自己解锁、收尾上锁）")
    s.add_argument("--rounds", type=int, default=100, help="「同一份报告」测几次（默认 100）")
    s.add_argument("--ramp", type=float, default=5.0, help="慢速过渡几秒（默认 5）")
    s = add("pad-latency", cmd_pad_latency, "Windows：手柄延迟——命令发出到设备回复、到电脑读到各多久（p50 / p95 / p99，毫秒与帧）；"
            "只在死区里动右摇杆，游戏不会当成输入（自己解锁、收尾上锁）")
    s.add_argument("--count", type=int, default=40, help="测几次（5–500，默认 40）")
    s.add_argument("--gap", type=int, default=50, help="两次之间隔几毫秒（默认 50）")
    add("pad-check", cmd_pad_check, "Windows：USB 模式 xinput 时逐个按手柄键、压扳机、推摇杆，用 XInput 回读核对（自己解锁、收尾上锁）")
    s = add("pad-rate", cmd_pad_rate, "Windows：手柄轮询率 / 更新率（同 XInputTest 的测法：紧读 XInputGetState，量新报告的间隔、抖动、卡顿）")
    s.add_argument("--mode", choices=["usb", "timeline", "passive"], default="usb",
                   help="usb 设备探针量 USB 轮询率（默认）；timeline 时间线推摇杆量更新率；passive 只听（人摇手柄，或别的手柄）")
    s.add_argument("--seconds", type=float, default=5.0, help="测几秒（1–9.5）")
    s.add_argument("--interval", type=int, default=4, metavar="毫秒", help="timeline 模式每隔几毫秒推一次（下限 4）")
    s.add_argument("--slot", type=int, choices=[0, 1, 2, 3], help="XInput 槽；不给时 usb / timeline 按一下 a 自己认，passive 取第一个")
    s = add("lang", cmd_lang, "设备屏幕的语言：zh 中文 / en 英文，立即生效；省略只看")
    s.add_argument("lang", nargs="?", choices=["zh", "en"])
    s = add("display", cmd_display, "屏幕设置：常亮亮度、空闲多久调暗、多久关背光（只关背光，设备照常运行）；什么都不给只看")
    s.add_argument("--brightness", type=int, metavar="10-100", help="常亮亮度（%%）")
    s.add_argument("--dim", type=_idle_arg, metavar="秒|5m|never", help="空闲多久调暗；never = 不调暗")
    s.add_argument("--off", type=_idle_arg, metavar="秒|5m|1h|never", help="空闲多久关背光；never = 不关")
    s.add_argument("--always-on", action="store_true", help="常亮：不调暗也不关")
    s.add_argument("--default", action="store_true", help="恢复出厂：80%%、1 分钟调暗、5 分钟关（不改风格）")
    s.add_argument("--style", metavar="ID", help="界面风格：b 柔光（默认）、a 极简、c 仪器，立即换、不重启")
    s = add("tz", cmd_tz, "设备时区设成本机时区（或给 IANA 名）；deploy 确认后也会自动同步")
    s.add_argument("zone", nargs="?", help="IANA 时区名，如 Asia/Shanghai；省略用本机时区")
    s.add_argument("--show", action="store_true", help="只看设备与本机的时区，不改")

    # 应用（第 9 节）
    add("apps", cmd_apps, "应用列表与运行状态")

    def run_opts(s, settle=1.0):
        s.add_argument("--settle", type=float, default=settle, help=f"启动后收日志与事件的秒数，默认 {settle}")
        s.add_argument("--snap", nargs="?", const=True, help="之后截屏（可给路径）")

    s = add("push", cmd_push, "传应用目录（清单 + 文件，删多余）→ 启动 → 带回结果")
    s.add_argument("dir", help="本地应用目录，目录名要等于清单 id")
    s.add_argument("--no-start", action="store_true", help="只传不启动")
    run_opts(s)
    s = add("start", cmd_start, "启动应用")
    s.add_argument("id")
    run_opts(s)
    add("stop", cmd_stop, "停当前应用，回主页")
    s = add("auto", cmd_auto, "设自启动应用")
    s.add_argument("id", nargs="?")
    s.add_argument("--off", action="store_true", help="取消自启动")
    s = add("rm-app", cmd_rm_app, "删应用目录（不删 /data/<id>/）")
    s.add_argument("id")
    s = add("msg", cmd_msg, "给当前应用发消息（app.on_message）")
    s.add_argument("data", help="JSON；@文件 或 - 读标准输入")
    s = add("events", cmd_events, "app.emit 事件")
    s.add_argument("-f", "--follow", action="store_true", help="一直跟")
    s.add_argument("--since", type=int)
    s.add_argument("--max", type=int)
    s = add("try", cmd_try, "作为 _try 应用跑一段代码 N 秒，带回事件、日志、截屏")
    s.add_argument("file", nargs="?", help=".lua 文件")
    s.add_argument("-e", dest="code", help="直接给代码")
    s.add_argument("--seconds", type=float, default=3.0, help="跑几秒，默认 3")
    s.add_argument("--snap", help="截屏路径（默认存 out/snap/）")
    s.add_argument("--no-snap", action="store_true", help="不截屏")
    s.add_argument("--hid", action="store_true", help="清单带 hid 权限")
    s = add("eval", cmd_eval, "在当前应用的 Lua 状态里跑代码")
    s.add_argument("code", help="Lua 代码，如 'return sys.heap()'；@文件 或 - 读标准输入")
    s.add_argument("--timeout-ms", type=int, default=2000)
    s = add("ui", cmd_ui, "界面对象树")
    s.add_argument("--layer", choices=["app", "top", "all"], default="app")
    s = add("button", cmd_button, "BOOT 事件（单击、双击、长按…）")
    s.add_argument("--since", type=int, help="只看这个序号之后的")
    s.add_argument("-f", "--follow", action="store_true", help="持续跟踪新的事件（Ctrl+C 停）")
    s.add_argument("--wait", action="store_true", help="等下一个单击 / 双击 / 长按，打出来就退出")
    s.add_argument("--timeout", type=float, default=30.0, help="--wait 最多等几秒")
    s = add("monitor", cmd_monitor, "监视页：查看，或设 / 清上面显示的状态（名字、模式、第几步、进度）")
    s.add_argument("status", nargs="?", help='状态 JSON，如 \'{"name":"填单","mode":"LOOP","state":"running",'
                                              '"line1":"第 3 轮","progress":40}\'；@文件 或 - 读标准输入；省略只查看')
    s.add_argument("--ttl", type=int, default=60, help="主机设的状态多少秒后自动清（1–3600，默认 60）")
    s.add_argument("--clear", action="store_true", help="清掉状态（不论谁设的）")
    s = add("preview", cmd_preview, "整屏样张预览：一张 320×172 的图盖在屏幕最上层（连状态栏）显示一段时间，到时自动撤掉")
    s.add_argument("image", nargs="?", help="图片（PNG 等），必须正好 320×172，不缩放；省略只查看")
    s.add_argument("--seconds", type=int, default=30, help="显示几秒（1–600，默认 30）")
    s.add_argument("--stop", action="store_true", help="立即撤掉")

    # 文件
    s = add("fs", None, "存储区文件")
    fs = s.add_subparsers(dest="fs_cmd", required=True, metavar="操作")
    f = fs.add_parser("ls", help="列目录")
    f.add_argument("path", nargs="?", default="/")
    f.set_defaults(fn=cmd_fs_ls)
    f = fs.add_parser("get", help="取文件（文本直接打印，否则存 out/fs/）")
    f.add_argument("path")
    f.add_argument("out", nargs="?", help="存到这里")
    f.set_defaults(fn=cmd_fs_get)
    f = fs.add_parser("put", help="传文件（≤ 2 MB）")
    f.add_argument("local")
    f.add_argument("path")
    f.set_defaults(fn=cmd_fs_put)
    f = fs.add_parser("rm", help="删文件或空目录")
    f.add_argument("path")
    f.add_argument("-r", "--recursive", action="store_true", help="连目录删")
    f.set_defaults(fn=cmd_fs_rm)
    s = add("sd", None, "TF 卡文件（按块传，显示进度）")
    sd = s.add_subparsers(dest="sd_cmd", required=True, metavar="操作")
    f = sd.add_parser("ls", help="列目录（最多 256 项）")
    f.add_argument("path", nargs="?", default="/")
    f.set_defaults(fn=cmd_sd_ls)
    f = sd.add_parser("get", help="取文件（64 KB 以内的文本直接打印，否则存 out/sd/；中断后再跑会续传）")
    f.add_argument("path")
    f.add_argument("out", nargs="?", help="存到这里（已有目录就存到它下面）")
    f.set_defaults(fn=cmd_sd_get)
    f = sd.add_parser("put", help="传文件；本地是目录时整棵树传到卡上路径下")
    f.add_argument("local")
    f.add_argument("path")
    f.add_argument("--outside", action="store_true",
                   help="写到 /stick/ 以外（卡上原有的东西是站长的，默认只许写 /stick/ 下）")
    f.set_defaults(fn=cmd_sd_put)
    f = sd.add_parser("rm", help="删文件或空目录")
    f.add_argument("path")
    f.add_argument("-r", "--recursive", action="store_true", help="连目录删")
    f.add_argument("--outside", action="store_true",
                   help="删 /stick/ 以外的东西（卡上原有的东西是站长的，默认只许删 /stick/ 下）")
    f.set_defaults(fn=cmd_sd_rm)
    f = sd.add_parser("play", help="让设备播卡上的时间线文件（6 字节一条，同 hid-play 的文件；会真的按键。"
                                   "要先 hid-arm，不自动解锁；长宏 --wait 会续期）")
    f.add_argument("path", nargs="?", help="卡上的时间线文件，如 /stick/macros/a.tl")
    f.add_argument("--tag", help="批次标签（1–32 个 [A-Za-z0-9_.:-]），省略时设备用 sdplay")
    f.add_argument("--wait", action="store_true", help="显示进度，等播完或被停（被停退出码 1）")
    f.add_argument("--status", action="store_true", help="只看播放状态")
    f.add_argument("--stop", action="store_true", help="停播（清掉没发的项、松开全部，不上锁）")
    f.set_defaults(fn=cmd_sd_play)
    s = add("www", None, "设备网页（docs/web.md）：构建、推到设备、看版本")
    ww = s.add_subparsers(dest="www_cmd", required=True, metavar="操作")
    f = ww.add_parser("build", help="在仓库根下跑 node web/tools/build.mjs，产出 web/dist/")
    f.set_defaults(fn=cmd_www_build)
    f = ww.add_parser("push", help="按 manifest 把 <路径>.gz 逐个传到设备 /www/，最后写 manifest.json，删掉旧文件")
    f.add_argument("--dir", default=None, help="构建输出目录，默认 web/dist")
    f.set_defaults(fn=cmd_www_push)
    f = ww.add_parser("status", help="本地构建与设备上设备网页的版本对比")
    f.add_argument("--dir", default=None, help="构建输出目录，默认 web/dist")
    f.set_defaults(fn=cmd_www_status)
    s = add("macro", None, "宏（宏 JSON，web/spec/macro.schema.json；设备上的宏播放器 apps/macro 播；docs/web.md 第 7 节）")
    mc = s.add_subparsers(dest="macro_cmd", required=True, metavar="操作")
    f = mc.add_parser("ls", help="列设备与 TF 卡上的宏、当前宏、播放器状态（默认只列和 USB 模式同种的：键盘宏 / 手柄宏）")
    f.add_argument("--all", action="store_true", help="键盘宏、手柄宏都列")
    f.set_defaults(fn=cmd_macro_ls)
    f = mc.add_parser("get", help="取宏 JSON（打印，或 -o 存文件）")
    f.add_argument("name", help="宏名（文件名去掉 .json）")
    f.add_argument("--sd", action="store_true", help="取 TF 卡上的")
    f.add_argument("-o", "--out", help="存到这个文件（或目录）")
    f.set_defaults(fn=cmd_macro_get)
    f = mc.add_parser("put", help="校验后上传；设备上已有且 rev 不同就拒绝（--force 覆盖）；"
                                  "成功后 rev 加 1 并写回本地文件")
    f.add_argument("file", help="本地宏 JSON 文件")
    f.add_argument("--sd", action="store_true", help="放 TF 卡上（/stick/data/macro/）")
    f.add_argument("--name", help="宏名；默认用 JSON 的 name，再没有用文件名")
    f.add_argument("--force", action="store_true", help="rev 冲突也覆盖")
    f.set_defaults(fn=cmd_macro_put)
    f = mc.add_parser("rm", help="删宏")
    f.add_argument("name")
    f.add_argument("--sd", action="store_true", help="删 TF 卡上的")
    f.set_defaults(fn=cmd_macro_rm)
    f = mc.add_parser("select", help="设为当前宏（BOOT 单击跑它；播放器没在跑就先启动它）")
    f.add_argument("name")
    f.add_argument("--sd", action="store_true", help="TF 卡上的")
    f.set_defaults(fn=cmd_macro_select)
    f = mc.add_parser("run", help="跑当前宏；给名字 = 试运行那个宏一遍（不改当前宏）。会真的按键：先确认前台窗口")
    f.add_argument("name", nargs="?", help="试运行的宏名；省略跑当前宏")
    f.add_argument("--sd", action="store_true", help="试运行 TF 卡上的")
    f.add_argument("--rounds", type=int, metavar="N", help="跑 N 轮后停（1–20），用来试跑 loop 宏")
    f.set_defaults(fn=cmd_macro_run)
    f = mc.add_parser("plan", help="试走一个宏：报每步会发什么、一轮几步、约多久，不按键、不改当前宏")
    f.add_argument("name", nargs="?", help="设备上的宏名（与 --file 二选一）")
    f.add_argument("--sd", action="store_true", help="试走 TF 卡上的")
    f.add_argument("--file", metavar="宏.json", help="试走本机的宏文件（不上传）")
    f.add_argument("--trace", type=int, default=20, metavar="N", help="走前 N 步（0–200，默认 20）")
    f.set_defaults(fn=cmd_macro_plan)
    f = mc.add_parser("stop", help="停下正在跑的宏（松开全部）")
    f.set_defaults(fn=cmd_macro_stop)
    s = add("fonts", None, "完整字库")
    fo = s.add_subparsers(dest="fonts_cmd", required=True, metavar="操作")
    f = fo.add_parser("push", help="推 out/fonts/cjk.ttf 到 /fonts/，删旧的 cjk14.bin、cjk20.bin（重启生效）")
    f.set_defaults(fn=cmd_fonts_push)
    return p


def main(argv: Optional[list[str]] = None) -> int:
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    p = build_parser()
    a = p.parse_args(argv)
    out = Out(a.json)
    try:
        return a.fn(a, out)
    except StickError as e:
        return out.emit(e.to_dict(), lambda r: f"失败：{r['error']}  {r.get('message', '')}".rstrip()
                        + ("\n" + "\n".join(r["tail"][-10:]) if r.get("tail") else ""))
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
