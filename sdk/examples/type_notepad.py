"""在记事本或 Notepad++ 里像人一样打一段字：点一下客户区中部取得焦点，再用 Human 风格打字。

会真的操作电脑：先打开记事本（或 Notepad++）、放在主显示器、留在前台，再 `uv run python examples/type_notepad.py`。
"""
from stick_sdk import Human, connect

TEXT = "Hello from esp-stick.\nThis line was typed by a USB device, one key at a time.\n"


def main():
    with connect() as dev:
        win = dev.screen.window(cls="Notepad") or dev.screen.window(cls="Notepad++")
        if win is None:
            raise SystemExit("没找到记事本（Notepad）或 Notepad++")
        with dev.plan(guard={**win.foreground(), **win.within()}) as p:
            p.click(win.client.center)
            p.type(TEXT, style=Human(wpm=60))
        r = p.result
    if not r["ok"]:
        raise SystemExit(f"没打完：{r}")
    print(f"打了 {len(TEXT)} 个字符：规划 {r['planned_ms'] / 1000:.1f} 秒，实际 {r['elapsed_ms'] / 1000:.1f} 秒，"
          f"{len(r['segments'])} 段，种子 {r.get('seed')}")


if __name__ == "__main__":
    main()
