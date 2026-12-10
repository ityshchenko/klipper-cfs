#!/usr/bin/env python3
"""Check that the runtime code can run on the target board.

Usage: python3.8 tools/check_target.py

Target: tools/target/k1max-klippy-env.txt (K1 Max, mipsel, CPython 3.8.2,
Klipper's klippy-env). Nothing can be built or downloaded there (no compiler,
no mipsel wheels), so:

1. Every top-level import in the runtime files is stdlib, or a package listed
   in the target env file. Imports inside `try: ... except ImportError:` are
   fallbacks and are skipped. Relative imports are skipped (Klipper modules).
2. Every `[project] dependencies` entry in pyproject.toml is installed on the
   target, at a version that satisfies the specifier.

Run it with Python 3.8: the stdlib check uses the running interpreter's
stdlib. Stdlib only. Exit code 1 on any finding.
"""

import ast
import importlib.util
import os
import re
import sys
import sysconfig

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TARGET_FILE = os.path.join(ROOT, "tools", "target", "k1max-klippy-env.txt")
PYPROJECT = os.path.join(ROOT, "pyproject.toml")
RUNTIME_FILES = [
    os.path.join("extras", name)
    for name in sorted(os.listdir(os.path.join(ROOT, "extras")))
    if name.endswith(".py")
] + ["tools/cfs_serial_proxy.py", "tools/decode_capture.py"]

# Import names that differ from the distribution name.
IMPORT_TO_DIST = {"serial": "pyserial", "jinja2": "jinja2", "markupsafe": "markupsafe"}


def norm(name):
    return re.sub(r"[-_.]+", "-", name).lower()


def load_target(path=TARGET_FILE):
    """Return (python_version, {normalized dist name: version})."""
    python, packages = None, {}
    with open(path) as f:
        for line in f:
            line = line.split("#", 1)[0].strip()
            if not line:
                continue
            name, version = line.split()
            if name == "python":
                python = version
            elif name != "platform":
                packages[norm(name)] = version
    return python, packages


def version_tuple(text):
    return tuple(int(p) for p in re.findall(r"\d+", text)[:4])


def satisfies(version, spec):
    """Minimal PEP 440 check for ==, !=, >=, <=, >, <, ~= (release numbers)."""
    for clause in filter(None, (c.strip() for c in spec.split(","))):
        m = re.match(r"(~=|==|!=|>=|<=|>|<)\s*([0-9][0-9.]*)", clause)
        if not m:
            raise ValueError("unsupported specifier %r" % clause)
        op, want = m.group(1), version_tuple(m.group(2))
        have = version_tuple(version)
        size = max(len(have), len(want))
        have += (0,) * (size - len(have))
        wantp = want + (0,) * (size - len(want))
        ok = {
            "==": have == wantp,
            "!=": have != wantp,
            ">=": have >= wantp,
            "<=": have <= wantp,
            ">": have > wantp,
            "<": have < wantp,
            "~=": have >= wantp and have[: len(want) - 1] == want[:-1],
        }[op]
        if not ok:
            return False
    return True


def project_dependencies(path=PYPROJECT):
    """[(name, specifier)] from the [project] dependencies array."""
    with open(path) as f:
        text = f.read()
    m = re.search(r"^dependencies\s*=\s*\[(.*?)\]", text, re.S | re.M)
    deps = []
    for item in re.findall(r"[\"']([^\"']+)[\"']", m.group(1) if m else ""):
        item = item.split(";", 1)[0].strip()
        dm = re.match(r"([A-Za-z0-9_.\-]+)\s*(.*)", item)
        deps.append((dm.group(1), dm.group(2).strip()))
    return deps


def _fallback_nodes(tree):
    """Import nodes inside try bodies whose handlers catch ImportError."""
    skip = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Try):
            continue
        names = []
        for handler in node.handlers:
            t = handler.type
            for e in t.elts if isinstance(t, ast.Tuple) else [t]:
                if isinstance(e, ast.Name):
                    names.append(e.id)
        if {"ImportError", "ModuleNotFoundError"} & set(names):
            for part in node.body + [n for h in node.handlers for n in h.body]:
                for sub in ast.walk(part):
                    if isinstance(sub, (ast.Import, ast.ImportFrom)):
                        skip.add(id(sub))
    return skip


def top_level_imports(path):
    with open(path) as f:
        tree = ast.parse(f.read(), path)
    skip = _fallback_nodes(tree)
    found = set()
    for node in ast.walk(tree):
        if id(node) in skip:
            continue
        if isinstance(node, ast.Import):
            found.update(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom) and not node.level:
            found.add(node.module.split(".")[0])
    return found


def is_stdlib(module):
    if module in sys.builtin_module_names:
        return True
    try:
        spec = importlib.util.find_spec(module)
    except (ImportError, ValueError):
        return False
    if spec is None or spec.origin is None:
        return False
    if spec.origin in ("built-in", "frozen"):
        return True
    stdlib = os.path.realpath(sysconfig.get_paths()["stdlib"])
    origin = os.path.realpath(spec.origin)
    return origin.startswith(stdlib + os.sep) and "site-packages" not in origin


def check(pyproject=None, target=None):
    findings = []
    python, packages = load_target(target or TARGET_FILE)
    if sys.version_info[:2] != version_tuple(python)[:2]:
        sys.stderr.write(
            "warning: running Python %d.%d, target is %s; the stdlib check uses "
            "the running interpreter\n"
            % (sys.version_info[0], sys.version_info[1], python)
        )
    for rel in RUNTIME_FILES:
        for module in sorted(top_level_imports(os.path.join(ROOT, rel))):
            if is_stdlib(module):
                continue
            dist = norm(IMPORT_TO_DIST.get(module, module))
            if dist not in packages:
                findings.append(
                    "%s: imports %r, which is neither stdlib %s nor in the target env"
                    % (rel, module, python)
                )
    for name, spec in project_dependencies(pyproject or PYPROJECT):
        have = packages.get(norm(name))
        if have is None:
            findings.append(
                "pyproject dependency %s is not installed on the target "
                "(no compiler or mipsel wheels there)" % name
            )
        elif spec and not satisfies(have, spec):
            findings.append(
                "pyproject dependency %s%s: the target has %s" % (name, spec, have)
            )
    return findings


def main():
    findings = check()
    for line in findings:
        print(line)
    print(
        "%d runtime file(s), target %s: %d finding(s)"
        % (len(RUNTIME_FILES), os.path.basename(TARGET_FILE), len(findings))
    )
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
