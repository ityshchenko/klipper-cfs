"""Bus layer: frame splitting, reply matching, heartbeat sharing, and the
commands corrected after the comparison with tomaspakosta/k1c-cfs-klipper.

Every expected frame below is copied from
dumps/capture-2026-12-08-cube-orca-t-sequence/frames_decoded.txt.
"""

import sys
import types

import pytest

serial_stub = types.ModuleType("serial")
serial_stub.Serial = object
serial_stub.SerialException = Exception
sys.modules.setdefault("serial", serial_stub)

from extras.creality_cfs import CfsConnection, split_frames, status_name  # noqa: E402
from tests.test_structures import DummyCmd, DummyConfig  # noqa: E402


def _bytes(hex_str):
    return bytes.fromhex(hex_str.replace(" ", ""))


class FakeSerial:
    """Records writes. Each write queues the scripted reply frames."""

    def __init__(self, conn, replies=None):
        self.conn = conn
        self.writes = []
        self.replies = list(replies or [])

    def write(self, data):
        self.writes.append(bytes(data))
        if self.replies:
            for frame in self.replies.pop(0):
                self.conn._rx_queue.put((0.0, _bytes(frame)))

    def flush(self):
        pass


@pytest.fixture
def conn():
    c = CfsConnection(DummyConfig())
    c._connected = True
    return c


# --- split_frames ----------------------------------------------------------


def test_split_two_frames_in_one_read():
    frames, rest, dropped = split_frames(_bytes("f701030004a1 f701030011ca"))
    assert frames == [_bytes("f701030004a1"), _bytes("f701030011ca")]
    assert rest == b"" and dropped == 0


def test_split_frame_across_reads():
    frames, rest, _ = split_frames(_bytes("f70107000a19"))
    assert frames == [] and rest == _bytes("f70107000a19")
    frames, rest, _ = split_frames(rest + _bytes("1e000081"))
    assert frames == [_bytes("f70107000a191e000081")] and rest == b""


def test_split_drops_junk_and_bad_crc():
    bad = _bytes("f701030004a2")  # CRC wrong by one
    frames, rest, dropped = split_frames(b"\x00\x55" + bad + _bytes("f701030011ca"))
    assert frames == [_bytes("f701030011ca")]
    assert rest == b""
    assert dropped == 2 + len(bad)


def test_rx_loop_joins_split_frame_and_drops_stale_partial(conn):
    frame_a = conn._build_frame(0x01, 0x00, 0x08, b"\x0f")
    frame_b = _bytes("f701030011ca")
    # frame_a arrives in two reads. Then 'f7 01' arrives and the line goes
    # idle (empty read): that partial is dropped, so it cannot swallow
    # frame_b by reading frame_b's F7 as its length byte.
    reads = [frame_a[:4], frame_a[4:] + frame_b[:2], b"", frame_b]

    class ChunkSerial:
        def read(self, _n):
            if not reads:
                conn._rx_stop.set()
                return b""
            return reads.pop(0)

    conn._serial = ChunkSerial()
    conn._rx_stop.clear()
    conn._rx_loop()
    got = []
    while not conn._rx_queue.empty():
        got.append(conn._rx_queue.get_nowait()[1])
    assert got == [frame_a, frame_b]


# --- reply wait and matching ----------------------------------------------


def test_wait_times_out_by_yielding_to_reactor(conn):
    conn._serial = FakeSerial(conn)
    start = conn.reactor.now
    with pytest.raises(RuntimeError, match="cfs response timeout"):
        conn._query_frame(0x01, 0x05, b"", timeout=1.0)
    # The simulated clock moved only through reactor.pause.
    assert conn.reactor.now == pytest.approx(start + 1.0)
    assert conn._bus_busy is False


def test_query_skips_late_reply_for_other_fn(conn):
    # A late 0x11 reply is queued before the 0x05 reply.
    conn._serial = FakeSerial(conn, [["f701030011ca", _to_frame(conn, 0x05, b"\x02")]])
    result = conn._query_frame(0x01, 0x05, b"")
    assert result["parsed"]["fn"] == 0x05
    assert result["parsed"]["data"] == b"\x02"


def _to_frame(conn, fn, data=b"", status=0x00):
    return conn._build_frame(0x01, status, fn, data).hex()


# --- heartbeat shares the bus ---------------------------------------------


def test_online_check_uses_stock_status_byte(conn):
    # Reply data is the captured box UID.
    uid = _bytes("01005c5130031491b0154c303933")
    conn._serial = FakeSerial(conn, [[_to_frame(conn, 0xA2, uid)]])
    assert conn._probe() is True
    # Stock request, 2386 times in the capture.
    assert conn._serial.writes == [_bytes("f7010300a2da")]


def test_heartbeat_does_not_count_miss_while_bus_busy(conn):
    conn._serial = FakeSerial(conn)
    conn._bus_busy = True
    conn._heartbeat(0.0)
    assert conn._heartbeat_misses == 0
    assert conn._serial.writes == []


# --- commands corrected by the comparison ---------------------------------


@pytest.mark.parametrize(
    "cmd, params, frame",
    [
        ("cmd_CFS_SET_PRINT_MODE", {"MODE": "IDLE"}, "f70105ff04000190"),
        ("cmd_CFS_SET_PRINT_MODE", {"SPOOL": 1}, "f70105ff04010082"),
        ("cmd_CFS_SET_PRINT_MODE", {"SPOOL": 3}, "f70105ff040400c3"),
        ("cmd_CFS_BUFFER_STATUS", {}, "f70103ff0571"),
        ("cmd_CFS_SET_PRE_LOADING", {"MASK": 15, "ACTION": "OPEN"}, "f70105ff0d0f0169"),
        ("cmd_CFS_TIGHTEN", {"ENABLE": 1}, "f70104ff0f01b7"),
        ("cmd_CFS_TIGHTEN", {"ENABLE": 0}, "f70104ff0f00b0"),
        ("cmd_CFS_REWIND_CHECK", {}, "f70105ff110000f5"),
        ("cmd_CFS_CLEAR_BOX_ERROR", {}, "f70105ff04000190"),
    ],
)
def test_command_frames_match_capture(conn, cmd, params, frame):
    sent = _bytes(frame)
    reply_data = b"\x00" if sent[4] == 0x05 else b""
    conn._serial = FakeSerial(conn, [[_to_frame(conn, sent[4], reply_data)]])
    getattr(conn, cmd)(DummyCmd(dict(params)))
    assert conn._serial.writes == [sent]


def test_buffer_status_is_cached_for_get_status(conn):
    conn._serial = FakeSerial(conn, [[_to_frame(conn, 0x05, b"\x01")]])
    gcmd = DummyCmd({})
    conn.cmd_CFS_BUFFER_STATUS(gcmd)
    assert "state_name=full" in gcmd.messages[0]
    assert conn.get_status()["buffer_state"] == 1


def test_clear_box_error_clears_latch_only_on_ok(conn):
    conn.error_state = "feed status: reply status 0x0C EXTRUDE_ERR8"
    conn._serial = FakeSerial(conn, [[_to_frame(conn, 0x04, b"", 0x03)]])
    with pytest.raises(RuntimeError, match="STATE_ERR"):
        conn.cmd_CFS_CLEAR_BOX_ERROR(DummyCmd({}))
    assert conn.error_state is not None
    conn._serial = FakeSerial(conn, [[_to_frame(conn, 0x04)]])
    conn.cmd_CFS_CLEAR_BOX_ERROR(DummyCmd({}))
    assert conn.error_state is None


def test_get_status_reports_link_and_latch(conn):
    conn.error_state = "rewind status 0x19 RETRUDE_ERR6?"
    conn._serial = FakeSerial(conn, [[_to_frame(conn, 0x11, b"", 0x19)]])
    conn.cmd_CFS_REWIND_CHECK(DummyCmd({}))
    status = conn.get_status()
    assert status["connected"] is True
    assert status["error_state"].startswith("rewind status 0x19")
    assert status["last_status"] == "0x19 RETRUDE_ERR6?"


def test_status_names():
    assert status_name(0x0C) == "0x0C EXTRUDE_ERR8"
    assert status_name(0x77) == "0x77 unknown"


def test_command_waiting_for_heartbeat_sees_closed_port(conn):
    # Live 2026-12-10 02:18:31: CFS_QUERY waited for the heartbeat probe,
    # the probe's third miss closed the port, and the command wrote to None.
    conn._serial = FakeSerial(conn)
    conn._bus_busy = True

    def pause(waketime):
        conn.reactor.now = waketime
        conn._bus_busy = False  # probe finished ...
        conn._serial = None  # ... and the heartbeat closed the port
        conn._connected = False

    conn.reactor.pause = pause
    with pytest.raises(RuntimeError, match="cfs is not connected"):
        conn.cmd_CFS_QUERY(
            DummyCmd({"FN": 0xA1, "ADDR": 0xFE, "STATUS": 0, "DATA_HEX": "FEFE"})
        )
    assert conn._bus_busy is False


def test_connections_bank_does_not_overwrite_presence(conn):
    # Live 2026-12-10 02:20:37: bank 00 replied 0F, bank 01 replied 00.
    conn._serial = FakeSerial(conn, [["f7010400080fdd"], ["f70104000800f0"]])
    conn.cmd_CFS_FILAMENT_STATUS(DummyCmd({}))
    conn.cmd_CFS_FILAMENT_STATUS(DummyCmd({"DATA_HEX": "01"}))
    # Request frames as in the Cube capture (21:25:18 and 21:33:37).
    assert conn._serial.writes == [_bytes("f70104ff0800db"), _bytes("f70104ff0801dc")]
    assert conn.get_status()["mask"] == 0x0F


def test_connections_bank_reports_slot_in_path(conn):
    # Capture 2026-12-10 (dumps/capture-2026-12-10-feed-spools-2-4): bank 01
    # read 02 / 04 / 08 after the slot 2 / 3 / 4 loads and 00 after rewinds.
    assert conn.get_status()["path_spool"] is None
    conn._serial = FakeSerial(
        conn, [["f70104000808c8"], ["f70104000800f0"], ["f70104000802fe"]]
    )
    conn.cmd_CFS_FILAMENT_STATUS(DummyCmd({"DATA_HEX": "01"}))
    assert conn.get_status()["path_mask"] == 0x08
    assert conn.get_status()["path_spool"] == 4
    conn.cmd_CFS_FILAMENT_STATUS(DummyCmd({"DATA_HEX": "01"}))
    assert conn.get_status()["path_spool"] == 0
    # Bank 00 does not touch the path cache.
    conn.cmd_CFS_FILAMENT_STATUS(DummyCmd({}))
    assert conn.get_status()["path_spool"] == 0
    assert conn.get_status()["mask"] == 0x02


def test_runout_status_sends_bank_byte(conn):
    # Night capture 00:32:02: `f70103ff0852` (no bank byte) got 0x01
    # PARAMS_ERR. With bank 00 the box answers the presence mask (0F).
    conn._serial = FakeSerial(conn, [["f7010400080fdd"]])
    conn.cmd_CFS_RUNOUT_STATUS(DummyCmd({}))
    assert conn._serial.writes == [_bytes("f70104ff0800db")]
