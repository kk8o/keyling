// 设置页：记住的 Wi-Fi（忘记、添加）、宏播放器开机自启、这个浏览器的配对、时区、屏幕语言、设备与固件（找设备、重启）。
import { useEffect, useState } from 'preact/hooks';
import { html, Icon, Sheet, errText, kb, uptime } from '../core/ui.js';
import { useStore, set, toast } from '../core/store.js';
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
    <div class="row" style="justify-content:flex-end;margin-top:8px"><button class="btn ghost" onClick=${onClose}>取消</button>
    <button class=${'btn' + (danger ? ' danger' : '')} onClick=${() => { onClose(); onOk(); }}>${ok}</button></div><//>`;
}

function Wifi({ setDlg }) {
  const [w, setW] = useState(null);
  const [add, setAdd] = useState(false);
  const [ssid, setSsid] = useState('');
  const [pw, setPw] = useState('');
  const load = () => api.getJSON('/v1/wifi').then(setW, e => toast(errText(e), 'err'));
  useEffect(load, []);
  const when = t => t ? new Date(t * 1000).toLocaleString('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' }) : '—';
  const forget = n => setDlg({ title: `忘记「${n}」？`, ok: '忘记',
    text: n === w.current ? '现在连着的就是它：先连着，掉线后不会再自动连回来。' : '之后在它附近不会自动连上，要重新配网。',
    onOk: () => api.postJSON('/v1/wifi/forget', { ssid: n }).then(() => { toast('已忘记'); load(); }, e => toast(errText(e), 'err')) });
  const submit = () => {
    if (!ssid.trim()) return toast('请输入网络名称', 'err');
    if (pw && (pw.length < 8 || pw.length > 64)) return toast('密码要 8–64 位（开放网络留空）', 'err');
    setDlg({ title: `换到「${ssid.trim()}」？`, ok: '连接', danger: false,
      text: '设备会断开现在的网络去连它，这个网页会断开。连上后用新地址打开（屏幕上有 IP）；连不上设备会回到记住的网络。设备只支持 2.4 GHz。',
      onOk: () => api.postJSON('/v1/wifi', { ssid: ssid.trim(), pass: pw }).then(() => { toast('已提交，设备正在换网络'); setAdd(false); setPw(''); },
        e => toast(errText(e), 'err')) });
  };
  return html`<div class="card"><div class="row"><${Icon} n="wifi" /><h2 class="grow">Wi-Fi</h2>
      <button class="btn sm ghost" onClick=${() => setAdd(!add)}><${Icon} n="plus" />添加网络</button></div>
    <p class="dim" style="font-size:13px;margin:6px 0 0">设备最多记住 ${w?.max || 3} 个网络，换地方时自动连上记住过的。</p>
    ${!w ? html`<div class="empty">读取中…</div>` : html`<div class="list" style="margin-top:12px">
      ${w.networks.length ? w.networks.map(n => html`<div class=${'item' + (n.ssid === w.current ? ' cur' : '')}>
        <div class="grow"><div class="row"><b class="ell">${n.ssid}</b>${n.ssid === w.current && html`<span class="tag ok">连着</span>`}</div>
          <div class="meta">上次连上 ${when(n.last_ok)}${n.channel ? ` · 信道 ${n.channel}` : ''}</div></div>
        <button class="btn sm ghost" onClick=${() => forget(n.ssid)}>忘记</button></div>`)
        : html`<div class="empty">没有记住的网络</div>`}</div>`}
    ${add && html`<div style="margin-top:12px"><div class="field"><label>网络名称</label><input value=${ssid} maxlength="32" onInput=${e => setSsid(e.target.value)} /></div>
      <div class="field"><label>密码（开放网络留空）</label><input type="password" value=${pw} maxlength="64" onInput=${e => setPw(e.target.value)} /></div>
      <div class="row" style="margin-top:12px"><button class="btn sm" onClick=${submit}>连接</button><button class="btn sm ghost" onClick=${() => setAdd(false)}>取消</button></div></div>`}
  </div>`;
}

function Player() {
  const [apps, setApps] = useState(null);
  const load = () => api.getJSON('/v1/apps').then(setApps, e => toast(errText(e), 'err'));
  useEffect(load, []);
  const has = apps?.apps?.some(a => a.id === 'macro');
  const on = apps?.auto === 'macro';
  const toggle = () => api.postJSON('/v1/apps/auto', { id: on ? null : 'macro' }).then(() => { toast(on ? '已取消开机启动' : '开机自动启动宏播放器'); load(); }, e => toast(errText(e), 'err'));
  return html`<div class="card"><div class="row"><${Icon} n="macro" /><h2 class="grow">宏播放器</h2>
      ${has && html`<button class=${'switch' + (on ? ' on' : '')} title="开机启动" onClick=${toggle} />`}</div>
    <p class="dim" style="font-size:13px;margin:6px 0 0">${!apps ? '读取中…' : !has ? '设备上还没装宏播放器：stick push apps/macro。'
      : `开机自动启动：${on ? '开' : '关'}。开着时设备一通电，单击 BOOT 就能运行当前宏。${apps.running === 'macro' ? '现在在运行。' : apps.running ? `现在在跑的是 ${apps.running}。` : ''}`}</p></div>`;
}

function Pairing() {
  const s = useStore();
  const [ask, setAsk] = useState(false);
  return html`<div class="card"><div class="row"><${Icon} n="key" /><h2 class="grow">配对</h2>
      ${s.paired && html`<button class="btn sm ghost" onClick=${() => setAsk(true)}>取消这个浏览器的配对</button>`}</div>
    <p class="dim" style="font-size:13px;margin:6px 0 0">${s.paired ? '这个浏览器已配对，能改宏、调接口。' : '这个浏览器还没配对。'}
      设备只有一把配对密钥：浏览器、Agent、命令行（secrets/devices.json）用的都是它。网页或 Agent 申请时，人在设备上单击 BOOT 允许。</p>
    ${ask && html`<${Confirm} title="取消这个浏览器的配对？" text="只删掉这个浏览器里存的密钥，设备和别的电脑不受影响。之后要再配对。" ok="取消配对"
      onOk=${() => { api.setKey(null); set({ paired: false, mon: null }); toast('已取消配对'); }} onClose=${() => setAsk(false)} />`}</div>`;
}

function TimeZone() {
  const [t, setT] = useState(null);
  const zone = Intl.DateTimeFormat().resolvedOptions().timeZone;
  const load = () => api.getJSON('/v1/time').then(setT, e => toast(errText(e), 'err'));
  useEffect(load, []);
  const same = t && t.zone === zone;
  const apply = () => api.postJSON('/v1/time', { tz: TZ[zone], zone }).then(r => { setT(r); toast(`时区已设为 ${zone}`); }, e => toast(errText(e), 'err'));
  return html`<div class="card"><div class="row"><${Icon} n="guide" /><h2 class="grow">时间与时区</h2></div>
    ${!t ? html`<div class="empty">读取中…</div>` : html`
      <div class="kv" style="margin-top:8px"><span>设备时间</span><span>${t.local || '还没校时'}</span></div>
      <div class="kv"><span>设备时区</span><span>${t.zone || '—'} <code class="faint">${t.tz}</code></span></div>
      <div class="kv"><span>这台电脑</span><span>${zone}</span></div>
      ${same ? html`<p class="ok" style="font-size:13px">和这台电脑一致。</p>`
        : TZ[zone] ? html`<button class="btn sm" style="margin-top:10px" onClick=${apply}>设为 ${zone}</button>`
        : html`<p class="dim" style="font-size:13px">网页里没有 ${zone} 的规则，用命令行 <code>stick tz</code> 设（它从本机时区库取）。</p>`}`}</div>`;
}

const LANGS = { zh: '中文', en: 'English' };

function Lang() {
  const [l, setL] = useState(null);
  useEffect(() => { api.getJSON('/v1/lang').then(setL, e => { setL(false); toast(errText(e), 'err'); }); }, []);
  const pick = k => k !== l.lang && api.postJSON('/v1/lang', { lang: k }).then(r => { setL(r); toast(`屏幕语言：${LANGS[k]}`); }, e => toast(errText(e), 'err'));
  return html`<div class="card"><div class="row"><${Icon} n="text" /><h2 class="grow">屏幕语言</h2>
      ${l && html`<span class="seg">${(l.langs || Object.keys(LANGS)).map(k => html`<button class=${k === l.lang ? 'on' : ''} onClick=${() => pick(k)}>${LANGS[k] || k}</button>`)}</span>`}</div>
    <p class="dim" style="font-size:13px;margin:6px 0 0">${l ? '设备屏幕的系统界面，改了立即生效；应用自己的文字不变。' : l === false ? '读取失败，固件可能太旧。' : '读取中…'}</p></div>`;
}

function Device({ setDlg }) {
  const { info } = useStore();
  if (!info) return null;
  const ota = info.ota || {};
  const slotTxt = sl => sl.state === 'empty' ? '空' : `${sl.version || ''} ${(sl.build || '').slice(0, 8)} · ${sl.state}`;
  const act = (uri, msg) => api.postJSON(uri).then(() => toast(msg), e => toast(errText(e), 'err'));
  return html`<div class="card"><div class="row"><${Icon} n="set" /><h2 class="grow">设备与固件</h2>
      <button class="btn sm ghost" onClick=${() => act('/v1/identify', '设备在闪灯')}>找设备</button>
      <button class="btn sm ghost" onClick=${() => setDlg({ title: '重启设备？', text: '十几秒后回来；在跑的宏会停下。', ok: '重启',
        onOk: () => act('/v1/reboot', '正在重启') })}>重启</button></div>
    <div style="margin-top:8px">
      <div class="kv"><span>设备</span><span>${info.id} · ${info.mode === 'rescue' ? '恢复固件' : '内核'} · 运行 ${uptime(info.uptime_ms)}</span></div>
      <div class="kv"><span>固件</span><span>${info.fw?.version} · <code>${(info.fw?.build || '').slice(0, 16)}</code></span></div>
      ${(ota.slots || []).map(sl => html`<div class="kv"><span>${sl.label}${sl.label === ota.running ? '（运行中）' : ''}</span><span>${slotTxt(sl)}</span></div>`)}
      <div class="kv"><span>网页工具</span><span>${info.www ? info.www.version : '—'}</span></div>
      <div class="kv"><span>内存</span><span>内部 ${kb(info.heap?.internal_free)} · PSRAM ${kb(info.heap?.psram_free)}</span></div>
    </div>
    <p class="faint" style="font-size:12px;margin:10px 0 0">更新固件用命令行 <code>stick deploy</code>（镜像要签名）。</p></div>`;
}

export default function Settings({ pair }) {
  const s = useStore();
  const [dlg, setDlg] = useState(null);
  return html`<h1 style="margin-bottom:16px">设置</h1>
    ${!s.paired && html`<div class="note" style="margin-bottom:14px"><${Icon} n="key" cls="warn" /><span class="grow">配对后才能看和改设置。</span>
      <button class="btn sm" onClick=${pair}>配对</button></div>`}
    <div class="stack">
      ${s.paired && html`<${Wifi} setDlg=${setDlg} /><${Player} />`}
      <${Pairing} />
      ${s.paired && html`<${TimeZone} /><${Lang} /><${Device} setDlg=${setDlg} />`}
    </div>
    ${dlg && html`<${Confirm} ...${dlg} onClose=${() => setDlg(null)} />`}`;
}
