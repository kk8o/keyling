# 键灵 Keyling 设计

名字：产品名 **键灵 Keyling**（USB 设备名、局域网实例名、开机页、设备网页）。代号 `esp-stick` / `stick` 保留在仓库、命令行、Python 包、协议头（`X-Stick-*`）、mDNS 服务 `_stick._tcp`、设备编号 `stick-xxxxxx` 里，不改。官网 keyling.dev。

设备：微雪 ESP32-S3-LCD-1.47（ESP32-S3R8，16MB Flash，8MB PSRAM，1.47 寸 172×320 ST7789，GPIO38 RGB 灯珠，TF 卡，USB-A 原生 USB）。

目标：Agent 能独立完成写代码、编译、更新、读日志、看屏幕、验 HID 的全过程；设备只通过 Wi-Fi 更新，USB 只用于供电和 HID 键鼠。

## 1. 分层

```
ROM 下载模式   芯片固化，刷不坏；按住 BOOT 插 USB，救砖用
└ 二级引导     IDF 自带，不改：选分区；新版本没确认就回滚
  ├ 恢复固件   factory：Wi-Fi、配网热点、OTA、日志、最小界面；很少更新
  └ 内核       ota_0 / ota_1（A/B）：Wi-Fi、OTA、HID、屏幕、灯、TF 卡、日志、截屏、应用管理、Lua
     └ 应用    存储区 /apps/<id>/：manifest.json + main.lua，热加载
```

## 2. 分区（16MB）

| 分区 | 类型 | 大小 |
|---|---|---|
| nvs | data/nvs | 24K |
| otadata | data/ota | 8K |
| phy_init | data/phy | 4K |
| rescue（恢复固件；不叫 recovery，那是 IDF 的子类型名） | app/factory | 1.5M |
| kernel_a | app/ota_0 | 3M |
| kernel_b | app/ota_1 | 3M |
| coredump | data/coredump | 64K |
| storage | data/littlefs | 其余约 8.3M |

## 3. 更新、确认与恢复

- 应用：推文件，热加载，不重启。
- 内核：签名镜像经 OTA 写入另一槽 → 重启进入待确认 → 电脑端 60 秒内发 `/v1/ota/confirm` → 标记有效；否则重启，引导自动回滚。
- 进恢复的四道保险：自动回滚 → 内核连续崩溃 3 次切恢复 → 开机提示时 2 秒内按 BOOT → ROM 下载模式。
- 恢复固件只在明确要求时由内核写入。

## 4. USB 与 HID

- ESP32-S3 只有一套 USB 物理接口：内核启用 TinyUSB 后，USB 串口 / JTAG（现在的 COM 口）消失，不能自动进下载。所以先做稳 Wi-Fi OTA 与恢复固件（M1），再开 HID（M2）。
- 复合设备：键盘 + 鼠标 + 多媒体键，免驱。
- HID 闸门：应用要在清单里申请 hid 权限；网络发来的 HID 命令要先解锁；限速；任何时候按 BOOT 立即停。
- 自动测试只用 F13–F24 和净位移为零的鼠标动作；电脑端按设备 VID 读 Raw Input 核对。

## 5. 安全

- 固件签名校验（不烧 eFuse，可逆）；控制接口 HMAC 鉴权。
- Secure Boot、Flash 加密要烧 eFuse，不可逆，不做。

## 6. 状态与屏幕

> 系统界面的分层（数据快照 → 主题 → 视图 → 图层）、屏幕分区与图层契约、背光策略，以及换皮、表盘、动态屏等扩展点，见 [ui-arch.md](ui-arch.md)（2026-12-02 设计并实现：主题令牌、三种风格可切换、默认 B「柔光」）。

- 组件只报状态：`status_set / status_clear / status_event`（`stick_status.h`）；每个状态的层、优先级、图标、文字在 `status_map.def` 一处定义。
- 同一份状态三个视图：屏幕、灯珠（只亮安全与故障）、`/v1/status`。
- 屏幕由内核独占，用 LVGL 自带的三层：

| LVGL 层 | 内容 | 谁能画 |
|---|---|---|
| layer_sys | HID 安全标识（输出中整屏琥珀描边、呼吸；已解锁时状态栏键盘标志）、整屏样张预览 | 只有内核 |
| layer_top | 状态栏 24px、提示条、系统页（开机、更新、崩溃、恢复、找设备、设备信息） | 只有内核 |
| screen | 应用区 | 前台应用 |

- 默认横屏 320×172，应用区 320×148。
- 视觉（2026-12-02 起）：固件内置三种风格，默认 B「柔光」——配色与背景照官网深色主题（两团柔光，设备上不透明度是官网的 3 倍，RGB565 屏暗部被压扁），半透明玻璃卡片；A「极简」纯黑底、大字排版、几乎不用框；C「仪器」点阵底、等宽字体、薄荷绿。风格由主题令牌定（`ui_tokens.def` 与只写差异的 `ui_theme_{a,b,c}.def`），设备网页「设置 → 屏幕」或 `stick display --style` 切换，恢复固件固定用 B。卡片、胶囊、键帽、进度、状态点共用 `ui_kit.c`，按令牌 `surface` 画（0 水晶、1 玻璃、2 平面、3 线框）；定稿样张 `tools/ui_styles.py`（系统页）、`tools/ui_directions.py`（主屏）、`tools/ui_brand.py`（标志与开机）。冰蓝是主色，琥珀只给 HID 安全与恢复模式。动效：换页滑入淡入 220 ms、提示条回弹 320 ms、数值过渡 300 ms；阴影每次重画都重算（缓存关着），一直在动的部件不带投光。图标是 `tools/gen_icons.py` 生成的 A8 线性图标，按颜色上色。
- 字号阶梯（屏约 247 ppi，按一臂远可读定，2026-11-30）：次要 20、正文 24、标题与关键值 32、大数字 48；定义在 `stick_ui.h`。一页只放最要紧的几项。
- 单行文字放不下一律循环滚动（`ui_label_marquee`，开头停 1.5 秒），不用省略号截断；单行标签高度必须定成一行（`ui_label_lines`），否则长文本折行撑高、在定高容器里被裁。提示条不透明、高度随文字，最多两行，再长第二行滚动。
- 截屏：PSRAM 里一份完整帧缓冲，`snap` 直接复制；`/v1/ui` 导出 LVGL 对象树（位置、文字）。
- 系统字符串集中在一张表，构建时截字体子集嵌进固件（`tools/gen_font.py`，四档；另有只含数字的 72 号展示字号与 C 风格的等宽子集，只在内核）；完整中文字库是存储区一份 TTF（`/fs/fonts/cjk.ttf`），tiny_ttf 按需画字。
- LVGL 的内存分配走 PSRAM（`stick_display/lv_mem_psram.c`），内部内存留给 Wi-Fi、任务栈与写 Flash 的代码。
- LVGL 与系统界面在 core 1 的界面任务；Lua 在 core 1 另一个任务，优先级和界面任务相同（4，两边按节拍轮流；12-09 之前是 3，界面重画会把它挡住几百毫秒，见 `docs/pad-actions.md` 第 13 节），低于 HID 输出任务与 TinyUSB（5），操作界面时持 LVGL 锁；Wi-Fi 在 core 0。
- 灯珠只给内核报安全与故障，不开放给应用。
- 背光 GPIO48 PWM：空闲调暗、再久关闭；系统页或安全标识出现时点亮。

## 7. 主机工具

命令行 `stick` 与 MCP 同一套：status、build、deploy、push、try、logs、snap、ui、crash、hid_check、rollback、boot（`boot rescue` 切到恢复固件）、identify、usb_flash。另有假设备（照协议实现）和构建归档（按 build id 存 bin、elf、sdkconfig）。

## 8. 先定死的接口

1. 分区表与启动规则
2. 设备协议 `/v1`：info、status、ota、confirm、logs（WebSocket）、snap、ui、crash、apps、eval、fs、hid、reboot、config、identify；HMAC 鉴权；恢复固件实现子集
3. Lua API：sys、log、timer、button、app、kv、fs、json、hid、ui（自写薄绑定，见 docs/lua.md）；应用清单声明权限
4. C 组件头文件：stick_board、stick_status、stick_net、stick_ota、stick_log、stick_display、stick_ui、stick_hid、stick_lua

## 9. 工作包

| 包 | 内容 | 目录 |
|---|---|---|
| A 网络底座 | Wi-Fi（60 秒连不上开配网热点）、mDNS、HTTP + HMAC、OTA 与签名、日志、崩溃转储 | components/stick_net、stick_ota、stick_log |
| B 恢复固件 | 分区表、引导配置、恢复程序、首次配网 | firmware/rescue/、partitions.csv |
| C 硬件驱动 | ST7789 + LVGL + 帧缓冲 + 背光 + 截屏、按键、TF 卡、灯珠 | components/stick_display、stick_button、stick_sd、stick_led |
| D USB HID | 复合描述符、闸门、限速、急停、动作队列 | components/stick_hid |
| E 应用层 | Lua 5.4、沙盒与超时、应用管理器、绑定（含 ui.root） | components/stick_lua |
| F 主机工具 | 命令行、MCP、假设备、HID 回环、构建归档、崩溃解码 | host/ |
| G 集成 | 内核主程序、健康检查与确认、进恢复规则 | firmware/kernel/ |
| H 状态与系统界面 | 状态总线、状态表、状态栏、系统页、提示条、安全层、字体子集 | components/stick_status、stick_ui |

## 10. 里程碑

- M0 环境与点亮（USB）：装 IDF；屏幕、灯、Wi-Fi、按键跑通；核对偏移、颜色顺序、SPI 时钟、横竖屏；串口截屏打通
- M1 远程活下去：恢复固件 + 内核 OTA + 日志 + 确认回滚；之后 USB 只救砖
- M2 HID
- M3 应用层：Lua + 应用管理 + 屏幕绑定
- M4 Agent 工作流：MCP 全套、CLAUDE.md

M0、M1 记录见 docs/m0.md、docs/m1.md；M2–M4 见 docs/m2-m4.md。

## 11. 版本（2026-11-30 核对）

| 项 | 版本 |
|---|---|
| ESP-IDF | v6.1.1（EIM 0.23.0 安装，含 mcp 功能） |
| espressif/esp_lvgl_port | 2.9.2（IDF ≥ 5.2，LVGL 8–9） |
| lvgl/lvgl | 9.6.0 |
| espressif/esp_tinyusb | 3.0.1（IDF ≥ 5.3） |
| espressif/led_strip | 3.1.1 |
| espressif/mdns | 1.15.1 |
| joltwallet/littlefs | 1.23.3 |
| espressif/cjson | 1.7.19~2 |
| Lua | 5.4.7（lua.org 源码，SHA-256 核对后放进 components/stick_lua/lua） |
| Python mcp（主机） | 2.3.0 |
| Python tzlocal / tzdata（主机，取本机时区） | 5.4.5 / 2026.6（IANA 2026f） |

Lua 界面绑定：luavgl 自称开发中、绑定 LVGL 9.1.1，与 9.6 不兼容，改为自写薄绑定（`ui` 模块，只包常用控件与属性）。
