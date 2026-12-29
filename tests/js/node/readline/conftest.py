from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest


@pytest.fixture(scope="session")
def drive():
    """``data/drive.py``, which also makes the expected results."""
    path = Path(__file__).parent / "data" / "drive.py"
    spec = importlib.util.spec_from_file_location("readline_drive", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module
