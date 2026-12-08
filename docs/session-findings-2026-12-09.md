# Session findings, 2026-12-08 to 2026-12-09

Work on the printer, the driver, and the macros, in the order it happened. Each item says what
was seen, what was done, and what is still open. Sources are the Klipper log, the Moonraker log
and the captures in `dumps/`.

## 1. Protocol

- **Slot byte is a bitmask.** Feed and rewind use `01 02 04 08` for slots 1-4. The capture shows
  `T1D` as `08`. The earlier 1-based reading was wrong for slots 3 and 4. The driver now sends
  `1 << (SPOOL-1)`.
- **Feed sequence:** start `10 <mask> 00 00` (reply `00`), poll `10 <mask> 05 00` (reply status and
  a float32 length), stop `10 <mask> 06 00` (no reply).
- **Rewind:** `11 <mask> <op>`. Op 00 and op 01 were seen. The stop condition is still unknown.
- **Filament sensor:** `08` reply `0F` means all four slots report filament.
- **Box state:** `0A` reply status 0. Byte 0 is constant, and no active-spool field is known.
- **Buffer query `0F` returned status `01`** when sent on 2026-12-08 at 23:58. The function is
  unverified, and this may only mean it is unsupported.

## 2. Heartbeat and link

- The stock host sends a cycle about every 4 s while the printer is up: broadcast `A1 FE FE`, online
  check `A2`, and box state `0A`.
- The driver did not send any of these when idle. It now sends an online check every 4 s
  (`heartbeat_interval`). After three missed replies it reopens the port and reconnects.
- A reader-thread failure used to leave the link marked as connected. It now marks the link down.
- Deployed 2026-12-09 00:00. Over one minute: 0 misses, and the box answered every check.

## 3. CFS red LED

- The red blinking LED stopped after the heartbeat deploy. All four LEDs turned white. The screen
  showed `1`, the box temperature (27) and humidity (29).
- The cause is not known. The Klipper restart, the heartbeat, or the box clearing its own state
  could each explain it. Box state queries returned status 0 during the incident.

## 4. Moonraker and Mainsail

- Mainsail's websocket kept dropping with pong timeouts of 10 to 25 s. The printer's Wi-Fi
  (`wlan0`) showed about 110 ms average ping, spikes to 600 ms, and 5% loss, against about 6 ms
  earlier. This is most likely the cause.
- My Moonraker restart (`S56moonraker_service restart`) failed to bring the service back, so Mainsail
  was down for about two minutes. Starting it manually restored it. This was my mistake.
- Moonraker logs a traceback when a macro error is returned through the HTTP `gcode/script` route
  (`Illegal characters (CR or LF) in header`). Use the Mainsail console for macro tests.

## 5. Homing

- `G28 XY` (no space) is parsed as one parameter, `XY`. Klipper then homes all axes, including Z,
  through Creality's `prtouch_v2` path (`homing.py` cmd_G28 -> `G28_Z`).
- `G28 X Y` (spaced) goes through `[homing_override]` in `sensorless.cfg`. The first XY home after
  a restart lifted Z by 3 mm through `_IF_MOVE_XY` -> `_IF_HOME_Z`.
- Fixes: `HOME_XY` macro (`G28 X Y`), and `_IF_HOME_Z` removed from `_IF_MOVE_XY` on the printer.
  The Z lift is gone, so keep the nozzle clear of the bed when homing XY.

## 6. Cut sensor and probe

- The cut sensor is `nozzle_mcu:PA8` (`box.cfg:44`). It is read with `[gcode_button cfs_cut]`.
  This Klipper build has no `[button]` section.
- First successful probe (2026-12-09 00:24:55): the sensor closed at **Y = 305.50** from a start at
  Y = 230.00 with 0.5 mm steps. The factory `cut_pos_y` is 306.0.
- The probe left the head on the blade, which is why it now backs off to pre-cut Y.
- Five probe calls logged only their start line, and the cause is not known. The probe now refuses
  while a run is active (`cut_probe_active`), and `CFS_CUT_PROBE_STOP` cancels a run.
- `CFS_CUT_FILAMENT` was called three times (00:23:38, 00:23:52, 00:24:31). The user sent them by
  hand to test the guard. The guard refused each one, as designed.

## 7. Macros and config deployed to the printer

- Driver: `creality_cfs.py` with `CFS_FEED`, `CFS_REWIND`, `CFS_RESET_ERROR`, the heartbeat, and the
  reader-thread fix.
- Config: `creality_cfs.cfg` (hex values written in decimal, since Klipper's `getint` rejects hex),
  `cfs_macros.cfg`, `start_print.cfg`, and `cfs_active.cfg`. `box.cfg` is no longer included.
- Stale `#*# [auto_addr]` block removed from the SAVE_CONFIG section. Klipper was loading `auto_addr`
  from it, which needs `serial_485`.
- Full list of printer changes and revert commands: `docs/printer-override.md`.

## 8. Test print status

- `Cube_ColorChangeTest_6m13s.gcode` is on the printer at `/usr/data/printer_data/gcodes/`. It starts
  on `T0` (spool 1) and changes to `T2` (spool 3) at about line 924.
- It will not finish yet: the mid-print change stops at `CFS_CUT_FILAMENT` (no verified stroke), and
  the first-load feed default (1300 mm) is unsafe with the nozzle hot.

## Open

1. Cut stroke: how far to go past the contact point, and whether the factory uses a separate motor.
2. First-load stop condition. Feeding into a hot nozzle needs a stop when filament reaches the extruder.
3. Rewind stop condition. The slot sensors are not used yet.
4. Fifth CFS sensor (after the gear). Not located in the captures.
5. Red LED cause. Watch for it to return, and read the box error state if it does.
6. Mainsail websocket stability on Wi-Fi. Confirm after the signal is improved.
