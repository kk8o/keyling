// 宏 v2（web/spec/macro.schema.json）与 src/core/macro-v2.js：升级细节、示例、与 HID 接口同名同义、宏名。样例对照在 macro.test.mjs。跑：cd web && node --test
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { validate } from '../src/core/schema.js';
import { upgrade, parseCombo, parseSingle, check, ruleErrors, kindOf, make, KINDS, extFields, expandCount, estimateMs, nameError } from '../src/core/macro-v2.js';

const read = p => JSON.parse(readFileSync(new URL(p, import.meta.url), 'utf8'));
const D = read('../spec/macro.schema.json');
const SPEC = read('../spec/openapi.json');
const HID = { $ref: '#/components/schemas/HidAction' };
const flat = steps => steps.flatMap(s => ('repeat' in s ? [s, ...flat(s.steps)] : [s]));

test('名字表与 openapi.json 一致（生成脚本 web/tools/gen_macro_v2.mjs 抄过来的）', () => {
  const api = SPEC.components.schemas;
  assert.deepEqual(D.$defs.Key.enum, api.KeyName87.enum);
  assert.equal(D.$defs.Key.enum.length, 87);
  assert.deepEqual(D.$defs.Mod.enum, api.ModName.enum);
  assert.deepEqual(D.$defs.Button.enum, api.MouseButton.enum);
  assert.deepEqual(D.$defs.Media.enum, api.MediaName.enum);
  assert.equal(D.$defs.Text.pattern, api.HidText.pattern);
});

test('升级每一种 v1 步骤', () => {
  const v1 = { v: 1, name: '全部', mode: 'loop', author: 'hand', rev: 4, note: 'n', steps: [
    { key: 'ctrl+shift+s', label: '保存' }, { key: 'F5' }, { key: 'a' }, { key: 'A' }, { key: '?' }, { key: '+' }, { key: 'ctrl++' }, { key: 'shift+!' },
    { key: 'CTRL+Alt+delete' }, { key: 'gui+r' },
    { down: 'shift' }, { up: 'shift' }, { down: 'rctrl' }, { up: 'RCTRL' }, { down: 'a' }, { up: ';' }, { down: 'lalt' },
    { type: 'hello\n' }, { wait: 500 }, { wait: [300, 800] }, { move: [100, -50] }, { moveto: [50.5, 25] },
    { click: 'left' }, { click: 'right', n: 2 }, { press: 'left' }, { release: 'left' }, { scroll: -3 },
    { repeat: 3, label: '循环', steps: [{ key: 'tab' }, { repeat: 2, steps: [{ type: 'x' }] }] }] };
  const v2 = upgrade(v1);
  assert.deepEqual(v2, { v: 2, name: '全部', mode: 'loop', author: 'hand', rev: 4, note: 'n', steps: [
    { tap: 'S', mods: ['ctrl', 'shift'], label: '保存' }, { tap: 'F5' }, { tap: 'A' }, { tap: 'A' }, { tap: 'SLASH', mods: ['shift'] },
    { tap: 'EQUAL', mods: ['shift'] }, { tap: 'EQUAL', mods: ['ctrl', 'shift'] }, { tap: '1', mods: ['shift'] },
    { tap: 'DELETE', mods: ['ctrl', 'alt'] }, { tap: 'R', mods: ['gui'] },
    { down: 'LSHIFT' }, { up: 'LSHIFT' }, { down: 'RCTRL' }, { up: 'RCTRL' }, { down: 'A' }, { up: 'SEMICOLON' }, { down: 'LALT' },
    { text: 'hello\n' }, { wait: 500 }, { wait: [300, 800] }, { move: [100, -50] }, { moveto: [50.5, 25] },
    { click: 'left' }, { click: 'right', n: 2 }, { press: 'left' }, { release: 'left' }, { wheel: -3 },
    { repeat: 3, steps: [{ tap: 'TAB' }, { repeat: 2, steps: [{ text: 'x' }] }], label: '循环' }] });
  assert.deepEqual(check(v2), []);
  assert.deepEqual(v1.steps[0], { key: 'ctrl+shift+s', label: '保存' }, '不改原文档');
  assert.deepEqual(upgrade(v2), v2, 'v2 原样');
});

test('组合与单键的细节', () => {
  assert.deepEqual(parseCombo('ctrl+'), { tap: '', mods: ['ctrl'] });
  assert.deepEqual(parseCombo(' Shift + a '), { tap: 'A', mods: ['shift'] });
  assert.deepEqual(parseCombo('F25'), { tap: 'F25' }, '认不出的原样，留给校验');
  assert.equal(parseSingle('gui'), 'LGUI');
  assert.equal(parseSingle('ralt'), 'RALT');
  assert.equal(parseSingle('!'), '!', '要 Shift 的符号按不住，原样');
});

test('结构里每个示例都通过', () => {
  assert.ok(D.examples.length >= 4);
  for (const ex of D.examples) assert.deepEqual(check(ex), [], ex.name);
  const kinds = new Set(D.examples.flatMap(ex => flat(ex.steps)).map(kindOf));
  for (const k of [...KINDS, 'waitr']) assert.ok(kinds.has(k), `示例里要有 ${k}`);
});

test('不带扩展字段的 v2 步骤就是合法的 HidAction（openapi.json）', () => {
  let n = 0;
  for (const ex of D.examples) for (const s of flat(ex.steps)) {
    if (extFields(s).length) continue;
    assert.deepEqual(validate(SPEC, HID, s), [], JSON.stringify(s));
    n++;
  }
  for (const k of KINDS.filter(k => !['repeat', 'moveto'].includes(k))) {
    assert.deepEqual(validate(SPEC, HID, make(k)), [], `默认值 ${k}`);
    n++;
  }
  assert.ok(n >= 25);
  // 反过来：带扩展的确实不是 HidAction
  for (const s of [{ tap: 'A', label: 'x' }, { click: 'left', n: 2 }, { wait: [1, 2] }, { moveto: [1, 1] }, { repeat: 2, steps: [{ tap: 'A' }] }])
    assert.ok(validate(SPEC, HID, s).length > 0, JSON.stringify(s));
});

test('错误：位置与种类', () => {
  const doc = { v: 2, steps: [{ tap: 'F25' }, { text: '你好' }, { repeat: 2, steps: [{ wait: [800, 300] }, { wheel: 0 }, { click: 'top' }] }, { tap: 'A', mods: ['ctrl', 'ctrl'] }, { key: 'a' }] };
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
  assert.equal(ruleErrors({ v: 2, steps: [s] }).length, 1);
  assert.deepEqual(check({ v: 2, steps: [] }).map(e => e.kind), ['minItems']);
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
