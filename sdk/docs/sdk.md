# 意图层（stick_sdk）设计

状态：定稿 v1（2026-11-30），已实现（`sdk/stick_sdk`，用法见 `sdk/README.md`）。本文定义硬件层（esp-stick 的 Python 包 `stick`）之上的意图层：Python 脚本与 Agent（MCP）共用同一套「计划」，由 SDK 编译成时间线交给设备执行。`docs/platform.md` 的 L2（定位器、感知、IR、技能）建在本层之上，其 stick 驱动就是本层。

## 0. 已定

- Python 脚本与 Agent 两者并重：**同一个计划，两种写法**。Python 用编排器写，Agent 交 JSON；`Plan.to_json()` / `Plan.from_json()` 双向无损，执行走同一条路。
- 默认风格是精确快速（`Robot`），需要时按计划或按步指定像人（`Human`）。
- 会话与 `run_plan` 自动解锁、执行期间续期，结束（正常、出错、中断）一定先松开全部再上锁。硬件层函数仍不替用户解锁。
- 先做本层，再做 platform.md 的 L2。

## 1. 为什么要这一层（2026-11-30 实测）

| 现象 | 本层的对策 |
|---|---|
| 相对移动画鹈鹕：189 次 MCP 调用、54 秒；绝对指针一条时间线：3 次调用、9 秒 | 计划先编译成时间线，尽量一批下发 |
| 绝对指针只映射到主屏（主显示器）；相对移动受 Windows 加速影响，要读光标闭环 | 指向策略自动选择，调用方只给屏幕坐标 |
| 每个脚本手写解锁、续期、`finally` 上锁、松开 | 会话负责 |
| 每个脚本手写前台检查、点在画布内检查、像素换算、路径加密 | 前提检查、区域换算、路径工具内置 |

## 2. 分层

```
应用 / Agent（MCP）
  └ 意图层 stick_sdk     会话 · 计划 · 编译（指向策略、风格）· 执行（分段、同步点、巡检、流水线）· 屏幕与区域
      └ 硬件层 stick     client · ops.hid_play / hid_wait · hidtl（时间线、租约、held、batch）
          └ 固件          按时间线准时执行、松开、急停
```

本层只按坐标操作，不认识界面元素。「点保存按钮」由 L2 先定位成坐标，再交给本层。

## 3. 计划（JSON，两种写法共用）

```json
{
  "plan": 1,
  "style": {"kind": "robot"},
  "guard": {"foreground": {"class": "MSPaintApp"}},
  "frame": {"window": {"class": "MSPaintApp"}, "area": "client", "units": [400, 300], "fit": "contain"},
  "steps": [
    {"do": "move_to", "at": [95, 225]},
    {"do": "drag", "path": [[95, 225], [185, 225], [160, 150]], "speed": 750},
    {"do": "click", "at": [200, 120], "button": "left", "count": 2},
    {"do": "click", "at": [240, 120], "mods": ["ctrl"]},
    {"do": "type", "text": "hello", "style": {"kind": "human", "wpm": 60, "seed": 1}},
    {"do": "key", "keys": "ctrl+s"},
    {"do": "scroll", "dy": -3, "at": [300, 200]},
    {"do": "media", "name": "volume_up"},
    {"do": "wait", "ms": 200},
    {"do": "timeline", "file": "x.bin"}
  ]
}
```

| 字段 | 说明 |
|---|---|
| `plan` | 格式版本，当前 1 |
| `dry_run` | 可选，`true` 只编译不执行，返回段、规划时长与统计（5a） |
| `verify` | 可选，`true` 时用 Raw Input 核对设备实际发出的输入（第 8 节），结果多一个 `verify` 段；只在 Windows、设备插在本机时有效 |
| `style` | `{"kind":"robot"}`（默认）或 `{"kind":"human","wpm":55,"typos":0,"think":[150,600],"seed":N}`；步骤可以覆盖（见 5a） |
| `guard` | 前提，执行前查一次、执行期间按巡检间隔再查；不满足就急停并报 `guard_failed`。`foreground`：前台窗口按 `class` / `process` / `title`（+`match`: `exact` `contains`）匹配；`within`：所有坐标必须落在给定窗口（或其客户区）里。查的是本机窗口：设备不在本机时报 `not_local`（第 6 节） |
| `frame` | 坐标系。省略时 `at` / `path` 是屏幕物理像素；给了就是这个窗口区域（`window`，设备不在本机时报 `not_local`）或屏幕矩形（`rect`）里的单位坐标，`fit`：`contain`（等比居中）或 `stretch`，`margin` 像素边距 |
| `checkpoint_ms` | 可选，巡检间隔（毫秒，默认 200，`0` = 只在开始前查，否则 20–600000） |
| `keyset` | 可选，`key` 步骤认哪些键：`"87"`（默认）= 标准 87 键（26 字母、10 数字、F1–F12、ESC BACKSPACE TAB SPACE ENTER、11 个标点键、CAPSLOCK、PRINTSCREEN SCROLLLOCK PAUSE、INSERT HOME PGUP DELETE END PGDN、4 个方向键、8 个修饰键、MENU）；`"full"` 放开 F13–F24、NUMLOCK，只给体检与演练用。`type` 只用美式布局 ASCII，本来就都在 87 键里；`timeline` 原样下发，不受限 |
| `steps` | 步骤数组 |

步骤：

| `do` | 字段 | 说明 |
|---|---|---|
| `move_to` | `at` | 移到该点，不按键 |
| `click` | `at?` `button` `count` `mods?` | 省略 `at` 就在当前位置点；`count` 1–3（2 双击，3 三击选中整行） |
| `drag` | `path`（≥ 2 点）`button` `speed`（像素/秒，默认 750）`mods?` | 移到起点、按下、沿路径走、松开 |
| `type` | `text` `style?` | 美式布局 ASCII；非 ASCII 报 `bad_text`（剪贴板通道属于 L2） |
| `key` | `keys` | 一个组合（`"ctrl+shift+s"`）或数组依次按；键名按计划的 `keyset` 检查 |
| `scroll` | `dy` `dx` `at?` `mods?` | 格数，向上 / 向右为正 |
| `media` | `name` `style?` | 多媒体键：`volume_up` `volume_down` `mute` `play_pause` `next` `prev` `stop` `brightness_up` `brightness_down`（`stick.hidtl.MEDIA`，不分大小写）；按下再松开 |
| `wait` | `ms` | 0–600000 |
| `timeline` | `file` 或 `records` | 原样插入硬件层时间线 |

- **修饰键 + 鼠标**：`click` `drag` `scroll` 可带 `mods`：修饰名数组，与硬件层 HID 动作的 `mods` 同名同义（`ctrl` `shift` `alt` `gui` `rctrl` `rshift` `ralt` `rgui`，不分大小写；也认 `win` / `cmd` = `gui` 等别名），重复的去掉，空数组等于不写；写错报 `bad_plan` 并列出可用的名字。顺序：先指向（移到 `at` 或拖动起点），再按下修饰键，再做鼠标动作（点击 / 按下到松开 / 滚动），最后松开修饰键。`Robot` 修饰键按下到鼠标动作、鼠标动作到松开各隔 1 帧（8 ms）；`Human` 分别按 `humanize.MOD_LEAD`（40–90 ms）与 `MOD_LAG`（30–80 ms）取值，几个修饰键之间同 Shift 的先按后放。例：`{"do":"click","at":[x,y],"mods":["ctrl"]}`（Ctrl+点击多选）、`{"do":"drag","path":[...],"mods":["shift"]}`、`{"do":"scroll","dy":3,"mods":["ctrl"]}`（缩放）。
- **多媒体**：`media` 编译成 Consumer 记录（按下用途码，`Robot` 按住 30 ms、`Human` 按住时长同普通键，再发 0 松开）。核对（第 8 节）不比对多媒体键。

JSON Schema 放 `docs/plan-schema.json`，与本文同步修订。它是 platform.md IR 的子集：IR 的动作步骤把定位器解析成坐标后，就是这里的步骤。

## 4. Python API

```python
from stick_sdk import connect, Human

with connect() as dev:                                   # 建会话不解锁；执行计划时才按需解锁、续期；退出必松开并上锁
    paint = dev.screen.window(cls="MSPaintApp")
    canvas = paint.frame(units=(400, 300), fit="contain", margin=40)   # 默认客户区
    with dev.plan(guard=paint.foreground(), frame=canvas) as p:
        for stroke in strokes:
            p.drag(stroke)
        p.type("done", style=Human(wpm=60))
    r = p.result                                         # with 结束时已 run()（dict）
    print(r["elapsed_ms"], r["segments"], r["cursor"])

dev.stop()                                               # 任何时候：立即急停
```

- `dev.screen`：显示器布局（`EnumDisplayMonitors`）、窗口查找（`window` / `find` / `windows`）、`Window`（`frame` / `point` / `foreground` / `within`）、`Frame`（单位坐标 → 像素）、`Rect`（`contains`）。DPI 感知在包导入时设好（每显示器 v2）。读的都是**本机**：设备插在另一台电脑上时它们说的不是设备那台电脑（第 6 节「设备不在本机」）。
- `dev.plan(...)` 返回编排器；方法与第 3 节步骤一一对应。`p.to_json()` 得到第 3 节的 JSON；`Plan.from_json(d)` 反过来。
- `p.compile()` 只编译不执行，返回段列表与规划时长，便于测试和预览。
- 计划之外的三个入口（2026-12-09，接口见 `docs/api.md` 第 14 节）：
  - `dev.usb()` 看 USB 模式，`dev.usb("xinput")` / `dev.usb("hid")` 切换（设备重启，等它回来才返回）。本层的计划是键盘鼠标的，要模式是 `hid`；设备在手柄模式（`xinput`，整个设备只当一个 XInput 手柄，没有键盘鼠标）时计划报 `wrong_usb_mode`，什么都不发。
  - `dev.pad`：手柄。`send(actions)` 发硬件层的手柄动作（仓库 `docs/pad-actions.md`）并等做完，`press` / `hold` / `release` / `stick` / `trigger` / `neutral` 各拼一个动作，`state()` 读电脑现在读到的手柄，`stop()` 回中上锁。只是硬件层 `stick.pad` 的薄封装：展开、「一直做下去」时给租约续期都在硬件层，本层只管会话的事（按需解锁走共用租约、退出时回中上锁、模式不对时说清怎么切）。手柄不走计划：没有屏幕坐标、前提与拟人风格可言。
  - `dev.macros`：设备上的宏（宏播放器播的宏 JSON，仓库 `docs/web.md` 第 7 节）。`check` 本机校验，`put` / `get` / `list` / `delete` 管文件，`plan` 试走，`select` / `run` / `stop` 交给播放器。是硬件层 `stick.webops.macro_*` 的薄封装；宏由设备自己播，不占会话的租约，只管宏的会话退出时不上锁。
  - 这三个入口成功返回 dict、出错抛 `StickError`（同硬件层），不像 `Session.run` 那样返回 `ok:false`。

## 5. 编译

编排器记着虚拟状态（光标估计位置、按住的键与鼠标键），编译时：

1. **坐标**：`frame` 单位 → 屏幕像素；所有点先查是否落在某个显示器内，不在报 `unreachable_point`（带步骤下标）。
2. **指向策略**（逐个移动目标选）：
   - 点在绝对指针覆盖范围（设备能力 `mouse_abs`，Windows 上是主屏）：绝对移动，无需反馈。
   - 在别的显示器、设备在本机（能读光标）：先绝对移到主屏上离目标最近的边缘点，再相对移动 + 同步点闭环逼近（每步读光标、按实测增益修正；增益按每帧计数分档记忆，会话内越用越准，`stick_sdk/pointing.py`）。
   - 没有绝对指针：全程相对移动 + 闭环。
   - 都不行（不在本机、没有绝对指针）：报 `no_pointing`。
3. **风格**：`Robot`：路径按 `speed` 等速、每帧 8 ms、按键按住 30 ms；`Human`：键盘与鼠标轨迹用 `stick_sdk.humanize`（绝对指针下同样按最小加加速度速度剖面插值）。
4. **收尾**：计划结束时虚拟状态里还按着的键、鼠标键，自动补松开；计划末尾总加一条 RELEASE_ALL。
5. **分段**：编译器是生成器（`iter_compile`），逐段产出时间线；只在需要读光标的闭环指向处插**同步点**（`Sync`），其余按 4096 条切段。

## 5a. 拟人：是风格，不是另一个工具

拟人回答的是「同一件事怎么做」，不是「做什么」。所以它不单独成为工具或 API，而是编译时的一个参数：同一个计划，换一种风格就编出不同的时间线，执行、巡检、结果、MCP 工具全部不变。

| 层面 | `Robot`（默认） | `Human` |
|---|---|---|
| 打字 | 每键按住 30 ms，等间隔 | 按住时长与键间隔按分布取值、词间停顿、Shift 先按后放、快打重叠；`typos` > 0 偶尔打错再改 |
| 移动 | 直线等速（`speed`） | 按距离定时长（Fitts）、先快后慢、略带弧度与微抖；远距离先过冲再修正 |
| 闭环指向 | 每段尽量走到位 | 一次大幅移动再一两次小修正，正好落在同步点上（人本来就是这样指的） |
| 点击 | 按住 30 ms，连击间隔 30 ms | 按住 60–130 ms；双击、三击的连击间隔 70–180 ms |
| 修饰键 + 鼠标 | 修饰键按下到鼠标动作、鼠标动作到松开各 1 帧 | 按下到鼠标动作 40–90 ms，鼠标动作到松开 30–80 ms |
| 步骤之间 | 不停顿 | 「反应时间」：步骤之间加 150–600 ms 的停顿（可设 `think`） |
| 拖动 | 等速沿路径 | 按下后略停、较慢、松开前略停 |

- 粒度：`style` 可以写在计划上，也可以写在单个步骤上（比如只有 `type` 用 `Human`，其余精确快速）。
- 可复现：`Human(seed=N)` 同一种子同一时间线；不给种子就随机生成并写进结果。测试、回放、对比都靠它。
- 参数：`Human(wpm=55, typos=0, think=(150, 600), seed=None)`；更细的模型常量在 `stick_sdk/humanize.py` 顶部。
- 不变的约束：拟人只改时间与轨迹，不改结果。终点坐标、打出的文字、按键配对必须与 `Robot` 一致（编译后用 `humanize.simulate` 自检，不一致就报错，不下发）。
- 预览：`p.compile()` 返回的段里带 `stats`（按住时长、键间隔、峰值速度的分布），Agent 也能用 `run_plan` 的 `"dry_run": true` 只编译不执行，看规划时长与统计。
- `humanize.py` 仍是独立的纯函数模块（可以单独调用、单独测试），但对外的入口只有 `style` 这一个；原 `intents.py` 的 `hid_type` / `hid_move` / `hid_point` 等已并入编排器，`intents.py` 已删除。

## 6. 执行

- **会话**：建会话（`with connect()`）不解锁、不连设备；执行计划时才按需解锁（租约剩余不够规划时长 + 15 秒时，≤ 600 秒），执行中按硬件层 `ops.Lease` 的规则续期；解锁走主机侧的共用租约（`stick.hidshare`，持有者 `stick-sdk`，见仓库 docs/hid-share.md）：只延长不缩短别人的租约；退出时归还——没有别的程序登记在用才正常上锁（`ops.hid_lock` → `POST /v1/hid/lock`：松开全部、上锁，不急停、不暂停设备上应用的 HID；旧固件回落到 disarm），还有别人在用（如无限工坊本机扩展按着 W）就只删自己的登记、不上锁，`last_lock` 为 `{"ok":true,"locked":false,"others":[...]}`。会话连过设备但没解锁过（只读状态、只管设备上的宏）时退出不上锁（2026-12-09：上锁会松开全部，打断设备上正在播的宏）。上传的段记进登记的按住表，有别人在用时段里收尾的 RELEASE_ALL 换成只松本会话按住的键；执行中出错收尾时没有别人在用就 RELEASE_ALL，有就只松开本会话按住的键。`connect(share_mode="exclusive")` 独占：有别人在借时报 `busy`，执行期间别人借不到。执行中巡检不满足才急停（disarm，全局）。
- **同步点**：等已下发的段执行完、读本机光标、交回编译器算下一步（闭环指向）。只有这里会停下等设备。
- **巡检**：开始前查一次前提 `guard`；执行期间每 `checkpoint_ms`（默认 200，`0` = 只在开始前）在本机再查一次，不满足就立即急停（实测约 20 ms 生效，连同已经传上去的段一起清掉）并报 `guard_failed`，带当时执行到第几段（`segment`，从 1 起）。巡检只读本机窗口信息，不打断设备。
- **流水线**：同步点之外，段一产出就下发（队列满了才等），设备连续执行，段与段之间没有往返空档。
- **标签**：每段带 `tag = <run_id>.<段号>`（段号从 1 起），结果与轨迹能对上设备的 `batch`。运行编号 `run_id` 是 `r_YYYYMMDD_HHMMSS_xxxx`（`xxxx` 是 4 位小写字母或数字）。
- **设备不在本机**：`connect()` 判断出设备插在另一台电脑上（`device_local` 为 `false`）时，屏幕坐标指的是那台电脑的主屏（绝对指针只覆盖主屏），而本层读到的显示器、窗口、前台、光标都是本机的。所以：副屏报 `no_pointing`；`verify` 跳过；用了 `guard` 或窗口 `frame` 的计划一律报 `not_local`、什么都不执行（`dry_run` 也报），免得前台检查在本机「通过」、按键却打进那台电脑的前台窗口。只用主屏物理像素坐标（或 `rect` 形式的 `frame`）的计划照常执行，执行前由人确认那台电脑的前台。
- **结果**：

```json
{"ok": true, "run": "r_20261130_153012_ab12", "planned_ms": 8949, "elapsed_ms": 9063, "seed": null,
 "segments": [{"seq": 6, "tag": "r_20261130_153012_ab12.1", "records": 1950, "planned_ms": 8949,
               "steps": [1, 24], "checkpoint": null, "sync": false}],
 "cursor": [1500, 600], "stopped": null, "syncs": 0, "pointing": [],
 "guard_checks": 46, "renewals": 0, "device_local": true}
```

| 字段 | 说明 |
|---|---|
| `run` | 运行编号；段的 `tag` 是 `<run>.<段号>`，段号从 1 起 |
| `segments` | 下发的各段；`steps` 是这段覆盖的 `[第一步, 最后一步]`（从 1 起，含两端），`sync` 表示这段后面是同步点 |
| `syncs` `pointing` | 同步点往返次数、每个闭环目标的明细（没有副屏闭环时为 `0` 与 `[]`） |
| `guard_checks` | 巡检次数（含开始前那一次；没有 `guard` 为 0） |
| `renewals` | 执行中租约续期次数 |
| `device_local` | 设备是否插在本机：`true` / `false` / `null`（不知道，如替身屏幕）；成功、失败、`dry_run` 都带 |
| `app_paused` `resume` | 只在 `run_plan` / MCP 里、连过设备时有 `app_paused`：收尾后设备上应用的 HID 是否处于急停暂停（执行中急停过才是 `true`）；MCP 为 `true` 时另给 `resume`（怎么恢复） |
| `verify` | 计划带 `verify` 时的核对结论（第 8 节） |

失败时 `ok:false`，`error` 为下表之一，`step` 是出错的第几步（从 1 起）；执行中失败另带 `segment`（执行到第几段，从 1 起）、`guard_checks`、`stopped`。

| 码 | 含义 |
|---|---|
| `not_local` | 设备不在本机，计划却用了 `guard` 或窗口 `frame`（带 `uses`）；什么都不执行 |
| `guard_failed` | 前提不满足（带哪一项、第几次巡检） |
| `unreachable_point` | 坐标不在任何显示器内 |
| `no_pointing` | 无法按坐标操作 |
| `bad_plan` `bad_text` | 计划格式或文字不合法 |
| `not_reached` | 闭环指向在上限步数内没到达 |
| `busy` | 共用租约冲突：本会话要独占而有别的程序在借，或别的程序正独占（带 `holders`） |
| `wrong_usb_mode` | 设备在手柄模式（USB 模式 `xinput`），没有键盘鼠标：什么都不发，`message` 写怎么切回（`dev.usb("hid")`） |
| 硬件层的码 | `hid_locked` `not_mounted` `hid_stopped` `hid_lease_expired` `unreachable` 等，原样透出（设备队列满时 SDK 自己等空间再传，不报 `queue_full`） |

## 7. 给 Agent（MCP，`stick-sdk-mcp`）

| 工具 | 说明 |
|---|---|
| `screen` | 显示器布局、绝对指针覆盖范围、前台窗口、光标、`device_local`；按条件找窗口（返回客户区矩形） |
| `windows` | 可见顶层窗口（Z 序从上到下，每项带所在显示器），可按条件过滤、`limit` 截断；即 `Screen.windows()` |
| `run_plan` | 交第 3 节的 JSON，一次执行完，返回第 6 节的结果。先校验计划，设备惰性连接：`dry_run`、坏计划、`not_local` 不碰网络 |
| `move_to` `click_at` `drag_path` `type_text` `press_keys` `scroll` | 一步的计划，参数与步骤相同（便于简单操作） |
| `stop` | 立即急停 |

- 工具描述写清：会真的操作电脑；坐标是屏幕物理像素，或带 `frame` 的单位坐标。
- 这里不加手柄与宏的工具：硬件层 `stick-mcp` 已经有 `stick_usb`、`stick_pad_send`、`stick_macro_*`，Agent 直接用它们；instructions 里写明本服务的工具要 USB 模式 `hid`。
- 原 `stick_sdk_type` / `move` / `point` / `click` / `drag` 已并入上表并删除（待定 10 解决）。

## 8. 测试

- **离线**：硬件层的假设备 + `humanize.simulate` 回放时间线，核对文字、位移、按键配对；屏幕与窗口用替身。
- **本机核对**（`stick_sdk/verify.py`）：计划带 `verify: true` 时，执行期间用硬件层的 `stick.rawinput.Listener`（只收本设备 VID/PID 的输入）记录，结束后与编译出的记录逐项比对，结果放进 `verify`：

```json
"verify": {"ok": true,
  "keys":    {"ok": true, "planned": 42, "seen": 42, "first_diff": null},
  "buttons": {"ok": true, "planned": 4, "seen": 4, "first_diff": null},
  "pointer": {"ok": true, "abs_points": 120, "abs_max_err": 0, "rel_planned": [310, -12], "rel_seen": [310, -12]},
  "timing":  {"frames": 166, "median_ms": 0.4, "p95_ms": 1.8, "max_ms": 4.0},
  "note": null}
```

  - 键：用途码换成 Windows 虚拟键（美式布局），比按下 / 松开序列；按住期间系统的自动连发（重复的按下）先合并。鼠标步骤的 `mods` 就是修饰键的按下 / 松开，照样进键序列比对。
  - 多媒体（Consumer）：Raw Input 只收键盘与鼠标，不比对；计划里有多媒体键时 `note` 写一句，Windows 把多媒体键转成的虚拟键（音量、播放等）也从键序列里去掉，不因此判不一致。
  - 鼠标键：按下 / 松开序列。指针：绝对坐标（Raw Input 归一到 0–65535，等于设备坐标 × 2，误差按设备单位）；相对位移总和。
  - 时序：有对应帧的相邻间隔与计划之差。`ok` = 键、鼠标键、指针都对上（时序只报不判）。
  - 不可用（非 Windows、读不到本设备输入）：`{"ok": null, "skipped": "原因"}`，不影响执行结果。
- **示例即回归**：`examples/pelican.py`（绝对指针一条时间线）、`examples/type_notepad.py`，在本机能跑。

## 9. 代码位置与工作包

```
stick_sdk/
  screen.py      显示器、窗口、Frame、DPI
  plan.py        编排器、步骤、JSON 双向、校验（docs/plan-schema.json）
  compile.py     坐标换算、指向策略、风格、收尾、分段
  run.py         会话 connect()、执行、巡检、流水线、结果；USB 模式（Session.usb）
  pad.py         手柄（Session.pad）：硬件层 stick.pad 的薄封装
  macros.py      设备上的宏（Session.macros）：硬件层 stick.webops.macro_* 的薄封装
  humanize.py    现有：拟人模型
  pointing.py    相对闭环指向：增益模型、边缘点（原 intents.py 已删除）
  mcp_server.py  第 7 节的工具
examples/        pelican.py 等
```

先由主会话定接口（本文、`plan-schema.json`、各模块的公开签名），再并行：

| 包 | 只碰 | 内容 | 怎么验 |
|---|---|---|---|
| A 屏幕 | screen.py | 显示器与窗口枚举、Frame 换算、DPI | 本机单测（只读系统信息） |
| B 计划 | plan.py、docs/plan-schema.json | 编排器、JSON 双向、静态校验 | 往返无损、坏计划报错 |
| C 编译与执行 | compile.py、run.py | 指向策略、风格、分段、会话、巡检、流水线 | 假设备 + 替身屏幕；本机 verify |
| D 接入 | mcp_server.py、examples/、README | MCP 工具、示例、删 intents | MCP 冒烟、示例在本机跑通 |

集成、实机验证（画鹈鹕、记事本打字、副屏点击）由主会话做。

**里程碑**：S1 绝对指针 + Robot + 单段（重写画鹈鹕应从约 150 行降到 30 行内）——2026-11-30 完成（07ee067）：`examples/pelican.py` 几何外约 20 行，实机 23 笔一段下发，规划 9.7 秒、实际 9.9 秒，结束后设备已上锁、无按住的键；S2 副屏与相对闭环、巡检、流水线——2026-11-30 完成（0683149）：副屏中心与四角误差 0–1.4 像素、每点 2–4 次同步、1.2–2.5 秒，增益边用边收敛（大幅档 0.88→0.98）；执行中巡检：测试窗口挪开后 86–220 ms 急停，设备上锁、光标不再动；S3 Human 风格、verify、MCP 全套——2026-11-30 完成（2c87cf0）：经 MCP（windows → run_plan）实机核对一份含组合键、拟人按键、主屏绝对移动、副屏闭环的计划：键 14/14、绝对点 78/78 误差 0、相对总和 (652,0) 一致、帧 223/223，帧间隔误差中位 0.1 ms、p95 2.0 ms。

## 10. 开发体验（2026-11-30 实现）

四项互不依赖，各自一个模块；Python 参考见 `docs/api.md`。实现时补充的口径记在各小节末尾的「补充」。

### 10.1 测试替身 `stick_sdk/sim.py`

整条执行链离线跑：硬件层的假设备（`stick.fake.FakeServer`，立即执行完）+ 替身桌面（光标跟着假设备收到的时间线走）。
计划照常编译、分段、同步点闭环、巡检，只是不碰真设备、不动真光标。

```python
from stick_sdk.sim import Sim

with Sim(displays=[(0, 0, 1920, 1080), (1920, 0, 3840, 1080)], cursor=(960, 540)) as sim:
    with sim.connect() as dev:                 # 与 connect() 同一个 Session 类
        with dev.plan() as p:
            p.click((2500, 400))
            p.type("hi")
    print(sim.summary())                       # {"cursor": [2500, 400], "text": "hi", "clicks": [...], ...}
r = Sim.from_screen(Screen()).run_plan(d)      # 照本机布局（显示器、窗口、前台、光标）建替身，跑一份 JSON 计划
```

| 名称 | 说明 |
|---|---|
| `ACCEL` | 默认加速曲线：每帧计数 → 像素/计数，分段线性 `[(0,0.7),(3,0.75),(8,1.05),(20,1.7),(100,2.6)]`（近似 Windows「提高指针精确度」） |
| `SimBackend(dev, displays, windows=(), foreground=None, cursor=(0,0), accel=ACCEL)` | `ScreenBackend` 实现（继承 `FakeBackend`）。每次读光标先回放假设备新收到的时间线：`ABS_X`+`MOVETO` 按 `device_to_screen` 落到主屏，`MOVE` 按 `accel` 放大并夹在虚拟桌面里，键、鼠标键、滚轮、`RELEASE_ALL` 都记下。`dev` 是 `stick.fake.FakeDevice` |
| `Sim(displays=None, windows=(), foreground=None, cursor=None, accel=ACCEL)` | `displays`：`Display` 列表或 `(l,t,r,b)` 元组列表（第一个是主屏），省略 = 单屏 1920×1080；`cursor` 省略 = 主屏中心。上下文管理器起停 `FakeServer` |
| `Sim.from_screen(screen)` | 拍下本机布局建替身（窗口的 hwnd、类名、标题、进程、矩形照抄），guard 照样能过 |
| `sim.screen` / `sim.backend` / `sim.device` | 替身 `Screen`、`SimBackend`、`FakeDevice` |
| `sim.connect()` | `Session`：client 连假设备，`caps = Caps(主屏, cursor=True)`（能闭环），不存增益（10.3） |
| `sim.run_plan(d)` | 同 `run.run_plan`（坏计划也返回 `ok:false`），结果多一个 `"sim": sim.summary()` |
| `sim.summary()` | `{"cursor":[x,y], "text":"…", "keys":["ctrl+s",…], "clicks":[{"at":[x,y],"button":"left","count":1}], "drags":[{"button","from":[x,y],"to":[x,y]}], "wheel":[dx,dy], "media":["volume_up",…], "held":{"keys":[],"buttons":[]}, "records":N}`。`text` 是打出的可见 ASCII（含 `\n` `\t`，美式布局，退格删前一个字）；`keys` 是非打字的组合键（带修饰键或功能键）；同一点 500 ms 内的连点合成 `count` |

命令行：`stick-sdk run PLAN.json --sim`（照本机布局建替身执行，输出多一段「替身」：终点光标、打出的文字、点击）。

补充：按鼠标键时按着修饰键，`clicks` / `drags` 的条目多一个 `mods`（如 `["ctrl"]`），这样的修饰键不再记进 `keys`；`media` 是按过的多媒体键名。`connect()` / `run_plan()` 在没起服务时自动起，`run_plan` 自己起的跑完即关；`accel` 也可以是函数 `n -> 倍率`；`keys` 还收带 shift 但不出字的组合（`shift+tab`）与单按的修饰键；连点按规划时刻合并，跨两次执行不合并；`wheel` 是 `[横, 竖]`，与 `humanize.simulate` 的 `[竖, 横]` 顺序相反。

### 10.2 计划可视化 `stick_sdk/viz.py`

只编译不执行，画成一个自包含的 HTML（内联 SVG，不引外部脚本与字体，亮 / 暗两套配色）：

- **桌面图**：显示器框（标主屏、绝对指针范围）、`guard` / `frame` 涉及的窗口与 `frame` 映射框、指针路径（按步骤上色；绝对移动是精确位置，相对闭环按「同步点到达目标」估计，画虚线）、按下 / 松开、点击、拖动、滚轮的标记、步骤编号。
- **时间轴**：步骤、键（按下到松开的条）、鼠标键、滚轮、同步点几条泳道，横轴是规划时刻（毫秒）；悬停看详情（SVG `<title>`）。
- 顶部摘要：规划时长、段数、记录数、同步点、种子、统计。

| 名称 | 说明 |
|---|---|
| `trace(compiled, screen, caps, start_cursor=None, plan=None) -> dict` | 把编译结果按规划时刻展开：`{"duration_ms", "path":[[t,x,y,est]...], "keys":[{"key","down","up","step"}], "buttons":[{"button","down","up","at","step"}], "wheel":[{"t","dx","dy","at","step"}], "syncs":[{"t","target","step"}], "steps":[{"i","do","start","end"}]}`；`step` 从 1 起；`est` 为真表示相对移动的估计点；没松开的 `up` 为 `null` |
| `render_html(plan, compiled, screen, caps, start_cursor=None, title=None) -> str` | 完整 HTML 文本 |
| `show(plan, session, path) -> Path` | `session.compile(plan)` → 写 HTML 文件，返回路径 |

为此 `compile.Segment` 加 `owners: list[int]`（与 `records` 等长，每条记录属于第几步，从 0 起；收尾的松开记到最后一步）。

命令行：`stick-sdk show PLAN.json [-o 文件] [--open]`（默认写到计划旁边的 `<名>.html`；`--open` 用默认浏览器打开）。

补充：多媒体键画在键泳道，`trace` 的 `keys` 里写作 `media:volume_up`；鼠标步骤的 `mods` 就是键泳道里包住鼠标键的修饰键条，步骤表里写成「ctrl+左键」「按住 shift」。`trace` 给了 `plan` 才填 `steps[].do`（`render_html` 自己会传）；位置未知时 `at` 为 `null`。路径的线型：按住鼠标键粗线、悬空细线、估计虚线、绝对指针跳转点线。

### 10.3 增益持久化 `stick_sdk/gainstore.py`

增益是本机鼠标设置与显示器的属性（同样的计数在同一套设置下移动同样的像素），与是哪一台设备无关。所以按「显示器布局 + 鼠标设置」记，跨会话、跨 MCP 调用复用（MCP 每次调用是一个新会话，之前每次都从默认值重新收敛）。

| 名称 | 说明 |
|---|---|
| `HOME_ENV = "STICK_SDK_HOME"` | 存放目录；默认 Windows `%LOCALAPPDATA%\stick-sdk`，别处 `~/.local/share/stick-sdk` |
| `path() -> Path` | `<目录>/gain.json` |
| `signature(screen) -> dict` | `{"displays": [[l,t,r,b,primary],...], "mouse": {"speed": 1–20, "accel": [t1,t2,on]}}`；鼠标设置用 `SystemParametersInfoW`（`SPI_GETMOUSESPEED`、`SPI_GETMOUSE`），非 Windows 为 `null` |
| `key_of(sig) -> str` | `sha1(json.dumps(sig, sort_keys=True))` 前 12 位 |
| `load(sig) -> GainModel \| None` | 没有、文件坏、档数对不上都返回 `None`（只记日志） |
| `save(sig, model) -> None` | 写 `{"version":1,"entries":{key:{"sig","gain":model.to_dict(),"updated":ISO 时间,"updates":累计次数}}}`；先写临时文件再替换 |
| `entries() -> list[dict]` | 全部条目（每条带 `key`），按 `updated` 新到旧 |
| `reset(key=None) -> int` | 删一条或全部，返回删了几条 |

会话：`Session(..., persist_gain=False)`；`connect()` 在能读本机光标（真屏幕、Windows）时打开。打开时建会话就按当前签名 `load`，每次 `run` 后增益有变化就 `save`（立即写，不等关会话）。替身屏幕、`Sim` 不读不写。结果格式不变。

命令行：`stick-sdk gain [--reset [KEY]] [--json]`：列出各条（当前签名标 `*`，每档增益、更新次数、时间）；`--reset` 不给 KEY 删全部。

补充：签名里的显示器按 (left, top) 排序；`load` 在分档 `bounds` 与当前默认不同时也返回 `None`（改了分档不沿用旧增益）；`save` 遇到坏文件丢掉重写；`Session` 多两个属性 `persist_gain`（实际是否持久）与 `gain_sig`。

### 10.4 API 文档 `docs/api.md`

Python 公开接口的参考：`connect` / `Session`、`Plan` 与各步骤、`Robot` / `Human`、`Screen` / `Window` / `Frame` / `WindowQuery` / `Rect` / `Display`、`Compiled` / `Segment` / `Caps`、`GainModel`、`humanize` 的公开函数、`sim`、`viz`、`gainstore`、错误码。每项：签名、一句话、参数表、返回值、示例。

`tests/test_api_doc.py`：
- 名单里每个公开名字都在 api.md 出现（名单写在测试里，按上面列的模块取 `__all__` 或不以 `_` 开头的类与函数）；
- api.md 里标成 ` ```python run` 的代码块用 `Sim` 离线执行，必须跑通（文档示例不会过时）。
