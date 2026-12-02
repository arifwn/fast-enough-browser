"""The stylesheet object model.

A :class:`StyleSheet` wraps the rules returned by :mod:`fastenough.css.parser`
and compiles each qualified rule's prelude into a selector. Rules whose
selector is invalid or unsupported by the selector engine are dropped, as a
browser drops them, and counted in ``StyleSheet.dropped_rules`` for tests and
diagnostics.

At-rules stay in ``StyleSheet.rules`` as their raw parser objects, so nothing
is lost when a sheet is serialized later. The cascade ignores all of them for
now (``@media`` evaluation is roadmap step 4).
"""

from __future__ import annotations

import functools
from enum import Enum
from importlib.resources import files

from . import parser, properties, selectors

__all__ = [
    "Origin",
    "StyleRule",
    "StyleSheet",
    "default_stylesheet",
    "normalize_property_name",
    "parse_stylesheet",
]


class Origin(Enum):
    """Where a stylesheet comes from, in cascade precedence."""

    USER_AGENT = "user-agent"
    USER = "user"
    AUTHOR = "author"


def normalize_property_name(name):
    """Lowercase an ASCII property name; custom properties keep their case."""
    if name.startswith("--"):
        return name
    return name.lower() if name.isascii() else name


class StyleRule:
    """A parsed style rule, ready for the cascade.

     ``selector`` is the compiled :class:`~fastenough.css.selectors.Selector`,
    ``selector_text`` the prelude's source text (stripped), ``declarations``
    the declarations of the block in source order (duplicates included),
    ``longhands`` the validated, expanded
    :class:`~fastenough.css.properties.LonghandDeclaration` objects that the
    cascade uses (unknown properties and invalid values are dropped from this
    list only), ``index`` the rule's position among the stylesheet's rules
    (at-rules and dropped rules count), and ``raw`` the original parser
    :class:`~fastenough.css.parser.QualifiedRule` for serialization.

    Nested rules inside a declaration block are ignored in this version.
    """

    __slots__ = (
        "declarations",
        "index",
        "longhands",
        "raw",
        "selector",
        "selector_text",
    )

    def __init__(self, selector, selector_text, declarations, index, raw, longhands=()):
        self.selector = selector
        self.selector_text = selector_text
        self.declarations = declarations
        self.longhands = longhands
        self.index = index
        self.raw = raw

    def __repr__(self):
        return f"StyleRule({self.selector_text!r}, index={self.index})"


class StyleSheet:
    """A stylesheet: an origin and its rules in source order.

    ``rules`` holds :class:`StyleRule` objects and the raw
    :class:`~fastenough.css.parser.AtRule` objects, in source order. Rules
    dropped because their selector did not compile are not in the list;
    ``dropped_rules`` counts them.
    """

    __slots__ = ("dropped_rules", "origin", "rules")

    def __init__(self, origin, rules, dropped_rules=0):
        self.origin = origin
        self.rules = rules
        self.dropped_rules = dropped_rules

    def __repr__(self):
        return (
            f"StyleSheet({self.origin}, {len(self.rules)} rules,"
            f" {self.dropped_rules} dropped)"
        )


def parse_stylesheet(text, origin=Origin.AUTHOR):
    """Parse ``text`` into a :class:`StyleSheet` for ``origin``.

    Each qualified rule's prelude is turned into selector text with
    :func:`fastenough.css.parser.source_text` and compiled. A rule whose
    selector raises :class:`~fastenough.css.selectors.SelectorError` is
    dropped and counted; a top-level parse error stays in the rule list.
    Property names are lowercased here, except custom properties.
    """
    rules = []
    dropped = 0
    for index, raw in enumerate(parser.parse_stylesheet(text)):
        if not isinstance(raw, parser.QualifiedRule):
            rules.append(raw)
            continue
        selector_text = parser.source_text(raw.prelude).strip()
        try:
            selector = selectors.compile(selector_text)
        except selectors.SelectorError:
            dropped += 1
            continue
        declarations = [
            item
            for item in parser.parse_block_contents(raw.content)
            if isinstance(item, parser.Declaration)
        ]
        for declaration in declarations:
            declaration.name = normalize_property_name(declaration.name)
        longhands = []
        for position, declaration in enumerate(declarations):
            parsed = properties.parse_declaration(declaration.name, declaration.value)
            if parsed is None:
                continue
            for longhand_name, longhand_value in parsed.items():
                longhands.append(
                    properties.LonghandDeclaration(
                        longhand_name,
                        longhand_value,
                        declaration.important,
                        position,
                    )
                )
        rules.append(
            StyleRule(
                selector,
                selector_text,
                declarations,
                index,
                raw,
                tuple(longhands),
            )
        )
    return StyleSheet(origin, rules, dropped)


@functools.cache
def default_stylesheet():
    """The user-agent stylesheet, parsed once and cached.

    Loaded through :mod:`importlib.resources` so it works from a wheel, not
    only from a source checkout.
    """
    text = (
        files("fastenough") / "css" / "data" / "default_css" / "html.css"
    ).read_text(encoding="utf-8")
    return parse_stylesheet(text, origin=Origin.USER_AGENT)
