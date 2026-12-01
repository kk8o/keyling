"""RGB565 小端 → PNG（纯 Python）。"""
import struct
import zlib


def rgb565le_to_rgb(data: bytes, w: int, h: int) -> bytes:
    out = bytearray()
    for y in range(h):
        out.append(0)  # 滤波类型 0
        row = data[y * w * 2:(y + 1) * w * 2]
        for i in range(0, len(row), 2):
            v = row[i] | (row[i + 1] << 8)
            r = (v >> 11) & 0x1F
            g = (v >> 5) & 0x3F
            b = v & 0x1F
            out += bytes(((r * 527 + 23) >> 6, (g * 259 + 33) >> 6, (b * 527 + 23) >> 6))
    return bytes(out)


def encode(w: int, h: int, rgb565le: bytes) -> bytes:
    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rgb565le_to_rgb(rgb565le, w, h), 9))
            + chunk(b"IEND", b""))


def write(path, w: int, h: int, rgb565le: bytes) -> None:
    with open(path, "wb") as f:
        f.write(encode(w, h, rgb565le))
