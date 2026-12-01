// 设备网页入口：外框（顶栏 / 窄屏底部导航）、按 #/页面 路由、页面按需加载、配对弹层、提示条。
import './core/tokens.css';
import './core/base.css';
import { render } from 'preact';
import { useEffect, useState } from 'preact/hooks';
import { html, Icon, Sheet, errText } from './core/ui.js';
import { S, set, useStore, startPolling, refreshNow, toast } from './core/store.js';
import * as api from './core/api.js';

const PAGES = {
  home: ['首页', 'home', () => import('./pages/home.js')],
  macros: ['宏', 'macro', () => import('./pages/macros.js')],
  api: ['接口', 'api', () => import('./pages/api.js')],
  settings: ['设置', 'set', () => import('./pages/settings.js')],
  guide: ['说明', 'guide', () => import('./pages/guide.js')],
  edit: ['编辑宏', 'macro', () => import('./pages/edit.js'), 'macros'],   // 第 4 项：不进导航，高亮「宏」
};
const route = () => { const k = (location.hash.match(/^#\/(\w+)/) || [])[1]; return PAGES[k] ? k : 'home'; };

/** 配对：发请求 → 显示数字 → 轮询到允许 / 拒绝 / 过期 */
function Pair({ onClose }) {
  const [st, setSt] = useState({ phase: 'start' });
  useEffect(() => {
    let dead = false, t;
    (async () => {
      try {
        const r = await api.pairStart(api.clientName());
        const until = Date.now() + r.expires_s * 1000;
        const poll = async () => {
          if (dead) return;
          const left = Math.max(0, Math.round((until - Date.now()) / 1000));
          setSt({ phase: 'wait', code: r.code, left, total: r.expires_s });
          const p = await api.pairPoll(r.id).catch(() => ({ state: 'waiting' }));
          if (p.state === 'approved' && p.key) {
            api.setKey(p.key); set({ paired: true }); refreshNow(); toast('已配对'); onClose(); return;
          }
          if (p.state === 'denied' || p.state === 'expired') { setSt({ phase: p.state }); return; }
          t = setTimeout(poll, 1000);
        };
        poll();
      } catch (e) {
        setSt({ phase: 'error', msg: e.code === 'busy' ? '设备上已经有一个配对请求在等，稍后再试' : errText(e) });
      }
    })();
    return () => { dead = true; clearTimeout(t); };
  }, []);
  const body = {
    start: html`<p class="dim">正在请求…</p>`,
    wait: html`<p class="dim" style="font-size:14px">设备屏幕上会弹出同样的数字，看一眼一致就<b style="color:var(--t1)">单击 BOOT</b> 允许；双击拒绝。</p>
      <div class="big-num">${st.code}</div><div class="bar" style="margin:16px 0 6px"><i style=${`width:${(st.left / st.total) * 100}%`} /></div>
      <div class="row faint" style="font-size:12px"><span class="grow">等待确认…</span><span>还剩 ${st.left} 秒</span></div>`,
    denied: html`<p class="err">设备上拒绝了这次配对。</p>`,
    expired: html`<p class="warn">30 秒内没有确认，已作废，可以再试一次。</p>`,
    error: html`<p class="err">${st.msg}</p>`,
  }[st.phase];
  return html`<${Sheet} onClose=${onClose}><div class="row"><${Icon} n="key" /><h2>配对这个浏览器</h2></div>${body}
    <button class="btn ghost" style="width:100%;margin-top:16px" onClick=${onClose}>${st.phase === 'wait' || st.phase === 'start' ? '取消' : '关闭'}</button><//>`;
}

function App() {
  const s = useStore();
  const [page, setPage] = useState(route());
  const [Comp, setComp] = useState(null);
  const [pairing, setPairing] = useState(false);
  useEffect(() => { const f = () => setPage(route()); addEventListener('hashchange', f); return () => removeEventListener('hashchange', f); }, []);
  useEffect(() => {
    let ok = true;
    setComp(null);
    scrollTo(0, 0);   // 换页从顶上看
    PAGES[page][2]().then(m => ok && setComp(() => m.default));
    return () => { ok = false; };
  }, [page]);
  useEffect(() => { document.title = `${s.info?.id || '键灵'} · ${PAGES[page][0]}`; }, [page, s.info?.id]);
  const navOn = PAGES[page][3] || page;
  const nav = Object.entries(PAGES).filter(([, p]) => !p[3]).map(([k, [t, ic]]) => html`<a href=${'#/' + k} class=${k === navOn ? 'on' : ''}><${Icon} n=${ic} /><span>${t}</span></a>`);
  return html`<div class="top"><a class="brand" href="#/home" style="color:var(--t1)"><div class="logo"></div>${s.info?.id || '键灵'}</a>
      <nav class="nav">${nav}</nav>
      <div class="right">${!s.online ? html`<span class="dot off"></span><span class="faint" style="font-size:13px">离线</span>`
        : s.paired ? html`<span class="dot"></span><span class="dim" style="font-size:13px">已配对</span>`
        : html`<button class="btn sm" onClick=${() => setPairing(true)}><${Icon} n="key" />配对</button>`}</div></div>
    <main>${Comp ? html`<${Comp} pair=${() => setPairing(true)} />` : html`<div class="empty">加载中…</div>`}</main>
    ${pairing && html`<${Pair} onClose=${() => setPairing(false)} />`}
    ${s.toast && html`<div class="toast ${s.toast.kind}">${s.toast.text}</div>`}`;
}

startPolling();
render(html`<${App} />`, document.getElementById('app'));
