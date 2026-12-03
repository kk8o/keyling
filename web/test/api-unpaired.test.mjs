// 本地存的配对密钥失效时（设备重刷后没配对 403 unpaired，或换过钥 401 bad_mac），api.js 要清掉密钥并通知页面回到未配对。
// 浏览器环境用桩代替：localStorage、window 事件、fetch。跑：node --test web/test
import { test, beforeEach } from 'node:test';
import assert from 'node:assert/strict';

const store = new Map();
globalThis.localStorage = {
  getItem: k => (store.has(k) ? store.get(k) : null),
  setItem: (k, v) => store.set(k, String(v)),
  removeItem: k => store.delete(k),
};
const events = [];
globalThis.window = { dispatchEvent: e => events.push(e) };
let reply = null;
globalThis.fetch = async uri => {
  if (uri === '/v1/nonce') return new Response(JSON.stringify({ nonce: 'n1' }), { status: 200 });
  return new Response(JSON.stringify(reply.body), { status: reply.status });
};

const api = await import('../src/core/api.js');
const KEY = 'ab'.repeat(32);

beforeEach(() => { store.clear(); events.length = 0; api.setKey(KEY); });

for (const [status, code] of [[403, 'unpaired'], [401, 'bad_mac']]) {
  test(`${status} ${code}：清掉本地密钥、发 stick-unpaired（detail = ${code}）、照样抛错`, async () => {
    reply = { status, body: { ok: false, error: code, message: 'x' } };
    await assert.rejects(api.getJSON('/v1/monitor'), e => e.code === code);
    assert.equal(api.getKey(), null);
    assert.equal(events.length, 1);
    assert.equal(events[0].type, 'stick-unpaired');
    assert.equal(events[0].detail, code);
  });
}

test('别的错误不动密钥', async () => {
  reply = { status: 409, body: { ok: false, error: 'busy' } };
  await assert.rejects(api.getJSON('/v1/monitor'), e => e.code === 'busy');
  assert.ok(api.getKey());
  assert.equal(events.length, 0);
});

test('dropKey 没有密钥时什么都不做（重复的失效通知只提示一次）', () => {
  api.dropKey('unpaired');
  api.dropKey('unpaired');
  assert.equal(api.getKey(), null);
  assert.equal(events.length, 1);
});
