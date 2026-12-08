# Capture: spool 1, extrude from printer UI three times (2026-12-08)

## What was done

- Printer: Creality K1 Max, stock Creality Klipper (`box_wrapper` `.so` still in use).
- CFS on `/dev/serial/by-id/usb-1a86_USB_Serial-if00-port0` at 230400 baud.
- The capture proxy (`tools/cfs_serial_proxy.py`) ran between Klipper and the CFS for the session.
  Klipper used `/tmp/cfs_virt` (a pty) while the proxy was running. Afterwards `box.cfg` was restored.
- Klipper restarted at setup, so the start-up sequence is in the capture.
- The user pressed the printer UI "extrude from spool 1" three times. Each press took the full load macro sequence (see below).

## Files

| File | Contents |
|---|---|
| `cap_spool1_extrude3x.txt` | One line per read chunk: `local-time epoch dir hex`. `<` = Klipper to CFS, `>` = CFS to Klipper. Also `MARK` and `#` lines |
| `cap_spool1_extrude3x.bin` | Same data as binary records: `<dBH` (epoch double, dir byte, uint16 length) then the bytes |
| `frames_decoded.txt` | Every frame split out of the chunks, with CRC check (1780 frames, all CRC ok) |
| `klippy_window.log` | Full `klippy.log` lines 20:43 to 21:01 (includes the `auto_addr` polling noise) |
| `klippy_macros.log` | Macro calls, cut-sensor, heater and module messages from the same window (filtered) |

Timestamps: the proxy and Klipper both use the printer's local clock (EET). The format is the same as `klippy.log`, so lines can be matched by time.

## Setup marker

- `20:44:31` MARK "SETUP READY". Klipper is up and the CFS is idle.

## What each UI press did

Each press runs the same macro chain. The macro names come from `klippy_macros.log`, and the RS485 times come from `frames_decoded.txt`.

| Press | Klipper time | Macros | RS485 highlights |
|---|---|---|---|
| 1 | 20:47:03 to 20:48:33 | `M104 S230` was sent at 20:45:42, before this press. Then `BOX_ERROR_CLEAR`, `BOX_CHECK_MATERIAL`, `BOX_CUT_MATERIAL` (no cut-sensor event), `BOX_RETRUDE_MATERIAL`, `BOX_GO_TO_EXTRUDE_POS`, `BOX_NOZZLE_CLEAN`, `BOX_EXTRUDE_MATERIAL TNN=T1A`, `flush_temp: 250`, `BOX_EXTRUDER_EXTRUDE TNN=T1A`, `BOX_MATERIAL_FLUSH LEN=100 VELOCITY=300 TEMP=230`, `RESTORE_POSITION`, `M104 S0` | feed `0x10` 20:47:28 to 20:47:58 (sub 00, 04, 05 x7 with float length, 06). Select `0x04 01 00` at 20:47:58 |
| 2 | 20:48:39 to 20:50:45 | `M104 S230`, `BOX_ERROR_CLEAR`, `BOX_CHECK_MATERIAL`, `BOX_CUT_MATERIAL` (cut sensor 1 at 20:48:43, "cut to return OK"), `BOX_RETRUDE_MATERIAL` (stages 1 to 15), `BOX_GO_TO_EXTRUDE_POS`, `BOX_NOZZLE_CLEAN`, `BOX_EXTRUDE_MATERIAL`, `flush_temp: 250`, `BOX_EXTRUDER_EXTRUDE`, `BOX_MATERIAL_FLUSH TEMP=230`, `RESTORE_POSITION`, `M104 S0` | retrude `0x04 00 01` at 20:48:45.6, rewind `0x11 01 00` at 20:48:45.9 and `01 01` at 20:48:53.9. Feed `0x10` 20:49:40 to 20:50:10. Select `0x04 01 00` at 20:50:10.9 |
| 3 | 20:55:10 to 20:57:44 | Same chain as press 2. Cut sensor 1 at 20:55:14 | retrude `0x04 00 01` at 20:55:15.9, rewind `0x11` at 20:55:16.2 and 20:56:14.7. Feed `0x10` 20:56:48 to 20:57:12. Select `0x04 01 00` at 20:57:12.8 |

Notes on the chain:
- `M104 S230` is the preheat. `flush_temp` reads `250` from the material database for material `006001` (PETG in `material_database.json`). The nozzle heats to 250 before the flush. The flush itself uses `TEMP=230`.
- `M104 S0` runs at the end of every press, so the nozzle cools between presses. This is factory behaviour, not a cool-down forced by the new sequence.
- Press 1 has `BOX_CUT_MATERIAL` with no cut-sensor event. Presses 2 and 3 show the cut sensor triggering. Whether press 1 cut or not is not known from the log.
- The user saw the full sequence repeat on each press. The log confirms that each press starts again at `BOX_ERROR_CLEAR`.

## Protocol findings from this capture

Confirmed by timing against the macros:

- Frame format and CRC: as in `docs/reverse-engineering.md` (all 1780 frames pass).
- `0x04` data `00 01` = retrude start (at `BOX_RETRUDE_MATERIAL`). Data `01 00` = extrude to extruder (at `BOX_EXTRUDER_EXTRUDE`).
- `0x11` = rewind, data `01 00` then `01 01` (stages during `BOX_RETRUDE_MATERIAL`).
- `0x10` = feed. Data `08 <sub> 00`: sub `00` = start, `04` and `06` = no reply, `05` = read float length. The float length grows during the feed.
- `0x08` = filament sensor read. Request `01` or `00`. Reply `0f` or `00`. Frames like `f7 01 04 ff 08 01` are `0x08`, not `0x04`.
- `0x0a` = box state, 4-byte reply. Changes around the feed and rewind steps. Field meanings still unknown.

Not confirmed by this capture:
- Which bit or byte means "active spool". The `0x0a` reply changes (`1c140000` to `1c140002`) but the mapping is not known.
- The cut command itself. The cut is printer-side (cut sensor, `BOX_CUT_MATERIAL`), so no CFS cut frame is expected here.

## Errors seen in the Klipper log

- `auto_addr_wrapper: Error: no response` for the broadcast poll `fe 05 00 a1 fe fe`, roughly every 2 s. The CFS never answers this one. It is normal for this device.
- `failed to get flush speed from file` on each press. Harmless for this capture.
