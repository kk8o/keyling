<div align="center">

# Keyling

**Give your agent a pair of hands**

Turns an ESP32-S3 board into a Wi-Fi-programmable USB keyboard and mouse. Plug it in and it works without drivers; drive it from scripts or AI agents over your LAN. Its screen shows what it is doing, and one press of BOOT stops it. When you need one, it can switch to an XInput gamepad instead.

[![Release](https://img.shields.io/github/v/release/kk8o/keyling)](https://github.com/kk8o/keyling/releases/latest)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)
[![Website](https://img.shields.io/badge/website-keyling.dev-5ccbff)](https://keyling.dev/en/)

[Website](https://keyling.dev/en/) · [Install online](https://keyling.dev/en/install) · [Docs](https://keyling.dev/en/docs/) · [Download](https://github.com/kk8o/keyling/releases/latest) · [中文](README.md)

![Keyling: the device screen while sending input, and the three screen styles](docs/img/cover.en.png)

</div>

## What it is

To the computer, Keyling is an ordinary USB keyboard and mouse: no drivers, no software to install. Commands travel over the LAN; input goes over USB.

- **Macro keyboard**: build macros from taps, typing, waits, clicks and repeats in the device web app's block editor, and store them on the device. Click BOOT to run the current macro, double-click for the next one; nothing needs to run on the computer.
- **Hands for your agent**: the MCP server `stick-mcp` gives Claude Code and other agents the device status, keyboard and mouse actions, macros, the monitor screen and screenshots. The software-layer SDK (MCP server `stick-sdk`) adds clicking by screen coordinates, targeting windows, and human-like typing.
- **Programmable device**: Lua apps live on the device and hot-reload when pushed; the HTTP API signs every request, and the `stick` command line covers the device, macros, files and keyboard and mouse output.

![The sample macro "Paint test": 271 steps that draw a pelican riding a bicycle in Paint](site/public/assets/img/demo-pelican.png)

*The sample macro 「画图测试」 ("Paint test") in this repository: 271 steps that open Paint, draw a pelican riding a bicycle with the mouse, and type a line of text. Every stroke and character comes from the device over USB.*

## See it, stop it

- **Arm before output**: arming is a lease of 1–600 seconds; when it expires, the device releases every key.
- **On-screen view**: while sending, the screen gets an amber border and shows progress, the current step and the last key sent.
- **Stop anytime**: press BOOT while it is sending to clear the queue, release every key and disarm.
- **On time**: the device runs timelines frame by frame (down to 4 ms per frame) and long sequences stream in batches without gaps; the SDK can check, key by key, what the computer actually received (Windows).
- **Hard to brick**: signed firmware, A/B kernel slots, updates take effect only once confirmed and roll back on failure; the rescue firmware is always there, and you can always reinstall by holding BOOT while plugging in USB.

## Three screen styles

![Soft glow (default), Minimal and Instrument screen styles](docs/img/styles.en.png)

Soft glow (default), Minimal and Instrument are built into the firmware; switch them under Settings → Screen in the device web app, with immediate effect. The screen speaks Chinese and English.

## Gamepad mode

Keyling can also switch to being an XInput gamepad (Xbox 360 controller compatible): click the gamepad icon in the device web app's top bar, or run `stick usb xinput`, and the device restarts in about 5 seconds. In this mode the computer sees only the gamepad, with no keyboard or mouse; you can switch back at any time.

- **Gamepad macros**: the same block editor, with blocks for buttons, sticks, triggers, motion inputs and circles; Together runs several lanes in parallel, and Preview steps through a macro frame by frame without the device.
- **An engine on the device**: stick ramps, circles and button mashing are computed on the device, which evaluates the state each time the computer polls, about 1000 reports per second. Durations can be written in frames.
- **What it is for**: automating controller input tests for your own game or app, practicing combos in single-player or training modes, or setting up assistive input.

See [Gamepad macros](https://keyling.dev/en/docs/macros#gamepad-macros).

## Quick start

You need a [Waveshare ESP32-S3-LCD-1.47](https://www.waveshare.com/wiki/ESP32-S3-LCD-1.47) (USB-A version) and a computer with desktop Chrome or Edge.

1. **Install the firmware**: open <https://keyling.dev/en/install>, hold BOOT while plugging in USB, and choose Fresh install. The browser writes the firmware in a minute or two. Or download the full image from [Releases](https://github.com/kk8o/keyling/releases/latest) and write it at 0x0 with esptool.
2. **Set up Wi-Fi**: the device screen shows a QR code; scan it with your phone to join the device's hotspot and pick a 2.4 GHz network.
3. **Start using it**: open the address shown on the device screen in your computer's browser and click BOOT to allow pairing. You can then edit macros, try the API and change settings.

Step by step: [Quick start](https://keyling.dev/en/docs/quick-start).

## Agents and the SDK

Copy the "Connect an agent" prompt from the device web app's home page and send it to your agent. It reads the device's own `llms.en.txt`, installs the tools and asks to pair; you click BOOT on the device to allow. The agent can then send keyboard and mouse actions, manage macros and, in gamepad mode, send gamepad actions.

The device serves the install packages itself; the computer provides the runtime and dependencies (it needs [uv](https://docs.astral.sh/uv/)):

| Package | Contents | Where to get it |
|---|---|---|
| `stick` | Hardware-layer host tools: the `stick` command line and the `stick-mcp` MCP server | From the device by default (`http://<device-address>/sdk/`); the latest version is on [Releases](https://github.com/kk8o/keyling/releases/latest) |
| `stick-sdk` | Software-layer SDK: screen-coordinate control, human-like input, the `stick-sdk` MCP server (Windows) | Same; install it together with `stick` using `--with` |

See [Connect an AI agent](https://keyling.dev/en/docs/agent) and [Software-layer SDK](https://keyling.dev/en/docs/sdk).

## Documentation

| To | Go to |
|---|---|
| Use it: install, Wi-Fi, macros, agents, SDK, HTTP API, Lua apps, troubleshooting | <https://keyling.dev/en/docs/> |
| API definition (OpenAPI 3.1) | `/openapi.json` on the device; source [`web/spec/openapi.json`](web/spec/openapi.json) |
| Design and implementation (in Chinese) | [`docs/design.md`](docs/design.md), [`docs/interfaces.md`](docs/interfaces.md), [`docs/lua.md`](docs/lua.md), [`docs/ui-arch.md`](docs/ui-arch.md) |
| Build it yourself from a new board (in Chinese) | [`docs/getting-started.md`](docs/getting-started.md) |

## Repository layout

| Directory | Contents |
|---|---|
| `firmware/` `components/` `partitions.csv` | Firmware (ESP-IDF v6.1.1): `firmware/kernel` is the kernel, `firmware/rescue` the rescue firmware, `components/` the shared components |
| `apps/` `examples/` | Lua apps on the device (macro player, clock and more) and sample macros |
| `host/` | Hardware-layer host tools, Python package `stick`: device client, command line, `stick-mcp`, fake device |
| `sdk/` | Software-layer SDK `stick_sdk`: plans, compiling, running, verifying; the `stick-sdk` command line and MCP server |
| `web/` | The device's own web app (macros, block editor, API console, settings) |
| `site/` `deploy/` | The keyling.dev website (Astro static site, Chinese and English) and deployment scripts |
| `tools/` | Scripts that generate fonts, icons and screen mockups |
| `docs/` | Design, interfaces, Lua API, test logs |

The repository, command line, package names and protocol headers keep the early code name `stick` / esp-stick.

## Development

```powershell
# Host tools (fake device; doesn't touch real hardware)
cd host; uv run pytest -q
# SDK
cd ..\sdk; uv sync; uv run pytest -q
# Device web app
cd ..\web; npm install; node --test
```

Building, signing and updating the firmware over Wi-Fi: `uv run --project host stick deploy` (see [`docs/getting-started.md`](docs/getting-started.md) and [`CLAUDE.md`](CLAUDE.md)).

## Use it responsibly

Keyling types into whatever window is in the foreground. Only operate computers you are allowed to operate, and follow the terms of the software and services you use; before letting an agent run, make sure the right window is in front.

In gamepad mode, input reaches whichever game or program is reading the gamepad. The project ships no game-specific scripts or features; whether automated input is allowed in a particular game is up to that game's terms, many online games forbid it, and where you use it is your responsibility.

## License

MIT; see [`LICENSE`](LICENSE). Third-party components are listed in [`THIRD_PARTY.md`](THIRD_PARTY.md).
