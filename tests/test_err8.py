"""EXTRUDE_ERR8 (0x0C) on a SENSOR feed: late sensor and stock retry.

[dump] sequences come from the 2026-12-10 03:19 load and the stock Cube retry
of 2026-12-08 21:38 (tests/capture_replay.py). See docs/extrude-err8.md.
"""

import sys
import types

import pytest

serial_stub = types.ModuleType("serial")
serial_stub.Serial = object
serial_stub.SerialException = Exception
sys.modules.setdefault("serial", serial_stub)

from extras.creality_cfs import CfsConnection  # noqa: E402
from tests.capture_replay import (  # noqa: E402
    ERR8_SLOT2_LOAD,
    ERR8_SLOT2_LOAD_1212,
    ERR8_SLOT2_RETRY,
    ERR8_SLOT2_RETRY_0C,
    CaptureSerial,
    FakeSensor,
)
from tests.test_structures import DummyCmd, DummyConfig  # noqa: E402

STOP_04 = ("f70106ff100204002a", None)
STOP_06 = ("f70106ff1002060000", None)
SENSOR_STOP_06 = bytes.fromhex("f70106ff1002060000")
FEED = {"SPOOL": 2, "LENGTH": 2500.0, "SENSOR": "filament_sensor_2"}


class LateSensor(FakeSensor):
    """Turns on `after` reads once armed (the driver checks every 0.05 s)."""

    def __init__(self, after):
        super().__init__()
        self.after = after
        self.armed = False
        self.reads = 0

    def get_status(self, eventtime=None):
        if self.armed:
            self.reads += 1
            if self.reads >= self.after:
                self.detected = True
        return super().get_status(eventtime)


@pytest.fixture
def conn():
    c = CfsConnection(DummyConfig())
    c._connected = True
    c.reactor.pause = lambda when: None
    return c


def _replay(conn, sensor, script, arm_on=None):
    conn.printer.objects["filament_switch_sensor filament_sensor_2"] = sensor
    stops = {"n": 0}

    def on_write(frame):
        if frame == SENSOR_STOP_06:
            stops["n"] += 1
            if arm_on is not None and stops["n"] == arm_on:
                sensor.armed = True

    conn._serial = CaptureSerial(conn, script, on_write)


def test_late_sensor_after_err8_is_a_load(conn):
    # [dump] 03:19: 0x0C, stop 04 + 06, sensor on 2.5 s later (50 checks).
    sensor = LateSensor(after=50)
    _replay(conn, sensor, ERR8_SLOT2_LOAD, arm_on=1)
    cmd = DummyCmd(FEED)
    conn.cmd_CFS_FEED(cmd)
    assert conn._serial.done()  # no frame after the stop
    status = conn.get_status()
    assert status["last_feed_reason"] == "sensor_late"
    assert status["last_feed_attempts"] == 1
    assert status["last_feed_length"] == pytest.approx(2033.88 - 636.04, abs=0.01)
    assert conn.error_state is None
    assert not conn._feed_active


def test_sensor_later_than_the_wait_retries_like_stock(conn):
    # [dump] frames: the 03:19 load, then the stock retry frames (Cube 21:38).
    # The sensor trips during the retry: the load ends with sub 06 alone.
    sensor = LateSensor(after=1)
    script = ERR8_SLOT2_LOAD + ERR8_SLOT2_RETRY + [STOP_06]
    polls = {"n": 0}
    conn.printer.objects["filament_switch_sensor filament_sensor_2"] = sensor

    def on_write(frame):
        if frame == bytes.fromhex("f70106ff100205003f"):
            polls["n"] += 1
            if polls["n"] == 9:  # third poll of the retry
                sensor.armed = True

    conn._serial = CaptureSerial(conn, script, on_write)
    conn.cmd_CFS_FEED(DummyCmd(FEED))
    assert conn._serial.done()
    status = conn.get_status()
    assert status["last_feed_reason"] == "sensor"
    assert status["last_feed_attempts"] == 2
    # Both attempts count: 1397.84 before the first 0x0C, 572.13 in the retry.
    assert status["last_feed_length"] == pytest.approx(
        (2033.88 - 636.04) + (1787.71 - 1215.58), abs=0.01
    )
    assert conn.error_state is None


def test_err8_twice_without_sensor_fails_and_latches(conn):
    # [dump] frames; the sensor never trips, so after one retry the feed fails.
    sensor = FakeSensor()
    script = (
        ERR8_SLOT2_LOAD + ERR8_SLOT2_RETRY + [ERR8_SLOT2_RETRY_0C, STOP_04, STOP_06]
    )
    _replay(conn, sensor, script)
    with pytest.raises(RuntimeError, match="not triggered after 2 attempt"):
        conn.cmd_CFS_FEED(DummyCmd(FEED))
    assert conn._serial.done()
    status = conn.get_status()
    assert status["last_feed_reason"] == "status"
    assert status["last_feed_attempts"] == 2
    assert "EXTRUDE_ERR8" in conn.error_state
    assert not conn._feed_active


def test_err8_handling_off_keeps_the_old_failure(conn):
    # [logic] feed_late_sensor_time 0 and feed_retries 0: fail at the first 0x0C.
    conn.feed_late_sensor_time = 0.0
    conn.feed_retries = 0
    sensor = LateSensor(after=1)
    _replay(conn, sensor, ERR8_SLOT2_LOAD, arm_on=1)
    with pytest.raises(RuntimeError, match="cfs feed failed \\(status\\)"):
        conn.cmd_CFS_FEED(DummyCmd(FEED))
    assert conn._serial.done()
    assert conn.get_status()["last_feed_attempts"] == 1


def test_shutdown_during_the_wait_aborts_without_retry(conn):
    # [logic] M112 while waiting for the sensor: no retry frames are sent.
    sensor = FakeSensor()
    _replay(conn, sensor, ERR8_SLOT2_LOAD)

    def pause(when):
        if conn._serial.done():
            conn._abort_feed = True

    conn.reactor.pause = pause
    with pytest.raises(RuntimeError, match="aborted"):
        conn.cmd_CFS_FEED(DummyCmd(FEED))
    assert conn._serial.done()
    assert conn.get_status()["last_feed_reason"] == "aborted"


def test_err8_without_sensor_is_not_retried(conn):
    # [logic] a LENGTH feed (no SENSOR) still fails at once on 0x0C.
    _replay(conn, FakeSensor(), ERR8_SLOT2_LOAD)
    with pytest.raises(RuntimeError, match="EXTRUDE_ERR8"):
        conn.cmd_CFS_FEED(DummyCmd({"SPOOL": 2, "LENGTH": 2500.0}))
    assert conn._serial.done()


def test_retry_gets_the_full_cap_after_the_rewind(conn):
    # [dump] 2026-12-12 21:25-21:26 up to the retry's fifth poll (1400 units).
    # The first version gave the retry only the CAP left over (2500 - 1400) and
    # stopped it there with 04 + 06, where a normal load meets the sensor.
    # [logic] Here the sensor trips after that poll: the retry ends with 06 alone.
    sensor = LateSensor(after=1)
    polls = {"n": 0}
    conn.printer.objects["filament_switch_sensor filament_sensor_2"] = sensor

    def on_write(frame):
        if frame == bytes.fromhex("f70106ff100205003f"):
            polls["n"] += 1
            if polls["n"] == 11:  # fifth poll of the retry
                sensor.armed = True

    conn._serial = CaptureSerial(conn, ERR8_SLOT2_LOAD_1212 + [STOP_06], on_write)
    conn.cmd_CFS_FEED(DummyCmd(FEED))
    assert conn._serial.done()
    status = conn.get_status()
    assert status["last_feed_reason"] == "sensor"
    assert status["last_feed_attempts"] == 2
    assert conn.error_state is None
