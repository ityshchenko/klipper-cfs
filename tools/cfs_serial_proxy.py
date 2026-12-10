#!/usr/bin/env python3
"""Serial proxy for capturing printer <-> CFS RS485 traffic.

Sits between Klipper and the CFS USB-RS485 adapter. Klipper opens a
virtual pty (--virt) instead of the real device, and the proxy forwards
bytes both ways while logging every chunk with a timestamp.

Stdlib only, so it runs on the printer's Python 3.8 with no extra packages.

Run on the printer (after Klipper's [serial_485] serial: points at --virt):

    python3 cfs_serial_proxy.py run \
        --real /dev/serial/by-id/usb-1a86_USB_Serial-if00-port0 \
        --virt /tmp/cfs_virt --out /root/cfs-capture/<name>

Add a marker from another shell (timestamped the same way as the log):

    python3 cfs_serial_proxy.py mark "extrude spool 1 #1 start" --out /root/cfs-capture/<name>

Output, written next to --out:
    <name>.txt  one line per chunk:  "<local time,ms> <epoch> <dir> <hex>"
                dir '<' = Klipper -> CFS, '>' = CFS -> Klipper
                marker lines:        "<local time,ms> <epoch> MARK <text>"
    <name>.bin  binary records, little endian: double epoch, byte dir, uint16 len, data

The local time uses the same format as klippy.log ("2026-11-03 00:00:03,909"),
so Klipper log lines and dump lines can be matched directly.
"""

import argparse
import os
import select
import signal
import struct
import sys
import termios
import time
import tty

BAUD = termios.B230400
DIR_TO_CFS = b"<"  # Klipper -> CFS
DIR_FROM_CFS = b">"  # CFS -> Klipper


def stamp(ts):
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts)) + ",%03d" % int(
        (ts % 1) * 1000
    )


def set_raw_baud(fd):
    tty.setraw(fd)
    attrs = termios.tcgetattr(fd)
    attrs[4] = BAUD
    attrs[5] = BAUD
    termios.tcsetattr(fd, termios.TCSANOW, attrs)


class Recorder:
    def __init__(self, out):
        self.txt = open(out + ".txt", "a", buffering=1)
        self.bin = open(out + ".bin", "ab", buffering=0)

    def chunk(self, ts, direction, data):
        self.txt.write(
            "%s %.6f %s %s\n" % (stamp(ts), ts, direction.decode(), data.hex())
        )
        self.bin.write(struct.pack("<dBH", ts, direction[0], len(data)) + data)

    def close(self):
        self.txt.close()
        self.bin.close()


def write_all(fd, data):
    view = memoryview(data)
    while view:
        n = os.write(fd, view)
        view = view[n:]


def run(args):
    real = os.open(args.real, os.O_RDWR | os.O_NOCTTY)
    set_raw_baud(real)

    master, slave = os.openpty()
    set_raw_baud(slave)
    slave_name = os.ttyname(slave)
    if os.path.lexists(args.virt):
        os.unlink(args.virt)
    os.symlink(slave_name, args.virt)

    rec = Recorder(args.out)
    rec.txt.write(
        "# start %s %.6f real=%s virt=%s -> %s\n"
        % (stamp(time.time()), time.time(), args.real, args.virt, slave_name)
    )

    stop = [False]

    def on_signal(signum, frame):
        stop[0] = True

    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)

    while not stop[0]:
        try:
            ready, _, _ = select.select([real, master], [], [], 0.5)
        except InterruptedError:
            continue
        if master in ready:
            try:
                data = os.read(master, 4096)
            except OSError:
                # No slave open right now (Klipper closed it). Back off briefly.
                data = b""
                time.sleep(0.05)
            if data:
                ts = time.time()
                rec.chunk(ts, DIR_TO_CFS, data)
                write_all(real, data)
        if real in ready:
            data = os.read(real, 4096)
            if data:
                ts = time.time()
                rec.chunk(ts, DIR_FROM_CFS, data)
                try:
                    write_all(master, data)
                except OSError:
                    rec.txt.write(
                        "%s %.6f DROP no slave open for %d bytes\n"
                        % (stamp(ts), ts, len(data))
                    )

    rec.txt.write("# stop %s %.6f\n" % (stamp(time.time()), time.time()))
    rec.close()
    os.close(real)
    os.close(master)
    os.close(slave)
    if os.path.islink(args.virt):
        os.unlink(args.virt)


def mark(args):
    ts = time.time()
    with open(args.out + ".txt", "a") as f:
        f.write("%s %.6f MARK %s\n" % (stamp(ts), ts, args.text))
    print("%s MARK %s" % (stamp(ts), args.text))


def main(argv=None):
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("run", help="run the proxy")
    r.add_argument(
        "--real",
        required=True,
        help="real CFS serial device (must not be opened by Klipper)",
    )
    r.add_argument("--virt", required=True, help="symlink path Klipper should use")
    r.add_argument(
        "--out", required=True, help="output path prefix, e.g. /root/cfs-capture/run1"
    )
    r.set_defaults(func=run)

    m = sub.add_parser(
        "mark", help="append a timestamped marker line to the running capture"
    )
    m.add_argument("text")
    m.add_argument("--out", required=True, help="same prefix as the run command")
    m.set_defaults(func=mark)

    args = p.parse_args(argv)
    args.func(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
