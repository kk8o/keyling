# HID 共用租约（主机侧，2026-12-05）

几个程序在同一台电脑上共用一台键灵发键（例：软件层 SDK 的 `run_plan` 点界面，同时无限工坊的本机扩展 pathdrive 按住 W 走路），靠的是主机上的一层「借用登记」：`host/stick/hidshare.py`。设备与接口不改。

## 1. 为什么要这一层

设备的网络来源只有一份租约，不认持有者（interfaces.md 第 8 节「定位与闸门」）：

- `POST /v1/hid/arm` 把剩余时间**改成**新值：后来者可能把别人的长租约缩短。
- `POST /v1/hid/lock`（正常收尾）松开**全部**键并上锁：别人按着的键也松了，它再发就 403 `hid_locked`。
- 按着键 30 秒没有新动作或续期，设备按「按着键空等」处理（`idle`），同样松开、上锁。

实际出过的循环：SDK 每次 `run_plan` 结束都 `lock`；pathdrive 按着 W，下一次发键 403，自己重新 arm 再发；Agent 接着又调 `run_plan`，又被 `lock`……W 被反复松开，pathdrive 的「W 按着」状态也和设备对不上。pathdrive 还会在人按 BOOT 急停之后自动重新 arm，把急停悄悄盖掉。

谁持有租约是主机之间的协调，不进固件（固件只管准时执行与停下松手，interfaces.md「定位与闸门」）。

## 2. 规则

| 动作 | 做什么 |
|---|---|
| 借用 `acquire(秒)` | 在登记目录写一条自己的登记，再确保设备租约剩余 ≥ 要的秒数：只在不够时 arm，且取 `max(要的, 剩余)`，**只延长、不缩短** |
| 续期 `renew()` | 刷新登记；自己按着键时一定续设备租约（防 `idle`），否则剩余不到一半才续；默认后台线程每 10 秒一次 |
| 发键 `send(动作)` | 同 `POST /v1/hid`，并记下自己按住的键（`down` / `up` / `press` / `release`，`down` 的 `mods` 也算） |
| 归还 `release()` | 删自己的登记。还有别的活着的持有者：只松开**自己**按住的键（JSON `up` / `release`），**不上锁**；只剩自己：正常上锁（`POST /v1/hid/lock`） |

设备那边被停下时：

| 设备的 `stopped.why` / 情况 | 处理 |
|---|---|
| `boot`、`host`（disarm）、`usb`：急停 | **不自动重拿**。删登记、清空按住表、调 `on_lost`，之后 `send` 一律报 `hid_stopped`，要调用方显式再 `acquire`。人按了急停，程序不能悄悄接着按键 |
| `lease`、`idle`，或没走登记的程序 `lock` | 发键遇到 403 `hid_locked` 时重拿一次租约再发，结果带 `relocked`（原因），调 `on_lost`，按住表清空（设备已松开全部），调用方按自己的状态重新按下 |
| 设备还解锁着，但自己按着的键全没了（别人发了 RELEASE_ALL） | 续期时发现，调 `on_lost("released")` |
| 10 秒内被外部上锁或松开超过 3 次 | 报 `hid_contended`，不再重拿：有程序没走共用租约在反复上锁，用 `stick hid-holds` 看谁在用 |

急停（BOOT、`disarm`）仍然是全局的：一按全停，所有持有者都要重新借用。SDK 执行中出错时发的 RELEASE_ALL、巡检不满足时的急停也照旧是全局的（安全优先），别的持有者会收到 `on_lost`。

## 3. 登记

- 目录：`~/.esp-stick/holds/<设备编号>/`（环境变量 `STICK_HOLDS` 改根目录，测试用）。在仓库里跑和从设备装的安装包、第三方单文件都用这个位置，所以能互相看见。
- 一个持有者一个 JSON：`{"v":1,"holder","pid","token","since","until","held"}`，文件名 `<holder>-<token>.json`。所有增删在同目录 `.lock` 文件锁里做（Windows `msvcrt.locking`，其它 `fcntl.flock`），「删登记 → 看还有没有别人 → 上锁」与别人的「登记 → arm」不会交错。
- 活着 = 进程还在 **且** `until` 过期不超过 5 秒。进程被杀、断电留下的登记自动不算，下次有人借用或归还时顺手删掉。
- 设备编号：本包里取 `GET /v1/info` 的 `id`；第三方用配对文件时取配对文件里的编号。同一台设备换 IP、用名字或 IP 访问，登记都在同一个目录。

## 4. 用法

### 本包（Python，已装 `stick`）

```python
from stick.client import Client
from stick.hidshare import SharedHid

hid = SharedHid("my-tool", Client(url, key), on_lost=lambda why: print("被松开：", why))
with hid.borrow(60):                  # acquire(60) … release()
    hid.send([{"down": "W"}])
    ...
    hid.send([{"up": "W"}])
```

软件层 SDK 的会话已经走这一层（持有者名 `stick-sdk`，`keepalive=False`，执行器自己续期并顺手 `touch` 登记）：执行时借用，`close()` 归还；还有别人在用时 `last_lock` 是 `{"ok": true, "locked": false, "others": [...]}`，不上锁。

### 第三方程序（单文件）

`host/stick/hidshare.py` 只用标准库、没有相对导入（`host/tests/test_hidshare.py` 会查），可以原样复制进别的项目。它自带最小的签名客户端 `HttpTransport`，读配对文件取密钥：

```python
from hidshare import SharedHid        # 复制来的单文件

hid = SharedHid.from_devices(
    "pathdrive",                       # 持有者名：1–32 个 [A-Za-z0-9_.:-]
    url="http://192.168.4.41",         # 省略用配对文件里的 last_ip
    on_lost=on_lost)                   # 自己按着的键被别人松掉时调（why：lock lease idle released boot host usb）
hid.acquire(60)                        # 开始干活时借用一次；后台每 10 秒自动续
hid.send([{"down": "W"}])              # 遇到 hid_locked 自己重拿一次，不用再写重试
...
hid.release()                          # 停下时归还：别人还在用就只松开自己的 W
```

配对文件默认 `~/.esp-stick/secrets/devices.json`（`STICK_DEVICES` 可改，也可传 `devices_file`）；只配对了一台时 `device` 可省。

改造现有的裸 HTTP 发键代码（以 pathdrive 为例）：

| 原来 | 改成 |
|---|---|
| 自己签名、`_armed_until` 本地估租约、每次发键前 `arm 60` | `acquire(60)` 一次，后台续期 |
| 403 时把 `_armed_until` 清零重试 | 删掉：`send` 自己处理；急停报 `hid_stopped`，**不要**再自动 arm |
| 本地 `_w_held` 记 W 按着 | 保留，但在 `on_lost` 里置为 `False`，下一轮同步时重新按下 |
| 停止时 `{"up":"all"}` | `release()`（别人还在用时只松自己的键；只剩自己才上锁） |

`hid_stopped` 时应提示用户：急停之后要人确认再继续（例如重新点「开始」），由界面调 `acquire`。

### 看谁在用

`stick hid-holds`（MCP `stick_hid_holds`）：列出本机登记借用这台设备的程序、进程号、登记剩余秒数与按着的键，以及设备此刻是否解锁。只读。

## 5. 不管的事

- 没走登记的程序（旧版本、网页、手敲 `stick hid-lock`、MCP `stick_hid_lock`）照样能上锁：`hid-lock` 是人或 Agent 明确的收尾动作，不拦。共用租约只保证走了登记的程序互不打扰，被外部上锁时恢复一次、反复时报 `hid_contended`。
- 键盘只有一个：两个持有者同时按键，按键会交错打进同一个前台窗口。谁什么时候按由上层安排，这一层不排队、不仲裁。
- 只协调同一台电脑上的程序（登记在本机目录）。设备同时被另一台电脑使用时，那台的程序看不到这里的登记。
- 时间线（`POST /v1/hid/timeline`）不经 `send`，按住表不跟踪：用时间线的调用方（如 SDK）自己保证按下的键在时间线里松开。
