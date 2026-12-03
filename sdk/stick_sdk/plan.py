"""计划：编排器、步骤、风格、JSON 双向（docs/sdk.md 第 3、4、5a 节；结构见 docs/plan-schema.json）。

Python 编排器与 JSON 是同一个东西的两种写法：Plan.from_json(p.to_json()) == p。
坐标（at、path）是屏幕像素，或计划带 frame 时的单位坐标（由编译换算）；本模块不换算、不碰屏幕。
"""
from __future__ import annotations

import copy
import math
from dataclasses import MISSING, dataclass, field, fields
from typing import Optional, Union

from stick import hidtl
from stick.client import StickError


# ---- 风格 ----
WPM_RANGE = (5, 250)
TYPOS_RANGE = (0.0, 0.2)


@dataclass(frozen=True)
class Robot:
    """精确快速（默认）。"""
    def to_json(self) -> dict:
        return {"kind": "robot"}


@dataclass(frozen=True)
class Human:
    """像人：参数含义见 docs/sdk.md 5a；seed=None 时编译随机生成并写进结果。"""
    wpm: float = 55
    typos: float = 0.0
    think: tuple[int, int] = (150, 600)
    seed: Optional[int] = None

    def to_json(self) -> dict:
        d = {"kind": "human", "wpm": self.wpm, "typos": self.typos, "think": list(self.think)}
        if self.seed is not None:
            d["seed"] = self.seed
        return d


Style = Union[Robot, Human]


def _is_num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _is_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _style_err(s) -> Optional[str]:
    """风格对象不合法时返回原因。"""
    if isinstance(s, Robot):
        return None
    if not isinstance(s, Human):
        return f"风格必须是 Robot 或 Human，不是 {type(s).__name__}"
    if not (_is_num(s.wpm) and WPM_RANGE[0] <= s.wpm <= WPM_RANGE[1]):
        return f"wpm 必须是 {WPM_RANGE[0]}–{WPM_RANGE[1]} 的数，不是 {s.wpm!r}"
    if not (_is_num(s.typos) and TYPOS_RANGE[0] <= s.typos <= TYPOS_RANGE[1]):
        return f"typos 必须是 {TYPOS_RANGE[0]}–{TYPOS_RANGE[1]} 的数，不是 {s.typos!r}"
    t = s.think
    if not (isinstance(t, (tuple, list)) and len(t) == 2 and all(_is_int(x) and x >= 0 for x in t) and t[0] <= t[1]):
        return f"think 必须是两个非负整数 [最短, 最长]（毫秒），不是 {t!r}"
    if s.seed is not None and not _is_int(s.seed):
        return f"seed 必须是整数，不是 {s.seed!r}"
    return None


def style_from_json(d: Optional[dict]) -> Optional[Style]:
    """None → None；kind 未知、未知字段、参数越界 → ValueError。"""
    if d is None:
        return None
    if not isinstance(d, dict):
        raise ValueError(f"style 必须是对象，不是 {type(d).__name__}")
    kind = d.get("kind")
    if kind == "robot":
        extra = set(d) - {"kind"}
        if extra:
            raise ValueError(f"robot 风格没有字段 {sorted(extra)}")
        return Robot()
    if kind == "human":
        extra = set(d) - {"kind", "wpm", "typos", "think", "seed"}
        if extra:
            raise ValueError(f"human 风格没有字段 {sorted(extra)}")
        kw = {k: d[k] for k in ("wpm", "typos", "seed") if k in d}
        if "think" in d:
            t = d["think"]
            if not (isinstance(t, (list, tuple)) and len(t) == 2):
                raise ValueError(f"think 必须是两个非负整数 [最短, 最长]（毫秒），不是 {t!r}")
            kw["think"] = tuple(t)
        h = Human(**kw)
        err = _style_err(h)
        if err:
            raise ValueError(err)
        return h
    raise ValueError(f"style.kind 必须是 robot 或 human，不是 {kind!r}")


# ---- 键名 ----

KEYSETS = ("87", "full")     # 计划的 keyset：标准 87 键（默认）；full 放开 F13–F24、NUMLOCK（自检与演练用）
# 常见别名（意图层宽松些，硬件层的接口仍只认 hidtl 的正名）：修饰名与单键名
MOD_ALIASES = {"win": "gui", "windows": "gui", "super": "gui", "cmd": "gui", "command": "gui", "meta": "gui",
               "control": "ctrl", "option": "alt", "opt": "alt"}
KEY_ALIASES = {"WIN": "LGUI", "WINDOWS": "LGUI", "LWIN": "LGUI", "RWIN": "RGUI", "SUPER": "LGUI", "CMD": "LGUI",
               "META": "LGUI", "RETURN": "ENTER", "ESCAPE": "ESC", "DEL": "DELETE", "INS": "INSERT",
               "PAGEUP": "PGUP", "PAGEDOWN": "PGDN", "BKSP": "BACKSPACE", "PRTSC": "PRINTSCREEN"}
# 单按修饰键仍要写 lctrl / lshift 等（ctrl 单独写报错并提示），不和组合里的修饰名混


def parse_key(combo: str, keyset: str = "87") -> tuple[int, int]:
    """一个组合 → (修饰位, 用途码)，坏了抛 ValueError。

    "ctrl+shift+s"：最后一段是键名（hidtl.KEYS，不分大小写），前面是修饰名（hidtl.MODS，不分大小写），各段两边空白忽略。
    键名不在 KEYS 时，单个可打印字符按美式布局映射（hidtl.ASCII），要 Shift 的字符自动加 shift 位："/" → SLASH，"?" → shift+SLASH。
    "+" 本身写作 "+" 或 "ctrl++"。单按修饰键用 KEYS 里的 lctrl / lshift 等。
    认常见别名：修饰名 win / cmd / super / meta = gui、control = ctrl、option = alt（MOD_ALIASES）；
    键名 win = LGUI、return = ENTER、escape = ESC、del = DELETE、pageup = PGUP 等（KEY_ALIASES）。
    keyset="87"（默认）只认标准 87 键（hidtl.KEYS_87）；"full" 放开 F13–F24、NUMLOCK。
    """
    if keyset not in KEYSETS:
        raise ValueError(f"keyset 必须是 {' / '.join(KEYSETS)} 之一，不是 {keyset!r}")
    if not isinstance(combo, str) or not combo.strip():
        raise ValueError(f"按键必须是非空字符串，不是 {combo!r}")
    if combo == "+" or combo.endswith("++"):
        head, main = combo[:-1], "+"
        heads = head[:-1].split("+") if head else []
    else:
        parts = combo.split("+")
        heads, main = parts[:-1], parts[-1]
    mods = 0
    for p in heads:
        n = p.strip().lower()
        n = MOD_ALIASES.get(n, n)
        if n not in hidtl.MODS:
            raise ValueError(f"{combo!r} 里的修饰名 {p.strip()!r} 认不出（可用 {' '.join(hidtl.MODS)}；"
                             f"Windows 键写 gui 或 win）")
        mods |= hidtl.MODS[n]
    m = main if main == "+" else main.strip()
    if not m:
        raise ValueError(f"{combo!r} 缺键名")
    up = KEY_ALIASES.get(m.upper(), m.upper()) if m.upper() not in hidtl.KEYS else m.upper()
    if up in hidtl.KEYS:
        code = hidtl.KEYS[up]
        if keyset == "87" and code not in hidtl.KEYS_87:
            raise ValueError(f"{combo!r} 里的 {up} 不在标准 87 键里（F13–F24、NUMLOCK 只给自检与演练用，"
                             f"确需使用把计划的 keyset 设为 full；或换成不常用的 87 键如 PAUSE、SCROLLLOCK）")
        return mods, code
    if len(m) == 1 and m in hidtl.ASCII and m not in "\n\t ":
        code, shift = hidtl.ASCII[m]
        return mods | (hidtl.MODS["shift"] if shift else 0), code
    hint = f"（单按修饰键写 l{m.lower()}）" if m.lower() in hidtl.MODS else ""
    raise ValueError(f"{combo!r} 里的键名 {m!r} 认不出{hint}")


def parse_mods(mods) -> int:
    """click / drag / scroll 的 mods → 修饰位；坏了抛 ValueError。

    mods 是修饰名数组（hidtl.MODS：ctrl shift alt gui rctrl rshift ralt rgui，不分大小写；也认 MOD_ALIASES，
    如 win / cmd = gui），与硬件层 HID 动作的 mods 同名同义；重复的去掉；None 或空数组 = 0。
    Plan 的步骤方法与 from_json 会把合法的 mods 整理成正名（别名换正名、去重、按修饰位顺序），所以 to_json 写出的是正名。
    """
    if mods is None:
        return 0
    if not isinstance(mods, (list, tuple)):
        raise ValueError(f"mods 必须是修饰名数组，如 [\"ctrl\"]，不是 {mods!r}")
    bits = 0
    for m in mods:
        n = m.strip().lower() if isinstance(m, str) else None
        n = MOD_ALIASES.get(n, n)
        if n not in hidtl.MODS:
            raise ValueError(f"mods 里的修饰名 {m!r} 认不出（可用 {' '.join(hidtl.MODS)}；Windows 键写 gui 或 win）")
        bits |= hidtl.MODS[n]
    return bits


def parse_keys(keys: Union[str, list[str]], keyset: str = "87") -> list[tuple[int, int]]:
    """Key 步骤的 keys → 依次按的 [(修饰位, 用途码)…]；坏了抛 ValueError。keyset 同 parse_key。"""
    if isinstance(keys, str):
        return [parse_key(keys, keyset)]
    if not isinstance(keys, (list, tuple)) or not keys:
        raise ValueError(f"keys 必须是字符串或非空字符串数组，不是 {keys!r}")
    return [parse_key(k, keyset) for k in keys]


# ---- 步骤（坐标是 (x, y) 元组；JSON 里是 [x, y]） ----
Point = tuple[float, float]


@dataclass
class MoveTo:
    at: Point
    style: Optional[Style] = None


@dataclass
class Click:
    at: Optional[Point] = None
    button: str = "left"          # left right middle back forward（hidtl.BUTTONS）
    count: int = 1                # 1–3（3 = 三击，选中整行）
    style: Optional[Style] = None
    mods: Optional[list[str]] = None   # 修饰名数组（规则见 parse_mods）：先按下修饰键，再点击，最后松开


@dataclass
class Drag:
    path: list[Point]             # ≥ 2 点
    button: str = "left"
    speed: float = 750            # 像素/秒（Robot 用；Human 按距离定时）
    style: Optional[Style] = None
    mods: Optional[list[str]] = None   # 按下鼠标键前按下修饰键，松开鼠标键后再松开


@dataclass
class Type:
    text: str                     # 美式布局 ASCII 与 \n \t；别的字符 → bad_text
    style: Optional[Style] = None


@dataclass
class Key:
    keys: Union[str, list[str]]   # "ctrl+shift+s" 或依次按的数组；规则见 parse_key
    style: Optional[Style] = None


@dataclass
class Scroll:
    dy: int = 0
    dx: int = 0
    at: Optional[Point] = None
    style: Optional[Style] = None
    mods: Optional[list[str]] = None   # 滚动期间按住的修饰键（如 ctrl 缩放）


@dataclass
class Media:
    name: str                     # hidtl.MEDIA 的名字（不分大小写，编排器存小写）：volume_up volume_down mute play_pause …
    style: Optional[Style] = None


@dataclass
class Wait:
    ms: int                        # 0–600000


@dataclass
class Timeline:
    file: Optional[str] = None     # 二选一
    records: Optional[list] = None # stick.hidtl.Rec 列表


Step = Union[MoveTo, Click, Drag, Type, Key, Scroll, Media, Wait, Timeline]
STEP_NAMES = {"move_to": MoveTo, "click": Click, "drag": Drag, "type": Type, "key": Key,
              "scroll": Scroll, "media": Media, "wait": Wait, "timeline": Timeline}
CLICK_COUNTS = (1, 2, 3)
_DO_OF = {cls: name for name, cls in STEP_NAMES.items()}
WAIT_MAX = 600000
CHECKPOINT_MAX = 600000
CHECKPOINT_MIN = 20       # 巡检间隔下限（0 另算：只在开始前查）；再小就是空转读窗口，也快不过急停本身约 20 ms
_OP_OF = {name: op for op, name in hidtl.OP_NAMES.items()}
_PLAN_KEYS = {"$schema", "plan", "style", "guard", "frame", "dry_run", "verify", "checkpoint_ms", "keyset", "steps"}
_QUERY_KEYS = {"class", "process", "title", "match"}
_FRAME_KEYS = {"window", "rect", "area", "units", "fit", "margin"}


def _bad(i: Optional[int], msg: str, code: str = "bad_plan") -> StickError:
    """i 是步骤下标（0 起），消息写「第 i+1 步」；i 为 None 时 msg 自带字段名。"""
    if i is None:
        return StickError(code, msg)
    return StickError(code, f"第 {i + 1} 步：{msg}", data={"step": i})


def _point_err(p, name: str) -> Optional[str]:
    if not (isinstance(p, (tuple, list)) and len(p) == 2 and all(_is_num(v) for v in p)):
        return f"{name} 必须是两个数 [x, y]，不是 {p!r}"
    return None


def _query_err(q, name: str) -> Optional[str]:
    if not isinstance(q, dict):
        return f"{name} 必须是对象"
    extra = set(q) - _QUERY_KEYS
    if extra:
        return f"{name} 没有字段 {sorted(extra)}"
    if not any(k in q for k in ("class", "process", "title")):
        return f"{name} 至少要有 class / process / title 之一"
    for k in ("class", "process", "title"):
        if k in q and not (isinstance(q[k], str) and q[k]):
            return f"{name}.{k} 必须是非空字符串"
    if "match" in q and q["match"] not in ("exact", "contains"):
        return f"{name}.match 必须是 exact 或 contains"
    return None


def _guard_err(g) -> Optional[str]:
    if not isinstance(g, dict) or not g:
        return "guard 必须是非空对象"
    extra = set(g) - {"foreground", "within"}
    if extra:
        return f"guard 没有字段 {sorted(extra)}"
    if "foreground" in g:
        err = _query_err(g["foreground"], "guard.foreground")
        if err:
            return err
    if "within" in g:
        w = g["within"]
        if not isinstance(w, dict):
            return "guard.within 必须是对象"
        extra = set(w) - {"window", "area"}
        if extra:
            return f"guard.within 没有字段 {sorted(extra)}"
        if "window" not in w:
            return "guard.within 缺 window"
        err = _query_err(w["window"], "guard.within.window")
        if err:
            return err
        if "area" in w and w["area"] not in ("client", "window"):
            return "guard.within.area 必须是 client 或 window"
    return None


def _frame_err(f) -> Optional[str]:
    if not isinstance(f, dict):
        if callable(getattr(f, "to_json", None)):
            return None          # screen.Frame
        return "frame 必须是对象或 screen.Frame"
    extra = set(f) - _FRAME_KEYS
    if extra:
        return f"frame 没有字段 {sorted(extra)}"
    if ("window" in f) == ("rect" in f):
        return "frame 要有 window 或 rect（二选一）"
    if "window" in f:
        err = _query_err(f["window"], "frame.window")
        if err:
            return err
    else:
        r = f["rect"]
        if not (isinstance(r, (list, tuple)) and len(r) == 4 and all(_is_int(v) for v in r)
                and r[0] < r[2] and r[1] < r[3]):
            return "frame.rect 必须是四个整数 [left, top, right, bottom]，且 left < right、top < bottom"
        if "area" in f:
            return "frame.area 只和 window 一起用"
    if "area" in f and f["area"] not in ("client", "window"):
        return "frame.area 必须是 client 或 window"
    u = f.get("units")
    if not (isinstance(u, (list, tuple)) and len(u) == 2 and all(_is_num(v) and v > 0 for v in u)):
        return "frame.units 必须是两个正数 [宽, 高]"
    if "fit" in f and f["fit"] not in ("contain", "stretch"):
        return "frame.fit 必须是 contain 或 stretch"
    if "margin" in f and not (_is_int(f["margin"]) and f["margin"] >= 0):
        return "frame.margin 必须是非负整数"
    return None


def _rec_err(r) -> Optional[str]:
    if not isinstance(r, hidtl.Rec):
        return f"必须是 hidtl.Rec，不是 {type(r).__name__}"
    if not all(_is_int(v) for v in (r.dt, r.op, r.a, r.b, r.c)):
        return "dt op a b c 必须是整数"
    return hidtl.check(r)


def _step_err(s, keyset: str = "87") -> Optional[tuple[str, str]]:
    """步骤不合法时返回 (错误码, 原因)。"""
    if type(s) not in _DO_OF:
        return "bad_plan", f"不是步骤对象：{type(s).__name__}"
    if hasattr(s, "style") and s.style is not None:
        err = _style_err(s.style)
        if err:
            return "bad_plan", "style：" + err
    if isinstance(s, MoveTo) or (isinstance(s, (Click, Scroll)) and s.at is not None):
        err = _point_err(s.at, "at")
        if err:
            return "bad_plan", err
    if isinstance(s, (Click, Drag)) and s.button not in hidtl.BUTTONS:
        return "bad_plan", f"button 必须是 {' / '.join(hidtl.BUTTONS)} 之一，不是 {s.button!r}"
    if isinstance(s, Click) and not (_is_int(s.count) and s.count in CLICK_COUNTS):
        return "bad_plan", f"count 必须是 1、2 或 3，不是 {s.count!r}"
    if isinstance(s, (Click, Drag, Scroll)):
        try:
            parse_mods(s.mods)
        except ValueError as e:
            return "bad_plan", str(e)
    if isinstance(s, Media) and not (isinstance(s.name, str) and s.name.lower() in hidtl.MEDIA):
        return "bad_plan", f"media 的 name {s.name!r} 认不出（可用 {' '.join(hidtl.MEDIA)}）"
    if isinstance(s, Drag):
        if not (isinstance(s.path, (list, tuple)) and len(s.path) >= 2):
            return "bad_plan", "path 至少要两个点"
        for k, p in enumerate(s.path):
            err = _point_err(p, f"path[{k}]")
            if err:
                return "bad_plan", err
        if not (_is_num(s.speed) and s.speed > 0):
            return "bad_plan", f"speed 必须是正数（像素/秒），不是 {s.speed!r}"
    if isinstance(s, Type):
        if not isinstance(s.text, str):
            return "bad_plan", f"text 必须是字符串，不是 {type(s.text).__name__}"
        bad = sorted({c for c in s.text if c not in hidtl.ASCII})
        if bad:
            shown = " ".join(repr(c) for c in bad[:8]) + (" …" if len(bad) > 8 else "")
            return "bad_text", f"text 含美式键盘打不出的字符 {shown}（只支持 ASCII 可打印字符与 \\n \\t）。{hidtl.TEXT_HINT}"
    if isinstance(s, Key):
        try:
            parse_keys(s.keys, keyset)
        except ValueError as e:
            return "bad_plan", str(e)
    if isinstance(s, Scroll):
        if not (_is_int(s.dy) and _is_int(s.dx)):
            return "bad_plan", "dy、dx 必须是整数（格数）"
        if s.dy == 0 and s.dx == 0:
            return "bad_plan", "dy 与 dx 都是 0"
    if isinstance(s, Wait) and not (_is_int(s.ms) and 0 <= s.ms <= WAIT_MAX):
        return "bad_plan", f"ms 必须是 0–{WAIT_MAX} 的整数，不是 {s.ms!r}"
    if isinstance(s, Timeline):
        if (s.file is None) == (s.records is None):
            return "bad_plan", "timeline 要有 file 或 records（二选一）"
        if s.file is not None and not (isinstance(s.file, str) and s.file):
            return "bad_plan", "file 必须是非空字符串"
        if s.records is not None:
            if not isinstance(s.records, (list, tuple)) or not s.records:
                return "bad_plan", "records 必须是非空数组"
            for k, r in enumerate(s.records):
                err = _rec_err(r)
                if err:
                    return "bad_plan", f"records[{k}]：{err}"
    return None


# ---- JSON 转换（步骤） ----

def _step_to_json(s) -> dict:
    d = {"do": _DO_OF[type(s)]}
    for f in fields(s):
        v = getattr(s, f.name)
        if v is None or (f.default is not MISSING and v == f.default) or (f.name == "mods" and v == []):
            continue
        if f.name == "style":
            v = v.to_json()
        elif f.name == "at":
            v = list(v)
        elif f.name == "path":
            v = [list(p) for p in v]
        elif f.name == "records":
            v = [r.to_dict() for r in v]
        elif isinstance(v, (list, tuple)):
            v = list(v)
        d[f.name] = v
    return d


def _rec_from_json(i: int, k: int, r) -> hidtl.Rec:
    where = f"records[{k}]"
    if not isinstance(r, dict):
        raise _bad(i, f"{where} 必须是对象")
    extra = set(r) - {"dt", "op", "a", "b", "c"}
    if extra:
        raise _bad(i, f"{where} 没有字段 {sorted(extra)}")
    if "dt" not in r or "op" not in r:
        raise _bad(i, f"{where} 缺 dt 或 op")
    op = r["op"]
    if isinstance(op, str):
        if op not in _OP_OF:
            raise _bad(i, f"{where}.op {op!r} 认不出（可用 {' '.join(_OP_OF)}）")
        op = _OP_OF[op]
    vals = [r["dt"], op, r.get("a", 0), r.get("b", 0), r.get("c", 0)]
    if not all(_is_int(v) for v in vals):
        raise _bad(i, f"{where} 的 dt op a b c 必须是整数")
    return hidtl.Rec(*vals)


def _step_from_json(i: int, d) -> Step:
    if not isinstance(d, dict):
        raise _bad(i, f"步骤必须是对象，不是 {type(d).__name__}")
    do = d.get("do")
    if do not in STEP_NAMES:
        raise _bad(i, f"do {do!r} 认不出（可用 {' '.join(STEP_NAMES)}）")
    cls = STEP_NAMES[do]
    fs = {f.name: f for f in fields(cls)}
    extra = set(d) - set(fs) - {"do"}
    if extra:
        raise _bad(i, f"{do} 没有字段 {sorted(extra)}")
    missing = [n for n, f in fs.items() if f.default is MISSING and n not in d]
    if missing:
        raise _bad(i, f"{do} 缺 {' '.join(missing)}")
    kw = {}
    for n, v in d.items():
        if n == "do":
            continue
        if n == "style":
            try:
                v = style_from_json(v)
            except ValueError as e:
                raise _bad(i, f"style：{e}") from None
        elif n == "at" and isinstance(v, list):
            v = tuple(v)
        elif n == "path" and isinstance(v, list):
            v = [tuple(p) if isinstance(p, list) else p for p in v]
        elif n == "records" and v is not None:
            if not isinstance(v, list):
                raise _bad(i, "records 必须是数组")
            v = [_rec_from_json(i, k, r) for k, r in enumerate(v)]
        elif n == "keys" and isinstance(v, list):
            v = list(v)
        elif n == "mods":
            v = _mods_arg(v)
        elif n == "name" and cls is Media and isinstance(v, str):
            v = v.lower()                    # 多媒体名不分大小写，存小写正名
        kw[n] = v
    return cls(**kw)


def _mods_arg(mods):
    """mods 参数整理成正名数组：别名换正名、去重、按修饰位顺序（ctrl shift alt gui rctrl rshift ralt rgui）排；
    None 或空数组 → None；字符串（Python 写法）当一项。有认不出的名字就原样留给 validate 报错。"""
    if isinstance(mods, str):
        mods = [mods]
    if mods is None or (isinstance(mods, (list, tuple)) and not mods):
        return None
    try:
        bits = parse_mods(mods)
    except ValueError:
        return list(mods) if isinstance(mods, (list, tuple)) else mods
    return [n for n, b in hidtl.MODS.items() if bits & b]


@dataclass
class Plan:
    """编排器。方法返回 self，可以链式写。"""
    style: Style = field(default_factory=Robot)
    guard: Optional[dict] = None          # {"foreground": {...}} / {"within": {...}}，可同时有；见 screen.Window.foreground()
    frame: Optional[object] = None        # screen.Frame 或计划 JSON 的 frame dict
    steps: list = field(default_factory=list)
    dry_run: bool = False
    checkpoint_ms: int = 200              # 巡检间隔（执行期间每隔这么久查一次前提 guard）；0 = 只在开始前查
    verify: bool = False                  # 执行期间用 Raw Input 核对设备实际发出的输入，结果多一个 verify 段（docs/sdk.md 第 8 节）
    keyset: str = "87"                    # Key 步骤认哪些键：87 = 标准 87 键；full 放开 F13–F24、NUMLOCK（自检与演练用）

    def _add(self, step) -> "Plan":
        self.steps.append(step)
        return self

    def move_to(self, at: Point, style: Optional[Style] = None) -> "Plan":
        return self._add(MoveTo(at, style))

    def click(self, at: Optional[Point] = None, button: str = "left", count: int = 1, style: Optional[Style] = None,
              mods: Optional[list[str]] = None) -> "Plan":
        return self._add(Click(at, button, count, style, _mods_arg(mods)))

    def drag(self, path: list[Point], button: str = "left", speed: float = 750, style: Optional[Style] = None,
             mods: Optional[list[str]] = None) -> "Plan":
        return self._add(Drag(list(path) if isinstance(path, (list, tuple)) else path, button, speed, style,
                              _mods_arg(mods)))

    def type(self, text: str, style: Optional[Style] = None) -> "Plan":
        return self._add(Type(text, style))

    def key(self, keys: Union[str, list[str]], style: Optional[Style] = None) -> "Plan":
        return self._add(Key(keys, style))

    def scroll(self, dy: int = 0, dx: int = 0, at: Optional[Point] = None, style: Optional[Style] = None,
               mods: Optional[list[str]] = None) -> "Plan":
        return self._add(Scroll(dy, dx, at, style, _mods_arg(mods)))

    def media(self, name: str, style: Optional[Style] = None) -> "Plan":
        return self._add(Media(name.lower() if isinstance(name, str) else name, style))

    def wait(self, ms: int) -> "Plan":
        return self._add(Wait(ms))

    def timeline(self, file: Optional[str] = None, records: Optional[list] = None) -> "Plan":
        return self._add(Timeline(file, list(records) if isinstance(records, (list, tuple)) else records))

    def validate(self) -> None:
        """静态检查，坏了抛 StickError("bad_plan" / "bad_text")。

        步骤错误的消息是「第 N 步：原因」（N 从 1 起），data={"step": 下标（0 起）}；计划级字段的消息以字段名开头。
        查：风格参数、guard / frame 结构、键名（按 keyset）与修饰名（含 mods）、按钮名、count、多媒体名、path ≥ 2 点、
        wait 范围、坐标是数、
        text 只含 hidtl.ASCII 里的字符、timeline 二选一与记录合法。不检查坐标在不在屏幕上（编译做）。
        """
        err = _style_err(self.style)
        if err:
            raise _bad(None, "style：" + err)
        if self.guard is not None:
            err = _guard_err(self.guard)
            if err:
                raise _bad(None, err)
        if self.frame is not None:
            err = _frame_err(self.frame)
            if err:
                raise _bad(None, err)
        if not isinstance(self.dry_run, bool):
            raise _bad(None, "dry_run 必须是 true / false")
        if not isinstance(self.verify, bool):
            raise _bad(None, "verify 必须是 true / false")
        if not (_is_int(self.checkpoint_ms) and
                (self.checkpoint_ms == 0 or CHECKPOINT_MIN <= self.checkpoint_ms <= CHECKPOINT_MAX)):
            raise _bad(None, f"checkpoint_ms 必须是 0（只在开始前查）或 {CHECKPOINT_MIN}–{CHECKPOINT_MAX} 的整数")
        if self.keyset not in KEYSETS:
            raise _bad(None, f"keyset 必须是 {' / '.join(KEYSETS)} 之一，不是 {self.keyset!r}")
        if not isinstance(self.steps, list):
            raise _bad(None, "steps 必须是数组")
        for i, s in enumerate(self.steps):
            e = _step_err(s, self.keyset)
            if e:
                raise _bad(i, e[1], e[0])

    def to_json(self) -> dict:
        """docs/sdk.md 第 3 节格式；frame 是 Frame 时用 Frame.to_json()；records 用 Rec.to_dict()；默认值省略（style 总写）。"""
        d = {"plan": 1, "style": self.style.to_json()}
        if self.guard is not None:
            d["guard"] = copy.deepcopy(self.guard)
        if self.frame is not None:
            d["frame"] = copy.deepcopy(self.frame) if isinstance(self.frame, dict) else self.frame.to_json()
        if self.dry_run:
            d["dry_run"] = True
        if self.verify:
            d["verify"] = True
        if self.checkpoint_ms != 200:
            d["checkpoint_ms"] = self.checkpoint_ms
        if self.keyset != "87":
            d["keyset"] = self.keyset
        d["steps"] = [_step_to_json(s) for s in self.steps]
        return d

    @staticmethod
    def from_json(d: dict) -> "Plan":
        """反过来，并做 validate()。未知字段、未知 do、类型不对 → StickError("bad_plan")。frame、guard 保持 dict。"""
        if not isinstance(d, dict):
            raise _bad(None, f"计划必须是对象，不是 {type(d).__name__}")
        extra = set(d) - _PLAN_KEYS
        if extra:
            raise _bad(None, f"计划没有字段 {sorted(extra)}")
        if d.get("plan") != 1 or isinstance(d.get("plan"), bool):
            raise _bad(None, f"plan 必须是 1（格式版本），不是 {d.get('plan')!r}")
        if "steps" not in d or not isinstance(d["steps"], list):
            raise _bad(None, "steps 必须是数组")
        try:
            style = style_from_json(d.get("style")) or Robot()
        except ValueError as e:
            raise _bad(None, f"style：{e}") from None
        p = Plan(style=style,
                 guard=copy.deepcopy(d["guard"]) if d.get("guard") is not None else None,
                 frame=copy.deepcopy(d["frame"]) if d.get("frame") is not None else None,
                 steps=[_step_from_json(i, s) for i, s in enumerate(d["steps"])],
                 dry_run=d.get("dry_run", False),
                 verify=d.get("verify", False),
                 checkpoint_ms=d.get("checkpoint_ms", 200),
                 keyset=d.get("keyset", "87"))
        p.validate()
        return p
