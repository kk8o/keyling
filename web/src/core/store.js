// 全站共享状态与轮询：设备信息每 5 秒、监视页状态每 1 秒（已配对时）；页面隐藏时停（docs/web.md 第 4 节）。
import { useEffect, useState } from 'preact/hooks';
import * as api from './api.js';
import { _setCur, L } from './i18n.js';

// 网页语言（core/i18n.js）：这个浏览器选过就用它（localStorage），没选过跟设备（/v1/info 的 lang），设备没说就看浏览器语言
export const LANG_LS = 'stick.lang';
export function savedLang() { try { const v = localStorage.getItem(LANG_LS); return v === 'zh' || v === 'en' ? v : null; } catch { return null; } }
const browserLang = () => (((navigator.languages && navigator.languages[0]) || navigator.language || 'zh').toLowerCase().startsWith('zh') ? 'zh' : 'en');

// usbSwitch：正在切 USB 模式时是 { to, at }（切到哪种、几时开始的），整页盖一层「正在切换」；切完或放弃为 null
export const S = { info: null, mon: null, apps: null, online: true, paired: !!api.getKey(), toast: null, lang: savedLang() || browserLang(), usbSwitch: null };
_setCur(S.lang);

/** 宏播放器的状态：'running' 在跑（单击 BOOT 有效）/ 'stopped' 装了没跑 / 'missing' 没装 / null 还不知道 */
export function playerState(apps) {
  if (!apps) return null;
  if (!(apps.apps || []).some(a => a.id === 'macro')) return 'missing';
  if (apps.running !== 'macro') return 'stopped';
  return apps.state === 'error' ? 'error' : 'running';   // 出错的应用还算「在跑」，但收不到消息、BOOT 也没用
}
const subs = new Set();

export function set(patch) {
  if ('lang' in patch && patch.lang !== S.lang) _setCur(patch.lang);
  Object.assign(S, patch);
  subs.forEach(f => f());
}

/** 顶栏换语言：记在这个浏览器里；已配对时设备屏幕一起换（POST /v1/lang）。
 *  返回 'both'（网页与设备都换了）、'web'（没配对，只换网页）或设备回的错误。 */
export async function setLang(lang) {
  try { localStorage.setItem(LANG_LS, lang); } catch { /* 隐私模式：这次照样换，只是不记住 */ }
  set({ lang });
  if (!S.paired) return 'web';
  try { await api.postJSON('/v1/lang', { lang }); return 'both'; } catch (e) { return e; }
}

/** 订阅整个状态（小站点，够用） */
export function useStore() {
  const [, tick] = useState(0);
  useEffect(() => { const f = () => tick(x => x + 1); subs.add(f); return () => subs.delete(f); }, []);
  return S;
}

let tToast;
export function toast(text, kind = '') { clearTimeout(tToast); set({ toast: { text, kind } }); tToast = setTimeout(() => set({ toast: null }), 3200); }

/** 切 USB 模式（顶栏与设置页共用）：设备回复后重启，约 5 秒。从发出到设备回来、模式对上这段时间 S.usbSwitch 有值，
 *  整页盖一层提示、别的都点不到，所以不会重复发；已经在切时再调什么都不做。设备拒绝（如正在发键）抛错，由调用处提示 */
export async function switchUsb(mode) {
  if (S.usbSwitch) return;
  set({ usbSwitch: { to: mode, at: Date.now() } });
  try { await api.postJSON('/v1/usb', { mode }); } catch (e) { set({ usbSwitch: null }); throw e; }
}

let n = 0, timer = null;
async function tick() {
  timer = null;
  if (document.hidden) return;
  try {
    if (n % 5 === 0 || !S.info || S.usbSwitch) {   // 切模式期间每秒问一次：设备一回来就知道
      const info = await api.info();
      const follow = !savedLang() && (info.lang === 'zh' || info.lang === 'en') && info.lang !== S.lang;
      set(follow ? { info, online: true, lang: info.lang } : { info, online: true });
      // 设备说自己没配对，这个浏览器却还存着密钥（重刷固件后常见）：不等请求报错，直接作废
      if (S.paired && info.paired === false) api.dropKey('unpaired');
      if (S.usbSwitch && info.hid && info.hid.usb === S.usbSwitch.to) {   // 切过去了：收起提示、说一声，应用状态重新问
        const pad = S.usbSwitch.to === 'xinput';
        set({ usbSwitch: null, apps: null });
        toast(pad ? L('已切到手柄模式', 'Now in gamepad mode') : L('已切回键盘鼠标模式', 'Back in keyboard and mouse mode'));
      }
    }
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
  window.addEventListener('stick-unpaired', e => {
    set({ paired: false, mon: null, apps: null });
    toast(e.detail === 'bad_mac'
      ? L('设备换过配对密钥，这个浏览器的配对已失效，请重新配对', 'The device has a new pairing key. Pair this browser again.')
      : L('设备上没有配对（重刷过固件？），这个浏览器的配对已失效，请重新配对', 'The device has no pairing (reflashed?). Pair this browser again.'), 'err');
  });
}
export function refreshNow() { n = 0; if (timer) { clearTimeout(timer); timer = null; } tick(); }
