// 给 AI 与 Agent 的那一面：每篇文档的 Markdown（/docs/wifi.md）、/llms.txt 与 /llms-full.txt。
// 全部由构建生成，与网页同源：文档页的 Markdown 取原文，接口参考取生成的 HTML 转回 Markdown（htmlToMarkdown）。
// 站内地址一律写成绝对地址（粘进别处也能点），文档之间的链接指向对方的 .md，截图按语言取图。
// 「复制给 AI」复制的就是这里出的 Markdown，与「查看 Markdown」一字不差。
import { GROUPS } from '../content.config';
import { LOCALES, href, t, fmt, type Locale } from '../i18n';
import { docsFor, type Doc } from './docs';
import { ORIGIN, screenSrc, unesc } from './markdown.mjs';
import { loadRelease, versionLabel } from './release.mjs';

const REPO_URL = 'https://github.com/kk8o/keyling';

/** 与语言无关的文档路径 → Markdown 的路径：/docs/ → /docs/index.md，/docs/wifi → /docs/wifi.md。 */
export const mdPathOf = (p: string) => (p.endsWith('/') ? `${p}index.md` : `${p}.md`);
/** 某篇文档在本语言下的 Markdown 地址（站内路径）。 */
export const mdUrl = (d: Doc) => href(d.locale, mdPathOf(d.path));

/** 站内地址 → 给 Agent 的绝对地址：文档页换成对应的 .md，其余（安装页、图片、openapi.json）原样补全域名。 */
export function agentHref(h: string): string {
  if (!h.startsWith('/') || h.startsWith('//')) return h;
  const i = h.indexOf('#');
  const p = i < 0 ? h : h.slice(0, i), hash = i < 0 ? '' : h.slice(i);
  const doc = /^(?:\/en)?\/docs(?:\/|$)/.test(p) && !/\.\w+$/.test(p);
  return ORIGIN + (doc ? mdPathOf(p) : p) + hash;
}

// ---------------------------------------------------------------- 文档原文

/** 原文里的站内链接与图片改成绝对地址（围栏代码块里的不动）。 */
function rewriteSource(md: string, locale: Locale): string {
  let fence = '';
  return md.split('\n').map((line) => {
    const f = /^\s*(```+|~~~+)/.exec(line);
    if (f) {
      if (!fence) fence = f[1][0];
      else if (f[1][0] === fence) fence = '';
      return line;
    }
    if (fence) return line;
    return line.replace(/(!?)\[((?:[^\]\\]|\\.)*)\]\((\/[^)\s]*)/g, (all, bang, text, h) =>
      `${bang}[${text}](${bang ? ORIGIN + screenSrc(h, locale) : agentHref(h)}`);
  }).join('\n');
}

// ---------------------------------------------------------------- 生成的 HTML → Markdown（接口参考用）

type El = { tag: string; attrs: Record<string, string>; kids: Node[] };
type Node = El | string;
const VOID = new Set(['br', 'wbr', 'img', 'hr', 'input', 'meta', 'link', 'source', 'col']);
const SKIP = new Set(['svg', 'button', 'script', 'style']);

function parseHtml(html: string): El {
  const root: El = { tag: '#root', attrs: {}, kids: [] };
  const stack = [root];
  const re = /<!--[\s\S]*?-->|<\/([a-zA-Z][\w-]*)\s*>|<([a-zA-Z][\w-]*)((?:\s+[^\s=>/]+(?:\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+))?)*)\s*(\/?)>|([^<]+)/g;
  let m: RegExpExecArray | null;
  while ((m = re.exec(html))) {
    const top = stack[stack.length - 1];
    if (m[5] !== undefined) { top.kids.push(unesc(m[5])); continue; }
    if (m[1]) {
      const tag = m[1].toLowerCase();
      for (let i = stack.length - 1; i > 0; i--) if (stack[i].tag === tag) { stack.length = i; break; }
      continue;
    }
    if (!m[2]) continue;
    const attrs: Record<string, string> = {};
    for (const a of (m[3] || '').matchAll(/([^\s=]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+)))?/g)) attrs[a[1].toLowerCase()] = unesc(a[2] ?? a[3] ?? a[4] ?? '');
    const el: El = { tag: m[2].toLowerCase(), attrs, kids: [] };
    top.kids.push(el);
    if (!m[4] && !VOID.has(el.tag)) stack.push(el);
  }
  return root;
}

const cls = (e: El, c: string) => (` ${e.attrs.class || ''} `).includes(` ${c} `);
const textOf = (n: Node): string => (typeof n === 'string' ? n : SKIP.has(n.tag) ? '' : n.kids.map(textOf).join(''));
const tick = (s: string) => { const fence = s.includes('`') ? '``' : '`'; return `${fence}${fence.length > 1 ? ' ' : ''}${s}${fence.length > 1 ? ' ' : ''}${fence}`; };

function inlineMd(nodes: Node[]): string {
  let out = '';
  for (const n of nodes) {
    if (typeof n === 'string') { out += n.replace(/\s+/g, ' '); continue; }
    if (SKIP.has(n.tag)) continue;
    const inner = () => inlineMd(n.kids);
    switch (n.tag) {
      case 'code': out += tick(textOf(n)); break;
      case 'strong': case 'b': { const s = inner().trim(); out += s ? `**${s}**` : ''; break; }
      case 'em': case 'i': { const s = inner().trim(); out += s ? `*${s}*` : ''; break; }
      case 'br': out += ' '; break;
      case 'a': {
        const s = inner(), h = n.attrs.href || '';
        if (cls(n, 'anchor')) break;
        out += !h || h.startsWith('#') ? s : `[${s}](${agentHref(h)})`;
        break;
      }
      case 'span': out += cls(n, 'chip') ? `[${inner().trim()}]` : inner(); break;
      default: out += inner();
    }
  }
  return out;
}

function tableMd(t: El): string {
  const rows: El[] = [];
  const walk = (e: El) => { for (const k of e.kids) if (typeof k !== 'string') { if (k.tag === 'tr') rows.push(k); else walk(k); } };
  walk(t);
  if (!rows.length) return '';
  const cell = (s: string) => s.trim().replace(/\|/g, '\\|') || ' ';
  const path: (string | null)[] = [];
  const lines = rows.map((r) => {
    const cells = r.kids.filter((k): k is El => typeof k !== 'string' && (k.tag === 'td' || k.tag === 'th'));
    return cells.map((c, i) => {
      // 字段表第一列：嵌套字段写成 a.b.c；「几种写法之一」的行写成「（写法）」
      const dm = i === 0 && /\bapi-d(\d)\b/.exec(c.attrs.class || '');
      if (!dm) return cell(inlineMd(c.kids));
      const depth = Number(dm[1]);
      path.length = depth;
      if (cls(c, 'api-v')) { path[depth] = null; return cell(`*（${textOf(c).trim()}）*`); }
      const name = textOf(c).trim();
      path[depth] = name;
      return cell(tick([...path.slice(0, depth).filter(Boolean), name].join('.')));
    });
  });
  const width = Math.max(...lines.map((l) => l.length));
  const pad = (l: string[]) => [...l, ...Array(width - l.length).fill(' ')];
  return [`| ${pad(lines[0]).join(' | ')} |`, `|${' --- |'.repeat(width)}`, ...lines.slice(1).map((l) => `| ${pad(l).join(' | ')} |`)].join('\n');
}

function blocksMd(nodes: Node[]): string[] {
  const out: string[] = [];
  let line = '';
  const flush = () => { if (line.trim()) out.push(line.trim()); line = ''; };
  for (const n of nodes) {
    if (typeof n === 'string') { line += n.replace(/\s+/g, ' '); continue; }
    if (SKIP.has(n.tag)) continue;
    const h = /^h([1-6])$/.exec(n.tag);
    if (h) { flush(); out.push(`${'#'.repeat(Number(h[1]))} ${inlineMd(n.kids).trim()}`); continue; }
    switch (n.tag) {
      case 'p': flush(); { const s = inlineMd(n.kids).trim(); if (s) out.push(s); } break;
      case 'table': flush(); { const s = tableMd(n); if (s) out.push(s); } break;
      case 'ul': case 'ol': {
        flush();
        const items = n.kids.filter((k): k is El => typeof k !== 'string' && k.tag === 'li');
        if (cls(n, 'api-names')) {
          // 长名字表（87 键）：一行写完，名字后面括号里是用途码
          out.push(items.map((li) => {
            const code = li.kids.find((k): k is El => typeof k !== 'string' && k.tag === 'code');
            const extra = li.kids.find((k): k is El => typeof k !== 'string' && k.tag === 'span');
            return `${code ? tick(textOf(code)) : ''}${extra ? ` (${textOf(extra).trim()})` : ''}`;
          }).join(', '));
        } else {
          out.push(items.map((li, i) => `${n.tag === 'ol' ? `${i + 1}.` : '-'} ${inlineMd(li.kids).trim()}`).join('\n'));
        }
        break;
      }
      case 'pre': flush(); out.push('```\n' + textOf(n).replace(/\n+$/, '') + '\n```'); break;
      case 'blockquote': flush(); out.push(blocksMd(n.kids).join('\n\n').split('\n').map((l) => `> ${l}`.trimEnd()).join('\n')); break;
      case 'div': {
        flush();
        if (cls(n, 'code')) {
          const pre = n.kids.find((k): k is El => typeof k !== 'string' && k.tag === 'pre');
          out.push('```' + (n.attrs['data-lang'] || '') + '\n' + (pre ? textOf(pre).replace(/\n+$/, '') : '') + '\n```');
        } else if (cls(n, 'callout')) {
          out.push(blocksMd(n.kids).join('\n\n').split('\n').map((l) => `> ${l}`.trimEnd()).join('\n'));
        } else out.push(...blocksMd(n.kids));
        break;
      }
      case 'section': case 'article': case 'figure': case 'nav': flush(); out.push(...blocksMd(n.kids)); break;
      default: line += inlineMd([n]);
    }
  }
  flush();
  return out;
}

/** 文档区生成的 HTML（接口参考）→ Markdown。只认这个站自己生成的那几种结构，够用就好。 */
export function htmlToMarkdown(html: string): string {
  return blocksMd(parseHtml(html).kids).join('\n\n');
}

// ---------------------------------------------------------------- 一篇文档

function release() {
  const r = loadRelease();
  return r ? { version: versionLabel(r), date: r.released || '' } : null;
}

/** 全部文档的清单（Markdown 列表），文档首页与 llms.txt 用。顶层文档按组排，接口参考各组挂在它下面。 */
function docList(docs: Doc[], locale: Locale, heading: string): string {
  const T = t(locale);
  let out = '';
  for (const g of GROUPS) {
    const items = docs.filter((d) => d.group === g && d.slug !== 'index' && !d.parent);
    if (!items.length) continue;
    out += `\n${heading} ${T.docs.groups[g]}\n\n`;
    for (const d of items) {
      out += `- [${d.title}](${ORIGIN}${mdUrl(d)}): ${d.summary}\n`;
      for (const k of docs.filter((x) => x.parent === d.slug)) out += `  - [${k.title}](${ORIGIN}${mdUrl(k)}): ${k.summary}\n`;
    }
  }
  return out;
}

/** 一篇文档的 Markdown：标题、摘要、出处与日期，然后是正文。 */
export async function docMarkdown(locale: Locale, slug: string): Promise<string> {
  const T = t(locale), A = T.agent;
  const docs = await docsFor(locale);
  const d = docs.find((x) => x.slug === slug);
  if (!d) throw new Error(`没有这篇文档：${locale}/${slug}`);
  const other = LOCALES.find((l) => l !== locale)!;
  const rel = release();
  const title = slug === 'index' ? T.docs.heading : d.headTitle ?? d.title;
  const [c, o, e] = locale === 'zh' ? ['：', '（', '）'] : [': ', ' (', ')'];
  const meta = [
    `- ${A.md.page}${c}${ORIGIN}${d.url}`,
    d.updated && `- ${A.md.updated}${c}${d.updated}${rel ? `${o}${fmt(A.firmware, { version: rel.version })}${e}` : ''}`,
    `- ${A.md.otherLang}${c}${ORIGIN}${href(other, mdPathOf(d.path))}`,
    `- ${A.md.index}${c}${ORIGIN}${href(locale, '/llms.txt')}`,
  ].filter(Boolean).join('\n');
  let body = d.kind === 'api' ? htmlToMarkdown(d.html) : rewriteSource(d.body ?? '', d.contentLocale);
  if (slug === 'index') body += `\n\n## ${A.md.allDocs}\n${docList(docs, locale, '###')}`;
  const note = d.contentLocale !== locale && T.docs.untranslated ? `\n> ${T.docs.untranslated}\n` : '';
  return `# ${title}\n\n> ${d.summary}\n\n${meta}\n${note}\n${body.trim()}\n`;
}

/** [...md].md.ts 用：每种语言每篇文档一份 Markdown。 */
export async function mdPaths() {
  const out: { params: { md: string }; props: { locale: Locale; slug: string } }[] = [];
  for (const locale of LOCALES) {
    for (const d of await docsFor(locale)) out.push({ params: { md: mdUrl(d).slice(1, -'.md'.length) }, props: { locale, slug: d.slug } });
  }
  return out;
}

// ---------------------------------------------------------------- llms.txt

function llmsHead(locale: Locale): string {
  const A = t(locale).agent.llms;
  const rel = release();
  const facts = [...A.facts, ...(rel ? [fmt(A.version, { version: rel.version, date: rel.date })] : [])];
  return `# ${t(locale).site.name}\n\n> ${A.summary}\n\n${facts.map((f) => `- ${f}`).join('\n')}\n\n${A.device}\n\n${A.otherLang}\n`;
}

/** /llms.txt（中文）与 /en/llms.txt：按 llmstxt.org 的写法，文档按组列出，接口定义与仓库放在最后。 */
export async function llmsTxt(locale: Locale): Promise<string> {
  const A = t(locale).agent.llms;
  const docs = await docsFor(locale);
  let out = llmsHead(locale) + docList(docs, locale, '##');
  out += `- [openapi.json](${ORIGIN}/openapi.json): ${A.openapi}\n`;
  out += `\n## Optional\n\n`;
  out += `- [llms-full.txt](${ORIGIN}${href(locale, '/llms-full.txt')}): ${A.full}\n`;
  out += `- [GitHub kk8o/keyling](${REPO_URL}): ${A.repo}\n`;
  out += `- [GitHub Releases](${REPO_URL}/releases/latest): ${A.releases}\n`;
  return out;
}

/** /llms-full.txt：全部文档的 Markdown 首尾相接（接口参考只收总览页，逐项说明太长，见各组的 .md）。 */
export async function llmsFull(locale: Locale): Promise<string> {
  const docs = await docsFor(locale);
  const parts = [llmsHead(locale), t(locale).agent.llms.fullHead];
  for (const d of docs) if (!d.parent) parts.push(await docMarkdown(locale, d.slug));
  return parts.join('\n\n---\n\n');
}

