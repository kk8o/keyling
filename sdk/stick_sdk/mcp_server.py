"""stick-sdk 的 MCP 服务（docs/sdk.md 第 7 节）：以 run_plan 为主，一份计划一次执行；单步工具是一步的计划。
硬件层的连接与结果格式沿用 stick-mcp 的 client_for / tool_result 与注解。"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated, Any, Callable, Literal, Optional, Union

from mcp.server.mcpserver import MCPServer
from mcp.types import CallToolResult
from pydantic import Field
from stick import ops
from stick.mcp_server import DANGER, RO, Device, Key, Url
from stick.mcp_server import client_for as _client
from stick.mcp_server import tool_result as _do

from . import run
from .screen import Screen, WindowQuery

_POINTING = ("主屏上用绝对指针一次到位；副屏也能指：设备插在本机（跑本服务的这台 Windows）时先绝对移到主屏边缘、"
             "再读光标相对闭环逼近（多几次往返，稍慢）。设备不在本机且目标不在主屏才报 no_pointing，"
             "不在任何显示器报 unreachable_point。")
_NOT_LOCAL = ("设备不在本机（screen 的 device_local 为 false，插在另一台电脑上）时：屏幕坐标指的是设备那台电脑的主屏，"
              "本服务读到的窗口、前台、副屏都是这台电脑的；带 guard 或 frame.window 的计划一律报 not_local、什么都不执行，"
              "只能用主屏物理像素坐标（frame 可用 rect 形式），执行前自己确认那台电脑的前台窗口。")
_RESULT = ("返回 ok、run、planned_ms、elapsed_ms、seed、segments（每段 seq、tag「run.段号」、records、planned_ms、"
           "steps [第一步, 最后一步]（从 1 起）、checkpoint、sync）、cursor（结束时光标）、stopped（null）、"
           "syncs（同步点往返次数，没有副屏闭环时为 0）、pointing（每个闭环目标的 step、target、from、steps、error_px、gain，"
           "没有时为 []）、guard_checks（巡检次数）、renewals（租约续期次数）、device_local（设备是否插在本机：true / false / null）；"
           "verify=true 时另有 verify；执行中急停过（guard_failed、stop）另有 app_paused=true 与 resume（怎么恢复设备上应用的 HID，要告诉用户）。"
           "失败 ok=false 带 error、message，按情况带 step（出错的第几步，从 1 起）、segment（执行到第几段，从 1 起）、"
           "checkpoint（第几次巡检，0 = 开始前）、guard_checks、stopped。")

INSTRUCTIONS = f"""键灵的软件层 SDK（stick-sdk）：按屏幕坐标移动、点击、拖动、打字、按键、滚动。会真的操作插着设备的电脑，只在用户要求时用。
推荐流程：
  1. 看清目标：screen 看显示器、前台窗口、光标与 device_local（设备是否插在本机）；windows 列出可见顶层窗口（class、process、title、客户区、在哪块屏），选定目标。
  2. 组一份计划：guard 写上 foreground（目标必须在前台）或 within（所有点必须落在目标窗口里、没被挡住）；
     坐标用 frame 绑到目标窗口客户区的单位坐标，窗口挪了也不用改计划。
  3. 可先 run_plan 带 "dry_run": true 只编译不执行，看规划时长 planned_ms、段与统计。
  4. run_plan 执行；需要确认设备真的发出了计划里的输入时加 "verify": true（Windows、设备插在本机才有效）。
  5. 看结果里的 cursor（结束时光标）、pointing（副屏闭环明细）、verify（核对结论）；失败看 error 与 step。
- 只看不动用 screen / windows（只读，不碰设备）。
- 多步操作交一份计划给 run_plan 一次执行（编译成时间线一批下发，比逐步调用快得多）；单步工具 move_to / click_at /
  drag_path / type_text / press_keys / scroll 只适合一两步的简单操作。stop 立即急停。
- 坐标是屏幕物理像素（虚拟桌面，主屏左上为 0,0）；run_plan 带 frame 时是该窗口区域里的单位坐标。
- {_POINTING}
- {_NOT_LOCAL}
- run_plan 的 guard 在开始前查一次，执行期间每 checkpoint_ms（默认 200）再查一次；不满足立即急停并报 guard_failed。
- 自动解锁、执行中续期，结束（正常、出错、急停）一定松开全部并上锁；不用先 stick_hid_arm。
- 打字前确认目标电脑的输入法是英文：中文输入法在中文模式时会把英文字母吞进候选框。
- stop 是急停（清队列、松开、上锁）；硬件层 stick-mcp 的 stick_stop 是停设备上的 Lua 应用，两者不同。
- 风格默认 {{"kind":"robot"}}（精确快速）；要像人用 {{"kind":"human","wpm":55,"typos":0,"think":[150,600],"seed":N}}。
- 这里的工具都按键盘鼠标发，要设备的 USB 模式是 hid；设备在手柄模式（xinput，只当一个 XInput 手柄）时它们报 wrong_usb_mode。
  手柄动作走硬件层 stick-mcp 的 stick_pad_send，手柄宏走 stick_macro_*，切换模式用 stick_usb；写 Python 用 session.pad / session.macros。"""

mcp = MCPServer("stick-sdk", instructions=INSTRUCTIONS)

# 测试注入点：返回替身 Screen 的工厂；None = 真屏幕（run 里由 connect 自己建，本机能读光标）。
SCREEN: Optional[Callable[[], Screen]] = None


def _screen_arg() -> Optional[Screen]:
    return SCREEN() if SCREEN else None


_RESUME = "设备上应用的 HID 已暂停（急停所致）：人长按设备的 BOOT 键约 1 秒（单击也能恢复，但会同时运行当前宏），或重启那个应用（如 stick-mcp 的 stick_start macro）才恢复"


def _mark_app_paused(r, c):
    """急停会暂停设备上应用的 HID（如宏播放器按 BOOT 不再发键）：暂停了就在结果里写明怎么恢复。
    结果里已有 app_paused（新固件的 disarm / lock 回复带回）就直接用；没有（旧固件）才再查一次 GET /v1/hid。"""
    if not isinstance(r, dict):
        return r
    if "app_paused" in r:
        paused = bool(r.pop("app_paused"))
    else:
        try:
            paused = bool(c.hid().get("app_paused"))
        except Exception:  # noqa: BLE001  读不到 HID 状态就不写，不影响结果
            paused = False
    if paused:
        r["app_paused"] = True
        r["resume"] = _RESUME
    return r


def _run(plan: dict, device, url, key) -> CallToolResult:
    """先校验计划、再按需连设备（run.run_plan 惰性连接）：dry_run、坏计划、not_local 都不碰网络；
    真连过设备才补 app_paused / resume。"""
    def go():
        got: list = []

        def connector():
            got.append(_client(device, url, key))
            return got[0]
        r = run.run_plan(plan, screen=_screen_arg(), connector=connector)
        return _mark_app_paused(r, got[0]) if got else r
    return _do(go)


def _one(step: dict, style: Optional[dict], verify: bool, device, url, key) -> CallToolResult:
    """一步的计划。"""
    plan: dict = {"plan": 1, "steps": [step]}
    if style:
        plan["style"] = style
    if verify:
        plan["verify"] = True
    return _run(plan, device, url, key)


_VERIFY = ("执行期间用 Raw Input 核对设备实际发出的输入（键、鼠标键、指针、时序），结果多一个 verify 段："
           "{ok, keys, buttons, pointer, timing, note}；只在 Windows、设备插在本机时有效，"
           '否则 verify 为 {"ok": null, "skipped": 原因}，不影响执行')


_IME = "打字前确认目标电脑的输入法是英文（中文输入法在中文模式时会把英文字母吞进候选框）。"

StyleArg = Annotated[Optional[dict[str, Any]], Field(
    description='风格；省略 = {"kind":"robot"} 精确快速。像人：{"kind":"human","wpm":55,"typos":0,'
                '"think":[150,600],"seed":N}（同一种子同一轨迹）')]
VerifyArg = Annotated[bool, Field(description="true：" + _VERIFY)]
X = Annotated[int, Field(description="屏幕 x（物理像素，主屏左上为 0,0）")]
Y = Annotated[int, Field(description="屏幕 y（物理像素）")]
Button = Annotated[Literal["left", "right", "middle", "back", "forward"],
                   Field(description="鼠标键（back / forward 是侧键：后退 / 前进）")]
Mods = Annotated[Optional[list[str]], Field(
    description='按住的修饰键（ctrl shift alt gui，右边的加 r 如 rctrl；win / cmd 同 gui），'
                '如 ["ctrl"] 是 ctrl+点击；先按下、做完鼠标动作再松开')]


def _inline_refs(node, defs: dict, depth: int = 0):
    """把 {"$ref": "#/$defs/x"} 换成 defs[x] 的内容（递归展开；计划结构没有自引用，深度上限只防万一）。"""
    if depth > 20:
        return node
    if isinstance(node, dict):
        ref = node.get("$ref")
        if isinstance(ref, str) and ref.startswith("#/$defs/") and ref[8:] in defs:
            rest = {k: v for k, v in node.items() if k != "$ref"}
            return {**_inline_refs(defs[ref[8:]], defs, depth + 1), **_inline_refs(rest, defs, depth + 1)}
        return {k: _inline_refs(v, defs, depth + 1) for k, v in node.items()}
    if isinstance(node, list):
        return [_inline_refs(v, defs, depth + 1) for v in node]
    return node


def _plan_schema() -> dict:
    """计划的 JSON Schema（docs/plan-schema.json；装成安装包时随包带 stick_sdk/plan-schema.json），
    展开内部引用后作为 run_plan 的 plan 参数结构给 Agent 看。读不到就不给（只剩文字说明）。"""
    here = Path(__file__).resolve().parent
    for f in (here / "plan-schema.json", here.parent / "docs" / "plan-schema.json"):
        if f.is_file():
            d = json.loads(f.read_text(encoding="utf-8"))
            defs = d.pop("$defs", {})
            for k in ("$schema", "$id", "title", "description"):
                d.pop(k, None)
            return _inline_refs(d, defs)
    return {}


PLAN_SCHEMA = _plan_schema()
_ACT = ("会真的操作插着设备的电脑，只在用户要求时用。坐标是屏幕物理像素。" + _POINTING +
        "自动解锁，结束时松开全部并正常上锁（不暂停设备上应用的 HID；执行中急停过才会暂停）。" + _RESULT +
        "多步操作请用 run_plan 一次交完。")
_PLAN = """按一份计划执行一串输入（docs/sdk.md 第 3 节），一次编译、一批下发。多步操作首选它。
会真的操作插着设备的电脑，只在用户要求时用。自动解锁、执行中续期，结束（正常、出错）一定松开全部并上锁；
正常收尾不暂停设备上应用的 HID（宏播放器照常响应 BOOT）；执行中急停过（guard_failed、stop）会暂停，
这时结果带 app_paused=true 与 resume（怎么恢复），收尾要告诉用户。
计划：{"plan":1, "style"?:风格, "guard"?:前提, "frame"?:坐标系, "checkpoint_ms"?:200, "dry_run"?:true, "verify"?:true,
"keyset"?:"87", "steps":[..]}
- 坐标：省略 frame 时 at / path 是屏幕物理像素；frame={"window":{"class":"MSPaintApp"},"area":"client",
  "units":[400,300],"fit":"contain","margin":40} 时是该窗口区域里的单位坐标（fit 也可 stretch；或 {"rect":[l,t,r,b],"units":..}）。
- guard：{"foreground":{"class"|"process"|"title":..,"match":"exact|contains"}} 前台窗口必须匹配；
  {"within":{"window":{..},"area":"client"}} 所有点必须落在该窗口区域且没被挡住。开始前查一次，不满足报 guard_failed、什么都不执行；
  执行期间每 checkpoint_ms 毫秒（默认 200，0 = 只在开始前查，否则 20–600000）在本机再查一次，不满足立即急停
  （约 20 ms 生效，已下发未执行的也清掉）并报 guard_failed，带执行到第几段（segment，从 1 起）。巡检只读本机窗口信息，不打断设备。
- 设备不在本机：guard 与 frame.window 查的是本机窗口，不是设备那台电脑的，所以带它们的计划报 not_local、什么都不执行
  （dry_run 也一样）；这时只用设备那台电脑主屏上的物理像素坐标（或 rect 形式的 frame）。screen 工具的 device_local 看在不在本机。
- 步骤（do）：move_to{at} · click{at?,button,count 1–3,mods?} · drag{path(≥2 点),button,speed 像素/秒 默认 750,mods?} ·
  type{text}（美式布局 ASCII 与 \\n \\t，否则 bad_text；先确认目标电脑输入法是英文）· key{keys:"ctrl+s" 或数组依次按；修饰名 ctrl shift alt gui（win / cmd 同 gui）；键只认标准 87 键，F13–F24 要 keyset:"full"} · scroll{dy,dx,at?,mods?}（格数，上/右为正）·
  media{name}（volume_up volume_down mute play_pause next prev stop brightness_up brightness_down）·
  wait{ms 0–600000} · timeline{file|records}。每步可带自己的 style。
  mods 是修饰名数组（如 ["ctrl"]、["shift"]），先按下修饰键再做鼠标动作、最后松开：ctrl+点击多选、shift+点击连选、ctrl+滚轮缩放。
  button 可选 left right middle back forward。
  每步是一个对象，do 写步骤名、参数平铺在同一层（不是 {"move_to":{..}}），例：
  {"plan":1,"dry_run":true,"steps":[{"do":"move_to","at":[800,450]},{"do":"click","button":"left"},
  {"do":"type","text":"hello"},{"do":"key","keys":"ctrl+s"},{"do":"wait","ms":300}]}
- 风格：{"kind":"robot"}（默认）或 {"kind":"human","wpm":55,"typos":0,"think":[150,600],"seed":N}。
- 指向：主屏上用绝对指针一次到位；副屏也能指（含拖到副屏）：设备插在本机时先绝对移到主屏边缘、再读光标相对闭环逼近，
  每步一次往返，比主屏慢一些；设备不在本机且目标不在主屏才报 no_pointing，不在任何显示器报 unreachable_point，
  闭环在上限步数内没到报 not_reached。
- dry_run=true 只编译不执行、不连设备：返回 planned_ms（规划时长）、segments（每段 records、planned_ms、
  steps [第一步, 最后一步]（从 1 起）、stats、sync）、stats（按住时长、键间隔、峰值速度的分布）、seed、syncs、pointing、
  cursor（预计终点）、device_local；有副屏闭环时规划时长是估计。
  用法：先交一份 dry_run 看要多久、坏计划先报出来，确认后去掉 dry_run 再交同一份。
- verify=true：执行期间用 Raw Input 只收本设备的输入，结束后与编译出的记录逐项比对，结果多一个 verify 段（docs/sdk.md 第 8 节）：
  {"ok", "keys":{ok,planned,seen,first_diff}, "buttons":{ok,planned,seen,first_diff}（按下 / 松开序列比对），
  "pointer":{ok,abs_points,abs_max_err（设备单位）,rel_planned,rel_seen}, "timing":{frames,median_ms,p95_ms,max_ms}（只报不判）, "note"}；
  verify.ok = 键、鼠标键、指针都对上。只在 Windows、设备插在本机（跑本服务的这台电脑）时有效；否则
  verify 为 {"ok": null, "skipped": 原因}，不影响执行；dry_run 时不核对。外层 ok 说的是执行本身，核对结论看 verify.ok。
""" + _RESULT + """
error 为 bad_plan / bad_text / not_local / guard_failed / unreachable_point / no_pointing / not_reached / hid_stopped /
unreachable 等。"""


# ---- 工具 ----
@mcp.tool(annotations=RO, description="只读：显示器布局（物理像素）、绝对指针覆盖范围 abs_area（主屏）、前台窗口、"
                                      "光标位置、device_local（设备是否插在跑本服务的这台电脑上：true / false / null 不知道；"
                                      "false 时坐标指设备那台电脑的主屏，副屏报 no_pointing，verify 跳过，带 guard / frame.window 的计划报 not_local；这里列的显示器与窗口都是本机的）。给了 cls / process / title 就按条件找窗口（Z 序最上的匹配项），"
                                      "在 window 里返回它的 rect 与 client（客户区，屏幕坐标 [left,top,right,bottom]），"
                                      "找不到为 null。要看所有窗口用 windows。不碰设备。")
def screen(cls: Annotated[Optional[str], Field(description="窗口类名（计划里写作 class），如 MSPaintApp、Notepad、Notepad++")] = None,
           process: Annotated[Optional[str], Field(description="进程 exe 名，如 mspaint.exe")] = None,
           title: Annotated[Optional[str], Field(description="窗口标题")] = None,
           match: Annotated[Literal["exact", "contains"], Field(description="title 的匹配方式")] = "exact"
           ) -> CallToolResult:
    def go() -> dict:
        s = (SCREEN or Screen)()
        d = {"ok": True, **s.to_json(), "device_local": run.device_local(s if SCREEN else None)}
        if cls or process or title:
            w = s.window(cls=cls, process=process, title=title, match=match)
            d["window"] = None if w is None else {
                "hwnd": w.info.hwnd, "title": w.info.title, "class": w.info.cls, "process": w.info.process,
                "rect": w.rect.to_json(), "client": w.client.to_json(), "foreground": w.is_foreground()}
        return d
    return _do(go)


@mcp.tool(annotations=RO, description="只读：列出可见的顶层窗口，Z 序从上到下（第一个最靠前），最多 limit 个（默认 30）。"
                                      "给 Agent 选目标用：挑出要操作的窗口后，把它的 class / process / title 写进计划的 "
                                      "guard（foreground 或 within）与 frame。每项 hwnd、title、class、process、"
                                      "rect（整个窗口）、client（客户区），都是屏幕物理像素 [left,top,right,bottom]；"
                                      "foreground 是否前台；display 所在显示器 primary（主屏，绝对指针一次到位）/ "
                                      "secondary（副屏，要设备在本机闭环指向）/ null（不在任何显示器上，如最小化）。"
                                      "可按 cls / process / title（+match）过滤，条件同计划里的窗口条件（class 精确、"
                                      "process 不分大小写、title 按 match 不分大小写）。返回 total（匹配总数）、"
                                      "truncated（是否被 limit 截断）。不碰设备。")
def windows(cls: Annotated[Optional[str], Field(description="窗口类名（精确；计划里写作 class），如 Notepad、MSPaintApp")] = None,
            process: Annotated[Optional[str], Field(description="进程 exe 名（不分大小写），如 notepad.exe")] = None,
            title: Annotated[Optional[str], Field(description="窗口标题（不分大小写，按 match）")] = None,
            match: Annotated[Literal["exact", "contains"], Field(description="title 的匹配方式")] = "exact",
            limit: Annotated[int, Field(description="最多返回几个", ge=1, le=500)] = 30) -> CallToolResult:
    def go() -> dict:
        s = (SCREEN or Screen)()
        q = WindowQuery(cls, process, title, match) if (cls or process or title) else None
        hits = s.windows(q)                       # 全部匹配项（算 total），再按 limit 截
        return {"ok": True, "windows": hits[:limit], "total": len(hits), "truncated": len(hits) > limit}
    return _do(go)


@mcp.tool(annotations=DANGER, description=_PLAN)
def run_plan(plan: Annotated[dict[str, Any], Field(description="计划 JSON（格式见工具说明）",
                                                   json_schema_extra=PLAN_SCHEMA)],
             device: Device = None, url: Url = None, key: Key = None) -> CallToolResult:
    return _run(plan, device, url, key)


@mcp.tool(annotations=DANGER, description="把光标移到屏幕坐标 (x, y)，不按键。" + _ACT)
def move_to(x: X, y: Y, style: StyleArg = None, verify: VerifyArg = False,
            device: Device = None, url: Url = None, key: Key = None) -> CallToolResult:
    return _one({"do": "move_to", "at": [x, y]}, style, verify, device, url, key)


@mcp.tool(annotations=DANGER, description="移到屏幕坐标 (x, y) 再点击；count=2 双击、3 三击（选中整行）；"
                                          "mods 按住修饰键点击（ctrl+点击多选、shift+点击连选）。" + _ACT)
def click_at(x: X, y: Y, button: Button = "left",
             count: Annotated[int, Field(description="1 点击 / 2 双击 / 3 三击", ge=1, le=3)] = 1,
             mods: Mods = None,
             style: StyleArg = None,
             verify: VerifyArg = False,
             device: Device = None, url: Url = None, key: Key = None) -> CallToolResult:
    step = {"do": "click", "at": [x, y], "button": button, "count": count}
    if mods:
        step["mods"] = mods
    return _one(step, style, verify, device, url, key)


@mcp.tool(annotations=DANGER, description="拖动：移到 path 起点、按下鼠标键、沿路径走、松开；mods 按住修饰键拖动。" + _ACT)
def drag_path(path: Annotated[list[tuple[int, int]], Field(description="屏幕坐标点列 [[x,y],..]，至少 2 点", min_length=2)],
              button: Button = "left",
              speed: Annotated[float, Field(description="像素/秒（robot 风格用；human 按距离定时）", gt=0)] = 750,
              mods: Mods = None,
              style: StyleArg = None,
              verify: VerifyArg = False,
              device: Device = None, url: Url = None, key: Key = None) -> CallToolResult:
    step = {"do": "drag", "path": [[x, y] for x, y in path], "button": button, "speed": speed}
    if mods:
        step["mods"] = mods
    return _one(step, style, verify, device, url, key)


@mcp.tool(annotations=DANGER, description="在当前焦点打字（美式布局 ASCII 与 \\n \\t；别的字符报 bad_text）。"
                                          "要先让目标窗口获得焦点（比如先 click_at）。" + _IME + "中文打不出：改写成英文 / 拼音，"
                                          "或先在电脑上把文字放进剪贴板，再 press_keys ctrl+v 粘贴。" + _ACT)
def type_text(text: Annotated[str, Field(description="要打的文字")], style: StyleArg = None,
              verify: VerifyArg = False,
              device: Device = None, url: Url = None, key: Key = None) -> CallToolResult:
    return _one({"do": "type", "text": text}, style, verify, device, url, key)


@mcp.tool(annotations=DANGER, description="按一个组合键（如 \"ctrl+shift+s\"、\"enter\"），或给数组依次按；"
                                          "键只认标准 87 键（字母、数字、F1–F12、编辑区、方向键、修饰键、MENU）。"
                                          "修饰名 ctrl shift alt gui（Windows 键：gui，也认 win / cmd / super），"
                                          "单键名也认 win、return、escape、del、pageup 等常见别名。" + _ACT)
def press_keys(keys: Annotated[Union[str, list[str]], Field(description="组合键，或依次按的组合键数组")],
               style: StyleArg = None,
               verify: VerifyArg = False,
               device: Device = None, url: Url = None, key: Key = None) -> CallToolResult:
    return _one({"do": "key", "keys": keys}, style, verify, device, url, key)


@mcp.tool(annotations=DANGER, description="滚轮：dy 竖向、dx 横向格数（上 / 右为正）；给了 x、y 先移过去再滚（两个要一起给）；"
                                          "mods 按住修饰键滚（ctrl+滚轮缩放）。" + _ACT)
def scroll(dy: Annotated[int, Field(description="竖向格数，向上为正")] = 0,
           dx: Annotated[int, Field(description="横向格数，向右为正")] = 0,
           x: Annotated[Optional[int], Field(description="先移到的屏幕 x；省略在当前位置滚")] = None,
           y: Annotated[Optional[int], Field(description="先移到的屏幕 y")] = None,
           mods: Mods = None,
           style: StyleArg = None,
           verify: VerifyArg = False,
           device: Device = None, url: Url = None, key: Key = None) -> CallToolResult:
    if (x is None) != (y is None):
        return _do(lambda: {"ok": False, "error": "bad_args", "message": "x 与 y 要一起给（或都省略，在当前位置滚）"})
    step: dict = {"do": "scroll", "dy": dy, "dx": dx}
    if x is not None:
        step["at"] = [x, y]
    if mods:
        step["mods"] = mods
    return _one(step, style, verify, device, url, key)


@mcp.tool(annotations=DANGER, description="立即急停：清掉设备队列、松开全部键与鼠标键、上锁（约 20 毫秒生效）。"
                                          "任何时候都可以调；正在执行的 run_plan 会以 hid_stopped 结束。"
                                          "同时暂停设备上应用的 HID（如宏播放器按 BOOT 也不再发键）："
                                          "人长按设备的 BOOT 键约 1 秒（单击也能恢复，但会同时运行当前宏）、或重启那个应用才恢复；"
                                          "结果里 app_paused 与 resume 写着。与硬件层 stick-mcp 的 stick_stop（停 Lua 应用）不同。")
def stop(device: Device = None, url: Url = None, key: Key = None) -> CallToolResult:
    def go():
        c = _client(device, url, key)
        return _mark_app_paused(ops.hid_disarm(c), c)
    return _do(go)


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
