---
title: FAQ
summary: Common questions and fixes for installation, networking, pairing, key presses, macros, and using agents.
group: reference
order: 300
---

## Installation

### Which browsers are supported

Installing in the browser requires Web Serial support.

| Browser | Web installer |
|---|---|
| Chrome, Edge, Opera (desktop) | Yes |
| Firefox (desktop) | Version 151 and later |
| Safari, and every browser on iOS | No |

The device web app has no such requirement; it opens in common browsers on phones and computers.

### No serial port in the prompt, or I don't know which one to pick

- No serial port: the device is not in download mode. The kernel normally uses USB as a keyboard and mouse, with no serial port. Unplug it, then **hold down the BOOT button and plug it back in**.
- Several serial ports: pick the one that appeared after you plugged in with BOOT held. Unplug the device and see which entry disappears; that is the one.
- Still none: try a USB cable that carries data, or a different USB port.

### The screen stays dark after flashing

The device is still in download mode after writing finishes. Unplug it and plug it back in without holding BOOT.

### The screen shows Rescue mode after flashing

**Rescue mode** means the device booted into the rescue firmware instead of the kernel. The web installer is currently in beta; on real hardware, both clean install and update firmware only boot straight into the kernel after flashing, so this should not happen. For what to do, see [Updates and recovery](/en/docs/update-recovery), and please report it on [GitHub Issues](https://github.com/kk8o/keyling/issues).

### Can I use a different board

The official firmware supports only the Waveshare ESP32-S3-LCD-1.47. The screen, button and microSD card pins, and the partition table, are all defined for this board. Porting to another board means modifying and building the firmware yourself; the project does not support it.

### Which operating systems are supported

- **The controlled computer**: the device is a standard driverless USB keyboard and mouse.
- **Host tools and the SDK**: currently fully working only on Windows. Features such as post-run verification and loopback self-tests are Windows-only.
- **Building the firmware from scratch**: so far only done on Windows.

## Networking

### I can't find the device

1. Use the IP address shown on the device's home screen directly: `http://192.168.1.50`.
2. If `http://stick-xxxxxx.local/` doesn't open, use the IP instead. Some routers block mDNS.
3. Make sure the computer and the device are on the same network and subnet.
4. Give the address directly on the command line: `stick --url http://192.168.1.50 info`.

### The screen shows Offline

**Not connected** in place of the IP address, or **Offline** on the right of the home screen, means the device is not connected to Wi-Fi. Hold BOOT for 5 seconds to enter Wi-Fi setup and choose a network again.

### My Wi-Fi isn't listed during setup

The device supports 2.4 GHz only. 5 GHz networks don't appear in the list and can't be joined.

### The setup page doesn't pop up

After you join the device's hotspot, your phone usually opens the setup page automatically (an iPhone shows a sign-in window; some Android phones first show a **Sign in to network** notification, which you tap). If nothing pops up:

- Turn off mobile data and join the hotspot again. Some phones switch to mobile data when the hotspot has no internet, and then don't pop up the page.
- Open `http://192.168.4.1/` in your browser yourself.
- Devices with firmware older than 2026-12-02 never pop up the page; open it yourself.

### My phone dropped off the hotspot during setup

The device switches channels when it connects to the router, which kicks your phone off the hotspot. Check the device screen: if it shows an IP address, it worked; if the QR code is still there, it failed. Rejoin the hotspot and refresh the page to see why.

### I entered Wi-Fi setup but don't want to change networks

On the setup page, tap **Keep current network, close hotspot**, or hold BOOT on the device for 5 seconds again. If you do nothing, the device returns to a remembered network on its own after a while.

### The device's IP address changed

The router assigned a new address. Go by what the screen shows; to keep it fixed, reserve an address for the device in your router.

## Pairing

### Clicking BOOT didn't complete pairing

- A pairing request is valid for only 30 seconds; start a new one after it expires.
- While the device is sending output or is armed, pressing BOOT is an emergency stop, not an approval. Pair after the output finishes.
- Pairing over Wi-Fi is not available while the device is in the rescue firmware.

### The browser says the pairing key is wrong

The message **Pairing key mismatch. Pair again.** means the device's key has changed, for example after a clean install or after pairing again over the USB serial port. Pair this browser again.

### Can several browsers or computers be used at the same time

Yes. Pair each client once; they all receive the same key.

## Key presses and typing

### The typed text is wrong

- **English text is swallowed or a candidate window appears**: the computer's input method is in Chinese mode. Switch to English before running.
- **Symbols don't match**: the device sends keys according to the US keyboard layout. Set the computer's keyboard layout to US.

### Can it type Chinese

Not directly. A keyboard device can only send key presses; Chinese characters have to be composed by an input method on the computer.

### Keystrokes went into the wrong window

Keyling sends keystrokes to whichever window is in the foreground. Bring the target window to the foreground before running. The test run in the web app counts down 3 seconds first precisely to give you time to switch windows.

### The mouse position is wrong

- The **Move to** block in macros and the absolute pointer map only to the computer's **primary display**.
- **Move** is relative, so the actual distance depends on the computer's mouse acceleration settings. Use **Move to** for precise positioning.
- To work by coordinates on a secondary display, use the [software-layer SDK](/en/docs/sdk).

### Can I use F13–F24 or the numeric keypad

Macros, the host tools and the SDK accept only the standard 87-key set by default. F13–F24 and NumLock are enabled explicitly only for self-tests and drills.

### After the device restarts, a key stays held down on the computer

The device remembers which keys the computer sees as held. After it reconnects to the computer, it presses and releases those keys once more, and the computer returns to normal.

## Macros

### Clicking BOOT does nothing

- The macro player is not running. Open the device web app; the home page will say so. Click **Start**. You can turn on starting it at boot in **Settings**.
- No current macro is selected. On the **Macros** page, click **Set as current** on a macro.
- An agent or the CLI has armed output: pressing BOOT is then an emergency stop, and the macro player doesn't receive the click.
- You just triggered an emergency stop: press BOOT once more to resume; clicks after that run the macro.
- A click takes effect 0.3 seconds after release, so that it can be told apart from a double-click.

### The macro won't save

A macro can't be saved while any block is marked red. Common causes: a key name outside the 87-key set, Chinese characters in typed text, a random wait with min above max, a scroll of 0 notches, more than 500 steps, or a file larger than 16 KB.

### Do older macros still work

Yes. Macros in the v1 format are upgraded to v2 when read, and saved as v2. For the mapping, see [Macros](/en/docs/macros#v1-macros).

### The macro runs slower than expected

The macro player runs one step at a time, with an extra 10–20 ms between steps. For sequences that need precise timing, use a timeline; see [HTTP API](/en/docs/http-api).

### How do I stop immediately

Press BOOT once.

## Agents and the CLI

### The agent can't reach the device

- The device's IP address changed: update both the package address used when registering the MCP server and `STICK_URL`.
- The device is in the rescue firmware: keyboard and mouse, macros and pairing are all unavailable.
- Have the agent call `stick_info` and check the error code it returns.

### `hid_locked` error

Output is not armed, or the lease has expired. Arm it first: `stick hid-arm`, or `stick_hid_arm` for agents.

### `not_mounted` error

The computer hasn't recognized the keyboard and mouse: the device isn't plugged into the computer, the computer is asleep, or the device's USB mode is `serial`.

### JSON arguments fail in PowerShell

Windows PowerShell 5.1 strips double quotes from arguments passed to external programs. Pass the JSON on standard input instead:

```powershell
'[{"tap":"A"}]' | stick hid-send -
```

### Chinese text in command output is garbled

`stick` outputs UTF-8. When piping it to another program, make that program read UTF-8, for example `python -X utf8`.

## Other

### The device keeps restarting

Press BOOT within 2 seconds of the boot prompt appearing to enter the rescue firmware; the device also enters it automatically after the kernel crashes 3 times in a row. Then see [Updates and recovery](/en/docs/update-recovery).

### Do I need a microSD card

No. The microSD card is optional; it stores the black-box log, macro backups and large timeline files. The device never formats your card.

### The screen dimmed by itself

The backlight dims when idle and turns off after a longer idle period. It lights up again automatically when a system screen or the output indicator appears.

### Where do I report problems

[GitHub Issues](https://github.com/kk8o/keyling/issues).
