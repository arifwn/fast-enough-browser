"""``child_process.fork`` and its IPC channel, against Node (data/node_table.mjs)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(os.name == "nt", reason="POSIX sockets")

_DATA = Path(__file__).parent / "data"
_CASES = json.loads((_DATA / "fork_cases.json").read_text(encoding="utf-8"))
_NODE = json.loads((_DATA / "fork.json").read_text(encoding="utf-8"))


@pytest.mark.slow
@pytest.mark.parametrize("name", list(_CASES))
def test_matches_node(name, tmp_path):
    for file, text in _CASES[name].items():
        (tmp_path / file).write_text(text, encoding="utf-8")
    (tmp_path / "sub").mkdir()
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


def test_advanced_serialization_is_not_supported(make_runtime):
    runtime, out, _ = make_runtime()
    runtime.run_script(
        "try { require('child_process').fork('x.js', { serialization: 'advanced' }); }"
        "catch (e) { console.log(e.code); }",
        url="[eval]",
    )
    assert out.getvalue() == "ERR_NOT_SUPPORTED_YET\n"
