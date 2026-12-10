# Capture: debug_dump checked against the proxy (2026-12-10, 15:48 to 16:44)

`debug_dump` (driver commit dc793cf, then 9dd086c with the cut macros) and
`tools/cfs_serial_proxy.py` recorded the same session. Klipper used `serial: /tmp/cfs_virt`, so
every byte passed through the proxy and also went through the driver's dump. The box was
unaddressed at the start and was re-addressed by hand with the stock A0 frame.

## Files

| File | Contents |
|---|---|
| `cap_debug_dump.txt` / `.bin` | Proxy capture, 15:48:30 to 16:44 (md5 `06e73266…` / `d1e420e1…`, the same on the printer) |
| `cfs_dump_2026-12-10_12_to_16-44.txt` | The driver's dump chunk for the same window, copied at 16:44 |
| `frames_decoded.txt` | `decode_capture.py --marks cap_debug_dump.txt`: 1851 frames, all `ok`, no junk |
| `compare_dump_proxy.py` | Concatenates each direction's bytes from both files over the common window and compares them |

## Findings

Labels: [log] = seen in the capture; [inf] = inferred.

1. **The dump is byte-identical to the proxy.** [log] 15:48:53 to 16:44:00, host → CFS 5698 bytes in
   929 chunks and CFS → host 17020 bytes in 920/921 chunks, equal in both directions. TX
   timestamps differ by −5.2 to +2.0 ms. This holds across a Klipper restart: the dump has
   `# stop debug_dump klippy disconnect` at 16:23:13 and `# start` at 16:23:19.
2. **Marks.** [log] All 9 `CFS_DUMP_MARK` texts (with spaces, sent as `TEXT="..."`) appear in the
   dump in the same order as the proxy `mark` lines.
3. **The box was unaddressed after a power loss.** [log] From 15:48:54, A2 to 01 got no reply. At
   15:49:40 the stock A0 `f7fe1000a0015c5130031491b0154c303933c1` was sent with `CFS_SEND_HEX`; the
   box replied from 01 and answered A2 again.
4. **Rewind of spool 4 failed with `0x19` (RETRUDE_ERR6).** [log] This came after the cut and the
   20 mm retract at 240 °C: `04 00 01` ok, `11 08 00` ok at 15:53:00.9, then `11 08 01` → status
   `0x19` at 15:53:13. The cutter switch still read PRESSED at PRECUT. At 16:24 a cold cut with a
   second stroke also left it PRESSED.
   [inf] The blade or a PETG piece holds the filament, and the box cannot pull it back.

Not covered by this capture: rotation at a window boundary and gzip/retention on the printer. The
unit tests cover those, and the first power cycle (`../capture-2026-12-10-power-loss-readdress/`)
showed the clock problem that changed retention to a count.
