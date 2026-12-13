#!/usr/bin/env python3
"""Talk to a CFS box on the bench (adapter on this host, no Klipper).

Every chunk written and read is appended to --log in the capture proxy format
("<stamp> <epoch> < hex" / "> hex" / "MARK text"), so tools/decode_capture.py
reads it.

  cfs_bench.py --port /dev/cu.usbserial-210 --log cap.txt mark "step"
  cfs_bench.py ... hello                  A2 to the address, A1 broadcast if no reply
  cfs_bench.py ... address                A1 broadcast, then A0 with the UID
  cfs_bench.py ... query FN [DATA_HEX]    one request, print the reply
  cfs_bench.py ... poll MASK              read the sub 05 feed counter (10 <mask> 05 00)
  cfs_bench.py ... feed MASK --delta N    start, poll until the counter moved N, stop
  cfs_bench.py ... rewind MASK            IDLE 04 00 01, then 11 <mask> 01, wait for the reply

stdlib + pyserial only.
"""

import argparse
import struct
import sys
import time

import serial

BAUD = 230400


def stamp(ts):
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts)) + ",%03d" % int(
        (ts % 1) * 1000
    )


def crc8(data):
    crc = 0
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = ((crc << 1) ^ 0x07 if crc & 0x80 else crc << 1) & 0xFF
    return crc


def build(addr, status, fn, data=b""):
    body = bytes([3 + len(data), status, fn]) + bytes(data)
    return bytes([0xF7, addr]) + body + bytes([crc8(body)])


def split(buf):
    frames = []
    while True:
        start = buf.find(b"\xf7")
        if start < 0:
            return frames, b""
        buf = buf[start:]
        if len(buf) < 3:
            return frames, buf
        total = buf[2] + 3
        if buf[2] < 3:
            buf = buf[1:]
            continue
        if len(buf) < total:
            return frames, buf
        frame = buf[:total]
        if crc8(frame[2:-1]) == frame[-1]:
            frames.append(frame)
            buf = buf[total:]
        else:
            buf = buf[1:]


class Bench:
    def __init__(self, port, log):
        self.ser = serial.Serial(port, BAUD, timeout=0.02)
        self.log = open(log, "a")
        self.pending = b""

    def note(self, line):
        ts = time.time()
        self.log.write("%s %.6f %s\n" % (stamp(ts), ts, line))
        self.log.flush()

    def write(self, frame):
        self.note("< " + frame.hex())
        self.ser.write(frame)
        self.ser.flush()

    def read_frames(self, until):
        out = []
        while time.time() < until:
            data = self.ser.read(256)
            if data:
                self.note("> " + data.hex())
                frames, self.pending = split(self.pending + data)
                out.extend(frames)
                if frames:
                    return out
        return out

    def request(self, addr, status, fn, data=b"", timeout=1.0, src=None):
        self.ser.reset_input_buffer()
        self.pending = b""
        self.write(build(addr, status, fn, data))
        until = time.time() + timeout
        want = addr if src is None else src
        while time.time() < until:
            for frame in self.read_frames(until):
                if frame[1] == want and frame[4] == fn:
                    return frame
        return None

    def close(self):
        self.ser.close()
        self.log.close()


def show(frame):
    if frame is None:
        print("no reply")
        return
    status, fn, data = frame[3], frame[4], frame[5:-1]
    print(
        "addr %02x status %02x fn %02x data %s"
        % (frame[1], status, fn, data.hex() or "-")
    )


def counter(frame):
    if frame is None or frame[3] != 0 or len(frame) < 10:
        return None
    return struct.unpack(">f", bytes(frame[5:9]))[0]


def cmd_hello(b, a):
    reply = b.request(a.addr, 0x00, 0xA2, timeout=1.0)
    show(reply)
    if reply is None:
        print("A2 unanswered; A1 broadcast:")
        show(b.request(0xFE, 0x00, 0xA1, b"\xfe\xfe", timeout=1.5))


def cmd_address(b, a):
    reply = b.request(0xFE, 0x00, 0xA1, b"\xfe\xfe", timeout=1.5)
    show(reply)
    if reply is None or len(reply) < 20:
        print("no unaddressed box answered A1")
        return
    uid = bytes(reply[7:19])
    print("uid", uid.hex())
    show(b.request(0xFE, 0x00, 0xA0, bytes([a.addr]) + uid, timeout=1.5, src=a.addr))


def cmd_query(b, a):
    data = bytes.fromhex(a.data) if a.data else b""
    show(b.request(a.addr, 0xFF, int(a.fn, 16), data, timeout=a.timeout))


def cmd_poll(b, a):
    reply = b.request(a.addr, 0xFF, 0x10, bytes([int(a.mask, 16), 0x05, 0x00]))
    show(reply)
    print("counter", counter(reply))


def cmd_feed(b, a):
    mask = int(a.mask, 16)
    first = counter(b.request(a.addr, 0xFF, 0x10, bytes([mask, 0x05, 0x00])))
    print("counter before", first)
    if first is None:
        print("no counter, not feeding")
        return 1
    show(b.request(a.addr, 0xFF, 0x10, bytes([mask, 0x00, 0x00])))
    start = time.time()
    last = first
    flat = 0
    reason = "timeout"
    try:
        while time.time() - start < a.timeout:
            time.sleep(0.2)
            reply = b.request(a.addr, 0xFF, 0x10, bytes([mask, 0x05, 0x00]))
            if reply is not None and reply[3] != 0:
                reason = "status %02x" % reply[3]
                break
            value = counter(reply)
            if value is None:
                continue
            flat = flat + 1 if value == last else 0
            last = value
            if abs(value - first) >= a.delta:
                reason = "delta"
                break
            if flat >= 10:
                reason = "stall"
                break
    finally:
        b.write(build(a.addr, 0xFF, 0x10, bytes([mask, 0x06, 0x00])))
        b.read_frames(time.time() + 0.3)
    time.sleep(0.5)
    end = counter(b.request(a.addr, 0xFF, 0x10, bytes([mask, 0x05, 0x00])))
    print(
        "stop: %s after %.1f s; counter %s -> %s (delta %s)"
        % (
            reason,
            time.time() - start,
            first,
            end,
            None if end is None else end - first,
        )
    )


def cmd_rewind(b, a):
    mask = int(a.mask, 16)
    show(b.request(a.addr, 0xFF, 0x04, b"\x00\x01"))
    start = time.time()
    show(b.request(a.addr, 0xFF, 0x11, bytes([mask, 0x01]), timeout=a.timeout))
    print("rewind reply after %.1f s" % (time.time() - start))


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--port", required=True)
    p.add_argument("--log", required=True)
    p.add_argument("--addr", type=lambda s: int(s, 16), default=0x01)
    sub = p.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("mark")
    m.add_argument("text")
    sub.add_parser("hello")
    sub.add_parser("address")
    q = sub.add_parser("query")
    q.add_argument("fn")
    q.add_argument("data", nargs="?", default="")
    q.add_argument("--timeout", type=float, default=1.0)
    for name in ("poll", "feed", "rewind"):
        s = sub.add_parser(name)
        s.add_argument("mask")
        if name == "feed":
            s.add_argument("--delta", type=float, required=True)
            s.add_argument("--timeout", type=float, default=30.0)
        if name == "rewind":
            s.add_argument("--timeout", type=float, default=40.0)
    a = p.parse_args(argv)
    if a.cmd == "mark":
        with open(a.log, "a") as f:
            ts = time.time()
            f.write("%s %.6f MARK %s\n" % (stamp(ts), ts, a.text))
        return 0
    b = Bench(a.port, a.log)
    try:
        return globals()["cmd_" + a.cmd](b, a) or 0
    finally:
        b.close()


if __name__ == "__main__":
    sys.exit(main())
