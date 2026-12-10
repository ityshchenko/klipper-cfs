# Cutter and purge positions for the CFS macros.
#
# Values come from the [cfs_positions] section in printer.cfg. CFS_SAVE_POS changes them in
# memory and queues them with configfile.set. SAVE_CONFIG writes the queued values to printer.cfg
# and restarts Klipper. Run the teach and SAVE_CONFIG only after maintenance (frame, belts, skew).
POSITION_KEYS = (
    "precut_x",
    "precut_y",
    "cut_x",
    "cut_y",
    "prechute_x",
    "prechute_y",
    "chute_x",
    "chute_y",
)

POINT_PREFIX = {
    "PRECUT": "precut",
    "CUT": "cut",
    "PRECHUTE": "prechute",
    "CHUTE": "chute",
}


class CfsPositions:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.name = config.get_name()
        self.values = {}
        for key in POSITION_KEYS:
            self.values[key] = config.getfloat(key, None)
        self.configfile = self.printer.lookup_object("configfile")
        gcode = self.printer.lookup_object("gcode")
        gcode.register_command(
            "CFS_SAVE_POS",
            self.cmd_CFS_SAVE_POS,
            desc="Store a taught CFS point in memory (NAME=PRECUT|CUT|PRECHUTE|CHUTE X= Y=). Run SAVE_CONFIG to keep it.",
        )

    def get_status(self, eventtime=None):
        return dict(self.values)

    def cmd_CFS_SAVE_POS(self, gcmd):
        name = gcmd.get("NAME").upper()
        prefix = POINT_PREFIX.get(name)
        if prefix is None:
            raise gcmd.error(
                "CFS_SAVE_POS: NAME must be PRECUT, CUT, PRECHUTE or CHUTE"
            )
        x = gcmd.get_float("X")
        y = gcmd.get_float("Y")
        for axis, value in (("x", x), ("y", y)):
            key = "%s_%s" % (prefix, axis)
            self.values[key] = value
            self.configfile.set(self.name, key, "%.3f" % (value,))
        gcmd.respond_info(
            "CFS_SAVE_POS: %s saved at X %.3f Y %.3f. Run SAVE_CONFIG to write it to printer.cfg."
            % (name, x, y)
        )


def load_config(config):
    return CfsPositions(config)
