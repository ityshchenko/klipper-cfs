# 2026-12-13: spool tag scan on the printer

The driver's own `debug_dump` on the K1 Max (commit aadba4a), after a full power cycle of the
printer and the CFS. All four slots hold spools with tags: slots 1–3 written with a Flipper Zero,
slot 4 a Creality spool [user]. Heaters off, no head motion.

Files:
- `cfs_dump_window.txt`: the dump lines from 03:49:25 to 03:58:35 (md5 `8c994c41…`, the same on
  the printer when copied);
- `frames_decoded.txt`: `tools/decode_capture.py --marks`, all frames `ok`.

Labels: [log] seen in this capture, [user] done or seen by the user, [inf] inferred.

## Findings

1. [log] After the power cycle every slot reads `unknown` (`02 0f`, 03:49 to 03:56).
2. [log] `CFS_SET_PRE_LOADING ACTION=OPEN SPOOL=2` sent `0d 02 01`, answered at once (`00`). Slot 2
   stayed `unknown` for 2 minutes. [user] Nothing moved.
3. [user] `CFS_SET_PRE_LOADING ACTION=RUN SPOOL=n` for slots 2, 3, 4 and 1. [log] `0d <mask> 02`,
   answered with `00` after 16.4 s (slot 2, 03:57:00.567 to 03:57:17.010), 19.2 s (slot 3), 17.3 s
   (slot 4) and 18.1 s (slot 1). The next `02` read has the tag.
4. [log] Tags:
   - slot 1 `AB1240000A21000030FFFF000082874308000000`;
   - slot 2 `AB1240000A21000030FFA5000082212772000000`;
   - slot 3 `AB1240000A21000030706E6A0330265907000000`;
   - slot 4 `AB1240276A21010010FFFFFF0247727882000000` (Creality vendor `0276`, Hyper PLA `01001`,
     750 g).
5. [log] `03 0f` after the slot 2 scan: `64 05 64 64`; after all four: `12 05 3d 3f`.
6. [log] The wheel read −0.01 before and +11.68 after the slot 3/4/1 scans, and box info byte 2
   read `02` after slot 2 and `01` after slot 1. [inf] The spool turns in place; the byte is the
   last slot the box worked on.
7. [log] Earlier in this dump (03:38 to 03:45): the box answered nothing, then state `01 01` after
   being plugged into the running printer; see `dumps/capture-2026-12-10-power-loss-readdress/`.
