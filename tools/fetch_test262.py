"""Fetch the test262 checkout the JS runner's expected failures are for.

Usage: ``python tools/fetch_test262.py [DIR]``. Without ``DIR`` it uses
``$XDG_CACHE_HOME/fastenough/test262`` (``~/.cache/fastenough/test262``).
It makes a blobless, sparse clone of https://github.com/tc39/test262 with
only the harness and the directories the runner reads (about 120 MB), at
``fastenough.js.test262.TEST262_COMMIT``, and prints its path. Running it
again moves an existing clone to that commit.
"""

from __future__ import annotations

import argparse
import os
import subprocess
from pathlib import Path

from fastenough.js.test262 import TEST262_COMMIT, TEST_DIRECTORIES

URL = "https://github.com/tc39/test262.git"
SPARSE = ("harness", *TEST_DIRECTORIES, "LICENSE", "INTERPRETING.md")


def _default() -> Path:
    cache = os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache"
    return Path(cache) / "fastenough" / "test262"


def _git(*args: str, cwd: Path | None = None) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("directory", nargs="?", type=Path, default=_default())
    target = parser.parse_args().directory
    if not (target / ".git").exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        _git(
            "clone",
            "--filter=blob:none",
            "--no-checkout",
            "--sparse",
            URL,
            str(target),
        )
    _git("sparse-checkout", "set", "--no-cone", *(f"/{p}" for p in SPARSE), cwd=target)
    _git("fetch", "--quiet", "origin", TEST262_COMMIT, cwd=target)
    _git("checkout", "--quiet", "--detach", TEST262_COMMIT, cwd=target)
    print(target)


if __name__ == "__main__":
    main()
