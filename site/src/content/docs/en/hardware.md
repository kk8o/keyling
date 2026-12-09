---
title: Device and screen
summary: Board specs, the screens the device shows, screen style and brightness, time and time zone, the indicator light, every BOOT button gesture, the microSD card, and the USB modes (keyboard and mouse, gamepad, serial).
group: start
order: 20
---

## The board

Keyling runs on the Waveshare ESP32-S3-LCD-1.47 development board, USB-A version, which plugs straight into a computer's USB port.

| Item | Spec |
|---|---|
| Chip | ESP32-S3R8, 8 MB PSRAM |
| Flash | 16 MB |
| Screen | 1.47-inch, 172×320, ST7789 |
| Indicator light | One RGB LED |
| Storage expansion | microSD card slot |
| Connector | USB-A plug, native USB on the chip |
| Wireless | Wi-Fi, 2.4 GHz |

The official firmware supports only this board.

## Screen

![Home screen: time, date, IP address](/assets/img/screens/home.png "Home screen")

Landscape, 320×172. The home screen and the monitor screen fill the whole screen, with no status bar. The status bar takes the top 24 pixels and appears only on system screens and while a Lua app is in the foreground; the app area is then the 320×148 below it.

| Screen | When it appears |
|---|---|
| Home screen | Normally: time, date, and network status; the Soft glow style also shows the IP address |
| Monitor screen | During keyboard and mouse or gamepad output, covering the whole screen; see below |
| Stop panel | After an emergency stop or when an app stops, with the reason |
| System screens | Boot, Wi-Fi setup, pairing requests, receiving updates, find device, restarting |
| Toasts | One-off events: paired, update written, rolled back, app error, and so on |
| App screen | While a Lua app is in the foreground; fills the app area below the status bar |

For the safety indicators during output (live control, amber border, stop panel), see [Safety and limits](/en/docs/safety#visible-output).

### Monitor screen

![Monitor screen, ready: macro name, mode, step count, BOOT hint at the bottom](/assets/img/screens/real-macro-idle.png "Ready")
![Monitor screen, active: progress ring, current step, the key just sent, Press BOOT to stop](/assets/img/screens/monitor.png "Active")

During keyboard and mouse output, the monitor screen covers the whole screen. It has two layouts:

| Layout | Content |
|---|---|
| Ready | The name (such as the macro name), mode, step count, and source; a hint at the bottom such as click BOOT to run, double-click to switch |
| Active | A progress ring with a percentage (a keyboard or mouse icon when there is no progress), the name, the current step, the key just sent, and an amber **Press BOOT to stop**. Amber card edge and amber border around the whole screen |
| Done | Same layout as Ready, with a green check mark and **Done**. Shown when an app or the host sets the status to done |

The key just sent is drawn as keycaps, such as `Ctrl + S`; a mouse action is drawn as a mouse with a short description.

What the monitor screen shows:

| Source | How to set it |
|---|---|
| A Lua app (such as the macro player) | `monitor.set`; see [Lua apps](/en/docs/lua-apps) |
| The host | `stick monitor`, `POST /v1/monitor`, or the MCP tool `stick_monitor` set the name, status, step count, and progress; they come with a time limit (60 seconds by default, up to 1 hour), and the monitor screen closes as soon as it expires or is cleared; to keep it longer, set it again before it expires |
| Nothing set | While the network source is armed or executing, **Live control** appears automatically: batch progress and the seconds left on the lease; before any key is sent, the echo area shows **No keys yet** |

Stop panel: after an emergency stop (if output was actually in progress), a red-edged panel covers the screen for 4 seconds, showing **Stopped** and the reason (BOOT, Host, Lease, or USB); keys are released. When an app stops on its own (for example, a macro stopping partway), the panel stays up with two lines of explanation from the app.

## Screen settings

![Soft glow home screen](/assets/img/screens/home.png "Soft glow (default)")
![Minimal home screen](/assets/img/screens/style-a-home.png "Minimal")
![Instrument home screen](/assets/img/screens/style-c-home.png "Instrument")

Three screen styles:

| Style | Look |
|---|---|
| Soft glow | Default. Same colors and background as the website's dark theme; the home screen has an IP address pill |
| Minimal | Large type on black; the home screen shows only the time, date, and a network dot |
| Instrument | Monospaced type and a seconds scale; the home screen's label row shows network status and time zone |

A style changes only how the system UI looks: the home screen, monitor screen, system screens, status bar, toasts, and safety border. Screens drawn by apps don't change. Switching takes effect immediately, without a restart. The rescue firmware always uses Soft glow.

Backlight:

| Setting | Default |
|---|---|
| Brightness (10–100%) | 80% |
| Dim when idle | 1 minute, dimmed to 20% |
| Turn off when idle | 5 minutes |

Turning off the screen only turns off the backlight; the device keeps running. Pressing BOOT, a system screen or toast, or setting the monitor screen lights it up again.

To change them:

| Where | How |
|---|---|
| Device web app | **Settings → Screen**: **Style**, **Brightness**, **Dim when idle**, **Turn off when idle**; shortcut buttons **Always on**, **Power saving**, **Defaults** |
| Command line | `stick display`; with no options it only shows the current settings |
| MCP | `stick_display` |

```
stick display --style a           # a Minimal, b Soft glow, c Instrument
stick display --brightness 60
stick display --dim 30 --off 5m   # seconds, 5m, 1h; never = never
stick display --always-on         # never dim or turn off
stick display --default           # restore default brightness and idle times; keeps the style
```

## Time and time zone

Once on Wi-Fi, the device sets its clock automatically over NTP (`ntp.aliyun.com`, with `pool.ntp.org` as a fallback) and syncs again every hour. The board has no clock battery, so the time is lost when power is removed: after each power-up the device waits until it can sync over the network. Until then, the home screen shows the time in gray and **Time not set** in place of the date. The rescue firmware doesn't sync the time.

The time zone is stored on the device and survives restarts. Changes take effect immediately, without a restart. The time and date on the screen, `sys.date` in apps, timestamps in the black-box log, and file times on the microSD card all follow it. If it has never been set, the device uses China Standard Time (`Asia/Shanghai`). Daylight saving rules are stored together with the time zone, so the clock switches automatically when the time comes.

To set the time zone:

| Where | How |
|---|---|
| Device web app | **Settings → Time and time zone**: shows the device time, the device's time zone, and this computer's time zone; when they differ, one button sets the device to match the computer. The web app knows only common time zones; for any other, it points you to the command line |
| Command line | `stick tz` sets this computer's time zone, `stick tz Europe/London` sets the given one (IANA name), `stick tz --show` only displays it |
| MCP | `stick_tz` |

After `stick deploy` updates the kernel, the host tool also sets the device to this computer's time zone if the two differ.

After you change the time zone, the times of files already on the microSD card shift: FAT stores the local time at which a file was written, and the device converts it using the current time zone.

## Indicator light

The LED only reports safety and faults. It is normally off.

| Light | Meaning |
|---|---|
| Steady amber | Output in progress: keyboard and mouse, or the gamepad in gamepad mode |
| Slow amber flash | Rescue mode: the device is running rescue firmware |
| Blue breathing | Wi-Fi setup in progress |
| Fast cyan flash | Receiving an update |
| Red flashing | Fault, update failed, rolled back, or the last restart was abnormal |
| Fast white flash | Find device, or a pairing request is waiting |

## BOOT button

BOOT is the only usable button on the device. It sits on the side at the USB plug end; with the screen facing up and the plug pointing up, it is on the right. The board's RST button is not connected by default and cannot be used.

### Gestures

| Gesture | Condition | Effect |
|---|---|---|
| Click | Short press and release, with no second press within 300 ms | Passed to the app. Macro player: runs the current macro; a click while running stops and resets |
| Double-click | Second press within 300 ms of releasing the first | Passed to the app. Macro player: switches to the next macro |
| Long press | Held for 0.8 seconds | Passed to the app. The macro player ignores it, so after an emergency stop it only resumes the keys |
| Hold 5 seconds | Held for 5 seconds | Enters Wi-Fi setup; during Wi-Fi setup, holding 5 seconds again exits it |

A click takes effect 300 ms after release, because the device has to check for a second press.

### Reserved by the system

These take priority over apps and cannot be changed.

| When | Action | Effect |
|---|---|---|
| While armed, during output, or while the computer still has keys held down | Press | **Emergency stop**: the moment the button goes down, clears the queue, releases all keys and mouse buttons, and disarms, without waiting for gesture detection. In gamepad mode, the gamepad is reset to neutral |
| While a pairing request is shown | Click / double-click | Allow / deny |
| Within the 2 seconds the boot screen shows **Press BOOT for rescue** | Press | Enters rescue firmware |
| Before plugging in USB | Hold, then plug in | Enters the chip's download mode, for installing firmware and unbricking |

The emergency-stop press doesn't count as any gesture. After an emergency stop pauses the keys of an app on the device, the next click, double-click or long press first resumes them and is then passed to the app as usual: holding BOOT for about 1 second only resumes, while a click resumes and runs the current macro. See [Safety and limits](/en/docs/safety).

## microSD card

The microSD card is optional. Without one, the keyboard and mouse, macros, the device web page, apps, and updates all work as usual, and neither the screen nor the web page shows an error. A card adds the uses below.

### What the card is for

| Use | Location on the card | Without a card |
|---|---|---|
| Black-box log: one file per boot, so you can read the logs from before a restart, power loss, or crash | `/stick/logs/` | Only recent logs in memory (`stick logs`), lost on restart |
| Macros on the card: backups and long recordings | `/stick/data/macro/` | The **microSD card** group in the macro list shows **No microSD card**; macros on the device are unaffected |
| Large timeline files that the device streams as it plays, up to 16 MB each | Under `/stick/`, for example `/stick/macros/` (the host tools write only under `/stick/` by default) | The host sends long sequences over the network in batches |
| App data and assets (images and so on) | `/stick/data/<app ID>/` | An app's `sd.*` calls return `no_card` |

### Choosing and formatting a card

- The file system must be FAT32 (or FAT16). **exFAT is not supported.** Cards of 64 GB and larger usually ship as exFAT; such a card won't mount and the reason shows as not FAT. Format it as FAT32 on a computer first. Windows' built-in formatter doesn't offer FAT32 for cards over 32 GB, so a card of 32 GB or less is recommended.
- Capacity needs are small: the black box uses at most 256 MB, so a card of a few GB is plenty. Testing used a 4 GB SDHC card.
- The device never formats a card and never touches the files already on it. It writes its own content only under `/stick/`, and writing or deleting files through the command line or the API is limited to `/stick/` by default.

### Inserting and removing the card

- Insert the card before or after power-on; no restart is needed. The board has no card-detect pin, so the device notices the next time it uses the card: viewing device info and reading or writing card files both check for the card first, and the black box retries every 10 seconds, then catches up on this boot's log once a card appears.
- Removing the card doesn't restart the device, and nothing else is affected.
- The black box writes to the card once a second, so removing the card loses at most the last second or so of log lines. After you put it back, the device keeps writing the same file and records how many lines were lost in between.
- If you remove the card while a timeline on it is playing, the device stops playback at once and releases all keys (74 ms in testing).

### Checking the card's status

The screen doesn't show the card's status. Check it here:

| Where | Card present | No card, or can't mount |
|---|---|---|
| Device card on the device web page's home page | Capacity and used space | **No card** |
| `stick info` | `TF 卡 SDHC/SDXC 3.74 GB · 已用 …` (microSD, size, used) | `TF 卡 没插` (not inserted), `TF 卡 不是 FAT（不会自动格式化）` (not FAT; never formatted automatically) or `TF 卡 读写出错，下次访问重挂` (I/O error; remounts on next access) |
| `sd` in `GET /v1/info` | `present: true`, with capacity | `present: false`, with `reason` `no_card`, `not_fat` or `io_error` |

Without a card, the card endpoints return 503 `no_card` with the reason in `message`; see [HTTP API: microSD card](/en/docs/api/sd).

### Managing files on the card

Use `stick sd ls|get|put|rm`; see [The stick command line](/en/docs/cli). On the device web page's **Macros** page you can also move a macro to the card and back. To write or delete files outside `/stick/`, add `--outside` to the command.

## USB modes

The chip has only one USB interface, so the device is a keyboard and mouse, a gamepad, or a USB serial port: one at a time.

| Mode | What appears on USB | Notes |
|---|---|---|
| `hid` | Keyboard, mouse, media keys, absolute pointer | Keyboard and mouse mode, the kernel default. The USB serial port disappears; updates, logs, and screenshots all go over Wi-Fi |
| `xinput` | One XInput gamepad (Xbox 360 controller compatible): 15 buttons, two triggers, two sticks | Gamepad mode. No keyboard or mouse, and no USB serial port; only [gamepad macros](/en/docs/macros#gamepad-macros) are shown and can run |
| `serial` | USB serial console | For debugging the kernel. Keyboard, mouse, and gamepad are all unavailable |

- To switch between keyboard and mouse and gamepad, use the keyboard and gamepad icons at the right of the device web app's top bar, or **Settings → USB mode**; on the command line, `stick usb hid` or `stick usb xinput`; over MCP, `stick_usb`. The device then restarts, which takes about 5 seconds. There is no button on the device for switching.
- Serial mode can't be selected in the device web app; use `stick usb serial`.
- The mode is stored on the device and survives restarts and power cycles until you switch again. Switching goes over Wi-Fi, so you can always switch back from gamepad mode even though it has no keyboard or mouse.
- The device refuses to switch while output is armed or actions are still queued, and reports `busy`. Wrap up with `stick hid-lock` first, or wait for the queue to drain.
- Rescue firmware always keeps the USB serial port and provides no keyboard, mouse, or gamepad.
- In keyboard and mouse mode, the computer sees the device as `Keyling HID`, USB VID `303A`, PID `82F0`, with the device ID as its serial number.
- In gamepad mode, Windows uses its built-in driver, so there is nothing to install. Device Manager lists the device as `Xbox 360 Controller for Windows`; that name comes from the Windows driver. The device's home screen shows a **Gamepad** badge, and the monitor screen reads **Gamepad mode**.
- Arming, leases, and the emergency stop work the same way in gamepad mode; whenever output stops, the gamepad is reset to neutral. See [Safety and limits](/en/docs/safety#emergency-stop).
- The absolute pointer maps only to the computer's primary display. Targets on secondary displays are handled by the [software-layer SDK](/en/docs/sdk).
