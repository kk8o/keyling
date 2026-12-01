-- 时钟：七段大字 HH:MM（用 ui.box 拼段）+ 日期 + 秒进度条。没校时显示「未校时」。
-- 应用区 320×148。七段数字高 80 px，比 48 号字的数字（约 35 px）大一倍多，一臂远也看得清。

local ON, OFF, MUTED = 0xE0B860, 0x262626, 0x8C8C8C
local W, H, T = 50, 80, 10         -- 每位数字的宽、高、笔画粗细
local GAP, COLON = 12, 26          -- 数字间距、冒号占宽
local TOP = 6
local DOT = 13                     -- 冒号两点离数字中线的距离
local SEG_H = (H - 3 * T) // 2     -- 竖段长度

-- 段：a 上 b 右上 c 右下 d 下 e 左下 f 左上 g 中
local SEGS = {
  a = {T, 0, W - 2 * T, T},
  b = {W - T, T, T, SEG_H},
  c = {W - T, 2 * T + SEG_H, T, SEG_H},
  d = {T, H - T, W - 2 * T, T},
  e = {0, 2 * T + SEG_H, T, SEG_H},
  f = {0, T, T, SEG_H},
  g = {T, T + SEG_H, W - 2 * T, T},
}
local ORDER = {"a", "b", "c", "d", "e", "f", "g"}
local GLYPH = {
  ["0"] = "abcdef", ["1"] = "bc", ["2"] = "abdeg", ["3"] = "abcdg", ["4"] = "bcfg",
  ["5"] = "acdfg", ["6"] = "acdefg", ["7"] = "abc", ["8"] = "abcdefg", ["9"] = "abcdfg",
  ["-"] = "g",
}

local total = 4 * W + 3 * GAP + COLON - GAP   -- 冒号两侧不再加间距
local left = (320 - total) // 2

local function make_digit(x0)
  local d = {shown = nil}
  for _, name in ipairs(ORDER) do
    local s = SEGS[name]
    d[name] = ui.box({x = x0 + s[1], y = TOP + s[2], w = s[3], h = s[4], bg = OFF, radius = 2})
  end
  return d
end

local function show_digit(d, ch)
  if d.shown == ch then return end
  d.shown = ch
  local lit = GLYPH[ch] or ""
  for _, name in ipairs(ORDER) do
    d[name]:set({bg = lit:find(name, 1, true) and ON or OFF})
  end
end

-- 位置：H H : M M
local digits, x = {}, left
for i = 1, 4 do
  digits[i] = make_digit(x)
  x = x + W + (i == 2 and 0 or GAP)
  if i == 2 then
    local cx = x + (COLON - T) // 2
    digits.colon = {
      ui.box({x = cx, y = TOP + H // 2 - DOT - T // 2, w = T, h = T, bg = ON, radius = 2}),
      ui.box({x = cx, y = TOP + H // 2 + DOT - T // 2, w = T, h = T, bg = ON, radius = 2}),
    }
    x = x + COLON
  end
end

local date = ui.label({text = "", font = 24, align = "top_mid", y = TOP + H + 8})
local bar = ui.bar({x = 20, y = 134, w = 280, h = 6, radius = 3, min = 0, max = 60, value = 0, color = ON})

local WEEK = {"日", "一", "二", "三", "四", "五", "六"}
local last = nil

local function tick()
  local t = sys.time()
  if not t then
    if last ~= false then
      last = false
      for i = 1, 4 do show_digit(digits[i], "-") end
      for _, c in ipairs(digits.colon) do c:set({opa = 80}) end
      date:set({text = "未校时", color = MUTED})
      bar:set({hidden = true})
    end
    return
  end
  if t == last then return end
  local first = not last
  last = t

  local hms = sys.date("%H%M%S", t)
  for i = 1, 4 do show_digit(digits[i], hms:sub(i, i)) end
  local sec = tonumber(hms:sub(5, 6))
  for _, c in ipairs(digits.colon) do c:set({opa = sec % 2 == 0 and 255 or 90}) end

  if first or sec == 0 then
    local w = tonumber(sys.date("%w", t)) + 1
    date:set({text = sys.date("%Y-%m-%d", t) .. "  周" .. WEEK[w], color = 0xFFFFFF})
    bar:set({hidden = false})
  end
  -- 秒针：先跳到当前秒，再用 1 秒匀速走到下一秒
  bar:anim("value", sec, 0)
  bar:anim("value", sec + 1, 1000, "linear")
end

tick()
timer.every(200, tick)
