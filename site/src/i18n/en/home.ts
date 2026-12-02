// Home page strings (src/components/pages/Home.astro). Keys must match ../zh/home.ts exactly (checked at build time).
// Values whose names end in Html are HTML fragments (<b>, <code>, <a>) rendered with set:html; {name} is filled in by the page.
export default {
  meta: {
    title: 'Keyling · Give your agent a pair of hands',
    description: 'Keyling is open-source USB keyboard-and-mouse firmware and host tools. Plug it in and it works without drivers; connect it to Wi-Fi and drive it from scripts or AI agents. Timelines run on time, output can be verified, and you can stop it at any moment.',
  },
  hero: {
    chip: 'Open source · MIT',
    fwChip: 'Firmware {version}',
    titleHtml: 'Give your agent <em>a pair of hands</em>',
    lead: 'Keyling turns an ESP32-S3 board into a USB keyboard and mouse you can program over Wi-Fi. Plug it into a computer and it works without drivers, driven by scripts or AI agents over your local network.',
    install: 'Install',
    docs: 'Read the docs',
    github: 'GitHub',
    need: 'Runs on the Waveshare ESP32-S3-LCD-1.47 board. You install it right from your browser.',
  },
  device: {
    title: 'Illustration of a Keyling device',
    desc: 'A small board with a landscape screen and a USB-A plug on the left. The screen shows a macro being sent: an amber border, a progress ring at 47% on the left, and on the right the macro “Paint test”, step 128 of 271, and the last key sent, Ctrl + S.',
    legendOutput: 'Amber border: sending input',
    legendInput: 'Progress ring: how far it has got',
    legendStatus: 'Green dot: the macro is running',
  },
  how: {
    eyebrow: 'How it works',
    title: 'To your computer, it’s just a keyboard and mouse',
    sub: 'Commands arrive over your local network; input goes out over USB. No drivers or software to install on the computer.',
    host: { title: 'Script / agent', text: 'The stick CLI, MCP server, HTTP API' },
    wifi: { name: 'Wi-Fi', text: 'HTTP, every request signed' },
    device: { title: 'Keyling', text: 'Runs timelines and lets go when the lease expires' },
    usb: { name: 'USB', text: 'Standard HID keyboard and mouse' },
    pc: { title: 'Computer', text: 'Sees an ordinary keyboard and mouse, no drivers' },
    points: [
      'A composite HID device: keyboard, mouse and media keys. Its key presses are no different from a person’s.',
      'Every control request is signed with HMAC. The key is issued at pairing, and pairing needs a person to press the button on the device.',
      'Output must be armed first. The screen mirrors what is being sent, and one press of BOOT stops it immediately.',
      'Macros live on the device: click BOOT to run one, with no host online.',
    ],
  },
  use: {
    eyebrow: 'Three ways to use it',
    title: 'Macro keyboard, agent hands, programmable device',
    macro: {
      title: 'Macro keyboard',
      text: 'Snap together taps, typing, waits, clicks and repeats in the block editor of the device web app, then save to the device. Click BOOT to run; double-click to switch to the next macro.',
      tagsLabel: 'Example blocks',
      tags: ['tap Ctrl+A', 'type hello', 'wait 500', 'repeat 3'],
      macros: 'Macros',
    },
    agent: {
      title: 'Hands for your agent',
      textHtml: 'The <code>stick-mcp</code> MCP server gives an agent device status, keyboard and mouse actions, macros, the monitor screen and screenshots. Every tool matches a CLI command.',
      tagsLabel: 'Example tools',
      agent: 'Connect an AI agent',
      sdk: 'Software-layer SDK',
    },
    device: {
      title: 'Programmable device',
      textHtml: 'Lua apps live on the device and hot-reload when you push them. The HTTP API and the <code>stick</code> CLI cover the device, macros, files and keyboard and mouse output.',
      tagsLabel: 'Example APIs',
      lua: 'Lua apps',
      http: 'HTTP API',
      cli: 'CLI',
    },
  },
  web: {
    eyebrow: 'Device web app',
    title: 'Open the device’s address in a browser to manage it',
    sub: 'The web app is served by the device itself: no internet connection, nothing to install. Once paired, you can edit macros, try the API and change settings.',
    tabsLabel: 'Pages of the device web app',
    fullSize: 'View full size',
    pages: {
      edit: { name: 'Block editor', alt: 'Block editor: the toolbox on the left, the blocks under Start in the middle, the JSON on the right', text: 'Drag and drop blocks for keyboard, mouse, waits and repeats. Record keys, show the JSON field names, and test-run at any time.' },
      macros: { name: 'Macros', alt: 'Macro list: four macros on the device and one on the microSD card, with a BOOT badge on the current macro', text: 'Macros on the device and the microSD card. BOOT runs the one set as current.' },
      home: { name: 'Home', alt: 'Home page: device address and Wi-Fi, current macro, and the prompt for connecting an agent', text: 'Device status, the current macro, and a prompt you can copy straight to an agent.' },
      api: { name: 'API', alt: 'API page: the endpoint list on the left and the response from /v1/info on the right', text: 'Docs for every endpoint, with live requests and responses.' },
      settings: { name: 'Settings', alt: 'Settings page: Wi-Fi, macro player, pairing, time and time zone, device and firmware', text: 'Saved Wi-Fi networks, macro player start on boot, pairing, time zone and firmware info.' },
      guide: { name: 'Help', alt: 'Help page: what the device is, the BOOT gesture table, macros and safety notes', text: 'BOOT gestures, macro rules and safety notes, always at hand on the device.' },
    },
    note: 'Captured in a 1440×900 desktop window; click an image to view it full size. Device IDs, addresses and Wi-Fi names are examples.',
  },
  screens: {
    eyebrow: 'Device screen',
    title: 'Everything you need to know, on one screen',
    sub: '1.47 inches, 320×172 pixels. Online or not, sending or not, and which step it stopped at, all at a glance.',
    items: {
      home: { name: 'Home', alt: 'Home screen: a large clock and the date, with the device address in a pill below', text: 'Time, date and device address.' },
      macro: { name: 'Macro ready', alt: 'Macro ready: the current macro “Paint test”, once, 271 steps; click BOOT to run, double-click to switch', text: 'The current macro and its step count. Click BOOT to run it, double-click for the next one.' },
      monitor: { name: 'Sending', alt: 'Sending: progress ring at 47%, step 128 of 271, last key Ctrl + S, with an amber border around the screen', text: 'An amber border while sending, with progress, the current step and the last key sent. Press BOOT to stop.' },
      stopped: { name: 'After an emergency stop', alt: 'Stop panel: stopped at loop 12, step 3 of 7; click BOOT to restart', text: 'Shows the step where it stopped. All keys are released.' },
      provision: { name: 'Wi-Fi setup', alt: 'Wi-Fi setup screen: QR code, hotspot name, 8-digit password and setup page address', text: 'Scan the code to join the setup hotspot, then choose your Wi-Fi on the page.' },
      pairAgent: { name: 'Pairing request', alt: 'Pairing request from Claude Code showing a 4-digit number: click BOOT to allow, double-click to deny', text: 'Check the 4-digit number, then click BOOT to allow or double-click to deny.' },
    },
    styles: {
      title: 'Three screen styles',
      sub: 'The firmware has three built-in styles. Switch between them in the device web app under Settings → Screen; the change is immediate.',
      default: 'Default',
      more: 'Change style and brightness',
      moreHref: '/docs/hardware#screen-settings',
      items: {
        b: { name: 'Soft glow', text: 'The same soft glow as this website, with translucent glass cards.', alts: ['Soft glow style: home screen', 'Soft glow style: sending'] },
        a: { name: 'Minimal', text: 'Pure black, large type and almost no borders.', alts: ['Minimal style: home screen', 'Minimal style: sending'] },
        c: { name: 'Instrument', text: 'A dot-grid background, monospaced type and mint green, like a meter.', alts: ['Instrument style: home screen', 'Instrument style: sending'] },
      },
    },
    note: 'Real device screenshots; device IDs and addresses are examples. The screen can also be switched to Chinese.',
  },
  demo: {
    eyebrow: 'In action',
    title: 'A pelican riding a bicycle, in 271 steps',
    sub: 'The example macro 「画图测试」 (“Paint test”) from the repository. Nothing is installed on the computer: every line and every character comes from the device over USB.',
    resultAlt: 'The result in Paint: a line drawing of a pelican riding a bicycle, with a line of Chinese and English text below',
    resultCaption: 'Paint after the macro finished (run on real hardware).',
    sideTitle: 'The mouse draws, the keyboard types',
    sideText: 'The macro opens Paint, draws the outline stroke by stroke with the mouse, then types a line of text. Every step goes out at its scheduled time. Click BOOT to start, and press it again to stop at any point.',
    screenAlt: 'Device screen while the macro runs: run-once mode, running, step 12, 40% progress',
    screenCaption: 'The device screen during the run (captured on real hardware).',
    more: 'How to write macros',
  },
  features: {
    eyebrow: 'Features',
    title: 'On time, visible, and easy to stop',
    sub: 'The device’s job is to execute on time. Which keys to press and which window is in front is up to you, your macro or your agent.',
    timeline: { title: 'Timelines that run on time', textHtml: 'Each record is 6 bytes, with frames as little as 4 ms apart. The device schedules against ideal timestamps, so rounding errors never add up, and long sequences stream in batches without gaps.' },
    verify: { title: 'Verifiable output', textHtml: 'The monitor screen shows the keys, mouse buttons and pointer path the computer is receiving. On Windows there is also a loopback self-check, <code>stick hid-check</code>, and the software-layer SDK can check each step after a run.' },
    stop: { title: 'Emergency stop, any time', textHtml: 'Press BOOT during output to clear the queue, release every key and disarm. Arming is a lease of 1–600 seconds; when it expires, the device lets go on its own.' },
    status: { title: 'Status at a glance', textHtml: 'A keyboard icon in the status bar while armed. An amber border and a steady light during output. A stated reason whenever it stops.' },
    update: { title: 'Signed updates, automatic rollback', textHtml: 'Kernel updates are signature-checked and written to the other slot. If the new kernel isn’t confirmed within 60 seconds of rebooting, or crashes in that time, the bootloader returns to the previous version.' },
    rescue: { title: 'Rescue firmware and unbricking', textHtml: 'The rescue firmware is always installed and takes over after 3 kernel crashes in a row. Hold BOOT while plugging in USB to enter the chip’s download mode and reinstall at any time.' },
    sd: { title: 'Large macros on microSD', textHtml: 'Put timeline files on the microSD card and the device plays them as it reads, without the network. Up to 16 MB per file.' },
    web: { title: 'Built-in web app', textHtml: 'Open the device’s address in a browser to edit macros, try the API and change settings. It also serves the host tools package and an <code>llms.en.txt</code> for agents.' },
  },
  start: {
    eyebrow: 'Get started in three steps',
    title: 'From a new board to your first macro',
    sub: 'Everything happens in the browser, with no development environment. The web installer is currently in beta.',
    board: { title: 'Get the board', text: 'A Waveshare ESP32-S3-LCD-1.47, USB-A version. You also need a computer with desktop Chrome or Edge, and 2.4 GHz Wi-Fi.' },
    install: { title: 'Install in the browser', text: 'Hold the BOOT button while plugging in USB, then choose Clean install on the install page. The browser writes the firmware directly in a minute or two.' },
    setup: { title: 'Set up Wi-Fi and pair', text: 'Join the device’s hotspot from your phone and enter your Wi-Fi details. Open the address shown on the device screen in a browser, then click BOOT to allow pairing.' },
    cta: 'Start installing',
    more: 'Read the quick start',
  },
  agent: {
    eyebrow: 'Hand it to an agent',
    title: 'One prompt, and the agent connects itself',
    subHtml: 'Copy the connection prompt from the home page of the device web app and give it to an agent that supports MCP. The agent reads <code>llms.en.txt</code> on the device, installs the tools and requests pairing. You click BOOT on the device to allow it.',
    rulesLabel: 'Rules for agents',
    rules: [
      'Confirm the foreground window with the user before sending any keys.',
      'Stick to the standard 87-key set by default. A keyboard device cannot type Chinese directly.',
      'Use the keyboard and mouse tools only when the user asks.',
    ],
    more: 'Connect an AI agent',
    manualTitle: 'Manual setup · PowerShell',
    manualCode: `# The exact package file name is listed in http://192.168.1.50/llms.en.txt
$dev = "http://192.168.1.50"
$whl = "$dev/sdk/stick-x.y.z-py3-none-any.whl"

# Pair: when the device screen shows the same 4-digit number, click BOOT to allow
uvx --from $whl stick --url $dev pair --wifi --name "Claude Code"

# Register as an MCP server
claude mcp add stick -e STICK_URL=$dev -- uvx --from $whl stick-mcp`,
    callsTitle: 'A typical call sequence · MCP tools',
    callsCode: `stick_info        {}
stick_monitor     {"status": {"state": "running", "title": "Save"}}
stick_hid_arm     {"seconds": 30}
stick_hid_send    {"actions": [{"tap": "S", "mods": ["ctrl"]}]}
stick_hid_disarm  {}`,
  },
  specs: {
    eyebrow: 'Specs',
    title: 'Hardware and firmware',
    sub: 'The official firmware supports this one board.',
    rows: {
      board: { th: 'Board', tdHtml: 'Waveshare ESP32-S3-LCD-1.47, USB-A version' },
      chip: { th: 'Chip', tdHtml: 'ESP32-S3R8, dual-core, 8 MB PSRAM, 16 MB flash' },
      screen: { th: 'Display', tdHtml: '1.47-inch, 172×320, ST7789<small>Landscape 320×172 by default: 24-pixel status bar, 320×148 app area</small>' },
      usb: { th: 'USB', tdHtml: 'USB-A plug, native USB on the chip<small>Composite HID: keyboard, mouse, media keys, absolute pointer</small>' },
      wireless: { th: 'Wireless', tdHtml: 'Wi-Fi, 2.4 GHz' },
      storage: { th: 'Storage', tdHtml: 'microSD card slot, FAT file system, hot-pluggable' },
      io: { th: 'Light and buttons', tdHtml: 'One RGB LED; BOOT button' },
      firmware: { th: 'Firmware layout', tdHtml: 'Rescue firmware, kernel slots A / B, storage<small>Partitions: rescue firmware 1.5 MB, kernel 3 MB × 2, storage about 8.3 MB</small>' },
      stack: { th: 'Software stack', tdHtml: 'ESP-IDF v6.1.1, LVGL 9.6.0, Lua 5.4.7' },
      host: { th: 'Host tools', tdHtml: 'The <code>stick</code> CLI and the <code>stick-mcp</code> MCP server, written in Python<small>The host tools and SDK are currently fully tested on Windows only</small>' },
    },
    more: 'Device and screen',
  },
  open: {
    eyebrow: 'Open source and limits',
    title: 'Fully open, with clear limits',
    mit: {
      title: 'MIT License',
      textHtml: 'The firmware, device protocol, CLI, MCP server, SDK and device web app are all open source. Third-party components keep their own licenses.',
      repo: 'GitHub repository',
      thirdParty: 'Third-party components',
    },
    unlocked: {
      title: 'No lock-in',
      textHtml: 'The project never burns eFuses and does not enable Secure Boot or flash encryption. You can always reflash over USB, or switch to firmware signed with your own key.',
      more: 'Updates and recovery',
    },
    layer: {
      title: 'The hardware layer only executes',
      textHtml: 'Human-like timing, actions by screen coordinates, foreground window checks and post-run verification belong to the software-layer SDK, <code>stick-sdk</code>. The project does not do in-game automation.',
      more: 'Software-layer SDK',
    },
    safetyLabel: 'Safety',
    safetyHtml: 'Keyling controls the computer it is plugged into: anyone who can send commands to the device can operate that computer. Use it only on a local network you trust, and only on computers you are allowed to operate. See <a href="{safety}">Safety and limits</a>.',
  },
  cta: {
    title: 'Get started',
    text: 'Get a board and install the firmware from your browser.',
    install: 'Install',
    quickStart: 'Quick start',
  },
};
