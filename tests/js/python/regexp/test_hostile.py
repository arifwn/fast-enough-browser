"""Patterns and subjects meant to hang or crash the matcher."""

from __future__ import annotations

import time

import pytest

from fastenough.js.python.regexp import compile_pattern
from fastenough.js.python.regexp.matcher import CHARGE_EVERY


class _Stop(Exception):
    pass


class _Budget:
    def __init__(self, limit: int | None = None) -> None:
        self.limit = limit
        self.total = 0
        self.charges: list[int] = []

    def charge(self, steps: int) -> None:
        self.total += steps
        self.charges.append(steps)
        if self.limit is not None and self.total > self.limit:
            raise _Stop


@pytest.mark.parametrize(
    ("source", "flags", "subject", "harmless"),
    [
        ("(a+)+$", "", "a" * 30 + "!", "aaa"),
        ("(a|a)*b", "", "a" * 30, "aab"),
        ("(a|a)*b", "u", "a" * 30, "aab"),
        ("(?=(a+)+$)x", "", "a" * 30 + "!", ""),
        ("(?<=^(a+)+)x", "", "!" + "a" * 30 + "x", "ax"),
        ("(?:a*)*(?:a*)*(?:a*)*(?:a*)*(?:a*)*b", "i", "a" * 100, "ab"),
        (r"(a)\1*(a)\2*(a)\3*(a)\4*(a)\5*b", "", "a" * 100, "aaaaab"),
        (r"[\q{a|aa}]*b", "v", "a" * 60, "aab"),
        ("((a){0,100}){100000}", "", "a" * 30, ""),
        ("(?:a|){9007199254740991}", "", "", ""),
    ],
)
def test_budget_stops_the_match(
    source: str, flags: str, subject: str, harmless: str
) -> None:
    pattern = compile_pattern(source, flags)
    budget = _Budget(100_000)
    started = time.perf_counter()
    with pytest.raises(_Stop):
        pattern.exec(subject, 0, budget=budget)
    assert time.perf_counter() - started < 2.0
    assert max(budget.charges) < 4 * CHARGE_EVERY
    # The pattern is as good as new.
    if source != "(?:a|){9007199254740991}":
        again = pattern.exec(harmless, 0, budget=_Budget(10_000_000))
        fresh = compile_pattern(source, flags).exec(harmless, 0)
        assert (again and again.captures) == (fresh and fresh.captures)


@pytest.mark.parametrize(
    ("source", "flags", "subject"),
    [
        # One instruction that does much work: a long string of a class, and a
        # long backreference compared character by character.
        (r"[\q{" + "a" * 50_000 + r"b|a}]*c", "v", "a" * 100_000),
        ("^(a{100000})\\1", "i", "a" * 199_999 + "b"),
    ],
)
def test_expensive_instructions_are_charged(
    source: str, flags: str, subject: str
) -> None:
    pattern = compile_pattern(source, flags)
    started = time.perf_counter()
    with pytest.raises(_Stop):
        pattern.match(subject, 0, budget=_Budget(100_000))
    assert time.perf_counter() - started < 2.0


def test_correct_after_an_interrupted_match() -> None:
    pattern = compile_pattern("(a+)+$", "")
    with pytest.raises(_Stop):
        pattern.match("a" * 30 + "!", 0, budget=_Budget(1_000))
    assert pattern.match("aaaa", 0).captures == ((0, 4), (0, 4))


def test_every_call_charges() -> None:
    budget = _Budget()
    pattern = compile_pattern("b", "")
    assert pattern.exec("ab", 0, budget=budget)
    assert pattern.exec("aa", 0, budget=budget) is None
    assert pattern.match("b", 0, budget=budget)
    assert len(budget.charges) == 3
    assert all(budget.charges)


@pytest.mark.parametrize(
    "source",
    [
        "(?:)*",
        "(?:)+",
        "(?:){1000000000}",
        "(?:^)*",
        "(?:\\b|$)*",
        "()*",
        "(a*)*",
        "(a*?)*",
        "(?:a*|b*)*",
        "(?:(?=a))*",
        "(?:(?!a))*",
        "(a|b|)*?c",
        "(?:(?:(?:)*)*)*",
        r"(?:\1())*",
    ],
)
def test_empty_loops_end(source: str) -> None:
    budget = _Budget(100_000)
    compile_pattern(source, "").exec("aaab", 0, budget=budget)


def test_huge_repetitions_of_a_group_fail_fast() -> None:
    budget = _Budget(100_000)
    pattern = compile_pattern("(ab){1000000}", "")
    assert pattern.exec("ab" * 100, 0, budget=budget) is None
    assert compile_pattern("((a{1000}){1000}){1000}", "").match("aaa", 0) is None


@pytest.mark.slow
def test_a_million_repetitions_of_a_group() -> None:
    pattern = compile_pattern("(?:ab){500000}", "")
    assert pattern.match("ab" * 500_000, 0).end == 1_000_000


@pytest.mark.parametrize(
    ("source", "flags", "start"),
    [
        ("needle", "", 1_000_000),
        ("needle", "i", 1_000_000),
        (r"\d+x", "", None),
        ("[^a]", "u", 1_000_000),
        ("needle$", "m", 1_000_000),
        ("a*needle", "", 0),
    ],
)
@pytest.mark.slow
def test_a_megabyte_subject(source: str, flags: str, start: int | None) -> None:
    subject = "a" * 1_000_000 + "needle"
    match = compile_pattern(source, flags).exec(subject, 0, budget=_Budget())
    if source == "[^a]":
        assert match.start == 1_000_000
    else:
        assert (match and match.start) == start


def test_skipping_charges_as_it_goes() -> None:
    pattern = compile_pattern("[x]", "")
    with pytest.raises(_Stop):
        pattern.exec("a" * 1_000_000, 0, budget=_Budget(2_000))


def test_failing_backreference_is_charged() -> None:
    budget = _Budget()
    pattern = compile_pattern(r"^(a{1000})\1", "")
    assert pattern.match("a" * 1999 + "b", 0, budget=budget) is None
    assert budget.total > 1000 + 50


def test_backreference_under_i_costs_a_step_a_character() -> None:
    budget = _Budget()
    pattern = compile_pattern(r"^(a{1000})\1", "i")
    assert pattern.match("a" * 2000, 0, budget=budget)
    assert budget.total > 2000
