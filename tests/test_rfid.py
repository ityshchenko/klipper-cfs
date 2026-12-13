"""Spool tags (fn 0x02), the box remain byte (fn 0x03) and host-side remaining length.

[dump] frames: bench capture 2026-12-13 (dumps/capture-2026-12-13-bench-rfid/
frames_decoded.txt): slot 1 holds a Flipper-written tag, slots 2-4 have none.
"""

import json
import sys
import types

import pytest

serial_stub = types.ModuleType("serial")
serial_stub.Serial = object
serial_stub.SerialException = Exception
sys.modules.setdefault("serial", serial_stub)

from extras.creality_cfs import (  # noqa: E402
    CfsConnection,
    load_material_table,
    parse_rfid_reply,
    parse_tag,
)
from tests.capture_replay import CaptureSerial, hexb  # noqa: E402
from tests.test_structures import DummyCmd, DummyConfig  # noqa: E402

TAG = "AB1240000A21000030FFFF000082874308000000"
RFID_REQ = "f70104ff020f74"
REMAIN_REQ = "f70104ff030f61"
# 03:02:06 before the box scanned.
RFID_UNKNOWN = (
    RFID_REQ,
    "f7012b0002413a756e6b6e6f776e3b423a756e6b6e6f776e3b433a756e6b6e6f776e3b"
    "443a756e6b6e6f776e3b82",
)
# 03:03:07 slot 1 filament pulled out.
RFID_NONE = (
    RFID_REQ,
    "f701280002413a6e6f6e653b423a756e6b6e6f776e3b433a756e6b6e6f776e3b443a75"
    "6e6b6e6f776e3b32",
)
# 03:03:20 re-inserted, box reading during the self-load.
RFID_BUSY = (
    RFID_REQ,
    "f701280002413a627573793b423a756e6b6e6f776e3b433a756e6b6e6f776e3b443a75"
    "6e6b6e6f776e3bb5",
)
# 03:03:40 the tag.
RFID_TAG = (
    RFID_REQ,
    "f7014c0002413a414231323430303030413231303030303330464646463030303038"
    "323837343330383030303030303b423a756e6b6e6f776e3b433a756e6b6e6f776e3b"
    "443a756e6b6e6f776e3bdc",
)
REMAIN_AFTER_TAG = (REMAIN_REQ, "f7010700030f64646493")  # 03:07:28

MATERIALS = {
    "result": {
        "list": [
            {
                "base": {
                    "id": "00003",
                    "brand": "Generic",
                    "name": "Generic PETG",
                    "meterialType": "PETG",
                    "density": 1.24,
                    "minTemp": 220,
                    "maxTemp": 270,
                    "colors": ["#FFFFFF"],
                }
            },
            {"base": {"id": "06001", "name": "CR-PETG", "density": 1.23}},
            {"base": {}},
        ]
    }
}


class _Cfg(DummyConfig):
    def __init__(self, values):
        super().__init__()
        self.values = values

    def get(self, key, default=None):
        if key in self.values:
            return self.values[key]
        return super().get(key, default)


def _conn(tmp_path, **values):
    db = tmp_path / "material_database.json"
    db.write_text(json.dumps(MATERIALS))
    values.setdefault("material_database", str(db))
    values.setdefault("spool_file", str(tmp_path / "cfs_spools.json"))
    c = CfsConnection(_Cfg(values))
    c._connected = True
    return c


def test_parse_rfid_reply_per_slot():
    # [dump]
    data = hexb(RFID_TAG[1])[5:-1]
    assert parse_rfid_reply(data) == {
        1: TAG,
        2: "unknown",
        3: "unknown",
        4: "unknown",
    }
    assert parse_rfid_reply(b"A:none;") == {1: "none"}
    assert parse_rfid_reply(b"") == {}


def test_parse_tag_fields():
    # [dump] text; [inf] field widths; [user] yellow, 250 g.
    assert parse_tag(TAG) == {
        "date": "AB124",
        "vendor": "0000",
        "batch": "A2",
        "material_id": "00003",
        "color": "#FFFF00",
        "length_m": 82,
        "serial": "874308",
    }
    for bad in ("none", "busy", TAG[:-1], TAG[:24] + "00x2" + TAG[28:]):
        assert parse_tag(bad) is None


def test_material_table_keeps_only_used_fields(tmp_path):
    path = tmp_path / "db.json"
    path.write_text(json.dumps(MATERIALS))
    table = load_material_table(str(path))
    assert set(table) == {"00003", "06001"}
    assert table["00003"] == {
        "brand": "Generic",
        "name": "Generic PETG",
        "type": "PETG",
        "density": 1.24,
        "min_temp": 220,
        "max_temp": 270,
    }


def test_tag_read_fills_status_and_box_remain(tmp_path):
    # [dump] 02 0f with the tag, then 03 0f.
    conn = _conn(tmp_path)
    conn._serial = CaptureSerial(conn, [RFID_TAG, REMAIN_AFTER_TAG])
    assert conn._read_rfid() == [1, 2, 3, 4]
    assert conn._serial.done()
    st = conn.get_status()
    assert st["rfid"] == ["tag", "unknown", "unknown", "unknown"]
    assert st["spool_material"][0] == "Generic PETG"
    assert st["spool_type"][0] == "PETG"
    assert st["spool_color"][0] == "#FFFF00"
    assert st["spool_length_m"][0] == 82
    assert st["spool_remaining_m"][0] == 82.0
    assert st["spool_remaining_pct"][0] == 100.0
    assert st["spool_temp"][0] == [220, 270]
    assert st["box_remain"] == [15, 100, 100, 100]
    assert st["spool_material"][1:] == ["", "", ""]


def test_unchanged_reply_sends_no_remain_read(tmp_path):
    # [dump] the same 02 reply twice: the second sends nothing more.
    conn = _conn(tmp_path)
    conn._serial = CaptureSerial(conn, [RFID_UNKNOWN, REMAIN_AFTER_TAG, RFID_UNKNOWN])
    assert conn._read_rfid() == [1, 2, 3, 4]
    assert conn._read_rfid() == []
    assert conn._serial.done()


def test_heartbeat_reports_none_busy_then_the_tag(tmp_path):
    # [dump] the 02 replies seen while the user re-inserted slot 1; each
    # change is followed by a 03 read (the captured 0f 64 64 64 reply here).
    conn = _conn(tmp_path)
    conn._rfid_text = ["unknown"] * 4
    conn._serial = CaptureSerial(conn, [RFID_NONE, REMAIN_AFTER_TAG])
    conn._maybe_refresh_rfid()
    conn._serial = CaptureSerial(conn, [RFID_BUSY, REMAIN_AFTER_TAG])
    conn._rfid_next = 0.0
    conn._maybe_refresh_rfid()
    conn._serial = CaptureSerial(conn, [RFID_TAG, REMAIN_AFTER_TAG])
    conn._rfid_next = 0.0
    conn._maybe_refresh_rfid()
    assert conn._serial.done()
    msgs = conn.gcode.messages
    assert msgs[0] == "cfs: slot 1: none"
    assert len(msgs) == 2  # "busy" is not announced
    assert msgs[1].startswith("cfs: slot 1: Generic Generic PETG (PETG) #FFFF00")
    assert "82 m on the tag, 82.0 m left, 220-270 C" in msgs[1]


def test_usage_counts_against_the_tag_and_survives_a_restart(tmp_path):
    # [logic] host-side remaining length, saved to spool_file.
    conn = _conn(tmp_path)
    conn._serial = CaptureSerial(conn, [RFID_TAG, REMAIN_AFTER_TAG])
    conn._read_rfid()
    conn._wheel_slot = 1
    conn._note_wheel(0.0)
    conn._note_wheel(-2000.0)  # 2 m forward with wheel_mm_per_unit 1.0
    st = conn.get_status()
    assert st["spool_remaining_m"][0] == 80.0
    assert st["spool_remaining_pct"][0] == pytest.approx(97.6, abs=0.05)
    # Density from the material database (Generic PETG 1.24), not the config.
    assert st["usage_g"][0] == pytest.approx(
        2000 * 3.14159265 * 0.875**2 * 1.24 / 1000, abs=0.01
    )
    conn.cmd_CFS_USAGE(DummyCmd({}))
    saved = json.loads((tmp_path / "cfs_spools.json").read_text())
    assert saved["spools"][TAG]["used_m"] == 2.0
    again = _conn(tmp_path)
    again._serial = CaptureSerial(again, [RFID_TAG, REMAIN_AFTER_TAG])
    again._read_rfid()
    assert again.get_status()["spool_remaining_m"][0] == 80.0


def test_spool_set_remaining(tmp_path):
    # [logic]
    conn = _conn(tmp_path)
    conn._serial = CaptureSerial(conn, [RFID_TAG, REMAIN_AFTER_TAG])
    conn._read_rfid()
    cmd = DummyCmd({"SPOOL": 1, "REMAINING": 40.5})
    conn.cmd_CFS_SPOOL_SET(cmd)
    assert conn.get_status()["spool_remaining_m"][0] == 40.5
    assert "40.5 m left" in cmd.messages[-1]
    with pytest.raises(Exception, match="slot 2 has no tag read"):
        conn.cmd_CFS_SPOOL_SET(DummyCmd({"SPOOL": 2, "REMAINING": 1.0}))


def test_rfid_read_command_reports_all_slots(tmp_path):
    # [dump]
    conn = _conn(tmp_path)
    conn._serial = CaptureSerial(conn, [RFID_TAG, REMAIN_AFTER_TAG])
    cmd = DummyCmd({})
    conn.cmd_CFS_RFID_READ(cmd)
    lines = cmd.messages[-1].split("\n")
    assert lines[0].startswith("cfs slot 1: Generic Generic PETG (PETG) #FFFF00")
    assert lines[1:] == [
        "cfs slot 2: unknown",
        "cfs slot 3: unknown",
        "cfs slot 4: unknown",
    ]


def test_rfid_read_one_slot_uses_its_mask(tmp_path):
    # [dump] 02 01 at 03:07:28.
    conn = _conn(tmp_path)
    one = (
        "f70104ff02015e",
        "f7012e0002413a414231323430303030413231303030303330464646463030303038"
        "323837343330383030303030303b5d",
    )
    conn._serial = CaptureSerial(conn, [one, REMAIN_AFTER_TAG])
    cmd = DummyCmd({"SPOOL": 1})
    conn.cmd_CFS_RFID_READ(cmd)
    assert conn._serial.done()
    assert cmd.messages[-1].startswith("cfs slot 1: Generic")


def test_no_database_shows_the_material_id(tmp_path):
    # [logic] material_database missing (not a K1 or file moved).
    conn = _conn(tmp_path, material_database=str(tmp_path / "missing.json"))
    conn._serial = CaptureSerial(conn, [RFID_TAG, REMAIN_AFTER_TAG])
    conn._read_rfid()
    st = conn.get_status()
    assert st["spool_material"][0] == "id 00003"
    assert st["spool_temp"][0] is None


# Printer 2026-12-13 (debug dump on the K1 Max, after CFS_SET_PRE_LOADING ACTION=RUN):
# 0D <mask> 02 is answered when the box has turned the spool, 16.4-19.2 s later.
SCAN_SLOT1 = ("f70105ff0d0102b6", "f70103000d9e")  # 03:58:00.373 -> 03:58:18.440
SCAN_SLOT2 = ("f70105ff0d020289", "f70103000d9e")  # 03:57:00.567 -> 03:57:17.010
PRESENCE_ALL = ("f70104ff0800db", "f7010400080fdd")  # 03:57:19 0f
RFID_SLOT1 = (
    "f70104ff02015e",
    "f7012e0002413a414231323430303030413231303030303330464646463030303038"
    "323837343330383030303030303b5d",
)
# 03:58:20 after all four scans.
REMAIN_ALL = (REMAIN_REQ, "f70107000312053d3f93")


def test_scan_one_slot_turns_it_then_reads_the_tag(tmp_path):
    # [dump] request bytes as sent on the printer; the 02 01 reply from the bench.
    conn = _conn(tmp_path)
    conn._serial = CaptureSerial(conn, [SCAN_SLOT1, RFID_SLOT1, REMAIN_ALL])
    cmd = DummyCmd({"SPOOL": 1})
    conn.cmd_CFS_RFID_SCAN(cmd)
    assert conn._serial.done()
    assert cmd.messages[-1].startswith(
        "cfs slot 1: Generic Generic PETG (PETG) #FFFF00"
    )
    assert conn.get_status()["box_remain"] == [18, 5, 61, 63]
    assert conn._wheel_slot == 1


def test_scan_uses_the_long_timeout(tmp_path):
    # [logic] the box answers after up to 19.2 s; the default 3 s would time out.
    conn = _conn(tmp_path)
    seen = []
    real = conn._query_frame

    def spy(addr, fn, data=b"", wait=True, timeout=None, status=0xFF):
        seen.append((fn, timeout))
        return real(addr, fn, data, wait, timeout, status)

    conn._query_frame = spy
    conn._serial = CaptureSerial(conn, [SCAN_SLOT1, RFID_SLOT1, REMAIN_ALL])
    conn.cmd_CFS_RFID_SCAN(DummyCmd({"SPOOL": 1}))
    assert seen[0] == (0x0D, 40.0)


def test_scan_all_reads_presence_and_scans_each_present_slot(tmp_path):
    # [dump] presence 0f; per slot 0D <mask> 02 then 02 <mask>.
    conn = _conn(tmp_path)
    script = [PRESENCE_ALL]
    for slot in range(1, 5):
        bit = 1 << (slot - 1)
        req = conn._build_frame(1, 0xFF, 0x0D, bytes([bit, 2])).hex()
        script.append((req, "f70103000d9e"))
        rreq = conn._build_frame(1, 0xFF, 0x02, bytes([bit])).hex()
        text = ("%s:none;" % "ABCD"[slot - 1]).encode()
        script.append((rreq, conn._build_frame(1, 0, 0x02, text).hex()))
        script.append(REMAIN_ALL)
    conn._serial = CaptureSerial(conn, script)
    cmd = DummyCmd({})
    conn.cmd_CFS_RFID_SCAN(cmd)
    assert conn._serial.done()
    assert cmd.messages == ["cfs slot %d: none" % s for s in range(1, 5)]
    assert SCAN_SLOT2[0] == script[4][0]  # slot 2 frame matches the printer's


def test_scan_counts_the_wheel_for_the_scanned_slot(tmp_path):
    # [logic] with a wheel baseline: 0E before (previous slot) and after the scan.
    conn = _conn(tmp_path)
    conn._wheel_raw = 0.0
    conn._wheel_slot = 4
    wheel = lambda v: (  # noqa: E731
        "f70104ff0e01a2",
        conn._build_frame(1, 0, 0x0E, __import__("struct").pack(">f", v)).hex(),
    )
    conn._serial = CaptureSerial(
        conn, [wheel(-5.0), SCAN_SLOT1, wheel(-5.0 + 11.68), RFID_SLOT1, REMAIN_ALL]
    )
    conn.cmd_CFS_RFID_SCAN(DummyCmd({"SPOOL": 1}))
    assert conn._serial.done()
    usage = conn.get_status()["usage_mm"]
    assert usage[3] == pytest.approx(5.0)
    assert usage[0] == pytest.approx(-11.7, abs=0.05)
    assert conn.get_status()["usage_unassigned_mm"] == 0.0


@pytest.mark.parametrize(
    "enabled,box_state,print_state,expect",
    [
        (0, 0, "standby", False),
        (1, 0, "standby", True),
        (1, 1, "standby", False),
        (1, 0, "printing", False),
    ],
)
def test_startup_scan_macro_is_opt_in(
    tmp_path, enabled, box_state, print_state, expect
):
    # [logic] _CFS_RFID_SCAN_START (config/cfs_macros.cfg), 20 s after start.
    pytest.importorskip("jinja2")
    from tests.macro_runner import MacroRunner

    conn = _conn(tmp_path)
    conn._box_state = box_state
    called = []
    conn.gcode.commands["CFS_RFID_SCAN"] = (lambda gcmd: called.append(1), "")
    r = MacroRunner(conn, status={"print_stats": {"state": print_state}})
    r.variables["CFS_RFID_PARAMS"]["scan_on_start"] = enabled
    assert "_CFS_RFID_SCAN_START" in r.scheduled
    r.run_delayed("_CFS_RFID_SCAN_START")
    assert bool(called) is expect
