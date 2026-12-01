// 积木编辑器（#/edit/fs/<宏名>、#/edit/sd/<宏名>、#/edit/new）：竖排积木，重复可嵌套；按键可录，也能整段录；
// 校验同 host/stick/macro.py（core/macro-check.js），出错的积木标红；保存前核对 rev，被别人（Agent）改过就问。
import { useEffect, useRef, useState } from 'preact/hooks';
import { html, Icon, Sheet, errText, download } from '../core/ui.js';
import { useStore, toast } from '../core/store.js';
import * as M from '../core/macros.js';
import { validate, nameError, countSteps, expandCount, estimateMs } from '../core/macro-check.js';
import * as api from '../core/api.js';
import { L } from '../core/i18n.js';

const KB = 'var(--accent)', MS = 'var(--ok)', FLOW = 'var(--accent2)';
// t 是积木标题，渲染时取（跟语言变）
const KIND = {
  key: { t: () => L('按键', 'Key'), ic: 'kbd', c: KB, make: () => ({ key: 'enter' }) },
  type: { t: () => L('打字', 'Type'), ic: 'text', c: KB, make: () => ({ type: 'hello' }) },
  down: { t: () => L('按住', 'Key down'), ic: 'kbd', c: KB, make: () => ({ down: 'shift' }) },
  up: { t: () => L('松开', 'Key up'), ic: 'kbd', c: KB, make: () => ({ up: 'shift' }) },
  wait: { t: () => L('等待', 'Wait'), ic: 'clock', c: FLOW, make: () => ({ wait: 500 }) },
  repeat: { t: () => L('重复', 'Repeat'), ic: 'repeat', c: FLOW, make: () => ({ repeat: 3, steps: [{ key: 'tab' }] }) },
  moveto: { t: () => L('移到', 'Move to'), ic: 'mouse', c: MS, make: () => ({ moveto: [50, 50] }) },
  move: { t: () => L('移动', 'Move'), ic: 'mouse', c: MS, make: () => ({ move: [100, 0] }) },
  click: { t: () => L('点击', 'Click'), ic: 'mouse', c: MS, make: () => ({ click: 'left' }) },
  scroll: { t: () => L('滚轮', 'Scroll'), ic: 'mouse', c: MS, make: () => ({ scroll: -3 }) },
  press: { t: () => L('按住鼠标', 'Mouse down'), ic: 'mouse', c: MS, make: () => ({ press: 'left' }) },
  release: { t: () => L('松开鼠标', 'Mouse up'), ic: 'mouse', c: MS, make: () => ({ release: 'left' }) },
};
const ADD_ORDER = ['key', 'type', 'wait', 'click', 'moveto', 'move', 'scroll', 'repeat', 'down', 'up', 'press', 'release'];
const BTN = () => ({ left: L('左键', 'Left'), right: L('右键', 'Right'), middle: L('中键', 'Middle'), back: L('后退键', 'Back'), forward: L('前进键', 'Forward') });
const kindOf = s => Object.keys(KIND).find(k => k in s);
const pstr = path => path.map(i => `steps[${i}]`).join('.');

// 浏览器 KeyboardEvent.code → 87 键名（小写写法同 SDK 计划）
const CODE = { Enter: 'enter', Escape: 'esc', Backspace: 'backspace', Tab: 'tab', Space: 'space', Minus: 'minus', Equal: 'equal',
  BracketLeft: 'lbracket', BracketRight: 'rbracket', Backslash: 'backslash', Semicolon: 'semicolon', Quote: 'quote', Backquote: 'grave',
  Comma: 'comma', Period: 'period', Slash: 'slash', CapsLock: 'capslock', PrintScreen: 'printscreen', ScrollLock: 'scrolllock',
  Pause: 'pause', Insert: 'insert', Home: 'home', PageUp: 'pgup', Delete: 'delete', End: 'end', PageDown: 'pgdn',
  ArrowRight: 'right', ArrowLeft: 'left', ArrowDown: 'down', ArrowUp: 'up', ContextMenu: 'menu' };
const MODCODE = { ControlLeft: 'lctrl', ControlRight: 'rctrl', ShiftLeft: 'lshift', ShiftRight: 'rshift', AltLeft: 'lalt', AltRight: 'ralt', MetaLeft: 'lgui', MetaRight: 'rgui' };
function keyName(code) {
  if (CODE[code]) return CODE[code];
  let m = code.match(/^Key([A-Z])$/) || code.match(/^Digit(\d)$/) || code.match(/^(F(?:[1-9]|1[0-2]))$/);
  return m ? m[1].toLowerCase() : null;
}
function comboOf(e) {
  const name = keyName(e.code);
  if (!name) return null;
  const mods = [e.ctrlKey && 'ctrl', e.shiftKey && 'shift', e.altKey && 'alt', e.metaKey && 'gui'].filter(Boolean);
  return [...mods, name].join('+');
}
const caps = combo => combo.split('+').map(p => p || '+');

// ---- 文档操作（宏很小，整份深拷贝再改） ----
const clone = d => JSON.parse(JSON.stringify(d));
function listAt(doc, parent) { let l = doc.steps; for (const i of parent) l = l[i].steps; return l; }

/** 整段录制：可打字符并进打字积木，其它是按键积木；两次按键隔 0.3 秒以上插等待（按 50 ms 取整） */
function useRecorder(onStep) {
  const [on, setOn] = useState(false);
  const last = useRef(0);
  useEffect(() => {
    if (!on) return;
    last.current = 0;
    const kd = e => {
      if (MODCODE[e.code]) return;
      e.preventDefault();
      const now = performance.now();
      const gap = last.current ? now - last.current : 0;
      last.current = now;
      const ch = e.key.length === 1 && !e.ctrlKey && !e.altKey && !e.metaKey && e.key >= ' ' && e.key <= '~' ? e.key : null;
      const combo = ch ? null : comboOf(e);
      if (!ch && !combo) { toast(L(`${e.code} 不在标准 87 键里，没录`, `${e.code} is not in the 87-key set; skipped`), 'err'); return; }
      onStep(ch, combo, gap >= 300 ? Math.min(600000, Math.round(gap / 50) * 50) : 0);
    };
    addEventListener('keydown', kd, true);
    return () => removeEventListener('keydown', kd, true);
  }, [on]);
  return [on, setOn];
}

function KeyField({ value, onChange }) {
  const [rec, setRec] = useState(false);
  const [edit, setEdit] = useState(false);
  const mod = useRef(null);
  useEffect(() => {
    if (!rec) return;
    const kd = e => {
      e.preventDefault(); e.stopPropagation();
      if (MODCODE[e.code]) { mod.current = MODCODE[e.code]; return; }
      mod.current = null;
      const c = comboOf(e);
      if (c) { onChange(c); setRec(false); } else toast(L(`${e.code} 不在标准 87 键里`, `${e.code} is not in the 87-key set`), 'err');
    };
    const ku = e => { if (MODCODE[e.code] && mod.current === MODCODE[e.code]) { onChange(mod.current); setRec(false); } };
    addEventListener('keydown', kd, true); addEventListener('keyup', ku, true);
    return () => { removeEventListener('keydown', kd, true); removeEventListener('keyup', ku, true); };
  }, [rec]);
  if (edit) return html`<input class="w" value=${value} autofocus onBlur=${() => setEdit(false)} onKeyDown=${e => e.key === 'Enter' && setEdit(false)}
    onInput=${e => onChange(e.target.value)} placeholder=${L('如 ctrl+shift+s', 'e.g. ctrl+shift+s')} />`;
  return html`<span class="row" style="gap:4px;flex-wrap:wrap;cursor:text" title=${L('点一下手动改', 'Click to edit')} onClick=${() => setEdit(true)}>
      ${rec ? html`<span class="rec row" style="font-size:13px"><${Icon} n="rec" />${L('按下要录的键…', 'Press a key…')}</span>`
        : caps(value || '').map((p, i) => html`${i ? html`<span class="plus">+</span>` : ''}<span class="cap">${p.toUpperCase()}</span>`)}</span>
    <button class="btn sm ghost" onClick=${() => setRec(!rec)}>${rec ? L('取消', 'Cancel') : L('录键', 'Record key')}</button>`;
}

function Pad({ v, onChange }) {
  const set = e => {
    const r = e.currentTarget.getBoundingClientRect();
    const k = x => Math.round(Math.min(100, Math.max(0, x)) * 10) / 10;
    onChange([k((e.clientX - r.left) / r.width * 100), k((e.clientY - r.top) / r.height * 100)]);
  };
  return html`<div class="pad" title=${L('点一下设位置（主屏百分比）', 'Click to set the position (% of primary display)')} onClick=${set}><i style=${`left:${v[0]}%;top:${v[1]}%`} /></div>`;
}

const num = (v, f) => e => { const n = e.target.value === '' ? '' : Number(e.target.value); f(Number.isFinite(n) ? n : v); };

function Fields({ s, set }) {
  const k = kindOf(s);
  if (k === 'key') return html`<${KeyField} value=${s.key} onChange=${v => set({ ...s, key: v })} />`;
  if (k === 'down' || k === 'up') return html`<input class="w" list="keynames" value=${s[k]} onInput=${e => set({ ...s, [k]: e.target.value })} placeholder=${L('如 shift、a', 'e.g. shift, a')} />`;
  if (k === 'type') return html`<input class="w" value=${s.type} maxlength="1000" onInput=${e => set({ ...s, type: e.target.value })} placeholder=${L('只能英文和符号', 'English letters and symbols only')} />`;
  if (k === 'wait') {
    const range = Array.isArray(s.wait);
    return html`${range ? html`<input class="n" type="number" min="0" value=${s.wait[0]} onInput=${num(0, n => set({ ...s, wait: [n, s.wait[1]] }))} />
        <span class="dim">${L('到', 'to')}</span><input class="n" type="number" min="0" value=${s.wait[1]} onInput=${num(0, n => set({ ...s, wait: [s.wait[0], n] }))} />`
      : html`<input class="n" type="number" min="0" value=${s.wait} onInput=${num(0, n => set({ ...s, wait: n }))} />`}
      <span class="dim">${L('毫秒', 'ms')}</span><label class="row dim" style="font-size:13px;gap:4px"><input type="checkbox" checked=${range}
        onChange=${() => set({ ...s, wait: range ? s.wait[0] : [s.wait, Math.max(s.wait, s.wait * 2 || 500)] })} />${L('随机', 'Random')}</label>`;
  }
  if (k === 'move') return html`<span class="dim">${L('横', 'X')}</span><input class="n" type="number" value=${s.move[0]} onInput=${num(0, n => set({ ...s, move: [n, s.move[1]] }))} />
    <span class="dim">${L('竖', 'Y')}</span><input class="n" type="number" value=${s.move[1]} onInput=${num(0, n => set({ ...s, move: [s.move[0], n] }))} /><span class="faint" style="font-size:12px">${L('像素，右 / 下为正', 'px, right / down positive')}</span>`;
  if (k === 'moveto') return html`<span class="dim">${L('主屏', 'Screen')}</span><input class="n" type="number" step="0.1" value=${s.moveto[0]} onInput=${num(0, n => set({ ...s, moveto: [n, s.moveto[1]] }))} />
    <span class="dim">${L('%，', '%,')}</span><input class="n" type="number" step="0.1" value=${s.moveto[1]} onInput=${num(0, n => set({ ...s, moveto: [s.moveto[0], n] }))} /><span class="dim">%</span>`;
  if (k === 'click') return html`<select value=${s.click} onChange=${e => set({ ...s, click: e.target.value })}>${Object.entries(BTN()).map(([v, t]) => html`<option value=${v}>${t}</option>`)}</select>
    <select value=${s.n || 1} onChange=${e => { const n = +e.target.value; const o = { ...s }; if (n > 1) o.n = n; else delete o.n; set(o); }}>
      ${[1, 2, 3].map(n => html`<option value=${n}>${n === 1 ? L('单击', 'Single') : n === 2 ? L('双击', 'Double') : L('三击', 'Triple')}</option>`)}</select>`;
  if (k === 'press' || k === 'release') return html`<select value=${s[k]} onChange=${e => set({ ...s, [k]: e.target.value })}>${Object.entries(BTN()).map(([v, t]) => html`<option value=${v}>${t}</option>`)}</select>
    <span class="faint" style="font-size:12px">${k === 'press' ? L('之后的移动带着按键走（拖动、画线）', 'Later moves drag with the button held') : ''}</span>`;
  if (k === 'scroll') return html`<input class="n" type="number" value=${s.scroll} onInput=${num(0, n => set({ ...s, scroll: n }))} /><span class="faint" style="font-size:12px">${L('格，正数向上', 'notches, positive is up')}</span>`;
  if (k === 'repeat') return html`<input class="n" type="number" min="1" max="1000" value=${s.repeat} onInput=${num(1, n => set({ ...s, repeat: n }))} /><span class="dim">${L('次', 'times')}</span>`;
  return html`<span class="err">${L('不认识的步骤', 'Unknown step')}</span>`;
}

function Block({ s, path, errs, ops, depth }) {
  const k = kindOf(s), K = KIND[k] || { t: () => '?', ic: 'guide', c: 'var(--red)' };
  const key = pstr(path);
  const mine = errs.filter(e => e.path === key || e.path === key + '.steps');
  const [lbl, setLbl] = useState('label' in s);
  const set = v => ops.set(path, v);
  return html`<div class=${'blk' + (mine.length ? ' bad' : '')} style=${`--c:${K.c}`}>
    <div class="hd"><span class="kind"><${Icon} n=${K.ic} />${K.t()}</span><${Fields} s=${s} set=${set} />
      <span class="ctl">
        <button title=${L('上移', 'Move up')} onClick=${() => ops.move(path, -1)}><${Icon} n="up" /></button>
        <button title=${L('下移', 'Move down')} onClick=${() => ops.move(path, 1)}><${Icon} n="down" /></button>
        <button title=${L('复制', 'Duplicate')} onClick=${() => ops.dup(path)}><${Icon} n="copy" /></button>
        ${k !== 'repeat' && depth < 3 && html`<button title=${L('放进重复', 'Wrap in repeat')} onClick=${() => ops.wrap(path)}><${Icon} n="repeat" /></button>`}
        ${path.length > 1 && html`<button title=${L('移出重复', 'Move out of repeat')} onClick=${() => ops.unwrapOne(path)}><${Icon} n="back" /></button>`}
        <button title=${L('删除', 'Delete')} onClick=${() => ops.del(path)}><${Icon} n="trash" /></button></span></div>
    ${k === 'moveto' && html`<${Pad} v=${s.moveto} onChange=${v => set({ ...s, moveto: v })} />`}
    ${lbl ? html`<input class="lbl" placeholder=${L('名称（显示在设备屏幕上，最长 8 个汉字）', 'Label on the device screen, up to 24 characters')} value=${s.label || ''}
        onInput=${e => { const o = { ...s }; if (e.target.value) o.label = e.target.value; else delete o.label; set(o); }} />`
      : html`<button class="link" style="font-size:12px;padding:2px 0" onClick=${() => setLbl(true)}>${L('+ 名称', '+ Label')}</button>`}
    ${mine.map(e => html`<div class="msg">${e.msg}</div>`)}
    ${k === 'repeat' && html`<div class="inner"><${List} steps=${s.steps || []} parent=${path} errs=${errs} ops=${ops} depth=${depth + 1} /></div>`}
  </div>`;
}

function List({ steps, parent, errs, ops, depth }) {
  return html`<div class="blocks">${steps.map((s, i) => html`<${Block} s=${s} path=${[...parent, i]} errs=${errs} ops=${ops} depth=${depth} />`)}
    <div class="add">${ADD_ORDER.filter(k => k !== 'repeat' || depth < 3).map(k => html`<button onClick=${() => ops.add(parent, KIND[k].make())}>
      <${Icon} n=${KIND[k].ic} />${KIND[k].t()}</button>`)}</div></div>`;
}

function Conflict({ name, theirs, mine, onLoad, onCopy, onForce, onClose }) {
  return html`<${Sheet} onClose=${onClose}><div class="row"><${Icon} n="bot" cls="warn" /><h2>${L(`「${name}」已被修改`, `“${name}” was changed`)}</h2></div>
    <p class="dim" style="font-size:14px">${L(`你打开之后，设备上的这个宏又被保存过（现在是第 ${theirs} 版，你改的是第 ${mine} 版），多半是 Agent 改的。`,
      `This macro was saved on the device after you opened it, most likely by an agent. The device has version ${theirs}; you're editing version ${mine}.`)}</p>
    <div class="stack" style="gap:8px;margin-top:14px"><button class="btn" onClick=${onLoad}>${L('放弃我的修改，载入设备上的版本', 'Discard my changes and load the device version')}</button>
      <button class="btn ghost" onClick=${onCopy}>${L('另存为副本', 'Save as copy')}</button><button class="btn danger" onClick=${onForce}>${L('用我的覆盖', 'Overwrite with mine')}</button></div><//>`;
}

function parseHash() {
  const m = location.hash.match(/^#\/edit\/(fs|sd)\/(.+)$/);
  return m ? { where: m[1], name: decodeURIComponent(m[2]) } : { where: 'fs', name: null };
}

export default function Edit({ pair }) {
  const s = useStore();
  const [src] = useState(parseHash);
  const [doc, setDoc] = useState(null);
  const [base, setBase] = useState(null);       // 打开时的 rev 与文本（判断改没改、冲突）
  const [busy, setBusy] = useState(false);
  const [dlg, setDlg] = useState(null);
  const [showJson, setShowJson] = useState(false);

  useEffect(() => {
    if (!s.paired) return;
    if (!src.name) { const d = { v: 1, name: '', mode: 'once', author: 'blocks', rev: 0, steps: [] }; setDoc(d); setBase({ rev: 0, text: JSON.stringify(d) }); return; }
    M.readMacro(src.where, src.name).then(d => { setDoc(d); setBase({ rev: d.rev || 0, text: JSON.stringify(d) }); },
      e => { toast(errText(e), 'err'); location.hash = '#/macros'; });
  }, [s.paired]);
  const dirty = doc && base && JSON.stringify(doc) !== base.text;
  useEffect(() => {
    const f = e => { if (dirty) { e.preventDefault(); e.returnValue = ''; } };
    addEventListener('beforeunload', f); return () => removeEventListener('beforeunload', f);
  }, [dirty]);

  const upd = fn => setDoc(d => { const n = clone(d); fn(n); return n; });
  const ops = {
    set: (path, v) => upd(d => { listAt(d, path.slice(0, -1))[path.at(-1)] = v; }),
    add: (parent, step) => upd(d => { listAt(d, parent).push(step); }),
    del: path => upd(d => { listAt(d, path.slice(0, -1)).splice(path.at(-1), 1); }),
    dup: path => upd(d => { const l = listAt(d, path.slice(0, -1)); l.splice(path.at(-1) + 1, 0, clone(l[path.at(-1)])); }),
    move: (path, dir) => upd(d => {
      const l = listAt(d, path.slice(0, -1)), i = path.at(-1), j = i + dir;
      if (j < 0 || j >= l.length) return;
      [l[i], l[j]] = [l[j], l[i]];
    }),
    wrap: path => upd(d => { const l = listAt(d, path.slice(0, -1)), i = path.at(-1); l[i] = { repeat: 2, steps: [l[i]] }; }),
    unwrapOne: path => upd(d => {   // 把这一步从所在的重复里挪到重复的下面
      const parent = path.slice(0, -1), l = listAt(d, parent), [st] = l.splice(path.at(-1), 1);
      const outer = listAt(d, parent.slice(0, -1));
      outer.splice(parent.at(-1) + 1, 0, st);
      if (!l.length) outer.splice(parent.at(-1), 1);   // 重复空了就去掉
    }),
  };
  const [rec, setRec] = useRecorder((ch, combo, gap) => upd(d => {
    if (gap) d.steps.push({ wait: gap });
    const last = d.steps.at(-1);
    if (ch && last && 'type' in last && !gap) last.type += ch;
    else d.steps.push(ch ? { type: ch } : { key: combo });
  }));

  if (!s.paired) return html`<div class="note"><${Icon} n="key" cls="warn" /><span class="grow">${L('配对后才能编辑宏。', 'Pair this browser to edit macros.')}</span><button class="btn sm" onClick=${pair}>${L('配对', 'Pair')}</button></div>`;
  if (!doc) return html`<div class="empty">${L('读取中…', 'Loading…')}</div>`;

  const errs = validate({ ...doc, name: doc.name || undefined });
  const nameErr = nameError(doc.name);
  const ok = !errs.length && !nameErr;
  const secs = Math.round(estimateMs(doc.steps) / 100) / 10;

  async function save(force = false, asName = null, baseRev = base.rev) {
    setBusy(true);
    try {
      const where = src.where;
      const list = await (where === 'sd' ? api.sdList(M.SD_DIR) : api.fsList(M.FS_DIR)).catch(e => (e.code === 'not_found' ? { entries: [] } : Promise.reject(e)));
      const taken = list.entries.map(e => e.name.replace(/\.json$/, ''));
      // 另存为副本：新名字（重名自动加编号），原来的文件不动；改名：写新的再删旧的
      const name = asName ? M.freeName(asName, taken) : doc.name;
      const renamed = !asName && src.name && name !== src.name;
      if (!asName && taken.includes(name) && (!src.name || renamed)) { toast(L(`已有叫「${name}」的宏，换个名字`, `A macro named “${name}” already exists. Choose another name.`), 'err'); return; }
      if (src.name && !asName && !force) {   // 同名保存与改名都先核对：设备上的版本还是不是打开时那一版
        const cur = await M.readMacro(where, src.name).catch(() => null);
        if (cur && (cur.rev || 0) !== baseRev) { setDlg({ theirs: cur.rev || 0, cur }); return; }
      }
      const out = { ...doc, name, author: 'blocks', rev: (asName ? 0 : baseRev) + 1 };
      await M.writeMacro(where, name, out);
      if (renamed) {
        await M.removeMacro(where, src.name);
        const c = await M.current().catch(() => null);
        if (c && c.where === where && c.name === src.name) await M.player({ cmd: 'select', name, where }).catch(() => {});
      }
      await M.player({ cmd: 'reload' }).catch(() => {});
      toast(L(`已保存「${name}」（第 ${out.rev} 版）`, `Saved “${name}” (version ${out.rev})`));
      setDoc(out); setBase({ rev: out.rev, text: JSON.stringify(out) });
      if (!src.name || renamed || asName) location.replace(`#/edit/${where}/${encodeURIComponent(name)}`), location.reload();
    } catch (e) { toast(errText(e), 'err'); } finally { setBusy(false); }
  }
  const back = () => { if (!dirty || confirm(L('还没保存，确定离开？', 'You have unsaved changes. Leave anyway?'))) location.hash = '#/macros'; };
  const trial = () => {
    if (dirty) return toast(L('先保存再试运行', 'Save before a test run'), 'err');
    if (confirm(L('3 秒后开始按键，会打进当前前台窗口。确定？', 'Keys start in 3 seconds and go to the current foreground window. Continue?'))) setTimeout(() => M.player({ cmd: 'run', name: doc.name, where: src.where }).catch(e => toast(errText(e), 'err')), 3000);
  };

  return html`<datalist id="keynames">${['shift', 'ctrl', 'alt', 'gui', 'rshift', 'rctrl', 'ralt', 'rgui', 'a', 'tab', 'enter', 'space'].map(k => html`<option value=${k} />`)}</datalist>
    <div class="row" style="margin-bottom:14px;flex-wrap:wrap">
      <button class="btn sm ghost icon-only" title=${L('回到宏列表', 'Back to macros')} onClick=${back}><${Icon} n="back" /></button>
      <input style="width:auto;flex:1;min-width:160px;font-size:18px;font-weight:600" placeholder=${L('宏名', 'Macro name')} value=${doc.name} maxlength="48"
        onInput=${e => setDoc({ ...doc, name: e.target.value })} />
      <span class="seg"><button class=${doc.mode !== 'loop' ? 'on' : ''} onClick=${() => setDoc({ ...doc, mode: 'once' })}>${L('单次', 'Once')}</button>
        <button class=${doc.mode === 'loop' ? 'on loop' : ''} onClick=${() => setDoc({ ...doc, mode: 'loop' })}>LOOP</button></span>
      <button class="btn sm" disabled=${!ok || busy || !dirty} onClick=${() => save()}>${busy ? L('保存中…', 'Saving…') : dirty ? L('保存', 'Save') : L('已保存', 'Saved')}</button>
    </div>
    ${nameErr && doc.name !== '' && html`<div class="err" style="font-size:13px;margin:-6px 0 10px">${nameErr}</div>`}
    <div class="ed">
      <div>
        ${doc.steps.length === 0 && html`<div class="list" style="margin-bottom:10px"><div class="empty">${L('从下面加积木，或者点右边的「录制」直接按键。', 'Add blocks below, or use Record to capture keys.')}</div></div>`}
        <${List} steps=${doc.steps} parent=${[]} errs=${errs} ops=${ops} depth=${0} />
      </div>
      <div class="aside stack">
        <div class="card"><div class="kv" style="border-top:0"><span>${L('模式', 'Mode')}</span><span>${doc.mode === 'loop' ? L('LOOP：单击开始，再单击停止', 'LOOP: click BOOT to start, again to stop') : L('单次：单击跑一遍', 'Once: click BOOT to run once')}</span></div>
          <div class="kv"><span>${L('步数', 'Steps')}</span><span>${L(`${countSteps(doc.steps)}（展开 ${expandCount(doc.steps)}）`, `${countSteps(doc.steps)} (${expandCount(doc.steps)} expanded)`)}</span></div>
          <div class="kv"><span>${L('一轮约', 'Run time')}</span><span>${L(`${secs} 秒`, `~${secs} s`)}</span></div>
          <div class="kv"><span>${L('位置', 'Location')}</span><span>${src.where === 'sd' ? L('TF 卡', 'microSD card') : L('设备', 'Device')}${src.name ? '' : L('（新建）', ' (new)')}</span></div>
          ${errs.filter(e => !e.path.startsWith('steps[')).map(e => html`<div class="err" style="font-size:13px;margin-top:6px">${e.msg}</div>`)}
          ${errs.some(e => e.path.startsWith('steps[')) && html`<div class="err" style="font-size:13px;margin-top:6px">${(n => L(`有 ${n} 处要改（标红的积木）`, `${n} ${n === 1 ? 'block needs' : 'blocks need'} fixing (in red)`))(errs.filter(e => e.path.startsWith('steps[')).length)}</div>`}
        </div>
        <div class="card"><div class="row"><h2 class="grow">${L('录制', 'Record')}</h2>
            <button class=${'btn sm' + (rec ? ' danger' : '')} onClick=${() => setRec(!rec)}><${Icon} n="rec" />${rec ? L('停止', 'Stop') : L('开始', 'Start')}</button></div>
          <p class="dim" style="font-size:13px;margin:6px 0 0">${rec ? L(html`<span class="rec">正在录：在这个页面里按键，</span>字母并进打字，其它变成按键，停顿超过 0.3 秒插等待。`,
              html`<span class="rec">Recording: press keys on this page. </span>Letters go into Type, other keys become Key, pauses over 0.3 s add a Wait.`)
            : L('在这个页面里按键，自动加到最后。浏览器自己占用的组合键（如 Ctrl+W）录不到，可以手动加。',
              'Press keys on this page to add them at the end. Shortcuts the browser keeps, such as Ctrl+W, can\'t be recorded; add them by hand.')}</p></div>
        <div class="card"><div class="row" style="flex-wrap:wrap">
            <button class="btn sm ghost" disabled=${!src.name} onClick=${trial}><${Icon} n="play" />${L('试运行', 'Test run')}</button>
            <button class="btn sm ghost" onClick=${() => download(`${doc.name || L('宏', 'macro')}.json`, JSON.stringify(doc, null, 2))}><${Icon} n="export" />${L('导出', 'Export')}</button>
            <button class="btn sm ghost" onClick=${() => setShowJson(!showJson)}>${showJson ? L('收起 JSON', 'Hide JSON') : L('看 JSON', 'View JSON')}</button></div>
          ${showJson && html`<div class="code" style="margin-top:10px;max-height:40vh;overflow:auto">${JSON.stringify(doc, null, 2)}</div>`}</div>
      </div>
    </div>
    ${dlg && html`<${Conflict} name=${doc.name} theirs=${dlg.theirs} mine=${base.rev} onClose=${() => setDlg(null)}
      onLoad=${() => { setDoc(dlg.cur); setBase({ rev: dlg.cur.rev || 0, text: JSON.stringify(dlg.cur) }); setDlg(null); toast(L('已载入设备上的版本', 'Loaded the device version')); }}
      onCopy=${() => { setDlg(null); save(true, src.name || doc.name); }}
      onForce=${() => { const r = dlg.theirs; setDlg(null); save(true, null, r); }} />`}`;
}
