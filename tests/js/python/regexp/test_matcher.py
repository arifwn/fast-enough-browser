"""The matcher, compared with Node's ``RegExp.prototype.exec``.

``data/match.json`` is written by ``tools/js_regexp_oracle.mjs``.
"""

from __future__ import annotations

import json
from functools import cache
from pathlib import Path

import pytest

from fastenough.js.api.strings import to_code_units
from fastenough.js.python.regexp import Pattern, compile_pattern

_DATA = Path(__file__).parent / "data"

# Where the engine follows the specification and V8 does not:
# (pattern, flags) to the reason.
_DIFFERENT_FROM_NODE = {
    # With u or v the input is a list of code points, so no match can start
    # inside a surrogate pair; V8 finds \B there.
    (r"\B", "u"): "V8 matches \\B inside a surrogate pair",
    # CharacterSetMatcher compares through Canonicalize, so U+017F and U+212A
    # are in a case-insensitive \p{ASCII}; V8 treats ASCII differently.
    (r"\p{ASCII}", "iv"): "V8 does not fold \\p{ASCII}",
    (r"[\p{ASCII}--1]", "iv"): "V8 does not fold \\p{ASCII}",
    # The single characters of a class with strings are folded like any other.
    (r"[[\q{AB|k}]x]", "iv"): "V8 does not fold them when a class has strings",
}


def _cases() -> list:
    return json.loads((_DATA / "match.json").read_text(encoding="ascii"))


@cache
def _compile(pattern: str, flags: str) -> Pattern:
    return compile_pattern(to_code_units(pattern), flags)


def _run(pattern: str, flags: str, subject: str, start: int) -> list | None:
    match = _compile(pattern, flags).exec(to_code_units(subject), start)
    if match is None:
        return None
    return [None if c is None else list(c) for c in match.captures]


def test_matches_node() -> None:
    cases = _cases()
    assert len(cases) > 1500
    wrong = []
    differences = set()
    for pattern, flags, subject, start, expected in cases:
        found = _run(pattern, flags, subject, start)
        if found != expected:
            if (pattern, flags) in _DIFFERENT_FROM_NODE:
                differences.add((pattern, flags))
            else:
                wrong.append((pattern, flags, subject, start, found, expected))
    assert not wrong[:10], len(wrong)
    # Every listed difference still shows, so the list cannot go stale.
    assert differences == set(_DIFFERENT_FROM_NODE)


@pytest.mark.parametrize(
    ("pattern", "flags", "subject", "start", "captures"),
    [
        ("(z)((a+)?(b+)?(c))*", "", "zaacbbbcac", 0,
         [(0, 10), (0, 1), (8, 10), (8, 9), None, (9, 10)]),
        ("(a*)*b", "", "b", 0, [(0, 1), None]),
        (r"(?<=(\d+)(\d+))$", "", "1053", 0, [(4, 4), (0, 1), (1, 4)]),
        # A lastIndex inside a pair stands for the start of the pair.
        (".", "u", "\U0001f600", 1, [(0, 2)]),
        (".", "uy", "\U0001f600", 1, [(0, 2)]),
        (".", "", "\U0001f600", 1, [(1, 2)]),
    ],
)  # fmt: skip
def test_exec(
    pattern: str, flags: str, subject: str, start: int, captures: list
) -> None:
    match = compile_pattern(to_code_units(pattern), flags).exec(
        to_code_units(subject), start
    )
    assert list(match.captures) == captures
    assert (match.start, match.end) == captures[0]


def test_match_starts_exactly_at_the_index() -> None:
    pattern = compile_pattern("b+", "")
    assert pattern.match("abbb", 0) is None
    assert pattern.match("abbb", 1).captures == ((1, 4),)
    assert pattern.match("abbb", 2).captures == ((2, 4),)
    assert pattern.match("abbb", 4) is None
    assert pattern.match("abbb", 5) is None
    assert pattern.exec("abbb", 5) is None
    with pytest.raises(ValueError, match="negative"):
        pattern.match("abbb", -1)


def test_match_inside_a_pair_with_u() -> None:
    subject = to_code_units("\U0001f600")
    assert compile_pattern(".", "u").match(subject, 1).captures == ((0, 2),)
    assert compile_pattern(".", "").match(subject, 1).captures == ((1, 2),)


def test_group_names_and_count() -> None:
    pattern = compile_pattern(r"(?<y>a)|(b)(?<x>c)|(?<y>d)", "")
    assert pattern.group_count == 4
    assert pattern.group_names == (("y", (1, 4)), ("x", (3,)))
    assert compile_pattern("a", "").group_names == ()


def test_group_names_are_engine_strings() -> None:
    pattern = compile_pattern(to_code_units("(?<\U0001d49c>x)"), "")
    assert pattern.group_names == ((to_code_units("\U0001d49c"), (1,)),)


@pytest.mark.parametrize(
    ("pattern", "matches"),
    [
        ("(a|b)*c", True),
        ("(?:a|b)*c", True),
        ("(a)*?c", True),
        ("(?:(a)|b)+c", True),
        ("((?=a)a)*c", True),
        ("(?:(?<=a|b).)*c", False),  # nothing is before the first character
    ],
)
@pytest.mark.slow
def test_long_subject_needs_no_recursion(pattern: str, matches: bool) -> None:
    subject = "a" * 100_000 + "c"
    match = compile_pattern(pattern, "").match(subject, 0)
    assert (match is not None) is matches
    assert match is None or match.end == len(subject)


@pytest.mark.slow
def test_million_repetitions_of_a_group() -> None:
    subject = "ab" * 500_000 + "c"
    match = compile_pattern("(a|b)*c", "").match(subject, 0)
    assert match.captures == ((0, 1_000_001), (999_999, 1_000_000))


def test_deeply_nested_pattern_matches() -> None:
    pattern = compile_pattern("(" * 256 + "a" + ")*" * 256, "")
    assert pattern.match("aaa", 0).end == 3


def test_long_sequences() -> None:
    assert compile_pattern("(a)" * 3_000, "").match("a" * 3_000, 0).end == 3_000
    assert compile_pattern("x|" * 3_000 + "y", "").exec("zy", 0).start == 1


def test_a_cached_pattern_remembers_a_bounded_number_of_characters():
    """A subject of all of Unicode must not stay in the pattern's memos."""
    from fastenough.js.python.regexp import charsets

    pattern = compile_pattern(r"^\P{ASCII}+$", "u")
    subject = to_code_units("".join(map(chr, range(0x10000, 0x18000))))
    for _ in range(2):
        assert pattern.match(subject, 0) is not None
        assert pattern.match(subject + "a", 0) is None
    memos = [
        instruction[1]
        for instruction in pattern._program.code
        if len(instruction) > 1 and isinstance(instruction[1], charsets.CharTest)
    ]
    assert [len(memo) for memo in memos] == [charsets.MEMO_LIMIT]
