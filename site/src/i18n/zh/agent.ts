// 给 AI 与 Agent 的文字：每页 Markdown 的页首、/llms.txt、/llms-full.txt、文档页的「复制给 AI」。英文版在 ../en/agent.ts，键一一对应。
export default {
  // 文档页标题旁的按钮与下拉
  copy: '复制给 AI',
  copyLabel: '把本页复制成给 AI 读的 Markdown',
  copyIndexLabel: '复制全站文档索引 llms.txt，给 AI 读',
  more: '更多给 AI 的方式',
  viewMd: '查看 Markdown',
  askClaude: '在 Claude 中提问',
  askChatgpt: '在 ChatGPT 中提问',
  askNote: '新对话里带上本页链接',
  llmsLink: '全站目录 llms.txt',
  llmsNote: '给 Agent 的文档索引',
  prompt: '请阅读 {url} （键灵 Keyling 文档《{title}》），然后回答我关于它的问题。',
  updated: '更新于 {date}',
  firmware: '固件 {version}',

  // 每页 Markdown 的页首
  md: {
    page: '网页',
    updated: '更新',
    otherLang: 'English',
    index: '全部文档',
    allDocs: '全部文档',
  },

  // /llms.txt
  llms: {
    summary: '给 Agent 一双手：开源固件与主机工具，把微雪 ESP32-S3-LCD-1.47 开发板变成 Wi-Fi 可编程的 USB 键盘鼠标，也能切成 XInput 手柄。插上电脑免驱可用，由脚本或 AI Agent 经局域网驱动；屏幕上看得见它在做什么，按一下 BOOT 就停。',
    facts: [
      '对电脑来说是一副普通的 USB 键盘鼠标：不装驱动，也不装软件。指令走局域网（HTTP，逐请求 HMAC 签名），输入走 USB。',
      '两种 USB 模式，一次一种：键盘鼠标，或手柄（XInput，与 Xbox 360 手柄兼容；这时没有键盘鼠标）。在设备网页、命令行 `stick usb` 或 MCP `stick_usb` 切换，设备重启约 5 秒。手柄动作（按键、扳机、摇杆、搓招、转圈、几条轨同时做）由设备每毫秒求值一次，可以实时发，也可以做成手柄宏。',
      '硬件：微雪 ESP32-S3-LCD-1.47（USB-A 版），带 1.47 英寸屏、BOOT 键和 TF 卡槽。',
      '安全：输出前要先解锁（1–600 秒的租约，到期设备松开所有键）；输出时屏幕整圈琥珀色描边；输出中按一下 BOOT 急停。配对要有人在设备上单击 BOOT 允许。',
      '用法：设备网页的积木编辑器做宏，存在设备上，单击 BOOT 运行；命令行 `stick` 与 MCP 服务 `stick-mcp`（硬件层）；软件层 SDK `stick-sdk` 按屏幕坐标点击、按窗口定位、拟人输入（Windows）；Lua 应用。',
      '安装：用桌面版 Chrome 或 Edge 打开 https://keyling.dev/install 在线安装，或从 GitHub Releases 下载完整镜像从 0x0 写入。',
      '代号：仓库、命令行、Python 包、协议头（`X-Stick-*`）、mDNS 服务 `_stick._tcp` 与设备编号 `stick-xxxxxx` 沿用早期代号 stick / esp-stick。',
    ],
    version: '当前固件 {version}（{date}）；MIT 许可；源码 https://github.com/kk8o/keyling 。',
    device: '手边有一台键灵的 Agent：先读设备自己提供的 `http://<设备地址>/llms.txt`（英文 `llms.en.txt`），它说明怎么从设备装工具、请求配对、操作这一台。本文件讲键灵是什么、怎么用。',
    otherLang: 'English version: https://keyling.dev/en/llms.txt',
    reference: '接口参考',
    openapi: '设备 HTTP 接口的完整定义（OpenAPI 3.1），设备上的 `/openapi.json` 是同一份',
    full: '全部文档合在一份 Markdown 里（不含各组接口的逐项说明）',
    repo: '源码：固件、主机工具 `stick`、软件层 SDK、设备网页与官网',
    releases: '最新发布：完整镜像、固件包与两个 Python 安装包',
    fullHead: '下面是键灵 Keyling 的全部文档，每篇以一级标题开头。目录见 https://keyling.dev/llms.txt 。',
  },
};
