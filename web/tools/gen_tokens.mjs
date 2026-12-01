// 从设备界面的设计令牌（components/stick_ui/src/ui_priv.h 的 UI_HEX_*、UI_R_*）生成 web/src/core/tokens.css。
// 设备屏幕、配网页、网页工具共用一套颜色。用法：node web/tools/gen_tokens.mjs [--check]
import { readFileSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = join(dirname(fileURLToPath(import.meta.url)), '..', '..');
const src = readFileSync(join(root, 'components/stick_ui/src/ui_priv.h'), 'utf8');
const out = join(root, 'web/src/core/tokens.css');

const lines = [];
for (const m of src.matchAll(/^#define UI_HEX_(\w+)\s+0x([0-9A-Fa-f]{6})\s*(?:\/\/\s*(.*))?$/gm)) {
  const name = m[1].toLowerCase().replace(/_/g, '-');
  lines.push(`  --${name}: #${m[2].toLowerCase()};${m[3] ? ` /* ${m[3].trim()} */` : ''}`);
}
for (const m of src.matchAll(/^#define UI_R_(\w+)\s+(\d+)/gm)) {
  lines.push(`  --r-${m[1].toLowerCase()}: ${m[2]}px;`);
}
if (lines.length < 10) throw new Error('ui_priv.h 里没找到足够的令牌');

const css = `/* 生成文件，别手改：node web/tools/gen_tokens.mjs（来源 components/stick_ui/src/ui_priv.h） */\n:root {\n${lines.join('\n')}\n}\n`;
if (process.argv.includes('--check')) {
  let cur = '';
  try { cur = readFileSync(out, 'utf8'); } catch {}
  if (cur !== css) { console.error('tokens.css 与 ui_priv.h 不一致：跑 node web/tools/gen_tokens.mjs'); process.exit(1); }
  console.log('tokens.css 一致');
} else {
  writeFileSync(out, css);
  console.log(`写入 ${out}（${lines.length} 项）`);
}
