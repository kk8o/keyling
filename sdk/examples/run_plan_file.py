"""读一个 JSON 计划文件（docs/sdk.md 第 3 节）并执行——等于 `stick-sdk run`（同一个函数，与 MCP 的 run_plan 走同一条路）。

    uv run stick-sdk run examples/plans/notepad_hello.json --dry-run      # 推荐写法
    uv run python examples/run_plan_file.py examples/plans/notepad_hello.json --dry-run   # 只编译：规划时长、段与统计
    uv run python examples/run_plan_file.py examples/plans/notepad_hello.json             # 真的执行（会操作电脑）

不带 --dry-run 会真的操作插着设备的电脑：先把计划里 guard 要求的窗口（notepad_hello.json 是记事本）打开并留在前台。
参数同 `stick-sdk run`：--dry-run、--verify、--json、--device / --url / --key。
"""
import sys

from stick_sdk.cli import main

if __name__ == "__main__":
    sys.exit(main(["run", *sys.argv[1:]]))
