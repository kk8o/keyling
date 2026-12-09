---
title: Device web app
summary: The pages in the device's built-in web app, how to pair a browser with the BOOT button, how to switch between keyboard and mouse and gamepad, and how to hand the connection prompt to an AI.
group: use
order: 40
---

## Open it

Once the device is on Wi-Fi, open its address in a browser on the same LAN:

```text
http://192.168.1.50
http://stick-xxxxxx.local/
```

The address is shown on the device's home screen; if you can't find it, see [Find the device's address](/en/docs/wifi#find-the-devices-address).

- The device web app is only served by the kernel; rescue firmware has no web app.
- The address is `http://`, not `https://`.
- It works on phones and computers; pages adapt to the screen width.

If the web app won't open, shows **Offline**, or asks you to pair again, see [FAQ: Device web app](/en/docs/faq#device-web-app).

## Pairing

![Pairing request from a browser, showing a 4-digit number](/assets/img/screens/pair.png "Pairing request from a browser")
![Pairing request from Claude Code](/assets/img/screens/pair-agent.png "Pairing request from an agent")
![Paired toast](/assets/img/screens/paired.png "After allowing")

An unpaired browser can only view status. Editing macros, calling endpoints, and changing settings all require pairing first.

1. Click **Pair** in the top-right corner. The page shows a 4-digit number.
2. The device screen shows a pairing request: the requester's name, the same 4-digit number, and a 30-second countdown.
3. Check that the numbers match, then **click BOOT** to allow. Double-click to deny.
4. The top-right corner of the page changes to **Paired**, and the device screen shows **Paired**.

Notes:

- Pairing requires a person to press the button next to the device. If you can touch the device, you can pair with it.
- Only one pairing request can be waiting at a time. If the page says **A pairing request is already waiting on the device**, try again later.
- The device has a single pairing key, shared by browsers, agents, and the command line.
- The key is stored in this browser. **Unpair this browser** in **Settings** only deletes the key stored in this browser; the device and other computers are unaffected.
- While the device is sending output or is armed, pressing BOOT is an emergency stop, not an allow.

## Pages

Click **English** / **中文** in the top bar to switch languages: once paired, the web app and the device screen switch together; before pairing, only the web app does. The browser remembers your choice; until you choose, the web app follows the device screen's language.

| Page | Contents |
|---|---|
| **Home** | Device card: address, firmware version, Wi-Fi, microSD card. Current macro and run state. The prompt for connecting an agent. Shortcuts |
| **Macros** | Macros in two groups, device and microSD card, showing only the kind that matches the current USB mode; create, edit, set as current, test run, copy, move, import, export, delete |
| **API** | Docs for every HTTP endpoint, searchable, with live requests and responses |
| **Settings** | Wi-Fi, macro player, pairing, USB mode, time and time zone, screen, device and firmware |
| **Help** | How to use the device, BOOT gesture table, safety notes, changing networks, what to do when something goes wrong |

### Switching between keyboard and mouse and gamepad

At the right of the top bar are a keyboard icon and a gamepad icon; the lit one is the device's current USB mode. Click the other one and confirm, and the device restarts in that mode, which takes about 5 seconds. You need to be paired.

- In gamepad mode the computer sees an XInput gamepad (Xbox 360 controller compatible) and **no keyboard or mouse**.
- The mode survives power cycles, and you can switch back at any time.
- The device won't switch while it is armed or sending output; the page tells you so. Wait for the output to finish, then switch.
- **Settings → USB mode** is the same switch.

For how the modes differ, see [USB modes](/en/docs/hardware#usb-modes).

### Home

![Device web app home: device address and Wi-Fi, current macro, agent prompt](/assets/img/web/home.png "Home")

- The device card shows the device address, the host name `stick-xxxxxx.local`, uptime, firmware version, and build number, plus a line with the current USB mode.
- **Current macro** is the macro that runs when you click BOOT. When the macro player isn't running, it is marked **BOOT inactive**, with **Start** and **Start on boot** buttons.
- Keyboard and mouse mode and gamepad mode each remember their own current macro, and the card shows the one for the mode the device is in. If you switch to gamepad mode before choosing a gamepad macro, the card points you to the **Macros** page to create or select one.

### Macros

![Macro list: device and microSD card groups, current macro marked BOOT](/assets/img/web/macros.png "Macros")

- The list shows only the macros that match the current USB mode: keyboard macros in keyboard and mouse mode, gamepad macros in gamepad mode. A notice says how many of the other kind there are, and **Show all** reveals them; a macro of the other kind can be set as current only after you switch to its mode.
- A new macro takes the device's current mode: in gamepad mode, **New** creates a gamepad macro.
- Gamepad macros are built in the same block editor, where the toolbox offers **Buttons** and **Sticks** blocks: Press, Mash, Trigger, Stick, Flick, Motion, Circle, Wave and Path, plus Together, which runs several lanes side by side.
- Gamepad macros also get **Preview**. Without touching the device, the web app runs the macro through the same math as the engine on the device; you can drag the time axis or step frame by frame and see both sticks, both triggers and the buttons held at that moment.

For editing and running macros, see [Macros](/en/docs/macros); for the steps of a gamepad macro, see [Gamepad macros](/en/docs/macros#gamepad-macros).

### API

![API page: endpoint list and the response from /v1/info](/assets/img/web/api.png "API: live requests")

- Lists every endpoint by group: device, Wi-Fi, pairing, HID keyboard and mouse, apps and macros, storage files, microSD card, screen, updates and boot, debugging and drills.
- Select an endpoint, fill in parameters and the request body, and send it live. Signing happens in the browser.
- Endpoints that press keys, restart, take the device offline, or modify data require checking **I understand** before sending.

For the protocol, see [HTTP API](/en/docs/http-api).

### Settings

![Settings page: Wi-Fi, macro player, pairing, time zone, screen, device and firmware](/assets/img/web/settings.png "Settings")

| Item | What you can do |
|---|---|
| Wi-Fi | View saved networks, forget one, add a network and switch to it |
| Macro player | Toggle start on boot. When on, as soon as the device powers up, clicking BOOT runs the current macro |
| Pairing | View or remove this browser's pairing |
| USB mode | Whether the computer sees **Keyboard and mouse** or **Gamepad (XInput)**; pick the other one and click **Switch and restart**. It is the same switch as the two icons in the top bar |
| Time and time zone | View the device time; set the device time zone to match this computer. See [Time and time zone](/en/docs/hardware#time-and-time-zone) |
| Screen | Style, brightness, dim when idle, turn off when idle; see [Screen settings](/en/docs/hardware#screen-settings) |
| Device and firmware | Version and state of each firmware slot, web app version, memory; **Find device** flashes the device's light; **Restart** |

Firmware cannot be updated from the device web app; see [Updates and recovery](/en/docs/update-recovery).

## Hand the device to an AI

The **Connect an agent** card on the home page contains a prompt with the device address and the location of `llms.en.txt` (`llms.txt` when the web app is in Chinese). Click **Copy** and send it to an MCP-capable AI agent such as Claude Code; the agent installs the tools as `llms.en.txt` describes and requests pairing, and you check the request on the device and click BOOT. See [Connect an AI agent](/en/docs/agent).

> **Tip** Browsers restrict the clipboard on `http://` pages; if copying fails, the page asks you to select and copy the text manually.

## Test run countdown

When you test-run a macro from the web app, the page counts down 3 seconds before pressing keys. Keystrokes go to whatever window is in the foreground, including the browser itself: use those 3 seconds to switch to the window you want to control. A gamepad macro counts down the same way; its input goes to whichever game or program is reading the gamepad.
