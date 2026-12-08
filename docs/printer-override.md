# Printer override (test setup, 2026-12-08)

What is running on the K1 Max now, and how to get back to the factory setup.

## What was changed on the printer

| Path | Change |
|---|---|
| `/usr/share/klipper/klippy/extras/creality_cfs.py` | Added (copy of `extras/creality_cfs.py`) |
| `/usr/data/printer_data/config/printer.cfg` | `[include box.cfg]` replaced by `[include cfs_active.cfg]`. The stale `#*# [auto_addr]` block in the SAVE_CONFIG section was removed (it made Klipper load `auto_addr`, which needs `serial_485`) |
| `/usr/data/printer_data/config/gcode_macro.cfg` | Stock `START_PRINT` and `END_PRINT` blocks removed (they are defined in `start_print.cfg` and `cfs_macros.cfg`) |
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

- `CANCEL_PRINT` still calls `END_PRINT_NO_M84`, which calls `BOX_END`. Cancelling a print will
  error until the stock macro is replaced.
- `PAUSE`, `RESUME` and `PRINT_PREPARED` still call box macros or set the removed `START_PRINT`
  variable. They fail if used.
- `CFS_CUT_FILAMENT` raises an error until the cut stroke is verified (see `docs/cut-sequence.md`).
  Any tool change after the first one stops there, by design.
- `FEED_ACTIVE_SPOOL` defaults to 1300 mm. The first load (`T0` right after `START_PRINT`)
  feeds that whole length with the nozzle hot. Nothing stops the feed when the filament reaches
  the extruder, so this default must not be used until a load stop condition is captured.
- Rewind has no end condition. `REWIND_ACTIVE_SPOOL` sends OP 0 and OP 1 and does not check the
  slot sensors.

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
- `HOME_XY` macro added: `G28 X Y`. Use it instead of `G28 XY`. The `G28 XY` typo itself cannot be fixed by macros: the
  Creality `prtouch_v2` handler reads the joined token as "no axes" and homes Z.
- On the printer, `sensorless.cfg` `_IF_MOVE_XY` no longer calls `_IF_HOME_Z`, so XY homing does not lift Z.
  Backup: `/usr/data/printer_data/config/backup-pre-macro-fix-20261209_002819/sensorless.cfg`.
  Tradeoff: the 3 mm pre-home Z lift is gone. Keep the nozzle clear of the bed when homing XY.
