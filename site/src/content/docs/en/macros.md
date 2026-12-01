---
title: Macros
summary: What macros are, how to use the block editor, run once vs. loop, BOOT controls, an overview of macro JSON, macros on the microSD card, and the default key set.
group: use
order: 50
---

## What a macro is

![A pelican riding a bicycle drawn in Paint, with a line of text typed below it](/assets/img/demo-pelican.png "Result of the sample macro 画图测试 (Paint test): 271 steps of mouse drawing plus keyboard typing")

A macro is a JSON file stored on the device that describes a series of keyboard and mouse steps: key presses, typing, waits, moves, clicks and repeats. Click BOOT and the device runs them in order; nothing needs to run on the computer.

Macros are run by an app on the device, the **macro player**. The player must be running for a BOOT click to work:

- When the device web app's home page or macro list says the macro player is not running (「宏播放器没在运行」), click **Start** (「启动」).
- Turn on **Start on boot** (「开机自动启动」) in **Settings** (「设置」) so the device is ready as soon as it powers on.

## BOOT controls

![Macro player idle: shows the current macro's name and step count](/assets/img/screens/real-macro-idle.png "Idle: current macro and step count (real device screenshot)")
![Macro running: progress and current step](/assets/img/screens/real-macro-running.png "Running (real device screenshot)")
![Stop panel: stopped at step 12](/assets/img/screens/real-stopped.png "Stopped partway (real device screenshot)")

| Action | Effect |
|---|---|
| Click | Run the current macro |
| Click while running | Stop and reset; the next run starts from step 1 |
| Double-click | Switch to the next macro; the screen shows the macro name and **i of n** (「第 i/n 个」) |

While a macro runs, the screen shows the monitor screen: macro name, mode, which round and step, and progress. When it stops, a red stop panel shows which step it stopped at.

> **Note** When an agent or the CLI has armed keyboard and mouse output, pressing BOOT always triggers an emergency stop, and the macro player does not receive the click. Let the other side finish first, or run `stick hid-disarm`.

## Once and loop

| Mode | `mode` in JSON | Behavior |
|---|---|---|
| Once | `once` | A click runs it one time |
| Loop | `loop` | A click starts it, it runs round after round, and another click stops and resets it |

## Block editor

![Block editor: a column of blocks, with mode, step count, recording and test run on the right](/assets/img/web/edit.png "Block editor: the sample macro 填单 (Fill form)")

On the **Macros** (「宏」) page of the device web app, click **New** (「新建」), or click **Edit** (「编辑」) on an existing macro.

| Block | Effect |
|---|---|
| **Key** (「按键」) | Tap a key or key combination, such as `ctrl+shift+s`. Click **Record key** (「录键」) to capture it by pressing it |
| **Type** (「打字」) | Type a string of English text and symbols |
| **Hold** / **Release** (「按住」/「松开」) | Hold down or release a key |
| **Wait** (「等待」) | Wait a number of milliseconds; can be set to a random range |
| **Move to** (「移到」) | Move the mouse to a position on the primary display, as a percentage |
| **Move** (「移动」) | Move the mouse by a number of pixels, relative to where it is |
| **Click** (「点击」) | Left, right or middle button; single, double or triple click |
| **Hold mouse** / **Release mouse** (「按住鼠标」/「松开鼠标」) | Following moves carry the button with them, for dragging and drawing lines |
| **Scroll** (「滚轮」) | Scroll a number of notches; positive is up |
| **Repeat** (「重复」) | Repeat the blocks inside it a number of times; can be nested 4 levels deep |

Each block can have a name, which is shown on the device screen when that step runs.

Other features:

- **Record** (「录制」): click **Start** (「开始」) and press keys on the page to generate blocks automatically. Typeable characters are merged into **Type** blocks, everything else becomes **Key** blocks, and pauses longer than 0.3 seconds insert **Wait** blocks. Key combinations the browser reserves for itself cannot be recorded; add them by hand.
- **Right panel**: mode, step count, approximate time per round, and error count.
- **Validation**: invalid blocks are marked in red, and a macro with errors cannot be saved.
- **Test run** (「试运行」): save first; the page counts down 3 seconds, then runs the macro once without changing the current macro.
- **Export / import**: a macro is exported as a JSON file and imported on the macro list page.
- **Save conflicts**: if someone else changed the macro after you opened it, the page lets you load their version, save yours as a copy, or overwrite.

## Macro list

![Macro list: four macros on the device, one on the microSD card](/assets/img/web/macros.png "Macro list")

| Action | Description |
|---|---|
| **Set as current** (「设为当前」) | Choose which macro a BOOT click runs |
| **Test run** | Count down 3 seconds, then run it once without changing the current macro |
| **Duplicate** (「复制一份」) | Copy it under a new name |
| **Move to microSD card** / **Move back to device** (「移到 TF 卡」/「移回设备」) | Move between device storage and the microSD card |
| **Export JSON** (「导出 JSON」) | Download to your computer |
| **Delete** (「删除」) | Cannot be undone |

In the web app, the current macro must be stored on the device, so that BOOT keeps working with the microSD card removed. That is why the current macro cannot be moved to the card or deleted directly: set another macro as current first.

## Macro JSON

```json
{"v": 1, "name": "示例", "mode": "once", "steps": [
  {"key": "ctrl+a", "label": "全选"},
  {"type": "hello"},
  {"wait": 500},
  {"repeat": 3, "steps": [{"key": "tab"}]},
  {"moveto": [50, 50]},
  {"click": "left"}
]}
```

In this example, the name 示例 means "Example" and the label 全选 means "Select all".

| Step | Meaning |
|---|---|
| `{"key":"ctrl+shift+s"}` | Tap a key combination. Parts are joined with `+`; the last part is the key name, and the ones before it are modifiers: `ctrl` `shift` `alt` `gui` |
| `{"down":"shift"}` / `{"up":"shift"}` | Hold / release a key |
| `{"type":"text"}` | Type 1–1000 characters; English letters, symbols, newlines and tabs only |
| `{"wait":500}` / `{"wait":[300,800]}` | Wait in milliseconds, 0–600000; an array is a random range |
| `{"move":[dx,dy]}` | Relative mouse movement, ±2000 on each axis |
| `{"moveto":[x,y]}` | Move to a position on the primary display as a percentage, 0–100 |
| `{"click":"left","n":2}` | Click `left` `right` `middle` `back` `forward`; `n` is the count, 1–10 |
| `{"press":"left"}` / `{"release":"left"}` | Hold / release a mouse button |
| `{"scroll":-3}` | Scroll wheel notches, ±127, positive is up |
| `{"repeat":3,"steps":[...]}` | Repeat 1–1000 times, nested at most 4 levels deep |

- Any step can carry a `label` of up to 24 bytes, shown on the screen when that step runs.
- Top-level fields: `v`, `name`, `mode`, `author`, `rev`, `note`, `steps`. Any extra field is an error.
- `rev` is a revision number that goes up by 1 on every save; it is used to detect conflicts.

Limits:

| Item | Limit |
|---|---|
| Steps | 500, counted before repeats are expanded |
| File size | 16 KB |
| Macro name | 48 bytes; must not start with `.` or `_`; must not contain `/ \ : * ? " < > \|`; must not be `kv` |

For the full definition, see [section 7 of docs/web.md](https://github.com/kk8o/keyling/blob/main/docs/web.md) and [macro.schema.json](https://github.com/kk8o/keyling/blob/main/web/spec/macro.schema.json) on GitHub.

## Key set and typing

- Macros accept only the standard 87-key set: letters, digits, F1–F12, the editing keys, arrow keys, modifiers and the Menu key, matching a common tenkeyless keyboard. F13–F24 and NumLock are not available.
- Key presses and typing are mapped using the US keyboard layout.
- **A keyboard device cannot type Chinese.** Chinese text has to go through an input method on the computer.
- When the computer's input method is in Chinese mode, it intercepts English text as well. Switch to English before running.
- `moveto` maps only to the computer's primary display.

## Timing

The macro player runs one step at a time, with an extra 10–20 ms between steps. When stopped, it finishes at most the current step; typing is sent in batches of 16 characters, so at most 16 more characters are typed.

For long sequences that need millisecond-accurate timing, use a timeline; see the next section and [HTTP API](/en/docs/http-api).

## microSD card

The microSD card can hold two kinds of files:

**Macros on the card.** Same format as macros on the device. They live in `/stick/data/macro/` on the card and are listed in the **microSD card** (「TF 卡」) group of the macro list. The card is a good place for backups and long recordings.

**Timeline files.** The timeline is the device's low-level execution format: each record is 6 bytes and carries a precise time interval. Large timelines go on the card, and the device plays them while reading, without going through the network; a single file can be up to 16 MB. Timelines are generated by programs, not edited in the block editor.

```powershell
stick sd put x.tl /stick/macros/x.tl
stick hid-arm 60
stick sd play /stick/macros/x.tl --wait
```

Arm output before playing a timeline file; `--wait` shows progress and renews the lease automatically.

## CLI and agents

| Command | Effect |
|---|---|
| `stick macro ls` | List macros on the device and the microSD card, the current macro and the player state |
| `stick macro get <name>` | Get a macro's JSON; `-o` saves it to a file |
| `stick macro put <file>` | Validate and upload; `--sd` puts it on the microSD card |
| `stick macro select <name>` | Set as the current macro |
| `stick macro run [name]` | Run the current macro; with a name, do one test run of that macro |
| `stick macro stop` | Stop the running macro |
| `stick macro rm <name>` | Delete |

- `put` validates first; if the macro is invalid, it lists every error and where it is.
- If the device already has a macro with the same name and a different `rev`, `put` refuses to upload; add `--force` when you are sure you want to overwrite it.
- `run` really presses keys, so check the foreground window first.

Agents work with macros through MCP tools of the same names; see [Connect an AI agent](/en/docs/agent).
