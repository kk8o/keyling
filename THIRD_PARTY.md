# 第三方组件与许可

本仓库自己的代码以 MIT 许可发布（见 `LICENSE`）。下面这些来自第三方，各自沿用原许可。

| 组件 | 位置 | 许可 |
|---|---|---|
| Lua 5.4.7 | `components/stick_lua/lua/`（源码原样放入） | MIT，见该目录的 `LICENSE` |
| Noto Sans SC 字体子集 | `components/stick_ui/fonts/ui_font_{20,24,32,48,72}.c`（由 `tools/gen_font.py` 生成） | SIL Open Font License 1.1 |
| Cascadia Mono 字体子集（C「仪器」风格的等宽字体） | `components/stick_ui/fonts/ui_font_mono_*.c`（由 `tools/gen_font.py` 生成） | SIL Open Font License 1.1 |
| ESP-IDF 组件（LVGL、TinyUSB、mDNS、LittleFS、cJSON 等） | 构建时由 `dependencies.lock` 拉取到 `managed_components/`，不在仓库里 | 各组件自带许可（MIT、Apache-2.0 等） |
| Preact、htm、esbuild、marked、Astro | 设备网页与官网构建时由 npm 安装，不在仓库里 | MIT |
| esptool-js 0.7.1（含 pako 2.x：MIT、atob-lite 2.x：MIT） | 官网在线安装页用，`site/` 构建时由 npm 包打进 `site/dist/_astro/`（不进 git） | Apache-2.0 |

Noto Sans SC 的源字体不在仓库里，生成字库时按 `tools/fontsrc.py` 的说明另行下载；Cascadia Mono 取 Windows 自带的 `C:\Windows\Fonts\CascadiaMono.ttf`（也可从 github.com/microsoft/cascadia-code 下载）。
