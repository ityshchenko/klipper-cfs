"""[logic] The cleaned factory files in config/k1max/ (printer.cfg, gcode_macro.cfg) call no
box_wrapper command, leave PAUSE / RESUME / CANCEL_PRINT to config/print_control.cfg, and keep
only what slicer G-code, sensorless.cfg and virtual_sdcard.py call: prints start from Moonraker /
Mainsail only, never from the Creality screen (master-server). M106 / M107 are rendered."""

import configparser
import os
import re
import sys
import types

import pytest

serial_stub = types.ModuleType("serial")
serial_stub.Serial = object
serial_stub.SerialException = Exception
sys.modules.setdefault("serial", serial_stub)

from extras.creality_cfs import CfsConnection  # noqa: E402
from tests.macro_runner import MacroRunner  # noqa: E402
from tests.test_structures import DummyConfig  # noqa: E402
from tools import check_klipper_cfg as cfg  # noqa: E402

K1MAX = os.path.join(cfg.ROOT, "config", "k1max")
PRINTER_CFG = os.path.join(K1MAX, "printer.cfg")
MACROS_CFG = os.path.join(K1MAX, "gcode_macro.cfg")
PRINT_CONTROL = os.path.join(cfg.ROOT, "config", "print_control.cfg")
# box_wrapper / filament_rack_wrapper commands and the [box] section.
BLOB = re.compile(
    r"\bBOX_[A-Z_]+|\bDO_AFTER_PAUSE\b|printer\.box\b|\['box'\]|\[\"box\"\]"
)
# Prints start from Moonraker / Mainsail only; the Creality screen (master-server) does not.
# Kept: called by slicer G-code, sensorless.cfg (PRINTER_PARAM) or klippy/extras/virtual_sdcard.py.
KEPT = {
    "PRINTER_PARAM",
    "M106",
    "M107",
    "M141",
    "M205",
    "M900",
    "END_PRINT_POINT_WITHOUT_LIFTING",
}
REMOVED = {
    "PAUSE",
    "RESUME",
    "CANCEL_PRINT",
    "END_PRINT_NO_M84",
    "END_PRINT_POINT",
    "WAIT_PAUSE",
    "QMODE",
    "QMODE_EXIT",
    "M204",
    "LOAD_MATERIAL",
    "QUIT_MATERIAL",
    "FIRST_FLOOR_PAUSE",
    "FIRST_FLOOR_RESUME",
    "PRINT_PREPARED",
    "PRINT_CALIBRATION",
    "G29",
    "INPUTSHAPER",
}


def _code(path):
    # Comment lines may name the removed commands; only the config itself counts.
    with open(path, encoding="utf-8") as f:
        return "\n".join(
            line for line in f.read().splitlines() if not line.lstrip().startswith("#")
        )


def _parse(path):
    parser = configparser.RawConfigParser(
        strict=False, inline_comment_prefixes=("#", ";")
    )
    parser.read(path, encoding="utf-8")
    return parser


def _macros(path):
    return {
        s.split(None, 1)[1]
        for s in _parse(path).sections()
        if s.startswith("gcode_macro ")
    }


def test_no_blob_commands():
    for path in (PRINTER_CFG, MACROS_CFG):
        assert BLOB.findall(_code(path)) == [], path


def test_pause_resume_cancel_come_from_print_control():
    macros = _macros(MACROS_CFG)
    assert macros & REMOVED == set()
    assert {"PAUSE", "RESUME", "CANCEL_PRINT"} <= _macros(PRINT_CONTROL)


def test_keeps_only_what_slicer_klipper_and_virtual_sdcard_call():
    assert _macros(MACROS_CFG) == KEPT
    assert "delayed_gcode" not in _code(MACROS_CFG)


def test_no_screen_only_commands():
    # custom_macro's CX_* and SET_QMODE_FLAG, CXSAVE_CONFIG, prtouch NOZZLE_CLEAR: screen flows only.
    code = _code(MACROS_CFG)
    for name in (
        "CX_",
        "SET_QMODE_FLAG",
        "CXSAVE_CONFIG",
        "NOZZLE_CLEAR",
        "custom_macro",
    ):
        assert name not in code


def test_end_print_point_reads_the_new_pause_variable():
    body = _parse(MACROS_CFG).get(
        "gcode_macro END_PRINT_POINT_WITHOUT_LIFTING", "gcode"
    )
    assert 'printer["gcode_macro PAUSE"].retract' in body
    assert 'PAUSE"].extrude' not in body


def test_printer_cfg_owns_firmware_retraction():
    printer = _parse(PRINTER_CFG)
    assert printer.has_section("firmware_retraction")
    assert printer.has_section("pause_resume")
    assert "BOX_" not in printer.get(
        "filament_switch_sensor filament_sensor_2", "runout_gcode"
    )
    # One owner: Klipper merges duplicate sections, so a second copy would hide edits.
    assert not _parse(PRINT_CONTROL).has_section("firmware_retraction")


def test_clean_macros_pass_the_checker():
    assert cfg.check([MACROS_CFG]) == []
    assert cfg.main([]) == 0


@pytest.fixture
def runner():
    conn = CfsConnection(DummyConfig())
    status = {"output_pin fan%d" % i: {"value": 0.0} for i in range(3)}
    return MacroRunner(conn, status=status, extra_paths=[MACROS_CFG])


@pytest.mark.parametrize(
    "line, expected",
    [
        ("M106 S255", "SET_PIN PIN=fan0 VALUE=255.0"),
        ("M106", "SET_PIN PIN=fan0 VALUE=255.0"),
        ("M106 P2 S0", "SET_PIN PIN=fan2 VALUE=0"),
        # Factory mapping: fan1_min 50 + (255 - 50) / 255 * 51 = 91.
        ("M106 P1 S51", "SET_PIN PIN=fan1 VALUE=91.0"),
        # P beyond PRINTER_PARAM.fans falls back to the part fan, as in the factory macro.
        ("M106 P5 S255", "SET_PIN PIN=fan0 VALUE=255.0"),
    ],
)
def test_m106_maps_like_the_factory_macro(runner, line, expected):
    runner.run(line)
    assert runner.other == [expected]


def test_m107_turns_off_part_and_side_fans(runner):
    runner.run("M107")
    assert runner.other == ["SET_PIN PIN=fan0 VALUE=0", "SET_PIN PIN=fan2 VALUE=0"]
