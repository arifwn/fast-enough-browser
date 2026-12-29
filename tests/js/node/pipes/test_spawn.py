"""``child_process.spawn``, against Node (data/node_table.mjs)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(os.name == "nt", reason="POSIX commands")

_DATA = Path(__file__).parent / "data"
_CASES = json.loads((_DATA / "spawn_cases.json").read_text(encoding="utf-8"))
_NODE = json.loads((_DATA / "spawn.json").read_text(encoding="utf-8"))


@pytest.mark.slow
@pytest.mark.parametrize("name", list(_CASES))
def test_matches_node(name, tmp_path):
    for file, text in _CASES[name].items():
        (tmp_path / file).write_text(text, encoding="utf-8")
    result = subprocess.run(
        [sys.executable, "-m", "fastenough.js", "main.js"],
        cwd=tmp_path,
        check=False,
        capture_output=True,
        text=True,
        timeout=60,
    )
    expected = _NODE[name]
    assert (result.stdout, result.stderr, result.returncode) == (
        expected["stdout"],
        expected["stderr"],
        expected["status"],
    )


def test_inherited_streams_without_a_descriptor(make_runtime):
    runtime, out, err = make_runtime()
    runtime.run_script(
        "const cp = require('child_process');"
        "cp.spawn('sh', ['-c', 'echo out; echo err >&2'], { stdio: 'inherit' })"
        ".on('exit', () => console.log('exit'));",
        url="[eval]",
    )
    assert runtime.run_loop() == 0
    assert (out.getvalue(), err.getvalue()) == ("out\nexit\n", "err\n")
