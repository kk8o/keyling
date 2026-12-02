// 固件发布包（stick release 的产物）：位置与 latest/release.json。
// 默认取仓库的 out/release/firmware/，环境变量 KEYLING_FIRMWARE_DIR 可换一个目录。
import fs from 'node:fs';
import path from 'node:path';

// 打包后 import.meta.url 不再指向源文件，所以按当前目录找站点根（npm 脚本经 tools/astro.mjs 总在 site/ 里跑）
const SITE = fs.existsSync(path.join(process.cwd(), 'astro.config.mjs')) ? process.cwd() : path.resolve(process.cwd(), 'site');
export const REPO = path.dirname(SITE);
export const FW_DIR = process.env.KEYLING_FIRMWARE_DIR || path.join(REPO, 'out', 'release', 'firmware');

/** latest/release.json；没有或格式不对时返回 null（页面上就不显示版本）。 */
export function loadRelease() {
  try {
    const j = JSON.parse(fs.readFileSync(path.join(FW_DIR, 'latest', 'release.json'), 'utf8'));
    if (typeof j.version !== 'string' || !/^[\w.+-]{1,32}$/.test(j.version)) return null;
    if (j.channel !== undefined && !(typeof j.channel === 'string' && /^[a-z0-9-]{1,16}$/.test(j.channel))) j.channel = '';
    return j;
  } catch { return null; }
}

/** 版本号；不是正式版时后面跟发布通道原文，如「0.1.0 beta」（stable 不写）。 */
export const versionLabel = (r) => (r ? `${r.version}${r.channel && r.channel !== 'stable' ? ' ' + r.channel : ''}` : '');
