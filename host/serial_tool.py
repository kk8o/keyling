"""M0 串口工具：限时抓日志、发命令、串口截屏。

用法：
  python serial_tool.py log  [--port COM3] [--seconds 8] [--reset]
  python serial_tool.py cmd  "rot 1" [--seconds 3]
  python serial_tool.py snap out.png [--seconds 15]

依赖 pyserial：uv run --with pyserial python serial_tool.py ...
"""
import argparse
import base64
import struct
import sys
import time
import zlib

import serial


def open_port(port: str, reset: bool) -> serial.Serial:
    s = serial.Serial()
    s.port = port
    s.baudrate = 115200
    s.timeout = 0.1
    # 打开时不动 DTR/RTS，避免把芯片复位或拉进下载模式
    s.dtr = False
    s.rts = False
    s.open()
    if reset:
        s.rts = True
        s.dtr = s.dtr  # Windows 上要再写一次 DTR，RTS 才会生效
        time.sleep(0.2)
        s.rts = False
        s.dtr = s.dtr
    return s


def read_lines(s: serial.Serial, seconds: float):
    end = time.time() + seconds
    buf = b""
    while time.time() < end:
        chunk = s.read(4096)
        if not chunk:
            continue
        buf += chunk
        while b"\n" in buf:
            line, buf = buf.split(b"\n", 1)
            yield line.rstrip(b"\r").decode("utf-8", "replace")
    if buf:
        yield buf.decode("utf-8", "replace")


def write_png(path: str, w: int, h: int, rgb565: bytes) -> None:
    rows = bytearray()
    for y in range(h):
        rows.append(0)
        for x in range(w):
            v = rgb565[(y * w + x) * 2] | (rgb565[(y * w + x) * 2 + 1] << 8)
            r = (v >> 11) & 0x1F
            g = (v >> 5) & 0x3F
            b = v & 0x1F
            rows += bytes(((r * 527 + 23) >> 6, (g * 259 + 33) >> 6, (b * 527 + 23) >> 6))

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    png = b"\x89PNG\r\n\x1a\n"
    png += chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
    png += chunk(b"IDAT", zlib.compress(bytes(rows), 9))
    png += chunk(b"IEND", b"")
    with open(path, "wb") as f:
        f.write(png)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("action", choices=["log", "cmd", "snap"])
    ap.add_argument("arg", nargs="?")
    ap.add_argument("--port", default="COM3")
    ap.add_argument("--seconds", type=float, default=8)
    ap.add_argument("--reset", action="store_true")
    a = ap.parse_args()

    s = open_port(a.port, a.reset)
    try:
        if a.action == "log":
            for line in read_lines(s, a.seconds):
                print(line, flush=True)
            return 0

        if a.action == "cmd":
            s.write((a.arg or "").encode() + b"\n")
            for line in read_lines(s, a.seconds):
                print(line, flush=True)
            return 0

        # snap
        out = a.arg or "snap.png"
        s.reset_input_buffer()
        s.write(b"snap\n")
        w = h = 0
        data = []
        inside = False
        for line in read_lines(s, a.seconds):
            if line.startswith("SNAP-BEGIN"):
                _, w, h = line.split()[:3]
                w, h, inside = int(w), int(h), True
            elif line.startswith("SNAP-END"):
                break
            elif inside:
                data.append(line.strip())
            elif line:
                print(line, flush=True)
        if not w:
            print("没收到截屏数据", file=sys.stderr)
            return 1
        raw = base64.b64decode("".join(data))
        if len(raw) != w * h * 2:
            print(f"数据长度不对：{len(raw)} != {w * h * 2}", file=sys.stderr)
            return 1
        write_png(out, w, h, raw)
        print(f"已存 {out}（{w}×{h}）")
        return 0
    finally:
        s.close()


if __name__ == "__main__":
    sys.exit(main())
