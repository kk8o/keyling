// 设备接口客户端（浏览器）：签名同 host/stick/client.py；nonce 用回复头 X-Stick-Nonce 缓存，省一次请求。
// 同源访问设备，不跨域。HTTP 服务是单任务：别并发太多，别长轮询（docs/web.md 第 4 节）。
import { sha256, sign, hex, unhex, utf8, EMPTY_SHA } from './sha256.js';

const KEY_LS = 'stick.key';
const NONCE_MAX_AGE = 50000;   // 设备 nonce 60 秒过期，留余量

// 页面上显示错误一律经 ui.js 的 errText（按 code 取当前语言）；这里的中文 message 只是兜底。
// i18n.js 不引用别的模块，这里要用 L() 可以直接 import。
export class ApiError extends Error {
  constructor(code, message, status) { super(message || code); this.code = code; this.status = status; }
}

export function getKey() {
  try { const h = localStorage.getItem(KEY_LS); return h && /^[0-9a-f]{64}$/.test(h) ? unhex(h) : null; } catch { return null; }
}
export function setKey(h) { try { h ? localStorage.setItem(KEY_LS, h) : localStorage.removeItem(KEY_LS); } catch {} }

/**
 * 本地密钥作废：清掉，页面回到未配对（store.js 听 stick-unpaired，提示重新配对）。
 * why：'unpaired' 设备上没有配对密钥（重刷固件、全新安装后），'bad_mac' 设备换过钥（别的浏览器或电脑重新配对过）。
 */
export function dropKey(why) {
  if (!getKey()) return;
  setKey(null);
  nonces = [];
  window.dispatchEvent(new CustomEvent('stick-unpaired', { detail: why }));
}

let nonces = [];
function takeNonce() {
  const now = Date.now();
  while (nonces.length) { const n = nonces.pop(); if (now - n.at < NONCE_MAX_AGE) return n.v; }
  return null;
}
async function freshNonce() {
  const r = await fetch('/v1/nonce', { cache: 'no-store' });
  const j = await r.json();
  if (!j.nonce) throw new ApiError('bad_response', '没拿到 nonce');
  return j.nonce;
}

/** 路径参数编码：同 Python quote(path, safe='/') 的效果，签名对的就是发出去的这串 */
export const qpath = p => encodeURIComponent(p).replace(/%2F/g, '/');

/**
 * 发请求。opts：json（对象）| body（Uint8Array / 字符串）、auth（默认 true）。返回 Response；4xx/5xx 抛 ApiError。
 */
export async function req(method, uri, { json, body, auth = true } = {}) {
  const headers = {};
  let data = null;
  if (json !== undefined) { data = utf8(JSON.stringify(json)); headers['Content-Type'] = 'application/json'; }
  else if (body !== undefined) { data = typeof body === 'string' ? utf8(body) : body; headers['Content-Type'] = 'application/octet-stream'; }
  const sha = data ? hex(sha256(data)) : EMPTY_SHA;
  headers['X-Stick-Sha256'] = sha;
  for (let attempt = 0; attempt < 2; attempt++) {
    let cached = false;
    if (auth) {
      const key = getKey();
      if (!key) throw new ApiError('no_key', '这个浏览器还没配对');
      let n = takeNonce();
      cached = !!n;
      n = n || await freshNonce();
      headers.Authorization = `Stick ${n}:${sign(key, method, uri, n, sha)}`;
    }
    let r;
    try {
      r = await fetch(uri, { method, headers, body: data, cache: 'no-store' });
    } catch (e) {
      throw new ApiError('unreachable', '连不上设备');
    }
    const nn = r.headers.get('X-Stick-Nonce');
    if (nn) { nonces.push({ v: nn, at: Date.now() }); nonces = nonces.slice(-8); }
    if (r.ok) return r;
    const j = await r.json().catch(() => ({}));
    if (cached && attempt === 0 && r.status === 401 && j.error === 'bad_nonce') continue;   // 缓存的 nonce 被挤掉：换一个重发
    // 设备不认这把密钥：没配对过（403 unpaired，重刷过）或换过钥（401 bad_mac）。作废本地密钥，页面回到未配对
    if (auth && (j.error === 'bad_mac' || j.error === 'unpaired')) dropKey(j.error);
    throw new ApiError(j.error || `http_${r.status}`, j.message || '', r.status);
  }
}

export const getJSON = (uri, o) => req('GET', uri, o).then(r => r.json());
export const postJSON = (uri, json, o) => req('POST', uri, { ...o, json }).then(r => r.json());

// ---- 常用 ----
export const info = () => getJSON('/v1/info', { auth: false });
export const monitor = () => getJSON('/v1/monitor');
export const fsList = path => getJSON(`/v1/fs/list?path=${qpath(path)}`);
export const fsGet = path => req('GET', `/v1/fs?path=${qpath(path)}`).then(r => r.text());
export const fsPut = (path, text) => req('PUT', `/v1/fs?path=${qpath(path)}`, { body: text });
export const fsDel = path => req('DELETE', `/v1/fs?path=${qpath(path)}`);
export const sdList = path => getJSON(`/v1/sd/list?path=${qpath(path)}`);
export const sdGet = path => req('GET', `/v1/sd?path=${qpath(path)}`).then(r => r.text());
export const sdPut = (path, text) => req('PUT', `/v1/sd?path=${qpath(path)}&offset=0&final=1`, { body: text });
export const sdDel = path => req('DELETE', `/v1/sd?path=${qpath(path)}`);
export const appMsg = data => postJSON('/v1/apps/msg', { data });
export const appStart = id => postJSON('/v1/apps/start', { id });

// ---- 配对（开放接口；人在设备上单击 BOOT 允许） ----
export const pairStart = name => postJSON('/v1/pair', { name }, { auth: false });
export const pairPoll = id => getJSON(`/v1/pair?id=${encodeURIComponent(id)}`, { auth: false });

/** 浏览器名字，配对时显示在设备屏幕上（≤ 32 字节） */
export function clientName() {
  const ua = navigator.userAgent;
  const b = /Edg\//.test(ua) ? 'Edge' : /Chrome\//.test(ua) ? 'Chrome' : /Firefox\//.test(ua) ? 'Firefox' : /Safari\//.test(ua) ? 'Safari' : (document.documentElement.lang === 'en' ? 'Browser' : '浏览器');
  const os = /Windows/.test(ua) ? 'Windows' : /Mac OS/.test(ua) ? 'Mac' : /Android/.test(ua) ? 'Android' : /iPhone|iPad/.test(ua) ? 'iOS' : '';
  return os ? `${b} · ${os}` : b;   // 设备屏幕一行放得下
}
