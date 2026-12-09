// 宏数据：设备 /data/macro/、卡上 /stick/data/macro/，当前宏 /data/macro/_current.json（docs/web.md 第 7 节）。
// "_" 开头的文件与 kv.json（播放器的 kv 存储）不是宏。
import * as api from './api.js';
import { L } from './i18n.js';

export const FS_DIR = '/data/macro', SD_DIR = '/stick/data/macro', CURRENT = '/data/macro/_current.json';
export const PLAYER = 'macro';

const isMacro = e => !e.dir && e.name.endsWith('.json') && !/^[._]/.test(e.name) && e.name !== 'kv.json';
const nameOf = f => f.replace(/\.json$/, '');
export const pathOf = (where, name) => `${where === 'sd' ? SD_DIR : FS_DIR}/${name}.json`;

/** 展开 repeat 后的步数 */
export function countSteps(steps = []) {
  let n = 0;
  for (const s of steps) n += s && s.repeat ? s.repeat * countSteps(s.steps) : 1;
  return n;
}

export async function readMacro(where, name) {
  const t = await (where === 'sd' ? api.sdGet : api.fsGet)(pathOf(where, name));
  return JSON.parse(t);
}

export async function writeMacro(where, name, doc) {
  const text = JSON.stringify(doc, null, 1);
  if (new TextEncoder().encode(text).length > 16384) throw new api.ApiError('too_large', L('宏文件超过 16 KB', 'Macro file is over 16 KB'));
  return (where === 'sd' ? api.sdPut : api.fsPut)(pathOf(where, name), text);
}

export const removeMacro = (where, name) => (where === 'sd' ? api.sdDel : api.fsDel)(pathOf(where, name));

/** 当前宏 {where, name, kind?}，没有返回 null。两种模式各记各的（12-09）：_current.json 顶层是播放器上次启动时那个模式的，
 * slots 里是键盘宏、手柄宏各自记着的。want（'keyboard' / 'gamepad'）给了就取这一种的——切了模式、播放器还没重写文件时也对 */
export async function current(want) {
  let c;
  try { c = JSON.parse(await api.fsGet(CURRENT)); } catch (e) { if (e.code === 'not_found') return null; throw e; }
  if (!c || typeof c !== 'object') return null;
  if (want && c.kind && c.kind !== want) c = c.slots && c.slots[want] ? { ...c.slots[want], kind: want } : null;
  return c && typeof c.name === 'string' ? c : null;
}

/** 列两组；sd 为 null 表示没插卡。逐个读 JSON（单任务服务器：顺序读，不并发） */
export async function listAll(withSd = true, want) {
  const out = { fs: [], sd: null, cur: await current(want) };
  const fs = await api.fsList(FS_DIR).catch(e => (e.code === 'not_found' ? { entries: [] } : Promise.reject(e)));
  for (const e of fs.entries.filter(isMacro)) out.fs.push(await summary('fs', nameOf(e.name), e.size));
  const isCur = m => out.cur && out.cur.where === 'fs' && out.cur.name === m.name;
  out.fs.sort((a, b) => isCur(b) - isCur(a) || a.name.localeCompare(b.name, 'zh'));   // 当前宏在最前，其余按名字
  if (withSd) {
    try {
      const sd = await api.sdList(SD_DIR);
      out.sd = [];
      for (const e of sd.entries.filter(isMacro)) out.sd.push(await summary('sd', nameOf(e.name), e.size));
    } catch (e) {
      out.sd = e.code === 'not_found' ? [] : null;   // no_card 等：当没插卡
    }
  }
  return out;
}

async function summary(where, name, size) {
  try {
    const d = await readMacro(where, name);
    return { where, name, size, kind: d.kind === 'gamepad' ? 'gamepad' : 'keyboard', mode: d.mode, steps: countSteps(d.steps), author: d.author, rev: d.rev || 0, note: d.note || '' };
  } catch (e) {
    return { where, name, size, bad: true };
  }
}

/** 发消息给宏播放器；没在跑就先启动它 */
export async function player(cmd) {
  try { return await api.appMsg(cmd); } catch (e) {
    if (e.code !== 'no_app_running') throw e;
    await api.appStart(PLAYER);
    return api.appMsg(cmd);
  }
}

/** 等设备的当前宏换成 (where, name)：播放器分几次回调载入，最多等 timeoutMs。换上了返回 true */
export async function waitCurrent(where, name, timeoutMs = 3000) {
  const t0 = Date.now();
  while (Date.now() - t0 < timeoutMs) {
    const c = await current().catch(() => null);
    if (c && c.where === where && c.name === name) return true;
    await new Promise(r => setTimeout(r, 250));
  }
  return false;
}

/** 新名字：重名就加「副本」「副本 2」…（英文 copy、copy 2） */
export function freeName(base, taken) {
  if (!taken.includes(base)) return base;
  for (let i = 1; ; i++) { const n = `${base} ${L('副本', 'copy')}${i > 1 ? ' ' + i : ''}`; if (!taken.includes(n)) return n; }
}
