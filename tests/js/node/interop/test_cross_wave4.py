"""URL, ``fs``, streams, ``child_process`` and abort signals used together,
against Node 26.15.0 (``data/cross_wave4.mjs``)."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

DATA = Path(__file__).parent / "data"


@pytest.mark.slow
@pytest.mark.skipif(sys.platform == "win32", reason="runs sh, sleep and echo")
def test_cross_wave4_matches_node(tmp_path):
    (tmp_path / "f.txt").write_text("hello\n", encoding="utf-8")
    (tmp_path / "dep.cjs").write_text("module.exports = 42;\n", encoding="utf-8")
    shutil.copy(DATA / "cross_wave4.mjs", tmp_path / "x.mjs")
    result = subprocess.run(
        [sys.executable, "-m", "fastenough.js", "x.mjs"],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
        cwd=tmp_path,
    )
    assert result.stderr == ""
    assert result.stdout == (DATA / "cross_wave4.txt").read_text(encoding="utf-8")
