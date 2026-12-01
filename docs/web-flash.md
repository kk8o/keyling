# 在线刷机

目标：在官网 keyling.dev 上点一下按钮，用浏览器给一块新开发板装好官方固件，不装 ESP-IDF、不装 `stick`。开发者自己编译固件的路线不变，仍按 `docs/getting-started.md`。

状态：2026-12-01 第一版以**测试版**上线。已做：`stick release`（发布包）、官网安装页 keyling.dev/install、0.1.0 发布包（内核 0edc3cc7、恢复固件 117d257b）。**未做：第 4 节的真机验证**，验过之后 `stick release --verified` 重新打包，安装页才去掉「测试版」提示。

## 1. 方案

用 [ESP Web Tools](https://esphome.github.io/esp-web-tools)（ESPHome、WLED、Tasmota 的网页安装器都用它）：浏览器经 Web Serial 连芯片的下载模式，esptool-js 烧写。页面上一个 `<esp-web-install-button manifest="...">`，配一份 manifest 描述芯片与各块镜像的偏移。支持 ESP32-S3 的原生 USB；可选「擦除后全新安装」；可选 Improv Wi-Fi（刷完在网页里配网）。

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

两个选项各一份 manifest，擦不擦由 ESP Web Tools 的 `new_install_prompt_erase` 决定（10.5.2 实测，固件不带 Improv 时）：

| manifest | `new_install_prompt_erase` | 对话框 |
|---|---|---|
| `manifest-full.json` | 不带 | 不询问，总是先擦除整片 |
| `manifest-update.json` | `true` | 出现 Erase device 复选框，默认不勾，不勾就不擦 |

库里没有「不询问也不擦除」的组合，所以「只更新固件」要用户别勾那个框；安装页读到的更新 manifest 不带这一项时会停用「只更新固件」按钮。

存储区镜像的内容（`stick release` 生成）：完整字库 `/fonts/cjk.ttf`、设备网页 `/www/`（要先 `stick www build`）、仓库 `apps/` 下的应用、`examples/macros/` 的示例宏。自启动应用存在 NVS 里，全新安装后没有自启动应用，要在设备网页上设。镜像用 littlefs-python 生成（版本与 esp_littlefs 组件的 `image-building-requirements.txt` 一致，块 4096、文件名上限 64、文件名按 UTF-8），只含用到的块，不补到分区大小。

## 3. 用户流程

1. 用 Chrome / Edge 打开 keyling.dev/install。
2. **按住 BOOT 插上 USB**，进芯片的下载模式。内核把 USB 设成 HID，平时没有串口，只能这样进。页面配一张图示。
3. 点「全新安装」或「只更新固件」，在弹窗里选串口，按对话框确认，等一两分钟。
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
5. 只更新固件：不勾 Erase device，刷完 Wi-Fi、配对、应用还在；原来跑在 kernel_b 的设备刷完进 kernel_a。
6. 之后经 Wi-Fi 的 `stick deploy` 照常能更新、能回滚。

验证不过的退路是只烧恢复固件，再由恢复固件经 Wi-Fi 装内核，但那需要用户有 `stick`。

## 5. 签名与信任

本项目开的是「不烧 eFuse、只验签」（`SECURE_SIGNED_APPS_NO_SECURE_BOOT`）。ESP-IDF v6.1.1 的 `components/bootloader_support/src/secure_boot_v2/secure_boot_signatures_app.c` 里，经 Wi-Fi 更新时验签用的信任公钥取自**当前正在运行的固件**的签名块（日志 `Take trusted digest key(s) from running app`）。

推论：

- 网页刷的是官方密钥签名的固件，这些设备以后只接受官方签名的 Wi-Fi 更新。
- 开发者要用自己编的固件，先 `stick usb-flash` 换成自己的钥，之后才能 `stick deploy`。反过来也一样。
- 验签失败时的报错要改清楚：直接说「这台设备认的是另一把签名密钥」，并指向 USB 重刷。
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
- `/firmware/latest/` 只放两份 manifest 与 `release.json` 的副本，镜像路径指回版本目录，不缓存；发版只换这三个小文件。ESP Web Tools 的 manifest 没有校验和字段，各文件的大小与 SHA-256、两个构建号、签名密钥摘要写在 `release.json`（安装页读它显示版本）。
- 刷机库 ESP Web Tools 自托管在 `/vendor/esp-web-tools-<版本>/`，整站没有第三方请求。
- 部署见 `deploy/README.md`。

## 8. 可选：Improv Wi-Fi

在恢复固件里加 Improv Serial，刷完直接在网页里填 Wi-Fi，省掉手机连热点这一步。只在恢复固件里做（内核的 USB 是 HID，没有串口）。恢复固件分区末尾现在空出约 23 KB（5558130 压过体积），够放 Improv。第一版不做，热点配网已经能用。

## 9. 工作包

1. **`stick release`**（已做）：从 `out/builds/` 的归档里取两个固件（默认最近一次，可指定构建号；`--build` 先构建），核对同一把密钥签名、同一份分区表；产出引导程序、分区表、otadata、两个固件、存储区镜像（`--no-storage` 不带）、两份 manifest 与 `release.json`；放进 `out/release/firmware/`，官网构建时拷进站点。
2. **真机验证**（第 4 节）：网页刷一块板，确认直接进内核、不回滚、能配网、能配对。
3. **安装页**（已做，`site/src/pages/install.html`）：安装按钮、进下载模式的图示、浏览器检测、「全新安装」与「只更新固件」两个选项、刷完之后的下一步。
4. **验签失败的报错**（第 5 节）与文档说明：官方固件和自编固件的区别、怎么互相切换。
5. 可选：Improv Serial（第 8 节）。
