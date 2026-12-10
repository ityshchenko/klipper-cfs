"""Write the combined coverage report as Markdown (for the CI summary and PR comment).

Usage: python tools/coverage_markdown.py <out.md>   (reads $COVERAGE_FILE)
"""

import subprocess
import sys


def main(argv):
    if len(argv) != 2:
        sys.stderr.write(__doc__)
        return 2
    table = subprocess.run(
        [sys.executable, "-m", "coverage", "report", "--format=markdown"],
        stdout=subprocess.PIPE,
        text=True,
        check=True,
    ).stdout
    with open(argv[1], "w") as f:
        f.write("### Coverage (all environments combined)\n\n" + table)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
