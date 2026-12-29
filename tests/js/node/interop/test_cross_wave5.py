"""``fork`` with IPC, ``spawn``, ``net``, ``stream/consumers`` and the Web
Streams bridges used together, against Node 26.15.0
(``data/cross_wave5/main.mjs``)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

DATA = Path(__file__).parent / "data" / "cross_wave5"


@pytest.mark.slow
@pytest.mark.skipif(sys.platform == "win32", reason="runs cat and sh")
def test_cross_wave5_matches_node():
    result = subprocess.run(
        [sys.executable, "-m", "fastenough.js", "main.mjs"],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
        cwd=DATA,
    )
    assert result.stderr == ""
    assert result.stdout == (DATA / "expected.txt").read_text(encoding="utf-8")
