"""MCP 服务（stdio）：工具与 stick 命令一一对应（stick_ 前缀），调同一批 ops 函数，返回同样的 dict。

入口 stick-mcp；项目根 .mcp.json 注册。设备参数 device / url / key 都可省，语义同命令行 -d / --url / --key；
也可用环境变量 STICK_DEVICE、STICK_URL、STICK_KEY 给默认值（如指向假设备）。
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Annotated, Any, Literal, Optional

from mcp.server.mcpserver import Image, MCPServer
from mcp.types import CallToolResult, TextContent, ToolAnnotations
from pydantic import Field

from . import builds, devices, discover, ops
from .client import StickError
from .paths import ROOT

INSTRUCTIONS = """esp-stick（ESP32-S3 小屏设备）的开发工具：构建与经 Wi-Fi 更新固件、日志、截屏、崩溃转储、Lua 应用、USB HID。
结果是 JSON：看 ok，失败看 error（与设备协议的错误代码一致）。设备参数 device / url / key 只配对了一台时都可省。
改应用：stick_push 传目录并启动（带回启动结果、日志、事件），再 stick_events / stick_logs / stick_snap 看效果；试一小段代码用 stick_try。
改固件：stick_deploy（构建 → 上传 → 等重启 → 健康检查 → 确认；失败自动回滚并带回日志），失败再 stick_crash decode=true；上线后 stick_selftest 体检硬件层（会按 F13–F24、动光标）。
HID：先 stick_hid_arm（租约，到期设备停下松手）再 stick_hid_send，收尾用 stick_hid_lock（松开并上锁，不影响设备上的应用）；这三个走共用租约（docs/hid-share.md）：只延长不缩短、别的程序在用时只松开自己的键不上锁，stick_hid_holds 看谁在用；stick_hid_release 只松开，stick_hid_disarm 是急停（会暂停宏播放器等应用的 HID，长按 BOOT 约 1 秒恢复）；会真的往插着的电脑上按键、动鼠标，只在用户要求时用。
USB 模式有两种、一次只有一种：hid（键盘鼠标）与 xinput（整个设备当一个 XInput 手柄，与 Xbox 360 手柄兼容，没有键盘鼠标）；stick_usb 看 / 切（设备会重启约 5 秒，切之前先问用户）。手柄模式下用 stick_pad_send 发手柄动作（btn / stick / motion / circle / together… 写法见它的说明，dry_run 先看会展开成什么）、stick_pad 读电脑现在收到的状态、stick_pad_check 回读核对；键盘鼠标的工具在手柄模式下回 wrong_usb_mode，反过来也一样。
失败时 next 是下一步的工具写法。
按屏幕坐标点击、拖动、多步操作，用软件层 SDK 的 MCP 服务 stick-sdk（run_plan，坐标是屏幕像素，会自动解锁与收尾）；这里的 HID 动作是底层写法：move 是相对位移（像素，受鼠标加速影响）、moveto 是主屏百分比（0–100），都不是屏幕像素坐标。
精确节奏的长序列用 stick_hid_play 下发时间线（文件、记录或动作列表）；大宏先 stick_sd_put 放上 TF 卡，再 stick_sd_play 让设备边读边发；拟人模型不在这里（stick-sdk）。
宏 JSON（web/spec/macro.schema.json；步骤与 HID 动作同名：tap+mods、text、wheel…）给设备上的宏播放器（应用 macro）播：stick_macro_put 上传（先在本机校验）、stick_macro_plan 试走（设备照真正播放的规则解析一遍，不按键）、stick_macro_select 设为当前（人单击 BOOT 就跑）、stick_macro_run 跑（会按键）。宏分两种：键盘宏，和手柄宏（顶层 "kind":"gamepad"，步骤就是 stick_pad_send 的手柄动作，另可带 label、repeat）；各自只在对应的 USB 模式下显示、能运行，两种模式各记各的当前宏。设备网页 stick_www_build → stick_www_push；新电脑经 Wi-Fi 配对 stick_pair wifi=true（人按 BOOT 允许）。
协议见 docs/interfaces.md，Lua API 见 docs/lua.md。"""

mcp = MCPServer("stick", instructions=INSTRUCTIONS)

Device = Annotated[Optional[str], Field(description="设备编号（或唯一前缀 / 后缀）；只配对了一台时省略")]
Url = Annotated[Optional[str], Field(description="设备地址如 http://192.168.1.20，跳过 mDNS 查找；通常省略")]
Key = Annotated[Optional[str], Field(description="密钥（64 位十六进制）；省略时用 secrets/devices.json 里的")]
Tag = Annotated[Optional[str], Field(description="批次标签（1–32 个 [A-Za-z0-9_.:-]），只用于在 stick_hid 的 batch 里对照")]

RO = ToolAnnotations(read_only_hint=True, destructive_hint=False)
WRITE = ToolAnnotations(read_only_hint=False, destructive_hint=False)
DANGER = ToolAnnotations(read_only_hint=False, destructive_hint=True)
FOLLOW_MAX = 60.0


def _connect(device: Optional[str], url: Optional[str], key: Optional[str]):
    return ops.make_connect(device, url, key)     # 没给的取 STICK_DEVICE / STICK_URL / STICK_KEY


def _client(device, url, key):
    return _connect(device, url, key)()


def _abs(p: str) -> Path:
    q = Path(p)
    return q if q.is_absolute() else ROOT / q


# 按错误代码给下一步（MCP 工具名与参数写法）；结果里没有 next 时由 _result 补上。<app> 用 data 里的 app 换掉
NEXT = {
    "hid_locked": "stick_hid_arm seconds=60（解锁网络来源的 HID）后再发",
    "not_armed": "stick_hid_arm seconds=60（解锁网络来源的 HID）后再发",
    "hid_lease_expired": "租约到期，没执行的部分已丢（data 的 executed / dropped 是这批执行与丢弃的项数）："
                         "stick_hid_arm seconds=<够用的秒数> 后重发没执行的部分；长序列用 stick_hid_play（等待期间自己续期）",
    "hid_stopped": "被急停了：stick_hid 看 stopped 与 app_paused；要继续发先 stick_hid_arm seconds=60",
    "unknown_device": "stick_ls 看有哪些设备；没配对过就 stick_pair wifi=true（人在设备上单击 BOOT 允许）",
    "no_device": "stick_pair wifi=true（人在设备上单击 BOOT 允许）",
    "ambiguous_device": "给 device=<编号>（stick_ls 看编号）",
    "no_key": "stick_pair wifi=true 配对，或给 key=<64 位十六进制>",
    "unpaired": "stick_pair wifi=true（人在设备上单击 BOOT 允许）",
    "bad_mac": "核对 key（64 位十六进制）；对不上就 stick_pair wifi=true 重新配对",
    "unreachable": "stick_ls 看设备在不在线、地址对不对；或给 url=http://<设备 IP>",
    "conflict": "stick_macro_get name=<宏名> 取设备上的（带 rev）合并后再 stick_macro_put；确定要覆盖就 stick_macro_put … force=true",
    "not_empty": "目录不空：同一个工具加 recursive=true",
    "outside_stick": "确实要动 /stick/ 以外，同一个工具加 outside=true",
    "no_boot": "stick_logs boots=true 看有哪些开机日志",
    "app_error": "stick_apps 看 error、stick_logs 看回溯；改好后 stick_push dir=<应用目录>，或 stick_start id=<app> 重启",
    "no_handler": "在 main.lua 里写 app.on_message(function(data) … end)（docs/lua.md），再 stick_push dir=<应用目录>",
    "no_app_running": "先 stick_start id=<应用>（stick_apps 看有哪些）",
    "no_app": "stick_apps 看已装的应用；新应用用 stick_push dir=<本地目录>",
    "no_player": "stick_push dir=apps/macro",
    "macro_error": "stick_macro_ls 看宏与播放器状态，stick_events 看播放器事件",
    "bad_macro": "按 errors 逐条改（每条带步骤路径与改法），再 stick_macro_put",
    "not_mounted": "确认设备插着电脑；stick_hid 看 usb 与 mounted，usb 不是 hid 时 stick_usb mode=hid",
    "unsupported": "设备固件太旧：stick_deploy 更新内核（或在 https://keyling.dev/install 在线安装）",
    "no_card": "插好 FAT 格式的 TF 卡后再试；stick_info 看 sd 段",
    "busy": "已有在播的：stick_sd_play_status 看进度，stick_sd_play_stop 停播",
    "queue_full": "设备队列满了：等一会儿再发，或改用 stick_hid_play（按队列空间分批续传）",
    "wrong_key": "设备认的签名密钥不同：照 message 经 USB 换钥（stick_usb_flash），不要反复重试",
    "bad_action": "照 message 改动作写法（docs/interfaces.md 第 8 节）；87 键以外的键（F13–F24、NUMLOCK）给 extended=true",
    "rolled_back": "stick_crash decode=true 看崩溃，logs 是重启前后的日志",
    "unhealthy": "看 health.problems 与 logs；stick_crash decode=true",
    "not_found": "先列上级目录（存储区 stick_fs_ls，TF 卡 stick_sd_ls）",
    "no_elf": "给 elf=<ELF 文件路径>",
    "bad_zone": "zone 写 IANA 名，如 Asia/Shanghai、Australia/Sydney",
    "denied": "要配对就再 stick_pair wifi=true，并请人在设备上单击 BOOT 允许",
    "expired": "再 stick_pair wifi=true，并请人在 30 秒内单击 BOOT 允许",
}


def _next(r: dict) -> Optional[str]:
    code = r.get("error")
    if code == "macro_error" and r.get("resume"):
        return "长按 BOOT 约 1 秒恢复（单击也能恢复，但会同时运行当前宏），或 stick_start id=macro 重启宏播放器"
    if code == "timeout" and "timeout_ms" in (r.get("message") or ""):
        return "检查代码有没有死循环，或 stick_eval 加大 timeout_ms（上限 10000）"
    s = NEXT.get(code)
    if s and "<app>" in s:
        s = s.replace("<app>", str(r.get("app") or "<应用>"))
    return s


def _result(r: Any, image: bool = True) -> CallToolResult:
    """dict → JSON 文本；ok 为 false 时标 is_error 并按错误代码补 next（下一步的 MCP 写法）；带 snap 路径的附上图片。"""
    if isinstance(r, dict) and r.get("ok") is False and "next" not in r:
        nx = _next(r)
        if nx:
            r["next"] = nx
    content: list = [TextContent(text=json.dumps(r, ensure_ascii=False, default=str))]
    if image and isinstance(r, dict) and r.get("snap") and _abs(r["snap"]).is_file():
        content.append(Image(path=_abs(r["snap"])).to_image_content())
    return CallToolResult(content=content, is_error=isinstance(r, dict) and r.get("ok") is False)


_ARG_OS = (FileNotFoundError, PermissionError, IsADirectoryError, NotADirectoryError, FileExistsError)


def _error_of(e: BaseException) -> dict:
    """任何异常 → {"ok":false,"error","message"(,"type")}：StickError 原样；参数与本地文件的错 bad_args；其它 internal。"""
    if isinstance(e, StickError):
        return e.to_dict()
    if isinstance(e, (ValueError, TypeError) + _ARG_OS):
        return {"ok": False, "error": "bad_args", "message": f"参数或本地文件不对：{e}", "type": type(e).__name__}
    return {"ok": False, "error": "internal", "message": f"主机工具内部出错：{e.__class__.__name__} {e}",
            "type": type(e).__name__}


def _do(f, image: bool = True) -> CallToolResult:
    """调 f() 把结果做成工具结果；任何异常都回 {"ok":false,...}，不让 MCP 只报「Error executing tool」。"""
    try:
        return _result(f(), image)
    except Exception as e:   # noqa: BLE001  兜住一切（KeyboardInterrupt 之类照常往上走）
        return _result(_error_of(e), image=False)


def _num(name: str, v, lo: float, hi: float, integer: bool = False) -> None:
    """数值参数在动设备之前查范围（负数、超范围）。"""
    if isinstance(v, bool) or not isinstance(v, int if integer else (int, float)) or not lo <= v <= hi:
        raise StickError("bad_args", f"{name} 要是 {lo:g}–{hi:g} 的{'整数' if integer else '数'}，现在是 {v!r}")


# 给软件层 stick-sdk 的 MCP 服务复用（同样的设备参数语义与结果格式）
client_for = _client
tool_result = _do


RESUME = ("应用来源的 HID 已暂停（急停所致）：长按 BOOT 约 1 秒恢复（单击也能恢复，但会同时运行当前宏）；"
          "或 stick_start 那个应用（如 macro）")


def _mark_app_paused(r: Any, device, url, key) -> Any:
    """急停（disarm）会暂停应用来源的 HID：暂停了就在结果里写明怎么恢复。结果里已有 app_paused（新固件的 disarm / lock
    回复带回）就直接用；没有才再查一次 GET /v1/hid（读不到就不写）。"""
    if not isinstance(r, dict):
        return r
    if "app_paused" in r:
        paused = bool(r.pop("app_paused"))
    else:
        try:
            paused = bool(_client(device, url, key).hid().get("app_paused"))
        except StickError:
            paused = False
    if paused:
        r["app_paused"] = True
        r["resume"] = RESUME
    return r


def _until(seconds: float) -> float:
    return time.time() + min(max(seconds, 0.3), FOLLOW_MAX)


# ==== 构建与固件 ====
@mcp.tool(annotations=WRITE)
def stick_keygen() -> CallToolResult:
    """生成固件签名密钥 secrets/signing_key.pem（RSA-3072），第一次构建前跑一次。已有就拒绝（key_exists），不覆盖：
    设备只认签它的那把钥，换钥后只能 USB 重刷恢复固件。密钥不进 git，提醒用户另存备份。"""
    return _do(lambda: builds.keygen())


@mcp.tool(annotations=WRITE)
def stick_build(target: Annotated[Literal["kernel", "rescue"], Field(description="kernel 内核 / rescue 恢复固件")]
                = "kernel") -> CallToolResult:
    """构建固件并归档到 out/builds/，报大小与分区剩余。只构建不上传；要上设备用 stick_deploy。耗时一两分钟。"""
    return _do(lambda: builds.build(target))


@mcp.tool(annotations=WRITE)
def stick_release(kernel: Annotated[Optional[str], Field(description="归档里的内核构建号或前缀；省略用最近一次构建")] = None,
                  rescue: Annotated[Optional[str], Field(description="归档里的恢复固件构建号或前缀；省略用最近一次构建")] = None,
                  build: Annotated[bool, Field(description="先各构建一次再打包")] = False,
                  storage: Annotated[bool, Field(description="带存储区镜像（网页、完整字库、应用、示例宏）")] = True,
                  channel: Annotated[Literal["beta", "stable"], Field(description="写进 release.json")] = "beta",
                  verified: Annotated[bool, Field(description="这组构建已在真机上经网页刷机验证过")] = False,
                  out: Annotated[Optional[str], Field(description="输出目录，默认 out/release/firmware")] = None
                  ) -> CallToolResult:
    """打发布包（docs/web-flash.md）：把归档的恢复固件与内核连同引导程序、分区表、otadata、存储区镜像，
    打成浏览器可刷的一组文件（release.json 给官网在线安装页，另附兼容 ESP Web Tools 的 manifest）。只在本机生成文件，不碰设备、不上传。
    要求两个固件是同一把密钥签的；发出去的固件只接受这把密钥签的 Wi-Fi 更新，所以只用官方密钥打包。
    存储区镜像要先 stick_www_build，并且 out/fonts/cjk.ttf 在。"""
    from . import release
    return _do(lambda: release.make(kernel=kernel, rescue=rescue, out=out, storage=storage, channel=channel,
                                    verified=verified, build=build))


@mcp.tool(annotations=DANGER)
def stick_deploy(target: Annotated[Literal["kernel", "rescue"],
                                   Field(description="kernel（默认）；rescue 会重写恢复固件，见说明")] = "kernel",
                 no_build: Annotated[bool, Field(description="不构建，用最近一次构建")] = False,
                 image: Annotated[Optional[str], Field(description="直接上传这个镜像文件")] = None,
                 confirm: Annotated[bool, Field(description="健康就确认；false 时 60 秒后设备自动回滚")] = True,
                 timeout: Annotated[float, Field(description="等重启的秒数")] = 40,
                 settle: Annotated[float, Field(description="上线后等几秒再做健康检查")] = 3.0,
                 device: Device = None, url: Url = None, key: Key = None) -> CallToolResult:
    """危险（会重启设备）：改完固件后用：构建 → 经 Wi-Fi 上传 → 等重启 → 核对构建号 → 健康检查 → 确认。
    失败时 error 为 rolled_back（新版本没起来）或 unhealthy（主动回滚），附日志；再用 stick_crash decode=true 看崩溃。
    wrong_key：设备认的签名密钥（stick_info 的 ota.sign_key）与镜像的不同（比如设备在跑官网安装的官方固件），上传前就停、什么也没写；
    Wi-Fi 推不进去，换钥只能经 USB：请用户按住 BOOT 插上 USB 后 stick_usb_flash，再 stick_deploy。不要反复重试。
    target=kernel 把新内核写进没在跑的那个槽并从那里启动：运行槽在 kernel_a / kernel_b 之间轮换，原来的槽留作回退
    （stick_rollback 回去）；构建号相同也照样写、照样换槽。
    target=rescue 危险：内核把新恢复固件写进 factory 分区，还会清掉另一个内核槽里的回退版本；恢复固件坏了只能 USB 救砖。"""
    def run():
        _num("timeout", timeout, 5, 600)
        _num("settle", settle, 0, 60)
        return ops.deploy(_connect(device, url, key), target=target, image=image, build=not no_build,
                          confirm=confirm, timeout=timeout, settle=settle)
    return _do(run)


@mcp.tool(annotations=RO)
def stick_ls(timeout: Annotated[float, Field(description="mDNS 搜索秒数")] = 2.0) -> CallToolResult:
    """列出设备：mDNS 找到的与已配对的（编号、模式、版本、构建号、IP、是否在线）。"""
    def run():
        _num("timeout", timeout, 0.1, 30)
        found = {d["id"]: dict(d, online=True) for d in discover.browse(timeout)}
        for dev_id, e in devices.load()["devices"].items():
            d = found.setdefault(dev_id, {"id": dev_id, "ip": e.get("last_ip"), "online": False})
            d["paired"] = True
        return {"ok": True, "devices": sorted(found.values(), key=lambda d: d["id"])}
    return _do(run)


@mcp.tool(annotations=RO)
def stick_info(check_latest: Annotated[bool, Field(
                   description="另查固件是不是最新：对比官网发布包（GET keyling.dev 的 release.json）与本机归档的最近构建")]
               = False,
               device: Device = None, url: Url = None, key: Key = None) -> CallToolResult:
    """设备信息：模式（kernel / rescue）、版本与构建号、IP、内存、OTA 槽、崩溃转储摘要、hid、apps 与 sd（TF 卡）段。
    用户问「固件是不是最新」就带 check_latest=true：多一个 firmware 段——device（设备上的内核 / 恢复固件构建号）、
    release（官网发布包，取不到为 null 并带 release_error）、archive（本机归档的最近构建，只有开发这台电脑有）、
    latest（与官网发布包一致为 true / 不一致 false / 比不了 null）、same_as_archive。stick_www_status 只比设备网页，不比固件。
    ota.sign_key 是设备认的签名公钥摘要；ota.sign_key_official 标它是不是官方密钥（官网发布包的固件），
    ota.sign_key_label 说明是官方、本机还是另一把（另一把时本机构建经 Wi-Fi 推不进去）。restart_cause 是上次软件重启的原因（新固件）。"""
    def run():
        r = _client(device, url, key).info()
        ota = r.get("ota") if isinstance(r, dict) else None
        if isinstance(ota, dict) and ota.get("sign_key"):
            from . import release
            ota["sign_key_official"] = ota["sign_key"] == release.OFFICIAL_KEY_DIGEST
            try:
                ota["sign_key_label"] = ops.sign_key_label(ota["sign_key"])
            except Exception:   # noqa: BLE001  本机没有归档也照常回
                pass
        if check_latest:
            r["firmware"] = ops.firmware_latest(r)
        return r
    return _do(run)


@mcp.tool(annotations=RO)
def stick_status(device: Device = None, url: Url = None, key: Key = None) -> CallToolResult:
    """状态总线快照：当前状态（active，如 WIFI_UP、FAULT、HID_ARMED）与最近事件（recent）。
    事件 AUTH_REJECTED 是设备拒收了一次鉴权，detail 是原因、note 是说明：bad_nonce（一次性 nonce 过期或已用过）常见，
    主机会自动换新的重发，不用管；bad_mac / unpaired 才要 stick_pair wifi=true 重新配对。"""
    return _do(lambda: ops.status(_client(device, url, key)))


@mcp.tool(annotations=RO)
def stick_logs(since: Annotated[Optional[int], Field(description="从这个序号读起；省略 = 最后 200 行")] = None,
               max: Annotated[Optional[int], Field(description="最多几行 1–500（跟踪时同样生效：到了就提前返回）")] = None,
               follow_seconds: Annotated[float, Field(description="大于 0 时跟踪这么多秒再返回（0–60）")] = 0,
               boots: Annotated[bool, Field(description="列 TF 卡黑匣子里各次开机的日志（n、build、reason、size、"
                                                        "started_at = 开机时刻、ended = 结束方式），默认最近 20 次")] = False,
               limit: Annotated[int, Field(description="配 boots：最多列几次开机（最近的），0 = 全部")] = 20,
               boot: Annotated[Optional[int], Field(description="取某次开机的黑匣子日志：> 0 按编号 n；0 = 这次；"
                                                                "-1 = 上一次，依此类推")] = None,
               tail: Annotated[Optional[int], Field(description="配 boot：只取最后几行", ge=1)] = None,
               head: Annotated[Optional[int], Field(description="配 boot：只取开头几行", ge=1)] = None,
               grep: Annotated[Optional[str], Field(description="配 boot：只要含这段文字的行（不分大小写，读整个文件）；"
                                                                "可再配 head / tail 限行数")] = None,
               device: Device = None, url: Url = None, key: Key = None) -> CallToolResult:
    """设备日志。回复的 next 是下次的 since；boot 变了说明重启过。follow_seconds 用来看一段时间内的新日志（max 行到了提前返回）。
    实时日志只有这次开机的；重启、断电、崩溃之前的看 TF 卡黑匣子：先 boots=true 列各次开机（默认最近 20 次，total 是总数，limit 改），
    started_at 是开机时刻（换算到设备现在的时区并带偏移，tz 段写明；started_from：mtime 文件时间、calib 校时行、
    calib_old 旧固件不带时区的校时行（按设备现在的时区理解）、uptime 这次开机按运行时长推；推不出为 null），
    ended 是那次怎么结束的（running 运行中、panic 崩溃、poweron 断电、sw 软件重启（新固件写成 sw_ota OTA 更新、
    sw_net、sw_switch 切分区、sw_crash_test 等）、*wdt 看门狗、brownout 欠压、null 未知）；
    再 boot=-1（上一次）或 boot=<n> 取日志，配 head / tail 只看开头 / 最后几行，grep 只要含某段文字的行。
    超过 512 KB 的存到 out/logs/（saved），lines 只放最后 200 行（truncated）。没卡时 boots 为空并带 note。崩溃现场另看 stick_crash。"""
    def run():
        if boots or boot is not None:
            if follow_seconds > 0 or since is not None or max is not None:
                raise StickError("bad_args", "boots / boot 不能和 since、max、follow_seconds 一起用")
            if boots and boot is not None:
                raise StickError("bad_args", "boots 与 boot 只能给一个")
            if boots and (tail is not None or head is not None or grep is not None):
                raise StickError("bad_args", "tail、head、grep 要和 boot 一起用（boots 用 limit）")
            if tail is not None and head is not None:
                raise StickError("bad_args", "head 与 tail 只能给一个")
            _num("limit", limit, 0, 100000, integer=True)
            c = _client(device, url, key)
            if boots:
                r = ops.log_boots(c, limit=limit or None)
                for b in r.get("boots") or []:
                    b.pop("name", None)      # 名字与路径由 n、build、reason 推得出（/stick/logs/NNNNNN-build-reason.log）
                    b.pop("path", None)
                return r
            return ops.log_boot(c, boot, tail=tail, head=head, grep=grep)
        if tail is not None or head is not None or grep is not None:
            raise StickError("bad_args", "tail、head、grep 要和 boot 一起用（实时日志用 max）")
        if max is not None:
            _num("max", max, 1, 500, integer=True)
        _num("follow_seconds", follow_seconds, 0, FOLLOW_MAX)
        c = _client(device, url, key)
        if follow_seconds <= 0:
            return c.logs(since=since, max_lines=max)
        lines = []
        for x in ops.follow_logs(c, since=since, until=_until(follow_seconds)):
            lines.append(x)
            if max is not None and len(lines) >= max:
                break
        seqs = [x["seq"] for x in lines if x.get("seq") is not None]
        r = {"ok": True, "lines": lines, "next": seqs[-1] + 1 if seqs else since}
        if max is not None and len(lines) >= max:
            r["truncated"] = True
            r["note"] = f"到了 max={max} 行，提前返回；接着看用 since={r['next']}"
        return r
    return _do(run)


@mcp.tool(annotations=RO)
def stick_snap(path: Annotated[Optional[str], Field(description="PNG 存哪；默认 out/snap/")] = None,
               device: Device = None, url: Url = None, key: Key = None) -> CallToolResult:
    """截屏：返回 PNG 图片（屏幕原样 320×172，并存到本地，文件名到毫秒）。系统页与 Lua 应用前台时顶部 24 像素是状态栏
    （应用区 320×148），主屏与监视页没有状态栏。截的是画面缓冲：截不到背光（屏幕黑着、调暗时图照样是亮的，
    背光看 stick_display）；界面切换动画中可能截到过渡画面，稍等再截。"""
    def run():
        r = ops.snap(_client(device, url, key), path)
        r["note"] = f"{r['width']}×{r['height']}（系统页与应用前台时含顶部状态栏；截不到背光）；已存 {r['path']}"
        return r
    try:
        r = run()
    except Exception as e:   # noqa: BLE001
        return _result(_error_of(e), image=False)
    return CallToolResult(content=[Image(path=_abs(r["path"])).to_image_content(),
                                   TextContent(text=json.dumps(r, ensure_ascii=False))])


@mcp.tool(annotations=WRITE)
def stick_crash(decode: Annotated[bool, Field(description="用归档里对应构建的 ELF 解码出回溯")] = False,
                elf: Annotated[Optional[str], Field(description="指定 ELF 文件")] = None,
                delete: Annotated[bool, Field(description="取完清掉设备上的转储")] = False,
                device: Device = None, url: Url = None, key: Key = None) -> CallToolResult:
    """取崩溃转储存 out/crash/；decode=true 解码出任务、PC 与回溯。没有转储时 present=false。"""
    return _do(lambda: ops.crash(_client(device, url, key), decode=decode, elf=elf, delete=delete))


def _simple(method: str):
    return lambda device, url, key: ops.simple(_client(device, url, key), method)


@mcp.tool(annotations=WRITE)
def stick_identify(device: Device = None, url: Url = None, key: Key = None) -> CallToolResult:
    """让设备屏幕与灯珠提示 5 秒，用来认出是哪一台。"""
    return _do(lambda: _simple("identify")(device, url, key))


@mcp.tool(annotations=DANGER)
def stick_reboot(device: Device = None, url: Url = None, key: Key = None) -> CallToolResult:
    """危险：重启设备（回复后 0.5 秒）。正在输出的按键中断、松开；约 5 秒内设备离线。待确认的内核重启等于回滚。"""
    return _do(lambda: _simple("reboot")(device, url, key))


@mcp.tool(annotations=DANGER)
def stick_rollback(device: Device = None, url: Url = None, key: Key = None) -> CallToolResult:
    """切到另一个有效内核槽并重启：当前版本被放弃。没有可回的版本时 error=no_fallback。"""
    return _do(lambda: _simple("rollback")(device, url, key))


@mcp.tool(annotations=WRITE)
def stick_confirm(device: Device = None, url: Url = None, key: Key = None) -> CallToolResult:
    """确认待确认的内核（stick_deploy confirm=false 之后手动确认用）。不在待确认时 error=not_pending。"""
    return _do(lambda: _simple("confirm")(device, url, key))


@mcp.tool(annotations=RO)
def stick_wifi(device: Device = None, url: Url = None, key: Key = None) -> CallToolResult:
    """设备记住的 Wi-Fi 网络（最多 max 个，最近连上的在前；last_ok 上次连上的 Unix 时间，channel 信道），
    current 是正连着的。不含密码。设备开机先直连最近那个，连不上再扫描、换记住的别的网络，都不行才进配网。"""
    return _do(lambda: _client(device, url, key).wifi_list())


@mcp.tool(annotations=DANGER)
def stick_wifi_forget(ssid: Annotated[Optional[str], Field(
                          description="只忘记这一个网络（连着的先连着，掉线后不再回来）；省略 = 全部清掉并进配网")] = None,
                      device: Device = None, url: Url = None, key: Key = None) -> CallToolResult:
    """危险：忘记 Wi-Fi 网络。不带 ssid 时清掉全部并进配网：之后设备离线，要有人用手机连设备热点重新配网，
    Agent 无法自己恢复。带 ssid 只删那一个；没记住它 error=not_found。"""
    def run():
        r = _client(device, url, key).wifi_forget(ssid)
        r.setdefault("ok", True)
        return r
    return _do(run)


@mcp.tool(annotations=DANGER)
def stick_boot(target: Annotated[Literal["rescue", "kernel", "kernel_a", "kernel_b"],
                                 Field(description="切到哪个固件")],
               device: Device = None, url: Url = None, key: Key = None) -> CallToolResult:
    """危险：切固件并重启（正在输出的按键中断），等设备回来（约 5 秒，最多 40 秒）再按它实际在跑的核对：返回 mode、running（分区）、build。
    rescue = 恢复固件（有 USB 串口、没有应用与 HID）；kernel = 有效的内核。切换请求偶尔收不到回复但设备已在切：
    照样等它回来核对，切成了 ok=true 并带 note；没切成 error=boot_failed；设备根本没重启才报 unreachable。
    切到恢复固件后，没在跑的那个内核槽 state 会显示 undefined（镜像还在，照样能 stick_boot 或 stick_rollback 过去）。"""
    return _do(lambda: ops.boot(_connect(device, url, key), target))


@mcp.tool(annotations=WRITE)
def stick_pair(port: Annotated[Optional[str], Field(description="串口，如 COM3；省略自动找（USB 串口配对用）")] = None,
               wifi: Annotated[bool, Field(description="经 Wi-Fi 配对：设备屏幕弹 4 位数字，要人单击 BOOT 允许")] = False,
               name: Annotated[Optional[str], Field(description="wifi 时显示在设备屏幕上的请求方名字（≤ 32 字节），"
                                                              "默认 本机名 · stick")] = None,
               device: Device = None, url: Url = None) -> CallToolResult:
    """配对，密钥存进 secrets/devices.json。默认经 USB 串口给设备写新密钥（设备要在恢复固件或 USB 模式 serial 下插着 USB；
    换密钥后旧密钥失效）。wifi=true 经 Wi-Fi：POST /v1/pair 后设备屏幕弹「配对请求」与 4 位数字（结果里的 code），
    要人在 30 秒内单击 BOOT 允许（双击拒绝）；先告诉用户去看设备屏幕再调用，这个调用会一直等到允许、拒绝或过期。
    设备用 device / url 指定，都省略时 mDNS 只找到一台就用它。拒绝 error=denied，过期 expired，已有请求在等 busy，
    旧固件 unsupported。拿到的是设备现有的那把密钥（不换密钥）。"""
    def run():
        if not wifi:
            if name is not None or device or url:
                raise StickError("bad_args", "name / device / url 只和 wifi=true 一起用")
            return ops.pair(port)
        if port:
            raise StickError("bad_args", "port 是 USB 串口配对用的，不和 wifi 一起用")
        from . import webops

        return webops.pair_wifi(webops.find_url(device, url), name)
    return _do(run)


@mcp.tool(annotations=DANGER)
def stick_usb_flash(port: Annotated[Optional[str], Field(description="串口，如 COM3；省略自动找")] = None,
                    build: Annotated[bool, Field(description="先构建恢复固件")] = False,
                    pair: Annotated[bool, Field(description="烧完自动配对")] = True) -> CallToolResult:
    """危险：USB 首刷，重写引导程序、分区表与恢复固件，并换新密钥。只在第一次装机或救砖时用；平时一律用 stick_deploy。"""
    return _do(lambda: ops.usb_flash(port, do_pair=pair, build=build))


# ==== HID ====
@mcp.tool(annotations=RO)
def stick_hid(device: Device = None, url: Url = None, key: Key = None) -> CallToolResult:
    """HID 状态：USB 模式、电脑是否枚举（mounted）、是否解锁与租约剩余秒数（armed_left_s）、队列、键盘灯、最近一次停下
    （stopped.why：boot 按键急停 / host 主机急停 / lease 租约到期 / idle 按着键太久没有新动作 / usb 电脑断开或睡眠）。
    计数都按队列项算（wait 也算一项）：done_seq = 处理完的最后一项（执行完或被清掉都算，不能当「都按出去了」）；
    新固件另有 executed（累计实际执行项数）、dropped（累计被清掉的项数）、last_drop（最近一次清队列：why = lease / idle /
    disarm / stop / lock / cancel / app_off / usb / reboot，seq_from–seq_to 与 items 项数；没有为 null），sent 是旧名。
    app_paused 为 true 时应用来源被急停暂停：长按 BOOT 约 1 秒恢复（单击也能恢复，但会同时运行当前宏），或 stick_start 那个应用。
    held（按着的键）与时间线记录里的 a 都是 HID 用途码（键盘页 0x07，如 A=4、ENTER=40、F1=58、F13=104；
    码表在 host/stick/hidtl.py 的 KEYS），另有鼠标键位与多媒体码；batch 是正在执行的批次。"""
    return _do(lambda: ops.hid_state(_client(device, url, key)))


@mcp.tool(annotations=RO)
def stick_hid_holds(device: Device = None, url: Url = None, key: Key = None) -> CallToolResult:
    """共用租约（docs/hid-share.md）：本机哪些程序登记借用着这台设备的网络来源 HID（holder、进程 pid（一次性的为
    null）、mode、登记剩余秒数、按着的键 held / held_names）。几个程序同时用设备、有人反复遇到 hid_locked 时先看这个。只读。"""
    return _do(lambda: ops.hid_holds(_client(device, url, key)))


@mcp.tool(annotations=WRITE)
def stick_hid_arm(seconds: Annotated[int, Field(description="解锁时长 1–600 秒", ge=1, le=600)] = 60,
                  device: Device = None, url: Url = None, key: Key = None) -> CallToolResult:
    """解锁网络来源的 HID 输出（stick_hid_send 之前必须），也用来续期。走共用租约（持有者 stick-mcp）：剩余不到
    seconds 才延长，只延长不缩短，不打断别的程序；结果带 armed_left_s、holders（在用的程序）。租约到期设备清队列、
    松开全部并上锁；按设备 BOOT 键急停。"""
    return _do(lambda: ops.hid_arm_shared(_client(device, url, key), seconds, "mcp"))


@mcp.tool(annotations=WRITE)
def stick_hid_lock(force: Annotated[bool, Field(description="别的程序在用也上锁（它们按着的键也松开）")] = False,
                   device: Device = None, url: Url = None, key: Key = None) -> CallToolResult:
    """正常收尾：清掉网络来源的队列、松开所有键与鼠标键、上锁（同租约到期）。不急停，不暂停应用来源（宏播放器照常响应
    BOOT）。共用租约里还有别的程序在用时只松开自己按的键、不上锁（locked=false，others 是它们的名字）；
    force=true 照样上锁。要立即停下用 stick_hid_disarm。旧固件没有这个接口时回落到 disarm（结果带 fallback）。"""
    def go():
        r = ops.hid_lock_shared(_client(device, url, key), "mcp", force=force)
        return _mark_app_paused(r, device, url, key) if r.get("locked") else r

    return _do(go)


@mcp.tool(annotations=WRITE)
def stick_hid_disarm(device: Device = None, url: Url = None, key: Key = None) -> CallToolResult:
    """急停：清队列、松开所有键与鼠标键、上锁，立即生效（约 20 毫秒）。出了问题要马上停下时用；正常收尾用 stick_hid_lock。
    同时暂停应用来源的 HID（如宏播放器按 BOOT 也不再发键）：人长按 BOOT 约 1 秒（单击也能恢复，但会同时运行当前宏）、
    或重启该应用（stick_start）才恢复；
    这时结果带 app_paused=true 与 resume（怎么恢复），要告诉用户或按 resume 恢复。只想松手、不上锁，用 stick_hid_release。"""
    return _do(lambda: _mark_app_paused(ops.hid_disarm(_client(device, url, key)), device, url, key))


@mcp.tool(annotations=DANGER)
def stick_hid_send(actions: Annotated[list[dict[str, Any]], Field(
                       description='动作列表，每个对象只用一种写法：{"tap":"S","mods":["ctrl"]}、{"down":"A"}、'
                                   '{"up":"all"}、{"text":"hi\\n"}、{"move":[dx,dy]}、{"click":"left"}、'
                                   '{"wheel":-3}、{"media":"volume_up"}、{"wait":100}；详见 docs/interfaces.md 第 8 节。'
                                   'text 只认 ASCII（美式布局），中文打不出：改写成英文 / 拼音，或先在电脑上把文字放进剪贴板，'
                                   '再发 {"tap":"V","mods":["ctrl"]} 粘贴。按住一段时间：{"down":"A"},{"wait":500},{"up":"A"}')],
                   wait: Annotated[bool, Field(description="等执行完再返回（主机按规划时长等，再查 done_seq）")] = False,
                   tag: Tag = None,
                   extended: Annotated[bool, Field(description="放开 F13–F24、NUMLOCK（标准 87 键以外，自检与演练用）")]
                   = False,
                   device: Device = None, url: Url = None, key: Key = None) -> CallToolResult:
    """经设备向插着的电脑发键盘、鼠标、多媒体输入（要先 stick_hid_arm）。会真的在那台电脑上打字、点击、移动鼠标，
    只在用户要求时用。键默认只认标准 87 键（字母、数字、F1–F12、编辑区、方向键、修饰键、MENU、PAUSE、SCROLLLOCK）。
    结果的 queued 是入队的项数（wait 也算一项）；wait=true 时新固件另带这批的 executed / dropped（实际执行与被清掉的项数）。
    wait=false 且规划时长超过剩余租约时带 warning（到期没执行的会被丢掉：先 stick_hid_arm 加长，或改用 stick_hid_play）。
    没解锁 error=hid_locked；写法不对或键不在 87 键里 bad_action（整批不发）；电脑没枚举 not_mounted；
    等待中租约到期 hid_lease_expired、急停 hid_stopped（data 带这批的 executed / dropped）。
    按下的键记进共用租约的登记（stick_hid_holds 看得到，stick_hid_lock 归还时只松开这些）。"""
    return _do(lambda: ops.hid_send_shared(_client(device, url, key), actions, "mcp", wait=wait, tag=tag,
                                           extended=extended))


@mcp.tool(annotations=WRITE)
def stick_hid_release(device: Device = None, url: Url = None, key: Key = None) -> CallToolResult:
    """松开所有键、鼠标键与多媒体键（发一条 RELEASE_ALL 时间线记录，排在队列已有项之后），不上锁。
    全局的：别的程序按着的键也松开（有别人在用时结果带 others 与 warning）；只松开自己的用 stick_hid_lock。
    要先 stick_hid_arm（没解锁 hid_locked）；要立即停下并清队列用 stick_hid_disarm。旧固件 unsupported。"""
    return _do(lambda: ops.hid_release_all_shared(_client(device, url, key), "mcp"))


@mcp.tool(annotations=DANGER)
def stick_hid_check(settle: Annotated[float, Field(description="发完等几秒再核对（0–10）")] = 0.8,
                    device: Device = None, url: Url = None, key: Key = None) -> CallToolResult:
    """HID 回环自检（只在 Windows、设备插在本机时）：自己解锁，用 Raw Input 只收本设备输入，真的发 F13–F24 各一次与鼠标
    右移 40 再左移 40（总是发，净位移为零），逐项核对按下 / 松开与鼠标净位移；结束时上锁收尾（stick_hid_lock，
    不急停、不暂停宏播放器；旧固件回落到急停时结果带 app_paused 与 resume）。前台程序会收到这些按键。参数在发键之前校验。"""
    return _do(lambda: _mark_app_paused(ops.hid_check(_client(device, url, key), settle=settle), device, url, key))


Wait = Annotated[bool, Field(description="等执行完再返回（默认）；false 时入队就返回")]
_HID_OUT = ("要先 stick_hid_arm（不会自动解锁）。会真的在插着的电脑上{what}，只在用户要求时用。"
            "租约：renew=true（默认）时下发与等待期间自己续期——剩余租约少于 15 秒或少于剩余规划时长就续到 "
            "max(30 秒, 剩余规划 + 15 秒)（上限 600 秒），返回 renewals 次数；所以播完设备多半还解锁着（剩约 15–30 秒），"
            "要马上上锁给 lock_after=true（或之后 stick_hid_lock）。renew=false 不续：租约到期设备清队列、松开并上锁，"
            "报 hid_lease_expired。返回记录数、批数、规划与实际时长（planned_ms / elapsed_ms），新固件另带 executed / dropped"
            "（这次实际执行与被清掉的项数）；没解锁 error=hid_locked，期间按 BOOT 急停 hid_stopped，租约到期 hid_lease_expired"
            "（data 带 executed / dropped），旧固件 unsupported。")


@mcp.tool(annotations=DANGER, description="下发时间线（格式见 docs/interfaces.md 第 8 节「时间线」、host/stick/hidtl.py），"
                                          "按设备队列分批续传，设备按每条的 dt 准时执行。三种给法选一种：file 本地二进制文件（6 字节一条）；"
                                          "records 记录数组 [{\"dt\":0,\"op\":\"key_down\",\"a\":4}, ..]（op：nop key_down key_up move "
                                          "btn_down btn_up wheel release_all consumer abs_x moveto；USB 模式 xinput 里只用 "
                                          "pad_down pad_up pad_trigger pad_stick_x pad_stick 与 nop release_all）；actions 动作列表（与 stick_hid_send 的 "
                                          "actions 同义，按 8 毫秒一帧排好）。键默认只认标准 87 键，extended=true 放开 F13–F24、NUMLOCK。"
                                          + _HID_OUT.format(what="按键、动鼠标"))
def stick_hid_play(file: Annotated[Optional[str], Field(description="本地时间线文件路径")] = None,
                   records: Annotated[Optional[list[dict[str, Any]]], Field(
                       description="时间线记录数组，每条 {dt, op, a?, b?, c?}（同 hidtl.Rec.to_dict）")] = None,
                   actions: Annotated[Optional[list[dict[str, Any]]], Field(
                       description="动作列表（同 stick_hid_send 的 actions）")] = None,
                   wait: Wait = True,
                   tag: Tag = None,
                   extended: Annotated[bool, Field(description="放开 F13–F24、NUMLOCK（标准 87 键以外，自检与演练用）")]
                   = False,
                   renew: Annotated[bool, Field(description="下发与等待期间自动续租约（默认）；false 不续，到期就停")] = True,
                   lock_after: Annotated[bool, Field(description="播完（或出错停下）上锁收尾，同 stick_hid_lock；要 wait=true")]
                   = False,
                   device: Device = None, url: Url = None, key: Key = None) -> CallToolResult:
    def run():
        if sum(x is not None for x in (file, records, actions)) != 1:
            raise StickError("bad_args", "file、records、actions 给一个")
        c = _client(device, url, key)
        if file is not None:
            return ops.hid_play_file(c, file, wait=wait, tag=tag, extended=extended, renew=renew, lock_after=lock_after)
        return ops.hid_play_json(c, records=records, actions=actions, wait=wait, tag=tag, extended=extended,
                                 renew=renew, lock_after=lock_after)
    return _do(run)


@mcp.tool(annotations=DANGER)
def stick_selftest(quick: Annotated[bool, Field(description="只跑 info、latency、memory、hid_loop（约 5 秒）")] = False,
                   pointer: Annotated[bool, Field(description="测绝对指针（会移动光标，最后放回原处）")] = True,
                   device: Device = None, url: Url = None, key: Key = None) -> CallToolResult:
    """危险：硬件层一键体检，改完固件后用（约 25 秒）。依次：info（能连、kernel、无崩溃转储）、latency（30 次签名请求）、
    memory（内部内存，结束时再查有没有泄漏）、hid_loop（同 stick_hid_check）、timing（Raw Input 计时 80 帧 F13–F24
    时间线）、pointer（绝对指针移到主屏 4 点再回来，读光标核对）、lease（解锁 2 秒按住 F13，看到期松开）、
    estop（5 秒 F14 序列中途 disarm）。会真的往插着的电脑按 F13–F24、移动光标（不点击），前台程序收得到；只在用户要求时用。
    结果 checks 每项 ok 为 true / false / null（跳过：非 Windows 或设备不在本机时依赖 Raw Input 的项跳过），
    带实测值 value 与阈值 limit；estop 项故意急停，结束时一定 disarm。disarm 会暂停应用来源的 HID（宏播放器按 BOOT 不再发键）：
    结果带 app_paused=true 与 resume 时，请人长按 BOOT 约 1 秒恢复（单击也能恢复，但会同时运行当前宏），
    或 stick_start 那个应用（如 macro）。"""
    from . import selftest

    return _do(lambda: _mark_app_paused(selftest.run(_client(device, url, key), pointer=pointer, quick=quick),
                                        device, url, key))


@mcp.tool(annotations=DANGER)
def stick_drill(name: Annotated[str, Field(description="演练名（同 stick.drills.NAMES）",
                                           json_schema_extra={"enum": ["kill-host", "reboot", "concurrent", "soak", "usb",
                                                                       "wifi", "crash", "crash-wdt"]})],
                minutes: Annotated[Optional[float], Field(description="演练时长（分钟，soak 用，0.1–600）；省略用默认")] = None,
                lease: Annotated[Optional[int], Field(description="解锁租约秒数 1–600；省略用演练自己的默认")] = None,
                device: Device = None, url: Url = None, key: Key = None) -> CallToolResult:
    """危险：跑一项故障演练（stick.drills），可能持续数分钟（soak 默认 30 分钟）。usb 要人拔插 USB；wifi 让设备自己断网
    （POST /v1/debug/net_drop，全自动，期间设备离线）；reboot 会重启设备；crash / crash-wdt 让设备真的崩溃重启（在按住 F19 时），
    核对电脑端松开、开机原因、转储与黑匣子，结束前等开机满 31 秒。会真的往插着的电脑按 F13–F24（不点鼠标），前台程序收得到；只在用户要求时用。结束时 disarm 并核对 held；
    disarm 会暂停应用来源的 HID，结果带 app_paused=true 与 resume 时，请人长按 BOOT 约 1 秒恢复（单击也能恢复，
    但会同时运行当前宏），或 stick_start 那个应用（如 macro）。
    返回 ok（true / false / null = 没观测到要的动作）、name、detail、observed。未知名称 error=bad_args；
    演练模块不可用 error=unsupported。"""
    def run():
        from .cli import _drills

        drills = _drills()
        names = list(getattr(drills, "NAMES", []))
        if names and name not in names:
            raise StickError("bad_args", f"没有演练 {name!r}，可选：{' '.join(names)}")
        if minutes is not None:
            _num("minutes", minutes, 0.1, 600)
        if lease is not None:
            _num("lease", lease, 1, 600, integer=True)
        return _mark_app_paused(drills.run(_client(device, url, key), name, minutes=minutes, lease=lease),
                                device, url, key)
    return _do(run)


@mcp.tool(annotations=DANGER)
def stick_usb(mode: Annotated[Literal["hid", "serial", "xinput"],
                              Field(description="hid 默认；serial 调试内核用；xinput 只当 XInput 手柄")],
              device: Device = None, url: Url = None, key: Key = None) -> CallToolResult:
    """危险：设 USB 模式后设备立即重启。hid：作为键盘鼠标，USB 串口消失（配对、串口调试要先 stick_boot rescue）；
    serial：保留 USB 串口，HID 不可用；xinput：整个设备只当一个 XInput 手柄（与 Xbox 360 有线手柄兼容），没有键盘鼠标，
    手柄用 stick_pad，切回给 mode=hid。只在用户要求时切换。"""
    return _do(lambda: ops.usb_mode(_client(device, url, key), mode))


@mcp.tool(annotations=DANGER)
def stick_pad(action: Annotated[Literal["press", "down", "up", "trigger", "stick", "neutral", "state"],
                                Field(description="press / down / up 手柄键；trigger 扳机；stick 摇杆；neutral 回中；state 只看状态")],
              args: Annotated[Optional[list[str]], Field(
                  description="press|down|up：[键]（a b x y lb rb ls rs start back guide dpad_up dpad_down dpad_left "
                              "dpad_right）；trigger：[lt|rt, 值]（0.0–1.0 或 0–255）；stick：[left|right, x, y]"
                              "（−1.0–1.0 或 −32768–32767，向右、向上为正）；neutral / state：不给")] = None,
              hold_ms: Annotated[Optional[int], Field(description="按住 / 压住 / 推住多少毫秒再松开回中（press 默认 100）")]
              = None,
              device: Device = None, url: Url = None, key: Key = None) -> CallToolResult:
    """手柄（设备 USB 模式 xinput；别的模式 error=wrong_usb_mode）。state 只读：按着的键、扳机、摇杆，与电脑发来的
    震动 rumble、玩家灯 led。其余动作危险：会真的让插着的电脑收到手柄输入（前台游戏或程序会响应），只在用户要求时用；
    要先 stick_hid_arm（不会自动解锁），用完 stick_hid_lock（手柄回中、上锁）。急停 stick_hid_disarm 或按 BOOT 也回中。"""
    from . import pad

    def run():
        c = _client(device, url, key)
        if action == "state":
            return pad.state(c)
        return pad.play(c, pad.build(action, list(args or []), hold_ms))
    return _do(run)


@mcp.tool(annotations=DANGER)
def stick_pad_send(actions: Annotated[list[dict[str, Any]], Field(
                       description='手柄动作列表，一个做完做下一个；每个一种写法（键名说做什么、值说对谁做）：'
                                   '{"btn":"a","dur"?:"4f"} 按一下；{"btn_down":"a"} / {"btn_up":"a"}；{"mash":"a","hz":15,"dur":2000} 连发；'
                                   '{"trigger":"lt|rt","value":0–1,"dur"?:0}；'
                                   '{"stick":"left|right","dir":"up|down|left|right|up_left|up_right|down_left|down_right","r"?:0–1,'
                                   '"dur"?:0,"ease"?:"linear|smooth"} 推住（或写 "x","y" −1–1，向右、向上为正；推到后一直保持，'
                                   'dur 是滑过去用多久；回中写 x 0 y 0）；{"flick":"left","dir":"down","dur"?:"6f"} 拨一下（自动回中）；'
                                   '{"motion":"left","seq":"236","step"?:"2f","hit"?:"x"} 搓招（seq 是数字键盘方向 1–9，5 是中；'
                                   'hit 是收招键，落在最后一格）；{"circle":"left|right","from"?:"right","turns":1,"cw"?:true,'
                                   '"dur":4000,"r"?:1} 转圈；{"wave":"right","period":800,"dur":3200,"x":{"c"?,"a"?,"f"?,"phase"?},'
                                   '"y":{…},"fade"?:[0,1]} 摆动（x、y 频率 1:2 是 8 字；扳机 lt / rt 直接写 c a f phase）；'
                                   '{"path":"right","pts":[[0,0,0],[300,1,0]]} 轨迹（[毫秒, x, y]，扳机 [毫秒, 值]）；'
                                   '{"neutral":true} 全部回中；{"wait":500}；{"together":[[…],[…]]} 同时（2–4 条轨，各是一串动作）。'
                                   '花时间的动作可带 "async":true（不等它做完，和后面的同时做）。时长：数字是毫秒，"2f" 是帧。'
                                   '连发、转圈、摆动的 dur 与 wait 可写 "until"（一直做下去，只能是所在那一串的最后一步；'
                                   '转圈这时写 "period" 一圈多久）。同一条通道上后开始的动作接管先前的。'
                                   '键：a b x y lb rb ls rs start back guide dpad_up dpad_down dpad_left dpad_right')],
                   replace: Annotated[Optional[Literal["1", "keep"]], Field(
                       description='替换设备上正在做的："1" 扔掉排着的、正在变化的动作停在当前值，这一批从现在开始（不回中）；'
                                   '"keep" 只扔排着的，正在变化的接着做。省略 = 排在后面')] = None,
                   fps: Annotated[int, Field(description="帧数按每秒几帧换算：30 / 60 / 120")] = 60,
                   deadzone: Annotated[str, Field(
                       description='"xinput"：摇杆值按 XInput 死区映射（力度 0.5 在游戏里约等于推一半）；"none" 原样发')] = "none",
                   dry_run: Annotated[bool, Field(
                       description="试走：只算不发，返回 ms、until、records 与 steps（每条通道在什么时刻做什么）")] = False,
                   hold_max: Annotated[float, Field(
                       description='以 "until" 结束时最长替它续租约多少秒（1–600）：这么久没有新的 stick_pad_send 就上锁回中')] = 60,
                   device: Device = None, url: Url = None, key: Key = None) -> CallToolResult:
    """危险：发手柄动作（设备 USB 模式 xinput；别的模式 error=wrong_usb_mode）。主机展开成时间线下发并等做完，
    会真的让插着的电脑收到手柄输入（前台游戏会响应），只在用户要求时用。要先 stick_hid_arm，用完 stick_hid_lock（回中、上锁）。
    动作在设备上按时刻执行（过渡、转圈、连发由设备自己做，约每毫秒上报一次）：别逐帧发，一次发一段；要改主意用 replace。
    推住、按住会一直保持；"until" 的动作做到被替换、回中、上锁或租约到期（租约到期 / 30 秒没有新动作设备会自己回中）。
    写错 error=bad_action（message 写第几个动作、哪里不对），一个都不发。返回 ms（这批共多久）、until。"""
    from . import pad

    return _do(lambda: pad.send(_client(device, url, key), actions, replace="keep" if replace == "keep" else bool(replace),
                                fps=fps, deadzone=deadzone, hold_max=hold_max, dry_run=dry_run))


@mcp.tool(annotations=DANGER)
def stick_pad_check(device: Device = None, url: Url = None, key: Key = None) -> CallToolResult:
    """手柄回环自检（只在 Windows、设备插在本机、USB 模式 xinput 时）：自己解锁，逐个按 14 个手柄键、压两个扳机、推两个摇杆，
    用 XInputGetState 读回核对（guide 键 XInput 不报，跳过），最后回中、上锁。前台程序会收到这些手柄输入。
    返回 ok、slot（XInput 槽 0–3）、passed / total 与每步结果；对不上 error=mismatch。"""
    from . import pad

    return _do(lambda: pad.pad_check(_client(device, url, key)))


@mcp.tool(annotations=DANGER)
def stick_pad_rate(mode: Annotated[Literal["usb", "timeline", "passive"], Field(
                       description="usb：设备探针量 USB 轮询率（名义 1000 Hz）；timeline：时间线每 interval_ms 推一次摇杆，"
                                   "量经时间线控制时的更新率（名义 250 Hz）；passive：只读不驱动（人摇手柄，或量别的 XInput 手柄）")] = "usb",
                   seconds: Annotated[float, Field(description="测几秒（1–9.5）")] = 5.0,
                   interval_ms: Annotated[int, Field(description="timeline 模式的推送间隔毫秒（4–1000）")] = 4,
                   slot: Annotated[Optional[int], Field(description="XInput 槽 0–3；省略时 usb / timeline 按一下 a 自己认")] = None,
                   device: Device = None, url: Url = None, key: Key = None) -> CallToolResult:
    """手柄轮询率 / 更新率（只在 Windows；同 XInputTest 的测法）：紧读 XInputGetState，包号变了算一份新报告，
    报 hz、间隔 avg / min / p50 / p95 / p99 / max（毫秒）、jitter_ms（标准差）、outliers（比中位数长 3 倍的卡顿）、
    poll_hz（每秒读了几次）。usb / timeline 要设备在 xinput 模式、插在本机：会解锁、让电脑收到摇杆输入（前台游戏会响应），
    测完回中上锁；usb 另带设备端 device.sent / ms。passive 只读、不碰设备。"""
    from . import pad

    return _do(lambda: pad.pad_rate(None if mode == "passive" else _client(device, url, key), mode=mode,
                                    seconds=seconds, interval_ms=interval_ms, slot=slot))


@mcp.tool(annotations=DANGER)
def stick_pad_engine(rounds: Annotated[int, Field(description="「同一份报告」测几次（1–500）")] = 100,
                     ramp_s: Annotated[float, Field(description="慢速过渡几秒（1–30）")] = 5.0,
                     device: Device = None, url: Url = None, key: Key = None) -> CallToolResult:
    """手柄引擎验收（只在 Windows、设备插在本机、USB 模式 xinput；docs/pad-actions.md 第 13 节第一步）：自己解锁，用 XInput 回读核对
    same_report（同一时刻的两摇杆、扳机、按钮在同一份报告里变）、edge（同一时刻按下又松开看得到）、slow_ramp（慢速过渡单调、
    到终点、不断流）、osc_rate（转圈时的上报频率，要 ≥ 900 Hz）、replace / replace_keep（替换不回中：正在转的圈停住 / 接着转），
    最后回中、上锁。前台程序会收到这些手柄输入。返回 ok 与每项的 results。"""
    from . import pad

    return _do(lambda: pad.engine_check(_client(device, url, key), rounds=rounds, ramp_s=ramp_s))


@mcp.tool(annotations=DANGER)
def stick_pad_latency(count: Annotated[int, Field(description="测几次（5–500）")] = 40,
                      gap_ms: Annotated[int, Field(description="两次之间隔几毫秒")] = 50,
                      device: Device = None, url: Url = None, key: Key = None) -> CallToolResult:
    """手柄延迟（只在 Windows、设备插在本机、USB 模式 xinput）：同一台电脑既发命令又紧读 XInput（一个时钟，不用对时），
    报 reply（发出 → 设备回复）与 seen（发出 → 电脑读到新状态）的 p50 / p95 / p99 / 最小 / 最大毫秒，以及折成 60 帧的帧数。
    每次只在死区里动一下右摇杆（游戏不会当成输入）。自己解锁，做完回中、上锁。"""
    from . import pad

    return _do(lambda: pad.pad_latency(_client(device, url, key), count=count, gap_ms=gap_ms))


# ==== 应用 ====
@mcp.tool(annotations=RO)
def stick_apps(device: Device = None, url: Url = None, key: Key = None) -> CallToolResult:
    """设备上的应用（编号、名称、版本、权限、自启动、大小；清单坏的带 error）、当前运行的应用与状态、内存。"""
    return _do(lambda: ops.apps_list(_client(device, url, key)))


@mcp.tool(annotations=WRITE)
def stick_push(dir: Annotated[str, Field(description="本地应用目录（manifest.json + main.lua …），目录名要等于清单 id")],
               start: Annotated[bool, Field(description="传完启动")] = True,
               settle: Annotated[float, Field(description="启动后收日志与事件的秒数")] = 1.0,
               snap: Annotated[bool, Field(description="之后截屏并附上图片")] = False,
               device: Device = None, url: Url = None, key: Key = None) -> CallToolResult:
    """改完应用后用：校验清单 → 上传全部文件到 /apps/<id>/ → 删掉本地已没有的 → 启动（会先停掉正在跑的别的应用，
    比如宏播放器：停了之后人单击 BOOT 不再跑宏，用完 stick_start id=macro 开回来）→ 带回启动结果、
    新日志（logs）、本应用错误行（errors）、app.emit 事件、运行状态，可选截屏（等界面切换完再截）。
    启动失败 error=app_error，message 是 Lua 错误。Lua API 见 docs/lua.md。最小应用（目录 apps/hi/）：
    manifest.json 写 {"id":"hi","name":"你好","version":"0.1.0","main":"main.lua"}（要发 HID 加 "perms":["hid"]）；
    main.lua 写 local l = ui.label({text="0", font=48, align="center"}); local n = 0;
    button.on(function(ev) if ev == "click" then n = n + 1; l:set({text=tostring(n)}); app.emit({n=n}) end end);
    app.on_message(function(d) l:set({text=tostring(d)}) end)（收 stick_msg）。只试一段代码用 stick_try。"""
    return _do(lambda: ops.push(_client(device, url, key), dir, start=start, settle=settle, snap_path=snap or None))


@mcp.tool(annotations=WRITE)
def stick_start(id: Annotated[str, Field(description="应用编号")],
                settle: Annotated[float, Field(description="启动后收日志与事件的秒数")] = 1.0,
                snap: Annotated[bool, Field(description="之后截屏并附上图片")] = False,
                device: Device = None, url: Url = None, key: Key = None) -> CallToolResult:
    """启动（或重启）设备上已有的应用，带回结果、新日志、事件、状态。没有这个应用 error=no_app（stick_apps 看已装的）。
    急停后重启应用也会恢复它的 HID（如 stick_start id=macro）。"""
    return _do(lambda: ops.start(_client(device, url, key), id, settle=settle, snap_path=snap or None))


@mcp.tool(annotations=WRITE)
def stick_stop(device: Device = None, url: Url = None, key: Key = None) -> CallToolResult:
    """停当前应用，回主页。"""
    return _do(lambda: ops.stop(_client(device, url, key)))


@mcp.tool(annotations=WRITE)
def stick_auto(id: Annotated[Optional[str], Field(description="应用编号；null 取消自启动")],
               device: Device = None, url: Url = None, key: Key = None) -> CallToolResult:
    """设开机自启动的应用（开机 3 秒后启动）。_ 开头的临时应用不能设。"""
    return _do(lambda: ops.auto(_client(device, url, key), id))


@mcp.tool(annotations=DANGER)
def stick_rm_app(id: Annotated[str, Field(description="应用编号")],
                 device: Device = None, url: Url = None, key: Key = None) -> CallToolResult:
    """危险：删掉设备上的应用目录 /apps/<id>/（在跑就先停，清自启动），不能撤销；应用数据 /data/<id>/ 保留。"""
    return _do(lambda: ops.rm_app(_client(device, url, key), id))


@mcp.tool(annotations=DANGER)
def stick_msg(data: Annotated[Any, Field(description="任意 JSON 值，交给应用的 app.on_message")],
              device: Device = None, url: Url = None, key: Key = None) -> CallToolResult:
    """危险：给当前运行的应用发消息，交给它的 app.on_message(fn)（docs/lua.md）。应用收到后可能按键：比如宏播放器的
    {"cmd":"run"} 会真的往插着的电脑按键（跑宏用 stick_macro_run，试走用 stick_macro_plan，都更直接）。没有应用在跑 error=no_app_running；
    应用出错停着 error=app_error（消息没送到，message 带应用的报错；stick_logs 看回溯，stick_start 重启）；
    应用没注册 app.on_message error=no_handler（收不了消息）。旧固件这两种情况也回 ok。"""
    return _do(lambda: ops.msg(_client(device, url, key), data))


@mcp.tool(annotations=RO)
def stick_events(since: Annotated[Optional[int], Field(description="从这个序号读起（含），取上次结果的 next；"
                                                                  "省略 = 从设备环里最早的一条读起")] = None,
                 max: Annotated[Optional[int], Field(description="最多几条 1–64")] = None,
                 follow_seconds: Annotated[float, Field(description="大于 0 时跟踪这么多秒再返回（0–60）")] = 0,
                 device: Device = None, url: Url = None, key: Key = None) -> CallToolResult:
    """应用用 app.emit 发给主机的事件（seq、ms、app、data）。next 是下次的 since。"""
    def run():
        if max is not None:
            _num("max", max, 1, 64, integer=True)
        _num("follow_seconds", follow_seconds, 0, FOLLOW_MAX)
        c = _client(device, url, key)
        if follow_seconds <= 0:
            return ops.events(c, since=since, max_n=max)
        evs = list(ops.follow_events(c, since=since, until=_until(follow_seconds)))
        seqs = [e["seq"] for e in evs if e.get("seq") is not None]
        return {"ok": True, "events": evs, "next": seqs[-1] + 1 if seqs else since}
    return _do(run)


@mcp.tool(annotations=DANGER)
def stick_try(code: Annotated[Optional[str], Field(description="Lua 代码（与 file 二选一）")] = None,
              file: Annotated[Optional[str], Field(description="本地 .lua 文件（与 code 二选一）")] = None,
              seconds: Annotated[float, Field(description="跑几秒再收结果（0–60）")] = 3.0,
              snap: Annotated[bool, Field(description="截屏并附上图片")] = True,
              hid: Annotated[bool, Field(description="清单带 hid 权限（应用能直接发 HID，不用 arm）")] = False,
              device: Device = None, url: Url = None, key: Key = None) -> CallToolResult:
    """试一段应用代码：作为临时应用 _try 推上去启动，跑 seconds 秒，带回启动结果、日志、错误行、事件与截屏。
    启动会先停掉正在跑的应用（比如宏播放器：停了之后人单击 BOOT 不再跑宏，用完 stick_start id=macro 开回来）。
    hid=true 时代码里的 hid.* 会直接往插着的电脑按键（不用先解锁），只在用户要求时用。
    跑完不停（stick_stop 停）。临时应用留在设备的 /apps/_try/（stick_apps 里看得到），下次 stick_try 覆盖；
    不要了用 stick_rm_app _try 删。验证 Lua API 或界面写法用它，正式应用用 stick_push。"""
    return _do(lambda: ops.try_(_client(device, url, key), code=code, file=file, seconds=seconds,
                                snap_path=snap, hid=hid))


@mcp.tool(annotations=DANGER)
def stick_eval(code: Annotated[str, Field(description="Lua 代码，用 return 带回值，如 return sys.heap()")],
               timeout_ms: Annotated[int, Field(description="超时毫秒 1–10000")] = 2000,
               device: Device = None, url: Url = None, key: Key = None) -> CallToolResult:
    """危险：在当前应用的 Lua 状态里跑一段代码（没有应用就用临时状态），返回 result 与 prints。查看或改应用内部状态用。
    应用有 hid 权限时（如宏播放器），代码里的 hid.* 会直接往插着的电脑按键，不用先解锁；只读的查看用 return 取值。
    超时 error=timeout（代码可能有死循环，或加大 timeout_ms）；Lua 出错 error=lua_error。"""
    return _do(lambda: ops.eval_(_client(device, url, key), code, timeout_ms))


@mcp.tool(annotations=RO)
def stick_button(since: Annotated[int, Field(description="只要这个序号之后的（上次结果的 next）；0 = 最近的")] = 0,
                 wait_s: Annotated[float, Field(description="大于 0 时等这么多秒（0–600），直到有单击 / 双击 / 长按")] = 0,
                 device: Device = None, url: Url = None, key: Key = None) -> CallToolResult:
    """设备 BOOT 键的事件：ev 为 down up click double long hold（hold = 按住 5 秒，系统进配网），
    stop 为真表示这一按是急停（按下时 HID 正在输出或已解锁）。用来让人按键确认、开始 / 停止一段操作。
    wait_s 秒内没有手势不算出错：ok=true、timed_out=true、ev=null，next 留给下次接着等。"""
    def run():
        _num("wait_s", wait_s, 0, 600)
        c = _client(device, url, key)
        if wait_s > 0:
            s0 = since or ops.button_events(c, 0, 1)["next"]
            try:
                return ops.button_wait(c, timeout=wait_s, since=s0)
            except StickError as e:
                if e.code != "timeout":
                    raise
                return {"ok": True, "timed_out": True, "ev": None, "next": s0}
        return ops.button_events(c, since)
    return _do(run)


@mcp.tool(annotations=WRITE)
def stick_monitor(status: Annotated[Optional[dict[str, Any]], Field(
                      description='监视页显示的状态（整体替换，没给的字段留空）：name（名字）、mode（徽章，如 "LOOP"）、source、'
                                  'state（ready 就绪 / running 运行中 / done 完成〔中性色，正常结束用它〕 / stopped 已停止〔红色，'
                                  '被中止〕 / error 出错）、title、line1、line2、progress（0–100）；省略只查看')] = None,
                  ttl_s: Annotated[int, Field(description="多少秒后自动清（1–3600，没有「不过期」；长任务要在到期前再设一次续上）")]
                  = 60,
                  clear: Annotated[bool, Field(description="清掉状态（不论谁设的，包括应用自己设的）")] = False,
                  device: Device = None, url: Url = None, key: Key = None) -> CallToolResult:
    """设备屏幕的监视页（用 HID 时整屏显示）：名字、模式、第几步、进度与刚发出的键。网络来源解锁时自动显示「实时控制」；
    给了 status 就改成你的说明（如当前在第几步），ttl_s 秒后自动清（默认 60 秒：长任务的进度会自己消失，
    要么给够 ttl_s，要么每步更新时再设一次）。整体替换：没给 line2 时那一行留空（旧固件显示「等待按键」）。
    只改屏幕，不发任何输入。设置后回显设备上生效的内容（visible、owner、status、ttl_s）；旧固件不认 done 时
    改用 ready、progress 100 并带 note。
    clear 连应用自己设的状态也清：宏播放器的状态区会空着，直到它下次更新（换宏、运行）或重启它（stick_start macro）。
    只想撤掉自己设的，等 ttl_s 到期即可。"""
    def run():
        c = _client(device, url, key)
        if clear:
            return ops.monitor_clear(c)
        if status is not None:
            _num("ttl_s", ttl_s, 1, ops.MON_TTL_MAX, integer=True)
            return ops.monitor_set(c, status, ttl_s)
        return ops.monitor_get(c)
    return _do(run)


@mcp.tool(annotations=WRITE)
def stick_preview(image: Annotated[Optional[str], Field(
                      description="图片路径（PNG 等，相对项目根或绝对），必须正好 320×172，不缩放；省略只查看")] = None,
                  seconds: Annotated[int, Field(description="显示几秒（1–600），到时设备自动撤掉")] = 30,
                  stop: Annotated[bool, Field(description="立即撤掉预览")] = False,
                  device: Device = None, url: Url = None, key: Key = None) -> CallToolResult:
    """整屏样张预览：把一张 320×172 的图盖在设备屏幕最上层（连状态栏、HID 安全描边一起盖住）显示 seconds 秒，
    用来在真机上看界面样张；再推一张就换图并重新计时。回 active、left_s。只改屏幕，之后可用 stick_snap 核对。"""
    def run():
        c = _client(device, url, key)
        if stop:
            return ops.ui_preview_stop(c)
        if image:
            return ops.ui_preview(c, _abs(image), seconds)
        return ops.ui_preview_status(c)
    return _do(run, image=False)


@mcp.tool(annotations=RO)
def stick_ui(layer: Annotated[Literal["app", "top", "all"],
                              Field(description="app 应用区（默认）/ top 状态栏与系统页 / all")] = "app",
             device: Device = None, url: Url = None, key: Key = None) -> CallToolResult:
    """界面对象树（类型、屏幕绝对坐标、宽高、文字、是否隐藏、子对象）。核对布局时比截图更精确。
    app 层只有应用自己建的控件：没有应用在跑、或应用没建控件（如宏播放器只用系统界面）时是空树，不是出错；
    看状态栏与系统页用 top，看全部用 all。"""
    return _do(lambda: ops.ui_tree(_client(device, url, key), layer))


@mcp.tool(annotations=WRITE)
def stick_tz(zone: Annotated[Optional[str], Field(description="设成这个 IANA 时区，如 Asia/Shanghai、Australia/Sydney")]
             = None,
             local: Annotated[bool, Field(description="设成本机（跑这个 MCP 服务的电脑）的时区")] = False,
             show: Annotated[bool, Field(description="只看（同都不给）")] = False,
             device: Device = None, url: Url = None, key: Key = None) -> CallToolResult:
    """设备时区。都不给只看：设备的时区与时间、本机时区（host）、两边是否一致（same）。
    要改就给 zone（IANA 名）或 local=true（设成本机时区）；存 NVS，立即生效，sys.date、时钟应用、黑匣子校时行跟着变，
    结果带 changed。stick_deploy 确认后发现与本机不一致也会自动同步。时区名不认识 error=bad_zone。"""
    def run():
        if zone and local:
            raise StickError("bad_args", "zone 与 local 只能给一个")
        if show and (zone or local):
            raise StickError("bad_args", "show 只看不改，不和 zone / local 一起用")
        c = _client(device, url, key)
        if zone or local:
            return ops.tz_sync(c, zone or None)
        return ops.tz_show(c)
    return _do(run)


@mcp.tool(annotations=WRITE)
def stick_lang(lang: Annotated[Optional[Literal["zh", "en"]], Field(description="zh 中文 / en 英文；省略只看")] = None,
               device: Device = None, url: Url = None, key: Key = None) -> CallToolResult:
    """设备屏幕（系统界面）的语言，存 NVS、立即生效，内核与恢复固件都认。只管系统界面，不改应用、日志与接口回复。
    设过一次（哪怕设回原值）chosen 就变 true：之后配网页不再按手机语言自动选。省略 lang 只看，不改 chosen。"""
    return _do(lambda: ops.lang(_client(device, url, key), lang))


@mcp.tool(annotations=WRITE)
def stick_display(brightness: Annotated[Optional[int], Field(description="常亮亮度 10–100（%）")] = None,
                  dim_s: Annotated[Optional[int], Field(description="空闲多少秒调暗；0 = 不调暗；否则 10–86400")] = None,
                  off_s: Annotated[Optional[int], Field(description="空闲多少秒关背光；0 = 不关（常亮）；否则 10–86400 且大于 dim_s")] = None,
                  style: Annotated[Optional[str], Field(description="界面风格 id（如 b 柔光）；可选的见回复的 styles")] = None,
                  device: Device = None, url: Url = None, key: Key = None) -> CallToolResult:
    """屏幕设置（只在内核）：常亮亮度、空闲多久调暗（到 20%）、多久关背光、界面风格。只关背光，设备照常运行。
    都不给只看；给了的才改，存进设备、立即生效，内核与恢复固件都照它点背光。出厂 80% / 60 秒 / 300 秒。
    要设备一直亮着当小屏幕用：dim_s=0、off_s=0。换 style 不重启：系统界面立即按新风格重建，应用画的界面不动；
    恢复固件的风格固定是 b。不合规回 bad_display（见 message）。结果另带 lang（系统界面语言，改用 stick_lang）。"""
    return _do(lambda: ops.display(_client(device, url, key), brightness, dim_s, off_s, style))


# ==== 文件 ====
@mcp.tool(annotations=RO)
def stick_fs_ls(path: Annotated[str, Field(description="存储区路径，以 / 开头，如 /apps")] = "/",
                device: Device = None, url: Url = None, key: Key = None) -> CallToolResult:
    """列存储区目录（/apps 应用、/data 应用数据、/fonts 字库），带已用与总容量。"""
    return _do(lambda: ops.fs_ls(_client(device, url, key), path))


@mcp.tool(annotations=RO)
def stick_fs_get(path: Annotated[str, Field(description="存储区路径，如 /data/clock/kv.json")],
                 out: Annotated[Optional[str], Field(description="存到本地这个路径；省略时文本直接返回")] = None,
                 device: Device = None, url: Url = None, key: Key = None) -> CallToolResult:
    """取设备上的文件。不给 out 时 64 KB 以内的文本放在 text 里，其它存到 out/fs/ 并给出 saved 路径。"""
    return _do(lambda: ops.fs_get(_client(device, url, key), path, out))


@mcp.tool(annotations=WRITE)
def stick_fs_put(local: Annotated[str, Field(description="本地文件")],
                 path: Annotated[str, Field(description="存储区路径，如 /apps/clock/logo.bin")],
                 device: Device = None, url: Url = None, key: Key = None) -> CallToolResult:
    """传一个文件到设备（≤ 2 MB，自动建上级目录，覆盖同名文件）。传整个应用用 stick_push。"""
    return _do(lambda: ops.fs_put(_client(device, url, key), local, path))


@mcp.tool(annotations=DANGER)
def stick_fs_rm(path: Annotated[str, Field(description="存储区路径")],
                recursive: Annotated[bool, Field(description="连目录与其中文件一起删")] = False,
                device: Device = None, url: Url = None, key: Key = None) -> CallToolResult:
    """危险：删设备上的文件或目录，不能撤销。目录不空时要 recursive=true。"""
    return _do(lambda: ops.fs_rm(_client(device, url, key), path, recursive))


SdPath = Annotated[str, Field(description="卡上路径，以 / 开头，≤ 160 字节，不含 : * ? \" < > |")]


@mcp.tool(annotations=RO)
def stick_sd_ls(path: Annotated[str, Field(description="卡上路径，以 / 开头")] = "/",
                device: Device = None, url: Url = None, key: Key = None) -> CallToolResult:
    """列 TF 卡目录（最多 256 项，超了 truncated=true），带已用与总容量。没插卡或挂不上 error=no_card，message 说原因。"""
    return _do(lambda: ops.sd_ls(_client(device, url, key), path))


@mcp.tool(annotations=RO)
def stick_sd_get(path: SdPath,
                 out: Annotated[Optional[str], Field(description="存到本地这个路径（已有目录就存到它下面）；"
                                                              "省略时小文本直接返回")] = None,
                 device: Device = None, url: Url = None, key: Key = None) -> CallToolResult:
    """取 TF 卡上的文件，按 256 KB 分块读。不给 out 时 64 KB 以内的文本放在 text 里，其它存到 out/sd/ 并给出 saved 路径。
    先写 .part，中断后再调会续传（resumed 是续传起点）。返回 size 与计时 seconds、kbps（KB/s）。"""
    return _do(lambda: ops.sd_get(_client(device, url, key), path, out))


@mcp.tool(annotations=WRITE)
def stick_sd_put(path: SdPath,
                 local: Annotated[Optional[str], Field(description="本地文件或目录（与 records、actions 三选一）")] = None,
                 records: Annotated[Optional[list[dict[str, Any]]], Field(
                     description="时间线记录数组（同 stick_hid_play 的 records），在本机编成 .tl 再传")] = None,
                 actions: Annotated[Optional[list[dict[str, Any]]], Field(
                     description="动作列表（同 stick_hid_send 的 actions），在本机按 8 毫秒一帧编成 .tl 再传")] = None,
                 extended: Annotated[bool, Field(description="配 records / actions：放开 F13–F24、NUMLOCK")] = False,
                 outside: Annotated[bool, Field(description="写到 /stick/ 以外；默认只许 /stick/ 下（卡上原有的东西是站长的）")] = False,
                 device: Device = None, url: Url = None, key: Key = None) -> CallToolResult:
    """传到 TF 卡，按 256 KB 分块写（设备先写临时文件，最后一块改名，覆盖同名文件），自动建上级目录。
    local 是目录时整棵树传到 path 下，返回 files 与 bytes；是文件时 path 是目标文件路径。卡满 error=no_space。
    给 records 或 actions 时在本机编成卡上时间线（.tl，6 字节一条）传到 path（如 /stick/macros/a.tl），返回 records、
    duration_ms 与本地副本 local（out/tl/），之后 stick_sd_play 播。卡上时间线不限 87 键（设备认全表），
    但这里编码时默认只认标准 87 键，要 F13–F24、NUMLOCK 给 extended=true。
    目标默认要在 /stick/ 下，别处 error=outside_stick；确实要写卡上别处才传 outside=true。"""
    def run():
        if sum(x is not None for x in (local, records, actions)) != 1:
            raise StickError("bad_args", "local、records、actions 给一个")
        c = _client(device, url, key)
        if local is not None:
            if extended:
                raise StickError("bad_args", "extended 只配 records / actions")
            return ops.sd_put(c, local, path, outside=outside)
        return ops.sd_put_timeline(c, path, records=records, actions=actions, extended=extended, outside=outside)
    return _do(run)


@mcp.tool(annotations=DANGER)
def stick_sd_rm(path: SdPath,
                recursive: Annotated[bool, Field(description="连目录与其中文件一起删")] = False,
                outside: Annotated[bool, Field(description="删 /stick/ 以外的东西；默认只许 /stick/ 下（卡上原有的东西是站长的）")] = False,
                device: Device = None, url: Url = None, key: Key = None) -> CallToolResult:
    """危险：删 TF 卡上的文件或目录，不能撤销。目录不空时要 recursive=true；不能删根。
    默认只许删 /stick/ 下，别处 error=outside_stick；卡上原有的东西别删，确实要删才传 outside=true。"""
    return _do(lambda: ops.sd_rm(_client(device, url, key), path, recursive, outside))


@mcp.tool(annotations=DANGER)
def stick_sd_play(path: Annotated[str, Field(description="卡上的时间线文件，如 /stick/macros/a.tl（规则同 stick_sd_get）")],
                  tag: Annotated[Optional[str], Field(description="批次标签（1–32 个 [A-Za-z0-9_.:-]）；省略时设备用 sdplay")]
                  = None,
                  wait: Annotated[bool, Field(description="等播完或被停再返回（每 0.5 秒查一次，期间自己续期）；"
                                                          "false 开播就返回")] = False,
                  device: Device = None, url: Url = None, key: Key = None) -> CallToolResult:
    """让设备播 TF 卡上的时间线文件：设备边读边送进 HID 队列，不经网络，适合大宏。文件格式 = 第 8 节的 6 字节时间线
    记录首尾相接、没有文件头（同 stick_hid_play 的文件，host/stick/hidtl.py 生成），先用 stick_sd_put 传上卡。
    会真的在插着的电脑上按键、动鼠标，只在用户要求时用。网络来源：要先 stick_hid_arm（不会自动解锁），租约照常，
    到期设备停播并松手；长宏要续期（wait=true 时自己续，返回 renewals；wait=false 要自己再 stick_hid_arm）。
    返回 records 与 duration_ms（规划时长 = 各条记录的 dt 相加，设备按它准时执行）；wait 时另有 state（done / stopped）、
    done（实际执行的条数，新固件；旧固件停播后可能不准）、elapsed_ms（设备报的实际用时，含开播准备，通常比规划多几十毫秒；两者之差就是节奏误差的上限）、why、completed。
    设备先整个校验：不合法 error=bad_action（message「第 N 条记录：原因」或长度原因），没卡 no_card，不在 not_found，
    是目录 is_dir，正在播 busy，没解锁 hid_locked。停播用 stick_sd_play_stop，看进度用 stick_sd_play_status。"""
    return _do(lambda: ops.sd_play(_client(device, url, key), path, tag=tag, wait=wait))


@mcp.tool(annotations=RO)
def stick_sd_play_status(device: Device = None, url: Url = None, key: Key = None) -> CallToolResult:
    """卡上时间线的播放状态：state（idle 开机后没播过 / checking 开播前校验中 / playing / done / stopped）、path、
    src（net 主机 / app 应用）、
    tag、records、sent（已入队：交给 HID 队列的条数，不代表按出去了）、done（实际执行的条数；新固件停播后也准，
    被清掉的不算；旧固件停播后可能停在上一批的累计值）、duration_ms、elapsed_ms、why（stopped 的原因：
    stop 停播、flushed 闸门清了队列〔急停、租约到期、应用停止〕、sd_read 读卡出错、file_changed 播放中文件被改、
    bad_action 校验不过、locked 闸门没开、not_mounted 电脑没枚举；细节在 message）。"""
    return _do(lambda: ops.sd_play_status(_client(device, url, key)))


@mcp.tool(annotations=WRITE)
def stick_sd_play_stop(device: Device = None, url: Url = None, key: Key = None) -> CallToolResult:
    """停播卡上的时间线：送料停止，清掉队列里没发的项、松开全部；不算急停（不上锁）。没在播也回 ok。"""
    return _do(lambda: ops.sd_play_stop(_client(device, url, key)))


# ==== 设备网页（docs/web.md 第 5、10 节） ====
Dist = Annotated[Optional[str], Field(description="构建输出目录，默认 web/dist")]


@mcp.tool(annotations=WRITE)
def stick_www_build() -> CallToolResult:
    """在仓库根下跑 node web/tools/build.mjs，产出 web/dist/（各文件的 <路径>.gz 与 manifest.json），
    顺带把主机工具的 wheel 放进 web/dist/sdk/（推上去就是设备的 /sdk/<wheel>，Agent 用 uvx 从那里装；不进 git）。
    返回 version、files、size（原大小）、gz（压缩后）、tail（构建输出最后几行）。没有脚本 not_found，没有 node no_node，
    构建失败 build_failed（tail 里有输出）。"""
    from . import webops

    return _do(lambda: webops.www_build())


@mcp.tool(annotations=WRITE)
def stick_www_push(dir: Dist = None, device: Device = None, url: Url = None, key: Key = None) -> CallToolResult:
    """把构建好的设备网页推到设备：按 manifest 逐个写存储区 /www/<路径>.gz，最后写 /www/manifest.json，
    再删掉 /www 下清单里没有的旧文件（deleted）。返回 uploaded、bytes、version。之后浏览器打开设备 IP 就是新版。"""
    from . import webops

    return _do(lambda: webops.www_push(_client(device, url, key), dir))


@mcp.tool(annotations=RO)
def stick_www_status(dir: Dist = None, device: Device = None, url: Url = None, key: Key = None) -> CallToolResult:
    """本地构建（web/dist/manifest.json）与设备上设备网页（/v1/info 的 www）的版本：local、device（null = 没装）、
    same（一致）。只比设备网页；固件是不是最新用 stick_info check_latest=true。"""
    from . import webops

    return _do(lambda: webops.www_status(_client(device, url, key), dir))


# ==== 宏（docs/web.md 第 7、10 节） ====
MacroName = Annotated[str, Field(description="宏名（设备上的文件名去掉 .json）")]
Sd = Annotated[bool, Field(description="TF 卡上的（/sd/stick/data/macro/）；false = 设备存储区（/fs/data/macro/）")]


@mcp.tool(annotations=RO)
def stick_macro_ls(all_kinds: Annotated[bool, Field(description="键盘宏、手柄宏都列；默认只列和设备 USB 模式同种的")] = False,
                   device: Device = None, url: Url = None, key: Key = None) -> CallToolResult:
    """列宏：fs（设备）与 sd（TF 卡，null = 读不了，原因在 sd_error）两组，每个带 kind（keyboard 键盘宏 / gamepad 手柄宏）、
    mode、steps（展开前步骤数）、expanded（展开 repeat 后一轮的步数）、rev、author、current；current 是当前宏 {where,name}；
    player 是宏播放器（应用 macro）状态：installed、running、monitor（监视页上的名字、模式、第几步）。
    默认只列和设备 USB 模式同种的宏（usb hid → 键盘宏，xinput → 手柄宏）：结果的 kind 是这次列的种类、hidden 是藏起来的个数。"""
    from . import webops

    return _do(lambda: webops.macro_ls(_client(device, url, key), all_kinds=all_kinds))


@mcp.tool(annotations=RO)
def stick_macro_get(name: MacroName, sd: Sd = False,
                    out: Annotated[Optional[str], Field(description="存到本地这个文件（缩进的 JSON）；省略只返回")] = None,
                    device: Device = None, url: Url = None, key: Key = None) -> CallToolResult:
    """取宏 JSON（doc，设备上存的原样）。格式见 web/spec/macro.schema.json，步骤与 POST /v1/hid 的动作同名同义：
    {"name","mode":"once|loop","author","rev","note","steps":[{"tap":"S","mods":["ctrl","shift"]},{"tap":"ENTER"},
    {"down":"LSHIFT"},{"up":"LSHIFT"},{"up":"all"},{"text":"hello"},{"media":"volume_up"},{"wait":500},{"wait":[300,800]},
    {"move":[dx,dy]},{"moveto":[x%,y%]},{"click":"left","n":2},{"press":"left"},{"release":"left"},{"wheel":-3},
    {"hwheel":2},{"repeat":3,"steps":[..]}]}，每步可带 label。键名是标准 87 键（大写规范写法，不分大小写），mods 是
    ctrl shift alt gui rctrl rshift ralt rgui。不合法时带 errors（每处一条，带步骤路径和改法）。
    手柄宏顶层多一个 "kind":"gamepad"，steps 是手柄动作（写法见 stick_pad_send：btn / btn_down / btn_up / mash / trigger / stick /
    flick / motion / circle / wave / path / neutral / wait / together，时长是毫秒数或 "4f" 这样的帧数），每步同样可带 label，
    也能用 repeat；顶层可带 "fps"（30 / 60 / 120，帧按它换算）与 "deadzone":"xinput"（摇杆力度按游戏里的手感算）。"""
    from . import webops

    return _do(lambda: webops.macro_get(_client(device, url, key), name, sd=sd, out=out))


@mcp.tool(annotations=WRITE)
def stick_macro_put(file: Annotated[Optional[str], Field(description="本地宏 JSON 文件（与 doc 二选一）；成功后它的 rev 会改成新值")]
                    = None,
                    doc: Annotated[Optional[dict[str, Any]], Field(description="宏 JSON 对象（与 file 二选一）")] = None,
                    sd: Sd = False,
                    name: Annotated[Optional[str], Field(description="宏名；默认用 JSON 的 name，再没有用文件名")] = None,
                    force: Annotated[bool, Field(description="设备上的 rev 与本地不同（或本地没带 rev）也覆盖")] = False,
                    device: Device = None, url: Url = None, key: Key = None) -> CallToolResult:
    """校验后上传宏（格式见 stick_macro_get：tap+mods、text、media、wheel、hwheel、wait、move、moveto、
    click、press、release、repeat、label；不带版本字段 v）。不认识的写法（key / type / scroll、顶层 v）不自动改，报错并给出该怎么写。规则：键名只认标准 87 键，text 只限 ASCII（≤ 1000 字；中文写不进宏：改写成英文或拼音），
    wait 0–600000 或 [小, 大]，wheel / hwheel ±127 不为 0，label 最长 24 字节（UTF-8，一个汉字 3 字节），
    展开前 ≤ 500 个步骤对象，≤ 16 KB，repeat 1–1000 最多嵌套 4 层。
    不合法 error=bad_macro（errors 列出每处，带步骤路径如 steps[3].steps[0]）。rev 是乐观锁：设备上已有同名宏而 doc
    不带 rev 或 rev 与设备上的不同，都 error=conflict（remote_rev、local_rev）——更新已有的宏先 stick_macro_get 取回
    （带 rev）改完再传，或 force=true 覆盖。成功返回新 rev（= 原 rev + 1）。
    更新的是当前宏且播放器空闲时让它 reload。只上传，不按键。
    手柄宏（doc 顶层 "kind":"gamepad"，步骤是 stick_pad_send 的手柄动作，见 stick_macro_get）同样在这里校验后上传：不合法时
    errors 说第几个步骤、哪个字段；一轮展开后最多 8000 条记录。哪种 USB 模式下都能上传，但只在手柄模式下显示、能运行。"""
    from . import webops

    return _do(lambda: webops.macro_put(_client(device, url, key), file=file, doc=doc, sd=sd, name=name, force=force))


@mcp.tool(annotations=DANGER)
def stick_macro_rm(name: MacroName, sd: Sd = False,
                   device: Device = None, url: Url = None, key: Key = None) -> CallToolResult:
    """危险：删设备（或 TF 卡）上的宏文件，不能撤销。删的是当前宏时结果带 note。"""
    from . import webops

    return _do(lambda: webops.macro_rm(_client(device, url, key), name, sd=sd))


@mcp.tool(annotations=WRITE)
def stick_macro_select(name: MacroName, sd: Sd = False,
                       device: Device = None, url: Url = None, key: Key = None) -> CallToolResult:
    """设为当前宏（之后单击设备 BOOT 就跑它）。宏播放器没在跑就先启动它（会停掉别的应用，player_started、stopped_app）。
    宏坏了或不在 error=macro_error；没装播放器 no_player（先 stick_push apps/macro）。不按键。
    只能选和设备现在的 USB 模式同种的宏（键盘鼠标模式选键盘宏，手柄模式选手柄宏），另一种 error=macro_error，message 说先切模式；
    两种模式各记各的当前宏，切模式（stick_usb）后用回那个模式上次选的。"""
    from . import webops

    return _do(lambda: webops.macro_select(_client(device, url, key), name, sd=sd))


@mcp.tool(annotations=DANGER)
def stick_macro_run(name: Annotated[Optional[str], Field(description="试运行的宏名（不改当前宏，按 once 跑一遍，"
                                                                    "loop 的也只跑一轮，除非给 rounds）；省略跑当前宏")] = None,
                    sd: Sd = False,
                    rounds: Annotated[Optional[int], Field(description="跑几轮后停（1–20），用来试跑 loop 宏；"
                                                                      "省略按宏自己的 mode")] = None,
                    device: Device = None, url: Url = None, key: Key = None) -> CallToolResult:
    """危险：让设备上的宏播放器跑宏，会真的往插着的电脑按键、打字、动鼠标、点击（手柄宏是真的按手柄键、推摇杆）。调用前先跟用户确认电脑的前台窗口是
    要操作的那个（否则会打进别的程序，比如这个对话框），只在用户要求时用。立即返回（started 事件在 event 里：name、
    mode、total、rounds）；进度看 stick_monitor，事件看 stick_events（done / stopped 带 sent_keys = 这一轮实际发出的
    HID 动作数），停用 stick_macro_stop 或人单击 BOOT。宏播放器没在跑就先启动它；HID 没就绪（电脑没认到、急停后没恢复）
    error=macro_error——急停暂停时带 app_paused 与 resume：长按 BOOT 约 1 秒恢复，或 stick_start id=macro 重启播放器。
    旧播放器不认 rounds（结果带 note）。"""
    from . import webops

    return _do(lambda: webops.macro_run(_client(device, url, key), name, sd=sd, rounds=rounds))


@mcp.tool(annotations=WRITE)
def stick_macro_plan(name: Annotated[Optional[str], Field(description="设备上的宏名（name、file、doc 给一个）")] = None,
                     sd: Sd = False,
                     file: Annotated[Optional[str], Field(description="本机的宏 JSON 文件（不上传）")] = None,
                     doc: Annotated[Optional[dict[str, Any]], Field(description="宏对象（同 stick_macro_put 的 doc，不上传）")] = None,
                     trace: Annotated[int, Field(description="走前几步（0–200）")] = 20,
                     json_out: Annotated[bool, Field(description="带回播放器规范化后的 JSON")] = False,
                     device: Device = None, url: Url = None, key: Key = None) -> CallToolResult:
    """试走一个宏，**不按键**：设备上的宏播放器按真正播放的规则解析、展开，报每步会换成什么 HID 调用（trace）、
    步骤对象数（objects）、展开后一轮步数（total）、一轮估计用时（est_ms）。不改当前宏、不停正在跑的宏。
    写完或改完宏、真跑（stick_macro_run，会按键）之前先用它核对。宏不合规 error=bad_macro（message 说哪一步、怎么改）。
    宏播放器没在跑会先启动它，前台若是别的应用会被停掉（结果带 stopped_app）。"""
    from . import webops

    return _do(lambda: webops.macro_plan(_client(device, url, key), name, sd=sd, file=file, doc=doc,
                                         trace=trace, json_out=json_out))


@mcp.tool(annotations=WRITE)
def stick_macro_stop(device: Device = None, url: Url = None, key: Key = None) -> CallToolResult:
    """停下正在跑的宏（取消后面的步骤、松开全部键；手柄宏是清掉还没执行的并回中，约 50 毫秒内生效）；键盘宏最多再执行完当前这一步（打字最多再打 16 个字符）。
    结果的 running 是宏播放器（应用 macro）在不在跑，was_running 是停之前有没有宏在跑（false = 本来就空闲），
    sent_keys 是被停的这一轮实际发出的 HID 动作数（新播放器）。播放器没在跑就什么都不做（running=false、was_running=false）。"""
    from . import webops

    return _do(lambda: webops.macro_stop(_client(device, url, key)))


@mcp.tool(annotations=WRITE)
def stick_fonts_push(device: Device = None, url: Url = None, key: Key = None) -> CallToolResult:
    """推完整中文字库 out/fonts/cjk.ttf 到设备 /fonts/，删掉旧的 cjk14.bin、cjk20.bin。字库开机载入，推完要 stick_reboot 才生效。"""
    return _do(lambda: ops.fonts_push(_client(device, url, key)))


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
