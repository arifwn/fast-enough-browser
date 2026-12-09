"""``@supports`` conditions and ``CSS.supports()``.

This module parses a ``<supports-condition>`` (CSS Conditional Rules 3, with
the ``selector()`` extension from level 4) and evaluates it once. Support does
not depend on the document or the viewport, so a parsed condition carries its
boolean result in :attr:`SupportsCondition.matches`.

The grammar is the one in the spec::

    <supports-condition> = not <supports-in-parens>
                         | <supports-in-parens> [ and <supports-in-parens> ]*
                         | <supports-in-parens> [ or <supports-in-parens> ]*
    <supports-in-parens> = ( <supports-condition> ) | <supports-feature>
                         | <general-enclosed>
    <supports-feature>   = selector( <complex-selector> ) | ( <declaration> )
    <general-enclosed>   = [ <function-token> <any-value>? ) ]
                         | ( <any-value>? )

Unlike media queries there is no unknown value: :class:`_GeneralEnclosed` is
simply false, so ``not (anything unknown)`` is true. A prelude that does not
match the grammar, including one nested deeper than
:data:`MAX_CONDITION_DEPTH`, is invalid and the caller drops the whole rule.

``css.supports`` is the ``CSS.supports()`` algorithm. The one-argument form
tries the text as a condition and then wrapped in parentheses; the
two-argument form checks a property and value without the cascade.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from . import parser, properties, selectors, tokenizer

__all__ = [
    "MAX_CONDITION_DEPTH",
    "SupportsCondition",
    "parse_supports_condition",
    "supports",
]

# How deep conditions may nest. Every ``( ... )`` term, function and ``not``
# counts one level; deeper input is invalid, as an implementation limit.
MAX_CONDITION_DEPTH = 32

# Sentinel returned by the parser when the depth limit is hit. It must not be
# treated as <general-enclosed>: the whole condition is invalid.
_TOO_DEEP = object()

_MISSING = object()


# ---------------------------------------------------------------------------
# Evaluation nodes
# ---------------------------------------------------------------------------


class _Parens:
    """A ``( ... )`` term wrapping a nested condition."""

    __slots__ = ("child",)

    def __init__(self, child):
        self.child = child

    def __str__(self):
        return f"({self.child})"

    def __repr__(self):
        return f"_Parens({self.child!r})"

    def evaluate(self):
        return self.child.evaluate()


class _GeneralEnclosed:
    """An unrecognized parenthesized or functional term; always false."""

    __slots__ = ("text",)

    def __init__(self, text):
        self.text = text

    def __str__(self):
        return self.text

    def __repr__(self):
        return f"_GeneralEnclosed({self.text!r})"

    def evaluate(self):
        return False


class _Declaration:
    """A supported or unsupported ``( property: value )`` term."""

    __slots__ = ("supported", "text")

    def __init__(self, text, supported):
        self.text = text
        self.supported = supported

    def __str__(self):
        return f"({self.text})"

    def __repr__(self):
        return f"_Declaration({self.text!r}, {self.supported!r})"

    def evaluate(self):
        return self.supported


class _SelectorFunction:
    """A ``selector( <complex-selector> )`` term."""

    __slots__ = ("supported", "text")

    def __init__(self, text, supported):
        self.text = text
        self.supported = supported

    def __str__(self):
        return f"selector({self.text})"

    def __repr__(self):
        return f"_SelectorFunction({self.text!r}, {self.supported!r})"

    def evaluate(self):
        return self.supported


class _Not:
    __slots__ = ("term",)

    def __init__(self, term):
        self.term = term

    def __str__(self):
        return f"not {self.term}"

    def __repr__(self):
        return f"_Not({self.term!r})"

    def evaluate(self):
        return not self.term.evaluate()


class _And:
    __slots__ = ("terms",)

    def __init__(self, terms):
        self.terms = tuple(terms)

    def __str__(self):
        return " and ".join(str(term) for term in self.terms)

    def __repr__(self):
        return f"_And({self.terms!r})"

    def evaluate(self):
        return all(term.evaluate() for term in self.terms)


class _Or:
    __slots__ = ("terms",)

    def __init__(self, terms):
        self.terms = tuple(terms)

    def __str__(self):
        return " or ".join(str(term) for term in self.terms)

    def __repr__(self):
        return f"_Or({self.terms!r})"

    def evaluate(self):
        return any(term.evaluate() for term in self.terms)


class SupportsCondition:
    """A parsed ``<supports-condition>``.

    ``matches`` is the boolean result, evaluated once at parse time because
    support does not depend on the document. ``str()`` is a normalized form:
    keywords are lowercase and one space separates operators, while
    declaration and selector text keeps its original spelling.
    """

    __slots__ = ("_node", "matches")

    def __init__(self, node: Any) -> None:
        self._node = node
        self.matches: bool = bool(node.evaluate())

    def __str__(self) -> str:
        return str(self._node)

    def __repr__(self) -> str:
        return f"SupportsCondition({self!s})"


# ---------------------------------------------------------------------------
# Parser
# ---------------------------------------------------------------------------


def _lower(value):
    return value.lower() if value.isascii() else value


def _is_ident(item, name):
    return isinstance(item, tokenizer.IdentToken) and _lower(item.value) == name


def _is_term(item):
    return (isinstance(item, parser.SimpleBlock) and item.type == "()") or isinstance(
        item, parser.Function
    )


def _significant(values):
    return [item for item in values if getattr(item, "type", None) != "whitespace"]


def _collapse(text):
    return " ".join(text.split())


def _parse_declaration(block):
    """Evaluate the contents of ``( ... )`` as a declaration, if it is one.

    Returns a :class:`_Declaration` when ``parser.parse_declaration`` accepts
    the contents, or ``None`` when it is not a declaration at all. The name is
    lowercased unless it is a custom property; the value is validated by the
    property table. A well-formed ``var()`` is valid here because it leaves a
    pending value.
    """
    declaration = parser.parse_declaration(block)
    if not isinstance(declaration, parser.Declaration):
        return None
    name = declaration.name
    if not name.startswith("--"):
        name = _lower(name)
    supported = properties.parse_declaration(name, declaration.value) is not None
    return _Declaration(parser.source_text(block).strip(), supported)


def _parse_selector_function(item):
    text = parser.source_text(item.arguments).strip()
    if any(isinstance(item, tokenizer.CommaToken) for item in item.arguments):
        return _SelectorFunction(text, False)
    try:
        # Strict: a selector is supported only when every part of it is
        # accepted, including items a forgiving :is()/:where() would drop.
        selectors.compile(text, strict=True)
    except selectors.SelectorError:
        return _SelectorFunction(text, False)
    return _SelectorFunction(text, True)


def _parse_in_parens(item, depth=0):
    if depth > MAX_CONDITION_DEPTH:
        return _TOO_DEEP
    if isinstance(item, parser.SimpleBlock) and item.type == "()":
        declaration = _parse_declaration(item.content)
        if declaration is not None:
            return declaration
        condition = _parse_condition(
            _significant(item.content), allow_or=True, depth=depth
        )
        if condition is _TOO_DEEP:
            return _TOO_DEEP
        if condition is not None:
            return _Parens(condition)
        return _GeneralEnclosed("(" + _collapse(parser.source_text(item.content)) + ")")
    if isinstance(item, parser.Function):
        if _lower(item.name) == "selector":
            return _parse_selector_function(item)
        return _GeneralEnclosed(_collapse(parser.source_text([item])))
    return None


def _parse_condition(items, allow_or, depth=0):
    if not items:
        return None
    if _is_ident(items[0], "not"):
        if len(items) != 2 or not _is_term(items[1]):
            return None
        term = _parse_in_parens(items[1], depth + 1)
        if term is _TOO_DEEP:
            return _TOO_DEEP
        return None if term is None else _Not(term)
    if not _is_term(items[0]):
        return None
    terms = [_parse_in_parens(items[0], depth + 1)]
    if terms[0] is _TOO_DEEP:
        return _TOO_DEEP
    mode = None
    index = 1
    while index < len(items):
        keyword = (
            _lower(items[index].value)
            if isinstance(items[index], tokenizer.IdentToken)
            else None
        )
        if keyword not in ("and", "or"):
            return None
        if keyword == "or" and not allow_or:
            return None
        if mode is None:
            mode = keyword
        elif keyword != mode:
            # Mixing and/or without parentheses is invalid.
            return None
        if index + 1 >= len(items) or not _is_term(items[index + 1]):
            return None
        term = _parse_in_parens(items[index + 1], depth + 1)
        if term is _TOO_DEEP:
            return _TOO_DEEP
        terms.append(term)
        index += 2
    if mode == "and":
        return _And(terms)
    if mode == "or":
        return _Or(terms)
    return terms[0]


def parse_supports_condition(source: str | Sequence[Any]) -> SupportsCondition | None:
    """Parse ``source`` into a :class:`SupportsCondition`, or return ``None``.

    ``source`` is a string or a list of component values. ``None`` means the
    whole prelude is invalid; the caller drops the ``@supports`` rule and its
    contents. An empty prelude, a bare declaration without parentheses, mixed
    ``and``/``or``, a misplaced ``not``, trailing tokens and nesting deeper
    than :data:`MAX_CONDITION_DEPTH` are all invalid.
    """
    items = parser.parse_component_value_list(source)
    significant = _significant(items)
    if not significant:
        return None
    node = _parse_condition(significant, allow_or=True)
    if node is None or node is _TOO_DEEP:
        return None
    return SupportsCondition(node)


# ---------------------------------------------------------------------------
# CSS.supports()
# ---------------------------------------------------------------------------


def _supports_condition_text(text):
    if not isinstance(text, str):
        return False
    condition = parse_supports_condition(text)
    if condition is not None and condition.matches:
        return True
    condition = parse_supports_condition("(" + text + ")")
    return condition is not None and condition.matches


def _supports_declaration(property_name, value):
    if not isinstance(property_name, str) or not isinstance(value, str):
        return False
    if property_name.startswith("--"):
        if property_name == "--":
            return False
        name = property_name
    else:
        name = _lower(property_name)
        if not properties.is_supported(name):
            return False
    return properties.parse_declaration(name, value) is not None


def supports(property_or_condition: str, value: Any = _MISSING) -> bool:
    """The ``CSS.supports()`` algorithm.

    With one argument, it is a condition text: the text is tried as a
    ``<supports-condition>`` and then wrapped in parentheses, so
    ``supports("color: red")`` is true. With two arguments they are a property
    and value: the form is true when the property is supported (ASCII
    case-insensitively) or a custom property name, and the value parses.
    Invalid input returns ``False`` and never raises.
    """
    try:
        if value is _MISSING:
            return _supports_condition_text(property_or_condition)
        return _supports_declaration(property_or_condition, value)
    except (TypeError, ValueError):
        return False
