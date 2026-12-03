// 文档区：按语言取出全部文档、排序、渲染。缺译的文档用中文原文顶上（页面上有提示）。
import { getCollection } from 'astro:content';
import { GROUPS } from '../content.config';
import { DEFAULT_LOCALE, href, t, fmt, type Locale } from '../i18n';
import { renderMarkdown } from './markdown.mjs';
import { apiPages, loadSpec, specVersion, SPEC_REL } from './api.mjs';
import { fileDate } from './gitdate.mjs';

export type Doc = {
  slug: string;
  locale: Locale;          // 页面所属的语言
  contentLocale: Locale;   // 正文实际的语言（缺译时是中文）
  file: string;            // 仓库里的源文件路径
  title: string;
  summary: string;
  group: (typeof GROUPS)[number];
  order: number;
  url: string;             // 该语言下的地址
  path: string;            // 与语言无关的路径
  html: string;
  toc: { depth: number; id: string; text: string }[];
  /** 接口参考（由 openapi.json 生成）的页：总览页 kind 'api'，各组的页另有 parent = 'api' */
  kind?: 'md' | 'api';
  parent?: string;
  /** <title> 用的标题（各组的页带上「接口参考」） */
  headTitle?: string;
  /** 英文页里有说明还没翻译、用中文顶上 */
  partial?: boolean;
  /** Markdown 原文（不含 frontmatter）；接口参考的页没有，Markdown 由 HTML 转出 */
  body?: string;
  /** 源文件最后修改的日期 YYYY-MM-DD（git），读不到是 '' */
  updated: string;
};

// 接口参考排在「参考」组的最前面
const API_GROUP = 'reference';
const API_ORDER = 290;

const cache = new Map<Locale, Promise<Doc[]>>();
const warned = new Set<string>();

function warn(lines: string[]) {
  for (const l of lines) {
    if (warned.has(l)) continue;
    warned.add(l);
    console.warn(`[文档] ${l}`);
  }
}

async function load(locale: Locale): Promise<Doc[]> {
  const all = await getCollection('docs');
  const by = (loc: Locale) => new Map(all.filter((e) => e.id.startsWith(loc + '/')).map((e) => [e.id.slice(loc.length + 1), e]));
  const base = by(DEFAULT_LOCALE);
  const own = by(locale);
  for (const slug of own.keys()) if (!base.has(slug)) warn([`${locale}/${slug}.md 没有对应的中文原文，不生成页面`]);
  const docs: Doc[] = [];
  for (const [slug, zh] of base) {
    if (!/^[a-z0-9][a-z0-9-]*$/.test(slug)) warn([`${slug}.md：文件名应只含小写字母、数字与连字符`]);
    const e = own.get(slug) ?? zh;
    const contentLocale = own.has(slug) ? locale : DEFAULT_LOCALE;
    if (contentLocale !== locale) warn([`${locale}/${slug}.md 还没翻译，先用中文原文`]);
    const file = `site/src/content/docs/${contentLocale}/${slug}.md`;
    const r = renderMarkdown(e.body ?? '', { file, locale: contentLocale });
    warn(r.notes);
    const path = slug === 'index' ? '/docs/' : `/docs/${slug}`;
    docs.push({
      kind: 'md', slug, locale, contentLocale, file,
      title: e.data.title, summary: e.data.summary, group: e.data.group, order: e.data.order,
      url: href(locale, path), path, html: r.html, toc: r.toc, body: e.body ?? '', updated: fileDate(file),
    });
  }
  docs.push(...apiDocs(locale));
  const gi = (d: Doc) => GROUPS.indexOf(d.group);
  docs.sort((a, b) => (a.slug === 'index' ? -1 : b.slug === 'index' ? 1 : gi(a) - gi(b) || a.order - b.order || a.slug.localeCompare(b.slug)));
  const seen = new Map<number, string>();
  for (const d of docs) {
    if (d.contentLocale !== DEFAULT_LOCALE) continue;
    if (seen.has(d.order)) warn([`${d.file}：order ${d.order} 与 ${seen.get(d.order)} 重复`]);
    seen.set(d.order, d.file);
  }
  return docs;
}

/** 接口参考的页：总览 /docs/api/ 与每组一页 /docs/api/<组的 x-id>。 */
function apiDocs(locale: Locale): Doc[] {
  const L = t(locale).api;
  const pageUrl = (id: string) => href(locale, `/docs/api/${id}`);
  const pages = apiPages(loadSpec(), locale, L, {
    pageUrl, indexUrl: href(locale, '/docs/api/'), httpApiUrl: href(locale, '/docs/http-api'),
  });
  return pages.map((p: any, i: number) => {
    warn(p.notes.map((n: string) => `${SPEC_REL}：${n}`));
    const path = p.id ? `/docs/api/${p.id}` : '/docs/api/';
    const base = {
      locale, contentLocale: locale, file: SPEC_REL, group: API_GROUP as Doc['group'],
      url: href(locale, path), path, html: p.html, toc: p.toc, kind: 'api' as const,
      summary: p.summary, partial: locale !== DEFAULT_LOCALE && p.missing > 0, updated: fileDate(SPEC_REL),
    };
    if (!p.id) return { ...base, slug: 'api', title: p.title, order: API_ORDER };
    return { ...base, slug: `api/${p.id}`, parent: 'api', title: p.title, headTitle: fmt(L.headTitle, { group: p.title }), order: API_ORDER + i / 100 };
  });
}

let builtFrom = 0;
export function docsFor(locale: Locale): Promise<Doc[]> {
  // 本地预览时改了 openapi.json：重新生成
  const v = specVersion();
  if (v !== builtFrom) { cache.clear(); builtFrom = v; }
  if (!cache.has(locale)) cache.set(locale, load(locale));
  return cache.get(locale)!;
}

/** getStaticPaths 用：[slug] 路由的参数。文档首页另有 docs/index.astro，接口参考另有 docs/api/。 */
export async function docPaths(locale: Locale) {
  const docs = await docsFor(locale);
  return docs.filter((d) => d.slug !== 'index' && d.kind !== 'api').map((d) => ({ params: { slug: d.slug }, props: { slug: d.slug } }));
}

/** getStaticPaths 用：接口参考各组那一页的参数。 */
export async function apiPaths(locale: Locale) {
  const docs = await docsFor(locale);
  return docs.filter((d) => d.parent === 'api').map((d) => ({ params: { group: d.slug.slice('api/'.length) }, props: { slug: d.slug } }));
}
