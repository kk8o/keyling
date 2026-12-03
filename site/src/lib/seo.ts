// 结构化数据（JSON-LD，schema.org）：搜索引擎与生成式引擎读它来认出「键灵是什么、这页讲什么、属于哪个站」。
// 全站都有 WebSite；首页与安装页加 SoftwareApplication 与 SoftwareSourceCode；文档页加 TechArticle 与面包屑。
// 各节点用 @id 互相引用，同一个东西只描述一次。
import { t, type Locale } from '../i18n';
import { ORIGIN } from './markdown.mjs';
import { loadRelease } from './release.mjs';

const REPO_URL = 'https://github.com/kk8o/keyling';
export const WEBSITE_ID = `${ORIGIN}/#website`;
export const SOFTWARE_ID = `${ORIGIN}/#software`;
const NAMES = ['Keyling', '键灵', '键灵 Keyling', 'esp-stick'];
const LANGS = { zh: 'zh-CN', en: 'en' } as const;

type Node = Record<string, unknown>;

export function websiteNode(locale: Locale): Node {
  const T = t(locale);
  return {
    '@type': 'WebSite', '@id': WEBSITE_ID, url: `${ORIGIN}/`, name: T.site.name,
    alternateName: NAMES.filter((n) => n !== T.site.name), description: T.site.tagline,
    inLanguage: Object.values(LANGS), about: { '@id': SOFTWARE_ID },
  };
}

/** 首页与安装页：软件本身与它的源码。版本、日期取发布包的 release.json。 */
export function softwareNodes(locale: Locale): Node[] {
  const T = t(locale);
  const r = loadRelease();
  const install = `${ORIGIN}${locale === 'zh' ? '' : `/${locale}`}/install`;
  return [
    {
      '@type': 'SoftwareApplication', '@id': SOFTWARE_ID, name: T.site.name, alternateName: NAMES.filter((n) => n !== T.site.name),
      description: T.agent.llms.summary, url: `${ORIGIN}${locale === 'zh' ? '/' : `/${locale}/`}`,
      applicationCategory: 'DeveloperApplication', applicationSubCategory: 'USB HID keyboard and mouse firmware',
      operatingSystem: 'ESP32-S3 (Waveshare ESP32-S3-LCD-1.47)',
      ...(r ? { softwareVersion: r.version, ...(r.released ? { datePublished: r.released } : {}) } : {}),
      license: 'https://opensource.org/licenses/MIT', isAccessibleForFree: true,
      offers: { '@type': 'Offer', price: '0', priceCurrency: 'USD' },
      installUrl: install, downloadUrl: `${REPO_URL}/releases/latest`,
      image: `${ORIGIN}/assets/img/og.png`, sameAs: [REPO_URL],
    },
    {
      '@type': 'SoftwareSourceCode', '@id': `${ORIGIN}/#source`, name: T.site.name, codeRepository: REPO_URL,
      license: 'https://opensource.org/licenses/MIT', programmingLanguage: ['C', 'Lua', 'Python', 'TypeScript'],
      runtimePlatform: 'ESP-IDF', targetProduct: { '@id': SOFTWARE_ID },
    },
  ];
}

/** 文档页：文章本身（带 Markdown 版的地址）与面包屑（文档 › 上级 › 本页）。 */
export function docNodes(o: {
  locale: Locale; contentLocale: Locale; url: string; mdUrl: string; title: string; summary: string; updated: string;
  crumbs: { name: string; url: string }[];
}): Node[] {
  const article: Node = {
    '@type': 'TechArticle', '@id': `${o.url}#article`, url: o.url, headline: o.title, description: o.summary,
    inLanguage: LANGS[o.contentLocale], isPartOf: { '@id': WEBSITE_ID }, about: { '@id': SOFTWARE_ID },
    ...(o.updated ? { dateModified: o.updated } : {}),
    encoding: { '@type': 'MediaObject', encodingFormat: 'text/markdown', contentUrl: o.mdUrl },
  };
  const crumbs: Node = {
    '@type': 'BreadcrumbList',
    itemListElement: o.crumbs.map((c, i) => ({ '@type': 'ListItem', position: i + 1, name: c.name, item: c.url })),
  };
  return o.crumbs.length > 1 ? [article, crumbs] : [article];
}

/** 页面 <meta name="description"> 用：太长时截到最后一个句末或分号（中文 ≤ 100 字、英文 ≤ 200 字），不在半句里断开。 */
export function metaDesc(s: string, locale: Locale): string {
  const max = locale === 'zh' ? 100 : 200;
  if (s.length <= max) return s;
  const head = s.slice(0, max);
  const cut = Math.max(...['。', '；', '. ', '; '].map((p) => head.lastIndexOf(p)));
  return cut > max / 3 ? s.slice(0, cut + 1).trim().replace(/[；;]$/, locale === 'zh' ? '。' : '.') : s;
}

/** 写进 <script type="application/ld+json">：一个 @graph，「</」转义免得提前结束脚本。 */
export const ldJson = (nodes: Node[]) =>
  JSON.stringify({ '@context': 'https://schema.org', '@graph': nodes }).replace(/</g, '\\u003c');
