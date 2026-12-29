"""Stacks made by ``Error.prepareStackTrace`` where the runtime reads them,
``atob``, ``QuotaExceededError`` and ``global``, against Node 26.15.0
(``data/wave4_review.mjs``)."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

TABLE = json.loads(
    (Path(__file__).parent / "data" / "wave4_review.json").read_text(encoding="utf-8")
)


@pytest.mark.parametrize("case", TABLE, ids=range(len(TABLE)))
def test_case(case):
    result = subprocess.run(
        [sys.executable, "-m", "fastenough.js", "-e", case["code"]],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert (result.returncode, result.stdout, result.stderr) == (
        case["status"],
        case["stdout"],
        case["stderr"],
    )
