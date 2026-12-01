---
title: 接入 AI Agent
summary: 安装 MCP 服务 stick-mcp、可用工具与推荐工作流，以及软件层 SDK stick-sdk 的定位。
group: 接入
order: 100
---

## 两层工具

| 层 | MCP 服务 | 做什么 |
|---|---|---|
| 硬件层 | `stick-mcp` | 设备状态、键盘鼠标动作、宏、监视页、截屏、应用、文件 |
| 软件层 | `stick-sdk-mcp` | 意图级操作：按屏幕坐标移动、点击、拖动、打字；前台窗口检查；执行后核对 |

硬件层只管把动作准时发出去。Agent 需要「点这个坐标」「在这个窗口里打字」时，用软件层。两者可以同时注册。

## 最快的办法

![设备网页首页的「接入 Agent」卡片](/assets/img/web/home.png "首页的「接入 Agent」卡片：复制这段话发给 Agent")

1. 浏览器打开设备网页首页，见 [设备网页](/docs/device-web)。
2. 在「接入 Agent」卡片里点「复制」，把提示语发给 Agent。
3. Agent 读取 `http://<设备地址>/llms.txt`，自己安装工具并请求配对。
4. 设备屏幕弹出配对请求时，核对数字后单击 BOOT。

`llms.txt` 由设备自己提供，里面的命令已经填好安装包的文件名。下面是同样步骤的手动做法。

## 手动安装 stick-mcp

设备自带主机工具的安装包，内含命令行 `stick` 与 MCP 服务 `stick-mcp`，版本与设备固件配套。

前提：电脑上装有 [uv](https://docs.astral.sh/uv/)，Windows 可用 `winget install astral-sh.uv`。

安装包的地址形如：

```text
http://192.168.1.50/sdk/stick-x.y.z-py3-none-any.whl
```

确切的文件名写在 `http://192.168.1.50/llms.txt` 里。下面用 `$whl` 代表它：

```powershell
$dev = "http://192.168.1.50"
$whl = "$dev/sdk/stick-x.y.z-py3-none-any.whl"
```

**1. 配对。** 命令会显示一个 4 位数字；设备屏幕出现同样的数字时，30 秒内单击 BOOT 允许。

```powershell
uvx --from $whl stick --url $dev pair --wifi --name "Claude Code"
```

密钥存进 `~/.esp-stick/secrets/devices.json`，之后不用再带。

**2. 试一下。**

```powershell
uvx --from $whl stick --url $dev info
```

**3. 注册成 MCP 服务。** 以 Claude Code 为例：

```powershell
claude mcp add stick -e STICK_URL=$dev -- uvx --from $whl stick-mcp
```

其它支持 MCP 的客户端：命令是 `uvx --from <安装包地址> stick-mcp`，环境变量 `STICK_URL` 设成设备地址，传输方式 stdio。

注册后让 Agent 先调用 `stick_info`，确认连得上。

> **注意** 设备换了 IP 地址后，安装包地址与 `STICK_URL` 都要跟着改。可以在路由器里给设备固定地址。

## 常用工具

工具与命令行命令一一对应：`stick_` 前缀，`-` 换成 `_`。结果是 JSON，看 `ok`，失败看 `error`。

| 工具 | 作用 |
|---|---|
| `stick_info`、`stick_status` | 设备信息、状态快照 |
| `stick_hid_arm` | 解锁键盘鼠标输出，租约 1–600 秒 |
| `stick_hid_send` | 发键盘鼠标动作 |
| `stick_hid_release` | 松开所有键，不上锁 |
| `stick_hid_disarm` | 急停并上锁 |
| `stick_hid` | 输出状态：是否解锁、队列、按着的键、最近一次停下的原因 |
| `stick_hid_play` | 下发时间线文件，用于精确节奏的长序列 |
| `stick_monitor` | 在设备屏幕的监视页上写明正在做什么 |
| `stick_button` | 读 BOOT 键事件，或等待用户按键确认 |
| `stick_snap` | 截取设备屏幕，直接返回图片 |
| `stick_macro_ls`、`stick_macro_get`、`stick_macro_put`、`stick_macro_select`、`stick_macro_run`、`stick_macro_stop` | 宏的管理与运行 |
| `stick_pair` | 经 Wi-Fi 申请配对，`wifi=true` |
| `stick_logs`、`stick_events` | 设备日志、应用事件 |
| `stick_push`、`stick_try`、`stick_eval` | Lua 应用的推送与调试 |
| `stick_fs_*`、`stick_sd_*` | 存储区与 TF 卡文件 |

会按键、重启、删除数据的工具带有破坏性标记，例如 `stick_hid_send`、`stick_macro_run`、`stick_sd_play`、`stick_fs_rm`、`stick_wifi_forget`。构建与更新固件的工具需要完整仓库，见 [自己编译固件](/docs/build)。

动作的写法：

```json
[{"tap": "S", "mods": ["ctrl"]},
 {"text": "hello"},
 {"move": [100, 0]},
 {"click": "left"},
 {"wait": 200}]
```

## 推荐工作流

1. `stick_info`：确认设备在线、运行的是内核。
2. 向用户确认前台窗口是要操作的那个。
3. `stick_monitor`：在设备屏幕上写明要做什么。
4. `stick_hid_arm`：解锁，租约取够用的最短时间。
5. `stick_hid_send`：发动作。
6. 收尾：`stick_hid_release` 只松开，或 `stick_hid_disarm` 急停并上锁。

要点：

- 精确节奏的长序列用 `stick_hid_play` 下发时间线，不要逐个动作调用。
- 很大的序列先 `stick_sd_put` 放上 TF 卡，再 `stick_sd_play` 让设备自己读卡播放。
- 可重复的固定流程写成宏，`stick_macro_put` 上传、`stick_macro_select` 设为当前，之后用户单击 BOOT 即可运行。
- 需要用户确认时，用 `stick_button` 等一次按键。

## 给 Agent 的规矩

这些规矩写在设备的 `llms.txt` 里，Agent 应当遵守；你也应当知道。

- 按键会打进**当前在前台的窗口**。发任何按键前，先向用户确认前台窗口。
- 输出中按下 BOOT 是急停。要告诉用户这一点。
- 只用标准 87 键，到 F12 为止。
- 键盘设备不能直接打中文。电脑的拼音输入法处于中文模式时，英文也会被截走：打字前请用户切到英文。
- 不要清 Wi-Fi。不带名字的 `wifi-forget` 会让设备离线，Agent 自己恢复不了。
- 键盘鼠标工具只在用户要求时使用。

## 不装工具

Agent 也可以直接调 HTTP 接口：申请配对、签名、解锁、发动作。步骤与示例代码在设备的 `llms.txt` 里，协议见 [HTTP 接口](/docs/http-api)。

## 软件层 SDK

`stick-sdk` 建在硬件层之上，只按屏幕坐标操作：

- **计划**：Agent 交一份 JSON 计划，SDK 编译成时间线，一批下发。
- **指向**：主显示器上用绝对指针一次到位；副屏在设备插在本机时闭环逼近。
- **巡检**：计划可以声明前提，如「目标窗口必须在前台」「所有点必须落在目标窗口里」。开始前检查，执行期间定时再查，不满足立即急停。
- **风格**：默认精确快速；可选拟人，包括按键时长、字符间隔、鼠标轨迹。
- **核对**：执行期间在电脑端只收这台设备的原始输入，结束后与计划逐项比对。只在 Windows、设备插在本机时有效。
- **会话**：自动解锁、执行中续期；结束时一定松开全部并上锁。

MCP 工具：

| 工具 | 说明 |
|---|---|
| `screen` | 只读：显示器、前台窗口、光标 |
| `windows` | 只读：可见的顶层窗口，可按类名、进程、标题过滤 |
| `run_plan` | 执行一份计划。`dry_run` 只编译不执行；`verify` 带回核对结论 |
| `move_to`、`click_at`、`drag_path`、`type_text`、`press_keys`、`scroll` | 单步操作，只适合一两步的简单任务 |
| `stop` | 立即急停 |

推荐流程：

1. `screen` / `windows` 看清目标窗口。
2. 组一份计划：`guard` 写上前提，坐标用 `frame` 绑到目标窗口的客户区。
3. 可先带 `"dry_run": true` 看规划时长，坏计划先报出来。
4. `run_plan` 执行；需要确认时加 `"verify": true`。
5. 看结果里的光标位置与核对结论。

一份计划的样子：

```json
{"plan": 1,
 "guard": {"foreground": {"class": "Notepad"}},
 "frame": {"window": {"class": "Notepad"}, "area": "client", "units": [100, 100], "fit": "stretch"},
 "verify": true,
 "steps": [{"do": "click", "at": [50, 50]},
           {"do": "type", "text": "hello\n", "style": {"kind": "human", "wpm": 60}},
           {"do": "key", "keys": "ctrl+end"}]}
```

安装：SDK 目前从仓库运行，设备上不带它的安装包。

```powershell
git clone https://github.com/kk8o/keyling C:\Projects\keyling
cd C:\Projects\keyling\sdk
uv sync
uv run stick-sdk screen
```

仓库根目录的 `.mcp.json` 已注册 `stick` 与 `stick-sdk` 两个服务，在仓库目录里打开支持 MCP 的 Agent 即可使用。SDK 读取的是运行它的那台电脑的显示器与窗口，所以应当运行在插着设备的那台电脑上。读取显示器与窗口目前只有 Windows 的实现。

完整说明见 GitHub 上的 [sdk/README.md](https://github.com/kk8o/keyling/blob/main/sdk/README.md)。
