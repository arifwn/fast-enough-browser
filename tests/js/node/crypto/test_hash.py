"""``createHash``, ``createHmac``, ``hash`` and ``getHashes`` against the
results Node 26.15.0 gives for ``tests/data/js-node/crypto/hash_cases.js``.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

DATA = Path(__file__).resolve().parents[3] / "data" / "js-node" / "crypto"
EXPECTED = json.loads((DATA / "hash_cases.json").read_text("utf-8"))


def _missing(case: str) -> bool:
    """Whether this Python's OpenSSL lacks the case's digest."""
    for name, needed in (("ripemd", "ripemd160"), ("sm3", "sm3")):
        if (name in case.lower() or "rmd160" in case.lower()) and (
            needed not in hashlib.algorithms_available
        ):
            return True
    return False


@pytest.mark.parametrize("case", EXPECTED)
def test_case(node_cases, case):
    if _missing(case):
        pytest.skip("not in this OpenSSL")
    expected, got = node_cases("hash")
    assert got[case] == expected[case]


def test_modules_and_imports(run_program, tmp_path):
    program = tmp_path / "main.mjs"
    program.write_text(
        "import crypto, { createHash, hash } from 'node:crypto';\n"
        "import { createRequire } from 'node:module';\n"
        "const require = createRequire(import.meta.url);\n"
        "console.log(crypto === require('crypto'),\n"
        "  require('node:crypto') === crypto, crypto.createHash === createHash,\n"
        "  hash('md5', ''));\n",
        "utf-8",
    )
    status, out, err = run_program(program)
    assert (status, err) == (0, "")
    assert out == "true true true d41d8cd98f00b204e9800998ecf8427e\n"


def test_deprecations_are_warned_once(run_program, tmp_path):
    program = tmp_path / "main.js"
    program.write_text(
        "const crypto = require('crypto');\n"
        "for (let i = 0; i < 2; i++) {\n"
        "  crypto.createHash('shake128');\n"
        "  crypto.Hash('sha1');\n"
        "  new crypto.Hmac('sha1', 'k');\n"
        "}\n",
        "utf-8",
    )
    status, _, err = run_program(program)
    assert status == 0
    for code in ("DEP0198", "DEP0179", "DEP0181"):
        assert err.count(f"[{code}]") == 1
