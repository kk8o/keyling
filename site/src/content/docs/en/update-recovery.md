---
title: Updates and recovery
summary: Updating firmware from the website, dual slots and automatic rollback, rescue firmware, unbricking by holding BOOT while plugging in USB, and firmware signing.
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
