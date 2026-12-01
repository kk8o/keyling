// 本机调网页：按固件的规则发 web/dist（.gz 原样带 Content-Encoding、带哈希的永久缓存），/v1/* 与 /prov/* 转给设备或假设备。
// 用法：node web/tools/dev.mjs --target http://127.0.0.1:8790 [--port 8780]
//   假设备：uv run --project host stick fake --port 8790（会打印密钥）
import { createServer, request } from 'node:http';
import { readFileSync, existsSync } from 'node:fs';
import { dirname, extname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const arg = (k, d) => { const i = process.argv.indexOf(k); return i > 0 ? process.argv[i + 1] : d; };
const target = new URL(arg('--target', 'http://127.0.0.1:8790'));
const port = +arg('--port', 8780);
const DIST = join(dirname(fileURLToPath(import.meta.url)), '..', 'dist');
const TYPES = { '.html': 'text/html; charset=utf-8', '.js': 'text/javascript; charset=utf-8', '.css': 'text/css; charset=utf-8',
  '.svg': 'image/svg+xml', '.json': 'application/json', '.txt': 'text/plain; charset=utf-8', '.md': 'text/markdown; charset=utf-8' };
const HASHED = /-[A-Z0-9]{8}\.[a-z]+$/;

createServer((req, res) => {
  const url = new URL(req.url, 'http://x');
  if (url.pathname.startsWith('/v1/') || url.pathname.startsWith('/prov/')) {
    const p = request({ host: target.hostname, port: target.port || 80, path: req.url, method: req.method, headers: { ...req.headers, host: target.host } },
      r => { res.writeHead(r.statusCode, r.headers); r.pipe(res); });
    p.on('error', e => { res.writeHead(502, { 'Content-Type': 'application/json' }); res.end(JSON.stringify({ ok: false, error: 'unreachable', message: e.message })); });
    req.pipe(p);
    return;
  }
  const path = url.pathname === '/' ? 'index.html' : decodeURIComponent(url.pathname.slice(1));
  const file = join(DIST, path + '.gz');
  if (path.includes('..') || !existsSync(file)) { res.writeHead(404); res.end('not found'); return; }
  let man = {};
  try { man = JSON.parse(readFileSync(join(DIST, 'manifest.json'), 'utf8')).files || {}; } catch {}
  const etag = man[path] ? `"${man[path].sha256.slice(0, 16)}"` : undefined;
  if (etag && req.headers['if-none-match'] === etag) { res.writeHead(304, { ETag: etag }); res.end(); return; }
  res.writeHead(200, {
    'Content-Type': TYPES[extname(path)] || 'application/octet-stream', 'Content-Encoding': 'gzip',
    'Cache-Control': HASHED.test(path) ? 'public, max-age=31536000, immutable' : 'no-cache', ...(etag ? { ETag: etag } : {}),
  });
  res.end(readFileSync(file));
}).listen(port, '127.0.0.1', () => console.log(`网页 http://127.0.0.1:${port}/  → 接口转给 ${target.origin}`));
