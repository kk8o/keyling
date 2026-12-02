# 从零开始：做一台自己的键灵

从一块全新的开发板到能用命令行和 Agent 控制，大约一小时，大部分时间花在装 ESP-IDF 和第一次下载组件上。目前只在 Windows 上走通过。

## 0. 准备

| 东西 | 说明 |
|---|---|
| 开发板 | 微雪 ESP32-S3-LCD-1.47（USB-A 版） |
| 电脑 | Windows 10 / 11，和设备在同一个 2.4 GHz Wi-Fi 下 |
| Wi-Fi | 2.4 GHz；开放网络或 8–64 位密码 |

## 1. 装工具

| 工具 | 版本 | 装法 |
|---|---|---|
| Git | 任意新版 | <https://git-scm.com> |
| uv | 0.9 以上 | `winget install astral-sh.uv` |
| Node.js | 22 以上（构建设备网页） | `winget install OpenJS.NodeJS.LTS` |
| EIM | 0.23 以上 | `winget install Espressif.EIM-CLI` |
| ESP-IDF | **v6.1.1** | `eim install -i v6.1.1`，装完 `eim list` 应显示 `v6.1.1 (selected) [ok]` |

Python 不用另装，`uv` 会按项目要求自己准备。

## 2. 取代码

```powershell
git clone https://github.com/kk8o/keyling C:\Projects\keyling
cd C:\Projects\keyling
uv sync --project host
```

**仓库路径不能有空格**（比如放在 `C:\Users\张 三\` 下面不行）：ESP-IDF 的 `eim run` 会把带空格的路径拆断。下文的命令都在仓库根目录里跑；命令行写作 `stick`，实际是 `uv run --project host stick`。可以先设一个别名省事：

```powershell
function stick { uv run --project C:\Projects\keyling\host stick @args }
```

## 3. 生成固件签名密钥

```powershell
stick keygen
```

生成 `secrets/signing_key.pem`（RSA-3072）。构建时用它给固件签名，设备经 Wi-Fi 更新时验签，**只接受这把钥签的固件**。

- 它和配对密钥（`secrets/devices.json`）都不进 git（`.gitignore` 已排除 `secrets/`）。
- 另存一份备份。丢了这把钥，就只能按第 4 步用 USB 重刷恢复固件，换成新钥。
- 设备只做签名校验，不烧 eFuse、不开 Secure Boot，所以任何时候都能用 USB 重刷，板子不会被锁死。

## 4. USB 首刷恢复固件

1. **按住 BOOT 键插上 USB**，进芯片的下载模式。BOOT 在 USB 插头一端的侧边（屏幕朝上、插头朝上时在右侧）。
2. 在设备管理器里看它的串口号（如 `COM3`），然后：

   ```powershell
   stick usb-flash --port COM3 --build
   ```

   这一步会构建恢复固件，烧引导程序、分区表和恢复固件，然后经 USB 串口配对（把新的配对密钥写进设备、存进 `secrets/devices.json`）。第一次构建会按 `dependencies.lock` 下载组件，要联网，需要几分钟。
3. 烧完如果屏幕没亮、或者报 `pair_failed`，拔下再插上一次（这次不按 BOOT），再跑 `stick pair --port COM3`。

## 5. 配网

恢复固件没有记住任何 Wi-Fi，会马上打开配网热点，屏幕上显示热点名（就是设备编号，如 `stick-a1b2c3`）、8 位密码和一个 Wi-Fi 二维码。

1. 手机扫码或手动连上这个热点。
2. 手机一般会自动弹出配网页（强制门户，见 interfaces.md 第 2 节）；没弹出就在浏览器里打开 `http://192.168.4.1/`。
3. 选你的 Wi-Fi、填密码、提交。连上以后屏幕显示 IP，约 10 秒后热点自动关闭。

设备最多记住 3 个 Wi-Fi。以后换网络：**按住 BOOT 5 秒**重新进配网。Wi-Fi 密码只由人填：在配网页上用手机填，或配对后在设备网页「设置」里添加网络；主机工具与 Agent 不经手。

## 6. 经 Wi-Fi 装内核

```powershell
stick ls        # 应该能看到设备，模式 rescue
stick deploy    # 构建内核、上传、重启、健康检查、确认
stick tz        # 设备时区设成本机时区
```

内核默认把 USB 设成 HID：插着的那台电脑会多出一个键盘、一个鼠标，USB 串口随之消失。以后的更新、日志、截屏都走 Wi-Fi。

## 7. 设备网页

```powershell
cd web; npm install; cd ..
stick www build
stick www push
```

浏览器打开设备 IP（或 `http://stick-a1b2c3.local/`），能看到说明、接口调试和宏编辑器。

## 8. 试一下

```powershell
stick info
stick hid-check          # 设备插在本机时：真的按 F13–F24、来回动鼠标，用 Raw Input 逐项核对；运行期间别碰鼠标
stick hid-arm 60         # 解锁 60 秒
'[{"tap":"A"}]' | stick hid-send -
```

动作 JSON 从标准输入给（`-`），是因为 Windows PowerShell 5.1 把参数里的双引号传给外部程序时会吃掉；也可以写进文件再 `stick hid-send @动作.json`。

`hid-send` 的按键会打进**当前在前台的窗口**，先开个记事本放在前台。输出期间屏幕整圈琥珀色描边；解锁或输出期间按一下 BOOT 就会急停（约 20 毫秒生效）。

## 9. 接 Agent

仓库根目录的 `.mcp.json` 注册了两组 MCP 工具：`stick`（硬件层：状态、更新、HID、应用）和 `stick-sdk`（软件层：看窗口、执行计划、核对）。在仓库目录里打开支持 MCP 的 Agent（如 Claude Code）就能用。

别的电脑上的 Agent 也可以经 Wi-Fi 配对：浏览器打开设备网页，把首页「接入 Agent」卡片里的那段话复制给 Agent；它会读设备上的 `llms.txt`，配对时设备屏幕弹出 4 位数字，你单击 BOOT 允许（双击拒绝）。

## 10. 可选：应用用的完整中文字库

系统界面的字已经编进固件。Lua 应用要显示任意中文，需要往设备上放一份完整字库：

1. 从 [notofonts/noto-cjk](https://github.com/notofonts/noto-cjk/releases) 下载 Noto Sans SC 的可变字体 `NotoSansSC-VF.ttf`，放进 `out/fonts/`。
2. 生成并推送：

   ```powershell
   uv run --with fonttools python tools/gen_appfont.py
   stick fonts push
   stick reboot
   ```

## 出问题时

| 现象 | 办法 |
|---|---|
| `no_signing_key` | 还没跑 `stick keygen`（第 3 步） |
| `path_has_space` | 把仓库挪到不含空格的路径 |
| `usb-flash` 找不到串口或烧录失败 | 按住 BOOT 再插 USB，进下载模式后重试；换一根能传数据的线 |
| `pair_failed`（烧好了但配对失败） | 设备还停在下载模式：拔下再插上（不按 BOOT），然后 `stick pair --port COM3` |
| `uv run --with fonttools` 报 os error 32 | 杀毒软件在扫 uv 的缓存：设 `UV_CACHE_DIR` 换一个缓存目录再跑 |
| `stick ls` 看不到设备 | 电脑和设备不在同一网段，或路由器拦了 mDNS：用 `stick --url http://<设备 IP> info` |
| 设备换了 Wi-Fi 连不上 | 按住 BOOT 5 秒进配网，重新填 |
| 内核更新后起不来 | 60 秒内没确认会自动回滚到上一版；开机提示时 2 秒内按 BOOT 进恢复固件；最后还有第 4 步的 USB 重刷 |
| 看日志 | `stick logs`、`stick status`；崩溃用 `stick crash --decode` |

更多细节：设计 `docs/design.md`，设备协议 `docs/interfaces.md`，Lua 应用 `docs/lua.md`，设备网页 `docs/web.md`，SDK `sdk/README.md`。
