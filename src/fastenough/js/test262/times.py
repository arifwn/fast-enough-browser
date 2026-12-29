"""How long each test262 file took, kept from one run to the next.

The runner starts the slowest files first, so that no worker is left alone
with a slow one at the end. The times are in the checkout, not in this
repository: they belong to one machine, and every worktree shares them.
"""

from __future__ import annotations

import json
import math
import os
from collections.abc import Iterable, Mapping
from pathlib import Path

__all__ = ["TIMES_FILE", "plan_chunks", "read_times", "write_times"]

#: The file's name in a test262 checkout.
TIMES_FILE = ".fastenough-times.json"

#: A chunk is one task of a worker: at most this many files, and no more once
#: they are expected to take this many seconds.
CHUNK_FILES = 50
CHUNK_SECONDS = 10.0

#: What a file without a time is taken to need: a full chunk of them is as
#: long as a chunk may be.
UNKNOWN_SECONDS = CHUNK_SECONDS / CHUNK_FILES


def read_times(path: Path, engine: str) -> dict[str, float]:
    """The seconds each file took on *engine*; empty when there are none.

    The times only decide an order, so a damaged file counts as no file.
    """
    times = _read(path).get(engine)
    if not isinstance(times, dict):
        return {}
    return {
        name: float(seconds)
        for name, seconds in times.items()
        if type(seconds) in (int, float) and 0 <= seconds < math.inf
    }


def write_times(path: Path, engine: str, times: Mapping[str, float]) -> None:
    """Put *times* into the file; other files' and engines' times stay."""
    data = _read(path)
    merged = read_times(path, engine) | {k: round(v, 3) for k, v in times.items()}
    data[engine] = dict(sorted(merged.items()))
    temporary = path.with_name(f"{path.name}.{os.getpid()}")
    temporary.write_text(json.dumps(data, indent=0) + "\n", encoding="utf-8")
    temporary.replace(path)


def _read(path: Path) -> dict[str, object]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return {}
    return data if isinstance(data, dict) else {}


def plan_chunks(
    paths: Iterable[str], times: Mapping[str, float], jobs: int = 1
) -> list[list[str]]:
    """*paths* in the order to run them, slowest first, cut into chunks.

    A few files are cut finer, into about four chunks for each of the *jobs*
    workers, since files without a time may be slow ones.
    """

    def seconds(path: str) -> float:
        return times.get(path, UNKNOWN_SECONDS)

    ordered = sorted(paths, key=seconds, reverse=True)  # stable: ties stay
    most = max(1, min(CHUNK_FILES, len(ordered) // (4 * jobs)))
    chunks: list[list[str]] = []
    total = math.inf
    for path in ordered:
        # A little slack: fifty times 0.2 may add up to more than ten.
        if total + seconds(path) > CHUNK_SECONDS + 1e-6 or (len(chunks[-1]) == most):
            chunks.append([])
            total = 0.0
        chunks[-1].append(path)
        total += seconds(path)
    return chunks
