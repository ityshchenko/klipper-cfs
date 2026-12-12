"""[logic] The cleaned factory files in config/k1max/ (printer.cfg, gcode_macro.cfg) call no
box_wrapper command, leave PAUSE / RESUME / CANCEL_PRINT to config/print_control.cfg, and keep
the macros the Creality screen (master-server) and virtual_sdcard.py call. Static only: the
factory macros are not rendered."""

import configparser
import os
import re
import sys
import types

serial_stub = types.ModuleType("serial")
serial_stub.Serial = object
serial_stub.SerialException = Exception
sys.modules.setdefault("serial", serial_stub)

from tools import check_klipper_cfg as cfg  # noqa: E402

K1MAX = os.path.join(cfg.ROOT, "config", "k1max")
PRINTER_CFG = os.path.join(K1MAX, "printer.cfg")
MACROS_CFG = os.path.join(K1MAX, "gcode_macro.cfg")
PRINT_CONTROL = os.path.join(cfg.ROOT, "config", "print_control.cfg")
# box_wrapper / filament_rack_wrapper commands and the [box] section.
BLOB = re.compile(
    r"\bBOX_[A-Z_]+|\bDO_AFTER_PAUSE\b|printer\.box\b|\['box'\]|\[\"box\"\]"
)
# Called by name from /usr/bin/master-server (strings) or klippy/extras/virtual_sdcard.py.
CALLED_BY_FIRMWARE = {
    "ACCURATE_G28",
    "G29",
    "Qmode",
    "Qmode_exit",
    "PRINT_PREPARED",
    "WAIT_TEMP_END",
    "QUIT_MATERIAL",
    "PRINT_CALIBRATION",
    "LOAD_MATERIAL",
    "INPUTSHAPER",
    "FIRST_FLOOR_RESUME",
    "FIRST_FLOOR_PAUSE",
    "END_PRINT_POINT_WITHOUT_LIFTING",
}
REMOVED = {
    "PAUSE",
    "RESUME",
    "CANCEL_PRINT",
    "END_PRINT_NO_M84",
    "END_PRINT_POINT",
    "WAIT_PAUSE",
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


def test_keeps_the_macros_the_firmware_calls():
    assert CALLED_BY_FIRMWARE <= _macros(MACROS_CFG)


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
