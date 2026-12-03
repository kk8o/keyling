// 给 LLM 与 Agent 的全站索引：/llms.txt、/llms-full.txt，英文 /en/llms.txt、/en/llms-full.txt（llmstxt.org 的写法）。
import type { APIRoute } from 'astro';
import { llmsFull, llmsTxt } from '../lib/agent';
import { LOCALES, href, type Locale } from '../i18n';

export function getStaticPaths() {
  return LOCALES.flatMap((locale) => (['llms', 'llms-full'] as const).map((name) => ({
    params: { llms: href(locale, `/${name}`).slice(1) },
    props: { locale, name },
  })));
}

export const GET: APIRoute = async ({ props }) => {
  const { locale, name } = props as { locale: Locale; name: 'llms' | 'llms-full' };
  const text = name === 'llms' ? await llmsTxt(locale) : await llmsFull(locale);
  return new Response(text, { headers: { 'Content-Type': 'text/plain; charset=utf-8' } });
};
