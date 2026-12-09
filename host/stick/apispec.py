"""设备接口定义 web/spec/openapi.json（OpenAPI 3.1）的生成部分与工具。约定见 openapi.json 的 info.description。

键名、修饰名、鼠标键、多媒体名、时间线 op 与各种上限不手写：generated_schemas() 从 hidtl.py 生成，
refresh() 只重写 components/schemas 里这些结构（带 "x-generated"），手写部分原样保留（键序不变，缩进 2 格）。
改了 hidtl 的表或上限后重新生成（tests/test_api_spec.py 查是否最新）：
    uv run --project host python -m stick.apispec
分组并行写完后并回主文件（拷那一组的 tag、接口与它们引用的手写结构）：
    uv run --project host python -m stick.apispec merge <别处的 openapi.json> <组的 x-id>
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Optional

from . import hidtl

SPEC_PATH = Path(__file__).resolve().parents[2] / "web" / "spec" / "openapi.json"
GEN_MARK = "stick.apispec"
METHODS = ("get", "put", "post", "delete", "patch", "head", "options")


def ref(name: str) -> dict:
    return {"$ref": f"#/components/schemas/{name}"}


def _t(zh: str, en: str, **kw) -> dict:
    """说明文字：中文写标准键 description，英文写 x-en。"""
    return {"description": zh, "x-en": {"description": en}, **kw}


def generated_schemas() -> dict:
    """从 hidtl 生成的公共结构（名字 → schema）。"""
    names87 = [n for n in hidtl.KEYS if hidtl.KEYS[n] in hidtl.KEYS_87]
    ext = [n for n in hidtl.KEYS if hidtl.KEYS[n] not in hidtl.KEYS_87]
    printable = {chr(c) for c in range(0x20, 0x7F)} | {"\n", "\t"}
    assert set(hidtl.ASCII) == printable, "hidtl.ASCII 不再是可打印 ASCII + \\n \\t：改 HidText 的 pattern"
    ops = {
        "nop": ("不发帧，只占时间（dt）。a b c 为 0", "Sends nothing; only takes time (dt). a b c are 0"),
        "key_down": ("按下：a 键盘用途码（见 KeyName 的 x-codes，含修饰键 0xE0–0xE7），b 修饰位（按 u8 读，见 ModName 的 x-bits）",
                     "Key down: a = keyboard usage code (x-codes of KeyName, modifiers 0xE0–0xE7 included), "
                     "b = modifier bits (read as u8, x-bits of ModName)"),
        "key_up": ("松开：a 用途码，0 = 全部松开", "Key up: a = usage code, 0 releases all keys"),
        "move": ("鼠标相对移动：b dx、c dy（±127）", "Relative mouse move: b = dx, c = dy (±127)"),
        "btn_down": ("鼠标键按下：a 键位（1–0x1F，见 MouseButton 的 x-bits）",
                     "Mouse button down: a = button bits (1–0x1F, x-bits of MouseButton)"),
        "btn_up": ("鼠标键松开：a 键位", "Mouse button up: a = button bits"),
        "wheel": ("滚轮：b 竖向（正 = 向上）、c 横向（正 = 向右），±127",
                  "Wheel: b = vertical (positive scrolls up), c = horizontal (positive scrolls right), ±127"),
        "release_all": ("松开所有键、鼠标键与多媒体键（键盘、鼠标、Consumer 各 1 帧，占 8 毫秒）；USB 模式 xinput 里是手柄回中、清掉所有片段",
                        "Release all keys, mouse buttons and media keys (one keyboard, mouse and consumer frame each; "
                        "takes 8 ms); in USB mode xinput it returns the gamepad to neutral and clears all segments"),
        "consumer": (f"多媒体键：a 低 8 位、b（按 u8 读）高 8 位，Consumer 用途码 0–0x{hidtl.CONSUMER_MAX:X}"
                     "（见 MediaName 的 x-codes）；0 = 松开。按住直到下一条 consumer",
                     f"Media key: a = low 8 bits, b (read as u8) = high 8 bits of the consumer usage code "
                     f"0–0x{hidtl.CONSUMER_MAX:X} (x-codes of MediaName); 0 releases. Held until the next consumer record"),
        "abs_x": (f"绝对指针 X：a 低 8 位、b（按 u8 读）高 8 位，0–{hidtl.ABS_MAX}；不发帧，等下一条 moveto",
                  f"Absolute pointer X: a = low 8 bits, b (read as u8) = high 8 bits, 0–{hidtl.ABS_MAX}; "
                  "sends nothing until the next moveto"),
        "moveto": (f"绝对指针 Y（编码同 abs_x），发一帧移到 (X, Y)；0–{hidtl.ABS_MAX} 铺满主显示器",
                   f"Absolute pointer Y (encoded like abs_x); sends one frame moving to (X, Y). "
                   f"0–{hidtl.ABS_MAX} spans the primary display"),
        "pad_down": ("手柄键按住（只在 USB 模式 xinput）：a 键位（见 PadButton 的 x-bits）。b c 为 0。手柄记录都只改设备上手柄引擎的状态、不各自发帧：报告由引擎在电脑每次来取时求值后交出，同一时刻（dt 为 0）的几条进同一份报告",
                     "Gamepad button down (USB mode xinput only): a = button bit (x-bits of PadButton). b c are 0. Gamepad records only change the state of the gamepad engine on the device and send no frame of their own: the engine evaluates the state each time the computer polls and hands over a report, so records at the same moment (dt 0) land in the same report"),
        "pad_up": ("手柄键松开（只在 USB 模式 xinput）：a 键位。b c 为 0",
                   "Gamepad button up (USB mode xinput only): a = button bit. b c are 0"),
        "pad_trigger": (f"扳机（只在 USB 模式 xinput）：a 0 左 / 1 右，b（按 u8 读）0–{hidtl.TRIGGER_MAX}，0 = 松开。c 为 0",
                        f"Trigger (USB mode xinput only): a = 0 left / 1 right, b (read as u8) = 0–{hidtl.TRIGGER_MAX}, "
                        "0 releases. c is 0"),
        "pad_stick_x": (f"摇杆 X（只在 USB 模式 xinput）：a 0 左 / 1 右，b（按 u8 读）低 8 位、c 高 8 位，"
                        f"{hidtl.STICK_MIN}–{hidtl.STICK_MAX}，向右为正；记下 X，等下一条同摇杆的 pad_stick",
                        f"Stick X (USB mode xinput only): a = 0 left / 1 right, b (read as u8) = low 8 bits, c = high 8 "
                        f"bits, {hidtl.STICK_MIN}–{hidtl.STICK_MAX}, right is positive; remembered until the next "
                        "pad_stick for the same stick"),
        "pad_stick": ("摇杆 Y（编码同 pad_stick_x，向上为正）：把摇杆推到 (X, Y) 并保持；X 取上一条同摇杆的 pad_stick_x，没有就不变",
                      "Stick Y (encoded like pad_stick_x, up is positive): moves the stick to (X, Y) and holds it. "
                      "X comes from the previous pad_stick_x for the same stick, unchanged if there is none"),
        "pad_seg": ("手柄片段（只在 USB 模式 xinput）：在本条的时刻让一条通道开始一段曲线，后面紧跟 c 条 pad_data 给参数。"
                    "a 通道（0–15 按钮位、16 lt、17 rt、18 left、19 right），b = 曲线（0 hold 跳到并保持、1 ramp 从当前值过渡、"
                    "2 osc 振荡，按钮是方波）+ 16 × 标志（1 慢起慢停，只 ramp；2 出报告前按 XInput 死区映射，只摇杆），c 数据条数。"
                    "数据（P 16 位、Q 8 位）：hold = 值（摇杆 x）、摇杆 y；ramp = 目标（摇杆 x）、摇杆 y、时长毫秒；"
                    "osc = 周期毫秒（Q 占空，0 = 一半）、时长毫秒（65535 = 一直做到被接管）、x 中心（Q 倍频）、x 幅度（Q 255 − 渐变起）、"
                    "x 相位 1/65536 周（Q 255 − 渐变止）、y 中心（Q 倍频）、y 幅度、y 相位；按钮只有前两条、扳机前五条。"
                    "同一条通道上后开始的片段接管先前的",
                    "Gamepad segment (USB mode xinput only): at this record's time one channel starts a curve; c pad_data "
                    "records follow with the parameters. a = channel (0–15 button bit, 16 lt, 17 rt, 18 left, 19 right), "
                    "b = curve (0 hold: jump and hold, 1 ramp: move from the current value, 2 osc: oscillate, square wave "
                    "for buttons) + 16 × flags (1 ease in and out, ramp only; 2 map through the XInput dead zone before "
                    "reporting, sticks only), c = number of data records. Data (P 16 bits, Q 8 bits): hold = value (stick "
                    "x), stick y; ramp = target (stick x), stick y, duration ms; osc = period ms (Q duty, 0 = half), "
                    "duration ms (65535 = until taken over), x center (Q frequency multiple), x amplitude (Q 255 − fade "
                    "start), x phase in 1/65536 turn (Q 255 − fade end), y center (Q multiple), y amplitude, y phase; "
                    "buttons use the first two, triggers the first five. A later segment on the same channel takes over"),
        "pad_data": ("pad_seg 的参数，只能紧跟在 pad_seg 后面：a 低 8 位、b（按 u8 读）高 8 位合成 16 位参数 P，c（按 u8 读）8 位参数 Q；"
                     "dt 必须为 0。一组不能拆在两批",
                     "A parameter of pad_seg; only allowed right after a pad_seg: a = low 8 bits, b (read as u8) = high 8 "
                     "bits of the 16-bit parameter P, c (read as u8) = the 8-bit parameter Q; dt must be 0. A group cannot "
                     "be split across two batches"),
    }
    assert set(ops) == set(hidtl.OP_NAMES.values()), "hidtl.OP_NAMES 变了：补 apispec 里 op 的说明"
    gen = {
        "KeyName87": _t(
            "标准 87 键（无小键盘键盘：主键区、F1–F12、PrtSc / ScrLk / Pause、编辑区 6 键、方向键、8 个修饰键与菜单键）。"
            "主机工具与 SDK 默认只认这些。不分大小写，这里列规范写法；x-codes 是 USB 键盘用途码（时间线 key_down / key_up 的 a）",
            "Standard 87-key set (TKL: main block, F1–F12, PrtSc / ScrLk / Pause, 6 editing keys, arrows, "
            "8 modifiers and Menu). Host tools and the SDK accept only these by default. Case-insensitive; the canonical "
            "spelling is listed. x-codes are USB keyboard usage codes (field a of timeline key_down / key_up)",
            type="string", enum=names87, **{"x-case-insensitive": True, "x-codes": {n: hidtl.KEYS[n] for n in names87}}),
        "KeyNameExtended": _t(
            "扩展键：设备认，但前台程序一般不响应，只给自检与演练用。主机工具要加 --extended / extended=True，"
            "SDK 计划要写 \"keyset\": \"full\"；设备与时间线不区分",
            "Extended keys: the device accepts them, but foreground programs usually ignore them; for self-tests and "
            "drills only. Host tools need --extended / extended=True and SDK plans need \"keyset\": \"full\"; "
            "the device and timelines make no distinction",
            type="string", enum=ext, **{"x-case-insensitive": True, "x-codes": {n: hidtl.KEYS[n] for n in ext}}),
        "KeyName": _t(
            "键名。设备认全表：标准 87 键（KeyName87）加扩展键（KeyNameExtended）。不分大小写",
            "Key name. The device accepts the full table: the standard 87-key set (KeyName87) plus extended keys "
            "(KeyNameExtended). Case-insensitive",
            anyOf=[ref("KeyName87"), ref("KeyNameExtended")], **{"x-keysets": {"87": "KeyName87", "full": "KeyName"}}),
        "ModName": _t(
            "修饰名：ctrl shift alt gui 是左边的（gui = Windows 键 / Command），r 开头是右边的。不分大小写；"
            "x-bits 是修饰位（时间线 key_down 的 b）",
            "Modifier name: ctrl shift alt gui are the left ones (gui = Windows / Command key), the r-prefixed ones "
            "are on the right. Case-insensitive; x-bits are modifier bits (field b of timeline key_down)",
            type="string", enum=list(hidtl.MODS), **{"x-case-insensitive": True, "x-bits": dict(hidtl.MODS)}),
        "MouseButton": _t(
            "鼠标键。不分大小写；x-bits 是键位（时间线 btn_down / btn_up 的 a）",
            "Mouse button. Case-insensitive; x-bits are button bits (field a of timeline btn_down / btn_up)",
            type="string", enum=list(hidtl.BUTTONS), **{"x-case-insensitive": True, "x-bits": dict(hidtl.BUTTONS)}),
        "MediaName": _t(
            "多媒体键（Consumer 页）。不分大小写；x-codes 是 Consumer 用途码（时间线 consumer 的 a | b << 8）",
            "Media key (consumer page). Case-insensitive; x-codes are consumer usage codes "
            "(a | b << 8 of timeline consumer)",
            type="string", enum=list(hidtl.MEDIA), **{"x-case-insensitive": True, "x-codes": dict(hidtl.MEDIA)}),
        "PadButton": _t(
            "手柄键（USB 模式 xinput，与 Xbox 360 手柄同名）。不分大小写；x-bits 是键位（时间线 pad_down / pad_up 的 a）",
            "Gamepad button (USB mode xinput, named as on an Xbox 360 controller). Case-insensitive; x-bits are "
            "button bits (field a of timeline pad_down / pad_up)",
            type="string", enum=list(hidtl.PAD_BUTTONS),
            **{"x-case-insensitive": True, "x-bits": dict(hidtl.PAD_BUTTONS)}),
        "HidTag": _t(
            f"批次标签：1–{hidtl.TAG_MAX} 个 A-Z a-z 0-9 _ . : -。只用于对照（GET /v1/hid 的 batch、监视页的来源），不参与执行",
            f"Batch tag: 1–{hidtl.TAG_MAX} of A-Z a-z 0-9 _ . : -. For matching only (batch in GET /v1/hid, the "
            "source on the monitor screen); does not affect execution",
            type="string", minLength=1, maxLength=hidtl.TAG_MAX, pattern=hidtl.TAG_PATTERN),
        "HidText": _t(
            f"要打的字：ASCII 可打印字符与 \\n \\t，按美式布局，1–{hidtl.TEXT_MAX} 个。中文等非 ASCII 打不出",
            f"Text to type: printable ASCII plus \\n and \\t, US layout, 1–{hidtl.TEXT_MAX} characters. "
            "Non-ASCII text (such as Chinese) cannot be typed",
            type="string", minLength=1, maxLength=hidtl.TEXT_MAX, pattern="^[ -~\\t\\n]+$"),
        "HidMoveDelta": _t(
            f"相对位移（鼠标计数，受系统鼠标加速影响），±{hidtl.MOVE_MAX} 以内；超过 ±127 的设备自动拆成多帧",
            f"Relative movement (mouse counts, subject to pointer acceleration), within ±{hidtl.MOVE_MAX}; "
            "the device splits values beyond ±127 into several frames",
            type="integer", minimum=-hidtl.MOVE_MAX, maximum=hidtl.MOVE_MAX),
        "HidWheelSteps": _t(
            f"滚轮格数，±{hidtl.WHEEL_MAX}",
            f"Wheel steps, ±{hidtl.WHEEL_MAX}",
            type="integer", minimum=-hidtl.WHEEL_MAX, maximum=hidtl.WHEEL_MAX),
        "HidWaitMs": _t(
            f"停顿毫秒数，0–{hidtl.WAIT_MAX}",
            f"Pause in milliseconds, 0–{hidtl.WAIT_MAX}",
            type="integer", minimum=0, maximum=hidtl.WAIT_MAX),
        "HidActionList": _t(
            f"动作列表，按顺序执行，1–{hidtl.ACTIONS_MAX} 个。整批先全部校验：有一个不对就一个都不入队",
            f"Actions, executed in order, 1–{hidtl.ACTIONS_MAX}. The whole batch is checked first: if one is "
            "invalid, none is queued",
            type="array", minItems=1, maxItems=hidtl.ACTIONS_MAX, items=ref("HidAction")),
        "HidTimelineBody": _t(
            f"时间线：{hidtl.REC_SIZE} 字节记录首尾相接，没有文件头，1–{hidtl.MAX_RECORDS} 条。每条小端 "
            f"u16 dt、u8 op、u8 a、i8 b、i8 c：dt 是距上一条的毫秒数（0–{hidtl.DT_MAX}），op 见 x-ops，"
            f"没用到的字段必须为 0。帧间隔不小于 {hidtl.FRAME_MIN_MS} 毫秒（不足的设备顺延）。"
            "手柄记录（pad_*）只在 USB 模式 xinput，键盘鼠标记录只在 hid；nop、release_all 两边都行（xinput 里 release_all 让手柄回中）",
            f"Timeline: {hidtl.REC_SIZE}-byte records back to back, no header, 1–{hidtl.MAX_RECORDS} records. "
            f"Each is little-endian u16 dt, u8 op, u8 a, i8 b, i8 c: dt is milliseconds after the previous record "
            f"(0–{hidtl.DT_MAX}), op is listed in x-ops, and unused fields must be 0. Frames are at least "
            f"{hidtl.FRAME_MIN_MS} ms apart (the device delays shorter gaps). Gamepad records (pad_*) work only in "
            "USB mode xinput, keyboard and mouse records only in hid; nop and release_all work in both "
            "(in xinput, release_all centres the gamepad)",
            type="string", contentMediaType="application/octet-stream",
            **{"x-record-size": hidtl.REC_SIZE, "x-records-max": hidtl.MAX_RECORDS, "x-dt-max": hidtl.DT_MAX,
               "x-frame-min-ms": hidtl.FRAME_MIN_MS, "x-abs-max": hidtl.ABS_MAX,
               "x-consumer-max": hidtl.CONSUMER_MAX,
               "x-ops": {name: {"code": code, **_t(*ops[name])} for code, name in hidtl.OP_NAMES.items()}}),
    }
    for s in gen.values():
        s["x-generated"] = GEN_MARK
    return gen


def load(path=None) -> dict:
    return json.loads(Path(path or SPEC_PATH).read_text(encoding="utf-8"))


def dumps(doc: dict) -> str:
    return json.dumps(doc, ensure_ascii=False, indent=2) + "\n"


def refresh(doc: dict) -> dict:
    """把生成的结构写进 doc 的 components/schemas：已有的原位替换，新的接在后面，不再生成的删掉。"""
    gen = generated_schemas()
    old = doc.setdefault("components", {}).setdefault("schemas", {})
    out = {}
    for name, s in old.items():
        if name in gen:
            out[name] = gen[name]
        elif not (isinstance(s, dict) and s.get("x-generated") == GEN_MARK):
            out[name] = s
    for name, s in gen.items():
        out.setdefault(name, s)
    doc["components"]["schemas"] = out
    # 指南（手柄、宏：没有自己的端点，按步骤写清发什么）与时间线接口的手柄示例：字节由 hidtl 现算
    from . import apiguides
    doc["x-guides"] = apiguides.guides()
    try:
        exs = doc["paths"]["/v1/hid/timeline"]["post"]["requestBody"]["content"]["application/octet-stream"]["examples"]
    except KeyError:
        exs = None
    if exs is not None:
        for k in [k for k, v in exs.items() if v.get("x-usb") == "xinput"]:
            del exs[k]
        exs.update(apiguides.timeline_pad_examples())
    for (m, path, mt), new in apiguides.extra_examples().items():   # 指南用到的其它示例
        try:
            exs = doc["paths"][path][m]["requestBody"]["content"][mt].setdefault("examples", {})
        except KeyError:
            continue
        for k in [k for k, v in exs.items() if v.get("x-guide")]:
            del exs[k]
        exs.update(new)
    return doc


def write(doc: dict, path=None) -> None:
    Path(path or SPEC_PATH).write_text(dumps(doc), encoding="utf-8", newline="\n")


def write_openapi(path=None) -> None:
    """重新生成 openapi.json 里的生成部分（只改 components/schemas 里带 x-generated 的）。"""
    write(refresh(load(path)), path)


def operations(doc: dict):
    """(路径, 方法, 接口对象)，按文件顺序。"""
    for p, item in doc.get("paths", {}).items():
        for m, op in item.items():
            if m in METHODS:
                yield p, m, op


def _refs(node, out: set) -> set:
    if isinstance(node, dict):
        r = node.get("$ref")
        if isinstance(r, str) and r.startswith("#/components/schemas/"):
            out.add(r.rsplit("/", 1)[1])
        for v in node.values():
            _refs(v, out)
    elif isinstance(node, list):
        for v in node:
            _refs(v, out)
    return out


def schemas_used(doc: dict, node) -> set:
    """node 直接或间接引用到的 components/schemas 名字。"""
    seen: set = set()
    todo = list(_refs(node, set()))
    schemas = doc.get("components", {}).get("schemas", {})
    while todo:
        n = todo.pop()
        if n in seen or n not in schemas:
            continue
        seen.add(n)
        todo += list(_refs(schemas[n], set()))
    return seen


def merge(src, tag_id: str, path=None) -> None:
    """把 src（另一份 openapi.json，如子 Agent 工作区里的）里 x-id 为 tag_id 的一组并进主文件：
    tag 对象、这一组的全部接口（主文件里这一组原有的接口先去掉）、它们引用到的手写结构（同名覆盖）。"""
    s, d = load(src), load(path)
    stag = next((t for t in s["tags"] if t.get("x-id") == tag_id), None)
    if not stag:
        raise SystemExit(f"{src} 里没有 x-id 为 {tag_id} 的组")
    i = next((k for k, t in enumerate(d["tags"]) if t.get("x-id") == tag_id), None)
    old_name = d["tags"][i]["name"] if i is not None else stag["name"]
    if i is None:
        d["tags"].append(stag)
    else:
        d["tags"][i] = stag
    ops = [(p, m, op) for p, m, op in operations(s) if stag["name"] in op.get("tags", [])]
    pending: dict = {}
    for p, m, op in ops:
        pending.setdefault(p, {})[m] = op
    # 原位替换：路径与方法的顺序不变；主文件里没有的新路径接在这一组最后一个路径后面
    out, last = {}, None
    for p, item in d["paths"].items():
        new = pending.pop(p, {})
        merged, mine = {}, bool(new)
        for m, o in item.items():
            if m in METHODS and old_name in o.get("tags", []):
                mine = True
                if m in new:
                    merged[m] = new.pop(m)
            else:
                merged[m] = o
        merged.update(new)
        if any(m in METHODS for m in merged):
            out[p] = merged
        if mine:
            last = p
    if pending:
        keys = list(out)
        at = keys.index(last) + 1 if last in out else len(keys)
        out = {**{k: out[k] for k in keys[:at]}, **pending, **{k: out[k] for k in keys[at:]}}
    d["paths"] = out
    gen = generated_schemas()
    dst = d.setdefault("components", {}).setdefault("schemas", {})
    for n in sorted(schemas_used(s, [op for _, _, op in ops]) - set(gen)):
        dst[n] = s["components"]["schemas"][n]
    write(refresh(d), path)


def main(argv: Optional[list] = None) -> None:
    argv = sys.argv[1:] if argv is None else argv
    if not argv:
        write_openapi()
    elif argv[0] == "merge" and len(argv) == 3:
        merge(argv[1], argv[2])
    else:
        raise SystemExit("用法：python -m stick.apispec            重新生成 openapi.json 的生成部分\n"
                         "      python -m stick.apispec merge <openapi.json> <组的 x-id>")


if __name__ == "__main__":
    main()
