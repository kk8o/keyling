// 宏 JSON（web/spec/macro.schema.json）与 src/core/macro-format.js：示例、与 HID 接口同名同义、不认识的写法、宏名。样例对照在 macro.test.mjs。跑：cd web && node --test
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { validate } from '../src/core/schema.js';
import { oldStyle, check, ruleErrors, kindOf, make, KINDS, extFields, expandCount, estimateMs, nameError, PAD_KINDS } from '../src/core/macro-format.js';

const read = p => JSON.parse(readFileSync(new URL(p, import.meta.url), 'utf8'));
const D = read('../spec/macro.schema.json');
const SPEC = read('../spec/openapi.json');
const HID = { $ref: '#/components/schemas/HidAction' };
const flat = steps => steps.flatMap(s => ('repeat' in s ? [s, ...flat(s.steps)] : [s]));

test('名字表与 openapi.json 一致（生成脚本 web/tools/gen_macro_schema.mjs 抄过来的）', () => {
  const api = SPEC.components.schemas;
  assert.deepEqual(D.$defs.Key.enum, api.KeyName87.enum);
  assert.equal(D.$defs.Key.enum.length, 87);
  assert.deepEqual(D.$defs.Mod.enum, api.ModName.enum);
  assert.deepEqual(D.$defs.Button.enum, api.MouseButton.enum);
  assert.deepEqual(D.$defs.Media.enum, api.MediaName.enum);
  assert.equal(D.$defs.Text.pattern, api.HidText.pattern);
});

test('不认识的写法：不打开，说清楚怎么改', () => {
  assert.equal(oldStyle({ steps: [{ tap: 'A' }] }), null);
  const m = oldStyle({ v: 1, steps: [{ key: 'ctrl+s' }, { repeat: 2, steps: [{ type: 'x' }, { scroll: 1 }, { key: 'a' }] }] });
  assert.match(m, /删掉 v/);
  assert.match(m, /key 改成 tap \+ mods；type 改成 text；scroll 改成 wheel/);
  assert.match(oldStyle({ v: 2, steps: [{ tap: 'A' }] }), /删掉 v/);
  assert.ok(check({ v: 2, steps: [{ tap: 'A' }] }).length > 0, '结构也不认 v');
  assert.equal(oldStyle(null), null);
  assert.ok(!('v' in D.properties) && !D.required.includes('v'));
  assert.doesNotMatch(readFileSync(new URL('../spec/macro.schema.json', import.meta.url), 'utf8'), /(?<!\/)\bv[12]\b(?!\/)|x-v1/);
});

test('结构里每个示例都通过', () => {
  assert.ok(D.examples.length >= 4);
  for (const ex of D.examples) assert.deepEqual(check(ex), [], ex.name);
  const kinds = new Set(D.examples.flatMap(ex => flat(ex.steps)).map(kindOf));
  for (const k of [...KINDS, 'waitr']) assert.ok(kinds.has(k), `示例里要有 ${k}`);
});

test('不带扩展字段的步骤就是合法的 HidAction（openapi.json）', () => {
  let n = 0;
  for (const ex of D.examples.filter(e => e.kind !== 'gamepad')) for (const s of flat(ex.steps)) {   // 手柄宏的步骤是手柄动作，不是 HidAction
    if (extFields(s).length || PAD_KINDS.includes(kindOf(s))) continue;
    assert.deepEqual(validate(SPEC, HID, s), [], JSON.stringify(s));
    n++;
  }
  for (const k of KINDS.filter(k => !['repeat', 'moveto', ...PAD_KINDS].includes(k))) {
    assert.deepEqual(validate(SPEC, HID, make(k)), [], `默认值 ${k}`);
    n++;
  }
  assert.ok(n >= 25);
  // 反过来：带扩展的确实不是 HidAction
  for (const s of [{ tap: 'A', label: 'x' }, { click: 'left', n: 2 }, { wait: [1, 2] }, { moveto: [1, 1] }, { repeat: 2, steps: [{ tap: 'A' }] }])
    assert.ok(validate(SPEC, HID, s).length > 0, JSON.stringify(s));
});

test('错误：位置与种类', () => {
  const doc = { steps: [{ tap: 'F25' }, { text: '你好' }, { repeat: 2, steps: [{ wait: [800, 300] }, { wheel: 0 }, { click: 'top' }] }, { tap: 'A', mods: ['ctrl', 'ctrl'] }, { key: 'a' }] };
  const errs = check(doc);
  const at = p => errs.filter(e => JSON.stringify(e.path).startsWith(JSON.stringify(p).slice(0, -1)));
  assert.equal(at(['steps', 0]).length, 1);
  assert.equal(at(['steps', 0])[0].kind, 'enum');
  assert.equal(at(['steps', 1])[0].kind, 'pattern');
  assert.equal(at(['steps', 2, 'steps', 0])[0].kind, 'rule');
  assert.equal(at(['steps', 2, 'steps', 1])[0].kind, 'rule');
  assert.equal(at(['steps', 2, 'steps', 2])[0].kind, 'enum');
  assert.equal(at(['steps', 3])[0].kind, 'rule');
  assert.equal(at(['steps', 4])[0].kind, 'form');
  // 嵌套 5 层
  let s = { tap: 'A' };
  for (let i = 0; i < 5; i++) s = { repeat: 2, steps: [s] };
  assert.equal(ruleErrors({ steps: [s] }).length, 1);
  assert.deepEqual(check({ steps: [] }).map(e => e.kind), ['minItems']);
});

test('统计', () => {
  const steps = [{ wait: 100 }, { repeat: 3, steps: [{ text: 'ab' }, { wait: [0, 200] }] }, { click: 'left', n: 2 }];
  assert.equal(expandCount(steps), 8);
  assert.equal(estimateMs(steps), 100 + 3 * (60 + 100) + 40);
});

test('宏名', () => {
  for (const ok of ['每日签到', 'a b', 'kv2']) assert.equal(nameError(ok), null, ok);
  for (const bad of ['', '_x', '.x', ' x', 'x ', 'a/b', 'KV', '一'.repeat(17)]) assert.ok(nameError(bad), bad);
  assert.equal(nameError('一'.repeat(16)), null, '48 字节正好');
});
