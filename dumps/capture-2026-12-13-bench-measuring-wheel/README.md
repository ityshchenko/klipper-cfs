# 2026-12-13: measuring wheel on the bench

The CFS on its own, RS485 adapter on the host (`/dev/cu.usbserial-210`, macOS), no Klipper.
Frames sent with `tools/cfs_bench.py`, which logs every chunk in the capture proxy format.
Box UID `5c5130031491b0154c303933` (the test box). Slot 1 had its endstop cleared before the
session. The box outlet went through the buffer at first; after a jam the tube was cut to about
40 cm and left open.

Files:
- `cap_bench.txt`: raw chunks and marks;
- `frames_decoded.txt`: `tools/decode_capture.py --marks cap_bench.txt` (all frames `ok`).

Labels: [log] seen in this capture, [user] measured or seen by the user, [inf] inferred.

## Findings

1. [log] After a box power-on the box answers only the A1 broadcast. A0 with the UID gives it
   address 01, as in `dumps/capture-2026-12-10-power-loss-readdress/` (02:10:45, 02:24:2x).
2. [log] The sub 05 counter (`10 <mask> 05 00`) is big-endian float32, like the driver decodes it.
   It reads the same value for masks 01, 02, 04 and 08 (02:11), and about 0 after a box power-on
   (02:11, 02:24). [inf] One shared wheel, not one per slot; the count is lost on power loss.
3. [log] Signs: forward (towards the outlet) counts **down**, rewind counts **up**.
4. [log] Inserting filament makes the box load by itself: presence `08 00` goes to `01`, the
   connections bank `08 01` flickers `00`/`01` for about 7 s, then the box feeds about 1275 units
   at about 105 units/s and pulls back to where `08 01` drops to `00` (02:32:17 to 02:32:50, with
   a spool; the same out-and-back at 02:26 with a loose piece). With the outlet through the buffer
   and no tube out of it, the first load jammed at about 1018 units (02:13:43 to 02:13:58).
5. [log] A feed start sent while that self-load runs is refused with status `03 STATE_ERR`
   (02:26:23).
6. [log] **Feed from the parked position:** after `10 01 00 00` the box sent no reply for 4.4 s,
   then the start reply and three queued poll replies together; the counter had already moved
   about 490 units. The stop `10 01 06 00`, sent at about 493 units, got no reply, and the box
   kept going to 1057 units in total (02:36:09 to 02:36:19). [inf] From park the box runs a load
   segment of its own that the host cannot cut short.
7. [user] **Those 1057 units moved a little more than 101 cm of filament: about 0.96 mm per unit.**
   One point, measured on the bench at the cut tube end.
8. [log] Rewind `04 00 01` then `11 01 01` from 1057 units out: reply after 12.0 s, counter back
   1087 units (about 90 units/s), `08 01` reads `00`. The earlier rewind of the loose piece
   ended after 8.3 s (02:24). [inf] The park point is where the path sensor clears, not a fixed
   counter value (492 once, 520 after this rewind).
9. [log] Box info `0A` reply status: `0D EXTRUDE_ERR10` after the stop in 6 (with byte 3 bit `04`),
   `30` with data `03 00 00 00` after the self-load and after 6. IDLE `04 00 01` clears both
   (02:30, the rewind at 02:37). The stop reply in the loose-piece run was status `0D`.
10. [log] `0E 01` reads the same value as the feed poll: 520.60 for both at 02:43:34 (idle,
    after the rewind). [log] Stock Cube capture: the `0E` reads during the print continue from the
    last feed poll. The driver's usage counter (`CFS_USAGE`) is built on this.

## Not resolved

- The exact length in 7 (only "a little over 101 cm"), and a second point to check linearity.
- Whether the feed speed or the load-segment length depends on the slot or on the tube length.
