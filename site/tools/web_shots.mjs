#!/usr/bin/env node
// 给官网截设备网页的图：起假设备（site/tools/shots_fake.py，身份是占位值）与本地网页服务（web/tools/dev.mjs），
// 用无头 Edge / Chrome 经 DevTools 协议按桌面显示器的尺寸（1440×900）逐页截图，存到 site/public/assets/img/web/（英文版在 web/en/）。
// 只用 Node 内置模块（Node 22 起自带 WebSocket）。浏览器用临时的用户目录，不碰你自己的浏览器资料。
//
// 每种语言截两轮：键盘鼠标模式一套（首页、宏、编辑器、接口、设置、说明），手柄模式另截手柄宏的编辑器（edit-pad.png）。
// 用法（仓库根目录，先 `stick www build`）：node site/tools/web_shots.mjs [--lang zh|en]（不写就中英各出一套）
//   环境变量 BROWSER 可指定浏览器的可执行文件。
import { spawn, spawnSync } from 'node:child_process';
import net from 'node:net';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const REPO = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const OUT_ZH = path.join(REPO, 'site', 'public', 'assets', 'img', 'web');
const KEY = '00112233445566778899aabbccddeeff00112233445566778899aabbccddeeff';   // 只给本机的假设备用
const FAKE_PORT = 8790, WEB_PORT = 8780, CDP_PORT = 9377;
const WEB = `http://127.0.0.1:${WEB_PORT}`;
const SCALE = 1.5;          // 1440×900 的视口按 1.5 倍出图（2160×1350），官网上缩小显示仍然清楚
const TIMEZONE = 'Asia/Shanghai';   // 与假设备的时区一致：设置页不显示截图这台电脑的时区

// 按桌面显示器的尺寸截一屏（1440×900；要 1920×1080 改 DESKTOP 即可，但内容只占中间一半，缩小后字太小）。名字、地址、截之前在页面里跑的脚本（可省）；
// 个别要别的尺寸的写 w / h / scale / mobile，maxH 是页面比视口长时最多截多高
const DESKTOP = { w: 1440, h: 900 };
const shotsFor = (en) => [
  { name: 'home', hash: '#/home' },
  { name: 'macros', hash: '#/macros' },
  { name: 'edit', hash: `#/edit/fs/${encodeURIComponent(en ? 'Fill form' : '填单')}` },   // 示例宏见 shots_fake.py
  { name: 'api', hash: '#/api',
    js: `[...document.querySelectorAll('button')].find(b => b.textContent.includes('${en ? 'Send' : '发送'}'))?.click()` },
  { name: 'settings', hash: '#/settings' },
  { name: 'guide', hash: '#/guide' },
];

// 手柄模式（假设备 --usb xinput）下另截的：手柄宏的积木编辑器，打开预览、时间轴拖到 1.2 秒（三条轨都在动）
const padShotsFor = (en) => [
  { name: 'edit-pad', hash: `#/edit/fs/${encodeURIComponent(en ? 'Walk in a circle' : '绕圈走')}`,
    js: `(async () => { [...document.querySelectorAll('button')].find(b => b.textContent.trim() === '${en ? 'Preview' : '预览'}')?.click();
      await new Promise(r => setTimeout(r, 400));
      const s = document.querySelector('.bk-pv input[type=range]'); if (s) { s.value = 1200; s.dispatchEvent(new Event('input', { bubbles: true })); } })()` },
];

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const kids = [];
function run(cmd, args, opts = {}) {
  const p = spawn(cmd, args, { cwd: REPO, stdio: ['ignore', 'pipe', 'pipe'], ...opts });
  kids.push(p);
  return p;
}
// Windows 上 uv、浏览器都会再起子进程，要连进程树一起结束，不然端口一直被占着
function cleanup() {
  for (const p of kids.splice(0).reverse()) {
    try {
      if (process.platform === 'win32') spawnSync('taskkill', ['/pid', String(p.pid), '/T', '/F'], { stdio: 'ignore' });
      else p.kill();
    } catch {}
  }
}
const portFree = (port) => new Promise((ok) => {
  const s = net.createServer().once('error', () => ok(false)).once('listening', () => s.close(() => ok(true))).listen(port, '127.0.0.1');
});
process.on('exit', cleanup);
process.on('SIGINT', () => process.exit(1));

function findBrowser() {
  const c = [process.env.BROWSER,
    'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe', 'C:/Program Files/Microsoft/Edge/Application/msedge.exe',
    'C:/Program Files/Google/Chrome/Application/chrome.exe',
    '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome', '/usr/bin/chromium', '/usr/bin/google-chrome'].filter(Boolean);
  const hit = c.find((f) => fs.existsSync(f));
  if (!hit) throw new Error('找不到 Edge 或 Chrome：用环境变量 BROWSER 指定可执行文件');
  return hit;
}

async function waitHttp(url, what, tries = 60) {
  for (let i = 0; i < tries; i++) {
    try { const r = await fetch(url); if (r.status < 500) return r; } catch {}
    await sleep(250);
  }
  throw new Error(`${what} 没起来：${url}`);
}

// 一个页面目标上的 DevTools 协议会话
async function cdp(wsUrl) {
  const ws = new WebSocket(wsUrl);
  await new Promise((ok, bad) => { ws.onopen = ok; ws.onerror = () => bad(new Error('连不上浏览器的调试端口')); });
  let id = 0;
  const waiting = new Map();
  ws.onmessage = (e) => {
    const m = JSON.parse(e.data);
    if (m.method === 'Page.javascriptDialogOpening') {   // 编辑器离开前会问「还没保存」：截图时一律确定
      console.log(`  （页面弹了 ${m.params.type} 对话框，已确定）`);
      ws.send(JSON.stringify({ id: ++id, method: 'Page.handleJavaScriptDialog', params: { accept: true } }));
      return;
    }
    if (m.id && waiting.has(m.id)) {
      const { ok, bad } = waiting.get(m.id);
      waiting.delete(m.id);
      m.error ? bad(new Error(m.error.message)) : ok(m.result);
    }
  };
  const send = (method, params = {}) => new Promise((ok, bad) => { waiting.set(++id, { ok, bad }); ws.send(JSON.stringify({ id, method, params })); });
  const evaluate = async (expression) => {
    const r = await send('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true });
    if (r.exceptionDetails) throw new Error(`页面脚本出错：${r.exceptionDetails.text}`);
    return r.result.value;
  };
  return { send, evaluate, close: () => ws.close() };
}

async function shoot(lang, usb = 'hid') {
  const en = lang === 'en';
  const OUT = en ? path.join(OUT_ZH, 'en') : OUT_ZH;
  if (!fs.existsSync(path.join(REPO, 'web', 'dist', 'manifest.json'))) throw new Error('web/dist 不在：先 stick www build');
  fs.mkdirSync(OUT, { recursive: true });
  for (const port of [FAKE_PORT, WEB_PORT, CDP_PORT]) {   // 上一轮的浏览器退得慢：最多等 15 秒
    let free = false;
    for (let i = 0; i < 30 && !(free = await portFree(port)); i++) await sleep(500);
    if (!free) throw new Error(`端口 ${port} 被占着（上次没退干净的假设备或浏览器？）先结束那个进程`);
  }

  // 1. 假设备（装好宏播放器与示例宏后打印 ready）
  const fake = run('uv', ['run', '--project', 'host', 'python', 'site/tools/shots_fake.py', '--port', String(FAKE_PORT), '--key', KEY, '--lang', lang, '--usb', usb]);
  let err = '';
  fake.stderr.on('data', (d) => { err += d; });
  await new Promise((ok, bad) => {
    fake.stdout.on('data', (d) => { if (String(d).includes('"ready"')) ok(); });
    fake.on('exit', (c) => bad(new Error(`假设备退出了（${c}）：${err.slice(-400)}`)));
    setTimeout(() => bad(new Error(`假设备 60 秒没准备好：${err.slice(-400)}`)), 60000);
  });

  // 2. 网页服务
  run(process.execPath, ['web/tools/dev.mjs', '--target', `http://127.0.0.1:${FAKE_PORT}`, '--port', String(WEB_PORT)]);
  await waitHttp(`${WEB}/`, '网页服务');

  // 3. 无头浏览器
  const profile = fs.mkdtempSync(path.join(os.tmpdir(), 'keyling-shots-'));
  run(findBrowser(), ['--headless=new', `--remote-debugging-port=${CDP_PORT}`, `--user-data-dir=${profile}`, '--no-first-run',
    '--no-default-browser-check', '--disable-extensions', '--hide-scrollbars', '--force-color-profile=srgb', 'about:blank']);
  await waitHttp(`http://127.0.0.1:${CDP_PORT}/json/version`, '浏览器调试端口');
  const target = await (await fetch(`http://127.0.0.1:${CDP_PORT}/json/new?about:blank`, { method: 'PUT' })).json();
  const page = await cdp(target.webSocketDebuggerUrl);
  await page.send('Page.enable');
  await page.send('Runtime.enable');
  await page.send('Emulation.setTimezoneOverride', { timezoneId: TIMEZONE });

  // 4. 先开一次页面，把配对密钥写进这个浏览器（相当于已经配对）
  await page.send('Page.navigate', { url: `${WEB}/` });
  await sleep(1500);
  await page.evaluate(`localStorage.setItem('stick.key', '${KEY}'); localStorage.setItem('stick.lang', '${lang}')`);

  console.log(`-- ${lang} → ${path.relative(REPO, OUT)}`);
  for (const shot of (usb === 'xinput' ? padShotsFor : shotsFor)(en)) {
    const s = { ...DESKTOP, ...shot };
    const scale = s.scale || SCALE;
    const metrics = (height) => page.send('Emulation.setDeviceMetricsOverride', { width: s.w, height, deviceScaleFactor: scale, mobile: !!s.mobile });
    await metrics(s.h);
    // 先回空白页再整页打开：只换 # 后面再 reload，离开宏编辑器时会停在原页
    await page.send('Page.navigate', { url: 'about:blank' });
    await sleep(300);
    const nav = await page.send('Page.navigate', { url: `${WEB}/${s.hash}` });
    if (nav.errorText) console.log(`  （导航出错：${nav.errorText}）`);
    await sleep(2500);                              // 等页面按需加载并轮询到设备状态
    if (s.js) { await page.evaluate(s.js); await sleep(1200); }
    const at = await page.evaluate("location.hash");
    if (at !== s.hash) console.log(`  （要 ${s.hash}，页面停在 ${at}）`);
    // 页面比视口长就把视口拉到内容那么高再截（背景按视口铺，直接截视口外面会有断层）；手机图只截一屏
    const full = await page.evaluate('Math.max(document.documentElement.scrollHeight, document.body.scrollHeight)');
    const h = s.mobile ? s.h : Math.min(Math.max(full, s.h), s.maxH || s.h);
    if (h !== s.h) { await metrics(h); await sleep(600); }
    const r = await page.send('Page.captureScreenshot', { format: 'png' });
    const file = path.join(OUT, `${s.name}.png`);
    fs.writeFileSync(file, Buffer.from(r.data, 'base64'));
    console.log(`${s.name}.png  ${s.w}×${h} @${scale}x  ${(fs.statSync(file).size / 1024).toFixed(0)} KB`);
  }
  try { await page.send('Browser.close'); } catch {}   // 让浏览器自己退：只杀启动它的那个进程不一定带得走（12-09 留下过占着调试端口的 Edge）
  page.close();
  cleanup();
  await sleep(500);
  try { fs.rmSync(profile, { recursive: true, force: true }); } catch {}
}

async function main() {
  const i = process.argv.indexOf('--lang');
  const langs = i > 0 ? [process.argv[i + 1]] : ['zh', 'en'];
  for (const lang of langs) {
    if (!['zh', 'en'].includes(lang)) throw new Error(`--lang 只认 zh / en：${lang}`);
    await shoot(lang);
    await sleep(1500);   // 等上一轮的进程树退干净、端口放出来
    await shoot(lang, 'xinput');   // 再起一台手柄模式的假设备，截手柄宏的编辑器
    await sleep(1500);
  }
}

main().then(() => process.exit(0), (e) => { console.error(`失败：${e.message}`); process.exit(1); });
