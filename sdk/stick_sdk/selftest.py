"""SDK 体检：离线的编译检查 + 本机屏幕 + 设备在本机时的一次带核对的实机运行。命令行是 `stick-sdk selftest`。

    from stick_sdk import selftest
    r = selftest.run()            # {"ok", "elapsed_ms", "checks": [{"name","ok","value","detail","ms"}]}

检查项（按顺序）：
    compile_examples  examples/plans/*.json 全部 Plan.from_json + validate；examples/pelican.py 的几何编成计划 dry_run
                      （替身屏幕，不需要画图），记录数与规划时长
    human_repro       同种子编译两次 Human 计划（type + move）记录完全相同；不同种子不同
    screen            显示器、主屏、abs_area、前台窗口、光标能读到
    verify_run        设备在本机：执行一份 verify 计划——F13–F16（含 shift 组合）、Human 风格 F17、主屏两个绝对点、
                      有副屏时副屏一个点（闭环）、最后回到开始时的光标位置；判定 verify.ok 为真、副屏闭环误差 ≤ 2 像素。
                      pointer=False 时只按键。不点击、不打字。
    gain              有副屏时：会话增益模型在 verify_run 后有更新
ok：True 通过、False 失败、None 跳过（依赖设备 / 本机的项条件不满足）。总的 ok = 没有失败项。
"""
from __future__ import annotations

import importlib.util
import json
import math
import sys
import time
from pathlib import Path
from typing import Callable, Optional

from stick import ops
from stick.client import StickError

from .compile import Caps, compile_plan_s2
from .plan import Human, Plan
from .screen import Display, FakeBackend, Frame, Rect, Screen

ROOT = Path(__file__).resolve().parent.parent
EXAMPLES = ROOT / "examples"         # 测试可以换掉
POINT_TOL_PX = 2                     # 副屏闭环到达误差上限（像素）
REPRO_SEEDS = (7, 8)

# 离线编译用的替身屏幕：主屏 1920×1080（与本机显示器无关，结果可复现）
OFFLINE_PRIMARY = Rect(0, 0, 1920, 1080)

Progress = Callable[[str, Optional[dict]], None]   # (检查名, None=开始 / 结果 dict=结束)


def _offline() -> tuple[Screen, Caps]:
    return Screen(FakeBackend(displays_=[Display(OFFLINE_PRIMARY, True)])), Caps(OFFLINE_PRIMARY, False)


def _check(name: str, ok: Optional[bool], value=None, detail: str = "") -> dict:
    return {"name": name, "ok": ok, "value": value, "detail": detail, "ms": 0}


def _skip(name: str, why: str) -> dict:
    return _check(name, None, None, why)


# ---- compile_examples ----
def _load_pelican(path: Path):
    spec = importlib.util.spec_from_file_location("_stick_sdk_example_pelican", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def check_compile_examples() -> dict:
    name = "compile_examples"
    if not EXAMPLES.is_dir():
        return _skip(name, f"找不到 {EXAMPLES}（不是源码目录安装）")
    plans, bad = {}, []
    for f in sorted((EXAMPLES / "plans").glob("*.json")):
        try:
            p = Plan.from_json(json.loads(f.read_text(encoding="utf-8")))
            p.validate()
            plans[f.name] = len(p.steps)
        except (StickError, ValueError) as e:
            bad.append(f"{f.name}：{getattr(e, 'code', 'json')} {e}")
    value: dict = {"plans": plans}
    pel = EXAMPLES / "pelican.py"
    if pel.is_file():
        try:
            m = _load_pelican(pel)
            from .run import Session
            scr, caps = _offline()
            plan = Plan(frame=Frame(m.CANVAS, (400, 300), fit="contain", margin=40), dry_run=True)
            for stroke in m.STROKES:
                plan.drag(stroke)
            t0 = time.perf_counter()
            r = Session(None, scr, caps).run(plan)
            cms = int((time.perf_counter() - t0) * 1000)
            if r.get("ok"):
                value["pelican"] = {"strokes": len(m.STROKES), "records": sum(s["records"] for s in r["segments"]),
                                    "segments": len(r["segments"]), "planned_ms": r["planned_ms"], "compile_ms": cms}
            else:
                bad.append(f"pelican.py：{r.get('error')} {r.get('message')}")
        except Exception as e:                     # noqa: BLE001  示例坏了算失败
            bad.append(f"pelican.py：{type(e).__name__}: {e}")
    else:
        bad.append("缺 pelican.py")
    if bad:
        return _check(name, False, value, "；".join(bad))
    pe = value.get("pelican", {})
    detail = (f"{len(plans)} 份计划合法；鹈鹕 {pe.get('strokes')} 笔 → {pe.get('records')} 条记录、"
              f"{pe.get('segments')} 段，规划 {pe.get('planned_ms', 0) / 1000:.1f} 秒（编译 {pe.get('compile_ms')} ms）")
    return _check(name, True, value, detail)


# ---- human_repro ----
def _human_plan(seed: int) -> Plan:
    return (Plan(style=Human(wpm=70, seed=seed))
            .type("Hello, World! 123\n").move_to((400, 300)).move_to((1500, 800)))


def check_human_repro() -> dict:
    name = "human_repro"
    scr, caps = _offline()

    def recs(seed):
        return compile_plan_s2(_human_plan(seed), scr, caps, (960, 540)).records
    a, b, c = recs(REPRO_SEEDS[0]), recs(REPRO_SEEDS[0]), recs(REPRO_SEEDS[1])
    value = {"records": len(a), "same_seed_equal": a == b, "other_seed_differs": a != c}
    if a != b:
        return _check(name, False, value, f"种子 {REPRO_SEEDS[0]} 编两次结果不同")
    if a == c:
        return _check(name, False, value, f"种子 {REPRO_SEEDS[0]} 与 {REPRO_SEEDS[1]} 编出一样的时间线")
    return _check(name, True, value, f"同种子两次一致（{len(a)} 条记录），换种子不同")


# ---- screen ----
def check_screen(session) -> dict:
    name = "screen"
    if session is None:
        return _skip(name, "非 Windows：没有本机屏幕")
    s = session.screen
    ds = s.displays()
    if not ds:
        return _check(name, False, None, "读不到显示器")
    prim = s.primary()
    fg = s.foreground()
    cur = s.cursor()
    abs_area = session.caps.abs_area
    value = {"displays": [{"rect": d.rect.to_json(), "primary": d.primary} for d in ds],
             "primary": prim.rect.to_json(), "abs_area": abs_area.to_json() if abs_area else None,
             "foreground": None if fg is None else {"class": fg.info.cls, "process": fg.info.process,
                                                    "title": fg.info.title},
             "cursor": list(cur), "cursor_local": bool(session.caps.cursor)}
    if abs_area != prim.rect:
        return _check(name, False, value, f"abs_area {value['abs_area']} 不是主屏 {value['primary']}")
    fgs = "没有前台窗口" if fg is None else f"前台 {fg.info.cls}（{fg.info.process}）"
    return _check(name, True, value, f"{len(ds)} 台显示器，主屏 {prim.rect.w}×{prim.rect.h}，{fgs}，光标 {tuple(cur)}")


# ---- verify_run ----
def verify_plan(screen: Screen, start: tuple[int, int], pointer: bool = True) -> tuple[Plan, Optional[tuple[int, int]]]:
    """体检用的计划与副屏目标（没有副屏或 pointer=False 时为 None）。不点击、不打字。"""
    p = Plan(verify=True, keyset="full")          # F13–F17 不在 87 键里
    p.key(["f13", "f14", "shift+f15", "f16"])
    p.key("f17", style=Human())
    second = None
    if pointer:
        r = screen.primary().rect
        p.move_to((r.left + r.w * 3 // 10, r.top + r.h * 3 // 10))
        p.move_to((r.left + r.w * 7 // 10, r.top + r.h * 6 // 10))
        other = [d for d in screen.displays() if not d.primary]
        if other:
            second = other[0].rect.center
            p.move_to(second)
        p.move_to(start)
    return p, second


def _probe_device(session) -> Optional[str]:
    """设备连得上返回 None，否则返回原因。"""
    try:
        ops.hid_state(session.client)
        return None
    except StickError as e:
        return f"连不上设备：{e.code} {e}"
    except Exception as e:                         # noqa: BLE001
        return f"连不上设备：{type(e).__name__}: {e}"


def check_verify_run(session, pointer: bool) -> tuple[dict, dict]:
    """返回 (检查结果, 内部信息 {"ran": bool, "second": 副屏目标或 None})。"""
    name = "verify_run"
    info = {"ran": False, "second": None}
    if session is None:
        return _skip(name, "非 Windows：无法核对"), info
    if not session.caps.cursor:
        return _skip(name, "设备不在本机（读不到本机光标），无法核对"), info
    why = _probe_device(session)
    if why:
        return _skip(name, why), info
    start = tuple(int(v) for v in session.screen.cursor())
    plan, second = verify_plan(session.screen, start, pointer)
    info.update(ran=True, second=second)
    r = session.run(plan)
    v = r.get("verify") or {}
    pts = r.get("pointing") or []
    errs = [p.get("error_px") for p in pts]
    end = r.get("cursor")
    value = {"run_ok": r.get("ok"), "error": r.get("error"), "planned_ms": r.get("planned_ms"),
             "elapsed_ms": r.get("elapsed_ms"), "syncs": r.get("syncs"), "second": list(second) if second else None,
             "pointing_err_px": errs, "start": list(start), "end": end,
             "home_err_px": round(math.hypot(end[0] - start[0], end[1] - start[1]), 1) if end else None,
             "verify": v}
    if v.get("ok") is None and v.get("skipped"):
        msg = f"核对跳过：{v['skipped']}"
        if not r.get("ok"):
            msg += f"；执行：{r.get('error')} {r.get('message')}"
        return _check(name, None, value, msg), info
    if not r.get("ok"):
        return _check(name, False, value, f"执行失败：{r.get('error')} {r.get('message')}"), info
    keys, ptr = v.get("keys") or {}, v.get("pointer") or {}
    summary = (f"键 {keys.get('seen')}/{keys.get('planned')}、绝对点 {ptr.get('abs_points')} 个误差 "
               f"{ptr.get('abs_max_err')}、相对 {ptr.get('rel_seen')}/{ptr.get('rel_planned')}")
    if v.get("ok") is not True:
        diff = next((f"{k} 第 {v[k]['first_diff'].get('index')} 项" for k in ("keys", "buttons")
                     if isinstance(v.get(k), dict) and v[k].get("first_diff")), None)
        return _check(name, False, value, "核对不一致：" + summary + (f"，首个差异在 {diff}" if diff else "")
                      + (f"（{v.get('note')}）" if v.get("note") else "")), info
    bad = [e for e in errs if e is None or e > POINT_TOL_PX]
    if bad:
        return _check(name, False, value, f"副屏闭环误差 {errs} 像素，超过 {POINT_TOL_PX}"), info
    tail = f"，副屏闭环误差 {errs} 像素、同步 {r.get('syncs')} 次" if second else ""
    return _check(name, True, value, f"核对一致：{summary}{tail}，用时 {r.get('elapsed_ms')} ms"), info


# ---- gain ----
def check_gain(session, before: Optional[list], info: dict) -> dict:
    name = "gain"
    if not info.get("ran"):
        return _skip(name, "verify_run 没有执行")
    if info.get("second") is None:
        return _skip(name, "没有副屏闭环（只有一台显示器或 --no-pointer）")
    after = list(session.gain.gains)
    value = {"before": before, "after": after}
    if after == before:
        return _check(name, False, value, "副屏闭环后增益没变")
    return _check(name, True, value, "增益已更新：" + " ".join(f"{a:.2f}→{b:.2f}" for a, b in zip(before, after)))


# ---- 入口 ----
def run(session=None, pointer: bool = True, progress: Optional[Progress] = None) -> dict:
    """跑全部检查。session 省略时：Windows 上 connect()（默认设备，用完关闭），别的平台只做离线项。
    progress(name, None) 在每项开始前、progress(name, check) 在结束后调用。"""
    own = False
    if session is None and sys.platform == "win32":
        from .run import connect
        session = connect()
        own = True
    t_all = time.perf_counter()
    checks: list[dict] = []

    def do(name: str, fn):
        if progress:
            progress(name, None)
        t0 = time.perf_counter()
        try:
            c = fn()
        except Exception as e:                     # noqa: BLE001  一项出错不影响别的项
            c = _check(name, False, None, f"{type(e).__name__}: {e}")
        c["ms"] = int((time.perf_counter() - t0) * 1000)
        checks.append(c)
        if progress:
            progress(name, c)
        return c

    try:
        do("compile_examples", check_compile_examples)
        do("human_repro", check_human_repro)
        do("screen", lambda: check_screen(session))
        before = list(session.gain.gains) if session is not None else None
        info: dict = {}

        def vr():
            c, i = check_verify_run(session, pointer)
            info.update(i)
            return c
        do("verify_run", vr)
        do("gain", lambda: check_gain(session, before, info))
    finally:
        if own:
            session.close()
    return {"ok": not any(c["ok"] is False for c in checks),
            "elapsed_ms": int((time.perf_counter() - t_all) * 1000), "checks": checks}
