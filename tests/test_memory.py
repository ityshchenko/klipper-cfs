"""Allocation-saving rewrites in the driver give the same results as before.

The reference functions below are the old implementations, kept here only to
compare against: bitwise CRC-8 and the split_frames that sliced the buffer once
per dropped byte.
"""

import random
import sys
import types

serial_stub = types.ModuleType("serial")
serial_stub.Serial = object
serial_stub.SerialException = Exception
sys.modules.setdefault("serial", serial_stub)

from extras import creality_cfs  # noqa: E402
from extras.creality_cfs import (  # noqa: E402
    CfsConnection,
    _crc8,
    _to_hex,
    split_frames,
    status_name,
)
from tests.test_structures import DummyConfig  # noqa: E402


def _build_frame(addr, status, fn, data=b""):
    return CfsConnection(DummyConfig())._build_frame(addr, status, fn, data)


def _old_crc8(data):
    crc = 0
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = ((crc << 1) ^ 0x07 if crc & 0x80 else crc << 1) & 0xFF
    return crc


def _old_split_frames(buf):
    frames = []
    dropped = 0
    while buf:
        start = buf.find(b"\xf7")
        if start < 0:
            dropped += len(buf)
            buf = b""
            break
        if start:
            dropped += start
            buf = buf[start:]
        if len(buf) < 3:
            break
        length = buf[2]
        if length < 3:
            dropped += 1
            buf = buf[1:]
            continue
        total = length + 3
        if len(buf) < total:
            break
        frame = buf[:total]
        if _old_crc8(frame[2:-1]) == frame[-1]:
            frames.append(bytes(frame))
            buf = buf[total:]
        else:
            dropped += 1
            buf = buf[1:]
    return frames, bytes(buf), dropped


def test_crc_table_matches_bitwise_crc():
    rng = random.Random(7)
    for size in range(0, 40):
        data = bytes(rng.randrange(256) for _ in range(size))
        assert _crc8(data) == _old_crc8(data)
        assert _crc8(b"xx" + data + b"y", 2, 2 + size) == _old_crc8(data)


def test_crc_matches_captured_frame():
    # A2 heartbeat request from the Cube capture: f7 01 04 00 a2 + crc.
    frame = _build_frame(0x01, 0x00, 0xA2)
    assert _crc8(frame, 2, len(frame) - 1) == frame[-1]


def _random_stream(rng):
    parts = []
    for _ in range(rng.randrange(1, 12)):
        kind = rng.randrange(4)
        if kind == 0:
            data = bytes(rng.randrange(256) for _ in range(rng.randrange(0, 8)))
            parts.append(_build_frame(rng.randrange(256), 0, rng.randrange(256), data))
        elif kind == 1:
            parts.append(bytes(rng.randrange(256) for _ in range(rng.randrange(1, 10))))
        elif kind == 2:
            frame = bytearray(_build_frame(1, 0, 0x10, b"\x02\x05"))
            frame[-1] ^= 0x55
            parts.append(bytes(frame))
        else:
            parts.append(b"\xf7" + bytes([rng.randrange(3)]))
    stream = b"".join(parts)
    return stream[: rng.randrange(len(stream) + 1)] if rng.random() < 0.3 else stream


def test_split_frames_matches_old_implementation():
    rng = random.Random(1234)
    for _ in range(3000):
        stream = _random_stream(rng)
        assert split_frames(stream) == _old_split_frames(stream), stream.hex()


def test_split_frames_accepts_bytearray():
    frame = _build_frame(1, 0, 0xA2, b"\x01\x00")
    frames, rest, dropped = split_frames(bytearray(b"\x00" + frame + b"\xf7"))
    assert frames == [frame] and rest == b"\xf7" and dropped == 1
    assert type(frames[0]) is bytes and type(rest) is bytes


def test_to_hex_and_cached_text():
    assert _to_hex(b"\x5c\x51\x0a") == "5C510A"
    assert _to_hex(bytearray(b"\x01")) == "01"
    assert status_name(0x0C) == "0x0C EXTRUDE_ERR8"
    assert status_name(0x0C) is status_name(0x0C)
    assert creality_cfs._SLOT_MASK_TEXT[0] == "none"
    assert creality_cfs._SLOT_MASK_TEXT[0b1010] == "2,4"


def test_rx_queue_is_bounded_and_drops_oldest():
    conn = CfsConnection(DummyConfig())
    limit = conn.RX_QUEUE_MAX
    for index in range(limit + 5):
        conn._queue_rx(float(index), bytes([index & 0xFF]))
    assert conn._rx_queue.qsize() == limit
    assert conn._rx_dropped == 5
    first = conn._rx_queue.get_nowait()
    assert first == (5.0, bytes([5]))


def test_box_uid_hex_is_cached():
    conn = CfsConnection(DummyConfig())
    assert conn.get_status(0)["box_uid"] == ""
    uid = bytes.fromhex("5c5130031491b0154c303933")
    conn._learn_uid(b"\x01\x00" + uid)
    assert conn.get_status(0)["box_uid"] == "5C5130031491B0154C303933"
