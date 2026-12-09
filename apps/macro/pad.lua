-- 手柄动作 → 时间线记录（docs/pad-actions.md 第 3–5、7 节）。规则与主机 host/stick/hidtl.py 的 from_pad_actions 相同，
-- 对照样例 web/test/pad_vectors.json 逐字节一致（主机测试用它跑这份文件）；改这里要同步主机与网页（web/src/core/pad.js）。
-- 用法：local pad = require("pad")
--   local c, err = pad.compile(steps, {fps = 60, deadzone = "none", macro = true}, yield)
--   c = {chunks = {一组记录的二进制串…}, times = {各组的开始时刻（毫秒）…}, ms = 有限部分的总时长, until = 是否一直做下去,
--        count = 步骤对象数, marks = {{t = 毫秒, i = 顶层第几步, label = …}…}}
--   pad.records(c) 把各组接起来（就是 hidtl.from_pad_actions 的结果）
local M = {}

local REC = "<I2BBbb"
local OP_NOP, OP_RELEASE_ALL = 0, 7
local OP_PAD_DOWN, OP_PAD_UP, OP_PAD_TRIGGER, OP_PAD_STICK_X, OP_PAD_STICK, OP_PAD_SEG, OP_PAD_DATA = 11, 12, 13, 14, 15, 16, 17
local CURVE_HOLD, CURVE_RAMP, CURVE_OSC = 0, 1, 2
local SEG_SMOOTH, SEG_DEADZONE = 1, 2
local DUR_UNTIL, DT_MAX = 0xFFFF, 5000
local DUR_MAX_MS, WAIT_MAX_MS = 65534, 600000
local LANES_MAX, DEPTH_MAX, SEQ_MAX, PTS_MAX, RECORDS_MAX, REPEAT_MAX, LABEL_MAX = 4, 4, 16, 256, 8000, 1000, 24
local DEFAULT_TAP, DEFAULT_FLICK, DEFAULT_STEP, MASH_HZ = "4f", "6f", "2f", 15
local UNTIL = false                       -- 时长：一直做下去（数字 = 拍）

local BUTTONS = {dpad_up = 0, dpad_down = 1, dpad_left = 2, dpad_right = 3, start = 4, back = 5, ls = 6, rs = 7,
                 lb = 8, rb = 9, guide = 10, a = 12, b = 13, x = 14, y = 15}
local SIDES = {left = 0, right = 1}
local TRIGGERS = {lt = 0, rt = 1}
local CH = {lt = 16, rt = 17, left = 18, right = 19}
local DIAG = 0.7071067811865476
local DIR_XY = {right = {1, 0}, up_right = {DIAG, DIAG}, up = {0, 1}, up_left = {-DIAG, DIAG}, left = {-1, 0},
                down_left = {-DIAG, -DIAG}, down = {0, -1}, down_right = {DIAG, -DIAG}}
local DIR_DEG = {right = 0, up_right = 45, up = 90, up_left = 135, left = 180, down_left = 225, down = 270, down_right = 315}
local NUMPAD = {["1"] = "down_left", ["2"] = "down", ["3"] = "down_right", ["4"] = "left", ["5"] = false, ["6"] = "right",
                ["7"] = "up_left", ["8"] = "up", ["9"] = "up_right"}
local KINDS = {"btn", "btn_down", "btn_up", "mash", "trigger", "stick", "flick", "motion", "circle", "wave", "path",
               "neutral", "wait", "together"}
local TIMED = {btn = true, mash = true, trigger = true, stick = true, flick = true, motion = true, circle = true,
               wave = true, path = true}
local function set(s)
  local t = {}
  for w in s:gmatch("%S+") do t[w] = true end
  return t
end
local FIELDS = {btn = set("dur"), mash = set("hz dur"), trigger = set("value dur ease"), stick = set("dir r x y dur ease"),
                flick = set("dir r x y dur"), motion = set("seq step hit r"), circle = set("from turns cw dur r period"),
                wave = set("period dur x y c a f phase fade"), path = set("pts")}
local KEYBOARD = set("tap down up text media moveto move click press release wheel hwheel")   -- 键盘宏的步骤（只为报错）
M.KINDS = KINDS

local floor = math.floor
local function fail(msg) error({pad = msg}, 0) end
local function is_num(v) return type(v) == "number" and v == v end
local function num(v, lo, hi, name)
  if not is_num(v) or v < lo or v > hi then fail(name .. " 要是 " .. lo .. "–" .. hi .. " 的数") end
  return v
end
local function is_list(v)                 -- JSON 数组（空对象带 json.object 元表，不算）
  if type(v) ~= "table" or (json and getmetatable(v) == json.object) then return false end
  local n = 0
  for _ in pairs(v) do n = n + 1 end
  return n == #v
end
local function is_obj(v) return type(v) == "table" and (not is_list(v) or (next(v) == nil and json and getmetatable(v) == json.object)) end
local function is_int(v) return is_num(v) and v == floor(v) end

local function stick_raw(v)
  return v >= 0 and floor(v * 32767 + 0.5) or floor(v * 32768 + 0.5)
end

-- 时长 → 拍（1/3 毫秒）：数字是毫秒，"Nf" 是帧
local function dur_beats(v, fps, name)
  if type(v) == "string" then
    local s = v:lower():match("^%s*(.-)%s*$")
    local frames = s:sub(-1) == "f" and tonumber(s:sub(1, -2)) or nil
    if not frames or frames ~= frames then fail(name .. ' 写毫秒数，或 "2f" 这样的帧数') end
    if frames < 0 or frames > 36000 then fail(name .. " 的帧数超出 0–36000") end
    return floor(frames * (3000 // fps) + 0.5)
  end
  if not is_num(v) or v < 0 then fail(name .. ' 写毫秒数，或 "2f" 这样的帧数') end
  return floor(v * 3 + 0.5)
end
local function beats_ms(t) return (2 * t + 3) // 6 end
M.beats_ms = beats_ms

local function sb(v) return v > 127 and v - 256 or v end
local function rec(dt, op, a, b, c) return string.pack(REC, dt, op, a or 0, sb(b or 0), sb(c or 0)) end
local function with_dt(s, dt) return string.pack("<I2", dt) .. s:sub(3) end

local function btn(name)
  local bit = type(name) == "string" and BUTTONS[name:lower()]
  if not bit then fail("没有手柄键 " .. tostring(name)) end
  return bit
end

local function pad_stick(side, x, y)
  local xu, yu = x & 0xFFFF, y & 0xFFFF
  return rec(0, OP_PAD_STICK_X, side, xu & 0xFF, xu >> 8) .. rec(0, OP_PAD_STICK, side, yu & 0xFF, yu >> 8)
end
local function pad_seg(ch, curve, data, flags)
  local t = {rec(0, OP_PAD_SEG, ch, curve + 16 * (flags or 0), #data)}
  for _, d in ipairs(data) do
    local p = d[1] & 0xFFFF
    t[#t + 1] = rec(0, OP_PAD_DATA, p & 0xFF, p >> 8, d[2] & 0xFF)
  end
  return table.concat(t)
end
local function pad_ramp(ch, x, y, ms, smooth, dz)
  return pad_seg(ch, CURVE_RAMP, {{x, 0}, {y, 0}, {ms, 0}}, (smooth and SEG_SMOOTH or 0) | (dz and SEG_DEADZONE or 0))
end
local function osc_stick(ch, period, ms, x, y, f0, f1, dz)
  return pad_seg(ch, CURVE_OSC, {{period, 0}, {ms, 0}, {x[1], x[3]}, {x[2], 255 - f0}, {x[4], 255 - f1},
                                 {y[1], y[3]}, {y[2], 0}, {y[4], 0}}, dz and SEG_DEADZONE or 0)
end

local function xy(a)
  local has_dir, has_xy = a.dir ~= nil, a.x ~= nil or a.y ~= nil
  if has_dir == has_xy then fail('方向写 "dir"（加力度 "r"），或者写 "x"、"y"，二选一') end
  if has_dir then
    local u = type(a.dir) == "string" and DIR_XY[a.dir:lower()]
    if not u then fail("没有方向 " .. tostring(a.dir)) end
    local r = num(a.r == nil and 1 or a.r, 0, 1, "r")
    return u[1] * r, u[2] * r
  end
  if a.r ~= nil then fail('"r" 只和 "dir" 一起用') end
  return num(a.x, -1, 1, "x"), num(a.y, -1, 1, "y")
end

-- 一个动作 → 时长（拍，UNTIL = 一直）、emit(t, out)：往 out 里放 {开始时刻（拍）, 记录}
local function leaf(P, k, v, a)
  local smooth = false
  if type(v) == "string" and k ~= "btn" and k ~= "btn_down" and k ~= "btn_up" and k ~= "mash" then
    v = v:lower()                         -- 通道名不分大小写（按钮名在 btn() 里转）
  end
  if a.ease ~= nil then
    if a.ease ~= "linear" and a.ease ~= "smooth" then fail('ease 只认 "linear" / "smooth"') end
    smooth = a.ease == "smooth"
  end
  local function dur(key, default, lo, until_ok)
    local x = a[key]
    if x == nil then x = default end
    if x == nil then fail('要写 "' .. key .. '"（多久）') end
    if x == "until" then
      if not until_ok then fail('"' .. key .. '" 不能写 "until"') end
      return UNTIL
    end
    local b = dur_beats(x, P.fps, key)
    local ms = beats_ms(b)
    if ms < (lo or 0) or ms > DUR_MAX_MS then fail(key .. " 要在 " .. (lo or 0) .. "–" .. DUR_MAX_MS .. " 毫秒之间") end
    return b
  end
  local function hold_stick(side, x, y)
    local rx, ry = stick_raw(x), stick_raw(y)
    if P.dz then return pad_seg(CH[side], CURVE_HOLD, {{rx, 0}, {ry, 0}}, SEG_DEADZONE) end
    return pad_stick(SIDES[side], rx, ry)
  end
  if k == "btn" then
    local bit, d = btn(v), dur("dur", DEFAULT_TAP)
    return d, function(t, out)
      out[#out + 1] = {t, rec(0, OP_PAD_DOWN, bit)}
      out[#out + 1] = {t + d, rec(0, OP_PAD_UP, bit)}
    end
  end
  if k == "btn_down" or k == "btn_up" then
    local s = rec(0, k == "btn_down" and OP_PAD_DOWN or OP_PAD_UP, btn(v))
    return 0, function(t, out) out[#out + 1] = {t, s} end
  end
  if k == "mash" then
    local bit = btn(v)
    local hz = num(a.hz == nil and MASH_HZ or a.hz, 1, P.fps / 2, "hz")
    local d = dur("dur", nil, 1, true)
    local s = pad_seg(bit, CURVE_OSC, {{floor(1000 / hz + 0.5), 0}, {d == UNTIL and DUR_UNTIL or beats_ms(d), 0}})
    return d, function(t, out) out[#out + 1] = {t, s} end
  end
  if k == "trigger" then
    if type(v) ~= "string" or not TRIGGERS[v] then fail("没有扳机 " .. tostring(v) .. "，可选：lt、rt") end
    local val = floor(num(a.value, 0, 1, "value") * 255 + 0.5)
    local d = dur("dur", 0)
    local s = beats_ms(d) > 0 and pad_ramp(CH[v], val, 0, beats_ms(d), smooth, false) or rec(0, OP_PAD_TRIGGER, TRIGGERS[v], val)
    return d, function(t, out) out[#out + 1] = {t, s} end
  end
  if (k == "stick" or k == "flick" or k == "motion" or k == "circle") and (type(v) ~= "string" or not SIDES[v]) then
    fail("没有摇杆 " .. tostring(v) .. "，可选：left、right")
  end
  if k == "stick" then
    local x, y = xy(a)
    local d = dur("dur", 0)
    local s = beats_ms(d) > 0 and pad_ramp(CH[v], stick_raw(x), stick_raw(y), beats_ms(d), smooth, P.dz) or hold_stick(v, x, y)
    return d, function(t, out) out[#out + 1] = {t, s} end
  end
  if k == "flick" then
    local x, y = xy(a)
    local d = dur("dur", DEFAULT_FLICK)
    local go, back = hold_stick(v, x, y), hold_stick(v, 0, 0)
    return d, function(t, out)
      out[#out + 1] = {t, go}
      out[#out + 1] = {t + d, back}
    end
  end
  if k == "motion" then
    local seq = a.seq
    local ok = type(seq) == "string" and #seq >= 1 and #seq <= SEQ_MAX
    if ok then
      for ch in seq:gmatch(".") do
        if NUMPAD[ch] == nil then ok = false end
      end
    end
    if not ok then fail("seq 写 1–" .. SEQ_MAX .. ' 个数字键盘方向（1–9，5 是中），如 "236"') end
    local r = num(a.r == nil and 1 or a.r, 0, 1, "r")
    local step = dur("step", DEFAULT_STEP, 1)
    local holds = {}
    for ch in seq:gmatch(".") do
      local u = NUMPAD[ch] and DIR_XY[NUMPAD[ch]] or {0, 0}
      holds[#holds + 1] = hold_stick(v, u[1] * r, u[2] * r)
    end
    local back, n = hold_stick(v, 0, 0), #seq
    local bit = a.hit ~= nil and btn(a.hit) or nil
    local tap = dur_beats(DEFAULT_TAP, P.fps, "dur")
    local d = n * step
    if bit and (n - 1) * step + tap > d then d = (n - 1) * step + tap end
    return d, function(t, out)
      for i, h in ipairs(holds) do out[#out + 1] = {t + (i - 1) * step, h} end
      if bit then out[#out + 1] = {t + (n - 1) * step, rec(0, OP_PAD_DOWN, bit)} end
      out[#out + 1] = {t + n * step, back}
      if bit then out[#out + 1] = {t + (n - 1) * step + tap, rec(0, OP_PAD_UP, bit)} end
    end
  end
  if k == "circle" then
    local frm, deg = a.from, nil
    if frm == nil then frm = "right" end
    if type(frm) == "string" then
      deg = DIR_DEG[frm:lower()]
      if not deg then fail("没有方向 " .. frm) end
    else
      deg = num(frm, -360, 360, "from")
    end
    local cw = a.cw
    if cw == nil then cw = true end
    if type(cw) ~= "boolean" then fail("cw 要是 true / false") end
    local amp = stick_raw(num(a.r == nil and 1 or a.r, 0, 1, "r"))
    local d = dur("dur", nil, 1, true)
    local ms, period
    if d == UNTIL then
      if a.turns ~= nil or a.period == nil then fail('dur 是 "until" 时写 "period"（一圈多久），不写 turns') end
      ms, period = DUR_UNTIL, beats_ms(dur_beats(a.period, P.fps, "period"))
    else
      if a.period ~= nil then fail('"period" 只和 dur "until" 一起用；有具体时长时写 turns') end
      ms = beats_ms(d)
      period = floor(ms / num(a.turns == nil and 1 or a.turns, 0.125, 20, "turns") + 0.5)
    end
    if period < 2 or period > 65535 then fail("转一圈要 2–65535 毫秒，现在是 " .. period) end
    local ph = floor((deg % 360) / 360 * 65536 + 0.5) & 0xFFFF
    local f = cw and -1 or 1
    local s = osc_stick(CH[v], period, ms, {0, amp, f, (ph + 16384) & 0xFFFF}, {0, amp, f, ph}, 255, 255, P.dz)
    return d, function(t, out) out[#out + 1] = {t, s} end
  end
  if k == "wave" then
    local stick = type(v) == "string" and SIDES[v] ~= nil
    if not stick and (type(v) ~= "string" or not TRIGGERS[v]) then fail("没有通道 " .. tostring(v) .. "，可选：left、right、lt、rt") end
    local period = a.period ~= nil and beats_ms(dur_beats(a.period, P.fps, "period")) or nil
    if not period or period < 2 or period > 65535 then fail('要写 "period"（一个周期多久，2–65535 毫秒）') end
    local d = dur("dur", nil, 1, true)
    local ms = d == UNTIL and DUR_UNTIL or beats_ms(d)
    local fade = a.fade
    if fade == nil then fade = {1, 1} end
    if not is_list(fade) or #fade ~= 2 then fail("fade 写 [起, 止]，各 0–1") end
    local f0, f1 = floor(num(fade[1], 0, 1, "fade") * 255 + 0.5), floor(num(fade[2], 0, 1, "fade") * 255 + 0.5)
    local function comp(o, is_stick, built)   -- built：自己拼的表（扳机的四个字段），不用查是不是对象
      if o == nil then return {0, 0, 0, 0} end
      if not built and not is_obj(o) then fail('分量只有 "c" 中心、"a" 幅度、"f" 倍频、"phase" 相位') end
      for key in pairs(o) do
        if key ~= "c" and key ~= "a" and key ~= "f" and key ~= "phase" then fail('分量只有 "c" 中心、"a" 幅度、"f" 倍频、"phase" 相位') end
      end
      local fq = o.f
      if fq == nil then fq = 1 end
      if not is_int(fq) or fq < -8 or fq > 8 then fail("f 要是 −8–8 的整数") end
      fq = floor(fq)
      local ph = floor((num(o.phase == nil and 0 or o.phase, -360, 360, "phase") % 360) / 360 * 65536 + 0.5) & 0xFFFF
      if is_stick then
        return {stick_raw(num(o.c == nil and 0 or o.c, -1, 1, "c")), stick_raw(num(o.a == nil and 1 or o.a, 0, 1, "a")), fq, ph}
      end
      return {floor(num(o.c == nil and 0 or o.c, 0, 1, "c") * 255 + 0.5), floor(num(o.a == nil and 1 or o.a, 0, 1, "a") * 255 + 0.5), fq, ph}
    end
    local s
    if stick then
      if a.c ~= nil or a.a ~= nil or a.f ~= nil or a.phase ~= nil then fail('摇杆的摆动写 "x"、"y" 两个分量') end
      if a.x == nil and a.y == nil then fail('至少写 "x" 或 "y" 一个分量') end
      s = osc_stick(CH[v], period, ms, comp(a.x, true), comp(a.y, true), f0, f1, P.dz)
    else
      if a.x ~= nil or a.y ~= nil then fail('扳机的摆动直接写 "c" "a" "f" "phase"') end
      local c = comp({c = a.c, a = a.a, f = a.f, phase = a.phase}, false, true)
      s = pad_seg(CH[v], CURVE_OSC, {{period, 0}, {ms, 0}, {c[1], c[3]}, {c[2], 255 - f0}, {c[4], 255 - f1}})
    end
    return d, function(t, out) out[#out + 1] = {t, s} end
  end
  if k == "path" then
    local trig = type(v) == "string" and TRIGGERS[v] ~= nil
    if not trig and (type(v) ~= "string" or not SIDES[v]) then fail("没有通道 " .. tostring(v) .. "，可选：left、right、lt、rt") end
    local pts, width = a.pts, trig and 2 or 3
    if not is_list(pts) or #pts < 2 or #pts > PTS_MAX then fail("pts 要 2–" .. PTS_MAX .. " 个点") end
    local prev, vals, times = -1, {}, {}
    for j, pt in ipairs(pts) do
      if not is_list(pt) or #pt ~= width then fail("pts 第 " .. j .. " 个点要是 " .. (trig and "[时刻, 值]" or "[时刻, x, y]")) end
      local tm = pt[1]
      if not is_int(tm) or tm < 0 then fail("pts 第 " .. j .. " 个点的时刻要是不小于 0 的整数毫秒") end
      tm = floor(tm)
      if (j == 1 and tm ~= 0) or tm <= prev or tm - math.max(prev, 0) > 65535 then
        fail("pts 的时刻从 0 起、严格递增、相邻不超过 65535 毫秒（第 " .. j .. " 个点）")
      end
      prev, times[j] = tm, tm
      if trig then vals[j] = {floor(num(pt[2], 0, 1, "值") * 255 + 0.5), 0}
      else vals[j] = {stick_raw(num(pt[2], -1, 1, "x")), stick_raw(num(pt[3], -1, 1, "y"))} end
    end
    local first
    if trig then first = rec(0, OP_PAD_TRIGGER, TRIGGERS[v], vals[1][1])
    elseif P.dz then first = pad_seg(CH[v], CURVE_HOLD, {{vals[1][1], 0}, {vals[1][2], 0}}, SEG_DEADZONE)
    else first = pad_stick(SIDES[v], vals[1][1], vals[1][2]) end
    local ramps = {}
    for j = 2, #pts do ramps[j - 1] = pad_ramp(CH[v], vals[j][1], vals[j][2], times[j] - times[j - 1], false, P.dz and not trig) end
    return times[#times] * 3, function(t, out)
      out[#out + 1] = {t, first}
      for j, s in ipairs(ramps) do out[#out + 1] = {t + times[j] * 3, s} end
    end
  end
  if k == "neutral" then
    if v ~= true then fail("neutral 只能是 true") end
    local s = rec(0, OP_RELEASE_ALL)
    return 0, function(t, out) out[#out + 1] = {t, s} end
  end
  -- wait
  if v == "until" then return UNTIL, function() end end
  local b = dur_beats(v, P.fps, "wait")
  if beats_ms(b) > WAIT_MAX_MS then fail("wait 最长 " .. WAIT_MAX_MS .. " 毫秒") end
  return b, function() end
end

local seq_dur

local function node_dur(n)
  if n.k == "leaf" then return n.d end
  if n.k == "par" then
    local m = 0
    for _, lane in ipairs(n.lanes) do
      local d = seq_dur(lane)
      if d == UNTIL then return UNTIL end
      if d > m then m = d end
    end
    return m
  end
  local d = seq_dur(n.body)
  return d == UNTIL and UNTIL or d * n.n
end

seq_dur = function(seq)
  local total = 0
  for _, n in ipairs(seq) do
    local d = node_dur(n)
    if d == UNTIL then return UNTIL end
    total = total + d
  end
  return total
end

-- 一串动作 → 节点（async 已改写成「同时」）。what：「动作」/「步骤」
local function parse_seq(steps, P, depth, what)
  if not is_list(steps) then fail(what .. "要是列表") end
  local nodes = {}
  for i, a0 in ipairs(steps) do
    local ok, e = pcall(function()
      P.n = P.n + 1
      if P.n > 2000 then fail("动作太多（最多 2000 个，含嵌套的）") end
      if P.yield then P.yield() end
      if not is_obj(a0) then fail("要是对象") end
      local a = {}
      for key, val in pairs(a0) do a[key] = val end
      local label
      if P.macro then
        label, a.label = a.label, nil
        if label ~= nil and (type(label) ~= "string" or #label > LABEL_MAX) then fail("label 要是不超过 " .. LABEL_MAX .. " 字节的文字") end
      end
      local is_async = a.async
      a.async = nil
      if is_async == nil then is_async = false end
      if type(is_async) ~= "boolean" then fail("async 要是 true / false") end
      if P.macro and a["repeat"] ~= nil then
        for key in pairs(a) do
          if key ~= "repeat" and key ~= "steps" then fail("repeat 没有字段 " .. key) end
        end
        local n = a["repeat"]
        if not is_int(n) or n < 1 or n > REPEAT_MAX then fail("repeat 要是 1–" .. REPEAT_MAX .. " 的整数") end
        if depth >= DEPTH_MAX then fail("嵌套最多 " .. DEPTH_MAX .. " 层") end
        if is_async then fail("repeat 不能带 async：把它放进「同时」的一条轨里") end
        local body = parse_seq(a.steps, P, depth + 1, "步骤")
        if #body == 0 then fail("repeat 里面要有动作") end
        if seq_dur(body) == UNTIL and n > 1 then fail('里面有 "until"（一直做下去）的不能重复') end
        nodes[#nodes + 1] = {k = "rep", n = floor(n), body = body}
        return
      end
      local k, count = nil, 0
      for _, name in ipairs(KINDS) do
        if a[name] ~= nil then k, count = k or name, count + 1 end
      end
      if count ~= 1 then
        if P.macro and count == 0 then
          for key in pairs(a) do
            if KEYBOARD[key] then fail("手柄宏里不能有键盘鼠标步骤 " .. key .. "（键盘宏不写 kind）") end
          end
        end
        fail("要有且只有一种写法：" .. table.concat(KINDS, " / "))
      end
      local v = a[k]
      for key in pairs(a) do
        if key ~= k and not (FIELDS[k] and FIELDS[k][key]) then fail(k .. " 没有字段 " .. key) end
      end
      if k == "together" then
        if is_async then fail("together 不能带 async") end
        if not is_list(v) or #v < 2 or #v > LANES_MAX then fail("together 要 2–" .. LANES_MAX .. " 条轨，每条是一串动作") end
        if depth >= DEPTH_MAX then fail("嵌套最多 " .. DEPTH_MAX .. " 层") end
        local lanes = {}
        for j, lane in ipairs(v) do
          local ok2, e2 = pcall(parse_seq, lane, P, depth + 1, "动作")
          if not ok2 then
            if type(e2) == "table" and e2.pad then fail("第 " .. j .. " 条轨 " .. e2.pad) end
            error(e2, 0)
          end
          lanes[j] = e2
        end
        nodes[#nodes + 1] = {k = "par", lanes = lanes}
        return
      end
      local d, emit = leaf(P, k, v, a)
      if is_async and (not TIMED[k] or d == 0) then fail("这个动作不花时间，不用写 async") end
      nodes[#nodes + 1] = {k = "leaf", d = d, emit = emit, async = is_async, label = label, src = i}
    end)
    if not ok then
      if type(e) == "table" and e.pad then fail("第 " .. i .. " 个" .. what .. "：" .. e.pad) end
      error(e, 0)
    end
    if nodes[#nodes] and nodes[#nodes].src == nil then nodes[#nodes].src = i end
  end
  -- async：它和后面剩下的同时做（从后往前改写）
  for i = #nodes, 1, -1 do
    local n = nodes[i]
    if n.k == "leaf" and n.async then
      n.async = false
      local rest = {}
      for j = i + 1, #nodes do rest[#rest + 1] = nodes[j] end
      for j = #nodes, i, -1 do nodes[j] = nil end
      nodes[i] = #rest > 0 and {k = "par", lanes = {{n}, rest}, src = n.src} or n
    end
  end
  for i = 1, #nodes - 1 do
    if node_dur(nodes[i]) == UNTIL then fail("第 " .. i .. " 个" .. what .. '是 "until"（一直做下去），它只能是这一串的最后一步') end
  end
  return nodes
end

local function finite_end(seq, t)
  local e = t
  for _, n in ipairs(seq) do
    if n.k == "leaf" then
      if n.d == UNTIL then return e end
      t = t + n.d
    elseif n.k == "par" then
      for _, lane in ipairs(n.lanes) do
        local x = finite_end(lane, t)
        if x > e then e = x end
      end
      local d = node_dur(n)
      if d == UNTIL then return e end
      t = t + d
    else
      local body = seq_dur(n.body)
      if body == UNTIL then
        local x = finite_end(n.body, t)
        return x > e and x or e
      end
      t = t + body * n.n
    end
    if t > e then e = t end
  end
  return e
end

local function emit_seq(seq, t, out, P, marks)
  for _, n in ipairs(seq) do
    if marks then marks[#marks + 1] = {t = t, i = n.src, label = n.label} end
    if n.k == "leaf" then
      n.emit(t, out)
      if n.d == UNTIL then return end
      t = t + n.d
    elseif n.k == "par" then
      for li, lane in ipairs(n.lanes) do
        -- 顶层的「不等做完」改写出来的同时：后面那条轨里的步骤仍算顶层的步骤（给进度与 label 用）
        emit_seq(lane, t, out, P, marks and n.src and li == 2 and #n.lanes == 2 and lane[1] and lane[1].src and marks or nil)
      end
      local d = node_dur(n)
      if d == UNTIL then return end
      t = t + d
    else
      local body = seq_dur(n.body)
      for _ = 1, n.n do
        emit_seq(n.body, t, out, P, nil)
        if body == UNTIL then return end
        t = t + body
      end
    end
    if #out > RECORDS_MAX then fail("展开后太长（超过 " .. RECORDS_MAX .. " 条记录）：减少 repeat 的次数") end
    if P.yield then P.yield() end
  end
end

-- 成功返回 c（见文件头），失败返回 nil, 原因
function M.compile(steps, opt, yield)
  opt = opt or {}
  local ok, res = pcall(function()
    local fps = opt.fps == nil and 60 or opt.fps
    if fps ~= 30 and fps ~= 60 and fps ~= 120 then fail("fps 只认 30 / 60 / 120") end
    local dz = opt.deadzone == nil and "none" or opt.deadzone
    if dz ~= "none" and dz ~= "xinput" then fail('deadzone 只认 "none" / "xinput"') end
    local P = {fps = floor(fps), dz = dz == "xinput", macro = opt.macro and true or false, n = 0, yield = yield}
    local seq = parse_seq(steps, P, 0, P.macro and "步骤" or "动作")
    local emits, marks = {}, {}
    emit_seq(seq, 0, emits, P, marks)
    local total = finite_end(seq, 0)
    local order = {}
    for i = 1, #emits do order[i] = i end
    table.sort(order, function(x, y)        -- 同一毫秒的按文档先后
      local tx, ty = beats_ms(emits[x][1]), beats_ms(emits[y][1])
      if tx ~= ty then return tx < ty end
      return x < y
    end)
    local chunks, times, filler, last, nrec, acts = {}, {}, {}, 0, 0, 0
    local function put(t, s, fill)
      chunks[#chunks + 1], times[#times + 1] = s, t
      if fill then filler[#chunks] = true else acts = acts + 1 end
      nrec = nrec + #s // 6
    end
    for _, i in ipairs(order) do
      local t = beats_ms(emits[i][1])
      local gap = t - last
      while gap > DT_MAX do
        last = last + DT_MAX
        put(last, rec(DT_MAX, OP_NOP), true)
        gap = gap - DT_MAX
      end
      put(t, with_dt(emits[i][2], gap))
      last = t
      if yield and (#chunks & 63) == 0 then yield() end
    end
    local tail = beats_ms(total) - last
    while tail > 0 do
      local n = tail > DT_MAX and DT_MAX or tail
      last = last + n
      put(last, rec(n, OP_NOP), true)
      tail = tail - n
    end
    if nrec > RECORDS_MAX then fail("展开后太长（超过 " .. RECORDS_MAX .. " 条记录）") end
    for _, m in ipairs(marks) do m.t = beats_ms(m.t) end
    return {chunks = chunks, times = times, filler = filler, acts = acts, ms = beats_ms(total),
            until_ = seq_dur(seq) == UNTIL, count = P.n, marks = marks, records = nrec}
  end)
  if ok then
    res["until"] = res.until_
    res.until_ = nil
    return res
  end
  if type(res) == "table" and res.pad then return nil, res.pad end
  error(res, 0)
end

function M.records(c) return table.concat(c.chunks) end

-- 试走用：按时刻列出每条通道做什么（最多 limit 行），如 "67 ms  x  按下"、"0 ms  right  osc 周期 4000 共 4000"
local CH_NAME = {[16] = "lt", [17] = "rt", [18] = "left", [19] = "right"}
for name, bit in pairs(BUTTONS) do CH_NAME[bit] = name end
local CURVE_NAME = {[0] = "hold", "ramp", "osc"}
local function s16(v) return v > 32767 and v - 65536 or v end
function M.describe(c, limit)
  local out, px = {}, {}
  for i, s in ipairs(c.chunks) do
    if #out >= limit then break end
    if not c.filler[i] then
      local _, op, a, b, cc = string.unpack(REC, s)
      local t, line = c.times[i] .. " ms  ", nil
      if op == OP_PAD_DOWN or op == OP_PAD_UP then line = CH_NAME[a] .. "  " .. (op == OP_PAD_DOWN and "按下" or "松开")
      elseif op == OP_PAD_TRIGGER then line = (a == 1 and "rt" or "lt") .. "  到 " .. (b & 0xFF)
      elseif op == OP_PAD_STICK_X then
        local _, _, _, yb, yc = string.unpack(REC, s, 7)
        line = (a == 1 and "right" or "left") .. "  到 " .. s16((b & 0xFF) | ((cc & 0xFF) << 8)) .. ", " .. s16((yb & 0xFF) | ((yc & 0xFF) << 8))
      elseif op == OP_RELEASE_ALL then line = "全部  回中"
      elseif op == OP_PAD_SEG then
        local p = {}
        for j = 1, cc & 0xFF do
          local _, _, da, db = string.unpack(REC, s, 1 + 6 * j)
          p[j] = (da & 0xFF) | ((db & 0xFF) << 8)
        end
        local curve = b & 0x0F
        line = CH_NAME[a] .. "  " .. CURVE_NAME[curve]
        if curve == CURVE_OSC then line = line .. " 周期 " .. p[1] .. (p[2] == DUR_UNTIL and " 一直" or " 共 " .. p[2])
        elseif curve == CURVE_RAMP then line = line .. " 到 " .. (a >= 18 and (s16(p[1]) .. ", " .. s16(p[2])) or p[1]) .. " 用 " .. p[3]
        else line = line .. " " .. (a >= 18 and (s16(p[1]) .. ", " .. s16(p[2])) or p[1]) end
      end
      if line then out[#out + 1] = t .. line end
    end
  end
  return out
end

return M
