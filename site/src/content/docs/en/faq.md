---
title: FAQ and troubleshooting
summary: Common questions and fixes for installation, networking, pairing, the device web app, key presses, the gamepad, macros, agents, updates and recovery.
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
- Several serial ports: pick the one that appeared after you plugged in with BOOT held. Unplug the device; the entry that disappears is the one.
- Still none: try a USB cable that carries data, or a different USB port.

### The screen stays dark after flashing or plugging in

The device is still in download mode. Unplug it and plug it back in without holding BOOT.

### The screen shows Rescue mode after flashing

The device stopped in the rescue firmware. For what to do, see [Rescue firmware](/en/docs/update-recovery#rescue-firmware), and please report it on [GitHub Issues](https://github.com/kk8o/keyling/issues).

### Can I use a different board

The official firmware supports only the Waveshare ESP32-S3-LCD-1.47; its pins and partition table are defined for this board. Porting to another board means changing the firmware yourself; the project does not support it.

### Which operating systems are supported

- **The controlled computer**: the device is a standard driverless USB keyboard and mouse. Gamepad mode uses XInput, with the driver built into Windows; so far it has been tested only on Windows.
- **Host tools and the SDK**: currently fully working only on Windows. Post-run verification and loopback self-tests are Windows-only.
- **Building the firmware from scratch**: so far only done on Windows.

## Networking

### I can't find the device

- Use the IP address directly, for example `http://192.168.1.50`. The Soft glow home screen shows it; with other styles, run `stick ls`. If the `.local` address doesn't open, use the IP too.
- The computer and the device must be on the same network.
- Give the address on the command line: `stick --url http://192.168.1.50 info`.

For more, see [Find the device's address](/en/docs/wifi#find-the-devices-address).

### The screen shows Not connected

**Not connected** in place of the IP address means the device is not connected to Wi-Fi. Hold BOOT for 5 seconds to enter Wi-Fi setup and choose a network again.

### My Wi-Fi isn't listed during setup

The device supports 2.4 GHz only; 5 GHz networks don't appear in the list.

### The setup page doesn't pop up

- Turn off mobile data and join the hotspot again. Some phones switch to mobile data when the hotspot has no internet, and then don't pop up the page.
- Open `http://192.168.4.1/` in your browser yourself.
- Older firmware never pops up the page; open it yourself.

### My phone dropped off the hotspot during setup

The device switches channels when it connects to the router, which kicks your phone off the hotspot. Check the device screen: if it shows an IP address, it worked; if the QR code is still there, it failed. Rejoin the hotspot and refresh the page to see why.

### I entered Wi-Fi setup but don't want to change networks

On the setup page, tap **Keep current network, close hotspot**, or hold BOOT on the device for 5 seconds again. If you do nothing, the device returns to a remembered network after a while.

### The device's IP address changed

The router assigned a new address. Go by what the screen shows; to keep it fixed, reserve an address for the device in your router.

## Pairing

### Clicking BOOT didn't complete pairing

- A pairing request is valid for only 30 seconds; start a new one after it expires.
- While the device is sending output or is armed, pressing BOOT is an emergency stop, not an approval. Pair after the output finishes.
- Pairing over Wi-Fi is not available while the device is in the rescue firmware.

### The message Pairing key mismatch. Pair again.

The device's key has changed, for example after a clean install or after pairing again over the USB serial port. Pair this browser or client again.

### Can several browsers or computers be used at the same time

Yes. Pair each client once; they all receive the same key.

## Device web app

### The web app won't open

The device's IP may have changed: check the address on the Soft glow home screen, or run `stick ls`. If the device isn't connected, hold BOOT for 5 seconds to set up Wi-Fi again.

### The page shows Web app not installed

There are no web app files in storage. Reinstall with **Clean install** on the website, which erases the data on the device; developers run `stick www push`.

### The top-right corner shows Offline

The browser can't reach the device. Check that the computer and the device are still on the same network.

## Key presses and typing

### The typed text is wrong

- **English text is swallowed or a candidate window appears**: the computer's input method is in Chinese mode. Switch to English before running.
- **Symbols don't match**: the device sends keys according to the US keyboard layout. Set the computer's keyboard layout to US.

### Can it type Chinese

Not directly. A keyboard device can only send key presses; Chinese characters have to be composed by an input method on the computer.

### Keystrokes went into the wrong window

Keyling sends keystrokes to the foreground window. Bring the target window to the foreground before running; the test run in the web app counts down 3 seconds first to give you time to switch.

### The mouse position is wrong

- The **Move to** block in macros and the absolute pointer map only to the computer's **primary display**.
- **Move** is relative, so the actual distance depends on the computer's mouse acceleration settings. Use **Move to** for precise positioning.
- To work by coordinates on a secondary display, use the [software-layer SDK](/en/docs/sdk).

### Can I use F13–F24 or the numeric keypad

Macros, the host tools and the SDK accept only the standard 87-key set by default. F13–F24 and NumLock are enabled explicitly only for self-tests and drills.

### After the device restarts, a key stays held down on the computer

The device remembers which keys the computer sees as held. After it reconnects to the computer, it presses and releases those keys once more, and the computer returns to normal.

## Gamepad

### Can it be a keyboard and a gamepad at the same time

No. It is one mode at a time: keyboard and mouse, or gamepad. Switching restarts the device, which takes about 5 seconds, and the mode survives power cycles. For how to switch, see [USB modes](/en/docs/hardware#usb-modes).

### Does the gamepad need a driver

Not on Windows. Gamepad mode is XInput (Xbox 360 controller compatible) and uses the driver built into Windows.

### Device Manager shows two new entries

That is expected. In gamepad mode Windows lists two entries: `Xbox 360 Controller for Windows`, and an HID device that Windows creates for the older DirectInput gamepad interface. The names come from the Windows driver, not from Keyling. Both disappear when you switch back to keyboard and mouse mode. For details, see the "XInput 模式" section of [docs/interfaces.md](https://github.com/kk8o/keyling/blob/main/docs/interfaces.md) on GitHub (in Chinese).

### My keyboard macros disappeared after switching to gamepad mode

The macro list shows only the kind that matches the current mode. Your keyboard macros are still on the device and come back when you switch to keyboard and mouse mode; **Show all** also reveals them. Each mode remembers its own current macro.

### Switching modes says the device is busy

Output is armed, or actions are still queued. Wait for the output to finish, or wrap up with `stick hid-lock`, then switch.

### The stick does nothing in the game, or barely moves

Games usually treat a ring around the stick's center as "not pushed", and small stick values fall inside it. On the **Start** block in the block editor, choose **Dead-zone mapped** (`"deadzone":"xinput"` at the top level of the macro JSON); a push of 0.5 then reads as about half in the game.

### The game occasionally misses a button press

A game reads the gamepad once per frame, and the device can't line up with the game's frames. A button or direction held for only 1 frame can be missed; make it 2 frames or more. The default Press lasts 4 frames. Inputs with a 1-frame window can't be guaranteed to land every time.

### `wrong_usb_mode` error

The action doesn't match the device's USB mode: a keyboard or mouse action was sent in gamepad mode, or a gamepad action in keyboard and mouse mode. Switch with `stick usb hid` or `stick usb xinput`.

## Macros

### Clicking BOOT does nothing

- The macro player is not running. Open the device web app; the home page will say so. Click **Start**. You can turn on starting it at boot in **Settings**.
- No current macro is selected. On the **Macros** page, click **Set as current** on a macro. Keyboard and mouse mode and gamepad mode each remember their own current macro, so choose one again the first time you use the other mode.
- An agent or the CLI has armed output: pressing BOOT is then an emergency stop, and the macro player doesn't receive the click.
- You just triggered an emergency stop: the status bar shows **App keys paused** and the macro player shows **Hold BOOT to resume**. Hold BOOT for about 1 second to resume; clicks after that run the macro. A click also resumes, but it runs the current macro at the same time.
- A click takes effect 0.3 seconds after release, so that it can be told apart from a double-click.

### The macro won't save

A macro can't be saved while any block is marked red. Common causes: a key name outside the 87-key set, Chinese characters in typed text, a random wait with min above max, a scroll of 0 notches, more than 500 steps, or a file larger than 16 KB.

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

The computer hasn't recognized the keyboard and mouse (in gamepad mode, the gamepad): the device isn't plugged into the computer, the computer is asleep, or the device's USB mode is `serial`.

### JSON arguments fail in PowerShell

Windows PowerShell 5.1 strips double quotes from arguments passed to external programs. Pass the JSON on standard input instead:

```powershell
'[{"tap":"A"}]' | stick hid-send -
```

### Chinese text in command output is garbled

`stick` outputs UTF-8. When piping it to another program, make that program read UTF-8, for example `python -X utf8`.

## Updates and recovery

### The device keeps restarting

Press BOOT within 2 seconds of the boot prompt appearing to enter the rescue firmware; the device also enters it automatically after the kernel crashes 3 times in a row. Then see [Rescue firmware](/en/docs/update-recovery#rescue-firmware).

### The screen shows Rolled back after an update

The new version was not confirmed or failed to start, and the device went back to the previous version. Developers check `stick logs` and `stick crash`.

### The screen shows Rescue mode

The device is in the rescue firmware. Return to the kernel as described in [Rescue firmware](/en/docs/update-recovery#rescue-firmware), or reinstall from the website.

### I want logs from before a restart or crash

With a microSD card inserted, the black-box log is available: `stick logs --boots`, `stick logs --boot -1 --tail 100`.

There is one file per boot, and its name gives the reason for that boot, for example `000124-d801ac74-sw_ota.log`: `sw_ota` is a restart after an update, `sw_net` a restart over the network, `panic` a crash. To see how a boot ended, look at the name of the next file.

## Other

### Do I need a microSD card

No. Without a card everything else works as usual, and neither the screen nor the web page shows an error. The card stores the black-box log, macros on the card, large timeline files and app assets. It must be FAT32; exFAT is not supported. The device never formats your card and never touches the files already on it. For uses, choosing a card, inserting and removing it, and checking its status, see [Device and screen: microSD card](/en/docs/hardware#microsd-card).

### The microSD card shows as missing or "not FAT"

The card is most likely exFAT (common on cards of 64 GB and larger). Format it as FAT32 on a computer and insert it again; Windows' built-in formatter doesn't offer FAT32 for cards over 32 GB, so a card of 32 GB or less is recommended. No restart is needed: the card mounts the next time device info is checked.

### The screen dimmed by itself

When idle, the screen dims and then the backlight turns off; the device keeps running, and pressing BOOT lights it up. Change this in the device web app under **Settings → Screen** or with `stick display`; see [Screen settings](/en/docs/hardware#screen-settings).

### The time on the screen is wrong

- **It shows Time not set**: the device loses the time when power is removed and needs Wi-Fi to sync it. Check that the screen shows the device is online; if the network reaches the internet, the time is usually set within a few seconds of connecting.
- **It's off by whole hours**: the time zone is wrong. If it has never been set, the device uses China Standard Time. Set it to match your computer in the device web app under **Settings → Time and time zone**, or run `stick tz`.

See [Time and time zone](/en/docs/hardware#time-and-time-zone).

### Where do I report problems

[GitHub Issues](https://github.com/kk8o/keyling/issues).
