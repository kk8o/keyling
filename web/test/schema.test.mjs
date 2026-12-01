// 接口页的 JSON Schema 校验器（src/core/schema.js）：用真定义 web/spec/openapi.json 的结构测。跑：cd web && node --test
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { validate, explain, msg, whereText, values } from '../src/core/schema.js';

const SPEC = JSON.parse(readFileSync(new URL('../spec/openapi.json', import.meta.url), 'utf8'));
const ref = n => ({ $ref: `#/components/schemas/${n}` });
const op = (p, m) => SPEC.paths[p][m];
const bodyOf = o => o.requestBody.content['application/json'];
const examplesOf = o => Object.entries(bodyOf(o).examples || {}).map(([name, e]) => ({ name, value: e.value }));
const HID = op('/v1/hid', 'post');
const run = (schema, v, ex = []) => explain(SPEC, schema, v, ex);

test('定义里每个 JSON 请求体示例都按自己的结构通过', () => {
  let n = 0;
  for (const [p, ms] of Object.entries(SPEC.paths)) for (const [m, o] of Object.entries(ms)) {
    const c = o.requestBody?.content?.['application/json'];
    for (const [name, e] of Object.entries(c?.examples || {})) {
      assert.deepEqual(validate(SPEC, c.schema, e.value), [], `${m} ${p} 的示例 ${name}`);
      n++;
    }
  }
  assert.ok(n >= 10);
});

test('/v1/hid 发 {"key":"alt+a"}：指出第 1 个动作没有字段 key，列出可用字段，建议 Alt+A 的写法', () => {
  const errs = run(bodyOf(HID).schema, { actions: [{ key: 'alt+a' }] }, examplesOf(HID));
  assert.equal(errs.length, 1);
  const e = errs[0];
  assert.equal(e.kind, 'form');
  assert.deepEqual(e.path, ['actions', 0]);
  assert.equal(whereText(e), 'actions › 第 1 个动作');
  assert.deepEqual(e.unknown, ['key']);
  for (const k of ['tap', 'mods', 'down', 'up', 'text', 'move', 'click', 'press', 'release', 'wheel', 'hwheel', 'media', 'wait']) assert.ok(e.avail.includes(k), k);
  assert.match(msg(e), /^没有字段 key。可用：tap \/ mods \/ down/);
  assert.deepEqual(e.fix.value, { tap: 'A', mods: ['alt'] });
  assert.equal(e.fix.name, 'combo_alt_a');
});

test('/v1/hid：一个动作写了两种写法、拼错的字段、动作写成字符串', () => {
  const sch = bodyOf(HID).schema, ex = examplesOf(HID);
  let [e] = run(sch, { actions: [{ tap: 'A', down: 'B' }] }, ex);
  assert.equal(e.kind, 'multi');
  assert.deepEqual(e.keys, ['tap', 'down']);
  [e] = run(sch, { actions: [{ tap: 'A', mod: ['alt'] }] }, ex);
  assert.equal(e.kind, 'extra');
  assert.equal(e.near, 'mods');
  assert.match(msg(e), /是不是 "mods"/);
  [e] = run(sch, { actions: ['alt+a'] }, ex);
  assert.equal(e.kind, 'type');
  assert.deepEqual(e.fix.value, { tap: 'A', mods: ['alt'] });
  [e] = run(sch, { action: [] }, ex);   // 顶层拼错
  assert.equal(run(sch, { action: [] }, ex).length, 2);   // 缺 actions + 多了 action
  assert.ok(run(sch, { action: [] }, ex).some(x => x.kind === 'extra' && x.near === 'actions'));
});

test('枚举不分大小写（x-case-insensitive），拼错给最像的', () => {
  const sch = bodyOf(HID).schema;
  assert.deepEqual(validate(SPEC, sch, { actions: [{ tap: 'a', mods: ['ALT', 'Ctrl'] }, { media: 'VOLUME_UP' }, { up: 'all' }] }), []);
  let [e] = validate(SPEC, sch, { actions: [{ tap: 'A', mods: ['ctl'] }] });
  assert.equal(e.kind, 'enum');
  assert.deepEqual(e.path, ['actions', 0, 'mods', 0]);
  assert.equal(e.near, 'ctrl');
  [e] = validate(SPEC, sch, { actions: [{ media: 'volumeup' }] });
  assert.equal(e.near, 'volume_up');
  [e] = validate(SPEC, sch, { actions: [{ tap: 'ESCAPE' }] });   // KeyName 是两层 anyOf：合成一张表报
  assert.equal(e.kind, 'enum');
  assert.equal(e.near, 'ESC');
  assert.ok(e.list.includes('F24') && e.list.includes('A'));
  // 不带 x-case-insensitive 的枚举分大小写
  [e] = validate(SPEC, ref('UsbModeRequest'), { mode: 'HID' });
  assert.equal(e.kind, 'enum');
  assert.equal(e.near, 'hid');
  assert.ok(values(SPEC, ref('KeyName')).ci);
});

test('x-max-bytes 按 UTF-8 字节算，maxLength 按字符算', () => {
  const sch = ref('MonitorSetRequest');
  assert.deepEqual(validate(SPEC, sch, { mode: '运行中' }), []);           // 9 字节 ≤ 12
  let errs = validate(SPEC, sch, { mode: '正在运行中' });                   // 5 字 15 字节
  assert.equal(errs.length, 1);
  assert.equal(errs[0].kind, 'maxBytes');
  assert.equal(errs[0].got, 15);
  assert.match(msg(errs[0]), /最多 12 字节.*现在 15 字节/);
  errs = validate(SPEC, sch, { mode: 'x'.repeat(13) });                   // 字符数也超
  assert.deepEqual(errs.map(e => e.kind), ['maxLength', 'maxBytes']);
});

test('范围、长度、格式、必填、null', () => {
  let [e] = validate(SPEC, ref('HidArmRequest'), { seconds: 0 });
  assert.equal(e.kind, 'minimum');
  [e] = validate(SPEC, ref('HidArmRequest'), { seconds: 1.5 });
  assert.equal(e.kind, 'type');
  assert.match(msg(e), /应为整数，这里是数/);
  [e] = validate(SPEC, bodyOf(HID).schema, { actions: [{ text: 'x' }], tag: 'a b' });
  assert.equal(e.kind, 'pattern');
  [e] = validate(SPEC, bodyOf(HID).schema, { actions: [] });
  assert.equal(e.kind, 'minItems');
  [e] = validate(SPEC, bodyOf(HID).schema, { actions: [{ move: [1] }] });
  assert.equal(e.kind, 'minItems');
  assert.deepEqual(e.path, ['actions', 0, 'move']);
  [e] = validate(SPEC, ref('UsbModeRequest'), {});
  assert.equal(e.kind, 'required');
  assert.deepEqual(validate(SPEC, ref('MonitorSetRequest'), { progress: null }), []);
  assert.deepEqual(validate(SPEC, ref('MonitorSetRequest'), { progress: 50.5 }), []);
  [e] = validate(SPEC, ref('MonitorSetRequest'), { progress: 101 });
  assert.equal(e.kind, 'maximum');
});

test('oneOf 报错可读：只报最像的那个分支，不罗列每个分支的失败', () => {
  const sch = bodyOf(HID).schema;
  // tap 写对了写法、键名不对：只报键名，不报「不是 down / text / …」
  let errs = validate(SPEC, sch, { actions: [{ tap: 'ALT+A' }] });
  assert.equal(errs.length, 1);
  assert.equal(errs[0].kind, 'enum');
  assert.deepEqual(errs[0].path, ['actions', 0, 'tap']);
  // move 的分量超范围：指到分量上
  errs = validate(SPEC, sch, { actions: [{ move: [3000, 0] }] });
  assert.equal(errs.length, 1);
  assert.equal(errs[0].kind, 'maximum');
  assert.equal(whereText(errs[0]), 'actions › 第 1 个动作 › move › 第 1 项');
  // 空对象：说是空的并列出可用写法
  errs = validate(SPEC, sch, { actions: [{}] });
  assert.equal(errs[0].kind, 'form');
  assert.match(msg(errs[0]), /^是空的。可用：tap/);
  // 第 2 个动作出错，位置说第 2 个
  errs = run(sch, { actions: [{ text: 'ok' }, { clik: 'left' }] }, examplesOf(HID));
  assert.equal(whereText(errs[0]), 'actions › 第 2 个动作');
  assert.equal(errs[0].near, 'click');
  assert.match(msg(errs[0]), /是不是 "click"/);
  assert.equal(errs[0].fix, undefined);   // 已经猜出拼写，不再另给示例
});

test('建议的锚点：错在动作里换整个动作，错在根下字段只看那个字段，不整个替换请求体', () => {
  const sch = bodyOf(HID).schema, ex = examplesOf(HID);
  let [e] = run(sch, { actions: [{ tap: 'ALT+A' }] }, ex);   // 错在 tap 上，锚到第 1 个动作
  assert.deepEqual(e.anchor, ['actions', 0]);
  assert.deepEqual(e.fix.value, { tap: 'A', mods: ['alt'] });
  [e] = run(sch, { actions: [{ text: 'x' }], tag: 'a b' }, ex);   // tag 格式不对：只拿示例里的 tag 比
  assert.deepEqual(e.anchor, ['tag']);
  assert.ok(!e.fix || typeof e.fix.value === 'string');   // 有建议也只是一个 tag 字符串
});
