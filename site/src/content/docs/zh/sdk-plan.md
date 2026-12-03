---
title: 计划格式
summary: 软件层 SDK 的计划 JSON 参考：顶层字段、九种步骤、guard、frame、风格、返回结果、核对结论与错误代码。
group: integrate
order: 106
---

## 概览

计划是交给 [软件层 SDK](/docs/sdk) 的一份 JSON。命令行 `stick-sdk run`、MCP 工具 `run_plan` 与 Python 的 `Plan.from_json` 用的是同一种格式。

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
    {"do": "type", "text": "hello", "style": {"kind": "human", "wpm": 60, "seed": 1}},
    {"do": "key", "keys": "ctrl+s"},
    {"do": "scroll", "dy": -3, "at": [300, 200]},
    {"do": "wait", "ms": 200}
  ]
}
```

JSON Schema 在仓库的 [sdk/docs/plan-schema.json](https://github.com/kk8o/keyling/blob/main/sdk/docs/plan-schema.json)，编辑器可以用它做补全与校验。

## 顶层字段

| 字段 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `plan` | 是 | | 格式版本，当前是 `1` |
| `steps` | 是 | | 步骤数组，按顺序执行 |
| `style` | 否 | `{"kind": "robot"}` | 整份计划的风格；步骤可以各自覆盖 |
| `guard` | 否 | 无 | 前提，见下 |
| `frame` | 否 | 无 | 坐标系，见下。省略时坐标是屏幕物理像素 |
| `checkpoint_ms` | 否 | `200` | 巡检间隔：执行期间检查 `guard` 的间隔，毫秒，20–600000；`0` 表示只在开始前检查 |
| `keyset` | 否 | `"87"` | `key` 步骤认哪些键：`"87"` 标准 87 键；`"full"` 放开 F13–F24 与 NumLock |
| `verify` | 否 | `false` | 执行后核对设备实际发出的输入 |
| `dry_run` | 否 | `false` | 只编译不执行 |

## 坐标

- 不带 `frame`：`[x, y]` 是屏幕物理像素，主屏左上角为 `[0, 0]`，副屏按它在虚拟桌面里的位置，可以是负数。设备插在另一台电脑上时，坐标指的是那台电脑的主屏。
- 带 `frame`：`[x, y]` 是该区域里的单位坐标。
- 所有点在编译时检查，不在任何显示器内的报 `unreachable_point`，并指出是第几步。

## 步骤

每个步骤是一个对象，`do` 说明做什么。除 `wait` 与 `timeline` 外都可以带 `style`，只改这一步的风格。

| `do` | 字段 | 说明 |
|---|---|---|
| `move_to` | `at` | 移到该点，不按键 |
| `click` | `at`、`button`、`count`、`mods` | 点击。省略 `at` 就在当前位置点；`count` 为 `1`–`3`（`3` 是三击，选中整行）；`mods` 是按住的修饰键 |
| `drag` | `path`、`button`、`speed`、`mods` | 移到起点、按下、沿路径走、松开。`path` 至少 2 个点 |
| `type` | `text` | 打字。只限美式布局的 ASCII 可打印字符、换行 `\n`、制表符 `\t` |
| `key` | `keys` | 按组合键。一个组合，或一个数组依次按 |
| `scroll` | `dy`、`dx`、`at`、`mods` | 滚轮，单位是格，向上、向右为正。`dy` 与 `dx` 不能都是 0 |
| `media` | `name` | 多媒体键：`volume_up`、`volume_down`、`mute`、`play_pause`、`next`、`prev`、`stop`、`brightness_up`、`brightness_down` |
| `wait` | `ms` | 等待，0–600000 毫秒 |
| `timeline` | `file` 或 `records` | 原样插入一段硬件层的时间线，不受 `keyset` 限制 |

字段的取值：

| 字段 | 取值 | 默认 |
|---|---|---|
| `button` | `left`、`right`、`middle`、`back`、`forward` | `left` |
| `count` | `1`、`2`、`3` | `1` |
| `mods` | 修饰键数组，如 `["ctrl"]`、`["ctrl", "shift"]`：`ctrl`、`shift`、`alt`、`gui`，右边的加 `r`（`rctrl`）。先按下修饰键，再做鼠标动作，最后松开：ctrl+点击多选、shift+点击连选、ctrl+滚轮缩放 | 不按 |
| `speed` | 像素每秒，大于 0。只对精确风格有效；拟人风格按距离定时长 | `750` |
| `keys` | `"ctrl+shift+s"` 这样的写法：最后一段是键名，前面是修饰键 `ctrl`、`shift`、`alt`、`gui` | |

`type` 里出现 ASCII 以外的字符，整份计划报 `bad_text`，不会执行一半。

```json
{"do": "key", "keys": ["ctrl+a", "ctrl+c", "alt+tab"]}
```

## guard：前提

`guard` 写执行的前提。开始前检查一次；执行期间每 `checkpoint_ms` 毫秒再检查一次，不满足立即急停并返回 `guard_failed`。两项可以同时写。

`guard` 查的是跑 SDK 的这台电脑上的窗口。设备插在另一台电脑上时，带 `guard` 的计划报 `not_local`，不执行；用 `window` 的 `frame` 也一样。

| 项 | 含义 |
|---|---|
| `foreground` | 前台窗口必须匹配这个窗口查询 |
| `within` | 计划里所有的点必须落在这个窗口里，并且没有被别的窗口挡住。`area` 取 `client`（默认，客户区）或 `window`（整个窗口） |

```json
{"guard": {
  "foreground": {"process": "notepad.exe"},
  "within": {"window": {"class": "Notepad"}, "area": "client"}
}}
```

### 窗口查询

`guard` 与 `frame` 里用同一种写法找窗口，至少写一项：

| 键 | 说明 |
|---|---|
| `class` | 窗口类名，如 `Notepad`、`MSPaintApp` |
| `process` | 进程名，如 `notepad.exe` |
| `title` | 窗口标题 |
| `match` | 标题的匹配方式：`exact`（默认，完全相同）或 `contains`（包含） |

类名与进程名用 `stick-sdk windows` 或 MCP 工具 `windows` 查。标题会随文档名变，优先用类名或进程名。

## frame：坐标系

`frame` 把一块区域映射成单位坐标，计划里的点都按它换算。区域用 `window` 或 `rect` 指定，二选一。

| 键 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `window` | 二选一 | | 窗口查询，区域取这个窗口 |
| `rect` | 二选一 | | `[left, top, right, bottom]`，屏幕像素 |
| `area` | 否 | `client` | 配合 `window`：`client` 客户区，`window` 整个窗口 |
| `units` | 是 | | `[宽, 高]`，单位坐标的范围，都大于 0 |
| `fit` | 否 | `contain` | `contain`：等比缩放、居中；`stretch`：拉满，横竖比例各算各的 |
| `margin` | 否 | `0` | 区域四周留出的像素边距 |

```json
{"frame": {"window": {"class": "Notepad"}, "area": "client", "units": [100, 100], "fit": "stretch"}}
```

这样写之后，`[50, 50]` 永远是记事本客户区的正中，窗口移动或改变大小都不用改计划。画图这类要保持比例的场合用 `contain`。

## style：风格

```json
{"kind": "robot"}
{"kind": "human", "wpm": 55, "typos": 0, "think": [150, 600], "seed": 7}
```

| 键 | 范围 | 默认 | 说明 |
|---|---|---|---|
| `kind` | `robot`、`human` | `robot` | 精确快速，或拟人 |
| `wpm` | 5–250 | `55` | 打字速度，每分钟词数 |
| `typos` | 0–0.2 | `0` | 打错再退格改正的概率。最终文字不变 |
| `think` | `[最短, 最长]` 毫秒 | `[150, 600]` | 步骤之间的停顿 |
| `seed` | 整数 | 随机 | 同一个种子编译出同一条时间线。省略时随机生成，并写进结果的 `seed` |

`wpm`、`typos`、`think`、`seed` 只对拟人风格有意义。两种风格的差别见 [软件层 SDK](/docs/sdk) 的「风格」。

## 返回结果

成功时：

```json
{
  "ok": true,
  "run": "r_20261130_153012_ab12",
  "planned_ms": 8949,
  "elapsed_ms": 9063,
  "seed": null,
  "segments": [{"seq": 6, "tag": "r_20261130_153012_ab12.1", "records": 1950, "planned_ms": 8949,
                "steps": [1, 24], "checkpoint": null, "sync": false}],
  "cursor": [1500, 600],
  "stopped": null,
  "syncs": 0,
  "pointing": [],
  "guard_checks": 46,
  "renewals": 0,
  "device_local": true
}
```

| 字段 | 说明 |
|---|---|
| `run` | 这次执行的编号，格式是 `r_年月日_时分秒_4 位随机`。每段的 `tag` 是「编号.段号」，段号从 1 起，能对上设备日志里的批次 |
| `planned_ms`、`elapsed_ms` | 规划时长与实际用时，毫秒 |
| `segments` | 下发的各段：记录数、规划时长，`steps` 是这段覆盖的第一步与最后一步（从 1 起） |
| `cursor` | 结束时的光标位置，屏幕像素。读不到时是 `null` |
| `seed` | 拟人风格用的种子 |
| `syncs`、`pointing` | 副屏闭环指向的同步次数与明细；没有副屏闭环时是 `0` 与 `[]` |
| `guard_checks` | `guard` 检查了几次，含开始前那一次 |
| `renewals` | 执行中租约续期了几次 |
| `device_local` | 设备是否插在本机：`true`、`false`，不知道时是 `null` |
| `stopped` | 被急停时说明原因，否则是 `null` |
| `app_paused`、`resume` | 执行中急停过时出现：设备上应用的按键已暂停，`resume` 说明怎么恢复（长按 BOOT 约 1 秒） |
| `verify` | 计划带 `verify` 时的核对结论，见下 |

带 `"dry_run": true` 时不执行，也不连设备，结果里有 `"dry_run": true`、各段的统计 `stats`（按住时长、键间隔、峰值速度的分布）与预计的结束位置。

失败时 `ok` 为 `false`，`error` 是错误代码，`message` 是说明，`step` 是出错的第几步，从 1 起；执行中失败的还有 `segment`，是执行到的第几段，从 1 起。

## 核对结论

```json
"verify": {
  "ok": true,
  "keys":    {"ok": true, "planned": 42, "seen": 42, "first_diff": null},
  "buttons": {"ok": true, "planned": 4, "seen": 4, "first_diff": null},
  "pointer": {"ok": true, "abs_points": 120, "abs_max_err": 0, "rel_planned": [310, -12], "rel_seen": [310, -12]},
  "timing":  {"frames": 166, "median_ms": 0.4, "p95_ms": 1.8, "max_ms": 4.0},
  "note": null
}
```

| 段 | 比的是什么 |
|---|---|
| `keys` | 键的按下与松开序列。系统的自动连发先合并 |
| `buttons` | 鼠标键的按下与松开序列 |
| `pointer` | 绝对坐标的最大误差，相对位移的总和 |
| `timing` | 相邻帧间隔与计划之差。只报告，不参与判定 |

`verify.ok` 为 `true` 表示键、鼠标键、指针都对上。核对不可用时是 `{"ok": null, "skipped": "原因"}`：不是 Windows，或读不到这台设备的输入。这不影响执行结果。

## 错误代码

| 代码 | 含义 | 处理 |
|---|---|---|
| `bad_plan` | 计划格式不合法 | 看 `message`；用 `preview` 先查 |
| `bad_text` | `type` 的文字里有打不出的字符 | 只用 ASCII |
| `not_local` | 设备插在另一台电脑上，计划却用了 `guard` 或窗口 `frame`。什么都不执行 | 把设备插到跑 SDK 的电脑上；或去掉 `guard` 与窗口 `frame`，改用那台电脑主屏的像素坐标 |
| `guard_failed` | 前提不满足。带哪一项、在第几次检查 | 把目标窗口放到前台再执行 |
| `unreachable_point` | 坐标不在任何显示器内 | 检查坐标与 `frame` |
| `no_pointing` | 没法按坐标指向：目标不在主屏，设备又不在本机 | 设备不在本机时只能操作主屏 |
| `not_reached` | 副屏闭环指向在上限步数内没到位 | 重试；`stick-sdk gain --reset` 后再试 |
| `hid_stopped` | 输出被急停：有人按了 BOOT，或主机发了停止 | 确认现场后重新执行 |
| `unreachable` | 连不上设备 | 见 [常见问题](/docs/faq) |
| 其它硬件层的代码 | `hid_locked`、`not_mounted`、`hid_lease_expired` 等，原样透出 | 见 [HTTP 接口](/docs/http-api) |

`not_mounted` 表示电脑没有把设备认成键盘鼠标：USB 没插好、电脑在睡眠，或设备切到了串口模式。

## 写计划的建议

- 先用 `windows` 找到目标窗口的类名，`guard` 与 `frame` 都指向它。
- 多步操作写进一份计划，不要拆成多次调用。
- 第一次执行前带 `dry_run` 调一次，或用 `stick-sdk run --sim` 在替身上跑一遍。
- 打字前确认电脑端的输入法是英文，否则字符会被输入法拦下。
- 只有需要像人的步骤才写拟人风格，其余用默认的精确风格，执行更快。
