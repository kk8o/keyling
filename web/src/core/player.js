// 宏播放器没在跑时的提示条：单击 BOOT 不会跑宏。给「启动」和「开机自动启动」两个按钮（首页、宏列表共用）。
import { html, Icon, errText } from './ui.js';
import { useStore, playerState, set, toast } from './store.js';
import * as api from './api.js';
import { PLAYER } from './macros.js';

async function refresh() { set({ apps: await api.getJSON('/v1/apps').catch(() => null) }); }

export function bootPill(on) {
  return on ? html`<span class="pill boot">BOOT</span>`
    : html`<span class="pill ghost" title="宏播放器没在运行，单击 BOOT 不会跑宏">BOOT 未生效</span>`;
}

export function PlayerNote({ style = '' }) {
  const { apps } = useStore();
  const st = playerState(apps);
  if (!st) return null;
  if (st === 'running') {
    if (apps.auto === PLAYER) return null;
    const auto = () => api.postJSON('/v1/apps/auto', { id: PLAYER }).then(refresh).then(() => toast('以后开机自动启动宏播放器'), e => toast(errText(e), 'err'));
    return html`<div class="row faint" style=${'font-size:12px;' + style}><span class="grow">宏播放器现在在运行，但没设开机启动：设备重启后单击 BOOT 不会跑宏。</span>
      <button class="link" onClick=${auto}>开机自动启动</button></div>`;
  }
  if (st === 'error') {
    const restart = () => api.appStart(PLAYER).then(refresh).then(() => toast('宏播放器已重启'), e => toast(errText(e), 'err'));
    return html`<div class="note" style=${style + ';border-color:color-mix(in srgb,var(--red) 40%,transparent)'}><${Icon} n="macro" cls="err" />
      <span class="grow">宏播放器出错停了，单击 BOOT 和网页上的操作都不生效：<code>${apps.error || '未知错误'}</code></span>
      <button class="btn sm" onClick=${restart}>重启宏播放器</button></div>`;
  }
  if (st === 'missing') return html`<div class="note" style=${style}><${Icon} n="macro" cls="warn" />
    <span class="grow">设备上没装宏播放器，单击 BOOT 不会跑宏。用命令行 <code>stick push apps/macro</code> 装上。</span></div>`;
  const start = () => api.appStart(PLAYER).then(refresh).then(() => toast('宏播放器已启动'), e => toast(errText(e), 'err'));
  const auto = () => api.postJSON('/v1/apps/auto', { id: PLAYER }).then(() => api.appStart(PLAYER)).then(refresh)
    .then(() => toast('宏播放器已启动，以后开机自动启动'), e => toast(errText(e), 'err'));
  return html`<div class="note" style=${style}><${Icon} n="macro" cls="warn" />
    <span class="grow">宏播放器没在运行${apps.running ? `（现在跑的是 ${apps.running}）` : ''}，单击 BOOT 不会跑宏。</span>
    <button class="btn sm ghost" onClick=${start}>启动</button>
    ${apps.auto !== PLAYER && html`<button class="btn sm" onClick=${auto}>开机自动启动</button>`}</div>`;
}
