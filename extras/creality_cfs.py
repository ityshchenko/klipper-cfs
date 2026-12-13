"""Creality CFS RS485 host link.

This module intentionally implements only RS485 protocol operations for CFS.
It does not invoke nozzle-cleaning, movement, or heater actions.
"""

import json
import logging
import math
import os
import re
import struct
import threading
import time

import serial

try:
    from queue import Empty, Full, Queue
except ImportError:
    from Queue import Empty, Full, Queue


def _to_hex(data):
    return bytes(data).hex().upper()


def _crc8_table():
    table = []
    for value in range(256):
        crc = value
        for _ in range(8):
            crc = ((crc << 1) ^ 0x07 if crc & 0x80 else crc << 1) & 0xFF
        table.append(crc)
    return tuple(table)


# CRC-8, poly 0x07, init 0: one table lookup per byte instead of eight shifts.
_CRC8_TABLE = _crc8_table()


def _crc8(data, start=0, end=None):
    """CRC over data[start:end] without copying the slice."""
    table = _CRC8_TABLE
    crc = 0
    for index in range(start, len(data) if end is None else end):
        crc = table[crc ^ data[index]]
    return crc


def _decode_float_be(data):
    if len(data) != 4:
        return None
    return struct.unpack(">f", data)[0]


# Reply status names. Names without '?' are from tomaspakosta/k1c-cfs-klipper
# docs/PROTOCOL.md (codes that project saw live). Names with '?' are inferred
# from the numbering there (EXTRUDE_ERRn = 0x04 + n, RETRUDE_ERRn = 0x11 + n) and
# are not confirmed. See docs/comparison-k1c-cfs-klipper.md.
STATUS_NAMES = {
    0x00: "OK",
    0x01: "PARAMS_ERR",
    0x02: "CRC_ERR",
    0x03: "STATE_ERR",
    0x04: "LENGTH_ERR",
    0x08: "EXTRUDE_ERR4",
    0x09: "EXTRUDE_ERR5?",
    0x0C: "EXTRUDE_ERR8",
    0x0D: "EXTRUDE_ERR10",
    0x12: "RETRUDE_ERR1?",
    0x13: "RETRUDE_ERR2",
    0x19: "RETRUDE_ERR6?",
    0x1A: "RETRUDE_ERR7",
    0x30: "UPDATE_STATE",
}


def _path_spool(mask):
    if mask is None:
        return None
    if mask == 0:
        return 0
    for index in range(4):
        if mask == 1 << index:
            return index + 1
    return -1


# status_name() results, built once per code (at most 256 short strings).
_STATUS_TEXT = {}


def status_name(code):
    """'0x0C EXTRUDE_ERR8' style text for a reply status byte."""
    text = _STATUS_TEXT.get(code)
    if text is None:
        text = _STATUS_TEXT[code] = "0x%02X %s" % (
            code,
            STATUS_NAMES.get(code, "unknown"),
        )
    return text


# "1,2,4" style text for each 4-slot mask, built once.
_SLOT_MASK_TEXT = tuple(
    ",".join(str(i + 1) for i in range(4) if mask & (1 << i)) or "none"
    for mask in range(16)
)
_SPOOL_KEYS = tuple("spool%d_detected" % (i + 1) for i in range(4))


def split_frames(buf):
    """Cut complete CFS frames out of a received byte stream.

    Returns (frames, rest, dropped). `rest` is an incomplete frame to keep for
    the next read. Bytes before an F7 header and frames with a bad CRC are
    dropped (counted in `dropped`) and the search resyncs on the next F7.
    Idea from the stream parser in tomaspakosta/k1c-cfs-klipper PR #1.

    Scans by index: only the frames found and the rest are copied, not the
    buffer once per dropped byte.
    """
    size = len(buf)
    frames = []
    dropped = 0
    pos = 0
    while pos < size:
        start = buf.find(b"\xf7", pos)
        if start < 0:
            dropped += size - pos
            pos = size
            break
        dropped += start - pos
        pos = start
        if size - pos < 3:
            break
        length = buf[pos + 2]
        if length < 3:
            dropped += 1
            pos += 1
            continue
        total = length + 3
        if size - pos < total:
            break
        end = pos + total
        if _crc8(buf, pos + 2, end - 1) == buf[end - 1]:
            frames.append(bytes(buf[pos:end]))
            pos = end
        else:
            dropped += 1
            pos += 1
    return frames, bytes(buf[pos:]), dropped


def parse_box_info(status, data):
    """fn 0x0A reply -> {temperature, humidity, flags, error_flag} or None.

    [log] byte 0 is the box temperature in C and byte 1 the relative humidity in %:
    1a 1c = 26 C / 28 % against the box screen (2026-12-12 22:08); 24-27 C and
    27-30 % in all captures. [log] byte 3 bit 0x04 is set whenever the reply
    status is an error (08, 0b, 0c, 51). [inf] byte 2 is a slot mask (01-10 seen).
    Status 0x30 replies carry 00 01 00 00 / 00 02 00 00, not these fields (Cube
    capture 2026-12-08 21:39:11), so they give None. Unsigned bytes: no reading
    below 0 C has been seen.
    """
    if status == 0x30 or len(data) < 4:
        return None
    return {
        "temperature": data[0],
        "humidity": data[1],
        "flags": data[2],
        "error_flag": bool(data[3] & 0x04),
    }


# --- spool tags (RFID/NFC) -----------------------------------------------
# [log] bench 2026-12-13 (dumps/capture-2026-12-13-bench-rfid/): request
# 02 <slot mask>; the reply is ASCII "<A-D>:<text>;" per slot in the mask.
# <text> is "unknown" before the box has scanned, "none" with no filament,
# "busy" while it reads (during the self-load after insertion), then the tag.
RFID_SLOT_STATES = ("none", "unknown", "busy")


def parse_rfid_reply(data):
    """fn 0x02 reply data -> {slot 1-4: text}."""
    slots = {}
    for part in bytes(data).decode("ascii", "replace").split(";"):
        if len(part) >= 2 and part[1] == ":" and "A" <= part[0] <= "D":
            slots[ord(part[0]) - 64] = part[2:]
    return slots


def parse_tag(text):
    """Creality spool tag text (40 characters, decrypted by the box) -> dict.

    [log] one tag (bench 2026-12-13): AB1240000A21000030FFFF000082874308000000.
    [inf] field widths from the community tag tools: date 5, vendor 4, batch 2,
    "1" + material id 5 (the ids of material_database.json), "0" + RGB 6,
    length in m 4 (0082 = 250 g, 0330 = 1 kg), serial 6, reserve 6. Returns
    None for any other text.
    """
    if len(text) != 40 or not text.isalnum():
        return None
    try:
        length = int(text[24:28], 10)
        int(text[18:24], 16)
    except ValueError:
        return None
    return {
        "date": text[0:5],
        "vendor": text[5:9],
        "batch": text[9:11],
        "material_id": text[12:17],
        "color": "#" + text[18:24].upper(),
        "length_m": length,
        "serial": text[28:34],
    }


def load_material_table(path):
    """material_database.json (Creality, on the printer) -> {id: info}.

    Keeps only the fields the driver uses, so the parsed JSON (about 400 KB of
    text) is freed after loading.
    """
    with open(path) as f:
        data = json.load(f)
    table = {}
    for item in data.get("result", {}).get("list", []):
        base = item.get("base") or {}
        mid = base.get("id")
        if not mid:
            continue
        try:
            density = float(base.get("density") or 0.0)
        except (TypeError, ValueError):
            density = 0.0
        table[str(mid)] = {
            "brand": str(base.get("brand", "")),
            "name": str(base.get("name", "")),
            "type": str(base.get("meterialType", "")),
            "density": density,
            "min_temp": base.get("minTemp"),
            "max_temp": base.get("maxTemp"),
        }
    return table


class CfsBoxTemperature:
    """Klipper temperature sensor (sensor_type: creality_cfs) fed by fn 0x0A.

    [temperature_sensor cfs_box] with sensor_type creality_cfs, after
    [creality_cfs] in the config. The value only changes when the driver reads
    the box (box_info_interval); it is the last reading, held while the link
    is down.
    """

    def __init__(self, conn, config):
        self.conn = conn
        self.callback = None
        self.min_temp = self.max_temp = None
        conn._box_sensors.append(self)
        # Temporary display alias: Mainsail shows humidity under a temperature
        # sensor only when an object "<type> <name>" exists for a type on its
        # fixed list (src/store/variables.ts: aht10, bme280, htu21d, sht3x, ...).
        # "sht3x <name>" carries the box temperature and humidity; it is not a
        # real SHT3x. Empty disables it. Remove once Mainsail looks up the
        # sensor_type (see docs/mainsail-humidity.md).
        alias = config.get("humidity_object", "sht3x").strip()
        if alias:
            name = config.get_name().split()[-1]
            conn.printer.add_object(alias + " " + name, CfsHumidityAlias(conn))

    def setup_minmax(self, min_temp, max_temp):
        self.min_temp, self.max_temp = min_temp, max_temp

    def setup_callback(self, callback):
        self.callback = callback

    def get_report_time_delta(self):
        return self.conn.box_info_interval or 10.0

    def push(self, eventtime, temperature):
        if self.callback is None:
            return
        mcu = self.conn.printer.lookup_object("mcu", None)
        read_time = (
            mcu.estimated_print_time(eventtime) if mcu is not None else eventtime
        )
        self.callback(read_time, float(temperature))


class CfsHumidityAlias:
    """Status-only object with the box temperature and humidity (fn 0x0A), named
    like a Klipper humidity sensor so Mainsail shows the humidity (see
    CfsBoxTemperature). None until the first reading."""

    def __init__(self, conn):
        self.conn = conn

    def get_status(self, eventtime=None):
        info = self.conn._box_info
        if info is None:
            return {"temperature": None, "humidity": None}
        return {
            "temperature": float(info["temperature"]),
            "humidity": float(info["humidity"]),
        }


def run_feed(
    start,
    poll,
    stop,
    pause,
    length,
    interval,
    stall_polls,
    epsilon,
    max_time,
    should_stop=None,
    check_interval=0.05,
):
    """Drive one CFS feed and return (reason, moved, detail).

    start() sends the feed start. poll() returns (status, length) from a
    sub-05 read. stop(reason) sends the feed stop, and is always called once;
    reason is None when an exception ends the feed. pause(seconds) waits.
    Reasons: 'ok', 'sensor', 'status', 'stall', 'timeout'.

    `moved` is the change of the box length counter, in box units (about
    0.96 mm each, one bench point; wheel_mm_per_unit). The counter is read only every `interval`
    seconds, so a LENGTH stop can overshoot by one poll interval of travel.

    should_stop() (optional) is checked every `check_interval` seconds
    between polls. When it returns True the feed ends with 'sensor' at once.
    This is how the stock host ends a load (stop 0.56 s after a poll,
    capture 2026-12-08 21:34:39).

    Stall rule (fixture plan 2.1): after the baseline poll, stop when
    `stall_polls` consecutive polls each move the length by less than
    `epsilon`. Any non-zero reply status stops the feed at once.
    """
    base = None
    prev = None
    flat = 0
    elapsed = 0.0
    reason = None

    def moved_now():
        return abs(prev - base) if base is not None else 0.0

    try:
        start()
        while True:
            status, value = poll()
            if status != 0:
                reason = "status"
                return (reason, moved_now(), "reply status %s" % status_name(status))
            if base is None:
                base = prev = value
            else:
                flat = flat + 1 if abs(value - prev) < epsilon else 0
                prev = value
                moved = abs(value - base)
                if moved >= length:
                    reason = "ok"
                    return (reason, moved, "")
                if flat >= stall_polls:
                    reason = "stall"
                    return (
                        reason,
                        moved,
                        "length flat for %d polls at %.2f" % (flat, moved),
                    )
            elapsed += interval
            if elapsed > max_time:
                reason = "timeout"
                return (reason, moved_now(), "no end after %.0f s" % max_time)
            if should_stop is None:
                pause(interval)
                continue
            waited = 0.0
            while waited < interval:
                if should_stop():
                    reason = "sensor"
                    return (reason, moved_now(), "sensor triggered")
                step = min(check_interval, interval - waited)
                pause(step)
                waited += step
    finally:
        stop(reason)


def dump_stamp(ts):
    """Local time as in klippy.log: "2026-12-10 06:00:03,909"."""
    seconds, ms = divmod(int(round(ts * 1000)), 1000)
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(seconds)) + ",%03d" % ms


DUMP_TO_CFS = "<"  # host -> CFS, as in tools/cfs_serial_proxy.py
DUMP_FROM_CFS = ">"  # CFS -> host


class CfsDumpWriter:
    """RS485 traffic log in the format of tools/cfs_serial_proxy.py (.txt).

    Lines: "<local time,ms> <epoch> <dir> <hex>", "<local time,ms> <epoch> MARK <text>"
    and "# ..." notes, so tools/decode_capture.py reads the files as they are.

    The day is split into chunks_per_day windows aligned to local midnight
    (4: 00, 06, 12, 18). Each window is one file, <prefix>_<YYYY-MM-DD>_<HH>.txt.
    Finished windows are gzipped; only the newest keep_days * chunks_per_day
    of them are kept (0 keeps all), counted rather than dated, so a wrong boot
    clock does not delete anything. Callers only queue entries; a writer thread
    does the file work, so the reactor and the serial reader never wait for the
    disk. An
    OSError turns the dump off with one warning; it never reaches the driver.
    """

    # Entries waiting for the writer thread, about 140 bytes each (tuple, time,
    # frame bytes), so 2000 is under 300 KiB if the disk stalls; beyond that
    # entries are dropped and counted ("# dropped N entries").
    QUEUE_MAX = 2000
    _STOP = object()

    def __init__(
        self, prefix, chunks_per_day=4, keep_days=2.0, clock=time.time, threaded=True
    ):
        if chunks_per_day < 1 or 24 % chunks_per_day:
            raise ValueError("chunks_per_day must divide 24")
        self.prefix = os.path.abspath(os.path.expanduser(prefix))
        self.chunks_per_day = chunks_per_day
        self.window_hours = 24 // chunks_per_day
        self.keep_days = keep_days
        self.clock = clock
        self.threaded = threaded
        self.enabled = False
        self.file_path = None
        self.last_error = None
        self._fh = None
        self._window = None
        self._queue = Queue(maxsize=self.QUEUE_MAX)
        self._dropped = 0
        self._lock = threading.Lock()
        self._thread = None
        base = re.escape(os.path.basename(self.prefix))
        self._name_re = re.compile(
            r"^%s_\d{4}-\d\d-\d\d_\d\d\.txt(\.gz)?(\.tmp)?$" % base
        )

    # -- called from the driver (any thread) --------------------------------

    def enable(self, note=""):
        if self.enabled:
            return
        self.last_error = None
        self.enabled = True
        if self.threaded and (self._thread is None or not self._thread.is_alive()):
            self._thread = threading.Thread(target=self._run, name="cfs-dump")
            self._thread.daemon = True
            self._thread.start()
        self._put((self.clock(), "#", "start debug_dump %s" % note))

    def disable(self, note=""):
        if not self.enabled:
            return
        self._put((self.clock(), "#", "stop debug_dump %s" % note))
        self._put((None, "close", None))
        self.enabled = False

    def log(self, direction, data):
        if self.enabled and data:
            self._put((self.clock(), direction, bytes(data)))

    def mark(self, text):
        if self.enabled:
            self._put((self.clock(), "MARK", text))

    def note(self, text):
        if self.enabled:
            self._put((self.clock(), "#", text))

    def close(self):
        """Flush and stop the writer thread (klippy:disconnect)."""
        self.disable("klippy disconnect")
        if self._thread is not None:
            self._queue.put(self._STOP)
            self._thread.join(timeout=2.0)
            self._thread = None

    def _put(self, entry):
        if not self.threaded:
            self._handle(entry)
            return
        try:
            self._queue.put_nowait(entry)
        except Full:
            with self._lock:
                self._dropped += 1

    # -- writer thread ------------------------------------------------------

    def _run(self):
        while True:
            entry = self._queue.get()
            if entry is self._STOP:
                return
            self._handle(entry)

    def _handle(self, entry):
        ts, kind, payload = entry
        try:
            if kind == "close":
                self._close_file()
                return
            self._open_for(ts)
            with self._lock:
                dropped, self._dropped = self._dropped, 0
            if dropped:
                self._fh.write("# dropped %d entries (queue full)\n" % dropped)
            if kind == "#":
                self._fh.write("# %s %.6f %s\n" % (dump_stamp(ts), ts, payload))
            elif kind == "MARK":
                self._fh.write("%s %.6f MARK %s\n" % (dump_stamp(ts), ts, payload))
            else:
                self._fh.write(
                    "%s %.6f %s %s\n" % (dump_stamp(ts), ts, kind, payload.hex())
                )
        except (OSError, ValueError) as e:
            self._fail(e)

    def _fail(self, error):
        self.last_error = str(error)
        logging.warning("cfs: debug_dump turned off: %s", error)
        self.enabled = False
        try:
            if self._fh is not None:
                self._fh.close()
        except OSError:
            pass
        self._fh = None
        self._window = None

    def window_start(self, ts):
        lt = time.localtime(ts)
        hour = lt.tm_hour - lt.tm_hour % self.window_hours
        return (lt.tm_year, lt.tm_mon, lt.tm_mday, hour)

    def path_for(self, window):
        return "%s_%04d-%02d-%02d_%02d.txt" % ((self.prefix,) + window)

    def _open_for(self, ts):
        window = self.window_start(ts)
        if self._fh is not None and window == self._window:
            return
        self._close_file()
        directory = os.path.dirname(self.prefix)
        if not os.path.isdir(directory):
            os.makedirs(directory)
        path = self.path_for(window)
        self._fh = open(path, "a", buffering=1)
        self._window = window
        self.file_path = path
        self._housekeeping(path)

    def _close_file(self):
        if self._fh is None:
            return
        self._fh.close()
        self._fh = None
        self._window = None

    def keep_chunks(self):
        """Finished chunks kept: keep_days worth of windows (0 = all)."""
        if self.keep_days <= 0:
            return None
        return max(1, int(math.ceil(self.keep_days * self.chunks_per_day)))

    def _housekeeping(self, current):
        """Gzip every finished chunk, then keep only the newest keep_chunks().

        Retention counts chunks instead of comparing dates: the K1 has no RTC
        and boots at 2020-03-01 until NTP syncs (2026-12-10 17:15), and an
        age check then deleted the boot chunk at once.
        """
        directory = os.path.dirname(self.prefix)
        for name in sorted(os.listdir(directory)):
            path = os.path.join(directory, name)
            if not self._name_re.match(name) or path == current:
                continue
            if not os.path.exists(path):
                continue  # renamed by an earlier step of this loop
            if name.endswith(".tmp"):
                os.remove(
                    path
                )  # compression cut short (crash); the .txt is still there
                continue
            if name.endswith(".txt"):
                self._compress(path)
        keep = self.keep_chunks()
        if keep is None:
            return
        chunks = []
        for name in os.listdir(directory):
            if self._name_re.match(name) and name.endswith(".txt.gz"):
                path = os.path.join(directory, name)
                chunks.append((os.path.getmtime(path), name, path))
        chunks.sort()
        for _, _, path in chunks[: max(0, len(chunks) - keep)]:
            os.remove(path)

    @staticmethod
    def _compress(path):
        """<chunk>.txt -> <chunk>.txt.gz. When that .gz exists (the same
        window written again after a clock jump or a restart), the text is
        appended as a second gzip member; gzip and zcat read both."""
        # Imported here: only needed when a chunk is finished (every 6 h by default).
        import gzip

        target = path + ".gz"
        tmp = target + ".tmp"
        with open(path, "rb") as src, gzip.open(tmp, "wb") as dst:
            _copy_file(src, dst)
        mtime = os.stat(path).st_mtime
        if os.path.exists(target):
            mtime = max(mtime, os.stat(target).st_mtime)
            with open(target, "ab") as dst, open(tmp, "rb") as src:
                _copy_file(src, dst)
            os.remove(tmp)
        else:
            os.rename(tmp, target)
        os.utime(target, (mtime, mtime))
        os.remove(path)
        return target


def _copy_file(src, dst, chunk=16384):
    """shutil.copyfileobj without importing shutil (it loads bz2 and lzma)."""
    while True:
        block = src.read(chunk)
        if not block:
            return
        dst.write(block)


class _DumpSerial:
    """Wraps the serial port: every write and read also goes to the dump."""

    def __init__(self, port, dump):
        self._port = port
        self._dump = dump

    def write(self, data):
        result = self._port.write(data)
        self._dump.log(DUMP_TO_CFS, data)
        return result

    def read(self, size=1):
        data = self._port.read(size)
        if data:
            self._dump.log(DUMP_FROM_CFS, data)
        return data

    def __getattr__(self, name):
        return getattr(self._port, name)


class CfsSpoolSensor:
    """Filament-sensor style status for one spool, from the driver's presence cache.

    Registered as the object 'filament_switch_sensor cfs_spoolN' so UIs that list
    filament sensors (Mainsail, Fluidd) can show it, with QUERY_FILAMENT_SENSOR and
    SET_FILAMENT_SENSOR SENSOR=cfs_spoolN like a Klipper sensor, so their toggles work.
    It has no switch pin and triggers no runout action: ENABLE only changes the
    reported 'enabled'. Unknown presence reads as not detected.
    """

    def __init__(self, conn, slot):
        self.conn = conn
        self.slot = slot
        self.name = "cfs_spool%d" % slot
        self.enabled = True

    def get_status(self, eventtime=None):
        mask = self.conn._presence_mask
        detected = bool(mask is not None and mask & (1 << (self.slot - 1)))
        return {"filament_detected": detected, "enabled": self.enabled}

    def cmd_QUERY_FILAMENT_SENSOR(self, gcmd):
        if self.get_status()["filament_detected"]:
            msg = "Filament Sensor %s: filament detected" % (self.name,)
        else:
            msg = "Filament Sensor %s: filament not detected" % (self.name,)
        gcmd.respond_info(msg)

    def cmd_SET_FILAMENT_SENSOR(self, gcmd):
        self.enabled = bool(gcmd.get_int("ENABLE", 1, minval=0, maxval=1))


class CfsConnection:
    RX_QUEUE_MAX = 64

    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.gcode = self.printer.lookup_object("gcode")
        self.name = config.get_name().split()[-1]

        self.serial_port = config.get("serial")
        if not self.serial_port:
            raise config.error("`serial` is required for [cfs]")
        self.baud = config.getint("baud", default=230400, minval=1200)
        self.timeout = config.getfloat("timeout", default=0.25, above=0.0)
        self.connect_timeout = config.getfloat(
            "connect_timeout", default=3.0, above=0.0
        )
        # Factory box answers the feed start after about 4.5 s (capture 2026-12-08).
        self.feed_start_timeout = config.getfloat(
            "feed_start_timeout", default=6.0, above=0.0
        )
        # Factory rewind OP 1 answered after about 22 s (capture 2026-12-09, spool 1).
        self.rewind_timeout = config.getfloat("rewind_timeout", default=30.0, above=0.0)
        self.retry_count = config.getint("retry_count", default=3, minval=1)

        self.handshake_hex = config.get("handshake_hex", default="")
        self.handshake_expect_hex = config.get("handshake_expect_hex", default="")
        self.auto_connect = config.getboolean("auto_connect", default=True)
        # After a power loss the box forgets its address and answers only the A1
        # broadcast (feed capture 2026-12-10 02:19:53). With auto_address the
        # heartbeat then assigns default_addr again with A0, as the stock host does.
        self.auto_address = config.getboolean("auto_address", default=True)
        # A1 was answered 0.2 to 0.97 s after the request (7 power cycles,
        # dumps/capture-2026-12-10-power-loss-readdress/).
        self.address_timeout = config.getfloat(
            "address_timeout", default=2.0, above=0.0
        )
        self._box_uid = None
        self._box_uid_hex = ""
        # Second data byte of A0-A3 replies (01 <state> + UID). 00 in every
        # capture except after a CFS-only power loss with the printer running
        # (2026-12-10 17:36): 01, red LEDs, and no function request answered
        # until a full power cycle. Meaning inferred, not confirmed.
        self._box_state = None
        self._readdress_count = 0
        self._last_readdress = None
        self.default_addr = config.getint(
            "default_addr", default=0x01, minval=0x01, maxval=0xFF
        )
        self.rfid_write_fn = config.getint(
            "rfid_write_fn", default=0x02, minval=0, maxval=0xFF
        )
        self.rfid_write_op = config.getint(
            "rfid_write_op", default=0x01, minval=0, maxval=0xFF
        )
        self.online_check_fn = config.getint(
            "online_check_fn", default=0xA2, minval=0, maxval=0xFF
        )
        # The stock host sends the A0-A3 addressing family with status 00
        # (`f7010300a2da`, capture 2026-12-08). 255 restores the old FF.
        self.online_check_status = config.getint(
            "online_check_status", default=0x00, minval=0, maxval=0xFF
        )
        self.filament_sensor_fn = config.getint(
            "filament_sensor_fn", default=0x08, minval=0, maxval=0xFF
        )
        self.measuring_wheel_fn = config.getint(
            "measuring_wheel_fn", default=0x0E, minval=0, maxval=0xFF
        )
        # 0x05, no data: stock sends `f70103ff0571` after a load (capture
        # 2026-12-08). 0x0F, used here before, is TIGHTEN_UP_ENABLE.
        self.buffer_state_fn = config.getint(
            "buffer_state_fn", default=0x05, minval=0, maxval=0xFF
        )
        # 0x0D [mask, action]: stock sends `0d 0f 01` at startup (capture).
        self.set_pre_loading_fn = config.getint(
            "set_pre_loading_fn", default=0x0D, minval=0, maxval=0xFF
        )
        # 0x04: stock sends [00 01] (idle) before every rewind and [mask 00]
        # (print mode for that slot) after a load (capture 2026-12-08).
        self.set_box_mode_fn = config.getint(
            "set_box_mode_fn", default=0x04, minval=0, maxval=0xFF
        )
        # 0x0F [01|00]: stock sends both (capture). Meaning from k1c-cfs-klipper.
        self.tighten_fn = config.getint(
            "tighten_fn", default=0x0F, minval=0, maxval=0xFF
        )
        # 0x07 [action]: not in our captures; from k1c-cfs-klipper (live there).
        self.conn_motor_fn = config.getint(
            "conn_motor_fn", default=0x07, minval=0, maxval=0xFF
        )
        self.move_distance_fn = config.getint(
            "move_distance_fn", default=0x31, minval=0, maxval=0xFF
        )
        # Feed and rewind, confirmed by the 2026-12-08 captures (see
        # docs/reverse-engineering.md). Slot byte is a bitmask: 01 02 04 08.
        self.feed_fn = config.getint("feed_fn", default=0x10, minval=0, maxval=0xFF)
        self.rewind_fn = config.getint("rewind_fn", default=0x11, minval=0, maxval=0xFF)
        self.feed_poll_interval = config.getfloat(
            "feed_poll_interval", default=2.0, above=0.0
        )
        self.feed_stall_polls = config.getint("feed_stall_polls", default=2, minval=1)
        self.feed_stall_epsilon = config.getfloat(
            "feed_stall_epsilon", default=0.5, minval=0.0
        )
        self.feed_max_time = config.getfloat("feed_max_time", default=120.0, above=0.0)
        # EXTRUDE_ERR8 (0x0C) on a SENSOR feed: the box stopped before the filament
        # reached the toolhead. Wait this long for the sensor (stock waits about
        # 8 s, capture 2026-12-08 20:47:46; at 2026-12-10 03:19 the sensor
        # tripped 2.5 s after the stop). 0 disables the wait.
        self.feed_late_sensor_time = config.getfloat(
            "feed_late_sensor_time", default=8.0, minval=0.0
        )
        # Then feed again this many times: IDLE, rewind op 01, new start (stock
        # Cube slot 2, 21:38:38). 0 disables it.
        self.feed_retries = config.getint("feed_retries", default=1, minval=0, maxval=5)
        # Set by a failed feed or rewind. Cleared by CFS_RESET_ERROR.
        self.error_state = None
        # Heartbeat: the stock host sends an online check about every 4 s
        # (capture 2026-12-08). 0 disables it.
        self.heartbeat_interval = config.getfloat(
            "heartbeat_interval", default=4.0, minval=0.0
        )
        self.heartbeat_timeout = config.getfloat(
            "heartbeat_timeout", default=0.3, above=0.0
        )
        self.heartbeat_misses_max = config.getint(
            "heartbeat_misses", default=3, minval=1
        )
        self._heartbeat_misses = 0
        self._closing = False
        # Spool presence (fn filament_sensor_fn, 0x08), cached for get_status().
        # Read every presence_interval seconds from the heartbeat. 0 disables it.
        self.presence_interval = config.getfloat(
            "presence_interval", default=30.0, minval=0.0
        )
        self._presence_mask = None
        self._presence_time = None
        self._presence_next = 0.0
        # Box temperature and humidity (fn 0x0A, parse_box_info). The stock host
        # reads it about every 4 s. Read every box_info_interval seconds from the
        # heartbeat; 0 disables it.
        self.box_info_fn = config.getint(
            "box_info_fn", default=0x0A, minval=0, maxval=0xFF
        )
        self.box_info_interval = config.getfloat(
            "box_info_interval", default=10.0, minval=0.0
        )
        self._box_info = None
        self._box_info_status = None
        self._box_info_raw = None
        self._box_info_time = None
        self._box_info_next = 0.0
        self._box_sensors = []
        # Measuring wheel (fn 0x0E [01], big-endian float32). It is the same
        # reading as the feed poll (10 <mask> 05 00): stock Cube capture
        # 2026-12-08 21:34:39-51, bench 2026-12-13 02:4x. Forward counts down,
        # rewind counts up, one wheel for all slots, 0 after a box power-on
        # (dumps/capture-2026-12-13-bench-measuring-wheel/). Stock reads it about
        # every 24 s while printing. Read every wheel_interval seconds from the
        # heartbeat; 0 disables the periodic read (feeds still count).
        self.wheel_fn = config.getint("wheel_fn", default=0x0E, minval=0, maxval=0xFF)
        self.wheel_interval = config.getfloat(
            "wheel_interval", default=30.0, minval=0.0
        )
        # mm of filament per counter unit. Bench 2026-12-13: 1057 units moved a
        # little over 101 cm (about 0.96), one point.
        self.wheel_mm_per_unit = config.getfloat(
            "wheel_mm_per_unit", default=1.0, above=0.0
        )
        self.filament_diameter = config.getfloat(
            "filament_diameter", default=1.75, above=0.0
        )
        self.filament_density = self._parse_densities(
            config, config.get("filament_density", "1.24, 1.24, 1.24, 1.24")
        )
        self._wheel_raw = None
        self._wheel_time = None
        self._wheel_next = 0.0
        # Slot whose filament the wheel moves now (1-4, 0 unknown).
        self._wheel_slot = 0
        # Net mm since CFS_USAGE_RESET per slot (forward minus rewound), and
        # what moved while the slot was unknown.
        self._usage_mm = [0.0, 0.0, 0.0, 0.0]
        self._usage_unassigned_mm = 0.0
        self._usage_status = {}
        # Spool tags: read every rfid_interval seconds from the heartbeat (one
        # 02 0f frame); 0 disables it. Names, temperatures and density come from
        # the printer's material database. Remaining length is kept by the host
        # per tag in spool_file (the tags are not written).
        self.rfid_fn = config.getint("rfid_fn", default=0x02, minval=0, maxval=0xFF)
        self.remain_fn = config.getint("remain_fn", default=0x03, minval=0, maxval=0xFF)
        self.rfid_interval = config.getfloat("rfid_interval", default=10.0, minval=0.0)
        self._rfid_next = 0.0
        # CFS_RFID_SCAN: 0D <mask> 02 makes the box turn the spool and read its
        # tag; the reply comes when it is done, 16.4-19.2 s per slot (printer,
        # 2026-12-13 03:57-03:58).
        self.rfid_scan_timeout = config.getfloat(
            "rfid_scan_timeout", default=40.0, above=0.0
        )
        self.material_database = config.get(
            "material_database",
            default="/usr/data/creality/userdata/box/material_database.json",
        )
        self._materials = None
        self.spool_file = config.get("spool_file", default=self._default_spool_file())
        self.spool_save_interval = config.getfloat(
            "spool_save_interval", default=300.0, minval=0.0
        )
        self._spool_save_next = 0.0
        self._spools = self._load_spools()
        self._spools_dirty = False
        self._rfid_text = [""] * 4
        self._tags = [None] * 4
        self._box_remain = [None] * 4
        self._rfid_status = {}
        self._update_rfid_status()
        self._update_usage_status()
        pheaters = self.printer.load_object(config, "heaters")
        pheaters.add_sensor_factory(
            "creality_cfs", lambda cfg: CfsBoxTemperature(self, cfg)
        )
        # Last buffer byte from CFS_BUFFER_STATUS (0 middle, 1 full, 2 empty).
        self._buffer_state = None
        # Connections bank (08 01): mask of the slot whose filament is in the shared
        # path (capture 2026-12-10: slot mask after a load, 00 after a rewind).
        self._path_mask = None
        # Last reply status seen by _query_frame.
        self._last_status = None
        # Result of the last CFS_FEED: spool, reason, length (box counter
        # units, about 0.96 mm each).
        self._last_feed = {"spool": None, "reason": "", "length": None}
        self._feed_active = False
        self._abort_feed = False
        # Waits for a reply yield to the reactor in steps of this size, so a
        # 30 s rewind does not stall Klipper (k1c-cfs-klipper hit a false
        # verify_heater shutdown from a blocking wait).
        self.rx_poll_interval = config.getfloat(
            "rx_poll_interval", default=0.01, above=0.0
        )
        # True while a request waits for its reply. The heartbeat skips a
        # probe then, so it cannot take the reply away from a command.
        self._bus_busy = False
        # cfs_ prefix: a printer's own [filament_switch_sensor spool1] would clash.
        for slot in range(1, 5):
            sensor = CfsSpoolSensor(self, slot)
            self.printer.add_object("filament_switch_sensor " + sensor.name, sensor)
            # Same mux key as Klipper's filament_switch_sensor, so both coexist.
            self.gcode.register_mux_command(
                "QUERY_FILAMENT_SENSOR",
                "SENSOR",
                sensor.name,
                sensor.cmd_QUERY_FILAMENT_SENSOR,
                desc="Query the CFS slot presence (box presence cache)",
            )
            self.gcode.register_mux_command(
                "SET_FILAMENT_SENSOR",
                "SENSOR",
                sensor.name,
                sensor.cmd_SET_FILAMENT_SENSOR,
                desc="Set the reported 'enabled' of a CFS slot sensor (no runout action)",
            )

        # RS485 traffic log (CfsDumpWriter). The port is always wrapped, so
        # CFS_DEBUG_DUMP ENABLE=1 works on an open link without a restart.
        chunks = config.getint(
            "debug_dump_chunks_per_day", default=4, minval=1, maxval=24
        )
        if 24 % chunks:
            raise config.error(
                "debug_dump_chunks_per_day must divide 24 (1, 2, 3, 4, 6, 8, 12, 24)"
            )
        self.debug_dump = CfsDumpWriter(
            config.get("debug_dump_path", default=self._default_dump_prefix()),
            chunks_per_day=chunks,
            keep_days=config.getfloat("debug_dump_keep_days", default=2.0, minval=0.0),
        )
        if config.getboolean("debug_dump", default=False):
            self.debug_dump.enable("(config)")

        self._serial = None
        # Frames from the reader thread. Every request clears it first, so only
        # unsolicited frames (late or repeated replies) can pile up: bounded, the
        # oldest is dropped.
        self._rx_queue = Queue(maxsize=self.RX_QUEUE_MAX)
        self._rx_dropped = 0
        self._rx_stop = threading.Event()
        self._rx_thread = None
        self._connected = False
        self._last_rx = None
        self._last_error = None

        self.printer.register_event_handler("klippy:connect", self._on_connect)
        self.printer.register_event_handler("klippy:disconnect", self._on_disconnect)
        self.printer.register_event_handler("klippy:shutdown", self._on_shutdown)

        self.gcode.register_command(
            "CFS_CONNECT", self.cmd_CFS_CONNECT, desc=self.cmd_CFS_CONNECT_help
        )
        self.gcode.register_command(
            "CFS_CHANGE_SPOOL",
            self.cmd_CFS_CHANGE_SPOOL,
            desc=self.cmd_CFS_CHANGE_SPOOL_help,
        )
        self.gcode.register_command(
            "CFS_DISCONNECT", self.cmd_CFS_DISCONNECT, desc=self.cmd_CFS_DISCONNECT_help
        )
        self.gcode.register_command(
            "CFS_STATUS", self.cmd_CFS_STATUS, desc=self.cmd_CFS_STATUS_help
        )
        self.gcode.register_command(
            "CFS_PRESENCE",
            self.cmd_CFS_PRESENCE,
            desc="Read spool presence now and show detected state per spool",
        )
        self.gcode.register_command(
            "CFS_SEND_HEX", self.cmd_CFS_SEND_HEX, desc=self.cmd_CFS_SEND_HEX_help
        )
        self.gcode.register_command(
            "CFS_QUERY", self.cmd_CFS_QUERY, desc=self.cmd_CFS_QUERY_help
        )
        self.gcode.register_command(
            "CFS_FEED", self.cmd_CFS_FEED, desc=self.cmd_CFS_FEED_help
        )
        self.gcode.register_command(
            "CFS_REWIND", self.cmd_CFS_REWIND, desc=self.cmd_CFS_REWIND_help
        )
        self.gcode.register_command(
            "CFS_RESET_ERROR",
            self.cmd_CFS_RESET_ERROR,
            desc=self.cmd_CFS_RESET_ERROR_help,
        )
        self.gcode.register_command(
            "CFS_RUNOUT_STATUS",
            self.cmd_CFS_RUNOUT_STATUS,
            desc=self.cmd_CFS_RUNOUT_STATUS_help,
        )
        self.gcode.register_command(
            "CFS_RFID_READ", self.cmd_CFS_RFID_READ, desc=self.cmd_CFS_RFID_READ_help
        )
        self.gcode.register_command(
            "CFS_RFID_WRITE", self.cmd_CFS_RFID_WRITE, desc=self.cmd_CFS_RFID_WRITE_help
        )
        self.gcode.register_command(
            "CFS_ONLINE_CHECK",
            self.cmd_CFS_ONLINE_CHECK,
            desc=self.cmd_CFS_ONLINE_CHECK_help,
        )
        self.gcode.register_command(
            "CFS_FILAMENT_STATUS",
            self.cmd_CFS_FILAMENT_STATUS,
            desc=self.cmd_CFS_FILAMENT_STATUS_help,
        )
        self.gcode.register_command(
            "CFS_MEASURING_WHEEL",
            self.cmd_CFS_MEASURING_WHEEL,
            desc=self.cmd_CFS_MEASURING_WHEEL_help,
        )
        self.gcode.register_command(
            "CFS_BOX_INFO", self.cmd_CFS_BOX_INFO, desc=self.cmd_CFS_BOX_INFO_help
        )
        self.gcode.register_command(
            "CFS_USAGE", self.cmd_CFS_USAGE, desc=self.cmd_CFS_USAGE_help
        )
        self.gcode.register_command(
            "CFS_SPOOL_SET", self.cmd_CFS_SPOOL_SET, desc=self.cmd_CFS_SPOOL_SET_help
        )
        self.gcode.register_command(
            "CFS_RFID_SCAN", self.cmd_CFS_RFID_SCAN, desc=self.cmd_CFS_RFID_SCAN_help
        )
        self.gcode.register_command(
            "CFS_USAGE_RESET",
            self.cmd_CFS_USAGE_RESET,
            desc=self.cmd_CFS_USAGE_RESET_help,
        )
        self.gcode.register_command(
            "CFS_SET_DENSITY",
            self.cmd_CFS_SET_DENSITY,
            desc=self.cmd_CFS_SET_DENSITY_help,
        )
        self.gcode.register_command(
            "CFS_BUFFER_STATUS",
            self.cmd_CFS_BUFFER_STATUS,
            desc=self.cmd_CFS_BUFFER_STATUS_help,
        )
        self.gcode.register_command(
            "CFS_SET_PRE_LOADING",
            self.cmd_CFS_SET_PRE_LOADING,
            desc=self.cmd_CFS_SET_PRE_LOADING_help,
        )
        self.gcode.register_command(
            "CFS_SET_PRINT_MODE",
            self.cmd_CFS_SET_PRINT_MODE,
            desc=self.cmd_CFS_SET_PRINT_MODE_help,
        )
        self.gcode.register_command(
            "CFS_MOVE_DISTANCE",
            self.cmd_CFS_MOVE_DISTANCE,
            desc=self.cmd_CFS_MOVE_DISTANCE_help,
        )
        self.gcode.register_command(
            "CFS_CLEAR_BOX_ERROR",
            self.cmd_CFS_CLEAR_BOX_ERROR,
            desc=self.cmd_CFS_CLEAR_BOX_ERROR_help,
        )
        self.gcode.register_command(
            "CFS_TIGHTEN", self.cmd_CFS_TIGHTEN, desc=self.cmd_CFS_TIGHTEN_help
        )
        self.gcode.register_command(
            "CFS_CONN_MOTOR", self.cmd_CFS_CONN_MOTOR, desc=self.cmd_CFS_CONN_MOTOR_help
        )
        self.gcode.register_command(
            "CFS_REWIND_CHECK",
            self.cmd_CFS_REWIND_CHECK,
            desc=self.cmd_CFS_REWIND_CHECK_help,
        )
        self.gcode.register_command(
            "CFS_DEBUG_DUMP", self.cmd_CFS_DEBUG_DUMP, desc=self.cmd_CFS_DEBUG_DUMP_help
        )
        self.gcode.register_command(
            "CFS_ADDRESS", self.cmd_CFS_ADDRESS, desc=self.cmd_CFS_ADDRESS_help
        )
        self.gcode.register_command(
            "CFS_DUMP_MARK", self.cmd_CFS_DUMP_MARK, desc=self.cmd_CFS_DUMP_MARK_help
        )

    def _default_dump_prefix(self):
        # Next to klippy.log, so Fluidd/Mainsail list the files for download.
        log_file = None
        get_args = getattr(self.printer, "get_start_args", None)
        if get_args is not None:
            log_file = get_args().get("log_file")
        directory = os.path.dirname(log_file) if log_file else "/tmp"
        return os.path.join(directory, "cfs_dump")

    def _parse_hex(self, hex_str, field_name):
        if not hex_str:
            return b""
        try:
            clean_hex = "".join(hex_str.split())
            return bytes.fromhex(clean_hex)
        except ValueError:
            raise self.printer.command_error(
                "invalid %s value '%s' (must be hex bytes)" % (field_name, hex_str)
            ) from None

    def _rx_loop(self):
        # One queue entry per complete frame. A frame split across reads is
        # joined; several frames in one read are split (split_frames).
        pending = b""
        while not self._rx_stop.is_set():
            try:
                if self._serial is None:
                    break
                data = self._serial.read(256)
            except Exception as e:
                self._last_error = str(e)
                logging.exception("cfs: serial read failure")
                break
            if data:
                self._last_rx = data
                frames, pending, dropped = split_frames(
                    pending + data if pending else data
                )
                if dropped:
                    logging.warning(
                        "cfs: dropped %d bytes that were not a valid frame", dropped
                    )
                now = self.reactor.monotonic()
                for frame in frames:
                    self._queue_rx(now, frame)
            elif pending:
                # A read timed out with half a frame: the rest is not coming.
                # Dropping it here stops it from swallowing the next reply.
                logging.warning("cfs: dropped partial frame %s", _to_hex(pending))
                pending = b""
        # Reader exited while the port was still in use: the link is dead.
        if not self._rx_stop.is_set():
            self._connected = False
            self._last_error = self._last_error or "serial reader stopped"
            logging.error("cfs: serial reader stopped, link marked down")

    def _queue_rx(self, now, frame):
        try:
            self._rx_queue.put_nowait((now, frame))
        except Full:
            try:
                self._rx_queue.get_nowait()
            except Empty:
                pass
            self._rx_dropped += 1
            if self._rx_dropped == 1 or self._rx_dropped % 1000 == 0:
                logging.warning(
                    "cfs: rx queue full, dropped %d old frame(s)", self._rx_dropped
                )
            try:
                self._rx_queue.put_nowait((now, frame))
            except Full:
                pass

    def _clear_rx_queue(self):
        while True:
            try:
                self._rx_queue.get_nowait()
            except Empty:
                return

    def _wait_for_rx(self, deadline):
        """Return the next received frame, or None at the deadline.

        Polls the queue and yields to the reactor between polls, so timers
        (heaters, the MCU link) keep running during a long reply wait.
        """
        while True:
            try:
                _, data = self._rx_queue.get_nowait()
                return data
            except Empty:
                pass
            now = self.reactor.monotonic()
            if now >= deadline:
                return None
            self.reactor.pause(min(deadline, now + self.rx_poll_interval))

    def _wait_for_reply(self, deadline, addr, fn):
        """Next valid frame from `addr` for `fn`. Late replies to an earlier
        request are logged and skipped."""
        while True:
            rx = self._wait_for_rx(deadline)
            if rx is None:
                return None, None
            try:
                parsed = self._parse_frame(rx)
            except Exception as e:
                logging.warning("cfs: bad frame %s: %s", _to_hex(rx), e)
                continue
            if parsed["addr"] == addr and parsed["fn"] == fn:
                return rx, parsed
            logging.info(
                "cfs: skipped frame %s while waiting for fn 0x%02X", _to_hex(rx), fn
            )

    def _acquire_bus(self):
        self._wait_bus_free()
        # The wait yields to the reactor, so the heartbeat may have closed the
        # port meanwhile (seen live 2026-12-10 02:18:31 with a silent box).
        if self._serial is None or not self._connected:
            raise self.printer.command_error("cfs is not connected")
        self._bus_busy = True

    def _wait_bus_free(self):
        # Gcode commands are serialised by Klipper; only the heartbeat can
        # overlap a command. Its longest hold is a missed probe followed by a
        # re-address (A1 and A0 waits).
        deadline = (
            self.reactor.monotonic()
            + self.heartbeat_timeout
            + 2 * self.address_timeout
            + 1.0
        )
        while self._bus_busy and self.reactor.monotonic() < deadline:
            self.reactor.pause(self.reactor.monotonic() + self.rx_poll_interval)

    def _require_connected(self, gcmd):
        if not self._connected or self._serial is None:
            raise gcmd.error("cfs is not connected")

    def _build_frame(self, addr, status, fn, data=b""):
        payload = bytes(data)
        length = 3 + len(payload)
        body = bytes([length & 0xFF, status & 0xFF, fn & 0xFF]) + payload
        crc = _crc8(body)
        return bytes([0xF7, addr & 0xFF]) + body + bytes([crc])

    def _parse_frame(self, data):
        if not data or len(data) < 6 or data[0] != 0xF7:
            raise self.printer.command_error("invalid cfs frame")
        length = data[2]
        total = length + 3
        if len(data) < total:
            raise self.printer.command_error("short cfs frame")
        frame = data[:total]
        check = _crc8(frame, 2, total - 1)
        if check != frame[-1]:
            raise self.printer.command_error(
                "crc mismatch: %02X != %02X" % (check, frame[-1])
            )
        return {
            "raw": frame,
            "addr": frame[1],
            "length": frame[2],
            "status": frame[3],
            "fn": frame[4],
            "data": frame[5:-1],
            "crc": frame[-1],
        }

    def _query_frame(self, addr, fn, data=b"", wait=True, timeout=None, status=0xFF):
        if self._box_state and not 0xA0 <= fn <= 0xA3:
            # [log] 2026-12-10 17:36-23:27: 0 of 335 function requests answered
            # in state 01. Fail at once with the reason, not after a timeout.
            raise self.printer.command_error(self._box_state_msg())
        self._acquire_bus()
        try:
            self._clear_rx_queue()
            tx = self._build_frame(addr, status, fn, data)
            self._serial.write(tx)
            self._serial.flush()
            if not wait:
                return {"tx": tx, "rx": None, "parsed": None}
            if timeout is None:
                timeout = self.connect_timeout
            deadline = self.reactor.monotonic() + timeout
            rx, parsed = self._wait_for_reply(deadline, addr, fn)
            if rx is None:
                raise self.printer.command_error(
                    "cfs response timeout (fn 0x%02X)" % fn
                )
            self._last_status = parsed["status"]
            return {"tx": tx, "rx": rx, "parsed": parsed}
        finally:
            self._bus_busy = False

    def _gcmd_addr(self, gcmd):
        return gcmd.get_int("ADDR", self.default_addr, minval=0x01, maxval=0xFF)

    def _gcmd_slot_mask(self, gcmd):
        if gcmd.get("MASK", None) is not None:
            return gcmd.get_int("MASK", minval=0, maxval=0x0F)
        spool = gcmd.get_int("SPOOL", minval=1, maxval=4)
        return 1 << (spool - 1)

    def _format_slot_mask(self, mask):
        return _SLOT_MASK_TEXT[mask & 0x0F]

    def _connect(self):
        if not self.auto_connect or self._connected:
            return
        self._do_connect()

    def _on_connect(self):
        self._closing = False
        self._connect()
        if self.heartbeat_interval > 0.0:
            self.reactor.register_timer(
                self._heartbeat, self.reactor.monotonic() + self.heartbeat_interval
            )

    def _on_disconnect(self):
        self._save_spools()
        self._closing = True
        self._disconnect()
        self.debug_dump.close()

    def _on_shutdown(self):
        # A running CFS_FEED sees this within check_interval and sends stop.
        self._abort_feed = True

    def _probe(self):
        """Send one online check and wait briefly. True if the box answered.

        Returns None (no verdict) when a command is using the bus: that
        command's reply already shows whether the box is alive.
        """
        if self._bus_busy:
            return None
        self._bus_busy = True
        try:
            self._clear_rx_queue()
            self._serial.write(
                self._build_frame(
                    self.default_addr, self.online_check_status, self.online_check_fn
                )
            )
            self._serial.flush()
            deadline = self.reactor.monotonic() + self.heartbeat_timeout
            rx, parsed = self._wait_for_reply(
                deadline, self.default_addr, self.online_check_fn
            )
            if parsed is not None:
                self._learn_uid(parsed["data"])
            return rx is not None
        finally:
            self._bus_busy = False

    def _learn_uid(self, data):
        # A1, A0, A2 and A3 replies carry 01 <state> + the 12-byte box UID
        # (captures 2026-12-08/10). The first byte is always 01, meaning unknown.
        if len(data) != 14:
            return None
        uid = bytes(data[2:14])
        if uid != self._box_uid:
            self._box_uid = uid
            self._box_uid_hex = _to_hex(uid)
        self._note_box_state(data[1])
        return self._box_uid

    def _box_state_msg(self):
        return (
            "cfs: box reports state %02X: it answers only addressing, no other "
            "request (seen when the CFS gets power while the printer is already "
            "running; red LEDs). Power off the printer and the CFS together to "
            "clear it." % (self._box_state or 0)
        )

    def _respond(self, msg):
        try:
            self.gcode.respond_info(msg)
        except Exception:
            pass

    def _note_box_state(self, state):
        if state == self._box_state:
            return
        previous, self._box_state = self._box_state, state
        if state:
            msg = self._box_state_msg()
            logging.warning(msg)
            self.debug_dump.note(msg)
            self._respond(msg)
        elif previous:
            logging.info("cfs: box state back to 00")
            self._respond("cfs: box state back to 00, the box answers requests again")
            # Read everything on the next heartbeat.
            self._presence_next = self._box_info_next = 0.0
            self._wheel_next = self._rfid_next = 0.0

    def _try_readdress(self):
        # A failure here must still count as a heartbeat miss, so a broken
        # port is reopened as before.
        try:
            return self._readdress() is not None
        except Exception as e:
            logging.warning("cfs: re-address failed: %s", e)
            return False

    def _readdress(self, addr=None):
        """Give an unaddressed box its address back. Returns the UID or None.

        A1 broadcast to FE (data FE FE). An addressed box does not answer it
        (Cube capture 2026-12-08: 2388 broadcasts, no reply); a box that lost
        its address after a power loss answers from FE with its UID. Then A0 to
        FE with <addr> + UID, answered from <addr> (feed capture 2026-12-10
        02:19:53-02:20:19). Returns None when no box answers (None as well when
        a command holds the bus).
        """
        if addr is None:
            addr = self.default_addr
        if self._bus_busy:
            return None
        self._bus_busy = True
        try:
            self._clear_rx_queue()
            self._serial.write(self._build_frame(0xFE, 0x00, 0xA1, b"\xfe\xfe"))
            self._serial.flush()
            deadline = self.reactor.monotonic() + self.address_timeout
            rx, parsed = self._wait_for_reply(deadline, 0xFE, 0xA1)
            if parsed is None:
                return None
            data = parsed["data"]
            if len(data) != 14:
                logging.warning(
                    "cfs: A1 reply with %d data bytes, expected 14: %s",
                    len(data),
                    _to_hex(rx),
                )
                return None
            uid = bytes(data[2:14])
            self._clear_rx_queue()
            self._serial.write(self._build_frame(0xFE, 0x00, 0xA0, bytes([addr]) + uid))
            self._serial.flush()
            deadline = self.reactor.monotonic() + self.address_timeout
            rx, parsed = self._wait_for_reply(deadline, addr, 0xA0)
            if parsed is None:
                logging.warning(
                    "cfs: box %s answered A1 but not A0 for address %02X",
                    _to_hex(uid),
                    addr,
                )
                return None
            # UID and state from the A0 reply, or from the A1 reply if A0's is short.
            if self._learn_uid(parsed["data"]) is None:
                self._learn_uid(data)
            self._readdress_count += 1
            self._reset_wheel_baseline()
            self._last_readdress = self.reactor.monotonic()
            msg = (
                "box was unaddressed (power loss?), assigned address %02X to UID %s"
                % (
                    addr,
                    _to_hex(uid),
                )
            )
            logging.info("cfs: %s", msg)
            self.debug_dump.note(msg)
            return uid
        finally:
            self._bus_busy = False

    def _heartbeat(self, eventtime):
        """Reactor timer: keep the box awake and detect a dead link."""
        if self._closing:
            return self.reactor.NEVER
        try:
            if not self._connected:
                if self.auto_connect:
                    self._do_connect()
                    self._heartbeat_misses = 0
                    logging.info("cfs: reconnected")
                return eventtime + self.heartbeat_interval
            if self._feed_active:
                # The box does not answer A2 while it feeds (live 2026-12-10
                # 02:28:11-19), and the stock host sends no A2 during a feed
                # (Cube capture 21:34:24-39). Probing here closed the port
                # mid-feed, so the feed stop was never sent.
                self._heartbeat_misses = 0
                return eventtime + self.heartbeat_interval
            alive = self._probe()
            if alive is False and self.auto_address and self._try_readdress():
                # The box had lost its address; it answers at default_addr now.
                self._heartbeat_misses = 0
                return eventtime + self.heartbeat_interval
            if alive is None:
                pass  # a command holds the bus; check again next tick
            elif alive and self._box_state:
                # Only A2 until the state clears (it comes in every A2 reply).
                self._heartbeat_misses = 0
            elif alive:
                self._heartbeat_misses = 0
                self._maybe_refresh_presence()
                self._maybe_refresh_box_info()
                self._maybe_refresh_wheel()
                self._maybe_refresh_rfid()
                self._maybe_save_spools()
            else:
                self._heartbeat_misses += 1
                logging.warning(
                    "cfs: heartbeat miss %d of %d",
                    self._heartbeat_misses,
                    self.heartbeat_misses_max,
                )
                if self._heartbeat_misses >= self.heartbeat_misses_max:
                    self._last_error = "heartbeat lost"
                    logging.error("cfs: box stopped answering, reopening port")
                    self._disconnect()
        except Exception as e:
            self._last_error = str(e)
            logging.warning("cfs: heartbeat error: %s", e)
        return eventtime + self.heartbeat_interval

    def _do_connect(self):
        last_exception = None
        for _ in range(self.retry_count):
            try:
                self._clear_rx_queue()
                self._last_error = None
                self._serial = _DumpSerial(
                    serial.Serial(
                        self.serial_port,
                        self.baud,
                        timeout=self.timeout,
                        write_timeout=self.timeout,
                    ),
                    self.debug_dump,
                )
                self.debug_dump.note("open %s @ %d" % (self.serial_port, self.baud))
                self._rx_stop.clear()
                self._rx_thread = threading.Thread(target=self._rx_loop)
                self._rx_thread.daemon = True
                self._rx_thread.start()
                self._perform_handshake()
                self._reset_wheel_baseline()
                self._connected = True
                logging.info("cfs: connected to %s @ %d", self.serial_port, self.baud)
                return
            except Exception as e:
                last_exception = e
                self._disconnect()
        raise self.printer.command_error(
            "Unable to connect CFS on %s: %s" % (self.serial_port, last_exception)
        )

    def _perform_handshake(self):
        tx = self._parse_hex(self.handshake_hex, "handshake_hex")
        expect = self._parse_hex(self.handshake_expect_hex, "handshake_expect_hex")
        if not tx:
            return
        self._serial.write(tx)
        self._serial.flush()
        deadline = self.reactor.monotonic() + self.connect_timeout
        rx = self._wait_for_rx(deadline)
        if rx is None:
            raise self.printer.command_error("cfs: handshake timeout (no response)")
        if expect and expect not in rx:
            raise self.printer.command_error(
                "cfs: unexpected handshake response: %s" % (_to_hex(rx),)
            )

    def _disconnect(self):
        self._connected = False
        self._rx_stop.set()
        if self._rx_thread is not None:
            self._rx_thread.join(timeout=0.5)
            self._rx_thread = None
        if self._serial is not None:
            try:
                self._serial.close()
            except Exception:
                pass
            self._serial = None

    cmd_CFS_CONNECT_help = "Open CFS RS485 link and run optional handshake."

    def cmd_CFS_CONNECT(self, gcmd):
        del gcmd
        if self._connected:
            return
        self._do_connect()

    cmd_CFS_DISCONNECT_help = "Close CFS RS485 link."

    def cmd_CFS_DISCONNECT(self, gcmd):
        del gcmd
        self._disconnect()

    cmd_CFS_STATUS_help = "Report CFS link state."

    def _cache_presence(self, mask):
        self._presence_mask = mask
        self._presence_time = self.reactor.monotonic()

    def _read_presence(self, addr=None):
        """Query fn filament_sensor_fn and cache the slot bitmask. Raises on a bad reply."""
        result = self._query_frame(
            addr or self.default_addr, self.filament_sensor_fn, b"\x00", wait=True
        )
        parsed = result["parsed"]
        if parsed["status"] != 0 or not parsed["data"]:
            raise ValueError(
                "presence reply status 0x%02X data %s"
                % (parsed["status"], _to_hex(parsed["data"]))
            )
        self._cache_presence(parsed["data"][0])
        return parsed["data"][0]

    def _read_box_info(self, addr=None):
        """Query fn box_info_fn, cache temperature and humidity. Raises on no reply."""
        result = self._query_frame(
            addr or self.default_addr, self.box_info_fn, b"", wait=True
        )
        parsed = result["parsed"]
        now = self.reactor.monotonic()
        self._box_info_status = parsed["status"]
        self._box_info_raw = _to_hex(parsed["data"])
        info = parse_box_info(parsed["status"], parsed["data"])
        if info is not None:
            self._box_info = info
            self._box_info_time = now
            for sensor in self._box_sensors:
                sensor.push(now, info["temperature"])
        return parsed["status"], info

    def _maybe_refresh_box_info(self):
        if (
            self.box_info_interval <= 0.0
            or self.reactor.monotonic() < self._box_info_next
        ):
            return
        self._box_info_next = self.reactor.monotonic() + self.box_info_interval
        try:
            self._read_box_info()
        except Exception as e:
            logging.warning("cfs: box info read failed: %s", e)

    cmd_CFS_BOX_INFO_help = (
        "Read box temperature and humidity (fn 0x0A) and the box status. "
        "Params: [ADDR=<1-255>]"
    )

    def cmd_CFS_BOX_INFO(self, gcmd):
        self._require_connected(gcmd)
        status, info = self._read_box_info(self._gcmd_addr(gcmd))
        if info is None:
            gcmd.respond_info(
                "cfs: box info status %s, data %s (no temperature/humidity in it)"
                % (status_name(status), self._box_info_raw)
            )
            return
        gcmd.respond_info(
            "cfs: box %d C, %d %%RH, status %s, flags %02X, raw %s"
            % (
                info["temperature"],
                info["humidity"],
                status_name(status),
                info["flags"],
                self._box_info_raw,
            )
        )

    def _maybe_refresh_presence(self):
        if (
            self.presence_interval <= 0.0
            or self.reactor.monotonic() < self._presence_next
        ):
            return
        self._presence_next = self.reactor.monotonic() + self.presence_interval
        try:
            self._read_presence()
        except Exception as e:
            logging.warning("cfs: presence read failed: %s", e)

    # --- measuring wheel and filament usage --------------------------------

    @staticmethod
    def _parse_densities(config, text):
        try:
            values = [float(v) for v in text.replace(",", " ").split()]
        except ValueError:
            values = []
        if len(values) == 1:
            values = values * 4
        if len(values) != 4 or min(values) <= 0.0:
            raise config.error(
                "filament_density: give 1 or 4 positive values in g/cm3, not %r"
                % (text,)
            )
        return values

    def _slot_density(self, slot):
        info = self._slot_material(slot)
        if info and info["density"] > 0.0:
            return info["density"]
        return self.filament_density[slot - 1]

    def _grams(self, mm, slot):
        radius = self.filament_diameter / 2.0
        return mm * math.pi * radius * radius * self._slot_density(slot) / 1000.0

    def _update_usage_status(self):
        used = [round(v, 1) for v in self._usage_mm]
        grams = [round(self._grams(v, i + 1), 2) for i, v in enumerate(self._usage_mm)]
        self._usage_status = {
            "wheel": None if self._wheel_raw is None else round(self._wheel_raw, 2),
            "wheel_slot": self._wheel_slot,
            "usage_mm": used,
            "usage_g": grams,
            "usage_total_mm": round(sum(self._usage_mm) + self._usage_unassigned_mm, 1),
            "usage_total_g": round(
                sum(self._grams(v, i + 1) for i, v in enumerate(self._usage_mm)), 2
            ),
            "usage_unassigned_mm": round(self._usage_unassigned_mm, 1),
        }

    def _note_wheel(self, value):
        """Account a wheel reading to the slot that moved since the last one."""
        if value is None or value != value:  # None or NaN
            return
        if self._wheel_raw is not None:
            mm = (self._wheel_raw - value) * self.wheel_mm_per_unit
            if mm:
                if self._wheel_slot:
                    self._usage_mm[self._wheel_slot - 1] += mm
                    self._spool_use(self._wheel_slot, mm)
                else:
                    self._usage_unassigned_mm += mm
        self._wheel_raw = value
        self._wheel_time = self.reactor.monotonic()
        self._update_usage_status()

    def _reset_wheel_baseline(self):
        # The box counter restarts at 0 after a box power-on: the next reading
        # is a new baseline, not motion.
        self._wheel_raw = None
        self._update_usage_status()

    def _read_wheel(self, addr=None):
        result = self._query_frame(
            addr or self.default_addr, self.wheel_fn, b"\x01", wait=True
        )
        parsed = result["parsed"]
        value = _decode_float_be(parsed["data"][:4])
        if parsed["status"] != 0 or value is None:
            raise ValueError(
                "wheel reply status 0x%02X data %s"
                % (parsed["status"], _to_hex(parsed["data"]))
            )
        self._note_wheel(value)
        return value

    def _sync_wheel(self, addr, why):
        """Read the wheel now, but only when there is a baseline to count from.

        Without one (no heartbeat read yet) the read could not attribute
        anything, and the stock frame sequence stays as captured.
        """
        if self._wheel_raw is None:
            return
        try:
            self._read_wheel(addr)
        except Exception as e:
            logging.warning("cfs: wheel read %s failed: %s", why, e)

    def _wheel_select(self, slot, addr=None):
        """Count what moved so far for the previous slot, then count for `slot`."""
        if slot == self._wheel_slot:
            return
        self._sync_wheel(addr, "before slot %d" % slot)
        self._wheel_slot = slot
        self._update_usage_status()

    def _maybe_refresh_wheel(self):
        if self.wheel_interval <= 0.0 or self.reactor.monotonic() < self._wheel_next:
            return
        self._wheel_next = self.reactor.monotonic() + self.wheel_interval
        try:
            self._read_wheel()
        except Exception as e:
            logging.warning("cfs: wheel read failed: %s", e)

    def _usage_text(self):
        parts = []
        for index, mm in enumerate(self._usage_mm):
            if abs(mm) >= 0.05:
                parts.append(
                    "slot %d %.1f mm %.2f g (%.2f g/cm3)"
                    % (
                        index + 1,
                        mm,
                        self._grams(mm, index + 1),
                        self._slot_density(index + 1),
                    )
                )
        text = "; ".join(parts) or "nothing moved"
        status = self._usage_status
        text += "; total %.1f mm %.2f g" % (
            status["usage_total_mm"],
            status["usage_total_g"],
        )
        if abs(self._usage_unassigned_mm) >= 0.05:
            text += " (%.1f mm with no slot known)" % self._usage_unassigned_mm
        return text

    cmd_CFS_USAGE_help = (
        "Report filament taken from each slot since CFS_USAGE_RESET (measuring "
        "wheel, net of rewinds, includes purge), in mm and g. [SYNC=1] reads "
        "the wheel first."
    )

    def cmd_CFS_USAGE(self, gcmd):
        if gcmd.get_int("SYNC", 0) and self._connected and not self._feed_active:
            try:
                self._read_wheel(self._gcmd_addr(gcmd))
            except Exception as e:
                gcmd.respond_info("cfs: wheel read failed: %s" % (e,))
        text = "cfs usage: " + self._usage_text()
        logging.info(text)
        gcmd.respond_info(text)
        self._save_spools()

    cmd_CFS_USAGE_RESET_help = (
        "Zero the per-slot filament usage (START_PRINT calls it). Reads the "
        "wheel first so earlier motion is not counted."
    )

    def cmd_CFS_USAGE_RESET(self, gcmd):
        if self._connected and not self._feed_active:
            try:
                self._read_wheel(self._gcmd_addr(gcmd))
            except Exception as e:
                logging.warning("cfs: wheel read on usage reset failed: %s", e)
        self._usage_mm = [0.0, 0.0, 0.0, 0.0]
        self._usage_unassigned_mm = 0.0
        self._update_usage_status()
        gcmd.respond_info("cfs: usage reset")

    cmd_CFS_SET_DENSITY_help = (
        "Set the filament density of a slot in g/cm3 for CFS_USAGE. "
        "SPOOL=<1-4> DENSITY=<g/cm3>"
    )

    def cmd_CFS_SET_DENSITY(self, gcmd):
        spool = gcmd.get_int("SPOOL", minval=1, maxval=4)
        density = gcmd.get_float("DENSITY", above=0.0, maxval=25.0)
        self.filament_density[spool - 1] = density
        self._update_usage_status()
        gcmd.respond_info("cfs: slot %d density %.3f g/cm3" % (spool, density))

    # --- spool tags and remaining filament --------------------------------

    def _default_spool_file(self):
        get_args = getattr(self.printer, "get_start_args", None)
        config_file = get_args().get("config_file") if get_args else None
        if not config_file:
            return ""
        return os.path.join(os.path.dirname(config_file), "cfs_spools.json")

    def _load_spools(self):
        if not self.spool_file or not os.path.exists(self.spool_file):
            return {}
        try:
            with open(self.spool_file) as f:
                data = json.load(f)
            spools = data.get("spools", {})
            return spools if isinstance(spools, dict) else {}
        except (OSError, ValueError) as e:
            logging.warning("cfs: cannot read %s: %s", self.spool_file, e)
            return {}

    def _save_spools(self):
        if not self._spools_dirty or not self.spool_file:
            return
        tmp = self.spool_file + ".tmp"
        try:
            with open(tmp, "w") as f:
                json.dump({"version": 1, "spools": self._spools}, f, indent=1)
            os.replace(tmp, self.spool_file)
            self._spools_dirty = False
        except OSError as e:
            logging.warning("cfs: cannot write %s: %s", self.spool_file, e)

    def _maybe_save_spools(self):
        now = self.reactor.monotonic()
        if self.spool_save_interval <= 0.0 or now < self._spool_save_next:
            return
        self._spool_save_next = now + self.spool_save_interval
        self._save_spools()

    def _get_materials(self):
        if self._materials is None:
            self._materials = {}
            if self.material_database and os.path.exists(self.material_database):
                try:
                    self._materials = load_material_table(self.material_database)
                except (OSError, ValueError) as e:
                    logging.warning(
                        "cfs: cannot read %s: %s", self.material_database, e
                    )
        return self._materials

    def _slot_material(self, slot):
        tag = self._tags[slot - 1]
        if tag is None:
            return None
        return self._get_materials().get(tag["material_id"])

    def _spool_entry(self, slot):
        # One entry per tag text: the same tag on a new spool needs CFS_SPOOL_SET.
        if self._tags[slot - 1] is None:
            return None
        return self._spools.get(self._rfid_text[slot - 1])

    def _spool_use(self, slot, mm):
        entry = self._spool_entry(slot)
        if entry is not None:
            entry["used_m"] = round(entry.get("used_m", 0.0) + mm / 1000.0, 4)
            self._spools_dirty = True
            self._update_rfid_status()

    def _remaining_m(self, slot):
        entry = self._spool_entry(slot)
        if entry is None:
            return None
        return entry.get("length_m", 0) - entry.get("used_m", 0.0)

    def _update_rfid_status(self):
        names, types, colors, lengths, left, pct, temps = [], [], [], [], [], [], []
        for slot in range(1, 5):
            tag = self._tags[slot - 1]
            info = self._slot_material(slot) if tag else None
            remaining = self._remaining_m(slot)
            names.append(
                (info["name"] if info else "id " + tag["material_id"]) if tag else ""
            )
            types.append(info["type"] if info else "")
            colors.append(tag["color"] if tag else "")
            lengths.append(tag["length_m"] if tag else None)
            left.append(None if remaining is None else round(remaining, 2))
            pct.append(
                None
                if remaining is None or not tag["length_m"]
                else round(100.0 * remaining / tag["length_m"], 1)
            )
            temps.append([info["min_temp"], info["max_temp"]] if info else None)
        self._rfid_status = {
            "rfid": [
                "tag" if t is not None else (self._rfid_text[i] or "")
                for i, t in enumerate(self._tags)
            ],
            "rfid_tag": list(self._rfid_text),
            "spool_material": names,
            "spool_type": types,
            "spool_color": colors,
            "spool_length_m": lengths,
            "spool_remaining_m": left,
            "spool_remaining_pct": pct,
            "spool_temp": temps,
            "box_remain": list(self._box_remain),
        }

    def _slot_text(self, slot):
        tag = self._tags[slot - 1]
        if tag is None:
            return "slot %d: %s" % (slot, self._rfid_text[slot - 1] or "not read")
        info = self._slot_material(slot)
        if info:
            # The database names often start with the brand ("Generic PETG").
            name = info["name"]
            if info["brand"] and not name.startswith(info["brand"]):
                name = "%s %s" % (info["brand"], name)
            name = "%s (%s)" % (name, info["type"])
        else:
            name = "material id %s" % tag["material_id"]
        text = "slot %d: %s %s, %d m on the tag" % (
            slot,
            name,
            tag["color"],
            tag["length_m"],
        )
        remaining = self._remaining_m(slot)
        if remaining is not None:
            text += ", %.1f m left" % remaining
        if info and info["min_temp"] is not None:
            text += ", %s-%s C" % (info["min_temp"], info["max_temp"])
        return text

    def _read_rfid(self, mask=0x0F, addr=None):
        """Read the tag text of the slots in mask; returns the changed slots."""
        result = self._query_frame(
            addr or self.default_addr, self.rfid_fn, bytes([mask]), wait=True
        )
        parsed = result["parsed"]
        if parsed["status"] != 0:
            raise ValueError("rfid reply status %s" % status_name(parsed["status"]))
        changed = []
        for slot, text in parse_rfid_reply(parsed["data"]).items():
            if text == self._rfid_text[slot - 1]:
                continue
            self._rfid_text[slot - 1] = text
            tag = None if text in RFID_SLOT_STATES else parse_tag(text)
            self._tags[slot - 1] = tag
            if tag is not None and text not in self._spools:
                self._spools[text] = {
                    "material_id": tag["material_id"],
                    "color": tag["color"],
                    "length_m": tag["length_m"],
                    "used_m": 0.0,
                    "first_seen": int(time.time()),
                }
                self._spools_dirty = True
            changed.append(slot)
        if changed:
            try:
                self._read_box_remain(addr)
            except Exception as e:
                logging.warning("cfs: remain read failed: %s", e)
            self._update_rfid_status()
            self._update_usage_status()
        return changed

    def _read_box_remain(self, addr=None):
        # [log] 03 <mask>: one byte per slot, ff for slots not asked. 0x64 (100)
        # with no tag, 0x0f after the tag above was read; meaning unknown.
        result = self._query_frame(
            addr or self.default_addr, self.remain_fn, b"\x0f", wait=True
        )
        data = result["parsed"]["data"]
        if result["parsed"]["status"] == 0 and len(data) >= 4:
            self._box_remain = [None if b == 0xFF else b for b in data[:4]]

    def _maybe_refresh_rfid(self):
        now = self.reactor.monotonic()
        if self.rfid_interval <= 0.0 or now < self._rfid_next:
            return
        self._rfid_next = now + self.rfid_interval
        try:
            changed = self._read_rfid()
        except Exception as e:
            logging.warning("cfs: rfid read failed: %s", e)
            return
        for slot in changed:
            if self._rfid_text[slot - 1] in ("unknown", "busy"):
                continue
            text = "cfs: " + self._slot_text(slot)
            logging.info(text)
            try:
                self.gcode.respond_info(text)
            except Exception:
                pass

    cmd_CFS_RFID_READ_help = (
        "Read the spool tags (fn 0x02) and report material, colour and length "
        "left. [SPOOL=<1-4>] (default all) [ADDR=<1-255>]"
    )

    def cmd_CFS_RFID_READ(self, gcmd):
        self._require_connected(gcmd)
        spool = gcmd.get_int("SPOOL", 0, minval=0, maxval=4)
        mask = (1 << (spool - 1)) if spool else 0x0F
        self._read_rfid(mask, self._gcmd_addr(gcmd))
        slots = [spool] if spool else [1, 2, 3, 4]
        gcmd.respond_info("\n".join("cfs " + self._slot_text(s) for s in slots))

    cmd_CFS_RFID_SCAN_help = (
        "Make the box read the spool tags: it turns each spool (about 20 s per "
        "slot, fn 0x0D [mask 02]) and the tag is read after. [SPOOL=<1-4>] "
        "(default: every slot with filament) [ADDR=<1-255>]"
    )

    # Tool change runner. The stages are macros (config/cfs_macros.cfg); this only runs them in
    # order, inside the command, so a print file waits for the whole change (the stock box and
    # Happy Hare also block in T). Klipper's print loop ends the print on any gcode error, so in a
    # print an error pauses (_CFS_CHANGE_FAILED) and is reported instead of raised.
    CHANGE_SETUP = "_CFS_CHANGE_SETUP"
    CHANGE_STEP = "_CFS_CHANGE_STEP"
    CHANGE_FAILED = "_CFS_CHANGE_FAILED"
    CHANGE_MAX_STEPS = 30
    cmd_CFS_CHANGE_SPOOL_help = (
        "Tool change to SPOOL=1..4 (cut, rewind, feed to the extruder sensor, purge at the"
        " chute); returns when done. ACCEL= SPEED= for the purge moves, DONT_PURGE=1 for a test"
    )

    def _change_stage(self):
        macro = self.printer.lookup_object("gcode_macro CFS_STATE")
        return macro.get_status(self.reactor.monotonic()).get("change_stage", "")

    def _print_active(self):
        stats = self.printer.lookup_object("print_stats", None)
        if stats is None:
            return False
        state = stats.get_status(self.reactor.monotonic()).get("state")
        return state in ("printing", "paused")

    def cmd_CFS_CHANGE_SPOOL(self, gcmd):
        run = self.gcode.run_script_from_command
        stage = ""
        try:
            run(" ".join((self.CHANGE_SETUP, gcmd.get_raw_command_parameters())))
            for _ in range(self.CHANGE_MAX_STEPS):
                stage = self._change_stage()
                if not stage:
                    return
                run(self.CHANGE_STEP)
            raise gcmd.error(
                "CFS_CHANGE_SPOOL: still at stage %s after %d steps"
                % (stage, self.CHANGE_MAX_STEPS)
            )
        except self.printer.command_error as e:
            msg = str(e)
            logging.warning("cfs: tool change failed at stage %r: %s", stage, msg)
            try:
                run("%s SPOOL=%d" % (self.CHANGE_FAILED, gcmd.get_int("SPOOL", 0)))
            except self.printer.command_error:
                logging.exception("cfs: %s failed", self.CHANGE_FAILED)
            if not self._print_active():
                raise
            # Paused, not ended: RESUME refuses until the change is done or aborted.
            self.gcode.respond_raw("!! " + msg)

    def cmd_CFS_RFID_SCAN(self, gcmd):
        self._require_connected(gcmd)
        if self._feed_active:
            raise gcmd.error("cfs: a feed is running, scan later")
        addr = self._gcmd_addr(gcmd)
        spool = gcmd.get_int("SPOOL", 0, minval=0, maxval=4)
        if spool:
            slots = [spool]
        else:
            mask = self._read_presence(addr)
            slots = [s for s in range(1, 5) if mask & (1 << (s - 1))]
            if not slots:
                gcmd.respond_info("cfs: no filament in any slot, nothing to scan")
                return
        for slot in slots:
            bit = 1 << (slot - 1)
            self._wheel_select(slot, addr)
            result = self._query_frame(
                addr,
                self.set_pre_loading_fn,
                bytes([bit, 0x02]),
                wait=True,
                timeout=self.rfid_scan_timeout,
            )
            status = result["parsed"]["status"]
            if status != 0:
                raise gcmd.error(
                    "cfs: tag scan of slot %d refused: status %s"
                    % (slot, status_name(status))
                )
            self._sync_wheel(addr, "after the tag scan")
            self._read_rfid(bit, addr)
            gcmd.respond_info("cfs " + self._slot_text(slot))

    cmd_CFS_SPOOL_SET_help = (
        "Set the filament left on the tagged spool in a slot, in m (for a new "
        "spool with a reused tag, or to correct it). SPOOL=<1-4> REMAINING=<m>"
    )

    def cmd_CFS_SPOOL_SET(self, gcmd):
        spool = gcmd.get_int("SPOOL", minval=1, maxval=4)
        remaining = gcmd.get_float("REMAINING", minval=0.0)
        entry = self._spool_entry(spool)
        if entry is None:
            raise gcmd.error("cfs: slot %d has no tag read" % spool)
        entry["used_m"] = round(entry.get("length_m", 0) - remaining, 4)
        self._spools_dirty = True
        self._save_spools()
        self._update_rfid_status()
        gcmd.respond_info("cfs " + self._slot_text(spool))

    def get_status(self, eventtime=None):
        """Link state and per-spool presence for printer.creality_cfs.*"""
        mask = self._presence_mask
        status = {
            "mask": mask,
            "loaded_spools": self._format_slot_mask(mask) if mask is not None else "",
            "age": (
                round(self.reactor.monotonic() - self._presence_time, 1)
                if self._presence_time is not None
                else None
            ),
            "connected": bool(self._connected),
            "error_state": self.error_state or "",
            "last_error": self._last_error or "",
            "heartbeat_misses": self._heartbeat_misses,
            "buffer_state": self._buffer_state,
            "last_status": (
                status_name(self._last_status) if self._last_status is not None else ""
            ),
            "feed_active": self._feed_active,
            "last_feed_spool": self._last_feed["spool"],
            "last_feed_reason": self._last_feed["reason"],
            "last_feed_length": self._last_feed["length"],
            "last_feed_attempts": self._last_feed.get("attempts", 0),
            "box_temperature": (
                self._box_info["temperature"] if self._box_info else None
            ),
            "box_humidity": self._box_info["humidity"] if self._box_info else None,
            "box_info_status": (
                status_name(self._box_info_status)
                if self._box_info_status is not None
                else ""
            ),
            "box_info_raw": self._box_info_raw or "",
            "box_info_age": (
                round(self.reactor.monotonic() - self._box_info_time, 1)
                if self._box_info_time is not None
                else None
            ),
            # From the last CFS_FILAMENT_STATUS DATA_HEX=01. path_spool is the
            # slot number for a single bit, 0 for an empty path, -1 otherwise.
            "path_mask": self._path_mask,
            "path_spool": _path_spool(self._path_mask),
            "debug_dump": self.debug_dump.enabled,
            "debug_dump_file": self.debug_dump.file_path or "",
            "box_uid": self._box_uid_hex,
            "box_state": self._box_state,
            "readdress_count": self._readdress_count,
            "last_readdress_age": (
                round(self.reactor.monotonic() - self._last_readdress, 1)
                if self._last_readdress is not None
                else None
            ),
        }
        for index, key in enumerate(_SPOOL_KEYS):
            status[key] = bool(mask & (1 << index)) if mask is not None else None
        status.update(self._usage_status)
        status.update(self._rfid_status)
        return status

    def cmd_CFS_PRESENCE(self, gcmd):
        self._require_connected(gcmd)
        addr = self._gcmd_addr(gcmd)
        mask = self._read_presence(addr)
        gcmd.respond_info(
            "cfs_presence: mask 0x%02X loaded %s" % (mask, self._format_slot_mask(mask))
        )

    def cmd_CFS_STATUS(self, gcmd):
        status = {
            "name": self.name,
            "connected": self._connected,
            "serial": self.serial_port,
            "baud": self.baud,
            "last_rx": _to_hex(self._last_rx) if self._last_rx else "",
            "last_error": self._last_error or "",
            "heartbeat_misses": self._heartbeat_misses,
            "error_state": self.error_state or "",
            "last_status": (
                status_name(self._last_status) if self._last_status is not None else ""
            ),
            "buffer_state": self._buffer_state,
            "box_uid": self._box_uid_hex,
            "box_state": self._box_state,
            "readdress_count": self._readdress_count,
        }
        gcmd.respond_info("cfs: %s" % (status,))

    cmd_CFS_ADDRESS_help = (
        "Find a box that lost its address (A1 broadcast) and assign ADDR "
        "(default default_addr) with A0. Sends nothing else."
    )

    def cmd_CFS_ADDRESS(self, gcmd):
        if self._serial is None:
            raise gcmd.error("cfs port is not open")
        addr = self._gcmd_addr(gcmd)
        # Works while the link is marked down: that is when it is needed.
        self._wait_bus_free()
        if self._bus_busy:
            raise gcmd.error("cfs bus busy, try again")
        if self._serial is None:
            raise gcmd.error("cfs port is not open")
        uid = self._readdress(addr)
        if uid is None:
            gcmd.respond_info(
                "cfs_address: no unaddressed box answered A1 (an addressed box does not)"
            )
            return
        self._heartbeat_misses = 0
        self._connected = True
        gcmd.respond_info(
            "cfs_address: assigned address %02X to UID %s" % (addr, _to_hex(uid))
        )

    cmd_CFS_DEBUG_DUMP_help = (
        "Show the RS485 debug dump state; ENABLE=1|0 turns it on or off until restart."
    )

    def cmd_CFS_DEBUG_DUMP(self, gcmd):
        enable = gcmd.get("ENABLE", None)
        if enable is not None:
            if str(enable) not in ("0", "1"):
                raise gcmd.error("ENABLE must be 0 or 1")
            if str(enable) == "1":
                self.debug_dump.enable("(CFS_DEBUG_DUMP)")
            else:
                self.debug_dump.disable("(CFS_DEBUG_DUMP)")
        dump = self.debug_dump
        msg = "cfs debug_dump: %s, %d chunks/day, keep %s days, prefix %s" % (
            "on" if dump.enabled else "off",
            dump.chunks_per_day,
            ("%g" % dump.keep_days) if dump.keep_days > 0 else "all",
            dump.prefix,
        )
        if dump.file_path:
            msg += ", file %s" % dump.file_path
        if dump.last_error:
            msg += ", last error: %s" % dump.last_error
        gcmd.respond_info(msg)

    cmd_CFS_DUMP_MARK_help = 'Write a MARK line into the debug dump: TEXT="step name".'

    def cmd_CFS_DUMP_MARK(self, gcmd):
        text = gcmd.get("TEXT", "").strip()
        if not text:
            raise gcmd.error('CFS_DUMP_MARK needs TEXT="..."')
        if not self.debug_dump.enabled:
            gcmd.respond_info("cfs debug_dump is off; mark not written")
            return
        self.debug_dump.mark(" ".join(text.split()))
        gcmd.respond_info("cfs mark: %s" % text)

    cmd_CFS_SEND_HEX_help = (
        "Send raw hex payload to CFS; optional WAIT=1 waits for one response frame."
    )

    def cmd_CFS_SEND_HEX(self, gcmd):
        self._require_connected(gcmd)
        payload_hex = gcmd.get("HEX")
        payload = self._parse_hex(payload_hex, "HEX")
        wait = gcmd.get_int("WAIT", 0, minval=0, maxval=1)
        self._acquire_bus()
        try:
            self._clear_rx_queue()
            self._serial.write(payload)
            self._serial.flush()
            if not wait:
                return
            deadline = self.reactor.monotonic() + self.connect_timeout
            rx = self._wait_for_rx(deadline)
        finally:
            self._bus_busy = False
        if rx is None:
            raise gcmd.error("cfs response timeout")
        gcmd.respond_info("cfs_rx=%s" % (_to_hex(rx),))

    cmd_CFS_QUERY_help = (
        "Send CFS protocol frame. Params: FN=<0-255> [ADDR=<1-255>] "
        "[STATUS=<0-255>] [DATA_HEX=<hex>] [WAIT=1]."
    )

    def cmd_CFS_QUERY(self, gcmd):
        self._require_connected(gcmd)
        fn = gcmd.get_int("FN", minval=0, maxval=0xFF)
        addr = self._gcmd_addr(gcmd)
        status = gcmd.get_int("STATUS", 0xFF, minval=0, maxval=0xFF)
        data = self._parse_hex(gcmd.get("DATA_HEX", ""), "DATA_HEX")
        wait = gcmd.get_int("WAIT", 1, minval=0, maxval=1)
        tx = self._build_frame(addr, status, fn, data)
        # First frame back is shown whatever its fn, for protocol exploration.
        self._acquire_bus()
        try:
            self._clear_rx_queue()
            self._serial.write(tx)
            self._serial.flush()
            gcmd.respond_info("cfs_tx=%s" % (_to_hex(tx),))
            if not wait:
                return
            deadline = self.reactor.monotonic() + self.connect_timeout
            rx = self._wait_for_rx(deadline)
        finally:
            self._bus_busy = False
        if rx is None:
            raise gcmd.error("cfs response timeout")
        parsed = self._parse_frame(rx)
        gcmd.respond_info("cfs_rx=%s parsed=%s" % (_to_hex(rx), parsed))

    cmd_CFS_RESET_ERROR_help = "Clear the latched CFS feed/rewind error."

    def cmd_CFS_RESET_ERROR(self, gcmd):
        previous = self.error_state
        self.error_state = None
        gcmd.respond_info("cfs: error cleared (was: %s)" % (previous,))

    def _sensor_reader(self, gcmd, name):
        """Callable that returns True when filament_switch_sensor <name>
        detects filament. Raises if the sensor does not exist."""
        obj = self.printer.lookup_object("filament_switch_sensor " + name, None)
        if obj is None:
            raise gcmd.error("cfs feed: no [filament_switch_sensor %s]" % (name,))

        def detected():
            return bool(
                obj.get_status(self.reactor.monotonic()).get("filament_detected")
            )

        return detected

    cmd_CFS_FEED_help = (
        "Feed filament from one slot. Stops on SENSOR (if given), LENGTH, "
        "stall, error status or timeout. LENGTH is the box counter and is not "
        "validated: use SENSOR for real loads. With SENSOR, EXTRUDE_ERR8 "
        "waits feed_late_sensor_time for the sensor, then retries "
        "feed_retries times. Params: SPOOL=<1-4> "
        "LENGTH=<mm> [SENSOR=<filament_switch_sensor name>] [ADDR=<1-255>]"
    )

    def cmd_CFS_FEED(self, gcmd):
        spool = gcmd.get_int("SPOOL", minval=1, maxval=4)
        # Reset first, so a refused feed never leaves the previous result
        # in get_status (CFS_FEED_TO_SENSOR reads it).
        self._last_feed = {"spool": spool, "reason": "refused", "length": None}
        self._require_connected(gcmd)
        if self.error_state is not None:
            raise gcmd.error(
                "cfs error latched (%s): run CFS_RESET_ERROR" % (self.error_state,)
            )
        length = gcmd.get_float("LENGTH", above=0.0)
        addr = self._gcmd_addr(gcmd)
        mask = 1 << (spool - 1)
        sensor_name = gcmd.get("SENSOR", None)
        sensor = None
        if sensor_name:
            sensor = self._sensor_reader(gcmd, sensor_name)
            if sensor():
                raise gcmd.error(
                    "cfs feed: %s already detects filament. "
                    "Nothing was fed." % (sensor_name,)
                )
        self._abort_feed = False
        self._wheel_select(spool, addr)

        def should_stop():
            # Klipper shutdown (M112) ends the box feed too.
            return self._abort_feed or (sensor is not None and sensor())

        def start():
            result = self._query_frame(
                addr,
                self.feed_fn,
                bytes([mask, 0x00, 0x00]),
                wait=True,
                timeout=self.feed_start_timeout,
            )
            if result["parsed"]["status"] != 0:
                raise gcmd.error(
                    "cfs feed start refused: status %s"
                    % status_name(result["parsed"]["status"])
                )
            # The factory sends sub 04 right after the start reply (capture 2026-12-08).
            result = self._query_frame(
                addr, self.feed_fn, bytes([mask, 0x04, 0x00]), wait=True
            )
            if result["parsed"]["status"] != 0:
                raise gcmd.error(
                    "cfs feed sub 04 refused: status %s"
                    % status_name(result["parsed"]["status"])
                )

        last_status = {"value": None}

        def poll():
            result = self._query_frame(
                addr, self.feed_fn, bytes([mask, 0x05, 0x00]), wait=True
            )
            parsed = result["parsed"]
            value = _decode_float_be(parsed["data"][:4])
            if value is None:
                raise gcmd.error(
                    "cfs feed poll: bad length reply %s" % (_to_hex(parsed["data"]),)
                )
            last_status["value"] = parsed["status"]
            if parsed["status"] == 0:
                self._note_wheel(value)
            return parsed["status"], value

        def stop(reason):
            if self._serial is None:
                # Nothing can be sent. Say so loudly: the box may still feed.
                logging.error("cfs: feed stop for slot %d NOT sent: port closed", spool)
                return
            if reason != "sensor":
                # After a 0x0C poll the factory sends sub 04 then sub 06
                # (capture 2026-12-08, spool 1, 20:47:46).
                self._query_frame(
                    addr, self.feed_fn, bytes([mask, 0x04, 0x00]), wait=False
                )
            # A good load ends with sub 06 alone (Cube capture 21:34:39.892).
            self._query_frame(addr, self.feed_fn, bytes([mask, 0x06, 0x00]), wait=False)

        def pause(seconds):
            self.reactor.pause(self.reactor.monotonic() + seconds)

        def wait_for_sensor(seconds, step=0.05):
            if seconds <= 0:
                return False
            waited = 0.0
            while waited < seconds and not self._abort_feed:
                if sensor():
                    return True
                pause(step)
                waited += step
            return not self._abort_feed and sensor()

        def prepare_retry():
            # Stock retry after 0x0C (Cube capture 2026-12-08 21:38:38, slot 2):
            # box mode IDLE 04 00 01, rewind 11 <mask> 01, then a new feed start.
            result = self._set_box_mode(addr, 0, "IDLE")
            if result["parsed"]["status"] != 0:
                raise gcmd.error(
                    "cfs feed retry: box mode IDLE refused: status %s"
                    % status_name(result["parsed"]["status"])
                )
            result = self._query_frame(
                addr,
                self.rewind_fn,
                bytes([mask, 0x01]),
                wait=True,
                timeout=self.rewind_timeout,
            )
            if result["parsed"]["status"] != 0:
                raise gcmd.error(
                    "cfs feed retry: rewind refused: status %s"
                    % status_name(result["parsed"]["status"])
                )

        self._last_feed["reason"] = "running"
        self._feed_active = True
        total = 0.0
        attempts = 0
        try:
            while True:
                attempts += 1
                last_status["value"] = None
                reason, moved, detail = run_feed(
                    start,
                    poll,
                    stop,
                    pause,
                    # Full LENGTH each attempt: the retry rewinds first, so it
                    # starts over (op 01 ran 18 s on 2026-12-12 21:26:04).
                    length,
                    self.feed_poll_interval,
                    self.feed_stall_polls,
                    self.feed_stall_epsilon,
                    self.feed_max_time,
                    should_stop=should_stop,
                )
                total += moved
                if reason == "sensor" and self._abort_feed:
                    reason, detail = "aborted", "klippy shutdown"
                    break
                if sensor is None or reason != "status" or last_status["value"] != 0x0C:
                    break
                # EXTRUDE_ERR8: the box stopped before the filament reached
                # the sensor (docs/extrude-err8.md). The stop is already sent.
                logging.warning(
                    "cfs: feed slot %d attempt %d: box stopped with %s before %s; "
                    "waiting %.1f s for the sensor",
                    spool,
                    attempts,
                    status_name(0x0C),
                    sensor_name,
                    self.feed_late_sensor_time,
                )
                if wait_for_sensor(self.feed_late_sensor_time):
                    reason = "sensor_late"
                    detail = "%s triggered after the box stopped (%s)" % (
                        sensor_name,
                        status_name(0x0C),
                    )
                    break
                if self._abort_feed:
                    reason, detail = "aborted", "klippy shutdown"
                    break
                if attempts > self.feed_retries:
                    detail = "%s; %s not triggered after %d attempt(s)" % (
                        detail,
                        sensor_name,
                        attempts,
                    )
                    break
                logging.warning(
                    "cfs: feed slot %d: %s not triggered, retry %d of %d "
                    "(IDLE, rewind op 01, feed again)",
                    spool,
                    sensor_name,
                    attempts,
                    self.feed_retries,
                )
                prepare_retry()
        except Exception as exc:
            # Start timeout or serial error: stop was already sent. Latch so the
            # next feed is refused until CFS_RESET_ERROR.
            self.error_state = "feed exception: %s" % (exc,)
            self._last_feed = {
                "spool": spool,
                "reason": "exception",
                "length": None,
                "attempts": attempts,
            }
            raise
        finally:
            self._feed_active = False
        moved = total
        self._last_feed = {
            "spool": spool,
            "reason": reason,
            "length": round(moved, 2),
            "attempts": attempts,
        }
        if sensor_name and reason == "ok":
            # LENGTH ran out before the sensor: the filament did not arrive.
            reason, detail = "cap", "%s not triggered" % (sensor_name,)
            self._last_feed["reason"] = reason
        if reason not in ("ok", "sensor", "sensor_late"):
            self.error_state = "feed %s: %s" % (reason, detail)
            raise gcmd.error(
                "cfs feed failed (%s), counter moved %.2f of %.2f units "
                "(about %.0f mm): %s"
                % (reason, moved, length, moved * self.wheel_mm_per_unit, detail)
            )
        if reason == "sensor_late":
            logging.warning("cfs: feed slot %d: %s", spool, detail)
            gcmd.respond_info("cfs: warning: %s" % (detail,))
        gcmd.respond_info(
            "cfs: feed slot %d ended by %s, counter moved %.2f units "
            "(about %.0f mm)" % (spool, reason, moved, moved * self.wheel_mm_per_unit)
        )

    cmd_CFS_REWIND_help = (
        "Rewind one slot. OP=0 starts, OP=1 stops (captured sequence). "
        "Params: SPOOL=<1-4> OP=<0|1> [ADDR=<1-255>]"
    )

    def cmd_CFS_REWIND(self, gcmd):
        self._require_connected(gcmd)
        if self.error_state is not None:
            raise gcmd.error(
                "cfs error latched (%s): run CFS_RESET_ERROR" % (self.error_state,)
            )
        spool = gcmd.get_int("SPOOL", minval=1, maxval=4)
        op = gcmd.get_int("OP", minval=0, maxval=1)
        addr = self._gcmd_addr(gcmd)
        mask = 1 << (spool - 1)
        self._wheel_select(spool, addr)
        result = self._query_frame(
            addr,
            self.rewind_fn,
            bytes([mask, op]),
            wait=True,
            timeout=self.rewind_timeout,
        )
        status = result["parsed"]["status"]
        self._sync_wheel(addr, "after rewind")
        if status != 0:
            self.error_state = "rewind status %s" % status_name(status)
            raise gcmd.error("cfs rewind failed: status %s" % status_name(status))
        gcmd.respond_info("cfs: rewind slot %d op %d ok" % (spool, op))

    cmd_CFS_RUNOUT_STATUS_help = "Query filament sensor/runout state."

    def cmd_CFS_RUNOUT_STATUS(self, gcmd):
        self._require_connected(gcmd)
        addr = self._gcmd_addr(gcmd)
        # fn 08 needs a bank byte; with no data the box answers 0x01 PARAMS_ERR
        # (capture 2026-12-10 00:32:02). Bank 00 = material presence.
        result = self._query_frame(addr, self.filament_sensor_fn, b"\x00", wait=True)
        pdata = result["parsed"]["data"]
        status = {
            "raw": _to_hex(result["rx"]),
            "status_code": result["parsed"]["status"],
            "fn": result["parsed"]["fn"],
            "data_hex": _to_hex(pdata),
            "data_bytes": list(pdata),
        }
        gcmd.respond_info("cfs_runout=%s" % (status,))

    cmd_CFS_RFID_WRITE_help = (
        "Write RFID/NFC label data. Params: SPOOL=<1-4> DATA_HEX=<hex> "
        "[ADDR=<1-255>] [RAW=0|1]. RAW=0 payload is [slot,op,data], "
        "RAW=1 sends DATA_HEX bytes as-is."
    )

    def cmd_CFS_RFID_WRITE(self, gcmd):
        self._require_connected(gcmd)
        spool = gcmd.get_int("SPOOL", minval=1, maxval=4)
        addr = self._gcmd_addr(gcmd)
        raw = gcmd.get_int("RAW", 0, minval=0, maxval=1)
        data = self._parse_hex(gcmd.get("DATA_HEX"), "DATA_HEX")
        if not data:
            raise gcmd.error("DATA_HEX must not be empty")
        if raw:
            payload = data
        else:
            payload = bytes([spool - 1, self.rfid_write_op]) + data
        result = self._query_frame(addr, self.rfid_write_fn, payload, wait=True)
        ack = {
            "tx": _to_hex(result["tx"]),
            "rx": _to_hex(result["rx"]),
            "status_code": result["parsed"]["status"],
            "fn": result["parsed"]["fn"],
        }
        gcmd.respond_info("cfs_rfid_write=%s" % (ack,))

    cmd_CFS_ONLINE_CHECK_help = "Probe the CFS box with the online-check command."

    def cmd_CFS_ONLINE_CHECK(self, gcmd):
        self._require_connected(gcmd)
        addr = self._gcmd_addr(gcmd)
        result = self._query_frame(
            addr, self.online_check_fn, b"", wait=True, status=self.online_check_status
        )
        self._learn_uid(result["parsed"]["data"])
        gcmd.respond_info(
            "cfs_online tx=%s rx=%s status=%s uid=%s"
            % (
                _to_hex(result["tx"]),
                _to_hex(result["rx"]),
                status_name(result["parsed"]["status"]),
                _to_hex(result["parsed"]["data"]),
            )
        )

    cmd_CFS_FILAMENT_STATUS_help = (
        "Query CFS filament sensor bitmask. Params: [ADDR=<1-255>] "
        "[DATA_HEX=<hex>; default 00]."
    )

    def cmd_CFS_FILAMENT_STATUS(self, gcmd):
        self._require_connected(gcmd)
        addr = self._gcmd_addr(gcmd)
        data = self._parse_hex(gcmd.get("DATA_HEX", "00"), "DATA_HEX")
        result = self._query_frame(addr, self.filament_sensor_fn, data, wait=True)
        pdata = result["parsed"]["data"]
        mask = pdata[0] if pdata else None
        # Only bank 00 (material) is spool presence. Bank 01 (connections,
        # meaning from k1c-cfs-klipper) read 00 live with all four spools in
        # (2026-12-10 02:20:37) and must not overwrite the cache.
        if mask is not None and result["parsed"]["status"] == 0 and data == b"\x00":
            self._cache_presence(mask)
        if mask is not None and result["parsed"]["status"] == 0 and data == b"\x01":
            self._path_mask = mask
        status = {
            "raw": _to_hex(result["rx"]),
            "status_code": result["parsed"]["status"],
            "data_hex": _to_hex(pdata),
            "material_bitmask": mask,
            "loaded_spools": self._format_slot_mask(mask) if mask is not None else "",
        }
        gcmd.respond_info("cfs_filament=%s" % (status,))

    cmd_CFS_MEASURING_WHEEL_help = "Read CFS measuring wheel distance."

    def cmd_CFS_MEASURING_WHEEL(self, gcmd):
        self._require_connected(gcmd)
        addr = self._gcmd_addr(gcmd)
        result = self._query_frame(
            addr, self.measuring_wheel_fn, bytes([0x01]), wait=True
        )
        pdata = result["parsed"]["data"]
        distance = _decode_float_be(pdata[:4])
        gcmd.respond_info(
            "cfs_measuring_wheel raw=%s distance=%s" % (_to_hex(result["rx"]), distance)
        )

    cmd_CFS_BUFFER_STATUS_help = (
        "Query the CFS buffer state (fn 0x05): 0 middle, 1 full, 2 empty."
    )

    def cmd_CFS_BUFFER_STATUS(self, gcmd):
        self._require_connected(gcmd)
        addr = self._gcmd_addr(gcmd)
        result = self._query_frame(addr, self.buffer_state_fn, b"", wait=True)
        pdata = result["parsed"]["data"]
        status = result["parsed"]["status"]
        state = pdata[0] if pdata else None
        if status == 0 and state is not None:
            self._buffer_state = state
        state_names = {0: "middle", 1: "full", 2: "empty"}
        gcmd.respond_info(
            "cfs_buffer raw=%s status=%s state=%s state_name=%s"
            % (
                _to_hex(result["rx"]),
                status_name(status),
                state,
                state_names.get(state, "unknown"),
            )
        )

    cmd_CFS_SET_PRE_LOADING_help = (
        "Set CFS pre-loading. Params: ACTION=<CLOSE|OPEN|RUN|TIGHT> "
        "[SPOOL=<1-4>|MASK=<0-15>] [ADDR=<1-255>]."
    )

    def cmd_CFS_SET_PRE_LOADING(self, gcmd):
        self._require_connected(gcmd)
        addr = self._gcmd_addr(gcmd)
        action = gcmd.get("ACTION", "CLOSE").upper()
        action_map = {"CLOSE": 0x00, "OPEN": 0x01, "RUN": 0x02, "TIGHT": 0x03}
        if action not in action_map:
            raise gcmd.error("ACTION must be one of CLOSE, OPEN, RUN, TIGHT")
        mask = self._gcmd_slot_mask(gcmd)
        payload = bytes([mask, action_map[action]])
        if mask in (1, 2, 4, 8):
            # RUN turns the spool (printer 2026-12-13): count the wheel for it.
            self._wheel_select(_path_spool(mask), addr)
        # [log] RUN (02) is answered after 16.4-19.2 s per slot: the box turns
        # the spool and reads its tag (printer 2026-12-13). TIGHT: about 38 s
        # upstream, untested here.
        timeout = 45.0 if action in ("RUN", "TIGHT") else None
        result = self._query_frame(
            addr, self.set_pre_loading_fn, payload, wait=True, timeout=timeout
        )
        gcmd.respond_info(
            "cfs_pre_loading action=%s mask=%d status=%s "
            "tx=%s rx=%s"
            % (
                action,
                mask,
                status_name(result["parsed"]["status"]),
                _to_hex(result["tx"]),
                _to_hex(result["rx"]),
            )
        )

    def _set_box_mode(self, addr, mask, mode):
        """fn 0x04. PRINT: [mask 00]. IDLE: [00 01] (all slots)."""
        payload = bytes([mask, 0x00]) if mode == "PRINT" else b"\x00\x01"
        return self._query_frame(addr, self.set_box_mode_fn, payload, wait=True)

    cmd_CFS_SET_PRINT_MODE_help = (
        "Set the CFS box mode (fn 0x04). MODE=PRINT needs SPOOL=<1-4> or "
        "MASK, sends [mask 00] (stock sends it after a load). MODE=IDLE sends "
        "[00 01] (stock sends it before a rewind). [ADDR=<1-255>]"
    )

    def cmd_CFS_SET_PRINT_MODE(self, gcmd):
        self._require_connected(gcmd)
        addr = self._gcmd_addr(gcmd)
        mode = gcmd.get("MODE", "PRINT").upper()
        if mode not in ("PRINT", "IDLE"):
            raise gcmd.error("MODE must be PRINT or IDLE")
        mask = self._gcmd_slot_mask(gcmd) if mode == "PRINT" else 0
        if mask in (1, 2, 4, 8):
            # PRINT for one slot: from now on the extruder pulls that slot.
            self._wheel_select(_path_spool(mask), addr)
        result = self._set_box_mode(addr, mask, mode)
        status = result["parsed"]["status"]
        if status != 0:
            raise gcmd.error(
                "cfs box mode %s refused: status %s" % (mode, status_name(status))
            )
        gcmd.respond_info(
            "cfs_box_mode mode=%s mask=%d tx=%s rx=%s"
            % (mode, mask, _to_hex(result["tx"]), _to_hex(result["rx"]))
        )

    cmd_CFS_CLEAR_BOX_ERROR_help = (
        "Send box mode IDLE [00 01] to clear an error latched in the box "
        "(EXTRUDE_ERR8, red LED), then clear the host latch. No motion."
    )

    def cmd_CFS_CLEAR_BOX_ERROR(self, gcmd):
        self._require_connected(gcmd)
        addr = self._gcmd_addr(gcmd)
        result = self._set_box_mode(addr, 0, "IDLE")
        status = result["parsed"]["status"]
        if status != 0:
            raise gcmd.error(
                "cfs box idle refused: status %s; host latch "
                "kept (%s)" % (status_name(status), self.error_state)
            )
        previous = self.error_state
        self.error_state = None
        gcmd.respond_info("cfs: box set idle, error cleared (was: %s)" % (previous,))

    cmd_CFS_TIGHTEN_help = (
        "Enable or disable tighten-up (fn 0x0F). ENABLE=<0|1> [ADDR=<1-255>]"
    )

    def cmd_CFS_TIGHTEN(self, gcmd):
        self._require_connected(gcmd)
        addr = self._gcmd_addr(gcmd)
        enable = gcmd.get_int("ENABLE", minval=0, maxval=1)
        result = self._query_frame(addr, self.tighten_fn, bytes([enable]), wait=True)
        gcmd.respond_info(
            "cfs_tighten enable=%d status=%s"
            % (enable, status_name(result["parsed"]["status"]))
        )

    cmd_CFS_CONN_MOTOR_help = (
        "Connection motor (fn 0x07, not in our captures). "
        "ACTION=<STOP|EXTRUDE|RETRUDE> [ADDR=<1-255>]"
    )

    def cmd_CFS_CONN_MOTOR(self, gcmd):
        self._require_connected(gcmd)
        addr = self._gcmd_addr(gcmd)
        actions = {"STOP": 0x00, "EXTRUDE": 0x01, "RETRUDE": 0x02}
        action = gcmd.get("ACTION", "STOP").upper()
        if action not in actions:
            raise gcmd.error("ACTION must be STOP, EXTRUDE or RETRUDE")
        result = self._query_frame(
            addr, self.conn_motor_fn, bytes([actions[action]]), wait=True
        )
        gcmd.respond_info(
            "cfs_conn_motor action=%s status=%s"
            % (action, status_name(result["parsed"]["status"]))
        )

    cmd_CFS_REWIND_CHECK_help = (
        "Send the generic rewind check-in 11 00 00 (no slot). Reports the "
        "status and does not latch an error. [ADDR=<1-255>]"
    )

    def cmd_CFS_REWIND_CHECK(self, gcmd):
        self._require_connected(gcmd)
        addr = self._gcmd_addr(gcmd)
        result = self._query_frame(addr, self.rewind_fn, b"\x00\x00", wait=True)
        gcmd.respond_info(
            "cfs_rewind_check status=%s" % (status_name(result["parsed"]["status"]),)
        )

    cmd_CFS_MOVE_DISTANCE_help = (
        "Move CFS box feed motor only. Params: DIST=<1-255> "
        "[DIRECTION=<0-255>] [SPOOL=<1-4>] [ADDR=<1-255>]."
    )

    def cmd_CFS_MOVE_DISTANCE(self, gcmd):
        self._require_connected(gcmd)
        addr = self._gcmd_addr(gcmd)
        dist = gcmd.get_int("DIST", minval=1, maxval=0xFF)
        direction = gcmd.get_int("DIRECTION", 0, minval=0, maxval=0xFF)
        if gcmd.get("SPOOL", None) is not None:
            payload = bytes([self._gcmd_slot_mask(gcmd), direction, dist])
        else:
            payload = bytes([direction, dist])
        result = self._query_frame(addr, self.move_distance_fn, payload, wait=True)
        gcmd.respond_info(
            "cfs_move_distance data=%s tx=%s rx=%s"
            % (_to_hex(payload), _to_hex(result["tx"]), _to_hex(result["rx"]))
        )


def load_config(config):
    return CfsConnection(config)
