# Capture: spool 1 rewind failure, CFS power reset, slot inserts (2026-12-10, 00:21 to 01:02)

These captures came before the feed test in `../capture-2026-12-10-feed-spools-2-4/`. The driver was
an earlier version of this repo's `[creality_cfs]`, which sent A2 with request status `FF`.

## Files

| File | Contents |
|---|---|
| `rewind-20261210.txt` / `.bin`, `rewind-20261210_decoded.txt` | 00:21 to 00:40: spool 1 rewind and retry, spool 1 removed and inserted, CFS power reset. 586 lines; two stray `00` bytes (junk) at 00:36:04 and 00:36:34 |
| `rewind-20261210-proxy2.txt` / `.bin`, `rewind-20261210-proxy2_decoded.txt` | 00:40 to 00:41: proxy restarted. The box does not answer |
| `proxy2.stdout` | The second proxy ended with `OSError: [Errno 5] Input/output error` on the real port (USB adapter dropped) |
| `slots-20261210.txt` / `.bin`, `slots-20261210_decoded.txt` | 00:50 to 01:02: after the printer and CFS reboot. The box does not answer A2 at all; one stray `00` byte |
| `klippy_window.log` | `klippy.log` 00:00 to 02:10, gcode, `cfs` and warning/error lines only |

## Findings

Labels: [log] = seen in the capture; [inf] = inferred.

1. **Spool 1 rewind fails.** [log] 00:21:23 `11 01 00` → status `0x13` (RETRUDE_ERR2) after 5.2 s.
   After the tensioner was turned back by hand, 00:25:52 `11 01 00` → status `0x03` (STATE_ERR) at
   once. [inf] Fits the hardware fault or clog on slot 1; spool 1 is out of service.
2. **Box state `0x0A` carries the error.** [log] Before the failure: status 00, data `1b1b0000`.
   After it: status `0x13`, data `1b18 0004` / `1b1a 0004` / `1b17 0004`, until the power reset.
   [inf] The status byte keeps the last error; byte 4 `04` may be the failed slot (mask 04?). Unknown.
3. **Presence.** [log] `08 00` reads `0d` (slots 1, 3 and 4; spool 2 empty at that time) from
   00:21 to 00:35. The user saw the spool 1 LED blink red.
4. **`08` without a bank byte is rejected.** [log] 00:32:02 `f70103ff0852` → status `0x01`
   (PARAMS_ERR).
5. **A2 with status `FF` was answered here** [log] (224 replies from 00:21:07 to 00:36:00), but
   **the box stopped answering after the CFS power reset** (00:35:54). Nothing answers in the
   proxy2 and slots captures. [log, feed capture 02:19:53] It then answers the A1 broadcast with its
   UID. [inf] The power reset cleared its address. The stock A0 frame brought it back at 02:20:19.
6. **The USB-RS485 adapter dropped once** [log] (`proxy2.stdout`, EIO at 00:41). The by-id path came
   back after the reboot.
