#!/usr/bin/env node
// 键灵 Keyling 官网构建：node site/build.mjs → site/dist/
//   --serve [端口]   构建后起本地预览（默认 8793），按线上 nginx 的 try_files 规则找文件，源文件改了自动重建
//   固件发布包默认取仓库的 out/release/firmware/，环境变量 KEYLING_FIRMWARE_DIR 可换一个目录
// 只用 Node 内置模块与 package.json 里的 marked。
import fs from 'node:fs';
import path from 'node:path';
import http from 'node:http';
import crypto from 'node:crypto';
import { fileURLToPath } from 'node:url';
import { Marked } from 'marked';

const SITE = path.dirname(fileURLToPath(import.meta.url));
const REPO = path.dirname(SITE);
const SRC = path.join(SITE, 'src');
const PUB = path.join(SITE, 'public');
const DIST = path.join(SITE, 'dist');
const FW_SRC = process.env.KEYLING_FIRMWARE_DIR || path.join(REPO, 'out', 'release', 'firmware');

const ORIGIN = 'https://keyling.dev';
const SITE_NAME = '键灵 Keyling';
const REPO_URL = 'https://github.com/kk8o/keyling';
const GROUPS = ['入门', '使用', '接入', '开发', '参考'];
const CALLOUTS = { 提示: 'tip', 注意: 'note', 警告: 'warn' };
const LANG_LABEL = { powershell: 'PowerShell', ps1: 'PowerShell', bash: 'Bash', sh: 'Shell', shell: 'Shell',
  json: 'JSON', lua: 'Lua', python: 'Python', py: 'Python', js: 'JavaScript', javascript: 'JavaScript',
  http: 'HTTP', html: 'HTML', css: 'CSS', yaml: 'YAML', toml: 'TOML', c: 'C' };

// ---------------------------------------------------------------- 小工具

const read = (f) => fs.readFileSync(f, 'utf8').replace(/^﻿/, '').replace(/\r\n/g, '\n');
const esc = (s) => String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
const unesc = (s) => s.replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&quot;/g, '"').replace(/&#39;/g, "'").replace(/&amp;/g, '&');
const stripTags = (s) => unesc(s.replace(/<[^>]*>/g, ''));
const posix = (p) => p.split(path.sep).join('/');

// PNG 的像素尺寸（IHDR），给 <img> 写 width / height，图没到之前页面不跳
function pngSize(file) {
  try {
    const b = fs.readFileSync(file);
    return b.readUInt32BE(12) === 0x49484452 ? { w: b.readUInt32BE(16), h: b.readUInt32BE(20) } : null;
  } catch { return null; }
}

// 文档里的截图。/assets/img/screens/ 下是设备屏幕的 2 倍图（最近邻放大），按一半尺寸显示，高分屏下像素仍然清楚
function shotFigure({ href, title, text }, notes) {
  const screen = href.startsWith('/assets/img/screens/');
  const web = href.startsWith('/assets/img/web/');   // 设备网页的截图：1440×900 的视口按 1.5 倍出的图（site/tools/web_shots.mjs）
  const size = href.startsWith('/assets/') ? pngSize(path.join(SRC, href.slice(1))) : null;
  if (!size) notes.push(`图片「${href}」读不到尺寸（不在 src/assets/ 下，或不是 PNG）`);
  if (!text) notes.push(`图片「${href}」没有替代文字`);
  const k = screen ? 2 : web ? 1.5 : 1;
  const dim = size ? ` width="${size.w / k}" height="${size.h / k}"` : '';
  const img = `<img src="${esc(href)}" alt="${esc(text)}"${dim} loading="lazy" decoding="async">`;
  const cap = title ? `<figcaption>${esc(title)}</figcaption>` : '';
  if (web) return `<figure class="shot web"><a href="${esc(href)}" title="看原图">${img}</a>${cap}</figure>`;
  return `<figure class="shot${screen ? ' screen' : ''}">${img}${cap}</figure>`;
}

function walk(dir, out = []) {
  for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
    const p = path.join(dir, e.name);
    if (e.isDirectory()) walk(p, out); else out.push(p);
  }
  return out;
}

function write(rel, text) {
  const f = path.join(DIST, rel);
  fs.mkdirSync(path.dirname(f), { recursive: true });
  fs.writeFileSync(f, text);
}

/** 文件开头的 `---` 元数据块：每行 `键: 值`。 */
function frontmatter(text, file) {
  const m = /^---\n([\s\S]*?)\n---\n?/.exec(text);
  if (!m) return { meta: {}, body: text, found: false };
  const meta = {};
  for (const line of m[1].split('\n')) {
    if (!line.trim()) continue;
    const kv = /^([A-Za-z_][\w-]*)\s*:\s*(.*)$/.exec(line);
    if (!kv) throw new Error(`${file}：元数据行看不懂：${line}`);
    meta[kv[1]] = kv[2].trim().replace(/^(["'])(.*)\1$/, '$2');
  }
  return { meta, body: text.slice(m[0].length), found: true };
}

/** `{{名字}}` 替换。strict 时遇到没给的名字报错。 */
function fill(tpl, vars, strict, where) {
  return tpl.replace(/\{\{([a-z_]+)\}\}/g, (all, k) => {
    if (k in vars) return vars[k];
    if (strict) throw new Error(`${where}：模板里的 {{${k}}} 没有值`);
    return all;
  });
}

// ---------------------------------------------------------------- 代码块

const KW = {
  lua: 'and|break|do|else|elseif|end|false|for|function|goto|if|in|local|nil|not|or|repeat|return|then|true|until|while',
  python: 'and|as|assert|async|await|break|class|continue|def|del|elif|else|except|False|finally|for|from|global|if|import|in|is|lambda|None|nonlocal|not|or|pass|raise|return|True|try|while|with|yield',
  js: 'async|await|break|case|catch|class|const|continue|default|delete|do|else|export|false|finally|for|function|if|import|in|let|new|null|of|return|switch|this|throw|true|try|typeof|undefined|var|while',
  shell: 'function|if|else|elseif|foreach|for|in|return|while|do|done|then|fi',
};
const STR = String.raw`"(?:[^"\\\n]|\\.)*"|'(?:[^'\\\n]|\\.)*'`;
const GRAMMAR = {
  json: new RegExp(String.raw`(?<k>"(?:[^"\\\n]|\\.)*"(?=\s*:))|(?<s>"(?:[^"\\\n]|\\.)*")|(?<n>\b(?:true|false|null)\b|-?\b\d+(?:\.\d+)?(?:[eE][+-]?\d+)?\b)`, 'g'),
  shell: new RegExp(String.raw`(?<c>(?<=^|\s)#.*$)|(?<s>${STR})|(?<v>\$[A-Za-z_]\w*)|(?<k>\b(?:${KW.shell})\b)`, 'gm'),
  python: new RegExp(String.raw`(?<c>#.*$)|(?<s>[fFrRbB]{0,2}(?:${STR}))|(?<k>\b(?:${KW.python})\b)|(?<n>\b\d+(?:\.\d+)?\b)`, 'gm'),
  lua: new RegExp(String.raw`(?<c>--.*$)|(?<s>${STR})|(?<k>\b(?:${KW.lua})\b)|(?<n>\b\d+(?:\.\d+)?\b)`, 'gm'),
  js: new RegExp(String.raw`(?<c>\/\/.*$)|(?<s>${STR})|(?<k>\b(?:${KW.js})\b)|(?<n>\b\d+(?:\.\d+)?\b)`, 'gm'),
};
const GRAMMAR_OF = { json: 'json', powershell: 'shell', ps1: 'shell', bash: 'shell', sh: 'shell', shell: 'shell',
  python: 'python', py: 'python', lua: 'lua', js: 'js', javascript: 'js' };

/** 轻量着色：只标注释、字符串、关键字、数字、变量。认不出的语言原样输出。 */
function highlight(code, lang) {
  const re = GRAMMAR[GRAMMAR_OF[lang]];
  if (!re) return esc(code);
  re.lastIndex = 0;
  let out = '', last = 0, m;
  while ((m = re.exec(code))) {
    if (!m[0]) { re.lastIndex++; continue; }
    const cls = Object.keys(m.groups).find((k) => m.groups[k] !== undefined);
    out += esc(code.slice(last, m.index)) + `<span class="t-${cls}">${esc(m[0])}</span>`;
    last = m.index + m[0].length;
  }
  return out + esc(code.slice(last));
}

const ICON_COPY = '<svg class="i-copy" viewBox="0 0 16 16" width="16" height="16" aria-hidden="true"><rect x="5.5" y="5.5" width="8" height="8" rx="1.8" fill="none" stroke="currentColor" stroke-width="1.4"/><path d="M10.5 3.2v-.1A1.6 1.6 0 0 0 8.9 1.5H3.1A1.6 1.6 0 0 0 1.5 3.1v5.8a1.6 1.6 0 0 0 1.6 1.6h.1" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round"/></svg>';
const ICON_CHECK = '<svg class="i-check" viewBox="0 0 16 16" width="16" height="16" aria-hidden="true"><path d="M3 8.5l3.2 3.2L13 4.8" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg>';

let codeSeq = 0;
function codeBlock(code, lang, title) {
  lang = (lang || '').trim().toLowerCase().split(/\s+/)[0];
  const id = `code-${++codeSeq}`;
  const label = title || LANG_LABEL[lang] || '';
  const what = LANG_LABEL[lang] ? `复制 ${LANG_LABEL[lang]} 代码` : '复制代码';
  return `<div class="code"${lang ? ` data-lang="${esc(lang)}"` : ''}>` +
    `<div class="code-bar"><span class="code-lang">${esc(label)}</span>` +
    `<span class="copy"><button type="button" class="copy-btn" command="--copy" commandfor="${id}" aria-label="${what}">${ICON_COPY}${ICON_CHECK}</button>` +
    `<span class="tip" role="status"></span></span></div>` +
    `<pre class="scroll-x"><code id="${id}">${highlight(code.replace(/\n+$/, ''), lang)}</code></pre></div>\n`;
}

// ---------------------------------------------------------------- Markdown

function slugger() {
  const used = new Map();
  return (text) => {
    let s = text.trim().toLowerCase().replace(/[^\p{L}\p{N}]+/gu, '-').replace(/^-+|-+$/g, '') || 'section';
    if (/^\d/.test(s)) s = 's-' + s;                 // 以数字开头的 id 在 CSS 选择器里不好写
    const n = (used.get(s) || 0) + 1;
    used.set(s, n);
    return n > 1 ? `${s}-${n}` : s;
  };
}

const CALLOUT_ICON = {
  tip: '<svg viewBox="0 0 20 20" width="20" height="20" aria-hidden="true"><circle cx="10" cy="10" r="7.5" fill="none" stroke="currentColor" stroke-width="1.6"/><path d="M10 9v5" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/><circle cx="10" cy="6.2" r="1.1" fill="currentColor"/></svg>',
  note: '<svg viewBox="0 0 20 20" width="20" height="20" aria-hidden="true"><path d="M10 2.6l8 14H2z" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round"/><path d="M10 8v4.2" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/><circle cx="10" cy="14.4" r="1" fill="currentColor"/></svg>',
  warn: '<svg viewBox="0 0 20 20" width="20" height="20" aria-hidden="true"><path d="M6.6 2.5h6.8l4.1 4.1v6.8l-4.1 4.1H6.6l-4.1-4.1V6.6z" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round"/><path d="M10 6v5" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/><circle cx="10" cy="13.8" r="1" fill="currentColor"/></svg>',
};

/** 渲染一篇文档正文。返回 html、目录（二三级标题）与发现的格式问题。 */
function renderMarkdown(md, file) {
  const slug = slugger();
  const toc = [];
  const notes = [];
  const md2 = new Marked({ gfm: true, breaks: false });
  md2.use({
    renderer: {
      heading({ tokens, depth }) {
        const inner = this.parser.parseInline(tokens);
        const text = stripTags(inner);
        if (depth === 1) notes.push(`正文里有一级标题「${text}」，正文应从 ## 开始`);
        if (depth > 3) notes.push(`标题「${text}」是 ${depth} 级，不进本页目录`);
        const id = slug(text);
        if (depth === 2 || depth === 3) toc.push({ depth, id, text });
        return `<h${depth} id="${esc(id)}" tabindex="-1">${inner}<a class="anchor" href="#${esc(id)}" aria-label="本节链接：${esc(text)}">#</a></h${depth}>\n`;
      },
      code({ text, lang }) {
        return codeBlock(text, lang);
      },
      // 一段里只有图（可以几张）：排成一行截图，图的 title 当图注
      paragraph({ tokens }) {
        const imgs = tokens.filter((t) => t.type === 'image');
        const others = tokens.filter((t) => t.type !== 'image' && t.type !== 'br' && !(t.type === 'text' && !t.text.trim()));
        if (!imgs.length || others.length) return `<p>${this.parser.parseInline(tokens)}</p>\n`;
        return `<div class="shots">${imgs.map((t) => shotFigure(t, notes)).join('')}</div>\n`;
      },
      blockquote({ tokens }) {
        const body = this.parser.parse(tokens);
        const m = /^<p><strong>([^<]+)<\/strong>[\s　:：]*/.exec(body);
        if (m && CALLOUTS[m[1]]) {
          const kind = CALLOUTS[m[1]];
          return `<div class="callout callout-${kind}" role="note">${CALLOUT_ICON[kind]}<div class="callout-body"><p><strong class="callout-label">${m[1]}</strong>${body.slice(m[0].length)}</div></div>\n`;
        }
        if (m) notes.push(`引用块以加粗的「${m[1]}」开头，但不是 提示 / 注意 / 警告，按普通引用处理`);
        return `<blockquote>\n${body}</blockquote>\n`;
      },
      link({ href, title, tokens }) {
        const inner = this.parser.parseInline(tokens);
        if (/^(?!\/|#|https?:|mailto:)/.test(href)) notes.push(`链接「${href}」不是绝对路径`);
        if (/^\/(?!vendor\/|firmware\/).*\.html(?:[?#]|$)/.test(href)) notes.push(`站内链接「${href}」带了 .html`);
        const ext = /^https?:/.test(href) && !href.startsWith(ORIGIN);
        return `<a href="${esc(href)}"${title ? ` title="${esc(title)}"` : ''}${ext ? ' rel="noopener"' : ''}>${inner}</a>`;
      },
    },
  });
  let html = md2.parse(md);

  // 「`/a`、`/b`」这种写法，顿号后面紧跟斜杠时浏览器不肯换行，补一个可断点
  html = html.replace(/([、，；：。）])<code>/g, '$1<wbr><code>');

  // 表格包一层可横向滚动的区域，名字取所在小节的标题
  let section = '', count = 0;
  html = html.replace(/<h[1-6] id="[^"]*" tabindex="-1">([\s\S]*?)<a class="anchor"|<table>|<\/table>/g, (all, h) => {
    if (all === '</table>') return '</table></div>';
    if (all !== '<table>') { section = stripTags(h); count = 0; return all; }
    count++;
    const name = (section || '表格') + (count > 1 ? `：表格 ${count}` : (section ? '：表格' : ''));
    return `<div class="table-wrap scroll-x" role="region" aria-label="${esc(name)}"><table>`;
  });

  const first = md.split('\n').find((l) => l.trim());
  if (first && !/^##\s/.test(first)) notes.push(`正文第一行不是 ## 标题：${first.slice(0, 40)}`);
  return { html, toc, notes: notes.map((n) => `${file}：${n}`) };
}

// ---------------------------------------------------------------- 文档区

function loadDocs(warnings) {
  const dir = path.join(SRC, 'docs');
  if (!fs.existsSync(dir)) return [];
  const docs = [];
  for (const name of fs.readdirSync(dir).filter((n) => n.endsWith('.md')).sort()) {
    const file = `src/docs/${name}`;
    const { meta, body, found } = frontmatter(read(path.join(dir, name)), file);
    const slug = name.slice(0, -3);
    if (!found) warnings.push(`${file}：没有元数据块`);
    for (const k of ['title', 'summary', 'group', 'order']) if (!meta[k]) warnings.push(`${file}：元数据缺 ${k}`);
    if (!/^[a-z0-9][a-z0-9-]*$/.test(slug)) warnings.push(`${file}：文件名应只含小写字母、数字与连字符`);
    if (meta.group && !GROUPS.includes(meta.group)) warnings.push(`${file}：group「${meta.group}」不在 ${GROUPS.join(' / ')} 里，排到最后`);
    const order = Number.parseInt(meta.order, 10);
    if (meta.order && !/^-?\d+$/.test(meta.order)) warnings.push(`${file}：order「${meta.order}」不是整数`);
    const r = renderMarkdown(body, file);
    warnings.push(...r.notes);
    docs.push({
      slug, file, title: meta.title || slug, summary: meta.summary || '', group: meta.group || GROUPS.at(-1),
      order: Number.isFinite(order) ? order : 1e9, html: r.html, toc: r.toc,
      url: slug === 'index' ? '/docs/' : `/docs/${slug}`, out: `docs/${slug}.html`,
    });
  }
  const gi = (d) => { const i = GROUPS.indexOf(d.group); return i < 0 ? GROUPS.length : i; };
  docs.sort((a, b) => (a.slug === 'index' ? -1 : b.slug === 'index' ? 1 : gi(a) - gi(b) || a.order - b.order || a.slug.localeCompare(b.slug)));
  const seen = new Map();
  for (const d of docs) {
    if (seen.has(d.order)) warnings.push(`${d.file}：order ${d.order} 与 ${seen.get(d.order)} 重复`);
    seen.set(d.order, d.file);
  }
  return docs;
}

function docsNav(docs, current) {
  const cur = (d) => (d === current ? ' aria-current="page"' : '');
  const index = docs.find((d) => d.slug === 'index');
  let html = '';
  if (index) html += `<ul class="docs-nav-top"><li><a href="/docs/"${cur(index)}>文档首页</a></li></ul>`;
  for (const g of GROUPS) {
    const items = docs.filter((d) => d.group === g && d.slug !== 'index');
    if (!items.length) continue;
    const gid = `docs-nav-g${GROUPS.indexOf(g)}`;
    html += `<p class="docs-nav-group" id="${gid}">${g}</p><ul aria-labelledby="${gid}">` +
      items.map((d) => `<li><a href="${d.url}"${cur(d)}>${esc(d.title)}</a></li>`).join('') + '</ul>';
  }
  return html;
}

function tocHtml(toc) {
  if (toc.length < 2) return '';
  let html = '', top = false, sub = false;
  for (const t of toc) {
    const a = `<a href="#${esc(t.id)}">${esc(t.text)}</a>`;
    if (t.depth === 2 || !top) {
      if (sub) { html += '</ol>'; sub = false; }
      if (top) html += '</li>';
      html += `<li>${a}`;
      top = true;
    } else {
      if (!sub) { html += '<ol>'; sub = true; }
      html += `<li>${a}</li>`;
    }
  }
  html += (sub ? '</ol>' : '') + '</li>';
  return `<nav class="toc" aria-labelledby="toc-title"><button type="button" class="toc-toggle" aria-expanded="false" aria-controls="toc-list">` +
    `<span id="toc-title">本页目录</span><svg viewBox="0 0 16 16" width="16" height="16" aria-hidden="true"><path d="M4 6l4 4 4-4" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/></svg></button>` +
    `<ol id="toc-list">${html}</ol></nav>`;
}

function docPage(doc, docs) {
  const i = docs.indexOf(doc);
  const prev = docs[i - 1], next = docs[i + 1];
  const isIndex = doc.slug === 'index';
  let extra = '';
  if (isIndex) {
    extra = '<h2 id="all-docs" tabindex="-1">全部文档<a class="anchor" href="#all-docs" aria-label="本节链接：全部文档">#</a></h2>';
    for (const g of GROUPS) {
      const items = docs.filter((d) => d.group === g && d.slug !== 'index');
      if (!items.length) continue;
      extra += `<h3 class="doc-group">${g}</h3><ul class="doc-list">` +
        items.map((d) => `<li><a href="${d.url}"><strong>${esc(d.title)}</strong><span>${esc(d.summary)}</span></a></li>`).join('') + '</ul>';
    }
  }
  const toc = isIndex ? [...doc.toc, { depth: 2, id: 'all-docs', text: '全部文档' }] : doc.toc;
  const pager = (d, rel, label) => (d
    ? `<a class="pager-${rel}" href="${d.url}" rel="${rel}"><span>${label}</span><strong>${esc(d.title)}</strong></a>` : '<span></span>');
  return `<div class="wrap docs">
<div class="docs-side">
<button type="button" class="docs-menu-btn" popovertarget="docs-nav" aria-controls="docs-nav"><svg viewBox="0 0 16 16" width="16" height="16" aria-hidden="true"><path d="M2.5 4h11M2.5 8h11M2.5 12h11" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/></svg><span>文档导航</span><span class="docs-menu-cur">${esc(isIndex ? '文档首页' : doc.title)}</span></button>
<nav id="docs-nav" class="docs-nav" popover="auto" aria-label="文档">${docsNav(docs, doc)}</nav>
</div>
<article class="doc">
<header class="doc-head">
<p class="crumb"><a href="/docs/">文档</a>${isIndex ? '' : `<span aria-hidden="true">/</span>${doc.group}`}</p>
<h1>${esc(isIndex ? '键灵 Keyling 文档' : doc.title)}</h1>
${doc.summary ? `<p class="lead">${esc(doc.summary)}</p>` : ''}
</header>
${tocHtml(toc)}
<div class="prose">
${doc.html}${extra}
</div>
<nav class="pager" aria-label="上一篇与下一篇">${pager(prev, 'prev', '上一篇')}${pager(next, 'next', '下一篇')}</nav>
<p class="doc-foot"><a href="${REPO_URL}/blob/main/site/${doc.file}" rel="noopener">在 GitHub 上查看本页源文件</a></p>
</article>
</div>`;
}

// ---------------------------------------------------------------- 样式令牌

/** site.css 里两段令牌（浅色、深色）合成一段 light-dark()，手动切换主题靠它。 */
function buildCss(css) {
  const block = (name) => {
    const m = new RegExp(String.raw`\/\* tokens:${name} \*\/\s*([\s\S]*?)\/\* \/tokens:${name} \*\/`).exec(css);
    if (!m) throw new Error(`site.css：找不到 /* tokens:${name} */ 段`);
    const map = new Map();
    for (const d of m[1].matchAll(/(--[\w-]+)\s*:\s*([^;]+);/g)) map.set(d[1], d[2].trim());
    return map;
  };
  const light = block('light'), dark = block('dark');
  for (const k of dark.keys()) if (!light.has(k)) throw new Error(`site.css：深色令牌 ${k} 没有对应的浅色值`);
  for (const k of light.keys()) if (!dark.has(k)) throw new Error(`site.css：浅色令牌 ${k} 没有对应的深色值`);
  const decls = [...light].map(([k, v]) => `    ${k}: light-dark(${v}, ${dark.get(k)});`).join('\n');
  const gen = `@supports (color: light-dark(#000, #fff)) {\n  :root {\n${decls}\n  }\n}`;
  if (!css.includes('/* tokens:generated */')) throw new Error('site.css：找不到 /* tokens:generated */ 占位');
  return css.replace('/* tokens:generated */', gen);
}

// ---------------------------------------------------------------- 页面

function loadRelease() {
  try {
    const j = JSON.parse(read(path.join(FW_SRC, 'latest', 'release.json')));
    if (typeof j.version !== 'string' || !/^[\w.+-]{1,32}$/.test(j.version)) return null;
    return j;
  } catch { return null; }
}

function renderPage(layout, p) {
  const url = ORIGIN + p.url;
  const nav = (html) => html.replace(/ data-nav="([a-z]+)"/g, (all, k) => (k === p.nav ? ' aria-current="page"' : ''));
  const fullTitle = p.url === '/' ? p.title : `${p.title} · ${SITE_NAME}`;
  return nav(fill(layout, {
    title: esc(fullTitle),
    description: esc(p.description),
    og_title: esc(p.title),
    og_type: p.ogType || 'website',
    seo: p.noindex
      ? '<meta name="robots" content="noindex">'
      : `<link rel="canonical" href="${url}">\n<meta property="og:url" content="${url}">`,
    head: p.head || '',
    body_class: p.bodyClass || '',
    content: p.content,
    ...p.vars,
  }, true, p.src));
}

// ---------------------------------------------------------------- 断链检查

function resolveSitePath(p) {
  // 与 nginx 的 try_files $uri $uri/ $uri.html 一致
  const f = path.join(DIST, decodeURIComponent(p));
  if (!f.startsWith(DIST)) return null;
  if (fs.existsSync(f) && fs.statSync(f).isFile()) return f;
  if (fs.existsSync(f) && fs.statSync(f).isDirectory() && fs.existsSync(path.join(f, 'index.html'))) return path.join(f, 'index.html');
  if (!p.endsWith('/') && fs.existsSync(f + '.html')) return f + '.html';
  return null;
}

const idCache = new Map();
function idsOf(file) {
  if (!idCache.has(file)) {
    const html = fs.readFileSync(file, 'utf8');
    idCache.set(file, new Set([...html.matchAll(/\sid="([^"]+)"/g)].map((m) => unesc(m[1]))));
  }
  return idCache.get(file);
}

const RESOURCE_ATTR = new Set(['script:src', 'link:href', 'img:src', 'source:src', 'video:src', 'audio:src', 'iframe:src',
  'embed:src', 'object:data', 'use:href', 'image:href', 'esp-web-install-button:manifest', 'video:poster']);

function checkLinks(hasFirmware) {
  idCache.clear();
  const errors = [], external = new Set();
  let checked = 0, skippedFw = 0;
  const pages = walk(DIST).filter((f) => f.endsWith('.html') && !/^(vendor|firmware)\//.test(posix(path.relative(DIST, f))));
  const sheets = walk(path.join(DIST, 'assets')).filter((f) => f.endsWith('.css'));

  const check = (from, pageUrl, ref, kind) => {
    const rel = posix(path.relative(DIST, from));
    ref = unesc(ref).trim();
    if (!ref || /^(mailto:|tel:|data:|javascript:|about:|blob:)/i.test(ref)) return;
    let u;
    try { u = new URL(ref, ORIGIN + pageUrl); } catch { errors.push(`${rel}：地址写错了 ${ref}`); return; }
    if (u.origin !== ORIGIN) {
      if (kind === 'resource') errors.push(`${rel}：第三方资源 ${ref}（整站不许有第三方请求）`);
      else external.add(u.href);
      return;
    }
    checked++;
    const p = u.pathname;
    if (p.startsWith('/firmware/') && !hasFirmware) { skippedFw++; return; }
    if (/\.html$/.test(p) && !/^\/(vendor|firmware)\//.test(p)) { errors.push(`${rel}：站内链接不要带 .html：${ref}`); return; }
    const target = resolveSitePath(p);
    if (!target) { errors.push(`${rel}：断链 ${ref}`); return; }
    if (u.hash.length > 1 && target.endsWith('.html')) {
      const id = decodeURIComponent(u.hash.slice(1));
      if (!idsOf(target).has(id)) errors.push(`${rel}：${ref} 里的锚点 #${id} 在目标页不存在`);
    }
  };

  for (const f of pages) {
    const rel = posix(path.relative(DIST, f));
    const pageUrl = '/' + rel.replace(/(^|\/)index\.html$/, '$1').replace(/\.html$/, '');
    const html = fs.readFileSync(f, 'utf8');
    const scripts = [];
    const body = html
      .replace(/<!--[\s\S]*?-->/g, '')
      .replace(/(<script\b[^>]*>)([\s\S]*?)<\/script>/gi, (all, open, js) => { scripts.push(js); return open + '</script>'; })
      .replace(/(<style\b[^>]*>)([\s\S]*?)<\/style>/gi, (all, open, css) => {
        for (const m of css.matchAll(/url\(\s*(['"]?)([^'")]+)\1\s*\)/g)) check(f, pageUrl, m[2], 'resource');
        return open + '</style>';
      });
    for (const tag of body.matchAll(/<([a-zA-Z][\w-]*)\b([^>]*)>/g)) {
      const name = tag[1].toLowerCase();
      for (const a of tag[2].matchAll(/\s([a-zA-Z-]+)\s*=\s*"([^"]*)"/g)) {
        const attr = a[1].toLowerCase();
        if (attr === 'href' || attr === 'src' || attr === 'manifest' || attr === 'poster' || attr === 'data' || attr === 'action') {
          const isA = name === 'a' || name === 'area';
          const rel2 = /\srel="([^"]*)"/.exec(tag[2]);
          const linkIsDoc = name === 'link' && rel2 && /\b(canonical|alternate|prev|next|author|license)\b/.test(rel2[1]);
          check(f, pageUrl, a[2], !isA && !linkIsDoc && RESOURCE_ATTR.has(`${name}:${attr}`) ? 'resource' : 'link');
        } else if (attr === 'content' && /property="og:(url|image)"|name="twitter:image"/.test(tag[2])) {
          check(f, pageUrl, a[2], 'link');
        }
      }
    }
    // 页内脚本里写死的站内路径（如 fetch('/firmware/latest/release.json')）
    for (const js of scripts) {
      for (const m of js.matchAll(/(['"`])(\/(?:firmware|assets|vendor|docs|install)[^'"`\s]*)\1/g)) check(f, pageUrl, m[2], 'link');
      for (const m of js.matchAll(/(['"`])(https?:\/\/[^'"`\s]+)\1/g)) {
        if (!m[2].startsWith(ORIGIN) && /\b(fetch|import|src|XMLHttpRequest|WebSocket|sendBeacon)\b/.test(js)) {
          errors.push(`${rel}：页内脚本里有外部地址 ${m[2]}，确认不是第三方请求后再放行`);
        }
      }
    }
  }
  for (const f of sheets) {
    const css = fs.readFileSync(f, 'utf8');
    const base = '/' + posix(path.relative(DIST, f));
    for (const m of css.matchAll(/url\(\s*(['"]?)([^'")]+)\1\s*\)/g)) check(f, base, m[2], 'resource');
    for (const m of css.matchAll(/@import\s+(?:url\()?\s*['"]([^'"]+)['"]/g)) check(f, base, m[1], 'resource');
  }
  for (const f of walk(path.join(DIST, 'assets')).filter((x) => x.endsWith('.js'))) {
    const js = fs.readFileSync(f, 'utf8');
    for (const m of js.matchAll(/(['"`])(https?:\/\/[^'"`\s]+)\1/g)) {
      errors.push(`${posix(path.relative(DIST, f))}：脚本里有外部地址 ${m[2]}`);
    }
  }
  return { errors, pages: pages.length, checked, external: external.size, skippedFw };
}

// ---------------------------------------------------------------- 构建

function build() {
  const t0 = Date.now();
  const warnings = [];
  codeSeq = 0;
  fs.rmSync(DIST, { recursive: true, force: true });
  fs.mkdirSync(DIST, { recursive: true });

  // 原样拷贝与资源
  if (fs.existsSync(PUB)) fs.cpSync(PUB, DIST, { recursive: true });
  fs.cpSync(path.join(SRC, 'assets'), path.join(DIST, 'assets'), { recursive: true });
  write('assets/site.css', buildCss(read(path.join(SRC, 'assets', 'site.css'))));
  const hasFirmware = fs.existsSync(path.join(FW_SRC, 'latest', 'release.json'));
  if (hasFirmware) fs.cpSync(FW_SRC, path.join(DIST, 'firmware'), { recursive: true });

  const release = loadRelease();
  // 版本写法与安装页一致：版本号后面跟发布通道原文（如 0.1.0 beta）
  const channel = release && typeof release.channel === 'string' && /^[a-z0-9-]{1,16}$/.test(release.channel) ? release.channel : '';
  const vars = {
    fw_version: release ? esc(release.version) : '',
    fw_label: release ? esc(`${release.version}${channel ? ' ' + channel : ''}`) : '',
    fw_chip: release ? `<span class="chip">固件 ${esc(release.version)}${channel ? ' ' + channel : ''}</span>` : '',
    fw_footer: release ? `<span>固件 ${esc(release.version)}${channel ? ' ' + channel : ''}${release.released ? ' · ' + esc(release.released) : ''}</span>` : '',
    repo: REPO_URL,
    year: String(new Date().getFullYear()),
  };

  const layout = read(path.join(SRC, 'layout.html'));
  const urls = [];
  const emit = (p) => {
    write(p.out, renderPage(layout, { vars, ...p }));
    if (!p.noindex) urls.push(p.url);
  };

  // 页面
  const pageDir = path.join(SRC, 'pages');
  for (const name of fs.readdirSync(pageDir).filter((n) => n.endsWith('.html')).sort()) {
    const src = `src/pages/${name}`;
    const { meta, body } = frontmatter(read(path.join(pageDir, name)), src);
    if (!meta.title || !meta.description) throw new Error(`${src}：元数据要有 title 与 description`);
    let head = '';
    let content = body.replace(/<!--head-->([\s\S]*?)<!--\/head-->\n?/g, (all, h) => { head += h.trim() + '\n'; return ''; });
    // <code-block lang="json" title="可选标题">转义过的代码</code-block> → 与文档同一套代码块
    content = content.replace(/<code-block(?:\s+lang="([^"]*)")?(?:\s+title="([^"]*)")?>\n?([\s\S]*?)<\/code-block>/g,
      (all, lang, title, code) => codeBlock(unesc(code), lang, title && unesc(title)));
    content = fill(content, vars, false, src);
    const base = name.slice(0, -5);
    emit({
      src, out: name, url: base === 'index' ? '/' : `/${base}`, title: meta.title, description: meta.description,
      nav: meta.nav || '', bodyClass: meta.class || `page-${base}`, noindex: base === '404', head, content,
    });
  }

  // 文档
  const docs = loadDocs(warnings);
  for (const d of docs) {
    emit({
      src: d.file, out: d.slug === 'index' ? 'docs/index.html' : d.out, url: d.url,
      title: d.slug === 'index' ? '文档' : d.title, description: d.summary, nav: 'docs', bodyClass: 'page-doc',
      ogType: 'article', content: docPage(d, docs),
    });
  }
  if (!docs.some((d) => d.slug === 'index')) warnings.push('src/docs/index.md 不在：/docs/ 没有首页');

  // 给 /assets/ 的引用加内容哈希，换了内容地址就变
  const hashes = new Map();
  const hashOf = (p) => {
    if (!hashes.has(p)) {
      const f = path.join(DIST, p);
      hashes.set(p, fs.existsSync(f) ? crypto.createHash('sha256').update(fs.readFileSync(f)).digest('hex').slice(0, 8) : null);
    }
    return hashes.get(p);
  };
  for (const f of walk(DIST).filter((x) => x.endsWith('.html') && !/^(vendor|firmware)\//.test(posix(path.relative(DIST, x))))) {
    const html = fs.readFileSync(f, 'utf8');
    const out = html.replace(/((?:href|src|content)=")((?:https:\/\/keyling\.dev)?\/assets\/[^"?#]+)(")/g, (all, a, p, z) => {
      const h = hashOf(p.replace(ORIGIN, ''));
      return h ? `${a}${p}?v=${h}${z}` : all;
    });
    if (out !== html) fs.writeFileSync(f, out);
  }

  // sitemap
  write('sitemap.xml', '<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n' +
    urls.map((u) => `  <url><loc>${ORIGIN}${u}</loc></url>`).join('\n') + '\n</urlset>\n');

  const r = checkLinks(hasFirmware);
  const ms = Date.now() - t0;
  console.log(`构建完成：${urls.length + 1} 个页面（其中文档 ${docs.length} 篇）→ ${posix(path.relative(REPO, DIST))}/，用时 ${ms} ms`);
  console.log(hasFirmware
    ? `固件发布包：已拷入 dist/firmware/（${release ? release.version : '版本读不出'}）`
    : '提示：out/release/firmware/ 不在，跳过固件发布包；在线安装页会没有固件可装（先 stick release）');
  console.log(`链接检查：${r.pages} 个页面，站内引用 ${r.checked} 处，外部链接 ${r.external} 个（不检查）` +
    (r.skippedFw ? `，/firmware/ 下 ${r.skippedFw} 处因没有发布包未检查` : ''));
  if (warnings.length) {
    console.log(`\n文档格式提醒（${warnings.length} 条，不影响构建）：`);
    for (const w of warnings) console.log('  - ' + w);
  }
  if (r.errors.length) {
    console.error(`\n链接检查没过（${r.errors.length} 处）：`);
    for (const e of [...new Set(r.errors)]) console.error('  × ' + e);
    return false;
  }
  return true;
}

// ---------------------------------------------------------------- 本地预览

const MIME = { '.html': 'text/html; charset=utf-8', '.css': 'text/css; charset=utf-8', '.js': 'application/javascript; charset=utf-8',
  '.mjs': 'application/javascript; charset=utf-8', '.json': 'application/json; charset=utf-8', '.svg': 'image/svg+xml; charset=utf-8',
  '.png': 'image/png', '.jpg': 'image/jpeg', '.webp': 'image/webp', '.ico': 'image/x-icon', '.txt': 'text/plain; charset=utf-8',
  '.xml': 'application/xml; charset=utf-8', '.bin': 'application/octet-stream', '.woff2': 'font/woff2' };

function serve(port) {
  const server = http.createServer((req, res) => {
    let p;
    try { p = new URL(req.url, 'http://x').pathname; } catch { p = '/'; }
    let file = null;
    try { file = resolveSitePath(p); } catch { file = null; }
    let status = 200;
    if (!file) { status = 404; file = path.join(DIST, '404.html'); }
    // /docs 这种不带斜杠的目录，nginx 会 301 到带斜杠的地址
    if (status === 200 && !p.endsWith('/') && file.endsWith(path.join(decodeURIComponent(p), 'index.html'))) {
      res.writeHead(301, { Location: p + '/' }); res.end(); return;
    }
    fs.readFile(file, (err, buf) => {
      if (err) { res.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' }); res.end('404'); return; }
      const long = /^\/vendor\/|^\/firmware\/(?!latest\/)/.test(p);
      res.writeHead(status, {
        'Content-Type': MIME[path.extname(file).toLowerCase()] || 'application/octet-stream',
        'Cache-Control': long ? 'public, max-age=31536000, immutable' : 'no-cache',
      });
      res.end(req.method === 'HEAD' ? undefined : buf);
      console.log(`${status} ${req.method} ${req.url}`);
    });
  });
  server.listen(port, '127.0.0.1', () => console.log(`\n本地预览：http://localhost:${port}/  （Ctrl+C 结束）`));

  let timer = null;
  const rebuild = () => {
    clearTimeout(timer);
    timer = setTimeout(() => {
      console.log('\n源文件有改动，重新构建');
      try { build(); } catch (e) { console.error('构建出错：' + e.message); }
    }, 200);
  };
  for (const dir of [SRC, PUB]) {
    try { fs.watch(dir, { recursive: true }, rebuild); } catch { /* 不支持递归监视的平台就不自动重建 */ }
  }
}

// ---------------------------------------------------------------- 入口

const args = process.argv.slice(2);
const si = args.indexOf('--serve');
let ok = false;
try {
  ok = build();
} catch (e) {
  console.error('构建出错：' + e.message);
}
if (si >= 0) {
  const port = Number.parseInt(args[si + 1], 10);
  serve(Number.isInteger(port) && port > 0 ? port : 8793);
} else if (!ok) {
  process.exitCode = 1;
}
