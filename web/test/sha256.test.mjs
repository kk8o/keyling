// 纯 JS 签名对照：node:crypto 与 Python stick.client.sign 生成的数据（sign_vectors.json）。跑：node --test web/test
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createHash, createHmac, randomBytes } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { sha256, hmac, hex, unhex, sign, utf8, EMPTY_SHA } from '../src/core/sha256.js';

test('SHA-256 与 node:crypto 一致（各种长度，含 55/56/64 边界）', () => {
  for (const n of [0, 1, 3, 55, 56, 63, 64, 65, 119, 120, 1000, 70000]) {
    const d = randomBytes(n);
    assert.equal(hex(sha256(d)), createHash('sha256').update(d).digest('hex'), `长度 ${n}`);
  }
  assert.equal(hex(sha256(new Uint8Array())), EMPTY_SHA);
});

test('HMAC 与 node:crypto 一致（含超过 64 字节的密钥）', () => {
  for (const kl of [0, 16, 32, 64, 65, 200]) {
    const k = randomBytes(kl), m = randomBytes(300);
    assert.equal(hex(hmac(k, m)), createHmac('sha256', k).update(m).digest('hex'), `密钥 ${kl}`);
  }
});

test('签名与 Python 客户端一致', () => {
  const v = JSON.parse(readFileSync(new URL('./sign_vectors.json', import.meta.url), 'utf8'));
  const key = unhex(v.key);
  for (const c of v.cases) {
    const body = c.body_hex ? unhex(c.body_hex) : new Uint8Array();
    assert.equal(hex(sha256(body)), c.sha);
    assert.equal(sign(key, c.method, c.uri, c.nonce, c.sha), c.mac, `${c.method} ${c.uri}`);
  }
});

test('中文按 UTF-8 编码', () => {
  assert.equal(hex(sha256(utf8('家里'))), createHash('sha256').update('家里', 'utf8').digest('hex'));
});
