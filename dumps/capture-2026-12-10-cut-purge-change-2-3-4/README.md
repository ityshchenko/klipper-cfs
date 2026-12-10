# Capture: cut, heat, purge, and tool changes 2 → 3 → 4 (2026-12-10, 02:48 to 03:32)

## What was done

- Printer: K1 Max, this repo's driver and macros. Macro commits deployed during the session:
  `ff89747` was not deployed on its own; `9ae3a49` at 03:17; `4578d80` at 03:31 (see the markers).
- Proxy `tools/cfs_serial_proxy.py` from 02:48:08 to 03:32:04, Klipper on `/tmp/cfs_virt`. Commands
  were sent through Moonraker, with the user at the printer. Z was not homed, and no Z moves were made.
- Spools: 2 = PLA (200 °C), 3 = orange PETG and 4 = asphalt grey PETG (240 °C). Slot 1 was not
  addressed (out of service).

| Time | Step |
|---|---|
| 03:01–03:06 | Manual test with spool 2: `HOME_XY`, `CFS_CHECK_CUTTER`, `M109 S200`, `FEED_TO_SENSOR`, 50+50+20 mm load and 20 mm purge at CHUTE, `CFS_CUT_FILAMENT CUT_SPEED=7000`, `FILAMENT_RETRACT LENGTH=20 F=360`, `_CFS_REWIND_SPOOL SPOOL=2`, `M104 S0` |
| 03:17–03:20 | `HOME_XY`, `CFS_CHECK_CUTTER`, first load of spool 2 at 200 °C: **EXTRUDE_ERR8** (see `docs/extrude-err8.md`). The script did not stop on it: print mode and `CFS_PURGE` ran (sensor had tripped by then) |
| 03:24 | `RESET_CFS_ERROR`, `CFS_SET_PRINT_MODE SPOOL=2`, `M109 S240` |
| 03:25–03:26 | `CFS_CHANGE_SPOOL SPOOL=3` (cut, retract, rewind 2, feed 3, print mode, `CFS_PURGE`) |
| 03:27–03:28 | `CFS_CHANGE_SPOOL SPOOL=4`, then `M104 S0`. Spool 4 left loaded |

## Files

| File | Contents |
|---|---|
| `cap_cut_purge.txt` / `.bin` | Proxy capture, 02:48 to 03:32 |
| `markers_misdirected.txt` | 15 `MARK` lines from 02:48 to 03:05 that went to a stray file (`cap_feed_spools234.txt`) because of a wrong `--out` in the marker helper. Same clock as the capture |
| `frames_decoded.txt` | `tools/decode_capture.py --marks` of both files merged by time: all frames CRC ok, no junk |
| `klippy_window.log` | `klippy.log` 02:46 to 03:32, gcode, `cfs` and warning/error lines only |

## Results

| | Feed start → sensor stop | Rewind op 1 | Notes |
|---|---|---|---|
| Spool 2, manual (03:03) | 15.35 s | 18.3 s (03:05:19.8 → 03:05:38.1) | cut switch PRESSED until the 20 mm retract |
| Spool 2, first load (03:19) | 0x0C at 16.07 s, no sensor | — | sensor `True` 2.5 s after the stop |
| Change 2 → 3 (03:25:11 → 03:26:32) | 15.34 s | spool 2: 18.3 s | 81 s in total; orange PETG purged fine (user) |
| Change 3 → 4 (03:26:56 → 03:28:25) | 15.30 s | spool 3: 25.6 s | 89 s in total; grey PETG purged fine (user) |

Labels: [log] capture or klippy log; [user] seen at the printer; [inf] inferred.

1. [log] Cut with filament at 7000 mm/min: `cut_pressed` stays 1 after the head returns to PRECUT and
   goes to 0 after `FILAMENT_RETRACT LENGTH=20 F=360` (03:05:04). [inf] The blade stays in the cut
   until the upper piece is pulled up. Stock shows the same (switch released 26–34 s after the cut,
   after its `extrude = -20, velocity 360`). In both changes the switch was still pressed when the
   rewind started and released during it.
2. [user] The cut is clean. The PLA went back into the CFS.
3. [user] Load and purge: 120 mm from the sensor to the nozzle and 20 mm of purge made a "poop" a
   little bigger than stock. Kept as `load_length` / `purge_length` in `CFS_CHANGE_PARAMS`.
4. [user] The bumps (PRECHUTE → CHUTE) ran before the plastic came out (03:19). Fixed with
   `purge_dwell` (2 s, a guess). The stroke can be about 10 mm longer: `chute_bump_back` 10.
5. [user] Useless back-and-forth before the cut and before the purge: `CFS_SAFE_MOVE` went to Y 200
   even with no X travel. Fixed in `4578d80`.
6. [log] Measuring wheel `0E`: −109.0 after the 03:05 rewind (+0.9 after the rewinds that had no
   extrusion). [log] The first feed poll is the wheel reading before the feed minus about 527: 03:03
   wheel +17.36 → first poll −510.46, and 03:19 wheel −109.05 → first poll −636.04. [inf] The sub 05
   feed counter is the measuring wheel. It is cumulative and does not reset per feed, and it keeps
   the filament that was used.
7. [log] Buffer `05`: middle after the purge (03:04, 03:20), empty after a rewind, full after the
   last load (03:28:38).
8. [log] Box mode: PRINT `04 <m> 00` after each load; IDLE `04 00 01` before each rewind and on
   `RESET_CFS_ERROR`. All status 00.
9. [log] After the Klipper restart at 03:31 `active_spool` was 0 while spool 4 was loaded. The
   connections bank `08 01` read `08` (03:28:38, and again live after the later restart). The change
   now reads it (`path_spool`).
