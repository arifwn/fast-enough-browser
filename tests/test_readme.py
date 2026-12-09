"""Run every Python example block in README.md so examples stay working."""

import re
from pathlib import Path

import pytest

_README = Path(__file__).resolve().parent.parent / "README.md"
_PYTHON_BLOCK_RE = re.compile(r"```python\n(.*?)```", re.DOTALL)
_BLOCKS = _PYTHON_BLOCK_RE.findall(_README.read_text(encoding="utf-8"))


@pytest.mark.parametrize(
    "source", _BLOCKS, ids=[f"block_{i}" for i in range(len(_BLOCKS))]
)
def test_readme_python_example(source: str) -> None:
    exec(compile(source, str(_README), "exec"), {})  # noqa: S102
