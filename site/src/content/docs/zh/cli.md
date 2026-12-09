---
title: 命令行 stick
summary: 主机工具 stick 的安装、指定设备的方式，以及按用途分组的常用命令速查表。
group: integrate
order: 110
---

## 安装

`stick` 是键灵的主机工具：一个 Python 命令行程序，经 Wi-Fi 与设备通信。前提是电脑上装有 [uv](https://docs.astral.sh/uv/)：

```powershell
winget install astral-sh.uv
```

有两种取得 `stick` 的方式。

### 从设备安装

设备自带安装包，不需要克隆仓库。安装包的确切文件名写在 `http://<设备地址>/llms.txt` 里。

```powershell
$dev = "http://192.168.1.50"
$whl = "$dev/sdk/stick-x.y.z-py3-none-any.whl"
uvx --from $whl stick --url $dev info
```

每次都写全太长，可以在 PowerShell 里定义一个函数：

```powershell
function stick { uvx --from "http://192.168.1.50/sdk/stick-x.y.z-py3-none-any.whl" stick @args }
```

这样安装的 `stick`，密钥与输出文件放在用户目录的 `~/.esp-stick/` 下。

### 从仓库运行

开发者克隆仓库后，在仓库根目录运行：

```powershell
uv sync --project host
uv run --project host stick --help
```

密钥存在仓库的 `secrets/devices.json`，输出文件在 `out/`。构建与更新固件的命令只能这样用，见 [自己编译固件](/docs/build)。

下文一律写作 `stick`。

## 配对

第一次使用要配对。命令显示一个 4 位数字；设备屏幕出现同样的数字时，单击 BOOT 允许。

```powershell
stick --url http://192.168.1.50 pair --wifi
```

`--name` 可以指定显示在设备屏幕上的名字，最长 32 字节。配对只在内核里可用。

经 USB 串口配对会给设备写入一把**新**密钥，原来发出的密钥全部失效。内核默认没有串口，要先切到恢复固件：

```powershell
stick boot rescue
stick pair --port COM3
stick boot kernel
```

## 指定设备

全局选项写在命令前面。

| 选项 | 作用 |
|---|---|
| `-d <设备编号>` | 按设备编号选，可只写唯一的前缀或后缀 |
| `--url http://192.168.1.50` | 直接给地址，跳过查找 |
| `--key <64 位十六进制>` | 直接给密钥 |
| `--json` | 输出一行 JSON，给脚本与 Agent 用 |

只配对过一台设备时，这些都可以省略。命令行、MCP 服务与软件层 SDK 都认环境变量 `STICK_DEVICE`、`STICK_URL`、`STICK_KEY` 作为默认值。

- `stick ls` 列出局域网里找到的设备与已配对的设备。
- 失败时退出码为 1。带 `--json` 时看 `ok`，失败看 `error`。
- 每个命令都有帮助：`stick <命令> --help`。

## 设备

| 命令 | 作用 |
|---|---|
| `stick ls` | 列出设备 |
| `stick info` | 设备信息：编号、固件、Wi-Fi、各固件槽 |
| `stick status` | 状态快照 |
| `stick identify` | 让设备闪 5 秒 |
| `stick reboot` | 重启 |
| `stick snap [out.png]` | 截取设备屏幕，存成 PNG |
| `stick tz [时区名]` | 时区设成本机的或指定的 IANA 时区；`--show` 只查看，见 [时间与时区](/docs/hardware#时间与时区) |
| `stick lang [语言]` | 屏幕语言：`zh` 或 `en`，立即生效；不带参数只查看 |
| `stick display` | 屏幕设置：`--style`、`--brightness`、`--dim`、`--off`、`--always-on`、`--default`；不带参数只查看，见 [屏幕设置](/docs/hardware#屏幕设置) |
| `stick button` | BOOT 键事件；`-f` 持续跟踪，`--wait` 等下一次手势 |

## Wi-Fi

| 命令 | 作用 |
|---|---|
| `stick wifi` | 记住的网络，最多 3 个 |
| `stick wifi-forget MyWiFi` | 忘记一个网络 |

> **警告** `stick wifi-forget` 不带名字会清掉全部网络，设备离线并进入配网。

## 键盘鼠标

| 命令 | 作用 |
|---|---|
| `stick hid` | 输出状态：是否解锁、租约剩余、队列、按着的键、最近一次停下的原因 |
| `stick hid-arm [秒数]` | 解锁 1–600 秒，默认 60；再调一次是续期。走共用租约：只延长不缩短，不打断别的程序 |
| `stick hid-send <动作>` | 发动作，要先解锁；`--wait` 等执行完 |
| `stick hid-release` | 松开所有键与鼠标键，不上锁 |
| `stick hid-lock` | 用完收尾：清队列、松开全部、上锁；不急停，不影响设备上的宏播放器。别的程序还在用时只松开自己按的键、不上锁；`--force` 照样上锁 |
| `stick hid-holds` | 共用租约：本机哪些程序在借用设备发键、各按着什么键（只读） |
| `stick hid-disarm` | 急停：清队列、松开全部、上锁，并暂停设备上应用的输出（长按 BOOT 约 1 秒恢复） |
| `stick hid-play <文件>` | 下发二进制时间线文件，要先解锁；同样默认只认 87 键 |
| `stick monitor [JSON]` | 设置监视页显示的名字、状态与进度，`--ttl` 秒后自动清除；不带参数只查看，`--clear` 清除 |

例：解锁 60 秒，按一下 A。先打开记事本并放到前台。

```powershell
stick hid-arm 60
'[{"tap":"A"}]' | stick hid-send -
stick hid-lock
```

动作 JSON 从标准输入给，是因为 Windows PowerShell 5.1 向外部程序传参数时会吃掉双引号。也可以写进文件：`stick hid-send "@动作.json"`。

动作的全部写法见 [接口参考：POST /v1/hid](/docs/api/hid#post-v1-hid)，宏独有的扩展见 [宏 JSON](/docs/macros#宏-json)。`hid-send` 与 `hid-play` 默认只认标准 87 键；`--extended` 放开 F13–F24 与 NumLock，只用于自检。

## 手柄

这一组命令要设备在手柄模式：`stick usb xinput`，见 [USB 模式](/docs/hardware#usb-模式)。手柄模式下电脑认到的是一个 XInput 手柄（与 Xbox 360 手柄兼容），没有键盘鼠标。模式不对时，手柄命令与键盘鼠标命令都报 `wrong_usb_mode`。

发动作之前同样要先解锁（`stick hid-arm`），用完 `stick hid-lock`：手柄回中并上锁。

| 命令 | 作用 |
|---|---|
| `stick pad press\|down\|up <键>` | 按一下、按住、松开一个手柄键。`press` 默认按 100 毫秒，`--hold <毫秒>` 改时长 |
| `stick pad trigger <lt\|rt> <值>` | 压扳机，0.0–1.0；带 `--hold <毫秒>` 时压这么久再松开，不带就一直压着 |
| `stick pad stick <left\|right> <x> <y>` | 推摇杆，x、y 各 −1.0–1.0，向右、向上为正；带 `--hold <毫秒>` 时推这么久再回中，不带就一直推着 |
| `stick pad circle <left\|right> <圈数> <毫秒> [半径]` | 摇杆转圈 |
| `stick pad mash <键> <每秒几次> <毫秒>` | 连发 |
| `stick pad neutral` | 手柄回中：松开全部键、扳机归零、摇杆回中 |
| `stick pad state` | 只查看：按着的键、扳机、摇杆，以及电脑发来的震动与玩家灯 |
| `stick pad-send <动作>` | 发一串手柄动作（JSON），等做完再返回 |

键名：`a` `b` `x` `y` `lb` `rb` `ls` `rs` `start` `back` `guide` `dpad_up` `dpad_down` `dpad_left` `dpad_right`。

`pad-send` 的动作与手柄宏的步骤是同一套写法，见 [手柄宏](/docs/macros#手柄宏)。主机把动作展开成时间线下发；摇杆的滑动、转圈与连发由设备里的手柄引擎按时刻算出，所以一次发一段，不要逐帧发。

| `pad-send` 的选项 | 作用 |
|---|---|
| `--dry` | 试走：只算不发，列出总时长与每条通道在什么时刻做什么 |
| `--replace` | 替换设备上正在做的：扔掉排着还没做的，正在变化的（滑动、转圈、连发）停在当前值，这一批从现在开始，手柄不回中。`--replace keep` 让正在变化的接着做 |
| `--fps 30\|60\|120` | 写成帧的时长（`"2f"`）按每秒几帧换算，默认 60 |
| `--deadzone xinput` | 摇杆的值按 XInput 的死区映射，力度 0.5 在游戏里约等于推一半；默认原样发 |
| `--hold-max <秒>` | 动作以 `"until"`（一直做下去）结束时，命令挂着替它续期，最长这么久（1–600，默认 60）；按 Ctrl+C 或到时间就上锁、回中 |

例：切到手柄模式，按一下 A，再发一段搓招加转圈，最后切回键盘鼠标。

```powershell
stick usb xinput        # 设备重启，约 5 秒
stick hid-arm 60
stick pad press a
'[{"motion":"left","seq":"236","hit":"x"},{"wait":"20f"},{"circle":"right","turns":1,"dur":2000},{"neutral":true}]' | stick pad-send -
stick hid-lock
stick usb hid
```

诊断命令只在 Windows 上可用：在插着设备的这台电脑上用 XInput 读回手柄状态来核对。它们自己解锁、收尾上锁，会真的让电脑收到手柄输入。

| 命令 | 作用 |
|---|---|
| `stick pad-check` | 逐个按手柄键、压扳机、推摇杆，核对电脑读到的是否一致 |
| `stick pad-rate` | 上报频率：电脑每秒读到多少份新报告，以及间隔与抖动。`--mode usb`（默认）量 USB 轮询率，`timeline` 量经时间线推摇杆时的更新率，`passive` 只读不驱动 |
| `stick pad-engine` | 手柄引擎验收：同一时刻的变化是否进同一份报告、按键有没有丢、慢速滑动是否连续、转圈时的上报频率、替换时是否不回中 |
| `stick pad-latency` | 延迟：命令发出到设备回复、到电脑读到各多久 |

## 宏

`stick macro ls|get|put|select|plan|run|stop|rm`：列出、取回、校验后上传、设为当前、试走（报每步会发什么、一轮几步、约多久，不按键）、运行、停止、删除。键盘宏与手柄宏都用这一组命令；`ls` 默认只列与设备当前 USB 模式同种的宏，`--all` 两种都列。见 [宏](/docs/macros)。

## 应用

`stick apps`、`push`、`start`、`stop`、`auto`、`rm-app`、`try`、`eval`、`msg`、`events`、`ui`：应用的管理、调试与消息。见 [Lua 应用](/docs/lua-apps)。

## 文件

| 命令 | 作用 |
|---|---|
| `stick fs ls [路径]` | 列存储区目录 |
| `stick fs get <路径> [本地]` | 取文件 |
| `stick fs put <本地> <路径>` | 传文件，最大 2 MB |
| `stick fs rm <路径> [-r]` | 删除 |
| `stick sd ls [路径]` | 列 TF 卡目录 |
| `stick sd get <路径> [本地]` | 取文件；中断后再跑会续传 |
| `stick sd put <本地> <路径>` | 传文件；本地是目录时整棵树上传。目标默认要在 `/stick/` 下（卡上原有的东西不动），写到别处加 `--outside` |
| `stick sd rm <路径> [-r]` | 删除；同样默认只许删 `/stick/` 下的，别处加 `--outside` |
| `stick sd play <路径> [--wait]` | 让设备播放卡上的时间线文件；`--status` 查看，`--stop` 停播 |

> **提示** 在 Git Bash 里运行带 `/stick/...` 这类设备路径的命令，先执行 `export MSYS_NO_PATHCONV=1`，否则路径会被改写成 Windows 路径。PowerShell 没有这个问题。

## 日志与排查

| 命令 | 作用 |
|---|---|
| `stick logs` | 最近的日志；`-f` 持续跟踪 |
| `stick logs --boots` | 列出 TF 卡黑匣子里各次开机的日志 |
| `stick logs --boot -1 --tail 100` | 上一次开机的最后 100 行 |
| `stick crash` | 取崩溃转储；`--decode` 需要对应构建的 ELF，仅开发者可用 |

`stick` 的输出一律是 UTF-8。

## 固件

| 命令 | 作用 | 备注 |
|---|---|---|
| `stick boot rescue\|kernel` | 切到恢复固件或内核并重启 | |
| `stick rollback` | 回到另一个内核槽 | |
| `stick confirm` | 确认待确认的内核 | |
| `stick usb hid\|xinput\|serial` | 切换 USB 模式并重启：键盘鼠标、手柄、调试串口，见 [USB 模式](/docs/hardware#usb-模式) | |
| `stick keygen` | 生成固件签名密钥 | 需要仓库 |
| `stick build kernel\|rescue` | 构建固件 | 需要仓库与 ESP-IDF |
| `stick deploy` | 构建并经 Wi-Fi 更新内核 | 需要仓库与 ESP-IDF |
| `stick usb-flash` | USB 首刷恢复固件 | 需要仓库与 ESP-IDF |
| `stick selftest` | 硬件层体检，会按 F13–F24、移动光标 | 改固件后使用 |

见 [更新与恢复](/docs/update-recovery) 与 [自己编译固件](/docs/build)。

## 完整说明

命令的全部选项见 `stick <命令> --help`，以及 GitHub 上的 [host/README.md](https://github.com/kk8o/keyling/blob/main/host/README.md)。
