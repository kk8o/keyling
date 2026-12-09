// 手柄动作 → 时间线记录，以及手柄引擎的求值（docs/pad-actions.md 第 3–5、7、8 节）。
// 规则与主机 host/stick/hidtl.py（from_pad_actions、PadEngine）、设备上的宏播放器 apps/macro/pad.lua 相同：
// 展开对照 web/test/pad_vectors.json 逐字节一致，求值对照 web/test/pad_eval_vectors.json 逐点一致。改这里要三处一起改。
// 网页只用它做校验、估时与预览，不经它发手柄动作。
import { SIN_Q } from './pad-sin.js';

export const OP = { NOP: 0, RELEASE_ALL: 7, DOWN: 11, UP: 12, TRIGGER: 13, STICK_X: 14, STICK: 15, SEG: 16, DATA: 17 };
const HOLD = 0, RAMP = 1, OSC = 2, SMOOTH = 1, DEADZONE = 2;
const DUR_UNTIL = 0xFFFF, DT_MAX = 5000, DUR_MAX_MS = 65534, WAIT_MAX_MS = 600000;
const LANES_MAX = 4, DEPTH_MAX = 4, SEQ_MAX = 16, PTS_MAX = 256, RECORDS_MAX = 8000, REPEAT_MAX = 1000, LABEL_MAX = 24;
export const DEFAULT_TAP = '4f', DEFAULT_FLICK = '6f', DEFAULT_STEP = '2f', MASH_HZ = 15, FPS = [30, 60, 120];
const UNTIL = null;
export const BUTTONS = { dpad_up: 0, dpad_down: 1, dpad_left: 2, dpad_right: 3, start: 4, back: 5, ls: 6, rs: 7, lb: 8, rb: 9,
  guide: 10, a: 12, b: 13, x: 14, y: 15 };
const SIDES = { left: 0, right: 1 }, TRIGGERS = { lt: 0, rt: 1 }, CH = { lt: 16, rt: 17, left: 18, right: 19 };
export const CH_NAMES = Object.fromEntries([...Object.entries(BUTTONS), ...Object.entries(CH)].map(([k, v]) => [v, k]));
const DIAG = 0.7071067811865476;
export const DIR_XY = { right: [1, 0], up_right: [DIAG, DIAG], up: [0, 1], up_left: [-DIAG, DIAG], left: [-1, 0],
  down_left: [-DIAG, -DIAG], down: [0, -1], down_right: [DIAG, -DIAG] };
export const DIR_DEG = { right: 0, up_right: 45, up: 90, up_left: 135, left: 180, down_left: 225, down: 270, down_right: 315 };
export const NUMPAD = { 1: 'down_left', 2: 'down', 3: 'down_right', 4: 'left', 5: null, 6: 'right', 7: 'up_left', 8: 'up', 9: 'up_right' };
export const KINDS = ['btn', 'btn_down', 'btn_up', 'mash', 'trigger', 'stick', 'flick', 'motion', 'circle', 'wave', 'path',
  'neutral', 'wait', 'together'];
export const TIMED = new Set(['btn', 'mash', 'trigger', 'stick', 'flick', 'motion', 'circle', 'wave', 'path']);
const FIELDS = { btn: ['dur'], mash: ['hz', 'dur'], trigger: ['value', 'dur', 'ease'], stick: ['dir', 'r', 'x', 'y', 'dur', 'ease'],
  flick: ['dir', 'r', 'x', 'y', 'dur'], motion: ['seq', 'step', 'hit', 'r'], circle: ['from', 'turns', 'cw', 'dur', 'r', 'period'],
  wave: ['period', 'dur', 'x', 'y', 'c', 'a', 'f', 'phase', 'fade'], path: ['pts'] };
const KEYBOARD = new Set(['tap', 'down', 'up', 'text', 'media', 'moveto', 'move', 'click', 'press', 'release', 'wheel', 'hwheel']);
const DEADZONE_RAW = [7849, 8689];

/** 写法不对：path 是出错位置（步骤下标，'together' + 第几条轨，'steps'），zh / en 两种说法 */
export class PadError extends Error {
  constructor(zh, en, path = []) { super(zh); this.zh = zh; this.en = en || zh; this.path = path; }
}
const fail = (zh, en) => { throw new PadError(zh, en); };
const floor = Math.floor;
const isNum = v => typeof v === 'number' && v === v;
const num = (v, lo, hi, name) => (isNum(v) && v >= lo && v <= hi ? v : fail(`${name} 要是 ${lo}–${hi} 的数`, `${name} must be a number from ${lo} to ${hi}`));
const whole = v => (isNum(v) && v === floor(v) ? v : null);
const isObj = v => v !== null && typeof v === 'object' && !Array.isArray(v);
const has = (o, k) => o[k] !== undefined;
export const stickRaw = v => (v >= 0 ? floor(v * 32767 + 0.5) : floor(v * 32768 + 0.5));

/** 时长 → 拍（1/3 毫秒）：数字是毫秒，"Nf" 是帧 */
export function durBeats(v, fps = 60, name = 'dur') {
  const bad = () => fail(`${name} 写毫秒数，或 "2f" 这样的帧数`, `${name} must be milliseconds or frames like "2f"`);
  if (typeof v === 'string') {
    const s = v.trim().toLowerCase();
    const frames = s.endsWith('f') && s.length > 1 && /^[-+]?(\d+\.?\d*|\.\d+)(e[-+]?\d+)?$/.test(s.slice(0, -1)) ? Number(s.slice(0, -1)) : NaN;
    if (frames !== frames) bad();
    if (frames < 0 || frames > 36000) fail(`${name} 的帧数超出 0–36000`, `${name} frames out of 0–36000`);
    return floor(frames * floor(3000 / fps) + 0.5);
  }
  if (!isNum(v) || v < 0) bad();
  return floor(v * 3 + 0.5);
}
export const beatsMs = t => floor((2 * t + 3) / 6);

const rec = (dt, op, a = 0, b = 0, c = 0) => [dt, op, a, b & 0xFF, c & 0xFF];
function btn(name) {
  const bit = typeof name === 'string' ? BUTTONS[name.toLowerCase()] : undefined;
  if (bit === undefined) fail(`没有手柄键 ${name}`, `No gamepad button ${name}`);
  return bit;
}
function padStick(side, x, y) {
  const xu = x & 0xFFFF, yu = y & 0xFFFF;
  return [rec(0, OP.STICK_X, side, xu & 0xFF, xu >> 8), rec(0, OP.STICK, side, yu & 0xFF, yu >> 8)];
}
function padSeg(ch, curve, data, flags = 0) {
  return [rec(0, OP.SEG, ch, curve + 16 * flags, data.length), ...data.map(([p, q]) => rec(0, OP.DATA, p & 0xFF, (p & 0xFFFF) >> 8, q & 0xFF))];
}
const padRamp = (ch, x, y, ms, smooth, dz) => padSeg(ch, RAMP, [[x, 0], [y, 0], [ms, 0]], (smooth ? SMOOTH : 0) | (dz ? DEADZONE : 0));
const oscStick = (ch, period, ms, x, y, f0, f1, dz) => padSeg(ch, OSC, [[period, 0], [ms, 0], [x[0], x[2]], [x[1], 255 - f0],
  [x[3], 255 - f1], [y[0], y[2]], [y[1], 0], [y[3], 0]], dz ? DEADZONE : 0);

function xy(a) {
  const hasDir = has(a, 'dir'), hasXY = has(a, 'x') || has(a, 'y');
  if (hasDir === hasXY) fail('方向写 "dir"（加力度 "r"），或者写 "x"、"y"，二选一', 'Give a direction as "dir" (with strength "r") or as "x" and "y", not both');
  if (hasDir) {
    const u = typeof a.dir === 'string' ? DIR_XY[a.dir.toLowerCase()] : undefined;
    if (!u) fail(`没有方向 ${a.dir}`, `No direction ${a.dir}`);
    const r = num(has(a, 'r') ? a.r : 1, 0, 1, 'r');
    return [u[0] * r, u[1] * r];
  }
  if (has(a, 'r')) fail('"r" 只和 "dir" 一起用', '"r" goes with "dir" only');
  return [num(a.x, -1, 1, 'x'), num(a.y, -1, 1, 'y')];
}

/** 一个动作 → [时长（拍，null = 一直）, emit(t) → [[开始时刻, 记录…], …]] */
function leaf(P, k, v, a) {
  let smooth = false;
  if (typeof v === 'string' && !['btn', 'btn_down', 'btn_up', 'mash'].includes(k)) v = v.toLowerCase();
  if (has(a, 'ease')) {
    if (a.ease !== 'linear' && a.ease !== 'smooth') fail('ease 只认 "linear" / "smooth"', 'ease must be "linear" or "smooth"');
    smooth = a.ease === 'smooth';
  }
  const dur = (key, dflt, lo = 0, untilOk = false) => {
    const x = has(a, key) ? a[key] : dflt;
    if (x === undefined || x === null) fail(`要写 "${key}"（多久）`, `"${key}" (how long) is required`);
    if (x === 'until') {
      if (!untilOk) fail(`"${key}" 不能写 "until"`, `"${key}" can't be "until"`);
      return UNTIL;
    }
    const b = durBeats(x, P.fps, key), ms = beatsMs(b);
    if (ms < lo || ms > DUR_MAX_MS) fail(`${key} 要在 ${lo}–${DUR_MAX_MS} 毫秒之间`, `${key} must be ${lo}–${DUR_MAX_MS} ms`);
    return b;
  };
  const holdStick = (side, x, y) => (P.dz ? padSeg(CH[side], HOLD, [[stickRaw(x), 0], [stickRaw(y), 0]], DEADZONE)
    : padStick(SIDES[side], stickRaw(x), stickRaw(y)));
  if (k === 'btn') {
    const bit = btn(v), d = dur('dur', DEFAULT_TAP);
    return [d, t => [[t, [rec(0, OP.DOWN, bit)]], [t + d, [rec(0, OP.UP, bit)]]]];
  }
  if (k === 'btn_down' || k === 'btn_up') {
    const r = rec(0, k === 'btn_down' ? OP.DOWN : OP.UP, btn(v));
    return [0, t => [[t, [r]]]];
  }
  if (k === 'mash') {
    const bit = btn(v), hz = num(has(a, 'hz') ? a.hz : MASH_HZ, 1, P.fps / 2, 'hz');
    const d = dur('dur', undefined, 1, true);
    const recs = padSeg(bit, OSC, [[floor(1000 / hz + 0.5), 0], [d === UNTIL ? DUR_UNTIL : beatsMs(d), 0]]);
    return [d, t => [[t, recs]]];
  }
  if (k === 'trigger') {
    if (!(v in TRIGGERS)) fail(`没有扳机 ${v}，可选：lt、rt`, `No trigger ${v}; use lt or rt`);
    const val = floor(num(a.value, 0, 1, 'value') * 255 + 0.5), d = dur('dur', 0);
    const recs = beatsMs(d) ? padRamp(CH[v], val, 0, beatsMs(d), smooth, false) : [rec(0, OP.TRIGGER, TRIGGERS[v], val)];
    return [d, t => [[t, recs]]];
  }
  if (['stick', 'flick', 'motion', 'circle'].includes(k) && !(typeof v === 'string' && v in SIDES)) {
    fail(`没有摇杆 ${v}，可选：left、right`, `No stick ${v}; use left or right`);
  }
  if (k === 'stick') {
    const [x, y] = xy(a), d = dur('dur', 0);
    const recs = beatsMs(d) ? padRamp(CH[v], stickRaw(x), stickRaw(y), beatsMs(d), smooth, P.dz) : holdStick(v, x, y);
    return [d, t => [[t, recs]]];
  }
  if (k === 'flick') {
    const [x, y] = xy(a), d = dur('dur', DEFAULT_FLICK);
    const go = holdStick(v, x, y), back = holdStick(v, 0, 0);
    return [d, t => [[t, go], [t + d, back]]];
  }
  if (k === 'motion') {
    const seq = a.seq;
    if (typeof seq !== 'string' || seq.length < 1 || seq.length > SEQ_MAX || [...seq].some(c => !(c in NUMPAD))) {
      fail(`seq 写 1–${SEQ_MAX} 个数字键盘方向（1–9，5 是中），如 "236"`, `seq must be 1–${SEQ_MAX} numpad directions (1–9, 5 is neutral), e.g. "236"`);
    }
    const r = num(has(a, 'r') ? a.r : 1, 0, 1, 'r'), step = dur('step', DEFAULT_STEP, 1);
    const holds = [...seq].map(c => { const u = NUMPAD[c] ? DIR_XY[NUMPAD[c]] : [0, 0]; return holdStick(v, u[0] * r, u[1] * r); });
    const back = holdStick(v, 0, 0), n = seq.length;
    const bit = has(a, 'hit') ? btn(a.hit) : null, tap = durBeats(DEFAULT_TAP, P.fps);
    const d = bit !== null ? Math.max(n * step, (n - 1) * step + tap) : n * step;
    return [d, t => {
      const out = holds.map((h, i) => [t + i * step, h]);
      if (bit !== null) out.push([t + (n - 1) * step, [rec(0, OP.DOWN, bit)]]);
      out.push([t + n * step, back]);
      if (bit !== null) out.push([t + (n - 1) * step + tap, [rec(0, OP.UP, bit)]]);
      return out;
    }];
  }
  if (k === 'circle') {
    const frm = has(a, 'from') ? a.from : 'right';
    let deg;
    if (typeof frm === 'string') {
      deg = DIR_DEG[frm.toLowerCase()];
      if (deg === undefined) fail(`没有方向 ${frm}`, `No direction ${frm}`);
    } else deg = num(frm, -360, 360, 'from');
    const cw = has(a, 'cw') ? a.cw : true;
    if (typeof cw !== 'boolean') fail('cw 要是 true / false', 'cw must be true or false');
    const amp = stickRaw(num(has(a, 'r') ? a.r : 1, 0, 1, 'r')), d = dur('dur', undefined, 1, true);
    let ms, period;
    if (d === UNTIL) {
      if (has(a, 'turns') || !has(a, 'period')) fail('dur 是 "until" 时写 "period"（一圈多久），不写 turns', 'With dur "until", give "period" (time per turn) instead of turns');
      ms = DUR_UNTIL; period = beatsMs(durBeats(a.period, P.fps, 'period'));
    } else {
      if (has(a, 'period')) fail('"period" 只和 dur "until" 一起用；有具体时长时写 turns', '"period" goes with dur "until" only; with a duration give turns');
      ms = beatsMs(d); period = floor(ms / num(has(a, 'turns') ? a.turns : 1, 0.125, 20, 'turns') + 0.5);
    }
    if (period < 2 || period > 65535) fail(`转一圈要 2–65535 毫秒，现在是 ${period}`, `One turn must take 2–65535 ms, got ${period}`);
    const ph = floor((((deg % 360) + 360) % 360) / 360 * 65536 + 0.5) & 0xFFFF, f = cw ? -1 : 1;
    const recs = oscStick(CH[v], period, ms, [0, amp, f, (ph + 16384) & 0xFFFF], [0, amp, f, ph], 255, 255, P.dz);
    return [d, t => [[t, recs]]];
  }
  if (k === 'wave') {
    const stick = typeof v === 'string' && v in SIDES;
    if (!stick && !(typeof v === 'string' && v in TRIGGERS)) fail(`没有通道 ${v}，可选：left、right、lt、rt`, `No channel ${v}; use left, right, lt or rt`);
    const period = has(a, 'period') ? beatsMs(durBeats(a.period, P.fps, 'period')) : null;
    if (period === null || period < 2 || period > 65535) fail('要写 "period"（一个周期多久，2–65535 毫秒）', '"period" (2–65535 ms) is required');
    const d = dur('dur', undefined, 1, true), ms = d === UNTIL ? DUR_UNTIL : beatsMs(d);
    const fade = has(a, 'fade') ? a.fade : [1, 1];
    if (!Array.isArray(fade) || fade.length !== 2) fail('fade 写 [起, 止]，各 0–1', 'fade must be [start, end], each 0–1');
    const f0 = floor(num(fade[0], 0, 1, 'fade') * 255 + 0.5), f1 = floor(num(fade[1], 0, 1, 'fade') * 255 + 0.5);
    const comp = (o, isStick) => {
      if (o === undefined) return [0, 0, 0, 0];
      const bad = () => fail('分量只有 "c" 中心、"a" 幅度、"f" 倍频、"phase" 相位', 'A component has only "c", "a", "f" and "phase"');
      if (!isObj(o) || Object.keys(o).some(key => !['c', 'a', 'f', 'phase'].includes(key))) bad();
      const fq = whole(has(o, 'f') ? o.f : 1);
      if (fq === null || fq < -8 || fq > 8) fail('f 要是 −8–8 的整数', 'f must be an integer from −8 to 8');
      const p0 = num(has(o, 'phase') ? o.phase : 0, -360, 360, 'phase');
      const ph = floor((((p0 % 360) + 360) % 360) / 360 * 65536 + 0.5) & 0xFFFF;
      return isStick ? [stickRaw(num(has(o, 'c') ? o.c : 0, -1, 1, 'c')), stickRaw(num(has(o, 'a') ? o.a : 1, 0, 1, 'a')), fq, ph]
        : [floor(num(has(o, 'c') ? o.c : 0, 0, 1, 'c') * 255 + 0.5), floor(num(has(o, 'a') ? o.a : 1, 0, 1, 'a') * 255 + 0.5), fq, ph];
    };
    let recs;
    if (stick) {
      if (['c', 'a', 'f', 'phase'].some(key => has(a, key))) fail('摇杆的摆动写 "x"、"y" 两个分量', 'A stick wave takes "x" and "y" components');
      if (!has(a, 'x') && !has(a, 'y')) fail('至少写 "x" 或 "y" 一个分量', 'Give at least an "x" or a "y" component');
      recs = oscStick(CH[v], period, ms, comp(a.x, true), comp(a.y, true), f0, f1, P.dz);
    } else {
      if (has(a, 'x') || has(a, 'y')) fail('扳机的摆动直接写 "c" "a" "f" "phase"', 'A trigger wave takes "c", "a", "f" and "phase" directly');
      const o = {};
      for (const key of ['c', 'a', 'f', 'phase']) if (has(a, key)) o[key] = a[key];
      const c = comp(o, false);
      recs = padSeg(CH[v], OSC, [[period, 0], [ms, 0], [c[0], c[2]], [c[1], 255 - f0], [c[3], 255 - f1]]);
    }
    return [d, t => [[t, recs]]];
  }
  if (k === 'path') {
    const trig = typeof v === 'string' && v in TRIGGERS;
    if (!trig && !(typeof v === 'string' && v in SIDES)) fail(`没有通道 ${v}，可选：left、right、lt、rt`, `No channel ${v}; use left, right, lt or rt`);
    const pts = a.pts, width = trig ? 2 : 3;
    if (!Array.isArray(pts) || pts.length < 2 || pts.length > PTS_MAX) fail(`pts 要 2–${PTS_MAX} 个点`, `pts needs 2–${PTS_MAX} points`);
    let prev = -1;
    const vals = [], times = [];
    pts.forEach((pt, j) => {
      if (!Array.isArray(pt) || pt.length !== width) fail(`pts 第 ${j + 1} 个点要是 ${trig ? '[时刻, 值]' : '[时刻, x, y]'}`, `Point ${j + 1} must be ${trig ? '[time, value]' : '[time, x, y]'}`);
      const tm = whole(pt[0]);
      if (tm === null || tm < 0) fail(`pts 第 ${j + 1} 个点的时刻要是不小于 0 的整数毫秒`, `Point ${j + 1}: time must be a whole number of ms, 0 or more`);
      if ((j === 0 && tm !== 0) || tm <= prev || tm - Math.max(prev, 0) > 65535) {
        fail(`pts 的时刻从 0 起、严格递增、相邻不超过 65535 毫秒（第 ${j + 1} 个点）`, `Point times start at 0, strictly increase, and are at most 65535 ms apart (point ${j + 1})`);
      }
      prev = tm; times.push(tm);
      vals.push(trig ? [floor(num(pt[1], 0, 1, '值') * 255 + 0.5), 0] : [stickRaw(num(pt[1], -1, 1, 'x')), stickRaw(num(pt[2], -1, 1, 'y'))]);
    });
    const first = trig ? [rec(0, OP.TRIGGER, TRIGGERS[v], vals[0][0])]
      : P.dz ? padSeg(CH[v], HOLD, [[vals[0][0], 0], [vals[0][1], 0]], DEADZONE) : padStick(SIDES[v], vals[0][0], vals[0][1]);
    const ramps = vals.slice(1).map((p, j) => padRamp(CH[v], p[0], p[1], times[j + 1] - times[j], false, P.dz && !trig));
    return [times[times.length - 1] * 3, t => [[t, first], ...ramps.map((r, j) => [t + times[j] * 3, r])]];   // 每段从上一个点的时刻开始
  }
  if (k === 'neutral') {
    if (v !== true) fail('neutral 只能是 true', 'neutral must be true');
    return [0, t => [[t, [rec(0, OP.RELEASE_ALL)]]]];
  }
  if (v === 'until') return [UNTIL, () => []];
  const b = durBeats(v, P.fps, 'wait');
  if (beatsMs(b) > WAIT_MAX_MS) fail(`wait 最长 ${WAIT_MAX_MS} 毫秒`, `wait is at most ${WAIT_MAX_MS} ms`);
  return [b, () => []];
}

function nodeDur(n) {
  if (n.k === 'leaf') return n.d;
  if (n.k === 'par') {
    let m = 0;
    for (const lane of n.lanes) { const d = seqDur(lane); if (d === UNTIL) return UNTIL; if (d > m) m = d; }
    return m;
  }
  const d = seqDur(n.body);
  return d === UNTIL ? UNTIL : d * n.n;
}
function seqDur(seq) {
  let total = 0;
  for (const n of seq) { const d = nodeDur(n); if (d === UNTIL) return UNTIL; total += d; }
  return total;
}

/** 一串动作 → 节点（async 已改写成「同时」）。节点带 path（原文里的位置），给编辑器标进度与状态用 */
function parseSeq(steps, P, depth, base) {
  if (!Array.isArray(steps)) throw new PadError('要是列表', 'Must be a list', base);
  let nodes = [];
  steps.forEach((a0, i) => {
    const path = [...base, i];
    try {
      if (++P.n > 2000) fail('动作太多（最多 2000 个，含嵌套的）', 'Too many actions (2000 at most, nested ones included)');
      if (!isObj(a0)) fail('要是对象', 'Must be an object');
      const a = { ...a0 };
      if (P.macro) {
        const label = a.label;
        delete a.label;
        if (label !== undefined && (typeof label !== 'string' || new TextEncoder().encode(label).length > LABEL_MAX)) {
          fail(`label 要是不超过 ${LABEL_MAX} 字节的文字`, `label must be text of at most ${LABEL_MAX} bytes`);
        }
      }
      for (const key of Object.keys(a)) if (a[key] === undefined) delete a[key];
      const isAsync = has(a, 'async') ? a.async : false;
      delete a.async;
      if (typeof isAsync !== 'boolean') fail('async 要是 true / false', 'async must be true or false');
      if (P.macro && has(a, 'repeat')) {
        const extra = Object.keys(a).filter(key => key !== 'repeat' && key !== 'steps');
        if (extra.length) fail(`repeat 没有字段 ${extra[0]}`, `repeat has no field ${extra[0]}`);
        const n = whole(a.repeat);
        if (n === null || n < 1 || n > REPEAT_MAX) fail(`repeat 要是 1–${REPEAT_MAX} 的整数`, `repeat must be an integer from 1 to ${REPEAT_MAX}`);
        if (depth >= DEPTH_MAX) fail(`嵌套最多 ${DEPTH_MAX} 层`, `Nesting is at most ${DEPTH_MAX} deep`);
        if (isAsync) fail('repeat 不能带 async：把它放进「同时」的一条轨里', "repeat can't be async: put it in a lane of together");
        const body = parseSeq(a.steps, P, depth + 1, [...path, 'steps']);
        if (!body.length) fail('repeat 里面要有动作', 'repeat needs actions inside');
        if (seqDur(body) === UNTIL && n > 1) fail('里面有 "until"（一直做下去）的不能重复', 'Can\'t repeat something that runs "until"');
        nodes.push({ k: 'rep', n, body, path });
        return;
      }
      const kinds = KINDS.filter(key => has(a, key));
      if (kinds.length !== 1) {
        const kb = Object.keys(a).find(key => KEYBOARD.has(key));
        if (P.macro && !kinds.length && kb) fail(`手柄宏里不能有键盘鼠标步骤 ${kb}（键盘宏不写 kind）`, `A gamepad macro can't contain the keyboard or mouse step ${kb}`);
        fail(`要有且只有一种写法：${KINDS.join(' / ')}`, `Exactly one of: ${KINDS.join(' / ')}`);
      }
      const k = kinds[0], v = a[k];
      const extra = Object.keys(a).find(key => key !== k && !(FIELDS[k] || []).includes(key));
      if (extra) fail(`${k} 没有字段 ${extra}`, `${k} has no field ${extra}`);
      if (k === 'together') {
        if (isAsync) fail('together 不能带 async', "together can't be async");
        if (!Array.isArray(v) || v.length < 2 || v.length > LANES_MAX) fail(`together 要 2–${LANES_MAX} 条轨，每条是一串动作`, `together needs 2–${LANES_MAX} lanes, each a list of actions`);
        if (depth >= DEPTH_MAX) fail(`嵌套最多 ${DEPTH_MAX} 层`, `Nesting is at most ${DEPTH_MAX} deep`);
        nodes.push({ k: 'par', lanes: v.map((lane, j) => parseSeq(lane, P, depth + 1, [...path, 'together', j])), path });
        return;
      }
      const [d, emit] = leaf(P, k, v, a);
      if (isAsync && (!TIMED.has(k) || d === 0)) fail('这个动作不花时间，不用写 async', "This action takes no time, so it doesn't need async");
      nodes.push({ k: 'leaf', d, emit, async: isAsync, path, kind: k });
    } catch (e) {
      if (e instanceof PadError && !e.path.length) e.path = path;
      throw e;
    }
  });
  for (let i = nodes.length - 1; i >= 0; i--) {   // async：它和后面剩下的同时做（从后往前改写）
    const n = nodes[i];
    if (n.k === 'leaf' && n.async) {
      n.async = false;
      const rest = nodes.slice(i + 1);
      nodes = [...nodes.slice(0, i), rest.length ? { k: 'par', lanes: [[n], rest], path: n.path, sugar: true } : n];
    }
  }
  nodes.slice(0, -1).forEach(n => {
    if (nodeDur(n) === UNTIL) throw new PadError('这一步是 "until"（一直做下去），它只能是这一串的最后一步', 'This step runs "until"; it must be the last one in its list', n.path);
  });
  return nodes;
}

function finiteEnd(seq, t) {
  let e = t;
  for (const n of seq) {
    if (n.k === 'leaf') {
      if (n.d === UNTIL) return e;
      t += n.d;
    } else if (n.k === 'par') {
      for (const lane of n.lanes) e = Math.max(e, finiteEnd(lane, t));
      const d = nodeDur(n);
      if (d === UNTIL) return e;
      t += d;
    } else {
      const body = seqDur(n.body);
      if (body === UNTIL) return Math.max(e, finiteEnd(n.body, t));
      t += body * n.n;
    }
    e = Math.max(e, t);
  }
  return e;
}

/** out：[[时刻, 记录…]…]；spans：每个步骤（按 path）第一次出现的 [开始, 结束（null = 一直）]，给编辑器用 */
function emitSeq(seq, t, out, spans) {
  for (const n of seq) {
    const d = nodeDur(n);
    const key = n.path.join('.');
    if (spans && !n.sugar && !spans.has(key)) spans.set(key, [t, d === UNTIL ? null : t + d]);
    if (n.k === 'leaf') {
      out.push(...n.emit(t));
      if (d === UNTIL) return;
      t += d;
    } else if (n.k === 'par') {
      for (const lane of n.lanes) emitSeq(lane, t, out, spans);
      if (d === UNTIL) return;
      t += d;
    } else {
      const body = seqDur(n.body);
      for (let i = 0; i < n.n; i++) {
        emitSeq(n.body, t, out, i ? null : spans);
        if (body === UNTIL) return;
        t += body;
      }
    }
    if (out.length > RECORDS_MAX) fail(`展开后太长（超过 ${RECORDS_MAX} 条记录）：减少 repeat 的次数`, `Too long once expanded (over ${RECORDS_MAX} records): lower the repeat count`);
  }
}

/**
 * 手柄动作 → 记录。成功返回 { recs: [[dt, op, a, b, c]…]（b、c 为 0–255）, ms, until, count, spans: Map(path → [开始, 结束] 毫秒) }；
 * 写法不对抛 PadError（path、zh、en）
 */
export function expand(actions, opt = {}) {
  const fps = opt.fps === undefined ? 60 : opt.fps, dzName = opt.deadzone === undefined ? 'none' : opt.deadzone;
  if (!FPS.includes(fps)) throw new PadError('fps 只认 30 / 60 / 120', 'fps must be 30, 60 or 120', ['fps']);
  if (dzName !== 'none' && dzName !== 'xinput') throw new PadError('deadzone 只认 "none" / "xinput"', 'deadzone must be "none" or "xinput"', ['deadzone']);
  const P = { fps, dz: dzName === 'xinput', macro: !!opt.macro, n: 0 };
  const seq = parseSeq(actions, P, 0, []);
  const emits = [], spans = new Map();
  emitSeq(seq, 0, emits, spans);
  const total = finiteEnd(seq, 0);
  const order = emits.map((_, i) => i).sort((x, y) => beatsMs(emits[x][0]) - beatsMs(emits[y][0]) || x - y);
  const recs = [];
  let last = 0;
  for (const i of order) {
    const t = beatsMs(emits[i][0]), g = emits[i][1];
    let gap = t - last;
    last = t;
    while (gap > DT_MAX) { recs.push(rec(DT_MAX, OP.NOP)); gap -= DT_MAX; }
    recs.push([gap, ...g[0].slice(1)], ...g.slice(1));
  }
  let tail = beatsMs(total) - last;
  while (tail > 0) { const n = Math.min(tail, DT_MAX); recs.push(rec(n, OP.NOP)); tail -= n; }
  if (recs.length > RECORDS_MAX) fail(`展开后太长（超过 ${RECORDS_MAX} 条记录）`, `Too long once expanded (over ${RECORDS_MAX} records)`);
  for (const [k, [a, b]] of spans) spans.set(k, [beatsMs(a), b === null ? null : beatsMs(b)]);
  return { recs, ms: beatsMs(total), until: seqDur(seq) === UNTIL, count: P.n, spans };
}

/** 记录 → 十六进制（对照样例用） */
export const toHex = recs => recs.map(([dt, op, a, b, c]) => [dt & 0xFF, dt >> 8, op, a, b, c].map(x => x.toString(16).padStart(2, '0')).join('')).join('');
export function fromHex(hex) {
  const out = [];
  for (let i = 0; i < hex.length; i += 12) {
    const b = [0, 2, 4, 6, 8, 10].map(j => parseInt(hex.slice(i + j, i + j + 2), 16));
    out.push([b[0] | b[1] << 8, b[2], b[3], b[4], b[5]]);
  }
  return out;
}

// ---- 引擎（同固件 components/stick_hid/hid_pad.c；全整数，中间值不超过 2^53） ----
const fdiv = (n, d) => floor(n / d);
const rnd = (n, d) => floor((2 * n + d) / (2 * d));
const clamp = (v, lo, hi) => (v < lo ? lo : v > hi ? hi : v);
const s16 = v => { v &= 0xFFFF; return v > 0x7FFF ? v - 0x10000 : v; };
const s8 = v => { v &= 0xFF; return v > 0x7F ? v - 0x100 : v; };
const isButton = ch => ch < 16, isStick = ch => ch >= 18;
function sin16(idx) {
  const i = (idx & 0xFFFF) >> 4, j = i & 1023;
  return [SIN_Q[j], SIN_Q[1024 - j], -SIN_Q[j], -SIN_Q[1024 - j]][i >> 10];
}
function isqrt(n) {   // 向下取整的平方根（n < 2^53）
  let x = floor(Math.sqrt(n));
  while (x * x > n) x--;
  while ((x + 1) * (x + 1) <= n) x++;
  return x;
}

export class PadEngine {
  constructor() { this.reset(); this.sentButtons = 0; }

  reset() {
    this.seg = Array(20).fill(null);
    this.flags = Array(20).fill(0);
    this.val = Array.from({ length: 20 }, () => [0, 0]);
    this.toggles = Array(16).fill(0);
  }

  setButton(bit, v) {
    if (this.val[bit][0] !== v) { this.val[bit][0] = v; if (this.toggles[bit] < 2) this.toggles[bit]++; }
  }

  set(ch, k, v) {
    if (isButton(ch)) this.setButton(ch, v ? 1 : 0);
    else if (isStick(ch)) this.val[ch][k] = clamp(v, -32768, 32767);
    else this.val[ch][0] = clamp(v, 0, 255);
  }

  evalCh(ch, t) {
    const s = this.seg[ch];
    if (!s) return;
    let e = Math.max(0, t - s.t0);
    const n = isStick(ch) ? 2 : 1;
    if (s.curve === RAMP) {
      const d = s.dur * 1000;
      if (e >= d) { for (let k = 0; k < n; k++) this.set(ch, k, s.to[k]); this.seg[ch] = null; return; }
      let sq = fdiv(e * 32768, d);
      if (this.flags[ch] & SMOOTH) sq = fdiv(fdiv(sq * sq, 32768) * (98304 - 2 * sq), 32768);
      for (let k = 0; k < n; k++) this.set(ch, k, s.from[k] + rnd((s.to[k] - s.from[k]) * sq, 32768));
      return;
    }
    const until = s.dur === DUR_UNTIL, d = s.dur * 1000, period = s.period * 1000;
    const done = !until && e >= d;
    if (done) e = d;
    const em = e % period;
    if (isButton(ch)) this.setButton(ch, !done && em * 256 < s.duty * period ? 1 : 0);
    else {
      const g = until ? fdiv(s.fade0 * 4096, 255)
        : fdiv((s.fade0 * (s.dur - fdiv(e, 1000)) + s.fade1 * fdiv(e, 1000)) * 4096, 255 * s.dur);
      for (let k = 0; k < n; k++) {
        const turn = fdiv(s.f[k] * em * 65536, period);
        const idx = (((turn + s.ph[k]) % 65536) + 65536) % 65536;
        // a × sin × g 最大约 4.4e12，在 2^53 以内
        this.set(ch, k, s.c[k] + rnd(s.a[k] * sin16(idx) * g, 32767 * 4096));
      }
    }
    if (done) this.seg[ch] = null;
  }

  eval(t) { for (let ch = 0; ch < 20; ch++) this.evalCh(ch, t); }

  applySeg(ch, cf, p, q, t) {
    const curve = cf & 0x0F, stick = isStick(ch);
    this.seg[ch] = null;
    this.flags[ch] = cf >> 4;
    if (curve === HOLD) {
      if (stick) this.val[ch] = [s16(p[0]), s16(p[1])];
      else this.set(ch, 0, p[0]);
      return;
    }
    if (curve === RAMP) {
      this.seg[ch] = { curve, t0: t, dur: p[2], from: [...this.val[ch]], to: [stick ? s16(p[0]) : p[0], stick ? s16(p[1]) : 0] };
      return;
    }
    const s = { curve, t0: t, period: p[0], duty: q[0] || 128, dur: p[1], c: [0, 0], a: [0, 0], f: [0, 0], ph: [0, 0], fade0: 255, fade1: 255 };
    if (!isButton(ch)) {
      s.c[0] = stick ? s16(p[2]) : p[2]; s.f[0] = s8(q[2]); s.a[0] = p[3]; s.fade0 = 255 - q[3]; s.ph[0] = p[4]; s.fade1 = 255 - q[4];
      if (stick) { s.c[1] = s16(p[5]); s.f[1] = s8(q[5]); s.a[1] = p[6]; s.ph[1] = p[7]; }
    }
    this.seg[ch] = s;
    this.evalCh(ch, t);
  }

  take(ch) { this.seg[ch] = null; this.flags[ch] = 0; }

  /** 按当前值出一份报告：[buttons, lt, rt, lx, ly, rx, ry]（映射死区；补上两份报告之间的按下又松开） */
  report() {
    let buttons = 0;
    for (let b = 0; b < 16; b++) {
      let v = this.val[b][0] ? 1 : 0;
      if (this.toggles[b] >= 2 && v === ((this.sentButtons >> b) & 1)) v = 1 - v;
      buttons |= v << b;
    }
    const out = [buttons, this.val[16][0], this.val[17][0]];
    for (let side = 0; side < 2; side++) {
      let [x, y] = this.val[18 + side];
      if ((this.flags[18 + side] & DEADZONE) && (x || y)) {
        const m = isqrt(x * x + y * y);
        const mm = Math.min(32767, DEADZONE_RAW[side] + fdiv(m * (32767 - DEADZONE_RAW[side]), 32767));
        x = clamp(rnd(x * mm, m), -32768, 32767);
        y = clamp(rnd(y * mm, m), -32768, 32767);
      }
      out.push(x, y);
    }
    return out;
  }

  sent(rep) {
    this.sentButtons = rep[0];
    for (let b = 0; b < 16; b++) this.toggles[b] = ((rep[0] >> b) & 1) === (this.val[b][0] ? 1 : 0) ? 0 : 1;
  }

  /** 在变化的通道：[{ ch, curve, left }]（left 毫秒，null = 一直） */
  segs(t) {
    const out = [];
    this.seg.forEach((s, ch) => {
      if (s) out.push({ ch: CH_NAMES[ch], curve: s.curve === RAMP ? 'ramp' : 'osc', left: s.curve === OSC && s.dur === DUR_UNTIL ? null : Math.max(0, floor((s.t0 + s.dur * 1000 - t) / 1000)) });
    });
    return out;
  }
}

/** 照设备的做法执行一串记录：state(t 微秒) 给出 t 时刻电脑读到的状态（要按时间往后读） */
export class PadSim {
  constructor(recs = []) {
    this.eng = new PadEngine();
    this.pending = [];
    this.x = {};
    let t = 0;
    for (let i = 0; i < recs.length; i++) {
      const r = recs[i];
      t += r[0] * 1000;
      const group = [r];
      if (r[1] === OP.SEG) { group.push(...recs.slice(i + 1, i + 1 + r[4])); i += r[4]; }
      this.pending.push([t, group]);
    }
  }

  apply(group, t) {
    const r = group[0], e = this.eng, stickVal = x => s16(x[3] | x[4] << 8);
    e.eval(t);
    if (r[1] === OP.DOWN || r[1] === OP.UP) { e.take(r[2]); e.setButton(r[2], r[1] === OP.DOWN ? 1 : 0); }
    else if (r[1] === OP.TRIGGER) { e.take(16 + r[2]); e.val[16 + r[2]][0] = r[3]; }
    else if (r[1] === OP.STICK_X) this.x[r[2]] = stickVal(r);
    else if (r[1] === OP.STICK) {
      e.take(18 + r[2]);
      if (r[2] in this.x) { e.val[18 + r[2]][0] = this.x[r[2]]; delete this.x[r[2]]; }
      e.val[18 + r[2]][1] = stickVal(r);
    } else if (r[1] === OP.SEG) e.applySeg(r[2], r[3], group.slice(1).map(d => d[2] | d[3] << 8), group.slice(1).map(d => d[4]), t);
    else if (r[1] === OP.RELEASE_ALL) { e.reset(); this.x = {}; }
  }

  state(t) {
    while (this.pending.length && this.pending[0][0] <= t) { const [at, g] = this.pending.shift(); this.apply(g, at); }
    this.eng.eval(t);
    const rep = this.eng.report();
    this.eng.sent(rep);
    return rep;
  }
}
