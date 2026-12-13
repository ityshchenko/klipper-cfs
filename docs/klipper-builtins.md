# Klipper commands on the K1 Max without the Creality box blob (2026-12-12)

Checked on the printer (`/printer/gcode/help`, the configs in `/usr/data/printer_data/config/`,
and the Python sources and `.so` files in `/usr/share/klipper/klippy/`), with `box.cfg` replaced by
`cfs_active.cfg`. Closed `.so` modules there: `box_wrapper`, `filament_rack_wrapper`,
`serial_485_wrapper`, `prtouch_v1/v2/v3_wrapper` (only `prtouch_v2` is configured).

| Command | Provided by | Status without the box blob | Our change |
|---|---|---|---|
| `START_PRINT` | `config/start_print.cfg` | OK. Klipper commands only (`G28` = factory `[homing_override]` in `sensorless.cfg`, Klipper commands only; Z homing through PR-touch) | Defines `variable_prepare`, which the factory `PRINT_PREPARED` sets |
| `END_PRINT` | `config/start_print.cfg` | Was OK but called the factory `END_PRINT_POINT` and `M107 P1/P2` | Now `_CFS_PRINT_END`: park, heaters off, `SET_PIN fan0..2`, factors and accel reset, `M84` |
| `PAUSE` | factory macro in `gcode_macro.cfg` over Klipper `pause_resume` | **Broken**: errors on `DO_AFTER_PAUSE` after the pause | `config/print_control.cfg`: `PAUSE_BASE`, retract 1 mm, lift 10 mm (clamped), park X max−10 / Y middle |
| `RESUME` | factory macro | **Broken**: first line `BOX_ERROR_CLEAR`, and it reads `printer.box` / `[box]` | `print_control.cfg`: reheat to the paused target, Y out of the cutter/chute area, unretract, `RESUME_BASE [VELOCITY=]` |
| `CANCEL_PRINT` | factory macro | **Broken**: `END_PRINT_NO_M84` stops at `BOX_END` before `CANCEL_PRINT_BASE` | `print_control.cfg`: `CFS_CHANGE_ABORT` if a change runs, runout back on, `_CFS_PRINT_END`, `CANCEL_PRINT_BASE` |
| `CLEAR_PAUSE` | Klipper `pause_resume.py` | OK | — |
| `BED_MESH_CALIBRATE` | Klipper `bed_mesh` with the PR-touch probe (`prtouch_v2` blob) | OK (PR-touch stays for now) | — |
| `QUERY_PROBE`, `PROBE` | PR-touch (`prtouch_v2` blob) | OK (PR-touch stays for now) | — |
| `QUERY_FILAMENT_SENSOR` | Klipper `filament_switch_sensor` (`filament_sensor`, `filament_sensor_2`) and the driver (`cfs_spool1..4`) | OK. **But** `filament_sensor_2`'s factory `runout_gcode` (in `printer.cfg`) ends with `BOX_CHECK_MATERIAL_REFILL` (gone) | Printer edit, see `docs/printer-override.md`. The CFS change turns runout off while it cuts and rewinds (`_CFS_RUNOUT_SENSORS`), otherwise a change in a print would pause it |
| `SET_RETRACTION` / `GET_RETRACTION`, `G10` / `G11` | Klipper `firmware_retraction` | **Missing**: no `[firmware_retraction]` | `config/k1max/printer.cfg` adds it (0.8 mm, 40 mm/s; verify). Only used with the slicer's firmware retraction on |
| `SET_KINEMATIC_POSITION` | Klipper `force_move` (`[force_move]` in `sensorless.cfg`) | OK, **old version**: only `X= Y= Z=`, and it always marks X, Y and Z homed | — |
| `SET_HOMED` / `CLEAR_HOMED` | — | **Not commands.** In newer Klipper they are parameters of `SET_KINEMATIC_POSITION`; this version has neither | None. Macros from newer configs that rely on them do not work here |
| `SET_GCODE_OFFSET` | Helper-Script `save-zoffset.cfg` over Klipper (`rename_existing: _SET_GCODE_OFFSET`, `save_variables`) | OK. Klipper commands only; it stores Z in `Helper-Script/variables.cfg` and reloads it at start | — |
| `SAVE_GCODE_STATE` / `RESTORE_GCODE_STATE` | Klipper `gcode_move` | OK | — |
| `QUERY_FILAMENT_WIDTH`, `RESET_FILAMENT_WIDTH_SENSOR`, `ENABLE/DISABLE_FILAMENT_WIDTH_SENSOR` | Klipper `hall_filament_width_sensor` / `tsl1401cl` | **Missing**: the K1 has no width sensor | None (needs the hardware) |
| `TURN_OFF_HEATERS`, `TEMPERATURE_WAIT` | Klipper `heaters.py` | OK | — |
| `SET_IDLE_TIMEOUT` | Klipper `idle_timeout` | OK (factory `timeout: 99999999`) | — |
| `SET_PRINT_STATS_INFO` | Klipper `print_stats.py` | OK | — |
| `SET_TEMPERATURE_FAN_TARGET` | Klipper `temperature_fan` (`chamber_fan`) | OK | `M141` / `M191` in the clean `gcode_macro.cfg` set it (exhaust target); `docs/orca-slicer.md` |

## Not changed

- The factory fan macros `M106` / `M107` (`P0..P2` on `output_pin fan0..fan2`, `PRINTER_PARAM`)
  are plain macros, not blob commands. The slicer's fan G-code needs them; our macros do not call
  them (`_CFS_FANS_OFF` uses `SET_PIN`).
- The other factory macros in `gcode_macro.cfg` (`G29`, `NOZZLE_CLEAR`, `Qmode`, `PRINT_CALIBRATION`,
  `FIRST_FLOOR_PAUSE`, ...) are not used by our macros.

## Still open

- **A CFS tool change in a print: fixed 2026-12-13, not yet run in a print.** Until then
  `CFS_CHANGE_SPOOL` ran its stages from a `delayed_gcode` and returned at once, and the print loop
  (`virtual_sdcard.py` on the printer [code]) went on with the next line. It is now a driver command
  that runs the stages to the end before it returns. The same print loop ends the print on any gcode
  error, so an error in a change pauses the print and is reported instead of raised; `RESUME`
  refuses until the change is done (`CFS_CHANGE_SPOOL SPOOL=n`) or dropped (`CFS_CHANGE_ABORT`).

## Clean factory files

`config/k1max/printer.cfg` and `config/k1max/gcode_macro.cfg` are the two factory files with the
box calls removed and `[firmware_retraction]` added, for review (not deployed). Prints start from
Moonraker / Mainsail only, never from the Creality screen (`master-server`), so the screen-only
macros are removed too. What changed and what was kept:
`docs/printer-override.md`, "Clean printer.cfg and gcode_macro.cfg".
