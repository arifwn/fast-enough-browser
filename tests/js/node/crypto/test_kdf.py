"""PBKDF2, scrypt and HKDF against the results Node 26.15.0 gives for
``tests/data/js-node/crypto/kdf_cases.js``.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

DATA = Path(__file__).resolve().parents[3] / "data" / "js-node" / "crypto"
EXPECTED = json.loads((DATA / "kdf_cases.json").read_text("utf-8"))


@pytest.mark.parametrize("case", EXPECTED)
def test_case(node_cases, case):
    expected, got = node_cases("kdf")
    assert got[case] == expected[case]
