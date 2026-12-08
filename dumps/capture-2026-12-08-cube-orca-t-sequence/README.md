# Capture: Cube_PETG_10m11s.gcode printed from the printer screen (2026-12-08)

## What was done

- File: OrcaSlicer 2.4.2 export `Cube_PETG_10m11s.gcode`, with T0, T1, T2 and T3 tool changes.
  `Cube_PETG_10m11s_cfs_marked.gcode` is the same file plus `M118 CFS_MARK ...` markers
  (made by `tools/add_cfs_markers.py`). The print used the marked file.
- Printer: K1 Max, stock Creality Klipper (`box_wrapper` `.so` still in use).
- The proxy (`tools/cfs_serial_proxy.py`) ran from 21:25:33 to 22:05:42 with Klipper on `/tmp/cfs_virt`.
  Afterwards `box.cfg` was restored and Klipper restarted.
- The print ran from 21:33:23 (`SDCARD_PRINT_FILE`) and finished with status `complete`.

## Files

| File | Contents |
|---|---|
| `cap_cube_orca.txt` / `.bin` | RS485 proxy capture, 21:25 to 22:05 (same format as the earlier capture) |
| `frames_decoded.txt` | 3771 frames, all CRC ok |
| `klippy_window.log` | Klipper log 21:24 to 22:10, full |
| `Cube_PETG_10m11s.gcode` | Original OrcaSlicer export |
| `Cube_PETG_10m11s_cfs_marked.gcode` | Same with markers |

Limitation: the `M118 CFS_MARK` lines do not appear in `klippy.log`. Klipper does not log
`M118` from a print file. Map the tool changes by the `YJY K1X cmd_T` lines in the log instead.

## Slot mapping before the print

At 21:29:58 the UI sent `BOX_MODIFY_TN T1A=T1D T1B=T1B T1C=T1A T1D=T1C`. So the Orca tool numbers
map to physical slots like this:

| Orca | Printer slot | Feed command byte (`0x10`, first byte) |
|---|---|---|
| T0 | T1A -> T1D | 04 |
| T1 | T1B | 02 |
| T2 | T1C -> T1A | 01 |
| T3 | T1D -> T1C | 03 |

## Second spool (Orca T1, slot T1B) feeding failure

Timeline from `klippy_window.log` (`YJY K1X cmd_T` and `box_*` lines), with the RS485 frames:

| Time | Event |
|---|---|
| 21:36:47 | `vtnn=T1B`, tool change starts. `BOX_CUT` |
| 21:36:53 | Cut sensor triggered |
| 21:37:14 | `box_retrude_material 15:False`. Rewind reply for slot 2 has status `0x19` |
| 21:37:24 | Cut sensor back to 0 |
| 21:38:03 | `box_extrude_material(T1B)` starts. Feed `10 02 00 00` at 21:38:22 |
| 21:38:28 | Feed reply status `0x0c`. Measured length `-708.35` |
| 21:38:30 to 21:38:38 | Length stays `-708.35` on two polls. Status `0x0c` again |
| 21:38:44 to 21:38:59 | Second feed. Length moves `-1215.58` to `-1787.71`, then stops (`-1784.89`, `-1787.04`). Status `0x0c` |
| 21:39:12 | `box_extrude_err ... return False`. Retries (`BOX_TNN_RETRY_PROCESS`) run from 21:39:42, then repeat about every 1 to 2 min |
| 21:58:06 | `box_resume_extrude`, `last_tnn=T1B`. Print continues |

Successful feeds in the same capture (spool 1 and others) return status `00`, and the length grows
steadily during one feed.

Reading of the RS485 data:
- The box feeds slot 2 (about 1080 mm of counter movement) without the length changing at the end.
  That fits a broken filament segment inside the PTFE tube. The box keeps pulling, but PLA does not
  reach the extruder. The counter stops rising when the box has nothing to pull.
- The `0x0c` and `0x19` status bytes mark the errors. The exact meaning of each code is not known.
- The filament sensor (`0x08`) still reports slots present (`0f`) during the retries.

This matches the user report of PLA breaking inside the PTFE tube on the second spool. The bus
data does not show the break itself, so the physical check is still needed.

## Notes for the module

- The retry loop ran from 21:39 to 21:58. It took about 19 minutes to stop after the feed had
  already stopped moving. A driver feed command should detect "length did not change over N polls"
  and report an error straight away.
- `BOX_MODIFY_TN` ran at 21:29:58, before the print started. It remapped the slots, so Orca T1 went to
  physical slot T1B. Check the slot mapping before a multi-tool print, because nothing in the G-code shows it.
