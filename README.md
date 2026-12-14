# Klipper-CFS

A Klipper plugin that drives the Creality File System (CFS) 4-slot filament box over RS485. It
replaces the factory closed `box_wrapper` module on a Creality K1 / K1 Max.

## Status

**Work in progress. Not ready for printing.** Tested on one K1 Max with one box.

| Feature | State | Evidence |
|---|---|---|
| Frame codec, CRC, addressing (A0–A3), heartbeat | works | captures 2026-12-08 and 2026-12-10 |
| Spool presence (`08 00`), connections bank (`08 01`), buffer state (`05`), measuring wheel (`0E`) | works, read-only | capture 2026-12-10 |
| Feed to the extruder sensor (`CFS_FEED_TO_SENSOR`) | **works for slots 2, 3 and 4; more testing needed** | `dumps/capture-2026-12-10-feed-spools-2-4/` |
| Rewind (`_CFS_REWIND_SPOOL`) | **works for slots 2, 3 and 4; more testing needed.** The box ends the rewind by itself; the stop condition is not known | same capture |
| Measuring wheel unit and direction | **works; about 0.96 mm per unit from one bench point, may need calibrating** (`docs/measuring-wheel.md`); forward counts down, rewind up; restarts at 0 after a box power-on | `dumps/capture-2026-12-13-bench-measuring-wheel/` |
| Filament usage per print (`CFS_USAGE`, `printer.creality_cfs.usage_*`) | **replay-tested only**; reads the wheel (`0E`) like stock does while printing. Not yet run on the printer | stock Cube capture 2026-12-08, bench 2026-12-13 |
| Spool tags (RFID/NFC: `02`, `03`, scan `0D <mask> 02`), material lookup, remaining length per tag (`CFS_RFID_SCAN`, `CFS_RFID_READ`, `CFS_SPOOL_SET`) | **works on the printer**: four tags read (three Flipper-written, one Creality). Tags are not written | `dumps/capture-2026-12-13-bench-rfid/`, `dumps/capture-2026-12-13-printer-rfid-scan/`, `docs/spool-tags.md` |
| Feed by length (`CFS_FEED LENGTH=`) | **not usable for loading.** From the parked position the box ran 1057 units for a 200-unit request and ignored the stop (bench 2026-12-13) | `dumps/capture-2026-12-13-bench-measuring-wheel/` |
| Cutter check (`CFS_CHECK_CUTTER`) | works (head motion, bumper) | `docs/cut-sequence.md` |
| Cut with filament, retract, purge at the chute (`CFS_PURGE`) | **works** (PLA and PETG); purge size and timing to tune | `dumps/capture-2026-12-10-cut-purge-change-2-3-4/` |
| Full tool change (`CFS_CHANGE_SPOOL`) | **works from the console: 2 → 3 → 4 at 240 °C**; one EXTRUDE_ERR8 on a first load (see Known issues). Since 2026-12-13 it runs to the end inside the command, so a print waits for it (replay-tested); not yet run in a print | same capture |
| `PAUSE` / `RESUME` / `CANCEL_PRINT` | broken: the factory macros still call `BOX_*` | `docs/printer-override.md` |

Slot 1 on the test box was out of service until 2026-12-13 (stuck endstop). It works on the bench
now (self-load, feed, rewind) and has not yet been tested on the printer. The measuring wheel and the
per-print usage counter are described in `docs/measuring-wheel.md`; the unit
(`wheel_mm_per_unit`) comes from one bench point and may need calibrating.

## How it works

1. **Driver** `extras/creality_cfs.py` (`[creality_cfs]`): RS485 I/O only. A reader thread splits the
   frames, a heartbeat checks the box every 4 s, and the gcode commands are listed below.
2. **Macros** `config/cfs_macros.cfg`: tool change, cut, feed-to-sensor, rewind, flush and tip
   forming. State is kept in `gcode_macro CFS_STATE`.
3. **Printer integration**: `config/cfs_active.cfg` is included from `printer.cfg` instead of the
   factory `box.cfg`.

Protocol notes: `docs/reverse-engineering.md`, `docs/comparison-k1c-cfs-klipper.md`, and `CLAUDE.md`
("Protocol facts that are easy to get wrong").

## Installation (K1 / K1 Max, root access)

The printer runs BusyBox with Python 3.8 and dropbear SSH. Use `scp -O`, because there is no `sftp-server`.

1. Back up the printer config:
   ```sh
   ssh root@<printer> 'cd /usr/data/printer_data/config && mkdir backup-pre-cfs && cp printer.cfg gcode_macro.cfg box.cfg backup-pre-cfs/'
   ```
2. Copy the driver and the configs:
   ```sh
   scp -O extras/creality_cfs.py extras/cfs_positions.py root@<printer>:/usr/share/klipper/klippy/extras/
   scp -O config/*.cfg root@<printer>:/usr/data/printer_data/config/
   ```
3. In `printer.cfg`, replace `[include box.cfg]` with `[include cfs_active.cfg]`. Remove a stale
   `#*# [auto_addr]` block from the SAVE_CONFIG section if there is one. The full list of changes,
   and how to revert them, is in `docs/printer-override.md`.
4. Restart Klipper: `/etc/init.d/S55klipper_service restart`. Check `klippy.log` for
   `Printer is ready` (or `Config error`).
5. Read-only checks: `CFS_STATUS`, `CFS_ONLINE_CHECK`, `CFS_FILAMENT_STATUS`.
   - If `CFS_ONLINE_CHECK` gets no answer after a CFS power loss, the box has probably lost its bus
     address (see Known issues).
6. Teach the cutter and chute positions once (`CFS_TEACH_POS`, then `SAVE_CONFIG`). See
   `docs/printer-override.md`.

## Capturing RS485 traffic (proxy)

`tools/cfs_serial_proxy.py` (stdlib only, runs on the printer) sits between Klipper and the
adapter and logs every byte with timestamps.

```sh
/etc/init.d/S55klipper_service stop
mkdir -p /usr/data/cfs-capture && cd /usr/data/cfs-capture      # /tmp is tmpfs
nohup python3 cfs_serial_proxy.py run \
    --real /dev/serial/by-id/usb-1a86_USB_Serial-if00-port0 \
    --virt /tmp/cfs_virt --out /usr/data/cfs-capture/cap_NAME > proxy.log 2>&1 &
# in creality_cfs.cfg on the printer:  serial: /tmp/cfs_virt
/etc/init.d/S55klipper_service start
python3 cfs_serial_proxy.py mark "step name" --out /usr/data/cfs-capture/cap_NAME   # markers
```

To stop: find the proxy PID with `ps | grep cfs_serial_proxy` (BusyBox has no `pkill`), `kill` it,
then put `serial:` back to the by-id path and restart Klipper. Decode the capture on the host:

```sh
python3 tools/decode_capture.py --marks cap_NAME.txt > frames_decoded.txt
```

Captures and their findings are in `dumps/`, one folder per session (see `dumps/README.md`).

### Debug dump (no proxy)

The driver can write the same log itself. Nothing changes in the wiring or in `serial:`, and it
can be switched from the console or a macro:

```
CFS_DEBUG_DUMP ENABLE=1           # on until the next restart (debug_dump: True turns it on at boot)
CFS_DUMP_MARK TEXT="before T2"    # a MARK line, like `cfs_serial_proxy.py mark`
CFS_DEBUG_DUMP                    # state and the current file
CFS_DEBUG_DUMP ENABLE=0
```

Files go next to `klippy.log` (`/usr/data/printer_data/logs/cfs_dump_<YYYY-MM-DD>_<HH>.txt` on a
K1), so Fluidd and Mainsail list them for download. The day is split into
`debug_dump_chunks_per_day` windows (default 4: 00, 06, 12, 18). Finished windows are gzipped,
and the newest `debug_dump_keep_days` × windows of them are kept (default 2 × 4 = 8). Retention
counts chunks rather than dates: the K1 has no RTC and boots at 2020-03-01 until NTP syncs, so a
boot-time chunk is named `cfs_dump_2020-03-01_<HH>` and kept like any other. A disk error turns the
dump off with a warning in `klippy.log`; it never stops the driver. Decode one or more chunks
(`.gz` included) in time order:

```sh
python3 tools/decode_capture.py --marks cfs_dump_2026-12-10_06.txt.gz cfs_dump_2026-12-10_12.txt
```

Use the dump for issue reports and for everyday debugging. Use the proxy when you need to see the
bytes on the wire independently of the driver, for example to validate the driver itself.

## Settings (`[creality_cfs]`)

Klipper's `getint` does not accept hex, so all codes are written in decimal.

| Option | Default | Meaning |
|---|---|---|
| `serial` | — | RS485 adapter (by-id path), or `/tmp/cfs_virt` while the proxy runs |
| `baud` | 230400 | |
| `timeout` / `connect_timeout` | 0.25 / 3.0 s | Reply wait / connect |
| `feed_start_timeout` | 6.0 s | The box answers a feed start after about 4.4 s |
| `rewind_timeout` | 30.0 s | Rewind op 1 takes 17–25 s |
| `rx_poll_interval` | 0.01 s | Reply waits yield to Klipper in steps of this size |
| `default_addr` | 1 | Box bus address |
| `feed_poll_interval` | 2.0 s | Feed counter poll |
| `feed_stall_polls` / `feed_stall_epsilon` | 2 / 0.5 | Stop after N flat counter polls |
| `feed_max_time` | 120 s | Feed timeout |
| `heartbeat_interval` / `heartbeat_timeout` / `heartbeat_misses` | 4.0 / 0.3 / 3 | Online check; reconnect after N misses. Not probed while a feed runs |
| `online_check_status` | 0 | Request status byte for A2 (stock uses 00) |
| `presence_interval` | 30 s | Spool presence refresh (0 = off) |
| `feed_fn`, `rewind_fn`, `filament_sensor_fn`, `set_box_mode_fn`, `buffer_state_fn`, `set_pre_loading_fn`, `tighten_fn` | 16, 17, 8, 4, 5, 13, 15 | Function codes confirmed by capture |
| `measuring_wheel_fn`, `conn_motor_fn`, `move_distance_fn`, `rfid_write_*` | 14, 7, 49, 2 | Unverified, for experiments |

## Driver commands

| Command | What it does |
|---|---|
| `CFS_STATUS`, `CFS_ONLINE_CHECK`, `CFS_FILAMENT_STATUS [DATA_HEX=01]`, `CFS_PRESENCE`, `CFS_BUFFER_STATUS`, `CFS_MEASURING_WHEEL`, `CFS_RUNOUT_STATUS` | Read-only status |
| `CFS_FEED SPOOL=n LENGTH= [SENSOR=name]` | Feed. With `SENSOR=` it stops when that `filament_switch_sensor` detects filament. Stops on stall, error status or timeout |
| `CFS_REWIND SPOOL=n OP=0/1`, `CFS_REWIND_CHECK` | Rewind steps; check-in `11 00 00` |
| `CFS_SET_PRINT_MODE SPOOL=n` / `MODE=IDLE`, `CFS_CLEAR_BOX_ERROR` | Box mode (`04`). IDLE also clears the red LED |
| `CFS_SET_PRE_LOADING MASK= ACTION=`, `CFS_TIGHTEN ENABLE=`, `CFS_CONN_MOTOR ACTION=` | Box functions |
| `CFS_RESET_ERROR` | Clears the driver error latch |
| `CFS_CONNECT`, `CFS_DISCONNECT`, `CFS_QUERY FN= DATA_HEX=`, `CFS_SEND_HEX` | Low-level, for exploring the protocol |
| `CFS_DEBUG_DUMP [ENABLE=0/1]`, `CFS_DUMP_MARK TEXT=` | RS485 debug dump: state, on/off at runtime, markers |
| `CFS_USAGE [SYNC=1]` | Filament taken from each slot since `CFS_USAGE_RESET`, in mm and g (measuring wheel, net of rewinds, purge included). `SYNC=1` reads the wheel first. `_CFS_PRINT_END` (END_PRINT, CANCEL_PRINT) calls it, so the Mainsail console shows it after each print; also in `klippy.log` |
| `CFS_USAGE_RESET` | Zero the usage (START_PRINT calls it) |
| `CFS_RFID_SCAN [SPOOL=]` | Make the box read the spool tags: it turns each spool for about 20 s (`0D <mask> 02`). Needed after a power-on, when every slot reads `unknown`. `CFS_RFID_PARAMS.scan_on_start` does it at startup (off by default) |
| `CFS_RFID_READ [SPOOL=]` | Read the spool tags now: material (from the printer's `material_database.json`), colour, length on the tag, metres left. The heartbeat reads them every `rfid_interval` (10 s) and reports new tags in the console |
| `CFS_SPOOL_SET SPOOL= REMAINING=` | Set the metres left on the tagged spool in a slot (kept in `cfs_spools.json`) |
| `CFS_SET_DENSITY SPOOL= DENSITY=` | Density in g/cm³ for a slot's weight (config: `filament_density`) |
| `CFS_BOX_INFO [ADDR=]` | Box temperature (°C), humidity (%RH) and the box's own status from fn `0x0A`. The heartbeat reads it every `box_info_interval` (10 s) |
| `CFS_ADDRESS [ADDR=]` | Give a box that lost its address (after a power loss) its address again: A1 broadcast, then A0. The heartbeat does this by itself (`auto_address`) |

`printer.creality_cfs` exposes `connected`, `error_state`, `buffer_state`, `feed_active`,
`last_feed_reason`, `last_feed_length` (unvalidated unit), `spool1_detected`..`spool4_detected`,
`debug_dump`, `debug_dump_file`, `box_uid`, `readdress_count`, `last_readdress_age`,
`box_temperature`, `box_humidity`, `box_info_status`, `box_info_raw` and `box_info_age`. The box
temperature is also the Klipper sensor `temperature_sensor cfs_box` (`sensor_type: creality_cfs`,
after `[creality_cfs]`), so Mainsail and Fluidd chart it. **Temporary:** the driver also registers
`sht3x cfs_box` with the box temperature and humidity, only so that Mainsail shows the humidity in
that row (it looks up a fixed list of sensor types). It is not a real SHT3x; `humidity_object:` in
the sensor section changes or disables it. See `docs/mainsail-humidity.md`.

## Macros (`config/cfs_macros.cfg`)

| Macro | What it does |
|---|---|
| `T0`..`T3` (`config/cfs_tools.cfg`), `CFS_CHANGE_SPOOL SPOOL=n` | Tool change: cut, retract 20 mm, rewind the old spool, feed to the sensor, set print mode, `CFS_PURGE`. If the active spool is unknown (after a restart) it asks the box which slot is in the path (`08 01`); with nothing loaded it is a first load from any spool. Does not heat: set the temperature first. Returns only when the change is done, so a print file waits. In a print an error pauses the print (not ends it), and `RESUME` refuses until `CFS_CHANGE_SPOOL SPOOL=n` succeeds or `CFS_CHANGE_ABORT` |
| `CFS_PURGE [LOAD=] [LEN=] [BUMPS=]` | At the chute: extrude `load_length` (120, sensor to nozzle) + `purge_length` (20), wait `purge_dwell`, bump PRECHUTE → CHUTE `chute_bumps` times at the cut speed. Variables in `CFS_CHANGE_PARAMS` |
| `CFS_FEED_TO_SENSOR SPOOL=n [SENSOR=filament_sensor_2] [CAP=2500]` | One feed that stops on the extruder sensor. `CAP` is only a safety limit (the tubes are about 2 m) |
| `_CFS_REWIND_SPOOL SPOOL=n`, `CFS_REWIND_ACTIVE_SPOOL`, `CFS_UNLOAD_ALL` | Rewind: IDLE, then `11 <m> 00`, then `11 <m> 01` |
| `CFS_CHECK_CUTTER`, `CFS_CUT_FILAMENT` | Cutter bumper check (refuses while the extruder sensor sees filament, since the stroke cuts; `FORCE=1`), and the cut stroke. Each cut checks the bumper at CUT itself, so no check is needed before a print |
| `CFS_TEACH_POS NAME=`, `CFS_SAFE_MOVE`, `CFS_HOME_XY` | Positions and safe moves (`CFS_HOME_XY` = `G28 X Y`; `G28 XY` homes Z too) |
| `CFS_FLUSH LEN= / VOLUME=`, `CFS_TIP_FORM` | Purge into the chute, tip forming (off by default) |
| `CFS_CLEAR_ERROR`, `CFS_AUTO_REFILL_ON/OFF` | Clear errors (host and box), pre-loading on all slots |
| `CFS_FILAMENT_STEP_CHECK`, `CFS_FILAMENT_FEED/EXTRUDE/RETRACT/REWIND` | Manual steps for testing |
| `START_PRINT`, `END_PRINT` (`config/start_print.cfg`) | Print start/end without box calls. `START_PRINT PRIME=line\|chute\|none`: purge line, purge into the CFS chute, or nothing. `END_PRINT` retracts 1 mm while the nozzle is hot |
| `PAUSE`, `RESUME`, `CANCEL_PRINT` (`config/print_control.cfg`) | Klipper `pause_resume` wrappers without the factory box calls (the factory ones fail without `box.cfg`): park, reheat, unretract; cancel stops a CFS change. `[firmware_retraction]` is in the clean `config/k1max/printer.cfg`. Audit of the Klipper commands on the K1: `docs/klipper-builtins.md` |
| `CFS_SET_ACTIVE_SPOOL SPOOL=n`, `CFS_FEED_ACTIVE_SPOOL` | Set the active slot (no bus traffic), feed it by a length |

### Compatibility: Spoolman, Happy Hare, Mainsail/Fluidd

- **Prints start from Moonraker / Mainsail only.** The Creality screen and app (`master-server`)
  are not used to start prints: they call the box commands this project replaces. The clean factory
  files in `config/k1max/` drop the macros only the screen calls.
- **OrcaSlicer:** use the Klipper G-code flavor; chamber temperature drives the exhaust fan through
  `M141` / `M191`. Settings and the optional Marlin macros (`M205`, `M900`): `docs/orca-slicer.md`.
  Quiet mode (stealthChop on X/Y, motion limits at 0.65, no current change): `config/k1max/quiet_mode.cfg`.
- Every command and macro starts with `CFS_` (internal ones with `_CFS_`), except the slicer hooks
  `START_PRINT` / `END_PRINT` (`config/start_print.cfg`) and `T0`..`T3` (`config/cfs_tools.cfg`).
  Both files are optional includes in `cfs_active.cfg`. `tests/test_names.py` checks this.
- **Spoolman:** Moonraker's `SET_ACTIVE_SPOOL ID=` and `CLEAR_ACTIVE_SPOOL` are free for Moonraker.
  The CFS slot is set with `CFS_SET_ACTIVE_SPOOL SPOOL=1..4`. The tool change does not tell
  Spoolman which spool is loaded yet.
- **Happy Hare** provides its own `T0..Tn` (they call `MMU_CHANGE_TOOL`): leave out the
  `cfs_tools.cfg` include. Happy Hare cannot drive the CFS; there is no Happy Hare backend for it.
- **Mainsail/Fluidd:** the per-slot presence objects are `filament_switch_sensor cfs_spool1..4`, and
  `QUERY_FILAMENT_SENSOR` / `SET_FILAMENT_SENSOR SENSOR=cfs_spoolN` answer for them. They report
  box presence only; they trigger no runout action.

Renamed on 2026-12-12 (old → new): `SET_ACTIVE_SPOOL` → `CFS_SET_ACTIVE_SPOOL`,
`FEED_TO_SENSOR[_STOP]` → `CFS_FEED_TO_SENSOR[_STOP]`, `FEED_ACTIVE_SPOOL` /
`REWIND_ACTIVE_SPOOL` → `CFS_FEED_ACTIVE_SPOOL` / `CFS_REWIND_ACTIVE_SPOOL`,
`FILAMENT_FEED/EXTRUDE/RETRACT/REWIND/STEP_CHECK` → `CFS_FILAMENT_*`, `RESET_CFS_ERROR` →
`CFS_CLEAR_ERROR`, `HOME_XY` → `CFS_HOME_XY`, `TEST_EXTRUSION` → `CFS_TEST_EXTRUSION`, sensor objects
`spoolN` → `cfs_spoolN`. `SAVE_PREPARE_SPOOLCHANGE_POSITION` and
`SAVE_PREPARE_FILAMENT_CUT_POSITION` were removed (`[cfs_positions]` replaces them; the park Z is
`CFS_CHANGE_PARAMS.park_z`).

Test procedures: `docs/feed-test-spools-2-4.md`, `docs/cut-sequence.md`.

## Known issues

- **The box loses its bus address after a CFS power loss.** It then answers only the A1 broadcast.
  The driver handles this: a missed heartbeat triggers an A1 broadcast, and when the box answers
  with its UID the driver assigns address 01 again with A0, like the stock host
  (`auto_address: True`; by hand: `CFS_ADDRESS`).
- **EXTRUDE_ERR8 (`0x0C`) on a load** when the filament reaches the toolhead late (once in 7 loads,
  on a cut tip). Like stock, the driver then waits up to `feed_late_sensor_time` (8 s) for the
  extruder sensor; a late sensor is a good load (`sensor_late`, with a warning). Without it, it
  feeds again `feed_retries` times (IDLE, rewind op 01, new start), then stops with an error: run
  `CFS_CLEAR_ERROR` and check the path. Tested by replaying the captures, not yet seen on the
  printer with this driver. Analysis: `docs/extrude-err8.md`.
- After a Klipper restart `CFS_STATE.active_spool` is 0. The tool change, `CFS_REWIND_ACTIVE_SPOOL` and
  `CFS_UNLOAD_ALL` then read the loaded spool from the box (connections bank `08 01`);
  `CFS_FEED_ACTIVE_SPOOL` needs `CFS_SET_ACTIVE_SPOOL` first.
- The box does not answer the heartbeat while the host polls a feed. The driver skips the heartbeat
  during a feed (fixed 2026-12-10, after the heartbeat had closed the port mid-feed).
- The factory macros in `gcode_macro.cfg` still call removed `BOX_*` commands.

## Development

```sh
uv sync --extra dev
.venv/bin/python -m pytest -q --override-ini="pythonpath=."
uvx --with tox-uv tox -p auto           # Python 3.8 (the printer), 3.11-3.15, printer pins, coverage
pre-commit install                      # once per clone
git config diff.generated.binary true   # once per clone: hide uv.lock and dumps/ in git diff
pre-commit run --all-files     # ruff, vermin (Python 3.8), gitleaks, Klipper config check
```

`uv.lock` and the captures in `dumps/` are marked as generated in `.gitattributes`. GitHub
collapses them in diffs ("Load diff" expands them). Locally, with the setting above, git shows
only "Binary files ... differ"; `git diff --text` shows them in full.

Tests replay captured frames through a mock serial port. `tests/macro_runner.py` renders the
`.cfg` macros with Jinja2, as Klipper does, and checks the frames they send against the captures.

## Roadmap

- [x] Frame codec, CRC, box addressing and initialization
- [x] Heartbeat and reconnect (no probe while a feed runs)
- [x] Spool presence, connections bank, buffer state, measuring wheel (read-only)
- [x] Cutter bumper check
- [x] Feed to the extruder sensor and rewind, slots 2–4 (done; more testing needed: repeated runs, slot 1 after repair)
- [x] Cut stroke with filament, retract, purge into the chute with bumps (done; tune purge size and dwell)
- [x] Full tool change, slots 2 → 3 → 4 (done; more testing needed)
- [x] Recover from EXTRUDE_ERR8 like stock (late sensor, then retry loop), see `docs/extrude-err8.md` (replay tests; not yet seen on hardware)
- [ ] Tool change inside a real print (OrcaSlicer change G-code, temperatures, Z hop)
- [x] Re-assign the box address automatically after a power loss (A1 → A0), checked in three power-cycle cases
- [ ] Feed counter unit: one bench point (about 0.96 mm per unit); add more points and check on the printer
- [ ] Run the filament usage counter during a real print and compare with the slicer's estimate
- [ ] Rewind stop condition; measuring-wheel handoff
- [x] Box temperature and humidity (fn `0x0A`, checked against the box screen), as `temperature_sensor cfs_box`
- [x] RFID tag read (bench); [ ] tag write; [ ] on the printer; [ ] Spoolman
- [ ] More than one box
- [ ] `PAUSE` / `RESUME` / `CANCEL_PRINT` without `BOX_*` calls; pause on runout
- [ ] Slot 1 hardware repair on the test box

## Acknowledgements

- Protocol meanings and macro ideas come from **Tomas Pakosta's**
  [k1c-cfs-klipper](https://github.com/tomaspakosta/k1c-cfs-klipper):
  - function codes `0x04` (box mode), `0x05` (buffer state), `0x0D` (pre-loading) and `0x0F`
    (tighten);
  - the reply status names;
  - IDLE mode before a rewind, which clears the red LED;
  - PRINT mode after a load;
  - the tip-forming moves and the flush-volume formula;
  - the warning that Jinja comments break Klipper macros.

  The captures in `dumps/` confirm the bytes; the meanings are from that project (see
  `docs/comparison-k1c-cfs-klipper.md`).
- The reader thread follows the non-blocking transport in **Riccorbypro's** PR #1 to
  k1c-cfs-klipper (K1 Max).

## Contributing

Contributions are welcome. Please open a pull request.

## License

GNU General Public License v3.0. See [LICENSE](LICENSE).
