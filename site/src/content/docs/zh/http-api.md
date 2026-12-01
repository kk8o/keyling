---
title: HTTP 接口
summary: 设备 HTTP 接口的鉴权方式、接口分组概览、动作与时间线的概念，以及在线调试的入口。
group: integrate
order: 120
---

## 概览

设备在 80 端口提供 HTTP 接口，路径都在 `/v1` 下。命令行 `stick`、MCP 服务与设备网页用的是同一套接口。

- 请求与回复是 JSON，UTF-8。
- 成功：`{"ok": true, ...}`。
- 失败：HTTP 状态码加 `{"ok": false, "error": "<代码>", "message": "<说明>"}`。
- 设备的 HTTP 服务是单任务的：不支持长轮询，一个请求不要占用太久。连接可以复用。

完整协议见 GitHub 上的 [docs/interfaces.md](https://github.com/kk8o/keyling/blob/main/docs/interfaces.md)。本页只讲概念与入口。

## 在线调试

![接口页：左边选接口，右边发请求看返回](/assets/img/web/api.png "设备网页的「接口」页")

设备网页的「接口」页列出全部接口，地址是 `http://<设备地址>/#/api`。选中一个接口可以看说明、填参数、在线发送，签名由浏览器完成。会按键、重启或修改数据的接口，发送前要先勾选确认。

## 配对

配对是为了取得设备的密钥。两个接口都不需要鉴权，只在内核里提供。

1. `POST /v1/pair`，体 `{"name": "My Script"}`。名字 1–32 字节，会显示在设备屏幕上。回复：

   ```json
   {"ok": true, "id": "…", "code": "4821", "expires_s": 30}
   ```

2. 提示用户：设备屏幕上会出现 `4821`，单击 BOOT 允许。
3. 每秒查一次 `GET /v1/pair?id=<id>`，直到 `state` 变成 `approved`、`denied` 或 `expired`。
4. `approved` 的回复带 `key`，64 位十六进制。**只给这一次**，要立即保存。

同一时间只能有一个请求在等，否则回 409 `busy`。

## 鉴权

除下面几项外，所有 `/v1` 接口都要签名：

- `GET /v1/info`
- `GET /v1/nonce`
- `/v1/pair`
- 配网页与设备网页的静态文件

签名步骤：

1. `GET /v1/nonce` 取一次性随机数：`{"nonce": "…", "ttl_s": 60}`。每个只能用一次，60 秒过期。
2. 计算请求体的 SHA-256，小写十六进制。空请求体也要算。
3. 计算 `mac = HMAC-SHA256(key, "stick-v1\n" + 方法 + "\n" + URI + "\n" + nonce + "\n" + 体哈希)`，小写十六进制。方法大写；URI 是请求行里原样的路径加查询串。
4. 请求带两个头：

   ```text
   X-Stick-Sha256: <体哈希>
   Authorization: Stick <nonce>:<mac>
   ```

经过鉴权检查的回复带头 `X-Stick-Nonce`，里面是下一个随机数，可以直接用于下一个请求，省掉一次 `GET /v1/nonce`。

Python 示例：

```python
import hashlib, hmac, json, urllib.request

def call(base, key_hex, method, uri, obj=None):
    body = json.dumps(obj).encode() if obj is not None else b""
    nonce = json.load(urllib.request.urlopen(base + "/v1/nonce"))["nonce"]
    sha = hashlib.sha256(body).hexdigest()
    msg = f"stick-v1\n{method}\n{uri}\n{nonce}\n{sha}".encode()
    mac = hmac.new(bytes.fromhex(key_hex), msg, "sha256").hexdigest()
    req = urllib.request.Request(base + uri, data=body if body else None, method=method, headers={
        "X-Stick-Sha256": sha,
        "Authorization": f"Stick {nonce}:{mac}",
        "Content-Type": "application/json"})
    return json.load(urllib.request.urlopen(req))

call("http://192.168.1.50", KEY, "POST", "/v1/hid/arm", {"seconds": 60})
```

鉴权错误：

| 状态码与代码 | 含义 |
|---|---|
| 401 `auth_required` | 没带签名或格式不对 |
| 401 `bad_nonce` | 随机数无效或已过期；回复里带着新的，可立即重发 |
| 401 `bad_mac` | 签名不对，通常是密钥不对 |
| 403 `unpaired` | 设备还没有密钥 |
| 400 `body_mismatch` | 请求体与体哈希不符 |

## 接口分组

| 分组 | 主要接口 | 用途 |
|---|---|---|
| 设备 | `/v1/info`、`/v1/status`、`/v1/logs`、`/v1/reboot`、`/v1/identify`、`/v1/time`、`/v1/button` | 信息、状态、日志、重启、找设备、时区、BOOT 键事件 |
| Wi-Fi | `/v1/wifi`、`/v1/wifi/forget` | 记住的网络、添加、忘记 |
| 配对 | `/v1/pair` | 申请配对、领取密钥 |
| HID 键盘鼠标 | `/v1/hid`、`/v1/hid/arm`、`/v1/hid/disarm`、`/v1/hid/timeline`、`/v1/hid/play_file`、`/v1/monitor`、`/v1/usb` | 解锁、发动作、时间线、急停、监视页、USB 模式 |
| 应用与宏 | `/v1/apps`、`/v1/apps/start`、`/v1/apps/stop`、`/v1/apps/auto`、`/v1/apps/msg`、`/v1/apps/events`、`/v1/eval` | 应用管理、消息与事件；宏播放器通过消息控制 |
| 存储区文件 | `/v1/fs`、`/v1/fs/list` | 设备存储区的文件 |
| TF 卡 | `/v1/sd`、`/v1/sd/list` | TF 卡文件，按块读写 |
| 屏幕 | `/v1/snap`、`/v1/ui`、`/v1/ui/preview` | 截屏、界面对象树、整屏样张预览 |
| 更新与引导 | `/v1/ota`、`/v1/ota/confirm`、`/v1/ota/rollback`、`/v1/boot`、`/v1/crash` | 固件更新、确认、回滚、切换固件、崩溃转储 |
| 调试与演练 | `/v1/debug/*` | 故障注入，开发用 |

恢复固件只实现其中一个子集：没有 HID、应用、文件、TF 卡、配对与设备网页，这些路径回 404。

## 发送键盘鼠标动作

基本流程：

1. `POST /v1/hid/arm`，体 `{"seconds": 60}`：解锁，取得一份租约。
2. `POST /v1/hid`，体 `{"actions": [...]}`：发动作。回复 `{"ok": true, "seq": 8, "queued": 5}`。
3. `POST /v1/hid/disarm`：急停并上锁。

```json
{"actions": [
  {"tap": "S", "mods": ["ctrl"]},
  {"text": "hello"},
  {"move": [100, 0]},
  {"click": "left"},
  {"wait": 200}
]}
```

- 动作入队即返回，接口不等执行完。要知道是否发完，查 `GET /v1/hid` 的 `done_seq`。
- 没解锁：403 `hid_locked`。电脑没有识别到设备：503 `not_mounted`。队列装不下整批：429 `queue_full`。动作写法不对：400 `bad_action`，整批不入队。
- 一次最多 512 个动作，队列共 4096 项。
- 租约到期没有续期，设备自己清队列、松开全部、上锁。长任务要定时再调 `arm` 续期。

JSON 动作这套写法已经冻结，不再增加新动作。新功能只加在时间线上。

## 时间线

时间线是设备唯一的执行格式：上层决定每一帧何时发、发什么，设备逐帧准时执行，自己不做任何建模或随机。

- 一串 6 字节的记录，小端：`dt`（u16）、`op`（u8）、`a`（u8）、`b`（i8）、`c`（i8）。
- `dt` 是距上一条执行完多少毫秒再执行本条，0–5000。
- `op` 是操作：按下键、松开键、相对移动、鼠标键、滚轮、全部松开、多媒体键、绝对指针等。
- 帧间隔下限 4 毫秒。设备按理想时刻排程，取整误差不累积；单帧精度约 1 毫秒。
- 一批 1–4096 条。整批先校验，全部合法才入队。

```text
POST /v1/hid/timeline?tag=run_x
Content-Type: application/octet-stream

<6 字节记录首尾相接>
```

时间线里按下的键要自己松开，或在最后加一条「全部松开」。更长的序列由主机分批下发并续期；或把文件放到 TF 卡上，用 `POST /v1/hid/play_file` 让设备边读边播，单个文件最大 16 MB。

绝对指针坐标范围 0–32767，均匀铺满电脑的主显示器，不受鼠标加速影响。副屏到不了。

记录格式、操作码表与键码表见 [docs/interfaces.md 第 8 节](https://github.com/kk8o/keyling/blob/main/docs/interfaces.md) 与 [host/stick/hidtl.py](https://github.com/kk8o/keyling/blob/main/host/stick/hidtl.py)。

## 监视页

`POST /v1/monitor` 设置设备屏幕监视页右侧的内容：名字、模式、状态、两行文字、进度。带 `ttl_s`，过期自动清除。它只改屏幕，不发任何输入。脚本在操作电脑时，应当用它告诉用户正在做什么。

## 宏播放器

宏文件就是存储区里的 `/data/macro/<宏名>.json`，用 `/v1/fs` 读写。控制播放器用应用消息：

```json
{"data": {"cmd": "select", "name": "示例", "where": "fs"}}
```

`POST /v1/apps/msg`，`cmd` 可以是 `select`、`run`、`stop`、`reload`。播放器的回应从 `GET /v1/apps/events` 读。宏的格式见 [宏](/docs/macros)。

## 用 Python 库

仓库里的 Python 包 `stick` 封装了连接、签名、分批下发与续期，可以直接导入：`stick.client.Client` 与 `stick.ops`。见 GitHub 上的 [host/README.md](https://github.com/kk8o/keyling/blob/main/host/README.md)。
