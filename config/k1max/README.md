# Clean factory files (K1 Max)

Prints start from Moonraker / Mainsail only; the Creality screen (`master-server`) does not
start prints, so the macros only it calls are removed.

Alternative versions of the printer's `printer.cfg` and `gcode_macro.cfg` with every call into the
closed Creality box modules removed, for review. They are not copied by the usual `config/*.cfg`
deploy. The differences and the deploy steps are in `docs/printer-override.md`,
"Clean printer.cfg and gcode_macro.cfg".

- `printer.cfg`: no `BOX_CHECK_MATERIAL_REFILL` in `filament_sensor_2`; adds `[firmware_retraction]`.
- `gcode_macro.cfg`: only `PRINTER_PARAM`, `M106`, `M107`, `M141` / `M191` (exhaust fan target) and
  `END_PRINT_POINT_WITHOUT_LIFTING`.
- `marlin_compat.cfg` (optional): `M205` (jerk → square corner velocity) and `M900` (linear advance →
  pressure advance) for a Marlin-flavor slicer profile. Not needed with Orca's Klipper flavor.
- `quiet_mode.cfg`: `QUIET_MODE ENABLE=1|0`, X/Y TMC2209 in stealthChop and the motion limits
  (velocity, accel, accel_to_decel, square corner velocity) at 0.65 of the requested ones, also for
  later `SET_VELOCITY_LIMIT` / `M204`. The CFS macros keep the requested limits for the cut, check,
  purge and change, and can home Y again after a cut (`CFS_CUT_PARAMS.quiet_rehome_y`). The extruder
  and Z are not affected: no stealthChop for them, and the scaled limits stay at or above the Z
  limits. No motor current change.
- Slicer settings: `docs/orca-slicer.md`. `PAUSE` / `RESUME` / `CANCEL_PRINT` are in `../print_control.cfg`.
- Keep `printer_params.cfg` included: `SET_VELOCITY_LIMIT` needs its `[custom_macro]`.

`tests/test_k1max_clean.py` checks both; `tools/check_klipper_cfg.py` checks `gcode_macro.cfg`.
