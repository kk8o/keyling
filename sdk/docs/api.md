# Python 接口参考（stick_sdk）

本文是 `stick_sdk` 的 Python 公开接口参考：每项给签名、用途、参数、返回值、错误码与示例。设计取舍、计划 JSON 格式、编译与执行的规则见 [`docs/sdk.md`](sdk.md)；命令行与 MCP 工具见 [`README.md`](../README.md)。两份文档冲突时以 sdk.md 为准。

标成 ` ```python run ` 的示例由 `tests/test_api_doc.py` 逐块离线执行（替身 `Sim` 或 `FakeBackend`，不碰真设备、不动真光标），文档与代码不一致时测试失败；普通 ` ```python ` 示例要真设备或真屏幕，不执行。

## 目录

1. [约定](#1-约定)
2. [会话与执行](#2-会话与执行)：`connect` `device_local` `local_only` `run_plan` `Session` `PlanContext` `PlanFailed` `new_run_id`
3. [计划](#3-计划)：`Plan`、步骤类、`parse_key` `parse_keys` `parse_mods` `style_from_json`
4. [风格](#4-风格)：`Robot` `Human`
5. [屏幕](#5-屏幕)：`Screen` `Window` `WindowQuery` `Frame` `Rect` `Display` `WinInfo`、屏幕后端
6. [编译](#6-编译)：`compile_plan` `iter_compile` `Compiled` `Segment` `Sync` `Caps`、坐标换算
7. [增益模型](#7-增益模型)：`GainModel`
8. [拟人模型 humanize](#8-拟人模型-humanize)
9. [测试替身 sim](#9-测试替身-sim)：`Sim` `SimBackend` `ACCEL`
10. [计划可视化 viz](#10-计划可视化-viz)：`trace` `render_html` `show`
11. [增益存档 gainstore](#11-增益存档-gainstore)
12. [其他模块](#12-其他模块)：verify、selftest、mcp_server、cli
13. [错误码](#13-错误码)
14. [手柄与宏](#14-手柄与宏)：`Pad` `Macros`、USB 模式

## 1. 约定

- **导入**：常用名字从包顶层导入：`from stick_sdk import connect, Session, Plan, Robot, Human, Screen, Sim`。包顶层的 `__all__` 是 `connect` `run_plan` `device_local` `PlanFailed` `Session` `Pad` `Macros` `Plan` `Robot` `Human` `Screen` `Window` `WindowQuery` `Frame` `Rect` `Display` `compile_plan` `Caps` `Compiled` `Segment` `GainModel` `Sim`（`Sim` 首次访问时才导入）。其余名字从各自的模块导入。
- **坐标**：屏幕坐标是虚拟桌面的物理像素（主屏（主显示器）左上为 `(0, 0)`，导入 `stick_sdk.screen` 时设为每显示器 DPI 感知 v2）；计划带 `frame` 时，`at` / `path` 是该区域里的单位坐标。点写作 `(x, y)` 元组，JSON 里是 `[x, y]`。
- **时间**：毫秒；时间线记录是硬件层的 `stick.hidtl.Rec`。
- **错误**：构造、校验、编译类接口抛 `stick.client.StickError`（`code`、`message`、`data`）；执行类接口（`Session.run`、`run_plan`、`Sim.run_plan`）不抛，返回 `{"ok": false, "error": 码, ...}`；`with dev.plan() as p:` 的写法默认（`check=True`）执行失败抛 `PlanFailed`（`StickError` 的子类，完整结果在 `.result`）；手柄与宏（`Session.pad`、`Session.macros`、`Session.usb`，[第 14 节](#14-手柄与宏)）是硬件层函数的薄封装，同硬件层一样出错抛 `StickError`。码表见[第 13 节](#13-错误码)。
- **步骤序号**：返回结果与 `compile_plan` 抛出的错误里，`step` 从 1 起；`Plan.validate` / `Plan.from_json` 直接抛出的错误里，`data["step"]` 是下标，从 0 起。
- **段号**：返回结果里的段号（`segment`、段标签 `<run>.<段号>`、消息里的「第 N 段」）与段覆盖的步骤（`segments[].steps` = `[第一步, 最后一步]`，含两端）都从 1 起；Python 对象 `Segment.steps` / `owners` 仍是从 0 起的下标（第 6 节）。

## 2. 会话与执行

### `connect`

```python
connect(device=None, url=None, key=None, screen=None, client=None, local=None, connector=None) -> Session
```

建会话。不解锁、不连设备，第一次用到设备时才连，执行时按需解锁。没给的 `device` / `url` / `key` 取环境变量 `STICK_DEVICE` / `STICK_URL` / `STICK_KEY`（同命令行与 MCP）。

| 参数 | 类型 | 说明 |
|---|---|---|
| `device` | `str` | 设备编号；省略时用唯一配对的那台（硬件层 `stick.ops.make_connect`） |
| `url` | `str` | 设备地址，跳过发现 |
| `key` | `str` | 十六进制密钥；省略时取配对记录 |
| `screen` | `Screen` | 替身屏幕；给了就不读本机光标 |
| `client` | `stick.client.Client` | 现成的客户端（测试用）；给了就不按 `device` 解析 |
| `local` | `bool` | 设备是否插在本机；省略 = 自动判断（`device_local`） |
| `connector` | `() -> Client` | 第一次用到设备时调它取客户端（MCP 用：沿用 stick-mcp 的连接方式，又不在 dry_run、坏计划时连设备）；省略 = 按 `device` / `url` / `key` 解析 |

返回：`Session`。`caps.abs_area` = 主屏；`caps.cursor` = Windows、没传 `screen`、且设备不是确定不在本机（`local` 不为 `False`）；`device_local` 属性记下判断结果。能读本机光标时打开 `persist_gain`（第 11 节）。

设备确定不在本机（`local` 为 `False`，插在另一台电脑上）时：屏幕坐标指的是**设备那台电脑的主屏**，而 `dev.screen` 读到的显示器、窗口、前台都是本机的。所以只能指主屏（副屏报 `no_pointing`），`verify` 跳过，用了 `guard` 或窗口 `frame` 的计划（`local_only` 不为空）一律报 `not_local`、什么都不执行（`dry_run` 也一样）；只用主屏物理像素坐标（或 `rect` 形式的 `frame`）的计划照常执行，执行前要自己确认那台电脑的前台窗口。

错误：连接在第一次用到设备时发生，`no_device` `unknown_device` `ambiguous_device` `unreachable` 由 `Session.run` 以 `ok:false` 返回。

```python
from stick_sdk import connect, Human

with connect() as dev:                                    # 退出时松开全部并上锁
    paint = dev.screen.window(cls="MSPaintApp")
    canvas = paint.frame(units=(400, 300), fit="contain", margin=40)
    with dev.plan(guard=paint.foreground(), frame=canvas) as p:
        p.drag([(95, 225), (185, 225), (160, 150)])
        p.type("done", style=Human(wpm=60))
    print(p.result["planned_ms"], p.result["elapsed_ms"])
```

### `device_local`

```python
device_local(screen=None) -> bool | None
```

设备是否插在跑本程序的这台电脑上：Windows 上查 Raw Input 设备列表里有没有 `VID_303A&PID_82F0`（硬件层 `stick.rawinput.device_present`）。传了替身 `screen` 或不是 Windows 时返回 `None`（不知道）。只看 VID / PID，同时插两台分不出是哪一台。

```python run
from stick_sdk import device_local
from stick_sdk.sim import Sim

with Sim() as sim:
    assert device_local(sim.screen) is None               # 替身屏幕：不判断
```

### `local_only`

```python
local_only(plan) -> list[str]
```

计划里只有设备插在本机时才有意义的部分：`"guard"`（查本机窗口）、`"frame.window"`（按本机窗口换算坐标：JSON 里带 `window` 的 `frame`，或经 `Window.frame()` 建的 `Frame`）。`rect` 形式的 `frame` 只是坐标换算，不算。设备不在本机时 `Session.run` 用它判断要不要报 `not_local`，结果里的 `uses` 就是它。

```python run
from stick_sdk import Plan
from stick_sdk.run import local_only

assert local_only(Plan().click((10, 10))) == []
assert local_only(Plan(frame={"rect": [0, 0, 800, 600], "units": [100, 100]})) == []
assert local_only(Plan(guard={"foreground": {"class": "Notepad"}},
                       frame={"window": {"class": "Notepad"}, "units": [100, 100]})) == ["guard", "frame.window"]
```

### `run_plan`

```python
run_plan(d, device=None, url=None, key=None, screen=None, client=None, connector=None) -> dict
```

执行一份计划 JSON：`Plan.from_json(d)` → `connect(...)` → `Session.run`。MCP 的 `run_plan` 工具走同一条路。先校验计划再建会话，设备惰性连接：坏计划、`dry_run`、编译就失败（如 `unreachable_point`）、`not_local` 都不碰网络。连过设备时结果多一个 `app_paused`（收尾后设备上应用的 HID 是否处于急停暂停，执行中急停过才是 `true`）。

| 参数 | 类型 | 说明 |
|---|---|---|
| `d` | `dict` | 计划 JSON（sdk.md 第 3 节） |
| 其余 | | 同 `connect` |

返回：同 `Session.run`。坏计划、连不上设备也以 `{"ok": false, ...}` 返回，不抛 `StickError`。

```python run
from stick_sdk.run import run_plan
from stick_sdk.screen import FakeBackend, Screen

scr = Screen(FakeBackend())                               # 替身单屏 1920×1080
r = run_plan({"plan": 1, "dry_run": True,
              "steps": [{"do": "click", "at": [100, 100]}, {"do": "type", "text": "ok"}]}, screen=scr)
assert r["ok"] and r["dry_run"] and r["cursor"] == [100, 100]

r = run_plan({"plan": 1, "steps": [{"do": "move_to", "at": [5000, 1]}]}, screen=scr)
assert r["error"] == "unreachable_point" and r["step"] == 1
```

### `Session`

```python
Session(client=None, screen=None, caps=None, connect=None, persist_gain=False)
```

设备会话：持有屏幕、执行器能力、增益模型与（惰性的）设备客户端。一般由 `connect()` 或 `Sim.connect()` 创建。

| 参数 | 类型 | 说明 |
|---|---|---|
| `client` | `Client` | 现成的客户端 |
| `screen` | `Screen` | 省略 = 本机 `Screen()` |
| `caps` | `Caps` | 省略 = `Caps(主屏, cursor=False)` |
| `connect` | `() -> Client` | 第一次用到设备时调用 |
| `persist_gain` | `bool` | 打开时建会话按当前签名读增益存档，每次 `run` 后增益有变化就写回（第 11 节） |

属性：

| 名称 | 说明 |
|---|---|
| `screen` | `Screen` |
| `caps` | `Caps` |
| `gain` | `GainModel`，跨次运行复用，闭环指向越用越准 |
| `persist_gain` | 只读：实际是否在持久化增益（要求了但签名算不出来时为 `False`） |
| `gain_sig` | 持久化用的签名（`gainstore.signature`）；不持久为 `None` |
| `client` | `Client`；第一次访问时连接，没有设备抛 `no_device` |
| `recorder` | 类属性：`verify` 用的记录器工厂，`None` = `verify.Recorder`（测试注入假事件源） |
| `device_local` | 设备是否插在本机（`connect` 填）；`None` = 不知道 |
| `pad` | `Pad`：手柄，设备 USB 模式是 `xinput` 时用（[第 14 节](#14-手柄与宏)） |
| `macros` | `Macros`：设备上的宏（[第 14 节](#14-手柄与宏)） |
| `last_lock` | 最近一次收尾上锁的回复；没上锁过为 `None`，还有别的程序在用时是 `{"ok": true, "locked": false, "others": [...]}` |

方法：

| 方法 | 返回 | 说明 |
|---|---|---|
| `plan(style=None, guard=None, frame=None, checkpoint_ms=200, verify=False, keyset="87", check=True)` | `PlanContext` | 新建编排器；参数同 `Plan` 的字段；`check=True` 时执行失败抛 `PlanFailed` |
| `compile(plan, cursor=None)` | `Compiled` | 只编译：`compile_plan(plan, screen, caps, 光标, gain)`；同步点假设到达目标，不改增益 |
| `run(plan)` | `dict` | 预编译 → 查 `guard` → 按需解锁 → 边编译边下发（同步点处读光标闭环），失败返回 `ok:false`。设备在手柄模式（USB 模式 `xinput`）时报 `wrong_usb_mode`，什么都不发 |
| `usb(mode=None, wait=True, timeout=40.0)` | `dict` | USB 模式。不给 `mode` 只看：`{"ok","usb","mounted","armed"}`。给 `"hid"`（键盘鼠标）/ `"xinput"`（只当一个 XInput 手柄）/ `"serial"`（调试用的串口，没有 HID）就切换：已经是这个模式什么都不做（`changed: false`）；否则会话先正常收尾上锁（设备解锁着不让切），再切换，**设备立即重启**。`wait=True` 等它重新上线、电脑重新认到它再返回（最多 `timeout` 秒，等不到抛 `timeout`）。返回 `{"ok","usb","changed","reboot","mounted","note"}`。设备被别的程序解锁着时抛 `busy`；模式名不对抛 `bad_mode` |
| `stop()` | `dict` | 立即急停（清队列、松开、手柄回中、上锁），即 `stick.ops.hid_disarm`；也不再替「一直做下去」的手柄动作给租约续期。出错抛 `StickError` |
| `close()` | `None` | 尽力松开全部并上锁（一次请求；手柄模式下就是手柄回中）；没连过设备、或连过但没解锁过（只看状态、只管宏）就不上锁；异常只记日志 |

上下文管理器：`with` 退出时调用 `close()`，不吞异常。

`run` 的返回值（成功）：

| 键 | 说明 |
|---|---|
| `ok` | `True` |
| `run` | 运行编号 `r_YYYYMMDD_HHMMSS_xxxx`；段标签是 `<run>.<段号>`，段号从 1 起 |
| `planned_ms` `elapsed_ms` | 规划时长、实际用时 |
| `seed` | Human 用到的种子（自动生成时回报），没用到为 `None` |
| `segments` | `[{"seq","tag","records","planned_ms","steps","checkpoint","sync"}]`；`steps` 是这段覆盖的 `[第一步, 最后一步]`（从 1 起，含两端） |
| `cursor` | 结束时光标 `[x, y]`；读不到本机光标时是编译估计 |
| `stopped` | `None` |
| `syncs` `pointing` | 同步点个数（没有副屏闭环时为 0）；每个闭环目标的明细 `{step,target,from,steps,error_px,gain}`（没有时为 `[]`） |
| `guard_checks` `renewals` | 巡检次数、租约续期次数 |
| `device_local` | 会话的 `device_local`：`True` / `False` / `None`（不知道），成功、失败、`dry_run` 都带 |
| `verify` | 只在计划带 `verify` 时有，格式见 sdk.md 第 8 节 |
| `app_paused` | 只在 `run_plan`（含 MCP）里、连过设备时有：收尾后设备上应用的 HID 是否处于急停暂停 |

`dry_run` 时返回 `{"ok","dry_run":true,"run","planned_ms","segments":[{"records","planned_ms","steps","stats","sync"}],"stats","seed","syncs","pointing","cursor","device_local"}`，不碰设备。失败时的字段见[第 13 节](#13-错误码)。

```python run
from stick_sdk import Human
from stick_sdk.sim import Sim

with Sim(displays=[(0, 0, 1920, 1080), (1920, 0, 3840, 1080)]) as sim:
    with sim.connect() as dev:
        with dev.plan() as p:
            p.click((400, 300))
            p.type("hi", style=Human(seed=1))
            p.move_to((2500, 400))                        # 副屏：先到主屏边缘，再相对闭环
        r = p.result
    s = sim.summary()

assert r["ok"] and r["syncs"] > 0
assert s["text"] == "hi" and s["clicks"][0]["button"] == "left"
print(r["planned_ms"], s["cursor"])
```

### `PlanContext`

```python
class PlanContext(Plan)
```

`Session.plan()` 返回的编排器：`Plan` 的全部方法，外加会话绑定。`with` 块正常结束时自动 `run()`；块内抛异常则不执行、原样抛出。

| 成员 | 说明 |
|---|---|
| `session` | 所属 `Session` |
| `result` | `run()` 的结果；执行前为 `None` |
| `check` | `True`（默认）时执行失败（`ok` 为 `false`）抛 `PlanFailed`；`False` 时只看 `result["ok"]` |
| `run()` | `session.run(self)`，结果同时存进 `result`；`check` 时失败抛 `PlanFailed` |
| `compile()` | `session.compile(self)`，只编译 |

```python run
from stick_sdk.sim import Sim

with Sim() as sim, sim.connect() as dev:
    p = dev.plan()                                        # 不进 with：不会自动执行
    p.drag([(100, 100), (500, 100), (500, 400)], speed=1000)
    c = p.compile()
    assert c.syncs == 0 and c.planned_ms > 0
    assert p.result is None and sim.summary()["records"] == 0   # 没有下发
```

### `PlanFailed`

```python
class PlanFailed(StickError)
```

`dev.plan()`（`check=True`）执行失败时抛出：`code`、`message` 同结果里的 `error`、`message`，完整结果在 `.result`（`segment`、`stopped` 等都在）。抛出时设备已停下并松开（与 `ok:false` 的收尾相同），`with connect()` 退出时照常上锁。

```python run
from stick_sdk import PlanFailed
from stick_sdk.sim import Sim

with Sim() as sim, sim.connect() as dev:
    try:
        with dev.plan(guard={"foreground": {"class": "NoSuchWindow"}}) as p:
            p.type("x")
    except PlanFailed as e:
        assert e.code == "guard_failed" and e.result["ok"] is False
    with dev.plan(guard={"foreground": {"class": "NoSuchWindow"}}, check=False) as q:
        q.type("x")
    assert q.result["error"] == "guard_failed"
```

### `new_run_id`

```python
new_run_id() -> str
```

生成运行编号 `r_YYYYMMDD_HHMMSS_<4 位小写字母或数字>`，即结果里的 `run`。

## 3. 计划

计划的 JSON 格式、各字段含义见 sdk.md 第 3 节；结构校验另有 `docs/plan-schema.json`。

### `Plan`

```python
Plan(style=Robot(), guard=None, frame=None, steps=[], dry_run=False,
     checkpoint_ms=200, verify=False, keyset="87")
```

计划编排器。步骤方法返回 `self`，可以链式写；`to_json()` / `from_json()` 双向无损。

| 字段 | 类型 | 说明 |
|---|---|---|
| `style` | `Robot \| Human` | 默认风格；步骤可单独覆盖 |
| `guard` | `dict` | 前提 `{"foreground": 窗口条件}` / `{"within": {"window", "area"}}`，可同时有；用 `Window.foreground()` / `Window.within()` 生成 |
| `frame` | `Frame \| dict` | 坐标系；省略时坐标是屏幕像素 |
| `steps` | `list` | 步骤对象 |
| `dry_run` | `bool` | 只编译不执行 |
| `checkpoint_ms` | `int` | 巡检间隔 0–600000；`0` = 只在开始前查 |
| `verify` | `bool` | 用 Raw Input 核对设备实际发出的输入 |
| `keyset` | `str` | `"87"`（标准 87 键）或 `"full"`（放开 F13–F24、NUMLOCK，体检与演练用）；可选值在 `plan.KEYSETS` |

步骤方法：

| 方法 | 对应步骤 |
|---|---|
| `move_to(at, style=None)` | `MoveTo` |
| `click(at=None, button="left", count=1, style=None, mods=None)` | `Click` |
| `drag(path, button="left", speed=750, style=None, mods=None)` | `Drag` |
| `type(text, style=None)` | `Type` |
| `key(keys, style=None)` | `Key` |
| `scroll(dy=0, dx=0, at=None, style=None, mods=None)` | `Scroll` |
| `media(name, style=None)` | `Media` |

`mods`：修饰名数组（规则见 `parse_mods`；Python 里也可以只写一个字符串），合法的整理成正名（别名换正名、去重、按 ctrl shift alt gui rctrl rshift ralt rgui 的顺序），空数组等于不写；`media` 的 `name` 存小写。
| `wait(ms)` | `Wait` |
| `timeline(file=None, records=None)` | `Timeline` |

其他方法：

| 方法 | 返回 | 说明 |
|---|---|---|
| `validate()` | `None` | 静态检查：风格参数、guard / frame 结构、键名与修饰名（含 `mods`）、按钮、`count`、多媒体名、`path` 点数、`wait` 范围、文字字符、timeline 记录；不查坐标在不在屏幕上（编译查） |
| `to_json()` | `dict` | sdk.md 第 3 节格式；默认值省略，`style` 总写 |
| `Plan.from_json(d)` | `Plan` | 静态方法：反向转换并 `validate()`；`guard`、`frame` 保持 dict |

错误：`validate` / `from_json` 抛 `StickError`，码 `bad_plan` 或 `bad_text`；步骤错误的消息是「第 N 步：原因」，`data["step"]` 是下标（从 0 起）。

```python run
from stick.client import StickError
from stick_sdk import Human, Plan

p = Plan(checkpoint_ms=0)
p.move_to((95, 225)).drag([(95, 225), (185, 225)], speed=500)
p.type("hello", style=Human(wpm=60, seed=1)).key("ctrl+s")
d = p.to_json()
assert d["steps"][1] == {"do": "drag", "path": [[95, 225], [185, 225]], "speed": 500}
assert Plan.from_json(d) == p                             # 双向无损

try:
    Plan.from_json({"plan": 1, "steps": [{"do": "click", "count": 4}]})
except StickError as e:
    assert e.code == "bad_plan" and e.data["step"] == 0
```

修饰键 + 鼠标、三击、多媒体：

```python run
from stick.client import StickError
from stick_sdk import Plan
from stick_sdk.sim import Sim

p = Plan().click((200, 200), mods=["ctrl"]).click((300, 200), count=3)
p.drag([(100, 300), (400, 300)], mods=["shift"]).scroll(dy=-2, at=(500, 500), mods=["win", "ctrl", "ctrl"])
p.media("Volume_Up")
d = p.to_json()
assert d["steps"][0] == {"do": "click", "at": [200, 200], "mods": ["ctrl"]}
assert d["steps"][3]["mods"] == ["ctrl", "gui"] and d["steps"][4] == {"do": "media", "name": "volume_up"}
assert Plan.from_json(d) == p

with Sim() as sim, sim.connect() as dev:
    r = dev.run(p)
    s = sim.summary()
assert r["ok"] and s["keys"] == [] and s["media"] == ["volume_up"]
assert s["clicks"] == [{"at": [200, 200], "button": "left", "count": 1, "mods": ["ctrl"]},
                       {"at": [300, 200], "button": "left", "count": 3}]
assert s["drags"][0]["mods"] == ["shift"]

try:
    Plan().click(mods=["hyper"]).validate()
except StickError as e:
    assert e.code == "bad_plan" and "ctrl shift alt gui" in e.message
```

### 步骤类

```python
MoveTo(at, style=None)
Click(at=None, button="left", count=1, style=None, mods=None)
Drag(path, button="left", speed=750, style=None, mods=None)
Type(text, style=None)
Key(keys, style=None)
Scroll(dy=0, dx=0, at=None, style=None, mods=None)
Media(name, style=None)
Wait(ms)
Timeline(file=None, records=None)
```

计划的步骤，都是 `stick_sdk.plan` 里的 dataclass，与 JSON 的 `do` 一一对应（`plan.STEP_NAMES`）。

| 类 | `do` | 字段 |
|---|---|---|
| `MoveTo` | `move_to` | `at`：目标点；只移动，不按键 |
| `Click` | `click` | `at`：省略 = 当前位置；`button`：`left` `right` `middle` `back` `forward`；`count`：1–3（2 双击，3 三击选中整行）；`mods`：点击时按住的修饰键 |
| `Drag` | `drag` | `path`：至少 2 点；`button`；`speed`：像素/秒（Robot 用）；`mods`：按下到松开期间按住的修饰键 |
| `Type` | `type` | `text`：美式布局 ASCII 与 `\n` `\t`，其余字符报 `bad_text` |
| `Key` | `key` | `keys`：一个组合（`"ctrl+shift+s"`）或依次按的数组；键名规则见 `parse_key` |
| `Scroll` | `scroll` | `dy` `dx`：格数，向上 / 向右为正，不能都是 0；`at`：先移过去再滚；`mods`：滚动时按住的修饰键（如 `["ctrl"]` 缩放） |
| `Media` | `media` | `name`：多媒体键 `volume_up` `volume_down` `mute` `play_pause` `next` `prev` `stop` `brightness_up` `brightness_down`（`stick.hidtl.MEDIA`，不分大小写）；编译成 Consumer 记录，按下再松开 |
| `Wait` | `wait` | `ms`：0–600000 |
| `Timeline` | `timeline` | `file` 或 `records`（`stick.hidtl.Rec` 列表）二选一，原样插入时间线 |

除 `Wait`、`Timeline` 外每个步骤都有 `style`，`None` = 用计划的风格。

带 `mods` 的鼠标步骤：先指向（移到 `at` 或拖动起点），再按下修饰键，再做鼠标动作，最后反序松开修饰键。`Robot` 修饰键按下到鼠标动作、鼠标动作到松开各隔 1 帧（`compile.ROBOT_MOD_MS`，8 ms）；`Human` 按 `humanize.MOD_LEAD`（40–90 ms）、`humanize.MOD_LAG`（30–80 ms）取值，同一种子同一结果。三击的连击间隔同双击（`Robot` 30 ms，`Human` `humanize.DOUBLE_GAP`）。

### `parse_key`

```python
parse_key(combo, keyset="87") -> tuple[int, int]
```

把一个组合键解析成 `(修饰位, 用途码)`。

| 参数 | 类型 | 说明 |
|---|---|---|
| `combo` | `str` | `"ctrl+shift+s"`：最后一段是键名（`hidtl.KEYS`，不分大小写），前面是修饰名（`hidtl.MODS`）；单个可打印字符按美式布局映射，需要 Shift 的自动加；`"+"` 写作 `"+"` 或 `"ctrl++"`；单按修饰键写 `lctrl` `lshift` 等 |
| `keyset` | `str` | `"87"` 只认标准 87 键；`"full"` 放开 F13–F24、NUMLOCK |

错误：认不出、不在 `keyset` 里抛 `ValueError`（计划校验时转成 `bad_plan`）。

### `parse_keys`

```python
parse_keys(keys, keyset="87") -> list[tuple[int, int]]
```

`Key` 步骤的 `keys`（字符串或非空字符串数组）→ 依次按的 `[(修饰位, 用途码), ...]`；规则同 `parse_key`，错误抛 `ValueError`。

```python run
from stick_sdk.plan import parse_key, parse_keys

mods, code = parse_key("ctrl+shift+s")
assert mods == 0x03
assert parse_key("?") == parse_key("shift+/")
assert len(parse_keys(["ctrl+a", "delete"])) == 2
try:
    parse_key("f13")                                      # 默认只认标准 87 键
except ValueError:
    pass
assert parse_key("f13", keyset="full")[1] > 0
```

### `parse_mods`

```python
parse_mods(mods) -> int
```

鼠标步骤的 `mods` → 修饰位。`mods` 是修饰名数组：`ctrl` `shift` `alt` `gui` `rctrl` `rshift` `ralt` `rgui`（`hidtl.MODS`，与硬件层 HID 动作的 `mods` 同名同义），不分大小写，也认 `plan.MOD_ALIASES`（`win` / `cmd` / `super` = `gui`、`control` = `ctrl`、`option` = `alt` 等）；重复的去掉；`None` 或空数组为 0。认不出抛 `ValueError`，消息里列出可用的名字（计划校验时转成 `bad_plan`）。

```python run
from stick_sdk.plan import parse_mods

assert parse_mods(["ctrl", "Shift", "ctrl"]) == 0x03
assert parse_mods(["win"]) == parse_mods(["GUI"]) == 0x08
assert parse_mods(None) == parse_mods([]) == 0
try:
    parse_mods(["hyper"])
except ValueError as e:
    assert "rgui" in str(e)
```

### `style_from_json`

```python
style_from_json(d) -> Robot | Human | None
```

风格 JSON → 风格对象；`None` → `None`。`kind` 未知、多余字段、参数越界抛 `ValueError`。

## 4. 风格

拟人是编译参数，不改结果：同一个计划换风格只改时间与轨迹，终点、文字、按键配对不变（sdk.md 第 5a 节）。风格可写在计划上，也可写在单个步骤上。

### `Robot`

```python
Robot()
```

精确快速（默认）：直线等速，每帧 8 ms，按键按住 30 ms，步骤之间不停顿。`to_json()` → `{"kind": "robot"}`。

### `Human`

```python
Human(wpm=55, typos=0.0, think=(150, 600), seed=None)
```

像人：打字节奏、Fitts 时长的鼠标轨迹、点击按住 60–130 ms、步骤间反应时间。

| 参数 | 类型 | 说明 |
|---|---|---|
| `wpm` | `float` | 打字速度，5–250（`plan.WPM_RANGE`） |
| `typos` | `float` | 打错再改的概率，0–0.2（`plan.TYPOS_RANGE`） |
| `think` | `(int, int)` | 步骤之间的停顿范围（毫秒），两个非负整数且前 ≤ 后 |
| `seed` | `int \| None` | 种子：同一种子同一时间线；`None` 时编译随机生成并写进结果的 `seed` |

`to_json()` → `{"kind": "human", "wpm", "typos", "think", "seed"?}`。参数越界在 `Plan.validate` 时报 `bad_plan`。

```python run
from stick_sdk import Human, Plan, Robot
from stick_sdk.compile import Caps, compile_plan
from stick_sdk.screen import FakeBackend, Screen

scr = Screen(FakeBackend())
caps = Caps(abs_area=scr.primary().rect, cursor=False)

def plan(style):
    return Plan(style=style).move_to((300, 200)).click().type("Hi there")

a = compile_plan(plan(Human(seed=7)), scr, caps)
b = compile_plan(plan(Human(seed=7)), scr, caps)
r = compile_plan(plan(Robot()), scr, caps)
assert a.records == b.records                             # 同种子同时间线
assert a.planned_ms > r.planned_ms and a.end_cursor == r.end_cursor == (300, 200)
```

## 5. 屏幕

`stick_sdk.screen`：显示器、窗口、区域与坐标系。系统调用都经屏幕后端；测试用 `FakeBackend`（或 `SimBackend`），不碰真屏幕。

### `Screen`

```python
Screen(backend=None)
```

会话里的 `dev.screen`。`backend` 省略时在 Windows 上用 `WindowsBackend`，别的平台必须传。

| 方法 | 返回 | 说明 |
|---|---|---|
| `displays()` | `list[Display]` | 全部显示器 |
| `primary()` | `Display` | 主屏（没有标主屏时取第一个） |
| `virtual()` | `Rect` | 所有显示器的外接框 |
| `display_at(x, y)` | `Display \| None` | 该点所在的显示器 |
| `window(cls=None, process=None, title=None, match="exact")` | `Window \| None` | Z 序最上的匹配窗口；条件全空抛 `ValueError` |
| `find(query)` | `Window \| None` | 同上，收 `WindowQuery` |
| `foreground()` | `Window \| None` | 前台窗口 |
| `cursor()` | `(int, int)` | 当前光标 |
| `root_at(x, y)` | `int \| None` | 该点最上层的顶层窗口 hwnd |
| `frame_from_json(d)` | `Frame` | 计划 JSON 的 `frame` → `Frame`；格式不对抛 `bad_plan`，窗口找不到抛 `guard_failed` |
| `check_guard(guard, points=())` | `str \| None` | 满足返回 `None`，否则返回中文原因；`within` 还要求每个点没被别的窗口挡住 |
| `windows(query=None, limit=None)` | `list[dict]` | 可见顶层窗口，Z 序从上到下；`query` 是 `WindowQuery`、计划 JSON 的窗口条件 dict 或 `None`（全部），`limit` 最多几个（`None` = 全部）。每项 `{"hwnd","title","class","process","rect","client","foreground","display"}`，`display` 是 `"primary"` / `"secondary"` / `None`（不在任何显示器上，如最小化，按重叠面积最大的显示器算）。条件不对抛 `ValueError`。MCP `windows` 工具与 `stick-sdk windows` 用它 |
| `to_json()` | `dict` | `{"displays","abs_area","foreground","cursor"}`，即 MCP `screen` 工具的格式 |

```python run
from stick_sdk.screen import FakeBackend, Rect, Screen, WinInfo

note = WinInfo(0x10, "无标题 - 记事本", "Notepad", "notepad.exe",
               rect=Rect(100, 100, 900, 700), client=Rect(108, 150, 892, 692))
scr = Screen(FakeBackend(windows_=[note], foreground_=0x10))

w = scr.window(cls="Notepad")
assert w.is_foreground() and w.client.w == 784
assert scr.check_guard(w.foreground()) is None
assert scr.check_guard(w.within(), [(50, 50)]) is not None      # 点不在客户区里
assert scr.check_guard({"foreground": {"class": "MSPaintApp"}}) is not None
assert scr.to_json()["abs_area"] == [0, 0, 1920, 1080]
ws = scr.windows({"class": "Notepad"})
assert ws[0]["display"] == "primary" and ws[0]["foreground"] and scr.windows(limit=1) == ws
```

### `Window`

```python
Window(info, query, screen)
```

找到的窗口，由 `Screen.window` / `find` / `foreground` 返回。

| 成员 | 返回 | 说明 |
|---|---|---|
| `info` `query` `screen` | | 原始信息 `WinInfo`、找它用的条件、所属 `Screen` |
| `rect` / `client` | `Rect` | 整个窗口 / 客户区（屏幕坐标） |
| `is_foreground()` | `bool` | 是否前台 |
| `frame(units, fit="contain", margin=0, area="client")` | `Frame` | 该窗口区域上的单位坐标系；`to_json()` 带 `window` 条件，执行时按条件重新找窗口 |
| `point(fx, fy, area="client")` | `(int, int)` | 比例坐标（0–1）→ 屏幕像素 |
| `foreground()` | `dict` | guard 片段 `{"foreground": 条件}` |
| `within(area="client")` | `dict` | guard 片段 `{"within": {"window": 条件, "area": area}}` |

`area`：`"client"` 或 `"window"`，其他值抛 `ValueError`。

### `WindowQuery`

```python
WindowQuery(cls=None, process=None, title=None, match="exact")
```

找窗口的条件，与计划 JSON 的 `{"class","process","title","match"}` 一一对应。`cls` 精确匹配（区分大小写）；`process` 是 exe 名，不分大小写；`title` 按 `match`（`exact` / `contains`），不分大小写。

| 方法 | 说明 |
|---|---|
| `to_json()` | 只含给了的键，`cls` 写作 `"class"` |
| `WindowQuery.from_json(d)` | 静态方法；未知键、全空抛 `ValueError` |
| `check()` | 全空或 `match` 不认得抛 `ValueError` |
| `matches(info)` | 是否匹配一个 `WinInfo` |
| `describe()` | 给人看的描述，如 `MSPaintApp`、`标题含「无标题」` |

### `Frame`

```python
Frame(area, units, fit="contain", margin=0, source=None)
```

单位坐标系：把 `units`（如 `(400, 300)`）映射到一块屏幕区域。先从四边各扣 `margin` 像素，再映射：单位 0 → 框的第一个像素，`units` → 最后一个像素。

| 参数 | 类型 | 说明 |
|---|---|---|
| `area` | `Rect` | 屏幕区域 |
| `units` | `(float, float)` | 单位宽高，正数 |
| `fit` | `str` | `contain`（等比、居中）或 `stretch` |
| `margin` | `int` | 像素边距，非负 |
| `source` | `dict` | `{"window", "area"}`，经 `Window.frame()` 建时由它填 |

| 成员 | 说明 |
|---|---|
| `frame(x, y)` | 单位 → 屏幕像素（四舍五入） |
| `area` | 实际映射到的像素框（`contain` 时是居中后的框） |
| `region` `units` `fit` `margin` `source` | 构造参数 |
| `to_json()` | 计划 JSON 的 `frame`：有 `source` 时带 `window`，否则带 `rect` |

错误：参数不合法、扣掉边距后没有空间抛 `ValueError`。

```python run
from stick_sdk.screen import Frame, Rect

f = Frame(Rect(108, 150, 892, 692), units=(100, 100))    # 784×542 的客户区，等比居中
assert f(0, 0) == (229, 150) and f(50, 50) == (500, 421) and f(100, 100) == (770, 691)
assert f.area == Rect(229, 150, 771, 692)
assert f.to_json() == {"rect": [108, 150, 892, 692], "units": [100, 100], "fit": "contain", "margin": 0}
```

### `Rect`

```python
Rect(left, top, right, bottom)
```

屏幕矩形（物理像素），`right` / `bottom` 不含。属性 `w` `h` `center`；方法 `contains(x, y)`、`to_json()` → `[left, top, right, bottom]`。

### `Display`

```python
Display(rect, primary)
```

一块显示器：`rect` 是 `Rect`，`primary` 表示是否主屏。绝对指针只覆盖主屏。

### `WinInfo`

```python
WinInfo(hwnd, title, cls, process, rect, client, visible=True)
```

屏幕后端给出的窗口原始信息：`process` 是小写 exe 名（如 `mspaint.exe`），`rect` 整个窗口，`client` 客户区（屏幕坐标）。替身里用它描述窗口。

### 屏幕后端

| 名称 | 说明 |
|---|---|
| `ScreenBackend` | 协议：`displays()` `windows()`（可见顶层窗口，Z 序从上到下）`foreground()`（hwnd）`cursor()` `root_at(x, y)` |
| `WindowsBackend()` | ctypes 实现，只在 Windows 上可用；别处构造抛 `RuntimeError` |
| `FakeBackend(displays_=[主屏 1920×1080], windows_=[], foreground_=None, cursor_=(0, 0))` | 测试替身：各项由测试设定；`root_at` 按 `windows_` 的 Z 序找第一个包含该点的窗口 |

## 6. 编译

`stick_sdk.compile`：计划 → 分段的时间线，不碰设备。规则见 sdk.md 第 5 节。

### `compile_plan`

```python
compile_plan(plan, screen, caps, start_cursor=None, gain=None, seed=None) -> Compiled
```

只编译，编完整份计划：坐标换算、指向策略（含副屏的相对闭环）、风格、收尾松开、自检、分段。内部驱动 `iter_compile`，遇到同步点假设光标恰好到达目标（有同步点时规划时长是估计，`stats["approx"]` 为真）。`Session.compile` 与 `dry_run` 都走这里；要边编译边执行、在同步点读真光标，用 `iter_compile`。也可以从包顶层导入：`from stick_sdk import compile_plan`。

| 参数 | 类型 | 说明 |
|---|---|---|
| `plan` | `Plan` | 计划；`frame` 是 dict 时按 `screen` 找窗口换算 |
| `screen` | `Screen` | 屏幕（显示器布局、窗口） |
| `caps` | `Caps` | 执行器能力 |
| `start_cursor` | `(int, int) \| None` | 起始光标；未知为 `None` |
| `gain` | `GainModel \| None` | 闭环用的增益；只读，在副本上编译 |
| `seed` | `int \| None` | 计划没写种子时用它（执行沿用预编译自动生成的种子，两遍编出同样的拟人时间线） |

返回：`Compiled`。

错误（抛 `StickError`，`data["step"]` 从 1 起）：`bad_plan` `bad_text`（校验或编译自检失败）、`unreachable_point`（点不在任何显示器，带 `point`）、`no_pointing`（不在绝对指针范围且读不到本机光标）、`guard_failed`（`frame` 的窗口找不到）。

```python run
from stick.client import StickError
from stick_sdk import Plan, humanize
from stick_sdk.compile import Caps, compile_plan
from stick_sdk.screen import Display, FakeBackend, Rect, Screen

scr = Screen(FakeBackend())
caps = Caps(abs_area=scr.primary().rect, cursor=False)
c = compile_plan(Plan().click((960, 540)).type("ok"), scr, caps)
assert c.syncs == 0 and c.end_cursor == (960, 540) and len(c.segments) == 1
assert humanize.simulate(c.records)["text"] == "ok"

two = Screen(FakeBackend(displays_=[Display(Rect(0, 0, 1920, 1080), True),
                                    Display(Rect(1920, 0, 3840, 1080), False)]))
try:
    compile_plan(Plan().move_to((2500, 100)), two, caps)  # 副屏，又读不到光标
except StickError as e:
    assert e.code == "no_pointing" and e.data["step"] == 1
```

`compile_plan_s2` 是 `compile_plan` 的旧名（开发阶段的里程碑名），保留兼容，新代码不要用。

### `iter_compile`

```python
iter_compile(plan, screen, caps, start_cursor=None, gain=None, seed=None) -> Generator[Segment | Sync, tuple[int, int] | None, Compiled]
```

生成器版编译：逐个产出可立即下发的 `Segment`，在闭环指向处产出 `Sync`；调用方读到光标后 `send((x, y))` 继续；结束时 `StopIteration.value` 是 `Compiled`。`gain` 会被就地更新（会话跨次运行持有同一个）。

```python
gen = iter_compile(plan, screen, caps, cursor, gain=session.gain)
item = next(gen)
while True:
    try:
        if isinstance(item, Sync):
            item = gen.send(read_cursor())               # 等已下发的段执行完再读
        else:
            upload(item)
            item = next(gen)
    except StopIteration as e:
        compiled = e.value
        break
```

### `Compiled`

```python
Compiled(segments, planned_ms, end_cursor, seed, points, stats={}, syncs=0, pointing=[])
```

编译结果。

| 字段 | 说明 |
|---|---|
| `segments` | `list[Segment]` |
| `planned_ms` | 规划时长（有同步点时是估计） |
| `end_cursor` | 结束光标 `(x, y)`；未知为 `None` |
| `seed` | Human 用到的种子（自动生成时回报），没用到为 `None` |
| `points` | 计划里所有指向点（屏幕像素），给 `guard.within` 检查 |
| `stats` | 统计：`records` `frames` `ms` `dwell_ms` `flight_ms` `peak_speed` `peak_speed_px` `jitter_ac1` `segments`，有同步点时 `approx` |
| `syncs` | 同步点个数 |
| `pointing` | 每个闭环目标的明细 |
| `records` | 属性：全部段的记录接起来 |

### `Segment`

```python
Segment(records, planned_ms, steps, checkpoint=None, stats={}, sync=False, owners=[])
```

一段时间线（一次上传）。

| 字段 | 说明 |
|---|---|
| `records` | `list[stick.hidtl.Rec]`，最多 4096 条 |
| `planned_ms` | 这段的规划时长 |
| `steps` | 覆盖的步骤下标 `[起, 止)`，从 0 起（结果 JSON 里换成从 1 起、含两端的 `[第一步, 最后一步]`） |
| `checkpoint` | 保留，恒为 `None` |
| `stats` | 这段的统计（同 `humanize.stats`） |
| `sync` | 这段后面是同步点 |
| `owners` | 与 `records` 等长：每条记录属于第几步（从 0 起），收尾的松开记到最后一步（viz 用） |

### `Sync`

```python
Sync(target, step, k)
```

同步点：编译器在这里停下，等调用方读光标回填。`target` 是这一步想到达的屏幕像素；`step` 是步骤下标（从 0 起）；`k` 是闭环第几步（0 = 大幅移动，-1 = 起点光标未知，先读一次）。

### `Caps`

```python
Caps(abs_area, cursor)
```

执行器能力，由 `connect` / `Sim.connect` 填。`abs_area`：绝对指针覆盖的 `Rect`（Windows 上是主屏），`None` = 没有绝对指针；`cursor`：能否读本机光标（设备插在本机），能读才能闭环指向副屏。

### `screen_to_device`

```python
screen_to_device(x, y, area) -> tuple[int, int]
```

屏幕像素 → 绝对指针设备坐标 0–32767：`round((x - area.left) * 32767 / (area.w - 1))`，y 同理，夹在范围内。

### `device_to_screen`

```python
device_to_screen(dx, dy, area) -> tuple[float, float]
```

`screen_to_device` 的反向（浮点，统计与替身回放用）。

```python run
from stick_sdk.compile import device_to_screen, screen_to_device
from stick_sdk.screen import Rect

area = Rect(0, 0, 1920, 1080)
d = screen_to_device(960, 540, area)
assert d == (16392, 16399)
x, y = device_to_screen(*d, area)
assert (round(x), round(y)) == (960, 540)
```

## 7. 增益模型

### `GainModel`

```python
GainModel(bounds=(3, 8, 20), gains=[0.72, 0.9, 1.6, 2.5], alpha=0.4, min_counts=8, lo=0.2, hi=5.0)
```

相对移动的增益（屏幕像素 / HID 计数），按每帧计数分档：Windows 鼠标加速让增益随每帧计数变化。会话持有一个，每次闭环实测后更新；`gainstore` 把它存到磁盘跨会话复用。

| 字段 | 说明 |
|---|---|
| `bounds` | 第 i 档每帧计数的上限（含），最后一档无上限 |
| `gains` | 各档增益，比 `bounds` 多一档 |
| `alpha` | 指数平均里新值的权重 |
| `min_counts` | 一步的计数（欧氏长度）至少这么多才用来更新 |
| `lo` `hi` | 单次实测增益的夹取范围 |

| 方法 | 返回 | 说明 |
|---|---|---|
| `bucket(per_frame)` | `int` | 每帧计数所在的档 |
| `gain(per_frame)` | `float` | 该档的增益 |
| `update(per_frame, counts, moved_px)` | `None` | 计数够多且位移同向时，按 `alpha` 把 `|moved| / |counts|` 平滑进该档 |
| `to_dict()` | `dict` | 全部字段 |
| `GainModel.from_dict(d)` | `GainModel` | 静态方法；缺的键用默认值；档数对不上抛 `bad_args` |

```python run
from stick_sdk import GainModel

g = GainModel()
assert g.bucket(2) == 0 and g.gain(50) == 2.5
g.update(8, counts=(40, 0), moved_px=(48, 0))            # 第 1 档实测 1.2
assert abs(g.gains[1] - (0.6 * 0.9 + 0.4 * 1.2)) < 1e-9
assert GainModel.from_dict(g.to_dict()) == g
```

## 8. 拟人模型 humanize

`stick_sdk.humanize`：纯函数，同一种子同一结果（只用 `random.Random(seed)`）。时间单位毫秒，鼠标位移单位是 HID 计数（不是像素）。产出硬件层的时间线（`list[stick.hidtl.Rec]`），规划时长等于设备实际执行时长。模型常量在模块顶部。对外的拟人入口是风格 `Human`；这些函数供单独调用与测试。

错误：参数越界抛 `StickError("bad_args")`；打不出的字符、认不出的鼠标键抛 `StickError("bad_action")`。

### `plan_type`

```python
plan_type(text, *, wpm=55.0, typos=0.0, seed=None) -> list[Rec]
```

打一段字：对数正态的按住时长、由 `wpm` 定的键间隔（含指法双字母节奏）、词间与标点后停顿、真按 Shift、快打时键重叠；`typos` > 0 时偶尔打错再退格改正。`wpm` 5–250，`typos` 0–0.2。

### `plan_move`

```python
plan_move(dx, dy, *, ms=None, seed=None) -> list[Rec]
```

鼠标相对移动 `(dx, dy)` 计数：Fitts 时长（`ms` 给了就用它，10–10000）、先快后慢、略带弧度与微抖，远距离可能先过冲再修正；位移总和精确。`|dx|`、`|dy|` ≤ 32767。

### `plan_click`

```python
plan_click(button="left", *, double=False, seed=None) -> list[Rec]
```

单击：按住 60–130 ms；`double=True` 双击，第二次按下距第一次松开 70–180 ms。

### `plan_drag`

```python
plan_drag(dx, dy, *, button="left", seed=None) -> list[Rec]
```

拖动：按下、略停、较慢地移动（不过冲）、略停、松开。

### `simulate`

```python
simulate(recs) -> dict
```

按设备语义回放时间线：`{"text", "move": [dx, dy], "clicks": [{"button","count"}], "drags": [{"button","move"}], "wheel": [纵, 横], "held_keys", "held_buttons", "ms"}`。`text` 是打出的文字（退格删一个，Ctrl / Alt / GUI 组合不出字）。编译自检用它核对拟人与精确两种写法结果一致。

### `stats`

```python
stats(recs) -> dict
```

规划摘要：`{"records", "frames", "ms", "dwell_ms", "flight_ms", "peak_speed", "jitter_ac1"}`。`dwell_ms`（普通键按住时长）、`flight_ms`（键间隔）是 `{"median","p10","p90"}` 或 `None`；`peak_speed` 是鼠标峰值速度（计数/毫秒）；`jitter_ac1` 是抖动的滞后 1 帧自相关，相对移动帧不够时为 `None`。

```python run
from stick_sdk import humanize

recs = humanize.plan_type("Hello, world", wpm=70, typos=0.05, seed=3)
assert recs == humanize.plan_type("Hello, world", wpm=70, typos=0.05, seed=3)   # 同种子同结果
out = humanize.simulate(recs)
assert out["text"] == "Hello, world" and out["held_keys"] == []
assert humanize.stats(recs)["dwell_ms"]["median"] > 0

assert humanize.simulate(humanize.plan_move(300, -120, seed=1))["move"] == [300, -120]
assert humanize.simulate(humanize.plan_click(double=True, seed=2))["clicks"] == [{"button": "left", "count": 2}]
assert humanize.simulate(humanize.plan_drag(200, 0, seed=2))["drags"] == [{"button": "left", "move": [200, 0]}]
```

## 9. 测试替身 sim

`stick_sdk.sim`（sdk.md 第 10.1 节）：整条执行链离线跑。硬件层的假设备（`stick.fake.FakeServer`，立即执行完）+ 替身桌面（光标跟着假设备收到的时间线走）。计划照常编译、分段、同步点闭环、巡检，只是不碰真设备、不动真光标。本文所有可执行示例都用它。

### `Sim`

```python
Sim(displays=None, windows=(), foreground=None, cursor=None, accel=ACCEL, usb="hid")
```

替身环境。上下文管理器起停假设备的服务（`connect()`、`run_plan()` 没起也会自动起）。

| 参数 | 类型 | 说明 |
|---|---|---|
| `displays` | `list[Display] \| list[(l, t, r, b)]` | 元组列表里第一个是主屏；省略 = 单屏 1920×1080 |
| `windows` | `list[WinInfo]` | 窗口，Z 序从上到下 |
| `foreground` | `int \| None` | 前台窗口 hwnd |
| `cursor` | `(int, int) \| None` | 起始光标；省略 = 主屏中心 |
| `accel` | 曲线或函数 | 相对移动的加速：每帧计数 → 像素/计数，默认 `ACCEL` |
| `usb` | `str` | 假设备的 USB 模式：`"hid"`（默认，键盘鼠标）或 `"xinput"`（手柄：`dev.pad` 能用，按屏幕坐标的计划报 `wrong_usb_mode`）。手柄动作在假设备里按真实时间走；手柄状态用 `dev.pad.state()` 看，`summary()` 只管键盘鼠标 |

| 成员 | 返回 | 说明 |
|---|---|---|
| `Sim.from_screen(screen, accel=ACCEL)` | `Sim` | 类方法：照 `screen` 的布局建替身（显示器、窗口的 hwnd / 类名 / 标题 / 进程 / 矩形、前台、光标），guard 照样能过 |
| `screen` / `backend` / `device` | | 替身 `Screen`、`SimBackend`、假设备 `stick.fake.FakeDevice` |
| `url` | `str` | 假设备的地址 |
| `start()` / `close()` | | 起停假设备服务；关闭后不能再起 |
| `connect()` | `Session` | 客户端连假设备，`caps = Caps(主屏, cursor=True)`（能闭环），不读写增益存档 |
| `run_plan(d)` | `dict` | 同 `run.run_plan`（坏计划也返回 `ok:false`），结果多一个 `"sim": summary()`；没起就起、跑完关 |
| `summary()` | `dict` | 替身桌面看到的结果，见下表 |

`summary()` 的键：

| 键 | 说明 |
|---|---|
| `cursor` | 当前光标 `[x, y]` |
| `text` | 打出的可见 ASCII（含 `\n` `\t`，美式布局，退格删前一个字） |
| `keys` | 不出字的按键（带 ctrl / alt / gui 修饰、功能键、方向键等），写法同计划的 `key`，如 `"ctrl+s"` |
| `clicks` | `[{"at": [x, y], "button", "count", "mods"?}]`；同一点 500 ms 内的连点合成 `count`；按鼠标键时按着修饰键才有 `mods`（如 `["ctrl"]`），这样的修饰键不再记进 `keys` |
| `drags` | `[{"button", "from": [x, y], "to": [x, y], "mods"?}]` |
| `wheel` | 滚轮累计 `[dx, dy]` |
| `media` | 按过的多媒体键，`hidtl.MEDIA` 的名字（如 `["volume_up"]`） |
| `held` | 还按着的 `{"keys": [...], "buttons": [...]}` |
| `records` | 假设备收到的记录数 |

```python run
from stick_sdk.screen import Rect, WinInfo
from stick_sdk.sim import Sim

note = WinInfo(0x10, "无标题 - 记事本", "Notepad", "notepad.exe",
               rect=Rect(100, 100, 900, 700), client=Rect(108, 150, 892, 692))

with Sim(windows=[note], foreground=0x10) as sim, sim.connect() as dev:
    w = dev.screen.window(cls="Notepad")
    with dev.plan(guard=w.foreground(), frame=w.frame(units=(100, 100))) as p:
        p.click((50, 50))                                 # 客户区里的单位坐标
        p.type("hello\n")
        p.key("ctrl+s")
    assert p.result["ok"]
    s = sim.summary()

assert s["clicks"] == [{"at": [500, 421], "button": "left", "count": 1}]
assert s["text"] == "hello\n" and s["keys"] == ["ctrl+s"]
assert s["held"] == {"keys": [], "buttons": []}
```

前台不对时急停、什么都不打：

```python run
from stick_sdk.screen import Rect, WinInfo
from stick_sdk.sim import Sim

note = WinInfo(0x10, "无标题 - 记事本", "Notepad", "notepad.exe",
               rect=Rect(100, 100, 900, 700), client=Rect(108, 150, 892, 692))
plan = {"plan": 1, "guard": {"foreground": {"class": "Notepad"}},
        "steps": [{"do": "type", "text": "x"}]}

r = Sim(windows=[note], foreground=None).run_plan(plan)
assert r["ok"] is False and r["error"] == "guard_failed"
assert r["sim"]["text"] == ""

r = Sim().run_plan({"plan": 1, "steps": [{"do": "type", "text": "你好"}]})
assert r["error"] == "bad_text" and r["step"] == 1
```

照本机布局跑一份计划文件（要 Windows 真屏幕，只读系统信息）：

```python
import json
from stick_sdk import Screen
from stick_sdk.sim import Sim

d = json.load(open("examples/plans/notepad_hello.json", encoding="utf-8"))
r = Sim.from_screen(Screen()).run_plan(d)
print(r["ok"], r["sim"]["text"], r["sim"]["cursor"])
```

### `SimBackend`

```python
SimBackend(dev, displays, windows=(), foreground=None, cursor=(0, 0), accel=ACCEL)
```

`ScreenBackend` 实现（继承 `FakeBackend`）。每次读光标先回放假设备新收到的时间线：`ABS_X` + `MOVETO` 按 `device_to_screen` 落到主屏；`MOVE` 按 `accel` 放大并夹在显示器里；键、鼠标键、滚轮、`RELEASE_ALL` 都记下。`dev` 是 `stick.fake.FakeDevice`。测试可以随时改 `displays_` / `windows_` / `foreground_`（巡检照读）或 `accel`；`downs` / `ups` / `reads` 记下每次按下、松开、读光标时的位置。`summary()` 同 `Sim.summary()`。

### `ACCEL`

```python
ACCEL = [(0, 0.7), (3, 0.75), (8, 1.05), (20, 1.7), (100, 2.6)]
```

默认加速曲线：每帧计数 → 像素/计数，分段线性，近似 Windows「提高指针精确度」。

## 10. 计划可视化 viz

`stick_sdk.viz`（sdk.md 第 10.2 节）：只编译不执行，画成一个自包含的 HTML（内联 SVG，不引外部脚本与字体，亮 / 暗两套配色）：桌面图（显示器、窗口与 `frame`、指针路径、按键与点击标记、步骤编号）、时间轴（步骤、键、鼠标键、滚轮、同步点几条泳道）、顶部摘要。命令行 `stick-sdk show PLAN.json`。

### `trace`

```python
trace(compiled, screen, caps, start_cursor=None, plan=None) -> dict
```

把编译结果按规划时刻展开。

| 参数 | 类型 | 说明 |
|---|---|---|
| `compiled` | `Compiled` | 编译结果（用到 `Segment.owners`） |
| `screen` `caps` | | 编译时用的屏幕与能力 |
| `start_cursor` | `(int, int) \| None` | 起始光标 |
| `plan` | `Plan \| dict \| None` | 给了就按它填 `steps` 的 `do`，并补齐没有记录的步骤；不给时 `do` 为 `None` |

返回：

| 键 | 说明 |
|---|---|
| `duration_ms` | 总时长 |
| `path` | `[[t, x, y, est], ...]`；`est` 为真表示相对移动的估计点 |
| `keys` | `[{"key", "down", "up", "step"}]`；没松开的 `up` 为 `None`；多媒体键也在这里，`key` 写作 `media:volume_up` |
| `buttons` | `[{"button", "down", "up", "at", "step"}]` |
| `wheel` | `[{"t", "dx", "dy", "at", "step"}]` |
| `syncs` | `[{"t", "target", "step"}]` |
| `steps` | `[{"i", "do", "start", "end"}]`：步骤的执行时段 |

`step`、`i` 从 1 起；位置未知的 `at` 为 `None`。

### `render_html`

```python
render_html(plan, compiled, screen, caps, start_cursor=None, title=None) -> str
```

完整的 HTML 文本。`plan` 可以是 `Plan` 或计划 JSON；`title` 省略为「计划预览」。

### `show`

```python
show(plan, session, path) -> Path
```

`session.compile(plan)` → 写 UTF-8 的 HTML 文件 `path`（目录不存在就建），返回路径。只编译，不碰设备。

```python run
import pathlib
import tempfile

from stick_sdk import viz
from stick_sdk.sim import Sim

with Sim() as sim, sim.connect() as dev:
    p = dev.plan()
    p.move_to((200, 200)).click((400, 300)).type("ok")
    c = p.compile()
    t = viz.trace(c, dev.screen, dev.caps, plan=p)
    html = viz.render_html(p, c, dev.screen, dev.caps, title="示例")
    out = viz.show(p, dev, pathlib.Path(tempfile.mkdtemp()) / "plan.html")

assert [s["do"] for s in t["steps"]] == ["move_to", "click", "type"] and t["duration_ms"] > 0
b = t["buttons"][0]
assert b["button"] == "left" and b["at"] == [400, 300] and b["step"] == 2
assert "<svg" in html and out.exists()
```

## 11. 增益存档 gainstore

`stick_sdk.gainstore`（sdk.md 第 10.3 节）：增益是本机鼠标设置与显示器的属性，与是哪一台设备无关，所以按「显示器布局 + 鼠标设置」的签名存在一个 JSON 文件里，跨会话、跨 MCP 调用复用。会话打开 `persist_gain` 时自动读写；`Sim` 不读不写。命令行 `stick-sdk gain`。

文件格式：`{"version": 1, "entries": {key: {"sig", "gain": GainModel.to_dict(), "updated": ISO 时间, "updates": 累计次数}}}`；写入时先写临时文件再替换。

| 名称 | 签名 | 说明 |
|---|---|---|
| `HOME_ENV` | `"STICK_SDK_HOME"` | 存放目录的环境变量；默认 Windows `%LOCALAPPDATA%\stick-sdk`，别处 `~/.local/share/stick-sdk` |
| `VERSION` | `1` | 文件格式版本 |
| `path` | `path() -> Path` | `<目录>/gain.json` |
| `signature` | `signature(screen) -> dict` | `{"displays": [[l,t,r,b,primary], ...], "mouse": {"speed": 1–20, "accel": [t1,t2,on]}}`；显示器按位置排序；鼠标设置读 `SystemParametersInfoW`，非 Windows 为 `None` |
| `key_of` | `key_of(sig) -> str` | `sha1(json.dumps(sig, sort_keys=True))` 的前 12 位 |
| `load` | `load(sig) -> GainModel \| None` | 没有、文件坏、档数对不上都返回 `None`（只记日志） |
| `save` | `save(sig, model) -> None` | 写入或更新这一条，`updates` 加一；写失败抛 `OSError` |
| `entries` | `entries() -> list[dict]` | 全部条目（每条带 `key`），按 `updated` 新到旧 |
| `reset` | `reset(key=None) -> int` | 删一条或全部，返回删了几条 |

```python run
import os
import tempfile

os.environ["STICK_SDK_HOME"] = tempfile.mkdtemp()         # 示例用临时目录，不动本机存档
from stick_sdk import GainModel, gainstore

sig = {"displays": [[0, 0, 1920, 1080, True]], "mouse": None}
assert gainstore.load(sig) is None
g = GainModel()
g.gains[3] = 2.4
gainstore.save(sig, g)
assert gainstore.load(sig).gains[3] == 2.4
e = gainstore.entries()[0]
assert e["key"] == gainstore.key_of(sig) and e["updates"] == 1
assert gainstore.reset() == 1 and gainstore.entries() == []
```

## 12. 其他模块

| 模块 | 公开接口 | 说明 |
|---|---|---|
| `stick_sdk.verify` | `Recorder(source=None, settle_s=0.15)`：`start()` `stop()` `verify(records)`，也是上下文管理器；`expected(records) -> Expected`；`compare(expected, events) -> dict` | 本机核对（sdk.md 第 8 节）：执行期间用 Raw Input 只收本设备的输入，结束后与编译出的记录比对；非 Windows 或读不到本设备时 `verify()` 返回 `{"ok": None, "skipped": 原因}`。鼠标步骤的 `mods` 照样进键序列比对；多媒体键（Consumer）不比对，只在 `note` 里写一句 |
| `stick_sdk.selftest` | `run(session=None, pointer=True, progress=None) -> dict` | 体检，返回 `{"ok","elapsed_ms","checks":[{"name","ok","value","detail","ms"}]}`；检查项见 README「命令行」 |
| `stick_sdk.mcp_server` | `main()` | MCP 服务 `stick-sdk-mcp`；工具（`screen` `windows` `run_plan` 单步工具 `stop`）见 README。只有键盘鼠标的工具；手柄与宏走硬件层 `stick-mcp` 的 `stick_pad_send`、`stick_macro_*`、`stick_usb` |
| `stick_sdk.cli` | `main()` | 命令行 `stick-sdk`，见 README |

## 13. 错误码

`StickError` 的 `code`，也是失败结果里的 `error`。

意图层的码（sdk.md 第 6 节）：

| 码 | 含义 | 附带 |
|---|---|---|
| `not_local` | 设备不在本机（插在另一台电脑上），计划却用了 `guard` 或窗口 `frame`：它们查的是本机窗口，不是设备那台的，所以什么都不执行（`dry_run` 也报）。改法：设备插到本机，或在设备那台电脑上运行 SDK，或改用主屏物理像素坐标（`rect` 形式的 `frame`） | `uses`（`local_only` 的结果）、`device_local` |
| `guard_failed` | 前提不满足：开始前或巡检时前台不对、点不在窗口里或被挡住；`frame` 的窗口找不到也报它。执行中发现时立即急停 | `checkpoint`（第几次巡检，0 = 开始前）、`segment`（执行到第几段，从 1 起）、`guard_checks` |
| `unreachable_point` | 坐标不在任何显示器内 | `step`、`point` |
| `no_pointing` | 目标不在绝对指针范围，且读不到本机光标；同步点读不到光标也报 | `step`、`point` |
| `bad_plan` | 计划格式不合法，或编译自检失败 | `step`（步骤错误时） |
| `bad_text` | `type` 的文字含美式键盘打不出的字符 | `step` |
| `not_reached` | 闭环指向在 6 步（`pointing.MAX_STEPS`）内没到达 | `step`、`cursor`、`target` |

SDK 模块的其他码：

| 码 | 来源 |
|---|---|
| `bad_args` | `GainModel.from_dict` 档数对不上；`humanize` 参数越界 |
| `bad_action` | `humanize` 的文字打不出、鼠标键名认不出 |
| `no_device` | 会话没有设备（`Session` 既没有 `client` 也没有 `connect`），或硬件层还没配对设备 |
| `wrong_usb_mode` | 设备的 USB 模式和要做的事对不上：按屏幕坐标的计划要 `hid`，`Session.pad` 要 `xinput`。`message` 写怎么切（`Session.usb`），附带 `usb`（当前模式）。什么都不发 |

硬件层透出的码（原样返回）：

| 码 | 含义 |
|---|---|
| `hid_locked` | 设备没解锁（会话自动解锁，一般见不到） |
| `not_mounted` | 电脑没认到设备（键盘鼠标或手柄）：USB 没插，或模式是 serial |
| `hid_stopped` | 设备被急停（按键、`stop`、别的主机）；带 `stopped` |
| `hid_lease_expired` | 解锁租约到期，设备已清队列、松开并上锁 |
| `unreachable` | 连不上设备 |
| `unknown_device` `ambiguous_device` | 设备编号没配对过；对得上多台或有多台没指定 |
| `timeout` | 等设备执行超时 |
| `unsupported` | 固件不支持时间线或 RELEASE_ALL，要先升级 |
| `bad_action` | 设备拒收某条时间线记录（`timeline` 步骤原样下发时）；`Pad.send` 的手柄动作写错 |
| `busy` | `Session.usb` 切换时设备被别的程序解锁着；独占模式下别的程序在借用 |
| `bad_mode` | `Session.usb` 的模式名不是 `hid` / `xinput` / `serial` |
| `bad_macro` `conflict` `not_found` | `Macros`：宏不合规（`data["errors"]`）；设备上同名的宏 `rev` 不同（`remote_rev`、`local_rev`）；没有这个宏 |
| `no_player` `macro_error` | `Macros`：设备上没装宏播放器；播放器报的错（宏读不到、和 USB 模式不同种、应用按键被急停暂停） |

执行失败的结果：

```json
{"ok": false, "error": "guard_failed", "message": "前台不是 Notepad（现在是 …）", "run": "r_20261130_153012_ab12",
 "planned_ms": 1200, "seed": null, "elapsed_ms": 214, "segments": [...], "checkpoint": 1, "segment": 1,
 "guard_checks": 2, "stopped": {"why": "host"}, "device_local": true}
```

| 键 | 说明 |
|---|---|
| `error` `message` | 码与中文原因 |
| `step` | 出错的第几步，从 1 起（步骤相关的错误才有） |
| `run` `planned_ms` `seed` | 同成功结果；预编译就失败时只有 `run` |
| `elapsed_ms` `segments` | 失败前的用时与已上传的段 |
| `segment` `guard_checks` | 执行到第几段（从 1 起）、巡检次数 |
| `device_local` | 同成功结果 |
| `stopped` | 设备停下的原因（`{"why": ...}`），没停为 `None` |

## 14. 手柄与宏

设备的 USB 模式是 `xinput` 时，整个设备只当一个 XInput 手柄（与 Xbox 360 手柄兼容），没有键盘鼠标；模式是 `hid` 时相反。所以：

| 会话的入口 | 要的 USB 模式 | 模式不对时 |
|---|---|---|
| `dev.plan()` / `dev.run()`（按屏幕坐标的计划） | `hid` | 结果 `error: "wrong_usb_mode"`（`dev.plan()` 抛 `PlanFailed`），`message` 写怎么切回 |
| `dev.pad`（手柄动作） | `xinput` | 抛 `wrong_usb_mode`，`message` 写怎么切过去 |
| `dev.macros`（设备上的宏） | 都行 | 只列、只运行和当前模式同种的宏：`hid` 是键盘宏，`xinput` 是手柄宏 |

看与切换模式用 `dev.usb()`（[第 2 节](#session) `Session` 的方法表）：`dev.usb()` 只看；`dev.usb("xinput")` / `dev.usb("hid")` 切换，设备会重启，默认等它重新上线、电脑重新认到它才返回；已经是那个模式就什么都不做。

`Pad` 与 `Macros` 是硬件层（`stick.pad`、`stick.webops`、`stick.macro`）的薄封装，规则都在硬件层：动作的写法与展开见仓库的 `docs/pad-actions.md`，宏 JSON 见 `docs/web.md` 第 7 节。它们成功返回 `dict`（含 `ok`），出错抛 `StickError`，不像 `Session.run` 那样返回 `ok:false`。

### `Pad`

```python
class Pad            # 不直接构造：用 dev.pad
```

会话的手柄。解锁走会话的共用租约（同 `Session.run`：按需解锁、只延长不缩短），`with connect()` 退出时回中、上锁。

手柄动作：一个对象是一个动作，键名说做什么、值说对谁做。一串动作里一个做完做下一个。

| 动作 | 含义 |
|---|---|
| `{"btn": "a", "dur": "4f"}` | 按一下：按下、按住 `dur`（省略 `"4f"`）、松开 |
| `{"btn_down": "lb"}` / `{"btn_up": "lb"}` | 只按下 / 只松开 |
| `{"mash": "a", "hz": 15, "dur": 2000}` | 连发：每秒按 `hz` 下，连按 `dur` |
| `{"trigger": "rt", "value": 1, "dur": 0}` | 扳机 `lt` / `rt` 压到 `value`（0–1）并保持；`dur` 不为 0 时用这么久压过去 |
| `{"stick": "left", "dir": "up_right", "r": 0.7, "dur": "5f"}` | 摇杆 `left` / `right` 推到某处并保持。方向写 `dir` 加力度 `r`（0–1），或写 `x`、`y`（各 −1–1，向右、向上为正）；`dur` 不为 0 时滑过去，可带 `"ease": "smooth"` |
| `{"flick": "left", "dir": "down", "dur": "6f"}` | 拨一下：推到那里，过 `dur` 回中 |
| `{"motion": "left", "seq": "236", "step": "2f", "hit": "x"}` | 搓招：依次推过 `seq` 里的方向（数字键盘位置，5 是中），最后一个方向上按 `hit` |
| `{"circle": "right", "turns": 1, "dur": 4000, "r": 0.6}` | 转圈；`dur` 写 `"until"` 时改写 `period`（一圈多久） |
| `{"wave": ...}` / `{"path": "right", "pts": [[0, 0, 0], [300, 1, 0]]}` | 摆动 / 按点走的轨迹 |
| `{"neutral": true}` | 全部回中：松开全部键、扳机归零、两个摇杆回中 |
| `{"wait": 500}` | 等这么久 |
| `{"together": [[...], [...]]}` | 同时：2–4 条轨，每条是一串动作，一起开始 |

键名：`a` `b` `x` `y` `lb` `rb` `ls` `rs` `start` `back` `guide` `dpad_up` `dpad_down` `dpad_left` `dpad_right`。方向名：`up` `down` `left` `right` `up_left` `up_right` `down_left` `down_right`。时长：数字是毫秒，`"4f"` 这样的字符串是帧（按 `fps` 换算）。花时间的动作可带 `"async": true`（不等它做完，和后面的同时做）。连发、转圈、摆动的 `dur` 与 `wait` 可以写 `"until"`（一直做下去，只能是所在那一串的最后一步）。全部字段与取值范围以硬件层为准（`stick.hidtl.from_pad_actions`）。

| 方法 | 返回 | 说明 |
|---|---|---|
| `send(actions, *, replace=None, fps=60, deadzone="none", hold_max=60, dry_run=False)` | `dict` | 发一串动作并等做完（`stick.pad.send`）。详见下 |
| `press(button, dur="4f")` | `dict` | 按一下，= `send([{"btn": button, "dur": dur}])` |
| `hold(button)` / `release(button)` | `dict` | 按住不放 / 松开，= `btn_down` / `btn_up` |
| `stick(side, *, dir=None, r=1.0, x=None, y=None, dur=0, ease=None)` | `dict` | 推摇杆并保持：给 `dir`（加 `r`），或给 `x`、`y`（只给一个时另一个是 0）；都不给 = 回中 |
| `trigger(side, value, dur=0)` | `dict` | 压扳机并保持；`value` 0 是松开 |
| `neutral()` | `dict` | 全部回中，不上锁 |
| `state()` | `dict` | 电脑现在读到的手柄（`stick.pad.state`），只读、不解锁 |
| `stop()` | `dict` | 停下：手柄回中并上锁（正常收尾，不是急停） |

`send` 的参数：

| 参数 | 说明 |
|---|---|
| `actions` | 动作列表。写错抛 `bad_action`（`message` 写第几个动作、哪里不对），一个都不发、不解锁 |
| `replace` | 省略 = 排在设备上正在做的后面；`True` = 替换（排着的扔掉，正在变化的停在当前值，这一批从现在开始，不回中）；`"keep"` = 只扔排着的，正在变化的接着做 |
| `fps` | 帧数按每秒几帧换算：30 / 60 / 120 |
| `deadzone` | `"xinput"`：摇杆值按 XInput 死区映射（力度 0.5 在游戏里约等于推一半）；`"none"`：原样发 |
| `hold_max` | 以 `"until"` 结束时，最长替它给租约续期多少秒（1–600） |
| `dry_run` | 只算不发，不连设备、不看 USB 模式：返回 `{"ok","dry_run","actions","ms","until","records","steps"}`，`steps` 是每条通道在什么时刻做什么 |

`send` 返回硬件层的结果，常用的键：`ok`、`actions`（几个动作）、`ms`（这批共多久）、`until`（是否以一直做下去结束）、`hold_s`（替它给租约续期最长多久，`until` 时才有）、`hid`（做完时的 `GET /v1/hid`）。

保持多久：

- 推住的摇杆、压住的扳机、按住的键会一直保持，到别的动作接管、`neutral()`、`stop()` 或会话收尾为止。但设备有自己的安全规则：约 30 秒没有新的 `send`，它会自己回中。
- 要保持更久，让这一串以 `"until"` 结束，如 `[{"btn_down": "a"}, {"wait": "until"}]`。这时 `send` 不等它，后台替它给租约续期，最长 `hold_max` 秒；期间每次 `send` 重新计时；到时间没有新的 `send` 就上锁回中。
- `stop()`：不再给租约续期，归还会话的租约。没有别的程序在用设备就上锁（排着的清掉、手柄回中），返回 `{"ok": true, "locked": true, ...}`；还有别的程序在用（共用租约）就只回中、不上锁，返回 `{"ok": true, "locked": false, "others": [持有者名]}`。之后再 `send` 会重新解锁。
- 急停用 `dev.stop()`：手柄同样回中，但会暂停设备上应用的 HID（宏播放器要长按 BOOT 约 1 秒恢复）。

`state()` 的键：`ok`、`mounted`（电脑认到手柄没有）、`armed`、`buttons`（按着的键名）、`lt` `rt`（0–255）、`lx` `ly` `rx` `ry`（−32768–32767，向右、向上为正）、`segs`（正在变化的片段 `{"ch","curve","left_ms"}`，一直做下去的 `left_ms` 为 `null`）、`rumble` `led`（电脑发来的震动与玩家灯）。

错误：`wrong_usb_mode`（设备不在手柄模式，`data["usb"]` 是当前模式；什么都不发、不解锁）、`bad_action`、`bad_args`（`hold_max` 越界）、`not_mounted`（电脑没认到手柄），以及硬件层的 `hid_stopped`、`hid_lease_expired`、`unreachable` 等。

```python run
from stick_sdk.sim import Sim

with Sim(usb="xinput") as sim, sim.connect() as dev:      # 替身里的假设备在手柄模式
    assert dev.usb()["usb"] == "xinput"
    plan = dev.pad.send([{"btn": "a"}, {"circle": "right", "turns": 1, "dur": 400}], dry_run=True)
    assert plan["ms"] == 67 + 400 and plan["until"] is False     # 只算不发

    dev.pad.hold("lb")
    dev.pad.trigger("rt", 1)
    dev.pad.send([{"stick": "left", "dir": "up", "dur": 100}])   # 100 毫秒滑到正上方，推住
    st = dev.pad.state()
    assert st["buttons"] == ["lb"] and st["rt"] == 255 and (st["lx"], st["ly"]) == (0, 32767)

    dev.pad.send([{"circle": "right", "period": 300, "dur": "until"}], hold_max=30)   # 一直转，不等它
    assert dev.pad.state()["segs"][0]["left_ms"] is None
    r = dev.pad.stop()                                           # 回中、上锁
    st = dev.pad.state()
    assert r["locked"] and not st["armed"] and st["buttons"] == [] and st["segs"] == []
```

模式不对时的两种报错：

```python run
from stick.client import StickError
from stick_sdk import PlanFailed
from stick_sdk.sim import Sim

with Sim() as sim, sim.connect() as dev:                  # 键盘鼠标模式：没有手柄
    try:
        dev.pad.press("a")
    except StickError as e:
        assert e.code == "wrong_usb_mode" and 'usb("xinput")' in e.message

with Sim(usb="xinput") as sim, sim.connect() as dev:      # 手柄模式：没有键盘鼠标
    try:
        with dev.plan() as p:
            p.type("hi")
    except PlanFailed as e:
        assert e.code == "wrong_usb_mode" and 'usb("hid")' in e.message
```

真设备上（会真的让电脑收到手柄输入，前台的游戏会响应）：

```python
from stick_sdk import connect

with connect() as dev:
    dev.usb("xinput")                                     # 设备重启；已经是手柄模式就什么都不做
    dev.pad.press("a")
    dev.pad.send([{"stick": "left", "dir": "up", "dur": 300}, {"wait": 1000}, {"neutral": True}])
    dev.usb("hid")                                        # 用完切回键盘鼠标
```

### `Macros`

```python
class Macros         # 不直接构造：用 dev.macros
```

设备上的宏（由设备上的宏播放器播，应用 `macro`）。宏是一份 JSON：`{"name", "kind"?, "mode": "once" | "loop", "steps": [...]}`。键盘宏的步骤是 `tap` / `text` / `click` 等；手柄宏顶层写 `"kind": "gamepad"`，步骤是上面的手柄动作，另可带 `label`、用 `{"repeat": n, "steps": [...]}`，顶层可写 `fps`、`deadzone`。宏只在同种的 USB 模式下列出与运行。宏由设备自己播，不占会话的解锁租约：只管宏的会话退出时不上锁，不打断正在播的宏。

参数 `sd=True` 指 TF 卡上的宏，否则是设备存储区里的。

| 方法 | 返回 | 说明 |
|---|---|---|
| `list(all_kinds=False)` | `dict` | 列宏（`stick.webops.macro_ls`）：`fs`、`sd`（没卡为 `None`）两组，每项带 `name` `kind` `mode` `steps` `expanded` `rev` `current`；另有 `current`（当前宏）、`player`（播放器状态）、`usb`、`kind`（这次列的种类）、`hidden`（没列出来的另一种有几个）。`all_kinds=True` 两种都列 |
| `get(name, sd=False)` | `dict` | 取一个宏：`{"ok","name","where","path","size","doc"}`，`doc` 是宏对象；宏有错时多一个 `errors`。没有抛 `not_found` |
| `check(doc)` | `list[str]` | 本机校验（`stick.macro.check`），不连设备。返回错误列表，每条带位置与改法；空 = 合法 |
| `put(doc, *, name=None, sd=False, force=False)` | `dict` | 校验后上传。宏名取 `name`，省略取 `doc["name"]`。设备上已有同名的宏时，`doc` 要带它的 `rev`（先 `get` 取回来改），不同抛 `conflict`；`force=True` 覆盖。上传的那份 `rev` 加 1。不合规抛 `bad_macro`（`data["errors"]` 是全部错误） |
| `plan(doc=None, *, name=None, sd=False, trace=20)` | `dict` | 试走：播放器按真正播放的规则解析、展开，报 `mode`、`objects`、`total`（展开后一轮步数）、`est_ms`、`trace`（前几步各做什么），不按键、不改当前宏。给 `doc`（不上传）或 `name`，二选一 |
| `select(name, sd=False)` | `dict` | 设为当前宏：之后人单击设备的 BOOT 键就运行它 |
| `run(name=None, *, sd=False, rounds=None)` | `dict` | 运行：不给 `name` 跑当前宏；给了就试运行那个宏（不改当前宏，跑一遍）。`rounds`（1–20）跑几轮后停。发出命令就返回，不等宏跑完。**会真的按键或发手柄输入** |
| `stop()` | `dict` | 停下正在跑的宏：`was_running` 说停之前有没有宏在跑 |
| `delete(name, sd=False)` | `dict` | 删一个宏。没有抛 `not_found` |

`plan`、`select`、`run` 要设备上装着宏播放器；它没在跑会先启动它（前台若是别的应用会被停掉）。没装抛 `no_player`；播放器报的错（宏读不到、和 USB 模式不同种、应用按键被急停暂停）抛 `macro_error`。

```python run
from stick.client import StickError
from stick_sdk.sim import Sim

jump = {"name": "连跳", "kind": "gamepad", "mode": "once",
        "steps": [{"btn": "a"}, {"wait": "10f"}, {"btn": "a"}, {"neutral": True}]}
fill = {"name": "填单", "steps": [{"tap": "A", "mods": ["ctrl"]}, {"text": "hi"}]}      # 键盘宏

with Sim(usb="xinput") as sim, sim.connect() as dev:
    m = dev.macros
    assert m.check(jump) == [] and m.check(fill) == []
    assert "nope" in m.check({"kind": "gamepad", "steps": [{"btn": "nope"}]})[0]

    assert m.put(jump)["rev"] == 1
    m.put(fill)
    ls = m.list()                                         # 手柄模式：只列手柄宏
    assert [x["name"] for x in ls["fs"]] == ["连跳"] and ls["kind"] == "gamepad" and ls["hidden"] == 1
    assert len(m.list(all_kinds=True)["fs"]) == 2

    doc = m.get("连跳")["doc"]                            # 改已有的宏：取回来（带 rev）改了再传
    doc["mode"] = "loop"
    assert m.put(doc)["rev"] == 2
    try:
        m.put(jump)                                       # 不带设备上的 rev：冲突
    except StickError as e:
        assert e.code == "conflict"

    m.delete("连跳")
    assert m.list()["fs"] == []
```

真设备上：

```python
from stick_sdk import connect

with connect() as dev:
    r = dev.macros.plan(name="连跳")                      # 试走：不按键
    print(r["total"], r["est_ms"], r["trace"])
    dev.macros.select("连跳")                             # 设为当前：之后单击 BOOT 就运行
    dev.macros.run("连跳", rounds=2)                      # 现在就跑两轮
    dev.macros.stop()
```
