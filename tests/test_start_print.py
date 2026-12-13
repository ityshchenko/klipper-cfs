"""[logic] START_PRINT prime modes (config/start_print.cfg): purge line, purge into the chute
(CFS_PURGE) or nothing, and END_PRINT's 1 mm retract. No capture: these send no CFS frames."""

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
# The config parser strips the "; Draw first line" comment, as Klipper does.
LINE = "G1 X5 Y200.0 Z0.28 F1500.0 E15"


def _runner(loaded=True, positions=POSITIONS, temp=240.0, can_extrude=True):
    conn = CfsConnection(DummyConfig())
    sensor = FakeSensor()
    sensor.detected = loaded
    conn.printer.objects["filament_switch_sensor filament_sensor_2"] = sensor
    return MacroRunner(
        conn,
        status={
            # CFS_PURGE renders after M109, with the nozzle hot and X/Y homed.
            "extruder": {
                "temperature": temp,
                "target": temp,
                "can_extrude": can_extrude,
            },
            "toolhead": {
                "homed_axes": "xyz",
                "position": [150.0, 150.0, 10.0, 0.0],
                "axis_maximum": {"x": 306.5, "y": 307.5, "z": 305.0},
                "max_accel": 5000.0,
                "max_velocity": 800.0,
            },
            "bed_mesh": {"profile_name": "default"},
            "cfs_positions": dict(positions),
            "configfile": {"settings": {"printer": {"max_accel": 20000.0}}},
        },
    )


def _start(r, extra=""):
    r.run("START_PRINT BED_TEMP=60 EXTRUDER_TEMP=240 " + extra)
    return r.other


def test_default_is_the_purge_line():
    lines = _start(_runner())
    assert LINE in lines
    assert "G1 E30.0 F300.0" not in lines


@pytest.mark.parametrize("value, line", [(1, True), (0, False)])
def test_old_numeric_values_still_work(value, line):
    r = _runner()
    r.variables["START_PRINT"]["prime"] = value
    assert (LINE in _start(r)) is line


def test_chute_prime_purges_into_the_chute_instead_of_the_line():
    r = _runner()
    lines = _start(r, "PRIME=chute")
    assert LINE not in lines
    # After heating; no sensor-to-nozzle load, only prime_chute_length.
    purge = lines.index("G1 E30.0 F300.0")
    assert lines.index("M109 S240.0") < purge
    assert lines.index("G1 Y305.5 F12000.0") < purge  # at CHUTE
    # The chute bumps follow, and E is reset for the print.
    assert lines[purge + 1 :].count("G1 Y305.5 F7000") == 2
    assert lines[-1] == "G92 E0"
    assert any(m.startswith("CFS_PURGE: 30.0 mm") for m in r.messages)


def test_chute_prime_from_the_variable():
    r = _runner()
    r.variables["START_PRINT"].update(prime="chute", prime_chute_length=15.0)
    assert "G1 E15.0 F300.0" in _start(r)


def test_chute_prime_skipped_without_filament_at_the_sensor():
    r = _runner(loaded=False)
    lines = _start(r, "PRIME=chute")
    assert not any(line.startswith("G1 E") for line in lines)
    assert LINE not in lines
    assert any("chute prime skipped" in m for m in r.messages)


def test_chute_prime_needs_the_chute_taught_before_anything_moves():
    r = _runner(positions=dict(POSITIONS, chute_y=None))
    with pytest.raises(MacroError, match="PRIME=chute needs chute_y"):
        _start(r, "PRIME=chute")
    assert r.other == []


def test_chute_prime_needs_the_purge_temperature_before_anything_moves():
    r = _runner()
    with pytest.raises(MacroError, match="below the purge minimum"):
        r.run("START_PRINT BED_TEMP=60 EXTRUDER_TEMP=150 PRIME=chute")
    assert r.other == []


def test_none_primes_nothing():
    lines = _start(_runner(), "PRIME=none")
    assert not any(line.startswith(("G1 E", "G92")) for line in lines)
    assert LINE not in lines


def test_unknown_prime_mode_is_refused():
    r = _runner()
    with pytest.raises(MacroError, match="PRIME must be line, chute or none"):
        _start(r, "PRIME=blob")
    assert r.other == []


def test_end_print_retracts_1mm_before_the_heaters_go_off():
    r = _runner()
    r.run("END_PRINT")
    retract = r.other.index("G1 E-1.0 F2100")
    assert r.other[retract - 1] == "M83"
    assert retract < r.other.index("TURN_OFF_HEATERS")
    assert r.other[-1] == "M84"


def test_end_print_retract_is_its_own_setting():
    r = _runner()
    r.variables["PAUSE"]["retract"] = 3.0
    r.variables["END_PRINT"]["retract"] = 0.5
    r.run("END_PRINT")
    assert "G1 E-0.5 F2100" in r.other


def test_end_print_does_not_retract_a_cold_nozzle():
    r = _runner(temp=100.0, can_extrude=False)
    r.run("END_PRINT")
    assert not any(line.startswith("G1 E-") for line in r.other)


def test_start_print_zeroes_cfs_usage():
    # [logic] START_PRINT runs CFS_USAGE_RESET before heating.
    r = _runner()
    r.conn._usage_mm[1] = 500.0
    r.run("START_PRINT EXTRUDER_TEMP=240 BED_TEMP=60 PRIME=none")
    assert "cfs: usage reset" in r.messages
    assert r.conn.get_status()["usage_mm"] == [0.0, 0.0, 0.0, 0.0]
