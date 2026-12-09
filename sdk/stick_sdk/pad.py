"""手柄（设备 USB 模式 xinput：整个设备只当一个 XInput 手柄，与 Xbox 360 手柄兼容，这时没有键盘鼠标）。

session.pad 是硬件层 stick.pad 的薄封装：动作的写法、展开、「一直做下去」时给租约续期都在硬件层
（docs/pad-actions.md 第 3–6 节，动作表见 docs/web.md 第 7 节「手柄宏」），这里只加会话该管的事：

- 解锁走会话的共用租约（同 Session.run：按需解锁、只延长不缩短），会话收尾时回中、上锁；
- 设备不在手柄模式时给出说清怎么切换的错误；
- 几个只拼一个动作的便捷方法（press / hold / release / stick / trigger / neutral）。

成功返回 dict（含 ok），出错抛 stick.client.StickError（同硬件层），不像 Session.run 那样返回 ok:false。

    with connect() as dev:
        dev.usb("xinput")                                  # 设备重启；已经是手柄模式就什么都不做
        dev.pad.press("a")
        dev.pad.send([{"stick": "left", "dir": "up", "dur": 300}, {"wait": 500}, {"neutral": True}])
"""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Optional

from stick import pad as hpad
from stick.client import StickError

if TYPE_CHECKING:
    from .run import Session

__all__ = ["Pad"]

log = logging.getLogger(__name__)

ARM_MARGIN_S = 30     # 解锁时长 = 这批动作的时长 + 这么多秒：按住、推住能保持到设备自己的 30 秒空闲规则为止

NEED_XINPUT_MSG = ('设备现在的 USB 模式是 {usb}，不是手柄模式 xinput，手柄动作发不出去。先切过去：session.usb("xinput")'
                   '（设备会重启；之后电脑认到的是一个 XInput 手柄，键盘鼠标的计划不能用，切回用 session.usb("hid")）。'
                   "命令行是 stick usb xinput，MCP 是 stick-mcp 的 stick_usb mode=xinput")


def need_xinput(usb) -> StickError:
    """设备不在手柄模式时的错误（wrong_usb_mode，data 带当前的 usb）。"""
    return StickError("wrong_usb_mode", NEED_XINPUT_MSG.format(usb=usb or "hid"), data={"usb": usb})


class Pad:
    """会话的手柄（session.pad）。动作是硬件层的手柄动作：一个对象一个动作，键名说做什么、值说对谁做，如
    {"btn": "a"}、{"stick": "left", "dir": "up", "dur": 300}、{"circle": "right", "turns": 1, "dur": 2000}。"""

    def __init__(self, session: "Session"):
        self.session = session

    # ---- 发送 ----
    def send(self, actions, *, replace=None, fps: int = 60, deadzone: str = "none", hold_max: float = hpad.HOLD_MAX_S,
             dry_run: bool = False) -> dict:
        """发一串手柄动作并等做完（stick.pad.send）。一个做完做下一个；推住、按住会保持到别的动作接管、回中或上锁，
        但约 30 秒没有新的 send 设备会自己回中（设备的安全规则）；要保持更久，让这一串以 {"wait": "until"} 结束。

        replace：True 替换设备上正在做的（排着的扔掉，正在变化的停在当前值，这一批从现在开始，不回中）；
                 "keep" 只扔排着的，正在变化的接着做；省略 = 排在后面。
        fps：帧数（"4f"）按每秒几帧换算，30 / 60 / 120。deadzone："xinput" 按 XInput 死区映射摇杆值，"none" 原样发。
        以 "until" 结束的动作（一直做下去）不等它，后台替它给租约续期，最长 hold_max 秒（1–600）：这么久没有新的 send
        就上锁回中；期间每次 send 重新计时。dry_run 只算不发、不连设备：返回 ms、until、records、steps。
        返回 {"ok","actions","ms","until",..}；写错抛 bad_action，设备不在手柄模式抛 wrong_usb_mode：都是一个都不发、不解锁。"""
        s = self.session
        plan = hpad.send(s._client, actions, fps=fps, deadzone=deadzone, hold_max=hold_max, dry_run=True)
        if dry_run:
            return plan
        c = s.client
        if s._share is None or not s._share.acquired:      # 会话还没借用租约：先看模式，不对就不解锁
            usb = c.hid().get("usb")
            if usb != "xinput":
                raise need_xinput(usb)
        st0 = s._ensure_armed(plan["ms"], ARM_MARGIN_S)
        if st0.get("usb") != "xinput":                     # 借用期间模式被别人换了
            raise need_xinput(st0.get("usb"))
        try:
            r = hpad.send(c, actions, replace=replace, fps=fps, deadzone=deadzone, hold_max=hold_max)
        except StickError:
            raise
        except BaseException:                       # Ctrl+C、程序错误：回中上锁再抛
            self._quiet_stop()
            raise
        if r.get("until"):
            s._touch(float(r.get("hold_s") or hold_max))
        return r

    def press(self, button: str, dur="4f") -> dict:
        """按一下手柄键：按下、按住 dur（毫秒数，或 "4f" 这样的帧数）、松开。= send([{"btn": button, "dur": dur}])"""
        return self.send([{"btn": button, "dur": dur}])

    def hold(self, button: str) -> dict:
        """按住手柄键不放（到 release、neutral 或上锁为止）。= send([{"btn_down": button}])"""
        return self.send([{"btn_down": button}])

    def release(self, button: str) -> dict:
        """松开手柄键。= send([{"btn_up": button}])"""
        return self.send([{"btn_up": button}])

    def stick(self, side: str, *, dir: Optional[str] = None, r: float = 1.0, x: Optional[float] = None,
              y: Optional[float] = None, dur=0, ease: Optional[str] = None) -> dict:
        """推摇杆并保持。side：left / right。方向写 dir（up down left right 与四个斜向 up_left…）加力度 r（0–1），
        或写 x、y（各 −1–1，向右、向上为正；只给一个时另一个是 0）；都不给 = 回中。
        dur 不为 0 时用这么久滑过去（毫秒或帧），ease："linear" / "smooth"。"""
        a: dict = {"stick": side}
        if dir is not None:
            a.update(dir=dir, r=r)
        if x is not None or y is not None or dir is None:
            a.update(x=x or 0, y=y or 0)
        if dur:
            a["dur"] = dur
        if ease is not None:
            a["ease"] = ease
        return self.send([a])

    def trigger(self, side: str, value: float, dur=0) -> dict:
        """压扳机并保持。side：lt / rt；value 0–1（0 是松开）；dur 不为 0 时用这么久压过去。"""
        a: dict = {"trigger": side, "value": value}
        if dur:
            a["dur"] = dur
        return self.send([a])

    def neutral(self) -> dict:
        """全部回中：松开全部手柄键、扳机归零、两个摇杆回中（不上锁）。= send([{"neutral": True}])"""
        return self.send([{"neutral": True}])

    # ---- 状态与收尾 ----
    def state(self) -> dict:
        """电脑现在读到的手柄（stick.pad.state）：{"ok","mounted","armed","buttons":[键名],"lt","rt"（0–255）,
        "lx","ly","rx","ry"（−32768–32767）,"segs":[正在变化的片段 {"ch","curve","left_ms"}],"rumble","led",..}。
        只读，不解锁。设备不在手柄模式抛 wrong_usb_mode。"""
        c = self.session.client
        try:
            return hpad.state(c)
        except StickError as e:
            if e.code != "wrong_usb_mode":
                raise
            raise need_xinput((e.data.get("hid") or {}).get("usb")) from None

    def stop(self) -> dict:
        """停下手柄：不再替「一直做下去」的动作给租约续期，归还会话的共用租约——没有别的程序在用就上锁
        （清掉排着的、手柄回中、上锁；正常收尾，不是急停，不暂停设备上的宏播放器），返回 {"ok","locked": true,..}；
        还有别的程序在用就只把手柄回中、不上锁，返回 {"ok","locked": false,"others":[持有者名]}。
        之后再 send 会重新解锁。要急停用 session.stop()。"""
        s = self.session
        c = s.client
        hpad.release(c)
        lk = s._give_back()
        if lk.get("locked") is False:
            try:
                hpad.play(c, hpad.build("neutral", []), replace=True)
            except StickError as e:
                if e.code != "wrong_usb_mode":   # 不在手柄模式：没有手柄可回中
                    lk = {**lk, "neutral_error": e.code}
            return lk
        return {**lk, "ok": True, "locked": True}

    def _quiet_stop(self) -> None:
        try:
            self.stop()
        except Exception as e:
            log.warning("手柄回中上锁失败（忽略）：%s", e)
