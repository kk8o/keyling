// 积木编辑器（#/edit/fs/<宏名>、#/edit/sd/<宏名>、#/edit/new，不进导航）：Blockly 风格（自己写，不嵌 Blockly 库），宏 JSON（core/macro-format.js）。
// 左边积木箱（分类配色）、中间工作区（开始帽子块 + 一串积木，重复是 C 形）、右边 JSON（实时、选中的积木高亮）。
// 指针事件拖放（鼠标与触屏）：拖一块带着它下面的一串（按住 Alt 只拖这一块），松手吸附到最近的连接点（不散放），
// 拖回积木箱或垃圾桶删除；Delete 只删选中的这一块（重复连同里面的），下面的补上。窄屏：分类条 + 弹层点选追加，积木靠左边把手拖动，长按出菜单。
// 读设备上的宏：写法不对（顶层 v、key / type / scroll）的不打开，说清楚怎么改；保存写 author blocks、rev 加 1，先核对 rev，被别人（Agent）改过就问。
// 校验：结构 web/spec/macro.schema.json（core/schema.js）+ 规则 core/macro-format.js 的 ruleErrors，错误挂到积木下面。
import { useEffect, useLayoutEffect, useRef, useState } from 'preact/hooks';
import { html, Icon, Sheet, More, copyText, download, errText } from '../core/ui.js';
import { useStore, toast } from '../core/store.js';
import { L } from '../core/i18n.js';
import * as V from '../core/macro-format.js';
import * as pad from '../core/pad.js';
import * as M from '../core/macros.js';
import * as api from '../core/api.js';
import { Countdown } from '../core/trial.js';
import { explain, msg } from '../core/schema.js';

const D = V.SCHEMA;
const CSS = `@media (min-width:721px){body.bk-wide main{max-width:1500px;padding-bottom:24px}}
body.bk-dragging{user-select:none;-webkit-user-select:none}
.bk-head{display:flex;flex-wrap:wrap;align-items:center;gap:8px;margin-bottom:12px}
.bk-head .bk-name{width:auto;flex:1 1 200px;min-width:140px;max-width:360px;padding:6px 10px;font-size:17px;font-weight:600}
.bk-on{color:var(--accent)!important;box-shadow:inset 0 0 0 1px var(--accent)!important}
.bk-nerr{font-size:13px;margin:-4px 0 10px}
.bk-head+.note,.bk-nerr+.note{margin-bottom:10px}
.bk-rec{color:var(--red)}.bk-rec .icon{animation:bk-blink 1s infinite}@keyframes bk-blink{50%{opacity:.3}}
.bk-grid{display:grid;grid-template-columns:248px minmax(0,1fr) 340px;gap:12px;grid-template-rows:minmax(0,1fr);height:calc(100dvh - 230px);min-height:440px}
.bk-grid.nojson{grid-template-columns:248px minmax(0,1fr)}.bk-grid.nojson .bk-json{display:none}
.bk-tb,.bk-json{position:relative;background:var(--surf);border:1px solid var(--line);border-radius:12px;overflow:auto;min-width:0}
.bk-tb{padding:8px 10px 20px}
.bk-tb h3{display:flex;align-items:center;gap:7px;font-size:12px;font-weight:600;color:var(--t2);margin:10px 0 8px}
.bk-tb h3 i,.bk-cats i{width:10px;height:10px;border-radius:3px;background:var(--bc)}
.bk-tb .bk-b,.bk-list .bk-b{margin-bottom:14px}.bk-tb .bk-row{cursor:grab;flex-wrap:nowrap}.bk-tb .bk-b{max-width:none;width:max-content}
.bk-canvas>.bk-hat{width:max-content;min-width:180px}
.bk-tb .bk-fld,.bk-list .bk-fld,.bk-float .bk-fld{pointer-events:none}
.bk-tb.del::after{content:attr(data-del);position:absolute;inset:0;display:grid;place-items:center;font-weight:600;color:#fff;background:color-mix(in srgb,var(--red) 55%,transparent);border-radius:12px}
.bk-wsw{position:relative;min-width:0}
.bk-ws{height:100%;overflow:auto;border-radius:12px;border:1px solid var(--line);background:#0a0e15 radial-gradient(rgba(255,255,255,.07) 1px,transparent 1.3px) 0 0/22px 22px}
.bk-canvas{padding:18px 18px 150px;min-width:max-content}
.bk-stack{display:flex;flex-direction:column;align-items:flex-start;min-height:10px}
.bk-canvas>.bk-stack{min-height:60px}
.bk-hint{font-size:12px;color:var(--t3);padding:6px 4px}
.bk-b{display:flex;flex-direction:column;align-items:stretch;max-width:100%}
.bk-pd{--bc:#c8503c}.bk-ps{--bc:#b5477f}.bk-kb{--bc:#3478d4}.bk-ms{--bc:#1f8a5b}.bk-tm{--bc:#a96a10}.bk-fl{--bc:#7a63e0}.bk-hat{--bc:#2a8fc4}
.bk-row,.bk-foot{position:relative;z-index:0;--nx:14px;--tx:14px}
.bk-row{display:flex;flex-wrap:wrap;align-items:center;gap:5px 6px;min-height:40px;min-width:96px;padding:9px 12px 8px 10px;color:#fff;font-size:14px;font-weight:600;line-height:1.3;user-select:none;-webkit-user-select:none;cursor:grab}
.bk-row::before,.bk-foot::before{content:"";position:absolute;inset:0;z-index:-1;background:var(--bc);border-radius:6px;
  -webkit-mask:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 30 7'%3E%3Cpath d='M0 0h30l-6 7H6z'/%3E%3C/svg%3E") var(--nx) 0/30px 7px no-repeat,linear-gradient(#000 0 0);
  -webkit-mask-composite:xor;mask:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 30 7'%3E%3Cpath d='M0 0h30l-6 7H6z'/%3E%3C/svg%3E") var(--nx) 0/30px 7px no-repeat exclude,linear-gradient(#000 0 0)}
.bk-row::after,.bk-foot::after{content:"";position:absolute;left:var(--tx);top:100%;width:30px;height:7px;z-index:-1;background:var(--bc);clip-path:polygon(0 0,100% 0,80% 100%,20% 100%)}
.bk-c>.bk-row{--tx:32px}.bk-c>.bk-row::before{border-bottom-left-radius:0}
.bk-c.fold>.bk-row{--tx:14px}.bk-c.fold>.bk-row::before{border-bottom-left-radius:6px}
.bk-mouth{position:relative;padding-left:18px;min-height:30px}
.bk-mouth::before{content:"";position:absolute;left:0;top:-1px;bottom:-1px;width:18px;background:var(--bc)}
.bk-mouth>.bk-stack{min-height:30px}
.bk-foot{height:18px;min-width:96px;--nx:32px;cursor:grab}.bk-foot::before{border-top-left-radius:0}
.bk-hat>.bk-row{padding-top:13px;cursor:default}.bk-hat>.bk-row::before{-webkit-mask:none;mask:none;border-radius:20px 20px 6px 6px}
.bk-mk>.bk-row{--bc:rgba(150,162,184,.55);min-height:0;padding:0}
.bk-b.sel>.bk-row,.bk-b.sel>.bk-foot{filter:drop-shadow(0 0 1px #fff) drop-shadow(0 0 1px #fff) drop-shadow(0 0 2px #ffe36e)}
.bk-b.sel>.bk-mouth::before{box-shadow:-2px 0 0 #ffe36e}
.bk-b.bad>.bk-row{filter:drop-shadow(0 0 1px #ff3b46) drop-shadow(0 0 1px #ff3b46) drop-shadow(0 0 1px #ff3b46)}
.bk-b.bad.sel>.bk-row{filter:drop-shadow(0 0 1px #ff3b46) drop-shadow(0 0 1px #ff3b46) drop-shadow(0 0 3px #ffe36e)}
.bk-w{white-space:nowrap}.bk-u{font-weight:500;opacity:.85;white-space:nowrap}
.bk-fld{display:inline-flex;align-items:center;gap:3px;height:24px;width:auto;min-width:0;padding:0 7px;border:0;border-radius:6px;background:rgba(255,255,255,.95);color:#17202c;font:600 13px/24px ui-monospace,Consolas,monospace;cursor:pointer}
input.bk-fld,textarea.bk-fld{cursor:text;field-sizing:content;min-width:3ch;max-width:260px;padding:0 6px;border:0}
input.bk-fld:focus,textarea.bk-fld:focus{outline:2px solid #ffe36e;border:0}
input.bk-num{text-align:center;min-width:2.5ch}
textarea.bk-txt{resize:none;max-height:24px;white-space:pre;overflow:hidden}
textarea.bk-txt:focus{max-height:none;min-height:70px;min-width:220px;white-space:pre-wrap;overflow:auto;line-height:1.45;padding:4px 6px}
select.bk-fld{background:rgba(0,0,0,.24);color:#fff;border:1px solid rgba(255,255,255,.35);font:600 13px system-ui,sans-serif;padding:0 4px}
select.bk-fld option{color:#17202c;background:#fff}
.bk-keys{background:none;padding:0;gap:3px;color:#fff}
.bk-k{display:inline-block;height:22px;padding:0 6px;border-radius:5px;background:#eef2f8;color:#17202c;line-height:21px;font-size:12.5px;box-shadow:inset 0 -2px 0 rgba(0,0,0,.2)}
.bk-pt{gap:5px}.bk-pt svg{width:15px;height:15px}
.bk-chip{border:0;border-radius:6px;padding:2px 9px;font-size:12.5px;font-weight:600;color:#fff;background:rgba(0,0,0,.22)}
.bk-chip.on{background:#fff;color:#17202c}
.bk-tag{font:500 10px/15px ui-monospace,Consolas,monospace;font-style:normal;color:#fff;background:rgba(0,0,0,.34);border-radius:4px;padding:0 4px;white-space:nowrap}
.bk-tag.x{background:none;outline:1px dashed rgba(255,255,255,.7);outline-offset:-1px}
.bk-cap{flex-basis:100%;display:flex;align-items:center;gap:4px;margin-top:-3px}
.bk-cap input.bk-fld{height:19px;font:500 11.5px/19px system-ui,sans-serif;background:rgba(0,0,0,.28);color:#fff}
.bk-cap svg{width:13px;height:13px;opacity:.8}
.bk-errs{width:0;min-width:100%;margin:9px 0 4px}
.bk-msg{display:flex;flex-wrap:wrap;gap:4px 8px;align-items:center;width:max-content;max-width:min(380px,calc(100vw - 64px));margin-bottom:3px;padding:4px 8px;border-radius:6px;
  border:1px solid color-mix(in srgb,var(--red) 70%,transparent);background:color-mix(in srgb,var(--red) 16%,var(--surf));color:var(--t1);font:500 12px/1.45 system-ui,sans-serif;cursor:default}
.bk-msg code{background:rgba(255,255,255,.12);border-radius:3px;padding:0 3px;font-size:11.5px}
.bk-fix{border:0;border-radius:5px;background:#fff;color:#b0141f;font:600 12px system-ui,sans-serif;padding:1px 7px}
.bk-grip{display:none;align-self:stretch;width:14px;margin:-6px 0 -6px -4px;touch-action:none;cursor:grab;background:radial-gradient(circle,rgba(255,255,255,.85) 1.3px,transparent 1.8px) 0 0/7px 7px}
@media (pointer:coarse),(max-width:720px){.bk-grip{display:block}}
.bk-trash{position:absolute;right:14px;bottom:14px;width:46px;height:46px;border-radius:12px;display:grid;place-items:center;color:var(--t3);background:var(--surf2);border:1px solid var(--line);transition:transform .12s}
.bk-trash.on{color:#fff;background:var(--red);transform:scale(1.15)}
.bk-float{position:fixed;left:0;top:0;z-index:50;pointer-events:none;filter:drop-shadow(0 10px 18px rgba(0,0,0,.45))}
.bk-float.del{opacity:.45}
body.bk-dragging,body.bk-dragging *{cursor:grabbing!important}
.bk-json{display:flex;flex-direction:column;overflow:hidden}
.bk-json .hd{display:flex;align-items:center;gap:8px;padding:6px 8px 6px 12px;border-bottom:1px solid var(--line);font-size:13px;color:var(--t2)}
.bk-json pre{margin:0;flex:1;overflow:auto;padding:8px 0 40px;font:12px/1.6 ui-monospace,Consolas,monospace}
.bk-json .ln{padding:0 10px;white-space:pre;border-left:3px solid transparent;cursor:pointer}
.bk-json .ln.on{background:color-mix(in srgb,var(--accent) 16%,transparent);border-left-color:var(--accent)}
.bk-json .ln.bad{color:var(--red)}
.bk-sum{display:flex;flex-wrap:wrap;gap:6px 16px;align-items:center;margin-top:10px;font-size:13px;color:var(--t2)}
.bk-sum b{color:var(--t1);font-weight:600}
.bk-sum .bk-note{flex:1 1 220px;max-width:480px;padding:5px 10px;font-size:13px}
.bk-cats{display:none;gap:8px;overflow-x:auto;margin-bottom:10px;padding:2px}
.bk-cats button{flex:none;display:flex;align-items:center;gap:6px;border:1px solid var(--line);border-radius:99px;padding:6px 12px;background:var(--surf2);font-size:13px;font-weight:600}
.bk-cats.del button{border-color:var(--red);color:var(--red)}
.bk-pop{position:fixed;z-index:46;width:max-content;max-width:calc(100vw - 16px);padding:12px;border-radius:12px;background:var(--toast);border:1px solid var(--line);box-shadow:0 14px 40px rgba(0,0,0,.45)}
.bk-pop .t{display:flex;align-items:center;gap:8px;font-size:13px;color:var(--t2);margin-bottom:8px}
.bk-mods{display:flex;flex-wrap:wrap;gap:4px}
.bk-mods button{border:1px solid var(--line);background:var(--surf2);color:var(--t2);border-radius:7px;padding:3px 9px;font:600 12px ui-monospace,Consolas,monospace}
.bk-mods button.on{background:var(--accent);border-color:var(--accent);color:var(--ink)}
.bk-kbd{--u:min(27px,calc((100vw - 52px)/18.5));display:flex;flex-direction:column;gap:3px;margin:10px 0}
.bk-kbd .r{display:flex}.bk-kbd .r0{margin-bottom:calc(var(--u)*.22)}
.bk-kbd .k{flex:none;height:calc(var(--u) - 3px);margin-right:3px;padding:0;border:0;border-radius:4px;background:var(--surf2);color:var(--t1);font:600 calc(var(--u)*.38)/1 system-ui,sans-serif;box-shadow:inset 0 -2px 0 rgba(0,0,0,.22);overflow:hidden;white-space:nowrap}
.bk-kbd .k:hover{background:color-mix(in srgb,var(--accent) 30%,var(--surf2))}
.bk-kbd .k.on{background:var(--accent);color:var(--ink)}
.bk-kbd .k.md{color:var(--t2)}
.bk-pad{position:relative;width:300px;max-width:100%;aspect-ratio:16/9;margin:4px 0 10px;border-radius:8px;background:#0b1018 linear-gradient(90deg,transparent 49.8%,rgba(255,255,255,.08) 50%,transparent 50.2%),linear-gradient(transparent 49.6%,rgba(255,255,255,.08) 50%,transparent 50.4%);border:1px solid var(--line);cursor:crosshair;touch-action:none}
.bk-sep{width:1px;height:18px;background:var(--line);margin:0 4px}.bk-chip .icon{width:14px;height:14px;margin-right:3px}
.bk-rng{width:110px;accent-color:#fff}
.bk-lanes{display:flex;flex-wrap:wrap;gap:6px 12px;align-items:flex-start;padding-top:2px;padding-bottom:8px}
.bk-lane{min-width:130px;padding-left:8px;border-left:2px dashed rgba(150,162,184,.45)}.bk-lane>.bk-stack{min-height:36px}
.bk-lh{display:flex;align-items:center;gap:6px;height:20px;font-size:11.5px;color:var(--t3)}.bk-lh button{border:0;background:none;color:var(--t3);padding:0 4px;font-size:12px}.bk-lh button:hover{color:var(--err)}
.bk-b.now>.bk-row{filter:drop-shadow(0 0 1px #6ef0a0) drop-shadow(0 0 2px #6ef0a0) drop-shadow(0 0 3px #6ef0a0)}
.bk-dial.sm{width:150px;height:150px;cursor:default}.bk-dial.xs{width:44px;height:44px;cursor:default;border-radius:8px;flex:none}.bk-dial .tr{fill:none;stroke:var(--accent);stroke-width:2.5;stroke-linejoin:round}
.bk-seq{display:flex;flex-wrap:wrap;gap:4px;min-height:22px;align-items:center}.bk-pts{display:flex;flex-direction:column;gap:4px;max-height:190px;overflow:auto}
.bk-cmp{display:flex;flex-wrap:wrap;align-items:center;gap:4px 6px}.bk-cmp b{width:100%;font-size:12px;color:var(--t2)}.bk-pop input[type=checkbox]{width:auto;margin:0}
.bk-pv{display:flex;flex-wrap:wrap;align-items:center;gap:8px;margin-top:10px;padding:8px 10px;border:1px solid var(--line);border-radius:10px;font-size:13px}
.bk-pv input[type=range]{flex:1 1 200px;min-width:120px;margin:0}.bk-pvt{font:12.5px ui-monospace,Consolas,monospace;color:var(--t2);min-width:15ch}
.bk-bar{position:relative;width:8px;height:44px;border-radius:4px;background:#111722;border:1px solid var(--line);overflow:hidden;flex:none}.bk-bar i{position:absolute;left:0;right:0;bottom:0;background:var(--accent)}
.bk-btns{display:flex;flex-wrap:wrap;gap:4px;min-width:70px}.bk-btns b{padding:1px 7px;border-radius:6px;background:var(--accent);color:#fff;font-size:12px}
.bk-stk{display:flex;flex-wrap:wrap;gap:14px;max-width:520px}.bk-stkside{display:flex;flex-direction:column;gap:8px;width:220px;font-size:13px}
.bk-dial{width:240px;height:240px;max-width:100%;touch-action:none;cursor:crosshair;border-radius:12px;background:#0b1018;outline:none}.bk-dial:focus-visible{box-shadow:0 0 0 2px var(--accent)}
.bk-dial .sq{fill:none;stroke:rgba(255,255,255,.06);stroke-dasharray:3 4}.bk-dial .rim{fill:#111722;stroke:var(--line);stroke-width:1.5}
.bk-dial .g{stroke:rgba(255,255,255,.09);fill:none}.bk-dial .d{stroke-dasharray:2 4}.bk-dial .dz{fill:rgba(255,190,80,.08);stroke:rgba(255,190,80,.5);stroke-dasharray:3 3}
.bk-dial .path{stroke:var(--t3);stroke-width:2}.bk-dial .glide{stroke:var(--accent);stroke-dasharray:6 5}.bk-dial .from{fill:none;stroke:var(--t3);stroke-width:2}
.bk-dial .knob{fill:var(--accent);stroke:#fff;stroke-width:2;filter:drop-shadow(0 0 6px var(--accent))}
.bk-stkside label input{width:auto;margin:0}.bk-dirs{display:grid;grid-template-columns:repeat(3,38px);gap:4px}.bk-dirs .btn{padding:4px;justify-content:center}
.bk-pad i{position:absolute;width:12px;height:12px;margin:-6px 0 0 -6px;border-radius:50%;background:var(--ok);box-shadow:0 0 10px var(--ok)}
.bk-pop .bk-num{background:var(--surf2);color:var(--t1);border:1px solid var(--line)}
.bk-menu{position:fixed;right:auto;top:auto;z-index:47}
.bk-imp{max-width:900px!important;max-height:calc(100dvh - 32px);overflow:auto}
.bk-imp .g{display:grid;grid-template-columns:1fr 1fr;gap:12px;margin-top:10px}
.bk-imp textarea{min-height:300px;font:12.5px/1.5 ui-monospace,Consolas,monospace;resize:vertical}
.bk-imp .code{min-height:300px;max-height:52vh;overflow:auto;white-space:pre;font-size:12.5px;margin:0}
.bk-list{max-height:60vh;overflow:auto;padding-top:6px}
@media (max-width:1100px){.bk-grid{grid-template-columns:220px minmax(0,1fr) 280px}.bk-grid.nojson{grid-template-columns:220px minmax(0,1fr)}}
@media (max-width:720px){
  .bk-grid,.bk-grid.nojson{display:block;height:auto;min-height:0}
  .bk-tb{display:none}.bk-cats{display:flex}
  .bk-ws{height:auto;min-height:52vh;overflow:visible}
  .bk-canvas{min-width:0;padding:14px 12px 90px}
  .bk-json{margin-top:12px;max-height:60vh}
  .bk-trash{position:fixed;bottom:84px;right:16px;z-index:48;display:none}.bk-trash.drag{display:grid}
  .bk-imp .g{grid-template-columns:1fr}.bk-imp textarea,.bk-imp .code{min-height:160px}
  .bk-pop{left:0!important;right:0;bottom:0;top:auto!important;width:auto;max-width:none;border-radius:16px 16px 0 0;padding-bottom:calc(14px + env(safe-area-inset-bottom))}
}`;
if (!document.getElementById('bk-css')) {
  const st = document.createElement('style');
  st.id = 'bk-css'; st.textContent = CSS;
  document.head.appendChild(st);
}

// ---- 积木的种类、分类、文字（术语照 site/i18n/glossary.md） ----
const CAT = {
  kb: [() => L('键盘', 'Keyboard'), ['tap', 'down', 'up', 'text', 'media']],
  ms: [() => L('鼠标', 'Mouse'), ['moveto', 'move', 'click', 'press', 'release', 'wheel', 'hwheel']],
  tm: [() => L('时间', 'Timing'), ['wait', 'waitr']],
  fl: [() => L('流程', 'Flow'), ['repeat']],
  pd: [() => L('手柄按键', 'Buttons'), ['btn', 'btn_down', 'btn_up', 'mash', 'trigger', 'neutral']],
  ps: [() => L('摇杆', 'Sticks'), ['stick', 'flick', 'motion', 'circle', 'wave', 'path']],
};
// 积木箱按宏的种类分（12-09）：键盘宏有键盘、鼠标，手柄宏有手柄按键、摇杆；时间、流程两边都有（手柄宏没有随机等待，多一个「同时」）
const PADCAT = { tm: ['wait'], fl: ['together', 'repeat'] };
const catsOf = kind => kind === 'gamepad' ? ['pd', 'ps', 'tm', 'fl'].map(k => [k, [CAT[k][0], PADCAT[k] || CAT[k][1]]])
  : Object.entries(CAT).filter(([k]) => k !== 'pd' && k !== 'ps');
const CATOF = {};
for (const [c, [, ks]] of Object.entries(CAT)) for (const k of ks) CATOF[k] = c;
CATOF.together = 'fl';
const WORD = {
  tap: ['点按', 'Tap'], down: ['按住', 'Key down'], up: ['松开', 'Key up'], text: ['打字', 'Type'], media: ['多媒体', 'Media'],
  moveto: ['移到', 'Move to'], move: ['移动', 'Move'], click: ['点击', 'Click'], press: ['按住鼠标', 'Mouse down'], release: ['松开鼠标', 'Mouse up'],
  wheel: ['滚轮', 'Scroll'], hwheel: ['横向滚轮', 'H-scroll'], wait: ['等待', 'Wait'], waitr: ['随机等待', 'Random wait'], repeat: ['重复', 'Repeat'],
  btn: ['按一下手柄', 'Press'], btn_down: ['按住手柄', 'Hold'], btn_up: ['松开手柄', 'Let go'], mash: ['连发', 'Mash'], trigger: ['扳机', 'Trigger'], neutral: ['手柄回中', 'Reset pad'],
  stick: ['摇杆', 'Stick'], flick: ['拨一下', 'Flick'], motion: ['搓招', 'Motion'], circle: ['转圈', 'Circle'], wave: ['摆动', 'Wave'], path: ['轨迹', 'Path'], together: ['同时', 'Together'],
};
const PADL = () => ({ a: 'A', b: 'B', x: 'X', y: 'Y', lb: 'LB', rb: 'RB', ls: 'LS', rs: 'RS',
  start: 'Start', back: 'Back', guide: 'Guide', dpad_up: L('十字↑', 'D-pad↑'), dpad_down: L('十字↓', 'D-pad↓'), dpad_left: L('十字←', 'D-pad←'), dpad_right: L('十字→', 'D-pad→') });
const SIDE = () => ({ left: L('左', 'Left'), right: L('右', 'Right') });
const BRIEF = { btn: ['按下再松开', 'press and release'], btn_down: ['按下不松', 'press and keep held'], btn_up: ['松开按住的键', 'release a held button'], mash: ['快速连按', 'rapid presses'],
  trigger: ['压到多深', 'pull to a depth'], neutral: ['全部松开、回中', 'release everything'], stick: ['推到某处并保持', 'push and hold'], flick: ['推一下就回中', 'push and return'],
  motion: ['依次推几个方向', 'directions in sequence'], circle: ['画圈', 'go around'], wave: ['来回摆', 'swing back and forth'], path: ['照画的路线走', 'follow a drawn path'],
  together: ['几条轨一起做', 'lanes run side by side'] };
const lc = v => typeof v === 'string' ? v.toLowerCase() : v;
const TRIG = () => ({ lt: L('左 LT', 'Left LT'), rt: L('右 RT', 'Right RT') });
const CHAN = () => ({ left: L('左摇杆', 'Left stick'), right: L('右摇杆', 'Right stick'), lt: L('左扳机 LT', 'Left trigger'), rt: L('右扳机 RT', 'Right trigger') });
const DN = ['right', 'up_right', 'up', 'up_left', 'left', 'down_left', 'down', 'down_right'];   // 每 45° 一个，从右起逆时针
const ARROW = { right: '→', up_right: '↗', up: '↑', up_left: '↖', left: '←', down_left: '↙', down: '↓', down_right: '↘' };
/** 摇杆积木推到哪：写 dir（加力度 r）或 x、y */
const xyOf = s => { if ('dir' in s) { const u = pad.DIR_XY[lc(s.dir)] || [0, 0], r = typeof s.r === 'number' ? s.r : 1; return [u[0] * r, u[1] * r]; } return [+s.x || 0, +s.y || 0]; };
const msOf = (v, fps) => { try { return pad.beatsMs(pad.durBeats(v, fps)); } catch { return null; } };
const tidy = o => Object.fromEntries(Object.entries(o).filter(([, v]) => v !== undefined));
const f2 = v => (Math.round((v || 0) * 100) / 100).toFixed(2);
/** 摇杆小圆盘（积木上的缩略图，也用在弹层的方向键上） */
const Dial = ({ x, y, sz = 15 }) => html`<svg viewBox="-12 -12 24 24" width=${sz} height=${sz} style="flex:none"><circle r="11" fill="none" stroke="currentColor" opacity=".45" />
  <circle cx=${(x || 0) * 11} cy=${-(y || 0) * 11} r="3.6" fill="currentColor" /></svg>`;
const word = k => L(...(WORD[k] || ['?', '?']));
const BTN = () => ({ left: L('左键', 'Left'), right: L('右键', 'Right'), middle: L('中键', 'Middle'), back: L('后退键', 'Back'), forward: L('前进键', 'Forward') });
const MEDIA = () => ({ volume_up: L('音量加', 'Volume up'), volume_down: L('音量减', 'Volume down'), mute: L('静音', 'Mute'), play_pause: L('播放 / 暂停', 'Play / Pause'),
  next: L('下一首', 'Next track'), prev: L('上一首', 'Previous track'), stop: L('停止播放', 'Stop'), brightness_up: L('亮度加', 'Brightness up'), brightness_down: L('亮度减', 'Brightness down') });
// 组合里的修饰键写 Ctrl / Shift / Win（右边的带 R）；单按的左右修饰键写 LShift / RShift（capOf）
const MODL = { ctrl: 'Ctrl', shift: 'Shift', alt: 'Alt', gui: 'Win', rctrl: 'RCtrl', rshift: 'RShift', ralt: 'RAlt', rgui: 'RWin' };
// 键盘布局（标准 87 键）：名字[:宽度]，_宽度 是空隙
const KBD = ['ESC _1 F1 F2 F3 F4 _.5 F5 F6 F7 F8 _.5 F9 F10 F11 F12 _.5 PRINTSCREEN SCROLLLOCK PAUSE',
  'GRAVE 1 2 3 4 5 6 7 8 9 0 MINUS EQUAL BACKSPACE:2 _.5 INSERT HOME PGUP',
  'TAB:1.5 Q W E R T Y U I O P LBRACKET RBRACKET BACKSLASH:1.5 _.5 DELETE END PGDN',
  'CAPSLOCK:1.75 A S D F G H J K L SEMICOLON QUOTE ENTER:2.25',
  'LSHIFT:2.25 Z X C V B N M COMMA PERIOD SLASH RSHIFT:2.75 _1.5 UP',
  'LCTRL:1.25 LGUI:1.25 LALT:1.25 SPACE:6.25 RALT:1.25 RGUI:1.25 MENU:1.25 RCTRL:1.25 _.5 LEFT DOWN RIGHT'].map(r => r.split(' '));
const KL = { ESC: 'Esc', PRINTSCREEN: 'PrtSc', SCROLLLOCK: 'ScrLk', PAUSE: 'Pause', GRAVE: '`', MINUS: '-', EQUAL: '=', BACKSPACE: '⌫', INSERT: 'Ins', HOME: 'Home',
  PGUP: 'PgUp', TAB: 'Tab', LBRACKET: '[', RBRACKET: ']', BACKSLASH: '\\', DELETE: 'Del', END: 'End', PGDN: 'PgDn', CAPSLOCK: 'Caps', SEMICOLON: ';', QUOTE: "'",
  ENTER: 'Enter', LSHIFT: 'Shift', RSHIFT: 'Shift', COMMA: ',', PERIOD: '.', SLASH: '/', UP: '↑', LCTRL: 'Ctrl', LGUI: 'Win', LALT: 'Alt', SPACE: 'Space', RALT: 'Alt',
  RGUI: 'Win', MENU: 'Menu', RCTRL: 'Ctrl', LEFT: '←', DOWN: '↓', RIGHT: '→' };
const capOf = k => typeof k === 'string' && k.toLowerCase() === 'all' ? L('全部', 'All')
  : ({ BACKSPACE: 'Backspace', LSHIFT: 'LShift', RSHIFT: 'RShift', LCTRL: 'LCtrl', RCTRL: 'RCtrl', LALT: 'LAlt', RALT: 'RAlt', LGUI: 'LWin', RGUI: 'RWin' })[k] || KL[k] || k;

// 浏览器 KeyboardEvent.code → 87 键名（录键、整段录制用）
const CODE = { Enter: 'ENTER', Escape: 'ESC', Backspace: 'BACKSPACE', Tab: 'TAB', Space: 'SPACE', Minus: 'MINUS', Equal: 'EQUAL', BracketLeft: 'LBRACKET',
  BracketRight: 'RBRACKET', Backslash: 'BACKSLASH', Semicolon: 'SEMICOLON', Quote: 'QUOTE', Backquote: 'GRAVE', Comma: 'COMMA', Period: 'PERIOD', Slash: 'SLASH',
  CapsLock: 'CAPSLOCK', PrintScreen: 'PRINTSCREEN', ScrollLock: 'SCROLLLOCK', Pause: 'PAUSE', Insert: 'INSERT', Home: 'HOME', PageUp: 'PGUP', Delete: 'DELETE',
  End: 'END', PageDown: 'PGDN', ArrowRight: 'RIGHT', ArrowLeft: 'LEFT', ArrowDown: 'DOWN', ArrowUp: 'UP', ContextMenu: 'MENU' };
const MODCODE = { ControlLeft: ['ctrl', 'LCTRL'], ControlRight: ['rctrl', 'RCTRL'], ShiftLeft: ['shift', 'LSHIFT'], ShiftRight: ['rshift', 'RSHIFT'],
  AltLeft: ['alt', 'LALT'], AltRight: ['ralt', 'RALT'], MetaLeft: ['gui', 'LGUI'], MetaRight: ['rgui', 'RGUI'] };
function keyOfCode(code) {
  if (CODE[code]) return CODE[code];
  const m = code.match(/^Key([A-Z])$/) || code.match(/^Digit(\d)$/) || code.match(/^(F(?:[1-9]|1[0-2]))$/);
  return m ? m[1] : null;
}
const evMods = e => [e.ctrlKey && 'ctrl', e.shiftKey && 'shift', e.altKey && 'alt', e.metaKey && 'gui'].filter(Boolean);

// ---- 编辑模型：节点 {id, s（步骤，不含 steps）, kids, fold}。kids：重复里的积木；「同时」的各条轨——轨也是节点（s = {lane: 1}，kids 是它的积木），
// 这样查找、拖放、撤销都照 kids 走。「同时」的 s.together 留 true 作记号，写回 JSON 时换成各条轨 ----
let seq = 0;
const nid = () => 'b' + (++seq);
const clone = o => structuredClone(o);
function nodeOf(step) {
  const { steps, ...s } = step && typeof step === 'object' ? step : { text: String(step) };
  const n = { id: nid(), s };
  if ('repeat' in s) n.kids = (Array.isArray(steps) ? steps : []).map(nodeOf);
  else if (Array.isArray(s.together) && s.together.every(Array.isArray)) {
    n.kids = s.together.map(l => ({ id: nid(), s: { lane: 1 }, kids: l.map(nodeOf) }));
    s.together = true;
  }
  return n;
}
const META = ['name', 'kind', 'mode', 'author', 'rev', 'note'];
function stateOf(doc) {
  const meta = {};
  for (const k of META) if (k in doc) meta[k] = doc[k];
  for (const k of Object.keys(doc)) if (!META.includes(k) && k !== 'steps') meta[k] = doc[k];
  return { meta, nodes: (Array.isArray(doc.steps) ? doc.steps : []).map(nodeOf) };
}
const stepsOf = ns => ns.map(n => !n.kids ? n.s : 'repeat' in n.s ? (({ repeat, ...rest }) => ({ repeat, ...rest, steps: stepsOf(n.kids) }))(n.s)
  : { ...n.s, together: n.kids.map(l => stepsOf(l.kids)) });
const docOf = cur => ({ ...cur.meta, steps: stepsOf(cur.nodes) });
function find(nodes, id, parent = null) {
  for (let i = 0; i < nodes.length; i++) {
    if (nodes[i].id === id) return { list: nodes, i, node: nodes[i], parent };
    if (nodes[i].kids) { const r = find(nodes[i].kids, id, nodes[i]); if (r) return r; }
  }
  return null;
}
const listOf = (cur, list) => list === 'root' ? cur.nodes : find(cur.nodes, list)?.node.kids;
const reid = n => ({ ...n, id: nid(), kids: n.kids && n.kids.map(reid) });
const ids = n => [...(n.s.lane ? [] : [n.id]), ...(n.kids || []).flatMap(ids)];   // 积木的 id（轨不算一块）

/** 校验路径 → 节点与步骤内的余下路径 */
function locate(nodes, path) {
  if (path[0] !== 'steps') return { node: null, rest: path };
  let list = nodes, node = null, i = 1;
  while (typeof path[i] === 'number' && list && list[path[i]]) {
    node = list[path[i++]];
    const lane = path[i] === 'together' && node.s.together === true && node.kids[path[i + 1]];
    if (path[i] === 'steps' && typeof path[i + 1] === 'number' && node.kids && !lane) { list = node.kids; i++; }
    else if (lane && typeof path[i + 2] === 'number') { list = lane.kids; i += 2; }
    else break;
  }
  return { node, rest: path.slice(node ? i : 1) };
}

// ---- JSON：每个步骤一行，重复展开；行带节点 id，给高亮与点选 ----
const fmt = v => Array.isArray(v) ? '[' + v.map(fmt).join(', ') + ']'
  : v && typeof v === 'object' ? '{' + Object.entries(v).map(([k, x]) => JSON.stringify(k) + ': ' + fmt(x)).join(', ') + '}' : JSON.stringify(v);
function lines(cur) {
  const out = [{ t: '{' }];
  for (const [k, v] of Object.entries(cur.meta)) out.push({ t: `  ${JSON.stringify(k)}: ${fmt(v)},` });
  out.push({ t: '  "steps": [' });
  const walk = (ns, ind) => ns.forEach((n, i) => {
    const c = i < ns.length - 1 ? ',' : '';
    if (!n.kids) return out.push({ t: ind + fmt(n.s) + c, id: n.id });
    if (n.s.together) {   // 同时：一条轨一段
      const { together, ...more } = n.s, tail = Object.keys(more).length ? ', ' + fmt(more).slice(1) : '}';
      out.push({ t: ind + '{"together": [', id: n.id });
      n.kids.forEach((l, j) => {
        const lc2 = j < n.kids.length - 1 ? ',' : '';
        if (!l.kids.length) return out.push({ t: ind + '  []' + lc2, id: n.id });
        out.push({ t: ind + '  [', id: n.id });
        walk(l.kids, ind + '    ');
        out.push({ t: ind + '  ]' + lc2, id: n.id });
      });
      return out.push({ t: ind + ']' + tail + c, id: n.id });
    }
    const { repeat, ...rest } = n.s, head = fmt({ repeat, ...rest }).slice(0, -1) + ', "steps": [';
    if (!n.kids.length) return out.push({ t: ind + head + ']}' + c, id: n.id });
    out.push({ t: ind + head, id: n.id });
    walk(n.kids, ind + '  ');
    out.push({ t: ind + ']}' + c, id: n.id });
  });
  walk(cur.nodes, '    ');
  out.push({ t: '  ]' }, { t: '}' });
  return out;
}

// 没保存的修改在本浏览器留一份（离开页面、刷新、断网时的保险），下次打开同一个宏且设备上的 rev 没变时问要不要恢复
const DRAFT_LS = 'stick.edit.draft';
const ls = (k, v) => { try { if (v === undefined) return localStorage.getItem(k); if (v === null) localStorage.removeItem(k); else localStorage.setItem(k, v); } catch { return null; } };
const norm = d => JSON.stringify(docOf(stateOf(d)));   // 统一字段顺序后的文本，判断改没改

// ---- 字段 ----
const Tag = ({ c, n, x }) => c.names ? html`<i class=${'bk-tag' + (x ? ' x' : '')} title=${x ? L('宏扩展字段', 'Macro extension field') : L('与 HID 接口同名的字段', 'Same field as the HID API')}>${n}</i>` : null;
const W = ({ t }) => html`<span class="bk-w">${t}</span>`;
const U = ({ t }) => html`<span class="bk-u">${t}</span>`;

/** 数字：输入时实时写（错了先标红），失焦或回车时按范围收拢 */
function Num({ v, min, max, dec, on, ro }) {
  const [txt, setTxt] = useState(null);
  const nm = n => { n = dec ? Math.round(n * 10 ** dec) / 10 ** dec : Math.round(n); return Math.min(max, Math.max(min, n)); };
  const show = txt ?? String(v ?? '');
  if (ro) return html`<span class="bk-fld bk-num">${show}</span>`;
  return html`<input class="bk-fld bk-num" inputmode=${min < 0 ? 'text' : 'decimal'} value=${show} size=${Math.max(2, show.length)}
    onInput=${e => { setTxt(e.target.value); const n = Number(e.target.value); if (e.target.value.trim() !== '' && Number.isFinite(n)) on(n, true); }}
    onBlur=${() => { const n = Number(txt); setTxt(null); if (txt != null) on(txt.trim() !== '' && Number.isFinite(n) ? nm(n) : nm(v ?? min), true); else if (typeof v === 'number' && nm(v) !== v) on(nm(v)); }}
    onKeyDown=${e => { if (e.key === 'Enter') e.target.blur(); if (e.key === 'Escape') { setTxt(null); e.target.blur(); } }} />`;
}
const Sel = ({ v, opts, on, ro }) => html`<select class="bk-fld" disabled=${ro} value=${v} onChange=${e => on(e.target.value)}>
  ${!(v in opts) && html`<option value=${v}>${String(v)}</option>`}${Object.entries(opts).map(([k, t]) => html`<option value=${k}>${t}</option>`)}</select>`;

/** 时长：数字是毫秒，"Nf" 是帧（按宏的帧率换算）；until = 可以选「一直」（做到被停下） */
function Dur({ v, c, on, ro, until, max = 65534 }) {
  const u = v === 'until' ? 'u' : typeof v === 'string' ? 'f' : 'ms', n = u === 'f' ? parseFloat(v) || 0 : u === 'ms' ? v : 0;
  const frame = 1000 / c.fps;
  const to = nu => { if (nu === u) return; const ms = u === 'u' ? 1000 : u === 'f' ? n * frame : n;
    on(nu === 'u' ? 'until' : nu === 'f' ? Math.max(1, Math.round(ms / frame)) + 'f' : Math.round(ms)); };
  return html`${u !== 'u' && html`<${Num} v=${n} min=${0} max=${u === 'f' ? Math.floor(max / frame) : max} dec=${2} ro=${ro} on=${(x, co) => on(u === 'f' ? x + 'f' : x, co)} />`}
    <${Sel} v=${u} opts=${{ ms: L('毫秒', 'ms'), f: L('帧', 'frames'), ...(until || u === 'u' ? { u: L('一直', 'until stopped') } : {}) }} on=${to} ro=${ro} />`;
}

/** 把记录照引擎算一遍（core/pad.js，与设备同一套整数算法）：每个采样时刻电脑读到的 [buttons, lt, rt, lx, ly, rx, ry] */
/** t 微秒那一刻的状态。先读一次前一毫秒的：引擎会把「两份报告之间按下又松开」补成按下，只读一次的话早先按过的键都算按着 */
function stateAt(recs, us) {
  const sim = new pad.PadSim(recs);
  sim.state(Math.max(0, us - 1000));
  return sim.state(us);
}
function sample(recs, T, n) {
  const sim = new pad.PadSim(recs), out = [];
  for (let i = 0; i <= n; i++) out.push(sim.state(Math.round(i * T * 1000 / n)));
  return out;
}
/** 一块积木单独做出来的样子；写法还不对返回 null */
function traceOf(s, c) {
  try {
    const { label, async: _, ...a } = s;
    const r = pad.expand([a], { fps: c.fps });
    const T = r.until ? Math.min(8000, 4 * (msOf(a.period, c.fps) || 1000)) : Math.max(1, r.ms);
    return sample(r.recs, T, 160);
  } catch { return null; }
}
/** 小圆盘上的轨迹；扳机画成随时间的曲线（左到右是时间） */
function Trace({ tr, ch }) {
  if (!tr) return html`<div class="faint" style="width:150px">${L('写法还不对，画不出来', 'Not valid yet, nothing to draw')}</div>`;
  const trig = ch === 'lt' || ch === 'rt', i = { lt: 1, rt: 2, left: 3, right: 5 }[ch] ?? 3, last = tr.at(-1);
  const pts = tr.map((r, j) => trig ? `${-100 + 200 * j / (tr.length - 1)},${100 - r[i] / 255 * 200}` : `${r[i] / 327.67},${-r[i + 1] / 327.67}`).join(' ');
  return html`<svg class="bk-dial sm" viewBox="-120 -120 240 240">${trig ? html`<rect x="-100" y="-100" width="200" height="200" class="rim" />`
    : html`<circle r="100" class="rim" /><line x1="-100" x2="100" class="g" /><line y1="-100" y2="100" class="g" />`}
    <polyline points=${pts} class="tr" />${!trig && html`<circle cx=${last[i] / 327.67} cy=${-last[i + 1] / 327.67} r="7" class="knob" />`}</svg>`;
}

function Keys({ n, c, k, ro }) {
  const mods = n.s.mods || [], key = n.s[k];
  return html`<button class="bk-fld bk-keys" disabled=${ro} title=${L('选键', 'Choose key')} onClick=${e => c.pop('key', n.id, e.currentTarget)}>
    ${mods.length > 0 && html`<${Tag} c=${c} n="mods" />`}${mods.map(m => html`<span class="bk-k">${MODL[String(m).toLowerCase()] || m}</span>`)}${mods.length > 0 && '+'}
    <${Tag} c=${c} n=${k} /><span class="bk-k">${capOf(key) || '?'}</span></button>`;
}

function Sentence({ n, c, ro }) {
  const s = n.s, k = V.kindOf(s);
  const set = (p, co) => c.set(n.id, p, co);
  const ck = f => (v, co) => set({ [f]: v }, co && f + n.id);
  const T = (nm, x) => html`<${Tag} c=${c} n=${nm} x=${x} />`;
  const w = html`<${W} t=${word(k)} />`;
  // 手柄积木共用的字段：时长、缓动、力度、「不等做完」、摇杆取点
  const dur = (f, dflt, o = {}) => html`${T(f)}<${Dur} v=${s[f] ?? dflt} c=${c} ro=${ro} until=${o.until} on=${(v, co) => set({ [f]: v }, co && f + n.id)} />`;
  const ease = () => msOf(s.dur ?? 0, c.fps) ? html`${T('ease')}<${Sel} v=${s.ease || 'linear'} opts=${{ linear: L('匀速', 'linear'), smooth: L('缓起缓停', 'smooth') }} ro=${ro} on=${v => set({ ease: v === 'linear' ? undefined : v })} />` : null;
  const pct = f => html`<${Num} v=${Math.round((s[f] ?? 1) * 100)} min=${0} max=${100} ro=${ro} on=${(v, co) => set({ [f]: v === 100 ? undefined : v / 100 }, co && f + n.id)} /><${U} t="%" />`;
  const as = s.async === true && html`<button class="bk-chip on" disabled=${ro} title=${L('不等它做完，后面的积木同时开始。点一下取消', 'The blocks after it start at once. Click to turn off')} onClick=${() => set({ async: undefined })}>${L('不等做完', "Don't wait")}</button>`;
  // 积木箱里的手柄积木只写一句话（整句太长，积木箱放不下）；拖出来才是完整的
  if (ro && String(n.id).startsWith('tb-') && BRIEF[k] && (c.mk === 'gamepad' || k !== 'wait')) return html`${w}<${U} t=${L(...BRIEF[k])} />`;
  const stickBtn = () => { const [x, y] = xyOf(s); return html`<button class="bk-fld bk-pt" disabled=${ro} title=${L('在圆盘上取点', 'Pick on the stick dial')} onClick=${e => c.pop('stick', n.id, e.currentTarget)}>
    <${Dial} x=${x} y=${y} />${'dir' in s ? `${ARROW[lc(s.dir)] || s.dir} ${Math.round((typeof s.r === 'number' ? s.r : 1) * 100)}%` : `${f2(s.x)}, ${f2(s.y)}`}</button>`; };
  switch (k) {
    case 'tap': case 'down': case 'up': return html`${w}<${Keys} n=${n} c=${c} k=${k} ro=${ro} />`;
    case 'text': return html`${w}${T('text', s.text && s.text.length > 256)}${ro ? html`<span class="bk-fld">"${s.text}"</span>`
      : html`<textarea class="bk-fld bk-txt" rows="1" spellcheck="false" value=${s.text} onInput=${e => set({ text: e.target.value }, 'text' + n.id)} />`}`;
    case 'media': return html`${w}${T('media')}<${Sel} v=${typeof s.media === 'string' ? s.media.toLowerCase() : s.media} opts=${MEDIA()} on=${ck('media')} ro=${ro} />`;
    case 'moveto': return html`${w}${T('moveto', 1)}<button class="bk-fld bk-pt" disabled=${ro} title=${L('在小屏幕上取点', 'Pick on the mini screen')}
      onClick=${e => c.pop('moveto', n.id, e.currentTarget)}><${Icon} n="mouse" />${s.moveto?.[0]}%, ${s.moveto?.[1]}%</button>`;
    case 'move': return html`${w}${T('move')}<${U} t="X" /><${Num} v=${s.move?.[0]} min=${-2000} max=${2000} ro=${ro} on=${(v, co) => set({ move: [v, s.move[1]] }, co && 'mv' + n.id)} />
      <${U} t="Y" /><${Num} v=${s.move?.[1]} min=${-2000} max=${2000} ro=${ro} on=${(v, co) => set({ move: [s.move[0], v] }, co && 'mv' + n.id)} />`;
    case 'click': return html`${w}${T('click')}<${Sel} v=${s.click} opts=${BTN()} on=${ck('click')} ro=${ro} />${T('n', 1)}<${U} t="×" />
      <${Num} v=${s.n || 1} min=${1} max=${10} ro=${ro} on=${(v, co) => set({ n: v === 1 ? undefined : v }, co && 'n' + n.id)} />`;
    case 'press': case 'release': return html`${w}${T(k)}<${Sel} v=${s[k]} opts=${BTN()} on=${ck(k)} ro=${ro} />`;
    case 'wheel': case 'hwheel': {   // 方向 + 格数
      const v = s[k], dir = k === 'wheel' ? { up: L('向上', 'Up'), down: L('向下', 'Down') } : { right: L('向右', 'Right'), left: L('向左', 'Left') };
      const pos = Object.keys(dir)[0], neg = Object.keys(dir)[1];
      return html`${w}${T(k)}<${Sel} v=${v < 0 ? neg : pos} opts=${dir} ro=${ro} on=${d => set({ [k]: (d === neg ? -1 : 1) * Math.abs(v || 1) })} />
        <${Num} v=${Math.abs(v)} min=${1} max=${127} ro=${ro} on=${(m, co) => set({ [k]: (v < 0 ? -1 : 1) * m }, co && k + n.id)} /><${U} t=${L('格', 'notches')} />`;
    }
    case 'waitr': return html`${w}${T('wait', 1)}<${Num} v=${s.wait[0]} min=${0} max=${V.WAIT_MAX} ro=${ro} on=${(v, co) => set({ wait: [v, s.wait[1]] }, co && 'w' + n.id)} />
      <${U} t=${L('到', 'to')} /><${Num} v=${s.wait[1]} min=${0} max=${V.WAIT_MAX} ro=${ro} on=${(v, co) => set({ wait: [s.wait[0], v] }, co && 'w' + n.id)} /><${U} t=${L('毫秒', 'ms')} />`;
    case 'wait': if (c.mk === 'gamepad') return html`${w}${T('wait')}<${Dur} v=${s.wait} c=${c} ro=${ro} until=${1} max=${V.WAIT_MAX} on=${(v, co) => set({ wait: v }, co && 'wait' + n.id)} />`;
      return html`${w}${T('wait', s.wait > 5000)}<${Num} v=${s.wait} min=${0} max=${V.WAIT_MAX} ro=${ro} on=${ck('wait')} /><${U} t=${L('毫秒', 'ms')} />`;
    case 'btn': return html`${w}${T('btn')}<${Sel} v=${lc(s.btn)} opts=${PADL()} on=${ck('btn')} ro=${ro} /><${U} t=${L('按住', 'for')} />${dur('dur', pad.DEFAULT_TAP)}${as}`;
    case 'btn_down': case 'btn_up': return html`${w}${T(k)}<${Sel} v=${lc(s[k])} opts=${PADL()} on=${ck(k)} ro=${ro} />`;
    case 'mash': return html`${w}${T('mash')}<${Sel} v=${lc(s.mash)} opts=${PADL()} on=${ck('mash')} ro=${ro} /><${U} t=${L('每秒', 'at')} />${T('hz')}
      <${Num} v=${s.hz ?? pad.MASH_HZ} min=${1} max=${c.fps / 2} dec=${1} ro=${ro} on=${ck('hz')} /><${U} t=${L('下，连按', 'presses a second for')} />${dur('dur', 1000, { until: 1 })}${as}`;
    case 'trigger': return html`${w}${T('trigger')}<${Sel} v=${lc(s.trigger)} opts=${TRIG()} on=${ck('trigger')} ro=${ro} />
      <${U} t=${L('压到', 'to')} />${!ro && html`<input type="range" class="bk-rng" min="0" max="100" value=${Math.round((s.value ?? 0) * 100)} onInput=${e => set({ value: +e.target.value / 100 }, 'tv' + n.id)} />`}
      ${T('value')}<${Num} v=${Math.round((s.value ?? 0) * 100)} min=${0} max=${100} ro=${ro} on=${(v, co) => set({ value: v / 100 }, co && 'tv' + n.id)} /><${U} t="%" />
      <${U} t=${L('用', 'over')} />${dur('dur', 0)}${ease()}${as}`;
    case 'stick': return html`${w}${T('stick')}<${Sel} v=${lc(s.stick)} opts=${SIDE()} on=${ck('stick')} ro=${ro} /><${U} t=${L('推到', 'to')} />${stickBtn()}
      <${U} t=${L('用', 'over')} />${dur('dur', 0)}${ease()}${as}`;
    case 'flick': return html`${w}${T('flick')}<${Sel} v=${lc(s.flick)} opts=${SIDE()} on=${ck('flick')} ro=${ro} /><${U} t=${L('摇杆往', 'stick to')} />${stickBtn()}
      <${U} t=${L('，过', 'and back after')} />${dur('dur', pad.DEFAULT_FLICK)}<${U} t=${L('回中', '')} />${as}`;
    case 'motion': return html`${w}${T('motion')}<${Sel} v=${lc(s.motion)} opts=${SIDE()} on=${ck('motion')} ro=${ro} />${T('seq')}
      <button class="bk-fld bk-pt" disabled=${ro} title=${L('选方向', 'Choose directions')} onClick=${e => c.pop('motion', n.id, e.currentTarget)}>${[...String(s.seq || '')].map(d => ARROW[pad.NUMPAD[d]] || '·').join(' ') || '?'}</button>
      <${U} t=${L('每步', 'each')} />${dur('step', pad.DEFAULT_STEP)}<${U} t=${L('收招', 'then')} />${T('hit')}
      <${Sel} v=${lc(s.hit) ?? ''} opts=${{ '': L('不按键', 'no button'), ...PADL() }} on=${v => set({ hit: v || undefined })} ro=${ro} />${as}`;
    case 'circle': { const un = s.dur === 'until', cw = s.cw !== false;
      return html`${w}${T('circle')}<${Sel} v=${lc(s.circle)} opts=${SIDE()} on=${ck('circle')} ro=${ro} /><${U} t=${L('摇杆从', 'stick from')} />${T('from')}
      <${Sel} v=${lc(s.from) ?? 'right'} opts=${ARROW} on=${ck('from')} ro=${ro} />${T('cw')}<${Sel} v=${cw ? 'cw' : 'ccw'} opts=${{ cw: L('顺时针', 'clockwise'), ccw: L('逆时针', 'counter-clockwise') }} ro=${ro} on=${v => set({ cw: v === 'cw' ? undefined : false })} />
      ${un ? html`<${U} t=${L('一圈', 'one turn in')} />${dur('period', 1000)}` : html`${T('turns')}<${Num} v=${s.turns ?? 1} min=${0.125} max=${20} dec=${3} ro=${ro} on=${ck('turns')} /><${U} t=${L('圈', 'turns')} />`}
      <${U} t=${L('用', 'over')} />${T('dur')}<${Dur} v=${s.dur ?? 1000} c=${c} ro=${ro} until=${1} on=${(v, co) => {
        const now = v === 'until';   // 「一直」时改写一圈多久，有时长时写圈数
        set(now && !un ? { dur: v, period: Math.max(2, Math.round((msOf(s.dur ?? 1000, c.fps) || 1000) / (s.turns || 1))), turns: undefined } : !now && un ? { dur: v, turns: 1, period: undefined } : { dur: v }, co && 'dur' + n.id); }} />
      <${U} t=${L('力度', 'strength')} />${T('r')}${pct('r')}${as}`; }
    case 'wave': { const ch = lc(s.wave), st = ch === 'left' || ch === 'right';
      return html`${w}${T('wave')}<${Sel} v=${ch} opts=${CHAN()} ro=${ro} on=${v => { const ns = v === 'left' || v === 'right';   // 摇杆写 x、y 两个分量，扳机直接写
        set(ns === st ? { wave: v } : ns ? { wave: v, x: {}, c: undefined, a: undefined, f: undefined, phase: undefined } : { wave: v, x: undefined, y: undefined }); }} />
      <button class="bk-fld bk-pt" disabled=${ro} title=${L('调波形', 'Shape the wave')} onClick=${e => c.pop('wave', n.id, e.currentTarget)}>${st ? ['x', 'y'].filter(a => a in s).map(a => `${a}×${s[a]?.f ?? 1}`).join(' ') || '?' : `×${s.f ?? 1}`}</button>
      <${U} t=${L('一个来回', 'one cycle in')} />${dur('period', 800)}<${U} t=${L('持续', 'for')} />${dur('dur', 1600, { until: 1 })}${as}`; }
    case 'path': { const ch = lc(s.path), st = ch === 'left' || ch === 'right', np = Array.isArray(s.pts) ? s.pts.length : 0;
      return html`${w}${T('path')}<${Sel} v=${ch} opts=${CHAN()} ro=${ro} on=${v => { const ns = v === 'left' || v === 'right';
        set(ns === st ? { path: v } : { path: v, pts: ns ? [[0, 0, 0], [300, 1, 0]] : [[0, 0], [300, 1]] }); }} />${T('pts')}
      <button class="bk-fld bk-pt" disabled=${ro} title=${L('画轨迹', 'Draw the path')} onClick=${e => c.pop('path', n.id, e.currentTarget)}>${L(`${np} 个点 · ${np ? +s.pts[np - 1]?.[0] || 0 : 0} 毫秒`, `${np} points · ${np ? +s.pts[np - 1]?.[0] || 0 : 0} ms`)}</button>${as}`; }
    case 'together': return n.kids ? html`${w}${T('together')}<${U} t=${n.fold ? L(`（已折叠 ${ids(n).length - 1} 块）`, `(${ids(n).length - 1} blocks folded)`) : L(`${n.kids.length} 条轨一起开始，都做完才往下`, `${n.kids.length} lanes start together; continues when all are done`)} />
      ${!ro && !n.fold && n.kids.length < 4 && html`<button class="bk-chip" title=${L('加一条轨（最多 4 条）', 'Add a lane (4 at most)')} onClick=${() => c.lane(n.id)}>＋${L('轨', 'lane')}</button>`}` : html`${w}${T('together')}<${U} t=${L('写法不对', 'malformed')} />`;
    case 'neutral': return html`${w}${T('neutral', 1)}<${U} t=${L('松开全部手柄键、扳机归零、摇杆回中', 'release all buttons, zero triggers, center sticks')} />`;
    case 'repeat': return html`${w}${T('repeat', 1)}<${Num} v=${s.repeat} min=${1} max=${1000} ro=${ro} on=${ck('repeat')} /><${U} t=${L('次', 'times')} />
      ${n.fold && html`<${U} t=${L(`（已折叠 ${ids(n).length - 1} 块）`, `(${ids(n).length - 1} blocks folded)`)} />`}${!n.fold && T('steps', 1)}`;
  }
  return html`<${W} t=${L('不认识的步骤', 'Unknown step')} />${T(Object.keys(s).join(' '))}`;
}

function Caption({ n, c }) {
  const ref = useRef(), born = useRef(0);
  // 「添加名称」后立即聚焦（布局阶段，免得头几个键落空）；刚建出来的一小会儿失焦不删空名称
  useLayoutEffect(() => { if (c.focus === n.id && ref.current) { born.current = Date.now(); ref.current.focus(); c.focused(); } }, [c.focus]);
  return html`<label class="bk-cap"><${Icon} n="edit" /><${Tag} c=${c} n="label" x=${1} /><input ref=${ref} class="bk-fld" value=${n.s.label} placeholder=${L('名称', 'Label')} maxlength="24"
    onInput=${e => c.set(n.id, { label: e.target.value }, 'lbl' + n.id)} onBlur=${e => { if (!e.target.value && Date.now() - born.current > 400) c.set(n.id, { label: undefined }); }} /></label>`;
}

/** 一条错误：位置里的字段名 + 说明；猜得出的给「改成」 */
function Err({ e, n, c }) {
  const rest = e.rest || [];
  const field = e.kind === 'extra' ? e.key : rest.filter(x => typeof x === 'string').join('.');
  const text = e.kind === 'rule' ? L(e.zh, e.en)
    : e.kind === 'pattern' && rest[0] === 'text' ? L('只能打英文、数字、符号与换行、制表（键盘设备打不了中文）', 'Only ASCII letters, digits, symbols, newline and tab can be typed')
    : e.kind === 'minItems' && rest[0] === 'steps' ? L('重复里面要有积木', 'Put at least one block inside the repeat')
    : msg(e);
  let fix = null;
  if (e.near != null && (e.kind === 'enum' || e.kind === 'extra' || e.kind === 'form')) {
    fix = e.kind === 'enum' ? [JSON.stringify(e.near), () => c.setPath(n.id, rest, e.near)]
      : [e.near, () => c.rename(n.id, e.kind === 'extra' ? e.key : e.unknown[0], e.near)];
  } else if (e.fix && ['form', 'extra', 'required', 'multi', 'type'].includes(e.kind)) fix = [fmt(e.fix.value), () => c.replace(n.id, e.fix.value)];
  return html`<div class="bk-msg" onPointerDown=${ev => ev.stopPropagation()}><span>${field && html`<code>${field}</code> `}${text}</span>
    ${fix && html`<button class="bk-fix" onClick=${fix[1]}>${L('改成 ', 'Use ')}${fix[0]}</button>`}</div>`;
}

function Block({ n, c, depth, ro }) {
  const k = V.kindOf(n.s), errs = !ro && c.errs.get(n.id);
  const cont = k === 'repeat' || (k === 'together' && !!n.kids && !String(n.id).startsWith('tb-'));
  const cls = `bk-b bk-${CATOF[k] || 'kb'}${cont ? ' bk-c' : ''}${n.fold ? ' fold' : ''}${!ro && c.sel === n.id ? ' sel' : ''}${errs ? ' bad' : ''}${!ro && c.now.has(n.id) ? ' now' : ''}`;
  const h = ro ? {} : { onPointerDown: e => c.down(e, n.id), onContextMenu: e => c.menu(e, n.id) };
  const row = html`<div class="bk-row" ...${h}>${!ro && html`<span class="bk-grip" title=${L('拖动', 'Drag')} />`}
    ${'label' in n.s && html`<${Caption} n=${n} c=${c} />`}<${Sentence} n=${n} c=${c} ro=${ro} /></div>`;
  // 错误写在积木下面（不撑宽积木）
  const msgs = errs && html`<div class="bk-errs">${errs.map(e => html`<${Err} e=${e} n=${n} c=${c} />`)}</div>`;
  if (!cont || n.fold) return html`<div class=${cls} data-id=${ro ? undefined : n.id}>${row}${msgs}</div>`;
  if (k === 'together') return html`<div class=${cls} data-id=${ro ? undefined : n.id}>${row}
    <div class="bk-mouth bk-lanes">${n.kids.map((l, j) => html`<div class="bk-lane" key=${l.id}><div class="bk-lh"><span>${L(`轨 ${j + 1}`, `Lane ${j + 1}`)}</span>
      ${!ro && n.kids.length > 2 && html`<button title=${L('删掉这条轨（连同里面的积木）', 'Remove this lane and its blocks')} onClick=${() => c.unlane(l.id)}>✕</button>`}</div>
      <${Stack} nodes=${l.kids} list=${l.id} c=${c} depth=${depth + 1} ro=${ro} /></div>`)}</div><div class="bk-foot" ...${h} />${msgs}</div>`;
  return html`<div class=${cls} data-id=${ro ? undefined : n.id}>${row}
    <div class="bk-mouth"><${Stack} nodes=${n.kids || []} list=${n.id} c=${c} depth=${depth + 1} ro=${ro} /></div><div class="bk-foot" ...${h} />${msgs}</div>`;
}

function Stack({ nodes, list, c, depth, ro }) {
  const t = !ro && c.dv && c.dv.target, mk = t && t.list === list ? t.index : -1;
  const marker = html`<div class="bk-b bk-mk" key="mk"><div class="bk-row" style=${`height:${c.dv?.mh}px;width:${c.dv?.mw}px`} /></div>`;
  const out = [];
  nodes.forEach((n, i) => { if (i === mk) out.push(marker); out.push(html`<${Block} key=${n.id} n=${n} c=${c} depth=${depth} ro=${ro} />`); });
  if (mk >= nodes.length) out.push(marker);
  return html`<div class="bk-stack" data-list=${ro ? undefined : list}>${out}
    ${!ro && !nodes.length && mk < 0 && html`<div class="bk-hint">${list === 'root' ? L('从积木箱拖积木到这里', 'Drag blocks here from the toolbox') : L('拖积木到这里', 'Drop blocks here')}</div>`}</div>`;
}

// ---- 弹出编辑器 ----
function Pop({ r, onClose, children }) {
  const ref = useRef();
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el || innerWidth <= 720) return;
    const w = el.offsetWidth, hgt = el.offsetHeight;
    el.style.left = Math.max(8, Math.min(r.left, innerWidth - w - 8)) + 'px';
    el.style.top = (r.bottom + 6 + hgt > innerHeight - 8 && r.top - 6 - hgt > 8 ? r.top - 6 - hgt : Math.min(r.bottom + 6, innerHeight - hgt - 8)) + 'px';
  });
  useEffect(() => {
    const f = e => { if (ref.current && !ref.current.contains(e.target) && !e.target.closest('.bk-fld')) onClose(); };
    document.addEventListener('pointerdown', f);
    return () => document.removeEventListener('pointerdown', f);
  }, []);
  return html`<div class="bk-pop" ref=${ref} style=${`left:${r.left}px;top:${r.bottom + 6}px`}>${children}</div>`;
}

function KeyPop({ n, c, onClose }) {
  const k = V.kindOf(n.s), key = n.s[k], mods = n.s.mods || [];
  const [rec, setRec] = useState(false);
  const set = p => c.set(n.id, p);
  useEffect(() => {
    if (!rec) return;
    const held = new Set();
    let alone = null;
    const kd = e => {
      e.preventDefault(); e.stopImmediatePropagation();
      if (MODCODE[e.code]) { held.add(e.code); alone = e.code; return; }
      alone = null;
      const name = keyOfCode(e.code);
      if (!name) return toast(L(`${e.code} 不在标准 87 键里`, `${e.code} is not in the 87-key set`), 'err');
      const ms = held.size ? [...held].map(x => MODCODE[x][0]) : evMods(e);
      set(k === 'up' ? { up: name } : { [k]: name, mods: ms.length ? ms : undefined });
      setRec(false);
    };
    const ku = e => {
      e.preventDefault(); e.stopImmediatePropagation();
      if (MODCODE[e.code] && alone === e.code) { set(k === 'up' ? { up: MODCODE[e.code][1] } : { [k]: MODCODE[e.code][1], mods: undefined }); setRec(false); }
      held.delete(e.code);
    };
    addEventListener('keydown', kd, true); addEventListener('keyup', ku, true);
    return () => { removeEventListener('keydown', kd, true); removeEventListener('keyup', ku, true); };
  }, [rec]);
  const tog = m => { const has = mods.includes(m), nx = has ? mods.filter(x => x !== m) : [...mods, m]; set({ mods: nx.length ? nx : undefined }); };
  return html`<${Pop} r=${c.popR} onClose=${onClose}>
    <div class="t"><span class="grow">${word(k)} · ${L('选键', 'Choose key')}</span>
      <button class=${'btn sm ' + (rec ? 'danger' : 'ghost')} onClick=${() => setRec(!rec)}><${Icon} n="rec" />${rec ? L('按下要录的键…', 'Press a key…') : L('录键', 'Record key')}</button>
      ${k === 'up' && html`<button class=${'btn sm ghost' + (String(key).toLowerCase() === 'all' ? ' bk-on' : '')} onClick=${() => set({ up: 'all' })}>${L('全部松开', 'Release all')}</button>`}
      <button class="btn sm ghost icon-only" title=${L('关闭', 'Close')} onClick=${onClose}>✕</button></div>
    ${k !== 'up' && html`<div class="bk-mods">${V.MODS.map(m => html`<button class=${mods.includes(m) ? 'on' : ''} onClick=${() => tog(m)}>${MODL[m]}</button>`)}</div>`}
    <div class="bk-kbd">${KBD.map((r, i) => html`<div class=${'r r' + i}>${r.map(x => {
      if (x[0] === '_') return html`<i style=${`width:calc(var(--u) * ${x.slice(1)})`} />`;
      const [name, wd = 1] = x.split(':');
      return html`<button class=${'k' + (name === String(key).toUpperCase() ? ' on' : '') + (KL[name] && name.length > 3 ? ' md' : '')} title=${name}
        style=${`width:calc(var(--u) * ${wd} - 3px)`} onClick=${() => set({ [k]: name })}>${KL[name] || name}</button>`;
    })}</div>`)}</div>
    <div class="faint" style="font-size:12px">${L('字段', 'Fields')}: <code>${fmt(Object.fromEntries(Object.entries(n.s).filter(([f]) => f === k || f === 'mods')))}</code></div><//>`;
}

function PointPop({ n, c, onClose }) {
  const v = n.s.moveto || [50, 50];
  const pick = e => {
    const r = e.currentTarget.getBoundingClientRect(), q = x => Math.round(Math.min(100, Math.max(0, x)) * 10) / 10;
    c.set(n.id, { moveto: [q((e.clientX - r.left) / r.width * 100), q((e.clientY - r.top) / r.height * 100)] }, 'pt' + n.id);
  };
  return html`<${Pop} r=${c.popR} onClose=${onClose}>
    <div class="t"><span class="grow">${L('移到 · 主屏位置（百分比）', 'Move to · position on the primary display (%)')}</span><button class="btn sm ghost icon-only" onClick=${onClose}>✕</button></div>
    <div class="bk-pad" onPointerDown=${e => { e.currentTarget.setPointerCapture(e.pointerId); pick(e); }} onPointerMove=${e => e.buttons && pick(e)}><i style=${`left:${v[0]}%;top:${v[1]}%`} /></div>
    <div class="row" style="gap:6px;font-size:13px">X <${Num} v=${v[0]} min=${0} max=${100} dec=${1} on=${(x, co) => c.set(n.id, { moveto: [x, v[1]] }, co && 'pt' + n.id)} /> %
      <span style="width:8px" />Y <${Num} v=${v[1]} min=${0} max=${100} dec=${1} on=${(y, co) => c.set(n.id, { moveto: [v[0], y] }, co && 'pt' + n.id)} /> %
      <span class="grow" /><button class="btn sm ghost" onClick=${() => c.set(n.id, { moveto: [50, 50] })}>${L('居中', 'Center')}</button></div><//>`;
}

/** 某块积木之前这个摇杆停在哪：按文档顺序往前找同侧的 stick，回中算 (0, 0)；重复不展开（只是起点提示） */
function stickFrom(nodes, id, side) {
  let p = [0, 0], hit = false;
  const walk = ns => { for (const n of ns) { if (hit) return; if (n.id === id) { hit = true; return; }
    const k = V.kindOf(n.s);
    if (k === 'neutral') p = [0, 0]; else if (k === 'stick' && n.s.stick === side) p = [n.s.x, n.s.y];
    if (n.kids) walk(n.kids); } };
  walk(nodes);
  return p;
}
// XInput 头文件给的常见死区（XINPUT_GAMEPAD_LEFT/RIGHT_THUMB_DEADZONE）：圈里的值游戏多半当作没推
const DEAD = { left: 7849 / 32767, right: 8689 / 32767 };
const DIRS = [[-1, 1], [0, 1], [1, 1], [-1, 0], [0, 0], [1, 0], [-1, -1], [0, -1], [1, -1]];

/** 摇杆取点：拖圆盘上的点（上为 +y）；吸附 8 方向 / 0.25 格；默认限制在圆内（真摇杆推不到角上）；方向键微调 */
function StickPop({ n, c, onClose }) {
  const s = n.s, side = lc(s.stick ?? s.flick) === 'right' ? 'right' : 'left', [sx, sy] = xyOf(s);
  const [snap, setSnap] = useState('dir' in s ? 'dir' : 'free');
  const [circ, setCirc] = useState(true);
  const from = stickFrom(c.nodes, n.id, side);
  const q = v => Math.round(Math.max(-1, Math.min(1, v)) * 100) / 100;
  const XY = { dir: undefined, r: undefined }, DIR = { x: undefined, y: undefined };
  const put = (x, y, co = 'st' + n.id) => {
    let m = Math.hypot(x, y);
    if (snap === 'dir') {   // 8 方向：写成方向 + 力度
      if (m <= 0.15) return c.set(n.id, { x: 0, y: 0, ...XY }, co);
      const r = q(Math.min(1, m));
      return c.set(n.id, { dir: DN[((Math.round(Math.atan2(y, x) / (Math.PI / 4)) % 8) + 8) % 8], r: r === 1 ? undefined : r, ...DIR }, co);
    }
    if (snap === 'grid') { x = Math.round(x * 4) / 4; y = Math.round(y * 4) / 4; m = Math.hypot(x, y); }
    if (circ && m > 1) { x /= m; y /= m; }
    c.set(n.id, { x: q(x), y: q(y), ...XY }, co);
  };
  const pick = e => { const r = e.currentTarget.getBoundingClientRect(); put(((e.clientX - r.left) / r.width) * 2.4 - 1.2, 1.2 - ((e.clientY - r.top) / r.height) * 2.4); };
  const key = e => { const d = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, 1], ArrowDown: [0, -1] }[e.key]; if (!d) return;
    e.preventDefault(); const st = e.shiftKey ? 0.25 : 0.05; put(sx + d[0] * st, sy + d[1] * st); };
  const R = 100, X = v => v * R, Y = v => -v * R, dz = DEAD[side] * R;
  const mag = Math.hypot(sx, sy), deg = mag ? Math.round((Math.atan2(sy, sx) * 180 / Math.PI + 360) % 360) : 0;
  const raw = v => pad.stickRaw(Math.max(-1, Math.min(1, v)));
  const chip = (v, cur, set, t) => html`<button class=${'bk-chip' + (cur === v ? ' on' : '')} onClick=${() => set(v)}>${t}</button>`;
  return html`<${Pop} r=${c.popR} onClose=${onClose}>
    <div class="t"><span class="grow">${L(`${side === 'left' ? '左' : '右'}摇杆 · 推到哪（右为 +x，上为 +y）`, `${side === 'left' ? 'Left' : 'Right'} stick · where to push (right +x, up +y)`)}</span><button class="btn sm ghost icon-only" onClick=${onClose}>✕</button></div>
    <div class="bk-stk">
      <svg class="bk-dial" viewBox="-120 -120 240 240" tabindex="0" onKeyDown=${key}
        onPointerDown=${e => { e.currentTarget.setPointerCapture(e.pointerId); pick(e); }} onPointerMove=${e => e.buttons && pick(e)}>
        <rect x="-100" y="-100" width="200" height="200" class="sq" /><circle r=${R} class="rim" /><circle r=${R / 2} class="g" />
        <line x1="-100" x2="100" class="g" /><line y1="-100" y2="100" class="g" /><line x1="-71" y1="-71" x2="71" y2="71" class="g d" /><line x1="-71" y1="71" x2="71" y2="-71" class="g d" />
        ${!c.dz && html`<circle r=${dz} class="dz"><title>${L('死区：游戏多半当作没推', 'Dead zone: most games ignore this')}</title></circle>`}
        ${(from[0] !== sx || from[1] !== sy) && html`<line x1=${X(from[0])} y1=${Y(from[1])} x2=${X(sx)} y2=${Y(sy)} class=${'path' + (msOf(s.dur ?? 0, c.fps) ? ' glide' : '')} /><circle cx=${X(from[0])} cy=${Y(from[1])} r="6" class="from"><title>${L('上一步停在这里', 'Where the previous step left it')}</title></circle>`}
        <circle cx=${X(sx)} cy=${Y(sy)} r="11" class="knob" /></svg>
      <div class="bk-stkside">
        <div class="bk-dirs">${DIRS.map(([x, y]) => { const d = x || y ? DN[((Math.round(Math.atan2(y, x) / (Math.PI / 4)) % 8) + 8) % 8] : null, on = d ? lc(s.dir) === d && (s.r ?? 1) === 1 : !mag;
          return html`<button class=${'btn sm ghost' + (on ? ' bk-on' : '')} title=${d ? ARROW[d] : L('回中', 'Center')} onClick=${() => c.set(n.id, d ? { dir: d, r: undefined, ...DIR } : { x: 0, y: 0, ...XY })}><${Dial} x=${x * (x && y ? 0.71 : 1)} y=${y * (x && y ? 0.71 : 1)} sz=${18} /></button>`; })}</div>
        <div class="row" style="gap:6px">X <${Num} v=${q(sx)} min=${-1} max=${1} dec=${2} on=${(v, co) => c.set(n.id, { x: v, y: q(sy), ...XY }, co && 'st' + n.id)} />
          Y <${Num} v=${q(sy)} min=${-1} max=${1} dec=${2} on=${(v, co) => c.set(n.id, { x: q(sx), y: v, ...XY }, co && 'st' + n.id)} /></div>
        <div class="faint">${L(`力度 ${Math.round(Math.min(1, mag) * 100)}% · 方向 ${deg}°`, `Push ${Math.round(Math.min(1, mag) * 100)}% · angle ${deg}°`)}${mag && mag < DEAD[side] && !c.dz ? html` · <span class="warn">${L('在死区里', 'in dead zone')}</span>` : ''}<br />
          ${c.dz ? L('已开「补偿死区」：力度按游戏里的手感算', 'Dead-zone mapping is on: strength is what the game feels') : html`${L('发给电脑', 'Sent as')} ${raw(sx)}, ${raw(sy)}`}</div>
        <div class="row" style="gap:4px">${chip('dir', snap, setSnap, L('8 方向', '8-way'))}${chip('free', snap, setSnap, L('自由', 'Free'))}${chip('grid', snap, setSnap, L('0.25 格', '0.25 grid'))}</div>
        <label class="row" style="gap:6px"><input type="checkbox" checked=${circ} onChange=${e => setCirc(e.target.checked)} />${L('限制在圆内', 'Keep inside circle')}</label>
        <div class="faint">${L('拖动圆盘取点；点圆盘后方向键微调 0.05（Shift 0.25）。「8 方向」写成方向加力度，其余写成 x、y。虚线是从上一步滑过去的路线，积木上的时长为 0 时一下到位。',
          'Drag on the dial. After clicking it, arrow keys nudge by 0.05 (Shift: 0.25). 8-way saves a direction and strength; the others save x and y. The dashed line is the glide from the previous step; with a duration of 0 it jumps there at once.')}</div>
      </div></div><//>`;
}

/** 搓招：依次推过的方向（数字键盘的位置：6 前、2 下、4 后、8 上，5 是回中） */
function MotionPop({ n, c, onClose }) {
  const s = n.s, seq = typeof s.seq === 'string' ? s.seq : '';
  const put = v => c.set(n.id, { seq: v.slice(0, 16) }, 'seq' + n.id);
  const dial = (d, sz) => { const u = pad.NUMPAD[d] ? pad.DIR_XY[pad.NUMPAD[d]] : [0, 0]; return html`<${Dial} x=${u[0]} y=${u[1]} sz=${sz} />`; };
  const PRE = [['236', L('下、右下、右', 'Down, down-right, right')], ['214', L('下、左下、左', 'Down, down-left, left')], ['623', L('右、下、右下', 'Right, down, down-right')],
    ['41236', L('半圈：左到右', 'Half circle, left to right')], ['63214', L('半圈：右到左', 'Half circle, right to left')], ['66', L('右、右', 'Right, right')]];
  return html`<${Pop} r=${c.popR} onClose=${onClose}>
    <div class="t"><span class="grow">${L('搓招：依次推过这些方向', 'Motion: push through these directions in order')}</span><button class="btn sm ghost icon-only" onClick=${onClose}>✕</button></div>
    <div class="bk-stk"><div><div class="bk-dirs">${[7, 8, 9, 4, 5, 6, 1, 2, 3].map(d => html`<button class="btn sm ghost" disabled=${seq.length >= 16} title=${d} onClick=${() => put(seq + d)}>${dial(d, 18)}</button>`)}</div>
        <div class="row" style="gap:4px;margin-top:8px"><button class="btn sm ghost" disabled=${!seq} onClick=${() => put(seq.slice(0, -1))}>⌫</button>
          <button class="btn sm ghost" disabled=${!seq} onClick=${() => put('')}>${L('清空', 'Clear')}</button></div></div>
      <div class="bk-stkside">
        <div class="bk-seq">${[...seq].map(d => dial(d, 20))}${!seq && html`<span class="faint">${L('点左边的方向', 'Tap directions on the left')}</span>`}</div>
        <div class="row" style="gap:6px">${L('写成数字', 'As digits')} <input class="bk-fld" value=${seq} maxlength="16" onInput=${e => put(e.target.value.replace(/[^1-9]/g, ''))} /></div>
        <div class="row" style="gap:6px">${L('力度', 'Strength')} <${Num} v=${Math.round((s.r ?? 1) * 100)} min=${0} max=${100} on=${(v, co) => c.set(n.id, { r: v === 100 ? undefined : v / 100 }, co && 'r' + n.id)} />%</div>
        <div class="row" style="gap:4px;flex-wrap:wrap">${PRE.map(([p, t]) => html`<button class=${'bk-chip' + (seq === p ? ' on' : '')} title=${t} onClick=${() => put(p)}>${p}</button>`)}</div>
        <div class="faint">${L('数字是小键盘上的位置：6 右、2 下、4 左、8 上，5 回中。每个方向停「每步」那么久，最后一个方向上按「收招」键，做完回中。',
          'Digits are numpad positions: 6 right, 2 down, 4 left, 8 up, 5 center. Each direction is held for one step, the finishing button is pressed on the last one, then the stick centers.')}</div>
      </div></div><//>`;
}

/** 摆动：中心 + 幅度 × 正弦（倍频、相位）；摇杆 x、y 各一个分量，扳机一个 */
function WavePop({ n, c, onClose }) {
  const s = n.s, ch = lc(s.wave), stick = ch === 'left' || ch === 'right';
  const fade = Array.isArray(s.fade) && s.fade.length === 2 ? s.fade : [1, 1];
  const row = (o, set, key) => html`<div class="bk-cmp">
    ${L('中心', 'Center')} <${Num} v=${o.c ?? 0} min=${stick ? -1 : 0} max=${1} dec=${2} on=${(v, co) => set({ c: v || undefined }, co && 'wc' + key)} />
    ${L('幅度', 'Amplitude')} <${Num} v=${o.a ?? 1} min=${0} max=${1} dec=${2} on=${(v, co) => set({ a: v === 1 ? undefined : v }, co && 'wa' + key)} />
    ${L('倍频', 'Frequency ×')} <${Num} v=${o.f ?? 1} min=${-8} max=${8} on=${(v, co) => set({ f: v === 1 ? undefined : v }, co && 'wf' + key)} />
    ${L('相位', 'Phase')} <${Num} v=${o.phase ?? 0} min=${-360} max=${360} on=${(v, co) => set({ phase: v || undefined }, co && 'wp' + key)} />°</div>`;
  const axis = a => { const o = s[a] && typeof s[a] === 'object' ? s[a] : null;
    return html`<label class="row" style="gap:6px"><input type="checkbox" checked=${!!o} onChange=${e => c.set(n.id, { [a]: e.target.checked ? {} : undefined })} /><b>${a === 'x' ? L('左右（x）', 'Left–right (x)') : L('上下（y）', 'Up–down (y)')}</b></label>
      ${o && row(o, (p, co) => c.set(n.id, { [a]: tidy({ ...o, ...p }) }, co && co + n.id), a)}`; };
  const PRE = stick ? [[L('左右摇', 'Side to side'), { x: {}, y: undefined }], [L('上下摇', 'Up and down'), { x: undefined, y: {} }], [L('画圆', 'Circle'), { x: { phase: 90 }, y: {} }],
    [L('8 字', 'Figure 8'), { x: {}, y: { f: 2 } }]] : [[L('点踩', 'Pulse'), { c: 0.5, a: 0.5, f: undefined, phase: undefined }]];
  return html`<${Pop} r=${c.popR} onClose=${onClose}>
    <div class="t"><span class="grow">${L('摆动：值 = 中心 + 幅度 × 正弦', 'Wave: value = center + amplitude × sine')}</span><button class="btn sm ghost icon-only" onClick=${onClose}>✕</button></div>
    <div class="bk-stk"><${Trace} tr=${traceOf(s, c)} ch=${ch} />
      <div class="bk-stkside" style="width:300px">
        ${stick ? html`${axis('x')}${axis('y')}` : row(s, (p, co) => c.set(n.id, p, co && co + n.id), 't')}
        <div class="row" style="gap:6px">${L('强弱：开始', 'Level: start')} <${Num} v=${Math.round(fade[0] * 100)} min=${0} max=${100} on=${(v, co) => c.set(n.id, { fade: v === 100 && fade[1] === 1 ? undefined : [v / 100, fade[1]] }, co && 'f0' + n.id)} />%
          ${L('结束', 'end')} <${Num} v=${Math.round(fade[1] * 100)} min=${0} max=${100} on=${(v, co) => c.set(n.id, { fade: v === 100 && fade[0] === 1 ? undefined : [fade[0], v / 100] }, co && 'f1' + n.id)} />%</div>
        <div class="row" style="gap:4px;flex-wrap:wrap">${PRE.map(([t, p]) => html`<button class="bk-chip" onClick=${() => c.set(n.id, p)}>${t}</button>`)}</div>
        <div class="faint">${L('倍频：一个周期里摆几次（负数反着转）。相位：从哪儿起步，90° 是从最大处。x 相位 90°、y 相位 0° 倍频相同就是画圆。「一直」时强弱按开始的算。',
          'Frequency: swings per period (negative reverses). Phase: where it starts; 90° starts at the peak. Same frequency with x at 90° and y at 0° draws a circle. With “until stopped” the start level is used throughout.')}</div>
      </div></div><//>`;
}

/** 轨迹：一串 [时刻, x, y]（扳机 [时刻, 值]），点和点之间匀速过渡 */
function PathPop({ n, c, onClose }) {
  const s = n.s, ch = lc(s.path), trig = ch === 'lt' || ch === 'rt';
  const pts = Array.isArray(s.pts) ? s.pts.filter(Array.isArray) : [];
  const [gap, setGap] = useState(100);
  const put = (p, co) => c.set(n.id, { pts: p }, co);
  const q = v => Math.round(Math.max(-1, Math.min(1, v)) * 100) / 100;
  const add = (x, y) => { const t = pts.length ? (+pts.at(-1)[0] || 0) + gap : 0; put([...pts, trig ? [t, x] : [t, x, y]]); };
  const pick = e => { const r = e.currentTarget.getBoundingClientRect(); let x = ((e.clientX - r.left) / r.width) * 2.4 - 1.2, y = 1.2 - ((e.clientY - r.top) / r.height) * 2.4;
    const m = Math.hypot(x, y); if (m > 1) { x /= m; y /= m; } add(q(x), q(y)); };
  const edit = (i, j, v, co) => put(pts.map((p, k) => k === i ? p.map((old, m) => m === j ? v : old) : p), co && 'pt' + n.id + '.' + i + '.' + j);
  const X = v => (+v || 0) * 100, Y = v => -(+v || 0) * 100;
  return html`<${Pop} r=${c.popR} onClose=${onClose}>
    <div class="t"><span class="grow">${trig ? L('扳机轨迹：每个点是时刻和压多深，点和点之间匀速过渡', 'Trigger path: each point is a time and a depth, with even motion between points')
      : L('摇杆轨迹：在圆盘上依次点出经过的位置，点和点之间匀速滑过去', 'Stick path: click the positions in order; the stick glides evenly between them')}</span><button class="btn sm ghost icon-only" onClick=${onClose}>✕</button></div>
    <div class="bk-stk">
      ${trig ? html`<${Trace} tr=${traceOf(s, c)} ch=${ch} />` : html`<svg class="bk-dial" viewBox="-120 -120 240 240" onPointerDown=${pick}>
        <circle r="100" class="rim" /><circle r="50" class="g" /><line x1="-100" x2="100" class="g" /><line y1="-100" y2="100" class="g" />
        <polyline points=${pts.map(p => `${X(p[1])},${Y(p[2])}`).join(' ')} class="tr" />
        ${pts.map((p, i) => html`<circle cx=${X(p[1])} cy=${Y(p[2])} r=${i === pts.length - 1 ? 9 : 5} class=${i === pts.length - 1 ? 'knob' : 'from'} />`)}</svg>`}
      <div class="bk-stkside" style="width:260px">
        <div class="row" style="gap:6px">${L('每加一个点隔', 'Each new point comes')} <${Num} v=${gap} min=${1} max=${5000} on=${v => setGap(v)} /> ${L('毫秒', 'ms later')}</div>
        <div class="bk-pts">${pts.map((p, i) => html`<div class="row" style="gap:4px" key=${i}><span class="faint" style="width:2ch">${i + 1}</span>
          <${Num} v=${p[0]} min=${0} max=${600000} on=${(v, co) => edit(i, 0, v, co)} /> ms${' '}
          ${trig ? html`<${Num} v=${p[1]} min=${0} max=${1} dec=${2} on=${(v, co) => edit(i, 1, v, co)} />`
            : html`x <${Num} v=${p[1]} min=${-1} max=${1} dec=${2} on=${(v, co) => edit(i, 1, v, co)} /> y <${Num} v=${p[2]} min=${-1} max=${1} dec=${2} on=${(v, co) => edit(i, 2, v, co)} />`}
          <button class="btn sm ghost icon-only" title=${L('删掉这个点', 'Remove this point')} onClick=${() => put(pts.filter((_, k) => k !== i))}>✕</button></div>`)}</div>
        <div class="row" style="gap:4px">${trig && html`<button class="btn sm ghost" onClick=${() => add(pts.length % 2 ? 0 : 1)}>${L('加一个点', 'Add a point')}</button>`}
          <button class="btn sm ghost" disabled=${!pts.length} onClick=${() => put([])}>${L('清空', 'Clear')}</button></div>
        <div class="faint">${L('至少 2 个点；第一个点的时刻是 0，后面的一个比一个晚。', 'At least 2 points; the first is at time 0 and each later one comes after the one before.')}</div>
      </div></div><//>`;
}

/** 预览：照引擎算一遍，拖时间轴或逐帧看每个时刻电脑读到的手柄状态；当时在做的积木发绿光 */
function PadPreview({ plan, fps, t, setT }) {
  const [play, setPlay] = useState(false);
  const T = Math.max(1, plan.ms + (plan.until ? 3000 : 0)), frame = 1000 / fps, now = Math.min(t, T);
  useEffect(() => {
    if (!play) return;
    let raf, last = performance.now(), cur = now >= T ? 0 : now;
    const f = ts => { cur += ts - last; last = ts; if (cur >= T) { setT(T); setPlay(false); return; } setT(cur); raf = requestAnimationFrame(f); };
    raf = requestAnimationFrame(f);
    return () => cancelAnimationFrame(raf);
  }, [play, T]);
  const rep = stateAt(plan.recs, Math.round(now * 1000));
  const step = d => { setPlay(false); setT(Math.max(0, Math.min(T, (Math.round(now / frame) + d) * frame))); };
  const dial = (i, t2) => html`<svg class="bk-dial xs" viewBox="-120 -120 240 240"><title>${t2}</title><circle r="100" class="rim" /><line x1="-100" x2="100" class="g" /><line y1="-100" y2="100" class="g" />
    <circle cx=${rep[i] / 327.67} cy=${-rep[i + 1] / 327.67} r="18" class="knob" /></svg>`;
  const bar = (i, t2) => html`<span class="bk-bar" title=${t2}><i style=${`height:${rep[i] / 2.55}%`} /></span>`;
  return html`<div class="bk-pv">
    <button class="btn sm ghost" onClick=${() => setPlay(!play)}>${play ? L('暂停', 'Pause') : html`<${Icon} n="play" />${L('播放', 'Play')}`}</button>
    <button class="btn sm ghost icon-only" title=${L('上一帧', 'Previous frame')} onClick=${() => step(-1)}>◀</button>
    <button class="btn sm ghost icon-only" title=${L('下一帧', 'Next frame')} onClick=${() => step(1)}>▶</button>
    <input type="range" min="0" max=${Math.ceil(T)} step="1" value=${now} onInput=${e => { setPlay(false); setT(+e.target.value); }} />
    <span class="bk-pvt">${(now / 1000).toFixed(3)} s · ${L(`第 ${Math.round(now / frame)} 帧`, `frame ${Math.round(now / frame)}`)}</span>
    ${dial(3, L('左摇杆', 'Left stick'))}${dial(5, L('右摇杆', 'Right stick'))}${bar(1, 'LT')}${bar(2, 'RT')}
    <span class="bk-btns">${Object.entries(pad.BUTTONS).filter(([, b]) => rep[0] >> b & 1).map(([k]) => html`<b>${PADL()[k] || k}</b>`)}</span>
    ${plan.until && html`<span class="faint">${L('这个宏会一直做到被停下，这里多放 3 秒', 'This macro runs until stopped; 3 more seconds are shown here')}</span>`}</div>`;
}

// 手柄宏展开一次的结果按内容记着（预览拖动时不重算）：{ plan, held（做完后还留着的：键名、扳机、摇杆） }
let PLAN = [null, null];
function planOf(doc) {
  const k = JSON.stringify([doc.steps, doc.fps, doc.deadzone]);
  if (PLAN[0] === k) return PLAN[1];
  const plan = V.padPlan(doc), held = [];
  if (plan && !plan.until) {
    const r = stateAt(plan.recs, plan.ms * 1000 + 1000000);
    for (const [name, b] of Object.entries(pad.BUTTONS)) if (r[0] >> b & 1) held.push(PADL()[name] || name);
    if (r[1]) held.push('LT');
    if (r[2]) held.push('RT');
    if (r[3] || r[4]) held.push(L('左摇杆', 'left stick'));
    if (r[5] || r[6]) held.push(L('右摇杆', 'right stick'));
  }
  PLAN = [k, { plan, held }];
  return PLAN[1];
}

/** 积木菜单：右键在光标处；长按放在积木下面（放不下放上面），不盖住积木 */
function BlockMenu({ menu, items, onClose }) {
  const ref = useRef();
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    const w = el.offsetWidth, h = el.offsetHeight, r = menu.r;
    let x = menu.x, y = menu.y;
    if (r) { x = r.left; y = r.bottom + 8 + h <= innerHeight - 8 ? r.bottom + 8 : r.top - 8 - h >= 8 ? r.top - 8 - h : innerHeight - h - 8; }
    el.style.left = Math.max(8, Math.min(x, innerWidth - w - 8)) + 'px';
    el.style.top = Math.max(8, Math.min(y, innerHeight - h - 8)) + 'px';
  }, [menu]);
  return html`<div style="position:fixed;inset:0;z-index:46" onPointerDown=${onClose} onContextMenu=${e => { e.preventDefault(); onClose(); }} />
    <div class="menu bk-menu" ref=${ref} style=${`left:${menu.x}px;top:${menu.y}px`} onPointerDown=${e => e.stopPropagation()}>
    ${items.filter(Boolean).map(it => it === 'hr' ? html`<hr />`
      : html`<button class=${it[3] ? 'err' : ''} onClick=${() => { onClose(); it[2](); }}><${Icon} n=${it[0]} />${it[1]}</button>`)}</div>`;
}

function Modal({ onClose, children, cls = '' }) {
  return html`<div class="scrim" onClick=${e => e.target === e.currentTarget && onClose()}><div class=${'card sheet ' + cls}>${children}</div></div>`;
}

/** 贴入宏 JSON，载入后替换积木、种类、模式与备注（宏名不变） */
function Import({ onLoad, onClose }) {
  const [txt, setTxt] = useState('');
  let out = null, err = null;
  if (txt.trim()) {
    try {
      const d = JSON.parse(txt);
      if (!d || typeof d !== 'object' || !Array.isArray(d.steps)) err = L('要是宏 JSON：{"steps":[…]}', 'Expected a macro: {"steps":[…]}');
      else if (V.oldStyle(d)) err = V.oldStyle(d);
      else out = d;
    } catch (e) { err = L('JSON 格式不对：', 'Invalid JSON: ') + e.message; }
  }
  const n = out ? V.check(out).length : 0;
  return html`<${Modal} onClose=${onClose} cls="bk-imp"><div class="row"><${Icon} n="import" /><h2 class="grow" style="margin:0">${L('导入 JSON', 'Import JSON')}</h2>
      <button class="btn sm ghost icon-only" onClick=${onClose}>✕</button></div>
    <p class="dim" style="font-size:13px;margin:8px 0 0">${L('贴入宏 JSON，右边是载入后的样子：', 'Paste macro JSON; the result is on the right: ')}</p>
    <div class="g"><textarea class="json" spellcheck="false" value=${txt} placeholder='{"steps": [{"tap": "S", "mods": ["ctrl"]}]}' onInput=${e => setTxt(e.target.value)} />
      <pre class="code">${out ? lines(stateOf(out)).map(l => l.t).join('\n') : err && html`<span class="err" style="white-space:pre-wrap">${err}</span>`}</pre></div>
    <div class="row" style="margin-top:12px;flex-wrap:wrap"><span class=${'grow ' + (n ? 'err' : 'dim')} style="font-size:13px">${out && (n ? L(`有 ${n} 处错误，载入后标红`, `${n} errors; marked in red after loading`) : L('校验通过', 'Valid'))}</span>
      <button class="btn" disabled=${!out} onClick=${() => onLoad(out)}>${L('载入编辑器', 'Load into editor')}</button></div><//>`;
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

// ---- 页面 ----
export default function Edit({ pair }) {
  const st = useStore();
  const [src, setSrc] = useState(parseHash);
  const [H, setH] = useState(null);           // {cur, past, future, ck, t}
  const [base, setBase] = useState(null);     // 打开时：{rev, text（统一顺序的文本）}
  const [restore, setRestore] = useState(null);   // 本浏览器里留着的没保存的修改
  const [busy, setBusy] = useState(false);
  const [dlg, setDlg] = useState(null);       // 冲突 {theirs, cur} | {trial:true}
  const [rec, setRec] = useState(false);      // 整段录制
  const [sel, setSel] = useState(null);
  const [names, setNames] = useState(false);
  const [json, setJson] = useState(() => innerWidth > 900);
  const [dv, setDv] = useState(null);         // 拖动中：{items, rest, x, y, ox, oy, target, del, mh, mw}
  const [pop, setPop] = useState(null);       // {type, id, r}
  const [menu, setMenu] = useState(null);     // {id, x, y, r?}
  const [sheet, setSheet] = useState(null);   // 'import' | 分类键（窄屏积木箱）
  const [focus, setFocus] = useState(null);
  const [pv, setPv] = useState(false);        // 手柄宏的预览条
  const [pvT, setPvT] = useState(0);          // 预览到第几毫秒
  const Hr = useRef(H); Hr.current = H;
  const P = useRef(null), recLast = useRef(0), recAt = useRef(null);
  const root = useRef(), ws = useRef(), tb = useRef(), trash = useRef(), cats = useRef();
  const dkey = `${src.where}/${src.name || ''}`;

  useEffect(() => {
    document.body.classList.add('bk-wide');
    return () => document.body.classList.remove('bk-wide');
  }, []);

  /** 换成一份文档（打开、载入设备上的版本）；写法不对的抛错（调用处提示）；撤销历史清空 */
  function open(raw, keepRestore) {
    const bad = V.oldStyle(raw);
    if (bad) throw new Error(bad);
    const doc = JSON.parse(JSON.stringify(raw));
    if (!('name' in doc)) doc.name = src.name || '';
    const text = norm(doc);
    setH({ cur: stateOf(doc), past: [], future: [], ck: null, t: 0 });
    setBase({ rev: raw.rev || 0, text });
    setSel(null);
    if (keepRestore) {
      try { const d = JSON.parse(ls(DRAFT_LS)); if (d && d.k === dkey && d.rev === (raw.rev || 0) && norm(d.doc) !== text) setRestore(d.doc); } catch {}
    }
  }
  useEffect(() => {
    if (!st.paired) return;
    if (!src.name) {   // 新建：种类跟设备的 USB 模式（等 /v1/info 到了再开，免得先开成键盘宏）
      if (!st.info) return;
      return open({ name: '', ...(V.kindForUsb(st.info.hid?.usb) === 'gamepad' ? { kind: 'gamepad' } : {}), mode: 'once', author: 'blocks', rev: 0, steps: [] }, true);
    }
    M.readMacro(src.where, src.name).then(d => {
      if (!d || typeof d !== 'object' || !Array.isArray(d.steps)) throw new Error(L('文件不是宏 JSON', 'The file is not macro JSON'));
      open(d, true);
    }).catch(e => { toast(errText(e), 'err'); location.hash = '#/macros'; });
  }, [st.paired, dkey, !src.name && !!st.info]);
  useEffect(() => {   // 同一页里换了地址（另一个宏、新建、改名后的新地址）：照新地址重新打开
    const f = () => { const h = parseHash(); if (location.hash.startsWith('#/edit/') && `${h.where}/${h.name || ''}` !== dkey) { setH(null); setBase(null); setRestore(null); setSrc(h); } };
    addEventListener('hashchange', f); return () => removeEventListener('hashchange', f);
  }, [dkey]);

  const cur = H && H.cur, doc = cur && docOf(cur);
  const dirty = !!(doc && base && JSON.stringify(doc) !== base.text);
  useEffect(() => {
    const f = e => { if (dirty) { e.preventDefault(); e.returnValue = ''; } };
    addEventListener('beforeunload', f); return () => removeEventListener('beforeunload', f);
  }, [dirty]);
  useEffect(() => {   // 没保存的修改留一份；保存了（或改回原样）就删掉
    if (!base) return;
    if (dirty) ls(DRAFT_LS, JSON.stringify({ k: dkey, rev: base.rev, doc }));
    else if (!restore) { try { if (JSON.parse(ls(DRAFT_LS))?.k === dkey) ls(DRAFT_LS, null); } catch {} }
  }, [H && H.cur, base]);

  /** 改一次（可撤销）。fn 改传进来的副本，返回 false 放弃；ck 相同且 1.5 秒内的连续修改并成一步 */
  const commit = (fn, ck) => setH(h => {
    const c = clone(h.cur);
    if (fn(c) === false) return h;
    const co = ck && h.ck === ck && Date.now() - h.t < 1500;
    return { cur: c, past: co ? h.past : [...h.past.slice(-99), h.cur], future: [], ck, t: Date.now() };
  });
  const undo = () => setH(h => h.past.length ? { cur: h.past.at(-1), past: h.past.slice(0, -1), future: [h.cur, ...h.future], ck: null } : h);
  const redo = () => setH(h => h.future.length ? { cur: h.future[0], past: [...h.past, h.cur], future: h.future.slice(1), ck: null } : h);
  const at = (c, id) => find(c.nodes, id);
  const setStep = (id, p, ck) => commit(c => {
    const f = at(c, id); if (!f) return false;
    const s = { ...f.node.s, ...p };
    for (const k of Object.keys(p)) if (p[k] === undefined) delete s[k];
    f.node.s = s;
  }, ck);
  const remove = id => { commit(c => { const f = at(c, id); if (!f) return false; f.list.splice(f.i, 1); }); if (sel === id) setSel(null); };
  const dup = id => {
    const f = find(Hr.current.cur.nodes, id);
    if (!f) return;
    const n = reid(clone(f.node));
    commit(c => { const g = at(c, id); g.list.splice(g.i + 1, 0, n); });
    setSel(n.id);
  };
  const shift = (id, d) => commit(c => {
    const f = at(c, id); if (!f) return false;
    const j = f.i + d;
    if (j >= 0 && j < f.list.length) { [f.list[f.i], f.list[j]] = [f.list[j], f.list[f.i]]; return; }
    if (!f.parent) return false;   // 到头了：移出所在的重复（或「同时」：轨的外面是它）
    let g = at(c, f.parent.id);
    if (g.node.s.lane) g = at(c, g.parent.id);
    f.list.splice(f.i, 1);
    g.list.splice(g.i + (d > 0 ? 1 : 0), 0, f.node);
  });
  const append = kind => {
    const n = nodeOf(V.make(kind));
    commit(c => { const f = sel && at(c, sel); if (f) f.list.splice(f.i + 1, 0, n); else c.nodes.push(n); });
    setSel(n.id);
    setTimeout(() => document.querySelector(`[data-id="${n.id}"]`)?.scrollIntoView({ block: 'nearest', behavior: 'smooth' }), 30);
  };

  // ---- 整段录制：可打字符并进打字，其它变成点按（带修饰键），两次按键隔 0.3 秒以上插等待（按 50 ms 取整）；
  // 加在选中的积木后面（没选中加在最后），之后接着往下加 ----
  useEffect(() => {
    if (!rec) return;
    recLast.current = 0; recAt.current = sel;
    document.activeElement?.blur?.();
    const kd = e => {
      if (MODCODE[e.code]) return;
      e.preventDefault(); e.stopImmediatePropagation();
      if (e.repeat) return;
      const now = performance.now(), gap = recLast.current ? now - recLast.current : 0;
      recLast.current = now;
      const ch = e.key.length === 1 && !e.ctrlKey && !e.altKey && !e.metaKey && e.key >= ' ' && e.key <= '~' ? e.key : null;
      const name = ch ? null : keyOfCode(e.code);
      if (!ch && !name) return toast(L(`${e.code} 不在标准 87 键里，没录`, `${e.code} is not in the 87-key set; skipped`), 'err');
      const ms = evMods(e), wait = gap >= 300 ? Math.min(V.WAIT_MAX, Math.round(gap / 50) * 50) : 0;
      commit(c => {
        let f = recAt.current && at(c, recAt.current);
        const put = step => { const n = nodeOf(step); if (f) f.list.splice(f.i + 1, 0, n); else c.nodes.push(n); f = at(c, n.id); recAt.current = n.id; };
        if (wait) put({ wait });
        const last = f ? f.node : c.nodes.at(-1);
        if (ch && last && typeof last.s.text === 'string' && !wait) last.s = { ...last.s, text: last.s.text + ch };
        else put(ch ? { text: ch } : ms.length ? { tap: name, mods: ms } : { tap: name });
      }, 'rec');
    };
    addEventListener('keydown', kd, true);
    return () => removeEventListener('keydown', kd, true);
  }, [rec]);
  useEffect(() => { if (rec && recAt.current) setSel(recAt.current); }, [H && H.cur]);   // 选中跟着录到的最后一块

  // ---- 拖放 ----
  const inR = (el, x, y) => { if (!el) return false; const r = el.getBoundingClientRect(); return r.width > 0 && x >= r.left && x <= r.right && y >= r.top && y <= r.bottom; };
  /** 松手的去处：积木箱 / 垃圾桶 = 删除；工作区里 = 最近的连接点（不散放）；别处 = 放回原处 */
  function aim(p) {
    if (inR(tb.current, p.x, p.y) || inR(trash.current, p.x, p.y) || inR(cats.current, p.x, p.y)) return { del: true, target: null };
    if (!inR(ws.current, p.x, p.y)) return { del: false, target: null };
    const bx = p.x - p.ox, by = p.y - p.oy;
    let best = null, bd = Infinity;
    for (const el of ws.current.querySelectorAll('.bk-stack[data-list]')) {
      const list = el.dataset.list, r = el.getBoundingClientRect(), cs = [[0, r.left, r.top]];
      let i = 0;
      for (const ch of el.children) if (ch.dataset.id) { const q = (ch.querySelector(':scope>.bk-foot') || ch.querySelector(':scope>.bk-row')).getBoundingClientRect(); cs.push([++i, q.left, q.bottom]); }
      for (const [idx, x, y] of cs) {
        let dd = Math.hypot(x - bx, y - by);
        if (p.target && p.target.list === list && p.target.index === idx) dd -= 24;   // 粘一点，免得占位来回跳
        if (dd < bd) { bd = dd; best = { list, index: idx }; }
      }
    }
    return { del: false, target: best };
  }
  const paint = p => { Object.assign(p, aim(p)); setDv({ items: p.items, rest: p.rest, x: p.x, y: p.y, ox: p.ox, oy: p.oy, target: p.target, del: p.del, mh: p.mh, mw: p.mw }); };
  function tick() {
    const p = P.current;
    if (!p || !p.drag) return;
    let moved = false;
    const w = ws.current, r = w.getBoundingClientRect(), E = 48;
    if (w.scrollHeight > w.clientHeight + 2 && p.x >= r.left && p.x <= r.right) {
      const d = p.y < r.top + E ? -(r.top + E - p.y) : p.y > r.bottom - E ? p.y - (r.bottom - E) : 0;
      if (d) { const b = w.scrollTop; w.scrollTop += Math.max(-18, Math.min(18, d / 3)); moved = w.scrollTop !== b; }
    } else {
      const d = p.y < 70 ? p.y - 70 : p.y > innerHeight - 70 ? p.y - (innerHeight - 70) : 0;
      if (d) { const b = scrollY; scrollBy(0, Math.max(-18, Math.min(18, d / 3))); moved = scrollY !== b; }
    }
    if (moved) paint(p);
    p.raf = requestAnimationFrame(tick);
  }
  function start(p) {
    const r = p.el.getBoundingClientRect(), row = p.el.querySelector('.bk-row');
    p.ox = p.sx - r.left; p.oy = p.sy - r.top;
    p.mh = Math.min(row ? row.offsetHeight : 40, 96); p.mw = Math.min(row ? row.offsetWidth : 120, 320);
    const c = clone(Hr.current.cur);
    if (p.from === 'ws') {
      const f = find(c.nodes, p.id);
      if (!f) return false;
      p.items = f.list.splice(f.i, p.alt ? 1 : f.list.length - f.i);   // 带着下面整串走（Alt 只拖这一块）
    } else p.items = [nodeOf(V.make(p.kind))];
    p.rest = c.nodes;
    p.drag = true;
    try { root.current.setPointerCapture(p.pid); } catch {}
    document.body.classList.add('bk-dragging');
    setMenu(null); setPop(null);
    p.raf = requestAnimationFrame(tick);
    return true;
  }
  function finish(p, ok) {
    cancelAnimationFrame(p.raf);
    document.body.classList.remove('bk-dragging');
    setDv(null);
    if (!ok) return;
    if (p.del) { if (p.from === 'ws') { commit(c => { c.nodes = p.rest; }); toast(L(`已删除 ${p.items.flatMap(ids).length} 块，可撤销`, `Deleted ${p.items.flatMap(ids).length} blocks. Undo is available`)); } return; }
    if (!p.target) return;
    commit(c => { c.nodes = p.rest; const l = listOf(c, p.target.list); if (!l) return false; l.splice(p.target.index, 0, ...p.items); });
    setSel(p.items[0].id);
  }
  useEffect(() => {
    const mv = e => {
      const p = P.current;
      if (!p || e.pointerId !== p.pid) return;
      p.x = e.clientX; p.y = e.clientY;
      if (!p.drag) {
        const far = Math.hypot(p.x - p.sx, p.y - p.sy);
        if (p.touch && !p.grip) { if (far > 8) { clearTimeout(p.lp); P.current = null; } return; }
        if (far < 5 || !start(p)) return;
      }
      e.preventDefault();
      paint(p);
    };
    const up = e => {
      const p = P.current;
      if (!p || e.pointerId !== p.pid) return;
      clearTimeout(p.lp); P.current = null;
      if (p.drag) return finish(p, e.type === 'pointerup');
      if (e.type === 'pointerup' && p.from === 'tb') append(p.kind);
    };
    addEventListener('pointermove', mv, { passive: false });
    addEventListener('pointerup', up); addEventListener('pointercancel', up);
    return () => { removeEventListener('pointermove', mv); removeEventListener('pointerup', up); removeEventListener('pointercancel', up); };
  });
  const down = (e, id) => {
    if (e.pointerType === 'mouse' && e.button !== 0) return;
    const grip = !!e.target.closest('.bk-grip');
    setSel(id); setMenu(null);
    if (!grip && e.target.closest('.bk-fld,.bk-msg,button,input,select,textarea')) return;
    const touch = e.pointerType !== 'mouse';
    const el = e.currentTarget.closest('.bk-b'), rowEl = e.currentTarget;
    const p = { from: 'ws', id, sx: e.clientX, sy: e.clientY, x: e.clientX, y: e.clientY, pid: e.pointerId, alt: e.altKey, touch, grip, el };
    if (touch && !grip) p.lp = setTimeout(() => { if (P.current === p) { P.current = null; setMenu({ id, x: p.sx, y: p.sy, r: rowEl.getBoundingClientRect() }); } }, 520);
    P.current = p;
  };
  const tbDown = (e, kind) => {
    if (e.pointerType === 'mouse' && e.button !== 0) return;
    // 触屏上积木箱只点选（让列表能滚）；鼠标可拖可点
    P.current = { from: 'tb', kind, sx: e.clientX, sy: e.clientY, x: e.clientX, y: e.clientY, pid: e.pointerId, touch: e.pointerType !== 'mouse', grip: false, el: e.currentTarget };
  };

  // ---- 键盘：撤销 / 重做 / 删除 / 保存 ----
  useEffect(() => {
    const k = e => {
      if (rec || dlg || sheet || !H || !base) return;
      const inField = /^(INPUT|TEXTAREA|SELECT)$/.test(e.target.tagName);
      const m = e.ctrlKey || e.metaKey, key = e.key.toLowerCase();
      if (m && key === 's') { e.preventDefault(); if (canSave) save(); }
      else if (m && key === 'z' && !inField) { e.preventDefault(); e.shiftKey ? redo() : undo(); }
      else if (m && key === 'y' && !inField) { e.preventDefault(); redo(); }
      else if ((e.key === 'Delete' || e.key === 'Backspace') && !inField && sel && !pop) { e.preventDefault(); remove(sel); }
      else if (e.key === 'Escape') { setMenu(null); setPop(null); }
    };
    addEventListener('keydown', k);
    return () => removeEventListener('keydown', k);
  });
  // JSON 里选中的行滚进视野
  useEffect(() => {
    const pre = document.querySelector('.bk-json pre'), ln = pre && pre.querySelector('.ln.on');
    if (!ln) return;
    const y = ln.offsetTop - pre.offsetTop;
    if (y < pre.scrollTop || y > pre.scrollTop + pre.clientHeight - 20) pre.scrollTop = y - pre.clientHeight / 3;
  }, [sel, json]);

  if (!st.paired) return html`<div class="note"><${Icon} n="key" cls="warn" /><span class="grow">${L('配对后才能编辑宏。', 'Pair this browser to edit macros.')}</span><button class="btn sm" onClick=${pair}>${L('配对', 'Pair')}</button></div>`;
  if (!H || !base) return html`<div class="empty">${L('读取中…', 'Loading…')}</div>`;

  // ---- 校验：结构 + 规则，错误挂到积木上；宏名单独说 ----
  const errs = new Map(), top = [];
  for (const e of [...explain(D, V.schemaOf(doc), doc, D.examples.map(v => ({ name: v.name, value: v }))), ...V.ruleErrors(doc)]) {
    if (e.path[0] === 'name') continue;
    const { node, rest } = locate(cur.nodes, e.path);
    if (!node) { top.push(e); continue; }
    if (!errs.has(node.id)) errs.set(node.id, []);
    errs.get(node.id).push({ ...e, rest });
  }
  const nameErr = V.nameError(cur.meta.name);
  const nErr = top.length + [...errs.values()].reduce((a, l) => a + l.length, 0);
  const canSave = !nErr && !nameErr && !busy && dirty;

  async function save(force = false, asName = null, baseRev = base.rev) {
    setBusy(true);
    try {
      const where = src.where, d = docOf(Hr.current.cur);
      const list = await (where === 'sd' ? api.sdList(M.SD_DIR) : api.fsList(M.FS_DIR)).catch(e => (e.code === 'not_found' ? { entries: [] } : Promise.reject(e)));
      const taken = list.entries.map(e => e.name.replace(/\.json$/, ''));
      // 另存为副本：新名字（重名自动加编号），原来的文件不动；改名：写新的再删旧的
      const name = asName ? M.freeName(asName, taken) : d.name;
      const renamed = !asName && src.name && name !== src.name;
      if (!asName && taken.includes(name) && (!src.name || renamed)) { toast(L(`已有叫「${name}」的宏，换个名字`, `A macro named “${name}” already exists. Choose another name.`), 'err'); return; }
      if (src.name && !asName && !force) {   // 同名保存与改名都先核对：设备上的版本还是不是打开时那一版
        const now = await M.readMacro(where, src.name).catch(() => null);
        if (now && (now.rev || 0) !== baseRev) { setDlg({ theirs: now.rev || 0, cur: now }); return; }
      }
      const out = { name, ...(d.kind === 'gamepad' ? { kind: 'gamepad' } : {}), mode: d.mode === 'loop' ? 'loop' : 'once', author: 'blocks', rev: (asName ? 0 : baseRev) + 1 };
      if (d.note) out.note = d.note;
      if (d.kind === 'gamepad') { if (d.fps && d.fps !== 60) out.fps = d.fps; if (d.deadzone && d.deadzone !== 'none') out.deadzone = d.deadzone; }
      out.steps = d.steps;
      await M.writeMacro(where, name, out);
      if (renamed) {
        await M.removeMacro(where, src.name);
        const c = await M.current().catch(() => null);
        if (c && c.where === where && c.name === src.name) await M.player({ cmd: 'select', name, where }).catch(() => {});
      }
      await M.player({ cmd: 'reload' }).catch(() => {});
      toast(L(`已保存「${name}」（第 ${out.rev} 版）`, `Saved “${name}” (version ${out.rev})`));
      ls(DRAFT_LS, null); setRestore(null);
      if (!src.name || renamed || asName) { setH(null); setBase(null); location.replace(`#/edit/${where}/${encodeURIComponent(name)}`); setSrc({ where, name }); return; }   // 按新地址重新打开
      commit(c => { c.meta = stateOf(out).meta; });
      setBase({ rev: out.rev, text: norm(out) });
    } catch (e) { toast(errText(e), 'err'); } finally { setBusy(false); }
  }
  const back = () => { if (!dirty || confirm(L('还没保存，确定离开？', 'You have unsaved changes. Leave anyway?'))) location.hash = '#/macros'; };
  const trial = () => {
    if (dirty) return toast(L('先保存再试运行', 'Save before a test run'), 'err');
    setDlg({ trial: true });
  };

  const mk = V.macroKind(cur.meta), fps = cur.meta.fps || 60;
  const { plan, held } = mk === 'gamepad' && !nErr ? planOf(doc) : { plan: null, held: [] };
  // 预览到的这一刻在做的积木：照每一步的起止时刻找（不花时间的亮一帧）
  const now = new Set();
  if (plan && pv) {
    const walk = (ns, base) => ns.forEach((n, i) => {
      const p = [...base, i], sp = plan.spans.get(p.join('.'));
      if (sp && pvT >= sp[0] && (sp[1] === null || pvT < Math.max(sp[1], sp[0] + 1000 / fps))) now.add(n.id);
      if (n.kids) { if (n.s.together) n.kids.forEach((l, j) => walk(l.kids, [...p, 'together', j])); else walk(n.kids, [...p, 'steps']); }
    });
    walk(cur.nodes, []);
  }
  const c = {
    sel, errs, names, dv, focus, popR: pop?.r, nodes: cur.nodes, mk, fps, dz: cur.meta.deadzone === 'xinput', now,
    lane: id => commit(cc => { const f = at(cc, id); if (!f || !f.node.kids || f.node.kids.length >= 4) return false; f.node.kids.push({ id: nid(), s: { lane: 1 }, kids: [] }); }),
    unlane: id => commit(cc => { const f = at(cc, id); if (!f || f.list.length <= 2) return false; f.list.splice(f.i, 1); }),
    focused: () => setFocus(null),
    set: setStep, down,
    menu: (e, id) => { e.preventDefault(); setSel(id); P.current = null; setMenu({ id, x: e.clientX, y: e.clientY }); },
    pop: (type, id, el) => { setSel(id); setMenu(null); setPop({ type, id, r: el.getBoundingClientRect() }); },
    setPath: (id, rest, v) => setStep(id, (() => { const f = find(cur.nodes, id); if (!rest.length) return {}; const s = clone(f.node.s); let o = s; for (const k of rest.slice(0, -1)) o = o[k]; o[rest.at(-1)] = v; return s; })()),
    rename: (id, from, to) => commit(cc => { const f = at(cc, id); if (!f) return false; const s = {}; for (const [k, v] of Object.entries(f.node.s)) s[k === from ? to : k] = v; f.node.s = s; if ('repeat' in s && !f.node.kids) f.node.kids = []; }),
    replace: (id, step) => commit(cc => { const f = at(cc, id); if (!f) return false; const n = nodeOf(step); n.id = id; f.list[f.i] = n; }),
  };

  const selIds = new Set(sel ? (find(cur.nodes, sel) ? ids(find(cur.nodes, sel).node) : []) : []);
  const badIds = new Set(errs.keys());
  const LN = lines(cur);
  const mNode = menu && find(cur.nodes, menu.id)?.node;
  const pNode = pop && find(cur.nodes, pop.id)?.node;
  const tbNode = k => ({ ...nodeOf(V.make(k)), id: 'tb-' + k });
  const tbBlock = k => html`<div onPointerDown=${e => tbDown(e, k)}><${Block} n=${tbNode(k)} c=${c} depth=${0} ro=${1} /></div>`;
  const secs = Math.round((plan ? plan.ms : V.estimateMs(doc.steps)) / 100) / 10;
  const CATS = Object.fromEntries(catsOf(mk));
  const mode = cur.meta.mode === 'loop' ? 'loop' : 'once';
  // 换种类：有另一种的专属积木就换不过去（等待、重复两边都有）；换了积木箱跟着换
  const has = (ns, isPad) => ns.some(n => { const k = V.kindOf(n.s); return (k && !['wait', 'waitr', 'repeat'].includes(k) && V.PAD_KINDS.includes(k) === isPad) || (n.kids && has(n.kids, isPad)); });
  const kindLock = m => has(cur.nodes, m !== 'gamepad');

  return html`<div class="bk" ref=${root}>
    <div class="bk-head">
      <button class="btn sm ghost icon-only" title=${L('回到宏列表', 'Back to macros')} onClick=${back}><${Icon} n="back" /></button>
      <input class="bk-name" value=${cur.meta.name || ''} placeholder=${L('宏名', 'Macro name')} onInput=${e => commit(cc => { cc.meta.name = e.target.value; }, 'name')} />
      <span class="grow" />
      <button class="btn sm ghost icon-only" title=${L('撤销（Ctrl+Z）', 'Undo (Ctrl+Z)')} disabled=${!H.past.length} onClick=${undo}><${Icon} n="back" /></button>
      <button class="btn sm ghost icon-only" title=${L('重做（Ctrl+Shift+Z）', 'Redo (Ctrl+Shift+Z)')} disabled=${!H.future.length} onClick=${redo}><svg class="icon" style="transform:scaleX(-1)"><use href="#i-back" /></svg></button>
      <button class=${'btn sm ghost' + (names ? ' bk-on' : '')} onClick=${() => setNames(!names)}>${L('显示字段名', 'Field names')}</button>
      <button class=${'btn sm ghost' + (json ? ' bk-on' : '')} onClick=${() => setJson(!json)}>JSON</button>
      ${mk === 'gamepad' && html`<button class=${'btn sm ghost' + (pv ? ' bk-on' : '')} title=${L('不连设备，逐帧看这个宏做出来的手柄状态', 'Step through what this macro does, frame by frame, without the device')} onClick=${() => setPv(!pv)}><${Icon} n="play" />${L('预览', 'Preview')}</button>`}
      ${mk !== 'gamepad' && html`<button class=${'btn sm ' + (rec ? 'danger' : 'ghost')} title=${L('在这个页面里按键，加在选中的积木后面', 'Press keys on this page to add them after the selected block')} onClick=${() => setRec(!rec)}><${Icon} n="rec" />${rec ? L('停止录制', 'Stop recording') : L('录制', 'Record')}</button>`}
      <${More} items=${[
        { icon: 'play', text: L('试运行', 'Test run'), onClick: trial, disabled: !src.name && L('先保存', 'Save first') },
        { icon: 'export', text: L('导出 JSON', 'Export JSON'), onClick: () => download(`${cur.meta.name || L('宏', 'macro')}.json`, JSON.stringify(doc, null, 2)) },
        { icon: 'import', text: L('导入 JSON', 'Import JSON'), onClick: () => setSheet('import') },
      ]} />
      <button class="btn sm" disabled=${!canSave} title="Ctrl+S" onClick=${() => save()}>${busy ? L('保存中…', 'Saving…') : dirty ? L('保存', 'Save') : L('已保存', 'Saved')}</button>
    </div>
    ${nameErr && (cur.meta.name !== '' || dirty) && html`<div class="err bk-nerr">${nameErr}</div>`}
    ${restore && html`<div class="note"><${Icon} n="edit" cls="warn" /><span class="grow">${L('这个浏览器里有上次没保存的修改。', 'This browser has unsaved changes from last time.')}</span>
      <button class="btn sm" onClick=${() => { const d = restore; setRestore(null); commit(cc => { const s = stateOf(d); cc.meta = s.meta; cc.nodes = s.nodes; }); }}>${L('恢复', 'Restore')}</button>
      <button class="btn sm ghost" onClick=${() => { setRestore(null); ls(DRAFT_LS, null); }}>${L('丢弃', 'Discard')}</button></div>`}
    ${rec && html`<div class="note"><span class="bk-rec"><${Icon} n="rec" /></span><span class="grow">${L('正在录：在这个页面里按键。字母、数字与符号并进打字，其它键成点按，停顿超过 0.3 秒插等待。浏览器自己占用的组合键（如 Ctrl+W）录不到。',
      'Recording: press keys on this page. Letters, digits and symbols go into Type, other keys become Tap, pauses over 0.3 s add a Wait. Shortcuts the browser keeps, such as Ctrl+W, can’t be recorded.')}</span></div>`}
    <div class=${'bk-cats' + (dv?.del ? ' del' : '')} ref=${cats}>${catsOf(mk).map(([k, [t]]) => html`<button class=${'bk-' + k} onClick=${() => setSheet(k)}><i />${t()}</button>`)}</div>
    <div class=${'bk-grid' + (json ? '' : ' nojson')}>
      <aside class=${'bk-tb' + (dv?.del ? ' del' : '')} ref=${tb} data-del=${L('松开删除', 'Release to delete')}>
        ${catsOf(mk).map(([k, [t, ks]]) => html`<h3 class=${'bk-' + k}><i />${t()}</h3>${ks.map(tbBlock)}`)}</aside>
      <div class="bk-wsw">
        <div class="bk-ws" ref=${ws} onScroll=${() => { if (!dv) { setPop(null); setMenu(null); } }} onPointerDown=${e => { if (e.target === e.currentTarget || e.target.matches('.bk-canvas,.bk-stack')) setSel(null); }}>
          <div class="bk-canvas">
            <div class="bk-b bk-hat"><div class="bk-row"><span class="bk-w">${L('开始', 'Start')}</span><${Tag} c=${c} n="mode" />
              ${[['once', L('单次', 'Once')], ['loop', L('循环', 'Loop')]].map(([m, t]) => html`<button class=${'bk-chip' + (mode === m ? ' on' : '')} onClick=${() => commit(cc => { cc.meta.mode = m; })}>${t}</button>`)}
              <span class="bk-sep" /><${Tag} c=${c} n="kind" x=${1} />${[['keyboard', L('键盘宏', 'Keyboard'), 'kbd'], ['gamepad', L('手柄宏', 'Gamepad'), 'pad']].map(([m, t, ic]) => html`<button class=${'bk-chip' + (mk === m ? ' on' : '')}
                disabled=${mk !== m && kindLock(m)} title=${mk !== m && kindLock(m) ? (m === 'gamepad' ? L('先删掉键盘、鼠标积木才能换成手柄宏', 'Remove the keyboard and mouse blocks to make this a gamepad macro') : L('先删掉手柄积木才能换成键盘宏', 'Remove the gamepad blocks to make this a keyboard macro')) : ''}
                onClick=${() => commit(cc => { if (m === 'gamepad') cc.meta.kind = m; else { delete cc.meta.kind; delete cc.meta.fps; delete cc.meta.deadzone; } })}><${Icon} n=${ic} />${t}</button>`)}
              ${mk === 'gamepad' && html`<span class="bk-sep" /><${Tag} c=${c} n="fps" x=${1} />
                <${Sel} v=${String(fps)} opts=${{ 30: L('按 30 帧', '30 fps'), 60: L('按 60 帧', '60 fps'), 120: L('按 120 帧', '120 fps') }} on=${v => commit(cc => { if (+v === 60) delete cc.meta.fps; else cc.meta.fps = +v; })} />
                <${Tag} c=${c} n="deadzone" x=${1} /><${Sel} v=${cur.meta.deadzone || 'none'} opts=${{ none: L('摇杆原样发', 'Raw stick values'), xinput: L('补偿死区', 'Dead-zone mapped') }}
                  on=${v => commit(cc => { if (v === 'xinput') cc.meta.deadzone = v; else delete cc.meta.deadzone; })} />`}</div></div>
            <${Stack} nodes=${dv ? dv.rest : cur.nodes} list="root" c=${c} depth=${0} />
          </div>
        </div>
        <div class=${'bk-trash' + (dv ? ' drag' : '') + (dv?.del ? ' on' : '')} ref=${trash} title=${L('拖到这里删除', 'Drop here to delete')}><${Icon} n="trash" /></div>
      </div>
      <aside class="bk-json"><div class="hd"><span class="grow">JSON</span>
          <button class="btn sm ghost" onClick=${async () => toast(await copyText(LN.map(l => l.t).join('\n')) ? L('已复制', 'Copied') : L('复制失败', 'Copy failed'), '')}><${Icon} n="copy" />${L('复制', 'Copy')}</button></div>
        <pre>${LN.map(l => html`<div class=${'ln' + (l.id && selIds.has(l.id) ? ' on' : '') + (l.id && badIds.has(l.id) ? ' bad' : '')} onClick=${() => l.id && setSel(l.id)}>${l.t}</div>`)}</pre></aside>
    </div>
    ${pv && mk === 'gamepad' && (plan ? html`<${PadPreview} plan=${plan} fps=${fps} t=${pvT} setT=${setPvT} />` : html`<div class="bk-pv faint">${L('先把标红的地方改对，才能预览', 'Fix the errors marked in red to preview')}</div>`)}
    <div class="bk-sum"><span>${L('步数', 'Steps')} <b>${V.countSteps(doc.steps)}</b>${mk === 'gamepad' ? plan && L(`（${plan.recs.length} 条记录）`, ` (${plan.recs.length} records)`) : L(`（展开 ${V.expandCount(doc.steps)}）`, ` (${V.expandCount(doc.steps)} expanded)`)}</span>
      <span>${plan && plan.until ? L('一轮', 'Run time') : L('一轮约', 'Run time')} <b>${plan && plan.until ? L('一直到被停下', 'until stopped') : L(`${secs} 秒`, `${secs} s`)}</b></span>
      ${held.length > 0 && html`<span class="warn">${L(`做完时还留着：${held.join('、')}`, `Still held at the end: ${held.join(', ')}`)}
        <button class="bk-fix" title=${L('宏自己做完时不会松开，这些会一直留着（循环时带到下一轮），直到下一个宏或手动回中；中途停下才会全部松开', "The macro doesn't release these when it finishes on its own: they stay (and carry into the next round of a loop) until another macro or a reset. Only stopping it midway releases everything")}
          onClick=${() => commit(cc => { cc.nodes.push(nodeOf({ neutral: true })); })}>${L('末尾加「回中」', 'Add a reset at the end')}</button></span>`}
      <span>${src.where === 'sd' ? L('TF 卡', 'microSD card') : L('设备', 'Device')}${src.name ? L(` · 第 ${base.rev} 版`, ` · rev ${base.rev}`) : L('（新建）', ' (new)')}</span>
      <span class=${nErr ? 'err' : 'ok'}>${nErr ? L(`${nErr} 处错误`, `${nErr} ${nErr === 1 ? 'error' : 'errors'}`) : L('校验通过', 'Valid')}</span>
      ${top.map(e => html`<span class="err">${e.kind === 'rule' ? L(e.zh, e.en) : e.kind === 'minItems' && e.path.join() === 'steps' ? L('至少要有一块积木', 'Add at least one block') : (e.path.length ? e.path.join('.') + L('：', ': ') : '') + msg(e)}</span>`)}
      <input class="bk-note" value=${cur.meta.note || ''} placeholder=${L('备注（可选）', 'Note (optional)')} onInput=${e => commit(cc => { if (e.target.value) cc.meta.note = e.target.value; else delete cc.meta.note; }, 'note')} /></div>
    ${dv && html`<div class=${'bk-float' + (dv.del ? ' del' : '')} style=${`transform:translate(${dv.x - dv.ox}px,${dv.y - dv.oy}px)`}>
      <${Stack} nodes=${dv.items} list="float" c=${c} depth=${0} ro=${1} /></div>`}
    ${mNode && html`<${BlockMenu} menu=${menu} onClose=${() => setMenu(null)} items=${[['copy', L('复制', 'Duplicate'), () => dup(menu.id)],
        ['edit', 'label' in mNode.s ? L('删除名称', 'Remove label') : L('添加名称', 'Add label'), () => { if ('label' in mNode.s) setStep(menu.id, { label: undefined }); else { setStep(menu.id, { label: '' }); setFocus(menu.id); } }],
        mNode.kids && ['repeat', mNode.fold ? L('展开', 'Expand') : L('折叠', 'Collapse'), () => commit(cc => { const f = at(cc, menu.id); f.node.fold = !f.node.fold; })],
        mk === 'gamepad' && pad.TIMED.has(V.kindOf(mNode.s)) && ['play', mNode.s.async === true ? L('等它做完再往下', 'Wait for it to finish') : L('不等做完（后面的同时开始）', "Don't wait (the rest starts at once)"),
          () => setStep(menu.id, { async: mNode.s.async === true ? undefined : true })],
        ['up', L('上移', 'Move up'), () => shift(menu.id, -1)], ['down', L('下移', 'Move down'), () => shift(menu.id, 1)],
        'hr', ['trash', L('删除', 'Delete'), () => remove(menu.id), 1]]} />`}
    ${pNode && html`<${({ key: KeyPop, stick: StickPop, motion: MotionPop, wave: WavePop, path: PathPop })[pop.type] || PointPop} n=${pNode} c=${c} onClose=${() => setPop(null)} />`}
    ${sheet === 'import' && html`<${Import} onClose=${() => setSheet(null)} onLoad=${d => {
      commit(cc => { const s = stateOf(d); cc.meta.mode = s.meta.mode || 'once'; for (const k of ['kind', 'note', 'fps', 'deadzone']) if (s.meta[k]) cc.meta[k] = s.meta[k]; else delete cc.meta[k]; cc.nodes = s.nodes; });
      setSel(null); setSheet(null); toast(L('已载入，可撤销', 'Loaded. Undo is available')); }} />`}
    ${CATS[sheet] && html`<${Modal} onClose=${() => setSheet(null)}><div class="row"><h2 class="grow" style="margin:0">${CATS[sheet][0]()}</h2>
        <button class="btn sm ghost icon-only" onClick=${() => setSheet(null)}>✕</button></div>
      <p class="dim" style="font-size:13px;margin:6px 0 0">${sel ? L('点一块，加在选中的积木后面', 'Tap a block to add it after the selected one') : L('点一块，加到最后', 'Tap a block to add it at the end')}</p>
      <div class="bk-list">${CATS[sheet][1].map(k => html`<div onClick=${() => { append(k); setSheet(null); }}><${Block} n=${tbNode(k)} c=${c} depth=${0} ro=${1} /></div>`)}</div><//>`}
    ${dlg && dlg.cur && html`<${Conflict} name=${cur.meta.name} theirs=${dlg.theirs} mine=${base.rev} onClose=${() => setDlg(null)}
      onLoad=${() => { open(dlg.cur); setDlg(null); toast(L('已载入设备上的版本', 'Loaded the device version')); }}
      onCopy=${() => { setDlg(null); save(true, src.name || cur.meta.name); }}
      onForce=${() => { const r = dlg.theirs; setDlg(null); save(true, null, r); }} />`}
    ${dlg && dlg.trial && html`<${Countdown} name=${src.name} onClose=${() => setDlg(null)}
      onDone=${() => { setDlg(null); M.player({ cmd: 'run', name: src.name, where: src.where }).catch(e => toast(errText(e), 'err')); }} />`}
  </div>`;
}
