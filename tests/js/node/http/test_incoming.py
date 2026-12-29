"""``http.IncomingMessage``'s headers and stream, as Node 26.15.0 prints them
(``incoming.out``).
"""

from __future__ import annotations

import io
from pathlib import Path

import pytest

from fastenough.js.node.runtime import Runtime

DATA = Path(__file__).parents[3] / "data" / "js-node" / "http"


@pytest.mark.slow
def test_incoming_message() -> None:
    out, err = io.StringIO(), io.StringIO()
    runtime = Runtime(stdout=out, stderr=err, env={})
    runtime.run_main(str(DATA / "incoming.js"))
    assert (runtime.run_loop(), err.getvalue()) == (0, "")
    assert out.getvalue() == (DATA / "incoming.out").read_text(encoding="utf-8")
