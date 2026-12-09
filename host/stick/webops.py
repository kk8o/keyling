"""设备网页、按 BOOT 配对、宏（docs/web.md 第 5、6、7、10 节）：命令行与 MCP 共用的多步操作，约定同 ops.py。

每个函数返回 dict（含 ok），出错抛 StickError。
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import time
import urllib.parse
from pathlib import Path
from typing import Optional

from . import devices, discover, macro as mac
from .client import Client, StickError
from .ops import FILE_MAX, Progress, _local_path, _remote_tree, _say, check_path, fmt_size
from .paths import ROOT, rel

# ==== 设备网页（第 5 节） ====
WWW_DIR = "/www"
DIST = "web/dist"
BUILD_SCRIPT = "web/tools/build.mjs"
BUILD_TIMEOUT_S = 300


def www_build(root: Optional[Path] = None, progress: Progress = None) -> dict:
    """在仓库根下跑 node web/tools/build.mjs，产出 web/dist/（<路径>.gz 与 manifest.json），报版本、文件数、大小。"""
    root = Path(root) if root else ROOT
    script = root / BUILD_SCRIPT
    if not script.is_file():
        raise StickError("not_found", f"没有构建脚本 {BUILD_SCRIPT}（网页的构建脚本还没写好？）")
    node = shutil.which("node")
    if not node:
        raise StickError("no_node", "找不到 node：装 Node.js 18 以上并放进 PATH，再在 web/ 里 npm install")
    _say(progress, f"node {BUILD_SCRIPT}")
    t0 = time.monotonic()
    try:
        r = subprocess.run([node, BUILD_SCRIPT], cwd=root, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=BUILD_TIMEOUT_S)
    except subprocess.TimeoutExpired as e:
        raise StickError("timeout", f"构建超过 {BUILD_TIMEOUT_S} 秒") from e
    tail = (r.stdout + r.stderr).splitlines()[-20:]
    if r.returncode != 0:
        raise StickError("build_failed", f"node {BUILD_SCRIPT} 退出码 {r.returncode}"
                         + ("（没装依赖？在 web/ 里 npm install）" if "Cannot find" in "\n".join(tail) else ""),
                         data={"tail": tail})
    m, _ = read_www_manifest(root / DIST)
    res = {"ok": True, "dir": rel(root / DIST), "seconds": round(time.monotonic() - t0, 1), "tail": tail}
    res.update(_www_summary(m))
    return res


def _www_summary(m: dict) -> dict:
    files = m.get("files") or {}
    return {"version": m.get("version"), "api": m.get("api"), "built": m.get("built"), "files": len(files),
            "size": sum(int(e.get("size") or 0) for e in files.values()),
            "gz": sum(int(e.get("gz") or 0) for e in files.values())}


def _check_www_path(p) -> str:
    """清单里的路径：相对、用 /、不含 .. 与反斜杠；设备上 /www/<路径>.gz 不超过 96 字节。"""
    if (not isinstance(p, str) or not p or p.startswith("/") or "\\" in p or "//" in p
            or ".." in p.split("/") or p.endswith("/")):
        raise StickError("bad_manifest", f"清单里的路径不合规：{p!r}")
    check_path(f"{WWW_DIR}/{p}.gz")
    return p


def read_www_manifest(dist: Path) -> tuple[dict, bytes]:
    """读 dist/manifest.json 并核对每个 <路径>.gz 都在（大小与清单的 gz 一致）；返回 (清单, 原文)。"""
    mf = Path(dist) / "manifest.json"
    if not mf.is_file():
        raise StickError("not_found", f"{rel(mf)} 不在：先构建（stick www build / stick_www_build）")
    raw = mf.read_bytes()
    try:
        m = json.loads(raw)
    except ValueError as e:
        raise StickError("bad_manifest", f"manifest.json 不是合法 JSON：{e}") from e
    files = m.get("files") if isinstance(m, dict) else None
    if not isinstance(files, dict) or not files:
        raise StickError("bad_manifest", "manifest.json 要有非空的 files 对象")
    if "index.html" not in files:
        raise StickError("bad_manifest", "清单里没有 index.html")
    for p, e in files.items():
        _check_www_path(p)
        if isinstance(e, dict) and e.get("plain"):   # 不压缩原样放（安装包：pip / uv 不解 gzip）
            f = Path(dist) / p
            if not f.is_file():
                raise StickError("bad_manifest", f"清单里的 {p} 缺 {rel(f)}：重新 stick www build")
            if f.stat().st_size > FILE_MAX:
                raise StickError("too_large", f"{p} 超过 2 MB")
            continue
        f = Path(dist) / f"{p}.gz"
        if not f.is_file():
            raise StickError("bad_manifest", f"清单里的 {p} 缺 {rel(f)}：重新 stick www build")
        size = f.stat().st_size
        if size > FILE_MAX:
            raise StickError("too_large", f"{p}.gz 超过 2 MB")
        if isinstance(e, dict) and e.get("gz") not in (None, size):
            raise StickError("bad_manifest", f"{p}.gz 是 {size} 字节，清单写 {e.get('gz')}：重新 stick www build")
    return m, raw


def www_push(c: Client, dist: Optional[str] = None, progress: Progress = None) -> dict:
    """按清单逐个 PUT /v1/fs 到 /www/<路径>.gz，最后写 /www/manifest.json，再删掉 /www 下清单里没有的旧文件。"""
    d = _local_path(dist or DIST)
    m, raw = read_www_manifest(d)
    names = sorted(m["files"])
    stored = {p: p if (m["files"][p] or {}).get("plain") else f"{p}.gz" for p in names}   # 设备上的文件名
    total = sum((d / stored[p]).stat().st_size for p in names) + len(raw)
    t0 = time.monotonic()
    done = 0
    for i, p in enumerate(names, 1):
        f = d / stored[p]
        c.fs_put(f"{WWW_DIR}/{stored[p]}", f)
        done += f.stat().st_size
        _say(progress, f"[{i}/{len(names) + 1}] {stored[p]} {fmt_size(f.stat().st_size)}（共 {fmt_size(done)} / "
                       f"{fmt_size(total)}）")
    c.fs_put(f"{WWW_DIR}/manifest.json", raw)
    _say(progress, f"[{len(names) + 1}/{len(names) + 1}] manifest.json {fmt_size(len(raw))}")
    keep = set(stored.values()) | {"manifest.json"}
    keep_dirs = {"/".join(k.split("/")[:i]) for k in keep for i in range(1, k.count("/") + 1)}
    r_files, r_dirs = _remote_tree(c, WWW_DIR)
    deleted: list[str] = []
    for rd in sorted(r_dirs, key=len):
        if rd not in keep_dirs and not any(rd.startswith(x + "/") for x in deleted):
            c.fs_delete(f"{WWW_DIR}/{rd}", recursive=True)
            deleted.append(rd)
    for rf in r_files:
        if rf not in keep and not any(rf.startswith(x + "/") for x in deleted):
            c.fs_delete(f"{WWW_DIR}/{rf}")
            deleted.append(rf)
    res = {"ok": True, "dir": rel(d), "uploaded": len(names) + 1, "bytes": total, "deleted": deleted,
           "seconds": round(time.monotonic() - t0, 2)}
    res.update({k: v for k, v in _www_summary(m).items() if k in ("version", "api", "built")})
    return res


def www_status(c: Client, dist: Optional[str] = None) -> dict:
    """本地 web/dist/manifest.json 与设备 /v1/info 的 www 段对比：same = 版本一致。"""
    local = None
    d = _local_path(dist or DIST)
    try:
        m, _ = read_www_manifest(d)
        local = _www_summary(m)
        local["dir"] = rel(d)
    except StickError as e:
        local_err = e.message
    else:
        local_err = None
    info = c.info()
    dev = info.get("www") if "www" in info else None
    res = {"ok": True, "id": info.get("id"), "local": local, "device": dev,
           "same": bool(local and dev and local.get("version") == dev.get("version"))}
    if local_err:
        res["local_error"] = local_err
    if "www" not in info:
        res["note"] = "设备的 /v1/info 没有 www 段（固件还不支持设备网页？）"
    return res


# ==== 按 BOOT 配对（第 6 节） ====
PAIR_POLL_S = 0.5
PAIR_GRACE_S = 5.0


def default_pair_name() -> str:
    """屏幕上显示的请求方名字（≤ 32 字节）：本机名 · stick。"""
    host = socket.gethostname() or "电脑"
    return _cut(f"{host} · stick", 32)


def _cut(s: str, n: int) -> str:
    b = s.encode("utf-8")[:n]
    return b.decode("utf-8", "ignore")


def find_url(device: Optional[str] = None, url: Optional[str] = None, timeout: float = 2.0) -> str:
    """配对前找设备：--url 直接用；-d 先按已配对的记录（上次 IP）再 mDNS；都没给时 mDNS 只找到一台就用它。
    没给的取环境变量 STICK_DEVICE / STICK_URL（同 ops.make_connect）。"""
    device = device or os.environ.get("STICK_DEVICE") or None
    url = url or os.environ.get("STICK_URL") or None
    if url:
        return url if "://" in url else f"http://{url}"
    if device:
        e = devices.get(device) or {}
        return discover.resolve(device, e.get("last_ip"), timeout)
    found = discover.browse(timeout)
    if len(found) == 1:
        return found[0]["url"]
    if not found:
        raise StickError("unreachable", "局域网里没找到设备（mDNS）：确认设备通电、和电脑在同一网络，或用 --url 指定")
    raise StickError("ambiguous_device", f"找到多台设备，用 -d 或 --url 指定：{', '.join(d['id'] for d in found)}")


def pair_wifi(url: str, name: Optional[str] = None, progress: Progress = None, poll: float = PAIR_POLL_S) -> dict:
    """经 Wi-Fi 配对：POST /v1/pair → 设备屏幕弹 4 位数字 → 人单击 BOOT 允许 → 取 key 存进 secrets/devices.json。"""
    c = Client(url, timeout=5)
    info = c.info()
    dev_id = info.get("id")
    if not dev_id:
        raise StickError("bad_response", "/v1/info 里没有 id")
    name = name or default_pair_name()
    if not 1 <= len(name.encode("utf-8")) <= 32:
        raise StickError("bad_args", "名字要 1–32 字节（UTF-8），显示在设备屏幕上")
    try:
        r = c.request("POST", "/v1/pair", json_body={"name": name}, auth=False).json()
    except StickError as e:
        if e.status == 404:
            raise StickError("unsupported", "这台设备的固件还不支持 Wi-Fi 配对：用 stick pair --port（USB 串口）") from e
        if e.code == "busy":
            raise StickError("busy", "设备上已有一个配对请求在等：等它过期（30 秒）或在设备上双击 BOOT 拒绝后再试") from e
        raise
    pid, code, exp = r.get("id"), r.get("code"), int(r.get("expires_s") or 30)
    if not pid:
        raise StickError("bad_response", "POST /v1/pair 没回 id")
    _say(progress, f"设备 {dev_id} 屏幕上会出现 {code}，核对后单击 BOOT 允许（双击拒绝，{exp} 秒内有效）")
    deadline = time.monotonic() + exp + PAIR_GRACE_S
    while True:
        time.sleep(poll)
        s = c.request("GET", f"/v1/pair?id={urllib.parse.quote(pid)}", auth=False).json()
        st = s.get("state")
        if st == "approved":
            key = s.get("key") or ""
            break
        if st == "denied":
            raise StickError("denied", "设备上拒绝了配对（双击了 BOOT）")
        if st == "expired":
            raise StickError("expired", f"{exp} 秒内没按 BOOT，配对请求过期了：再跑一次")
        if time.monotonic() > deadline:
            raise StickError("timeout", "等设备允许超时")
    try:
        kb = bytes.fromhex(key)
    except ValueError:
        kb = b""
    if len(kb) != 32:
        raise StickError("bad_response", "设备给的密钥不是 64 位十六进制")
    try:
        Client(url, kb, timeout=5).status()
    except StickError as e:
        raise StickError("bad_key", f"拿到的密钥验不过：{e.code} {e.message}") from e
    netloc = urllib.parse.urlsplit(c.url).netloc
    devices.add(dev_id, key, netloc)
    fw = info.get("fw") or {}
    return {"ok": True, "id": dev_id, "via": "wifi", "url": c.url, "code": code, "mode": info.get("mode"),
            "version": fw.get("version"), "build": fw.get("build"), "ip": (info.get("wifi") or {}).get("ip")}


# ==== 宏（第 7 节） ====
EVENT_WAIT_S = 3.0    # select / run / stop 之后等播放器回事件的秒数


def _where(sd: bool) -> str:
    return "sd" if sd else "fs"


def _name(name: str) -> str:
    why = mac.check_name(name)
    if why:
        raise StickError("bad_name", why)
    return name


def _read(c: Client, name: str, where: str) -> Optional[bytes]:
    """设备上宏文件原文；不在返回 None。"""
    path = mac.remote_path(name, where)
    try:
        if where == "sd":
            return c.sd_get_chunk(path, 0, mac.FILE_MAX + 1)[0]
        return c.fs_get(path)
    except StickError as e:
        if e.code == "not_found" or e.status == 404:
            return None
        raise


def _list_dir(c: Client, where: str) -> list[dict]:
    try:
        r = c.sd_list(mac.SD_DIR) if where == "sd" else c.fs_list(mac.FS_DIR)
    except StickError as e:
        if e.code == "not_found" or e.status == 404:
            return []
        raise
    return [{"name": e["name"][:-5], "size": e.get("size")} for e in r.get("entries", [])
            if not e.get("dir") and mac.is_macro_file(e["name"])]


def _usb_kind(c: Client) -> str:
    """设备现在的 USB 模式对应哪种宏（xinput → gamepad，其余 keyboard）；问不到按 keyboard。"""
    try:
        return "gamepad" if (c.info().get("hid") or {}).get("usb") == "xinput" else "keyboard"
    except StickError:
        return "keyboard"


def macro_current(c: Client, want: Optional[str] = None) -> Optional[dict]:
    """当前宏。两种模式各记各的（12-09）：键盘鼠标模式一个、手柄模式一个，want（keyboard / gamepad）省略按设备现在的
    USB 模式。读 /data/macro/_current.json：顶层是播放器上次启动时那个模式的（带 kind），slots 里是两种各自记着的；
    读不到（或坏了）退回播放器 kv.json 里的 cur（键盘宏）/ cur_pad（手柄宏）。旧播放器写的文件没有 kind，原样用顶层。"""
    want = want or _usb_kind(c)

    def of_file(d):
        if isinstance(d, dict) and d.get("kind") in mac.MACRO_KINDS and d["kind"] != want:
            return (d.get("slots") or {}).get(want)
        return d

    for f, pick in ((mac.CURRENT_FILE, of_file), (mac.KV_FILE, lambda d: d.get("cur_pad" if want == "gamepad" else "cur"))):
        try:
            d = json.loads(c.fs_get(f"{mac.FS_DIR}/{f}"))
            cur = pick(d)
        except StickError as e:
            if e.code == "not_found" or e.status == 404:
                continue
            raise
        except (ValueError, AttributeError):
            continue
        if isinstance(cur, dict) and isinstance(cur.get("name"), str):
            return {"where": "sd" if cur.get("where") == "sd" else "fs", "name": cur["name"], "kind": want, "from": f}
    return None


def _player_state(c: Client) -> dict:
    st = c.apps()
    running = st.get("running") == mac.APP_ID and st.get("state") == "running"
    installed = any(a.get("id") == mac.APP_ID for a in st.get("apps", []))
    res = {"installed": installed, "running": running, "app": st.get("running"), "state": st.get("state")}
    if running:
        try:
            mon = c.monitor()
            if mon.get("owner") == "app":
                res["monitor"] = mon.get("status")
        except StickError:
            pass
    return res


def macro_ls(c: Client, detail: bool = True, all_kinds: bool = False) -> dict:
    """设备与 TF 卡两组宏（detail 时逐个取 JSON 看 kind / mode / steps / author / rev）、当前宏、播放器状态。
    默认只列和设备 USB 模式同种的宏（hid → 键盘宏，xinput → 手柄宏；12-09），all_kinds 两种都列；
    结果带 usb、kind（这次列的种类，all_kinds 时为 None）与 hidden（藏起来的另一种有几个）。读不了的宏照列。"""
    try:
        usb = (c.info().get("hid") or {}).get("usb") or "hid"
    except StickError:
        usb = "hid"
    want = None if all_kinds or not detail else ("gamepad" if usb == "xinput" else "keyboard")
    hidden = 0
    cur = macro_current(c, "gamepad" if usb == "xinput" else "keyboard")
    groups: dict = {}
    sd_error = None
    for where in mac.WHERES:
        try:
            items = _list_dir(c, where)
        except StickError as e:
            if where == "sd" and e.code in ("no_card", "io_error", "sd_busy"):
                groups[where], sd_error = None, f"{e.code} {e.message}".strip()
                continue
            raise
        for it in items:
            it["current"] = bool(cur and cur["where"] == where and cur["name"] == it["name"])
            if detail:
                raw = _read(c, it["name"], where)
                try:
                    doc = json.loads(raw) if raw is not None else None
                    it.update(mac.summary(doc))
                    errs = mac.validate(doc)
                    if errs:
                        it["error"] = errs[0]
                except (ValueError, TypeError, AttributeError):
                    it["error"] = "不是合法的宏 JSON"
        if want:
            keep = [it for it in items if it.get("error") or it.get("kind", "keyboard") == want]
            hidden += len(items) - len(keep)
            items = keep
        groups[where] = items
    res = {"ok": True, "fs": groups["fs"], "sd": groups["sd"], "current": cur, "player": _player_state(c),
           "usb": usb, "kind": want, "hidden": hidden}
    if sd_error:
        res["sd_error"] = sd_error
    return res


def macro_get(c: Client, name: str, sd: bool = False, out: Optional[str] = None) -> dict:
    """取设备（或卡）上的宏 JSON；给 out 就存成缩进的 JSON 文件（之后可改了再 put）。"""
    where = _where(sd)
    raw = _read(c, _name(name), where)
    if raw is None:
        raise StickError("not_found", f"{'TF 卡' if sd else '设备'}上没有宏 {name}")
    try:
        doc = json.loads(raw)
    except ValueError as e:
        raise StickError("bad_macro", f"{name} 不是合法 JSON：{e}") from e
    res = {"ok": True, "name": name, "where": where, "path": mac.remote_path(name, where), "size": len(raw),
           "doc": doc}
    errs = mac.validate(doc)
    if errs:
        res["errors"] = errs
    if out:
        p = Path(out)
        if p.is_dir():
            p = p / mac.file_name(name)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        res["saved"] = rel(p)
    return res


def macro_put(c: Client, file: Optional[str] = None, doc: Optional[dict] = None, sd: bool = False,
              name: Optional[str] = None, force: bool = False, write_back: bool = True) -> dict:
    """校验 → rev 冲突检测（设备上已有且 rev 不同就拒绝，force 覆盖）→ rev 加 1 上传；file 给的本地文件 rev 跟着改。
    宏名：name > 文档的 name > 文件名；上传的文档 name 改成宏名。当前宏被更新且播放器空闲时让它 reload。"""
    if (file is None) == (doc is None):
        raise StickError("bad_args", "给宏文件或宏 JSON 其中一个")
    text = None
    if file is not None:
        p = _local_path(file)
        if not p.is_file():
            raise StickError("not_found", f"没有这个文件：{file}")
        text = p.read_bytes().decode("utf-8-sig")   # 原样（换行不转换），写回 rev 时不动别的
        try:
            doc = json.loads(text)
        except ValueError as e:
            raise StickError("bad_macro", f"{file} 不是合法 JSON：{e}") from e
    if not isinstance(doc, dict):
        raise StickError("bad_macro", "宏要是 JSON 对象")
    doc = dict(doc)
    name = _name(name or doc.get("name") or (Path(file).stem if file else ""))
    doc["name"] = name
    errs = mac.validate(doc)
    if errs:
        raise StickError("bad_macro", "；".join(errs[:5]) + (f"（共 {len(errs)} 处）" if len(errs) > 5 else ""),
                         data={"errors": errs})
    where = _where(sd)
    local_rev = doc.get("rev", 0)
    old = _read(c, name, where)
    remote_rev = None
    if old is not None:
        try:
            remote_rev = json.loads(old).get("rev", 0)
        except (ValueError, AttributeError):
            remote_rev = "坏的"
        if remote_rev != local_rev and not force:
            raise StickError("conflict", f"{'TF 卡' if sd else '设备'}上的 {name} 是 rev {remote_rev}，本地是 rev "
                                         f"{local_rev}：更新已有的宏要带设备上的 rev。先取设备上的合并（stick macro get / stick_macro_get），"
                                         f"或强制覆盖（--force / force=true）",
                             data={"remote_rev": remote_rev, "local_rev": local_rev})
    base = max(local_rev, remote_rev) if force and isinstance(remote_rev, int) else local_rev
    doc["rev"] = base + 1
    data = mac.compact(doc)
    path = mac.remote_path(name, where)
    if where == "sd":
        c.sd_put_chunk(path, data)
    else:
        c.fs_put(path, data)
    res = {"ok": True, "name": name, "where": where, "path": path, "rev": doc["rev"], "size": len(data),
           "replaced": old is not None, **{k: v for k, v in mac.summary(doc).items() if k in ("steps", "expanded")}}
    if text is not None and write_back:
        new_text = mac.set_rev_text(text, doc["rev"])
        if new_text is None:   # 没有 rev 字段：整个重写
            new_text = json.dumps(mac.with_rev(json.loads(text), doc["rev"]), ensure_ascii=False, indent=2) + "\n"
        _local_path(file).write_bytes(new_text.encode("utf-8"))
        res["local_rev"] = doc["rev"]
    cur = macro_current(c)
    if cur and cur["where"] == where and cur["name"] == name:
        pl = _player_state(c)
        if pl["running"] and (pl.get("monitor") or {}).get("state") != "running":
            ev = _player_call(c, {"cmd": "reload"}, ("selected",))
            res["reloaded"] = bool(ev)
        elif pl["running"]:
            res["note"] = "当前宏正在跑，没让播放器 reload：停下后再选一次（stick macro select / stick_macro_select）"
    return res


def macro_rm(c: Client, name: str, sd: bool = False) -> dict:
    where = _where(sd)
    path = mac.remote_path(_name(name), where)
    try:
        if where == "sd":
            c.sd_delete(path)
        else:
            c.fs_delete(path)
    except StickError as e:
        if e.code == "not_found" or e.status == 404:
            raise StickError("not_found", f"{'TF 卡' if sd else '设备'}上没有宏 {name}") from e
        raise
    res = {"ok": True, "name": name, "where": where, "path": path}
    cur = macro_current(c)
    if cur and cur["where"] == where and cur["name"] == name:
        res["note"] = "删的是当前宏：播放器下次 reload 或双击 BOOT 时换别的"
    return res


def _ensure_player(c: Client) -> Optional[str]:
    """宏播放器没在跑就启动它（会停掉别的应用）；返回被停掉的应用编号（或 None）。没装抛 no_player。"""
    pl = _player_state(c)
    if pl["running"]:
        return None
    if not pl["installed"]:
        raise StickError("no_player", "设备上没有宏播放器：先装上（stick push apps/macro / stick_push dir=apps/macro）")
    r = c.app_start(mac.APP_ID)
    if not r.get("ok"):
        raise StickError(r.get("error") or "app_error", f"宏播放器启动失败：{r.get('message', '')}")
    return pl["app"] if pl["app"] not in (None, mac.APP_ID) else ""


def _player_call(c: Client, data: dict, expect: tuple, wait: float = EVENT_WAIT_S) -> Optional[dict]:
    """发消息给播放器，等它回 expect 里的事件（或 error）；error 抛 macro_error，等不到返回 None。"""
    mark = c.app_events_mark()
    c.app_msg(data)
    end = time.monotonic() + wait
    while True:
        r = c.app_events(since=mark, max_n=64)
        for e in r.get("events", []):
            d = e.get("data")
            if e.get("app") != mac.APP_ID or not isinstance(d, dict):
                continue
            if d.get("ev") == "error":
                raise _macro_error(c, d)
            if d.get("ev") in expect:
                return d
        mark = r.get("next", mark)
        if time.monotonic() > end:
            return None
        time.sleep(0.1)


MACRO_RESUME = ("应用按键已被急停暂停：长按 BOOT 约 1 秒恢复（单击也能恢复，但会同时运行当前宏），"
                "或 stick_start macro 重启播放器（命令行 stick start macro）")


def _macro_error(c: Client, d: dict) -> StickError:
    """播放器的 error 事件 → macro_error。应用来源被急停暂停（GET /v1/hid 的 app_paused）时带 resume 说怎么恢复。"""
    msg = d.get("message") or "播放器报错"
    data: dict = {"event": d}
    paused = None
    try:
        paused = c.hid().get("app_paused")
    except StickError:
        pass
    if paused or (paused is None and ("急停" in msg or "BOOT" in msg)):
        data.update(app_paused=True, resume=MACRO_RESUME)
        if "stick_start" not in msg and "长按" not in msg:
            msg += f"（{MACRO_RESUME}）"
    return StickError("macro_error", msg, data=data)


def _cmd(c: Client, data: dict, expect: tuple) -> dict:
    started = _ensure_player(c)
    ev = _player_call(c, data, expect)
    res = {"ok": True, "event": ev, "confirmed": ev is not None}
    if started is not None:
        res["player_started"] = True
        if started:
            res["stopped_app"] = started
    if ev is None:
        res["note"] = f"{EVENT_WAIT_S:g} 秒内没收到播放器的回音：看看事件（stick events / stick_events）"
    return res


def macro_select(c: Client, name: str, sd: bool = False) -> dict:
    """设为当前宏（播放器没在跑就先启动它）。"""
    where = _where(sd)
    res = _cmd(c, {"cmd": "select", "name": _name(name), "where": where}, ("selected",))
    res.update(name=name, where=where)
    return res


ROUNDS_MAX = 20


def macro_run(c: Client, name: Optional[str] = None, sd: bool = False, rounds: Optional[int] = None) -> dict:
    """跑当前宏；给 name 就试运行那个宏（不改当前宏，按 once 跑一遍，loop 的也只跑一轮）。会真的按键。
    rounds（1–20）：跑几轮后停，用来试跑 loop 宏（12-03 起的播放器；旧播放器不认，started 事件里没有 rounds 时带 note）。"""
    if rounds is not None and (isinstance(rounds, bool) or not isinstance(rounds, int)
                               or not 1 <= rounds <= ROUNDS_MAX):
        raise StickError("bad_args", f"rounds 要是 1–{ROUNDS_MAX} 的整数（跑几轮后停），现在是 {rounds!r}")
    data: dict = {"cmd": "run"}
    if name is not None:
        data.update(name=_name(name), where=_where(sd))
    elif sd:
        raise StickError("bad_args", "sd 要和宏名一起用（不给名字就跑当前宏）")
    if rounds is not None:
        data["rounds"] = rounds
    res = _cmd(c, data, ("started",))
    ev = res.get("event") or {}
    res.update(name=ev.get("name", name), where=ev.get("where"), trial=name is not None)
    if rounds is not None:
        res["rounds"] = ev.get("rounds", rounds)
        if ev and "rounds" not in ev and not ev.get("already"):
            note = "播放器的 started 事件里没有 rounds：旧播放器不认它，只按原样跑（试跑一轮 / loop 一直跑）"
            res["note"] = f"{res['note']}；{note}" if res.get("note") else note
    return res


PLAN_TRACE_MAX = 200


def macro_plan(c: Client, name: Optional[str] = None, sd: bool = False, file: Optional[str] = None,
               doc: Optional[dict] = None, trace: int = 20, json_out: bool = False) -> dict:
    """试走一个宏：播放器按真正播放的规则解析、展开，报会做什么（每步换成的 HID 调用、一轮步数与估计用时），
    **不按键**、不改当前宏、不停正在跑的。宏取设备上的（name，sd 取 TF 卡上的），或本机文件 / 宏对象（file / doc，
    不上传）。trace：走前几步（0–200，默认 20）；json_out：带回播放器规范化后的 JSON。宏不合规抛 bad_macro。
    播放器没在跑会先启动它（和 select、run 一样；前台若是别的应用会被停掉，结果带 stopped_app）。"""
    given = [x is not None for x in (name, file, doc)]
    if sum(given) != 1:
        raise StickError("bad_args", "name、file、doc 给一个：设备上的宏名，或本机宏文件，或宏对象")
    if isinstance(trace, bool) or not isinstance(trace, int) or not 0 <= trace <= PLAN_TRACE_MAX:
        raise StickError("bad_args", f"trace 要是 0–{PLAN_TRACE_MAX} 的整数（走前几步）")
    data: dict = {"cmd": "plan", "trace": trace}
    if json_out:
        data["json"] = True
    if name is not None:
        data.update(name=_name(name), where=_where(sd))
    else:
        if sd:
            raise StickError("bad_args", "sd 只和宏名一起用")
        if file is not None:
            try:
                doc = json.loads(Path(file).read_text(encoding="utf-8"))
            except FileNotFoundError:
                raise StickError("not_found", f"本机没有这个文件：{file}")
            except ValueError as e:
                raise StickError("bad_macro", f"{file} 不是合法 JSON：{e}")
        data["doc"] = doc
    res = _cmd(c, data, ("plan",))
    ev = res.get("event") or {}
    if ev.get("ok") is False:
        raise StickError("bad_macro", ev.get("message") or "宏不合规", data={"event": ev})
    for k in ("name", "where", "mode", "objects", "total", "est_ms", "trace", "trace_cut", "json", "json_bytes", "json_cut"):
        if k in ev:
            res[k] = ev[k]
    return res


def macro_stop(c: Client) -> dict:
    """停下正在跑的宏（松开全部）；播放器没在跑就什么都不做。running 说的是宏播放器（应用 macro）在不在跑，
    was_running 说的是停之前有没有宏在跑；sent_keys 是这一轮实际发出的 HID 动作数（新播放器的 stopped 事件带）。"""
    pl = _player_state(c)
    if not pl["running"]:
        return {"ok": True, "running": False, "was_running": False, "note": "宏播放器没在跑，也就没有宏在跑"}
    ev = _player_call(c, {"cmd": "stop"}, ("stopped",))
    res = {"ok": True, "running": True, "event": ev, "confirmed": ev is not None,
           "was_running": bool(ev and not ev.get("idle"))}
    if ev and "sent_keys" in ev:
        res["sent_keys"] = ev["sent_keys"]
    return res

