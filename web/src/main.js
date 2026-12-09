// 设备网页入口：外框（顶栏 / 窄屏底部导航）、按 #/页面 路由、页面按需加载、配对弹层、提示条、语言切换。
import './core/tokens.css';
import './core/base.css';
import { render } from 'preact';
import { useEffect, useState } from 'preact/hooks';
import { html, Icon, Sheet, errText } from './core/ui.js';
import { S, set, useStore, startPolling, refreshNow, toast, setLang, switchUsb } from './core/store.js';
import * as api from './core/api.js';
import { L } from './core/i18n.js';

// 第 1 项是标题（渲染时取，跟语言变）
const PAGES = {
  home: [() => L('首页', 'Home'), 'home', () => import('./pages/home.js')],
  macros: [() => L('宏', 'Macros'), 'macro', () => import('./pages/macros.js')],
  api: [() => L('接口', 'API'), 'api', () => import('./pages/api.js')],
  settings: [() => L('设置', 'Settings'), 'set', () => import('./pages/settings.js')],
  guide: [() => L('说明', 'Help'), 'guide', () => import('./pages/guide.js')],
  edit: [() => L('编辑宏', 'Edit macro'), 'macro', () => import('./pages/edit.js'), 'macros'],   // 第 4 项：不进导航，高亮「宏」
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
            api.setKey(p.key); set({ paired: true }); refreshNow(); toast(L('已配对', 'Paired')); onClose(); return;
          }
          if (p.state === 'denied' || p.state === 'expired') { setSt({ phase: p.state }); return; }
          t = setTimeout(poll, 1000);
        };
        poll();
      } catch (e) {
        setSt({ phase: 'error', msg: e.code === 'busy' ? L('设备上已经有一个配对请求在等，稍后再试', 'Another pairing request is already waiting on the device. Try again shortly.') : errText(e) });
      }
    })();
    return () => { dead = true; clearTimeout(t); };
  }, []);
  const body = {
    start: html`<p class="dim">${L('正在请求…', 'Requesting…')}</p>`,
    wait: html`<p class="dim" style="font-size:14px">${L(html`设备屏幕上会弹出同样的数字，看一眼一致就<b style="color:var(--t1)">单击 BOOT</b> 允许；双击拒绝。`,
        html`The same number appears on the device screen. If it matches, <b style="color:var(--t1)">click BOOT</b> to allow; double-click to deny.`)}</p>
      <div class="big-num">${st.code}</div><div class="bar" style="margin:16px 0 6px"><i style=${`width:${(st.left / st.total) * 100}%`} /></div>
      <div class="row faint" style="font-size:12px"><span class="grow">${L('等待确认…', 'Waiting for confirmation…')}</span><span>${L(`还剩 ${st.left} 秒`, `${st.left} s left`)}</span></div>`,
    denied: html`<p class="err">${L('设备上拒绝了这次配对。', 'Pairing was denied on the device.')}</p>`,
    expired: html`<p class="warn">${L('30 秒内没有确认，已作废，可以再试一次。', 'Not confirmed within 30 seconds. The request expired; you can try again.')}</p>`,
    error: html`<p class="err">${st.msg}</p>`,
  }[st.phase];
  return html`<${Sheet} onClose=${onClose}><div class="row"><${Icon} n="key" /><h2>${L('配对这个浏览器', 'Pair this browser')}</h2></div>${body}
    <button class="btn ghost" style="width:100%;margin-top:16px" onClick=${onClose}>${st.phase === 'wait' || st.phase === 'start' ? L('取消', 'Cancel') : L('关闭', 'Close')}</button><//>`;
}

// 顶栏右边的 USB 模式：键盘 / 手柄两个图标，亮的是现在的模式；点另一个确认后 POST /v1/usb 切换（设备重启约 5 秒）。
// 没配对时先配对；正在发键时设备回 409 busy（errText 说清楚）。设置页「USB 模式」卡片是同一件事
function UsbToggle({ pair }) {
  const s = useStore();
  const [ask, setAsk] = useState(null);
  const cur = s.info?.hid?.usb;
  if (!cur || s.info?.mode === 'rescue') return null;
  const pick = mode => {
    if (mode === cur) return;
    if (!s.paired) { toast(L('先配对，才能切换 USB 模式', 'Pair first to switch the USB mode')); pair(); return; }
    setAsk(mode);
  };
  const go = () => {
    const mode = ask;
    setAsk(null);
    switchUsb(mode).catch(e => toast(errText(e), 'err'));   // 切换期间整页盖一层 UsbSwitching，不会重复点
  };
  const btn = (mode, ic, t) => html`<button class=${'usbm' + (mode === cur ? ' on' : '')} title=${t} aria-pressed=${mode === cur} disabled=${!!s.usbSwitch}
      onClick=${() => pick(mode)}><${Icon} n=${ic} /></button>`;
  return html`<span class="usbsw" role="group" aria-label=${L('USB 模式', 'USB mode')}>
      ${btn('hid', 'kbd', cur === 'hid' ? L('现在是键盘鼠标模式', 'Keyboard and mouse mode (current)') : L('切到键盘鼠标模式', 'Switch to keyboard and mouse mode'))}
      ${btn('xinput', 'pad', cur === 'xinput' ? L('现在是手柄模式（XInput）', 'Gamepad mode, XInput (current)') : L('切到手柄模式（XInput）', 'Switch to gamepad mode (XInput)'))}</span>
    ${ask && html`<${Sheet} onClose=${() => setAsk(null)}><h2>${ask === 'xinput' ? L('切到手柄模式？', 'Switch to gamepad mode?') : L('切回键盘鼠标？', 'Switch back to keyboard and mouse?')}</h2>
      <p class="dim" style="font-size:14px">${ask === 'xinput'
        ? L('设备重启约 5 秒后，电脑只认到一个 XInput 手柄（与 Xbox 360 手柄兼容），没有键盘鼠标；只显示、只能跑手柄宏。断电也保持，随时点这里切回。',
          'The device restarts (about 5 s) and the computer then sees only an XInput gamepad (Xbox 360 controller compatible): no keyboard or mouse, and only gamepad macros are shown and run. It stays this way after power-off; click here to switch back.')
        : L('设备重启约 5 秒后，电脑认到的是键盘鼠标，手柄消失；只显示、只能跑键盘宏。', 'The device restarts (about 5 s) and the computer sees a keyboard and mouse again; the gamepad goes away, and only keyboard macros are shown and run.')}</p>
      <div class="row" style="justify-content:flex-end;margin-top:8px"><button class="btn ghost" onClick=${() => setAsk(null)}>${L('取消', 'Cancel')}</button>
        <button class="btn" onClick=${go}>${L('切换并重启', 'Switch and restart')}</button></div><//>`}`;
}

// 正在切 USB 模式：盖住整页（点不到别的，也关不掉），说清在做什么、过了几秒；设备回来、模式对上了由 store 收起。
// 比平时久很多（设备没回来、换了地址）给一个「不等了」
function UsbSwitching() {
  const s = useStore();
  const [now, setNow] = useState(Date.now());
  useEffect(() => { const t = setInterval(() => setNow(Date.now()), 500); return () => clearInterval(t); }, []);
  const sw = s.usbSwitch, pad = sw.to === 'xinput', secs = Math.max(0, Math.floor((now - sw.at) / 1000)), late = secs >= 20;
  return html`<div class="scrim" style="z-index:60" role="alertdialog" aria-live="polite"><div class="card sheet" style="text-align:center">
    <div class="spin"></div>
    <h2>${pad ? L('正在切到手柄模式', 'Switching to gamepad mode') : L('正在切回键盘鼠标模式', 'Switching back to keyboard and mouse mode')}</h2>
    <p class="dim" style="font-size:14px">${L(`设备正在重启，一般约 5 秒。好了这里会自己收起，不用再点。已经 ${secs} 秒`,
      `The device is restarting, usually about 5 seconds. This closes by itself when it is back; no need to click again. ${secs} s so far`)}</p>
    ${late && html`<p class="warn" style="font-size:13px">${L('比平时久：设备可能还没连上 Wi-Fi，或者换了 IP 地址（看设备屏幕上的地址）。',
        'Taking longer than usual: the device may not be back on Wi-Fi yet, or its IP address changed (check the address on the device screen).')}</p>
      <button class="btn ghost" onClick=${() => set({ usbSwitch: null })}>${L('不等了', 'Stop waiting')}</button>`}</div></div>`;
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
  useEffect(() => { document.title = `${s.info?.id || L('键灵', 'Keyling')} · ${PAGES[page][0]()}`; }, [page, s.info?.id, s.lang]);
  // 换语言：已配对时设备屏幕一起换；没配对只换网页。都记在这个浏览器里。
  const switchLang = async () => {
    const r = await setLang(s.lang === 'en' ? 'zh' : 'en');
    if (r === 'both') toast(L('网页与设备屏幕已换成中文', 'Web app and device screen switched to English'));
    else if (r === 'web') toast(L('网页已换成中文；配对后切换会同时换设备屏幕', 'Switched to English. After pairing, switching also changes the device screen'));
    else toast(L('网页已换成中文，设备屏幕没换：', 'Web app switched; the device screen did not: ') + errText(r), 'err');
  };
  const navOn = PAGES[page][3] || page;
  const nav = Object.entries(PAGES).filter(([, p]) => !p[3]).map(([k, [t, ic]]) => html`<a href=${'#/' + k} class=${k === navOn ? 'on' : ''}><${Icon} n=${ic} /><span>${t()}</span></a>`);
  // 语言按钮写另一种语言的名字（同官网）；title 说明会不会连设备屏幕一起换
  const langBtn = html`<button class="btn sm ghost lang" lang=${s.lang === 'en' ? 'zh-CN' : 'en'} onClick=${switchLang}
      title=${s.paired ? L('网页与设备屏幕一起换成英文', 'Switch the web app and device screen to Chinese') : L('换成英文（配对后会同时换设备屏幕）', 'Switch to Chinese (after pairing, also switches the device screen)')}>
      <${Icon} n="globe" /><span>${s.lang === 'en' ? '中文' : 'English'}</span></button>`;
  return html`<div class="top"><a class="brand" href="#/home" style="color:var(--t1)"><div class="logo"></div>${s.info?.id || L('键灵', 'Keyling')}</a>
      <nav class="nav">${nav}</nav>
      <div class="right">${s.online && html`<${UsbToggle} pair=${() => setPairing(true)} />`}${langBtn}${!s.online ? html`<span class="dot off"></span><span class="faint" style="font-size:13px">${L('离线', 'Offline')}</span>`
        : s.paired ? html`<span class="dot"></span><span class="dim" style="font-size:13px">${L('已配对', 'Paired')}</span>`
        : html`<button class="btn sm" onClick=${() => setPairing(true)}><${Icon} n="key" />${L('配对', 'Pair')}</button>`}</div></div>
    <main>${Comp ? html`<${Comp} pair=${() => setPairing(true)} />` : html`<div class="empty">${L('加载中…', 'Loading…')}</div>`}</main>
    ${pairing && html`<${Pair} onClose=${() => setPairing(false)} />`}
    ${s.usbSwitch && html`<${UsbSwitching} />`}
    ${s.toast && html`<div class="toast ${s.toast.kind}">${s.toast.text}</div>`}`;
}

startPolling();
render(html`<${App} />`, document.getElementById('app'));
