// 首页的文字（src/components/pages/Home.astro）。英文版在 ../en/home.ts，键必须一一对应（构建时核对）。
// 名字以 Html 结尾的值是 HTML 片段（含 <b>、<code>、<a>），页面用 set:html 输出；{name} 是页面里替换的占位。
export default {
  meta: {
    title: '键灵 Keyling · 给 Agent 一双手',
    description: '键灵 Keyling 是开源的 USB 键盘鼠标固件与主机工具：插上电脑免驱可用，连上 Wi-Fi 由脚本或 AI Agent 驱动。按时间线准时执行，输出可核对，随时急停。',
  },
  hero: {
    chip: '开源 · MIT',
    fwChip: '固件 {version}',
    titleHtml: '给 Agent <em>一双手</em>',
    lead: '键灵 Keyling 把一块 ESP32-S3 开发板变成 Wi-Fi 可编程的 USB 键盘鼠标。插上电脑免驱可用，由脚本或 AI Agent 经局域网驱动。',
    install: '在线安装',
    docs: '阅读文档',
    github: 'GitHub',
    need: '运行在微雪 ESP32-S3-LCD-1.47 开发板上，在浏览器里即可完成安装。',
  },
  device: {
    title: '键灵设备示意图',
    desc: '一块带横屏的小型开发板，左端是 USB-A 插头。屏幕显示输出中的画面：四周琥珀色描边，左边是 47% 的进度环，右边是宏「画图测试」、第 128/271 步与刚发出的 Ctrl + S。',
    legendOutput: '琥珀色描边：正在输出',
    legendInput: '进度环：走到第几步',
    legendStatus: '绿点：宏正在运行',
  },
  how: {
    eyebrow: '工作方式',
    title: '对电脑来说，它就是一副键盘鼠标',
    sub: '指令走局域网，输入走 USB。电脑上不装驱动，不装任何软件。',
    host: { title: '脚本 / Agent', text: '命令行 stick、MCP 服务、HTTP 接口' },
    wifi: { name: 'Wi-Fi', text: 'HTTP，逐请求签名' },
    device: { title: '键灵', text: '按时间线执行，租约到期自动松手' },
    usb: { name: 'USB', text: '标准 HID 键盘与鼠标' },
    pc: { title: '电脑', text: '识别为普通键盘鼠标，免驱' },
    points: [
      '设备是复合 HID：键盘、鼠标、多媒体键。它发出的按键与真人按下的没有区别。',
      '控制接口逐请求 HMAC 签名。密钥在配对时发放，配对要有人在设备上按键允许。',
      '输出前必须解锁。屏幕同步画出正在输出的内容，按一下 BOOT 立即停止。',
      '宏存在设备上：单击 BOOT 即可运行，不需要主机在线。',
    ],
  },
  use: {
    eyebrow: '三种用法',
    title: '宏键盘、Agent 的手、可编程设备',
    macro: {
      title: '宏键盘',
      text: '在设备网页的积木编辑器里拼出点按、打字、等待、点击与重复，保存到设备。单击 BOOT 运行，双击换下一个。',
      tagsLabel: '积木示例',
      tags: ['点按 Ctrl+A', '打字 hello', '等待 500', '重复 3'],
      macros: '宏',
    },
    agent: {
      title: 'Agent 的手',
      textHtml: 'MCP 服务 <code>stick-mcp</code> 把设备状态、键盘鼠标动作、宏、监视页与截屏交给 Agent。工具与命令行一一对应。',
      tagsLabel: '工具示例',
      agent: '接入 AI Agent',
      sdk: '软件层 SDK',
    },
    device: {
      title: '可编程设备',
      textHtml: 'Lua 应用存在设备上，推送后热加载。HTTP 接口与命令行 <code>stick</code> 覆盖设备、宏、文件与键盘鼠标输出。',
      tagsLabel: '接口示例',
      lua: 'Lua 应用',
      http: 'HTTP 接口',
      cli: '命令行',
    },
  },
  web: {
    eyebrow: '设备网页',
    title: '浏览器打开设备地址，就能管它',
    sub: '网页存在设备上，不用联网，电脑上不装软件。配对之后可以编辑宏、调试接口、改设置。',
    tabsLabel: '设备网页的各页',
    fullSize: '看原图',
    pages: {
      edit: { name: '积木编辑器', alt: '积木编辑器：左边积木箱，中间是「开始」下面的一串积木，右边是 JSON', text: '拖放积木：键盘、鼠标、等待、重复。可以录键、对照 JSON 字段名，随时试运行。' },
      macros: { name: '宏', alt: '宏列表：设备上四个宏、TF 卡上一个，当前宏带 BOOT 标记', text: '设备与 TF 卡上的宏。设为当前的那个由 BOOT 运行。' },
      home: { name: '首页', alt: '首页：设备地址与 Wi-Fi、当前宏、接入 Agent 的提示语', text: '设备状态、当前宏，以及一段可以直接复制给 Agent 的接入提示。' },
      api: { name: '接口', alt: '接口页：左边是接口列表，右边是 /v1/info 的返回', text: '全部接口的说明，可以在线发请求、看返回。' },
      settings: { name: '设置', alt: '设置页：Wi-Fi、宏播放器、配对、时间与时区、设备与固件', text: '记住的 Wi-Fi、宏播放器开机启动、配对、时区与固件信息。' },
      guide: { name: '说明', alt: '说明页：这是什么、BOOT 键的手势表、宏、安全须知', text: 'BOOT 手势、宏的规则与安全须知，随设备带着。' },
    },
    note: '按 1440×900 的桌面窗口截图，点图看原图。图里的设备编号、地址与 Wi-Fi 名是示例。',
  },
  screens: {
    eyebrow: '设备界面',
    title: '状态都在这块屏上',
    sub: '1.47 寸，320×172 像素。联没联网、在不在输出、停在哪一步，看一眼就知道。',
    items: {
      home: { name: '主页', alt: '主页：大号时钟、日期，下方胶囊里是设备地址', text: '时间、日期与设备地址。' },
      macro: { name: '宏就绪', alt: '宏就绪：当前宏「画图测试」，单次，271 步，单击 BOOT 运行、双击切换', text: '当前宏与步数。单击 BOOT 运行，双击换下一个。' },
      monitor: { name: '输出中', alt: '输出中：进度环 47%，第 128/271 步，最后一个键 Ctrl + S，整屏琥珀色描边', text: '整屏琥珀色描边，进度、当前步与刚发出的键。按 BOOT 急停。' },
      stopped: { name: '急停之后', alt: '停止面板：已停止，停在第 12 轮 3/7 保存，再单击 BOOT 从第 1 步开始', text: '写明停在哪一步，键已全部松开。' },
      provision: { name: '配网', alt: '配网页：二维码、热点名、8 位密码与配网页地址', text: '手机扫码连上设备热点，在网页上选 Wi-Fi。' },
      pairAgent: { name: '配对请求', alt: '配对请求：来自 Claude Code，显示 4 位数字，单击 BOOT 允许、双击拒绝', text: '核对 4 位数字，单击 BOOT 允许，双击拒绝。' },
    },
    styles: {
      title: '三种界面风格',
      sub: '固件内置三套风格，在设备网页「设置 → 屏幕」里切换，立即生效。',
      default: '默认',
      more: '更换风格与亮度',
      moreHref: '/docs/hardware#屏幕设置',
      items: {
        b: { name: '柔光', text: '与官网同款的柔光底色，半透明玻璃卡片。', alts: ['柔光风格的主页', '柔光风格的输出中画面'] },
        a: { name: '极简', text: '纯黑底，大字排版，几乎不用边框。', alts: ['极简风格的主页', '极简风格的输出中画面'] },
        c: { name: '仪器', text: '点阵底、等宽字体与薄荷绿，像一台仪表。', alts: ['仪器风格的主页', '仪器风格的输出中画面'] },
      },
    },
    note: '图为真机截屏，设备编号与地址是示例。屏幕也可切换为英文。',
  },
  demo: {
    eyebrow: '实际效果',
    title: '271 步，画一只骑自行车的鹈鹕',
    sub: '仓库自带的示例宏「画图测试」。电脑上没有装任何软件，画和字都是设备经 USB 输出的。',
    resultAlt: '画图窗口里的结果：线条画的鹈鹕骑着自行车，下方打了一行中英文',
    resultCaption: '宏运行结束后的画图窗口（真机运行）。',
    sideTitle: '鼠标画线，键盘打字',
    sideText: '宏先打开画图，用鼠标一笔一笔画出轮廓，再用键盘打一行字。每一步在约定的时刻发出，单击 BOOT 开始，再按一下随时停。',
    screenAlt: '宏运行时的设备屏幕：单次模式，运行中，第 12 步，进度 40%',
    screenCaption: '运行时的设备屏幕（真机截屏）。',
    more: '宏的写法',
  },
  features: {
    eyebrow: '特性',
    title: '准时、看得见、停得下',
    sub: '设备只负责准时执行。按什么键、前台是哪个窗口，由你、宏或 Agent 决定。',
    timeline: { title: '按时间线准时执行', textHtml: '每条记录 6 字节，帧间隔最小 4 毫秒。设备按理想时刻排程，取整误差不累积；长序列分批下发不断档。' },
    verify: { title: '输出可核对', textHtml: '监视页画出电脑正在收到的按键、鼠标键与指针轨迹。Windows 上另有回环自检 <code>stick hid-check</code>，软件层 SDK 可在执行后逐项比对。' },
    stop: { title: '随时急停', textHtml: '输出中按下 BOOT：清空队列，松开所有键，上锁。解锁是 1–600 秒的租约，到期设备自动松手。' },
    status: { title: '状态一目了然', textHtml: '已解锁时状态栏出现键盘标志；输出期间整屏琥珀色描边，指示灯常亮；停下时写明原因。' },
    update: { title: '签名更新与自动回滚', textHtml: '内核更新校验签名，写入另一个槽。重启后 60 秒内未确认或期间崩溃，引导程序自动回到上一版本。' },
    rescue: { title: '恢复固件与救砖', textHtml: '恢复固件常驻，内核连续崩溃 3 次自动切入。按住 BOOT 插上 USB 进入芯片的下载模式，任何时候都能重装。' },
    sd: { title: 'TF 卡大宏', textHtml: '时间线文件放在 TF 卡上，设备边读边播，不经网络。单个文件最大 16 MB。' },
    web: { title: '设备自带网页', textHtml: '浏览器打开设备地址：编辑宏、在线调试接口、修改设置。同时提供主机工具安装包与给 Agent 的 <code>llms.txt</code>。' },
  },
  start: {
    eyebrow: '三步上手',
    title: '从一块新开发板到第一个宏',
    sub: '全程在浏览器里完成，不装开发环境。在线安装目前是测试版。',
    board: { title: '准备开发板', text: '微雪 ESP32-S3-LCD-1.47，USB-A 版。另需一台装有桌面版 Chrome 或 Edge 的电脑，以及 2.4 GHz Wi-Fi。' },
    install: { title: '在线安装', text: '按住 BOOT 键插上 USB，在安装页选「全新安装」。固件直接由浏览器写入，一两分钟完成。' },
    setup: { title: '配网与配对', text: '手机连上设备热点，填入 Wi-Fi。浏览器打开设备屏幕上的地址，单击 BOOT 允许配对。' },
    cta: '开始安装',
    more: '查看快速上手',
  },
  agent: {
    eyebrow: '交给 Agent',
    title: '一段提示语，Agent 自己接入',
    subHtml: '在设备网页首页复制接入提示语，发给支持 MCP 的 Agent。它读取设备上的 <code>llms.txt</code>，安装工具并请求配对；你在设备上单击 BOOT 允许。',
    rulesLabel: '写给 Agent 的规矩',
    rules: [
      '发任何按键前，先向用户确认前台窗口。',
      '默认只用标准 87 键；键盘设备不能直接输入中文。',
      '键盘鼠标工具只在用户要求时使用。',
    ],
    more: '接入 AI Agent',
    manualTitle: '手动接入 · PowerShell',
    manualCode: `# 确切的安装包文件名见 http://192.168.1.50/llms.txt
$dev = "http://192.168.1.50"
$whl = "$dev/sdk/stick-x.y.z-py3-none-any.whl"

# 配对：设备屏幕出现同样的 4 位数字时，单击 BOOT 允许
uvx --from $whl stick --url $dev pair --wifi --name "Claude Code"

# 注册成 MCP 服务
claude mcp add stick -e STICK_URL=$dev -- uvx --from $whl stick-mcp`,
    callsTitle: '一次典型调用 · MCP 工具',
    callsCode: `stick_info        {}
stick_monitor     {"status": {"state": "running", "title": "保存"}}
stick_hid_arm     {"seconds": 30}
stick_hid_send    {"actions": [{"tap": "S", "mods": ["ctrl"]}]}
stick_hid_disarm  {}`,
  },
  specs: {
    eyebrow: '规格',
    title: '硬件与固件',
    sub: '官方固件只支持这一块开发板。',
    rows: {
      board: { th: '开发板', tdHtml: '微雪 ESP32-S3-LCD-1.47，USB-A 版' },
      chip: { th: '芯片', tdHtml: 'ESP32-S3R8，双核，8 MB PSRAM，16 MB Flash' },
      screen: { th: '屏幕', tdHtml: '1.47 寸，172×320，ST7789<small>默认横屏 320×172：状态栏 24 像素，应用区 320×148</small>' },
      usb: { th: 'USB', tdHtml: 'USB-A 插头，芯片原生 USB<small>复合 HID：键盘、鼠标、多媒体键、绝对指针</small>' },
      wireless: { th: '无线', tdHtml: 'Wi-Fi，2.4 GHz' },
      storage: { th: '存储扩展', tdHtml: 'TF 卡槽，FAT 文件系统，支持热插拔' },
      io: { th: '指示与按键', tdHtml: '一颗 RGB 灯珠；BOOT 键' },
      firmware: { th: '固件构成', tdHtml: '恢复固件、内核 A / B 双槽、存储区<small>分区：恢复固件 1.5 MB，内核 3 MB × 2，存储区约 8.3 MB</small>' },
      stack: { th: '软件栈', tdHtml: 'ESP-IDF v6.1.1、LVGL 9.6.0、Lua 5.4.7' },
      host: { th: '主机工具', tdHtml: '命令行 <code>stick</code> 与 MCP 服务 <code>stick-mcp</code>，Python 实现<small>主机工具与 SDK 目前只在 Windows 上完整走通</small>' },
    },
    more: '设备与屏幕',
  },
  open: {
    eyebrow: '开源与边界',
    title: '全部开源，边界写明',
    mit: {
      title: 'MIT 许可',
      textHtml: '固件、设备协议、命令行、MCP 服务、SDK 与设备网页全部开源。第三方组件沿用各自的许可。',
      repo: 'GitHub 仓库',
      thirdParty: '第三方组件',
    },
    unlocked: {
      title: '不锁板',
      textHtml: '项目不烧 eFuse，不启用 Secure Boot 与 Flash 加密。任何时候都能经 USB 重刷，也可以换成自己签名的固件。',
      more: '更新与恢复',
    },
    layer: {
      title: '硬件层只做执行',
      textHtml: '拟人节奏、按屏幕坐标操作、前台窗口检查与执行后核对属于软件层 SDK <code>stick-sdk</code>。项目不做游戏内代操作。',
      more: '软件层 SDK',
    },
    safetyLabel: '安全提示',
    safetyHtml: '键灵能控制它所插入的电脑，谁能向设备发命令，谁就能操作这台电脑。只在你信任的局域网里使用，只操作你有权操作的电脑。详见 <a href="{safety}">安全与边界</a>。',
  },
  cta: {
    title: '现在开始',
    text: '准备一块开发板，在浏览器里装上固件。',
    install: '在线安装',
    quickStart: '快速上手',
  },
};
