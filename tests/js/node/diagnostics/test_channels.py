"""``diagnostics_channel`` against what Node 26.15.0 printed."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

DATA = Path(__file__).parent / "data"


def test_channels_as_node() -> None:
    done = subprocess.run(
        [sys.executable, "-m", "fastenough.js", str(DATA / "channels.js")],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert done.stderr == ""
    assert done.stdout == (DATA / "channels.out").read_text(encoding="utf-8")
