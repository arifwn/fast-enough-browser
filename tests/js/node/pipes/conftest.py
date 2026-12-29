"""Fixtures for the pipe, stdin and child process tests."""

from __future__ import annotations

import io

import pytest

from fastenough.js.node.runtime import Runtime


@pytest.fixture
def make_runtime():
    """``(runtime, stdout, stderr)`` with streams that have no descriptor."""
    made = []

    def make():
        out, err = io.StringIO(), io.StringIO()
        runtime = Runtime(stdout=out, stderr=err)
        made.append(runtime)
        return runtime, out, err

    yield make
    for runtime in made:
        runtime.loop.close()
