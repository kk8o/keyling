// 文件的「更新日期」：取 git 里最后一次提交的日期；工作区里改了还没提交的算今天。没有 git（或不在仓库里）时返回 ''。
// 文档页的「更新于」、JSON-LD 的 dateModified、站点地图的 lastmod 都从这里来。
import { execFileSync } from 'node:child_process';
import { REPO } from './release.mjs';

const cache = new Map();
const today = () => {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
};
const git = (args) => execFileSync('git', args, { cwd: REPO, encoding: 'utf8', stdio: ['ignore', 'pipe', 'ignore'] }).trim();

/** rel 是相对仓库根的路径（如 site/src/content/docs/zh/wifi.md）。返回 YYYY-MM-DD 或 ''。 */
export function fileDate(rel) {
  if (!cache.has(rel)) {
    let v = '';
    try {
      v = git(['status', '--porcelain', '--', rel]) ? today() : git(['log', '-1', '--format=%cs', '--', rel]);
    } catch { v = ''; }
    cache.set(rel, /^\d{4}-\d{2}-\d{2}$/.test(v) ? v : '');
  }
  return cache.get(rel);
}
