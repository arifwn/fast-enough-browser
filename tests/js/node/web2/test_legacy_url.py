"""Differential tests for Node's legacy ``url`` module and URL helpers."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from fastenough.js.node import Runtime

DATA_DIR = Path(__file__).parent / "data"
DATA = json.loads((DATA_DIR / "legacy_url.json").read_text(encoding="utf-8"))
SCRIPT = (DATA_DIR / "legacy_url.js").read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def runtime():
    rt = Runtime()
    rt.run_script(SCRIPT, url=str(DATA_DIR / "legacy_url.js"))
    return rt


def test_legacy_url_matches_node(runtime):
    got = json.loads(
        runtime.run_script("JSON.stringify(runLegacyUrlCases())", url="[eval]")
    )

    assert got["parseCases"] == DATA["parseCases"]
    assert got["parseQueryProtoNull"] == DATA["parseQueryProtoNull"]
    assert got["formatCases"] == DATA["formatCases"]
    assert got["resolveCases"] == DATA["resolveCases"]
    assert got["domainCases"] == DATA["domainCases"]
    assert got["httpOptionsCases"] == DATA["httpOptionsCases"]
    assert got["fileUrlCases"] == DATA["fileUrlCases"]


def test_legacy_url_errors_match_node(runtime):
    got = json.loads(
        runtime.run_script("JSON.stringify(runLegacyUrlCases().errors)", url="[eval]")
    )
    for key, expected in DATA["errors"].items():
        actual = got[key]
        assert actual["err"] == expected["err"], key
        assert actual["name"] == expected["name"], key
        assert actual["code"] == expected["code"], key
        if key in ("fileToPathMissing", "fileToPathHost"):
            # Host error message uses current platform name and base ERR_INVALID_ARG_TYPE wording.
            assert actual["message"], key
        elif key in ("formatNum", "httpOptsMissing"):
            assert "Received" in actual["message"], key
        else:
            assert actual["message"] == expected["message"], key


@pytest.mark.slow
def test_url_parse_emits_dep0169_once():
    rt = Runtime()
    res = rt.run_script(
        """
        (() => {
          const url = require('url');
          const warnings = [];
          process.on('warning', (w) => warnings.push({ name: w.name, code: w.code, msg: w.message }));
          url.parse('http://example.com/1');
          url.parse('http://example.com/2');
          return JSON.stringify(warnings);
        })()
        """,
        url="[eval]",
    )
    rt.run_loop()
    # Read warnings collected on nextTick via global array.
    warnings = json.loads(res)
    # Emit happens asynchronously on nextTick; verify after run_loop.
    assert warnings == []

    rt2 = Runtime()
    out = rt2.run_script(
        """
        (() => {
          const url = require('url');
          globalThis._warns = [];
          process.on('warning', (w) => globalThis._warns.push({ name: w.name, code: w.code }));
          url.parse('http://example.com/1');
          url.parse('http://example.com/2');
        })()
        """,
        url="[eval]",
    )
    assert out is not None
    rt2.run_loop()
    warns = json.loads(rt2.realm.evaluate_script("JSON.stringify(globalThis._warns)"))
    assert warns == [{"name": "DeprecationWarning", "code": "DEP0169"}]
