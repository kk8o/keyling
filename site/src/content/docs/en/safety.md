---
title: Safety and limits
summary: What it means for a device to control your computer, how leases, emergency stop, the monitor screen, and the pairing key protect you, the assumptions for use, and the limits of the project.
group: use
order: 60
---

## What this means

To the computer, Keyling is a real keyboard and mouse. The keystrokes it sends are indistinguishable from ones a person types:

- Keystrokes go to **whatever window is in the foreground**, whether or not it is the one you meant to control.
- Software on the computer cannot tell whether input comes from Keyling or from a person.
- Whoever can send commands to the device can control the computer.

The device is only responsible for executing on time. What to press and which window is in front are up to you, your macros, or your agent. The mechanisms below make sure that output is visible, can be stopped at any moment, and that the device lets go on its own when something goes wrong on the host.

In gamepad mode the computer sees a real gamepad and no keyboard or mouse. Gamepad input doesn't depend on the foreground window: any game or program reading the gamepad receives it. Everything on this page applies in gamepad mode too.

## Arming and leases

Keyboard and mouse commands from the network are disarmed by default.

- You must arm before output. Arming is a **lease** of 1–600 seconds, 60 seconds by default.
- Arming again during a lease renews it.
- **When the lease expires, the device clears the queue, releases all keys and mouse buttons, and disarms.**
- If the host program crashes, the network drops, or the process is killed, nobody renews the lease, and within at most one lease period the device stops and lets go.

Apps on the device are a separate source. An app must declare the `hid` permission in its manifest to send output. When an app stops, errors, or is replaced, the device clears its queue and releases everything.

## Emergency stop

![Stop panel: Stopped, at round 12, 3/7](/assets/img/screens/stopped.png "The stop panel after a macro stopped partway")
![Toast: Emergency stop](/assets/img/screens/toast.png "On other screens, a toast reports it")

**Pressing BOOT while armed, during output, or while the computer still has keys held down is an emergency stop.**

- It takes effect the moment the button goes down. It doesn't wait for release or for gesture detection.
- It clears the queue, releases all keys and mouse buttons, and disarms.
- In gamepad mode it resets the gamepad to neutral: every button released, triggers at zero, sticks centered. The same happens when the lease expires, when USB is disconnected, and before a normal restart.
- That press does not count as a click, does not count as allowing or denying a pairing, and does not enter Wi-Fi setup no matter how long you hold it.

After an emergency stop:

| Source | How to resume |
|---|---|
| Network source | The host arms again |
| App on the device | Hold BOOT for about 1 second to resume. A click also resumes, but it runs the current macro at the same time. Or restart that app |

While an app on the device is paused, the status bar shows **App keys paused**.

The host can also issue an emergency stop: `stick hid-disarm`, or `POST /v1/hid/disarm`. For the normal wrap-up when the host is done, use `stick hid-lock` (`POST /v1/hid/lock`): it also releases and disarms, but it is not an emergency stop and does not pause apps on the device. The device handles the request without waiting for the queue, so a network emergency stop always takes effect immediately; measured at about 20 ms in the middle of a long sequence.

## Visible output

![Monitor screen: progress ring, current step and the last key sent, with an amber border](/assets/img/screens/monitor.png "Monitor screen during output")

| Indicator | Meaning |
|---|---|
| **Live control** and lease seconds on the monitor screen | The network source is armed; when the status bar is shown, it also has a keyboard icon |
| Amber border around the whole screen, indicator light steady amber | Output in progress |
| Red stop panel | **Stopped** and the reason: BOOT emergency stop, host emergency stop, lease expired, USB disconnected; keys released |

The monitor screen shows only input that has already been sent; see [Monitor screen](/en/docs/hardware#monitor-screen) for how it looks. An agent can use `stick_monitor` to say what it is doing.

## Stuck keys on the computer

If the device restarts, crashes, or is unplugged while holding keys down, the computer may keep thinking those keys are pressed. The device records which keys the computer sees as held: after reconnecting, it presses and releases them once more. Before a normal restart, it releases everything first.

Gamepad mode doesn't need this: when the gamepad reconnects, the computer treats it as a new gamepad that starts out neutral.

## Limits and rate limits

- Host tools, MCP, and the SDK only accept the standard 87-key set (TKL) by default, both for actions and for timelines. F13–F24 and NumLock are reserved for self-tests and drills and must be enabled explicitly.
- Timeline frames are at least 4 ms apart.
- The queue holds up to 4096 items. A batch that doesn't fit is rejected as a whole.

## Pairing key

- Each device has one 32-byte pairing key. Apart from device info, getting a nonce, and requesting pairing, every control endpoint requires each request to be signed with it.
- Each request carries a one-time nonce that expires after 60 seconds and is invalidated once used, so requests cannot be replayed.
- Pairing requires a person to click BOOT on the device to allow it. **If you can touch the device, you can pair with it.**
- A pairing request shows the requester's name and a 4-digit number, valid for 30 seconds. The number lets you confirm that the request on the device is the one you started.
- Browsers, agents, and the command line all use the same key. Unpairing in a browser only deletes the copy stored there.

Where the key is stored:

| Client | Location |
|---|---|
| Browser | That browser's local storage |
| Command line and MCP installed from the device | `~/.esp-stick/secrets/devices.json` |
| Command line and MCP run from the repository | The repository's `secrets/devices.json` |

To invalidate every key already handed out, write a new key to the device: pair again over the USB serial port (see [The stick command line](/en/docs/cli)), or do a **Clean install** from the website, which erases all data on the device.

## Assumptions for use

Keyling is designed for a **home LAN**:

- Traffic between device and host is plain HTTP. Requests are signed, but content is not encrypted.
- The design does not account for eavesdropping on the LAN, or for a host that is already compromised.
- The device web app's pages, the device info endpoint, and the pairing request endpoint need no authentication, so anyone on the same LAN can reach them; but without someone pressing BOOT, they cannot get the key.

Therefore:

- Only use it on a LAN you trust. Do not expose the device's ports to the internet.
- Unplug the device when you are not using it.
- Anyone with access to the device can pair with it, and can reflash its firmware over USB. Keep the device as you would a key to this computer.

## Firmware trust

- Firmware updates over Wi-Fi must pass a signature check. The device only accepts images signed with the same key as the current firmware.
- The project does not burn eFuses and does not enable Secure Boot or flash encryption. The upside is that you can always reflash over USB and the board cannot get locked; the cost is that anyone with physical access can flash any firmware.

See [Updates and recovery](/en/docs/update-recovery) for details.

## Limits of the project

- Not yet implemented: physical confirmation, an audit log of operations, disabling keys at the firmware level.
- Nothing aimed at particular games: no game-specific scripts or features. Gamepad mode, like keyboard and mouse mode, only sends the input you have laid out, on time, for controller input testing, practice and assistive input. Whether automated input is allowed in a particular game is up to that game's terms; many online games forbid it, and where you use it is your responsibility.
- The hardware layer does not imitate humans, recognize UI, or check the foreground window: those belong to the [software-layer SDK](/en/docs/sdk) and the agents that use it.
- Host tools and agents never handle Wi-Fi passwords; see [Wi-Fi setup and networking](/en/docs/wifi).

When you use it:

- Only control computers you are authorized to control, and follow the terms of the software and services you use, including those of games.
- Before letting an agent run, make sure the foreground window is the right one.
- Tell people around you: one press of BOOT stops it.
