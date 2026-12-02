// 网页宏校验和主机 macro.py、播放器同结论（样例 web/test/macro_vectors.json，主机侧见 host/tests/test_macro_web.py）。
// 跑：cd web && node --test
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { check, oldStyle, expandCount, countSteps } from '../src/core/macro-format.js';

const V = JSON.parse(readFileSync(new URL('./macro_vectors.json', import.meta.url), 'utf8'));

for (const c of V.cases) {
  test(`校验：${c.name}`, () => {
    const errs = check(c.doc);
    assert.equal(errs.length === 0, c.ok, JSON.stringify(errs.map(e => ({ kind: e.kind, path: e.path }))));
  });
}

test('样例里没有版本字段，旧写法都判错', () => {
  assert.ok(!('upgrade' in V));
  for (const c of V.cases) if (c.doc && typeof c.doc === 'object' && !Array.isArray(c.doc) && oldStyle(c.doc)) assert.equal(c.ok, false, c.name);
  assert.ok(V.cases.some(c => c.doc && 'v' in c.doc));
});

test('步数：展开前 / 展开后', () => {
  const steps = [{ tap: 'A' }, { repeat: 3, steps: [{ tap: 'B' }, { repeat: 2, steps: [{ wait: 1 }] }] }];
  assert.equal(countSteps(steps), 5);
  assert.equal(expandCount(steps), 1 + 3 * (1 + 2));
});
