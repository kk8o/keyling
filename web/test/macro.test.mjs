// 网页宏校验与主机 macro.py 同结论（样例 macro_vectors.json，主机侧见 host/tests/test_macro_web.py）。
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { validate, expandCount, countSteps } from '../src/core/macro-check.js';

const V = JSON.parse(readFileSync(new URL('./macro_vectors.json', import.meta.url), 'utf8'));

for (const c of V.cases) {
  test(`校验：${c.name}`, () => {
    const errs = validate(c.doc);
    assert.equal(errs.length === 0, c.ok, JSON.stringify(errs));
  });
}

test('步数：展开前 / 展开后', () => {
  const steps = [{ key: 'a' }, { repeat: 3, steps: [{ key: 'b' }, { repeat: 2, steps: [{ wait: 1 }] }] }];
  assert.equal(countSteps(steps), 5);
  assert.equal(expandCount(steps), 1 + 3 * (1 + 2));
});
