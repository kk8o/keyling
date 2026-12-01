// 全站共享状态与轮询：设备信息每 5 秒、监视页状态每 1 秒（已配对时）；页面隐藏时停（docs/web.md 第 4 节）。
import { useEffect, useState } from 'preact/hooks';
import * as api from './api.js';

export const S = { info: null, mon: null, apps: null, online: true, paired: !!api.getKey(), toast: null };

/** 宏播放器的状态：'running' 在跑（单击 BOOT 有效）/ 'stopped' 装了没跑 / 'missing' 没装 / null 还不知道 */
export function playerState(apps) {
  if (!apps) return null;
  if (!(apps.apps || []).some(a => a.id === 'macro')) return 'missing';
  if (apps.running !== 'macro') return 'stopped';
  return apps.state === 'error' ? 'error' : 'running';   // 出错的应用还算「在跑」，但收不到消息、BOOT 也没用
}
const subs = new Set();

export function set(patch) { Object.assign(S, patch); subs.forEach(f => f()); }

/** 订阅整个状态（小站点，够用） */
export function useStore() {
  const [, tick] = useState(0);
  useEffect(() => { const f = () => tick(x => x + 1); subs.add(f); return () => subs.delete(f); }, []);
  return S;
}

let tToast;
export function toast(text, kind = '') { clearTimeout(tToast); set({ toast: { text, kind } }); tToast = setTimeout(() => set({ toast: null }), 3200); }

let n = 0, timer = null;
async function tick() {
  timer = null;
  if (document.hidden) return;
  try {
    if (n % 5 === 0 || !S.info) set({ info: await api.info(), online: true });
    if (S.paired) set({ mon: await api.monitor().catch(e => (e.code === 'no_key' ? null : S.mon)) });
    if (S.paired && (n % 5 === 0 || !S.apps)) set({ apps: await api.getJSON('/v1/apps').catch(() => S.apps) });   // 宏播放器在不在跑
  } catch (e) {
    if (e.code === 'unreachable') set({ online: false });
  }
  n++;
  timer = setTimeout(tick, 1000);
}
export function startPolling() {
  if (!timer) tick();
  document.addEventListener('visibilitychange', () => { if (!document.hidden && !timer) tick(); });
  window.addEventListener('stick-unpaired', () => set({ paired: false, mon: null }));
}
export function refreshNow() { n = 0; if (timer) { clearTimeout(timer); timer = null; } tick(); }
