# Measuring wheel and filament usage

The CFS has one measuring wheel in the shared filament path. The driver reads it to count the
filament taken from each slot during a print (`CFS_USAGE`). Evidence:
`dumps/capture-2026-12-13-bench-measuring-wheel/` (bench, the box on its own) and
`dumps/capture-2026-12-08-cube-orca-t-sequence/` (stock host, a real print).

Labels: [log] seen in a capture, [user] measured by the user, [inf] inferred.

## What the box reports

- [log] `0E 01` replies with a big-endian float32: the wheel reading. The feed poll
  `10 <mask> 05 00` replies with the same reading (both 520.60 on the bench).
- [log] One reading for all slots: the same value for masks 01, 02, 04 and 08.
- [log] Forward (towards the toolhead) counts **down**, rewind counts **up**.
- [log] The reading starts at 0 after a box power-on, and is not reset per feed.
- [log] The stock host reads `0E` in pairs about 24 s apart while printing, and the value
  falls as the print runs (Cube capture 21:34:51 and 21:35:15: −2439.2, then −2588.5).
- [user] **Unit:** 1057 units moved a little over 101 cm of filament on the bench, so about
  **0.96 mm per unit**. This is one point, so `wheel_mm_per_unit` may need calibrating (below).

## Slot 1

Slot 1 of the test box was out of service until 2026-12-13: its endstop was stuck. It is cleared
now. On the bench slot 1 did a self-load, a feed and a rewind normally. It has not been used on the
printer yet.

## How the usage counter works

The options are in `config/creality_cfs.cfg`.

- **When the driver reads the wheel:**
  - every `wheel_interval` (30 s) from the heartbeat;
  - on each feed poll;
  - before a slot switch (`CFS_FEED`, `CFS_REWIND`, `CFS_SET_PRINT_MODE` for one slot);
  - after a rewind.

  Each change goes to the slot in use at the time. A rewind counts back, so the result is the net
  length taken from each spool.
- **The reads around a slot switch** happen only once the driver has a first reading (the
  heartbeat takes it within seconds of connecting). Until then the frames are exactly the stock
  ones, so the replay tests stay byte for byte.
- **After a box power loss** (the driver re-addresses the box) and after a reconnect, the next
  reading is a new baseline, not motion. Movement while the box was off is not counted.
- **Weight** in g = mm × π × (`filament_diameter` / 2)² × density / 1000. The density comes
  from `filament_density` (one value or four, g/cm³), or from `CFS_SET_DENSITY SPOOL= DENSITY=`
  at runtime. Typical values: PLA 1.24, PETG 1.27, ABS 1.04.
- **The print hooks:**
  - `START_PRINT` runs `CFS_USAGE_RESET`;
  - `_CFS_PRINT_END` (used by `END_PRINT` and `CANCEL_PRINT`) runs `CFS_USAGE SYNC=1`;
  - the report goes to the Mainsail console and `klippy.log`:

    ```
    cfs usage: slot 2 12345.6 mm 36.81 g (1.24 g/cm3); total 12345.6 mm 36.81 g
    ```
- **Status fields:** `printer.creality_cfs` has `wheel`, `wheel_slot`, `usage_mm` and `usage_g`
  (lists for slots 1–4), `usage_total_mm`, `usage_total_g` and `usage_unassigned_mm`
  (movement while no slot was known).

### Limits

- **The counter measures what left the spool, not the printed part.** Purge at the chute, the
  first prime and the cut-off pieces are included.
- **Mainsail's print history** takes its filament length from Klipper's extruder
  (`print_stats.filament_used`), not from this counter.
- [inf] **The wheel turns when the box moves filament.** During a print the box refills its
  buffer in steps, so a reading can lag the extruder by the buffer slack. Over a whole print this
  evens out.
- **Not yet run on the printer:** the driver's wheel reads during a print and the reads around a
  slot switch are replay-tested only. Stock does the same reads while printing.

## Calibrating `wheel_mm_per_unit`

### With the extruder, on the printer

The extruder's `rotation_distance` is already calibrated, so it can serve as the reference. The
user must be at the printer for this, and it needs a hot nozzle.

1. Load the slot to the nozzle: `T<n>`, or `CFS_CHANGE_SPOOL SPOOL=<n>`.
2. Heat the nozzle for the material: `M109 S200` for PLA, `M109 S240` for PETG.
3. Wait for the buffer to settle, then zero the counter: `CFS_USAGE_RESET`.
4. Extrude a known length slowly: `M83`, then `G1 E300 F300` (300 mm at 5 mm/s).
5. Wait for the box to refill the buffer (`G4 P15000`), then read the result: `CFS_USAGE SYNC=1`.
6. Work out the new value: new `wheel_mm_per_unit` = current value × 300 / reported mm.
7. Repeat once or twice. Then set the average in `config/creality_cfs.cfg` and restart Klipper.
8. Run `TURN_OFF_HEATERS` and check that the extruder target is 0.

### On the bench (box only, `tools/cfs_bench.py`)

1. Feed until the tip sticks out of the outlet tube, then cut it flush with the tube end.
2. Feed again with the filament already in the path. From the parked position the box runs its
   own load segment and ignores an early stop, so read the counter before and after.
3. Cut flush again and measure the piece. mm per unit = length / counter change.

## Not resolved

- The exact length of the bench point, and a second point to check that the unit is linear.
- Whether the feed speed or the self-load length depends on the slot or the tube length.
