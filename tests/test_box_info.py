"""Box temperature and humidity (fn 0x0A), the heartbeat read and the Klipper sensor."""

import sys
import types

import pytest

serial_stub = types.ModuleType("serial")
serial_stub.Serial = object
serial_stub.SerialException = Exception
sys.modules.setdefault("serial", serial_stub)

from extras.creality_cfs import CfsConnection, parse_box_info  # noqa: E402
from tests.capture_replay import (  # noqa: E402
    A2_OK,
    BOX_INFO_30,
    BOX_INFO_ERR8,
    BOX_INFO_OK,
    CaptureSerial,
)
from tests.test_structures import DummyCmd, DummyConfig  # noqa: E402


@pytest.fixture
def conn():
    c = CfsConnection(DummyConfig())
    c._connected = True
    return c


def test_parse_matches_the_box_screen():
    # [dump] + [user]: 1a 1c = 26 C and 28 % on the box screen (2026-12-12 22:08).
    info = parse_box_info(0x0C, bytes.fromhex("1a1c0004"))
    assert info == {"temperature": 26, "humidity": 28, "flags": 0, "error_flag": True}
    assert parse_box_info(0x00, bytes.fromhex("1a1c0002"))["error_flag"] is False


def test_parse_skips_status_30_and_short_replies():
    # [dump] Cube 21:39:11: status 0x30 carries 00 02 00 00, not temperature.
    assert parse_box_info(0x30, bytes.fromhex("00020000")) is None
    assert parse_box_info(0x00, b"\x1a") is None


def test_cmd_box_info_reports_and_caches(conn):
    # [dump] the 22:08 reply: status 0x0C (EXTRUDE_ERR8 still latched in the box).
    conn._serial = CaptureSerial(conn, BOX_INFO_ERR8)
    cmd = DummyCmd({})
    conn.cmd_CFS_BOX_INFO(cmd)
    assert conn._serial.done()
    assert "26 C, 28 %RH, status 0x0C EXTRUDE_ERR8" in cmd.messages[-1]
    status = conn.get_status()
    assert status["box_temperature"] == 26
    assert status["box_humidity"] == 28
    assert status["box_info_status"] == "0x0C EXTRUDE_ERR8"
    assert status["box_info_raw"] == "1A1C0004"


def test_status_30_reply_keeps_the_last_reading(conn):
    # [dump] an OK reading, then a status 0x30 reply: the reading stays.
    conn._serial = CaptureSerial(conn, BOX_INFO_OK + BOX_INFO_30)
    conn.cmd_CFS_BOX_INFO(DummyCmd({}))
    cmd = DummyCmd({})
    conn.cmd_CFS_BOX_INFO(cmd)
    assert "no temperature/humidity" in cmd.messages[-1]
    status = conn.get_status()
    assert status["box_temperature"] == 26 and status["box_humidity"] == 28
    assert status["box_info_status"].startswith("0x30")


def test_heartbeat_reads_box_info_every_interval(conn):
    # [dump] frames: A2 answered, then the 0x0A read; the next tick inside the
    # interval sends A2 only.
    conn._presence_next = float("inf")
    conn._wheel_next = float("inf")
    conn._rfid_next = float("inf")
    conn._serial = CaptureSerial(conn, A2_OK + BOX_INFO_OK + A2_OK)
    conn._heartbeat(0.0)
    conn._heartbeat(4.0)
    assert conn._serial.done()
    assert conn.get_status()["box_temperature"] == 26


def test_box_info_interval_0_sends_no_read(conn):
    # [logic]
    conn.box_info_interval = 0.0
    conn._presence_next = float("inf")
    conn._wheel_next = float("inf")
    conn._rfid_next = float("inf")
    conn._serial = CaptureSerial(conn, A2_OK)
    conn._heartbeat(0.0)
    assert conn._serial.done()


def test_temperature_sensor_gets_each_reading(conn):
    # [logic] [temperature_sensor cfs_box] sensor_type: creality_cfs
    factory = conn.printer.heaters.sensor_factories["creality_cfs"]
    sensor = factory(DummyConfig())
    got = []
    sensor.setup_minmax(-20.0, 80.0)
    sensor.setup_callback(lambda t, temp: got.append(temp))
    assert sensor.get_report_time_delta() == conn.box_info_interval
    conn._serial = CaptureSerial(conn, BOX_INFO_OK + BOX_INFO_30)
    conn.cmd_CFS_BOX_INFO(DummyCmd({}))
    conn.cmd_CFS_BOX_INFO(DummyCmd({}))
    assert got == [26.0]  # the 0x30 reply pushes nothing


class SensorConfig(DummyConfig):
    """[temperature_sensor <name>] section as Klipper passes it to the factory."""

    def __init__(self, name="cfs_box", **values):
        super().__init__()
        self.section = "temperature_sensor " + name
        self.values = values

    def get_name(self):
        return self.section

    def get(self, key, default=None):
        return self.values.get(key, default)


def test_humidity_alias_for_mainsail(conn):
    # [dump] Mainsail shows extra keys of "sht3x <name>" under
    # temperature_sensor <name>: the alias carries the 0x0A reading.
    factory = conn.printer.heaters.sensor_factories["creality_cfs"]
    factory(SensorConfig())
    alias = conn.printer.objects["sht3x cfs_box"]
    assert alias.get_status() == {"temperature": None, "humidity": None}
    conn._serial = CaptureSerial(conn, BOX_INFO_OK)
    conn.cmd_CFS_BOX_INFO(DummyCmd({}))
    assert alias.get_status() == {"temperature": 26.0, "humidity": 28.0}


def test_humidity_alias_can_be_turned_off(conn):
    # [logic] humidity_object: (empty) registers no alias.
    factory = conn.printer.heaters.sensor_factories["creality_cfs"]
    factory(SensorConfig(humidity_object=""))
    assert not [k for k in conn.printer.objects if k.startswith("sht3x")]
