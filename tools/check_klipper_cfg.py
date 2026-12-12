#!/usr/bin/env python3
"""Static check of Klipper config files (default: config/*.cfg and config/k1max/ except printer.cfg).

Usage: python3 tools/check_klipper_cfg.py [FILE.cfg ...]

The rules follow how Klipper reads a config:
- RawConfigParser with inline '#' and ';' comments (klippy/configfile.py).
- Every [include X] target exists next to the including file.
- Option values are not hex literals: Klipper's getint() rejects them.
- No Jinja {# #} comments: Klipper strips '#' comments before Jinja sees the
  template (lesson from tomaspakosta/k1c-cfs-klipper).
- With jinja2 installed, every gcode / press_gcode / release_gcode template
  compiles with Klipper's delimiters ("{%", "%}", "{", "}").
- Every CFS_* command a template calls is registered by extras/*.py or is a
  gcode_macro.

Stdlib only (jinja2 optional), Python 3.8+. Exit code 1 on any finding.
"""

import configparser
import glob
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_GLOB = os.path.join(ROOT, "config", "*.cfg")
# K1 Max files for review (config/k1max/). Its printer.cfg includes files that live only on the
# printer, so it is not checked by default.
EXTRA_DEFAULTS = tuple(
    os.path.join(ROOT, "config", "k1max", name)
    for name in ("gcode_macro.cfg", "marlin_compat.cfg", "quiet_mode.cfg")
)
EXTRAS_GLOB = os.path.join(ROOT, "extras", "*.py")
TEMPLATE_KEYS = ("gcode", "press_gcode", "release_gcode")
HEX_VALUE = re.compile(r"^\s*0[xX][0-9a-fA-F]+\s*$")
CFS_CALL = re.compile(r"\s*(_?CFS_[A-Z0-9_]+)\b")
REGISTER = re.compile(r"register_command\(\s*[\"']([A-Z0-9_]+)[\"']")


def parse(path):
    """Parse one file the way Klipper does. Raises configparser.Error."""
    parser = configparser.RawConfigParser(
        strict=False, inline_comment_prefixes=(";", "#")
    )
    with open(path) as f:
        parser.read_string(f.read(), path)
    return parser


def gcode_sections(paths):
    """Yield (path, section, template) for every gcode template."""
    for path in paths:
        parser = parse(path)
        for section in parser.sections():
            for key in TEMPLATE_KEYS:
                if parser.has_option(section, key):
                    yield path, section, parser.get(section, key)


def macro_names(paths):
    names = set()
    for path in paths:
        for section in parse(path).sections():
            if section.startswith("gcode_macro "):
                names.add(section.split(None, 1)[1].upper())
    return names


def registered_commands(extras_glob=EXTRAS_GLOB):
    """Commands registered with gcode.register_command("NAME", ...) in extras/."""
    names = set()
    for path in glob.glob(extras_glob):
        with open(path) as f:
            names.update(REGISTER.findall(f.read()))
    return names


def check(paths, extras_glob=EXTRAS_GLOB):
    """Return a list of findings (strings). Empty means the files pass."""
    findings = []
    parsed = []
    for path in paths:
        name = os.path.basename(path)
        with open(path) as f:
            text = f.read()
        if "{#" in text:
            findings.append("%s: Jinja comment '{#' (Klipper strips '#' first)" % name)
        try:
            parser = parse(path)
        except configparser.Error as e:
            findings.append("%s: parse error: %s" % (name, e))
            continue
        parsed.append(path)
        for section in parser.sections():
            if section.startswith("include "):
                target = section.split(None, 1)[1].strip()
                pattern = os.path.join(os.path.dirname(path), target)
                if not glob.glob(pattern):
                    findings.append("%s: [include %s] not found" % (name, target))
            for key, value in parser.items(section):
                if key in TEMPLATE_KEYS:
                    continue
                if HEX_VALUE.match(value):
                    findings.append(
                        "%s [%s] %s: hex value %s (getint needs decimal)"
                        % (name, section, key, value.strip())
                    )

    known = registered_commands(extras_glob) | macro_names(parsed)
    for path, section, gcode in gcode_sections(parsed):
        for line in gcode.splitlines():
            m = CFS_CALL.match(line)
            if m and m.group(1) not in known:
                findings.append(
                    "%s [%s]: unknown command %s"
                    % (os.path.basename(path), section, m.group(1))
                )

    try:
        import jinja2
    except ImportError:
        sys.stderr.write("jinja2 not installed: templates not compiled\n")
    else:
        env = jinja2.Environment("{%", "%}", "{", "}", extensions=["jinja2.ext.do"])
        for path, section, gcode in gcode_sections(parsed):
            try:
                env.from_string(gcode)
            except jinja2.TemplateSyntaxError as e:
                findings.append(
                    "%s [%s]: template error: %s" % (os.path.basename(path), section, e)
                )
    return findings


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    paths = sorted(
        argv
        or glob.glob(DEFAULT_GLOB) + [p for p in EXTRA_DEFAULTS if os.path.exists(p)]
    )
    if not paths:
        sys.stderr.write("no config files found\n")
        return 1
    findings = check(paths)
    for line in findings:
        print(line)
    print("%d file(s) checked, %d finding(s)" % (len(paths), len(findings)))
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
