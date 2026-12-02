---
title: Lua 应用
summary: 设备上的 Lua 应用是什么、最小示例、清单、推送与调试方法，以及运行限制。
group: develop
order: 200
---

## 是什么

应用是跑在设备内核里的 Lua 5.4 程序：独占屏幕的应用区，响应 BOOT 键、定时器与主机消息，也能把设备当键盘鼠标用。宏播放器就是一个应用。

- 应用存在设备存储区里，推送后热加载，不重启设备，不编译固件。
- 同一时间只运行一个应用。没有应用时屏幕显示主页。
- 写应用只需要命令行 `stick` 与一台已配对的设备，见 [命令行 stick](/docs/cli)。

完整的 API 参考在 GitHub 上：[docs/lua.md](https://github.com/kk8o/keyling/blob/main/docs/lua.md)。本页是概要。

## 最小示例

一个计数器：屏幕中间显示数字，单击 BOOT 加一。

目录结构：

```text
hello/
  manifest.json
  main.lua
```

`manifest.json`：

```json
{"id": "hello", "name": "计数器", "version": "0.1.0"}
```

`main.lua`：

```lua
local n = 0
local lbl = ui.label({text = "0", font = 48, align = "center"})

button.on(function(ev)
  if ev == "click" then
    n = n + 1
    lbl:set({text = tostring(n)})
    app.emit({count = n})
  end
end)
```

推送并启动：

```powershell
stick push hello
```

命令带回启动结果、最近的日志与应用发出的事件。`stick snap` 截屏看效果。

## 清单

| 字段 | 必须 | 说明 |
|---|---|---|
| `id` | 是 | 应用编号：小写字母、数字、`_`、`-`，1–24 个字符；必须等于目录名 |
| `name` | 否 | 显示名 |
| `version` | 否 | 版本字符串 |
| `main` | 否 | 入口文件，省略为 `main.lua` |
| `perms` | 否 | 权限数组。目前只有 `"hid"` |

## 运行模型

- 应用的全部代码在一个任务里串行执行：顶层、定时器回调、按键回调、消息回调。回调不会并发，不需要锁。
- 顶层跑完后应用继续运行，靠回调做事。没有 `sleep`，要等待就用 `timer.after`。
- 回调里出错时，应用进入出错状态：定时器全停，界面保留原样，屏幕提示「应用出错」。重新启动应用才恢复。

| 限制 | 值 |
|---|---|
| 顶层代码 | 1000 毫秒 |
| 每次回调 | 200 毫秒 |
| 内存 | 2 MB |
| 定时器 | 同时 32 个；周期不小于 10 毫秒 |
| 单个 `.lua` 文件 | 256 KB |

沙盒：可用 `string`、`table`、`math`、`utf8`、`coroutine` 等标准库；没有 `io`、`os`、`debug`、`package`。`require(name)` 只从应用自己的目录读 `<name>.lua`。

## 模块

| 模块 | 用途 |
|---|---|
| `sys` | 设备编号、版本、运行时长、时间与日期、内存 |
| `log` | 日志；`print` 等同 `log.i` |
| `timer` | 一次性与周期定时器 |
| `button` | 订阅 BOOT 键：`down` `up` `click` `double` `long` |
| `app` | 收主机消息、向主机发事件、停止前的回调 |
| `kv` | 每个应用一份键值表，重启后还在 |
| `fs` | 应用自己数据目录里的文件 |
| `sd` | 应用在 TF 卡上的目录 |
| `json` | 编码与解码 |
| `hid` | 键盘鼠标输出，需要 `hid` 权限 |
| `ui` | 界面：盒子、标签、进度条、弧、线、二维码、图片、动画 |
| `monitor` | 设置监视页显示的名字、状态、步数与进度，见 [监视页](/docs/hardware#监视页) |

界面要点：

- 应用区 320×148，原点在左上角。应用在前台时顶部 24 像素是系统状态栏，应用画不到。
- 字号只有四档：20、24、32、48。
- 内置字库只含系统界面用到的字；显示任意中文要在设备上装完整字库，否则缺的字显示成方框。

## 键盘鼠标输出

清单的 `perms` 里写上 `"hid"`，应用启动时自动获得输出能力，不需要解锁；应用停止时设备清掉它的队列并松开全部。

```json
{"id": "f13", "name": "按键", "perms": ["hid"]}
```

```lua
button.on(function(ev)
  if ev == "click" and hid.ready() then
    hid.tap("F13", {"ctrl"})
  end
end)
```

- 动作入队即返回，按顺序发出。动作之间要停顿用 `hid.wait`。
- 要逐帧控制节奏，用 `hid.play` 提交时间线；大的时间线文件放 TF 卡，用 `hid.play_file` 播放。
- 输出期间按 BOOT 是急停：清队列、松开全部、暂停应用的输出。回调的第二个参数 `stop` 为真表示这一按是急停。恢复由人长按 BOOT 约 1 秒，或重启应用。单击、双击也能恢复，这一手势随后照常交给 `button.on`，所以单击既恢复又算一次单击。`hid.paused()` 判断应用的输出是否被暂停；别把会发键的动作绑在 `long` 上。
- 被拒绝时抛错：`locked`、`not_mounted`、`queue_full`、`bad_action`。

> **警告** 带 `hid` 权限的应用会真的往电脑上按键。调试时先用 F13–F24 这类一般没有程序响应的键。

## 调试

| 命令 | 用途 |
|---|---|
| `stick try main.lua` | 作为临时应用推上去跑几秒，带回事件、日志、截屏。改一行试一次，最快 |
| `stick try -e <代码>` | 直接给一段代码 |
| `stick push <目录>` | 正式安装并启动 |
| `stick eval <代码>` | 在正在运行的应用里执行一段代码，查看变量、调用函数 |
| `stick events -f` | 跟踪 `app.emit` 发出的事件 |
| `stick logs` | 系统日志；应用日志的标签是 `app:<应用编号>` |
| `stick snap` | 截屏 |
| `stick ui` | 应用区的对象树：类型、坐标、尺寸、文本 |
| `stick msg <JSON>` | 给应用的 `app.on_message` 发消息 |

推荐流程：`stick try` 验证想法 → 写进应用目录 → `stick push` → `stick snap` 看效果 → `stick events -f` 与 `stick logs` 看行为 → `stick eval` 查状态。

Windows PowerShell 5.1 传参数给外部程序时会丢掉双引号。`eval` 与 `msg` 可用 `-` 从标准输入读，或 `"@文件"` 从文件读；`try` 直接给 `.lua` 文件最省事。

Agent 用同名的 MCP 工具做同样的事：`stick_push`、`stick_try`、`stick_eval`、`stick_snap`。

## 管理

| 命令 | 作用 |
|---|---|
| `stick apps` | 应用列表与运行状态 |
| `stick start <应用编号>` / `stick stop` | 启动 / 停止 |
| `stick auto <应用编号>` / `stick auto --off` | 设置 / 取消开机自动启动 |
| `stick rm-app <应用编号>` | 删除应用；它的数据目录保留 |

自动启动的应用如果连续 3 次在启动后 10 秒内出错，会被取消自动启动。

## 示例应用

![时钟应用的应用区](/assets/img/screens/real-app-clock.png "clock：数码管时钟，应用区 320×148")
![hello 应用的应用区](/assets/img/screens/real-app-hello.png "hello：计数与进度条")

仓库的 [apps/](https://github.com/kk8o/keyling/tree/main/apps) 目录里有三个应用：

| 应用 | 内容 |
|---|---|
| `hello` | 计数器：按键、持久化、事件、消息 |
| `clock` | 时钟：七段大字、日期、秒进度条 |
| `macro` | 宏播放器 |
