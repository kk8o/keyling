// htm 模板标签配对检查：`<//>` 只能关组件（<${X}>），普通标签必须用同名 </tag> 关。
// 12-01 说明页把 <p> 用 <//> 关了，组件没关上，后面几节都嵌进去；首屏看着正常，换页时 Preact 报 insertBefore 卡死导航。
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import { join } from 'node:path';

const SRC = new URL('../src/', import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, '$1');
const VOID = new Set(['area', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link', 'meta', 'source', 'track', 'wbr']);

function files(dir) {
  return readdirSync(dir, { withFileTypes: true }).flatMap(e => e.isDirectory() ? files(join(dir, e.name)) : e.name.endsWith('.js') ? [join(dir, e.name)] : []);
}

/** 找出源码里所有 html`…` 模板：返回 [{text, line}]，text 里的 ${…} 换成占位 \u0000（嵌套的模板另算一条） */
function templates(src) {
  const out = [];
  function readTemplate(i) {          // i 指向开头的反引号之后；返回 [文本, 结束位置]
    let text = '';
    while (i < src.length) {
      const c = src[i];
      if (c === '\\') { text += src.slice(i, i + 2); i += 2; continue; }
      if (c === '`') return [text, i + 1];
      if (c === '$' && src[i + 1] === '{') { text += '\u0000'; i = readExpr(i + 2); continue; }
      text += c; i++;
    }
    throw new Error('模板没结束');
  }
  function readExpr(i) {             // ${ 之后，返回 } 之后的位置；里面的 html` 模板递归收集
    let depth = 1;
    while (i < src.length) {
      if (src.startsWith('html`', i)) { const line = src.slice(0, i).split('\n').length; const [t, j] = readTemplate(i + 5); out.push({ text: t, line }); i = j; continue; }
      const c = src[i];
      if (c === '`') { const [, j] = readTemplate(i + 1); i = j; continue; }   // 普通模板串
      if (c === '"' || c === "'") { const q = c; i++; while (i < src.length && src[i] !== q) i += src[i] === '\\' ? 2 : 1; i++; continue; }
      if (c === '{') depth++;
      if (c === '}' && --depth === 0) return i + 1;
      i++;
    }
    return i;
  }
  for (let i = 0; i < src.length; i++) {
    if (src.startsWith('html`', i)) { const line = src.slice(0, i).split('\n').length; const [t, j] = readTemplate(i + 5); out.push({ text: t, line }); i = j - 1; }
  }
  return out;
}

/** 检查一条模板的标签配对，返回错误说明或 null */
function check(text) {
  const stack = [];
  const re = /<(\/?)(\u0000|[a-zA-Z][\w-]*)?(\/?)|(\/>)/g;
  // 简单扫描：<tag …>、</tag>、<${X} …>、<//>、自闭合 …/>
  let i = 0;
  while (i < text.length) {
    if (text.startsWith('<//>', i)) {
      const top = stack.pop();
      if (top !== '\u0000') return `<//> 关的是 <${top ?? '（没有）'}>，它只能关组件`;
      i += 4; continue;
    }
    if (text[i] === '<' && text[i + 1] === '/') {
      const m = /^<\/([a-zA-Z][\w-]*)\s*>/.exec(text.slice(i));
      if (m) {
        const top = stack.pop();
        if (top !== m[1]) return `</${m[1]}> 对不上 <${top === '\u0000' ? '${组件}' : top ?? '（没有）'}>`;
        i += m[0].length; continue;
      }
    }
    if (text[i] === '<' && (text[i + 1] === '\u0000' || /[a-zA-Z]/.test(text[i + 1] || ''))) {
      const name = text[i + 1] === '\u0000' ? '\u0000' : /^[a-zA-Z][\w-]*/.exec(text.slice(i + 1))[0];
      // 找到这个开标签的结尾 >（跳过引号里的）
      let j = i + 1, q = null;
      for (; j < text.length; j++) {
        const c = text[j];
        if (q) { if (c === q) q = null; continue; }
        if (c === '"' || c === "'") { q = c; continue; }
        if (c === '>') break;
      }
      const selfClose = text[j - 1] === '/';
      if (!selfClose && !VOID.has(name.toLowerCase())) stack.push(name);
      i = j + 1; continue;
    }
    i++;
  }
  void re;
  return null;   // 一条模板可以有多个根、也可以在嵌套里收尾，没关完的不算错（交给 Preact）
}

for (const f of files(SRC)) {
  test(`htm 模板配对：${f.slice(SRC.length)}`, () => {
    const errs = templates(readFileSync(f, 'utf8')).map(t => [t.line, check(t.text)]).filter(([, e]) => e);
    assert.deepEqual(errs, []);
  });
}

test('能抓到 <p> 用 <//> 关的错误', () => {
  assert.match(check('<\u0000 title="x"><p>说明<//>'), /只能关组件/);
  assert.equal(check('<\u0000 title="x"><p>说明</p><//>'), null);
  assert.match(check('<div><span>x</div>'), /对不上/);
});
