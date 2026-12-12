"""[logic] The cleaned factory files in config/k1max/ (printer.cfg, gcode_macro.cfg) call no
box_wrapper command, leave PAUSE / RESUME / CANCEL_PRINT to config/print_control.cfg, and keep
only what slicer G-code, sensorless.cfg and virtual_sdcard.py call: prints start from Moonraker /
Mainsail only, never from the Creality screen (master-server). M106 / M107 are rendered."""

import configparser
import glob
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
MARLIN_CFG = os.path.join(K1MAX, "marlin_compat.cfg")
QUIET_CFG = os.path.join(K1MAX, "quiet_mode.cfg")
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
    "M191",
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


def test_k1max_files_pass_the_checker():
    assert cfg.check([MACROS_CFG, MARLIN_CFG, QUIET_CFG]) == []
    assert cfg.main([]) == 0


def test_printer_cfg_includes_quiet_mode_and_offers_marlin_compat():
    with open(PRINTER_CFG, encoding="utf-8") as f:
        text = f.read()
    assert "\n[include quiet_mode.cfg]\n" in text
    assert "\n#[include marlin_compat.cfg]\n" in text


def test_no_config_changes_motor_current():
    # Only sensorless homing (sensorless.cfg, on the printer) may change currents.
    paths = sorted(glob.glob(os.path.join(cfg.ROOT, "config", "*.cfg")))
    paths += sorted(glob.glob(os.path.join(K1MAX, "*.cfg")))
    for path in paths:
        assert "SET_TMC_CURRENT" not in _code(path), path


def _status(**extra):
    status = {"output_pin fan%d" % i: {"value": 0.0} for i in range(3)}
    status["configfile"] = {
        "settings": {
            "temperature_fan chamber_fan": {
                "min_temp": 0.0,
                "max_temp": 70.0,
                "target_temp": 35.0,
            }
        }
    }
    status["toolhead"] = {"max_accel": 5000.0, "homed_axes": "xyz"}
    status.update(extra)
    return status


@pytest.fixture
def runner():
    conn = CfsConnection(DummyConfig())
    return MacroRunner(
        conn, status=_status(), extra_paths=[MACROS_CFG, MARLIN_CFG, QUIET_CFG]
    )


@pytest.mark.parametrize(
    "line, expected",
    [
        ("M106 S255", ["SET_PIN PIN=fan0 VALUE=255.0"]),
        ("M106", ["SET_PIN PIN=fan0 VALUE=255.0"]),
        ("M106 P2 S0", ["SET_PIN PIN=fan2 VALUE=0"]),
        # Factory mapping: fan1_min 50 + (255 - 50) / 255 * 51 = 91.
        ("M106 P1 S51", ["SET_PIN PIN=fan1 VALUE=91.0"]),
        # Orca's exhaust fan (P3) is not a K1 fan: ignored, not sent to the part fan as the factory did.
        ("M106 P3 S153", []),
        ("M106 P5 S255", []),
    ],
)
def test_m106(runner, line, expected):
    runner.run(line)
    assert runner.other == expected


def test_m106_ignored_fan_is_reported(runner):
    runner.run("M106 P3 S153")
    assert any("M106 P3: no such fan" in m for m in runner.messages)


@pytest.mark.parametrize(
    "line, expected",
    [
        ("M107", ["SET_PIN PIN=fan0 VALUE=0", "SET_PIN PIN=fan2 VALUE=0"]),
        ("M107 P1", ["SET_PIN PIN=fan1 VALUE=0"]),
        ("M107 P3", []),
    ],
)
def test_m107(runner, line, expected):
    runner.run(line)
    assert runner.other == expected


@pytest.mark.parametrize(
    "line, target",
    [
        ("M141 S45", "45.0"),
        # Orca's end of print: back to the configured target, not 0 (0 would run the exhaust always).
        ("M141 S0", "35.0"),
        ("M141", "35.0"),
        # Clamped to the fan's max_temp: SET_TEMPERATURE_FAN_TARGET would reject 90 and stop the print.
        ("M141 S90", "70.0"),
    ],
)
def test_m141_sets_the_exhaust_fan_target(runner, line, target):
    runner.run(line)
    assert runner.other == [
        "SET_TEMPERATURE_FAN_TARGET TEMPERATURE_FAN=chamber_fan TARGET=%s" % target
    ]


def test_m191_sets_the_target_and_does_not_wait_by_default(runner):
    runner.run("M191 S40")
    assert runner.other == [
        "SET_TEMPERATURE_FAN_TARGET TEMPERATURE_FAN=chamber_fan TARGET=40.0"
    ]


def test_m191_waits_when_enabled(runner):
    runner.variables["M191"]["wait"] = 1
    runner.run("M191 S40")
    assert runner.other == [
        "SET_TEMPERATURE_FAN_TARGET TEMPERATURE_FAN=chamber_fan TARGET=40.0",
        'TEMPERATURE_WAIT SENSOR="temperature_fan chamber_fan" MINIMUM=38.0',
    ]


@pytest.mark.parametrize(
    "line, expected",
    [
        # Orca's Marlin flavor: M205 X<jerk> Y<jerk>.
        ("M205 X8 Y10", ["SET_VELOCITY_LIMIT SQUARE_CORNER_VELOCITY=8.0"]),
        ("M205 Y6", ["SET_VELOCITY_LIMIT SQUARE_CORNER_VELOCITY=6.0"]),
        # Junction deviation 0.013 at 5000 mm/s^2: sqrt(0.013 * 5000 / 0.41421356) = 12.527.
        ("M205 J0.013", ["SET_VELOCITY_LIMIT SQUARE_CORNER_VELOCITY=12.527"]),
        ("M205 S0 T0", []),
        # Orca's Marlin 2 flavor: M900 K<pa> T<tool>.
        ("M900 K0.04 T0", ["SET_PRESSURE_ADVANCE ADVANCE=0.04"]),
        ("M900 K0.04", ["SET_PRESSURE_ADVANCE ADVANCE=0.04"]),
        ("M900 K0.04 T1", []),
        ("M900 L0", []),
    ],
)
def test_marlin_compat(runner, line, expected):
    runner.run(line)
    assert runner.other == expected


def test_quiet_mode_writes_only_the_chopper_mode(runner):
    runner.run("QUIET_MODE ENABLE=1")
    assert runner.variables["QUIET_MODE"]["enabled"] == 1
    assert runner.other == [
        "M400",
        "SET_TMC_FIELD STEPPER=stepper_x FIELD=en_spreadcycle VALUE=0",
        "SET_TMC_FIELD STEPPER=stepper_y FIELD=en_spreadcycle VALUE=0",
    ]
    runner.other.clear()
    runner.run("QUIET_MODE ENABLE=0")
    assert runner.variables["QUIET_MODE"]["enabled"] == 0
    assert runner.other == [
        "M400",
        "SET_TMC_FIELD STEPPER=stepper_x FIELD=en_spreadcycle VALUE=1",
        "SET_TMC_FIELD STEPPER=stepper_y FIELD=en_spreadcycle VALUE=1",
    ]


def _start_print(runner):
    runner.extra_status["bed_mesh"] = {"profile_name": "default"}
    runner.run("START_PRINT BED_TEMP=60 EXTRUDER_TEMP=200")
    return runner.other


def test_start_print_applies_quiet_mode_after_homing(runner):
    runner.variables["QUIET_MODE"]["enabled"] = 1
    lines = _start_print(runner)
    quiet = lines.index("SET_TMC_FIELD STEPPER=stepper_x FIELD=en_spreadcycle VALUE=0")
    assert lines.index("G28") < quiet < lines.index("M190 S60.0")


def test_start_print_leaves_the_drivers_alone_when_quiet_mode_is_off(runner):
    assert not any("SET_TMC_FIELD" in line for line in _start_print(runner))


def test_start_print_without_quiet_mode_cfg():
    runner = MacroRunner(CfsConnection(DummyConfig()), status=_status())
    assert not any("SET_TMC_FIELD" in line for line in _start_print(runner))
