"""Rebuild the Node outputs of the js.node milestone (ADR 0042).

Runs each driver in ``tests/data/js-node/milestone`` under ``node`` (it
must be the version ``js.node`` follows, ``NODE_VERSION``) and writes
``NAME.out`` beside it. The arguments are those
``tests/js/node/test_milestone.py`` passes.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = (
    Path(__file__).resolve().parent.parent / "tests" / "data" / "js-node" / "milestone"
)
NODE_VERSION = "26.15.0"

#: Driver file name to its command line arguments.
DRIVERS = {
    "semver.js": [],
    "minimist.js": ["--watch", "-p", "8080", "file.txt"],
    "marked.mjs": [],
}


def main() -> int:
    version = subprocess.run(
        ["node", "--version"], capture_output=True, text=True, check=True
    ).stdout.strip()
    if version != f"v{NODE_VERSION}":
        print(
            f"node is {version}, the outputs are for v{NODE_VERSION}", file=sys.stderr
        )
        return 1
    for name, arguments in DRIVERS.items():
        result = subprocess.run(
            ["node", name, *arguments],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=True,
        )
        (ROOT / name).with_suffix(".out").write_text(result.stdout, encoding="utf-8")
        print(f"{name}: {len(result.stdout.splitlines())} lines")
    return 0


if __name__ == "__main__":
    sys.exit(main())
