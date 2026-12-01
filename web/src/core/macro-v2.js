// 宏 v2（web/spec/macro.schema.json）的纯函数：v1 → v2 升级、步骤种类与默认值、结构管不到的规则、宏名检查、统计。
// v2 步骤与 HID 接口动作（POST /v1/hid 的 HidAction）同名同义；repeat、moveto、click 的 n、label、等待区间与超长是宏独有的扩展。
// 升级规则与主机 host/stick/macro.py、播放器 apps/macro 同义（对照样例 web/test/macro_vectors.json）。编辑器 pages/edit.js 用它。
import D from '../../spec/macro.schema.json' with { type: 'json' };
import { validate } from './schema.js';
import { L } from './i18n.js';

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
export function kindOf(s) {
  if (!s || typeof s !== 'object') return null;
  const k = KINDS.find(x => x in s);
  return k === 'wait' && Array.isArray(s.wait) ? 'waitr' : k || null;
}
/** 新积木的默认值 */
export function make(kind) {
  return {
    tap: { tap: 'ENTER' }, down: { down: 'LSHIFT' }, up: { up: 'LSHIFT' }, text: { text: 'hello' }, media: { media: 'volume_up' },
    moveto: { moveto: [50, 50] }, move: { move: [100, 0] }, click: { click: 'left' }, press: { press: 'left' }, release: { release: 'left' },
    wheel: { wheel: -3 }, hwheel: { hwheel: 3 }, wait: { wait: 500 }, waitr: { wait: [300, 800] }, repeat: { repeat: 3, steps: [] },
  }[kind];
}

// ---- v1 → v2 ----
// 美式布局：可打字符 → [键名, 要不要 Shift]（同 host/stick/hidtl.ASCII）
const SYM = { "'": 'QUOTE', ',': 'COMMA', '-': 'MINUS', '.': 'PERIOD', '/': 'SLASH', ';': 'SEMICOLON', '=': 'EQUAL', '[': 'LBRACKET', '\\': 'BACKSLASH', ']': 'RBRACKET', '`': 'GRAVE' };
const SHIFTED = { '!': '1', '@': '2', '#': '3', $: '4', '%': '5', '^': '6', '&': '7', '*': '8', '(': '9', ')': '0', _: 'MINUS', '+': 'EQUAL',
  '{': 'LBRACKET', '}': 'RBRACKET', '|': 'BACKSLASH', ':': 'SEMICOLON', '"': 'QUOTE', '<': 'COMMA', '>': 'PERIOD', '?': 'SLASH', '~': 'GRAVE' };
/** 一个字符 → [键名, shift]；不是美式布局可打字符返回 null */
export function charKey(ch) {
  if (ch.length !== 1) return null;
  if (/[a-z0-9]/.test(ch)) return [ch.toUpperCase(), false];
  if (/[A-Z]/.test(ch)) return [ch, true];
  if (SYM[ch]) return [SYM[ch], false];
  if (SHIFTED[ch]) return [SHIFTED[ch], true];
  return null;
}

/** v1 的组合 "ctrl+shift+s" → {tap, mods}（规则同 host/stick/macro.parse_key；认不出的原样放进 tap，让校验报出来） */
export function parseCombo(combo) {
  if (typeof combo !== 'string') return { tap: combo };
  let heads, main;
  if (combo === '+' || combo.endsWith('++')) { const head = combo.slice(0, -1); heads = head ? head.slice(0, -1).split('+') : []; main = '+'; }
  else { const parts = combo.split('+'); heads = parts.slice(0, -1); main = parts[parts.length - 1]; }
  const mods = [];
  const add = m => { if (!mods.includes(m)) mods.push(m); };
  for (const p of heads) add(p.trim().toLowerCase());
  const m = main === '+' ? main : main.trim();
  let tap = m;
  if (KEYSET.has(m.toUpperCase())) tap = m.toUpperCase();
  else { const c = charKey(m); if (c) { tap = c[0]; if (c[1]) add('shift'); } }
  return mods.length ? { tap, mods } : { tap };
}

/** v1 的按住 / 松开：修饰名 → 左右的修饰键（shift → LSHIFT，rctrl → RCTRL），87 键名 → 大写，不用 Shift 的符号 → 键名 */
export function parseSingle(name) {
  if (typeof name !== 'string') return name;
  const n = name.trim(), lo = n.toLowerCase();
  if (MODS.includes(lo)) return (lo.startsWith('r') ? 'R' : 'L') + lo.replace(/^r/, '').toUpperCase();
  if (KEYSET.has(n.toUpperCase())) return n.toUpperCase();
  const c = charKey(n);
  return c && !c[1] ? c[0] : n;
}

function upStep(s) {
  if (!s || typeof s !== 'object' || Array.isArray(s)) return s;
  const o = {};
  let used = [];
  if ('key' in s) { Object.assign(o, parseCombo(s.key)); used = ['key']; }
  else if ('down' in s) { o.down = parseSingle(s.down); used = ['down']; }
  else if ('up' in s) { o.up = parseSingle(s.up); used = ['up']; }
  else if ('type' in s) { o.text = s.type; used = ['type']; }
  else if ('scroll' in s) { o.wheel = s.scroll; used = ['scroll']; }
  else if ('repeat' in s) {
    o.repeat = s.repeat; used = ['repeat', 'steps'];
    if ('steps' in s) o.steps = Array.isArray(s.steps) ? s.steps.map(upStep) : s.steps;
  }
  // wait move moveto click n press release label 原样；多出来的字段（含第二个类型键）也原样，让校验报
  for (const [k, v] of Object.entries(s)) if (!used.includes(k)) o[k] = JSON.parse(JSON.stringify(v));
  return o;
}

/** v1 文档 → v2 文档；v 不是 1 的（v2、没写 v、别的）深拷贝原样返回。顶层顺序 v name mode author rev note … steps（同 host/stick/macro.upgrade） */
export function upgrade(doc) {
  if (!doc || typeof doc !== 'object') return doc;
  const c = JSON.parse(JSON.stringify(doc));
  if (c.v !== 1) return c;
  const out = { v: 2 };
  for (const k of ['name', 'mode', 'author', 'rev', 'note']) if (k in c) out[k] = c[k];
  for (const k of Object.keys(c)) if (!(k in out) && k !== 'v' && k !== 'steps') out[k] = c[k];
  if ('steps' in c) out.steps = Array.isArray(c.steps) ? c.steps.map(upStep) : c.steps;
  return out;
}

// ---- 结构管不到的规则 ----
const enc = new TextEncoder();
export const bytes = s => enc.encode(s).length;

/** 返回 [{path, kind:'rule', zh, en}]；path 同 schema.js（键名与下标的数组） */
export function ruleErrors(doc) {
  const out = [];
  const push = (path, zh, en) => out.push({ kind: 'rule', path, zh, en });
  let n = 0;
  const walk = (steps, path, depth) => {
    if (!Array.isArray(steps)) return;
    steps.forEach((s, i) => {
      n++;
      const p = [...path, i];
      if (!s || typeof s !== 'object') return;
      if (Array.isArray(s.wait) && s.wait.length === 2 && s.wait[0] > s.wait[1]) push([...p, 'wait'], '等待区间要先小后大', 'Wait range must be min ≤ max');
      for (const k of ['wheel', 'hwheel']) if (s[k] === 0) push([...p, k], '滚轮格数不能为 0', 'Wheel steps cannot be 0');
      if (Array.isArray(s.mods) && new Set(s.mods.map(m => String(m).toLowerCase())).size !== s.mods.length) push([...p, 'mods'], '修饰键重复了', 'Duplicate modifier');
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

/** 全部错误：结构（schema.js）+ 规则 */
export const check = doc => [...validate(D, D, doc), ...ruleErrors(doc)];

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
  if (name.toLowerCase() === 'kv') return L('宏名不能叫 kv', "Macro name can't be kv");
  return null;
}

// ---- 统计 ----
export const countSteps = steps => (steps || []).reduce((n, s) => n + 1 + (s && s.repeat ? countSteps(s.steps) : 0), 0);
export const expandCount = steps => (steps || []).reduce((n, s) => n + (s && 'repeat' in s ? (s.repeat || 0) * expandCount(s.steps) : 1), 0);
/** 粗估一轮多久（毫秒）：等待取中值、打字按每字 30 ms、其它每步 20 ms（同 v1 编辑器） */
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
