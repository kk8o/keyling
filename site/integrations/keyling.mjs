// 官网构建的收尾与本地预览的补充：
//   - site.css 的两段配色令牌合成一段 light-dark()（手动切换主题靠它）
//   - 本地预览（astro dev / preview）从仓库的 out/release/firmware/ 提供 /firmware/
//   - 构建完：拷入固件发布包、写 sitemap.xml（带各语言版本互链与 lastmod）、断链检查、给 Agent 的 Markdown 与 llms.txt 核对、
//     标题、描述与结构化数据检查（没过就让构建失败）
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { FW_DIR, loadRelease } from '../src/lib/release.mjs';

const ORIGIN = 'https://keyling.dev';
const LOCALES = ['zh', 'en'];          // 第一个是默认语言（在根路径）
const HTML_LANG = { zh: 'zh-CN', en: 'en' };
// 第三方库里不发请求的地址（报错信息、注释）。别的外部地址出现在脚本里一律报错。
const JS_URL_ALLOW = new Set(['https://github.com/nodeca/pako']);

const posix = (p) => p.split(path.sep).join('/');
const unesc = (s) => s.replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&quot;/g, '"').replace(/&#39;/g, "'").replace(/&amp;/g, '&');

function walk(dir, out = []) {
  if (!fs.existsSync(dir)) return out;
  for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
    const p = path.join(dir, e.name);
    if (e.isDirectory()) walk(p, out); else out.push(p);
  }
  return out;
}

// ---------------------------------------------------------------- 配色令牌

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

const tokensPlugin = {
  name: 'keyling-css-tokens',
  enforce: 'pre',
  transform(code, id) {
    if (/[\\/]src[\\/]styles[\\/]site\.css(\?|$)/.test(id)) return { code: buildCss(code), map: null };
    return null;
  },
};

// ---------------------------------------------------------------- 本地预览的 /firmware/

const MIME = { '.json': 'application/json; charset=utf-8', '.bin': 'application/octet-stream' };
function firmwareMiddleware(req, res, next) {
  let p;
  try { p = decodeURIComponent(new URL(req.url, 'http://x').pathname); } catch { return next(); }
  if (!p.startsWith('/firmware/')) return next();
  const f = path.join(FW_DIR, p.slice('/firmware/'.length));
  if (!f.startsWith(FW_DIR) || !fs.existsSync(f) || !fs.statSync(f).isFile()) { res.statusCode = 404; res.end('404'); return; }
  res.setHeader('Content-Type', MIME[path.extname(f)] || 'application/octet-stream');
  res.setHeader('Cache-Control', 'no-cache');
  fs.createReadStream(f).pipe(res);
}

// ---------------------------------------------------------------- 断链检查

function resolveSitePath(dist, p) {
  // 与 nginx 的 try_files $uri $uri/ $uri.html 一致
  const f = path.join(dist, decodeURIComponent(p));
  if (!f.startsWith(dist)) return null;
  if (fs.existsSync(f) && fs.statSync(f).isFile()) return f;
  if (fs.existsSync(f) && fs.statSync(f).isDirectory() && fs.existsSync(path.join(f, 'index.html'))) return path.join(f, 'index.html');
  if (!p.endsWith('/') && fs.existsSync(f + '.html')) return f + '.html';
  return null;
}

const RESOURCE_ATTR = new Set(['script:src', 'link:href', 'img:src', 'source:src', 'video:src', 'audio:src', 'iframe:src',
  'embed:src', 'object:data', 'use:href', 'image:href', 'video:poster']);

function checkLinks(dist, hasFirmware) {
  const idCache = new Map();
  const idsOf = (file) => {
    if (!idCache.has(file)) {
      const html = fs.readFileSync(file, 'utf8');
      idCache.set(file, new Set([...html.matchAll(/\sid="([^"]+)"/g)].map((m) => unesc(m[1]))));
    }
    return idCache.get(file);
  };
  const errors = [], external = new Set();
  let checked = 0, skippedFw = 0;
  const pages = walk(dist).filter((f) => f.endsWith('.html') && !/^firmware\//.test(posix(path.relative(dist, f))));
  const sheets = walk(dist).filter((f) => f.endsWith('.css'));

  const check = (from, pageUrl, ref, kind) => {
    const rel = posix(path.relative(dist, from));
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
    if (/\.html$/.test(p) && !/^\/firmware\//.test(p)) { errors.push(`${rel}：站内链接不要带 .html：${ref}`); return; }
    const target = resolveSitePath(dist, p);
    if (!target) { errors.push(`${rel}：断链 ${ref}`); return; }
    if (u.hash.length > 1 && target.endsWith('.html')) {
      const id = decodeURIComponent(u.hash.slice(1));
      if (!idsOf(target).has(id)) errors.push(`${rel}：${ref} 里的锚点 #${id} 在目标页不存在`);
    }
  };

  for (const f of pages) {
    const rel = posix(path.relative(dist, f));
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
        if (attr === 'href' || attr === 'src' || attr === 'poster' || attr === 'data' || attr === 'action') {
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
      for (const m of js.matchAll(/(['"`])(\/(?:firmware|assets|docs|install|en\/)[^'"`\s]*)\1/g)) check(f, pageUrl, m[2], 'link');
    }
  }
  for (const f of sheets) {
    const css = fs.readFileSync(f, 'utf8');
    const base = '/' + posix(path.relative(dist, f));
    for (const m of css.matchAll(/url\(\s*(['"]?)([^'")]+)\1\s*\)/g)) check(f, base, m[2], 'resource');
  }
  for (const f of walk(dist).filter((x) => x.endsWith('.js') && !/^firmware\//.test(posix(path.relative(dist, x))))) {
    const js = fs.readFileSync(f, 'utf8');
    for (const m of js.matchAll(/(['"`])(https?:\/\/[^'"`\s]+)\1/g)) {
      if (!JS_URL_ALLOW.has(m[2]) && !m[2].startsWith(ORIGIN)) errors.push(`${posix(path.relative(dist, f))}：脚本里有外部地址 ${m[2]}`);
    }
    // 脚本里写死的站内路径
    for (const m of js.matchAll(/(['"`])(\/(?:firmware|assets|docs|install)\/[^'"`\s]*)\1/g)) {
      if (!/\$\{/.test(m[2])) check(f, '/', m[2], 'link');
    }
  }
  return { errors, pages: pages.length, checked, external: external.size, skippedFw };
}

// ---------------------------------------------------------------- 站点地图

const urlOf = (rel) => '/' + rel.replace(/(^|\/)index\.html$/, '$1').replace(/\.html$/, '');

function writeSitemap(dist) {
  const rels = walk(dist)
    .map((f) => posix(path.relative(dist, f)))
    .filter((r) => r.endsWith('.html') && !/^firmware\//.test(r) && !/(^|\/)404\.html$/.test(r));
  const urls = rels.map(urlOf);
  // lastmod 取页面里的 article:modified_time（文档页按 git 日期写入），别的页不写
  const lastmod = new Map(rels.map((r) => {
    const m = /<meta property="article:modified_time" content="(\d{4}-\d{2}-\d{2})"/.exec(fs.readFileSync(path.join(dist, r), 'utf8'));
    return [urlOf(r), m ? m[1] : ''];
  }));
  const split = (u) => {
    const m = /^\/([a-z]{2})(\/.*|$)/.exec(u);
    return m && LOCALES.slice(1).includes(m[1]) ? { loc: m[1], p: m[2] || '/' } : { loc: LOCALES[0], p: u };
  };
  const byPath = new Map();
  for (const u of urls) {
    const { loc, p } = split(u);
    if (!byPath.has(p)) byPath.set(p, {});
    byPath.get(p)[loc] = u;
  }
  let out = '<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" xmlns:xhtml="http://www.w3.org/1999/xhtml">\n';
  for (const u of urls.sort()) {
    const { p } = split(u);
    const alts = byPath.get(p);
    out += `  <url><loc>${ORIGIN}${u}</loc>${lastmod.get(u) ? `<lastmod>${lastmod.get(u)}</lastmod>` : ''}`;
    if (Object.keys(alts).length > 1) {
      for (const l of LOCALES) if (alts[l]) out += `<xhtml:link rel="alternate" hreflang="${HTML_LANG[l]}" href="${ORIGIN}${alts[l]}"/>`;
    }
    out += '</url>\n';
  }
  fs.writeFileSync(path.join(dist, 'sitemap.xml'), out + '</urlset>\n');
  return urls.length;
}

// ---------------------------------------------------------------- 给 Agent 的 Markdown 与 llms.txt

// 文档页都有 Markdown 版，并且列在本语言的 llms.txt 里（文档首页除外：它就是目录）；Markdown 与 llms 文件里的站内绝对地址都要在
function checkAgent(dist) {
  const errors = [];
  const files = walk(dist).map((f) => posix(path.relative(dist, f))).filter((r) => !/^firmware\//.test(r));
  const docPages = files.filter((r) => /^(en\/)?docs\/.*\.html$/.test(r));
  const mds = new Set(files.filter((r) => /^(en\/)?docs\/.*\.md$/.test(r)));
  const llms = {};
  for (const l of LOCALES) {
    const rel = (l === LOCALES[0] ? '' : `${l}/`) + 'llms.txt';
    if (!fs.existsSync(path.join(dist, rel))) { errors.push(`缺 ${rel}`); continue; }
    llms[l] = fs.readFileSync(path.join(dist, rel), 'utf8');
  }
  for (const r of docPages) {
    const md = r.replace(/\.html$/, '.md');
    if (!mds.has(md)) { errors.push(`${r} 没有 Markdown 版 ${md}`); continue; }
    const loc = r.startsWith('en/') ? 'en' : LOCALES[0];
    if (!/(^|\/)docs\/index\.md$/.test(md) && llms[loc] && !llms[loc].includes(`${ORIGIN}/${md})`)) errors.push(`${loc} 的 llms.txt 没列 /${md}`);
  }
  let refs = 0;
  for (const r of files.filter((x) => /\.(md|txt)$/.test(x) && x !== 'robots.txt')) {
    const text = fs.readFileSync(path.join(dist, r), 'utf8');
    for (const m of text.matchAll(/https:\/\/keyling\.dev(\/[^\s)>\]"'`，。；）]*)?/g)) {
      refs++;
      const p = (m[1] || '/').replace(/[?#].*$/, '').replace(/[.,;:]+$/, '');
      if (p.startsWith('/firmware/')) continue;
      if (!resolveSitePath(dist, p)) errors.push(`${r}：断链 ${ORIGIN}${p}`);
    }
  }
  return { errors, mds: mds.size, refs };
}

// ---------------------------------------------------------------- 标题与描述

// 每页都要有标题、描述与结构化数据；同一种语言里标题、描述不重复（会被搜索结果当成同一页）。描述过长只提醒。
const DESC_MAX = { zh: 120, en: 220 };
function checkMeta(dist) {
  const errors = [], warns = [];
  const seen = { title: new Map(), desc: new Map() };
  for (const f of walk(dist).filter((x) => x.endsWith('.html'))) {
    const rel = posix(path.relative(dist, f));
    if (/^firmware\//.test(rel)) continue;
    const html = fs.readFileSync(f, 'utf8');
    if (/<meta name="robots" content="noindex"/.test(html)) continue;
    const loc = rel.startsWith('en/') ? 'en' : 'zh';
    const title = unesc((/<title>([^<]*)<\/title>/.exec(html) || [])[1] || '').trim();
    const desc = unesc((/<meta name="description" content="([^"]*)"/.exec(html) || [])[1] || '').trim();
    if (!title) errors.push(`${rel}：没有 <title>`);
    if (!desc) errors.push(`${rel}：没有描述`);
    if (desc.length > DESC_MAX[loc]) warns.push(`${rel}：描述 ${desc.length} 字，超过 ${DESC_MAX[loc]}，搜索结果里会被截断`);
    if (!/<script type="application\/ld\+json">/.test(html)) errors.push(`${rel}：没有结构化数据`);
    for (const [k, v] of [['title', title], ['desc', desc]]) {
      if (!v) continue;
      const key = `${loc}|${v}`;
      if (seen[k].has(key)) errors.push(`${rel}：${k === 'title' ? '标题' : '描述'}与 ${seen[k].get(key)} 重复`);
      else seen[k].set(key, rel);
    }
  }
  return { errors, warns };
}

// ---------------------------------------------------------------- 集成

export default function keyling() {
  return {
    name: 'keyling',
    hooks: {
      'astro:config:setup': ({ updateConfig }) => {
        updateConfig({ vite: { plugins: [tokensPlugin] } });
      },
      'astro:server:setup': ({ server }) => {
        server.middlewares.use(firmwareMiddleware);
      },
      'astro:build:done': ({ dir, logger }) => {
        const dist = fileURLToPath(dir).replace(/[\\/]$/, '');
        const hasFirmware = fs.existsSync(path.join(FW_DIR, 'latest', 'release.json'));
        if (hasFirmware) fs.cpSync(FW_DIR, path.join(dist, 'firmware'), { recursive: true });
        const release = loadRelease();
        logger.info(hasFirmware
          ? `固件发布包：已拷入 dist/firmware/（${release ? release.version : '版本读不出'}）`
          : '提示：out/release/firmware/ 不在，跳过固件发布包；在线安装页会没有固件可装（先 stick release）');
        const n = writeSitemap(dist);
        const r = checkLinks(dist, hasFirmware);
        logger.info(`站点地图 ${n} 个地址；链接检查：${r.pages} 个页面，站内引用 ${r.checked} 处，外部链接 ${r.external} 个（不检查）` +
          (r.skippedFw ? `，/firmware/ 下 ${r.skippedFw} 处因没有发布包未检查` : ''));
        if (r.errors.length) {
          throw new Error(`链接检查没过（${r.errors.length} 处）：\n  × ` + [...new Set(r.errors)].join('\n  × '));
        }
        const g = checkAgent(dist);
        logger.info(`给 Agent：Markdown ${g.mds} 篇，Markdown 与 llms 文件里的站内地址 ${g.refs} 处`);
        const mt = checkMeta(dist);
        for (const w of mt.warns) logger.warn(w);
        const bad = [...g.errors, ...mt.errors];
        if (bad.length) throw new Error(`Agent 与 meta 检查没过（${bad.length} 处）：\n  × ` + [...new Set(bad)].join('\n  × '));
      },
    },
  };
}
