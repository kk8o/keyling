// 宏 JSON（web/spec/macro.schema.json）的纯函数：步骤种类与默认值、结构管不到的规则、不认识的写法、宏名检查、统计。
// 步骤与 HID 接口动作（POST /v1/hid 的 HidAction）同名同义；repeat、moveto、click 的 n、label、等待区间与超长是宏独有的扩展。
// 校验结论与主机 host/stick/macro.py、播放器 apps/macro 相同（对照样例 web/test/macro_vectors.json）。编辑器 pages/edit.js 用它。
import D from '../../spec/macro.schema.json' with { type: 'json' };
import { validate, asciiLower } from './schema.js';
import { L } from './i18n.js';
import * as pad from './pad.js';

export const SCHEMA = D;
export const LIM = D['x-limits'];
const defs = D.$defs;
export const KEYS = defs.Key.enum;          // 标准 87 键，规范写法大写
export const MODS = defs.Mod.enum;          // ctrl shift alt gui rctrl rshift ralt rgui
export const BUTTONS = defs.Button.enum;
export const MEDIA = defs.Media.enum;
export const WAIT_MAX = defs.Ms.maximum;
export const TEXT_MAX = defs.Text.maxLength;
const KEYSET = new Set(KEYS);

/** 步骤种类，顺序 = 类型键优先级；wait 是数组时种类记作 waitr（随机等待） */
export const KINDS = ['tap', 'down', 'up', 'text', 'media', 'moveto', 'move', 'click', 'press', 'release', 'wheel', 'hwheel', 'wait', 'repeat'];
/** 宏的种类（12-09）：键盘宏 / 手柄宏。手柄宏的步骤是手柄动作（docs/pad-actions.md，core/pad.js）加 label、repeat；
 * 键盘鼠标步骤只在键盘宏，wait、repeat 两边都有（手柄宏的 wait 还能写帧与 "until"） */
export const MACRO_KINDS = ['keyboard', 'gamepad'];
export const PAD_KINDS = pad.KINDS.filter(k => k !== 'wait');
export const COMMON_KINDS = ['wait', 'repeat'];
export const PAD_BUTTONS = defs.PadButton.enum;
/** 宏的种类：顶层 kind，不写或写错按 keyboard */
export const macroKind = doc => (doc && MACRO_KINDS.includes(doc.kind) ? doc.kind : 'keyboard');
/** USB 模式（/v1/info 的 hid.usb）下该显示、能运行哪种宏：xinput → gamepad，其余 → keyboard */
export const kindForUsb = usb => (usb === 'xinput' ? 'gamepad' : 'keyboard');
export function kindOf(s) {
  if (!s || typeof s !== 'object') return null;
  const k = PAD_KINDS.find(x => x in s) || KINDS.find(x => x in s);   // 手柄动作在前：motion 里的字段不会被当成别的
  return k === 'wait' && Array.isArray(s.wait) ? 'waitr' : k || null;
}
/** 新积木的默认值 */
export function make(kind) {
  return {
    tap: { tap: 'ENTER' }, down: { down: 'LSHIFT' }, up: { up: 'LSHIFT' }, text: { text: 'hello' }, media: { media: 'volume_up' },
    moveto: { moveto: [50, 50] }, move: { move: [100, 0] }, click: { click: 'left' }, press: { press: 'left' }, release: { release: 'left' },
    wheel: { wheel: -3 }, hwheel: { hwheel: 3 }, wait: { wait: 500 }, waitr: { wait: [300, 800] }, repeat: { repeat: 3, steps: [] },
    btn: { btn: 'a', dur: '4f' }, btn_down: { btn_down: 'a' }, btn_up: { btn_up: 'a' }, mash: { mash: 'a', hz: 15, dur: 1000 },
    trigger: { trigger: 'rt', value: 1, dur: 0 }, stick: { stick: 'left', dir: 'up', dur: 0 }, flick: { flick: 'left', dir: 'down', dur: '6f' },
    motion: { motion: 'left', seq: '236', step: '2f', hit: 'x' }, circle: { circle: 'right', turns: 1, dur: 1000 },
    wave: { wave: 'right', period: 800, dur: 1600, x: { f: 1 }, y: { f: 2 } }, path: { path: 'right', pts: [[0, 0, 0], [300, 1, 0]] },
    neutral: { neutral: true }, together: { together: [[], []] },
  }[kind];
}

// ---- 不认识的写法：不自动改，说清楚怎么改 ----
const RENAMED = { key: 'tap + mods', type: 'text', scroll: 'wheel' };
/** 文档里有顶层 v 或 key / type / scroll 步骤时返回一句改法（按当前语言），否则 null。编辑器打开、导入时先查 */
export function oldStyle(doc) {
  if (!doc || typeof doc !== 'object' || Array.isArray(doc)) return null;
  const fix = [];
  if ('v' in doc) fix.push(L('删掉 v（宏 JSON 不带版本字段）', 'remove v (macro JSON has no version field)'));
  const seen = new Set();
  const walk = steps => Array.isArray(steps) && steps.forEach(s => {
    if (!s || typeof s !== 'object') return;
    for (const k of Object.keys(RENAMED)) if (k in s && !KINDS.some(x => x in s)) seen.add(k);
    if ('repeat' in s) walk(s.steps);
  });
  walk(doc.steps);
  for (const k of seen) fix.push(L(`${k} 改成 ${RENAMED[k]}`, `change ${k} to ${RENAMED[k]}`));
  return fix.length ? L(`这个宏的写法不对，打不开：${fix.join('；')}。格式见 keyling.dev/docs/macros`,
    `This macro can't be opened: ${fix.join('; ')}. See keyling.dev/en/docs/macros for the format.`) : null;
}

// ---- 结构管不到的规则 ----
const enc = new TextEncoder();
export const bytes = s => enc.encode(s).length;

/** 返回 [{path, kind:'rule', zh, en}]；path 同 schema.js（键名与下标的数组） */
export function ruleErrors(doc) {
  const out = [];
  const push = (path, zh, en) => out.push({ kind: 'rule', path, zh, en });
  let n = 0;
  if (macroKind(doc) === 'gamepad') return padErrors(doc);
  for (const k of ['fps', 'deadzone']) if (doc && k in doc) push([k], `${k} 只用于手柄宏（顶层写 "kind":"gamepad"）`, `${k} is for gamepad macros only (set "kind":"gamepad")`);
  const walk = (steps, path, depth) => {
    if (!Array.isArray(steps)) return;
    steps.forEach((s, i) => {
      n++;
      const p = [...path, i];
      if (!s || typeof s !== 'object') return;
      const pk = PAD_KINDS.find(x => x in s);   // 键盘宏里写了手柄步骤（结构那边只会说「不认识」）
      if (pk) push([...p, pk], `键盘宏里不能有手柄步骤 ${pk}（手柄宏顶层写 "kind":"gamepad"）`, `A keyboard macro can't have the gamepad step ${pk} (set "kind":"gamepad" for a gamepad macro)`);
      if (Array.isArray(s.wait) && s.wait.length === 2 && s.wait[0] > s.wait[1]) push([...p, 'wait'], '等待区间要先小后大', 'Wait range must be min ≤ max');
      for (const k of ['wheel', 'hwheel']) if (s[k] === 0) push([...p, k], '滚轮格数不能为 0', 'Wheel steps cannot be 0');
      if (Array.isArray(s.mods) && new Set(s.mods.map(m => asciiLower(String(m)))).size !== s.mods.length) push([...p, 'mods'], '修饰键重复了', 'Duplicate modifier');
      if ('repeat' in s) {
        if (depth + 1 > LIM.depth) push(p, `重复最多嵌套 ${LIM.depth} 层`, `Repeats can nest at most ${LIM.depth} levels`);
        walk(s.steps, [...p, 'steps'], depth + 1);
      }
    });
  };
  walk(doc && doc.steps, ['steps'], 0);
  if (n > LIM.steps) push(['steps'], `共 ${n} 个步骤对象，最多 ${LIM.steps}`, `${n} step objects; the limit is ${LIM.steps}`);
  const size = bytes(JSON.stringify(doc));
  if (size > LIM.file) push([], `文件 ${size} 字节，最多 ${LIM.file}（16 KB）`, `File is ${size} bytes; the limit is ${LIM.file} (16 KB)`);
  return out;
}

/** 手柄宏的步骤：照手柄动作的规则展开一遍（core/pad.js，同主机、设备），只报第一处；再查步骤数与文件大小 */
function padErrors(doc) {
  const out = [];
  const push = (path, zh, en) => out.push({ kind: 'rule', path, zh, en });
  if (Array.isArray(doc.steps) && doc.steps.length) {
    try {
      const r = pad.expand(doc.steps, { fps: doc.fps, deadzone: doc.deadzone, macro: true });
      if (r.count > LIM.steps) push(['steps'], `共 ${r.count} 个步骤对象，最多 ${LIM.steps}`, `${r.count} step objects; the limit is ${LIM.steps}`);
    } catch (e) {
      if (!(e instanceof pad.PadError)) throw e;
      push(e.path[0] === 'fps' || e.path[0] === 'deadzone' ? e.path : ['steps', ...e.path], e.zh, e.en);
    }
  }
  const size = bytes(JSON.stringify(doc));
  if (size > LIM.file) push([], `文件 ${size} 字节，最多 ${LIM.file}（16 KB）`, `File is ${size} bytes; the limit is ${LIM.file} (16 KB)`);
  return out;
}

// 结构检查时按宏的种类换掉 steps 的结构：键盘宏逐步对照 Step；手柄宏的步骤由 padErrors 查，这里只要是非空数组
const TOP = {
  keyboard: { ...D, properties: { ...D.properties, steps: { $ref: '#/$defs/Steps' } } },
  gamepad: { ...D, properties: { ...D.properties, steps: { type: 'array', minItems: 1 } } },
};
/** 全部错误：结构（schema.js）+ 规则 */
export const schemaOf = doc => TOP[macroKind(doc)];
export const check = doc => [...validate(D, schemaOf(doc), doc), ...ruleErrors(doc)];
/** 手柄宏展开后的时长与每一步的起止（预览、估时、同时条用）；写得不对返回 null */
export function padPlan(doc) {
  try { return pad.expand(doc.steps || [], { fps: doc.fps, deadzone: doc.deadzone, macro: true }); } catch { return null; }
}

/** 步骤里用到的扩展字段（不带扩展、数值在接口范围内的步骤就是一个 HidAction） */
export function extFields(s) {
  const k = kindOf(s), out = [];
  if (k === 'repeat' || k === 'moveto') out.push(k === 'repeat' ? 'repeat' : 'moveto');
  if ('label' in s) out.push('label');
  if ('n' in s) out.push('n');
  if (k === 'waitr' || (k === 'wait' && s.wait > 5000)) out.push('wait');
  if (k === 'text' && typeof s.text === 'string' && s.text.length > 256) out.push('text');
  return out;
}

/** 宏名 → null（合法）或原因（按当前语言）；规则同结构里 name 的 pattern，但说得具体 */
export function nameError(name) {
  const max = D.properties.name['x-max-bytes'] || 48;
  if (typeof name !== 'string' || !name) return L('宏名不能空', 'Macro name is required');
  if (bytes(name) > max) return L(`宏名最长 ${max} 字节（UTF-8，一个汉字 3 字节），现在 ${bytes(name)}`, `Macro name is limited to ${max} bytes (UTF-8); now ${bytes(name)}`);
  if (/^[._ ]/.test(name) || / $/.test(name)) return L('宏名不能以 . _ 或空格开头，也不能以空格结尾', "Macro name can't start with . _ or a space, or end with a space");
  const bad = [...name].find(ch => '/\\:*?"<>|'.includes(ch) || ch.charCodeAt(0) < 0x20 || ch.charCodeAt(0) === 0x7f);
  if (bad) return L(`宏名不能含 ${JSON.stringify(bad)}`, `Macro name can't contain ${JSON.stringify(bad)}`);
  if (asciiLower(name) === 'kv') return L('宏名不能叫 kv', "Macro name can't be kv");
  return null;
}

// ---- 统计 ----
export const countSteps = steps => (steps || []).reduce((n, s) => n + 1 + (s && s.repeat ? countSteps(s.steps) : 0)
  + (s && Array.isArray(s.together) ? s.together.reduce((m, lane) => m + countSteps(lane), 0) : 0), 0);
export const expandCount = steps => (steps || []).reduce((n, s) => n + (s && 'repeat' in s ? (s.repeat || 0) * expandCount(s.steps)
  : s && Array.isArray(s.together) ? s.together.reduce((m, lane) => m + expandCount(lane), 0) : 1), 0);
/** 粗估一轮多久（毫秒）：等待取中值、打字按每字 30 ms、手柄按住 / 推过去按 ms、其它每步 20 ms */
export function estimateMs(steps) {
  let t = 0;
  for (const s of steps || []) {
    if (!s) continue;
    if ('repeat' in s) t += (s.repeat || 0) * estimateMs(s.steps);
    else if ('wait' in s) t += Array.isArray(s.wait) ? ((+s.wait[0] || 0) + (+s.wait[1] || 0)) / 2 : +s.wait || 0;
    else if ('text' in s) t += 30 * String(s.text || '').length;
    else t += 20 * (s.n || 1);
  }
  return t;
}
