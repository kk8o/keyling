---
title: Software-layer SDK
summary: "What stick-sdk is, how to install it, and how to use it: click, drag, and type by screen coordinates, with foreground window checks, a human style, and post-run verification."
group: integrate
order: 104
---

## What it covers

Keyling has two layers. The hardware layer does one thing: it sends key and mouse actions to the computer on time, following a timeline. Decisions such as where on screen to click, whether the target window is still in the foreground, or whether typing should look human all live in the software-layer SDK, `stick-sdk`.

The SDK imports the hardware layer's Python package; the hardware layer does not depend on the SDK. For how the two layers divide the work, see the [docs home](/en/docs/). If you only send a few keys by name or run macros stored on the device, the hardware layer is enough. To operate windows on the computer by coordinates, use the SDK.

The SDK works purely with coordinates and does not recognize UI elements. Working out where the Save button is falls to the agent or to you; turn it into coordinates first, then hand it to the SDK.

When the device is switched to act as a gamepad, the SDK also gives Python scripts a way to send gamepad actions and manage the macros on the device; see [Gamepad and macros](#gamepad-and-macros).

## What it can do

- **One plan, one batch**: Write moves, clicks, drags, typing, key presses, and scrolling into a single plan. The SDK compiles it into a timeline that the device runs continuously, with no round trips between steps.
- **Pointing by screen coordinates**: On the primary display, the absolute pointer gets there in one move. On a secondary display, the cursor first moves to the edge of the primary display, then closes in by reading the cursor position in a feedback loop.
- **Coordinates that follow the window**: Coordinates can be written as units within the target window's client area. If the window moves or is resized, the plan still works unchanged.
- **Foreground window checks**: A plan declares guards, such as "Notepad must be in the foreground". They are checked before the run and periodically during it, and the device stops immediately if one fails.
- **Two styles**: Fast and precise by default. You can switch to a human style for a whole plan or for a single step, covering key hold times, gaps between characters, and mouse paths.
- **Post-run verification**: The computer captures raw input from this device only, then compares it with the plan item by item when the run ends.
- **Session cleanup**: Output is armed automatically and the lease is renewed during the run. Whether the run ends normally, fails, or is interrupted, all keys are released and output is disarmed. A normal end is a plain disarm that leaves the macro player on the device alone; only after an emergency stop during the run does the macro player need BOOT held for about 1 second to resume.

## Requirements

| Requirement | Details |
|---|---|
| OS | Windows. Reading displays, windows, and the cursor is currently implemented only for Windows |
| Location | Runs on **the computer the device is plugged into**: the SDK reads the local screen and windows. The SDK detects whether the device is plugged in locally (`device_local` in the MCP tool `screen` and in run results); if it isn't, coordinates refer to the primary display of the device's computer, secondary-display pointing and post-run verification are unavailable, and plans with a `guard` or a window `frame` fail with `not_local` without running |
| Device | Already set up on Wi-Fi and paired with the host tools. See [The stick command line](/en/docs/cli). Working by screen coordinates needs the device in keyboard and mouse mode (USB mode `hid`, the default) |
| Environment | The computer provides the runtime and dependencies: it needs uv, which downloads Python and third-party dependencies from the internet on first install. The device serves the SDK and host tools packages itself; for the latest version, get them from GitHub Releases. To change the SDK or run the examples, run it from the repository, which also needs Git |

> **Note** The SDK really moves the cursor, clicks, and types. Confirm the foreground window is the right one before running. While a plan is running (the device is armed and sending output), pressing the device's BOOT button triggers an emergency stop. When idle, a BOOT click is not an emergency stop; it goes to the app on the device (the macro player, for example, runs the current macro).

## Install

The SDK has two install sources that complement each other: by default, install it from the device, where the package is updated with the device web app and matches this device's firmware; GitHub Releases publish the latest version, so you can use a newer SDK before the device is updated.

**From the device (default).** The device web app serves two install packages, the SDK and the host tools; their file names are in `http://<device-address>/llms.en.txt`. The SDK depends on the host tools, so give both packages together (`--with`), never the SDK package alone, or uv looks up an unrelated package of the same name on PyPI:

```powershell
$dev = "http://192.168.1.50"
$sdk = "$dev/sdk/stick_sdk-x.y.z-py3-none-any.whl"
$whl = "$dev/sdk/stick-x.y.z-py3-none-any.whl"
uvx --from $sdk --with $whl stick-sdk screen
```

**From GitHub (latest version).** The assets of a [GitHub Release](https://github.com/kk8o/keyling/releases/latest) include the same two packages; give them together in the same way:

```powershell
$ver = "0.1.3"   # use the latest version on the Releases page
$rel = "https://github.com/kk8o/keyling/releases/download/v$ver"
$sdk = "$rel/stick_sdk-$ver-py3-none-any.whl"
$whl = "$rel/stick-$ver-py3-none-any.whl"
uvx --from $sdk --with $whl stick-sdk screen
```

The version on GitHub may be newer than the device firmware: if it uses an endpoint the device doesn't have yet, it reports `unsupported`; update the firmware first ([Updates and recovery](/en/docs/update-recovery)).

**From the repository (for development).** To change the SDK or run the example plans and tests:

```powershell
git clone https://github.com/kk8o/keyling C:\Projects\keyling
cd C:\Projects\keyling\sdk
uv sync
```

If you haven't paired yet, pair once. When a number appears on the device screen, click BOOT to allow:

```powershell
uv run --project ..\host stick pair --wifi
```

The SDK shares its pairing records with the `stick` command line. If you have paired only one device, none of the commands below need device arguments.

## First run

The repository includes a sample plan, `examples/plans/notepad_hello.json`. It requires Notepad to be in the foreground, clicks the center of the client area, types a line of text like a person, then presses `Ctrl+End`. The steps below walk through it.

**1. Open Notepad and check the setup.** These two commands are read-only and do not touch the device:

```powershell
notepad
uv run stick-sdk screen                    # displays, absolute pointer coverage, foreground window, cursor
uv run stick-sdk windows --class Notepad   # find windows: class, process, title, client area, which display
```

**2. Compile only.** The plan's coordinates are bound to the Notepad window, so Notepad must already be open at this step. Without the window, the command reports that it cannot find the window (`找不到窗口 Notepad`).

```powershell
uv run stick-sdk preview examples/plans/notepad_hello.json
```

The output shows the planned duration, the number of segments and records, and keystroke statistics.

**3. Run it on the simulator.** This does not touch the device or move the real cursor. It reports the final cursor position, the typed text, and the key presses and clicks:

```powershell
Start-Sleep 3; uv run stick-sdk run examples/plans/notepad_hello.json --sim
```

**4. Run it for real.** Switch your input method to English first:

```powershell
Start-Sleep 3; uv run stick-sdk run examples/plans/notepad_hello.json --verify
```

With `--verify`, the SDK reports after the run whether the keys, mouse buttons, and pointer the device actually sent match the plan.

> **Tip** The `Start-Sleep 3` in steps 3 and 4 gives you time to switch windows: the plan requires Notepad in the foreground, but the terminal is in front when you press Enter. Click Notepad within 3 seconds of pressing Enter, or increase the delay if that's too short. If the guard is not met, the command reports `guard_failed` and runs nothing.

## Plans

A plan is a JSON document shared by Python scripts and agents. Here is the sample above:

```json
{
  "plan": 1,
  "guard": {"foreground": {"class": "Notepad"}},
  "frame": {"window": {"class": "Notepad"}, "area": "client", "units": [100, 100], "fit": "stretch"},
  "verify": true,
  "steps": [
    {"do": "click", "at": [50, 50]},
    {"do": "type", "text": "Hello from esp-stick, typed like a person.\n", "style": {"kind": "human", "wpm": 60}},
    {"do": "key", "keys": "ctrl+end"}
  ]
}
```

For every field, step, and result, see [Plan format](/en/docs/sdk-plan); for error codes and what to do about them, see [Error codes](/en/docs/sdk-plan#error-codes).

## Key concepts

### Pointing

| Where the target is | How it gets there | Condition |
|---|---|---|
| Primary display | Absolute pointer, in one move | None |
| Secondary display | Absolute move to the edge of the primary display nearest the target, then relative moves, reading the cursor in a feedback loop to close in | Device plugged in locally |
| Outside every display | Reports `unreachable_point` | |

On a secondary display, each step reads the cursor once, so it is somewhat slower than on the primary display. Relative-move gains are saved per combination of display layout and mouse settings, so pointing gets more accurate with use. Use `stick-sdk gain` to view or clear them. If the device is not plugged in locally and the target is not on the primary display, the SDK reports `no_pointing`.

Coordinates are physical screen pixels, with `(0, 0)` at the top-left of the primary display. When the plan has a `frame`, they are units within that area.

### Guard checks

`guard` is checked once before the run and again every `checkpoint_ms` milliseconds during it (200 by default). If a check fails, the SDK triggers an emergency stop immediately: the device clears its queue, releases all keys, and disarms. The result is `guard_failed`, along with which segment the run had reached (numbered from 1). Guard checks only read local window information and do not interrupt the device.

### Device not on this computer

`guard` and a window `frame` both look at windows on the computer running the SDK. When the device is plugged into another computer, the foreground and window positions found here have nothing to do with the device's computer: a foreground check could pass here while the keys go into the other computer's foreground window. So in that case any plan with a `guard` or a window `frame` fails with `not_local` and nothing runs (`dry_run` included).

To fix it, plug the device into the computer running the SDK, or run the SDK on the computer the device is plugged into. If neither is practical, drop `guard` and the window `frame` and use only physical pixel coordinates on the primary display of the device's computer (a `frame` in `rect` form is fine), and check that computer's foreground window yourself before running.

### Style

| | Fast and precise, `robot` (default) | Human, `human` |
|---|---|---|
| Typing | Each key held 30 ms, evenly spaced | Hold times and gaps between keys drawn from distributions, pauses between words, Shift pressed first and released last |
| Moving | Straight line at constant speed | Duration based on distance, fast then slow, slightly curved; long moves overshoot and then correct |
| Clicking | Held 30 ms | Held 60–130 ms; double-click interval 70–180 ms |
| Between steps | No pause | Pause of 150–600 ms, configurable |

The human style only changes timing and paths, never results: the final coordinates, typed text, and key press/release pairs are identical to the robot style. With the same `seed`, the compiled timeline is identical too, which makes runs easy to replay and compare.

### Verification

When a plan has `"verify": true`, the SDK captures raw input from this device only during the run, then compares it afterwards: the key sequence, the mouse button sequence, absolute coordinates, and the sum of relative moves. Timing deviations are reported but do not count toward pass or fail. Verification only works on Windows with the device plugged in locally. Otherwise the result states why it was skipped, and the run itself is not affected.

### Keys and text

- `type` can only type ASCII characters on the US layout, plus newlines and tabs. Chinese and other characters report `bad_text`. To enter Chinese, use an input method or the clipboard on the computer.
- `key` accepts only the standard 87-key set (TKL) by default. F13–F24 and NumLock require `"keyset": "full"` in the plan and are meant only for self-tests and drills.

## Command line

The device options `-d`, `--url`, and `--key` mean the same as in `stick`, and the environment variables `STICK_DEVICE`, `STICK_URL`, and `STICK_KEY` also work. Add `--json` to print one line of JSON. On failure, the exit code is 1.

| Command | Purpose | Touches the device |
|---|---|---|
| `stick-sdk screen` | Displays, absolute pointer coverage, foreground window, cursor | No |
| `stick-sdk windows [--class C] [--process P] [--title T]` | Visible top-level windows, top to bottom; `*` marks the foreground window | No |
| `stick-sdk preview PLAN.json` | Compile only: segments, record count, planned duration, statistics | No |
| `stick-sdk show PLAN.json [-o FILE] [--open]` | Render the plan as an HTML page: pointer paths on the desktop and a key timeline | No |
| `stick-sdk run PLAN.json --sim` | Run on the simulator and report the final cursor, typed text, and clicks | No |
| `stick-sdk run PLAN.json [--dry-run] [--verify]` | Run the plan | Yes |
| `stick-sdk selftest [--no-pointer]` | Self-test: compile the samples, check that the human style is reproducible, read the screen, and run a plan with verification | Yes, when the device is local |
| `stick-sdk gain [--reset]` | View or clear the saved gains for relative pointing | No |

When the device is plugged in locally, `selftest` presses F13–F17 and moves the cursor, then puts it back. It does not click or type.

## For agents

The SDK includes an MCP server, `stick-sdk-mcp`. To register it with Claude Code (`$dev`, `$sdk` and `$whl` as in Install above, from the device or from GitHub):

```powershell
claude mcp add stick-sdk -e STICK_URL=$dev -- uvx --from $sdk --with $whl stick-sdk-mcp
```

The device's `llms.en.txt` has the same command with the file names filled in. When running from the repository, `.mcp.json` at the repository root already registers it, so any MCP-capable agent opened in the repository can use it; to configure it manually:

```json
{"mcpServers": {"stick-sdk": {"command": "uv", "args": ["run", "--no-sync", "--project", "sdk", "stick-sdk-mcp"]}}}
```

`--no-sync` skips re-syncing the environment at startup: while an MCP server is running, uv cannot replace the program files it is using, and startup would fail. Run `uv sync` once in the `sdk` directory before first use.

| Tool | Description |
|---|---|
| `screen` | Read-only: displays, absolute pointer coverage, foreground window, cursor; can find windows by class, process, or title |
| `windows` | Read-only: visible top-level windows with class, process, title, client area, and display |
| `run_plan` | Submit a plan and run it in one go. The first choice for multi-step operations |
| `move_to`, `click_at`, `drag_path`, `type_text`, `press_keys`, `scroll` | Single-step plans, suited to simple one- or two-step operations; `click_at`, `drag_path` and `scroll` take `mods` (modifiers held down) |
| `stop` | Emergency stop, immediately (not the same as `stick_stop` in the hardware-layer `stick-mcp`, which stops the Lua app on the device) |

Recommended workflow:

1. Use `screen` or `windows` to identify the target window.
2. Build a plan: put the guard in `guard`, and bind coordinates to the target window's client area with `frame`.
3. Call `run_plan` once with `"dry_run": true` to compile without running. A bad plan is caught at this step.
4. Run it for real. Add `"verify": true` when you need to confirm the device actually sent the input.
5. Check `cursor`, `pointing`, and `verify` in the result. On failure, check `error` and `step`.

For multi-step operations, submitting one plan is much faster than calling single-step tools one by one: the plan compiles into a single timeline that runs continuously, while single-step tools need a round trip for each step.

The agent's own window is usually in the foreground, so the window you want to operate on usually isn't. In that case, first submit a plan that only clicks it once, with a `within` guard: the click must land inside the target window and the window must not be covered by another. After the click, the window is in the foreground, and you can run the plan with `foreground`.

To connect the hardware layer's `stick-mcp`, see [Connect an AI agent](/en/docs/agent). Both servers can be used at the same time.

## From Python

```python
from stick_sdk import connect, Human

with connect() as dev:                                   # no arguments needed if only one device is paired
    paint = dev.screen.window(cls="MSPaintApp")
    canvas = paint.frame(units=(400, 300), fit="contain", margin=40)   # 400×300 units within the client area
    with dev.plan(guard=paint.foreground(), frame=canvas) as p:
        p.drag([(95, 225), (185, 225), (160, 150)])
        p.click((200, 120), count=2)
        p.type("done", style=Human(wpm=60))              # only this step uses human style; the rest uses robot style
    r = p.result                                         # already executed when the with block exits
    print(r["planned_ms"], r["elapsed_ms"], r["cursor"])
```

- The builder's methods map one-to-one to plan steps. `p.to_json()` gives the plan JSON and `Plan.from_json(d)` goes the other way, losslessly in both directions.
- `p.compile()` compiles without running.
- When a run fails (the guard isn't met, an emergency stop, and so on), `with dev.plan()` raises `PlanFailed` with the full result in `e.result`; to check `p.result["ok"]` yourself, use `dev.plan(check=False)`.
- `dev.stop()` triggers an emergency stop immediately.

All the examples in the repository really operate the computer:

| File | What it does |
|---|---|
| `examples/type_notepad.py` | Types in Notepad like a person |
| `examples/pelican.py` | Draws a pelican riding a bicycle in Paint, as a single timeline |
| `examples/second_screen.py` | Moves the cursor to the center and then the four corners of the secondary display; moves only, no clicks |

The full Python API reference is on GitHub: [sdk/docs/api.md](https://github.com/kk8o/keyling/blob/main/sdk/docs/api.md).

## Gamepad and macros

In gamepad mode (USB mode `xinput`) the computer sees one XInput gamepad (Xbox 360 controller compatible) and no keyboard or mouse. Plans that work by screen coordinates can't run in this mode: they fail with `wrong_usb_mode`, and the message says how to switch back. Use `dev.pad` on the session for the gamepad and `dev.macros` for the macros stored on the device. For how the modes differ, see [USB modes](/en/docs/hardware#usb-modes).

### Gamepad

```python
from stick_sdk import connect

with connect() as dev:
    dev.usb("xinput")                                    # switch to gamepad mode: the device restarts; returns once it is back
    dev.pad.press("a")                                   # press A once
    dev.pad.send([{"stick": "left", "dir": "up", "dur": 300},        # push the left stick straight up over 300 ms
                  {"wait": 1000},
                  {"circle": "right", "turns": 2, "dur": 1500},      # two circles on the right stick
                  {"neutral": True}])                                # reset everything
    print(dev.pad.state())                               # what the computer sees now: buttons held, triggers, sticks
    dev.usb("hid")                                       # switch back to keyboard and mouse when done
```

- Actions use the same format as the steps of a gamepad macro and as `stick pad-send` on the command line; see [Gamepad macros](/en/docs/macros#gamepad-macros).
- `send` sends a list of actions and returns when they have finished. `press`, `hold`, `release`, `stick`, `trigger`, and `neutral` each send a single action, and `state()` reads the gamepad state the computer currently sees. `send(..., dry_run=True)` works out the result without sending anything.
- `dev.usb()` with no argument only reports the current mode. If the device is already in the mode you ask for, nothing happens and it doesn't restart.
- The session arms the device by itself. Leaving the `with` block resets the gamepad and locks; `dev.pad.stop()` does the same at any time; `dev.stop()` is the emergency stop.
- A pushed stick or a held button stays that way, but the device resets the gamepad by itself after about 30 seconds without a new action. To keep something going, end the list with `"until"`, for example `{"circle": "right", "period": 400, "dur": "until"}`: the session renews the lease in the background for up to `hold_max` seconds, 60 by default.

> **Note** Gamepad actions really reach the computer, and the game or program in the foreground responds to them. Check what is in the foreground before you run.

### Macros

Macros on the device are played by the macro player; for the format, see [Macros and the block editor](/en/docs/macros). Keyboard macros are listed and run only in keyboard and mouse mode, gamepad macros only in gamepad mode.

```python
from stick_sdk import connect

jump = {"name": "连跳", "kind": "gamepad", "mode": "once",
        "steps": [{"btn": "a"}, {"wait": "10f"}, {"btn": "a"}, {"neutral": True}]}

with connect() as dev:
    print(dev.macros.check(jump))                        # validate locally: a list of errors, empty when the macro is valid
    dev.macros.put(jump)                                 # upload to the device
    print(dev.macros.plan(name="连跳")["trace"])          # dry-walk: reports what each step would do, sends nothing
    dev.macros.select("连跳")                             # set as the current macro: a BOOT click runs it from now on
    dev.macros.run("连跳")                                # test-run it once, right now
```

The example macro is named 连跳 ("double jump").

- There are also `list()`, `get(name)`, `stop()`, and `delete(name)`. By default `list()` shows only the macros that match the current USB mode.
- To change a macro that is already on the device, fetch it with `get`, edit it, then `put` it back. Uploading a new macro under the same name fails with `conflict`; pass `force=True` if you really mean to overwrite.
- The device plays macros by itself, so they don't need the session to arm anything. A session that only manages macros doesn't lock when it exits, and a macro that is playing keeps going.

`stick-sdk-mcp` has no gamepad or macro tools. Agents use `stick_usb`, `stick_pad_send`, and `stick_macro_*` from the hardware layer's `stick-mcp`; see [Gamepad mode](/en/docs/agent#gamepad-mode).

## Debugging without the device

| Tool | Use |
|---|---|
| `stick-sdk preview` | Check the planned duration and statistics, and validate the plan format |
| `stick-sdk run --sim` | Run the whole execution chain on the simulator: a fake device plus a simulated desktop that mirrors the local display and window layout. Reports the final cursor, typed text, key presses, and clicks |
| `stick-sdk show` | Draw the plan: the path the pointer takes and when each key goes down and up |

For Python tests, use `stick_sdk.sim.Sim`. It has the same interface as a real session.

## Limits

- Reading the screen and windows is supported only on Windows.
- The absolute pointer covers only the primary display; secondary displays rely on the feedback loop, which needs the device plugged in locally. When the device is not local, only the primary display can be targeted, and `guard` and window `frame` are unavailable (`not_local`).
- The SDK does not recognize UI elements, read screen content, or compare screenshots.
- Plans, the command line, and the MCP tools all send keyboard and mouse input, so they need the device in keyboard and mouse mode. In gamepad mode only `dev.pad` and gamepad macros are available.
- Hardware-layer rate limits and leases still apply. See [Safety and limits](/en/docs/safety).
