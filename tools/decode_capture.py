#!/usr/bin/env python3
"""Decode a cfs_serial_proxy.py capture or a debug_dump file (.txt or .txt.gz) into frames.

Each direction is a byte stream: chunks are joined and cut into frames with
the same rules as split_frames() in extras/creality_cfs.py (resync on F7,
length byte, CRC8 poly 0x07 over len..data). The code is copied here so the
tool stays stdlib-only and standalone.

Output, one line per frame (same format as dumps/*/frames_decoded.txt):

    HH:MM:SS.mmm <dir> <addr> <status> <fn> <data|-> [float=<v>] ok|bad <raw>

dir '<' = Klipper -> CFS, '>' = CFS -> Klipper. `float=` is added for
4-byte replies to fn 0x10 (feed length counter, unit not validated).
With --marks, MARK lines are kept as `HH:MM:SS.mmm MARK <text>`.
Bytes that are not part of a valid frame are reported as `junk <hex>`.

Several files are read in the given order as one stream, so a span of
debug_dump chunks decodes in one run (the chunk names sort by time).

Usage:
    python3 decode_capture.py capture.txt > frames_decoded.txt
    python3 decode_capture.py --marks capture.txt
    python3 decode_capture.py --marks cfs_dump_2026-12-10_00.txt.gz cfs_dump_2026-12-10_06.txt
"""

import gzip
import struct
import sys


def crc8(data):
    crc = 0
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = ((crc << 1) ^ 0x07 if crc & 0x80 else crc << 1) & 0xFF
    return crc


def split_frames(buf):
    """(frames, rest, junk). Same rules as the driver's split_frames."""
    frames = []
    junk = b""
    while buf:
        start = buf.find(b"\xf7")
        if start < 0:
            junk += buf
            buf = b""
            break
        if start:
            junk += buf[:start]
            buf = buf[start:]
        if len(buf) < 3:
            break
        if buf[2] < 3:
            junk += buf[:1]
            buf = buf[1:]
            continue
        total = buf[2] + 3
        if len(buf) < total:
            break
        frame = buf[:total]
        if crc8(frame[2:-1]) == frame[-1]:
            frames.append(frame)
            buf = buf[total:]
        else:
            junk += buf[:1]
            buf = buf[1:]
    return frames, buf, junk


def short_time(stamp, epoch=None):
    # "2026-12-08 21:25:15,757" -> "21:25:15.757". The proxy truncates the
    # milliseconds in the stamp (float error, e.g. ,928 for epoch .929000);
    # the epoch field is exact, so its first three decimals are used.
    clock = stamp.split(" ", 1)[1]
    hms, _, ms = clock.partition(",")
    if epoch and "." in epoch:
        ms = (epoch.split(".", 1)[1] + "000")[:3]
    return "%s.%s" % (hms, ms)


def format_frame(time_text, direction, frame):
    addr, status, fn = frame[1], frame[3], frame[4]
    data = frame[5:-1]
    parts = [
        time_text,
        direction,
        "%02x" % addr,
        "%02x" % status,
        "%02x" % fn,
        data.hex() or "-",
    ]
    if direction == ">" and fn == 0x10 and len(data) == 4:
        parts.append("float=%.2f" % struct.unpack(">f", data)[0])
    parts.append("ok")
    parts.append(frame.hex())
    return " ".join(parts)


def decode_lines(lines, marks=False):
    """Yield output lines for the lines of a proxy .txt capture."""
    pending = {"<": (None, b""), ">": (None, b"")}
    for line in lines:
        line = line.rstrip("\n")
        if not line or line.startswith("#"):
            continue
        fields = line.split(" ", 4)
        if len(fields) < 5:
            continue
        stamp = fields[0] + " " + fields[1]
        epoch = fields[2]
        kind = fields[3]
        if kind == "MARK":
            if marks:
                yield "%s MARK %s" % (short_time(stamp, epoch), fields[4])
            continue
        if kind not in pending:
            continue
        start_time, buf = pending[kind]
        now = short_time(stamp, epoch)
        if not buf:
            start_time = now
        buf += bytes.fromhex(fields[4].strip())
        frames, rest, junk = split_frames(buf)
        if junk:
            yield "%s %s junk %s" % (start_time, kind, junk.hex())
        for frame in frames:
            yield format_frame(start_time, kind, frame)
            start_time = now
        pending[kind] = (now if rest else None, rest)


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    marks = "--marks" in argv
    if marks:
        argv.remove("--marks")
    if not argv:
        sys.stderr.write(__doc__)
        return 2
    names = ", ".join(p.replace("\\", "/").rsplit("/", 1)[-1] for p in argv)
    print(
        "# Decoded frames from %s. Columns: local-time dir addr status fn "
        "data crc raw" % names
    )
    for out in decode_lines(read_lines(argv), marks):
        print(out)
    return 0


def read_lines(paths):
    """Lines of each file in order; .gz files are read compressed."""
    for path in paths:
        opener = gzip.open if path.endswith(".gz") else open
        with opener(path, "rt") as f:
            yield from f


if __name__ == "__main__":
    sys.exit(main())
