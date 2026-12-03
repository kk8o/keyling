// 把官网的全部页面报给 IndexNow（Bing、Yandex、Seznam 等共用，一家收到就互相转告），部署之后跑：
//   node site/tools/indexnow.mjs            报 site/dist/sitemap.xml 里的全部地址
//   node site/tools/indexnow.mjs --dry-run  只列出要报的地址，不发
// 密钥是公开的（本来就要放在站点根目录供核对）：site/public/<32 位十六进制>.txt，内容就是文件名里的那串。
// 先部署再报：搜索引擎收到后会来 https://keyling.dev/<密钥>.txt 核对。
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const SITE = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const HOST = 'keyling.dev';
const dry = process.argv.includes('--dry-run');

const keyFile = fs.readdirSync(path.join(SITE, 'public')).find((f) => /^[0-9a-f]{32}\.txt$/.test(f));
if (!keyFile) throw new Error('site/public/ 里没有 IndexNow 密钥文件（<32 位十六进制>.txt）');
const key = keyFile.slice(0, -4);
if (fs.readFileSync(path.join(SITE, 'public', keyFile), 'utf8').trim() !== key) throw new Error(`${keyFile} 的内容应该就是 ${key}`);

const sitemap = path.join(SITE, 'dist', 'sitemap.xml');
if (!fs.existsSync(sitemap)) throw new Error('没有 site/dist/sitemap.xml：先 npm run build（或 deploy/deploy.sh）');
const urls = [...fs.readFileSync(sitemap, 'utf8').matchAll(/<loc>([^<]+)<\/loc>/g)].map((m) => m[1]);
if (!urls.length) throw new Error('sitemap.xml 里没有地址');

if (dry) {
  console.log(urls.join('\n'));
  console.log(`共 ${urls.length} 个地址（--dry-run，没发）`);
} else {
  // 上线的密钥文件得对得上，否则搜索引擎会拒收
  const live = await fetch(`https://${HOST}/${keyFile}`).then((r) => (r.ok ? r.text() : '')).catch(() => '');
  if (live.trim() !== key) throw new Error(`https://${HOST}/${keyFile} 取不到或内容不对：先部署再报`);
  const r = await fetch('https://api.indexnow.org/indexnow', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json; charset=utf-8' },
    body: JSON.stringify({ host: HOST, key, keyLocation: `https://${HOST}/${keyFile}`, urlList: urls }),
  });
  const text = await r.text();
  // 200 收下了；202 收下了、密钥稍后核对；其余是出错（400 格式、403 密钥不对、422 地址不属于本站、429 太频繁）
  console.log(`IndexNow：HTTP ${r.status}，报了 ${urls.length} 个地址${text ? `：${text.slice(0, 300)}` : ''}`);
  if (r.status !== 200 && r.status !== 202) process.exit(1);
}
