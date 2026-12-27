"""The pattern parser: syntax errors and early errors, mode by mode.

``data/parse.json`` holds what Node's ``RegExp`` accepts, written by
``tools/js_regexp_oracle.mjs``.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from fastenough.js.api.strings import to_code_units
from fastenough.js.python.regexp import (
    MAX_NESTING_DEPTH,
    RegExpSyntaxError,
    validate_pattern,
)

_DATA = Path(__file__).parent / "data"


def _valid(pattern: str, flags: str) -> bool:
    try:
        validate_pattern(to_code_units(pattern), flags)
    except RegExpSyntaxError:
        return False
    return True


# Where the engine follows the specification and Node does not.
_DIFFERENT_FROM_NODE = {
    # The quantifier bounds are compared exactly; V8 clamps both to one limit.
    "a{9007199254740992,9007199254740991}": "V8 clamps huge bounds",
    "a{99999999999999999999,99999999999999999998}": "V8 clamps huge bounds",
    # PropertyValueAliases.txt lists Hrkt (Katakana_Or_Hiragana) as a Script
    # value, so ECMA-262 allows it, as an empty set; V8 rejects it.
    "\\p{sc=Hrkt}": "V8 rejects a Script value with no characters",
}


def test_validity_matches_node() -> None:
    cases = json.loads((_DATA / "parse.json").read_text(encoding="ascii"))
    assert len(cases) > 1000
    wrong = [
        (pattern, flags, expected)
        for pattern, flags, expected in cases
        if _valid(pattern, flags) is not expected
        and pattern not in _DIFFERENT_FROM_NODE
    ]
    assert not wrong


@pytest.mark.parametrize(
    ("pattern", "flags", "offset"),
    [
        ("a{2,1}", "", 1),
        ("ab)", "", 2),
        ("(ab", "", 0),
        ("*", "", 0),
        ("a|+", "", 2),
        ("x\\", "", 1),
        ("[b-a]", "", 4),
        ("[ab", "", 0),
        ("(?<a>x)(?<a>y)", "", 7),
        ("\\k<b>(?<a>x)", "", 0),
        ("(?<a>x)\\k<b>", "u", 7),
        ("\\2(a)", "u", 0),
        ("a\\p{Foo}", "u", 1),
        ("[^\\q{ab}]", "v", 0),
        ("[a&&&b]", "v", 4),
        ("(?ii:a)", "", 3),
        ("\U0001f600{", "u", 2),
        ("a", "gg", 0),
    ],
)
def test_error_offset(pattern: str, flags: str, offset: int) -> None:
    with pytest.raises(RegExpSyntaxError) as info:
        validate_pattern(to_code_units(pattern), flags)
    assert info.value.offset == offset
    assert info.value.args[0]
    assert info.value.message == info.value.args[0]


@pytest.mark.parametrize(
    ("pattern", "flags"),
    [
        ("(" * 10_000 + ")" * 10_000, ""),
        ("(" * 10_000, ""),
        ("(?=" * 10_000 + ")" * 10_000, "u"),
        ("[" * 10_000 + "]" * 10_000, "v"),
        ("[" * 100_000, "v"),
    ],
)
def test_deep_nesting_is_a_syntax_error(pattern: str, flags: str) -> None:
    with pytest.raises(RegExpSyntaxError, match="nested"):
        validate_pattern(pattern, flags)


def test_nesting_up_to_the_limit() -> None:
    validate_pattern("(" * MAX_NESTING_DEPTH + ")" * MAX_NESTING_DEPTH, "")
    validate_pattern("[" * MAX_NESTING_DEPTH + "]" * MAX_NESTING_DEPTH, "v")


def test_long_patterns_are_not_nesting() -> None:
    validate_pattern("(a)" * 5_000 + "\\5000" + "|b" * 5_000, "u")
    validate_pattern("[" + "[a]" * 5_000 + "]", "v")


def test_huge_digit_runs() -> None:
    validate_pattern("a{" + "9" * 10_000 + "}", "")
    validate_pattern("\\" + "9" * 10_000, "")
    with pytest.raises(RegExpSyntaxError):
        validate_pattern("\\" + "9" * 10_000, "u")


@pytest.mark.parametrize(
    ("pattern", "valid"),
    [
        ("(?:(?<a>x)|y)|(?<a>z)", True),
        ("(?<a>x)|(?:y|(?<a>z))", True),
        ("(?:(?<a>x)|(?<a>y))(?<a>z)", False),
        ("(?:(?<a>x)|y)(?:z|(?<a>w))", False),
        ("(?<a>x(?<a>y)|z)", False),
        ("(?:q|(?<a>x))|(?:(?<a>y)|(?<a>z))", True),
    ],
)
def test_duplicate_names(pattern: str, valid: bool) -> None:
    assert _valid(pattern, "") is valid


def test_many_groups_of_one_name_are_checked_quickly() -> None:
    validate_pattern("|".join(["(?<a>x)\\k<a>"] * 10_000), "")
