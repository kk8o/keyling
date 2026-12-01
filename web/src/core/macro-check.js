// 宏 JSON v1 的校验（与 host/stick/macro.py 逐条同规则；键表 web/spec/keys.json 由 Python 生成）。
// 两边用同一组样例对照：web/test/macro_vectors.json（node --test 与 host/tests/test_macro_web.py 都跑）。
import T from '../../spec/keys.json' with { type: 'json' };
import { L } from './i18n.js';

const LIM = T.limits;
const KEYS = new Set(T.keys87);
const MODS = T.mods;
const KINDS = ['key', 'down', 'up', 'type', 'wait', 'move', 'moveto', 'click', 'press', 'release', 'scroll', 'repeat'];
const EXTRA = { click: ['n'], repeat: ['steps'] };
const TOP = ['v', 'name', 'mode', 'author', 'rev', 'note', 'steps'];
const enc = new TextEncoder();
export const bytes = s => enc.encode(s).length;
const isInt = v => Number.isInteger(v);
const isNum = v => typeof v === 'number' && Number.isFinite(v);
const charOk = ch => T.plain.includes(ch) || T.shifted.includes(ch);

/** 一个组合 → null（合法）或原因（按当前语言）。规则同 macro.parse_key */
export function keyError(combo) {
  if (typeof combo !== 'string' || !combo.trim()) return L('按键要是非空字符串', 'Key must be a non-empty string');
  let heads, main;
  if (combo === '+' || combo.endsWith('++')) {
    const head = combo.slice(0, -1);
    heads = head ? head.slice(0, -1).split('+') : [];
    main = '+';
  } else {
    const parts = combo.split('+');
    heads = parts.slice(0, -1); main = parts[parts.length - 1];
  }
  for (const p of heads) {
    if (!MODS.includes(p.trim().toLowerCase())) return L(`未知修饰名 ${p.trim() || '（空）'}（可用 ${MODS.join(' ')}）`, `Unknown modifier ${p.trim() || '(empty)'} (valid: ${MODS.join(' ')})`);
  }
  const m = main === '+' ? main : main.trim();
  if (!m) return L(`${JSON.stringify(combo)} 缺键名`, `${JSON.stringify(combo)} is missing a key name`);
  if (KEYS.has(m.toUpperCase())) return null;
  if (m.length === 1 && charOk(m)) return null;
  const alone = MODS.includes(m.toLowerCase());
  return L(`未知键名 ${m}${alone ? `（单按修饰键写 l${m.toLowerCase()}）` : ''}`, `Unknown key ${m}${alone ? `; for the modifier alone, write l${m.toLowerCase()}` : ''}`);
}

/** 按住 / 松开的一个键：87 键名、修饰名或不用 Shift 的单个符号 */
export function singleError(name) {
  if (typeof name !== 'string' || !name.trim()) return L('按键要是非空字符串', 'Key must be a non-empty string');
  const n = name.trim().toLowerCase();
  if (MODS.includes(n)) return null;
  if (name.trim().includes('+') && name.trim() !== '+') return L('按住 / 松开只写一个键，不写组合', 'Key down / Key up takes one key, not a combination');
  const e = keyError(name);
  if (e) return e;
  const m = name.trim();
  if (m.length === 1 && T.shifted.includes(m)) return L(`${m} 要配 Shift，按住 / 松开只写一个键（写 shift 与对应的键两步）`, `${m} needs Shift; use two steps: shift and the base key`);
  return null;
}

export function nameError(name) {
  if (typeof name !== 'string' || !name) return L('宏名不能空', 'Macro name is required');
  if (bytes(name) > LIM.name) return L(`宏名最长 ${LIM.name} 字节（UTF-8），现在 ${bytes(name)}`, `Macro name is limited to ${LIM.name} bytes (UTF-8); now ${bytes(name)}`);
  if (/^[._]/.test(name) || name !== name.trim()) return L('宏名不能以 . 或 _ 开头，也不能以空格开头或结尾', "Macro name can't start with . or _, or start or end with a space");
  const bad = [...name].find(ch => '/\\:*?"<>|'.includes(ch) || ch.charCodeAt(0) < 0x20 || ch.charCodeAt(0) === 0x7f);
  if (bad) return L(`宏名不能含 ${JSON.stringify(bad)}`, `Macro name can't contain ${JSON.stringify(bad)}`);
  if (name.toLowerCase() === 'kv') return L('宏名不能叫 kv', "Macro name can't be kv");
  return null;
}

function stepErrors(s, path, depth, errs, counter) {
  counter.n++;
  if (!s || typeof s !== 'object' || Array.isArray(s)) { errs.push({ path, msg: L('步骤要是对象', 'Step must be an object') }); return; }
  const kinds = KINDS.filter(k => k in s);
  if (!kinds.length) { errs.push({ path, msg: L('不认识的步骤', 'Unknown step') }); return; }
  if (kinds.length > 1) { errs.push({ path, msg: L(`一个步骤只能有一种（这里有 ${kinds.join(' 和 ')}）`, `A step can have only one kind (found ${kinds.join(' and ')})`) }); return; }
  const k = kinds[0], v = s[k];
  const extra = Object.keys(s).filter(x => x !== k && x !== 'label' && !(EXTRA[k] || []).includes(x));
  if (extra.length) errs.push({ path, msg: L(`多余字段 ${extra.sort().join(', ')}`, `Unknown fields: ${extra.sort().join(', ')}`) });
  if ('label' in s) {
    if (typeof s.label !== 'string') errs.push({ path, msg: L('名称要是文字', 'Label must be text') });
    else if (bytes(s.label) > LIM.label) errs.push({ path, msg: L(`名称最长 ${LIM.label} 字节，现在 ${bytes(s.label)}`, `Label is limited to ${LIM.label} bytes; now ${bytes(s.label)}`) });
  }
  const e = k === 'key' ? keyError(v) : (k === 'down' || k === 'up') ? singleError(v) : null;
  if (e) { errs.push({ path, msg: e }); return; }
  const add = msg => errs.push({ path, msg });
  if (k === 'type') {
    if (typeof v !== 'string' || !v) add(L('打字内容不能空', 'Text to type is required'));
    else if (v.length > LIM.type) add(L(`打字最长 ${LIM.type} 个字符`, `Text is limited to ${LIM.type} characters`));
    else {
      const bad = [...v].find(ch => !(ch >= ' ' && ch <= '~' || ch === '\n' || ch === '\t'));
      if (bad) add(L(`只能打英文和符号，${JSON.stringify(bad)} 打不出（键盘设备打不了中文）`, `Can't type ${JSON.stringify(bad)}: only ASCII letters and symbols`));
    }
  } else if (k === 'wait') {
    if (isInt(v)) { if (v < 0 || v > LIM.wait) add(L(`等待要在 0–${LIM.wait} 毫秒`, `Wait must be 0–${LIM.wait} ms`)); }
    else if (Array.isArray(v) && v.length === 2 && v.every(isInt)) { if (!(0 <= v[0] && v[0] <= v[1] && v[1] <= LIM.wait)) add(L(`等待区间要 0 ≤ 最小 ≤ 最大 ≤ ${LIM.wait}`, `Wait range must satisfy 0 ≤ min ≤ max ≤ ${LIM.wait}`)); }
    else add(L('等待要是整数毫秒或 [最小, 最大]', 'Wait must be whole milliseconds or [min, max]'));
  } else if (k === 'move') {
    if (!(Array.isArray(v) && v.length === 2 && v.every(x => isInt(x) && Math.abs(x) <= LIM.move))) add(L(`移动要是 [dx, dy]，各在 ±${LIM.move} 以内的整数`, `Move must be [dx, dy], integers within ±${LIM.move}`));
  } else if (k === 'moveto') {
    if (!(Array.isArray(v) && v.length === 2 && v.every(x => isNum(x) && x >= 0 && x <= 100))) add(L('移到要是 [x, y]，主屏百分比 0–100', 'Move to must be [x, y], 0–100 percent of the primary display'));
  } else if (k === 'click') {
    if (!T.buttons.includes(v)) add(L(`点击只认 ${T.buttons.join(' ')}`, `Click accepts only ${T.buttons.join(' ')}`));
    if ('n' in s && !(isInt(s.n) && s.n >= 1 && s.n <= LIM.click_n)) add(L(`次数要是 1–${LIM.click_n}`, `Count must be 1–${LIM.click_n}`));
  } else if (k === 'press' || k === 'release') {
    if (!T.buttons.includes(v)) add(L(`鼠标键只认 ${T.buttons.join(' ')}`, `Mouse button accepts only ${T.buttons.join(' ')}`));
  } else if (k === 'scroll') {
    if (!(isInt(v) && v !== 0 && Math.abs(v) <= LIM.wheel)) add(L(`滚轮要是 ±${LIM.wheel} 以内、不为 0 的整数（向上为正）`, `Scroll must be a nonzero integer within ±${LIM.wheel}; positive is up`));
  } else if (k === 'repeat') {
    if (!(isInt(v) && v >= 1 && v <= LIM.repeat)) add(L(`重复次数要是 1–${LIM.repeat}`, `Repeat count must be 1–${LIM.repeat}`));
    if (depth + 1 > LIM.depth) { add(L(`重复最多嵌套 ${LIM.depth} 层`, `Repeats can nest at most ${LIM.depth} levels`)); return; }
    if (!Array.isArray(s.steps) || !s.steps.length) { errs.push({ path: path + '.steps', msg: L('重复里面要有步骤', 'Repeat needs at least one step') }); return; }
    s.steps.forEach((x, i) => stepErrors(x, `${path}.steps[${i}]`, depth + 1, errs, counter));
  }
}

/** 校验整个宏：返回 [{path, msg}]（空 = 合法）。path 形如 steps[3].steps[0]，编辑器用它标红对应积木 */
export function validate(doc) {
  if (!doc || typeof doc !== 'object' || Array.isArray(doc)) return [{ path: '', msg: L('宏要是 JSON 对象', 'Macro must be a JSON object') }];
  const errs = [];
  const extra = Object.keys(doc).filter(k => !TOP.includes(k));
  if (extra.length) errs.push({ path: '', msg: L(`多余字段 ${extra.sort().join(', ')}`, `Unknown fields: ${extra.sort().join(', ')}`) });
  if (doc.v !== 1) errs.push({ path: 'v', msg: L('v 要是 1', 'v must be 1') });
  if ('name' in doc) { const e = nameError(doc.name); if (e) errs.push({ path: 'name', msg: e }); }
  if (!['once', 'loop'].includes(doc.mode ?? 'once')) errs.push({ path: 'mode', msg: L('模式只认 once / loop', 'mode must be once or loop') });
  if ('author' in doc && !['blocks', 'agent', 'hand'].includes(doc.author)) errs.push({ path: 'author', msg: L('author 只认 blocks / agent / hand', 'author must be blocks, agent or hand') });
  if ('rev' in doc && !(isInt(doc.rev) && doc.rev >= 0)) errs.push({ path: 'rev', msg: L('rev 要是非负整数', 'rev must be a non-negative integer') });
  if ('note' in doc && !(typeof doc.note === 'string' && bytes(doc.note) <= LIM.note)) errs.push({ path: 'note', msg: L(`备注最长 ${LIM.note} 字节`, `Note is limited to ${LIM.note} bytes`) });
  if (!Array.isArray(doc.steps) || !doc.steps.length) errs.push({ path: 'steps', msg: L('至少要有一步', 'Add at least one step') });
  else {
    const counter = { n: 0 };
    doc.steps.forEach((s, i) => stepErrors(s, `steps[${i}]`, 0, errs, counter));
    if (counter.n > LIM.steps) errs.push({ path: 'steps', msg: L(`共 ${counter.n} 步，最多 ${LIM.steps}`, `${counter.n} steps; the limit is ${LIM.steps}`) });
  }
  const size = bytes(JSON.stringify(doc));
  if (size > LIM.file) errs.push({ path: '', msg: L(`文件 ${size} 字节，最多 ${LIM.file}（16 KB）`, `File is ${size} bytes; the limit is ${LIM.file} (16 KB)`) });
  return errs;
}

export const countSteps = steps => (steps || []).reduce((n, s) => n + 1 + (s && s.repeat ? countSteps(s.steps) : 0), 0);
export const expandCount = steps => (steps || []).reduce((n, s) => n + (s && s.repeat ? s.repeat * expandCount(s.steps) : 1), 0);

/** 粗估一轮多久（毫秒）：等待取中值、打字按每字 30 ms、其它每步 20 ms（播放器逐步发，步间约 10–20 ms） */
export function estimateMs(steps) {
  let t = 0;
  for (const s of steps || []) {
    if (s.repeat) t += s.repeat * estimateMs(s.steps);
    else if ('wait' in s) t += Array.isArray(s.wait) ? (s.wait[0] + s.wait[1]) / 2 : s.wait;
    else if ('type' in s) t += 30 * (s.type || '').length;
    else t += 20;
  }
  return t;
}
