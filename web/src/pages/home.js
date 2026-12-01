// 首页：设备卡、当前宏、接入 Agent、常用入口（样张 web/mock 「首页」）。
import { useEffect, useState } from 'preact/hooks';
import { html, Icon, Mode, AUTHOR, copyText, kb, uptime, errText } from '../core/ui.js';
import { useStore, toast } from '../core/store.js';
import { running, modePill } from '../core/live.js';
import * as M from '../core/macros.js';
import { PlayerNote, bootPill } from '../core/player.js';
import { playerState } from '../core/store.js';

function DeviceCard({ info }) {
  const w = info.wifi || {}, sd = info.sd;
  return html`<div class="card"><div class="row"><span class="dot"></span><span class="dim">在线</span><span class="grow"></span>
      <span class="tag">${info.mode === 'rescue' ? '恢复固件' : '内核'} ${info.fw?.version} · ${(info.fw?.build || '').slice(0, 8)}</span></div>
    <div class="hero-ip">${w.ip || location.hostname}</div>
    <div class="faint" style="font-size:13px">${info.id}.local · 运行 ${uptime(info.uptime_ms)}</div>
    <div style="margin-top:12px">
      <div class="kv"><span class="row"><${Icon} n="wifi" />Wi-Fi</span>
        <span>${w.ssid || '—'}${w.rssi ? ` · ${w.rssi} dBm` : ''}${w.known ? ` · 记住 ${w.known} 个` : ''}</span></div>
      <div class="kv"><span class="row"><${Icon} n="sd" />TF 卡</span>
        <span>${sd && sd.present ? `${kb(sd.total)} · 已用 ${kb(sd.used)}` : html`<span class="faint">没插卡</span>`}</span></div>
    </div></div>`;
}

function CurrentCard({ paired, pair, mon, apps }) {
  const [cur, setCur] = useState(undefined);   // undefined 读取中，null 没有
  useEffect(() => {
    if (!paired) return;
    (async () => {
      const c = await M.current();
      if (!c) return setCur(null);
      const d = await M.readMacro(c.where, c.name).catch(() => null);
      setCur(d ? { ...c, mode: d.mode, steps: M.countSteps(d.steps), author: d.author } : { ...c, missing: true });
    })().catch(e => { setCur(null); toast(errText(e), 'err'); });
  }, [paired]);
  const st = mon?.status;
  const run = running(mon) && mon.owner === 'app' && !!cur && st.name === cur.name;   // 试跑别的宏时不算
  const ctl = cmd => M.player({ cmd }).catch(e => toast(errText(e), 'err'));
  let body;
  if (!paired) body = html`<p class="dim" style="font-size:14px">配对后能看到绑定 BOOT 的宏。</p><button class="btn sm" onClick=${pair}><${Icon} n="key" />配对</button>`;
  else if (cur === undefined) body = html`<p class="faint">读取中…</p>`;
  else if (!cur) body = html`<p class="dim" style="font-size:14px">还没选宏。到「宏」里点「设为当前」，之后单击 BOOT 就运行它。</p>
    <a class="btn sm ghost" href="#/macros"><${Icon} n="macro" />去选一个</a>`;
  else body = html`<div class="macro-name">${cur.name}</div>
    <div class="row"><${Mode} m=${cur.mode} /><span class="dim" style="font-size:13px">${cur.steps} 步 · ${AUTHOR[cur.author] || '—'}</span></div>
    ${run ? html`<div style="margin-top:14px"><div class="row" style="font-size:13px"><span class="ok">● 运行中</span>
        <span class="dim grow ell">${[st.line1, st.line2].filter(Boolean).join(' · ')}</span>${st.progress != null && html`<span class="faint">${st.progress}%</span>`}</div>
        ${st.progress != null && html`<div class="bar" style="margin-top:6px"><i style=${`width:${st.progress}%`} /></div>`}</div>`
      : html`<div class="dim" style="margin-top:14px;font-size:13px">${cur.mode === 'loop' ? '单击 BOOT 开始，再单击停止并复位' : '单击 BOOT 运行一遍'} · 双击换下一个宏</div>`}
    <div class="row" style="margin-top:16px"><a class="btn sm ghost" href="#/macros"><${Icon} n="edit" />管理</a>
      ${run ? html`<button class="btn sm ghost" onClick=${() => ctl('stop')}><${Icon} n="stop" />停止</button>` : ''}</div>`;
  const on = !['stopped', 'missing', 'error'].includes(playerState(apps));
  return html`<div class=${'card' + (run ? ' hl' : '')}><div class="row"><span class="dim">当前宏</span>${bootPill(on)}
    ${run && modePill(st.mode)}<span class="grow"></span>${paired && html`<a class="link" href="#/macros">换一个</a>`}</div>${body}${paired && cur && html`<${PlayerNote} style="margin-top:12px" />`}</div>`;
}

export default function Home({ pair }) {
  const s = useStore();
  const info = s.info;
  if (!info) return html`<div class="empty">${s.online ? '读取设备信息…' : '连不上设备'}</div>`;
  const ip = info.wifi?.ip || location.host;
  const prompt = `我有一个键灵（Keyling）可编程键盘，地址 http://${ip} 。请先读 http://${ip}/llms.txt ，按里面的步骤接入它的 MCP；配对时我会按设备上的 BOOT 键。`;
  return html`
    ${!s.paired && html`<div class="note" style="margin-bottom:14px"><${Icon} n="key" cls="warn" /><span class="grow">这个浏览器还没配对：能看状态，改宏、调接口要先配对。</span>
      <button class="btn sm" onClick=${pair}>配对</button></div>`}
    <div class="grid g2"><${DeviceCard} info=${info} /><${CurrentCard} paired=${s.paired} pair=${pair} mon=${s.mon} apps=${s.apps} /></div>
    <div class="card" style="margin-top:14px"><div class="row"><${Icon} n="bot" cls="ok" /><h2>接入 Agent</h2></div>
      <div class="dim" style="font-size:13px;margin-top:4px">把这句话发给 Claude 等 Agent，它会自己装好工具并请求配对</div>
      <div class="code has-copy" style="margin-top:12px">${prompt}<button class="btn sm ghost copy"
        onClick=${async () => toast(await copyText(prompt) ? '已复制' : '复制没成功，请手动选中复制', '')}><${Icon} n="copy" />复制</button></div>
      <div class="steps-mini"><span><b>1</b>复制这句话</span><span><b>2</b>发给 Agent</span><span><b>3</b>设备屏幕弹出配对时单击 BOOT</span></div></div>
    <div class="sec">常用</div>
    <div class="grid g4">
      <a class="card flat quick" href="#/macros"><${Icon} n="macro" /><b>宏</b><span>编辑、选择 BOOT 运行的宏</span></a>
      <a class="card flat quick" href="#/api"><${Icon} n="api" /><b>接口与调试</b><span>文档与在线调试</span></a>
      <a class="card flat quick" href="#/settings"><${Icon} n="set" /><b>设置</b><span>Wi-Fi、配对、时区</span></a>
      <a class="card flat quick" href="#/guide"><${Icon} n="guide" /><b>说明</b><span>BOOT 手势、急停</span></a>
    </div>`;
}
