# stick_lua 替身：头文件原样复制自 components/stick_lua/include，实现返回固定值
idf_component_register(SRCS "lua_stub.c"
                       INCLUDE_DIRS "include")
