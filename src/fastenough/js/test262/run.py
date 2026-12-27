"""The test262 runner's command line (``tools/js_test262.py``; later also
``python -m fastenough.js --test262``).
"""

from __future__ import annotations

import argparse
import collections
import concurrent.futures
import multiprocessing
import os
import sys
import time
from collections.abc import Sequence
from pathlib import Path

from . import (
    TEST262_COMMIT,
    ApiExecutor,
    ExpectedFailures,
    Result,
    compare,
    find_tests,
    parse_test,
    run_test,
)

__all__ = ["main"]

#: The reference engine's expected failures, relative to a repository checkout.
DEFAULT_EXPECTED = Path("tests/js/conformance/test262_expected_failures.txt")

_CHUNK = 50


def _settle_process(memory: int | None, tz: str) -> None:
    """Give this worker its zone and memory cap, once.

    A cap turns a test that would bring the machine into the kernel's
    out-of-memory killer into a ``MemoryError``, an ordinary failure. The
    zone is pinned so that the expected failures do not depend on where they
    are run: a few ``Date`` tests fail in zones whose old offsets have
    seconds (Asia/Jakarta before 1924), in V8 too.
    """
    if tz != "host" and os.environ.get("TZ") != tz:
        os.environ["TZ"] = tz
        if hasattr(time, "tzset"):
            time.tzset()
    if memory:
        try:
            import resource
        except ImportError:  # not on Windows
            return
        limit = memory << 30
        if resource.getrlimit(resource.RLIMIT_AS)[0] != limit:
            resource.setrlimit(resource.RLIMIT_AS, (limit, limit))


def _run_chunk(
    root: str,
    paths: list[str],
    engine: str,
    steps: int | None,
    seconds: float,
    memory: int | None = None,
    tz: str = "host",
) -> list[Result]:
    from fastenough.js.api.engine import get_engine

    _settle_process(memory, tz)
    executor = ApiExecutor(get_engine(engine), steps=steps, seconds=seconds)
    results: list[Result] = []
    for path in paths:
        results.extend(run_test(Path(root), path, executor))
    return results


def _results(args: argparse.Namespace, paths: list[str]) -> list[Result]:
    root = str(args.test262)
    run = (args.engine, args.steps, args.seconds, args.memory, args.tz)
    results: list[Result] = []
    done = 0
    if args.jobs == 1:
        for start in range(0, len(paths), _CHUNK):
            chunk = paths[start : start + _CHUNK]
            results.extend(_run_chunk(root, chunk, *run))
            done += len(chunk)
            _progress(done, len(paths))
        return results
    # A worker that dies (a crash in C, the out-of-memory killer) breaks the
    # whole pool and fails every task not finished. Those files are run again
    # one at a time, each alone in the pool, so the file that kills it is
    # found and counted as failing.
    unfinished: list[str] = []
    context = multiprocessing.get_context("forkserver")
    chunks = [paths[i : i + _CHUNK] for i in range(0, len(paths), _CHUNK)]
    with concurrent.futures.ProcessPoolExecutor(args.jobs, mp_context=context) as pool:
        futures = {pool.submit(_run_chunk, root, c, *run): c for c in chunks}
        for future in concurrent.futures.as_completed(futures):
            try:
                chunk_results = future.result()
            except concurrent.futures.process.BrokenProcessPool:
                unfinished.extend(futures[future])
                continue
            results.extend(chunk_results)
            done += len({result.path for result in chunk_results})
            _progress(done, len(paths))
    pool = concurrent.futures.ProcessPoolExecutor(1, mp_context=context)
    try:
        for path in sorted(unfinished):
            try:
                results.extend(pool.submit(_run_chunk, root, [path], *run).result())
            except concurrent.futures.process.BrokenProcessPool:
                results.extend(_died(args.test262, path))
                pool.shutdown()
                pool = concurrent.futures.ProcessPoolExecutor(1, mp_context=context)
            done += 1
            _progress(done, len(paths))
    finally:
        pool.shutdown()
    return results


def _died(root: Path, path: str) -> list[Result]:
    """The results of a test whose worker process died while running it."""
    test = parse_test(path, (root / path).read_text(encoding="utf-8"))
    message = "the worker process died"
    return [Result(path, scenario, "fail", message) for scenario in test.scenarios()]


def _progress(done: int, total: int) -> None:
    if sys.stderr.isatty():
        print(f"\r{done}/{total}", end="", file=sys.stderr, flush=True)


def main(argv: Sequence[str] | None = None) -> int:
    """Run test262; the exit status is 1 when a result is not as expected."""
    parser = argparse.ArgumentParser(
        prog="js_test262",
        description=f"Run test262 (expected failures are for {TEST262_COMMIT[:8]}).",
    )
    parser.add_argument("test262", type=Path, help="a test262 checkout")
    parser.add_argument(
        "paths", nargs="*", help="files or directories in it (default: all)"
    )
    parser.add_argument("--engine", default="python")
    parser.add_argument("-j", "--jobs", type=int, default=1)
    parser.add_argument("--steps", type=int, default=20_000_000)
    parser.add_argument("--seconds", type=float, default=120.0)
    parser.add_argument(
        "--memory",
        type=int,
        default=4,
        help="address space limit of each worker in GiB (0: none; POSIX only)",
    )
    parser.add_argument(
        "--tz",
        default="UTC",
        help="the local time zone of the workers, or 'host' to keep this one",
    )
    parser.add_argument("--expected", type=Path, default=DEFAULT_EXPECTED)
    parser.add_argument(
        "--update",
        action="store_true",
        help="rewrite the expected failures for the paths run (keeps the groups)",
    )
    parser.add_argument(
        "--show", type=int, default=20, help="how many surprises to print"
    )
    args = parser.parse_args(argv)

    started = time.monotonic()
    paths = list(find_tests(args.test262, args.paths))
    results = _results(args, paths)
    results.sort(key=lambda result: result.key)
    if sys.stderr.isatty():
        print(file=sys.stderr)

    counts = collections.Counter(result.outcome for result in results)
    summary = ", ".join(f"{outcome} {counts[outcome]}" for outcome in sorted(counts))
    print(f"{len(paths)} files: {summary} ({time.monotonic() - started:.0f} s)")

    expected = ExpectedFailures.read(args.expected)
    if args.update:
        ran = {result.key for result in results}
        failing = {r.key for r in results if r.outcome not in ("pass", "skip")}
        failing |= expected.keys() - ran  # entries outside this run stay
        expected.update(failing).write(args.expected)
        print(f"wrote {args.expected}")
        return 0
    surprises, fixed = compare(results, expected.keys())
    for label, found in (("unexpected failures", surprises), ("now pass", fixed)):
        if found:
            print(f"{label}: {len(found)}")
            for result in found[: args.show]:
                print(f"  {result.key}: {result.outcome} {result.message[:200]}")
    return 1 if surprises or fixed else 0
