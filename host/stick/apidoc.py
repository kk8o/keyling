"""docs/interfaces.md 里由 web/spec/openapi.json 生成的区块（接口表、动作写法、名字表）。

接口的方法、路径、鉴权、范围、说明与错误码只写在 openapi.json；interfaces.md 里对应的表夹在标记之间，由这里生成：

    <!-- 由 web/spec/openapi.json 生成，勿手改（ops device wifi） -->
    ...生成的内容...
    <!-- 生成结束 -->

括号里是选什么：
    ops <项>...   接口表。项是组的 x-id（整组）、路径（这条路径的全部方法，如 /v1/hid/arm）或「方法 路径」（如 GET /v1/ui）
    actions       POST /v1/hid 的动作写法（HidAction 的各种写法，示例取自那个接口的示例）
    names         名字表：键名、修饰名、鼠标键、多媒体名
标记外面的行为规则照旧手写。改了 openapi.json 后重新生成（tests/test_apidoc.py 查是否最新、是否每个接口都出现过）：

    uv run --project host python -m stick.apidoc           # 重写 docs/interfaces.md 的区块
    uv run --project host python -m stick.apidoc --check   # 只检查，过时就退出码 1
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Optional

from . import apispec

DOC_PATH = Path(__file__).resolve().parents[2] / "docs" / "interfaces.md"
BEGIN = "<!-- 由 web/spec/openapi.json 生成，勿手改"
END = "<!-- 生成结束 -->"
BLOCK_RE = re.compile(re.escape(BEGIN) + r"（(?P<sel>[^）]+)） -->\n(?P<body>.*?)" + re.escape(END), re.S)

RISK = {"keys": "会按键", "reboot": "会重启", "offline": "可能离线", "data": "改删数据"}
NAME_TABLES = ("KeyName87", "KeyNameExtended", "ModName", "MouseButton", "MediaName")


def _cell(s: str) -> str:
    """表格单元格：换行变空格，竖线转义。"""
    return re.sub(r"\s*\n\s*", " ", str(s)).replace("|", "\\|").strip()


def _sentence(s: str) -> str:
    s = (s or "").strip()
    return s if not s or s[-1] in "。；！？.!?" else s + "。"


def _deref(doc: dict, node):
    while isinstance(node, dict) and "$ref" in node:
        node = doc["components"]["schemas"][node["$ref"].rsplit("/", 1)[1]]
    return node


def select(doc: dict, tokens: list) -> list:
    """按选择项挑出接口：[(路径, 方法, 接口对象)]，按 openapi.json 里的顺序，不重复。"""
    ids = {t["name"]: t.get("x-id") for t in doc.get("tags", [])}
    want_tags, want_paths, want_ops = set(), set(), set()
    i = 0
    while i < len(tokens):
        t = tokens[i]
        if t.upper() in ("GET", "PUT", "POST", "DELETE", "PATCH") and i + 1 < len(tokens):
            want_ops.add((tokens[i + 1], t.lower()))
            i += 2
            continue
        (want_paths if t.startswith("/") else want_tags).add(t)
        i += 1
    unknown = want_tags - set(ids.values())
    if unknown:
        raise ValueError(f"没有这些组：{' '.join(sorted(unknown))}")
    out = []
    for p, m, op in apispec.operations(doc):
        tag = ids.get((op.get("tags") or [None])[0])
        if tag in want_tags or p in want_paths or (p, m) in want_ops:
            out.append((p, m, op))
    if not out:
        raise ValueError(f"选不出接口：{' '.join(tokens)}")
    return out


def _path_with_query(p: str, op: dict) -> str:
    q = [x.get("name") for x in op.get("parameters", []) if x.get("in") == "query" and x.get("name")]
    return p + ("?" + "&".join(f"{n}=.." for n in q) if q else "")


def ops_table(doc: dict, tokens: list) -> str:
    default_open = not doc.get("security")
    rows = ["| 方法 路径 | 鉴权 | 范围 | 说明 |", "|---|---|---|---|"]
    for p, m, op in select(doc, tokens):
        sec = op.get("security")
        open_ = (len(sec) == 0) if isinstance(sec, list) else default_open
        only = {"kernel": "只在内核", "prov": "只在配网期间"}.get(op.get("x-only"), "内核与恢复固件")
        text = _sentence(op.get("summary", ""))
        if op.get("description"):
            text += _sentence(op["description"])
        if op.get("x-risk") in RISK:
            text += f"风险：{RISK[op['x-risk']]}。"
        errs = op.get("x-errors") or {}
        if errs:
            text += "错误：" + "、".join(f"{e.get('status', '')} `{c}`".strip() for c, e in errs.items()) + "。"
        rows.append(f"| {m.upper()} {_cell(_path_with_query(p, op))} | {'开放' if open_ else 'HMAC'} | {only} | {_cell(text)} |")
    return "\n".join(rows) + "\n"


def _action_example(doc: dict, key: str):
    """POST /v1/hid 示例里第一个用到这种写法的动作。"""
    op = doc["paths"].get("/v1/hid", {}).get("post", {})
    for media in op.get("requestBody", {}).get("content", {}).values():
        for ex in media.get("examples", {}).values():
            for a in (ex.get("value") or {}).get("actions", []):
                if isinstance(a, dict) and key in a:
                    return a
    return None


def _limits(doc: dict, s: dict, top: bool = True) -> str:
    s = _deref(doc, s)
    out = []
    lo, hi = s.get("minimum"), s.get("maximum")
    if lo is not None and hi is not None:
        out.append(f"{'范围 ' if top else ''}{lo}–{hi}")
    if s.get("maxLength") is not None:
        out.append(f"长度 {s.get('minLength', 0)}–{s['maxLength']}")
    if s.get("type") == "array" and s.get("items"):
        inner = _limits(doc, s["items"], top=False)
        if inner:
            out.append(f"每项 {inner}")
    return "，".join(out)


def actions_table(doc: dict) -> str:
    act = doc["components"]["schemas"]["HidAction"]
    rows = ["| 写法 | 示例 | 说明 |", "|---|---|---|"]
    for alt in act.get("oneOf", []):
        alt = _deref(doc, alt)
        props = alt.get("properties", {})
        key = (alt.get("required") or list(props))[0]
        ex = _action_example(doc, key)
        if ex is None:
            ex = {key: "..."}
        lim = _limits(doc, props.get(key, {}))
        desc = _sentence(alt.get("description", "")) + (f"{lim}。" if lim else "")
        other = [k for k in props if k != key]
        if other:
            desc += "可带 " + "、".join(f"`{k}`" for k in other) + "。"
        rows.append(f"| {_cell(alt.get('title', key))} | `{_cell(json.dumps(ex, ensure_ascii=False, separators=(',', ':')))}` | {_cell(desc)} |")
    return "\n".join(rows) + "\n"


def names_list(doc: dict) -> str:
    s = doc["components"]["schemas"]
    lines = []
    for name in NAME_TABLES:
        if name not in s:
            continue
        d = s[name].get("description", "")
        head = re.split(r"[（(：:。，,]", d)[0].strip() or name
        ci = "，不分大小写" if s[name].get("x-case-insensitive") else ""
        lines.append(f"- {head}（`{name}`{ci}）：" + " ".join(f"`{v}`" for v in s[name].get("enum", [])))
    return "\n".join(lines) + "\n"


def render(doc: dict, selector: str) -> str:
    parts = selector.split()
    kind, rest = parts[0], parts[1:]
    if kind == "ops":
        return ops_table(doc, rest)
    if kind == "actions":
        return actions_table(doc)
    if kind == "names":
        return names_list(doc)
    raise ValueError(f"不认识的区块：{selector}")


def blocks(text: str) -> list:
    return [m.group("sel") for m in BLOCK_RE.finditer(text)]


def update(text: str, doc: dict) -> str:
    return BLOCK_RE.sub(lambda m: f"{BEGIN}（{m.group('sel')}） -->\n{render(doc, m.group('sel'))}{END}", text)


def covered(text: str, doc: dict) -> set:
    """interfaces.md 的接口表里出现过的 (路径, 方法)。"""
    out = set()
    for sel in blocks(text):
        parts = sel.split()
        if parts[0] == "ops":
            out |= {(p, m) for p, m, _ in select(doc, parts[1:])}
    return out


def main(argv: Optional[list] = None) -> None:
    argv = sys.argv[1:] if argv is None else argv
    text = DOC_PATH.read_text(encoding="utf-8")
    new = update(text, apispec.load())
    if argv == ["--check"]:
        if new != text:
            raise SystemExit("docs/interfaces.md 的生成区块过时了：uv run --project host python -m stick.apidoc")
        print("docs/interfaces.md 的生成区块是最新的")
    elif not argv:
        if new != text:
            DOC_PATH.write_text(new, encoding="utf-8", newline="\n")
        print(f"docs/interfaces.md：{len(blocks(text))} 个生成区块" + ("已更新" if new != text else "，没有变化"))
    else:
        raise SystemExit("用法：python -m stick.apidoc [--check]")


if __name__ == "__main__":
    main()
