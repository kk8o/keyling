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
- `sta_timeout_s`（默认 60）内一个都连不上，或一个都没记住，就开 APSTA 配网：SSID = `id`，WPA2，密码 8 位随机数字（每次开热点重新生成），显示在屏幕上（含 Wi-Fi 二维码）。热点期间后台继续按上面的顺序重试。
- 配网页：`http://192.168.4.1/`（只在配网期间开放、不要 HMAC；页面源文件 `components/stick_net/prov.html`，构建时去缩进与注释再 gzip 嵌进固件（`tools/gz_page.py`），中英两套文字，约 7.4 KB）：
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
- 设备网页（2026-12-01，只在内核）：不在配网期间，`GET /` 与其它不是 `/v1`、`/v1/*`、`/prov/*` 的 `GET` 由 `/fs/www` 静态托管，见第 9 节「网页工具」；配网期间 `/` 仍是配网页，其它路径 404。恢复固件的 `/` 不在配网期间只回设备编号。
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

系统保留、不能改的：开机提示的 2 秒内按下进恢复固件；HID 网络来源已解锁或正在输出时按下是急停（按下那一刻生效，不等手势判断），这一按的事件带 `stop` 标记、按多久都不进配网。
配对请求在等 BOOT 时（第 3 节「按 BOOT 配对」）：单击 = 允许、双击 = 拒绝，这两下归系统，应用（`button.on`）和主机（`/v1/button`）都收不到；`down` / `up` / `long` 照常给。急停的那一按（含双击里任一下）不算允许或拒绝，事件照常带 `stop` 给应用与主机。
分配（2026-12-01）：stick_button 先交给系统过滤（stick_core，只有一个：开机提示、按住 5 秒、配对），它可以吞掉手势事件（不吞 `down`）；再按订阅顺序给 stick_hid（急停、事件环）、Lua 运行时。stick_hid 判定急停时调 `button_mark_stop()`，系统过滤据 `button_press_stop()` 不认这一手势（含只排着队、还没输出的应用 HID）。
急停暂停了开着的应用来源后，人再按一下（不是急停的那一按）的单击 / 双击 / 长按会先恢复它，应用回调里马上能发 `hid.*`。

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
- 错误：没带或格式错 401 `auth_required`；nonce 无效 401 `bad_nonce`；mac 错 401 `bad_mac`；设备没配对 403 `unpaired`；体哈希不符 400 `body_mismatch`。

### 按 BOOT 配对（2026-12-01）

浏览器、新电脑上的 Agent 没有 USB 串口，经 Wi-Fi 申请，人在设备上按 BOOT 确认（家用局域网，不考虑窃听）。stick_net 实现（`net_pair.c`），只在内核（内核 main 调 `net_pair_start`）：恢复固件镜像按 64 KB 对齐，加了会越界，恢复固件对 `/v1/pair` 回 404，要配对先回内核或用 USB 串口 `key`。

| 方法 路径 | 鉴权 | 说明 |
|---|---|---|
| POST /v1/pair | 开放 | 体 `{"name":"Chrome · Windows"}`（1–32 字节、不含控制字符，显示在屏幕上）。屏幕弹配对系统页，30 秒有效。回 `{"ok":true,"id":"<16 位十六进制>","code":"4821","expires_s":30}`；已有一个在等 409 `busy`；name 不对 400 `bad_args` |
| GET /v1/pair?id=.. | 开放 | `{"ok":true,"state":"waiting","left_s":n}`、`{"ok":true,"state":"approved","key":"<64 位十六进制>"}`、`{"ok":true,"state":"denied"\|"expired"}`；`key` 只在允许后的第一次查询给，之后这个 id 作废；不认识的 id（已领过密钥、被新请求顶掉、结论出来超过 30 秒）404 `not_found`；没带 id 400 `bad_args` |

- 同一时间只有一个请求在等；有了结论（允许、拒绝、过期）后结果再留 30 秒，期间新请求可以直接顶掉它。
- 允许给的就是设备那一把密钥（NVS `auth/key`）；还没有就在领取时生成一把（`net_set_key`，旧 nonce 作废）。`secrets/devices.json` 的用法不变。
- 按键：单击允许、双击拒绝，这两下不交给应用与主机；HID 正在输出、已解锁或应用输出还排着队时按下仍是急停，不算允许（第 2 节「BOOT 键」）。
- 屏幕：状态 `PAIRING`（系统页，detail `<4 位数字>\t<名字>`）。内核画专门的配对页（`stick_ui/src/ui_pair.c`，样张 `tools/ui_mockup.py --crystal` 的 11-pair）：卡片左上水晶锁 +「配对请求」+ 名字（单行、超长省略号），左下「单击 BOOT 允许 / 双击拒绝」，右侧 48 号 4 位数字，底部 30 秒倒计时管。允许后发事件 `PAIRED`：主页提示条「已配对 · <名字>」（绿色）。页面只用 20 号字，独有的字只进 20 号子集（`tools/gen_font.py` 的 `SMALL_ONLY_FILES`；其它文件逐条用 `UI_T20` / `UI_T24` 标）。
- 主机 `stick pair --wifi`、MCP 与网页走同一套。

## 4. 设备协议 `/v1`

JSON，UTF-8。成功 `{"ok":true,...}`；失败 HTTP 状态码 + `{"ok":false,"error":"<代码>","message":"<说明>"}`。

| 方法 路径 | 鉴权 | 恢复固件 | 说明 |
|---|---|---|---|
| GET /v1/info | 无 | 有 | 设备信息，见下 |
| GET /v1/nonce | 无 | 有 | 取一次性 nonce |
| GET /v1/status | HMAC | 有 | 状态总线快照 `status_json` |
| GET /v1/logs?since=N&max=M | HMAC | 有 | 日志，见下 |
| GET /v1/crash | HMAC | 有 | 崩溃转储分区原文（raw 格式：头 + ELF + 校验，`esp-coredump --core-format raw` 可解）；没有 404 `no_crash` |
| DELETE /v1/crash | HMAC | 有 | 清除崩溃转储 |
| POST /v1/ota?slot=kernel\|rescue&reboot=1 | HMAC | 只 kernel | 请求体 = 签名镜像，`Content-Length` 必填；见下 |
| POST /v1/ota/confirm | HMAC | 409 | 确认待确认的内核；不在待确认 409 `not_pending` |
| POST /v1/ota/rollback | HMAC | 409 | 切到另一个有效内核槽并重启；没有 409 `no_fallback` |
| POST /v1/boot | HMAC | 有 | 体 `{"target":"rescue"\|"kernel"\|"kernel_a"\|"kernel_b"}`，设引导分区后重启 |
| POST /v1/reboot | HMAC | 有 | 回复后 500 毫秒重启 |
| POST /v1/identify | HMAC | 有 | 屏幕与灯珠提示 5 秒 |
| GET /v1/wifi | HMAC | 有 | 记住的网络：`{"ok":true,"current":".."\|null,"max":3,"networks":[{"ssid":"..","last_ok":Unix\|null,"channel":n\|null}]}`，最近连上的在前，不含密码 |
| POST /v1/wifi | HMAC | 有 | 体 `{"ssid":"..","pass":".."}` 设为候选、约 1.5 秒后断开当前网络去连它；连上才记住，连不上回到记住的网络。不合法 400 `bad_wifi` |
| POST /v1/wifi/forget | HMAC | 有 | 体可省。`{"ssid":".."}` 只忘记这一个（连着的先连着，掉线后不再回来），没记住 404 `not_found`；不带名字全部清掉、断开并进配网 |
| GET /v1/snap | HMAC | 有 | 屏幕原样，见下 |
| GET /v1/lang | HMAC | 有 | 界面语言（2026-12-01）：`{"ok":true,"lang":"zh"\|"en","chosen":bool,"langs":["zh","en"]}`，见下「界面语言」 |
| POST /v1/lang | HMAC | 有 | 体 `{"lang":"zh"\|"en"}` 存 NVS、屏幕立即换，回同 GET；不认识 400 `bad_lang` |
| PUT /v1/ui/preview?seconds=N | HMAC | 无 | 整屏样张预览（2026-12-01）：体 = 320×172 RGB565 小端原始像素（同 `/v1/snap` 的格式，110,080 字节，主机转好）。画在 layer_sys 最上面，盖住一切（状态栏、系统页、提示条，连 HID 安全描边也盖住），`seconds` 1–600（省略 30）秒后自动撤掉并释放缓冲；再推一张就换图、重新计时；期间背光保持点亮。像素分块读进 PSRAM。回 `{"ok":true,"active":true,"left_s":n}`。长度不对、`seconds` 不对 400 `bad_args`；屏幕不是横屏 409 `bad_orientation`；拿不到界面锁 503 `busy`。只看样张用，不改任何设置 |
| DELETE /v1/ui/preview | HMAC | 无 | 立即撤掉预览（没在显示也行），回同 GET |
| GET /v1/ui/preview | HMAC | 无 | `{"ok":true,"active":bool,"left_s":n}`；不在显示 `left_s` 为 0 |
| POST /v1/debug/net_drop | HMAC | 无 | 故障注入（演练用）：体 `{"seconds":1–60}`（省略 20），回复后约 300 ms 断开 Wi-Fi，期间不重连、不进配网，到时自动重连；回 `{"ok":true,"seconds":n}`；值不对 400 `bad_args`，Wi-Fi 没连上 409 `not_connected`。`stick drill wifi` 用它，旧固件 404 时退回人工断网 |
| POST /v1/debug/crash | HMAC | 无 | 故障注入（演练用）：体 `{"kind":"panic"\|"int_wdt"}`（省略 panic），先打一行 E 日志「故障注入：…」，回复后约 500 ms 崩溃（`abort`，或关本核中断空转让中断看门狗触发）；回 `{"ok":true,"kind":".."}`；kind 不对 400 `bad_args`，同一次开机已安排过 409 `busy`。崩溃照常留转储、计入启动保护的连续崩溃次数。`stick drill crash` / `crash-wdt` 用它 |
| POST /v1/pair | 开放 | 无 | 申请配对，见第 3 节「按 BOOT 配对」 |
| GET /v1/pair?id=.. | 开放 | 无 | 查配对结果、领密钥，同上 |
| POST /v1/debug/status | HMAC | 有 | 界面调试：注入一条状态，叫出系统页、提示条、状态栏图标来看。体 `{"id":"PROVISIONING","op":"set"\|"clear"\|"event","value":n,"detail":"..","seconds":1–120}`（op 省略 set，seconds 省略 10）；set 的到时自动清掉（同一时间只留最近注入的一条）。状态总线只有界面订阅；注入 `HID_*` 的那几秒里单击 BOOT 会当急停。id、op、seconds 不对 400 `bad_args` |

内核另有 `/v1/hid*`、`/v1/usb`（第 8 节）与 `/v1/apps*`、`/v1/fs*`、`/v1/sd*`、`/v1/eval`、`/v1/ui`（第 9 节）、`/v1/ui/preview`、`/v1/pair`（上表）与设备网页（第 9 节「网页工具」）；恢复固件对这些路径回 404（这些代码不链接进恢复固件）。

### /v1/info

```json
{
  "ok": true, "api": 1,
  "id": "stick-a1b2c3", "mode": "kernel",
  "fw": {"project": "stick_kernel", "version": "0.1.0", "build": "1a2b3c4d5e6f7a8b", "idf": "v6.1.1", "date": "Nov 29 2026 12:00:00"},
  "uptime_ms": 12345,
  "reset_reason": "poweron",
  "heap": {"internal_free": 123456, "internal_min": 100000, "psram_free": 7000000},
  "wifi": {"ssid": "home", "rssi": -60, "ip": "192.168.1.20", "provisioning": false, "known": 2},
  "paired": true,
  "lang": "zh",
  "ota": {
    "running": "kernel_a", "boot": "kernel_a", "state": "valid", "confirm_left_s": null,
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
- 槽 `state`：valid、pending、new、invalid、aborted、undefined、empty。
- `ota.last.result`：none、written、confirmed、rolled_back、failed。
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
- 头一块收到就核 `project_name`，不对 400 `wrong_project`。正在写 409 `busy`。体太大 413 `too_large`。验签或校验失败 400 `bad_image`。
- 成功：`{"ok":true,"slot":"kernel_b","version":"0.1.0","build":"…","reboot":true}`，`reboot=1`（默认）时回复后重启。

### /v1/snap

200，`application/octet-stream`，头 `X-Width`、`X-Height`、`X-Format: rgb565le`。内容是屏幕上实际显示的全部层（含状态栏、系统页），按行排列。

### 界面语言（2026-12-01）

- 设备屏幕（系统界面）有中文、英文两套文字，都编进固件（内核与恢复固件都有），按 NVS `ui` 命名空间的 `lang`（`"zh"` / `"en"`）选；没设过按中文，`chosen` 为 false。英文只用 ASCII，内置字库子集本来就有，不占字形空间。
- 三处可设：配网页（第 2 节 `POST /prov/lang`，没人选过时按手机语言自动设一次）、`POST /v1/lang`（主机 `stick lang zh|en`、MCP `stick_lang`、设备网页「设置」）。改了立即生效：常驻部件（主页、状态栏、提示条）与当前系统页按新语言重建，不重启。
- 只管系统界面。应用自己的文字、日志、串口命令说明、接口回复里的 `message` 不随它变（错误以 `error` 代码为准）。
- `/v1/info` 带 `"lang"`。代码里系统界面的文字写成 `L("中文", "English")`（`stick_ui.h` 的 `UI_TR`），英文名照 `site/i18n/glossary.md` 的「界面文字」。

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
- `PROVISIONING` 的 detail 是 `"<ssid>\t<password>"`；`WIFI_UP` 的 detail 是 IP。
- 事件的 detail 是机器代码（急停原因 `boot` `host` `lease` `usb`、崩溃原因 `panic` `int_wdt` `task_wdt` `wdt`、更新失败码、分区名 `kernel_a` `kernel_b` `rescue`），接口与日志原样用；提示条与「接收更新」页经 `ui_detail_text`（stick_ui.c 一张表，中英两列）按界面语言显示，如「HID 已急停：主机」/ "Emergency stop · Host"、「更新已写入：内核 B」；表里没有的代码原样显示。组件加新代码时顺手补这张表（两列都写）并重跑字体子集。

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

- NVS `hid` 命名空间 `usb`：`hid`（默认）或 `serial`。只在启动时读。
- `hid`：内核装 TinyUSB，作为复合 HID 设备（单接口、报告 ID：1 键盘〔6 键 + 修饰键，带 LED 输出报告〕、2 鼠标〔5 键、相对 X/Y、竖滚轮、横滚轮〕、3 多媒体键〔Consumer，16 位用途码〕、4 绝对指针〔X/Y 0–32767，按键位恒为 0〕）。USB 串口 / JTAG 随之消失。
- `serial`：不装 TinyUSB，保留 USB 串口控制台（调试内核用）；HID 接口照常应答，`mounted` 恒为 false。
- 描述符：VID `0x303A`（乐鑫），PID `0x82F0`，厂商 `Keyling`，产品 `Keyling HID`，序列号 = 设备编号。电脑端按 VID/PID 认设备。
- 恢复固件永远不装 TinyUSB，USB 串口始终在：要用 USB 串口（配对、首刷）先 `stick boot rescue`。

### 定位与闸门

固件只做准时执行与可靠性底线。进固件的标准，满足一条即可：物理上只能在设备做（HID 报告、BOOT、屏幕）；主机做不准（毫秒级出帧）；主机崩溃或断网时也必须成立（停下、松开）；必须是设备自己的记录。其余（拟人、重试、定位、感知、技能、续期的判断）在上层（软件层，本仓库 `sdk/`，代号 esp-stick-sdk）。使用场景是家用本地 Wi-Fi，暂不考虑主机被攻破（2026-11-30 定）。

- 网络来源：解锁是租约。`POST /v1/hid/arm` 开始或续期 1–600 秒（默认 60，剩余改为新值），期间状态 `HID_ARMED`；没解锁 403 `hid_locked`。租约到期：清掉队列里网络来源的项、松开全部（同 RELEASE_ALL）、上锁，`stopped` 记 `{"why":"lease"}`，发 `HID_STOPPED`（detail `lease`）；应用来源不受影响。主机跑长序列时自己续期（`ops.hid_play` 会续），主机崩溃、断网、进程被杀，最多一个租约周期后设备停下并松手。
- 应用来源（Lua `hid.*`）：清单 `perms` 里有 `"hid"` 的应用启动时开、停止时关，不需要 arm。关闭时（应用停止、出错、被替换）清掉队列里应用来源的项并松开全部。
- 正在发送时状态 `HID_ACTIVE`（屏幕琥珀描边、灯珠琥珀常亮）；队列空 300 毫秒后清除。
- 急停：解锁或输出期间按下 BOOT → 清队列、松开所有键与鼠标键、上锁、关应用来源，发 `HID_STOPPED`（detail `boot`）。之后网络来源要重新 arm；应用来源暂停，人再按一下 BOOT（单击 / 双击 / 长按，不是急停的那一按）自动恢复，或重启应用。`POST /v1/hid/disarm` 也走急停（detail `host`），但不算故障。HTTP 处理从不等待队列（没有 `wait`），所以网络急停任何时候都立即生效（实测长序列中途约 22 ms）；主机等执行完：睡到规划结束时刻，再查 `GET /v1/hid` 的 `done_seq`。按下 BOOT 急停的那一按，按住多久都不进配网。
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

| 方法 路径 | 说明 |
|---|---|
| GET /v1/hid | `{"ok":true,"usb":"hid","mounted":true,"armed":false,"armed_left_s":0,"app_allowed":false,"app_paused":false,"active":false,"queue":0,"queue_max":4096,"sent":123,"last_seq":7,"done_seq":7,"leds":{"num":false,"caps":false,"scroll":false},"held":{"keys":[4,225],"buttons":0,"consumer":0},"batch":null,"stopped":null}`。`held`：当前按着的键（用途码，含修饰键）、鼠标键位、多媒体用途码。`batch`：正在执行的批次 `{"seq","tag","started_ms","done","count"}`（`started_ms` 是设备开机毫秒，`done` 已执行条数），空闲为 null。`app_paused`：急停暂停了应用来源，等人按 BOOT 恢复。`stopped`：最近一次停下 `{"why":"boot|host|lease|usb","ms":n}`。`done_seq`：seq 不大于它的批次都已发完或已丢弃 |
| POST /v1/hid/arm | 体 `{"seconds":60}` → `{"ok":true,"armed_left_s":60}`；解锁中再调就是续期 |
| POST /v1/hid/disarm | 急停并上锁 |
| POST /v1/hid | 体 `{"actions":[...],"tag":"run_x"}` → `{"ok":true,"seq":8,"queued":5}`。冻结：不再加动作，主机工具与上层改发时间线（`stick.hidtl.from_actions` 转换）。体里带 `wait` 回 400 `bad_args` |
| POST /v1/hid/timeline?tag=run_x | 体 = 时间线记录（`application/octet-stream`，见下）→ `{"ok":true,"seq":9,"queued":120}`。唯一的执行格式，新功能只加在这里。带 `wait` 参数回 400 `bad_args` |
| POST /v1/usb | 体 `{"mode":"hid"\|"serial"}` → 存 NVS，回复后重启 |

`/v1/info` 加 `"hid":{"usb":"hid","mounted":true,"armed":false}`。

- 批次标签 `tag`：1–32 字节，只许 `[A-Za-z0-9_.:-]`，不对回 400 `bad_args`；只用于对照（轨迹、`batch`），不参与执行。

### 动作（JSON）

每个动作是一个对象，只认下面一种写法：

| 写法 | 含义 |
|---|---|
| `{"tap":"S","mods":["ctrl","shift"]}` | 按下再松开；`mods` 可省 |
| `{"down":"A","mods":[..]}` / `{"up":"A"}` / `{"up":"all"}` | 按住 / 松开 |
| `{"text":"hello\n"}` | 打字（ASCII 可打印字符、`\n`、`\t`，美式布局），最长 256 |
| `{"move":[dx,dy]}` | 鼠标相对位移，各 ±2000 以内 |
| `{"click":"left"}` / `{"press":"left"}` / `{"release":"left"}` | 鼠标键：left right middle back forward |
| `{"wheel":-3}` / `{"hwheel":2}` | 滚轮格数（±127） |
| `{"media":"volume_up"}` | 多媒体键单击 |
| `{"wait":100}` | 停顿毫秒，≤ 5000 |

认不出的写法、键名或超范围：400 `bad_action`，`message` 写明第几个动作哪里不对，整批不入队。

- 键名（不分大小写）：`A`–`Z`、`0`–`9`、`F1`–`F24`、`ENTER` `ESC` `BACKSPACE` `TAB` `SPACE` `MINUS` `EQUAL` `LBRACKET` `RBRACKET` `BACKSLASH` `SEMICOLON` `QUOTE` `GRAVE` `COMMA` `PERIOD` `SLASH` `CAPSLOCK` `PRINTSCREEN` `SCROLLLOCK` `PAUSE` `INSERT` `HOME` `PGUP` `DELETE` `END` `PGDN` `RIGHT` `LEFT` `DOWN` `UP` `NUMLOCK` `MENU`；修饰键也能单独当键名：`LCTRL` `LSHIFT` `LALT` `LGUI` `RCTRL` `RSHIFT` `RALT` `RGUI`。
- 标准 87 键（2026-11-30 起主机与 SDK 的默认）：上面除 `F13`–`F24`、`NUMLOCK` 以外的 87 个，与常见无小键盘键盘一致（`hidtl.KEYS_87`）。设备照旧认全表；主机 `stick hid-send`、`ops.hid_send`、MCP `stick_hid_send` 发之前先按 87 键查，不在里面报 `bad_action`、整批不发，`--extended` / `extended=True` 放开；SDK 计划用 `"keyset": "full"` 放开。F13–F24 只给自检与演练（见下「自动测试的约定」），它们走 `extended` 或直接下发时间线，不受这层检查。
- 修饰名：`ctrl` `shift` `alt` `gui`（左）与 `rctrl` `rshift` `ralt` `rgui`。
- 多媒体：`volume_up` `volume_down` `mute` `play_pause` `next` `prev` `stop` `brightness_up` `brightness_down`。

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

- 时序：每一项（JSON 动作或时间线记录）都有一个「上一项执行完」的时刻 `t0`（发完帧或 NOP 等完）。本条在 `t0 + dt` 执行，同时离上一帧不少于帧间隔下限（时间线 4 毫秒）。JSON 动作的 `dt` 为 0。时间线按理想时刻排程：`t0` 取上一条的理想时刻而非实际完成时刻，每条 0–1 毫秒的节拍取整误差不累积；落后理想时刻超过 20 毫秒（含空闲后的第一条）就从当前时刻重新排程，不连发补课。单帧精度约 1 毫秒（FreeRTOS 1 kHz、USB 每 1 毫秒轮询）。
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
  - 键盘：水晶键帽显示最后按的键（按下变冰蓝、下沉，松开 150 ms 回弹），Ctrl / Shift / Alt / Win 胶囊在按住或刚点按时点亮（左右合并），下方是最近按键（还没按过键时键帽上一个暗键盘、下方「等待按键」；单字符连写，F13、^S 这类前后空格，放不下就丢最旧的）。
  - 鼠标：机身左、右键与滚轮点亮；缩略图里绝对指针画位置与最近轨迹（只映射主屏），相对移动画从中心指向移动方向的箭头；下方一行说明（拖动中、左键、滚轮 上、绝对定位、移动）。
- **右边**：水晶胶囊（mode）+ 来源（source）、大字状态（title，省略按 state：就绪 / 运行中 / 已停止 / 出错）、line1、进度管（progress，省略不画）与 line2。胶囊按状态着色：就绪灰、运行绿、停止 / 出错红、实时控制琥珀；运行中标题前有呼吸的绿点（标题白字），出错标题红字，实时控制标题琥珀字。监视页显示时状态栏左边换成 name（空则设备编号）。
- **谁来设右边**：Lua 应用 `monitor.set{..}`（docs/lua.md 5.11，应用停止时自动清）或主机 `POST /v1/monitor`（带 ttl_s，过期自动清）；后设的覆盖先设的。都没设时，网络来源解锁或有网络批次在执行就自动显示「实时控制」：徽章 MCP、来源 = 批次标签、批次 done/count 与进度、租约剩余秒数（分批续传的空档沿用上一批，不闪）。
- **什么时候显示**：有状态，或网络来源解锁 / 有网络批次在执行，或停止面板在显示；条件消失后再留 3 秒。只有应用来源在输出而应用没设状态时不显示（应用自己的界面不被盖住）。
- **停止面板**：急停（HID_STOPPED）时如果停下前确实在干活（在输出、队列不空或有按住的键），红色水晶面板滑入盖住整页 4 秒：「已停止」+「BOOT 急停 / 主机急停 / 租约到期 / USB 断开 · 键已松开」+「队列已清空」。空闲时的 disarm 是正常收尾，不弹。应用把 state 设成 stopped / error 时一直显示停止面板，下面两行用它的 line1 / line2（如「停在第 12 轮 3/7 保存」「再单击从第 1 步开始」），30 秒内的急停原因也写上。监视页显示时「HID 已急停」提示条不再弹。

| 方法 路径 | 说明 |
|---|---|
| GET /v1/monitor | `{"ok":true,"visible":true,"owner":"app"\|"host"\|null,"ttl_s":n\|null,"status":{"name","mode","source","state","title","line1","line2","progress"}\|null}` |
| POST /v1/monitor | 体是状态（整体替换，字段都可省）：`name` ≤ 48 字节、`mode` ≤ 12、`source` ≤ 24、`title` ≤ 48、`line1` / `line2` ≤ 48（UTF-8）、`state` `ready\|running\|stopped\|error`（省略 running）、`progress` 0–100 或 null；`ttl_s` 1–3600（省略 60）。`{"clear":true}` 清掉（不论谁设的）。不认识的字段、超长、越界：400 `bad_args` |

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

- 一个 Lua 任务（core 1，优先级低于 LVGL 任务），应用的回调全在这个任务里串行执行：顶层、定时器、按键、消息、`on_stop`。
- 沙盒：只开 `base`（去掉 `dofile` `loadfile` `load` 的二进制块、`collectgarbage` 只留 `count`）、`string`、`table`、`math`、`utf8`、`coroutine`；没有 `io` `os` `debug` `package`。`require(name)` 只从应用自己目录读 `<name>.lua`。
- 超时：每次进入 Lua（顶层或一次回调）限 200 毫秒，顶层限 1000 毫秒；超时抛 `timeout` 错误。
- 内存：每个应用上限 2 MB（PSRAM），超了抛 `not enough memory`。
- 回调里出错：记日志（`E (..) app:<id>: <错误与 traceback>`），发 `APP_ERROR`（detail 应用编号），应用进入 error 态：定时器全停、界面保留，等主机或按键重启。
- 日志：`print` 与 `log.*` 写进系统日志，标签 `app:<id>`，`/v1/logs` 可见。

### Lua API（摘要，细节见 docs/lua.md）

```
sys.id() sys.version() sys.build() sys.uptime_ms() sys.time()  -- time：Unix 秒或 nil
sys.date(fmt)                       -- strftime 本地时间；没校时返回 nil
sys.heap()                          -- {internal=, psram=, app=, app_max=}
log.i(...) log.w(...) log.e(...)    -- print 等同 log.i

timer.after(ms, fn) -> t            -- 一次性
timer.every(ms, fn) -> t            -- 周期，ms ≥ 10
t:cancel()

button.on(fn(ev, stop))             -- ev："down" "up" "click" "double" "long"；stop = 这一按是急停；按住 5 秒归系统；配对弹出时的单击 / 双击归系统

app.id() app.on_message(fn(data))   -- 主机 POST /v1/apps/msg 发来的 JSON 已转成 Lua 值
app.emit(data)                      -- 发给主机：GET /v1/apps/events
app.on_stop(fn)                     -- 停止前调用，限 200 ms
app.data_dir()                      -- "/fs/data/<id>"

kv.get(key) kv.set(key, val) kv.del(key)   -- 每个应用一份，存 /fs/data/<id>/kv.json；值：字符串 数字 布尔 表（转 JSON）
fs.read(name) fs.write(name, s) fs.list() fs.remove(name)  -- 只在 /fs/data/<id>/ 里，name 不带 /，≤ 64 KB

json.encode(v) json.decode(s)

hid.tap(key, mods?) hid.down(key, mods?) hid.up(key?)   -- 要清单 perms 里有 "hid"
hid.text(s) hid.move(dx, dy) hid.click(btn?) hid.press(btn) hid.release(btn)
hid.wheel(n) hid.media(name) hid.ready()                -- ready：已枚举且应用来源开着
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

| 方法 路径 | 说明 |
|---|---|
| GET /v1/apps | `{"ok":true,"apps":[{"id":"clock","name":"时钟","version":"0.1.0","perms":[],"auto":true,"size":1234}],"running":"clock","state":"running","error":null,"mem":1234,"mem_max":2097152,"auto":"clock"}`；清单坏的应用也列出，带 `"error":"bad_manifest"` |
| POST /v1/apps/start | `{"id":"clock"}` → 等启动完成：`{"ok":true,"running":"clock"}`；顶层出错 `{"ok":false,"error":"app_error","message":"<Lua 错误>"}`（HTTP 200，应用停在 error 态）；没有 404 `no_app`；清单坏 400 `bad_manifest` |
| POST /v1/apps/stop | 停当前应用，回主页 |
| POST /v1/apps/auto | `{"id":"clock"}` 或 `{"id":null}` 设 / 取消自启动；`_` 开头 400 `bad_id` |
| POST /v1/apps/delete | `{"id":"clock"}` 删目录（在跑就先停）；也清它的自启动，不删 `/fs/data/<id>/` |
| POST /v1/apps/msg | `{"data":<任意 JSON>}` → 交给 `app.on_message`；没有应用在跑 409 `no_app_running` |
| GET /v1/apps/events?since=N&max=M | `app.emit` 事件，同 `/v1/logs` 的 `since` 规则：`{"ok":true,"next":n,"events":[{"seq":n,"ms":n,"app":"clock","data":..}]}` |
| GET /v1/fs?path=/apps/clock/main.lua | 文件原文（`application/octet-stream`）；没有 404 `not_found` |
| PUT /v1/fs?path=/apps/clock/main.lua | 请求体 = 文件内容，≤ 2 MB；自动建上级目录；写临时文件再改名 |
| DELETE /v1/fs?path=... | 删文件；目录要空，`recursive=1` 连目录删 |
| GET /v1/fs/list?path=/apps | `{"ok":true,"path":"/apps","entries":[{"name":"clock","dir":true},{"name":"a.txt","dir":false,"size":12}],"total":n,"used":n}` |
| POST /v1/eval | `{"code":"return 1+1","timeout_ms":2000}` → `lua_eval` 的结果原样回（HTTP 200）；在应用状态里跑，没有应用就用临时状态 |
| GET /v1/time | `{"ok":true,"synced":true,"epoch":1764460800,"local":"2026-11-30 11:00:00","tz":"AEST-10AEDT,M10.1.0,M4.1.0/3","zone":"Australia/Sydney"}`；没校时 `epoch`、`local` 为 null |
| POST /v1/time | `{"tz":"<POSIX TZ>","zone":"<IANA 名>"}` 保存并立即生效，回同 GET；`tz` 1–63 字节、只许字母数字与 `<>+-,.:/`，`zone` ≤ 63 字节可省：不对 400 `bad_tz` |
| GET /v1/ui?layer=app\|top\|all | 对象树：`{"ok":true,"tree":[{"type":"label","x":0,"y":0,"w":80,"h":17,"text":"12:00","hidden":false,"children":[..]}]}`；`x` `y` 是屏幕绝对坐标；`app` 是应用区（默认），`top` 是状态栏与系统页 |

- `path` 一律相对存储区根（以 `/` 开头），不许 `..`、`//`、反斜杠，最长 96 字节：400 `bad_path`。
- `/v1/info` 加 `"apps":{"running":"clock","state":"running","auto":"clock","fs_used":n,"fs_total":n,"fonts":[20,24,32,48],"time_synced":true}`；`fonts` 是已挂上完整字库的字号。

### 网页工具（2026-12-01）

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

- 热插拔：板子没有插卡检测脚。已挂上时，每个 `/v1/sd*` 请求与 `/v1/info` 先向卡要一次状态（CMD13，不经文件系统缓存；只靠读写出错发现不了拔卡，FatFs 缓存着根目录等扇区），卡不应答就卸载、按没卡处理。没挂上时，每个 `/v1/sd*` 请求先试着挂一次（两次尝试至少隔 2 秒，没到时间直接回 503）；读写出 I/O 错时卸载，下一个请求重挂。开机探测照旧在日志里记卡的信息。
- 互斥：`sd_acquire()` 拿锁并确保已挂载，`sd_release()` 放锁；以后 Lua 等别的使用者也走这对函数。
- 分块：设备的 HTTP 服务是单任务，一个请求传太久会挡住别的请求（续租、急停）。所以读写都分块，每个请求的数据 ≤ 1 MB（`SD_CHUNK_MAX`），主机默认 256 KB 一块。

| 方法 路径 | 说明 |
|---|---|
| GET /v1/sd?path=P&offset=N&length=M | 读 `[N, N+M)`；`offset` 省略 0，`length` 省略或超过时取到 1 MB 为止（不超过文件尾）。200 `application/octet-stream`，头 `X-Size: <文件总大小>`、`X-Offset: N`。`offset` 超过文件大小 416 `bad_offset`；没有 404 `not_found`；是目录 400 `is_dir` |
| PUT /v1/sd?path=P&offset=N&final=1 | 请求体 ≤ 1 MB，写进临时文件 `P~` 的偏移 N：`offset=0` 新建（覆盖旧的临时文件），否则 N 必须等于临时文件现在的大小，不等 409 `bad_offset`（回复带 `"size"`= 现在的大小，主机据此续传）。`final=1` 写完后把 `P~` 改名为 `P`（覆盖同名文件）。`offset`、`final` 都省略 = 小文件一次传完（offset 0 + final）。自动建上级目录。回 `{"ok":true,"path":P,"size":<已写总大小>,"done":<是否已改名>}`。满了 507 `no_space`（临时文件删掉）；体太大 413 `too_large`；`P` 是目录 409 `is_dir`；上级路径里有同名文件 409 `bad_parent`；`P` 为 `/` 或以 `/` 结尾 400 `bad_path`；这一块没收全或体哈希不符时临时文件截回 N，可从 N 重发 |
| DELETE /v1/sd?path=P&recursive=1 | 同 `/v1/fs`：删文件；目录要空，`recursive=1` 连目录删；不能删根 |
| GET /v1/sd/list?path=/ | 同 `/v1/fs/list`：`{"ok":true,"path":"/","entries":[{"name":"a.bin","dir":false,"size":12}],"total":n,"used":n}`，最多 256 项（超了 `"truncated":true`）；是文件 400 `not_dir` |

- 单个文件按 2 GB 以内设计（newlib 文件偏移 32 位）：`offset` 超过 2 GB 400 `bad_offset`。
- 临时文件 `P~` 在卡上看得见（中断的上传会留下它，下次 `offset=0` 覆盖）；别把自己的文件起名成 `x~`。
- GET 读到一半出错时已开始回复，只能断开连接，主机按 `X-Size` 发现没收全。

- `path` 相对卡根（以 `/` 开头），不许 `..`、`//`、反斜杠、控制字符，也不许 FAT 不认的 `: * ? " < > |`，最长 160 字节（UTF-8）：400 `bad_path`。
- 没卡或挂不上：503 `no_card`，`message` 说原因（没检测到卡 / 不是 FAT / 刚试过，2 秒后再试）。读写中途出 I/O 错：500 `io_error`，并卸载待重挂。
- `/v1/info` 加 `"sd":{"present":true,"card":"USD","kind":"SDHC/SDXC","bus_khz":40000,"total":n,"used":n}`；没挂上 `{"present":false,"reason":"no_card|not_fat|io_error"}`。`total`、`used` 是 FAT 的统计（字节）。
- 除下面的日志黑匣子外，设备自己不往卡上写东西；设备自己写的一律放 `/sd/stick/` 下。

### 日志黑匣子（2026-11-30）

卡在时，内核把系统日志（与 `/v1/logs` 同样的行）追加写到卡上，重启、断电、崩溃后还能看出事前的日志。实现在 `components/stick_sd/sd_blackbox.c`，从日志环读（`stick_log.h` 的 `log_copy`），不改打日志的路径。

- 文件：`/sd/stick/logs/<编号>-<构建号前 8 位>-<重启原因>.log`，如 `000123-d801ac74-poweron.log`。编号 6 位十进制 = 开机计数（NVS `blackbox/boot`，每次开机加 1；全程没卡的那次开机也占一个号）；卡上已有更大的编号（换了卡、NVS 被擦）时接着卡上最大编号 + 1，并把计数写回。重启原因是**这次开机**的原因（同 `/v1/info` 的 `reset_reason`）：上一次开机是怎么结束的，看下一个文件的名字（`panic` = 上一次崩溃了）；编号断开说明中间那几次开机没留日志，这时结束方式未知。
- 内容：UTF-8 文本，一行一条，`\n` 换行，行就是 `/v1/logs` 的 `text`（带 `I (毫秒) 标签:` 前缀）。以 `#` 开头的是黑匣子自己的行：
  - 第一行头：`# stick 黑匣子 <编号> <设备编号> <项目> <版本> <构建号 16 位> 重启原因 <r> 开机标识 <boot>`（`boot` 同 `/v1/logs`）。
  - 丢行：`# 丢了 N 行`（卡不在或来不及写，日志环已覆盖）。
  - 校时：校时后写一行 `# 校时 <本地时间 YYYY-MM-DD HH:MM:SS> = 开机后 <毫秒> ms`，用来把行首的毫秒换算成钟点。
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
- 经 HTTP 开播最多等校验 1 秒（HTTP 服务只有一个任务，等久了续租、急停都进不来）：1 秒内校验完照常回 records 与 duration_ms；没完先回 `{"ok":true,"state":"checking","records":n}`，主机查 GET 等它变成 playing（或 stopped，`why` 是 `bad_action` 等）。`stick sd play` / `ops.sd_play` 自己等。
- 播放期间文件一直开着（每块都重开再 seek 时 16 MB 校验要 14.7 秒）；卡层卸载前先关掉它。
- 开播的检查顺序：`path`、`tag` → 正在播（`busy`）→ 闸门（`hid_locked`）→ 枚举（`not_mounted`）→ 卡（`no_card`）→ 文件（`not_found`、`is_dir`）→ 长度 → 逐条校验。`path` 末尾的 `/` 照 `/v1/sd` 处理，指向目录回 `is_dir`。
- `records`、`sent`、`done` 都按记录条数计（不是帧数）；`elapsed_ms` 从校验通过、开始送料算起。
- 播放任务（PSRAM 栈）一次读 4096 条进 PSRAM 缓冲，队列有空就整批交给 HID（`hid_submit_timeline_tag`，每批 ≤ 512 条，批次标签 = 开播时给的 `tag`，没给为 `sdplay`），缓冲剩一半时预读下一块：队列加缓冲约 8 千条在手，卡被别的请求占住几秒也不断流。每 20 毫秒查一次。
- 来源：主机经 HTTP 开播的算网络来源（要先 `hid-arm`，租约照常；长宏要主机续租），应用开播的算应用来源（要 `hid` 权限）。闸门、急停、租约到期、应用停止：HID 清掉该来源的队列（`flush`），播放任务发现后停下，不会在清过之后接着往下播。
- 停播：送料停止，并清掉该来源队列里没发的项、松开全部（`hid_cancel`，不算急停：不上锁、不关应用来源）。
- 读卡出错或卡被拔：同停播，`why` 为 `sd_read`。播放中文件被删、大小变了或某批校验不过：同停播，`why` 为 `file_changed`，不当读卡出错、不卸载卡。手上有约 8 千条（队列 + 缓冲），发现要等读下一块：实测改 / 删文件后约 3.8 秒停下、按着的键随即松开。
- 同一时间只播一个文件；HID 自己的 JSON 动作、`/v1/hid/timeline` 照常可以插进来（按入队顺序执行）。

| 方法 路径 | 说明 |
|---|---|
| POST /v1/hid/play_file | `{"path":"/stick/macros/a.tl","tag":"可省"}` → 校验完开始送料：`{"ok":true,"records":n,"duration_ms":n}`；校验超过 1 秒先回 `{"ok":true,"state":"checking","records":n}`（见上）。`path` 规则同 `/v1/sd`。错误：没卡 503 `no_card`；文件不在 404 `not_found`；是目录 409 `is_dir`；空文件、长度不是 6 的倍数、超过 16 MB、某条不合法 400 `bad_action`（`message` 写「第 N 条记录：原因」或长度原因）；正在播另一个 409 `busy`；闸门 403 `hid_locked`、没枚举 503 `not_mounted`（同 `/v1/hid/timeline`）；`tag` 不合法、缺 `path` 400 `bad_args`；`path` 不合法 400 `bad_path` |
| GET /v1/hid/play_file | `{"ok":true,"state":"idle\|checking\|playing\|done\|stopped","path":"/stick/macros/a.tl"\|null,"src":"net\|app"\|null,"tag":".."\|null,"records":n,"sent":n,"done":n,"duration_ms":n,"elapsed_ms":n,"why":null\|"stop\|flushed\|locked\|not_mounted\|sd_read\|file_changed\|bad_action","message":null\|".."}`：`checking` 正在整文件校验（经 HTTP 开播时 POST 等校验完才回，平时看不到；应用开播不等）；`sent` 已交给 HID 的条数，`done` 已执行完的条数（按批次算，最多落后一批），`elapsed_ms` 开始送料以来的毫秒；`why` 停下的原因，`message` 细节（`bad_action` 时「第 N 条记录：原因」）；`idle` 是开机后还没播过 |
| POST /v1/hid/play_file/stop | 停播（见上）；没在播也回 `{"ok":true}` |

- `/v1/info` 的 `hid` 段加 `"play":{"state":..,"path":..,"done":n,"records":n}`。
- 主机：`stick sd play <卡上路径> [--tag T] [--wait]`（`--wait` 显示进度直到播完或被停）、`stick sd play --status`、`stick sd play --stop`；`stick sd play` 不自动 `hid-arm`，要先 `stick hid-arm`；`--wait` 期间已解锁的话主机自己续租（同 `hid-play`），播完或超过预计时长 30 秒还在播就停止等待。MCP：`stick_sd_play(path, tag?, wait?)`、`stick_sd_play_status`、`stick_sd_play_stop`。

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

## 10. 主机工具与 MCP（M4）

- 一套 Python 库（`host/stick`），两个入口：命令行 `stick`（人与 Agent 用 `--json`）、MCP 服务 `stick-mcp`（stdio，项目根 `.mcp.json` 注册）。两者调同一批 `ops` 函数，返回同样的 dict。
- 新增命令：`hid`（状态）、`hid-arm`、`hid-send`（动作 JSON）、`hid-check`（Raw Input 回环核对）、`usb hid|serial`、`apps`、`push <目录>`（传清单与文件 → 启动 → 带回启动结果、最近日志、截屏路径）、`start`、`stop`、`auto`、`rm-app`、`msg`、`events [-f]`、`try <file.lua | -e 代码>`（作为 `_try` 应用推上去跑 N 秒，带回事件、日志、截屏）、`eval`、`ui`、`fs ls|get|put|rm`、`sd ls|get|put|rm`（TF 卡；按块传、显示进度，`get` 中断后再跑会续传，`put` 本地是目录时整棵树传上去）、`fonts push`、`tz [IANA 名] [--show]`（默认设成本机时区；POSIX 串取自 tzdata 的 TZif 文件尾，带夏令时规则）、`preview <图> [--seconds N]` / `preview --stop` / `preview`（整屏样张预览：图必须正好 320×172，Pillow 转成 RGB565，不缩放；MCP `stick_preview`）。
- MCP 工具与命令一一对应（`stick_` 前缀，如 `stick_deploy`、`stick_snap`），`stick_snap` 直接回图片内容。只读工具标 `readOnlyHint`。
- 时间线下发：`ops.hid_play(c, recs)` 按 `queue_max` 与队列剩余空间分批、续传；`stick hid-play <文件>` / `stick_hid_play` 下发二进制时间线文件。记录格式与键码表在 `host/stick/hidtl.py`。
- 分层（2026-11-30）：esp-stick 只做硬件层（准时执行，优化效率与速度）。拟人模型（按键时长、字符间隔、打错、鼠标轨迹、像素定位）是软件层，在本仓库的 `sdk/`（代号 esp-stick-sdk，12-01 前是独立仓库），它引用 `host` 包；硬件层不依赖它。
- 假设备实现第 8、9 节全部接口：HID 记录收到的动作与时间线记录；`eval` 只认 `return <JSON 字面量>`；应用启动看清单与入口文件在不在。
