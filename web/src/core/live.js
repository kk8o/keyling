// 运行状态条：读 GET /v1/monitor（store 每秒轮询），宏在跑时显示名字、模式、进度与停止按钮。
import { html, Icon, errText } from './ui.js';
import { useStore, toast } from './store.js';
import { player } from './macros.js';
import { L } from './i18n.js';

export function running(mon) {
  return mon && mon.visible && mon.status && mon.status.state === 'running';
}

export function modePill(mode) {
  if (!mode) return null;
  return /loop|循环/i.test(mode) ? html`<span class="pill loop">${L('循环', 'Loop')}</span>` : html`<span class="pill once">${mode === 'once' ? L('单次', 'Once') : mode}</span>`;
}

export function Live() {
  const { mon } = useStore();
  if (!mon || !mon.visible || !mon.status) return null;
  const st = mon.status, run = st.state === 'running';
  if (!run && st.state !== 'stopped' && st.state !== 'error') return null;
  const stop = () => player({ cmd: 'stop' }).catch(e => toast(errText(e), 'err'));
  const p = typeof st.progress === 'number' ? st.progress : null;
  return html`<div class=${'live' + (run ? '' : ' stopped')}><${Icon} n=${run ? 'play' : 'stop'} cls=${run ? 'ok' : 'err'} />
    <div class="grow"><div class="row"><b class="ell">${st.name || st.title || L('运行中', 'Running')}</b>${modePill(st.mode)}
      <span class="dim ell">${[st.line1, st.line2].filter(Boolean).join(' · ')}</span></div>
      ${p != null && html`<div class="bar" style="margin-top:8px"><i style=${`width:${p}%`} /></div>`}</div>
    ${run && mon.owner === 'app' && html`<button class="btn sm ghost" onClick=${stop}><${Icon} n="stop" />${L('停止', 'Stop')}</button>`}</div>`;
}
