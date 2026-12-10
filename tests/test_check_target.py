"""tools/check_target.py: runtime code must run on the K1 Max klippy-env."""

from tools import check_target as ct


def test_repo_passes_target_check():
    assert ct.check() == []


def test_pyserial_35_floor_fails_on_the_target(tmp_path):
    # The printer has pyserial 3.4 (read 2026-12-10); `>=3.5` was the old floor.
    pp = tmp_path / "pyproject.toml"
    pp.write_text('[project]\ndependencies = [\n    "pyserial>=3.5",\n]\n')
    assert ct.check(pyproject=str(pp)) == [
        "pyproject dependency pyserial>=3.5: the target has 3.4"
    ]


def test_missing_dependency_fails(tmp_path):
    pp = tmp_path / "pyproject.toml"
    pp.write_text('[project]\ndependencies = ["typer>=0.12"]\n')
    assert "not installed on the target" in ct.check(pyproject=str(pp))[0]


def test_specifiers():
    assert ct.satisfies("3.4", ">=3.4")
    assert not ct.satisfies("3.4", ">=3.5")
    assert ct.satisfies("2.11.3", ">=2.11,<3")
    assert ct.satisfies("2.11.3", "~=2.11")
    assert not ct.satisfies("3.0.1", "~=2.11")
    assert ct.satisfies("1.1.1", "==1.1.1")


def test_import_fallbacks_are_skipped(tmp_path):
    src = tmp_path / "m.py"
    src.write_text(
        "import os\n"
        "try:\n    from queue import Queue\nexcept ImportError:\n    from Queue import Queue\n"
        "import serial\nfrom . import local\n"
    )
    assert ct.top_level_imports(str(src)) == {"os", "serial"}


def test_target_file_has_printer_versions():
    python, pkgs = ct.load_target()
    assert python == "3.8.2"
    assert pkgs["pyserial"] == "3.4" and pkgs["jinja2"] == "2.11.3"
