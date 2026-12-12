# Load cycles, spools 2 and 3, driver d98b3af (2026-12-12 21:02-21:06)

Goal: give the EXTRUDE_ERR8 recovery (`docs/extrude-err8.md`, commit `d98b3af`) a chance to run on
hardware. Six cycles of `FEED_TO_SENSOR SPOOL=n SENSOR=filament_sensor_2 CAP=2500`, then
`_CFS_REWIND_SPOOL SPOOL=n`, alternating spools 2 (PLA) and 3 (PETG). Extruder and bed cold,
head not homed and not moved, slot 1 not addressed.

Labels: [log] in the files here; [inf] inferred.

## Files

- `cfs_dump_excerpt.txt`: `debug_dump` (proxy format) from the mark `cycle 1 spool 2 load` to the
  end of the run, cut on the printer from `cfs_dump_2026-12-12_18.txt`. md5
  `f652deb868065cbc1289a5aeb0cc553c`, checked on both sides.
- `frames_decoded.txt`: `tools/decode_capture.py --marks cfs_dump_excerpt.txt`.
- `klippy_window.log`: the `cfs`/macro lines of `klippy.log` for the same time.

## Results

| Cycle | Spool | Start → sensor stop | Counter moved | Attempts | Rewind |
|---|---|---|---|---|---|
| 1 | 2 | 15.26 s | 1400.38 | 1 | 20 s |
| 2 | 3 | 15.42 s | 1379.97 | 1 | 27 s |
| 3 | 2 | 15.73 s | 1395.49 | 1 | 20 s |
| 4 | 3 | 15.54 s | 1380.74 | 1 | 27 s |
| 5 | 2 | 15.10 s | 1395.36 | 1 | 20 s |
| 6 | 3 | 15.48 s | 1381.09 | 1 | 27 s |

- [log] All 30 feed polls replied status 00: **no EXTRUDE_ERR8, so the recovery did not run.**
  Every load ended by the sensor with sub 06 alone, as stock does.
- [log] Sensor time 15.1-15.7 s, in line with the 15.2-15.4 s of the 2026-12-10 loads.
- [log] The rewind op 01 reply came after 20 s for spool 2 and 27 s for spool 3, each time. All
  rewind replies status 00; the connections bank read `00` after every rewind.
- [log] `box_state` 00, no driver error, heater targets 0 throughout.
- [inf] The tips were the ends cut on 2026-12-10 (no cut since, per the docs). They were not
  inspected. With one 0x0C in 13 loads so far, six clean loads say little about the rate.
