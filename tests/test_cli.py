import subprocess
import sys

import pytest

import fastenough
from fastenough import execute_from_command_line


def test_execute_from_command_line_runs_the_browser(monkeypatch):
    calls = []
    monkeypatch.setattr("fastenough.browser.main", lambda argv: calls.append(argv) or 0)

    assert execute_from_command_line(["--shell", "terminal"]) == 0
    assert calls == [["--shell", "terminal"]]


@pytest.mark.parametrize("module", ["fastenough", "fastenough.browser"])
def test_module_is_runnable(module):
    result = subprocess.run(
        [sys.executable, "-m", module, "--version"],
        capture_output=True,
        text=True,
        check=True,
    )

    assert result.stdout.strip().endswith(fastenough.__version__)
