"""生成手柄引擎的正弦表（docs/pad-actions.md 第 7.2、8.1 节）：四分之一波 1025 点，Q15。

设备（C）、主机参考实现（Python）、网页预览（JS）用同一张表，所以三处求值逐点相同；运行时都不调正弦函数。
表：T[j] = floor(32767 × sin(2π j / 4096) + 0.5)，j = 0…1024（T[1024] = 32767）。

用法（仓库根目录）：python tools/gen_pad_tables.py          写 components/stick_hid/hid_pad_sin.inc、host/stick/pad_sin.py、web/src/core/pad-sin.js
                    python tools/gen_pad_tables.py --check  只核对，不一致退出码 1
"""
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
N = 1024
TABLE = [int(math.floor(32767 * math.sin(2 * math.pi * j / 4096) + 0.5)) for j in range(N + 1)]


def c_text() -> str:
    rows = [", ".join(str(v) for v in TABLE[i:i + 16]) for i in range(0, N + 1, 16)]
    return ("// 由 tools/gen_pad_tables.py 生成，勿手改：四分之一波正弦表，Q15，1025 点\n"
            + ",\n".join(rows) + "\n")


def py_text() -> str:
    rows = ["    " + ", ".join(str(v) for v in TABLE[i:i + 16]) + "," for i in range(0, N + 1, 16)]
    return ('"""由 tools/gen_pad_tables.py 生成，勿手改：四分之一波正弦表，Q15，1025 点（设备 hid_pad_sin.inc 同一张）。"""\n'
            "SIN_Q = (\n" + "\n".join(rows) + "\n)\n")


def js_text() -> str:
    rows = ["  " + ", ".join(str(v) for v in TABLE[i:i + 16]) + "," for i in range(0, N + 1, 16)]
    nl = chr(10)
    return ("// 由 tools/gen_pad_tables.py 生成，勿手改：四分之一波正弦表，Q15，1025 点（设备 hid_pad_sin.inc 同一张）" + nl
            + "export const SIN_Q = [" + nl + nl.join(rows) + nl + "];" + nl)


def main() -> int:
    targets = {ROOT / "components/stick_hid/hid_pad_sin.inc": c_text(), ROOT / "host/stick/pad_sin.py": py_text(),
               ROOT / "web/src/core/pad-sin.js": js_text()}
    check = "--check" in sys.argv
    bad = 0
    for path, text in targets.items():
        if check:
            if not path.exists() or path.read_text(encoding="utf-8") != text:
                print(f"不一致：{path.relative_to(ROOT)}（重新跑 python tools/gen_pad_tables.py）")
                bad = 1
        else:
            path.write_text(text, encoding="utf-8", newline="\n")
            print(f"写了 {path.relative_to(ROOT)}")
    return bad


if __name__ == "__main__":
    sys.exit(main())
