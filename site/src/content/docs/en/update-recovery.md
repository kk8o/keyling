---
title: Updates and recovery
summary: Updating firmware from the website, dual slots and automatic rollback, rescue firmware, unbricking by holding BOOT while plugging in USB, and switching between official and self-built firmware.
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
3. Click **Update firmware only** and select the serial port. When the dialog shows the chip, flash size and version, click **Install** and wait for the write to finish. This option does not erase anything: Wi-Fi, pairing, apps and data are kept.
4. Unplug, then plug back in without holding BOOT.

| Method | Keeps | Clears |
|---|---|---|
| Update firmware only | Wi-Fi, pairing key, apps, macros | Nothing |
| Clean install | Nothing | Everything: Wi-Fi, pairing key, apps, macros |

> **Note** The web installer is currently in beta. Both clean install and update firmware only have been verified on real hardware: after flashing, the device boots straight into the kernel and does not roll back.

After the update, the device boots from kernel A. Firmware cannot be updated from the device web app.

## Update over Wi-Fi

This is the developer path. It needs the full repository and ESP-IDF; see [Build the firmware yourself](/en/docs/build).

```powershell
stick deploy
```

The process: build and sign → upload to the other kernel slot → restart → health check → confirm.

The device only accepts images signed with the same key as the **currently running firmware**. A device running official firmware cannot take a self-built kernel through `stick deploy` directly; see "Official and self-built firmware" on this page.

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

## Official and self-built firmware

Updates over Wi-Fi are signature-checked. The public key used for the check comes from the **currently running firmware**. It follows that:

- Firmware installed from the website is signed with the official key. Such a device then only accepts officially signed Wi-Fi updates.
- A device flashed with your own key only accepts Wi-Fi updates signed with your key.
- Flashing over USB does not check signatures. So the signing key can only be changed over USB.

### Switch from official to self-built firmware

1. Set up the environment as in [Build the firmware yourself](/en/docs/build) and run `stick keygen` to generate your own signing key.
2. Hold BOOT while plugging in USB to enter download mode.
3. `stick usb-flash --port COM3 --build`: flashes rescue firmware signed with your key and pairs over serial.
4. Unplug, plug back in, and set up Wi-Fi.
5. `stick deploy`: installs the kernel over Wi-Fi.

Use `stick deploy` for all later updates. Back up your signing key: if you lose it, the only way out is another USB reflash with a new key.

### Switch from self-built back to official firmware

Hold BOOT while plugging in USB and reinstall from [/install](/en/install) on the website. From then on the device only accepts officially signed Wi-Fi updates.

### What a key mismatch looks like

The **Signing key** line of `stick info` shows which key the device accepts: official, this computer's, or another one.

Before uploading, `stick deploy` compares the key the device accepts with the image's signature. If they differ it stops with error code `wrong_key`, says whose firmware the device is running and how to switch, and writes nothing. Firmware from before 2026-12-02 does not report its key; the image is then uploaded as usual and the device rejects it during the check with error code `bad_image`. Either way the device keeps running the existing version, unaffected. The fix is to reflash over USB, as above.

## Updating the device web app

The device web app's files live in storage, separate from the firmware.

- **Clean install** on the website writes them too. **Update firmware only** leaves storage untouched, so the web app stays at its old version.
- Developers update it separately with `stick www build` and `stick www push`, and compare versions with `stick www status`.

## Troubleshooting

| Symptom | What to do |
|---|---|
| The device keeps restarting | Press BOOT within 2 seconds of the boot prompt to enter rescue firmware, or wait for 3 consecutive crashes to switch automatically |
| The screen shows **Rolled back** after an update | The new version was not confirmed or failed to start, and the device went back to the previous version. Developers check `stick logs` and `stick crash` |
| The screen shows **Rescue mode** | The device is in rescue firmware. Return to the kernel as described in "Rescue firmware" on this page, or reinstall from the website |
| The screen stays dark after plugging in | It may still be in download mode: unplug, then plug back in without holding BOOT |
| You want logs from before a restart or crash | With a microSD card inserted, the black-box log is available: `stick logs --boots`, `stick logs --boot -1 --tail 100` |
