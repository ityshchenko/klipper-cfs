# Comparison with tomaspakosta/k1c-cfs-klipper (2026-12-10)

Upstream: <https://github.com/tomaspakosta/k1c-cfs-klipper>, GPL-3.0 like this repo. K1C (board
`CR4CU220812S12`), box on `/dev/ttyUSB0` through a CH340. The author stopped on 2026-08-19 and
removed the CFS from their printer. Every macro there is a `*_draft.cfg`. The non-blocking
transport exists only in the closed PR #1 (Riccorbypro, K1 Max). Upstream's test vectors cite
this repo's captures.

Labels: **[log]** seen in our captures (`dumps/`), **[up-live]** seen live upstream, **[up-dec]**
from decompiled firmware upstream, **[inf]** inferred, not tested anywhere.

## 1. Protocol: where the two disagree

Our captures decide each row (grep of `dumps/*/frames_decoded.txt`).

| What | This driver before | Upstream | Our captures | Now |
|---|---|---|---|---|
| Box mode | `0x03 [mask 00]`, guessed | `0x04` SET_BOX_MODE `[00 01]` IDLE, `[mask 00]` PRINT [up-live] | `04 00 01` 50×, `04 01 00`, `04 02 00`, `04 04 00`, `04 08 00` [log] | `0x04`, `CFS_SET_PRINT_MODE MODE=PRINT\|IDLE` |
| Buffer state | `0x0F`, live reply status 01 | `0x05`, no data, `data[0]` 0/1/2 | `f70103ff0571` 18× [log] | `0x05` |
| Tighten | not known | `0x0F [01\|00]` [up-live] | `0f 01`, `0f 00` [log] | `CFS_TIGHTEN ENABLE=` |
| Pre-loading | `0x40`, guessed | `0x0D [mask, action]` [up-dec] | `0d 0f 01` at startup [log] | `0x0D` |
| A2 status byte | `FF` | `00` | `f7010300a2da` 2386× [log] | `online_check_status: 0` |
| Reply status names | hex only | table of codes seen live | 08, 09, 0C, 19 [log] | `STATUS_NAMES` in the driver |
| Feed stage 06 | sent as the "stop" after 04 | stage 06 = handoff after the toolhead takes over; 07 `[s 07 03]` = retry [up-dec] | after a good load: `10 08 06 00` with no 04 before it [log] | unchanged; see section 4 |

Upstream fields that our captures cannot check: 0x07 connection motor, 0x03 remaining length,
0x15 hardware status, 0x02 RFID indexing, 0x31 move distance. Upstream also got PARAMS_ERR for the
2-byte 0x31 form, so the payload is unresolved there too.

## 2. Problems upstream hit that we have not hit (yet)

| # | Problem | Upstream fix | Status here |
|---|---|---|---|
| 1 | EXTRUDE_ERR8 and red LED stay latched after a load | box mode IDLE `04 00 01` | `CFS_CLEAR_BOX_ERROR`, called from `CFS_CLEAR_ERROR`. May explain our open "red LED cause" |
| 2 | Slot switching failed until the loaded slot was set to PRINT | `04 <mask> 00` after the load | sent by `_CFS_CHANGE_STEP` once the extruder sensor triggers. Matches the stock order [log] |
| 3 | Box keeps its address across power cycles and stops answering the broadcast | try `A2` at `box_addr` first, then broadcast | we only use `A2` at `default_addr`, so we never needed the broadcast. Do not add address assignment without a capture |
| 4 | Unload jams without tip forming (one slot needed the idler lever released) | cut, then `TIP_FORM_STEPS`, then `11 00 00` before each -15 mm pull | `CFS_TIP_FORM`, off by default (`CFS_CHANGE_PARAMS.tip_form`). Check-ins not added |
| 5 | Box goes silent after a jam (loose filament in the feed gear) | re-seat the filament, rediscover; sometimes power-cycle box and adapter together | heartbeat reopens the port after 3 misses; nothing else to do in software |
| 6 | Blocking serial read stalled the reactor and caused a false `verify_heater` shutdown | `reactor.pause` in place of `time.sleep` (reads stayed blocking) | reply waits now yield to the reactor (`rx_poll_interval`). Our rewind waits up to 30 s, so we had the same risk |
| 7 | Replies queued by the box arrive together with the next reply | PR #1 stream parser | `split_frames`, frames matched by addr and fn |
| 8 | Jinja `{# #}` comments break, because Klipper strips `#` first | `test_macro_syntax.py` | `tests/test_macro_syntax.py` |
| 9 | A sensor check right after a move reads stale state, because Klipper renders the whole macro first | split into a second macro | we use separate stage macros (`_CFS_CHANGE_STEP`), run in order by `CFS_CHANGE_SPOOL` |
| 10 | Flush length | `nozzle_volume/2.4 + 5/12·volume`, max 600 mm | `CFS_FLUSH` (same formula, written as `(nozzle_volume + volume)/2.4`) |

## 3. What we keep from this repo instead

- **Transport.** Reader thread, CRC check on every reply, timeouts per command. Upstream main has a
  blocking `_send` with no RX CRC and positional parsing.
- **Feed loop.** `run_feed` stops on a flat length, a status or a timeout. Upstream polls a fixed 20
  times and does not use the length.
- **Cut.** Taught positions, a cutter endstop check (`CFS_CHECK_CUTTER`), and a refusal to cut
  before it passes. Upstream cuts blind at fixed coordinates.
- **Evidence.** Byte-level captures with labelled facts. Upstream cites a private research log.

## 4. Not done, and why

- **Measuring-wheel handoff** (upstream `_extrude_material_handoff`, [up-dec], not verified live
  there). Steps: `G0 E10 F35`, stage 06, then up to 6 times `G0 E9 F12000` and read buffer (0x05)
  and wheel (0x0E). Success is buffer not full and wheel moved at least 9 mm. Otherwise IDLE,
  `G0 E5 F10`, stage 07 `[s 07 03]`, with a rewind check-in and a 50 mm `MOVE_DISTANCE` as the last
  fallback. This could be the first-load stop condition, but it mixes extruder moves with box
  replies and has two guessed bytes (stage-7 amount 02 or 03, MOVE_DISTANCE payload). It needs a
  capture of the stock first load before porting.
- **0x0C retry.** Stock resends sub 04 after the first 0x0C and polls again [log]. The driver still
  stops at the first 0x0C. Change it only after a test shows the box recovers.
- **Multi-box** (A0 set address, A1 broadcast, A3 table). Only one box here; upstream assigns only
  the first responder.
- **RFID decoding.** Upstream reads ASCII such as `A:none;` but the slot index is unresolved.
- **Upstream `CFS_EXTRUDE` order** (pre-loading CLOSE, IDLE, connection motor 01, tighten 01,
  feed 00/04/05, handoff, PRINT, tighten 00, connection motor 00, IDLE). Our captures show no 0x07
  frames, so the stock K1 Max order differs. Follow the captures.

## 5. Upstream code map (for later reading)

- `cfs_protocol.py`: FN table, `crc8`, `build_frame`, sync `CFSClient`.
- `klipper_extra/creality_cfs.py`: `_send` (blocking), `_discover_and_address`,
  `_extrude_material_handoff`, `TIP_FORM_STEPS` and the retrude, `cmd_CFS_EXTRUDE`.
- `macros/toolchange_draft.cfg`, `cut_macro_draft.cfg`, `flush_draft.cfg`, `tool_aliases_draft.cfg`.
- `docs/PROTOCOL.md` (bytes and status codes), `docs/TOOLCHANGE_TEST_PLAN.md`. The plan notes that
  stock retries the retrude up to 2 times and the whole sequence up to 4 times, with a 2 s pause.
