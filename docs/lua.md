# esp-stick Lua 应用 API

给写应用的 Agent 看。应用跑在内核的 Lua 5.4 运行时里（`components/stick_lua`），独占 320×148 的应用区。规则的来源是 `docs/interfaces.md` 第 9 节，本文是完整说明。

## 1. 快速上手

```lua
-- /apps/hello/main.lua
local n = 0
local lbl = ui.label({text = "0", font = 48, align = "center"})
button.on(function(ev)
  if ev == "click" then
    n = n + 1
    lbl:set({text = tostring(n)})
    app.emit({count = n})
  end
end)
```

```
stick try main.lua          # 当作临时应用 _try 推上去跑，带回事件、日志、截屏
stick push apps/hello       # 正式安装：传清单与文件 → 启动 → 带回结果
```

## 2. 应用目录与清单

应用 = 存储区里的 `/apps/<id>/` 目录：

```
/apps/clock/
  manifest.json   必须
  main.lua        入口（清单 main 可改名）
  util.lua        require("util") 读的模块
  icon.bin        ui.image 用的图片
```

`manifest.json`：

```json
{"id":"clock","name":"时钟","version":"0.1.0","main":"main.lua","perms":["hid"]}
```

| 字段 | 必须 | 说明 |
|---|---|---|
| `id` | 是 | `[a-z0-9_-]{1,24}`，必须等于目录名；`_` 开头留给主机临时用（`_try`），不能设自启动 |
| `name` | 否 | 显示名，字符串 |
| `version` | 否 | 字符串 |
| `main` | 否 | 入口文件名，省略为 `main.lua`；不能含 `/` |
| `perms` | 否 | 权限数组，目前只有 `"hid"`；有不认识的权限算清单坏 |

清单坏（不是 JSON、`id` 不符、入口文件不在等）：启动返回 `bad_manifest`，原因写在 `GET /v1/apps` 的 `error` 里和日志里。

应用自己的数据放在 `/fs/data/<id>/`（`kv`、`fs` 模块只能动这里），删应用不删数据。

## 3. 运行模型

- 同一时间只跑一个应用。启动新应用前先停旧的。没有应用时显示主页。
- 一个 Lua 任务串行执行应用的所有代码：顶层、定时器、按键、主机消息、`on_stop`。回调不会并发，不需要锁。
- 顶层跑完后应用继续活着，靠定时器、按键、消息回调做事。没有 `sleep`，要等待就用 `timer.after`。
- 应用状态：`running` → 出错进 `error` → 停止为 `stopped`。

### 限制

| 项 | 限制 | 超了 |
|---|---|---|
| 顶层代码（含 require 的模块） | 1000 ms | 抛 `timeout`，应用进 error |
| 每次回调（定时器、按键、消息） | 200 ms | 抛 `timeout`，应用进 error |
| `on_stop` | 200 ms | 只记日志 |
| `stick eval` | 默认 2000 ms，最多 10000 ms | 回 `timeout` |
| Lua 内存（含图片、线条点、二维码文本） | 2 MB（PSRAM） | 抛 `not enough memory` |
| 定时器 | 同时 32 个；`every` 周期 ≥ 10 ms | 抛错 |
| C 层嵌套（pcall、元方法、require、语法嵌套） | 100 层 | 抛 `C stack overflow` |
| `.lua` 文件 | 256 KB | 加载失败 |
| `fs` 单文件、`kv.json` | 64 KB | 抛错 |
| `app.emit` 单条 | 4096 字节（JSON） | 抛错 |
| hid 队列 | 4096 项（`text` 按字符、时间线按记录计）；`hid.play` 一批 1–4096 条、`dt` ≤ 5000 ms | 抛 `queue_full` / `bad_action` |
| 事件环 | 最近 64 条 | 旧的被覆盖 |

超时用指令计数检查：每 1000 条 Lua 指令看一次时间。超时后 `pcall` 也接不住（每条指令都会再抛），只会一路退出。长时间运行的单个 C 函数（如对超长字符串的复杂 `string.find`）中途不能打断，别这么写。真卡住时（2026-12-02 起）：主机的启动、停止、eval 最多等 8 秒（eval 是时限加 3 秒），等不到回 503 `lua_busy`，HTTP 服务照常，`POST /v1/reboot`（`stick reboot`）重启设备即可；以前会把整个 HTTP 服务一起卡死，只能拔电。

### 出错

回调里抛错（或超时、内存不够）时：

1. 日志写 `E (..) app:<id>: <错误>` 加 traceback；
2. 发 `APP_ERROR` 事件（屏幕提示「应用出错」，detail 是应用编号）；
3. 应用进 `error` 态：定时器全停，按键与消息不再送达（主机发消息回 409 `app_error`，message 带报错原文），界面保留原样，便于截屏看现场。

重新启动应用（`stick start <id>` 或重新 push）才恢复。顶层出错时 `POST /v1/apps/start` 回 `{"ok":false,"error":"app_error","message":"<Lua 错误>"}`。

自启动的应用连续 3 次在启动后 10 秒内出错，会被取消自启动。

### 沙盒

可用：`base`、`string`、`table`、`math`、`utf8`、`coroutine`，以及下面的绑定模块。

| 差异 | 说明 |
|---|---|
| 没有 `io` `os` `debug` `package` | 时间用 `sys.time` / `sys.date`，文件用 `fs`，日志用 `log` |
| 没有 `dofile` `loadfile` | 模块用 `require` |
| `load` 只收文本 | 二进制块（`string.dump` 的结果）被拒 |
| `collectgarbage` 只认 `"count"` | 其它选项抛错 |
| `print` | 等同 `log.i`：参数用空格连接（不是制表符），写进系统日志 |
| `require(name)` | 只从应用自己的目录读 `<name>.lua`；`name` 为 `[A-Za-z0-9_-]{1,32}`，不能带路径或点；结果缓存，模块返回 nil 时缓存 true |

数字与桌面 Lua 5.4 相同：64 位整数 + 双精度浮点。`//` 整除、`math.type` 判断整数都可用。

## 4. 调试

主机命令（`uv run --project host stick <命令>`，Agent 加 `--json`；MCP 工具同名加 `stick_` 前缀）：

| 命令 | 用途 |
|---|---|
| `stick try main.lua` / `stick try -e '<代码>'` | 作为临时应用 `_try` 推上去跑几秒，带回事件、日志、截屏。改一行试一次，最快 |
| `stick push <目录>` | 传清单与全部文件 → 启动 → 带回启动结果、最近日志、截屏路径 |
| `stick eval '<代码>'` | 在正在跑的应用里执行一段代码，看变量、调函数；没有应用时用临时状态（只有 `sys` `log` `json` 和标准库） |
| `stick events -f` | 跟踪 `app.emit` 事件 |
| `stick logs` | 系统日志，应用日志的标签是 `app:<id>` |
| `stick snap` | 截屏 |
| `stick ui` | 应用区的对象树（类型、屏幕坐标、尺寸、文本） |
| `stick msg '<JSON>'` | 发消息给 `app.on_message` |
| `stick apps` / `start` / `stop` / `auto` / `rm-app` | 应用管理 |
| `stick fs ls\|get\|put\|rm` | 存储区文件 |
| `stick fonts push` | 推完整中文字库 `out/fonts/cjk.ttf`（见 5.10 节「字体与中文」） |

`eval` 规则：

- 先把代码当表达式试（`return <代码>`），不行再当语句执行。所以 `stick eval 'sys.heap()'` 和 `stick eval 'x = 1'` 都行。
- 返回值转成 JSON：表的键是 1..n 连续整数 → 数组，否则 → 对象；函数、userdata 转成描述字符串（如 `"function: 0x3c0a1b20"`）；多个返回值 → 数组；没有返回值 → `null`。
- 回复：`{"ok":true,"result":..,"prints":[..]}` 或 `{"ok":false,"error":"lua_error|timeout|no_mem","message":"..","prints":[..]}`。`prints` 是执行期间 `print` / `log.*` 的输出（最多 64 条）。
- eval 里出错不会让应用进 error 态。

推荐流程：先 `stick try` 小段验证想法 → 写进应用目录 → `stick push` → `stick snap` 看效果 → `stick events -f`、`stick logs` 看行为 → `stick eval` 查状态。

## 5. API 参考

参数写法：`name?` 表示可省。类型不对的参数抛 Lua 标准错误（`bad argument #1 to 'after' (number expected, got string)`）。

### 5.1 sys

| 函数 | 返回 |
|---|---|
| `sys.id()` | 设备编号，如 `"stick-a1b2c3"` |
| `sys.version()` | 内核版本，如 `"0.1.0"` |
| `sys.build()` | 内核构建号（16 位十六进制） |
| `sys.uptime_ms()` | 开机以来毫秒（整数） |
| `sys.time()` | Unix 秒（整数）；没校时返回 `nil` |
| `sys.date(fmt?, t?)` | 本地时间（设备时区，主机 `stick tz` 设）按 strftime 格式化，`fmt` 默认 `"%Y-%m-%d %H:%M:%S"`；不给 `t` 时用当前时间，没校时返回 `nil`；结果超过 127 字节抛错 |
| `sys.heap()` | `{internal=, psram=, app=, app_max=}`：内部 RAM 与 PSRAM 剩余字节、本应用已用与上限 |
| `sys.lang()` | 系统界面语言 `"zh"` / `"en"`（`stick lang` 切换后立即变）：应用自己的界面文字照它选中文或英文。0.1.0 内核没有这个函数，要兼容旧内核写 `local lang = sys.lang or function() return "zh" end` |

校时走 SNTP，开机联网后几秒内完成。时钟类应用要处理 `nil`：

```lua
local t = sys.time()
if not t then label:set({text = "未校时"}) return end
local hms = sys.date("%H:%M:%S", t)
local wday = tonumber(sys.date("%w", t))   -- 0 = 周日
```

### 5.2 log 与 print

| 函数 | 说明 |
|---|---|
| `log.i(...)` `log.w(...)` `log.e(...)` | 信息 / 警告 / 错误；参数各自 `tostring` 后用空格连接，超过 1024 字节截断 |
| `print(...)` | 等同 `log.i` |

日志进系统日志环，`stick logs`、`/v1/logs` 可见，行如 `I (12345) app:clock: 已启动`。日志写太多会挤掉别的日志，循环里别打。

### 5.3 timer

| 函数 | 说明 |
|---|---|
| `timer.after(ms, fn) -> t` | `ms` 毫秒后调一次 `fn()`；`ms` 0–2147483647 |
| `timer.every(ms, fn) -> t` | 每 `ms` 毫秒调一次，`ms` ≥ 10；第一次在 `ms` 后 |
| `t:cancel() -> bool` | 取消；还在排队返回 `true`，已跑完或已取消返回 `false` |

- 同时最多 32 个（一次性定时器跑完即释放）。超了抛 `too many timers (max 32)`。
- 回调晚了不补跑：周期定时器落后时从当前时间重新算下一次。
- 精度约 1 ms，实际受别的回调影响（串行执行）。
- 应用进 error 态或停止时全部取消。

```lua
local t = timer.every(1000, function() print(sys.uptime_ms()) end)
timer.after(5000, function() t:cancel() end)
```

### 5.4 button

| 函数 | 说明 |
|---|---|
| `button.on(fn)` | 订阅 BOOT 键；`fn(ev, stop)`，`ev` 为 `"down"` `"up"` `"click"` `"double"` `"long"`，`stop` 为真表示这一按是急停；再调用替换，传 `nil` 取消 |

- `click`：短按松开，300 ms 内没有第二下才发（松开后晚 300 ms）；`double`：第二下在第一下松开后 300 ms 内按下、短按松开；
  `long`：按住满 0.8 秒就发（不等松开），这一按松开后不再发 `click`。短按后紧接着长按只算 `long`。
- 按住满 5 秒归系统（进配网），应用收到的是 `down`、`long`、`up`。
- HID 解锁或输出期间按下 BOOT 是急停（见 5.9），按下那一刻就生效；应用照样收到这一按的事件，`stop` 为真。
- 急停暂停了应用来源后，人再按的那一下（单击、双击、长按）内核先恢复，再照常交给 `fn`：所以 `click` 既恢复又是一次单击。对人提示「长按 BOOT 约 1 秒恢复」，`long` 别绑会发键的动作。
- 宏的常用写法：空闲时单击开始，运行中单击停止并复位——运行中那一下不管是不是急停（`stop` 真假都一样）都当停止处理；
  双击换模式，长按回就绪。完整示例见第 6 节「BOOT 宏」。

### 5.5 app

| 函数 | 说明 |
|---|---|
| `app.id()` | 应用编号 |
| `app.on_message(fn)` | 主机 `POST /v1/apps/msg`（`stick msg`）发来的 `data` 转成 Lua 值后调 `fn(data)`；传 `nil` 取消。没注册（或取消了）时主机发消息回 409 `no_handler`，应用在 error 态时回 409 `app_error`（带报错原文），消息不会悄悄丢掉 |
| `app.emit(data)` | 发事件给主机（`GET /v1/apps/events`、`stick events -f`）；`data` 规则同 `json.encode`，JSON 不超过 4096 字节 |
| `app.on_stop(fn)` | 停止前调一次 `fn()`，限 200 ms；error 态停止时不调 |
| `app.data_dir()` | `"/fs/data/<id>"`（设备上的绝对路径，供日志显示；读写用 `fs`） |

事件格式：`{"seq":n,"ms":n,"app":"clock","data":<JSON>}`。`seq` 从 0 递增，主机用 `since` 增量读。

```lua
app.on_message(function(d)
  if d.cmd == "reset" then count = 0 end
end)
app.emit({count = count, at = sys.time()})
```

### 5.6 kv

每个应用一份键值表，存在 `/fs/data/<id>/kv.json`，重启后还在。

| 函数 | 说明 |
|---|---|
| `kv.get(key) -> v` | 没有返回 `nil` |
| `kv.set(key, v)` | 存；`v` 为 `nil` 等于删除；`v` 可以是字符串、数字、布尔、表（转 JSON，规则同 `json.encode`） |
| `kv.del(key)` | 删除 |

- `key` 是 1–64 字节字符串。整个 `kv.json` 不超过 64 KB，超了抛 `kv full` 并保留原值。
- 每次 `set` / `del` 立即写闪存（写临时文件再改名，断电不坏）。别在高频回调里写，按需或用定时器合并。
- 表存进去再取出来是新表；JSON 的 `null` 取出来是 `json.null`。

### 5.7 fs

只在 `/fs/data/<id>/` 里读写。`name` 是 1–64 字节的文件名：不含 `/` `\`，不以 `.` 开头，不能带目录。

| 函数 | 说明 |
|---|---|
| `fs.read(name) -> s` | 读整个文件；不存在返回 `nil, "not_found"`；超过 64 KB 抛错 |
| `fs.write(name, s) -> true` | 整体覆盖写；`s` 不超过 64 KB；写临时文件再改名 |
| `fs.list() -> {name,...}` | 文件名数组（不含目录、不含 `.` 开头的） |
| `fs.remove(name) -> bool` | 删掉返回 `true`，不存在返回 `false` |

`kv.json` 也在这个目录里，是 `kv` 模块的文件，别用 `fs.write` 改它。

### 5.7a sd（TF 卡）

应用在卡上的目录：`/sd/stick/data/<id>/`。主机用 `stick sd put <本地> /stick/data/<id>/<名字>` 往里放东西（大宏、图片、数据）。`name` 相对这个目录，可以带子目录（`"macros/a.tl"`），不以 `/` 开头，不许 `..`、`//`、`\:*?"<>|`，≤ 96 字节。

| 函数 | 说明 |
|---|---|
| `sd.ready() -> bool` | 卡挂着 |
| `sd.read(name, offset?, len?) -> s` | 读；不存在返回 `nil, "not_found"`；一次 ≤ 64 KB，省略 `len` 读到文件尾（剩余超过 64 KB 抛 `too_large`，大文件按 `offset`、`len` 分段读） |
| `sd.size(name) -> n` | 字节数；不存在返回 `nil` |
| `sd.list(dir?) -> {{name=,dir=,size=},...}` | 列目录，省略为应用卡目录本身；不存在返回空表；最多 256 项 |
| `sd.write(name, s) -> true` | 整体覆盖（写临时文件再改名），≤ 64 KB，自动建上级目录 |
| `sd.append(name, s) -> true` | 追加，≤ 64 KB |
| `sd.remove(name) -> bool` | 只删文件；不存在返回 `false` |

- 抛错（消息以代码开头）：`no_card`、`sd_busy`（卡被别的请求占住超过 100 毫秒，过会儿再试）、`io_error`、`no_space`、`bad_path`、`too_large`、`is_dir`。
- 每次调用都在 200 毫秒回调时限里：实测读 64 KB 约 30–55 毫秒，写 64 KB 约 130–160 毫秒。一次回调别连写几个大块，用定时器分开。
- 卡可能被拔：读写前不必先 `sd.ready()`，直接调用、`pcall` 接 `no_card` 即可。

### 5.8 json

| 函数 | 说明 |
|---|---|
| `json.encode(v) -> s` | 转紧凑 JSON；抛错：函数、userdata、协程、带 `\0` 的字符串、非字符串非数字的键、嵌套超过 32 层（含循环引用） |
| `json.decode(s) -> v` | 解析；坏 JSON 抛 `json.decode: bad json at byte N` |
| `json.null` | JSON `null` 的 Lua 表示（轻量 userdata），encode 时转回 `null` |
| `json.object` | 解析出的空对象 `{}` 挂的元表（空数组 `[]` 没有）：要分清两者时写 `getmetatable(t) == json.object`（2026-12-02） |

转换规则（`app.emit`、`kv`、`app.on_message`、eval 结果同此）：

- 表的键恰好是 1..n 连续整数 → 数组；否则 → 对象，整数键转成十进制字符串。空表 → `{}`。
- 整数原样；浮点 NaN / 无穷 → `null`。超过 2^53 的整数会丢精度。
- 解析时整数值（绝对值 < 2^53）→ Lua 整数，其余 → 浮点。
- `null` → `json.null`（是真值，判断要写 `v == json.null`）。

### 5.9 hid

把设备当 USB 键盘鼠标用。清单 `perms` 里有 `"hid"` 的应用，启动时内核打开应用来源，停止时关闭（同时清掉还没发的动作、松开全部），不用 arm。

| 函数 | 说明 |
|---|---|
| `hid.tap(key, mods?)` | 按下再松开 |
| `hid.down(key, mods?)` | 按住 |
| `hid.up(key?)` | 松开 `key`；省略或 `"all"` 松开全部键 |
| `hid.text(s)` | 打字：ASCII 可打印字符与 `\n` `\t`，美式布局，最长 256 |
| `hid.move(dx, dy)` | 鼠标相对位移，各 ±2000 |
| `hid.click(btn?)` | 鼠标单击，`btn` 默认 `"left"` |
| `hid.press(btn)` / `hid.release(btn)` | 鼠标键按住 / 松开 |
| `hid.wheel(n)` | 竖滚轮格数，±127，向上为正；横向滚轮没有单独的函数，发一条时间线 WHEEL：`hid.play(string.pack("<I2BBbb", 0, 6, 0, 0, n))`（向右为正） |
| `hid.media(name)` | 多媒体键单击 |
| `hid.ready() -> bool` | 电脑已枚举且应用来源开着 |
| `hid.paused() -> bool` | 应用来源被急停暂停着（等人按 BOOT 恢复，或重启应用）；暂停时 `hid.*` 抛 `locked`、`hid.ready()` 为 `false`。没有 hid 权限时恒为 `false`。0.1.0 内核没有，兼容写 `local paused = hid.paused or function() return false end` |
| `hid.usb() -> string` | 这次开机的 USB 模式：`"hid"` 键盘鼠标、`"xinput"` 手柄、`"serial"` 串口（12-09）。不要 hid 权限。xinput 里 `hid.tap` 等键盘鼠标函数抛 `wrong_usb_mode`，手柄只经 `hid.play` 的手柄记录（op 11–15，见 docs/interfaces.md 第 8 节「时间线」）；hid 里手柄记录同样抛 `wrong_usb_mode`。0.1.2 及以前没有，兼容写 `local usb = hid.usb or function() return "hid" end` |
| `hid.clear() -> n` | 清掉本应用排着还没执行的 HID 项，把它正在变化的手柄片段（过渡、振荡）停在当前值；不松开、不上锁、不算急停。返回清掉几项（12-09；0.1.2 及以前没有，兼容写 `if hid.clear then hid.clear() end`）。宏播放器停下手柄宏时用：手柄记录是提前入队的，不清的话停下之后还会接着做 |
| `hid.wait(ms)` | 在队列里停 `ms` 毫秒（0–5000）再发后面的动作；本身立即返回 |
| `hid.play(s) -> n` | 把时间线 `s`（二进制字符串，见下）整批入队，返回条数 |
| `hid.busy() -> bool` | 队列里还有没发完的项（含主机经网络发的）或正在输出；没有 hid 权限时恒为 `false` |
| `hid.play_file(name, tag?) -> true` | 播应用卡目录里的时间线文件（6 字节记录首尾相接，≤ 16 MB），设备边读边送，不占应用内存；整文件校验在后台做 |
| `hid.play_status() -> t` | `{state=,path=,src=,records=,sent=,done=,duration_ms=,elapsed_ms=,why=,message=}`；`state`：`idle` `checking` `playing` `done` `stopped`；`sent` 已入队的条数，`done` 本次实际执行完的条数（同 `GET /v1/hid/play_file`） |
| `hid.play_stop()` | 停掉自己开播的文件：清掉还没发的、松开全部（不算急停） |

- 键名（不分大小写）：`A`–`Z`、`0`–`9`、`F1`–`F24`、`ENTER` `ESC` `BACKSPACE` `TAB` `SPACE` `MINUS` `EQUAL` `LBRACKET` `RBRACKET` `BACKSLASH` `SEMICOLON` `QUOTE` `GRAVE` `COMMA` `PERIOD` `SLASH` `CAPSLOCK` `PRINTSCREEN` `SCROLLLOCK` `PAUSE` `INSERT` `HOME` `PGUP` `DELETE` `END` `PGDN` `RIGHT` `LEFT` `DOWN` `UP` `NUMLOCK` `MENU`，以及 `LCTRL` `LSHIFT` `LALT` `LGUI` `RCTRL` `RSHIFT` `RALT` `RGUI`。
- `mods`：一个名字或名字数组，`ctrl` `shift` `alt` `gui`（左）与 `rctrl` `rshift` `ralt` `rgui`。
- 鼠标键：`left` `right` `middle` `back` `forward`。
- 多媒体：`volume_up` `volume_down` `mute` `play_pause` `next` `prev` `stop` `brightness_up` `brightness_down`。
- 动作入队即返回，按顺序发出（每帧间隔 ≥ 8 ms，打字每字符两帧）。动作之间要停顿用 `hid.wait`；要逐帧控制节奏（拟人轨迹、按键时长）用 `hid.play`。
- 被拒抛错：`locked`（应用来源没开：清单没有 hid，或急停后关了）、`not_mounted`（电脑没枚举、挂起或 serial 模式）、`queue_full`（队列 4096 项装不下整批；`text` 按字符计，时间线按记录计）、`bad_action: ...`（键名、修饰名、范围、时间线记录不对）。
- 急停：输出期间按 BOOT 会清队列、松开全部键并暂停应用来源，之后 `hid.paused()` 为 `true`、`hid.*` 抛 `locked`，状态栏显示「应用按键已暂停」。主机 `disarm` 也一样。
  恢复：人再按一下 BOOT（单击 / 双击 / 长按，不是急停的那一按）内核先恢复应用来源，再照常调 `button.on`，回调里马上能发；或重启应用。
  所以给人的提示写「长按 BOOT 约 1 秒恢复」：长按只恢复（应用别把 `long` 用作会发键的动作，不然恢复那一下就会发出去）；单击也能恢复，但应用同时收到这个 `click`（宏播放器会运行当前宏）。
  恢复不经应用：应用要在屏幕上跟着变（暂停时提示怎么恢复、恢复后撤掉），就用定时器看 `hid.paused()`，见 6.5。
- 自动测试只用 `F13`–`F24` 与净位移为零的鼠标动作。

```lua
button.on(function(ev)
  if ev == "click" and hid.ready() then hid.tap("F13", {"ctrl"}) end
end)
```

#### 卡上的大宏（`hid.play_file`）

几千条以上的时间线放卡上，不要读进 Lua 再 `hid.play`：`hid.play_file` 让设备自己从卡上边读边送进队列（一次读 4096 条，队列与缓冲约 8 千条在手），节奏与 `hid.play` 一样准（实测 9,840 条、中途有 1 MB 上传抢卡，误差 p95 0.9 ms）。

- 同一时间只播一个文件，再开抛 `busy`；自己的 `hid.*` 动作照常可以插进来。
- 停下的原因看 `hid.play_status().why`：`stop`（`hid.play_stop()`）、`flushed`（急停、应用停止）、`sd_read`（读卡出错、卡被拔）、`file_changed`（播放中文件被改）、`bad_action`（校验不过，`message` 写第几条）。
- 进度：`sent` 是已入队的条数，`done` 是这次播放实际执行完的条数（只算播放自己入队的记录，封顶 `records`；被清掉的不算，播放期间应用自己另发的 `hid.*` 也不算）。
- 应用停止时内核关应用来源、清队列，正在播的文件随之停下。

```lua
-- 主机先：stick sd put combo.tl /stick/data/<id>/combo.tl
button.on(function(ev)
  if ev ~= "click" or not hid.ready() then return end
  local s = hid.play_status()
  if s.state == "playing" or s.state == "checking" then hid.play_stop() else hid.play_file("combo.tl") end
end)
```

#### 时间线（`hid.play`）

时间线是一串 6 字节记录，与主机 `POST /v1/hid/timeline` 同一格式、同一个执行器（完整定义见 docs/interfaces.md 第 8 节「时间线」）。每条用 `string.pack("<I2BBbb", dt, op, a, b, c)` 拼：

| 字段 | 类型 | 含义 |
|---|---|---|
| `dt` | u16 | 上一项执行完后再等多少毫秒执行本条，0–5000；与上一帧至少隔 4 ms |
| `op` `a` `b` `c` | u8 u8 i8 i8 | 见下表；没用到的字段必须为 0 |

| op | 名 | 参数 |
|---|---|---|
| 0 | NOP | 只占时间 |
| 1 | KEY_DOWN | `a` 键盘用途码（如 `A` = 0x04，`F13` = 0x68，修饰键 0xE0–0xE7）；`b` 修饰位（按 u8 读） |
| 2 | KEY_UP | `a` 用途码；0 = 全部松开 |
| 3 | MOVE | `b` dx、`c` dy（±127） |
| 4 / 5 | BTN_DOWN / BTN_UP | `a` 鼠标键位：1 左、2 右、4 中、8 后退、16 前进 |
| 6 | WHEEL | `b` 竖向、`c` 横向（±127，向上 / 向右为正） |
| 7 | RELEASE_ALL | 松开所有键、鼠标键与多媒体键 |
| 8 | CONSUMER | 多媒体用途码 = `a` + `b`（按 u8 读）× 256，0–0x3FF；按住直到下一条 CONSUMER，0 = 松开（如音量加 0xE9：`string.pack("<I2BBbb", 0, 8, 0xE9, 0, 0)`） |
| 9 / 10 | ABS_X / MOVETO | 绝对指针：X、Y 各 0–32767，编码同 CONSUMER（`a` 低 8 位、`b` 高 8 位）；ABS_X 不发帧，MOVETO 发一帧。只映射到电脑的主显示器 |

- 一批 1–4096 条，长度必须是 6 的倍数。先整批校验，有一条不合法就整批不入队，抛 `bad_action: record N: <原因>`（N 从 1 起）。
- 闸门、急停、错误码与其它 `hid.*` 相同；按下的键和鼠标键要在时间线里自己松开（或最后加一条 RELEASE_ALL）。用途码表见 `host/stick/hidtl.py`。
- 应用停止、出错或被替换时，内核清掉队列里本应用的项并松开全部，不会留下按住的键。
- `b` `c` 超出 ±127 时 `string.pack` 自己就会抛错（`integer overflow`）。

为什么不用定时器逐帧调 `hid.move`：Lua 任务优先级低于 HID 输出任务、和界面任务轮流，回调串行执行，一次界面重绘或别的回调就能把下一帧推迟几到几十毫秒，轨迹忽快忽慢；每次回调还受 200 ms 限制。时间线一次交给内核，由 HID 输出任务按 `dt` 逐帧执行，精度约 1 ms，Lua 这边立即返回。

先快后慢地右移约 300 像素，停顿后左键单击：

```lua
local REC = "<I2BBbb"                  -- dt, op, a, b, c
local MOVE, BTN_DOWN, BTN_UP, LEFT = 3, 4, 5, 1

local function swipe(t, total, frames)
  local done, dt = 0, 0
  for i = 1, frames do
    dt = dt + 8
    local p = 1 - (1 - i / frames) ^ 2  -- ease-out：前段步子大（15 像素/帧），后段渐小
    local x = math.floor(total * p + 0.5)
    if x > done then                    -- 位移为 0 的帧不发，时间并到下一帧
      t[#t + 1] = string.pack(REC, dt, MOVE, 0, x - done, 0)
      done, dt = x, 0
    end
  end
end

local t = {}
swipe(t, 300, 40)                                         -- 40 帧 × 8 ms
t[#t + 1] = string.pack(REC, 150, BTN_DOWN, LEFT, 0, 0)  -- 停 150 ms 后按下
t[#t + 1] = string.pack(REC, 80, BTN_UP, LEFT, 0, 0)     -- 按住 80 ms 松开
local tl = table.concat(t)

button.on(function(ev)
  if ev == "click" and hid.ready() and not hid.busy() then
    print("queued", hid.play(tl))     -- queued 41
  end
end)
```

### 5.10 ui

应用区是 320×148 的根对象（状态栏下方），坐标原点在它的左上角。界面用 LVGL 9 的对象，绑定是薄封装。

#### 创建与全局函数

| 函数 | 说明 |
|---|---|
| `ui.root()` | 应用区根对象；只读（不能 `set`、`anim`、`delete`），能 `get`、`children`、当父对象 |
| `ui.clear()` | 删掉应用区全部子对象 |
| `ui.box(parent?, props?)` | 矩形容器：默认透明、无边框、不滚动 |
| `ui.label(parent?, props?)` | 文字：默认 24 号、白色、宽度随内容 |
| `ui.bar(parent?, props?)` | 进度条：默认范围 0–100、轨道 `0x303030`、指示条 `0x4A90E2` |
| `ui.arc(parent?, props?)` | 圆弧进度：默认范围 0–100、线宽 8、轨道 `0x303030`、指示 `0x4A90E2`、无旋钮 |
| `ui.line(parent?, props?)` | 折线：默认白色、线宽 2 |
| `ui.qr(parent?, props?)` | 二维码：默认边长 100、黑码白底 |
| `ui.image(parent?, props?)` | 图片：`src` 是应用目录里的 LVGL 9 二进制图 |

`parent` 省略或 `nil` 时挂在根对象上；也可以直接写 `ui.label({text = "hi"})`。返回对象。

#### 对象方法

| 方法 | 说明 |
|---|---|
| `obj:set(props) -> obj` | 改属性，没写的不动；返回自己 |
| `obj:get(name)` | 读：`x` `y` `w` `h`（相对父对象的实际位置与尺寸，已算布局）、`hidden`、`opa`、`text`（label、qr）、`value` `min` `max`（bar、arc）、`type`（`"label"` 等） |
| `obj:delete()` | 删除对象及其子对象 |
| `obj:children() -> {obj,...}` | 子对象数组（按创建顺序） |
| `obj:anim(name, to, ms, ease?)` | 数值属性动画，见下 |

对象删了（`obj:delete()`、`ui.clear()`、父对象被删）以后再调用它的任何方法，抛 `deleted object`。`tostring(obj)` 得 `"ui.label: 0x.."` 或 `"ui.label (deleted)"`。

#### 属性

| 属性 | 适用 | 值 |
|---|---|---|
| `x` `y` | 全部 | 整数像素，±10000；有 `align` 时是相对对齐点的偏移 |
| `w` `h` | 全部 | 整数 0–10000、`"content"`（随内容）或 `"N%"`（父对象的百分比，0–1000） |
| `align` | 全部 | `top_left`（默认） `top_mid` `top_right` `left_mid` `center` `right_mid` `bottom_left` `bottom_mid` `bottom_right`，相对父对象 |
| `hidden` | 全部 | 布尔 |
| `bg` | 全部 | 背景色 `0xRRGGBB`；写 `bg` 而背景原来全透明、又没写 `bg_opa` 时，自动设为不透明。qr 的 `bg` 是浅色（底色） |
| `bg_opa` | 全部 | 背景不透明度 0–255 |
| `border` | 全部 | 边框宽 0–100 |
| `border_color` | 全部 | 边框色 |
| `radius` | 全部 | 圆角 0–1000（大于半边长就是胶囊 / 圆） |
| `pad` | 全部 | 四边内边距 0–1000 |
| `opa` | 全部 | 整体不透明度 0–255（含子对象） |
| `text` | label qr | 字符串（数字自动转字符串）；label ≤ 4096 字节，qr ≤ 1024 字节 |
| `color` | label bar arc line qr | label 文字色；bar、arc 指示色；line 线色；qr 深色（码色） |
| `font` | label | `20` `24` `32` `48`（字号，见「字体与中文」） |
| `text_align` | label | `left` `center` `right`（要给 label 定宽才看得出） |
| `long` | label | 超长处理：`wrap` 换行（默认）、`dot` 末尾省略号、`scroll` 来回滚动、`clip` 截断；要给 label 定宽 |
| `value` `min` `max` | bar arc | 整数；`min` / `max` 只写一个时另一个保持 |
| `start_angle` `end_angle` | arc | 轨道起止角度（度，0 在 3 点钟方向，顺时针），默认 135 到 45 |
| `width` | arc line | 线宽 0–200 |
| `points` | line | `{{x,y},{x,y},...}`，2–256 个点，坐标相对 line 对象 |
| `size` | qr | 边长 10–320 |
| `src` | image | 应用目录里的文件名，如 `"icon.bin"`；`"sd:<名字>"` 从应用卡目录读，如 `"sd:frames/001.bin"` |

不认识的属性名、不适用于该类型的属性、类型或范围不对，都抛错并指明属性名，如 `ui.label: property 'value' is not supported`、`ui.bar: property 'w' expects 0..10000, "content" or "N%"`。

#### 动画

`obj:anim(name, to, ms, ease?)`：从当前值匀速或缓动到 `to`，在 LVGL 任务里跑，不占回调时间。

- `name`：`x` `y` `w` `h` `opa` `value`（`value` 只对 bar、arc）。
- `ms`：0–60000；`0` 立即跳到 `to`（同时取消这项正在跑的动画）。
- `ease`：`"linear"`、`"out"`（默认，先快后慢）、`"in_out"`。
- 同一对象同一属性再调用会替换前一个动画。对象删了动画自动停。
- `x` `y` 动画改的是偏移（与 `set` 的 `x` `y` 同义）。

```lua
local dot = ui.box({w = 12, h = 12, radius = 6, bg = 0xE0B860, align = "left_mid"})
dot:anim("x", 300, 800, "in_out")
```

#### 图片

- 格式：LVGL 9 二进制图（`lv_image_header_t` 12 字节头 + 像素），不压缩。推荐 RGB565（`LV_COLOR_FORMAT_RGB565`）或带透明的 ARGB8888。用 LVGL 官方 `LVGLImage.py`（`--ofmt BIN --cf RGB565`）或 lv_img_conv 生成。
- 单张 ≤ 1 MB，整张读进 PSRAM，计入应用 2 MB 内存。
- 头不对、压缩图、数据不够，抛 `ui.image: '<文件>': <原因>`。

#### 字体与中文

- 字号四档：`20` 次要（标签、提示）、`24` 正文（label 默认）、`32` 标题与关键值、`48` 大数字。别的值抛错。
- 内置字体只含 ASCII 和系统界面用到的字；48 号内置只有数字与 `: % . - + /` 空格。完整字库是一份 TrueType 文件 `/fs/fonts/cjk.ttf`（GB2312 一二级汉字 + ASCII + 常用全角标点，约 2 MB），开机读进 PSRAM，四档都从它渲染，补内置没有的字；用 `stick fonts push` 推，重启生效。没推字库时，内置没有的字显示成方框；开机后字库载入前的一两秒也是这样，载入后自动重排。
- 比 48 号更大的字只能拼：七段数码管用 `ui.box` 拼（见 `apps/clock`），或用图片。

#### 排版要点

- 应用区 320×148。屏幕顶上 24 px 是系统状态栏，应用画不到那里。
- 行高约为字号的 1.2 倍：20 号约 24 px，24 号约 29 px，32 号约 38 px，48 号约 57 px。中文每字宽等于字号，数字与字母约为字号的 0.55 倍。
- 一臂远看：主数值用 48（或更大的拼字），标题 24–32，说明文字不小于 20。
- 一次回调里别创建几百个对象（200 ms 限时）；数量多时分几次 `timer.after(0, ...)` 建。
- 改文本、颜色比删了重建便宜。
- 绑定内部持屏幕锁，动画与刷新在另一个任务里，回调返回后才刷屏。

### 5.11 monitor

设监视页显示的状态（docs/interfaces.md 第 8 节「监视页」）。不需要权限，只改屏幕；应用停止时自动清掉自己设的。
设了状态监视页就显示（盖住应用区），左边由系统画电脑正在收到的键盘 / 鼠标输入；`monitor.clear()` 后回到应用自己的界面。

| 函数 | 说明 |
|---|---|
| `monitor.set(t)` | 整体替换：`name`（状态栏名字，≤ 48 字节）、`mode`（徽章，如 `"LOOP"` `"单次"`，≤ 12）、`source`（≤ 24）、`state`（`"ready"` 默认、`"running"`、`"done"`、`"stopped"`、`"error"`）、`title`（大字，≤ 48，省略按 state）、`line1` `line2`（≤ 48，省略留空）、`progress`（0–100，省略不画）。不认识的字段、超长、越界抛错。不过期（主机的 `ttl_s` 规则不适用） |
| `monitor.clear()` | 清掉（只清自己设的） |
| `monitor.visible() -> bool` | 监视页正在显示 |

- 字符串按 UTF-8 字节算长度；数字自动转字符串。
- state 为 `"stopped"` / `"error"` 时整页显示红色停止面板，`line1` / `line2` 写在框下面（如停在哪一步、怎么重新开始）。
- state 为 `"done"` 时用成功色画「完成」（就绪的排法，圆换成绿色对勾），不是停止面板：一遍跑完、结果正常时用它。
- 谁后设谁覆盖：主机 `POST /v1/monitor` 覆盖了应用设的之后，应用停止时不清它（那是主机的，按它的 `ttl_s` 到期）；应用设的被覆盖后不会恢复，要显示就再 `monitor.set`。主机 `{"clear":true}` 会清掉应用设的。
- 不给 `line2` 就留空；输入回显的「等待按键」占位只在实时控制（没有应用或主机设的状态）时出现。
- 宏的写法：每步 `hid.*` 之后更新一次，例：

```lua
monitor.set{name = "自动填单", mode = "LOOP", source = "Lua", state = "running",
            line1 = "第 " .. round .. " 轮", line2 = i .. "/" .. #steps .. " " .. steps[i].name,
            progress = i * 100 // #steps}
```

## 6. 示例

### BOOT 宏（单次 / LOOP 开关）

```lua
-- 单击 = 运行（单次跑一遍 / LOOP 开）；运行中单击 = 停止并复位；双击 = 换模式；长按 = 回就绪
local steps = {{"打开", "F13"}, {"选择", "F14"}, {"输入", "F15"}, {"保存", "F16"}}
local mode, state, round, i, t = "single", "ready", 0, 0, nil

local function show(l1, l2)
  monitor.set{name = "按键宏", mode = mode == "loop" and "LOOP" or "单次", source = "Lua", state = state,
              line1 = l1 or "", line2 = l2 or "", progress = state == "running" and i * 100 // #steps or nil}
end

local function tick()
  i = i + 1
  if i > #steps then
    if mode == "single" then t:cancel(); t = nil; state = "ready"; i = 0; show(#steps .. " 步", "单击运行"); return end
    i, round = 1, round + 1
  end
  if not pcall(hid.tap, steps[i][2]) then t:cancel(); t = nil; state = "stopped"; show("hid 已上锁"); return end
  show(mode == "loop" and ("第 " .. round .. " 轮") or "单次", i .. "/" .. #steps .. " " .. steps[i][1])
end

button.on(function(ev, stop)
  if ev == "click" and state == "running" then      -- 运行中：停止并复位（急停那一按也走这里）
    if t then t:cancel(); t = nil end
    pcall(hid.up, "all")
    state = "stopped"
    show("停在第 " .. round .. " 轮 " .. i .. "/" .. #steps, "再单击从第 1 步开始")
  elseif ev == "click" then                         -- 空闲 / 已停止：从第 1 步开始
    round, i, state = 1, 0, "running"
    t = timer.every(400, tick)
    tick()
  elseif ev == "double" and state ~= "running" then
    mode = mode == "single" and "loop" or "single"; state = "ready"; show(#steps .. " 步", "单击运行")
  elseif ev == "long" and state ~= "running" then
    state = "ready"; show(#steps .. " 步", "单击运行")
  end
end)
show(#steps .. " 步", "单击运行")
```


### 6.1 计数器（apps/hello）

标签 + 计数，按 BOOT 加一，存 kv，`app.emit` 报主机，`app.on_message` 收 `{"count":n}` 改计数。见 `apps/hello/main.lua`。

### 6.2 时钟（apps/clock）

七段大字 HH:MM（28 个 `ui.box`）+ 日期 + 秒进度条（`bar:anim`），没校时显示「未校时」。见 `apps/clock/main.lua`。

### 6.3 拆模块

```lua
-- util.lua
local M = {}
function M.pad2(n) return string.format("%02d", n) end
return M

-- main.lua
local util = require("util")
print(util.pad2(7))   -- 07
```

### 6.4 设置持久化

```lua
local cfg = kv.get("cfg") or {theme = "dark", step = 1}
app.on_message(function(d)
  if d.cfg then cfg = d.cfg; kv.set("cfg", cfg) end
end)
```

### 6.5 宏播放器（apps/macro）

播宏 JSON（格式见 `web/spec/macro.schema.json`、docs/web.md 第 7 节）的正式应用，`perms` 有 `hid`。宏文件放 `fs` 的应用目录（`/fs/data/macro/<宏名>.json`）或卡上（`/sd/stick/data/macro/<宏名>.json`），主机用 `stick macro put` 传，网页也能编辑。

```
stick push apps/macro                 # 装上并启动
stick macro put 填单.json              # 校验后传到设备（--sd 传卡上）
stick macro select 填单                # 设为当前宏；之后单击 BOOT 跑一遍，运行中单击停止并复位，双击换下一个
stick macro run                        # 主机让它跑（会真的按键）；stick macro run 别的宏 = 试运行一遍
stick msg '{"cmd":"run","name":"填单","rounds":3}'  # 试跑 3 轮就停（loop 宏试跑用）
stick msg '{"cmd":"plan","name":"填单"}'  # 演练：只载入、检查，报步数、估计用时与前几步会调的 hid.*，不发 HID
stick monitor / stick events -f        # 第几轮第几步、started / step / done / stopped / error 事件
```

写法上值得照搬的几点（细节见 `apps/macro/main.lua`）：

- **一次回调只走一步**：`pump` 先看 `hid.busy()`，队列没空就 `timer.after(10, pump)` 再看；空了才执行下一步并按步骤要等的毫秒数 `timer.after(ms, pump)`。等待不进 HID 队列，停止只要取消定时器再 `hid.up("all")`，最多再执行完当前这一步（打字按 16 个字符一批入队；`hid.text` 一次最多 256，宏的 `text` 最长 1000 也照此拆开发）。整轮拼成时间线 `hid.play` 节奏更准，但 Lua 清不掉自己已入队的项，只有急停停得下来。
- **载入时查完、规范化**：每步只能有一种动作、不认识的字段报错（`key` / `type` / `scroll` 报出该改成什么），键名转大写、修饰名 / 鼠标键 / 多媒体键转小写，执行时不再查。顶层只查 `mode` `steps` 与不许有的 `v`，`name` `author` `rev` `note` 不查（文件名才是宏名）。
- **演练用假的 hid**：`exec` 经 `r.hid` 发动作，`plan` 换成把调用记成字符串的表，走的是同一段执行代码。
- **repeat 不展开**：用一个栈 `{steps, i, left}` 逐个取叶子步骤，几十万步的宏也只占几个表；展开后的总步数载入时算一次，给进度用。
- **急停**：回调的 `stop` 为真时只停止并复位，这一按后面的 `up`、`click` 也带 `stop`，都不当单击处理。
- **暂停与恢复**：急停后 `hid.paused()` 为真。空闲页第二行换成「长按 BOOT 恢复」（`sys.lang()` 为 `en` 时 "Hold BOOT to resume"），出错停下时标题是「按键已暂停」/ "Keys paused"；主机这时让它跑回 `error` 事件「应用按键已被急停暂停：长按 BOOT 约 1 秒恢复，或 stick_start macro 重启播放器」。主机急停、长按恢复都不经应用回调，所以 `timer.every(500, refresh)` 半秒看一次 `hid.paused()`，变了就重画。长按不绑任何动作，正好只恢复；单击恢复的同时照常运行当前宏。
- **发了多少键**：真跑时 `r.hid` 是包了一层的 `hid`，每次调用把这一步入队的动作数记进 `pending`，等队列发空（下一步之前，或停下时）再并进 `sent`；这时 `hid.paused()` 为真说明被急停清掉了，不算。`done` / `stopped` / `error` 事件带 `sent_keys`，口径见 docs/web.md 第 7 节。
- **轮数**：消息 `run` 带 `rounds`（1–20）时跑满就停，不管宏是 once 还是 loop；`where_text` 显示「第 r/R 轮」。
- **绝对位置**：百分比换成 0–32767，`string.pack("<I2BBbb", 0, 9, x & 0xFF, x >> 8, 0) .. string.pack("<I2BBbb", 0, 10, y & 0xFF, y >> 8, 0)` 交给 `hid.play`（ABS_X + MOVETO）。
- **监视页的长度上限按字节**：宏名、label 有中文时先按 UTF-8 截断（不切开汉字）再 `monitor.set`，否则超长抛错。
- **卡可能被拔**：当前宏在卡上时把原文存进 `kv`，`sd.read` 失败就用这份。
- **给主机与网页看的文件用 `_` 开头**：`fs.*` 不收 `.` 开头的名字，`_` 可以。播放器把当前宏写进 `_current.json`，列宏时跳过 `_` 开头的文件与 `kv.json`，宏名也不许以 `_` 开头。

## 7. 常见错误

| 错误信息 | 原因 |
|---|---|
| `main.lua:12: timeout` | 顶层超过 1000 ms 或回调超过 200 ms：有死循环，或一次做太多 |
| `not enough memory` | 应用内存到 2 MB；看 `sys.heap().app` |
| `deleted object` | 用了已删的 ui 对象（`ui.clear()` 会删全部） |
| `ui.label: unknown property 'colour'` | 属性名写错 |
| `ui.root() is read-only` | 对根对象 `set` / `anim` |
| `locked` | hid 应用来源没开：清单 `perms` 没有 `"hid"`，或急停过（`hid.paused()` 为真；人长按 BOOT 约 1 秒恢复，或重启应用） |
| `not_mounted` | 电脑没认到 HID |
| `bad_action: timeline length 10 is not a multiple of 6` | 时间线记录没按 `"<I2BBbb"` 打包（每条必须正好 6 字节） |
| `bad_action: record 3: ...` | 时间线第 3 条不合法：`op` 不认识、`dt` 超 5000、没用到的字段不为 0 等 |
| `too many timers (max 32)` | 定时器没取消，越建越多 |
| `require 'x': cannot read x.lua (not found)` | 模块文件不在应用目录 |
| `json.encode: cannot encode function` | 往 `emit` / `kv` / `json.encode` 里传了函数 |
| `attempt to index a nil value (global 'ui')` | 在没有应用的 eval 临时状态里用了 `ui` 等应用模块 |
