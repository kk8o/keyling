"""只编译检查一个 C 文件（-fsyntax-only），不动 build 目录，几个人同时改不同文件时各自用。

借上次完整构建留下的 compile_commands.json（firmware/<项目>/build），所以新加的 .c 文件要先完整构建一次才查得到；
查新文件时借同组件里任一文件的命令。警告照样打印，-Werror 的项目里警告也算失败。
只查语法与前端警告：-Wformat-truncation 这类要优化器分析的警告查不出来，合并后必须完整构建一次。

用法（仓库根目录）：python tools/cc_check.py components/stick_ui/src/ui_pages.c [--project kernel|rescue]
"""
import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="+")
    ap.add_argument("--project", default="kernel")
    a = ap.parse_args()
    db = ROOT / "firmware" / a.project / "build" / "compile_commands.json"
    if not db.exists():
        print(f"没有 {db}：先完整构建一次", file=sys.stderr)
        return 2
    entries = json.loads(db.read_text(encoding="utf-8"))
    norm = lambda p: str(Path(p).resolve()).lower()  # noqa: E731
    by_file = {norm(e["file"]): e for e in entries}
    rc = 0
    for f in a.files:
        path = (ROOT / f).resolve()
        e = by_file.get(norm(path))
        cmd = None
        if e:
            cmd = e["command"]
        else:  # 新文件：借同目录的
            for k, v in by_file.items():
                if Path(k).parent == Path(norm(path)).parent:
                    cmd = v["command"].replace(v["file"], str(path).replace("\\", "/"))
                    break
        if not cmd:
            print(f"{f}：编译数据库里没有它，也没有同目录文件", file=sys.stderr)
            rc = 2
            continue
        cmd = re.sub(r"\s-o\s+\S+", " ", cmd)
        cmd = re.sub(r"\s-c\s+\S+", " ", cmd) + f' -fsyntax-only -fdiagnostics-color=never -c "{path}"'
        r = subprocess.run(cmd, shell=True, cwd=e["directory"] if e else str(db.parent), capture_output=True, text=True,
                           encoding="utf-8", errors="replace")
        out = (r.stdout + r.stderr).strip()
        print(f"{f}：{'通过' if r.returncode == 0 else '失败'}")
        if out:
            print(out)
        rc = rc or r.returncode
    return rc


if __name__ == "__main__":
    sys.exit(main())
