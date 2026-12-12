"""[logic] Command and macro names stay clear of Klipper, Spoolman and Happy Hare.

Every gcode_macro and driver command starts with CFS_ (internal: _CFS_). The only
exceptions are the slicer hooks START_PRINT / END_PRINT (config/start_print.cfg),
T0..T3 (config/cfs_tools.cfg, optional; Happy Hare provides its own Tx) and the
Klipper PAUSE / RESUME / CANCEL_PRINT wrappers (config/print_control.cfg, optional,
always with rename_existing).
"""

import glob
import os
import re
import sys
import types

serial_stub = types.ModuleType("serial")
serial_stub.Serial = object
serial_stub.SerialException = Exception
sys.modules.setdefault("serial", serial_stub)

from extras.creality_cfs import CfsConnection  # noqa: E402
from tests.test_structures import DummyConfig  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SLICER_HOOKS = {
    "start_print.cfg": {"START_PRINT", "END_PRINT"},
    "cfs_tools.cfg": {"T0", "T1", "T2", "T3"},
    "print_control.cfg": {"PAUSE", "RESUME", "CANCEL_PRINT"},
}
WRAPPERS = {
    "PAUSE": "PAUSE_BASE",
    "RESUME": "RESUME_BASE",
    "CANCEL_PRINT": "CANCEL_PRINT_BASE",
}
# Moonraker's Spoolman macros, and names Happy Hare or the clients own.
FOREIGN = {"SET_ACTIVE_SPOOL", "CLEAR_ACTIVE_SPOOL"}
SECTION = re.compile(r"^\[(gcode_macro|delayed_gcode) +([^\]]+)\]", re.M)


def _sections():
    for path in sorted(glob.glob(os.path.join(ROOT, "config", "*.cfg"))):
        with open(path) as f:
            for kind, name in SECTION.findall(f.read()):
                yield os.path.basename(path), kind, name.strip().upper()


def test_macros_are_prefixed():
    bad = []
    for fname, _kind, name in _sections():
        if name in SLICER_HOOKS.get(fname, set()):
            continue
        if not (name.startswith("CFS_") or name.startswith("_CFS_")):
            bad.append("%s: %s" % (fname, name))
    assert bad == []


def test_no_foreign_names_and_no_mmu_names():
    names = {name for _f, _k, name in _sections()}
    assert not names & FOREIGN
    assert not [n for n in names if n.startswith(("MMU_", "_MMU_"))]


def test_tool_macros_only_in_the_optional_include():
    tools = {n for f, _k, n in _sections() if re.match(r"^T\d+$", n)}
    where = {f for f, _k, n in _sections() if n in tools}
    assert tools == {"T0", "T1", "T2", "T3"}
    assert where == {"cfs_tools.cfg"}


def test_driver_commands_are_prefixed():
    conn = CfsConnection(DummyConfig())
    names = set(conn.printer.gcode.commands)
    assert names and all(n.startswith("CFS_") for n in names), sorted(names)
    # The only non-CFS_ names are Klipper's own sensor commands, as mux values.
    assert set(conn.printer.gcode.mux) == {
        ("QUERY_FILAMENT_SENSOR", "SENSOR"),
        ("SET_FILAMENT_SENSOR", "SENSOR"),
    }


def test_klipper_wrappers_keep_the_builtin():
    # PAUSE/RESUME/CANCEL_PRINT only wrap Klipper's pause_resume: each one renames the
    # built-in and calls it.
    path = os.path.join(ROOT, "config", "print_control.cfg")
    with open(path) as f:
        text = f.read()
    for name, base in WRAPPERS.items():
        block = text.split("[gcode_macro %s]" % name, 1)[1].split("\n[", 1)[0]
        assert "rename_existing: %s" % base in block
        assert base in block.split("gcode:", 1)[1]
