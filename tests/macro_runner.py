"""Run config/*.cfg gcode macros against the real driver, without Klipper.

It follows Klipper's gcode_macro behaviour where the macros depend on it:
- the template is rendered in full before any line runs (an
  action_raise_error in the template stops the whole script);
- the macro's variable_* values are visible as plain names and through
  printer["gcode_macro NAME"];
- extended parameters are split with shlex, as klippy/gcode.py does, and
  SET_GCODE_VARIABLE evaluates VALUE with ast.literal_eval;
- [delayed_gcode] templates run only when the test calls run_delayed(), and
  UPDATE_DELAYED_GCODE only records the request.

Driver commands (CFS_FEED, CFS_REWIND, ...) go to a real CfsConnection, so a
CaptureSerial can compare the frames with a dump. Other commands (G1, M400,
SAVE_GCODE_STATE, ...) are recorded in `other`.
"""

import ast
import configparser
import glob
import os
import re
import shlex

import jinja2

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CFG_GLOB = os.path.join(ROOT, "config", "*.cfg")
TRADITIONAL = re.compile(r"^[A-Z][0-9]+(\.[0-9]+)?$")
# Same pattern as klippy/gcode.py extended_r.
EXTENDED_R = re.compile(
    r"^\s*(?:N[0-9]+\s*)?"
    r"(?P<cmd>[a-zA-Z_][a-zA-Z0-9_]+)(?:\s+|$)"
    r"(?P<args>[^#*;]*?)"
    r"\s*(?:[#*;].*)?$"
)


class MacroError(RuntimeError):
    pass


class GCmd:
    """Klipper-like gcmd: string params converted on read."""

    def __init__(self, params):
        self.params = params
        self.messages = []

    def get(self, name, default=None):
        return self.params.get(name, default)

    def _number(self, name, default, conv, minval=None, maxval=None, above=None):
        raw = self.params.get(name)
        if raw is None:
            if default is None:
                raise MacroError("missing %s" % name)
            return default
        val = conv(raw)
        if minval is not None and val < minval:
            raise MacroError("%s below min" % name)
        if maxval is not None and val > maxval:
            raise MacroError("%s above max" % name)
        if above is not None and val <= above:
            raise MacroError("%s not above %s" % (name, above))
        return val

    def get_int(self, name, default=None, minval=None, maxval=None):
        return self._number(name, default, int, minval, maxval)

    def get_float(self, name, default=None, minval=None, maxval=None, above=None):
        return self._number(name, default, float, minval, maxval, above)

    def respond_info(self, msg):
        self.messages.append(msg)

    def error(self, msg):
        return MacroError(msg)

    def get_raw_command_parameters(self):
        return " ".join("%s=%s" % kv for kv in self.params.items())


class _Printer:
    """The `printer` object seen by templates."""

    def __init__(self, runner):
        self._runner = runner

    def __getitem__(self, name):
        return self._runner.status(name)

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        return self._runner.status(name)

    def __contains__(self, name):
        # Klipper's GetStatusWrapper: True when the printer object exists.
        return self._runner.has(name)


def cutter_lever(runner, after=("RELEASED",)):
    """cfs_cut like the real lever: PRESSED while the last Y move went to CUT, otherwise the
    states in `after`, one per read (the last one repeats)."""
    seq = list(after)

    def read():
        cut_y = runner.status("cfs_positions").get("cut_y")
        for line in reversed(runner.other):
            m = re.match(r"G1\b.*\bY(-?[0-9.]+)", line)
            if m:
                if cut_y is not None and abs(float(m.group(1)) - float(cut_y)) < 1e-6:
                    return {"state": "PRESSED"}
                break
        return {"state": seq.pop(0) if len(seq) > 1 else seq[0]}

    runner.extra_status["gcode_button cfs_cut"] = read


class _MacroObject:
    def __init__(self, runner, name):
        self.runner = runner
        self.name = name

    def get_status(self, eventtime):
        return self.runner.variables[self.name]


class MacroRunner:
    def __init__(self, conn, status=None, extra_paths=()):
        self.conn = conn
        self.extra_status = dict(status or {})
        self.env = jinja2.Environment(
            "{%", "%}", "{", "}", extensions=["jinja2.ext.do"]
        )
        self.macros = {}
        self.variables = {}
        self.delayed = {}
        self.scheduled = {}
        self.other = []
        self.messages = []
        self.extra_paths = tuple(extra_paths)
        # CFS_CHANGE_SPOOL is a driver command that runs _CFS_CHANGE_SETUP and then
        # _CFS_CHANGE_STEP until the stage is empty. Tests step the stages by hand, so by default
        # it runs only the setup; set run_change = True to run the driver command itself.
        self.run_change = False
        conn.gcode.run_script_from_command = self._run_script
        conn.gcode.respond_raw = self.messages.append
        self._load()
        # The driver reads macro variables as Klipper objects (gcode_macro get_status).
        for name in self.variables:
            conn.printer.objects["gcode_macro " + name] = _MacroObject(self, name)

    def _load(self):
        for path in sorted(glob.glob(CFG_GLOB)) + list(self.extra_paths):
            parser = configparser.RawConfigParser(
                strict=False, inline_comment_prefixes=(";", "#")
            )
            with open(path) as f:
                parser.read_string(f.read(), path)
            for section in parser.sections():
                if section.startswith("gcode_macro "):
                    name = section.split(None, 1)[1].upper()
                    self.macros[name] = self.env.from_string(
                        parser.get(section, "gcode")
                    )
                    self.variables[name] = {
                        key[len("variable_") :]: ast.literal_eval(value)
                        for key, value in parser.items(section)
                        if key.startswith("variable_")
                    }
                elif section.startswith("delayed_gcode "):
                    name = section.split(None, 1)[1]
                    self.delayed[name] = self.env.from_string(
                        parser.get(section, "gcode")
                    )
                    # Klipper schedules it at startup when initial_duration > 0.
                    initial = parser.getfloat(section, "initial_duration", fallback=0.0)
                    if initial > 0:
                        self.scheduled[name] = initial

    def has(self, name):
        if name.startswith("gcode_macro "):
            return name.split(None, 1)[1].upper() in self.variables
        return (
            name in self.extra_status
            or name in self.conn.printer.objects
            or name == "creality_cfs"
        )

    def status(self, name):
        if name.startswith("gcode_macro "):
            return dict(self.variables[name.split(None, 1)[1].upper()])
        if name in self.extra_status:
            value = self.extra_status[name]
            return value() if callable(value) else value
        obj = self.conn.printer.objects.get(name)
        if obj is None and name == "creality_cfs":
            obj = self.conn
        if obj is None:
            raise MacroError("no printer object %r" % name)
        return obj.get_status(self.conn.reactor.monotonic())

    def _context(self, params=None, variables=None):
        def respond(msg):
            self.messages.append(msg)
            return ""

        def raise_error(msg):
            raise MacroError(msg)

        ctx = dict(variables or {})
        ctx.update(
            {
                "printer": _Printer(self),
                "params": params or {},
                "rawparams": " ".join("%s=%s" % kv for kv in (params or {}).items()),
                "action_respond_info": respond,
                "action_raise_error": raise_error,
            }
        )
        return ctx

    # --- running -----------------------------------------------------------

    def run(self, line):
        """Run one gcode line, as typed in the console."""
        self._run_line(line)

    def run_delayed(self, name):
        """Fire [delayed_gcode name] once, if it is scheduled."""
        if not self.scheduled.pop(name, 0):
            return False
        self._run_script(self.delayed[name].render(self._context()))
        return True

    def _run_script(self, script):
        for line in script.split("\n"):
            line = line.strip()
            if line and not line.startswith(("#", ";")):
                self._run_line(line)

    def _run_line(self, line):
        m = EXTENDED_R.match(line)
        cmd = m.group("cmd").upper() if m else line.split()[0].upper()
        if cmd == "CFS_CHANGE_SPOOL" and not self.run_change:
            line = "_CFS_CHANGE_SETUP" + line[len(cmd) :]
            m = EXTENDED_R.match(line)
            cmd = "_CFS_CHANGE_SETUP"
        if (
            cmd in self.macros
            or cmd in ("SET_GCODE_VARIABLE", "UPDATE_DELAYED_GCODE")
            or cmd in self.conn.gcode.commands
        ):
            params = {}
            for arg in shlex.split(m.group("args")):
                if TRADITIONAL.match(cmd) and "=" not in arg:
                    # klippy/gcode.py: G/M codes take letter-value words (M106 P1 S51).
                    params[arg[0].upper()] = arg[1:]
                    continue
                key, _, value = arg.partition("=")
                params[key.upper()] = value
        else:
            self.other.append(line)
            return
        if cmd in self.macros:
            script = self.macros[cmd].render(self._context(params, self.variables[cmd]))
            self._run_script(script)
        elif cmd == "SET_GCODE_VARIABLE":
            macro = params["MACRO"].upper()
            var = params["VARIABLE"].lower()
            if var not in self.variables[macro]:
                raise MacroError("unknown variable %s.%s" % (macro, var))
            self.variables[macro][var] = ast.literal_eval(params["VALUE"])
        elif cmd == "UPDATE_DELAYED_GCODE":
            self.scheduled[params["ID"]] = float(params["DURATION"])
        else:
            gcmd = GCmd(params)
            func, _ = self.conn.gcode.commands[cmd]
            try:
                func(gcmd)
            finally:
                self.messages.extend(gcmd.messages)
