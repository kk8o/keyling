---
title: Documentation
summary: What Keyling is, the layers it is made of, and where to start reading for each goal.
group: start
order: 0
---

## What Keyling is

Keyling is open-source firmware and host tools for the Waveshare ESP32-S3-LCD-1.47 development board.

- Plug it in over USB and the computer sees an ordinary keyboard and mouse. No drivers needed.
- Connect it to Wi-Fi and scripts or AI agents can press keys and move the mouse over the local network.
- When you need a gamepad, switch it to gamepad mode and the computer sees an XInput gamepad (Xbox 360 controller compatible). It is one mode at a time: in gamepad mode there is no keyboard or mouse.
- The device runs timelines on schedule. Output must be armed first, and one press of the BOOT button stops it at any time.

Two ways to use it:

| Mode | Description |
|---|---|
| Macros | Macros are stored on the device and run with a click of BOOT. Nothing needs to run on the computer |
| Live control | An agent or script sends keyboard and mouse actions over Wi-Fi, through the `stick` command line, the MCP server, or the HTTP API |

Both work in gamepad mode too: gamepad macros are stored on the device, and an agent or script can send gamepad actions over Wi-Fi.

The device only presses keys on time. Which keys to press and which window is in the foreground are up to you, your macro, or your agent.

## Components

| Part | Where | What it does |
|---|---|---|
| Rescue firmware | Device | Wi-Fi, Wi-Fi setup, updates, logs, minimal UI. Always present, rarely updated |
| Kernel | Device | USB keyboard and mouse and gamepad mode, display, microSD card, app management, Lua runtime, device web app |
| Apps | Device storage | Lua apps with hot reload. The macro player is one of them |
| Device web app | Device storage | Open the device address in a browser: macro editing, API testing, settings |
| Host tools | Computer | The `stick` command line and the `stick-mcp` MCP server, with matching features |
| Software-layer SDK | Computer | `stick-sdk`: click, type, and drag by screen coordinates, with an optional human style and post-run verification |

The parts on the device and the host tools make up the hardware layer, which only handles on-time execution and baseline reliability. Human style, pixel targeting, and foreground window checks belong to the [software-layer SDK](/en/docs/sdk). The host tools and the SDK are currently fully tested only on Windows.

The repository, command line, protocol headers, and device IDs keep the early codename `stick`: for example the `stick` command and device IDs like `stick-xxxxxx`.

## Where to start

| I want to… | Read |
|---|---|
| Start from a new board without installing a dev environment | [Quick start](/en/docs/quick-start) |
| Learn about the screen, BOOT button, LED, and microSD card | [Device and screen](/en/docs/hardware) |
| Change the screen style or brightness | [Device and screen](/en/docs/hardware#screen-settings) |
| Switch Wi-Fi networks, or find the device address | [Wi-Fi setup and networking](/en/docs/wifi) |
| Manage the device from a browser | [Device web app](/en/docs/device-web) |
| Update the firmware, or recover a device that won't boot | [Updates and recovery](/en/docs/update-recovery) |
| Write a macro and run it with BOOT | [Macros](/en/docs/macros) |
| Use the device as a gamepad and build gamepad macros | [USB modes](/en/docs/hardware#usb-modes), [Gamepad macros](/en/docs/macros#gamepad-macros) |
| Understand the risks and safeguards first | [Safety and limits](/en/docs/safety) |
| Let an AI agent operate my computer | [Connect an AI agent](/en/docs/agent) |
| Click and type by screen coordinates, and check the foreground window | [Software-layer SDK](/en/docs/sdk) |
| Write a plan for the SDK to run | [Plan format](/en/docs/sdk-plan) |
| Manage the device from the command line | [The stick command line](/en/docs/cli) |
| Call the API from my own code | [HTTP API](/en/docs/http-api) |
| Run my own code on the device | [Lua apps](/en/docs/lua-apps) |
| Modify and build the firmware myself | [Build the firmware yourself](/en/docs/build) |
| Troubleshoot a problem | [FAQ and troubleshooting](/en/docs/faq) |
| Look up a term | [Glossary](/en/docs/glossary) |

Keyling types into whichever window is in the foreground. Read [Safety and limits](/en/docs/safety) before you use it.

Source code and developer docs: [github.com/kk8o/keyling](https://github.com/kk8o/keyling), MIT license.
