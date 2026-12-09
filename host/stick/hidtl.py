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
 OP_PAD_DOWN, OP_PAD_UP, OP_PAD_TRIGGER, OP_PAD_STICK_X, OP_PAD_STICK) = range(16)
ABS_MAX = 0x7FFF   # 绝对指针坐标 0–32767（Windows 只映射到主显示器）
OP_NAMES = {OP_NOP: "nop", OP_KEY_DOWN: "key_down", OP_KEY_UP: "key_up", OP_MOVE: "move",
            OP_BTN_DOWN: "btn_down", OP_BTN_UP: "btn_up", OP_WHEEL: "wheel",
            OP_RELEASE_ALL: "release_all", OP_CONSUMER: "consumer", OP_ABS_X: "abs_x", OP_MOVETO: "moveto",
            OP_PAD_DOWN: "pad_down", OP_PAD_UP: "pad_up", OP_PAD_TRIGGER: "pad_trigger",
            OP_PAD_STICK_X: "pad_stick_x", OP_PAD_STICK: "pad_stick"}
# 每条发几帧：RELEASE_ALL 发键盘、鼠标、Consumer 各 1 帧（USB 模式 xinput 里只发 1 帧手柄回中，这里按多的算）
FRAMES = {op: 0 if op in (OP_NOP, OP_ABS_X, OP_PAD_STICK_X) else 3 if op == OP_RELEASE_ALL else 1 for op in OP_NAMES}
FRAME_OPS = frozenset(op for op, n in FRAMES.items() if n)
# b 按 u8 读：修饰位 / Consumer、绝对坐标的高 8 位 / 扳机值 / 摇杆值的低 8 位
U8_B_OPS = frozenset({OP_KEY_DOWN, OP_CONSUMER, OP_ABS_X, OP_MOVETO, OP_PAD_TRIGGER, OP_PAD_STICK_X, OP_PAD_STICK})

# ---- 手柄（USB 模式 xinput，docs/interfaces.md 第 8 节「XInput 模式」） ----
# 手柄记录只在 xinput 里能用，键盘鼠标记录只在 hid 里能用；nop、release_all 两边都行（xinput 里 release_all = 手柄回中）
PAD_OPS = frozenset({OP_PAD_DOWN, OP_PAD_UP, OP_PAD_TRIGGER, OP_PAD_STICK_X, OP_PAD_STICK})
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
    if not (0 <= r.a <= 255 and -128 <= r.c <= 127):
        return "字段超出范围"
    if r.op in U8_B_OPS:
        if not 0 <= r.b <= 255:
            return "修饰位超出 0–255" if r.op == OP_KEY_DOWN else "b 超出 0–255"
    elif not -127 <= r.b <= 127:
        return "字段超出范围"
    if r.op in (OP_NOP, OP_RELEASE_ALL):
        return None if r.a == r.b == r.c == 0 else f"{OP_NAMES[r.op]} 的 a b c 必须为 0"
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
    out = bytearray()
    for i, r in enumerate(recs):
        why = check(r)
        if why:
            raise ValueError(f"第 {i + 1} 条记录：{why}")
        b = r.b - 256 if r.op in U8_B_OPS and r.b > 127 else r.b
        out += REC_STRUCT.pack(r.dt, r.op, r.a, b, r.c)
    return bytes(out)


def decode(data: bytes) -> list[Rec]:
    if len(data) % REC_SIZE:
        raise ValueError(f"长度 {len(data)} 不是 {REC_SIZE} 的倍数")
    recs = []
    for dt, op, a, b, c in REC_STRUCT.iter_unpack(data):
        if op in U8_B_OPS and b < 0:
            b += 256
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


# ---- 手柄动作（JSON，USB 模式 xinput；12-09 站长定） ----
# 设备接口不加 JSON 写法（POST /v1/hid 已冻结），手柄动作在主机（与设备上的宏播放器）这里转成时间线 pad_* 记录。
# 每个动作一个对象，只认一种写法：
#   {"btn":"a"}（可带 "ms" 按住多久，默认 PAD_TAP_MS）按一下；{"btn_down":"a"} / {"btn_up":"a"} 按住 / 松开
#   {"trigger":"lt","value":0.0–1.0} 扳机压到某个值（0 松开）
#   {"stick":"left","x":-1.0–1.0,"y":-1.0–1.0}（可带 "ms"：在这段时间里从当前位置平滑推过去）向右、向上为正
#   {"neutral":true} 全部回中（release_all）；{"wait":毫秒} 停顿
PAD_ACTION_KEYS = ("btn", "btn_down", "btn_up", "trigger", "stick", "neutral", "wait")
PAD_TAP_MS = 60            # btn 不写 ms 时按住多久
PAD_HOLD_MAX = 5000        # btn / stick 的 ms 上限
PAD_GLIDE_STEP_MS = 8      # stick 带 ms 时每隔几毫秒推一步
TRIGGER_SIDES = {"lt": 0, "rt": 1}


def _unit(v, lo: float, name: str) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not lo <= v <= 1:
        raise ValueError(f"{name} 要是 {lo:g}–1 的数")
    return float(v)


def stick_raw(v: float) -> int:
    """−1.0–1.0 → XInput 摇杆值（1.0 → 32767，−1.0 → −32768）。"""
    return int(round(v * 32767)) if v >= 0 else int(round(v * 32768))


def _pad_action(a) -> tuple[str, dict]:
    """一个手柄动作 → (写法, 参数)；写错抛 ValueError（原因不带序号）。"""
    if not isinstance(a, dict):
        raise ValueError("要是对象")
    kinds = [k for k in PAD_ACTION_KEYS if k in a]
    if len(kinds) != 1:
        raise ValueError(f"只写一种：{' / '.join(PAD_ACTION_KEYS)}" if not kinds else f"同时写了 {'、'.join(kinds)}")
    k = kinds[0]
    allowed = {"btn": {"btn", "ms"}, "btn_down": {"btn_down"}, "btn_up": {"btn_up"}, "trigger": {"trigger", "value"},
               "stick": {"stick", "x", "y", "ms"}, "neutral": {"neutral"}, "wait": {"wait"}}[k]
    extra = set(a) - allowed
    if extra:
        raise ValueError(f"{k} 不认 {'、'.join(sorted(extra))}")
    ms = a.get("ms")
    if ms is not None and (isinstance(ms, bool) or not isinstance(ms, int) or not 0 <= ms <= PAD_HOLD_MAX):
        raise ValueError(f"ms 要是 0–{PAD_HOLD_MAX} 的整数")
    if k in ("btn", "btn_down", "btn_up"):
        name = a[k]
        if not isinstance(name, str) or name.lower() not in PAD_BUTTONS:
            raise ValueError(f"手柄键 {name!r} 认不出（可用 {' '.join(PAD_BUTTONS)}）")
        return k, {"bit": PAD_BUTTONS[name.lower()], "ms": PAD_TAP_MS if ms is None else ms}
    if k == "trigger":
        side = a["trigger"]
        if not isinstance(side, str) or side.lower() not in TRIGGER_SIDES:
            raise ValueError("trigger 只能是 lt / rt")
        if "value" not in a:
            raise ValueError("trigger 要写 value（0–1）")
        return k, {"side": TRIGGER_SIDES[side.lower()], "value": int(round(_unit(a["value"], 0, "value") * TRIGGER_MAX))}
    if k == "stick":
        side = a["stick"]
        if not isinstance(side, str) or side.lower() not in PAD_SIDES:
            raise ValueError("stick 只能是 left / right")
        if "x" not in a or "y" not in a:
            raise ValueError("stick 要写 x 与 y（−1–1）")
        return k, {"side": PAD_SIDES[side.lower()], "x": _unit(a["x"], -1, "x"), "y": _unit(a["y"], -1, "y"),
                   "ms": ms or 0}
    if k == "neutral":
        if a["neutral"] is not True:
            raise ValueError("neutral 写 true")
        return k, {}
    w = a["wait"]
    if isinstance(w, bool) or not isinstance(w, int) or not 0 <= w <= WAIT_MAX:
        raise ValueError(f"wait 要是 0–{WAIT_MAX} 的整数")
    return k, {"ms": w}


def pad_action_error(a) -> Optional[str]:
    """一个手柄动作写得对返回 None，否则返回原因。"""
    try:
        _pad_action(a)
        return None
    except ValueError as e:
        return str(e)


def from_pad_actions(actions) -> list[Rec]:
    """手柄动作列表 → 时间线记录（只在 USB 模式 xinput 能执行）。帧间隔 JSON_FRAME_MS（8 ms），第一帧 dt 0；
    btn = PAD_DOWN、按住 ms、PAD_UP；stick 带 ms 时从当前位置每 PAD_GLIDE_STEP_MS 推一步、线性插值到目标；
    neutral = RELEASE_ALL（摇杆位置记为回中）；wait = NOP。写法不对抛 ValueError（「第 N 个动作：原因」）。"""
    if not isinstance(actions, list):
        raise ValueError("动作要是列表")
    if len(actions) > ACTIONS_MAX:
        raise ValueError(f"一次最多 {ACTIONS_MAX} 个动作")
    out: list[Rec] = []
    since: Optional[int] = None
    pos = {0: [0.0, 0.0], 1: [0.0, 0.0]}   # 两个摇杆当前位置（−1–1），stick 带 ms 时从这里插值

    def emit(recs: list[Rec], gap: int = JSON_FRAME_MS) -> None:
        nonlocal since
        first = recs[0]
        dt = 0 if since is None else max(0, gap - since)
        out.append(Rec(dt, first.op, first.a, first.b, first.c))
        out.extend(recs[1:])
        since = 0

    def pause(ms: int) -> None:
        nonlocal since
        while ms > 0:
            n = min(ms, DT_MAX)
            out.append(Rec(n, OP_NOP))
            ms -= n
            if since is not None:
                since += n

    def stick_to(side: int, x: float, y: float, gap: int = JSON_FRAME_MS) -> None:
        emit(pad_stick(side, stick_raw(x), stick_raw(y)), gap)
        pos[side] = [x, y]

    for i, a in enumerate(actions):
        try:
            k, p = _pad_action(a)
        except ValueError as e:
            raise ValueError(f"第 {i + 1} 个动作：{e}") from None
        if k == "btn":
            emit([Rec(0, OP_PAD_DOWN, p["bit"])])
            pause(p["ms"])                           # 松开在按下之后 max(ms, 8) 毫秒
            emit([Rec(0, OP_PAD_UP, p["bit"])])
        elif k == "btn_down":
            emit([Rec(0, OP_PAD_DOWN, p["bit"])])
        elif k == "btn_up":
            emit([Rec(0, OP_PAD_UP, p["bit"])])
        elif k == "trigger":
            emit([Rec(0, OP_PAD_TRIGGER, p["side"], p["value"])])
        elif k == "stick":
            s, (x0, y0) = p["side"], pos[p["side"]]
            n = p["ms"] // PAD_GLIDE_STEP_MS
            for j in range(1, n):   # 中间各步（最后一步就是目标）
                f = j / n
                stick_to(s, x0 + (p["x"] - x0) * f, y0 + (p["y"] - y0) * f, PAD_GLIDE_STEP_MS)
            stick_to(s, p["x"], p["y"], PAD_GLIDE_STEP_MS if n > 1 else JSON_FRAME_MS)
        elif k == "neutral":
            emit([Rec(0, OP_RELEASE_ALL)])
            pos[0], pos[1] = [0.0, 0.0], [0.0, 0.0]
        else:
            pause(p["ms"])
    return out
