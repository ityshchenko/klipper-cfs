"""Measuring wheel (fn 0x0E) and per-slot filament usage.

[dump] frames: stock Cube print capture 2026-12-08
(dumps/capture-2026-12-08-cube-orca-t-sequence/frames_decoded.txt 1028-1033 and
21:35:15) and the bench capture 2026-12-13
(dumps/capture-2026-12-13-bench-measuring-wheel/frames_decoded.txt 4381-4382).
"""

import math
import sys
import types

import pytest

serial_stub = types.ModuleType("serial")
serial_stub.Serial = object
serial_stub.SerialException = Exception
sys.modules.setdefault("serial", serial_stub)

from extras.creality_cfs import CfsConnection  # noqa: E402
from tests.capture_replay import (  # noqa: E402
    SLOT4_AFTER_LOAD,
    SLOT4_LOAD,
    CaptureSerial,
    FakeSensor,
)
from tests.test_structures import DummyCmd, DummyConfig  # noqa: E402

WHEEL_REQ = "f70104ff0e01a2"
# Stock, slot 4 printing after PRINT mode 04 08 00 (21:34:47).
CUBE_WHEEL_1 = (WHEEL_REQ, "f70107000ec518731c9f")  # 21:34:51 -2439.2
CUBE_WHEEL_2 = (WHEEL_REQ, "f70107000ec521c76b1d")  # 21:35:15 -2588.5
# Bench, idle after the rewind: same value as the feed poll 10 01 05 00.
BENCH_WHEEL = (WHEEL_REQ, "f70107000e4402266b92")  # 02:43:34 520.60


def _reply(conn, value):
    import struct

    from extras.creality_cfs import _crc8

    body = bytes([7, 0, 0x0E]) + struct.pack(">f", value)
    return (WHEEL_REQ, (bytes([0xF7, 1]) + body + bytes([_crc8(body)])).hex())


@pytest.fixture
def conn():
    c = CfsConnection(DummyConfig())
    c._connected = True
    c._presence_next = float("inf")
    c._rfid_next = float("inf")
    c.box_info_interval = 0.0
    return c


def test_wheel_read_decodes_the_bench_reply(conn):
    # [dump] the 0E value equals the feed counter at that moment (520.60).
    conn._serial = CaptureSerial(conn, [BENCH_WHEEL])
    assert conn._read_wheel() == pytest.approx(520.60, abs=0.01)
    assert conn._serial.done()
    assert conn.get_status()["wheel"] == pytest.approx(520.6, abs=0.01)


def test_print_consumption_between_two_stock_reads(conn):
    # [dump] slot 4 printing: two stock 0E reads 24 s apart, -2439.2 -> -2588.5.
    conn._wheel_slot = 4
    conn._serial = CaptureSerial(conn, [CUBE_WHEEL_1, CUBE_WHEEL_2])
    conn._read_wheel()
    conn._read_wheel()
    status = conn.get_status()
    assert status["usage_mm"][3] == pytest.approx(149.3, abs=0.1)
    assert status["usage_total_mm"] == pytest.approx(149.3, abs=0.1)
    assert status["usage_mm"][:3] == [0.0, 0.0, 0.0]


def test_heartbeat_reads_the_wheel_every_interval(conn):
    # [dump] A2 answered, then 0E; the next tick inside the interval sends A2 only.
    a2 = ("f7010300a2da", "f7011100a201005c5130031491b0154c303933fd")
    conn._serial = CaptureSerial(conn, [a2, CUBE_WHEEL_1, a2])
    conn._heartbeat(0.0)
    conn._heartbeat(4.0)
    assert conn._serial.done()
    assert conn.get_status()["wheel"] == pytest.approx(-2439.2, abs=0.1)


def test_print_mode_for_a_new_slot_reads_the_wheel_first(conn):
    # [dump] frames 04 08 00 as captured; the 0E before it is ours.
    # [logic] what moved before the switch goes to the old slot.
    conn._wheel_slot = 2
    conn._wheel_raw = 0.0
    conn._serial = CaptureSerial(
        conn, [_reply(conn, -100.0), SLOT4_AFTER_LOAD[1], _reply(conn, -150.0)]
    )
    conn.cmd_CFS_SET_PRINT_MODE(DummyCmd({"SPOOL": 4}))
    conn._read_wheel()
    assert conn._serial.done()
    status = conn.get_status()
    assert status["usage_mm"][1] == pytest.approx(100.0)
    assert status["usage_mm"][3] == pytest.approx(50.0)
    assert status["wheel_slot"] == 4


def test_no_wheel_read_on_switch_without_a_baseline(conn):
    # [logic] no baseline yet: the captured frame sequence is unchanged.
    conn._serial = CaptureSerial(conn, [SLOT4_AFTER_LOAD[1]])
    conn.cmd_CFS_SET_PRINT_MODE(DummyCmd({"SPOOL": 4}))
    assert conn._serial.done()
    assert conn._wheel_slot == 4


def test_feed_polls_count_for_the_fed_slot(conn):
    # [dump] the stock slot 4 load; the 0E before the start is ours.
    sensor = FakeSensor()
    conn.printer.objects["filament_switch_sensor filament_sensor_2"] = sensor
    conn._wheel_raw = -700.0
    conn._wheel_slot = 2
    polls = {"n": 0}

    def on_write(frame):
        if frame == bytes.fromhex("f70106ff10080500b8"):
            polls["n"] += 1
            if polls["n"] == 6:
                sensor.detected = True

    conn._serial = CaptureSerial(conn, [_reply(conn, -770.06)] + SLOT4_LOAD, on_write)
    conn.cmd_CFS_FEED(
        DummyCmd({"SPOOL": 4, "LENGTH": 2500.0, "SENSOR": "filament_sensor_2"})
    )
    assert conn._serial.done()
    usage = conn.get_status()["usage_mm"]
    assert usage[1] == pytest.approx(70.06, abs=0.05)
    assert usage[3] == pytest.approx(2354.64 - 770.06, abs=0.05)


def test_rewind_counts_back_for_the_same_slot(conn):
    # [logic] counter up = filament back on the spool: net usage goes down.
    conn._wheel_slot = 3
    conn._wheel_raw = -1000.0
    conn._usage_mm[2] = 1000.0
    rewind = ("f70105ff110401a6", "f701030011ca")
    conn._serial = CaptureSerial(conn, [rewind, _reply(conn, -200.0)])
    conn.cmd_CFS_REWIND(DummyCmd({"SPOOL": 3, "OP": 1}))
    assert conn._serial.done()
    assert conn.get_status()["usage_mm"][2] == pytest.approx(200.0)


def test_box_power_loss_starts_a_new_baseline(conn):
    # [logic] the counter restarts at 0 after a box power-on (bench 02:24).
    conn._wheel_slot = 2
    conn._wheel_raw = -5000.0
    conn._reset_wheel_baseline()
    conn._note_wheel(0.0)
    conn._note_wheel(-10.0)
    assert conn.get_status()["usage_mm"][1] == pytest.approx(10.0)


def test_unknown_slot_goes_to_unassigned(conn):
    # [logic]
    conn._note_wheel(0.0)
    conn._note_wheel(-25.0)
    status = conn.get_status()
    assert status["usage_unassigned_mm"] == pytest.approx(25.0)
    assert status["usage_total_mm"] == pytest.approx(25.0)
    assert status["usage_total_g"] == 0.0


def test_mm_per_unit_scales_the_usage(conn):
    # [logic] bench 2026-12-13: about 0.96 mm per unit.
    conn.wheel_mm_per_unit = 0.96
    conn._wheel_slot = 1
    conn._note_wheel(491.39)
    conn._note_wheel(-565.97)
    assert conn.get_status()["usage_mm"][0] == pytest.approx(1015.1, abs=0.1)


def test_grams_from_diameter_and_density(conn):
    # [logic] 1 m of 1.75 mm PLA (1.24 g/cm3) is about 2.98 g.
    expected = 1000.0 * math.pi * 0.875**2 * 1.24 / 1000.0
    assert conn._grams(1000.0, 1) == pytest.approx(expected)
    assert expected == pytest.approx(2.982, abs=0.001)


class _Cfg(DummyConfig):
    def __init__(self, density):
        super().__init__()
        self.density = density

    def get(self, key, default=None):
        if key == "filament_density":
            return self.density
        return super().get(key, default)


def test_density_option_takes_one_or_four_values():
    assert CfsConnection(_Cfg("1.27")).filament_density == [1.27] * 4
    four = CfsConnection(_Cfg("1.24, 1.24, 1.27 1.27")).filament_density
    assert four == [1.24, 1.24, 1.27, 1.27]
    for bad in ("1.2, 1.3", "abc", "1.2 0 1 1"):
        with pytest.raises(RuntimeError, match="filament_density"):
            CfsConnection(_Cfg(bad))


def test_usage_commands(conn):
    # [logic] CFS_USAGE_RESET reads the wheel first; CFS_USAGE SYNC=1 reads it again.
    conn._wheel_slot = 3
    conn._wheel_raw = -10.0
    conn._usage_mm[0] = 55.0
    conn._serial = CaptureSerial(conn, [_reply(conn, -20.0), _reply(conn, -1020.0)])
    reset = DummyCmd({})
    conn.cmd_CFS_USAGE_RESET(reset)
    assert conn.get_status()["usage_mm"] == [0.0, 0.0, 0.0, 0.0]
    conn.cmd_CFS_SET_DENSITY(DummyCmd({"SPOOL": 3, "DENSITY": 1.27}))
    cmd = DummyCmd({"SYNC": 1})
    conn.cmd_CFS_USAGE(cmd)
    assert conn._serial.done()
    text = cmd.messages[-1]
    grams = 1000.0 * math.pi * 0.875**2 * 1.27 / 1000.0
    assert "slot 3 1000.0 mm %.2f g (1.27 g/cm3)" % grams in text
    assert "total 1000.0 mm %.2f g" % grams in text
    assert "slot 1" not in text


def test_usage_with_nothing_moved(conn):
    cmd = DummyCmd({})
    conn.cmd_CFS_USAGE(cmd)
    assert cmd.messages[-1] == "cfs usage: nothing moved; total 0.0 mm 0.00 g"
