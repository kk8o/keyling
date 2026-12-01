// 试运行倒数（宏列表与编辑器共用）：倒数 3 秒，期间可取消；结束调 onDone。
import { useEffect, useState } from 'preact/hooks';
import { html, Sheet } from './ui.js';
import { L } from './i18n.js';

export function Countdown({ name, onDone, onClose }) {
  const [n, setN] = useState(3);
  useEffect(() => {
    if (n === 0) { onDone(); return; }
    const t = setTimeout(() => setN(n - 1), 1000);
    return () => clearTimeout(t);
  }, [n]);
  return html`<${Sheet} center onClose=${onClose}><div class="dim">${L(`试运行「${name}」`, `Test run “${name}”`)}</div>
    <div class="count" style="margin:14px 0">${n}</div><b>${L('现在切到要操作的窗口', 'Switch to the target window now')}</b>
    <p class="dim" style="font-size:13px">${L(html`倒数结束后开始按键；按 BOOT 立即停止。<br />按键会打进当前在前台的窗口，包括这个浏览器。`,
      html`Keys start when the countdown ends; press BOOT to stop at once.<br />Keys go to the foreground window, including this browser.`)}</p>
    <button class="btn ghost" style="width:100%;margin-top:8px" onClick=${onClose}>${L('取消', 'Cancel')}</button><//>`;
}
