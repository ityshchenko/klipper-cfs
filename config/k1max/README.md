# Clean factory files (K1 Max)

Alternative versions of the printer's `printer.cfg` and `gcode_macro.cfg` with every call into the
closed Creality box modules removed, for review. They are not copied by the usual `config/*.cfg`
deploy. The differences and the deploy steps are in `docs/printer-override.md`,
"Clean printer.cfg and gcode_macro.cfg".

- `printer.cfg`: no `BOX_CHECK_MATERIAL_REFILL` in `filament_sensor_2`; adds `[firmware_retraction]`.
- `gcode_macro.cfg`: no factory `PAUSE` / `RESUME` / `CANCEL_PRINT` (see `../print_control.cfg`), no
  `END_PRINT_NO_M84`, `END_PRINT_POINT` or `WAIT_PAUSE`.

`tests/test_k1max_clean.py` checks both; `tools/check_klipper_cfg.py` checks `gcode_macro.cfg`.
