# 键灵 Keyling

给 Agent 一双手。插上 USB，它是一副真实的键盘鼠标；连上 Wi-Fi，由你的脚本或 Agent 驱动。按时间线准时执行，执行完可以核对，任何时候按一下 BOOT 就停。

官网：<https://keyling.dev>

*Keyling is an open-source USB keyboard-and-mouse device driven over Wi-Fi by scripts or AI agents (MCP). It runs input timelines with millisecond timing, verifies what was sent, and stops instantly on a button press.*

## 能做什么

- **真实的 USB 键鼠**：复合 HID（键盘、鼠标、多媒体键），免驱。
- **按时间线准时执行**：最小 4 ms 一帧，设备按理想时刻调度，长序列分批下发不断档。
- **Agent 直接接入**：命令行 `stick` 与 MCP 工具同一套；设备网页自带 `llms.txt`。
- **安全闸门**：输出前必须解锁（1–600 秒），BOOT 键随时急停，控制接口逐请求 HMAC 签名。
- **执行完可以核对**：SDK 在电脑端只收这台设备的原始输入，逐键比对（Windows）。
- **远程更新不怕砖**：签名固件、A/B 双槽、确认才生效、失败自动回滚，恢复固件常驻。

## 目录

| 目录 | 内容 |
|---|---|
| `firmware/` `components/` `partitions.csv` | 固件（ESP-IDF v6.1.1）：`firmware/kernel` 内核、`firmware/rescue` 恢复固件，`components/` 是共用组件 |
| `apps/` `examples/` | 设备上的 Lua 应用与示例宏 |
| `tools/` | 字库、图标、界面样张生成脚本 |
| `host/` | 主机工具 Python 包 `stick`：设备客户端、命令行、`stick-mcp`、假设备 |
| `web/` | 设备自带的网页（存储区 `/fs/www/`） |
| `sdk/` | 软件层 `stick_sdk`：计划、编译、执行、核对，`stick-sdk` 命令行与 MCP |
| `site/` `deploy/` | 官网 keyling.dev（静态站：首页、在线安装、文档）与部署脚本 |
| `docs/` | 设计、接口、Lua API、各阶段实测记录 |

代号：仓库、命令行、包名、协议头里沿用早期代号 `stick` / esp-stick。

## 硬件

基于微雪 ESP32-S3-LCD-1.47 开发板（ESP32-S3R8，16 MB Flash，8 MB PSRAM，1.47 寸 172×320 屏，TF 卡，USB-A）。

## 开始

**只想用**：在 <https://keyling.dev/install> 用浏览器给开发板装官方固件（测试版），不用装开发环境；使用说明见 <https://keyling.dev/docs/>。

**自己编译，从一块新开发板做起**：按 [`docs/getting-started.md`](docs/getting-started.md) 走：装工具、生成签名密钥、USB 首刷、配网、装内核、接 Agent。

已经有设备、只想跑测试和命令行：

```powershell
# 主机工具与测试（假设备，不碰真机）
cd host
uv run pytest -q

# 找到并配对设备：屏幕显示 4 位数字，单击 BOOT 允许
uv run stick ls
uv run stick pair

# SDK
cd ..\sdk
uv sync
uv run stick-sdk screen
```

固件的构建、首刷与日常更新见 `docs/design.md`、`docs/interfaces.md` 与 `CLAUDE.md`；Lua 应用见 `docs/lua.md`；SDK 见 `sdk/README.md`。

## 负责任地使用

键灵会把按键打进当前在前台的窗口。只操作你有权操作的电脑，遵守所用软件与服务的条款；让 Agent 执行之前，先确认前台窗口是对的。

## 许可

MIT，见 `LICENSE`。第三方组件见 `THIRD_PARTY.md`。
