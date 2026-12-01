-- 宏播放器：播宏 JSON v1（docs/web.md 第 7 节、web/spec/macro.schema.json）。
-- 宏文件：/fs/data/macro/<宏名>.json（fs.*）与卡上 /sd/stick/data/macro/<宏名>.json（sd.*）；文件名就是宏名。
-- BOOT：单击 = 运行（once 跑一遍、loop 开）；运行中单击 = 停止并复位；双击 = 换下一个宏；急停的那一按 = 停止并复位。
-- 主机 / 网页：POST /v1/apps/msg 的 data = {"cmd":"select"|"run"|"stop"|"reload", ...}；状态看 /v1/monitor，事件看 /v1/apps/events。
-- 执行方式：逐步发 hid.*，等队列空了再走下一步；等待用定时器（不占 HID 队列），所以停止最多晚一步（打字按 16 字符一批）。

local REC = "<I2BBbb"                    -- 时间线记录：dt, op, a, b, c（docs/lua.md 5.9）
local OP_ABS_X, OP_MOVETO, ABS_MAX = 9, 10, 32767
local POLL_MS = 10                       -- 等 HID 队列空的查询间隔
local TYPE_CHUNK = 16                    -- 打字每批入队的字符数
local FILE_MAX = 16 * 1024
local DEPTH_MAX = 4
local CURRENT = "_current.json"          -- 当前宏 {"where","name"}，给主机与网页读（kv 的 cur 是备份）

-- ---- 按键写法（同主机 host/stick/macro.py 与 SDK parse_key：标准 87 键） ----
local KEYS87 = {}
for c in ("ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"):gmatch(".") do KEYS87[c] = true end
for i = 1, 12 do KEYS87["F" .. i] = true end
for n in ("ESC BACKSPACE TAB SPACE ENTER MINUS EQUAL LBRACKET RBRACKET BACKSLASH SEMICOLON QUOTE GRAVE COMMA " ..
          "PERIOD SLASH CAPSLOCK PRINTSCREEN SCROLLLOCK PAUSE INSERT HOME PGUP DELETE END PGDN RIGHT LEFT DOWN UP " ..
          "LCTRL LSHIFT LALT LGUI RCTRL RSHIFT RALT RGUI MENU"):gmatch("%S+") do
  KEYS87[n] = true
end
local MOD_KEY = {ctrl = "LCTRL", shift = "LSHIFT", alt = "LALT", gui = "LGUI",
                 rctrl = "RCTRL", rshift = "RSHIFT", ralt = "RALT", rgui = "RGUI"}
local CHAR = {}                          -- 单个符号 → {键名, 要不要 Shift}（美式布局）
for _, p in ipairs({{"-", "_", "MINUS"}, {"=", "+", "EQUAL"}, {"[", "{", "LBRACKET"}, {"]", "}", "RBRACKET"},
                    {"\\", "|", "BACKSLASH"}, {";", ":", "SEMICOLON"}, {"'", "\"", "QUOTE"}, {"`", "~", "GRAVE"},
                    {",", "<", "COMMA"}, {".", ">", "PERIOD"}, {"/", "?", "SLASH"}}) do
  CHAR[p[1]] = {p[3], false}
  CHAR[p[2]] = {p[3], true}
end
local DIGITS, SHIFTED = "1234567890", "!@#$%^&*()"
for i = 1, 10 do CHAR[SHIFTED:sub(i, i)] = {DIGITS:sub(i, i), true} end

local function trim(s) return (s:gsub("^%s+", ""):gsub("%s+$", "")) end

-- "ctrl+shift+s" → 键名, 修饰名数组；坏了返回 nil, 原因
local function parse_key(s)
  if type(s) ~= "string" or trim(s) == "" then return nil, "按键要是非空字符串" end
  local heads, main = {}, nil
  if s == "+" or s:sub(-2) == "++" then
    main = "+"
    local head = s == "+" and "" or s:sub(1, -3)
    if head ~= "" then
      for p in (head .. "+"):gmatch("([^+]*)%+") do heads[#heads + 1] = p end
    end
  else
    for p in (s .. "+"):gmatch("([^+]*)%+") do heads[#heads + 1] = p end
    main = table.remove(heads)
  end
  local mods, seen = {}, {}
  for _, p in ipairs(heads) do
    local n = trim(p):lower()
    if not MOD_KEY[n] then return nil, "未知修饰名 " .. trim(p) end
    if not seen[n] then seen[n] = true; mods[#mods + 1] = n end
  end
  local m = main == "+" and "+" or trim(main)
  if m == "" then return nil, "缺键名：" .. s end
  if KEYS87[m:upper()] then return m:upper(), mods end
  local c = #m == 1 and CHAR[m]
  if c then
    if c[2] and not seen.shift then mods[#mods + 1] = "shift" end
    return c[1], mods
  end
  return nil, "未知键名 " .. m
end

-- down / up 的一个键：87 键名、修饰名（shift → LSHIFT）或不用 Shift 的单个符号
local function single(s)
  if type(s) ~= "string" then return nil, "按键要是字符串" end
  local l = trim(s):lower()
  if MOD_KEY[l] then return MOD_KEY[l] end
  local k, mods = parse_key(s)
  if not k then return nil, mods end
  if #mods > 0 then return nil, "按住 / 松开只写一个键：" .. s end
  return k
end

local KINDS = {"key", "down", "up", "type", "wait", "move", "moveto", "click", "press", "release", "scroll", "repeat"}
local BUTTONS = {left = true, right = true, middle = true, back = true, forward = true}
local held_btn = {}   -- 宏按住、还没松开的鼠标键：停下 / 出错时松开
local function kind(s)
  if type(s) ~= "table" then return nil end
  for _, k in ipairs(KINDS) do
    if s[k] ~= nil then return k end
  end
end

-- 检查步骤并算展开后的步数；坏了返回 nil, "steps[3].steps[0]：原因"（下标从 0 起，同主机）
local function check(steps, depth, path, yield)
  if type(steps) ~= "table" or #steps == 0 then return nil, path .. "：要是非空数组" end
  local n = 0
  for i, s in ipairs(steps) do
    if yield then yield() end
    local p = path .. "[" .. (i - 1) .. "]"   -- 只在出错与下钻时用（Lua 字符串拼接便宜，主要省的是分段让出）
    local k = kind(s)
    if not k then return nil, p .. "：不认识的步骤" end
    if k == "repeat" then
      local r = s["repeat"]
      if math.type(r) ~= "integer" or r < 1 or r > 1000 then return nil, p .. "：repeat 要是 1–1000 的整数" end
      if depth >= DEPTH_MAX then return nil, p .. "：repeat 最多嵌套 " .. DEPTH_MAX .. " 层" end
      local sub, err = check(s.steps, depth + 1, p .. ".steps", yield)
      if not sub then return nil, err end
      n = n + r * sub
    else
      local ok, err = true, nil
      if k == "key" then ok, err = parse_key(s.key)
      elseif k == "down" or k == "up" then ok, err = single(s[k]) end
      if not ok then return nil, p .. "：" .. err end
      n = n + 1
    end
  end
  return n
end

-- ---- 屏幕（监视页右边） ----
local function cut(s, n)                 -- 按 UTF-8 字节截断，不切开汉字
  s = tostring(s or "")
  if #s <= n then return s end
  local i = n
  while i > 0 and ((s:byte(i + 1) or 0) & 0xC0) == 0x80 do i = i - 1 end
  return s:sub(1, i)
end

local cur = nil      -- 当前宏 {where, name, doc, mode, total, text}；读不了时 {where, name, err}
local run = nil      -- 正在跑 {m, trial, mode, stack, i, round, t, typing, t0}
local warned = false

local function src(where) return where == "sd" and "TF 卡" or "设备" end

local function show(t)
  local m = t.m or cur
  monitor.set{name = cut(m and m.name or "宏播放器", 48),   -- 名字、大字放不下屏幕会滚动，不用省略
              mode = t.badge or (m and m.mode == "loop" and "LOOP") or (m and "单次") or "",
              source = m and src(m.where) or "", state = t.state or "ready",
              title = t.title and cut(t.title, 48) or nil,
              line1 = cut(t.line1, 48), line2 = cut(t.line2, 48), progress = t.progress}
end

local function show_idle(line1)
  if not cur then
    show{title = "没有宏", line1 = line1 or "stick macro put <文件>", line2 = "或在网页上新建"}
  elseif cur.err then
    show{state = "error", title = "宏有错", line1 = cur.err, line2 = "改好后 reload，或双击换下一个"}
  else
    show{title = cur.name, line1 = line1 or (cur.total .. " 步 · " .. src(cur.where)),
         line2 = "单击运行 · 双击换下一个"}
  end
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

-- 加载（读文件、解析 JSON、检查步骤）放进协程，分好几次回调做完：每段之间让出一次，检查步骤时每 SLICE_MS 毫秒再让出。
-- 200 ms 回调时限按墙钟算，Lua 任务优先级低，HTTP 忙时一次 30 ms 的活也可能拖过 200 ms，整个应用进 error（12-01 实测：
-- 271 步的宏在网页轮询时选不上、播放器出错）。分小段后哪段都离时限很远。
local SLICE_MS = 20

local function load_read(where, name)
  local s, err = read_file(where, name)
  local cached = false
  if not s and where == "sd" and err ~= "not_found" then   -- 卡被拔、读卡出错：用选它时存在 kv 里的副本
    local c = kv.get("sd_cache")
    if type(c) == "table" and c.name == name and type(c.text) == "string" then s, cached = c.text, true end
  end
  if not s then return nil, src(where) .. "上读不到 " .. name .. "（" .. tostring(err) .. "）" end
  if #s > FILE_MAX then return nil, name .. " 超过 16 KB" end
  return s, cached
end

local function load_body(where, name)
  local s, cached = load_read(where, name)
  if not s then return nil, cached end
  coroutine.yield()
  local ok, doc = pcall(json.decode, s)
  if not ok or type(doc) ~= "table" then return nil, name .. " 不是合法 JSON" end
  if doc.v ~= 1 then return nil, name .. "：v 要是 1" end
  local mode = doc.mode
  if mode == nil or mode == json.null then mode = "once" end
  if mode ~= "once" and mode ~= "loop" then return nil, name .. "：mode 只认 once / loop" end
  coroutine.yield()
  local t0 = sys.uptime_ms()
  local function yield()
    if sys.uptime_ms() - t0 >= SLICE_MS then coroutine.yield(); t0 = sys.uptime_ms() end
  end
  local total, cerr = check(doc.steps, 0, "steps", yield)
  if not total then return nil, name .. "：" .. cerr end
  return {where = where, name = name, doc = doc, mode = mode, total = total, text = s, cached = cached}
end

-- 做完调 cb(m) 或 cb(nil, err)。新的加载开始，旧的作废（连续双击换宏、连着选）
local loading = 0
local function load_async(where, name, cb)
  loading = loading + 1
  local my = loading
  local co = coroutine.create(load_body)
  local first = true
  local function step()
    if my ~= loading then return end
    local ok, a, b
    if first then first = false; ok, a, b = coroutine.resume(co, where, name)
    else ok, a, b = coroutine.resume(co) end
    if not ok then cb(nil, name .. "：" .. tostring(a)) return end
    if coroutine.status(co) == "dead" then cb(a, b) else timer.after(0, step) end
  end
  timer.after(0, step)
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

local function save_current(m)
  local c = {where = m.where, name = m.name}
  kv.set("cur", c)
  if m.where == "sd" and not m.cached then kv.set("sd_cache", {name = m.name, text = m.text}) end
  local text = json.encode(c)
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

-- ---- 执行 ----
local function hid_msg(err)
  local e = tostring(err)
  if e:find("locked", 1, true) then return "hid 已上锁（急停过）：按一下 BOOT 恢复" end
  if e:find("not_mounted", 1, true) then return "电脑没认到 HID：插好或唤醒电脑" end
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

local function bad(msg) error(msg, 0) end   -- 步骤写法不对：抛不带位置的错

-- 执行一步：入队 HID 动作，返回 (之后要等的毫秒, 说明)；不认识或写法不对抛错
local function exec(r, s)
  local k = kind(s)
  local v = s[k]
  if k == "key" then
    local key, mods = parse_key(v)
    if not key then error(mods, 0) end
    hid.tap(key, #mods > 0 and mods or nil)
    return 0, "按键 " .. v
  elseif k == "down" or k == "up" then
    local key, err = single(v)
    if not key then error(err, 0) end
    if k == "down" then hid.down(key) else hid.up(key) end
    return 0, (k == "down" and "按住 " or "松开 ") .. v
  elseif k == "type" then
    if type(v) ~= "string" or v == "" then error("type 要是非空字符串", 0) end
    r.typing = {s = v, pos = 1}
    return 0, "打字 " .. (v:gsub("%c", " "))
  elseif k == "wait" then
    local ms = v
    if type(v) == "table" then
      if math.type(v[1]) ~= "integer" or math.type(v[2]) ~= "integer" or v[1] > v[2] then
        bad("wait 区间要是 [最小, 最大] 整数毫秒")
      end
      ms = math.random(v[1], v[2])
    end
    if math.type(ms) ~= "integer" or ms < 0 then error("wait 要是整数毫秒或 [最小, 最大]", 0) end
    return ms, "等 " .. ms .. " ms"
  elseif k == "move" then
    if type(v) ~= "table" then error("move 要是 [dx, dy]", 0) end
    hid.move(v[1], v[2])
    return 0, "移动 " .. tostring(v[1]) .. ", " .. tostring(v[2])
  elseif k == "moveto" then
    if type(v) ~= "table" or type(v[1]) ~= "number" or type(v[2]) ~= "number" then
      bad("moveto 要是 [x%, y%]")
    end
    local x, y = pct(v[1]), pct(v[2])
    hid.play(string.pack(REC, 0, OP_ABS_X, x & 0xFF, x >> 8, 0) .. string.pack(REC, 0, OP_MOVETO, y & 0xFF, y >> 8, 0))
    return 0, string.format("移到 %g%%, %g%%", v[1], v[2])
  elseif k == "click" then
    local n = s.n
    if n == nil then n = 1 end
    if type(v) ~= "string" or math.type(n) ~= "integer" or n < 1 or n > 10 then
      bad("click 要写鼠标键名，n 是 1–10")
    end
    for _ = 1, n do hid.click(v) end
    return 0, "点击 " .. v .. (n > 1 and (" ×" .. n) or "")
  elseif k == "press" or k == "release" then   -- 鼠标键按住 / 松开（拖动、画线）
    if not BUTTONS[v] then bad(k .. " 要写鼠标键名") end
    if k == "press" then hid.press(v); held_btn[v] = true else hid.release(v); held_btn[v] = nil end
    return 0, (k == "press" and "按住鼠标 " or "松开鼠标 ") .. v
  elseif k == "scroll" then
    hid.wheel(v)
    return 0, "滚轮 " .. tostring(v)
  end
  bad("不认识的步骤")
end

local function type_chunk(r)
  local t = r.typing
  local part = t.s:sub(t.pos, t.pos + TYPE_CHUNK - 1)
  t.pos = t.pos + TYPE_CHUNK
  if t.pos > #t.s then r.typing = nil end
  hid.text(part)
end

local function where_text(r)
  local pos = "第 " .. r.i .. "/" .. r.m.total .. " 步"
  if r.mode == "loop" then return "第 " .. r.round .. " 轮 · " .. pos end
  return (r.trial and "试跑 · " or "") .. pos
end

local function halt(why)
  local r = run
  if not r then return end
  run = nil
  if r.t then r.t:cancel() end
  pcall(hid.up, "all")
  for b in pairs(held_btn) do pcall(hid.release, b) end
  held_btn = {}
  app.emit{ev = "stopped", name = r.m.name, where = r.m.where, why = why, round = r.round, step = r.i,
           total = r.m.total, trial = r.trial or nil}
  show{m = r.m, badge = r.trial and "试跑" or nil, state = "stopped", line1 = "停在" .. where_text(r),
       line2 = "单击从第 1 步重新开始"}
end

local function fail(err)
  local r = run
  run = nil
  if r and r.t then r.t:cancel() end
  pcall(hid.up, "all")
  for b in pairs(held_btn) do pcall(hid.release, b) end
  held_btn = {}
  local msg = hid_msg(err)
  app.emit{ev = "error", name = r and r.m.name or nil, message = msg, step = r and r.i or nil}
  show{m = r and r.m or nil, state = "error", title = "出错停下", line1 = r and where_text(r) or "", line2 = msg}
end

local function finish(r)
  run = nil
  local ms = sys.uptime_ms() - r.t0
  app.emit{ev = "done", name = r.m.name, where = r.m.where, steps = r.m.total, ms = ms, trial = r.trial or nil}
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
    if r.mode ~= "loop" then return true end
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
  local ok, res = pcall(step, r)
  if not ok then fail(res) elseif res then finish(r) end
end

local function start(m, trial, by)
  if run then return end
  if not m or m.err then
    local msg = m and m.err or "没有宏：先 stick macro put，或在网页上新建"
    app.emit{ev = "error", message = msg}
    show_idle()
    return
  end
  if not hid.ready() then
    local msg = "HID 没就绪：电脑没认到，或急停后还没按 BOOT 恢复"
    app.emit{ev = "error", name = m.name, message = msg}
    show{m = m, state = "error", title = "不能运行", line1 = m.name, line2 = msg}
    return
  end
  run = {m = m, trial = trial, mode = trial and "once" or m.mode, stack = {{steps = m.doc.steps, i = 0, left = 1}},
         i = 0, round = 1, t0 = sys.uptime_ms(), pump = pump}
  app.emit{ev = "started", name = m.name, where = m.where, mode = run.mode, total = m.total,
           trial = trial or nil, by = by}
  show{m = m, badge = trial and "试跑" or nil, state = "running", line1 = where_text(run), line2 = "开始",
       progress = 0}
  run.t = timer.after(0, pump)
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
    cur = m
    app.emit{ev = "selected", name = m.name, where = m.where, mode = m.mode, total = m.total, by = by}
    show_idle()
    timer.after(0, function() save_current(m) end)   -- 写 Flash 另占一次回调
  end)
end

local pending = nil   -- 正在载入、还没换上的宏（连续双击时从它往后数）
local function select_next()
  local list = list_all()
  if #list == 0 then cur = nil; show_idle(); return end
  local at = pending or cur
  local idx = 0
  for i, e in ipairs(list) do
    if at and e.where == at.where and e.name == at.name then idx = i end
  end
  local e = list[idx % #list + 1]
  pending = e
  show_idle("正在载入 " .. e.name .. "…")
  load_async(e.where, e.name, function(m, err)
    pending = nil
    if not m then                        -- 坏的也显示出来，再双击就跳过它
      cur = {where = e.where, name = e.name, err = err}
      app.emit{ev = "error", name = e.name, where = e.where, message = err}
      show_idle()
      return
    end
    cur = m
    app.emit{ev = "selected", name = m.name, where = m.where, mode = m.mode, total = m.total, by = "boot",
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
    cur = m
    app.emit{ev = "selected", name = m.name, where = m.where, mode = m.mode, total = m.total, reload = true}
    show_idle()
    timer.after(0, function() save_current(m) end)
  end)
end

-- ---- 输入 ----
button.on(function(ev, stop)
  if stop then                           -- 急停的那一按（down、up、click 都带 stop）：停止并复位，别的不做
    if run then halt("estop") end
    return
  end
  if ev == "click" then
    if run then halt("boot") else start(cur, false, "boot") end
  elseif ev == "double" then
    if run then halt("boot") end
    select_next()
  end
end)

app.on_message(function(d)
  if type(d) ~= "table" or type(d.cmd) ~= "string" then
    app.emit{ev = "error", message = "消息要是 {\"cmd\":\"select|run|stop|reload\", ...}"}
    return
  end
  local cmd, name, where = d.cmd, d.name, d.where
  if name == json.null then name = nil end
  if where == nil or where == json.null then where = "fs" end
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
    elseif name ~= nil then              -- 试跑：不改当前宏，按 once 跑一遍（loop 的也只跑一轮）
      load_async(where, name, function(m, err)
        if not m then
          app.emit{ev = "error", name = name, where = where, message = err}
          show_idle("试跑不了：" .. err)
        elseif not run then
          start(m, true, "host")
        end
      end)
    else
      start(cur, false, "host")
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

-- ---- 启动：读 kv 里的当前宏；没有就选第一个（载入同样分段做） ----
do
  local c = kv.get("cur")
  local where, name
  if type(c) == "table" and type(c.name) == "string" then
    where, name = c.where == "sd" and "sd" or "fs", c.name
  else
    local first = list_all()[1]
    if first then where, name = first.where, first.name end
  end
  if name then
    show{title = name, line1 = "正在载入…", line2 = ""}
    local fresh = not (type(c) == "table" and c.name == name)
    load_async(where, name, function(m, err)
      cur = m or {where = where, name = name, err = err}
      show_idle()
      if m and fresh then timer.after(0, function() save_current(m) end) end
    end)
  else
    show_idle()
  end
  print("宏播放器已启动")
end
