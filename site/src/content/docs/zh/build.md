---
title: 自己编译固件
summary: 给开发者的概要：环境、签名密钥、USB 首刷、经 Wi-Fi 部署与日常开发流程，详细步骤链接到 GitHub。
group: develop
order: 210
---

## 适用对象

想改固件、加接口、调界面的开发者。只想使用设备的话，在官网安装即可，见 [快速上手](/docs/quick-start)。

完整的分步指南在 GitHub 上：[docs/getting-started.md](https://github.com/kk8o/keyling/blob/main/docs/getting-started.md)。从一块全新的开发板到能用命令行和 Agent 控制，大约一小时，大部分时间花在安装 ESP-IDF 和第一次下载组件上。本页是概要。

> **注意** 从零构建目前只在 Windows 上走通过。

## 环境

| 工具 | 版本 | 安装 |
|---|---|---|
| Git | 任意新版 | [git-scm.com](https://git-scm.com) |
| uv | 0.9 以上 | `winget install astral-sh.uv` |
| Node.js | 22 以上，构建设备网页用 | `winget install OpenJS.NodeJS.LTS` |
| EIM | 0.23 以上 | `winget install Espressif.EIM-CLI` |
| ESP-IDF | v6.1.1 | `eim install -i v6.1.1` |

Python 不用另装，`uv` 会按项目要求自己准备。

## 取代码

```powershell
git clone https://github.com/kk8o/keyling C:\Projects\keyling
cd C:\Projects\keyling
uv sync --project host
function stick { uv run --project C:\Projects\keyling\host stick @args }
```

> **警告** 仓库路径不能有空格，否则构建会失败并报 `path_has_space`。

## 步骤概要

| 步骤 | 命令 | 说明 |
|---|---|---|
| 生成签名密钥 | `stick keygen` | 生成 `secrets/signing_key.pem`。设备以后只接受这把密钥签名的 Wi-Fi 更新。另存一份备份 |
| USB 首刷 | `stick usb-flash --port COM3 --build` | 先按住 BOOT 插 USB 进下载模式。构建并烧写引导程序、分区表、恢复固件，然后经串口配对 |
| 配网 | 手机连设备热点，打开 `http://192.168.4.1/` | 见 [配网与联网](/docs/wifi) |
| 装内核 | `stick deploy` | 构建内核、经 Wi-Fi 上传、重启、健康检查、确认 |
| 设时区 | `stick tz` | 设备时区设成本机时区 |
| 装设备网页 | `stick www build`，再 `stick www push` | 先在 `web/` 里 `npm install` |
| 装宏播放器 | `stick push apps/macro` | |
| 体检 | `stick selftest` | 会按 F13–F24、移动光标 |

`secrets/` 目录存放签名密钥与配对密钥，已被 `.gitignore` 排除，不要提交。

设备已经装着官方固件时，同样从「USB 首刷」开始：签名密钥只能经 USB 更换，见 [更新与恢复](/docs/update-recovery)。

## 日常开发

| 改了什么 | 怎么做 |
|---|---|
| 内核 | `stick deploy`。新版本起不来会自动回滚，并带回日志 |
| 恢复固件 | `stick deploy rescue`。经另一个内核槽中转，那个槽里的回退版本会被清掉 |
| Lua 应用 | `stick push apps/<应用编号>`，热加载，不重启 |
| 设备网页 | `stick www build` → `stick www push` |
| 改完固件 | `stick selftest` |

排查：

| 命令 | 用途 |
|---|---|
| `stick logs` | 日志；`--boots`、`--boot` 看 TF 卡上的黑匣子 |
| `stick status` | 状态快照 |
| `stick crash --decode` | 取崩溃转储并解码回溯 |
| `stick snap` | 截屏 |
| `stick drill <名>` | 故障演练：断网、重启、崩溃、长时间运行等 |

主机工具的测试跑在假设备上，不碰真机：

```powershell
cd host
uv run pytest -q
```

## 固件结构

- 两个固件项目：`firmware/rescue` 恢复固件与 `firmware/kernel` 内核，共用 `components/` 下的组件。
- 16 MB Flash 的分区：恢复固件 1.5 MB、两个内核槽各 3 MB、存储区约 8.3 MB，另有配置、崩溃转储等小分区。
- 固件用 RSA-3072 密钥签名，经 Wi-Fi 更新时校验。不烧 eFuse，不启用 Secure Boot 与 Flash 加密。
- 内核默认把 USB 设成键盘鼠标，USB 串口随之消失，更新、日志、截屏都走 Wi-Fi。要用串口：`stick boot rescue`，或 `stick usb serial`。

## 与 Agent 协作

仓库根目录的 `.mcp.json` 注册了 `stick` 与 `stick-sdk` 两组 MCP 工具，`CLAUDE.md` 写明了环境、常用命令与规矩。在仓库目录里打开支持 MCP 的 Agent，它可以独立完成写代码、构建、更新、读日志、看屏幕、验证输出的全过程。

## 开发文档

| 文档 | 内容 |
|---|---|
| [docs/getting-started.md](https://github.com/kk8o/keyling/blob/main/docs/getting-started.md) | 从零构建的分步指南与常见问题 |
| [docs/design.md](https://github.com/kk8o/keyling/blob/main/docs/design.md) | 分层、分区、更新与恢复、状态与屏幕、组件版本 |
| [docs/interfaces.md](https://github.com/kk8o/keyling/blob/main/docs/interfaces.md) | 设备协议、启动规则、鉴权、HID、应用层、TF 卡 |
| [docs/lua.md](https://github.com/kk8o/keyling/blob/main/docs/lua.md) | Lua 应用 API |
| [docs/web.md](https://github.com/kk8o/keyling/blob/main/docs/web.md) | 设备网页、按 BOOT 配对、宏格式 |
| [docs/web-flash.md](https://github.com/kk8o/keyling/blob/main/docs/web-flash.md) | 在线安装的设计 |
| [host/README.md](https://github.com/kk8o/keyling/blob/main/host/README.md) | 主机工具的全部命令 |
| [sdk/README.md](https://github.com/kk8o/keyling/blob/main/sdk/README.md) | 软件层 SDK |
| [THIRD_PARTY.md](https://github.com/kk8o/keyling/blob/main/THIRD_PARTY.md) | 第三方组件与许可 |

## 许可

项目自己的代码以 MIT 许可发布。第三方组件沿用各自的许可：Lua（MIT）、Noto Sans SC 字体子集（SIL OFL 1.1）、ESP-IDF 组件如 LVGL、TinyUSB、mDNS、LittleFS、cJSON，以及网页用到的 Preact、htm、esbuild。
