# START_PRINT review: stock Creality macro vs the CFS draft

Sources: `config/gcode_macro.cfg:382-423` (printer), `klippy.log` and
`dumps/capture-2026-12-08-cube-orca-t-sequence/klippy_window.log` (timings), and the Orca
start block in `Cube_PETG_10m11s.gcode` (header line 2682).

## 1. What the stock macro does

```
BOX_START_PRINT                       ; box.so, not visible in the dump
G90
WAIT_TEMP_END                         ; cancels wait_temp, M106 P0 S0
[temps from printer.custom_macro.*]
if prepare == 0:
    PRINT_PREPARE_CLEAR
    CX_ROUGH_G28 EXTRUDER_TEMP BED_TEMP
    CX_NOZZLE_CLEAR
    ACCURATE_G28
    CX_PRINT_LEVELING_CALIBRATION
else:
    PRINT_PREPARE_CLEAR
M140 / M104 (print temps)
BOX_START_PRINT_EXTRUDE_MATERIAL START_PRINT=8
if printer.box.enable: M109, need_retraction = 12
CX_PRINT_DRAW_ONE_LINE EXTRUDER_TEMP=params.EXTRUDER_TEMP BED_TEMP=params.BED_TEMP NEED_G28=0 NEED_RETRACTION=...
```

Timings from the Cube capture (one print, 2026-12-08):

| Step | Start | End |
|---|---|---|
| `CX_ROUGH_G28` (homing and heat) | 21:29:59 | 21:30:42 (43 s) |
| `CX_NOZZLE_CLEAR` (wipe at 150 °C) | 21:30:42 | 21:32:15 (93 s) |
| `CX_PRINT_LEVELING_CALIBRATION` | 21:32:50 | 21:33:22 (32 s) |
| `print prepared` | 21:33:23 | |
| first `cmd_T` (`T1A`/`T1D` path) | 21:33:27 | not logged |
| `CX_PRINT_DRAW_ONE_LINE` | 21:35:36 | |

So the stock start takes about 5.5 minutes before the purge line, and most of that is Creality
code.

## 2. Problems with the stock macro

1. **Not portable.** `CX_*` macros and `printer.custom_macro.*` come from a Creality Python
   extra (log: `custom_macro:cmd_CX_NOZZLE_CLEAR`). That module is not in the dump, so its
   behaviour is unknown. Mainline Klipper cannot run the macro as written.
2. **Hidden state.** `prepare` and `PRINT_PREPARED`/`PRINT_PREPARE_CLEAR` let the Creality UI
   skip homing and leveling. The flag lives in a macro variable, so a failed prepare can
   leak into the next print.
3. **Bug: unchecked params at the purge line.** `CX_PRINT_DRAW_ONE_LINE` takes
   `params.EXTRUDER_TEMP` and `params.BED_TEMP` directly, not the defaulted values
   computed above. A START_PRINT call without those params passes undefined values.
4. **Wrapper-specific retraction.** `need_retraction = 12` only applies when `printer.box.enable`
   is set. This is box-specific and has no CFS equivalent yet.
5. **`BOX_START_PRINT_EXTRUDE_MATERIAL START_PRINT=8`.** This loads the first material from the
   box before the first tool change. The meaning of `8` is not known (length, flag, or slot).
   Open point.
6. **Side effects not in the Klipper docs.** `WAIT_TEMP_END` sets `M106 P0 S0` and cancels the
   `wait_temp` delayed gcode. Whether the Orca model fan depends on that is not checked.
7. **Orca start block.** Orca also emits `SET_SKEW ...` and `SKEW_PROFILE LOAD=calilantern_skew_profile`
   after START_PRINT, and `M83` (relative E). The skew lines need Creality skew extras, which
   mainline does not have. They must be removed or guarded in the Orca template.

## 3. What the draft does (`config/start_print.cfg`)

Follows the Klipper docs example you asked for:

- `BED_TEMP` (default 60) and `EXTRUDER_TEMP` (default 200), with the same defaults as the docs.
- Preheat nozzle to 150 and bed to `BED_TEMP` before homing, to limit oozing.
- `G28`, then `BED_MESH_CALIBRATE` only when `printer.bed_mesh.profile_name` is empty.
- `M190` / `M109` before the prime line.
- The docs prime line, gated by `variable_prime` (default 1). It can be turned off because the
  first CFS tool change purges anyway.

Not carried over (deliberate):

- `PRINT_PREPARED` / `prepare` flag.
- `CX_NOZZLE_CLEAR` wipe. The wipe positions exist in `box.cfg` (`clean_left_pos_x` 187,
  `clean_left_pos_y` 305.5, `clean_velocity` 6000, and the right-side values). A mainline wipe
  macro can use those. Not written yet.
- `CX_PRINT_LEVELING_CALIBRATION`. The draft uses the stock mesh only.
- `BOX_START_PRINT` and the box material load. The first `T` does the CFS load.

## 4. Matching change in `config/cfs_macros.cfg`

`CFS_CHANGE_SPOOL` has a first-load branch. When `CFS_STATE.active_spool` is 0 (power-on, or
first tool since the printer started), it skips the cut and the rewind, sets the slot, feeds,
and purges. Otherwise it cuts, rewinds, sets the slot, feeds, and purges as before.

Open points:

- A nozzle left loaded from the previous print is not detected by the first-load branch.
  If the previous print left filament in the hotend, the first feed adds to it.
- `START_PRINT=8` in the stock macro is not understood. Its CFS equivalent is the first feed
  length (`CFS_FEED_ACTIVE_SPOOL` default), which is still a placeholder.
- The retraction after the first feed is not defined for CFS.
- The Orca template changes (drop `SET_SKEW`/`SKEW_PROFILE`, keep `START_PRINT` params and the
  initial `T`) are not made. They belong in the Orca profile, not in this repo.
