// 文档区：按语言取出全部文档、排序、渲染。缺译的文档用中文原文顶上（页面上有提示）。
import { getCollection } from 'astro:content';
import { GROUPS } from '../content.config';
import { DEFAULT_LOCALE, href, type Locale } from '../i18n';
import { renderMarkdown } from './markdown.mjs';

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
};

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
      slug, locale, contentLocale, file,
      title: e.data.title, summary: e.data.summary, group: e.data.group, order: e.data.order,
      url: href(locale, path), path, html: r.html, toc: r.toc,
    });
  }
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

export function docsFor(locale: Locale): Promise<Doc[]> {
  if (!cache.has(locale)) cache.set(locale, load(locale));
  return cache.get(locale)!;
}

/** getStaticPaths 用：[slug] 路由的参数。文档首页另有 docs/index.astro。 */
export async function docPaths(locale: Locale) {
  const docs = await docsFor(locale);
  return docs.filter((d) => d.slug !== 'index').map((d) => ({ params: { slug: d.slug }, props: { slug: d.slug } }));
}
