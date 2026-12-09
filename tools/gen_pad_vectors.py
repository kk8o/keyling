"""生成手柄动作的对照样例（docs/pad-actions.md 第 11 节）。主机的 hidtl 是参考实现，样例由它算出：

  web/test/pad_vectors.json       动作 JSON（含 fps / deadzone / macro）→ 期望的时间线记录（十六进制），或 "error": true
  web/test/pad_eval_vectors.json  时间线记录（十六进制）+ 一串时刻（微秒）→ 各时刻电脑读到的状态

宏播放器（Lua）、网页预览（JS）的展开要和 pad_vectors 逐字节相同；引擎的求值（固件 C、JS）要和 pad_eval_vectors 逐点相同。

用法（仓库根目录）：uv run --project host python tools/gen_pad_vectors.py          重新生成
                    uv run --project host python tools/gen_pad_vectors.py --check  只核对，不一致退出码 1
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "host"))
from stick import hidtl  # noqa: E402

WALK = {"together": [
    [{"stick": "left", "dir": "up"}, {"wait": 4000}, {"stick": "left", "x": 0, "y": 0}],
    [{"circle": "right", "turns": 1, "dur": 4000, "r": 0.6}],
    [{"mash": "a", "hz": 2, "dur": 4000}]]}

# (名字, 动作, 选项)
CASES = [
    ("按一下（默认 4 帧）", [{"btn": "a"}], {}),
    ("按一下 30 帧", [{"btn": "A"}], {"fps": 30}),
    ("按住松开与等待", [{"btn_down": "lb"}, {"wait": 50}, {"btn_up": "lb"}], {}),
    ("帧不累积误差", [x for _ in range(6) for x in ({"btn_down": "a"}, {"wait": "1f"})] + [{"btn_up": "a"}], {}),
    ("小数帧", [{"btn": "b", "dur": "1.5f"}, {"wait": "0.5f"}, {"btn": "b"}], {}),
    ("连发", [{"mash": "x", "hz": 10, "dur": 300}], {}),
    ("连发一直做", [{"mash": "y", "dur": "until"}], {}),
    ("扳机一下到与过渡", [{"trigger": "rt", "value": 1}, {"trigger": "lt", "value": 0.5, "dur": 100, "ease": "smooth"}], {}),
    ("推住方向与坐标", [{"stick": "left", "dir": "up_right", "r": 0.7}, {"stick": "right", "x": -0.25, "y": 1}], {}),
    ("推住滑过去", [{"stick": "left", "dir": "left", "dur": "5f"}, {"stick": "left", "x": 0, "y": 0, "dur": 80, "ease": "smooth"}], {}),
    ("拨一下", [{"flick": "left", "dir": "down"}, {"flick": "right", "x": 0.5, "y": 0.5, "dur": 40}], {}),
    ("搓招 236 收招", [{"motion": "left", "seq": "236", "hit": "x"}], {}),
    ("搓招每格 1 帧带中", [{"motion": "left", "seq": "6523", "step": "1f", "r": 0.9}], {}),
    ("转圈", [{"circle": "right", "turns": 2, "dur": 1000, "r": 0.5}], {}),
    ("转圈逆时针从上", [{"circle": "left", "from": "up", "cw": False, "turns": 0.25, "dur": 200}], {}),
    ("转圈从角度", [{"circle": "left", "from": 30, "turns": 1, "dur": "60f"}], {}),
    ("转圈一直转", [{"circle": "right", "period": 800, "dur": "until"}], {}),
    ("摆动 8 字", [{"wave": "right", "period": 800, "dur": 800, "x": {"f": 1}, "y": {"f": 2}}], {}),
    ("摆动螺旋", [{"wave": "right", "period": 1000, "dur": 3000, "x": {"phase": 90}, "y": {}, "fade": [0, 1]}], {}),
    ("摆动只横摆偏中心", [{"wave": "left", "period": "30f", "dur": 1000, "x": {"c": 0.2, "a": 0.5, "f": -2, "phase": 45}}], {}),
    ("扳机呼吸", [{"wave": "rt", "period": 400, "dur": 1200, "c": 0.5, "a": 0.5, "fade": [1, 0.25]}], {}),
    ("轨迹", [{"path": "right", "pts": [[0, 0, 0], [300, 1, 0], [600, 0, 1], [650, -1, -1]]}], {}),
    ("扳机轨迹", [{"path": "lt", "pts": [[0, 0], [100, 1], [400, 0.25]]}], {}),
    ("回中", [{"btn_down": "a"}, {"stick": "left", "dir": "up"}, {"wait": 100}, {"neutral": True}], {}),
    ("名字不分大小写", [{"btn": "A"}, {"btn_down": "DPAD_LEFT"}, {"stick": "Right", "dir": "Up_Left"}, {"trigger": "RT", "value": 0.5},
                 {"flick": "LEFT", "dir": "DOWN"}, {"circle": "Left", "from": "UP", "turns": 1, "dur": 100},
                 {"wave": "LT", "period": 100, "dur": 100}, {"path": "Right", "pts": [[0, 0, 0], [10, 1, 1]]}], {}),
    ("同时三条轨", [WALK], {}),
    ("不等做完等于同时", [{"stick": "left", "dir": "up"}, {"circle": "right", "turns": 1, "dur": 4000, "r": 0.6, "async": True},
                  {"mash": "a", "hz": 2, "dur": 4000}, {"stick": "left", "x": 0, "y": 0}], {}),
    ("后台一直转接着做别的", [{"circle": "right", "period": 500, "dur": "until", "async": True}, {"btn": "a"}, {"wait": 200}, {"btn": "b"}], {}),
    ("同一刻按文档先后", [{"together": [[{"btn_down": "a"}], [{"stick": "left", "dir": "up"}], [{"trigger": "rt", "value": 1}]]}], {}),
    ("嵌套同时", [{"together": [[{"together": [[{"btn": "a"}], [{"btn": "b", "dur": 100}]]}, {"btn": "x"}], [{"wait": 30}, {"btn": "y"}]]}], {}),
    ("长等待补 NOP", [{"btn_down": "a"}, {"wait": 12000}, {"btn_up": "a"}], {}),
    ("等到被替换", [{"stick": "left", "dir": "up"}, {"wait": "until"}], {}),
    ("死区映射", [{"stick": "left", "dir": "right", "r": 0.5}, {"stick": "left", "x": 0, "y": 0, "dur": 100},
              {"circle": "right", "turns": 1, "dur": 500}, {"flick": "left", "dir": "up"},
              {"path": "left", "pts": [[0, 0, 0], [50, 0.3, 0.3]]}], {"deadzone": "xinput"}),
    ("宏：重复与 label", [{"repeat": 3, "steps": [{"flick": "left", "dir": "down", "label": "下一格"}, {"wait": "9f"}]}], {"macro": True}),
    ("宏：重复里同时", [{"repeat": 2, "steps": [{"together": [[{"btn": "a"}], [{"stick": "left", "dir": "up", "dur": 50}]]},
                                         {"neutral": True}]}], {"macro": True}),
    ("蓄力再出招", [{"stick": "left", "dir": "left"}, {"wait": 2000}, {"motion": "left", "seq": "6", "hit": "x"},
               {"wait": "20f"}, {"motion": "left", "seq": "236", "step": "2f", "hit": "x"}], {}),
]

# 必须拒绝的写法
BAD = [
    ("不是列表", "a", {}), ("不认识的键", [{"btn": "z"}], {}), ("两种写法", [{"btn": "a", "btn_up": "a"}], {}),
    ("旧字段 ms", [{"btn": "a", "ms": 60}], {}), ("扳机超范围", [{"trigger": "rt", "value": 2}], {}),
    ("方向二选一", [{"stick": "left", "dir": "up", "x": 0, "y": 1}], {}), ("方向认不出", [{"stick": "left", "dir": "upp"}], {}),
    ("缺 y", [{"stick": "left", "x": 0}], {}), ("r 不配 xy", [{"stick": "left", "x": 0, "y": 0, "r": 1}], {}),
    ("时长太长", [{"btn": "a", "dur": 70000}], {}), ("帧写错", [{"wait": "2x"}], {}), ("连发太快", [{"mash": "a", "hz": 40, "dur": 100}], {}),
    ("连发 30 帧太快", [{"mash": "a", "hz": 20, "dur": 100}], {"fps": 30}), ("连发缺时长", [{"mash": "a"}], {}),
    ("until 不在最后", [{"mash": "a", "dur": "until"}, {"btn": "b"}], {}), ("等到替换不在最后", [{"wait": "until"}, {"btn": "a"}], {}),
    ("一直转缺 period", [{"circle": "left", "dur": "until"}], {}), ("有时长却写 period", [{"circle": "left", "period": 100, "dur": 500}], {}),
    ("转太快", [{"circle": "left", "turns": 20, "dur": 20}], {}), ("搓招有 0", [{"motion": "left", "seq": "206"}], {}),
    ("搓招太长", [{"motion": "left", "seq": "2" * 17}], {}), ("搓招用 btn", [{"motion": "left", "seq": "236", "btn": "x"}], {}),
    ("摆动缺分量", [{"wave": "left", "period": 100, "dur": 100}], {}), ("扳机摆动写 x", [{"wave": "lt", "period": 100, "dur": 100, "x": {}}], {}),
    ("倍频太大", [{"wave": "left", "period": 100, "dur": 100, "x": {"f": 9}}], {}), ("fade 写错", [{"wave": "lt", "period": 100, "dur": 100, "fade": [2, 0]}], {}),
    ("轨迹不从 0", [{"path": "left", "pts": [[10, 0, 0], [20, 1, 1]]}], {}), ("轨迹不递增", [{"path": "left", "pts": [[0, 0, 0], [0, 1, 1]]}], {}),
    ("轨迹一个点", [{"path": "left", "pts": [[0, 0, 0]]}], {}), ("扳机轨迹写三项", [{"path": "lt", "pts": [[0, 0, 0], [10, 1, 1]]}], {}),
    ("同时一条轨", [{"together": [[{"btn": "a"}]]}], {}), ("同时五条轨", [{"together": [[{"btn": "a"}]] * 5}], {}),
    ("不花时间却 async", [{"btn_down": "a", "async": True}], {}), ("同时带 async", [{"together": [[{"btn": "a"}], [{"btn": "b"}]], "async": True}], {}),
    ("嵌套太深", [{"together": [[{"together": [[{"together": [[{"together": [[{"together": [[{"btn": "a"}], [{"btn": "b"}]]}], [{"btn": "x"}]]}],
                                                    [{"btn": "y"}]]}], [{"btn": "lb"}]]}], [{"btn": "rb"}]]}], {}),
    ("neutral 写 false", [{"neutral": False}], {}), ("fps 不对", [{"btn": "a"}], {"fps": 50}), ("deadzone 不对", [{"btn": "a"}], {"deadzone": "big"}),
    ("不是宏却 repeat", [{"repeat": 2, "steps": [{"btn": "a"}]}], {}), ("不是宏却 label", [{"btn": "a", "label": "x"}], {}),
    ("宏：repeat 空", [{"repeat": 2, "steps": []}], {"macro": True}), ("宏：repeat 里 until", [{"repeat": 2, "steps": [{"wait": "until"}]}], {"macro": True}),
]

# 引擎求值：(名字, 记录怎么来, 每隔几微秒取一点, 取到多久〔毫秒〕)
EVAL = [
    ("过渡匀速", hidtl.pad_ramp("left", (32767, -32768), 100), 7300, 130),
    ("过渡慢起慢停", hidtl.pad_ramp("right", (-20000, 9000), 333, smooth=True), 11100, 360),
    ("扳机过渡", hidtl.pad_ramp("rt", 255, 50) + hidtl.pad_ramp("lt", 77, 31, dt=10), 3100, 70),
    ("接管从当前值出发", hidtl.pad_ramp("left", (30000, 0), 200) + hidtl.pad_ramp("left", (0, -30000), 100, dt=77), 9700, 200),
    ("圆", lambda: hidtl.from_pad_actions([{"circle": "right", "turns": 1.5, "dur": 900, "r": 0.8}]), 13700, 950),
    ("8 字渐变", hidtl.pad_osc_stick("left", 800, 3200, x=(100, 30000, 1, 0), y=(-200, 20000, 2, 8192), fade=(0, 255)), 53300, 3300),
    ("负倍频偏中心", hidtl.pad_osc_stick("left", 250, 1000, x=(6000, 16000, -3, 1234), y=(0, 0, 0, 0)), 9100, 1050),
    ("夹到范围", hidtl.pad_osc_stick("right", 400, 400, x=(20000, 30000, 1, 0), y=(-20000, 30000, 1, 0)), 9900, 420),
    ("扳机呼吸夹住", lambda: hidtl.from_pad_actions([{"wave": "rt", "period": 400, "dur": 1200, "c": 0.5, "a": 0.9, "fade": [1, 0.25]}]), 17300, 1250),
    ("连发占空", hidtl.pad_osc_button("a", 100, 450, duty=64) + hidtl.pad_osc_button("b", 67, 300), 4900, 500),
    ("死区映射", lambda: hidtl.from_pad_actions([{"stick": "left", "dir": "up_right", "r": 0.3, "dur": 90},
                                             {"circle": "right", "turns": 1, "dur": 400, "r": 0.1}], deadzone="xinput"), 8300, 520),
    ("同一刻与不丢边", hidtl.pad_stick("left", 100, 200) + [hidtl.pad_down("a"), hidtl.pad_trigger("rt", 9),
                                                   hidtl.pad_down("x", dt=20), hidtl.pad_up("x")], 5000, 45),
    ("回中清片段", lambda: hidtl.from_pad_actions([{"circle": "right", "period": 300, "dur": "until", "async": True},
                                             {"mash": "a", "hz": 20, "dur": 200}, {"neutral": True}, {"wait": 60}]), 6100, 300),
    ("搓招", lambda: hidtl.from_pad_actions([{"motion": "left", "seq": "41236", "hit": "y"}]), 8300, 260),
]


def build() -> tuple[dict, dict]:
    cases = []
    for name, actions, opt in CASES:
        recs = hidtl.from_pad_actions(actions, **opt)
        plan = hidtl.pad_plan(actions, **opt)
        cases.append({"name": name, "actions": actions, **opt, "hex": hidtl.encode(recs).hex(), "ms": plan["ms"], "until": plan["until"]})
    for name, actions, opt in BAD:
        try:
            hidtl.from_pad_actions(actions, **opt)
        except ValueError as e:
            cases.append({"name": name, "actions": actions, **opt, "error": True, "message": str(e)})
        else:
            raise SystemExit(f"样例「{name}」本该被拒绝")
    evals = []
    for name, recs, step_us, until_ms in EVAL:
        recs = recs() if callable(recs) else recs
        sim = hidtl.PadSim()
        sim.feed(recs, 0)
        samples = []
        for t in range(0, until_ms * 1000 + 1, step_us):
            st = sim.state(t)
            samples.append([t, [st["buttons"], st["lt"], st["rt"], st["lx"], st["ly"], st["rx"], st["ry"]]])
        evals.append({"name": name, "hex": hidtl.encode(recs).hex(), "samples": samples})
    head = "由 tools/gen_pad_vectors.py 生成，勿手改（主机 hidtl 是参考实现）"
    return ({"_": head + "：动作 → 时间线记录（十六进制）；error 的必须拒绝（message 只供参考，不逐字比）", "cases": cases},
            {"_": head + "：记录 + 各时刻（微秒，依次读）→ [buttons, lt, rt, lx, ly, rx, ry]。每个时刻读一次算交出一份报告", "cases": evals})


def dump(obj: dict) -> str:
    lines = ['{', f' "_": {json.dumps(obj["_"], ensure_ascii=False)},', ' "cases": [']
    lines += [("  " + json.dumps(c, ensure_ascii=False, separators=(",", ":")) + ("," if i < len(obj["cases"]) - 1 else ""))
              for i, c in enumerate(obj["cases"])]
    return "\n".join(lines + [" ]", "}"]) + "\n"


def main() -> int:
    a, b = build()
    targets = {ROOT / "web/test/pad_vectors.json": dump(a), ROOT / "web/test/pad_eval_vectors.json": dump(b)}
    bad = 0
    for path, text in targets.items():
        if "--check" in sys.argv:
            if not path.exists() or path.read_text(encoding="utf-8") != text:
                print(f"不一致：{path.relative_to(ROOT)}（重新跑 uv run --project host python tools/gen_pad_vectors.py）")
                bad = 1
        else:
            path.write_text(text, encoding="utf-8", newline="\n")
            print(f"写了 {path.relative_to(ROOT)}（{len(text) // 1024} KB）")
    return bad


if __name__ == "__main__":
    sys.exit(main())
