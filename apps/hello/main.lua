-- 你好：标签 + 计数器。短按 BOOT 加一，计数存进 kv，并经 app.emit 发给主机。
-- 主机发 {"count": n} 可以直接改计数（stick msg '{"count":0}'）。

local GOLD, MUTED = 0xE0B860, 0x8C8C8C

local count = kv.get("count") or 0

-- 应用区 320×148：标题 24 号、计数 48 号、进度条、底部提示 20 号
ui.label({text = "你好，esp-stick", font = 24, align = "top_mid", y = 4})
local num = ui.label({text = tostring(count), font = 48, color = GOLD, align = "center", y = -4})
local bar = ui.bar({w = 200, h = 6, radius = 3, align = "center", y = 34, min = 0, max = 10, value = count % 10})
ui.label({text = "短按 BOOT 加一", font = 20, color = MUTED, align = "bottom_mid", y = -4})

local function show()
  num:set({text = tostring(count)})
  bar:anim("value", count % 10, 300, "out")
end

local function changed(source)
  kv.set("count", count)
  app.emit({count = count, source = source})
  show()
end

button.on(function(ev)
  if ev ~= "click" then return end
  count = count + 1
  changed("button")
end)

app.on_message(function(data)
  if type(data) == "table" and math.type(data.count) == "integer" then
    count = data.count
    changed("host")
  else
    log.w("消息格式不对，要 {count = 整数}")
  end
end)

app.on_stop(function()
  log.i("停止，计数", count)
end)

print("hello 已启动，计数", count)
