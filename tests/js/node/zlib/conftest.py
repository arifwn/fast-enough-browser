"""Run a case script of ``data/`` as Node ran it and hand back what it
printed.
"""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from fastenough.js.node import Runtime

DATA_DIR = Path(__file__).parent / "data"


@pytest.fixture(scope="session")
def run_cases():
    cache: dict[str, dict] = {}

    def run(name: str) -> dict:
        if name not in cache:
            source = (DATA_DIR / "harness.js").read_text(encoding="utf-8") + (
                DATA_DIR / f"{name}.js"
            ).read_text(encoding="utf-8")
            out, err = io.StringIO(), io.StringIO()
            rt = Runtime(cwd=str(DATA_DIR), stdout=out, stderr=err, env={})
            rt.run_script(source, url="[eval]")
            assert rt.run_loop() == 0, err.getvalue()
            assert err.getvalue() == ""
            cache[name] = json.loads(out.getvalue())
        return cache[name]

    return run


@pytest.fixture
def run_js():
    def run(source: str) -> str:
        out, err = io.StringIO(), io.StringIO()
        rt = Runtime(stdout=out, stderr=err, env={})
        rt.run_script(source, url="[eval]")
        assert rt.run_loop() == 0, err.getvalue()
        assert err.getvalue() == ""
        return out.getvalue()

    return run
