"""Static checks on config/*.cfg through tools/check_klipper_cfg.py.

The macros are never run here (see test_macros_replay.py for that).
"""

import os
import sys
import types

serial_stub = types.ModuleType("serial")
serial_stub.Serial = object
serial_stub.SerialException = Exception
sys.modules.setdefault("serial", serial_stub)

from extras.creality_cfs import CfsConnection  # noqa: E402
from tests.test_structures import DummyConfig  # noqa: E402
from tools import check_klipper_cfg as cfg  # noqa: E402

CFG_FILES = sorted(
    os.path.join(cfg.ROOT, "config", name)
    for name in os.listdir(os.path.join(cfg.ROOT, "config"))
    if name.endswith(".cfg")
)


def test_config_files_pass_the_checker():
    assert CFG_FILES
    assert cfg.check(CFG_FILES) == []


def test_registered_commands_match_the_driver():
    # The checker reads register_command() calls from the source; the driver
    # instance must agree, or the "unknown command" check is blind.
    driver = set(CfsConnection(DummyConfig()).gcode.commands)
    assert driver <= cfg.registered_commands()
    assert "CFS_SAVE_POS" in cfg.registered_commands()


def _write(tmp_path, name, text):
    path = tmp_path / name
    path.write_text(text)
    return str(path)


def test_checker_findings(tmp_path):
    bad = _write(
        tmp_path,
        "bad.cfg",
        "[include missing.cfg]\n"
        "[creality_cfs]\nfeed_fn: 0x10\n"
        "[gcode_macro A]\ngcode:\n  CFS_NO_SUCH_COMMAND\n  {% if %}\n"
        "[gcode_macro B]\ngcode:\n  {# comment #}\n",
    )
    findings = "\n".join(cfg.check([bad]))
    assert "[include missing.cfg] not found" in findings
    assert "hex value 0x10" in findings
    assert "unknown command CFS_NO_SUCH_COMMAND" in findings
    assert "Jinja comment" in findings
    assert "template error" in findings


def test_checker_main_exit_codes(tmp_path):
    good = _write(tmp_path, "good.cfg", "[gcode_macro A]\ngcode:\n  CFS_STATUS\n")
    assert cfg.main([good]) == 0
    bad = _write(tmp_path, "bad.cfg", "[x]\nv: 0xFF\n")
    assert cfg.main([bad]) == 1
