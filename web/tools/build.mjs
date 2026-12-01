// 构建设备网页：esbuild 打包（按页拆包、带哈希的文件名）→ gzip -9 → web/dist/<路径>.gz + manifest.json。
// 用法：node web/tools/build.mjs [--dev]（--dev 不压缩代码，方便调试）。规则见 docs/web.md 第 3、5 节。
import { build } from 'esbuild';
import { createHash } from 'node:crypto';
import { gzipSync } from 'node:zlib';
import { execFileSync } from 'node:child_process';
import { mkdirSync, readFileSync, rmSync, writeFileSync, readdirSync } from 'node:fs';
import { basename, dirname, join, relative } from 'node:path';
import { fileURLToPath } from 'node:url';

const WEB = join(dirname(fileURLToPath(import.meta.url)), '..');
const DIST = join(WEB, 'dist'), TMP = join(WEB, 'dist', '.raw');
const dev = process.argv.includes('--dev');
const BUDGET_FIRST = 30 * 1024, BUDGET_ALL = 180 * 1024;   // gzip 后：首屏、全部（12-02 为 /openapi.json 从 150 提到 180）

execFileSync(process.execPath, [join(WEB, 'tools/gen_tokens.mjs')], { stdio: 'ignore' });
rmSync(DIST, { recursive: true, force: true });

const r = await build({
  entryPoints: [join(WEB, 'src/main.js')],
  bundle: true, splitting: true, format: 'esm', target: ['chrome100', 'safari15', 'firefox100'],
  minify: !dev, legalComments: 'none', charset: 'utf8',
  entryNames: '[name]-[hash]', chunkNames: 'c-[hash]', assetNames: '[name]-[hash]',
  outdir: TMP, metafile: true, write: true,
  jsxFactory: 'h', logLevel: 'warning',
});

// 入口的 js、css 文件名填进 index.html；图标雪碧图内联
const outs = Object.entries(r.metafile.outputs);
const entry = outs.find(([, o]) => o.entryPoint && o.entryPoint.endsWith('src/main.js'));
const js = basename(entry[0]), css = entry[1].cssBundle ? basename(entry[1].cssBundle) : null;
const sprite = readFileSync(join(WEB, 'src/core/icons.svg'), 'utf8').replace(/\s*\n\s*/g, '');
const html = readFileSync(join(WEB, 'src/index.html'), 'utf8')
  .replace('{{css}}', css ? `<link rel=stylesheet href="/${css}">` : '')
  .replace('{{sprite}}', sprite).replace('{{js}}', `/${js}`);
writeFileSync(join(TMP, 'index.html'), html);

// 主机工具安装包（stick 命令行 + stick-mcp）：uv build 出 wheel，原样（不压缩）放 sdk/，给 Agent 用
// uvx --from http://设备/sdk/<wheel> 装。llms.txt（中文）与 llms.en.txt（英文）里的 {{wheel}} 换成它的路径，
// 和其它文件一样 gzip、进清单、计入体积预算。
const SDK_TMP = join(DIST, '.sdk');
execFileSync('uv', ['build', '--wheel', '--project', join(WEB, '..', 'host'), '-o', SDK_TMP, '-q'], { stdio: 'inherit' });
const wheel = readdirSync(SDK_TMP).find(f => f.endsWith('.whl'));
if (!wheel) throw new Error('uv build 没产出 wheel');
mkdirSync(join(DIST, 'sdk'), { recursive: true });
const wheelData = readFileSync(join(SDK_TMP, wheel));
writeFileSync(join(DIST, 'sdk', wheel), wheelData);
rmSync(SDK_TMP, { recursive: true, force: true });
for (const name of ['llms.txt', 'llms.en.txt']) {
  const text = readFileSync(join(WEB, 'src', name), 'utf8').replaceAll('{{wheel}}', `sdk/${wheel}`);
  if (text.includes('{{')) throw new Error(`${name} 里还有没换掉的占位`);
  writeFileSync(join(TMP, name), text);
}

// 接口定义 web/spec/openapi.json 压成一行发成 /openapi.json：接口页运行时取（不打进 JS 分块，首屏不受影响），
// Agent 也直接读它（llms.txt 指过来）。同样 gzip、进清单、计入预算。
writeFileSync(join(TMP, 'openapi.json'), JSON.stringify(JSON.parse(readFileSync(join(WEB, 'spec/openapi.json'), 'utf8'))));

// gzip + 清单
const pkg = JSON.parse(readFileSync(join(WEB, 'package.json'), 'utf8'));
const files = {}, all = createHash('sha256');
let first = 0, total = 0;
// 首屏 = index.html + 入口 js / css + 入口静态 import 的块 + 首页那一块（及它静态 import 的）
const firstSet = new Set(['index.html', js, css].filter(Boolean));
const addStatic = out => {
  for (const im of r.metafile.outputs[out]?.imports || []) {
    if (im.kind !== 'import-statement' || firstSet.has(basename(im.path))) continue;
    firstSet.add(basename(im.path));
    addStatic(im.path);
  }
};
addStatic(entry[0]);
const home = outs.find(([, o]) => o.entryPoint?.endsWith('pages/home.js'));
if (home) { firstSet.add(basename(home[0])); addStatic(home[0]); }
for (const f of readdirSync(TMP, { recursive: true, withFileTypes: true })) {
  if (!f.isFile()) continue;
  const path = relative(TMP, join(f.parentPath ?? f.path, f.name)).replace(/\\/g, '/');
  const raw = readFileSync(join(TMP, path));
  const gz = gzipSync(raw, { level: 9 });
  mkdirSync(dirname(join(DIST, path)), { recursive: true });
  writeFileSync(join(DIST, path + '.gz'), gz);
  const sha = createHash('sha256').update(raw).digest('hex');
  files[path] = { sha256: sha, size: raw.length, gz: gz.length };
  all.update(path + sha);
  total += gz.length;
  if (firstSet.has(path)) first += gz.length;
}
rmSync(TMP, { recursive: true, force: true });

// 安装包：不压缩（plain），不计入网页体积预算
files[`sdk/${wheel}`] = { sha256: createHash('sha256').update(wheelData).digest('hex'), size: wheelData.length, gz: null, plain: true };
all.update(`sdk/${wheel}` + files[`sdk/${wheel}`].sha256);
const manifest = { version: `${pkg.version}+${all.digest('hex').slice(0, 8)}`, api: 1, built: new Date().toISOString(), sdk: `sdk/${wheel}`, files };
writeFileSync(join(DIST, 'manifest.json'), JSON.stringify(manifest, null, 1));

const kb = n => (n / 1024).toFixed(1) + ' KB';
const rows = Object.entries(files).filter(([, f]) => !f.plain).sort((a, b) => b[1].gz - a[1].gz);
for (const [p, f] of rows) console.log(`${kb(f.gz).padStart(9)}  ${p}`);
console.log(`网页 ${manifest.version}：${rows.length} 个文件，gzip 后共 ${kb(total)}（预算 ${kb(BUDGET_ALL)}），首屏 ${kb(first)}（预算 ${kb(BUDGET_FIRST)}）`);
console.log(`安装包 sdk/${wheel}：${kb(wheelData.length)}（不压缩、不计入预算）`);
if (!dev && (total > BUDGET_ALL || first > BUDGET_FIRST)) { console.error('超出体积预算'); process.exit(1); }
