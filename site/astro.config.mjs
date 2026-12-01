// 键灵 Keyling 官网 keyling.dev（Astro，纯静态）。
//   npm run dev      本地预览，改了就刷新；/firmware/ 取自仓库的 out/release/firmware/
//   npm run build    构建到 dist/（拷入固件发布包、写站点地图、断链检查）
// 多语言：中文在根路径，英文在 /en/。文字表在 src/i18n/，文档在 src/content/docs/<语言>/。
import { defineConfig } from 'astro/config';
import keyling from './integrations/keyling.mjs';

export default defineConfig({
  site: 'https://keyling.dev',
  output: 'static',
  trailingSlash: 'ignore',
  build: {
    // /install → install.html、/docs/ → docs/index.html：与 nginx 的 try_files $uri $uri/ $uri.html 对得上
    format: 'preserve',
    assets: '_astro',
    inlineStylesheets: 'never',
  },
  devToolbar: { enabled: false },
  server: { port: 8793, host: '127.0.0.1' },
  integrations: [keyling()],
});
