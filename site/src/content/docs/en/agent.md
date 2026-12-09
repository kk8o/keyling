---
title: Connect an AI agent
summary: Installing the stick-mcp MCP server, the tools it offers and the recommended workflow.
group: integrate
order: 100
---

## Two MCP servers

`stick-mcp` is the hardware layer's MCP server: device status, keyboard and mouse actions, gamepad actions, macros, the monitor screen, screenshots, apps and files. To operate windows by screen coordinates, use the software layer's `stick-sdk-mcp` as well; see [Software-layer SDK](/en/docs/sdk). You can register both at the same time.

## The quickest way

![The Connect an agent card on the device web app's home page](/assets/img/web/home.png "The Connect an agent card on the home page: copy the text and send it to your agent")

1. Open the device web app's home page in a browser; see [Device web app](/en/docs/device-web).
2. On the **Connect an agent** card, click **Copy** and send the prompt to your agent.
3. The agent reads `http://<device-address>/llms.en.txt`, installs the tools itself and requests pairing.
4. When the pairing request appears on the device screen, check the number and click BOOT.

`llms.en.txt` is served by the device itself (the Chinese version is `llms.txt`), and its commands already contain the install package's file name. Below are the same steps done by hand.

## Install stick-mcp manually

First install uv as described in [The stick command line](/en/docs/cli#installation), and look up the install package's file name in `http://<device-address>/llms.en.txt`. Below, `$dev` and `$whl` stand for the device address and the package address:

```powershell
$dev = "http://192.168.1.50"
$whl = "$dev/sdk/stick-x.y.z-py3-none-any.whl"
```

**1. Pair.** The command shows a 4-digit number; when the same number appears on the device screen, click BOOT within 30 seconds to allow.

```powershell
uvx --from $whl stick --url $dev pair --wifi --name "Claude Code"
```

The key is saved to `~/.esp-stick/secrets/devices.json`, so you don't need to pass it again.

**2. Try it.**

```powershell
uvx --from $whl stick --url $dev info
```

**3. Register it as an MCP server.** Using Claude Code as an example:

```powershell
claude mcp add stick -e STICK_URL=$dev -- uvx --from $whl stick-mcp
```

For other MCP clients: the command is `uvx --from <package-address> stick-mcp`, set the environment variable `STICK_URL` to the device address, and use the stdio transport.

After registering, have the agent call `stick_info` first to confirm it can connect.

> **Note** If the device's IP address changes, update both the package address and `STICK_URL`. You can give the device a fixed address in your router.

## Common tools

Tools map one-to-one to CLI commands: add the `stick_` prefix and replace `-` with `_`. Results are JSON: check `ok`, and on failure read `error`.

| Tool | Effect |
|---|---|
| `stick_info`, `stick_status` | Device info, status snapshot |
| `stick_hid_arm` | Arm keyboard and mouse output, with a lease of 1–600 seconds |
| `stick_hid_send` | Send keyboard and mouse actions |
| `stick_hid_release` | Release all keys without disarming |
| `stick_hid_lock` | Wrap up when done: release all keys and disarm, leaving the macro player on the device alone |
| `stick_hid_disarm` | Emergency stop and disarm (pauses the output of apps on the device until BOOT is held for about 1 second) |
| `stick_hid` | Output state: armed or not, queue, keys held, reason for the last stop |
| `stick_hid_play` | Send a timeline (a file, an array of records, or an action list), for long sequences with precise timing |
| `stick_usb` | See or switch the USB mode: `hid` keyboard and mouse, `xinput` gamepad. Switching restarts the device, so ask the user first |
| `stick_pad_send` | Send gamepad actions in gamepad mode: buttons, triggers, sticks, motions, circles, several lanes at once; `dry_run` only shows what they expand to |
| `stick_pad` | A single gamepad action, or read the gamepad state the computer currently sees |
| `stick_pad_check` | Read every button back to confirm the computer really receives it (Windows) |
| `stick_monitor` | Show what is happening on the device's monitor screen |
| `stick_button` | Read BOOT button events, or wait for the user to confirm with a press |
| `stick_snap` | Capture the device screen and return the image directly |
| `stick_macro_ls`, `stick_macro_get`, `stick_macro_put`, `stick_macro_select`, `stick_macro_run`, `stick_macro_stop` | Manage and run macros, both keyboard and gamepad macros |
| `stick_pair` | Request pairing over Wi-Fi, with `wifi=true` |
| `stick_logs`, `stick_events` | Device logs, app events |
| `stick_push`, `stick_try`, `stick_eval` | Push and debug Lua apps |
| `stick_fs_*`, `stick_sd_*` | Files in storage and on the microSD card |

Tools that press keys, reboot or delete data are marked as destructive, for example `stick_hid_send`, `stick_macro_run`, `stick_msg`, `stick_eval`, `stick_sd_play`, `stick_reboot`, `stick_deploy`, `stick_fs_rm` and `stick_wifi_forget`. Before running a macro you have written, dry-walk it with `stick_macro_plan`: it reports what each step would send without pressing keys. The tools that build and update firmware need the full repository; see [Build the firmware yourself](/en/docs/build).

Action syntax:

```json
[{"tap": "S", "mods": ["ctrl"]},
 {"text": "hello"},
 {"move": [100, 0]},
 {"click": "left"},
 {"wait": 200}]
```

Gamepad action syntax (`stick_pad_send`, gamepad mode only). A number is milliseconds and `"4f"` is frames; every action is listed in [Macros and the block editor](/en/docs/macros#gamepad-macros):

```json
[{"btn": "a"},
 {"motion": "left", "seq": "236", "hit": "x"},
 {"together": [
   [{"stick": "left", "dir": "up"}, {"wait": 2000}, {"stick": "left", "x": 0, "y": 0}],
   [{"circle": "right", "turns": 1, "dur": 2000, "r": 0.6}]]},
 {"neutral": true}]
```

## Recommended workflow

1. `stick_info`: confirm the device is online and running the kernel.
2. Confirm with the user that the foreground window is the one to operate on.
3. `stick_monitor`: show on the device screen what is about to happen.
4. `stick_hid_arm`: arm, with the shortest lease that is long enough.
5. `stick_hid_send`: send actions.
6. Finish: `stick_hid_lock` to release and disarm. Use `stick_hid_disarm` only when something goes wrong and output must stop at once (an emergency stop, which pauses the macro player).

Key points:

- For long sequences with precise timing, send a timeline with `stick_hid_play` instead of calling one action at a time.
- For very large sequences, first put them on the microSD card with `stick_sd_put`, then use `stick_sd_play` to have the device read and play them from the card itself.
- Write repeatable, fixed procedures as macros: upload with `stick_macro_put` and set as current with `stick_macro_select`; after that, the user runs it with a single BOOT click.
- When you need the user's confirmation, wait for one button press with `stick_button`.

## Gamepad mode

The device can be switched to gamepad mode: the whole device is one XInput gamepad (Xbox 360 controller compatible), with no keyboard or mouse.

1. `stick_usb`: see which mode it is in. Ask the user before switching: the device restarts for about 5 seconds and the computer's keyboard and mouse become a gamepad.
2. Confirm with the user that the game or program to control is in the foreground.
3. `stick_pad_send`: send gamepad actions. It arms by itself and waits for the actions to finish; `replace` takes over what is in progress without resetting first.
4. `stick_pad`: read the state the computer currently sees; to check that every button gets through, use `stick_pad_check`.
5. Wrap up: send `{"neutral": true}` to reset, then `stick_hid_lock`.

Keyboard and mouse tools answer `wrong_usb_mode` in gamepad mode, and gamepad tools do the same in keyboard and mouse mode. Put a fixed gamepad routine into a gamepad macro (top-level `"kind":"gamepad"` in the macro JSON); uploading, dry-running and running use the same `stick_macro_*` tools, and each mode remembers its own current macro.

## Rules for agents

These rules are written in the device's `llms.en.txt`, and agents should follow them; you should know them too.

- Keystrokes go to **whichever window is in the foreground**. Before sending any keys, confirm the foreground window with the user.
- Pressing BOOT while armed, during output, or while the computer still has keys held down is an emergency stop. Tell the user this.
- Use only the standard 87-key set, up to F12.
- A keyboard device cannot type Chinese directly. When the computer's Pinyin input method is in Chinese mode, it intercepts English text too: ask the user to switch to English before typing.
- Don't clear Wi-Fi. `wifi-forget` without a name takes the device offline, and the agent cannot recover it on its own.
- Ask the user before switching the USB mode: the device restarts, and the computer's keyboard and mouse become a gamepad, or the other way round.
- Gamepad actions drive the game or program in the foreground, so confirm that too.
- Use the keyboard, mouse and gamepad tools only when the user asks.

## Without installing tools

An agent can also call the HTTP API directly: request pairing, sign requests, arm and send actions. The steps and sample code are in the device's `llms.en.txt`; for the protocol, see [HTTP API](/en/docs/http-api).

## Software-layer SDK

To click, drag and type by screen coordinates, or to check the foreground window, use the software layer's `stick-sdk-mcp`. It runs on the computer the device is plugged into and currently supports Windows only; the device serves its install package too, and `llms.en.txt` has the install command with the file names filled in. For its tools, installation and recommended workflow, see [Software-layer SDK](/en/docs/sdk); for every plan field, see [Plan format](/en/docs/sdk-plan).
