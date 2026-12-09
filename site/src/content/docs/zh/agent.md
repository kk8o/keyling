---
title: 接入 AI Agent
summary: 安装 MCP 服务 stick-mcp、可用工具与推荐工作流。
group: integrate
order: 100
---

## 两个 MCP 服务

`stick-mcp` 是硬件层的 MCP 服务：设备状态、键盘鼠标动作、手柄动作、宏、监视页、截屏、应用与文件。要按屏幕坐标操作窗口，另用软件层的 `stick-sdk-mcp`，见 [软件层 SDK](/docs/sdk)；两者可以同时注册。

## 最快的办法

![设备网页首页的「接入 Agent」卡片](/assets/img/web/home.png "首页的「接入 Agent」卡片：复制这段话发给 Agent")

1. 浏览器打开设备网页首页，见 [设备网页](/docs/device-web)。
2. 在「接入 Agent」卡片里点「复制」，把提示语发给 Agent。
3. Agent 读取 `http://<设备地址>/llms.txt`，自己安装工具并请求配对。
4. 设备屏幕弹出配对请求时，核对数字后单击 BOOT。

`llms.txt` 由设备自己提供（英文版 `llms.en.txt`），里面的命令已经填好安装包的文件名。下面是同样步骤的手动做法。

## 手动安装 stick-mcp

先按 [命令行 stick](/docs/cli#安装) 装好 uv，并从 `http://<设备地址>/llms.txt` 查到安装包的文件名。下面用 `$dev`、`$whl` 代表设备地址与安装包地址：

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
| `stick_hid_lock` | 用完收尾：松开所有键并上锁，不影响设备上的宏播放器 |
| `stick_hid_disarm` | 急停并上锁（会暂停设备上应用的输出，长按 BOOT 约 1 秒恢复） |
| `stick_hid` | 输出状态：是否解锁、队列、按着的键、最近一次停下的原因 |
| `stick_hid_play` | 下发时间线（文件、记录数组或动作列表），用于精确节奏的长序列 |
| `stick_usb` | 看或切 USB 模式：`hid` 键盘鼠标、`xinput` 手柄。切换会重启设备，先问用户 |
| `stick_pad_send` | 手柄模式下发手柄动作：按键、扳机、摇杆、搓招、转圈、几条轨同时做；`dry_run` 只看会展开成什么 |
| `stick_pad` | 单个手柄动作，或读电脑现在收到的手柄状态 |
| `stick_pad_check` | 逐个键回读，核对电脑真的收到了（Windows） |
| `stick_monitor` | 在设备屏幕的监视页上写明正在做什么 |
| `stick_button` | 读 BOOT 键事件，或等待用户按键确认 |
| `stick_snap` | 截取设备屏幕，直接返回图片 |
| `stick_macro_ls`、`stick_macro_get`、`stick_macro_put`、`stick_macro_select`、`stick_macro_run`、`stick_macro_stop` | 宏的管理与运行，键盘宏与手柄宏通用 |
| `stick_pair` | 经 Wi-Fi 申请配对，`wifi=true` |
| `stick_logs`、`stick_events` | 设备日志、应用事件 |
| `stick_push`、`stick_try`、`stick_eval` | Lua 应用的推送与调试 |
| `stick_fs_*`、`stick_sd_*` | 存储区与 TF 卡文件 |

会按键、重启、删除数据的工具带有破坏性标记，例如 `stick_hid_send`、`stick_macro_run`、`stick_msg`、`stick_eval`、`stick_sd_play`、`stick_reboot`、`stick_deploy`、`stick_fs_rm`、`stick_wifi_forget`。写好宏、真跑之前先用 `stick_macro_plan` 试走：报每步会发什么，不按键。构建与更新固件的工具需要完整仓库，见 [自己编译固件](/docs/build)。

动作的写法：

```json
[{"tap": "S", "mods": ["ctrl"]},
 {"text": "hello"},
 {"move": [100, 0]},
 {"click": "left"},
 {"wait": 200}]
```

手柄动作的写法（`stick_pad_send`，只在手柄模式下）。时长写数字是毫秒，写 `"4f"` 是帧；全部动作见 [宏与积木编辑器](/docs/macros#手柄宏)：

```json
[{"btn": "a"},
 {"motion": "left", "seq": "236", "hit": "x"},
 {"together": [
   [{"stick": "left", "dir": "up"}, {"wait": 2000}, {"stick": "left", "x": 0, "y": 0}],
   [{"circle": "right", "turns": 1, "dur": 2000, "r": 0.6}]]},
 {"neutral": true}]
```

## 推荐工作流

1. `stick_info`：确认设备在线、运行的是内核。
2. 向用户确认前台窗口是要操作的那个。
3. `stick_monitor`：在设备屏幕上写明要做什么。
4. `stick_hid_arm`：解锁，租约取够用的最短时间。
5. `stick_hid_send`：发动作。
6. 收尾：`stick_hid_lock` 松开并上锁。出了问题要马上停下才用 `stick_hid_disarm`（急停，会暂停宏播放器）。

要点：

- 精确节奏的长序列用 `stick_hid_play` 下发时间线，不要逐个动作调用。
- 很大的序列先 `stick_sd_put` 放上 TF 卡，再 `stick_sd_play` 让设备自己读卡播放。
- 可重复的固定流程写成宏，`stick_macro_put` 上传、`stick_macro_select` 设为当前，之后用户单击 BOOT 即可运行。
- 需要用户确认时，用 `stick_button` 等一次按键。

## 手柄模式

设备可以切成手柄模式：整个设备是一个 XInput 手柄（与 Xbox 360 手柄兼容），这时没有键盘鼠标。

1. `stick_usb`：看现在是哪种模式。要切换先问用户——设备会重启约 5 秒，电脑上的键盘鼠标换成手柄。
2. 向用户确认前台是要操作的游戏或程序。
3. `stick_pad_send`：发手柄动作。它自己解锁、等动作做完；`replace` 接管正在做的动作，不先回中。
4. `stick_pad`：读电脑现在收到的状态；要核对每个键都通，用 `stick_pad_check`。
5. 收尾：发一个 `{"neutral": true}` 回中，再 `stick_hid_lock`。

键盘鼠标的工具在手柄模式下回 `wrong_usb_mode`，手柄工具在键盘鼠标模式下也一样。固定的手柄流程写成手柄宏（宏 JSON 顶层 `"kind":"gamepad"`），上传、试走、运行用同一套 `stick_macro_*` 工具；两种模式各记各的当前宏。

## 给 Agent 的规矩

这些规矩写在设备的 `llms.txt` 里，Agent 应当遵守；你也应当知道。

- 按键会打进**当前在前台的窗口**。发任何按键前，先向用户确认前台窗口。
- 已解锁、输出中，或电脑端还按着键时按下 BOOT 是急停。要告诉用户这一点。
- 只用标准 87 键，到 F12 为止。
- 键盘设备不能直接打中文。电脑的拼音输入法处于中文模式时，英文也会被截走：打字前请用户切到英文。
- 不要清 Wi-Fi。不带名字的 `wifi-forget` 会让设备离线，Agent 自己恢复不了。
- 切 USB 模式前先问用户：设备会重启，电脑上的键盘鼠标换成手柄，或者反过来。
- 手柄动作操作的是前台的游戏或程序，同样先确认。
- 键盘鼠标与手柄工具只在用户要求时使用。

## 不装工具

Agent 也可以直接调 HTTP 接口：申请配对、签名、解锁、发动作。步骤与示例代码在设备的 `llms.txt` 里，协议见 [HTTP 接口](/docs/http-api)。

## 软件层 SDK

要按屏幕坐标点击、拖动、打字，或检查前台窗口，用软件层的 `stick-sdk-mcp`。它运行在插着设备的那台电脑上，目前只支持 Windows；设备同样自己提供它的安装包，`llms.txt` 里有填好文件名的安装命令。工具、安装与推荐流程见 [软件层 SDK](/docs/sdk)，计划的全部字段见 [计划格式](/docs/sdk-plan)。
