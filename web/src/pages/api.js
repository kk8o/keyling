// 接口页：接口文档加在线调试（类似 Swagger UI，自己写）。定义是设备上的 /openapi.json（web/spec/openapi.json 压成一行，
// 构建时进清单），运行时取，不打进 JS。左边分组与搜索，右边选中的接口：说明、参数、请求体结构树、回复、错误码，
// 示例一键填入，编辑时按结构实时校验（core/schema.js），在线发送（签名在浏览器里做，见 core/sha256.js），复制为 Python。
// 会按键 / 重启 / 离线 / 改删数据的接口要先勾「我知道」；二进制体的接口只给说明（用命令行 stick）。
// 定义只写了骨架的接口（没有结构、示例、错误码）缺哪块就不显示哪块。文字按当前语言取：中文在标准键，英文在 x-en。
import { useEffect, useMemo, useRef, useState } from 'preact/hooks';
import { html, Icon, copyText, kb, errText } from '../core/ui.js';
import { useStore, toast } from '../core/store.js';
import { L } from '../core/i18n.js';
import * as api from '../core/api.js';
import { deref, values, explain, msg, whereText } from '../core/schema.js';

const CSS = `.ap-h3{display:flex;align-items:center;gap:8px;margin:22px 0 8px;font-size:13px;font-weight:600;color:var(--t2)}
.ap-desc{white-space:pre-line;color:var(--t2);font-size:14px;line-height:1.65;margin:8px 0 0}
.ap-desc code,.ap-f code,.ap-v code{font-size:12.5px;background:var(--surf2);border-radius:5px;padding:0 4px}
.ap-f{position:relative;display:flex;flex-wrap:wrap;align-items:baseline;gap:4px 8px;padding:7px 0 7px 16px;border-top:1px solid rgba(255,255,255,.05);font-size:13px}
.ap-f>.n{color:var(--t1);background:none;padding:0;font-weight:600}
.ap-ty{font:12px ui-monospace,Consolas,monospace;color:var(--accent2)}
.ap-req{font-size:11px;color:var(--red)}
.ap-c{font-size:12px;color:var(--t3)}
.ap-d{flex-basis:100%;margin:0;color:var(--t2);line-height:1.55;white-space:pre-line}
.ap-vals{flex-basis:100%;display:flex;flex-wrap:wrap;gap:4px}
.ap-vals code{color:var(--t1)}
.ap-kids{margin-left:6px;padding-left:8px;border-left:1px dashed var(--line)}
.ap-t summary{list-style:none;cursor:pointer}.ap-t summary::-webkit-details-marker{display:none}
.ap-t summary>.ap-f::before{content:"▸";position:absolute;left:2px;top:7px;color:var(--t3);font-size:11px}
.ap-t[open]>summary>.ap-f::before{content:"▾"}
.ap-v{margin-top:8px;padding:10px 12px;border-radius:10px;font-size:13px;line-height:1.6;background:color-mix(in srgb,var(--red) 8%,var(--surf));border:1px solid color-mix(in srgb,var(--red) 28%,transparent)}
.ap-v.ok{background:color-mix(in srgb,var(--ok) 7%,var(--surf));border-color:color-mix(in srgb,var(--ok) 25%,transparent)}
.ap-v+.ap-v{margin-top:6px}.ap-v .w{color:var(--t3);font-size:12px}
.ap-v .fix{display:flex;flex-wrap:wrap;align-items:center;gap:6px;margin-top:4px;color:var(--t2)}
.tag.risk{color:var(--amber);border-color:color-mix(in srgb,var(--amber) 40%,transparent)}
.ap-more summary{cursor:pointer;color:var(--t2);font-size:13px;margin-top:10px}
.ap-bin{margin-top:8px;font:12.5px/1.6 ui-monospace,Consolas,monospace;color:var(--t2)}
@media (max-width:720px){.split>.side.ap-side{max-height:42vh;overflow:auto}}`;
if (!document.getElementById('ap-css')) {
  const st = document.createElement('style');
  st.id = 'ap-css'; st.textContent = CSS;
  document.head.appendChild(st);
}

// 定义只取一次（失败了下次再取）
let specP = null;
const loadSpec = () => specP || (specP = fetch('/openapi.json', { cache: 'no-cache' })
  .then(r => { if (!r.ok) throw new Error(`HTTP ${r.status}`); return r.json(); })
  .catch(e => { specP = null; throw e; }));

/** 按当前语言取 o[k]：中文标准键，英文 x-en 里同名键，缺了回落中文（只在渲染时调用） */
const T = (o, k = 'description') => (o && o[k] != null ? L(o[k], (o['x-en'] && o['x-en'][k]) || o[k]) : '');
/** 说明文字：`…` 显示成代码，换行保留 */
const Rich = ({ t, cls = 'ap-desc' }) => t ? html`<p class=${cls}>${t.split(/(\x60[^\x60]+\x60)/).map((x, i) => i % 2 ? html`<code>${x.slice(1, -1)}</code>` : x)}</p>` : null;

const RISK = {
  keys: [() => L('会按键', 'Sends input'), () => L('会往电脑前台窗口发按键或鼠标动作。先切到要操作的窗口；BOOT 可以急停。', 'Sends keys or mouse actions to the foreground window. Switch to the target window first; press BOOT for an emergency stop.')],
  reboot: [() => L('会重启', 'Restarts'), () => L('设备会重启，网页断开十几秒。', 'The device restarts; this page disconnects for 10–20 seconds.')],
  offline: [() => L('可能离线', 'May go offline'), () => L('设备可能离开当前网络，这个网页会连不上。', 'The device may leave the current network and this page will lose its connection.')],
  data: [() => L('改删数据', 'Changes data'), () => L('会改写或删除设备上的数据，不能撤销。', 'Overwrites or deletes data on the device. This can’t be undone.')],
};
const keyOf = it => `${it.m} ${it.p}`;
const pretty = v => JSON.stringify(v, null, 2);
const refName = s => s && s.$ref ? s.$ref.split('/').pop() : null;
/** 二进制示例的十六进制有几个字节（x-repeat 另乘） */
const hexBytes = e => String(e.value).replace(/\s/g, '').length / 2;

function rgb565ToCanvas(buf, canvas) {
  const W = 320, H = 172, d = new DataView(buf);
  if (buf.byteLength < W * H * 2) return false;
  canvas.width = W; canvas.height = H;
  const ctx = canvas.getContext('2d'), img = ctx.createImageData(W, H);
  for (let i = 0; i < W * H; i++) {
    const v = d.getUint16(i * 2, true);
    img.data[i * 4] = ((v >> 11) & 31) * 255 / 31;
    img.data[i * 4 + 1] = ((v >> 5) & 63) * 255 / 63;
    img.data[i * 4 + 2] = (v & 31) * 255 / 31;
    img.data[i * 4 + 3] = 255;
  }
  ctx.putImageData(img, 0, 0);
  return true;
}

// ---- 结构树 ----
function tyLabel(spec, raw) {
  const s = deref(spec, raw) || {};
  if (s.type === 'array' || s.items) {
    const it = s.items || {};
    return (refName(it) || tyLabel(spec, it)) + '[]';
  }
  if (s.type) return [].concat(s.type).join(' | ');
  if ('const' in s) return JSON.stringify(s.const);
  const v = values(spec, s);
  if (v) return [...new Set(v.list.map(x => (x === null ? 'null' : typeof x)))].join(' | ');
  if (s.oneOf || s.anyOf) return L('几种写法之一', 'one of');
  return s.properties ? 'object' : '';
}

function limits(s) {
  const r = [], rng = (a, b, u) => (a != null && b != null ? `${a}–${b}${u}` : a != null ? `≥ ${a}${u}` : b != null ? `≤ ${b}${u}` : null);
  r.push(rng(s.minimum, s.maximum, ''));
  r.push(rng(s.minLength, s.maxLength, L(' 字符', ' chars')));
  if (s['x-max-bytes'] != null) r.push(L(`≤ ${s['x-max-bytes']} 字节`, `≤ ${s['x-max-bytes']} bytes`));
  r.push(rng(s.minItems, s.maxItems, L(' 项', ' items')));
  if (s.pattern) r.push(s.pattern);
  if ('default' in s) r.push(L(`默认 ${JSON.stringify(s.default)}`, `default ${JSON.stringify(s.default)}`));
  return r.filter(Boolean);
}

function Values({ v }) {
  const chips = v.list.map(x => html`<code>${JSON.stringify(x)}</code>`);
  const ci = v.ci ? html`<span class="ap-c">${L('不分大小写', 'case-insensitive')}</span>` : null;
  return v.list.length <= 24 ? html`<div class="ap-vals">${chips}${ci}</div>`
    : html`<details class="ap-vals" style="display:block"><summary class="ap-c" style="cursor:pointer">${L(`${v.list.length} 个可选值`, `${v.list.length} allowed values`)}${v.ci ? L('，不分大小写', ', case-insensitive') : ''}</summary>
      <div class="ap-vals" style="margin-top:4px">${chips}</div></details>`;
}

/** 子节点：对象的字段、数组的每项（直接摊开项的子节点）、几种写法 */
function kidsOf(spec, s, seen) {
  if (!s || values(spec, s)) return [];
  if (s.type === 'array' || s.items) {
    const it = s.items || {};
    const r = refName(it);
    return r && seen.includes(r) ? [] : kidsOf(spec, deref(spec, it), r ? [...seen, r] : seen);
  }
  const out = [];
  for (const [k, ps] of Object.entries(s.properties || {})) out.push({ name: k, s: ps, req: (s.required || []).includes(k) });
  if (s.additionalProperties && typeof s.additionalProperties === 'object') out.push({ name: '*', s: s.additionalProperties });
  (s.oneOf || s.anyOf || s.allOf || []).forEach((b, i) => {
    const d = deref(spec, b) || {};
    out.push({ name: T(d, 'title') || refName(b) || L(`写法 ${i + 1}`, `Form ${i + 1}`), s: b, alt: true });
  });
  return out;
}

function Node({ spec, raw, name, req, alt, depth = 0, seen = [] }) {
  const s = deref(spec, raw) || {};
  const r = refName(raw), loop = r && seen.includes(r);
  const sn = r ? [...seen, r] : seen;
  const v = !('const' in s) && (values(spec, s) || ((s.type === 'array' || s.items) && values(spec, s.items)));
  const kids = loop ? [] : kidsOf(spec, s, sn);
  const desc = T(raw.description != null ? raw : s) || (alt ? '' : T(s, 'title'));
  const head = html`<div class="ap-f">${name != null && html`<code class=${alt ? '' : 'n'}>${name}</code>`}
    ${!alt && html`<span class="ap-ty">${tyLabel(spec, raw)}</span>`}${r && !alt && html`<span class="ap-c">${r}</span>`}
    ${req && html`<span class="ap-req">${L('必填', 'required')}</span>`}
    ${limits(s).map(x => html`<span class="ap-c">${x}</span>`)}
    ${desc && html`<div class="ap-d">${desc}</div>`}${v && html`<${Values} v=${v} />`}</div>`;
  if (!kids.length) return head;
  return html`<details class="ap-t" open=${depth < 2 && !alt}><summary>${head}</summary>
    <div class="ap-kids">${kids.map(k => html`<${Node} spec=${spec} raw=${k.s} name=${k.name} req=${k.req} alt=${k.alt} depth=${depth + 1} seen=${sn} />`)}</div></details>`;
}

/** 结构树的根：类型与说明一行，下面直接是字段 */
function Tree({ spec, schema }) {
  const s = deref(spec, schema);
  if (!s) return null;
  const r = refName(schema), kids = kidsOf(spec, s, r ? [r] : []), v = values(spec, s);
  const desc = [T(s, 'title'), T(s)].filter(Boolean).join(L('：', ': '));
  if (!kids.length && !desc && !v && !s.type) return null;
  return html`<div>${(desc || !kids.length) && html`<div class="ap-f" style="border-top:0;padding-left:0">
      <span class="ap-ty">${tyLabel(spec, schema)}</span>${r && html`<span class="ap-c">${r}</span>`}${limits(s).map(x => html`<span class="ap-c">${x}</span>`)}
      ${desc && html`<div class="ap-d">${desc}</div>`}${v && html`<${Values} v=${v} />`}</div>`}
    ${kids.map(k => html`<${Node} spec=${spec} raw=${k.s} name=${k.name} req=${k.req} alt=${k.alt} seen=${r ? [r] : []} />`)}</div>`;
}

/** 按结构造一个样子货（回复没写示例时用） */
function sample(spec, raw, d = 0) {
  const s = deref(spec, raw);
  if (!s || d > 6) return null;
  if ('const' in s) return s.const;
  if ('default' in s) return s.default;
  if (s.examples && s.examples.length) return s.examples[0];
  if (s.enum) return s.enum[0];
  const alt = s.oneOf || s.anyOf;
  if (alt) return sample(spec, alt[0], d + 1);
  const t = [].concat(s.type || (s.properties ? 'object' : s.items ? 'array' : 'string')).find(x => x !== 'null') || 'null';
  if (t === 'object') {
    const o = {};
    for (const [k, p] of Object.entries(s.properties || {})) o[k] = sample(spec, p, d + 1);
    return o;
  }
  if (t === 'array') return s.items ? [sample(spec, s.items, d + 1)] : [];
  return { string: 'string', integer: s.minimum ?? 0, number: s.minimum ?? 0, boolean: true, null: null }[t] ?? null;
}

// ---- 复制为 Python（主机工具 stick 的库负责签名；curl 做不了） ----
function pyLit(v, ind = '') {
  if (v === null || v === undefined) return 'None';
  if (v === true) return 'True';
  if (v === false) return 'False';
  if (typeof v !== 'object') return JSON.stringify(v);
  const arr = Array.isArray(v), ent = arr ? v.map(x => [null, x]) : Object.entries(v);
  const item = ([k, x], i2) => (k === null ? '' : JSON.stringify(k) + ': ') + pyLit(x, i2);
  const one = (arr ? '[' : '{') + ent.map(e => item(e, '')).join(', ') + (arr ? ']' : '}');
  if (one.length + ind.length < 88 || !ent.length) return one;
  const i2 = ind + '    ';
  return (arr ? '[\n' : '{\n') + ent.map(e => i2 + item(e, i2)).join(',\n') + ',\n' + ind + (arr ? ']' : '}');
}

async function pyCode({ it, uri, kind, json, text, hex, rep, auth }) {
  let wheel = 'sdk/<wheel>';
  try { const m = await (await fetch('/manifest.json', { cache: 'no-cache' })).json(); if (m.sdk) wheel = m.sdk; } catch {}
  const base = location.origin, o = it.o;
  const args = [JSON.stringify(it.m), JSON.stringify(uri)];
  if (kind === 'json' && json !== undefined) args.push('json_body=' + pyLit(json, ''));
  if (kind === 'text') args.push(`body=${JSON.stringify(text)}.encode("utf-8")`);
  if (kind === 'binary') args.push(hex ? `body=bytes.fromhex(${JSON.stringify(hex)})${rep > 1 ? ' * ' + rep : ''}` : 'body="file.bin"  # ' + L('换成要上传的文件', 'replace with the file to upload'));
  if (!auth) args.push('auth=False');
  const resp = o['x-resp'];
  const out = resp === 'text' ? 'print(r.body.decode("utf-8"))'
    : resp === 'binary' || resp === 'rgb565' ? `open(${JSON.stringify(resp === 'rgb565' ? 'snap.rgb565' : 'reply.bin')}, "wb").write(r.body)` : 'print(r.json())';
  return `# ${it.m} ${it.p}  ${T(o, 'summary')}
# ${L('用主机工具 stick 的库调用，签名由它做。运行：', 'Calls the device with the stick host library, which signs the request. Run:')}
#   uv run --with ${base}/${wheel} python ${L('这个文件.py', 'this_file.py')}
# ${L('密钥：这台电脑 stick pair --wifi 配对过就自动取；也可设环境变量 STICK_KEY（64 位十六进制）', 'Key: taken automatically once this computer ran stick pair --wifi; or set STICK_KEY (64 hex digits)')}
import os
from stick import ops

c = ops.make_connect(url=${JSON.stringify(base)}, key=os.environ.get("STICK_KEY"))()
r = c.request(${args.join(', ')})
${out}
`;
}

// ---- 选中的接口 ----
function Detail({ spec, it, paired, pair }) {
  const o = it.o;
  const params = useMemo(() => [...(spec.paths[it.p].parameters || []), ...(o.parameters || [])].map(p => deref(spec, p)).filter(Boolean), [it]);
  const rb = deref(spec, o.requestBody);
  const ct = rb && Object.keys(rb.content || {})[0];
  const media = ct ? rb.content[ct] : null;
  const kind = !ct ? null : ct.includes('json') ? 'json' : ct.startsWith('text/') ? 'text' : ct.includes('form') ? 'form' : 'binary';
  const exs = useMemo(() => {
    const e = Object.entries((media && media.examples) || {}).map(([name, x]) => ({ name, x: deref(spec, x) || {} }));
    if (media && media.example !== undefined) e.push({ name: 'example', x: { value: media.example } });
    return e.map(({ name, x }) => ({ name, x, value: x.value }));
  }, [it]);
  const firstBody = () => (exs[0] ? (typeof exs[0].value === 'string' && kind !== 'json' ? exs[0].value : pretty(exs[0].value))
    : kind === 'json' && media && media.schema ? pretty(sample(spec, media.schema)) : '');
  const [q, setQ] = useState({});
  const [body, setBody] = useState(firstBody);
  const [exName, setExName] = useState(exs[0] ? exs[0].name : '');
  const [ack, setAck] = useState(false);
  const [busy, setBusy] = useState(false);
  const [res, setRes] = useState(null);
  const canvas = useRef(), resRef = useRef();
  useEffect(() => { if (res && res.rgb && canvas.current) rgb565ToCanvas(res.rgb, canvas.current); }, [res]);

  const security = o.security || spec.security || [];
  const needKey = security.length > 0;
  const blocked = kind === 'binary' || kind === 'form';
  const missing = params.filter(p => p.required && !q[p.name]).map(p => p.name);
  const xerr = code => (o['x-errors'] || {})[code] || ((spec.components || {})['x-errors'] || {})[code];

  // 实时校验（只对 JSON 体）
  const chk = useMemo(() => {
    if (kind !== 'json') return null;
    const t = body.trim();
    if (!t && rb.required === false) return { empty: true, errs: [] };
    let v;
    try { v = t ? JSON.parse(t) : {}; } catch (e) { return { parse: e.message, errs: [] }; }
    return { v, errs: media.schema ? explain(spec, media.schema, v, exs) : [] };
  }, [body, it]);
  const invalid = !!chk && (!!chk.parse || chk.errs.length > 0);
  const ready = !blocked && (!needKey || paired) && (!o['x-risk'] || ack) && !missing.length && !busy;

  const fill = name => {
    const e = exs.find(x => x.name === name);
    if (!e) return;
    setExName(name);
    setBody(typeof e.value === 'string' && kind !== 'json' ? e.value : pretty(e.value));
    const nq = { ...q };
    for (const p of params) { const pv = p.example ?? (p.schema && p.schema.example); if (pv !== undefined && !nq[p.name]) nq[p.name] = String(pv); }
    setQ(nq);
  };
  const fixAt = (anchor, value) => {
    const root = JSON.parse(JSON.stringify(chk.v));
    if (!anchor.length) { setBody(pretty(value)); return; }
    anchor.slice(0, -1).reduce((x, k) => x[k], root)[anchor[anchor.length - 1]] = value;
    setBody(pretty(root));
  };
  const uri = () => {
    const qs = params.filter(p => q[p.name] !== undefined && q[p.name] !== '')
      .map(p => `${p.name}=${p.name === 'path' ? api.qpath(q[p.name]) : encodeURIComponent(q[p.name])}`).join('&');
    return it.p + (qs ? '?' + qs : '');
  };

  async function send() {
    const opts = { auth: needKey };
    if (kind === 'json') {
      if (chk.parse) opts.body = body;            // 「仍然发送」：原样发，测设备自己的报错
      else if (!chk.empty) opts.json = chk.v;
    } else if (kind === 'text') opts.body = body;
    setBusy(true);
    const t0 = performance.now();
    let r2;
    try {
      const r = await api.req(it.m, uri(), opts);
      const ms = Math.round(performance.now() - t0);
      const rt = o['x-resp'], ctype = r.headers.get('Content-Type') || '';
      if (rt === 'rgb565') r2 = { status: r.status, ms, rgb: await r.arrayBuffer() };
      else if (rt === 'binary' || (ctype.includes('octet-stream') && rt !== 'text')) {
        const b = await r.arrayBuffer();
        r2 = { status: r.status, ms, text: L(`二进制 ${kb(b.byteLength)}`, `Binary, ${kb(b.byteLength)}`) };
      } else {
        const t = await r.text();
        let pt = t;
        try { pt = pretty(JSON.parse(t)); } catch {}
        r2 = { status: r.status, ms, text: pt };
      }
    } catch (e) {
      r2 = { status: e.status || 0, ms: Math.round(performance.now() - t0), err: e, text: pretty({ ok: false, error: e.code, message: e.message }) };
    } finally { setBusy(false); }
    setRes(r2);
    setTimeout(() => resRef.current && resRef.current.scrollIntoView({ block: 'nearest', behavior: 'smooth' }), 30);
  }

  async function copyPy() {
    let hex, rep;
    if (kind === 'binary') { const e = exs.find(x => x.name === exName) || exs[0]; hex = e && typeof e.value === 'string' ? e.value : undefined; rep = e && e.x['x-repeat']; }
    const code = await pyCode({ it, uri: uri(), kind, json: chk && !chk.parse && !chk.empty ? chk.v : undefined, text: body, hex, rep, auth: needKey });
    toast(await copyText(code) ? L('已复制 Python 代码', 'Python code copied') : L('复制没成功', 'Copy failed'));
  }

  const risk = RISK[o['x-risk']];
  const bops = media && media.schema && (deref(spec, media.schema) || {})['x-ops'];   // 时间线这类二进制体的操作码表
  const ok200 = deref(spec, (o.responses || {})['200'] || (o.responses || {})['201']);
  const rct = ok200 && ok200.content && Object.keys(ok200.content)[0];
  const rmedia = rct ? ok200.content[rct] : null;
  const rex = rmedia && (rmedia.example !== undefined ? rmedia.example : rmedia.examples ? (deref(spec, Object.values(rmedia.examples)[0]) || {}).value : undefined);
  const rsample = rex === undefined && rct && rct.includes('json') && rmedia.schema ? sample(spec, rmedia.schema) : undefined;
  const own = Object.entries(o['x-errors'] || {}), common = Object.entries((spec.components || {})['x-errors'] || {});
  const cur = exs.find(x => x.name === exName);
  const ei = res && res.err && xerr(res.err.code);

  const ErrRow = ([code, e]) => html`<div class="ap-f"><code class="n">${code}</code><span class="ap-ty">${e.status || ''}</span>
    ${e.example && exs.some(x => x.name === e.example) && kind === 'json' && html`<button class="link" onClick=${() => fill(e.example)}>${L('填入正确示例', 'Fill in a correct example')}</button>`}
    <${Rich} t=${T(e)} cls="ap-d" /></div>`;

  return html`<div class="card">
    <div class="row" style="flex-wrap:wrap"><span class=${'verb ' + it.m}>${it.m}</span><code style="font-size:15px;word-break:break-all">${it.p}</code>
      <span class="grow"></span><span class="tag">${needKey ? L('要配对', 'Pairing required') : L('开放', 'Open')}</span>
      ${o['x-only'] === 'kernel' && html`<span class="tag">${L('只在内核', 'Kernel only')}</span>`}
      ${o['x-only'] === 'prov' && html`<span class="tag">${L('只在配网期间', 'Wi-Fi setup only')}</span>`}
      ${risk && html`<span class="tag risk">${risk[0]()}</span>`}</div>
    <p style="font-size:15px;margin:12px 0 0">${T(o, 'summary')}</p>
    <${Rich} t=${T(o)} />

    ${params.length > 0 && html`<div class="ap-h3">${L('参数', 'Parameters')}</div>
      ${params.map(p => html`<div class="ap-f" style="padding-left:0"><code class="n">${p.name}</code><span class="ap-ty">${p.schema ? tyLabel(spec, p.schema) : ''}</span>
        ${p.required && html`<span class="ap-req">${L('必填', 'required')}</span>`}${p.schema && limits(deref(spec, p.schema) || {}).map(x => html`<span class="ap-c">${x}</span>`)}
        <div class="ap-d">${T(p)}</div>
        <input style="margin-top:4px" value=${q[p.name] || ''} placeholder=${p.example != null ? String(p.example) : ''} onInput=${e => setQ({ ...q, [p.name]: e.target.value })} /></div>`)}`}

    ${rb && html`<div class="ap-h3">${L('请求体', 'Request body')}<span class="ap-c">${ct}${rb.required === false ? L(' · 可省', ' · optional') : ''}</span></div>
      ${media && media.schema && html`<${Tree} spec=${spec} schema=${media.schema} />`}
      ${blocked && html`<div class="note" style="margin-top:12px"><span>${kind === 'form' ? L('这是手机配网页用的接口，只在配网期间、连着设备热点时有效。', 'Used by the phone setup page. Works only during Wi-Fi setup, on the device hotspot.')
        : L('请求体是二进制，网页里不能直接调；用命令行 stick（如 stick deploy、stick hid-play、stick preview），或「复制为 Python」。', 'The request body is binary and can’t be sent from the web app. Use the stick command line (e.g. stick deploy, stick hid-play or stick preview), or Copy as Python.')}</span></div>`}
      ${kind === 'binary' && exs.map(e => html`<div class="ap-bin"><div class="dim" style="font-family:inherit">${T(e.x, 'summary')}${e.x.description ? ' — ' + T(e.x) : ''}</div>
        <div style="color:var(--t1);word-break:break-all">${e.value}${e.x['x-repeat'] > 1 && html`<span class="faint">${L(` × ${e.x['x-repeat']}（重复，共 ${hexBytes(e) * e.x['x-repeat']} 字节）`, ` × ${e.x['x-repeat']} (repeated, ${hexBytes(e) * e.x['x-repeat']} bytes)`)}</span>`}</div>
        ${(e.x['x-records'] || []).map(r => html`<div>${Object.entries(r).map(([k, v]) => `${k}=${v}`).join('  ')}</div>`)}</div>`)}
      ${kind === 'binary' && bops && html`<details class="ap-more"><summary>${L(`操作码（${Object.keys(bops).length}）`, `Opcodes (${Object.keys(bops).length})`)}</summary>
        ${Object.entries(bops).map(([n, d]) => html`<div class="ap-f" style="padding-left:0"><code class="n">${n}</code><span class="ap-ty">${d.code}</span><div class="ap-d">${T(d)}</div></div>`)}</details>`}`}

    ${ok200 && html`<div class="ap-h3">${L('回复', 'Reply')}${rct && html`<span class="ap-c">${rct}</span>`}</div>
      <${Rich} t=${T(ok200)} cls="ap-desc" />
      ${rmedia && rmedia.schema && html`<${Tree} spec=${spec} schema=${rmedia.schema} />`}
      ${(rex !== undefined || rsample !== undefined) && html`<div class="ap-c" style="margin-top:10px">${rex !== undefined ? L('示例', 'Example') : L('示例（按结构生成）', 'Example (generated from the schema)')}</div>
        <div class="code" style="margin-top:4px">${typeof rex === 'string' ? rex : pretty(rex !== undefined ? rex : rsample)}</div>`}`}

    ${(own.length > 0 || common.length > 0) && html`<div class="ap-h3">${L('错误码', 'Error codes')}</div>
      ${own.map(ErrRow)}
      ${common.length > 0 && html`<details class="ap-more"><summary>${L(`所有接口都可能遇到的（${common.length}）`, `Common to all endpoints (${common.length})`)}</summary>${common.map(ErrRow)}</details>`}`}

    <div class="ap-h3">${L('在线调试', 'Try it')}</div>
    ${exs.length > 0 && kind !== 'form' && html`<div class="row" style="flex-wrap:wrap"><select style="width:auto;max-width:100%;padding:6px 10px" value=${exName} onChange=${e => fill(e.target.value)}>
        ${exs.map(e => html`<option value=${e.name}>${T(e.x, 'summary') || e.name}</option>`)}</select>
      ${cur && cur.x.description && html`<span class="faint" style="font-size:12px">${T(cur.x)}</span>`}
      ${kind === 'binary' && html`<span class="faint" style="font-size:12px">${L('（复制为 Python 时用这个示例）', '(used by Copy as Python)')}</span>`}</div>`}
    ${(kind === 'json' || kind === 'text') && html`
      <div class="field"><label>${kind === 'json' ? L('请求体（JSON）', 'Request body (JSON)') : L('请求体（文本，原样写进文件）', 'Request body (text, written to the file as is)')}</label>
        <textarea class="json" spellcheck=${false} value=${body} onInput=${e => setBody(e.target.value)} /></div>
      ${chk && chk.parse && html`<div class="ap-v">${L('不是合法 JSON：', 'Not valid JSON: ')}${chk.parse}</div>`}
      ${chk && chk.errs.map(e => html`<div class="ap-v">${whereText(e) && html`<div class="w">${whereText(e)}</div>`}<div>${msg(e)}</div>
        ${e.fix && html`<div class="fix">${L('可以这样写：', 'Try: ')}<code>${JSON.stringify(e.fix.value)}</code>
          <button class="link" onClick=${() => fixAt(e.anchor, e.fix.value)}>${L('改成这样', 'Use this')}</button></div>`}</div>`)}
      ${chk && !invalid && body.trim() && media.schema && html`<div class="ap-v ok">${L('符合结构', 'Matches the schema')}</div>`}`}
    ${risk && !blocked && html`<label class="chk"><input type="checkbox" checked=${ack} onChange=${e => setAck(e.target.checked)} />${L('我知道：', 'I understand: ')}${risk[1]()}</label>`}
    <div class="row" style="margin-top:14px;flex-wrap:wrap">
      ${needKey && !paired && !blocked ? html`<button class="btn sm" onClick=${pair}><${Icon} n="key" />${L('先配对', 'Pair first')}</button>`
        : !blocked && html`<button class="btn sm" disabled=${!ready || invalid} onClick=${send}><${Icon} n="play" />${busy ? L('发送中…', 'Sending…') : L('发送', 'Send')}</button>`}
      ${invalid && ready && html`<button class="link" onClick=${send} title=${L('跳过校验，用来看设备自己的报错', 'Skip the check to see how the device reports it')}>${L('仍然发送', 'Send anyway')}</button>`}
      ${missing.length > 0 && html`<span class="faint" style="font-size:12px">${L(`缺 ${missing.join('、')}`, `Missing ${missing.join(', ')}`)}</span>`}
      <span class="grow"></span>
      ${kind !== 'form' && html`<button class="btn sm ghost" onClick=${copyPy}>${L('复制为 Python', 'Copy as Python')}</button>`}
    </div>
    ${res && html`<div ref=${resRef} style="margin-top:16px"><div class="row" style="font-size:13px">
        <span class=${res.err || res.status >= 400 ? 'err' : 'ok'}>${res.status ? `HTTP ${res.status}` : L('没连上', 'No connection')}${res.err ? ' · ' + res.err.code : ''}</span><span class="faint">${res.ms} ms</span>
        <span class="grow"></span>${res.text && html`<button class="link" onClick=${async () => toast(await copyText(res.text) ? L('已复制', 'Copied') : L('复制没成功', 'Copy failed'))}>${L('复制', 'Copy')}</button>`}</div>
      ${res.err && html`<div class="ap-v"><div>${ei ? T(ei) : errText(res.err)}</div>
        ${res.err.message && res.err.message !== res.err.code && html`<div class="w">${L('设备说：', 'Device says: ')}${res.err.message}</div>`}
        ${ei && ei.example && exs.some(x => x.name === ei.example) && html`<div class="fix"><button class="link" style="padding-left:0" onClick=${() => fill(ei.example)}>${L('填入正确示例', 'Fill in a correct example')}</button></div>`}</div>`}
      ${res.rgb ? html`<canvas ref=${canvas} style="margin-top:8px;width:100%;max-width:640px;image-rendering:pixelated;border-radius:10px" />`
        : html`<div class="code resp" style="margin-top:8px">${res.text}</div>`}</div>`}
  </div>`;
}

export default function Api({ pair }) {
  const s = useStore();
  const [spec, setSpec] = useState(null);
  const [err, setErr] = useState(null);
  const [f, setF] = useState('');
  const [sel, setSel] = useState(null);
  const detail = useRef();
  const load = () => { setErr(null); loadSpec().then(setSpec, setErr); };
  useEffect(load, []);
  // 分组照 tags 的顺序，组内照定义里的顺序；没归组的放最后
  const all = useMemo(() => {
    if (!spec) return [];
    const out = [];
    for (const [p, ms] of Object.entries(spec.paths || {})) for (const [m, o] of Object.entries(ms)) {
      if (!['get', 'post', 'put', 'delete', 'patch'].includes(m)) continue;
      const tag = (spec.tags || []).find(t => t.name === (o.tags || [])[0]) || { name: '' };
      out.push({ m: m.toUpperCase(), p, o, tag });
    }
    const order = t => { const i = (spec.tags || []).indexOf(t); return i < 0 ? 1e9 : i; };
    return out.map((x, i) => [x, i]).sort((a, b) => order(a[0].tag) - order(b[0].tag) || a[1] - b[1]).map(x => x[0]);
  }, [spec]);
  useEffect(() => {   // #/api/<方法 路径> 选中那个接口（链接、前进后退都跟着走）
    if (!all.length) return;
    const f = () => {
      const k = decodeURIComponent((location.hash.match(/^#\/api\/(.+)$/) || [])[1] || '');
      setSel(cur => all.find(it => keyOf(it) === k) || cur || all[0]);
    };
    f();
    addEventListener('hashchange', f);
    return () => removeEventListener('hashchange', f);
  }, [all]);

  const head = html`<div class="row" style="margin-bottom:16px;flex-wrap:wrap"><h1>${L('接口', 'API')}</h1><span class="dim" style="font-size:13px">${spec ? L(`${all.length} 个 · `, `${all.length} endpoints · `) : ''}
    <a href="/openapi.json" target="_blank">openapi.json</a> · ${L(html`签名规则见 <a href="/llms.txt" target="_blank">llms.txt</a>`, html`Signing rules in <a href="/llms.en.txt" target="_blank">llms.en.txt</a>`)}</span></div>`;
  if (err) return html`${head}<div class="card"><p class="err">${L('接口定义没取到：', 'Could not load the API definition: ')}${err.message}</p>
    <button class="btn sm ghost" onClick=${load}>${L('重试', 'Retry')}</button></div>`;
  if (!spec || !sel) return html`${head}<div class="empty">${L('正在读接口定义…', 'Loading the API definition…')}</div>`;

  const needle = f.trim().toLowerCase();
  const shown = all.filter(it => !needle || [it.m, it.p, it.o.summary, it.o['x-en'] && it.o['x-en'].summary, it.tag.name, it.tag['x-en'] && it.tag['x-en'].name]
    .join(' ').toLowerCase().includes(needle));
  const pick = it => {
    setSel(it);
    history.replaceState(null, '', '#/api/' + encodeURIComponent(keyOf(it)));
    if (innerWidth <= 720) setTimeout(() => detail.current && detail.current.scrollIntoView({ block: 'start' }), 0);
  };
  let lastG = null;
  return html`${head}
    <div class="split">
      <div class="card flat side ap-side" style="padding:10px">
        <input type="search" placeholder=${L('搜索路径或说明', 'Search paths or descriptions')} value=${f} onInput=${e => setF(e.target.value)} />
        ${shown.map(it => {
          const g = it.tag.name !== lastG ? html`<div class="grp">${T(it.tag, 'name') || L('其它', 'Other')}</div>` : null;
          lastG = it.tag.name;
          return html`${g}<button class=${'route' + (it === sel ? ' on' : '')} onClick=${() => pick(it)} title=${T(it.o, 'summary')}>
            <span class=${'verb ' + it.m}>${it.m}</span><code>${it.p}</code></button>`;
        })}
        ${!shown.length && html`<div class="empty">${L('没有匹配的接口', 'No matching endpoints')}</div>`}
      </div>
      <div ref=${detail} style="min-width:0;scroll-margin-top:72px"><${Detail} key=${keyOf(sel)} spec=${spec} it=${sel} paired=${s.paired} pair=${pair} /></div>
    </div>`;
}
