#!/usr/bin/env python3
"""Insert no-op M118 markers into an OrcaSlicer gcode file for CFS capture.

Each marker is `M118 CFS_MARK <label>`. M118 only echoes its text to the
console. Klipper logs that echo, so markers show up in klippy.log next to
the CFS RS485 dump. Markers do not move, heat or extrude anything.

Inserted:
  - before START_PRINT:  `M118 CFS_MARK print_start`
  - before each Tn line: `M118 CFS_MARK pre_Tn n=<k>`
  - after each Tn line:  `M118 CFS_MARK post_Tn n=<k>`
  - before END_PRINT:    `M118 CFS_MARK print_end`

Stdlib only. Usage:
    python3 add_cfs_markers.py input.gcode output.gcode
"""
import re
import sys

TOOL_RE = re.compile(r"^(T[0-9]+)\s*$")


def mark(label):
    return "M118 CFS_MARK %s" % label


def convert(lines):
    out = []
    tool_index = 0
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("START_PRINT"):
            out.append(mark("print_start") + "\n")
        elif stripped == "END_PRINT":
            out.append(mark("print_end") + "\n")
        m = TOOL_RE.match(stripped)
        if m:
            tool_index += 1
            tool = m.group(1)
            out.append(mark("pre_%s n=%d" % (tool, tool_index)) + "\n")
            out.append(line)
            out.append(mark("post_%s n=%d" % (tool, tool_index)) + "\n")
            continue
        out.append(line)
    return out, tool_index


def main(argv):
    if len(argv) != 3:
        print(__doc__)
        return 2
    src, dst = argv[1], argv[2]
    with open(src, "r", encoding="utf-8", errors="replace") as f:
        lines = f.readlines()
    out, count = convert(lines)
    with open(dst, "w", encoding="utf-8") as f:
        f.writelines(out)
    print("wrote %s: %d tool changes marked" % (dst, count))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
