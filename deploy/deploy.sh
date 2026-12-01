#!/usr/bin/env bash
# 部署官网 keyling.dev：构建 site/dist/，打包传到服务器的网站根目录。
# 用法（Git Bash，在仓库根目录）：deploy/deploy.sh <ssh 主机> [--nginx]
#   <ssh 主机>  ~/.ssh/config 里的别名或 user@host
#   --nginx     顺带安装 deploy/keyling.dev.nginx.conf 并 reload（先备份旧配置，nginx -t 不过就还原）
# 只覆盖、不删除：服务器上旧的 /firmware/<版本>/ 留着（旧 manifest 还能用），多出来的旧页面要手动清。
set -euo pipefail

HOST="${1:?用法：deploy/deploy.sh <ssh 主机> [--nginx]}"
WITH_NGINX="${2:-}"
SITE_ROOT=/var/www/keyling.dev
CONF=/etc/nginx/sites-available/keyling.dev
cd "$(dirname "$0")/.."

(cd site && npm ci --no-audit --no-fund && npm run build)
test -f site/dist/index.html || { echo "site/dist/index.html 不在，构建没成功"; exit 1; }
if [ ! -f site/dist/firmware/latest/release.json ]; then
  echo "注意：site/dist/firmware/ 里没有发布包（先 stick release），在线安装页会没有固件可刷"
fi

echo "上传 site/dist → $HOST:$SITE_ROOT"
tar -C site/dist -cf - . | ssh -o BatchMode=yes "$HOST" "mkdir -p $SITE_ROOT && tar -C $SITE_ROOT -xf - --no-same-owner --no-same-permissions && find $SITE_ROOT -type d -exec chmod 755 {} + && find $SITE_ROOT -type f -exec chmod 644 {} +"

if [ "$WITH_NGINX" = "--nginx" ]; then
  echo "安装 nginx 配置"
  scp -o BatchMode=yes deploy/keyling.dev.nginx.conf "$HOST:$CONF.new"
  ssh -o BatchMode=yes "$HOST" "set -e; cd /etc/nginx/sites-available; [ -f keyling.dev ] && cp -p keyling.dev keyling.dev.prev; mv keyling.dev.new keyling.dev; ln -sfn $CONF /etc/nginx/sites-enabled/keyling.dev; if nginx -t; then systemctl reload nginx; echo 已 reload; else [ -f keyling.dev.prev ] && mv keyling.dev.prev keyling.dev; echo 'nginx -t 没过，已还原'; exit 1; fi"
fi

echo "验收"
for u in / /install /docs/ /en/ /en/install /en/docs/ /firmware/latest/release.json; do
  printf '  %-34s %s\n' "$u" "$(curl -sS -o /dev/null -w '%{http_code}' --max-time 20 "https://keyling.dev$u")"
done
