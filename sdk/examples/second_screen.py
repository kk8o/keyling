"""副屏指向：只移动、不点击。光标依次到副屏中心与四角内侧，打印每个点的到达误差与结果里的 syncs / pointing，最后回到主屏中心。

绝对指针只覆盖主显示器；副屏上 SDK 先绝对移到主屏边缘，再读本机光标相对闭环逼近（docs/sdk.md 第 5 节「指向策略」）。
所以设备要插在跑这个脚本的电脑上。会真的移动鼠标（不按键）：接好副屏后 `uv run python examples/second_screen.py`。
"""
import math

from stick_sdk import connect

INSET = 40     # 四角往里收的像素


def targets(rect):
    """副屏中心与四角内侧（左上、右上、右下、左下）。"""
    l, t, r, b = rect.left + INSET, rect.top + INSET, rect.right - 1 - INSET, rect.bottom - 1 - INSET
    return [("中心", rect.center), ("左上", (l, t)), ("右上", (r, t)), ("右下", (r, b)), ("左下", (l, b))]


def move(dev, at):
    """一个点一份计划：单独拿到这次的结果与到达误差。"""
    with dev.plan() as p:
        p.move_to(at)
    r = p.result
    cur = r.get("cursor") or list(dev.screen.cursor())
    return r, cur, math.hypot(cur[0] - at[0], cur[1] - at[1])


def main():
    with connect() as dev:
        second = [d for d in dev.screen.displays() if not d.primary]
        if not second:
            raise SystemExit("没找到副屏：只有一台显示器，这个示例没东西可测")
        disp = second[0]
        print(f"副屏 {disp.rect.to_json()}，主屏 {dev.screen.primary().rect.to_json()}")
        stopped = False
        for name, at in targets(disp.rect):
            r, cur, err = move(dev, at)
            if not r["ok"]:
                print(f"{name} {list(at)}：失败 {r.get('error')}：{r.get('message')}")
                if r.get("error") != "not_reached":     # 急停、没解锁、不能指向等：不再继续
                    stopped = True
                    break
                continue
            print(f"{name} {list(at)}：到达 {cur}，误差 {err:.1f} 像素，用时 {r['elapsed_ms']} ms，"
                  f"syncs={r.get('syncs')}，pointing={r.get('pointing')}")
        if not stopped:
            home = dev.screen.primary().rect.center
            r, cur, err = move(dev, home)
            print(f"回到主屏中心 {list(home)}：{'到达 ' + str(cur) if r['ok'] else '失败 ' + str(r.get('error'))}，"
                  f"误差 {err:.1f} 像素")


if __name__ == "__main__":
    main()
