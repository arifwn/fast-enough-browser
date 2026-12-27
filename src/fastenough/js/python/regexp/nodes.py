"""The parse tree of a pattern (the productions of sec-patterns).

A character is a code point under ``u`` or ``v`` and a code unit otherwise.
Flags are not applied here: the same class can match different characters
inside a ``(?i:...)`` group, so the compiler builds character sets.
"""

from __future__ import annotations

from fastenough.js.python.regexp.properties import PropertyRef

__all__ = [
    "Alternation",
    "Assertion",
    "Backreference",
    "Char",
    "Class",
    "ClassEscape",
    "Dot",
    "Group",
    "Look",
    "Modifiers",
    "Node",
    "Property",
    "Quantifier",
    "Range",
    "Sequence",
    "SetOperation",
    "Strings",
]


class Node:
    __slots__ = ()


class Sequence(Node):
    """An Alternative: terms matched one after the other (none if empty)."""

    __slots__ = ("terms",)

    def __init__(self, terms: list[Node]) -> None:
        self.terms = terms


class Alternation(Node):
    """A Disjunction of two or more alternatives."""

    __slots__ = ("alternatives",)

    def __init__(self, alternatives: list[Node]) -> None:
        self.alternatives = alternatives


class Char(Node):
    """One literal character, also a member of a class."""

    __slots__ = ("code",)

    def __init__(self, code: int) -> None:
        self.code = code


class Range(Node):
    """A character range inside a class."""

    __slots__ = ("high", "low")

    def __init__(self, low: int, high: int) -> None:
        self.low = low
        self.high = high


class Dot(Node):
    __slots__ = ()


class ClassEscape(Node):
    """``\\d``, ``\\s``, ``\\w`` (``kind``), upper case when ``negate``."""

    __slots__ = ("kind", "negate")

    def __init__(self, kind: str, negate: bool) -> None:
        self.kind = kind
        self.negate = negate


class Property(Node):
    """``\\p{...}``, or ``\\P{...}`` when ``negate``."""

    __slots__ = ("negate", "ref")

    def __init__(self, ref: PropertyRef, negate: bool) -> None:
        self.ref = ref
        self.negate = negate


class Strings(Node):
    """``\\q{...}``: strings of characters, possibly empty or one long."""

    __slots__ = ("strings",)

    def __init__(self, strings: list[tuple[int, ...]]) -> None:
        self.strings = strings


class SetOperation(Node):
    """The contents of a ``v`` class: union, intersection or subtraction."""

    __slots__ = ("contains_strings", "operands", "operator")

    def __init__(
        self, operator: str, operands: list[Node], contains_strings: bool = False
    ) -> None:
        self.operator = operator  # "union", "&&" or "--"
        self.operands = operands
        self.contains_strings = contains_strings  # MayContainStrings


class Class(Node):
    """``[...]``: ``contents`` is a union (a ``SetOperation``)."""

    __slots__ = ("contents", "negate")

    def __init__(self, contents: SetOperation, negate: bool) -> None:
        self.contents = contents
        self.negate = negate


class Assertion(Node):
    """``^``, ``$``, ``\\b`` or ``\\B`` (``kind`` is "^", "$", "b", "B")."""

    __slots__ = ("kind",)

    def __init__(self, kind: str) -> None:
        self.kind = kind


class Group(Node):
    """A capturing group; ``index`` counts from 1."""

    __slots__ = ("body", "index")

    def __init__(self, index: int, body: Node) -> None:
        self.index = index
        self.body = body


class Modifiers(Node):
    """``(?ims-ims:...)``; also plain ``(?:...)`` with nothing added."""

    __slots__ = ("add", "body", "remove")

    def __init__(self, add: str, remove: str, body: Node) -> None:
        self.add = add
        self.remove = remove
        self.body = body


class Look(Node):
    """A lookahead, or lookbehind when ``behind``."""

    __slots__ = ("behind", "body", "negate")

    def __init__(self, behind: bool, negate: bool, body: Node) -> None:
        self.behind = behind
        self.negate = negate
        self.body = body


class Backreference(Node):
    """``\\1`` or ``\\k<name>``.

    ``indices`` are the groups referred to; a name can stand for several.
    """

    __slots__ = ("indices", "name", "offset")

    def __init__(
        self, indices: list[int] | tuple[int, ...], name: str | None, offset: int
    ) -> None:
        self.indices = indices
        self.name = name
        self.offset = offset


class Quantifier(Node):
    """``body`` repeated. ``max`` is None for no limit.

    ``first_group`` and ``group_count`` describe the capturing groups inside
    ``body`` (parenIndex and parenCount of RepeatMatcher).
    """

    __slots__ = ("body", "first_group", "greedy", "group_count", "max", "min")

    def __init__(
        self,
        body: Node,
        minimum: int,
        maximum: int | None,
        greedy: bool,
        first_group: int,
        group_count: int,
    ) -> None:
        self.body = body
        self.min = minimum
        self.max = maximum
        self.greedy = greedy
        self.first_group = first_group
        self.group_count = group_count
