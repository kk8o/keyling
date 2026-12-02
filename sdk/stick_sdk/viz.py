"""计划可视化（docs/sdk.md 第 10.2 节）：只编译不执行，画成一个自包含的 HTML。

    from stick_sdk import viz
    t = viz.trace(compiled, screen, caps, start_cursor)        # 按规划时刻展开的轨迹（dict）
    html = viz.render_html(plan, compiled, screen, caps, start_cursor)
    viz.show(plan, session, "plan.html")                       # session.compile → 写文件

时刻：从计划开始累计的规划时刻（毫秒）。每段内按 hidtl.schedule_ms 排，段与段首尾相接（同步点之后的段从 0 重算，
接在前一段末尾）。所以有同步点时 duration_ms 与 Compiled.planned_ms 一样是估计（没算读光标的往返）。
位置：绝对移动（ABS_X + MOVETO）按 device_to_screen 换回屏幕像素，是精确位置；相对移动（闭环）按「同步点到达目标」
估计：一段里的相对位移按累计长度比例从段前光标插到同步点目标，est 为真。timeline 步骤原样带进来的相对移动按 1 像素/计数估计。

HTML 只用内联 SVG（HTML5 内联，不带 xmlns）与内联样式，不引外部脚本、字体、样式表；配色是 :root 上的 CSS 变量，暗色跟随系统。
"""
from __future__ import annotations

import bisect
import html as _html
import math
from pathlib import Path
from typing import Optional, Union

from stick import hidtl
from stick.client import StickError
from stick.hidtl import (OP_ABS_X, OP_BTN_DOWN, OP_BTN_UP, OP_CONSUMER, OP_KEY_DOWN, OP_KEY_UP, OP_MOVE, OP_MOVETO,
                         OP_NOP, OP_RELEASE_ALL, OP_WHEEL)

from .compile import Caps, Compiled, device_to_screen
from .plan import STEP_NAMES, Click, Drag, Human, Key, Media, MoveTo, Plan, Scroll, Timeline, Type, Wait, parse_mods
from .screen import Frame, Screen, WindowQuery

__all__ = ["trace", "render_html", "show"]

KEY_NAME = {v: k for k, v in hidtl.KEYS.items()}
BUTTON_NAME = {v: k for k, v in hidtl.BUTTONS.items()}
MEDIA_NAME = {v: k for k, v in hidtl.MEDIA.items()}
MOD_BITS = list(hidtl.MODS)             # 修饰位 bit i 的名字：ctrl shift alt gui rctrl rshift ralt rgui
DO_OF = {cls: name for name, cls in STEP_NAMES.items()}
DO_LABEL = {"move_to": "移动", "click": "点击", "drag": "拖动", "type": "打字", "key": "按键",
            "scroll": "滚轮", "media": "多媒体", "wait": "等待", "timeline": "时间线"}
COUNT_LABEL = {2: "双击", 3: "三击"}
BUTTON_LABEL = {"left": "左键", "right": "右键", "middle": "中键", "back": "后退键", "forward": "前进键"}
PALETTE_N = 8                           # 步骤配色循环数（CSS 变量 --s0 … --s7）
DRAG_MIN_PX = 3                         # 按下到松开移动超过这么多像素算拖动
JUMP_SPEED = 15                         # 绝对移动快于这么多像素/毫秒（Robot 3、Human 峰值约 5）算直接跳转
JUMP_MIN_PX = 40                        # 跳转至少这么远


def _round(v: float) -> int:
    return int(math.floor(v + 0.5))


def _key_label(code: int, mods: int = 0) -> str:
    """用途码（+ KEY_DOWN 的修饰位）→ 「shift+A」这样的名字。"""
    name = KEY_NAME.get(code, f"0x{code:02X}")
    pre = [MOD_BITS[i] for i in range(8) if mods >> i & 1]
    return "+".join(pre + [name])


def _as_plan(plan: Union[Plan, dict]) -> Plan:
    return Plan.from_json(plan) if isinstance(plan, dict) else plan


# ---- trace ----
class _Targets:
    """把同步对上 Compiled.pointing 里的闭环目标（{step, target, from, steps}）。每个目标先可能读一次光标
    （起点未知时；有待发的记录就成一段，段里没有本步的相对移动，否则不成段），再有 steps 次移动同步（每次一段）。
    按步骤与出现顺序依次消耗。"""

    def __init__(self, pointing: list):
        self.items = list(pointing or [])
        self.idx = 0
        self.used = 0
        self.read = False

    def _next(self):
        self.idx += 1
        self.used = 0
        self.read = False

    def take(self, step1: int, has_move: bool) -> tuple[Optional[dict], bool]:
        """一个同步段 → (目标条目 | None, 是不是这个目标的第一次移动)。"""
        while self.idx < len(self.items):
            e = self.items[self.idx]
            if e.get("step", 0) < step1:
                self._next()
            elif has_move and self.used >= e.get("steps", 0):
                self._next()
            elif not has_move and (self.read or self.used > 0):
                self._next()
            else:
                break
        if self.idx >= len(self.items) or self.items[self.idx].get("step") != step1:
            return None, False
        e = self.items[self.idx]
        if has_move:
            self.used += 1
            return e, self.used == 1
        self.read = True
        return e, False

    def silent_reads(self, step1: int) -> list[dict]:
        """光标未知、第 step1 步开始：此前（含本步开头）没成段的读光标——steps 为 0、还没对上段的目标，读到的就是目标。"""
        out = []
        while self.idx < len(self.items) and self.items[self.idx].get("step", 0) <= step1:
            e = self.items[self.idx]
            if e.get("steps", 0) == 0 and not self.read and not self.used:
                out.append(e)
            elif e.get("step", 0) == step1:
                break
            self._next()
        return out


def _xy(v) -> tuple[int, int]:
    return int(v[0]), int(v[1])


def trace(compiled: Compiled, screen: Screen, caps: Caps, start_cursor: Optional[tuple[int, int]] = None,
          plan: Optional[Union[Plan, dict]] = None) -> dict:
    """把编译结果按规划时刻展开（格式见 docs/sdk.md 10.2）。

    返回 {"duration_ms", "path":[[t,x,y,est]...], "keys":[{"key","down","up","step"}], "buttons":[{"button","down","up",
    "at","step"}], "wheel":[{"t","dx","dy","at","step"}], "syncs":[{"t","target","step"}], "steps":[{"i","do","start","end"}]}。
    step、i 从 1 起；没松开的 up 为 None；位置未知的 at 为 None。
    plan（可选，10.2 之外的扩展）：给了就按它填 steps 的 do 并补齐没有记录的步骤；不给 do 为 None。
    步骤时段：start = 本步第一条非 NOP 记录的执行时刻（全是 NOP 的 wait 取开始等待的时刻），end = 本步最后一条记录的执行时刻；
    没有记录的步骤 start = end = 上一步的 end。
    """
    p = _as_plan(plan) if plan is not None else None
    area = caps.abs_area
    vr = screen.virtual()

    def clamp(x: float, y: float) -> tuple[int, int]:
        return min(max(_round(x), vr.left), vr.right - 1), min(max(_round(y), vr.top), vr.bottom - 1)

    path: list[list] = []
    cur: Optional[tuple[int, int]] = None

    def put(t: int, pos: tuple[int, int], est: bool) -> None:
        if path and path[-1][0] == t and (path[-1][1], path[-1][2]) == pos:
            return
        path.append([t, pos[0], pos[1], est])

    if start_cursor is not None:
        cur = (int(start_cursor[0]), int(start_cursor[1]))
        put(0, cur, False)

    keys: list[dict] = []
    held_keys: dict[int, dict] = {}
    held_cons: list[dict] = []
    buttons: list[dict] = []
    held_btn: dict[int, dict] = {}
    wheel: list[dict] = []
    syncs: list[dict] = []
    span: dict[int, list] = {}            # 步骤下标 → [首个非 NOP 时刻 | None, 首条开始时刻, 末条时刻]
    targets = _Targets(compiled.pointing)

    offset = 0
    for seg in compiled.segments:
        recs = seg.records
        n = len(recs)
        times = hidtl.schedule_ms(recs)
        owners = seg.owners if len(seg.owners) == n else [seg.steps[0]] * n
        # 同步段：本步的相对移动按累计长度插值到目标
        rel_plan: dict[int, tuple[int, int]] = {}
        sync_target = None
        rel_from = None
        if seg.sync and n:
            s_last = owners[-1]
            rel = [k for k in range(n) if recs[k].op == OP_MOVE and owners[k] == s_last]
            ent, first = targets.take(s_last + 1, bool(rel))
            if ent is not None:
                sync_target = _xy(ent["target"])
                if first and ent.get("from") is not None:
                    rel_from = _xy(ent["from"])      # 闭环起点（编译时的光标）比自己推的准
                if rel:
                    rel_plan = {k: sync_target for k in rel}
        rel_start: Optional[tuple[int, int]] = None
        rel_cum: dict[int, float] = {}
        absx = None
        prev_t = offset
        for k, r in enumerate(recs):
            t = offset + times[k]
            st = owners[k]
            if cur is None and st not in span:       # 光标未知时进入新的一步：可能先读了一次光标（没成段）
                for e in targets.silent_reads(st + 1):
                    cur = _xy(e["target"])
                    put(prev_t, cur, True)
                    syncs.append({"t": prev_t, "target": list(cur), "step": int(e["step"])})
            sp = span.setdefault(st, [None, prev_t if r.op == OP_NOP else t, t])
            sp[2] = t
            if sp[0] is None and r.op != OP_NOP:
                sp[0] = t
            prev_t = t
            op = r.op
            if op == OP_ABS_X:
                absx = r.a | r.b << 8
            elif op == OP_MOVETO:
                if area is not None and absx is not None:
                    fx, fy = device_to_screen(absx, r.a | r.b << 8, area)
                    cur = (_round(fx), _round(fy))
                    put(t, cur, False)
            elif op == OP_MOVE:
                if k in rel_plan:
                    tgt = rel_plan[k]
                    if rel_start is None:          # 第一条：算出各条的累计比例
                        rel_start = rel_from if rel_from is not None else cur
                        tot = 0.0
                        for j in sorted(rel_plan):
                            tot += math.hypot(recs[j].b, recs[j].c)
                            rel_cum[j] = tot
                        for j in rel_cum:
                            rel_cum[j] = rel_cum[j] / tot if tot else 1.0
                    if rel_start is not None:
                        f = rel_cum[k]
                        cur = clamp(rel_start[0] + (tgt[0] - rel_start[0]) * f, rel_start[1] + (tgt[1] - rel_start[1]) * f)
                        put(t, cur, True)
                elif cur is not None:              # timeline 原样的相对移动：按 1 像素/计数估计
                    cur = clamp(cur[0] + r.b, cur[1] + r.c)
                    put(t, cur, True)
            elif op == OP_KEY_DOWN:
                if r.a not in held_keys:
                    e = {"key": _key_label(r.a, r.b), "down": t, "up": None, "step": st + 1}
                    held_keys[r.a] = e
                    keys.append(e)
            elif op == OP_KEY_UP:
                if r.a == 0:
                    for e in held_keys.values():
                        e["up"] = t
                    held_keys.clear()
                elif r.a in held_keys:
                    held_keys.pop(r.a)["up"] = t
            elif op == OP_CONSUMER:
                code = r.a | r.b << 8
                for e in held_cons:
                    e["up"] = t
                held_cons.clear()
                if code:
                    e = {"key": "media:" + MEDIA_NAME.get(code, f"0x{code:X}"), "down": t, "up": None, "step": st + 1}
                    held_cons.append(e)
                    keys.append(e)
            elif op == OP_BTN_DOWN:
                for bit in range(5):
                    code = 1 << bit
                    if r.a & code and code not in held_btn:
                        e = {"button": BUTTON_NAME.get(code, str(code)), "down": t, "up": None,
                             "at": list(cur) if cur is not None else None, "step": st + 1}
                        held_btn[code] = e
                        buttons.append(e)
            elif op == OP_BTN_UP:
                for bit in range(5):
                    code = 1 << bit
                    if r.a & code and code in held_btn:
                        held_btn.pop(code)["up"] = t
            elif op == OP_WHEEL:
                wheel.append({"t": t, "dx": r.c, "dy": r.b, "at": list(cur) if cur is not None else None,
                              "step": st + 1})
            elif op == OP_RELEASE_ALL:
                for e in list(held_keys.values()) + held_cons + list(held_btn.values()):
                    e["up"] = t
                held_keys.clear()
                held_cons.clear()
                held_btn.clear()
        end = offset + (times[-1] if times else 0)
        if seg.sync and n:
            if sync_target is not None:
                cur = sync_target
                put(end, cur, True)
            syncs.append({"t": end, "target": list(sync_target) if sync_target is not None else None,
                          "step": owners[-1] + 1})
        offset += seg.planned_ms

    if p is not None:
        nsteps = len(p.steps)
    else:
        nsteps = max([s.steps[1] for s in compiled.segments] + [max(span) + 1 if span else 0])
    steps = []
    last_end = 0
    for i in range(nsteps):
        do = DO_OF.get(type(p.steps[i])) if p is not None and i < len(p.steps) else None
        sp = span.get(i)
        if sp is None:
            start = end = last_end
        else:
            start = sp[0] if sp[0] is not None else sp[1]
            end = sp[2]
        steps.append({"i": i + 1, "do": do, "start": start, "end": end})
        last_end = end
    return {"duration_ms": offset, "path": path, "keys": keys, "buttons": buttons, "wheel": wheel,
            "syncs": syncs, "steps": steps}


# ---- HTML ----
CSS = """
:root{--bg:#f7f7f5;--panel:#ffffff;--fg:#1d1d1f;--muted:#6b6b70;--line:#dcdcd6;--grid:#ececea;
--disp:#fbfbfa;--disp-line:#9a9a94;--abs:#0f766e;--win:#7a5c2e;--client:#b08a4f;--frame:#9333ea;
--sync:#b91c1c;--halo:#ffffff;
--s0:#2563eb;--s1:#d97706;--s2:#059669;--s3:#db2777;--s4:#7c3aed;--s5:#0891b2;--s6:#dc2626;--s7:#65a30d}
@media (prefers-color-scheme: dark){:root{--bg:#141416;--panel:#1c1c1f;--fg:#ececec;--muted:#9a9aa2;
--line:#34343a;--grid:#2a2a2f;--disp:#202024;--disp-line:#6e6e76;--abs:#2dd4bf;--win:#d6b377;--client:#a88a5a;
--frame:#c084fc;--sync:#f87171;--halo:#1c1c1f;
--s0:#60a5fa;--s1:#fbbf24;--s2:#34d399;--s3:#f472b6;--s4:#a78bfa;--s5:#22d3ee;--s6:#f87171;--s7:#a3e635}}
*{box-sizing:border-box}
html{-webkit-text-size-adjust:100%}
body{margin:0;background:var(--bg);color:var(--fg);font:14px/1.5 system-ui,-apple-system,"Segoe UI","Microsoft YaHei",sans-serif}
main{max-width:1200px;margin:0 auto;padding:20px 16px 40px}
h1{font-size:20px;margin:0 0 4px}
h2{font-size:15px;margin:0 0 10px}
.sub{color:var(--muted);margin:0 0 16px;font-size:13px}
section{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:14px;margin:0 0 16px;min-width:0}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(120px,1fr));gap:10px;margin:0 0 16px}
.kpi{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:10px 12px;min-width:0}
.kpi b{display:block;font-size:18px;font-variant-numeric:tabular-nums;overflow-wrap:anywhere}
.kpi span{color:var(--muted);font-size:12px}
dl.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:4px 16px;margin:0}
dl.stats div{display:flex;justify-content:space-between;gap:8px;border-bottom:1px dashed var(--grid);padding:3px 0;min-width:0}
dl.stats dt{color:var(--muted);white-space:nowrap}
dl.stats dd{margin:0;font-variant-numeric:tabular-nums;text-align:right;overflow-wrap:anywhere}
svg.chart{display:block;width:100%;height:auto}
.legend{display:flex;flex-wrap:wrap;gap:6px 16px;color:var(--muted);font-size:12px;margin-top:8px}
.legend span{display:inline-flex;align-items:center;gap:5px}
.legend svg{width:22px;height:12px;flex:none}
.note{color:var(--muted);font-size:12px;margin:8px 0 0}
table{width:100%;border-collapse:collapse;table-layout:fixed;font-size:13px}
th,td{text-align:left;padding:5px 6px;border-bottom:1px solid var(--grid);vertical-align:top;overflow-wrap:anywhere}
th{color:var(--muted);font-weight:500}
.muted{color:var(--muted)}
td.num{font-variant-numeric:tabular-nums}
.sw{display:inline-block;width:10px;height:10px;border-radius:2px;margin-right:6px;vertical-align:-1px}
details summary{cursor:pointer;color:var(--muted)}
/* SVG */
.disp{fill:var(--disp);stroke:var(--disp-line);stroke-width:1.2px}
.disp.primary{stroke-width:2px}
.abs{fill:none;stroke:var(--abs);stroke-width:1.5px;stroke-dasharray:8 5}
.win{fill:none;stroke:var(--win);stroke-width:1.5px}
.client{fill:none;stroke:var(--client);stroke-width:1px;stroke-dasharray:3 3}
.fr{fill:var(--frame);fill-opacity:.06;stroke:var(--frame);stroke-width:1.5px;stroke-dasharray:10 4 2 4}
.lbl{fill:var(--muted);paint-order:stroke;stroke:var(--disp);stroke-linejoin:round}
.lbl.abs-t{fill:var(--abs)}
.lbl.win-t{fill:var(--win)}
.lbl.fr-t{fill:var(--frame)}
.path{fill:none;stroke-width:2px;stroke-linejoin:round;stroke-linecap:round}
.path.est{stroke-dasharray:6 5}
.path.hover{stroke-width:1px;opacity:.55}
.stepno{font-weight:600;paint-order:stroke;stroke:var(--halo);stroke-linejoin:round}
.hollow{fill:var(--panel);stroke-width:2px}
.cur{fill:var(--fg)}
.cur-h{fill:var(--panel);stroke:var(--fg);stroke-width:1.5px}
.syncm{fill:var(--sync)}
.axis{stroke:var(--line);stroke-width:1px}
.gridl{stroke:var(--grid);stroke-width:1px}
.lane{fill:var(--muted);font-size:14px}
.tick{fill:var(--muted);font-size:12px}
.barlbl{fill:#fff;font-size:11px;pointer-events:none}
.keybar{fill:var(--muted);fill-opacity:.55}
.lane-bg{fill:var(--grid);fill-opacity:.35}
.empty{fill:var(--muted);font-size:12px}
.path.jump{stroke-width:1px;stroke-dasharray:1 4;opacity:.7}
""" + "".join(f".st{i}{{stroke:var(--s{i})}}.sf{i}{{fill:var(--s{i})}}" for i in range(PALETTE_N)) + "\n"


def _e(s) -> str:
    return _html.escape(str(s), quote=True)


def _n(v: float) -> str:
    """SVG 数字：最多两位小数。"""
    if isinstance(v, int):
        return str(v)
    s = f"{v:.2f}".rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def _sc(step1: int) -> int:
    return (step1 - 1) % PALETTE_N


def _fmt_ms(ms: Optional[float]) -> str:
    if ms is None:
        return "—"
    return f"{ms / 1000:.2f} 秒" if ms >= 1000 else f"{ms:g} ms"


def _pt(p) -> str:
    return f"({_n(p[0])}, {_n(p[1])})"


def _mods_label(mods) -> str:
    """mods → 「ctrl+shift+」前缀（按修饰位顺序，别名换成正名）；没有或写错为空。"""
    try:
        bits = parse_mods(mods)
    except ValueError:
        return ""
    return "".join(f"{MOD_BITS[i]}+" for i in range(8) if bits >> i & 1)


def _step_desc(s) -> str:
    """步骤内容的一句话（坐标按计划写的原值：带 frame 时是单位坐标）。"""
    if isinstance(s, MoveTo):
        return _pt(s.at)
    if isinstance(s, Click):
        b = _mods_label(s.mods) + BUTTON_LABEL.get(s.button, s.button)
        where = _pt(s.at) if s.at is not None else "当前位置"
        return f"{where} · {b}" + (f" · {COUNT_LABEL[s.count]}" if s.count in COUNT_LABEL else "")
    if isinstance(s, Drag):
        m = _mods_label(s.mods)
        return (f"{len(s.path)} 点 · {_pt(s.path[0])} → {_pt(s.path[-1])} · {_n(s.speed)} px/s"
                + (f" · 按住 {m[:-1]}" if m else ""))
    if isinstance(s, Media):
        return str(s.name).lower()
    if isinstance(s, Type):
        t = s.text.replace("\n", "⏎").replace("\t", "⇥")
        return f"“{t if len(t) <= 60 else t[:57] + '…'}” · {len(s.text)} 字符"
    if isinstance(s, Key):
        return " → ".join(s.keys) if isinstance(s.keys, list) else str(s.keys)
    if isinstance(s, Scroll):
        parts = []
        if s.dy:
            parts.append(f"{'上' if s.dy > 0 else '下'} {abs(s.dy)} 格")
        if s.dx:
            parts.append(f"{'右' if s.dx > 0 else '左'} {abs(s.dx)} 格")
        m = _mods_label(s.mods)
        return " · ".join(parts + ([_pt(s.at)] if s.at is not None else []) + ([f"按住 {m[:-1]}"] if m else []))
    if isinstance(s, Wait):
        return f"{s.ms} ms"
    if isinstance(s, Timeline):
        return s.file if s.file else f"{len(s.records or [])} 条记录"
    return ""


def _style_label(st) -> str:
    if isinstance(st, Human):
        seed = f" · 种子 {st.seed}" if st.seed is not None else ""
        return f"拟人 · {_n(st.wpm)} wpm{seed}"
    return "精确"


def _windows(plan: Plan, screen: Screen):
    """guard / frame 涉及的窗口 → ([(Window, 用途)], [找不到的说明])，按 hwnd 去重。"""
    qs: list[tuple[dict, str]] = []
    g = plan.guard or {}
    if isinstance(g, dict):
        if isinstance(g.get("foreground"), dict):
            qs.append((g["foreground"], "前台条件"))
        w = g.get("within")
        if isinstance(w, dict) and isinstance(w.get("window"), dict):
            qs.append((w["window"], "范围条件"))
    f = plan.frame
    if isinstance(f, dict) and isinstance(f.get("window"), dict):
        qs.append((f["window"], "坐标框"))
    elif isinstance(f, Frame) and f.source and isinstance(f.source.get("window"), dict):
        qs.append((f.source["window"], "坐标框"))
    found: dict[int, list] = {}
    missing: list[str] = []
    for d, why in qs:
        try:
            q = WindowQuery.from_json(d)
        except ValueError:
            continue
        w = screen.find(q)
        if w is None:
            missing.append(f"{why}：{q.describe()}")
            continue
        if w.info.hwnd in found:
            if why not in found[w.info.hwnd][1]:
                found[w.info.hwnd][1].append(why)
        else:
            found[w.info.hwnd] = [w, [why], q]
    return list(found.values()), missing


def _frame_of(plan: Plan, screen: Screen) -> Optional[Frame]:
    f = plan.frame
    if isinstance(f, Frame):
        return f
    if isinstance(f, dict):
        try:
            return screen.frame_from_json(f)
        except StickError:
            return None
    return None


def _desktop_svg(plan: Plan, tr: dict, screen: Screen, caps: Caps) -> tuple[str, list[str]]:
    """桌面图：显示器、绝对指针范围、窗口、坐标框、路径、标记、步骤编号。返回 (svg, 提示)。"""
    vr = screen.virtual()
    W, H = vr.w, vr.h
    pad = max(W, H) * 0.012
    fs = max(W, H) / 55                    # 字号（viewBox 单位）
    r = fs * 0.32                          # 标记半径
    hw = _n(fs * 0.2)                      # 文字描边（衬底）宽度
    late: list[str] = []                   # 画在窗口框之上的标签
    out: list[str] = []
    notes: list[str] = []
    vb = f"{_n(vr.left - pad)} {_n(vr.top - pad - fs * 1.4)} {_n(W + 2 * pad)} {_n(H + 2 * pad + fs * 1.4)}"
    out.append(f'<svg class="chart" viewBox="{vb}" role="img" '
               f'aria-label="桌面与指针路径" font-size="{_n(fs)}">')
    # 显示器
    for k, d in enumerate(screen.displays(), 1):
        R = d.rect
        out.append(f'<rect class="disp{" primary" if d.primary else ""}" x="{R.left}" y="{R.top}" width="{R.w}" '
                   f'height="{R.h}" vector-effect="non-scaling-stroke"><title>显示器 {k}{" · 主屏" if d.primary else ""} · '
                   f'{_e(R.to_json())}</title></rect>')
        out.append(f'<text stroke-width="{hw}" class="lbl" x="{_n(R.left)}" y="{_n(R.top - fs * 0.4)}">显示器 {k}'
                   f'{" · 主屏" if d.primary else ""} · {R.w}×{R.h}</text>')
    if caps.abs_area is not None:
        A = caps.abs_area
        ins = max(W, H) * 0.004
        out.append(f'<rect class="abs" x="{_n(A.left + ins)}" y="{_n(A.top + ins)}" width="{_n(A.w - 2 * ins)}" '
                   f'height="{_n(A.h - 2 * ins)}" vector-effect="non-scaling-stroke"><title>绝对指针范围 · '
                   f'{_e(A.to_json())}</title></rect>')
        late.append(f'<text stroke-width="{hw}" class="lbl abs-t" x="{_n(A.left + fs * 0.5)}" y="{_n(A.bottom - fs * 0.6)}">绝对指针范围</text>')
    else:
        notes.append("没有绝对指针：全程相对闭环")
    # 窗口与坐标框
    wins, missing = _windows(plan, screen)
    for w, whys, q in wins:
        R, C = w.info.rect, w.info.client
        tip = f"窗口 · {q.describe()} · {'、'.join(whys)} · 窗口 {R.to_json()} · 客户区 {C.to_json()}"
        out.append(f'<rect class="win" x="{R.left}" y="{R.top}" width="{R.w}" height="{R.h}" '
                   f'vector-effect="non-scaling-stroke"><title>{_e(tip)}</title></rect>')
        out.append(f'<rect class="client" x="{C.left}" y="{C.top}" width="{C.w}" height="{C.h}" '
                   f'vector-effect="non-scaling-stroke"><title>客户区 · {_e(C.to_json())}</title></rect>')
        ty = R.top - fs * 0.35 if R.top - vr.top > fs * 1.6 else max(R.top, vr.top) + fs * 1.1   # 上面放得下就放框外
        out.append(f'<text stroke-width="{hw}" class="lbl win-t" x="{_n(max(R.left, vr.left) + fs * 0.2)}" y="{_n(ty)}">窗口 · {_e(q.describe())} · '
                   f'{_e("、".join(whys))}</text>')
    for m in missing:
        notes.append(f"未找到窗口（{m}）")
    fr = _frame_of(plan, screen)
    if plan.frame is not None and fr is None:
        notes.append("坐标框无法换算")
    if fr is not None:
        A = fr.area
        if not fr.source:
            Rg = fr.region
            out.append(f'<rect class="client" x="{Rg.left}" y="{Rg.top}" width="{Rg.w}" height="{Rg.h}" '
                       f'vector-effect="non-scaling-stroke"><title>坐标框区域 · {_e(Rg.to_json())}</title></rect>')
        ux, uy = fr.units
        tip = f"坐标框 · {_n(ux)}×{_n(uy)} 单位 · {fr.fit} · 边距 {fr.margin} · 映射到 {A.to_json()}"
        out.append(f'<rect class="fr" x="{A.left}" y="{A.top}" width="{A.w}" height="{A.h}" '
                   f'vector-effect="non-scaling-stroke"><title>{_e(tip)}</title></rect>')
        out.append(f'<text stroke-width="{hw}" class="lbl fr-t" x="{_n(A.right - fs * 0.4)}" y="{_n(A.bottom - fs * 0.5)}" '
                   f'text-anchor="end">坐标框 {_n(ux)}×{_n(uy)} · {fr.fit}</text>')
    out += late
    # 路径：按步骤与「精确 / 估计」分组画折线
    path, steps = tr["path"], tr["steps"]
    ptimes = [p[0] for p in path]
    starts = [s["start"] for s in steps]

    def step_at(t: float) -> int:
        k = bisect.bisect_right(starts, t) - 1
        return steps[k]["i"] if k >= 0 else 1

    def pos_at(t: float) -> Optional[tuple[int, int]]:
        k = bisect.bisect_right(ptimes, t) - 1
        return (path[k][1], path[k][2]) if k >= 0 else None

    # 按着鼠标键的时段（按下之后、松开为止）：其间的移动是拖动轨迹，其余是悬空移动（画细、画淡）
    held = sorted((b["down"], b["up"] if b["up"] is not None else math.inf) for b in tr["buttons"])
    downs = [h[0] for h in held]

    def pressed(t: float) -> bool:
        k = bisect.bisect_left(downs, t) - 1
        return any(held[j][0] < t <= held[j][1] for j in range(max(0, k - 4), k + 1))

    runs: list[tuple[int, object, list]] = []
    for a, b in zip(path, path[1:]):
        st = step_at(b[0]) if steps else 1
        # 绝对指针直接跳过去（速度远超任何轨迹）画成细点线，不算轨迹
        d = math.hypot(b[1] - a[1], b[2] - a[2])
        jump = not b[3] and d > JUMP_MIN_PX and d / max(b[0] - a[0], 1) > JUMP_SPEED
        est = "jump" if jump else (bool(b[3]), pressed(b[0]))
        if runs and runs[-1][0] == st and runs[-1][1] == est and runs[-1][2][-1] is a:
            runs[-1][2].append(b)
        else:
            runs.append((st, est, [a, b]))
    for st, est, pts in runs:
        coords = " ".join(f"{p[1]},{p[2]}" for p in pts)
        if est == "jump":
            kind, cls = "跳转", " jump"
        else:
            kind = ("估计" if est[0] else "精确") + (" · 按住" if est[1] else " · 悬空")
            cls = (" est" if est[0] else "") + ("" if est[1] else " hover")
        tip = f"第 {st} 步 · {kind} · {_fmt_ms(pts[0][0])} – {_fmt_ms(pts[-1][0])}"
        out.append(f'<polyline class="path{cls} st{_sc(st)}" points="{coords}" '
                   f'vector-effect="non-scaling-stroke"><title>{_e(tip)}</title></polyline>')
    # 起点、终点
    if path:
        p0, p1 = path[0], path[-1]
        out.append(f'<circle class="cur-h" cx="{p0[1]}" cy="{p0[2]}" r="{_n(r * 1.1)}" vector-effect="non-scaling-stroke">'
                   f'<title>起点 {_e(_pt(p0[1:3]))}</title></circle>')
        out.append(f'<path class="cur" d="M{p1[1]} {p1[2]}l{_n(r * 1.6)} {_n(r * 3.2)}l{_n(-r * 0.4)} {_n(-r * 1.2)}'
                   f'l{_n(-r * 1.2)} {_n(r * 0.4)}z"><title>终点 {_e(_pt(p1[1:3]))}'
                   f'{"（估计）" if p1[3] else ""}</title></path>')
    # 同步点
    for sy in tr["syncs"]:
        if sy["target"] is None:
            continue
        x, y = sy["target"]
        s = r * 1.2
        tip = f"同步点 · 第 {sy['step']} 步 · 目标 {_pt(sy['target'])} · {_fmt_ms(sy['t'])}"
        out.append(f'<path class="syncm" d="M{_n(x)} {_n(y - s)}L{_n(x + s)} {_n(y)}L{_n(x)} {_n(y + s)}L{_n(x - s)} {_n(y)}z">'
                   f'<title>{_e(tip)}</title></path>')
    # 鼠标键：点击（同一点合并成多圈）与拖动
    clicks: dict[tuple, list] = {}
    for b in tr["buttons"]:
        if b["at"] is None:
            continue
        up_pos = pos_at(b["up"]) if b["up"] is not None else None
        moved = up_pos is not None and math.hypot(up_pos[0] - b["at"][0], up_pos[1] - b["at"][1]) > DRAG_MIN_PX
        bl = BUTTON_LABEL.get(b["button"], b["button"])
        c = _sc(b["step"])
        if moved:
            tip = (f"第 {b['step']} 步 · 拖动 · {bl} · 按下 {_pt(b['at'])} {_fmt_ms(b['down'])} → "
                   f"松开 {_pt(up_pos)} {_fmt_ms(b['up'])}")
            s = r * 1.7
            out.append(f'<rect class="sf{c}" x="{_n(b["at"][0] - s / 2)}" y="{_n(b["at"][1] - s / 2)}" width="{_n(s)}" '
                       f'height="{_n(s)}"><title>{_e(tip)}</title></rect>')
            out.append(f'<rect class="hollow st{c}" x="{_n(up_pos[0] - s / 2)}" y="{_n(up_pos[1] - s / 2)}" '
                       f'width="{_n(s)}" height="{_n(s)}" vector-effect="non-scaling-stroke"><title>{_e(tip)}</title></rect>')
        else:
            key = (b["step"], b["button"], tuple(b["at"]))
            clicks.setdefault(key, []).append(b)
    for (step1, btn, at), bs in clicks.items():
        c = _sc(step1)
        bl = BUTTON_LABEL.get(btn, btn)
        n = len(bs)
        tip = (f"第 {step1} 步 · {'双击' if n == 2 else '点击' if n == 1 else f'{n} 次点击'} · {bl} · {_pt(at)} · "
               + "、".join(f"{_fmt_ms(x['down'])}" for x in bs))
        out.append(f'<g><title>{_e(tip)}</title>')
        out.append(f'<circle class="sf{c}" cx="{at[0]}" cy="{at[1]}" r="{_n(r)}"/>')
        for k in range(1, n):
            out.append(f'<circle class="hollow st{c}" style="fill:none" cx="{at[0]}" cy="{at[1]}" r="{_n(r * (1 + 0.8 * k))}" '
                       f'vector-effect="non-scaling-stroke"/>')
        if btn != "left":
            out.append(f'<text stroke-width="{hw}" class="lbl" x="{_n(at[0] + r * 1.4)}" y="{_n(at[1] + fs * 0.9)}" '
                       f'font-size="{_n(fs * 0.7)}">{_e(bl)}</text>')
        out.append('</g>')
    # 滚轮
    for w in tr["wheel"]:
        if w["at"] is None:
            continue
        x, y = w["at"]
        up = w["dy"] > 0 or (w["dy"] == 0 and w["dx"] > 0)
        s = r * 1.5
        d = (f"M{_n(x)} {_n(y - s)}L{_n(x + s)} {_n(y + s * 0.7)}L{_n(x - s)} {_n(y + s * 0.7)}z" if up else
             f"M{_n(x)} {_n(y + s)}L{_n(x + s)} {_n(y - s * 0.7)}L{_n(x - s)} {_n(y - s * 0.7)}z")
        tip = f"第 {w['step']} 步 · 滚轮 dy {w['dy']} dx {w['dx']} · {_pt(w['at'])} · {_fmt_ms(w['t'])}"
        out.append(f'<path class="sf{_sc(w["step"])}" d="{d}"><title>{_e(tip)}</title></path>')
    # 步骤编号：放在本步第一个动作处（按下、滚轮），否则本步最后到达的位置
    anchor: dict[int, tuple] = {}
    for b in tr["buttons"]:
        if b["at"] is not None:
            anchor.setdefault(b["step"], tuple(b["at"]))
    for w in tr["wheel"]:
        if w["at"] is not None:
            anchor.setdefault(w["step"], tuple(w["at"]))
    for s in steps:
        if s["i"] in anchor or s["do"] not in (None, "move_to"):
            continue
        k = bisect.bisect_right(ptimes, s["end"]) - 1
        if k >= 0 and path[k][0] >= s["start"]:
            anchor[s["i"]] = (path[k][1], path[k][2])
    for i, (x, y) in sorted(anchor.items()):
        out.append(f'<text stroke-width="{hw}" class="stepno sf{_sc(i)}" x="{_n(x + r * 1.3)}" y="{_n(y - r * 1.3)}">{i}</text>')
    out.append("</svg>")
    return "\n".join(out), notes


def _nice_step(span: float, target: int = 8) -> float:
    raw = max(span, 1) / target
    mag = 10 ** math.floor(math.log10(raw))
    for m in (1, 2, 5, 10):
        if raw <= m * mag:
            return m * mag
    return 10 * mag


def _pack(items: list[tuple[float, float]], gap: float) -> list[int]:
    """区间贪心分行：返回每项的行号。"""
    rows_end: list[float] = []
    out = []
    for a, b in items:
        for k, e in enumerate(rows_end):
            if a >= e + gap:
                rows_end[k] = b
                out.append(k)
                break
        else:
            rows_end.append(b)
            out.append(len(rows_end) - 1)
    return out


def _timeline_svg(tr: dict) -> str:
    """时间轴：步骤、键、鼠标键、滚轮、同步点五条泳道，横轴规划时刻（毫秒）。"""
    W = 1000
    X0, X1 = 84, 972
    dur = max(tr["duration_ms"], 1)

    def X(t: float) -> float:
        return X0 + (X1 - X0) * t / dur

    min_w = 1.5
    row_h = 16
    lanes: list[tuple[str, int, list[str]]] = []

    # 步骤
    body = []
    for s in tr["steps"]:
        x, w = X(s["start"]), max(X(s["end"]) - X(s["start"]), min_w)
        do = DO_LABEL.get(s["do"], s["do"] or "")
        tip = f"第 {s['i']} 步 · {do} · {_n(s['start'])}–{_n(s['end'])} ms"
        body.append(f'<rect class="sf{_sc(s["i"])}" x="{_n(x)}" y="{{y}}" width="{_n(w)}" height="20" rx="2">'
                    f'<title>{_e(tip)}</title></rect>')
        if w >= 14:
            body.append(f'<text class="barlbl" x="{_n(x + w / 2)}" y="{{y14}}" text-anchor="middle">{s["i"]}</text>')
    lanes.append(("步骤", 22, body))

    def bars(items: list[dict], name_key: str, label_fn, tip_fn, cls_fn) -> tuple[int, list[str]]:
        spans = []
        end_t = tr["duration_ms"]
        for it in items:
            a = it["down"]
            b = it["up"] if it["up"] is not None else end_t
            spans.append((X(a), max(X(b), X(a) + min_w)))
        order = sorted(range(len(items)), key=lambda k: spans[k][0])
        rows = _pack([spans[k] for k in order], 1.0)
        rowof = {k: rows[j] for j, k in enumerate(order)}
        nrows = max(rows) + 1 if rows else 1
        out = []
        for k, it in enumerate(items):
            a, b = spans[k]
            yo = rowof[k] * row_h
            out.append(f'<rect class="{cls_fn(it)}" x="{_n(a)}" y="{{y+{yo}}}" width="{_n(b - a)}" height="{row_h - 3}" '
                       f'rx="1.5"><title>{_e(tip_fn(it))}</title></rect>')
            lab = label_fn(it)
            if b - a >= sum(7 if ord(ch) < 128 else 12 for ch in lab) + 4:
                out.append(f'<text class="barlbl" x="{_n(a + 2)}" y="{{y+{yo + 10}}}">{_e(lab)}</text>')
        return nrows * row_h + 4, out

    def up_txt(it):
        return f"{_n(it['up'])} ms" if it["up"] is not None else "未松开"

    h, body = bars(tr["keys"], "key", lambda it: it["key"],
                   lambda it: f"{it['key']} · 第 {it['step']} 步 · {_n(it['down'])} → {up_txt(it)}",
                   lambda it: f"sf{_sc(it['step'])}")
    lanes.append(("键", max(h, 18), body))
    h, body = bars(tr["buttons"], "button", lambda it: BUTTON_LABEL.get(it["button"], it["button"]),
                   lambda it: (f"{BUTTON_LABEL.get(it['button'], it['button'])} · 第 {it['step']} 步 · "
                               f"{_n(it['down'])} → {up_txt(it)}" + (f" · {_pt(it['at'])}" if it["at"] else "")),
                   lambda it: f"sf{_sc(it['step'])}")
    lanes.append(("鼠标键", max(h, 18), body))
    body = []
    for w in tr["wheel"]:
        x = X(w["t"])
        up = w["dy"] > 0 or (w["dy"] == 0 and w["dx"] > 0)
        d = (f"M{_n(x)} {{y+2}}l6 12h-12z" if up else f"M{_n(x - 6)} {{y+2}}h12l-6 12z")
        tip = f"滚轮 · 第 {w['step']} 步 · dy {w['dy']} dx {w['dx']} · {_n(w['t'])} ms"
        body.append(f'<path class="sf{_sc(w["step"])}" d="{d}"><title>{_e(tip)}</title></path>')
    lanes.append(("滚轮", 18, body))
    body = []
    for sy in tr["syncs"]:
        x = X(sy["t"])
        tgt = f" · 目标 {_pt(sy['target'])}" if sy["target"] else ""
        tip = f"同步点 · 第 {sy['step']} 步 · {_n(sy['t'])} ms{tgt}"
        body.append(f'<path class="syncm" d="M{_n(x)} {{y+1}}l7 8l-7 8l-7 -8z"><title>{_e(tip)}</title></path>')
    lanes.append(("同步点", 18, body))

    # 排版
    top = 6
    gap = 10
    out_body: list[str] = []
    y = top
    lane_rows = []
    for name, h, body in lanes:
        lane_rows.append((name, y, h))
        out_body.append(f'<rect class="lane-bg" x="{X0}" y="{y - 2}" width="{X1 - X0}" height="{h + 2}"/>')
        out_body.append(f'<text class="lane" x="{X0 - 8}" y="{y + 14}" text-anchor="end">{name}</text>')
        if not body:
            out_body.append(f'<text class="empty" x="{X0 + 6}" y="{y + 13}">无</text>')
        for b in body:
            b = b.replace("{y}", _n(y)).replace("{y14}", _n(y + 14))
            # {y+N}
            while "{y+" in b:
                k = b.index("{y+")
                e = b.index("}", k)
                b = b[:k] + _n(y + float(b[k + 3:e])) + b[e + 1:]
            out_body.append(b)
        y += h + gap
    axis_y = y
    step = _nice_step(dur)
    grid = []
    t = 0.0
    while t <= dur + 1e-9:
        x = X(t)
        grid.append(f'<line class="gridl" x1="{_n(x)}" y1="{top - 4}" x2="{_n(x)}" y2="{_n(axis_y)}"/>')
        grid.append(f'<text class="tick" x="{_n(x)}" y="{_n(axis_y + 16)}" text-anchor="middle">{_n(t)}</text>')
        t += step
    total_h = axis_y + 38
    head = (f'<svg class="chart" viewBox="0 0 {W} {_n(total_h)}" role="img" '
            f'aria-label="时间轴" font-size="12">')
    axis = (f'<line class="axis" x1="{X0}" y1="{_n(axis_y)}" x2="{X1}" y2="{_n(axis_y)}"/>'
            f'<text class="tick" x="{X1}" y="{_n(axis_y + 34)}" text-anchor="end">规划时刻 · ms</text>')
    return "\n".join([head] + grid + out_body + [axis, "</svg>"])


def _legend() -> str:
    def icon(inner: str) -> str:
        return f'<svg viewBox="0 0 22 12" aria-hidden="true">{inner}</svg>'
    items = [
        (icon('<line x1="1" y1="6" x2="21" y2="6" class="st0" stroke-width="2"/>'), "按住移动"),
        (icon('<line x1="1" y1="6" x2="21" y2="6" class="st0" stroke-width="1" opacity=".55"/>'), "悬空移动"),
        (icon('<line x1="1" y1="6" x2="21" y2="6" class="st0" stroke-width="2" stroke-dasharray="4 3"/>'), "估计位置"),
        (icon('<line x1="1" y1="6" x2="21" y2="6" class="st0" stroke-width="1" stroke-dasharray="1 3"/>'), "跳转"),
        (icon('<circle cx="11" cy="6" r="4" class="sf0"/>'), "点击"),
        (icon('<rect x="2" y="2" width="8" height="8" class="sf0"/><rect x="13" y="2" width="7" height="7" '
              'class="hollow st0" stroke-width="1.5"/>'), "拖动起止"),
        (icon('<path d="M11 1l5 9h-10z" class="sf0"/>'), "滚轮"),
        (icon('<path d="M11 1l5 5l-5 5l-5 -5z" class="syncm"/>'), "同步点"),
        (icon('<rect x="1" y="1" width="20" height="10" class="abs" stroke-width="1.5"/>'), "绝对指针范围"),
        (icon('<rect x="1" y="1" width="20" height="10" class="win"/>'), "窗口"),
        (icon('<rect x="1" y="1" width="20" height="10" class="fr"/>'), "坐标框"),
    ]
    return '<div class="legend">' + "".join(f"<span>{i}{_e(t)}</span>" for i, t in items) + "</div>"


def _stats_rows(compiled: Compiled) -> list[tuple[str, str]]:
    st = compiled.stats or {}

    def spread(d) -> str:
        if not d:
            return "—"
        return f"中位 {_n(d['median'])} · p10 {_n(d['p10'])} · p90 {_n(d['p90'])} ms"
    rows = [("帧数", str(st.get("frames", "—"))),
            ("按住时长", spread(st.get("dwell_ms"))),
            ("键间隔", spread(st.get("flight_ms"))),
            ("绝对指针峰值速度", f"{_n(st['peak_speed_px'])} px/ms" if st.get("peak_speed_px") is not None else "—"),
            ("相对移动峰值速度", f"{_n(st['peak_speed'])} 计数/ms" if st.get("peak_speed") is not None else "—"),
            ("抖动自相关", _n(st["jitter_ac1"]) if st.get("jitter_ac1") is not None else "—")]
    if compiled.pointing:
        rows.append(("闭环目标", f"{len(compiled.pointing)} 个"))
    return rows


def render_html(plan: Union[Plan, dict], compiled: Compiled, screen: Screen, caps: Caps,
                start_cursor: Optional[tuple[int, int]] = None, title: Optional[str] = None) -> str:
    """完整 HTML 文本（自包含：内联 SVG 与样式，无外链）。"""
    p = _as_plan(plan)
    tr = trace(compiled, screen, caps, start_cursor, plan=p)
    title = title or "计划预览"
    desk, notes = _desktop_svg(p, tr, screen, caps)
    timeline = _timeline_svg(tr)
    approx = bool((compiled.stats or {}).get("approx")) or compiled.syncs > 0
    nrec = sum(len(s.records) for s in compiled.segments)
    kpis = [("规划时长 · 估计" if approx else "规划时长", _fmt_ms(compiled.planned_ms)),
            ("步骤", str(len(p.steps))),
            ("段数", str(len(compiled.segments))),
            ("记录数", f"{nrec:,}"),
            ("同步点", str(compiled.syncs)),
            ("种子", str(compiled.seed) if compiled.seed is not None else "—")]
    sub = [f"风格 {_style_label(p.style)}"]
    if start_cursor is not None:
        sub.append(f"起点光标 {_pt(start_cursor)}")
    if compiled.end_cursor is not None:
        sub.append(f"终点光标 {_pt(compiled.end_cursor)}")
    if p.guard:
        sub.append("前提 " + "、".join({"foreground": "前台", "within": "范围"}.get(k, k) for k in p.guard))
    parts = [
        "<!doctype html>",
        '<html lang="zh-CN"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        '<meta name="color-scheme" content="light dark">',
        f"<title>{_e(title)}</title>",
        f"<style>{CSS}</style></head><body><main>",
        f"<h1>{_e(title)}</h1>",
        f'<p class="sub">{_e(" · ".join(sub))}</p>',
        '<div class="kpis">' + "".join(f'<div class="kpi"><b>{_e(v)}</b><span>{_e(k)}</span></div>' for k, v in kpis)
        + "</div>",
        "<section><h2>桌面</h2>", desk, _legend(),
    ]
    for n in notes:
        parts.append(f'<p class="note">{_e(n)}</p>')
    if approx:
        parts.append('<p class="note">相对移动按同步点到达目标估计，时长不含读光标的往返。</p>')
    parts += ["</section>", "<section><h2>时间轴</h2>", timeline, "</section>"]
    parts.append('<section><h2>统计</h2><dl class="stats">' + "".join(
        f"<div><dt>{_e(k)}</dt><dd>{_e(v)}</dd></div>" for k, v in _stats_rows(compiled)) + "</dl></section>")
    # 步骤表
    rows = []
    for s, step in zip(tr["steps"], p.steps):
        st = getattr(step, "style", None)
        style = _style_label(st) if st is not None else ""
        extra = f' <span class="muted">· {_e(style)}</span>' if style else ""
        rows.append(f'<tr><td class="num"><span class="sw" style="background:var(--s{_sc(s["i"])})">'
                    f'</span>{s["i"]}</td><td>{_e(DO_LABEL.get(s["do"], s["do"] or ""))}</td>'
                    f'<td>{_e(_step_desc(step))}{extra}</td>'
                    f'<td class="num">{_n(s["start"])}–{_n(s["end"])} ms</td></tr>')
    table = ('<table><colgroup><col style="width:52px"><col style="width:56px"><col>'
             '<col style="width:112px"></colgroup><thead><tr><th>步骤</th><th>动作</th><th>内容</th>'
             '<th>时段</th></tr></thead><tbody>' + "".join(rows) + "</tbody></table>")
    if len(rows) > 40:
        table = f"<details><summary>{len(rows)} 步</summary>{table}</details>"
    parts += ["<section><h2>步骤</h2>", table, "</section>", "</main></body></html>"]
    return "\n".join(parts) + "\n"


def show(plan: Union[Plan, dict], session, path: Union[str, Path]) -> Path:
    """session.compile(plan) → 写 HTML 文件（UTF-8），返回路径。会话只编译，不碰设备。"""
    p = _as_plan(plan)
    cursor = session._cursor()
    comp = session.compile(p, cursor)
    text = render_html(p, comp, session.screen, session.caps, cursor)
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    return out
