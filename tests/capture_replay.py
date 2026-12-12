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
