---
title: The stick command line
summary: How to install the stick host tool, how to choose a device, and a quick reference of common commands grouped by task.
group: integrate
order: 110
---

## Installation

`stick` is Keyling's host tool: a Python command-line program that talks to the device over Wi-Fi. It requires [uv](https://docs.astral.sh/uv/) on your computer:

```powershell
winget install astral-sh.uv
```

There are two ways to get `stick`.

### Install from the device

The device ships its own install package, so you don't need to clone the repository. The exact file name of the package is listed in `http://<device-address>/llms.en.txt`.

```powershell
$dev = "http://192.168.1.50"
$whl = "$dev/sdk/stick-x.y.z-py3-none-any.whl"
uvx --from $whl stick --url $dev info
```

Typing all of that every time gets long, so you can define a function in PowerShell:

```powershell
function stick { uvx --from "http://192.168.1.50/sdk/stick-x.y.z-py3-none-any.whl" stick @args }
```

When installed this way, `stick` keeps its keys and output files under `~/.esp-stick/` in your home directory.

### Run from the repository

Developers who have cloned the repository run this from the repository root:

```powershell
uv sync --project host
uv run --project host stick --help
```

Keys are stored in the repository's `secrets/devices.json`, and output files go to `out/`. The commands that build and update firmware only work this way; see [Build the firmware yourself](/en/docs/build).

The rest of this page simply writes `stick`.

## Pairing

You need to pair before first use. The command shows a 4-digit number; when the same number appears on the device screen, click BOOT to allow.

```powershell
stick --url http://192.168.1.50 pair --wifi
```

`--name` sets the name shown on the device screen, up to 32 bytes. Pairing is only available in the kernel.

Pairing over the USB serial port writes a **new** key to the device, and every key issued before it stops working. The kernel has no serial port by default, so switch to the rescue firmware first:

```powershell
stick boot rescue
stick pair --port COM3
stick boot kernel
```

## Choosing a device

Global options go before the command.

| Option | Effect |
|---|---|
| `-d <device-id>` | Select by device ID; a unique prefix or suffix is enough |
| `--url http://192.168.1.50` | Give the address directly and skip discovery |
| `--key <64-hex-digits>` | Give the key directly |
| `--json` | Print a single line of JSON, for scripts and agents |

If you have paired only one device, you can omit all of these. The CLI, the MCP servers, and the software-layer SDK all read the environment variables `STICK_DEVICE`, `STICK_URL` and `STICK_KEY` as defaults.

- `stick ls` lists the devices found on the local network and the devices you have paired.
- On failure, the exit code is 1. With `--json`, check `ok`, and on failure read `error`.
- Every command has help: `stick <command> --help`.

## Device

| Command | Effect |
|---|---|
| `stick ls` | List devices |
| `stick info` | Device info: ID, firmware, Wi-Fi, firmware slots |
| `stick status` | Status snapshot |
| `stick identify` | Make the device flash for 5 seconds |
| `stick reboot` | Reboot |
| `stick snap [out.png]` | Capture the device screen as a PNG |
| `stick tz [timezone]` | Set the time zone to this computer's or to the given IANA time zone; `--show` only displays it. See [Time and time zone](/en/docs/hardware#time-and-time-zone) |
| `stick lang [language]` | Screen language: `zh` or `en`, takes effect immediately; without an argument, only shows it |
| `stick display` | Screen settings: `--style`, `--brightness`, `--dim`, `--off`, `--always-on`, `--default`; without options, only shows them. See [Screen settings](/en/docs/hardware#screen-settings) |
| `stick button` | BOOT button events; `-f` follows continuously, `--wait` waits for the next gesture |

## Wi-Fi

| Command | Effect |
|---|---|
| `stick wifi` | Remembered networks, up to 3 |
| `stick wifi-forget MyWiFi` | Forget one network |

> **Warning** `stick wifi-forget` without a name clears every network; the device goes offline and enters Wi-Fi setup.

## Keyboard and mouse

| Command | Effect |
|---|---|
| `stick hid` | Output state: armed or not, lease remaining, queue, keys held, reason for the last stop |
| `stick hid-arm [seconds]` | Arm for 1–600 seconds, 60 by default; calling it again renews the lease. Uses the shared lease: it only extends, never shortens, and doesn't interrupt other programs |
| `stick hid-send <actions>` | Send actions; requires arming first. `--wait` waits until they finish |
| `stick hid-release` | Release all keys and mouse buttons without disarming |
| `stick hid-lock` | Wrap up when done: clear the queue, release everything, disarm; not an emergency stop, so the macro player on the device is unaffected. While other programs are still using the device, it releases only its own keys and doesn't disarm; `--force` disarms anyway |
| `stick hid-holds` | Shared lease: which programs on this computer are borrowing the device to send keys, and what each is holding (read-only) |
| `stick hid-disarm` | Emergency stop: clear the queue, release everything, disarm, and pause the output of apps on the device (hold BOOT for about 1 second to resume) |
| `stick hid-play <file>` | Send a binary timeline file; requires arming first. Also accepts only the standard 87-key set by default |
| `stick monitor [JSON]` | Set the name, status and progress shown on the monitor screen, cleared automatically after `--ttl` seconds; without an argument, only shows it; `--clear` clears it |

Example: arm for 60 seconds and press A once. Open Notepad and bring it to the foreground first.

```powershell
stick hid-arm 60
'[{"tap":"A"}]' | stick hid-send -
stick hid-lock
```

The action JSON is passed on standard input because Windows PowerShell 5.1 strips double quotes from arguments passed to external programs. You can also put it in a file: `stick hid-send "@动作.json"` (动作 means "actions").

For every action form, see [API reference: POST /v1/hid](/en/docs/api/hid#post-v1-hid); for the macro-only extensions, see [Macro JSON](/en/docs/macros#macro-json). `hid-send` and `hid-play` accept only the standard 87-key set by default; `--extended` enables F13–F24 and NumLock, for self-tests only.

## Macros

`stick macro ls|get|put|select|plan|run|stop|rm`: list, download, validate and upload, set as current, dry-walk (report what each step would send, steps per round and roughly how long, without pressing keys), run, stop, delete. See [Macros](/en/docs/macros).

## Apps

`stick apps`, `push`, `start`, `stop`, `auto`, `rm-app`, `try`, `eval`, `msg`, `events`, `ui`: managing, debugging and messaging apps. See [Lua apps](/en/docs/lua-apps).

## Files

| Command | Effect |
|---|---|
| `stick fs ls [path]` | List a storage directory |
| `stick fs get <path> [local]` | Download a file |
| `stick fs put <local> <path>` | Upload a file, up to 2 MB |
| `stick fs rm <path> [-r]` | Delete |
| `stick sd ls [path]` | List a microSD card directory |
| `stick sd get <path> [local]` | Download a file; rerunning after an interruption resumes |
| `stick sd put <local> <path>` | Upload a file; if the local path is a directory, uploads the whole tree. The target must be under `/stick/` by default (whatever was already on the card is left alone); add `--outside` to write elsewhere |
| `stick sd rm <path> [-r]` | Delete; likewise only under `/stick/` by default, add `--outside` for elsewhere |
| `stick sd play <path> [--wait]` | Have the device play a timeline file from the card; `--status` shows progress, `--stop` stops playback |

> **Tip** In Git Bash, run `export MSYS_NO_PATHCONV=1` before commands that take device paths such as `/stick/...`; otherwise the paths are rewritten as Windows paths. PowerShell does not have this problem.

## Logs and troubleshooting

| Command | Effect |
|---|---|
| `stick logs` | Recent logs; `-f` follows continuously |
| `stick logs --boots` | List the boots recorded in the black-box log on the microSD card |
| `stick logs --boot -1 --tail 100` | The last 100 lines from the previous boot |
| `stick crash` | Get the crash dump; `--decode` needs the ELF from the matching build, so it is for developers only |

All `stick` output is UTF-8.

## Firmware

| Command | Effect | Notes |
|---|---|---|
| `stick boot rescue\|kernel` | Switch to the rescue firmware or the kernel and reboot | |
| `stick rollback` | Go back to the other kernel slot | |
| `stick confirm` | Confirm a pending kernel | |
| `stick usb hid\|serial` | Switch USB mode and reboot | |
| `stick keygen` | Generate a firmware signing key | Requires the repository |
| `stick build kernel\|rescue` | Build firmware | Requires the repository and ESP-IDF |
| `stick deploy` | Build and update the kernel over Wi-Fi | Requires the repository and ESP-IDF |
| `stick usb-flash` | First-time USB flash of the rescue firmware | Requires the repository and ESP-IDF |
| `stick selftest` | Hardware-layer self-test; presses F13–F24 and moves the cursor | Use after changing firmware |

See [Updates and recovery](/en/docs/update-recovery) and [Build the firmware yourself](/en/docs/build).

## Full reference

For every option of a command, see `stick <command> --help`, and [host/README.md](https://github.com/kk8o/keyling/blob/main/host/README.md) on GitHub.
