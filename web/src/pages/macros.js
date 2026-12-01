// 宏列表：设备 / TF 卡两组，当前宏，运行状态；设为当前、试运行、复制、移动、导入导出、删除（样张 web/mock 「宏」）。
import { useEffect, useRef, useState } from 'preact/hooks';
import { html, Icon, Mode, AUTHOR, More, Sheet, download, errText } from '../core/ui.js';
import { useStore, toast, set } from '../core/store.js';
import * as api from '../core/api.js';
import { Live, running } from '../core/live.js';
import * as M from '../core/macros.js';
import { PlayerNote, bootPill } from '../core/player.js';
import { playerState } from '../core/store.js';
import { L } from '../core/i18n.js';

function Countdown({ m, onDone, onClose }) {
  const [n, setN] = useState(3);
  useEffect(() => {
    if (n === 0) { onDone(); return; }
    const t = setTimeout(() => setN(n - 1), 1000);
    return () => clearTimeout(t);
  }, [n]);
  return html`<${Sheet} center onClose=${onClose}><div class="dim">${L(`试运行「${m.name}」`, `Test run “${m.name}”`)}</div>
    <div class="count" style="margin:14px 0">${n}</div><b>${L('现在切到要操作的窗口', 'Switch to the target window now')}</b>
    <p class="dim" style="font-size:13px">${L(html`倒数结束后开始按键；按 BOOT 立即停止。<br />按键会打进当前在前台的窗口，包括这个浏览器。`,
      html`Keys start when the countdown ends; press BOOT to stop at once.<br />Keys go to the foreground window, including this browser.`)}</p>
    <button class="btn ghost" style="width:100%;margin-top:8px" onClick=${onClose}>${L('取消', 'Cancel')}</button><//>`;
}

function Confirm({ title, text, ok, onOk, onClose }) {
  return html`<${Sheet} onClose=${onClose}><h2>${title}</h2><p class="dim" style="font-size:14px">${text}</p>
    <div class="row" style="justify-content:flex-end;margin-top:8px"><button class="btn ghost" onClick=${onClose}>${L('取消', 'Cancel')}</button>
    <button class="btn danger" onClick=${() => { onClose(); onOk(); }}>${ok}</button></div><//>`;
}

// 窄屏（同 base.css 的 720px 断点）：英文「Set as current」太宽，会把宏名挤没，换成同命令名的「Select」
const NARROW = '(max-width:720px)';
function useNarrow() {
  const [n, setN] = useState(() => matchMedia(NARROW).matches);
  useEffect(() => {
    const q = matchMedia(NARROW), f = () => setN(q.matches);
    q.addEventListener('change', f); return () => q.removeEventListener('change', f);
  }, []);
  return n;
}

function Item({ m, cur, busy, act, on, cardOk, narrow }) {
  const isCur = cur && cur.where === m.where && cur.name === m.name;
  const run = busy === m.name;   // 监视页上的名字（试跑时是试跑的那个，不一定是当前宏）
  const other = m.where === 'sd' ? L('移回设备', 'Move to device') : L('移到 TF 卡', 'Move to microSD');
  const broken = m.bad && L('文件坏了，先修好', 'File is damaged. Fix it first.');
  return html`<div class=${'item' + (isCur ? ' cur' : '')}>
    <div class="grow"><div class="row"><b class="ell">${m.name}</b>${m.bad ? html`<span class="tag err">${L('读不了', 'Unreadable')}</span>` : html`<${Mode} m=${m.mode} />`}
        ${isCur && bootPill(on)}</div>
      <div class="meta">${m.bad ? L('文件坏了或不是宏 JSON', 'File is damaged or not macro JSON')
        : `${L(`${m.steps.toLocaleString()} 步`, `${m.steps.toLocaleString()} ${m.steps === 1 ? 'step' : 'steps'}`)} · ${AUTHOR[m.author] || '—'}${m.rev ? L(` · 第 ${m.rev} 版`, ` · rev ${m.rev}`) : ''}`}
        ${run && html` · <span class="ok">${L('运行中', 'Running')}</span>`}</div></div>
    <a class="btn sm ghost" href=${`#/edit/${m.where}/${encodeURIComponent(m.name)}`}><${Icon} n="edit" /><span class="hide-sm">${L('编辑', 'Edit')}</span></a>
    ${!isCur && html`<button class="btn sm ghost" disabled=${m.where === 'sd' || m.bad} title=${m.where === 'sd' ? L('当前宏要在设备上', 'The current macro must be on the device') : L('', 'Set as current')}
      onClick=${() => act('select', m)}>${L('设为当前', narrow ? 'Select' : 'Set as current')}</button>`}
    <${More} items=${[
      { icon: 'play', text: L('试运行', 'Test run'), onClick: () => act('trial', m), disabled: broken },
      { icon: 'copy', text: L('复制一份', 'Duplicate'), onClick: () => act('dup', m), disabled: broken },
      // 当前宏要留在设备上（拔卡 BOOT 也能用）：「移到 TF 卡」与「删除」都灰着，下面写原因
      { icon: 'sd', text: other, onClick: () => act('move', m),
        disabled: isCur ? L('当前宏要留在设备上（拔卡也能用）：先把别的宏设为当前', 'The current macro stays on the device so BOOT works without the card. Set another macro as current first.')
          : m.where === 'fs' && !cardOk ? L('没插 TF 卡', 'No microSD card') : false },
      { icon: 'export', text: L('导出 JSON', 'Export JSON'), onClick: () => act('export', m) },
      'hr',
      { icon: 'trash', text: L('删除', 'Delete'), danger: true, onClick: () => act('rm', m), disabled: isCur && L('当前宏不能删：先把别的宏设为当前', "Can't delete the current macro. Set another macro as current first.") },
    ]} /></div>`;
}

export default function Macros({ pair }) {
  const s = useStore();
  const [data, setData] = useState(null);
  const [err, setErr] = useState(null);
  const [dlg, setDlg] = useState(null);
  const narrow = useNarrow();
  const file = useRef();
  const load = () => M.listAll().then(d => { setData(d); setErr(null); }, e => setErr(e));
  useEffect(() => { if (s.paired) load(); }, [s.paired]);

  if (!s.paired) return html`<h1>${L('宏', 'Macros')}</h1><div class="note" style="margin-top:16px"><${Icon} n="key" cls="warn" />
    <span class="grow">${L('配对后才能看和改设备上的宏。', 'Pair to view and edit the macros on the device.')}</span><button class="btn sm" onClick=${pair}>${L('配对', 'Pair')}</button></div>`;

  const busy = running(s.mon) && s.mon.owner === 'app' ? s.mon.status.name : null;
  const names = data ? [...data.fs, ...(data.sd || [])].map(m => m.name) : [];
  const guard = p => p.then(() => load()).catch(e => toast(errText(e), 'err'));

  async function act(kind, m) {
    if (kind === 'trial') return setDlg({ kind: 'trial', m });
    if (kind === 'rm') return setDlg({ kind: 'rm', m });
    if (kind === 'select') return guard((async () => {
      setData(d => ({ ...d, cur: { where: m.where, name: m.name } }));   // 先在页面上换过去，再核对设备
      await M.player({ cmd: 'select', name: m.name, where: m.where });
      if (await M.waitCurrent(m.where, m.name)) toast(L(`BOOT 现在运行「${m.name}」`, `BOOT now runs “${m.name}”`));
      else toast(L('设备没换过来：看看宏播放器是不是出错了', "The device didn't switch. Check whether the macro player has an error."), 'err');
      set({ apps: await api.getJSON('/v1/apps').catch(() => null) });
    })());
    if (kind === 'export') return M.readMacro(m.where, m.name).then(d => download(`${m.name}.json`, JSON.stringify(d, null, 2)), e => toast(errText(e), 'err'));
    if (kind === 'dup') return guard((async () => {
      const d = await M.readMacro(m.where, m.name);
      const n = M.freeName(m.name, names);
      await M.writeMacro(m.where, n, { ...d, name: n, rev: 1 });
      toast(L(`已复制为「${n}」`, `Duplicated as “${n}”`));
    })());
    if (kind === 'move') return guard((async () => {
      const to = m.where === 'sd' ? 'fs' : 'sd';
      if (to === 'sd' && !data.sd) throw new Error(L('没插 TF 卡', 'No microSD card'));
      const d = await M.readMacro(m.where, m.name);
      await M.writeMacro(to, m.name, d);
      await M.removeMacro(m.where, m.name);
      toast(to === 'sd' ? L('已移到 TF 卡', 'Moved to microSD card') : L('已移回设备', 'Moved to device'));
    })());
  }

  async function importFile(ev) {
    const f = ev.target.files[0];
    ev.target.value = '';
    if (!f) return;
    guard((async () => {
      const d = JSON.parse(await f.text());
      if (!d || d.v !== 1 || !Array.isArray(d.steps)) throw new Error(L('不是宏 JSON（要有 "v":1 与 steps）', 'Not macro JSON: needs "v": 1 and steps'));
      let base = String(d.name || f.name.replace(/\.json$/i, '')).replace(/^[._\s]+/, '').slice(0, 40) || L('导入的宏', 'Imported macro');
      if (base === 'kv') base = L('kv 宏', 'kv macro');   // "_" 开头与 kv 留给播放器
      const n = M.freeName(base, names);
      await M.writeMacro('fs', n, { ...d, name: n, rev: 1 });
      toast(L(`已导入「${n}」`, `Imported “${n}”`));
    })());
  }

  const group = (where, list) => list.length ? html`<div class="list">${list.map(m => html`<${Item} m=${m} cur=${data.cur} busy=${busy} act=${act} cardOk=${!!data.sd} narrow=${narrow} on=${!['stopped', 'missing', 'error'].includes(playerState(s.apps))} />`)}</div>`
    : html`<div class="list"><div class="empty">${where === 'fs' ? L(html`还没有宏。<br />点「新建」用积木写一个，或者让 Agent 写好传上来。`, html`No macros yet.<br />Choose New to build one with blocks, or have an agent write and upload one.`)
      : L('卡上没有宏。长录制、备份可以放这里。', 'No macros on the card. Use it for long recordings and backups.')}</div></div>`;

  return html`<div class="row"><h1>${L('宏', 'Macros')}</h1><span class="grow"></span>
      <input type="file" accept=".json,application/json" ref=${file} style="display:none" onChange=${importFile} />
      <button class="btn sm ghost" onClick=${() => file.current.click()}><${Icon} n="import" />${L('导入', 'Import')}</button>
      <a class="btn sm" href="#/edit/new"><${Icon} n="plus" />${L('新建', 'New')}</a></div>
    <div style="margin-top:16px"><${Live} /></div>
    <${PlayerNote} style="margin-top:12px" />
    ${err ? html`<div class="note" style="margin-top:16px"><span class="grow">${errText(err)}</span><button class="btn sm ghost" onClick=${load}>${L('重试', 'Try again')}</button></div>`
    : !data ? html`<div class="empty">${L('读取中…', 'Loading…')}</div>`
    : html`<div class="sec"><${Icon} n="macro" />${L('设备', 'Device')} <span class="n">${data.fs.length}</span><span class="right faint hide-sm">${L('单击 BOOT 运行当前宏 · 双击换下一个', 'Click BOOT to run the current macro · Double-click for the next')}</span></div>
      ${group('fs', data.fs)}
      <div class="sec"><${Icon} n="sd" />${L('TF 卡', 'microSD card')} <span class="n">${data.sd ? data.sd.length : ''}</span></div>
      ${data.sd ? group('sd', data.sd) : html`<div class="list"><div class="empty">${L('没插 TF 卡。设备上的宏不受影响。', 'No microSD card. Macros on the device are unaffected.')}</div></div>`}
      <div class="faint" style="font-size:12px;margin-top:14px">${L('当前宏必须在设备上，卡被拔掉 BOOT 照样能用', 'The current macro must be on the device, so BOOT still works with the card removed.')}</div>`}
    ${dlg?.kind === 'rm' && html`<${Confirm} title=${L(`删除「${dlg.m.name}」？`, `Delete “${dlg.m.name}”?`)} text=${L('删除后不能恢复。可以先导出 JSON 备份。', "This can't be undone. Export JSON first to keep a backup.")} ok=${L('删除', 'Delete')}
      onOk=${() => guard(M.removeMacro(dlg.m.where, dlg.m.name).then(() => toast(L('已删除', 'Deleted'))))} onClose=${() => setDlg(null)} />`}
    ${dlg?.kind === 'trial' && html`<${Countdown} m=${dlg.m} onClose=${() => setDlg(null)}
      onDone=${() => { const m = dlg.m; setDlg(null); M.player({ cmd: 'run', name: m.name, where: m.where }).catch(e => toast(errText(e), 'err')); }} />`}`;
}
