"""[logic] PAUSE / RESUME / CANCEL_PRINT / END_PRINT (config/print_control.cfg,
config/start_print.cfg) run with Klipper commands only, and the CFS change keeps
runout off while it cuts and rewinds. No capture: these send no CFS frames."""

import sys
import types

import pytest

serial_stub = types.ModuleType("serial")
serial_stub.Serial = object
serial_stub.SerialException = Exception
sys.modules.setdefault("serial", serial_stub)

from extras.creality_cfs import CfsConnection  # noqa: E402
from tests.capture_replay import FakeSensor  # noqa: E402
from tests.macro_runner import MacroError, MacroRunner  # noqa: E402
from tests.test_structures import DummyConfig  # noqa: E402

# Commands that exist only with the Creality blobs or the factory macros.
FACTORY = (
    "BOX_",
    "DO_AFTER_PAUSE",
    "END_PRINT_POINT",
    "END_PRINT_NO_M84",
    "M107 P",
    "PRINTER_PARAM",
)


@pytest.fixture
def conn():
    c = CfsConnection(DummyConfig())
    c._connected = True
    c.printer.objects["filament_switch_sensor filament_sensor_2"] = FakeSensor()
    return c


def _runner(
    conn,
    paused=False,
    printing=True,
    homed="xyz",
    pos=(150.0, 150.0, 5.0),
    temp=220.0,
    target=220.0,
):
    return MacroRunner(
        conn,
        status={
            "extruder": {
                "temperature": temp,
                "target": target,
                "can_extrude": temp >= 170,
            },
            "toolhead": {
                "homed_axes": homed,
                "position": [pos[0], pos[1], pos[2], 0.0],
                "axis_maximum": {"x": 306.5, "y": 307.5, "z": 305.0},
                "max_accel": 5000.0,
                "max_velocity": 300.0,
            },
            "pause_resume": {"is_paused": paused},
            "print_stats": {
                "state": "paused" if paused else ("printing" if printing else "standby")
            },
            "configfile": {
                "settings": {
                    "printer": {"max_accel": 20000.0},
                    "extruder": {"min_extrude_temp": 170.0},
                }
            },
            "cfs_positions": {
                "precut_x": 38.0,
                "precut_y": 230.0,
                "cut_x": 38.0,
                "cut_y": 306.0,
                "prechute_x": 185.0,
                "prechute_y": 292.5,
                "chute_x": 185.0,
                "chute_y": 305.5,
            },
            "output_pin fan0": {"value": 1.0},
            "output_pin fan1": {"value": 0.5},
            "output_pin fan2": {"value": 0.0},
            "filament_switch_sensor filament_sensor": {
                "filament_detected": True,
                "enabled": True,
            },
            "exclude_object": {},
            "gcode_button cfs_cut": {"state": "RELEASED"},
        },
    )


def _no_factory(lines):
    bad = [line for line in lines if line.upper().startswith(FACTORY)]
    assert bad == []


def test_pause_saves_retracts_lifts_and_parks(conn):
    r = _runner(conn)
    r.run("PAUSE")
    assert r.other[0] == "PAUSE_BASE"
    assert "G1 E-1.0 F2100" in r.other
    assert "G1 Z10.0 F600" in r.other
    assert "G1 X296.5 Y153.75 F6000" in r.other  # factory point: X max - 10, Y middle
    assert r.variables["PAUSE"]["saved_temp"] == 220.0
    _no_factory(r.other)


def test_pause_does_not_move_unhomed_axes_and_clamps_z(conn):
    r = _runner(conn, homed="", pos=(0, 0, 0))
    r.run("PAUSE")
    assert not [line for line in r.other if line.startswith(("G1 X", "G1 Z"))]
    r = _runner(conn, pos=(150.0, 150.0, 300.0))
    r.run("PAUSE")
    assert "G1 Z5.0 F600" in r.other  # 305 - 300


def test_pause_when_paused_does_nothing(conn):
    r = _runner(conn, paused=True)
    r.run("PAUSE")
    assert r.other == []


def test_resume_reheats_backs_off_the_chute_and_unretracts(conn):
    r = _runner(conn, paused=True, pos=(185.0, 292.5, 15.0), temp=150.0, target=0.0)
    r.variables["PAUSE"]["saved_temp"] = 240.0
    r.run("RESUME VELOCITY=100")
    assert r.other[0] == "M109 S240.0"
    assert "G1 Y200.0 F6000" in r.other  # precut_y - 30
    assert r.other.index("G1 E1.0 F2100") > r.other.index("M109 S240.0")
    assert r.other[-1] == "RESUME_BASE VELOCITY=100"
    _no_factory(r.other)


def test_resume_when_not_paused_does_nothing(conn):
    r = _runner(conn)
    r.run("RESUME")
    assert r.other == []


def test_cancel_stops_a_cfs_change_and_turns_runout_back_on(conn):
    r = _runner(conn, paused=True)
    st = r.variables["CFS_STATE"]
    st.update(change_stage="feed_wait", change_sensors_off=1)
    r.run("CANCEL_PRINT")
    assert st["change_stage"] == ""
    assert st["change_sensors_off"] == 0
    assert "SET_FILAMENT_SENSOR SENSOR=filament_sensor_2 ENABLE=1" in r.other
    assert not [
        line for line in r.other if line.startswith("G1 E-")
    ]  # paused: no 2nd retract
    assert "TURN_OFF_HEATERS" in r.other
    assert r.other[-1] == "CANCEL_PRINT_BASE"
    _no_factory(r.other)


def test_end_print_uses_klipper_commands_only(conn):
    r = _runner(conn)
    r.run("END_PRINT")
    for line in (
        "TURN_OFF_HEATERS",
        "SET_PIN PIN=fan0 VALUE=0",
        "SET_PIN PIN=fan2 VALUE=0",
        "M220 S100",
        "SET_VELOCITY_LIMIT ACCEL=20000.0",
        "EXCLUDE_OBJECT_RESET",
    ):
        assert line in r.other
    assert r.other[-1] == "M84"
    _no_factory(r.other)


def test_failed_cfs_step_pauses_a_running_print(conn):
    r = _runner(conn)
    with pytest.raises(MacroError, match="boom"):
        r.run('_CFS_FAIL MSG="boom"')
    assert "PAUSE_BASE" in r.other


def test_failed_cfs_step_outside_a_print_only_raises(conn):
    r = _runner(conn, printing=False)
    with pytest.raises(MacroError, match="boom"):
        r.run('_CFS_FAIL MSG="boom"')
    assert "PAUSE_BASE" not in r.other


def test_change_turns_runout_off_and_back_on(conn):
    # The change starts with runout off for both sensors and turns it on at the end.
    r = _runner(conn)
    r.variables["CFS_STATE"]["active_spool"] = 3
    r.run("CFS_CHANGE_SPOOL SPOOL=4 DONT_PURGE=1")
    assert "SET_FILAMENT_SENSOR SENSOR=filament_sensor ENABLE=0" in r.other
    assert "SET_FILAMENT_SENSOR SENSOR=filament_sensor_2 ENABLE=0" in r.other
    assert r.variables["CFS_STATE"]["change_sensors_off"] == 1
    r.variables["CFS_STATE"]["change_stage"] = "done"
    r.run("_CFS_CHANGE_STEP")
    assert "SET_FILAMENT_SENSOR SENSOR=filament_sensor_2 ENABLE=1" in r.other
    assert r.variables["CFS_STATE"]["change_sensors_off"] == 0


def test_end_print_reports_cfs_filament_usage(conn):
    # [logic] _CFS_PRINT_END runs CFS_USAGE SYNC=1 (measuring wheel usage).
    conn._wheel_slot = 2
    conn._note_wheel(0.0)
    conn._note_wheel(-1000.0)
    r = _runner(conn)
    r.run("END_PRINT")
    usage = [m for m in r.messages if m.startswith("cfs usage:")]
    assert usage and "slot 2 1000.0 mm 2.98 g" in usage[-1]


# --- CFS_CHANGE_SPOOL in a print (driver runner) -------------------------------


class _Stats:
    """print_stats for the driver, which reads it as a Klipper object."""

    def __init__(self, runner):
        self.runner = runner

    def get_status(self, eventtime):
        return self.runner.extra_status["print_stats"]


def _change_runner(conn, **kw):
    r = _runner(conn, **kw)
    conn.printer.objects["print_stats"] = _Stats(r)
    r.run_change = True
    return r


def test_change_error_in_a_print_pauses_instead_of_ending_it(conn):
    # [logic] Klipper's print loop ends the print on any gcode error (also the
    # Creality virtual_sdcard.py). A change that fails inside the T line pauses,
    # reports with "!!" and returns, so the print can be resumed.
    r = _change_runner(conn, temp=25.0, target=25.0)
    r.run("CFS_CHANGE_SPOOL SPOOL=3")
    st = r.variables["CFS_STATE"]
    assert "PAUSE_BASE" in r.other
    assert [m for m in r.messages if m.startswith("!! CFS_CHANGE_SPOOL: nozzle 25 C")]
    assert st["change_failed"] == 3 and st["change_stage"] == ""


def test_change_error_outside_a_print_raises(conn):
    # [logic] From the console the error is raised as before; nothing to resume.
    r = _change_runner(conn, printing=False, temp=25.0, target=25.0)
    with pytest.raises(MacroError, match="below the purge minimum"):
        r.run("CFS_CHANGE_SPOOL SPOOL=3")
    assert "PAUSE_BASE" not in r.other
    assert r.variables["CFS_STATE"]["change_failed"] == 0


def test_change_already_active_returns_at_once(conn):
    # [logic] Orca repeats the current tool: no stage, no move.
    r = _change_runner(conn, temp=240.0, target=240.0)
    r.variables["CFS_STATE"]["active_spool"] = 2
    r.run("CFS_CHANGE_SPOOL SPOOL=2")
    assert r.other == [] and "CFS: spool 2 already active" in r.messages


def test_resume_refuses_after_a_failed_change(conn):
    # [logic] The file would go on after the T line with the wrong spool.
    r = _runner(conn, paused=True)
    r.variables["CFS_STATE"]["change_failed"] = 3
    r.run("RESUME")
    assert "RESUME_BASE" not in " ".join(r.other)
    assert [m for m in r.messages if "change to spool 3 failed" in m]


def test_failed_change_runs_again_for_the_already_active_spool(conn):
    # [logic] A feed failure leaves the new spool active; T for it must retry.
    r = _runner(conn, paused=True, temp=240.0, target=240.0)
    st = r.variables["CFS_STATE"]
    st.update(active_spool=3, change_failed=3)
    r.run("CFS_CHANGE_SPOOL SPOOL=3")
    assert st["change_stage"] == "start"


def test_change_abort_forgets_the_failed_change(conn):
    r = _runner(conn, paused=True)
    st = r.variables["CFS_STATE"]
    st["change_failed"] = 3
    r.run("CFS_CHANGE_ABORT")
    assert st["change_failed"] == 0


def test_cutter_check_finishes_inside_the_command(conn):
    # [logic] The finish used to be a delayed_gcode, so a print file went on with
    # the head at CUT. It now runs in CFS_CHECK_CUTTER and reads the button object.
    r = _runner(conn)
    r.extra_status["gcode_button cfs_cut"] = {"state": "PRESSED"}
    r.run("CFS_CHECK_CUTTER")
    st = r.variables["CFS_STATE"]
    assert st["cut_verified"] is True
    assert "_CFS_CUTTER_CHECK_FINISH" not in r.scheduled
    assert r.other[-3:] == [
        "G1 Y230.0 F12000.0",
        "M400",
        "SET_VELOCITY_LIMIT ACCEL=5000.0",
    ]
    assert "Cutter OK for this boot" in r.messages[-1]


def test_cutter_check_failure_in_a_print_pauses_without_raising(conn):
    # [logic] An error would end the print (heaters on); pause and report instead.
    r = _runner(conn)
    r.run("CFS_CHECK_CUTTER")
    st = r.variables["CFS_STATE"]
    assert st["cut_verified"] is False and st["error"] == "cutter_check"
    assert "PAUSE_BASE" in r.other
    assert [m for m in r.messages if m.startswith("!! CFS_CHECK_CUTTER")]


def test_cutter_check_reads_the_switch_after_a_real_wait(conn):
    # [logic] G4 only moves the planned print time (toolhead.dwell on the
    # printer); the finish must render after G4 and M400, at CUT.
    r = _runner(conn)
    r.extra_status["gcode_button cfs_cut"] = {"state": "PRESSED"}
    r.run("CFS_CHECK_CUTTER")
    cut = r.other.index("G1 Y306.0 F7000.0")
    assert r.other[cut + 1 : cut + 4] == ["M400", "G4 P300", "M400"]


def test_cutter_check_refuses_to_cut_loaded_filament_from_the_console(conn):
    # [log] 2026-12-15 01:34:15: a check with spool 2 loaded cut it; the stub
    # then blocked the next load. The check stroke is a real cut.
    conn.printer.objects["filament_switch_sensor filament_sensor_2"].detected = True
    r = _runner(conn, printing=False)
    r.extra_status["filament_switch_sensor filament_sensor_2"] = {
        "filament_detected": True
    }
    with pytest.raises(MacroError, match="would cut it"):
        r.run("CFS_CHECK_CUTTER")
    assert not [m for m in r.other if m.startswith("G1")]


def test_cutter_check_with_loaded_filament_in_a_print_skips(conn):
    # [logic] In a print it must not raise (that ends the print): it skips, and
    # the first cut of a change checks the switch itself.
    r = _runner(conn)
    r.extra_status["filament_switch_sensor filament_sensor_2"] = {
        "filament_detected": True
    }
    r.run("CFS_CHECK_CUTTER")
    assert not [m for m in r.other if m.startswith("G1")]
    assert [m for m in r.messages if m.startswith("CFS_CHECK_CUTTER: skipped")]


def test_cutter_check_force_cuts_loaded_filament(conn):
    r = _runner(conn, printing=False)
    r.extra_status["filament_switch_sensor filament_sensor_2"] = {
        "filament_detected": True
    }
    r.extra_status["gcode_button cfs_cut"] = {"state": "PRESSED"}
    r.run("CFS_CHECK_CUTTER FORCE=1")
    assert r.variables["CFS_STATE"]["cut_verified"] is True
