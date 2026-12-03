# 部署官网 keyling.dev

官网是纯静态站（Astro，中文在根路径、英文在 `/en/`）：源文件在 `site/`，`cd site && npm run build` 构建到 `site/dist/`（不进 git），服务器的网站根目录是它的一份副本。本地预览 `cd site && npm run dev`（http://localhost:8793/）。在线安装用的固件包由 `stick release` 生成在 `out/release/firmware/`（不进 git），构建时拷进 `site/dist/firmware/`。

## 日常发布

```bash
# Git Bash，仓库根目录；<主机> 是 ~/.ssh/config 里的别名
cd site && npm install && cd ..        # 第一次
uv run --project host stick www build  # 发布包里的设备网页
uv run --project host stick release --kernel <构建号> --rescue <构建号>
deploy/deploy.sh <主机>                # 构建、上传、验收
deploy/deploy.sh <主机> --nginx        # 改了 nginx 配置时
node site/tools/indexnow.mjs           # 部署后把全站地址报给 IndexNow（Bing 等），内容有变化时再报
```

- 发布包只用官方签名密钥签的固件打：装了它的设备以后只接受这把密钥签的 Wi-Fi 更新（`docs/web-flash.md` 第 5 节）。密钥只放在发版的那台电脑上。
- 版本目录 `/firmware/<版本>-<内容哈希>/` 长缓存、内容不再改；`/firmware/latest/` 只有三个 json，不缓存。上传只覆盖不删除，旧版本目录留在服务器上。
- 这组构建在真机上经网页刷机验证过之后，`stick release --verified` 重新打包再部署，安装页的「测试版」提示就不再显示。

## 服务器第一次配置

1. 域名解析到服务器（经 Cloudflare 代理时 SSL 模式用 Full）。`.dev` 整个后缀由浏览器强制 HTTPS。
2. 建网站根目录 `/var/www/keyling.dev/`，先放一个只开 80 端口的临时站点配置。
3. 签证书（不让 certbot 改 nginx 配置），续期后自动 reload：

   ```bash
   certbot certonly --webroot -w /var/www/keyling.dev -d keyling.dev -d www.keyling.dev
   certbot reconfigure --cert-name keyling.dev --deploy-hook "systemctl reload nginx"
   ```

4. `deploy/deploy.sh <主机> --nginx` 装上 `deploy/keyling.dev.nginx.conf`（引用了服务器上的 `snippets/security-headers.conf` 与 `snippets/cloudflare-realip.conf`，没有就先建或删掉那两行 include）。

## 给 Agent 的 Markdown

构建时每篇文档生成一份 Markdown（`/docs/wifi.md`、`/en/docs/wifi.md`，文档首页是 `/docs/index.md`），另有全站索引 `/llms.txt`、`/en/llms.txt` 与全文 `/llms-full.txt`（`site/src/lib/agent.ts`）。nginx 配置让它们对 Agent 更顺手：

- `/docs/` 与 `/en/docs/` 下的 `.md` 回 `text/markdown; charset=utf-8`，并带 `Link: <网页地址>; rel="canonical"`，搜索引擎不当成重复内容。
- 请求头 `Accept` 里有 `text/markdown` 时，文档页直接回它的 `.md`，首页回 `llms.txt`；这些地址的回复带 `Vary: Accept`。
- 第一次上这套配置要 `deploy/deploy.sh <主机> --nginx`；验收：`curl -sI -H 'Accept: text/markdown' https://keyling.dev/docs/wifi` 应是 `text/markdown`。

改 nginx 配置只改仓库里的 `deploy/keyling.dev.nginx.conf` 再重装，不在服务器上手改；脚本会先备份、`nginx -t` 不过就还原，生效用 reload 不用 restart。
