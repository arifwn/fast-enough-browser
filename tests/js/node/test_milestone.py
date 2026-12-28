"""The js.node milestone (ADR 0042): real npm packages give Node's output.

The drivers and Node 26.15.0's output are in ``tests/data/js-node``;
``tools/update_js_node_milestone.py`` rebuilds the output. A driver runs
here once its step names it in ``READY``.
"""

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2] / "data" / "js-node" / "milestone"

#: The same table as the tool's.
DRIVERS = {
    "semver.js": [],
    "minimist.js": ["--watch", "-p", "8080", "file.txt"],
    "marked.mjs": [],
}

#: Drivers that run: a step adds one when it works.
READY: set[str] = {"semver.js", "minimist.js"}  # marked.mjs: ES modules, wave 2


@pytest.mark.slow
@pytest.mark.parametrize("name", sorted(DRIVERS))
def test_driver_gives_nodes_output(name):
    if name not in READY:
        pytest.skip("not ready yet (js.node round 4)")
    result = subprocess.run(
        [sys.executable, "-m", "fastenough.js", name, *DRIVERS[name]],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
        timeout=300,
    )
    expected = (ROOT / name).with_suffix(".out").read_text(encoding="utf-8")
    assert (result.returncode, result.stderr, result.stdout) == (0, "", expected)
