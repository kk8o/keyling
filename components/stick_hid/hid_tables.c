// 名字表与 ASCII 表（docs/interfaces.md 第 8 节「动作」）。用途码按 USB HID Usage Tables 1.4：
// 键盘页 0x07、Consumer 页 0x0C。全部写成静态表，便于逐项核对。
#include <string.h>
#include <strings.h>
#include "hid_priv.h"

typedef struct {
    const char *name;
    uint16_t code;
} name_code_t;

// ---- 键名 → 键盘用途码 ----
static const name_code_t KEYS[] = {
    {"A", 0x04}, {"B", 0x05}, {"C", 0x06}, {"D", 0x07}, {"E", 0x08}, {"F", 0x09},
    {"G", 0x0A}, {"H", 0x0B}, {"I", 0x0C}, {"J", 0x0D}, {"K", 0x0E}, {"L", 0x0F},
    {"M", 0x10}, {"N", 0x11}, {"O", 0x12}, {"P", 0x13}, {"Q", 0x14}, {"R", 0x15},
    {"S", 0x16}, {"T", 0x17}, {"U", 0x18}, {"V", 0x19}, {"W", 0x1A}, {"X", 0x1B},
    {"Y", 0x1C}, {"Z", 0x1D},
    {"1", 0x1E}, {"2", 0x1F}, {"3", 0x20}, {"4", 0x21}, {"5", 0x22},
    {"6", 0x23}, {"7", 0x24}, {"8", 0x25}, {"9", 0x26}, {"0", 0x27},
    {"ENTER", 0x28}, {"ESC", 0x29}, {"BACKSPACE", 0x2A}, {"TAB", 0x2B}, {"SPACE", 0x2C},
    {"MINUS", 0x2D}, {"EQUAL", 0x2E}, {"LBRACKET", 0x2F}, {"RBRACKET", 0x30}, {"BACKSLASH", 0x31},
    {"SEMICOLON", 0x33}, {"QUOTE", 0x34}, {"GRAVE", 0x35}, {"COMMA", 0x36}, {"PERIOD", 0x37},
    {"SLASH", 0x38}, {"CAPSLOCK", 0x39},
    {"F1", 0x3A}, {"F2", 0x3B}, {"F3", 0x3C}, {"F4", 0x3D}, {"F5", 0x3E}, {"F6", 0x3F},
    {"F7", 0x40}, {"F8", 0x41}, {"F9", 0x42}, {"F10", 0x43}, {"F11", 0x44}, {"F12", 0x45},
    {"PRINTSCREEN", 0x46}, {"SCROLLLOCK", 0x47}, {"PAUSE", 0x48},
    {"INSERT", 0x49}, {"HOME", 0x4A}, {"PGUP", 0x4B}, {"DELETE", 0x4C}, {"END", 0x4D}, {"PGDN", 0x4E},
    {"RIGHT", 0x4F}, {"LEFT", 0x50}, {"DOWN", 0x51}, {"UP", 0x52},
    {"NUMLOCK", 0x53}, {"MENU", 0x65},
    {"F13", 0x68}, {"F14", 0x69}, {"F15", 0x6A}, {"F16", 0x6B}, {"F17", 0x6C}, {"F18", 0x6D},
    {"F19", 0x6E}, {"F20", 0x6F}, {"F21", 0x70}, {"F22", 0x71}, {"F23", 0x72}, {"F24", 0x73},
    {"LCTRL", 0xE0}, {"LSHIFT", 0xE1}, {"LALT", 0xE2}, {"LGUI", 0xE3},
    {"RCTRL", 0xE4}, {"RSHIFT", 0xE5}, {"RALT", 0xE6}, {"RGUI", 0xE7},
};

// ---- 修饰名 → 修饰位 ----
static const name_code_t MODS[] = {
    {"ctrl", 0x01}, {"shift", 0x02}, {"alt", 0x04}, {"gui", 0x08},
    {"rctrl", 0x10}, {"rshift", 0x20}, {"ralt", 0x40}, {"rgui", 0x80},
};

// ---- 多媒体名 → Consumer 用途码 ----
static const name_code_t MEDIA[] = {
    {"volume_up", 0x00E9}, {"volume_down", 0x00EA}, {"mute", 0x00E2},
    {"play_pause", 0x00CD}, {"next", 0x00B5}, {"prev", 0x00B6}, {"stop", 0x00B7},
    {"brightness_up", 0x006F}, {"brightness_down", 0x0070},
};

// ---- 鼠标键名 → 键位 ----
static const name_code_t BUTTONS[] = {
    {"left", HID_BTN_LEFT}, {"right", HID_BTN_RIGHT}, {"middle", HID_BTN_MIDDLE},
    {"back", HID_BTN_BACK}, {"forward", HID_BTN_FWD},
};

// ---- ASCII 0x20–0x7E → 用途码 + 是否要 shift（美式布局） ----
typedef struct {
    uint8_t code;
    uint8_t shift;
} ascii_key_t;

static const ascii_key_t ASCII[95] = {
    /* 0x20 ' ' */ {0x2C, 0}, /* '!' */ {0x1E, 1}, /* '"' */ {0x34, 1}, /* '#' */ {0x20, 1},
    /* 0x24 '$' */ {0x21, 1}, /* '%' */ {0x22, 1}, /* '&' */ {0x24, 1}, /* ''' */ {0x34, 0},
    /* 0x28 '(' */ {0x26, 1}, /* ')' */ {0x27, 1}, /* '*' */ {0x25, 1}, /* '+' */ {0x2E, 1},
    /* 0x2C ',' */ {0x36, 0}, /* '-' */ {0x2D, 0}, /* '.' */ {0x37, 0}, /* '/' */ {0x38, 0},
    /* 0x30 '0' */ {0x27, 0}, /* '1' */ {0x1E, 0}, /* '2' */ {0x1F, 0}, /* '3' */ {0x20, 0},
    /* 0x34 '4' */ {0x21, 0}, /* '5' */ {0x22, 0}, /* '6' */ {0x23, 0}, /* '7' */ {0x24, 0},
    /* 0x38 '8' */ {0x25, 0}, /* '9' */ {0x26, 0}, /* ':' */ {0x33, 1}, /* ';' */ {0x33, 0},
    /* 0x3C '<' */ {0x36, 1}, /* '=' */ {0x2E, 0}, /* '>' */ {0x37, 1}, /* '?' */ {0x38, 1},
    /* 0x40 '@' */ {0x1F, 1}, /* 'A' */ {0x04, 1}, /* 'B' */ {0x05, 1}, /* 'C' */ {0x06, 1},
    /* 0x44 'D' */ {0x07, 1}, /* 'E' */ {0x08, 1}, /* 'F' */ {0x09, 1}, /* 'G' */ {0x0A, 1},
    /* 0x48 'H' */ {0x0B, 1}, /* 'I' */ {0x0C, 1}, /* 'J' */ {0x0D, 1}, /* 'K' */ {0x0E, 1},
    /* 0x4C 'L' */ {0x0F, 1}, /* 'M' */ {0x10, 1}, /* 'N' */ {0x11, 1}, /* 'O' */ {0x12, 1},
    /* 0x50 'P' */ {0x13, 1}, /* 'Q' */ {0x14, 1}, /* 'R' */ {0x15, 1}, /* 'S' */ {0x16, 1},
    /* 0x54 'T' */ {0x17, 1}, /* 'U' */ {0x18, 1}, /* 'V' */ {0x19, 1}, /* 'W' */ {0x1A, 1},
    /* 0x58 'X' */ {0x1B, 1}, /* 'Y' */ {0x1C, 1}, /* 'Z' */ {0x1D, 1}, /* '[' */ {0x2F, 0},
    /* 0x5C '\' */ {0x31, 0}, /* ']' */ {0x30, 0}, /* '^' */ {0x23, 1}, /* '_' */ {0x2D, 1},
    /* 0x60 '`' */ {0x35, 0}, /* 'a' */ {0x04, 0}, /* 'b' */ {0x05, 0}, /* 'c' */ {0x06, 0},
    /* 0x64 'd' */ {0x07, 0}, /* 'e' */ {0x08, 0}, /* 'f' */ {0x09, 0}, /* 'g' */ {0x0A, 0},
    /* 0x68 'h' */ {0x0B, 0}, /* 'i' */ {0x0C, 0}, /* 'j' */ {0x0D, 0}, /* 'k' */ {0x0E, 0},
    /* 0x6C 'l' */ {0x0F, 0}, /* 'm' */ {0x10, 0}, /* 'n' */ {0x11, 0}, /* 'o' */ {0x12, 0},
    /* 0x70 'p' */ {0x13, 0}, /* 'q' */ {0x14, 0}, /* 'r' */ {0x15, 0}, /* 's' */ {0x16, 0},
    /* 0x74 't' */ {0x17, 0}, /* 'u' */ {0x18, 0}, /* 'v' */ {0x19, 0}, /* 'w' */ {0x1A, 0},
    /* 0x78 'x' */ {0x1B, 0}, /* 'y' */ {0x1C, 0}, /* 'z' */ {0x1D, 0}, /* '{' */ {0x2F, 1},
    /* 0x7C '|' */ {0x31, 1}, /* '}' */ {0x30, 1}, /* '~' */ {0x35, 1},
};

static int lookup(const name_code_t *t, size_t n, const char *name)
{
    if (!name) return -1;
    for (size_t i = 0; i < n; i++) {
        if (strcasecmp(t[i].name, name) == 0) return t[i].code;
    }
    return -1;
}

#define LOOKUP(t, name) lookup(t, sizeof(t) / sizeof(t[0]), name)

int hid_key_code(const char *name) { return LOOKUP(KEYS, name); }
int hid_mod_bit(const char *name) { return LOOKUP(MODS, name); }
int hid_media_code(const char *name) { return LOOKUP(MEDIA, name); }
int hid_button_bit(const char *name) { return LOOKUP(BUTTONS, name); }

bool hid_key_code_valid(uint16_t code)
{
    for (size_t i = 0; i < sizeof(KEYS) / sizeof(KEYS[0]); i++) {
        if (KEYS[i].code == code) return true;
    }
    return false;
}

// 手柄键位 → 名字（XInput 按键字的位；与 host/stick/hidtl.py 的 PAD_BUTTONS 一致）
static const char *const PAD_NAMES[16] = {
    "dpad_up", "dpad_down", "dpad_left", "dpad_right", "start", "back", "ls", "rs",
    "lb", "rb", "guide", NULL, "a", "b", "x", "y",
};

const char *hid_pad_button_name(int bit)
{
    return bit >= 0 && bit < 16 ? PAD_NAMES[bit] : NULL;
}

bool hid_ascii_key(char c, uint8_t *code, bool *shift)
{
    if (c == '\n') {
        *code = 0x28;
        *shift = false;
        return true;
    }
    if (c == '\t') {
        *code = 0x2B;
        *shift = false;
        return true;
    }
    if (c < 0x20 || c > 0x7E) return false;
    const ascii_key_t *k = &ASCII[c - 0x20];
    *code = k->code;
    *shift = k->shift != 0;
    return true;
}
