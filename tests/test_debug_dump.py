"""debug_dump: the driver's RS485 log in the cfs_serial_proxy.py format."""

import gzip
import os
import re
import sys
import time
import types

import pytest

serial_stub = types.ModuleType("serial")
serial_stub.Serial = object
serial_stub.SerialException = Exception
sys.modules.setdefault("serial", serial_stub)

from extras.creality_cfs import (  # noqa: E402
    CfsConnection,
    CfsDumpWriter,
    _DumpSerial,
    dump_stamp,
)
from tests.capture_replay import SLOT1_REWIND, CaptureSerial, hexb  # noqa: E402
from tests.test_structures import DummyCmd, DummyConfig  # noqa: E402
from tools import decode_capture  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROXY_CAPTURE = os.path.join(
    ROOT, "dumps", "capture-2026-12-10-feed-spools-2-4", "cap_feed_spools234.txt"
)
# Data and mark lines of tools/cfs_serial_proxy.py.
LINE_RE = re.compile(
    r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d,\d{3} \d+\.\d{6} (?:[<>] [0-9a-f]+|MARK .+)$"
)


def local(y, mo, d, h, mi=0, s=0.0):
    return time.mktime((y, mo, d, h, mi, 0, 0, 0, -1)) + s


class Clock:
    def __init__(self, now):
        self.now = now

    def __call__(self):
        return self.now


def writer(tmp_path, clock, **kw):
    kw.setdefault("threaded", False)
    return CfsDumpWriter(str(tmp_path / "cfs_dump"), clock=clock, **kw)


def lines_of(path):
    opener = gzip.open if path.endswith(".gz") else open
    with opener(path, "rt") as f:
        return f.read().splitlines()


# --- format ------------------------------------------------------------------


def test_lines_use_the_proxy_format(tmp_path):
    clock = Clock(local(2026, 12, 10, 7, 30, 1.2348))
    w = writer(tmp_path, clock)
    w.enable()
    w.log("<", hexb("f70103ff0571"))
    w.mark("feed spool 2")
    w.log(">", hexb("f7010400050019"))
    lines = lines_of(w.file_path)
    assert lines[0].startswith("# ") and "start debug_dump" in lines[0]
    data = [line for line in lines if not line.startswith("#")]
    assert len(data) == 3
    assert all(LINE_RE.match(line) for line in data), data
    assert data[0].endswith(" < f70103ff0571")
    assert data[1].endswith(" MARK feed spool 2")
    assert data[0].startswith(dump_stamp(clock.now) + " %.6f" % clock.now)
    assert dump_stamp(clock.now).endswith(",235")  # rounded, not truncated
    assert os.path.basename(w.file_path) == "cfs_dump_2026-12-10_06.txt"


@pytest.fixture
def printer_tz(monkeypatch):
    """The capture's local time zone (the printer runs EET), so the stamps the
    writer formats from the epochs match the proxy's, also on a UTC runner."""
    monkeypatch.setenv("TZ", "EET-2EEST,M3.5.0/3,M10.5.0/4")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def test_dump_decodes_like_the_proxy_capture(tmp_path, printer_tz):
    # [dump] Replays the proxy capture of 2026-12-10 (feed spools 2-4) through
    # the writer with the captured times: decode_capture gives the same frames.
    with open(PROXY_CAPTURE) as f:
        source = [ln.rstrip("\n") for ln in f if ln[:1].isdigit()][:400]
    source = [ln for ln in source if ln.split(" ", 4)[3] in ("<", ">", "MARK")]
    clock = Clock(0.0)
    w = writer(tmp_path, clock, chunks_per_day=1)
    for line in source:
        _, _, epoch, kind, rest = line.split(" ", 4)
        clock.now = float(epoch)
        w.enable()
        if kind == "MARK":
            w.mark(rest)
        else:
            w.log(kind, bytes.fromhex(rest))
    ours = []
    for name in sorted(os.listdir(str(tmp_path))):
        ours += lines_of(str(tmp_path / name))
    expected = list(decode_capture.decode_lines(source, marks=True))
    assert any(" < 01 ff 10 " in line for line in expected)  # feed frames inside
    assert list(decode_capture.decode_lines(ours, marks=True)) == expected


# --- rotation, gzip, retention --------------------------------------------


def test_rotates_four_times_a_day_and_gzips_the_old_chunk(tmp_path):
    clock = Clock(local(2026, 12, 10, 5, 59, 59.9))
    w = writer(tmp_path, clock)
    w.enable()
    w.log("<", b"\xf7\x01")
    first = w.file_path
    clock.now = local(2026, 12, 10, 6, 0, 0.0)
    w.log(">", b"\xf7\x02")
    assert os.path.basename(w.file_path) == "cfs_dump_2026-12-10_06.txt"
    assert not os.path.exists(first)
    old = lines_of(first + ".gz")
    assert old[-1].endswith(" < f701")
    assert lines_of(w.file_path)[-1].endswith(" > f702")
    for hour, name in ((12, "12"), (18, "18"), (23, "18")):
        clock.now = local(2026, 12, 10, hour, 30)
        w.log("<", b"\x00")
        assert w.file_path.endswith("_2026-12-10_%s.txt" % name)
    assert sorted(os.listdir(str(tmp_path))) == [
        "cfs_dump_2026-12-10_00.txt.gz",
        "cfs_dump_2026-12-10_06.txt.gz",
        "cfs_dump_2026-12-10_12.txt.gz",
        "cfs_dump_2026-12-10_18.txt",
    ]


@pytest.mark.parametrize("chunks, hours", [(1, ["00"]), (24, ["05", "06"])])
def test_other_chunk_sizes(tmp_path, chunks, hours):
    clock = Clock(local(2026, 12, 10, 5, 59, 59.0))
    w = writer(tmp_path, clock, chunks_per_day=chunks)
    w.enable()
    w.log("<", b"\x01")
    clock.now += 2.0
    w.log("<", b"\x02")
    names = sorted(os.listdir(str(tmp_path)))
    assert [n.split("_")[-1][:2] for n in names] == hours


def _gz(path, text, mtime):
    path.write_bytes(gzip.compress(text.encode()))
    os.utime(str(path), (mtime, mtime))


def test_restart_gzips_leftovers_and_keeps_the_newest_chunks(tmp_path):
    now = local(2026, 12, 10, 13, 0)
    stray = tmp_path / "cfs_dump_2026-12-10_06.txt"  # Klipper stopped mid-chunk
    stray.write_text("x 1.0 < f7\n")
    os.utime(str(stray), (now - 3600, now - 3600))
    for day in range(1, 10):  # 9 old chunks, one per day
        name = "cfs_dump_2026-12-%02d_18.txt.gz" % day
        _gz(tmp_path / name, "old\n", now - (10 - day) * 86400)
    half = tmp_path / "cfs_dump_2026-12-09_18.txt.gz.tmp"  # gzip cut short
    half.write_bytes(b"\x1f")
    other = tmp_path / "klippy.log"
    other.write_text("not ours\n")
    os.utime(str(other), (0, 0))
    w = writer(tmp_path, Clock(now), keep_days=2)  # 2 days x 4 = 8 chunks
    assert w.keep_chunks() == 8
    w.enable()
    names = sorted(os.listdir(str(tmp_path)))
    assert "klippy.log" in names and "cfs_dump_2026-12-10_12.txt" in names
    assert not any(n.endswith(".tmp") for n in names)
    kept = [n for n in names if n.endswith(".txt.gz")]
    assert len(kept) == 8
    assert "cfs_dump_2026-12-10_06.txt.gz" in kept  # the stray: newest finished chunk
    assert "cfs_dump_2026-12-01_18.txt.gz" not in kept  # the oldest two are dropped
    assert "cfs_dump_2026-12-02_18.txt.gz" not in kept
    assert lines_of(str(stray) + ".gz") == ["x 1.0 < f7"]
    assert os.path.getmtime(str(stray) + ".gz") == pytest.approx(now - 3600)


def test_wrong_boot_clock_deletes_nothing(tmp_path):
    # [log] 2026-12-10: the K1 has no RTC. After a power cycle it booted at
    # 2020-03-01 14:00 and NTP set 2026-12-10 17:15 about 15 min later. With a
    # date-based retention the boot chunk (the re-address frames) was deleted
    # at once, and the same-window chunk from before the reboot would have
    # been overwritten.
    clock = Clock(local(2026, 12, 10, 16, 44))
    w = writer(tmp_path, clock)
    w.enable()
    w.log("<", b"\x01")  # before the reboot, window 12
    w.disable()
    clock.now = local(2020, 3, 1, 14, 0, 38.0)  # boot, clock not set
    w.enable()
    w.log("<", b"\x02")
    clock.now = local(2026, 12, 10, 17, 15, 58.0)  # NTP sync
    w.log("<", b"\x03")
    clock.now = local(2026, 12, 10, 18, 0, 1.0)  # next window
    w.log("<", b"\x04")
    names = sorted(os.listdir(str(tmp_path)))
    assert names == [
        "cfs_dump_2020-03-01_12.txt.gz",
        "cfs_dump_2026-12-10_12.txt.gz",
        "cfs_dump_2026-12-10_18.txt",
    ]
    boot = lines_of(str(tmp_path / names[0]))
    assert boot[-1].endswith(" < 02")
    data = [ln for ln in lines_of(str(tmp_path / names[1])) if not ln.startswith("#")]
    assert [ln.rsplit(" ", 1)[1] for ln in data] == ["01", "03"]  # both parts, in order


def test_keep_days_zero_keeps_everything(tmp_path):
    for day in range(1, 20):
        _gz(tmp_path / ("cfs_dump_2026-11-%02d_00.txt.gz" % day), "old\n", 0)
    w = writer(tmp_path, Clock(local(2026, 12, 10, 13, 0)), keep_days=0)
    assert w.keep_chunks() is None
    w.enable()
    assert len([n for n in os.listdir(str(tmp_path)) if n.endswith(".gz")]) == 19


def test_chunks_must_divide_the_day(tmp_path):
    with pytest.raises(ValueError):
        writer(tmp_path, Clock(0.0), chunks_per_day=5)


def test_unwritable_path_turns_the_dump_off_without_raising(tmp_path, caplog):
    blocker = tmp_path / "file"
    blocker.write_text("")
    w = CfsDumpWriter(
        str(blocker / "cfs_dump"), clock=Clock(local(2026, 12, 10, 1)), threaded=False
    )
    w.enable()
    w.log("<", b"\x01")
    assert not w.enabled
    assert w.last_error
    assert "debug_dump turned off" in caplog.text


def test_dropped_entries_are_reported(tmp_path):
    w = writer(tmp_path, Clock(local(2026, 12, 10, 1)))
    w.enable()
    w._dropped = 3
    w.log("<", b"\x01")
    assert "# dropped 3 entries (queue full)" in lines_of(w.file_path)


def test_threaded_writer_flushes_on_close(tmp_path):
    w = CfsDumpWriter(str(tmp_path / "cfs_dump"))
    w.enable("(test)")
    for _ in range(50):
        w.log("<", hexb("f70103ff0571"))
    w.mark("end")
    w.close()
    lines = lines_of(w.file_path)
    assert sum(1 for ln in lines if ln.endswith(" < f70103ff0571")) == 50
    assert lines[-2].endswith(" MARK end")
    assert "stop debug_dump" in lines[-1]


# --- driver ------------------------------------------------------------------


class DumpConfig(DummyConfig):
    def __init__(self, values):
        super().__init__()
        self.values = values

    def get(self, key, default=None):
        return self.values.get(key, super().get(key, default))

    def getint(self, key, default=None, minval=None, maxval=None):
        return self.values.get(key, default)

    def getfloat(self, key, default=None, above=None, minval=None):
        return self.values.get(key, default)

    def getboolean(self, key, default=None):
        return self.values.get(key, default)


@pytest.fixture
def dump_conn(tmp_path):
    c = CfsConnection(DumpConfig({"debug_dump_path": str(tmp_path / "cfs_dump")}))
    c.debug_dump = writer(tmp_path, Clock(local(2026, 12, 10, 9)))
    c._connected = True
    return c


def test_driver_defaults_off_and_next_to_klippy_log(tmp_path):
    c = CfsConnection(DummyConfig())
    assert not c.debug_dump.enabled
    assert c.debug_dump.chunks_per_day == 4
    assert c.debug_dump.keep_days == 2.0
    c.printer.get_start_args = lambda: {"log_file": str(tmp_path / "klippy.log")}
    assert c._default_dump_prefix() == str(tmp_path / "cfs_dump")


def test_config_rejects_chunks_that_do_not_divide_24():
    with pytest.raises(RuntimeError, match="divide 24"):
        CfsConnection(DumpConfig({"debug_dump_chunks_per_day": 5}))


def test_config_enables_the_dump(tmp_path):
    c = CfsConnection(
        DumpConfig({"debug_dump": True, "debug_dump_path": str(tmp_path / "d")})
    )
    try:
        assert c.debug_dump.enabled
        assert c.get_status()["debug_dump"] is True
    finally:
        c.debug_dump.close()


def test_rewind_frames_are_dumped_in_order(dump_conn):
    # [dump] spool 1 rewind 2026-12-08 (IDLE, 11 01 00, 11 01 01): every frame the
    # driver writes lands in the dump as a '<' line, in order.
    pytest.importorskip("jinja2")
    from tests.macro_runner import MacroRunner

    dump_conn.debug_dump.enable()
    dump_conn._serial = _DumpSerial(
        CaptureSerial(dump_conn, SLOT1_REWIND), dump_conn.debug_dump
    )
    MacroRunner(dump_conn, status={}).run("_CFS_REWIND_SPOOL SPOOL=1")
    sent = [
        ln.rsplit(" ", 1)[1]
        for ln in lines_of(dump_conn.debug_dump.file_path)
        if " < " in ln
    ]
    assert sent == [req for req, _ in SLOT1_REWIND]


def test_reads_are_dumped_as_from_cfs(dump_conn):
    class Port:
        def __init__(self):
            self.chunks = [hexb("f70103"), b"", hexb("0011ca")]
            self.closed = False

        def read(self, size):
            return self.chunks.pop(0)

        def close(self):
            self.closed = True

    dump_conn.debug_dump.enable()
    port = Port()
    wrapped = _DumpSerial(port, dump_conn.debug_dump)
    assert [wrapped.read(256) for _ in range(3)] == [
        hexb("f70103"),
        b"",
        hexb("0011ca"),
    ]
    wrapped.close()  # delegated
    assert port.closed
    lines = lines_of(dump_conn.debug_dump.file_path)
    assert [ln.split(" ", 3)[3] for ln in lines if not ln.startswith("#")] == [
        "> f70103",
        "> 0011ca",
    ]


def test_nothing_is_written_while_off(dump_conn, tmp_path):
    wrapped = _DumpSerial(
        CaptureSerial(dump_conn, SLOT1_REWIND[:1]), dump_conn.debug_dump
    )
    wrapped.write(hexb(SLOT1_REWIND[0][0]))
    assert os.listdir(str(tmp_path)) == []


def test_debug_dump_command_switches_at_runtime(dump_conn):
    cmd = DummyCmd({"ENABLE": "1"})
    dump_conn.cmd_CFS_DEBUG_DUMP(cmd)
    assert dump_conn.debug_dump.enabled
    assert "cfs debug_dump: on, 4 chunks/day, keep 2 days" in cmd.messages[0]
    assert dump_conn.get_status()["debug_dump_file"].endswith("_2026-12-10_06.txt")
    mark = DummyCmd({"TEXT": "feed  spool 2"})
    dump_conn.cmd_CFS_DUMP_MARK(mark)
    off = DummyCmd({"ENABLE": "0"})
    dump_conn.cmd_CFS_DEBUG_DUMP(off)
    assert not dump_conn.debug_dump.enabled
    assert off.messages[0].startswith("cfs debug_dump: off")
    lines = lines_of(dump_conn.debug_dump.file_path)
    assert lines[1].endswith(" MARK feed spool 2")
    assert "stop debug_dump" in lines[-1]
    with pytest.raises(RuntimeError):
        dump_conn.cmd_CFS_DEBUG_DUMP(DummyCmd({"ENABLE": "2"}))


def test_mark_needs_text_and_an_enabled_dump(dump_conn):
    with pytest.raises(RuntimeError):
        dump_conn.cmd_CFS_DUMP_MARK(DummyCmd({}))
    cmd = DummyCmd({"TEXT": "x"})
    dump_conn.cmd_CFS_DUMP_MARK(cmd)
    assert "off" in cmd.messages[0]


# --- decode_capture ----------------------------------------------------------


def test_decode_capture_reads_gz_and_several_files(tmp_path, capsys):
    clock = Clock(local(2026, 12, 10, 5, 59, 59.5))
    w = writer(tmp_path, clock)
    w.enable()
    w.log("<", hexb(SLOT1_REWIND[0][0]))
    clock.now = local(2026, 12, 10, 6, 0, 0.5)
    w.log(">", hexb(SLOT1_REWIND[0][1]))
    files = [str(tmp_path / n) for n in sorted(os.listdir(str(tmp_path)))]
    assert files[0].endswith(".txt.gz")
    assert decode_capture.main(["--marks"] + files) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[1].startswith("05:59:59.500 < 01 ff 04 0001")
    assert out[2].startswith("06:00:00.500 > 01 00 04 -")
