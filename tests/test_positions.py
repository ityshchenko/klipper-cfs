import sys
import types

# Stub the serial module before any driver import, as in the other test files.
sys.modules.setdefault("serial", types.ModuleType("serial"))

from extras import cfs_positions  # noqa: E402


class FakeConfig:
    def __init__(self, printer, values=None):
        self._printer = printer
        self._values = values or {}

    def get_printer(self):
        return self._printer

    def get_name(self):
        return "cfs_positions"

    def getfloat(self, option, default=None):
        value = self._values.get(option)
        return default if value is None else float(value)


class FakeConfigfile:
    def __init__(self):
        self.sets = []

    def set(self, section, option, value):
        self.sets.append((section, option, value))


class FakeGcode:
    def __init__(self):
        self.commands = {}

    def register_command(self, name, func, desc=None):
        self.commands[name] = func


class FakePrinter:
    def __init__(self):
        self.objects = {"gcode": FakeGcode(), "configfile": FakeConfigfile()}

    def lookup_object(self, name):
        return self.objects[name]


class FakeGcmd:
    def __init__(self, params):
        self.params = params
        self.info = []

    def get(self, name):
        return self.params[name]

    def get_float(self, name):
        return float(self.params[name])

    def respond_info(self, msg):
        self.info.append(msg)

    def error(self, msg):
        return ValueError(msg)


def make(values=None):
    printer = FakePrinter()
    obj = cfs_positions.load_config(FakeConfig(printer, values))
    return printer, obj


def test_loads_saved_values_and_none_when_missing():
    _, obj = make({"precut_x": "186.5", "precut_y": "230"})
    status = obj.get_status()
    assert status["precut_x"] == 186.5
    assert status["precut_y"] == 230.0
    assert status["cut_x"] is None


def test_save_pos_updates_memory_and_queues_config():
    printer, obj = make()
    gcmd = FakeGcmd({"NAME": "cut", "X": "186.5", "Y": "241.25"})
    obj.cmd_CFS_SAVE_POS(gcmd)
    assert obj.get_status()["cut_x"] == 186.5
    assert obj.get_status()["cut_y"] == 241.25
    assert printer.objects["configfile"].sets == [
        ("cfs_positions", "cut_x", "186.500"),
        ("cfs_positions", "cut_y", "241.250"),
    ]
    assert "SAVE_CONFIG" in gcmd.info[0]


def test_save_pos_rejects_unknown_name():
    printer, obj = make()
    try:
        obj.cmd_CFS_SAVE_POS(FakeGcmd({"NAME": "NOZZLE", "X": "1", "Y": "2"}))
    except ValueError as exc:
        assert "NAME must be" in str(exc)
    else:
        raise AssertionError("unknown NAME was accepted")
    assert printer.objects["configfile"].sets == []


def test_command_is_registered():
    printer, _ = make()
    assert "CFS_SAVE_POS" in printer.objects["gcode"].commands
