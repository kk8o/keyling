# 换一台电脑继续开发

设备 `stick-cb1fd4` 不用动：新电脑和设备在同一个局域网就能接着用（只走 Wi-Fi）。本文 2026-12-01 第四次迁移时更新（前三次：11-30 早上、11-30 晚、12-01 早上，那时还是 esp-stick、esp-stick-sdk 两个仓库）。

## 0. 迁移包里有什么

| 目录 | 内容 |
|---|---|
| `keyling/` | 仓库（完整 git 历史，硬件层在根目录、软件层在 `sdk/`、官网静态页在 `site/`）+ `secrets/`（签名密钥、设备配对密钥，**不进 git**）+ `out/`（设备上正在用的构建归档、字库、源字体、界面样张与截屏、日志） |
| `claude-memory/` | Claude Code 为这个项目攒的记忆（整理过一遍） |
| `bundles/` | `keyling.bundle`（`--all`），工作区副本万一损坏时用它恢复：`git clone keyling.bundle keyling` |
| `release/` | 公开发布的交接说明 `HANDOFF.md`（建 GitHub 仓库、部署官网 keyling.dev；要在有 GitHub 凭据、有服务器 SSH 的那台电脑上做） |

没拷的（第一次构建 / `uv sync` 时重新生成）：`firmware/*/build`、`firmware/*/managed_components`、`firmware/*/sdkconfig`、`.venv`、`web/node_modules`、`__pycache__`、`.pytest_cache`，以及设备上已经不用的旧构建归档。

## 1. 装工具（Windows）

| 工具 | 原机版本 | 装法 |
|---|---|---|
| Git（带 Git Bash） | 2.47 / 2.53 | git-scm.com |
| uv | 0.9 / 0.10 | `winget install astral-sh.uv` |
| Python | 3.11（`uv` 自己管项目里的 Python） | python.org |
| Node.js | 22 / 24（设备网页构建、`tools/gen_font.py` 用 `npx lv_font_conv`） | `winget install OpenJS.NodeJS.LTS` |
| EIM | 0.23.0 | `winget install Espressif.EIM-CLI` |
| ESP-IDF | v6.1.1（原机装在 `C:\esp\v6.1.1\esp-idf`，工具在 `C:\Espressif\tools`） | `eim install -i v6.1.1`，装完 `eim list` 应显示 `v6.1.1 (selected) [ok]` |

`tools/idf.ps1` 每次从注册表刷新 PATH 再调 `eim run`，eim 在 PATH 里就行。

## 2. 放项目

1. 把 `keyling` 整个文件夹复制到 `C:\Projects\keyling`。**路径要保持**：Claude Code 的项目记忆按路径存（第 5 步）；路径里不能有空格（构建会直接报错）。不要用 `git clone` 从 U 盘拉：exFAT 上 git 会报 safe.directory。
2. git 作者（仓库内配置，复制过去的 `.git` 已经带着，这里只是核对）：

   ```powershell
   git -C C:\Projects\keyling config user.name K8O
   git -C C:\Projects\keyling config user.email 177174032+kk8o@users.noreply.github.com
   ```

3. 远端 `origin` 是 GitHub `kk8o/keyling`（公开，只有 `main` 分支）。2026-12-01 公开时另起了干净历史：`main` 从一个新的初始提交开始；此前 70 个提交的完整历史只留在原开发机的本地分支 `private-history` 与 `out/private-history.bundle` 里，**永不推送**（那台机器的 `.git/hooks/pre-push` 会拦下与它有共同历史的推送）。推送只在站长要求时做。复制完跑一次 `git status`（应干净）与 `git fsck`。

## 3. 首次跑通

```powershell
cd C:\Projects\keyling
uv sync --project host
uv run --project host stick ls
uv run --project host stick info
uv run --project host stick build kernel
cd host; uv run pytest; cd ..
cd sdk; uv sync; uv run pytest; cd ..
cd web; npm install; node --test test/*.test.mjs; cd ..
```

- `stick ls` 靠 mDNS 找设备；找不到时加 `--url http://<设备 IP>`。设备换了网络：**按住 BOOT 5 秒**进配网，在设备热点的网页上填 Wi-Fi（不经 Claude 手）；配网中再按住 5 秒退出。设备最多记住 3 个网络，回到记住过的网络会自动连。
- 第一次构建会按 `dependencies.lock` 下载组件到 `firmware/*/managed_components/`（要联网，几分钟），`sdkconfig` 由 `sdkconfig.defaults` 生成。
- 构建号含编译路径与时间，新机构建出来的构建号和原机不同，正常。
- 跑通后建议 `stick deploy`（新机构建上线并确认），再 `stick selftest`（会按 F13–F24、动光标；跑的时候别碰鼠标，否则 pointer 一项会失败）。
- 12-01 原机：主机测试 507 项（1 项跳过）、SDK 698 项、网页 54 项，都用假设备，不碰真机。
- 界面改了之后：`uv run --project host python tools/ui_mockup.py --crystal` 生成样张，`uv run --project host python tools/ui_shots.py` 在设备上逐页截屏、和样张拼成 `out/ui/shots/compare.png`。

## 4. 现在的设备状态（2026-12-01 迁移时）

| 项 | 值 |
|---|---|
| 内核 | 0edc3cc70f79b557 在 kernel_b 运行（keyling 9505016 = esp-stick 5558130：配网退出、宏名滚动）；kernel_a 是 c69f691acac0406d（同一批改动之前一步，没有宏名滚动），作后备 |
| 恢复固件 | 117d257b44028f09（与内核同一批；补齐段余量约 23 KB） |
| 存储区 | `/fs/fonts/cjk.ttf` 完整中文字库；设备网页 `/fs/www`；应用 clock、hello、bootdemo、macro（宏播放器，自启）；当前宏「画图测试鹈鹕骑自行车」；时区 Australia/Sydney |
| TF 卡 | 4 GB，挂 `/sd`；黑匣子日志在 `/sd/stick/logs/`；卡上其它东西是站长的，不动 |
| Wi-Fi | 记住 1 个网络 |

`out/builds/` 里只留这三个构建（含 ELF，`stick crash --decode` 按构建号找）；更早的归档没带。

## 5. Claude Code 的记忆

`claude-memory/` 是整理过的记忆（项目现状、站长的偏好与定下的分工、Windows 上的坑）。新电脑上用 Claude Code 打开 `C:\Projects\keyling` 一次，然后把里面的 `.md` 全部复制到：

```
%USERPROFILE%\.claude\projects\C--Projects-keyling\memory\
```

目录名是项目路径把 `:` `\` 换成 `-`。仓库里的 CLAUDE.md 与 docs/ 已经写全了规矩与实测记录，记忆只是补充。

## 6. 已知的坑

- uv 装包报 os error 32「目录被占」（fonttools、pywin32）：换一个缓存目录 `UV_CACHE_DIR=…` 重跑，多半是杀毒软件在扫默认缓存。改字库：`uv run --with fonttools python tools/gen_font.py`。
- Git Bash 的 heredoc 会吞反斜杠：含 `\` 的编辑写成脚本文件再跑（记忆里也有）。
- `stick` 输出 UTF-8，管道接 Python 要 `python -X utf8`。
- 带设备路径（`/fonts/...`）的命令先 `export MSYS_NO_PATHCONV=1`。
- `test_drills.py` 的 crash、soak 几项与 `test_deploy_no_confirm_times_out` 在机器忙时（比如同时在编固件）偶发失败，单跑就过，是计时抖动。
- 设备网页（`web/`）：`node_modules/` 不进 git，第一次先 `cd web && npm install`（esbuild、preact、htm，版本在 package.json 锁死），之后 `uv run --project host stick www build`。
- **换回一台以前开发过的电脑时，先删掉 `firmware/kernel/sdkconfig` 与 `firmware/rescue/sdkconfig`**：它们不进 git，已存在时 `sdkconfig.defaults` 的改动不会生效。12-01 就因此编出超了分区的恢复固件。
- 恢复固件字库按字号瘦身：界面字面量只用 20 号显示的写 `UI_T20("…")`，最大 24 号的写 `UI_T24("…")`（`components/stick_ui/src/ui_priv.h`），`tools/gen_font.py` 据此把这些字移出大字号子集。标错字号，恢复固件里会显示方框。

## 7. 保管

`secrets/signing_key.pem` 能签出设备认的固件，`devices.json` 能控制设备。拷到新电脑后另存一份备份，**再把 U 盘上的删掉**（U 盘上旧的迁移包 `esp-stick-2026-11-30/`、`esp-stick-2026-12-01/` 里也各有一份）。丢了签名密钥就只能 USB 重刷恢复固件换钥。
