"""Programs of several files, run in-process."""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from fastenough.js.node import ProcessExit, Runtime

DATA = Path(__file__).parents[3] / "data" / "js-node" / "interop"


def load_cases(group):
    """Node's table of ``group`` as pytest parameters."""
    table = json.loads((DATA / "interop_cases.json").read_text(encoding="utf-8"))
    return [pytest.param(case, id=case["name"]) for case in table[group]]


def pytest_generate_tests(metafunc):
    for fixture, group in (("importing", "importing"), ("requiring", "requiring")):
        if fixture in metafunc.fixturenames:
            metafunc.parametrize(fixture, load_cases(group))


@pytest.fixture
def run(tmp_path):
    """Write ``files`` and run ``main``: the exit status, output and errors."""

    def run(files, main="main.js"):
        root = tmp_path.resolve()
        for name, content in files.items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            if isinstance(content, list):
                content = "\n".join(content) + "\n"
            path.write_text(content, encoding="utf-8")
        out, err = io.StringIO(), io.StringIO()
        runtime = Runtime(cwd=str(root), stdout=out, stderr=err)
        try:
            try:
                runtime.run_main(main)
            except Exception as error:
                if not hasattr(error, "frames"):
                    raise
                runtime.loop.uncaught(error.value, error.frames)
            code = runtime.run_loop()
        except ProcessExit as exit_:
            code = exit_.code
        return code, out.getvalue(), err.getvalue()

    return run
