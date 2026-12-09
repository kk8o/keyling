"""宏 JSON（stick.macro）与宏播放器 apps/macro：校验规则、展开步数；main.lua 用到的 API 都在 docs/lua.md 里；
再用嵌入的 Lua 5.4（lupa）配一套照 docs/lua.md 写的假 API 真跑 main.lua：不碰设备，也不真的按键。"""
import json
import re
import struct

import pytest

from stick import hidtl, macro
from stick.paths import ROOT

APP = ROOT / "apps" / "macro"
LUA_DOC = ROOT / "docs" / "lua.md"
SCHEMA = ROOT / "web" / "spec" / "macro.schema.json"


def doc(*steps, **kw):
    return {"name": "t", "mode": "once", "steps": list(steps), **kw}


# ---- 校验 ----
def test_schema_examples_are_valid():
    s = json.loads(SCHEMA.read_text(encoding="utf-8"))
    assert s["examples"]
    for ex in s["examples"]:
        assert macro.check(ex) == [], ex["name"]
    d = s["examples"][1]
    assert macro.count_steps(d) == 14 and macro.expand_count(d) == 3 + 3 * (2 + 2 * (1 + 2 * 2) + 2) + 1


@pytest.mark.parametrize("step", [{"tap": "S", "mods": ["ctrl", "shift"]}, {"tap": "a"}, {"tap": "f12"},
                                  {"tap": "EQUAL", "mods": ["shift"]}, {"tap": "LCTRL"}, {"tap": "L", "mods": ["rgui"]},
                                  {"tap": "MENU"}, {"tap": "printscreen"}, {"down": "LSHIFT"}, {"down": "A", "mods": ["ctrl"]},
                                  {"up": "rshift"}, {"up": "all"}, {"up": "ALL"}, {"media": "volume_up"},
                                  {"media": "Play_Pause"}, {"hwheel": -2}, {"click": "LEFT"}])
def test_steps_ok(step):
    assert macro.validate(doc(step)) == []


def test_key_errors_have_paths():
    d = doc({"tap": "A"}, {"wait": 1}, {"tap": "B"},
            {"repeat": 2, "steps": [{"tap": "F25"}, {"tap": "A", "mods": ["hyper"]}, {"tap": "F13"}]})
    errs = macro.validate(d)
    assert errs[0] == "steps[3].steps[0]：未知键名 F25（只认标准 87 键）"
    assert any(e.startswith("steps[3].steps[1].mods：未知修饰名 hyper") for e in errs)
    assert any(e.startswith("steps[3].steps[2]：") and "87" in e for e in errs)   # F13 不在 87 键


@pytest.mark.parametrize("step, frag", [
    ({"tap": "ctrl+s"}, '{"tap":"S","mods":["ctrl"]}'),
    ({"down": "ctrl+a"}, '{"down":"A","mods":["ctrl"]}'),
    ({"up": "ctrl+a"}, "只写一个键"),
    ({"tap": "?"}, '{"tap":"SLASH","mods":["shift"]}'),
    ({"tap": "/"}, "SLASH"),
    ({"tap": "shift"}, "LSHIFT"),
    ({"down": "all"}, "87"),
    ({"tap": ""}, "缺键名"),
    ({"tap": "A", "mods": ["ctrl", "Ctrl"]}, "重复"),
    ({"tap": "A", "mods": "ctrl"}, "数组"),
    ({"text": "你好"}, "ASCII"),
    ({"text": "你好"}, "剪贴板"),
    ({"text": ""}, "非空"),
    ({"text": "a" * 1001}, "1000"),
    ({"media": "volume"}, "media"),
    ({"wait": -1}, "wait"),
    ({"wait": [800, 300]}, "先小后大"),
    ({"wait": [0, 600001]}, "区间"),
    ({"wait": 1.5}, "wait"),
    ({"move": [1, 2001]}, "±2000"),
    ({"moveto": [101, 0]}, "0–100"),
    ({"click": "left", "n": 0}, "n"),
    ({"click": "foo"}, "click"),
    ({"press": "foo"}, "press"),
    ({"wheel": 0}, "wheel"),
    ({"hwheel": 128}, "hwheel"),
    ({"repeat": 0, "steps": [{"tap": "A"}]}, "repeat"),
    ({"repeat": 1001, "steps": [{"tap": "A"}]}, "repeat"),
    ({"repeat": 2, "steps": []}, "非空"),
    ({"repeat": 2}, "steps"),
    ({"jump": 3}, "不认识的步骤"),
    ({"key": "ctrl+a"}, '没有 key 这种步骤，写 {"tap":"A","mods":["ctrl"]}'),
    ({"key": "?"}, '{"tap":"SLASH","mods":["shift"]}'),
    ({"type": "a"}, '没有 type 这种步骤，写 {"text":"a"}'),
    ({"scroll": 1}, '没有 scroll 这种步骤，写 {"wheel":1}'),
    ({"tap": "A", "wait": 5}, "只能有一种"),
    ({"tap": "A", "extra": 1}, "多余字段"),
    ({"click": "left", "mods": ["ctrl"]}, "多余字段 mods"),
    ({"tap": "A", "label": "一二三四五六七八九"}, "24 字节"),
])
def test_step_errors(step, frag):
    errs = macro.validate(doc(step))
    assert errs and errs[0].startswith("steps[0]") and frag in errs[0], errs


def test_top_level_errors():
    assert macro.validate([]) == ["宏要是 JSON 对象"]
    errs = macro.validate({"v": 3, "mode": "forever", "author": "x", "rev": -1, "steps": [], "zzz": 1})
    joined = "\n".join(errs)
    for frag in ("多余字段 zzz", "v：宏 JSON 不带版本字段", "mode：", "author：", "rev：", "steps：要是非空数组"):
        assert frag in joined
    assert any("宏名" in e for e in macro.validate(doc({"tap": "A"}, name=".x")))
    assert macro.validate({"steps": [{"tap": "A"}]}) == []
    assert macro.validate({"v": 2, "steps": [{"tap": "A"}]}) == ["v：宏 JSON 不带版本字段，删掉 v"]


def test_nesting_and_limits():
    def nest(n):
        s = {"tap": "A"}
        for _ in range(n):
            s = {"repeat": 2, "steps": [s]}
        return s
    assert macro.validate(doc(nest(4))) == []
    assert macro.expand_count(doc(nest(4))) == 16
    assert any("嵌套 4 层" in e for e in macro.validate(doc(nest(5))))
    assert macro.validate(doc(*[{"tap": "A"}] * 500)) == []
    assert any("最多 500" in e for e in macro.validate(doc(*[{"tap": "A"}] * 501)))
    # 超了层数也往里数步骤对象（同网页 ruleErrors）
    assert any("最多 500" in e for e in macro.validate(doc(nest(5), *[{"tap": "A"}] * 495)))
    big = doc(*[{"text": "x" * 1000}] * 20)
    assert any("16 KB" in e for e in macro.validate(big))
    d = doc({"repeat": 1000, "steps": [{"repeat": 1000, "steps": [{"tap": "A"}, {"wait": 1}]}]}, {"tap": "B"})
    assert macro.expand_count(d) == 2_000_001


def test_integers_like_json_schema():
    """整数同 JSON Schema / 网页：1.0 算整数，true / false 不算。"""
    assert macro.validate(doc({"wait": 5.0}, {"repeat": 2.0, "steps": [{"tap": "A"}]}, {"move": [1.0, 0]})) == []
    for bad in ({"wait": True}, {"wheel": True}, {"click": "left", "n": True}, {"move": [True, 0]}):
        assert macro.validate(doc(bad)), bad
    assert macro.validate({"rev": True, "steps": [{"tap": "A"}]})


def test_names():
    for ok in ("每日签到", "a", "x" * 48, "a b", "a.b", "a_b"):
        assert macro.check_name(ok) is None, ok
    for bad in ("", ".hidden", "_current", "_x", "a/b", "a:b", "kv", "KV", "x" * 49, " a", "a ", "一" * 17, "a\tb"):
        assert macro.check_name(bad), bad
    assert macro.is_macro_file("a.json") and not macro.is_macro_file("kv.json")
    assert not macro.is_macro_file("_current.json") and not macro.is_macro_file(".x.json")
    assert not macro.is_macro_file(".json") and macro.is_macro_file("a_b.json")


def test_name_rule_matches_schema():
    pat = re.compile(json.loads(SCHEMA.read_text(encoding="utf-8"))["properties"]["name"]["pattern"])
    for n in ("每日签到", "a b", "a.b", "", ".x", "_x", " a", "a ", "kv", "Kv", "kvx", "a/b", "a\\b", "a:b", "a*b",
              "a?b", 'a"b', "a<b", "a|b", "a\x7fb", "a\x01b"):
        assert (pat.fullmatch(n) is not None) == (macro.check_name(n) is None), n


def test_set_rev_text():
    t = '{\n  "name": "a",\n  "rev": 3,\n  "steps": [{"text": "\\"rev\\": 9"}]\n}\n'
    assert macro.set_rev_text(t, 4) == t.replace('"rev": 3', '"rev": 4')
    assert macro.set_rev_text('{"name":"a"}', 1) is None
    assert list(macro.with_rev({"name": "a", "mode": "once", "steps": []}, 5)) == ["name", "mode", "rev", "steps"]
    assert macro.with_rev({"rev": 1, "steps": []}, 5) == {"rev": 5, "steps": []}


def test_schema_matches_python():
    """schema（node web/tools/gen_macro_schema.mjs 生成）的取值表与上限和 macro.py、hidtl 一致。"""
    s = json.loads(SCHEMA.read_text(encoding="utf-8"))
    d = s["$defs"]
    assert list(s["properties"]) == list(macro.TOP_KEYS) and s["additionalProperties"] is False
    branches = d["Step"]["oneOf"]
    assert [b["required"][0] for b in branches] and {b["required"][0] for b in branches} == set(macro.KINDS)
    for b in branches:
        k = b["required"][0]
        assert set(b["properties"]) == {k, "label"} | macro.EXTRA.get(k, set()), k
        assert b["additionalProperties"] is False
    assert next(b for b in branches if b["required"][0] == "repeat")["required"] == ["repeat", "steps"]
    assert sorted(d["Key"]["enum"]) == sorted(macro.KEYS87) and len(macro.KEYS87) == 87 and d["Key"]["x-case-insensitive"]
    assert d["Mod"]["enum"] == list(macro.MODS) and d["Button"]["enum"] == list(macro.BUTTONS)
    assert d["Media"]["enum"] == list(macro.MEDIA) and d["Media"]["x-case-insensitive"]
    assert d["Mods"]["maxItems"] == macro.MODS_MAX
    assert d["Text"]["maxLength"] == macro.TEXT_MAX and d["Ms"]["maximum"] == macro.WAIT_MAX
    assert d["Label"]["x-max-bytes"] == macro.LABEL_MAX and s["properties"]["name"]["x-max-bytes"] == macro.NAME_MAX
    assert s["properties"]["note"]["x-max-bytes"] == macro.NOTE_MAX
    assert d["Delta"]["maximum"] == macro.MOVE_MAX and s["properties"]["mode"]["enum"] == list(macro.MODES)
    assert s["properties"]["author"]["enum"] == list(macro.AUTHORS)
    assert s["x-limits"] == {"steps": macro.STEPS_MAX, "file": macro.FILE_MAX, "depth": macro.DEPTH_MAX}
    assert not re.search(r"(?<!/)\bv[12]\b(?!/)|x-v1", SCHEMA.read_text(encoding="utf-8")), "宏 JSON 只有一种格式，不提版本"


# ---- 不认识的写法：报错并给出改法，不自动改 ----
def test_char_tables_match_hidtl():
    """给改法用的美式布局表与 hidtl.ASCII 一致。"""
    from stick import hidtl
    for ch, (code, shift) in hidtl.ASCII.items():
        if ch in "\n\t ":
            assert macro.char_key(ch) is None
            continue
        name, sh = macro.char_key(ch)
        assert hidtl.KEYS[name] == code and sh == shift, ch


def test_old_style_rejected_with_fixes():
    d = {"v": 1, "name": "t", "steps": [{"key": "ctrl+a"}, {"type": "hello"}, {"wait": 500},
                                        {"repeat": 3, "steps": [{"key": "tab"}]}, {"scroll": -3}, {"down": "shift"}]}
    errs = macro.validate(d)
    assert errs == [
        "v：宏 JSON 不带版本字段，删掉 v",
        'steps[0]：没有 key 这种步骤，写 {"tap":"A","mods":["ctrl"]}',
        'steps[1]：没有 type 这种步骤，写 {"text":"hello"}',
        'steps[3].steps[0]：没有 key 这种步骤，写 {"tap":"TAB"}',
        'steps[4]：没有 scroll 这种步骤，写 {"wheel":-3}',
        "steps[5]：未知键名 shift（单按修饰键写 LSHIFT；组合键写 mods）",
    ]
    assert d["steps"][0] == {"key": "ctrl+a"}            # 不改原文档
    assert not hasattr(macro, "upgrade") and not hasattr(macro, "VERSION")


def test_parse_helpers():
    assert macro.parse_combo("Ctrl + Alt + Delete") == {"tap": "DELETE", "mods": ["ctrl", "alt"]}
    assert macro.parse_combo("ctrl++") == {"tap": "EQUAL", "mods": ["ctrl", "shift"]}
    assert macro.parse_combo("+") == {"tap": "EQUAL", "mods": ["shift"]}
    assert macro.parse_combo("shift+/") == {"tap": "SLASH", "mods": ["shift"]}
    assert macro.parse_combo(3) == {"tap": 3}
    assert [macro.parse_single(x) for x in ("shift", "rctrl", "gui", "RALT", "a", "/", "!", "ctrl+a", " lalt ")] == \
        ["LSHIFT", "RCTRL", "LGUI", "RALT", "A", "SLASH", "!", "ctrl+a", "LALT"]


def test_example_macros_valid():
    files = sorted((ROOT / "examples" / "macros").glob("*.json"))
    assert files
    for f in files:
        d = json.loads(f.read_text(encoding="utf-8"))
        assert macro.check(d) == [] and d["name"] == f.stem, f.name


# ---- 应用目录 ----
def test_manifest():
    m = json.loads((APP / "manifest.json").read_text(encoding="utf-8"))
    assert m["id"] == "macro" == APP.name and m["perms"] == ["hid"] and (APP / m["main"]).is_file()
    from stick.ops import read_manifest
    assert read_manifest(APP)["id"] == "macro"


MODULES = ("sys", "log", "timer", "button", "app", "kv", "fs", "sd", "json", "hid", "monitor", "ui")


def _strip_lua(src: str) -> str:
    src = re.sub(r"--[^\n]*", "", src)
    return re.sub(r'"(?:\\.|[^"\\])*"', '""', src)


def test_main_uses_only_documented_api():
    doc_text = LUA_DOC.read_text(encoding="utf-8")
    documented = set(re.findall(r"\b(" + "|".join(MODULES) + r")\.([a-z_]+)\b", doc_text))
    src = _strip_lua((APP / "main.lua").read_text(encoding="utf-8"))
    used = set(re.findall(r"\b(" + "|".join(MODULES) + r")\.([a-z_]+)\b", src))
    assert used, "没找到 API 调用"
    assert used <= documented, sorted(used - documented)
    # 方法调用（t:cancel）与 timer 的返回值
    assert ":cancel()" in (APP / "main.lua").read_text(encoding="utf-8") and "t:cancel()" in doc_text
    # 假设备 start_app 只认整行的 error("..")：main.lua 里不能有这种行，否则假设备会当它启动出错
    assert not re.search(r'^\s*error\(\s*"', (APP / "main.lua").read_text(encoding="utf-8"), re.M)


# ---- 真跑 main.lua（lupa） ----
lupa = pytest.importorskip("lupa")
from lupa import lua54  # noqa: E402

PRELUDE = r"""
local py = ...
local function chk(e) if e ~= nil then error(e, 0) end end
json = {null = setmetatable({}, {__index = {__isnull = true}, __tostring = function() return "null" end}),
        object = {}}
function json.encode(v) return py.json_encode(v) end
function json.decode(s) local ok, v = py.json_decode(s) if not ok then error(v, 0) end return v end
local T = {}
T.__index = T
function T:cancel() return py.cancel(self.id) end
timer = {}
function timer.after(ms, fn) return setmetatable({id = py.after(ms, fn)}, T) end
function timer.every(ms, fn) return setmetatable({id = py.every(ms, fn)}, T) end
button = {on = function(fn) py.set_cb("button", fn) end}
app = {id = function() return "macro" end, on_message = function(fn) py.set_cb("msg", fn) end,
       on_stop = function(fn) py.set_cb("stop", fn) end, emit = function(t) chk(py.emit(t)) end,
       data_dir = function() return "/fs/data/macro" end}
kv = {get = function(k) return py.kv_get(k) end, set = function(k, v) py.kv_set(k, v) end,
      del = function(k) py.kv_set(k, nil) end}
fs = {}
function fs.read(n) local s, e = py.fs_read(n) chk(e) if s == false then return nil, "not_found" end return s end
function fs.write(n, s) chk(py.fs_write(n, s)) return true end
function fs.list() return py.fs_list() end
function fs.remove(n) return py.fs_remove(n) end
sd = {}
function sd.ready() return py.sd_ready() end
function sd.read(n) local s, e = py.sd_read(n) chk(e) if s == false then return nil, "not_found" end return s end
function sd.list() local t, e = py.sd_list() chk(e) return t end
hid = {}
for _, n in ipairs({"tap", "down", "up", "text", "move", "click", "wheel", "play", "press", "release", "media",
                    "wait"}) do
  hid[n] = function(...) local r, e = py.hid(n, ...) chk(e) return r end
end
-- 时间线是二进制串，lupa 按 UTF-8 转 Python 会坏：转成十六进制再交过去
function hid.play(s) local r, e = py.hid("play", (s:gsub(".", function(c) return string.format("%02x", c:byte()) end))) chk(e) return r end
function hid.ready() return py.hid_ready() end
function hid.busy() return py.hid_busy() end
function hid.paused() return py.hid_paused() end
function hid.usb() return py.hid_usb() end
function hid.clear() return py.hid_clear() end
-- 应用目录里的模块：只有 pad.lua（docs/lua.md：require 只从应用自己的目录读）
local _mods = {}
function require(name)
  if _mods[name] == nil then _mods[name] = py.require(name) or true end
  return _mods[name]
end
monitor = {set = function(t) chk(py.monitor(t)) end, clear = function() py.monitor(nil) end,
           visible = function() return true end}
sys = {uptime_ms = function() return py.now() end, id = function() return "stick-fake01" end,
       lang = function() return py.lang() end}
log = {i = function(...) py.log("I", ...) end, w = function(...) py.log("W", ...) end,
       e = function(...) py.log("E", ...) end}
print = log.i
"""
MON_MAX = {"name": 48, "mode": 12, "source": 24, "title": 48, "line1": 48, "line2": 48}
FRAME_MS = 8


class Sim:
    """apps/macro/main.lua 跑在假 API 上：时钟、定时器、HID 队列（每帧 8 ms）、kv / fs / sd、监视页、事件。
    规则照 docs/lua.md：fs 名字不能以 . 开头（同 lua_rt.c）、monitor 字段长度、app.emit ≤ 4096 字节。"""

    def __init__(self, fs=None, sd=None, kv=None, ready=True, card=True, deny_prefix=".", usb="hid"):
        self.lua = lua54.LuaRuntime(unpack_returned_tuples=True)
        self.now = 0
        self.timers = {}      # id → [due, fn, every]
        self.tid = 0
        self.cb = {}
        self.events, self.logs, self.hid_log, self.mon = [], [], [], None
        self.busy_until = 0
        self.locked = False
        self.paused = False   # hid.paused()：急停暂停了应用按键
        self.lang = "zh"      # sys.lang()
        self.usb = usb        # hid.usb()：这次开机的 USB 模式（hid / xinput / serial）
        self.ready, self.card, self.deny_prefix = ready, card, deny_prefix
        self.fs = {k: v if isinstance(v, str) else json.dumps(v, ensure_ascii=False) for k, v in (fs or {}).items()}
        self.sd = {k: v if isinstance(v, str) else json.dumps(v, ensure_ascii=False) for k, v in (sd or {}).items()}
        self.kv = dict(kv or {})

        def to_py(v):
            if lua54.lua_type(v) == "table":
                if v["__isnull"]:
                    return None
                keys = list(v.keys())
                if keys and all(isinstance(k, int) for k in keys) and sorted(keys) == list(range(1, len(keys) + 1)):
                    return [to_py(v[i]) for i in range(1, len(keys) + 1)]
                return {str(k): to_py(v[k]) for k in keys}
            return v

        def to_lua(o):
            if o is None:   # 同设备：JSON null → json.null
                return self.lua.globals().json.null
            if isinstance(o, dict):
                t = self.lua.table()
                for k, x in o.items():
                    t[k] = to_lua(x)
                if not o:   # 同设备的 json.decode：空对象挂 json.object 元表，和空数组分得开
                    g = self.lua.globals()
                    g.setmetatable(t, g.json.object)
                return t
            if isinstance(o, float) and o.is_integer() and abs(o) < 2 ** 53:
                return int(o)   # 同设备：整数值解析成 Lua 整数
            if isinstance(o, list):
                return self.lua.table(*[to_lua(x) for x in o])
            return o

        self.to_py, self.to_lua = to_py, to_lua
        sim = self

        def frames(kind, args):
            if kind == "text":
                return 2 * len(args[0])
            if kind in ("tap", "click"):
                return 2
            if kind == "play":
                return len(args[0]) // 6
            return 1

        def hid_call(kind, *args):
            if sim.locked:
                return None, "locked"
            if kind == "play":   # 时间线（moveto 也走它）：Lua 那边已转成十六进制
                a = [bytes.fromhex(args[0])]
            else:
                a = [to_py(x) for x in args]
                while a and a[-1] is None:    # Lua 里显式传 nil 与不传一样（hid.down(k, nil)）
                    a.pop()
            sim.hid_log.append((sim.now, kind, *a))
            sim.busy_until = max(sim.now, sim.busy_until) + FRAME_MS * frames(kind, a)
            if kind == "click" and a[0] not in ("left", "right", "middle", "back", "forward"):
                return None, f"bad_action: button {a[0]}"
            return (len(a[0]) // 6 if kind == "play" else None), None

        def hid_clear():          # 清掉自己排着的（假的队列只记时间：清到现在）
            sim.hid_log.append((sim.now, "clear"))
            sim.busy_until = sim.now
            return 0

        def lua_require(name):
            return sim.lua.execute((APP / f"{name}.lua").read_text(encoding="utf-8"))

        def monitor(t):
            if t is None:
                sim.mon = None
                return None
            d = to_py(t)
            for k, v in d.items():
                if k in MON_MAX:
                    if len(str(v).encode("utf-8")) > MON_MAX[k]:
                        return f"monitor.set: {k} too long"
                elif k == "state":
                    if v not in ("ready", "running", "stopped", "error"):
                        return "monitor.set: bad state"
                elif k == "progress":
                    if not (isinstance(v, int) and 0 <= v <= 100):
                        return f"monitor.set: bad progress {v!r}"
                else:
                    return f"monitor.set: unknown field {k}"
            sim.mon = d
            return None

        def emit(t):
            d = to_py(t)
            if len(json.dumps(d, ensure_ascii=False).encode()) > 4096:
                return "app.emit: too large"
            sim.events.append(d)
            return None

        def fs_name(n):
            if not n or len(n.encode()) > 64 or "/" in n or "\\" in n or (n.startswith((".", sim.deny_prefix))):
                return f"bad name '{n}'"
            return None

        def fs_read(n):
            e = fs_name(n)
            if e:
                return None, e
            return sim.fs.get(n, False), None

        def fs_write(n, s):
            e = fs_name(n)
            if e:
                return e
            sim.fs[n] = s
            return None

        def sd_read(n):
            if not sim.card:
                return None, "no_card"
            return sim.sd.get(n, False), None

        def sd_list():
            if not sim.card:
                return None, "no_card"
            return to_lua([{"name": k, "dir": False, "size": len(v)} for k, v in sorted(sim.sd.items())
                           if not k.startswith(".")]), None

        def json_decode(s):
            try:
                return True, to_lua(json.loads(s))
            except ValueError as e:
                return False, f"json.decode: bad json ({e})"

        def add_timer(ms, fn, every=False):
            sim.tid += 1
            sim.timers[sim.tid] = [sim.now + ms, fn, ms if every else None]
            return sim.tid

        api = {
            "json_encode": lambda v: json.dumps(to_py(v), ensure_ascii=False, separators=(",", ":")),
            "json_decode": json_decode,
            "after": lambda ms, fn: add_timer(ms, fn),
            "every": lambda ms, fn: add_timer(ms, fn, True),
            "cancel": lambda i: sim.timers.pop(i, None) is not None,
            "set_cb": lambda k, fn: sim.cb.__setitem__(k, fn),
            "emit": emit,
            "kv_get": lambda k: to_lua(sim.kv[k]) if k in sim.kv else None,
            "kv_set": lambda k, v: sim.kv.pop(k, None) if v is None else sim.kv.__setitem__(k, to_py(v)),
            "fs_read": fs_read, "fs_write": fs_write,
            "fs_list": lambda: to_lua(sorted(k for k in sim.fs if not k.startswith("."))),
            "fs_remove": lambda n: sim.fs.pop(n, None) is not None,
            "sd_ready": lambda: sim.card, "sd_read": sd_read, "sd_list": sd_list,
            "hid": hid_call, "hid_ready": lambda: sim.ready and not sim.locked,
            "hid_busy": lambda: sim.now < sim.busy_until,
            "hid_paused": lambda: sim.paused, "hid_usb": lambda: sim.usb, "lang": lambda: sim.lang,
            "hid_clear": hid_clear, "require": lua_require,
            "monitor": monitor, "now": lambda: sim.now,
            "log": lambda lvl, *a: sim.logs.append(f"{lvl} " + " ".join(str(x) for x in a)),
        }
        self.lua.execute(PRELUDE, self.lua.table_from(api))
        self.lua.execute((APP / "main.lua").read_text(encoding="utf-8"))
        self.advance(0)   # 启动时的载入分几次回调做完（设备上是开机后几毫秒内）

    # ---- 驱动 ----
    def advance(self, ms: int) -> None:
        end = self.now + ms
        while True:
            due = [(t[0], i) for i, t in self.timers.items() if t[0] <= end]
            if not due:
                break
            at, i = min(due)
            t = self.timers[i]
            self.now = max(self.now, at)
            if t[2] is None:
                del self.timers[i]
            else:
                t[0] = self.now + t[2]
            t[1]()
        self.now = end

    def press(self, ev, stop=False):
        self.cb["button"](ev, stop)

    def msg(self, d):
        self.cb["msg"](self.to_lua(d))

    def evs(self, kind=None):
        return [e for e in self.events if kind is None or e.get("ev") == kind]

    def kinds(self):
        return [x[1] for x in self.hid_log]


FILL = {"name": "填单", "mode": "once", "steps": [
    {"tap": "A", "mods": ["ctrl"]}, {"text": "hello world 1234567890 abc"}, {"wait": [300, 800]},
    {"repeat": 3, "steps": [{"tap": "tab", "label": "下一格"}]},
    {"moveto": [50, 50]}, {"click": "left", "n": 2}, {"wheel": -3}, {"down": "LSHIFT"},
    {"tap": "SLASH", "mods": ["shift"]}, {"up": "LSHIFT"}]}
LOOP = {"name": "循环", "mode": "loop", "steps": [{"tap": "F5", "label": "刷新"}, {"wait": 1000}]}


_VECTORS = json.loads((ROOT / "web/test/macro_vectors.json").read_text(encoding="utf-8"))["cases"]


@pytest.mark.parametrize("case", _VECTORS, ids=[c["name"] for c in _VECTORS])
def test_lua_vectors_same_verdict(case):
    """播放器 plan 检查（apps/macro/main.lua 的 prepare）与 web/test/macro_vectors.json 结论一致。"""
    s = Sim()
    s.msg({"cmd": "plan", "doc": json.dumps(case["doc"], ensure_ascii=False), "trace": 0})
    s.advance(2000)
    ev = s.evs("plan")
    assert ev, s.logs
    assert bool(ev[-1].get("ok")) == case["ok"], ev[-1].get("message")


def test_lua_no_macros():
    s = Sim()
    assert s.mon["title"] == "没有宏" and s.mon["state"] == "ready"
    s.press("click")
    assert s.evs("error") and not s.hid_log


def test_lua_once_runs_all_steps():
    s = Sim(fs={"填单.json": FILL})
    assert s.kv["cur"] == {"where": "fs", "name": "填单"}
    assert json.loads(s.fs["_current.json"]) == {"where": "fs", "name": "填单", "kind": "keyboard",
                                                 "slots": {"keyboard": {"where": "fs", "name": "填单"}}} and not s.logs[:-1]
    assert s.mon["title"] == "填单" and s.mon["mode"] == "单次" and s.mon["source"] == "设备"
    assert macro.expand_count(FILL) == 12
    s.press("click")
    assert s.evs("started")[0] == {"ev": "started", "name": "填单", "where": "fs", "mode": "once", "total": 12,
                                   "by": "boot"}
    s.advance(5000)
    log = s.hid_log
    assert s.kinds() == ["tap", "text", "text", "tap", "tap", "tap", "play", "click", "click", "wheel", "down", "tap",
                         "up"]
    assert log[0][2:] == ("A", ["ctrl"])
    assert log[1][2] + log[2][2] == "hello world 1234567890 abc" and len(log[1][2]) == 16
    gap = log[3][0] - log[2][0]                               # 等待从打字发完才开始算
    assert 300 + 2 * 10 * FRAME_MS <= gap <= 800 + 2 * 10 * FRAME_MS + 40
    recs = [struct.unpack("<HBBbb", log[6][2][i:i + 6]) for i in (0, 6)]
    x = recs[0][2] | recs[0][3] << 8
    y = recs[1][2] | recs[1][3] << 8
    assert recs[0][1] == 9 and recs[1][1] == 10 and x == y == 16384
    assert log[11][2:] == ("SLASH", ["shift"])                 # "?" = shift+SLASH（shift 已按住也照样带上）
    assert log[10][2:] == ("LSHIFT",) and log[12][2:] == ("LSHIFT",)
    labels = [e for e in s.evs("step")]
    assert [e["i"] for e in labels] == [4, 5, 6] and labels[0]["label"] == "下一格"
    done = s.evs("done")
    assert done and done[0]["steps"] == 12 and s.mon["state"] == "ready" and "跑完 12 步" in s.mon["line1"]


def test_lua_click_stops_and_resets():
    s = Sim(fs={"循环.json": LOOP})
    s.press("click")
    s.advance(3500)
    assert s.mon["state"] == "running" and s.mon["mode"] == "LOOP" and s.mon["line1"].startswith("第 4 轮")
    assert 0 < s.mon["progress"] <= 100
    s.press("click")
    st = s.evs("stopped")[0]
    assert st["why"] == "boot" and st["round"] == 4     # F5（约 16 ms）+ 等 1000 ms 一轮
    assert s.mon["state"] == "stopped" and s.hid_log[-1][1:] == ("up", "all")
    n = len(s.hid_log)
    s.advance(5000)
    assert len(s.hid_log) == n                                 # 停了就不再按
    s.press("click")                                           # 复位：从第 1 轮第 1 步重新开始
    s.advance(1)
    assert s.evs("started")[-1]["total"] == 2 and s.hid_log[-1][2] == "F5"
    assert s.mon["line1"].startswith("第 1 轮 · 第 1/2 步")


def test_lua_select_loads_across_callbacks():
    """选宏不在消息回调里一口气做完（读、解析、检查、写文件各占一次回调），大宏也不会撞 200 ms 回调时限。"""
    s = Sim(fs={"填单.json": FILL, "循环.json": LOOP})
    n = len(s.evs("selected"))
    s.msg({"cmd": "select", "name": "循环"})
    assert len(s.evs("selected")) == n and s.mon["line1"].startswith("正在载入 循环")   # 回调立即返回
    s.advance(0)
    assert s.evs("selected")[-1]["name"] == "循环" and json.loads(s.fs["_current.json"])["name"] == "循环"
    s.msg({"cmd": "select", "name": "填单"})                    # 连着选两个：只有最后一个生效
    s.msg({"cmd": "select", "name": "循环"})
    s.advance(0)
    assert [e["name"] for e in s.evs("selected")[-1:]] == ["循环"] and s.evs("selected")[-2]["name"] != "填单"


def test_lua_drag_stop_releases_held_button():
    """拖动画线中途停下：按住的鼠标键要松开（只松宏自己按住的）。"""
    drag = json.dumps({"name": "拖动", "mode": "once",
                       "steps": [{"moveto": [10, 10]}, {"press": "left"}, {"wait": 2000}, {"moveto": [20, 20]},
                                 {"release": "left"}]}, ensure_ascii=False)
    s = Sim(fs={"拖动.json": drag})
    s.press("click")
    s.advance(500)
    assert ("press", "left") in [x[1:] for x in s.hid_log]
    s.press("click")                                           # 停下
    assert s.evs("stopped")[0]["why"] == "boot"
    tail = [x[1:] for x in s.hid_log[-2:]]
    assert tail == [("up", "all"), ("release", "left")]
    n = len(s.hid_log)
    s.press("click")                                           # 再跑一遍到底：正常松开，跑完不再多松
    s.advance(3000)
    log = [x[1:] for x in s.hid_log[n:]]
    assert log.count(("press", "left")) == 1 and log.count(("release", "left")) == 1


def test_lua_estop_resets_and_ignores_rest_of_press():
    s = Sim(fs={"循环.json": LOOP})
    s.press("click")
    s.advance(100)
    s.locked = True                                            # 内核急停：清队列、暂停应用来源
    s.press("down", True)
    s.press("up", True)
    s.press("click", True)
    assert [e["why"] for e in s.evs("stopped")] == ["estop"] and len(s.evs("started")) == 1
    s.locked = False                                           # 人再按一下：内核先恢复应用来源再调回调
    s.press("click")
    assert len(s.evs("started")) == 2


def test_lua_double_switches_and_sd_cache():
    s = Sim(fs={"填单.json": FILL}, sd={"循环.json": LOOP, "kv.json": "{}", "x.txt": "no"})
    s.press("double")
    s.advance(0)                                              # 载入分几次回调做
    sel = s.evs("selected")[-1]
    assert sel["name"] == "循环" and sel["where"] == "sd" and sel["index"] == 2 and sel["count"] == 2
    assert s.kv["cur"] == {"where": "sd", "name": "循环"} and s.kv["sd_cache"]["name"] == "循环"
    assert s.mon["source"] == "TF 卡" and s.mon["title"] == "循环"
    s.press("double")
    s.advance(0)                                              # 载入分几次回调做
    assert s.evs("selected")[-1]["name"] == "填单"
    s.press("double")
    s.advance(0)                                              # 载入分几次回调做
    # 卡被拔了：重启应用，当前宏用缓存照样能跑
    s2 = Sim(fs={"填单.json": FILL}, kv=s.kv, card=False)
    assert s2.mon["title"] == "循环" and s2.mon["state"] == "ready"
    s2.press("click")
    s2.advance(10)
    assert s2.hid_log and s2.hid_log[0][2] == "F5"


def test_lua_messages():
    s = Sim(fs={"填单.json": FILL, "循环.json": LOOP})
    assert s.kv["cur"]["name"] == "填单"                       # 没有当前宏：按名字（UTF-8 字节序）排第一个
    s.msg({"cmd": "select", "name": "填单"})
    s.advance(0)                                              # 载入分几次回调做
    assert s.evs("selected")[-1] == {"ev": "selected", "name": "填单", "where": "fs", "kind": "keyboard", "mode": "once",
                                     "total": 12, "by": "host"}
    s.msg({"cmd": "select", "name": "没有"})
    s.advance(0)                                              # 载入分几次回调做
    assert "读不到" in s.evs("error")[-1]["message"] and s.kv["cur"]["name"] == "填单"
    # 试跑：不改当前宏，loop 的也只跑一轮
    s.msg({"cmd": "run", "name": "循环"})
    s.advance(0)                                              # 载入分几次回调做
    st = s.evs("started")[-1]
    assert st["trial"] is True and st["mode"] == "once" and s.mon["mode"] == "试跑"
    s.msg({"cmd": "run"})
    assert s.evs("started")[-1]["already"] is True
    s.advance(3000)
    assert s.evs("done")[-1]["trial"] is True and s.kv["cur"]["name"] == "填单"
    assert [x[2] for x in s.hid_log if x[1] == "tap"] == ["F5"]
    s.msg({"cmd": "run"})
    assert s.evs("started")[-1]["name"] == "填单"
    s.msg({"cmd": "stop"})
    assert s.evs("stopped")[-1]["why"] == "host"
    s.msg({"cmd": "stop"})
    assert s.evs("stopped")[-1].get("idle") is True
    s.fs["填单.json"] = json.dumps({**FILL, "mode": "loop"})
    s.msg({"cmd": "reload"})
    s.advance(0)                                              # 载入分几次回调做
    assert s.evs("selected")[-1]["reload"] is True and s.mon["mode"] == "LOOP"
    s.msg({"cmd": "dance"})
    assert "不认识的命令" in s.evs("error")[-1]["message"]
    s.msg("hi")
    assert "cmd" in s.evs("error")[-1]["message"]


def test_lua_bad_macros():
    bad_key = {"steps": [{"tap": "A"}, {"repeat": 2, "steps": [{"tap": "F25"}]}]}
    s = Sim(fs={"坏.json": bad_key})
    assert s.mon["state"] == "error" and "steps[1].steps[0]：未知键名 F25" in s.mon["line1"]
    s.press("click")
    assert s.evs("error") and not s.hid_log
    # 鼠标键名不对：载入时就查出来（检查管到每个字段），一个键都不按
    s = Sim(fs={"a.json": {"steps": [{"tap": "A"}, {"click": "foo"}, {"tap": "B"}]}})
    assert s.mon["state"] == "error" and "steps[1]" in s.mon["line1"]
    s.press("click")
    s.advance(1000)
    assert s.evs("error") and not s.hid_log
    # 不认识的步骤：载入时就报
    s = Sim(fs={"b.json": {"steps": [{"jump": 1}]}})
    assert "steps[0]：不认识的步骤" in s.mon["line1"]
    # 写成 key：报出来并说改成什么，不猜
    s = Sim(fs={"c.json": {"steps": [{"key": "a"}]}})
    assert s.mon["state"] == "error" and "steps[0]：key 改成 tap + mods" in s.mon["line1"]
    # 带版本字段 v：载入时就报，一个键都不按
    s = Sim(fs={"d.json": {"v": 2, "steps": [{"tap": "A"}]}})
    assert s.mon["state"] == "error" and "删掉顶层的 v" in s.mon["line1"]
    s.press("click")
    s.advance(1000)
    assert not s.hid_log


def test_lua_more_steps():
    """media、按住带 mods、up all、hwheel；名字不分大小写（播放器规范成接口的写法）。"""
    d = {"name": "新步骤", "steps": [{"media": "VOLUME_UP"}, {"down": "a", "mods": ["CTRL"]}, {"up": "ALL"},
                                            {"hwheel": 2}, {"tap": "s", "mods": ["Ctrl", "shift"]},
                                            {"click": "Right"}]}
    s = Sim(fs={"新步骤.json": d})
    assert s.mon["state"] == "ready", s.mon
    s.press("click")
    s.advance(2000)
    assert s.evs("done"), s.evs()
    log = [x[1:] for x in s.hid_log]
    assert [x[0] for x in log] == ["media", "down", "up", "play", "tap", "click"]
    assert log[0] == ("media", "volume_up") and log[1] == ("down", "A", ["ctrl"]) and log[2] == ("up", "all")
    assert log[4] == ("tap", "S", ["ctrl", "shift"]) and log[5][:2] == ("click", "right")


def test_lua_not_ready_and_locked():
    s = Sim(fs={"填单.json": FILL}, ready=False)
    s.press("click")
    assert "HID 没就绪" in s.evs("error")[-1]["message"] and s.mon["state"] == "error"
    s = Sim(fs={"填单.json": FILL})
    s.press("click")
    s.locked = True
    s.advance(1000)
    assert "hid 已上锁" in s.evs("error")[-1]["message"]


def test_lua_current_file_and_listing():
    # _current.json 写得进（fs 名字只拒绝 . 开头）；它与 kv.json、. 开头的都不算宏
    s = Sim(fs={"填单.json": FILL, "_old.json": LOOP, ".x.json": LOOP, "kv.json": "{}"})
    assert json.loads(s.fs["_current.json"])["name"] == "填单"
    s.press("double")
    s.advance(0)                                              # 载入分几次回调做
    assert s.evs("selected")[-1]["count"] == 1 and s.evs("selected")[-1]["name"] == "填单"
    # 写失败（模拟老规则）只记一条警告，kv 的 cur 照存
    s = Sim(fs={"填单.json": FILL}, deny_prefix="_")
    assert "_current.json" not in s.fs and s.kv["cur"]["name"] == "填单"
    s.advance(1000)                                            # 先隔 200 ms 重试 3 次，都失败才记警告
    assert sum("_current.json" in x for x in s.logs) == 1


def test_lua_long_names_kept_whole():
    # 宏名上限 48 字节整个交给屏幕（名字、大字放不下由屏幕循环滚动），不在播放器里截断
    name = "一二三四五六七八九十一二三四五六"                     # 48 字节
    s = Sim(fs={name + ".json": {"steps": [{"tap": "A", "label": "一二三四五六七八"}]}})
    assert s.mon["name"] == name and s.mon["title"] == name
    s.press("click")
    s.advance(1)
    assert s.mon["line2"] == "一二三四五六七八"


# ---- 手柄宏（kind gamepad，USB 模式 xinput；docs/pad-actions.md） ----
GAMEPAD = {"name": "连招", "kind": "gamepad", "steps": [
    {"btn": "a", "dur": 80, "label": "起手"}, {"trigger": "rt", "value": 1}, {"stick": "left", "x": 1, "y": 0, "dur": 32},
    {"btn_down": "LB"}, {"btn_up": "lb"}, {"wait": 400}, {"neutral": True}]}
KB = {"name": "保存", "steps": [{"tap": "S", "mods": ["ctrl"]}]}


def _pad_recs(s):
    """假 hid 收到的全部手柄记录（按入队先后接起来）。"""
    return [r for x in s.hid_log if x[1] == "play" for r in hidtl.decode(x[2])]


def test_lua_gamepad_macro_plays_expanded_records():
    s = Sim(fs={"连招.json": GAMEPAD}, usb="xinput")
    assert s.kv["cur_pad"]["name"] == "连招" and "cur" not in s.kv   # 手柄宏记在 cur_pad，不占键盘宏的 cur
    s.msg({"cmd": "run"})
    s.advance(1500)
    want = hidtl.from_pad_actions(GAMEPAD["steps"], macro=True)
    assert _pad_recs(s) == want                       # 播放器发出去的就是主机展开的那一串（分几次入队，接起来相同）
    plays = [x for x in s.hid_log if x[1] == "play"]
    assert plays[0][0] == 0                                                 # 一开始就把提前量以内的都发了
    done = s.evs("done")[-1]
    assert done["sent_keys"] == 7 and 480 <= done["ms"] <= 600             # 7 个动作组（按下 / 松开各算一个），一轮 512 ms
    assert s.evs("step")[0]["label"] == "起手"
    assert not any(x[1] in ("tap", "down", "up") for x in s.hid_log)


def test_lua_gamepad_loop_rounds_are_continuous():
    doc = {"kind": "gamepad", "mode": "loop", "steps": [{"btn": "a", "dur": 100}, {"wait": 100}]}
    s = Sim(fs={"点.json": doc}, usb="xinput")
    s.msg({"cmd": "run", "rounds": 3})
    s.advance(1000)
    recs = _pad_recs(s)
    assert recs == hidtl.from_pad_actions(doc["steps"], macro=True) * 3     # 三轮首尾相接：一轮末尾的 NOP 接下一轮
    assert sum(r.dt for r in recs) == 600 and s.evs("done")[-1]["rounds"] == 3
    # 每条记录都在它的时刻之前入队（跨过轮与轮的交界也一样）：队列空了再来的记录设备只能从「现在」排起，
    # 轮与轮之间会停一下（12-09 真机回读到约 100 ms）
    t = 0
    for at, kind, data in [x for x in s.hid_log if x[1] == "play"]:
        for r in hidtl.decode(data):
            t += r.dt
            assert at <= t, (at, t)
    done = s.evs("done")[-1]
    assert done["sent_keys"] == 6 and 590 <= done["ms"] <= 700


def test_lua_gamepad_long_macro_is_sent_in_pieces_ahead_of_time():
    doc = {"kind": "gamepad", "steps": [{"repeat": 120, "steps": [{"btn": "a", "dur": 50}, {"wait": 50}]}]}
    s = Sim(fs={"长.json": doc}, usb="xinput")
    s.msg({"cmd": "run"})
    s.advance(12500)
    plays = [x for x in s.hid_log if x[1] == "play"]
    assert len(plays) > 10 and plays[-1][0] > 6000                          # 边走边发，不是一次全入队
    t = 0
    for at, _kind, data in plays:
        for r in hidtl.decode(data):
            t += r.dt
            assert t - 5100 <= at <= t, (at, t)                             # 每条都在自己的时刻之前、且不早过提前量
    assert _pad_recs(s) == hidtl.from_pad_actions(doc["steps"], macro=True)
    assert s.evs("done")[-1]["sent_keys"] == 240


def test_lua_gamepad_stop_clears_and_centres():
    doc = {"kind": "gamepad", "steps": [{"btn_down": "a"}, {"circle": "right", "turns": 4, "dur": 4000}, {"btn_up": "a"}]}
    s = Sim(fs={"转.json": doc}, usb="xinput")
    s.msg({"cmd": "run"})
    s.advance(300)
    s.msg({"cmd": "stop"})
    s.advance(50)
    tail = [x for x in s.hid_log if x[0] >= 300]
    assert tail[0][1] == "clear"                                            # 先清掉自己排着的
    assert hidtl.decode(tail[1][2])[0].op == hidtl.OP_RELEASE_ALL           # 再回中
    st = s.evs("stopped")[-1]
    assert st["why"] == "host" and st["sent_keys"] == 2                     # 按下 A、开始转圈：两个动作已到点
    assert not any(x[1] == "up" for x in s.hid_log)


def test_lua_gamepad_until_runs_until_stopped():
    doc = {"kind": "gamepad", "steps": [{"stick": "left", "dir": "up"}, {"mash": "a", "dur": "until"}]}
    s = Sim(fs={"跑.json": doc}, usb="xinput")
    s.msg({"cmd": "run"})
    s.advance(3000)
    assert not s.evs("done") and s.mon["state"] == "running" and "一直做下去" in s.mon["line2"]
    s.msg({"cmd": "stop"})
    s.advance(50)
    assert s.evs("stopped")[-1]["sent_keys"] == 2


def test_lua_kind_must_match_usb_mode():
    s = Sim(fs={"连招.json": GAMEPAD}, usb="hid")      # 键盘鼠标模式里只有一个手柄宏：不当成当前宏
    assert not s.evs("selected")
    s.msg({"cmd": "run", "name": "连招"})
    s.advance(100)
    err = s.evs("error")[-1]
    assert "手柄宏" in err["message"] and not s.hid_log
    s2 = Sim(fs={"保存.json": KB}, usb="xinput")
    s2.msg({"cmd": "run", "name": "保存"})
    s2.advance(100)
    assert "键盘宏" in s2.evs("error")[-1]["message"] and not s2.hid_log


def test_lua_double_click_cycles_only_same_kind():
    fs = {"a 保存.json": KB, "b 连招.json": GAMEPAD, "c 撤销.json": {"steps": [{"tap": "Z", "mods": ["ctrl"]}]},
          "d 跳.json": {"kind": "gamepad", "steps": [{"btn": "a"}]}}
    s = Sim(fs=fs, usb="xinput")
    s.advance(0)
    assert s.kv["cur_pad"]["name"] == "b 连招"       # 上次没有当前宏：同种的第一个
    s.press("double")
    s.advance(0)
    assert s.kv["cur_pad"]["name"] == "d 跳"
    s.press("double")
    s.advance(0)
    assert s.kv["cur_pad"]["name"] == "b 连招"       # 绕回来，跳过两个键盘宏
    k = Sim(fs=fs, usb="hid")
    k.advance(0)
    k.press("double")
    k.advance(0)
    assert k.kv["cur"]["name"] == "c 撤销"


def test_lua_current_macro_is_kept_per_kind():
    # 两种模式各记各的当前宏：切到手柄模式选了手柄宏，回到键盘鼠标模式还是原来那个键盘宏
    fs = {"a 保存.json": KB, "b 连招.json": GAMEPAD, "c 撤销.json": {"steps": [{"tap": "Z", "mods": ["ctrl"]}]},
          "d 跳.json": {"kind": "gamepad", "steps": [{"btn": "a"}]}}
    k = Sim(fs=fs, usb="hid")
    k.msg({"cmd": "select", "name": "c 撤销"})
    k.advance(50)
    assert k.kv["cur"]["name"] == "c 撤销"
    p = Sim(fs=dict(k.fs), kv=dict(k.kv), usb="xinput")          # 切到手柄模式重启
    p.advance(50)
    cur = json.loads(p.fs["_current.json"])
    assert (cur["name"], cur["kind"]) == ("b 连招", "gamepad")    # 手柄模式没选过：同种的第一个
    assert cur["slots"] == {"keyboard": {"where": "fs", "name": "c 撤销"}, "gamepad": {"where": "fs", "name": "b 连招"}}
    p.msg({"cmd": "select", "name": "d 跳"})
    p.advance(50)
    assert p.kv["cur_pad"]["name"] == "d 跳" and p.kv["cur"]["name"] == "c 撤销"
    k2 = Sim(fs=dict(p.fs), kv=dict(p.kv), usb="hid")            # 切回键盘鼠标模式
    k2.advance(50)
    cur = json.loads(k2.fs["_current.json"])
    assert (cur["name"], cur["kind"]) == ("c 撤销", "keyboard") and cur["slots"]["gamepad"]["name"] == "d 跳"
    assert k2.mon["title"] == "c 撤销"


def test_lua_select_rejects_other_kind_and_none_of_this_kind():
    s = Sim(fs={"保存.json": KB, "连招.json": GAMEPAD}, usb="hid")
    s.advance(50)
    s.msg({"cmd": "select", "name": "连招"})                       # 手柄宏不能当键盘鼠标模式的当前宏
    s.advance(50)
    err = s.evs("error")[-1]
    assert "手柄宏" in err["message"] and err["kind"] == "gamepad" and s.kv["cur"]["name"] == "保存"
    assert json.loads(s.fs["_current.json"])["name"] == "保存" and "cur_pad" not in s.kv
    # 这个模式一个同种的宏都没有：没有当前宏，_current.json 不带 name，另一种记着的还在
    n = Sim(fs={"保存.json": KB}, kv={"cur": {"where": "fs", "name": "保存"}}, usb="xinput")
    n.advance(50)
    cur = json.loads(n.fs["_current.json"])
    assert "name" not in cur and cur["kind"] == "gamepad" and cur["slots"] == {"keyboard": {"where": "fs", "name": "保存"}}
    assert "没有手柄宏" in n.mon["line1"] and n.kv["cur"]["name"] == "保存"
    n.press("click")
    n.advance(50)
    assert not n.hid_log and "没有宏" in n.evs("error")[-1]["message"]


def test_lua_gamepad_plan_and_errors():
    s = Sim(fs={"连招.json": GAMEPAD}, usb="xinput")
    s.msg({"cmd": "plan", "name": "连招", "trace": 5})
    s.advance(50)
    ev = s.evs("plan")[-1]
    assert ev["ok"] and ev["kind"] == "gamepad" and ev["total"] == 7 and ev["est_ms"] == 512
    assert ev["trace"][0] == "0 ms  a  按下" and "left  ramp 到 32767, 0 用 32" in ev["trace"][3]
    s.msg({"cmd": "plan", "doc": {"kind": "gamepad", "steps": [{"btn": "a", "ms": 60}]}})
    s.advance(50)
    bad = s.evs("plan")[-1]
    assert bad["ok"] is False and "ms" in bad["message"]
    s.msg({"cmd": "plan", "doc": {"steps": [{"btn": "a"}]}})
    s.advance(50)
    assert "键盘宏里不能有手柄步骤" in s.evs("plan")[-1]["message"]
