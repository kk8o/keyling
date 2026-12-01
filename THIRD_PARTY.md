# 第三方组件与许可

本仓库自己的代码以 MIT 许可发布（见 `LICENSE`）。下面这些来自第三方，各自沿用原许可。

| 组件 | 位置 | 许可 |
|---|---|---|
| Lua 5.4.7 | `components/stick_lua/lua/`（源码原样放入） | MIT，见该目录的 `LICENSE` |
| Noto Sans SC 字体子集 | `components/stick_ui/fonts/ui_font_*.c`（由 `tools/gen_font.py` 生成） | SIL Open Font License 1.1 |
| ESP-IDF 组件（LVGL、TinyUSB、mDNS、LittleFS、cJSON 等） | 构建时由 `dependencies.lock` 拉取到 `managed_components/`，不在仓库里 | 各组件自带许可（MIT、Apache-2.0 等） |
| Preact、htm、esbuild、marked | 设备网页与官网构建时由 npm 安装，不在仓库里 | MIT |
| ESP Web Tools 10.5.2 | `site/public/vendor/esp-web-tools-10.5.2/`（官网在线安装页用，npm 包的 `dist/web/` 原样放入） | Apache-2.0，见该目录的 `LICENSE` |

Noto Sans SC 的源字体不在仓库里，生成字库时按 `tools/fontsrc.py` 的说明另行下载。
