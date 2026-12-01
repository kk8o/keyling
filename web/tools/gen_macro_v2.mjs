// 生成宏 JSON v2 的结构 web/spec/macro.schema.json（JSON Schema 2020-12）：积木编辑器、播放器、主机工具与 Agent 共用。
// 名字表（KeyName87 / ModName / MouseButton / MediaName）与接口上限从 web/spec/openapi.json 抄，保证和 POST /v1/hid 同名同义；
// 宏独有的上限（等待 600000、打字 1000、嵌套 4 层……）从 web/spec/keys.json 的 limits 取（来源 host/stick/macro.py）。
// 结构管不到的规则在 web/src/core/macro-v2.js 的 ruleErrors 与 host/stick/macro.py 的 check（两边同义，对照样例 web/test/macro_vectors.json）。
// 用法：node web/tools/gen_macro_v2.mjs（改了 host/stick/macro.py 的上限先重新生成 keys.json）
import { readFileSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const WEB = join(dirname(fileURLToPath(import.meta.url)), '..');
const API = JSON.parse(readFileSync(join(WEB, 'spec/openapi.json'), 'utf8')).components.schemas;
const LIM = JSON.parse(readFileSync(join(WEB, 'spec/keys.json'), 'utf8')).limits;

const d = (zh, en, o = {}) => ({ description: zh, 'x-en': { description: en }, ...o });
const t = (title, titleEn, zh, en, o = {}) => ({ title, description: zh, 'x-en': { title: titleEn, description: en }, ...o });
const ref = n => ({ $ref: `#/$defs/${n}` });
/** 从 openapi 抄一个名字表：只留取值相关的键 */
const table = n => { const { description, 'x-en': en, type, enum: e, 'x-case-insensitive': ci } = API[n]; return { description, 'x-en': en, type, enum: e, 'x-case-insensitive': ci, 'x-from': `openapi.json#/components/schemas/${n}` }; };
const EXT = { 'x-macro-only': true };
const label = d(`名称：监视页显示它，带名称的步骤另发 step 事件；最多 ${LIM.label} 字节（扩展）`, `Label shown on the monitor screen; labelled steps also emit a step event. At most ${LIM.label} bytes (extension)`,
  { type: 'string', 'x-max-bytes': LIM.label, ...EXT });

/** 一种步骤：kind 是类型键；props 是其余字段（label 自动加） */
const branch = (kind, title, titleEn, zh, en, props, extra = {}) => ({
  ...t(title, titleEn, zh, en), type: 'object', required: [kind], properties: { ...props, label: ref('Label') }, additionalProperties: false, ...extra,
});
const wheel = d('滚轮格数，±127、不为 0', 'Wheel steps, ±127, not 0', { type: 'integer', minimum: -API.HidWheelSteps.maximum, maximum: API.HidWheelSteps.maximum, not: { const: 0 } });

const STEP = {
  ...t('步骤', 'step', '一个步骤是一个对象，只写下面一种写法。不带扩展字段、数值在接口范围内的步骤就是一个合法的 POST /v1/hid 动作（HidAction）',
    'A step is an object with exactly one of the forms below. A step without extension fields and with values in the API ranges is a valid POST /v1/hid action (HidAction)'),
  oneOf: [
    branch('tap', '点按', 'Tap', '按下再松开一个键；组合键写 {"tap":"S","mods":["ctrl"]}', 'Press and release a key; write a shortcut as {"tap":"S","mods":["ctrl"]}',
      { tap: { ...ref('Key'), ...d('键名', 'Key name') }, mods: ref('Mods') }),
    branch('down', '按住', 'Hold', '按下不松开，之后用 up 松开；可带 mods', 'Press without releasing; release later with up. May add mods',
      { down: { ...ref('Key'), ...d('键名', 'Key name') }, mods: ref('Mods') }),
    branch('up', '松开', 'Release', '松开一个键；"all" 松开全部键', 'Release one key; "all" releases every key',
      { up: { ...d('键名，或 all', 'Key name, or all'), anyOf: [ref('Key'), { const: 'all', 'x-case-insensitive': true, ...d('全部松开', 'Release all keys') }] } }),
    branch('text', '打字', 'Type', '按美式布局逐字打出', 'Types character by character with the US layout', { text: ref('Text') }),
    branch('media', '多媒体', 'Media', '单击一次多媒体键', 'Click a media key once', { media: { ...ref('Media'), ...d('多媒体键名', 'Media key name') } }),
    branch('move', '移动', 'Move', '鼠标相对移动 [dx, dy]，向右、向下为正', 'Relative mouse move [dx, dy]; right and down are positive',
      { move: { ...d('[dx, dy]', '[dx, dy]'), type: 'array', minItems: 2, maxItems: 2, items: ref('Delta') } }),
    branch('moveto', '移到', 'Move to', `绝对位置 [x, y]，主屏百分比 0–100（扩展：播放器换算成 0–32767 发时间线）`, 'Absolute position [x, y], 0–100 percent of the primary display (extension: the player converts it to 0–32767 timeline records)',
      { moveto: { ...d('[x%, y%]', '[x%, y%]'), type: 'array', minItems: 2, maxItems: 2, items: { type: 'number', minimum: 0, maximum: 100 } } }, EXT),
    branch('click', '点击', 'Click', '按下再松开鼠标键；n 是连点次数（扩展）', 'Press and release a mouse button; n is the click count (extension)',
      { click: { ...ref('Button'), ...d('鼠标键', 'Mouse button') }, n: d(`连点次数 1–${LIM.click_n}，省略为 1（扩展）`, `Click count 1–${LIM.click_n}; 1 when omitted (extension)`, { type: 'integer', minimum: 1, maximum: LIM.click_n, ...EXT }) }),
    branch('press', '按住鼠标键', 'Mouse down', '按下不松开（拖动用），之后用 release 松开', 'Press without releasing (for dragging); release later with release',
      { press: { ...ref('Button'), ...d('鼠标键', 'Mouse button') } }),
    branch('release', '松开鼠标键', 'Mouse up', '松开按住的鼠标键', 'Release a held mouse button', { release: { ...ref('Button'), ...d('鼠标键', 'Mouse button') } }),
    branch('wheel', '滚轮', 'Scroll', '正数向上滚，负数向下滚', 'Positive scrolls up, negative scrolls down', { wheel }),
    branch('hwheel', '横向滚轮', 'Horizontal scroll', '正数向右滚，负数向左滚', 'Positive scrolls right, negative scrolls left', { hwheel: wheel }),
    branch('wait', '等待', 'Wait', `等若干毫秒（0–${LIM.wait}）；[最小, 最大] 在区间内均匀随机。超过 ${API.HidWaitMs.maximum} 与区间是扩展`,
      `Wait some milliseconds (0–${LIM.wait}); [min, max] picks uniformly at random. Over ${API.HidWaitMs.maximum} and ranges are extensions`,
      { wait: { ...d('毫秒数，或 [最小, 最大]（最小 ≤ 最大）', 'Milliseconds, or [min, max] (min ≤ max)'), anyOf: [ref('Ms'), { type: 'array', minItems: 2, maxItems: 2, items: ref('Ms'), ...EXT }] } }),
    branch('repeat', '重复', 'Repeat', `把 steps 重复 n 次（1–${LIM.repeat}），最多嵌套 ${LIM.depth} 层（扩展）`, `Repeat steps n times (1–${LIM.repeat}); nests at most ${LIM.depth} levels (extension)`,
      { repeat: d('次数', 'Count', { type: 'integer', minimum: 1, maximum: LIM.repeat }), steps: ref('Steps') }, { required: ['repeat', 'steps'], ...EXT }),
  ],
};

const DESC_ZH = '键灵宏 JSON v2：设备上的宏播放器（apps/macro）、积木编辑器、主机 stick macro 与 Agent 共用，见 docs/web.md 第 7 节。'
  + '步骤与 HID 接口动作（POST /v1/hid 的 HidAction）同名同义；标了 x-macro-only 的是宏独有的扩展。字节上限用 x-max-bytes；'
  + `结构管不到的规则（等待区间先小后大、滚轮不为 0、修饰键不重复、repeat 最多嵌套 ${LIM.depth} 层、展开前最多 ${LIM.steps} 个步骤对象、紧凑 JSON 最多 ${LIM.file} 字节）由编辑器、主机与播放器另查。`
  + 'v1 文档（"v":1）各工具照收，读到时自动升级成 v2（对照见 x-v1）；写出一律 v2。';
const DESC_EN = 'Keyling macro JSON v2, shared by the on-device macro player (apps/macro), the block editor, the host tool stick macro and agents; see docs/web.md section 7. '
  + 'Each step uses the same field names as the HID API action (POST /v1/hid, HidAction); fields marked x-macro-only are macro extensions. Byte limits use x-max-bytes; '
  + `rules a schema cannot express (wait range min ≤ max, wheel not 0, no duplicate modifiers, repeat nesting at most ${LIM.depth} levels, at most ${LIM.steps} step objects before expansion, compact JSON at most ${LIM.file} bytes) are checked by the editor, the host and the player. `
  + 'v1 documents ("v":1) are still accepted by every tool and upgraded to v2 on read (mapping in x-v1); tools always write v2.';
const V1_ZH = 'v1 → v2 升级（web/src/core/macro-v2.js 与 host/stick/macro.py 的 upgrade，播放器同义）：v 改成 2；'
  + '{"key":"ctrl+shift+s"} → {"tap":"S","mods":["ctrl","shift"]}（修饰名转小写、去重；键名转大写；单个符号按美式布局换成键名，要 Shift 的补上 shift："?" → {"tap":"SLASH","mods":["shift"]}）；'
  + '{"down":"shift"} / {"up":"rctrl"} → {"down":"LSHIFT"} / {"up":"RCTRL"}（修饰名换成左右修饰键，"/" → SLASH）；{"type":…} → {"text":…}；{"scroll":n} → {"wheel":n}；'
  + 'wait、move、moveto、click（含 n）、press、release、repeat、label 与顶层其余字段不变。v 不是 1 的文档不升级。';
const V1_EN = 'v1 → v2 upgrade (upgrade in web/src/core/macro-v2.js and host/stick/macro.py; the player does the same): v becomes 2; '
  + '{"key":"ctrl+shift+s"} → {"tap":"S","mods":["ctrl","shift"]} (modifier names lowercased and deduplicated; key names uppercased; a single symbol becomes its US-layout key name, adding shift when needed: "?" → {"tap":"SLASH","mods":["shift"]}); '
  + '{"down":"shift"} / {"up":"rctrl"} → {"down":"LSHIFT"} / {"up":"RCTRL"} (modifier names become left / right modifier keys, "/" → SLASH); {"type":…} → {"text":…}; {"scroll":n} → {"wheel":n}; '
  + 'wait, move, moveto, click (with n), press, release, repeat, label and other top-level fields are unchanged. Documents whose v is not 1 are not upgraded.';

const NAME_RE = '^(?![._ ])(?!.* $)(?![kK][vV]$)[^/\\\\:*?"<>|\\u0000-\\u001f\\u007f]+$';

const S = {
  $schema: 'https://json-schema.org/draft/2020-12/schema',
  $id: 'https://keyling.dev/spec/macro.schema.json',
  title: '键灵宏 JSON v2', 'x-en': { title: 'Keyling macro JSON v2', description: DESC_EN },
  description: DESC_ZH,
  'x-generated': '生成文件，别手改：node web/tools/gen_macro_v2.mjs',
  'x-v1': { description: V1_ZH, 'x-en': { description: V1_EN } },
  'x-limits': { steps: LIM.steps, file: LIM.file, depth: LIM.depth },
  type: 'object', required: ['v', 'steps'], additionalProperties: false,
  properties: {
    v: d('格式版本', 'Format version', { const: 2 }),
    name: d(`宏名：最多 ${LIM.name} 字节，不以 . _ 或空格开头、不以空格结尾，不含 / \\ : * ? " < > | 与控制字符，不能叫 kv`,
      `Macro name: at most ${LIM.name} bytes; must not start with . _ or a space or end with a space; no / \\ : * ? " < > | or control characters; not kv`,
      { type: 'string', minLength: 1, 'x-max-bytes': LIM.name, pattern: NAME_RE }),
    mode: d('once 单次 / loop 循环，省略为 once', 'once or loop; once when omitted', { enum: ['once', 'loop'] }),
    author: d('谁写的：blocks 积木编辑器 / agent / hand 手写', 'Written by: blocks (block editor), agent or hand', { enum: ['blocks', 'agent', 'hand'] }),
    rev: d('版本号，每次保存加 1', 'Revision, incremented on every save', { type: 'integer', minimum: 0 }),
    note: d(`备注，最多 ${LIM.note} 字节`, `Note, at most ${LIM.note} bytes`, { type: 'string', 'x-max-bytes': LIM.note }),
    steps: ref('Steps'),
  },
  $defs: {
    Steps: d('步骤，按顺序执行，至少 1 个', 'Steps, executed in order, at least 1', { type: 'array', minItems: 1, items: ref('Step') }),
    Step: STEP,
    Key: table('KeyName87'),
    Mods: d('修饰键，随这一键一起按下，如 ["ctrl","shift"]', 'Modifiers pressed together with this key, e.g. ["ctrl","shift"]', { type: 'array', maxItems: 8, uniqueItems: true, items: ref('Mod') }),
    Mod: table('ModName'),
    Button: table('MouseButton'),
    Media: table('MediaName'),
    Text: d(`要打的字：ASCII 可打印字符与 \\n \\t，按美式布局，1–${LIM.type} 个（接口一次 ${API.HidText.maxLength} 个；超过的播放器拆开发，扩展）`,
      `Text to type: printable ASCII plus \\n and \\t, US layout, 1–${LIM.type} characters (the API takes ${API.HidText.maxLength} per action; the player splits longer text, extension)`,
      { type: 'string', minLength: 1, maxLength: LIM.type, pattern: API.HidText.pattern }),
    Delta: d(`相对位移，±${API.HidMoveDelta.maximum} 以内`, `Relative movement within ±${API.HidMoveDelta.maximum}`, { type: 'integer', minimum: API.HidMoveDelta.minimum, maximum: API.HidMoveDelta.maximum }),
    Ms: d(`毫秒，0–${LIM.wait}`, `Milliseconds, 0–${LIM.wait}`, { type: 'integer', minimum: 0, maximum: LIM.wait }),
    Label: label,
  },
  examples: [
    { v: 2, name: '保存并关闭', mode: 'once', author: 'blocks', rev: 1, steps: [
      { tap: 'S', mods: ['ctrl'], label: '保存' }, { wait: 300 }, { tap: 'F4', mods: ['alt'] }, { wait: [200, 400] }, { tap: 'ENTER' }] },
    { v: 2, name: '填表', mode: 'once', author: 'blocks', rev: 3, note: '三行表格逐格填写', steps: [
      { moveto: [32, 28], label: '第一格' }, { click: 'left', n: 2 }, { tap: 'A', mods: ['ctrl'] },
      { repeat: 3, label: '每一行', steps: [
        { text: 'hello' }, { tap: 'TAB' },
        { repeat: 2, steps: [{ text: '42' }, { repeat: 2, steps: [{ tap: 'RIGHT' }, { wait: 50 }] }] },
        { tap: 'ENTER' }, { wait: [100, 250] }] },
      { tap: 'S', mods: ['ctrl', 'shift'] }] },
    { v: 2, name: '拖动画线', mode: 'once', author: 'blocks', rev: 2, steps: [
      { moveto: [20, 30] }, { press: 'left' }, { move: [200, 0] }, { move: [0, 120] }, { moveto: [60, 70], label: '终点' }, { release: 'left' },
      { wheel: -3 }, { hwheel: 2 }, { click: 'right' }] },
    { v: 2, name: '媒体与按住', mode: 'loop', author: 'agent', rev: 5, steps: [
      { media: 'volume_down' }, { wait: 1000 }, { down: 'LSHIFT' }, { tap: 'RIGHT' }, { up: 'LSHIFT' },
      { down: 'A', mods: ['ctrl'] }, { up: 'all' }, { text: 'Line 1\nLine 2\tend' }, { media: 'play_pause' }, { wait: 60000 }] },
  ],
};

writeFileSync(join(WEB, 'spec/macro.schema.json'), JSON.stringify(S, null, 1) + '\n');
console.log('web/spec/macro.schema.json');
