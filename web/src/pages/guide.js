// 说明页：设备是什么、BOOT 手势、宏、手柄模式、安全须知、换网络与配网、语言、配对、给 Agent、恢复。静态内容（规则见 docs/interfaces.md 第 2 节、docs/web.md）。
// 中英两套各写完整的段落（L() 在渲染时取），不逐句拼。
import { html, Icon } from '../core/ui.js';
import { useStore } from '../core/store.js';
import { L } from '../core/i18n.js';

const Sec = ({ icon, title, children }) => html`<div class="card doc"><div class="row" style="margin-bottom:6px"><${Icon} n=${icon} /><h2>${title}</h2></div>${children}</div>`;

function Zh({ ip }) {
  return html`
    <${Sec} icon="guide" title="这是什么">
      <p>一块 Wi-Fi 可编程键盘：USB 插在电脑上，电脑把它当成普通的键盘和鼠标；也可以切成手柄模式，整个设备当一个手柄（见下面「手柄模式」）。两种用法：</p>
      <ul><li><b>宏</b>：设备上存好宏，单击 BOOT 运行，不用开电脑上的任何程序。</li>
        <li><b>实时控制</b>：Agent 或程序经 Wi-Fi 让它按键、移动鼠标，手柄模式下是按手柄键、推摇杆（「接口」页、命令行 <code>stick</code>、MCP）。</li></ul>
      <p>设备只负责准时按键；该按什么、前台是哪个窗口，由你、宏或 Agent 决定。</p><//>

    <${Sec} icon="macro" title="BOOT 键">
      <table class="gest"><tbody>
        <tr><td>单击</td><td>运行当前宏：单次宏跑一遍（跑着时单击停下）；循环宏开始，再单击停止并复位</td></tr>
        <tr><td>双击</td><td>换下一个宏，屏幕显示名字</td></tr>
        <tr><td>长按 0.8 秒</td><td>留给应用自己用</td></tr>
        <tr><td>按住 5 秒</td><td>进配网（换 Wi-Fi）</td></tr>
        <tr><td><b class="warn">输出中按下</b></td><td><b>急停</b>：按下那一刻立即松开所有键和鼠标键（手柄模式下是松开全部手柄键、摇杆回中），不等手势；之后再按一下恢复宏</td></tr>
        <tr><td>开机 2 秒内按下</td><td>进恢复固件（救急用）</td></tr>
        <tr><td>配对弹窗时</td><td>单击允许，双击拒绝</td></tr>
      </tbody></table>
      <p class="faint" style="font-size:12px">单击要等松开后 0.3 秒才算（看有没有第二下）。宏要靠宏播放器运行：「设置」里可以设成开机自动启动。</p><//>

    <${Sec} icon="play" title="宏">
      <ul><li>「宏」页列出设备与 TF 卡上的宏；<b>设为当前</b>的那个由 BOOT 运行。网页里只有设备上的宏能设为当前，拔了卡照样能用。</li>
        <li>宏是一份 JSON（键盘宏：点按、打字、多媒体、等待、鼠标、重复，字段名与 HID 接口相同），可以在「宏」页用积木编辑器拖积木新建和修改，也可以导入导出，或让 Agent 写好传上来。</li>
        <li>宏分<b>键盘宏</b>和<b>手柄宏</b>：键盘鼠标模式下只显示、只能运行键盘宏，手柄模式下只显示、只能运行手柄宏。两种模式各记各的当前宏，切过去用的是那个模式上次选的。</li>
        <li>键盘宏<b>只能打英文和符号</b>：键盘设备打不了中文（中文要经输入法）。</li>
        <li>运行时设备屏幕右边显示宏名、第几步和进度。</li></ul><//>

    <${Sec} icon="pad" title="手柄模式">
      <ul><li>顶栏右边的键盘 / 手柄图标：亮的是现在的模式，点另一个、确认后设备重启约 5 秒切过去（「设置 → USB 模式」也能切）。断电也保持。</li>
        <li>手柄模式下电脑认到的是一个 XInput 手柄（与 Xbox 360 手柄兼容），Windows 不用装驱动。这时<b>没有键盘鼠标</b>，要用键盘宏得切回去。设备屏幕右上角会显示「手柄」。</li>
        <li>手柄宏和键盘宏一样用积木写。积木有：按一下、按住、松开、连发、扳机；摇杆的推住、拨一下、搓招、转圈、摆动、轨迹；还有<b>同时</b>——几条轨一起做，比如左摇杆推着走、右摇杆转视角、同时连按一个键。</li>
        <li>时长可以写毫秒，也可以写帧（默认按每秒 60 帧）。编辑器里的<b>预览</b>不用连电脑，拖时间轴或逐帧看这个宏做出来的摇杆、扳机和按键。</li>
        <li>连续的动作（滑过去、转圈、连发）由设备自己每毫秒算一次，同一时刻的按键和摇杆一起到电脑。</li>
        <li>程序控制：命令行 <code>stick pad-send</code>、MCP <code>stick_pad_send</code>，写法和手柄宏的步骤相同。</li></ul><//>

    <${Sec} icon="key" title="安全须知">
      <ul><li>按键会打进电脑<b>当前在前台的窗口</b>，手柄动作操作的是前台的游戏或程序。运行前先切到要操作的窗口；网页里试运行会先倒数 3 秒。</li>
        <li>在联机游戏里用宏可能违反游戏的规则，用在哪里由你自己负责。</li>
        <li>随时按 BOOT 急停。程序控制时设备有「租约」：到期没续就自动上锁、松开所有键，程序崩了也不会卡键。</li>
        <li>网页、Agent 改东西前都要配对，配对必须有人在设备上按 BOOT 允许。</li></ul><//>

    <${Sec} icon="wifi" title="换网络">
      <ul><li>设备记住最近连过的 3 个网络，带到记住过的地方会自动连上。</li>
        <li>新网络：<b>按住 BOOT 5 秒</b>，屏幕出现热点二维码，手机扫码连上后一般会自动弹出配网页（没弹出就打开 <code>192.168.4.1</code>），选网络、填密码。页面会显示连接进度与结果。</li>
        <li>也可以在「设置 → Wi-Fi」里添加（设备会断开现在的网络去连新的）。设备只支持 2.4 GHz。</li></ul><//>

    <${Sec} icon="globe" title="语言">
      <ul><li>顶栏右边的 <b>English / 中文</b> 按钮切换语言；配对后同时切换设备屏幕。</li>
        <li>配网页右上角也能切换中文 / English，设备屏幕跟着换。</li></ul><//>

    <${Sec} icon="bot" title="给 Agent 用">
      <p>首页「接入 Agent」那句话发给 Claude 等 Agent 即可。它会读 <a href="/llms.txt" target="_blank">http://${ip}/llms.txt</a>，请求配对时你在设备上单击 BOOT 允许。</p><//>

    <${Sec} icon="set" title="出问题时">
      <ul><li>网页打不开：看设备屏幕上的 IP 是否变了；没有 IP 就是没联网，按住 BOOT 5 秒重新配网。</li>
        <li>设备反复重启：开机 2 秒内按 BOOT 进恢复固件，再重新装内核：在官网安装的设备到 keyling.dev/install 选「只更新固件」，自己编译固件的用 <code>stick deploy</code>。</li>
        <li>网页显示「网页工具未安装」：用 <code>stick www push</code> 装上。</li></ul><//>`;
}

function En({ ip }) {
  return html`
    <${Sec} icon="guide" title="What it is">
      <p>A programmable Wi-Fi keyboard. Plug it into a computer over USB and the computer sees an ordinary keyboard and mouse. It can also be switched to gamepad mode, where the whole device is one gamepad (see Gamepad mode below). Two ways to use it:</p>
      <ul><li><b>Macros</b>: store macros on the device and click BOOT to run one. Nothing needs to run on the computer.</li>
        <li><b>Live control</b>: an agent or program presses keys and moves the mouse over Wi-Fi (in gamepad mode: presses buttons and moves the sticks), through the API page, the <code>stick</code> command line or MCP.</li></ul>
      <p>The device only presses keys on time. What to press, and which window is in front, is up to you, the macro or the agent.</p><//>

    <${Sec} icon="macro" title="BOOT button">
      <table class="gest"><tbody>
        <tr><td>Click</td><td>Run the current macro. A Once macro runs once (click again to stop); a Loop macro starts, and another click stops and resets it</td></tr>
        <tr><td>Double-click</td><td>Next macro; its name appears on the screen</td></tr>
        <tr><td>Long press 0.8 s</td><td>Reserved for apps</td></tr>
        <tr><td>Hold 5 s</td><td>Wi-Fi setup (change network)</td></tr>
        <tr><td><b class="warn">Press during output</b></td><td><b>Emergency stop</b>: releases all keys and mouse buttons the moment you press (in gamepad mode: all buttons released, sticks centered), without waiting for a gesture. Press again to resume the macro</td></tr>
        <tr><td>Press within 2 s of power-on</td><td>Start rescue firmware (recovery)</td></tr>
        <tr><td>Pairing prompt</td><td>Click to allow, double-click to deny</td></tr>
      </tbody></table>
      <p class="faint" style="font-size:12px">A click counts 0.3 s after release, once no second press follows. Macros run in the macro player; you can set it to start on boot in Settings.</p><//>

    <${Sec} icon="play" title="Macros">
      <ul><li>The Macros page lists macros on the device and the microSD card. The one <b>set as current</b> runs on BOOT. Only macros on the device can be set as current, so they work with the card removed.</li>
        <li>A macro is a JSON file (keyboard macros: taps, text, media keys, waits, mouse actions and repeats, using the same field names as the HID API). Build and edit macros by dragging blocks in the block editor on the Macros page, import and export them, or have an agent write and upload one.</li>
        <li>There are <b>keyboard macros</b> and <b>gamepad macros</b>. Keyboard and mouse mode shows and runs only keyboard macros; gamepad mode shows and runs only gamepad macros. Each mode remembers its own current macro, so switching modes brings back the one you last chose there.</li>
        <li>Keyboard macros type <b>English letters and symbols only</b>: a keyboard device can’t type Chinese, which needs an input method.</li>
        <li>While a macro runs, the right side of the device screen shows its name, step and progress.</li></ul><//>

    <${Sec} icon="pad" title="Gamepad mode">
      <ul><li>The keyboard and gamepad icons at the right of the top bar: the lit one is the current mode. Click the other and confirm, and the device restarts (about 5 s) into that mode. Settings → USB mode does the same. The mode survives power-off.</li>
        <li>In gamepad mode the computer sees one XInput gamepad (Xbox 360 controller compatible); Windows needs no driver. There is <b>no keyboard or mouse</b> in this mode, so switch back to use keyboard macros. The device screen shows Gamepad at the top right.</li>
        <li>Gamepad macros are built from blocks like keyboard macros. Blocks: press, hold, let go, mash, trigger; for the sticks, push and hold, flick, motion, circle, wave and path; and <b>Together</b>, which runs several lanes side by side, for example walking with the left stick while turning the camera with the right and tapping a button.</li>
        <li>Durations can be milliseconds or frames (60 per second by default). <b>Preview</b> in the editor needs no computer: drag the timeline or step frame by frame to see the sticks, triggers and buttons the macro produces.</li>
        <li>Continuous motion (glides, circles, rapid presses) is computed on the device every millisecond, and buttons and sticks that change at the same moment reach the computer together.</li>
        <li>Program control: <code>stick pad-send</code> on the command line or <code>stick_pad_send</code> over MCP, written the same way as gamepad macro steps.</li></ul><//>

    <${Sec} icon="key" title="Safety">
      <ul><li>Keys go to the computer’s <b>foreground window</b>, and gamepad actions drive the game or program in front. Switch to the target window first; test runs from the web app count down 3 seconds.</li>
        <li>Using macros in online games may break a game’s rules. Where you use them is your responsibility.</li>
        <li>Press BOOT at any time for an emergency stop. Program control uses a lease: if it isn’t renewed, the device disarms and releases all keys, so a crashed program can’t leave keys stuck.</li>
        <li>The web app and agents must pair before changing anything, and pairing needs someone to press BOOT on the device.</li></ul><//>

    <${Sec} icon="wifi" title="Changing networks">
      <ul><li>The device saves the last 3 networks it joined and reconnects automatically when one is in range.</li>
        <li>New network: <b>hold BOOT for 5 seconds</b>. A hotspot QR code appears; scan it with your phone, and the setup page usually opens by itself (if not, open <code>192.168.4.1</code>); pick a network and enter the password. The page shows connection progress and the result.</li>
        <li>You can also add one in Settings → Wi-Fi; the device leaves the current network to join it. 2.4 GHz only.</li></ul><//>

    <${Sec} icon="globe" title="Language">
      <ul><li>Use the <b>English / 中文</b> button on the right of the top bar. Once paired, it also switches the device screen.</li>
        <li>The setup page has its own 中文 / English switch in the top right, which also switches the device screen.</li></ul><//>

    <${Sec} icon="bot" title="For agents">
      <p>Send the sentence under “Connect an agent” on the Home page to Claude or another agent. It reads <a href="/llms.en.txt" target="_blank">http://${ip}/llms.en.txt</a>; when it requests pairing, click BOOT on the device to allow.</p><//>

    <${Sec} icon="set" title="Troubleshooting">
      <ul><li>Web app won’t open: check whether the IP on the device screen changed. No IP means no network; hold BOOT for 5 seconds to run Wi-Fi setup again.</li>
        <li>Device keeps restarting: press BOOT within 2 seconds of power-on to start rescue firmware, then reinstall the kernel. If you installed from the website, go to keyling.dev/en/install and choose “Update firmware only”; if you build your own firmware, use <code>stick deploy</code>.</li>
        <li>The page says “网页工具未安装” (web app not installed): install it with <code>stick www push</code>.</li></ul><//>`;
}

export default function Guide() {
  const { info } = useStore();
  const ip = info?.wifi?.ip || location.host;
  return html`<h1 style="margin-bottom:16px">${L('说明', 'Help')}</h1><div class="stack">${L(html`<${Zh} ip=${ip} />`, html`<${En} ip=${ip} />`)}</div>`;
}
