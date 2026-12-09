// 接口页：开发者工具式三栏（自己写，不用 Swagger UI）。左：分组导航与搜索；中：文档（说明、参数表、请求体与回复的字段表、
// 错误码表）；右：调试台（参数、高亮的 JSON 编辑器、按结构实时校验与改法、发送、回复状态栏）。宽 ≥ 1280 三栏，导航与调试台
// 吸顶、各自滚动；1024–1279 导航收进「全部接口」抽屉；< 1024 单栏，顶部选接口，「文档 | 调试」切换。
// 定义是设备上的 /openapi.json（web/spec/openapi.json 压成一行），运行时取，不打进 JS。签名在浏览器里做（core/api.js）；
// 会按键 / 重启 / 离线 / 改删数据的接口要先勾「我知道」；二进制体网页不发，给逐条含义与「复制为」。缺哪块定义就不显示哪块。
// 定义顶层的 x-guides 是「指南」（手柄、宏：没有自己的端点，按步骤写清每一步发什么；来源 host/stick/apiguides.py），
// 每篇指南在导航里自成一组（「手柄（XInput）」「宏」，排在 group.after 那一组后面）：先是指南本身（只有文档、没有调试台，
// 每一步带「打开这个接口」），再列 ops 里的接口——还是原来那几个端点，在这一组里点开时默认选指南指定的示例、查询参数先填好。
// 文字按当前语言取：中文在标准键，英文在 x-en。样式在下面 CSS（不进首屏）；挂载时给 body 加 ap-on，让 main 全宽。
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'preact/hooks';
import { html, Icon, copyText, kb, errText } from '../core/ui.js';
import { useStore, toast } from '../core/store.js';
import { L } from '../core/i18n.js';
import * as api from '../core/api.js';
import { sha256, hex, unhex, utf8, EMPTY_SHA } from '../core/sha256.js';
import { deref, values, explain, msg, whereText, hlJson, escHtml, marks } from '../core/schema.js';

const MO = 'ui-monospace,"Cascadia Code",Consolas,monospace';
const MIX = (c, p) => `color-mix(in srgb,${c} ${p}%,transparent)`;
const CSS = `body.ap-on main{max-width:none;padding:0}
.ap,.ap-dlg{--d:#0a0e15;--x:#b8c1ce;--h:#ffffff12}
.ap{display:grid;grid-template-columns:264px minmax(0,1fr) 440px;grid-template-areas:"nav doc try";align-items:start}
.ap code,.ap kbd,.ap-dlg kbd{font:12.5px ${MO}}
.ap .icon{width:14px;height:14px}
.ap-nav{grid-area:nav;position:sticky;top:56px;height:calc(100vh - 56px);display:flex;flex-direction:column;border-right:1px solid var(--h)}
.ap-doc{grid-area:doc;min-width:0;padding:32px 40px 96px}
.ap-in{max-width:760px;margin:auto;container-type:inline-size}
.ap-try{grid-area:try;position:sticky;top:56px;height:calc(100vh - 56px);padding:16px 16px 16px 0;min-width:0}
.ap-bar{grid-area:bar;display:none}
.ap-m{flex:none;width:42px;text-align:center;font:700 10.5px/18px ${MO};border-radius:5px;color:var(--c);background:${MIX('var(--c)', 14)};border:1px solid ${MIX('var(--c)', 30)}}
.ap-m.GUIDE{--c:var(--accent2);width:auto;padding:0 6px}.ap-gd .ap-s .ap-ep{margin:10px 0}.ap-gd .ap-tx{white-space:nowrap}
.ap-m.GET{--c:var(--ok)}.ap-m.POST{--c:var(--accent)}.ap-m.PUT{--c:var(--amber)}.ap-m.DELETE{--c:var(--red);letter-spacing:-.04em}.ap-m.PATCH{--c:var(--accent2)}
.ap-ib,.ap-tx{display:inline-flex;align-items:center;justify-content:center;flex:none;gap:4px;height:28px;min-width:28px;padding:0 8px;border:0;border-radius:6px;background:none;color:var(--t2);font-size:12.5px;white-space:nowrap}
.ap-ib{padding:0;color:var(--t3)}.ap-ib .icon{width:16px;height:16px}
.ap-ib:hover,.ap-tx:hover:enabled{color:var(--t1);background:var(--surf2)}.ap-tx:disabled{opacity:.4;cursor:default}.ap .a{color:var(--accent)}
.ap :is(a,button):focus-visible,.ap-dlg :is(a,button):focus-visible{outline:2px solid var(--accent);outline-offset:1px}
.ap-nh{padding:16px 12px 8px}
.ap-nt{display:flex;align-items:center;gap:8px;padding:0 4px 12px;font-weight:600}.ap-nt span,.ap-mu{font-size:12px;font-weight:400;color:var(--t3)}.ap-nt .ap-ib{margin-left:auto}
.ap-q{position:relative;display:flex;align-items:center}.ap-q .icon{position:absolute;left:9px;width:15px;color:var(--t3)}
.ap-q input{height:32px;padding:0 30px;font-size:13px;border-radius:8px;background:var(--surf);border-color:var(--h)}
.ap-q kbd{position:absolute;right:8px;font-size:11px;padding:0 5px;border-radius:4px;border:1px solid var(--line);color:var(--t3)}.ap-q input:is(:focus,:not(:placeholder-shown))+kbd{display:none}
.ap-nl{flex:1;overflow:auto;padding:0 8px 16px;overscroll-behavior:contain}.ap-nl ul{list-style:none;margin:0;padding:0}
.ap-gh{display:flex;align-items:center;gap:6px;width:100%;height:30px;margin-top:8px;padding:0 8px 0 4px;border:0;background:none;color:var(--t2);font-size:13px;font-weight:600}
.ap-gh .icon,.ap-kid .icon{transition:transform .15s}.ap-gh[aria-expanded=false] .icon{transform:rotate(-90deg)}.ap-gh span{margin-left:auto;font-size:12px;font-weight:400;color:var(--t3)}
.ap-r{position:relative;display:flex;align-items:center;gap:10px;height:32px;padding:0 8px 0 20px;border-radius:6px;color:var(--t2)}
.ap-r>*,.ap-pk .s{min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.ap-pk .s{flex:1;text-align:left}.ap-r .h{flex:1 1 0;font-size:12px;color:var(--t3)}
.ap-r:hover{background:var(--surf2);color:var(--t1)}.ap-r.on{background:${MIX('var(--accent)', 12)};color:var(--t1)}
.ap-r.on:before{content:"";position:absolute;left:0;top:7px;bottom:7px;width:2px;border-radius:2px;background:var(--accent)}
.ap-r mark{color:var(--t1);background:${MIX('var(--amber)', 32)}}
.ap-nf{display:flex;gap:16px;padding:12px 16px;border-top:1px solid var(--h);font:12px ${MO}}.ap-nf a{color:var(--t2)}
.ap-dlg{inset:0 auto 0 0;width:min(340px,100%);height:100%;max-width:none;max-height:none;margin:0;padding:0;border:0;border-right:1px solid var(--line);background:#0d121b;color:var(--t1);overscroll-behavior:contain}
.ap-dlg[open]{display:flex;flex-direction:column}.ap-dlg::backdrop{background:#0009;overflow:hidden;overscroll-behavior:contain}
.ap-g0{font-size:12px;color:var(--t3)}.ap-h{font-size:22px;font-weight:600;line-height:1.35;margin:4px 0 16px}
.ap-ep{display:flex;align-items:center;gap:12px;padding:6px 6px 6px 12px;border:1px solid var(--line);border-radius:8px;background:var(--d)}.ap-ep code{flex:1;font-size:14px;overflow-wrap:anywhere}
.ap-at{display:flex;flex-wrap:wrap;gap:8px 16px;margin-top:12px;font-size:12.5px;color:var(--t2)}.ap-at span{display:flex;align-items:center;gap:6px}.ap-at .icon{color:var(--t3)}
.ap-at .rk{padding:0 8px;border-radius:5px;color:var(--amber);background:${MIX('var(--amber)', 10)};border:1px solid ${MIX('var(--amber)', 30)}}.ap-at .rk .icon{color:inherit}
.ap-p,.ap-pd{color:var(--x);font-size:14px;line-height:1.7;max-width:72ch}.ap-p{margin-top:16px}
.ap-p p,.ap-pd p,.ap-p ul,.ap-pd ul{margin:0 0 8px}.ap-p ul,.ap-pd ul{padding-left:20px}.ap-p>:last-child,.ap-pd>:last-child{margin:0}
.ap-p code,.ap-pd code{padding:1px 5px;border-radius:4px;background:#ffffff0d;border:1px solid var(--h);color:var(--t1);overflow-wrap:anywhere}
.ap-s{margin-top:32px;padding-top:24px;border-top:1px solid var(--h)}.ap-s>h2{display:flex;align-items:baseline;gap:12px;margin:0 0 12px;font-size:13px}.ap-s>h2 span{margin-left:auto;font:12px ${MO};color:var(--t3)}
.ap-tb{width:100%;border-collapse:collapse;font-size:13px}
.ap-tb th{padding:0 16px 8px 0;text-align:left;font-size:12px;font-weight:500;color:var(--t3);border-bottom:1px solid var(--h)}
.ap-tb th:first-child{width:26%}.ap-s>:not(h2)+.ap-tb{margin-top:16px}
.ap-tb td{padding:10px 16px 10px 0;vertical-align:top;color:var(--x);border-bottom:1px solid #ffffff0b}.ap-tb td:first-child{white-space:nowrap}.ap-tb tr>:last-child{padding-right:0}
.ap-tb .ap-pd{margin:0;font-size:13px}
@container (width<540px){.ap-tb thead{display:none}.ap-tb tr{display:block;padding:8px 0;border-bottom:1px solid var(--h)}.ap-tb td{display:block;padding:2px 0;border:0}.ap-tb td[data-l]:before{content:attr(data-l);margin-right:8px;font-size:12px;color:var(--t3)}}
.ap .e4{color:var(--amber)}.ap .e5{color:var(--red)}.ap-more{margin-top:12px}.ap-more summary{cursor:pointer;color:var(--t2);font-size:13px}.ap-more[open]>summary{margin-bottom:8px}
.ap-pr{padding:12px 0;border-top:1px solid var(--h)}.ap-pr:first-child{border:0}
.ap-ph{display:flex;flex-wrap:wrap;align-items:baseline;gap:4px 8px}.ap-nm{font-weight:600;color:var(--t1)}.ap .ap-ty{font-size:12px;color:var(--t3)}.ap-rq{font-size:11.5px;color:var(--amber)}
.ap .ap-ch,.ap-vs code{font-size:11.5px;line-height:20px;padding:0 6px;border-radius:4px;color:var(--t2);background:#ffffff0a;border:1px solid var(--h)}
.ap-pd{margin-top:4px;font-size:13.5px;line-height:1.6}.ap-rd{margin-bottom:8px}
.ap-kid{display:inline-flex;align-items:center;gap:4px;margin-top:8px;height:24px;padding:0 8px 0 4px;border:1px solid var(--h);border-radius:6px;background:none;color:var(--t2);font-size:12px}
.ap-kid[aria-expanded=true] .icon{transform:rotate(90deg)}.ap-kid span{color:var(--t3)}
.ap-sub{margin:8px 0 0 6px;padding-left:16px;border-left:1px solid var(--line)}.ap-cap{margin:8px 0;font-size:12px;color:var(--t3)}
.ap-sg{display:flex;flex-wrap:wrap;gap:4px;margin-bottom:12px}.ap-sg button{height:26px;padding:0 10px;border-radius:6px;border:1px solid var(--h);background:none;color:var(--t2);font-size:12.5px}
.ap-sg [aria-pressed=true]{color:var(--t1);background:${MIX('var(--accent)', 13)};border-color:${MIX('var(--accent)', 45)}}
.ap-vs{display:flex;flex-wrap:wrap;align-items:center;gap:4px;margin-top:8px}.ap-vs>.ap-kid{margin:0}
.ap-vb{flex-basis:100%}.ap-vb input{height:28px;width:200px;padding:0 8px;font-size:12.5px;border-radius:6px;margin:4px 0 8px}
.ap-vg{display:grid;grid-template-columns:repeat(auto-fill,minmax(96px,1fr));gap:4px}.ap-vg code{text-align:center;overflow:hidden;text-overflow:ellipsis}
.ap-cd{margin:0;padding:12px 14px;border-radius:8px;background:var(--d);border:1px solid var(--h);font:12.5px/1.6 ${MO};white-space:pre;overflow:auto;max-height:420px}.ap-cd.dim{opacity:.6}
.j-k{color:var(--accent)}.j-s{color:#93dfb1}.j-n{color:var(--amber)}.j-b{color:var(--accent2)}.j-p{color:var(--t3)}
.ap-pn{height:100%;display:flex;flex-direction:column;border:1px solid var(--line);border-radius:12px;background:var(--d);overflow:hidden}
.ap-hd{display:flex;align-items:center;gap:8px;min-height:48px;padding:8px 12px 8px 16px;border-bottom:1px solid var(--h);font-size:13px}.ap-hd>code{flex:1;color:var(--t2);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.ap-au{display:flex;align-items:center;gap:6px;font-size:12px;color:var(--t2);white-space:nowrap}.ap-au .dot{width:7px;height:7px;box-shadow:none}
.ap-bd{flex:1;overflow:auto;padding:0 16px 24px;overscroll-behavior:contain}.ap-k{margin-top:16px}
.ap-lb{display:flex;align-items:center;gap:8px;min-height:28px;margin-bottom:8px;font-size:12px;font-weight:600;color:var(--t2)}.ap-lb>code{font-size:11.5px;font-weight:400;color:var(--t3)}
.ap-fr{display:grid;grid-template-columns:30% 1fr;align-items:center;gap:8px;margin-top:4px}.ap-fr>code{color:var(--t2);overflow:hidden;text-overflow:ellipsis}.ap-fr i{color:var(--amber);font-style:normal}
.ap-fr input,.ap-sel select{height:30px;padding:0 8px;font:12.5px ${MO};border-radius:6px;background:var(--surf)}
.ap-sel{display:flex;align-items:center;gap:8px;margin-bottom:8px;font-size:12px;color:var(--t3)}.ap-sel select{font-family:inherit;width:auto;max-width:260px;height:28px;color:var(--t1)}
.ap-hint{margin:0 0 8px;font-size:12px;color:var(--t3)}
.ap-ed{--l:20px;display:flex;height:calc(var(--n)*var(--l) + 18px);max-height:360px;border:1px solid var(--line);border-radius:8px;background:#06090e;font:12.5px/var(--l) ${MO};overflow:hidden}
.ap-ed:focus-within{border-color:var(--accent)}
.ap-gt{min-width:36px;padding:8px 8px 0 4px;text-align:right;color:var(--t3);opacity:.6;border-right:1px solid var(--h);white-space:pre;user-select:none}
.ap-ew{position:relative;flex:1;min-width:0}.ap-ew>*{position:absolute;inset:0;margin:0;padding:8px 12px;border:0;font:inherit;white-space:pre;tab-size:2}
.ap-ew pre{overflow:hidden;pointer-events:none}.ap-ew code{display:block;min-width:max-content;font:inherit!important}
.ap-ew textarea{width:100%;height:100%;border-radius:0;resize:none;background:none;color:transparent;-webkit-text-fill-color:transparent;caret-color:var(--t1)}.ap-ew textarea::selection{background:#4cc9ff4d}
.ap-ck{margin-top:8px;padding:2px 0 2px 10px;border-left:2px solid;font-size:12.5px;color:var(--ok)}.ap-ck.bad{color:var(--red)}
.ap-cr{padding:6px 0;color:var(--t1)}.ap-cr+.ap-cr{border-top:1px solid var(--h)}.ap-cr>code{font-size:11.5px;color:var(--t3)}.ap-cr p{margin:2px 0 0}
.ap-cr div{display:flex;align-items:center;margin-top:2px}.ap-cr div code{flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-size:11.5px;color:var(--t2)}
.ap-note{padding:10px 12px;border-radius:8px;border:1px solid var(--h);background:var(--surf);font-size:12.5px;color:var(--t2)}
.ap-rk{display:flex;align-items:flex-start;gap:8px;margin-top:16px;font-size:12.5px;color:var(--amber)}.ap-rk input{width:auto;margin:3px 0 0}
.ap-sb{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-top:16px}
.ap-go{display:flex;align-items:center;gap:8px;height:32px;padding:0 12px;border:0;border-radius:7px;background:var(--accent);color:var(--ink);font-size:13px;font-weight:600}
.ap-go:disabled{opacity:.45;cursor:default}.ap-go kbd{font-size:11px;opacity:.65}
.ap-menu{position:fixed;z-index:40;min-width:140px;padding:4px;border-radius:8px;border:1px solid var(--line);background:#141b27;box-shadow:0 12px 32px #0008}
.ap-menu button{display:block;width:100%;padding:6px 10px;border:0;border-radius:5px;background:none;font-size:13px;text-align:left}.ap-menu button:is(:hover,:focus){background:var(--surf2);outline:0}
.ap-rb{border:1px solid var(--h);border-radius:8px;overflow:hidden;background:var(--d)}.ap-rb>*+*{border-top:1px solid var(--h)}.ap-rb .ap-cd{border:0;border-radius:0}.ap-try .ap-cd{max-height:none}
.ap-st{display:flex;align-items:center;gap:12px;flex-wrap:wrap;padding:4px 4px 4px 8px;background:var(--surf);font-size:12px}
.ap-sc{font:600 12px/20px ${MO};padding:0 8px;border-radius:5px;color:var(--ok);background:${MIX('currentColor', 14)}}
.ap-tabs{display:flex;margin-left:auto}.ap-tabs button{position:relative;height:28px;padding:0 8px;border:0;background:none;color:var(--t3);font-size:12px}
.ap-tabs [aria-selected=true]{color:var(--t1)}.ap-tabs [aria-selected=true]:after{content:"";position:absolute;inset:auto 8px 0;border-bottom:2px solid var(--accent)}
.ap-xe{padding:8px 12px;box-shadow:inset 2px 0 var(--amber);background:${MIX('var(--amber)', 5)};font-size:12.5px;color:var(--t1)}.ap-xe.r{box-shadow:inset 2px 0 var(--red)}.ap-xe .ap-tx{margin-left:-8px}
.ap-emp{padding:16px;border:1px dashed var(--line);border-radius:8px;text-align:center;font-size:12.5px;color:var(--t3)}
.ap-img{display:block;width:100%;image-rendering:pixelated}
.ap-pk{display:flex;align-items:center;gap:8px;min-width:0;height:36px;padding:0 10px;border:1px solid var(--line);border-radius:8px;background:var(--surf);font-size:13px}.ap-pk .icon{color:var(--t3)}
.ap-seg{display:flex;padding:2px;border-radius:8px;background:var(--surf);border:1px solid var(--line)}
.ap-seg button{height:30px;padding:0 14px;border:0;border-radius:6px;background:none;color:var(--t2);font-size:13px}.ap-seg [aria-selected=true]{background:var(--surf2);color:var(--t1)}
@media (max-width:1279px){.ap{grid-template-columns:minmax(0,1fr) 400px;grid-template-areas:"bar try" "doc try"}
.ap-bar{display:flex;align-items:center;gap:8px;position:sticky;top:56px;z-index:4;padding:10px 32px;background:#0a0e15f2;border-bottom:1px solid var(--h)}.ap-doc{padding:24px 32px 96px}}
@media (max-width:1023px){.ap{grid-template-columns:minmax(0,1fr);grid-template-areas:"bar" "doc" "try"}.ap-bar{padding:8px 16px}.ap-bar .ap-pk{flex:1}
.ap[data-v=doc] .ap-try,.ap[data-v=try] .ap-doc{display:none}.ap-doc{padding:20px 16px 96px}.ap-try{position:static;height:auto;padding:16px 16px 96px}
.ap-pn{height:auto}.ap-bd{overflow:visible}.ap-hd{flex-wrap:wrap}.ap-dlg{width:100%;border:0}.ap-h{font-size:20px}}
@media (pointer:coarse){.ap-r{height:40px}.ap-ed{--l:22px;font-size:16px}.ap-q kbd,.ap-go kbd{display:none}.ap-q input,.ap-fr input,.ap-sel select{font-size:16px}}`;
if (!document.getElementById('ap-css')) {
  const st = document.createElement('style');
  st.id = 'ap-css'; st.textContent = CSS;
  document.head.appendChild(st);
}

// 定义只取一次（失败了下次再取）
let specP = null;
const loadSpec = () => specP || (specP = fetch('/openapi.json', { cache: 'no-cache' })
  .then(r => { if (!r.ok) throw new Error(`HTTP ${r.status}`); return r.json(); })
  .catch(e => { specP = null; throw e; }));

/** 按当前语言取 o[k]：中文标准键，英文 x-en 里同名键，缺了回落中文（只在渲染时调用） */
const T = (o, k = 'description') => (o && o[k] != null ? L(o[k], (o['x-en'] && o['x-en'][k]) || o[k]) : '');
const code = t => t.split(/(\x60[^\x60]+\x60)/).map((x, i) => (i % 2 ? html`<code>${x.slice(1, -1)}</code>` : x));
/** 说明文字：空行分段，「- 」开头的行成列表，`…` 显示成代码 */
function Rich({ t, cls = 'ap-p' }) {
  if (!t) return null;
  const gs = [];
  for (const b of t.split(/\n\s*\n/)) {
    let g = null;
    for (const l of b.split('\n')) {
      const li = /^\s*- /.test(l);
      if (!g || g.li !== li) gs.push(g = { li, ls: [] });
      g.ls.push(li ? l.replace(/^\s*- /, '') : l);
    }
  }
  return html`<div class=${cls}>${gs.map(g => (g.li ? html`<ul>${g.ls.map(l => html`<li>${code(l)}</li>`)}</ul>`
    : html`<p>${g.ls.map((l, i) => html`${i > 0 && html`<br />`}${code(l)}`)}</p>`))}</div>`;
}

// 线条图标（24 格，同 icons.svg 的笔画）
const P = {
  search: 'M10.5 4a6.5 6.5 0 1 0 0 13 6.5 6.5 0 0 0 0-13zM20 20l-4.8-4.8',
  lock: 'M6 11h12v9H6zM8.5 11V8a3.5 3.5 0 0 1 7 0v3',
  open: 'M6 11h12v9H6zM8.5 11V8a3.5 3.5 0 0 1 6.9-.8',
  chip: 'M7 7h10v10H7zM10 3v4M14 3v4M10 17v4M14 17v4M3 10h4M3 14h4M17 10h4M17 14h4',
  down: 'M6 9l6 6 6-6',
  right: 'M9 6l6 6-6 6',
  x: 'M6 6l12 12M18 6L6 18',
  list: 'M4 6h16M4 12h16M4 18h10',
  warn: 'M12 4l9 16H3zM12 10v4M12 17v.5',
};
const Ic = ({ n }) => html`<svg class="icon" viewBox="0 0 24 24" aria-hidden="true"><path d=${P[n]} /></svg>`;
const Mt = ({ m }) => html`<span class=${'ap-m ' + m}>${m === 'GUIDE' ? L('指南', 'GUIDE') : m}</span>`;
const MAC = /Mac|iP(hone|ad)/.test(navigator.platform || navigator.userAgent);

const RISK = {
  keys: [() => L('会按键', 'Sends input'), () => L('会往电脑前台窗口发按键或鼠标动作。先切到要操作的窗口；BOOT 可以急停。', 'Sends keys or mouse actions to the foreground window. Switch to the target window first; press BOOT for an emergency stop.')],
  reboot: [() => L('会重启', 'Restarts'), () => L('设备会重启，网页断开十几秒。', 'The device restarts; this page disconnects for 10–20 seconds.')],
  offline: [() => L('可能离线', 'May go offline'), () => L('设备可能离开当前网络，这个网页会连不上。', 'The device may leave the current network and this page will lose its connection.')],
  data: [() => L('改删数据', 'Changes data'), () => L('会改写或删除设备上的数据，不能撤销。', 'Overwrites or deletes data on the device. This can’t be undone.')],
};
// 路由里的名字：接口是「方法 路径」；指南那一组里再列一次的同一个接口后面带 @组，免得和原来那一条撞
const keyOf = it => `${it.m} ${it.p}${it.alias ? ' @' + it.alias : ''}`;
const pretty = v => JSON.stringify(v, null, 2);
const refName = s => (s && s.$ref ? s.$ref.split('/').pop() : null);
const hexOf = e => String(e.value).replace(/\s/g, '');
const isArr = s => s.type === 'array' || s.items;

function useMedia(q) {
  const [m, setM] = useState(() => matchMedia(q).matches);
  useEffect(() => {
    const mq = matchMedia(q), f = () => setM(mq.matches);
    mq.addEventListener('change', f); return () => mq.removeEventListener('change', f);
  }, [q]);
  return m;
}

function rgb565ToCanvas(buf, canvas) {
  const W = 320, H = 172, d = new DataView(buf);
  if (buf.byteLength < W * H * 2) return;
  canvas.width = W; canvas.height = H;
  const ctx = canvas.getContext('2d'), img = ctx.createImageData(W, H);
  for (let i = 0; i < W * H; i++) {
    const v = d.getUint16(i * 2, true);
    img.data.set([((v >> 11) & 31) * 255 / 31, ((v >> 5) & 63) * 255 / 63, (v & 31) * 255 / 31, 255], i * 4);
  }
  ctx.putImageData(img, 0, 0);
}

// ---- 字段表 ----
/** 类型文字：数组写成「项[]」，几种写法合起来；内部结构名不出现（放悬停提示） */
function tyText(spec, raw, d = 0) {
  const s = deref(spec, raw) || {};
  if (d > 5) return '';
  if (isArr(s)) return (s.items ? tyText(spec, s.items, d + 1) : 'any') + '[]';
  if (s.contentMediaType) return 'binary';
  if (s.type) return [].concat(s.type).join(' | ');
  if ('const' in s) return s.const === null ? 'null' : typeof s.const;
  const alts = s.oneOf || s.anyOf;
  if (alts) return [...new Set(alts.map(b => tyText(spec, b, d + 1)))].join(' | ');
  if (s.enum) return [...new Set(s.enum.map(x => (x === null ? 'null' : typeof x)))].join(' | ');
  return s.properties ? 'object' : '';
}
const tipOf = (spec, raw) => { const s = deref(spec, raw) || {}; return [T(s, 'title'), refName(raw) || refName(s.items)].filter(Boolean).join(' · '); };
const Ty = ({ spec, raw }) => html`<code class="ap-ty" title=${tipOf(spec, raw)}>${tyText(spec, raw)}</code>`;

function limits(s) {
  const r = [], rng = (a, b, u) => (a != null && b != null ? `${a}–${b}${u}` : a != null ? `≥ ${a}${u}` : b != null ? `≤ ${b}${u}` : null);
  r.push(rng(s.minimum, s.maximum, ''));
  r.push(rng(s.minLength, s.maxLength, L(' 字符', ' chars')));
  if (s['x-max-bytes'] != null) r.push(L(`≤ ${s['x-max-bytes']} 字节`, `≤ ${s['x-max-bytes']} bytes`));
  r.push(rng(s.minItems, s.maxItems, L(' 项', ' items')));
  if (s.pattern) r.push(s.pattern);
  if ('default' in s) r.push(L(`默认 ${JSON.stringify(s.default)}`, `default ${JSON.stringify(s.default)}`));
  return r.filter(Boolean);
}
const Chips = ({ s }) => limits(s || {}).map(x => html`<code class="ap-ch">${x}</code>`);

/** 结构往下的一层：对象的字段，或「几种写法之一」的各写法；数组看每项。取值表、没有字段的返回 null。seen 防 $ref 成环 */
function shape(spec, raw, seen) {
  const s = deref(spec, raw) || {}, r = refName(raw);
  if (r) { if (seen.includes(r)) return null; seen = [...seen, r]; }
  if (values(spec, s)) return null;
  if (isArr(s)) return s.items ? shape(spec, s.items, seen) : null;
  const alts = s.oneOf || s.anyOf || [], bs = alts.map(b => deref(spec, b) || {});
  if (bs.some(b => b.properties)) return { alts: bs.map((b, i) => ({ s: b, raw: alts[i] })), seen };
  const fields = Object.entries(s.properties || {}).map(([k, p]) => ({ k, p, req: (s.required || []).includes(k) }));
  if (s.additionalProperties && typeof s.additionalProperties === 'object') fields.push({ k: '*', p: s.additionalProperties });
  return fields.length ? { fields, seen } : null;
}

/** 取值表：少的直接列出；多的折起来，展开后可过滤 */
function Vals({ v }) {
  const [open, setOpen] = useState(false), [q, setQ] = useState('');
  const chips = l => l.map(x => html`<code>${JSON.stringify(x)}</code>`);
  const ci = v.ci && html`<span class="ap-mu">${L('不分大小写', 'case-insensitive')}</span>`;
  if (v.list.length <= 12) return html`<div class="ap-vs">${chips(v.list)}${ci}</div>`;
  const ql = q.trim().toLowerCase();
  return html`<div class="ap-vs"><button class="ap-kid" aria-expanded=${open} onClick=${() => setOpen(!open)}><${Ic} n="right" />${L(`${v.list.length} 个可选值`, `${v.list.length} allowed values`)}</button>${ci}
    ${open && html`<div class="ap-vb"><input type="search" placeholder=${L('过滤', 'Filter')} aria-label=${L('过滤', 'Filter')} value=${q} onInput=${e => setQ(e.target.value)} />
      <div class="ap-vg">${chips(v.list.filter(x => String(x).toLowerCase().includes(ql)))}</div></div>`}</div>`;
}

function Prop({ spec, f, seen, depth, open0 }) {
  const s = deref(spec, f.p) || {};
  const v = values(spec, s) || (isArr(s) && s.items && values(spec, s.items));
  const kids = !v && shape(spec, f.p, seen);
  const [open, setOpen] = useState(!!open0);
  const n = kids && (kids.alts || kids.fields).length;
  return html`<div class="ap-pr">
    <div class="ap-ph"><code class="ap-nm">${f.k}</code><${Ty} spec=${spec} raw=${f.p} />${f.req && html`<span class="ap-rq">${L('必填', 'Required')}</span>`}<${Chips} s=${s} /></div>
    <${Rich} t=${T(s) || T(s, 'title')} cls="ap-pd" />
    ${v && html`<${Vals} v=${v} />`}
    ${kids && html`<button class="ap-kid" aria-expanded=${open} onClick=${() => setOpen(!open)}><${Ic} n="right" />${open ? L('隐藏子字段', 'Hide child fields') : L('显示子字段', 'Show child fields')}
        <span>${kids.alts ? L(`${n} 种写法`, `one of ${n}`) : n}</span></button>
      ${open && html`<div class="ap-sub"><${Fields} spec=${spec} raw=${f.p} seen=${seen} depth=${depth + 1} /></div>`}`}
  </div>`;
}

/** 几种写法之一：一排分段标签选一种，看它的字段 */
function Alts({ spec, sh, depth }) {
  const [i, setI] = useState(0);
  const a = sh.alts[i];
  return html`<div class="ap-cap">${L(`${sh.alts.length} 种写法，选一种看字段`, `One of ${sh.alts.length} forms`)}</div>
    <div class="ap-sg" role="group" aria-label=${L('写法', 'Forms')}>${sh.alts.map((b, j) => html`<button aria-pressed=${i === j} title=${refName(b.raw)} onClick=${() => setI(j)}>${T(b.s, 'title') || refName(b.raw) || j + 1}</button>`)}</div>
    <${Rich} t=${T(a.s)} cls="ap-pd" />
    <${Fields} key=${i} spec=${spec} raw=${a.raw} seen=${sh.seen} depth=${depth + 1} />`;
}

function Fields({ spec, raw, seen = [], depth = 0 }) {
  const sh = shape(spec, raw, seen);
  if (!sh) return null;
  if (sh.alts) return html`<${Alts} spec=${spec} sh=${sh} depth=${depth} />`;
  return html`<div>${sh.fields.map(f => html`<${Prop} spec=${spec} f=${f} seen=${sh.seen} depth=${depth} open0=${!depth && sh.fields.length < 3} />`)}</div>`;
}

/** 请求体 / 回复的根：说明一行，下面是字段；不是对象的给类型与取值 */
function Root({ spec, raw }) {
  const s = deref(spec, raw) || {}, v = values(spec, s);
  return html`<${Rich} t=${T(s)} cls="ap-pd ap-rd" />
    ${!shape(spec, raw, []) && html`<div class="ap-ph"><${Ty} spec=${spec} raw=${raw} /><${Chips} s=${s} /></div>`}
    ${v && html`<${Vals} v=${v} />`}<${Fields} spec=${spec} raw=${raw} />`;
}

const Sec = ({ t, r, children }) => html`<section class="ap-s"><h2>${t}${r && html`<span>${r}</span>`}</h2>${children}</section>`;
const Tbl = ({ h, rows }) => html`<table class="ap-tb"><thead><tr>${h.map(x => html`<th scope="col">${x}</th>`)}</tr></thead>
  <tbody>${rows.map(r => html`<tr>${r.map((c, i) => html`<td data-l=${i ? h[i] : undefined}>${c}</td>`)}</tr>`)}</tbody></table>`;

/** 按结构造一个样子货（回复没写示例、请求体没示例时用） */
function sample(spec, raw, d = 0) {
  const s = deref(spec, raw);
  if (!s || d > 6) return null;
  if ('const' in s) return s.const;
  if ('default' in s) return s.default;
  if (s.examples && s.examples.length) return s.examples[0];
  if (s.enum) return s.enum[0];
  const alt = s.oneOf || s.anyOf;
  if (alt) return sample(spec, alt[0], d + 1);
  const t = [].concat(s.type || (s.properties ? 'object' : s.items ? 'array' : 'string')).find(x => x !== 'null') || 'null';
  if (t === 'object') {
    const o = {};
    for (const [k, p] of Object.entries(s.properties || {})) o[k] = sample(spec, p, d + 1);
    return o;
  }
  if (t === 'array') return s.items ? [sample(spec, s.items, d + 1)] : [];
  return { string: 'string', integer: s.minimum ?? 0, number: s.minimum ?? 0, boolean: true, null: null }[t] ?? null;
}

/** 二进制示例的逐条含义：有 x-records 的一条一行，有 x-repeat 的写成「片段 × 次数」；都没有返回 null */
function hexRows(e) {
  const gs = String(e.value).trim().split(/\s+/), recs = e.x['x-records'] || [], rep = e.x['x-repeat'], n = hexOf(e).length / 2 * (rep || 1);
  if (rep > 1) return [[`${e.value} × ${rep}`, L(`共 ${n} 字节`, `${n} bytes in all`)]];
  return recs.length === gs.length ? gs.map((g, i) => { const { dt, op, ...r } = recs[i]; return [g, html`<code>${op}</code> ${Object.entries(r).map(x => x.join('=')).join(' ')} <span class="ap-mu">+${dt} ms</span>`]; }) : null;
}

// ---- 复制为 Python / HTTP 原文 ----
function pyLit(v, ind = '') {
  if (v === null || v === undefined) return 'None';
  if (v === true) return 'True';
  if (v === false) return 'False';
  if (typeof v !== 'object') return JSON.stringify(v);
  const arr = Array.isArray(v), ent = arr ? v.map(x => [null, x]) : Object.entries(v);
  const item = ([k, x], i2) => (k === null ? '' : JSON.stringify(k) + ': ') + pyLit(x, i2);
  const one = (arr ? '[' : '{') + ent.map(e => item(e, '')).join(', ') + (arr ? ']' : '}');
  if (one.length + ind.length < 88 || !ent.length) return one;
  const i2 = ind + '    ';
  return (arr ? '[\n' : '{\n') + ent.map(e => i2 + item(e, i2)).join(',\n') + ',\n' + ind + (arr ? ']' : '}');
}

async function pyCode({ it, uri, kind, json, text, hex: hx, rep, auth }) {
  let wheel = 'sdk/<wheel>';
  try { const m = await (await fetch('/manifest.json', { cache: 'no-cache' })).json(); if (m.sdk) wheel = m.sdk; } catch {}
  const base = location.origin, o = it.o;
  const args = [JSON.stringify(it.m), JSON.stringify(uri)];
  if (kind === 'json' && json !== undefined) args.push('json_body=' + pyLit(json, ''));
  if (kind === 'text') args.push(`body=${JSON.stringify(text)}.encode("utf-8")`);
  if (kind === 'binary') args.push(hx ? `body=bytes.fromhex(${JSON.stringify(hx)})${rep > 1 ? ' * ' + rep : ''}` : 'body="file.bin"  # ' + L('换成要上传的文件', 'replace with the file to upload'));
  if (!auth) args.push('auth=False');
  const resp = o['x-resp'];
  const out = resp === 'text' ? 'print(r.body.decode("utf-8"))'
    : resp === 'binary' || resp === 'rgb565' ? `open(${JSON.stringify(resp === 'rgb565' ? 'snap.rgb565' : 'reply.bin')}, "wb").write(r.body)` : 'print(r.json())';
  return `# ${it.m} ${it.p}  ${T(o, 'summary')}
# ${L('用主机工具 stick 的库调用，签名由它做。运行：', 'Calls the device with the stick host library, which signs the request. Run:')}
#   uv run --with ${base}/${wheel} python ${L('这个文件.py', 'this_file.py')}
# ${L('密钥：这台电脑 stick pair --wifi 配对过就自动取；也可设环境变量 STICK_KEY（64 位十六进制）', 'Key: taken automatically once this computer ran stick pair --wifi; or set STICK_KEY (64 hex digits)')}
import os
from stick import ops

c = ops.make_connect(url=${JSON.stringify(base)}, key=os.environ.get("STICK_KEY"))()
r = c.request(${args.join(', ')})
${out}
`;
}

/** HTTP 原文：照网页实际发出的请求写；签名头留占位（nonce 每次不同） */
function httpRaw({ it, uri, kind, json, text, hex: hx, rep, auth }) {
  let show = kind === 'json' && json !== undefined ? JSON.stringify(json) : kind !== 'binary' ? text : '', data = show && utf8(show);
  if (hx) {
    const one = unhex(hx);
    data = new Uint8Array(one.length * rep);
    for (let i = 0; i < rep; i++) data.set(one, i * one.length);
    show = L(`<${data.length} 字节二进制>`, `<${data.length} bytes of binary>`);
  }
  const h = [`${it.m} ${uri} HTTP/1.1`, `Host: ${location.host}`];
  if (data) h.push(`Content-Type: application/${json !== undefined ? 'json' : 'octet-stream'}`, `Content-Length: ${data.length}`);
  h.push(`X-Stick-Sha256: ${data ? hex(sha256(data)) : EMPTY_SHA}`);
  if (auth) h.push('Authorization: Stick <nonce>:<hmac>');
  return h.join('\n') + '\n\n' + show;
}

/** 「复制为 ▾」菜单：fixed 定位（不被调试台裁掉）；点外面、Esc、Tab 关；上下键在项间移动 */
function CopyAs({ items }) {
  const [open, setOpen] = useState(false);
  const b = useRef(), m = useRef(), byKey = useRef(false);
  useLayoutEffect(() => {
    const el = m.current;
    if (!open) return;
    const r = b.current.getBoundingClientRect(), up = r.bottom + el.offsetHeight + 8 > innerHeight;
    el.style.top = (up ? r.top - el.offsetHeight - 4 : r.bottom + 4) + 'px';
    el.style.left = Math.max(8, r.right - el.offsetWidth) + 'px';
    if (byKey.current) el.firstChild.focus();
    const out = e => !el.contains(e.target) && !b.current.contains(e.target) && setOpen(false);
    document.addEventListener('pointerdown', out);
    return () => document.removeEventListener('pointerdown', out);
  }, [open]);
  const close = () => { setOpen(false); b.current.focus(); };
  const key = e => {
    const bs = [...m.current.children], i = bs.indexOf(document.activeElement), k = e.key;
    if (k === 'Escape') close();
    else if (k === 'Tab') setOpen(false);
    else if (k === 'ArrowDown' || k === 'ArrowUp') { e.preventDefault(); bs[(i + (k === 'ArrowUp' ? bs.length - 1 : 1)) % bs.length].focus(); }
  };
  return html`<button ref=${b} class="ap-tx" aria-haspopup="menu" aria-expanded=${open} onPointerDown=${() => (byKey.current = false)}
      onKeyDown=${e => { byKey.current = true; if (e.key === 'ArrowDown' && !open) { e.preventDefault(); setOpen(true); } if (e.key === 'Escape') setOpen(false); }}
      onClick=${() => setOpen(!open)}>${L('复制为', 'Copy as')}<${Ic} n="down" /></button>
    <div ref=${m} class="ap-menu" role="menu" hidden=${!open} onKeyDown=${key}>
      ${items.map(([t, f]) => html`<button role="menuitem" tabindex="-1" onClick=${() => { close(); f(); }}>${t}</button>`)}</div>`;
}

/** JSON 编辑器：透明 textarea 叠在高亮的 pre 上，滚动同步；行号槽；自动增高到 360px。Tab 插两个空格（先按 Esc 再 Tab 离开），Ctrl / ⌘ + Enter 发送 */
function Editor({ value, onInput, onRun, label, hl }) {
  const ta = useRef(), pre = useRef(), gut = useRef(), esc = useRef(false);
  const n = value.split('\n').length;
  const sync = () => {
    const t = ta.current;
    pre.current.style.transform = `translate(${-t.scrollLeft}px,${-t.scrollTop}px)`;
    gut.current.style.transform = `translateY(${-t.scrollTop}px)`;
  };
  useLayoutEffect(sync);
  const key = e => {
    if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') { e.preventDefault(); if (!e.isComposing && e.keyCode !== 229) onRun(); return; }
    if (e.key === 'Tab' && !esc.current && !e.shiftKey && !e.altKey && !e.ctrlKey && !e.metaKey) {
      e.preventDefault();
      const t = ta.current;
      if (!document.execCommand('insertText', false, '  ')) { t.setRangeText('  ', t.selectionStart, t.selectionEnd, 'end'); onInput(t.value); }
    }
    esc.current = e.key === 'Escape';
  };
  return html`<div class="ap-ed" style=${`--n:${Math.max(n, 4)}`}>
    <div class="ap-gt" aria-hidden="true"><div ref=${gut}>${Array.from({ length: n }, (_, i) => i + 1).join('\n')}</div></div>
    <div class="ap-ew"><pre aria-hidden="true"><code ref=${pre} dangerouslySetInnerHTML=${{ __html: (hl ? hlJson : escHtml)(value) + '\n' }} /></pre>
      <textarea ref=${ta} value=${value} wrap="off" spellcheck=${false} autocapitalize="off" autocomplete="off" aria-label=${label}
        onInput=${e => onInput(e.target.value)} onScroll=${sync} onKeyDown=${key} /></div></div>`;
}

// ---- 选中的接口：文档栏 + 调试台 ----
function Detail({ spec, it, paired, pair, narrow, setView }) {
  const o = it.o;
  const params = useMemo(() => [...(spec.paths[it.p].parameters || []), ...(o.parameters || [])].map(p => deref(spec, p)).filter(Boolean), [it]);
  const rb = deref(spec, o.requestBody);
  const ct = rb && Object.keys(rb.content || {})[0];
  const media = ct ? rb.content[ct] : null;
  const kind = !ct ? null : ct.includes('json') ? 'json' : ct.startsWith('text/') ? 'text' : ct.includes('form') ? 'form' : 'binary';
  const exs = useMemo(() => {
    const e = Object.entries((media && media.examples) || {}).map(([name, x]) => ({ name, x: deref(spec, x) || {} }));
    if (media && media.example !== undefined) e.push({ name: 'example', x: { value: media.example } });
    const list = e.map(({ name, x }) => ({ name, x, value: x.value }));
    return it.ex ? list.sort((a, b) => (b.name === it.ex) - (a.name === it.ex)) : list;   // 指南那一组里：指定的示例排最前、默认选它
  }, [it]);
  const bodyOf = e => (e ? (typeof e.value === 'string' && kind !== 'json' ? e.value : pretty(e.value)) : kind === 'json' && media.schema ? pretty(sample(spec, media.schema)) : '');
  /** 参数：示例的 x-query 照填；必填的先填定义里的示例值 */
  const qOf = (e, cur = {}) => {
    const nq = { ...cur };
    for (const p of params) { const pv = p.example ?? (p.schema && p.schema.example); if (p.required && pv !== undefined && !nq[p.name]) nq[p.name] = String(pv); }
    for (const [k, v] of Object.entries((e && e.x['x-query']) || {})) nq[k] = String(v);
    return nq;
  };
  const [q, setQ] = useState(() => ({ ...qOf(exs[0]), ...Object.fromEntries(Object.entries(it.q || {}).map(([k, v]) => [k, String(v)])) }));
  const [body, setBody] = useState(() => bodyOf(exs[0]));
  const [exName, setExName] = useState(exs[0] ? exs[0].name : '');
  const [ack, setAck] = useState(false);
  const [busy, setBusy] = useState(false);
  const [res, setRes] = useState(null);
  const [tab, setTab] = useState('b');
  const canvas = useRef(), resRef = useRef();
  useEffect(() => { if (res && res.rgb && canvas.current) rgb565ToCanvas(res.rgb, canvas.current); }, [res, tab]);

  const needKey = (o.security || spec.security || []).length > 0;
  const blocked = kind === 'binary' || kind === 'form';
  const editable = kind === 'json' || kind === 'text';
  const missing = params.filter(p => p.required && !q[p.name]).map(p => p.name);
  const xerr = c => (o['x-errors'] || {})[c] || ((spec.components || {})['x-errors'] || {})[c];
  const risk = RISK[o['x-risk']];

  // 实时校验（只对 JSON 体）
  const chk = useMemo(() => {
    if (kind !== 'json') return null;
    const t = body.trim();
    if (!t && rb.required === false) return { empty: true, errs: [] };
    let v;
    try { v = t ? JSON.parse(t) : {}; } catch (e) { return { parse: e.message, errs: [] }; }
    return { v, errs: media.schema ? explain(spec, media.schema, v, exs) : [] };
  }, [body, it]);
  const invalid = !!chk && (!!chk.parse || chk.errs.length > 0);
  const ready = !blocked && (!needKey || paired) && (!risk || ack) && !missing.length && !busy;

  const fill = name => {
    const e = exs.find(x => x.name === name);
    setExName(name); setBody(bodyOf(e)); setQ(qOf(e, q));
    if (narrow) setView('try');
  };
  const fixAt = (anchor, value) => {
    const root = JSON.parse(JSON.stringify(chk.v));
    if (!anchor.length) { setBody(pretty(value)); return; }
    anchor.slice(0, -1).reduce((x, k) => x[k], root)[anchor[anchor.length - 1]] = value;
    setBody(pretty(root));
  };
  const uri = () => {
    const qs = params.filter(p => q[p.name] !== undefined && q[p.name] !== '')
      .map(p => `${p.name}=${p.name === 'path' ? api.qpath(q[p.name]) : encodeURIComponent(q[p.name])}`).join('&');
    return it.p + (qs ? '?' + qs : '');
  };
  const note = (t, ok = L('已复制', 'Copied')) => async () => toast(await copyText(await t()) ? ok : L('复制没成功', 'Copy failed'));

  async function send() {
    if (!ready) return;
    const opts = { auth: needKey };
    if (kind === 'json') {
      if (chk.parse) opts.body = body;            // 「仍然发送」：原样发，测设备自己的报错
      else if (!chk.empty) opts.json = chk.v;
    } else if (kind === 'text') opts.body = body;
    setBusy(true); setTab('b');
    const t0 = performance.now(), ms = () => Math.round(performance.now() - t0);
    let r2;
    try {
      const r = await api.req(it.m, uri(), opts), buf = await r.arrayBuffer(), rt = o['x-resp'];
      r2 = { status: r.status, st: r.statusText, ms: ms(), size: buf.byteLength, hdr: [...r.headers].map(x => x.join(': ')).join('\n') };
      if (rt === 'rgb565') r2.rgb = buf;
      else if (rt === 'binary' || ((r.headers.get('Content-Type') || '').includes('octet-stream') && rt !== 'text')) r2.bin = 1;
      else {
        r2.text = new TextDecoder().decode(buf);
        try { r2.text = pretty(JSON.parse(r2.text)); r2.json = 1; } catch {}
      }
    } catch (e) {
      const t = JSON.stringify({ ok: false, error: e.code, message: e.message });
      r2 = { status: e.status || 0, ms: ms(), size: e.status ? utf8(t).length : null, err: e, text: pretty(JSON.parse(t)), json: 1 };
    }
    setBusy(false); setRes(r2);
    setTimeout(() => resRef.current && resRef.current.scrollIntoView({ block: 'nearest', behavior: 'smooth' }), 30);
  }

  const copyArgs = () => {
    const e = kind === 'binary' && (exs.find(x => x.name === exName) || exs[0]), hx = e && typeof e.value === 'string' && hexOf(e);
    return { it, uri: uri(), kind, json: chk && !chk.parse && !chk.empty ? chk.v : undefined, text: body, hex: hx, rep: (hx && e.x['x-repeat']) || 1, auth: needKey };
  };

  // 回复：200 的结构与示例
  const ok200 = deref(spec, (o.responses || {})['200'] || (o.responses || {})['201']);
  const rct = ok200 && ok200.content && Object.keys(ok200.content)[0];
  const rmedia = rct ? ok200.content[rct] : null;
  const rex = rmedia && (rmedia.example !== undefined ? rmedia.example : rmedia.examples ? (deref(spec, Object.values(rmedia.examples)[0]) || {}).value : undefined);
  const rsample = rex === undefined && rct && rct.includes('json') && rmedia.schema ? sample(spec, rmedia.schema) : undefined;
  const exText = rex !== undefined ? (typeof rex === 'string' ? rex : pretty(rex)) : rsample !== undefined ? pretty(rsample) : '';
  const own = Object.entries(o['x-errors'] || {}), common = Object.entries((spec.components || {})['x-errors'] || {});
  const cur = exs.find(x => x.name === exName);
  const ei = res && res.err && xerr(res.err.code);
  const canFill = n => kind === 'json' && exs.some(x => x.name === n);
  const bops = kind === 'binary' && media.schema && (deref(spec, media.schema) || {})['x-ops'];   // 时间线这类二进制体的操作码表
  const H3 = [L('名称', 'Name'), L('类型', 'Type'), L('说明', 'Description')];
  const errTbl = list => html`<${Tbl} h=${[L('错误码', 'Code'), 'HTTP', L('说明', 'Description')]} rows=${list.map(([c, e]) => [html`<code>${c}</code>`,
    html`<code class=${e.status >= 500 ? 'e5' : 'e4'}>${e.status || ''}</code>`,
    html`<${Rich} t=${T(e)} cls="ap-pd" />${e.example && canFill(e.example) && html`<button class="ap-tx a" style="margin-left:-8px" onClick=${() => fill(e.example)}>${L('填入调试台', 'Try in console')}</button>`}`])} />`;
  const typeCell = sc => sc && html`<${Ty} spec=${spec} raw=${sc} /> <${Chips} s=${deref(spec, sc)} />`;
  const desc = x => html`<${Rich} t=${T(x)} cls="ap-pd" />`;
  const panel = (k, label, body) => html`<${narrow ? 'div' : 'section'} class=${'ap-' + k} id=${'ap-p-' + k} role=${narrow ? 'tabpanel' : undefined}
    aria-labelledby=${narrow ? 'ap-t-' + k : undefined} aria-label=${narrow ? undefined : label}>${body}<//>`;

  const doc = panel('doc', L('文档', 'Docs'), html`<div class="ap-in">
    <div class="ap-g0">${T(it.tag, 'name')}</div>
    <h1 class="ap-h">${T(o, 'summary') || it.p}</h1>
    <div class="ap-ep"><${Mt} m=${it.m} /><code>${it.p}</code>
      <button class="ap-ib" title=${L('复制地址', 'Copy URL')} aria-label=${L('复制地址', 'Copy URL')} onClick=${note(() => `${it.m} ${location.origin}${it.p}`)}><${Icon} n="copy" /></button></div>
    <div class="ap-at">${needKey ? html`<span><${Ic} n="lock" />${L('HMAC 签名', 'HMAC signature')}</span>` : html`<span><${Ic} n="open" />${L('开放', 'Open')}</span>`}
      ${o['x-only'] === 'kernel' && html`<span><${Ic} n="chip" />${L('只在内核', 'Kernel only')}</span>`}
      ${o['x-only'] === 'prov' && html`<span><${Icon} n="wifi" />${L('只在配网期间', 'Wi-Fi setup only')}</span>`}
      ${risk && html`<span class="rk" title=${risk[1]()}><${Ic} n="warn" />${risk[0]()}</span>`}</div>
    <${Rich} t=${T(o)} />

    ${params.length > 0 && html`<${Sec} t=${L('参数', 'Parameters')} r=${[...new Set(params.map(p => p.in))].join(' · ')}><${Tbl} h=${H3}
      rows=${params.map(p => [html`<code class="ap-nm">${p.name}</code>${p.required && html` <span class="ap-rq">${L('必填', 'Required')}</span>`}`, typeCell(p.schema), desc(p)])} /><//>`}

    ${rb && html`<${Sec} t=${L('请求体', 'Request body')} r=${ct + (rb.required === false ? L(' · 可省', ' · optional') : '')}>
      ${media.schema && (kind === 'binary' ? html`<${Rich} t=${T(deref(spec, media.schema))} cls="ap-pd ap-rd" />` : html`<${Root} spec=${spec} raw=${media.schema} />`)}
      ${kind === 'binary' && exs.map(e => { const rows = hexRows(e), n = hexOf(e).length / 2; return html`<div class="ap-cap" style="margin-top:24px">${T(e.x, 'summary') || e.name}</div>
        <${Rich} t=${T(e.x)} cls="ap-pd ap-rd" />
        ${rows ? html`<${Tbl} h=${[L('十六进制', 'Hex'), L('含义', 'Meaning')]} rows=${rows.map(([h, m]) => [html`<code>${h}</code>`, m])} />`
          : html`<pre class="ap-cd">${String(e.value).trim().split(/\s+/).join('\n')}</pre><div class="ap-cap">${L(`共 ${n} 字节`, `${n} bytes`)}</div>`}`; })}
      ${bops && html`<details class="ap-more"><summary>${L(`操作码 · ${Object.keys(bops).length}`, `Op codes · ${Object.keys(bops).length}`)}</summary>
        <${Tbl} h=${[L('名称', 'Name'), L('代码', 'Code'), L('说明', 'Description')]} rows=${Object.entries(bops).map(([n, d]) => [html`<code>${n}</code>`, html`<code>${d.code}</code>`, desc(d)])} /></details>`}
    <//>`}

    ${ok200 && html`<${Sec} t=${L('回复', 'Reply')} r=${rct}>
      <${Rich} t=${T(ok200)} cls="ap-pd ap-rd" />
      ${rmedia && rmedia.schema && html`<${Root} spec=${spec} raw=${rmedia.schema} />`}
      ${ok200.headers && html`<${Tbl} h=${[L('回复头', 'Header'), H3[1], H3[2]]} rows=${Object.entries(ok200.headers).map(([n, hd]) => [html`<code>${n}</code>`, typeCell(hd.schema), desc(hd)])} />`}
      ${exText && html`<div class="ap-cap" style="margin-top:16px">${rex !== undefined ? L('示例', 'Example') : L('示例 · 按结构生成', 'Example · generated from the schema')}</div>
        <pre class="ap-cd" dangerouslySetInnerHTML=${{ __html: hlJson(exText) }} />`}
    <//>`}

    ${(own.length > 0 || common.length > 0) && html`<${Sec} t=${L('错误码', 'Error codes')}>
      ${own.length > 0 && errTbl(own)}
      ${common.length > 0 && html`<details class="ap-more"><summary>${L(`所有接口都可能遇到的 ${common.length} 个`, `${common.length} common to all endpoints`)}</summary>${errTbl(common)}</details>`}
    <//>`}
  </div>`);

  const sc = res && (!res.status || res.status >= 500 ? 'e5' : res.status >= 400 ? 'e4' : '');
  const tabs = [['b', L('正文', 'Body')], ['h', L('头', 'Headers')]];
  const tryit = panel('try', L('调试台', 'Console'), html`<div class="ap-pn">
    <div class="ap-hd"><b>${L('请求', 'Request')}</b><${Mt} m=${it.m} /><code title=${it.p}>${it.p}</code>
      ${!needKey ? html`<span class="ap-au">${L('无需签名', 'No signature')}</span>`
        : paired ? html`<span class="ap-au"><span class="dot"></span>${L('已配对', 'Paired')}</span>`
        : html`<span class="ap-au"><span class="dot off"></span>${L('未配对', 'Not paired')}</span><button class="ap-tx a" onClick=${pair}>${L('配对', 'Pair')}</button>`}</div>
    <div class="ap-bd">
      ${params.length > 0 && html`<div class="ap-k"><div class="ap-lb">${L('参数', 'Parameters')}</div>
        ${params.map(p => { const s2 = deref(spec, p.schema) || {}, ph = p.example ?? s2.example ?? s2.default; return html`<label class="ap-fr"><code>${p.name}${p.required && html`<i> *</i>`}</code>
          <input value=${q[p.name] || ''} placeholder=${ph != null ? String(ph) : tyText(spec, p.schema)} spellcheck=${false} onInput=${e => setQ({ ...q, [p.name]: e.target.value })} /></label>`; })}</div>`}

      ${rb && html`<div class="ap-k"><div class="ap-lb">${L('请求体', 'Request body')}<code>${ct}</code><span class="grow"></span>
          ${kind === 'json' && html`<button class="ap-tx" disabled=${!chk || !chk.v} onClick=${() => setBody(pretty(chk.v))}>${L('格式化', 'Format')}</button>`}
          ${editable && html`<button class="ap-tx" onClick=${() => fill(exName)}>${L('重置', 'Reset')}</button>`}</div>
        ${exs.length > 0 && kind !== 'form' && html`<label class="ap-sel">${L('示例', 'Example')}<select value=${exName} onChange=${e => fill(e.target.value)}>
          ${exs.map(e => html`<option value=${e.name}>${T(e.x, 'summary') || e.name}</option>`)}</select></label>`}
        ${cur && cur.x.description && html`<div class="ap-hint">${T(cur.x)}</div>`}
        ${editable ? html`<${Editor} value=${body} onInput=${setBody} onRun=${() => !invalid && send()} hl=${kind === 'json'} label=${L('请求体', 'Request body')} />`
          : html`<div class="ap-note">${kind === 'form' ? L('手机配网页用，只在配网期间、连着设备热点时有效。', 'Used by the phone setup page; works only during Wi-Fi setup, on the device hotspot.')
            : L('二进制请求体网页不发送。用命令行 stick（如 stick preview、stick hid-play），或「复制为」。', 'The web app doesn’t send binary bodies. Use the stick CLI (e.g. stick preview, stick hid-play), or Copy as.')}</div>`}
        ${chk && html`<div class=${'ap-ck' + (invalid ? ' bad' : '')}>
          ${chk.parse ? html`✗ ${L('不是合法 JSON', 'Not valid JSON')}<div class="ap-cr"><p>${chk.parse}</p></div>`
          : chk.errs.length ? html`✗ ${L(`${chk.errs.length} 处问题`, chk.errs.length > 1 ? `${chk.errs.length} problems` : '1 problem')}
            ${chk.errs.map(e => html`<div class="ap-cr"><code>${whereText(e) || L('请求体', 'Request body')}</code><p>${msg(e)}</p>
              ${e.fix && html`<div><code title=${JSON.stringify(e.fix.value)}>${JSON.stringify(e.fix.value)}</code><button class="ap-tx a" onClick=${() => fixAt(e.anchor, e.fix.value)}>${L('改成这样', 'Use this')}</button></div>`}</div>`)}`
          : `✓ ${chk.empty ? L('不带请求体', 'No body') : L('符合结构', 'Matches the schema')}`}</div>`}
      </div>`}

      ${risk && !blocked && html`<label class="ap-rk"><input type="checkbox" checked=${ack} onChange=${e => setAck(e.target.checked)} /><span>${L('我知道：', 'I understand: ')}${risk[1]()}</span></label>`}
      ${kind !== 'form' && html`<div class="ap-sb">
        ${!blocked && (needKey && !paired ? html`<button class="ap-go" onClick=${pair}><${Icon} n="key" />${L('先配对', 'Pair first')}</button>`
          : html`<button class="ap-go" disabled=${!ready || invalid} onClick=${send}><${Icon} n="play" />${busy ? L('发送中…', 'Sending…') : L('发送', 'Send')}<kbd>${MAC ? '⌘↵' : 'Ctrl ↵'}</kbd></button>`)}
        ${invalid && ready && html`<button class="ap-tx" onClick=${send} title=${L('跳过校验，看设备自己怎么报错', 'Skip the check to see how the device reports it')}>${L('仍然发送', 'Send anyway')}</button>`}
        ${missing.length > 0 && html`<span class="ap-mu">${L(`缺 ${missing.join('、')}`, `Missing ${missing.join(', ')}`)}</span>`}
        <span class="grow"></span>
        <${CopyAs} items=${[['Python', note(() => pyCode(copyArgs()), L('已复制 Python 代码', 'Python code copied'))], [L('HTTP 原文', 'Raw HTTP'), note(() => httpRaw(copyArgs()))]]} />
      </div>`}

      <div class="ap-k" ref=${resRef} style="margin-top:24px">
        <div class="ap-lb">${res ? L('回复', 'Reply') : L('示例回复', 'Example reply')}</div>
        ${!res ? (exText ? html`<pre class="ap-cd dim" dangerouslySetInnerHTML=${{ __html: hlJson(exText) }} />` : html`<div class="ap-emp">${L('发送后在这里显示回复', 'The reply appears here after sending')}</div>`)
        : html`<div class="ap-rb"><div class="ap-st"><span class=${'ap-sc ' + sc}>${res.status ? `${res.status} ${res.st || ''}` : L('无法连接', 'No connection')}</span>${res.err && html`<code>${res.err.code}</code>`}
            <span class="ap-mu">${res.ms} ms</span>${res.size != null && html`<span class="ap-mu">${kb(res.size)}</span>`}
            ${res.hdr && html`<div class="ap-tabs" role="tablist" aria-label=${L('回复', 'Reply')}>${tabs.map(([k, t]) => html`<button role="tab" aria-selected=${tab === k} tabindex=${tab === k ? 0 : -1}
              onClick=${() => setTab(k)} onKeyDown=${e => /^Arrow(Left|Right)$/.test(e.key) && (setTab(tab === 'b' ? 'h' : 'b'), e.currentTarget.parentNode.querySelector('[tabindex="-1"]').focus())}>${t}</button>`)}</div>`}
            ${res.text && html`<button class="ap-ib" title=${L('复制', 'Copy')} aria-label=${L('复制回复', 'Copy reply')} style=${res.hdr ? '' : 'margin-left:auto'} onClick=${note(() => res.text)}><${Icon} n="copy" /></button>`}</div>
          ${res.err && html`<div class=${'ap-xe' + (sc === 'e5' ? ' r' : '')}>${ei ? T(ei) : errText(res.err)}
            ${res.err.message && res.err.message !== res.err.code && !(ei && T(ei) === res.err.message) && html`<div class="ap-mu">${L('设备说：', 'Device says: ')}${res.err.message}</div>`}
            ${ei && ei.example && canFill(ei.example) && html`<button class="ap-tx a" onClick=${() => fill(ei.example)}>${L('填入正确示例', 'Fill in a correct example')}</button>`}</div>`}
          ${tab === 'h' && res.hdr ? html`<pre class="ap-cd" role="tabpanel">${res.hdr}</pre>`
          : res.rgb ? html`<canvas ref=${canvas} class="ap-img" role="img" aria-label=${L('截屏', 'Screenshot')} />`
          : res.bin ? html`<div class="ap-emp">${L('二进制', 'Binary')} · ${kb(res.size)}</div>`
          : html`<pre class="ap-cd" role=${res.hdr ? 'tabpanel' : undefined} dangerouslySetInnerHTML=${{ __html: (res.json ? hlJson : escHtml)(res.text) }} />`}</div>`}
      </div>
    </div>
   </div>`);
  return html`${doc}${tryit}`;
}

// ---- 指南：标题、说明，然后一步一节（请求行、说明、请求体、回复示例） ----
function Guide({ it }) {
  const g = it.g;
  const json = v => html`<pre class="ap-cd" dangerouslySetInnerHTML=${{ __html: hlJson(pretty(v)) }} />`;
  return html`<section class="ap-doc ap-gd" id="ap-p-doc" aria-label=${L('文档', 'Docs')}><div class="ap-in">
    <div class="ap-g0">${T(it.tag, 'name')} · ${L('指南', 'Guide')}</div>
    <h1 class="ap-h">${T(g, 'title')}</h1>
    <${Rich} t=${T(g)} />
    ${g.steps.map((st, i) => {
      const r = st.request, qs = r.query ? '?' + Object.entries(r.query).map(([k, v]) => `${k}=${v}`).join('&') : '';
      return html`<${Sec} t=${`${i + 1}. ${T(st, 'title')}`}>
        <div class="ap-ep"><${Mt} m=${r.method} /><code>${r.path}${qs}</code>
          <a class="ap-tx" href=${'#/api/' + encodeURIComponent(`${r.method} ${r.path}` + ((g.ops || []).some(o => o.method === r.method && o.path === r.path) ? ' @' + g.id : ''))}>${L('打开这个接口', 'Open this endpoint')}</a></div>
        <${Rich} t=${T(st)} cls="ap-pd" />
        ${r.body !== undefined && html`<div class="ap-cap">${r.media === 'binary' ? L('请求体（二进制；下面按记录写成十六进制，一行一条）', 'Request body (binary; shown as hex, one record per line)')
            : r.media === 'text' ? L('请求体（text/plain，就是这份 JSON 的文本）', 'Request body (text/plain: the text of this JSON)') : L('请求体', 'Request body')}</div>
          ${r.media === 'binary' ? html`<pre class="ap-cd">${r.body.split(' ').join('\n')}</pre>
              ${r.records && html`<${Tbl} h=${['dt', 'op', 'a', 'b', 'c']} rows=${r.records.map(x => [x.dt, html`<code>${x.op}</code>`, x.a, x.b, x.c])} />`}`
            : json(r.body)}`}
        ${st.reply !== undefined && html`<div class="ap-cap">${L('回复示例', 'Example reply')}</div>${json(st.reply)}`}<//>`;
    })}</div></section>`;
}

// ---- 导航：搜索、分组（可折叠，当前组总展开）、行 = 方法 + 路径（摘要在悬停提示里） ----
function Nav({ groups, sel, q, setQ, shut, setShut, count, inRef, close }) {
  const nd = q.trim(), lo = nd.toLowerCase(), mk = t => marks(t, nd).map(([x, h]) => (h ? html`<mark>${x}</mark>` : x));
  return html`<div class="ap-nh">
      <div class="ap-nt">${L('接口', 'API')}<span>${count}</span>${close && html`<button class="ap-ib" aria-label=${L('关闭', 'Close')} onClick=${close}><${Ic} n="x" /></button>`}</div>
      <label class="ap-q"><${Ic} n="search" /><input ref=${inRef} type="search" placeholder=${L('搜索路径或说明', 'Search paths or descriptions')} aria-label=${L('搜索接口', 'Search endpoints')}
        value=${q} onInput=${e => setQ(e.target.value)} /><kbd aria-hidden="true">/</kbd></label></div>
    <nav class="ap-nl" aria-label=${L('接口列表', 'Endpoints')}>
      ${groups.map(g => { const open = !!nd || !shut[g.name] || g.items.includes(sel); return html`<div>
        <button class="ap-gh" aria-expanded=${open} onClick=${() => setShut({ ...shut, [g.name]: open })}><${Ic} n="down" />${g.label}<span>${g.items.length}</span></button>
        ${open && html`<ul>${g.items.map(it => {
          const sum = T(it.o, 'summary'), hint = lo && !keyOf(it).toLowerCase().includes(lo);   // 只有摘要命中：路径后面淡色带出摘要
          return html`<li><a class=${'ap-r' + (it === sel ? ' on' : '')} aria-current=${it === sel ? 'page' : undefined} href=${'#/api/' + encodeURIComponent(keyOf(it))}
            title=${it.guide ? sum : keyOf(it) + '\n' + sum} onClick=${close}>${it.guide ? html`<${Mt} m="GUIDE" /><span class="s">${mk(T(it.g, 'title'))}</span>`
              : html`<${Mt} m=${it.m} /><code>${mk(it.p)}</code>${hint && html`<span class="h">${mk(sum)}</span>`}`}</a></li>`;
        })}</ul>`}</div>`; })}
      ${!groups.length && html`<div class="empty">${L('没有匹配的接口', 'No matching endpoints')}</div>`}
    </nav>
    <div class="ap-nf"><a href="/openapi.json" target="_blank">openapi.json</a><a href=${L('/llms.txt', '/llms.en.txt')} target="_blank" title=${L('签名规则', 'Signing rules')}>${L('llms.txt', 'llms.en.txt')}</a></div>`;
}

/** 让导航里当前那行露出来（只滚导航自己，不动页面） */
function reveal(box) {
  const r = box && box.querySelector('.on');
  if (!r) return;
  const b = box.getBoundingClientRect(), e = r.getBoundingClientRect();
  if (e.top < b.top + 8 || e.bottom > b.bottom - 8) box.scrollTop += e.top - b.top - b.height / 3;
}

export default function Api({ pair }) {
  const s = useStore();
  const [spec, setSpec] = useState(null);
  const [err, setErr] = useState(null);
  const [q, setQ] = useState('');
  const [sel, setSel] = useState(null);
  const [view, setView] = useState('doc');   // 窄屏：文档 | 调试
  const [shut, setShut] = useState({});      // 收起的组
  const narrow = useMedia('(max-width:1023px)'), wide = useMedia('(min-width:1280px)');
  const dlg = useRef(), side = useRef(), sideIn = useRef(), dlgIn = useRef();
  const load = () => { setErr(null); loadSpec().then(setSpec, setErr); };
  useEffect(() => { load(); const c = document.body.classList; c.add('ap-on'); return () => c.remove('ap-on'); }, []);
  // 分组照 tags 的顺序，组内照定义里的顺序；没归组的放最后
  const all = useMemo(() => {
    if (!spec) return [];
    const out = [];
    for (const [p, ms] of Object.entries(spec.paths || {})) for (const [m, o] of Object.entries(ms)) {
      if (!['get', 'post', 'put', 'delete', 'patch'].includes(m)) continue;
      const tag = (spec.tags || []).find(t => t.name === (o.tags || [])[0]) || { name: '' };
      out.push({ m: m.toUpperCase(), p, o, tag });
    }
    const order = t => { const i = (spec.tags || []).indexOf(t); return i < 0 ? 1e9 : i; };
    const list = out.map((x, i) => [x, i]).sort((a, b) => order(a[0].tag) - order(b[0].tag) || a[1] - b[1]).map(x => x[0]);
    // 指南各成一组，插在 group.after 那一组的后面：指南本身 + ops 里的接口（同一个端点在这组里再列一次）
    for (const g of spec['x-guides'] || []) {
      const tag = { name: g.group.name, 'x-en': g.group['x-en'] };
      const items = [{ m: 'GUIDE', p: g.id, guide: true, g, tag,
        o: { summary: [g.title, g.summary].join(' '), 'x-en': { summary: [g['x-en'].title, g['x-en'].summary].join(' ') } } }];
      for (const r of g.ops || []) {
        const hit = list.find(it => !it.alias && !it.guide && it.m === r.method && it.p === r.path);
        if (hit) items.push({ ...hit, tag, alias: g.id, ex: r.example, q: r.query });
      }
      let at = -1;
      list.forEach((it, i) => { if (!it.alias && !it.guide && it.tag['x-id'] === g.group.after) at = i; });
      list.splice(at < 0 ? list.length : at + 1, 0, ...items);
    }
    return list;
  }, [spec]);
  useEffect(() => {   // #/api/<方法 路径> 选中那个接口（链接、前进后退都跟着走）；换了接口回到页顶
    if (!all.length) return;
    const f = () => {
      const k = decodeURIComponent((location.hash.match(/^#\/api\/(.+)$/) || [])[1] || '');
      setSel(cur => { const nx = all.find(it => keyOf(it) === k) || cur || all.find(it => !it.guide) || all[0]; if (cur && nx !== cur) scrollTo(0, 0); return nx; });
    };
    f();
    addEventListener('hashchange', f);
    return () => removeEventListener('hashchange', f);
  }, [all]);
  useEffect(() => reveal(side.current && side.current.querySelector('.ap-nl')), [sel, wide]);
  useEffect(() => { if (wide && dlg.current && dlg.current.open) dlg.current.close(); }, [wide]);
  const openDlg = srch => {
    const d = dlg.current;
    if (!d.open) d.showModal();
    requestAnimationFrame(() => {
      const box = d.querySelector('.ap-nl');
      reveal(box);
      ((!srch && box.querySelector('.on')) || dlgIn.current).focus({ preventScroll: true });
    });
  };
  useEffect(() => {   // 「/」聚焦搜索（窄屏先打开接口面板）
    const k = e => {
      if (e.key !== '/' || e.ctrlKey || e.metaKey || e.altKey || /^(INPUT|TEXTAREA|SELECT)$/.test(e.target.tagName) || e.target.isContentEditable || !spec) return;
      e.preventDefault();
      if (wide) sideIn.current.focus(); else openDlg(true);
    };
    addEventListener('keydown', k);
    return () => removeEventListener('keydown', k);
  }, [wide, spec]);

  if (err) return html`<div class="empty"><p class="err">${L('接口定义没取到：', 'Could not load the API definition: ')}${err.message}</p>
    <button class="btn sm ghost" onClick=${load}>${L('重试', 'Retry')}</button></div>`;
  if (!spec || !sel) return html`<div class="empty">${L('正在读接口定义…', 'Loading the API definition…')}</div>`;

  const nd = q.trim().toLowerCase(), groups = [];
  for (const it of all) {
    if (nd && ![it.m, it.p, it.o.summary, (it.o['x-en'] || {}).summary, it.tag.name, (it.tag['x-en'] || {}).name].join(' ').toLowerCase().includes(nd)) continue;
    let g = groups[groups.length - 1];
    if (!g || g.name !== it.tag.name) groups.push(g = { name: it.tag.name, label: T(it.tag, 'name') || L('其它', 'Other'), items: [] });
    g.items.push(it);
  }
  const close = () => dlg.current.close();
  const nav = inDlg => html`<${Nav} groups=${groups} sel=${sel} q=${q} setQ=${setQ} shut=${shut} setShut=${setShut} count=${all.length} inRef=${inDlg ? dlgIn : sideIn} close=${inDlg && close} />`;
  return html`<div class="ap" data-v=${sel.guide ? 'doc' : view}>
    ${wide ? html`<aside class="ap-nav" ref=${side}>${nav()}</aside>`
    : html`<div class="ap-bar">${narrow ? html`
        <button class="ap-pk" aria-haspopup="dialog" title=${T(sel.o, 'summary')} onClick=${() => openDlg()}>${sel.guide ? html`<span class="s">${T(sel.g, 'title')}</span>` : html`<${Mt} m=${sel.m} /><code class="s">${sel.p}</code>`}<${Ic} n="down" /></button>
        ${!sel.guide && html`<div class="ap-seg" role="tablist" aria-label=${L('视图', 'View')}>${[['doc', L('文档', 'Docs')], ['try', L('调试', 'Try')]].map(([k, t]) => html`
          <button role="tab" id=${'ap-t-' + k} aria-selected=${view === k} aria-controls=${'ap-p-' + k} tabindex=${view === k ? 0 : -1} onClick=${() => setView(k)}
            onKeyDown=${e => { if (/^Arrow(Left|Right)$/.test(e.key)) { const v = k === 'doc' ? 'try' : 'doc'; setView(v); document.getElementById('ap-t-' + v).focus(); } }}>${t}</button>`)}</div>`}`
      : html`<button class="ap-pk" aria-haspopup="dialog" onClick=${() => openDlg()}><${Ic} n="list" />${L('全部接口', 'All endpoints')}</button><span class="ap-mu">${all.length}</span>`}</div>`}
    ${sel.guide ? html`<${Guide} key=${keyOf(sel)} it=${sel} />`
      : html`<${Detail} key=${keyOf(sel)} spec=${spec} it=${sel} paired=${s.paired} pair=${pair} narrow=${narrow} setView=${setView} />`}
    <dialog ref=${dlg} class="ap-dlg" closedby="any" aria-label=${L('全部接口', 'All endpoints')}
      onClick=${e => { const r = e.currentTarget.getBoundingClientRect(); if (e.target === e.currentTarget && (e.clientX > r.right || e.clientY > r.bottom || e.clientX < r.left || e.clientY < r.top)) close(); }}>${!wide && nav(true)}</dialog>
  </div>`;
}
