"""Tests for ``require('string_decoder')``."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from fastenough.js.node import Runtime

DATA_DIR = Path(__file__).parent / "data"
DATA = json.loads((DATA_DIR / "string_decoder.json").read_text(encoding="utf-8"))
SCRIPT = (DATA_DIR / "string_decoder.js").read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def runtime():
    rt = Runtime()
    rt.realm.global_object.set("require", rt._internal.get("requireBuiltin"))
    return rt


def test_string_decoder_matches_node_tables(runtime):
    realm = runtime.realm
    realm.evaluate_script("var module = { exports: {} };" + SCRIPT)
    got = json.loads(realm.evaluate_script("JSON.stringify(runStringDecoderCases())"))
    assert got["encodings"] == DATA["encodings"]
    assert got["utf8AllSplits"] == DATA["utf8AllSplits"]
    assert got["utf8ByteByByte"] == DATA["utf8ByteByByte"]
    assert got["utf16AllSplits"] == DATA["utf16AllSplits"]
    assert got["utf16ByteByByte"] == DATA["utf16ByteByByte"]
    assert got["chunkedCases"] == DATA["chunkedCases"]
    assert got["misc"] == DATA["misc"]
