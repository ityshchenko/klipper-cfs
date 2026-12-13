# Feed test: spools 2, 3 and 4 to the extruder sensor (2026-12-10)

Goal: check that the box feeds each of spools 2, 3 and 4 until the filament reaches the extruder
sensor `filament_sensor_2` (`nozzle_mcu:PA10`), and that a rewind brings it back. The RS485 traffic
is captured with `tools/cfs_serial_proxy.py`. Results go to `dumps/capture-2026-12-10-feed-spools-2-4/`.

**Spool 1 was out of service** at the time (its endstop was stuck; cleared 2026-12-13, see
`docs/measuring-wheel.md`). It still reported filament present. Nothing in this test addresses slot 1.

## Rules

- Nozzle cold. No homing, no head motion, no heater command.
- One step at a time. The person at the printer says OK before each step that moves filament.
- Do not use: `T0`..`T3`, `CFS_CHANGE_SPOOL` (at the time its first load started from spool 1; fixed later), `CFS_UNLOAD_ALL`
  (it picks the lowest spool present, which is slot 1), `CFS_AUTO_REFILL_ON` / `OFF` and any
  `CFS_SET_PRE_LOADING MASK=15` (all slots), or `CFS_FEED LENGTH=` for loading.
- **Feed length was not validated** at the time. The box reports a length counter (sub 05 float).
  Since 2026-12-13: about 0.96 mm per unit, one bench point (`docs/measuring-wheel.md`). `FEED_TO_SENSOR` stops on the sensor; `CAP=2500` is
  only a safety limit (the tubes are about 2 m in total). The length will be validated later.
- If a step fails, the driver has already sent the feed stop. Run `RESET_CFS_ERROR`, write down
  the error, and stop. Do not go on to the next spool until the user decides.
- Emergency: `M112` stops Klipper, and the driver ends a running box feed within 0.05 s.

## Setup (done once, see `docs/printer-override.md` for the files)

1. Klipper stopped. The proxy holds the real port:
   ```sh
   cd /usr/data/cfs-capture
   nohup python3 cfs_serial_proxy.py run \
       --real /dev/serial/by-id/usb-1a86_USB_Serial-if00-port0 \
       --virt /tmp/cfs_virt --out /usr/data/cfs-capture/cap_feed_spools234 \
       > proxy.log 2>&1 &
   ```
2. `serial: /tmp/cfs_virt` in the printer's `creality_cfs.cfg`. Start Klipper and wait for
   `Printer is ready`.
3. A marker before each step (same clock as `klippy.log`):
   ```sh
   python3 /usr/data/cfs-capture/cfs_serial_proxy.py mark "<step>" --out /usr/data/cfs-capture/cap_feed_spools234
   ```

## Steps

### 0. Read-only checks
| Command | Expect |
|---|---|
| `CFS_STATUS` | `connected: True`, `heartbeat_misses: 0`, `error_state: ''` |
| `CFS_ONLINE_CHECK` | status `0x00 OK`, uid `01 00 5C 51 ...` (first live use of status byte 00) |
| `CFS_FILAMENT_STATUS` | material bank; slots 2, 3, 4 present (slot 1 also reports present) |
| `CFS_FILAMENT_STATUS DATA_HEX=01` | connections bank (meaning from k1c-cfs-klipper); record it |
| `CFS_BUFFER_STATUS` | status `0x00 OK` and a state 0/1/2 (fn 0x05) |
| `CFS_MEASURING_WHEEL` | a float; record it |
| `filament_switch_sensor filament_sensor_2` | `filament_detected: false` |

The person at the printer checks the hub and the tube to the toolhead: no filament in the shared path.

### 1. Clear the box latch
`CFS_CLEAR_BOX_ERROR`. It sends box mode IDLE (`04 00 01`), the frame the stock host sends before
every rewind. It is a mode change, with no motion.

### 2. For each spool n = 2, then 3, then 4

| # | Marker | Command | Record |
|---|---|---|---|
| a | `spool n feed start` | `FEED_TO_SENSOR SPOOL=n SENSOR=filament_sensor_2 CAP=2500` | Wait until `CFS_STATE.feed_stage` is empty |
| b | `spool n feed result` | read-only: query `printer.creality_cfs`, `gcode_macro CFS_STATE`, `filament_sensor_2` | `last_feed_reason` (expect `sensor`), `last_feed_length` (unvalidated), `feed_result`, sensor detected |
| c | `spool n after load` | `CFS_BUFFER_STATUS`, `CFS_MEASURING_WHEEL`, `CFS_FILAMENT_STATUS`, `CFS_FILAMENT_STATUS DATA_HEX=01` | values after the load |
| d | `spool n print mode` | `CFS_SET_PRINT_MODE SPOOL=n` | status. Stock sends `04 <mask> 00` after a load |
| e | `spool n rewind` | `_CFS_REWIND_SPOOL SPOOL=n` (IDLE, `11 <mask> 00`, `11 <mask> 01`) | status of each frame and the time OP 1 takes (stock: about 22 s) |
| f | `spool n after rewind` | read-only: sensor, `CFS_FILAMENT_STATUS`, `CFS_STATUS` | sensor clear; the person at the printer confirms the filament is back at the box |

Expected per spool: in a, the feed ends with reason `sensor`, and the frames are start
`10 <m> 00 00`, sub 04, sub 05 polls, then sub 06 alone (as in the stock load at 21:34:39). Masks:
spool 2 = `02`, spool 3 = `04`, spool 4 = `08`.

If a ends with `stall`, the filament probably stopped at the extruder gears before the sensor, or
the path is blocked. If it ends with `cap` or `timeout`, the filament did not reach the sensor.
Either way: `RESET_CFS_ERROR`, record, stop.

### 3. Finish
1. Marker `TEST DONE`. Stop the proxy: `kill $(pidof python3)` only after checking with `ps` which
   PID is the proxy (BusyBox has no `pkill`; Klipper and Moonraker also run under Python).
2. Copy `cap_feed_spools234.txt`, `.bin` and the `klippy.log` window to
   `dumps/capture-2026-12-10-feed-spools-2-4/`, then decode:
   `python3 tools/decode_capture.py --marks cap_feed_spools234.txt > frames_decoded.txt`.
3. Put `serial:` back to the by-id path on the printer and restart Klipper without the proxy.

## Results (2026-12-10, 02:28 to 02:39)

**Done for slots 2, 3 and 4. More testing is needed** (repeated runs, slot 1 after repair, a
hot nozzle). Capture and full table: `dumps/capture-2026-12-10-feed-spools-2-4/`.

| Spool | Reason | Counter moved (unvalidated) | Rewind op 1 | After rewind |
|---|---|---|---|---|
| 2 (run 1) | port lost mid-feed, stop sent by hand 24 s late | — | 18.1 s | sensor clear, bank 01 `00` |
| 2 (run 2) | `sensor` | 1400.08 | 18.2 s | sensor clear, bank 01 `00` |
| 3 | `sensor` | 1380.91 | 24.9 s | sensor clear, bank 01 `00` |
| 4 | `sensor` | 1413.57 | 17.3 s | sensor clear, bank 01 `00`, wheel +17.4 |

Run 1 failed because the box does not answer the heartbeat while the host polls a feed. After
three misses the driver closed the port and could not send the stop. Fixed in bf6cb3a (no heartbeat
during a feed). Runs 2 to 4 used the fixed driver.

Next test: cut, heat and purge with slot 2 (PLA, 200 °C), then a change to slot 4 (PETG, 240 °C).
