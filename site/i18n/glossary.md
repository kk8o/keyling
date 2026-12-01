# 官网翻译约定（中 → 英）

官网的英文页面、英文文档都照这份约定翻。新增术语先加到这里再用。

## 约定

- 语气：与中文一致，短句、陈述、少形容词。用第二人称 you，不用 we。标题用 Sentence case（只首字母大写），不用 Title Case。
- 产品名 **Keyling**（英文页不写「键灵」）。代号 `stick`、`stick-xxxxxx`、`X-Stick-*`、`_stick._tcp` 原样保留。
- 命令、路径、JSON 字段、错误代码、代码块里的内容一律不译；代码块里的中文注释译成英文；示例数据里的中文（如宏名「画图测试」）保留并在正文里给出英文释义。
- 设备屏幕与设备网页目前只有中文：写界面上的文字时用英文名加粗，第一次出现时在半角括号里给出中文原文，如 **Settings** (「设置」)。之后只用英文名。界面的英文名用下面「界面文字」一节定好的，设备界面出英文版时也照它。
- 站内链接：中文页 `/docs/xxx` → 英文页 `/en/docs/xxx`；`/install` → `/en/install`；首页 `/` → `/en/`。图片路径不变（`/assets/...`）。外部链接不变。
- 页内锚点：英文标题的锚点按 github-slugger 规则生成（全小写、空格变连字符、去掉标点），链接到别的英文文档的小节时照此写。
- 提示框：`> **提示**` → `> **Tip**`，`> **注意**` → `> **Note**`，`> **警告**` → `> **Warning**`。
- 文档元数据：`title`、`summary` 译；`order` 不变；`group` 写分组键（见下）。
- 单位与数字：保持原值；中文的「约 1.5 MB」→ "about 1.5 MB"。日期写 2026-12-01。

## 文档分组

| 中文 | 键 | 英文 |
|---|---|---|
| 入门 | `start` | Get started |
| 使用 | `use` | Use |
| 接入 | `integrate` | Integrate |
| 开发 | `develop` | Develop |
| 参考 | `reference` | Reference |

## 术语

| 中文 | 英文 |
|---|---|
| 键灵 Keyling | Keyling |
| 设备编号 | device ID |
| BOOT 键 | BOOT button |
| 单击 / 双击 / 长按 | click / double-click / long press |
| 存储区 | storage (partition) |
| TF 卡 | microSD card |
| 内核 | kernel |
| 恢复固件 | rescue firmware |
| 内核槽 | kernel slot |
| 待确认 | pending (verification) |
| 确认（新内核） | confirm |
| 回滚 | rollback / roll back |
| 下载模式 | download mode |
| 签名密钥 | signing key |
| 官方固件 | official firmware |
| 在线安装 | web installer / install in the browser |
| 全新安装 | clean install |
| 只更新固件 | update firmware only |
| 配网 | Wi-Fi setup |
| 配网页 | setup page |
| 配网热点 | setup hotspot |
| 配对 | pairing / pair |
| 配对密钥 | pairing key |
| 设备网页 | device web app |
| 设置（页） | Settings |
| 实时控制 | live control |
| 网络来源 / 应用来源 | network source / app source |
| 解锁 / 上锁 | arm / disarm（HID 输出）; unlock 仅指一般意义 |
| 租约 | lease |
| 急停 | emergency stop |
| 动作 | action |
| 时间线 | timeline |
| 绝对指针 | absolute pointer |
| 87 键 | 87-key set (TKL) |
| 监视页 | monitor screen |
| 应用 | app |
| 清单（manifest.json） | manifest |
| 热加载 | hot reload |
| 宏 | macro |
| 宏播放器 | macro player |
| 当前宏 | current macro |
| 积木编辑器 | block editor |
| 主机 | host |
| 主机工具 | host tools |
| 硬件层 | hardware layer |
| 软件层 SDK | software-layer SDK（简称 the SDK） |
| 计划 | plan |
| 拟人风格 / 精确风格 | human style / robot style |
| 前提（guard） | guard |
| 核对（verify） | verification / verify |
| 副屏 | secondary display |
| 主显示器 | primary display |
| 前台窗口 | foreground window |
| 黑匣子（日志） | black-box log |
| 开机原因 | reset reason |
| 崩溃转储 | crash dump |
| 体检（selftest） | self-test |
| 故障演练（drill） | fault drill |
| 站长 | （不出现在官网） |

## 界面文字

英文文档里已经用到的设备屏幕、设备网页与官网按钮的英文名。设备界面出英文版时照这张表。

| 中文 | 英文 |
|---|---|
| 恢复模式 | Rescue mode |
| 等待推送内核 | Waiting for kernel push |
| 未联网 | Not connected |
| 离线（设备网页右上角） | Offline |
| 第 i/n 个 | i of n |
| 不换了，关掉热点 | Keep current network, close hotspot |
| 接入 Agent | Connect an agent |
| 开机自动启动 | Start on boot |
| 设为当前 | Set as current |
| 复制一份 | Duplicate |
| 录键 | Record key |
| 接口（设备网页的页） | API |
| 说明（设备网页的页） | Help |
| 全新安装 / 只更新固件（官网安装页） | Clean install / Update firmware only |
| 开始安装（安装对话框） | Install |
| 安装完成（安装对话框） | Installation complete |
