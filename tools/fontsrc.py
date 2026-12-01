"""字库源字体 Noto Sans SC 可变字体（OFL）的位置：依次找环境变量 STICK_SRC_FONT、仓库 out/fonts/、
系统字体目录、当前用户字体目录（Windows 双击安装的字体在这里）。都没有就返回第一个系统位置，由调用方报错。"""
import os
from pathlib import Path

NAME = "NotoSansSC-VF.ttf"
ROOT = Path(__file__).resolve().parent.parent


def candidates() -> list[Path]:
    c = []
    if os.environ.get("STICK_SRC_FONT"):
        c.append(Path(os.environ["STICK_SRC_FONT"]))
    c.append(ROOT / "out" / "fonts" / NAME)
    c.append(Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / NAME)
    if os.environ.get("LOCALAPPDATA"):
        c.append(Path(os.environ["LOCALAPPDATA"]) / "Microsoft" / "Windows" / "Fonts" / NAME)
    return c


def find_src_font() -> Path:
    for p in candidates():
        if p.is_file():
            return p
    return Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / NAME


def missing_message() -> str:
    return "找不到源字体 " + NAME + "，找过：" + "、".join(str(p) for p in candidates()) + \
        "。放进 out/fonts/ 或设环境变量 STICK_SRC_FONT"
