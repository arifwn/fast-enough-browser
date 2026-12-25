"""The engine starts from wherever ``fastenough`` is, and imports nothing else."""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import fastenough
from fastenough.sandbox import SandboxPages
from fastenough.sandbox._client import _BOOTSTRAP, _engine_command
from fastenough.sandbox._messages import TO_ENGINE, encode

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="Linux only")


def plant(path, marker):
    path.parent.mkdir(exist_ok=True)
    path.write_text(f"open({str(marker)!r}, 'a').close()\n")


@pytest.fixture
def installed(tmp_path):
    """A copy of the package in a directory that is on no path, as in a user
    site, which leaves a mark when it is imported."""
    site = tmp_path / "site"
    package = site / "fastenough"
    shutil.copytree(
        Path(fastenough.__file__).parent,
        package,
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    with (package / "__init__.py").open("a") as init:
        init.write(f"\nopen({str(tmp_path / 'copy-ran')!r}, 'a').close()\n")
    plant(site / "planted.py", tmp_path / "planted-ran")
    return package


def test_an_engine_renders_with_the_package_given(installed, tmp_path):
    pages = SandboxPages(_command=_engine_command(str(installed)))
    try:
        page = pages("http://h/", 200, [], [b"<p>hello"], lambda url: None)
        cells = page.frame_cells(20)["rows"]
        assert "hello" in "".join(cell[0] for row in cells for cell in row)
    finally:
        pages.close()
    assert (tmp_path / "copy-ran").exists()


def test_the_current_directory_is_not_imported_from(installed, tmp_path):
    cwd = tmp_path / "cwd"
    for name in ("json.py", "struct.py", "fastenough/__init__.py"):
        plant(cwd / name, tmp_path / "cwd-ran")
    messages = encode(
        TO_ENGINE, {"type": "init", "fonts": None, "memory_limit": None}
    ) + encode(TO_ENGINE, {"type": "quit"})
    done = subprocess.run(
        _engine_command(str(installed)),
        input=messages,
        check=False,
        capture_output=True,
        cwd=cwd,
        timeout=60,
    )
    assert done.returncode == 0, done.stderr
    assert b'"ready"' in done.stdout
    assert (tmp_path / "copy-ran").exists()
    assert not (tmp_path / "cwd-ran").exists()


def test_nothing_beside_the_package_can_be_imported(installed, tmp_path):
    script = _BOOTSTRAP.replace(
        "main()", "print(importlib.util.find_spec('planted'), sys.flags.no_user_site)"
    )
    done = subprocess.run(
        [sys.executable, "-I", "-c", script, str(installed)],
        capture_output=True,
        cwd=installed.parent,
        check=False,
        timeout=60,
    )
    assert done.stdout.split() == [b"None", b"1"], done.stderr
    assert not (tmp_path / "planted-ran").exists()
