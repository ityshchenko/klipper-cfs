# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project structure

```
extras/creality_cfs.py     driver: RS485 frames, reader thread, heartbeat, CFS_* gcode commands, run_feed()
extras/cfs_positions.py    [cfs_positions]: taught PRECUT/CUT/PRECHUTE/CHUTE, CFS_SAVE_POS
config/                    Klipper configs copied to the printer
  creality_cfs.cfg           [creality_cfs] options (decimal codes); debug_dump on
  cfs_macros.cfg             tool change, cut, purge, feed-to-sensor, rewind, state (CFS_STATE)
  cfs_active.cfg             the include printer.cfg uses instead of box.cfg
  cfs_tools.cfg              T0..T3 (optional include; leave out with Happy Hare)
  start_print.cfg            START_PRINT / END_PRINT slicer hooks (optional include)
  print_control.cfg          PAUSE / RESUME / CANCEL_PRINT on Klipper pause_resume (optional include)
  k1max/                     for review, not deployed with config/*.cfg: cleaned factory printer.cfg ([firmware_retraction]) and gcode_macro.cfg (no box calls, no screen-only macros; M141/M191 -> exhaust fan), marlin_compat.cfg (optional M205/M900), quiet_mode.cfg (stealthChop + limits x0.65 via SET_VELOCITY_LIMIT/M204 wrappers; CFS cut/check/purge/change hold full limits with _CFS_FULL_LIMITS and may re-home Y (quiet_rehome_y); save QUIET_MODE.req_* not toolhead values; extruder and Z never stealthChop, scaled limits floored at max_z_velocity/max_z_accel; never change motor currents)
  test_extrusion.cfg
tests/                     pytest; serial is stubbed; frames replayed from dumps/
  capture_replay.py          captured frame sequences, CaptureSerial, FakeSensor
  macro_runner.py            renders config macros with Jinja2 like Klipper, runs CFS_* on the real driver
  test_memory.py             old vs new split_frames/CRC, bounded rx queue
  test_wheel.py              measuring wheel (0E) reads and per-slot usage (CFS_USAGE)
  test_rfid.py               spool tags (02/03), material lookup, remaining length per tag
  test_structures.py         Dummy Klipper objects (DummyConfig, DummyPrinter, DummyCmd, ...)
tools/
  cfs_serial_proxy.py        capture proxy, runs on the printer (stdlib, 3.8)
  cfs_bench.py               talk to a CFS on the bench (adapter on the host, no Klipper), logs in the proxy format
  decode_capture.py          capture or debug_dump .txt/.txt.gz (several in order) -> frames_decoded.txt
  add_cfs_markers.py         adds M118 markers to a G-code file
  check_klipper_cfg.py       static Klipper config check (CI)
  check_target.py            target-board check (CI); target/k1max-klippy-env.txt = printer packages
  coverage_markdown.py       combined coverage as Markdown for the CI summary and PR comment
dumps/<date>-<topic>/      captures, decoded frames, klippy windows, README with labelled findings
docs/                      OrcaSlicer settings (orca-slicer.md), measuring wheel and usage (measuring-wheel.md), spool tags (spool-tags.md), reverse engineering, test procedures, printer override and revert, ERR8 review, Mainsail humidity alias
.claude/skills/            klipper-compat, cfs-hardware-debug
.github/                   CI and test-report workflows, Dependabot, issue forms (search first; steps + klippy.log required)
tox.ini                    environments: lint (ruff check), py38, py311..py315, target (printer pins), coverage
scripts/cfs_cli.py         broken, do not use
```

## Commands

Tests (the `--override-ini` flag is required: `pyproject.toml` points `pythonpath` at `extras`, but tests import `extras.creality_cfs`):

```bash
.venv/bin/python -m pytest -q --override-ini="pythonpath=."
.venv/bin/python -m pytest tests/test_feed.py::test_stall_fixture_stops_at_third_flat_reading --override-ini="pythonpath=."
```

- Setup: `uv sync --extra dev` (or `pip install -e ".[dev]"`). Runtime dependency is `pyserial` (>=3.4: the printer has 3.4).
- No build step. Lint, format and checks run through pre-commit (`.pre-commit-config.yaml`):
  - `ruff` (`[tool.ruff]` in `pyproject.toml`);
  - `vermin` for Python 3.8 API use;
  - `gitleaks` (`.gitleaks.toml`);
  - the Klipper config check.

  Install the hook once per clone with `pre-commit install` (`pre-commit` and `gitleaks` come from the nix profile), and run everything with `pre-commit run --all-files`.
- `.gitattributes` marks `uv.lock` and `dumps/` (except the READMEs) as generated: collapsed on GitHub, and hidden in local `git diff`/`show` once `git config diff.generated.binary true` is set (once per clone). To read a dump diff, add `--text`; reading the files directly is unaffected.
- Checks that CI also runs:

  ```bash
  python tools/check_klipper_cfg.py      # Klipper config syntax: includes, decimal ints, no {# #}, templates compile, CFS_* commands exist
  python3.8 tools/check_target.py        # runtime imports and deps available on the printer (tools/target/k1max-klippy-env.txt)
  export UV_PYTHON_DOWNLOADS=automatic UV_PYTHON_PREFERENCE=managed
  uvx --with tox-uv tox -p auto          # all of tox.ini: lint, py38, py311..py315, target, coverage
  uvx --with tox-uv tox -e lint          # ruff lint only, no format
  uvx --with tox-uv tox -e target        # check_target + config check + tests on 3.8 with the printer's pyserial, Jinja2, MarkupSafe
  ```

  The local uv (nix) never downloads Pythons by default; the two variables allow it. tox environments come from `uv.lock` (tox-uv), except `target`, which pins the printer's versions. Other versions run the same way (`tox -e py310`). Reports go to `reports/` (gitignored): `junit-<env>.xml`, `coverage-data/`, and `coverage.md`, `coverage.xml`, `html/` from `tox -e coverage`.
- **Python floor 3.8** (the printer runs CPython 3.8.2 on mipsel, `tools/target/k1max-klippy-env.txt`). When it changes, bump these together:
  - `target-version` in `pyproject.toml`;
  - `-t=3.8-` in `.pre-commit-config.yaml`;
  - `[testenv:target]` in `tox.ini`, and `TARGET_PYTHON` and the pins in `.github/workflows/ci.yml`;
  - the target env file.
- Code style: no `from __future__ import annotations`. Runtime code in `extras/` and `tools/` must stay stdlib plus pyserial.
- `scripts/cfs_cli.py` does not import (it uses `typer` with undefined names and references removed commands). Do not run or rely on it.

CI (`.github/workflows/ci.yml`) runs these jobs:
- `lint`: pre-commit (without ruff-check and gitleaks, which have their own jobs);
- `ruff`: `tox -e lint`, ruff lint only (no format), annotations on the PR diff;
- `tests`: `tox -e <env>` for 3.8 (the printer; end of life) and the supported CPythons, 3.11 to 3.15. 3.9 and 3.10 are end of life and not in the matrix;
- `target-board`: `tox -e target`;
- `reports`: combines coverage, writes the test table and coverage to the run summary, and uploads `coverage-report` (xml, md, html). Each test job uploads `reports-<env>`;
- `klipper-config`;
- `secrets`: gitleaks over the full history.

`.github/workflows/test-report.yml` runs after CI (`workflow_run`, from the default branch, so it has write access also for fork and Dependabot PRs). It posts the "Test results" check run and PR comment from the JUnit files, and a sticky coverage comment. It treats artifacts as data and finds the PR number through the API.

`.github/dependabot.yml` updates uv and actions weekly. It ignores pyserial, Jinja2 and MarkupSafe, which the printer pins.

Skills in `.claude/skills/`:
- `klipper-compat`: Klipper (primary), Kalico, Happy Hare and Spoolman compatibility, Klipper vs Marlin G-code, and safety, including verifying heaters are off after any heated test;
- `cfs-hardware-debug`: connectivity, logs, the capture proxy, radare2 on the closed `.so` files, and the rule that every hardware function needs a dump and a replay test.

Read them before working on macros or on the printer.

Deploying to the printer (K1 Max, `root@drukarka.localdomain`; password is not stored in the repo):

- Driver: copy `extras/creality_cfs.py` to `/usr/share/klipper/klippy/extras/` on the printer.
- Config: copy `config/*.cfg` to `/usr/data/printer_data/config/`. `printer.cfg` must include `cfs_active.cfg` (not `box.cfg`).
- Restart Klipper with `/etc/init.d/S55klipper_service restart` and check `klippy.log` for `Config error` or `Printer is ready`.
- The printer has BusyBox tools (no `pkill`, no `sftp-server`, so use `scp -O`) and Python 3.8. `/tmp` is tmpfs. Moonraker is `S56moonraker_service`. A plain `restart` once left it stopped, so remove `/var/run/moonraker.pid` and start it again if needed.
- Read-only checks first: `CFS_STATUS`, `CFS_ONLINE_CHECK`, `CFS_FILAMENT_STATUS`. Do not send feed, rewind, heater or motion commands without the user at the printer.
- SSH: dropbear on the printer. Key auth and host key checks are unreliable, so use the factory root password through `sshpass -e` (installed in the nix profile; set `SSHPASS` only for each command, never write it to a file) and `-o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null`. Dropbear sometimes refuses one login; retry.
- Gcode from the host goes through Moonraker: `POST http://drukarka.localdomain:7125/printer/gcode/script` and `GET /printer/objects/query?creality_cfs`. A macro error comes back as a generic HTTP error, so read the message in `klippy.log`.
- Quick capture with no restart: `CFS_DEBUG_DUMP ENABLE=1`, `CFS_DUMP_MARK TEXT="step"` before each step, then copy the `logs/cfs_dump_*` files. Use the proxy below when the driver's own serial layer is under test.
- Capture while testing: stop Klipper, start `tools/cfs_serial_proxy.py run` from `/usr/data/cfs-capture/` (persistent; `/tmp` is tmpfs), set `serial: /tmp/cfs_virt` in the printer's `creality_cfs.cfg`, start Klipper, and put a `mark` before each step. When done, copy the files into `dumps/<folder>/`, check the md5, then delete them from the printer. README.md, "Capturing RS485 traffic", has the commands.
- Slot 1 on the test box was out of service until 2026-12-13 (its endstop was stuck). It is cleared and works on the bench: self-load, feed and rewind (`dumps/capture-2026-12-13-bench-measuring-wheel/`). It has not run on the printer yet, so its first `T0` / `CFS_CHANGE_SPOOL SPOOL=1` there is a test step with the user present.
- After a CFS power loss the box answers only the A1 broadcast (it has lost its address). The heartbeat notices the missed A2, broadcasts A1 and assigns the address again with A0 (`auto_address`, `_readdress`); `CFS_ADDRESS` does the same by hand. `readdress_count` and `box_uid` are in `printer.creality_cfs`.

## Architecture

The repo is a Klipper plugin for the Creality File System (CFS), a 4-slot filament box that talks RS485 at 230400 baud to the printer. It replaces the factory `box_wrapper` `.so`, which is closed Cython and is not part of this repo.

**Three layers:**

1. **Driver, `extras/creality_cfs.py`** (single module, `[creality_cfs]` section). It does only RS485 I/O:
   - Frame codec: `_build_frame` / `_parse_frame` / `_crc8` (poly 0x07, over `len..data`). Requests use status `0xFF`, replies use `0x00`.
   - A reader thread feeds a queue. `_query_frame` writes a request and blocks on the reply.
   - Gcode commands (`CFS_FEED`, `CFS_REWIND`, `CFS_RESET_ERROR`, `CFS_ONLINE_CHECK`, `CFS_FILAMENT_STATUS`, ...) are registered in `__init__`. Several others exist for protocol exploration and use unverified function codes.
   - `run_feed()` is a module-level pure function. It takes start/poll/stop/pause callbacks, so tests can drive it with captured replies. It stops on a flat length (stall), a non-zero reply status, or timeout.
   - A heartbeat reactor timer sends `A2` every 4 s and reconnects after 3 missed replies. It does not probe while a feed runs (`_feed_active`) or while another command holds the bus: the box does not answer A2 while the host polls a feed, and closing the port mid-feed once left the box feeding with no stop.
   - `CFS_FEED SENSOR=<filament_switch_sensor name>` stops the feed as soon as that sensor detects filament (checked every 0.05 s), sending only `10 <mask> 06 00`, as stock does.
   - Error state is latched in `error_state` until `CFS_RESET_ERROR`.
   - `debug_dump` (`CfsDumpWriter`, `_DumpSerial`): the port is always wrapped, and while the dump is on every write and read goes to `<logs>/cfs_dump_<date>_<HH>.txt` in the proxy format. It can be switched at runtime with `CFS_DEBUG_DUMP ENABLE=0|1`, and `CFS_DUMP_MARK TEXT=` adds marks. A writer thread does the file work, so the reactor never waits on the disk. There are `debug_dump_chunks_per_day` windows (default 4); finished ones are gzipped, and the newest `debug_dump_keep_days` × chunks of them are kept (default 2 × 4 = 8). Retention counts chunks instead of dates, because the K1 has no RTC and boots at 2020-03-01 until NTP syncs; a chunk written twice (after a clock jump) gets a second gzip member. An `OSError` turns the dump off with one warning.

2. **Macros, `config/cfs_macros.cfg`** (Klipper `gcode_macro` / `delayed_gcode` / `gcode_button`). Motion, cutting and tool-change logic lives here, not in the driver:
   - `CFS_STATE` holds the active slot, cut flags and probe state as gcode variables.
   - Names: every command and macro starts with `CFS_` / `_CFS_`, except `START_PRINT`, `END_PRINT`, `T0`..`T3` and the `PAUSE`/`RESUME`/`CANCEL_PRINT` wrappers (`tests/test_names.py`).
   - Print control: `config/print_control.cfg` wraps Klipper's `pause_resume` (the factory macros call box commands that are gone). `_CFS_FAIL` pauses a running print before it raises. The change turns runout off for `CFS_CHANGE_PARAMS.runout_sensors` while it runs (`_CFS_RUNOUT_SENSORS`); detection still works. Audit of Klipper commands on the K1: `docs/klipper-builtins.md`. Moonraker's Spoolman `SET_ACTIVE_SPOOL ID=` is not ours; ours is `CFS_SET_ACTIVE_SPOOL SPOOL=`.
   - Tool change: `T0`..`T3` (`config/cfs_tools.cfg`) call `CFS_CHANGE_SPOOL`. A change to the already-active slot is a no-op. With no active slot (for example after a restart) the box connections bank tells which slot is loaded. With nothing loaded it is a first load from any slot, with no cut and no rewind. Heating is not done here: OrcaSlicer's tool-change G-code sets the temperatures, and in manual tests you heat first. Tested on the printer 2026-12-10: changes 2 → 3 → 4 at 240 °C (`dumps/capture-2026-12-10-cut-purge-change-2-3-4/`).
   - `CFS_PURGE`: at the chute, extrude `load_length` (120, sensor to nozzle) + `purge_length` (20), wait `purge_dwell`, then bump `chute_bumps` times. All are variables in `CFS_CHANGE_PARAMS`, to tune.
   - Cut: `[gcode_button cfs_cut]` reads the factory cutter endstop on `nozzle_mcu:PA8`. `CFS_CHECK_CUTTER` moves PRECUT → CUT and checks the bumper is pressed there, then sets `CFS_STATE.cut_verified`. Every `CFS_CUT_FILAMENT` stroke checks the switch at CUT itself (after `_CFS_SWITCH_WAIT`) and fails, back at PRECUT, when it was not pressed; so a change does not need a `CFS_CHECK_CUTTER` first (2026-12-15: a print's first change refused to cut for that). The check stroke is a real cut: `CFS_CHECK_CUTTER` refuses (in a print: skips) while `filament_sensor_2` sees filament, unless `FORCE=1` (see `docs/cut-sequence.md`). Positions come from `[cfs_positions]` (`extras/cfs_positions.py`, `CFS_TEACH_POS`).
   - Tool change: `CFS_CHANGE_SPOOL` is a driver command that runs `_CFS_CHANGE_SETUP`, then `_CFS_CHANGE_STEP` until `CFS_STATE.change_stage` is empty, and returns only then, so a print file waits (a `delayed_gcode` would let the file go on; the print loop does not wait for it). Klipper's print loop ends a print on any gcode error, so in a print an error runs `_CFS_CHANGE_FAILED` (pause, `change_failed`) and is reported with `!!` instead of raised; `RESUME` refuses until the change is done or `CFS_CHANGE_ABORT`. Tests step the stages by hand (`MacroRunner.run_change` is False by default).
   - Tool change stages (`_CFS_CHANGE_STEP`): detect (only when `active_spool` is 0: `08 01` → `printer.creality_cfs.path_spool`), start, cut (`CFS_CUT_FILAMENT`, then retract `cut_retract` 20 mm at 360 like stock, because the blade stays in the cut until then), rewind, park (PRECHUTE; Z only if homed), feed, feed_wait, purge (`CFS_PURGE`), done. Spool materials on the test box: 2 PLA (200 °C), 3 and 4 PETG (240 °C).
   - `CFS_SAFE_MOVE` backs off to `precut_y - 30` only when X travels. PRECUT/CUT and PRECHUTE/CHUTE share X.
   - Loading uses `CFS_FEED_TO_SENSOR` (one `CFS_FEED ... SENSOR=filament_sensor_2`, `CAP=2500` as a safety limit; the tubes are about 2 m). Do not load with `CFS_FEED LENGTH=`: from the parked position the box ran 1057 units for a 200-unit request and ignored the stop (bench 2026-12-13).
   - `G4 P<ms>` does not wait: it only moves the planned print time (`toolhead.dwell`). Before a macro that reads a switch or sensor, use `_CFS_SWITCH_WAIT MS=` (`G4`, then `M400`).
- In a macro, `action_raise_error` aborts the whole template before any line runs (Klipper renders it first). So use `_CFS_FAIL MSG=...` as the last line when earlier lines must run.
   - `config/start_print.cfg` is a Klipper-docs style `START_PRINT`: `PRIME=line|chute|none` (`variable_prime`; `chute` runs `CFS_PURGE LOAD=0`, checks the chute and temperature before anything moves, skips without filament at the sensor). `END_PRINT` (same file) retracts `variable_retract` 1 mm while hot, then `_CFS_PRINT_END`; no box calls. Tests: `tests/test_start_print.py`.

3. **Printer integration** (prints start from Moonraker / Mainsail only; the Creality screen, `master-server`, is not used to print) (`config/creality_cfs.cfg`, `config/cfs_active.cfg`, `docs/printer-override.md`). The factory macros in `gcode_macro.cfg` still reference `BOX_*` commands that no longer exist, so only the macros above are safe to call. `docs/printer-override.md` has the full list of printer changes and revert steps.

**Evidence and tests:**

- `dumps/` holds captures from the printer: decoded frames (`frames_decoded.txt`), Klipper logs (`klippy_window.log`) and the G-code that produced them. Labels in `docs/reverse-engineering.md` and `docs/cut-sequence.md` say whether a fact is logged, configured, found in strings, or inferred. Keep that distinction when you add facts.
- `tests/test_feed.py` builds frames from capture bytes and replays the captured stall and sensor-stop sequences through `run_feed` and `CFS_FEED`. `tests/capture_replay.py` holds captured frame sequences and a mock serial port. `tests/macro_runner.py` renders `config/*.cfg` macros with Jinja2 like Klipper and passes `CFS_*` lines to the real driver; `tests/test_macros_replay.py` checks the frames against the dumps (tests labelled `[dump]`) or only the logic (`[logic]`, where no capture exists yet). Every change that a dump confirms gets a test with the mock. `tests/test_structures.py` has the dummy Klipper objects (`DummyConfig`, `DummyPrinter`, `DummyCmd`, ...) used by `conn` fixtures.
- Tests stub the `serial` module before importing the driver. Keep that stub at the top of any new test file.
- `tools/cfs_serial_proxy.py` (stdlib only, runs on the printer's Python 3.8) and `tools/add_cfs_markers.py` produced the captures. Do not change their output format without updating the captures' README. `tools/decode_capture.py --marks <cap>.txt` writes `frames_decoded.txt`.

## Protocol facts that are easy to get wrong

- The slot byte is a bitmask (`01 02 04 08` for slots 1-4). The 1-based reading was wrong for slots 3 and 4.
- Feed: start `10 <mask> 00 00` (reply `00`), poll `10 <mask> 05 00` (reply status + float32 length), stop `10 <mask> 06 00` (reply `f701030010cd`, status 00 with no data; the driver does not wait for it). A sensor-stopped load sends `06` with no `04` before it. The poll counter moves about 105–155 units/s; one bench point gives about 0.96 mm per unit (`wheel_mm_per_unit`).
- Rewind `11 <mask> <op>`, op 00 and 01 seen. The box ends the rewind by itself (op 01 replies after 17–25 s); the condition is unknown. Stock sends box mode IDLE `04 00 01` before every rewind. Afterwards the connections bank `08 01` reads `00` (it reads the slot mask while that slot's filament is in the shared path).
- Reply status `0x0C` (EXTRUDE_ERR8) during a feed is the box stopping because the filament did not reach the toolhead in time. Stock waits about 8 s for the sensor and goes on. On a `SENSOR` feed the driver does the same: it waits `feed_late_sensor_time` (reason `sensor_late`, a success), then retries `feed_retries` times with IDLE, rewind `11 <mask> 01` and a new start, like stock. Replay-tested only. See `docs/extrude-err8.md`.
- The sub 05 feed counter is the measuring wheel reading (cumulative, not reset per feed). Compare deltas. `0E 01` reads the same value without a feed (stock reads it about every 24 s while printing). One wheel for all slots, forward counts **down**, rewind up, 0 after a box power-on. The driver turns it into per-slot usage (`CFS_USAGE`, `CFS_USAGE_RESET`, `printer.creality_cfs.usage_*`): it reads `0E` every `wheel_interval`, before a slot switch (feed, rewind, PRINT mode) and after a rewind, only once it has a baseline.
- `08` needs a bank byte: `08 00` material presence, `08 01` connections. With no data it replies PARAMS_ERR.
- `0x0A` (no data) replies 4 bytes: byte 0 box temperature °C, byte 1 humidity %RH (matched against the box screen, 2026-12-12), byte 3 bit `04` = error; its reply status is the box's latched error. Status `30` replies carry other data. The driver reads it from the heartbeat (`box_info_interval`, `CFS_BOX_INFO`) and feeds `[temperature_sensor cfs_box]` (`sensor_type: creality_cfs`). **Temporary:** it also registers `sht3x cfs_box` (temperature + humidity) only so Mainsail shows the humidity; not a real SHT3x, read `box_humidity` in macros (`docs/mainsail-humidity.md`).
- Spool tags: `02 <slot mask>` replies ASCII `<A-D>:<text>;` per slot: `unknown` (not scanned), `none`, `busy` (reading during the self-load after insertion), or the 40-character tag (material ID, colour, length in m, serial; `parse_tag`). The box reads a tag only when it turns the spool: its self-load after insertion, or `0D <mask> 02` (`CFS_RFID_SCAN`, answered after 16–19 s); after a power-on all slots read `unknown`. `03 <mask>` replies one byte per slot, meaning open. The driver never writes tags; remaining length is kept per tag in `cfs_spools.json` (`docs/spool-tags.md`).
- `0x04` is box mode (`00 01` IDLE, `<mask> 00` PRINT), `0x05` is buffer state, `0x0F` is tighten, `0x0D` is pre-loading. The old readings (`0x03`, `0x0F` buffer, `0x40`) were wrong. See `docs/comparison-k1c-cfs-klipper.md`.
- `A0`-`A3` requests use status `00`, not `FF`.
- Addressing: A1 to `FE` with data `fe fe` is answered only by an unaddressed box, from `FE`, with `01 <state>` + 12-byte UID. A0 to `FE` with `<addr>` + UID assigns the address; the reply comes from `<addr>`, up to 3 copies. A2 and A3 replies carry the same `01 <state>` + UID.
- Box state byte (`box_state`): `00` normally. It is `01` after a CFS-only power loss with the printer running. Then the LEDs blink red and the box answers only A0-A3, no function request, until the printer and the CFS are power-cycled together. A printer reboot alone, `04 00 01` and repeating A0/A3 do not clear it. It also appeared on 2026-12-13 when the CFS was plugged into the already running printer (after a bench session). Evidence: `dumps/capture-2026-12-10-power-loss-readdress/`. The driver then sends only A2 from the heartbeat (the state comes in every reply), fails other requests at once with the reason, tells the console, and reads everything again as soon as the state is back to `00`.
- Klipper's `getint` rejects hex literals in `.cfg` files. Write option values in decimal.
- Typing `G28 XY` (no space) homes all axes, including Z, because Klipper reads `XY` as one parameter. Use `CFS_HOME_XY` (`G28 X Y`).
