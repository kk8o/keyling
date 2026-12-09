"""HID 时间线记录（docs/interfaces.md 第 8 节「时间线」）与键码表。纯数据与纯函数，ops、假设备与上层（软件层 SDK stick-sdk）共用。

一条记录 6 字节，小端：u16 dt、u8 op、u8 a、i8 b、i8 c。键码表照抄 components/stick_hid/hid_tables.c。
from_actions 把 JSON 动作（第 8 节「动作」）按设备的执行语义转成记录。
"""
from __future__ import annotations

import struct
from dataclasses import dataclass
from typing import Iterable, Optional

REC_SIZE = 6
REC_STRUCT = struct.Struct("<HBBbb")
MAX_RECORDS = 4096
DT_MAX = 5000
FRAME_MIN_MS = 4          # 时间线帧间隔下限（设备强制）
JSON_FRAME_MS = 8         # JSON 动作的帧间隔下限（from_actions 照这个排）
CONSUMER_MAX = 0x3FF

(OP_NOP, OP_KEY_DOWN, OP_KEY_UP, OP_MOVE, OP_BTN_DOWN, OP_BTN_UP, OP_WHEEL,
 OP_RELEASE_ALL, OP_CONSUMER, OP_ABS_X, OP_MOVETO,
 OP_PAD_DOWN, OP_PAD_UP, OP_PAD_TRIGGER, OP_PAD_STICK_X, OP_PAD_STICK, OP_PAD_SEG, OP_PAD_DATA) = range(18)
ABS_MAX = 0x7FFF   # 绝对指针坐标 0–32767（Windows 只映射到主显示器）
OP_NAMES = {OP_NOP: "nop", OP_KEY_DOWN: "key_down", OP_KEY_UP: "key_up", OP_MOVE: "move",
            OP_BTN_DOWN: "btn_down", OP_BTN_UP: "btn_up", OP_WHEEL: "wheel",
            OP_RELEASE_ALL: "release_all", OP_CONSUMER: "consumer", OP_ABS_X: "abs_x", OP_MOVETO: "moveto",
            OP_PAD_DOWN: "pad_down", OP_PAD_UP: "pad_up", OP_PAD_TRIGGER: "pad_trigger",
            OP_PAD_STICK_X: "pad_stick_x", OP_PAD_STICK: "pad_stick", OP_PAD_SEG: "pad_seg", OP_PAD_DATA: "pad_data"}
# 每条发几帧：RELEASE_ALL 发键盘、鼠标、Consumer 各 1 帧（USB 模式 xinput 里不发，这里按多的算）。
# 手柄记录都不发帧：只改设备上手柄引擎的状态，报告由引擎在电脑每次来取时求值后交出（docs/pad-actions.md 第 8 节）
FRAMES = {op: 3 if op == OP_RELEASE_ALL else 0 if op in (OP_NOP, OP_ABS_X) or op >= OP_PAD_DOWN else 1 for op in OP_NAMES}
FRAME_OPS = frozenset(op for op, n in FRAMES.items() if n)
# b 按 u8 读：修饰位 / Consumer、绝对坐标的高 8 位 / 扳机值 / 摇杆值的低 8 位
U8_B_OPS = frozenset({OP_KEY_DOWN, OP_CONSUMER, OP_ABS_X, OP_MOVETO, OP_PAD_TRIGGER, OP_PAD_STICK_X, OP_PAD_STICK,
                      OP_PAD_SEG, OP_PAD_DATA})
U8_C_OPS = frozenset({OP_PAD_SEG, OP_PAD_DATA})   # c 按 u8 读：PAD_SEG 的数据条数、PAD_DATA 的 8 位参数

# ---- 手柄（USB 模式 xinput，docs/interfaces.md 第 8 节「XInput 模式」） ----
# 手柄记录只在 xinput 里能用，键盘鼠标记录只在 hid 里能用；nop、release_all 两边都行（xinput 里 release_all = 手柄回中）
PAD_OPS = frozenset({OP_PAD_DOWN, OP_PAD_UP, OP_PAD_TRIGGER, OP_PAD_STICK_X, OP_PAD_STICK, OP_PAD_SEG, OP_PAD_DATA})
COMMON_OPS = frozenset({OP_NOP, OP_RELEASE_ALL})
# 键名 → XInput 按键字的位（与 components/stick_hid/hid_tables.c 的 PAD_NAMES 一致；11 不用）
PAD_BUTTONS = {"dpad_up": 0, "dpad_down": 1, "dpad_left": 2, "dpad_right": 3, "start": 4, "back": 5,
               "ls": 6, "rs": 7, "lb": 8, "rb": 9, "guide": 10, "a": 12, "b": 13, "x": 14, "y": 15}
PAD_BITS = frozenset(PAD_BUTTONS.values())
PAD_SIDES = {"left": 0, "right": 1}       # 扳机 lt / rt 与摇杆 left / right 都用 0 左 / 1 右
TRIGGER_MAX = 255
STICK_MIN, STICK_MAX = -32768, 32767       # 摇杆：向右、向上为正（XInput 约定）
USB_MODES = ("hid", "serial", "xinput")


@dataclass(frozen=True)
class Rec:
    dt: int          # 距上一项执行完的毫秒数，0–5000
    op: int
    a: int = 0       # 用途码 / 鼠标键位 / Consumer 低 8 位（0–255）
    b: int = 0       # 修饰位、Consumer 高 8 位（KEY_DOWN、CONSUMER，按 u8 存：0–255）/ dx / 竖向滚轮（±127）
    c: int = 0       # dy / 横向滚轮（±127）

    def to_dict(self) -> dict:
        return {"dt": self.dt, "op": OP_NAMES.get(self.op, self.op), "a": self.a, "b": self.b, "c": self.c}


def moveto(x: int, y: int, dt: int = 0) -> list[Rec]:
    """绝对指针移到设备坐标 (x, y)（0–32767）→ ABS_X + MOVETO 两条记录，发一帧。"""
    return [Rec(dt, OP_ABS_X, x & 0xFF, x >> 8), Rec(0, OP_MOVETO, y & 0xFF, y >> 8)]


def consumer(code: int, dt: int = 0) -> Rec:
    """Consumer 用途码（0 = 松开）→ CONSUMER 记录。"""
    return Rec(dt, OP_CONSUMER, code & 0xFF, code >> 8)


def _pad_bit(name: str) -> int:
    bit = PAD_BUTTONS.get(str(name).lower())
    if bit is None:
        raise ValueError(f"手柄键 {name!r} 认不出（可用 {' '.join(PAD_BUTTONS)}）")
    return bit


def _side(side) -> int:
    if side in (0, 1):
        return int(side)
    s = str(side).lower()
    s = {"lt": "left", "rt": "right", "l": "left", "r": "right"}.get(s, s)
    if s not in PAD_SIDES:
        raise ValueError(f"{side!r} 只能是 left / right（扳机也可写 lt / rt）")
    return PAD_SIDES[s]


def pad_down(button: str, dt: int = 0) -> Rec:
    """手柄键按住（xinput 模式）。button 见 PAD_BUTTONS。"""
    return Rec(dt, OP_PAD_DOWN, _pad_bit(button))


def pad_up(button: str, dt: int = 0) -> Rec:
    return Rec(dt, OP_PAD_UP, _pad_bit(button))


def pad_trigger(side, value: int, dt: int = 0) -> Rec:
    """扳机 lt / rt（left / right）压到 value（0 松开–255 压到底）。"""
    if not 0 <= value <= TRIGGER_MAX:
        raise ValueError(f"扳机值 {value} 超出 0–{TRIGGER_MAX}")
    return Rec(dt, OP_PAD_TRIGGER, _side(side), value)


def pad_stick(side, x: int, y: int, dt: int = 0) -> list[Rec]:
    """摇杆 left / right 推到 (x, y)（−32768–32767，向右、向上为正）→ PAD_STICK_X + PAD_STICK 两条，发一帧。"""
    for v in (x, y):
        if not STICK_MIN <= v <= STICK_MAX:
            raise ValueError(f"摇杆值 {v} 超出 {STICK_MIN}–{STICK_MAX}")
    s = _side(side)
    xu, yu = x & 0xFFFF, y & 0xFFFF
    hi = lambda u: (u >> 8) - 256 if u >> 8 > 127 else u >> 8   # 高 8 位按 i8 放进 c
    return [Rec(dt, OP_PAD_STICK_X, s, xu & 0xFF, hi(xu)), Rec(0, OP_PAD_STICK, s, yu & 0xFF, hi(yu))]


def stick_value(b: int, c: int) -> int:
    """PAD_STICK_X / PAD_STICK 的 b（u8 低 8 位）、c（i8 高 8 位）→ −32768–32767。"""
    v = (b & 0xFF) | ((c & 0xFF) << 8)
    return v - 0x10000 if v > 0x7FFF else v


def mode_error(recs: Iterable[Rec], usb_mode: str) -> Optional[str]:
    """时间线里有和 USB 模式不符的记录就返回原因（与设备 hid_timeline_op_fits 一致），否则 None。
    手柄记录只在 xinput；键盘鼠标记录只在 hid / serial；nop、release_all 都行。"""
    for i, r in enumerate(recs):
        if r.op in COMMON_OPS:
            continue
        if (r.op in PAD_OPS) != (usb_mode == "xinput"):
            if r.op in PAD_OPS:
                return f"第 {i + 1} 条记录：手柄记录只在 USB 模式 xinput 里能用（stick usb xinput，会重启）"
            return f"第 {i + 1} 条记录：USB 模式是 xinput：只有手柄，没有键盘鼠标（stick usb hid，会重启）"
    return None


# ---- 键码表（USB HID Usage Tables，键盘页 0x07） ----
KEYS: dict[str, int] = {
    **{chr(ord("A") + i): 0x04 + i for i in range(26)},
    **{str(i): 0x1E + i - 1 for i in range(1, 10)}, "0": 0x27,
    "ENTER": 0x28, "ESC": 0x29, "BACKSPACE": 0x2A, "TAB": 0x2B, "SPACE": 0x2C,
    "MINUS": 0x2D, "EQUAL": 0x2E, "LBRACKET": 0x2F, "RBRACKET": 0x30, "BACKSLASH": 0x31,
    "SEMICOLON": 0x33, "QUOTE": 0x34, "GRAVE": 0x35, "COMMA": 0x36, "PERIOD": 0x37,
    "SLASH": 0x38, "CAPSLOCK": 0x39,
    **{f"F{i}": 0x3A + i - 1 for i in range(1, 13)},
    "PRINTSCREEN": 0x46, "SCROLLLOCK": 0x47, "PAUSE": 0x48,
    "INSERT": 0x49, "HOME": 0x4A, "PGUP": 0x4B, "DELETE": 0x4C, "END": 0x4D, "PGDN": 0x4E,
    "RIGHT": 0x4F, "LEFT": 0x50, "DOWN": 0x51, "UP": 0x52,
    "NUMLOCK": 0x53, "MENU": 0x65,
    **{f"F{i}": 0x68 + i - 13 for i in range(13, 25)},
    "LCTRL": 0xE0, "LSHIFT": 0xE1, "LALT": 0xE2, "LGUI": 0xE3,
    "RCTRL": 0xE4, "RSHIFT": 0xE5, "RALT": 0xE6, "RGUI": 0xE7,
}
KEY_CODES = frozenset(KEYS.values())
# 标准 87 键（TKL：主键区、F1–F12、PrtSc / ScrLk / Pause、编辑区 6 键、方向键、8 个修饰键与菜单键，不含小键盘）。
# 主机与 SDK 的日常输入只用这些；F13–F24、NUMLOCK 留给自检与演练（前台程序不响应，零副作用）。
KEYS_87_NAMES = ([chr(ord("A") + i) for i in range(26)] + [str(i) for i in range(10)] + [f"F{i}" for i in range(1, 13)] +
                 ["ESC", "BACKSPACE", "TAB", "SPACE", "ENTER", "MINUS", "EQUAL", "LBRACKET", "RBRACKET", "BACKSLASH",
                  "SEMICOLON", "QUOTE", "GRAVE", "COMMA", "PERIOD", "SLASH", "CAPSLOCK", "PRINTSCREEN", "SCROLLLOCK",
                  "PAUSE", "INSERT", "HOME", "PGUP", "DELETE", "END", "PGDN", "RIGHT", "LEFT", "DOWN", "UP",
                  "LCTRL", "LSHIFT", "LALT", "LGUI", "RCTRL", "RSHIFT", "RALT", "RGUI", "MENU"])
assert len(KEYS_87_NAMES) == 87
KEYS_87 = frozenset(KEYS[n] for n in KEYS_87_NAMES)
KEYSETS = ("87", "full")
MOD_MIN, MOD_MAX = 0xE0, 0xE7
MODS = {"ctrl": 0x01, "shift": 0x02, "alt": 0x04, "gui": 0x08,
        "rctrl": 0x10, "rshift": 0x20, "ralt": 0x40, "rgui": 0x80}
BUTTONS = {"left": 0x01, "right": 0x02, "middle": 0x04, "back": 0x08, "forward": 0x10}
# 多媒体名 → Consumer 用途码（Consumer 页 0x0C）
MEDIA = {"volume_up": 0xE9, "volume_down": 0xEA, "mute": 0xE2, "play_pause": 0xCD,
         "next": 0xB5, "prev": 0xB6, "stop": 0xB7, "brightness_up": 0x6F, "brightness_down": 0x70}

# ASCII → (用途码, 要不要 Shift)，美式布局
_UNSHIFTED = "abcdefghijklmnopqrstuvwxyz1234567890"
ASCII: dict[str, tuple[int, bool]] = {"\n": (0x28, False), "\t": (0x2B, False), " ": (0x2C, False)}
for _i, _ch in enumerate("abcdefghijklmnopqrstuvwxyz"):
    ASCII[_ch] = (0x04 + _i, False)
    ASCII[_ch.upper()] = (0x04 + _i, True)
for _ch, _code in zip("1234567890", range(0x1E, 0x28)):
    ASCII[_ch] = (_code, False)
for _ch, _code in zip("!@#$%^&*()", range(0x1E, 0x28)):
    ASCII[_ch] = (_code, True)
for _plain, _shifted, _code in [("-", "_", 0x2D), ("=", "+", 0x2E), ("[", "{", 0x2F), ("]", "}", 0x30),
                                ("\\", "|", 0x31), (";", ":", 0x33), ("'", '"', 0x34), ("`", "~", 0x35),
                                (",", "<", 0x36), (".", ">", 0x37), ("/", "?", 0x38)]:
    ASCII[_plain] = (_code, False)
    ASCII[_shifted] = (_code, True)
# 反查：(用途码, shift) → 字符（模拟打字结果用）
CHAR_OF: dict[tuple[int, bool], str] = {v: k for k, v in ASCII.items()}


def ascii_key(ch: str) -> Optional[tuple[int, bool]]:
    """字符 → (用途码, 要不要 Shift)；打不出返回 None。"""
    return ASCII.get(ch)


# ---- 编解码 ----

def check(r: Rec) -> Optional[str]:
    """和设备的 hid_timeline_check 同一套规则：合法返回 None，否则返回原因。"""
    if not 0 <= r.dt <= DT_MAX:
        return f"dt {r.dt} 超出 0–{DT_MAX}"
    if r.op not in OP_NAMES:
        return f"op {r.op} 认不出"
    if not (0 <= r.a <= 255 and (0 <= r.c <= 255 if r.op in U8_C_OPS else -128 <= r.c <= 127)):
        return "字段超出范围"
    if r.op in U8_B_OPS:
        if not 0 <= r.b <= 255:
            return "修饰位超出 0–255" if r.op == OP_KEY_DOWN else "b 超出 0–255"
    elif not -127 <= r.b <= 127:
        return "字段超出范围"
    if r.op in (OP_NOP, OP_RELEASE_ALL):
        return None if r.a == r.b == r.c == 0 else f"{OP_NAMES[r.op]} 的 a b c 必须为 0"
    if r.op == OP_PAD_SEG:   # 成组关系与数据范围在 scan 里查
        return pad_seg_head_error(r.a, r.b, r.c)
    if r.op == OP_PAD_DATA:
        return None if r.dt == 0 else "pad_data 的 dt 必须为 0"
    if r.op in (OP_PAD_DOWN, OP_PAD_UP):
        if r.a not in PAD_BITS:
            return f"手柄键位 {r.a} 超出 0–15（11 不用）"
        return None if r.b == r.c == 0 else f"{OP_NAMES[r.op]} 的 b c 必须为 0"
    if r.op == OP_PAD_TRIGGER:
        if r.a > 1:
            return "扳机只有 0 左 / 1 右"
        return None if r.c == 0 else "pad_trigger 的 c 必须为 0"
    if r.op in (OP_PAD_STICK_X, OP_PAD_STICK):
        return None if r.a <= 1 else "摇杆只有 0 左 / 1 右"
    if r.op == OP_KEY_DOWN:
        if r.a not in KEY_CODES:
            return f"键码 0x{r.a:02X} 不在键名表里"
        return None if r.c == 0 else "key_down 的 c 必须为 0"
    if r.op == OP_KEY_UP:
        if r.a != 0 and r.a not in KEY_CODES:
            return f"键码 0x{r.a:02X} 不在键名表里"
        return None if r.b == r.c == 0 else "key_up 的 b c 必须为 0"
    if r.op in (OP_ABS_X, OP_MOVETO):
        v = r.a | r.b << 8
        if v > ABS_MAX:
            return f"绝对坐标 {v} 超出 0–{ABS_MAX}"
        return None if r.c == 0 else f"{OP_NAMES[r.op]} 的 c 必须为 0"
    if r.op == OP_CONSUMER:
        code = r.a | r.b << 8
        if code > CONSUMER_MAX:
            return f"Consumer 用途码 0x{code:X} 超出 0–0x{CONSUMER_MAX:X}"
        return None if r.c == 0 else "consumer 的 c 必须为 0"
    if r.op in (OP_MOVE, OP_WHEEL):
        if r.a != 0:
            return f"{OP_NAMES[r.op]} 的 a 必须为 0"
        return None if -127 <= r.c <= 127 else "位移超出 ±127"
    # BTN_DOWN / BTN_UP
    if not 1 <= r.a <= 0x1F:
        return f"鼠标键位 0x{r.a:02X} 超出 1–0x1F"
    return None if r.b == r.c == 0 else f"{OP_NAMES[r.op]} 的 b c 必须为 0"


_OP_OF = {n: op for op, n in OP_NAMES.items()}


def rec_from_dict(d, i: int = 0) -> Rec:
    """{"dt","op","a"?,"b"?,"c"?} → Rec（Rec.to_dict 的反向；op 写名字如 key_down，也认整数），按 check 校验。
    坏了抛 ValueError（「第 i+1 条记录：原因」）。"""
    where = f"第 {i + 1} 条记录"
    if not isinstance(d, dict):
        raise ValueError(f"{where}要是对象")
    extra = set(d) - {"dt", "op", "a", "b", "c"}
    if extra:
        raise ValueError(f"{where}没有字段 {sorted(extra)}")
    if "dt" not in d or "op" not in d:
        raise ValueError(f"{where}缺 dt 或 op")
    op = d["op"]
    if isinstance(op, str):
        if op.lower() not in _OP_OF:
            raise ValueError(f"{where}：op {op!r} 认不出（可用 {' '.join(_OP_OF)}）")
        op = _OP_OF[op.lower()]
    vals = [d["dt"], op, d.get("a", 0), d.get("b", 0), d.get("c", 0)]
    if not all(isinstance(v, int) and not isinstance(v, bool) for v in vals):
        raise ValueError(f"{where}：dt op a b c 要是整数")
    r = Rec(*vals)
    why = check(r)
    if why:
        raise ValueError(f"{where}：{why}")
    return r


# 87 键以外的键（F13–F24、NUMLOCK）被拒时给的说法与替代办法
KEYS87_HINT = ("不在标准 87 键里：F13–F24、NUMLOCK 默认只给自检与演练用。要用的话传 extended"
               "（命令行 --extended，MCP extended=true）；或换成不常用的 87 键如 PAUSE、SCROLLLOCK；"
               "或写成带 hid 权限的 Lua 应用、放上 TF 卡的时间线（设备播卡上的时间线不分 87 键）")


def keys87_error(recs: Iterable[Rec]) -> Optional[str]:
    """时间线里有标准 87 键以外的键（F13–F24、NUMLOCK）就返回原因，否则 None。只看 key_down / key_up 的用途码
    （key_up 0 = 全部松开，不算）。主机下发时间线默认按这个查，extended 才放开。"""
    for i, r in enumerate(recs):
        if r.op in (OP_KEY_DOWN, OP_KEY_UP) and r.a and r.a not in KEYS_87:
            name = next((n for n, c in KEYS.items() if c == r.a), f"0x{r.a:02X}")
            return f"第 {i + 1} 条记录：{name} {KEYS87_HINT}"
    return None


def encode(recs: Iterable[Rec]) -> bytes:
    recs = list(recs)
    out = bytearray()
    for i, r in enumerate(recs):
        why = check(r)
        if why:
            raise ValueError(f"第 {i + 1} 条记录：{why}")
        b = r.b - 256 if r.op in U8_B_OPS and r.b > 127 else r.b
        c = r.c - 256 if r.op in U8_C_OPS and r.c > 127 else r.c
        out += REC_STRUCT.pack(r.dt, r.op, r.a, b, c)
    bad = scan(recs) if any(r.op in (OP_PAD_SEG, OP_PAD_DATA) for r in recs) else None
    if bad:
        raise ValueError(f"第 {bad[0] + 1} 条记录：{bad[1]}")
    return bytes(out)


def decode(data: bytes) -> list[Rec]:
    if len(data) % REC_SIZE:
        raise ValueError(f"长度 {len(data)} 不是 {REC_SIZE} 的倍数")
    recs = []
    for dt, op, a, b, c in REC_STRUCT.iter_unpack(data):
        if op in U8_B_OPS and b < 0:
            b += 256
        if op in U8_C_OPS and c < 0:
            c += 256
        recs.append(Rec(dt, op, a, b, c))
    return recs


def schedule_ms(recs: Iterable[Rec]) -> list[int]:
    """每条执行完的规划时刻（毫秒，从第一条开始算）：dt 累加，帧之间不足下限的按下限补（与设备执行一致）；
    多帧的记录（RELEASE_ALL）帧间也守下限，执行完 = 最后一帧。"""
    t = 0
    last_frame = None
    out = []
    for r in recs:
        t += r.dt
        for _ in range(FRAMES.get(r.op, 1)):
            if last_frame is not None and t - last_frame < FRAME_MIN_MS:
                t = last_frame + FRAME_MIN_MS
            last_frame = t
        out.append(t)
    return out


def duration_ms(recs: Iterable[Rec]) -> int:
    """规划时长下限（schedule_ms 的最后一项）。"""
    s = schedule_ms(recs)
    return s[-1] if s else 0


# ---- 卡上的时间线文件（第 9 节「卡上的时间线与应用素材」） ----
PLAY_FILE_MAX = 16 * 1024 * 1024   # 文件上限 16 MB（2,796,202 条）
RELEASE_ALL_EXTRA_MS = 8           # RELEASE_ALL 三帧，帧间 4 ms，多占 8 ms


def play_duration_ms(recs: Iterable[Rec]) -> int:
    """卡上播放的预计时长，同固件 sd_play 的算法（POST /v1/hid/play_file 回的 duration_ms）：
    各条 dt 之和，发帧的条目 dt 不足 FRAME_MIN_MS（4）按 4 算，RELEASE_ALL 再加 8。
    与 schedule_ms 不同：不看相邻帧的实际间隔，是逐条估的值。"""
    t = 0
    for r in recs:
        t += max(r.dt, FRAME_MIN_MS) if r.op in FRAME_OPS else r.dt
        if r.op == OP_RELEASE_ALL:
            t += RELEASE_ALL_EXTRA_MS
    return t


def check_play_file(data: bytes) -> tuple[Optional[list[Rec]], Optional[str]]:
    """校验卡上的时间线文件：(记录, None) 或 (None, 原因)。原因同设备 400 bad_action 的 message：
    长度原因，或「第 N 条记录：原因」（每条同 check）。"""
    n = len(data)
    if n == 0:
        return None, "空文件"
    if n > PLAY_FILE_MAX:
        return None, f"文件 {n} 字节，超过 16 MB"
    if n % REC_SIZE:
        return None, f"长度 {n} 不是 {REC_SIZE} 的倍数"
    recs = decode(data)
    for i, r in enumerate(recs):
        why = check(r)
        if why:
            return None, f"第 {i + 1} 条记录：{why}"
    return recs, None


# ---- JSON 动作 → 记录 ----
ACTION_KINDS = ("tap", "down", "up", "text", "move", "click", "press", "release", "wheel", "hwheel", "media", "wait")
TEXT_MAX = 256
# 打不出的字符（中文等）的出路：报错与工具说明共用
TEXT_HINT = ("中文等非 ASCII 字符键盘设备直接打不出：改写成英文或拼音；或由电脑上的程序先把文字放进剪贴板，"
             "再发 ctrl+v 粘贴（宏要之后由人按 BOOT 跑时，剪贴板内容得另外准备）")
MOVE_MAX = 2000
WHEEL_MAX = 127
# 下面几个是设备 /v1/hid 的限值（components/stick_hid：HID_JSON_MAX、HID_WAIT_MAX、HID_TAG_MAX），
# from_actions 本身不查（wait 超过 DT_MAX 拆多条）；web/spec/openapi.json 由 stick.apispec 从这里生成
ACTIONS_MAX = 512          # 一次 POST /v1/hid 最多几个动作
WAIT_MAX = 5000            # JSON 动作 wait 的上限（毫秒）
TAG_MAX = 32               # 批次标签最长字节数
TAG_PATTERN = r"^[A-Za-z0-9_.:-]{1,32}$"


def _as_int(v) -> Optional[int]:
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v
    if isinstance(v, float) and v.is_integer():
        return int(v)
    return None


def _clamp127(v: int) -> int:
    return max(-127, min(127, v))


def _action(a) -> tuple[str, object, int]:
    """校验一个动作，返回 (写法, 参数, 修饰位)；不对抛 ValueError（不含序号）。参数已换成用途码 / 键位等。"""
    if not isinstance(a, dict):
        raise ValueError("不是对象")
    fields = [k for k in a if k != "mods"]
    if len(fields) != 1:
        raise ValueError(f"要有且只有一种写法（{' '.join(ACTION_KINDS)}）")
    k = fields[0]
    if k not in ACTION_KINDS:
        raise ValueError(f"认不出的动作 {k!r}")
    if "mods" in a and k not in ("tap", "down"):
        raise ValueError(f"多余字段 mods（{k} 不收 mods）")
    v = a[k]
    mods = 0
    for m in a.get("mods", []) if isinstance(a.get("mods", []), list) else [None]:
        if not isinstance(m, str) or m.lower() not in MODS:
            raise ValueError(f"mods 只认 {' '.join(MODS)}：{a.get('mods')!r}")
        mods |= MODS[m.lower()]
    if k in ("tap", "down", "up"):
        if k == "up" and isinstance(v, str) and v.lower() == "all":
            return k, 0, 0
        if not isinstance(v, str) or v.upper() not in KEYS:
            raise ValueError(f"{k} 的键名认不出：{v!r}")
        return k, KEYS[v.upper()], mods
    if k == "text":
        if not isinstance(v, str) or not 1 <= len(v) <= TEXT_MAX:
            raise ValueError(f"text 要是 1–{TEXT_MAX} 个字符的字符串")
        bad = [ch for ch in v if ch not in ASCII]
        if bad:
            raise ValueError(f"text 只认 ASCII 可打印字符与 \\n \\t：{bad[0]!r}。{TEXT_HINT}")
        return k, v, 0
    if k == "move":
        xy = [_as_int(x) for x in v] if isinstance(v, list) and len(v) == 2 else [None]
        if any(x is None or abs(x) > MOVE_MAX for x in xy):
            raise ValueError(f"move 要是 [dx, dy]，各在 ±{MOVE_MAX} 以内的整数")
        return k, xy, 0
    if k in ("click", "press", "release"):
        if not isinstance(v, str) or v.lower() not in BUTTONS:
            raise ValueError(f"{k} 只认 {' '.join(BUTTONS)}：{v!r}")
        return k, BUTTONS[v.lower()], 0
    if k in ("wheel", "hwheel"):
        n = _as_int(v)
        if n is None or abs(n) > WHEEL_MAX:
            raise ValueError(f"{k} 要是 ±{WHEEL_MAX} 以内的整数")
        return k, n, 0
    if k == "media":
        if not isinstance(v, str) or v.lower() not in MEDIA:
            raise ValueError(f"media 认不出：{v!r}（{' '.join(MEDIA)}）")
        return k, MEDIA[v.lower()], 0
    n = _as_int(v)   # wait
    if n is None or n < 0:
        raise ValueError("wait 要是不小于 0 的整数毫秒")
    return k, n, 0


def from_actions(actions, keyset: str = "87") -> list[Rec]:
    """JSON 动作列表 → 时间线记录，照设备执行 JSON 动作的语义：帧间隔 JSON_FRAME_MS（8 ms），第一帧 dt 0；
    tap = KEY_DOWN（带修饰位）再 KEY_UP；text 逐字符同 tap（要 Shift 的修饰位 0x02）；move 按 ±127 拆帧；
    click = BTN_DOWN 再 BTN_UP；media = CONSUMER 码再 CONSUMER 0；wait = NOP（超过 5000 拆多条）；up all = KEY_UP 0。
    keyset="87"（默认，同主机与 SDK 的日常输入）只认标准 87 键（KEYS_87），F13–F24、NUMLOCK 报错；
    keyset="full" 放开全键表（自检、演练与假设备用）。
    写法不对抛 ValueError（「第 N 个动作：原因」）。"""
    if keyset not in KEYSETS:
        raise ValueError(f"keyset 只认 {'、'.join(KEYSETS)}")
    if not isinstance(actions, list):
        raise ValueError("动作要是列表")
    out: list[Rec] = []
    since: Optional[int] = None   # 距上一帧已过的毫秒（NOP 累加）；None = 还没发过帧

    def frame(op: int, a: int = 0, b: int = 0, c: int = 0) -> None:
        nonlocal since
        dt = 0 if since is None else max(0, JSON_FRAME_MS - since)
        out.append(Rec(dt, op, a, b, c))
        since = 0

    def pause(ms: int) -> None:
        nonlocal since
        while ms > 0:
            n = min(ms, DT_MAX)
            out.append(Rec(n, OP_NOP))
            ms -= n
            if since is not None:
                since += n

    for i, a in enumerate(actions):
        try:
            k, v, mods = _action(a)
        except ValueError as e:
            raise ValueError(f"第 {i + 1} 个动作：{e}") from None
        if keyset == "87" and k in ("tap", "down", "up") and v and v not in KEYS_87:
            raise ValueError(f"第 {i + 1} 个动作：{a[k]} {KEYS87_HINT}")
        if k == "tap":
            frame(OP_KEY_DOWN, v, mods)
            frame(OP_KEY_UP, v)
        elif k == "down":
            frame(OP_KEY_DOWN, v, mods)
        elif k == "up":
            frame(OP_KEY_UP, v)
        elif k == "text":
            for ch in v:
                code, shift = ASCII[ch]
                frame(OP_KEY_DOWN, code, MODS["shift"] if shift else 0)
                frame(OP_KEY_UP, code)
        elif k == "move":
            dx, dy = v
            while dx or dy:
                sx, sy = _clamp127(dx), _clamp127(dy)
                frame(OP_MOVE, 0, sx, sy)
                dx, dy = dx - sx, dy - sy
        elif k == "click":
            frame(OP_BTN_DOWN, v)
            frame(OP_BTN_UP, v)
        elif k == "press":
            frame(OP_BTN_DOWN, v)
        elif k == "release":
            frame(OP_BTN_UP, v)
        elif k == "wheel":
            frame(OP_WHEEL, 0, v, 0)
        elif k == "hwheel":
            frame(OP_WHEEL, 0, 0, v)
        elif k == "media":
            frame(OP_CONSUMER, v & 0xFF, v >> 8)
            frame(OP_CONSUMER)
        else:
            pause(v)
    return out


# ---- 手柄片段（时间线 PAD_SEG + PAD_DATA，docs/pad-actions.md 第 8.2 节） ----
# 通道：0–15 按钮位、16 lt、17 rt、18 left、19 right
PAD_CH_LT, PAD_CH_RT, PAD_CH_LEFT, PAD_CH_RIGHT, PAD_CH_N = 16, 17, 18, 19, 20
PAD_CHANNELS = {**PAD_BUTTONS, "lt": PAD_CH_LT, "rt": PAD_CH_RT, "left": PAD_CH_LEFT, "right": PAD_CH_RIGHT}
PAD_CH_NAMES = {v: k for k, v in PAD_CHANNELS.items()}
CURVE_HOLD, CURVE_RAMP, CURVE_OSC = 0, 1, 2
CURVE_NAMES = {CURVE_HOLD: "hold", CURVE_RAMP: "ramp", CURVE_OSC: "osc"}
SEG_SMOOTH, SEG_DEADZONE = 1, 2          # PAD_SEG 的标志（b = 曲线 + 16 × 标志）
PAD_DATA_MAX = 8
DUR_UNTIL = 0xFFFF                        # osc 的时长：一直做到被接管
PAD_DEADZONE = (7849, 8689)               # XInput 建议的死区：左、右摇杆


def _is_button(ch: int) -> bool:
    return ch < 16


def _is_stick(ch: int) -> bool:
    return ch >= PAD_CH_LEFT


def pad_seg_head_error(ch: int, cf: int, n: int) -> Optional[str]:
    """PAD_SEG 的 a（通道）、b（曲线 + 16 × 标志）、c（数据条数）对不对；同固件 pad_seg_check_head。"""
    curve, flags = cf & 0x0F, cf >> 4
    if ch >= PAD_CH_N or ch == 11:
        return "pad_seg 的通道认不出（0–15 按钮位、16 lt、17 rt、18 left、19 right）"
    if curve > CURVE_OSC:
        return "pad_seg 的曲线认不出（0 hold、1 ramp、2 osc）"
    if flags & ~(SEG_SMOOTH | SEG_DEADZONE):
        return "pad_seg 的标志认不出"
    if flags & SEG_SMOOTH and curve != CURVE_RAMP:
        return "慢起慢停只用于 ramp"
    if flags & SEG_DEADZONE and not _is_stick(ch):
        return "死区映射只用于摇杆"
    if curve == CURVE_RAMP and _is_button(ch):
        return "按钮不能 ramp"
    want = ((2 if _is_stick(ch) else 1) if curve == CURVE_HOLD else 3 if curve == CURVE_RAMP
            else 2 if _is_button(ch) else 8 if _is_stick(ch) else 5)
    return None if n == want else "pad_seg 后面的 pad_data 条数不对"


def pad_seg_error(ch: int, cf: int, p: list, q: list) -> Optional[str]:
    """一个片段（头 + 数据 P / Q）对不对；同固件 pad_seg_check。"""
    bad = pad_seg_head_error(ch, cf, len(p))
    if bad:
        return bad
    curve = cf & 0x0F
    trig = not _is_button(ch) and not _is_stick(ch)
    if curve == CURVE_HOLD:
        if _is_button(ch) and p[0] > 1:
            return "按钮的值只有 0 / 1"
        if trig and p[0] > 255:
            return "扳机的值超出 0–255"
        return None
    if curve == CURVE_RAMP:
        if trig and (p[0] > 255 or p[1] != 0):
            return "扳机的目标超出 0–255"
        return None if p[2] >= 1 else "ramp 的时长要 1–65535 毫秒"
    if p[0] < 2:
        return "osc 的周期要 2–65535 毫秒"
    if p[1] < 1:
        return "osc 的时长要 1–65534 毫秒，或 65535（一直做到被接管）"
    if trig and (p[2] > 255 or p[3] > 255):
        return "扳机的中心 / 幅度超出 0–255"
    if _is_stick(ch) and (p[3] > 32767 or p[6] > 32767):
        return "摇杆的幅度超出 0–32767"
    return None


def scan(recs: list) -> Optional[tuple[int, str]]:
    """整批校验（含 PAD_SEG + PAD_DATA 的成组关系与参数范围），同固件 hid_timeline_scan：
    合法返回 None，否则 (出问题那条的下标, 原因)。"""
    i, n = 0, len(recs)
    while i < n:
        r = recs[i]
        why = check(r)
        if not why and r.op == OP_PAD_DATA:
            why = "pad_data 前面要有 pad_seg"
        if why:
            return i, why
        if r.op == OP_PAD_SEG:
            cnt = r.c
            if cnt > n - 1 - i:
                return i, "pad_seg 后面的 pad_data 不够（一组不能拆在两批）"
            p, q = [], []
            for k in range(cnt):
                d = recs[i + 1 + k]
                why = check(d)
                if not why and d.op != OP_PAD_DATA:
                    why = "pad_seg 后面的 pad_data 条数不对"
                if why:
                    return i + 1 + k, why
                p.append(d.a | d.b << 8)
                q.append(d.c)
            why = pad_seg_error(r.a, r.b, p, q)
            if why:
                return i, why
            i += cnt
        i += 1
    return None


def pad_seg(ch, curve: int, data: list, flags: int = 0, dt: int = 0) -> list[Rec]:
    """一个片段 → PAD_SEG + 几条 PAD_DATA。ch 写通道名（"a" "lt" "left"…）或号；data 是 [(P, Q), …]，
    P 16 位（负数按补码）、Q 8 位（负数按补码）。"""
    chn = PAD_CHANNELS.get(ch.lower()) if isinstance(ch, str) else ch
    if chn is None or isinstance(chn, bool) or not isinstance(chn, int):
        raise ValueError(f"没有通道 {ch!r}，可选：{', '.join(PAD_CHANNELS)}")
    recs = [Rec(dt, OP_PAD_SEG, chn, curve + 16 * flags, len(data))]
    for p, q in data:
        p &= 0xFFFF
        recs.append(Rec(0, OP_PAD_DATA, p & 0xFF, p >> 8, q & 0xFF))
    bad = scan(recs)
    if bad:
        raise ValueError(bad[1])
    return recs


def pad_ramp(ch, target, ms: int, smooth: bool = False, deadzone: bool = False, dt: int = 0) -> list[Rec]:
    """过渡：从当前值用 ms 毫秒到 target（摇杆写 (x, y) 原始值，扳机写 0–255）。"""
    x, y = target if isinstance(target, (tuple, list)) else (target, 0)
    flags = (SEG_SMOOTH if smooth else 0) | (SEG_DEADZONE if deadzone else 0)
    return pad_seg(ch, CURVE_RAMP, [(x, 0), (y, 0), (ms, 0)], flags, dt)


def pad_osc_button(ch, period_ms: int, ms: int, duty: int = 0, dt: int = 0) -> list[Rec]:
    """连发：周期 period_ms，一个周期里按下占 duty / 256（0 = 一半），共 ms 毫秒（DUR_UNTIL = 一直）。"""
    return pad_seg(ch, CURVE_OSC, [(period_ms, duty), (ms, 0)], 0, dt)


def pad_osc_stick(ch, period_ms: int, ms: int, x=(0, 0, 0, 0), y=(0, 0, 0, 0), fade=(255, 255),
                  deadzone: bool = False, dt: int = 0) -> list[Rec]:
    """摇杆振荡：x、y 各为 (中心, 幅度, 倍频, 相位〔1/65536 周〕)，原始值；fade 幅度渐变起止 0–255。"""
    return pad_seg(ch, CURVE_OSC, [(period_ms, 0), (ms, 0), (x[0], x[2]), (x[1], 255 - fade[0]), (x[3], 255 - fade[1]),
                                   (y[0], y[2]), (y[1], 0), (y[3], 0)], SEG_DEADZONE if deadzone else 0, dt)


# ---- 引擎的参考实现（同固件 components/stick_hid/hid_pad.c，逐点相同；假设备、对照样例、预览用） ----

def _fdiv(n: int, d: int) -> int:
    return n // d            # Python 的 // 本来就向下取整


def _rnd(n: int, d: int) -> int:
    return (2 * n + d) // (2 * d)


def _clamp(v: int, lo: int, hi: int) -> int:
    return lo if v < lo else hi if v > hi else v


def _s16(v: int) -> int:
    v &= 0xFFFF
    return v - 0x10000 if v > 0x7FFF else v


def _s8(v: int) -> int:
    v &= 0xFF
    return v - 0x100 if v > 0x7F else v


def sin16(idx: int) -> int:
    """idx：1/65536 周；返回 Q15。查四分之一波表（tools/gen_pad_tables.py 生成，设备同一张）。"""
    from .pad_sin import SIN_Q

    i = (idx & 0xFFFF) >> 4
    j, quad = i & 1023, i >> 10
    return (SIN_Q[j], SIN_Q[1024 - j], -SIN_Q[j], -SIN_Q[1024 - j])[quad]


class PadEngine:
    """19 条通道各一个当前片段，按时刻（微秒）求值。接口与固件一一对应；全整数。"""

    def __init__(self) -> None:
        self.reset()
        self.sent_buttons = 0

    def reset(self) -> None:
        self.seg = [None] * PAD_CH_N            # None = 保持；否则 dict
        self.flags = [0] * PAD_CH_N
        self.src = [0] * PAD_CH_N
        self.val = [[0, 0] for _ in range(PAD_CH_N)]
        self.toggles = [0] * 16

    def _set_button(self, bit: int, v: int) -> None:
        if self.val[bit][0] != v:
            self.val[bit][0] = v
            if self.toggles[bit] < 2:
                self.toggles[bit] += 1

    def _set(self, ch: int, k: int, v: int) -> None:
        if _is_button(ch):
            self._set_button(ch, 1 if v else 0)
        elif _is_stick(ch):
            self.val[ch][k] = _clamp(v, STICK_MIN, STICK_MAX)
        else:
            self.val[ch][0] = _clamp(v, 0, 255)

    def _eval_ch(self, ch: int, t: int) -> None:
        s = self.seg[ch]
        if s is None:
            return
        e = max(0, t - s["t0"])
        ncomp = 2 if _is_stick(ch) else 1
        if s["curve"] == CURVE_RAMP:
            d = s["dur_ms"] * 1000
            if e >= d:
                for k in range(ncomp):
                    self._set(ch, k, s["to"][k])
                self.seg[ch] = None
                return
            sq = _fdiv(e * 32768, d)
            if self.flags[ch] & SEG_SMOOTH:
                sq = _fdiv(_fdiv(sq * sq, 32768) * (98304 - 2 * sq), 32768)
            for k in range(ncomp):
                self._set(ch, k, s["from"][k] + _rnd((s["to"][k] - s["from"][k]) * sq, 32768))
            return
        until = s["dur_ms"] == DUR_UNTIL
        d, period = s["dur_ms"] * 1000, s["period_ms"] * 1000
        done = not until and e >= d
        if done:
            e = d
        em = e % period
        if _is_button(ch):
            self._set_button(ch, 1 if (not done and em * 256 < s["duty"] * period) else 0)
        else:
            if until:
                g = _fdiv(s["fade0"] * 4096, 255)
            else:
                ems = _fdiv(e, 1000)
                g = _fdiv((s["fade0"] * (s["dur_ms"] - ems) + s["fade1"] * ems) * 4096, 255 * s["dur_ms"])
            for k in range(ncomp):
                turn = _fdiv(s["f"][k] * em * 65536, period)
                idx = (turn + s["ph"][k]) % 65536
                self._set(ch, k, s["c"][k] + _rnd(s["a"][k] * sin16(idx) * g, 32767 * 4096))
        if done:
            self.seg[ch] = None

    def eval(self, t_us: int) -> None:
        for ch in range(PAD_CH_N):
            self._eval_ch(ch, t_us)

    def apply_seg(self, ch: int, cf: int, p: list, q: list, t_us: int, src: int = 0) -> None:
        """新片段在 t 生效（调用前先 eval(t)）。"""
        curve = cf & 0x0F
        self.seg[ch], self.flags[ch], self.src[ch] = None, cf >> 4, src
        stick = _is_stick(ch)
        if curve == CURVE_HOLD:
            if stick:
                self.val[ch] = [_s16(p[0]), _s16(p[1])]
            else:
                self._set(ch, 0, p[0])
            return
        if curve == CURVE_RAMP:
            self.seg[ch] = {"curve": curve, "t0": t_us, "dur_ms": p[2], "from": list(self.val[ch]),
                            "to": [_s16(p[0]) if stick else p[0], _s16(p[1]) if stick else 0]}
            return
        s = {"curve": curve, "t0": t_us, "period_ms": p[0], "duty": q[0] or 128, "dur_ms": p[1],
             "c": [0, 0], "a": [0, 0], "f": [0, 0], "ph": [0, 0], "fade0": 255, "fade1": 255}
        if not _is_button(ch):
            s["c"][0] = _s16(p[2]) if stick else p[2]
            s["f"][0], s["a"][0], s["fade0"], s["ph"][0], s["fade1"] = _s8(q[2]), p[3], 255 - q[3], p[4], 255 - q[4]
            if stick:
                s["c"][1], s["f"][1], s["a"][1], s["ph"][1] = _s16(p[5]), _s8(q[5]), p[6], p[7]
        self.seg[ch] = s
        self._eval_ch(ch, t_us)          # 一下跳到起点

    def _take(self, ch: int, src: int) -> None:
        self.seg[ch], self.flags[ch], self.src[ch] = None, 0, src

    def button(self, bit: int, on: bool, src: int = 0) -> None:
        self._take(bit, src)
        self._set_button(bit, 1 if on else 0)

    def trigger(self, side: int, v: int, src: int = 0) -> None:
        ch = PAD_CH_RT if side else PAD_CH_LT
        self._take(ch, src)
        self.val[ch][0] = v

    def stick(self, side: int, x: Optional[int], y: int, src: int = 0) -> None:
        ch = PAD_CH_RIGHT if side else PAD_CH_LEFT
        self._take(ch, src)
        if x is not None:
            self.val[ch][0] = x
        self.val[ch][1] = y

    def active(self) -> bool:
        return any(s is not None for s in self.seg)

    def freeze(self, src: int = 0) -> None:
        for ch in range(PAD_CH_N):
            if self.seg[ch] is not None and self.src[ch] == src:
                self.seg[ch] = None
                if _is_button(ch):
                    self._set_button(ch, 0)

    def report(self) -> dict:
        """按当前值出一份报告（映射死区；补上两份报告之间的按下又松开）。"""
        buttons = 0
        for b in range(16):
            v = 1 if self.val[b][0] else 0
            if self.toggles[b] >= 2 and v == (self.sent_buttons >> b) & 1:
                v = 1 - v
            buttons |= v << b
        out = {"buttons": buttons, "lt": self.val[PAD_CH_LT][0], "rt": self.val[PAD_CH_RT][0]}
        for side, (kx, ky) in enumerate((("lx", "ly"), ("rx", "ry"))):
            ch = PAD_CH_LEFT + side
            x, y = self.val[ch]
            if self.flags[ch] & SEG_DEADZONE and (x or y):
                import math

                m = math.isqrt(x * x + y * y)
                mm = min(32767, PAD_DEADZONE[side] + _fdiv(m * (32767 - PAD_DEADZONE[side]), 32767))
                x = _clamp(_rnd(x * mm, m), STICK_MIN, STICK_MAX)
                y = _clamp(_rnd(y * mm, m), STICK_MIN, STICK_MAX)
            out[kx], out[ky] = x, y
        return out

    def sent(self, rep: dict) -> None:
        self.sent_buttons = rep["buttons"]
        for b in range(16):
            self.toggles[b] = 0 if (rep["buttons"] >> b) & 1 == (1 if self.val[b][0] else 0) else 1

    def segs(self, t_us: int) -> list[dict]:
        out = []
        for ch in range(PAD_CH_N):
            s = self.seg[ch]
            if s is None:
                continue
            until = s["curve"] == CURVE_OSC and s["dur_ms"] == DUR_UNTIL
            left = None if until else max(0, (s["t0"] + s["dur_ms"] * 1000 - t_us) // 1000)
            out.append({"ch": PAD_CH_NAMES[ch], "curve": CURVE_NAMES[s["curve"]], "left_ms": left})
        return out


class PadSim:
    """照设备的做法执行手柄时间线：记录按理想时刻（微秒）生效，同一时刻的一串全部生效后才求值。
    假设备与对照样例用：feed 交一批记录，state(t) 给出 t 时刻电脑会看到的手柄状态。"""

    def __init__(self) -> None:
        self.eng = PadEngine()
        self.pending: list[tuple[int, list]] = []   # (时刻, [Rec 或一组])，按时刻排
        self.t_last = 0                             # 上一条的理想时刻
        self._x: dict[int, int] = {}

    def feed(self, recs: list, now_us: int, src: int = 0) -> None:
        """一批记录入队：第一条的理想时刻 = 上一条的理想时刻 + dt，落后现在就从现在算。"""
        self.advance(now_us)
        t = self.t_last if self.pending else max(self.t_last, now_us)
        i = 0
        while i < len(recs):
            r = recs[i]
            t += r.dt * 1000
            group = [r]
            if r.op == OP_PAD_SEG:
                group += recs[i + 1:i + 1 + r.c]
                i += r.c
            self.pending.append((t, group, src))
            i += 1
        self.t_last = t

    def _apply(self, group: list, t: int, src: int) -> None:
        r, e = group[0], self.eng
        e.eval(t)
        if r.op in (OP_PAD_DOWN, OP_PAD_UP):
            e.button(r.a, r.op == OP_PAD_DOWN, src)
        elif r.op == OP_PAD_TRIGGER:
            e.trigger(r.a, r.b, src)
        elif r.op == OP_PAD_STICK_X:
            self._x[r.a] = stick_value(r.b, r.c)
        elif r.op == OP_PAD_STICK:
            e.stick(r.a, self._x.pop(r.a, None), stick_value(r.b, r.c), src)
        elif r.op == OP_PAD_SEG:
            e.apply_seg(r.a, r.b, [d.a | d.b << 8 for d in group[1:]], [d.c for d in group[1:]], t, src)
        elif r.op == OP_RELEASE_ALL:
            self.reset_state()

    def reset_state(self) -> None:
        self.eng.reset()
        self._x = {}

    def advance(self, t_us: int) -> None:
        """把到点的记录都生效（不出报告）。"""
        while self.pending and self.pending[0][0] <= t_us:
            t, group, src = self.pending.pop(0)
            self._apply(group, t, src)

    def state(self, t_us: int) -> dict:
        """t 时刻电脑读到的状态（生效到点的记录、求值、出一份报告）。"""
        self.advance(t_us)
        self.eng.eval(t_us)
        rep = self.eng.report()
        self.eng.sent(rep)
        return rep

    def clear(self) -> None:
        """急停 / 上锁 / 租约到期：清掉排着的，全部回中。"""
        self.pending = []
        self.reset_state()

    def replace(self, now_us: int, keep: bool = False, src: int = 0) -> None:
        """替换：扔掉排着的；不 keep 就把正在变化的片段停在当前值。下一批从现在算。"""
        self.advance(now_us)
        self.pending = [x for x in self.pending if x[2] != src]
        self.eng.eval(now_us)
        if not keep:
            self.eng.freeze(src)
        self.t_last = now_us

    def busy(self, t_us: int) -> bool:
        self.advance(t_us)
        self.eng.eval(t_us)
        return bool(self.pending) or self.eng.active()


# ---- 手柄动作（JSON，docs/pad-actions.md 第 3、4 节；第一步只做顺序的基本动作，同时 / 不等做完等在第二步） ----
# 设备不收 JSON：动作在主机（与设备上的宏播放器）这里展开成时间线的手柄记录。每个动作一个对象：
#   {"btn":"a","dur":"4f"} 按一下；{"btn_down":"a"} / {"btn_up":"a"} 按住 / 松开；{"mash":"a","hz":15,"dur":2000} 连发
#   {"trigger":"rt","value":0–1,"dur":0} 扳机；{"stick":"left","dir":"up_right","r":0.7,"dur":"5f","ease":"smooth"} 推住
#   （或 "x","y" −1–1）；{"circle":"right","from":"right","turns":1,"cw":true,"dur":4000,"r":0.6} 转圈
#   {"neutral":true} 回中；{"wait":500} 等待。时长：数字是毫秒，"Nf" 是帧（fps 30 / 60 / 120，省略 60）；
#   连发、转圈的 dur 可写 "until"（一直做到被接管或停下，只能是最后一步）。
PAD_ACTION_KEYS = ("btn", "btn_down", "btn_up", "mash", "trigger", "stick", "circle", "neutral", "wait")
PAD_FPS = (30, 60, 120)
PAD_DUR_MAX_MS = 65534                    # 一个片段的时长上限（毫秒）
PAD_WAIT_MAX_MS = 600000
PAD_DEFAULT_TAP = "4f"                    # 按一下不写 dur 时按住多久
PAD_MASH_HZ = 15
PAD_DIRS = {"right": 0, "up_right": 45, "up": 90, "up_left": 135, "left": 180, "down_left": 225, "down": 270,
            "down_right": 315}
_DIAG = 0.7071067811865476
_DIR_XY = {"right": (1, 0), "up_right": (_DIAG, _DIAG), "up": (0, 1), "up_left": (-_DIAG, _DIAG), "left": (-1, 0),
           "down_left": (-_DIAG, -_DIAG), "down": (0, -1), "down_right": (_DIAG, -_DIAG)}
TRIGGER_SIDES = {"lt": 0, "rt": 1}
BEATS_PER_MS = 3                          # 上层计时单位「拍」= 1/3 毫秒：60 帧的一帧正好 50 拍


def _num(v, lo: float, hi: float, name: str) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not lo <= v <= hi:
        raise ValueError(f"{name} 要是 {lo:g}–{hi:g} 的数")
    return float(v)


def stick_raw(v: float) -> int:
    """−1.0–1.0 → XInput 摇杆值（1.0 → 32767，−1.0 → −32768），五入。"""
    import math

    return int(math.floor(v * 32767 + 0.5)) if v >= 0 else int(math.floor(v * 32768 + 0.5))


def dur_beats(v, fps: int = 60, name: str = "dur") -> int:
    """时长 → 拍：数字是毫秒，"Nf" 是帧（可带小数）。"""
    import math

    if isinstance(v, str):
        s = v.strip().lower()
        if not s.endswith("f"):
            raise ValueError(f'{name} 写毫秒数，或 "2f" 这样的帧数：{v!r}')
        try:
            frames = float(s[:-1])
        except ValueError:
            raise ValueError(f'{name} 写毫秒数，或 "2f" 这样的帧数：{v!r}') from None
        if not 0 <= frames <= 36000:
            raise ValueError(f"{name} 的帧数超出 0–36000")
        return int(math.floor(frames * (1000 * BEATS_PER_MS // fps) + 0.5))
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v < 0:
        raise ValueError(f'{name} 写毫秒数，或 "2f" 这样的帧数：{v!r}')
    return int(math.floor(v * BEATS_PER_MS + 0.5))


def beats_ms(t: int) -> int:
    """拍 → 毫秒，五入（整数运算）。"""
    return (2 * t + 3) // 6


def _btn(name) -> int:
    if not isinstance(name, str) or name.lower() not in PAD_BUTTONS:
        raise ValueError(f"没有手柄键 {name!r}，可选：{', '.join(PAD_BUTTONS)}")
    return PAD_BUTTONS[name.lower()]


def _xy(a: dict) -> tuple[float, float]:
    has_dir, has_xy = "dir" in a, "x" in a or "y" in a
    if has_dir == has_xy:
        raise ValueError('方向写 "dir"（加力度 "r"），或者写 "x"、"y"，二选一')
    if has_dir:
        d = a["dir"]
        if not isinstance(d, str) or d.lower() not in _DIR_XY:
            raise ValueError(f"没有方向 {d!r}，可选：{', '.join(_DIR_XY)}")
        r = _num(a.get("r", 1), 0, 1, "r")
        ux, uy = _DIR_XY[d.lower()]
        return ux * r, uy * r
    if "r" in a:
        raise ValueError('"r" 只和 "dir" 一起用')
    return _num(a.get("x"), -1, 1, "x"), _num(a.get("y"), -1, 1, "y")


def _pad_steps(actions, fps: int, deadzone: bool) -> tuple[list, int, bool]:
    """动作 → [(开始时刻〔拍〕, [Rec…]）…]、总时长（拍）、是否以「一直做下去」结束。"""
    if not isinstance(actions, list):
        raise ValueError("动作要是列表")
    if len(actions) > ACTIONS_MAX:
        raise ValueError(f"一次最多 {ACTIONS_MAX} 个动作")
    out: list[tuple[int, list]] = []
    t, until = 0, False

    def dur(a: dict, default, lo_ms: int = 0, allow_until: bool = False) -> int:
        v = a.get("dur", default)
        if allow_until and v == "until":
            return -1
        b = dur_beats(v, fps)
        ms = beats_ms(b)
        if not lo_ms <= ms <= PAD_DUR_MAX_MS:
            raise ValueError(f"dur 要在 {lo_ms}–{PAD_DUR_MAX_MS} 毫秒之间，现在是 {ms}")
        return b

    for i, a in enumerate(actions):
        try:
            if until:
                raise ValueError('前一个动作是 "until"（一直做下去），它只能是最后一步')
            if not isinstance(a, dict):
                raise ValueError("要是对象")
            kinds = [k for k in PAD_ACTION_KEYS if k in a]
            if len(kinds) != 1:
                raise ValueError(f"要有且只有一种写法：{' / '.join(PAD_ACTION_KEYS)}")
            k, v = kinds[0], a[kinds[0]]
            allowed = {"btn": {"dur"}, "mash": {"hz", "dur"}, "trigger": {"value", "dur", "ease"},
                       "stick": {"dir", "r", "x", "y", "dur", "ease"},
                       "circle": {"from", "turns", "cw", "dur", "r", "period"}}.get(k, set())
            extra = set(a) - allowed - {k}
            if extra:
                raise ValueError(f"{k} 没有字段 {sorted(extra)}")
            smooth = False
            if "ease" in a:
                if a["ease"] not in ("linear", "smooth"):
                    raise ValueError('ease 只认 "linear" / "smooth"')
                smooth = a["ease"] == "smooth"
            if k == "btn":
                bit, d = _btn(v), dur(a, PAD_DEFAULT_TAP)
                out.append((t, [Rec(0, OP_PAD_DOWN, bit)]))
                out.append((t + d, [Rec(0, OP_PAD_UP, bit)]))
                t += d
            elif k in ("btn_down", "btn_up"):
                out.append((t, [Rec(0, OP_PAD_DOWN if k == "btn_down" else OP_PAD_UP, _btn(v))]))
            elif k == "mash":
                bit = _btn(v)
                hz = _num(a.get("hz", PAD_MASH_HZ), 1, fps / 2, "hz")
                d = dur(a, None, 1, allow_until=True) if "dur" in a else None
                if d is None:
                    raise ValueError('mash 要写 "dur"（多久），或 "until"')
                period = int(1000 / hz + 0.5)
                out.append((t, pad_osc_button(bit, period, DUR_UNTIL if d < 0 else beats_ms(d))))
                if d < 0:
                    until = True
                else:
                    t += d
            elif k == "trigger":
                if v not in TRIGGER_SIDES:
                    raise ValueError(f"没有扳机 {v!r}，可选：lt、rt")
                val = int(_num(a.get("value"), 0, 1, "value") * TRIGGER_MAX + 0.5)
                d = dur(a, 0)
                if beats_ms(d) == 0:
                    out.append((t, [Rec(0, OP_PAD_TRIGGER, TRIGGER_SIDES[v], val)]))
                else:
                    out.append((t, pad_ramp(v, val, beats_ms(d), smooth)))
                t += d
            elif k == "stick":
                if v not in PAD_SIDES:
                    raise ValueError(f"没有摇杆 {v!r}，可选：left、right")
                x, y = _xy(a)
                rx, ry = stick_raw(x), stick_raw(y)
                d = dur(a, 0)
                if beats_ms(d) > 0:
                    out.append((t, pad_ramp(v, (rx, ry), beats_ms(d), smooth, deadzone)))
                elif deadzone:
                    out.append((t, pad_seg(v, CURVE_HOLD, [(rx, 0), (ry, 0)], SEG_DEADZONE)))
                else:
                    out.append((t, pad_stick(v, rx, ry)))
                t += d
            elif k == "circle":
                if v not in PAD_SIDES:
                    raise ValueError(f"没有摇杆 {v!r}，可选：left、right")
                frm = a.get("from", "right")
                if isinstance(frm, str):
                    if frm.lower() not in PAD_DIRS:
                        raise ValueError(f"没有方向 {frm!r}，可选：{', '.join(PAD_DIRS)}")
                    deg = float(PAD_DIRS[frm.lower()])
                else:
                    deg = _num(frm, -360, 360, "from")
                turns = _num(a.get("turns", 1), 0.125, 20, "turns")
                cw = a.get("cw", True)
                if not isinstance(cw, bool):
                    raise ValueError("cw 要是 true / false")
                amp = stick_raw(_num(a.get("r", 1), 0, 1, "r"))
                if "dur" not in a:
                    raise ValueError('circle 要写 "dur"（共多久），或 "until"')
                d = dur(a, None, 1, allow_until=True)
                if d < 0:          # 一直转：没有「共几圈」，改写一圈多久
                    if "turns" in a or "period" not in a:
                        raise ValueError('dur 是 "until" 时写 "period"（一圈多久），不写 turns')
                    ms, period = DUR_UNTIL, beats_ms(dur_beats(a["period"], fps, "period"))
                else:
                    if "period" in a:
                        raise ValueError('"period" 只和 dur "until" 一起用；有具体时长时写 turns')
                    ms = beats_ms(d)
                    period = int(ms / turns + 0.5)
                if not 2 <= period <= 65535:
                    raise ValueError(f"转一圈要 2–65535 毫秒，现在是 {period}（调 dur、turns 或 period）")
                import math

                ph = int(math.floor((deg % 360) / 360 * 65536 + 0.5)) & 0xFFFF
                f = -1 if cw else 1
                out.append((t, pad_osc_stick(v, period, ms, x=(0, amp, f, (ph + 16384) & 0xFFFF), y=(0, amp, f, ph),
                                             deadzone=deadzone)))
                if d < 0:
                    until = True
                else:
                    t += d
            elif k == "neutral":
                if v is not True:
                    raise ValueError("neutral 只能是 true")
                out.append((t, [Rec(0, OP_RELEASE_ALL)]))
            else:
                b = dur_beats(v, fps, "wait")
                if beats_ms(b) > PAD_WAIT_MAX_MS:
                    raise ValueError(f"wait 最长 {PAD_WAIT_MAX_MS} 毫秒")
                t += b
        except ValueError as e:
            raise ValueError(f"第 {i + 1} 个动作：{e}") from None
    return out, t, until


def _pad_opts(fps, deadzone) -> tuple[int, bool]:
    if fps not in PAD_FPS:
        raise ValueError(f"fps 只认 {' / '.join(map(str, PAD_FPS))}")
    if deadzone not in ("none", "xinput"):
        raise ValueError('deadzone 只认 "none" / "xinput"')
    return fps, deadzone == "xinput"


def pad_action_error(a, fps: int = 60) -> Optional[str]:
    """一个手柄动作写得对返回 None，否则返回原因。"""
    try:
        _pad_steps([a], fps, False)
        return None
    except ValueError as e:
        return str(e).split("：", 1)[-1]


def from_pad_actions(actions, fps: int = 60, deadzone: str = "none") -> list[Rec]:
    """手柄动作列表 → 时间线记录（只在 USB 模式 xinput 能执行）。每个动作在前一个结束时开始；开始时刻从开头按
    「拍」累加后五入到毫秒（不累积误差），同一毫秒的记录 dt 为 0（设备把它们放进同一份报告）。
    写法不对抛 ValueError（「第 N 个动作：原因」）。"""
    fps, dz = _pad_opts(fps, deadzone)
    steps, total, _until = _pad_steps(actions, fps, dz)
    steps = sorted(enumerate(steps), key=lambda x: (beats_ms(x[1][0]), x[0]))   # 同一毫秒的按文档先后
    out: list[Rec] = []
    last = 0
    for _i, (t, recs) in steps:
        gap = beats_ms(t) - last
        last = beats_ms(t)
        while gap > DT_MAX:
            out.append(Rec(DT_MAX, OP_NOP))
            gap -= DT_MAX
        first = recs[0]
        out.append(Rec(gap, first.op, first.a, first.b, first.c))
        out.extend(recs[1:])
    tail = beats_ms(total) - last          # 末尾的等待：补 NOP，让「执行完」落在动作结束的时刻
    while tail > 0:
        n = min(tail, DT_MAX)
        out.append(Rec(n, OP_NOP))
        tail -= n
    return out


def pad_plan(actions, fps: int = 60, deadzone: str = "none") -> dict:
    """不发：算时长与记录数。{"ms": 总时长, "until": 是否以一直做下去结束, "records": 几条}"""
    fps, dz = _pad_opts(fps, deadzone)
    _steps, total, until = _pad_steps(actions, fps, dz)
    return {"ms": beats_ms(total), "until": until, "records": len(from_pad_actions(actions, fps, deadzone))}
