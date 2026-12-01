// 键灵在线安装：在浏览器里经 Web Serial 给 ESP32-S3 写官方固件（esptool-js）。
// 页面上的按钮带 data-flash="full|update"；文字表（src/i18n/<语言>/flasher.ts）以 JSON 写在 #flasher-i18n 里。
// 流程：选串口 → 连上下载模式、认芯片与 Flash 大小（同时下载固件并按 release.json 核对 SHA-256）→ 人确认
//       → 全新安装先擦整片 → 逐块写入，每块写完让芯片算 MD5 核对 → 复位 → 提示拔下重插。
// 固件清单：/firmware/latest/release.json（stick release 生成）。全新安装写全部文件；只更新固件不擦除、不写存储区。
import { md5 } from './md5';
import type Strings from '../i18n/zh/flasher';

type S = typeof Strings;
type Mode = 'full' | 'update';
type Step = 'connect' | 'download' | 'erase' | 'write' | 'reset';
type Part = { name: string; offset: number; data: Uint8Array };
type Firmware = { version: string; parts: Part[]; need: number };

const RELEASE_URL = '/firmware/latest/release.json';
const ESPRESSIF_VID = 0x303a;
const PART_KEY: Record<string, keyof S['parts']> = {
  'bootloader.bin': 'bootloader', 'partition-table.bin': 'partitions', 'otadata.bin': 'otadata',
  'rescue.bin': 'rescue', 'kernel.bin': 'kernel', 'storage.bin': 'storage',
};

const ICON = {
  tip: '<svg viewBox="0 0 20 20" width="20" height="20" aria-hidden="true"><circle cx="10" cy="10" r="7.5" fill="none" stroke="currentColor" stroke-width="1.6"/><path d="M10 9v5" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/><circle cx="10" cy="6.2" r="1.1" fill="currentColor"/></svg>',
  note: '<svg viewBox="0 0 20 20" width="20" height="20" aria-hidden="true"><path d="M10 2.6l8 14H2z" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round"/><path d="M10 8v4.2" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/><circle cx="10" cy="14.4" r="1" fill="currentColor"/></svg>',
  warn: '<svg viewBox="0 0 20 20" width="20" height="20" aria-hidden="true"><path d="M6.6 2.5h6.8l4.1 4.1v6.8l-4.1 4.1H6.6l-4.1-4.1V6.6z" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round"/><path d="M10 6v5" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/><circle cx="10" cy="13.8" r="1" fill="currentColor"/></svg>',
};

class FlashError extends Error {
  constructor(public kind: keyof S['error'], public vars: Record<string, string> = {}, public detail?: unknown) {
    super(String(kind));
  }
}

const escHtml = (s: string) => s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
const fmt = (s: string, vars: Record<string, string | number> = {}) => s.replace(/\{(\w+)\}/g, (a, k) => (k in vars ? String(vars[k]) : a));
/** 文字表里的句子可以带写死的标签；填进去的值一律转义。 */
const fmtHtml = (s: string, vars: Record<string, string | number> = {}) =>
  s.replace(/\{(\w+)\}/g, (a, k) => (k in vars ? escHtml(String(vars[k])) : a));
const mb = (n: number) => (n >= 1 << 20 ? `${+(n / (1 << 20)).toFixed(1)} MB` : `${Math.round(n / 1024)} KB`);
const errText = (e: unknown) => (e instanceof Error ? `${e.name}: ${e.message}` : String(e));

function h<K extends keyof HTMLElementTagNameMap>(tag: K, attrs: Record<string, string> = {}, ...kids: (Node | string)[]) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
  el.append(...kids);
  return el;
}

// ---------------------------------------------------------------- 固件：下载与核对

async function sha256(data: Uint8Array): Promise<string> {
  const d = await crypto.subtle.digest('SHA-256', data);
  return [...new Uint8Array(d)].map((b) => b.toString(16).padStart(2, '0')).join('');
}

/** 分区表里最远的分区末尾：板子的 Flash 至少要这么大。 */
function partitionEnd(table: Uint8Array): number {
  const v = new DataView(table.buffer, table.byteOffset, table.byteLength);
  let end = 0;
  for (let off = 0; off + 32 <= table.length; off += 32) {
    if (table[off] !== 0xaa || table[off + 1] !== 0x50) break;   // 0xEBEB 是 MD5 项，0xFFFF 是结尾
    end = Math.max(end, v.getUint32(off + 4, true) + v.getUint32(off + 8, true));
  }
  return end;
}

async function loadFirmware(mode: Mode, log: (s: string) => void): Promise<Firmware> {
  let rel: any;
  try {
    const r = await fetch(RELEASE_URL, { cache: 'no-store' });
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    rel = await r.json();
  } catch (e) { throw new FlashError('release', {}, e); }
  const okFile = (f: any) => f && typeof f.name === 'string' && /^[\w.-]{1,64}$/.test(f.name) && Number.isInteger(f.offset) && f.offset >= 0
    && Number.isInteger(f.size) && f.size > 0 && typeof f.sha256 === 'string' && /^[0-9a-f]{64}$/.test(f.sha256);
  if (!rel || typeof rel.version !== 'string' || typeof rel.dir !== 'string' || !/^\/firmware\/[\w.+-]+\/$/.test(rel.dir)
    || !Array.isArray(rel.files) || !rel.files.length || !rel.files.every(okFile)) {
    throw new FlashError('release', {}, new Error('release.json 格式不对'));
  }
  const files = (rel.files as any[]).filter((f) => mode === 'full' || f.name !== 'storage.bin');
  log(`release ${rel.version}${rel.channel ? ' ' + rel.channel : ''} ${rel.dir} (${files.map((f) => f.name).join(', ')})`);
  const parts = await Promise.all(files.map(async (f): Promise<Part> => {
    let data: Uint8Array;
    try {
      const r = await fetch(rel.dir + f.name);
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      data = new Uint8Array(await r.arrayBuffer());
    } catch (e) { throw new FlashError('download', {}, new Error(`${f.name}: ${errText(e)}`)); }
    const got = await sha256(data);
    if (data.length !== f.size || got !== f.sha256) {
      throw new FlashError('hash', { file: f.name }, new Error(`${f.name}: size ${data.length}/${f.size}, sha256 ${got}`));
    }
    log(`${f.name} @0x${f.offset.toString(16)} ${data.length} B sha256 ok`);
    return { name: f.name, offset: f.offset, data };
  }));
  parts.sort((a, b) => a.offset - b.offset);
  let need = Math.max(...parts.map((p) => p.offset + p.data.length));
  const table = parts.find((p) => p.name === 'partition-table.bin');
  if (table) need = Math.max(need, partitionEnd(table.data));
  const version = `${rel.version}${typeof rel.channel === 'string' && rel.channel ? ' ' + rel.channel : ''}`;
  return { version, parts, need };
}

// ---------------------------------------------------------------- 对话框

class Dialog {
  el: HTMLDialogElement;
  title: HTMLElement;
  steps: HTMLOListElement;
  progress: HTMLElement;
  bar: HTMLElement;
  now: HTMLElement;
  pct: HTMLElement;
  info: HTMLDListElement;
  msg: HTMLElement;
  next: HTMLOListElement;
  log: HTMLDetailsElement;
  pre: HTMLPreElement;
  foot: HTMLElement;
  xBtn: HTMLButtonElement;
  busy = false;
  lines: string[] = [''];
  private logQueued = false;

  constructor(private S: S) {
    this.title = h('h2', { id: 'fl-title' });
    this.xBtn = h('button', { type: 'button', class: 'fl-x', 'aria-label': S.close }) as HTMLButtonElement;
    this.xBtn.innerHTML = '<svg viewBox="0 0 16 16" width="16" height="16" aria-hidden="true"><path d="M4 4l8 8M12 4l-8 8" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/></svg>';
    this.xBtn.addEventListener('click', () => this.close());
    this.steps = h('ol', { class: 'fl-steps' });
    this.bar = h('i');
    this.now = h('span', { class: 'fl-now' });
    this.pct = h('span', { class: 'fl-pct' });
    this.progress = h('div', { class: 'fl-progress', hidden: '' },
      h('div', { class: 'fl-bar', role: 'progressbar', 'aria-labelledby': 'fl-title' }, this.bar), h('p', {}, this.now, this.pct));
    this.info = h('dl', { class: 'fl-info', hidden: '' });
    this.msg = h('div', { class: 'fl-msg', hidden: '', role: 'status' });
    this.next = h('ol', { class: 'fl-next', hidden: '' });
    this.pre = h('pre', { class: 'fl-pre', tabindex: '0' });
    const copy = h('button', { type: 'button', class: 'btn ghost fl-copy' }, S.log.copy);
    copy.addEventListener('click', () => this.copyLog(copy));
    this.log = h('details', { class: 'fl-log' }, h('summary', {}, S.log.show), this.pre, copy) as HTMLDetailsElement;
    this.foot = h('div', { class: 'fl-foot btn-row' });
    this.el = h('dialog', { class: 'fl', 'aria-labelledby': 'fl-title' },
      h('div', { class: 'fl-head' }, this.title, this.xBtn),
      h('div', { class: 'fl-body' }, this.steps, this.progress, this.info, this.msg, this.next, this.log),
      this.foot) as HTMLDialogElement;
    // 写入期间不许用 Esc 关掉
    this.el.addEventListener('cancel', (e) => { if (this.busy) e.preventDefault(); });
    document.body.append(this.el);
  }

  open(steps: Step[]) {
    this.lines = [''];
    this.pre.textContent = '';
    this.log.open = false;
    this.steps.replaceChildren(...steps.map((s) => h('li', { 'data-step': s, 'data-state': 'wait' },
      h('span', { class: 'fl-dot', 'aria-hidden': 'true' }), h('span', {}, this.S.steps[s]))));
    this.steps.hidden = false;
    for (const el of [this.progress, this.info, this.msg, this.next]) el.hidden = true;
    this.foot.replaceChildren();
    if (!this.el.open) this.el.showModal();
  }

  setBusy(b: boolean) {
    this.busy = b;
    this.xBtn.disabled = b;
  }

  setTitle(s: string) { this.title.textContent = s; }

  step(s: Step, state: 'active' | 'done' | 'fail') {
    const li = this.steps.querySelector<HTMLElement>(`[data-step="${s}"]`);
    if (!li) return;
    li.dataset.state = state;
    if (state === 'active') li.setAttribute('aria-current', 'step'); else li.removeAttribute('aria-current');
  }

  /** p 是 0–1，null 表示不确定进度（擦除时）。 */
  setProgress(label: string, p: number | null) {
    this.progress.hidden = false;
    this.now.textContent = label;
    const bar = this.progress.firstElementChild as HTMLElement;
    if (p === null) {
      this.progress.classList.add('indeterminate');
      this.pct.textContent = '';
      bar.removeAttribute('aria-valuenow');
    } else {
      const v = Math.max(0, Math.min(100, Math.floor(p * 100)));
      this.progress.classList.remove('indeterminate');
      this.bar.style.width = v + '%';
      this.pct.textContent = v + '%';
      bar.setAttribute('aria-valuenow', String(v));
      bar.setAttribute('aria-valuemin', '0');
      bar.setAttribute('aria-valuemax', '100');
    }
  }

  setInfo(rows: [string, string][]) {
    this.info.replaceChildren(...rows.flatMap(([k, v]) => [h('dt', {}, k), h('dd', {}, v)]));
    this.info.hidden = false;
  }

  setMsg(html: string, kind: 'note' | 'warn' | 'tip' | 'ok') {
    this.msg.className = `fl-msg callout callout-${kind === 'ok' ? 'tip' : kind}`;
    this.msg.innerHTML = `${ICON[kind === 'ok' ? 'tip' : kind]}<div class="callout-body"><p>${html}</p></div>`;
    this.msg.hidden = false;
  }

  setNext(items: string[]) {
    this.next.innerHTML = items.map((s) => `<li>${s}</li>`).join('');
    this.next.hidden = false;
  }

  buttons(list: { label: string; primary?: boolean; onClick: () => void }[]) {
    this.foot.replaceChildren(...list.map((b) => {
      const el = h('button', { type: 'button', class: b.primary ? 'btn primary' : 'btn' }, b.label);
      el.addEventListener('click', b.onClick);
      return el;
    }));
    (this.foot.querySelector('.btn.primary') as HTMLElement | null)?.focus();
  }

  // esptool-js 的终端：write 接在当前行后面，writeLine 换行
  terminal = {
    clean: () => { /* esptool 建 loader 时会清屏；日志按每次安装由 open() 清，这里不清，免得丢掉前面的下载记录 */ },
    write: (s: string) => { this.lines[this.lines.length - 1] += s; this.flushLog(); },
    writeLine: (s: string) => { this.lines[this.lines.length - 1] += s; this.lines.push(''); this.flushLog(); },
  };

  private flushLog() {
    if (this.lines.length > 3000) this.lines.splice(0, this.lines.length - 3000);
    if (this.logQueued) return;
    this.logQueued = true;
    requestAnimationFrame(() => {
      this.logQueued = false;
      this.pre.textContent = this.lines.join('\n');
      if (this.log.open) this.pre.scrollTop = this.pre.scrollHeight;
    });
  }

  private async copyLog(btn: HTMLElement) {
    const text = this.lines.join('\n');
    let ok = false;
    try { await navigator.clipboard.writeText(text); ok = true; } catch { /* 下面兜底 */ }
    if (!ok) {
      const sel = getSelection();
      const r = document.createRange();
      r.selectNodeContents(this.pre);
      sel?.removeAllRanges();
      sel?.addRange(r);
      try { ok = document.execCommand('copy'); } catch { ok = false; }
    }
    btn.textContent = ok ? this.S.log.copied : this.S.log.copyFailed;
    setTimeout(() => { btn.textContent = this.S.log.copy; }, 2000);
  }

  close() {
    if (this.busy) return;
    this.el.close();
  }
}

// ---------------------------------------------------------------- 安装流程

class Flasher {
  dlg: Dialog;
  private running = false;
  private wake: WakeLockSentinel | null = null;
  private onLeave = (e: BeforeUnloadEvent) => { e.preventDefault(); e.returnValue = this.S.leave; return this.S.leave; };

  constructor(private S: S) {
    this.dlg = new Dialog(S);
  }

  /** 自己的日志另起一行（esptool 可能正写到一行的中间，如 Connecting...）。 */
  log(s: string) {
    const lines = this.dlg.lines;
    if (lines[lines.length - 1]) this.dlg.terminal.writeLine('');
    this.dlg.terminal.writeLine(s);
  }

  /** 按钮点击里直接调：选串口必须在用户手势里同步发起。 */
  start(mode: Mode) {
    if (this.running || !('serial' in navigator)) return;
    navigator.serial.requestPort({ filters: [{ usbVendorId: ESPRESSIF_VID }] }).then(
      (port) => this.run(mode, port),
      (e) => { if (e?.name !== 'NotFoundError') console.warn(e); },   // 弹窗里点了取消
    );
  }

  private async hold(on: boolean) {
    this.dlg.setBusy(on);
    if (on) {
      addEventListener('beforeunload', this.onLeave);
      try { this.wake = await navigator.wakeLock?.request('screen'); } catch { this.wake = null; }
    } else {
      removeEventListener('beforeunload', this.onLeave);
      try { await this.wake?.release(); } catch { /* 已经释放 */ }
      this.wake = null;
    }
  }

  private async run(mode: Mode, port: SerialPort) {
    const S = this.S, dlg = this.dlg;
    this.running = true;
    const steps: Step[] = mode === 'full' ? ['connect', 'download', 'erase', 'write', 'reset'] : ['connect', 'download', 'write', 'reset'];
    dlg.open(steps);
    dlg.setTitle(S.title.connect);
    dlg.setMsg(escHtml(S.run.keep), 'note');
    await this.hold(true);

    let phase: Step = 'connect';
    let transport: any = null;
    let lost = false;
    const fwP = loadFirmware(mode, (s) => this.log(s));
    fwP.catch(() => { /* 下面 await 时再处理 */ });

    try {
      // 1. 连接、认芯片
      dlg.step('connect', 'active');
      let esptool: typeof import('esptool-js');
      try { esptool = await import('esptool-js'); } catch (e) { throw new FlashError('load', {}, e); }
      transport = new esptool.Transport(port, false);
      transport.setDeviceLostCallback(() => { lost = true; this.log('device lost'); });
      const loader = new esptool.ESPLoader({ transport, baudrate: 921600, romBaudrate: 115200, terminal: dlg.terminal, debugLogging: false });
      let chipDesc: string;
      try {
        chipDesc = await loader.main('default_reset');
      } catch (e) {
        const t = errText(e);
        throw new FlashError(/open|InvalidState|NetworkError|in use|busy/i.test(t) && !/Failed to connect/i.test(t) ? 'busy' : 'connect', {}, e);
      }
      const chip = loader.chip?.CHIP_NAME ?? chipDesc;
      if (chip !== 'ESP32-S3') throw new FlashError('chip', { chip });
      let flashStr: string | undefined;
      try { flashStr = await loader.detectFlashSize(); } catch (e) { this.log(`detectFlashSize: ${errText(e)}`); }
      const have = flashStr ? loader.flashSizeBytes(flashStr as any) : -1;
      dlg.step('connect', 'done');

      // 2. 固件（与连接同时在下载）
      phase = 'download';
      dlg.step('download', 'active');
      const fw = await fwP;
      dlg.step('download', 'done');
      if (have > 0 && fw.need > have) throw new FlashError('flashSize', { have: mb(have), need: mb(fw.need) });

      // 3. 人确认
      await this.hold(false);
      dlg.setTitle(S.title.confirm);
      dlg.setInfo([
        [S.info.chip, chipDesc],
        [S.info.flash, have > 0 ? mb(have) : '?'],
        [S.info.version, fw.version],
        [S.info.mode, S.mode[mode]],
      ]);
      dlg.setMsg(mode === 'full' ? S.confirm.full : escHtml(S.confirm.update), mode === 'full' ? 'warn' : 'tip');
      const go = await new Promise<boolean>((resolve) => {
        dlg.buttons([
          { label: S.confirm.start, primary: true, onClick: () => resolve(true) },
          { label: S.confirm.cancel, onClick: () => resolve(false) },
        ]);
        dlg.el.addEventListener('close', () => resolve(false), { once: true });
      });
      if (!go) { dlg.close(); return; }

      // 4. 擦除、写入
      await this.hold(true);
      dlg.setTitle(S.title.run);
      dlg.info.hidden = true;
      dlg.buttons([]);
      dlg.setMsg(escHtml(S.run.keep), 'note');
      if (mode === 'full') {
        phase = 'erase';
        dlg.step('erase', 'active');
        dlg.setProgress(S.run.erasing, null);
        await loader.eraseFlash();
        dlg.step('erase', 'done');
      }
      phase = 'write';
      dlg.step('write', 'active');
      const total = fw.parts.reduce((n, p) => n + p.data.length, 0);
      const before = fw.parts.map((_, i) => fw.parts.slice(0, i).reduce((n, p) => n + p.data.length, 0));
      const label = (i: number) => {
        const key = PART_KEY[fw.parts[i].name];
        const part = key ? S.parts[key] : fmt(S.parts.other, { name: fw.parts[i].name });
        return fmt(S.run.writing, { part, i: i + 1, n: fw.parts.length });
      };
      dlg.setProgress(label(0), 0);
      await loader.writeFlash({
        fileArray: fw.parts.map((p) => ({ data: p.data, address: p.offset })),
        flashSize: 'keep', flashMode: 'keep', flashFreq: 'keep',
        eraseAll: false,
        compress: true,
        reportProgress: (i: number, written: number, size: number) => {
          dlg.setProgress(label(i), (before[i] + fw.parts[i].data.length * (size ? written / size : 0)) / total);
        },
        calculateMD5Hash: (image: Uint8Array) => md5(image),
      });
      dlg.step('write', 'done');

      // 5. 复位。按住 BOOT 进的下载模式复位后不一定自己进固件，所以完成页仍让人拔下重插
      phase = 'reset';
      dlg.step('reset', 'active');
      dlg.setProgress(S.run.resetting, 1);
      try { await loader.after('hard_reset'); } catch (e) { this.log(`reset: ${errText(e)}`); }
      dlg.step('reset', 'done');

      await this.hold(false);
      dlg.progress.hidden = true;
      dlg.setTitle(S.title.done);
      dlg.setMsg(escHtml(S.done.lead), 'ok');
      dlg.setNext([S.done.replug, mode === 'full' ? S.done.full : escHtml(S.done.update)]);
      dlg.next.querySelector('a')?.addEventListener('click', () => dlg.close());
      dlg.buttons([{ label: S.done.ok, primary: true, onClick: () => dlg.close() }]);
    } catch (e) {
      let err = e instanceof FlashError ? e : new FlashError(phase === 'erase' || phase === 'write' ? 'write' : 'unknown', {}, e);
      if (!(e instanceof FlashError) && phase === 'connect') err = new FlashError(lost ? 'connect' : 'unknown', {}, e);
      if (err.kind === 'connect' && (phase === 'erase' || phase === 'write')) err = new FlashError('write', {}, e);
      this.log(`[${phase}] ${errText(err.detail ?? err)}`);
      console.error(err.detail ?? err);
      dlg.step(phase, 'fail');
      await this.hold(false);
      dlg.progress.hidden = true;
      dlg.info.hidden = true;
      dlg.setTitle(S.title.error);
      dlg.setMsg(fmtHtml(S.error[err.kind], err.vars), 'warn');
      dlg.log.hidden = false;
      dlg.buttons([
        { label: S.error.retry, primary: true, onClick: () => { dlg.close(); this.start(mode); } },
        { label: S.close, onClick: () => dlg.close() },
      ]);
    } finally {
      try { await transport?.disconnect(); } catch { /* 设备已经复位或拔掉 */ }
      this.running = false;
      if (this.dlg.busy) await this.hold(false);
    }
  }
}

// ---------------------------------------------------------------- 入口

const blob = document.getElementById('flasher-i18n');
if (blob && 'serial' in navigator && window.isSecureContext) {
  const S = JSON.parse(blob.textContent || '{}') as S;
  const f = new Flasher(S);
  for (const btn of document.querySelectorAll<HTMLButtonElement>('[data-flash]')) {
    const mode = btn.dataset.flash === 'update' ? 'update' : 'full';
    btn.disabled = false;
    btn.addEventListener('click', () => f.start(mode));
  }
}
