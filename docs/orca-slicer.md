# OrcaSlicer settings for the K1 Max with the CFS

Prints start from Moonraker / Mainsail only (see `docs/printer-override.md`). This page lists the
G-code OrcaSlicer writes for motion, pressure advance, chamber and fans, and which printer macros
take it.

Sources:
- [code] OrcaSlicer `src/libslic3r/GCodeWriter.cpp` and `GCode.cpp` at commit `99fada6aab`
  (2026-11-04): `set_acceleration`, `set_jerk_xy`, `set_pressure_advance`,
  `set_chamber_temperature`, `set_exhaust_fan`, `set_fan`.
- [log] The profile in use, from the header of
  `dumps/capture-2026-12-08-cube-orca-t-sequence/Cube_PETG_10m11s.gcode` (OrcaSlicer 2.4.2,
  `Creality K1 Max_CFS-C 0.4 nozzle - Copy`): `gcode_flavor = klipper`,
  `accel_to_decel_enable = 1`, `support_chamber_temp_control = 0`, `support_air_filtration = 1`
  with `activate_air_filtration = 0`, `auxiliary_fan = 1`, `machine_end_gcode = SET_SKEW CLEAR=1\nEND_PRINT`.
  The file holds 229 `SET_VELOCITY_LIMIT ACCEL= ACCEL_TO_DECEL=`, one
  `SET_VELOCITY_LIMIT SQUARE_CORNER_VELOCITY=`, `M106 S`, `M106 P2`, and no `M141`, `M191`,
  `M204`, `M205`, `M900` or `M106 P3`.

## Recommended: G-code flavor "Klipper"

Printer settings → G-code flavor = Klipper (`gcode_flavor = klipper`). The profile above already
uses it. Orca then writes Klipper commands itself, so no Marlin macro is involved:

| Setting | Klipper flavor writes [code] | Marlin flavor writes [code] | On the printer |
|---|---|---|---|
| Acceleration | `SET_VELOCITY_LIMIT ACCEL=<a>`, plus `ACCEL_TO_DECEL=` and `MINIMUM_CRUISE_RATIO=` with `accel_to_decel_enable` | `M204 S<a>`, or `M204 P/T` (Marlin 2) | Klipper. This fork's `SET_VELOCITY_LIMIT` reads `ACCEL_TO_DECEL`; `MINIMUM_CRUISE_RATIO` is a newer Klipper option it does not read, and Klipper ignores unknown parameters [inf]. The 2.4.2 file has `ACCEL_TO_DECEL` only |
| Jerk | `SET_VELOCITY_LIMIT SQUARE_CORNER_VELOCITY=<jerk>` (the jerk value itself, clamped to machine max jerk X/Y) | `M205 X<j> Y<j>`; `M205 J<jd>` with junction deviation | Klipper; `M205` needs `marlin_compat.cfg` |
| Pressure advance | `SET_PRESSURE_ADVANCE ADVANCE=<k> EXTRUDER=extruder` | `M900 K<k> [T<tool>]` | Klipper; `M900` needs `marlin_compat.cfg` |

- Jerk: Klipper has no jerk. `square_corner_velocity` (5.0 in `printer.cfg`) plays its part, and
  this fork clamps it to `square_corner_max_velocity` (200). Orca's default jerk 20 becomes
  `SQUARE_CORNER_VELOCITY=20`. Set the jerk values in the process and the machine limits with that
  in mind.
- Pressure advance: Marlin's linear advance K and Klipper's pressure advance have the same unit
  (mm of filament per mm/s), but the values are not interchangeable. Calibrate with Orca's
  pressure advance test while the Klipper flavor is selected. The profile above has
  `enable_pressure_advance = 0`, so the `pressure_advance` value from `printer.cfg` (0.04) is used.

## Marlin flavor: include `marlin_compat.cfg`

For a profile that has to stay on a Marlin flavor, uncomment `[include marlin_compat.cfg]` in
`config/k1max/printer.cfg`:
- `M205 X/Y` sets `SQUARE_CORNER_VELOCITY` to the smaller value. `M205 J` converts junction
  deviation with the current acceleration, `scv = sqrt(J * accel / (sqrt(2) - 1))` (the formula from
  Klipper's Kinematics document). `S`, `T`, `B`, `Z` and `E` are ignored.
- `M900 K` sets `SET_PRESSURE_ADVANCE ADVANCE=K`. `T` other than 0 is ignored (one extruder);
  `L` and `M` are ignored.
- `M204` is Klipper's own (`S`, or the smaller of `P` and `T`) and needs no macro.

Without the include, Klipper answers `Unknown command` for `M205` and `M900` and the print goes on
without them.

## Chamber temperature (exhaust fan): M141 / M191, any flavor

The K1 Max has no chamber heater. Its exhaust (back) fan is `[temperature_fan chamber_fan]` on PC0,
a watermark controller on the chamber thermistor: the fan runs while the chamber is above the
target. `output_pin fan1` is the same pin (`[duplicate_pin_override] pins: PC0, PC5`).

Orca writes the chamber commands in every flavor [code]:
- At the start, when the filament has `activate_chamber_temp_control` and the printer has
  `support_chamber_temp_control`: `M191 S<chamber_temperature>` (set and wait). It is written
  **before** the machine start G-code, so before `START_PRINT` heats the bed. Orca leaves it out
  when the start G-code already contains `M141` or `M191`.
- At the end, after the end G-code: `M141 S0`.
- With `auxiliary_fan`, the `M191` is wrapped in `M106 P2 S255` / `M106 P2 S0` (the side fan).

The clean `config/k1max/gcode_macro.cfg` maps them to the exhaust:
- `M141 S<t>`: `SET_TEMPERATURE_FAN_TARGET TEMPERATURE_FAN=chamber_fan TARGET=<t>`, clamped to the
  fan's `min_temp`..`max_temp` (0..70). A value outside that range would make
  `SET_TEMPERATURE_FAN_TARGET` fail and stop the print.
- `M141 S0` or no `S`: back to the configured `target_temp` (35). A target of 0 would run the exhaust
  all the time.
- `M191 S<t>`: `M141 S<t>`. It waits only with `variable_wait: 1` (default 0), with
  `TEMPERATURE_WAIT SENSOR="temperature_fan chamber_fan" MINIMUM=<t - tolerance>`. Waiting at the
  position Orca puts `M191` would wait on a cold bed. For a heat-soak, put
  `M191 S[chamber_temperature]` in the start G-code after `START_PRINT` (Orca then writes no `M191`
  of its own) and set `wait` to 1.

To use it: Printer settings → enable `support_chamber_temp_control`. Then, per filament, enable
`activate_chamber_temp_control` and set `chamber_temperature` to the highest chamber temperature
wanted for that material (the exhaust starts above it). The current profile has both off, so the
exhaust runs on its config target.

## Fans

| Orca | G-code [code] | K1 Max |
|---|---|---|
| Part cooling fan | `M106 S<0..255>`, off `M106 S0` | `fan0` (nozzle) through the factory mapping above `fan0_min` |
| Auxiliary fan (`auxiliary_fan = 1`) | `M106 P2 S<0..255>` | `fan2` (side) |
| Exhaust fan (`support_air_filtration` + filament `activate_air_filtration`) | `M106 P3 S<0..255>` | No such fan. `M106 P3` is ignored with a message. The factory `M106` sent it to the part fan |

Leave `activate_air_filtration` off (as in the current profile). The exhaust follows `M141`.
`END_PRINT` (`_CFS_FANS_OFF`) turns off `fan0` and `fan2` and leaves `fan1` to the exhaust
controller.

## Change filament G-code

`T0`..`T3` call `CFS_CHANGE_SPOOL`. It returns only when the change is done (cut, rewind, load,
chute purge), so the print waits for it, and at the end it puts the head back where `T` was
called. The cutter (PRECUT X38 Y230, CUT Y306) and the chute (X185 Y292.5 to Y305.5) are at the
back, so the head must be clear of the print before `T`:

```
M104 S{max(old_filament_temp, new_filament_temp)} ; purge at the hotter of the two (PLA <-> PETG)
G1 Z{max_layer_z + 3.0} F1200                     ; clear the print before the CFS moves
T[next_extruder]
M109 S[new_filament_temp]
{if z_after_toolchange > 0}G1 Z{z_after_toolchange} F600{endif}
```

- [log] Orca also runs this template for the first tool, before the first layer, with
  `z_after_toolchange` = 0. A plain `G1 Z{z_after_toolchange}` then lowers to Z0, and Orca's next
  travel to the first layer runs at Z0 across the bed (2026-12-13 and 2026-12-15 files, the line
  after the second `T`). The `{if}` leaves the head at the lift height then; Orca lowers it at
  the first layer.

- [inf] With `T[next_extruder]` in the template Orca does not add its own `T` (PrusaSlicer
  behaviour, which Orca inherits). Check the sliced file: one `T` line per change.
- [inf] `old_filament_temp`, `new_filament_temp`, `max_layer_z` and `z_after_toolchange` are Orca
  placeholders for this template (the Bambu profiles use them); not checked in the Orca code yet.
- Do not lower Z to the layer before `T` (the 2026-12-13 profile did: `G1 Z{z_after_toolchange}`
  after a move to X0 Y245). The change starts from wherever `T` is called.
- The change checks the purge minimum itself (`CFS_CHANGE_PARAMS.purge_min_temp`). If the nozzle is
  colder, it pauses the print.
- Turn the prime tower off. The CFS purges `load_length` + `purge_length` (120 + 20 mm) into the
  chute on every change.
- If a change fails in a print, the print pauses with a `!!` message. Fix the cause, run
  `CFS_CHANGE_SPOOL SPOOL=n` for the spool it was changing to (or `CFS_CHANGE_ABORT` to go on with
  what is loaded), then `RESUME`. `RESUME` refuses before that.

## Start and end G-code

- Machine start G-code: `START_PRINT EXTRUDER_TEMP=[nozzle_temperature_initial_layer] BED_TEMP=[bed_temperature_initial_layer_single]`,
  then `T[initial_no_support_extruder]`, as in the current profile.
- No `CFS_CHECK_CUTTER` in the start G-code. Every cut checks the cutter switch itself. The check
  stroke is a real cut: after a `T` it cut the loaded filament (2026-12-15). With filament at the
  extruder sensor it now skips in a print.
- Prime: `START_PRINT` draws the purge line by default (`variable_prime: "line"`). `PRIME=chute`
  (or `variable_prime: "chute"`) purges `prime_chute_length` (30 mm) into the CFS chute with the
  chute bumps instead, so nothing is drawn on the bed. It needs PRECHUTE and CHUTE taught and
  `EXTRUDER_TEMP` at the purge minimum, both checked before anything moves, and it is skipped when
  the extruder sensor sees no filament (the first `T` loads and purges). `PRIME=none` does nothing.
  Append `PRIME=chute` to the `START_PRINT` line to choose it per printer profile.
- Machine end G-code: `END_PRINT`. It retracts `END_PRINT.retract` (1 mm) while the nozzle is
  still hot, then lifts, parks and turns the heaters and fans off. The current profile also has `SET_SKEW CLEAR=1` (see
  `docs/start-print-review.md`).
- Quiet prints: `QUIET_MODE ENABLE=1` before the print, or `variable_enabled: 1` in
  `config/k1max/quiet_mode.cfg`. The X/Y drivers go to stealthChop, and velocity, acceleration,
  accel_to_decel and square corner velocity run at 0.65 of what is requested, including every
  `SET_VELOCITY_LIMIT` and `M204` Orca writes. Feed rates below the scaled max velocity (520 mm/s)
  are not slowed: lower the print speeds in the process, or set a speed factor with `M220`.
  `START_PRINT` applies the drivers again after homing, because homing puts them back in spreadCycle.
  The CFS cut, purge and tool change still run at the full requested limits.
