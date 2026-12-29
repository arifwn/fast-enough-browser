"""Differential tests for Node's ``querystring`` module."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from fastenough.js.node import Runtime

DATA_DIR = Path(__file__).parent / "data"
DATA = json.loads((DATA_DIR / "querystring.json").read_text(encoding="utf-8"))
SCRIPT = (DATA_DIR / "querystring.js").read_text(encoding="utf-8")


@pytest.mark.slow
def test_querystring_matches_node():
    rt = Runtime()
    rt.run_script(SCRIPT, url=str(DATA_DIR / "querystring.js"))
    got = json.loads(
        rt.run_script("JSON.stringify(runQuerystringCases())", url="[eval]")
    )

    assert got["escapeCases"] == DATA["escapeCases"]
    assert got["escapeLoneSurrogate"] == DATA["escapeLoneSurrogate"]
    assert got["escapeSymbol"] == DATA["escapeSymbol"]
    assert got["unescapeCases"] == DATA["unescapeCases"]
    assert got["unescapeBufferCases"] == DATA["unescapeBufferCases"]
    assert got["unescapeBufferArray"] == DATA["unescapeBufferArray"]
    assert got["unescapeBufferTyped"] == DATA["unescapeBufferTyped"]
    assert got["parseCases"] == DATA["parseCases"]
    assert got["parseDefaultLimit"] == DATA["parseDefaultLimit"]
    assert got["stringifyCases"] == DATA["stringifyCases"]
    assert got["aliases"] == DATA["aliases"]

    err_got = got["unescapeBufferErr"]
    err_exp = DATA["unescapeBufferErr"]
    assert err_got["err"] == err_exp["err"]
    assert err_got["name"] == err_exp["name"]
    assert err_got["code"] == err_exp["code"]
