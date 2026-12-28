# Two Trees Bluer V3-90P for Home Assistant

[![Validate](https://github.com/kilingon/ha-two-trees-bluer/actions/workflows/validate.yaml/badge.svg)](https://github.com/kilingon/ha-two-trees-bluer/actions/workflows/validate.yaml)
[![HACS Custom](https://img.shields.io/badge/HACS-Custom-orange.svg)](https://hacs.xyz)

<p align="center">
  <img src="docs/bluer-v3.jpg" alt="Two Trees Bluer V3 3D printer" width="260">
</p>

Monitor your **Two Trees Bluer v3** 3D printer in Home Assistant, locally and
without a Raspberry Pi, OctoPrint or Klipper.

The Bluer v3 ships with Marlin and an MKS WiFi module. That module listens on a
raw TCP socket (port 8080). This integration polls it over your LAN.

> **Unofficial.** This project is not affiliated with Two Trees or Makerbase.
> The Two Trees name and logo are trademarks of their respective owner and are
> used here only to identify the supported printer.

## Features

- Nozzle and bed temperature, plus their target temperatures
- Print progress, elapsed print time, and the name of the file being printed
- Estimated time remaining, extrapolated from how long the last 3 % of progress took
- Keeps the last known value through short Wi-Fi dropouts (retries once, then
  tolerates up to 4 failed polls in a row, about a minute)
- Print state (idle / printing / paused)
- A **print event** entity that fires when a print starts, pauses, resumes,
  finishes or stops, for use in automations
- `Printing` and `Heating up` binary sensors
- **Pause print**, **Resume print** and **Cancel print** buttons (refused unless the
  printer reports a matching state, and confirmed against the printer's own state).
  Cancel is disabled by default; enable it in the entity settings
- **Home all axes**, **Home X / Y / Z**, **Release motors**, **Fan on / off**,
  **Preheat PLA / PETG** (200/60 and 240/70 °C) and **Cool down** buttons, accepted
  only while the printer is idle
- **Manual G-code** text entity, **disabled by default**: type one G-code or M-code
  line and it is sent to the printer, with the reply shown in the `reply` attribute.
  Safety checks apply (see below)
- **Set bed target** and **Set nozzle target** number entities (limits 0-100 and 0-250 °C,
  enforced in the integration; each change is read back from the printer to confirm it)
- Wi-Fi signal strength and display firmware name (diagnostic, disabled by default)
- Fully local polling, no cloud
- Config flow (set up from the UI), English and Turkish translations

Polling only sends query commands. The one thing it can change is the **heater
targets** (the number entities) and pause, resume or cancel a running print, and
home the axes, release the motors, run the fan or preheat, and only when you press or set them. It
never starts a print. Pause, resume, cancel, homing of all axes and the heater targets were verified on a
real printer; the per-axis home and fan buttons were not yet.

## Requirements

- A Bluer v3 whose Wi-Fi module is connected to your network and reachable from
  Home Assistant on TCP port 8080.
- Home Assistant 2024.12 or newer.

To check reachability, run the probe script from a computer on the same network:

```
python3 tools/probe.py <printer-ip>
```

It sends only read-only queries (`M115`, `M105`, `M27`, `M992`, `M994`, `M997`) and
prints the raw replies.

## Installation

### HACS (custom repository)

1. In HACS, open the menu (⋮) and choose **Custom repositories**.
2. Add `https://github.com/kilingon/ha-two-trees-bluer` with the
   category **Integration**.
3. Install **Two Trees Bluer v3** and restart Home Assistant.

### Manual

Copy `custom_components/two_trees_bluer` into your Home Assistant
`config/custom_components/` folder and restart.

## Setup

1. **Settings → Devices & services → Add integration**
2. Search for **Two Trees Bluer v3**
3. Enter the printer's IP address (port defaults to 8080)

Give the printer a fixed IP (DHCP reservation) so the address does not change.

## Entities

| Entity | Notes |
| --- | --- |
| Nozzle temperature / target | °C |
| Bed temperature / target | °C |
| Print progress | % |
| Print time elapsed | Stored in seconds, shown in minutes |
| Estimated time remaining | Stored in seconds, shown in minutes. Unknown until progress has moved 3 % and when no print is running |
| Print state | `idle`, `printing`, `paused` |
| Print file | File name of the current print |
| Print event | Event entity: `started`, `paused`, `resumed`, `finished`, `stopped`. Attributes: `file_name`, `progress`, `elapsed_seconds` |
| Printing | On while printing, off when idle or paused |
| Set bed target / Set nozzle target | Number entities. Send `M140` / `M104` and confirm with `M105`. Maximum 100 °C bed, 250 °C nozzle |
| Pause print / Resume print | Buttons. Send `M25` / `M24` and wait up to 20 s for `M997` to report `PAUSE` / `PRINTING` |
| Home all axes / Release motors | Buttons. Send `G28` / `M84`. Only accepted while `M997` says `IDLE`. The printer sends no position back, so the integration cannot tell whether the move happened. Homing was checked by eye on a real printer; releasing the motors was sent and answered but its effect was not observed |
| Home X / Y / Z, Fan on / off | Buttons. Send `G28 X`/`Y`/`Z`, `M106 S255`, `M107`. Only accepted while idle. **Not tried on a real printer yet**; the printer returns no fan or position data, so the integration cannot show their state |
| Preheat PLA / PETG, Cool down | Buttons that set both heater targets (200/60, 240/70 and 0/0 °C), each read back from the printer. Only accepted while idle |
| Manual G-code | Text entity, **disabled by default**. Sends one line (max 100 characters, a single G or M code with its parameters). Heater targets are limited to 0-100 °C bed and 0-250 °C nozzle and the fan to 0-255 even here. Blocked: `M997` (firmware update), `M500`, `M502` (settings), `M303` (PID autotune). G-codes and motor switches (`M17`, `M18`, `M84`) are only sent while the printer is idle. The printer returns data for few commands, so most replies are just `ok` |
| Cancel print | Button, **disabled by default**. Sends `M26`, which ends the print for good (the printer switches the heaters off itself). Only works while printing or paused. Put it behind a confirmation on your dashboard (`tap_action: confirmation`) |
| Heating up | On while the nozzle or bed is more than 3 °C below a target that is set |
| Wi-Fi signal | dBm, diagnostic, disabled by default |
| Display firmware | Diagnostic, disabled by default |

## Automations

Notify when a print finishes (adjust the entity id to yours, and the notify
action to the service you use):

```yaml
triggers:
  - trigger: state
    entity_id: event.two_trees_bluer_v3_print_event
    attribute: event_type
    to: finished
actions:
  - action: notify.notify
    data:
      message: "The print on the Bluer v3 has finished."
```

Use `to: stopped` to be told when a print ends early. The printer gives no way to
tell a cancelled print from a failed one, so both are reported as `stopped`.

## Known limitations

- **Events are only fired for changes Home Assistant sees.** Nothing fires for a
  print that was already running when Home Assistant started, or for one that
  started and ended while the printer was unreachable for more than about a
  minute.
- **Print state comes from the printer's own `M997` reply** (`IDLE`, `PRINTING`,
  `PAUSE`). `M997` was verified on an idle printer only; `PRINTING` and `PAUSE`
  come from the MKS protocol documentation. If a printer does not answer it, the
  state is inferred from the loaded file, progress and the elapsed-time counter
  (a stalled counter means `paused`).
- After a cancel the printer keeps reporting the old elapsed time while idle, and
  progress goes back to 0.
- A print that was at 99 % or more when it ends is reported as `finished`, even
  if the printer already reset its progress to 0.
- **The remaining-time estimate is rough.** The printer's progress is not linear
  in time. On one recorded 2 h 25 min print it ran about five times slower per
  percent at the start than at the end. Replaying that print, the estimate was
  unreliable below roughly 40 % (from far too short to several times too long),
  too short by 6 to 33 % between 40 % and 75 %, and several minutes too short
  over the last 20 %. It is a guide, not a countdown. Treat it with care before
  using it in automations.
- The MKS module accepts only a few simultaneous TCP clients. Each poll opens a
  short connection every 15 seconds and closes it again.
- The file size reported by the printer is unreliable and is not exposed.

## Reporting problems

Please open an issue and include:

- Home Assistant version and the integration version
- Output of `tools/probe.py` taken **while idle** and, if possible, **while printing**
- Debug logs: add to `configuration.yaml`

  ```yaml
  logger:
    logs:
      custom_components.two_trees_bluer: debug
  ```

## Development

```
pip install -r requirements_test.txt
pytest
```

The tests replay replies captured from a real printer against a fake TCP
server and run the config flow and sensors inside a real Home Assistant core.

## License

MIT, see [LICENSE](LICENSE).
