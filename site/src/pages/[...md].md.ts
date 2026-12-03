// 每篇文档的 Markdown 版：/docs/wifi.md、/en/docs/wifi.md、/docs/api/hid.md……（src/lib/agent.ts 生成）。
// 网页头里有 <link rel="alternate" type="text/markdown"> 指过来；服务器对 Accept: text/markdown 的请求也回这一份。
import type { APIRoute } from 'astro';
import { docMarkdown, mdPaths } from '../lib/agent';
import type { Locale } from '../i18n';

export const getStaticPaths = mdPaths;

export const GET: APIRoute = async ({ props }) => {
  const { locale, slug } = props as { locale: Locale; slug: string };
  return new Response(await docMarkdown(locale, slug), { headers: { 'Content-Type': 'text/markdown; charset=utf-8' } });
};
