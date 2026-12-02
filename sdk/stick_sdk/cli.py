"""stick-sdk 命令行：体检、执行 / 预览计划文件、看屏幕与窗口。

    stick-sdk selftest [--no-pointer] [--json]
    stick-sdk run PLAN.json [--dry-run] [--verify] [--sim] [--json]
    stick-sdk preview PLAN.json [--json]
    stick-sdk show PLAN.json [-o FILE] [--open] [--json]
    stick-sdk windows [--class C] [--process P] [--title T] [--match exact|contains] [--limit N] [--json]
    stick-sdk screen [--json]
    stick-sdk gain [--reset [KEY|all]] [--json]

设备参数 -d/--device、--url、--key 同硬件层 `stick`（命令前后都可以写），也认环境变量 STICK_DEVICE / STICK_URL / STICK_KEY。
--json 原样输出一行 JSON；失败（含 verify 不一致、体检有失败项）退出码 1。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Callable, Optional

from stick.client import StickError

from . import run as R
from . import gainstore, selftest
from .plan import Plan
from .screen import Display, Rect, Screen, WindowQuery

# 测试注入点：返回替身 Screen 的工厂；None = 真屏幕
SCREEN: Optional[Callable[[], Screen]] = None


# ---- 公共 ----
def _dev(a) -> dict:
    env = os.environ.get
    return {"device": a.device or env("STICK_DEVICE") or None, "url": a.url or env("STICK_URL") or None,
            "key": a.key or env("STICK_KEY") or None}


def _screen() -> Screen:
    return SCREEN() if SCREEN else Screen()


def _session(a) -> R.Session:
    """命令行用的会话（设备惰性连接）。"""
    return R.connect(**_dev(a), screen=SCREEN() if SCREEN else None)


def _emit(a, r: dict, human: Callable[[dict], str]) -> None:
    if a.json:
        print(json.dumps(r, ensure_ascii=False))
    else:
        print(human(r))


def _s(ms) -> str:
    return f"{(ms or 0) / 1000:.1f} 秒"


def _fail_text(r: dict) -> str:
    s = f"失败：{r.get('error')}  {r.get('message', '')}".rstrip()
    if r.get("step") is not None and "第" not in str(r.get("message", "")):
        s += f"（第 {r['step']} 步）"
    return s


def _load_plan(path: str) -> dict:
    p = Path(path)
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise StickError("bad_args", f"找不到计划文件 {p}") from None
    except (OSError, ValueError) as e:
        raise StickError("bad_plan", f"读不了计划文件 {p}：{e}") from None
    if not isinstance(d, dict):
        raise StickError("bad_plan", "计划文件必须是一个 JSON 对象")
    return d


# ---- 预览（dry_run 的摘要） ----
def _dist(d) -> str:
    return "—" if not d else f"中位 {d.get('median')}（p10 {d.get('p10')} / p90 {d.get('p90')}）"


def _preview_text(r: dict) -> str:
    if not r.get("ok"):
        return _fail_text(r)
    segs = r.get("segments") or []
    recs = sum(s["records"] for s in segs)
    st = r.get("stats") or {}
    approx = "（含闭环，估计）" if st.get("approx") else ""
    lines = [f"规划 {_s(r['planned_ms'])}{approx}，{len(segs)} 段，{recs} 条记录，同步点 {r.get('syncs', 0)} 个"
             + (f"，编译 {r['compile_ms']} ms" if "compile_ms" in r else "")]
    for k, s in enumerate(segs):
        a, b = s["steps"]
        rng = f"{a + 1}" if b <= a + 1 else f"{a + 1}–{b}"
        lines.append(f"  段 {k}：步骤 {rng}，{s['records']} 条，{_s(s['planned_ms'])}"
                     + ("，之后同步" if s.get("sync") else ""))
    lines.append(f"按住 ms：{_dist(st.get('dwell_ms'))}；键间隔 ms：{_dist(st.get('flight_ms'))}；"
                 f"峰值速度 {st.get('peak_speed_px') or '—'} 像素/ms")
    if r.get("pointing"):
        lines.append("副屏闭环：" + "、".join(f"第 {p['step']} 步 → {p['target']}" for p in r["pointing"]))
    if r.get("seed") is not None:
        lines.append(f"种子 {r['seed']}")
    if r.get("cursor"):
        lines.append(f"预计光标停在 {tuple(r['cursor'])}")
    return "\n".join(lines)


def _verify_text(v: dict) -> str:
    if v.get("ok") is None:
        return f"核对：跳过（{v.get('skipped')}）"
    k, b, p = v.get("keys") or {}, v.get("buttons") or {}, v.get("pointer") or {}
    s = (f"核对：{'一致' if v['ok'] else '不一致'}（键 {k.get('seen')}/{k.get('planned')}、"
         f"鼠标键 {b.get('seen')}/{b.get('planned')}、绝对点 {p.get('abs_points')} 个误差 {p.get('abs_max_err')}、"
         f"相对 {p.get('rel_seen')}/{p.get('rel_planned')}）")
    if v.get("note"):
        s += f"\n  {v['note']}"
    return s


def _run_text(r: dict) -> str:
    if r.get("dry_run"):
        return _preview_text(r)
    if not r.get("ok"):
        s = _fail_text(r)
    else:
        s = (f"完成：实际 {_s(r.get('elapsed_ms'))}（规划 {_s(r.get('planned_ms'))}），{len(r.get('segments') or [])} 段，"
             f"光标停在 {tuple(r['cursor']) if r.get('cursor') else '未知'}")
        if r.get("pointing"):
            s += (f"\n副屏闭环：同步 {r.get('syncs')} 次，误差 "
                  + " / ".join(str(p.get("error_px")) for p in r["pointing"]) + " 像素")
    if isinstance(r.get("verify"), dict):
        s += "\n" + _verify_text(r["verify"])
    if isinstance(r.get("sim"), dict):
        s += "\n" + _sim_text(r["sim"])
    return s


def _sim_text(m: dict) -> str:
    """替身执行的摘要：终点光标、打出的文字、组合键、点击、拖动、滚轮、没松开的。"""
    lines = [f"替身：光标停在 {tuple(m.get('cursor') or ())}，共 {m.get('records', 0)} 条记录"]
    if m.get("text"):
        lines.append(f"  打出：{json.dumps(m['text'], ensure_ascii=False)}")
    if m.get("keys"):
        lines.append("  按键：" + "  ".join(m["keys"]))
    for c in m.get("clicks") or []:
        n = c.get("count", 1)
        lines.append(f"  点击：{c.get('button')} {tuple(c['at'])}" + (f" × {n}" if n > 1 else ""))
    for d in m.get("drags") or []:
        lines.append(f"  拖动：{d.get('button')} {tuple(d['from'])} → {tuple(d['to'])}")
    w = m.get("wheel") or [0, 0]
    if any(w):
        lines.append(f"  滚轮：横 {w[0]}，竖 {w[1]}")
    held = m.get("held") or {}
    if held.get("keys") or held.get("buttons"):
        lines.append(f"  没松开：{' '.join(held.get('keys', []) + held.get('buttons', []))}")
    return "\n".join(lines)


# ---- 子命令 ----
def cmd_run(a) -> int:
    d = _load_plan(a.plan)
    if a.dry_run:
        d["dry_run"] = True
    if a.verify:
        d["verify"] = True
    if a.sim:
        from .sim import Sim
        r = Sim.from_screen(_screen()).run_plan(d)
    else:
        r = R.run_plan(d, **_dev(a), screen=SCREEN() if SCREEN else None)
    _emit(a, r, _run_text)
    return 0 if r.get("ok") and (r.get("verify") or {}).get("ok") is not False else 1


def cmd_preview(a) -> int:
    d = _load_plan(a.plan)
    d["dry_run"] = True
    try:
        plan = Plan.from_json(d)
    except StickError as e:
        r = R._fail(e)
    else:
        with _session(a) as s:
            t0 = time.perf_counter()
            r = s.run(plan)
            r["compile_ms"] = int((time.perf_counter() - t0) * 1000)
    _emit(a, r, _preview_text)
    return 0 if r.get("ok") else 1


def cmd_show(a) -> int:
    from . import viz
    d = _load_plan(a.plan)
    plan = Plan.from_json(d)                   # 坏计划抛 StickError，main 统一报
    out = Path(a.output) if a.output else Path(a.plan).with_suffix(".html")
    with _session(a) as s:
        path = viz.show(plan, s, out)
    r = {"ok": True, "path": str(path.resolve())}
    _emit(a, r, lambda r: f"已生成：{r['path']}")
    if a.open:
        try:
            os.startfile(r["path"])            # Windows：默认浏览器
        except AttributeError:
            import webbrowser
            webbrowser.open(path.resolve().as_uri())
    return 0


_MARK = {True: "通过", False: "失败", None: "跳过"}


def cmd_selftest(a) -> int:
    try:
        sess = _session(a)
    except RuntimeError:                       # 非 Windows：没有真屏幕，只做离线项
        sess = None
    if not a.json:
        print("stick-sdk 体检" + ("（会按 F13–F17，并移动光标后放回原处）" if sess is not None and not a.no_pointer
                                 else "（会按 F13–F17）" if sess is not None else ""))

    def progress(name, c):
        if c is not None and not a.json:
            print(f"  [{_MARK[c['ok']]}] {name:<16} {c['detail']}  （{c['ms']} ms）", flush=True)
    try:
        r = selftest.run(sess, pointer=not a.no_pointer, progress=progress)
    finally:
        if sess is not None:
            sess.close()
    if a.json:
        print(json.dumps(r, ensure_ascii=False))
    else:
        n = {k: sum(1 for c in r["checks"] if c["ok"] is k) for k in (True, False, None)}
        print(f"{'通过' if r['ok'] else '有失败项'}：{n[True]} 通过、{n[False]} 失败、{n[None]} 跳过，"
              f"用时 {_s(r['elapsed_ms'])}")
    return 0 if r["ok"] else 1


def _display_of(r: Rect, displays: list[Display]) -> Optional[str]:
    """与窗口矩形重叠面积最大的显示器（同 mcp_server 的 windows 工具）。"""
    best, area = None, 0
    for d in displays:
        w = min(r.right, d.rect.right) - max(r.left, d.rect.left)
        h = min(r.bottom, d.rect.bottom) - max(r.top, d.rect.top)
        if w > 0 and h > 0 and w * h > area:
            best, area = d, w * h
    return None if best is None else ("primary" if best.primary else "secondary")


_WHERE = {"primary": "主屏", "secondary": "副屏", None: "不在屏上"}


def cmd_windows(a) -> int:
    if a.limit < 1:
        raise StickError("bad_args", "--limit 至少是 1")
    s = _screen()
    q = None
    if a.cls or a.process or a.title:
        q = WindowQuery(a.cls, a.process, a.title, a.match)
        try:
            q.check()
        except ValueError as e:
            raise StickError("bad_args", str(e)) from None
    displays = s.displays()
    fg = s.backend.foreground()
    hits = [w for w in s.backend.windows() if q is None or q.matches(w)]
    out = [{"hwnd": w.hwnd, "title": w.title, "class": w.cls, "process": w.process, "rect": w.rect.to_json(),
            "client": w.client.to_json(), "foreground": w.hwnd == fg, "display": _display_of(w.rect, displays)}
           for w in hits[:a.limit]]
    r = {"ok": True, "windows": out, "total": len(hits), "truncated": len(hits) > a.limit}

    def human(r):
        if not r["windows"]:
            return "没有匹配的窗口"
        lines = [f"{'*' if w['foreground'] else ' '} {w['hwnd']:#x}  {w['class']}  {w['process']}  "
                 f"{_WHERE[w['display']]}  客户区 {w['client']}  “{w['title']}”" for w in r["windows"]]
        tail = f"共 {r['total']} 个" + (f"，只列前 {len(r['windows'])} 个（--limit）" if r["truncated"] else "")
        return "\n".join(lines + [tail + "；* 是前台"])
    _emit(a, r, human)
    return 0


def cmd_screen(a) -> int:
    s = _screen()
    r = {"ok": True, **s.to_json(), "device_local": R.device_local(s if SCREEN else None)}

    def human(r):
        lines = [f"显示器 {len(r['displays'])} 台："]
        for d in r["displays"]:
            l, t, rr, b = d["rect"]
            lines.append(f"  {'主屏' if d['primary'] else '副屏'} {d['rect']}  {rr - l}×{b - t}"
                         + ("（绝对指针覆盖）" if d["rect"] == r["abs_area"] else "（相对闭环）"))
        f = r["foreground"]
        lines.append("前台：没有" if f is None else
                     f"前台：{f['class']}  {f['process']}  “{f['title']}”  客户区 {f['client']}")
        lines.append(f"光标：{tuple(r['cursor'])}")
        dl = r["device_local"]
        lines.append("设备：" + ("插在本机" if dl else "不在本机（只能指主屏，verify 跳过）" if dl is False
                               else "不知道是否在本机"))
        return "\n".join(lines)
    _emit(a, r, human)
    return 0


def _bands(g: dict) -> str:
    b, v = g.get("bounds", []), g.get("gains", [])
    parts = [f"≤{x} {y:.2f}" for x, y in zip(b, v)]
    if b and len(v) > len(b):
        parts.append(f">{b[-1]} {v[-1]:.2f}")
    return "  ".join(parts)


def _sig_text(sig: dict) -> str:
    n = len(sig.get("displays") or [])
    m = sig.get("mouse")
    if not m:
        return f"{n} 台显示器"
    acc = m.get("accel") or [0, 0, 0]
    return f"{n} 台显示器 · 鼠标速度 {m.get('speed')} · 提高指针精确度{'开' if acc[2] else '关'}"


def cmd_gain(a) -> int:
    cur = None
    try:
        cur = gainstore.key_of(gainstore.signature(_screen()))
    except Exception:                      # 读不到屏幕：只列存档
        pass
    if a.reset is not None:
        n = gainstore.reset(None if a.reset == "all" else a.reset)
        r = {"ok": True, "removed": n, "path": str(gainstore.path())}
        _emit(a, r, lambda r: f"已删除 {r['removed']} 条增益存档")
        return 0
    es = gainstore.entries()
    r = {"ok": True, "path": str(gainstore.path()), "current": cur, "entries": es}

    def human(r):
        lines = [f"增益存档：{r['path']}"]
        if not r["entries"]:
            lines.append("暂无存档：相对闭环指向（副屏或无绝对指针）跑过后自动记下")
        for e in r["entries"]:
            mark = "*" if e["key"] == r["current"] else " "
            lines.append(f"{mark} {e['key']}  {_sig_text(e.get('sig') or {})}")
            lines.append(f"    增益（每帧计数 → 像素/计数）{_bands(e.get('gain') or {})}"
                         f"  ·  更新 {e.get('updates', 0)} 次  ·  {str(e.get('updated', ''))[:16].replace('T', ' ')}")
        return "\n".join(lines)
    _emit(a, r, human)
    return 0


# ---- 解析 ----
def _common(p: argparse.ArgumentParser, sub: bool) -> None:
    """设备参数与 --json：主命令与子命令上都能写（子命令上的默认值 SUPPRESS，不覆盖写在前面的）。"""
    d = argparse.SUPPRESS if sub else None
    p.add_argument("-d", "--device", default=d, help="设备编号（或唯一前缀 / 后缀）；只有一台时可省；也认 STICK_DEVICE")
    p.add_argument("--url", default=d, help="直接指定设备地址，如 http://192.168.1.20；也认 STICK_URL")
    p.add_argument("--key", default=d, help="直接指定密钥（64 位十六进制）；也认 STICK_KEY")
    p.add_argument("--json", action="store_true", default=argparse.SUPPRESS if sub else False, help="输出一行 JSON")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="stick-sdk", description="键灵软件层 SDK 命令行（docs/sdk.md）")
    _common(p, False)
    sub = p.add_subparsers(dest="cmd", required=True, metavar="命令")

    def add(name, fn, help_):
        s = sub.add_parser(name, help=help_, description=help_)
        _common(s, True)
        s.set_defaults(fn=fn)
        return s

    s = add("selftest", cmd_selftest, "体检：编译示例、拟人可复现、屏幕、设备在本机时带核对实跑一份计划（按 F13–F17、移动光标后放回）")
    s.add_argument("--no-pointer", action="store_true", help="实跑只按键，不移动光标")
    s = add("run", cmd_run, "执行一个 JSON 计划文件（会真的操作电脑）")
    s.add_argument("plan", help="计划 JSON 文件")
    s.add_argument("--dry-run", action="store_true", help="只编译不执行（不碰设备）")
    s.add_argument("--verify", action="store_true", help="执行期间用 Raw Input 核对（设备在本机时有效）")
    s.add_argument("--sim", action="store_true", help="在替身上执行：照本机显示器与窗口布局，不碰设备、不动光标")
    s = add("preview", cmd_preview, "只编译计划：段、记录数、规划时长、同步点估计、统计")
    s.add_argument("plan", help="计划 JSON 文件")
    s = add("show", cmd_show, "计划可视化：只编译，画成 HTML（桌面上的指针路径与标记、按键时间轴）")
    s.add_argument("plan", help="计划 JSON 文件")
    s.add_argument("-o", "--output", help="输出文件（默认计划旁边的同名 .html）")
    s.add_argument("--open", action="store_true", help="生成后用默认浏览器打开")
    s = add("windows", cmd_windows, "列出可见顶层窗口（Z 序从上到下）")
    s.add_argument("--class", dest="cls", help="窗口类名（精确）")
    s.add_argument("--process", help="进程 exe 名（不分大小写）")
    s.add_argument("--title", help="窗口标题（不分大小写，按 --match）")
    s.add_argument("--match", choices=("exact", "contains"), default="exact",
                   help="标题匹配方式（默认 exact，同计划与 MCP；找部分标题用 contains）")
    s.add_argument("--limit", type=int, default=30, help="最多列几个（默认 30）")
    add("screen", cmd_screen, "显示器、绝对指针覆盖范围、前台窗口、光标")
    s = add("gain", cmd_gain, "相对指向的增益存档：按显示器布局与鼠标设置记，当前这套标 *")
    s.add_argument("--reset", nargs="?", const="all", metavar="KEY", help="删除一条（给 KEY）或全部（不给）")
    return p


def main(argv: Optional[list[str]] = None) -> int:
    for st in (sys.stdout, sys.stderr):
        try:
            st.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    a = build_parser().parse_args(argv)
    try:
        return a.fn(a)
    except StickError as e:
        r = R._fail(e)
        if a.json:
            print(json.dumps(r, ensure_ascii=False))
        else:
            print(_fail_text(r), file=sys.stderr)
        return 1
    except RuntimeError as e:                  # 非 Windows 没有真屏幕等
        if a.json:
            print(json.dumps({"ok": False, "error": "no_screen", "message": str(e)}, ensure_ascii=False))
        else:
            print(f"失败：{e}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
