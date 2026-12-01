// 接口页：按 web/spec/api.json 列出全部接口，选中看说明、填参数、在线调用（签名由浏览器做，见 core/sha256.js）。
// 会按键 / 重启 / 让设备离线 / 改删数据的接口要先勾「我知道」；二进制体的接口只给说明（用命令行 stick）。
import { useEffect, useMemo, useRef, useState } from 'preact/hooks';
import { html, Icon, copyText, kb } from '../core/ui.js';
import { useStore, toast } from '../core/store.js';
import * as api from '../core/api.js';
import SPEC from '../../spec/api.json';

const RISK = {
  keys: '会往电脑前台窗口发按键或鼠标动作。先切到要操作的窗口；BOOT 可以急停。',
  reboot: '设备会重启，网页断开十几秒。',
  offline: '设备可能离开当前网络，这个网页会连不上。',
  data: '会改写或删除设备上的数据，不能撤销。',
};
const AUTH = { open: '开放', hmac: '要配对' };
const keyOf = it => `${it.m} ${it.p}`;

function rgb565ToCanvas(buf, canvas) {
  const W = 320, H = 172, d = new DataView(buf);
  if (buf.byteLength < W * H * 2) return false;
  canvas.width = W; canvas.height = H;
  const ctx = canvas.getContext('2d'), img = ctx.createImageData(W, H);
  for (let i = 0; i < W * H; i++) {
    const v = d.getUint16(i * 2, true);
    img.data[i * 4] = ((v >> 11) & 31) * 255 / 31;
    img.data[i * 4 + 1] = ((v >> 5) & 63) * 255 / 63;
    img.data[i * 4 + 2] = (v & 31) * 255 / 31;
    img.data[i * 4 + 3] = 255;
  }
  ctx.putImageData(img, 0, 0);
  return true;
}

function Detail({ it, paired, pair }) {
  const [q, setQ] = useState({});
  const [body, setBody] = useState('');
  const [ack, setAck] = useState(false);
  const [busy, setBusy] = useState(false);
  const [res, setRes] = useState(null);
  const canvas = useRef();
  useEffect(() => {
    setQ({}); setAck(false); setRes(null);
    setBody(it.body && typeof it.body === 'object' ? JSON.stringify(it.body, null, 2) : '');
  }, [it]);
  useEffect(() => { if (res?.rgb && canvas.current) rgb565ToCanvas(res.rgb, canvas.current); }, [res]);

  const needKey = it.auth === 'hmac';
  const blocked = it.body === 'binary' || it.body === 'form';
  const missing = (it.q || []).filter(x => x[2] && !q[x[0]]).map(x => x[0]);
  const canSend = !blocked && (!needKey || paired) && (!it.risk || ack) && !missing.length && !busy;

  async function send() {
    const qs = (it.q || []).filter(x => q[x[0]] !== undefined && q[x[0]] !== '')
      .map(x => `${x[0]}=${x[0] === 'path' ? api.qpath(q[x[0]]) : encodeURIComponent(q[x[0]])}`).join('&');
    const uri = it.p + (qs ? '?' + qs : '');
    const opts = { auth: needKey };
    if (it.body && typeof it.body === 'object') {
      try { opts.json = body.trim() ? JSON.parse(body) : {}; } catch (e) { toast('请求体不是合法 JSON', 'err'); return; }
    } else if (it.body === 'text') opts.body = body;
    setBusy(true);
    const t0 = performance.now();
    try {
      const r = await api.req(it.m, uri, opts);
      const ms = Math.round(performance.now() - t0);
      const ct = r.headers.get('Content-Type') || '';
      if (it.resp === 'rgb565') setRes({ status: r.status, ms, rgb: await r.arrayBuffer() });
      else if (it.resp === 'binary' || ct.includes('octet-stream') && it.resp !== 'text') {
        const b = await r.arrayBuffer();
        setRes({ status: r.status, ms, text: `二进制 ${kb(b.byteLength)}`, blob: b });
      } else {
        const t = await r.text();
        let pretty = t;
        try { pretty = JSON.stringify(JSON.parse(t), null, 2); } catch {}
        setRes({ status: r.status, ms, text: pretty });
      }
    } catch (e) {
      setRes({ status: e.status || 0, ms: Math.round(performance.now() - t0), err: true, text: `${e.code}${e.message && e.message !== e.code ? '：' + e.message : ''}` });
    } finally { setBusy(false); }
  }

  return html`<div class="card">
    <div class="row" style="flex-wrap:wrap"><span class=${'verb ' + it.m}>${it.m}</span><code style="font-size:15px">${it.p}</code>
      <span class="grow"></span><span class="tag">${AUTH[it.auth]}</span>${it.only === 'kernel' && html`<span class="tag">只在内核</span>`}
      ${it.prov && html`<span class="tag">只在配网期间</span>`}</div>
    <p class="dim" style="font-size:14px;margin:10px 0 0">${it.sum}</p>
    ${(it.q || []).map(([n, d, req]) => html`<div class="field"><label><code>${n}</code> ${req ? '（必填）' : ''} · ${d}</label>
      <input value=${q[n] || ''} onInput=${e => setQ({ ...q, [n]: e.target.value })} /></div>`)}
    ${it.body && typeof it.body === 'object' && html`<div class="field"><label>请求体（JSON）</label>
      <textarea class="json" value=${body} onInput=${e => setBody(e.target.value)} /></div>`}
    ${it.body === 'text' && html`<div class="field"><label>请求体（文本，原样写进文件）</label>
      <textarea class="json" value=${body} onInput=${e => setBody(e.target.value)} /></div>`}
    ${blocked && html`<div class="note" style="margin-top:12px"><span>${it.body === 'form' ? '这是手机配网页用的接口，只在配网期间、连着设备热点时有效。' : '请求体是二进制，网页里不能直接调；用命令行 stick（如 stick deploy、stick hid-play、stick preview）。'}</span></div>`}
    ${it.risk && !blocked && html`<label class="chk"><input type="checkbox" checked=${ack} onChange=${e => setAck(e.target.checked)} />我知道：${RISK[it.risk]}</label>`}
    <div class="row" style="margin-top:14px">
      ${needKey && !paired ? html`<button class="btn sm" onClick=${pair}><${Icon} n="key" />先配对</button>`
        : html`<button class="btn sm" disabled=${!canSend} onClick=${send}><${Icon} n="play" />${busy ? '发送中…' : '发送'}</button>`}
      ${missing.length > 0 && html`<span class="faint" style="font-size:12px">缺 ${missing.join('、')}</span>`}
    </div>
    ${res && html`<div style="margin-top:16px"><div class="row" style="font-size:13px">
        <span class=${res.err || res.status >= 400 ? 'err' : 'ok'}>${res.status ? `HTTP ${res.status}` : '没连上'}</span><span class="faint">${res.ms} ms</span>
        <span class="grow"></span>${res.text && html`<button class="link" onClick=${async () => toast(await copyText(res.text) ? '已复制' : '复制没成功')}>复制</button>`}</div>
      ${res.rgb ? html`<canvas ref=${canvas} style="margin-top:8px;width:100%;max-width:640px;image-rendering:pixelated;border-radius:10px" />`
        : html`<div class="code resp" style="margin-top:8px">${res.text}</div>`}</div>`}
  </div>`;
}

export default function Api({ pair }) {
  const s = useStore();
  const all = useMemo(() => SPEC.groups.flatMap(g => g.items.map(it => ({ ...it, g: g.name }))), []);
  const [sel, setSel] = useState(() => {
    const k = decodeURIComponent((location.hash.match(/^#\/api\/(.+)$/) || [])[1] || '');
    return all.find(it => keyOf(it) === k) || all[0];
  });
  const [f, setF] = useState('');
  const shown = all.filter(it => !f || (it.p + it.sum + it.m).toLowerCase().includes(f.toLowerCase()));
  const pick = it => { setSel(it); history.replaceState(null, '', '#/api/' + encodeURIComponent(keyOf(it))); if (innerWidth <= 720) scrollTo(0, 0); };
  let lastG = null;
  return html`<div class="row" style="margin-bottom:16px"><h1>接口</h1><span class="dim" style="font-size:13px">${all.length} 个 · 签名规则见
      <a href="/llms.txt" target="_blank">llms.txt</a></span></div>
    <div class="split">
      <div class="card flat side" style="padding:10px">
        <input placeholder="搜索路径或说明" value=${f} onInput=${e => setF(e.target.value)} />
        ${shown.map(it => {
          const head = it.g !== lastG ? html`<div class="grp">${it.g}</div>` : null;
          lastG = it.g;
          return html`${head}<button class=${'route' + (it === sel ? ' on' : '')} onClick=${() => pick(it)}>
            <span class=${'verb ' + it.m}>${it.m}</span><code>${it.p}</code></button>`;
        })}
        ${!shown.length && html`<div class="empty">没有匹配的接口</div>`}
      </div>
      <${Detail} it=${sel} paired=${s.paired} pair=${pair} />
    </div>`;
}
