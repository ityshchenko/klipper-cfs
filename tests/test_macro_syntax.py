"""Static checks on config/*.cfg. The macros are never run here.

- Each file parses the way Klipper reads it (RawConfigParser, inline # and ;).
- No Jinja {# #} comments: Klipper strips '#' comments before Jinja sees the
  template, which breaks them (lesson from tomaspakosta/k1c-cfs-klipper).
- Every CFS_* command a macro calls exists as a driver command, a
  cfs_positions command, or a macro.
- With jinja2 installed, every gcode template compiles.
"""
import configparser
import glob
import os
import re
import sys
import types

import pytest

serial_stub = types.ModuleType('serial')
serial_stub.Serial = object
serial_stub.SerialException = Exception
sys.modules.setdefault('serial', serial_stub)

from extras.creality_cfs import CfsConnection  # noqa: E402
from tests.test_structures import DummyConfig  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CFG_FILES = sorted(glob.glob(os.path.join(ROOT, 'config', '*.cfg')))
# Registered by extras/cfs_positions.py.
POSITIONS_COMMANDS = {'CFS_SAVE_POS'}


def _parse(path):
    parser = configparser.RawConfigParser(
        strict=False, inline_comment_prefixes=(';', '#'))
    with open(path) as f:
        parser.read_string(f.read(), path)
    return parser


def _gcode_sections():
    for path in CFG_FILES:
        parser = _parse(path)
        for section in parser.sections():
            if parser.has_option(section, 'gcode'):
                yield path, section, parser.get(section, 'gcode')
            for key in ('press_gcode', 'release_gcode'):
                if parser.has_option(section, key):
                    yield path, section, parser.get(section, key)


def _macro_names():
    names = set()
    for path in CFG_FILES:
        for section in _parse(path).sections():
            if section.startswith('gcode_macro '):
                names.add(section.split(None, 1)[1].upper())
    return names


def test_config_files_parse():
    assert CFG_FILES
    for path in CFG_FILES:
        _parse(path)


def test_no_jinja_comments():
    for path in CFG_FILES:
        with open(path) as f:
            assert '{#' not in f.read(), path


def test_cfs_commands_used_in_macros_exist():
    driver = set(CfsConnection(DummyConfig()).gcode.commands)
    known = driver | POSITIONS_COMMANDS | _macro_names()
    missing = set()
    for path, section, gcode in _gcode_sections():
        for line in gcode.splitlines():
            m = re.match(r'\s*(_?CFS_[A-Z0-9_]+)\b', line)
            if m and m.group(1) not in known:
                missing.add('%s [%s] %s' % (os.path.basename(path), section,
                                            m.group(1)))
    assert not missing, sorted(missing)


def test_gcode_templates_compile():
    jinja2 = pytest.importorskip('jinja2')
    env = jinja2.Environment('{%', '%}', '{', '}', extensions=['jinja2.ext.do'])
    for path, section, gcode in _gcode_sections():
        try:
            env.from_string(gcode)
        except jinja2.TemplateSyntaxError as e:
            pytest.fail('%s [%s]: %s' % (os.path.basename(path), section, e))
