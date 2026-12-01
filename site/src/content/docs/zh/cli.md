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

只配对过一台设备时，这些都可以省略。MCP 服务 `stick-mcp` 另外认环境变量 `STICK_DEVICE`、`STICK_URL`、`STICK_KEY` 作为默认值；命令行 `stick` 不读这些环境变量。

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
| `stick tz [时区名]` | 设备时区设成本机时区，或指定的 IANA 时区；`--show` 只查看 |
| `stick lang [语言]` | 设备屏幕的语言设成 `zh` 中文或 `en` 英文，立即生效；不带参数只查看 |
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
| `stick hid-arm [秒数]` | 解锁 1–600 秒，默认 60；再调一次是续期 |
| `stick hid-send <动作>` | 发动作，要先解锁；`--wait` 等执行完 |
| `stick hid-release` | 松开所有键与鼠标键，不上锁 |
| `stick hid-disarm` | 急停：清队列、松开全部、上锁 |
| `stick hid-play <文件>` | 下发二进制时间线文件，要先解锁 |
| `stick monitor` | 查看监视页状态；给一段 JSON 可设置右侧内容，`--clear` 清除 |

例：解锁 60 秒，按一下 A。先打开记事本并放到前台。

```powershell
stick hid-arm 60
'[{"tap":"A"}]' | stick hid-send -
stick hid-disarm
```

动作 JSON 从标准输入给，是因为 Windows PowerShell 5.1 向外部程序传参数时会吃掉双引号。也可以写进文件：`stick hid-send "@动作.json"`。

动作的写法：

| 写法 | 含义 |
|---|---|
| `{"tap":"S","mods":["ctrl"]}` | 点按；`mods` 可省 |
| `{"down":"A"}` / `{"up":"A"}` / `{"up":"all"}` | 按住 / 松开 |
| `{"text":"hello\n"}` | 打字：英文、符号、换行、制表符，最长 256 |
| `{"move":[dx,dy]}` | 鼠标相对移动，各 ±2000 |
| `{"click":"left"}` | 鼠标点击：`left` `right` `middle` `back` `forward` |
| `{"press":"left"}` / `{"release":"left"}` | 鼠标键按住 / 松开 |
| `{"wheel":-3}` | 滚轮格数 |
| `{"media":"volume_up"}` | 多媒体键 |
| `{"wait":100}` | 停顿毫秒，最长 5000 |

默认只认标准 87 键。`--extended` 放开 F13–F24 与 NumLock，只用于自检。

## 宏

| 命令 | 作用 |
|---|---|
| `stick macro ls` | 列出宏、当前宏、播放器状态 |
| `stick macro get <名> [-o 文件]` | 取宏 JSON |
| `stick macro put <文件> [--sd] [--force]` | 校验后上传 |
| `stick macro select <名>` | 设为当前宏 |
| `stick macro run [名]` | 运行当前宏；给名字是试跑一遍 |
| `stick macro stop` | 停止 |
| `stick macro rm <名>` | 删除 |

详见 [宏](/docs/macros)。

## 应用

| 命令 | 作用 |
|---|---|
| `stick apps` | 应用列表与运行状态 |
| `stick push <目录>` | 上传应用目录并启动，带回启动结果与日志 |
| `stick start <应用编号>` / `stick stop` | 启动 / 停止当前应用 |
| `stick auto <应用编号>` / `stick auto --off` | 设置 / 取消开机自动启动 |
| `stick rm-app <应用编号>` | 删除应用，不删它的数据 |
| `stick try <文件.lua>` / `stick try -e <代码>` | 作为临时应用跑几秒，带回事件、日志、截屏 |
| `stick eval <代码>` | 在当前应用里执行一段 Lua |
| `stick msg <JSON>` | 给当前应用发消息 |
| `stick events [-f]` | 应用发出的事件 |
| `stick ui` | 界面对象树 |

详见 [Lua 应用](/docs/lua-apps)。

## 文件

| 命令 | 作用 |
|---|---|
| `stick fs ls [路径]` | 列存储区目录 |
| `stick fs get <路径> [本地]` | 取文件 |
| `stick fs put <本地> <路径>` | 传文件，最大 2 MB |
| `stick fs rm <路径> [-r]` | 删除 |
| `stick sd ls [路径]` | 列 TF 卡目录 |
| `stick sd get <路径> [本地]` | 取文件；中断后再跑会续传 |
| `stick sd put <本地> <路径>` | 传文件；本地是目录时整棵树上传 |
| `stick sd rm <路径> [-r]` | 删除 |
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
| `stick usb hid\|serial` | 切换 USB 模式并重启 | |
| `stick keygen` | 生成固件签名密钥 | 需要仓库 |
| `stick build kernel\|rescue` | 构建固件 | 需要仓库与 ESP-IDF |
| `stick deploy` | 构建并经 Wi-Fi 更新内核 | 需要仓库与 ESP-IDF |
| `stick usb-flash` | USB 首刷恢复固件 | 需要仓库与 ESP-IDF |
| `stick selftest` | 硬件层体检，会按 F13–F24、移动光标 | 改固件后使用 |

见 [更新与恢复](/docs/update-recovery) 与 [自己编译固件](/docs/build)。

## 完整说明

命令的全部选项见 `stick <命令> --help`，以及 GitHub 上的 [host/README.md](https://github.com/kk8o/keyling/blob/main/host/README.md)。
