---
title: Device and screen
summary: Board specs, the screens the device shows, screen style and brightness, the indicator light, every BOOT button gesture, the microSD card, and the two USB modes.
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
| Monitor screen | During keyboard and mouse output, covering the whole screen; see below |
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

The key just sent is drawn as keycaps, such as `Ctrl + S`; a mouse action is drawn as a mouse with a short description.

What the monitor screen shows:

| Source | How to set it |
|---|---|
| A Lua app (such as the macro player) | `monitor.set`; see [Lua apps](/en/docs/lua-apps) |
| The host | `stick monitor`, `POST /v1/monitor`, or the MCP tool `stick_monitor` set the name, status, step count, and progress; they come with a time limit and clear automatically when it expires |
| Nothing set | While the network source is armed or executing, **Live control** appears automatically: batch progress and the seconds left on the lease |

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

## Indicator light

The LED only reports safety and faults. It is normally off.

| Light | Meaning |
|---|---|
| Steady amber | Keyboard and mouse output in progress |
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
| Long press | Held for 0.8 seconds | Passed to the app. Not used by the macro player yet |
| Hold 5 seconds | Held for 5 seconds | Enters Wi-Fi setup; during Wi-Fi setup, holding 5 seconds again exits it |

A click takes effect 300 ms after release, because the device has to check for a second press.

### Reserved by the system

These take priority over apps and cannot be changed.

| When | Action | Effect |
|---|---|---|
| While armed, during output, or while the computer still has keys held down | Press | **Emergency stop**: the moment the button goes down, clears the queue, releases all keys and mouse buttons, and disarms, without waiting for gesture detection |
| While a pairing request is shown | Click / double-click | Allow / deny |
| Within the 2 seconds the boot screen shows **Press BOOT for rescue** | Press | Enters rescue firmware |
| Before plugging in USB | Hold, then plug in | Enters the chip's download mode, for installing firmware and unbricking |

The emergency-stop press doesn't count as any gesture; for how output resumes after an emergency stop, see [Safety and limits](/en/docs/safety).

## microSD card

The microSD card is an optional extension. Everything else works without one.

- The file system must be FAT. The device never formats a card automatically; if it can't mount one, it only reports why.
- Hot-plugging is supported.
- The device writes its own content only to the card's `/stick/` directory and leaves existing files alone.

| Use | Location on the card |
|---|---|
| Black-box log: logs from before a restart, power loss, or crash | `/stick/logs/` |
| Macros on the card | `/stick/data/macro/` |
| App data and assets | `/stick/data/<app ID>/` |
| Large timeline files that the device streams as it plays | Any path, for example `/stick/macros/` |

Manage files with `stick sd ls|get|put|rm`; see [The stick command line](/en/docs/cli).

## USB modes

The chip has only one USB interface, so keyboard and mouse and USB serial cannot exist at the same time.

| Mode | What appears on USB | Notes |
|---|---|---|
| `hid` | Keyboard, mouse, media keys, absolute pointer | Kernel default. The USB serial port disappears; updates, logs, and screenshots all go over Wi-Fi |
| `serial` | USB serial console | For debugging the kernel. Keyboard and mouse are unavailable |

- Switch with `stick usb hid` or `stick usb serial`; the device then restarts.
- Rescue firmware always keeps the USB serial port and provides no keyboard or mouse.
- The computer sees the device as `Keyling HID`, USB VID `303A`, PID `82F0`, with the device ID as its serial number.
- The absolute pointer maps only to the computer's primary display. Targets on secondary displays are handled by the [software-layer SDK](/en/docs/sdk).
