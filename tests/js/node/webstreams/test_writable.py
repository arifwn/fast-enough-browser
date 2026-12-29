"""``WritableStream``, its writer and controller, and ``TransformStream``,
as Node 26.15.0 does them (``data/writable.js``).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

pytestmark = pytest.mark.slow

EXPECTED = json.loads(
    (Path(__file__).parent / "data" / "writable.json").read_text(encoding="utf-8")
)


@pytest.mark.parametrize("case", list(EXPECTED))
def test_case_matches_node(run_cases, case):
    assert run_cases("writable")[case] == EXPECTED[case]
