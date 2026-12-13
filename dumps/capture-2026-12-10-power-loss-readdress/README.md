# Capture: automatic re-address after power loss (2026-12-10 to 2026-12-12)

Captured by `debug_dump`, with no proxy. The driver re-addresses the box (commit baf7284) and
keeps chunks by count (010af76, from 17:20 on 2026-12-10). `serial:` is the by-id path. Spool 4 is
in the path the whole time, the heaters are off, and nothing moved.

## Files

| File | Contents |
|---|---|
| `cfs_dump_2026-12-10_12_rotated.txt.gz` | Window 12:00–18:00 as rotated on the printer: the pre-reboot part (15:48–16:47) and the later part, appended as a second gzip member. Holds cycles 1–3 (md5 `d5e53665…`, the same on the printer) |
| `cfs_dump_2026-12-10_18_start.txt` | The first seconds of the 18:00 window, copied at 18:00 |
| `cfs_dump_2026-12-10_18.txt.gz` | Window 18:00–24:00 from the printer (copied 2026-12-12): the end of state `01 01` and the 23:27 boot |
| `cycle1_frames_decoded.txt`, `cycle2_frames_decoded.txt`, `cycle2-3_frames_decoded.txt` | `decode_capture.py` excerpts of cycles 1 to 3 |
| `boot_2026-12-10_23-27_frames.txt`, `boot_2026-12-11_10-54_frames.txt`, `boot_2026-12-12_18-28_frames.txt` | Decoded boot windows of three later full power cycles |
| `klippy_boot_2020-clock.log`, `cycle1_klippy.log`, `cycle2_klippy.log` | `cfs` lines from `klippy.log` |

## Power cycles

| # | Time | What the user did | Result |
|---|---|---|---|
| 0 | 2026-12-10 14:00 (printer clock 2020-03-01) | Adapter out, printer off for a few minutes, adapter in, printer on | Re-addressed 6 s after connect (`klippy.log`). The dump chunk was lost to the old date-based retention (fixed in 010af76) |
| 1 | 17:33 | Same as 0 | A2 missed at 17:33:41.357; A1 +0.3 s, answered after 464 ms; A0, answered after 241 ms (3 copies); A2 answered at 17:33:45. State `01 00` |
| 2 | 17:35:57 to 17:36:29 | CFS power brick out for about 30 s, printer running | 6 A2/A1 misses; port reopened twice. At 17:36:29 A1 was answered after 0.97 s, then A0, then A2 again. **State `01 01`**: no function request answered |
| 3 | 17:58:44 | Printer reboot over SSH, CFS stayed on | Control case: the box kept address 01, no A1 answer and no A0 (`readdress_count` 0). Still `01 01` |
| 4–6 | 2026-12-10 23:27, 2026-12-11 10:54, 2026-12-12 18:28 | Full power cycles (printer and CFS) | Each re-addressed 5–6 s after connect, with byte-identical frames. State `01 00`, presence works |

Frames of every re-address, byte for byte the same as `tests/capture_replay.py` `READDRESS`:

```
< f7fe0500a1fefef8                                   A1 broadcast
> f7fe1100a101005c5130031491b0154c30393325           from FE: 01 00 + UID   (cycle 2: 01 01, crc b1)
< f7fe1000a0015c5130031491b0154c303933c1             A0: address 01 + UID
> f7011100a001005c5130031491b0154c30393390  x3       from 01               (cycle 2: 01 01, crc 04)
```

## Findings

Labels: [log] = seen in the capture; [user] = observed at the printer; [inf] = inferred.

1. **Auto re-address works.** [log] It worked in all 6 boots after a box power loss (0, 1, 2 and
   4–6), 5–6 s after the port opened, with no manual step. With an addressed box (3) nothing extra
   is sent. A1 was answered after 0.2 to 1.0 s, so `address_timeout: 1.0` is at the limit: cycle 2
   took 0.965 s. [inf] Raise it to 2.0 s.
2. **The box keeps its connections bank across a power loss.** [log] `08 01` read `08` (spool 4)
   after cycle 0, so the tool change's detect stage still finds the loaded spool.
3. **State byte.** [log] The second data byte of the A1, A0, A2 and A3 replies (`01 <state>` + UID)
   is `00` in every capture except after cycle 2, where it is `01`.
   - [log] In state `01`, A-family frames are answered and function requests are not: `08 00` got
     0 of 335 answers between 17:36 and 23:27, and `04 00 01`, `05`, `0a` and `14` got none either,
     with request status `FF` or `00`.
   - [log] Repeating the stock opening (A0 twice, A3) did not change it, nor did a printer reboot.
     Only a full power cycle (4, 23:27) did.
   - [user] The CFS LEDs blinked red during state `01`.
   - [inf] `01` is a box error flag, raised when the box loses power alone while the printer keeps
     running, with filament loaded in the path. The exact trigger is not known: a CFS-only power loss
     without filament was not tested.
4. **Heartbeat during a power loss.** [log] With the box off, the port is reopened every 3 misses
   (16 s), and the A1 broadcast goes out after each miss. Nothing else is sent.
5. **No RTC.** [log] The K1 booted at 2020-03-01 until NTP synced (cycle 0). Count-based retention
   now keeps such chunks. Two days later the printer held exactly 8 `.gz` chunks
   (2026-12-10_18 to 2026-12-12_12), and the 2026-12-10_12 chunk had been removed in order.

## Later

- 2026-12-13 03:42 [log] (driver dump on the printer): the box, moved from a bench session, was
  plugged into the running printer. The heartbeat re-addressed it (A1/A0) and A2 then answered
  `01 01`; no function request was answered. [user] The box screen showed "No. 0".
- The driver now reports state `01` in the console, sends only A2 while it lasts, fails other
  requests at once with the reason, and reads everything again when the state returns to `00`.

## Open

- Raise `address_timeout` to 2.0 s (finding 1).
- Find what raises and clears state `01`: CFS-only power loss with an empty path, and whether the
  stock host clears it (its startup capture shows `01 00`).
