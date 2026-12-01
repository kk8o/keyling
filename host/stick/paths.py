"""路径。在仓库里跑：仓库根目录（secrets/、out/）；从设备装的安装包（uvx --from http://设备/sdk/…whl）：
用户目录 ~/.esp-stick/（不然密钥会存进 uv 的缓存环境，清缓存就丢）。STICK_ROOT 可覆盖（测试用）。"""
import os
from pathlib import Path

_REPO = Path(__file__).resolve().parents[2]
IN_REPO = (_REPO / "firmware").is_dir() and (_REPO / "host").is_dir()
ROOT = Path(os.environ.get("STICK_ROOT") or (_REPO if IN_REPO else Path.home() / ".esp-stick"))


def devices_file() -> Path:
    return Path(os.environ.get("STICK_DEVICES") or ROOT / "secrets" / "devices.json")


def builds_dir() -> Path:
    return Path(os.environ.get("STICK_BUILDS") or ROOT / "out" / "builds")


def out_dir() -> Path:
    return ROOT / "out"


def rel(p) -> str:
    """尽量写成相对仓库根目录的路径（输出给人和 Agent 看）。"""
    p = Path(p)
    try:
        return p.resolve().relative_to(ROOT.resolve()).as_posix()
    except ValueError:
        return str(p)
