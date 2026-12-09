// 设置页：记住的 Wi-Fi（忘记、添加）、宏播放器开机自启、这个浏览器的配对、USB 模式（键盘鼠标 / 手柄）、屏幕（亮度、调暗、关屏）、时区、设备与固件（找设备、重启）。
// 网页与设备屏幕的语言在顶栏切换（main.js），这里不重复。
import { useEffect, useState } from 'preact/hooks';
import { html, Icon, Sheet, errText, kb, uptime } from '../core/ui.js';
import { useStore, set, toast } from '../core/store.js';
import { L } from '../core/i18n.js';
import * as api from '../core/api.js';

// 常用时区：IANA → POSIX TZ（设备只认 POSIX 串；表外的用命令行 stick tz，它从 tzdata 取）
const TZ = {
  'Australia/Sydney': 'AEST-10AEDT,M10.1.0,M4.1.0/3', 'Australia/Melbourne': 'AEST-10AEDT,M10.1.0,M4.1.0/3',
  'Australia/Hobart': 'AEST-10AEDT,M10.1.0,M4.1.0/3', 'Australia/Brisbane': 'AEST-10',
  'Australia/Adelaide': 'ACST-9:30ACDT,M10.1.0,M4.1.0/3', 'Australia/Darwin': 'ACST-9:30', 'Australia/Perth': 'AWST-8',
  'Pacific/Auckland': 'NZST-12NZDT,M9.5.0,M4.1.0/3', 'Asia/Shanghai': 'CST-8', 'Asia/Hong_Kong': 'HKT-8',
  'Asia/Taipei': 'CST-8', 'Asia/Singapore': '<+08>-8', 'Asia/Tokyo': 'JST-9', 'Asia/Seoul': 'KST-9',
  'Europe/London': 'GMT0BST,M3.5.0/1,M10.5.0', 'Europe/Berlin': 'CET-1CEST,M3.5.0,M10.5.0/3',
  'Europe/Paris': 'CET-1CEST,M3.5.0,M10.5.0/3', 'America/New_York': 'EST5EDT,M3.2.0,M11.1.0',
  'America/Chicago': 'CST6CDT,M3.2.0,M11.1.0', 'America/Denver': 'MST7MDT,M3.2.0,M11.1.0',
  'America/Los_Angeles': 'PST8PDT,M3.2.0,M11.1.0', 'UTC': 'UTC0',
};

function Confirm({ title, text, ok, danger = true, onOk, onClose }) {
  return html`<${Sheet} onClose=${onClose}><h2>${title}</h2><p class="dim" style="font-size:14px">${text}</p>
    <div class="row" style="justify-content:flex-end;margin-top:8px"><button class="btn ghost" onClick=${onClose}>${L('取消', 'Cancel')}</button>
    <button class=${'btn' + (danger ? ' danger' : '')} onClick=${() => { onClose(); onOk(); }}>${ok}</button></div><//>`;
}

function Wifi({ setDlg }) {
  const [w, setW] = useState(null);
  const [add, setAdd] = useState(false);
  const [ssid, setSsid] = useState('');
  const [pw, setPw] = useState('');
  const load = () => api.getJSON('/v1/wifi').then(setW, e => toast(errText(e), 'err'));
  useEffect(load, []);
  const when = t => t ? new Date(t * 1000).toLocaleString(L('zh-CN', 'en-GB'), { month: L('2-digit', 'short'), day: '2-digit', hour: '2-digit', minute: '2-digit' }) : '—';
  const forget = n => setDlg({ title: L(`忘记「${n}」？`, `Forget “${n}”?`), ok: L('忘记', 'Forget'),
    text: n === w.current ? L('现在连着的就是它：先连着，掉线后不会再自动连回来。', 'This is the current network. The device stays connected for now but won’t reconnect after it drops.')
      : L('之后在它附近不会自动连上，要重新配网。', 'The device won’t join it automatically again. You’ll need Wi-Fi setup to reconnect.'),
    onOk: () => api.postJSON('/v1/wifi/forget', { ssid: n }).then(() => { toast(L('已忘记', 'Forgotten')); load(); }, e => toast(errText(e), 'err')) });
  const submit = () => {
    if (!ssid.trim()) return toast(L('请输入网络名称', 'Enter a network name'), 'err');
    if (pw && (pw.length < 8 || pw.length > 64)) return toast(L('密码要 8–64 位（开放网络留空）', 'Password must be 8–64 characters. Leave empty for open networks.'), 'err');
    setDlg({ title: L(`换到「${ssid.trim()}」？`, `Switch to “${ssid.trim()}”?`), ok: L('连接', 'Connect'), danger: false,
      text: L('设备会断开现在的网络去连它，这个网页会断开。连上后用新地址打开（屏幕上有 IP）；连不上设备会回到记住的网络。设备只支持 2.4 GHz。',
        'The device leaves the current network to join this one, and this page will disconnect. Once connected, open the new address shown on the screen. If it fails, the device returns to a saved network. 2.4 GHz only.'),
      onOk: () => api.postJSON('/v1/wifi', { ssid: ssid.trim(), pass: pw }).then(() => { toast(L('已提交，设备正在换网络', 'Sent. The device is switching networks.')); setAdd(false); setPw(''); },
        e => toast(errText(e), 'err')) });
  };
  return html`<div class="card"><div class="row"><${Icon} n="wifi" /><h2 class="grow">Wi-Fi</h2>
      <button class="btn sm ghost" onClick=${() => setAdd(!add)}><${Icon} n="plus" />${L('添加网络', 'Add network')}</button></div>
    <p class="dim" style="font-size:13px;margin:6px 0 0">${L(`设备最多记住 ${w?.max || 3} 个网络，换地方时自动连上记住过的。`,
      `The device saves up to ${w?.max || 3} networks and joins a saved one automatically when in range.`)}</p>
    ${!w ? html`<div class="empty">${L('读取中…', 'Loading…')}</div>` : html`<div class="list" style="margin-top:12px">
      ${w.networks.length ? w.networks.map(n => html`<div class=${'item' + (n.ssid === w.current ? ' cur' : '')}>
        <div class="grow"><div class="row"><b class="ell">${n.ssid}</b>${n.ssid === w.current && html`<span class="tag ok">${L('连着', 'Connected')}</span>`}</div>
          <div class="meta">${L('上次连上', 'Last connected')} ${when(n.last_ok)}${n.channel ? L(` · 信道 ${n.channel}`, ` · Channel ${n.channel}`) : ''}</div></div>
        <button class="btn sm ghost" onClick=${() => forget(n.ssid)}>${L('忘记', 'Forget')}</button></div>`)
        : html`<div class="empty">${L('没有记住的网络', 'No saved networks')}</div>`}</div>`}
    ${add && html`<div style="margin-top:12px"><div class="field"><label>${L('网络名称', 'Network name')}</label><input value=${ssid} maxlength="32" onInput=${e => setSsid(e.target.value)} /></div>
      <div class="field"><label>${L('密码（开放网络留空）', 'Password (empty for open networks)')}</label><input type="password" value=${pw} maxlength="64" onInput=${e => setPw(e.target.value)} /></div>
      <div class="row" style="margin-top:12px"><button class="btn sm" onClick=${submit}>${L('连接', 'Connect')}</button><button class="btn sm ghost" onClick=${() => setAdd(false)}>${L('取消', 'Cancel')}</button></div></div>`}
  </div>`;
}

function Player() {
  const [apps, setApps] = useState(null);
  const load = () => api.getJSON('/v1/apps').then(setApps, e => toast(errText(e), 'err'));
  useEffect(load, []);
  const has = apps?.apps?.some(a => a.id === 'macro');
  const on = apps?.auto === 'macro';
  const toggle = () => api.postJSON('/v1/apps/auto', { id: on ? null : 'macro' })
    .then(() => { toast(on ? L('已取消开机启动', 'Start on boot turned off') : L('开机自动启动宏播放器', 'Macro player will start on boot')); load(); }, e => toast(errText(e), 'err'));
  const running = !apps ? '' : apps.running === 'macro' ? L('现在在运行。', 'Running now.')
    : apps.running ? L(`现在在跑的是 ${apps.running}。`, `Currently running: ${apps.running}.`) : '';
  return html`<div class="card"><div class="row"><${Icon} n="macro" /><h2 class="grow">${L('宏播放器', 'Macro player')}</h2>
      ${has && html`<button class=${'switch' + (on ? ' on' : '')} title=${L('开机启动', 'Start on boot')} onClick=${toggle} />`}</div>
    <p class="dim" style="font-size:13px;margin:6px 0 0">${!apps ? L('读取中…', 'Loading…')
      : !has ? L('设备上还没装宏播放器：stick push apps/macro。', 'The macro player isn’t installed. Run stick push apps/macro.')
      : on ? L(`开机自动启动：开。设备一通电，单击 BOOT 就能运行当前宏。${running}`, `Start on boot: on. Once powered, click BOOT to run the current macro. ${running}`)
      : L(`开机自动启动：关。${running}`, `Start on boot: off. ${running}`)}</p></div>`;
}

function Pairing() {
  const s = useStore();
  const [ask, setAsk] = useState(false);
  return html`<div class="card"><div class="row"><${Icon} n="key" /><h2 class="grow">${L('配对', 'Pairing')}</h2>
      ${s.paired && html`<button class="btn sm ghost" onClick=${() => setAsk(true)}>${L('取消这个浏览器的配对', 'Unpair this browser')}</button>`}</div>
    <p class="dim" style="font-size:13px;margin:6px 0 0">${s.paired ? L('这个浏览器已配对，能改宏、调接口。', 'This browser is paired and can edit macros and call the API. ') : L('这个浏览器还没配对。', 'This browser isn’t paired. ')}
      ${L('设备只有一把配对密钥：浏览器、Agent、命令行（secrets/devices.json）用的都是它。网页或 Agent 申请时，人在设备上单击 BOOT 允许。',
        'The device has a single pairing key, shared by browsers, agents and the command line (secrets/devices.json). When the web app or an agent requests it, click BOOT on the device to allow.')}</p>
    ${ask && html`<${Confirm} title=${L('取消这个浏览器的配对？', 'Unpair this browser?')}
      text=${L('只删掉这个浏览器里存的密钥，设备和别的电脑不受影响。之后要再配对。', 'Only the key stored in this browser is removed; the device and other computers are not affected. You’ll need to pair again.')}
      ok=${L('取消配对', 'Unpair')}
      onOk=${() => { api.setKey(null); set({ paired: false, mon: null }); toast(L('已取消配对', 'Unpaired')); }} onClose=${() => setAsk(false)} />`}</div>`;
}

function TimeZone() {
  const [t, setT] = useState(null);
  const zone = Intl.DateTimeFormat().resolvedOptions().timeZone;
  const load = () => api.getJSON('/v1/time').then(setT, e => toast(errText(e), 'err'));
  useEffect(load, []);
  const same = t && t.zone === zone;
  const apply = () => api.postJSON('/v1/time', { tz: TZ[zone], zone }).then(r => { setT(r); toast(L(`时区已设为 ${zone}`, `Time zone set to ${zone}`)); }, e => toast(errText(e), 'err'));
  return html`<div class="card"><div class="row"><${Icon} n="guide" /><h2 class="grow">${L('时间与时区', 'Time and time zone')}</h2></div>
    ${!t ? html`<div class="empty">${L('读取中…', 'Loading…')}</div>` : html`
      <div class="kv" style="margin-top:8px"><span>${L('设备时间', 'Device time')}</span><span>${t.local || L('还没校时', 'Not synced yet')}</span></div>
      <div class="kv"><span>${L('设备时区', 'Time zone')}</span><span>${t.zone || '—'} <code class="faint">${t.tz}</code></span></div>
      <div class="kv"><span>${L('这台电脑', 'This computer')}</span><span>${zone}</span></div>
      ${same ? html`<p class="ok" style="font-size:13px">${L('和这台电脑一致。', 'Matches this computer.')}</p>`
        : TZ[zone] ? html`<button class="btn sm" style="margin-top:10px" onClick=${apply}>${L(`设为 ${zone}`, `Set to ${zone}`)}</button>`
        : html`<p class="dim" style="font-size:13px">${L(html`网页里没有 ${zone} 的规则，用命令行 <code>stick tz</code> 设（它从本机时区库取）。`,
          html`The web app has no rule for ${zone}. Use <code>stick tz</code> on the command line; it reads the local time zone database.`)}</p>`}`}</div>`;
}

// 屏幕：常亮亮度、空闲多久调暗、多久关背光（/v1/display，interfaces.md 第 4 节「屏幕设置」）。只关背光，设备照常运行。
const DIM_OPTS = [30, 60, 120, 300, 0];          // 秒；0 = 不调暗
const OFF_OPTS = [60, 300, 900, 1800, 3600, 0];  // 秒；0 = 不关
const durTxt = s => s === 0 ? L('从不', 'Never') : s % 3600 === 0 ? L(`${s / 3600} 小时`, `${s / 3600} h`)
  : s % 60 === 0 ? L(`${s / 60} 分钟`, `${s / 60} min`) : L(`${s} 秒`, `${s} s`);

function Display() {
  const [d, setD] = useState(null);
  const [bl, setBl] = useState(80);
  const load = () => api.getJSON('/v1/display').then(r => { setD(r); setBl(r.brightness); }, e => toast(errText(e), 'err'));
  useEffect(load, []);
  const save = patch => api.postJSON('/v1/display', patch).then(r => { setD(r); setBl(r.brightness); toast(L('已保存', 'Saved')); },
    e => { toast(errText(e), 'err'); load(); });
  // 调暗要早于关屏：选了一个就把另一个挪开（设备会拒收 off_s ≤ dim_s）
  const setDim = v => save(v && d.off_s && d.off_s <= v ? { dim_s: v, off_s: OFF_OPTS.find(o => o > v) || 0 } : { dim_s: v });
  const setOff = v => save(v && d.dim_s && v <= d.dim_s ? { off_s: v, dim_s: [...DIM_OPTS].reverse().find(o => o && o < v) || 0 } : { off_s: v });
  const opts = (list, cur) => [...new Set([...list, cur])].map(v => html`<option value=${v} selected=${v === cur}>${durTxt(v)}</option>`);
  const preset = (txt, p) => html`<button class="btn sm ghost" onClick=${() => save(p)}>${txt}</button>`;
  // 界面风格：设备屏幕的样子，换了立即生效（不重启）；色块示意每种风格（与设备上的主题令牌同色）
  const SWATCH = {
    b: 'linear-gradient(135deg,#5CCBFF,#A397FF)', a: 'linear-gradient(135deg,#F4F4F2 50%,#0A0A0B 50%)',
    c: 'repeating-linear-gradient(90deg,#6EF2B0 0 3px,#050807 3px 6px)',
  };
  const styleBtn = s => html`<button class=${'btn sm' + (s.id === d.style ? '' : ' ghost')} title=${s.id}
      onClick=${() => s.id !== d.style && save({ style: s.id })}>
    <span style=${`display:inline-block;width:14px;height:14px;border-radius:4px;margin-right:6px;vertical-align:-2px;border:1px solid var(--line);background:${SWATCH[s.id] || 'var(--surface-2)'}`}></span>${L(s.name, s.name_en)}</button>`;
  return html`<div class="card"><div class="row"><${Icon} n="screen" /><h2 class="grow">${L('屏幕', 'Screen')}</h2></div>
    ${!d ? html`<div class="empty">${L('读取中…', 'Loading…')}</div>` : html`
      ${d.styles && d.styles.length > 1 && html`<div class="kv" style="margin-top:8px"><span>${L('界面风格', 'Style')}</span>
        <div class="row" style="gap:6px;flex-wrap:wrap;justify-content:flex-end">${d.styles.map(styleBtn)}</div></div>`}
      <div class="kv" style="margin-top:8px"><span>${L('亮度', 'Brightness')} ${bl}%</span>
        <input type="range" min="10" max="100" step="5" value=${bl} style="max-width:220px"
          onInput=${e => setBl(+e.target.value)} onChange=${e => save({ brightness: +e.target.value })} /></div>
      <div class="kv"><span>${L('空闲后调暗', 'Dim when idle')}</span>
        <select style="max-width:220px" onChange=${e => setDim(+e.target.value)}>${opts(DIM_OPTS, d.dim_s)}</select></div>
      <div class="kv"><span>${L('空闲后关屏', 'Turn off when idle')}</span>
        <select style="max-width:220px" onChange=${e => setOff(+e.target.value)}>${opts(OFF_OPTS, d.off_s)}</select></div>
      <div class="row" style="margin-top:10px;gap:8px;flex-wrap:wrap">
        ${preset(L('常亮', 'Always on'), { dim_s: 0, off_s: 0 })}
        ${preset(L('省电', 'Power saving'), { brightness: 60, dim_s: 30, off_s: 120 })}
        ${preset(L('出厂设置', 'Defaults'), { brightness: 80, dim_s: 60, off_s: 300 })}</div>
      <p class="faint" style="font-size:12px;margin:10px 0 0">${L(`只关背光，设备照常运行；按 BOOT、有提示或系统页出现就点亮。调暗时亮度 ${d.dim_pct}%。`,
        `Only the backlight turns off; the device keeps running. Pressing BOOT, a notice or a system page lights it up. Dimmed brightness is ${d.dim_pct}%.`)}</p>`}</div>`;
}

// USB 模式（POST /v1/usb，interfaces.md 第 8 节「USB 模式」「XInput 模式」）：键盘鼠标 / 手柄，重启生效、断电保持。
// 串口模式只给命令行调试用，这里不给选；正处在串口模式时照样显示，并可切回。
function UsbMode({ setDlg }) {
  const { info } = useStore();
  const cur = info?.hid?.usb;
  if (!cur) return null;
  const go = mode => setDlg({
    title: mode === 'xinput' ? L('切到手柄模式？', 'Switch to gamepad mode?') : L('切回键盘鼠标？', 'Switch back to keyboard and mouse?'),
    text: mode === 'xinput'
      ? L('设备重启约 5 秒后，电脑只认到一个 XInput 手柄（与 Xbox 360 手柄兼容），没有键盘鼠标；只显示、只能跑手柄宏。断电也保持，随时回这里切回。',
        'The device restarts (about 5 s) and the computer then sees only an XInput gamepad (Xbox 360 controller compatible): no keyboard or mouse, and only gamepad macros are shown and run. It stays this way after power-off; switch back here any time.')
      : L('设备重启约 5 秒后，电脑认到的是键盘鼠标，手柄消失；只显示、只能跑键盘宏。', 'The device restarts (about 5 s) and the computer sees a keyboard and mouse again; the gamepad goes away, and only keyboard macros are shown and run.'),
    ok: L('切换并重启', 'Switch and restart'), danger: false,
    onOk: () => api.postJSON('/v1/usb', { mode }).then(() => toast(L('正在重启，约 5 秒后回来', 'Restarting. Back in about 5 seconds.')),
      e => toast(errText(e), 'err')),
  });
  const opt = (mode, label) => html`<button class=${'btn sm' + (mode === cur ? '' : ' ghost')} onClick=${() => mode !== cur && go(mode)}>${label}</button>`;
  return html`<div class="card"><div class="row"><${Icon} n="kbd" /><h2 class="grow">${L('USB 模式', 'USB mode')}</h2></div>
    <div class="kv" style="margin-top:8px"><span>${L('电脑认到的是', 'The computer sees')}</span>
      <div class="row" style="gap:6px;flex-wrap:wrap;justify-content:flex-end">
        ${opt('hid', L('键盘鼠标', 'Keyboard and mouse'))}${opt('xinput', L('手柄（XInput）', 'Gamepad (XInput)'))}
        ${cur === 'serial' && html`<button class="btn sm">${L('串口（调试）', 'Serial (debug)')}</button>`}</div></div>
    <p class="faint" style="font-size:12px;margin:10px 0 0">${L(html`切换会重启设备，正在发键（已解锁或还在输出）时不让切。命令行同样能切：<code>stick usb hid|xinput</code>。`,
      html`Switching restarts the device and is refused while keys are being sent (armed or still sending). Same from the command line: <code>stick usb hid|xinput</code>.`)}</p></div>`;
}

function Device({ setDlg }) {
  const { info } = useStore();
  if (!info) return null;
  const ota = info.ota || {};
  const slotTxt = sl => sl.state === 'empty' ? L('空', 'Empty') : `${sl.version || ''} ${(sl.build || '').slice(0, 8)} · ${sl.state}`;
  const act = (uri, msg) => api.postJSON(uri).then(() => toast(msg), e => toast(errText(e), 'err'));
  return html`<div class="card"><div class="row"><${Icon} n="set" /><h2 class="grow">${L('设备与固件', 'Device and firmware')}</h2>
      <button class="btn sm ghost" onClick=${() => act('/v1/identify', L('设备在闪灯', 'The device is flashing'))}>${L('找设备', 'Find device')}</button>
      <button class="btn sm ghost" onClick=${() => setDlg({ title: L('重启设备？', 'Restart the device?'),
        text: L('十几秒后回来；在跑的宏会停下。', 'It’s back in 10–20 seconds. A running macro will stop.'), ok: L('重启', 'Restart'),
        onOk: () => act('/v1/reboot', L('正在重启', 'Restarting')) })}>${L('重启', 'Restart')}</button></div>
    <div style="margin-top:8px">
      <div class="kv"><span>${L('设备', 'Device')}</span><span>${info.id} · ${info.mode === 'rescue' ? L('恢复固件', 'Rescue firmware') : L('内核', 'Kernel')} · ${L('运行', 'up')} ${uptime(info.uptime_ms)}</span></div>
      <div class="kv"><span>${L('固件', 'Firmware')}</span><span>${info.fw?.version} · <code>${(info.fw?.build || '').slice(0, 16)}</code></span></div>
      ${(ota.slots || []).map(sl => html`<div class="kv"><span>${sl.label}${sl.label === ota.running ? L('（运行中）', ' (running)') : ''}</span><span>${slotTxt(sl)}</span></div>`)}
      <div class="kv"><span>${L('网页工具', 'Web app')}</span><span>${info.www ? info.www.version : '—'}</span></div>
      <div class="kv"><span>${L('内存', 'Memory')}</span><span>${L('内部', 'Internal')} ${kb(info.heap?.internal_free)} · PSRAM ${kb(info.heap?.psram_free)}</span></div>
    </div>
    <p class="faint" style="font-size:12px;margin:10px 0 0">${L(html`更新固件用命令行 <code>stick deploy</code>（镜像要签名）。`,
      html`To update firmware, use <code>stick deploy</code>. Images must be signed.`)}</p></div>`;
}

export default function Settings({ pair }) {
  const s = useStore();
  const [dlg, setDlg] = useState(null);
  return html`<h1 style="margin-bottom:16px">${L('设置', 'Settings')}</h1>
    ${!s.paired && html`<div class="note" style="margin-bottom:14px"><${Icon} n="key" cls="warn" /><span class="grow">${L('配对后才能看和改设置。', 'Pair to view and change settings.')}</span>
      <button class="btn sm" onClick=${pair}>${L('配对', 'Pair')}</button></div>`}
    <div class="stack">
      ${s.paired && html`<${Wifi} setDlg=${setDlg} /><${Player} />`}
      <${Pairing} />
      ${s.paired && html`<${UsbMode} setDlg=${setDlg} /><${Display} /><${TimeZone} /><${Device} setDlg=${setDlg} />`}
    </div>
    ${dlg && html`<${Confirm} ...${dlg} onClose=${() => setDlg(null)} />`}`;
}
