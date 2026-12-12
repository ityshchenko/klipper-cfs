"""[logic] Quiet mode (config/k1max/quiet_mode.cfg) and the CFS macros: the cut, cutter check,
purge and tool change keep the requested acceleration and speed (full force on the cutter lever),
Y is homed again after the cut when CFS_CUT_PARAMS.quiet_rehome_y is 1, the extruder and Z never go
into stealthChop, and the scaled limits never go below the Z limits. No capture: these send no CFS frames."""

import configparser
import os
import sys
import types

import pytest

serial_stub = types.ModuleType("serial")
serial_stub.Serial = object
serial_stub.SerialException = Exception
sys.modules.setdefault("serial", serial_stub)

from extras.creality_cfs import CfsConnection  # noqa: E402
from tests.capture_replay import FakeSensor  # noqa: E402
from tests.macro_runner import MacroRunner  # noqa: E402
from tests.test_structures import DummyConfig  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
K1MAX = os.path.join(ROOT, "config", "k1max")
QUIET_CFG = os.path.join(K1MAX, "quiet_mode.cfg")
POSITIONS = {
    "precut_x": 38.0,
    "precut_y": 230.0,
    "cut_x": 38.0,
    "cut_y": 306.0,
    "prechute_x": 185.0,
    "prechute_y": 292.5,
    "chute_x": 185.0,
    "chute_y": 305.5,
}
FULL = "SET_VELOCITY_LIMIT_BASE VELOCITY=800.0 ACCEL=5000.0 ACCEL_TO_DECEL=2500.0 SQUARE_CORNER_VELOCITY=5.0"
SCALED = "SET_VELOCITY_LIMIT_BASE VELOCITY=520.0 ACCEL=3250.0 ACCEL_TO_DECEL=1625.0 SQUARE_CORNER_VELOCITY=3.25"
STEALTH_Y = "SET_TMC_FIELD STEPPER=stepper_y FIELD=en_spreadcycle VALUE=0"


def _runner(quiet=True, homed="xyz", rehome=0):
    conn = CfsConnection(DummyConfig())
    conn._connected = True
    conn.printer.objects["filament_switch_sensor filament_sensor_2"] = FakeSensor()
    r = MacroRunner(
        conn,
        status={
            "extruder": {"temperature": 240.0, "target": 240.0, "can_extrude": True},
            "toolhead": {
                "homed_axes": homed,
                "position": [38.0, 230.0, 12.0, 0.0],
                "axis_maximum": {"x": 306.5, "y": 307.5, "z": 305.0},
                "max_velocity": 800.0,
                "max_accel": 5000.0,
                "max_accel_to_decel": 2500.0,
                "square_corner_velocity": 5.0,
            },
            "gcode_move": {"speed_factor": 0.8},
            # printer.cfg [printer]
            "configfile": {
                "settings": {
                    "printer": {
                        "max_velocity": 800.0,
                        "max_accel": 20000.0,
                        "max_z_velocity": 20.0,
                        "max_z_accel": 300.0,
                    }
                }
            },
            "cfs_positions": dict(POSITIONS),
            "gcode_button cfs_cut": {"state": "RELEASED"},
            "print_stats": {"state": "printing"},
            "pause_resume": {"is_paused": False},
        },
        extra_paths=[QUIET_CFG],
    )
    r.variables["CFS_STATE"]["cut_verified"] = True
    r.variables["CFS_CUT_PARAMS"]["quiet_rehome_y"] = rehome
    if quiet:
        r.run("QUIET_MODE ENABLE=1")
    r.other.clear()
    return r


def test_cut_runs_at_the_requested_limits_in_quiet_mode():
    r = _runner()
    r.run("CFS_CUT_FILAMENT ACCEL=7000")
    # Hold on: the requested limits, not the scaled ones; the cut accel is not scaled either.
    assert r.other[0] == FULL
    assert r.other[1] == "SET_VELOCITY_LIMIT_BASE ACCEL=7000.0"
    # Back to the requested accel, then scaled again.
    assert r.other[-2:] == ["SET_VELOCITY_LIMIT_BASE ACCEL=5000.0", SCALED]
    assert r.variables["QUIET_MODE"]["hold"] == 0
    assert r.variables["QUIET_MODE"]["req_accel"] == 5000.0
    assert r.variables["CFS_STATE"]["full_limits_owner"] == ""
    assert "G28 Y" not in r.other


def test_cut_without_quiet_mode_is_unchanged():
    r = _runner(quiet=False, rehome=1)
    r.run("CFS_CUT_FILAMENT")
    assert r.other[0] == "SET_VELOCITY_LIMIT_BASE ACCEL=5000.0"
    assert r.other[-1] == "SET_VELOCITY_LIMIT_BASE ACCEL=5000.0"
    assert "G28 Y" not in r.other
    assert r.variables["CFS_STATE"]["full_limits_owner"] == ""


def test_cut_homes_y_again_when_configured():
    r = _runner(rehome=1)
    r.run("CFS_CUT_FILAMENT")
    lines = r.other
    g28 = lines.index("G28 Y")
    # Lift first (Y homing crosses the bed), speed factor back, Y in stealthChop again, return.
    assert lines[g28 - 3 : g28] == ["G91", "G1 Z2.0 F600", "G90"]
    assert lines[g28 + 1] == "M220 S80.0"
    assert STEALTH_Y in lines[g28 + 2 :]
    assert "RESTORE_GCODE_STATE NAME=_CFS_REHOME_Y MOVE=1 MOVE_SPEED=200.0" in lines
    # Still at full limits while homing; scaled again only at the end.
    assert lines.index(SCALED) > g28
    assert any("Y homed again" in m for m in r.messages)


def test_rehome_needs_z_homed_to_lift():
    r = _runner(rehome=1, homed="xy")
    r.run("CFS_CUT_FILAMENT")
    assert "G28 Y" in r.other
    assert "G1 Z2.0 F600" not in r.other


def test_rehome_lift_is_clamped_to_z_max():
    r = _runner(rehome=1)
    r.extra_status["toolhead"]["position"][2] = 304.5
    r.run("CFS_CUT_FILAMENT")
    assert "G1 Z0.5 F600" in r.other


def test_cut_rehome0_skips_the_rehome():
    r = _runner(rehome=1)
    r.run("CFS_CUT_FILAMENT REHOME=0")
    assert "G28 Y" not in r.other


def test_cut_inside_a_change_keeps_the_change_hold():
    r = _runner()
    r.run("_CFS_FULL_LIMITS ENABLE=1 OWNER=change")
    r.other.clear()
    r.run("CFS_CUT_FILAMENT")
    assert FULL not in r.other and SCALED not in r.other
    assert r.variables["CFS_STATE"]["full_limits_owner"] == "change"
    assert r.variables["QUIET_MODE"]["hold"] == 1


def test_change_cut_stage_homes_y_after_the_retract():
    r = _runner(rehome=1)
    r.run("_CFS_FULL_LIMITS ENABLE=1 OWNER=change")
    st = r.variables["CFS_STATE"]
    st.update(change_stage="cut", change_spool=3, active_spool=2)
    r.scheduled["_CFS_CHANGE_NEXT"] = 0.1
    r.other.clear()
    r.run_delayed("_CFS_CHANGE_NEXT")
    lines = r.other
    retract = lines.index("G1 E-20.0 F360.0")
    assert lines.count("G28 Y") == 1
    assert retract < lines.index("G28 Y")
    assert st["change_stage"] == "rewind"


def test_change_abort_releases_the_hold():
    r = _runner()
    r.run("_CFS_FULL_LIMITS ENABLE=1 OWNER=change")
    r.other.clear()
    r.run("CFS_CHANGE_ABORT")
    assert SCALED in r.other
    assert r.variables["CFS_STATE"]["full_limits_owner"] == ""
    assert r.variables["QUIET_MODE"]["hold"] == 0


def test_slicer_limits_during_a_hold_are_not_scaled_but_kept():
    r = _runner()
    r.run("_CFS_FULL_LIMITS ENABLE=1 OWNER=change")
    r.other.clear()
    r.run("SET_VELOCITY_LIMIT ACCEL=8000")
    assert r.other == ["SET_VELOCITY_LIMIT_BASE ACCEL=8000.0"]
    assert r.variables["QUIET_MODE"]["req_accel"] == 8000.0


def test_quiet_mode_on_during_a_hold_keeps_the_requested_limits():
    r = _runner(quiet=False)
    r.run("_CFS_FULL_LIMITS ENABLE=1 OWNER=change")
    r.run("QUIET_MODE ENABLE=1")
    assert r.other[-4] == FULL


def test_extruder_never_goes_into_stealthchop():
    r = _runner(quiet=False)
    r.variables["QUIET_MODE"]["steppers"] = ["stepper_x", "stepper_y", "extruder"]
    r.run("QUIET_MODE ENABLE=1")
    assert not any("STEPPER=extruder" in line for line in r.other)
    assert STEALTH_Y in r.other
    assert any("extruder skipped" in m for m in r.messages)


def test_extruder_driver_config_is_spreadcycle():
    parser = configparser.RawConfigParser(
        strict=False, inline_comment_prefixes=("#", ";")
    )
    parser.read(os.path.join(K1MAX, "printer.cfg"), encoding="utf-8")
    assert parser.getfloat("tmc2209 extruder", "stealthchop_threshold") == 0
    steppers = [s for s in parser.sections() if s.startswith("tmc2209 ")]
    assert "tmc2209 extruder" in steppers


@pytest.mark.parametrize(
    "line, expected",
    [
        # 400 x 0.65 = 260 would be below max_z_accel 300: Z moves would get slower. Floor at 300.
        ("SET_VELOCITY_LIMIT ACCEL=400", "SET_VELOCITY_LIMIT_BASE ACCEL=300.0"),
        # A request below the Z limit is not raised: floor = min(request, Z limit).
        ("SET_VELOCITY_LIMIT ACCEL=250", "SET_VELOCITY_LIMIT_BASE ACCEL=250.0"),
        (
            "SET_VELOCITY_LIMIT ACCEL_TO_DECEL=400",
            "SET_VELOCITY_LIMIT_BASE ACCEL_TO_DECEL=300.0",
        ),
        # 25 x 0.65 = 16.25 would be below max_z_velocity 20.
        ("SET_VELOCITY_LIMIT VELOCITY=25", "SET_VELOCITY_LIMIT_BASE VELOCITY=20.0"),
        # Above the Z limits: plain scaling.
        ("SET_VELOCITY_LIMIT ACCEL=8000", "SET_VELOCITY_LIMIT_BASE ACCEL=5200.0"),
        ("M204 S400", "SET_VELOCITY_LIMIT_BASE ACCEL=300.0"),
    ],
)
def test_scaled_limits_never_go_below_the_z_limits(line, expected):
    r = _runner()
    r.run(line)
    assert r.other == [expected]


def test_z_driver_never_goes_into_stealthchop():
    r = _runner(quiet=False)
    r.variables["QUIET_MODE"]["steppers"] = ["stepper_x", "stepper_y", "stepper_z"]
    r.run("QUIET_MODE ENABLE=1")
    assert not any("STEPPER=stepper_z" in line for line in r.other)
    assert any("stepper_z skipped" in m for m in r.messages)


def test_z_driver_config_is_spreadcycle():
    parser = configparser.RawConfigParser(
        strict=False, inline_comment_prefixes=("#", ";")
    )
    parser.read(os.path.join(K1MAX, "printer.cfg"), encoding="utf-8")
    assert parser.getfloat("tmc2209 stepper_z", "stealthchop_threshold") == 0
