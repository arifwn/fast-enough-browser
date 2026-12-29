"""The server with our own client, against Node's results for the same
program.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

DATA = Path(__file__).parent / "data"
EXPECTED = json.loads((DATA / "server_cases.json").read_text(encoding="utf-8"))

#: Where ``ssl`` cannot be made to do what Node does (docs/modules/js.md).
DIFFERENCES: dict[str, object] = {
    # A server without a certificate fails in other words.
    "no certificate": {
        **EXPECTED["no certificate"],
        "server": {
            "tlsClientError": {
                "name": "Error",
                "code": "ERR_SSL_NO_SHARED_CIPHER",
                "reason": "no shared cipher",
            },
            "destroyed": True,
        },
    },
}

pytestmark = pytest.mark.slow


@pytest.fixture(scope="module")
def results(run_program):
    status, out, err = run_program(DATA / "server_cases.js")
    assert status == 0, err
    return json.loads(out)


@pytest.mark.parametrize("label", list(EXPECTED))
def test_server_matches_node(results, label):
    assert results[label] == DIFFERENCES.get(label, EXPECTED[label])
