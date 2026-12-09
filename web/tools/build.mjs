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
// gzip 后：首屏、全部。12-02 为 /openapi.json 从 150 提到 180；12-09 站长同意放宽到 256（手柄动作的编辑器与预览要地方）。
// 真正的硬限制远在后面：存储区 8.5 MB，整个 /www（含两个安装包）才 0.55 MB。要守的是首屏（单任务 HTTP 服务，首屏慢最难受），所以首屏不动
const BUDGET_FIRST = 30 * 1024, BUDGET_ALL = 256 * 1024;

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

// 两个安装包，原样（不压缩）放 sdk/，给 Agent 用 uvx --from http://设备/sdk/<wheel> 装：
// - 硬件层主机工具（仓库 host/）：命令行 stick + MCP stick-mcp → llms 里的 {{wheel}}
// - 软件层 SDK（仓库 sdk/，2026-12-03 起）：按屏幕坐标操作、拟人输入，MCP stick-sdk-mcp → {{sdk_wheel}}。
//   它依赖名为 stick 的硬件层包，装的时候要用 --with 同时给上面那个 wheel（不然 uv 会去 PyPI 找同名的别人的包）
// llms.txt（中文）与 llms.en.txt（英文）里的占位换成路径后，和其它文件一样 gzip、进清单、计入体积预算；安装包本身不计入。
const SDK_TMP = join(DIST, '.sdk');
function buildWheel(project) {
  const out = join(SDK_TMP, project);
  execFileSync('uv', ['build', '--wheel', '--project', join(WEB, '..', project), '-o', out, '-q'], { stdio: 'inherit' });
  const name = readdirSync(out).find(f => f.endsWith('.whl'));
  if (!name) throw new Error(`uv build ${project} 没产出 wheel`);
  return { name, data: readFileSync(join(out, name)) };
}
const host = buildWheel('host'), sdkPy = buildWheel('sdk');
const wheel = host.name;
mkdirSync(join(DIST, 'sdk'), { recursive: true });
for (const w of [host, sdkPy]) writeFileSync(join(DIST, 'sdk', w.name), w.data);
rmSync(SDK_TMP, { recursive: true, force: true });
for (const name of ['llms.txt', 'llms.en.txt']) {
  const text = readFileSync(join(WEB, 'src', name), 'utf8').replaceAll('{{wheel}}', `sdk/${wheel}`)
    .replaceAll('{{sdk_wheel}}', `sdk/${sdkPy.name}`);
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
for (const w of [host, sdkPy]) {
  files[`sdk/${w.name}`] = { sha256: createHash('sha256').update(w.data).digest('hex'), size: w.data.length, gz: null, plain: true };
  all.update(`sdk/${w.name}` + files[`sdk/${w.name}`].sha256);
}
// sdk = 主机工具（接口页的 Python 示例用它）；sdk_py = 软件层 SDK
const manifest = { version: `${pkg.version}+${all.digest('hex').slice(0, 8)}`, api: 1, built: new Date().toISOString(),
  sdk: `sdk/${wheel}`, sdk_py: `sdk/${sdkPy.name}`, files };
writeFileSync(join(DIST, 'manifest.json'), JSON.stringify(manifest, null, 1));

const kb = n => (n / 1024).toFixed(1) + ' KB';
const rows = Object.entries(files).filter(([, f]) => !f.plain).sort((a, b) => b[1].gz - a[1].gz);
for (const [p, f] of rows) console.log(`${kb(f.gz).padStart(9)}  ${p}`);
console.log(`网页 ${manifest.version}：${rows.length} 个文件，gzip 后共 ${kb(total)}（预算 ${kb(BUDGET_ALL)}），首屏 ${kb(first)}（预算 ${kb(BUDGET_FIRST)}）`);
for (const w of [host, sdkPy]) console.log(`安装包 sdk/${w.name}：${kb(w.data.length)}（不压缩、不计入预算）`);
if (!dev && (total > BUDGET_ALL || first > BUDGET_FIRST)) { console.error('超出体积预算'); process.exit(1); }
