"""设备上的宏（宏播放器，应用 macro）：列、取、校验、上传、试走、设为当前、运行、停、删。

session.macros 是硬件层 stick.webops.macro_* 与 stick.macro.check 的薄封装，规则都在硬件层
（宏 JSON 见 docs/web.md 第 7 节：{"name","kind"?,"mode","steps":[..]}；键盘宏的步骤是 tap / text / click…，
手柄宏顶层写 "kind": "gamepad"、步骤是手柄动作）。宏只在同种的 USB 模式下列出与运行：hid → 键盘宏，xinput → 手柄宏。

成功返回 dict（含 ok，形状同硬件层），出错抛 stick.client.StickError。宏由设备上的播放器自己播（应用来源），
不占会话的解锁租约；run 会真的往插着的电脑按键或发手柄输入。

    with connect() as dev:
        doc = {"name": "连跳", "kind": "gamepad", "steps": [{"btn": "a"}, {"wait": 200}, {"btn": "a"}]}
        assert dev.macros.check(doc) == []
        dev.macros.put(doc)
        dev.macros.plan(name="连跳")                       # 试走：不按键
        dev.macros.run("连跳")                             # 试运行一遍
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Optional

from stick import macro as hmacro
from stick import webops

if TYPE_CHECKING:
    from .run import Session

__all__ = ["Macros"]


class Macros:
    """会话的宏（session.macros）。sd=True 指 TF 卡上的宏（/stick/data/macro/），否则是设备存储区里的。"""

    def __init__(self, session: "Session"):
        self.session = session

    def list(self, all_kinds: bool = False) -> dict:
        """列宏（stick.webops.macro_ls）：{"ok","fs":[..],"sd":[..] 或 None（没卡）,"current","player","usb","kind","hidden"}。
        每项带 name、kind、mode、steps、expanded、rev、current。默认只列和设备 USB 模式同种的（hid → 键盘宏，
        xinput → 手柄宏），另一种有几个写在 hidden；all_kinds=True 两种都列。"""
        return webops.macro_ls(self.session.client, all_kinds=all_kinds)

    def get(self, name: str, sd: bool = False) -> dict:
        """取一个宏（stick.webops.macro_get）：{"ok","name","where","path","size","doc": 宏对象}；宏有错时多一个 errors。
        没有抛 not_found。"""
        return webops.macro_get(self.session.client, name, sd=sd)

    def check(self, doc) -> list[str]:
        """本机校验宏对象（stick.macro.check），不连设备。返回错误列表（中文，每条带位置与改法），空 = 合法。"""
        return hmacro.check(doc)

    def put(self, doc: dict, *, name: Optional[str] = None, sd: bool = False, force: bool = False) -> dict:
        """校验后上传（stick.webops.macro_put）。宏名取 name，省略取 doc["name"]。设备上已有同名的宏时 doc 要带它的
        rev（先 get 取回来改），不同抛 conflict；force=True 覆盖。上传的那份 rev 加 1。
        返回 {"ok","name","where","path","rev","size","replaced","steps","expanded"}；宏不合规抛 bad_macro（data["errors"]）。"""
        return webops.macro_put(self.session.client, doc=doc, sd=sd, name=name, force=force)

    def plan(self, doc: Optional[dict] = None, *, name: Optional[str] = None, sd: bool = False, trace: int = 20) -> dict:
        """试走（stick.webops.macro_plan）：播放器按真正播放的规则解析、展开，报会做什么，不按键、不改当前宏、
        不停正在跑的。给 doc（宏对象，不上传）或 name（设备上的宏，sd=True 取卡上的），二选一；trace 走前几步（0–200）。
        返回带 mode、objects、total（展开后一轮步数）、est_ms、trace；宏不合规抛 bad_macro。播放器没在跑会先启动它。"""
        return webops.macro_plan(self.session.client, name=name, sd=sd, doc=doc, trace=trace)

    def select(self, name: str, sd: bool = False) -> dict:
        """设为当前宏（stick.webops.macro_select）：之后人单击 BOOT 就运行它。和 USB 模式不同种的宏设不了（macro_error）。"""
        return webops.macro_select(self.session.client, name, sd=sd)

    def run(self, name: Optional[str] = None, *, sd: bool = False, rounds: Optional[int] = None) -> dict:
        """运行（stick.webops.macro_run）：不给 name 跑当前宏；给了就试运行那个宏（不改当前宏，跑一遍）。
        rounds（1–20）：跑几轮后停。会真的按键 / 发手柄输入；发出命令就返回，不等宏跑完（停用 stop）。"""
        return webops.macro_run(self.session.client, name, sd=sd, rounds=rounds)

    def stop(self) -> dict:
        """停下正在跑的宏（stick.webops.macro_stop）：{"ok","running": 播放器在不在跑,"was_running": 停之前有没有宏在跑,..}。"""
        return webops.macro_stop(self.session.client)

    def delete(self, name: str, sd: bool = False) -> dict:
        """删一个宏（stick.webops.macro_rm）。没有抛 not_found。"""
        return webops.macro_rm(self.session.client, name, sd=sd)
