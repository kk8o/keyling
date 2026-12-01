// 网页宏校验与升级和主机 macro.py、播放器同结论（样例 web/test/macro_vectors.json，主机侧见 host/tests/test_macro_web.py）。
// cases：doc 是 v1 时先 upgrade() 再按 v2 校验；upgrade：v1 → v2 逐项对照。跑：cd web && node --test
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { check, upgrade, expandCount, countSteps } from '../src/core/macro-v2.js';

const V = JSON.parse(readFileSync(new URL('./macro_vectors.json', import.meta.url), 'utf8'));

for (const c of V.cases) {
  test(`校验：${c.name}`, () => {
    const doc = c.doc && typeof c.doc === 'object' && c.doc.v === 1 ? upgrade(c.doc) : c.doc;
    const errs = check(doc);
    assert.equal(errs.length === 0, c.ok, JSON.stringify(errs.map(e => ({ kind: e.kind, path: e.path }))));
  });
}

for (const u of V.upgrade || []) {
  test(`升级：${u.name}`, () => {
    const before = JSON.stringify(u.v1);
    assert.deepEqual(upgrade(u.v1), u.v2);
    assert.equal(JSON.stringify(u.v1), before, '不改原文档');
  });
}

test('样例两种都有', () => {
  assert.ok(V.cases.some(c => c.doc && c.doc.v === 1) && V.cases.some(c => c.doc && c.doc.v === 2));
  assert.ok((V.upgrade || []).length > 0);
});

test('步数：展开前 / 展开后', () => {
  const steps = [{ tap: 'A' }, { repeat: 3, steps: [{ tap: 'B' }, { repeat: 2, steps: [{ wait: 1 }] }] }];
  assert.equal(countSteps(steps), 5);
  assert.equal(expandCount(steps), 1 + 3 * (1 + 2));
});
