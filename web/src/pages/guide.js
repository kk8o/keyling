// 说明页：设备是什么、BOOT 手势、宏、安全须知、换网络与配网、配对、给 Agent、恢复。静态内容（规则见 docs/interfaces.md 第 2 节、docs/web.md）。
import { html, Icon } from '../core/ui.js';
import { useStore } from '../core/store.js';

const Sec = ({ icon, title, children }) => html`<div class="card doc"><div class="row" style="margin-bottom:6px"><${Icon} n=${icon} /><h2>${title}</h2></div>${children}</div>`;

export default function Guide() {
  const { info } = useStore();
  const ip = info?.wifi?.ip || location.host;
  return html`<h1 style="margin-bottom:16px">说明</h1><div class="stack">
    <${Sec} icon="guide" title="这是什么">
      <p>一块 Wi-Fi 可编程键盘：USB 插在电脑上，电脑把它当成普通的键盘和鼠标。两种用法：</p>
      <ul><li><b>宏</b>：设备上存好宏，单击 BOOT 运行，不用开电脑上的任何程序。</li>
        <li><b>实时控制</b>：Agent 或程序经 Wi-Fi 让它按键、移动鼠标（「接口」页、命令行 <code>stick</code>、MCP）。</li></ul>
      <p>设备只负责准时按键；该按什么、前台是哪个窗口，由你、宏或 Agent 决定。</p><//>

    <${Sec} icon="macro" title="BOOT 键">
      <table class="gest"><tbody>
        <tr><td>单击</td><td>运行当前宏：单次宏跑一遍（跑着时单击停下）；LOOP 宏开始，再单击停止并复位</td></tr>
        <tr><td>双击</td><td>换下一个宏，屏幕显示名字</td></tr>
        <tr><td>长按 0.8 秒</td><td>留给应用自己用</td></tr>
        <tr><td>按住 5 秒</td><td>进配网（换 Wi-Fi）</td></tr>
        <tr><td><b class="warn">输出中按下</b></td><td><b>急停</b>：按下那一刻立即松开所有键和鼠标键，不等手势；之后再按一下恢复宏</td></tr>
        <tr><td>开机 2 秒内按下</td><td>进恢复固件（救急用）</td></tr>
        <tr><td>配对弹窗时</td><td>单击允许，双击拒绝</td></tr>
      </tbody></table>
      <p class="faint" style="font-size:12px">单击要等松开后 0.3 秒才算（看有没有第二下）。宏要靠宏播放器运行：「设置」里可以设成开机自动启动。</p><//>

    <${Sec} icon="play" title="宏">
      <ul><li>「宏」页列出设备与 TF 卡上的宏；<b>设为当前</b>的那个由 BOOT 运行。网页里只有设备上的宏能设为当前，拔了卡照样能用。</li>
        <li>宏是一份 JSON（按键、打字、等待、鼠标、重复），可以在「宏」页用积木编辑器新建和修改，也可以导入导出，或让 Agent 写好传上来。</li>
        <li><b>只能打英文和符号</b>：键盘设备打不了中文（中文要经输入法）。</li>
        <li>运行时设备屏幕右边显示宏名、第几步和进度。</li></ul><//>

    <${Sec} icon="key" title="安全须知">
      <ul><li>按键会打进电脑<b>当前在前台的窗口</b>。运行前先切到要操作的窗口；网页里试运行会先倒数 3 秒。</li>
        <li>随时按 BOOT 急停。程序控制时设备有「租约」：到期没续就自动上锁、松开所有键，程序崩了也不会卡键。</li>
        <li>网页、Agent 改东西前都要配对，配对必须有人在设备上按 BOOT 允许。</li></ul><//>

    <${Sec} icon="wifi" title="换网络">
      <ul><li>设备记住最近连过的 3 个网络，带到记住过的地方会自动连上。</li>
        <li>新网络：<b>按住 BOOT 5 秒</b>，屏幕出现热点二维码，手机扫码连上后打开 <code>192.168.4.1</code> 选网络、填密码。页面会显示连接进度与结果。</li>
        <li>也可以在「设置 → Wi-Fi」里添加（设备会断开现在的网络去连新的）。设备只支持 2.4 GHz。</li>
        <li>配网页右上角可切换中文 / English，设备屏幕跟着换；之后在「设置 → 屏幕语言」里改。</li></ul><//>

    <${Sec} icon="bot" title="给 Agent 用">
      <p>首页「接入 Agent」那句话发给 Claude 等 Agent 即可。它会读 <a href="/llms.txt" target="_blank">http://${ip}/llms.txt</a>，请求配对时你在设备上单击 BOOT 允许。</p><//>

    <${Sec} icon="set" title="出问题时">
      <ul><li>网页打不开：看设备屏幕上的 IP 是否变了；没有 IP 就是没联网，按住 BOOT 5 秒重新配网。</li>
        <li>设备反复重启：开机 2 秒内按 BOOT 进恢复固件，再重新装内核：在官网安装的设备到 keyling.dev/install 选「只更新固件」，自己编译固件的用 <code>stick deploy</code>。</li>
        <li>网页显示「网页工具未安装」：用 <code>stick www push</code> 装上。</li></ul><//>
  </div>`;
}
