# 2026-12-13: spool tags on the bench

The CFS on its own, RS485 adapter on the host, no Klipper. Frames sent with `tools/cfs_bench.py`
and two watcher scripts (02/08/0E/03 polls). Slot 1: a spool with two tags written with a Flipper
Zero, meant as CR-PETG Yellow 250 g [user]. Slots 2–4: spools without tags. The box was addressed
before this capture (no power cycle since the wheel session).

Files:
- `cap_bench.txt`: raw chunks and marks (proxy format);
- `frames_decoded.txt`: `tools/decode_capture.py --marks cap_bench.txt`, all frames `ok`.

Labels: [log] seen in this capture, [user] done or said by the user, [inf] inferred.

## Findings

1. [log] `02` with no data: status `01 PARAMS_ERR`. `02 00`: status `00`, no data. `02 01`:
   `A:unknown;`, `02 02` / `04` / `08`: `B:` / `C:` / `D:unknown;`, `02 0f`: all four in order
   (03:01:12 to 03:01:28). So the data byte is a slot mask.
2. [log] `03 <mask>`: one byte per slot, `ff` for the slots not asked; `0x64` for every slot then.
3. [log] Polling `02 0f` for 20 s changed nothing (03:02:06).
4. [user] Slot 1 filament pulled out and pushed back in, then the spool turned by hand.
   [log] `A:none;` with presence `0e` and `03` = `00` (03:03:07); `A:busy;` with `03` = `ff` from
   03:03:20, while the box self-loaded (wheel 549 → 40 → 549, connections flickering, then `01`);
   at 03:03:40, right after the self-load, `A:AB1240000A21000030FFFF000082874308000000;` and `03`
   = `0f`.
5. [log] Turning the spool afterwards changed nothing; the same text and `0f 64 64 64` at 03:07:28.
6. [inf] Tag fields and the material ID lookup: `docs/spool-tags.md`. The ID is `00003` (Generic
   PETG in the printer's database), not CR-PETG `06001`; colour `#FFFF00` and 82 m (250 g) match.
