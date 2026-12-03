// 共用组件（Preact + htm）。样式在 base.css。
import { h } from 'preact';
import { useEffect, useRef, useState } from 'preact/hooks';
import htm from 'htm';
import { L } from './i18n.js';

export const html = htm.bind(h);

export const Icon = ({ n, cls = '' }) => html`<svg class=${'icon ' + cls}><use href=${'#i-' + n} /></svg>`;

export const Mode = ({ m }) => m === 'loop' ? html`<span class="pill loop">${L('循环', 'Loop')}</span>` : html`<span class="pill once">${L('单次', 'Once')}</span>`;

// 取值时按当前语言（getter），用法照旧 AUTHOR[key]
export const AUTHOR = { get blocks() { return L('积木', 'Blocks'); }, agent: 'Agent', get hand() { return L('手写', 'Handwritten'); } };

/** 复制到剪贴板：http 不是安全上下文，navigator.clipboard 可能没有，用 textarea 兜底 */
export async function copyText(t) {
  try { if (navigator.clipboard && window.isSecureContext) { await navigator.clipboard.writeText(t); return true; } } catch {}
  const ta = document.createElement('textarea');
  ta.value = t; ta.style.position = 'fixed'; ta.style.opacity = '0';
  document.body.appendChild(ta); ta.select();
  let ok = false;
  try { ok = document.execCommand('copy'); } catch {}
  ta.remove();
  return ok;
}

/** 下载一个文本文件（导出宏） */
export function download(name, text, type = 'application/json') {
  const a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob([text], { type }));
  a.download = name; a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}

/** 弹层：点遮罩或 Esc 关 */
export function Sheet({ onClose, children, center }) {
  useEffect(() => {
    const k = e => e.key === 'Escape' && onClose && onClose();
    addEventListener('keydown', k); return () => removeEventListener('keydown', k);
  }, [onClose]);
  return html`<div class="scrim" onClick=${e => e.target === e.currentTarget && onClose && onClose()}>
    <div class="card sheet" style=${center ? 'text-align:center' : ''}>${children}</div></div>`;
}

/** 「⋯」菜单：items = [{icon,text,onClick,danger,disabled}] | 'hr' */
export function More({ items }) {
  const [open, setOpen] = useState(false);
  const ref = useRef();
  useEffect(() => {
    if (!open) return;
    const f = e => ref.current && !ref.current.contains(e.target) && setOpen(false);
    document.addEventListener('pointerdown', f); return () => document.removeEventListener('pointerdown', f);
  }, [open]);
  return html`<span class="rel" ref=${ref}><button class="btn sm ghost icon-only" title=${L('更多', 'More')} onClick=${() => setOpen(!open)}><${Icon} n="more" /></button>
    ${open && html`<div class="menu">${items.map(it => it === 'hr' ? html`<hr />` : html`<button class=${it.danger ? 'err' : ''} disabled=${!!it.disabled}
      onClick=${() => { setOpen(false); it.onClick(); }}>${it.icon && html`<${Icon} n=${it.icon} />`}${it.text}</button>
      ${it.disabled && typeof it.disabled === 'string' && html`<div class="why">${it.disabled}</div>`}`)}</div>`}</span>`;
}

export const kb = n => n == null ? '—' : n < 1024 ? `${n} B` : n < 1048576 ? `${(n / 1024).toFixed(1)} KB` : n < 1073741824 ? `${(n / 1048576).toFixed(1)} MB` : `${(n / 1073741824).toFixed(2)} GB`;
export function uptime(ms) {
  const s = Math.floor((ms || 0) / 1000), d = Math.floor(s / 86400), hh = Math.floor(s % 86400 / 3600), mm = Math.floor(s % 3600 / 60);
  return d ? L(`${d} 天 ${hh} 小时`, `${d} d ${hh} h`) : hh ? L(`${hh} 小时 ${mm} 分`, `${hh} h ${mm} min`) : L(`${mm} 分`, `${mm} min`);
}

/** 常见错误码转成当前语言的说明；没覆盖的照显示设备回的 message */
export function errText(e) {
  const M = {
    no_key: () => L('这个浏览器还没配对', "This browser isn't paired"),
    unreachable: () => L('连不上设备', "Can't reach the device"),
    no_app_running: () => L('宏播放器没在运行', "The macro player isn't running"),
    not_found: () => L('没找到', 'Not found'),
    hid_locked: () => L('HID 没解锁', "HID isn't armed"),
    busy: () => L('设备忙，稍后再试', 'Device is busy. Try again shortly.'),
    no_card: () => L('没插 TF 卡', 'No microSD card'),
    bad_mac: () => L('配对密钥不对，请重新配对', 'Pairing key mismatch. Pair again.'),
    unpaired: () => L('设备上没有配对（重刷过固件？），请重新配对', 'The device has no pairing (reflashed?). Pair again.'),
    bad_response: () => L('设备的回复不对', 'Unexpected response from the device'),
  };
  const f = e && M[e.code];
  return f ? f() : (e && (e.message || e.code)) || String(e);
}
