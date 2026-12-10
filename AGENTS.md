# AGENTS.md

Guide for coding agents. The full guide is [CLAUDE.md](CLAUDE.md): project structure, architecture, protocol facts, deploy steps. Read it first.

## Quick reference

- Tests: `.venv/bin/python -m pytest -q --override-ini="pythonpath=."` (the flag is required). New test files stub `serial` at the top.
- Lint and checks: `pre-commit run --all-files` (ruff, vermin 3.8, gitleaks, Klipper config check). Ruff lint alone, no format: `uvx --with tox-uv tox -e lint`.
- Config check: `python tools/check_klipper_cfg.py`. Target check: `python3.8 tools/check_target.py`.
- Target: K1 Max, mipsel, CPython 3.8.2, pyserial 3.4, Jinja2 2.11.3 (`tools/target/k1max-klippy-env.txt`). Runtime code stays stdlib plus pyserial. No `from __future__ import annotations`.
- All Python versions: `uvx --with tox-uv tox -p auto` (3.8, 3.11 to 3.15, the printer's pins, coverage; reports in `reports/`).
- CI (`.github/workflows/ci.yml`) runs pre-commit, ruff lint (`tox -e lint`), tox per version, the target-board job, the config check and gitleaks. `test-report.yml` posts the results and coverage to PRs.

## Rules

- Primary target is Klipper. Kalico, Happy Hare and Spoolman compatibility matters too. Klipper G-code is not Marlin G-code. See [klipper-compat](.claude/skills/klipper-compat/SKILL.md).
- Every function that talks to the hardware needs a dump (a proxy capture, or the output of an existing gcode command) and a replay test built from it. See [cfs-hardware-debug](.claude/skills/cfs-hardware-debug/SKILL.md).
- Feed, rewind, motion and heater commands only with the user at the printer. Stop on the first error.
- After any test that heats the hotend or the bed, turn the heaters off and confirm `extruder.target` and `heater_bed.target` are 0.
- Slot 1 on the test box is out of service. Do not address it.
- Never write the printer password to a file or a commit.
