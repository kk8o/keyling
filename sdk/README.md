# 键灵软件层 SDK（stick-sdk）

键灵 Keyling 的软件层 SDK：包名 `stick-sdk`、Python 包 `stick_sdk`、命令行 `stick-sdk`、MCP 服务 `stick-sdk`（代号 esp-stick-sdk）。

esp-stick 之上的软件层。esp-stick 只做最纯粹的硬件层：设备按时间线准时执行键鼠输入，优化目标是效率和速度。怎样才像人，全在这里。

| 层 | 仓库 | 管什么 |
|---|---|---|
| 硬件层 | 仓库根目录 | 固件、设备协议、时间线格式（`stick.hidtl`）与分批下发（`stick.ops.hid_play`）、解锁与急停 |
| 软件层 | `sdk/`（本目录） | 意图层（会话、计划、编译、执行：`stick_sdk`）、拟人模型（`stick_sdk.humanize`）、MCP 工具（`stick-sdk-mcp`）；手柄与设备上的宏的 Python 入口（`dev.pad`、`dev.macros`） |

依赖关系是单向的：本包引用硬件层的 Python 包 `stick`（`pyproject.toml` 里按路径引用 `../host`），硬件层不知道本包存在。

意图层设计：[`docs/sdk.md`](docs/sdk.md)；Python 接口参考：[`docs/api.md`](docs/api.md)（示例由 `tests/test_api_doc.py` 离线执行）。平台设计（草案，L2 及以上已划给应用、本项目不做）：`docs/platform.md`，IR 结构 `docs/ir-schema.json`。
两层同在一个仓库 keyling：硬件层在根目录，软件层在 `sdk/`。

## 用法

```powershell
cd sdk
uv sync
uv run pytest -q
```

## 命令行

`stick-sdk`（`uv run stick-sdk ...`）。设备参数 `-d/--device`、`--url`、`--key` 同硬件层 `stick`（写在子命令前后都行），
也认环境变量 `STICK_DEVICE` / `STICK_URL` / `STICK_KEY`。人看的输出是简短中文；`--json` 原样输出一行 JSON；失败退出码 1。

| 命令 | 做什么 | 碰设备 |
|---|---|---|
| `stick-sdk selftest [--no-pointer] [--json]` | 体检（见下） | 设备在本机时按 F13–F17、移动光标后放回 |
| `stick-sdk run PLAN.json [--dry-run] [--verify] [--json]` | 执行计划文件；`--verify` 用 Raw Input 核对，核对不一致也算失败（退出码 1），跳过不算 | 是（`--dry-run` 否） |
| `stick-sdk preview PLAN.json [--json]` | 只编译：段、记录数、规划时长、同步点估计、按住 / 键间隔 / 峰值速度统计、编译耗时 | 否 |
| `stick-sdk windows [--class C] [--process P] [--title T] [--match exact\|contains] [--limit N]` | 可见顶层窗口（Z 序从上到下，`*` 是前台；`--title` 默认 exact，同计划与 MCP） | 否 |
| `stick-sdk screen` | 显示器、绝对指针覆盖范围、前台窗口、光标 | 否 |
| `stick-sdk run PLAN.json --sim` | 在替身上执行：照本机显示器与窗口布局，输出终点光标、打出的文字、按键、点击 | 否 |
| `stick-sdk show PLAN.json [-o FILE] [--open]` | 计划可视化：桌面上的指针路径与标记、按键 / 鼠标键时间轴，写成自包含 HTML | 否 |
| `stick-sdk gain [--reset [KEY]]` | 相对指向的增益存档（按显示器布局与鼠标设置记，跨会话与 MCP 调用复用） | 否 |

```powershell
uv run stick-sdk screen
uv run stick-sdk windows --class Notepad
uv run stick-sdk preview examples/plans/notepad_hello.json
uv run stick-sdk run examples/plans/notepad_hello.json --verify
uv run stick-sdk selftest                  # 设备插在本机；--no-pointer 只按键
```

`selftest`（`stick_sdk.selftest.run(session=None, pointer=True, progress=None)`，返回 `{"ok","elapsed_ms","checks":[{"name","ok","value","detail","ms"}]}`；
`ok` 为 `true` 通过、`false` 失败、`null` 跳过，总的 `ok` = 没有失败项）：

| 检查 | 内容 |
|---|---|
| `compile_examples` | `examples/plans/*.json` 全部 `Plan.from_json` + 校验；`examples/pelican.py` 的几何编成计划 dry_run（替身屏幕，不需要画图），记录数、规划时长 |
| `human_repro` | 同种子编译两次 Human 计划（type + move）记录完全相同；换种子不同 |
| `screen` | 显示器、主屏、`abs_area`、前台窗口、光标能读到 |
| `verify_run` | 设备在本机：带 `verify` 执行 F13–F16（含 `shift+f15`）、Human 风格 F17、主屏两个绝对点、有副屏时副屏中心（闭环）、最后回到开始时的光标位置；判 `verify.ok` 为真、副屏闭环误差 ≤ 2 像素。不点击、不打字。连不上设备或不在本机时跳过 |
| `gain` | 有副屏时：会话增益模型在 `verify_run` 后有更新 |

F13–F17 一般没有程序响应，但前台程序若绑了这些键会被触发；体检时别让光标停在要紧的地方（移动后会放回原处，不点击）。

## 意图层（软件层 SDK 的主体）

设计见 [`docs/sdk.md`](docs/sdk.md)。只按屏幕坐标操作：Python 脚本与 Agent 共用同一份「计划」，SDK 编译成时间线一批下发；
会话自动解锁、执行中续期，结束（正常、出错、Ctrl+C）一定松开全部并上锁。坐标是屏幕物理像素，或 `frame` 里的单位坐标。

- **指向**：主屏上用绝对指针一次到位。副屏也能指（含拖到副屏）：设备插在本机（能读光标）时先绝对移到主屏上离目标最近的边缘，
  再相对移动、读光标闭环逼近（增益按每帧计数分档记忆，会话内越用越准，`stick_sdk/pointing.py`），每步一次往返，比主屏慢一些。
  设备不在本机且目标不在主屏才报 `no_pointing`；闭环在上限步数内没到报 `not_reached`。
  「设备在不在本机」由 `connect()` 自动判断（Windows 上查 Raw Input 设备列表里的 `VID_303A&PID_82F0`，`stick_sdk.device_local`），
  不在本机时坐标指的是设备那台电脑的主屏：只指主屏、`verify` 跳过，用了 `guard` 或窗口 `frame` 的计划报 `not_local`
  （它们查的是本机窗口，不是设备那台的；什么都不执行，`dry_run` 也报）；MCP 的 `screen` 结果与每次执行结果里的 `device_local` 也是它。
- **鼠标 + 修饰键**：`click` / `drag` / `scroll` 可带 `mods`（如 `["ctrl"]`）：先按下修饰键再做鼠标动作、最后松开（ctrl+点击多选、
  shift+点击连选、ctrl+滚轮缩放）；`click` 的 `count` 1–3（3 = 三击选中整行）；`media` 步骤发多媒体键（`volume_up`、`mute` 等）。
- **键**：默认只认标准 87 键（字母、数字、F1–F12、编辑区、方向键、修饰键、MENU），与常见无小键盘键盘一致；
  F13–F24、NUMLOCK 要计划带 `"keyset": "full"`（Python：`Plan(keyset="full")` / `dev.plan(keyset="full")`），只给体检与演练用。
- **巡检**：`guard` 开始前查一次，执行期间每 `checkpoint_ms`（默认 200，`0` = 只在开始前，否则 20–600000）在本机再查一次；
  不满足立即急停（约 20 ms 生效，已下发的段一起清掉）并报 `guard_failed`，带执行到第几段（`segment`，从 1 起）。
- **核对**：计划带 `"verify": true`（Python：`dev.plan(verify=True)`）时，执行期间用 Raw Input 只收本设备的输入，结束后与编译出的记录比对，
  结果多一个 `verify` 段：`keys` / `buttons`（按下 / 松开序列）、`pointer`（绝对坐标误差、相对位移总和）、`timing`（只报不判），
  `verify.ok` = 键、鼠标键、指针都对上（格式见 `docs/sdk.md` 第 8 节）。只在 Windows、设备插在本机时有效，
  否则是 `{"ok": null, "skipped": "原因"}`，不影响执行；`dry_run` 时不核对。

Python：

```python
from stick_sdk import connect, Human

with connect() as dev:                                    # 只配对了一台时不用参数
    paint = dev.screen.window(cls="MSPaintApp")
    canvas = paint.frame(units=(400, 300), fit="contain", margin=40)   # 客户区里的 400×300 单位坐标
    with dev.plan(guard=paint.foreground(), frame=canvas, checkpoint_ms=200) as p:   # 执行期间每 200 ms 巡检 guard
        p.drag([(95, 225), (185, 225), (160, 150)])
        p.click((200, 120), count=2)
        p.type("done", style=Human(wpm=60))              # 只这一步像人，其余精确快速
    r = p.result                                          # with 结束时已执行；失败抛 PlanFailed（check=False 时只看 r["ok"]）
    print(r["planned_ms"], r["elapsed_ms"], len(r["segments"]))
```

同一份计划的 JSON（`p.to_json()` / `Plan.from_json(d)` 双向无损），交给 MCP 的 `run_plan`：

```json
{"plan": 1,
 "guard": {"foreground": {"class": "MSPaintApp"}}, "checkpoint_ms": 200,
 "frame": {"window": {"class": "MSPaintApp"}, "area": "client", "units": [400, 300], "fit": "contain", "margin": 40},
 "steps": [{"do": "drag", "path": [[95, 225], [185, 225], [160, 150]]},
           {"do": "click", "at": [200, 120], "count": 2},
           {"do": "type", "text": "done", "style": {"kind": "human", "wpm": 60}}]}
```

计划文件：`examples/plans/notepad_hello.json` 是一份给 Agent 参考的完整计划（guard 记事本在前台、frame 用记事本客户区
100×100 单位坐标、点中心、Human 风格打一行字、`ctrl+end`、`verify: true`）。`examples/run_plan_file.py` 读计划文件、
经 `stick_sdk.run.run_plan` 执行并打印结果（与 MCP 的 `run_plan` 同一条路）。推荐直接用命令行 `stick-sdk run`（见下「命令行」），
`examples/run_plan_file.py` 只是它的薄包装，参数相同：

```powershell
uv run stick-sdk run examples/plans/notepad_hello.json --dry-run   # 只编译：规划时长、段与统计
uv run stick-sdk run examples/plans/notepad_hello.json             # 真的执行（先打开记事本放前台）
```

示例（会真的操作电脑）：`examples/pelican.py`（画图里画鹈鹕骑自行车，一条时间线）、`examples/type_notepad.py`（记事本 / Notepad++ 里像人打字）、
`examples/second_screen.py`（只移动不点击：光标依次到副屏中心与四角内侧，打印到达误差与 `syncs` / `pointing`）。

MCP（`stick-sdk-mcp`，`.mcp.json` 已注册硬件层 `stick` 与本包 `stick-sdk`）：

| 工具 | 说明 |
|---|---|
| `screen` | 只读：显示器、绝对指针覆盖范围、前台窗口、光标；按 `cls` / `process` / `title` 找窗口，返回 `rect` 与 `client` |
| `windows` | 只读：可见顶层窗口，Z 序从上到下，最多 `limit` 个（默认 30）；每项 `hwnd` `title` `class` `process` `rect` `client` `foreground` `display`（`primary` / `secondary` / `null`）；可按 `cls` / `process` / `title`（+`match`）过滤，返回 `total`、`truncated`（即 Python 的 `Screen.windows()`） |
| `run_plan` | 交一份计划（上面的 JSON），一次执行完；`checkpoint_ms` 是巡检间隔；`dry_run: true` 只编译（不连设备；先校验计划，坏计划直接报 `bad_plan`）；`verify: true` 结果带 `verify` 段。多步操作首选 |
| `move_to` `click_at` `drag_path` `type_text` `press_keys` `scroll` | 一步的计划，参数与步骤相同，可带 `style`、`verify`；`click_at` / `drag_path` / `scroll` 可带 `mods` |
| `stop` | 立即急停（清队列、松开、上锁；会暂停设备上应用的 HID）。与硬件层 stick-mcp 的 `stick_stop`（停 Lua 应用）不同 |

`run_plan` 的 `plan` 参数带计划的 JSON Schema（`docs/plan-schema.json`，展开引用后嵌进工具定义），Agent 写计划时有结构可查。
执行结束正常上锁（硬件层 `POST /v1/hid/lock`：不急停，不暂停设备上应用的 HID，宏播放器照常响应 BOOT）；执行中急停过
（`guard_failed`、`stop`）结果才带 `app_paused` 与 `resume`。

Agent 推荐流程（也写在 MCP 的 instructions 里）：

1. `screen` / `windows` 看清目标窗口（class、process、客户区、在哪块屏），以及设备是否在本机（`device_local`）。
2. 组一份计划：`guard` 写上 `foreground` 或 `within`，坐标用 `frame` 绑到目标窗口客户区的单位坐标。
3. 可先 `run_plan` 带 `"dry_run": true` 看规划时长 `planned_ms`，坏计划先报出来。
4. `run_plan` 执行，需要确认设备真的发出了这些输入时加 `"verify": true`。
5. 看结果里的 `cursor`（结束时光标）、`pointing`（副屏闭环明细）、`verify`（核对结论）。

失败时 `ok: false`，`error` 为 `bad_plan` `bad_text` `not_local` `guard_failed` `unreachable_point` `no_pointing` `not_reached` 或硬件层的码（`hid_stopped` 等）。
打字前确认目标电脑的输入法是英文：中文输入法在中文模式时会把英文字母吞进候选框。

原来的意图级接口 `stick_sdk.intents`（`hid_type` / `hid_point` 等）与 MCP 旧工具 `stick_sdk_type` / `_move` / `_point` / `_click` / `_drag`
已删除：打字用计划的 `type` 步骤（要像人就 `style=Human(...)`），按像素指向用 `move_to` / `click`（副屏自动闭环）。

## 手柄

设备的 USB 模式切到 `xinput` 后，整个设备只当一个 XInput 手柄（与 Xbox 360 手柄兼容），这时没有键盘鼠标，上面按屏幕坐标的计划用不了
（报 `wrong_usb_mode`，提示切回 `hid`）。手柄从会话的 `dev.pad` 发，动作的写法与硬件层 `stick pad-send`、MCP `stick_pad_send`、
手柄宏的步骤是同一套（仓库 `docs/pad-actions.md`）；`dev.pad` 只是硬件层 `stick.pad` 的薄封装，加上会话该管的解锁与收尾。

```python
from stick_sdk import connect

with connect() as dev:
    dev.usb("xinput")                                     # 切到手柄模式：设备重启，等它回来才返回；已经是就什么都不做
    dev.pad.press("a")                                    # 按一下 A
    dev.pad.send([{"stick": "left", "dir": "up", "dur": 300},          # 300 毫秒把左摇杆推到正上方
                  {"wait": 1000},
                  {"circle": "right", "turns": 2, "dur": 1500},        # 右摇杆转两圈
                  {"neutral": True}])                                  # 全部回中
    print(dev.pad.state())                                # 电脑现在读到的：按着的键、扳机、摇杆
    dev.usb("hid")                                        # 用完切回键盘鼠标
```

- `send(actions)` 发一串动作并等做完；`press` / `hold` / `release` / `stick` / `trigger` / `neutral` 各拼一个动作；
  `send(..., dry_run=True)` 只算不发（时长、每条通道在什么时刻做什么）；`send(..., replace=True)` 换掉设备上正在做的。
- 推住、按住会保持，但约 30 秒没有新动作设备会自己回中。要一直做下去，让这一串以 `"until"` 结束
  （如 `{"circle": "right", "period": 400, "dur": "until"}`）：会话在后台替它给租约续期，最长 `hold_max` 秒。
- `dev.pad.stop()` 回中并上锁；`with` 退出时也一样。急停仍是 `dev.stop()`。
- 会真的让插着的电脑收到手柄输入，前台的游戏会响应。

## 宏

设备上的宏播放器播的宏（宏 JSON 见仓库 `docs/web.md` 第 7 节）从会话的 `dev.macros` 管，是硬件层 `stick macro …` 的薄封装。
键盘宏只在 USB 模式 `hid` 下列出与运行，手柄宏（顶层 `"kind": "gamepad"`，步骤就是上面的手柄动作）只在 `xinput` 下。

```python
from stick_sdk import connect

jump = {"name": "连跳", "kind": "gamepad", "mode": "once",
        "steps": [{"btn": "a"}, {"wait": "10f"}, {"btn": "a"}, {"neutral": True}]}

with connect() as dev:
    print(dev.macros.check(jump))                         # 本机校验：错误列表，空 = 合法
    dev.macros.put(jump)                                  # 上传到设备
    print(dev.macros.plan(name="连跳")["trace"])           # 试走：每步会做什么，不按键
    dev.macros.select("连跳")                              # 设为当前宏：之后单击 BOOT 就运行
    dev.macros.run("连跳")                                 # 现在就试运行一遍（会真的发手柄输入）
```

另有 `list()`（默认只列和当前 USB 模式同种的）、`get(name)`、`stop()`、`delete(name)`。宏由设备自己播，不占会话的解锁租约，
会话退出不打断正在播的宏。全部签名见 [`docs/api.md`](docs/api.md) 第 14 节。

MCP 这边没有另加工具：`stick-sdk-mcp` 只有键盘鼠标的屏幕工具（要 USB 模式 `hid`）；手柄与宏给 Agent 用硬件层 `stick-mcp` 的
`stick_usb`、`stick_pad_send`、`stick_macro_*`。

## 模型

`stick_sdk/humanize.py`，纯函数，同一种子同一结果，参数是模块顶部的常量：

- 键盘：按键时长对数正态（中位约 90 ms），键间隔由 wpm 定，词边界、标点、换行后更长，偶尔思考停顿；大写用真的 Shift 先按后放；快打时键重叠；`typos` > 0 时偶尔打错再退格改正，最终文字不变。
- 鼠标：时长按 Fitts 定律，速度先快后慢（最小加加速度），略带弧度与微抖，远距离先过冲再修正；位移总和精确。
- 点击：按下 60–130 ms；双击间隔 70–180 ms。

产出的是硬件层的时间线（`stick.hidtl.Rec` 列表），设备按 `dt` 准时执行。2026-11-30 实测：160 帧拟人打字，帧间隔误差中位 0.8 ms，18 秒漂移 −2 ms；打进 Notepad++ 逐字一致（记录在 esp-stick 的 docs/m2-m4.md）。

## 来历

2026-11-30 在 esp-stick 里实现（提交 c5b91f5、a4129fe），同日按「硬件层只做执行，拟人归 SDK」拆到本仓库。
