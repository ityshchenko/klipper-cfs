---
name: klipper-compat
description: Use when writing or changing anything gcode-facing in this repo — Klipper macros (config/*.cfg), gcode_macro/delayed_gcode/gcode_button sections, config options, driver commands registered in extras/*.py, fixtures and their tests. Checks the design against Klipper (primary), Kalico, Happy Hare and Spoolman docs, lists the Klipper-vs-Marlin G-code differences and Jinja traps, and gives the safety rules for tests on the printer, including verifying heaters are off afterwards.
---

# Klipper compatibility for CFS macros and fixtures

One project goal is to work with all of these. **Klipper is the primary target.** When the
others disagree with Klipper, follow Klipper and note the difference in a comment.

| Target | Docs to read before adding a name, option or behaviour |
|---|---|
| Klipper (primary) | <https://www.klipper3d.org>: `G-Codes.md` (built-in commands), `Config_Reference.md` (sections, options), `Command_Templates.md` (macros, Jinja, `printer` object), `Status_Reference.md` (what `printer.<obj>` exposes) |
| Kalico (Klipper fork) | <https://github.com/KalicoCrew/kalico> and its docs: extra options and commands; check that nothing we use was renamed or removed |
| Happy Hare (MMU) | <https://github.com/moggieuk/Happy-Hare> wiki: `MMU_*` commands, `_MMU_*` callback macros, `mmu_macro_vars.cfg`, gate/tool mapping, `T0..Tn` |
| Spoolman | <https://github.com/Donkie/Spoolman/wiki>, plus Moonraker's `[spoolman]` section and its `SET_ACTIVE_SPOOL ID=` / `CLEAR_ACTIVE_SPOOL` macros |

## Before you add or rename anything

1. Search the Klipper docs for the command or option name. Do not shadow a built-in
   (`SET_PIN`, `SAVE_VARIABLE`, `PAUSE`, ...). Use the `CFS_` prefix for our commands, and a `_CFS_`
   prefix for internal macros.
2. Check the name against Happy Hare and Spoolman (traps below).
3. Read printer state only through objects listed in `Status_Reference.md` (`printer.toolhead`,
   `printer.extruder`, `printer["filament_switch_sensor <name>"]`, `printer.creality_cfs`, ...).
4. Add tests: `tests/macro_runner.py` renders the real macros the way Klipper does. Label each test
   `[dump]` (frames from `dumps/`) or `[logic]` (no capture yet). Run
   `python tools/check_klipper_cfg.py`.

## Known compatibility traps

- **`SET_ACTIVE_SPOOL`:** Moonraker/Spoolman's macro, `SET_ACTIVE_SPOOL ID=<spoolman id>` with
  `CLEAR_ACTIVE_SPOOL` (both call the remote method `spoolman_set_active_spool`). Ours was renamed
  to `CFS_SET_ACTIVE_SPOOL SPOOL=1..4` (a CFS slot) on 2026-12-12. Never define the unprefixed names.
- **Every command and macro we add starts with `CFS_`** (internal ones with `_CFS_`). The exceptions
  are the slicer hooks `START_PRINT`, `END_PRINT` (`config/start_print.cfg`) and `T0`..`T3`
  (`config/cfs_tools.cfg`). Both files are optional includes in `cfs_active.cfg`.
- **Happy Hare owns `T0..Tn`, `MMU_*` and `_MMU_*`** (its `Tx` macros call `MMU_CHANGE_TOOL`), and
  its optional `client_macros.cfg` defines `PAUSE` / `RESUME` / `CANCEL_PRINT`. With Happy Hare,
  leave out the `cfs_tools.cfg` include. Keep the tool-change body in `CFS_CHANGE_SPOOL`, so `T*`
  stays a thin wrapper.
- **Filament sensor objects:** the driver registers `filament_switch_sensor cfs_spool1..4` and
  answers `SET_FILAMENT_SENSOR` / `QUERY_FILAMENT_SENSOR SENSOR=cfs_spoolN`, so Mainsail and Fluidd
  toggles work. Do not register sensor objects without those commands.
- **Kalico:** same Jinja and `printer` object as Klipper. Check any option a macro reads in the
  Kalico docs too.

## Klipper is not Marlin or RepRap

| Marlin / RepRap habit | Klipper |
|---|---|
| `M600` filament change, `M701` / `M702` load/unload | Not built in. Write a macro (`PAUSE` / `RESUME` based) |
| `G10` / `G11` retract | Only with `[firmware_retraction]` |
| `G4 S<sec>` | `G4 P<ms>` (milliseconds) |
| `G28 XY` | `G28 X Y`. **`G28 XY` (no space) homes all axes, including Z** on this printer. Use `CFS_HOME_XY` |
| `M104 T1 S200` per tool | One `extruder`. `M104 S` / `M109 S`, or `SET_HEATER_TEMPERATURE HEATER=extruder TARGET=` |
| Waiting is implicit | `M400` waits for moves. `M109` / `M190` / `TEMPERATURE_WAIT` wait for heaters |
| `M118` for logs | `M118` / `RESPOND` work in the console, but `M118` from a print file is not logged |
| Positional args | Extended commands use `NAME=VALUE` (`SET_GCODE_VARIABLE MACRO=x VARIABLE=y VALUE=z`) |
| Hex numbers in config | `getint()` rejects `0x10`: write decimals in `.cfg` |

## Jinja in Klipper macros

- The delimiters are `{% %}` and `{ }`. **`#` comments are stripped before Jinja sees the template**,
  so never write `{# #}`, and never put `#` in a string.
- **The whole template renders before any line runs.** An `action_raise_error` anywhere stops the
  lines before it too. When earlier lines must run, end with `_CFS_FAIL MSG="..."` as the last line.
- `printer.*` values are the state at render time. To read the result of a command, run it, then
  read the result in a later macro call: a macro called from another one renders when it runs
  (see `_CFS_CHANGE_STEP`, run in order by `CFS_CHANGE_SPOOL`). A `delayed_gcode` stage does not
  block a print file: the print loop goes on with the next line.
- `SET_GCODE_VARIABLE` parses `VALUE` with `ast.literal_eval`: strings need `'"text"'`.
- The printer runs **Jinja2 2.11.3** (`tools/target/k1max-klippy-env.txt`). Do not use 3.x-only
  features. CI renders the macros with 2.11.3.

## Safety for tests on the printer

- The user must be at the printer for any motion, feed, rewind or heater command. Read-only checks
  first (`CFS_STATUS`, `CFS_ONLINE_CHECK`, `CFS_FILAMENT_STATUS`).
- One step at a time. **Stop the command chain on the first error**. On 2026-12-10 a chain kept
  going after a feed error and ran a purge.
- Never move an unhomed axis. No Z moves unless `"z" in printer.toolhead.homed_axes`.
- Slot 1 on the test box works again since 2026-12-13 (bench only). Its first use on the printer is
  a test step with the user present.
- `M112` is the emergency stop.
- **Never change motor currents** (`SET_TMC_CURRENT`) in a macro. Only the sensorless homing in the
  printer's `sensorless.cfg` may, and only while homing. Quiet mode is stealthChop only
  (`config/k1max/quiet_mode.cfg`) plus scaled limits; CFS motion that pushes the cutter or chute
  must run inside `_CFS_FULL_LIMITS` so it keeps full accel and speed. The extruder and Z never go into
  stealthChop, and the scaled limits stay at or above the Z limits. `tests/test_k1max_clean.py` and `tests/test_quiet_cfs.py` check this.
- **After any test that heated the hotend or the bed:**
  1. Send `TURN_OFF_HEATERS` (or `M104 S0` and `M140 S0`).
  2. Query `/printer/objects/query?extruder=target,temperature&heater_bed=target,temperature`
     through Moonraker. Confirm `extruder.target == 0` and `heater_bed.target == 0`.
  3. Report the measured temperatures, and say whether the hotend is still hot.
  4. If a target is not 0, send the off command again and query again. Do not end the session
     with a heater on.
