"""Replay helpers: a mock serial that checks each frame the driver writes
against a captured request and answers with the captured reply.

Frames are copied from dumps/*/frames_decoded.txt. Each script entry is
(request_hex, reply_hex or None).
"""


def hexb(text):
    return bytes.fromhex(text.replace(" ", ""))


class CaptureSerial:
    def __init__(self, conn, script, on_write=None):
        self.conn = conn
        self.script = [(hexb(req), hexb(rep) if rep else None) for req, rep in script]
        self.writes = []
        self.on_write = on_write

    def write(self, data):
        data = bytes(data)
        index = len(self.writes)
        self.writes.append(data)
        assert index < len(self.script), "unexpected extra frame %s" % data.hex()
        expected, reply = self.script[index]
        assert data == expected, "frame %d: sent %s, capture has %s" % (
            index,
            data.hex(),
            expected.hex(),
        )
        if reply is not None:
            self.conn._rx_queue.put((0.0, reply))
        if self.on_write is not None:
            self.on_write(data)

    def flush(self):
        pass

    def done(self):
        return len(self.writes) == len(self.script)


class FakeSensor:
    """filament_switch_sensor stand-in. `detected` is set by the test."""

    def __init__(self):
        self.detected = False

    def get_status(self, eventtime=None):
        return {"filament_detected": self.detected, "enabled": True}


# Cube capture 2026-12-08, slot 4 (mask 08) load that the stock host ended
# at 21:34:39.892 with sub 06 alone, 0.56 s after the last poll.
SLOT4_LOAD = [
    ("f70106ff10080000f9", "f701040010000f"),  # 21:34:24 start
    ("f70106ff10080400ad", "f701030010cd"),  # 21:34:28 sub 04
    ("f70106ff10080500b8", "f701070010c44083c092"),  # 21:34:29 -770.06
    ("f70106ff10080500b8", "f701070010c48651ccd6"),  # 21:34:31 -1074.56
    ("f70106ff10080500b8", "f701070010c4aee2a0b7"),  # 21:34:33 -1399.08
    ("f70106ff10080500b8", "f701070010c4d77f370e"),  # 21:34:35 -1723.98
    ("f70106ff10080500b8", "f701070010c4ff18ba28"),  # 21:34:37 -2040.77
    ("f70106ff10080500b8", "f701070010c5132a442d"),  # 21:34:39 -2354.64
    ("f70106ff1008060087", "f701030010cd"),  # 21:34:39.892 sub 06
]
# Right after that load: buffer read, then PRINT mode for slot 4.
SLOT4_AFTER_LOAD = [
    ("f70103ff0571", "f7010400050019"),  # 21:34:47 buffer 00
    ("f70105ff0408003f", "f701030004a1"),  # 21:34:47 04 08 00
]
# Cube capture 21:36:56 to 21:37:14: IDLE, then rewind slot 4. The OP 1
# reply has status 0x19.
SLOT4_REWIND = [
    ("f70105ff04000190", "f701030004a1"),
    ("f70105ff1108005d", "f701030011ca"),
    ("f70105ff1108015a", "f70103191120"),
]
IDLE = [("f70105ff04000190", "f701030004a1")]
# Stock startup 21:25:18: pre-loading OPEN, all slots.
PRELOAD_OPEN_ALL = [("f70105ff0d0f0169", "f70103000d9e")]
# Spool 1 capture 2026-12-08 20:48:45 to 20:49:16: IDLE, rewind slot 1 OP 0
# and OP 1, all status 00.
SLOT1_REWIND = [
    ("f70105ff04000190", "f701030004a1"),
    ("f70105ff110100e0", "f701030011ca"),
    ("f70105ff110101e7", "f701030011ca"),
]
# Cube capture 21:34:47.320: PRINT mode for slot 4 after the load.
SLOT4_PRINT_MODE = [("f70105ff0408003f", "f701030004a1")]
# Feed capture 2026-12-10 02:19:53-02:20:20: after a CFS power reset the box
# no longer answers A2 at 01. It answers the A1 broadcast from FE with its UID
# (535 ms later), takes address 01 from the stock A0 frame, then answers A2.
BOX_UID = "5c5130031491b0154c303933"
A2_MISS = [("f7010300a2da", None)]
A2_OK = [("f7010300a2da", "f7011100a201005c5130031491b0154c303933fd")]
A1_UNANSWERED = [("f7fe0500a1fefef8", None)]
READDRESS = [
    ("f7fe0500a1fefef8", "f7fe1100a101005c5130031491b0154c30393325"),
    (
        "f7fe1000a0015c5130031491b0154c303933c1",
        "f7011100a001005c5130031491b0154c30393390",
    ),
]
# Power cycle 2, 2026-12-10 17:36:29: CFS-only power loss. The box answers A1
# and A0 with state byte 01 (red LEDs) and then answers no function request.
READDRESS_STATE_01 = [
    ("f7fe0500a1fefef8", "f7fe1100a101015c5130031491b0154c303933b1"),
    (
        "f7fe1000a0015c5130031491b0154c303933c1",
        "f7011100a001015c5130031491b0154c30393304",
    ),
]
A2_OK_STATE_01 = [("f7010300a2da", "f7011100a201015c5130031491b0154c30393369")]


# Cut-purge-change capture 2026-12-10 03:19:28-03:19:44: slot 2 load from a cut
# tip. The sixth poll replies 0x0C (EXTRUDE_ERR8) and the driver stops with
# sub 04 then sub 06. The extruder sensor read True at 03:19:46.9, about 2.5 s
# after the stop.
ERR8_SLOT2_LOAD = [
    ("f70106ff100200007e", "f701040010000f"),  # 03:19:28 start
    ("f70106ff100204002a", "f701030010cd"),  # sub 04
    ("f70106ff100205003f", "f701070010c41f024ff6"),  # -636.04
    ("f70106ff100205003f", "f701070010c476fb6263"),  # -987.93
    ("f70106ff100205003f", "f701070010c4a717e211"),  # -1336.75
    ("f70106ff100205003f", "f701070010c4d2e2c00d"),  # -1687.09
    ("f70106ff100205003f", "f701070010c4fe3c2949"),  # -2033.88
    ("f70106ff100205003f", "f701070c10c50bc7428d"),  # 03:19:44.203 0x0C -2236.45
    ("f70106ff100204002a", None),  # 03:19:44.412 sub 04 (no reply wait)
    ("f70106ff1002060000", None),  # 03:19:44.412 sub 06
]
# Cube capture 2026-12-08 21:38:38-21:38:51, slot 2: the stock retry after
# 0x0C. IDLE, rewind op 01 (reply 0.8 s later), a new feed start and polls;
# the third poll of the retry replies 0x0C again.
ERR8_SLOT2_RETRY = [
    ("f70105ff04000190", "f701030004a1"),  # 21:38:38.745 IDLE 04 00 01
    ("f70105ff110201d8", "f701030011ca"),  # 21:38:38.781 rewind 11 02 01
    ("f70106ff100200007e", "f701040010000f"),  # 21:38:39.655 start
    ("f70106ff100204002a", "f701030010cd"),  # sub 04
    ("f70106ff100205003f", "f701070010c497f27710"),  # -1215.58
    ("f70106ff100205003f", "f701070010c4bd64af4d"),  # -1515.15
    ("f70106ff100205003f", "f701070010c4df769482"),  # -1787.71
]
ERR8_SLOT2_RETRY_0C = ("f70106ff100205003f", "f701070c10c4df1c5c68")  # 21:38:51
# debug_dump 2026-12-12 21:25:39-21:26:36, slot 2, first load of a real change
# (head at PRECHUTE, nozzle 200 C). 0x0C at 16.2 s after 1400 units with no
# sensor, 8 s wait, then IDLE, rewind op 01 (reply 18.3 s later) and the retry.
ERR8_SLOT2_LOAD_1212 = [
    ("f70106ff100200007e", "f701040010000f"),  # 21:25:39.668 start
    ("f70106ff100204002a", "f701030010cd"),  # sub 04
    ("f70106ff100205003f", "f70107001044cdcced62"),  # 1646.40
    ("f70106ff100205003f", "f70107001044a1d8e566"),  # 1294.78
    ("f70106ff100205003f", "f701070010446b8c66b4"),  # 942.19
    ("f70106ff100205003f", "f7010700104413fcde01"),  # 591.95
    ("f70106ff100205003f", "f701070010437642dae3"),  # 246.26
    ("f70106ff100205003f", "f701070c104235ae4e7f"),  # 21:25:55.841 0x0C 45.42
    ("f70106ff100204002a", None),
    ("f70106ff1002060000", None),
    ("f70105ff04000190", "f701030004a1"),  # 21:26:04.120 IDLE
    ("f70105ff110201d8", "f701030011ca"),  # rewind 11 02 01, reply 21:26:22.664
    ("f70106ff100200007e", "f701040010000f"),  # 21:26:22.670 start
    ("f70106ff100204002a", "f701030010cd"),
    ("f70106ff100205003f", "f70107001044cd7595ff"),  # 1643.67
    ("f70106ff100205003f", "f70107001044a1759df8"),  # 1291.68
    ("f70106ff100205003f", "f701070010446b8fa1d0"),  # 942.24
    ("f70106ff100205003f", "f7010700104414e703ca"),  # 595.61
    ("f70106ff100205003f", "f70107001043732b085b"),  # 21:26:36.702 243.17
]
# fn 0x0A box info (temperature, humidity). Request f70103ff0a5c, no data.
BOX_INFO_REQ = "f70103ff0a5c"
# Cube capture 2026-12-08 21:48:26.982: 1a 1c 00 02, status 00 (26 C, 28 %).
BOX_INFO_OK = [(BOX_INFO_REQ, "f70107000a1a1c000263")]
# debug_dump 2026-12-12 22:08:41: 1a 1c 00 04, status 0x0C after the failed load;
# the box screen showed 26 C and 28 % (user).
BOX_INFO_ERR8 = [(BOX_INFO_REQ, "f701070c0a1a1c00049a")]
# Cube capture 21:39:11.060: status 0x30, data 00 02 00 00 (not temperature).
BOX_INFO_30 = [(BOX_INFO_REQ, "f70107300a00020000bd")]
