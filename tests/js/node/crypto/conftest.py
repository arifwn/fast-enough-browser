from __future__ import annotations

import io
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from fastenough.js.node import ProcessExit, Runtime

DATA = Path(__file__).resolve().parents[3] / "data" / "js-node" / "crypto"


def _run(path: Path, cwd: Path | None = None) -> tuple[int, str, str]:
    """Run a program as ``node path`` does: status, output, errors."""
    out, err = io.StringIO(), io.StringIO()
    runtime = Runtime(
        argv=[str(path)], cwd=str(cwd or path.parent), stdout=out, stderr=err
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


@pytest.fixture(scope="session")
def node_cases() -> Callable[[str], tuple[dict[str, Any], dict[str, Any]]]:
    """Node's results for ``NAME_cases.js``, and js.node's."""
    found: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {}

    def cases(name: str) -> tuple[dict[str, Any], dict[str, Any]]:
        if name not in found:
            expected = json.loads((DATA / f"{name}_cases.json").read_text("utf-8"))
            status, out, err = _run(DATA / f"{name}_cases.js")
            assert status == 0, err
            found[name] = expected, json.loads(out)
        return found[name]

    return cases
