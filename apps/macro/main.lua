-- 宏播放器：播宏 JSON（docs/web.md 第 7 节、web/spec/macro.schema.json；检查结论同 web/src/core/macro-format.js
-- 与主机 host/stick/macro.py）。不认识的写法（顶层 v、key / type / scroll 步骤）载入时报错，不自动改。
-- 宏文件：/fs/data/macro/<宏名>.json（fs.*）与卡上 /sd/stick/data/macro/<宏名>.json（sd.*）；文件名就是宏名。
-- BOOT：单击 = 运行（once 跑一遍、loop 开）；运行中单击 = 停止并复位；双击 = 换下一个宏；急停的那一按 = 停止并复位。
-- 急停后应用按键暂停（hid.paused()）：屏幕提示长按 BOOT 恢复（内核在单击、双击、长按时都会恢复，但单击同时运行当前宏）。
-- 主机 / 网页：POST /v1/apps/msg 的 data = {"cmd":"select"|"run"|"stop"|"reload"|"plan", ...}；状态看 /v1/monitor，事件看 /v1/apps/events。
-- run 可带 rounds（1–20）：跑这么多轮后停（loop 宏试跑用；once 宏就跑 rounds 遍）。
-- done / stopped / error 事件带 sent_keys：本次运行（从 started 起）实际发出的 HID 动作数，口径：
--   tap down up media move moveto click（n 次算 n）press release wheel hwheel 各算 1，text 每个字符算 1；wait 不算，
--   停止时播放器补发的松开（up all、release）不算；一步的动作等 HID 队列发空才计入，被急停清掉的不算。
-- 执行方式：逐步发 hid.*，等队列空了再走下一步；等待用定时器（不占 HID 队列），所以停止最多晚一步（打字按 16 字符一批）。
-- plan：只载入、检查，再用假的 hid 走前几步，报步数、估计用时、每步会调的 hid.*（不发 HID）。

local REC = "<I2BBbb"                    -- 时间线记录：dt, op, a, b, c（docs/lua.md 5.9）
local OP_WHEEL, OP_ABS_X, OP_MOVETO, ABS_MAX = 6, 9, 10, 32767
local OP_RELEASE_ALL = 7
-- 手柄宏（USB 模式 xinput，docs/pad-actions.md）：步骤就是手柄动作，pad.lua 把整轮展开成时间线的手柄记录
--（规则同主机 hidtl.from_pad_actions，对照样例逐字节相同）；设备上的手柄引擎按时刻执行，这里边算边发。
local pad = require("pad")
-- 手柄记录最多提前这么久入队（不到这么长的宏一开始就整个入队）。要比 Lua 回调可能被拖住的时间长得多：
-- 记录晚到，设备只能从「现在」排起，循环宏的轮与轮之间就会停一下。12-09 真机：监视页开着、手柄引擎在出报告时
-- Lua 任务几乎拿不到处理器（界面任务优先级在它上面、同一个核）——4 秒里回调只跑了 9 次，最长隔 2.7 秒，
-- 一次 hid.play 最长 2 秒；提前 250 ms / 1.5 秒时轮与轮之间随机停 20–150 ms。
-- 提前多少不影响停下：停下时 hid.clear 立即清掉还没执行的
local PAD_LEAD_MS = 5000
local PAD_SHOW_MS = 1000                 -- 运行中屏幕最多这么久画一次（名称、轮次变得再快也不多画，step 事件照发）
local PAD_TICK_MS = 40                   -- 多久补一次货、刷新一次进度
local REL_ALL = string.pack(REC, 0, OP_RELEASE_ALL, 0, 0, 0)   -- 时间线 RELEASE_ALL：xinput 模式里是手柄回中
local usb = hid.usb or function() return "hid" end      -- 这次开机的 USB 模式（内核 0.1.2 之后才有）
local function want_kind() return usb() == "xinput" and "gamepad" or "keyboard" end
local POLL_MS = 10                       -- 等 HID 队列空的查询间隔
local TYPE_CHUNK = 16                    -- 打字每批入队的字符数（hid.text 一次最多 256）
local FILE_MAX = 16 * 1024
local DEPTH_MAX = 4                      -- repeat 最多嵌套层数
local OBJ_MAX = 500                      -- 步骤对象（展开前，含 repeat 本身）最多个数
local TEXT_MAX, WAIT_MAX, LABEL_MAX = 1000, 600000, 24
local NAME_MAX, NOTE_MAX = 48, 1000       -- 宏名、说明的字节数上限（UTF-8）
local CURRENT = "_current.json"          -- 当前宏 {"where","name"}，给主机与网页读（kv 的 cur 是备份）

-- 系统界面语言（sys.lang，内核 0.1.0 之后才有；没有就按中文）与应用来源暂停（hid.paused，同上，没有就当没暂停）
local lang = sys.lang or function() return "zh" end
local paused = hid.paused or function() return false end
local function L(zh, en) return lang() == "en" and en or zh end
local function resume_hint() return L("长按 BOOT 恢复", "Hold BOOT to resume") end

local function set(s)
  local t = {}
  for w in s:gmatch("%S+") do t[w] = true end
  return t
end

-- ---- 名字表（同 web/spec/macro.schema.json：标准 87 键、修饰名、鼠标键、多媒体键；都不分大小写） ----
local KEYS87 = set("ESC BACKSPACE TAB SPACE ENTER MINUS EQUAL LBRACKET RBRACKET BACKSLASH SEMICOLON QUOTE GRAVE " ..
                   "COMMA PERIOD SLASH CAPSLOCK PRINTSCREEN SCROLLLOCK PAUSE INSERT HOME PGUP DELETE END PGDN RIGHT " ..
                   "LEFT DOWN UP LCTRL LSHIFT LALT LGUI RCTRL RSHIFT RALT RGUI MENU")
for c in ("ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"):gmatch(".") do KEYS87[c] = true end
for i = 1, 12 do KEYS87["F" .. i] = true end
local MODS = set("ctrl shift alt gui rctrl rshift ralt rgui")
local BUTTONS = set("left right middle back forward")
local MEDIA = set("volume_up volume_down mute play_pause next prev stop brightness_up brightness_down")
local TOP = set("name kind fps deadzone mode author rev note steps")   -- 顶层只认这些字段（v 另外给改法；fps、deadzone 只用于手柄宏）
local AUTHORS = set("blocks agent hand")
-- 手柄宏的步骤（只为键盘宏里写了它们时报错；手柄宏整个交给 pad.lua 查）
local PAD_KINDS = set("btn btn_down btn_up mash trigger stick flick motion circle wave path neutral together")

-- 每种步骤除了自己的字段还能带什么（别的字段一律不认，同结构 additionalProperties: false）
local KINDS = {"tap", "down", "up", "text", "media", "moveto", "move", "click", "press", "release", "wheel", "hwheel",
               "wait", "repeat"}
local EXTRA = {tap = set("mods label"), down = set("mods label"), click = set("n label"), ["repeat"] = set("steps label")}
local LABEL_ONLY = set("label")
for _, k in ipairs(KINDS) do EXTRA[k] = EXTRA[k] or LABEL_ONLY end


-- 不认识的步骤键 → 该写成什么（只用来报错，不自动改）
local RENAMED = {key = "tap + mods", type = "text", scroll = "wheel"}

-- ---- 检查步骤（就地规范化：键名大写，修饰名 / 鼠标键 / 多媒体键小写，"all" 小写，空 mods 去掉） ----
local function kind(s)
  if type(s) ~= "table" then return nil end
  for _, k in ipairs(KINDS) do
    if s[k] ~= nil then return k end
  end
end

local function int_in(v, lo, hi) return math.type(v) == "integer" and v >= lo and v <= hi end
local function pair(v)                   -- 恰好两个元素的数组
  if type(v) ~= "table" or v[1] == nil or v[2] == nil then return false end
  local n = 0
  for _ in pairs(v) do n = n + 1 end
  return n == 2
end
local function key_name(v) return type(v) == "string" and KEYS87[v:upper()] and v:upper() or nil end
local function lname(v, tbl) return type(v) == "string" and tbl[v:lower()] and v:lower() or nil end

local function check_mods(s)
  local m = s.mods
  if m == nil then return true end
  if type(m) ~= "table" or getmetatable(m) == json.object or #m > 8 then   -- {} 是空对象，不是数组
    return nil, "mods 要是修饰名数组（最多 8 个）"
  end
  local n, seen = 0, {}
  for _ in pairs(m) do n = n + 1 end
  if n ~= #m then return nil, "mods 要是数组" end
  for i, x in ipairs(m) do
    local l = lname(x, MODS)
    if not l then return nil, "未知修饰名 " .. tostring(x) end
    if seen[l] then return nil, "修饰键重复了：" .. l end
    seen[l], m[i] = true, l
  end
  if #m == 0 then s.mods = nil end
  return true
end

local function check_wait(v)
  if math.type(v) == "integer" then
    return v >= 0 and v <= WAIT_MAX or nil, "wait 要是 0–600000 的整数毫秒"
  end
  if not pair(v) or not int_in(v[1], 0, WAIT_MAX) or not int_in(v[2], 0, WAIT_MAX) then
    return nil, "wait 要是 0–600000 的整数毫秒，或 [最小, 最大]"
  end
  if v[1] > v[2] then return nil, "等待区间要先小后大" end
  return true
end

-- 一步（不含 repeat）：成功返回 true，坏了返回 nil, 原因
local function check_leaf(k, s)
  local v = s[k]
  if k == "tap" or k == "down" then
    local key = key_name(v)
    if not key then return nil, "未知键名 " .. tostring(v) .. "（只认标准 87 键）" end
    s[k] = key
    return check_mods(s)
  elseif k == "up" then
    if type(v) == "string" and v:lower() == "all" then s.up = "all" return true end
    local key = key_name(v)
    if not key then return nil, "未知键名 " .. tostring(v) .. "（只认标准 87 键或 all）" end
    s.up = key
  elseif k == "text" then
    if type(v) ~= "string" or #v < 1 or #v > TEXT_MAX or v:find("[^\t\n -~]") then
      return nil, "text 要是 1–1000 个 ASCII 可打印字符（可含 \\n \\t）"
    end
  elseif k == "media" then
    local l = lname(v, MEDIA)
    if not l then return nil, "未知多媒体键 " .. tostring(v) end
    s.media = l
  elseif k == "move" then
    if not pair(v) or not int_in(v[1], -2000, 2000) or not int_in(v[2], -2000, 2000) then
      return nil, "move 要是 [dx, dy]，各为 ±2000 以内的整数"
    end
  elseif k == "moveto" then
    if not pair(v) or type(v[1]) ~= "number" or type(v[2]) ~= "number"
        or v[1] < 0 or v[1] > 100 or v[2] < 0 or v[2] > 100 then
      return nil, "moveto 要是 [x%, y%]，各为 0–100"
    end
  elseif k == "click" or k == "press" or k == "release" then
    local b = lname(v, BUTTONS)
    if not b then return nil, k .. " 要写鼠标键名 left / right / middle / back / forward" end
    s[k] = b
    if k == "click" and s.n ~= nil and not int_in(s.n, 1, 10) then return nil, "click 的 n 要是 1–10 的整数" end
  elseif k == "wheel" or k == "hwheel" then
    if not int_in(v, -127, 127) or v == 0 then return nil, k .. " 要是 ±127 以内、不为 0 的整数" end
  elseif k == "wait" then
    return check_wait(v)
  end
  return true
end

-- 检查步骤数组；返回展开后一轮的步数与估计用时（毫秒），坏了返回 nil, "steps[3].steps[0]：原因"（下标从 0 起，同主机）
-- st.objs 累计步骤对象个数。用时粗估同 macro-format.js estimateMs：等待取中值、打字每字 30 ms、其它每步 20 ms
local function check(steps, depth, path, st, yield)
  if type(steps) ~= "table" or #steps == 0 then return nil, path .. "：要是非空数组" end
  local n, ms = 0, 0
  for i, s in ipairs(steps) do
    if yield then yield() end
    st.objs = st.objs + 1
    if st.objs > OBJ_MAX then return nil, "步骤对象超过 " .. OBJ_MAX .. " 个（repeat 本身也算）" end
    local p = path .. "[" .. (i - 1) .. "]"
    local k = kind(s)
    if not k then
      if type(s) == "table" then
        for f in pairs(s) do
          if PAD_KINDS[f] then return nil, p .. "：键盘宏里不能有手柄步骤 " .. f .. "（手柄宏顶层写 \"kind\":\"gamepad\"）" end
        end
      end
      local old = type(s) == "table" and (s.key ~= nil and "key" or s.type ~= nil and "type" or s.scroll ~= nil and "scroll")
      if old then return nil, p .. "：" .. old .. " 改成 " .. RENAMED[old] end
      return nil, p .. "：不认识的步骤"
    end
    local extra = EXTRA[k]
    for f in pairs(s) do
      if f ~= k and not extra[f] then
        return nil, p .. "：" .. (kind({[f] = true}) and "一步只写一种动作（" .. k .. " 与 " .. f .. "）"
                                     or "不认识的字段 " .. tostring(f))
      end
    end
    local lb = s.label
    if lb ~= nil and (type(lb) ~= "string" or #lb > LABEL_MAX) then
      return nil, p .. "：label 要是字符串，最多 " .. LABEL_MAX .. " 字节"
    end
    if k == "repeat" then
      local r = s["repeat"]
      if not int_in(r, 1, 1000) then return nil, p .. "：repeat 要是 1–1000 的整数" end
      if depth >= DEPTH_MAX then return nil, p .. "：repeat 最多嵌套 " .. DEPTH_MAX .. " 层" end
      local sub, sub_ms = check(s.steps, depth + 1, p .. ".steps", st, yield)
      if not sub then return nil, sub_ms end
      n, ms = n + r * sub, ms + r * sub_ms
    else
      local ok, err = check_leaf(k, s)
      if not ok then return nil, p .. "：" .. err end
      n = n + 1
      local v = s[k]
      if k == "wait" then ms = ms + (type(v) == "table" and (v[1] + v[2]) // 2 or v)
      elseif k == "text" then ms = ms + 30 * #v
      else ms = ms + 20 * (s.n or 1) end
    end
  end
  return n, ms
end

-- ---- 屏幕（监视页右边） ----
local function cut(s, n)                 -- 按 UTF-8 字节截断，不切开汉字
  s = tostring(s or "")
  if #s <= n then return s end
  local i = n
  while i > 0 and ((s:byte(i + 1) or 0) & 0xC0) == 0x80 do i = i - 1 end
  return s:sub(1, i)
end

local cur = nil      -- 当前宏 {where, name, doc, mode, total, est, text?}；读不了时 {where, name, err}
local run = nil      -- 正在跑 {m, trial, mode, stack, i, round, t, typing, t0, held, hid}
local warned = false

local function src(where) return where == "sd" and "TF 卡" or "设备" end

-- 最近一屏里有跟着暂停状态变的提示（t.hint：没暂停时的第二行，暂停时换成「长按 BOOT 恢复」；
-- t.resume_idle：暂停才出的报错屏，恢复后回空闲页）。急停、恢复都不经应用，定时看 hid.paused() 变了就重画
local watch, watch_paused = nil, false

local function show(t)
  local m = t.m or cur
  local line2 = t.line2
  if t.hint or t.resume_idle then
    watch, watch_paused = t, paused()
    if t.hint then line2 = watch_paused and resume_hint() or t.hint end
  else
    watch = nil
  end
  monitor.set{name = cut(m and m.name or "宏播放器", 48),   -- 名字、大字放不下屏幕会滚动，不用省略
              mode = t.badge or (m and m.mode == "loop" and "LOOP") or (m and "单次") or "",
              source = m and src(m.where) or "", state = t.state or "ready",
              title = t.title and cut(t.title, 48) or nil,
              line1 = cut(t.line1, 48), line2 = cut(line2, 48), progress = t.progress}
end

local function show_idle(line1)
  if not cur then
    show{title = "没有宏", line1 = line1 or "stick macro put <文件>", line2 = "或在网页上新建"}
  elseif cur.err then
    show{state = "error", title = "宏有错", line1 = cur.err, line2 = "改好后 reload，或双击换下一个"}
  else
    show{title = cur.name, line1 = line1 or (cur.total .. " 步 · " .. src(cur.where)),
         hint = "单击运行 · 双击切换"}
  end
end

-- 暂停状态变了（急停、长按恢复、主机急停）就重画最近那一屏；运行中不管（下一步会报 locked）
local function refresh()
  if run or not watch then return end
  local p = paused()
  if p == watch_paused then return end
  if watch.resume_idle and not p then show_idle() else show(watch) end
end

-- ---- 宏文件 ----
local function read_file(where, name)
  local fname = name .. ".json"
  local ok, s, why
  if where == "sd" then ok, s, why = pcall(sd.read, fname) else ok, s, why = pcall(fs.read, fname) end
  if not ok then return nil, tostring(s) end
  if not s then return nil, why or "not_found" end
  return s
end

-- 加载（读文件、解析 JSON、检查步骤）放进协程，分好几次回调做完：每段之间让出一次，检查时每 SLICE_MS 毫秒再让出。
-- 200 ms 回调时限按墙钟算，Lua 任务优先级低，HTTP 忙时一次 30 ms 的活也可能拖过 200 ms，整个应用进 error（12-01 实测：
-- 271 步的宏在网页轮询时选不上、播放器出错）。分小段后哪段都离时限很远。
local SLICE_MS = 20

local function slicer()
  local t0 = sys.uptime_ms()
  return function()
    if sys.uptime_ms() - t0 >= SLICE_MS then coroutine.yield(); t0 = sys.uptime_ms() end
  end
end

local function load_read(where, name)
  local s, err = read_file(where, name)
  local cached = false
  if not s and where == "sd" and err ~= "not_found" then   -- 卡被拔、读卡出错：用选它时存在 kv 里的副本
    local c = kv.get("sd_cache")
    if type(c) == "table" and c.name == name and type(c.text) == "string" then s, cached = c.text, true end
  end
  if not s then return nil, src(where) .. "上读不到 " .. name .. "（" .. tostring(err) .. "）" end
  return s, cached
end

-- 宏名（同主机 macro.check_name、网页 nameError）：1–48 字节，不以 . _ 或空格开头、不以空格结尾，
-- 不含 / \ : * ? " < > | 与控制字符，不能叫 kv（大小写只按 ASCII 算）
local function name_error(n)
  if type(n) ~= "string" or #n == 0 then return "宏名要是非空字符串" end
  if #n > NAME_MAX then return "宏名最长 " .. NAME_MAX .. " 字节（UTF-8），现在 " .. #n end
  if n:find("^[._ ]") then return "宏名不能以 . _ 或空格开头" end
  if n:find(" $") then return "宏名不能以空格结尾" end
  local bad = n:match('[/\\:%*%?"<>|%c]')
  if bad then return "宏名不能含 " .. string.format("%q", bad) end
  if n:lower() == "kv" then return "宏名不能叫 kv" end
end

-- 已解析的文档 → {doc, mode, total, est, objs}。在协程里调。顶层检查同主机 macro.check、网页 macro-format.js
local function prepare(doc, name)
  if type(doc) ~= "table" then return nil, name .. " 不是 JSON 对象" end
  if doc.v ~= nil then return nil, name .. "：删掉顶层的 v（宏 JSON 不带版本字段）" end
  for k in pairs(doc) do
    if not TOP[k] then return nil, name .. "：多余字段 " .. tostring(k) .. "（只认 name kind fps deadzone mode author rev note steps）" end
  end
  local mkind = doc.kind
  if mkind == nil then mkind = "keyboard" end
  if mkind ~= "keyboard" and mkind ~= "gamepad" then return nil, name .. "：kind 只认 keyboard / gamepad" end
  if doc.name ~= nil then
    local why = name_error(doc.name)
    if why then return nil, name .. "：name：" .. why end
  end
  local mode = doc.mode
  if mode == nil then mode = "once" end
  if mode ~= "once" and mode ~= "loop" then return nil, name .. "：mode 只认 once / loop" end
  if doc.author ~= nil and not (type(doc.author) == "string" and AUTHORS[doc.author]) then
    return nil, name .. "：author 只认 blocks / agent / hand"
  end
  if doc.rev ~= nil and not (math.type(doc.rev) == "integer" and doc.rev >= 0) then
    return nil, name .. "：rev 要是非负整数"
  end
  if doc.note ~= nil and not (type(doc.note) == "string" and #doc.note <= NOTE_MAX) then
    return nil, name .. "：note 要是字符串，最长 " .. NOTE_MAX .. " 字节"
  end
  if mkind == "gamepad" then              -- 手柄宏：整轮展开成手柄记录（查错也在这里，同主机、网页）
    if type(doc.steps) ~= "table" or #doc.steps == 0 then return nil, name .. "：steps：要是非空数组" end
    local c, why = pad.compile(doc.steps, {fps = doc.fps, deadzone = doc.deadzone, macro = true}, slicer())
    if not c then return nil, name .. "：" .. ((why:find("^fps") or why:find("^deadzone")) and "" or "steps：") .. why end
    if c.count > OBJ_MAX then return nil, name .. "：步骤对象超过 " .. OBJ_MAX .. " 个（repeat、同时本身也算）" end
    return {doc = doc, kind = mkind, mode = mode, total = #doc.steps, est = c.ms, objs = c.count, pad = c}
  end
  if doc.fps ~= nil or doc.deadzone ~= nil then
    return nil, name .. "：fps、deadzone 只用于手柄宏（顶层写 \"kind\":\"gamepad\"）"
  end
  local st = {objs = 0, kind = mkind}
  local total, est = check(doc.steps, 0, "steps", st, slicer())
  if not total then return nil, name .. "：" .. est end
  return {doc = doc, kind = mkind, mode = mode, total = total, est = est, objs = st.objs}
end

local function decode(s, name)
  if #s > FILE_MAX then return nil, name .. " 超过 16 KB" end
  local ok, doc = pcall(json.decode, s)
  if not ok or type(doc) ~= "table" then return nil, name .. " 不是合法 JSON" end
  return doc
end

local function load_body(where, name)
  local s, cached = load_read(where, name)
  if not s then return nil, cached end
  coroutine.yield()
  local doc, err = decode(s, name)
  if not doc then return nil, err end
  coroutine.yield()
  local m, perr = prepare(doc, name)
  if not m then return nil, perr end
  m.where, m.name, m.cached = where, name, cached
  if where == "sd" then m.text = s end   -- 卡上的宏留原文，换上时存进 kv 的 sd_cache；设备上的不留，省内存
  return m
end

-- 在协程里跑 fn(...)，每次让出后下一轮定时器接着做；做完调 cb(a, b)。alive() 为假就作废
local function spawn(alive, cb, fn, ...)
  local co = coroutine.create(fn)
  local args = table.pack(...)
  local first = true
  local function step()
    if not alive() then return end
    local ok, a, b
    if first then first = false; ok, a, b = coroutine.resume(co, table.unpack(args, 1, args.n))
    else ok, a, b = coroutine.resume(co) end
    if not ok then cb(nil, tostring(a)) return end
    if coroutine.status(co) == "dead" then cb(a, b) else timer.after(0, step) end
  end
  timer.after(0, step)
end

-- 做完调 cb(m) 或 cb(nil, err)。新的加载开始，旧的作废（连续双击换宏、连着选）
local loading = 0
local function load_async(where, name, cb)
  loading = loading + 1
  local my = loading
  spawn(function() return my == loading end, function(m, err)
    if not m and err and not err:find(name, 1, true) then err = name .. "：" .. err end
    cb(m, err)
  end, load_body, where, name)
end

local function is_macro(f)
  local c = f:sub(1, 1)                  -- _ 与 . 开头的是播放器自己的文件（_current.json）
  return #f > 5 and f:sub(-5) == ".json" and c ~= "." and c ~= "_" and f ~= "kv.json"
end

-- 设备在前、卡在后，各自按名字排序
local function list_all()
  local out, names = {}, {}
  for _, f in ipairs(fs.list()) do
    if is_macro(f) then names[#names + 1] = f:sub(1, -6) end
  end
  table.sort(names)
  for _, n in ipairs(names) do out[#out + 1] = {where = "fs", name = n} end
  local ok, ents = pcall(sd.list)
  if ok and type(ents) == "table" then
    names = {}
    for _, e in ipairs(ents) do
      if not e.dir and is_macro(e.name) then names[#names + 1] = e.name:sub(1, -6) end
    end
    table.sort(names)
    for _, n in ipairs(names) do out[#out + 1] = {where = "sd", name = n} end
  end
  return out
end

-- 当前宏按种类各记一个（12-09）：键盘宏记在 kv 的 cur，手柄宏记在 cur_pad；切 USB 模式后各用各的，互不覆盖。
-- _current.json 顶层是这次开机的模式下的当前宏（where、name、kind），slots 里是两种各自记着的，给主机与网页读
local function cur_key(kind) return kind == "gamepad" and "cur_pad" or "cur" end
local function slot(kind)
  local c = kv.get(cur_key(kind))
  if type(c) == "table" and type(c.name) == "string" then return {where = c.where == "sd" and "sd" or "fs", name = c.name} end
end
local function current_text(m)
  local c = {kind = want_kind(), slots = {keyboard = slot("keyboard"), gamepad = slot("gamepad")}}
  if m then c.where, c.name = m.where, m.name end
  return json.encode(c)
end

local function save_current(m)
  kv.set(cur_key(m.kind), {where = m.where, name = m.name})
  if m.where == "sd" and not m.cached and m.text then kv.set("sd_cache", {name = m.name, text = m.text}) end
  m.text = nil                           -- 原文只为存这一份副本
  local text = current_text(m)
  local tries = 0
  local function write()
    if not (cur and cur.where == m.where and cur.name == m.name) then return end   -- 已经又换了，不写旧的
    local ok, err = pcall(fs.write, CURRENT, text)
    if ok then return end
    tries = tries + 1
    -- 网页 / 主机正好在读这个文件时写会失败（12-01 实测）：隔 200 ms 再试，最多 3 次
    if tries <= 3 then timer.after(200, write) return end
    if not warned then
      warned = true
      log.w("写不了 " .. CURRENT .. "：" .. tostring(err) .. "（主机退回读 kv.json 的 cur）")
    end
  end
  write()
end

-- 这个模式没有当前宏（一个同种的都没有）：_current.json 只留种类与两种各自记着的，网页与主机据此显示「没有」
local function save_none()
  pcall(fs.write, CURRENT, current_text(nil))
end

-- ---- 执行 ----
local PAUSED_MSG = "应用按键已被急停暂停：长按 BOOT 约 1 秒恢复，或 stick_start macro 重启播放器"

local function hid_msg(err)
  local e = tostring(err)
  if e:find("locked", 1, true) then
    return "hid 已上锁（急停暂停了应用按键）：长按 BOOT 约 1 秒恢复，或 stick_start macro 重启播放器"
  end
  if e:find("not_mounted", 1, true) then return "电脑没认到 HID：插好或唤醒电脑" end
  if e:find("wrong_usb_mode", 1, true) then   -- USB 模式 xinput：只有手柄，宏里的键盘鼠标步骤发不出去
    return "这一步在现在的 USB 模式下发不出去：键盘宏只在键盘鼠标模式跑，手柄宏只在手柄模式跑"
  end
  return e
end

local function next_leaf(r)
  while true do
    local top = r.stack[#r.stack]
    if not top then return nil end
    top.i = top.i + 1
    local s = top.steps[top.i]
    if s == nil then
      top.left = top.left - 1
      if top.left > 0 then top.i = 0 else table.remove(r.stack) end
    elseif s["repeat"] ~= nil then
      r.stack[#r.stack + 1] = {steps = s.steps, i = 0, left = s["repeat"]}
    else
      return s
    end
  end
end

local function pct(v)
  local x = math.max(0, math.min(100, v))
  return math.floor(x * ABS_MAX / 100 + 0.5)
end

local MOD_CAP = {ctrl = "Ctrl", shift = "Shift", alt = "Alt", gui = "Win",
                 rctrl = "RCtrl", rshift = "RShift", ralt = "RAlt", rgui = "RWin"}
local function combo(key, mods)
  if not mods then return key end
  local t = {}
  for _, m in ipairs(mods) do t[#t + 1] = MOD_CAP[m] or m end
  t[#t + 1] = key
  return table.concat(t, "+")
end

-- 执行一步（载入时已检查、规范化过）：经 r.hid 入队 HID 动作，返回 (之后要等的毫秒, 说明)
local function exec(r, s)
  local H = r.hid
  local k = kind(s)
  local v = s[k]
  if k == "tap" then
    H.tap(v, s.mods)
    return 0, "按键 " .. combo(v, s.mods)
  elseif k == "down" then
    H.down(v, s.mods)
    return 0, "按住 " .. combo(v, s.mods)
  elseif k == "up" then
    H.up(v)
    return 0, v == "all" and "全部松开" or ("松开 " .. v)
  elseif k == "text" then
    r.typing = {s = v, pos = 1}
    return 0, "打字 " .. (v:gsub("%c", " "))
  elseif k == "media" then
    H.media(v)
    return 0, "多媒体 " .. v
  elseif k == "wait" then
    local ms = type(v) == "table" and math.random(v[1], v[2]) or v
    return ms, "等 " .. ms .. " ms"
  elseif k == "move" then
    H.move(v[1], v[2])
    return 0, "移动 " .. v[1] .. ", " .. v[2]
  elseif k == "moveto" then
    local x, y = pct(v[1]), pct(v[2])
    H.play(string.pack(REC, 0, OP_ABS_X, x & 0xFF, x >> 8, 0) .. string.pack(REC, 0, OP_MOVETO, y & 0xFF, y >> 8, 0))
    return 0, string.format("移到 %g%%, %g%%", v[1], v[2])
  elseif k == "click" then
    local n = s.n or 1
    for _ = 1, n do H.click(v) end
    return 0, "点击 " .. v .. (n > 1 and (" ×" .. n) or "")
  elseif k == "press" then                -- 鼠标键按住 / 松开（拖动、画线）
    H.press(v); r.held[v] = true
    return 0, "按住鼠标 " .. v
  elseif k == "release" then
    H.release(v); r.held[v] = nil
    return 0, "松开鼠标 " .. v
  elseif k == "wheel" then
    H.wheel(v)
    return 0, "滚轮 " .. v
  elseif k == "hwheel" then               -- Lua 没有 hid.hwheel：发一条时间线 WHEEL（c = 横向，向右为正）
    H.play(string.pack(REC, 0, OP_WHEEL, 0, 0, v))
    return 0, "横向滚轮 " .. v
  end
  local msg = "不认识的步骤"   -- 不写成整行 error("…")：假设备把那种行当成顶层出错
  error(msg, 0)
end

-- 真跑时的 hid：照常入队，再把这一步入队的动作数记进 r.pending（口径见文件开头；text 按字符数）
local COUNTED = {"tap", "down", "up", "media", "move", "click", "press", "release", "wheel"}
local function counted(r)
  local h = {}
  for _, fn in ipairs(COUNTED) do
    local f = hid[fn]
    h[fn] = function(...) f(...); r.pending = r.pending + 1 end
  end
  h.text = function(s) hid.text(s); r.pending = r.pending + #s end
  h.play = function(s) local n = hid.play(s); r.pending = r.pending + 1; return n end   -- moveto、hwheel 各一条
  return h
end

-- 上一步入队的动作发完了（或要停了）：没被急停清掉就算已发
local function settle(r)
  if r.pending > 0 then
    if not paused() then r.sent = r.sent + r.pending end
    r.pending = 0
  end
end

local function type_chunk(r)
  local t = r.typing
  local part = t.s:sub(t.pos, t.pos + TYPE_CHUNK - 1)
  t.pos = t.pos + TYPE_CHUNK
  if t.pos > #t.s then r.typing = nil end
  r.hid.text(part)
end

local function where_text(r)
  local pos = "第 " .. r.i .. "/" .. r.m.total .. " 步"
  if r.rounds and r.rounds > 1 then
    return (r.trial and "试跑 · " or "") .. "第 " .. r.round .. "/" .. r.rounds .. " 轮 · " .. pos
  end
  if r.mode == "loop" and not r.rounds then return "第 " .. r.round .. " 轮 · " .. pos end
  return (r.trial and "试跑 · " or "") .. pos
end

local function release_all(r)
  if want_kind() == "gamepad" then         -- 手柄模式：清掉自己排着还没执行的记录（内核 0.1.2 之后才有 hid.clear），
    if hid.clear then pcall(hid.clear) end -- 再回中：松开全部手柄键、扳机归零、摇杆回中（键盘函数会抛 wrong_usb_mode）
    pcall(hid.play, REL_ALL)
    return
  end
  pcall(hid.up, "all")
  if r then
    for b in pairs(r.held) do pcall(hid.release, b) end
    r.held = {}
  end
end

-- 手柄宏已发出的动作数：做完的轮数 × 一轮的动作数 + 这一轮里时刻已到的（提前入队、停下时被清掉的不算）
local function pad_sent(r)
  local c, n = r.m.pad, 0
  local el = sys.uptime_ms() - r.t0
  for i = 1, r.s_round > r.round and #c.chunks or r.next - 1 do   -- 已经在发下一轮的话，这一轮的都发了
    if not c.filler[i] and c.times[i] <= el then n = n + 1 end
  end
  return (r.round - 1) * c.acts + n
end

local function halt(why)
  local r = run
  if not r then return end
  run = nil
  if r.t then r.t:cancel() end
  if r.pad then r.sent = paused() and r.sent or pad_sent(r)
  else settle(r) end                     -- 急停清掉的不算；主机 / 单击停下时队列里剩的照样发完，算上
  release_all(r)
  app.emit{ev = "stopped", name = r.m.name, where = r.m.where, why = why, round = r.round, step = r.i,
           total = r.m.total, trial = r.trial or nil, rounds = r.rounds, sent_keys = r.sent}
  show{m = r.m, badge = r.trial and "试跑" or nil, state = "stopped", line1 = "停在" .. where_text(r),
       hint = "单击从第 1 步重新开始"}
end

local function fail(err)
  local r = run
  run = nil
  if r and r.t then r.t:cancel() end
  if r and r.pad then r.sent = pad_sent(r) elseif r then settle(r) end
  release_all(r)
  local msg = hid_msg(err)
  app.emit{ev = "error", name = r and r.m.name or nil, message = msg, step = r and r.i or nil,
           sent_keys = r and r.sent or nil}
  if paused() then                       -- 急停暂停了应用按键：屏幕只写怎么恢复，恢复后回空闲页
    show{m = r and r.m or nil, state = "error", title = L("按键已暂停", "Keys paused"),
         line1 = r and where_text(r) or "", line2 = resume_hint(), resume_idle = true}
  else
    show{m = r and r.m or nil, state = "error", title = "出错停下", line1 = r and where_text(r) or "", line2 = msg}
  end
end

local function finish(r)
  run = nil
  local ms = sys.uptime_ms() - (r.started or r.t0)
  app.emit{ev = "done", name = r.m.name, where = r.m.where, steps = r.m.total, ms = ms, trial = r.trial or nil,
           rounds = r.rounds, sent_keys = r.sent}
  if r.trial then
    show_idle("试跑完 " .. r.m.name)
  else
    show_idle("跑完 " .. r.m.total .. " 步，用时 " .. string.format("%.1f", ms / 1000) .. " 秒")
  end
end

-- 一次只走一步；返回 true 表示跑完了
local function step(r)
  if r.typing then
    type_chunk(r)
    r.t = timer.after(0, r.pump)
    return false
  end
  local s = next_leaf(r)
  if not s then
    if r.rounds then                     -- 给了轮数：跑满就停（不管宏本身是 once 还是 loop）
      if r.round >= r.rounds then return true end
    elseif r.mode ~= "loop" then
      return true
    end
    r.round, r.i = r.round + 1, 0
    r.stack = {{steps = r.m.doc.steps, i = 0, left = 1}}
    s = next_leaf(r)
  end
  r.i = r.i + 1
  local ms, desc = exec(r, s)
  if r.typing then type_chunk(r) end
  local label = type(s.label) == "string" and s.label or nil
  show{m = r.m, badge = r.trial and "试跑" or nil, state = "running", line1 = where_text(r), line2 = label or desc,
       progress = r.i * 100 // r.m.total}
  if label then
    app.emit{ev = "step", name = r.m.name, i = r.i, total = r.m.total, round = r.round, label = label}
  end
  r.t = timer.after(ms, r.pump)
  return false
end

local function pump()
  local r = run
  if not r then return end
  r.t = nil
  if hid.busy() then                     -- 上一步还没发完：等队列空了再走（停止只晚这一步）
    r.t = timer.after(POLL_MS, pump)
    return
  end
  settle(r)
  local ok, res = pcall(step, r)
  if not ok then fail(res) elseif res then finish(r) end
end

-- 手柄宏：整轮已经展开成按时刻排好的记录组（m.pad），这里每 PAD_TICK_MS 把「现在 + PAD_LEAD_MS」之前的组入队。
-- 记录的 dt 接着上一条的理想时刻算，所以只要每组在它的时刻之前入队，节奏由设备掐、不受这里的定时器影响；
-- 一轮末尾补了 NOP，下一轮的第一条紧接着它，loop 不漂。进度与 label 按时刻走。
local function pad_pump()
  local r = run
  if not r then return end
  r.t = nil
  local c = r.m.pad
  local now = sys.uptime_ms()
  local el = now - r.t0
  -- 发：r.s_round / r.s_t0 / r.next 是「发到哪了」，可以比正在做的这一轮（r.round / r.t0）靠前——
  -- 这一轮的记录发完、还有下一轮，就接着发下一轮开头的（提前量跨过交界）。设备按记录里的间隔接着排，
  -- 队列一旦空了再来的记录只能从「现在」排起，轮与轮之间就会停一下、整体越来越晚
  local parts, i, sr, st0 = {}, r.next, r.s_round, r.s_t0
  while #parts < 200 do
    if i > #c.chunks then
      local more
      if r.rounds then more = sr < r.rounds else more = r.mode == "loop" end
      if c["until"] or c.ms == 0 or not more then break end
      sr, st0, i = sr + 1, st0 + c.ms, 1
    end
    if c.times[i] > now - st0 + PAD_LEAD_MS then break end
    parts[#parts + 1] = c.chunks[i]
    i = i + 1
  end
  if #parts > 0 then
    local ok, err = pcall(hid.play, table.concat(parts))
    if ok then
      r.next, r.s_round, r.s_t0 = i, sr, st0
    elseif not tostring(err):find("queue_full", 1, true) then   -- 队列满：这批没进去，位置不动，下一次再发
      fail(err)
      return
    end
  end
  local all_sent = r.s_round > r.round or r.next > #c.chunks   -- 正在做的这一轮发完了
  local label = r.label
  while r.mark <= #c.marks and c.marks[r.mark].t <= el do
    local mk = c.marks[r.mark]
    r.i, r.label, label = mk.i, mk.label, mk.label
    if mk.label then
      app.emit{ev = "step", name = r.m.name, i = mk.i, total = r.m.total, round = r.round, label = mk.label}
    end
    r.mark = r.mark + 1
  end
  local prog = c.ms > 0 and math.min(100, el * 100 // c.ms) or 100
  if c["until"] and all_sent then prog = 100 end
  local line1, line2 = where_text(r), label or (c["until"] and all_sent and "一直做下去，单击停下" or "")
  if not r.shown_at or now - r.shown_at >= PAD_SHOW_MS then   -- 画屏很慢（见 PAD_SHOW_MS），不每次都画
    r.shown_at = now
    show{m = r.m, badge = r.trial and "试跑" or nil, state = "running", line1 = line1, line2 = line2, progress = prog}
  end
  if not c["until"] and all_sent and el >= c.ms then   -- 这一轮做完了
    local more
    if r.rounds then more = r.round < r.rounds else more = r.mode == "loop" end
    if not more then
      r.sent = r.round * c.acts
      finish(r)
      return
    end
    r.round, r.t0, r.mark, r.i, r.label = r.round + 1, r.t0 + c.ms, 1, 0, nil
    if r.s_round < r.round then             -- 不花时间的宏不提前发：这时才轮到下一轮，从现在算起（别让时刻落在过去越积越多）
      r.t0 = sys.uptime_ms()
      r.s_round, r.s_t0, r.next = r.round, r.t0, 1
    end
  end
  r.t = timer.after(PAD_TICK_MS, pad_pump)
end

-- rounds：nil = 按宏的 mode（试跑时 once）；1–20 = 跑这么多轮后停
local function start(m, trial, by, rounds)
  if run then return end
  if not m or m.err then
    local msg = m and m.err or "没有宏：先 stick macro put，或在网页上新建"
    app.emit{ev = "error", message = msg}
    show_idle()
    return
  end
  if paused() then                       -- 急停暂停了应用按键（主机让跑时会走到这里；单击 BOOT 的话内核已先恢复）
    app.emit{ev = "error", name = m.name, message = PAUSED_MSG}
    show{m = m, state = "error", title = L("按键已暂停", "Keys paused"), line1 = m.name, line2 = resume_hint(),
         resume_idle = true}
    return
  end
  if m.kind ~= want_kind() then           -- 键盘宏只在键盘鼠标模式跑，手柄宏只在手柄模式跑
    local msg = m.kind == "gamepad" and "这是手柄宏，现在是键盘鼠标模式：设备网页「设置 → USB 模式」切到手柄"
                or "这是键盘宏，现在是手柄模式：双击换一个手柄宏，或切回键盘鼠标模式"
    app.emit{ev = "error", name = m.name, message = msg}
    show{m = m, state = "error", title = "不能运行", line1 = m.name, line2 = msg}
    return
  end
  if not hid.ready() then
    local msg = "HID 没就绪：电脑没认到，插好或唤醒电脑"
    app.emit{ev = "error", name = m.name, message = msg}
    show{m = m, state = "error", title = "不能运行", line1 = m.name, line2 = msg}
    return
  end
  run = {m = m, trial = trial, mode = (trial and not rounds) and "once" or m.mode, rounds = rounds,
         stack = {{steps = m.doc.steps, i = 0, left = 1}}, i = 0, round = 1, t0 = sys.uptime_ms(), pump = pump,
         held = {}, sent = 0, pending = 0}
  run.hid = counted(run)
  if m.pad then run.pad, run.next, run.mark, run.started, run.s_round, run.s_t0 = true, 1, 1, run.t0, 1, run.t0 end
  app.emit{ev = "started", name = m.name, where = m.where, mode = run.mode, total = m.total,
           trial = trial or nil, by = by, rounds = rounds}
  show{m = m, badge = trial and "试跑" or nil, state = "running", line1 = where_text(run), line2 = "开始",
       progress = 0}
  run.t = timer.after(0, m.pad and pad_pump or pump)
end

-- ---- 演练（plan）：不发 HID，只报会做什么；不改当前宏、不停正在跑的 ----
-- 消息 {"cmd":"plan", "name":"..","where":"fs"|"sd"} 读文件，或 {"cmd":"plan","doc":<宏对象或 JSON 字符串>}；
-- 可带 "trace":n（走前 n 步，0–200，默认 20）、"json":true（带回规范化后的 JSON）。
-- 回事件 {ev:"plan", ok:true, name, where?, mode, objects（步骤对象数）, total（展开后一轮步数）,
-- est_ms（一轮估计用时）, trace:["i [label] 说明 → hid 调用 ; 等 ms", ...], json?, json_bytes?, json_cut?, trace_cut?}
-- 或 {ev:"plan", ok:false, name?, message}。单条事件 ≤ 4 KB，放不下先去掉 json、再砍 trace。
local OP_NAME = {[OP_WHEEL] = "WHEEL", [OP_ABS_X] = "ABS_X", [OP_MOVETO] = "MOVETO", [OP_RELEASE_ALL] = "RELEASE_ALL"}

-- 假的 hid：把调用记成字符串（连续的 text 合成一条，写调用次数与字符数）
local function recorder(calls)
  local function arg(x)
    if type(x) == "table" then return "{" .. table.concat(x, ",") .. "}" end
    return type(x) == "string" and string.format("%q", x) or tostring(x)
  end
  return setmetatable({}, {__index = function(_, fn)
    return function(...)
      if fn == "text" then
        local last = calls[#calls]
        local s = ...
        if type(last) == "table" then last.n, last.chars = last.n + 1, last.chars + #s
        else calls[#calls + 1] = {n = 1, chars = #s} end
        return
      end
      local a = table.pack(...)
      if fn == "play" then
        local s, parts = a[1], {}
        for i = 1, #s, 6 do
          local dt, op, x, y, z = string.unpack(REC, s, i)
          if op == OP_WHEEL then parts[#parts + 1] = string.format("WHEEL %d,%d", y, z)
          else parts[#parts + 1] = (OP_NAME[op] or op) .. " " .. (x | ((y & 0xFF) << 8)) end
          if dt > 0 then parts[#parts] = parts[#parts] .. " +" .. dt end
        end
        calls[#calls + 1] = "play[" .. table.concat(parts, ", ") .. "]"
        return #s // 6
      end
      local t, n = {}, a.n
      while n > 0 and a[n] == nil do n = n - 1 end
      for i = 1, n do t[i] = arg(a[i]) end
      calls[#calls + 1] = fn .. "(" .. table.concat(t, ", ") .. ")"
    end
  end})
end

local function trace(m, limit)
  local out = {}
  local calls = {}
  if m.pad then return pad.describe(m.pad, limit) end   -- 手柄宏：按时刻列出每条通道做什么
  local r = {m = m, stack = {{steps = m.doc.steps, i = 0, left = 1}}, held = {}, hid = recorder(calls), i = 0}
  local yield = slicer()
  for i = 1, limit do
    local s = next_leaf(r)
    if not s then break end
    yield()
    for j = #calls, 1, -1 do calls[j] = nil end
    local ms, desc = exec(r, s)
    while r.typing do type_chunk(r) end
    for j, c in ipairs(calls) do
      if type(c) == "table" then calls[j] = "text×" .. c.n .. "(" .. c.chars .. " 字)" end
    end
    local line = i .. " " .. (s.label and ("[" .. s.label .. "] ") or "") .. cut(desc, 40)
    if #calls > 0 then line = line .. " → " .. table.concat(calls, " ") end
    if ms > 0 then line = line .. " ; 等 " .. ms end
    out[i] = cut(line, 120)
  end
  return out
end

local function plan_body(d)
  local where, name = d.where, d.name
  local doc, err, from_file
  if d.doc ~= nil and d.doc ~= json.null then
    name = type(name) == "string" and name or "(doc)"
    if type(d.doc) == "string" then doc, err = decode(d.doc, name) else doc = d.doc end
    if not doc then return nil, err end
  else
    if type(name) ~= "string" then return nil, "plan 要带 name 或 doc" end
    local s, cerr = load_read(where, name)
    if not s then return nil, cerr end
    doc, err = decode(s, name)
    if not doc then return nil, err end
    from_file = true
  end
  coroutine.yield()
  local m, perr = prepare(doc, name)
  if not m then return nil, perr end
  m.name, m.where = name, from_file and where or nil
  coroutine.yield()
  local limit = math.type(d.trace) == "integer" and math.max(0, math.min(200, d.trace)) or 20
  local ev = {ev = "plan", ok = true, name = name, where = m.where, kind = m.kind,
              mode = m.mode, objects = m.objs, total = m.total, est_ms = m.est, trace = trace(m, limit),
              ["until"] = m.pad and m.pad["until"] or nil}
  coroutine.yield()
  if d.json then
    local js = json.encode(m.doc)
    ev.json_bytes = #js
    ev.json = js
  end
  return ev
end

local function emit_fit(ev)              -- 单条事件 ≤ 4096 字节：放不下先去掉 json，再砍 trace
  local function size() return #json.encode(ev) end
  if size() > 4000 and ev.json then ev.json = nil; ev.json_cut = true end
  while size() > 4000 and ev.trace and #ev.trace > 0 do
    local n = #ev.trace // 2
    for i = #ev.trace, n + 1, -1 do ev.trace[i] = nil end
    ev.trace_cut = true
  end
  app.emit(ev)
end

local function plan(d)
  if d.where == nil or d.where == json.null then d.where = "fs" end
  if d.where ~= "fs" and d.where ~= "sd" then
    app.emit{ev = "plan", ok = false, message = "where 只认 fs / sd"}
    return
  end
  spawn(function() return true end, function(ev, err)
    if ev then emit_fit(ev)
    else app.emit{ev = "plan", ok = false, name = type(d.name) == "string" and d.name or nil, message = err} end
  end, plan_body, d)
end

-- ---- 选宏 ----
local function select_macro(where, name, by)
  show_idle("正在载入 " .. name .. "…")
  load_async(where, name, function(m, err)
    if not m then
      app.emit{ev = "error", name = name, where = where, message = err}
      show_idle("选不了：" .. err)
      return
    end
    if m.kind ~= want_kind() then        -- 另一种的宏不能当这个模式的当前宏（切过去之后再选）
      local msg = m.kind == "gamepad" and "这是手柄宏，现在是键盘鼠标模式：切到手柄模式后再设为当前"
                  or "这是键盘宏，现在是手柄模式：切回键盘鼠标模式后再设为当前"
      app.emit{ev = "error", name = name, where = where, kind = m.kind, message = msg}
      show_idle()
      return
    end
    cur = m
    app.emit{ev = "selected", name = m.name, where = m.where, kind = m.kind, mode = m.mode, total = m.total, by = by}
    show_idle()
    timer.after(0, function() save_current(m) end)   -- 写 Flash 另占一次回调
  end)
end

local pending = nil   -- 正在载入、还没换上的宏（连续双击时从它往后数）
local function kind_word(k) return k == "gamepad" and "手柄宏" or "键盘宏" end
-- 换下一个宏：只停在和 USB 模式同种的宏上（键盘鼠标模式只轮键盘宏，手柄模式只轮手柄宏；12-09），
-- 别的种类载入后直接跳过；绕满一圈都没有就留着原来的，屏幕说没有。skip 是这一轮已跳过几个
local function select_next(skip)
  skip = skip or 0
  local list = list_all()
  if #list == 0 then cur = nil; save_none(); show_idle(); return end
  if skip >= #list then                  -- 绕了一圈没有同种的：这个模式没有当前宏
    pending, cur = nil, nil
    save_none()
    show_idle("没有" .. kind_word(want_kind()) .. "：在网页上新建")   -- line1 ≤ 48 字节
    return
  end
  local at = pending or cur
  local idx = 0
  for i, e in ipairs(list) do
    if at and e.where == at.where and e.name == at.name then idx = i end
  end
  local e = list[idx % #list + 1]
  pending = e
  show_idle("正在载入 " .. e.name .. "…")
  load_async(e.where, e.name, function(m, err)
    if m and m.kind ~= want_kind() then   -- 种类不对：跳过，接着往后找
      select_next(skip + 1)
      return
    end
    pending = nil
    if not m then                        -- 坏的也显示出来，再双击就跳过它
      cur = {where = e.where, name = e.name, err = err}
      app.emit{ev = "error", name = e.name, where = e.where, message = err}
      show_idle()
      return
    end
    cur = m
    app.emit{ev = "selected", name = m.name, where = m.where, kind = m.kind, mode = m.mode, total = m.total, by = "boot",
             index = idx % #list + 1, count = #list}
    show_idle((idx % #list + 1) .. "/" .. #list .. " · " .. m.total .. " 步 · " .. src(m.where))
    timer.after(0, function() save_current(m) end)
  end)
end

local function reload()
  halt("reload")
  if not cur then select_next() return end
  local where, name = cur.where, cur.name
  load_async(where, name, function(m, err)
    if not m then
      cur = {where = where, name = name, err = err}
      app.emit{ev = "error", name = name, where = where, message = err}
      show_idle()
      return
    end
    if m.kind ~= want_kind() then        -- 改完成了另一种宏：这个模式换下一个同种的
      cur = nil
      select_next()
      return
    end
    cur = m
    app.emit{ev = "selected", name = m.name, where = m.where, kind = m.kind, mode = m.mode, total = m.total, reload = true}
    show_idle()
    timer.after(0, function() save_current(m) end)
  end)
end

-- ---- 输入 ----
button.on(function(ev, stop)
  if stop then                           -- 急停的那一按（down、up、click 都带 stop）：停止并复位，别的不做
    if run then halt("estop") else refresh() end   -- 空闲时马上把提示换成「长按 BOOT 恢复」
    return
  end
  refresh()                              -- 长按等手势刚恢复了应用按键：提示换回来
  if ev == "click" then
    if run then halt("boot") else start(cur, false, "boot") end
  elseif ev == "double" then
    if run then halt("boot") end
    select_next()
  end
end)

app.on_message(function(d)
  if type(d) ~= "table" or type(d.cmd) ~= "string" then
    app.emit{ev = "error", message = "消息要是 {\"cmd\":\"select|run|stop|reload|plan\", ...}"}
    return
  end
  if d.cmd == "plan" then plan(d) return end
  local cmd, name, where, rounds = d.cmd, d.name, d.where, d.rounds
  if name == json.null then name = nil end
  if rounds == json.null then rounds = nil end
  if where == nil or where == json.null then where = "fs" end
  if cmd == "run" and rounds ~= nil and not int_in(rounds, 1, 20) then
    app.emit{ev = "error", message = "rounds 要是 1–20 的整数（跑几轮后停），现在是 " .. cut(json.encode(rounds), 40)}
    return
  end
  if (cmd == "select" or (cmd == "run" and name ~= nil))
      and (type(name) ~= "string" or (where ~= "fs" and where ~= "sd")) then
    app.emit{ev = "error", message = cmd .. " 要带 name（字符串），where 只认 fs / sd"}
    return
  end
  if cmd == "select" then
    halt("host")
    select_macro(where, name, "host")
  elseif cmd == "run" then
    if run then
      app.emit{ev = "started", name = run.m.name, where = run.m.where, mode = run.mode, total = run.m.total,
               already = true}
    elseif name ~= nil then              -- 试跑：不改当前宏，按 once 跑一遍（loop 的也只跑一轮）；给了 rounds 就跑这么多轮
      load_async(where, name, function(m, err)
        if not m then
          app.emit{ev = "error", name = name, where = where, message = err}
          show_idle("试跑不了：" .. err)
        elseif not run then
          start(m, true, "host", rounds)
        end
      end)
    else
      start(cur, false, "host", rounds)
    end
  elseif cmd == "stop" then
    if run then halt("host") else app.emit{ev = "stopped", why = "host", idle = true} end
  elseif cmd == "reload" then
    reload()
  else
    app.emit{ev = "error", message = "不认识的命令 " .. cmd}
  end
end)

app.on_stop(function()
  if run and run.t then run.t:cancel() end
  run = nil
end)

-- ---- 启动：读 kv 里这个模式记着的当前宏；没有（或它已经不是这一种）就选同种的第一个（载入同样分段做） ----
do
  local c = slot(want_kind())
  if c then
    show{title = c.name, line1 = "正在载入…", line2 = ""}
    load_async(c.where, c.name, function(m, err)
      if m and m.kind ~= want_kind() then   -- 记着的那个被改成了另一种：换到同种的第一个
        select_next()
        return
      end
      cur = m or {where = c.where, name = c.name, err = err}
      show_idle()
      if m then timer.after(0, function() save_current(m) end) end   -- _current.json 跟着这次的模式写一遍
    end)
  else
    select_next()                        -- 这个模式还没选过：同种的第一个；一个都没有就说没有
  end
  timer.every(500, refresh)              -- 主机急停、长按恢复都不经应用回调：半秒看一次暂停状态
  print("宏播放器已启动")
end
