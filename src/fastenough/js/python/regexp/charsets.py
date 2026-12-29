"""CompileToCharSet and the character tests of CharacterSetMatcher.

A character here is a code point under ``u`` or ``v`` and a code unit
otherwise.
"""

from __future__ import annotations

from collections.abc import Callable, Generator
from functools import lru_cache

from fastenough.js.python.regexp import unicode_data
from fastenough.js.python.regexp.charset import CharSet
from fastenough.js.python.regexp.nodes import (
    Char,
    Class,
    ClassEscape,
    Node,
    Property,
    Range,
    SetOperation,
    Strings,
)
from fastenough.js.python.regexp.properties import PropertyRef, property_set
from fastenough.js.python.regexp.trampoline import run

__all__ = [
    "LINE_TERMINATORS",
    "CharTest",
    "Matching",
    "canonicalizer",
    "character_test",
    "class_contents",
    "complement",
    "literal_test",
    "word_characters",
]

LINE_TERMINATORS = frozenset("\n\r\u2028\u2029")

_ASCII_WORD = frozenset(
    b"0123456789_abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
)

# A compiled set: its single characters, and its strings of any other length.
SetResult = tuple[CharSet, frozenset[tuple[int, ...]]]
_NONE: frozenset[tuple[int, ...]] = frozenset()

#: The most answers one :class:`CharTest` remembers. A compiled pattern is
#: cached, and a subject can hold 1.1 million different characters.
MEMO_LIMIT = 8192


class CharTest(dict):
    """Whether a character (a one-character ``str``) matches: ``test[c]``.

    The answers for the first :data:`MEMO_LIMIT` characters asked about are
    remembered; others are computed each time.
    """

    __slots__ = ("compute",)

    def __init__(self, compute: Callable[[str], bool]) -> None:
        super().__init__()
        self.compute = compute

    def __missing__(self, char: str) -> bool:
        value = self.compute(char)
        if len(self) < MEMO_LIMIT:
            self[char] = value
        return value


class Matching:
    """The parts of a RegExp Record that CompileToCharSet reads."""

    __slots__ = ("ignore_case", "sets", "unicode")

    def __init__(self, ignore_case: bool, unicode: bool, sets: bool) -> None:
        self.ignore_case = ignore_case
        self.unicode = unicode
        self.sets = sets


def canonicalizer(matching: Matching) -> tuple[dict[int, int], dict]:
    """(Canonicalize as a mapping, its classes) for a case-insensitive match."""
    if matching.unicode:
        return unicode_data.case_folding(), unicode_data.case_folding_classes()
    return unicode_data.uppercase(), unicode_data.uppercase_classes()


def literal_test(code: int, matching: Matching) -> str | CharTest:
    """The test of a PatternCharacter: the string itself if only it matches."""
    if matching.ignore_case:
        mapping, classes = canonicalizer(matching)
        canonical = mapping.get(code, code)
        members = classes.get(canonical, (canonical,))
        if members != (code,):
            chars = frozenset(map(chr, members))
            return CharTest(chars.__contains__)
    return chr(code)


def character_test(charset: CharSet, matching: Matching, invert: bool) -> CharTest:
    """CharacterSetMatcher's test (sec-runtime-semantics-charactersetmatcher...)."""
    if not matching.ignore_case:
        return CharTest(lambda char: (ord(char) in charset) is not invert)
    mapping, classes = canonicalizer(matching)

    def test(char: str) -> bool:
        code = ord(char)
        canonical = mapping.get(code, code)
        members = classes.get(canonical, (canonical,))
        return any(member in charset for member in members) is not invert

    return CharTest(test)


def word_characters(matching: Matching) -> frozenset[int]:
    """WordCharacters (sec-wordcharacters)."""
    if not (matching.unicode and matching.ignore_case):
        return _ASCII_WORD
    mapping, classes = canonicalizer(matching)
    extra = set(_ASCII_WORD)
    for code in _ASCII_WORD:
        extra.update(classes.get(mapping.get(code, code), ()))
    return frozenset(extra)


def _all_characters(matching: Matching) -> CharSet:
    """AllCharacters (sec-allcharacters)."""
    if matching.sets and matching.ignore_case:
        folded = CharSet((c, c) for c in unicode_data.case_folding())
        return folded.complement(0x10FFFF)
    return CharSet([(0, 0x10FFFF if matching.unicode else 0xFFFF)])


def complement(charset: CharSet, matching: Matching) -> CharSet:
    """CharacterComplement (sec-charactercomplement)."""
    return _all_characters(matching).difference(charset)


def _maybe_fold(result: SetResult, matching: Matching) -> SetResult:
    """MaybeSimpleCaseFolding (sec-maybesimplecasefolding)."""
    if not (matching.sets and matching.ignore_case):
        return result
    charset, strings = result
    mapping = unicode_data.case_folding()
    strings = frozenset(tuple(mapping.get(c, c) for c in s) for s in strings)
    return charset.map(mapping), strings


_SPACES: CharSet | None = None


def _spaces() -> CharSet:
    """WhiteSpace and LineTerminator."""
    global _SPACES
    if _SPACES is None:
        zs = unicode_data.category("Zs").ranges()
        _SPACES = CharSet([(9, 13), (0xFEFF, 0xFEFF), (0x2028, 0x2029), *zs])
    return _SPACES


def _escape(node: ClassEscape | Property, matching: Matching) -> SetResult:
    """CompileToCharSet of CharacterClassEscape."""
    what = node.kind if isinstance(node, ClassEscape) else node.ref
    return _escape_set(
        what, node.negate, matching.ignore_case, matching.unicode, matching.sets
    )


@lru_cache(maxsize=256)
def _escape_set(
    what: str | PropertyRef,
    negate: bool,
    ignore_case: bool,
    unicode: bool,
    sets: bool,
) -> SetResult:
    """``_escape``, remembered: a pattern may repeat one escape many times.

    ``what`` is the letter of a class escape or the property of ``\\p``.
    """
    matching = Matching(ignore_case, unicode, sets)
    strings = _NONE
    if what == "d":
        charset = CharSet([(0x30, 0x39)])
    elif what == "s":
        charset = _spaces()
    elif what == "w":
        word = CharSet((c, c) for c in word_characters(matching))
        charset, strings = _maybe_fold((word, _NONE), matching)
    else:
        assert isinstance(what, tuple)
        if what[0] == "strings":
            found = unicode_data.string_property(what[1])
            charset = CharSet((s[0], s[0]) for s in found if len(s) == 1)
            strings = frozenset(s for s in found if len(s) != 1)
        else:
            charset = property_set(what)
        charset, strings = _maybe_fold((charset, strings), matching)
    if negate:
        return complement(charset, matching), _NONE
    return charset, strings


def class_contents(node: Node, matching: Matching) -> SetResult:
    """CompileToCharSet of a Class (before its negation) or an escape."""
    if isinstance(node, ClassEscape | Property):
        return _escape(node, matching)
    assert isinstance(node, Class)
    return run(_set_operation(node.contents, matching))


def _set_operation(
    node: SetOperation, matching: Matching
) -> Generator[Generator, SetResult, SetResult]:
    ranges: list[tuple[int, int]] = []
    strings: set[tuple[int, ...]] = set()
    results: list[SetResult] = []
    for operand in node.operands:
        if isinstance(operand, Class):
            result = yield _set_operation(operand.contents, matching)
            if operand.negate:
                result = complement(result[0], matching), _NONE
        elif isinstance(operand, ClassEscape | Property):
            result = _escape(operand, matching)
        elif isinstance(operand, Char):
            char = CharSet([(operand.code, operand.code)])
            result = _maybe_fold((char, _NONE), matching)
        elif isinstance(operand, Range):
            span = CharSet([(operand.low, operand.high)])
            result = _maybe_fold((span, _NONE), matching)
        else:
            assert isinstance(operand, Strings)
            single = CharSet((s[0], s[0]) for s in operand.strings if len(s) == 1)
            other = frozenset(s for s in operand.strings if len(s) != 1)
            result = _maybe_fold((single, other), matching)
        if node.operator == "union":
            ranges.extend(result[0].ranges())
            strings.update(result[1])
        else:
            results.append(result)
    if node.operator == "union":
        return CharSet(ranges), frozenset(strings)
    charset, found = results[0]
    for other_set, other_strings in results[1:]:
        if node.operator == "&&":
            charset = charset.intersection(other_set)
            found = found & other_strings
        else:
            charset = charset.difference(other_set)
            found = found - other_strings
    return charset, found
