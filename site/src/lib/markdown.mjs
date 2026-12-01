// 文档 Markdown → HTML：代码块（轻量着色 + 复制按钮）、提示框、截图、标题锚点与本页目录。
// 文档页（src/components/DocPage.astro）用它渲染内容集合里的原文；不走 Astro 自带的 Markdown 管线，
// 这样提示框、截图、表格包装与中英文的标签都在这一处。
import crypto from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import { Marked } from 'marked';

export const ORIGIN = 'https://keyling.dev';
const PUBLIC = path.resolve('public');

const LABELS = {
  zh: { anchor: '本节链接：', copy: '复制代码', copyLang: (l) => `复制 ${l} 代码`, table: '表格', tableN: (n) => `表格 ${n}`, full: '看原图' },
  en: { anchor: 'Link to this section: ', copy: 'Copy code', copyLang: (l) => `Copy ${l} code`, table: 'Table', tableN: (n) => `table ${n}`, full: 'View full size' },
};
// 提示框：引用块以加粗的标签开头（中文或英文都认）
const CALLOUTS = { 提示: 'tip', 注意: 'note', 警告: 'warn', Tip: 'tip', Note: 'note', Warning: 'warn' };
const LANG_LABEL = { powershell: 'PowerShell', ps1: 'PowerShell', bash: 'Bash', sh: 'Shell', shell: 'Shell',
  json: 'JSON', lua: 'Lua', python: 'Python', py: 'Python', js: 'JavaScript', javascript: 'JavaScript',
  http: 'HTTP', html: 'HTML', css: 'CSS', yaml: 'YAML', toml: 'TOML', c: 'C' };

export const esc = (s) => String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
export const unesc = (s) => s.replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&quot;/g, '"').replace(/&#39;/g, "'").replace(/&amp;/g, '&');
const stripTags = (s) => unesc(s.replace(/<[^>]*>/g, ''));

/** PNG 的像素尺寸（IHDR），给 <img> 写 width / height，图没到之前页面不跳。 */
export function pngSize(file) {
  try {
    const b = fs.readFileSync(file);
    return b.readUInt32BE(12) === 0x49484452 ? { w: b.readUInt32BE(16), h: b.readUInt32BE(20) } : null;
  } catch { return null; }
}
/** 设备屏幕图与设备网页图按语言取：英文页用 screens/en/、web/en/ 里的同名图（英文界面），没有的（应用的真机截屏）回落到中文那张。 */
export function screenSrc(href, locale = 'zh') {
  const m = /^\/assets\/img\/(screens|web)\//.exec(href);
  if (locale === 'zh' || !m) return assetSrc(href);
  const alt = href.replace(m[0], `${m[0]}${locale}/`);
  return assetSrc(fs.existsSync(path.join(PUBLIC, alt.slice(1))) ? alt : href);
}

/** 站内图片地址带上内容哈希（?v=…）：经 Cloudflare 后图片在浏览器里缓存 4 小时，换了图地址也跟着变，访客才看得到新图。 */
const verCache = new Map();
export function assetSrc(href) {
  if (!href.startsWith('/assets/') || href.includes('?')) return href;
  if (!verCache.has(href)) {
    let v = '';
    try { v = crypto.createHash('sha256').update(fs.readFileSync(path.join(PUBLIC, href.slice(1)))).digest('hex').slice(0, 10); } catch {}
    verCache.set(href, v);
  }
  const v = verCache.get(href);
  return v ? `${href}?v=${v}` : href;
}

export const publicPng = (href) => (href.startsWith('/assets/') ? pngSize(path.join(PUBLIC, href.split('?')[0].slice(1))) : null);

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

/** 代码块。seq 是同一页里的序号计数器 { n }，保证复制按钮指向的 id 在页内唯一。 */
export function codeBlock(code, lang, title, { locale = 'zh', seq = { n: 0 }, prefix = 'code' } = {}) {
  const L = LABELS[locale] || LABELS.zh;
  lang = (lang || '').trim().toLowerCase().split(/\s+/)[0];
  const id = `${prefix}-${++seq.n}`;
  const label = title || LANG_LABEL[lang] || '';
  const what = LANG_LABEL[lang] ? L.copyLang(LANG_LABEL[lang]) : L.copy;
  return `<div class="code"${lang ? ` data-lang="${esc(lang)}"` : ''}>` +
    `<div class="code-bar"><span class="code-lang">${esc(label)}</span>` +
    `<span class="copy"><button type="button" class="copy-btn" command="--copy" commandfor="${id}" aria-label="${what}">${ICON_COPY}${ICON_CHECK}</button>` +
    `<span class="tip" role="status"></span></span></div>` +
    `<pre class="scroll-x"><code id="${id}">${highlight(code.replace(/\n+$/, ''), lang)}</code></pre></div>\n`;
}

// ---------------------------------------------------------------- 截图

/** 文档里的截图。/assets/img/screens/ 是设备屏幕的 2 倍图，/assets/img/web/ 是设备网页按 1.5 倍出的图。 */
function shotFigure({ href, title, text }, notes, L) {
  const screen = href.startsWith('/assets/img/screens/');
  const web = href.startsWith('/assets/img/web/');
  const size = publicPng(href);
  if (!size) notes.push(`图片「${href}」读不到尺寸（不在 public/assets/ 下，或不是 PNG）`);
  if (!text) notes.push(`图片「${href}」没有替代文字`);
  const k = screen ? 2 : web ? 1.5 : 1;
  const dim = size ? ` width="${size.w / k}" height="${size.h / k}"` : '';
  const img = `<img src="${esc(href)}" alt="${esc(text)}"${dim} loading="lazy" decoding="async">`;
  const cap = title ? `<figcaption>${esc(title)}</figcaption>` : '';
  if (web) return `<figure class="shot web"><a href="${esc(href)}" title="${L.full}">${img}</a>${cap}</figure>`;
  return `<figure class="shot${screen ? ' screen' : ''}">${img}${cap}</figure>`;
}

// ---------------------------------------------------------------- 正文

/** 标题 → 锚点：中文原样保留，英文全小写、连字符分隔（撇号直接去掉，与 GitHub 的写法一致）。 */
export function slugger() {
  const used = new Map();
  return (text) => {
    let s = text.trim().toLowerCase().replace(/['’]/g, '').replace(/[^\p{L}\p{N}]+/gu, '-').replace(/^-+|-+$/g, '') || 'section';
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
export const calloutIcon = (kind) => CALLOUT_ICON[kind];

/** 渲染一篇文档正文。返回 html、目录（二三级标题）与发现的格式问题。 */
export function renderMarkdown(md, { file = '', locale = 'zh' } = {}) {
  const L = LABELS[locale] || LABELS.zh;
  const slug = slugger();
  const seq = { n: 0 };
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
        return `<h${depth} id="${esc(id)}" tabindex="-1">${inner}<a class="anchor" href="#${esc(id)}" aria-label="${esc(L.anchor + text)}">#</a></h${depth}>\n`;
      },
      code({ text, lang }) {
        return codeBlock(text, lang, undefined, { locale, seq });
      },
      // 一段里只有图（可以几张）：排成一行截图，图的 title 当图注
      paragraph({ tokens }) {
        const imgs = tokens.filter((t) => t.type === 'image');
        const others = tokens.filter((t) => t.type !== 'image' && t.type !== 'br' && !(t.type === 'text' && !t.text.trim()));
        if (!imgs.length || others.length) return `<p>${this.parser.parseInline(tokens)}</p>\n`;
        return `<div class="shots">${imgs.map((t) => shotFigure({ ...t, href: screenSrc(t.href, locale) }, notes, L)).join('')}</div>\n`;
      },
      blockquote({ tokens }) {
        const body = this.parser.parse(tokens);
        const m = /^<p><strong>([^<]+)<\/strong>[\s　:：]*/.exec(body);
        if (m && CALLOUTS[m[1]]) {
          const kind = CALLOUTS[m[1]];
          return `<div class="callout callout-${kind}" role="note">${CALLOUT_ICON[kind]}<div class="callout-body"><p><strong class="callout-label">${m[1]}</strong>${body.slice(m[0].length)}</div></div>\n`;
        }
        if (m) notes.push(`引用块以加粗的「${m[1]}」开头，但不是提示框的标签（${Object.keys(CALLOUTS).join(' / ')}），按普通引用处理`);
        return `<blockquote>\n${body}</blockquote>\n`;
      },
      link({ href, title, tokens }) {
        const inner = this.parser.parseInline(tokens);
        if (/^(?!\/|#|https?:|mailto:)/.test(href)) notes.push(`链接「${href}」不是绝对路径`);
        if (/^\/(?!firmware\/).*\.html(?:[?#]|$)/.test(href)) notes.push(`站内链接「${href}」带了 .html`);
        if (locale === 'en' && /^\/(?!en\/|en$|assets\/|firmware\/|openapi\.json$)/.test(href)) notes.push(`英文页里的站内链接「${href}」指向中文页，应写成 /en/...`);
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
    const sep = locale === 'en' ? ': ' : '：';
    const name = section ? section + (count > 1 ? sep + L.tableN(count) : sep + L.table) : (count > 1 ? L.tableN(count) : L.table);
    return `<div class="table-wrap scroll-x" role="region" aria-label="${esc(name)}"><table>`;
  });

  const first = md.split('\n').find((l) => l.trim());
  if (first && !/^##\s/.test(first)) notes.push(`正文第一行不是 ## 标题：${first.slice(0, 40)}`);
  return { html, toc, notes: notes.map((n) => `${file}：${n}`) };
}
