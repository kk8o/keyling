<div align="center">

# 键灵 Keyling

**给 Agent 一双手**

把一块 ESP32-S3 开发板变成 Wi-Fi 可编程的 USB 键盘鼠标：插上电脑免驱可用，由脚本或 AI Agent 经局域网驱动；屏幕上看得见它在做什么，按一下 BOOT 就停。需要时还能切换成 XInput 手柄。

[![Release](https://img.shields.io/github/v/release/kk8o/keyling)](https://github.com/kk8o/keyling/releases/latest)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)
[![Website](https://img.shields.io/badge/website-keyling.dev-5ccbff)](https://keyling.dev)

[官网](https://keyling.dev) · [在线安装](https://keyling.dev/install) · [文档](https://keyling.dev/docs/) · [下载](https://github.com/kk8o/keyling/releases/latest) · [English](README.en.md)

![键灵 Keyling：输出中的设备屏幕与三种界面风格](docs/img/cover.png)

</div>

## 它是什么

对电脑来说，键灵就是一副普通的 USB 键盘鼠标：不装驱动，也不装任何软件。指令走局域网，输入走 USB。

- **宏键盘**：在设备网页的积木编辑器里拼出点按、打字、等待、点击与重复，存在设备上。单击 BOOT 运行，双击换下一个，电脑上不用开任何程序。
- **Agent 的手**：MCP 服务 `stick-mcp` 把设备状态、键盘鼠标动作、宏、监视页与截屏交给 Claude Code 等 Agent；软件层 SDK（MCP 服务 `stick-sdk`）再加上按屏幕坐标点击、按窗口定位与拟人打字。
- **可编程设备**：Lua 应用存在设备上，推送后热加载；HTTP 接口逐请求签名，命令行 `stick` 覆盖设备、宏、文件与键盘鼠标输出。

![示例宏「画图测试」：271 步，在画图里画出一只骑自行车的鹈鹕](site/public/assets/img/demo-pelican.png)

*仓库自带的示例宏「画图测试」：271 步，打开画图，用鼠标画一只骑自行车的鹈鹕，再用键盘打一行字。画和字都是设备经 USB 输出的。*

## 看得见，停得下

- **先解锁再输出**：解锁是 1–600 秒的租约，到期设备自动松开所有键。
- **屏幕同步**：输出期间整屏琥珀色描边，画出进度、当前步和刚发出的键。
- **随时急停**：输出中按一下 BOOT，清空队列、松开所有键、上锁。
- **准时**：设备按时间线逐帧执行（最短 4 毫秒一帧），长序列分批下发不断档；SDK 能在电脑端逐键核对实际收到的输入（Windows）。
- **不怕变砖**：签名固件、内核 A / B 双槽、确认后才生效、失败自动回滚；恢复固件常驻，任何时候都能按住 BOOT 插 USB 重装。

## 三种界面风格

![柔光（默认）、极简、仪器三种界面风格](docs/img/styles.png)

柔光（默认）、极简、仪器三种风格内置在固件里，在设备网页「设置 → 屏幕」切换，立即生效；界面中英双语。

## 手柄模式

键灵也能切换成一个 XInput 手柄（与 Xbox 360 手柄兼容）：在设备网页顶栏点手柄图标，或运行 `stick usb xinput`，设备重启约 5 秒。这个模式下电脑只认到手柄，没有键盘鼠标；随时可以切回来。

- **手柄宏**：还是那个积木编辑器，积木换成按键、摇杆、扳机、搓招、转圈，「同时」让几条轨并行；「预览」不连设备就能逐帧看。
- **设备上的引擎**：摇杆的滑动、转圈与连发由设备算出，电脑每来取一次报告就求值一次，约每秒 1000 份；时长可以按帧写。
- **用在哪**：给自己的游戏或程序做手柄输入测试，在单机或训练模式里练连招，或做辅助输入。

见 [手柄宏](https://keyling.dev/docs/macros#手柄宏)。

## 快速开始

需要一块 [微雪 ESP32-S3-LCD-1.47](https://docs.waveshare.net/ESP32-S3-LCD-1.47/)（USB-A 版），以及一台装有桌面版 Chrome 或 Edge 的电脑。

1. **安装固件**：打开 <https://keyling.dev/install>，按住 BOOT 键插上 USB，选「全新安装」。固件由浏览器直接写入，一两分钟完成。也可以从 [Releases](https://github.com/kk8o/keyling/releases/latest) 下载完整镜像，用 esptool 从 0x0 写入。
2. **配网**：设备屏幕显示二维码，手机扫码连上设备热点，选 2.4 GHz Wi-Fi。
3. **用起来**：电脑浏览器打开设备屏幕上的地址，单击 BOOT 允许配对，就能编辑宏、在线调试接口、修改设置。

详细步骤见 [快速上手](https://keyling.dev/docs/quick-start)。

## 接入 Agent 与 SDK

在设备网页首页复制「接入 Agent」的提示语发给 Agent：它读取设备自己提供的 `llms.txt`，装好工具并请求配对，你在设备上单击 BOOT 允许。之后 Agent 可以发键盘鼠标动作、管理宏，手柄模式下发手柄动作。

工具的安装包由设备自己提供，运行环境与依赖由电脑提供（要有 [uv](https://docs.astral.sh/uv/)）：

| 安装包 | 内容 | 从哪里装 |
|---|---|---|
| `stick` | 硬件层主机工具：命令行 `stick`、MCP 服务 `stick-mcp` | 默认从设备（`http://<设备地址>/sdk/`），最新版在 [Releases](https://github.com/kk8o/keyling/releases/latest) |
| `stick-sdk` | 软件层 SDK：按屏幕坐标操作、拟人输入、MCP 服务 `stick-sdk`（Windows） | 同上；装的时候要用 `--with` 一起给 `stick` |

见 [接入 AI Agent](https://keyling.dev/docs/agent) 与 [软件层 SDK](https://keyling.dev/docs/sdk)。

## 文档

| 想做什么 | 去哪里 |
|---|---|
| 使用说明：安装、配网、宏、Agent、SDK、HTTP 接口、Lua 应用、排错 | <https://keyling.dev/docs/> |
| 接口定义（OpenAPI 3.1） | 设备上的 `/openapi.json`，源文件 [`web/spec/openapi.json`](web/spec/openapi.json) |
| 设计与实现细节 | [`docs/design.md`](docs/design.md)、[`docs/interfaces.md`](docs/interfaces.md)、[`docs/lua.md`](docs/lua.md)、[`docs/ui-arch.md`](docs/ui-arch.md) |
| 从一块新开发板自己编译 | [`docs/getting-started.md`](docs/getting-started.md) |

## 仓库结构

| 目录 | 内容 |
|---|---|
| `firmware/` `components/` `partitions.csv` | 固件（ESP-IDF v6.1.1）：`firmware/kernel` 内核、`firmware/rescue` 恢复固件，`components/` 是共用组件 |
| `apps/` `examples/` | 设备上的 Lua 应用（宏播放器、时钟等）与示例宏 |
| `host/` | 硬件层主机工具 Python 包 `stick`：设备客户端、命令行、`stick-mcp`、假设备 |
| `sdk/` | 软件层 SDK `stick_sdk`：计划、编译、执行、核对，`stick-sdk` 命令行与 MCP |
| `web/` | 设备自带的网页（宏、积木编辑器、接口调试、设置） |
| `site/` `deploy/` | 官网 keyling.dev（Astro 静态站，中英双语）与部署脚本 |
| `tools/` | 字库、图标、界面样张生成脚本 |
| `docs/` | 设计、接口、Lua API、各阶段实测记录 |

仓库、命令行、包名与协议头沿用早期代号 `stick` / esp-stick。

## 开发

```powershell
# 主机工具（假设备，不碰真机）
cd host; uv run pytest -q
# SDK
cd ..\sdk; uv sync; uv run pytest -q
# 设备网页
cd ..\web; npm install; node --test
```

固件构建、签名与经 Wi-Fi 更新：`uv run --project host stick deploy`（见 [`docs/getting-started.md`](docs/getting-started.md) 与 [`CLAUDE.md`](CLAUDE.md)）。

## 负责任地使用

键灵会把按键打进当前在前台的窗口。只操作你有权操作的电脑，遵守所用软件与服务的条款；让 Agent 执行之前，先确认前台窗口是对的。

手柄模式下，输入会被正在读手柄的游戏或程序收到。项目不带针对具体游戏的脚本或功能；能不能在某个游戏里用自动输入，以那个游戏的条款为准，很多联机游戏禁止，用在哪里由使用者自己负责。

## 许可

MIT，见 [`LICENSE`](LICENSE)。第三方组件见 [`THIRD_PARTY.md`](THIRD_PARTY.md)。
