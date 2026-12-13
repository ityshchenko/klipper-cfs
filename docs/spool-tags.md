# Spool tags (RFID/NFC)

The CFS reads the tag on a spool itself, and the host asks for the result. The driver turns it into
material, colour and length, and keeps track of how much filament is left on each tagged spool.
Evidence: `dumps/capture-2026-12-13-bench-rfid/` (bench, the box on its own). Slot 1 held a spool
with two tags written with a Flipper Zero; slots 2–4 had spools with no tags.

Labels: [log] seen in a capture, [str] from the strings of the closed `box_wrapper`, [user] said or
seen by the user, [inf] inferred.

## Protocol

| Request | Reply | Seen |
|---|---|---|
| `02 <slot mask>` | ASCII `<A-D>:<text>;` for each slot in the mask (`0f` gives all four, in order) | [log] |
| `02` with no data | status `01 PARAMS_ERR` | [log] |
| `02 00` | status `00`, no data | [log] |
| `03 <slot mask>` | 4 bytes, one per slot; `ff` for slots not asked | [log] |

**`<text>` in the `02` reply:**

| Text | When |
|---|---|
| `unknown` | [log] the box has not scanned (seen after a power-on, for every slot) |
| `none` | [log] slot 1 with its filament pulled out |
| `busy` | [log] re-inserted, during the box's self-load (about 20 s) |
| the tag, 40 characters | [log] once the self-load ended (03:03:40) |

**What makes the box read a tag:**
- [log] Its self-load after a spool is inserted (bench). Turning the spool by hand later changed
  nothing.
- [log] **`0D <mask> 02`** (pre-loading "RUN" upstream, "re-arm" at gitstonelabs): the box turns the
  spool and reads the tag, and answers only when done, after 16.4–19.2 s per slot (printer,
  `dumps/capture-2026-12-13-printer-rfid-scan/`). The wheel moved only +11.7 units over three slots, and nothing went into the tubes
  [user]. This is `CFS_RFID_SCAN`.
- [log] `0D 02 01` (stock sends `0D 0F 01` at startup) was answered at once, moved nothing and read
  no tag over 2 minutes.
- [log] After a power-on every slot reads `unknown` until one of the above.

The upstream project saw `A:none;` for a spool without a chip.

[str] `box_wrapper` has `communication_get_rfid`, `rfid_check`,
`box_start_get_rfid_and_remain_len`, and the errors "left rfid card error" and "right rfid card
error". So each slot reads two tag positions, which fits two tags on one spool.

**`03`:**
- [log] It read `0x64` (100) with no tag, `00` with the filament out, and `ff` while busy.
- [log] It read `0x0f` (15) once the tag was read.
- [log] On the printer it changed during each scan: slot 2 from `64` to `05`; after all four scans
  18, 5, 61 and 63 (tags: 250 g, 250 g, 1 kg, 750 g).
- [inf] It may be the box's own estimate of what is left, measured while it turns the spool (for
  example from the spool diameter). The meaning is open. The driver shows it as `box_remain` and
  does not use it.

## Tag layout

The tag read from slot 1 was `AB1240000A21000030FFFF000082874308000000` [log]. The field widths
below are the ones the community tag tools use [inf]:

| Characters | Field | Value here |
|---|---|---|
| 1–5 | date | `AB124` |
| 6–9 | vendor | `0000`. [inf] Creality's own tags use `0276` |
| 10–11 | batch | `A2` |
| 12–17 | `1` + material ID | `00003`: **Generic PETG** in the printer's `material_database.json`. CR-PETG would be `06001` |
| 18–24 | `0` + RGB colour | `#FFFF00` (yellow) |
| 25–28 | length in m | `0082` = 82 m, the 250 g code (1 kg is `0330`) |
| 29–34 | serial | `874308` |
| 35–40 | reserved | `000000` |

[log] The printer read four tags on 2026-12-13. Slot 4 is a genuine Creality tag:
`AB1240276A21010010FFFFFF0247727882000000`, vendor `0276`, ID `01001` = Hyper PLA, white, `0247` =
750 g. The same field positions decode it, which supports the layout. Slots 1–3 (Flipper-written)
are Generic PETG, `#FFFF00` 82 m, `#FFA500` 82 m and `#706E6A` 330 m.

[user] The label was meant to say CR-PETG Yellow 250 g. Colour and weight match. The material ID is
the generic PETG one: the Flipper tool probably wrote it, or uses another ID list.

## What the driver does

The options are in `config/creality_cfs.cfg`; status fields are in `printer.creality_cfs`.

- **Reading:** the heartbeat sends `02 0f` every `rfid_interval` (10 s). When a slot's text changes,
  it also reads `03 0f`. A new tag, or a slot going to `none`, is written to the console and
  `klippy.log`, for example:

  ```
  cfs: slot 1: Generic Generic PETG (PETG) #FFFF00, 82 m on the tag, 82.0 m left, 220-270 C
  ```
- **Material lookup:** names, type, temperatures and density come from the printer's
  `material_database.json` (`material_database`). The driver loads the file once, when the first
  tag is seen, and keeps only those fields: about 35 KiB, with a 1.5 MiB peak while loading.
  Without the file, the name shows as `id 00003`.
- **Weight:** a tagged slot uses the database density for `CFS_USAGE` grams, not
  `filament_density`.
- **At startup:** `CFS_RFID_PARAMS` `variable_scan_on_start: 1` (in `config/cfs_macros.cfg`) runs
  `CFS_RFID_SCAN` 20 s after Klipper starts, if the box is in state `00` and no print is running.
  It is off by default, because it turns the spools with nobody at the printer.
- **Remaining filament:** kept on the host, per tag text. The tags are never written.
  - Remaining = the tag's length minus the wheel usage of that slot (`docs/measuring-wheel.md`).
  - It is saved to `spool_file` (default `cfs_spools.json` next to `printer.cfg`) at every
    `CFS_USAGE` (end of print), every `spool_save_interval` (300 s) and at shutdown.
  - A new spool that reuses the same tag text continues from the old remainder. Set it with
    `CFS_SPOOL_SET SPOOL=<n> REMAINING=<m>`.
- **Commands:**
  - `CFS_RFID_SCAN [SPOOL=]` makes the box read the tags: it turns each spool (about 20 s each; no
    `SPOOL` = every slot with filament). The wheel movement goes to the scanned slot;
  - `CFS_RFID_READ [SPOOL=]` reports what the box has read, without a scan;
  - `CFS_SPOOL_SET SPOOL= REMAINING=` sets the metres left on the tagged spool in a slot.
- **Status fields:** `rfid` (`tag`, `none`, `unknown`, `busy` or empty), `rfid_tag` (raw text),
  `spool_material`, `spool_type`, `spool_color`, `spool_length_m`, `spool_remaining_m`,
  `spool_remaining_pct`, `spool_temp` (`[min, max]`) and `box_remain`. Each is a list for slots
  1–4.

## Not done, and open questions

- **Writing tags.** The write request is not known: `CFS_RFID_WRITE` is still an unverified
  experiment, and the remaining length is not written back to the tag.
- **What `03` means**, and whether the box reads both tags or only the first it finds.
- **Spoolman:** the per-tag remainder could be reported to Moonraker's Spoolman instead of
  `cfs_spools.json`.
- **On the printer:** tag reads have not run there yet (bench only).
