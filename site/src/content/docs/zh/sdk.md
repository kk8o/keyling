---
title: 软件层 SDK
summary: stick-sdk 是什么、怎么装、怎么用：按屏幕坐标点击、拖动、打字，前台窗口检查，拟人风格，执行后核对。
group: integrate
order: 104
---

## 它管什么

键灵分两层。硬件层只做一件事：按时间线准时把按键和鼠标动作发给电脑。「点屏幕上的哪里」「目标窗口还在不在前台」「打字要不要像人」这些判断，都在软件层 SDK `stick-sdk` 里。

SDK 引用硬件层的 Python 包，硬件层不依赖 SDK，两层的分工见 [文档首页](/docs/)。只按键名发几个键、跑设备上的宏，用硬件层就够了；要按坐标操作电脑上的窗口，用 SDK。

SDK 只按坐标操作，不识别界面元素。「保存按钮在哪」由 Agent 或你自己先定成坐标，再交给 SDK。

设备切成手柄时，SDK 也给 Python 脚本提供发手柄动作、管理设备上的宏的入口，见 [手柄与宏](#手柄与宏)。

## 能做什么

- **一份计划，一批下发**：把移动、点击、拖动、打字、按键、滚轮写成一份计划，SDK 编译成时间线交给设备连续执行，步骤之间没有往返等待。
- **按屏幕坐标指向**：主屏上用绝对指针一次到位；副屏上先移到主屏边缘，再读光标闭环逼近。
- **坐标跟着窗口走**：坐标可以写成目标窗口客户区里的单位坐标，窗口挪了、大小变了，计划不用改。
- **前台窗口巡检**：计划声明前提，如「记事本必须在前台」。开始前检查，执行期间定时再查，不满足立即急停。
- **两种风格**：默认精确快速；可按整份计划或单个步骤指定拟人，包括按键时长、字符间隔、鼠标轨迹。
- **执行后核对**：在电脑端只收这台设备的原始输入，结束后与计划逐项比对。
- **会话收尾**：自动解锁、执行中续期；正常结束、出错、被中断，都松开全部键再上锁。正常结束是普通上锁，不影响设备上的宏播放器；只有执行中急停过，宏播放器才要长按 BOOT 约 1 秒恢复。

## 运行条件

| 条件 | 说明 |
|---|---|
| 系统 | Windows。读取显示器、窗口、光标目前只有 Windows 的实现 |
| 位置 | 运行在**插着设备的那台电脑**上：SDK 读的是本机的屏幕与窗口。SDK 会自动判断设备在不在本机（MCP 工具 `screen` 与执行结果里的 `device_local`）；不在本机时坐标指的是设备那台电脑的主屏，副屏闭环指向与执行后核对都用不了，带 `guard` 或窗口 `frame` 的计划报 `not_local`、不执行 |
| 设备 | 已配网，并且主机工具已经与它配对，见 [命令行 stick](/docs/cli)。按屏幕坐标操作要设备在键盘鼠标模式（USB 模式 `hid`，默认） |
| 环境 | 电脑提供运行环境与依赖：要有 uv，第一次安装时 uv 从网上取 Python 与第三方依赖。SDK 与主机工具的安装包由设备自己提供，要最新版从 GitHub Release 取；要改 SDK 或跑示例时从仓库运行，另需 Git |

> **注意** SDK 会真的移动光标、点击、打字。运行前确认前台窗口是对的；执行期间（设备已解锁、正在输出）按一下设备的 BOOT 键就会急停。空闲时单击 BOOT 不是急停，会交给设备上的应用（如宏播放器运行当前宏）。

## 安装

SDK 有两个安装途径，互为补充：默认从设备装，安装包随设备网页更新，和这台设备的固件对应；GitHub Release 发布最新版，设备还没更新时也能用上新的 SDK。

**从设备装（默认）。** 设备网页上同时有 SDK 与主机工具两个安装包，文件名见 `http://<设备地址>/llms.txt`。SDK 依赖主机工具，两个包要一起给（`--with`），不要只给 SDK 包，否则 uv 会去 PyPI 找同名的别人的包：

```powershell
$dev = "http://192.168.1.50"
$sdk = "$dev/sdk/stick_sdk-x.y.z-py3-none-any.whl"
$whl = "$dev/sdk/stick-x.y.z-py3-none-any.whl"
uvx --from $sdk --with $whl stick-sdk screen
```

**从 GitHub 装（最新版）。** 在 [GitHub Release](https://github.com/kk8o/keyling/releases/latest) 的附件里有同样两个安装包，同样要一起给：

```powershell
$ver = "0.1.3"   # 换成 Release 页上的最新版本号
$rel = "https://github.com/kk8o/keyling/releases/download/v$ver"
$sdk = "$rel/stick_sdk-$ver-py3-none-any.whl"
$whl = "$rel/stick-$ver-py3-none-any.whl"
uvx --from $sdk --with $whl stick-sdk screen
```

GitHub 上的版本可能比设备上的固件新：新版用到设备还没有的接口时会报 `unsupported`，先更新固件（[更新与恢复](/docs/update-recovery)）。

**从仓库运行（开发用）。** 要改 SDK、跑示例计划或测试时：

```powershell
git clone https://github.com/kk8o/keyling C:\Projects\keyling
cd C:\Projects\keyling\sdk
uv sync
```

还没配对的话先配对一次，设备屏幕弹出数字后单击 BOOT 允许：

```powershell
uv run --project ..\host stick pair --wifi
```

SDK 与命令行 `stick` 共用同一份配对记录。只配对过一台设备时，下面的命令都不用写设备参数。

## 第一次运行

仓库里有一份示例计划 `examples/plans/notepad_hello.json`：要求记事本在前台，点客户区中心，像人一样打一行字，再按 `Ctrl+End`。下面用它走一遍。

**1. 打开记事本，看清现场。** 这两条命令只读，不碰设备：

```powershell
notepad
uv run stick-sdk screen                    # 显示器、绝对指针覆盖范围、前台窗口、光标
uv run stick-sdk windows --class Notepad   # 找窗口：类名、进程、标题、客户区、在哪块屏
```

**2. 只编译。** 计划的坐标绑在记事本窗口上，所以这一步就要求记事本已经开着；窗口不在时报「找不到窗口 Notepad」。

```powershell
uv run stick-sdk preview examples/plans/notepad_hello.json
```

输出规划时长、段数、记录数与按键统计。

**3. 在替身上跑一遍。** 不碰设备，不动真光标，报告终点光标、打出的文字、按键与点击：

```powershell
Start-Sleep 3; uv run stick-sdk run examples/plans/notepad_hello.json --sim
```

**4. 真的执行。** 输入法切到英文：

```powershell
Start-Sleep 3; uv run stick-sdk run examples/plans/notepad_hello.json --verify
```

`--verify` 会在结束后报告设备实际发出的按键、鼠标键与指针是否和计划一致。

> **提示** 第 3、4 步前面的 `Start-Sleep 3` 是留给你切窗口的：这份计划要求记事本在前台，而敲回车的那一刻前台是终端。回车后 3 秒内点一下记事本；来不及就把秒数加大。前提不满足时命令直接报 `guard_failed`，不会执行。

## 计划

计划是一份 JSON，Python 脚本与 Agent 共用。上面那份示例的内容：

```json
{
  "plan": 1,
  "guard": {"foreground": {"class": "Notepad"}},
  "frame": {"window": {"class": "Notepad"}, "area": "client", "units": [100, 100], "fit": "stretch"},
  "verify": true,
  "steps": [
    {"do": "click", "at": [50, 50]},
    {"do": "type", "text": "Hello from esp-stick, typed like a person.\n", "style": {"kind": "human", "wpm": 60}},
    {"do": "key", "keys": "ctrl+end"}
  ]
}
```

全部字段、步骤与返回结果见 [计划格式](/docs/sdk-plan)，出错时的代码与处理见 [错误代码](/docs/sdk-plan#错误代码)。

## 几个要点

### 指向

| 目标在哪 | 怎么到 | 条件 |
|---|---|---|
| 主屏 | 绝对指针，一次到位 | 无 |
| 副屏 | 先绝对移到主屏上离目标最近的边缘，再相对移动、读光标闭环逼近 | 设备插在本机 |
| 不在任何显示器内 | 报 `unreachable_point` | |

副屏上每一步要读一次光标，比主屏慢一些。相对移动的增益按「显示器布局 + 鼠标设置」存档，越用越准，`stick-sdk gain` 可以查看与清除。设备不在本机且目标不在主屏时报 `no_pointing`。

坐标是屏幕物理像素，主屏左上角是 `(0, 0)`；计划带 `frame` 时是该区域里的单位坐标。

### 巡检

`guard` 在开始前检查一次，执行期间每 `checkpoint_ms` 毫秒再检查一次，默认 200。不满足时立即急停：设备清空队列、松开全部键、上锁，返回 `guard_failed` 并说明执行到了第几段（从 1 起）。巡检只读本机的窗口信息，不打断设备。

### 设备不在本机

`guard` 与窗口 `frame` 查的都是跑 SDK 的这台电脑上的窗口。设备插在另一台电脑上时，这里查到的前台与窗口位置和设备那台电脑无关：前台检查会在这里「通过」，按键却打进那台电脑的前台窗口。所以这时带 `guard` 或窗口 `frame` 的计划一律报 `not_local`，什么都不执行（`dry_run` 也一样）。

改法：把设备插到跑 SDK 的电脑上，或在设备插着的那台电脑上运行 SDK。不方便时，去掉 `guard` 与窗口 `frame`，只用设备那台电脑主屏上的物理像素坐标（`frame` 可以用 `rect` 形式），执行前自己确认那台电脑的前台窗口。

### 风格

| | 精确快速 `robot`（默认） | 拟人 `human` |
|---|---|---|
| 打字 | 每键按住 30 毫秒，等间隔 | 按住时长与键间隔按分布取值，词间停顿，Shift 先按后放 |
| 移动 | 直线等速 | 按距离定时长，先快后慢，略带弧度，远距离先过冲再修正 |
| 点击 | 按住 30 毫秒 | 按住 60–130 毫秒；双击间隔 70–180 毫秒 |
| 步骤之间 | 不停顿 | 停顿 150–600 毫秒，可设 |

拟人只改时间与轨迹，不改结果：终点坐标、打出的文字、按键配对与精确风格完全一致。给定同一个种子 `seed`，编译出的时间线也完全相同，便于回放与对比。

### 核对

计划带 `"verify": true` 时，SDK 在执行期间只收这台设备的原始输入，结束后比对：按键序列、鼠标键序列、绝对坐标与相对位移总和。时序误差只报告，不作为通过条件。核对只在 Windows、设备插在本机时有效，其它情况结果里写明跳过的原因，不影响执行。

### 键与文字

- `type` 只能打美式布局的 ASCII 字符，以及换行与制表符。中文等字符报 `bad_text`；要输入中文，由电脑端的输入法或剪贴板完成。
- `key` 默认只认标准 87 键。F13–F24 与 NumLock 要在计划里写 `"keyset": "full"`，只用于体检与演练。

## 命令行

设备参数 `-d`、`--url`、`--key` 的含义与 `stick` 相同，也认环境变量 `STICK_DEVICE`、`STICK_URL`、`STICK_KEY`。加 `--json` 输出一行 JSON；失败时退出码为 1。

| 命令 | 作用 | 碰设备 |
|---|---|---|
| `stick-sdk screen` | 显示器、绝对指针覆盖范围、前台窗口、光标 | 否 |
| `stick-sdk windows [--class C] [--process P] [--title T]` | 可见的顶层窗口，从上到下，`*` 是前台 | 否 |
| `stick-sdk preview PLAN.json` | 只编译：段、记录数、规划时长、统计 | 否 |
| `stick-sdk show PLAN.json [-o 文件] [--open]` | 把计划画成一个 HTML：桌面上的指针路径、按键时间轴 | 否 |
| `stick-sdk run PLAN.json --sim` | 在替身上执行，报告终点光标、打出的文字、点击 | 否 |
| `stick-sdk run PLAN.json [--dry-run] [--verify]` | 执行计划 | 是 |
| `stick-sdk selftest [--no-pointer]` | 体检：编译示例、拟人可复现、读屏幕、带核对实跑一份计划 | 设备在本机时是 |
| `stick-sdk gain [--reset]` | 查看或清除相对指向的增益存档 | 否 |

`selftest` 在设备插在本机时会按 F13–F17 并移动光标，结束后放回原处，不点击、不打字。

## 给 Agent 用

SDK 自带 MCP 服务 `stick-sdk-mcp`。注册给 Claude Code（`$dev`、`$sdk`、`$whl` 同上「安装」，从设备取或从 GitHub 取都行）：

```powershell
claude mcp add stick-sdk -e STICK_URL=$dev -- uvx --from $sdk --with $whl stick-sdk-mcp
```

设备上的 `llms.txt` 里有填好文件名的同一条命令。从仓库运行时，仓库根目录的 `.mcp.json` 已经注册了它，在仓库目录里打开支持 MCP 的 Agent 即可使用；手动配置：

```json
{"mcpServers": {"stick-sdk": {"command": "uv", "args": ["run", "--no-sync", "--project", "sdk", "stick-sdk-mcp"]}}}
```

`--no-sync` 让启动时不重新同步环境：MCP 服务开着时 uv 换不了它正在用的程序文件，会启动失败。第一次用之前先在 `sdk` 目录里 `uv sync` 一次。

| 工具 | 说明 |
|---|---|
| `screen` | 只读：显示器、绝对指针覆盖范围、前台窗口、光标；可按类名、进程、标题找窗口 |
| `windows` | 只读：可见的顶层窗口，带类名、进程、标题、客户区、在哪块屏 |
| `run_plan` | 交一份计划，一次执行完。多步操作首选 |
| `move_to`、`click_at`、`drag_path`、`type_text`、`press_keys`、`scroll` | 只有一步的计划，适合一两步的简单操作；`click_at`、`drag_path`、`scroll` 可带 `mods`（按住修饰键） |
| `stop` | 立即急停（与硬件层 `stick-mcp` 的 `stick_stop` 不同，后者是停设备上的 Lua 应用） |

推荐流程：

1. `screen` 或 `windows` 看清目标窗口。
2. 组一份计划：`guard` 写上前提，坐标用 `frame` 绑到目标窗口的客户区。
3. 先带 `"dry_run": true` 调一次 `run_plan`，只编译不执行，坏计划在这一步报出来。
4. 正式执行；需要确认设备真的发出了这些输入时加 `"verify": true`。
5. 看结果里的 `cursor`、`pointing`、`verify`；失败看 `error` 与 `step`。

多步操作交一份计划，比逐步调用单步工具快得多：计划编译成一条时间线连续执行，单步工具每一步都要往返一次。

Agent 自己的窗口通常就在前台，所以要操作的窗口多半不在前台。这时先交一份只点它一下的计划，`guard` 用 `within`：要求点落在目标窗口里，并且没被别的窗口挡住。点完它就到了前台，再执行带 `foreground` 的计划。

接入硬件层的 `stick-mcp` 见 [接入 AI Agent](/docs/agent)。两个服务可以同时用。

## 用 Python

```python
from stick_sdk import connect, Human

with connect() as dev:                                   # 只配对了一台时不用参数
    paint = dev.screen.window(cls="MSPaintApp")
    canvas = paint.frame(units=(400, 300), fit="contain", margin=40)   # 客户区里的 400×300 单位坐标
    with dev.plan(guard=paint.foreground(), frame=canvas) as p:
        p.drag([(95, 225), (185, 225), (160, 150)])
        p.click((200, 120), count=2)
        p.type("done", style=Human(wpm=60))              # 只这一步像人，其余精确快速
    r = p.result                                         # with 结束时已经执行
    print(r["planned_ms"], r["elapsed_ms"], r["cursor"])
```

- 编排器的方法与计划的步骤一一对应。`p.to_json()` 得到计划 JSON，`Plan.from_json(d)` 反过来，两边无损。
- `p.compile()` 只编译不执行。
- 执行失败（如前提不满足、被急停）时，`with dev.plan()` 抛 `PlanFailed`，完整结果在 `e.result`；想自己看 `p.result["ok"]` 就写 `dev.plan(check=False)`。
- `dev.stop()` 立即急停。

仓库里的示例都会真的操作电脑：

| 文件 | 内容 |
|---|---|
| `examples/type_notepad.py` | 在记事本里像人一样打字 |
| `examples/pelican.py` | 在画图里画一只骑自行车的鹈鹕，一条时间线 |
| `examples/second_screen.py` | 光标依次到副屏中心与四角，只移动不点击 |

完整的 Python 接口参考在 GitHub 上的 [sdk/docs/api.md](https://github.com/kk8o/keyling/blob/main/sdk/docs/api.md)。

## 手柄与宏

设备切到手柄模式（USB 模式 `xinput`）后，电脑认到的是一个 XInput 手柄（与 Xbox 360 手柄兼容），没有键盘鼠标。这时按屏幕坐标的计划用不了，会报 `wrong_usb_mode` 并写明怎么切回。手柄和设备上的宏，从会话的 `dev.pad` 与 `dev.macros` 用。两种模式的区别见 [USB 模式](/docs/hardware#usb-模式)。

### 手柄

```python
from stick_sdk import connect

with connect() as dev:
    dev.usb("xinput")                                    # 切到手柄模式：设备重启，等它回来才返回
    dev.pad.press("a")                                   # 按一下 A
    dev.pad.send([{"stick": "left", "dir": "up", "dur": 300},        # 用 300 毫秒把左摇杆推到正上方
                  {"wait": 1000},
                  {"circle": "right", "turns": 2, "dur": 1500},      # 右摇杆转两圈
                  {"neutral": True}])                                # 全部回中
    print(dev.pad.state())                               # 电脑现在收到的：按着的键、扳机、摇杆
    dev.usb("hid")                                       # 用完切回键盘鼠标
```

- 动作的写法与手柄宏的步骤、命令行的 `stick pad-send` 是同一套，见 [手柄宏](/docs/macros#手柄宏)。
- `send` 发一串动作，做完才返回；`press`、`hold`、`release`、`stick`、`trigger`、`neutral` 各发一个动作；`state()` 读电脑现在收到的手柄状态。`send(..., dry_run=True)` 只算不发。
- `dev.usb()` 不带参数只看当前模式；已经在要切的模式上时什么都不做，设备不重启。
- 会话自己解锁。退出 `with` 时手柄回中并上锁；`dev.pad.stop()` 随时回中并上锁；`dev.stop()` 是急停。
- 推住的摇杆、按住的键会一直保持，但约 30 秒没有新动作，设备会自己回中。要一直做下去，让这一串以 `"until"` 结束，如 `{"circle": "right", "period": 400, "dur": "until"}`：会话在后台给租约续期，最长 `hold_max` 秒，默认 60。

> **注意** 手柄动作会真的发给电脑，前台的游戏或程序会响应。运行前确认前台是对的。

### 宏

设备上的宏由宏播放器播放，格式见 [宏与积木编辑器](/docs/macros)。键盘宏只在键盘鼠标模式下列出与运行，手柄宏只在手柄模式下。

```python
from stick_sdk import connect

jump = {"name": "连跳", "kind": "gamepad", "mode": "once",
        "steps": [{"btn": "a"}, {"wait": "10f"}, {"btn": "a"}, {"neutral": True}]}

with connect() as dev:
    print(dev.macros.check(jump))                        # 在本机校验：错误列表，空表示合规
    dev.macros.put(jump)                                 # 上传到设备
    print(dev.macros.plan(name="连跳")["trace"])          # 试走：报每步会做什么，不按键
    dev.macros.select("连跳")                             # 设为当前宏：之后单击 BOOT 就运行
    dev.macros.run("连跳")                                # 现在就试运行一遍
```

- 另有 `list()`、`get(name)`、`stop()`、`delete(name)`。`list()` 默认只列与当前 USB 模式同种的宏。
- 改设备上已有的宏：先 `get` 取回，改完再 `put`。直接传一份同名的新宏会报 `conflict`，确定要覆盖就写 `force=True`。
- 宏由设备自己播放，不占会话的解锁。只管宏的会话退出时不上锁，不打断正在播的宏。

`stick-sdk-mcp` 没有手柄与宏的工具。Agent 用硬件层 `stick-mcp` 的 `stick_usb`、`stick_pad_send` 与 `stick_macro_*`，见 [手柄模式](/docs/agent#手柄模式)。

## 不碰设备的调试

| 工具 | 用途 |
|---|---|
| `stick-sdk preview` | 看规划时长与统计，检查计划格式 |
| `stick-sdk run --sim` | 整条执行链在替身上跑：假设备加替身桌面，照本机的显示器与窗口布局。报告终点光标、打出的文字、按键、点击 |
| `stick-sdk show` | 把计划画出来：指针走的路径、每个键按下到松开的时刻 |

写 Python 测试时用 `stick_sdk.sim.Sim`，接口与真会话相同。

## 边界

- 只支持 Windows 读取屏幕与窗口。
- 绝对指针只覆盖主屏；副屏靠闭环，设备插在本机时才能用。设备不在本机时只能操作主屏，也不能用 `guard` 与窗口 `frame`（报 `not_local`）。
- 不识别界面元素，不读屏幕内容，不做截图比对。
- 计划、命令行与 MCP 工具都按键盘鼠标发，要设备在键盘鼠标模式；手柄模式下只有 `dev.pad` 与手柄宏可用。
- 硬件层的限速与租约照常生效，见 [安全与边界](/docs/safety)。
