# esp-stick 接口（M1 定稿、M2–M4 接口 2026-11-29）

各工作包只按本文与 `components/*/include/*.h` 写代码；要改接口先改这里。

## 1. 固件与启动

- 两个固件项目：`firmware/rescue`（project `stick_rescue`，写进 factory 分区 `rescue`）、`firmware/kernel`（project `stick_kernel`，写进 `kernel_a` / `kernel_b`）。共用 `firmware/common.defaults`，各自再叠 `sdkconfig.defaults`。
- 只有 USB 首刷（`stick usb-flash`）写引导程序、分区表和恢复固件；之后一切经 Wi-Fi。
- 引导程序开回滚（`BOOTLOADER_APP_ROLLBACK_ENABLE`）。镜像用 `secrets/signing_key.pem`（RSA-3072）签名，`esp_ota_end` / `esp_image_verify` 验签（`SECURE_SIGNED_APPS_NO_SECURE_BOOT`，不烧 eFuse）。
- 版本号：项目 CMakeLists 里 `set(PROJECT_VER "x.y.z")`。**构建号 build** = `esp_app_get_elf_sha256` 的前 16 位十六进制（= ELF 文件 SHA-256 前 16 位，主机端可算）。

### 启动规则

1. 内核新版本 OTA 写入后重启，进入 `pending`（待确认）。60 秒内收到 `POST /v1/ota/confirm` 标记有效；超时自己重启，引导程序回滚到上一版本。待确认期间崩溃重启同样回滚。
2. 内核每次启动先跑 `ota_boot_guard`：因崩溃（panic、看门狗、掉电以外的异常）重启就计数，连续 3 次切恢复固件；稳定运行 30 秒清零。计数放 RTC 不掉电内存。
3. 内核开机显示 2 秒「按 BOOT 进入恢复」，期间按下 BOOT 切恢复固件。
4. 另一个内核槽为空或无效时，回滚落到恢复固件。
5. 恢复固件能收内核（写入内核槽并引导过去），能 `POST /v1/boot` 回内核；恢复固件自身只由内核经 `POST /v1/ota?slot=rescue` 写入。
6. OTA 写入时在 NVS（`ota` 命名空间）记下期望的构建号；下次启动若运行的不是它，就记「已回滚」并发 `ROLLED_BACK` 事件，`/v1/info` 的 `ota.last` 能查到。
7. 已确认过的版本自动确认：每个内核槽在 NVS 记上次确认的构建号（`ok_a` / `ok_b`）。切到恢复固件会清空 otadata，之后回内核会以待确认启动；运行的构建号等于该槽记录时直接确认，不等主机。
8. 内核待确认时不接受新的 OTA（409 `pending`），先确认或回滚。
9. 写恢复固件借用另一个内核槽中转：镜像先写进去、验签通过再拷进 factory，最后擦掉中转槽首扇区。代价是另一个内核槽里的回退版本被清掉。

## 2. 网络

- 设备编号 `id` = `stick-` + Wi-Fi STA MAC 后 3 字节小写十六进制，如 `stick-a1b2c3`。也是 mDNS 主机名、配网热点 SSID。
- **记住的网络**（2026-12-01）：最多 3 个（`NET_WIFI_SLOTS`），存 NVS `net` 命名空间的 `wlist`（网络名、密码、上次连上的信道与 Unix 时间），最近连上的在前，满了挤掉最久没用的。只有**连上、拿到 IP** 才进表或排到第一：配网页与 `POST /v1/wifi` 提交的网络先当「候选」放在内存里，连上才记住；密码不对（auth）的候选直接丢掉，找不到（not_found）的留着下一轮再试。旧键 `ssid` / `pass` 始终同步成表里第一个，回滚到旧内核、旧恢复固件照样能连；开机时旧键与表头不同（旧固件上配过网）就把它并进来排第一。恢复固件与内核共用（stick_net）。
- **选网顺序**：开机先按上次的信道直连最近那个（约 1 秒）；不行就扫描一次，在记住的里挑附近看得到的（最近用的优先），一个都看不到就挨个试（可能是隐藏网络）；一轮都失败按 1、2、4、8、10 秒退避后重新扫描。连着时掉线先在原网络上重试 3 次（退避 1、2、4 秒），再扫描换别的，所以路由器重启、`stick drill wifi` 不会换网络。连上路由器 15 秒还没拿到 IP 算失败（no_ip）。
- 开 APSTA 配网的三种情况：一个都没记住；扫全信道的一整轮里记住的网络**都是「找不到」**（`not_found`，换了地方，约 5 秒内开，2026-12-03）；或 `sta_timeout_s`（默认 60）内一个都连不上（网络在附近却连不上：密码不对、超时、拿不到 IP，比如路由器在重启）。开机那次「按上次的信道直连」只扫一个信道，它的「找不到」不算。SSID = `id`，WPA2，密码 8 位数字：每台设备固定，第一次开热点时随机生成、存 NVS `net/ap_pass`，以后一直用（手机记住的热点密码一直对；全新安装擦了 NVS 才换，2026-12-03），显示在屏幕上（含 Wi-Fi 二维码）。热点期间后台继续按上面的顺序重试，连上记住的网络 10 秒后关热点。
- 连接中：柔光主页底部的胶囊每 3 秒在「正在连接」与「按住 BOOT 5 秒配网」之间轮换（2026-12-03）。
- 配网页：`http://192.168.4.1/`（只在配网期间、只给从设备热点进来的请求，不要 HMAC——局域网里来的 `/` 照常是设备网页，`/prov/*` 回 403 `not_ap`（2026-12-02），免得联网时进配网的那几分钟里，局域网里谁都能不经鉴权忘网络、换网络；页面源文件 `components/stick_net/prov.html`，构建时去缩进与注释再 gzip 嵌进固件（`tools/gz_page.py`），中英两套文字，约 7.4 KB）：
  - `GET /` 页面；`GET /prov/scan` 附近网络 `{"ok":true,"networks":[{"ssid","rssi","secure"}]}`（设备正在连网时 503 `scan_busy`）。
  - `POST /prov/wifi`（表单 `ssid`、`pass`）设为候选，回 `{"ok":true}`，约 1.5 秒后才切信道去连，让回复先到手机；不合法 400 `bad_wifi`。
  - `GET /prov/status` 给页面轮询：`{"ok":true,"id":..,"state":"idle|connecting|got_ap|up|failed","ssid":..,"reason":"auth|not_found|timeout|no_ip"|null,"ip":..,"rssi":..,"known":[{"ssid","last_ok","channel"}],"max":3}`；候选这次的结果优先，没有候选时连着就是 `up`。
  - `POST /prov/forget`（表单 `ssid`）忘记一个；没记住 404 `not_found`。
  - `POST /prov/lang`（表单 `lang=zh|en`，2026-12-01）设界面语言，设备屏幕立即换（同 `POST /v1/lang`），回 `{"ok":true}`；不认识 400 `bad_lang`。`/prov/status` 另带 `"lang":"zh|en","lang_chosen":bool`。页面打开时：设备上有人选过语言（`lang_chosen`）就照它显示，没选过就按手机浏览器语言（`navigator.languages`，`zh*` 为中文，其余英文）显示并 `POST /prov/lang` 设一次；右上角可切换，切换也 `POST`。
  - `POST /prov/leave` 退出配网：清掉候选，回 `{"ok":true}`；已联网约 1.5 秒后关热点，没联网就约 1.5 秒后去连记住的网络（热点等连上再关）。页面上是失败页的「放弃，回到 X」和已连着时的「不换了，关掉热点」。
  - 页面提交后显示进度（已保存 → 连接网络 → 获取 IP），连上显示 IP，失败写原因；手机被切信道踢下热点时提示看屏幕，重连热点刷新后能看到上次的原因。
  - STA 连上 10 秒后关热点。
- mDNS：主机名 `id`，实例名 `Keyling <id>`（只给人看；电脑端认 TXT 的 `id`），服务 `_stick._tcp` 80 端口，TXT：`id`、`mode`（kernel / rescue）、`ver`、`build`、`api=1`。
- 按住 BOOT 5 秒手动进配网（`net_provision_start`）；配网中再按住 5 秒退出配网（`net_provision_stop`：已联网就关热点，没联网就关热点、回记住的网络）；急停的那一按按多久都不进。配网页屏幕底行每 3 秒在地址 192.168.4.1 与「按住 5 秒退出」之间轮换。手势见下「BOOT 键」。
- 设备网页（2026-12-01，只在内核）：不在配网期间，`GET /` 与其它不是 `/v1`、`/v1/*`、`/prov/*` 的 `GET` 由 `/fs/www` 静态托管，见第 9 节「设备网页」；配网期间 `/` 仍是配网页，其它路径 404。恢复固件的 `/` 不在配网期间只回设备编号。
- Wi-Fi 密码为空（开放网络）或 8–64 字节，否则 400 `bad_wifi`。
- Wi-Fi 不省电（`WIFI_PS_NONE`），HTTP 连接设 `TCP_NODELAY`：设备常插 USB 供电，换请求延迟低、抖动小。恢复固件与内核共用（stick_net）。
- 有手机连着配网热点时暂停 STA 重连，避免切信道把手机踢掉；但配网页 1 分钟没有请求（页面关了、手机放着）就照常重连，不再无限期等。只算配网页自己的请求（`/`、`/prov/…`）；手机系统的联网探测与门户跳转不算。
- 强制门户（2026-12-02，内核与恢复固件都有，只在配网期间）：手机连上热点后系统自动弹出配网页，不用手动开 192.168.4.1。
  - DHCP：热点照 ESP-IDF 默认把 DNS 设成 192.168.4.1；另下发选项 114（RFC 8910 门户地址）`http://192.168.4.1/`，新系统直接用它。
  - DNS：配网期间在热点上答 UDP 53，A 记录一律答 192.168.4.1（TTL 0），别的类型回空答案；不在配网就不监听。
  - HTTP：从热点（本地地址 192.168.4.1）进来的 GET / HEAD，路径没有路由，或 Host 是别的域名，一律 302 到 `http://192.168.4.1/`（手机的 `/generate_204`、`/hotspot-detect.html`、`/connecttest.txt` 等探测都走这里）；接口路径（`/v1…`、`/prov/…`）照常回 404。从局域网（联网时手动进配网）进来的请求不跳转。
  - iOS 弹出的门户小窗在网络变化时会自己关：提交后设备切信道可能把手机踢下热点，结果看设备屏幕。

### BOOT 键（2026-11-30）

设备只有 BOOT 一个可用键（RST 连芯片复位脚，软件改不了，这块板默认还没接通）。开机后它是可编程键，手势由 stick_button 统一识别（10 ms 轮询、20 ms 去抖）：

| 事件 | 条件 | 给谁 |
|---|---|---|
| `down` / `up` | 按下 / 松开 | 应用、主机 |
| `click` | 短按松开，300 ms 内没有第二下（所以松开后晚 300 ms 才发） | 应用、主机 |
| `double` | 两次短按，第二下在第一下松开后 300 ms 内按下 | 应用、主机 |
| `long` | 按住满 0.8 秒（不等松开，只发一次；这一按松开后不再发单击） | 应用、主机 |
| `hold` | 按住满 5 秒 | 系统：进配网（主机也看得到） |

系统保留、不能改的：开机提示的 2 秒内按下进恢复固件；HID 网络来源已解锁、正在输出或电脑端还按着键时按下是急停（按下那一刻生效，不等手势判断），这一按的事件带 `stop` 标记、按多久都不进配网。双击里第一下是急停时，第二下与 `double` 事件也带 `stop`，不会恢复应用来源。
配对请求在等 BOOT 时（第 3 节「按 BOOT 配对」）：单击 = 允许、双击 = 拒绝，这两下归系统，应用（`button.on`）和主机（`/v1/button`）都收不到；`down` / `up` / `long` 照常给。急停的那一按（含双击里任一下）不算允许或拒绝，事件照常带 `stop` 给应用与主机。
分配（2026-12-01）：stick_button 先交给系统过滤（stick_core，只有一个：开机提示、按住 5 秒、配对），它可以吞掉手势事件（不吞 `down`）；再按订阅顺序给 stick_hid（急停、事件环）、Lua 运行时。stick_hid 判定急停时调 `button_mark_stop()`，系统过滤据 `button_press_stop()` 不认这一手势（含只排着队、还没输出的应用 HID）。
急停暂停了开着的应用来源后（状态 `HID_APP_PAUSED`，状态栏「应用按键已暂停」），人再按一下（不是急停的那一按）的单击 / 双击 / 长按会先恢复它，再把这一手势照常交给应用与主机，应用回调里马上能发 `hid.*`。所以**对人的说法统一是「长按 BOOT 约 1 秒恢复（单击也能恢复，但会同时运行当前宏）；或重启那个应用」**：长按（满 0.8 秒、不到 5 秒）宏播放器不响应，只恢复；单击恢复的同时宏播放器把它当单击，运行当前宏；双击恢复并换下一个宏。按住满 5 秒照旧进配网。站长 12-03 定：固件不吞恢复那一按，只改说明。

主机：`GET /v1/button?since=N&max=M` → `{"ok":true,"next":n,"down":false,"press_stop":false,"events":[{"seq","ms","ev","stop"}]}`（环里留最近 32 条，`since` 取上次的 `next`）；
`stick button`（列出）/ `stick button -f`（跟踪）/ `stick button --wait`；`ops.button_events`、`ops.button_wait`；MCP `stick_button`（`wait_s` 等手势）。
Lua 应用订阅了 BOOT 时主机照样收到事件，谁来响应由应用与主机自己约定（不要两边都动作）。

## 3. 鉴权

- 每台设备一把 32 字节密钥，NVS `auth` 命名空间 `key`。经 USB 串口命令 `key <64位十六进制>` 写入，或经 Wi-Fi 申请、人按 BOOT 允许后领取（下「按 BOOT 配对」；摸得到设备 = 有权配对）。主机存 `secrets/devices.json`。
- 除 `GET /v1/info`、`GET /v1/nonce`、`/v1/pair`（下「按 BOOT 配对」）和配网页、设备网页外，所有 `/v1` 接口都要 HMAC：
  1. `GET /v1/nonce` → `{"nonce":"<32位十六进制>","ttl_s":60}`。设备最多存 16 个（满了挤掉最早的），用一次就作废，60 秒过期。
     另外，凡经过鉴权检查的回复（成功或 401）都带头 `X-Stick-Nonce: <新 nonce>`（stick_net 实现：内核 b1be0e87、恢复固件 ff9395a8 起；旧固件不带时主机退回 `GET /v1/nonce`），主机直接用于下一个请求，省掉 `GET /v1/nonce` 一趟；拿到 `bad_nonce` 时回复里也带着新的，可立即重发。
  2. 请求带两个头：
     - `X-Stick-Sha256: <请求体 SHA-256 小写十六进制>`（空体也要发：`e3b0c442…b855`）
     - `Authorization: Stick <nonce>:<mac>`
  3. `mac` = 小写十六进制 `HMAC-SHA256(key, "stick-v1\n" + 方法 + "\n" + URI + "\n" + nonce + "\n" + 体哈希)`。方法大写；URI 是请求行里原样的路径加查询串（如 `/v1/logs?since=10`）。
  4. 设备先核 nonce 与 mac（请求体之前），读完请求体再核体哈希，不符就丢弃（OTA 不切分区）。比较用恒定时间。
- 连接：HTTP/1.1 持久连接，主机应复用（新建 TCP 连接约 30 ms，复用约 0）；设备每个连接都设 `TCP_NODELAY`。主机 `stick.client` 按设备地址维护连接池与 nonce 缓存，复用的连接被设备关掉时换新连接重发一次。
- 拒收鉴权时设备另发状态事件 `AUTH_REJECTED`（`/v1/status` 的 recent，detail 是下面的错误码）：`bad_nonce`（nonce 过期或已用过，常见于刚重启、隔了一阵才发、几个主机同时用）主机换新的重发即可、不用管；`bad_mac`（这台主机的配对密钥和设备认的不同，设备另配对过）与 `unpaired` 要重新配对；`auth_required` 是请求没带签名头。主机 `stick status` / MCP `stick_status` 给这些事件加了说明 `note`（2026-12-03）。
- 错误：没带或格式错 401 `auth_required`；nonce 无效 401 `bad_nonce`；mac 错 401 `bad_mac`；设备没配对 403 `unpaired`；体哈希不符 400 `body_mismatch`。

### 按 BOOT 配对（2026-12-01）

浏览器、新电脑上的 Agent 没有 USB 串口，经 Wi-Fi 申请，人在设备上按 BOOT 确认（家用局域网，不考虑窃听）。stick_net 实现（`net_pair.c`），只在内核（内核 main 调 `net_pair_start`）：恢复固件镜像按 64 KB 对齐，加了会越界，恢复固件对 `/v1/pair` 回 404，要配对先回内核或用 USB 串口 `key`。

<!-- 由 web/spec/openapi.json 生成，勿手改（ops pair） -->
| 方法 路径 | 鉴权 | 范围 | 说明 |
|---|---|---|---|
| POST /v1/pair | 开放 | 只在内核 | 申请配对：屏幕弹 4 位数字，人单击 BOOT 允许（30 秒）。开放，不用签名。同一时间只有一个请求在等。之后轮询 GET /v1/pair?id=；领到的是设备现有的密钥，没有才生成。错误：400 `bad_args`、409 `busy`、403 `bad_host`、429 `cooldown`。 |
| GET /v1/pair?id=.. | 开放 | 只在内核 | 查配对结果；允许后第一次查询带密钥。开放。约每秒查一次。key 只给一次，之后这个 id 作废；结论出来 30 秒后、或被新请求顶掉，再查回 404。错误：400 `bad_args`、404 `not_found`、500 `nvs`、403 `bad_host`。 |
<!-- 生成结束 -->

- 同一时间只有一个请求在等；有了结论（允许、拒绝、过期）后结果再留 30 秒，期间新请求可以直接顶掉它。
- 冷却（2026-12-02）：拒绝后 60 秒内不收新请求，连着拒绝每次加倍（最多 8 分钟，允许后清零）；过期后 15 秒内不收；期间 429 `cooldown`，消息里写还要等几秒。防止有人不停申请，让配对页一直挂着等人顺手一按。
- Host 头（2026-12-02）：只认 IP 字面量、设备编号、`<编号>.local`（及 `.lan` `.home` `.localdomain` `.home.arpa`），别的 403 `bad_host`。挡住 DNS 重绑定：恶意网页把自己的域名解析到设备地址时，浏览器带的 Host 是那个域名。
- 名字要是合法 UTF-8（进日志、黑匣子与 `/v1/status`）。
- 允许给的就是设备那一把密钥（NVS `auth/key`）；还没有就在领取时生成一把（`net_set_key`，旧 nonce 作废）。`secrets/devices.json` 的用法不变。
- 按键：单击允许、双击拒绝，这两下不交给应用与主机；HID 正在输出、已解锁或应用输出还排着队时按下仍是急停，不算允许（第 2 节「BOOT 键」）。
- 屏幕：状态 `PAIRING`（系统页，detail `<4 位数字>\t<名字>`）。内核画专门的配对页（`stick_ui/src/ui_pair.c`，样张 `tools/ui_styles.py` 的 11-pair、12-pair-agent）：卡片左上锁图标 +「配对请求」+ 名字（单行，放不下循环滚动），左下「单击 BOOT 允许 / 双击拒绝」，右侧 48 号 4 位数字，底部 30 秒倒计时管。允许后发事件 `PAIRED`：主页提示条「已配对 · <名字>」（绿色）。页面只用 20 号字，独有的字只进 20 号子集（`tools/gen_font.py` 的 `SMALL_ONLY_FILES`；其它文件逐条用 `UI_T20` / `UI_T24` 标）。
- 主机 `stick pair --wifi`、MCP 与网页走同一套。

## 4. 设备协议 `/v1`

JSON，UTF-8。成功 `{"ok":true,...}`；失败 HTTP 状态码 + `{"ok":false,"error":"<代码>","message":"<说明>"}`。

<!-- 由 web/spec/openapi.json 生成，勿手改（ops device wifi screen ota debug） -->
| 方法 路径 | 鉴权 | 范围 | 说明 |
|---|---|---|---|
| GET /v1/info | 开放 | 内核与恢复固件 | 设备信息：编号、固件、内存、Wi-Fi、OTA 槽、TF 卡、网页版本。开放，不用签名。主机靠它认出设备、固件与是否配对；恢复固件里没有只在内核的段。 |
| GET /v1/nonce | 开放 | 内核与恢复固件 | 取一次性 nonce（签名用，60 秒有效；鉴权过的回复头 X-Stick-Nonce 也会附送）。开放。每个 nonce 用一次作废、60 秒过期；设备最多存 16 个，满了挤掉最早的。用回复头附送的可省掉这一趟。 |
| GET /v1/status | HMAC | 内核与恢复固件 | 状态总线快照：当前有哪些状态、事件。active 是当前开着的状态，recent 是最近的事件；屏幕、灯珠都按这些显示。 |
| GET /v1/logs?since=..&max=.. | HMAC | 内核与恢复固件 | 日志环。增量取：since 填上次的 next。boot 变了说明重启过，序号从 0 重来。每 300 毫秒轮询一次就是实时跟踪。 |
| POST /v1/identify | HMAC | 内核与恢复固件 | 找设备：屏幕与灯珠提示 5 秒。用来认出是哪一台，不改任何设置；不要请求体。 |
| POST /v1/reboot | HMAC | 内核与恢复固件 | 回复后 0.5 秒重启。重启前先松开所有键。新内核待确认时重启等于回滚（引导程序回到上一版本）；不要请求体。下次开机 GET /v1/info 的 restart_cause 为 net。风险：会重启。 |
| GET /v1/lang | HMAC | 内核与恢复固件 | 屏幕（系统界面）的语言：zh / en，chosen 表示有人选过。只管设备屏幕（系统界面）；应用的文字与回复里的 message 不随它变。 |
| POST /v1/lang | HMAC | 内核与恢复固件 | 设屏幕语言，存下并立即生效。存进设备，屏幕立即按新语言重建，不重启；回复同 GET。只管设备屏幕（系统界面）；应用的文字与回复里的 message 不随它变。错误：400 `bad_lang`、500 `nvs`。 |
| GET /v1/time | HMAC | 只在内核 | 时间与时区（POSIX TZ + IANA 名）。时钟经 SNTP 校时；时区决定 local、Lua 的 os.date 与屏幕上的时间。 |
| POST /v1/time | HMAC | 只在内核 | 设时区，立即生效。存进设备并立即生效，回复同 GET。主机 stick tz 按本机时区填好两项。错误：400 `bad_tz`、500 `nvs`。 |
| GET /v1/button?since=..&max=.. | HMAC | 只在内核 | BOOT 键事件环（单击 / 双击 / 长按 / 按住，stop 标记急停）。增量取：since 填上次的 next。等配对时的单击、双击归系统，不进事件环。 |
| GET /v1/wifi | HMAC | 内核与恢复固件 | 记住的网络（最多 3 个，最近连上的在前，不含密码）与正连着的。只列名称、上次连上的时间与信道，从不回密码。 |
| POST /v1/wifi | HMAC | 内核与恢复固件 | 设为候选、约 1.5 秒后断开当前网络去连它；连上才记住，连不上回到记住的网络。设备网页「设置」里由人填写后调用；主机工具与 Agent 不经手 Wi-Fi 密码，不调它。网络先当候选放在内存，回复后约 1.5 秒断开当前网络去连它，期间设备离线；连上、拿到 IP 才记住并排第一（满 3 个挤掉最久没用的），密码不对就丢掉，连不上回到记住的网络。风险：可能离线。错误：400 `bad_wifi`。 |
| POST /v1/wifi/forget | HMAC | 内核与恢复固件 | 忘记一个网络；不带 ssid = 全部清掉并进配网（设备离线，要人用手机重新配网）。带 ssid：只忘记这一个（同名候选一起丢掉），正连着的先连着，掉线后不再回来。不带：全部清掉、断开并进配网，设备离线，要人用手机连热点重新配网。风险：可能离线。错误：400 `bad_args`、404 `not_found`、500 `nvs`。 |
| GET /prov/status | 开放 | 只在配网期间 | 配网页轮询：候选网络的结果（只在配网期间）。配网页提交后每秒左右轮询一次，看候选连没连上；也带记住的网络与屏幕语言。错误：404 `not_found`、403 `not_ap`。 |
| GET /prov/scan | 开放 | 只在配网期间 | 附近网络（只在配网期间）。当场扫描一次，扫完才回复。错误：503 `scan_busy`、404 `not_found`、403 `not_ap`。 |
| POST /prov/wifi | 开放 | 只在配网期间 | 配网页提交（表单 ssid、pass；只在配网期间）。规则同 POST /v1/wifi：先当候选，回复后约 1.5 秒去连（热点跟着换信道，手机可能短暂掉线），连上才记住；之后轮询 GET /prov/status 看结果。密码由人在配网页上填。错误：400 `bad_wifi`、404 `not_found`、403 `not_ap`。 |
| POST /prov/forget | 开放 | 只在配网期间 | 配网页忘记一个网络（表单 ssid；只在配网期间）。忘记一个记住的网络（同名候选一起丢掉）；正连着的先连着。错误：400 `bad_args`、404 `not_found`、500 `nvs`、403 `not_ap`。 |
| POST /prov/lang | 开放 | 只在配网期间 | 配网页设屏幕语言（表单 lang=zh\|en；只在配网期间）。同 POST /v1/lang：存进设备，屏幕立即换。配网页打开时没人选过语言（lang_chosen 为 false）就按手机语言设一次，右上角切换时也调。错误：400 `bad_lang`、404 `not_found`、500 `nvs`、403 `not_ap`。 |
| POST /prov/leave | 开放 | 只在配网期间 | 退出配网：放弃候选，关热点、回记住的网络（只在配网期间）。清掉候选。已联网：约 1.5 秒后关热点；没联网：约 1.5 秒后去连记住的网络，连上再关热点（手机会掉线）。请求体忽略（配网页发空表单）。错误：404 `not_found`、403 `not_ap`。 |
| GET /v1/snap | HMAC | 内核与恢复固件 | 截屏：320×172 RGB565 原始像素。屏幕上实际显示的全部层（含状态栏、系统页、样张预览）。宽高看回复头，横屏是 320×172、110080 字节。恢复固件也有。错误：500 `snap_failed`。 |
| GET /v1/ui?layer=.. | HMAC | 只在内核 | 界面对象树（坐标、文字）。LVGL 对象树：类型、屏幕绝对坐标与尺寸、标签文字、进度值、是否隐藏。最多 400 个节点、12 层，超了的带 children_omitted，回复带 truncated。给自动测试与 Agent 找屏幕上的东西。错误：400 `bad_layer`、503 `busy`。 |
| GET /v1/ui/preview | HMAC | 只在内核 | 整屏样张预览的状态。看样张预览是否在显示、还剩几秒。 |
| PUT /v1/ui/preview?seconds=.. | HMAC | 只在内核 | 整屏显示一张 320×172 样张（RGB565）。把一张 320×172 样张盖在屏幕最上层（连状态栏、HID 安全描边一起盖住），seconds 秒后自动撤掉；再推一张就换图、重新计时，期间背光常亮。体是 110080 字节，格式同 GET /v1/snap。只看样张用，不改任何设置。主机：stick preview 样张.png。错误：400 `bad_args`、409 `bad_orientation`、503 `busy`。 |
| DELETE /v1/ui/preview | HMAC | 只在内核 | 撤掉样张预览。立即撤掉样张预览；没在显示也回成功。 |
| GET /v1/display | HMAC | 只在内核 | 屏幕设置：亮度、调暗、关背光、界面风格。设备闲着时先调暗、再关背光（只关背光，设备照常运行）；按 BOOT、系统页与提示条出现、监视页被设置、样张预览都算有动静、会点亮。界面风格是系统界面（主页、监视页、系统页、状态栏、提示条）的样子，styles 列出可选的。存进设备，立即生效；内核与恢复固件都照它点背光，恢复固件的界面风格固定是 b，接口只在内核。 |
| POST /v1/display | HMAC | 只在内核 | 改屏幕设置或界面风格，存下并立即生效。只改带了的字段；回复同 GET。改完算一次有动静，屏幕马上按新亮度点亮。带 style 就换界面风格：不重启，系统界面立即按新风格重建，正在显示的系统页、提示条、监视页跟着换，应用画的界面不动。错误：400 `bad_json`、400 `bad_display`、500 `nvs`。 |
| POST /v1/ota?slot=..&reboot=.. | HMAC | 内核与恢复固件 | 写签名固件镜像（stick deploy 用）。请求体是构建出的 .bin 原样（签名密钥签过，Content-Length 必填）。边收边写进目标分区，收完校验并验签，通过才设为下次引导。slot=kernel 写另一个内核槽，重启后新内核待确认：60 秒内 POST /v1/ota/confirm，否则回滚。slot=rescue 只在内核可用，经另一个内核槽中转，那个槽里的回退版本会被清掉。网页调不了，用 stick deploy / stick deploy rescue。写完重启的下次开机 restart_cause 为 ota。风险：会重启。错误：400 `bad_slot`、409 `pending`、409 `busy`、400 `wrong_project`、400 `bad_image`、400 `wrong_key`、413 `too_large`、500 `no_slot`、500 `ota_begin`、500 `set_boot`、500 `no_memory`、500 `copy_failed`。 |
| POST /v1/ota/confirm | HMAC | 内核与恢复固件 | 确认待确认的内核。新内核开机后 60 秒内调，标记有效、不再回滚；超时或待确认期间崩溃就回滚到上一版本。stick deploy 做完健康检查自动调。错误：409 `not_pending`、500 `confirm`。 |
| POST /v1/ota/rollback | HMAC | 内核与恢复固件 | 切到另一个内核槽并重启。引导另一个内核槽里的版本，回复后约 0.5 秒重启；新内核待确认时调就是立即放弃它。恢复固件里不能用。下次开机 restart_cause 为 rollback。风险：会重启。错误：409 `no_fallback`、500 `set_boot`、409 `busy`、500 `no_memory`。 |
| POST /v1/boot | HMAC | 内核与恢复固件 | 切引导分区并重启。设下次引导的固件，回复后约 0.5 秒重启。在恢复固件里用 kernel 回内核。主机：stick boot rescue\|kernel。下次开机 restart_cause 为 switch。风险：会重启。错误：400 `bad_target`、409 `no_image`、500 `set_boot`、409 `busy`、500 `no_memory`。 |
| GET /v1/crash | HMAC | 内核与恢复固件 | 崩溃转储原文（stick crash --decode 解）。崩溃转储分区的原文（ESP-IDF raw 格式），用 stick crash --decode（按构建号找归档的 ELF）或 esp-coredump --core-format raw 解。摘要（任务、PC、回溯）在 GET /v1/info 的 crash 里。错误：404 `no_crash`。 |
| DELETE /v1/crash | HMAC | 内核与恢复固件 | 清除崩溃转储。擦掉崩溃转储分区；没有转储也回成功。风险：改删数据。错误：500 `erase`。 |
| POST /v1/debug/status | HMAC | 内核与恢复固件 | 注入一条状态，看系统页 / 提示条 / 图标。界面调试：叫出状态对应的系统页、提示条或状态栏图标来看，只给界面看，不改设备实际状态。set 到时还原成注入前的样子（原来置着就恢复原值，已被设备自己改写过就不动；同一时间只留最近注入的一条）；clear 只撤掉自己注入的那条。注入 HID_* 的那几秒里单击 BOOT 会当急停。错误：400 `bad_args`。 |
| POST /v1/debug/net_drop | HMAC | 内核与恢复固件 | 故障注入：断网 N 秒后自动重连（这个网页也会断）。演练用（stick drill wifi）：回复后约 300 毫秒断开 Wi-Fi，seconds 秒内不重连、不进配网，到时自动重连原网络。期间设备连不上。风险：可能离线。错误：400 `bad_args`、409 `not_connected`。 |
| POST /v1/debug/crash | HMAC | 内核与恢复固件 | 故障注入：约 0.5 秒后崩溃重启。演练用（stick drill crash / crash-wdt）：先打一行 E 级日志，回复后约 500 毫秒崩溃重启。照常留崩溃转储（GET /v1/crash）、计入启动保护的连续崩溃次数，黑匣子里看得到崩溃前的日志；下次开机 restart_cause 为 crash_test，黑匣子文件名的开机原因如 panic_crash_test。风险：会重启。错误：400 `bad_args`、409 `busy`。 |
<!-- 生成结束 -->

上表「范围」写「只在内核」的，与 `/v1/hid*`、`/v1/usb`、`/v1/monitor`（第 8 节）、`/v1/apps*`、`/v1/fs*`、`/v1/sd*`、`/v1/eval`（第 9 节）、`/v1/pair`（第 3 节）与设备网页（第 9 节「设备网页」）只在内核；恢复固件对这些路径回 404（这些代码不链接进恢复固件）。

本文的接口表、动作写法与名字表夹在「由 web/spec/openapi.json 生成」的标记之间，由 `uv run --project host python -m stick.apidoc` 从 openapi.json 生成（字段、示例与错误码的全文见官网接口参考 keyling.dev/docs/api/ 或设备网页「接口」页）；标记外的行为规则手写。

### /v1/info

```json
{
  "ok": true, "api": 1,
  "id": "stick-a1b2c3", "mode": "kernel",
  "fw": {"project": "stick_kernel", "version": "0.1.0", "build": "1a2b3c4d5e6f7a8b", "idf": "v6.1.1", "date": "Nov 29 2026 12:00:00"},
  "uptime_ms": 12345,
  "reset_reason": "sw",
  "restart_cause": "ota",
  "heap": {"internal_free": 123456, "internal_min": 100000, "psram_free": 7000000},
  "wifi": {"ssid": "home", "rssi": -60, "ip": "192.168.1.20", "provisioning": false, "known": 2},
  "paired": true,
  "lang": "zh",
  "ota": {
    "running": "kernel_a", "boot": "kernel_a", "state": "valid", "confirm_left_s": null,
    "sign_key": "3f9c…（64 位十六进制）",
    "slots": [
      {"label": "rescue",   "project": "stick_rescue", "version": "0.1.0", "build": "…", "state": "valid"},
      {"label": "kernel_a", "project": "stick_kernel", "version": "0.1.0", "build": "…", "state": "valid"},
      {"label": "kernel_b", "state": "empty"}
    ],
    "last": {"result": "confirmed", "build": "…", "detail": ""}
  },
  "crash": {"present": false}
}
```

- `reset_reason`：poweron、sw、panic、int_wdt、task_wdt、wdt、brownout、deepsleep、other。
- `restart_cause`（2026-12-03，内核与恢复固件都有）：上一次重启是谁发起的。各重启点在重启前调 `net_set_restart_cause`（`stick_net.h`），记进 RTC 不掉电内存（带魔数与校验）；开机时读出并作废 RTC 里那条。这次开机是 `sw` / `panic` / `int_wdt` / `task_wdt` / `wdt` 复位且有记录时给那个词，否则 `null`（上电、欠压后 RTC 内存可能是残留，不信）。记下后 5 秒内没重启就作废（那次重启没成，免得之后真崩溃被认成这个原因）。后记的覆盖先记的；通用重启路径（`net_schedule_restart`、`ota_boot_into`）只在调用方没记过时才记自己的。

  | 词 | 谁 |
  |---|---|
  | `ota` | `POST /v1/ota` 写完重启 |
  | `switch` | 切引导分区：`POST /v1/boot`、开机按 BOOT 进恢复固件等经 `ota_boot_into` 的 |
  | `rollback` | `POST /v1/ota/rollback` |
  | `unconfirmed` | 新内核没在时限内确认，自动回滚 |
  | `crash_loop` | 连续崩溃，启动保护切进恢复固件 |
  | `net` | `POST /v1/reboot` |
  | `console` | 串口 `reboot` / `boot` |
  | `usb` | `POST /v1/usb` 切 USB 模式后重启 |
  | `crash_test` | `POST /v1/debug/crash` 故障注入（开机原因 `panic` / `int_wdt`） |

  重启前发的 `REBOOTING` 事件 detail 写成「原因 目标」，如 `ota kernel_b`、`switch rescue`、`rollback kernel_a`、`unconfirmed rollback`、`net`（目标是分区名；重启页不显示 detail）。黑匣子文件名的开机原因写成 `<reset_reason>_<restart_cause>`（见第 9 节「日志黑匣子」）。
- 槽 `state`：valid、pending、new、invalid、aborted、undefined、empty。
- `ota.last.result`：none、written、confirmed、rolled_back、failed。
- `ota.sign_key`：设备经 Wi-Fi 更新时认的签名公钥摘要 = 正在运行的固件末尾签名块里公钥的 SHA-256（与 `release.json` 的 `key_digest` 同算法）。不烧 eFuse，设备认哪把钥取决于它在跑谁签的固件；读不出签名块时为空串。主机 `stick deploy` 上传前拿它和镜像的签名比，不同就报 `wrong_key`、不上传。2026-12-02 起有，旧固件没有这一项。
- `crash` 有转储时：`{"present":true,"build":"<转储所属构建号>","size":n,"task":"..","pc":"0x..","backtrace":["0x..",..]}`。
- 各段由各组件经 `net_info_add` 填：stick_net 填 id 到 paired，stick_ota 填 ota，stick_log 填 crash；内核另有 stick_apps 的 `apps`、`www`（第 9 节）、stick_hid 的 `hid`。

### /v1/logs

`{"ok":true,"boot":"9f3a1c07","next":1234,"dropped":0,"lines":[{"seq":1200,"ms":45678,"text":"I (45678) wifi: connected"}]}`

- `boot`：开机时生成的随机编号，同一次开机不变；变了说明重启过，序号从 0 重新算。
- `since` 省略 = 最后 200 行；`since` 大于当前最新序号时 `next` = 当前序号、`lines` 为空；`max` 默认 200、上限 500。`next` 是下次的 `since`。`dropped` = since 之后已被覆盖的行数。行尾不带换行和颜色码。
- 每行最多 240 字节（UTF-8）：超长的截在字符边界，末尾加「…」；回复保证是合法 UTF-8。
- 主机端每 300 毫秒轮询就是实时跟踪。

### /v1/ota

- `slot=kernel`（默认）：写另一个内核槽（运行内核时是非运行槽；运行恢复固件时选不是当前有效内核的那个槽，没有有效内核就写 kernel_a）。镜像的 `project_name` 必须是 `stick_kernel`。
- `slot=rescue`：只内核能用。镜像先写进另一个内核槽，校验与验签通过后拷进 factory 分区，再擦掉中转槽的首扇区（第 1 节规则 9；那个槽里的回退内核因此被清掉）；`reboot` 默认 0；`project_name` 必须是 `stick_rescue`。
- 其它 slot 值或在恢复固件里写 rescue：400 `bad_slot`。`/v1/boot` 目标没有可用固件：409 `no_image`。`/v1/ota/rollback` 成功回 `{"ok":true,"target":"kernel_b"}`。
- 头一块收到就核 `project_name`，不对 400 `wrong_project`。正在写 409 `busy`。体太大 413 `too_large`。验签或校验失败 400 `bad_image`；其中镜像签名块有效、但签名公钥与设备认的（`ota.sign_key`）不同时回 400 `wrong_key`（message 带两边摘要的前 8 位十六进制）：这台设备只能经 USB 重刷换钥（`stick usb-flash`，或官网在线安装换回官方固件）。
- 成功：`{"ok":true,"slot":"kernel_b","version":"0.1.0","build":"…","reboot":true}`，`reboot=1`（默认）时回复后重启。

### /v1/snap

200，`application/octet-stream`，头 `X-Width`、`X-Height`、`X-Format: rgb565le`。内容是屏幕上实际显示的全部层（含状态栏、系统页），按行排列。

### 界面语言（2026-12-01）

- 设备屏幕（系统界面）有中文、英文两套文字，都编进固件（内核与恢复固件都有），按 NVS `ui` 命名空间的 `lang`（`"zh"` / `"en"`）选；没设过按中文，`chosen` 为 false。英文只用 ASCII，内置字库子集本来就有，不占字形空间。
- 三处可设：配网页（第 2 节 `POST /prov/lang`，没人选过时按手机语言自动设一次）、`POST /v1/lang`（主机 `stick lang zh|en`、MCP `stick_lang`、设备网页「设置」）。改了立即生效：常驻部件（主页、状态栏、提示条）与当前系统页按新语言重建，不重启。
- 只管系统界面。应用自己的文字、日志、串口命令说明、接口回复里的 `message` 不随它变（错误以 `error` 代码为准）。
- `/v1/info` 带 `"lang"`。代码里系统界面的文字写成 `L("中文", "English")`（`stick_ui.h` 的 `UI_TR`），英文名照 `site/i18n/glossary.md` 的「界面文字」。

### 屏幕设置（2026-12-02）

- 设备闲着时先调暗、再关背光：**只关背光，设备照常运行**（Wi-Fi、HID、应用都在跑）。三项设置存 NVS `ui` 命名空间（`bl`、`dim`、`off`），内核与恢复固件都照它点背光；设的接口 `GET / POST /v1/display` 只在内核。界面风格也在这一组接口里（见下面「界面风格」）。主机 `stick display`、MCP `stick_display`、设备网页「设置 → 屏幕」。
- `brightness` 常亮亮度 10–100（%），出厂 80；`dim_s` 空闲多少秒调暗（调到 20%，常亮亮度更低时取常亮亮度），出厂 60；`off_s` 空闲多少秒关背光，出厂 300。`0` = 不调暗 / 不关；非 0 时 10–86400，两个都不为 0 时 `off_s` 要大于 `dim_s`，否则 400 `bad_display`。`POST` 只改带了的字段，改完算一次有动静（屏幕马上按新亮度点亮）。
- 「有动静」（空闲计时从头算）：按 BOOT；系统页、提示条、HID 安全描边在显示；`monitor.set` / `POST /v1/monitor`；整屏样张预览；改屏幕设置。前台应用改界面、主机调其它接口不算（以后的闲暇模式再细分，见 docs/ui-arch.md 第 2.8 节）。
- 背光变化 400 ms 渐变。代码：`stick_ui/include/ui_display.h`、`src/ui_display.c`，闲暇与目标亮度在 `src/ui_model.c` 算。
- **界面风格**（2026-12-02，docs/ui-arch.md 第 0.1 节）：系统界面（主页、监视页、系统页、状态栏、提示条、安全描边）的样子。`GET /v1/display` 回 `style`（当前风格的 id）与 `styles`（可选的，按登记顺序、默认的在最前，每项 `{"id","name","name_en"}`）；`POST` 带 `style` 就换，不认识的 id 回 400 `bad_display`（message 列出可选值），先校验全部字段、都合规才改。
  - 三种：`b` 柔光（默认、出厂）、`a` 极简、`c` 仪器（站长 12-02 定；样张 `tools/ui_styles.py`、`tools/ui_directions.py`）。12-02 之前的水晶样式只留作令牌默认值，不再给人选。
  - 存 NVS `ui` 命名空间的 `style`；开机按它选，没存过或存的 id 不认识都用 `b`。**恢复固件永远用 `b`**，不读这个设置（风格登记表 `stick_ui/src/ui_theme_reg.c` 与水晶主题都只在内核链接）。
  - 换风格**不重启**：设备持 LVGL 锁把整套系统界面按新风格拆掉重建（`ui_rebuild(UI_REBUILD_THEME)`，docs/ui-arch.md 第 2.4 节）——背景、状态栏、提示条、安全描边、主页，正在显示的系统页立即重建（不放入场动画），监视页拆掉、下次要显示时按新风格再建，样张预览撤掉。**应用画的界面（应用区）不动**。2 秒拿不到 LVGL 锁时已存、下次开机生效，回复里的 `style` 是眼下实际在用的（同 `/v1/lang`）。
  - 显示名（中英）只在接口里（`stick_apps/apps_display.c`），不上设备屏幕，不进系统界面的内置字库。

## 5. 状态总线

见 `components/stick_status/include/stick_status.h` 与 `status_map.def`。

- 组件只报状态，不直接画界面、不直接点灯。
- `status_map.def` 每行 `STATUS(id, kind, view, prio, led, icon, text, text_en)`：
  - kind：STATE（持续，set / clear）或 EVENT（一次性）
  - view：NONE、BAR（状态栏图标）、TOAST（提示条）、PAGE（系统页，占应用区）
  - prio：0–9，同类视图里高的优先
  - led：灯珠信号（NONE、RESCUE、PROVISION、BUSY、FAULT、IDENTIFY、HID）；stick_ui 把信号映射成颜色与闪法
  - icon：图标名（stick_ui 映射到 LVGL 符号）
  - text / text_en：屏幕上的短标题，中文 / 英文（只用 ASCII），按界面语言取（第 4 节「界面语言」）；对外 JSON 不带标题
- `value`：进度百分比或倒计时秒数，不用填 -1。`detail` 最长 63 字节。
- `PROVISIONING` 的 detail 是 `"<ssid>\t<password>"`；`WIFI_UP` 的 detail 是 IP；`REBOOTING`（事件）的 detail 是「重启原因 目标分区」，如 `ota kernel_b`、`switch rescue`、`net`（第 4 节 `/v1/info` 的 `restart_cause`）。
- 2026-12-03 新加的状态：

  | id | kind / view / prio | 图标 | 中文 / 英文 | detail | 谁置、谁清 |
  |---|---|---|---|---|---|
  | `HID_APP_PAUSED` | STATE / BAR / 6 | KEYBOARD | 应用按键已暂停 / App keys paused | 应用编号 | 急停（BOOT 或主机 disarm）暂停了开着的应用来源时 stick_lua 跟着 stick_hid 的暂停标记置上；人按 BOOT 恢复（第 2 节「BOOT 键」）、应用停止、出错或重启时清掉。出现在 `GET /v1/status` 的 `active` 与状态栏 |
  | `USB_XINPUT`（12-09） | STATE / BAR / 1 | GAMEPAD | XInput 模式 / XInput mode | — | USB 模式 xinput 时 stick_hid 开机置上，整次开机不清。系统页状态栏画手柄图标；主页的「手柄」标识读它（ui_model 的 `hid.gamepad`）。标题只用已有的字（不给 24、32 号子集添字） |
- 事件的 detail 是机器代码（急停原因 `boot` `host` `lease` `idle` `usb`、崩溃原因 `panic` `int_wdt` `task_wdt` `wdt`、更新失败码、分区名 `kernel_a` `kernel_b` `rescue`），接口与日志原样用；提示条与「接收更新」页经 `ui_detail_text`（stick_ui.c 一张表，中英两列）按界面语言显示，如「HID 已急停：主机」/ "Emergency stop · Host"、「更新已写入：内核 B」；表里没有的代码原样显示。组件加新代码时顺手补这张表（两列都写）并重跑字体子集。

## 6. 串口控制台（USB 串口 / JTAG）

行命令，一行一条，回复以 `OK` 或 `ERR <原因>` 开头：

| 命令 | 回复 |
|---|---|
| `info` | `OK {"id":..,"mode":..,"version":..,"build":..,"ip":..,"paired":..}`（一行 JSON） |
| `key <64位十六进制>` | `OK key` |
| `boot rescue\|kernel` | `OK boot` 后重启 |
| `reboot` | `OK reboot` 后重启 |
| `wifi-forget` | `OK wifi-forget` |
| `help` | 命令列表 |

另有 `snap`（截屏，base64）、`panic`（制造一次崩溃，测试用）。内核在 USB 模式 hid（默认）下这个口消失，只有恢复固件和 USB 模式 serial 的内核有它。

## 7. 主机工具

`uv run --project host stick <命令>`，`--json` 输出给 Agent。见 `host/README.md`。

## 8. USB HID（内核，M2）

组件 `components/stick_hid`，头文件 `stick_hid.h`。

### USB 模式

- NVS `hid` 命名空间 `usb`：`hid`（默认）、`serial` 或 `xinput`。只在启动时读；`POST /v1/usb` 改了回复后重启生效，重启前关机钩子松开一切（xinput 里手柄回中）。
- `hid`：内核装 TinyUSB，作为复合 HID 设备（单接口、报告 ID：1 键盘〔6 键 + 修饰键，带 LED 输出报告〕、2 鼠标〔5 键、相对 X/Y、竖滚轮、横滚轮〕、3 多媒体键〔Consumer，16 位用途码〕、4 绝对指针〔X/Y 0–32767，按键位恒为 0〕）。USB 串口 / JTAG 随之消失。
- `serial`：不装 TinyUSB，保留 USB 串口控制台（调试内核用）；HID 接口照常应答，`mounted` 恒为 false。
- `xinput`（2026-12-09）：整个设备只当一个 XInput 手柄（与 Xbox 360 有线手柄兼容），没有键盘鼠标；见下「XInput 模式」。
- 描述符：VID `0x303A`（乐鑫），PID `0x82F0`，厂商 `Keyling`，产品 `Keyling HID`，序列号 = 设备编号。电脑端按 VID/PID 认设备。
- 恢复固件永远不装 TinyUSB，USB 串口始终在：要用 USB 串口（配对、首刷）先 `stick boot rescue`。

### XInput 模式（2026-12-09）

站长 12-09 定：手柄要被 Windows 当 Xbox 手柄认（XInput），不和键盘鼠标同时存在，走一次 USB 模式切换（方案 A：用 Xbox 360 有线手柄的 VID/PID）。

- 切换（站长 12-09 定）：入口只有设备网页「设置 → USB 模式」、`stick usb xinput|hid`、MCP `stick_usb`，都调 `POST /v1/usb`，回复后约 0.5 秒重启；设备上不加实体切换（BOOT 手势已排满，切模式会改变电脑看到的设备，不该一按就切）。都经 Wi-Fi，模式里没有键盘鼠标也不影响切换；Wi-Fi 换了照样按住 BOOT 5 秒配网。存 NVS，断电、OTA、进恢复再回来都保持，直到有人切回。恢复固件不受影响（始终 USB 串口）。
- 切换时 HID 正在用（网络来源已解锁，或队列里还有没发完的动作，`hid_busy`）回 409 `busy`、什么也不改：免得一个程序在发，另一个把模式切走。先上锁（`stick hid-lock`）或等发完。
- 宏播放器：手柄模式下只显示、只能运行手柄宏（顶层 `"kind":"gamepad"`），键盘鼠标模式下只有键盘宏；两种模式各记各的当前宏（docs/web.md 第 7 节）。让它在不对的模式下跑另一种宏回 `error` 事件，说先切模式。
- 描述符：VID `0x045E` PID `0x028E`、bcdDevice `0x0114`、设备类 0xFF/0xFF/0xFF；一个厂商类接口 0xFF / 子类 0x5D / 协议 0x01，接口后跟 17 字节厂商描述符（类型 0x21）与两个中断端点：IN `0x81`（32 字节，1 毫秒）、OUT `0x01`（32 字节，8 毫秒）。字符串：厂商 `Keyling`、产品 `Keyling XInput`、序列号 = 设备编号。Windows 用自带的 Xbox 360 手柄驱动，设备管理器里显示 Xbox 360 Controller for Windows（名字来自驱动）。对外文档写「XInput（与 Xbox 360 手柄兼容）」，不拿 Xbox 当产品名。
- 类驱动：`components/stick_hid/hid_xinput.c`，TinyUSB 自定义类驱动（`usbd_app_driver_get_cb`）；hid 模式的描述符里没有它认的接口，不影响 HID。控制请求一律 STALL。
- 输入报告 20 字节：`00 14`、按键字（u16 小端，位见下）、LT、RT（0–255）、LX、LY、RX、RY（i16 小端，向右、向上为正）、6 字节 0。
- 按键位（名字不分大小写，主机 `hidtl.PAD_BUTTONS`、接口 `PadButton`）：0 `dpad_up`、1 `dpad_down`、2 `dpad_left`、3 `dpad_right`、4 `start`、5 `back`、6 `ls`、7 `rs`、8 `lb`、9 `rb`、10 `guide`、12 `a`、13 `b`、14 `x`、15 `y`（11 不用）。
- 电脑发来的（OUT 端点）：震动 `00 08 00 <左大马达> <右小马达> …`、玩家灯 `01 03 <动画号>`；`GET /v1/hid` 的 `pad.rumble`、`pad.led` 原样给出（6–9 是 1–4 号手柄常亮）。
- 只经时间线发（JSON 动作 `POST /v1/hid` 已冻结，xinput 里只许 `wait`）：记录 `pad_down` `pad_up` `pad_trigger` `pad_stick_x` `pad_stick`（op 11–15，跳到并保持）与片段 `pad_seg` + `pad_data`（op 16–17，过渡、振荡；见下「时间线」），`release_all` 让手柄回中。手柄记录在 hid 模式、键盘鼠标记录在 xinput 模式都回 409 `wrong_usb_mode`（message 写第几条），整批不入队；Lua `hid.*` 报 `wrong_usb_mode`，卡上播放停在 `why` `wrong_usb_mode`。
- 安全规则不变：先解锁（共用租约照旧）、按 BOOT 急停、租约到期、主机空等 30 秒、USB 断开、正常重启前，手柄都回中（键全松、扳机归零、摇杆回 0）；输出时琥珀描边照常。按着手柄键或推着摇杆空等也算「按着键空等」。
- 电脑端卡键：手柄重新枚举后电脑当新手柄、从回中开始，不需要 RTC 里的补按记录（xinput 模式开机时作废它）。
- **手柄引擎（2026-12-09，设计与决定见 docs/pad-actions.md）**：手柄记录只改引擎的状态、不各自发帧，也不受时间线 4 毫秒帧间隔限制。引擎（`components/stick_hid/hid_pad.c`，纯逻辑、全整数）有 19 条通道（15 个按钮、2 个扳机、2 个摇杆），每条一个当前片段：`hold` 跳到并保持、`ramp` 从当前值过渡（匀速 / 慢起慢停）、`osc` 振荡（正弦查表；按钮是方波）；同一条通道后开始的接管先前的。输出任务在 xinput 模式下每次电脑取走上一份报告（或有片段在变化时每毫秒）按当前时刻求值，和上一份不同就交出新的一份：同一时刻（`dt` 为 0）的一串记录全部执行完才求值，所以进同一份报告；两份报告之间按下又松开的按钮，后一次变化推迟一拍，不丢。hid 模式的输出循环没有改。实测（12-09，本机 Win10，`stick pad-engine`）：同一份报告 100 / 100；不丢边 20 / 20；5 秒慢速过渡 4958 份报告（约 992 Hz）、单调、最大间隔 3.1 ms；转圈时上报 977.5 Hz（中位 1.0 ms、p95 1.09 ms）；替换不回中（圈停在当时的位置；`keep` 时接着转）。改后 hid 模式体检 8 / 8（时间线节奏误差中位 0.9 / p95 2.3 ms，与改前相同）、`stick hid-check` 12 / 12。
- 替换（12-09）：`POST /v1/hid/timeline?replace=1` 原子地扔掉网络来源排着还没执行的项（不松开；正在执行的项只有还在等它的时刻才中止）、把网络来源正在变化的片段停在当前值，这一批从现在开始；`replace=keep` 只扔排着的。扔掉的记进 `last_drop`（`why` `replace`）。键盘鼠标时间线同样能用。固件另有 `hid_clear(src)`（同样的事，给以后的 Lua `hid.clear()`）。
- 延迟基线（12-09，`stick pad-latency --count 100`，同一台电脑发命令并紧读 XInput）：发出 → 电脑读到 中位 14.3 ms（0.86 帧）、p95 43.7 ms、p99 171 ms（Wi-Fi 尖峰）、最小 6.2 ms；发出 → 设备回复 中位 41.1 ms、p95 62.4 ms——动作已经生效约 27 ms 之后回复才到，回复这一段待查（不影响动作生效，影响分批续传与替换的往返）。
- 「正在忙」（`hid_busy`：切 USB 模式的保护、Lua `hid.busy()`）包括有片段在变化；输出提示（`HID_ACTIVE`）在片段变化期间保持。安全规则不变：片段在跑不算网络来源的新动作，按着键 / 推着摇杆 30 秒没有新的入队与续期照样回中。
- 查状态：`GET /v1/hid` 多一项 `pad`（xinput 里是对象：`buttons` 名字列表、`lt` `rt` `lx` `ly` `rx` `ry`（最近交给电脑的那份报告）、`segs` 正在变化的通道 `[{"ch","curve","left_ms"}]`（`left_ms` 为 `null` = 一直做到被接管）、`rumble`、`led`；其余模式 `null`）。等动作做完：`done_seq` 之外还要等 `segs` 里没有会自己结束的片段（记录执行完只说明片段开始了）。
- 主机：`stick pad press|down|up <键>`、`stick pad trigger <lt|rt> <值>`、`stick pad stick <left|right> <x> <y>`（值可写 −1.0–1.0 或原始值，`--hold 毫秒` 按住后回中）、`stick pad circle <left|right> <圈数> <毫秒> [半径]`、`stick pad mash <键> <每秒几次> <毫秒>`、`stick pad neutral`、`stick pad state`；`stick pad-send '<动作 JSON>' [--replace [keep]] [--fps 30|60|120] [--deadzone xinput]``[--dry] [--hold-max 秒]`（手柄动作全集：btn / btn_down / btn_up / mash / trigger / stick / flick / motion / circle / wave / path / neutral / wait / together，写法见 docs/web.md 第 7 节「手柄宏」的表与 docs/pad-actions.md 第 3–5 节；带 `"until"` 的动作由主机在后台续期保持，`--hold-max` 到时上锁）；`stick pad-engine`（引擎验收；`late` = 那一批来得晚、接着读才看到的轮数，不算不通过）、`stick pad-latency`（延迟）；`stick pad-check`（Windows：XInputGetState 回读，逐个核对 14 个键、两个扳机、两个摇杆与回中；`guide` XInput 不报，跳过）。
- 轮询率（12-09，站长要求同 XInputTest 那样能报告）：`stick pad-rate`（MCP `stick_pad_rate`，Windows）。测法照 chrizonix/XInputTest（GPL-3.0，只借方法不拷代码）：紧读 `XInputGetState`（约 24 万次/秒），包号变了算一份新报告，报更新率 Hz、间隔平均 / 最小 / 中位 / p95 / p99 / 最大、抖动（标准差）、卡顿（比中位数长 3 倍的间隔），短于 0.5 毫秒的间隔不计。手柄只有状态变了才出新报告，所以三种模式：
  - `usb`（默认）：设备轮询探针 `POST /v1/hid/pad_probe {"ms":..}`（只在 xinput、要先解锁，网络来源入队一项）：每当 IN 端点空出来（电脑取走了上一份）就发一份左摇杆 X 不同的报告，结束回中；不忙等，IN 发完由 hid_xinput.c 叫醒输出任务。设备端发了几份在 `GET /v1/hid` 的 `pad.probe`。量的是 USB 轮询率。
  - `timeline`：时间线每 `--interval` 毫秒（下限 4）推一次摇杆，量经时间线控制时游戏看到的更新率（引擎上线后手柄记录不再受 4 毫秒帧间隔限制，连续变化改用片段，见上「手柄引擎」）。
  - `passive`：只读不驱动（人摇手柄；也能量别的 XInput 手柄，`--slot`）。
  - 实测（12-09，本机 Win10）：USB 996 Hz（中位 1.0 ms，抖动 0.09 ms，5 秒 3 次卡顿最长 4 ms；设备端 997 Hz）；时间线 8 ms → 125.0 Hz；时间线 4 ms → 先测得 **201 Hz（不是 250）**，中位 5 ms：输出任务的等待靠 1 kHz 节拍、向上取整晚 0–1 ms，帧间隔下限又按上一帧的实际（发完）时刻算，贴着下限时每帧累积约 1 ms，键盘鼠标时间线同样（体检的 timing 项没贴着下限，看不出）。12-09 修（下一条「时序」）后：4 ms → **250.0 Hz**（平均 4.0 ms、中位 3.999、p95 4.05、抖动 0.15 ms、无卡顿），5 ms → 200.0 Hz，8 ms → 125.0 Hz。
- 设备管理器（xinput 时）：两条都是正常的——`Xbox 360 Controller for Windows`（XnaComposite，`USB\VID_045E&PID_028E\<设备编号>`）与 Windows 自带驱动给 DirectInput 建的 HID 子设备（`USB\VID_045E&PID_028E&IG_00\…`）。切回 hid 后两条都消失、不留残。
- 屏幕（12-09 站长选样张 `out/ui/xinput/` 方案 B，真机截屏 `device_sheet.png`）：主页 B 右上角一枚「手柄」胶囊（与网络胶囊同款淡底细边，冰蓝手柄图标）；A 右上在线点左边灰色图标 +「手柄」；C 标签行「TIME」后面主色等宽「PAD」。监视页：B 圆章画手柄图标、最近按键一行写「手柄模式」；A 名字行右边写「手柄模式」；C 底行「> PAD」。系统页状态栏有手柄图标（状态 `USB_XINPUT`）。手柄图标 `UI_IC_GAMEPAD`（tools/gen_icons.py，画法在 tools/ui_mockup.py 的 icon("gamepad")）；「手柄」两字只进 20 号子集。
- 手柄动作的三处实现（12-09）：主机 `host/stick/hidtl.py`（`from_pad_actions`，参考实现；`PadEngine` 是引擎的参考实现）、设备宏播放器 `apps/macro/pad.lua`、网页 `web/src/core/pad.js`（校验、估时、预览）。展开对 `web/test/pad_vectors.json` 逐字节相同，引擎求值对 `web/test/pad_eval_vectors.json` 逐点相同（样例由 `tools/gen_pad_vectors.py` 生成）；正弦表 `tools/gen_pad_tables.py` 一处生成三份（C、Python、JS）。Lua 多一个 `hid.clear()`：清掉本应用还没执行的记录、冻结在变的片段（宏播放器停下时用）。
- 还没做：监视页画出手柄的实时状态（按键、扳机、摇杆）；卡上播放（`hid.play_file`）按块读文件，片段的一组记录可能被拆开，暂不支持片段记录。

### 定位与闸门

固件只做准时执行与可靠性底线。进固件的标准，满足一条即可：物理上只能在设备做（HID 报告、BOOT、屏幕）；主机做不准（毫秒级出帧）；主机崩溃或断网时也必须成立（停下、松开）；必须是设备自己的记录。其余（拟人、重试、定位、感知、技能、续期的判断）在上层（软件层，本仓库 `sdk/`，代号 esp-stick-sdk）。使用场景是家用本地 Wi-Fi，暂不考虑主机被攻破（2026-11-30 定）。

- 网络来源：解锁是租约。`POST /v1/hid/arm` 开始或续期 1–600 秒（默认 60，剩余改为新值），期间状态 `HID_ARMED`；没解锁 403 `hid_locked`。租约到期：清掉队列里网络来源的项、松开全部（同 RELEASE_ALL）、上锁，`stopped` 记 `{"why":"lease"}`，发 `HID_STOPPED`（detail `lease`）；应用来源不受影响。主机跑长序列时自己续期（`ops.hid_play` 会续），主机崩溃、断网、进程被杀，最多一个租约周期后设备停下并松手。租约不认持有者：同一台电脑上几个程序共用设备时，由主机侧的共用租约（协议 2，docs/hid-share.md）协调——本机登记谁在借用、各按着什么，只延长不缩短，还有别人在用就只松开自己的键、不上锁；设备不改。
- 按着键空等（2026-12-02）：网络来源按着键（应用来源关着）、队列空了，30 秒没有新的入队、续期或执行完的项，就当主机没了，按租约到期处理（`why` 记 `idle`，detail `idle`），不必等满整个租约（最长 600 秒）。要长时间按住一个键，期间照常续期或发动作。
- 发帧失败：端点 100 ms 不就绪或发送失败（USB 还连着）时，本地按住状态已经改了而电脑端没跟上；输出任务空下来就重发当前按住状态（全量报告），隔 50 ms 重试到发出去或断开，不会留下电脑端一直按着的键。
- 应用来源（Lua `hid.*`）：清单 `perms` 里有 `"hid"` 的应用启动时开、停止时关，不需要 arm。关闭时（应用停止、出错、被替换）清掉队列里应用来源的项并松开全部。
- 正在发送时状态 `HID_ACTIVE`（屏幕琥珀描边、灯珠琥珀常亮）；队列空 300 毫秒后清除。
- 急停：解锁、输出期间，或电脑端还按着键时（应用 `hid.down` 后在等，2026-12-02）按下 BOOT → 清队列、松开所有键与鼠标键、上锁、关应用来源，发 `HID_STOPPED`（detail `boot`）。之后网络来源要重新 arm；应用来源暂停（`app_paused`，状态 `HID_APP_PAUSED`），人长按 BOOT 约 1 秒恢复（单击、双击也能恢复，但手势同时交给应用：宏播放器单击会运行当前宏，见第 2 节「BOOT 键」），或重启应用。`POST /v1/hid/disarm` 也走急停（detail `host`），但不算故障。HTTP 处理从不等待队列（没有 `wait`），所以网络急停任何时候都立即生效（约 20 毫秒；实测长序列中途 22 ms）；主机等执行完：睡到规划结束时刻，再查 `GET /v1/hid` 的 `done_seq`，并看下面的执行 / 丢弃计数判断有没有被丢。按下 BOOT 急停的那一按，按住多久都不进配网。
- 执行与丢弃计数（2026-12-03）：`done_seq` 的语义不变（seq 不大于它的批次都已执行完**或已丢弃**），所以光看它分不出这批是发出去了还是被清掉了。`GET /v1/hid` 另给：
  - `executed`：开机以来全部来源实际执行完的项数（text 按字符计，wait 也算一项）；旧字段 `sent` 同值，留着兼容。
  - `dropped`：开机以来丢弃的项数 = 清队列时队列里的项 + 被中止的当前项 + 没被清却执行失败（帧没发出去）的项。每项要么算 `executed`、要么算 `dropped`，只算一次。
  - `last_drop`：最近一次丢了至少 1 项的清队列 `{"why","seq_from","seq_to","items"}`，没有为 `null`（0 项的清队列不记，免得正常收尾盖掉有内容的那次；执行失败只进 `dropped`，不改它）。`why`：`lease` 租约到期、`idle` 按着键空等太久（按租约到期处理）、`disarm` 主机急停、`stop` BOOT 急停等、`lock` 正常收尾上锁、`cancel` 取消（如卡上停播）、`app_off` 应用来源关闭、`usb` USB 断开或挂起、`reboot` 重启前（重启后归零，一般看不到）。按来源清时，`seq_from`–`seq_to` 区间里另一来源的批次不受影响。
  - 主机判断一批 `seq` 的结局：`done_seq ≥ seq` 之后，`last_drop` 为 null 或 `seq` 不在它的区间里、`dropped` 也没比发之前大，就是执行完；否则看 `last_drop.why`。按来源分的执行计数 `hid_exec_count(src)` 只给固件内部用（卡上播放算 `done`）。
- 限速：JSON 动作每帧报告间隔不小于 8 毫秒，时间线记录不小于 4 毫秒；打字每个字符 按下一帧 + 松开一帧。队列 4096 项（PSRAM；`text` 按字符计，时间线按记录计），装不下整批时 429 `queue_full`；一次 `POST /v1/hid` 最多 512 个动作。
- 内存：HID 请求体与 cJSON 节点都在 PSRAM（内核开机时 `cJSON_InitHooks` 改为优先 PSRAM），一批再大也不占内部内存。
- 电脑没枚举（没插、挂起、serial 模式）：503 `not_mounted`。

### 电脑端卡键（2026-12-01）

设备重启（含崩溃、看门狗）、拔插、挂起时，电脑端按着的键收不到松开会一直按着：Windows 把重新枚举的设备当新设备，补发全零报告也松不开（实测 `GetAsyncKeyState` 一直是按下）。所以：

- 输出任务每发一帧，把电脑端的按住状态（最近一帧键盘报告、鼠标键、多媒体键）记进 RTC 不掉电内存（带校验，上电时是乱的就当没有）。
- 重新枚举或从挂起恢复后（约 300 ms 等键盘驱动接上），记录不空就把这些键补按一下再松开，记一行 W 日志「电脑端还按着…补按再松开」。电脑看来等于多按了一会儿再松开（按着的键本来就会自动重复）。
- 正常重启（`esp_restart`：`/v1/reboot`、OTA、切分区）先走关机钩子：清队列、等输出任务发全零报告（最多 100 ms），记录随之清空，重启后不补发。
- 实测：按住 F19 时 `stick reboot` 重启前就松开；panic / int_wdt 崩溃后约 2.7 / 3.4 秒（距注入）补发松开。

### 接口

<!-- 由 web/spec/openapi.json 生成，勿手改（ops /v1/hid /v1/hid/arm /v1/hid/disarm /v1/hid/lock /v1/hid/timeline /v1/hid/pad_probe /v1/usb） -->
| 方法 路径 | 鉴权 | 范围 | 说明 |
|---|---|---|---|
| GET /v1/hid | HMAC | 只在内核 | HID 状态：解锁剩余、队列、按着的键、灯（Num / Caps / Scroll）。随时可查，不改任何状态。等一批执行完：睡到规划结束时刻，再查 done_seq 不小于这批的 seq。done_seq 把丢弃的也算处理完：要断定执行完，再看 last_drop（seq_from ≤ seq ≤ seq_to 说明这批有项被丢，why 写原因）或 dropped 比发之前大了没有。 |
| POST /v1/hid | HMAC | 只在内核 | 发键盘鼠标动作（按键会打进电脑前台窗口）。一批动作排进队列后立即回复，不等执行完。帧与帧之间至少 8 毫秒：tap、click、media 各两帧（按下、松开），text 每个字符两帧。整批先全部校验，有一个不对就 400 bad_action、一个都不发。要先 POST /v1/hid/arm 解锁。这个写法已冻结，不再加动作：新功能只加在时间线（POST /v1/hid/timeline），主机工具用 stick.hidtl.from_actions 把动作转成时间线。风险：会按键。错误：400 `bad_action`、400 `bad_args`、403 `hid_locked`、409 `wrong_usb_mode`、503 `not_mounted`、429 `queue_full`。 |
| POST /v1/hid/arm | HMAC | 只在内核 | 解锁 HID 输出（租约；到期自动上锁、松开所有键），再调就是续期。网络来源（主机、网页、Agent）的输出要先解锁。租约 seconds 秒（1–600，省略 60）；再调就是续期，剩余时间改为新值。到期自动上锁：清掉网络来源排着的项、松开所有键，GET /v1/hid 的 stopped 记 lease。长序列由主机自己按时续期；主机崩溃或断网，最多一个租约后设备停下并松手。风险：会按键。错误：400 `bad_seconds`。 |
| POST /v1/hid/disarm | HMAC | 只在内核 | 急停并上锁。急停：清空队列（网络与应用来源）、松开所有键与鼠标键、上锁，并暂停应用来源（人长按 BOOT 约 1 秒恢复（单击也能恢复，但这一下同时交给应用，宏播放器会运行当前宏），或重启应用）。stopped 记 host，丢掉的项记进 GET /v1/hid 的 last_drop（why disarm）。立即生效（不等队列，实测约 20 毫秒）。空闲时调用屏幕不弹停止面板，但照样暂停应用来源；用完 HID 的正常收尾用 POST /v1/hid/lock（不暂停应用来源）。回复的 app_paused 说明应用来源是否被暂停。 |
| POST /v1/hid/lock | HMAC | 只在内核 | 正常收尾上锁（不急停）。主机用完 HID 后的正常收尾，同租约到期：清掉队列里网络来源的项、松开所有键与鼠标键、上锁。不急停：stopped 不变、不发 HID_STOPPED、屏幕不弹停止面板，也不碰应用来源（宏播放器照常响应 BOOT）。没解锁时也回成功。要立即停下用 POST /v1/hid/disarm。主机：stick.ops.hid_lock（软件层 SDK 执行完自动调）。 |
| POST /v1/hid/timeline?tag=..&replace=.. | HMAC | 只在内核 | 时间线（6 字节记录，按理想时刻准时执行）。唯一的执行格式，新功能只加在这里。上层决定每一帧何时发、发什么，设备按理想时刻逐帧准时执行：本条在上一条的理想时刻加 dt 执行，离上一帧不少于 4 毫秒；落后理想时刻超过 20 毫秒就从当前时刻重新排，不连发补课。一批 1–4096 条，整批读进来逐条校验，全部合法才入队。按下的键要自己松开（或最后加 release_all）。签名照常，X-Stick-Sha256 是二进制体的哈希。主机：stick.hidtl.encode / from_actions，stick hid-play。USB 模式 xinput 里只收手柄记录（pad_*）与 nop、release_all（手柄回中），hid 里不收手柄记录（409 wrong_usb_mode）。手柄记录（pad_*）只改设备上手柄引擎的状态、不各自发帧，也不受 4 毫秒帧间隔限制：引擎在电脑每次来取报告时按当前时刻求值，有变化就交出一份（约每毫秒一次），同一时刻（dt 为 0）的几条进同一份报告；pad_seg + pad_data 让一条通道做一段过渡或振荡。replace=1 是替换：原子地扔掉网络来源排着还没执行的项（不松开）、把正在变化的手柄片段停在当前值，这一批从现在开始；replace=keep 只扔排着的，正在变化的片段接着跑。风险：会按键。错误：400 `bad_action`、400 `bad_args`、413 `too_large`、403 `hid_locked`、409 `wrong_usb_mode`、503 `not_mounted`、429 `queue_full`。 |
| POST /v1/hid/pad_probe | HMAC | 只在内核 | 手柄轮询探针：电脑每取走一份报告就换一个值，量 USB 轮询率（只在 xinput）。只在 USB 模式 xinput，要先解锁。入队一项，执行时 ms 毫秒内每当 IN 端点空出来（电脑取走了上一份）就发一份左摇杆 X 不同的手柄报告，结束手柄回中。主机同时紧读 XInputGetState、按包号变化记新报告的间隔，就是 USB 轮询率（端点 1 毫秒，名义 1000 Hz）。设备端发了几份、用了多久在 GET /v1/hid 的 pad.probe。急停、租约到期照常中止。主机：stick pad-rate（默认 usb 模式）。风险：会按键。错误：400 `bad_args`、409 `wrong_usb_mode`、403 `hid_locked`、503 `not_mounted`、429 `queue_full`。 |
| POST /v1/usb | HMAC | 只在内核 | USB 模式 hid / serial / xinput，回复后重启（serial 没有键盘鼠标，xinput 只有手柄）。USB 模式存进设备，回复后约 0.5 秒重启生效。hid（默认）：键盘、鼠标、多媒体键、绝对指针，USB 串口消失；serial：没有 HID，保留 USB 串口控制台，调试用；xinput：整个设备当一个 XInput 手柄（VID 045E PID 028E，与 Xbox 360 有线手柄兼容，Windows 自带驱动），没有键盘鼠标，手柄只经时间线的 pad_* 记录发。恢复固件总是串口。下次开机 restart_cause 为 usb。HID 正在用（已解锁或还有没发完的动作）时不切，回 409 busy。风险：会重启。错误：400 `bad_mode`、409 `busy`、500 `nvs`。 |
<!-- 生成结束 -->

`/v1/info` 加 `"hid":{"usb":"hid","mounted":true,"armed":false}`。

- 批次标签 `tag`：1–32 字节，只许 `[A-Za-z0-9_.:-]`，不对回 400 `bad_args`；只用于对照（轨迹、`batch`），不参与执行。

### 动作（JSON）

每个动作是一个对象，只认下面一种写法：

<!-- 由 web/spec/openapi.json 生成，勿手改（actions） -->
| 写法 | 示例 | 说明 |
|---|---|---|
| 点按 | `{"tap":"A","mods":["alt"]}` | 按下再松开（两帧）。带 mods 时修饰键随按下一起生效：组合键写 {"tap":"A","mods":["alt"]}。可带 `mods`。 |
| 按住键 | `{"down":"LSHIFT"}` | 按下不松开，之后用 up 松开。同时按住的普通键最多 6 个，超了那个忽略。可带 `mods`。 |
| 松开键 | `{"up":"LSHIFT"}` | 松开一个键；"all" 松开全部键。 |
| 打字 | `{"text":"Hello, Keyling!\n"}` | 按美式布局逐字打出：每个字符按下、松开各一帧，要 Shift 的自动带上。占队列的项数按字符计。长度 1–256。 |
| 移动鼠标 | `{"move":[120,-40]}` | 相对移动 [dx, dy]，向右、向下为正。每项 -2000–2000。 |
| 点击 | `{"click":"left"}` | 按下再松开。 |
| 按住鼠标键 | `{"press":"left"}` | 按下不松开（拖动用），之后用 release 松开。 |
| 松开鼠标键 | `{"release":"left"}` | 松开按住的鼠标键。 |
| 竖向滚轮 | `{"wheel":-3}` | 正数向上滚，负数向下滚。范围 -127–127。 |
| 横向滚轮 | `{"hwheel":2}` | 正数向右滚，负数向左滚。范围 -127–127。 |
| 多媒体键 | `{"media":"volume_up"}` | 单击一次多媒体键（按下再松开）。 |
| 停顿 | `{"wait":500}` | 停顿若干毫秒再执行下一个动作（不发帧）。范围 0–5000。 |
<!-- 生成结束 -->

认不出的写法、键名或超范围：400 `bad_action`，`message` 写明第几个动作哪里不对，整批不入队。

宏 JSON（`web/spec/macro.schema.json`，见 docs/web.md 第 7 节）的步骤沿用这套写法：不带宏扩展（`repeat`、随机 `wait`、`moveto`、`click` 的 `n`、`label`、超出上面范围的 `wait` / `text`）的步骤就是一个合法动作。改这里的写法或名字表要同步宏格式。

<!-- 由 web/spec/openapi.json 生成，勿手改（names） -->
- 标准 87 键（`KeyName87`，不分大小写）：`A` `B` `C` `D` `E` `F` `G` `H` `I` `J` `K` `L` `M` `N` `O` `P` `Q` `R` `S` `T` `U` `V` `W` `X` `Y` `Z` `1` `2` `3` `4` `5` `6` `7` `8` `9` `0` `ENTER` `ESC` `BACKSPACE` `TAB` `SPACE` `MINUS` `EQUAL` `LBRACKET` `RBRACKET` `BACKSLASH` `SEMICOLON` `QUOTE` `GRAVE` `COMMA` `PERIOD` `SLASH` `CAPSLOCK` `F1` `F2` `F3` `F4` `F5` `F6` `F7` `F8` `F9` `F10` `F11` `F12` `PRINTSCREEN` `SCROLLLOCK` `PAUSE` `INSERT` `HOME` `PGUP` `DELETE` `END` `PGDN` `RIGHT` `LEFT` `DOWN` `UP` `MENU` `LCTRL` `LSHIFT` `LALT` `LGUI` `RCTRL` `RSHIFT` `RALT` `RGUI`
- 扩展键（`KeyNameExtended`，不分大小写）：`NUMLOCK` `F13` `F14` `F15` `F16` `F17` `F18` `F19` `F20` `F21` `F22` `F23` `F24`
- 修饰名（`ModName`，不分大小写）：`ctrl` `shift` `alt` `gui` `rctrl` `rshift` `ralt` `rgui`
- 鼠标键（`MouseButton`，不分大小写）：`left` `right` `middle` `back` `forward`
- 多媒体键（`MediaName`，不分大小写）：`volume_up` `volume_down` `mute` `play_pause` `next` `prev` `stop` `brightness_up` `brightness_down`
<!-- 生成结束 -->
- 标准 87 键（2026-11-30 起主机与 SDK 的默认）：上面的 `KeyName87`（全表去掉扩展键 `F13`–`F24`、`NUMLOCK`），与常见无小键盘键盘一致（`hidtl.KEYS_87`）。设备照旧认全表；主机发之前先按 87 键查，不在里面报 `bad_action`、整批不发：`stick hid-send` / `ops.hid_send` / MCP `stick_hid_send`（动作），`stick hid-play` / `ops.hid_play` / MCP `stick_hid_play`（时间线：查 key_down / key_up 的用途码，`hidtl.keys87_error`；12-02 起），`hidtl.from_actions` 也默认 `keyset="87"`。`--extended` / `extended=True` / `keyset="full"` 放开；SDK 计划用 `"keyset": "full"` 放开。F13–F24 只给自检与演练（见下「自动测试的约定」），体检与演练的代码都显式放开。卡上时间线（`stick sd play`）由设备读文件，主机不查。

### 时间线（2026-11-30）

上层软件决定每一帧何时发、发什么，设备按时间线逐帧准时执行，自己不做任何建模或随机。时间线是一串 6 字节记录，小端：

| 偏移 | 类型 | 字段 |
|---|---|---|
| 0 | u16 | `dt`：距上一项执行完多少毫秒再执行本条，0–5000 |
| 2 | u8 | `op` |
| 3 | u8 | `a` |
| 4 | i8 | `b` |
| 5 | i8 | `c` |

| op | 名 | 参数（没用到的字段必须为 0） | 发的帧 |
|---|---|---|---|
| 0 | NOP | — | 不发，只占时间 |
| 1 | KEY_DOWN | `a` 键盘用途码（键名表里的码，含修饰键 0xE0–0xE7）；`b` 修饰位（按 u8 读） | 键盘 1 帧 |
| 2 | KEY_UP | `a` 用途码；0 = 全部松开 | 键盘 1 帧 |
| 3 | MOVE | `b` dx、`c` dy（±127） | 鼠标 1 帧 |
| 4 | BTN_DOWN | `a` 鼠标键位（1–0x1F） | 鼠标 1 帧 |
| 5 | BTN_UP | `a` 鼠标键位 | 鼠标 1 帧 |
| 6 | WHEEL | `b` 竖向、`c` 横向（±127） | 鼠标 1 帧 |
| 7 | RELEASE_ALL | — | 松开所有键、鼠标键与多媒体键：键盘、鼠标、Consumer 各 1 帧（帧间 4 ms，占 8 ms） |
| 8 | CONSUMER | `a` 低 8 位、`b`（按 u8 读）高 8 位，合成 Consumer 用途码 0–0x3FF；0 = 松开 | Consumer 1 帧（按住直到下一条 CONSUMER） |
| 9 | ABS_X | `a` 低 8 位、`b`（按 u8 读）高 8 位，绝对 X 0–32767 | 不发，记下 X 等下一条 MOVETO |
| 10 | MOVETO | 同上编码的绝对 Y 0–32767 | 绝对指针 1 帧（X 取上一条 ABS_X） |
| 11 | PAD_DOWN | `a` 手柄键位 0–15（11 不用）；只在 xinput | 不发（手柄记录都只改引擎的状态，报告由引擎出） |
| 12 | PAD_UP | `a` 手柄键位；只在 xinput | 不发 |
| 13 | PAD_TRIGGER | `a` 0 左 / 1 右，`b`（按 u8 读）0–255；只在 xinput | 不发 |
| 14 | PAD_STICK_X | `a` 0 左 / 1 右，`b`（按 u8 读）低 8 位、`c` 高 8 位，X −32768–32767（向右为正）；只在 xinput | 不发，记下 X 等下一条同摇杆的 PAD_STICK |
| 15 | PAD_STICK | 同上编码的 Y（向上为正）；只在 xinput | 不发；摇杆跳到 (X, Y) 并保持（X 取上一条同摇杆的 PAD_STICK_X，没有就不变） |
| 16 | PAD_SEG | `a` 通道（0–15 按钮位、16 `lt`、17 `rt`、18 `left`、19 `right`），`b` 曲线（0 `hold`、1 `ramp`、2 `osc`）+ 16 × 标志（1 慢起慢停，只 ramp；2 出报告前按 XInput 死区映射，只摇杆），`c`（按 u8 读）后面跟几条 PAD_DATA；只在 xinput | 不发；片段在本条的理想时刻生效 |
| 17 | PAD_DATA | 只能紧跟在 PAD_SEG 后面：`a` 低 8 位、`b`（按 u8 读）高 8 位合成 16 位参数 P，`c`（按 u8 读）8 位参数 Q；`dt` 必须为 0 | 不发；输出任务取出 PAD_SEG 时一并取走 |

- USB 模式 xinput 里 RELEASE_ALL 让引擎回中、清掉所有片段（不单独发帧）；主机 `hidtl.schedule_ms` 照 3 帧估，多估 8 毫秒。分批下发不会把 PAD_STICK_X 与随后的 PAD_STICK、PAD_SEG 与它的 PAD_DATA 拆在两批（`ops.batch_len`，同 ABS_X / MOVETO）。
- 片段的数据（PAD_DATA 依次给出，P 16 位、Q 8 位；摇杆值是有符号原始值）：`hold` = 值（摇杆 x）、摇杆 y（按钮、扳机 1 条，摇杆 2 条）；`ramp` = 目标（摇杆 x）、摇杆 y、时长毫秒 1–65535（3 条）；`osc` = 周期毫秒（Q 占空 / 256，0 = 一半）、时长毫秒（65535 = 一直做到被接管）、x 中心（Q 倍频，有符号）、x 幅度（Q 255 − 渐变起）、x 相位 1/65536 周（Q 255 − 渐变止）、y 中心（Q 倍频）、y 幅度、y 相位（按钮 2 条、扳机 5 条、摇杆 8 条）。整批校验时成组核对（`hid_timeline_scan`，主机 `hidtl.scan`）：条数不对、数据越界、PAD_DATA 前面没有 PAD_SEG、一组被拆在批次末尾，都是 400 `bad_action`。求值算式见 `hid_pad.c`，主机参考实现 `hidtl.PadEngine` 逐点相同；正弦表 `tools/gen_pad_tables.py` 生成（`--check` 核对两边一致）。

- 时序：每一项（JSON 动作或时间线记录）都有一个「上一项执行完」的时刻 `t0`（发完帧或 NOP 等完）。本条在 `t0 + dt` 执行，同时离上一帧不少于帧间隔下限（时间线 4 毫秒）。JSON 动作的 `dt` 为 0。时间线按理想时刻排程：`t0` 取上一条的理想时刻而非实际完成时刻，每条 0–1 毫秒的节拍取整误差不累积；落后理想时刻超过 20 毫秒（含空闲后的第一条）就从当前时刻重新排程，不连发补课。
  - 精度（12-09 起）：输出任务等到点由 esp_timer 单次定时器叫醒（微秒级，剩 60 微秒以内原地忙等），不再靠 1 kHz 节拍超时（向上取整晚 0–1 ms，贴着下限时每帧累积）；帧的时刻记发出那一刻、不含发送耗时。理想时刻之间保证 ≥ 4 毫秒，实际相邻两帧只要求 ≥ 3.7 毫秒（`TL_GAP_SLACK_US` 300 微秒容差，唤醒晚几十微秒不往后累积）。实测手柄时间线 4 ms 一帧 250.0 Hz、抖动 0.15 ms（`stick pad-rate --mode timeline`）。电脑端每 1 毫秒轮询一次 USB，所以电脑看到的单帧时刻仍有 0–1 ms 的量化：体检 timing 项（Raw Input 量键盘）误差中位从 0.4 变成约 0.8 ms、p95 约 2.5 ms（阈值 2 / 5 ms 内）——以前帧跟着节拍走，与 USB 轮询的相位稳定，现在按微秒准时发，相位随帧变（待再看要不要对齐 USB 帧）。
- 一批 1–4096 条，体长必须是 6 的倍数；先整批读进 PSRAM、核完体哈希、逐条校验，全部合法才入队（不合法 400 `bad_action`，`message` 写「第 N 条记录：原因」，整批不入队）。
- 闸门、急停、`hid_locked`、`not_mounted`、`queue_full`、`seq` / `done_seq` 与 JSON 动作相同。急停在每帧之前检查。
- 按住状态与 JSON 动作共用：时间线里按下的键要自己松开（或最后加 RELEASE_ALL；`stick hid-release` 单发一条）；同时按住的普通键最多 6 个，超了那条忽略并记警告。
- 主机端格式与键码表：`host/stick/hidtl.py`；Lua：`hid.play(s)`（`s` 用 `string.pack("<I2BBbb", dt, op, a, b, c)` 拼）。

### 自动测试的约定

自动测试只发 `F13`–`F24` 与净位移为零的鼠标动作（如 `move [40,0]` 再 `move [-40,0]`），不发字符、不点鼠标键。主机 `stick hid-check` 在 Windows 上用 Raw Input 只收 VID `303A` / PID `82F0` 的设备的输入，逐个核对。

### 绝对指针（2026-11-30 小样实测后并入）

- 报告 ID 4 是独立的鼠标集合，Windows 认成第二个「HID-compliant mouse」，按绝对坐标处理，不受鼠标加速影响。
- **只映射到主显示器**：0–32767 均匀铺满主屏（像素 = 坐标 × (宽 − 1) / 32767），副屏到不了。副屏上的目标由上层先移到主屏边缘再用相对移动逼近，或把目标屏设为主显示器。
- 精度：1920×1080 主屏上每像素约 17（横）/ 30（纵）个设备单位，可到单个像素；同一坐标重复 10 次落在同一像素。
- Windows 忽略 X、Y 都为 0 的绝对报告：固件把 (0,0) 改发 (0,1)，仍落在像素 (0,0)。
- 按键只走相对鼠标报告（报告 2），绝对报告的按键位恒为 0，免得两个集合各记一份按键状态而卡键；「相对报告按下 + 绝对报告移动」能正常拖动（Paint 实测）。
- 主机：`hidtl.moveto(x, y, dt)` 生成 ABS_X + MOVETO 两条记录。

### 监视页（2026-11-30，12-01 换水晶样式）

设备是「可编程键盘」：屏幕在用 HID 时当状态监视器（横屏 320×148 应用区上方一层，样张在设备上看过）。

- **左边**：电脑正在收到的输入，跟着最近的动作在键盘 / 鼠标两种视图间切换（每 50 ms 刷新，只记已经发出去的帧）。
  - 键盘：水晶键帽显示最后按的键（按下变冰蓝、下沉，松开 150 ms 回弹），Ctrl / Shift / Alt / Win 胶囊在按住或刚点按时点亮（左右合并），下方是最近按键（还没按过键时键帽上一个暗键盘；下方的「等待按键」占位只在实时控制时有，应用或主机设了状态时留空，2026-12-03；单字符连写，F13、^S 这类前后空格，放不下就丢最旧的）。
  - 鼠标：机身左、右键与滚轮点亮；缩略图里绝对指针画位置与最近轨迹（只映射主屏），相对移动画从中心指向移动方向的箭头；下方一行说明（拖动中、左键、滚轮 上、绝对定位、移动）。
- **右边**：水晶胶囊（mode）+ 来源（source）、大字状态（title，省略按 state：就绪 / 运行中 / 完成 / 已停止 / 出错）、line1、进度管（progress，省略不画）与 line2（不给就留空）。胶囊按状态着色：就绪灰、运行绿、停止 / 出错红、实时控制琥珀；运行中标题前有呼吸的绿点（标题白字），出错标题红字，实时控制标题琥珀字。监视页显示时状态栏左边换成 name（空则设备编号）。
- **state**：`ready` 就绪、`running` 运行中、`done` 完成、`stopped` 已停止、`error` 出错；别的值 400 `bad_args`（「state 只能是 ready running done stopped error」，Lua `monitor.set` 同样抛错）。`done`（2026-12-03）表示任务做完：用成功色（令牌 `ok`）画「完成 / Done」，不是红色停止面板——B 柔光用就绪的排法、播放圆换成绿色对勾圆；A、C 顶行状态字「完成」/ `DONE` 用成功色。
- **谁来设右边**：Lua 应用 `monitor.set{..}`（docs/lua.md 5.11）或主机 `POST /v1/monitor`；谁后设谁覆盖，被覆盖的不会恢复。
  - 主机设的带 `ttl_s`：1–3600，省略 60，超范围 400 `bad_args`；每次 POST 整体替换并重新计时，要显示更久就在到期前再 POST。`GET /v1/monitor` 的 `ttl_s` 是剩余秒数（向上取整）。
  - 应用设的不过期（`ttl_s` 为 null），应用停止时清掉；主机覆盖了应用设的之后 `owner` 变成 `host`，应用停止不清它。
  - `{"clear":true}` 不管谁设的都清；Lua `monitor.clear()` 只清应用自己设的。
  - 都没设时，网络来源解锁或有网络批次在执行就自动显示「实时控制」：徽章 MCP、来源 = 批次标签、批次 done/count 与进度、租约剩余秒数（分批续传的空档沿用上一批，不闪）。
- **什么时候显示**：有状态，或网络来源解锁 / 有网络批次在执行，或停止面板在显示；条件消失后再留 3 秒（给分批续传不闪）。例外（2026-12-03）：状态被 clear 或到期时不留这 3 秒，屏幕立即收起，`GET /v1/monitor` 的 `visible` 紧接着就是 false；网络来源解锁着时清掉后照样显示实时控制，`visible` 为 true。只有应用来源在输出而应用没设状态时不显示（应用自己的界面不被盖住）。
- **停止面板**：急停（HID_STOPPED）时如果停下前确实在干活（在输出、队列不空或有按住的键），红色水晶面板滑入盖住整页 4 秒：「已停止」+「BOOT 急停 / 主机急停 / 租约到期 / USB 断开 · 键已松开」+「队列已清空」。空闲时的 disarm 是正常收尾，不弹。应用把 state 设成 stopped / error 时一直显示停止面板，下面两行用它的 line1 / line2（如「停在第 12 轮 3/7 保存」「再单击从第 1 步开始」），30 秒内的急停原因也写上。监视页显示时「HID 已急停」提示条不再弹。

<!-- 由 web/spec/openapi.json 生成，勿手改（ops /v1/monitor） -->
| 方法 路径 | 鉴权 | 范围 | 说明 |
|---|---|---|---|
| GET /v1/monitor | HMAC | 只在内核 | 监视页状态（名字、模式、第几步、进度）。监视页是否在显示、显示的状态由谁设的、还剩几秒。 |
| POST /v1/monitor | HMAC | 只在内核 | 设监视页状态（整体替换）。设监视页显示的状态（整体替换，字段都可省）。主机设的带 ttl_s（1–3600，省略 60），到期自动清；每次 POST 整体替换并重新计时，要显示更久就在到期前再 POST。与应用的 monitor.set 谁后设谁覆盖（被覆盖的不会恢复）。{"clear":true} 不管谁设的都清掉。清掉或到期后屏幕立即收起（网络来源解锁着时回到实时控制）。只改屏幕，不发任何输入。错误：400 `bad_args`、400 `bad_json`。 |
<!-- 生成结束 -->

主机：`stick monitor`（查看）、`stick monitor '<JSON>' --ttl 60`、`stick monitor --clear`；`ops.monitor_get / monitor_set / monitor_clear`；MCP `stick_monitor`。只改屏幕，不发任何输入。

### 推后

物理确认、审计环、固件硬禁键。

## 9. 应用层（内核，M3）

组件：`components/stick_lua`（Lua 运行时与绑定，`stick_lua.h`）、`components/stick_apps`（存储区、应用管理、接口、字库、校时，`stick_apps.h`）。Lua API 的完整说明写在 `docs/lua.md`，给写应用的 Agent 看。

### 存储区

- littlefs 分区 `storage` 挂在 `/fs`。目录：`/fs/apps/<id>/`（应用文件）、`/fs/data/<id>/`（应用自己的数据）、`/fs/fonts/`（完整字库）。
- 完整字库：`/fs/fonts/cjk.ttf`（TrueType 轮廓，Noto Sans SC 字重 500 切子集：GB2312 一二级汉字 + ASCII + 常用全角标点，约 2 MB）。开机后台任务整个读进 PSRAM（一直保留），用 LVGL tiny_ttf 按 20、24、32、48 各建一个字体，经 `ui_font_register` 挂到同号内置子集后面；文件不在就只用子集。生成：`uv run --with fonttools python tools/gen_appfont.py`，推送：`stick fonts push`（顺手删掉旧的 `cjk14.bin`、`cjk20.bin`），重启生效。
- 校时：SNTP（`ntp.aliyun.com`、`pool.ntp.org`）。没校准前 `sys.time()` 返回 nil。
- 时区：POSIX TZ 串存 NVS（命名空间 `apps`，键 `tz`、`zone`），开机生效，改了立即生效；没设过用 `CST-8`（`Asia/Shanghai`）。主机按本机时区设（`stick tz`；`stick deploy` 确认后发现不一致自动同步），设备不认 IANA 名，`zone` 只用于显示。

### 应用

- 应用 = `/fs/apps/<id>/` 目录：`manifest.json` + 入口 Lua 文件 + 别的文件。
- `id`：`[a-z0-9_-]{1,24}`；`_` 开头留给主机临时用（`_try`），不能设自启动。
- 清单：`{"id":"clock","name":"时钟","version":"0.1.0","main":"main.lua","perms":["hid"]}`。`id` 必须等于目录名；`main` 省略为 `main.lua`；`perms` 目前只有 `hid`。
- 同一时间只跑一个应用，它独占应用区（320×148）；没有应用时显示主页。
- 自启动：NVS `apps` 命名空间 `auto` 记应用编号，开机 3 秒后（开机提示结束后）启动。自启动应用连续 3 次在启动后 10 秒内出错，就取消自启动并发 `APP_ERROR`。

### 运行时规则

- 一个 Lua 任务（core 1，优先级 4：和 LVGL 任务同级、按节拍轮流，低于 HID 输出任务；12-09 由 3 提上来，原因见 `docs/pad-actions.md` 第 13 节），应用的回调全在这个任务里串行执行：顶层、定时器、按键、消息、`on_stop`。
- 沙盒：只开 `base`（去掉 `dofile` `loadfile` `load` 的二进制块、`collectgarbage` 只留 `count`）、`string`、`table`、`math`、`utf8`、`coroutine`；没有 `io` `os` `debug` `package`。`require(name)` 只从应用自己目录读 `<name>.lua`。
- 超时：每次进入 Lua（顶层或一次回调）限 200 毫秒，顶层限 1000 毫秒；超时抛 `timeout` 错误。
- 内存：每个应用上限 2 MB（PSRAM），超了抛 `not enough memory`。
- 回调里出错：记日志（`E (..) app:<id>: <错误与 traceback>`），发 `APP_ERROR`（detail 应用编号），应用进入 error 态：定时器全停、界面保留，等主机或按键重启；这期间发给它的消息回 409 `app_error`（带报错原文）。
- 日志：`print` 与 `log.*` 写进系统日志，标签 `app:<id>`，`/v1/logs` 可见。

### Lua API（摘要，细节见 docs/lua.md）

```
sys.id() sys.version() sys.build() sys.uptime_ms() sys.time()  -- time：Unix 秒或 nil
sys.date(fmt)                       -- strftime 本地时间；没校时返回 nil
sys.heap()                          -- {internal=, psram=, app=, app_max=}
sys.lang()                          -- 系统界面语言 "zh" / "en"（第 4 节「界面语言」）
log.i(...) log.w(...) log.e(...)    -- print 等同 log.i

timer.after(ms, fn) -> t            -- 一次性
timer.every(ms, fn) -> t            -- 周期，ms ≥ 10
t:cancel()

button.on(fn(ev, stop))             -- ev："down" "up" "click" "double" "long"；stop = 这一按是急停；按住 5 秒归系统；配对弹出时的单击 / 双击归系统

app.id() app.on_message(fn(data))   -- 主机 POST /v1/apps/msg 发来的 JSON 已转成 Lua 值；
                                    -- 没注册时主机发消息回 409 no_handler，应用出错停着回 409 app_error（不再回成功而丢掉）
app.emit(data)                      -- 发给主机：GET /v1/apps/events
app.on_stop(fn)                     -- 停止前调用，限 200 ms
app.data_dir()                      -- "/fs/data/<id>"

kv.get(key) kv.set(key, val) kv.del(key)   -- 每个应用一份，存 /fs/data/<id>/kv.json；值：字符串 数字 布尔 表（转 JSON）
fs.read(name) fs.write(name, s) fs.list() fs.remove(name)  -- 只在 /fs/data/<id>/ 里，name 不带 /，≤ 64 KB

json.encode(v) json.decode(s)

hid.tap(key, mods?) hid.down(key, mods?) hid.up(key?)   -- 要清单 perms 里有 "hid"
hid.text(s) hid.move(dx, dy) hid.click(btn?) hid.press(btn) hid.release(btn)
hid.wheel(n) hid.media(name) hid.ready()                -- ready：已枚举且应用来源开着
hid.paused()                                            -- 应用来源被急停暂停着（没有 hid 权限恒 false）
hid.wait(ms) hid.play(s) hid.busy()                     -- play：第 8 节时间线（string.pack("<I2BBbb", ...) 拼）
hid.play_file(name) hid.play_status() hid.play_stop()   -- 卡上的时间线文件（本节「卡上的时间线与应用素材」）
sd.read/size/list/write/append/remove/ready             -- 应用在卡上的目录 /sd/stick/data/<id>/
-- 动作入队即返回；被拒抛错（locked / not_mounted / queue_full / bad_action）

ui.root()                           -- 应用区根对象（320×148）
ui.clear()                          -- 删掉应用区全部子对象
ui.box(parent, props)  ui.label(parent, props)  ui.bar(parent, props)
ui.arc(parent, props)  ui.line(parent, props)   ui.qr(parent, props)
ui.image(parent, props)             -- src："name.bin"（应用目录里的 LVGL 9 二进制图）
obj:set(props) obj:get(name) obj:delete() obj:children()
obj:anim(name, to, ms, ease?)       -- 数值属性动画：x y w h opa value；ease："linear" "out" "in_out"
```

属性（`props`，没写的不动）：

| 属性 | 适用 | 说明 |
|---|---|---|
| `x` `y` `w` `h` | 全部 | 像素；`w`/`h` 可写 `"content"`、`"100%"` 这类百分比 |
| `align` | 全部 | `top_left` `top_mid` `top_right` `left_mid` `center` `right_mid` `bottom_left` `bottom_mid` `bottom_right`；配合 `x` `y` 作偏移 |
| `hidden` | 全部 | 布尔 |
| `bg` `bg_opa` | 全部 | 颜色 `0xRRGGBB`；不透明度 0–255 |
| `border` `border_color` `radius` `pad` | 全部 | 像素 / 颜色 |
| `opa` | 全部 | 整体不透明度 0–255 |
| `text` `color` `font` `text_align` | label | `font`：20、24、32、48（默认 24）；`text_align`：`left` `center` `right`；`long`：`wrap` `dot` `scroll` `clip` |
| `value` `min` `max` `color` | bar arc | `color` 是指示条颜色 |
| `start_angle` `end_angle` `width` | arc | 角度；线宽 |
| `points` `color` `width` | line | `{{x,y},{x,y},...}` |
| `text` `size` `color` `bg` | qr | 二维码内容；边长像素 |
| `src` | image | 见上 |

- 对象删了还用，抛 `deleted object`。参数类型不对抛错并指明属性名。
- 绑定内部持 `display_lock`；应用别在一次回调里画太多（超时 200 毫秒）。

### 接口

<!-- 由 web/spec/openapi.json 生成，勿手改（ops apps fs GET /v1/time POST /v1/time GET /v1/ui） -->
| 方法 路径 | 鉴权 | 范围 | 说明 |
|---|---|---|---|
| GET /v1/time | HMAC | 只在内核 | 时间与时区（POSIX TZ + IANA 名）。时钟经 SNTP 校时；时区决定 local、Lua 的 os.date 与屏幕上的时间。 |
| POST /v1/time | HMAC | 只在内核 | 设时区，立即生效。存进设备并立即生效，回复同 GET。主机 stick tz 按本机时区填好两项。错误：400 `bad_tz`、500 `nvs`。 |
| GET /v1/apps | HMAC | 只在内核 | 应用列表、在跑的、自启动、内存。列出存储区 /apps 下的应用（清单坏的也列出，带 error），加上运行时状态。不改任何状态。错误：503 `no_storage`。 |
| POST /v1/apps/start | HMAC | 只在内核 | 启动应用（宏播放器是 macro）。先停掉在跑的应用，再读清单、跑入口文件顶层（限 1000 毫秒），跑完才回复。顶层出错也回 HTTP 200，但 ok 为 false、error 为 app_error，应用停在 error 态。清单带 hid 权限的打开应用来源。错误：503 `no_storage`、400 `bad_json`、400 `bad_id`、404 `no_app`、400 `bad_manifest`、500 `start_failed`、503 `lua_busy`。 |
| POST /v1/apps/stop | HMAC | 只在内核 | 停当前应用，回主页。停掉在跑的应用（先调 app.on_stop，限 200 毫秒），关闭应用来源，回主页。没有应用在跑也回成功。不用带请求体。错误：400 `bad_json`、503 `lua_busy`。 |
| POST /v1/apps/auto | HMAC | 只在内核 | 设 / 取消开机自启动（id 为 null 取消）。开机 3 秒后自动启动这个应用；id 为 null 取消。连续 3 次在启动后 10 秒内出错会自动取消。错误：503 `no_storage`、400 `bad_json`、400 `bad_id`、404 `no_app`、400 `bad_manifest`、500 `nvs`。 |
| POST /v1/apps/delete | HMAC | 只在内核 | 删应用目录（不删它的数据目录）。删掉 /apps/<id> 整个目录：在跑就先停，是自启动的就取消。数据目录 /data/<id> 不删。风险：改删数据。错误：503 `no_storage`、400 `bad_json`、400 `bad_id`、404 `no_app`、500 `io_error`、503 `lua_busy`。 |
| POST /v1/apps/msg | HMAC | 只在内核 | 发消息给在跑的应用；宏播放器：select / run / stop / reload / plan。把 data 转成 Lua 值交给在跑应用的 app.on_message，排进队列就回复，不等处理完；应用的回应看 GET /v1/apps/events。送不到时不入队、直接报错：应用出错停着 409 app_error，应用没注册 app.on_message 409 no_handler。宏播放器（应用 macro）认 AppsMacroCommand，命令不对时发 error 事件，接口照样回成功。风险：会按键。错误：400 `bad_json`、409 `no_app_running`、409 `app_error`、409 `no_handler`、500 `msg_failed`。 |
| GET /v1/apps/events?since=..&max=.. | HMAC | 只在内核 | 应用发的事件（app.emit）。app.emit 的事件环，留最近 64 条，重启清空。增量读：since 传上次回复的 next。since 省略为 0，即从环里最早的一条起。 |
| POST /v1/eval | HMAC | 只在内核 | 在应用的 Lua 状态里跑一段代码（能调 hid，小心）。先把 code 当表达式试（前面加 return），不行再当语句。在正在跑的应用的 Lua 状态里执行，能读写它的变量、调 hid；没有应用就用临时状态（只有 sys log json 与标准库）。出错、超时也回 HTTP 200，ok 为 false。请求体最多 64 KB。风险：会按键。错误：400 `bad_json`、500 `eval_failed`、503 `lua_busy`。 |
| GET /v1/fs/list?path=.. | HMAC | 只在内核 | 列存储区的目录（最多 256 项）。列出一层的文件与子目录，附存储区总量与已用量。错误：400 `bad_path`、404 `not_found`、400 `not_dir`、503 `no_storage`、500 `io_error`。 |
| GET /v1/fs?path=.. | HMAC | 只在内核 | 读存储区的文件（整个文件）。回复是文件原样的字节。主机：stick fs get。错误：400 `bad_path`、404 `not_found`、400 `is_dir`、503 `no_storage`、500 `io_error`。 |
| PUT /v1/fs?path=.. | HMAC | 只在内核 | 写存储区的文件（≤ 2 MB，覆盖同名文件）。请求体是文件的全部内容。自动建上级目录；先写临时文件 path~ 再改名，失败不留半个文件。主机：stick fs put、stick push、stick www push。风险：改删数据。错误：400 `bad_path`、409 `is_dir`、409 `bad_parent`、413 `too_large`、507 `no_space`、503 `no_storage`、500 `io_error`。 |
| DELETE /v1/fs?path=..&recursive=.. | HMAC | 只在内核 | 删存储区的文件或目录（recursive=1 连里面一起删）。目录要是空的，recursive=1 连里面的东西一起删。不能删根；/apps、/data、/fonts 删掉后自动重建为空目录。风险：改删数据。错误：400 `bad_path`、404 `not_found`、409 `not_empty`、503 `no_storage`、500 `io_error`。 |
| GET /v1/ui?layer=.. | HMAC | 只在内核 | 界面对象树（坐标、文字）。LVGL 对象树：类型、屏幕绝对坐标与尺寸、标签文字、进度值、是否隐藏。最多 400 个节点、12 层，超了的带 children_omitted，回复带 truncated。给自动测试与 Agent 找屏幕上的东西。错误：400 `bad_layer`、503 `busy`。 |
<!-- 生成结束 -->

- `path` 一律相对存储区根（以 `/` 开头），不许 `..`、`//`、反斜杠，最长 96 字节：400 `bad_path`。
- `/v1/info` 加 `"apps":{"running":"clock","state":"running","auto":"clock","fs_used":n,"fs_total":n,"fonts":[20,24,32,48],"time_synced":true}`；`fonts` 是已挂上完整字库的字号。

### 设备网页（2026-12-01）

设备自己的网页（设计见 docs/web.md），文件在存储区 `/fs/www/`，由 `stick www push` 经 `PUT /v1/fs` 逐个写 `/www/...`、最后写 `manifest.json`。stick_apps 实现（`apps_www.c`，经 `net_static_set` 接 stick_net 的 404 处理，不占路由名额、不受注册顺序影响）。只在内核。

- 范围：没有路由接的 `GET`，路径不是 `/v1`、`/v1/*`、`/prov/*`，且不在配网期间；不在配网期间的 `GET /` 也算。开放，不要 HMAC。配网期间 `/` 是配网页，其它 404。
- 路径：去掉查询串，`/` 与以 `/` 结尾的 → `index.html`；只许 `[A-Za-z0-9._-/]`、段不以 `.` 开头、≤ 80 字节，否则 404 `not_found`。
- 文件：先找 `/fs/www/<路径>.gz`，找到带 `Content-Encoding: gzip` 原样发；没有再找不压缩的 `/fs/www/<路径>`（如 `manifest.json`）原样发；都没有 404 `not_found`。分块读发（4 KB，PSRAM），不整个读进内存。
- 类型按扩展名：html、js、css、json、txt、md 带 `charset=utf-8`；svg、whl、png、ico；其它 `application/octet-stream`。
- 缓存：文件名（去掉 `.gz`）里有「`-` + 8 位 `[A-Z0-9]` + `.扩展名`」（esbuild 的 `[name]-[hash]`，如 `main-35C3UZVT.js`、`c-6774CQ5I.js`）的发 `Cache-Control: public, max-age=31536000, immutable`；其它（`index.html`、`llms.txt`、`manifest.json` 等）`no-cache`。
- `ETag`：`"<清单里该文件 sha256 的前 16 位>"`；`.gz` 的字节数和清单的 `gz` 不符（正在推送）就不发。`If-None-Match` 含它回 304（不带正文）。
- 清单 `/fs/www/manifest.json`（≤ 64 KB）：`{"version":"..","api":1,"built":"..","files":{"index.html":{"sha256":"..","size":n,"gz":n}}}`。开机后第一次用到时读一次，之后经 HTTP 写删存储区（`PUT` / `DELETE /v1/fs`、删应用）时作废、下次用到重读；只留每个文件 16 字节（PSRAM）。
- 首页 `index.html(.gz)` 不在（或存储区没挂上）：回固件内置的兜底页（设备名、IP、固件版本与构建号、「网页工具未安装：`stick www push`」），`no-cache`。
- `/v1/info` 加 `"www":{"version":"..","api":1}`，没有清单为 `null`（恢复固件没有这个字段）。
- httpd 对没有路由的请求会记一行「URI not found」警告：内核把 `httpd_uri` 的日志级别压到 ERROR（405 的警告随之不记，回复照样带错误码）。

### TF 卡（2026-11-30）

组件 `components/stick_sd`（`stick_sd.h`）：SDMMC 4 线，FAT 挂在 `/sd`（`BOARD_SD_ROOT`），长文件名 UTF-8。卡只是扩展：没卡时其它功能照常。绝不自动格式化；挂不上就报原因。

- 只动自己的目录（2026-12-02）：写（PUT）与删（DELETE）默认只许 `/stick/` 下（FAT 不分大小写，`/STICK/` 同一个目录；`/stick` 本身不算里面），别处回 403 `outside_stick`；确实要动卡上原有的东西带 `outside=1`（`stick sd put|rm --outside`、MCP `outside=true`；主机工具先在本机拦一次）。读与列不受限。设备自己写的（黑匣子 `/stick/logs/`、应用 `/stick/data/<id>/`）不经这个接口，不受影响。
- 热插拔：板子没有插卡检测脚。已挂上时，每个 `/v1/sd*` 请求与 `/v1/info` 先向卡要一次状态（CMD13，不经文件系统缓存；只靠读写出错发现不了拔卡，FatFs 缓存着根目录等扇区），卡不应答就卸载、按没卡处理。没挂上时，每个 `/v1/sd*` 请求先试着挂一次（两次尝试至少隔 2 秒，没到时间直接回 503）；读写出真的 I/O 错（EIO 等）时卸载，下一个请求重挂；只读、文件太多、内存不够这类错误不卸载（各回 409 `read_only`、503 `sd_busy`、500 `no_memory`，2026-12-02）。开机探测照旧在日志里记卡的信息。
- 互斥：`sd_acquire()` 拿锁并确保已挂载，`sd_release()` 放锁；以后 Lua 等别的使用者也走这对函数。
- 分块：设备的 HTTP 服务是单任务，一个请求传太久会挡住别的请求（续期、急停）。所以读写都分块，每个请求的数据 ≤ 1 MB（`SD_CHUNK_MAX`），主机默认 256 KB 一块。

<!-- 由 web/spec/openapi.json 生成，勿手改（ops sd） -->
| 方法 路径 | 鉴权 | 范围 | 说明 |
|---|---|---|---|
| GET /v1/sd/list?path=.. | HMAC | 只在内核 | 列 TF 卡上的目录（最多 256 项）。列出一层的文件与子目录，附卡的总量与已用量。上传中断留下的临时文件 x~ 也会列出。每项带修改时间 mtime（UTC 秒，没校时写的为 null）。错误：400 `bad_path`、404 `not_found`、400 `not_dir`、503 `no_card`、500 `io_error`、503 `sd_busy`。 |
| GET /v1/sd?path=..&offset=..&length=.. | HMAC | 只在内核 | 分块读 TF 卡上的文件（每次 ≤ 1 MB）。回复是 [offset, offset+length) 原样的字节，头 X-Size 是文件总大小。主机每块 256 KB，读到 X-Size 为止；中断后从已有的字节数接着读（stick sd get 自动续传）。读到一半出错时设备只能断开连接，少收了就重读这一块。错误：400 `bad_path`、400 `bad_args`、416 `bad_offset`、404 `not_found`、400 `is_dir`、503 `no_card`、500 `io_error`、503 `sd_busy`。 |
| PUT /v1/sd?path=..&offset=..&final=..&outside=.. | HMAC | 只在内核 | 分块写 TF 卡上的文件（每块 ≤ 1 MB，可续传）。每块写进临时文件 path~ 的 offset 处：offset=0 新建，之后 offset 要等于已写的字节数；final=1 写完把 path~ 改名为 path（覆盖同名文件）。offset 与 final 都省略 = 小文件一次传完。自动建上级目录。这一块没收全或哈希不符时临时文件截回 offset，从 offset 重发即可。主机每块 256 KB（stick sd put，可传整个目录）。目标默认要在 /stick/ 下，写到卡上别处要带 outside=1。风险：改删数据。错误：400 `bad_path`、400 `bad_args`、409 `bad_offset`、413 `too_large`、409 `is_dir`、409 `bad_parent`、507 `no_space`、503 `no_card`、500 `io_error`、503 `sd_busy`、409 `read_only`、403 `outside_stick`。 |
| DELETE /v1/sd?path=..&recursive=..&outside=.. | HMAC | 只在内核 | 删 TF 卡上的文件或目录（recursive=1 连里面一起删）。目录要是空的，recursive=1 连里面的东西一起删，不能删根。默认只许删 /stick/ 下（设备自己的目录）；卡上原有的东西是站长的，确实要删才带 outside=1。风险：改删数据。错误：400 `bad_path`、404 `not_found`、409 `not_empty`、503 `no_card`、500 `io_error`、503 `sd_busy`、409 `read_only`、409 `too_deep`、403 `outside_stick`。 |
<!-- 生成结束 -->

- 单个文件按 2 GB 以内设计（newlib 文件偏移 32 位）：`offset` 超过 2 GB 400 `bad_offset`。
- 临时文件 `P~` 在卡上看得见（中断的上传会留下它，下次 `offset=0` 覆盖）；别把自己的文件起名成 `x~`。
- GET 读到一半出错时已开始回复，只能断开连接，主机按 `X-Size` 发现没收全。

- `GET /v1/sd/list` 每项（文件与目录）带 `mtime`（2026-12-03）：修改时间，UTC 秒；早于 2020-01-01 或没校时写的（FAT 里是 1980 年等）为 `null`。FAT 存的是本地时间、精度 2 秒，读出时按设备**现在**的时区换算，所以改过时区后旧文件的时间会偏。存储区的 `GET /v1/fs/list` 没有这一项。
- `path` 相对卡根（以 `/` 开头），不许 `..`、`//`、反斜杠、控制字符，也不许 FAT 不认的 `: * ? " < > |`，最长 160 字节（UTF-8）：400 `bad_path`。
- 没卡或挂不上：503 `no_card`，`message` 说原因（没检测到卡 / 不是 FAT / 刚试过，2 秒后再试）。读写中途出 I/O 错：500 `io_error`，并卸载待重挂。
- `/v1/info` 加 `"sd":{"present":true,"card":"USD","kind":"SDHC/SDXC","bus_khz":40000,"total":n,"used":n}`；没挂上 `{"present":false,"reason":"no_card|not_fat|io_error"}`。`total`、`used` 是 FAT 的统计（字节）。
- 除下面的日志黑匣子外，设备自己不往卡上写东西；设备自己写的一律放 `/sd/stick/` 下。

### 日志黑匣子（2026-11-30）

卡在时，内核把系统日志（与 `/v1/logs` 同样的行）追加写到卡上，重启、断电、崩溃后还能看出事前的日志。实现在 `components/stick_sd/sd_blackbox.c`，从日志环读（`stick_log.h` 的 `log_copy`），不改打日志的路径。

- 文件：`/sd/stick/logs/<编号 6 位>-<构建号前 8 位>-<开机原因>.log`，如 `000123-d801ac74-poweron.log`、`000124-d801ac74-sw_ota.log`。编号 6 位十进制 = 开机计数（NVS `blackbox/boot`，每次开机加 1；全程没卡的那次开机也占一个号）；卡上已有更大的编号（换了卡、NVS 被擦）时接着卡上最大编号 + 1，并把计数写回。开机原因是**这次开机**的原因（同 `/v1/info` 的 `reset_reason`）；上一次重启前记过原因时（2026-12-03，第 4 节 `restart_cause`）写成「基础原因 _ 发起方」，如 `sw_ota`、`sw_net`、`sw_switch`、`panic_crash_test`、`int_wdt_crash_test`，最长 21 个字符（`[a-z_]+`）。上一次开机是怎么结束的，看下一个文件的名字（`panic` = 上一次崩溃了，`sw_ota` = 上一次是 OTA 写完重启）；编号断开说明中间那几次开机没留日志，这时结束方式未知。主机 `stick logs --boots` 的结束方式 `ended` 因此也会是 `sw_ota` 这类写法。
- 内容：UTF-8 文本，一行一条，`\n` 换行，行就是 `/v1/logs` 的 `text`（带 `I (毫秒) 标签:` 前缀）。以 `#` 开头的是黑匣子自己的行：
  - 第一行头：`# stick 黑匣子 <编号> <设备编号> <项目> <版本> <构建号 16 位> 重启原因 <r> 开机标识 <boot>`（`boot` 同 `/v1/logs`；`<r>` 与文件名里的开机原因同一写法，如 `sw_ota`）。
  - 丢行：`# 丢了 N 行`（卡不在或来不及写，日志环已覆盖）。
  - 校时：校时后写一行，用来把行首的毫秒换算成钟点。2026-12-03 起的格式（写死，主机按它解析）：`# 校时 2026-12-03T07:12:05+11:00 Australia/Sydney = 开机后 12345 ms`——本地时间 ISO 8601 带 UTC 偏移，后面是时区名（IANA，取自 NVS `apps/zone`）；没设过时区名、或开机后改过时区（TZ 串与开机时读的对不上）就只写偏移，连同前面的空格省掉。旧固件写的是 `# 校时 <本地时间 YYYY-MM-DD HH:MM:SS> = 开机后 <毫秒> ms`（没有偏移，按写时的时区），旧日志里还有，主机两种都认。
  - 文件修改时间：校时后每次写完都把这个文件的修改时间设回**开机时刻**（`utime`；FAT 的 `f_close` 会把它改成「现在」），所以 `GET /v1/sd/list` 的 `mtime` 就是那次开机的时刻；整次开机都没校时（没联网）就不设，FAT 记的是没校时的写入时间，`mtime` 为 null。
  - 到上限：`# 本次开机日志超过 16 MB，后面不再写`。
- 写入：后台任务（PSRAM 栈、低优先级、core 0）每秒把新行追加并关闭文件（`fclose` 时 FAT 目录项与簇链落盘）；有 E 级（`E (` 开头）的行时 100 毫秒内写。没新行就不碰卡。掉电最多丢约 1 秒；崩溃时 panic 的打印不经日志环，看 `stick crash`。
- 卡不在：每 10 秒试一次；插回后接着写同一个文件，期间被日志环覆盖的行记 `# 丢了 N 行`。开机时没卡，插上后再建这次开机的文件（日志环里还在的行照样补写）。
- 上限：单个文件 16 MB；目录里最多 100 个文件、合计 256 MB，建新文件时从最小编号删起（只在建文件前删，不会删到这次开机的文件）。只删这个目录里符合命名的文件。当前文件被人删掉（或换了卡）时，下次写入另建一个带头的文件。
- `/v1/info` 加 `"blackbox":{"state":"writing|waiting|full|error","file":"/stick/logs/000123-d801ac74-poweron.log","bytes":n,"lost":n}`：`waiting` = 等卡（`file` 可能为 null），`full` = 到 16 MB 停写，`error` = 目录建不了等；`file` 是卡上的路径（`/v1/sd` 用的那种）；`bytes` 已写字节，`lost` 本次开机累计丢的行。
- 主机：`stick logs --boots` 列各次开机（编号、构建、大小、开机原因、结束方式 = 下一个文件的开机原因，当前这次是「运行中」，编号断开时「未知」并在 JSON 里带 `unlogged_after` = 中间没留日志的开机次数）；`stick logs --boot N` 取某次的日志（N > 0 按编号；0 = 这次，这次还没建文件时取最新的文件，那其实是上一次，看 `ended` 不是 `running` 就知道；-1 = 上一次，依此类推），`--tail M` 只看最后 M 行；文件经 `/v1/sd` 分块取，以第一块回的大小为快照（当前文件还在长，不用 `sd_get` 的大小校验）。MCP 同在 `stick_logs` 上加 `boot`、`boots`、`tail` 参数。

### 卡上的时间线与应用素材（2026-11-30）

大宏放卡上，设备自己边读边送进 HID 队列，不经网络、不占应用内存；应用也能读写自己在卡上的目录、从卡上加载图片。实现：播放 `components/stick_sd/sd_play.c`，Lua 绑定 `stick_lua`（`lua_sd.c`、`lua_hid.c`、`lua_ui.c`）。

**时间线文件**：内容就是第 8 节「时间线」的 6 字节记录首尾相接（同 `stick hid-play` 的文件），没有文件头；长度必须是 6 的倍数，1 条到 16 MB（2,796,202 条）。

- 开播前整个文件校验一遍（每条同 `hid_timeline_check`），有一条不合法就不播，报第几条、什么原因；同时算出条数与预计时长（`duration_ms` 是逐条估算：各条 `dt` 之和，发帧的条目 `dt` 不足 4 按 4 算，RELEASE_ALL 再加 8；与 `hid_play` 按相邻帧排程算的时长可能差几毫秒）。实测 59 KB（9,840 条）校验加开播 0.13 秒，16 MB（2,796,202 条）约 5 秒（读卡 4.3 秒，约 3.9 MB/s；校验 0.6 秒）。
- 经 HTTP 开播最多等校验 1 秒（HTTP 服务只有一个任务，等久了续期、急停都进不来）：1 秒内校验完照常回 records 与 duration_ms；没完先回 `{"ok":true,"state":"checking","records":n}`，主机查 GET 等它变成 playing（或 stopped，`why` 是 `bad_action` 等）。`stick sd play` / `ops.sd_play` 自己等。
- 播放期间文件一直开着（每块都重开再 seek 时 16 MB 校验要 14.7 秒）；卡层卸载前先关掉它。
- 开播的检查顺序：`path`、`tag` → 正在播（`busy`）→ 闸门（`hid_locked`）→ 枚举（`not_mounted`）→ 卡（`no_card`）→ 文件（`not_found`、`is_dir`）→ 长度 → 逐条校验。`path` 末尾的 `/` 照 `/v1/sd` 处理，指向目录回 `is_dir`。
- `records`、`sent`、`done` 都按记录条数计（不是帧数）；`elapsed_ms` 从校验通过、开始送料算起。`sent` = 已入队（交给 HID 队列的条数，不等于已执行）；`done` = 本次播放**实际执行**的条数（2026-12-03）：只算这次播放交给 HID 队列的记录：入队时打标记（`hid_submit_timeline_mark`），执行完的带标记项另有计数（`hid_exec_mark_count`），取开播后的增量，封顶 `records`；同一来源在播放期间另发的动作不算（12-03 起；以前按来源计数，并发时偏大），被清掉、没执行的也不算，所以停播后停在实际值。是否播完仍按 `done_seq` 判断（执行完或已丢弃都算处理完），播完但 `done < records` 说明有记录执行失败，记一行 W 日志。
- 停播日志：`停播 <路径>：<原因>（已执行 x / 入队 y / 共 z 条）`；正常播完 `播完 <路径>（z 条）`。
- 播放任务（PSRAM 栈）一次读 4096 条进 PSRAM 缓冲，队列有空就整批交给 HID（`hid_submit_timeline_tag`，每批 ≤ 512 条，批次标签 = 开播时给的 `tag`，没给为 `sdplay`），缓冲剩一半时预读下一块：队列加缓冲约 8 千条在手，卡被别的请求占住几秒也不断流。每 20 毫秒查一次。
- 来源：主机经 HTTP 开播的算网络来源（要先 `hid-arm`，租约照常；长宏要主机续期），应用开播的算应用来源（要 `hid` 权限）。闸门、急停、租约到期、应用停止：HID 清掉该来源的队列（`flush`），播放任务发现后停下，不会在清过之后接着往下播。
- 停播：送料停止，并清掉该来源队列里没发的项、松开全部（`hid_cancel`，不算急停：不上锁、不关应用来源）。
- 读卡出错或卡被拔：同停播，`why` 为 `sd_read`。播放中文件被删、大小变了或某批校验不过：同停播，`why` 为 `file_changed`，不当读卡出错、不卸载卡。手上有约 8 千条（队列 + 缓冲），发现要等读下一块：实测改 / 删文件后约 3.8 秒停下、按着的键随即松开。
- 同一时间只播一个文件；HID 自己的 JSON 动作、`/v1/hid/timeline` 照常可以插进来（按入队顺序执行）。

<!-- 由 web/spec/openapi.json 生成，勿手改（ops /v1/hid/play_file /v1/hid/play_file/stop） -->
| 方法 路径 | 鉴权 | 范围 | 说明 |
|---|---|---|---|
| POST /v1/hid/play_file | HMAC | 只在内核 | 从 TF 卡边读边播时间线文件。从 TF 卡上的时间线文件边读边播，适合大宏。文件内容同 POST /v1/hid/timeline 的体（没有文件头），1 条到 16 MB。先整文件校验（超过 1 秒先回 state=checking，再查 GET 等它变成 playing 或 stopped），再按批送进队列。要先解锁，长文件照常续期。同一时间只播一个。风险：会按键。错误：400 `bad_args`、400 `bad_path`、404 `not_found`、409 `is_dir`、400 `bad_action`、409 `busy`、403 `hid_locked`、503 `not_mounted`、503 `no_card`、503 `sd_busy`、503 `no_mem`。 |
| GET /v1/hid/play_file | HMAC | 只在内核 | 卡上时间线的播放状态。最近一次播放的进度与结论。播完 state 为 done；中途停下为 stopped，why 写原因。done 是实际执行的条数、sent 是已入队的条数；停播时设备日志记「停播 <路径>：<原因>（已执行 x / 入队 y / 共 z 条）」。 |
| POST /v1/hid/play_file/stop | HMAC | 只在内核 | 停播。停播：清掉还没执行的、松开全部，不上锁（租约照旧）。没在播也回成功。 |
<!-- 生成结束 -->

- `/v1/info` 的 `hid` 段加 `"play":{"state":..,"path":..,"done":n,"records":n}`。
- 主机：`stick sd play <卡上路径> [--tag T] [--wait]`（`--wait` 显示进度直到播完或被停）、`stick sd play --status`、`stick sd play --stop`；`stick sd play` 不自动 `hid-arm`，要先 `stick hid-arm`；`--wait` 期间已解锁的话主机自己续期（同 `hid-play`），播完或超过预计时长 30 秒还在播就停止等待。MCP：`stick_sd_play(path, tag?, wait?)`、`stick_sd_play_status`、`stick_sd_play_stop`。

**应用在卡上的目录**：`/sd/stick/data/<id>/`（卡上路径 `/stick/data/<id>/`），Lua 的 `sd.*`、`hid.play_file`、`ui.image{src="sd:..."}` 只在这里面，名字可以带子目录（规则同 `/v1/sd` 的 `path`，相对这个目录，不以 `/` 开头，≤ 96 字节）。主机用 `stick sd put` 往这里放东西。

```
sd.ready() -> bool                  -- 卡挂着
sd.read(name, offset?, len?) -> s | nil, "not_found"   -- 一次 ≤ 64 KB；省略 len 读到文件尾，超过 64 KB 抛错
sd.size(name) -> n | nil            -- 不存在 nil
sd.list(dir?) -> {{name=,dir=,size=},...}   -- dir 省略为应用目录本身；不存在返回空表
sd.write(name, s) -> true           -- 整体覆盖（写临时文件再改名），≤ 64 KB；自动建上级目录
sd.append(name, s) -> true          -- 追加，≤ 64 KB
sd.remove(name) -> bool             -- 只删文件
hid.play_file(name, tag?) -> true   -- 应用卡目录里的时间线文件，应用来源；整文件校验在后台（不占回调时限），
                                    -- 校验不过时 play_status 的 state 为 stopped、why 为 bad_action
hid.play_status() -> {state=,path=,src=,records=,sent=,done=,duration_ms=,elapsed_ms=,why=,message=}
                                    -- 同 GET /v1/hid/play_file；自己卡目录里的文件 path 给相对名
hid.play_stop()                     -- 只停应用自己开播的
ui.image(parent, {src="sd:logo.bin"})   -- 从应用卡目录读图，规则同应用目录里的图（≤ 1 MB）
```

- 出错抛错，消息以代码开头：`no_card`（没卡）、`sd_busy`（卡被占住超过 100 毫秒，稍后再试）、`io_error`、`bad_path`、`too_large`、`no_space`；`hid.play_file` 另有 `busy`、`bad_action`（长度不对）、`not_found`、`is_dir`、`hid_locked`、`not_mounted`。
- 每次调用都受 200 毫秒回调时限：实测读 64 KB 约 30–55 毫秒，写 64 KB 约 130–160 毫秒（写临时文件再改名）；一次回调里别连着写几个大块。

### 宏接口（应用层，2026-12-09）

宏没有固件端点（上面「定位与闸门」：固件只做准时执行，宏是文件加一个应用）。成文的做法是「文件接口 + 给宏播放器发消息」，接口定义里作为一篇指南（`/openapi.json` 顶层 `x-guides` 的 `macros`，设备网页「接口」页的「宏」一组），主机、MCP、SDK 都按它封装：

| 做什么 | 请求 | 封装 |
|---|---|---|
| 列宏 | `GET /v1/fs/list?path=/data/macro`（卡：`GET /v1/sd/list?path=/stick/data/macro`）；`.json` 结尾、不以 `_` `.` 开头、不是 `kv.json` | `stick macro ls` / `stick_macro_ls` / `session.macros.list()` |
| 取 | `GET /v1/fs?path=/data/macro/<名>.json` | `macro get` / `stick_macro_get` / `macros.get()` |
| 校验（不按键） | `POST /v1/apps/msg {"data":{"cmd":"plan","doc":{…}}}` → `plan` 事件（`ok`、`message`、`total`、`est_ms`、`trace`）；主机另有本机校验 `macro.check` | `macro plan` / `stick_macro_plan` / `macros.check()`、`macros.plan()` |
| 建、改 | `PUT /v1/fs?path=/data/macro/<名>.json`，体是整份宏 JSON，`rev` 加 1；改的是当前宏再发 `{"cmd":"reload"}` | `macro put`（先校验、核对 `rev`） / `stick_macro_put` / `macros.put()` |
| 删 | `DELETE /v1/fs?path=…` | `macro rm` / `stick_macro_rm` / `macros.delete()` |
| 设为当前 | `{"cmd":"select","name":"..","where":"fs"}` → `selected` 事件；只能选和 USB 模式同种的 | `macro select` / `stick_macro_select` / `macros.select()` |
| 运行、停 | `{"cmd":"run"}`、`{"cmd":"run","name":"..","rounds":2}`、`{"cmd":"stop"}` → `started` / `done` / `stopped` | `macro run|stop` / `stick_macro_run|stop` / `macros.run()`、`macros.stop()` |
| 结果、进度 | `GET /v1/apps/events?since=`、`GET /v1/monitor` | `stick events`、`stick monitor` |

消息与事件的字段见 docs/web.md 第 7 节「宏播放器」。直接调 HTTP 时写入不带校验与冲突检查：先 `plan` 校验，写之前再取一次核对 `rev`。


## 10. 主机工具与 MCP（M4）

- 一套 Python 库（`host/stick`），两个入口：命令行 `stick`（人与 Agent 用 `--json`）、MCP 服务 `stick-mcp`（stdio，项目根 `.mcp.json` 注册）。两者调同一批 `ops` 函数，返回同样的 dict。
- 新增命令：`hid`（状态）、`hid-arm`、`hid-send`（动作 JSON）、`hid-check`（Raw Input 回环核对）、`usb hid|serial`、`apps`、`push <目录>`（传清单与文件 → 启动 → 带回启动结果、最近日志、截屏路径）、`start`、`stop`、`auto`、`rm-app`、`msg`、`events [-f]`、`try <file.lua | -e 代码>`（作为 `_try` 应用推上去跑 N 秒，带回事件、日志、截屏）、`eval`、`ui`、`fs ls|get|put|rm`、`sd ls|get|put|rm`（TF 卡；按块传、显示进度，`get` 中断后再跑会续传，`put` 本地是目录时整棵树传上去）、`fonts push`、`tz [IANA 名] [--show]`（默认设成本机时区；POSIX 串取自 tzdata 的 TZif 文件尾，带夏令时规则）、`preview <图> [--seconds N]` / `preview --stop` / `preview`（整屏样张预览：图必须正好 320×172，Pillow 转成 RGB565，不缩放；MCP `stick_preview`）。
- MCP 工具与命令一一对应（`stick_` 前缀，如 `stick_deploy`、`stick_snap`），`stick_snap` 直接回图片内容。只读工具标 `readOnlyHint`。
- 时间线下发：`ops.hid_play(c, recs)` 按 `queue_max` 与队列剩余空间分批、续传（一批不停在 ABS_X 上：`ops.batch_len`；续期规则 `ops.Lease`，软件层执行器共用）；`stick hid-play <文件>` 下发二进制时间线文件；MCP `stick_hid_play` 收文件、记录数组（`{"dt","op","a","b","c"}`，同 `hidtl.Rec.to_dict`）或动作列表三选一（`ops.hid_play_json`）。记录格式与键码表在 `host/stick/hidtl.py`。
- 设备参数：`-d` / `--url` / `--key` 没给时取环境变量 `STICK_DEVICE` / `STICK_URL` / `STICK_KEY`（`ops.make_connect` 统一处理：命令行、MCP、软件层 SDK 都认）。
- 错误码：主机发之前自己查参数时报与设备相同的码（如解锁时长 `bad_seconds`、USB 模式 `bad_mode`、界面层 `bad_layer`）；只有主机才有的检查报 `bad_args`。
- 分层（2026-11-30）：键灵只在这里做硬件层（准时执行，优化效率与速度）。拟人模型（按键时长、字符间隔、打错、鼠标轨迹、像素定位）是软件层 SDK，在本仓库的 `sdk/`（包名 stick-sdk，12-01 前是独立仓库），它引用 `host` 包；硬件层不依赖它。按屏幕坐标操作的 Agent 用软件层的 MCP 服务 `stick-sdk`（`run_plan`）；硬件层 `stick_hid_send` 的 `move` 是相对位移、`moveto` 是主屏百分比。
- 假设备实现第 8、9 节全部接口：HID 记录收到的动作与时间线记录；`eval` 只认 `return <JSON 字面量>`；应用启动看清单与入口文件在不在。
