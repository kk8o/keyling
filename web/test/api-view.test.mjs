// 接口页的显示辅助（src/core/schema.js 末尾）：JSON 高亮切分、HTML 转义、搜索命中。跑：cd web && node --test
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { jsonTokens, hlJson, escHtml, marks } from '../src/core/schema.js';

const join = ts => ts.map(t => t[1]).join('');
const kinds = ts => ts.filter(t => t[0]).map(t => t[0]).join(' ');

test('jsonTokens 分出键、字符串、数、布尔与 null、标点', () => {
  const t = '{"a": "x", "n": -1.5e3, "b": [true, null]}';
  const ts = jsonTokens(t);
  assert.equal(join(ts), t);
  assert.equal(kinds(ts), 'p k p s p k p n p k p p b p b p p');
  assert.deepEqual(ts.find(x => x[0] === 'n'), ['n', '-1.5e3']);
});

test('jsonTokens 写错一半也能拼回原文', () => {
  for (const t of ['{"a": "未闭合', '{"k\\"q": 1,\n  oops }', '"\\', '', '   ', '{"a":[1,2', 'tru fals nul']) {
    assert.equal(join(jsonTokens(t)), t, JSON.stringify(t));
  }
  const ts = jsonTokens('{"a": "未闭合');
  assert.deepEqual(ts.at(-1), ['s', '"未闭合']);
  assert.equal(kinds(jsonTokens('tru')), '');     // 不完整的字面量不算布尔
});

test('jsonTokens 字符串里的转义引号与冒号不拆开', () => {
  const ts = jsonTokens('{"k": "a\\"b: c"}');
  assert.deepEqual(ts.filter(x => x[0] === 's'), [['s', '"a\\"b: c"']]);
  assert.deepEqual(ts.filter(x => x[0] === 'k'), [['k', '"k"']]);
});

test('hlJson 包 span 且转义', () => {
  assert.equal(hlJson('{"<a>": 1}'), '<span class="j-p">{</span><span class="j-k">"&lt;a&gt;"</span><span class="j-p">:</span> <span class="j-n">1</span><span class="j-p">}</span>');
  assert.equal(hlJson('x & y'), 'x &amp; y');
  assert.ok(!/<(?!\/?span)/.test(hlJson('"<script>alert(1)</script>"')));
});

test('escHtml 转义 & < >', () => {
  assert.equal(escHtml('a<b>&c'), 'a&lt;b&gt;&amp;c');
  assert.equal(escHtml('普通'), '普通');
});

test('marks 不分大小写切出命中段', () => {
  assert.deepEqual(marks('POST /v1/HID', 'hid'), [['POST /v1/', false], ['HID', true]]);
  assert.deepEqual(marks('按键 按键', '按键'), [['按键', true], [' ', false], ['按键', true]]);
  assert.deepEqual(marks('abc', ''), [['abc', false]]);
  assert.deepEqual(marks('abc', 'x'), [['abc', false]]);
});
