# Creality CFS: reverse-engineering notes (K1 Max)

Source: printer `K1Max-5D80` (Linux 4.4.94, mips), Klipper under `/usr/share/klipper`.
Copies of the printer files live in a local directory outside the repo (not committed).

## Files on the printer

| Path | Type | Notes |
|---|---|---|
| `klippy/extras/box_wrapper.cpython-38-mipsel-linux-gnu.so` | closed Cython module (2 MB) | Holds the whole tool-change logic (`MultiColorMeterialBoxWrapper`, `BoxAction`, `BoxCfg`, `CutSensor`) |
| `klippy/extras/filament_rack_wrapper...so` | closed Cython | Loaded by stub `filament_rack.py` |
| `klippy/extras/serial_485_wrapper...so` | closed Cython | Loaded by stub `serial_485.py`; RS485 transport |
| `klippy/chelper/filament_change.c` | open C | Colour-based flush volume (`get_flushing_volume`). Not temperature related |
| `klippy/chelper/serial_485_queue.c`, `msgblock_485.c` | open C | RS485 queue and message blocks. Not yet analysed |
| `config/box.cfg` | config | Factory CFS geometry, retract/extrude values |
| `config/gcode_macro.cfg` | config | Factory macros (`PAUSE`, `RESUME`, `LOAD_MATERIAL`, ...) |
| `fw/cfs/cfs0_050_G32-cfs0_000_113.bin` | CFS box firmware | boot `cfs0_050_G32`, app `cfs0_000_113` |

## G-code commands registered by `box_wrapper`

`BOX_CUT_MATERIAL`, `BOX_RETRUDE_MATERIAL(_WITH_TNN)`, `BOX_EXTRUDE_MATERIAL`, `BOX_EXTRUDER_EXTRUDE`,
`BOX_MATERIAL_FLUSH`, `BOX_MATERIAL_CHANGE_FLUSH`, `BOX_GENERATE_FLUSH_ARRAY`, `BOX_GET_FLUSH_LEN`,
`BOX_NOZZLE_CLEAN`, `BOX_MOVE_TO_CUT`, `BOX_FIND_CUT_POS`, `BOX_GO_TO_EXTRUDE_POS`, `BOX_GO_TO_BOX_EXTRUDE_POS`,
`BOX_ERROR_CLEAR`, `BOX_CHECK_MATERIAL_REFILL`, `BOX_SET_PRE_LOADING`, `BOX_GET_RFID`, `BOX_GET_REMAIN_LEN`,
`BOX_GET_BUFFER_STATE`, `BOX_GET_BOX_STATE`, `BOX_GET_FILAMENT_SENSOR_STATE`, `BOX_CUT_HALL_*`,
`BOX_POWER_LOSS_RESTORE`, `BOX_RESUME_EXTRUDE`, `BOX_END`, `BOX_END_PRINT`, `BOX_START_PRINT`, `BOX_ENABLE_CFS_PRINT`.

## Tool-change flow (`cmd_T`, from strings and log messages)

The module prints these steps, in order, in `cmd_T`:
1. restore printer accel, close model fan
2. `extruder_extrude`, `box_extrude_material`
3. `move_to_cut` (cut the filament)
4. `material_change_flush` (purge in prime tower), using `get_flush_len` / `get_flush_temp` / `get_flush_velocity`
5. `z_restore` / `z_down`

Error branches: `retrude_err`, `flush_err`, `cut_err`, `extruder_extrude_err`, `box_extrude_err`.
Retry helpers: `box_extrude_err_retry_process`, `extruder_extrude_err_retry_process`, `retrude_err_retry_process`, `flush_err_retry_process`, `filament_err_retry_process`, `macro_err_retry_process`.

Status: **the order above comes from log/message strings only. Not yet verified against a disassembly.**

## Temperature handling (the PLA -> PETG clog)

Confirmed strings and code:
- `BoxAction.set_cool_temp`, `BoxAction.get_flush_temp`, `BoxAction.get_material_target_temp`, `BoxAction.quickly_wait_heating`.
- Module emits `M104 S%.2f`, `M104 S%d`, `M109 S%.2f`, and the constant `M104 S140`.
- `material database get nozzle temp: %s` and `material database get material name: %s`. Data is in `/usr/data/creality/userdata/box/material_database.json` (not yet copied; the printer stopped answering SSH).
- Factory `PAUSE` macro (`gcode_macro.cfg`) runs `M104 S140` before parking.
- `RESUME` macro (`gcode_macro.cfg`) restores `hotend_temp` with `M109` if the target is higher, otherwise `M104`.

Hypothesis (**not proven**): the factory cools to `S140` (`set_cool_temp`) during the cut/retract stage and only then heats to the flush temperature for the new material. Switching from PLA to PETG at 140 °C leaves the PETG too cold to flow, which causes the clog. The fix in the driver macros: never cool below `max(old target, new target)` during a change.

Material data (`/usr/data/creality/userdata/box/material_database.json`, copied to the local dump directory, `box-data/`), `result.list[].kvParam`:

| Material (name) | `nozzle_temperature` | range low–high | `hot_plate_temp` |
|---|---|---|---|
| Hyper PLA / CR-PLA / Generic PLA | 220 | 190–240 | 50 |
| Hyper PETG / CR-PETG / Generic PETG | 250 | 220–270 | 70 |
| Hyper PETG-CF / PETG-GF | 250 | 240–260 | 70–80 |

The factory cool value 140 is below the working range of both PLA (190) and PETG (220). It is the only fixed cool value the module emits, which supports the clog hypothesis, but the disassembly still needs to confirm that `set_cool_temp` runs before the PETG load.

Still open: exact `set_cool_temp` logic, and whether `get_flush_temp` reads `nozzle_temperature` from this database.

## Config values (`box.cfg`) for the change

- Cut: `cut_pos_x 38/48.0/223.8`, `cut_pos_y 306.0/302`, `cut_pos_offset 1.3`, `cut_velocity 7000`
- Retract: `Tn_retrude -20.00/-60`, `Tn_retrude_velocity 5000/360`, `retrude_position_x/y 38.0/100`
- Extrude: `Tn_extrude 140`, `Tn_extrude_velocity 360`, `Tn_extrude_temp 220`, `extrude_pos_x/y 186.5/307.5`
- Buffer: `buffer_empty_len 10.00`, `tn_line_len 40.00`, `box_extrude_retry_num 5`
- Cleaning: `clean_*` positions, `box_need_clean_length 140`, `clean_velocity 6000`
- `switch_pin nozzle_mcu:PA8`, `filament_sensor filament_sensor_2`

## Still open

1. ~~Copy `material_database.json` and `tn_data.json`~~ Done after the printer came back online.
2. Disassemble `box_wrapper` to confirm the `cmd_T` order and `set_cool_temp` logic. radare2 6.1.8 is installed through `nix profile`. The module is stripped (no `cmd_T` symbols), and `box.py` on the printer is only a four-line loader, so the logic is only in the `.so`.

   Progress so far:
   - The Cython string-table entry for `"M104 S140"` (length 10) is at vaddr `0x1fc384`. Its `s` is `0x1e7ca4`, and its `p` is the global slot `0x20aa48`.
   - `axt` finds nothing, because MIPS loads globals as `lui` plus a signed offset, or through a base register. The slot is read as `lw a2, -0x55b8(s0)` at `0x7aa70` and `lw a1, -0x55b8(s0)` at `0x7ab3c`. Both are inside one large function and are passed to indirect calls.
   - The full `.text` disassembly (470k instructions) is at `/tmp/cfs-re/text.asm` (scratch, not in the repo).
   - Function bounds: the prologue `addiu sp, sp, -0x50` at `0x7a4dc` starts the enclosing function. The next prologue is at `0x7b1f0`. That range is one large generated body, roughly 830 instructions, with about 150 indirect calls (`jalr t9`). Almost all of them load their target from a GOT slot (`lw t9, -0x7fbc(gp)` etc.), so a static disassembly can't tell which Python API each one reaches. `M104 S140` is used in that body with indirect calls on either side.
   - `afl`/`aaa` in radare2 finds only 215 functions and none in this range, so the body is not split into functions automatically.
   - Not resolved: which API each indirect call reaches. The indirect targets are loaded through `gp`-relative GOT entries, and the r2 import table lists Python C API names (`PyObject_Call`, `PyObject_CallFunctionObjArgs`, ...). Mapping each call to its import is the next step.
   - If that stays slow, Ghidra's MIPS decompiler should recover this function more quickly.
3. Decode the RS485 framing in `serial_485_wrapper` and `serial_485_queue.c`, then compare with `dumps/filament_change_log_single_cfs.txt`.

## RS485 protocol (from `dumps/filament_change_log_single_cfs.txt`)

Verified: all 545 frames parse, and the CRC matches on every frame.

Frame: `F7 | addr | len | status | fn | data... | crc8`
- `len = 3 + len(data)`. It counts status, fn and crc.
- `crc8` (poly 0x07, init 0) covers `len .. data`, not the header `F7`/`addr`.
- Requests (printer to CFS) carry status `FF`. Replies carry status `00`.

Command table, with confidence:

| fn | Request data | Reply data | Meaning (confidence) |
|---|---|---|---|
| 0x03 | none | none | Not seen in this capture |
| 0x04 | `00 01`, `08 00` | none, or 3 bytes | Box mode: `00 01` = IDLE, `<mask> 00` = PRINT for that slot. Corrected 2026-12-10, see the addendum below (was "select spool") |
| 0x05 | none | `00` | Buffer state: 0 middle, 1 full, 2 empty. Corrected 2026-12-10 (was "unknown status read") |
| 0x08 | `01`, `00` | `0f`, `00` | Filament presence bitmask, `0f` = slots 0-3 (medium). Upstream: data `00` = MATERIAL bank, `01` = CONNECTIONS bank |
| 0x0a | none | `1a 1c 00 02`, `1a 1c 00 04`, `18 1e 00 00` | **[log] byte 0 = box temperature in C, byte 1 = relative humidity in %**: `1a 1c` = 26 C / 28 % against the box screen (2026-12-12 22:08, [user]); all captures read 24-28 C and 20-30 %. [log] byte 3 bit `04` is set whenever the reply status is an error (`08 0b 0c 51`); the reply status itself is the box's latched error (`0C` after a failed load, `13` after a failed rewind). [inf] byte 2 is a slot mask (`01`-`10` seen during feeds and rewinds). Status `30` replies carry `00 01 00 00` / `00 02 00 00`, not these fields. Read by the driver every `box_info_interval` (`CFS_BOX_INFO`) |
| 0x0d | `0f 01` | none | Pre-loading `[mask, action]`, action CLOSE 0 / OPEN 1 / RUN 2 / TIGHT 3. Corrected 2026-12-10 (was "unknown") |
| 0x0f | `01`, `00` | none | Tighten-up enable. Corrected 2026-12-10 (was "buffer state") |
| 0x10 | `08 <sub> 00` | `00` or float32 BE | Feed / measure. Sub 00 = start, 04 and 06 = no reply, 05 = read length float |
| 0x11 | `08 00`, `08 01` | none | Rewind (medium) |
| 0x14 | none | ASCII | Serial number |
| 0xa1 | `fe fe` | none | Broadcast poll |
| 0xa2 | none | ASCII-like ID | Online check |

Float replies to sub 05 (BE float32): `c3fa3c4a` (-500.47), `c44622d6` (792.7), `c489a7cd` (1101.4), `c4a71c25` (1352.2). They grow in magnitude during one feed, so they look like the fed-length counter (mm).

**Measuring wheel** (`dumps/capture-2026-12-13-bench-measuring-wheel/`, Cube capture 2026-12-08):
- [log] `0E 01` (BE float32) is the same reading as sub 05: on the bench both read 520.60; in the Cube capture the stock `0E` reads continue from the last sub 05 of the slot 4 load (-2354.6, then -2439.2 and -2588.5 while printing, 21:34:51 and 21:35:15).
- [log] Stock reads `0E` in pairs about 24 s apart while printing (28 reads in the Cube print).
- [log] One reading for all slot masks; forward counts down, rewind counts up; 0 after a box power-on.
- [user] 1057 units moved a little over 101 cm of filament on the bench: about 0.96 mm per unit (one point).
- [log] Inserting filament starts a self-load of about 1275 units and back to where the connections bank clears. From that parked position a host feed is answered only after 4.4 s and ignores an early stop (1057 units for a 200 request).
- The driver uses this for `CFS_USAGE` (net mm per slot, g from `filament_density`).

**Spool tags** (`dumps/capture-2026-12-13-bench-rfid/`): `02 <slot mask>` answers `<A-D>:<text>;` per slot, `03 <mask>` one byte per slot. Details, the tag layout and labels in `docs/spool-tags.md`.

Not in this capture: any cut command, any runout event, any explicit active-spool query. Cutting appears to be printer-side: `box.cfg` has `cut_pos_x/y` and `CutSensor`/`cut_hall` in the module, so the toolhead moves onto the cutter.

Gap: the capture has no labels. Each operation needs its own labelled capture, to confirm the meanings above.

## Addendum (2026-12-09): slot byte is a bitmask

Feed (`0x10`) and rewind (`0x11`) take a slot mask, not a 0-based index: `01`, `02`, `04`, `08` for
slots 1 to 4. The Cube capture shows `T1D` as `08`. The driver sends `1 << (SPOOL-1)`.
Feed sequence: start `10 <mask> 00 00`, poll `10 <mask> 05 00`, stop `10 <mask> 06 00`.
See `docs/session-findings-2026-12-09.md`.


## Addendum (2026-12-09): feed timing and sequence from the factory capture

Source: `dumps/capture-2026-12-08-spool1-extrude3x/frames_decoded.txt`, feeds at 20:47:28 and 20:49:40.
Labels: **[log]** seen in capture, **[inf]** inferred.

- **[log] Start reply is slow.** `10 01 00 00` at 20:47:28.145 was answered at 20:47:32.637 (4.5 s).
  The second feed at 20:49:40.286 was answered at 20:49:44.700 (4.4 s). The driver waited 3 s and
  timed out on 2026-12-09. Driver now waits `feed_start_timeout` (6 s).
- **[log] Sub 04 follows the start.** After the start reply the factory sends `10 01 04 00` (reply
  status 00, no data), then polls `10 01 05 00` about every 2 s.
- **[log] Non-zero status ends motion.** The poll reply `01 0c 10 <float>` (status 0x0C, length still
  changing) appears at 20:47:46.180 and 20:49:58.214. The factory then sends `10 01 04 00`, then
  `10 01 06 00`. Both return an empty reply (status 00).
- **[log] 0x0C at a flat length too.** `21:38:30` and `21:38:38` in the stall capture show status 0x0C
  with the length flat. The stop sequence is the same.
- **[inf] Meaning of 0x0C.** Box-side stop. Not yet known whether it means success (filament reached
  the target) or a fault. The driver still treats it as an error until a physical test shows which.
- **[log] Rewind status 0x19.** `01 19 11` at 21:37:14 (rewind, no data). Not yet explained.

## Buffer latch, rewind refusals and spool 1 re-insert (2026-12-10)

Capture: `/root/cfs-capture/rewind-20261210.txt` (+ `.bin`), markers included; now in `dumps/capture-2026-12-10-night-rewind-readdress/`. Labels: [log] from the capture, [user] from observation at the printer, [inf] inference.

**Buffer held.**
- [log] State reply `0a` byte 3 = `04` (buffer bit) with status `0x13` or `0x19`, from 00:14 onward. The buffer cleared (`00 00`, status `00`) at 00:21 and came back (`04`) after one rewind attempt.
- [log] Rewind op 0 `11 01 00` (slot mask 01): reply `0x13` after 5.2 s at 00:21, then `0x03` on later tries. The box refuses while byte 3 is `04`.
- [user] Manual tensioner release and hand-rewinding a few rounds did not clear the buffer bit (00:25, reply `0x03`, byte 3 still `04`).
- [user] A physical pull from the downstream side is not an option (about 200 m of filament).

**Spool 1 removed and re-inserted.**
- [log] Presence `0x08` with payload `00` reply `0D` (slots 1, 3, 4) after the spool was removed. Slot 2 is empty, which matches the LEDs.
- [user] Spool 1 LED blinks red. The box shows the slot as present while the spool is out.
- [user] After inserting filament into slot 1 at 00:33, nothing happened: no feed, no LED change, presence still `0D`, state still `04`.
- [inf] The box keeps its own state for slot 1 and the buffer and does not re-read the slot on insert. Re-reading is not something the driver can trigger.

**Driver issue found.** `CFS_RUNOUT_STATUS` sends no payload to fn `0x08`, so the box answers status `01`. `CFS_FILAMENT_STATUS` sends payload `00` and is correct. Fix the runout command or remove it. **Fixed (2026-12-10):** `CFS_RUNOUT_STATUS` now sends bank `00` (test `test_runout_status_sends_bank_byte`, frames from `dumps/capture-2026-12-10-night-rewind-readdress/`).

**Vendor behaviour.** [user] The box does not respond to a spool insert while the buffer is held, and gives no way to clear it from the host that we have found. This is recorded as a vendor-side limitation of the CFS firmware, not a fault in the driver. It must be checked again after any firmware change.

## Addendum (2026-12-10): codes corrected after the comparison with k1c-cfs-klipper

Source: `tomaspakosta/k1c-cfs-klipper` (`docs/PROTOCOL.md`, `klipper_extra/creality_cfs.py`), checked
against `dumps/capture-2026-12-08-cube-orca-t-sequence/frames_decoded.txt`. Full comparison in
`docs/comparison-k1c-cfs-klipper.md`. Labels: **[log]** seen in our capture, **[up]** upstream
meaning (live or decompiled there, not tested here), **[inf]** inferred.

- **[log] 0x04 `00 01` before every rewind and every retry**, 50 times in the Cube capture. **[log]**
  `04 08 00` at 21:34:47 right after the slot 4 load ended (`10 08 06 00`, then `05` read `00`).
  **[up]** SET_BOX_MODE: `[00 01]` = IDLE for all slots, `[mask 00]` = PRINT for one slot. Upstream
  needed the PRINT frame before slot switching worked, and uses IDLE to clear a latched
  EXTRUDE_ERR8 and the red LED. The driver used `0x03` for this (unverified). Now `0x04`.
- **[log] 0x05, no data**, replies `00`, `01`, `02`. **[up]** buffer state 0 middle, 1 full, 2 empty.
  The driver used `0x0F` and got status 01 live; **[up]** 01 is PARAMS_ERR, because 0x0F wants a byte.
- **[log] 0x0F `01` / `00`.** **[up]** TIGHTEN_UP_ENABLE.
- **[log] 0x0D `0F 01`** once at startup. **[up]** SET_PRE_LOADING `[mask, action]`: `0F 01` = OPEN for
  all four slots. The macro `CFS_AUTO_REFILL_ON` sent this frame under a guessed name.
- **[log] 0xA2 is sent with status `00`**, not `FF`: `f7010300a2da` (2386 times). The A0 to A3 family
  uses status 00 (A0 and A1 go to `FE`). The driver sent `FF` and the box still answered. Default is
  now `00` (`online_check_status`).
- **[log] `11 00 00`** at 21:33:37 (reply status 00 after 0.46 s). **[up]** retrude check-in with no slot
  ("trigger BUFFER"); upstream sends it before each pull step of the unload.
- **[log] Stock retries a 0x0C poll.** At 21:38:30 the reply has status 0x0C with a flat length. Stock
  sends `10 02 04 00` again at 21:38:36 and keeps polling; the second 0x0C at 21:38:38 is followed by
  `04 00 01`, rewind `11 02 01` and a fresh feed start. The driver still stops at the first 0x0C.
- **[log] Feed start can be refused.** 21:40:05 `01 09 10 04` and 21:40:29 `01 08 10 04` (status 0x09
  and 0x08, data `04`). Stock answered with `04 00 01` and a rewind.
- **[up] Status names** (codes seen live there): 01 PARAMS_ERR, 02 CRC_ERR, 03 STATE_ERR, 04 LENGTH_ERR,
  08 EXTRUDE_ERR4, 0C EXTRUDE_ERR8, 0D EXTRUDE_ERR10, 13 RETRUDE_ERR2, 1A RETRUDE_ERR7, 30 UPDATE_STATE.
  **[inf]** 09 = EXTRUDE_ERR5 and 19 = RETRUDE_ERR6 from the numbering. In the driver as `STATUS_NAMES`.
- **[up] Not in our captures:** 0x07 connection motor `[0 stop | 1 extrude | 2 retrude]`, 0x15 hardware
  status, 0x03 remaining length `[slot]`, 0x02 RFID `[slot index]` (indexing unresolved upstream).
- **[log] Address table.** Stock sends `A3` to addresses 01, 02 and 03 at startup, and `A0` to `FE` with
  the box UID. Multi-box addressing exists, but this driver talks to one address.

## Addendum (2026-12-10): live feed and rewind with this driver

Evidence: `dumps/capture-2026-12-10-feed-spools-2-4/` and `dumps/capture-2026-12-10-night-rewind-readdress/`.

- [log] The feed stop `10 <m> 06 00` gets a reply `f701030010cd` (status 00, no data), here and in
  the stock capture (21:34:39.924). The earlier note "no reply" was wrong.
- [log] The box does not answer A2 while the host polls a feed (three misses in a row at 02:28).
- [log] `08 01` (connections bank) reads the slot mask after a load and `00` after a rewind.
  [inf] It shows which slot's filament is in the shared path.
- [log] `08` with no data byte replies PARAMS_ERR (`0x01`).
- [log] Rewind op 1 replies after 17.3 to 24.9 s. The box ends it without a host stop.
- [log] After a CFS power reset the box no longer answers at address 01. It answers the A1
  broadcast, and the stock A0 frame gives it address 01 again.
- [log] Addressing frames:
  - A1 `f7fe0500a1fefef8` (to `FE`, data `fe fe`). The stock host sends it about every 4 s; an
    addressed box never answers it (2388 sent, 0 replies, 2026-12-08). An unaddressed box answers
    from `FE` after 0.535 s: `f7fe1100a1` + `01 00` + UID `5c5130031491b0154c303933`.
  - A0 `f7fe1000a0` + `<addr>` + UID assigns the address. The reply comes from `<addr>`, three copies
    within 2 ms.
  - A2 and A3 replies carry the same `01 00` + UID. [inf] The meaning of `01 00` is unknown.
  - The driver re-addresses on a missed heartbeat (`auto_address`, `CFS_ADDRESS`).
- [log] `0x0A` replies carry status `0x13` after a failed rewind until the power reset
  (`1b1b0000` before the failure, `1b18 0004` after it). Field meanings still unknown.
