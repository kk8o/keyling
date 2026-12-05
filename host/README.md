# stick 主机工具

构建、经 Wi-Fi 更新、看日志、截屏、取崩溃转储、管理 Lua 应用、USB HID。协议见 [docs/interfaces.md](../docs/interfaces.md)，Lua API 见 [docs/lua.md](../docs/lua.md)。

```
uv run --project host stick [全局选项] <命令> [参数]
```

全局选项写在命令前面：`-d <设备编号>`（只有一台时可省）、`--url http://ip`（跳过查找）、`--key <64 位十六进制>`、`--json`（输出一行 JSON，含 `ok`，给 Agent）。失败时退出码 1。

一套库（`host/stick`）两个入口：命令行 `stick` 与 MCP 服务 `stick-mcp`，调同一批 `ops` 函数，返回同样的 dict。

## 命令

### 固件与设备

| 命令 | 说明 |
|---|---|
| `build kernel\|rescue` | 构建；归档到 `out/builds/<project>/<build>/`，报大小与分区剩余 |
| `deploy [kernel]` | 构建 → 上传 → 等重启 → 核对构建号与待确认 → 健康检查 → 确认 |
| `deploy rescue` | 内核把恢复固件写进 factory 分区（不重启、不用确认） |
| `usb-flash [--port COM3] [--build]` | USB 首刷：引导程序 + 分区表 + 恢复固件，再自动配对 |
| `pair [--port COM3]` | 经 USB 串口写新密钥，存 `secrets/devices.json` |
| `ls` | mDNS 找到的设备与已配对设备 |
| `info` / `status` | 设备信息 / 状态总线快照 |
| `logs [-f] [--since N] [--max N]` | 日志；`-f` 一直跟，回复里 `boot` 变了就从头读 |
| `logs --boots [--limit K]` / `logs --boot N [--tail M \| --head M] [--grep 字]` | TF 卡黑匣子：列各次开机（编号、开机时刻、构建、大小、开机原因、结束方式；默认最近 20 次，`--limit 0` 全部）/ 取某次的日志（N > 0 按编号，0 这次，-1 上一次；`--grep` 只看含某段文字的行）；超过 512 KB 存 `out/logs/`。开机时刻换算到设备现在的时区：当前这次按运行时长推，其它按日志开头的校时行（新固件带偏移与时区名），找不到再用文件修改时间；旧固件的校时行不带时区、文件时间可能是最后写入时刻，这两种标 `?`。新固件文件名里的开机原因带发起方（如 `sw_ota`），拆成 `reason` 与 `cause` |
| `snap [out.png]` | 截屏（屏幕原样，含状态栏），默认存 `out/snap/` |
| `crash [--decode] [--elf X] [--delete]` | 取崩溃转储存 `out/crash/`；`--decode` 用归档里对应构建的 ELF 解码（构建号先取 `info.crash.build`，再搜转储原文，最后用当前版本） |
| `identify` / `reboot` / `confirm` / `rollback` / `wifi-forget` | 同名接口 |
| `boot rescue\|kernel\|kernel_a\|kernel_b` | 切固件并重启，等设备回来、按实际在跑的核对（约 5 秒） |
| `fake [--port 8765] [--key X] [--behavior ok\|crash_on_boot\|fault]` | 假设备，照协议实现第 4、8、9 节接口 |

`deploy` 选项：`--no-build`（用最近一次构建）、`--image <bin>`、`--no-confirm`（60 秒后设备自动回滚）、`--timeout 40`、`--settle 3`（上线后等几秒再检查）。

`deploy` 的结果：
- 成功：`{"ok":true,"build":..,"slot":"kernel_b","confirmed":true,"state":"valid","seconds":..}`
- 新版本没起来：`"error":"rolled_back"`，附 `ota_last`、`crash`、`reset_reason`、最近 40 行日志
- 起来了但不健康（状态里有 FAULT 或日志有 panic / abort）：主动回滚，`"error":"unhealthy"`，附问题与日志

### USB HID（第 8 节）

| 命令 | 说明 |
|---|---|
| `hid` | 状态：USB 模式、是否枚举、是否解锁（租约剩余）、队列、已发数、键盘灯、最近一次急停；新固件另显示按住的键（held）与执行中的批次（batch） |
| `hid-arm [秒数]` | 解锁网络来源 1–600 秒（默认 60），再调一次是续期。走共用租约（持有者 `stick-cli`）：剩余不到这么多才延长，只延长不缩短，不打断别的程序；结果带 `armed_left_s`、`holders`。租约到期设备清队列、松开全部、上锁 |
| `hid-lock [--force]` | 正常收尾：清队列、松开全部、上锁；不急停，不暂停设备上的应用（旧固件回落到急停）。共用租约里还有别的程序在用时只松开自己（`hid-send` 按下的）键、不上锁，结果 `locked:false` 与 `others`；`--force` 照样上锁 |
| `hid-holds` | 共用租约（[docs/hid-share.md](../docs/hid-share.md)）：本机哪些程序登记借用着这台设备、各按着什么键；只读。几个程序同时发键、有人反复遇到 `hid_locked` 时先看这个 |
| `hid-disarm` | 急停：清队列、松开全部键、上锁；同时暂停应用来源的 HID（宏播放器按 BOOT 不再发键）：长按 BOOT 约 1 秒恢复（单击也能恢复，但会同时运行当前宏），或 `stick start` 那个应用 |
| `hid-send '<动作 JSON>' [--wait] [--tag 标签]` | 发动作（要先 `hid-arm`）；参数也可以是 `@文件` 或 `-`（标准输入）；`--wait` 等执行完（主机按规划时长睡到结束再查 `done_seq`，设备不再替主机等）。按下的键记进共用租约的登记（`hid-holds` 看得到） |
| `hid-release` | 松开所有键、鼠标键与多媒体键（发一条 RELEASE_ALL 时间线记录，排在队列已有项之后；要先 `hid-arm`，不上锁）。全局的：别的程序按着的键也松开，有别人在用时结果带 `others` 与 `warning` |
| `hid-check [--settle 0.8]` | 只在 Windows：Raw Input 只收 VID 303A / PID 82F0 的输入，发 F13–F24 各一次与鼠标右移 40、左移 40，逐项核对；自己解锁，结束时上锁收尾（不急停、不暂停应用）；`--settle` 0–10 秒，发键前校验 |
| `usb hid\|serial` | 设 USB 模式并重启；hid 时 USB 串口消失 |
| `tz [IANA 名] [--show]` | 设备时区设成本机时区（或指定的）；`deploy` 确认后不一致也自动同步 |

动作写法：`{"tap":"F13","mods":["ctrl"]}`、`{"down":"A"}` / `{"up":"all"}`、`{"text":"hi\n"}`、`{"move":[dx,dy]}`、`{"click":"left"}`、`{"wheel":-3}`、`{"media":"volume_up"}`、`{"wait":100}`，键名与范围见接口文档第 8 节。

### 时间线（第 8 节「时间线」）

设备按时间线（6 字节一条，格式与键码表见 `stick/hidtl.py`）逐帧准时执行。`ops.hid_play(c, recs)` 按设备 `queue_max` 与队列剩余空间分批、轮询续传；命令行 `hid-play <文件> [--no-wait] [--tag 标签] [--no-renew] [--lock-after]` 下发二进制时间线文件。要先 `hid-arm`（不替你解锁）；开始时已解锁就在下发与等待期间自己续租约（剩余不到 15 秒或不到剩余规划时长时续到 max(30, 剩余规划 + 15) 秒，返回 `renewals`；`--no-wait` 入队就返回，之后不续；`--no-renew` 不续，到期就停）。所以播完设备多半还解锁着，要马上上锁加 `--lock-after`（或之后 `hid-lock`）。期间按 BOOT 急停报 `hid_stopped`，租约到期报 `hid_lease_expired`（新固件的 `data` 带这批实际执行 `executed` 与丢弃 `dropped` 的项数，按队列项算，`wait` 也算一项）；旧固件没有时间线接口报 `unsupported`（先 `stick deploy`）。

JSON 动作转时间线：`hidtl.from_actions(actions)`，按设备执行 JSON 动作的语义（帧间 8 ms；tap / text 是按下再松开，text 的大写与符号带 Shift 修饰位；move 按 ±127 拆帧；media 是 CONSUMER 码再 CONSUMER 0；wait 是 NOP）。等一批执行完：`ops.hid_wait(c, seq, 规划结束时刻, stopped0)`。

这里只管准时执行。时间线怎么生成（按键时长、字符间隔、鼠标轨迹等拟人模型）是上层软件的事，见仓库的 `sdk/`。

### 体检与演练

改完固件、`stick deploy` 上线后跑 `stick selftest`（约 25 秒；`--quick` 约 5 秒）。会真的往插着的电脑按 F13–F24、移动光标（不点击，光标最后放回原处），前台程序收得到。

| 命令 | 说明 |
|---|---|
| `selftest [--quick] [--no-pointer] [--json]` | 硬件层一键体检，逐项打印对齐的表（项目、结果 ✓ / ✗ / 跳过、实测值、阈值），最后一行总结；有失败退出码 1。`--quick` 只跑前四项；`--no-pointer` 不动光标 |
| `drill <名> [--minutes N] [--lease S] [--json]` | 故障演练（`stick/drills.py`：`kill-host`、`reboot`、`concurrent`、`soak`、`usb`、`wifi`、`crash`、`crash-wdt`），返回 `ok`、`detail`、`observed` |

体检各项（阈值是 `stick/selftest.py` 顶部的常量；基线见 docs/m2-m4.md）：

| 项 | 做什么 | 通过条件 |
|---|---|---|
| `info` | `GET /v1/info` | 能连、模式 kernel、没有崩溃转储（有就先 `crash --decode` 再 `--delete`）；值带构建号、运行时长、RSSI |
| `latency` | 连续 30 次签名 `GET /v1/status` | 中位 ≤ 60 ms、p95 ≤ 150 ms、无失败（基线约 20 ms） |
| `memory` | info 的 `heap`，体检结束时再查一次 | 内部可用 ≥ 40 KB、开机以来最低 ≥ 25 KB；结束时可用不少于开始 − 4 KB（基线 60 / 35 KB） |
| `hid_loop` | 同 `hid-check` | F13–F24 各按下松开一次、鼠标 ±40 净位移 0、无多余输入 |
| `timing` | Raw Input 计时一段固定种子的 F13–F24 时间线（40 次按键、间隔 60–250 ms、按住 50–120 ms） | 帧数与顺序一致、相邻帧间隔误差中位 ≤ 2 ms、p95 ≤ 5 ms、总时长漂移 ≤ 10 ms |
| `pointer` | 绝对指针移到主屏 4 个点再回原处（设备坐标 = 像素 × 32767 / (宽 − 1)），读光标 | 误差 ≤ 1 像素；结束无论如何 `SetCursorPos` 放回原处（原处在副屏时只放回、不用绝对指针回去） |
| `lease` | 解锁 2 秒，时间线按住 F13 后接 10 秒 NOP（不续租约） | F13 在解锁后 1.8–3.5 秒内松开，`stopped.why` 为 `lease`、`held` 空、队列 0 |
| `estop` | 解锁，5 秒 F14 点按序列，1 秒后 `hid-disarm` | 请求 ≤ 200 ms，之后不再收到 F14 按下，`held` 空 |

- 结果 `{"ok","build","elapsed_ms","passed","failed","skipped","disarmed","checks":[{"name","ok","value","limit","detail","ms","data"}]}`；`ok` 为 `null` 是跳过，不算失败。
- 任一项失败不中断后面的，连不上设备才停；结束时一定 `hid-disarm`（Ctrl+C 也是）。
- 不是 Windows、或设备不在本机（Raw Input 设备列表里没有 VID 303A / PID 82F0）时，`hid_loop`、`timing`、`pointer`、`lease`、`estop` 跳过；设备没被电脑枚举（USB 模式 serial、没插）时这几项算失败。
- 系统缩放不是 100% 时也按物理像素核对（读写光标的线程设成 per-monitor DPI aware）。

### 应用（第 9 节）

| 命令 | 说明 |
|---|---|
| `apps` | 应用列表、当前运行的应用与状态 |
| `push <目录> [--no-start] [--settle 1] [--snap [路径]]` | 校验清单（`id` 等于目录名、入口文件在）→ 逐个上传到 `/apps/<id>/`（清单最后传）→ 删掉本地已没有的 → 启动 → 带回启动结果、`settle` 秒内的新日志、本应用错误行、`app.emit` 事件、运行状态，可选截屏 |
| `start <id>` / `stop` | 启动（带回同上）/ 停当前应用回主页 |
| `auto <id>` / `auto --off` | 设 / 取消自启动（`_` 开头不能设） |
| `rm-app <id>` | 删应用目录与它的自启动，不删 `/data/<id>/` |
| `msg '<JSON>'` | 交给当前应用的 `app.on_message` |
| `events [-f] [--since N] [--max N]` | `app.emit` 事件；`-f` 一直跟 |
| `try <file.lua>` / `try -e '<代码>' [--seconds 3] [--hid] [--snap 路径 \| --no-snap]` | 作为临时应用 `_try` 推上去跑 N 秒，带回事件、日志、错误行、截屏（默认存 `out/snap/`）；跑完不停，`_try` 留在设备上（`stick rm-app _try` 删） |
| `eval '<代码>' [--timeout-ms 2000]` | 在当前应用的 Lua 状态里跑（没有应用就用临时状态），回 `result` 与 `prints` |
| `ui [--layer app\|top\|all]` | 界面对象树，屏幕绝对坐标 |
| `fs ls [路径]` / `fs get <路径> [本地]` / `fs put <本地> <路径>` / `fs rm <路径> [-r]` | 存储区文件；`get` 不给本地路径时文本直接打印，其它存 `out/fs/` |
| `sd ls [路径]` / `sd get <路径> [本地]` / `sd put <本地> <路径>` / `sd rm <路径> [-r]` | TF 卡文件；按 256 KB 分块传、显示进度；`get` 先写 `.part`，中断后再跑会续传，不给本地路径时 64 KB 以内的文本直接打印，其它存 `out/sd/`；`put` 本地是目录时整棵树传到卡上路径下 |
| `sd play <卡上路径> [--tag T] [--wait]` / `sd play --status` / `sd play --stop` | 让设备播卡上的时间线文件（6 字节一条，同 `hid-play` 的文件，先 `sd put` 上卡）：设备先整个校验，再边读边送进 HID 队列，不经网络；回条数与预计时长。要先 `hid-arm`（不自动解锁），租约照常，长宏要续租（`--wait` 显示进度直到播完或被停，期间自己续，被停退出码 1）；`--status` 看状态，`--stop` 停播（清掉没发的项、松开全部，不上锁）。MCP `stick_sd_play`、`stick_sd_play_status`、`stick_sd_play_stop` |
| `fonts push` | 推 `out/fonts/cjk.ttf` 到 `/fonts/`，删掉旧的 `cjk14.bin`、`cjk20.bin`；开机载入，`stick reboot` 后生效 |

## 第一次用

1. `stick usb-flash --build`：烧恢复固件并配对（只这一次用 USB 刷机）。
2. 设备屏幕显示配网热点与二维码；手机连上后打开 `http://192.168.4.1/` 选 Wi-Fi、填密码。
3. `stick info` 能看到 IP 后，`stick deploy` 推内核。之后都走 Wi-Fi。

## MCP 服务

项目根的 `.mcp.json` 已注册（工作目录为项目根）：

```json
{"mcpServers":{"stick":{"command":"uv","args":["run","--project","host","stick-mcp"]}}}
```

- 工具与命令一一对应，`stick_` 前缀：`stick_deploy`、`stick_snap`、`stick_push`、`stick_fs_ls`、`stick_fonts_push`……（`fake` 是起服务的命令，不做成工具）。
- 每个设备工具都有可选参数 `device`、`url`、`key`，语义同 `-d`、`--url`、`--key`；环境变量 `STICK_DEVICE`、`STICK_URL`、`STICK_KEY` 给默认值（如指向假设备）。这三个变量只有 `stick-mcp`（和 SDK 的 `stick-sdk`）认，命令行 `stick` 不读，要写 `-d`、`--url`、`--key`。
- 返回 JSON 文本，同 `--json` 的输出；`ok` 为 false 时标 `isError`。`stick_snap` 直接回 PNG 图片与尺寸说明；`stick_push`、`stick_start`、`stick_try` 截了屏也附上图片。
- 只读工具标 `readOnlyHint`；危险工具（`stick_deploy` 的 rescue、`stick_usb`、`stick_wifi_forget`、`stick_rm_app`、`stick_fs_rm`、`stick_sd_rm`、`stick_usb_flash`、`stick_hid_send`、`stick_hid_check`、`stick_hid_play`、`stick_sd_play`、`stick_selftest`、`stick_drill`、`stick_rollback`）标 `destructiveHint` 并在描述里写明后果（`stick_hid_release` 只是松开，不标）。
- `stick_logs`、`stick_events` 的 `follow_seconds` 跟踪一段时间再返回（≤ 60 秒，`max` 条到了提前返回）；`stick_deploy`、`stick_build` 这类长操作同步返回。
- 失败结果另带 `next`：按错误代码给的下一步，写成 MCP 工具与参数（如 `hid_locked` → `stick_hid_arm seconds=60`）。主机工具自己的异常也回 `{"ok":false,"error":"bad_args"|"internal","message","type"}`，不会只有「Error executing tool」。
- 与命令行不同的地方：`stick_tz` 都不给只看，改要给 `zone` 或 `local=true`；`stick_sd_put` 可给 `records` / `actions`（在本机编成 `.tl` 再传）；`stick_logs boots=true` 不回 `name` / `path`（由 `n`、`build`、`reason` 推得出）。

## 给 Agent

- 命令行一律加 `--json`；看 `ok`，失败看 `error`（与设备协议的错误代码一致；主机侧另有 `unreachable`、`no_key`、`no_device`、`build_failed`、`timeout`、`rolled_back`、`unhealthy`、`bad_manifest`、`bad_path`、`unsupported`、`no_input`、`mismatch`、`hid_stopped`、`hid_lease_expired`、`not_reached`、`changed`（`sd get` 续传途中远端文件变了）。
- 改应用：`stick push apps/<id>` → 看返回的 `start`、`errors`、`events`；再 `stick events` / `stick logs` / `stick snap` 看效果。试一小段代码用 `stick try -e '...'`，看状态用 `stick eval 'return ...'`，看布局用 `stick ui`。
- 改固件：`stick --json deploy`。失败时先读返回里的 `logs`，再 `stick --json crash --decode`。
- HID：`stick hid-arm 30` → `stick hid-send '[...]' --wait` → `stick hid-lock`（松开并上锁，正常收尾）；`stick hid-release` 只松开，`stick hid-disarm` 是急停（会暂停宏播放器，长按 BOOT 约 1 秒恢复）。会真的往插着的电脑上按键、动鼠标，只在用户要求时用。
- 长序列、要精确节奏的输入用 `hid-play` 下发时间线（由上层生成，如 esp-stick-sdk），不要逐帧调 `hid-send`；大宏先 `sd put` 放上卡再 `sd play`，设备自己读卡发送。
- `hid-check` 只在 Windows、设备插在本机时能跑；它会真的往电脑发 F13–F24 与鼠标来回移动（前台程序收得到），别的设备的输入只计数不记内容。
- 改完固件、`deploy` 成功后跑 `stick --json selftest`（MCP `stick_selftest`），看 `failed` 与各项 `detail`；不想动光标加 `--no-pointer`。
- 看界面：`stick snap out/x.png` 后读这张图（MCP 的 `stick_snap` 直接回图）。
- 库可直接 import：`stick.client.Client`、`stick.ops`（`deploy`、`push`、`try_`、`hid_send`、`follow_logs`、`follow_events`……），函数都返回 dict，失败抛 `StickError`。

## 测试

```
uv run --project host pytest -q host/tests
```

全部离线，跑在假设备上：鉴权、重放、体哈希、部署成功 / 崩溃回滚 / 不健康回滚 / 超时回滚、恢复固件、日志跟踪、命令行；HID 闸门与动作校验、hid-check 的核对逻辑（Raw Input 用替身）、时间线分批续传与急停、JSON 动作转时间线、租约到期与续期、按住表与批次、主机端等待、RELEASE_ALL；应用推送与删多余、启动失败、自启动、消息、事件、try、eval、ui、文件、字库；体检的报告结构、阈值判断、跳过、quick、结束时一定 disarm、命令行表格与退出码（Raw Input 与光标用替身，不动真光标）；MCP 工具列表与调用。

假设备的应用「运行」只认 main 文件里整行的 `print("..")`、`app.emit(<JSON>)`、`error("..")`；`eval` 只认 `return <JSON 字面量>`；`ui` 回固定的树。

依赖只用发布满两周的版本（`pyproject.toml` 的 `tool.uv.exclude-newer`，升级时把日期往后挪）。
