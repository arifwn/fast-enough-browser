"""Local fixtures for event loop, I/O poll, fs threadpool, and child_process tests."""

from __future__ import annotations

import io
from pathlib import Path

import pytest

from fastenough.js.node.runtime import Runtime


class LoopRunner:
    """Runs a ``Runtime`` with captured streams and closes its loop on cleanup."""

    def __init__(self, cwd: Path | None = None) -> None:
        self.out = io.StringIO()
        self.err = io.StringIO()
        self.runtime = Runtime(
            cwd=str(cwd) if cwd is not None else None,
            stdout=self.out,
            stderr=self.err,
            env={},
        )
        self.runtime.realm.global_object.set(
            "require", self.runtime._internal.get("requireBuiltin")
        )

    def run(self, code: str, url: str = "[eval]") -> int:
        self.runtime.run_script(code, url=url)
        return self.runtime.run_loop()

    def close(self) -> None:
        self.runtime.loop.close()


@pytest.fixture
def make_runner(tmp_path: Path):
    runners: list[LoopRunner] = []

    def _make(cwd: Path | None = None) -> LoopRunner:
        runner = LoopRunner(cwd=cwd if cwd is not None else tmp_path)
        runners.append(runner)
        return runner

    yield _make
    for runner in runners:
        runner.close()
