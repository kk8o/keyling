# 在线刷机

目标：在官网 keyling.dev 上点一下按钮，用浏览器给一块新开发板装好官方固件，不装 ESP-IDF、不装 `stick`。开发者自己编译固件的路线不变，仍按 `docs/getting-started.md`。

状态：**2026-12-02 0.1.0 正式发布**（`/firmware/0.1.0-8a70968b/`，内核 f280ef12、恢复固件 8c7380f3、网页 0.1.0+475d4c04，channel stable、verified；同一份发布包合成的完整镜像也发在 GitHub Releases 与微雪固件社区）。此前：2026-12-01 第一版以**测试版**上线（当时用 ESP Web Tools，界面只有英文）；同日换成自己写的安装程序（esptool-js，中英双语，第 1 节）。已做：`stick release`（发布包）、官网安装页 keyling.dev/install 与 /en/install、0.1.0 发布包：最早是内核 0edc3cc7、恢复固件 117d257b（`/firmware/0.1.0-60165e57/`，下面的实测用的都是它）；12-01 晚换成中英双语的内核 b6ee5a25、恢复固件 0f9f1de4（`/firmware/0.1.0-77248583/`，网页 1.0.0+f44bc785，签名密钥同一把），12-01 晚经线上安装页全新安装验过（第 4 节）。**第 4 节真机验证**：自写安装程序 12-01 在真机上验过全新安装与只更新固件（第 1–3、5 项与配对），剩跑示例宏与经 Wi-Fi 更新，验过之后 `stick release --verified` 重新打包，安装页才去掉「测试版」提示。

## 1. 方案

自己写安装程序（`site/src/scripts/flasher.ts`），底层用乐鑫的 [esptool-js](https://github.com/espressif/esptool-js)（0.7.1，npm 包，官网构建时打包，按需加载）：浏览器经 Web Serial 连芯片的下载模式，写入各块镜像。不用 ESP Web Tools：它的界面只有英文、写死在库里，擦不擦由 manifest 的开关间接决定，还带着用不上的 Improv 配网。自己写的好处：

- 文字跟官网走中英双语（文字表 `site/src/i18n/<语言>/flasher.ts`）。
- 流程按键灵来：选串口（只列乐鑫的 USB 设备，VID 0x303A）→ 连下载模式、认芯片与 Flash 大小，同时下载固件并按 `release.json` 核对每个文件的大小与 SHA-256 → 显示芯片、Flash、版本、安装方式，**人确认后才动 Flash** → 全新安装先擦整片 → 逐块写入，每块写完让芯片算 Flash 上那段的 MD5 与本地比对 → 复位 → 提示拔下重插。
- 出错时按阶段说清楚：连不上（没进下载模式）、串口被占用、芯片不对、Flash 太小、下载或校验失败（设备没动）、写入中断（重新进下载模式再装，不会变砖）；附可复制的详细日志。
- 写入期间屏幕常亮（Wake Lock）、离开页面要确认、对话框不能用 Esc 关。

Web Serial 只能在 HTTPS 页面上用；.dev 整个后缀强制 HTTPS，keyling.dev 天然满足。

## 2. 烧哪几块（按 `partitions.csv`）

| 偏移 | 内容 | 来源 | 说明 |
|---|---|---|---|
| `0x0` | 引导程序 | `firmware/rescue/build/bootloader/bootloader.bin` | 必烧 |
| `0x8000` | 分区表 | `firmware/rescue/build/partition_table/partition-table.bin` | 必烧 |
| `0xF000` | otadata | 生成（见第 4 节） | 决定开机进哪个槽 |
| `0x20000` | 恢复固件 | 发版构建，约 1.5 MB | 必烧 |
| `0x1A0000` | 内核（kernel_a） | 发版构建，约 1.9 MB | 建议一起烧，省掉一次 Wi-Fi 更新 |
| `0x7B0000` | 存储区（LittleFS） | 生成：设备网页、完整字库、示例应用 | 只在「全新安装」时烧，会清掉设备上的应用与数据 |

页面给两个选项：**全新安装**（擦除整片 Flash，烧以上全部）与**只更新固件**（不擦除，烧引导程序、分区表、otadata、两个固件；保留 NVS 里的 Wi-Fi 与配对密钥、存储区里的应用）。只更新固件也要烧 otadata：设备原来可能跑在 kernel_b，不改 otadata 新内核不会被选中。

两个选项的差别由安装程序自己决定，读的是 `release.json` 的文件表：

| 选项 | 擦除 | 写入 |
|---|---|---|
| 全新安装 | 先擦整片 Flash | `release.json` 里的全部文件 |
| 只更新固件 | 不擦 | 除 `storage.bin` 以外的文件 |

`stick release` 仍照旧生成两份 ESP Web Tools 格式的 manifest（`manifest-full.json`、`manifest-update.json`），给想用 ESP Web Tools 或别的工具的人；官网安装页不用它们。

存储区镜像的内容（`stick release` 生成）：完整字库 `/fonts/cjk.ttf`、设备网页 `/www/`（要先 `stick www build`）、仓库 `apps/` 下的应用、`examples/macros/` 的示例宏。自启动应用存在 NVS 里，全新安装后没有自启动应用，要在设备网页上设。镜像用 littlefs-python 生成（版本与 esp_littlefs 组件的 `image-building-requirements.txt` 一致，块 4096、文件名上限 64、文件名按 UTF-8），只含用到的块，不补到分区大小。

## 3. 用户流程

1. 用 Chrome / Edge 打开 keyling.dev/install。
2. **按住 BOOT 插上 USB**，进芯片的下载模式。内核把 USB 设成 HID，平时没有串口，只能这样进。页面配一张图示。
3. 点「全新安装」或「只更新固件」，在浏览器弹窗里选串口；对话框显示芯片、Flash、版本后点「开始安装」，等一两分钟。
4. 刷完**拔下重新插上**（这次不按 BOOT）：按住 BOOT 进的下载模式不会自己退出。
5. 设备开机后打开配网热点，手机配网（`docs/getting-started.md` 第 5 步）。只更新固件的设备沿用原来的网络，跳过这一步。
6. 浏览器打开设备网页，单击 BOOT 完成配对；或把首页「接入 Agent」卡片里的那段话复制给 Agent。

配对走现成的「按 BOOT 经 Wi-Fi 配对」，网页刷机不需要像 `stick usb-flash` 那样经串口写配对密钥。

## 4. 待验证：刷完直接进内核

引导程序看 otadata 选槽：otadata 是空的就进 factory（恢复固件）。要刷完直接进内核，需要一份指向 kernel_a 的 otadata，而且不能让内核处于「待确认」状态：开了回滚（`BOOTLOADER_APP_ROLLBACK_ENABLE`），待确认的内核 60 秒内没有主机确认就会回滚，而网页刷机的用户手上没有主机工具。

做法（已实现，`host/stick/release.py` 的 `otadata_image`）：第一个扇区写一份 `esp_ota_select_entry_t`，`ota_seq = 1`（指向 ota_0 = kernel_a）、状态 `ESP_OTA_IMG_VALID`、crc 按 ESP-IDF `otatool.py` 的算法；第二份留空。内核只在状态是「待确认」时才走确认与回滚（`stick_ota.c`），`VALID` 不触发。

**还必须在真机上验证**（清单）：

1. 全新安装：刷完重新插上，直接进内核、不回滚，屏幕正常，进配网。
2. 配网后 `/v1/info` 正常，`ota` 里运行槽是 kernel_a、状态 valid。
3. 存储区镜像挂得上（日志没有「存储区挂不上，格式化」），设备网页、完整字库、应用、示例宏都在。
4. 按 BOOT 配对、跑示例宏。
5. 只更新固件：刷完 Wi-Fi、配对、应用还在；原来跑在 kernel_b 的设备刷完进 kernel_a。
6. 之后经 Wi-Fi 的 `stick deploy` 照常能更新、能回滚。

**12-01 实测（ESP Web Tools 版，全新安装，同一份 0.1.0 发布包）**：刷完重新插上直接进内核，屏幕正常、进配网；配网后 `stick info` 显示运行 kernel_a（valid）、引导 kernel_a、kernel_b 空，开机 40 多分钟没有回滚；设备网页与 `llms.txt` 都能从设备取到（存储区挂上了）。第 1、2 项通过，第 3 项部分通过（字库、应用、示例宏没逐个查）。擦除后主机原来的配对密钥失效（`stick status` 报 `bad_mac`），要重新 `stick pair --wifi`。
**12-01 实测（自写安装程序，本地 `npm run preview`，同一份 0.1.0 发布包，Chrome）**：

- 只更新固件：刷完开机直接进 kernel_a（valid），过 60 秒回滚窗口不回滚；Wi-Fi 自动连上、配对还在、设备网页在。第 5 项通过（这次设备本来就在 kernel_a，「原来在 kernel_b」的情况没测）。
- 全新安装：擦整片后开机进 kernel_a（valid）、kernel_b 空，不回滚；屏幕进配网，配网后连上；`stick pair --wifi` 单击 BOOT 配对成功；日志「存储区已挂载」，`/fonts/cjk.ttf`、应用 clock / hello / macro、示例宏「画图测试」、设备网页与 `llms.txt` 都在。第 1–3 项通过，第 4 项配对通过。
- 未测：第 4 项的跑示例宏（会往电脑上按键）、第 6 项经 Wi-Fi `stick deploy` 更新与回滚。

**12-01 晚换成双语构建**（`stick release --kernel b6ee5a25 --rescue 0f9f1de4`，未加 `--verified`）：两个构建都经 Wi-Fi `stick deploy` 跑在真机上、`selftest --quick` 通过，但这份发布包本身还没经网页刷机，上面的清单要对它再走一遍（至少第 1–3、5 项），过了再 `--verified`。线上 6 个镜像的哈希与本地一致；旧的 `0.1.0-60165e57/` 留在服务器上。

**12-01 晚实测（keyling.dev 线上安装页，双语发布包 0.1.0-77248583，全新安装）**：刷完开机直接进配网；手机配网时配网页的中文 / English 切换带着屏幕一起换（设备语言随之存成 English）。配网后运行 kernel_a（valid）、kernel_b 空，开机过 60 秒不回滚，开机原因 poweron；构建号内核 b6ee5a25、恢复固件 0f9f1de4。`stick pair --wifi` 单击 BOOT 配对成功。日志「存储区已挂载」「字库已载入 4 档」；`/fonts/cjk.ttf`、应用 clock / hello / macro、示例宏「画图测试」（是当前宏，宏播放器没自动启动：开机自启记在 NVS，擦除后要重新打开）、设备网页 1.0.0+f44bc785、`llms.txt` 与 wheel 都在；TF 卡原有内容不受影响。时区回到默认 Asia/Shanghai，`stick tz` 同步。第 6 项：经 Wi-Fi `stick deploy` 上 kernel_b 并确认（23 秒），`stick rollback` 回到 kernel_a（valid），通过。屏幕中英切换截屏正常。至此第 1–3、5、6 项与配对都通过；未测：跑示例宏（会往电脑上按键）、只更新固件时「原来在 kernel_b」的情况。

**12-02 实测（keyling.dev 线上安装页，发布包 0.1.0-19fd8f0d = 内核 4ca641dd / 恢复固件 4a5325e8，官方密钥，Chrome）**：清单 6 项全部通过。

- 只更新固件（第 5 项，设备原来跑在 **kernel_b**）：刷完开机进 kernel_a（valid），kernel_b 显示 undefined（otadata 第二份留空，旧内核还在），开机过 60 秒不回滚；Wi-Fi 4 秒自动连上，记住的 2 个网络、配对、应用、自启、当前宏、时区都在。「原来在 kernel_b」这一情况补上了。
- 全新安装（第 1–3 项）：开机进配网，手机配网（强制门户自动弹出配网页）后运行 kernel_a（valid）、kernel_b 空，过 60 秒不回滚；日志「存储区已挂载」「字库已载入 4 档」，没有格式化；`/fonts/cjk.ttf`、应用 clock / hello / macro、示例宏「画图测试」、设备网页 1.0.0+e0cf48c0、`llms.txt`、`llms.en.txt` 与 wheel 都能取到。宏播放器没自启、时区回 Asia/Shanghai，与 12-01 一样（都记在 NVS，擦除后要重设）。配网期间日志有一条 `httpd_accept_conn: error in accept (23)`（连接数满，手机门户探测并发），之后正常。
- 第 4 项：`stick pair --wifi` 单击 BOOT 配对成功；`stick macro run 画图测试` 在主屏 1920×1080、输入法英文下 33 秒跑完，画图里鹈鹕骑自行车与英文句子完整。
- 第 6 项：经 Wi-Fi `stick deploy` 把本机构建 2fbd6690 推上 kernel_b 并确认（16.5 秒，时区自动同步），`stick rollback` 回到 kernel_a（valid）。

**12-02 晚实测（keyling.dev 线上安装页，正式发布包 0.1.0-8a70968b = 内核 f280ef12 / 恢复固件 8c7380f3，官方密钥，全新安装 + 只更新固件）**：清单 6 项全部通过。

- 全新安装（第 1–2 项）：配网后运行 kernel_a（valid）、kernel_b 空，开机过 60 秒不回滚，开机原因 poweron；`stick info --latest` 判定与官网发布包一致，签名密钥「官方」。
- 第 3 项：日志「存储区已挂载」「字库已载入 4 档」，没有格式化；`/fonts/cjk.ttf`、应用 clock / hello / macro、示例宏「画图测试」、设备网页 0.1.0+475d4c04、`llms.txt` 与 `llms.en.txt` 都在。配网期间照旧有一条 `httpd_accept_conn: error in accept (23)`。时区回默认，`stick tz` 同步。
- 第 4 项：`stick pair --wifi` 单击 BOOT 成功（`--url` 要写在子命令前：`stick --url http://<IP> pair --wifi`）；`stick macro run 画图测试` 在主屏 1536×864（缩放后）下约 17 秒跑完 271 步，画图里鹈鹕骑自行车与英文句子完整。试跑完播放器显示「没有宏」（全新安装后没有当前宏），之后单击 BOOT 按单次又跑了一遍，也完整。
- 第 6 项：经 Wi-Fi `stick deploy kernel --no-build` 把本机构建 d31dc1de 推上 kernel_b 并确认（16.1 秒），`stick rollback` 回到 kernel_a（valid）。
- 第 5 项（只更新固件，设备原来跑在 kernel_a、kernel_b 是 d31dc1de）：刷完开机进 kernel_a（valid），kernel_b 显示 undefined（otadata 第二份留空，旧内核还在），开机过 60 秒不回滚；Wi-Fi 自动连上，记住的网络、配对（原密钥照用）、应用、当前宏「画图测试」、时区 Australia/Sydney、语言、设备网页 0.1.0+475d4c04 都在，日志没有格式化。

**12-03 实测（本机 `npm run preview` 的安装页，正式发布包 0.1.1-192175fb = 内核 a28d81ba / 恢复固件 8653dfe6，官方密钥，Chrome，只更新固件）**：设备原来跑在 kernel_b、kernel_a 空；刷完开机进 kernel_a（valid），kernel_b 显示 undefined，开机原因 poweron，过 60 秒不回滚。Wi-Fi 自动连上（记住的 2 个网络都在），配对原密钥照用，应用 clock / hello / macro、当前宏「画图测试」、时区 Australia/Sydney、设备网页 0.1.1+e8363548 都在；日志「存储区已挂载」「字库已载入 4 档」，没有格式化。第 6 项：经 Wi-Fi `stick deploy kernel --no-build` 上 kernel_b 并确认（25.3 秒），`stick rollback` 回到 kernel_a（valid）。第 5、6 项通过；全新安装这次没测（安装程序与分区布局与 0.1.0 相同，0.1.0 正式包已验过）。之后以 `--verified` 重打包，目录与镜像哈希不变。

**12-03 午实测（本机预览安装页，发布包 0.1.1-7f32242f = 内核 3f023e8f / 恢复固件 05b04e9d，带开机不花屏的修复，版本号仍 0.1.1，Chrome，只更新固件）**：设备原来跑在 kernel_a 的旧内核 a28d81ba；刷完开机进 kernel_a（valid）、运行新内核 3f023e8f，恢复固件换成 05b04e9d，过 60 秒不回滚。记住的网络、配对、宏播放器自启、当前宏、时区、设备网页 0.1.1+fe9d1ace 都在，日志「存储区已挂载」「字库已载入 4 档」，没有格式化。第 6 项：经 Wi-Fi `stick deploy kernel --no-build` 上 kernel_b 并确认（25.8 秒），`stick rollback` 回到 kernel_a（valid）。之后以 `--verified` 重打包，目录不变。注意：第一次误在 keyling.dev 线上页面刷了旧包（内核 a28d81ba），验证前先核对安装页的地址。这次拔插开机原因报了一次 `brownout`（插 USB 时供电抖动），之后正常。

**12-05 实测（本机 `npm run dev` 的安装页，发布包 0.1.2-dde408a3 = 内核 d09e2a12 / 恢复固件 08b6945d，官方密钥，只更新固件）**：设备原来跑在 kernel_a 的 0.1.1 内核 3f023e8f，kernel_b 空；刷完开机进 kernel_a（valid）、运行 d09e2a12，恢复固件换成 08b6945d，过 60 秒不回滚，开机原因 poweron。记住的 2 个网络、配对、应用 clock / hello / macro、时区 Australia/Sydney、设备网页 0.1.2+b54bf681 都在，日志「存储区已挂载」「字库已载入 4 档」，没有格式化。第 6 项：经 Wi-Fi `stick deploy kernel --no-build` 上 kernel_b 并确认（20.5 秒），`stick rollback` 回到 kernel_a（valid）。第 4 项跑示例宏（会往电脑上按键）这次没做。之后以 `--verified` 重打包，目录不变。这版固件与 0.1.1 只差版本号。

**12-09 备好 0.1.3 的发布包，还没发布**（`stick release --kernel adf8daa3 --rescue 6e236c0f` → `out/release/firmware/0.1.3-a6faca40`，channel beta、未加 `--verified`；存储区带网页 0.1.3+ff28594a、应用 clock / hello / macro（0.5.1）、示例宏「画图测试」「手柄示例」）。内核 adf8daa3 已经 Wi-Fi `stick deploy` 跑在真机上（手柄模式 `pad-engine`、`pad-check` 通过，键盘鼠标模式 `selftest` 8/8 是在只差版本号与当前宏逻辑的上一版 6a7b46e1 上跑的）；恢复固件 6e236c0f 只编译了、没上过真机，这份发布包也还没经网页刷机。分支 `xinput` 没合 main、没推送；站长的动手实机项做完、合并后要重新打包再发。

**12-09 傍晚实测（本机 `npm run dev` 的安装页，发布包 0.1.3-a6faca40 = 内核 adf8daa3 / 恢复固件 6e236c0f，官方密钥，站长在自己的浏览器里刷，只更新固件）**：设备原来跑在 kernel_b 的同一版内核 adf8daa3、USB 模式 xinput；刷完开机进 kernel_a（valid），kernel_b 显示 undefined，恢复固件槽是 6e236c0f（valid），开机原因 poweron，过了 60 秒回滚窗口（核对时已运行 300 秒）没回滚，没有崩溃转储。Wi-Fi 自动连上（记住的 2 个网络还在），配对还在，USB 模式仍是 xinput 且电脑认到手柄，界面风格、亮度、语言没变；设备网页 0.1.3+ff28594a、应用 clock / hello / macro 0.5.1、宏「手柄测试」「画图测试」与两种模式各自的当前宏都在。自启动应用原来就没设，刷完播放器没在跑，手动启动后正常。手柄模式检查：`stick pad-check` 33/33，`stick pad-engine` 6/6（同一份报告 100/100、不丢边 20/20、转圈上报 995.5 Hz），手柄宏（同时三轨、循环 3 轮 1500.0 ms 无停顿、搓招、经播放器停下 79 ms）都对。之后 `stick boot rescue` 切到恢复固件：6e236c0f 正常启动（运行 rescue、valid，开机原因 sw），Wi-Fi 连上、配对还在，屏幕「恢复模式 · 恢复 0.1.3 · 等待推送内核」，没有崩溃转储；再 `stick boot kernel` 切回 kernel_a（valid），USB 模式仍是 xinput、网页在，`stick pad-check` 33/33。再切到键盘鼠标模式（`stick usb hid`，电脑前台是 Chrome、没有远程桌面）：`stick selftest` 8/8（回环 12/12、时间线节奏误差中位 0.7 / p95 2.2 ms、绝对指针误差 0 px、租约 1.99 秒松开、急停 37 ms），`stick hid-check` 12 个键与鼠标都对；切回 xinput 后 `pad-check` 33/33，手柄模式的当前宏仍是「手柄测试」。

**12-09 晚实测全新安装（同一个发布包 0.1.3-a6faca40，本机 `npm run dev` 的安装页，站长在自己的浏览器里刷）**：擦除整片 Flash 后开机进 kernel_a（valid），kernel_b 空，恢复固件 6e236c0f（valid），开机原因 poweron，没有崩溃转储；站长用手机重新配网（记住 1 个网络），配对已清掉，经 Wi-Fi 重新配对（单击 BOOT 允许）后正常。存储区镜像的内容都在：完整字库、设备网页 0.1.3+ff28594a（22 个文件）、应用 clock / hello / macro 0.5.1、示例宏「画图测试」「手柄示例」；USB 模式回到默认的键盘鼠标，屏幕风格、亮度、语言是默认值，自启动应用为空。键盘鼠标模式：播放器启动后当前宏是「画图测试」，`stick selftest` 8/8、`stick hid-check` 通过；切到手柄模式：当前宏自动是「手柄示例」，`stick pad-check` 33/33、`stick pad-engine` 通过，`stick macro plan 手柄示例` 正常。之前设备上手写的「手柄测试」随全新安装清掉了（没来得及备份）。至此这个发布包的全新安装、只更新固件、恢复固件启动、两种 USB 模式都在真机上验过；随后 `stick release --kernel adf8daa3 --rescue 6e236c0f --channel stable --verified` 重新打包：六个镜像与刷过的那份逐字节相同（目录名按内容算，仍是 `0.1.3-a6faca40`，只有 release.json 变成 stable、verified）。打包时注意：合并切到 main 后，git 按本机 `core.autocrlf=true` 把改过的 `apps/macro/*.lua`、`manifest.json`、示例宏在工作区里换成了 CRLF，存储区镜像就和验过的那份不同了（内容一样、只差换行）；先把这几个文件按仓库里的 LF 写回再打。

**12-09 晚核对设备自带的两个 Python 安装包（存储区里的 `/sdk/stick-0.1.3-py3-none-any.whl`、`/sdk/stick_sdk-0.1.3-py3-none-any.whl`，设备网页 0.1.3+ff28594a）**：两个包的 .py 与仓库逐个相同（主机工具 27 个、SDK 16 个），版本 0.1.3。照 `llms.txt` 的写法从设备装：`uvx --from http://<设备>/sdk/stick-0.1.3…whl stick --url … pair --wifi` 配对（单击 BOOT；领到的是设备现有的密钥，存进 `~/.esp-stick/secrets/devices.json`，仓库里那份与网页的配对照常能用），之后 `info`、`pad state`、`macro ls`、`macro plan`、`pad-send --dry`、Windows 上 `pad-check` 33/33 都对；`stick-mcp` 起来 77 个工具，`stick_info`、`stick_pad`、`stick_macro_ls`、`stick_pad_send`（dry_run）、`stick_macro_plan` 正常。SDK 两个包一起装（`--with`）：`session.usb()`、`session.pad.state()`、`pad.send(dry_run=True)`、`session.macros.list|check|plan` 正常，手柄模式下键盘计划在发之前就报 `wrong_usb_mode`（Python 与 `stick-sdk-mcp` 的 `run_plan` 都是），会话结束设备是上锁的；`stick-sdk-mcp` 10 个工具，`screen` 正常。没有真的发手柄或键盘动作。顺带发现：这台电脑 uv 的默认缓存装 `pywin32`（`mcp` 的依赖）时报 os error 32 删不掉临时目录，拿已发布的 0.1.2 安装包对照也一样，换一个空的 `UV_CACHE_DIR` 就好——是本机缓存的问题，不是安装包的。

验证不过的退路是只烧恢复固件，再由恢复固件经 Wi-Fi 装内核，但那需要用户有 `stick`。

## 5. 签名与信任

本项目开的是「不烧 eFuse、只验签」（`SECURE_SIGNED_APPS_NO_SECURE_BOOT`）。ESP-IDF v6.1.1 的 `components/bootloader_support/src/secure_boot_v2/secure_boot_signatures_app.c` 里，经 Wi-Fi 更新时验签用的信任公钥取自**当前正在运行的固件**的签名块（日志 `Take trusted digest key(s) from running app`）。

推论：

- 网页刷的是官方密钥签名的固件，这些设备以后只接受官方签名的 Wi-Fi 更新。
- 开发者要用自己编的固件，先 `stick usb-flash` 换成自己的钥，之后才能 `stick deploy`。反过来也一样。
- 验签失败时的报错要改清楚：直接说「这台设备认的是另一把签名密钥」，并指向 USB 重刷。（12-02 已做：设备在 `/v1/info` 的 `ota.sign_key` 报自己认的公钥摘要，`stick deploy` 上传前比对、不同就报 `wrong_key` 不上传；设备验签失败时也分辨出另一把密钥、回 400 `wrong_key`；主机认得出官方密钥（`release.OFFICIAL_KEY_DIGEST`），`stick info` 显示「签名密钥 官方 / 本机 / 另一把」。旧固件不报摘要时退回设备验签，`bad_image` 的报错里也补了换钥的办法。）
- 官方签名密钥只放在发版的那台电脑上，不进 CI、不进仓库。
- 不写代码的用户需要更新途径：官网「只更新固件」再刷一次；以后可加从 GitHub Releases 拉官方版本的更新。

## 6. 浏览器

| 浏览器 | Web Serial |
|---|---|
| Chrome、Edge、Opera 桌面版 | 支持 |
| Firefox 桌面版 | 151 起支持（2026-05） |
| Safari、iOS 上的所有浏览器 | 不支持 |

页面先检测 `navigator.serial`，没有就提示换浏览器，或改用 `stick usb-flash`。

## 7. 托管

- manifest 与各块镜像放在 keyling.dev 同源，避开跨域问题：`/firmware/<版本>-<内容哈希前 8 位>/` 放镜像、两份 manifest 与 `release.json`，内容变了目录名就变，服务器长缓存。
- 体积：引导程序、分区表、两个固件合计约 3.5 MB；存储区镜像 8.3 MB，但大部分是空白，esptool 传输时压缩。
- `/firmware/latest/` 只放两份 manifest 与 `release.json` 的副本，镜像路径指回版本目录，不缓存；发版只换这三个小文件。`release.json` 写各文件的偏移、大小与 SHA-256、两个构建号、签名密钥摘要；安装页按它下载、核对、写入，并显示版本。
- esptool-js 在官网构建时打进 `/_astro/`（文件名带内容哈希，长缓存），整站没有第三方请求。
- 部署见 `deploy/README.md`。

## 8. 可选：Improv Wi-Fi

在恢复固件里加 Improv Serial，刷完直接在网页里填 Wi-Fi，省掉手机连热点这一步。只在恢复固件里做（内核的 USB 是 HID，没有串口）。恢复固件分区末尾现在空出约 43 KB（12-02 晚 8c7380f3，44228 字节），够放 Improv。第一版不做，热点配网已经能用。

## 9. 工作包

1. **`stick release`**（已做）：从 `out/builds/` 的归档里取两个固件（默认最近一次，可指定构建号；`--build` 先构建），核对同一把密钥签名、同一份分区表；产出引导程序、分区表、otadata、两个固件、存储区镜像（`--no-storage` 不带）、两份 manifest 与 `release.json`；放进 `out/release/firmware/`，官网构建时拷进站点。
2. **真机验证**（第 4 节）：网页刷一块板，确认直接进内核、不回滚、能配网、能配对。
3. **安装页与安装程序**（已做，`site/src/components/pages/Install.astro`、`site/src/scripts/flasher.ts`）：安装按钮、进下载模式的图示、浏览器检测、「全新安装」与「只更新固件」两个选项、确认与进度对话框、刷完之后的下一步；中英双语。
4. **验签失败的报错**（第 5 节，12-02 已做）与文档说明：官方固件和自编固件的区别、怎么互相切换。
5. 可选：Improv Serial（第 8 节）。
