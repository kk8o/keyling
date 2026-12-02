// 小型 JSON Schema 校验器：只做 web/spec/openapi.json 里用到的子集（type required properties additionalProperties enum const
// minimum maximum minLength maxLength pattern items minItems maxItems oneOf anyOf allOf $ref），另认两个扩展：
// x-case-insensitive（枚举比较忽略大小写）、x-max-bytes（按 UTF-8 字节限长）。
// 报错要给人看：每条带位置（where：第几个什么、哪个字段）和类别，文字由 msg() 在渲染时按当前语言拼；
// oneOf / anyOf 不罗列每个分支的失败，而是挑最像的那个分支报，或者说「认不出是哪种写法、可用哪些字段」。
import { L } from './i18n.js';

const tyOf = v => v === null ? 'null' : Array.isArray(v) ? 'array' : typeof v === 'number' ? (Number.isInteger(v) ? 'integer' : 'number') : typeof v;
const isObj = v => tyOf(v) === 'object';
const tx = (o, k) => o && L(o[k], (o['x-en'] && o['x-en'][k]) || o[k]);

/** 展开 $ref（只认本文档内的 #/...）；$ref 旁边的键（description 等）盖在目标上 */
export function deref(root, s) {
  for (let n = 0; s && s.$ref && n < 32; n++) {
    const { $ref, ...rest } = s;
    const t = $ref.slice(2).split('/').reduce((o, k) => o && o[k.replace(/~1/g, '/').replace(/~0/g, '~')], root);
    s = t && { ...t, ...rest, $name: s.$name || $ref.split('/').pop() };
  }
  return s;
}

/** 枚举 / 常量的全部取值（anyOf / oneOf 套着的也收进来）；不是纯取值表返回 null。ci：有一层不分大小写 */
export function values(root, s, seen = 0) {
  s = deref(root, s);
  if (!s || seen > 8) return null;
  if (s.enum) return { list: s.enum, ci: !!s['x-case-insensitive'] };
  if ('const' in s) return { list: [s.const], ci: false };
  const alts = s.anyOf || s.oneOf;
  if (!alts) return null;
  const r = { list: [], ci: !!s['x-case-insensitive'] };
  for (const b of alts) {
    const v = values(root, b, seen + 1);
    if (!v) return null;
    r.list.push(...v.list); r.ci ||= v.ci;
  }
  return r;
}

/** 只按 ASCII 转小写（同设备播放器的 Lua :lower()）：toLowerCase 会把 U+212A 开尔文符号变成 k */
export const asciiLower = s => s.replace(/[A-Z]/g, c => String.fromCharCode(c.charCodeAt(0) + 32));
const same = (a, b, ci) => ci && typeof a === 'string' && typeof b === 'string' ? asciiLower(a) === asciiLower(b) : JSON.stringify(a) === JSON.stringify(b);
const bytes = s => { let n = 0; for (const c of s) { const p = c.codePointAt(0); n += p < 0x80 ? 1 : p < 0x800 ? 2 : p < 0x10000 ? 3 : 4; } return n; };

/** 编辑距离（不分大小写） */
function dist(a, b) {
  a = a.toLowerCase(); b = b.toLowerCase();
  let p = [...Array(b.length + 1).keys()];
  for (let i = 1; i <= a.length; i++) {
    const q = [i];
    for (let j = 1; j <= b.length; j++) q[j] = Math.min(p[j] + 1, q[j - 1] + 1, p[j - 1] + (a[i - 1] === b[j - 1] ? 0 : 1));
    p = q;
  }
  return p[b.length];
}
/** 拼错时最像的那个（太不像就不猜） */
export function near(v, list) {
  if (typeof v !== 'string' || !v) return;
  let best, bd = 1e9;
  for (const c of list) {
    if (typeof c !== 'string') continue;
    const a = v.toLowerCase(), b = c.toLowerCase();
    const d = Math.min(a.length, b.length) > 2 && (a.startsWith(b) || b.startsWith(a)) ? 0.5 : dist(a, b);
    if (d < bd) { bd = d; best = c; }
  }
  return bd <= Math.max(2, v.length / 3) ? best : undefined;
}

/**
 * 校验。返回错误列表 [{kind, path, where, ...}]，空表示通过。
 * path：值里的位置（键名 / 下标）；where：给人看的位置段 {k} 字段 或 {i, t} 第 i 个（t 是那一项结构的 title 对象）。
 */
export function validate(root, schema, value) {
  const out = [];
  check(root, schema, value, [], [], out);
  return out;
}

function check(root, s, x, path, where, out) {
  s = deref(root, s);
  if (!s || s === true) return;
  const push = (kind, o) => out.push({ kind, path, where, s, value: x, ...o });
  const t = tyOf(x);
  if (s.type) {
    const want = [].concat(s.type);
    if (!want.some(k => k === t || (k === 'number' && t === 'integer'))) return push('type', { want, got: t });
  }
  const ci = !!s['x-case-insensitive'];
  if ('const' in s && !same(s.const, x, ci)) return push('const', { want: s.const });
  if (s.enum && !s.enum.some(e => same(e, x, ci))) return push('enum', { list: s.enum, near: near(x, s.enum) });
  if (t === 'string') {
    const n = [...x].length;
    if (s.minLength != null && n < s.minLength) push('minLength', { n: s.minLength });
    if (s.maxLength != null && n > s.maxLength) push('maxLength', { n: s.maxLength, got: n });
    if (s['x-max-bytes'] != null && bytes(x) > s['x-max-bytes']) push('maxBytes', { n: s['x-max-bytes'], got: bytes(x) });
    if (s.pattern) { let re; try { re = new RegExp(s.pattern, 'u'); } catch { } if (re && !re.test(x)) push('pattern', { re: s.pattern }); }
  }
  if (t === 'integer' || t === 'number') {
    if (s.minimum != null && x < s.minimum) push('minimum', { n: s.minimum });
    if (s.maximum != null && x > s.maximum) push('maximum', { n: s.maximum });
  }
  if (t === 'array') {
    if (s.minItems != null && x.length < s.minItems) push('minItems', { n: s.minItems });
    if (s.maxItems != null && x.length > s.maxItems) push('maxItems', { n: s.maxItems, got: x.length });
    if (s.items) {
      const it = deref(root, s.items);
      x.forEach((v, i) => check(root, it, v, [...path, i], [...where, { i, t: it }], out));
    }
  }
  if (t === 'object') {
    for (const k of s.required || []) if (!(k in x)) push('required', { key: k });
    const props = s.properties || {};
    for (const k of Object.keys(x)) {
      if (k in props) check(root, props[k], x[k], [...path, k], [...where, { k }], out);
      else if (s.additionalProperties === false) push('extra', { key: k, avail: Object.keys(props), near: near(k, Object.keys(props)) });
      else if (isObj(s.additionalProperties)) check(root, s.additionalProperties, x[k], [...path, k], [...where, { k }], out);
    }
  }
  for (const b of s.allOf || []) check(root, b, x, path, where, out);
  const alts = s.oneOf || s.anyOf;
  if (!alts) return;
  const res = alts.map(b => { const o = []; check(root, b, x, path, where, o); return o; });
  const passed = res.filter(r => !r.length).length;
  if (passed && !(s.oneOf && passed > 1)) return;
  const bs = alts.map(b => deref(root, b));
  const hit = t === 'object' ? bs.map((b, i) => i).filter(i => (bs[i].required || []).length && bs[i].required.every(k => k in x)) : [];
  if (passed > 1 || hit.length > 1) return push('multi', { keys: hit.map(i => bs[i].required[0]) });
  const vals = values(root, s);
  if (vals) return push('enum', { list: vals.list, near: near(x, vals.list) });
  if (hit.length === 1) return out.push(...res[hit[0]]);
  const objs = bs.filter(b => b.properties);
  if (t === 'object' && objs.length) {
    const avail = [...new Set(objs.flatMap(b => Object.keys(b.properties)))];
    const unknown = Object.keys(x).filter(k => !avail.includes(k));
    return push('form', { unknown, avail, near: unknown.length === 1 ? near(unknown[0], avail) : undefined });
  }
  // 挑不是「这一层类型就不对」的分支里错得最少的；都类型不对就合起来报一个
  const cand = res.filter(r => !(r.length === 1 && r[0].kind === 'type' && r[0].path === path)).sort((a, b) => a.length - b.length);
  if (cand.length) return out.push(...cand[0]);
  push('type', { want: [...new Set(res.flatMap(r => r[0].want || []))], got: t });
}

// ---- 给人看 ----
const TY = { string: ['字符串', 'string'], integer: ['整数', 'integer'], number: ['数', 'number'], boolean: ['true / false', 'boolean'],
  object: ['对象 {…}', 'object {…}'], array: ['数组 […]', 'array […]'], null: ['null', 'null'] };
export const tyName = k => (TY[k] ? L(TY[k][0], TY[k][1]) : k);
const q = v => JSON.stringify(v);
const list = (a, n = 16) => a.length > n ? a.slice(0, n).map(q).join(L('、', ', ')) + L(` 等 ${a.length} 个`, `, … (${a.length} in all)`) : a.map(q).join(L('、', ', '));
const keys = a => a.join(' / ');

/** 位置：「第 1 个动作 › mods › 第 2 项」；根上的错返回空串 */
export function whereText(e) {
  return e.where.map(w => 'k' in w ? w.k
    : w.t && w.t.title ? L(`第 ${w.i + 1} 个${w.t.title}`, `${tx(w.t, 'title').toLowerCase()} ${w.i + 1}`)
      : L(`第 ${w.i + 1} 项`, `item ${w.i + 1}`)).join(' › ');
}

/** 一条错误的说明（不含位置） */
export function msg(e) {
  const nr = e.near != null ? L(`，是不是 ${q(e.near)}？`, `. Did you mean ${q(e.near)}?`) : '';
  switch (e.kind) {
    case 'type': return L(`应为${e.want.map(tyName).join('或')}，这里是${tyName(e.got)}`, `Expected ${e.want.map(tyName).join(' or ')}, got ${tyName(e.got)}`);
    case 'const': return L(`只能是 ${q(e.want)}`, `Must be ${q(e.want)}`);
    case 'enum': return L(`${q(e.value)} 不在可选值里`, `${q(e.value)} is not an allowed value`) + (nr || L(`。可选：${list(e.list)}`, `. Allowed: ${list(e.list)}`));
    case 'minLength': return L(`至少 ${e.n} 个字符`, `At least ${e.n} characters`);
    case 'maxLength': return L(`最多 ${e.n} 个字符，现在 ${e.got} 个`, `At most ${e.n} characters; this has ${e.got}`);
    case 'maxBytes': return L(`最多 ${e.n} 字节（UTF-8，一个汉字 3 字节），现在 ${e.got} 字节`, `At most ${e.n} bytes (UTF-8; a Chinese character is 3 bytes); this has ${e.got}`);
    case 'pattern': return L(`格式不对，要符合 ${e.re}`, `Wrong format; must match ${e.re}`);
    case 'minimum': return L(`不能小于 ${e.n}`, `Must be at least ${e.n}`);
    case 'maximum': return L(`不能大于 ${e.n}`, `Must be at most ${e.n}`);
    case 'minItems': return L(`至少 ${e.n} 项`, `At least ${e.n} items`);
    case 'maxItems': return L(`最多 ${e.n} 项，现在 ${e.got} 项`, `At most ${e.n} items; this has ${e.got}`);
    case 'required': return L(`缺少必填字段 ${e.key}`, `Missing required field ${e.key}`);
    case 'extra': return L(`没有字段 ${e.key}`, `There is no field ${e.key}`) + (nr || L(`。可用：${keys(e.avail)}`, `. Available: ${keys(e.avail)}`));
    case 'multi': return L(`只能写一种写法，${keys(e.keys)} 同时出现了`, `Use exactly one form; found ${keys(e.keys)} together`);
    case 'form': return (e.unknown.length ? L(`没有字段 ${keys(e.unknown)}`, `There is no field ${keys(e.unknown)}`) : L('是空的', 'It is empty'))
      + (nr || L(`。可用：${keys(e.avail)}`, `. Available: ${keys(e.avail)}`));
  }
  return e.kind;
}

// ---- 最接近的正确写法：从定义的示例里挑 ----
const tokens = v => new Set((JSON.stringify(v) || '').toLowerCase().match(/[a-z0-9_]+/g) || []);
const tokHit = (a, b) => a === b || (a.length > 2 && b.length > 2 && (a.startsWith(b) || b.startsWith(a)));

/** 按路径取值；路径里的数字下标当通配，收集所有示例里同一位置的片段 */
function pick(v, path) {
  let cur = [v];
  for (const k of path) cur = cur.flatMap(c => typeof k === 'number' ? (Array.isArray(c) ? c : []) : isObj(c) && k in c ? [c[k]] : []);
  return cur;
}

/**
 * 最接近的正确写法：在锚点（见 explain）上和各示例同一位置的片段比字面上的词（键名、取值），重合最多的胜出。
 * examples：[{name, value}]。返回 {value, name} 或 undefined（一个词都不沾就不猜）
 */
export function suggest(anchor, bad, examples) {
  const mine = tokens(bad);
  let best, score = 0;
  for (const ex of examples) for (const frag of pick(ex.value, anchor)) {
    const tk = [...tokens(frag)];
    let s = -tk.length / 1000;   // 一样多时挑短的
    for (const a of mine) if (tk.some(b => tokHit(a, b))) s++;
    if (s > score && !same(frag, bad)) { score = s; best = { value: frag, name: ex.name }; }
  }
  return best;
}

// ---- 接口页的显示辅助（纯函数）：JSON 高亮、搜索命中 ----
const TOK = /("(?:[^"\\\n]|\\.)*")(?=\s*:)|("(?:[^"\\\n]|\\.)*"?)|(-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)|\b(true|false|null)\b|([{}[\],:])/g;

/** 把 JSON 文本（可以写错一半）切成 [类别, 原文]：k 键、s 字符串、n 数、b true / false / null、p 标点、'' 其它。拼回去就是原文 */
export function jsonTokens(t) {
  const out = [];
  let i = 0, m;
  TOK.lastIndex = 0;
  while ((m = TOK.exec(t))) {
    if (m.index > i) out.push(['', t.slice(i, m.index)]);
    out.push([m[1] ? 'k' : m[2] ? 's' : m[3] ? 'n' : m[4] ? 'b' : 'p', m[0]]);
    i = TOK.lastIndex;
  }
  if (i < t.length) out.push(['', t.slice(i)]);
  return out;
}
/** 转义成可放进 innerHTML 的文字 */
export const escHtml = s => s.replace(/[&<>]/g, c => (c === '&' ? '&amp;' : c === '<' ? '&lt;' : '&gt;'));
/** 高亮成 HTML：每段包 <span class="j-类别">，文字都转义过 */
export const hlJson = t => jsonTokens(t).map(([c, v]) => (c ? `<span class="j-${c}">${escHtml(v)}</span>` : escHtml(v))).join('');

/** 搜索命中：text 按 needle（不分大小写）切成 [片段, 是否命中]；needle 空返回整段 */
export function marks(text, needle) {
  const lo = text.toLowerCase(), n = needle.toLowerCase(), out = [];
  if (!n) return [[text, false]];
  let i = 0, j;
  while ((j = lo.indexOf(n, i)) >= 0) {
    if (j > i) out.push([text.slice(i, j), false]);
    out.push([text.slice(j, j + n.length), true]);
    i = j + n.length;
  }
  if (i < text.length) out.push([text.slice(i), false]);
  return out;
}

/**
 * 校验并给每条错误挑建议（fix，替换 body 里 anchor 那一层）。body 是整个请求体。
 * 锚点：出错位置往上最近的、本身是对象的「第几项」（如第 1 个动作）；没有就取最近的「第几项」；
 * 都没有：错在根对象上取整个请求体，错在根下某个字段取那个字段。已经猜出拼写（near）的不再给示例。
 */
export function explain(root, schema, body, examples = []) {
  const at = p => p.reduce((o, k) => o == null ? o : o[k], body);
  return validate(root, schema, body).map(e => {
    let cut = -1, obj = -1;
    e.path.forEach((k, i) => { if (typeof k === 'number') { cut = i + 1; if (isObj(at(e.path.slice(0, i + 1)))) obj = i + 1; } });
    const anchor = e.path.slice(0, obj > 0 ? obj : cut > 0 ? cut : e.path.length);
    return { ...e, anchor, fix: e.near != null ? undefined : suggest(anchor, at(anchor), examples) };
  });
}
