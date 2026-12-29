"""Tests for ``pipeline``, ``finished``, ``stream/promises``,
``addAbortSignal``, ``compose``, stream predicates and highWaterMark helpers
compared with Node 26.15.0's output in ``data/pipeline.json``.
"""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from fastenough.js.node.runtime import Runtime

CASES = json.loads(
    (Path(__file__).parent / "data" / "pipeline.json").read_text(encoding="utf-8")
)


def _run_js(code: str) -> object:
    out = io.StringIO()
    err = io.StringIO()
    rt = Runtime(stdout=out, stderr=err, env={})
    rt.run_script(code, url="[eval]")
    status = rt.run_loop()
    assert status == 0
    assert err.getvalue() == ""
    return json.loads(out.getvalue())


@pytest.mark.parametrize("name", CASES)
def test_pipeline_table(name: str) -> None:
    case = CASES[name]
    assert _run_js(case["code"]) == case["expected"]


def test_stream_promises_aliases() -> None:
    out = io.StringIO()
    err = io.StringIO()
    rt = Runtime(stdout=out, stderr=err, env={})
    rt.run_script(
        """
        const stream = require('stream');
        const promises = require('stream/promises');
        const nodePromises = require('node:stream/promises');
        console.log(JSON.stringify([
          promises === nodePromises,
          stream.promises === promises,
          typeof promises.pipeline === 'function',
          typeof promises.finished === 'function',
          typeof stream.Readable.fromWeb === 'function',
          typeof stream.Readable.toWeb === 'function',
        ]));
        """,
        url="[eval]",
    )
    assert rt.run_loop() == 0
    assert err.getvalue() == ""
    assert json.loads(out.getvalue()) == [True, True, True, True, True, True]
