"""``http``: the client, ``Agent``, the server and the header checks, as Node 26.15.0 prints
them (the ``.out`` files; ``make.py`` wrote them).
The server is ``peers.py``, plain sockets on a thread.
"""

from __future__ import annotations

import io
import runpy
from collections.abc import Iterator
from pathlib import Path

import pytest

from fastenough.js.node.runtime import Runtime

pytestmark = pytest.mark.slow

DATA = Path(__file__).parents[3] / "data" / "js-node" / "http"


@pytest.fixture
def port() -> Iterator[int]:
    number, stop = runpy.run_path(str(DATA / "peers.py"))["start"]()
    yield number
    stop()


@pytest.mark.parametrize(
    "name",
    ["client", "agent", "errors", "server", "lifecycle", "edges"],
)
def test_program(name: str, port: int) -> None:
    out, err = io.StringIO(), io.StringIO()
    runtime = Runtime(stdout=out, stderr=err, env={"PORT": str(port)})
    runtime.run_main(str(DATA / f"{name}.js"))
    assert (runtime.run_loop(), err.getvalue()) == (0, "")
    expected = (DATA / f"{name}.out").read_text(encoding="utf-8")
    assert out.getvalue().replace(str(port), "PORT") == expected


def test_what_is_refused_here_and_not_by_node() -> None:
    out, err = io.StringIO(), io.StringIO()
    runtime = Runtime(stdout=out, stderr=err, env={})
    runtime.run_script(
        """
        const http = require('http');
        for (const call of [
          () => http.createServer({ insecureHTTPParser: true }),
          () => http.request({ insecureHTTPParser: true }),
        ]) {
          try { call(); } catch (error) { console.log(error.code); }
        }
        """,
        url="[eval]",
    )
    assert (runtime.run_loop(), err.getvalue()) == (0, "")
    assert out.getvalue() == "ERR_NOT_SUPPORTED_YET\n" * 2
