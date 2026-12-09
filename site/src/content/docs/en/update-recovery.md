---
title: Updates and recovery
summary: Updating firmware from the website, dual slots and automatic rollback, rescue firmware, unbricking by holding BOOT while plugging in USB, firmware signing, and release history.
group: use
order: 70
---

## What's on the device

| Part | Role |
|---|---|
| ROM download mode | Burned into the chip; cannot be overwritten. Hold BOOT while plugging in USB to enter |
| Bootloader | Chooses which firmware to boot; rolls back a new version that was not confirmed |
| Rescue firmware | Wi-Fi, Wi-Fi setup, receiving updates, logs, minimal UI. Always present, rarely updated |
| Kernel A / Kernel B | Two kernel slots. One runs; updates are written to the other |
| Storage | Apps, macros, device web app, fonts |

The Wi-Fi list and pairing key are stored separately, not in storage.

## Update from the website

Without a development environment, update the firmware with **Update firmware only** on the website.

1. Open [/install](/en/install) in Chrome or Edge.
2. **Hold the BOOT button while plugging in USB** to enter download mode.
3. Click **Update firmware only** and select the serial port. When the dialog shows the chip, flash size and version, click **Install** and wait for the write to finish.
4. Unplug, then plug back in without holding BOOT.

| Method | Keeps | Clears |
|---|---|---|
| Update firmware only | Wi-Fi, pairing key, apps, macros | Nothing |
| Clean install | Nothing | Everything: Wi-Fi, pairing key, apps, macros |

After the update, the device boots from kernel A. Firmware cannot be updated from the device web app.

## Update over Wi-Fi

This is the developer path. It needs the full repository and ESP-IDF; see [Build the firmware yourself](/en/docs/build).

```powershell
stick deploy
```

The process: build and sign → upload to the other kernel slot → restart → health check → confirm.

A device running official firmware cannot take a self-built kernel through `stick deploy` directly; see [Signing](#signing) on this page.

## Dual slots and automatic rollback

![Receiving an update: 62%, writing kernel B](/assets/img/screens/ota.png "Receiving an update")
![Boot screen: Press BOOT for rescue](/assets/img/screens/boot.png "The 2-second boot prompt")

A kernel update never overwrites the running version:

1. The new kernel is written to the other slot, and its signature is checked during the write.
2. The device restarts into the new kernel, which is **pending verification**.
3. Only when the host confirms it within 60 seconds is the new version marked valid.
4. If it is not confirmed within 60 seconds, or it crashes and restarts during that time, the bootloader automatically goes back to the previous version.

After a rollback, the screen shows **Rolled back** and the indicator light flashes red.

A confirmed version does not need confirming again on later boots.

## Four ways into rescue firmware

| Situation | What happens |
|---|---|
| A new kernel is not confirmed | Automatic rollback to the previous kernel; if there is no usable previous kernel, the device falls back to rescue firmware |
| The kernel crashes 3 times in a row | Automatic switch to rescue firmware. The count resets after 30 seconds of stable running |
| You press BOOT within the 2 seconds the boot screen shows **Press BOOT for rescue** | Switch to rescue firmware |
| None of the above works | Hold BOOT while plugging in USB to enter download mode, then reinstall |

For repeated restarts, **Rolled back** after an update, a dark screen after plugging in and similar symptoms, see [FAQ: Updates and recovery](/en/docs/faq#updates-and-recovery).

## Rescue firmware

![Rescue firmware home: Rescue mode, Waiting for kernel push](/assets/img/screens/rescue.png "Rescue firmware home screen")

While the device runs rescue firmware:

- The status bar shows **Rescue mode**, the home screen reads **Waiting for kernel push**, and the indicator light slowly flashes amber.
- Wi-Fi, Wi-Fi setup, logs, and receiving kernel updates work.
- There is no keyboard and mouse, no apps, no macros, no device web app, and no pairing over Wi-Fi with the BOOT button.
- The USB serial port is always available.

Return to the kernel:

```powershell
stick boot kernel
```

This requires the host to be paired with the device already. Rescue firmware cannot pair over Wi-Fi; without a key, pair over the USB serial port:

```powershell
stick pair --port COM3
stick boot kernel
```

Replace `COM3` with the port shown in Device Manager. Pairing over serial writes a new key, so browsers and other clients need to pair again.

Without host tools, simply reinstall from the website.

## Unbricking

**Hold the BOOT button, then plug in USB.** The device enters the chip's ROM download mode. This code is burned into the chip, so no firmware problem can affect it.

The screen stays dark in download mode. That is normal. Then:

- Reinstall from [/install](/en/install) on the website; or
- As a developer, reflash the rescue firmware with `stick usb-flash`.

The project does not burn eFuses and does not enable Secure Boot or flash encryption. So you can always reflash over USB, and the board cannot get locked.

## Signing

For updates over Wi-Fi, the device only accepts images signed with the same key as the **currently running firmware**.

- Firmware installed from the website is signed with the official key, so the device then only accepts officially signed Wi-Fi updates.
- Flashing over USB does not check signatures, so the signing key can only be changed over USB.
- On a key mismatch, `stick deploy` stops with `wrong_key` and writes nothing; the device keeps running the existing version.

To switch to your own signing key, see [Build the firmware yourself](/en/docs/build#switch-to-your-own-signing-key). To go back to official firmware, hold BOOT while plugging in USB and reinstall from [/install](/en/install) on the website.

## Updating the device web app

The device web app's files live in storage, separate from the firmware.

- **Clean install** on the website writes them too. **Update firmware only** leaves storage untouched, so the web app stays at its old version.
- Developers update it separately with `stick www build` and `stick www push`, and compare versions with `stick www status`.

## Release history

Full notes, build IDs and downloads for every release are on [GitHub Releases](https://github.com/kk8o/keyling/releases). To see the version the device is running: `stick info`.

### 0.1.3 (2026-12-09)

Adds gamepad mode: the device can switch to being an XInput gamepad (Xbox 360 controller compatible), and gamepad macros are built in the same block editor as keyboard macros.

- **Gamepad mode**: switch from the top bar of the device web app or **Settings → USB mode**, with `stick usb xinput` on the command line, or with the MCP tool `stick_usb`. The device restarts in about 5 seconds, and the mode survives power cycles. There is no keyboard or mouse in this mode; Windows uses its built-in driver.
- **Gamepad actions and an on-device engine**: Press, Mash, Trigger, Stick, Flick, Motion, Circle, Wave and Path, plus Together for lanes that run in parallel. Durations are written in milliseconds or frames. Stick ramps, circles and mashing are computed by an engine on the device, which evaluates the state each time the computer polls, about 1000 reports per second; buttons, sticks and triggers that change at the same moment go out in the same report. On the command line, `stick pad` and `stick pad-send`; over MCP, `stick_pad` and `stick_pad_send`.
- **Gamepad macros**: the block editor gains gamepad blocks, and **Preview** steps through sticks, triggers and buttons frame by frame without the device.
- **Each mode remembers its own current macro**: keyboard macros are shown and run only in keyboard and mouse mode, gamepad macros only in gamepad mode, and BOOT runs the current macro of the mode the device is in.
- **The macro interface is now documented**: macros can be created, edited, dry-walked and run over HTTP, MCP, the command line and the Python SDK; see [HTTP API: Macros](/en/docs/http-api#macros).
- Apps are no longer held up while the screen redraws: stopping a macro from the web app or the host takes effect in about 50 ms, where it could take several hundred with the Soft glow style.
- New diagnostic commands (Windows): `stick pad-check`, `stick pad-rate`, `stick pad-engine`, `stick pad-latency`.

### 0.1.2 (2026-12-05)

Several programs on the same computer can share one Keyling to send keys without interrupting each other. The firmware only changed its version number and works the same as 0.1.1; the changes are in the host tools and the SDK.

- **Shared lease**: arming only extends the lease, never shortens it. While other programs are still using the device, finishing up releases only the keys you pressed, and only the last one out locks. Keys left held by a crashed program are released by the next program. The BOOT emergency stop is still global.
- New `stick hid-holds` (MCP `stick_hid_holds`, read-only): which programs on this computer are borrowing the device and which keys each is holding.
- The SDK can take exclusive use with `connect(share_mode="exclusive")`; a conflict reports `busy`.
- **Watch out**: `stick hid-lock` no longer locks while other programs are still using the device. Add `--force` to lock anyway.

### 0.1.1 (2026-12-03)

A round of review and fixes after 0.1.0: smoother for agents, clearer errors, and faster Wi-Fi setup in a new place.

- No more garbled screen at boot. After reflashing, an old pairing saved in the browser is discarded and you are asked to pair again.
- When none of the remembered networks is nearby, the setup hotspot opens within seconds; each device keeps the same hotspot password.
- New macro dry-walk: `stick macro plan` reports what each step would send and roughly how long it takes, without pressing keys.
- A stuck Lua app no longer blocks the HTTP service. MCP tools that press keys or restart the device are marked as dangerous.
- The device web app now carries the host tool and SDK packages, so agents can install them straight from the device.
- **Watch out**: writing and deleting on the TF card through the API is limited to `/stick/` by default; elsewhere needs `outside` explicitly. SDK result segment numbers now count from 1.

### 0.1.0 (2026-12-02)

The first stable release.

- Macro keyboard: build macros in the block editor of the device web app; click BOOT to run, double-click for the next one.
- Agent control: MCP servers `stick-mcp` and `stick-sdk`, with tools matching the `stick` command line one to one.
- Lua apps with hot reload; every API request is signed, and pairing needs someone to press BOOT on the device.
- Output must be armed first, the whole screen gets an amber border while sending, and BOOT is an emergency stop at any time.
- Three UI styles, Chinese and English.
- Kernel A / B dual slots updated over Wi-Fi with signature checks; rescue firmware always present.
