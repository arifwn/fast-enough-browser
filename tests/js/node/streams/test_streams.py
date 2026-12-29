"""Tests for ``node:stream`` core classes (``Readable``, ``Writable``,
``Duplex``, ``Transform``, ``PassThrough``, ``Stream``) compared with
Node 26.15.0's output in ``data/streams.json``.
"""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from fastenough.js.node.runtime import Runtime

CASES = json.loads(
    (Path(__file__).parent / "data" / "streams.json").read_text(encoding="utf-8")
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
def test_stream_table(name: str) -> None:
    case = CASES[name]
    assert _run_js(case["code"]) == case["expected"]


def test_stream_require_aliases() -> None:
    out = io.StringIO()
    err = io.StringIO()
    rt = Runtime(stdout=out, stderr=err, env={})
    rt.run_script(
        """
        const stream = require('stream');
        const nodeStream = require('node:stream');
        console.log(JSON.stringify([
          stream === nodeStream,
          stream === stream.Stream,
          typeof stream.Readable === 'function',
          typeof stream.Writable === 'function',
          typeof stream.Duplex === 'function',
          typeof stream.Transform === 'function',
          typeof stream.PassThrough === 'function',
        ]));
        """,
        url="[eval]",
    )
    assert rt.run_loop() == 0
    assert err.getvalue() == ""
    assert json.loads(out.getvalue()) == [True, True, True, True, True, True, True]
