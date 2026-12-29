"""The client, against Node's results for the same programs."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

DATA = Path(__file__).parent / "data"

#: Where ``ssl`` cannot be made to say what Node says (docs/modules/js.md).
DIFFERENCES: dict[str, object] = {}


def _expected(name: str) -> dict:
    return json.loads((DATA / f"{name}_cases.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def client(run_program, servers):
    status, out, err = run_program(DATA / "client_cases.js", servers)
    assert status == 0, err
    return json.loads(out)


@pytest.fixture(scope="module")
def api(run_program):
    status, out, err = run_program(DATA / "api_cases.js")
    assert status == 0, err
    return json.loads(out)


@pytest.mark.slow
@pytest.mark.parametrize("label", list(_expected("client")))
def test_client_matches_node(client, label):
    expected = DIFFERENCES.get(label, _expected("client")[label])
    assert client[label] == expected


@pytest.mark.parametrize("label", list(_expected("api")))
def test_api_matches_node(api, label):
    assert api[label] == _expected("api")[label]
