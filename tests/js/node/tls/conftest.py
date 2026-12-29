"""Programs run in-process, against servers on Python's ``ssl``."""

from __future__ import annotations

import io
import json
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

from fastenough.js.node import ProcessExit, Runtime

DATA = Path(__file__).parent / "data"


def _run(path: Path, *argv: str, env: dict[str, str] | None = None):
    """Run a program as ``node path`` does: status, output, errors."""
    out, err = io.StringIO(), io.StringIO()
    runtime = Runtime(
        argv=[str(path), *argv],
        cwd=str(path.parent),
        env=env if env is not None else {},
        stdout=out,
        stderr=err,
    )
    try:
        runtime.run_main(str(path))
        status = runtime.run_loop()
    except ProcessExit as exit_:
        status = exit_.code
    return status, out.getvalue(), err.getvalue()


@pytest.fixture(scope="session")
def run_program() -> Callable[..., tuple[int, str, str]]:
    return _run


@pytest.fixture
def program(tmp_path) -> Callable[..., tuple[int, str, str]]:
    """Run ``source``, with ``pem(name)`` reading the test certificates."""

    def run(source: str, *argv: str, env: dict[str, str] | None = None):
        prelude = (
            "'use strict';\nconst tls = require('tls');\n"
            "const net = require('net');\nconst fs = require('fs');\n"
            f"const pem = (name) => fs.readFileSync({json.dumps(str(DATA))} + "
            "`/${name}.testpem`);\nconst ca = pem('ca-cert');\n"
        )
        path = tmp_path / "main.js"
        path.write_text(prelude + source, encoding="utf-8")
        return _run(path, *argv, env=env)

    return run


@pytest.fixture(scope="session")
def servers():
    """The ports of ``data/server.py``, as JSON."""
    process = subprocess.Popen(
        [sys.executable, str(DATA / "server.py")],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        yield process.stdout.readline().strip()
    finally:
        process.stdin.close()
        process.wait(timeout=60)
        process.stdout.close()
