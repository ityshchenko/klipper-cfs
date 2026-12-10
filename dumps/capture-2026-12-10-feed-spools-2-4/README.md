# Capture: feed to the extruder sensor and rewind, spools 2, 3 and 4 (2026-12-10)

## What was done

- Printer: K1 Max with this repo's driver (`[creality_cfs]`), not the factory `box_wrapper`. Driver
  commits 671ae7d, then 613a907, ed2fbe8 and bf6cb3a, deployed during the session (see the markers).
- The proxy (`tools/cfs_serial_proxy.py`) ran from 02:17:24 to 02:46:07, with Klipper on `/tmp/cfs_virt`.
  The commands were sent through Moonraker (`POST /printer/gcode/script`). The user was at the printer.
- Procedure: `docs/feed-test-spools-2-4.md`. For each spool: `FEED_TO_SENSOR SPOOL=n
  SENSOR=filament_sensor_2 CAP=2500`, read-only checks, `CFS_SET_PRINT_MODE SPOOL=n`,
  `_CFS_REWIND_SPOOL SPOOL=n`, read-only checks.
- Slot 1 was not addressed (out of service: hardware fault or clog).
- Nozzle cold, no homing, no head motion.

## Files

| File | Contents |
|---|---|
| `cap_feed_spools234.txt` / `.bin` | Proxy capture, 02:17 to 02:46, with `MARK` lines for each step |
| `frames_decoded.txt` | `tools/decode_capture.py --marks` output: 978 frames, all CRC ok, no junk bytes |
| `klippy_window.log` | `klippy.log` 02:10 to 02:47. Only gcode, `cfs` and warning/error lines (status queries, stats and config dumps removed) |

## Results

| | Spool 2 (run 1) | Spool 2 (run 2) | Spool 3 | Spool 4 |
|---|---|---|---|---|
| Feed start sent | 02:28:05.507 | 02:35:05.574 | 02:36:47.242 | 02:38:10.165 |
| Start reply (`10` status 00) after | 4.38 s | 4.39 s | 4.42 s | 4.36 s |
| First / last poll counter | −526.27 / −1925.43 | −525.08 / −1925.16 | −521.09 / −1902.00 | −530.14 / −1943.71 |
| Stop `10 <m> 06 00` | **02:28:43.922, by hand** | 02:35:20.763, driver | 02:37:02.530, driver | 02:38:25.483, driver |
| Reason (`last_feed_reason`) | — (port lost) | `sensor` | `sensor` | `sensor` |
| Counter moved (driver, unvalidated) | — | 1400.08 | 1380.91 | 1413.57 |
| Buffer (`05`) after the load | full (1) | full (1) | full (1) | full (1) |
| Measuring wheel (`0E`) after the load | −2147.5 | −2134.5 | −2138.7 | −2172.1 |
| Connections bank (`08 01`) after the load | `02` | `02` | `04` | `08` |
| `CFS_SET_PRINT_MODE` `04 <m> 00` | — | status 00 | status 00 | status 00 |
| Rewind `11 <m> 00` reply after | 1.06 s | 0.88 s | 0.95 s | 0.95 s |
| Rewind `11 <m> 01` reply after | 18.1 s | 18.2 s | **24.9 s** | 17.3 s |
| After the rewind: sensor, bank 01, buffer | clear, `00`, empty | clear, `00`, empty | clear, `00`, empty | clear, `00`, empty |
| Measuring wheel after the rewind | +0.95 | +0.97 | +0.93 | **+17.36** |

All replies in the feed and rewind frames have status `00`. No error was latched.

## Findings

Labels: [log] = seen in this capture or `klippy_window.log`; [inf] = inferred from it.

1. **The box does not answer A2 while the host polls a feed.** [log] Run 1: A2 at 02:28:11, :15
   and :19 got no reply (`klippy_window.log`: heartbeat miss 1, 2, 3 of 3). At 02:28:19.931 the
   heartbeat closed the port. At 02:28:20.548 the feed poll failed with `cfs is not connected`, at about
   the moment the sensor tripped, so the driver never sent the stop. The driver reconnected at
   02:28:23, and the box answered A2 again from 02:28:27, before the stop was sent by hand at
   02:28:43.922. [inf] The box answers A2 again once the host stops polling, even if the feed has not been
   stopped. Fixed in bf6cb3a: no heartbeat probe while `feed_active`, and an error in the log if the
   stop cannot be sent. [log] From run 2 on, there is no A2 frame between a feed start and its stop.
2. **The sensor stop works on the box.** [log] Runs 2–4 send `10 <m> 06 00` 1.3–1.5 s after the
   last poll, with no sub 04 before it. This is the same order as the stock load (Cube capture,
   21:34:39.892). Sequence per feed: start `10 <m> 00 00`, sub `04` (no reply), sub `05` polls every
   about 2.25 s, then `06`.
3. **The stop `06` has a reply.** [log] `f701030010cd` (status 00, no data) comes 15–100 ms after
   each stop. The stock capture has the same reply (21:34:39.924). The driver sends the stop with
   `wait=False` and skips the reply as a stale frame.
4. **Feed rate and path length.** [log] The counter moves about 350 units per 2.25 s poll (about 155
   units/s), the same for all slots. [inf] The path from the box to `filament_sensor_2` is about the
   same counter length for slots 2, 3 and 4 (1380–1414 units after the first poll, plus about 525
   before it). The unit is **not validated** (assumed mm, but the tubes are about 2 m in total).
   Do not use `CFS_FEED LENGTH=` for loading until it is checked.
5. **Connections bank `08 01` shows which slot's filament is in the shared path.** [log] It reads the
   slot mask after a load and `00` after a rewind. [inf] It can confirm that a rewind has finished.
6. **Box lost its address after a CFS power reset.** [log] 02:19:53: the box answers the A1
   broadcast `FE FE` with its UID, and does not answer A2 at address 01. 02:20:19: the stock A0 frame
   (`f7fe1000a0015c5130031491b0154c303933c1`, from the 2026-12-08 capture) assigns address 01, and
   the box answers A2 again. The power reset was at 00:35 (see
   `../capture-2026-12-10-night-rewind-readdress/`). The driver does not re-assign the address yet.
7. **A2 with request status `00` works.** [log] Every A2 from this driver uses status 00
   (`f7010300a2da`) and gets `01005c51...` back.
8. **Run 1 overrun.** [log] The box kept feeding for 24 s after the sensor tripped. The buffer read
   full and the wheel read −2147.5, close to the runs that stopped on time (−2134.5 to −2172.1).
   [inf] The buffer took the extra filament, and the box stopped pushing on its own when the buffer
   was full.
9. **Open: slot 3's slow rewind (24.9 s against about 18 s) and slot 4's wheel (+17.4 against
   about +0.9) after the rewind.** [log] Values only. The cause is not known.

## Driver bugs found during this session (fixed before the feed)

- 02:19:30: `CFS_QUERY` raced a heartbeat disconnect and wrote to a closed port. Fix: re-check the
  port after waiting for the bus.
- 02:21:20: `CFS_FILAMENT_STATUS DATA_HEX=01` overwrote the material presence cache. Fix: cache only
  bank 00.
