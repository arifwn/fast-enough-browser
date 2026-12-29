"""``net.Server``, with both ends in the program, compared with Node 26.15.0's
output for the same programs (``data/server.json``, made by ``data/make.py``).
"""

from __future__ import annotations

import io
import json
import runpy
from pathlib import Path

import pytest

from fastenough.js.node.runtime import Runtime

DATA = Path(__file__).parent / "data"
EXPECTED = json.loads((DATA / "server.json").read_text(encoding="utf-8"))
peers = runpy.run_path(str(DATA / "peers.py"))["peers"]

# Each program loads the streams first, about a second.
pytestmark = pytest.mark.slow


@pytest.mark.parametrize("name", EXPECTED)
def test_server(name: str) -> None:
    source = (DATA / "server" / f"{name}.js").read_text(encoding="utf-8")
    out, err = io.StringIO(), io.StringIO()
    with peers() as env:
        runtime = Runtime(stdout=out, stderr=err, env=env)
        runtime.run_script(source, url="[eval]")
        status = runtime.run_loop()
    assert (status, err.getvalue()) == (0, "")
    assert out.getvalue() == EXPECTED[name]
