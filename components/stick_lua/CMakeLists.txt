# Lua 5.4.7 核心与标准库（沙盒只用 base string table math utf8 coroutine），见 lua/LICENSE
set(LUA_SRCS
    lapi lauxlib lbaselib lcode lcorolib lctype ldebug ldo ldump lfunc lgc llex lmathlib lmem
    lobject lopcodes lparser lstate lstring lstrlib ltable ltablib ltm lundump lutf8lib lvm lzio)
list(TRANSFORM LUA_SRCS PREPEND "lua/")
list(TRANSFORM LUA_SRCS APPEND ".c")

idf_component_register(SRCS "src/lua_rt.c" "src/lua_json.c" "src/lua_sys.c" "src/lua_hid.c" "src/lua_ui.c" "src/lua_monitor.c" "src/lua_sd.c"
                            ${LUA_SRCS}
                       INCLUDE_DIRS "include"
                       PRIV_INCLUDE_DIRS "src" "lua"
                       PRIV_REQUIRES stick_board stick_status stick_button stick_display stick_ui stick_hid
                                     stick_net stick_ota stick_sd esp_timer heap lvgl__lvgl)

# C 递归深度（嵌套 C 调用、语法嵌套）从 200 降到 100，配合 32 KB 任务栈
target_compile_definitions(${COMPONENT_LIB} PRIVATE LUAI_MAXCCALLS=100)
# Lua 原样源码不改，只压它自己的告警
set_source_files_properties(${LUA_SRCS} PROPERTIES COMPILE_OPTIONS "-Wno-error;-w")
