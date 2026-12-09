// 手柄动作的展开与引擎求值：与主机（hidtl，参考实现）、设备（pad.lua、hid_pad.c）用同一份对照样例。
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { expand, toHex, fromHex, PadSim, PadError } from '../src/core/pad.js';

const load = f => JSON.parse(readFileSync(new URL(f, import.meta.url), 'utf8')).cases;

test('展开：与对照样例逐字节相同，该拒绝的都拒绝', () => {
  const cases = load('./pad_vectors.json');
  assert.ok(cases.length > 60);
  for (const c of cases) {
    const opt = { fps: c.fps, deadzone: c.deadzone, macro: c.macro };
    if (c.error) {
      assert.throws(() => expand(c.actions, opt), PadError, c.name);
      continue;
    }
    const r = expand(c.actions, opt);
    assert.equal(toHex(r.recs), c.hex, c.name);
    assert.equal(r.ms, c.ms, c.name);
    assert.equal(r.until, c.until, c.name);
  }
});

test('引擎求值：与对照样例逐点相同', () => {
  for (const c of load('./pad_eval_vectors.json')) {
    const sim = new PadSim(fromHex(c.hex));
    for (const [t, want] of c.samples) assert.deepEqual(sim.state(t), want, `${c.name} @ ${t}`);
  }
});

test('出错位置：嵌套的同时与重复', () => {
  const at = (actions, opt) => { try { expand(actions, opt); } catch (e) { return e.path; } return null; };
  assert.deepEqual(at([{ btn: 'a' }, { stick: 'left', dir: 'upp' }]), [1]);
  assert.deepEqual(at([{ together: [[{ btn: 'a' }], [{ btn: 'b' }, { flick: 'left' }]] }]), [0, 'together', 1, 1]);
  assert.deepEqual(at([{ repeat: 2, steps: [{ btn: 'zz' }] }], { macro: true }), [0, 'steps', 0]);
  assert.deepEqual(at([{ wait: 'until' }, { btn: 'a' }]), [0]);
  assert.deepEqual(at([{ btn: 'a' }], { fps: 50 }), ['fps']);
});

test('每一步的起止时刻（给编辑器标进度、同时条用）', () => {
  const r = expand([{ stick: 'left', dir: 'up' }, { circle: 'right', turns: 1, dur: 4000, async: true }, { mash: 'a', hz: 2, dur: 1000 },
    { wait: 'until' }]);
  assert.deepEqual(r.spans.get('0'), [0, 0]);
  assert.deepEqual(r.spans.get('1'), [0, 4000]);
  assert.deepEqual(r.spans.get('2'), [0, 1000]);
  assert.deepEqual(r.spans.get('3'), [1000, null]);
  assert.equal(r.until, true);
});
