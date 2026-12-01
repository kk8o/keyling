// 接口页：按 web/spec/api.json 列出全部接口，选中看说明、填参数、在线调用（签名由浏览器做，见 core/sha256.js）。
// 会按键 / 重启 / 让设备离线 / 改删数据的接口要先勾「我知道」；二进制体的接口只给说明（用命令行 stick）。
import { useEffect, useMemo, useRef, useState } from 'preact/hooks';
import { html, Icon, copyText, kb } from '../core/ui.js';
import { useStore, toast } from '../core/store.js';
import { L } from '../core/i18n.js';
import * as api from '../core/api.js';
import SPEC from '../../spec/api.json';

// 文字按当前语言取（只在渲染时调用）。api.json 的英文：组 name_en、接口 sum_en、参数 q_en（参数名 → 说明），缺了回落中文。
const RISK = {
  keys: () => L('会往电脑前台窗口发按键或鼠标动作。先切到要操作的窗口；BOOT 可以急停。', 'Sends keys or mouse actions to the foreground window. Switch to the target window first; press BOOT for an emergency stop.'),
  reboot: () => L('设备会重启，网页断开十几秒。', 'The device restarts; this page disconnects for 10–20 seconds.'),
  offline: () => L('设备可能离开当前网络，这个网页会连不上。', 'The device may leave the current network and this page will lose its connection.'),
  data: () => L('会改写或删除设备上的数据，不能撤销。', 'Overwrites or deletes data on the device. This can’t be undone.'),
};
const AUTH = { open: () => L('开放', 'Open'), hmac: () => L('要配对', 'Pairing required') };
const keyOf = it => `${it.m} ${it.p}`;
const sumOf = it => L(it.sum, it.sum_en || it.sum);
const qDesc = (it, n, d) => L(d, (it.q_en && it.q_en[n]) || d);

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
      try { opts.json = body.trim() ? JSON.parse(body) : {}; } catch (e) { toast(L('请求体不是合法 JSON', 'Request body is not valid JSON'), 'err'); return; }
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
        setRes({ status: r.status, ms, text: L(`二进制 ${kb(b.byteLength)}`, `Binary, ${kb(b.byteLength)}`), blob: b });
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
      <span class="grow"></span><span class="tag">${AUTH[it.auth]()}</span>${it.only === 'kernel' && html`<span class="tag">${L('只在内核', 'Kernel only')}</span>`}
      ${it.prov && html`<span class="tag">${L('只在配网期间', 'Wi-Fi setup only')}</span>`}</div>
    <p class="dim" style="font-size:14px;margin:10px 0 0">${sumOf(it)}</p>
    ${(it.q || []).map(([n, d, req]) => html`<div class="field"><label><code>${n}</code> ${req ? L('（必填）', '(required)') : ''} · ${qDesc(it, n, d)}</label>
      <input value=${q[n] || ''} onInput=${e => setQ({ ...q, [n]: e.target.value })} /></div>`)}
    ${it.body && typeof it.body === 'object' && html`<div class="field"><label>${L('请求体（JSON）', 'Request body (JSON)')}</label>
      <textarea class="json" value=${body} onInput=${e => setBody(e.target.value)} /></div>`}
    ${it.body === 'text' && html`<div class="field"><label>${L('请求体（文本，原样写进文件）', 'Request body (text, written to the file as is)')}</label>
      <textarea class="json" value=${body} onInput=${e => setBody(e.target.value)} /></div>`}
    ${blocked && html`<div class="note" style="margin-top:12px"><span>${it.body === 'form' ? L('这是手机配网页用的接口，只在配网期间、连着设备热点时有效。', 'Used by the phone setup page. Works only during Wi-Fi setup, on the device hotspot.')
      : L('请求体是二进制，网页里不能直接调；用命令行 stick（如 stick deploy、stick hid-play、stick preview）。', 'The request body is binary and can’t be sent from the web app. Use the stick command line, e.g. stick deploy, stick hid-play or stick preview.')}</span></div>`}
    ${it.risk && !blocked && html`<label class="chk"><input type="checkbox" checked=${ack} onChange=${e => setAck(e.target.checked)} />${L('我知道：', 'I understand: ')}${RISK[it.risk]()}</label>`}
    <div class="row" style="margin-top:14px">
      ${needKey && !paired ? html`<button class="btn sm" onClick=${pair}><${Icon} n="key" />${L('先配对', 'Pair first')}</button>`
        : html`<button class="btn sm" disabled=${!canSend} onClick=${send}><${Icon} n="play" />${busy ? L('发送中…', 'Sending…') : L('发送', 'Send')}</button>`}
      ${missing.length > 0 && html`<span class="faint" style="font-size:12px">${L(`缺 ${missing.join('、')}`, `Missing ${missing.join(', ')}`)}</span>`}
    </div>
    ${res && html`<div style="margin-top:16px"><div class="row" style="font-size:13px">
        <span class=${res.err || res.status >= 400 ? 'err' : 'ok'}>${res.status ? `HTTP ${res.status}` : L('没连上', 'No connection')}</span><span class="faint">${res.ms} ms</span>
        <span class="grow"></span>${res.text && html`<button class="link" onClick=${async () => toast(await copyText(res.text) ? L('已复制', 'Copied') : L('复制没成功', 'Copy failed'))}>${L('复制', 'Copy')}</button>`}</div>
      ${res.rgb ? html`<canvas ref=${canvas} style="margin-top:8px;width:100%;max-width:640px;image-rendering:pixelated;border-radius:10px" />`
        : html`<div class="code resp" style="margin-top:8px">${res.text}</div>`}</div>`}
  </div>`;
}

export default function Api({ pair }) {
  const s = useStore();
  const all = useMemo(() => SPEC.groups.flatMap(g => g.items.map(it => ({ ...it, g: g.name, g_en: g.name_en }))), []);
  const [sel, setSel] = useState(() => {
    const k = decodeURIComponent((location.hash.match(/^#\/api\/(.+)$/) || [])[1] || '');
    return all.find(it => keyOf(it) === k) || all[0];
  });
  const [f, setF] = useState('');
  const shown = all.filter(it => !f || (it.p + it.sum + (it.sum_en || '') + it.m).toLowerCase().includes(f.toLowerCase()));
  const pick = it => { setSel(it); history.replaceState(null, '', '#/api/' + encodeURIComponent(keyOf(it))); if (innerWidth <= 720) scrollTo(0, 0); };
  let lastG = null;
  return html`<div class="row" style="margin-bottom:16px"><h1>${L('接口', 'API')}</h1><span class="dim" style="font-size:13px">${L(html`${all.length} 个 · 签名规则见
      <a href="/llms.txt" target="_blank">llms.txt</a>`, html`${all.length} endpoints · Signing rules in <a href="/llms.en.txt" target="_blank">llms.en.txt</a>`)}</span></div>
    <div class="split">
      <div class="card flat side" style="padding:10px">
        <input placeholder=${L('搜索路径或说明', 'Search paths or descriptions')} value=${f} onInput=${e => setF(e.target.value)} />
        ${shown.map(it => {
          const head = it.g !== lastG ? html`<div class="grp">${L(it.g, it.g_en || it.g)}</div>` : null;
          lastG = it.g;
          return html`${head}<button class=${'route' + (it === sel ? ' on' : '')} onClick=${() => pick(it)}>
            <span class=${'verb ' + it.m}>${it.m}</span><code>${it.p}</code></button>`;
        })}
        ${!shown.length && html`<div class="empty">${L('没有匹配的接口', 'No matching endpoints')}</div>`}
      </div>
      <${Detail} it=${sel} paired=${s.paired} pair=${pair} />
    </div>`;
}
