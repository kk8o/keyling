"""接口文档里的「指南」（openapi.json 顶层的 x-guides）与时间线接口的手柄示例。

手柄和宏都没有自己的端点（docs/interfaces.md「定位与闸门」：固件只做准时执行）：
- 手柄动作是时间线记录（op 11–17），经 POST /v1/hid/timeline 发；
- 宏是设备上的 JSON 文件，由宏播放器（应用 macro）播放：文件走 /v1/fs、/v1/sd，控制走 /v1/apps/msg，结果看 /v1/apps/events。
所以它们在接口文档里各是一篇指南：按顺序写清每一步发什么请求。设备网页「接口」页、官网接口文档都从这里取。

示例里的字节由 hidtl 现算，和展开器、固件永远一致。`python -m stick.apispec` 重新生成 openapi.json 时一起写进去。
"""
import json

from . import hidtl


def _hex(recs) -> str:
    h = hidtl.encode(list(recs)).hex()   # 整批一起编（片段的一组记录不能拆开校验），再按条分开写
    return " ".join(h[i:i + 12] for i in range(0, len(h), 12))


def _records(recs) -> list:
    return [{"dt": r.dt, "op": hidtl.OP_NAMES[r.op], "a": r.a, "b": r.b & 0xFF, "c": r.c & 0xFF} for r in recs]


def _pad(actions) -> list:
    return hidtl.from_pad_actions(actions)


def _ex(zh, en, zh_d, en_d, actions) -> dict:
    recs = _pad(actions)
    return {"summary": zh, "description": zh_d, "x-en": {"summary": en, "description": en_d},
            "value": _hex(recs), "x-records": _records(recs), "x-usb": "xinput"}


def timeline_pad_examples() -> dict:
    """POST /v1/hid/timeline 的手柄示例（只在 USB 模式 xinput 里能发）。"""
    return {
        "pad_press_a": _ex(
            "手柄：按一下 A", "Gamepad: press A",
            "按下 A（位 12），67 毫秒（4 帧）后松开。只在 USB 模式 xinput", "Press A (bit 12), release 67 ms (4 frames) later. USB mode xinput only",
            [{"btn": "a"}]),
        "pad_stick_trigger": _ex(
            "手柄：左摇杆推上、右扳机压到底", "Gamepad: left stick up, right trigger fully pulled",
            "同一时刻（dt 都是 0）的记录进同一份报告：左摇杆 (0, 32767)，RT 255", "Records at the same moment (dt 0) land in one report: left stick (0, 32767), RT 255",
            [{"stick": "left", "dir": "up"}, {"trigger": "rt", "value": 1}]),
        "pad_circle": _ex(
            "手柄：右摇杆 1 秒转一圈", "Gamepad: right stick, one full circle in 1 s",
            "一条 pad_seg（曲线 osc）带 8 条 pad_data，之后由设备里的引擎每毫秒求值出报告；末尾的 nop 是等它转完",
            "One pad_seg (curve osc) with 8 pad_data records; the on-device engine then evaluates it every millisecond. The trailing nop waits for the turn to finish",
            [{"circle": "right", "turns": 1, "dur": 1000, "r": 0.6}]),
        "pad_neutral": _ex(
            "手柄：回中", "Gamepad: reset",
            "松开全部手柄键、扳机归零、两个摇杆回中（xinput 模式里的 release_all）", "Release all buttons, zero the triggers and center both sticks (release_all in xinput mode)",
            [{"neutral": True}]),
    }


def _step(zh, en, zh_d, en_d, method, path, query=None, body=None, media=None, records=None, reply=None) -> dict:
    req = {"method": method, "path": path}
    if query:
        req["query"] = query
    if body is not None:
        req["body"] = body
        req["media"] = media or "json"
    if records:
        req["records"] = records
    s = {"title": zh, "description": zh_d, "x-en": {"title": en, "description": en_d}, "request": req}
    if reply is not None:
        s["reply"] = reply
    return s


MACRO_KB = {"name": "保存并关闭", "mode": "once", "rev": 1,
            "steps": [{"tap": "S", "mods": ["ctrl"]}, {"wait": 300}, {"tap": "F4", "mods": ["alt"]}]}
MACRO_PAD = {"name": "绕圈走", "kind": "gamepad", "mode": "once", "rev": 1, "steps": [
    {"together": [
        [{"stick": "left", "dir": "up"}, {"wait": 2000}, {"stick": "left", "x": 0, "y": 0}],
        [{"circle": "right", "turns": 1, "dur": 2000, "r": 0.6}],
        [{"mash": "a", "hz": 5, "dur": 2000}]]},
    {"neutral": True}]}


def extra_examples() -> dict:
    """(方法, 路径, 媒体类型) → {示例名: 示例}：指南里用到、各接口自己原来没有的示例（时间线的手柄示例另见 timeline_pad_examples）。"""
    return {
        ("put", "/v1/fs", "text/plain"): {"macro_file": {
            "summary": "写一个手柄宏", "description": "请求体是整份宏 JSON 的文本；路径里的文件名就是宏名",
            "x-en": {"summary": "Write a gamepad macro", "description": "The body is the text of the whole macro JSON; the file name in the path is the macro name (绕圈走 = Walk in a circle)"},
            "x-query": {"path": "/data/macro/绕圈走.json"}, "value": json.dumps(MACRO_PAD, ensure_ascii=False), "x-guide": True}},
        ("post", "/v1/apps/msg", "application/json"): {"macro_plan": {
            "summary": "宏播放器：试走一份宏（不按键）", "description": "照真正播放的规则解析、展开，结果是一条 plan 事件；宏不用先存到设备上",
            "x-en": {"summary": "Macro player: dry-run a macro (no key presses)",
                     "description": "Parses and expands the macro exactly as when playing; the result is one plan event. The macro need not be stored on the device first"},
            "value": {"data": {"cmd": "plan", "doc": MACRO_PAD, "trace": 5}}, "x-guide": True}},
    }


def _op(method, path, example=None, query=None) -> dict:
    o = {"method": method, "path": path}
    if example:
        o["example"] = example
    if query:
        o["query"] = query
    return o


def guides() -> list:
    press = _pad([{"btn": "a"}])
    hold = _pad([{"stick": "left", "dir": "up"}, {"trigger": "rt", "value": 1}])
    circle = _pad([{"circle": "right", "turns": 1, "dur": 1000, "r": 0.6}])
    neutral = _pad([{"neutral": True}])
    pad = {
        "id": "gamepad",
        # 设备网页接口页：导航里自成一组（排在 after 那一组后面），组里先是这篇指南，再列 ops 里的接口——
        # 还是原来那几个端点，点进去默认选 example 那个示例、查询参数先填 query
        "group": {"name": "手柄（XInput）", "x-en": {"name": "Gamepad (XInput)"}, "after": "hid"},
        "ops": [_op("POST", "/v1/usb", "xinput"), _op("POST", "/v1/hid/arm"), _op("POST", "/v1/hid/timeline", "pad_press_a"),
                _op("GET", "/v1/hid"), _op("POST", "/v1/hid/lock"), _op("POST", "/v1/hid/pad_probe")],
        "title": "手柄：切模式、发动作、读状态",
        "summary": "设备当 XInput 手柄用：没有单独的端点，动作是时间线记录",
        "description": (
            "USB 模式切到 `xinput` 后，整个设备是一个 XInput 手柄（与 Xbox 360 手柄兼容），没有键盘鼠标；切回 `hid` 才有键盘鼠标。\n\n"
            "手柄没有单独的端点。动作是时间线记录（op 11–17），和键盘鼠标一样经 `POST /v1/hid/timeline` 发；"
            "设备里的手柄引擎每毫秒（每次 USB 轮询）求值一次、出一份报告，同一时刻的按键、扳机、摇杆进同一份报告。\n\n"
            "「按一下 A」「转一圈」「搓 236」这样的手柄动作由上层展开成记录，不用自己拼字节："
            "主机 `stick pad-send`、MCP `stick_pad_send`、SDK `session.pad.send`。下面是直接调 HTTP 时每一步发什么。"),
        "x-en": {
            "title": "Gamepad: switch mode, send actions, read state",
            "summary": "Using the device as an XInput gamepad: no separate endpoint, actions are timeline records",
            "description": (
                "With USB mode set to `xinput` the whole device is one XInput gamepad (Xbox 360 controller compatible) with no keyboard or mouse; "
                "switch back to `hid` for the keyboard and mouse.\n\n"
                "The gamepad has no endpoint of its own. Actions are timeline records (op 11–17) sent through `POST /v1/hid/timeline`, like keyboard and mouse records; "
                "the on-device gamepad engine evaluates once per millisecond (every USB poll) and sends one report, so buttons, triggers and sticks that change at the same moment change in the same report.\n\n"
                "Gamepad actions such as “press A”, “one full circle” or “motion 236” are expanded into records by the layers above, so you don't have to build bytes by hand: "
                "`stick pad-send` on the host, the MCP tool `stick_pad_send`, or `session.pad.send` in the SDK. The steps below show what to send when calling HTTP directly."),
        },
        "steps": [
            _step("切到手柄模式", "Switch to gamepad mode",
                  "设备回复后重启，约 5 秒后电脑认到手柄；断电也保持。有动作在跑时回 409 `busy`。切回键盘鼠标发 `{\"mode\":\"hid\"}`。"
                  "不在手柄模式时发手柄记录回 409 `wrong_usb_mode`。",
                  "The device replies, then restarts; the computer sees the gamepad about 5 s later, and the mode survives power-off. While something is running it answers 409 `busy`. "
                  "Send `{\"mode\":\"hid\"}` to go back to keyboard and mouse. Gamepad records outside gamepad mode answer 409 `wrong_usb_mode`.",
                  "POST", "/v1/usb", body={"mode": "xinput"}),
            _step("解锁", "Unlock",
                  "和键盘鼠标一样先解锁（租约）；到期自动回中并上锁。按 BOOT 随时急停。",
                  "Unlock first, as for keyboard and mouse (a lease); when it expires the gamepad resets and locks. BOOT is the emergency stop at any time.",
                  "POST", "/v1/hid/arm", body={"seconds": 60}),
            _step("按一下 A", "Press A",
                  "每条记录 6 字节：`dt`（距上一条多少毫秒，小端 2 字节）、`op`、`a`、`b`、`c`。`pad_down` / `pad_up` 的 `a` 是键位："
                  "0–3 十字键上下左右，4 Start，5 Back，6 LS，7 RS，8 LB，9 RB，10 Guide，12 A，13 B，14 X，15 Y。",
                  "Each record is 6 bytes: `dt` (milliseconds since the previous record, 2 bytes little-endian), `op`, `a`, `b`, `c`. For `pad_down` / `pad_up`, `a` is the button bit: "
                  "0–3 D-pad up, down, left, right; 4 Start; 5 Back; 6 LS; 7 RS; 8 LB; 9 RB; 10 Guide; 12 A; 13 B; 14 X; 15 Y.",
                  "POST", "/v1/hid/timeline", body=_hex(press), media="binary", records=_records(press)),
            _step("摇杆推住、扳机压住", "Hold a stick and a trigger",
                  "摇杆一次写两条：`pad_stick_x`（先存 X）再 `pad_stick`（给 Y 并生效），`a` 是 0 左 / 1 右，值是 `b` 低字节、`c` 高字节的有符号 16 位（右、上为正）。"
                  "`pad_trigger` 的 `a` 是 0 LT / 1 RT，`b` 是 0–255。值保持到被改掉或回中。",
                  "A stick takes two records: `pad_stick_x` (stores X) then `pad_stick` (gives Y and applies both); `a` is 0 left / 1 right and the value is signed 16-bit, low byte in `b`, high byte in `c` (right and up positive). "
                  "For `pad_trigger`, `a` is 0 LT / 1 RT and `b` is 0–255. Values hold until changed or reset.",
                  "POST", "/v1/hid/timeline", body=_hex(hold), media="binary", records=_records(hold)),
            _step("连续变化：交给引擎", "Continuous motion: hand it to the engine",
                  "滑过去、转圈、摆动、连发不用逐点发：一条 `pad_seg` 说哪个通道（`a`：0–15 键、16 LT、17 RT、18 左摇杆、19 右摇杆）、"
                  "哪种曲线（`b` 低 4 位：0 保持、1 过渡、2 振荡；高 4 位是标志）、后面跟几条数据（`c`），紧跟着的 `pad_data` 每条带一个 16 位数（`a` 低、`b` 高）和一个 8 位数（`c`）。"
                  "设备每毫秒按当时的时刻求值。这个例子是右摇杆 1 秒转一圈、半径 0.6。各曲线的数据排法见 `HidTimelineBody` 与 docs/pad-actions.md 第 8 节。",
                  "Glides, circles, waves and rapid presses don't need point-by-point records: one `pad_seg` names the channel (`a`: 0–15 buttons, 16 LT, 17 RT, 18 left stick, 19 right stick), "
                  "the curve (`b` low 4 bits: 0 hold, 1 ramp, 2 oscillate; high 4 bits are flags) and how many data records follow (`c`); each following `pad_data` carries one 16-bit number (`a` low, `b` high) and one 8-bit number (`c`). "
                  "The device evaluates it every millisecond. This example turns the right stick one full circle in 1 s at radius 0.6. The data layout of each curve is in `HidTimelineBody` and docs/pad-actions.md section 8.",
                  "POST", "/v1/hid/timeline", body=_hex(circle), media="binary", records=_records(circle)),
            _step("中途换动作：替换", "Change course midway: replace",
                  "带 `replace=1`：扔掉自己排着还没执行的记录，正在变化的片段停在当前值，这一批从现在开始——不回中，接得上手。"
                  "`replace=keep` 只扔排着的，正在变化的片段接着跑。",
                  "With `replace=1` the device drops your queued records, freezes changing segments at their current value and starts this batch now, without resetting, so the motion carries on smoothly. "
                  "`replace=keep` only drops queued records and lets changing segments continue.",
                  "POST", "/v1/hid/timeline", query={"replace": "1"}, body=_hex(hold), media="binary", records=_records(hold)),
            _step("读手柄现在的状态", "Read the current gamepad state",
                  "`pad` 是最近交给电脑的那份报告：按着的键名、`lt` `rt`（0–255）、`lx` `ly` `rx` `ry`（−32768–32767），"
                  "`segs` 是正在变化的通道（`left_ms` 为 `null` = 一直做到被接管）。不在手柄模式时 `pad` 是 `null`。等动作做完：`done_seq` 追上，且 `segs` 里没有会自己结束的片段。",
                  "`pad` is the report most recently handed to the computer: held button names, `lt` `rt` (0–255), `lx` `ly` `rx` `ry` (−32768–32767); "
                  "`segs` lists channels that are still changing (`left_ms` `null` means it runs until taken over). Outside gamepad mode `pad` is `null`. To wait for an action: `done_seq` has caught up and `segs` holds no segment that ends by itself.",
                  "GET", "/v1/hid",
                  reply={"usb": "xinput", "mounted": True, "armed": True, "queue": 0, "done_seq": 1,
                         "pad": {"buttons": ["a"], "lt": 0, "rt": 255, "lx": 0, "ly": 32767, "rx": -15845, "ry": 11639,
                                 "segs": [{"ch": "right", "curve": "osc", "left_ms": 399}], "rumble": [0, 0], "led": 0,
                                 "probe": None}}),
            _step("回中并收尾", "Reset and finish",
                  "发一条 `release_all`（手柄模式里是全部松开、扳机归零、摇杆回中），再上锁。租约到期、急停也会回中。",
                  "Send one `release_all` (in gamepad mode: all buttons released, triggers zeroed, sticks centered), then lock. Lease expiry and the emergency stop reset the gamepad too.",
                  "POST", "/v1/hid/timeline", body=_hex(neutral), media="binary", records=_records(neutral)),
            _step("上锁", "Lock",
                  "正常收尾：松开全部并上锁，不算急停。", "The normal way to finish: releases everything and locks; not an emergency stop.",
                  "POST", "/v1/hid/lock"),
        ],
    }
    macros = {
        "id": "macros",
        "group": {"name": "宏", "x-en": {"name": "Macros"}, "after": "apps"},
        "ops": [_op("GET", "/v1/fs/list", query={"path": "/data/macro"}), _op("GET", "/v1/fs", query={"path": "/data/macro/绕圈走.json"}),
                _op("PUT", "/v1/fs", "macro_file"), _op("DELETE", "/v1/fs", query={"path": "/data/macro/绕圈走.json"}),
                _op("POST", "/v1/apps/msg", "macro_plan"), _op("GET", "/v1/apps/events"), _op("GET", "/v1/monitor"),
                _op("POST", "/v1/apps/start", "start_macro")],
        "title": "宏：建、改、校验、运行",
        "summary": "宏是设备上的 JSON 文件加宏播放器：文件接口管存取，应用消息管运行",
        "description": (
            "宏是一份 JSON 文件：设备上是 `/data/macro/<宏名>.json`，TF 卡上是 `/stick/data/macro/<宏名>.json`，文件名就是宏名。"
            "播放它的是宏播放器（应用 `macro`）。宏没有单独的端点：存取走文件接口（`/v1/fs`、`/v1/sd`），选宏、运行、停下、校验是给播放器发消息（`POST /v1/apps/msg`），"
            "结果在应用事件里（`GET /v1/apps/events`）。\n\n"
            "两种宏：键盘宏（键盘、鼠标步骤；省略 `kind`）只在 USB 模式 `hid` 下显示、能运行；手柄宏（顶层 `\"kind\":\"gamepad\"`，步骤是手柄动作）只在 `xinput` 下。"
            "两种模式各记各的当前宏，单击 BOOT 运行的就是当前模式的那一个。\n\n"
            "宏 JSON 的写法：键盘宏的结构在 `/macro.schema.json`，步骤和 `POST /v1/hid` 的动作同名同义；手柄宏的步骤见说明页与 docs/pad-actions.md。"
            "上层已经把下面这些步骤包好了，带本地校验与版本冲突检查：主机 `stick macro put|get|ls|rm|select|run|plan|stop`、MCP `stick_macro_*`、SDK `session.macros`。"),
        "x-en": {
            "title": "Macros: create, edit, validate, run",
            "summary": "A macro is a JSON file on the device plus the macro player: file endpoints store it, app messages run it",
            "description": (
                "A macro is one JSON file: `/data/macro/<name>.json` on the device, `/stick/data/macro/<name>.json` on the microSD card; the file name is the macro name. "
                "The macro player (app `macro`) plays it. Macros have no endpoint of their own: storage goes through the file endpoints (`/v1/fs`, `/v1/sd`); selecting, running, stopping and validating are messages to the player (`POST /v1/apps/msg`), "
                "and results arrive as app events (`GET /v1/apps/events`).\n\n"
                "There are two kinds. Keyboard macros (keyboard and mouse steps; no `kind`) are shown and run only in USB mode `hid`; gamepad macros (top-level `\"kind\":\"gamepad\"`, steps are gamepad actions) only in `xinput`. "
                "Each mode remembers its own current macro, and clicking BOOT runs the one for the current mode.\n\n"
                "Macro JSON: the structure of keyboard macros is in `/macro.schema.json`, with steps named and defined like the actions of `POST /v1/hid`; gamepad steps are described on the Help page and in docs/pad-actions.md. "
                "The layers above already wrap the steps below, adding local validation and revision-conflict checks: `stick macro put|get|ls|rm|select|run|plan|stop` on the host, the MCP tools `stick_macro_*`, and `session.macros` in the SDK."),
        },
        "steps": [
            _step("确认播放器在跑", "Make sure the player is running",
                  "`GET /v1/apps` 的 `running` 是 `macro` 就不用管。没在跑就启动它（会停掉正在跑的别的应用）；想开机自动启动发 `POST /v1/apps/auto {\"id\":\"macro\"}`。",
                  "If `running` in `GET /v1/apps` is `macro`, skip this. Otherwise start it (this stops any other running app); for start-on-boot send `POST /v1/apps/auto {\"id\":\"macro\"}`.",
                  "POST", "/v1/apps/start", body={"id": "macro"}),
            _step("列宏", "List macros",
                  "只认 `.json` 结尾的；`_` 或 `.` 开头的文件和 `kv.json` 不是宏（`_current.json` 记着当前宏，`kv.json` 是播放器自己的数据）。"
                  "TF 卡上的：`GET /v1/sd/list?path=/stick/data/macro`。要知道是键盘宏还是手柄宏，得取回来看顶层的 `kind`。",
                  "Only names ending in `.json` count; files starting with `_` or `.` and `kv.json` are not macros (`_current.json` records the current macro, `kv.json` is the player's own data). "
                  "On the card: `GET /v1/sd/list?path=/stick/data/macro`. To tell keyboard from gamepad macros, fetch the file and look at top-level `kind`.",
                  "GET", "/v1/fs/list", query={"path": "/data/macro"},
                  reply={"ok": True, "path": "/data/macro", "entries": [
                      {"name": "_current.json", "dir": False, "size": 124}, {"name": "kv.json", "dir": False, "size": 44},
                      {"name": "保存并关闭.json", "dir": False, "size": 127}, {"name": "绕圈走.json", "dir": False, "size": 257}],
                      "total": 8388608, "used": 80389}),
            _step("取一个宏", "Fetch a macro",
                  "回复就是宏 JSON 原文。`rev` 是修订号：改之前先取，改完加 1 再写回；写回前再取一次，`rev` 变了说明别人（网页、Agent）改过。",
                  "The reply is the macro JSON as stored. `rev` is the revision: fetch before editing, add 1, write back; fetch once more just before writing, and if `rev` changed someone else (the web app, an agent) has edited it.",
                  "GET", "/v1/fs", query={"path": "/data/macro/保存并关闭.json"}, reply=MACRO_KB),
            _step("先校验，不按键", "Validate first, without pressing anything",
                  "`plan` 让播放器照真正播放的规则解析、展开一遍：不发 HID、不改当前宏、不停正在跑的。带 `doc` 校验一份还没存的宏，带 `name` 校验设备上的。"
                  "结果是一条 `plan` 事件：`ok`、`kind`、`total`（一轮几步）、`est_ms`（一轮多久）、`trace`（前几步会做什么）；写得不对 `ok:false`，`message` 说哪一步、怎么改。"
                  "手柄宏在哪种模式下都能校验。",
                  "`plan` makes the player parse and expand the macro exactly as it would when playing: no HID output, the current macro is untouched, a running macro keeps running. Pass `doc` for a macro not yet stored, or `name` for one on the device. "
                  "The result is one `plan` event: `ok`, `kind`, `total` (steps per round), `est_ms` (time per round), `trace` (what the first steps do); if the macro is wrong, `ok:false` and `message` says which step and how to fix it. "
                  "Gamepad macros can be validated in either mode.",
                  "POST", "/v1/apps/msg", body={"data": {"cmd": "plan", "doc": MACRO_PAD, "trace": 5}}),
            _step("读结果", "Read the result",
                  "事件按 `seq` 递增；回复里的 `next` 就是下次要带的 `since`，只取新的。`data.ev` 区分：`plan` `selected` `started` `step` `done` `stopped` `error`。",
                  "Events have an increasing `seq`; pass the reply's `next` as `since` next time to get only newer ones. `data.ev` tells them apart: `plan` `selected` `started` `step` `done` `stopped` `error`.",
                  "GET", "/v1/apps/events", query={"since": "41"},
                  reply={"ok": True, "next": 43, "events": [{"seq": 42, "ms": 51286, "app": "macro", "data": {
                      "ev": "plan", "ok": True, "name": "(doc)", "kind": "gamepad", "mode": "once", "objects": 7, "total": 2,
                      "est_ms": 2000, "trace": ["0 ms  left  到 0, 32767", "0 ms  right  osc 周期 2000 共 2000",
                                                "0 ms  a  osc 周期 200 共 2000", "2000 ms  left  到 0, 0", "2000 ms  全部  回中"]}}]}),
            _step("新建或修改", "Create or update",
                  "请求体是整份宏 JSON（UTF-8，≤ 16 KB），同名覆盖。新建 `rev` 写 1，修改写原来的加 1。宏名最多 48 字节，不以 `.` `_` 或空格开头，不含 `/ \\ : * ? \" < > |`。"
                  "存到 TF 卡：`PUT /v1/sd?path=/stick/data/macro/<宏名>.json`。",
                  "The body is the whole macro JSON (UTF-8, at most 16 KB); an existing file of that name is replaced. Use `rev` 1 for a new macro and the previous value plus 1 for an edit. Names are at most 48 bytes, must not start with `.`, `_` or a space, and can't contain `/ \\ : * ? \" < > |`. "
                  "To store on the card: `PUT /v1/sd?path=/stick/data/macro/<name>.json`.",
                  "PUT", "/v1/fs", query={"path": "/data/macro/绕圈走.json"}, body=MACRO_PAD, media="text"),
            _step("改的是当前宏：让播放器重新读", "If you edited the current macro: make the player reload",
                  "播放器只在选宏时读文件。改了当前宏之后发 `reload`（在跑先停），回 `selected` 事件带 `reload:true`；宏有错回 `error`。",
                  "The player reads a file only when the macro is selected. After editing the current macro send `reload` (a running macro is stopped first); the reply is a `selected` event with `reload:true`, or `error` if the macro is invalid.",
                  "POST", "/v1/apps/msg", body={"data": {"cmd": "reload"}}),
            _step("设为当前", "Set as current",
                  "之后单击设备的 BOOT 就运行它。`where` 是 `fs`（设备，省略时）或 `sd`（TF 卡）。回 `selected` 事件；只能选和当前 USB 模式同种的宏，另一种回 `error`。",
                  "Clicking BOOT on the device then runs it. `where` is `fs` (device, the default) or `sd` (card). The reply is a `selected` event; only a macro of the current USB mode's kind can be selected, the other kind answers `error`.",
                  "POST", "/v1/apps/msg", body={"data": {"cmd": "select", "name": "绕圈走", "where": "fs"}}),
            _step("运行", "Run",
                  "**会真的往插着的电脑按键、动鼠标或动手柄**，先确认前台窗口。不带 `name` 跑当前宏（`once` 一遍、`loop` 一直循环）；"
                  "带 `name` 是试运行，不改当前宏；`rounds`（1–20）跑满这么多轮就停。回 `started` 事件，跑完回 `done`。",
                  "**This really presses keys, moves the mouse or drives the gamepad on the connected computer**, so check the foreground window first. Without `name` it runs the current macro (`once` plays once, `loop` keeps looping); "
                  "with `name` it is a trial run that leaves the current macro alone; `rounds` (1–20) stops after that many rounds. The reply is a `started` event, then `done` when it finishes.",
                  "POST", "/v1/apps/msg", body={"data": {"cmd": "run", "name": "绕圈走", "rounds": 2}}),
            _step("看进度", "Watch progress",
                  "监视页状态：`state`（`ready` `running` `stopped` `error`）、`line1`（第几轮、第几步）、`line2`（步骤名称）、`progress`。",
                  "The monitor state: `state` (`ready` `running` `stopped` `error`), `line1` (round and step), `line2` (step label), `progress`.",
                  "GET", "/v1/monitor"),
            _step("停下", "Stop",
                  "停止并复位，松开全部（手柄回中）；回 `stopped` 事件。设备上单击 BOOT 也是停，急停见 `POST /v1/hid/disarm`。",
                  "Stops and resets, releasing everything (the gamepad resets); the reply is a `stopped` event. Clicking BOOT on the device also stops it; for the emergency stop see `POST /v1/hid/disarm`.",
                  "POST", "/v1/apps/msg", body={"data": {"cmd": "stop"}}),
            _step("删除", "Delete",
                  "不能撤销。删的是当前宏时，播放器下次 `reload` 或双击 BOOT 换别的。",
                  "This can't be undone. If you delete the current macro, the player moves to another one at the next `reload` or BOOT double-click.",
                  "DELETE", "/v1/fs", query={"path": "/data/macro/绕圈走.json"}),
        ],
    }
    return [pad, macros]
