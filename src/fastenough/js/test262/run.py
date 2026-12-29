"""The test262 runner's command line (``tools/js_test262.py``; later also
``python -m fastenough.js --test262``).
"""

from __future__ import annotations

import argparse
import collections
import concurrent.futures
import contextlib
import functools
import multiprocessing
import os
import sys
import time
from collections.abc import Iterator, Sequence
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
from .natives import REGEXP_UTILS, is_known_build_string, warn_unknown
from .times import TIMES_FILE, plan_chunks, read_times, write_times

__all__ = ["main"]

#: The reference engine's expected failures, relative to a repository checkout.
DEFAULT_EXPECTED = Path("tests/js/conformance/test262_expected_failures.txt")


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
        # Only the soft limit, so that a run in the caller's process can
        # give the old one back.
        soft, hard = resource.getrlimit(resource.RLIMIT_AS)
        limit = memory << 30
        if hard != resource.RLIM_INFINITY:
            limit = min(limit, hard)
        if soft != limit:
            resource.setrlimit(resource.RLIMIT_AS, (limit, hard))


def _offer_to_the_oom_killer() -> None:
    """A pool worker's start: if the machine runs out of memory, Linux is to
    stop a test worker before the user's own programs.
    """
    try:
        Path("/proc/self/oom_score_adj").write_text("1000")
    except OSError:  # no such file outside Linux
        pass


@contextlib.contextmanager
def _address_space_restored() -> Iterator[None]:
    try:
        import resource
    except ImportError:
        yield
        return
    old = resource.getrlimit(resource.RLIMIT_AS)
    try:
        yield
    finally:
        resource.setrlimit(resource.RLIMIT_AS, old)


def _run_chunk(
    root: str,
    paths: list[str],
    engine: str,
    steps: int | None,
    seconds: float,
    memory: int | None = None,
    tz: str = "host",
    original_harness: bool = False,
) -> tuple[list[Result], dict[str, float]]:
    """The results of *paths*, and the seconds each of them took."""
    from fastenough.js.api.engine import get_engine

    _settle_process(memory, tz)
    executor = ApiExecutor(
        get_engine(engine),
        steps=steps,
        seconds=seconds,
        original_harness=original_harness,
    )
    results: list[Result] = []
    times: dict[str, float] = {}
    for path in paths:
        started = time.perf_counter()
        try:
            results.extend(run_test(Path(root), path, executor))
        except MemoryError:  # outside the engine, which reports its own
            results.extend(_failed(Path(root), path, "out of memory"))
        times[path] = time.perf_counter() - started
    return results, times


def _results(
    args: argparse.Namespace, chunks: list[list[str]], times: dict[str, float]
) -> list[Result]:
    """Run *chunks* in order; each file's seconds go into *times* as it ends."""
    root = str(args.test262)
    run = (
        args.engine,
        args.steps,
        args.seconds,
        args.memory,
        args.tz,
        args.original_harness,
    )
    results: list[Result] = []
    total = sum(map(len, chunks))
    done = 0
    if args.jobs == 1:
        with _address_space_restored():
            for chunk in chunks:
                chunk_results, chunk_times = _run_chunk(root, chunk, *run)
                results.extend(chunk_results)
                times.update(chunk_times)
                done += len(chunk)
                _progress(done, total)
        return results
    # A worker that dies (a crash in C, the out-of-memory killer) breaks the
    # whole pool and fails every task not finished. Those files are run again
    # one at a time, each alone in the pool, so the file that kills it is
    # found and counted as failing.
    unfinished: list[str] = []
    context = multiprocessing.get_context("forkserver")
    new_pool = functools.partial(
        concurrent.futures.ProcessPoolExecutor,
        mp_context=context,
        initializer=_offer_to_the_oom_killer,
    )
    with new_pool(args.jobs) as pool:
        futures = {pool.submit(_run_chunk, root, c, *run): c for c in chunks}
        for future in concurrent.futures.as_completed(futures):
            try:
                chunk_results, chunk_times = future.result()
            except concurrent.futures.process.BrokenProcessPool:
                unfinished.extend(futures[future])
                continue
            results.extend(chunk_results)
            times.update(chunk_times)
            done += len(futures[future])
            _progress(done, total)
    pool = new_pool(1)
    try:
        for path in sorted(unfinished):
            try:
                future = pool.submit(_run_chunk, root, [path], *run)
                chunk_results, chunk_times = future.result()
            except concurrent.futures.process.BrokenProcessPool:
                results.extend(_died(args.test262, path))
                pool.shutdown()
                pool = new_pool(1)
            else:
                results.extend(chunk_results)
                times.update(chunk_times)
            done += 1
            _progress(done, total)
    finally:
        pool.shutdown()
    return results


def _died(root: Path, path: str) -> list[Result]:
    """The results of a test whose worker process died while running it."""
    return _failed(root, path, "the worker process died")


def _failed(root: Path, path: str, message: str) -> list[Result]:
    test = parse_test(path, (root / path).read_text(encoding="utf-8"))
    return [Result(path, scenario, "fail", message) for scenario in test.scenarios()]


def _progress(done: int, total: int) -> None:
    if sys.stderr.isatty():
        print(f"\r{done}/{total}", end="", file=sys.stderr, flush=True)


def _save_times(path: Path, engine: str, times: dict[str, float]) -> None:
    if not times:
        return
    try:
        write_times(path, engine, times)
    except OSError as error:  # a read-only checkout: the results still count
        print(f"the times were not saved: {error}", file=sys.stderr)


def _check_harness(args: argparse.Namespace) -> None:
    """Warn once here, not in every worker, about a ``regExpUtils.js`` whose
    ``buildString`` cannot be replaced.
    """
    path = args.test262 / REGEXP_UTILS
    if args.original_harness or not path.is_file():
        return
    if not is_known_build_string(path.read_bytes().decode("utf-8")):
        warn_unknown()
        args.original_harness = True


def _print_slowest(times: dict[str, float], count: int) -> None:
    slowest = sorted(times.items(), key=lambda item: item[1], reverse=True)[:count]
    if slowest:
        share = sum(seconds for _, seconds in slowest) / (sum(times.values()) or 1)
        print(f"slowest {len(slowest)} files ({share:.0%} of the time):")
        for path, seconds in slowest:
            print(f"  {seconds:7.1f} s  {path}")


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
        default=1,
        help="address space limit of each worker in GiB (0: none; POSIX only)",
    )
    parser.add_argument(
        "--tz",
        default="UTC",
        help="the local time zone of the workers, or 'host' to keep this one",
    )
    parser.add_argument(
        "--original-harness",
        action="store_true",
        help="run the harness as shipped (default: buildString is done in Python)",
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
    parser.add_argument(
        "--slowest", type=int, default=10, help="how many slow files to print"
    )
    args = parser.parse_args(argv)

    started = time.monotonic()
    paths = list(find_tests(args.test262, args.paths))
    _check_harness(args)
    times_file = args.test262 / TIMES_FILE
    chunks = plan_chunks(paths, read_times(times_file, args.engine), args.jobs)
    times: dict[str, float] = {}
    try:
        results = _results(args, chunks, times)
    finally:  # an interrupted run has times too
        _save_times(times_file, args.engine, times)
    results.sort(key=lambda result: result.key)
    if sys.stderr.isatty():
        print(file=sys.stderr)

    counts = collections.Counter(result.outcome for result in results)
    summary = ", ".join(f"{outcome} {counts[outcome]}" for outcome in sorted(counts))
    print(f"{len(paths)} files: {summary} ({time.monotonic() - started:.0f} s)")
    _print_slowest(times, args.slowest)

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
