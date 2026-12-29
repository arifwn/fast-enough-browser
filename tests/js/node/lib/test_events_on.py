"""``events.on`` against Node 26.15.0 (``data/events_on.mjs``)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

DATA = Path(__file__).parent / "data"


def test_events_on_matches_node():
    result = subprocess.run(
        [sys.executable, "-m", "fastenough.js", str(DATA / "events_on.mjs")],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.stderr == ""
    expected = (DATA / "events_on.json").read_text(encoding="utf-8")
    assert result.stdout == expected
