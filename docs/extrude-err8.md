# EXTRUDE_ERR8 (reply status 0x0C) during a load: review and fix plan (2026-12-10)

Labels: [log] seen in a capture or klippy log; [up] from tomaspakosta/k1c-cfs-klipper; [inf] inferred.

## What happened

At 03:19:28 `FEED_TO_SENSOR SPOOL=2` (PLA) ended with box status `0x0C` (EXTRUDE_ERR8) instead of the
extruder sensor (`dumps/capture-2026-12-10-cut-purge-change-2-3-4/`). The spool 2 tip was the end the
cutter made at 03:04.

## All loads in the 2026-12-10 captures, and the stock ones

Counter = sub 05 float (unit not validated). It continues from the last value and does not start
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

## Steps to fix (not implemented yet)

1. **Driver, `CFS_FEED SENSOR=`:** on status 0x0C, send the stop (04 + 06, as now). Then keep
   checking the sensor for a grace time (new option `feed_late_sensor_time`, about 8 s, the stock
   wait). If the sensor trips, end with reason `sensor_late`: a success, with a warning in the log.
   Only without the sensor end with `status`. Test: replay the 03:19 frames (polls, the 0C reply,
   04+06 replies) with the fake sensor turning on 2.5 s after the stop.
2. **Box latch:** after `sensor_late`, send IDLE `04 00 01` (clears ERR8 and the red LED [up]), then
   PRINT `04 <m> 00` as after a normal load. Check the order against a capture first.
3. **Retry when the sensor never trips (stock loop):** IDLE `04 00 01`, rewind `11 <m> 01`, new feed
   start, at most `box_extrude_retry_num` (stock 5) times. Stop retrying when the counter is flat
   (broken filament, Cube 21:38). Replay the Cube 21:38 frames in a test.
4. **Macros:** `FEED_TO_SENSOR` and the change `feed_wait` stage take `sensor_late` as success.
5. **Evidence to collect:** during a load, poll buffer state `05` between the `10 <m> 05 00` polls,
   to see whether the buffer goes full before 0x0C. Then load spools 2 and 3 (cut ends) a few
   times under the proxy, and inspect a cut tip. If cut tips snag, try `CFS_TIP_FORM` or a
   shorter retract after the cut.
