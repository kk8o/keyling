// 从设备界面的设计令牌（components/stick_ui/src/ui_tokens.def 里行尾标了 `// css` 的）生成 web/src/core/tokens.css。
// 设备屏幕、配网页、网页工具共用一套颜色。用法：node web/tools/gen_tokens.mjs [--check]
import { readFileSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = join(dirname(fileURLToPath(import.meta.url)), '..', '..');
const src = readFileSync(join(root, 'components/stick_ui/src/ui_tokens.def'), 'utf8');
const out = join(root, 'web/src/core/tokens.css');

// UI_TOKEN(名字, 类型, 默认值, "说明")   // css[: 注释]
const re = /^UI_TOKEN\(\s*(\w+)\s*,\s*(\w+)\s*,\s*([^,]+?)\s*,\s*"((?:[^"\\]|\\.)*)"\s*\)\s*(?:\/\/\s*(.*?))?\s*$/gm;
const lines = [];
for (const m of src.matchAll(re)) {
  const [, name, type, val, desc, tail] = m;
  const css = tail && /^css\b(:?)\s*(.*)$/.exec(tail);
  if (!css) continue;
  const note = css[1] ? css[2] : desc;   // `css` 取说明；`css: 文字` 取文字；`css:` 不带注释
  let v;
  if (type === 'COLOR') v = `#${Number(val).toString(16).padStart(6, '0')}`;
  else if (type === 'PX') v = `${Number(val)}px`;
  else throw new Error(`ui_tokens.def：${name} 的类型 ${type} 不能导出到 CSS`);
  lines.push(`  --${name.replace(/_/g, '-')}: ${v};${note ? ` /* ${note} */` : ''}`);
}
if (lines.length < 10) throw new Error('ui_tokens.def 里没找到足够的令牌');

// 文件头的「来源」仍写 ui_priv.h：重构要求 tokens.css 一字不差，改成 ui_tokens.def 留到下次令牌有改动时一起
const css = `/* 生成文件，别手改：node web/tools/gen_tokens.mjs（来源 components/stick_ui/src/ui_priv.h） */\n:root {\n${lines.join('\n')}\n}\n`;
if (process.argv.includes('--check')) {
  let cur = '';
  try { cur = readFileSync(out, 'utf8'); } catch {}
  if (cur !== css) { console.error('tokens.css 与 ui_tokens.def 不一致：跑 node web/tools/gen_tokens.mjs'); process.exit(1); }
  console.log('tokens.css 一致');
} else {
  writeFileSync(out, css);
  console.log(`写入 ${out}（${lines.length} 项）`);
}
