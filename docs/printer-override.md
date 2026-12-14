# Printer override (test setup, 2026-12-08, updated 2026-12-10)

What is running on the K1 Max now, and how to get back to the factory setup.

## What was changed on the printer

| Path | Change |
|---|---|
| `/usr/share/klipper/klippy/extras/creality_cfs.py` | Added (copy of `extras/creality_cfs.py`) |
| `/usr/data/printer_data/config/printer.cfg` | `[include box.cfg]` replaced by `[include cfs_active.cfg]`. The stale `#*# [auto_addr]` block in the SAVE_CONFIG section was removed (it made Klipper load `auto_addr`, which needs `serial_485`) |
| `/usr/data/printer_data/config/gcode_macro.cfg` | Stock `START_PRINT` and `END_PRINT` blocks removed (both are in `start_print.cfg` now) |
| `/usr/data/printer_data/config/cfs_active.cfg` | New. Includes the three CFS files below |
| `/usr/data/printer_data/config/creality_cfs.cfg` | New (`config/creality_cfs.cfg`) |
| `/usr/data/printer_data/config/cfs_macros.cfg` | New (`config/cfs_macros.cfg`) |
| `/usr/data/printer_data/config/start_print.cfg` | New (`config/start_print.cfg`) |

Backups, taken before the first change:
`/usr/data/printer_data/config/backup-pre-cfs-20261208_234938/` holds the original `printer.cfg`,
`gcode_macro.cfg`, `box.cfg`, and `printer.cfg.before-autosave-edit` (the copy with the
`#*# [auto_addr]` block).

## Not loaded anymore

`box.cfg` (`[serial_485]`, `[auto_addr]`, `[box]`), so the factory `box_wrapper` and
`serial_485_wrapper` modules are not active. The `.so` files are still in the Klipper extras
directory and are not loaded.

## Known gaps with this setup

- `PAUSE`, `RESUME` and `CANCEL_PRINT`: the factory macros call box commands that are gone
  (`DO_AFTER_PAUSE`, `BOX_ERROR_CLEAR`, `BOX_RESUME_EXTRUDE`, `END_PRINT_NO_M84` → `BOX_END`), so
  resume and cancel fail. `config/print_control.cfg` (2026-12-12, not deployed yet) replaces them
  with Klipper-only versions; see "Print control edits" below and `docs/klipper-builtins.md`.
  `PRINT_PREPARED` works since `START_PRINT` defines `variable_prepare`.
- `CFS_CUT_FILAMENT` raises an error until the cut stroke is verified (see `docs/cut-sequence.md`).
  Any tool change after the first one stops there, by design.
- `CFS_FEED_ACTIVE_SPOOL` feeds by length (default `CFS_STATE.feed_length`). The box counter is about
  0.96 mm per unit (one bench point), but from the parked position the box ignores an early stop,
  so do not load with it. Loads use `CFS_FEED_TO_SENSOR`, which stops on
  `filament_sensor_2` (tested on slots 2 to 4, 2026-12-10).
- Rewind: the box ends op 1 by itself (17 to 25 s). `_CFS_REWIND_SPOOL` does not check the
  sensors afterwards. `CFS_FILAMENT_STATUS DATA_HEX=01` reading `00` shows the shared path is clear.

## Print control edits (with `print_control.cfg`, 2026-12-12)

Two printer files need a hand edit when `print_control.cfg` is deployed (back them up first):

1. `gcode_macro.cfg`: remove the factory `[gcode_macro PAUSE]`, `[gcode_macro RESUME]` and
   `[gcode_macro CANCEL_PRINT]` blocks. `cfs_active.cfg` is included after `gcode_macro.cfg`, so
   ours would win anyway (Klipper merges sections with the same name and the later options win),
   but the factory `variable_*` lines would stay merged in.
2. `printer.cfg`, `[filament_switch_sensor filament_sensor_2]`: delete the last `runout_gcode` line,
   `BOX_CHECK_MATERIAL_REFILL` (box command, gone). This cannot be done from an include: that
   section comes after `[include cfs_active.cfg]` in `printer.cfg`, so its options win. The rest of
   the factory runout gcode (message, `G0 E30` when hot) stays.

## Clean printer.cfg and gcode_macro.cfg (for review, 2026-12-12)

`config/k1max/` holds alternative versions of the two factory files, made from the printer's
copies of 2026-12-12 (md5 `4e7e485c873f45aa0da3225177e519ea` and `29c12cb69a138126cbb33e5fbb2b96ad`).
They are not part of the `config/*.cfg` deploy. Deploying them replaces the two hand edits above.

- `printer.cfg`: `BOX_CHECK_MATERIAL_REFILL` removed from `filament_sensor_2`, and
  `[firmware_retraction]` added (0.8 mm at 40 mm/s, to verify). Everything else is factory,
  including `prtouch_v2`. Keep the printer's own `SAVE_CONFIG` block when copying: the one in the repo
  is a snapshot.
- **Assumption: prints start from Moonraker / Mainsail only.** The Creality screen and app
  (`/usr/bin/master-server`) do not start prints and are not supported for printing; macros that only
  they call are removed.
- `gcode_macro.cfg` keeps only what slicer G-code, Klipper, `sensorless.cfg` and
  `klippy/extras/virtual_sdcard.py` call:
  - `PRINTER_PARAM` (variables; `sensorless.cfg` homing and `M106` read them);
  - `M106` / `M107` (the K1 has no `[fan]`; its fans are `output_pin fan0..fan2`). `M106` is the factory
    mapping above each fan's minimum, without the quiet-mode branches. Fan numbers outside P0..P2
    (Orca's exhaust fan is `M106 P3`) are ignored; the factory macro sent them to the part fan;
  - `M141` / `M191` (Orca writes them in every flavor): the chamber temperature becomes the target
    of the exhaust, `[temperature_fan chamber_fan]`, through `SET_TEMPERATURE_FAN_TARGET`. `S0` goes
    back to the configured `target_temp`. The factory `M141` also switched `fan1` with `SET_PIN`,
    which is the same pin (PC0) as the exhaust controller; that is gone;
  - `END_PRINT_POINT_WITHOUT_LIFTING`: `virtual_sdcard.py` runs it at `END_PRINT` when Creality
    time-lapse is on [code]; it reads `PAUSE.retract` instead of the factory `PAUSE.extrude`.
- Removed from `gcode_macro.cfg`:
  - box calls: `PAUSE`, `RESUME`, `CANCEL_PRINT` (now `print_control.cfg`), `END_PRINT_NO_M84`,
    `END_PRINT_POINT`, `WAIT_PAUSE` (only `box_wrapper` calls it);
  - screen-only, called by name from `master-server` [strings] or behind a parameter only the screen
    sends: `Qmode`, `Qmode_exit` and the `M204` override (the factory quiet mode: stealthChop plus
    lower motor currents, speeds, accelerations and fans; Klipper's own `M204` is used),
    `LOAD_MATERIAL`, `QUIT_MATERIAL` and their fan/current helpers, `FIRST_FLOOR_PAUSE`,
    `FIRST_FLOOR_RESUME`, `FIRST_FLOOR_PAUSE_POSITION` (`SDCARD_PRINT_FILE FIRST_FLOOR_PRINT=`, which
    Moonraker never sends [code]), `PRINT_PREPARED`, `PRINT_PREPARE_CLEAR`, `PRINT_CALIBRATION`,
    `G29`, `ACCURATE_G28`, `IF_NEED_HOME`, `INPUTSHAPER`, `BEDPID`, `TUNOFFINPUTSHAPER`,
    `AUTOTUNE_SHAPERS`, `WAIT_TEMP_START`, `WAIT_TEMP_END`, `[delayed_gcode wait_temp]`. From Mainsail
    use `BED_MESH_CALIBRATE`, `SHAPER_CALIBRATE`, `PID_CALIBRATE HEATER=heater_bed TARGET=100` and
    `SAVE_CONFIG`.
- Moved: `M205` and `M900` to `config/k1max/marlin_compat.cfg`, an optional include (commented out
  in the clean `printer.cfg`) for a Marlin-flavor slicer profile. With Orca's Klipper flavor they are
  not used (`docs/orca-slicer.md`).
- New: `config/k1max/quiet_mode.cfg`, included by the clean `printer.cfg`. `QUIET_MODE ENABLE=1`
  puts the X/Y TMC2209 drivers in stealthChop and scales max velocity, acceleration,
  accel_to_decel and square corner velocity by `variable_factor` (0.65). It wraps
  `SET_VELOCITY_LIMIT` and `M204`, so the values the slicer sends during the print are scaled too.
  `ENABLE=0` puts back spreadCycle and the requested limits. Motor currents are never changed.
- The extruder and Z are not affected [code: `klippy/toolhead.py`, `kinematics/extruder.py`,
  `kinematics/corexy.py` on the printer]:
  - drivers: `_QUIET_MODE_APPLY` skips any extruder or `stepper_z` in the stepper list; their
    `[tmc2209]` sections keep `stealthchop_threshold: 0` (spreadCycle);
  - extrude-only moves (retracts, CFS load and purge) use `[extruder]` extrude-only limits, fixed at
    startup, not `SET_VELOCITY_LIMIT`;
  - a move with Z is limited by the lower of the toolhead limits and `max_z_velocity` 20 /
    `max_z_accel` 300. The scaled limits never go below those (or below the request, if lower), so
    Z-only moves run as without quiet mode. In a move with X/Y and Z (z-hop on travel) the Z part
    follows the slower X/Y move.
- The CFS cutter check, cut, purge and tool change run at the requested acceleration and speed even
  in quiet mode, so the cut keeps its force and the filament does not jam. `_CFS_FULL_LIMITS`
  holds the scaling off for the macro that took it (a cut inside a change keeps the change's
  hold). `CFS_CHANGE_ABORT`, `RESUME` and `CANCEL_PRINT` release a hold a failed step left on. The
  macros save the requested accel and velocity, not the scaled toolhead value. The drivers stay in
  stealthChop.
- With quiet mode on and `CFS_CUT_PARAMS.quiet_rehome_y: 1` (default 0), Y is homed again after the
  cutter check and the cut (in a tool change after the 20 mm retract), in case pushing the lever in
  stealthChop cost a step. Before the factory `G28 Y` it lifts Z by `rehome_y_lift` (2 mm, Z homed
  only), because Y homing crosses the bed. Afterwards it puts back the speed factor (`G28` runs
  `M220 S100`) and Y's stealthChop (homing restores spreadCycle), and returns to the saved
  position. The factory `G28 Y` homes Y twice with 2 s dwells and reloads the `default` bed mesh;
  about 7 s per change. Sensorless homing (`sensorless.cfg`) stays the
  only place a current may change, and only while homing. Homing returns the drivers to spreadCycle
  (this fork's `tmc.py` writes back the config value at the end of each homing move) [code], so
  `START_PRINT` applies quiet mode again after homing. `tests/test_k1max_clean.py` checks that no
  config file uses `SET_TMC_CURRENT`.
- `printer_params.cfg` stays included: this fork's `SET_VELOCITY_LIMIT` (`klippy/toolhead.py`) looks
  up the `[custom_macro]` object and fails without it [code]. With no `Qmode` macro and no
  `SET_QMODE_FLAG`, its quiet-mode cap never applies.
- `virtual_sdcard.py` turns `M600` in a print file into `PAUSE` [code], so it reaches
  `print_control.cfg`.
- Deploy (not done): back up both files, copy them over, paste the live `SAVE_CONFIG` block back into
  `printer.cfg`, restart Klipper, check `Printer is ready`.

## Creality services stopped (2026-12-13 05:20)

Prints start from Moonraker / Mainsail only and HelixScreen is the touch UI, so the Creality
services were stopped and their init scripts made non-executable. `rcS` runs each script as
`$i start`, so a non-executable one is skipped (HelixScreen disables `S99start_app` the same way).
Use `chmod a-x`: BusyBox `chmod -x` clears only the owner bit, and root still runs the script
through the group or other bit.

| Init script | What it ran | Why it is not needed |
|---|---|---|
| `S99creality-backend` (written by the HelixScreen installer at 04:30) | `master-server`, `app-server` (`web-server` is missing on this printer) | Backend for the Creality screen, Creality Print and the cloud app. A Klipper client on `/tmp/klippy_uds` whose binary holds the stock `BOX_*` commands [str]. No TCP port |
| `S70cx_ai_middleware` | `cx_ai_middleware` | AI first-layer and flow detection for `master-server` (`/tmp/ai_server_uds`) [str] |
| `S97webrtc` | `webrtc <serial>` | Creality cloud camera stream [inf]. Mainsail uses `mjpg_streamer` on port 8080 |
| `S99mdns` | `mdns --service _Creality-<serial>._udp.local` | Creality Print discovery |
| (none; `report.sh`, started by `master-server`/`app-server`) | `log_main` | Creality log reporting; stopped with `/usr/bin/report.sh stop` |

Kept:
- the camera (`cam_app`, `mjpg_streamer`, started by udev through `auto_uvc.sh`);
- `device_manager` and `ubusd` (hardware events over ubus; what depends on them is not known);
- `wipe_data` (the factory-reset helper; it deletes `/usr/data` settings and reboots, the recovery
  path);
- the boot scripts (`S05`..`S13`, `S58factoryreset`).

[log] After the stop: Klipper ready, CFS connected, camera snapshot HTTP 200, free memory up from
about 71.7 to 78.7 MB.

Revert: `chmod +x /etc/init.d/S99creality-backend /etc/init.d/S70cx_ai_middleware
/etc/init.d/S97webrtc /etc/init.d/S99mdns`, then start each one (or reboot). A HelixScreen update may
write `S99creality-backend` again executable: check `ls -l /etc/init.d/` after an update.

## How to revert

```sh
cd /usr/data/printer_data/config
B=backup-pre-cfs-20261208_234938
cp $B/printer.cfg $B/gcode_macro.cfg $B/box.cfg .
rm -f /usr/share/klipper/klippy/extras/creality_cfs.py cfs_active.cfg cfs_macros.cfg start_print.cfg creality_cfs.cfg
/etc/init.d/S55klipper_service restart
```

## Checks run after deploy

Read-only only. Klipper reports `Printer is ready`. `CFS_STATUS`: connected to
`/dev/serial/by-id/usb-1a86_USB_Serial-if00-port0`. `CFS_ONLINE_CHECK`: status 0, address 1,
uniid `5C 51 30 03 14 91 B0 15 4C 30 39 33`. `CFS_FILAMENT_STATUS`: `0F` (all four slots).
No feed, rewind, heater or motion command has been sent.

## Known issues to fix in macros

- `G28 XY` (no space) is one G-code parameter, `XY`. Klipper then homes all axes, including Z,
  through Creality's `prtouch_v2` path (`homing.py` cmd_G28 -> `G28_Z`). Use `G28 X Y`.
  Macros or UI buttons that send the joined form need fixing.
- `G28 X Y` (spaced) goes through `homing_override` (`sensorless.cfg`). The first XY home after
  a restart (`z_ready` = 0) lifts Z by `z_safe_g28` (3 mm) through `_IF_MOVE_XY` -> `_IF_HOME_Z`.
  This is a Z move, not a Z home, but it looks like one. Fix `_IF_HOME_Z` so XY-only homing does not move Z.
- `CFS_CUT_PROBE` repeated calls: several calls logged only the start line. Make the probe refuse
  while a run is active, and reset its state at the end.
- The probe does not retract after contact. The head stays on the blade. Add a back-off step.

## Macro fixes deployed (2026-12-09 00:28)

- `CFS_CUT_PROBE` refuses while a probe is running (`cut_probe_active`). `CFS_CUT_PROBE_STOP` cancels a run without moving.
- After contact the probe backs off to pre-cut Y (230.00) instead of staying on the blade.
- `CFS_CUT_PROBE` needs X and Y homed, and the loop stops if homing is lost.
- `CFS_HOME_XY` macro added: `G28 X Y`. Use it instead of `G28 XY`. The `G28 XY` typo itself cannot be fixed by macros: the
  Creality `prtouch_v2` handler reads the joined token as "no axes" and homes Z.
- On the printer, `sensorless.cfg` `_IF_MOVE_XY` no longer calls `_IF_HOME_Z`, so XY homing does not lift Z.
  Backup: `/usr/data/printer_data/config/backup-pre-macro-fix-20261209_002819/sensorless.cfg`.
  Tradeoff: the 3 mm pre-home Z lift is gone. Keep the nozzle clear of the bed when homing XY.

## Cutter and purge positions (`[cfs_positions]`)

Stored in `printer.cfg` so they survive restarts. Set them only after maintenance (frame, belts, skew).

1. Add the section to `printer.cfg` (the main file, not an include, so SAVE_CONFIG can write it):

   ```
   [cfs_positions]
   ```

2. Teach each point with the head at the position (CFS_HOME_XY first; CUT needs `cfs_cut` PRESSED):

   ```
   CFS_TEACH_POS NAME=PRECUT
   CFS_TEACH_POS NAME=CUT
   CFS_TEACH_POS NAME=PRECHUTE
   CFS_TEACH_POS NAME=CHUTE
   ```

3. Run `SAVE_CONFIG` once. It writes `precut_x/y`, `cut_x/y`, `prechute_x/y`, `chute_x/y` into `[cfs_positions]`, then restarts Klipper.

`extras/cfs_positions.py` provides `CFS_SAVE_POS` (used by `CFS_TEACH_POS`). `CFS_SAFE_MOVE` always moves Y to `precut_y - 30` before any X move, so the head never travels in X at the cutter line.

Cut stroke values (`CFS_CUT_FILAMENT`): `CUT_SPEED` default 7000 mm/min (stock `box.cfg` `cut_velocity`), `ACCEL` default 5000 (stock `M204 S5000`). The guard (`CFS_CHECK_CUT`) runs Y at 1800 mm/min (homing speed).

## Spool presence status (`printer.creality_cfs`)

The driver reads spool presence with fn `0x08` (payload `00`, reply = slot bitmask, `01 02 04 08` for slots 1 to 4). It caches the result and exposes it like a filament sensor:

- `printer.creality_cfs.spool1_detected` ... `spool4_detected`: True, False, or None before the first read.
- `printer.creality_cfs.mask`, `loaded_spools`, `age` (seconds since the read).

The cache refreshes every `presence_interval` seconds (default 30, `0` disables) from the heartbeat, and on `CFS_PRESENCE` or `CFS_FILAMENT_STATUS`. Presence is not yet used for anything except `CFS_UNLOAD_ALL`.

**Pause hook (not wired yet).** The plan is to pause the print when the active spool reports not detected, by checking `spool<N>_detected` for the active slot from a Klipper event or a macro. Not done. Do not rely on it to stop a print until this note is removed.

## CFS_UNLOAD_ALL (force rewind of one spool)

`CFS_UNLOAD_ALL` rewinds one spool (OP 0, then OP 1). It is the active spool (`CFS_STATE active_spool`), or with none set (after a restart) the spool the box reports in the shared path (connections bank `08 01`, `path_spool`). With nothing in the path it moves nothing. Spool presence is no longer used: a present spool is not necessarily loaded, and on the test box it picked the faulty slot 1. It does not rewind all four, since empty slots and a failed rewind stopped the old chain. `CFS_REWIND_ACTIVE_SPOOL` uses the same fallback.

## Deploy 2026-12-10 (capture mode)

- Backup before the deploy: `/usr/data/printer_data/config/backup-pre-cfs-20261210_0220/` (all
  CFS `.cfg` files, `printer.cfg`, the driver, `cfs_positions.py`).
- Driver bf6cb3a and `config/*.cfg` from this repo.
- **Capture mode is on:** the printer's `creality_cfs.cfg` has `serial: /tmp/cfs_virt`, and
  `tools/cfs_serial_proxy.py` runs from `/usr/data/cfs-capture/`. Klipper does not connect to the box if
  the proxy is not running. To leave capture mode:

  ```sh
  ps | grep cfs_serial_proxy      # then kill <pid>; BusyBox has no pkill
  sed -i 's#^serial: /tmp/cfs_virt#serial: /dev/serial/by-id/usb-1a86_USB_Serial-if00-port0#' \
      /usr/data/printer_data/config/creality_cfs.cfg
  /etc/init.d/S55klipper_service restart
  ```
- Revert to the 2026-12-08 setup: copy the files back from the backup directory and restart Klipper.

## State at the end of 2026-12-10 (03:40)

- Capture mode is **off**: `serial:` is the by-id path again, the proxy is stopped, and
  `/usr/data/cfs-capture/` holds only `cfs_serial_proxy.py`. The captures are in `dumps/`.
- **Reverted to the stock module (2026-12-15 01:56, user request, through Moonraker's file API).**
  `printer.cfg` and `gcode_macro.cfg` copied back from `backup-pre-cfs-20261208_234938`, so
  `[include box.cfg]` is back, with the stock `#*# [auto_addr]` block. The only other differences
  were our `[cfs_positions]` values; the bed mesh and the other saved settings were the same. The
  replaced files are in `backup-cfs-before-stock-revert-20261215_015616/`. Klipper ready, `box`
  loaded (state `connect`, firmware 1.1.0). `creality_cfs.py` is still in the extras folder but is
  not loaded. The Creality services stopped on 2026-12-13 are still off. To go back to this
  driver: restore the two files from `backup-cfs-before-stock-revert-20261215_015616/`.
- Deployed (2026-12-15 01:47, through Moonraker's file API, no SSH): `cfs_macros.cfg` from
  `439f74c` (each cut checks the switch; the cutter check does not cut loaded filament). The copy
  it replaced was `7ad1ddc`, saved as `backup-pre-cut-selfcheck-20261215_014723/cfs_macros.cfg` in the
  config folder. Checked: with filament at `filament_sensor_2`, `CFS_CHECK_CUTTER` refused and
  nothing moved.
- Deployed (2026-12-13 05:04): the driver, `cfs_macros.cfg`, `print_control.cfg` and
  `cfs_tools.cfg` from `a27a031` (the tool change blocks the print). Backup
  `backup-pre-blocking-change-20261213_050338`. Checked on the printer: with the nozzle at 43 °C
  `CFS_CHANGE_SPOOL SPOOL=2` refused in `_CFS_CHANGE_SETUP` and nothing moved.
- Deployed (2026-12-13 04:10): the driver from `63f05b4` and `cfs_macros.cfg` from `bf01e36`
  (`CFS_RFID_SCAN`, `scan_on_start` off). The other configs are from `1d41d95`. Backups:
  `backup-pre-deploy-20261213_033726` (before the tags work) and `backup-pre-scan-*` (before this
  one), each with `MD5SUMS`.
- Deployed (2026-12-12 20:05): the driver and `creality_cfs.cfg` from commit `ff914b5`, and
  `cfs_macros.cfg` from `9dd086c`. That covers `debug_dump` on, automatic re-address,
  `box_state`, `address_timeout: 2.0`, and the cutter second stroke with the rewind gate. `serial:`
  is the by-id path. Klipper is ready, the box is connected with `box_state` 0, and the connections
  bank reads spool 4.
- Deployed (2026-12-12 22:40): the driver and `creality_cfs.cfg` from `ab0c059` (temporary
  `sht3x cfs_box` humidity alias for Mainsail, `docs/mainsail-humidity.md`). Checked: Klipper
  ready, Moonraker lists `sht3x cfs_box` = 27 C / 28 %, same as `temperature_sensor cfs_box` and
  `printer.creality_cfs`. Not yet looked at in the Mainsail UI.
- Deployed (2026-12-12 22:13): the driver and all `config/*.cfg` from commit `25ac8b3`, so the
  `CFS_` renames, `cfs_tools.cfg`, the full-CAP retry fix and the box temperature/humidity. The
  printer's `creality_cfs.cfg` matched the repo except for the new options, so the repo file was
  copied. Checked: Klipper ready, `CFS_BOX_INFO` 26 C / 28 % (box screen: 26 C / 28 %),
  `temperature_sensor cfs_box` in `heaters.available_sensors`, the reading refreshed by the
  heartbeat about every 12 s, 0 heartbeat misses. Backup: `/usr/data/cfs-capture/backup-d98b3af/`.
  Spool 2 is part-loaded after the failed load at 21:25 (`path_spool` 2, sensor off), and the box
  still reports `0x0C` in the `0x0A` status.
- Deployed (2026-12-12 20:55): the driver and `cfs_macros.cfg` from commit `d98b3af` (EXTRUDE_ERR8
  recovery, the path-spool fallback of `CFS_REWIND_ACTIVE_SPOOL` and `CFS_UNLOAD_ALL`). The printer's
  `creality_cfs.cfg` was not replaced (by-id `serial:`); `feed_late_sensor_time` and
  `feed_retries` use the driver defaults (8.0, 1). Checked: Klipper ready, `box_state` 0, and
  `CFS_REWIND_ACTIVE_SPOOL` with an empty path sent only `08 01` (reply `00`) and refused. Spool 4 was
  rewound at 20:21 (stock frames, all status 00), so nothing is loaded. Backup of the replaced
  files: `/usr/data/cfs-capture/backup-ff914b5/`.
- Backup of the files replaced on 2026-12-10: `/usr/data/cfs-capture/backup-340a194/`
  (`creality_cfs.py`, `creality_cfs.cfg`, `cfs_macros.cfg` as deployed from `4205083`).
- Spool 4 (PETG) was rewound on 2026-12-12; the connections bank reads `00`.
- `[cfs_positions]`: PRECUT 38/230, CUT 38/306, PRECHUTE 185/292.5, CHUTE 185/305.5.

