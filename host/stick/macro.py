"""宏 JSON v1（docs/web.md 第 7 节、web/spec/macro.schema.json）：校验、展开步数、名字规则。纯函数，命令行、MCP、假设备共用。

按键写法同 esp-stick-sdk 计划 JSON 的 parse_key（"ctrl+shift+s"：最后一段是键名，前面是修饰名，不分大小写；
单个可打印符号按美式布局映射，要 Shift 的自动加；"+" 本身写 "+" 或 "ctrl++"），键名只认标准 87 键（hidtl.KEYS_87）。
"""
from __future__ import annotations

import json
import re
from typing import Any, Optional

from . import hidtl

VERSION = 1
STEPS_MAX = 500            # 展开前的步骤对象总数（含 repeat 本身与里面的步骤）
FILE_MAX = 16 * 1024       # 文件上限（按上传的紧凑 JSON 算）
DEPTH_MAX = 4              # repeat 最多嵌套几层
REPEAT_MIN, REPEAT_MAX = 1, 1000
LABEL_MAX = 24             # label 字节数（UTF-8）
NAME_MAX = 48              # 宏名字节数（UTF-8）；文件名 = 宏名 + ".json"
NOTE_MAX = 1000
TYPE_MAX = 1000            # 一个 type 步骤的字符数（播放器按 16 字符一批入队）
WAIT_MAX = 600_000         # 一次等待最多 10 分钟
MOVE_MAX = hidtl.MOVE_MAX  # 相对移动各 ±2000（同 hid.move）
WHEEL_MAX = hidtl.WHEEL_MAX
CLICK_N_MAX = 10
MODES = ("once", "loop")
AUTHORS = ("blocks", "agent", "hand")
BUTTONS = tuple(hidtl.BUTTONS)
TOP_KEYS = ("v", "name", "mode", "author", "rev", "note", "steps")
KINDS = ("key", "down", "up", "type", "wait", "move", "moveto", "click", "press", "release", "scroll", "repeat")
# 步骤里除了类型键还允许的字段
EXTRA = {"click": {"n"}, "repeat": {"steps"}}

# 存放位置：设备存储区（/v1/fs 路径）与 TF 卡（/v1/sd 路径）；Lua 里是 fs.* 与 sd.* 的应用目录
APP_ID = "macro"
FS_DIR = f"/data/{APP_ID}"
SD_DIR = f"/stick/data/{APP_ID}"
CURRENT_FILE = "_current.json"   # 当前宏 {"where","name"}，播放器写、给主机与网页读（列宏时忽略 _ 与 . 开头的文件）
KV_FILE = "kv.json"              # 播放器的 kv；它的 "cur" 是当前宏的备份（_current.json 读不到时用）
WHERES = ("fs", "sd")
_NAME_BAD = set('/\\:*?"<>|')


def _b(s: str) -> int:
    return len(s.encode("utf-8"))


def _int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


# ---- 按键 ----
def parse_key(combo: str) -> tuple[int, int]:
    """一个组合 → (修饰位, 用途码)，坏了抛 ValueError（中文原因）。规则同 SDK plan.parse_key（keyset 87）。"""
    if not isinstance(combo, str) or not combo.strip():
        raise ValueError(f"按键要是非空字符串，不是 {combo!r}")
    if combo == "+" or combo.endswith("++"):
        head = combo[:-1]
        heads = head[:-1].split("+") if head else []
        main = "+"
    else:
        parts = combo.split("+")
        heads, main = parts[:-1], parts[-1]
    mods = 0
    for p in heads:
        n = p.strip().lower()
        if n not in hidtl.MODS:
            raise ValueError(f"未知修饰名 {p.strip() or '（空）'}（可用 {' '.join(hidtl.MODS)}）")
        mods |= hidtl.MODS[n]
    m = main if main == "+" else main.strip()
    if not m:
        raise ValueError(f"{combo!r} 缺键名")
    if m.upper() in hidtl.KEYS:
        code = hidtl.KEYS[m.upper()]
        if code not in hidtl.KEYS_87:
            raise ValueError(f"未知键名 {m.upper()}（只认标准 87 键）")
        return mods, code
    if len(m) == 1 and m in hidtl.ASCII and m not in "\n\t ":
        code, shift = hidtl.ASCII[m]
        return mods | (hidtl.MODS["shift"] if shift else 0), code
    hint = f"（单按修饰键写 l{m.lower()}）" if m.lower() in hidtl.MODS else ""
    raise ValueError(f"未知键名 {m}{hint}")


def parse_single(name: str) -> int:
    """down / up 的一个键 → 用途码：87 键名、修饰名（ctrl → LCTRL，rshift → RSHIFT…）或不用 Shift 的单个符号。"""
    if not isinstance(name, str) or not name.strip():
        raise ValueError(f"按键要是非空字符串，不是 {name!r}")
    n = name.strip().lower()
    if n in hidtl.MODS:
        side = "R" if n.startswith("r") else "L"
        return hidtl.KEYS[side + n.lstrip("r").upper()]
    if "+" in name.strip() and name.strip() != "+":
        raise ValueError(f"按住 / 松开只写一个键，不写组合：{name!r}")
    mods, code = parse_key(name)
    if mods:
        raise ValueError(f"{name!r} 要配 Shift，按住 / 松开只写一个键（写 shift 与对应的键两步）")
    return code


# ---- 名字 ----
def check_name(name) -> Optional[str]:
    """宏名（= 文件名去掉 .json）：1–48 字节，不以 . 或 _ 开头，不含 / \\ : * ? " < > | 与控制字符，不能叫 kv。"""
    if not isinstance(name, str) or not name:
        return "宏名要是非空字符串"
    if _b(name) > NAME_MAX:
        return f"宏名最长 {NAME_MAX} 字节（UTF-8），现在 {_b(name)}"
    if name.startswith((".", "_")) or name != name.strip():
        return "宏名不能以 . 或 _ 开头（留给播放器自己的文件），也不能以空白开头或结尾"
    bad = [ch for ch in name if ch in _NAME_BAD or ord(ch) < 0x20 or ord(ch) == 0x7F]
    if bad:
        return f"宏名不能含 {bad[0]!r}"
    if name.lower() == "kv":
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
def _step_errors(s, path: str, depth: int, errs: list[str], counter: list[int]) -> None:
    counter[0] += 1
    if not isinstance(s, dict):
        errs.append(f"{path}：步骤要是对象")
        return
    kinds = [k for k in KINDS if k in s]
    if not kinds:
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
    try:
        if k == "key":
            parse_key(v)
        elif k in ("down", "up"):
            parse_single(v)
    except ValueError as e:
        errs.append(f"{path}：{e}")
        return
    if k == "type":
        if not isinstance(v, str) or not v:
            errs.append(f"{path}：type 要是非空字符串")
        elif len(v) > TYPE_MAX:
            errs.append(f"{path}：type 最长 {TYPE_MAX} 个字符")
        else:
            bad = [ch for ch in v if not (" " <= ch <= "~" or ch in "\n\t")]
            if bad:
                errs.append(f"{path}：type 只限 ASCII 可打字符（与 \\n \\t），{bad[0]!r} 打不出（键盘设备打不了中文）")
    elif k == "wait":
        if _int(v):
            if not 0 <= v <= WAIT_MAX:
                errs.append(f"{path}：wait 要在 0–{WAIT_MAX} 毫秒")
        elif isinstance(v, list) and len(v) == 2 and all(_int(x) for x in v):
            if not 0 <= v[0] <= v[1] <= WAIT_MAX:
                errs.append(f"{path}：wait 区间要 0 ≤ 最小 ≤ 最大 ≤ {WAIT_MAX}")
        else:
            errs.append(f"{path}：wait 要是整数毫秒或 [最小, 最大]")
    elif k == "move":
        if not (isinstance(v, list) and len(v) == 2 and all(_int(x) and abs(x) <= MOVE_MAX for x in v)):
            errs.append(f"{path}：move 要是 [dx, dy]，各在 ±{MOVE_MAX} 以内的整数")
    elif k == "moveto":
        if not (isinstance(v, list) and len(v) == 2 and all(_num(x) and 0 <= x <= 100 for x in v)):
            errs.append(f"{path}：moveto 要是 [x, y]，主屏百分比 0–100")
    elif k == "click":
        if v not in BUTTONS:
            errs.append(f"{path}：click 只认 {' '.join(BUTTONS)}")
        if "n" in s and not (_int(s["n"]) and 1 <= s["n"] <= CLICK_N_MAX):
            errs.append(f"{path}.n：要是 1–{CLICK_N_MAX} 的整数")
    elif k in ("press", "release"):
        if v not in BUTTONS:
            errs.append(f"{path}：{k} 只认 {' '.join(BUTTONS)}")
    elif k == "scroll":
        if not (_int(v) and v != 0 and abs(v) <= WHEEL_MAX):
            errs.append(f"{path}：scroll 要是 ±{WHEEL_MAX} 以内、不为 0 的整数（向上为正）")
    elif k == "repeat":
        if not (_int(v) and REPEAT_MIN <= v <= REPEAT_MAX):
            errs.append(f"{path}：repeat 要是 {REPEAT_MIN}–{REPEAT_MAX} 的整数")
        if depth + 1 > DEPTH_MAX:
            errs.append(f"{path}：repeat 最多嵌套 {DEPTH_MAX} 层")
            return
        sub = s.get("steps")
        if not isinstance(sub, list) or not sub:
            errs.append(f"{path}.steps：repeat 要带非空的 steps 数组")
            return
        for i, x in enumerate(sub):
            _step_errors(x, f"{path}.steps[{i}]", depth + 1, errs, counter)


def compact(doc) -> bytes:
    """上传到设备的样子：紧凑 JSON，UTF-8，中文不转义。"""
    return json.dumps(doc, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def validate(doc: Any) -> list[str]:
    """返回中文错误列表（空 = 合法），每条带位置，如「steps[3].steps[0]：未知键名 F25」。"""
    if not isinstance(doc, dict):
        return ["宏要是 JSON 对象"]
    errs: list[str] = []
    extra = set(doc) - set(TOP_KEYS)
    if extra:
        errs.append(f"多余字段 {', '.join(sorted(extra))}（只认 {' '.join(TOP_KEYS)}）")
    if doc.get("v") != VERSION or isinstance(doc.get("v"), bool):
        errs.append(f"v：要是 {VERSION}")
    if "name" in doc:
        why = check_name(doc["name"])
        if why:
            errs.append(f"name：{why}")
    if doc.get("mode", "once") not in MODES:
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
        for i, s in enumerate(steps):
            _step_errors(s, f"steps[{i}]", 0, errs, counter)
        if counter[0] > STEPS_MAX:
            errs.append(f"steps：展开前共 {counter[0]} 步，最多 {STEPS_MAX}")
    size = len(compact(doc))
    if size > FILE_MAX:
        errs.append(f"文件 {size} 字节，最多 {FILE_MAX}（16 KB）")
    return errs


def count_steps(doc: dict) -> int:
    """展开前的步骤对象总数（含 repeat 本身）。"""
    def n(steps) -> int:
        return sum(1 + (n(s.get("steps") or []) if isinstance(s, dict) and "repeat" in s else 0) for s in steps)
    return n(doc.get("steps") or [])


def expand_count(doc: dict) -> int:
    """展开 repeat 后实际执行的步数（repeat 本身不算）；一轮的步数，loop 每轮都是这么多。"""
    def n(steps) -> int:
        total = 0
        for s in steps:
            if isinstance(s, dict) and "repeat" in s:
                total += int(s["repeat"]) * n(s.get("steps") or [])
            else:
                total += 1
        return total
    return n(doc.get("steps") or [])


def summary(doc: dict) -> dict:
    """列表里显示的摘要：mode、author、rev、步数、展开后步数。"""
    return {"mode": doc.get("mode", "once"), "author": doc.get("author"), "rev": doc.get("rev"),
            "steps": count_steps(doc), "expanded": expand_count(doc), "note": doc.get("note") or ""}


def web_tables() -> dict:
    """网页积木编辑器的校验用表（web/spec/keys.json；tests/test_macro_web.py 核对两边一致）。
    改了 hidtl 的键表或上面的上限后：uv run python -c "from stick import macro; macro.write_web_tables()"。"""
    asc = {ch: sh for ch, (_, sh) in hidtl.ASCII.items() if ch not in "\n\t "}
    return {
        "_": "生成文件，别手改：from stick import macro; macro.write_web_tables()（来源 host/stick/macro.py、hidtl.py）",
        "keys87": sorted(n for n, c in hidtl.KEYS.items() if c in hidtl.KEYS_87),
        "mods": list(hidtl.MODS),
        "plain": "".join(sorted(ch for ch, sh in asc.items() if not sh)),
        "shifted": "".join(sorted(ch for ch, sh in asc.items() if sh)),
        "buttons": list(BUTTONS),
        "limits": {"steps": STEPS_MAX, "file": FILE_MAX, "depth": DEPTH_MAX, "repeat": REPEAT_MAX, "label": LABEL_MAX,
                   "name": NAME_MAX, "note": NOTE_MAX, "type": TYPE_MAX, "wait": WAIT_MAX, "move": MOVE_MAX,
                   "wheel": WHEEL_MAX, "click_n": CLICK_N_MAX},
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
