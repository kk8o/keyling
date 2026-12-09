"""docs/api.md 的时效测试（docs/sdk.md 第 10.4 节）。

- 名单：下列模块的公开名字（有 __all__ 用 __all__，否则取模块里定义的、不以 _ 开头的类与函数）都要在 api.md 里
  以 `名字` 或标题出现；不写进参考的名字放 EXCLUDED，每项写明原因。
- 示例：api.md 里标成 ```python run 的代码块逐块 exec（各自独立的全局命名空间），必须不抛异常。
  用到 sim / viz / gainstore 而模块还没有时跳过该块。
"""
from __future__ import annotations

import importlib
import importlib.util
import inspect
import re
from pathlib import Path

import pytest

DOC = Path(__file__).resolve().parent.parent / "docs" / "api.md"

MODULES = ["stick_sdk", "stick_sdk.plan", "stick_sdk.run", "stick_sdk.screen", "stick_sdk.compile",
           "stick_sdk.pointing", "stick_sdk.humanize", "stick_sdk.sim", "stick_sdk.viz", "stick_sdk.gainstore",
           "stick_sdk.pad", "stick_sdk.macros"]
OPTIONAL = {"stick_sdk.sim", "stick_sdk.viz", "stick_sdk.gainstore"}   # 并行开发中：没有时跳过

# 不写进参考的公开名字："模块.名字" → 原因
EXCLUDED = {
    "stick_sdk.pointing.edge_point": "编译器闭环指向的内部步骤（主屏边缘出发点），调用方不直接用；行为见 sdk.md 第 5 节",
    "stick_sdk.pointing.rel_moves": "同上：Robot 相对移动的计数拆帧，只给编译器用",
    "stick_sdk.pointing.human_rel_moves": "同上：Human 相对移动的计数空间轨迹，只给编译器用",
    "stick_sdk.pointing.PointStep": "同上：next_step 的返回结构，只在编译器内部流转",
    "stick_sdk.pointing.next_step": "同上：闭环的下一步规划，只给编译器用",
    "stick_sdk.compile.step_one_based": "错误里 step 规整成从 1 起的内部工具（run、sim 共用）；对外只体现为「step 从 1 起」的约定",
}


def _doc() -> str:
    return DOC.read_text(encoding="utf-8")


def _public(mod) -> list[str]:
    names = getattr(mod, "__all__", None)
    if names is not None:
        return list(names)
    return sorted(n for n, o in vars(mod).items()
                  if not n.startswith("_") and (inspect.isclass(o) or inspect.isfunction(o))
                  and getattr(o, "__module__", None) == mod.__name__)


def _import(name: str):
    if name in OPTIONAL:
        return pytest.importorskip(name, reason=f"{name} 还没写完")
    return importlib.import_module(name)


def _mentioned(name: str, doc: str, headings: list[str]) -> bool:
    if f"`{name}`" in doc:
        return True
    pat = re.compile(rf"(?<![A-Za-z0-9_]){re.escape(name)}(?![A-Za-z0-9_])")
    return any(pat.search(h) for h in headings)


@pytest.mark.parametrize("modname", MODULES)
def test_public_names_documented(modname):
    mod = _import(modname)
    doc = _doc()
    headings = [ln for ln in doc.splitlines() if ln.startswith("#")]
    names = _public(mod)
    assert names, f"{modname} 没有公开名字"
    missing = [n for n in names
               if f"{modname}.{n}" not in EXCLUDED and not _mentioned(n, doc, headings)]
    assert not missing, f"{modname} 的这些名字没写进 docs/api.md：{missing}"


@pytest.mark.parametrize("key", sorted(EXCLUDED))
def test_excluded_names_still_exist(key):
    """排除名单不留过期项：名字没了就从 EXCLUDED 删掉。"""
    modname, name = key.rsplit(".", 1)
    mod = _import(modname)
    assert name in _public(mod), f"{key} 已不是公开名字，从 EXCLUDED 删掉"


# ---- 可执行示例 ----
_RUN_RE = re.compile(r"^```python run[ \t]*\n(.*?)^```[ \t]*$", re.S | re.M)


def _blocks() -> list[tuple[int, str]]:
    doc = _doc()
    return [(doc.count("\n", 0, m.start()) + 1, m.group(1)) for m in _RUN_RE.finditer(doc)]


BLOCKS = _blocks()


def test_has_run_blocks():
    assert len(BLOCKS) >= 10


def _needs(code: str) -> list[str]:
    out = []
    for m in ("sim", "viz", "gainstore"):
        if re.search(rf"stick_sdk\.{m}\b|from stick_sdk import [^\n]*\b{m}\b", code):
            out.append(f"stick_sdk.{m}")
    return out


@pytest.mark.parametrize("line,code", BLOCKS, ids=[f"L{ln}" for ln, _ in BLOCKS])
def test_run_block(line, code):
    for name in _needs(code):
        if importlib.util.find_spec(name) is None:
            pytest.skip(f"{name} 还没写完")
        pytest.importorskip(name, reason=f"{name} 还没写完")
    # 前面垫空行，出错时回溯里的行号就是 api.md 的行号
    exec(compile("\n" * line + code, "docs/api.md", "exec"), {"__name__": "__api_doc__"})
