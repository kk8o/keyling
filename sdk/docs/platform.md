# esp-stick-sdk 平台（草案）

状态：草案 v0.1（2026-11-30），待讨论，尚未实现。执行器之下的意图层（计划、指向、风格、会话）另见 `docs/sdk.md`，先于本文实现。v0.1 按讨论修订第 4、5 节，IR 结构见 `docs/ir-schema.json`。定稿后本文是平台运行时（L2）的接口来源。

平台属于软件层，放在软件层 `sdk/`（代号 esp-stick-sdk）。L0、L1 是硬件层，在仓库根目录；第 10 节对硬件层的变更提案，定稿时合入 esp-stick 的 docs/interfaces.md。依赖是单向的：本仓库引用硬件层的 Python 包 `stick`，硬件层不知道本仓库存在。

## 0. 定位

平台为任意电脑提供「眼睛 + 手」：统一的感知、定位、执行、记录与安全机制，供个人效率、流程自动化、软件测试等应用在上面开发。esp-stick 是其中一种执行器（硬件输入）。

不做：

- 具体应用（属于 L4）。
- 绑定某一家模型。Agent 通过客户端接入，或作为可替换的失败处理器。
- 在固件里放智能。固件不解析程序、不做定位，内核内部内存最低约 36 KB。
- 第一版不做设备 TLS 与云端中转。

## 1. 分层

| 层 | 内容 | 现有对应 |
|---|---|---|
| L0 固件 | HID 报告、计时队列（JSON 动作与时间线）、闸门、急停；新增绝对指针、物理确认、审计 | esp-stick：components/stick_hid |
| L1 设备协议 | `/v1/hid*`，HMAC 鉴权 | esp-stick：interfaces.md 第 3、8 节；Python 包 `stick`（`client`、`ops`、`hidtl`） |
| L2 平台运行时 | 目标、驱动、感知、定位、执行器、轨迹、策略、技能库；对外一套 API | 本仓库：无；意图层 `stick_sdk`（计划、编译、执行、`humanize`、`pointing`）是雏形 |
| L3 客户端 | Python SDK、命令行、MCP 适配器、积木编辑器 | 本仓库：`stick-sdk-mcp`；硬件层另有 `stick`、`stick-mcp`（设备开发用，保留） |
| L4 应用 | 个人效率、流程自动化、软件测试、第三方应用 | — |

原则：

1. **固件只当手。** 只执行动作、守住安全边界。接口稳定，上层才能自由迭代。
2. **L2 是唯一核心，对外是协议。** 和语言无关，所有客户端地位相同，MCP 也只是其中一个适配器。
3. **程序表示（IR）是契约。** SDK、Agent、积木编辑器都生成或读取同一种 IR，积木只是 IR 的一种视图。
4. **驱动可替换。** 真机、软件注入、假设备之间切换，程序不用改。
5. **安全分两道。** L2 策略是软限制；L0 的闸门、急停、物理确认是硬限制，主机软件绕不过去。
6. **每次运行都可回放。** 轨迹是一等数据。

## 2. 对象模型

```
Target（目标：一台被控电脑）
 ├ Display[]      显示器：虚拟桌面里的物理像素边界、缩放
 ├ Actuator       执行器驱动，一个
 └ Sensor[]       感知驱动：画面、界面结构、文字、光标

Skill（技能 = IR 程序 + 资源 + 版本） ──运行──▶ Run ──由──▶ Step[] ──产生──▶ Trace
Policy 约束 Run；Resolver 处理失败的 Step
```

| 对象 | 标识 | 说明 |
|---|---|---|
| Target | `local`，或自定名称 | 能力清单见下 |
| Actuator | `stick:<设备编号>`、`sendinput`、`fake` | 第 12 节 |
| Sensor | `screen`、`uia`、`ocr`、`cursor`、`capture:<名>` | 第 12 节 |
| Skill | `<id>@<version>` | 第 5 节 |
| Run | `run_<YYYYMMDD-HHMMSS>_<4 位随机>` | 一次运行 |
| Step | 程序内的 `id` | 轨迹与补丁用它引用 |
| Trace | 与 Run 同号 | 第 8 节 |

目标的能力清单：

```json
{
  "id": "local", "os": "windows",
  "displays": [{"id": 0, "x": 0, "y": 0, "w": 2560, "h": 1440, "scale": 1.5, "primary": true}],
  "actuator": {"driver": "stick", "device": "stick-cb1fd4",
               "caps": ["keyboard", "mouse_rel", "timeline", "physical_stop"]},
  "sensors": ["screen", "uia", "ocr", "cursor"]
}
```

- 执行器能力：`keyboard` `mouse_rel` `mouse_abs` `timeline` `unicode_text` `physical_stop` `physical_confirm` `audit`。
- 感知能力：`screen` `uia` `ocr` `cursor` `capture`。
- 合成能力 `pointing`：有 `mouse_abs`，或者同时有 `mouse_rel` 和 `cursor`（第 3 节）。只用于 `requires` 的比对。
- 程序的 `requires` 与能力清单比对，缺了就拒绝启动（`missing_caps`）。
- `unicode_text` 不来自固件：目标上有本机服务时，由 L2 走剪贴板提供（10.4）。

## 3. 坐标与时间

**坐标分三种：**

- **屏幕坐标**：虚拟桌面的物理像素，主显示器左上角为 (0, 0)，可以为负。平台内部和 API 一律使用它。
- **图像坐标**：截图里的像素。截图可能缩放、裁剪，返回时附 `space: {"x", "y", "scale"}`，换算公式为 `屏幕 = space.xy + 图像 / scale`。
- **设备坐标**：HID 绝对坐标 0–32767，或相对计数。只在执行器驱动内部使用。

**指向方式：**

- 有 `mouse_abs`：一次到位。
- 只有 `mouse_rel` 且有 `cursor`：用光标位置闭环逼近（现有 `stick_sdk.pointing` 的做法，要求设备插在本机）。
- 两者都没有：不支持按坐标操作（`no_pointing`），只能用键盘。

**时间：**

- 单位毫秒，运行时用单调时钟。
- 轨迹同时记 `t`（距 Run 开始）和 `wall`（Unix 毫秒）。

## 4. 定位器

定位器描述「操作哪个东西」，不写死坐标。结构以 `docs/ir-schema.json` 的 `locator` 为准，本节讲语义。

### 4.1 策略

一个定位器对象**只用一种策略**。几种策略要组合时，用 `any`（依次尝试）或范围（`scope`）。

| 策略 | 写法 | 需要 |
|---|---|---|
| `uia` | `{"id", "role", "class", "name", "name_match"}`，至少写一项；同一个 `uia` 里的各项都是同一元素的属性，必须同时满足 | uia |
| `text` | `{"text": "保存", "source": "ocr\|uia", "match": "exact\|contains\|regex"}`；`source` 必填，`match` 默认 `exact` | ocr 或 uia |
| `image` | `{"image": "save.png", "threshold": 0.9}`；文件在技能的 `assets/` 里 | screen |
| `point` | `{"point": [x, y]}`：屏幕坐标，兜底用 | pointing |
| `ref` | `{"ref": "row"}`：引用 `for_each` 的当前项（5.8） | — |
| `any` | 定位器数组，按顺序尝试，第一个命中的生效 | 各成员的并集 |

- `uia.role` 用 UI Automation ControlType 的小写名：`button` `edit` `document` `window` `list` `listitem` `dataitem` `menuitem` `checkbox` `tab` `tabitem` `text` 等。对话框也是 `window`。
- `text` 的 `source: "uia"` 指在范围内找 Name 匹配的元素；`source: "ocr"` 指在范围的画面里找匹配的文字。两种来源可能得出不同结果，所以必须写明。
- 以后可以扩展 `dom` 策略（经 Chrome 调试协议定位网页元素）。

### 4.2 修饰

以下键可以和任一策略或 `any` 一起用：

| 键 | 说明 |
|---|---|
| `scope` | 范围：`{"window": {"process", "title", "title_match"}, "within": 定位器}`，两项可以都写；`any` 的成员可以有自己的 `scope`，与外层的范围取交集 |
| `near` | `{"of": 定位器, "dir": "right\|left\|above\|below", "max": 像素}`：在另一个目标的某一侧，距离不超过 `max` |
| `nth` | 有多个匹配时取第几个（从 0 起）；不写就要求唯一 |
| `offset` | 操作点在框内的位置，比例 `[fx, fy]`，默认 `[0.5, 0.5]`（中心） |
| `offset_px` | 在 `offset` 的基础上再偏移 `[dx, dy]` 像素 |
| `check` | 动作前的可操作检查（4.4）；默认四项全开，`[]` 表示不检查 |
| `label` | 给人看的名字，显示在积木上，不参与定位 |
| `snapshot` | 录制时的截图（`assets/` 里的文件名），积木缩略图用，不参与定位 |

```json
{
  "scope": {"window": {"process": "notepad.exe"}},
  "any": [
    {"uia": {"id": "1"}},
    {"uia": {"role": "button", "name": "保存"}},
    {"text": "保存", "source": "ocr"},
    {"image": "save.png", "threshold": 0.9}
  ],
  "label": "保存按钮",
  "snapshot": "save-full.png"
}
```

### 4.3 稳定性顺序与降级命中

`any` 按稳定性从高到低排列，录制器自动按这个顺序生成：

1. `uia.id`（AutomationId）：不随界面语言和布局变化
2. `uia.role` + `uia.class`
3. `uia.name`：随界面语言变化，同一个按钮中文叫「保存」、英文叫「Save」
4. `text`
5. `image`
6. `point`

命中的不是第一项时，叫**降级命中**：解析结果带 `rank` 和 `degraded: true`，记进轨迹。`trace.compile` 据此建议更新定位器，例如把失效的项换掉、调整顺序。这是自愈的起点。降级命中不算失败，不触发 `on_fail`。

### 4.4 可操作检查

找到不等于能操作。动作类步骤（`click` `type` `move` `drag` `scroll`）在定位之后、动作之前检查：

| 项 | 条件 | 需要 |
|---|---|---|
| `visible` | 框在某个显示器内、面积大于 0，所在窗口没有最小化 | — |
| `enabled` | 元素的 IsEnabled 为真；不是 uia 策略命中时跳过 | uia |
| `stable` | 连续两次观察（间隔约 100 ms）框的位置和大小不变 | — |
| `hittable` | 操作点反查到的元素（ElementFromPoint）就是它或它的子元素；不是 uia 策略命中时跳过 | uia |

检查不通过就继续等，直到 `timeout_ms`；到时还不通过，报 `not_actionable`，`message` 写明是哪一项。`wait_for`、`read` 只定位，不做检查。

### 4.5 解析过程与结果

1. 按 `scope.window` 找窗口；`scope.within` 先解析，取它的框。
2. 在范围内按策略查找；`any` 逐项尝试。
3. 用 `near`、`nth` 过滤。
4. 匹配数为 0：在 `timeout_ms` 内继续观察；到时报 `not_found`。匹配数大于 1 且没写 `nth`：报 `ambiguous`，带回候选。
5. 动作类步骤再做可操作检查（4.4）。

```json
{"ok": true, "box": [812, 430, 76, 28], "point": [850, 444], "by": "uia", "rank": 0,
 "degraded": false, "confidence": 1.0, "count": 1, "ms": 12}
```

- `box` 和 `point`（操作点）都是屏幕坐标。
- 同一帧画面、同一棵元素树，解析结果必须相同。候选和得分都记进轨迹。
- `image` 的置信度低于 `threshold`，按没有匹配处理。

### 4.6 性能与坐标

- **范围必须写。** 在整棵元素树里找，Chrome、Electron 这类程序一次可能几百毫秒；全屏 OCR 约 100–500 ms（估计）。录制器自动带上 `scope.window`；没有 `scope.window` 的定位器，`skill.validate` 给警告。
- 运行时按窗口缓存元素树，窗口有结构变化事件时作废。
- OCR 和找图只在范围的框内做。
- L2 进程开启 Per-Monitor DPI 感知（v2），否则元素树给的坐标在缩放屏幕上会错位。

### 4.7 录制生成

定位器以录制为主，手写只用来微调。人在目标上点一下，录制器记下这个元素的全部特征：AutomationId、角色、类名、名称、元素路径、OCR 文字、截图裁切、相对邻近元素的位置。然后按 4.3 的顺序生成 `any` 链，加上 `scope.window`、`label`、`snapshot`。

- 只保留在当前画面里能唯一命中的项；不唯一的项自动加 `near` 或 `nth`，还不行就丢掉。
- 录制器放在第 15 节的包 C，P1 交付最小版本：点一下生成一个定位器。

## 5. 程序表示（IR）

结构以 `docs/ir-schema.json` 为准，本节讲语义。IR 只用 JSON，不另设文本写法：人通过积木看和改，Agent 直接读写 JSON。

### 5.1 技能包

```
skills/<id>/
  skill.json    程序
  assets/       模板图、录制截图等资源
  tests/        可选：用例（参数 + 预期结果）
```

### 5.2 顶层字段

| 字段 | 必须 | 说明 |
|---|---|---|
| `ir` | 是 | 格式版本，当前为 1 |
| `id` | 是 | `[a-z0-9_-]{1,48}` |
| `name` | 是 | 显示名 |
| `version` | 是 | 语义化版本，如 `0.1.0` |
| `description` | 否 | 说明 |
| `params` | 否 | 参数，见 5.3 |
| `defaults` | 否 | 步骤的默认值：`timeout_ms`（默认 10000）、`humanize`（默认 true）、`wpm`（默认 55）、`check` |
| `requires` | 否 | 需要的能力；可以省略，由 `skill.validate` 推断。写了就与推断结果取并集 |
| `handlers` | 否 | 意外处理，见 5.7 |
| `on_fail` | 否 | 默认的失败处理链，见第 7 节；默认 `["abort"]` |
| `steps` | 是 | 步骤数组，至少一步 |
| `returns` | 否 | `{名: 值}`，运行结束后返回给调用方 |

`pointing` 是推断用的合成能力：目标有 `mouse_abs`，或者同时有 `mouse_rel` 和 `cursor`，就算满足（第 3 节）。

### 5.3 参数

`params` 是 `{名: 定义}`，名字是 `[a-z_][a-z0-9_]{0,31}`。

| 字段 | 说明 |
|---|---|
| `type` | `string` `int` `number` `bool` `enum` `secret` |
| `default` | 默认值；不写就是必填参数；`secret` 不能有默认值 |
| `desc` | 说明 |
| `enum` | `type` 为 `enum` 时的可选值 |
| `min` `max` | `int`、`number` 的范围 |

`secret`（账号、密码之类）的规则：

- 轨迹、事件、错误信息里一律显示为 `***`，不出现在发给模型的任何内容里。
- 只能整个用作 `type` 的 `text`（即 `"${pw}"`），不能拼接、比较、取长度、作为返回值。违反规则的写法，`skill.validate` 直接报错。
- 打字只走 HID 按键，不走剪贴板；值里有非 ASCII 字符就报 `secret_not_ascii`。
- 输入密码那一步的截图照常保存。密码框本身显示圆点；需要更严格时，用策略的 `redact` 遮挡。

### 5.4 步骤

公共字段：

| 字段 | 说明 |
|---|---|
| `id` | 程序内唯一，`[a-z][a-z0-9_-]{0,47}`；轨迹、补丁、表达式都用它引用 |
| `do` | 步骤类型 |
| `expect` | 后置条件：在 `timeout_ms` 内等它成立，不成立报 `expect_failed`；`timeout_ms: 0` 表示只检查一次 |
| `timeout_ms` | 定位、可操作检查与 `expect` 的等待上限，覆盖 `defaults` |
| `retry` | 重试次数，默认 0；每次重试都重新定位 |
| `on_fail` | 覆盖程序级的失败处理链 |
| `confirm` | 执行前需要人确认，值是显示给人看的一句话（9.2） |
| `note` | 说明文字，显示在积木上 |
| `idempotent` | 重复执行是否安全，默认 false；为将来的续跑预留，P1 不使用 |

动作、等待、读取、数据类步骤的参数放在 `args` 里；控制类步骤的结构字段（`cond` `then` `else` `body` 等）放在步骤顶层，对应积木里嵌套的语句槽。

| 类别 | `do` | 字段 |
|---|---|---|
| 动作 | `click` | `target`（必填）；`args`：`button`（`left` 默认 / `right` / `middle`）、`count`（1 或 2） |
| | `type` | `target`（可选：先点一下它再输入）；`args`：`text`（必填）、`clear`（先全选再输入）、`humanize`、`wpm` |
| | `key` | `args.keys`（必填）：一个组合，如 `"ctrl+s"`；或一组，依次按下 |
| | `move` | `target`（必填）；`args`：`humanize` |
| | `drag` | `target`（必填，起点）；`args`：`to`（定位器，必填）、`button` |
| | `scroll` | `target`（可选：先移过去）；`args`：`dy` `dx`（格数，向上 / 向右为正） |
| | `timeline` | `args.file`：直接发送原始时间线（esp-stick interfaces.md 第 8 节格式），文件在 `assets/` |
| 等待 | `wait` | `args.ms`：0–600000 |
| | `wait_for` | `target`（必填）；`args.state`：`appear`（默认）`disappear` `change`（范围内画面变化） |
| 读取 | `read` | `target`（必填）；`args`：`prop`（`text` `box` `exists` `count`）、`as`（存进哪个变量） |
| 数据 | `set` | `args`：`var` `value` |
| | `call` | `args`：`skill`（`id` 或 `id@version`）、`params`、`as`（存放返回值） |
| | `fail` | `args.message` |
| 断言 | `expect` | `args.cond`：单独的检查点，常用于测试；不成立报 `expect_failed` |
| 控制 | `if` | `cond` `then` `else`（后两项是步骤数组，`else` 可省） |
| | `repeat` | `body`，加上 `times`；或者 `while`（条件）加 `max`（上限，必填） |
| | `for_each` | `in` `as` `body`，见 5.8 |

### 5.5 值与表达式

边界：**IR 里没有不透明的代码。** 有了 `repeat while` 和 `set`，IR 本身就是图灵完备的，所以「小」不是目的。目的是让 `requires`、所有定位器、所有可能发出的按键都能在运行前静态列出来，策略检查（禁用组合键、需要确认的动作）在运行前就能完成。

**值**可以是字面量（字符串、数字、布尔、null、数组），也可以是运算对象：

| 写法 | 结果 |
|---|---|
| `"${name}"` | 整个字符串只有一个引用时，保留原类型（数字还是数字） |
| `"第 ${n} 行"` | 嵌在文字里时，转成字符串再拼接 |
| `{"add": [a, b]}` `{"sub": [a, b]}` | 数字运算 |
| `{"concat": [a, b, ...]}` | 字符串拼接 |
| `{"len": a}` | 字符串或数组的长度 |

引用的来源：参数、`set` / `read` / `call` 产生的变量、步骤结果 `${steps.<id>.<字段>}`（字段有 `ms`，`read` 步骤另有 `value`）。引用了没有定义的名字，`skill.validate` 报错。变量作用域是整次运行；被 `call` 的技能有自己的作用域，只经 `params` 和 `returns` 交换数据。

**条件**：

| 写法 | 成立条件 |
|---|---|
| `true` / `false` / `"${flag}"` | 布尔值 |
| `{"exists": 定位器}` | 能定位到（只定位，不等待，不做可操作检查） |
| `{"not": c}` `{"and": [..]}` `{"or": [..]}` | 逻辑运算 |
| `{"eq": [a, b]}` `{"ne": [a, b]}` `{"lt": [a, b]}` `{"gt": [a, b]}` | 比较 |
| `{"match": [a, "正则"]}` | 字符串匹配 |

`expect` 和 `wait_for` 会反复求值，直到成立或超时；`if` 和 `repeat while` 只在当时求值一次。

### 5.6 示例：记事本另存为

```json
{
  "ir": 1, "id": "notepad-save-as", "name": "记事本另存为", "version": "0.1.0",
  "params": {"path": {"type": "string", "desc": "保存路径"}},
  "defaults": {"timeout_ms": 8000},
  "on_fail": ["retry:1", "client"],
  "steps": [
    {"id": "focus", "do": "click",
     "target": {"scope": {"window": {"process": "notepad.exe"}},
                "any": [{"uia": {"role": "document"}}, {"uia": {"role": "edit"}}],
                "label": "编辑区"}},
    {"id": "open", "do": "key", "args": {"keys": "ctrl+shift+s"},
     "expect": {"exists": {"scope": {"window": {"process": "notepad.exe"}},
                           "uia": {"role": "window", "name": "另存为"}}}},
    {"id": "name", "do": "type",
     "target": {"scope": {"window": {"process": "notepad.exe"},
                          "within": {"uia": {"role": "window", "name": "另存为"}}},
                "any": [{"uia": {"id": "1001"}}, {"uia": {"role": "edit", "name": "文件名:"}}],
                "label": "文件名"},
     "args": {"text": "${path}", "clear": true}},
    {"id": "save", "do": "key", "args": {"keys": "enter"},
     "expect": {"not": {"exists": {"scope": {"window": {"process": "notepad.exe"}},
                                   "uia": {"role": "window", "name": "另存为"}}}}}
  ]
}
```

`requires` 省略，推断为 `keyboard`、`pointing`、`uia`。`path` 里有非 ASCII 字符时还需要 `unicode_text`，这在运行开始前按实际参数检查。

### 5.7 意外处理（handlers）

更新提示、「是否保存」、网络错误这类意外弹窗，是脚本失效最常见的原因。等到一步失败才处理就晚了，所以在技能顶层声明：

```json
"handlers": [
  {"id": "update-later",
   "when": {"exists": {"scope": {"window": {"title": "发现新版本", "title_match": "contains"}},
                       "uia": {"role": "button", "name": "稍后"}}},
   "steps": [{"id": "later", "do": "click",
              "target": {"scope": {"window": {"title": "发现新版本", "title_match": "contains"}},
                         "uia": {"role": "button", "name": "稍后"}}}],
   "max": 3}
]
```

- 每一步定位之前，以及等待（定位、`expect`、`wait_for`）的每一轮观察之后，按顺序检查各个 `when`（只检查一次，不等待）。命中就先执行它的 `steps`，再继续原来的步骤或等待。
- `max`：同一次运行里最多处理几次，默认 5；超过就报 `handler_limit`，避免死循环。
- 处理步骤里不再触发 handlers。
- 每次命中都记进轨迹（`handler` 事件）。
- 被 `call` 的技能先用自己的 handlers，再用调用方的。

### 5.8 遍历与延迟定位

遍历不保存元素句柄，因为界面一刷新句柄就失效了。`for_each` 遍历的是「定位器 + 序号」，每一轮都重新定位：

```json
{"id": "rows", "do": "for_each",
 "in": {"all": {"scope": {"window": {"title": "订单", "title_match": "contains"}},
                "uia": {"role": "dataitem"}}},
 "as": "row",
 "body": [
   {"id": "status", "do": "read", "args": {"prop": "text", "as": "st"},
    "target": {"scope": {"within": {"ref": "row"}}, "uia": {"role": "text"}, "nth": 2}},
   {"id": "pick", "do": "if", "cond": {"eq": ["${st}", "待发货"]},
    "then": [{"id": "tick", "do": "click",
              "target": {"scope": {"within": {"ref": "row"}}, "uia": {"role": "checkbox"}}}]}
 ]}
```

- `in` 可以是 `{"all": 定位器}`，也可以是值数组（如参数传来的一组字符串）。
- 遍历定位器时，开始前先数一次匹配数 N，之后第 i 轮的 `{"ref": "row"}` 展开为「原定位器 + `nth: i`」，用到时才解析。
- 遍历过程中匹配数变了（比如行被删除），不报错，按新的序号继续。需要严格时，在 `body` 里加 `expect` 检查。
- 遍历值数组时，`${row}` 就是当前值。

### 5.9 与积木的对应

- 每种 `do` 对应一类积木；控制类步骤的 `then` `else` `body` 是积木里的语句槽。
- 定位器是积木上的「目标」槽，显示 `label` 和 `snapshot` 缩略图，点开可以编辑 `any` 链。
- `expect` 是积木上的「直到」槽。
- 只存 IR，不存 Blockly 的工作区 JSON。积木做不了的事，IR 里也不能有，反过来也一样。由包 F 的往返测试保证。

### 5.10 静态检查（`skill.validate`）

| 检查 | 级别 |
|---|---|
| 符合 `docs/ir-schema.json` | 错误 |
| 步骤与 handler 的 `id` 唯一；引用的变量、步骤、`ref` 都有定义 | 错误 |
| `secret` 只用作 `type` 的整段 `text` | 错误 |
| `repeat while` 带 `max` | 错误（schema 保证） |
| 定位器里引用的 `image`、`snapshot`、`timeline` 文件在 `assets/` 里 | 错误 |
| 推断 `requires`：各步骤和定位器需要的能力 | 输出 |
| 列出所有可能发出的按键组合，与策略的 `deny_keys` 比对 | 错误 |
| 定位器没有 `scope.window` | 警告 |
| `any` 的顺序不符合 4.3 的稳定性顺序 | 警告 |

### 5.11 续跑（预留）

运行中断后从某一步续跑，P1 不做。预留 `run.start` 的 `resume_from`（步骤 `id`）和步骤的 `idempotent` 字段：将来续跑时，从 `resume_from` 往前最近一个 `idempotent: true` 的步骤开始执行。

## 6. 执行器语义

### 6.1 一步的流程

1. **前置**：检查 handlers（5.7）；检查策略；带 `confirm` 的步骤先等确认。
2. **定位**：解析 `target`，等到它出现并通过可操作检查（4.4），最长 `timeout_ms`。
3. **动作**：转换成执行器动作（坐标换算、拟人规划）后提交。
4. **发完**：等执行器报告这批已经发完。
5. **校验**：等 `expect` 成立。
6. **记录**：每个阶段都写进轨迹。

失败时先按 `retry` 重试，用完再交给 `on_fail`。

### 6.2 合批

相邻的动作步骤，只要后一步不需要新的画面（没有 `target`，或者 `target` 和前一步相同），而且前一步没有 `expect`，就合成一次提交，由设备计时。

- 例子：`key` → `type` → `key` 合成一批。
- 带 `confirm` 的步骤单独成批。
- 合批只减少往返次数，不改变语义。

### 6.3 输入状态安全

- Run 结束时（成功、失败、取消、急停），运行时一定补发「松开全部键与鼠标键」。
- 运行期间自动续期解锁窗口（剩余不到 15 秒就续到 60 秒，数值待定）。
- 任何客户端都能调 `stop`：驱动急停，所有 Run 以 `stopped` 结束。
- 设备上按 BOOT 急停时，驱动上报，Run 以 `stopped` 结束（why `boot`），不自动重试。

### 6.4 Run 状态

```
queued → running ⇄ waiting_confirm / resolving → passed | failed | stopped | cancelled
```

同一个目标同一时间只执行一个 Run，因为输入是独占的，其余的排队。

### 6.5 错误码

| 码 | 含义 |
|---|---|
| `not_found` `ambiguous` | 定位失败 |
| `not_actionable` | 找到了，但可操作检查没通过（4.4） |
| `timeout` `expect_failed` | 等待超时、后置条件不成立 |
| `handler_limit` | 意外处理超过次数上限（5.7） |
| `secret_not_ascii` | `secret` 参数含非 ASCII 字符（5.3） |
| `bad_params` | 运行参数缺失、类型或范围不对 |
| `missing_caps` `no_pointing` | 目标缺少所需能力 |
| `policy_denied` | 被策略拒绝 |
| `confirm_rejected` | 人拒绝或确认超时 |
| `stopped` | 急停 |
| `locked` `not_mounted` `queue_full` | 来自 L1 |
| `driver_error` | 其它驱动错误 |

## 7. 失败处理（Resolver）

一步失败后，按 `on_fail` 链依次交给处理器。

处理器拿到的输入：Run、步骤、错误、最新的观察（截图、元素树摘要）、最近几步的轨迹。

它返回以下决定之一：

| 决定 | 含义 |
|---|---|
| `retry` | 重做本步，可以附一个新的定位器 |
| `replace` | 用一组新步骤代替本步，只在本次运行生效 |
| `skip` | 跳过本步 |
| `abort` | 终止运行，附原因 |
| `ask_human` | 转给人处理 |

内置处理器：

- `retry:N`：重试 N 次。
- `abort`：终止运行，这是默认值。
- `human`：在积木编辑器里，或用设备屏幕提示人来处理。
- `client`：Run 暂停在 `resolving` 状态，发出事件，由调用方调用 `run.resolve` 给出决定。
- `skill:<id>`：调用一个备用技能。

**Agent 怎么接进来：** Agent 通过 MCP 调用平台时就是调用方，所以用 `client` 处理器即可。L2 本身不调用模型：Agent 在工具结果里看到「这一步需要处理」和当前截图，再调用 `resolve`。L2 内置模型处理器的需求待定（待定 11）。

**写回技能：**

- 处理器给出的 `replace` 和新定位器都记在轨迹里。
- Run 结束后，`trace.compile` 生成技能补丁（IR diff），**人批准后**才写成技能的新版本。平台不会自动修改技能。
- `trace.compile` 也能把一次纯即席的运行（第 11 节 `act`）整理成技能草稿。

## 8. 轨迹

```
out/traces/<run_id>/
  trace.jsonl   每行一个事件
  frames/       截图：每步定位前一张、动作后一张
  skill.json    运行时技能的快照
```

每个事件都有 `{"t": 毫秒, "wall": Unix 毫秒, "ev": 类型, "step": 步骤 id}`，另带：

| `ev` | 字段 |
|---|---|
| `run_start` | `skill` `version` `params` `target` |
| `observe` | `frame` `ms` |
| `locate` | `target` `result`（含 `rank` `degraded`）`candidates` |
| `check` | `item`（4.4 的哪一项）`ok` |
| `handler` | `handler`（id）`count` |
| `act` | `driver` `actions`（摘要）`seq` |
| `done` | `seq` `ms` |
| `expect` | `cond` `ok` `ms` |
| `confirm` | `text` `result` `by`（`device` 或 `soft`） |
| `resolve` | `resolver` `decision` |
| `error` | `code` `message` |
| `run_end` | `status` `ms` |

用途：

- **调试**：在时间轴上查看每一步的画面、定位过程和动作。
- **测试报告**：轨迹本身就是报告。
- **回归对比**：同一技能的两次运行，逐步对比画面和定位结果。
- **离线回放**：拿记录下来的画面重跑定位器，不用设备就能验证定位器的改动。
- **编译**：把轨迹整理成技能（第 7 节）。

截图先按策略的遮挡区域处理，再存盘或交给模型（9.1）。`secret` 参数的值在所有事件里都显示为 `***`（5.3）。

## 9. 策略与安全

### 9.1 策略

`policy.json` 分两级：用户级，以及技能级（技能级只能比用户级更严）。

| 项 | 说明 |
|---|---|
| `clients` | 每个客户端（`sdk` `mcp` `editor`）能调用哪些 API、能运行哪些技能 |
| `deny_keys` | 禁用的组合键，如 `"gui+r"`、`"ctrl+alt+delete"`。硬件键盘可以触发安全注意序列，软件注入做不到，所以这一项对硬件执行器更要紧 |
| `confirm` | 哪些动作需要确认，规则示例：`type` 的内容匹配某个正则、定位器名称含「删除」 |
| `redact` | 截图中要遮挡的窗口或区域 |
| `arm_max_s` | 单次解锁时长的上限 |

### 9.2 物理确认

- 执行器有 `physical_confirm` 能力时，`confirm` 步骤在设备上确认（10.2）。
- 没有这项能力时，在编辑器或终端里确认，轨迹记 `by: "soft"`。
- 策略可以要求某些步骤只接受设备确认，没有就拒绝运行。

### 9.3 审计

- 设备保存最近 256 批记录（10.3），作为不依赖主机的对照；L2 的轨迹是完整版。
- 来源标签由主机自报（HMAC 只认设备的一把钥），只用于对照，不能当身份。

### 9.4 L2 API 鉴权

本机上还有其它进程，所以 L2 启动时生成一个令牌，写到 `~/.stick/token`（只有当前用户可读）。客户端每次请求带 `Authorization: Bearer <令牌>`。

## 10. L0 / L1 变更提案

这一节是对硬件层（esp-stick）的提案。合入 esp-stick 的 interfaces.md 第 8 节之前，先在这里讨论；实现在 esp-stick 仓库里做。

### 10.0 已落地（硬件层 HID 执行器第二版，2026-11-30）

以 esp-stick 的 docs/interfaces.md 第 8 节为准，这里只列对 L2 有影响的：

- 使用场景定为家用本地 Wi-Fi，暂不考虑主机被攻破：不做固件硬禁键；10.2 物理确认、10.3 审计环推后。
- 时间线是唯一的执行格式，新增 op 7 `RELEASE_ALL`、op 8 `CONSUMER`（多媒体键，可按住）；JSON 接口冻结，`stick.hidtl.from_actions` 把 JSON 动作转成记录。stick 驱动只发时间线。
- 解锁是租约：到期清掉网络来源的待执行项、松开全部、上锁（`stopped.why = "lease"`）。`stick.ops.hid_play` 在执行期间自动续期；6.3 的「自动续期」由它承担，L2 只决定解锁多久。
- HTTP 处理不再等待队列（`wait` 取消），网络急停任何时候都立即生效；等执行完用 `stick.ops.hid_wait`（睡到规划结束再查 `done_seq`）。
- 批次标签 `?tag=`（填 Run 号）；`GET /v1/hid` 有 `held`（按着的键、鼠标键、多媒体码）与 `batch`（当前批次、开始时刻、进度），轨迹可直接引用。
- 传输：`stick.client` 按设备地址复用连接，设备在回复里带下一个 nonce（`X-Stick-Nonce`）。签名请求中位约 20 ms、每秒约 46 次。

### 10.1 绝对指针

- **描述符**：新增报告 ID 4。Generic Desktop / Mouse，X、Y 为绝对值，范围 0–32767，带 5 个鼠标键。
- **JSON 动作**：`{"moveto": [x, y]}`，坐标是设备坐标。
- **已落地（2026-11-30）**：时间线 op 9 `ABS_X`（不发帧）+ op 10 `MOVETO`（发帧），满 15 位精度；主机 `stick.hidtl.moveto(x, y)`。
- **实测结论（Windows）**：只映射到主显示器（副屏到不了）；像素级精度、可重复、不受鼠标加速影响；与相对移动、拖动都能配合；(0,0) 由固件改发 (0,1)。
- **对 L2 的影响**：`mouse_abs` 能力要带覆盖范围（主显示器的屏幕坐标框）。目标在主屏：一次到位；在副屏：先绝对移到主屏上最近的边缘点，再按 `mouse_rel` + `cursor` 闭环逼近；或建议用户把目标屏设为主显示器。macOS、iPad 待测（待定 5）。
- **平台侧**：执行器驱动按目标的显示器布局，把屏幕坐标换算成设备坐标。
- **待实测**：Windows 多显示器下映射到主显示器还是整个虚拟桌面；macOS、iPad 上的行为。

### 10.2 物理确认

在队列里新增一种动作：`{"confirm": {"text": "删除 23 个文件", "timeout_s": 30}}`。

- **执行到这一项**：队列暂停，设备显示确认页。`text` 最长 64 字节，用 24 号字；内置子集里没有的字靠完整字库显示。
- **按住 BOOT 满 1 秒**：批准，屏幕显示进度环，之后继续执行后面的动作。
- **不到 1 秒就松开**：拒绝，等同急停（清队列、上锁，detail `confirm_rejected`）。
- **超时**：也按拒绝处理。
- 确认页期间按 BOOT 不会触发长按进配网。
- **为什么按住才批准**：按 BOOT 在现有语义里一直是「停」。改成按住批准后，误按只会停下来，不会把操作放行。
- **代价**：确认页期间急停要等到松开才生效，最多晚 1 秒。这段时间队列暂停、没有任何输出，影响不大。
- `GET /v1/hid` 增加 `confirm` 段：`{"pending": bool, "text": .., "left_s": n, "last": "approved|rejected|timeout"}`。
- 只有网络来源可以用这个动作。Lua 应用要确认，用自己的界面就行。

### 10.3 审计环

- `POST /v1/hid` 和 `/v1/hid/timeline` 增加可选的 `tag`（不超过 32 字节，由主机自报，如 Run 号）。
- `GET /v1/hid/audit?since=N` 返回最近 256 批：`{"seq", "ms", "src": "net|app", "tag", "n", "confirm", "stopped"}`。存在 PSRAM 里。

### 10.4 文字通道（不改固件）

- `unicode_text` 由 L2 实现：在本机目标上，先保存剪贴板，写入文字，发 `ctrl+v`，再还原剪贴板。
- 零软件目标只支持 ASCII，遇到非 ASCII 报 `missing_caps`。

### 10.5 不做的事

- **设备 TLS**：内部内存不够。
- **WebSocket 通道**：一步一步操作用 HTTP 已经够了。2026-11-30 实测：复用连接、nonce 随回复下发后，一次带鉴权的请求中位约 20 ms、每秒约 46 次（esp-stick 的 docs/m2-m4.md）。这已在 `stick.client` 里实现，驱动直接用。
- **在设备上解析 IR。**

## 11. L2 API

- **传输**：JSON-RPC 2.0 over WebSocket，地址 `ws://127.0.0.1:<port>/rpc`，端口待定，鉴权见 9.4。
- **图片**：不放进 JSON。方法只返回 `frame` 编号，客户端再用 `GET http://127.0.0.1:<port>/frames/<id>.png` 取图（带同样的令牌）。
- **错误**：JSON-RPC 的 error，`data.code` 用 6.5 的错误码。

| 方法 | 参数 | 返回 |
|---|---|---|
| `target.list` / `target.get` | `id` | 能力清单（第 2 节） |
| `observe` | `target`、`region?`、`scale?`、`tree?`、`ocr?` | `{frame, space, tree?, words?}` |
| `locate` | `target`、`locator`、`timeout_ms?` | 解析结果（第 4 节） |
| `act` | `target`、`steps`（只允许动作类、`wait`、`wait_for`）、`observe_after?` | `{ok, run, ms, frame?}`：即席执行，内部也是一个 Run，同样记轨迹 |
| `run.start` | `target`、`skill`（`id@version`，或内联 IR）、`params`、`resume_from?`（预留，5.11） | `{run}` |
| `run.get` | `run` | 状态、当前步骤、最近错误 |
| `run.resolve` | `run`、`decision` | — |
| `run.cancel` | `run` | — |
| `stop` | `target?` | 急停 |
| `skill.list` / `skill.get` / `skill.save` | — | `save` 存成新版本；来源是 Agent 时只存为草稿 |
| `skill.validate` | IR | 静态检查错误、推断出的所需能力 |
| `trace.get` | `run`、`from?` | 事件 |
| `trace.compile` | `run` | 技能草稿，或技能补丁（IR diff） |
| `policy.get` | — | 当前生效的策略 |
| `record.pick` | `target` | 等人在目标上点一下，返回录制生成的定位器（4.7） |

服务端主动推送的通知：

- `run.event`：轨迹事件的实时流。
- `target.changed`：显示器布局或设备状态变了。
- `device.stopped`：设备急停。

## 12. 驱动接口（L2 内部，Python）

执行器驱动：

```python
class Actuator(Protocol):
    caps: set[str]
    def submit(self, batch: list[Action], tag: str) -> int: ...   # 返回 seq
    def wait(self, seq: int, timeout_ms: int) -> None: ...
    def stop(self, why: str) -> None: ...
    def release_all(self) -> None: ...
    def ensure_armed(self, min_left_s: int) -> None: ...
```

`Action` 是平台级的动作：`key_down` `key_up` `text` `move_rel` `move_abs`（屏幕坐标）`button` `wheel` `wait` `timeline` `confirm`。驱动负责把它们翻译成自己的格式。

| 驱动 | 说明 |
|---|---|
| `stick` | 就是意图层（`docs/sdk.md`）：计划编译成时间线、指向策略、风格（拟人）、会话、校验点；底下用硬件层的 `stick.client` / `stick.ops` / `stick.hidtl` |
| `sendinput` | Windows SendInput，用于开发和 CI。没有 `physical_*` 能力；输入带软件注入标记，到不了 UAC 安全桌面 |
| `fake` | 只记录动作，配合离线回放和单元测试 |

感知驱动：

```python
class FrameSource(Protocol):
    def grab(self, region=None) -> Frame: ...
class TreeSource(Protocol):
    def tree(self, scope=None, depth: int = 8) -> Node: ...
    def find(self, query: dict) -> list[Node]: ...
class TextSource(Protocol):
    def ocr(self, frame: Frame, region=None) -> list[Word]: ...
class CursorSource(Protocol):
    def pos(self) -> tuple[int, int]: ...
```

实现：

- `screen`：DXGI 桌面复制或 mss。
- `uia`：Windows UI Automation。
- `ocr`：引擎待定（待定 4）。
- `cursor`：GetCursorPos。
- `capture`：采集卡，放到后期。

一致性测试：

- 每个执行器驱动跑同一组用例，用 Raw Input 核对实际输入（把硬件层现有的 `stick hid-check` 推广到所有驱动）。
- 感知驱动用一套录制好的画面做回归。

## 13. 客户端

**Python SDK**：L2 API 的薄封装。

```python
from stick_sdk.client import connect

p = connect()                                   # 读令牌，连接本机 L2
t = p.target("local")
t.click({"scope": {"window": {"process": "notepad.exe"}},
         "uia": {"role": "button", "name": "保存"}})
t.type("hello")
r = p.run("notepad-save-as", path=r"C:\tmp\a.txt")
print(r.wait().status)
```

**MCP 适配器 `stick-agent`**：新建一个，和硬件层设备开发用的 `stick-mcp` 分开。本仓库现有的 `stick-sdk-mcp`（`stick_sdk_type` 等意图级工具）和它怎么合并，待定（待定 10）。

| 工具 | 说明 |
|---|---|
| `screen` | 返回缩放后的截图和 `space` |
| `locate` | 定位 |
| `act` | 执行动作，发完后返回新的截图 |
| `wait_for` | 等待画面状态 |
| `run_skill` / `list_skills` | 运行、列出技能 |
| `save_skill` | 存为草稿，等人批准 |
| `resolve` | 处理暂停在 `resolving` 的 Run |
| `stop` | 急停 |

- 坐标参数用最近一次截图的图像坐标，由适配器换算成屏幕坐标。
- 是否把每个技能单独注册成一个工具，待定（待定 3）。

**命令行**：`stick run`、`stick observe`、`stick trace` 等，和 SDK 调用同一套 API。

**积木编辑器**：

- Blockly 页面，由 L2 在 localhost 上提供。
- 只读写 IR。
- 运行时订阅 `run.event`，高亮当前正在执行的积木。

## 14. 代码位置（建议）

硬件层（仓库根目录）：Python 包 `stick`（设备客户端、`ops`、`hidtl`、命令行、`stick-mcp`），平台只调用不修改；第 10 节的固件变更在那边实现。

软件层（`sdk/`）：

```
stick_sdk/humanize.py        现有：拟人模型
stick_sdk/pointing.py        现有：相对闭环指向（原 intents.py 已删除，并入意图层）
stick_sdk/mcp_server.py      现有：stick-sdk-mcp
stick_sdk/platform/          L2
  model/                     IR 结构与校验
  locate/                    定位器解析
  exec/                      执行器、合批、失败处理
  drivers/                   stick.py sendinput.py fake.py
  sensors/                   screen.py uia.py ocr.py cursor.py
  trace/                     轨迹读写、编译
  policy/                    策略
  record/                    录制器
  api/                       JSON-RPC 服务
stick_sdk/client/            Python SDK（L2 API 的客户端）
stick_sdk/agent_mcp.py       MCP 适配器 stick-agent
stick_sdk/studio/            积木编辑器的静态页面
skills/                      技能库（用 git 管理）
docs/platform.md             本文
docs/ir-schema.json          IR 的 JSON Schema（草稿，与本文同步修订）
```

新增依赖（候选）：numpy、opencv-python-headless、websockets，以及一个 UI Automation 绑定。仍遵守 pyproject 里「发布满两周」的规则。

## 15. 实施顺序与工作包

**第 0 步：定接口（主会话做）。**

- 本文定稿。
- `docs/ir-schema.json` 定稿（草稿已有）。
- 第 10 节的变更写进 esp-stick 的 interfaces.md。
- 写好接口骨架：`platform/model/`、`drivers/base.py`、`sensors/base.py`。

**之后各包并行**，一个文件只归一个包。包 A 在 esp-stick 仓库，其余各包的路径相对本仓库的 `stick_sdk/`：

| 包 | 内容 | 只碰 | 依赖 | 怎么验 |
|---|---|---|---|---|
| A 固件 | 绝对指针、`confirm` 动作与确认页、审计环 | components/stick_hid、stick_ui（确认页）、status_map.def | 第 10 节 | Raw Input 核对绝对坐标；实机上看确认页 |
| B 执行器驱动 | `stick`（基于 `stick.client` / `stick.ops`：时间线、续期、松开全部）、`sendinput`、`fake` | platform/drivers/ | 驱动接口 | 一致性测试 |
| C 感知与定位 | `screen` `uia` `ocr` `cursor`、定位器解析、可操作检查、录制器 | platform/sensors/、platform/locate/、platform/record/ | 第 4 节 | 录制画面集；录制生成的定位器在同一画面上唯一命中 |
| D 执行器与轨迹 | IR 校验（含 5.10 静态检查）、步骤流程、合批、`expect`、handlers、遍历、失败处理、轨迹 | platform/model/、exec/、trace/、policy/ | IR Schema | 假驱动加假感知的单元测试 |
| E API 与客户端 | JSON-RPC 服务、SDK、MCP 适配器、命令行 | platform/api/、client/、agent_mcp.py | 第 11 节 | 端到端测试（假设备） |
| F 积木编辑器 | 积木定义、积木与 IR 双向转换、运行高亮 | studio/ | IR Schema、第 11 节 | IR 往返无损测试 |

集成、构建、上设备验证由主会话做。包 A 的提交进 esp-stick，其余进本仓库。

**里程碑：**

- **P1 一步循环**：`observe` / `locate` / `act`、stick 驱动、轨迹、录制器最小版本（`record.pick`），跑通 5.6 的例子。
- **P2 技能与失败处理**：`run.*`、`client` 处理器、`trace.compile`、MCP 适配器。
- **P3 积木编辑器。**
- **P4 实机上验证**：绝对指针、物理确认、审计。

## 16. 待定

1. 平台名称，以及 L2 的进程名。
2. 表达式要不要支持扩展步骤（`do: "ext:<名>"`，由 SDK 注册的宿主函数）。
3. 技能是否逐个注册成 MCP 工具（工具一多会挤占模型的上下文）。
4. OCR 引擎：Windows 自带 OCR，还是本地模型（比较中文效果和速度）。
5. 绝对指针在多显示器、macOS、iPad 上怎么映射；时间线里 12 位打包的精度够不够。
6. 确认页的交互（按住 1 秒批准、短按拒绝）在实机上是否顺手。
7. 轨迹截图的格式和保留期限；遮挡区域怎么定义。
8. 零软件目标（采集卡做眼睛）放在第几期。
9. L2 要不要也提供 stdio 传输（SDK 内嵌运行时，不起守护进程）。
10. 现有 `stick_sdk.intents` 与 `stick-sdk-mcp` 的去留：已定（2026-11-30），`intents` 并入意图层后删除，`stick-sdk-mcp` 只保留意图层工具（docs/sdk.md 第 7 节）；是否并入 `stick-agent` 待 L2 定。
11. L2 是否内置模型处理器（不经过 MCP 客户端，直接调用模型）。

已定（2026-11-30）：平台放在 esp-stick-sdk（软件层），硬件层只接收第 10 节的变更；IR 只用 JSON，不另设文本写法；定位器以录制为主、手写微调，录制器进 P1；续跑 P1 不做，只预留 `resume_from` 与 `idempotent`。
