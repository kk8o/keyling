# 设备网页（2026-12-01 起）

设备自己的网页界面：浏览器打开设备 IP（或 `http://stick-xxxxxx.local/`）就能看说明、接入 Agent、调接口、管理和编辑宏。属于硬件层，源码在仓库 `web/`。Electron 完整版（识别触发、系统变量）属应用层，另开仓库，复用 `web/src/core`。

## 1. 分层与预算

| 层 | 在哪 | 内容 | 预算（gzip 后） |
|---|---|---|---|
| 固件内置 | 内核与恢复固件都编进去（stick_net） | 配网页 `/`（配网期间）；`/fs/www` 不在时的兜底页 | ≤ 8 KB |
| 设备网页 | 存储区 `/fs/www/`，只内核提供 | 首页、宏、接口、设置、说明、`/llms.txt`（英文版 `/llms.en.txt`）、`/openapi.json` | 首屏 ≤ 30 KB，全部 ≤ 256 KB（12-02 为 `/openapi.json` 从 150 提到 180 KB；12-09 站长同意放宽到 256 KB：存储区 8.5 MB、整个 `/www` 含安装包约 0.55 MB，硬限制很远，要守的是首屏） |

- 恢复固件分区余量很小（镜像按 64 KB 补齐，实际余量是末尾补齐段，12-02 晚约 43 KB，算法见 CLAUDE.md），固件内置层只放必须离开存储区也能用的东西。
- 设备网页单独更新（`stick www push`），不跟固件发版；`/v1/info` 报它的版本。主机工具安装包随设备网页一起构建、一起推送（第 3 节），所以它的版本跟的是设备网页，不是固件。

## 2. 复用

| 一处来源 | 生成 / 用到 |
|---|---|
| `components/stick_ui/src/ui_tokens.def` 里标了 `// css` 的令牌 | `web/src/core/tokens.css`（`node web/tools/gen_tokens.mjs`）：设备屏幕、配网页、设备网页同一套颜色 |
| `web/src/core/`（样式、组件、接口客户端、纯 JS 签名、路由、文案） | 设备网页各页面；配网页构建时内联样式子集；Electron 版 |
| `web/spec/openapi.json`（OpenAPI 3.1：参数、请求体与回复结构、错误码 `x-errors`、示例；中文在标准键，英文在同一对象的 `x-en`；约定见它的 `info.description`） | 构建时压成一行发成设备上的 `/openapi.json`（gzip、进清单、计入预算），接口页运行时取它（不打进 JS 分块，首屏不受影响），Agent 也直接读（`llms.txt` 指过来）；契约测试 `host/tests/test_api_spec.py` 核对固件注册的全部路由（方法、鉴权、只在内核）、示例、错误码与假设备。**加、改、删接口要同步改它**，否则测试失败 |
| `web/spec/macro.schema.json` | 积木编辑器校验、设备上的宏播放器、Agent 说明 |

## 3. 体积与性能

- Preact + htm（约 5 KB）或原生；不用 Blockly、不用 Swagger UI 原版。
- esbuild 打包、压缩、tree-shake；按页拆包，首屏只有核心与首页。
- 构建时 gzip -9 存 `.gz`，设备原样发 `Content-Encoding: gzip`，不在设备上压缩。不用 Brotli（浏览器只在 HTTPS 下接受）。
- 只用系统字体；图标一个 SVG 雪碧图（同设备的线性图标）。
- 带内容哈希的文件永久缓存（`immutable`），`index.html` 不缓存；ETag 取自清单里的哈希，命中回 304。

## 4. 这块硬件的约束

1. **HTTP 服务只有一个任务**：不能长轮询、SSE，否则堵住 HID 续期与急停。只用短轮询，状态合在 `GET /v1/monitor` 一个接口，约 1 秒一次，页面隐藏时停；文件尽量合并，少发请求。
2. **`http://局域网 IP` 不是安全上下文**：浏览器不给 WebCrypto，签名用纯 JS 的 SHA-256 / HMAC（`web/src/core/sha256.js`），与 Python `stick.client.sign` 用同一组数据对照测试。
3. **剪贴板接口同样要安全上下文**：复制按钮用 `textarea` + `execCommand('copy')` 兜底。
4. **试运行会打进浏览器自己**：网页里运行宏一律先倒数 3 秒；默认上传后按 BOOT 开始。

## 5. 静态托管（内核）

实现：`components/stick_apps/apps_www.c`，经 stick_net 的 `net_static_set` 挂在 404 处理上（不占路由名额，不受组件注册顺序影响）。细则以 interfaces.md 第 9 节「设备网页」为准。

- 没有路由接的 `GET`、路径不是 `/v1`、`/v1/*`、`/prov/*`、不在配网期间：到 `/fs/www/` 找 `<路径>.gz`（`/` → `index.html.gz`），带 `Content-Encoding: gzip` 按 4 KB 分块发；没有 `.gz` 就找不压缩的同名文件（`manifest.json` 就是这样提供的）。路径只许 `[A-Za-z0-9._-/]`、≤ 80 字节。类型按扩展名（html、js、css、json、txt、md、svg、whl、png、ico）。
- 缓存：文件名匹配「`-` + 8 位 `[A-Z0-9]` + `.扩展名`」（esbuild 的哈希，如 `main-35C3UZVT.js`）发 `public, max-age=31536000, immutable`，其它 `no-cache`。`ETag` = 清单里 sha256 的前 16 位；`.gz` 大小与清单的 `gz` 不符时（正在推送）不发 ETag。`If-None-Match` 命中回 304。清单读一次缓存在 PSRAM（每个文件 16 字节），`PUT` / `DELETE /v1/fs` 后重读。
- `/fs/www/index.html.gz` 不在：固件内置兜底页（设备名、IP、固件版本与构建号、「网页工具未安装：`stick www push`」）。
- 配网期间 `/` 仍是配网页（固件内置，恢复固件也有）。恢复固件没有静态托管与 `www` 字段。
- `manifest.json`：`{"version":"0.1.0+<8 位>","api":1,"built":"..","files":{"index.html":{"sha256":"..","size":n,"gz":n}}}`，由 `node web/tools/build.mjs` 生成。`/v1/info` 加 `"www":{"version":"..","api":1}|null`。
- 上传：`stick www push`（第 10 节）用 `PUT /v1/fs` 逐个写 `/www/...`，最后写 `manifest.json`，删掉清单里没有的旧文件。
- **安装包**：`node web/tools/build.mjs` 顺带 `uv build --wheel` 打出两个 wheel：硬件层主机工具 `stick`（命令行 + `stick-mcp`，仓库 `host/`）与软件层 SDK `stick-sdk`（`stick-sdk-mcp`，仓库 `sdk/`，2026-12-03 起），原样（不压缩，清单里 `"plain": true`、`"gz": null`）放 `sdk/<wheel>`，不计入网页体积预算；清单顶层 `sdk` 字段写主机工具的路径（「接口」页的 Python 示例用它）、`sdk_py` 写 SDK 的；`llms.txt` 与英文版 `llms.en.txt`（源文件 `web/src/llms.en.txt`，与中文版逐节对应、开头互相指）里的 `{{wheel}}`、`{{sdk_wheel}}` 换成它们。SDK 依赖名为 `stick` 的包，安装时必须 `--with` 主机工具的 wheel（`uvx --from <sdk> --with <stick> stick-sdk-mcp`），否则 uv 会去 PyPI 找同名的别人的包；两份都按普通文件 gzip、进清单、计入预算。网页切到英文时，首页接入提示语、「接口」「说明」页都指 `llms.en.txt`。Agent 用 `uvx --from http://<设备>/sdk/<wheel> stick …` 装；安装包是 `stick www build` 那一刻的主机工具，随 `stick www push` 更新，不随固件更新。装在仓库外时密钥存 `~/.esp-stick/secrets/devices.json`（`host/stick/paths.py`）；只给 `--url` 不给密钥时按记下的 IP 找，只配对过一台就用它。
- **HEAD**：静态文件回同样的头、不带体；接口与 404 等 JSON 回复对 HEAD 一律不带体。原来 HEAD 也带 JSON 体，留在连接里，uv 先 HEAD 再 GET 时报 `invalid HTTP version parsed`（12-01 实测）。
- httpd 对这类请求会打「URI not found」警告，已把 `httpd_uri` 日志调到 ERROR（副作用：405 也不再打日志，回复照旧）。
- `curl` 不加 `--compressed` 拿到的是 gzip 原文；以后要放 `.whl` 安装包时不压缩存（pip 不解 gzip），兜底规则已支持。

## 6. 按 BOOT 配对（只在内核）

浏览器与新电脑上的 Agent 没有 USB 串口，经 Wi-Fi 配对，人按一下 BOOT 确认（家用局域网，不考虑窃听）。实现：`components/stick_net/net_pair.c`；恢复固件余量小（当时只剩约 2.4 KB，12-01 压过体积后约 23 KB），没放进去（回 404，要配对先回内核或走 USB 串口）。

| 接口 | 鉴权 | 说明 |
|---|---|---|
| `POST /v1/pair` | 开放 | 体 `{"name":"Chrome · Windows"}`（1–32 字节、不含控制字符，否则 400 `bad_args`）。屏幕弹配对请求：名字（单行，超长省略）+ 4 位数字 + 「单击 BOOT 允许」，30 秒有效。回 `{"ok":true,"id":"<16 位十六进制>","code":"4821","expires_s":30}`；已有一个请求在等 409 `busy` |
| `GET /v1/pair?id=..` | 开放 | `{"ok":true,"state":"waiting\|approved\|denied\|expired","left_s":n,"key":"<64 位十六进制>"}`；`key` 只在 `approved` 后的第一次查询给，之后这个 id 作废。id 不认识（已取过密钥、被新请求顶掉、结论超过 30 秒）404 `not_found` |

- 设备只有一把配对密钥（NVS `auth/key`）：允许时给的就是它；还没有时在网页 / 主机**取密钥那一刻**生成（写 NVS 要大栈，在 httpd 任务里做）。`secrets/devices.json` 的用法不变。
- 网页把密钥存在这个浏览器的 localStorage（`stick.key`）。设备不认它时作废、回到未配对并提示重新配对（`core/api.js` 的 `dropKey`）：签名请求回 403 `unpaired`（设备上没有密钥，重刷或全新安装后）或 401 `bad_mac`（别的浏览器 / 电脑重新配对过，设备换了钥）；轮询 `/v1/info` 看到 `paired: false` 而本地还存着密钥时不等报错直接作废。
- BOOT 分配：stick_core 的系统过滤器最先看（开机提示、按住 5 秒配网、配对），配对请求在等时单击 = 允许、双击 = 拒绝并吞掉（Lua `button.on` 与 `/v1/button` 收不到这两下，`down` / `up` / `long` 照常）；其后才是 stick_hid（急停）与 Lua。急停优先：stick_hid 判为急停的那一按（整个手势，含双击的两下、应用已入队的输出）带标记，不算允许也不算拒绝。
- 屏幕：专门的配对页（`stick_ui/src/ui_pair.c`，按样张 `tools/ui_mockup.py --crystal` 的 11-pair 实现，12-01 站长定稿）：名字、4 位数字、单击允许 / 双击拒绝、30 秒倒计时管；允许后主页弹绿色提示条「已配对 · 名字」。只在内核链接。
- 主机 `stick pair --wifi`、MCP `stick_pair(wifi=true)` 与网页走同一套。假设备 `stick fake --pair-auto approve` 直接允许（调网页用）。

## 7. 宏

### 宏 JSON（`web/spec/macro.schema.json`）

步骤与 HID 接口动作（`POST /v1/hid` 的 `HidAction`，`web/spec/openapi.json`）同名同义：不带扩展字段、数值在接口范围内的步骤就是一个合法的 HID 动作。编辑器、接口页、文档用同一套名字。

```json
{"name": "自动填单", "mode": "once", "author": "blocks", "rev": 3, "note": "",
 "steps": [
   {"tap": "A", "mods": ["ctrl"]}, {"text": "hello"}, {"wait": 500},
   {"repeat": 3, "steps": [{"tap": "TAB", "label": "下一格"}]},
   {"moveto": [50, 50]}, {"click": "left"}, {"wheel": -3}, {"media": "volume_up"}
 ]}
```

| 步骤（积木） | 含义 |
|---|---|
| `{"tap":"S","mods":["ctrl","shift"]}`（点按） | 按下再松开一个键。键名只认标准 87 键（`KeyName87`，规范写法大写，如 `A` `F5` `ENTER` `SLASH` `LSHIFT`；F13–F24、NUMLOCK 不进宏）；`mods` 是修饰键 `ctrl` `shift` `alt` `gui`（右边的 `rctrl` `rshift` `ralt` `rgui`），不重复 |
| `{"down":"LSHIFT"}` / `{"up":"LSHIFT"}`（按住 / 松开） | 按住可带 `mods`；`{"up":"all"}` 全部松开 |
| `{"text":"..."}`（打字） | 只限 ASCII 可打字符与换行 `\n`、制表 `\t`（美式布局；键盘设备打不了中文），1–1000 字符（超过 256 是扩展，播放器拆开发） |
| `{"media":"volume_up"}`（多媒体） | 单击一个多媒体键：`volume_up` `volume_down` `mute` `play_pause` `next` `prev` `stop` `brightness_up` `brightness_down`（接口的小写规范写法，不分大小写） |
| `{"wait":500}` / `{"wait":[300,800]}`（等待 / 随机等待） | 等毫秒数（0–600000，超过接口的 5000 是扩展）；数组 = `[最小, 最大]` 区间内均匀随机（扩展），最小 ≤ 最大 |
| `{"move":[dx,dy]}`（移动） | 鼠标相对移动，各 ±2000 的整数，向右、向下为正 |
| `{"moveto":[x,y]}`（移到，扩展） | 绝对位置，主屏百分比 0–100（小数可）；播放器换算成 0–32767 发 ABS_X + MOVETO 两条时间线记录 |
| `{"click":"left","n":2}`（点击） | `left` `right` `middle` `back` `forward`；`n` 连点次数 1–10（扩展），省略为 1 |
| `{"press":"left"}` / `{"release":"left"}`（按住鼠标 / 松开鼠标） | 中间的 `moveto` / `move` 带着按键走，用来拖动、画线；宏停下或出错时播放器松开它按住的键 |
| `{"wheel":-3}` / `{"hwheel":3}`（滚轮 / 横向滚轮） | 格数 ±127、不为 0；竖滚轮向上为正，横向滚轮向右为正 |
| `{"repeat":n,"steps":[..]}`（重复，扩展） | 重复 n 次（1–1000），`steps` 非空，最多嵌套 4 层 |

**手柄宏**（12-09）：顶层 `"kind":"gamepad"`（省略或 `"keyboard"` 是键盘宏）。手柄宏的步骤是**手柄动作**（和主机 `stick pad-send`、MCP `stick_pad_send` 同一套写法，`docs/pad-actions.md`）加 `label`、`repeat`；键盘宏不能有手柄步骤，写混了报「键盘宏里不能有手柄步骤 btn（手柄宏顶层写 "kind":"gamepad"）」，手柄宏里写键盘鼠标步骤同理。只在 USB 模式 `xinput` 下能运行（键盘宏只在 `hid` 下）。播放器载入时把整个宏展开成时间线记录（`docs/interfaces.md`「XInput」节的 op 11–17，连续变化交给设备里的手柄引擎），运行时按时刻分批用 `hid.play` 发。

```json
{"name": "绕圈走", "kind": "gamepad", "mode": "once", "steps": [
  {"motion": "left", "seq": "236", "step": "2f", "hit": "x", "label": "波动拳"}, {"wait": "20f"},
  {"together": [
    [{"stick": "left", "dir": "up"}, {"wait": 4000}, {"stick": "left", "x": 0, "y": 0}],
    [{"circle": "right", "turns": 1, "dur": 4000, "r": 0.6}],
    [{"mash": "a", "hz": 2, "dur": 4000}]]},
  {"neutral": true}]}
```

| 步骤（积木） | 含义 |
|---|---|
| `{"btn":"a","dur":"4f"}`（按一下手柄） | 按下、按住 `dur`（省略 `"4f"`）、松开。键名 `a` `b` `x` `y` `lb` `rb` `ls` `rs` `start` `back` `guide` `dpad_up` `dpad_down` `dpad_left` `dpad_right`（不分大小写） |
| `{"btn_down":"lb"}` / `{"btn_up":"lb"}`（按住手柄 / 松开手柄） | 只按下或只松开，中间可以夹别的步骤 |
| `{"mash":"a","hz":15,"dur":2000}`（连发） | 每秒按 `hz` 下（1 到帧率的一半，省略 15），连按 `dur` |
| `{"trigger":"rt","value":1,"dur":0}`（扳机） | `lt` / `rt` 压到 `value`（0–1）；`dur` 不为 0 时在这段时间里压过去，`"ease":"smooth"` 缓起缓停 |
| `{"stick":"left","dir":"up_right","r":0.7,"dur":"5f"}`（摇杆） | `left` / `right` 推到某处并保持。方向写 `dir`（`up` `down` `left` `right` 与四个斜向 `up_right`…）加力度 `r`（0–1，省略 1），或写 `x`、`y`（各 −1–1，右为 +x、上为 +y）；`dur` 不为 0 时滑过去，可带 `ease` |
| `{"flick":"left","dir":"down","dur":"6f"}`（拨一下） | 推到那里，过 `dur`（省略 `"6f"`）回中 |
| `{"motion":"left","seq":"236","step":"2f","hit":"x"}`（搓招） | 依次推过 `seq` 里的方向（小键盘位置：6 右、2 下、4 左、8 上，5 回中；1–16 个），每个停 `step`（省略 `"2f"`），最后一个方向上按 `hit`（可省），做完回中；`r` 力度 |
| `{"circle":"right","turns":1,"dur":4000,"r":0.6}`（转圈） | 从 `from`（方向名或角度，省略 `right`）起转 `turns` 圈（0.125–20），`"cw":false` 逆时针；`dur` 写 `"until"` 时改写 `period`（一圈多久）、不写 `turns` |
| `{"wave":"right","period":800,"dur":3200,"x":{..},"y":{..}}`（摆动） | 值 = 中心 + 幅度 × 正弦。摇杆写 `x`、`y` 两个分量（至少一个），每个 `{"c":中心,"a":幅度,"f":倍频 −8–8,"phase":相位度数}`；扳机（`lt` / `rt`）直接写 `c` `a` `f` `phase`；`"fade":[起,止]` 强弱渐变 |
| `{"path":"right","pts":[[0,0,0],[300,1,0]]}`（轨迹） | 一串 `[时刻毫秒, x, y]`（扳机是 `[时刻, 值]`），2–256 个点，第一个时刻 0、逐个变晚，点和点之间匀速过渡 |
| `{"neutral":true}`（手柄回中） | 松开全部手柄键、扳机归零、两个摇杆回中 |
| `{"wait":500}` / `{"wait":"20f"}` / `{"wait":"until"}`（等待） | 等这么久；`"until"` = 一直等到被停下（只能是这一串的最后一步） |
| `{"together":[[..],[..]]}`（同时） | 2–4 条轨，每条是一串步骤，一起开始，都做完才往下 |
| `{"repeat":n,"steps":[..]}`（重复） | 同键盘宏：1–1000 次，和「同时」合起来最多嵌套 4 层 |

- **时长**：数字是毫秒，`"2f"` 这样的字符串是帧，按顶层 `fps`（30 / 60 / 120，省略 60）换算；片段类动作的 `dur` 最长 65534 毫秒，`wait` 最长 600000。连发、转圈、摆动的 `dur` 可以写 `"until"`（一直做到被停下或被别的动作接管）。
- **不等做完**：花时间的步骤可带 `"async":true`——不等它做完，后面的步骤同时开始（等同于把它和后面剩下的放进「同时」的两条轨）。
- **接管**：同一个通道（一个键、一个扳机、一根摇杆）后到的动作接管先前的，不用先停。
- **顶层** `"deadzone":"xinput"`：摇杆的值按 XInput 死区映射（力度 0.5 在游戏里约等于推一半）；省略是原样发。`fps`、`deadzone` 只能写在手柄宏里。
- 一轮展开后最多 8000 条时间线记录（`repeat` 次数太多会超）；步骤对象最多 2000 个；文件 16 KB。
- 规则的唯一定义在代码与对照样例：主机 `host/stick/hidtl.py`（`from_pad_actions`，参考实现）、设备 `apps/macro/pad.lua`、网页 `web/src/core/pad.js`，三处对 `web/test/pad_vectors.json` 逐字节相同；结构文件 `macro.schema.json` 对手柄步骤只说明、不逐项约束（`PadStep`）。设计与取舍见 `docs/pad-actions.md`。
- 宏停下、出错、急停时播放器先清掉自己还没执行的记录（`hid.clear`）再让手柄回中（时间线 RELEASE_ALL）。

- 每步可带 `label`（扩展，≤ 24 字节），监视页显示它（没有 label 显示步骤说明）；有 label 的步骤另发 `step` 事件。
- 顶层只认 `name` `kind` `mode` `author` `rev` `note` `steps`（只有这一种格式，不带版本字段）；步骤只认结构里列的字段，多余字段、一个步骤写两种都算错。
- `name` 是宏名，≤ 48 字节，不以 `.` `_` 或空格开头、不以空格结尾（`_` 开头留给播放器自己的文件），不含 `/ \ : * ? " < > |` 与控制字符，不能叫 `kv`；设备上以文件名为准。
- `mode`：`once` 单次 / `loop` 循环（省略 once）；`author`：`blocks` / `agent` / `hand`；`rev` 非负整数，每次保存加 1；保存前与设备上那份的 `rev` 核对，不同就是冲突。`note` ≤ 1000 字节。
- 结构管不到的规则（`web/src/core/macro-format.js` 的 `ruleErrors`，主机 `host/stick/macro.py` 同义）：等待区间先小后大、滚轮不为 0、修饰键不重复、嵌套 ≤ 4 层、展开前 ≤ 500 个步骤对象（含 repeat 本身）、文件（紧凑 JSON）≤ 16 KB。
- **不认识的写法不自动改**：顶层带 `v`、步骤写 `key` / `type` / `scroll` 的文件，主机（`stick macro put`、MCP）拒收，错误里逐条给出该怎么写（如 `steps[0]：没有 key 这种步骤，写 {"tap":"S","mods":["ctrl"]}`、`v：宏 JSON 不带版本字段，删掉 v`）；编辑器不打开、宏列表不导入，提示要改什么（`core/macro-format.js` 的 `oldStyle`）；播放器载入时报错，屏幕显示「宏有错」。

### 宏播放器（应用 `macro`，`apps/macro/main.lua`）

- 宏文件：`/fs/data/macro/<宏名>.json`（设备，Lua `fs.*`；`/v1/fs` 路径 `/data/macro/..`）、`/sd/stick/data/macro/<宏名>.json`（TF 卡，Lua `sd.*`；`/v1/sd` 路径 `/stick/data/macro/..`）；文件名就是宏名。列宏时只认 `.json` 结尾的，一律忽略 `_` 与 `.` 开头的文件和 `kv.json`（播放器的键值表）。
- 当前宏：**两种模式各记各的**（12-09）——键盘宏记在 `kv` 的 `cur`，手柄宏记在 `cur_pad`，切 USB 模式后各用各的、互不覆盖。每次换当前宏（和每次启动）同步写 `/fs/data/macro/_current.json`（`/v1/fs` 路径 `/data/macro/_current.json`），给主机与网页读：`{"where":"fs"|"sd","name":"..","kind":"keyboard"|"gamepad","slots":{"keyboard":{"where","name"},"gamepad":{"where","name"}}}`——顶层是播放器这次启动时那个模式的当前宏（这个模式一个同种的宏都没有时不带 `where`、`name`），`slots` 是两种各自记着的（没选过的不出现）。读的一方按设备现在的 USB 模式取：`kind` 和模式相同用顶层，不同（切了模式、播放器还没重写）用 `slots` 里那一种。旧播放器写的文件只有 `where`、`name`。Lua `fs.*` 只拒绝 `.` 开头的名字，`_` 开头写得进；万一写失败播放器只记一条警告。主机 `stick macro ls` 先读 `_current.json`，读不到或坏了再读 `/data/macro/kv.json` 的 `cur` / `cur_pad`。
- 当前宏在卡上时，选它那一刻把原文存进 `kv`（键 `sd_cache`）；卡被拔或读卡出错时用这份副本，BOOT 照样能跑（卡上的文件被删了不用副本）。
- 谁能把卡上的宏设为当前：播放器、命令行（`stick macro select --sd`）与 MCP 都可以；**网页不行**，「宏」页只让设备上的宏设为当前，当前宏的「移到 TF 卡」「删除」也灰着并写原因（站长 12-01 定：网页上当前宏留在设备上，拔卡照样能用）。
- 启动：读 `kv` 里这个模式记着的当前宏（键盘鼠标模式 `cur`，手柄模式 `cur_pad`）；没有、或它已经被改成另一种宏，就按列表（设备在前、卡在后，各自按名字的 UTF-8 字节序）选同种的第一个；一个同种的都没有就没有当前宏（屏幕写「没有手柄宏：在网页上新建」，单击 BOOT 报「没有宏」）。另一种模式记着的不动。
- 只认和 USB 模式同种的宏（`hid.usb()`；12-09）：双击换宏只在同种的宏里轮，另一种载入后直接跳过，一个都没有时屏幕写「没有手柄宏：在网页上新建」（或「没有键盘宏…」）；主机让跑另一种的宏回 `error`「这是手柄宏，现在是键盘鼠标模式 …」/「这是键盘宏，现在是手柄模式 …」，不运行。`select` 消息也一样：选另一种的宏回 `error`（「这是手柄宏，现在是键盘鼠标模式：切到手柄模式后再设为当前」，带 `kind`），当前宏不变；`reload` 时发现当前宏被改成了另一种，换同种的下一个。
- BOOT：单击 = 运行（`once` 跑一遍、`loop` 开）；运行中单击 = 停止并复位（下次从第 1 步开始）；双击 = 换下一个宏（运行中先停；屏幕显示名字与「第 i/n 个」，读不了的宏也显示出来、再双击跳过）；长按留给以后（不绑动作）。急停的那一按（回调 `stop` 为真，这一按的 down / up / click 都带）只停止并复位，别的不做。
- 急停之后（应用按键暂停，`hid.paused()` 为真，状态栏「应用按键已暂停」）：人再按一下内核先恢复应用来源，再把这一手势照常交给播放器——长按（≥ 0.8 秒、不到 5 秒）只恢复；单击恢复并运行当前宏；双击恢复并换下一个。所以屏幕与报错一律写「长按 BOOT 约 1 秒恢复」（站长 12-03 定，固件不吞恢复那一按）。暂停时空闲页第二行显示「长按 BOOT 恢复」/ "Hold BOOT to resume"（按 `sys.lang()`），出错停下的屏标题「按键已暂停」/ "Keys paused"；主机这时发 `run` 回 `error` 事件「应用按键已被急停暂停：长按 BOOT 约 1 秒恢复，或 stick_start macro 重启播放器」；执行中撞上 `locked` 的报错是「hid 已上锁（急停暂停了应用按键）：长按 BOOT 约 1 秒恢复，或 stick_start macro 重启播放器」。主机急停与恢复都不经播放器的回调，它每 0.5 秒看一次 `hid.paused()`，变了就重画。
- HID 网络来源被主机解锁期间按 BOOT 都是急停，播放器收不到可用的单击；先 `stick hid-lock` 收尾上锁（`stick hid-disarm` 是急停，会连播放器的按键一起暂停）。
- 消息（`POST /v1/apps/msg` 的 `data`）：
  - `{"cmd":"select","name":"..","where":"fs"|"sd"}`（`where` 省略 fs）：设为当前宏（在跑先停），回 `selected` 事件；读不了或宏有错回 `error`，当前宏不变。
  - `{"cmd":"run"}`：跑当前宏；已经在跑回 `started` + `"already":true`。
  - `{"cmd":"run","name":"每日签到","where":"fs"}`：试运行那个宏，不改当前宏，按 `once` 跑一遍（`loop` 的也只跑一轮）；监视页徽章「试跑」，事件带 `"trial":true`。网页「试运行」用它（网页自己先倒数 3 秒）。
  - `rounds`（2026-12-03）：`run`（当前宏与试运行都行）可带 `"rounds":N`，N 是 1–20 的整数或 `null`：跑满 N 轮就停，不管宏是 `once` 还是 `loop`（`once` 宏就跑 N 遍；试跑 loop 宏用它）；`null` 或省略照旧（当前宏按 `mode`，试运行一遍）。越界或不是整数回 `error` 事件「rounds 要是 1–20 的整数（跑几轮后停），现在是 …」，不运行。给了 rounds 时监视页 line1 写「第 r/N 轮 · 第 i/n 步」，`started` / `done` / `stopped` 事件带 `rounds`。
  - `{"cmd":"stop"}`：停止并复位；没在跑回 `stopped` + `"idle":true`。
  - `{"cmd":"reload"}`：重新读当前宏（主机或网页改了文件之后；在跑先停），回 `selected` + `"reload":true`。
  - `{"cmd":"plan", "name":"..", "where":"fs"}` 或 `{"cmd":"plan", "doc":{..}}`：演练，不发 HID、不改当前宏、不停正在跑的。载入、检查，再用假的 hid 走前 `trace` 步（0–200，默认 20），回 `plan` 事件：`ok` `name` `where` `kind` `mode` `objects`（步骤对象数）`total`（展开后一轮步数）`est_ms`（一轮估计用时）`trace`（每步「说明 → hid.* 调用」）；`"json":true` 另带规范化后的宏 JSON。出错回 `ok:false` + `message`。单条事件 ≤ 4 KB，放不下先去掉 json、再砍 trace。
  - 别的 `cmd`、不是对象：回 `error`。
- 事件（`app.emit`，`GET /v1/apps/events`，`data.ev` 区分）：

| `ev` | 字段 |
|---|---|
| `selected` | `name` `where` `kind`（`keyboard` / `gamepad`）`mode` `total`（展开后一轮的步数）`by`（`host` / `boot`）；双击时另有 `index` `count`；reload 时 `reload:true` |
| `started` | `name` `where` `mode`（试运行没给 rounds 时是 once）`total` `by`（`host` / `boot`）`trial` `rounds`（给了才有）；已在跑时 `already:true` |
| `step` | 只在步骤带 `label` 时发：`name` `i`（本轮第几步，从 1 起）`total` `round` `label` |
| `done` | `name` `where` `steps` `ms`（用时）`trial` `rounds`（给了才有）`sent_keys`；once、试运行、给了 rounds 的运行跑完时有 |
| `stopped` | `name` `where` `why`（`boot` 单击、`estop` 急停、`host` 消息、`reload`）`round` `step` `total` `trial` `rounds`（给了才有）`sent_keys`；没在跑时只有 `why:"host"`、`idle:true` |
| `error` | `message`，可能有 `name` `where` `step` `sent_keys`（运行中出错时）；读不了 / 宏有错 / HID 没就绪 / 应用按键被急停暂停 / rounds 不对 / 执行出错（`locked` 急停后没恢复、`bad_action` 写法不对、不认识的步骤） |
| `plan` | 见上面的 `plan` 消息 |

- `sent_keys`（2026-12-03）：本次运行（从 `started` 起）累计实际发出的 HID 动作数。口径：`tap` `down` `up` `media` `move` `moveto` `press` `release` `wheel` `hwheel` 各算 1，`click` 的 `n` 次算 n，`text` 每个字符算 1；`wait` 不算，停下时播放器补发的松开（`up all`、`release`）不算，被急停清掉的不算（一步的动作等 HID 队列发空才计入；发空时应用按键已被暂停就当被清掉）。主机 / 单击停下时队列里剩的照样发完，算上。用来核对「宏跑了、但键到底发出去没有」：`done` 事件 `sent_keys` 为 0 多半是没发出去。

- 屏幕：播放器只用监视页（`monitor.set`）：`name` 宏名、`mode` 徽章（`单次` / `LOOP` / `试跑`）、`source`（`设备` / `TF 卡`）、`state`、`title`（就绪时是宏名）、`line1`（`第 r 轮 · 第 i/N 步`，once 没有轮次）、`line2`（label 或步骤说明）、`progress`（本轮 i×100÷N）。停下是红色停止面板，写停在哪一步。字段按 UTF-8 字节截断，不切开汉字。网页与主机看 `GET /v1/monitor`（`owner` 为 `app`）。
- 执行：逐步发 `hid.tap` / `hid.down` / `hid.up` / `hid.text` / `hid.media` / `hid.move` / `hid.click` / `hid.press` / `hid.release` / `hid.wheel`，`moveto` 用 `hid.play` 发两条时间线记录，`hwheel` 发一条时间线 WHEEL 记录（Lua 没有 `hid.hwheel`）；每步之前先等 HID 队列空（`hid.busy()`，每 10 ms 查一次），`wait` 用 `timer.after`，不占队列。所以停止时最多再执行完当前这一步：打字按 16 个字符一批入队，最多再打出 16 个字符。不拼整轮时间线：Lua 没有清掉应用自己队列的接口，整轮入队后只有急停停得下来。代价是步与步之间多 10–20 ms，节奏不如时间线准，要准的长序列用 `hid.play_file` 另写应用。
- 手柄宏的执行（12-09，`apps/macro/pad.lua`）：载入时 `pad.compile` 把整个宏展开成一轮的记录（分块、每块带开始时刻；写得不对的在这时报）。运行时每 40 ms 看一次，把开始时刻落在未来 5 秒以内的块用 `hid.play` 发出去（跨过轮与轮的交界接着发下一轮的）——提前量让设备按记录里的时刻执行，不受 Lua 任务被拖住影响（Lua 任务优先级低，一次回调能晚几百毫秒；12-09 真机：监视页开着、引擎在出报告时 4 秒里回调只跑了 9 次，提前 250 ms / 1.5 秒时循环宏的轮与轮之间会随机停 20–150 ms）；运行中屏幕最多每秒画一次；停下时最多有 5 秒的记录已在设备里，`hid.clear()` 清掉它们再回中，所以停得住。循环与多轮：下一轮的起点 = 上一轮的起点 + 一轮的时长，轮与轮之间不漂、不断。带 `"until"` 的宏发完之后一直保持，等单击 BOOT 或 `stop`。`line1` 的「第 i/N 步」按展开前的步骤数，带 `label` 的步骤到时刻发 `step` 事件；`sent_keys` 按做完的轮数 × 一轮的动作数算。手柄宏自己做完不回中（最后留着的键、扳机、摇杆保持到下一个宏或手动回中）；经播放器停下从发出到回中：界面风格 a、c 约 30–60 毫秒，风格 b（柔光）可能要几百毫秒（b 的界面重画贵，界面任务挡住 Lua 任务；原因与待定的修法见 `docs/pad-actions.md` 第 13 节）。
- 不认识的步骤与写法不对的 tap / down / up（认不出的键名）：载入（选中、reload、启动）时就报，屏幕显示「宏有错」，不能运行；走到才发现的（如 click 的键名不对，`hid.*` 抛 `bad_action`）报错停下，不跳过。

## 8. 页面

| 页面 | 文件 | 内容 |
|---|---|---|
| 顶栏 | `main.js` | 右边一组两个图标（键盘 / 手柄）：亮的是设备现在的 USB 模式，点另一个确认后 `POST /v1/usb` 切换并重启（约 5 秒）。切换期间（12-09）整页盖一层提示「正在切到手柄模式…已经 N 秒」，别的都点不到、关不掉，免得等的时候重复点；`core/store.js` 的 `switchUsb` 记下 `usbSwitch`，这期间每秒问一次 `/v1/info`，设备回来、模式对上了就收起并提示「已切到手柄模式」；超过 20 秒给「不等了」。设置页「USB 模式」卡片走同一个 `switchUsb`；没配对先弹配对，在发键回 409 `busy` 照常报错；串口模式与救援模式不显示（12-09） |
| 首页 | `pages/home.js` | 设备卡（名称、IP、固件、Wi-Fi、TF 卡、USB 模式）、当前宏（跟 USB 模式走：手柄模式显示手柄宏、键盘鼠标模式显示键盘宏，标题旁有「键盘 / 手柄」标记；这个模式没选过宏时说明去哪里建；双击 BOOT 换了宏、切了模式会自己重读；运行状态）、接入 Agent（复制提示词；那句话跟 USB 模式走，先说清现在是键盘鼠标模式还是手柄模式）、常用入口 |
| 宏 | `pages/macros.js` | 设备 / TF 卡两组、当前宏、运行状态条；只列和 USB 模式同种的宏（键盘鼠标模式列键盘宏、手柄模式列手柄宏，12-09），另一种有几个写在顶上的提示条里，「都显示」点开（手柄宏带「手柄」标签）；编辑、新建、设为当前、试运行（倒数 3 秒）、复制、移动、导入导出、删除 |
| 积木编辑器 | `pages/edit.js`（`#/edit/fs/<宏名>`、`#/edit/sd/<宏名>`、`#/edit/new`，不进导航；12-02 换成 Blockly 风格，自己写、不嵌 Blockly 库） | 左边积木箱（键盘宏：键盘 / 鼠标 / 时间 / 流程；手柄宏：手柄按键 / 摇杆 / 时间 / 流程，12-09，积木箱里的手柄积木只写一句话、拖出来才是完整的；分类配色；时间类琥珀色，免得和红色错误框混），中间工作区（「开始」帽子积木上选单次 / 循环与键盘宏 / 手柄宏——有另一种的专属积木时换不过去，新建的宏跟设备当前的 USB 模式；下面一串积木，重复是 C 形、可折叠），右边 JSON（可收起；实时、选中的积木高亮，点一行选中积木）。字段嵌在积木里：键帽（点开是 87 键键盘、修饰键开关与「录键」；单按左右修饰键写 LShift / RShift，组合里写 Ctrl / Shift / Win）、数字带单位、鼠标键与多媒体下拉、滚轮写「方向 + 格数」、移到点开在小屏幕上取点；手柄积木（写法见第 7 节「手柄宏」）：时长字段是数字加单位下拉（毫秒 / 帧，能「一直」的多一项）；「同时」是 C 形积木，里面一条轨一行、从上到下排（＋轨加到 4 条，多于 2 条时可删），每条轨是一串积木；右键菜单「不等做完」给花时间的积木加 `async`（积木上出现一枚可点掉的标记）；搓招点开是九宫格方向键（点一下加一个方向，可直接写数字、选常用招式）；摆动点开调 x / y 两个分量（中心、幅度、倍频、相位）与强弱渐变，左边画出做出来的轨迹；轨迹点开在圆盘上依次点出经过的位置（点的时刻、坐标可改可删）；手柄键下拉、扳机是滑条加百分比、摇杆与拨一下点开圆盘取点（「8 方向」写成 `dir` + `r`，「自由 / 0.25 格」写成 `x` `y`；拖动取点，右为 +x、上为 +y；画出死区圈、上一步停的位置与滑过去的虚线路线；九宫格方向键一键设到八个方向或回中；X / Y 两位小数输入；吸附「自由 / 8 方向 / 0.25 格」；默认限制在圆内；点圆盘后方向键微调 0.05、Shift 0.25；显示力度、角度与发给电脑的原始值）。拖放用指针事件（鼠标与触屏）：从积木箱拖出新积木；拖一块带着它下面的一串走（按住 Alt 只拖这一块）；松手吸附到最近的连接点，不散放（拖到工作区外放回原处）；拖回积木箱或垃圾桶删除。Delete 只删选中的这一块（重复连同里面的），下面的补上。右键 / 长按菜单：复制、添加名称（设备屏幕显示）、折叠、上移 / 下移（到头移出所在的重复）、删除；长按的菜单放在积木下面（放不下放上面），不盖住积木。撤销 / 重做（Ctrl+Z / Ctrl+Shift+Z）、Ctrl+S 保存。「显示字段名」：积木上小字标出 JSON 字段名（`tap` `mods` `text`…），宏扩展字段用虚线框。「预览」（只有手柄宏有）：不连设备，网页照设备引擎的算法（`core/pad.js`，同一套整数运算、同一张正弦表）把宏算一遍——时间轴可拖、可逐帧前后走、可播放，显示那一刻两个摇杆的位置、两个扳机的深度与按着的键，当时在做的积木发绿光。「开始」积木上手柄宏多两项：按多少帧换算（`fps`）与摇杆原样发 / 补偿死区（`deadzone`）。底栏对手柄宏显示展开后的记录数与准确的一轮时长（带 `until` 的写「一直到被停下」）；做完时还有键按着、扳机压着或摇杆没回中会提示，并给「末尾加回中」。「录制」（只有键盘宏有）：在页面里按键，可打字符并进打字、其它键成点按（带修饰键）、停顿 ≥ 0.3 秒插等待，加在选中的积木后面（没选中加在最后）。窄屏：分类条点开弹层点选追加，积木靠左边把手拖动，长按出菜单。底栏：步数（展开后）、一轮约多久、位置与版本、错误数、备注。校验：结构 `spec/macro.schema.json`（`core/schema.js`）+ 规则 `core/macro-format.js` 的 `ruleErrors`，错误写在出错积木下面（不撑宽积木），猜得出的给「改成 …」；宏名单独查（`nameError`）；有错不能保存。写法不对的宏（顶层 `v`、`key` / `type` / `scroll`）不打开，提示要改什么；保存写 author `blocks`、rev 加 1、通知播放器 reload；先核对设备上的 rev，被别人（Agent）改过就问「载入设备上的版本 / 另存为副本 / 用我的覆盖」；改名 = 写新文件再删旧的（当前宏跟着改选）；没保存的修改在本浏览器留一份，下次打开同一个宏（设备上 rev 没变）时问要不要恢复；离开页面前提醒。「⋯」里：试运行（先保存；倒数 3 秒，可取消，`core/trial.js`，宏列表共用）、导出 JSON、导入 JSON（贴入宏 JSON，看校验结果，载入替换积木、种类、模式与备注） |
| 接口 | `pages/api.js`、`core/schema.js` | 接口文档加在线调试（开发者工具式，自己写）。运行时取 `/openapi.json`；本页挂载时给 body 加 `ap-on`，main 全宽。宽 ≥ 1280 三栏：左导航 264px（搜索框，「/」聚焦，路径、方法、中英摘要都能搜、命中高亮；分组可折叠、当前组总展开；每行方法标签 + 等宽路径，摘要在悬停提示里）、中间文档（内容约 760px）、右调试台 440px，导航与调试台吸顶各自滚动；1024–1279 导航收进「全部接口」抽屉，文档与调试台两栏；< 1024 单栏，顶部接口选择按钮（方法 + 路径）点开全屏接口面板，下面「文档 | 调试」分段切换。方法标签等宽 42px、方法色淡底细边。文档：组名、摘要标题、接口条（方法 + 路径，复制 `方法 http://设备/路径`）、属性行（HMAC 签名 / 开放、只在内核 / 配网，风险琥珀标签）、说明；参数表；请求体与回复用属性列表（名字、类型、必填、约束小标签、说明；嵌套「显示子字段」，几种写法用分段标签选看，长取值表折起带过滤；内部结构名只在悬停提示）；二进制体逐条「十六进制 | 含义」，`x-repeat` 写成「片段 × 次数」；回复示例高亮（按结构生成的注明）；错误码表（本接口的 `x-errors`，通用的折起），有 `example` 的「填入调试台」。调试台：请求行与配对状态；参数行；「示例」下拉、格式化、重置；JSON 编辑器（透明 textarea 叠高亮层，行号，自动增高到 360px，Tab 插两个空格，Ctrl / ⌘ + Enter 发送）；紧贴其下的校验条按结构实时校验（`core/schema.js`：定义用到的 JSON Schema 子集加 `x-case-insensitive`、`x-max-bytes`），问题列出位置、原因与「改成这样」；校验不过拦住发送，可「仍然发送」测设备自己的报错；会按键 / 重启 / 离线 / 改数据的先勾「我知道」。回复：状态栏（状态码、错误码、耗时、大小）、「正文 | 头」页签、高亮 JSON 与复制；设备回错时显示该错误码说明与「填入正确示例」；`/v1/snap` 画成图，其它二进制只显示大小。二进制请求体网页不发，用命令行或「复制为」（Python：`stick` 库 `ops.make_connect` + `Client.request`，签名它做；HTTP 原文：签名头留占位）。只写了骨架的接口缺哪块不显示哪块 手柄与宏在导航里各自成一组（12-09）：「手柄（XInput）」排在「HID 键盘鼠标」后面，「宏」排在「应用与宏」后面。两者都没有自己的端点，定义顶层的 `x-guides`（来源 `host/stick/apiguides.py`，`python -m stick.apispec` 生成）给每组一篇指南和一份接口清单：组里先是指南（按步骤写清每一步发什么请求：请求行、说明、请求体、回复示例；手柄示例的字节由 `hidtl` 现算；只有文档、没有调试台），再列相关的接口——还是原来那几个端点（如 `POST /v1/usb`、`POST /v1/hid/timeline`、`GET /v1/hid`），在这一组里点开时默认选指南指定的示例（时间线默认「手柄：按一下 A」）、查询参数先填好，路由是「方法 路径 @组」。指南每一步的「打开这个接口」跳到同组的那一条。站长 12-09 反馈：只在最前面放一组「指南」时，手柄的接口都混在「HID 键盘鼠标」里，看不出有手柄部分。 |
| 设置 | `pages/settings.js` | 记住的 Wi-Fi（忘记、添加并换过去）、宏播放器开机自启开关、这个浏览器的配对（可取消）、USB 模式（键盘鼠标 / 手柄 XInput 二选一，确认后 `POST /v1/usb` 重启生效；串口模式只显示不给选；首页设备卡另有一行 USB 显示当前模式）、屏幕（亮度、空闲后调暗与关屏、常亮 / 省电 / 出厂三个快捷，`/v1/display`）、时间与时区（常用时区一键设成浏览器的，表外用 `stick tz`）、设备与固件（各 OTA 槽、网页版本、内存；找设备、重启）。语言不在这里：顶栏右边的 English / 中文 按钮一次切换网页与设备屏幕（`/v1/lang`） |
| 说明 | `pages/guide.js` | 设备是什么、BOOT 手势表、宏、安全须知、换网络、语言、给 Agent、出问题时 |

样张：`web/mock/index.html`（左边切页面与状态，右边手机 / 电脑两种宽度）。

## 9. 目录

```
web/
  src/core/      tokens.css（生成）、base.css、sha256.js、api.js、ui.js、schema.js（JSON Schema 子集校验器，接口页与积木编辑器共用）、
                 macro-format.js（宏 JSON：规则、不认识的写法、统计）、macros.js（读写设备上的宏）、trial.js（试运行倒数）
  src/pages/     各页面
  spec/          openapi.json（接口）、macro.schema.json（宏 JSON，web/tools/gen_macro_schema.mjs 生成）、keys.json（键表，生成）
  mock/          样张（假数据）
  tools/         gen_tokens.mjs、构建脚本
  test/          node --test
```

`node_modules/`、`dist/` 不进 git。

## 10. 主机命令

命令行 `uv run --project host stick <命令>`（Agent 加 `--json`）与 MCP 工具一一对应（`stick_` 前缀，`-` 换成 `_`）；实现在 `host/stick/webops.py`，宏格式在 `host/stick/macro.py`，假设备 `stick fake` 都模拟了。

| 命令 | MCP | 说明 |
|---|---|---|
| `stick www build` | `stick_www_build` | 在仓库根下跑 `node web/tools/build.mjs`，产出 `web/dist/`；报版本、文件数、原大小与 gzip 后大小。脚本不在 `not_found`，没有 node `no_node`，构建失败 `build_failed`（带输出最后 20 行） |
| `stick www push [--dir web/dist]` | `stick_www_push` | 先核对清单（每个 `<路径>.gz` 都在、大小与 `gz` 一致、路径不含 `..`、`/www/<路径>.gz` ≤ 96 字节），再逐个 `PUT /v1/fs` 到 `/www/<路径>.gz`（显示第几个与累计字节），最后写 `/www/manifest.json`，删掉 `/www` 下清单里没有的文件与目录 |
| `stick www status [--dir web/dist]` | `stick_www_status`（只读） | 本地清单的版本与设备 `/v1/info` 的 `www` 对比：`local`、`device`（`null` = 没装）、`same` |
| `stick pair --wifi [--name 名字]` | `stick_pair`（`wifi=true`） | 第 6 节：`POST /v1/pair`，提示「设备屏幕上会出现 4821，单击 BOOT 允许」（`--json` 时也打到 stderr），每 0.5 秒 `GET /v1/pair?id=` 到 `approved` / `denied` / `expired`；拿到 key 先用它签一次 `GET /v1/status` 验过，再照 USB 配对存进 `secrets/devices.json`（`last_ip` 存 `IP:端口`）。设备用 `-d` / `--url` 指，都不给时 mDNS 只找到一台就用它。名字默认「本机名 · stick」，≤ 32 字节。错误：`denied`、`expired`、`busy`、旧固件 `unsupported`。`stick pair [--port COM3]`（USB 串口）不变 |
| `stick macro ls` | `stick_macro_ls`（只读） | 设备（`/v1/fs/list?path=/data/macro`）与卡（`/v1/sd/list?path=/stick/data/macro`）两组，逐个取 JSON 报 `mode` `steps`（展开前）`expanded`（展开后一轮）`rev` `author`，坏的带 `error`；`current` 读 `_current.json`，读不到退回 `kv.json` 的 `cur`（`from` 说是哪个）；`player`：装了没有、在不在跑、监视页状态。没卡时 `sd` 为 `null`、`sd_error` 写原因 |
| `stick macro get <名> [--sd] [-o 文件]` | `stick_macro_get`（只读） | 取 JSON（`doc`）；`-o` 存成缩进的 JSON（给目录就存 `<名>.json`） |
| `stick macro put <文件> [--sd] [--name 名] [--force]` | `stick_macro_put`（另可直接给 `doc`） | 宏名 = `--name` > 文档 `name` > 文件名。先 `macro.validate`（不合法 `bad_macro`，`errors` 列全部；宏名以 `.`、`_` 开头或叫 `kv` 是 `bad_name`），再读设备上同名的：已有且 `rev` 与本地不同就 `conflict`（`remote_rev` `local_rev`），`--force` 覆盖（新 rev 取两者大的加 1）；上传紧凑 JSON，`rev` = 本地 rev + 1，并把新 rev 写回本地文件（只改 `"rev"` 那一处，没有就整体重写；MCP 给 `doc` 时不写回）。更新的是当前宏且播放器在跑、空闲时发 `reload`；正在跑就只提示 |
| `stick macro rm <名> [--sd]` | `stick_macro_rm`（危险） | 删文件；删的是当前宏时提示 |
| `stick macro select <名> [--sd]` | `stick_macro_select` | 发 `{"cmd":"select",..}` 并等 3 秒内的 `selected` / `error` 事件 |
| `stick macro run [名] [--sd]` | `stick_macro_run`（危险） | 不给名字跑当前宏；给名字 = 试运行（不改当前宏，按 once 跑一遍）。等 `started` 事件就返回，不等跑完。会真的按键：先确认前台窗口 |
| `stick macro stop` | `stick_macro_stop` | 发 `stop` 等 `stopped`；播放器没在跑就什么都不做 |

- select / run 时宏播放器没在跑：装了就先启动它（`POST /v1/apps/start`，会停掉正在跑的别的应用，结果带 `player_started`、`stopped_app`）；没装 `no_player`（先 `stick push apps/macro`）。
- 播放器回的 `error` 事件转成 `macro_error`（`message` 是播放器的原话）；3 秒内没回音不算失败，结果 `confirmed:false` 并提示看 `stick events`。
- 测试：`host/tests/test_www.py`、`test_pair_wifi.py`、`test_macro_cmd.py` 对假设备；`test_macro.py` 校验宏格式，并用嵌入的 Lua 5.4（`lupa`，开发依赖）配一套照 `docs/lua.md` 写的假 API 真跑 `apps/macro/main.lua`（不碰设备、不按键）。
