---
title: HTTP API
summary: The concepts of the device HTTP API (pairing, request signing, endpoint groups, actions and timelines, the gamepad, macros) and where to try it online. Endpoint details are in the API reference.
group: integrate
order: 120
---

## Overview

The device serves an HTTP API on port 80, with every path under `/v1`. The `stick` command line, the MCP server, and the device web app all use this same API.

- Requests and responses are JSON, in UTF-8.
- Success: `{"ok": true, ...}`.
- Failure: an HTTP status code plus `{"ok": false, "error": "<code>", "message": "<description>"}`.
- The device's HTTP server is single-tasked: long polling isn't supported, and no single request should take long. Connections can be reused.

Parameters, request and reply fields, examples and error codes of every endpoint are in the [API reference](/en/docs/api/), generated from the API definition openapi.json, which you can also [download](/openapi.json). This page covers only the concepts and entry points; behavior rules such as boot, Wi-Fi setup and leases are on GitHub in [docs/interfaces.md](https://github.com/kk8o/keyling/blob/main/docs/interfaces.md).

## Try it online

![The API page: pick an endpoint, fill in parameters, send a request and see the response](/assets/img/web/api.png "The API page of the device web app")

The **API** page of the device web app lists every endpoint, at `http://<device-address>/#/api`. Select an endpoint to read its description, fill in parameters, and send it live; the browser handles signing. Endpoints that press keys, reboot the device, or change data require you to tick a confirmation box before sending.

## Pairing

Pairing is how you obtain the device's key. Both endpoints below need no authentication and are available only in the kernel.

1. `POST /v1/pair` with body `{"name": "My Script"}`. The name is 1–32 bytes and appears on the device screen. Response:

   ```json
   {"ok": true, "id": "…", "code": "4821", "expires_s": 30}
   ```

2. Tell the user that `4821` will appear on the device screen and to click BOOT to allow.
3. Poll `GET /v1/pair?id=<id>` once a second until `state` becomes `approved`, `denied`, or `expired`.
4. The `approved` response includes `key`, 64 hex digits. **It is returned only once**, so save it immediately.

Only one request can be waiting at a time; otherwise the response is 409 `busy`. For fields and error codes, see [API reference: Pairing](/en/docs/api/pair).

## Authentication

Every `/v1` endpoint requires a signature, except the following:

- `GET /v1/info`
- `GET /v1/nonce`
- `/v1/pair`
- Static files of the setup page and the device web app

To sign a request:

1. Get a one-time nonce with `GET /v1/nonce`: `{"nonce": "…", "ttl_s": 60}`. Each nonce can be used only once and expires after 60 seconds.
2. Compute the SHA-256 of the request body, as lowercase hex. Do this for an empty body too.
3. Compute `mac = HMAC-SHA256(key, "stick-v1\n" + method + "\n" + URI + "\n" + nonce + "\n" + body hash)`, as lowercase hex. The method is uppercase; the URI is the path plus query string exactly as it appears in the request line.
4. Send two headers with the request:

   ```text
   X-Stick-Sha256: <body hash>
   Authorization: Stick <nonce>:<mac>
   ```

Responses that pass through the authentication check carry an `X-Stick-Nonce` header containing the next nonce. You can use it directly for the next request and skip a `GET /v1/nonce`.

Python example:

```python
import hashlib, hmac, json, urllib.request

def call(base, key_hex, method, uri, obj=None):
    body = json.dumps(obj).encode() if obj is not None else b""
    nonce = json.load(urllib.request.urlopen(base + "/v1/nonce"))["nonce"]
    sha = hashlib.sha256(body).hexdigest()
    msg = f"stick-v1\n{method}\n{uri}\n{nonce}\n{sha}".encode()
    mac = hmac.new(bytes.fromhex(key_hex), msg, "sha256").hexdigest()
    req = urllib.request.Request(base + uri, data=body if body else None, method=method, headers={
        "X-Stick-Sha256": sha,
        "Authorization": f"Stick {nonce}:{mac}",
        "Content-Type": "application/json"})
    return json.load(urllib.request.urlopen(req))

call("http://192.168.1.50", KEY, "POST", "/v1/hid/arm", {"seconds": 60})
```

Authentication errors (`auth_required`, `bad_nonce`, `bad_mac`, `unpaired`, `body_mismatch`) and other errors any endpoint can return are listed under [Common errors](/en/docs/api/#common-errors) in the API reference. A 401 `bad_nonce` reply carries a new nonce in its headers, so you can resend right away.

## Endpoint groups

- [Device](/en/docs/api/device): info, status, logs, restart, locating the device, screen language, time zone, BOOT button events
- [Wi-Fi](/en/docs/api/wifi): saved networks, adding and forgetting, and the `/prov/*` endpoints the phone setup page uses during Wi-Fi setup
- [Pairing](/en/docs/api/pair): request pairing, collect the key
- [HID keyboard and mouse](/en/docs/api/hid): arming, sending actions, timelines (including gamepad records), timelines on the microSD card, emergency stop, monitor screen, USB mode
- [Apps and macros](/en/docs/api/apps): app management, messages and events, running Lua; the macro player is controlled through messages
- [Storage files](/en/docs/api/fs): files in device storage
- [microSD card](/en/docs/api/sd): files on the microSD card, read and written in chunks
- [Screen](/en/docs/api/screen): screenshots, UI object tree, full-screen mockup preview
- [Updates and boot](/en/docs/api/ota): firmware updates, confirm, rollback, switching firmware, crash dumps
- [Debug and drills](/en/docs/api/debug): fault injection, for development

The rescue firmware implements only a subset: it has no HID, apps, files, microSD card, pairing, or device web app, and those paths return 404.

## Sending keyboard and mouse actions

The basic flow:

1. `POST /v1/hid/arm` with body `{"seconds": 60}`: arm output and get a lease.
2. `POST /v1/hid` with body `{"actions": [...]}`: send actions. Response: `{"ok": true, "seq": 8, "queued": 5}`.
3. `POST /v1/hid/lock`: wrap up when done, releasing and disarming (not an emergency stop). To stop at once, use `POST /v1/hid/disarm`: emergency stop and disarm.

```json
{"actions": [
  {"tap": "S", "mods": ["ctrl"]},
  {"text": "hello"},
  {"move": [100, 0]},
  {"click": "left"},
  {"wait": 200}
]}
```

- The call returns as soon as the actions are queued; it doesn't wait for them to finish. To find out whether they have been sent, check `GET /v1/hid`: once `done_seq` is at least the batch's `seq`, the batch has been handled, but a batch that was cleared (lease expiry, emergency stop and so on) also counts as handled. Check `last_drop` (the batch range and reason of the most recent queue clear) and `dropped` (items dropped so far) to tell whether it was executed or dropped. `executed` counts the items actually executed.
- Not armed: 403 `hid_locked`. The computer hasn't recognized the device: 503 `not_mounted`. The queue can't hold the whole batch: 429 `queue_full`. Malformed actions: 400 `bad_action`, and nothing in the batch is queued.
- At most 512 actions per request; the queue holds 4096 entries in total.
- Every action form and field is in [API reference: POST /v1/hid](/en/docs/api/hid#post-v1-hid); key, modifier, mouse button and media names are in the [name tables](/en/docs/api/hid#names).
- If the lease expires without renewal, the device clears its queue, releases everything, and disarms on its own. For long tasks, call `arm` again periodically to renew.

The JSON action format is frozen and will not get new actions. New features are added only to timelines. Macro steps use the same format, plus a few macro-only extensions; see [Macro JSON](/en/docs/macros#macro-json).

Gamepad mode has no keyboard or mouse: `POST /v1/hid` accepts only `wait` there, and any other action returns 409 `wrong_usb_mode`. The gamepad is driven through timelines; see [Gamepad](#gamepad) below.

## Timelines

A timeline is the device's only execution format: the layer above decides when each frame is sent and what it contains, and the device executes frame by frame on time, without any modeling or randomness of its own.

- A sequence of 6-byte little-endian records: `dt` (u16), `op` (u8), `a` (u8), `b` (i8), `c` (i8).
- `dt` is how many milliseconds after the previous record finishes to run this one, 0–5000.
- `op` is the operation: key down, key up, relative move, mouse button, wheel, release all, media key, absolute pointer, and so on.
- Frames are at least 4 milliseconds apart. The device schedules against ideal timestamps, so rounding errors don't accumulate; per-frame accuracy is about 1 millisecond.
- A batch holds 1–4096 records. The whole batch is validated first and queued only if every record is valid.

```text
POST /v1/hid/timeline?tag=run_x
Content-Type: application/octet-stream

<6-byte records, back to back>
```

Keys pressed in a timeline must be released by the timeline itself, or end it with a "release all" record. For longer sequences, the host sends batches and renews the lease; or put the file on the microSD card and use `POST /v1/hid/play_file` to have the device read and play it as it goes, up to 16 MB per file.

Absolute pointer coordinates range from 0 to 32767, spread evenly across the computer's primary display, and are unaffected by mouse acceleration. Secondary displays can't be reached.

For the op code table and examples, see [API reference: POST /v1/hid/timeline](/en/docs/api/hid#post-v1-hid-timeline); key usage codes, modifier bits, mouse button bits and media usage codes are in the [name tables](/en/docs/api/hid#names). Host-side encoding and checks live in [host/stick/hidtl.py](https://github.com/kk8o/keyling/blob/main/host/stick/hidtl.py).

## Gamepad

For every request from switching modes to sending actions and reading state, with example bytes, see [Guide: Gamepad](/en/docs/api/#guide-gamepad) in the API reference.

`POST /v1/usb` with body `{"mode": "xinput"}` puts the device in gamepad mode: the whole device is one XInput gamepad (Xbox 360 controller compatible), with no keyboard or mouse. `{"mode": "hid"}` switches back to keyboard and mouse; `serial` is the USB serial port used for debugging.

- The device restarts about 0.5 seconds after replying. The mode is stored on the device and survives power cycles.
- While output is armed or actions are still queued, the reply is 409 `busy` and nothing changes. Call `POST /v1/hid/lock` first, or wait for the queue to drain.
- Arming, leases and the emergency stop work as before. Whenever output stops, the gamepad is reset to neutral: every button released, triggers at zero, sticks centered.

The gamepad is driven only through timelines. The gamepad records:

| Record (`op`) | Effect |
|---|---|
| `pad_down` / `pad_up` | Hold or release a gamepad button |
| `pad_trigger` | Jump a trigger to a value and keep it there |
| `pad_stick_x` + `pad_stick` | Jump a stick to a position and keep it there |
| `pad_seg` + `pad_data` | A segment: a ramp or an oscillation on one channel (a button, a trigger or a stick), such as a stick gliding to a position, a circle, or button mashing |

- Gamepad records only change the state of the gamepad engine on the device. They send no frame of their own and are not bound by the 4 ms frame spacing. Each time the computer polls, the engine evaluates the state for that instant and hands over a new report if anything changed, about 1000 reports per second.
- Records at the same moment (`dt` 0) land in the same report, so buttons, sticks and triggers can change together in a single report.
- When a segment ends, its channel keeps the last value. A segment that starts later on the same channel takes over from the earlier one.
- `POST /v1/hid/timeline?replace=1` drops the records still queued, freezes any segment that is changing at its current value, and starts this batch now, without resetting the gamepad to neutral. `replace=keep` only drops what is queued and lets changing segments carry on. Keyboard and mouse timelines accept `replace` too.
- Gamepad records sent in keyboard and mouse mode, or keyboard and mouse records sent in gamepad mode, return 409 `wrong_usb_mode`, and nothing in the batch is queued.

Read the state with `GET /v1/hid`:

- `usb` is the current USB mode.
- `pad` is an object in gamepad mode and `null` otherwise: `buttons` held, the triggers `lt` `rt`, and the sticks `lx` `ly` `rx` `ry`, all as in the report most recently handed to the computer; `segs`, the channels still changing; and `rumble` and `led`, the rumble and player LED the computer has sent.
- To wait for a batch to finish: `done_seq` only says the records have run, and a segment merely starts at that point. Also wait until `pad.segs` holds no segment that ends on its own; a segment whose `left_ms` is `null` runs until something takes it over.

You rarely need to build these records by hand. The host tools take a set of gamepad actions (`btn`, `stick`, `circle`, `together` and so on, the same format as the steps of a [gamepad macro](/en/docs/macros#gamepad-macros)) and expand them into a timeline for you: `stick pad-send` on the command line (see [The stick command line: Gamepad](/en/docs/cli#gamepad)) and the MCP tool `stick_pad_send`. For op codes and parameters, see [API reference: POST /v1/hid/timeline](/en/docs/api/hid#post-v1-hid-timeline); for switching modes, [API reference: POST /v1/usb](/en/docs/api/hid#post-v1-usb).

## Monitor screen

`POST /v1/monitor` sets the name, status, step and progress shown on the monitor screen, replacing what was there. It carries a `ttl_s` (1–3600 seconds, 60 by default) and clears itself when that expires; every call restarts the timer, so set it again before it expires to keep it longer. `{"clear": true}` clears it at once, whoever set it. The monitor screen closes as soon as the status expires or is cleared. `state` can be `ready`, `running`, `done` (green), `stopped`, or `error`. It only changes the screen and sends no input; scripts operating the computer should use it to tell the user what they are doing. Between this and an app's `monitor.set`, the later one wins; when neither is set and a network source is armed or running, the screen shows **Live control** on its own.

For how the monitor screen looks, see [Monitor screen](/en/docs/hardware#monitor-screen); for its fields, see [API reference: POST /v1/monitor](/en/docs/api/hid#post-v1-monitor).

## Macros

For the request and example reply of each step, see [Guide: Macros](/en/docs/api/#guide-macros) in the API reference.

Macros have no endpoints of their own. A macro is a JSON file that you manage with the file endpoints; which one is current and when it runs is something you tell the macro player on the device through app messages. So HTTP can do what MCP, the command line and the Python library do: create, edit, dry-walk and run macros.

Macro files:

| Where | Path | Endpoints |
|---|---|---|
| Device storage | `/data/macro/<macro-name>.json` | `GET /v1/fs/list?path=/data/macro` to list; `GET`, `PUT` and `DELETE /v1/fs?path=…` to read, write and delete |
| microSD card | `/stick/data/macro/<macro-name>.json` | `/v1/sd/list` and `/v1/sd`, read and written in chunks |

The file name is the macro name. The file endpoints don't check the content: after writing, dry-walk the macro with `plan` (below), or upload with `stick macro put` or the MCP tool `stick_macro_put`, which validate first. If the file you changed is the current macro, send `reload` afterwards.

To control the player, send `POST /v1/apps/msg`; the `data` of the body is one command.

```json
{"data": {"cmd": "select", "name": "示例", "where": "fs"}}
```

Here `示例` is the macro name, meaning "Example".

| `cmd` | Effect | Event in response |
|---|---|---|
| `select` | Make `name` the current macro; `where` is `fs` (device, the default) or `sd` (microSD card) | `selected` |
| `run` | Run the current macro. With `name`, test-run that macro once without changing the current macro; with `rounds` (1–20), stop after that many rounds | `started`, then `done` when it finishes |
| `stop` | Stop and reset | `stopped` |
| `reload` | Read the current macro's file again | `selected` |
| `plan` | Dry-walk: send no input, check the macro, and report steps per round, roughly how long it takes, and what the first steps would send. Give `name`, or pass the macro JSON directly as `doc` without uploading it | `plan` |

- The endpoint replies as soon as the message is queued; it doesn't wait for the player. Read the player's responses from `GET /v1/apps/events`. A failure arrives as an `error` event whose `message` gives the reason.
- The `done`, `stopped` and `error` events carry `sent_keys`, the number of actions actually sent in that run.
- A macro is either a keyboard macro or a gamepad macro (`kind` at the top level). The player runs only the kind that matches the current USB mode and answers with `error` for the other; each mode remembers its own current macro.
- If no app is running the reply is 409 `no_app_running`; if the player stopped on an error, 409 `app_error`.

For the macro format, see [Macros](/en/docs/macros); for the fields of messages and events, [API reference: POST /v1/apps/msg](/en/docs/api/apps#post-v1-apps-msg).

## Python library

The repository's Python package `stick` wraps connecting, signing, batched sending, and lease renewal, and can be imported directly: `stick.client.Client` and `stick.ops`. See [host/README.md](https://github.com/kk8o/keyling/blob/main/host/README.md) on GitHub.
