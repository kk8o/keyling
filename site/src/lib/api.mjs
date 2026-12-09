// 接口参考：构建时读 web/spec/openapi.json（OpenAPI 3.1，设备网页「接口」页用的同一份定义），生成文档页的 HTML。
// 文档区（src/lib/docs.ts）把这些页接在文档列表里：/docs/api/ 是总览，/docs/api/<组的 x-id> 每组一页。
// 只认定义里写了的：骨架接口缺什么就不显示什么，定义补全后重新构建就完整。
// 双语：中文在标准键（summary / description / title / name），英文在同一对象的 x-en；英文页缺了用中文顶上（lang="zh-CN"），页面上有提示。
// 锚点只取决于方法与路径（如 post-v1-hid-arm）、组的 x-id 与结构名，不随语言与文字变。
import fs from 'node:fs';
import path from 'node:path';
import { REPO } from './release.mjs';
import { esc, codeBlock } from './markdown.mjs';

export const SPEC_REL = 'web/spec/openapi.json';
export const SPEC_FILE = path.join(REPO, ...SPEC_REL.split('/'));
const METHODS = ['get', 'put', 'post', 'delete', 'patch'];
const ANCHOR_LABEL = { zh: '本节链接：', en: 'Link to this section: ' };

let cache = null;
/** 读定义（按修改时间缓存，本地预览时改了定义刷新就能看到）。 */
export function loadSpec() {
  const mtime = fs.statSync(SPEC_FILE).mtimeMs;
  if (!cache || cache.mtime !== mtime) cache = { mtime, spec: JSON.parse(fs.readFileSync(SPEC_FILE, 'utf8')) };
  return cache.spec;
}
export const specVersion = () => fs.statSync(SPEC_FILE).mtimeMs;

/** 方法 + 路径 → 锚点：post /v1/hid/arm → post-v1-hid-arm。 */
export const opAnchor = (method, p) => `${method}-${p}`.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '');
export const schemaAnchor = (name) => `schema-${name.toLowerCase().replace(/[^a-z0-9]+/g, '-')}`;
const fmt = (s, vars) => s.replace(/\{(\w+)\}/g, (all, k) => (k in vars ? String(vars[k]) : all));

/** 定义里的分组与接口（按文件顺序）。 */
export function groups(spec) {
  const out = (spec.tags || []).filter((t) => t['x-id']).map((tag) => ({ tag, id: tag['x-id'], ops: [] }));
  const byName = new Map(out.map((g) => [g.tag.name, g]));
  for (const [p, item] of Object.entries(spec.paths || {})) {
    for (const [m, op] of Object.entries(item)) {
      if (!METHODS.includes(m)) continue;
      const g = byName.get((op.tags || [])[0]);
      if (g) g.ops.push({ method: m, path: p, op, anchor: opAnchor(m, p) });
    }
  }
  return out;
}

// ---------------------------------------------------------------- 文字

/** 取一段说明：中文页取标准键；英文页取 x-en，缺了回落中文并记一笔。返回 { s, zh } 或 null。 */
function tr(ctx, obj, key = 'description') {
  if (!obj || typeof obj !== 'object') return null;
  const zh = typeof obj[key] === 'string' && obj[key] ? obj[key] : null;
  if (ctx.locale === 'zh') return zh ? { s: zh } : null;
  const en = obj['x-en'] && typeof obj['x-en'][key] === 'string' && obj['x-en'][key] ? obj['x-en'][key] : null;
  if (en) return { s: en };
  if (zh) { ctx.missing++; return { s: zh, zh: true }; }
  return null;
}
const plain = (t) => (t ? t.s : '');

/** 「POST /v1/hid/arm」这样的接口名 → 站内链接；不认识的返回 null。 */
function endpointHref(ctx, text) {
  const m = /^(GET|PUT|POST|DELETE|PATCH) (\/\S*?)(?:\?\S*)?$/.exec(text);
  if (!m) return null;
  const hit = ctx.index.get(`${m[1].toLowerCase()} ${m[2]}`);
  if (!hit || hit.anchor === ctx.self) return null;
  return hit.id === ctx.page ? `#${hit.anchor}` : `${ctx.pageUrl(hit.id)}#${hit.anchor}`;
}

/** 行内文字：反引号是代码；正文里提到的接口（POST /v1/hid/arm）自动链到它那一节。 */
function inline(ctx, s) {
  let out = '';
  for (const part of String(s).split(/(`[^`\n]+`)/)) {
    if (part.length > 2 && part.startsWith('`') && part.endsWith('`')) {
      const code = part.slice(1, -1);
      const h = endpointHref(ctx, code.trim());
      out += h ? `<a href="${esc(h)}"><code>${esc(code)}</code></a>` : `<code>${esc(code)}</code>`;
    } else {
      out += esc(part).replace(/\b(GET|PUT|POST|DELETE|PATCH) (\/(?:v1|prov)(?:\/[a-z0-9_]+)*)/g, (all) => {
        const h = endpointHref(ctx, all);
        return h ? `<a href="${esc(h)}">${all}</a>` : all;
      });
    }
  }
  return out;
}
const txt = (ctx, t) => (t ? (t.zh ? `<span lang="zh-CN">${inline(ctx, t.s)}</span>` : inline(ctx, t.s)) : '');

/** 多段说明（info、鉴权规则）：空行分段，「- 」是列表，「1. 」是编号列表。 */
function block(ctx, t) {
  if (!t) return '';
  let html = '', para = [], list = null;
  const flushP = () => { if (para.length) html += `<p>${inline(ctx, para.join(' '))}</p>\n`; para = []; };
  const flushL = () => { if (list) html += `<${list.tag}>${list.items.map((i) => `<li>${inline(ctx, i)}</li>`).join('')}</${list.tag}>\n`; list = null; };
  for (const raw of t.s.split('\n')) {
    const l = raw.trim();
    let m;
    if (!l) { flushP(); flushL(); continue; }
    if ((m = /^[-*] (.*)$/.exec(l)) || (m = /^\d+[.)] (.*)$/.exec(l))) {
      const tag = /^[-*] /.test(l) ? 'ul' : 'ol';
      flushP();
      if (!list || list.tag !== tag) { flushL(); list = { tag, items: [] }; }
      list.items.push(m[1]);
      continue;
    }
    flushL();
    para.push(l);
  }
  flushP(); flushL();
  return t.zh ? `<div lang="zh-CN">${html}</div>\n` : html;
}

// ---------------------------------------------------------------- 结构

/** 展开 $ref。与 $ref 并列的键（如 description）盖过被引用结构里的同名键，外层的优先。返回 { s, name }。 */
function resolve(ctx, node) {
  const sibs = [];
  let s = node, name = null;
  const seen = new Set();
  while (s && typeof s === 'object' && typeof s.$ref === 'string') {
    const ref = s.$ref;
    const { $ref, ...rest } = s;
    if (Object.keys(rest).length) sibs.push(rest);
    if (seen.has(ref)) break;
    seen.add(ref);
    const keys = ref.replace(/^#\//, '').split('/').map((k) => k.replace(/~1/g, '/').replace(/~0/g, '~'));
    name = ref.startsWith('#/components/schemas/') ? keys[keys.length - 1] : null;
    s = keys.reduce((o, k) => (o && typeof o === 'object' ? o[k] : undefined), ctx.spec);
    if (!s) ctx.notes.push(`引用 ${ref} 找不到`);
  }
  let out = { ...(s || {}) };
  delete out.$ref;
  for (const o of sibs.reverse()) out = { ...out, ...o, 'x-en': { ...(out['x-en'] || {}), ...(o['x-en'] || {}) } };
  return { s: out, name };
}
const isObj = (s) => !!(s && (s.properties || s.type === 'object' || (Array.isArray(s.type) && s.type.includes('object') && s.properties)));
const isArr = (s) => s && (s.type === 'array' || (Array.isArray(s.type) && s.type.includes('array')));
/** 单独成表的名字表：枚举很长，或带用途码 / 位（时间线要用）。 */
const isNameTable = (s) => Array.isArray(s.enum) && (s.enum.length > 12 || !!s['x-codes'] || !!s['x-bits']);
const lit = (v) => (typeof v === 'string' ? v : JSON.stringify(v));
const codeLit = (v) => `<code>${esc(lit(v))}</code>`;

function typeText(ctx, s) {
  if (s.contentMediaType && !/json|text/.test(s.contentMediaType)) return 'binary';
  const arr = () => {
    if (!s.items) return 'array';
    const t = typeText(ctx, resolve(ctx, s.items).s) || 'any';
    return t.includes('|') ? `(${t})[]` : `${t}[]`;
  };
  if (Array.isArray(s.type)) return s.type.map((x) => (x === 'array' ? arr() : x)).join(' | ');
  if (s.type === 'array') return arr();
  if (s.type) return s.type;
  if ('const' in s) return s.const === null ? 'null' : typeof s.const;
  if (Array.isArray(s.enum)) return [...new Set(s.enum.map((v) => (v === null ? 'null' : typeof v)))].join(' | ');
  const alts = s.oneOf || s.anyOf;
  if (alts) {
    if (alts.some((a) => isObj(resolve(ctx, a).s))) return 'object';
    return [...new Set(alts.map((a) => typeText(ctx, resolve(ctx, a).s)).filter(Boolean))].join(' | ');
  }
  return s.properties ? 'object' : '';
}

/** 名字表的短名：说明的第一段（「标准 87 键（…）」→「标准 87 键」）。 */
function tableLabel(ctx, s) {
  const t = tr(ctx, s, 'title') || tr(ctx, s);
  const head = t ? t.s.split(/[（(：:。，,.]/)[0].trim() : '';
  return head && head.length <= 24 ? head : '';
}

function nameTableLink(ctx, name, s) {
  ctx.tables.set(name, s);
  const label = tableLabel(ctx, s);
  return `<a href="#${schemaAnchor(name)}">${label ? esc(label) : `<code>${esc(name)}</code>`}</a>`;
}

/** 取值一栏：常量、枚举（长的链到名字表）、几种写法、格式、默认值、不分大小写。 */
function valuesHtml(ctx, s, name) {
  const L = ctx.L.fmt;
  const parts = [];
  if (isArr(s) && s.items) {
    const r = resolve(ctx, s.items);
    const v = valuesHtml(ctx, r.s, r.name);
    if (v) parts.push(v);
  }
  if ('const' in s) parts.push(codeLit(s.const));
  if (Array.isArray(s.enum)) {
    if (name && isNameTable(s)) parts.push(nameTableLink(ctx, name, s));
    else parts.push(s.enum.map(codeLit).join(' '));
  }
  const alts = s.oneOf || s.anyOf;
  if (alts && !alts.some((a) => isObj(resolve(ctx, a).s))) {
    const vs = alts.map((a) => { const r = resolve(ctx, a); return valuesHtml(ctx, r.s, r.name); }).filter(Boolean);
    if (vs.length) parts.push(vs.join(' / '));
  }
  if (s.pattern && !Array.isArray(s.enum)) parts.push(fmt(L.pattern, { v: `<code>${esc(s.pattern)}</code>` }));
  if ('default' in s) parts.push(fmt(L.defaultV, { v: codeLit(s.default) }));
  if (s['x-case-insensitive'] && !(name && isNameTable(s))) parts.push(esc(L.caseInsensitive));
  return parts.join(esc(L.sep));
}

const span = (a, b) => {
  if (a == null && b == null) return '';
  if (a != null && b != null) return a === b ? `${a}` : a < 0 ? `${a} – ${b}` : `${a}–${b}`;
  return a != null ? `≥ ${a}` : `≤ ${b}`;
};

/** 范围一栏：数值上下限、长度、字节、项数。 */
function rangeText(ctx, s) {
  const L = ctx.L.fmt;
  const r = [];
  const n = span(s.minimum ?? s.exclusiveMinimum, s.maximum ?? s.exclusiveMaximum);
  if (n) r.push(n);
  const bytes = s['x-max-bytes'];
  if ((s.minLength != null || s.maxLength != null) && !(bytes && s.maxLength === bytes && !s.minLength)) {
    r.push(fmt(L.len, { v: span(s.minLength, s.maxLength) }));
  }
  if (bytes) r.push(fmt(L.bytes, { n: bytes }));
  if (isArr(s)) {
    const k = span(s.minItems, s.maxItems);
    if (k) r.push(fmt(L.items, { v: k }));
    if (s.items) {
      const inner = rangeText(ctx, resolve(ctx, s.items).s);
      if (inner) r.push(fmt(L.each, { v: inner }));
    }
  }
  return r.join(L.sep);
}

/** 结构 → 字段表的行。嵌套的缩进一级；几种写法之一的，每种写法一行（斜体），下面是它的字段。 */
function fieldRows(ctx, s, depth, out, stack) {
  if (s.properties) {
    const req = new Set(s.required || []);
    for (const [k, v] of Object.entries(s.properties)) propRow(ctx, k, v, req.has(k), depth, out, stack);
  }
  if (isArr(s) && s.items) {
    const r = resolve(ctx, s.items);
    if (!(r.name && stack.includes(r.name))) fieldRows(ctx, r.s, depth, out, r.name ? [...stack, r.name] : stack);
  }
  const alts = s.oneOf || s.anyOf;
  if (alts && alts.some((a) => isObj(resolve(ctx, a).s))) {
    alts.forEach((a, i) => {
      const r = resolve(ctx, a);
      const title = tr(ctx, r.s, 'title');
      out.push({ depth, variant: true, name: title ? txt(ctx, title) : `#${i + 1}`, type: esc(typeText(ctx, r.s)),
        req: '', values: '', range: '', desc: txt(ctx, tr(ctx, r.s)) });
      if (!(r.name && stack.includes(r.name))) fieldRows(ctx, r.s, depth + 1, out, r.name ? [...stack, r.name] : stack);
    });
  }
  return out;
}

function propRow(ctx, key, node, required, depth, out, stack, descOverride) {
  const r = resolve(ctx, node);
  const s = r.s;
  const d = descOverride || tr(ctx, s) || tr(ctx, s, 'title');
  out.push({ depth, name: `<code>${esc(key)}</code>`, type: esc(typeText(ctx, s)), req: required ? esc(ctx.L.fmt.yes) : '',
    values: valuesHtml(ctx, s, r.name), range: esc(rangeText(ctx, s)), desc: txt(ctx, d) });
  if (r.name && stack.includes(r.name)) return;
  fieldRows(ctx, s, depth + 1, out, r.name ? [...stack, r.name] : stack);
}

function table(cols, rows, label) {
  return `<div class="table-wrap scroll-x" role="region" aria-label="${esc(label)}"><table>` +
    `<thead><tr>${cols.map((c) => `<th scope="col">${esc(c)}</th>`).join('')}</tr></thead>` +
    `<tbody>${rows.map((r) => `<tr>${r.map((c, i) => (i === 0 && typeof c === 'object' ? `<td${c.cls ? ` class="${c.cls}"` : ''}>${c.html}</td>` : `<td>${c}</td>`)).join('')}</tr>`).join('')}</tbody>` +
    `</table></div>\n`;
}

function fieldTable(ctx, rows, label, first) {
  const C = ctx.L.cols;
  return table([first, C.type, C.required, C.values, C.range, C.desc], rows.map((r) => [
    { cls: `api-f api-d${Math.min(r.depth, 4)}${r.variant ? ' api-v' : ''}`, html: r.variant ? `<em>${r.name}</em>` : r.name },
    r.type ? `<code>${r.type}</code>` : '', r.req, r.values, r.range, r.desc,
  ]), label);
}

// ---------------------------------------------------------------- 标题与示例

function heading(ctx, level, id, inner, text) {
  return `<h${level} id="${esc(id)}" tabindex="-1">${inner}<a class="anchor" href="#${esc(id)}" aria-label="${esc(ANCHOR_LABEL[ctx.locale] + text)}">#</a></h${level}>\n`;
}

/** JSON 示例：短的一行，长的逐层展开（一个动作一行）。 */
function compactJson(v) {
  if (v === null || typeof v !== 'object') return JSON.stringify(v) ?? 'null';
  if (Array.isArray(v)) return `[${v.map(compactJson).join(', ')}]`;
  return `{${Object.entries(v).map(([k, x]) => `${JSON.stringify(k)}: ${compactJson(x)}`).join(', ')}}`;
}
function prettyJson(v, indent = '') {
  const one = compactJson(v);
  if (one.length + indent.length <= 76 || v === null || typeof v !== 'object') return one;
  const next = indent + '  ';
  if (Array.isArray(v)) return `[\n${v.map((x) => next + prettyJson(x, next)).join(',\n')}\n${indent}]`;
  return `{\n${Object.entries(v).map(([k, x]) => `${next}${JSON.stringify(k)}: ${prettyJson(x, next)}`).join(',\n')}\n${indent}}`;
}

function examplesHtml(ctx, anchor, media, ct) {
  const exs = Object.entries(media.examples || {});
  if (!exs.length && media.example === undefined) return '';
  const L = ctx.L;
  let html = heading(ctx, 3, `${anchor}-examples`, esc(L.h.examples), L.h.examples);
  const one = (key, ex) => {
    const sum = tr(ctx, ex, 'summary');
    const id = `${anchor}-ex-${key.toLowerCase().replace(/[^a-z0-9]+/g, '-')}`;
    let h = heading(ctx, 4, id, sum ? txt(ctx, sum) : `<code>${esc(key)}</code>`, plain(sum) || key);
    const d = tr(ctx, ex);
    if (d) h += `<p>${txt(ctx, d)}</p>\n`;
    const v = ex.value;
    const binary = /octet-stream/.test(ct);
    if (typeof v === 'string') h += codeBlock(v, binary ? '' : 'text', binary ? 'HEX' : ct, { locale: ctx.locale, seq: ctx.seq });
    else h += codeBlock(prettyJson(v), 'json', undefined, { locale: ctx.locale, seq: ctx.seq });
    if (Array.isArray(ex['x-records']) && ex['x-records'].length) {
      const cols = ['dt', 'op', 'a', 'b', 'c'];
      h += table(cols, ex['x-records'].map((r) => cols.map((c) => (r[c] === undefined ? '' : `<code>${esc(lit(r[c]))}</code>`))), `${plain(sum) || key}${ctx.locale === 'en' ? ': ' : '：'}${L.h.records}`);
    }
    return h;
  };
  for (const [k, ex] of exs) html += one(k, ex);
  if (!exs.length) html += one('example', { value: media.example });
  return html;
}

const exampleSummary = (ctx, op, key) => {
  for (const media of Object.values(op.requestBody?.content || {})) {
    const ex = media.examples?.[key];
    if (ex) return plain(tr(ctx, ex, 'summary')) || key;
  }
  return null;
};

// ---------------------------------------------------------------- 一个接口

function tagsHtml(ctx, op) {
  const T = ctx.L.tags;
  const open = Array.isArray(op.security) ? op.security.length === 0 : (ctx.spec.security || []).length === 0;
  const chips = [`<span class="chip">${esc(open ? T.open : T.auth)}</span>`];
  if (op['x-only'] === 'kernel') chips.push(`<span class="chip">${esc(T.kernel)}</span>`);
  if (op['x-only'] === 'prov') chips.push(`<span class="chip">${esc(T.prov)}</span>`);
  if (op['x-risk'] && T[op['x-risk']]) chips.push(`<span class="chip amber">${esc(T[op['x-risk']])}</span>`);
  return chips.join(' ');
}

function operationHtml(ctx, o) {
  const { method, path: p, op, anchor } = o;
  const L = ctx.L;
  ctx.self = anchor;
  const label = `${method.toUpperCase()} ${p}`;
  let html = `<section class="api-op" aria-labelledby="${anchor}">\n`;
  html += heading(ctx, 2, anchor, `<span class="api-m">${method.toUpperCase()}</span> <code>${esc(p)}</code>`, label);
  const sum = tr(ctx, op, 'summary');
  if (sum) html += `<p class="api-sum">${txt(ctx, sum)}</p>\n`;
  html += `<p class="api-tags">${tagsHtml(ctx, op)}</p>\n`;
  const desc = tr(ctx, op);
  if (desc) html += block(ctx, desc);

  // 参数
  const params = (op.parameters || []).map((x) => resolve(ctx, x).s);
  if (params.length) {
    html += heading(ctx, 3, `${anchor}-params`, esc(L.h.params), L.h.params);
    const rows = [];
    for (const prm of params) propRow(ctx, prm.name, prm.schema || {}, !!prm.required, 0, rows, [], tr(ctx, prm));
    html += fieldTable(ctx, rows, `${label}${ctx.locale === 'en' ? ': ' : '：'}${L.h.params}`, L.cols.param);
  }

  // 请求体与示例
  const rb = op.requestBody;
  let examples = '';
  if (rb && rb.content) {
    html += heading(ctx, 3, `${anchor}-body`, esc(L.h.body), L.h.body);
    for (const [ct, media] of Object.entries(rb.content)) {
      html += `<p class="api-ct"><code>${esc(ct)}</code>${rb.required === false ? ` · ${esc(L.fmt.optional)}` : ''}</p>\n`;
      const bd = tr(ctx, rb);
      if (bd) html += `<p>${txt(ctx, bd)}</p>\n`;
      if (media.schema) html += schemaBlock(ctx, media.schema, `${label}${ctx.locale === 'en' ? ': ' : '：'}${L.h.body}`, `${anchor}-ops`);
      examples += examplesHtml(ctx, anchor, media, ct);
    }
  }
  html += examples;

  // 回复
  const ok = op.responses?.['200'] || op.responses?.['201'] || op.responses?.['204'];
  if (ok || op['x-resp']) {
    html += heading(ctx, 3, `${anchor}-reply`, esc(L.h.reply), L.h.reply);
    let res = ok || {};
    if (typeof res.$ref === 'string') res = ctx.spec.components?.responses?.[res.$ref.split('/').pop()] || {};
    const d = tr(ctx, res);
    if (d) html += `<p>${txt(ctx, d)}</p>\n`;
    if (op['x-resp'] && L.resp[op['x-resp']]) html += `<p>${esc(L.resp[op['x-resp']])}</p>\n`;
    for (const [ct, media] of Object.entries(res.content || {})) {
      if (!/json/.test(ct)) { html += `<p class="api-ct"><code>${esc(ct)}</code></p>\n`; continue; }
      if (media.schema) html += schemaBlock(ctx, media.schema, `${label}${ctx.locale === 'en' ? ': ' : '：'}${L.h.reply}`, `${anchor}-reply-ops`, d && plain(d));
      for (const [k, ex] of Object.entries(media.examples || {})) {
        const sm = tr(ctx, ex, 'summary');
        if (sm) html += `<p><strong>${txt(ctx, sm)}</strong></p>\n`;
        html += codeBlock(prettyJson(ex.value), 'json', undefined, { locale: ctx.locale, seq: ctx.seq });
      }
      if (media.example !== undefined) html += codeBlock(prettyJson(media.example), 'json', undefined, { locale: ctx.locale, seq: ctx.seq });
    }
  }

  // 错误码
  const errs = Object.entries(op['x-errors'] || {});
  html += heading(ctx, 3, `${anchor}-errors`, esc(L.h.errors), L.h.errors);
  if (errs.length) {
    html += table([L.cols.status, L.cols.code, L.cols.desc], errs.map(([code, e]) => {
      let d = txt(ctx, tr(ctx, e));
      if (e.example) {
        const name = exampleSummary(ctx, op, e.example);
        if (name) {
          const id = `${anchor}-ex-${e.example.toLowerCase().replace(/[^a-z0-9]+/g, '-')}`;
          d += `${d ? (ctx.locale === 'en' ? '. ' : '。') : ''}<a href="#${id}">${esc(fmt(L.exampleFix, { name }))}</a>`;
        }
      }
      return [e.status != null ? `<code>${esc(e.status)}</code>` : '', `<code>${esc(code)}</code>`, d];
    }), `${label}${ctx.locale === 'en' ? ': ' : '：'}${L.h.errors}`);
  }
  html += `<p class="api-common">${fmt(esc(L.seeCommon), { link: `<a href="${esc(ctx.indexUrl)}#common-errors">${esc(L.sections.commonErrors)}</a>` })}</p>\n`;
  html += '</section>\n';
  ctx.self = null;
  return html;
}

/** 请求体或回复的结构：说明、字段表；二进制时间线另有操作码表。 */
function schemaBlock(ctx, node, label, opsId, skipDesc) {
  const r = resolve(ctx, node);
  const s = r.s;
  let html = '';
  const d = tr(ctx, s) || tr(ctx, s, 'title');
  if (d && plain(d) !== skipDesc) html += `<p>${txt(ctx, d)}</p>\n`;
  const rows = fieldRows(ctx, s, 0, [], r.name ? [r.name] : []);
  if (rows.length) html += fieldTable(ctx, rows, label, ctx.L.cols.field);
  else if (!isObj(s)) {
    const t = typeText(ctx, s), v = valuesHtml(ctx, s, r.name), rg = rangeText(ctx, s);
    const bits = [t && `<code>${esc(t)}</code>`, v, esc(rg)].filter(Boolean);
    if (bits.length && t !== 'binary') html += `<p>${bits.join(esc(ctx.L.fmt.sep))}</p>\n`;
  }
  if (s['x-ops'] && typeof s['x-ops'] === 'object') {
    html += `<h4 id="${esc(opsId)}">${esc(ctx.L.h.ops)}</h4>\n`;
    html += table([ctx.L.cols.op, ctx.L.cols.opCode, ctx.L.cols.desc], Object.entries(s['x-ops']).map(([k, o]) =>
      [`<code>${esc(k)}</code>`, o.code != null ? `<code>${esc(o.code)}</code>` : '', txt(ctx, tr(ctx, o))]), `${label}${ctx.locale === 'en' ? ': ' : '：'}${ctx.L.h.ops}`);
  }
  return html;
}

/** 页尾的名字表（键名、修饰名、鼠标键、多媒体名……）：页里用到哪些列哪些。 */
function nameTablesHtml(ctx, toc) {
  if (!ctx.tables.size) return '';
  const L = ctx.L;
  let html = heading(ctx, 2, 'names', esc(L.sections.names), L.sections.names);
  toc.push({ depth: 2, id: 'names', text: L.sections.names });
  for (const [name, s] of ctx.tables) {
    const id = schemaAnchor(name);
    const label = tableLabel(ctx, s);
    html += heading(ctx, 3, id, `${label ? `${esc(label)} ` : ''}<code>${esc(name)}</code>`, label || name);
    toc.push({ depth: 3, id, text: label || name });
    const d = tr(ctx, s);
    if (d) html += `<p>${txt(ctx, d)}</p>\n`;
    const codes = s['x-codes'], bits = s['x-bits'];
    const extra = codes ? L.cols.usage : bits ? L.cols.bit : null;
    const hex = (n) => `0x${Number(n).toString(16).toUpperCase().padStart(2, '0')}`;
    if (s.enum.length > 24) {
      // 长表（87 键）排成多列网格，窄屏自动变少列
      html += `<ul class="api-names" aria-label="${esc(label || name)}">${s.enum.map((v) => {
        const n = extra ? (codes || bits)[v] : null;
        return `<li>${codeLit(v)}${n == null ? '' : `<span title="${esc(extra)} ${n}">${hex(n)}</span>`}</li>`;
      }).join('')}</ul>
`;
      if (extra) html += `<p class="api-common">${esc(fmt(L.namesHex, { what: ctx.locale === 'en' ? extra.toLowerCase() : extra }))}</p>
`;
      continue;
    }
    html += table(extra ? [L.cols.name, extra] : [L.cols.name], s.enum.map((v) => {
      const row = [codeLit(v)];
      if (extra) { const n = (codes || bits)[v]; row.push(n == null ? '' : `<code>${hex(n)}</code> (${n})`); }
      return row;
    }), `${label || name}`);
  }
  return html;
}

// ---------------------------------------------------------------- 页面

function makeCtx(spec, locale, L, opts) {
  const index = new Map();
  for (const g of groups(spec)) for (const o of g.ops) index.set(`${o.method} ${o.path}`, { id: g.id, anchor: o.anchor });
  return { spec, locale, L, index, missing: 0, notes: [], seq: { n: 0 }, tables: new Map(), self: null, page: null, ...opts };
}

/**
 * 生成接口参考的全部页面。
 * L 是 src/i18n/<语言>/api.ts 的文字表；pageUrl(id) 给出某组那一页的地址，indexUrl 是总览页地址，httpApiUrl 是「HTTP 接口」文档。
 * 返回 [{ id: null | 组的 x-id, title, summary, html, toc, missing, notes }]，第一项是总览页。
 */
export function apiPages(spec, locale, L, { pageUrl, indexUrl, httpApiUrl }) {
  const gs = groups(spec);
  const pages = [];
  const opts = { pageUrl, indexUrl };
  // 指南的组（定义顶层的 x-guides：手柄、宏——没有自己的端点；来源 host/stick/apiguides.py）排在 group.after 那一组后面，
  // 各有一页：先是指南（按步骤写清每一步发什么），再把 ops 里的接口照原样列一遍。和设备网页「接口」页的分法相同
  const guides = spec['x-guides'] || [];
  const opOf = new Map();
  for (const g of gs) for (const o of g.ops) opOf.set(`${o.method.toUpperCase()} ${o.path}`, o);
  const guideOps = (gd) => (gd.ops || []).map((r) => opOf.get(`${r.method} ${r.path}`)).filter(Boolean);
  const order = [];
  for (const g of gs) {
    order.push({ g });
    for (const gd of guides) if (gd.group.after === g.id) order.push({ gd });
  }
  for (const gd of guides) if (!gs.some((g) => g.id === gd.group.after)) order.push({ gd });

  // 总览页
  {
    const ctx = makeCtx(spec, locale, L, { ...opts, page: '' });
    const toc = [];
    let html = `<p>${fmt(esc(L.intro), { link: `<a href="${esc(httpApiUrl)}">${esc(L.httpApi)}</a>` })}</p>\n`;
    html += `<div class="callout callout-tip" role="note"><svg viewBox="0 0 20 20" width="20" height="20" aria-hidden="true"><path d="M10 3v9.5M6 8.8l4 4 4-4M4 16.5h12" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/></svg>` +
      `<div class="callout-body"><p><a href="/openapi.json" download="openapi.json"><strong>${esc(L.download)}</strong></a></p><p>${inline(ctx, L.downloadNote)}</p></div></div>\n`;
    const h2 = (id, text) => { toc.push({ depth: 2, id, text }); return heading(ctx, 2, id, esc(text), text); };

    html += h2('groups', L.sections.groups);
    for (const { g, gd } of order) {
      if (gd) {   // 指南的组：第一行是指南，后面是这组列的接口（链到这一组自己的页）
        const name = tr(ctx, gd.group, 'name');
        html += heading(ctx, 3, `group-${gd.id}`, `<a href="${esc(pageUrl(gd.id))}">${txt(ctx, name)}</a>`, name.s);
        html += `<p>${txt(ctx, tr(ctx, gd, 'summary'))}</p>\n`;
        html += table([L.cols.endpoint, L.cols.desc, L.cols.marks], [
          [`<a href="${esc(pageUrl(gd.id))}#guide">${esc(L.sections.guides)}</a>`, txt(ctx, tr(ctx, gd, 'title')), ''],
          ...guideOps(gd).map((o) => [
            `<a href="${esc(pageUrl(gd.id))}#${o.anchor}"><code>${o.method.toUpperCase()} ${esc(o.path)}</code></a>`,
            txt(ctx, tr(ctx, o.op, 'summary')),
            `<span class="api-tags">${tagsHtml(ctx, o.op)}</span>`,
          ]),
        ], name.s);
        continue;
      }
      const name = tr(ctx, g.tag, 'name') || { s: g.tag.name };
      html += heading(ctx, 3, `group-${g.id}`, `<a href="${esc(pageUrl(g.id))}">${txt(ctx, name)}</a>`, name.s);
      const d = tr(ctx, g.tag);
      if (d) html += `<p>${txt(ctx, d)}</p>\n`;
      if (g.ops.length) {
        html += table([L.cols.endpoint, L.cols.desc, L.cols.marks], g.ops.map((o) => [
          `<a href="${esc(pageUrl(g.id))}#${o.anchor}"><code>${o.method.toUpperCase()} ${esc(o.path)}</code></a>`,
          txt(ctx, tr(ctx, o.op, 'summary')),
          `<span class="api-tags">${tagsHtml(ctx, o.op)}</span>`,
        ]), name.s);
      }
    }

    html += h2('overview', L.sections.overview);
    html += block(ctx, tr(ctx, spec.info));

    const server = (spec.servers || [])[0];
    if (server) {
      html += h2('server', L.sections.server);
      html += `<p><code>${esc(server.url)}</code>${server.description ? ` · ${txt(ctx, tr(ctx, server))}` : ''}</p>\n`;
      for (const [k, v] of Object.entries(server.variables || {})) {
        html += `<p>${fmt(esc(L.serverNote), { var: `<code>${esc(k)}</code>`, desc: txt(ctx, tr(ctx, v)), example: `<code>${esc(v.default ?? '')}</code>` })}</p>\n`;
      }
    }

    const schemes = Object.entries(spec.components?.securitySchemes || {});
    if (schemes.length) {
      html += h2('auth', L.sections.auth);
      for (const [k, sc] of schemes) {
        html += `<p><code>${esc(k)}</code> · <code>${esc(sc.in || '')}</code> <code>${esc(sc.name || '')}</code></p>\n`;
        html += block(ctx, tr(ctx, sc));
      }
      html += `<p>${fmt(esc(L.authNote), { link: `<a href="${esc(httpApiUrl)}">${esc(L.httpApi)}</a>` })}</p>\n`;
    }

    html += h2('common-errors', L.sections.commonErrors);
    html += `<p>${esc(L.commonErrorsNote)}</p>\n`;
    html += table([L.cols.status, L.cols.code, L.cols.desc], Object.entries(spec.components?.['x-errors'] || {}).map(([code, e]) =>
      [e.status != null ? `<code>${esc(e.status)}</code>` : '', `<code>${esc(code)}</code>`, txt(ctx, tr(ctx, e))]), L.sections.commonErrors);

    pages.push({ id: null, title: L.title, summary: L.summary, html, toc, missing: ctx.missing, notes: ctx.notes });
  }

  // 每组一页
  for (const { g, gd } of order) {
    if (gd) {
      const ctx = makeCtx(spec, locale, L, { ...opts, page: gd.id });
      const name = tr(ctx, gd.group, 'name');
      const title = tr(ctx, gd, 'title');
      const mine = guideOps(gd);
      const code = { locale: ctx.locale, seq: ctx.seq };
      const toc = [{ depth: 2, id: 'guide', text: plain(title) }];
      let html = `<p>${esc(L.guidesNote)}</p>\n`;
      html += heading(ctx, 2, 'guide', txt(ctx, title), plain(title));
      html += block(ctx, tr(ctx, gd));
      gd.steps.forEach((st, i) => {
        const r = st.request;
        const qs = r.query ? `?${Object.entries(r.query).map(([k, v]) => `${k}=${v}`).join('&')}` : '';
        const hit = opOf.get(`${r.method} ${r.path}`);
        const stTitle = tr(ctx, st, 'title');
        html += heading(ctx, 3, `guide-${i + 1}`, `${i + 1}. ${txt(ctx, stTitle)}`, plain(stTitle));
        const line = `<code>${esc(r.method)} ${esc(r.path + qs)}</code>`;
        const to = !hit ? null : mine.includes(hit) ? `#${hit.anchor}` : `${pageUrl(ctx.index.get(`${hit.method} ${hit.path}`).id)}#${hit.anchor}`;
        html += `<p>${to ? `<a href="${esc(to)}">${line}</a>` : line}</p>\n`;
        html += block(ctx, tr(ctx, st));
        if (r.body !== undefined) {
          if (r.media === 'binary') {
            html += codeBlock(r.body.split(' ').join('\n'), '', 'HEX', code);
            if (Array.isArray(r.records) && r.records.length) {
              const cols = ['dt', 'op', 'a', 'b', 'c'];
              html += table(cols, r.records.map((x) => cols.map((c) => `<code>${esc(lit(x[c]))}</code>`)), `${plain(stTitle)}${ctx.locale === 'en' ? ': ' : '：'}${L.h.records}`);
            }
          } else html += codeBlock(prettyJson(r.body), 'json', undefined, code);
        }
        if (st.reply !== undefined) html += `<p>${esc(L.h.reply)}</p>\n` + codeBlock(prettyJson(st.reply), 'json', undefined, code);
      });
      for (const o of mine) {
        toc.push({ depth: 2, id: o.anchor, text: `${o.method.toUpperCase()} ${o.path}` });
        html += operationHtml(ctx, o);
      }
      html += nameTablesHtml(ctx, toc);
      pages.push({ id: gd.id, title: name.s, summary: plain(tr(ctx, gd, 'summary')), html, toc, missing: ctx.missing, notes: ctx.notes });
      continue;
    }
    const ctx = makeCtx(spec, locale, L, { ...opts, page: g.id });
    const name = tr(ctx, g.tag, 'name') || { s: g.tag.name };
    const toc = [];
    let html = '';
    for (const o of g.ops) {
      toc.push({ depth: 2, id: o.anchor, text: `${o.method.toUpperCase()} ${o.path}` });
      html += operationHtml(ctx, o);
    }
    html += nameTablesHtml(ctx, toc);
    const d = tr(ctx, g.tag);
    pages.push({
      id: g.id, title: name.s, summary: d ? d.s : fmt(L.groupSummary, { group: name.s }),
      html, toc, missing: ctx.missing, notes: ctx.notes,
    });
  }
  return pages;
}
