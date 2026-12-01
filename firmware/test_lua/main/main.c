// Lua 运行时测试固件：内核底座 + littlefs（/fs）+ stick_lua，串口命令 app / appstop / eval / appstate。
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "esp_littlefs.h"
#include "esp_log.h"
#include "stick_board.h"
#include "stick_console.h"
#include "stick_core.h"
#include "stick_lua.h"

static const char *TAG = "test_lua";

static void print_json(cJSON *o)
{
    char *s = cJSON_PrintUnformatted(o);
    printf("%s\n", s ? s : "null");
    cJSON_free(s);
}

static int cmd_app(int argc, char **argv)
{
    if (argc < 2) {
        printf("usage: app <id>\n");
        return 0;
    }
    esp_err_t err = lua_app_start(argv[1]);
    printf("start %s: %s\n", argv[1], esp_err_to_name(err));
    return 0;
}

static int cmd_appstop(int argc, char **argv)
{
    lua_app_stop();
    printf("stopped\n");
    return 0;
}

static int cmd_appstate(int argc, char **argv)
{
    cJSON *o = cJSON_CreateObject();
    lua_app_state_json(o);
    lua_events_json(0, 0, o);
    print_json(o);
    cJSON_Delete(o);
    return 0;
}

// eval 后面的参数用空格拼回一段代码
static int cmd_eval(int argc, char **argv)
{
    char code[512] = "";
    for (int i = 1; i < argc; i++) {
        if (i > 1) strlcat(code, " ", sizeof(code));
        strlcat(code, argv[i], sizeof(code));
    }
    cJSON *out = NULL;
    lua_eval(code, 0, &out);
    if (out) print_json(out);
    cJSON_Delete(out);
    return 0;
}

void app_main(void)
{
    core_start(CORE_KERNEL);

    esp_vfs_littlefs_conf_t conf = {
        .base_path = BOARD_FS_ROOT,
        .partition_label = BOARD_FS_PARTITION,
        .format_if_mount_failed = true,
    };
    esp_err_t err = esp_vfs_littlefs_register(&conf);
    if (err != ESP_OK) ESP_LOGE(TAG, "存储区挂载失败：%s", esp_err_to_name(err));

    ESP_ERROR_CHECK(lua_rt_init());
    console_register("app", "启动应用：app <id>", cmd_app);
    console_register("appstop", "停止当前应用", cmd_appstop);
    console_register("appstate", "应用状态与事件", cmd_appstate);
    console_register("eval", "执行 Lua：eval <代码>", cmd_eval);
}
