# HID 共用租约（协议 2，主机侧，2026-12-05）

同一台电脑上任意几个程序共用一台键灵发键：谁都不把别人踢掉、不缩短别人的租约、不留下卡住的键，人按的急停照样一按全停。协议是**一个登记目录加六条规则**，与语言无关；`host/stick/hidshare.py` 是 Python 参考实现（只用标准库，可整文件复制），登记格式 `docs/hid-share.schema.json`。设备与接口不改。

## 1. 为什么在主机侧

设备的网络来源只有一份租约，不认持有者（interfaces.md 第 8 节「定位与闸门」）：

- `POST /v1/hid/arm` 把剩余时间**改成**新值：后来者可能把别人的长租约缩短。
- `POST /v1/hid/lock` 松开**全部**键并上锁：别人按着的键也松了，它再发就 403 `hid_locked`。
- 按着键 30 秒没有新动作或续期，设备按「按着键空等」处理（`idle`），同样松开、上锁。

出过的循环：SDK 每次 `run_plan` 收尾都 `lock`；无限工坊本机扩展 pathdrive 按着 W 走路，下一次发键 403，自己重新 arm；Agent 接着又调 `run_plan`……W 被反复松开。pathdrive 还在 BOOT 急停后自动重新 arm，把急停盖掉。

谁持有、谁按着什么，是主机上程序之间的事：固件只管准时执行与「主机没了也停下松手」（interfaces.md「定位与闸门」），持有者身份放进固件也挡不住同一把密钥的别的程序，所以放在主机侧，用一个本机目录协调。

## 2. 登记目录

```
<根>/<设备编号>/<holder>-<token>.json    一个持有者一份登记
<根>/<设备编号>/.lock                     互斥
根 = 环境变量 STICK_HOLDS，否则 ~/.esp-stick/holds
```

- **设备编号**：`GET /v1/info` 的 `id`（不要鉴权），或配对文件 `devices.json` 里的键。同一台设备换 IP、用名字或 IP 访问，都落在同一个目录；不是 `[A-Za-z0-9_.-]` 的字符换成 `_`。
- **登记**（`docs/hid-share.schema.json`）：

  ```json
  {"v": 2, "holder": "pathdrive", "token": "3f9a0c1e2b4d", "pid": 12345, "mode": "shared",
   "since": 1764900000.0, "until": 1764900060.0, "held": {"keys": [26], "buttons": 0}}
  ```

  | 字段 | 说明 |
  |---|---|
  | `holder` | 持有者名，1–32 个 `[A-Za-z0-9_.-]`，`stick hid-holds` 显示它 |
  | `token` | 同名持有者里区分实例；一次性进程（命令行）用固定值，下一次调用接上 |
  | `pid` | 进程号，进程没了登记就不算；一次性进程填 `null`，只按 `until` 过期 |
  | `mode` | `shared`，或 `exclusive`（独占：在时别人借不到，有别人在借时也借不到） |
  | `until` | 登记有效到（Unix 秒）；过了 5 秒还没续就算不在了 |
  | `held` | 自己按住、还没松开的：键盘用途码与鼠标键位，格式同设备 `GET /v1/hid` 的 `held` |

  写登记：先写临时文件再改名（原子替换）。多余字段允许，读的人不认识就忽略。
- **活着** = `now ≤ until + 5` 且（`pid` 为 `null` 或进程还在）。
- **互斥**：独占创建 `.lock`（`O_CREAT|O_EXCL`；Node `fs.openSync(p, "wx")`、Go `os.O_EXCL`、.NET `FileMode.CreateNew`、Rust `create_new`），做完删掉。存在超过 30 秒的当残留删掉重来。互斥里最多一个 HTTP 请求。

## 3. 六条规则

| # | 时机 | 做什么 |
|---|---|---|
| 1 | 借用 | 互斥内：收尸（规则 5）；有别人在、且任一方是 `exclusive` → `busy`（可等）；否则写登记。之后查 `GET /v1/hid`：剩余 < 要的秒数才 arm，取 `max(要的, 剩余)`——**只延长、不缩短** |
| 2 | 续期（约每 10 秒） | 刷新 `until`；互斥内收尸；自己按着键时一定续设备租约（防 `idle`），否则剩余不到一半才续，同样只延长 |
| 3 | 发键 | 发成功后把按住表写回登记（`down` / `up` / `press` / `release`，时间线的 KEY_DOWN / KEY_UP / BTN_DOWN / BTN_UP / RELEASE_ALL；`down` 的 `mods` 是那一帧的修饰位，不算按住） |
| 4 | 归还 | 互斥内：删自己的登记、收尸；还有活着的持有者 → 只松开**自己**按住、且别人没按着的键（时间线 `KEY_UP` 逐键、`BTN_UP`），**不上锁**；只剩自己 → `POST /v1/hid/lock` |
| 5 | 收尸 | 删掉不活着的登记；它登记里还按着的键（扣掉活着的人也按着的），设备还解锁着就由收尸的人松开。否则别人一直续期，死掉那个按下的键会一直按着 |
| 6 | 被停下 | 发键遇到 403 `hid_locked` 先查 `GET /v1/hid`：`stopped.why` 是 `boot` / `host` / `usb`（急停）→ **不自动重拿**，删登记，要显式重新借用；是 `lease` / `idle`，或 `stopped` 没变（别人 `lock`）→ 按住表清空、通知调用方，可重拿一次再发；10 秒内超过 3 次 → `hid_contended`，不再重拿。续期时发现自己按着的键不在设备的 `held` 里 → 同样通知（`released`） |

时间线里的 `RELEASE_ALL`（如 SDK 计划收尾的保险）同样会松开别人的键：有别的持有者时，发之前换成只松自己按住、别人没按着的（参考实现 `polite()`，第一条沿用原来的 `dt`，没东西可松时换成 NOP 保住间隔）。

急停（BOOT、`disarm`）永远是全局的：一按全停，所有持有者都要重新借用。时间线常常依赖前一段，被清掉后接着播后面的不安全，所以参考实现里时间线默认不自动重拿（`relock=False`），JSON 动作默认重拿。

## 4. 用法

### Python：本包

```python
from stick.client import Client
from stick.hidshare import SharedHid

hid = SharedHid("my-tool", Client(url, key), on_lost=lambda why: print("被松开：", why))
with hid.borrow(60):                  # acquire(60) … release()
    hid.send([{"down": "W"}])
    hid.send([{"up": "W"}])
```

| 参数 / 方法 | 说明 |
|---|---|
| `SharedHid(holder, transport, token=, pid=, mode=, keepalive=, keepalive_s=, relock=, on_lost=, lock_fn=)` | 传输层是鸭子类型：`hid()`、`hid_arm(s)`、`hid_lock()`、`hid_send(actions, tag)`、`hid_timeline(data, tag)`、`info()` |
| `acquire(秒, wait=0)` / `renew()` / `release(lock=True, force=False)` / `borrow(秒)` | 规则 1、2、4；`force` 有别人也上锁 |
| `send(动作)` / `timeline(字节)` / `note(actions=, timeline=)` | 规则 3；`note` 给自己另发的（如经 `ops.hid_send`）记账 |
| `attach()` | 一次性进程接上上次的登记（固定 `token`） |
| `held` / `held_names` / `holders()` / `lost` / `stopped` | 按住表、登记、被停下的次数、急停状态 |

已经接上的：软件层 SDK 的会话（持有者 `stick-sdk`；执行时借用、`close()` 归还，出错收尾有别人在时只松自己的键；`connect(share_mode="exclusive")` 独占）；主机工具的 `hid-arm`、`hid-send`、`hid-lock`（命令行持有者 `stick-cli`、MCP `stick-mcp`，固定 token、`pid` 为 `null`），见 host/README.md。

### Python：别的项目（单文件）

```python
from hidshare import SharedHid        # 复制来的 host/stick/hidshare.py

hid = SharedHid.from_devices("pathdrive", url="http://192.168.4.41", on_lost=on_lost)
hid.acquire(60)                        # 开始干活时借用；后台每 10 秒自动续
hid.send([{"down": "W"}])              # hid_locked 自己处理；急停报 hid_stopped
hid.release()                          # 别人还在用就只松开自己的 W
```

`from_devices` 读配对文件（默认 `~/.esp-stick/secrets/devices.json`，`STICK_DEVICES` 或 `devices_file` 可改），`url` 省略用记录的地址，只配对了一台时 `device` 可省。

改造现有的裸 HTTP 发键代码（以 pathdrive 为例）：

| 原来 | 改成 |
|---|---|
| 自己签名、本地估租约、每次发键前 `arm 60` | `acquire(60)` 一次，后台续期 |
| 403 时清零重试 | 删掉：`send` 处理；急停报 `hid_stopped`，**不要**再自动 arm，提示人确认后再 `acquire` |
| 本地记「W 按着」 | 保留，在 `on_lost` 里置为没按，下一轮同步时重新按下 |
| 停止时 `{"up":"all"}` | `release()` |

### 别的语言

照第 2、3 节实现即可，不需要本仓库的代码：签名见 interfaces.md 第 3 节「鉴权」，登记格式见 schema。`host/tests/test_hidshare.py::test_foreign_writer_interop` 用一个不 import 参考实现、只按本文写登记的子进程验证互认。

### 看谁在用

`stick hid-holds`（MCP `stick_hid_holds`）：本机登记借用这台设备的程序、进程号、模式、登记剩余秒数与按着的键，以及设备此刻是否解锁。只读。

## 5. 边界

- 没走登记的程序（旧版本、设备网页、自检与演练、`hid-release` / `hid-disarm`）照样能松开或上锁；走了登记的程序被打断时恢复一次，反复时报 `hid_contended`。
- 键盘只有一个：两个持有者同时按键，会交错打进同一个前台窗口。共用模式只保证不互相踢掉；要整段不被插进来，用 `exclusive`。谁什么时候按由上层安排。
- 只协调同一台电脑上的程序（同一用户的同一个登记根）。设备同时被另一台电脑使用时，看不到这里的登记。
- 互斥的残留判定靠文件时间（30 秒）：持互斥的进程在那 30 秒里被冻结又恢复，可能和接手的人同时在互斥里。互斥里只做读登记、写登记、最多一个 HTTP 请求，实际碰不到。
