# Klipper-CFS Development Guide

## Build & Configuration

This is a Klipper plugin (not a standalone application). The single source module lives at `extras/creality_cfs.py` and is loaded by Klipper's `load_config()` entry point.

- **Python**: ≥3.9 (declared in `pyproject.toml`).
- **Runtime dependency**: `pyserial ≥3.5` (RS485 communication).
- **Dev dependencies** (install with `uv sync --extra dev` or `pip install -e ".[dev]"`): `pytest`, `typer`, `typing-extensions`.
- **No standalone build step** — the module is copied/symlinked into a Klipper `extras/` directory on the printer host.

## Testing

### Running tests

```bash
# Using the project venv directly:
.venv/bin/python -m pytest -v --override-ini="pythonpath=."

# Or via uv (no venv needed):
uv run --no-project --with pytest --with pyserial pytest -v --override-ini="pythonpath=."
```

> **Important:** The `pythonpath` override is required. `pyproject.toml` sets `pythonpath = ["extras"]`, but test imports use the `extras.creality_cfs` qualified path, so the project root (`.`) must be on the path. Use `--override-ini="pythonpath=."` until the config is corrected.

### Writing new tests

1. Place test files in `tests/` with the `test_` prefix.
2. **Stub the `serial` module before importing project code.** `creality_cfs` imports `serial` at module level, which is unavailable in a test environment without real hardware. Every test module must begin with:

```python
import sys, types

serial_stub = types.ModuleType('serial')
serial_stub.Serial = object
serial_stub.SerialException = Exception
sys.modules.setdefault('serial', serial_stub)
```

3. After the stub, import what you need:

```python
from extras.creality_cfs import CfsConnection, _crc8, _to_hex
```

4. To test `CfsConnection`, instantiate it with a `DummyConfig` object that mimics Klipper's config API. See `tests/test_structures.py` for the full set of dummy classes (`DummyConfig`, `DummyPrinter`, `DummyReactor`, `DummyGcode`, `DummyCmd`).

### Example: minimal test

```python
"""Test CRC8 utility."""
import sys, types

serial_stub = types.ModuleType('serial')
serial_stub.Serial = object
serial_stub.SerialException = Exception
sys.modules.setdefault('serial', serial_stub)

from extras.creality_cfs import _crc8, _to_hex

def test_crc8_known_value():
    assert _crc8(bytes([0x03, 0xFF, 0x0A])) == 0x5C

def test_to_hex_formatting():
    assert _to_hex(b'\xDE\xAD') == 'DEAD'
```

## Code Style

- **No type annotations at runtime** — the module avoids `from __future__ import annotations` and typing imports to stay compatible with Klipper's embedded Python environments.
- **Percent-formatting** (`'%s' % val`) is used throughout instead of f-strings or `.format()`, following Klipper's own style.
- **Docstrings**: module-level only; methods use a `cmd_*_help` class attribute string instead of a docstring for gcode command descriptions.
- **Private helpers** are prefixed with `_` (e.g., `_crc8`, `_to_hex`, `_build_frame`).
- **Single-module architecture**: all protocol logic, frame parsing, CRC, and gcode command handlers live in one file (`extras/creality_cfs.py`).

## Protocol Notes

- CFS communicates over RS485 at 230400 baud.
- Frame format: `0xF7 | addr | length | status | fn | data... | crc8`.
- CRC8 polynomial is `0x07`, computed over `length + status + fn + data` (everything between `addr` and `crc` bytes).
- `_build_frame()` constructs outbound frames; `_parse_frame()` validates and destructures inbound ones.
