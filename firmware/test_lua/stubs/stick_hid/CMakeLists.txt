# 测试桩：头文件与 components/stick_hid 一致，实现全部返回不支持
idf_component_register(SRCS "stick_hid_stub.c"
                       INCLUDE_DIRS "include")
