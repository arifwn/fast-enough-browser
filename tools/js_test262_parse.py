"""Run the JavaScript parser over a checkout of test262.

Usage: ``python tools/js_test262_parse.py TEST262 [SUBDIR ...] [--show N]``.
Tests with ``negative: phase: parse`` must raise ``JSSyntaxError``; all others
must parse, in sloppy and strict mode as their flags say. Tests that need a
feature outside ES2025 and Annex B are skipped. The regular expression engine
is not connected, so pattern errors are counted apart.
"""

from __future__ import annotations

import argparse
import collections
import re
import time
from pathlib import Path

from fastenough.js.api.strings import to_code_units
from fastenough.js.python.parser import JSSyntaxError, parse_module, parse_script

# Proposals after ES2025 that test262 tags with a feature name.
_NOT_ES2025 = frozenset(
    "source-phase-imports source-phase-imports-module-source import-defer "  # noqa: SIM905
    "decorators explicit-resource-management import-bytes import-text "
    "immutable-arraybuffer".split()
)
_FRONT_MATTER = re.compile(r"/\*---(.*?)---\*/", re.DOTALL)


def _list(header: str, key: str) -> set[str]:
    """A YAML list, written inline or one item per line."""
    match = re.search(
        rf"^{key}:[ \t]*(\[.*?\]|(?:\n[ \t]+- .*)+)", header, re.MULTILINE
    )
    if not match:
        return set()
    return set(re.findall(r"[\w.-]+", match.group(1).replace("\n  - ", " ")))


def cases(path: Path):
    """``(mode, must_fail, parse)`` for each variant of a test, or nothing."""
    text = path.read_bytes().decode("utf-8")
    match = _FRONT_MATTER.search(text)
    header = match.group(1) if match else ""
    flags = _list(header, "flags")
    if _list(header, "features") & _NOT_ES2025:
        return
    negative = re.search(
        r"^negative:[ \t]*(?:\n[ \t]+.*)*?\n[ \t]+phase: *parse", header, re.MULTILINE
    )
    source = to_code_units(text)
    if "module" in flags:
        yield "module", bool(negative), lambda: parse_module(source)
        return
    if "onlyStrict" not in flags:
        yield "sloppy", bool(negative), lambda: parse_script(source)
    if not flags & {"noStrict", "raw"}:
        yield "strict", bool(negative), lambda: parse_script(source, strict=True)


def run(path: Path) -> list[str]:
    """The causes of failure of one test file (empty when it passes)."""
    failures = []
    for mode, must_fail, parse in cases(path):
        try:
            parse()
        except JSSyntaxError as error:
            if not must_fail:
                failures.append(f"{mode}: rejected: {error.message}")
        except Exception as error:  # noqa: BLE001 (a crash is a result)
            failures.append(f"{mode}: crash {type(error).__name__}: {error}")
        else:
            if must_fail:
                pattern = "RegExp" in str(path) or "regexp" in str(path)
                failures.append(f"{mode}: accepted{' (regexp pattern)' * pattern}")
    return failures


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.partition("\n")[0])
    parser.add_argument("test262", type=Path)
    parser.add_argument("subdirectories", nargs="*", default=["language"])
    parser.add_argument("--show", type=int, default=0, help="failures to list")
    args = parser.parse_args()
    start = time.time()
    passed = skipped = 0
    failed: list[tuple[Path, list[str]]] = []
    for sub in args.subdirectories:
        for path in sorted((args.test262 / "test" / sub).rglob("*.js")):
            if "_FIXTURE" in path.name:
                continue
            if not any(True for _ in cases(path)):
                skipped += 1
                continue
            failures = run(path)
            if failures:
                failed.append((path, failures))
            else:
                passed += 1
    print(
        f"passed {passed}, failed {len(failed)}, skipped {skipped} "
        f"({time.time() - start:.0f} s)"
    )
    causes = collections.Counter(f[0].split(": ", 1)[1][:70] for _, f in failed)
    for cause, count in causes.most_common(40):
        print(f"{count:6} {cause}")
    for path, failures in failed[: args.show]:
        print(path.relative_to(args.test262 / "test"), failures[0])


if __name__ == "__main__":
    main()
