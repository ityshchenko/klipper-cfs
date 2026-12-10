# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Commands

Tests (the `--override-ini` flag is required: `pyproject.toml` points `pythonpath` at `extras`, but tests import `extras.creality_cfs`):

```bash
.venv/bin/python -m pytest -q --override-ini="pythonpath=."
.venv/bin/python -m pytest tests/test_feed.py::test_stall_fixture_stops_at_third_flat_reading --override-ini="pythonpath=."
```

- Setup: `uv sync --extra dev` (or `pip install -e ".[dev]"`). Runtime dependency is `pyserial`.
- No build step. Lint and format are configured: `ruff` (`[tool.ruff]` in `pyproject.toml`) and a `vermin` check for Python 3.8 API use, both run by pre-commit (`.pre-commit-config.yaml`). Install the hook once per clone with `pre-commit install` (`pre-commit` comes from the nix profile). Run all hooks with `pre-commit run --all-files`. The Python floor is 3.8 (the printer): bump `target-version` in `pyproject.toml` and `-t=3.8-` in `.pre-commit-config.yaml` together when that changes.
- `scripts/cfs_cli.py` does not import (it uses `typer` with undefined names and references removed commands). Do not run or rely on it.

Deploying to the printer (K1 Max, `root@drukarka.localdomain`; password is not stored in the repo):

- Driver: copy `extras/creality_cfs.py` to `/usr/share/klipper/klippy/extras/` on the printer.
- Config: copy `config/*.cfg` to `/usr/data/printer_data/config/`. `printer.cfg` must include `cfs_active.cfg` (not `box.cfg`).
- Restart Klipper with `/etc/init.d/S55klipper_service restart` and check `klippy.log` for `Config error` or `Printer is ready`.
- The printer has BusyBox tools (no `pkill`, no `sftp-server`, so use `scp -O`) and Python 3.8. `/tmp` is tmpfs. Moonraker is `S56moonraker_service`. A plain `restart` once left it stopped, so remove `/var/run/moonraker.pid` and start it again if needed.
- Read-only checks first: `CFS_STATUS`, `CFS_ONLINE_CHECK`, `CFS_FILAMENT_STATUS`. Do not send feed, rewind, heater or motion commands without the user at the printer.
- SSH: dropbear on the printer. Key auth and host key checks are unreliable, so use the factory root password through `sshpass -e` (installed in the nix profile; set `SSHPASS` only for each command, never write it to a file) and `-o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null`. Dropbear sometimes refuses one login; retry.
- Gcode from the host goes through Moonraker: `POST http://drukarka.localdomain:7125/printer/gcode/script` and `GET /printer/objects/query?creality_cfs`. A macro error comes back as a generic HTTP error, so read the message in `klippy.log`.
- Capture while testing: stop Klipper, start `tools/cfs_serial_proxy.py run` from `/usr/data/cfs-capture/` (persistent; `/tmp` is tmpfs), set `serial: /tmp/cfs_virt` in the printer's `creality_cfs.cfg`, start Klipper, and put a `mark` before each step. When done, copy the files into `dumps/<folder>/`, check the md5, then delete them from the printer. README.md, "Capturing RS485 traffic", has the commands.
- Slot 1 on the test box is out of service (hardware fault or clog; it still reports filament present). Do not address it: no `T0`, no first-load `CFS_CHANGE_SPOOL` from slot 1, no `CFS_UNLOAD_ALL` without an active spool, no `MASK=15` pre-loading.
- After a CFS power loss the box answers only the A1 broadcast (it has lost its address). Send the stock A0 frame `f7fe1000a0015c5130031491b0154c303933c1` with `CFS_SEND_HEX` to give it address 01 again. The driver does not do this yet.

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

2. **Macros, `config/cfs_macros.cfg`** (Klipper `gcode_macro` / `delayed_gcode` / `gcode_button`). Motion, cutting and tool-change logic lives here, not in the driver:
   - `CFS_STATE` holds the active slot, cut flags and probe state as gcode variables.
   - Tool change: `T0`..`T3` call `CFS_CHANGE_SPOOL`. A change to the already-active slot is a no-op. The first load (no active slot) skips the cut and rewind. Heating is not done here. OrcaSlicer's tool-change G-code sets temperatures.
   - Cut: `[gcode_button cfs_cut]` reads the factory cutter endstop on `nozzle_mcu:PA8`. `CFS_CHECK_CUTTER` moves PRECUT → CUT and checks the bumper is pressed there, then sets `CFS_STATE.cut_verified`. `CFS_CUT_FILAMENT` refuses until that check has passed this boot (see `docs/cut-sequence.md`). Positions come from `[cfs_positions]` (`extras/cfs_positions.py`, `CFS_TEACH_POS`).
   - Tool change stages (`_CFS_CHANGE_NEXT`): detect (only when `active_spool` is 0: `08 01` → `printer.creality_cfs.path_spool`), start, cut (`CFS_CUT_FILAMENT`, then retract `cut_retract` 20 mm at 360 like stock, because the blade stays in the cut until then), rewind, park (PRECHUTE; Z only if homed), feed, feed_wait, purge (`CFS_PURGE`), done. Spool materials on the test box: 2 PLA (200 °C), 3 and 4 PETG (240 °C).
   - `CFS_SAFE_MOVE` backs off to `precut_y - 30` only when X travels. PRECUT/CUT and PRECHUTE/CHUTE share X.
   - Loading uses `FEED_TO_SENSOR` (one `CFS_FEED ... SENSOR=filament_sensor_2`, `CAP=2500` as a safety limit; the tubes are about 2 m). **The box feed counter is not validated** (unit unknown), so do not load with `CFS_FEED LENGTH=`.
   - In a macro, `action_raise_error` aborts the whole template before any line runs (Klipper renders it first). So use `_CFS_FAIL MSG=...` as the last line when earlier lines must run.
   - `config/start_print.cfg` is a Klipper-docs style `START_PRINT`. `END_PRINT` in `cfs_macros.cfg` has no box calls.

3. **Printer integration** (`config/creality_cfs.cfg`, `config/cfs_active.cfg`, `docs/printer-override.md`). The factory macros in `gcode_macro.cfg` still reference `BOX_*` commands that no longer exist, so only the macros above are safe to call. `docs/printer-override.md` has the full list of printer changes and revert steps.

**Evidence and tests:**

- `dumps/` holds captures from the printer: decoded frames (`frames_decoded.txt`), Klipper logs (`klippy_window.log`) and the G-code that produced them. Labels in `docs/reverse-engineering.md` and `docs/cut-sequence.md` say whether a fact is logged, configured, found in strings, or inferred. Keep that distinction when you add facts.
- `tests/test_feed.py` builds frames from capture bytes and replays the captured stall and sensor-stop sequences through `run_feed` and `CFS_FEED`. `tests/capture_replay.py` holds captured frame sequences and a mock serial port. `tests/macro_runner.py` renders `config/*.cfg` macros with Jinja2 like Klipper and passes `CFS_*` lines to the real driver; `tests/test_macros_replay.py` checks the frames against the dumps (tests labelled `[dump]`) or only the logic (`[logic]`, where no capture exists yet). Every change that a dump confirms gets a test with the mock. `tests/test_structures.py` has the dummy Klipper objects (`DummyConfig`, `DummyPrinter`, `DummyCmd`, ...) used by `conn` fixtures.
- Tests stub the `serial` module before importing the driver. Keep that stub at the top of any new test file.
- `tools/cfs_serial_proxy.py` (stdlib only, runs on the printer's Python 3.8) and `tools/add_cfs_markers.py` produced the captures. Do not change their output format without updating the captures' README. `tools/decode_capture.py --marks <cap>.txt` writes `frames_decoded.txt`.

## Protocol facts that are easy to get wrong

- The slot byte is a bitmask (`01 02 04 08` for slots 1-4). The 1-based reading was wrong for slots 3 and 4.
- Feed: start `10 <mask> 00 00` (reply `00`), poll `10 <mask> 05 00` (reply status + float32 length), stop `10 <mask> 06 00` (reply `f701030010cd`, status 00 with no data; the driver does not wait for it). A sensor-stopped load sends `06` with no `04` before it. The poll counter moves about 155 units/s; its unit is not validated.
- Rewind `11 <mask> <op>`, op 00 and 01 seen. The box ends the rewind by itself (op 01 replies after 17–25 s); the condition is unknown. Stock sends box mode IDLE `04 00 01` before every rewind. Afterwards the connections bank `08 01` reads `00` (it reads the slot mask while that slot's filament is in the shared path).
- Reply status `0x0C` (EXTRUDE_ERR8) during a feed is the box stopping because the filament did not reach the toolhead in time. Stock waits about 8 s for the sensor and goes on. See `docs/extrude-err8.md`; the driver does not recover yet.
- The sub 05 feed counter is the measuring wheel reading (cumulative, not reset per feed). Compare deltas.
- `08` needs a bank byte: `08 00` material presence, `08 01` connections. With no data it replies PARAMS_ERR.
- `0x04` is box mode (`00 01` IDLE, `<mask> 00` PRINT), `0x05` is buffer state, `0x0F` is tighten, `0x0D` is pre-loading. The old readings (`0x03`, `0x0F` buffer, `0x40`) were wrong. See `docs/comparison-k1c-cfs-klipper.md`.
- `A0`-`A3` requests use status `00`, not `FF`.
- Klipper's `getint` rejects hex literals in `.cfg` files. Write option values in decimal.
- Typing `G28 XY` (no space) homes all axes, including Z, because Klipper reads `XY` as one parameter. Use `HOME_XY` (`G28 X Y`).

## Existing agent instructions

`.junie/AGENTS.md` has test invocation and code style notes. Parts of it are out of date:
- It says "avoid `from __future__ import annotations`". The driver has no such import now, but commit `e44b890` added one and later commits did not restore the AGENTS rule. Keep the rule and stay with it.
- It says Python ≥3.9, while `.python-version` pins 3.13 and the printer runs 3.8.
- Its `pythonpath` note conflicts with `pyproject.toml` (`extras`). The `--override-ini` workaround is still needed.
