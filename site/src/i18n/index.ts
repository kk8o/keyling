// 官网的多语言：语言列表、各语言的文字表、网址换算。
// 中文在根路径（/install），其它语言加前缀（/en/install）。加一种语言：在 astro.config.mjs 的 i18n.locales 里加上，
// 照 zh/ 建一个同名目录写全部文字，在下面的 DICTS 与 META 里登记。
import zhCommon from './zh/common';
import enCommon from './en/common';
import zhHome from './zh/home';
import enHome from './en/home';
import zhInstall from './zh/install';
import enInstall from './en/install';
import zhFlasher from './zh/flasher';
import enFlasher from './en/flasher';
import zhApi from './zh/api';
import enApi from './en/api';
import zhAgent from './zh/agent';
import enAgent from './en/agent';

export const LOCALES = ['zh', 'en'] as const;
export type Locale = (typeof LOCALES)[number];
export const DEFAULT_LOCALE: Locale = 'zh';

export const META: Record<Locale, { htmlLang: string; ogLocale: string; label: string }> = {
  zh: { htmlLang: 'zh-CN', ogLocale: 'zh_CN', label: '中文' },
  en: { htmlLang: 'en', ogLocale: 'en_US', label: 'English' },
};

const zh = { ...zhCommon, home: zhHome, install: zhInstall, flasher: zhFlasher, api: zhApi, agent: zhAgent };
const en = { ...enCommon, home: enHome, install: enInstall, flasher: enFlasher, api: enApi, agent: enAgent };
export type Dict = typeof zh;
const DICTS: Record<Locale, Dict> = { zh, en: en as Dict };

// 构建时核对：每种语言的键与中文一一对应，值的类型一致。缺了、多了都直接报错，不让半翻译的页面上线。
function shape(v: unknown, at: string, out: Map<string, string>) {
  if (v && typeof v === 'object' && !Array.isArray(v)) {
    for (const [k, x] of Object.entries(v)) shape(x, at ? `${at}.${k}` : k, out);
  } else {
    out.set(at, Array.isArray(v) ? `array:${v.length}` : typeof v);
  }
  return out;
}
{
  const base = shape(zh, '', new Map());
  for (const loc of LOCALES) {
    if (loc === DEFAULT_LOCALE) continue;
    const got = shape(DICTS[loc], '', new Map());
    const problems: string[] = [];
    for (const [k, t] of base) {
      if (!got.has(k)) problems.push(`缺 ${k}`);
      else if (got.get(k) !== t) problems.push(`${k} 类型不同（中文 ${t}，${loc} ${got.get(k)}）`);
    }
    for (const k of got.keys()) if (!base.has(k)) problems.push(`多了 ${k}`);
    if (problems.length) throw new Error(`src/i18n/${loc}/ 的文字表与中文对不上：\n  ${problems.join('\n  ')}`);
  }
}

export const isLocale = (s: unknown): s is Locale => typeof s === 'string' && (LOCALES as readonly string[]).includes(s);
export const t = (locale: Locale): Dict => DICTS[locale];

/** `{name}` 占位替换。 */
export function fmt(s: string, vars: Record<string, string | number>): string {
  return s.replace(/\{(\w+)\}/g, (all, k) => (k in vars ? String(vars[k]) : all));
}

/** 与语言无关的路径（以 / 开头，如 /docs/wifi）→ 某种语言下的地址。 */
export function href(locale: Locale, path: string): string {
  if (!path.startsWith('/')) throw new Error(`站内路径要以 / 开头：${path}`);
  if (locale === DEFAULT_LOCALE) return path;
  return path === '/' ? `/${locale}/` : `/${locale}${path}`;
}

/** 地址 → 语言与去掉语言前缀的路径。 */
export function split(pathname: string): { locale: Locale; path: string } {
  const m = /^\/([a-z]{2})(\/.*|$)/.exec(pathname);
  if (m && isLocale(m[1]) && m[1] !== DEFAULT_LOCALE) return { locale: m[1], path: m[2] || '/' };
  return { locale: DEFAULT_LOCALE, path: pathname };
}
