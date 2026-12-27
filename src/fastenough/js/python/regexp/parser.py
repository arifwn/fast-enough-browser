"""The pattern parser: sec-patterns, with the Annex B grammar without ``u``/``v``.

Offsets and the source are UTF-16 code units. The functions that would recurse
on groups and nested classes are generators run by ``trampoline.run``.
"""

from __future__ import annotations

from collections.abc import Generator

from fastenough.js.api.strings import to_code_units
from fastenough.js.python.regexp import unicode_data
from fastenough.js.python.regexp.errors import RegExpSyntaxError
from fastenough.js.python.regexp.nodes import (
    Alternation,
    Assertion,
    Backreference,
    Char,
    Class,
    ClassEscape,
    Dot,
    Group,
    Look,
    Modifiers,
    Node,
    Property,
    Quantifier,
    Range,
    Sequence,
    SetOperation,
    Strings,
)
from fastenough.js.python.regexp.properties import find_property
from fastenough.js.python.regexp.trampoline import run

__all__ = ["MAX_NESTING_DEPTH", "Flags", "ParsedPattern", "parse", "parse_flags"]

MAX_NESTING_DEPTH = 256
"""How deep groups and ``v`` classes may nest; more is a syntax error."""

_DIGITS = frozenset("0123456789")
_OCTAL = frozenset("01234567")
_HEX = frozenset("0123456789abcdefABCDEF")
_LETTERS = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ")
_PROPERTY_CHARS = _LETTERS | _DIGITS | {"_"}
_SYNTAX = frozenset("^$\\.*+?()[]{}|")
_SET_SYNTAX = frozenset("()[]{}/-\\|")
_SET_PUNCTUATORS = frozenset("&-!#%,:;<=>@`~")
_SET_DOUBLE_PUNCTUATORS = frozenset(c + c for c in "&!#$%*+,.:;<=>?@^`~")
_CONTROL_ESCAPES = {"f": 12, "n": 10, "r": 13, "t": 9, "v": 11}
_MAX_COUNT = 2**53
"""Repeat counts and group numbers above this are all alike."""


class Flags:
    """The flags of a RegExp, as booleans."""

    __slots__ = (
        "dot_all",
        "global_",
        "has_indices",
        "ignore_case",
        "multiline",
        "sticky",
        "unicode",
        "unicode_sets",
    )

    def __init__(self, flags: str) -> None:
        self.has_indices = "d" in flags
        self.global_ = "g" in flags
        self.ignore_case = "i" in flags
        self.multiline = "m" in flags
        self.dot_all = "s" in flags
        self.unicode = "u" in flags
        self.unicode_sets = "v" in flags
        self.sticky = "y" in flags

    @property
    def either_unicode(self) -> bool:
        return self.unicode or self.unicode_sets


def parse_flags(flags: str) -> Flags:
    """Check a flags string (sec-regexpinitialize, steps 3 to 5)."""
    seen = set()
    for flag in flags:
        if flag not in "dgimsuvy" or flag in seen:
            raise RegExpSyntaxError(f"invalid regular expression flags {flags!r}")
        seen.add(flag)
    if "u" in seen and "v" in seen:
        raise RegExpSyntaxError("the flags u and v exclude each other")
    return Flags(flags)


class ParsedPattern:
    __slots__ = ("group_count", "group_names", "root")

    def __init__(
        self,
        root: Node,
        group_count: int,
        group_names: tuple[tuple[str, tuple[int, ...]], ...],
    ) -> None:
        self.root = root
        self.group_count = group_count
        self.group_names = group_names


def parse(source: str, flags: Flags) -> ParsedPattern:
    """ParsePattern (sec-parsepattern, amended by sec-parsepattern-annexb)."""
    return run(_Parser(source, flags).pattern())


def _count_groups(source: str, sets: bool) -> tuple[int, bool]:
    """CountLeftCapturingParensWithin the pattern, and whether it has names.

    Both are needed before parsing: ``\\2`` can refer to a later group, and
    without ``u`` the meaning of ``\\2`` and ``\\k`` depends on them. For a
    pattern that does not parse, the answers do not matter.
    """
    count = 0
    named = False
    depth = 0
    i = 0
    while i < len(source):
        c = source[i]
        if c == "\\":
            i += 2
            continue
        if depth:
            if c == "]":
                depth -= 1
            elif c == "[" and sets:
                depth += 1
        elif c == "[":
            depth = 1
        elif c == "(":
            if source[i + 1 : i + 2] != "?":
                count += 1
            elif source[i + 2 : i + 3] == "<" and source[i + 3 : i + 4] not in (
                "=",
                "!",
            ):
                count += 1
                named = True
        i += 1
    return count, named


def _count(digits: str) -> int:
    """The value of a run of decimal digits, capped at ``_MAX_COUNT``."""
    digits = digits.lstrip("0") or "0"
    if len(digits) > 17:
        return _MAX_COUNT
    return min(int(digits), _MAX_COUNT)


def _greater(first: str, second: str) -> bool:
    first = first.lstrip("0")
    second = second.lstrip("0")
    return (len(first), first) > (len(second), second)


def _is_high(code: int) -> bool:
    return 0xD800 <= code <= 0xDBFF


def _is_low(code: int) -> bool:
    return 0xDC00 <= code <= 0xDFFF


def _combine(high: int, low: int) -> int:
    return 0x10000 + ((high - 0xD800) << 10) + (low - 0xDC00)


class _Parser:
    def __init__(self, source: str, flags: Flags) -> None:
        self.source = source
        self.pos = 0
        self.unicode = flags.either_unicode  # [UnicodeMode]
        self.sets = flags.unicode_sets  # [UnicodeSetsMode]
        self.total_groups, has_names = _count_groups(source, self.sets)
        self.named = self.unicode or has_names  # [NamedCaptureGroups]
        self.group_count = 0
        self.depth = 0
        self.disjunctions = 0
        # (Disjunction, alternative) pairs enclosing the current position.
        self.path: list[tuple[int, int]] = []
        self.names: dict[str, list[int]] = {}
        self.name_trees: dict[str, dict] = {}
        self.named_references: list[Backreference] = []

    # Helpers

    def error(self, message: str, offset: int | None = None) -> RegExpSyntaxError:
        return RegExpSyntaxError(message, self.pos if offset is None else offset)

    def next_is(self, text: str) -> bool:
        return self.source.startswith(text, self.pos)

    def eat(self, text: str) -> bool:
        if self.source.startswith(text, self.pos):
            self.pos += len(text)
            return True
        return False

    def char_at(self, offset: int) -> str:
        """The code unit at ``pos + offset``, or "" past the end."""
        start = self.pos + offset
        return self.source[start : start + 1]

    def source_character(self, combine: bool) -> int:
        """Read one SourceCharacter: a code point when ``combine``."""
        code = ord(self.source[self.pos])
        self.pos += 1
        if combine and _is_high(code) and self.pos < len(self.source):
            low = ord(self.source[self.pos])
            if _is_low(low):
                self.pos += 1
                return _combine(code, low)
        return code

    def enter(self) -> None:
        self.depth += 1
        if self.depth > MAX_NESTING_DEPTH:
            raise self.error("too deeply nested")

    # Pattern, Disjunction, Alternative, Term

    def pattern(self) -> Generator[Generator, Node, ParsedPattern]:
        root = yield self.disjunction()
        if self.pos < len(self.source):
            raise self.error("unmatched ')'")
        names = {name: tuple(groups) for name, groups in self.names.items()}
        for reference in self.named_references:
            if reference.name not in names:
                raise self.error("no group has this name", reference.offset)
            reference.indices = names[reference.name]  # shared, not copied
        return ParsedPattern(root, self.group_count, tuple(names.items()))

    def disjunction(self) -> Generator[Generator, Node, Node]:
        self.disjunctions += 1
        number = self.disjunctions
        alternatives: list[Node] = []
        self.path.append((number, 0))
        while True:
            self.path[-1] = (number, len(alternatives))
            alternatives.append((yield self.alternative()))
            if not self.eat("|"):
                break
        self.path.pop()
        return alternatives[0] if len(alternatives) == 1 else Alternation(alternatives)

    def alternative(self) -> Generator[Generator, Node, Node]:
        terms: list[Node] = []
        source = self.source
        while self.pos < len(source) and source[self.pos] not in "|)":
            terms.append((yield self.term()))
        return terms[0] if len(terms) == 1 else Sequence(terms)

    def term(self) -> Generator[Generator, Node, Node]:
        before = self.group_count
        start = self.pos
        c = self.source[start]
        atom: Node
        if c in "^$":
            self.pos += 1
            return Assertion(c)
        if c == "\\":
            if self.char_at(1) in ("b", "B"):
                self.pos += 2
                return Assertion(self.source[start + 1])
            self.pos += 1
            atom = self.atom_escape()
        elif c == "(":
            atom, quantifiable = yield self.group()
            if not quantifiable:
                return atom
        elif c == "[":
            self.pos += 1
            if self.sets:
                atom = yield self.class_set()
            else:
                atom = self.character_class()
        elif c == ".":
            self.pos += 1
            atom = Dot()
        elif c in "*+?":
            raise self.error("nothing to repeat")
        elif c == "{":
            if self.unicode or self.braced_quantifier() is not None:
                raise self.error("nothing to repeat")
            self.pos += 1
            atom = Char(ord(c))
        elif c in "]}":
            if self.unicode:
                raise self.error(f"lone {c!r}")
            self.pos += 1
            atom = Char(ord(c))
        else:
            atom = Char(self.source_character(self.unicode))
        return self.quantified(atom, before)

    # Quantifiers

    def braced_quantifier(self) -> tuple[str, str | None, int] | None:
        """Match ``{n}``, ``{n,}`` or ``{n,m}`` at ``pos`` without consuming.

        Return the digits of the bounds and the length matched.
        """
        source = self.source
        end = len(source)
        i = self.pos + 1
        j = i
        while j < end and source[j] in _DIGITS:
            j += 1
        if j == i:
            return None
        low = source[i:j]
        high: str | None = low
        if j < end and source[j] == ",":
            i = j = j + 1
            while j < end and source[j] in _DIGITS:
                j += 1
            high = source[i:j] or None
        if j < end and source[j] == "}":
            return low, high, j + 1 - self.pos
        return None

    def quantified(self, atom: Node, before: int) -> Node:
        c = self.char_at(0)
        minimum = 0
        maximum: int | None = None
        if c == "*":
            self.pos += 1
        elif c == "+":
            minimum = 1
            self.pos += 1
        elif c == "?":
            maximum = 1
            self.pos += 1
        elif c == "{":
            found = self.braced_quantifier()
            if found is None:
                if self.unicode:
                    raise self.error("incomplete quantifier")
                return atom
            low, high, length = found
            if high is not None and _greater(low, high):
                raise self.error("numbers out of order in quantifier")
            minimum = _count(low)
            maximum = None if high is None else _count(high)
            self.pos += length
        else:
            return atom
        greedy = not self.eat("?")
        return Quantifier(
            atom, minimum, maximum, greedy, before, self.group_count - before
        )

    # Groups

    def group(self) -> Generator[Generator, Node, tuple[Node, bool]]:
        """A group or lookaround at ``pos``, and whether it takes a quantifier."""
        start = self.pos
        self.enter()
        self.pos += 1
        wrap = None
        quantifiable = True
        if not self.eat("?"):
            self.group_count += 1
            index = self.group_count

            def wrap(body: Node) -> Node:
                return Group(index, body)

        elif self.eat(":"):
            pass
        elif self.next_is("=") or self.next_is("!"):
            negate = self.char_at(0) == "!"
            self.pos += 1
            quantifiable = not self.unicode

            def wrap(body: Node) -> Node:
                return Look(False, negate, body)

        elif self.next_is("<=") or self.next_is("<!"):
            negate = self.char_at(1) == "!"
            self.pos += 2
            quantifiable = False

            def wrap(body: Node) -> Node:
                return Look(True, negate, body)

        elif self.next_is("<"):
            self.group_count += 1
            index = self.group_count
            self.add_name(self.group_name(), index, start)

            def wrap(body: Node) -> Node:
                return Group(index, body)

        else:
            add, remove = self.modifiers()

            def wrap(body: Node) -> Node:
                return Modifiers(add, remove, body)

        body = yield self.disjunction()
        if not self.eat(")"):
            raise self.error("unterminated group", start)
        self.depth -= 1
        return (wrap(body) if wrap else body), quantifiable

    def modifiers(self) -> tuple[str, str]:
        """``ims-ims:`` after ``(?``."""
        start = self.pos
        found = ["", ""]
        side = 0
        while True:
            c = self.char_at(0)
            if c in ("i", "m", "s"):
                if c in found[0] or c in found[1]:
                    raise self.error("repeated regular expression modifier")
                found[side] += c
            elif c == "-" and side == 0:
                side = 1
            elif c == ":":
                break
            else:
                raise self.error("invalid group", start)
            self.pos += 1
        if side and not (found[0] or found[1]):
            raise self.error("invalid group", start)
        self.pos += 1
        return found[0], found[1]

    def group_name(self) -> str:
        """``<name>`` (RegExpIdentifierName), as an engine string."""
        start = self.pos
        if not self.eat("<"):
            raise self.error("expected a group name")
        id_start = unicode_data.binary_property("ID_Start")
        id_continue = unicode_data.binary_property("ID_Continue")
        name: list[str] = []
        while not self.eat(">"):
            if self.pos >= len(self.source):
                raise self.error("unterminated group name", start)
            if self.eat("\\"):
                code = self.unicode_escape(True) if self.next_is("u") else None
                if code is None:
                    raise self.error("invalid escape in group name")
            else:
                code = self.source_character(True)
            if not name:
                valid = code in id_start or code in (0x24, 0x5F)
            else:
                valid = code in id_continue or code in (0x24, 0x200C, 0x200D)
            if not valid:
                raise self.error("invalid group name", start)
            name.append(chr(code))
        if not name:
            raise self.error("empty group name", start)
        return to_code_units("".join(name))

    def add_name(self, name: str, index: int, offset: int) -> None:
        """Record a GroupSpecifier; the same name needs MightBothParticipate false.

        The paths of the groups of one name form a tree, ``{disjunction:
        {alternative: tree}}``, so that each new group is checked against all
        the others in one walk. Two of them cannot both participate only if
        their paths first differ in the alternative of one disjunction.
        """
        groups = self.names.setdefault(name, [])
        tree = self.name_trees.setdefault(name, {})
        fresh = not groups
        for disjunction, alternative in self.path:
            if not fresh and disjunction not in tree:
                # A group ends here, or one is in another disjunction of
                # this same alternative.
                raise self.error("duplicate group name", offset)
            alternatives = tree.setdefault(disjunction, {})
            fresh = alternative not in alternatives
            tree = alternatives.setdefault(alternative, {})
        if not fresh:
            raise self.error("duplicate group name", offset)
        groups.append(index)

    # Escapes

    def atom_escape(self) -> Node:
        """AtomEscape, ``pos`` being after the backslash."""
        c = self.char_at(0)
        if not c:
            raise self.error("\\ at end of pattern", self.pos - 1)
        if c in "123456789":
            end = self.pos
            while end < len(self.source) and self.source[end] in _DIGITS:
                end += 1
            number = _count(self.source[self.pos : end])
            if number <= self.total_groups:
                offset = self.pos - 1
                self.pos = end
                return Backreference([number], None, offset)
            if self.unicode:
                raise self.error("no such group", self.pos - 1)
            return Char(self.legacy_octal())
        if c in "dDsSwW":
            self.pos += 1
            return ClassEscape(c.lower(), c.isupper())
        if c in "pP" and self.unicode:
            return self.property_escape()
        if c == "k" and self.named:
            offset = self.pos - 1
            self.pos += 1
            reference = Backreference([], self.group_name(), offset)
            self.named_references.append(reference)
            return reference
        return Char(self.character_escape(in_class=False))

    def legacy_octal(self) -> int:
        """LegacyOctalEscapeSequence, or the identity escape of 8 and 9."""
        source = self.source
        first = source[self.pos]
        self.pos += 1
        if first not in _OCTAL:
            return ord(first)
        value = int(first)
        if self.char_at(0) in _OCTAL:
            value = value * 8 + int(source[self.pos])
            self.pos += 1
            if first <= "3" and self.char_at(0) in _OCTAL:
                value = value * 8 + int(source[self.pos])
                self.pos += 1
        return value

    def character_escape(self, *, in_class: bool) -> int:
        """CharacterEscape (and the Annex B additions), after the backslash."""
        c = self.char_at(0)
        if not c:
            raise self.error("\\ at end of pattern", self.pos - 1)
        if c in _CONTROL_ESCAPES:
            self.pos += 1
            return _CONTROL_ESCAPES[c]
        if c == "c":
            letter = self.char_at(1)
            extra = in_class and not self.unicode and letter and letter in "0123456789_"
            if (letter and letter in _LETTERS) or extra:
                self.pos += 2
                return ord(letter) % 32
            if self.unicode:
                raise self.error("invalid \\c escape")
            return 0x5C  # the backslash itself; "c" is read again
        if c == "0" and self.char_at(1) not in _DIGITS:
            self.pos += 1
            return 0
        if c in _DIGITS:
            if self.unicode:
                raise self.error("invalid decimal escape")
            return self.legacy_octal()
        if c == "x":
            digits = self.source[self.pos + 1 : self.pos + 3]
            if len(digits) == 2 and _HEX.issuperset(digits):
                self.pos += 3
                return int(digits, 16)
        elif c == "u":
            code = self.unicode_escape(self.unicode)
            if code is not None:
                return code
        if self.unicode:
            if c in _SYNTAX or c == "/":
                self.pos += 1
                return ord(c)
            raise self.error("invalid escape")
        if c == "k" and self.named:
            raise self.error("invalid escape")
        self.pos += 1
        return ord(c)

    def hex4(self, start: int) -> int | None:
        digits = self.source[start : start + 4]
        if len(digits) == 4 and _HEX.issuperset(digits):
            return int(digits, 16)
        return None

    def unicode_escape(self, unicode: bool) -> int | None:
        """RegExpUnicodeEscapeSequence at the "u"; None if there is none."""
        source = self.source
        if unicode and source.startswith("u{", self.pos):
            end = self.pos + 2
            value = 0
            while end < len(source) and source[end] in _HEX:
                value = min(value * 16 + int(source[end], 16), 0x110000)
                end += 1
            if end == self.pos + 2 or source[end : end + 1] != "}" or value > 0x10FFFF:
                return None
            self.pos = end + 1
            return value
        code = self.hex4(self.pos + 1)
        if code is None:
            return None
        self.pos += 5
        if unicode and _is_high(code) and source.startswith("\\u", self.pos):
            low = self.hex4(self.pos + 2)
            if low is not None and _is_low(low):
                self.pos += 6
                return _combine(code, low)
        return code

    def property_escape(self) -> Property:
        """``p{...}`` or ``P{...}``, ``pos`` being at the letter."""
        start = self.pos - 1
        negate = self.char_at(0) == "P"
        self.pos += 1
        if not self.eat("{"):
            raise self.error("invalid property escape", start)
        name = self.property_word()
        value = self.property_word() if self.eat("=") else None
        if not self.eat("}"):
            raise self.error("invalid property escape", start)
        ref = find_property(name, value)
        if ref is None:
            raise self.error("unknown Unicode property", start)
        if ref[0] == "strings" and (negate or not self.sets):
            raise self.error("property of strings not allowed here", start)
        return Property(ref, negate)

    def property_word(self) -> str:
        start = self.pos
        while self.char_at(0) and self.source[self.pos] in _PROPERTY_CHARS:
            self.pos += 1
        return self.source[start : self.pos]

    # CharacterClass without v

    def character_class(self) -> Class:
        start = self.pos - 1
        negate = self.eat("^")
        items: list[Node] = []
        while not self.eat("]"):
            if self.pos >= len(self.source):
                raise self.error("unterminated character class", start)
            first = self.class_atom()
            if not (self.next_is("-") and self.char_at(1) not in ("]", "")):
                items.append(first)
                continue
            self.pos += 1
            second = self.class_atom()
            if isinstance(first, Char) and isinstance(second, Char):
                if first.code > second.code:
                    raise self.error("range out of order in character class")
                items.append(Range(first.code, second.code))
            elif self.unicode:
                raise self.error("character class in range")
            else:
                items.extend((first, Char(ord("-")), second))
        return Class(SetOperation("union", items), negate)

    def class_atom(self) -> Node:
        """ClassAtom without ``v``."""
        if not self.eat("\\"):
            return Char(self.source_character(self.unicode))
        c = self.char_at(0)
        if c == "b":
            self.pos += 1
            return Char(8)
        if c == "-" and self.unicode:
            self.pos += 1
            return Char(ord("-"))
        if c and c in "dDsSwW":
            self.pos += 1
            return ClassEscape(c.lower(), c.isupper())
        if c in ("p", "P") and self.unicode:
            return self.property_escape()
        return Char(self.character_escape(in_class=True))

    # ClassSetExpression, with v

    def class_set(self) -> Generator[Generator, Node, Class]:
        """``[...]`` with ``v``, ``pos`` being after the "["."""
        start = self.pos - 1
        self.enter()
        negate = self.eat("^")
        operator = "union"
        operands: list[Node] = []
        while not self.eat("]"):
            if self.pos >= len(self.source):
                raise self.error("unterminated character class", start)
            symbol = self.source[self.pos : self.pos + 2]
            if symbol in ("&&", "--"):
                # Only after one operand that is not a range, and not mixed.
                if operator != symbol:
                    if (
                        operator != "union"
                        or len(operands) != 1
                        or isinstance(operands[0], Range)
                    ):
                        raise self.error("invalid set operation")
                    operator = symbol
                self.pos += 2
                if (symbol == "&&" and self.next_is("&")) or self.next_is("]"):
                    raise self.error("invalid set operation")
                operands.append((yield self.set_operand(ranges=False)))
            elif operator != "union":
                raise self.error("invalid set operation")
            else:
                operands.append((yield self.set_operand(ranges=True)))
        self.depth -= 1
        if operator == "union":
            strings = any(map(_may_contain_strings, operands))
        elif operator == "&&":
            strings = all(map(_may_contain_strings, operands))
        else:
            strings = _may_contain_strings(operands[0])
        if negate and strings:
            raise self.error("negated class may contain strings", start)
        return Class(SetOperation(operator, operands, strings), negate)

    def set_operand(self, *, ranges: bool) -> Generator[Generator, Node, Node]:
        """ClassSetOperand, or ClassSetRange when ``ranges``."""
        if self.pos >= len(self.source):
            raise self.error("unterminated character class")
        if self.eat("["):
            return (yield self.class_set())
        if self.next_is("\\"):
            c = self.char_at(1)
            if c == "q":
                self.pos += 2
                return self.class_strings()
            if c and c in "dDsSwW":
                self.pos += 2
                return ClassEscape(c.lower(), c.isupper())
            if c in ("p", "P"):
                self.pos += 1
                return self.property_escape()
        first = self.class_set_character()
        if ranges and self.next_is("-") and not self.next_is("--"):
            self.pos += 1
            second = self.class_set_character()
            if first > second:
                raise self.error("range out of order in character class")
            return Range(first, second)
        return Char(first)

    def class_set_character(self) -> int:
        c = self.char_at(0)
        if not c:
            raise self.error("unterminated character class")
        if self.source[self.pos : self.pos + 2] in _SET_DOUBLE_PUNCTUATORS:
            raise self.error("reserved double punctuator in character class")
        if c == "\\":
            self.pos += 1
            escaped = self.char_at(0)
            if escaped == "b":
                self.pos += 1
                return 8
            if escaped and escaped in _SET_PUNCTUATORS:
                self.pos += 1
                return ord(escaped)
            return self.character_escape(in_class=True)
        if c in _SET_SYNTAX:
            raise self.error(f"{c!r} must be escaped in a character class")
        return self.source_character(True)

    def class_strings(self) -> Strings:
        """ClassStringDisjunction, ``pos`` being after "\\q"."""
        start = self.pos - 2
        if not self.eat("{"):
            raise self.error("invalid escape", start)
        strings: list[tuple[int, ...]] = []
        current: list[int] = []
        while not self.eat("}"):
            if self.eat("|"):
                strings.append(tuple(current))
                current = []
            elif self.pos >= len(self.source):
                raise self.error("unterminated \\q", start)
            else:
                current.append(self.class_set_character())
        strings.append(tuple(current))
        return Strings(strings)


def _may_contain_strings(node: Node) -> bool:
    """MayContainStrings (sec-static-semantics-maycontainstrings)."""
    if isinstance(node, Property):
        return node.ref[0] == "strings"
    if isinstance(node, Strings):
        return any(len(string) != 1 for string in node.strings)
    if isinstance(node, Class):
        return not node.negate and node.contents.contains_strings
    return False
