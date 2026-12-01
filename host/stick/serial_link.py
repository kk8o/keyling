"""USB 串口 / JTAG 行命令（docs/interfaces.md 第 6 节）。回复以 OK 或 ERR 开头，其余行是日志，忽略。"""
from __future__ import annotations

import json
import time
from typing import Optional

from .client import StickError

ESPRESSIF_VID = 0x303A


def find_port() -> str:
    try:
        from serial.tools import list_ports
    except ImportError as e:
        raise StickError("no_serial", "缺 pyserial") from e
    ports = [p.device for p in list_ports.comports() if p.vid == ESPRESSIF_VID]
    if not ports:
        raise StickError("no_port", "没找到乐鑫 USB 串口（VID 303A）：设备插好了吗？HID 内核下这个口不存在，先进恢复固件")
    return ports[0]


class SerialLink:
    def __init__(self, port: Optional[str] = None, baud: int = 115200):
        import serial

        self.port = port or find_port()
        s = serial.Serial()
        s.port = self.port
        s.baudrate = baud
        s.timeout = 0.1
        s.dtr = False  # 不动 DTR/RTS，避免复位或进下载模式
        s.rts = False
        try:
            s.open()
        except serial.SerialException as e:
            raise StickError("port_busy", f"{self.port} 打不开：{e}") from e
        self.s = s
        self._buf = b""

    def close(self) -> None:
        self.s.close()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()

    def _lines(self, deadline: float):
        while time.time() < deadline:
            chunk = self.s.read(4096)
            if chunk:
                self._buf += chunk
            while b"\n" in self._buf:
                line, self._buf = self._buf.split(b"\n", 1)
                yield line.rstrip(b"\r").decode("utf-8", "replace")

    def command(self, line: str, timeout: float = 3.0) -> str:
        """发一条命令，返回 OK 后面的文字；ERR 抛 StickError。"""
        self.s.reset_input_buffer()
        self._buf = b""
        self.s.write((line.strip() + "\n").encode("utf-8"))
        self.s.flush()
        for text in self._lines(time.time() + timeout):
            t = text.strip()
            if t == "OK" or t.startswith("OK "):
                return t[3:].strip()
            if t.startswith("ERR"):
                raise StickError("serial_err", t[3:].strip() or "设备回 ERR")
        raise StickError("serial_timeout", f"{timeout:.0f} 秒内没收到对 {line.split()[0]} 的回复")

    def info(self) -> dict:
        txt = self.command("info")
        try:
            return json.loads(txt)
        except ValueError as e:
            raise StickError("bad_response", f"info 回复不是 JSON：{txt[:80]}") from e
