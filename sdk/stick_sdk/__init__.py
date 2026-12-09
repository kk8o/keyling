"""键灵软件层 SDK（stick-sdk）：硬件层（host 包 stick）之上的意图层。设计见 docs/sdk.md，Python 接口参考见 docs/api.md。

- connect / Session / run_plan：会话与执行；Plan / Robot / Human：计划编排器与风格，同一个计划也能写成 JSON 交给 MCP 的 run_plan
- Screen / Window / WindowQuery / Frame / Rect / Display：显示器、窗口、区域与坐标系（screen）
- Session.pad（Pad）：手柄，设备 USB 模式 xinput 时用（pad）；Session.macros（Macros）：设备上的宏（macros）；Session.usb 看与切换 USB 模式
- compile_plan / Caps / Compiled / Segment：编译（compile；compile_plan 只编译不执行）；GainModel：副屏相对闭环指向的增益（pointing，存档见 gainstore）
- Sim：离线测试替身（sim，首次访问时才导入）；viz：计划可视化；humanize：拟人模型（纯函数，同一种子同一结果）
- mcp_server：给 Agent 的 MCP 工具（screen、run_plan、单步工具、stop）

硬件层只负责按时间线准时执行；本包不改固件、不碰设备协议。
"""
from .compile import Caps, Compiled, Segment, compile_plan
from .macros import Macros
from .pad import Pad
from .plan import Human, Plan, Robot
from .pointing import GainModel
from .run import PlanFailed, Session, connect, device_local, run_plan
from .screen import Display, Frame, Rect, Screen, Window, WindowQuery

__all__ = ["connect", "run_plan", "device_local", "PlanFailed", "Session", "Pad", "Macros", "Plan", "Robot", "Human",
           "Screen", "Window", "WindowQuery", "Frame", "Rect", "Display",
           "compile_plan", "Caps", "Compiled", "Segment", "GainModel", "Sim"]


def __getattr__(name: str):
    if name == "Sim":                 # 惰性：sim 会拉起硬件层的假设备
        from .sim import Sim
        return Sim
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
