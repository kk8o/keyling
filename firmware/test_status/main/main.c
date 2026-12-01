#include <stdio.h>
#include "stick_status.h"
static void on(const status_msg_t *m, void *c) { printf("%s %d\n", status_info(m->id)->name, m->op); }
void app_main(void)
{
    status_init();
    status_subscribe(on, NULL);
    status_set(STATUS_WIFI_UP, -1, "192.168.1.2");
    status_event(STATUS_OTA_FAILED, -1, "bad \"image\"");
    static char buf[1024];
    status_json(buf, sizeof(buf));
    printf("%s\n", buf);
}
