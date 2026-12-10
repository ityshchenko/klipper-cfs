"""Feed and rewind: wire format from the 2026-12-08 captures, and the feed loop."""

import struct
import sys
import types

import pytest

serial_stub = types.ModuleType("serial")
serial_stub.Serial = object
serial_stub.SerialException = Exception
sys.modules.setdefault("serial", serial_stub)

from extras.creality_cfs import CfsConnection, _decode_float_be, run_feed  # noqa: E402
from tests.test_structures import DummyCmd, DummyConfig  # noqa: E402


def _bytes(hex_str):
    return bytes.fromhex(hex_str.replace(" ", ""))


def _f32(value):
    return struct.pack(">f", value)


@pytest.fixture
def conn():
    c = CfsConnection(DummyConfig())
    c._connected = True
    c._serial = object()
    c.reactor.pause = lambda when: None
    return c


# --- wire format -----------------------------------------------------------


@pytest.mark.parametrize(
    "fn, payload, raw",
    [
        # Feed start, slot 2 (mask 02), from `21:38:22.437 < 01 ff 10 020000`
        (0x10, bytes([0x02, 0x00, 0x00]), "f70106ff100200007e"),
        # Feed start, slot 1 (mask 01), spool1 capture `10 010000`
        (0x10, bytes([0x01, 0x00, 0x00]), "f70106ff10010000c3"),
        # Feed stop, slot 1 (mask 01), spool1 capture `10 010600`
        (0x10, bytes([0x01, 0x06, 0x00]), "f70106ff10010600bd"),
        # Feed stop, slot 4 (mask 08), Cube capture `10 080600`
        (0x10, bytes([0x08, 0x06, 0x00]), "f70106ff1008060087"),
        # Rewind, slot 2 op 01, from `21:38:39 < 0x11 02 01`
        (0x11, bytes([0x02, 0x01]), "f70105ff110201d8"),
        # Rewind, slot 1 op 00 (spool1 capture)
        (0x11, bytes([0x01, 0x00]), "f70105ff110100e0"),
    ],
)
def test_frames_match_capture(conn, fn, payload, raw):
    assert conn._build_frame(0x01, 0xFF, fn, payload) == _bytes(raw)


def test_feed_poll_reply_decodes_length():
    # Capture reply `f7 01 07 00 10 c4 40 83 c0 ..` -> -770.06
    assert round(_decode_float_be(_bytes("c44083c0")), 2) == -770.06


# --- run_feed loop ---------------------------------------------------------


class Script:
    """Feeds scripted poll replies and records the calls."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []
        self.starts = 0
        self.stops = 0
        self.pauses = []

    def start(self):
        self.starts += 1

    def poll(self):
        self.calls.append("poll")
        return self.replies.pop(0)

    def stop(self, reason=None):
        self.stops += 1
        self.stop_reason = reason

    def pause(self, seconds):
        self.pauses.append(seconds)


def _run(script, length=1000.0, stall_polls=2, epsilon=0.5, max_time=120.0):
    return run_feed(
        script.start,
        script.poll,
        script.stop,
        script.pause,
        length,
        2.0,
        stall_polls,
        epsilon,
        max_time,
    )


def test_stall_fixture_stops_at_third_flat_reading():
    # Stall sequence, slot 2, 21:38:28 to 21:38:36 (fixture plan 2.1).
    # The first reading is the baseline; the next two are flat.
    script = Script([(0x00, -708.35), (0x00, -708.35), (0x00, -708.35)])
    reason, moved, _ = _run(script)
    assert reason == "stall"
    assert moved == 0.0
    assert script.stops == 1
    assert len(script.calls) == 3


def test_error_status_stops_feed_at_once():
    # 21:38:30 reply has status 0x0c while the length is flat.
    script = Script([(0x00, -708.35), (0x0C, -708.35)])
    reason, _, detail = _run(script)
    assert reason == "status"
    assert "0x0C" in detail
    assert script.stops == 1


def test_feed_completes_when_length_reached():
    script = Script(
        [(0x00, -770.06), (0x00, -1074.56), (0x00, -1399.08), (0x00, -1723.98)]
    )
    reason, moved, _ = _run(script, length=900.0)
    assert reason == "ok"
    assert moved == pytest.approx(1723.98 - 770.06, abs=0.01)
    assert script.stops == 1


def test_feed_timeout_stops_feed():
    replies = [(0x00, -100.0 - 10.0 * i) for i in range(50)]
    script = Script(replies)
    reason, _, _ = _run(script, length=10000.0, max_time=6.0)
    assert reason == "timeout"
    assert script.stops == 1


def test_stop_sent_even_when_poll_raises():
    script = Script([])

    def bad_poll():
        raise RuntimeError("serial dropped")

    with pytest.raises(RuntimeError):
        run_feed(
            script.start, bad_poll, script.stop, script.pause, 100.0, 2.0, 2, 0.5, 60.0
        )
    assert script.stops == 1


# --- command level ---------------------------------------------------------


def _reply(status, data=b""):
    return {
        "tx": b"",
        "rx": b"",
        "parsed": {"status": status, "data": data, "fn": 0x10},
    }


def test_cmd_feed_sends_mask_and_stops(conn):
    sent = []
    polls = [
        _reply(0x00, _f32(-708.35)),
        _reply(0x00, _f32(-720.0)),
        _reply(0x00, _f32(-820.0)),
    ]

    def fake_query(addr, fn, data, wait=True, timeout=None):
        sent.append((addr, fn, bytes(data), wait, timeout))
        if wait is False:
            return _reply(0x00)  # stop: no reply expected
        if data[1] == 0x00:
            return _reply(0x00, b"\x00")  # start
        if data[1] == 0x04:
            return _reply(0x00)  # sub 04: empty reply
        return polls.pop(0)  # sub 05 poll

    conn._query_frame = fake_query
    conn.cmd_CFS_FEED(DummyCmd({"SPOOL": 2, "LENGTH": 100.0, "ADDR": 1}))

    assert sent[0] == (
        1,
        0x10,
        bytes([0x02, 0x00, 0x00]),
        True,
        conn.feed_start_timeout,
    )
    assert sent[1][2] == bytes([0x02, 0x04, 0x00])
    assert sent[2][2] == bytes([0x02, 0x05, 0x00])
    # Stop is sub 04 then sub 06, both without a reply wait.
    assert sent[-2][2] == bytes([0x02, 0x04, 0x00]) and sent[-2][3] is False
    assert sent[-1][2] == bytes([0x02, 0x06, 0x00]) and sent[-1][3] is False
    assert conn.error_state is None


def test_cmd_feed_start_timeout_stops_and_latches(conn):
    sent = []

    def fake_query(addr, fn, data, wait=True, timeout=None):
        sent.append((bytes(data), wait))
        if wait is False:
            return _reply(0x00)
        # The start reply never comes (the 2026-12-09 failure).
        raise RuntimeError("cfs response timeout")

    conn._query_frame = fake_query
    with pytest.raises(RuntimeError, match="cfs response timeout"):
        conn.cmd_CFS_FEED(DummyCmd({"SPOOL": 1, "LENGTH": 50.0, "ADDR": 1}))
    assert (bytes([0x01, 0x04, 0x00]), False) in sent
    assert (bytes([0x01, 0x06, 0x00]), False) in sent
    assert conn.error_state is not None


def test_cmd_feed_latches_error_until_reset(conn):
    polls = [_reply(0x00, _f32(-708.35)), _reply(0x0C, _f32(-708.35))]

    def fake_query(addr, fn, data, wait=True, timeout=None):
        if wait is False:
            return _reply(0x00)
        if data[1] == 0x00:
            return _reply(0x00, b"\x00")
        if data[1] == 0x04:
            return _reply(0x00)
        return polls.pop(0)

    conn._query_frame = fake_query
    with pytest.raises(RuntimeError, match="cfs feed failed"):
        conn.cmd_CFS_FEED(DummyCmd({"SPOOL": 2, "LENGTH": 100.0, "ADDR": 1}))
    assert conn.error_state is not None

    with pytest.raises(RuntimeError, match="error latched"):
        conn.cmd_CFS_FEED(DummyCmd({"SPOOL": 2, "LENGTH": 100.0}))

    conn.cmd_CFS_RESET_ERROR(DummyCmd({}))
    assert conn.error_state is None


def test_cmd_rewind_payloads(conn):
    seen = []

    def fake_query(addr, fn, data, wait=True, timeout=None):
        seen.append((fn, bytes(data), timeout))
        return _reply(0x00)

    conn._query_frame = fake_query
    conn.cmd_CFS_REWIND(DummyCmd({"SPOOL": 3, "OP": 0, "ADDR": 1}))
    conn.cmd_CFS_REWIND(DummyCmd({"SPOOL": 3, "OP": 1, "ADDR": 1}))
    assert seen == [
        (0x11, bytes([0x04, 0x00]), conn.rewind_timeout),
        (0x11, bytes([0x04, 0x01]), conn.rewind_timeout),
    ]


def test_cmd_rewind_error_latches(conn):
    conn._query_frame = lambda addr, fn, data, wait=True, timeout=None: _reply(0x19)
    with pytest.raises(RuntimeError, match="rewind failed"):
        conn.cmd_CFS_REWIND(DummyCmd({"SPOOL": 2, "OP": 0, "ADDR": 1}))
    assert conn.error_state.startswith("rewind status 0x19")


# --- heartbeat and link loss -----------------------------------------------


def test_heartbeat_ok_keeps_link(conn):
    conn._probe = lambda: True
    nxt = conn._heartbeat(10.0)
    assert nxt == pytest.approx(10.0 + conn.heartbeat_interval)
    assert conn._heartbeat_misses == 0
    assert conn._connected is True


def test_heartbeat_misses_reopen_port(conn):
    closed = []
    conn._probe = lambda: False
    conn._disconnect = lambda: closed.append(True) or setattr(conn, "_connected", False)
    for _ in range(conn.heartbeat_misses_max - 1):
        conn._heartbeat(0.0)
    assert closed == []
    conn._heartbeat(0.0)
    assert closed == [True]
    assert conn._last_error == "heartbeat lost"


def test_heartbeat_reconnects_when_down(conn):
    conn._connected = False
    attempts = []
    conn._do_connect = lambda: (
        attempts.append(True) or setattr(conn, "_connected", True)
    )
    conn._heartbeat(0.0)
    assert attempts == [True]
    assert conn._heartbeat_misses == 0


def test_heartbeat_disabled_by_closing(conn):
    conn._closing = True
    assert conn._heartbeat(0.0) == conn.reactor.NEVER


def test_reader_stop_marks_link_down(conn):
    class BrokenSerial:
        def read(self, _n):
            raise OSError("unplugged")

        def close(self):
            pass

    conn._serial = BrokenSerial()
    conn._connected = True
    conn._rx_stop.clear()
    conn._rx_loop()
    assert conn._connected is False
    assert "unplugged" in conn._last_error


# --- sensor stop, replayed from the Cube capture ---------------------------

from tests.capture_replay import SLOT4_LOAD, CaptureSerial, FakeSensor  # noqa: E402


def _sensor_conn(conn, sensor):
    conn.printer.objects["filament_switch_sensor filament_sensor_2"] = sensor
    return conn


def test_sensor_stop_matches_stock_load_frames(conn):
    sensor = FakeSensor()
    polls = {"n": 0}

    def on_write(frame):
        # The extruder sensor trips after the sixth poll, as in the capture.
        if frame == bytes.fromhex("f70106ff10080500b8"):
            polls["n"] += 1
            if polls["n"] == 6:
                sensor.detected = True

    _sensor_conn(conn, sensor)
    conn._serial = CaptureSerial(conn, SLOT4_LOAD, on_write)
    conn.cmd_CFS_FEED(
        DummyCmd({"SPOOL": 4, "LENGTH": 2500.0, "SENSOR": "filament_sensor_2"})
    )
    # Same frames in the same order as the stock host: no sub 04 before 06.
    assert conn._serial.done()
    status = conn.get_status()
    assert status["last_feed_reason"] == "sensor"
    assert status["last_feed_spool"] == 4
    assert status["last_feed_length"] == pytest.approx(2354.64 - 770.06, abs=0.01)
    assert conn.error_state is None


def test_sensor_feed_that_runs_out_of_length_latches(conn):
    sensor = FakeSensor()
    _sensor_conn(conn, sensor)
    # The sensor never trips. LENGTH 500 is passed at the third poll (629
    # from the baseline), so the feed ends by length: stop is 04 then 06.
    script = SLOT4_LOAD[:5] + [
        ("f70106ff10080400ad", None),
        ("f70106ff1008060087", None),
    ]
    conn._serial = CaptureSerial(conn, script)
    with pytest.raises(RuntimeError, match="cap"):
        conn.cmd_CFS_FEED(
            DummyCmd({"SPOOL": 4, "LENGTH": 500.0, "SENSOR": "filament_sensor_2"})
        )
    assert conn._serial.done()
    assert conn.get_status()["last_feed_reason"] == "cap"
    assert conn.error_state is not None


def test_sensor_feed_unknown_sensor_sends_nothing(conn):
    conn._serial = CaptureSerial(conn, [])
    with pytest.raises(RuntimeError, match="no \\[filament_switch_sensor"):
        conn.cmd_CFS_FEED(DummyCmd({"SPOOL": 2, "LENGTH": 100.0, "SENSOR": "nope"}))
    assert conn._serial.writes == []


def test_sensor_feed_refuses_when_sensor_already_detects(conn):
    sensor = FakeSensor()
    sensor.detected = True
    _sensor_conn(conn, sensor)
    conn._serial = CaptureSerial(conn, [])
    with pytest.raises(RuntimeError, match="already detects"):
        conn.cmd_CFS_FEED(
            DummyCmd({"SPOOL": 2, "LENGTH": 100.0, "SENSOR": "filament_sensor_2"})
        )
    assert conn._serial.writes == []


def test_run_feed_checks_sensor_between_polls():
    script = Script([(0x00, -770.06), (0x00, -1074.56), (0x00, -1399.08)])
    checks = {"n": 0}

    def should_stop():
        checks["n"] += 1
        return checks["n"] > 50  # trips during the second wait

    reason, moved, _ = run_feed(
        script.start,
        script.poll,
        script.stop,
        script.pause,
        5000.0,
        2.0,
        2,
        0.5,
        120.0,
        should_stop=should_stop,
        check_interval=0.05,
    )
    assert reason == "sensor"
    assert script.stop_reason == "sensor"
    assert len(script.calls) == 2
    assert moved == pytest.approx(1074.56 - 770.06, abs=0.01)
    assert all(p <= 0.05 + 1e-9 for p in script.pauses)


def test_heartbeat_does_not_probe_or_close_port_during_feed(conn):
    # Live 2026-12-10 02:28: the box did not answer A2 while feeding slot 2,
    # three misses closed the port, and the feed stop was never sent.
    # The stock host sends no A2 during a feed (Cube 21:34:24-39). Here the
    # heartbeat fires every 4 s of feed time; the capture script has no A2,
    # so any probe would fail the frame check.
    sensor = FakeSensor()
    polls = {"n": 0}

    def on_write(frame):
        if frame == bytes.fromhex("f70106ff10080500b8"):
            polls["n"] += 1
            if polls["n"] == 6:
                sensor.detected = True

    _sensor_conn(conn, sensor)
    conn._serial = CaptureSerial(conn, SLOT4_LOAD, on_write)
    clock = {"t": 0.0, "next_beat": 4.0}

    def pause(_waketime):
        clock["t"] += 0.05
        if clock["t"] >= clock["next_beat"]:
            clock["next_beat"] += conn.heartbeat_interval
            conn._heartbeat(clock["t"])

    conn.reactor.pause = pause
    conn.cmd_CFS_FEED(
        DummyCmd({"SPOOL": 4, "LENGTH": 2500.0, "SENSOR": "filament_sensor_2"})
    )
    assert conn._serial.done()  # stop 10 08 06 00 was sent, no A2 in between
    assert conn._connected is True
    assert conn._heartbeat_misses == 0
    assert conn.get_status()["last_feed_reason"] == "sensor"
