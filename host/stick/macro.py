"""宏 JSON（docs/web.md 第 7 节、web/spec/macro.schema.json）：校验、展开步数、名字规则。
纯函数，命令行、MCP、假设备共用。

步骤与 HID 接口动作（POST /v1/hid 的 HidAction）同名同义：tap / down / up（键名用标准 87 键的规范写法，
mods 是修饰名数组）、text、media、move、click、press、release、wheel、hwheel、wait；moveto、repeat、label、
click 的 n、等待区间与超过接口上限的等待 / 打字是宏独有的扩展。宏 JSON 只有这一种格式，不带版本字段。
校验与网页的 web/src/core/macro-format.js、播放器 apps/macro/main.lua 同结论，对照样例在 web/test/macro_vectors.json。
不认识的写法（{"key":"ctrl+s"}、{"type":…}、{"scroll":…}、顶层的 v）报错并给出该怎么写，不自动改。
"""
from __future__ import annotations

import copy
import json
import re
from typing import Any, Optional

from . import hidtl

STEPS_MAX = 500            # 展开前的步骤对象总数（含 repeat 本身与里面的步骤）
FILE_MAX = 16 * 1024       # 文件上限（按上传的紧凑 JSON 算）
DEPTH_MAX = 4              # repeat 最多嵌套几层
REPEAT_MIN, REPEAT_MAX = 1, 1000
LABEL_MAX = 24             # label 字节数（UTF-8）
NAME_MAX = 48              # 宏名字节数（UTF-8）；文件名 = 宏名 + ".json"
NOTE_MAX = 1000
TEXT_MAX = 1000            # 一个 text 步骤的字符数（接口一次 256，播放器拆开发）
TYPE_MAX = TEXT_MAX        # 旧名（keys.json 的 limits.type）
WAIT_MAX = 600_000         # 一次等待最多 10 分钟
MOVE_MAX = hidtl.MOVE_MAX  # 相对移动各 ±2000（同 hid.move）
WHEEL_MAX = hidtl.WHEEL_MAX
CLICK_N_MAX = 10
MODS_MAX = 8
MODES = ("once", "loop")
AUTHORS = ("blocks", "agent", "hand")
BUTTONS = tuple(hidtl.BUTTONS)
MEDIA = tuple(hidtl.MEDIA)
MODS = tuple(hidtl.MODS)                       # ctrl shift alt gui rctrl rshift ralt rgui
KEYS87 = tuple(hidtl.KEYS_87_NAMES)            # 规范写法（大写）
TOP_KEYS = ("name", "kind", "mode", "author", "rev", "note", "fps", "deadzone", "steps")   # fps、deadzone 只用于手柄宏
# 宏的种类（12-09）：键盘宏（键盘鼠标，USB 模式 hid）/ 手柄宏（USB 模式 xinput）；不写是键盘宏（以前的宏不用改）
MACRO_KINDS = ("keyboard", "gamepad")
USB_OF_KIND = {"keyboard": "hid", "gamepad": "xinput"}
# 步骤种类，顺序同 macro-format.js 的 KINDS
KINDS = ("tap", "down", "up", "text", "media", "moveto", "move", "click", "press", "release", "wheel", "hwheel",
         "wait", "repeat")
# 键盘宏的步骤是上面这些；wait、repeat 两种宏都有（手柄宏的 wait 还能写帧 "3f" 与 "until"）
# 手柄宏的步骤就是手柄动作（docs/pad-actions.md 第 3 节；hidtl.from_pad_actions 的写法）加 label、repeat
PAD_KINDS = tuple(k for k in hidtl.PAD_ACTION_KEYS if k != "wait")
COMMON_KINDS = ("wait", "repeat")
KB_KINDS = tuple(k for k in KINDS if k not in PAD_KINDS and k not in COMMON_KINDS)
# 步骤里除了类型键与 label 还允许的字段
EXTRA = {"tap": {"mods"}, "down": {"mods"}, "click": {"n"}, "repeat": {"steps"}}
PAD_BUTTONS = tuple(hidtl.PAD_BUTTONS)       # a b x y lb rb ls rs start back guide dpad_*（不分大小写）
# 不认识的步骤键 → 该写成什么（只用来给出改法，不自动改）
RENAMED = {"key": "tap + mods", "type": "text", "scroll": "wheel"}

# 存放位置：设备存储区（/v1/fs 路径）与 TF 卡（/v1/sd 路径）；Lua 里是 fs.* 与 sd.* 的应用目录
APP_ID = "macro"
FS_DIR = f"/data/{APP_ID}"
SD_DIR = f"/stick/data/{APP_ID}"
CURRENT_FILE = "_current.json"   # 当前宏 {"where","name"}，播放器写、给主机与网页读（列宏时忽略 _ 与 . 开头的文件）
KV_FILE = "kv.json"              # 播放器的 kv；它的 "cur" 是当前宏的备份（_current.json 读不到时用）
WHERES = ("fs", "sd")
_NAME_BAD = set('/\\:*?"<>|')

# 大小写只按 ASCII 折算（同播放器的 Lua :lower() / :upper()）：str.lower() 会把 U+212A 开尔文符号变成 k
_ASCII_LO = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")


def _lo(s: str) -> str:
    return s.translate(_ASCII_LO)


_KEYS_LO = {_lo(k) for k in KEYS87}
_KEYS_UP = set(KEYS87)
_KEYS_EXT_LO = {_lo(k) for k in hidtl.KEYS} - _KEYS_LO   # hidtl 认、宏不认的键（F13–F24、NUMLOCK）
# JS 的 String.prototype.trim 去掉的空白（Python 的 strip() 还会去 \x1c–\x1f、\x85，不一样）
_JS_WS = "\t\n\v\f\r              " \
         "    　﻿"


def _b(s: str) -> int:
    return len(s.encode("utf-8"))


def _int(v) -> bool:
    """整数（同 JSON Schema / JS：1.0 也算整数，true / false 不算）。"""
    return (isinstance(v, int) and not isinstance(v, bool)) or (isinstance(v, float) and v.is_integer())


def _num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _j(o) -> str:
    return json.dumps(o, ensure_ascii=False, separators=(",", ":"))


def _ci_in(v, names) -> bool:
    """不分大小写的取值表（同 schema 的 x-case-insensitive：两边都按 ASCII 转小写再比）。"""
    return isinstance(v, str) and _lo(v) in {_lo(n) for n in names}


# ---- 报错时给出改法用的解析（不自动改文档） ----
# 美式布局：可打字符 → (键名, 要不要 Shift)（同 hidtl.ASCII）
SYM = {"'": "QUOTE", ",": "COMMA", "-": "MINUS", ".": "PERIOD", "/": "SLASH", ";": "SEMICOLON", "=": "EQUAL",
       "[": "LBRACKET", "\\": "BACKSLASH", "]": "RBRACKET", "`": "GRAVE"}
SHIFTED = {"!": "1", "@": "2", "#": "3", "$": "4", "%": "5", "^": "6", "&": "7", "*": "8", "(": "9", ")": "0",
           "_": "MINUS", "+": "EQUAL", "{": "LBRACKET", "}": "RBRACKET", "|": "BACKSLASH", ":": "SEMICOLON",
           '"': "QUOTE", "<": "COMMA", ">": "PERIOD", "?": "SLASH", "~": "GRAVE"}


def char_key(ch: str) -> Optional[tuple[str, bool]]:
    """一个字符 → (键名, shift)；不是美式布局可打字符（空格、换行也不算）返回 None。"""
    if not isinstance(ch, str) or len(ch) != 1:
        return None
    if "a" <= ch <= "z" or "0" <= ch <= "9":
        return ch.upper(), False
    if "A" <= ch <= "Z":
        return ch, True
    if ch in SYM:
        return SYM[ch], False
    if ch in SHIFTED:
        return SHIFTED[ch], True
    return None


def parse_combo(combo) -> dict:
    """组合写法 "ctrl+shift+s" → {"tap": "S", "mods": ["ctrl", "shift"]}（报错时给出改法）。最后一段是键名，前面是修饰名（转小写、去重）；
    "+" 本身写 "+" 或 "ctrl++"；单个要 Shift 的符号自动加 shift。认不出的原样放进 tap / mods，让校验报出来。"""
    if not isinstance(combo, str):
        return {"tap": combo}
    if combo == "+" or combo.endswith("++"):
        head = combo[:-1]
        heads = head[:-1].split("+") if head else []
        main = "+"
    else:
        parts = combo.split("+")
        heads, main = parts[:-1], parts[-1]
    mods: list = []

    def add(m):
        if m not in mods:
            mods.append(m)
    for p in heads:
        add(_lo(p.strip(_JS_WS)))
    m = main if main == "+" else main.strip(_JS_WS)
    tap = m
    if m.upper() in _KEYS_UP:
        tap = m.upper()
    else:
        c = char_key(m)
        if c:
            tap = c[0]
            if c[1]:
                add("shift")
    return {"tap": tap, "mods": mods} if mods else {"tap": tap}


def parse_single(name):
    """按住 / 松开写成修饰名或符号时的改法：修饰名 → 左右的修饰键（shift → LSHIFT，rctrl → RCTRL），87 键名 → 大写，
    不用 Shift 的符号 → 键名（"/" → SLASH）；别的原样（去掉首尾空白）。"""
    if not isinstance(name, str):
        return name
    n = name.strip(_JS_WS)
    lo = _lo(n)
    if lo in MODS:
        return ("R" if lo.startswith("r") else "L") + re.sub(r"^r", "", lo).upper()
    if n.upper() in _KEYS_UP:
        return n.upper()
    c = char_key(n)
    return c[0] if c and not c[1] else n


# ---- 名字 ----
def check_name(name) -> Optional[str]:
    """宏名（= 文件名去掉 .json）：1–48 字节，不以 . _ 或空格开头、不以空格结尾，不含 / \\ : * ? " < > | 与控制字符，
    不能叫 kv（同 schema 的 name.pattern）。"""
    if not isinstance(name, str) or not name:
        return "宏名要是非空字符串"
    if _b(name) > NAME_MAX:
        return f"宏名最长 {NAME_MAX} 字节（UTF-8），现在 {_b(name)}"
    if name.startswith((".", "_", " ")):
        return "宏名不能以 . _ 或空格开头（. 与 _ 开头留给播放器自己的文件）"
    if name.endswith(" "):
        return "宏名不能以空格结尾"
    bad = [ch for ch in name if ch in _NAME_BAD or ord(ch) < 0x20 or ord(ch) == 0x7F]
    if bad:
        return f"宏名不能含 {bad[0]!r}"
    if re.fullmatch("[kK][vV]", name):
        return "宏名不能叫 kv（kv.json 是播放器自己的键值表）"
    return None


def file_name(name: str) -> str:
    return name + ".json"


def remote_path(name: str, where: str = "fs") -> str:
    """设备上的路径：fs → /v1/fs 的 /data/macro/<名>.json；sd → /v1/sd 的 /stick/data/macro/<名>.json。"""
    return f"{FS_DIR if where == 'fs' else SD_DIR}/{file_name(name)}"


def is_macro_file(fname: str) -> bool:
    """目录里哪些文件算宏：.json 结尾、不以 . 或 _ 开头（_current.json 等播放器自己的文件）、不是 kv.json。"""
    return fname.endswith(".json") and not fname.startswith((".", "_")) and fname != KV_FILE and len(fname) > 5


# ---- 校验 ----
def _key_why(v, field: str, allow_all: bool = False) -> Optional[str]:
    """tap / down / up 的键名：标准 87 键（不分大小写）；up 还认 all。"""
    if allow_all and isinstance(v, str) and _lo(v) == "all":
        return None
    if not isinstance(v, str):
        return f"{field} 要是键名字符串，不是 {json.dumps(v, ensure_ascii=False)}"
    if _lo(v) in _KEYS_LO:
        return None
    if not v.strip():
        return f"{field} 缺键名"
    if _lo(v) in MODS:
        return f"未知键名 {v}（单按修饰键写 {parse_single(v)}；组合键写 mods）"
    if "+" in v and v != "+":
        pc = parse_combo(v)
        if field == "up":
            return f"未知键名 {v}（up 只写一个键，如 {json.dumps(pc['tap'])}）"
        return f"未知键名 {v}（组合键写 {_j({field: pc['tap'], **({'mods': pc['mods']} if 'mods' in pc else {})})}）"
    c = char_key(v)
    if c:
        if c[1] and field != "up":
            return f"未知键名 {v}（写 {_j({field: c[0], 'mods': ['shift']})}）"
        return f"未知键名 {v}（键名写 {c[0]}）"
    if _lo(v) in _KEYS_EXT_LO:
        return (f"未知键名 {v}（宏只认标准 87 键，{v.upper()} 不在里面：换成不常用的 87 键如 PAUSE、SCROLLLOCK；"
                "一定要它就不用宏：stick_hid_play extended=true（命令行 hid-play --extended）、带 hid 权限的 Lua 应用、"
                "或 TF 卡上的时间线（stick_sd_put actions=… extended=true，再 stick_sd_play）"
                + ("；up 还认 all" if allow_all else "") + "）")
    return f"未知键名 {v}（只认标准 87 键" + ("，或 all" if allow_all else "") + "）"


def _unit(v, lo: float) -> bool:
    return _num(v) and lo <= v <= 1


def _step_errors(s, path: str, depth: int, errs: list[str], counter: list[int], mkind: str = "keyboard") -> None:
    counter[0] += 1
    if not isinstance(s, dict):
        errs.append(f"{path}：步骤要是对象")
        return
    kinds = [k for k in KINDS if k in s and k not in PAD_KINDS]
    if not kinds:
        pad = [k for k in PAD_KINDS if k in s]
        old = [k for k in RENAMED if k in s]
        if pad:
            errs.append(f"{path}：键盘宏里不能有手柄步骤 {pad[0]}（要做手柄宏，顶层写 \"kind\":\"gamepad\"）")
        elif old:
            errs.append(f"{path}：没有 {old[0]} 这种步骤，{_fix(old[0], s[old[0]])}")
        else:
            errs.append(f"{path}：不认识的步骤（要有 {' / '.join(KINDS)} 之一）")
        return
    if len(kinds) > 1:
        errs.append(f"{path}：一个步骤只能有一种（这里有 {' 和 '.join(kinds)}）")
        return
    k = kinds[0]
    v = s[k]
    extra = set(s) - {k, "label"} - EXTRA.get(k, set())
    if extra:
        errs.append(f"{path}：多余字段 {', '.join(sorted(extra))}")
    if "label" in s:
        lb = s["label"]
        if not isinstance(lb, str):
            errs.append(f"{path}.label：要是字符串")
        elif _b(lb) > LABEL_MAX:
            errs.append(f"{path}.label：最长 {LABEL_MAX} 字节（UTF-8），现在 {_b(lb)}")
    if k in ("tap", "down", "up"):
        why = _key_why(v, k, allow_all=k == "up")
        if why:
            errs.append(f"{path}：{why}")
        if "mods" in s:
            ms = s["mods"]
            if not isinstance(ms, list):
                errs.append(f"{path}.mods：要是修饰名数组，如 [\"ctrl\",\"shift\"]")
            else:
                bad = [m for m in ms if not _ci_in(m, MODS)]
                if bad:
                    errs.append(f"{path}.mods：未知修饰名 {bad[0]}（可用 {' '.join(MODS)}）")
                elif len({_lo(m) for m in ms}) != len(ms):
                    errs.append(f"{path}.mods：修饰键重复了")
                if len(ms) > MODS_MAX:
                    errs.append(f"{path}.mods：最多 {MODS_MAX} 个")
    elif k == "text":
        if not isinstance(v, str) or not v:
            errs.append(f"{path}：text 要是非空字符串")
        elif len(v) > TEXT_MAX:
            errs.append(f"{path}：text 最长 {TEXT_MAX} 个字符")
        else:
            bad = [ch for ch in v if not (" " <= ch <= "~" or ch in "\n\t")]
            if bad:
                errs.append(f"{path}：text 只限 ASCII 可打字符（与 \\n \\t），{bad[0]!r} 打不出。{hidtl.TEXT_HINT}")
    elif k == "media":
        if not _ci_in(v, MEDIA):
            errs.append(f"{path}：media 只认 {' '.join(MEDIA)}")
    elif k == "wait":
        if _int(v):
            if not 0 <= v <= WAIT_MAX:
                errs.append(f"{path}：wait 要在 0–{WAIT_MAX} 毫秒")
        elif isinstance(v, list) and len(v) == 2 and all(_int(x) for x in v):
            if not (0 <= v[0] <= WAIT_MAX and 0 <= v[1] <= WAIT_MAX):
                errs.append(f"{path}：wait 区间两头都要在 0–{WAIT_MAX} 毫秒")
            elif v[0] > v[1]:
                errs.append(f"{path}：wait 区间要先小后大")
        else:
            errs.append(f"{path}：wait 要是整数毫秒或 [最小, 最大]")
    elif k == "move":
        if not (isinstance(v, list) and len(v) == 2 and all(_int(x) and abs(x) <= MOVE_MAX for x in v)):
            errs.append(f"{path}：move 要是 [dx, dy]，各在 ±{MOVE_MAX} 以内的整数")
    elif k == "moveto":
        if not (isinstance(v, list) and len(v) == 2 and all(_num(x) and 0 <= x <= 100 for x in v)):
            errs.append(f"{path}：moveto 要是 [x, y]，主屏百分比 0–100")
    elif k in ("click", "press", "release"):
        if not _ci_in(v, BUTTONS):
            errs.append(f"{path}：{k} 只认 {' '.join(BUTTONS)}")
        if k == "click" and "n" in s and not (_int(s["n"]) and 1 <= s["n"] <= CLICK_N_MAX):
            errs.append(f"{path}.n：要是 1–{CLICK_N_MAX} 的整数")
    elif k in ("wheel", "hwheel"):
        if not (_int(v) and v != 0 and abs(v) <= WHEEL_MAX):
            errs.append(f"{path}：{k} 要是 ±{WHEEL_MAX} 以内、不为 0 的整数（"
                        + ("向上为正" if k == "wheel" else "向右为正") + "）")
    elif k == "repeat":
        if not (_int(v) and REPEAT_MIN <= v <= REPEAT_MAX):
            errs.append(f"{path}：repeat 要是 {REPEAT_MIN}–{REPEAT_MAX} 的整数")
        if depth + 1 > DEPTH_MAX:
            errs.append(f"{path}：repeat 最多嵌套 {DEPTH_MAX} 层")
        sub = s.get("steps")
        if not isinstance(sub, list) or not sub:
            errs.append(f"{path}.steps：repeat 要带非空的 steps 数组")
            return
        for i, x in enumerate(sub):            # 超了层数也往里数（步骤对象总数同网页的算法）
            _step_errors(x, f"{path}.steps[{i}]", depth + 1, errs, counter, mkind)


def _fix(old: str, v) -> str:
    """不认识的步骤键 key / type / scroll 该怎么写（给出具体的 JSON）。"""
    if old == "key":
        return f"写 {_j(parse_combo(v))}" if isinstance(v, str) and v else "写 {\"tap\":键名,\"mods\":[修饰名…]}"
    if old == "type":
        return f"写 {_j({'text': v})}" if isinstance(v, str) and len(v) <= 40 else "改成 text"
    return f"写 {_j({'wheel': v})}" if _int(v) else "改成 wheel"


def compact(doc) -> bytes:
    """上传到设备的样子：紧凑 JSON，UTF-8，中文不转义。"""
    return json.dumps(doc, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def check(doc: Any) -> list[str]:
    """返回中文错误列表（空 = 合法），每条带位置，如「steps[3].steps[0]：未知键名 F25」。"""
    if not isinstance(doc, dict):
        return ["宏要是 JSON 对象"]
    errs: list[str] = []
    if "v" in doc:
        errs.append("v：宏 JSON 不带版本字段，删掉 v")
    extra = set(doc) - set(TOP_KEYS) - {"v"}
    if extra:
        errs.append(f"多余字段 {', '.join(sorted(extra))}（只认 {' '.join(TOP_KEYS)}）")
    if "name" in doc:
        why = check_name(doc["name"])
        if why:
            errs.append(f"name：{why}")
    if "kind" in doc and doc["kind"] not in MACRO_KINDS:
        errs.append(f"kind：只认 {' / '.join(MACRO_KINDS)}（不写是 keyboard）")
    mkind = doc.get("kind") if doc.get("kind") in MACRO_KINDS else "keyboard"
    if mkind == "gamepad":
        if "fps" in doc and doc["fps"] not in hidtl.PAD_FPS:
            errs.append(f"fps：只认 {' / '.join(map(str, hidtl.PAD_FPS))}（不写是 60）")
        if "deadzone" in doc and doc["deadzone"] not in ("none", "xinput"):
            errs.append('deadzone：只认 "none" / "xinput"（不写是 none）')
    else:
        for k in ("fps", "deadzone"):
            if k in doc:
                errs.append(f"{k}：只用于手柄宏（顶层写 \"kind\":\"gamepad\"）")
    if "mode" in doc and doc["mode"] not in MODES:
        errs.append(f"mode：只认 {' / '.join(MODES)}")
    if "author" in doc and doc["author"] not in AUTHORS:
        errs.append(f"author：只认 {' / '.join(AUTHORS)}")
    if "rev" in doc and not (_int(doc["rev"]) and doc["rev"] >= 0):
        errs.append("rev：要是非负整数")
    if "note" in doc and not (isinstance(doc["note"], str) and _b(doc["note"]) <= NOTE_MAX):
        errs.append(f"note：要是字符串，最长 {NOTE_MAX} 字节")
    steps = doc.get("steps")
    if not isinstance(steps, list) or not steps:
        errs.append("steps：要是非空数组")
    else:
        counter = [0]
        if mkind == "gamepad":      # 手柄宏的步骤：同一套展开规则来查（设备上的播放器、网页也是它），只报第一处
            fps = doc.get("fps") if doc.get("fps") in hidtl.PAD_FPS else 60
            dz = doc.get("deadzone") if doc.get("deadzone") in ("none", "xinput") else "none"
            why, counter[0] = hidtl.pad_check(steps, fps, dz)
            if why:
                errs.append(f"steps：{why}")
        else:
            for i, s in enumerate(steps):
                _step_errors(s, f"steps[{i}]", 0, errs, counter, mkind)
        if counter[0] > STEPS_MAX:
            errs.append(f"steps：展开前共 {counter[0]} 个步骤对象，最多 {STEPS_MAX}")
    size = len(compact(doc))
    if size > FILE_MAX:
        errs.append(f"文件 {size} 字节，最多 {FILE_MAX}（16 KB）")
    return errs


validate = check


def count_steps(doc: dict) -> int:
    """展开前的步骤对象总数（含 repeat 本身；手柄宏的「同时」连同各条轨里的步骤）。"""
    def n(steps) -> int:
        total = 0
        for s in steps:
            total += 1
            if isinstance(s, dict) and "repeat" in s:
                total += n(s.get("steps") or [])
            elif isinstance(s, dict) and isinstance(s.get("together"), list):
                total += sum(n(lane) for lane in s["together"] if isinstance(lane, list))
        return total
    return n(doc.get("steps") or [])


def expand_count(doc: dict) -> int:
    """展开 repeat 后实际执行的步数（repeat、手柄宏的「同时」本身不算）；一轮的步数，loop 每轮都是这么多。"""
    def n(steps) -> int:
        total = 0
        for s in steps:
            if isinstance(s, dict) and "repeat" in s:
                total += int(s["repeat"]) * n(s.get("steps") or [])
            elif isinstance(s, dict) and isinstance(s.get("together"), list):   # 「同时」本身不算，算各条轨里的
                total += sum(n(lane) for lane in s["together"] if isinstance(lane, list))
            else:
                total += 1
        return total
    return n(doc.get("steps") or [])


def summary(doc: dict) -> dict:
    """列表里显示的摘要：mode、author、rev、步数、展开后步数。"""
    return {"kind": kind_of(doc), "mode": doc.get("mode", "once"), "author": doc.get("author"), "rev": doc.get("rev"),
            "steps": count_steps(doc), "expanded": expand_count(doc), "note": doc.get("note") or ""}


def kind_of(doc) -> str:
    """宏的种类：顶层 kind，不写或写错按 keyboard。"""
    k = doc.get("kind") if isinstance(doc, dict) else None
    return k if k in MACRO_KINDS else "keyboard"


def web_tables() -> dict:
    """网页积木编辑器与 schema 生成器（web/tools/gen_macro_schema.mjs）用的表（web/spec/keys.json；tests/test_macro_web.py
    核对两边一致）。改了 hidtl 的键表或上面的上限后：uv run python -c "from stick import macro; macro.write_web_tables()"，
    再 node web/tools/gen_macro_schema.mjs。"""
    asc = {ch: sh for ch, (_, sh) in hidtl.ASCII.items() if ch not in "\n\t "}
    return {
        "_": "生成文件，别手改：from stick import macro; macro.write_web_tables()（来源 host/stick/macro.py、hidtl.py）",
        "keys87": sorted(KEYS87),
        "mods": list(MODS),
        "plain": "".join(sorted(ch for ch, sh in asc.items() if not sh)),
        "shifted": "".join(sorted(ch for ch, sh in asc.items() if sh)),
        "buttons": list(BUTTONS),
        "media": list(MEDIA),
        "pad_buttons": list(PAD_BUTTONS),
        "kinds": {"keyboard": list(KB_KINDS), "gamepad": list(PAD_KINDS), "common": list(COMMON_KINDS)},
        "limits": {"steps": STEPS_MAX, "file": FILE_MAX, "depth": DEPTH_MAX, "repeat": REPEAT_MAX, "label": LABEL_MAX,
                   "name": NAME_MAX, "note": NOTE_MAX, "type": TEXT_MAX, "wait": WAIT_MAX, "move": MOVE_MAX,
                   "wheel": WHEEL_MAX, "click_n": CLICK_N_MAX},
        # 手柄宏（docs/pad-actions.md）：帧率、片段时长上限、一轮展开后的记录数上限等（来源 hidtl）
        "pad": {"fps": list(hidtl.PAD_FPS), "dur_ms": hidtl.PAD_DUR_MAX_MS, "wait_ms": hidtl.PAD_WAIT_MAX_MS,
                "lanes": hidtl.PAD_LANES_MAX, "seq": hidtl.PAD_SEQ_MAX, "pts": hidtl.PAD_PTS_MAX,
                "records": hidtl.PAD_RECORDS_MAX, "dirs": list(hidtl.PAD_DIRS)},
    }


def write_web_tables(path=None) -> None:
    from pathlib import Path
    p = Path(path) if path else Path(__file__).resolve().parents[2] / "web" / "spec" / "keys.json"
    p.write_text(json.dumps(web_tables(), ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")


REV_RE = re.compile(r'(?<!\\)"rev"\s*:\s*\d+')


def set_rev_text(text: str, rev: int) -> Optional[str]:
    """把本地文件文本里的 "rev": N 改成新值（只改这一处，不重排格式）；没有 rev 字段返回 None。
    步骤里不许有 rev 字段，字符串里的引号都转义过，所以没转义的 "rev" 只会是顶层的键。"""
    hits = REV_RE.findall(text)
    if len(hits) != 1:
        return None
    return REV_RE.sub(f'"rev": {rev}', text, count=1)


def with_rev(doc: dict, rev: int) -> dict:
    """doc 的副本，rev 改成新值；原来没有 rev 就插在 steps 前面。"""
    out: dict = {}
    for k, v in doc.items():
        if k == "steps" and "rev" not in doc:
            out["rev"] = rev
        out[k] = v
    out["rev"] = rev
    return out
