---
title: Quick start
summary: Install the firmware in the browser, set up Wi-Fi, open the device web app and pair, then run your first macro. No development environment required.
group: start
order: 10
---

## What you need

| Item | Requirement |
|---|---|
| Board | Waveshare ESP32-S3-LCD-1.47, USB-A version |
| Computer | Desktop Chrome or Edge |
| Wi-Fi | 2.4 GHz; an open network, or a password of 8–64 characters |
| Phone | To join the device's hotspot during Wi-Fi setup |

The computer and the device must be on the same local network.

## 1. Install in the browser

> **Note** The web installer is currently in beta. Both clean install and update firmware only have been verified on real hardware: after flashing, the device boots straight into the kernel and does not roll back. If the screen shows **Rescue mode** after step 4, see the end of this section.

1. Open [/en/install](/en/install) in Chrome or Edge.
2. **Hold down the BOOT button while plugging the board into a USB port on your computer** to enter download mode. The BOOT button is on the side at the USB plug end: on the right when the screen faces up and the plug points up.
3. Click **Clean install**, choose the serial port in the browser prompt, confirm as the install dialog asks, and wait a minute or two. The dialog is in English, and the page tells you which button to click at each step.
4. When writing finishes, unplug the board and plug it back in without holding BOOT.

The two install options:

| Option | What it writes | Existing data on the device |
|---|---|---|
| Clean install | Erases the entire flash, then writes the bootloader, partition table, rescue firmware, kernel and storage | All erased |
| Update firmware only | No erase; writes only the bootloader, partition table, rescue firmware and kernel | Keeps Wi-Fi, pairing key, apps and macros |

Use **Clean install** for a new board. For later upgrades, use **Update firmware only**; see [Updates and recovery](/en/docs/update-recovery).

If, after you plug it back in, the screen shows **Rescue mode** and the home screen says **Waiting for kernel push**, the device has stopped in the rescue firmware instead of booting the kernel. Please report it on [GitHub Issues](https://github.com/kk8o/keyling/issues); developers can follow the [Rescue firmware](/en/docs/update-recovery#rescue-firmware) section of Updates and recovery.

## 2. Set up Wi-Fi

![Setup screen: QR code, hotspot name, password](/assets/img/screens/provision.png "The screen when the device enters Wi-Fi setup")

When the device has no remembered Wi-Fi networks, it opens its setup hotspot at startup. The screen shows the hotspot name, an 8-character password and a Wi-Fi QR code. The hotspot name is the device ID, in the form `stick-xxxxxx`.

1. Scan the QR code with your phone, or join the hotspot manually.
2. Open `http://192.168.4.1/` in your phone's browser. The page does not open automatically; you have to open it yourself.
3. Choose your Wi-Fi network, enter the password and tap **Connect**.
4. The page shows the connection progress. Once connected, the screen shows the IP address, and the device's hotspot closes after 10 seconds.

The device has to switch channels while connecting, so your phone may briefly drop off the hotspot. This is normal. For failure reasons and fixes, see [Wi-Fi setup and networking](/en/docs/wifi).

## 3. Open the device web app and pair

![Pairing request: a 4-digit number, click BOOT to allow](/assets/img/screens/pair.png "The pairing request on the screen")

1. On your computer, open the address shown on the device screen in a browser, for example `http://192.168.1.50`. You can also use `http://stick-xxxxxx.local/`.
2. Click **Pair** (「配对」) in the top-right corner. The page shows a 4-digit number.
3. The device screen shows a pairing request with the same number. Check that they match, then **click BOOT** to allow. A double-click denies. The request is valid for 30 seconds.

An unpaired browser can only view status; editing macros and calling the API both require pairing first.

## 4. Your first macro

1. Go to the **Macros** (「宏」) page and click **New** (「新建」).
2. Enter a macro name, for example `hello`. Add a **Type** (「打字」) block and set its text to `hello`.
3. Click **Save** (「保存」), go back to the macro list, and click **Set as current** (「设为当前」) on this macro.
4. On your computer, open Notepad, bring it to the foreground, and switch your input method to English.
5. **Click the BOOT button on the device**. `hello` appears in Notepad.

While the macro runs, an amber outline appears around the edges of the screen, along with the macro name and progress.

> **Tip** If the page says the macro player is not running (「宏播放器没在运行」), click **Start** (「启动」). To have the device ready as soon as it powers on, click **Start on boot** (「开机自动启动」).

> **Warning** Keystrokes go to whichever window is in the foreground. Switch to the window you want to control before running. Pressing BOOT at any time triggers an emergency stop and releases all keys immediately.

## Next steps

- All macro blocks, loop mode and limits: [Macros](/en/docs/macros)
- Let an AI agent drive the device: [Connect an AI agent](/en/docs/agent)
- Leases, emergency stop and the pairing key: [Safety and limits](/en/docs/safety)
- All BOOT button gestures: [Hardware and buttons](/en/docs/hardware)
