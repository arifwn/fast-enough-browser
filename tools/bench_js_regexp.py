"""Time the JavaScript regular expression engine on typical patterns.

Usage:

    python tools/bench_js_regexp.py [--size KB] [--profile NAME]

Each pattern finds every match in a generated text, as a global ``RegExp``
would, and prints the matches, steps per second and MB of subject per second
(a subject of ASCII text, one byte per character).
"""

from __future__ import annotations

import argparse
import cProfile
import pstats
import random
import time

from fastenough.js.python.regexp import compile_pattern

CASES = {
    "literal": ("needle", ""),
    "email": (r"[\w.+-]+@[\w-]+\.[a-z]{2,}", ""),
    "words": (r"\S+", ""),
    "word-boundary": (r"\b\w+\b", ""),
    "digits": (r"\d+", ""),
    "ignore-case": ("lorem ipsum", "i"),
    "alternation": ("(?:lorem|ipsum|dolor) (\\w+)", ""),
    "backtracking": (r"(\w+)\s(\w+)@", ""),
    "unicode-class": (r"\p{Lu}\p{L}*", "u"),
}

_WORDS = (  # noqa: SIM905
    "lorem ipsum dolor sit amet consectetur adipiscing elit Lorem Ipsum 42 2026 "
    "needle john.doe@example.com x@y.org , . the a of and"
).split()


def make_subject(size: int) -> str:
    rng = random.Random(1)
    parts = []
    length = 0
    while length < size:
        word = rng.choice(_WORDS)
        parts.append(word)
        length += len(word) + 1
    return " ".join(parts)[:size]


class _Counter:
    steps = 0

    def charge(self, steps: int) -> None:
        self.steps += steps


def find_all(source: str, flags: str, subject: str) -> tuple[int, int, float]:
    pattern = compile_pattern(source, flags)
    budget = _Counter()
    found = 0
    index = 0
    started = time.perf_counter()
    while index <= len(subject):
        match = pattern.exec(subject, index, budget=budget)
        if match is None:
            break
        found += 1
        index = match.end if match.end > match.start else match.end + 1
    return found, budget.steps, time.perf_counter() - started


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description="Benchmark the regexp engine.")
    parser.add_argument("--size", type=int, default=300, help="subject size in KB")
    parser.add_argument("--profile", choices=CASES, help="profile one case")
    args = parser.parse_args(argv)
    subject = make_subject(args.size * 1000)

    if args.profile:
        profile = cProfile.Profile()
        profile.runcall(find_all, *CASES[args.profile], subject)
        pstats.Stats(profile).sort_stats("tottime").print_stats(8)
        return

    print(f"subject: {len(subject) / 1e6:.2f} MB")
    print(f"{'case':15}{'matches':>9}{'seconds':>9}{'Msteps/s':>10}{'MB/s':>8}")
    for name, (source, flags) in CASES.items():
        found, steps, seconds = find_all(source, flags, subject)
        print(
            f"{name:15}{found:9}{seconds:9.3f}{steps / seconds / 1e6:10.2f}"
            f"{len(subject) / seconds / 1e6:8.2f}"
        )


if __name__ == "__main__":
    main()
