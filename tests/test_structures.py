import struct
import sys
import types

import pytest

serial_stub = types.ModuleType("serial")
serial_stub.Serial = object
serial_stub.SerialException = Exception
sys.modules.setdefault("serial", serial_stub)

from extras.creality_cfs import (  # noqa: E402
    CfsConnection,
    _crc8,
    _decode_float_be,
    _to_hex,
)


class DummyReactor:
    NEVER = float("inf")

    def __init__(self):
        self.now = 0.0
        self.timers = []

    def register_timer(self, callback, waketime):
        self.timers.append((callback, waketime))

    def monotonic(self):
        return self.now

    def pause(self, waketime):
        # Simulated time: a pause moves the clock forward.
        self.now = max(self.now, waketime)
        return self.now


class DummyGcode:
    def __init__(self):
        self.commands = {}
        self.mux = {}
        self.messages = []

    def respond_info(self, msg):
        self.messages.append(msg)

    def register_command(self, name, fn, desc=None):
        self.commands[name] = (fn, desc)

    def register_mux_command(self, cmd, key, value, fn, desc=None):
        self.mux.setdefault((cmd, key), {})[value] = fn


class DummyHeaters:
    def __init__(self):
        self.sensor_factories = {}

    def add_sensor_factory(self, sensor_type, factory):
        self.sensor_factories[sensor_type] = factory


class DummyPrinter:
    def __init__(self):
        self.reactor = DummyReactor()
        self.objects = {}
        self.gcode = DummyGcode()
        self.heaters = DummyHeaters()

    def load_object(self, _config, name):
        if name == "heaters":
            return self.heaters
        return self.objects[name]

    def add_object(self, name, obj):
        self.objects[name] = obj

    def get_reactor(self):
        return self.reactor

    _MISSING = object()

    def lookup_object(self, name, default=_MISSING):
        if name == "gcode":
            return self.gcode
        if name in self.objects:
            return self.objects[name]
        if default is not DummyPrinter._MISSING:
            return default
        raise KeyError(name)

    def register_event_handler(self, _event, _handler):
        pass

    # Klipper's printer.command_error is an exception class (raise and except).
    command_error = RuntimeError

    def config_error(self, msg):
        return ValueError(msg)


class DummyConfig:
    def __init__(self):
        self.printer = DummyPrinter()

    def get_printer(self):
        return self.printer

    def get_name(self):
        return "cfs test"

    def get(self, key, default=None):
        values = {"serial": "/dev/null"}
        return values.get(key, default)

    def getint(self, _key, default=None, minval=None, maxval=None):
        del minval, maxval
        return default

    def getfloat(self, _key, default=None, above=None, minval=None):
        del above, minval
        return default

    def getboolean(self, _key, default=None):
        return default

    def error(self, msg):
        return RuntimeError(msg)


class DummyCmd:
    def __init__(self, values=None):
        self.values = values or {}
        self.messages = []

    def get(self, name, default=None):
        return self.values.get(name, default)

    def get_int(self, name, default=None, minval=None, maxval=None):
        val = self.values.get(name, default)
        if val is None:
            raise ValueError("missing %s" % (name,))
        if minval is not None and val < minval:
            raise ValueError("below min")
        if maxval is not None and val > maxval:
            raise ValueError("above max")
        return val

    def get_float(self, name, default=None, above=None, minval=None, maxval=None):
        val = self.values.get(name, default)
        if val is None:
            raise ValueError("missing %s" % (name,))
        if above is not None and val <= above:
            raise ValueError("not above")
        if minval is not None and val < minval:
            raise ValueError("below min")
        if maxval is not None and val > maxval:
            raise ValueError("above max")
        return float(val)

    def respond_info(self, msg):
        self.messages.append(msg)

    def error(self, msg):
        return RuntimeError(msg)


@pytest.fixture
def conn():
    return CfsConnection(DummyConfig())


def test_to_hex_and_crc8_basics():
    assert _to_hex(b"\x00\xaf") == "00AF"
    assert _crc8(bytes([0x03, 0xFF, 0x0A])) == 0x5C


def test_decode_float_be():
    assert _decode_float_be(struct.pack(">f", 12.5)) == 12.5
    assert _decode_float_be(b"\x00") is None


def test_build_and_parse_frame_roundtrip(conn):
    frame = conn._build_frame(addr=0x01, status=0xFF, fn=0x04, data=b"\x00\x01")
    parsed = conn._parse_frame(frame)
    assert parsed["addr"] == 0x01
    assert parsed["status"] == 0xFF
    assert parsed["fn"] == 0x04
    assert parsed["data"] == b"\x00\x01"
    assert parsed["raw"] == frame


def test_parse_frame_rejects_bad_header(conn):
    with pytest.raises(RuntimeError, match="invalid cfs frame"):
        conn._parse_frame(b"\x00\x01\x03\x00\xa3\xdd")


def test_parse_frame_rejects_bad_crc(conn):
    good = conn._build_frame(addr=0x01, status=0x00, fn=0xA3)
    bad = good[:-1] + bytes([good[-1] ^ 0xFF])
    with pytest.raises(RuntimeError, match="crc mismatch"):
        conn._parse_frame(bad)


def test_query_frame_timeout_raises(conn):
    class SerialStub:
        def write(self, _data):
            pass

        def flush(self):
            pass

    conn._serial = SerialStub()
    conn._connected = True
    conn._wait_for_rx = lambda _deadline: None
    with pytest.raises(RuntimeError, match="cfs response timeout"):
        conn._query_frame(0x01, 0x04, b"\x00", wait=True)


def test_cmd_rfid_write_rejects_empty_data(conn):
    conn._connected = True
    conn._serial = object()
    gcmd = DummyCmd({"SPOOL": 1, "DATA_HEX": ""})
    with pytest.raises(RuntimeError, match="DATA_HEX must not be empty"):
        conn.cmd_CFS_RFID_WRITE(gcmd)


def test_feed_and_rewind_commands_replace_old_ones(conn):
    commands = conn.gcode.commands
    assert "CFS_FEED" in commands
    assert "CFS_REWIND" in commands
    assert "CFS_RESET_ERROR" in commands
    assert "CFS_FEED_SPOOL" not in commands
    assert "CFS_REWIND_SPOOL" not in commands
    assert "CFS_SELECT_SPOOL" not in commands
    assert "CFS_GET_ACTIVE_SPOOL" not in commands


def test_new_cfs_commands_are_registered(conn):
    commands = conn.gcode.commands
    assert "CFS_ONLINE_CHECK" in commands
    assert "CFS_FILAMENT_STATUS" in commands
    assert "CFS_MEASURING_WHEEL" in commands
    assert "CFS_BUFFER_STATUS" in commands
    assert "CFS_SET_PRE_LOADING" in commands
    assert "CFS_SET_PRINT_MODE" in commands
    assert "CFS_MOVE_DISTANCE" in commands


def test_cmd_set_pre_loading_uses_slot_mask(conn):
    calls = []
    conn._connected = True
    conn._serial = object()

    def query(addr, fn, data, wait=True, timeout=None):
        calls.append((addr, fn, data, wait, timeout))
        return {
            "tx": b"\xf7",
            "rx": b"\xf7\x01\x03\x00\x0d\x01",
            "parsed": {"status": 0, "fn": fn, "data": b""},
        }

    conn._query_frame = query
    gcmd = DummyCmd({"SPOOL": 3, "ACTION": "RUN", "ADDR": 1})
    conn.cmd_CFS_SET_PRE_LOADING(gcmd)
    assert calls == [(1, 0x0D, b"\x04\x02", True, 45.0)]
    assert "cfs_pre_loading" in gcmd.messages[0]


def test_cmd_filament_status_formats_bitmask(conn):
    conn._connected = True
    conn._serial = object()
    conn._query_frame = lambda addr, fn, data, wait=True: {
        "tx": b"\xf7",
        "rx": b"\xf7\x01\x04\x00\x08\x05\x01",
        "parsed": {"status": 0, "fn": fn, "data": b"\x05"},
    }
    gcmd = DummyCmd({"ADDR": 1})
    conn.cmd_CFS_FILAMENT_STATUS(gcmd)
    assert "material_bitmask" in gcmd.messages[0]
    assert "'loaded_spools': '1,3'" in gcmd.messages[0]


def test_cmd_measuring_wheel_decodes_float(conn):
    conn._connected = True
    conn._serial = object()
    wheel = struct.pack(">f", -42.25)
    conn._query_frame = lambda addr, fn, data, wait=True: {
        "tx": b"\xf7",
        "rx": b"\xf7" + wheel,
        "parsed": {"status": 0, "fn": fn, "data": wheel},
    }
    gcmd = DummyCmd({"ADDR": 1})
    conn.cmd_CFS_MEASURING_WHEEL(gcmd)
    assert "distance=-42.25" in gcmd.messages[0]


def test_cmd_move_distance_payloads(conn):
    calls = []
    conn._connected = True
    conn._serial = object()

    def query(addr, fn, data, wait=True):
        calls.append((addr, fn, data, wait))
        return {
            "tx": b"\xf7",
            "rx": b"\xf7\x01\x03\x00\x31\x01",
            "parsed": {"status": 0, "fn": fn, "data": b""},
        }

    conn._query_frame = query
    conn.cmd_CFS_MOVE_DISTANCE(DummyCmd({"ADDR": 1, "DIST": 50}))
    conn.cmd_CFS_MOVE_DISTANCE(DummyCmd({"ADDR": 1, "DIST": 25, "SPOOL": 2}))
    assert calls[0] == (1, conn.move_distance_fn, b"\x00\x32", True)
    assert calls[1] == (1, conn.move_distance_fn, b"\x02\x00\x19", True)


def test_get_status_reports_per_spool_presence(conn):
    conn._cache_presence(0x0D)
    status = conn.get_status()
    assert status["mask"] == 0x0D
    assert status["loaded_spools"] == "1,3,4"
    assert status["spool1_detected"] is True
    assert status["spool2_detected"] is False
    assert status["spool3_detected"] is True
    assert status["spool4_detected"] is True


def test_get_status_unknown_before_first_read(conn):
    status = conn.get_status()
    assert status["mask"] is None
    assert status["spool1_detected"] is None


def test_presence_read_caches_mask_and_rejects_bad_status(conn):
    conn._connected = True
    conn._serial = object()
    conn._query_frame = lambda addr, fn, data, wait=True: {
        "tx": b"\xf7",
        "rx": b"",
        "parsed": {"status": 0, "fn": fn, "data": b"\x0f"},
    }
    assert conn._read_presence(1) == 0x0F
    assert conn.get_status()["spool4_detected"] is True
    conn._query_frame = lambda addr, fn, data, wait=True: {
        "tx": b"\xf7",
        "rx": b"",
        "parsed": {"status": 0x0C, "fn": fn, "data": b""},
    }
    try:
        conn._read_presence(1)
    except ValueError:
        pass
    else:
        raise AssertionError("bad presence reply was accepted")
    assert conn.get_status()["mask"] == 0x0F


def test_presence_refresh_respects_interval(conn):
    calls = []
    conn.presence_interval = 30.0
    conn._read_presence = lambda addr=None: calls.append(addr) or 0x01
    conn.reactor = type("R", (), {"monotonic": staticmethod(lambda: 100.0)})()
    conn._maybe_refresh_presence()
    conn._maybe_refresh_presence()
    assert len(calls) == 1
    conn.presence_interval = 0.0
    conn._presence_next = 0.0
    conn._maybe_refresh_presence()
    assert len(calls) == 1


def test_spool_sensors_report_filament_detected(conn):
    conn._cache_presence(0x0D)
    assert (
        conn.printer.objects["filament_switch_sensor cfs_spool3"].get_status()[
            "filament_detected"
        ]
        is True
    )
    assert (
        conn.printer.objects["filament_switch_sensor cfs_spool2"].get_status()[
            "filament_detected"
        ]
        is False
    )


def test_spool_sensors_answer_the_klipper_sensor_commands(conn):
    # [logic] Mainsail/Fluidd call these with SENSOR=<name> for every sensor object.
    mux = conn.printer.gcode.mux
    query = mux[("QUERY_FILAMENT_SENSOR", "SENSOR")]
    setter = mux[("SET_FILAMENT_SENSOR", "SENSOR")]
    assert sorted(query) == ["cfs_spool%d" % n for n in range(1, 5)]
    conn._cache_presence(0x04)
    cmd = DummyCmd({})
    query["cfs_spool3"](cmd)
    assert cmd.messages[-1] == "Filament Sensor cfs_spool3: filament detected"
    setter["cfs_spool3"](DummyCmd({"ENABLE": 0}))
    sensor = conn.printer.objects["filament_switch_sensor cfs_spool3"]
    assert sensor.get_status()["enabled"] is False
