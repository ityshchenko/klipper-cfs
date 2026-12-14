"""Macros from config/cfs_macros.cfg run through the real driver.

Tests marked [dump] compare every frame with a capture in dumps/. Tests
marked [logic] have no capture yet and check only macro logic (guards,
lengths, state).
"""

import sys
import types

import pytest

serial_stub = types.ModuleType("serial")
serial_stub.Serial = object
serial_stub.SerialException = Exception
sys.modules.setdefault("serial", serial_stub)

pytest.importorskip("jinja2")

from extras.creality_cfs import CfsConnection  # noqa: E402
from tests.capture_replay import (  # noqa: E402
    ERR8_SLOT2_LOAD,
    IDLE,
    PRELOAD_OPEN_ALL,
    SLOT1_REWIND,
    SLOT4_LOAD,
    SLOT4_PRINT_MODE,
    SLOT4_REWIND,
    CaptureSerial,
    FakeSensor,
)
from tests.macro_runner import MacroError, MacroRunner, cutter_lever  # noqa: E402
from tests.test_structures import DummyConfig  # noqa: E402

POLL_SLOT4 = bytes.fromhex("f70106ff10080500b8")


@pytest.fixture
def conn():
    c = CfsConnection(DummyConfig())
    c._connected = True
    c.sensor = FakeSensor()
    c.printer.objects["filament_switch_sensor filament_sensor_2"] = c.sensor
    return c


def _runner(conn, temp=25.0, positions=None):
    pos = {
        k: None
        for k in (
            "precut_x",
            "precut_y",
            "cut_x",
            "cut_y",
            "prechute_x",
            "prechute_y",
            "chute_x",
            "chute_y",
        )
    }
    pos.update(positions or {})
    r = MacroRunner(
        conn,
        status={
            "extruder": {"temperature": temp, "target": temp},
            "toolhead": {
                "homed_axes": "",
                "max_accel": 5000.0,
                "max_velocity": 300.0,
                "position": [0, 0, 0, 0],
            },
            "cfs_positions": pos,
            "gcode_button cfs_cut": {"state": "RELEASED"},
        },
    )
    cutter_lever(r)
    return r


# --- [dump] ------------------------------------------------------------------


def test_rewind_spool_matches_stock_sequence(conn):
    # [dump] spool 1 capture 20:48:45: IDLE, 11 01 00, 11 01 01.
    conn._serial = CaptureSerial(conn, SLOT1_REWIND)
    _runner(conn).run("_CFS_REWIND_SPOOL SPOOL=1")
    assert conn._serial.done()
    assert conn.error_state is None


def test_rewind_spool_latches_captured_status_0x19(conn):
    # [dump] Cube capture 21:36:56: same order for slot 4, OP 1 answered 0x19.
    conn._serial = CaptureSerial(conn, SLOT4_REWIND)
    with pytest.raises(MacroError, match="RETRUDE_ERR6"):
        _runner(conn).run("_CFS_REWIND_SPOOL SPOOL=4")
    assert conn._serial.done()
    assert conn.error_state.startswith("rewind status 0x19")


def test_unload_all_never_picks_a_spool_by_itself_when_active_is_set(conn):
    # [dump] CFS_UNLOAD_ALL uses the active spool, here 4, with the stock order.
    conn._serial = CaptureSerial(
        conn, SLOT4_REWIND[:2] + [("f70105ff1108015a", "f701030011ca")]
    )
    r = _runner(conn)
    r.variables["CFS_STATE"]["active_spool"] = 4
    r.run("CFS_UNLOAD_ALL")
    assert conn._serial.done()


def test_reset_cfs_error_sends_idle_when_connected(conn):
    # [dump] 04 00 01, the stock IDLE frame.
    conn.error_state = "feed status: reply status 0x0C EXTRUDE_ERR8"
    conn._serial = CaptureSerial(conn, IDLE)
    r = _runner(conn)
    r.variables["CFS_STATE"]["error"] = "feed_cap"
    r.run("CFS_CLEAR_ERROR")
    assert conn._serial.done()
    assert conn.error_state is None
    assert r.variables["CFS_STATE"]["error"] == ""


def test_reset_cfs_error_offline_sends_nothing(conn):
    conn._connected = False
    conn.error_state = "x"
    conn._serial = CaptureSerial(conn, [])
    r = _runner(conn)
    r.run("CFS_CLEAR_ERROR")
    assert conn._serial.writes == []
    assert conn.error_state is None


def test_auto_refill_on_is_the_stock_startup_frame(conn):
    # [dump] Cube capture 21:25:18 `0d 0f 01`.
    conn._serial = CaptureSerial(conn, PRELOAD_OPEN_ALL)
    _runner(conn).run("CFS_AUTO_REFILL_ON")
    assert conn._serial.done()


def _trip_after_polls(conn, n):
    count = {"n": 0}

    def on_write(frame):
        if frame == POLL_SLOT4:
            count["n"] += 1
            if count["n"] == n:
                conn.sensor.detected = True

    return on_write


def test_feed_to_sensor_replays_stock_slot4_load(conn):
    # [dump] Cube capture 21:34:24 to 21:34:39: one feed, ended by sub 06.
    conn._serial = CaptureSerial(conn, SLOT4_LOAD, _trip_after_polls(conn, 6))
    r = _runner(conn)
    r.run("CFS_FEED_TO_SENSOR SPOOL=4")
    assert conn._serial.done()
    assert r.scheduled.get("_CFS_FEED_NEXT")
    assert r.run_delayed("_CFS_FEED_NEXT")
    st = r.variables["CFS_STATE"]
    assert st["feed_result"] == "sensor"
    assert st["feed_stage"] == ""
    assert st["active_spool"] == 4
    assert st["feed_total"] == pytest.approx(2354.64 - 770.06, abs=0.01)
    assert any("units (about 0.96 mm each)" in m for m in r.messages)


def test_feed_to_sensor_result_when_cap_runs_out(conn):
    # [dump] same frames; CAP 500 is passed at the third poll, the sensor
    # never trips. The feed stops with 04 then 06 and the macro reports 'cap'.
    script = SLOT4_LOAD[:5] + [
        ("f70106ff10080400ad", None),
        ("f70106ff1008060087", None),
    ]
    conn._serial = CaptureSerial(conn, script)
    r = _runner(conn)
    with pytest.raises(MacroError, match="cap"):
        r.run("CFS_FEED_TO_SENSOR SPOOL=4 CAP=500")
    assert conn._serial.done()
    with pytest.raises(MacroError, match="stopped by 'cap'"):
        r.run_delayed("_CFS_FEED_NEXT")
    st = r.variables["CFS_STATE"]
    assert st["feed_result"] == "cap"
    assert st["error"] == "feed_cap"
    assert st["feed_stage"] == ""


def test_feed_next_waits_while_feed_runs(conn):
    r = _runner(conn)
    r.variables["CFS_STATE"]["feed_stage"] = "run"
    conn._feed_active = True
    r.scheduled["_CFS_FEED_NEXT"] = 0.5
    r.run_delayed("_CFS_FEED_NEXT")
    assert r.scheduled["_CFS_FEED_NEXT"] == 0.5
    assert r.variables["CFS_STATE"]["feed_stage"] == "run"


def test_change_feed_wait_sets_print_mode_after_sensor(conn):
    # [dump] Cube capture 21:34:47.320 `04 08 00` after the slot 4 load.
    conn._serial = CaptureSerial(conn, SLOT4_PRINT_MODE)
    r = _runner(conn)
    st = r.variables["CFS_STATE"]
    st.update(change_stage="feed_wait", change_spool=4, feed_result="sensor")
    r.run("_CFS_CHANGE_STEP")
    assert conn._serial.done()
    assert st["change_stage"] == "purge"


def test_change_feed_stage_arms_wait_before_feeding(conn):
    # [dump] The feed stage runs the slot 4 load; feed_wait was armed first,
    # so a raising feed cannot leave the change stuck.
    conn._serial = CaptureSerial(conn, SLOT4_LOAD, _trip_after_polls(conn, 6))
    r = _runner(conn)
    st = r.variables["CFS_STATE"]
    st.update(change_stage="feed", change_spool=4)
    r.run("_CFS_CHANGE_STEP")
    assert conn._serial.done()
    assert st["change_stage"] == "feed_wait"


def test_change_spool_runs_a_first_load_to_the_end_in_one_command(conn):
    # [dump] CFS_CHANGE_SPOOL (driver) runs every stage before it returns, so a
    # print file waits for it: box path 00 (02:31:45), the stock slot 4 load to
    # the sensor (21:34), PRINT mode 04 08 00, purge, restore.
    conn._serial = CaptureSerial(
        conn, PATH_EMPTY + SLOT4_LOAD + SLOT4_PRINT_MODE, _trip_after_polls(conn, 6)
    )
    conn.sensor.detected = False
    r = _runner(conn, temp=240.0, positions=CHANGE_POSITIONS)
    _homed(r, z=True)
    r.run_change = True
    r.run("CFS_CHANGE_SPOOL SPOOL=4")
    st = r.variables["CFS_STATE"]
    assert conn._serial.done()
    assert st["change_stage"] == "" and st["active_spool"] == 4
    assert st["feed_result"] == "sensor" and st["feed_stage"] == ""
    assert r.scheduled.get("_CFS_FEED_NEXT") == 0
    assert r.other[-1] == "RESTORE_GCODE_STATE NAME=CFS_CHANGE MOVE=1"
    assert "CFS_CHANGE_SPOOL: spool 4 ready at the extruder." in r.messages


# --- [logic] (no capture yet) -------------------------------------------------


def test_flush_length_from_volume_and_cap(conn):
    r = _runner(conn, temp=230.0)
    r.run("CFS_FLUSH VOLUME=200")
    moves = [m for m in r.other if m.startswith("G1 E")]
    # (108 + 200) / 2.4 = 128.33: 80 first, then one cycle of 48.33.
    assert moves[0] == "G1 E80.0 F360.0"
    assert float(moves[1].split()[1][1:]) == pytest.approx(48.333, abs=0.01)
    assert moves[-1] == "G1 E-1.5 F600"
    r.other.clear()
    r.run("CFS_FLUSH LEN=5000")
    total = sum(
        float(m.split()[1][1:])
        for m in r.other
        if m.startswith("G1 E") and not m.startswith("G1 E-")
    )
    assert total == pytest.approx(600.0)


def test_flush_and_tip_form_refuse_cold_nozzle(conn):
    r = _runner(conn, temp=25.0)
    with pytest.raises(MacroError, match="below the purge minimum"):
        r.run("CFS_FLUSH")
    with pytest.raises(MacroError, match="below the purge minimum"):
        r.run("CFS_TIP_FORM")
    assert r.other == []


def test_tip_form_moves(conn):
    r = _runner(conn, temp=230.0)
    r.run("CFS_TIP_FORM")
    moves = [m for m in r.other if m.startswith("G1 E")]
    assert len(moves) == 12
    assert sum(float(m.split()[1][1:]) for m in moves) == pytest.approx(-90.5)
    assert r.other[0] == "SAVE_GCODE_STATE NAME=CFS_TIP_FORM"
    assert r.other[-1] == "RESTORE_GCODE_STATE NAME=CFS_TIP_FORM"


def test_change_spool_refuses_untaught_positions(conn):
    conn._serial = CaptureSerial(conn, [])
    r = _runner(conn, temp=230.0)
    r.variables["CFS_STATE"]["active_spool"] = 2
    with pytest.raises(MacroError, match="precut_x is not saved"):
        r.run("CFS_CHANGE_SPOOL SPOOL=3")
    assert conn._serial.writes == []
    assert r.other == []


def test_cutter_check_failure_still_returns_head_and_accel(conn):
    # [logic] Klipper renders the whole template first; the error must come
    # from _CFS_FAIL on the last line, so the move back and the accel restore
    # run before it.
    r = _runner(
        conn,
        positions={"precut_x": 38.0, "precut_y": 230.0, "cut_x": 38.0, "cut_y": 305.5},
    )
    st = r.variables["CFS_STATE"]
    st.update(cut_pressed=0, cut_saved_accel=5000.0)
    with pytest.raises(MacroError, match="NOT pressed"):
        r.run("_CFS_CUTTER_CHECK_FINISH")
    assert "G1 Y230.0 F12000.0" in r.other
    assert "SET_VELOCITY_LIMIT ACCEL=5000.0" in r.other
    assert st["cut_verified"] is False


def test_change_feed_wait_failure_records_state(conn):
    # [logic] state is written before the error, as above.
    r = _runner(conn)
    st = r.variables["CFS_STATE"]
    st.update(
        change_stage="feed_wait", change_spool=3, feed_result="stall", feed_stage=""
    )
    with pytest.raises(MacroError, match="reason: stall"):
        r.run("_CFS_CHANGE_STEP")
    assert st["change_stage"] == ""
    assert st["error"] == "feed_no_sensor"


CHANGE_POSITIONS = {
    "precut_x": 38.0,
    "precut_y": 230.0,
    "cut_x": 38.0,
    "cut_y": 306.0,
    "prechute_x": 185.0,
    "prechute_y": 292.5,
    "chute_x": 185.0,
    "chute_y": 305.5,
}


def test_change_cut_stage_retracts_cut_piece_before_rewind(conn):
    # [log] Stock retracts 20 mm at 360 mm/min after each cut (Cube klippy log
    # 21:36:57). Test 2026-12-10 03:04: CFS_CUT_FILAMENT CUT_SPEED=7000, the cut
    # switch stayed PRESSED until CFS_FILAMENT_RETRACT LENGTH=20 F=360, then the
    # slot 2 rewind returned status 00. No bus frame is sent in this stage.
    conn._serial = CaptureSerial(conn, [])
    r = _runner(conn, temp=200.0, positions=CHANGE_POSITIONS)
    st = r.variables["CFS_STATE"]
    st.update(change_stage="cut", change_spool=4, active_spool=2, cut_verified=True)
    r.run("_CFS_CHANGE_STEP")
    assert conn._serial.writes == []
    assert "G1 Y306.0 F7000.0" in r.other
    cut = r.other.index("G1 Y306.0 F7000.0")
    retract = r.other.index("G1 E-20.0 F360.0")
    assert cut < retract
    assert r.other[retract - 1] == "G91" and r.other[retract + 1] == "G90"
    assert st["change_stage"] == "rewind"


def test_change_cut_stage_cold_nozzle_skips_retract(conn):
    # [logic] DONT_PURGE=1 test changes run cold; an E move would raise
    # "Extrude below minimum temp" and leave the change half done.
    conn._serial = CaptureSerial(conn, [])
    r = _runner(conn, temp=25.0, positions=CHANGE_POSITIONS)
    st = r.variables["CFS_STATE"]
    st.update(change_stage="cut", change_spool=4, active_spool=2, cut_verified=True)
    r.run("_CFS_CHANGE_STEP")
    assert not [m for m in r.other if m.startswith("G1 E")]
    assert any("not retracted" in m for m in r.messages)
    assert st["change_stage"] == "rewind"


def _homed(r, z=False):
    r.extra_status["toolhead"]["homed_axes"] = "xyz" if z else "xy"


def test_purge_extrudes_load_plus_purge_then_bumps_chute(conn):
    # [logic] Values from the PLA test 2026-12-10 03:03-03:04 (120 mm load +
    # 20 mm purge at F300, plastic came out). The bumps follow the stock
    # clean step (user request): PRECHUTE -> CHUTE at cut_speed, twice.
    r = _runner(conn, temp=200.0, positions=CHANGE_POSITIONS)
    _homed(r)
    r.run("CFS_PURGE")
    o = r.other
    assert o[0] == "SAVE_GCODE_STATE NAME=CFS_PURGE"
    assert o[-1] == "RESTORE_GCODE_STATE NAME=CFS_PURGE"
    e = o.index("G1 E140.0 F300.0")
    assert "G1 Y305.5 F12000.0" in o[:e]  # at CHUTE before extruding
    assert o[e + 1 : e + 3] == ["M400", "G4 P2000"]  # purge_dwell before the bumps
    bumps = o[e + 3 : e + 7]
    # Each bump starts chute_bump_back (10 mm) behind PRECHUTE.
    assert bumps == [
        "G1 Y282.5 F7000",
        "G1 Y305.5 F7000",
        "G1 Y282.5 F7000",
        "G1 Y305.5 F7000",
    ]
    assert o[e + 7] == "G1 Y292.5 F12000"
    assert not [m for m in o if m.startswith("G1 X") and o.index(m) > e]


def test_purge_parameters_and_guards(conn):
    r = _runner(conn, temp=200.0, positions=CHANGE_POSITIONS)
    _homed(r)
    r.run("CFS_PURGE LOAD=0 LEN=30 BUMPS=3")
    assert "G1 E30.0 F300.0" in r.other
    assert r.other.count("G1 Y282.5 F7000") == 3
    r.other.clear()
    with pytest.raises(MacroError, match="0..300"):
        r.run("CFS_PURGE LEN=400")
    r_cold = _runner(conn, temp=25.0, positions=CHANGE_POSITIONS)
    _homed(r_cold)
    with pytest.raises(MacroError, match="below the purge minimum"):
        r_cold.run("CFS_PURGE")
    r_unhomed = _runner(conn, temp=200.0, positions=CHANGE_POSITIONS)
    with pytest.raises(MacroError, match="home X and Y"):
        r_unhomed.run("CFS_PURGE")
    assert r.other == [] and r_cold.other == [] and r_unhomed.other == []


def test_change_purge_stage_uses_cfs_purge(conn):
    r = _runner(conn, temp=240.0, positions=CHANGE_POSITIONS)
    _homed(r)
    st = r.variables["CFS_STATE"]
    st.update(change_stage="purge", change_spool=4)
    r.run("_CFS_CHANGE_STEP")
    assert "G1 E140.0 F300.0" in r.other
    assert st["change_stage"] == "done"


def test_change_park_never_moves_unhomed_z(conn):
    # [logic] Z was not homed in the 2026-12-10 tests; G1 Z would raise.
    r = _runner(conn, temp=240.0, positions=CHANGE_POSITIONS)
    _homed(r)
    st = r.variables["CFS_STATE"]
    st.update(change_stage="park", change_spool=4)
    r.run("_CFS_CHANGE_STEP")
    assert not [m for m in r.other if "Z" in m]
    assert r.other[-2:] == ["G1 Y292.5 F12000.0", "M400"]
    assert st["change_stage"] == "feed"
    r2 = _runner(conn, temp=240.0, positions=CHANGE_POSITIONS)
    _homed(r2, z=True)
    r2.variables["CFS_STATE"].update(change_stage="park", change_spool=4)
    r2.run("_CFS_CHANGE_STEP")
    assert "G1 Z30.0 F600" in r2.other


def test_safe_move_backs_off_only_when_x_travels(conn):
    # [logic] User report 2026-12-10: before each cut and each purge the head
    # backed off to Y 200 and came back. PRECUT -> CUT and PRECHUTE -> CHUTE
    # share X, so only Y moves there.
    r = _runner(conn, positions=CHANGE_POSITIONS)
    r.extra_status["toolhead"]["position"] = [38.0, 230.0, 0, 0]
    r.run("CFS_SAFE_MOVE X=38 Y=306 SPEED=7000")
    assert r.other == ["G90", "G1 Y306.0 F7000.0", "M400"]
    r.other.clear()
    r.run("CFS_SAFE_MOVE X=185 Y=292.5")
    assert r.other == [
        "G90",
        "G1 Y200.0 F12000",
        "M400",
        "G1 X185.0 F12000",
        "M400",
        "G1 Y292.5 F12000.0",
        "M400",
    ]


PATH_SLOT4 = [("f70104ff0801dc", "f70104000808c8")]  # 08 01 -> 08 (03:28:38)
PATH_EMPTY = [("f70104ff0801dc", "f70104000800f0")]  # 08 01 -> 00 (02:31:45)


def _detect(conn, path, new_spool, at_sensor):
    conn._serial = CaptureSerial(conn, path)
    conn.sensor.detected = at_sensor
    r = _runner(conn, temp=240.0, positions=CHANGE_POSITIONS)
    _homed(r)
    r.run("CFS_CHANGE_SPOOL SPOOL=%d" % new_spool)
    st = r.variables["CFS_STATE"]
    assert st["change_stage"] == "detect"
    r.run("_CFS_CHANGE_STEP")
    assert conn._serial.done()
    assert st["change_stage"] == "detect_check"
    return r, st


def test_change_after_restart_takes_loaded_spool_from_box(conn):
    # [dump] After the 03:31 restart spool 4 was loaded but active_spool was 0.
    # The box connections bank reads 08: spool 4 is the old spool, so the
    # change cuts and rewinds it.
    r, st = _detect(conn, PATH_SLOT4, 3, True)
    r.run("_CFS_CHANGE_STEP")
    assert st["active_spool"] == 4
    assert st["change_stage"] == "start"
    r.run("_CFS_CHANGE_STEP")
    assert st["change_stage"] == "cut"


def test_change_after_restart_to_the_loaded_spool_moves_nothing(conn):
    # [dump] 08 01 -> 08, then PRINT mode 04 08 00 (as after the slot 4 load).
    r, st = _detect(conn, PATH_SLOT4, 4, True)
    conn._serial = CaptureSerial(conn, SLOT4_PRINT_MODE)
    r.run("_CFS_CHANGE_STEP")
    assert conn._serial.done()
    assert st["active_spool"] == 4 and st["change_stage"] == ""
    assert not [m for m in r.other if m.startswith("G1")]


def test_first_load_from_any_spool_skips_cut_and_unload(conn):
    # [dump] Path 00 and the sensor clear: nothing loaded. Spool 1 is out of
    # service, so the first load must not depend on it (no CFS_UNLOAD_ALL).
    r, st = _detect(conn, PATH_EMPTY, 3, False)
    r.run("_CFS_CHANGE_STEP")
    assert st["change_stage"] == "start" and st["active_spool"] == 0
    r.run("_CFS_CHANGE_STEP")
    assert st["change_stage"] == "park"
    assert conn._serial.writes == [bytes.fromhex("f70104ff0801dc")]


def test_change_refuses_unknown_filament_at_the_sensor(conn):
    # [logic] Box path empty but filament at the extruder sensor.
    r, st = _detect(conn, PATH_EMPTY, 3, True)
    with pytest.raises(MacroError, match="cannot tell which spool"):
        r.run("_CFS_CHANGE_STEP")
    assert st["change_stage"] == "" and st["error"] == "unknown_loaded"
    assert not [m for m in r.other if m.startswith("G1")]


# --- cutter release after the cut ---------------------------------------------


def _cut_switch(r, states):
    """cfs_cut is PRESSED at CUT and reads `states` in order elsewhere (the last one repeats)."""
    cutter_lever(r, states)


def _cut_runner(conn, states, **cut_params):
    r = _runner(conn, temp=240.0, positions=CHANGE_POSITIONS)
    _homed(r)
    r.variables["CFS_STATE"]["cut_verified"] = True
    r.variables["CFS_CUT_PARAMS"].update(cut_params)
    _cut_switch(r, states)
    return r


def test_cut_released_at_precut_is_one_stroke(conn):
    # [logic] Normal case: one stroke, the switch is read at PRECUT after a dwell.
    r = _cut_runner(conn, ["RELEASED"])
    r.run("CFS_CUT_FILAMENT")
    assert r.other.count("G1 Y306.0 F7000.0") == 1
    dwell = r.other.index("G4 P300")
    assert dwell > r.other.index("G1 Y306.0 F7000.0")
    # [logic] G4 alone does not wait (toolhead.dwell); M400 after it does.
    assert r.other[dwell + 1] == "M400"
    assert "CFS_CUT_FILAMENT: 1 stroke(s), cfs_cut RELEASED at PRECUT." in r.messages
    assert r.other[-1] == "SET_VELOCITY_LIMIT ACCEL=5000.0"


def test_cut_restores_the_requested_accel_under_quiet_mode(conn):
    # [logic] config/k1max/quiet_mode.cfg scales the toolhead limits; the toolhead value (5000
    # here) is already scaled, so restoring it would scale it twice. The cut restores the
    # requested accel instead.
    r = _cut_runner(conn, ["RELEASED"])
    r.variables["QUIET_MODE"] = {
        "limits_active": 1,
        "req_accel": 8000.0,
        "req_velocity": 800.0,
    }
    r.run("CFS_CUT_FILAMENT")
    assert r.other[-1] == "SET_VELOCITY_LIMIT ACCEL=8000.0"


def test_cut_still_pressed_at_precut_cuts_a_second_time(conn):
    # [log] 2026-12-10 15:52: cfs_cut stayed PRESSED at PRECUT after the cut (spool 4,
    # PETG). The macro bumps once more, PRECUT -> CUT -> PRECUT at cut_speed.
    r = _cut_runner(conn, ["PRESSED", "RELEASED"])
    r.run("CFS_CUT_FILAMENT")
    assert r.other.count("G1 Y306.0 F7000.0") == 2
    assert r.other.count("G1 Y230.0 F12000.0") == 3  # start, after each stroke
    assert (
        r.other.count("G4 P300") == 3
    )  # at CUT (switch check), after each stroke at PRECUT
    assert any("second stroke" in m for m in r.messages)
    assert "CFS_CUT_FILAMENT: 2 stroke(s), cfs_cut RELEASED at PRECUT." in r.messages


def test_cut_pressed_after_two_strokes_is_reported_not_failed(conn):
    # [log] PRESSED at PRECUT can be normal until the retract frees the blade
    # (2026-12-10 03:04), so the cut itself does not fail; the change checks later.
    r = _cut_runner(conn, ["PRESSED"])
    r.run("CFS_CUT_FILAMENT")
    assert r.other.count("G1 Y306.0 F7000.0") == 2
    assert "CFS_CUT_FILAMENT: 2 stroke(s), cfs_cut PRESSED at PRECUT." in r.messages


def test_second_stroke_can_be_turned_off(conn):
    r = _cut_runner(conn, ["PRESSED"], cut_second_stroke=False)
    r.run("CFS_CUT_FILAMENT")
    assert r.other.count("G1 Y306.0 F7000.0") == 1
    assert "CFS_CUT_FILAMENT: 1 stroke(s), cfs_cut PRESSED at PRECUT." in r.messages


def test_change_stops_before_rewind_when_cutter_still_pressed(conn):
    # [log] 2026-12-10 15:53: switch still PRESSED after the cut and the 20 mm retract;
    # the rewind (11 08 01) then failed with 0x19. Now no frame is sent.
    conn._serial = CaptureSerial(conn, [])
    r = _cut_runner(conn, ["PRESSED"])
    st = r.variables["CFS_STATE"]
    st.update(change_stage="rewind", change_spool=2, active_spool=4)
    with pytest.raises(MacroError, match="cfs_cut still PRESSED after the cut"):
        r.run("_CFS_CHANGE_STEP")
    assert conn._serial.writes == []
    assert st["change_stage"] == ""
    assert st["error"] == "cut_not_released"
    assert st["active_spool"] == 4


def test_change_rewinds_when_cutter_released(conn):
    # [dump] spool 4 rewind order (Cube capture 21:36:56), switch RELEASED.
    conn._serial = CaptureSerial(
        conn, SLOT4_REWIND[:2] + [("f70105ff1108015a", "f701030011ca")]
    )
    r = _cut_runner(conn, ["RELEASED"])
    st = r.variables["CFS_STATE"]
    st.update(change_stage="rewind", change_spool=2, active_spool=4)
    r.run("_CFS_CHANGE_STEP")
    assert conn._serial.done()
    assert st["change_stage"] == "park"
    assert st["active_spool"] == 2


def test_change_gate_can_be_turned_off(conn):
    conn._serial = CaptureSerial(
        conn, SLOT4_REWIND[:2] + [("f70105ff1108015a", "f701030011ca")]
    )
    r = _cut_runner(conn, ["PRESSED"])
    r.variables["CFS_CHANGE_PARAMS"]["cut_release_required"] = False
    st = r.variables["CFS_STATE"]
    st.update(change_stage="rewind", change_spool=2, active_spool=4)
    r.run("_CFS_CHANGE_STEP")
    assert conn._serial.done()


def test_cut_stage_waits_after_the_retract(conn):
    # [logic] The release event needs a moment after the retract before the
    # rewind stage reads the switch.
    conn._serial = CaptureSerial(conn, [])
    r = _runner(conn, temp=240.0, positions=CHANGE_POSITIONS)
    st = r.variables["CFS_STATE"]
    st.update(change_stage="cut", change_spool=2, active_spool=4, cut_verified=True)
    r.run("_CFS_CHANGE_STEP")
    retract = r.other.index("G1 E-20.0 F360.0")
    assert r.other[retract + 1 : retract + 5] == ["G90", "M400", "G4 P300", "M400"]


def test_cut_not_pressed_at_cut_fails_after_returning_to_precut(conn):
    # [logic] Each stroke checks the switch at CUT (2026-12-15: a change no
    # longer depends on CFS_CHECK_CUTTER this boot). Not pressed there: the
    # head goes back to PRECUT, the accel is restored, then the error.
    r = _cut_runner(conn, ["RELEASED"])
    r.extra_status["gcode_button cfs_cut"] = {"state": "RELEASED"}
    with pytest.raises(MacroError, match="not pressed at CUT"):
        r.run("CFS_CUT_FILAMENT")
    st = r.variables["CFS_STATE"]
    assert st["cut_verified"] is False and st["error"] == "cut_not_pressed"
    assert r.other.count("G1 Y230.0 F12000.0") == 2  # to PRECUT, and back
    assert r.other[-1] == "SET_VELOCITY_LIMIT ACCEL=5000.0"


def test_first_change_of_a_boot_cuts_without_a_cutter_check(conn):
    # [log] 2026-12-15 01:34:03: the first T2 of a print (spool 2 loaded, no
    # CFS_CHECK_CUTTER yet this boot) failed with "cutter check not passed".
    # The stroke now checks itself and sets cut_verified.
    conn._serial = CaptureSerial(conn, [])
    r = _runner(conn, temp=240.0, positions=CHANGE_POSITIONS)
    _homed(r)
    st = r.variables["CFS_STATE"]
    st.update(change_stage="cut", change_spool=3, active_spool=2, cut_verified=False)
    r.run("_CFS_CHANGE_STEP")
    assert st["change_stage"] == "rewind" and st["cut_verified"] is True
    assert "G1 E-20.0 F360.0" in r.other


# --- EXTRUDE_ERR8 with a late sensor, and the rewind fallbacks -------------

SLOT2_STOP_06 = bytes.fromhex("f70106ff1002060000")
# 2026-12-12 dump 20:20:59-20:21:25: IDLE, rewind slot 4 OP 0 and OP 1, all 00.
SLOT4_REWIND_OK = SLOT4_REWIND[:2] + [("f70105ff1108015a", "f701030011ca")]


def test_feed_to_sensor_takes_a_late_sensor_as_a_load(conn):
    # [dump] the 03:19 load: 0x0C, stop, then the sensor trips (03:19:46.9).
    def on_write(frame):
        if frame == SLOT2_STOP_06:
            conn.sensor.detected = True

    conn._serial = CaptureSerial(conn, ERR8_SLOT2_LOAD, on_write)
    r = _runner(conn)
    r.run("CFS_FEED_TO_SENSOR SPOOL=2")
    assert conn._serial.done()
    assert r.run_delayed("_CFS_FEED_NEXT")
    st = r.variables["CFS_STATE"]
    assert st["feed_result"] == "sensor_late"
    assert st["error"] == ""
    assert conn.error_state is None
    assert any("reached filament_sensor_2" in m for m in r.messages)


def test_change_feed_wait_goes_on_after_a_late_sensor(conn):
    # [logic] feed_wait treats sensor_late like sensor: PRINT mode, then purge.
    conn._serial = CaptureSerial(conn, SLOT4_PRINT_MODE)
    r = _runner(conn)
    st = r.variables["CFS_STATE"]
    st.update(change_stage="feed_wait", change_spool=4, feed_result="sensor_late")
    r.run("_CFS_CHANGE_STEP")
    assert conn._serial.done()
    assert st["change_stage"] == "purge"


def test_rewind_active_spool_after_restart_uses_the_path_spool(conn):
    # [dump] 2026-12-12: active_spool 0 after a restart, the box reads spool 4
    # in the path (08 01 -> 08), and the rewind frames of 20:20:59.
    conn._serial = CaptureSerial(conn, PATH_SLOT4 + SLOT4_REWIND_OK)
    r = _runner(conn)
    r.run("CFS_REWIND_ACTIVE_SPOOL")
    assert conn._serial.done()
    assert any("spool 4 in the shared path" in m for m in r.messages)


def test_rewind_active_spool_with_an_empty_path_moves_nothing(conn):
    # [dump] 08 01 -> 00 (nothing loaded): only the read is sent.
    conn._serial = CaptureSerial(conn, PATH_EMPTY)
    with pytest.raises(MacroError, match="reports no spool in the shared path"):
        _runner(conn).run("CFS_REWIND_ACTIVE_SPOOL")
    assert conn._serial.done()


def test_unload_all_does_not_pick_a_present_spool_that_is_not_loaded(conn):
    # [logic] slot 1 reports filament present (the faulty slot on the test box)
    # but spool 4 is in the path: CFS_UNLOAD_ALL rewinds 4, never slot 1.
    conn._presence_mask = 0x0F
    conn._serial = CaptureSerial(conn, PATH_SLOT4 + SLOT4_REWIND_OK)
    _runner(conn).run("CFS_UNLOAD_ALL")
    assert conn._serial.done()


def test_unload_all_with_an_empty_path_moves_nothing(conn):
    # [logic] presence alone no longer selects a spool.
    conn._presence_mask = 0x0F
    conn._serial = CaptureSerial(conn, PATH_EMPTY)
    with pytest.raises(MacroError, match="CFS_UNLOAD_ALL: no active spool"):
        _runner(conn).run("CFS_UNLOAD_ALL")
    assert conn._serial.done()
