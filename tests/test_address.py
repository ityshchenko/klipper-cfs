"""Re-addressing the box after a CFS power loss (A1 broadcast, A0 assign)."""

import sys
import types

import pytest

serial_stub = types.ModuleType("serial")
serial_stub.Serial = object
serial_stub.SerialException = Exception
sys.modules.setdefault("serial", serial_stub)

from extras.creality_cfs import CfsConnection  # noqa: E402
from tests.capture_replay import (  # noqa: E402
    A1_UNANSWERED,
    A2_MISS,
    A2_OK,
    A2_OK_STATE_01,
    BOX_UID,
    READDRESS,
    READDRESS_STATE_01,
    CaptureSerial,
    hexb,
)
from tests.test_debug_dump import DumpConfig  # noqa: E402
from tests.test_structures import DummyCmd  # noqa: E402


def make_conn(**values):
    c = CfsConnection(DumpConfig(values))
    c._connected = True
    return c


@pytest.fixture
def conn():
    return make_conn()


def test_heartbeat_readdresses_a_box_that_lost_its_address(conn):
    # [dump] feed capture 2026-12-10 02:19:53-02:20:20, byte for byte: A2 gets
    # no answer, A1 is answered from FE with the UID, A0 gives address 01 back.
    conn._serial = CaptureSerial(conn, A2_MISS + READDRESS)
    conn._heartbeat_misses = 2  # the next miss would reopen the port
    reopened = []
    conn._disconnect = lambda: reopened.append(True)
    conn._heartbeat(0.0)
    assert conn._serial.done()
    assert conn._heartbeat_misses == 0
    assert reopened == []
    status = conn.get_status()
    assert status["box_uid"] == BOX_UID.upper()
    assert status["readdress_count"] == 1
    assert status["last_readdress_age"] == 0.0


def test_next_heartbeat_after_readdress_is_answered(conn):
    # [dump] 02:20:20: after A0 the box answers A2 at 01 again.
    conn._serial = CaptureSerial(conn, A2_MISS + READDRESS + A2_OK)
    conn._presence_next = float("inf")  # no presence read in this test
    conn._wheel_next = float("inf")
    conn._rfid_next = float("inf")
    conn._box_info_next = float("inf")  # nor a box info read
    conn._heartbeat(0.0)
    conn._heartbeat(4.0)
    assert conn._serial.done()
    assert conn._heartbeat_misses == 0


def test_addressed_box_gets_no_broadcast(conn):
    # [dump] control: A2 is answered, so nothing else is sent (Cube capture
    # 2026-12-08: an addressed box never answers A1 anyway).
    conn._serial = CaptureSerial(conn, A2_OK)
    conn._presence_next = float("inf")
    conn._wheel_next = float("inf")
    conn._rfid_next = float("inf")
    conn._box_info_next = float("inf")
    conn._heartbeat(0.0)
    assert conn._serial.writes == [hexb(A2_OK[0][0])]
    assert conn.get_status()["box_uid"] == BOX_UID.upper()  # learned from A2
    assert conn.get_status()["readdress_count"] == 0


def test_no_a1_answer_counts_a_miss_and_reopens_as_before(conn):
    # [logic] Box off or adapter gone: nothing answers A1, no A0 is sent, and the
    # port is reopened after heartbeat_misses misses.
    conn._serial = CaptureSerial(conn, (A2_MISS + A1_UNANSWERED) * 3)
    reopened = []
    conn._disconnect = lambda: reopened.append(True)
    for n in range(1, 4):
        conn._heartbeat(0.0)
        assert conn._heartbeat_misses == n
    assert reopened == [True]
    assert all(not w.startswith(hexb("f7fe1000a0")) for w in conn._serial.writes)


def test_short_a1_reply_sends_no_a0(conn, caplog):
    short = conn._build_frame(0xFE, 0x00, 0xA1, b"\x01\x00").hex()
    conn._serial = CaptureSerial(conn, A2_MISS + [(READDRESS[0][0], short)])
    conn._heartbeat(0.0)
    assert conn._serial.done()
    assert conn._heartbeat_misses == 1
    assert "expected 14" in caplog.text


def test_a1_answered_but_not_a0_counts_a_miss(conn, caplog):
    conn._serial = CaptureSerial(
        conn, A2_MISS + READDRESS[:1] + [(READDRESS[1][0], None)]
    )
    conn._heartbeat(0.0)
    assert conn._serial.done()
    assert conn._heartbeat_misses == 1
    assert conn.get_status()["readdress_count"] == 0
    assert "answered A1 but not A0" in caplog.text


def test_auto_address_off_sends_no_broadcast():
    c = make_conn(auto_address=False)
    c._serial = CaptureSerial(c, A2_MISS)
    c._heartbeat(0.0)
    assert c._serial.done()
    assert c._heartbeat_misses == 1


def test_no_broadcast_during_a_feed(conn):
    # [log] The box does not answer A2 while it feeds; that is not an address loss.
    conn._serial = CaptureSerial(conn, [])
    conn._feed_active = True
    conn._heartbeat(0.0)
    assert conn._serial.writes == []


def test_address_timeout_default_covers_the_slowest_a1_reply():
    # [log] A1 answered after 0.2 to 0.97 s over 7 power cycles (2026-12-10..12).
    assert make_conn().address_timeout == 2.0


def test_readdress_waits_address_timeout_for_each_reply():
    c = make_conn(address_timeout=2.5)
    waits = []
    real = c._wait_for_reply

    def spy(deadline, addr, fn):
        waits.append(round(deadline - c.reactor.monotonic(), 3))
        return real(deadline, addr, fn)

    c._wait_for_reply = spy
    c._serial = CaptureSerial(c, READDRESS)
    assert c._readdress() == hexb(BOX_UID)
    assert waits == [2.5, 2.5]


def test_readdress_skips_when_the_bus_is_busy(conn):
    conn._serial = CaptureSerial(conn, [])
    conn._bus_busy = True
    assert conn._readdress() is None
    assert conn._serial.writes == []


def test_cfs_address_command_assigns_and_reports(conn):
    # [dump] same A1/A0 frames; works while the link is marked down.
    conn._connected = False
    conn._heartbeat_misses = 2
    conn._serial = CaptureSerial(conn, READDRESS)
    cmd = DummyCmd({})
    conn.cmd_CFS_ADDRESS(cmd)
    assert conn._serial.done()
    assert cmd.messages == [
        "cfs_address: assigned address 01 to UID %s" % BOX_UID.upper()
    ]
    assert conn._connected and conn._heartbeat_misses == 0


def test_cfs_address_command_without_answer(conn):
    conn._serial = CaptureSerial(conn, A1_UNANSWERED)
    cmd = DummyCmd({})
    conn.cmd_CFS_ADDRESS(cmd)
    assert "no unaddressed box answered A1" in cmd.messages[0]


def test_cfs_address_needs_an_open_port(conn):
    conn._serial = None
    with pytest.raises(RuntimeError, match="not open"):
        conn.cmd_CFS_ADDRESS(DummyCmd({}))


def test_readdress_is_noted_in_the_debug_dump(conn):
    notes = []
    conn.debug_dump.note = notes.append
    conn._serial = CaptureSerial(conn, READDRESS)
    conn._readdress()
    assert notes == [
        "box was unaddressed (power loss?), assigned address 01 to UID %s"
        % BOX_UID.upper()
    ]


# --- box state byte (01 <state> + UID) ----------------------------------------


def test_state_00_after_a_full_power_cycle(conn):
    # [dump] cycles 1 and 4-6: 01 00 + UID.
    conn._serial = CaptureSerial(conn, A2_MISS + READDRESS)
    conn._heartbeat(0.0)
    assert conn.get_status()["box_state"] == 0


def test_state_01_after_cfs_only_power_loss_is_reported_once(conn, caplog):
    # [dump] cycle 2, 2026-12-10 17:36:29: A1 and A0 replies carry 01 01. In
    # that state no function request was answered (0 of 335 presence reads)
    # until a full power cycle.
    conn._serial = CaptureSerial(conn, A2_MISS + READDRESS_STATE_01 + A2_OK_STATE_01)
    conn._presence_next = float("inf")
    conn._wheel_next = float("inf")
    conn._rfid_next = float("inf")
    conn._box_info_next = float("inf")
    conn._heartbeat(0.0)
    conn._heartbeat(4.0)
    assert conn._serial.done()
    assert conn.get_status()["box_state"] == 1
    assert conn.get_status()["readdress_count"] == 1
    assert caplog.text.count("box reports state 01") == 1
    assert "Power off the printer and the CFS together" in caplog.text


def test_state_back_to_00_is_logged(conn, caplog):
    caplog.set_level("INFO")
    conn._serial = CaptureSerial(conn, A2_OK_STATE_01 + A2_OK)
    conn._presence_next = float("inf")
    conn._wheel_next = float("inf")
    conn._rfid_next = float("inf")
    conn._box_info_next = float("inf")
    conn._heartbeat(0.0)
    conn._heartbeat(4.0)
    assert conn.get_status()["box_state"] == 0
    assert "box state back to 00" in caplog.text


def test_heartbeat_in_state_01_sends_only_a2(conn):
    # [dump] A2 answered with 01 01 (2026-12-10 17:36 and 2026-12-13 03:42 on the
    # printer); every read is due, but none is sent.
    conn._box_state = 1
    conn._serial = CaptureSerial(conn, A2_OK_STATE_01 + A2_OK_STATE_01)
    conn._heartbeat(0.0)
    conn._heartbeat(4.0)
    assert conn._serial.done()
    assert conn.get_status()["heartbeat_misses"] == 0


def test_function_request_in_state_01_fails_at_once_with_the_reason(conn):
    # [logic] no frame written, no timeout wait.
    conn._box_state = 1
    conn._serial = CaptureSerial(conn, [])
    cmd = DummyCmd({})
    with pytest.raises(Exception, match="state 01.*Power off the printer and the CFS"):
        conn.cmd_CFS_BOX_INFO(cmd)
    assert conn._serial.writes == []


def test_state_messages_go_to_the_console_and_reads_resume(conn):
    # [dump] 01 01 then 01 00 in the A2 replies.
    conn._presence_next = conn._box_info_next = float("inf")
    conn._wheel_next = conn._rfid_next = float("inf")
    conn._serial = CaptureSerial(conn, A2_OK_STATE_01)
    conn._heartbeat(0.0)
    assert any("state 01" in m for m in conn.gcode.messages)
    conn._serial = CaptureSerial(conn, A2_OK)
    conn._heartbeat(4.0)
    assert any(m.startswith("cfs: box state back to 00") for m in conn.gcode.messages)
    # The same tick reads presence, box info, the wheel and the tags.
    sent = [w.hex() for w in conn._serial.writes]
    assert sent[1:] == [
        "f70104ff0800db",
        "f70103ff0a5c",
        "f70104ff0e01a2",
        "f70104ff020f74",
    ]
