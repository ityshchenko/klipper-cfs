# EXTRUDE_ERR8 (reply status 0x0C) during a load: review and fix plan (2026-12-10)

Labels: [log] seen in a capture or klippy log; [up] from tomaspakosta/k1c-cfs-klipper; [inf] inferred.

## What happened

At 03:19:28 `CFS_FEED_TO_SENSOR SPOOL=2` (PLA) ended with box status `0x0C` (EXTRUDE_ERR8) instead of the
extruder sensor (`dumps/capture-2026-12-10-cut-purge-change-2-3-4/`). The spool 2 tip was the end the
cutter made at 03:04.

## All loads in the 2026-12-10 captures, and the stock ones

Counter = sub 05 float (about 0.96 mm per unit, one bench point; `docs/measuring-wheel.md`). It continues from the last value and does not start
at 0, so compare times or deltas, not absolute values.

| Feed start | Slot | Result | Start → stop | Last poll |
|---|---|---|---|---|
| 02:35:05 | 2 | sensor | 15.19 s | −1925.16, status 00 |
| 02:36:47 | 3 | sensor | 15.29 s | −1902.00, status 00 |
| 02:38:10 | 4 | sensor | 15.32 s | −1943.71, status 00 |
| 03:03:17 | 2 | sensor | 15.35 s | −1907.63, status 00 |
| **03:19:28** | **2** | **0x0C** | **16.28 s** | **−2236.45, status 0C** (previous poll −2033.88 at 13.82 s, status 00) |
| 03:25:44 | 3 | sensor | 15.34 s | −2141.72, status 00 |
| 03:27:37 | 4 | sensor | 15.30 s | −2302.88, status 00 |
| stock 21:34:24 (Cube) | 4 | sensor (host stop) | 15.44 s | status 00 |
| stock 20:47:28 (spool 1) | 1 | **0x0C at 18.0 s**, load then finished | 26.2 s | status 0C |
| stock 20:49:40 (spool 1) | 1 | **0x0C at 18.0 s**, load then finished | 26.5 s | status 0C |

- [log] The extruder sensor trips 15.2 to 15.4 s after the feed start on every good load (same
  rate, about 155 counter units/s, for all slots).
- [log] At 03:19 the sensor had not tripped by the poll at 13.82 s, or at the stop. It read `True`
  at 03:19:46.9, about 2.5 s after the stop at 03:19:44.4.
- [log] Stock spool 1 load, 20:47:46: `state: EXTRUDE_ERR8[0xc]`, `filament_sensor false`,
  `auto_retry_filament_sensor`, `move to retry`, `extrude_process_stage7 inside retry loose: True`.
  At 20:47:54 (8 s later) stock sent `10 01 04 00` and `10 01 06 00`. Then
  `extrude_process_stage7_ret: {'ret': True, 'extrude_process_ret_state': 'OK'}`, and the load
  went on to the flush (`dumps/capture-2026-12-08-spool1-extrude3x/klippy_window.log`).
- [log] Stock Cube slot 2, 21:38:30: 0x0C with a **flat** counter (filament broken in the tube).
  Stock resent sub 04, got 0x0C again, then sent IDLE `04 00 01`, rewind `11 02 01` and a new feed
  start (retry loop, `box_extrude_retry_num: 5` in `box.cfg`).
- [up] Upstream saw EXTRUDE_ERR8 latched with the red LED after loads, and cleared it with IDLE.

## Reading

- [inf] **0x0C is the box's own stop: the filament has not reached the toolhead in time** (the
  box does not see the toolhead sensor; it probably stops when the buffer stays full, or on a
  length/time limit). On a good load the host stops the feed first (sensor at about 15.3 s), so the
  box never reports it.
- [inf] **03:19 was a snag, not a missing filament.** The counter kept rising (filament left the
  box), the sensor tripped 2.5 s after the stop, and the buffer pressure pushed the tip through.
  The likely cause is the cut tip of spool 2 (a wedge from the 03:04 cut) catching at a tube joint
  or at the sensor entry. Not confirmed: spool 3 and spool 4 loaded fine afterwards from ends
  that were not cut tonight. Spools 2 and 3 now both have cut ends.
- [log] Stock does not give up on the first 0x0C either (spool 1 load: recovered; Cube slot 2:
  retry loop).

## Stock recovery, read from the captures

- [log] Spool 1, 20:47:46 (`dumps/capture-2026-12-08-spool1-extrude3x/`): 0x0C poll, then
  `move to retry` (head to the retry position) and `extrude_process_stage7 inside retry loose: True`
  at 20:47:49.5. At 20:47:54.3 (8 s after the 0x0C) sub 04, then sub 06. Then buffer `05`, PRINT
  `04 01 00` and tighten `0F 00`, the frames of a normal load. No IDLE.
- [log] Cube slot 2, 21:38:30 to 21:38:59: 0x0C with a flat counter; 6.5 s later sub 04 and polls;
  0x0C again, then IDLE `04 00 01`, rewind `11 02 01` (reply after 0.8 s) and a new start. The
  retry moved the counter by 572 units, then 0x0C again twice; then stock stopped feeding.
- [inf] Sub 04 after a 0x0C resumes the feed. The driver does not use that: it sends its stop
  (04 + 06) at once, as at 03:19, where the sensor still tripped 2.5 s later.

## Implemented (2026-12-12)

`CFS_FEED SENSOR=` (so `CFS_FEED_TO_SENSOR` and the tool change):

1. On a 0x0C poll the stop goes out at once (sub 04, sub 06, unchanged). Then the driver checks
   the sensor every 0.05 s for `feed_late_sensor_time` (default 8.0 s). If it trips, the feed
   ends with reason `sensor_late`: a success, with a warning in the console and `klippy.log`.
2. Otherwise it feeds again, at most `feed_retries` times (default 1, at most 5): IDLE
   `04 00 01`, rewind `11 <mask> 01` (waits up to `rewind_timeout`), a new start. Each attempt gets
   the full LENGTH (CAP): the rewind starts the filament over (op 01 ran 18 s on 2026-12-12).
   The first version gave the retry only the CAP left over, which stopped it at 1400 units, where
   a normal load reaches the sensor (2026-12-12 21:26:36). When the retries run out the feed fails
   with reason `status` and the error latches, as before.
3. After a good load the macros send PRINT `04 <mask> 00`, as after a normal load and as stock
   did after its recovery. No IDLE is sent on success; the stock spool 1 recovery did not send
   one either.
4. `CFS_FEED_TO_SENSOR` and the change's `feed_wait` stage take `sensor_late` as a load.
   `printer.creality_cfs.last_feed_attempts` gives the number of feed starts.
5. A feed without `SENSOR` still fails at once on 0x0C. M112 during the wait ends it with
   `aborted` and sends no retry.

Tests: `tests/test_err8.py` (driver; the 03:19 frames and the stock Cube retry frames) and
`tests/test_macros_replay.py` (`CFS_FEED_TO_SENSOR`, `feed_wait`).

## Hardware runs

- 2026-12-12 21:02-21:06, driver `d98b3af`: six loads of spools 2 and 3, all ended by the sensor
  at 15.1-15.7 s, no 0x0C, so the recovery did not run
  (`dumps/capture-2026-12-12-load-cycles-spools-2-3/`).

## Still open

- [inf] The retry follows stock without knowing why the stock rewind op 01 ends after 0.8 s here
  and after 17–25 s in a normal rewind. Not checked on hardware.
- Stock retried even with a flat counter (filament broken in the tube). The driver does the same,
  limited to `feed_retries`.
- Evidence to collect: during a load, poll buffer state `05` between the `10 <m> 05 00` polls, to
  see whether the buffer goes full before 0x0C. Load spools 2 and 3 (cut ends) a few times with
  `debug_dump` on, and inspect a cut tip. If cut tips snag, try `CFS_TIP_FORM` or a shorter
  retract after the cut.
