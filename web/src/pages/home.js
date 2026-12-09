// 首页：设备卡、当前宏、接入 Agent、常用入口（样张 web/mock 「首页」）。
import { useEffect, useState } from 'preact/hooks';
import { html, Icon, Mode, AUTHOR, copyText, kb, uptime, errText } from '../core/ui.js';
import { useStore, toast } from '../core/store.js';
import { running, modePill } from '../core/live.js';
import * as M from '../core/macros.js';
import { PlayerNote, bootPill } from '../core/player.js';
import { playerState } from '../core/store.js';
import { L } from '../core/i18n.js';

const steps = n => L(`${n} 步`, `${n} ${n === 1 ? 'step' : 'steps'}`);
// USB 模式的显示名（interfaces.md 第 8 节「USB 模式」）；设置页的「USB 模式」卡片用同样的说法
export const usbName = m => m === 'xinput' ? L('手柄（XInput）', 'Gamepad (XInput)')
  : m === 'serial' ? L('串口（调试）', 'Serial (debug)') : L('键盘鼠标', 'Keyboard and mouse');

function DeviceCard({ info }) {
  const w = info.wifi || {}, sd = info.sd;
  const fw = `${info.fw?.version} · ${(info.fw?.build || '').slice(0, 8)}`;
  return html`<div class="card"><div class="row"><span class="dot"></span><span class="dim">${L('在线', 'Online')}</span><span class="grow"></span>
      <span class="tag">${info.mode === 'rescue' ? L('恢复固件', 'Rescue firmware') : L('内核', 'Kernel')} ${fw}</span></div>
    <div class="hero-ip">${w.ip || location.hostname}</div>
    <div class="faint" style="font-size:13px">${info.id}.local · ${L(`运行 ${uptime(info.uptime_ms)}`, `Up ${uptime(info.uptime_ms)}`)}</div>
    <div style="margin-top:12px">
      <div class="kv"><span class="row"><${Icon} n="wifi" />Wi-Fi</span>
        <span>${w.ssid || '—'}${w.rssi ? ` · ${w.rssi} dBm` : ''}${w.known ? L(` · 记住 ${w.known} 个`, ` · ${w.known} saved`) : ''}</span></div>
      <div class="kv"><span class="row"><${Icon} n="sd" />${L('TF 卡', 'microSD card')}</span>
        <span>${sd && sd.present ? L(`${kb(sd.total)} · 已用 ${kb(sd.used)}`, `${kb(sd.total)} · ${kb(sd.used)} used`) : html`<span class="faint">${L('没插卡', 'No card')}</span>`}</span></div>
      ${info.hid && html`<div class="kv"><span class="row"><${Icon} n="kbd" />USB</span>
        <span>${usbName(info.hid.usb)}${info.hid.mounted ? '' : html` · <span class="faint">${L('电脑没认到', 'Not detected')}</span>`}</span></div>`}
    </div></div>`;
}

function CurrentCard({ paired, pair, mon, apps, usb }) {
  const pad = usb === 'xinput', want = pad ? 'gamepad' : 'keyboard';   // 当前宏跟 USB 模式走：两种模式各记各的（12-09）
  const [cur, setCur] = useState(undefined);   // undefined 读取中，null 没有
  // 播放器空闲时监视页上的名字就是当前宏：双击 BOOT 换了宏、切了模式，名字一变就重读
  const idleName = mon && mon.owner === 'app' && !running(mon) ? mon.status?.name : undefined;
  useEffect(() => {
    if (!paired) return;
    (async () => {
      const c = await M.current(want);
      if (!c) return setCur(null);
      const d = await M.readMacro(c.where, c.name).catch(() => null);
      if (d && (d.kind === 'gamepad') !== pad) return setCur(null);   // 旧播放器写的文件不分种类：另一种的不算这个模式的当前宏
      setCur(d ? { ...c, mode: d.mode, steps: M.countSteps(d.steps), author: d.author } : { ...c, missing: true });
    })().catch(e => { setCur(null); toast(errText(e), 'err'); });
  }, [paired, want, idleName]);
  const st = mon?.status;
  const run = running(mon) && mon.owner === 'app' && !!cur && st.name === cur.name;   // 试跑别的宏时不算
  const ctl = cmd => M.player({ cmd }).catch(e => toast(errText(e), 'err'));
  let body;
  if (!paired) body = html`<p class="dim" style="font-size:14px">${L('配对后能看到绑定 BOOT 的宏。', 'Pair to see the macro bound to BOOT.')}</p>
    <button class="btn sm" onClick=${pair}><${Icon} n="key" />${L('配对', 'Pair')}</button>`;
  else if (cur === undefined) body = html`<p class="faint">${L('读取中…', 'Loading…')}</p>`;
  else if (!cur) body = html`<p class="dim" style="font-size:14px">${pad
      ? L('手柄模式下还没选手柄宏。到「宏」里新建一个手柄宏，或把已有的点「设为当前」，之后单击 BOOT 就运行它。键盘宏在切回键盘鼠标模式后照旧。',
        'No gamepad macro selected for gamepad mode. In Macros, create one or choose Set as current; clicking BOOT then runs it. Your keyboard macro is kept for keyboard and mouse mode.')
      : L('还没选宏。到「宏」里点「设为当前」，之后单击 BOOT 就运行它。', 'No macro selected. In Macros, choose Set as current; clicking BOOT then runs it.')}</p>
    <a class="btn sm ghost" href="#/macros"><${Icon} n="macro" />${L('去选一个', 'Choose one')}</a>`;
  else body = html`<div class="macro-name">${cur.name}</div>
    <div class="row"><${Mode} m=${cur.mode} /><span class="dim" style="font-size:13px">${steps(cur.steps)} · ${AUTHOR[cur.author] || '—'}</span></div>
    ${run ? html`<div style="margin-top:14px"><div class="row" style="font-size:13px"><span class="ok">● ${L('运行中', 'Running')}</span>
        <span class="dim grow ell">${[st.line1, st.line2].filter(Boolean).join(' · ')}</span>${st.progress != null && html`<span class="faint">${st.progress}%</span>`}</div>
        ${st.progress != null && html`<div class="bar" style="margin-top:6px"><i style=${`width:${st.progress}%`} /></div>`}</div>`
      : html`<div class="dim" style="margin-top:14px;font-size:13px">${cur.mode === 'loop'
        ? L('单击 BOOT 开始，再单击停止并复位 · 双击换下一个宏', 'Click BOOT to start, click again to stop and reset · Double-click for the next macro')
        : L('单击 BOOT 运行一遍 · 双击换下一个宏', 'Click BOOT to run once · Double-click for the next macro')}</div>`}
    <div class="row" style="margin-top:16px"><a class="btn sm ghost" href="#/macros"><${Icon} n="edit" />${L('管理', 'Manage')}</a>
      ${run ? html`<button class="btn sm ghost" onClick=${() => ctl('stop')}><${Icon} n="stop" />${L('停止', 'Stop')}</button>` : ''}</div>`;
  const on = !['stopped', 'missing', 'error'].includes(playerState(apps));
  return html`<div class=${'card' + (run ? ' hl' : '')}><div class="row"><span class="dim">${L('当前宏', 'Current macro')}</span><span class="pill kind" title=${pad ? L('现在是手柄模式：这里是手柄宏', 'Gamepad mode: this is the gamepad macro')
      : L('现在是键盘鼠标模式：这里是键盘宏', 'Keyboard and mouse mode: this is the keyboard macro')}><${Icon} n=${pad ? 'pad' : 'kbd'} />${pad ? L('手柄', 'Gamepad') : L('键盘', 'Keyboard')}</span>${bootPill(on)}
    ${run && modePill(st.mode)}<span class="grow"></span>${paired && html`<a class="link" href="#/macros">${L('换一个', 'Change')}</a>`}</div>${body}${paired && cur && html`<${PlayerNote} style="margin-top:12px" />`}</div>`;
}

export default function Home({ pair }) {
  const s = useStore();
  const info = s.info;
  if (!info) return html`<div class="empty">${s.online ? L('读取设备信息…', 'Reading device info…') : L('连不上设备', "Can't reach the device")}</div>`;
  const ip = info.wifi?.ip || location.host;
  // 给 Agent 的那句话跟 USB 模式走：先说清现在是键盘鼠标还是手柄，它读 llms.txt 时就知道该用哪一套工具
  const usb = info.hid?.usb;
  const prompt = L(`我有一个键灵（Keyling）可编程键盘，${usb === 'xinput' ? '现在切在手柄模式（电脑认到的是一个 XInput 手柄，没有键盘鼠标）' : usb === 'hid' ? '现在是键盘鼠标模式（也能切成手柄）' : '能当键盘鼠标，也能切成手柄'}，地址 http://${ip} 。请先读 http://${ip}/llms.txt ，按里面的步骤接入它的 MCP；配对时我会按设备上的 BOOT 键。`,
    `I have a Keyling programmable keyboard at http://${ip}. ${usb === 'xinput' ? 'It is in gamepad mode right now (the computer sees an XInput gamepad, with no keyboard or mouse).' : usb === 'hid' ? 'It is in keyboard and mouse mode right now and can also switch to a gamepad.' : 'It works as a keyboard and mouse and can also switch to a gamepad.'} Read http://${ip}/llms.en.txt first and follow its steps to connect to its MCP. When it asks to pair, I'll press the BOOT button on the device.`);
  return html`
    ${!s.paired && html`<div class="note" style="margin-bottom:14px"><${Icon} n="key" cls="warn" /><span class="grow">${L('这个浏览器还没配对：能看状态，改宏、调接口要先配对。',
        "This browser isn't paired. You can view status; pair to edit macros or call the API.")}</span>
      <button class="btn sm" onClick=${pair}>${L('配对', 'Pair')}</button></div>`}
    <div class="grid g2"><${DeviceCard} info=${info} /><${CurrentCard} paired=${s.paired} pair=${pair} mon=${s.mon} apps=${s.apps} usb=${info.hid?.usb} /></div>
    <div class="card" style="margin-top:14px"><div class="row"><${Icon} n="bot" cls="ok" /><h2>${L('接入 Agent', 'Connect an agent')}</h2></div>
      <div class="dim" style="font-size:13px;margin-top:4px">${L('把这句话发给 Claude 等 Agent，它会自己装好工具并请求配对',
        'Send this to Claude or another agent. It installs the tools and requests pairing on its own.')}</div>
      <div class="code has-copy" style="margin-top:12px;word-break:normal;overflow-wrap:anywhere">${prompt}<button class="btn sm ghost copy"
        onClick=${async () => toast(await copyText(prompt) ? L('已复制', 'Copied') : L('复制没成功，请手动选中复制', "Couldn't copy. Select the text and copy it manually."), '')}><${Icon} n="copy" />${L('复制', 'Copy')}</button></div>
      <div class="steps-mini"><span><b>1</b>${L('复制这句话', 'Copy the prompt')}</span><span><b>2</b>${L('发给 Agent', 'Send it to the agent')}</span>
        <span><b>3</b>${L('设备屏幕弹出配对时单击 BOOT', 'Click BOOT when the device shows the pairing request')}</span></div></div>
    <div class="sec">${L('常用', 'Shortcuts')}</div>
    <div class="grid g4">
      <a class="card flat quick" href="#/macros"><${Icon} n="macro" /><b>${L('宏', 'Macros')}</b><span>${L('编辑、选择 BOOT 运行的宏', 'Edit macros, choose what BOOT runs')}</span></a>
      <a class="card flat quick" href="#/api"><${Icon} n="api" /><b>${L('接口与调试', 'API and debugging')}</b><span>${L('文档与在线调试', 'Reference and live requests')}</span></a>
      <a class="card flat quick" href="#/settings"><${Icon} n="set" /><b>${L('设置', 'Settings')}</b><span>${L('Wi-Fi、配对、时区', 'Wi-Fi, pairing, time zone')}</span></a>
      <a class="card flat quick" href="#/guide"><${Icon} n="guide" /><b>${L('说明', 'Help')}</b><span>${L('BOOT 手势、急停', 'BOOT gestures, emergency stop')}</span></a>
    </div>`;
}
