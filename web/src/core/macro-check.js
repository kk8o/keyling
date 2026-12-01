// 宏 JSON v1 的校验（与 host/stick/macro.py 逐条同规则；键表 web/spec/keys.json 由 Python 生成）。
// 两边用同一组样例对照：web/test/macro_vectors.json（node --test 与 host/tests/test_macro_web.py 都跑）。
import T from '../../spec/keys.json' with { type: 'json' };

const L = T.limits;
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

/** 一个组合 → null（合法）或中文原因。规则同 macro.parse_key */
export function keyError(combo) {
  if (typeof combo !== 'string' || !combo.trim()) return `按键要是非空字符串`;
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
    if (!MODS.includes(p.trim().toLowerCase())) return `未知修饰名 ${p.trim() || '（空）'}（可用 ${MODS.join(' ')}）`;
  }
  const m = main === '+' ? main : main.trim();
  if (!m) return `${JSON.stringify(combo)} 缺键名`;
  if (KEYS.has(m.toUpperCase())) return null;
  if (m.length === 1 && charOk(m)) return null;
  return `未知键名 ${m}${MODS.includes(m.toLowerCase()) ? `（单按修饰键写 l${m.toLowerCase()}）` : ''}`;
}

/** 按住 / 松开的一个键：87 键名、修饰名或不用 Shift 的单个符号 */
export function singleError(name) {
  if (typeof name !== 'string' || !name.trim()) return '按键要是非空字符串';
  const n = name.trim().toLowerCase();
  if (MODS.includes(n)) return null;
  if (name.trim().includes('+') && name.trim() !== '+') return '按住 / 松开只写一个键，不写组合';
  const e = keyError(name);
  if (e) return e;
  const m = name.trim();
  if (m.length === 1 && T.shifted.includes(m)) return `${m} 要配 Shift，按住 / 松开只写一个键（写 shift 与对应的键两步）`;
  return null;
}

export function nameError(name) {
  if (typeof name !== 'string' || !name) return '宏名不能空';
  if (bytes(name) > L.name) return `宏名最长 ${L.name} 字节（UTF-8），现在 ${bytes(name)}`;
  if (/^[._]/.test(name) || name !== name.trim()) return '宏名不能以 . 或 _ 开头，也不能以空格开头或结尾';
  const bad = [...name].find(ch => '/\\:*?"<>|'.includes(ch) || ch.charCodeAt(0) < 0x20 || ch.charCodeAt(0) === 0x7f);
  if (bad) return `宏名不能含 ${JSON.stringify(bad)}`;
  if (name.toLowerCase() === 'kv') return '宏名不能叫 kv';
  return null;
}

function stepErrors(s, path, depth, errs, counter) {
  counter.n++;
  if (!s || typeof s !== 'object' || Array.isArray(s)) { errs.push({ path, msg: '步骤要是对象' }); return; }
  const kinds = KINDS.filter(k => k in s);
  if (!kinds.length) { errs.push({ path, msg: '不认识的步骤' }); return; }
  if (kinds.length > 1) { errs.push({ path, msg: `一个步骤只能有一种（这里有 ${kinds.join(' 和 ')}）` }); return; }
  const k = kinds[0], v = s[k];
  const extra = Object.keys(s).filter(x => x !== k && x !== 'label' && !(EXTRA[k] || []).includes(x));
  if (extra.length) errs.push({ path, msg: `多余字段 ${extra.sort().join(', ')}` });
  if ('label' in s) {
    if (typeof s.label !== 'string') errs.push({ path, msg: '名称要是文字' });
    else if (bytes(s.label) > L.label) errs.push({ path, msg: `名称最长 ${L.label} 字节，现在 ${bytes(s.label)}` });
  }
  const e = k === 'key' ? keyError(v) : (k === 'down' || k === 'up') ? singleError(v) : null;
  if (e) { errs.push({ path, msg: e }); return; }
  const add = msg => errs.push({ path, msg });
  if (k === 'type') {
    if (typeof v !== 'string' || !v) add('打字内容不能空');
    else if (v.length > L.type) add(`打字最长 ${L.type} 个字符`);
    else {
      const bad = [...v].find(ch => !(ch >= ' ' && ch <= '~' || ch === '\n' || ch === '\t'));
      if (bad) add(`只能打英文和符号，${JSON.stringify(bad)} 打不出（键盘设备打不了中文）`);
    }
  } else if (k === 'wait') {
    if (isInt(v)) { if (v < 0 || v > L.wait) add(`等待要在 0–${L.wait} 毫秒`); }
    else if (Array.isArray(v) && v.length === 2 && v.every(isInt)) { if (!(0 <= v[0] && v[0] <= v[1] && v[1] <= L.wait)) add(`等待区间要 0 ≤ 最小 ≤ 最大 ≤ ${L.wait}`); }
    else add('等待要是整数毫秒或 [最小, 最大]');
  } else if (k === 'move') {
    if (!(Array.isArray(v) && v.length === 2 && v.every(x => isInt(x) && Math.abs(x) <= L.move))) add(`移动要是 [dx, dy]，各在 ±${L.move} 以内的整数`);
  } else if (k === 'moveto') {
    if (!(Array.isArray(v) && v.length === 2 && v.every(x => isNum(x) && x >= 0 && x <= 100))) add('移到要是 [x, y]，主屏百分比 0–100');
  } else if (k === 'click') {
    if (!T.buttons.includes(v)) add(`点击只认 ${T.buttons.join(' ')}`);
    if ('n' in s && !(isInt(s.n) && s.n >= 1 && s.n <= L.click_n)) add(`次数要是 1–${L.click_n}`);
  } else if (k === 'press' || k === 'release') {
    if (!T.buttons.includes(v)) add(`鼠标键只认 ${T.buttons.join(' ')}`);
  } else if (k === 'scroll') {
    if (!(isInt(v) && v !== 0 && Math.abs(v) <= L.wheel)) add(`滚轮要是 ±${L.wheel} 以内、不为 0 的整数（向上为正）`);
  } else if (k === 'repeat') {
    if (!(isInt(v) && v >= 1 && v <= L.repeat)) add(`重复次数要是 1–${L.repeat}`);
    if (depth + 1 > L.depth) { add(`重复最多嵌套 ${L.depth} 层`); return; }
    if (!Array.isArray(s.steps) || !s.steps.length) { errs.push({ path: path + '.steps', msg: '重复里面要有步骤' }); return; }
    s.steps.forEach((x, i) => stepErrors(x, `${path}.steps[${i}]`, depth + 1, errs, counter));
  }
}

/** 校验整个宏：返回 [{path, msg}]（空 = 合法）。path 形如 steps[3].steps[0]，编辑器用它标红对应积木 */
export function validate(doc) {
  if (!doc || typeof doc !== 'object' || Array.isArray(doc)) return [{ path: '', msg: '宏要是 JSON 对象' }];
  const errs = [];
  const extra = Object.keys(doc).filter(k => !TOP.includes(k));
  if (extra.length) errs.push({ path: '', msg: `多余字段 ${extra.sort().join(', ')}` });
  if (doc.v !== 1) errs.push({ path: 'v', msg: 'v 要是 1' });
  if ('name' in doc) { const e = nameError(doc.name); if (e) errs.push({ path: 'name', msg: e }); }
  if (!['once', 'loop'].includes(doc.mode ?? 'once')) errs.push({ path: 'mode', msg: '模式只认 once / loop' });
  if ('author' in doc && !['blocks', 'agent', 'hand'].includes(doc.author)) errs.push({ path: 'author', msg: 'author 只认 blocks / agent / hand' });
  if ('rev' in doc && !(isInt(doc.rev) && doc.rev >= 0)) errs.push({ path: 'rev', msg: 'rev 要是非负整数' });
  if ('note' in doc && !(typeof doc.note === 'string' && bytes(doc.note) <= L.note)) errs.push({ path: 'note', msg: `备注最长 ${L.note} 字节` });
  if (!Array.isArray(doc.steps) || !doc.steps.length) errs.push({ path: 'steps', msg: '至少要有一步' });
  else {
    const counter = { n: 0 };
    doc.steps.forEach((s, i) => stepErrors(s, `steps[${i}]`, 0, errs, counter));
    if (counter.n > L.steps) errs.push({ path: 'steps', msg: `共 ${counter.n} 步，最多 ${L.steps}` });
  }
  const size = bytes(JSON.stringify(doc));
  if (size > L.file) errs.push({ path: '', msg: `文件 ${size} 字节，最多 ${L.file}（16 KB）` });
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
