# 键灵 Keyling（esp-stick）

名字：产品名 **键灵 Keyling**（USB 设备名、局域网实例名、开机页、设备网页）。代号 `esp-stick` / `stick` 保留在仓库、命令行、Python 包、协议头（`X-Stick-*`）、mDNS 服务 `_stick._tcp`、设备编号 `stick-xxxxxx` 里，不改。官网 keyling.dev。

仓库 keyling（GitHub kk8o/keyling，公开，MIT）：根目录是硬件层，`sdk/` 是软件层（见 sdk/README.md），`site/` 是官网静态页。

微雪 ESP32-S3-LCD-1.47 的本地开发环境与设备程序管理系统。设计见 docs/design.md，接口见 docs/interfaces.md，Lua 应用见 docs/lua.md，改动前先读。各阶段实测记录：docs/m0.md、m1.md、m2-m4.md。换电脑见 docs/new-machine.md（只在本地，不进 git）。

## 环境

- ESP-IDF v6.1.1，经 EIM 安装（C:\Espressif）。eim 不在默认 PATH，统一用 `tools/idf.ps1`（刷新 PATH、清掉 Git Bash 的 MSYSTEM、写日志、给出可靠的 RESULT 行；eim 自己的退出码不可信）。
- 签名密钥 `secrets/signing_key.pem`（RSA-3072）与配对密钥 `secrets/devices.json`，都不进 git。构建自动签名，OTA 写入时验签。
- 内核默认 USB 模式 hid：USB 串口 / JTAG 消失，一切走 Wi-Fi。要串口：`stick boot rescue`（恢复固件始终保留串口），或 `stick usb serial`。救砖：按住 BOOT 插 USB 进 ROM 下载模式。
- BOOT 键在 USB 插头一端的侧边（屏幕朝上、插头朝上时在右侧）；RST 键要改焊电阻才可用，别指望它。
- Wi-Fi：设备记住最多 3 个网络，连上才记住，换到记住过的网络自动连（`stick wifi` 看列表，`stick wifi-forget <名字>` 忘记一个）；没见过的网络才要配网，配网页源文件 `components/stick_net/prov.html`。规则见 interfaces.md 第 2 节。
- `sdkconfig` 不进 git：改了 `sdkconfig.defaults` 或换回旧电脑，先删掉对应固件目录里的 `sdkconfig` 再构建，否则旧配置不会更新。
- BOOT 手势：单击、双击、长按 0.8 秒给应用与主机（`button.on(fn(ev, stop))`、`stick button`）；按住 5 秒进配网；输出中按下是急停，之后再按一下自动恢复应用的 HID。见 interfaces.md 第 2 节「BOOT 键」。

## 常用

- 内核：`uv run --project host stick deploy`（构建 + 归档 + 经 Wi-Fi 更新 + 健康检查 + 确认）。只编译：`stick build kernel`。别用 `tools/idf.ps1` 构建后接 `deploy --no-build`：idf.ps1 不归档，会推旧构建。
- 恢复固件：`stick deploy rescue`（经另一个内核槽中转，那个槽会被清空）。
- 发布包与官网：`stick release --kernel <构建号> --rescue <构建号>`（先 `stick www build`）把归档的固件打成浏览器可刷的包，放 `out/release/firmware/`，设计见 docs/web-flash.md；官网是 Astro 静态站、中英双语（中文在根路径，英文在 `/en/`）：页面 `site/src/components/pages/`，文字表 `site/src/i18n/<语言>/`（中英键必须一一对应，构建时核对），文档 `site/src/content/docs/<语言>/`（缺译时英文页显示中文原文加提示；翻译约定 `site/i18n/glossary.md`），在线安装程序 `site/src/scripts/flasher.ts`（esptool-js）；`cd site && npm run build` 构建到 `site/dist/`（含断链检查），`npm run dev` 本地预览，`deploy/deploy.sh <ssh 主机>` 部署（deploy/README.md）。给 Agent 的一面由构建生成、不手写：每篇文档的 `.md`、`/llms.txt`、`/llms-full.txt`（`site/src/lib/agent.ts`，文字在 `site/src/i18n/<语言>/agent.ts`），文档页「复制给 AI」复制的就是那份 `.md`；结构化数据在 `site/src/lib/seo.ts`；构建会核对每页都有 `.md` 且列进 llms.txt、`.md` 里的站内地址都在、标题与描述不重复，nginx 对 `Accept: text/markdown` 回 `.md`（改了 nginx 配置要 `deploy.sh <主机> --nginx`）。官网的截图用脚本生成：设备屏幕先 `uv run --project host python site/tools/device_shots.py` 在真机上截（要先临时把屏幕上的设备编号换成占位值部署上机，截完改回，做法见该文件开头），再 `uv run --project host python site/tools/gen_screens.py` 放大放进官网（恢复固件主页用样张）、`node site/tools/web_shots.mjs`（设备网页：假设备 + 无头浏览器，1440×900；先 `stick www build`）。发布包只用官方签名密钥签的构建打；真机经网页刷机验证过才加 `--verified`。
- 时区：`stick tz`（设成本机时区；`--show` 只看）；`stick deploy` 确认后不一致会自动同步。
- 屏幕：长时间不用黑屏只是背光关了（设备照常运行）。`stick display`（`--brightness 60`、`--dim 30`、`--off 5m`、`--always-on`、`--default`），设备网页「设置 → 屏幕」同样能改；规则见 interfaces.md 第 4 节「屏幕设置」。
- TF 卡：`stick sd ls|get|put|rm`（按 256 KB 分块，`get` 中断再跑会续传，`put` 可传整个目录）；卡挂在 `/sd`，接口见 interfaces.md 第 9 节「TF 卡」。卡上原有的东西是站长的，不动；设备自己要写的放 `/sd/stick/`：写与删默认只许 `/stick/` 下，别处要显式带 `--outside`（接口 `outside=1`、MCP `outside=true`），否则 403 `outside_stick`。绝不格式化。日志黑匣子写 `/sd/stick/logs/`：重启、断电、崩溃前的日志用 `stick logs --boots`、`--boot -1 --tail 100` 看。大宏放卡上播：`stick sd put x.tl /stick/macros/x.tl` → `stick hid-arm` → `stick sd play /stick/macros/x.tl --wait`；应用的卡目录是 `/stick/data/<id>/`（Lua `sd.*`、`hid.play_file`、`ui.image{src="sd:..."}`）。
- 应用：`stick push apps/<id>`、`stick try`、`stick eval`、`stick ui`、`stick snap`；Lua API 见 docs/lua.md。
- 设备网页（docs/web.md）：源码 `web/`（Preact + htm，esbuild），样式令牌由 `components/stick_ui/src/ui_tokens.def` 生成（`node web/tools/gen_tokens.mjs`）。`stick www build` → `stick www push` → 浏览器开设备 IP（构建顺带把两个安装包放进 `sdk/`：主机工具 `stick`（`host/`）与软件层 SDK `stick-sdk`（`sdk/`）；Agent 照 `llms.txt`（英文版 `llms.en.txt`）用 `uvx --from http://<设备>/sdk/<wheel>` 装，SDK 要 `--with` 主机工具的 wheel。SDK 两个安装途径互为补充：默认从设备装（随设备网页更新），GitHub Release 发最新版）；`stick www status` 对版本。本机调试：`stick fake --port 8790` + `node web/tools/dev.mjs --target http://127.0.0.1:8790`。JS 测试 `cd web && node --test`。**改了宏规则（`host/stick/macro.py` 的上限或 `hidtl` 键表）要重新生成 `web/spec/keys.json`**（`uv run --project host python -c "from stick import macro; macro.write_web_tables()"`；网页积木编辑器用它，`tests/test_macro_web.py` 会查），**keys.json 或 openapi.json 的 HID 名字表改了再跑 `node web/tools/gen_macro_schema.mjs` 重新生成 `web/spec/macro.schema.json`**。**加、改、删固件接口要同步 `web/spec/openapi.json`**（OpenAPI 3.1；构建时压成一行发成设备上的 `/openapi.json`，网页「接口」页运行时取它做文档、校验与在线调试，Agent 也直接读；`host/tests/test_api_spec.py` 核对路由、鉴权、只在内核、示例与错误码）。体积预算：全部 ≤ 256 KB（12-09 从 180 放宽）、首屏 ≤ 30 KB（gzip 后，含 `/openapi.json`），构建超了会失败。网页是 http 非安全上下文：没有 WebCrypto（签名用 `web/src/core/sha256.js`），复制要兜底；HTTP 服务单任务，网页只能短轮询。
- 配对：`stick pair --wifi`（设备屏幕弹数字，人单击 BOOT 允许，只在内核）；`stick pair --port` 走 USB 串口。
- 演示 / 回归宏：`uv run --project host python tools/gen_demo_macro.py` 生成 `examples/macros/画图测试.json`（打开画图、画鹈鹕骑自行车、写英文；前提主屏 1920×1080、100%、输入法英文）。
- 宏：设备上的宏播放器 `apps/macro`（宏 JSON 见 docs/web.md 第 7 节、`web/spec/macro.schema.json`）。宏 JSON 只有一种格式（不带版本字段，对外不提版本），步骤与 `POST /v1/hid` 动作同名同义（`tap`+`mods`、`text`、`wheel`、`media`…），宏独有的扩展：`repeat`、随机 `wait`、`moveto`、`click` 的 `n`、`label`，以及超出接口范围的长 `wait` / `text`；校验三处同结论（`web/src/core/macro-format.js`、`host/stick/macro.py`、`apps/macro`，对照样例 `web/test/macro_vectors.json`），不认识的写法（顶层 `v`、`key` / `type` / `scroll`）拒收并给出改法，不自动改。积木编辑器的块名、字段与 JSON 字段名一一对应，新词进 `site/i18n/glossary.md`；`stick macro ls|get|put|rm|select|run|stop`，`put` 先校验（`host/stick/macro.py`）。BOOT 单击运行当前宏、双击换下一个。
- 手柄（USB 模式 `xinput`，设计见 docs/pad-actions.md）：手柄动作与手柄宏（宏顶层 `"kind":"gamepad"`，步骤就是手柄动作）三处实现逐字节相同——`host/stick/hidtl.py`（参考实现）、`apps/macro/pad.lua`、`web/src/core/pad.js`，对照样例 `web/test/pad_vectors.json` 与 `pad_eval_vectors.json`（`python tools/gen_pad_vectors.py` 生成），正弦表 `python tools/gen_pad_tables.py` 一处生成三份；改规则三处一起改。键盘宏只在 `hid` 模式、手柄宏只在 `xinput` 模式显示和运行，两种模式各记各的当前宏。手柄和宏没有自己的固件端点，在接口文档里是「指南」（`host/stick/apiguides.py`，`python -m stick.apispec` 写进 openapi.json 顶层的 `x-guides`，设备网页接口页与官网接口参考都显示）。实机核对：`stick pad-check`、`stick pad-engine`（Windows，XInput 回读）。跑键盘鼠标模式的体检（`stick selftest`、`stick hid-check`，会真的往电脑发键、移动鼠标）前先确认没人在用那台电脑；开着远程桌面时键不带设备来源，体检会报「一个键也没收到」。
- 界面样张：`stick preview 样张.png [--seconds N]` 把 320×172 整屏图盖在设备最上层（连状态栏）显示 N 秒（默认 30），先在真机整屏看再改代码；`--stop` 撤掉。只在内核。
- 系统界面（stick_ui）：分层见 docs/ui-arch.md——数据快照 `ui_model.c`（「该显示什么」都在这里定，不碰 LVGL）→ 主题令牌 `ui_tokens.def`（颜色、圆角、质感、灯珠色、动画时长，`ui_theme()` 运行时读）→ 视图（一个视图一个文件，`ui_view.h` 的槽位与系统页表）→ 图层。默认风格 B「柔光」（12-02 起；`ui_theme_b.def` 只写与默认令牌不同的值，配色与背景照官网深色主题，改官网时两边一起改），定稿样张 `tools/ui_styles.py`（系统页）、`tools/ui_directions.py`（主屏）、`tools/ui_brand.py`（标志与开机）；部件在 `ui_kit.c`，按令牌 `surface` 画（0 水晶、1 玻璃 B、2 平面 A、3 线框 C）。主屏（内核主页、监视页）不显示状态栏，系统页与 Lua 应用前台时显示。时钟等大数字用只含数字的 72 号展示字号 `ui_font_display()`，只在内核链接。A 极简、C 仪器已内置（`ui_theme_a.def`、`ui_theme_c.def`，登记表 `ui_theme_reg.c` 只在内核），设备网页「设置 → 屏幕」或 `stick display --style a|b|c` 切换，恢复固件固定用 B。改完部署后 `uv run --project host python tools/ui_shots.py` 逐页截屏对照样张；重构类改动用 `ui_shots.py --out <目录> --tree` 改前改后各存一套、`tools/ui_diff.py` 逐像素比（两边都在刚开机时截：监视页左卡片画的是开机以来最近一次输入）。几个人分头改时用 `python tools/cc_check.py <文件>` 只查语法，它查不出 -Wformat-truncation，合并后必须完整构建。恢复固件分区构建报「剩 3.9%」，但镜像按 64 KB 补齐，**实际余量 = 镜像末尾补齐段的长度**（12-02 晚 8c7380f3 约 43 KB；再超就跳到 0x181000 放不下），往里加东西先算空间。只在内核用的界面放单独文件、经登记挂上（监视页 `ui_cover_set`、配对页 `ui_page_set`），恢复固件不链接；`stick_ui/src` 里的中文字面量都会被收进内置字库（日志除外），不上屏的中文（如接口报错）放到别的组件；只用 20 号字的文件列进 `tools/gen_font.py` 的 `SMALL_ONLY_FILES`，其它文件里只用小字号的字面量标 `UI_T20("…")` / `UI_T24("…")`（`ui_priv.h`），独有的字不进更大字号子集（每个汉字省约 0.3–0.8 KB；标错字号恢复固件里显示方框）。配网页构建时经 `tools/gz_page.py` 去缩进再 gzip。
- HID 共用：几个程序同时用设备发键走共用租约（协议 2，docs/hid-share.md：本机登记目录 + 六条规则，与语言无关，登记格式 docs/hid-share.schema.json）。Python 参考实现 `host/stick/hidshare.py` 只用标准库、可复制单文件，键码表与 hidtl 一致（测试核对）；SDK 会话与 `stick hid-arm` / `hid-send` / `hid-lock` 已接上，`stick hid-holds` 看谁在借用；急停不自动重拿。改规则先改文档与 schema。
- HID：`stick hid-arm 60` → `stick hid-send ...` → `stick hid-lock`（正常收尾：松开并上锁，不暂停设备上的应用；`hid-disarm` 是急停，会暂停宏播放器等应用的 HID，要人按 BOOT 恢复）；回环自检 `stick hid-check`（只用 F13–F24 与净位移为零的鼠标动作）。
- 监视页：用 HID 时设备屏幕左边画电脑正在收到的键盘 / 鼠标，右边画状态（Lua `monitor.set`、主机 `stick monitor` / `POST /v1/monitor`；网络解锁时自动「实时控制」）。规则见 interfaces.md 第 8 节「监视页」。
- 键集：主机与 SDK 默认只认标准 87 键（站长键盘只到 F12；`hidtl.KEYS_87`）；F13–F24、NUMLOCK 只给自检与演练，`stick hid-send --extended` / `ops.hid_send(extended=True)` / SDK 计划 `keyset:"full"` 才放开。设备固件照旧认全表。
- 时间线：设备按 `/v1/hid/timeline`（格式见 interfaces.md 第 8 节、host/stick/hidtl.py）逐帧准时执行；`stick hid-play <文件>` / `ops.hid_play` 分批下发。键盘测试打进前台窗口前先确认前台是谁；只测节奏就把键换成 F13–F24。
- 分层：本仓库只做硬件层，目标是效率和速度。拟人模型与意图级接口（打字节奏、鼠标轨迹、像素定位）属于软件层，在 `sdk/`（代号 esp-stick-sdk），不要放进硬件层的目录。
- 改固件后跑 `stick selftest`（硬件层一键体检：延迟、内存、HID 回环、时间线节奏、绝对指针、租约、急停；会按 F13–F24、动光标，`--quick` 只跑前四项，`--no-pointer` 不动光标）；故障演练 `stick drill <名>`（kill-host、reboot、concurrent、soak、usb 要人拔插；wifi 用 `POST /v1/debug/net_drop` 让设备自己断网，全自动；crash / crash-wdt 用 `POST /v1/debug/crash` 在按住 F19 时让设备崩溃，核对电脑端松开、开机原因、转储、黑匣子与启动保护，全自动，结束前等开机满 31 秒）。
- 出问题：`stick logs`、`stick status`、`stick crash --decode`（按构建号找归档里的 ELF）。
- MCP：根目录 `.mcp.json` 注册了硬件层 `stick-mcp`（工具与命令行同一套）与软件层 `stick-sdk`（按屏幕坐标的计划执行）。两个都用 `uv run --no-sync` 启动（不然一个会话的 stick-mcp 占着 exe，另一个会话的 uv 想重装就起不来）：新电脑或改了依赖后先 `uv sync --project host`、`uv sync --project sdk`（要先关掉在跑的 MCP 服务）。
- 主机测试：在 host/ 目录里 `uv run pytest`（假设备，不碰真机；在根目录跑会收进 managed_components 的测试）。
- Git Bash 里跑带 `/fonts/...` 这类设备路径的命令，先 `export MSYS_NO_PATHCONV=1`，否则路径会被改写成 Windows 路径。
- `stick` 输出一律 UTF-8；管道接 Python 要 `python -X utf8`，否则按本机 GBK 读，中文看着像乱码（11-30 误判过一次）。
- USB 首刷（只在新板或救砖时）：`stick usb-flash --port COM3`。

## 规矩

- 引脚只在 components/stick_board/include/stick_board.h 定义。
- 组件只报状态（stick_status），不直接画界面、不直接点灯；状态只在 status_map.def 一处加。
- 改接口先改 web/spec/openapi.json（再重新生成 interfaces.md 区块：`uv run --project host python -m stick.apidoc`）与头文件。
- 不烧 eFuse（Secure Boot、Flash 加密都不做）。
- 内部内存紧（可用约 33 KB）：新任务栈与大缓冲放 PSRAM；但写 Flash、验签的代码必须跑在内部内存的大栈任务里（切引导分区一律调 `ota_boot_into`）。
- 不经手 Wi-Fi 密码：由人在设备热点的配网页上填，或配对后在设备网页「设置」里添加网络；主机工具、MCP 与 Agent 都不碰密码。
- 界面语言（12-01）：系统界面中英两套都编进固件，按 NVS `ui/lang` 选（没设过按中文）；`stick lang zh|en` 切换，立即生效。新加的界面文字一律写 `L("中文", "English")`（状态表 `status_map.def` 有英文一列），英文名照 `site/i18n/glossary.md`「界面文字」，新定的补进去；配网页 `prov.html` 也是中英两套。规则见 interfaces.md 第 4 节「界面语言」。
- 界面：字号只用 `stick_ui.h` 的四档（20 / 24 / 32 / 48）；单行文字放不下一律循环滚动（`ui_label_marquee`），不用省略号截断，并用 `ui_label_lines(l, 1)` 定高，否则长文本折行被裁；系统界面加了新文字要重跑 `uv run --with fonttools python tools/gen_font.py`（内置子集只含用到的字）。
- 排版改动先按真实像素出样张、在设备上看过再改（站长 11-30 用这个办法定的字号）。
- 组件版本由 dependencies.lock 锁定，升级要记进 docs/design.md 第 11 节。
- 公开仓库：`secrets/`、`out/` 永不进 git；推送前看一遍要推的提交里有没有密钥、配对密钥、Wi-Fi 名或密码。推送只在用户要求时做。
