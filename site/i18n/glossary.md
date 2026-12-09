# 官网翻译约定（中 → 英）

官网的英文页面、英文文档都照这份约定翻。新增术语先加到这里再用。

## 约定

- 语气：与中文一致，短句、陈述、少形容词。用第二人称 you，不用 we。标题用 Sentence case（只首字母大写），不用 Title Case。
- 产品名 **Keyling**（英文页不写「键灵」）。代号 `stick`、`stick-xxxxxx`、`X-Stick-*`、`_stick._tcp` 原样保留。
- 命令、路径、JSON 字段、错误代码、代码块里的内容一律不译；代码块里的中文注释译成英文；示例数据里的中文（如宏名「画图测试」）保留并在正文里给出英文释义。
- 设备屏幕（12-01 起）有中英两套界面，英文页的屏幕截图用英文版（`screens/en/`，`site/tools/gen_screens.py` 生成），写屏幕上的文字直接用英文名加粗。设备网页（12-01 起）也有中英两套，写网页上的文字直接用英文名加粗，不再在括号里给中文原文。英文名都用下面「界面文字」一节定好的。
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
| 解锁 / 上锁 | arm / disarm（HID 输出）; unlock 仅指一般意义。命令与接口里的 disarm（`hid-disarm`、`stick_hid_disarm`、`POST /v1/hid/disarm`）是急停（含上锁）；正常收尾上锁是 lock（`hid-lock`、`stick_hid_lock`、`POST /v1/hid/lock`，不急停） |
| 续期（租约） | renew（不说「续租」） |
| 租约 | lease |
| 共用租约 / 借用 / 归还 / 持有者 | shared lease / borrow / give back / holder |
| 急停 | emergency stop |
| USB 模式（hid / serial / xinput） | USB mode |
| 手柄 / 手柄模式（USB 模式 xinput） | gamepad / gamepad mode。对外写「XInput（与 Xbox 360 手柄兼容）」/ "XInput (Xbox 360 controller compatible)"，不拿 Xbox 当产品名 |
| 键盘宏 / 手柄宏（宏 JSON 顶层 kind） | keyboard macro / gamepad macro |
| 按一下手柄 / 按住手柄 / 松开手柄 / 扳机 / 摇杆 / 手柄回中（手柄积木） | Press / Hold / Let go / Trigger / Stick / Reset pad |
| 连发 / 拨一下 / 搓招 / 转圈 / 摆动 / 轨迹 / 同时（手柄积木，12-09） | Mash / Flick / Motion / Circle / Wave / Path / Together |
| 轨（「同时」里的一条）/ 不等做完（`async`）/ 一直（`until`）/ 帧 / 力度 / 补偿死区 / 摇杆原样发 | lane / Don't wait / until stopped / frames / strength / Dead-zone mapped / Raw stick values |
| 预览（积木编辑器，手柄宏）/ 上一帧 / 下一帧 | Preview / Previous frame / Next frame |
| 手柄按键 / 摇杆（积木箱分类） | Buttons / Sticks |
| 推到 / 用 … 毫秒（摇杆积木，滑过去） / 死区 / 力度 / 限制在圆内 | to / over … ms / dead zone / push / keep inside circle |
| 扳机 / 摇杆 / 十字键 | trigger / stick / D-pad |
| 键盘鼠标模式（USB 模式 hid，与手柄模式相对） | keyboard and mouse mode |
| 手柄动作（JSON，手柄宏的步骤、`stick pad-send`、`stick_pad_send` 同一套） | gamepad action |
| 手柄引擎（设备里按时刻算出手柄状态的部分） | gamepad engine；首页标题写 a gamepad engine on the device |
| 通道（一个键、一个扳机或一根摇杆） / 片段（通道上的一段变化） | channel / segment |
| 过渡（滑过去） / 振荡 | ramp / oscillation（时间线记录的 curve 值 `ramp` / `osc` 不译） |
| 回中（正文：键全松、扳机归零、摇杆回 0） | reset to neutral；名词 neutral。积木名仍是 Reset pad；单指摇杆写 re-center |
| 接管（同一条通道后开始的片段） / 替换（时间线 `replace`） | take over / replace |
| 上报频率 / 轮询率 | report rate / polling rate |
| 震动 / 玩家灯（电脑发给手柄的） | rumble / player LED |
| 连招 / 搓招（正文） | combo / motion input（积木名仍是 Motion） |
| 手柄输入测试 / 辅助输入 | controller input testing / assistive input |
| 设备管理器（Windows） | Device Manager |
| 动作 | action |
| 时间线 | timeline |
| 绝对指针 | absolute pointer |
| 87 键 | 87-key set (TKL) |
| 监视页 | monitor screen |
| 停止面板 | stop panel |
| 提示条 | toast |
| 状态栏 | status bar |
| 安全描边 | safety border；描述外观时写 amber border around the whole screen |
| 界面风格 | screen style（设备网页的标签是 **Style**） |
| 柔光 / 极简 / 仪器 | Soft glow / Minimal / Instrument（风格名，首字母大写） |
| 屏幕设置 | screen settings（小节标题 Screen settings；设备网页的卡片是 **Screen**） |
| 亮度 | brightness |
| 空闲后调暗 / 空闲后关屏 | dim when idle / turn off when idle |
| 常亮 | always on |
| 应用 | app |
| 清单（manifest.json） | manifest |
| 热加载 | hot reload |
| 宏 | macro |
| 宏播放器 | macro player |
| 当前宏 | current macro |
| 积木编辑器 | block editor |
| 积木箱 | toolbox |
| 字段名（JSON） | field name |
| 扩展字段（宏独有，接口没有） | extension field |
| 主机 | host |
| 主机工具 | host tools |
| 硬件层 | hardware layer |
| 软件层 SDK | software-layer SDK（简称 the SDK） |
| 计划 | plan |
| 拟人风格 / 精确风格 | human style / robot style |
| 前提（guard） | guard |
| 核对（verify） | verification / verify |
| 副屏 | secondary display |
| 主屏 | primary display |
| 前台窗口 | foreground window |
| 巡检 / 巡检间隔（checkpoint_ms） | checkpoint / checkpoint interval（不说「校验点」：校验指格式校验，核对指 verify） |
| 坐标系（计划的 frame） | coordinate frame（与 HID 的「帧」分开） |
| 帧（HID 报告） | frame |
| 单位坐标 | unit coordinates |
| 客户区 | client area |
| 窗口条件 | window query |
| 只编译（dry_run） | dry run |
| 规划时长 | planned duration |
| 同步点 | sync point |
| 闭环指向 | closed-loop pointing |
| 设备在本机（device_local） | device is local（插在跑工具的这台电脑上） |
| 配对码（4 位数字） | pairing code |
| 批次 / 批次标签 | batch / batch tag |
| 停播 | stop playback |
| 应用来源暂停 | app source paused |
| 恢复（急停后应用的按键） | resume（对人写「长按 BOOT 约 1 秒恢复」/ hold BOOT for about 1 second to resume；单击也能恢复但会同时运行当前宏） |
| 已执行 / 已入队 / 已丢弃（HID 计数 executed / sent / dropped） | executed / queued / dropped |
| 轮数（宏的 rounds） | rounds |
| 重启原因（restart_cause） | restart cause |
| 键集 / 扩展键 | key set / extended keys（F13–F24、NUMLOCK） |
| 点按（tap）/ 点击（click） | tap / click（「单击」只指 BOOT 手势） |
| 试运行（宏） | test run（设备屏幕的徽章仍写「试跑」） |
| 试走（宏，`stick macro plan` / `stick_macro_plan`：只报每步会发什么，不按键） | dry-walk |
| 修订号（宏的 rev） | revision（不叫「版本号」：宏不带版本字段） |
| 黑匣子（日志） | black-box log |
| 开机原因 | reset reason |
| 崩溃转储 | crash dump |
| 体检（selftest） | self-test |
| 故障演练（drill） | fault drill |
| 接口参考（官网，由 openapi.json 生成） | API reference |
| 接口定义（openapi.json） | API definition |
| 请求体 / 回复 | request body / reply |
| 错误码 / 通用错误 | error code / common errors |
| 名字表（键名、修饰名、鼠标键、多媒体名） | name tables |
| 用途码 / 修饰位 / 键位（鼠标） | usage code / modifier bits / button bits |
| 操作码（时间线 op） | op code |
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
| Wi-Fi 设置（配网页标题） | Wi-Fi setup |
| 已连接 / 未连接 / 正在连接（配网页） | Connected / Not connected / Connecting |
| 连接中断（配网页，手机掉线） | Disconnected |
| 退出配网（配网页） | Leaving setup |
| 附近的网络 / 其他网络… | Nearby networks / Other network… |
| 已记住的网络 / 已记住 | Saved networks / Saved |
| 忘记（网络） | Forget |
| 刷新 / 扫描中… | Refresh / Scanning… |
| 显示 / 隐藏（密码） | Show / Hide |
| 连接（按钮） | Connect |
| 连接网络 / 获取 IP 地址（连接步骤） | Join network / Get IP address |
| 重试 / 重新输入密码 / 选别的网络 | Try again / Re-enter password / Choose another network |
| 放弃，回到 X | Cancel, go back to X |
| 密码不对 / 找不到这个网络 / 连接超时 / 连上了但没拿到地址 | Wrong password / Network not found / Connection timed out / No IP address |
| 屏幕语言（设备网页「设置」） | Screen language |
| 语言切换（配网页右上角） | 中文 / English（各用本语言写） |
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
| 接口参考（官网文档页） | API reference |
| 常见问题与排错（官网文档页） | FAQ and troubleshooting |
| 设备与屏幕（官网文档页） | Device and screen |
| 下载 openapi.json | Download openapi.json |
| 要签名 / 开放（接口参考的标记） | Signature required / Open |
| 只在内核 / 只在配网期间 | Kernel only / Wi-Fi setup only |
| 会按键 / 会重启 / 可能离线 / 改删数据 | Sends input / Restarts / May go offline / Changes data |
| 参数 / 请求体 / 示例 / 回复 / 错误码（接口参考小标题） | Parameters / Request body / Examples / Reply / Error codes |
| 字段 / 类型 / 必填 / 取值 / 范围 / 说明（表头） | Field / Type / Required / Values / Range / Description |
| 约定 / 地址 / 鉴权 / 分组 / 通用错误 / 名字表 | Conventions / Address / Authentication / Groups / Common errors / Name tables |
| 复制给 AI（官网文档页标题旁的按钮） | Copy for AI |
| 查看 Markdown / 在 Claude 中提问 / 在 ChatGPT 中提问（同一按钮的下拉） | View as Markdown / Ask in Claude / Ask in ChatGPT |
| 全站目录 llms.txt | Docs index llms.txt |
| 更新于 X（文档页标题下） | Updated X |

### 设备屏幕（系统界面，2026-12-01 起有英文版）

代码里写成 `L("中文", "English")`，状态标题在 `status_map.def` 的 `text_en` 列。只用 ASCII；屏幕窄（320×172），放不下就换更短的说法，不缩字号。样张 `uv run --with pillow python tools/ui_mockup.py --crystal --lang en`（`out/ui/crystal-en/`）。

| 中文 | 英文 |
|---|---|
| 键灵（开机页字标） | Keyling |
| 按 BOOT 进入恢复 | Press BOOT for rescue |
| 内核 0.1.0 / 恢复固件 0.1.0（开机页） | Kernel 0.1.0 / Rescue 0.1.0 |
| 正在连接 / 已联网 / 未联网（状态） | Connecting / Connected / Not connected |
| 在线 / 连接中 / 配网中 / 未联网（主页网络状态） | Online / Connecting / Setup / Offline |
| 配网中（主页卡片大字） | Wi-Fi setup |
| 未对时 | Time not set |
| 12月1日 / 星期一 | Dec 1 / Monday |
| 运行 0:13 / 运行 2 天 3 时 | Up 0:13 / Up 2d 3h |
| 扫码连接 | Scan to join |
| 密码 / 无密码 | Password / None |
| 按住 5 秒退出（配网页） | Hold 5s to exit |
| 接收更新 | Receiving update |
| 准备更新 / 正在更新 | Preparing / Updating |
| 写入 内核 B（更新页） | Kernel B（英文只写分区名） |
| 内核 A / 内核 B / 恢复固件（分区） | Kernel A / Kernel B / Rescue firmware |
| 请勿断电 | Don't unplug |
| 待确认 | Pending |
| HID 已解锁 / HID 输出中 / HID 已急停 | HID armed / HID active / Emergency stop |
| 故障 | Fault |
| 配对请求 | Pairing request |
| 单击 BOOT 允许 / 双击拒绝 | Click to allow / Double-click to deny |
| 已配对 | Paired |
| 更新已写入 / 新版本已确认 / 更新失败 / 已回滚 | Update written / New version confirmed / Update failed / Rolled back |
| 上次异常重启 | Unexpected restart |
| Wi-Fi 已保存 | Wi-Fi saved |
| 找设备 / 设备正在闪灯 | Find device / LED is flashing |
| 正在重启 | Restarting |
| 应用出错 | App error |
| 鉴权失败 | Auth failed |
| BOOT 键 / 主机 / 租约到期 / 主机无响应 / USB 断开（急停原因） | BOOT button / Host / Lease expired / Host unresponsive / USB disconnected |
| 按着键 30 秒没有新动作（停止面板，原因 idle） | Keys held 30 s with no new action |
| 程序崩溃 / 中断看门狗 / 任务看门狗 / 看门狗 | Panic / Interrupt watchdog / Task watchdog / Watchdog |
| 数据不完整 / 镜像无效 / 校验不符 / 内存不足 | Incomplete data / Invalid image / Checksum mismatch / Out of memory |
| 没有可用分区 / 无法开始写入 / 无法切换启动分区 / 固件不匹配 | No free slot / Can't start writing / Can't switch boot slot / Wrong firmware |
| 实时控制（监视页） | Live control |
| 就绪 / 运行中 / 完成 / 已停止 / 出错 | Ready / Running / Done / Stopped / Error（完成用成功色，C 仪器顶行写 DONE） |
| 应用按键已暂停（状态栏，急停暂停了应用的按键） | App keys paused |
| 长按 BOOT 恢复（宏播放器空闲页第二行） | Hold BOOT to resume |
| 按键已暂停（宏播放器出错屏标题） | Keys paused |
| 执行中 / 已解锁 / 已上锁（监视页大字） | Active / Armed / Disarmed |
| 网络（来源） | Network |
| 批次 3/7 / 队列 5 / 空闲 / 租约 59 s | Batch 3/7 / Queue 5 / Idle / Lease 59 s |
| 等待按键 | No keys yet |
| 拖动中 / 左键 / 右键 / 中键 / 侧键 | Dragging / Left click / Right click / Middle click / Side click |
| 滚轮 上 / 滚轮 下 / 绝对定位 / 移动 | Wheel up / Wheel down / Absolute / Moving |
| 主机急停 · 键已松开（停止面板） | Host · Keys released（原因只写来源：BOOT / Host / Lease / USB） |
| 队列已清空 / 主机没有续租约 | Queue cleared / Host didn't renew lease |

### 设备网页（2026-12-01 起有英文版）

顶栏右上角 English / 中文 切换；配对后连设备屏幕一起换。窄屏放不下时可用更短的词（如宏列表的「设为当前」窄屏写 **Select**）。积木上的键帽：单按左右修饰键写 LShift / RShift，组合里写 Ctrl / Shift / Win；两种语言相同。

| 中文 | 英文 |
|---|---|
| 首页 / 宏 / 接口 / 设置 / 说明 / 编辑宏 | Home / Macros / API / Settings / Help / Edit macro |
| 配对（按钮） / 已配对 / 离线 / 在线 | Pair / Paired / Offline / Online |
| 配对这个浏览器 / 取消这个浏览器的配对 | Pair this browser / Unpair this browser |
| 要配对 / 先配对 / 只在内核 | Pairing required / Pair first / Kernel only |
| 当前宏 / BOOT 未生效 / 宏播放器 / 开机自动启动 | Current macro / BOOT inactive / Macro player / Start on boot |
| 屏幕 / 界面风格 / 柔光（默认）/ 极简 / 仪器 | Screen / Style / Soft glow (default) / Minimal / Instrument |
| USB 模式 / 电脑认到的是 / 键盘鼠标 / 手柄（XInput）/ 串口（调试）/ 切换并重启 | USB mode / The computer sees / Keyboard and mouse / Gamepad (XInput) / Serial (debug) / Switch and restart |
| 手柄（设备屏幕：主页标识、监视页「手柄模式」） | Gamepad / Gamepad mode |
| 亮度 / 空闲后调暗 / 空闲后关屏 / 从不 | Brightness / Dim when idle / Turn off when idle / Never |
| 常亮 / 省电 / 出厂设置（屏幕快捷按钮） | Always on / Power saving / Defaults |
| 接入 Agent / 常用 / 网页工具 | Connect an agent / Shortcuts / Web app |
| 新建 / 编辑 / 设为当前 / 试运行 / 复制一份 / 导入 / 导出 / 删除 | New / Edit / Set as current / Test run / Duplicate / Import / Export / Delete |
| 移到 TF 卡 / 移回设备 / 没插 TF 卡 | Move to microSD / Move to device / No microSD card |
| 积木 / 手写 / 看 JSON / 收起 JSON | Blocks / Handwritten / View JSON / Hide JSON |
| 开始（帽子积木） / 单次 / 循环 | Start / Once / Loop |
| 积木箱 / 键盘 / 鼠标 / 时间 / 流程（分类） | Toolbox / Keyboard / Mouse / Timing / Flow |
| 点按 / 打字 / 按住 / 松开 / 多媒体 | Tap / Type / Key down / Key up / Media |
| 等待 / 随机等待 / 重复 | Wait / Random wait / Repeat |
| 移到 / 移动 / 点击 / 滚轮 / 横向滚轮 | Move to / Move / Click / Scroll / H-scroll |
| 按住鼠标 / 松开鼠标 / 左键 / 右键 / 中键 / 后退键 / 前进键 | Mouse down / Mouse up / Left / Right / Middle / Back / Forward |
| 向上 / 向下 / 向左 / 向右 / 格 / 次 | Up / Down / Left / Right / notches / times |
| 全部松开 / 全部（键帽） | Release all / All |
| 音量加 / 音量减 / 静音 / 播放 / 暂停 / 下一首 / 上一首 / 停止播放 / 亮度加 / 亮度减 | Volume up / Volume down / Mute / Play / Pause / Next track / Previous track / Stop / Brightness up / Brightness down |
| 录键 / 选键 / 在小屏幕上取点 / 居中 | Record key / Choose key / Pick on the mini screen / Center |
| 显示字段名 / 宏扩展字段 / 与 HID 接口同名的字段 | Field names / Macro extension field / Same field as the HID API |
| 名称 / 添加名称 / 删除名称 | Label / Add label / Remove label |
| 撤销 / 重做 / 折叠 / 展开 / 上移 / 下移 | Undo / Redo / Collapse / Expand / Move up / Move down |
| 拖到这里删除 / 松开删除 | Drop here to delete / Release to delete |
| 一轮约 / 步数 / 毫秒 | Run time / Steps / ms |
| 添加网络 / 忘记 / 网络名称 / 上次连上 | Add network / Forget / Network name / Last connected |
| 时间与时区 / 设备时间 / 设备时区 / 还没校时 | Time and time zone / Device time / Time zone / Not synced yet |
| 设备与固件 / 内核 / 恢复固件 / 内存 / 找设备 / 重启 | Device and firmware / Kernel / Rescue firmware / Memory / Find device / Restart |
| 请求体 / 发送 / 我知道 | Request body / Send / I understand |
| 文档 / 调试 / 调试台 / 全部接口 | Docs / Try / Console / All endpoints |
| 显示子字段 / 隐藏子字段 / N 种写法 / 可选值 | Show child fields / Hide child fields / One of N forms / allowed values |
| 格式化 / 重置 / 符合结构 / N 处问题 / 改成这样 / 仍然发送 | Format / Reset / Matches the schema / N problems / Use this / Send anyway |
| 复制为 / HTTP 原文 / 示例回复 / 正文 / 头 / 填入调试台 | Copy as / Raw HTTP / Example reply / Body / Headers / Try in console |
| 无需签名 / HMAC 签名 / 未配对 / 无法连接 | No signature / HMAC signature / Not paired / No connection |
| 复制（到剪贴板） / 已复制 / 已保存 / 已删除 / 已忘记 | Copy / Copied / Saved / Deleted / Forgotten |
