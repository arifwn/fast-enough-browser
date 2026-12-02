"""The cascade: pick the winning declaration for each property.

Implements the cascade sorting order of CSS Cascade 5 for this subset:

1. origin and importance, from lowest to highest precedence: user agent
   normal, user normal, author normal, author important, user important, user
   agent important (animations, transitions and cascade layers are ignored);
2. the ``style`` attribute, which is author origin and beats every selector
   in its origin and importance tier;
3. specificity of the most specific matching complex selector;
4. order of appearance: stylesheet order within an origin, rule index, then
   declaration order.

Values are not interpreted yet: :meth:`StyleResolver.cascaded_values` returns
the winning :class:`~fastenough.css.parser.Declaration`, whose value stays a
list of component values. The property table, inheritance and computed values
are roadmap step 3b.

Stylesheets are indexed once per resolver. A complex selector is bucketed by
the id, class or type name of its rightmost compound, so an element only tests
selectors that can possibly match it. Matching is cached by element identity
in a plain dict: ``dom`` elements are hashable by identity, and mutating the
tree or the stylesheets does not invalidate the cache yet (create a new
resolver after a mutation).
"""

from __future__ import annotations

from dataclasses import dataclass

from . import parser, selectors
from .stylesheet import (
    Origin,
    StyleRule,
    StyleSheet,
    default_stylesheet,
    normalize_property_name,
)

__all__ = ["MatchedRule", "StyleResolver"]

# Scaled by ten so the inline-style ranks can sit between the rule tiers.
_NORMAL_RANK = {Origin.USER_AGENT: 0, Origin.USER: 10, Origin.AUTHOR: 20}
_IMPORTANT_RANK = {Origin.AUTHOR: 30, Origin.USER: 40, Origin.USER_AGENT: 50}
# Inline style is author origin: above all author rules of the same
# importance, below the next origin tier.
_INLINE_NORMAL = 25
_INLINE_IMPORTANT = 35

_UNIVERSAL = ("universal",)
_DEFAULT_USER_AGENT = object()


def _as_stylesheets(value):
    """Normalize a stylesheet argument: one sheet, an iterable, or ``None``."""
    if value is None:
        return []
    if isinstance(value, StyleSheet):
        return [value]
    return list(value)


@dataclass(frozen=True, slots=True)
class MatchedRule:
    """A style rule that matched an element.

    ``stylesheet`` is the sheet the rule belongs to, ``rule`` the
    :class:`~fastenough.css.stylesheet.StyleRule`, ``index`` its index in that
    sheet, ``specificity`` the specificity of the most specific complex
    selector in its list that matched, and ``declarations`` the rule's
    declarations in source order. ``origin`` and ``sheet_order`` are the
    cascade inputs carried along for diagnostics and sorting.

    The inline ``style`` attribute is a pseudo-entry: ``inline`` is true,
    ``stylesheet`` and ``rule`` are ``None``, ``index`` is 0, ``specificity``
    is ``(0, 0, 0)`` (it beats selectors by origin rank, not specificity), and
    ``declarations`` are the parsed style attribute. It is always the last
    entry of :meth:`StyleResolver.matched_rules`.
    """

    stylesheet: StyleSheet | None
    rule: StyleRule | None
    index: int
    specificity: tuple[int, int, int]
    declarations: tuple
    origin: Origin
    sheet_order: int
    inline: bool = False


class StyleResolver:
    """Resolve cascaded values for elements against a set of stylesheets.

    ``user_agent``, ``user`` and ``author`` each take a stylesheet, an
    iterable of stylesheets, or ``None``. The argument a sheet is passed under
    decides its precedence, so pass a sheet with the matching ``Origin``;
    ``StyleSheet.origin`` is metadata for callers and the resolver does not
    re-read it. Omitting ``user_agent`` uses the cached
    :func:`fastenough.css.default_stylesheet`, loaded on first use rather than
    when this module is imported. Pass ``user_agent=()`` for no UA sheet.

    The resolver caches matches per element in a plain dict, using the
    element's identity hash (``dom`` does not override ``__eq__``). DOM or
    stylesheet mutation invalidation is a later concern: build a new resolver
    after changing either.
    """

    def __init__(self, user_agent=_DEFAULT_USER_AGENT, user=(), author=()):
        if user_agent is _DEFAULT_USER_AGENT:
            user_agent = default_stylesheet()
        self.stylesheets = {
            Origin.USER_AGENT: _as_stylesheets(user_agent),
            Origin.USER: _as_stylesheets(user),
            Origin.AUTHOR: _as_stylesheets(author),
        }
        self._index = {}
        self._matched_cache = {}
        for origin, sheets in self.stylesheets.items():
            for order, sheet in enumerate(sheets):
                self._index_sheet(sheet, origin, order)

    def _index_sheet(self, sheet, origin, order):
        for rule in sheet.rules:
            if not isinstance(rule, StyleRule):
                continue
            for selector in rule.selector.selectors:
                keys = selector.rightmost_keys()
                bucket = keys[0] if keys else _UNIVERSAL
                self._index.setdefault(bucket, []).append(
                    (sheet, origin, order, rule, selector)
                )

    def _candidates(self, element):
        """Yield indexed selectors that can possibly match ``element``."""
        keys = [_UNIVERSAL]
        element_id = element.get_attribute("id")
        if element_id is not None:
            keys.append(("id", element_id))
        class_value = element.get_attribute("class")
        if class_value:
            for value in selectors.split_ascii_whitespace(class_value):
                keys.append(("class", value))
        # Type selectors are bucketed lowercased. Looking up the lowercased
        # local name finds both HTML names and foreign names written in any
        # case; the full match applies ADR 0011's case rules.
        keys.append(("type", element.local_name.lower()))
        for key in keys:
            yield from self._index.get(key, ())

    def _rule_matches(self, element):
        """Return the matching rules as (sheet, origin, order, rule, spec)."""
        matches = {}
        for sheet, origin, order, rule, selector in self._candidates(element):
            if not selector.matches(element):
                continue
            specificity = selector.specificity
            current = matches.get(id(rule))
            if current is None or specificity > current[4]:
                matches[id(rule)] = (sheet, origin, order, rule, specificity)
        return matches.values()

    def _inline_declarations(self, element):
        style = element.get_attribute("style")
        if not style:
            return ()
        declarations = []
        for item in parser.parse_declaration_list(style):
            if isinstance(item, parser.Declaration):
                item.name = normalize_property_name(item.name)
                declarations.append(item)
        return tuple(declarations)

    def _compute_matched_rules(self, element):
        entries = []
        for sheet, origin, order, rule, specificity in self._rule_matches(element):
            important = any(item.important for item in rule.declarations)
            rank = (_IMPORTANT_RANK if important else _NORMAL_RANK)[origin]
            entries.append(
                (
                    rank,
                    specificity,
                    order,
                    rule.index,
                    MatchedRule(
                        sheet,
                        rule,
                        rule.index,
                        specificity,
                        tuple(rule.declarations),
                        origin,
                        order,
                    ),
                )
            )
        entries.sort(key=lambda entry: entry[:4])
        result = [entry[4] for entry in entries]
        inline = self._inline_declarations(element)
        if inline:
            result.append(
                MatchedRule(
                    None,
                    None,
                    0,
                    (0, 0, 0),
                    inline,
                    Origin.AUTHOR,
                    0,
                    inline=True,
                )
            )
        return tuple(result)

    def matched_rules(self, element):
        """Every rule that matched ``element``, lowest precedence first.

        The inline ``style`` attribute, when present, is the last entry as a
        pseudo-entry with ``inline`` true and no stylesheet or rule (see
        :class:`MatchedRule`). A rule appears once, with the specificity of
        its most specific matching complex selector; importance is per
        declaration and does not split a rule into several entries.

        The result is cached by element identity, as described in the class
        docstring. It is returned as a new list, so callers may sort it.
        """
        cached = self._matched_cache.get(element)
        if cached is None:
            cached = self._compute_matched_rules(element)
            self._matched_cache[element] = cached
        return list(cached)

    def cascaded_values(self, element):
        """Return ``{property name: winning Declaration}`` for ``element``.

        This is the cascaded value step: values are still lists of component
        values, and inheritance and the property table are not applied yet.
        """
        winners = {}
        best_keys = {}
        for entry in self.matched_rules(element):
            if entry.inline:
                origin = Origin.AUTHOR
            else:
                origin = entry.origin
            for declaration_index, declaration in enumerate(entry.declarations):
                if entry.inline:
                    rank = (
                        _INLINE_IMPORTANT if declaration.important else _INLINE_NORMAL
                    )
                else:
                    rank = (_IMPORTANT_RANK if declaration.important else _NORMAL_RANK)[
                        origin
                    ]
                key = (
                    rank,
                    entry.specificity,
                    entry.sheet_order,
                    entry.index,
                    declaration_index,
                )
                current = best_keys.get(declaration.name)
                if current is None or key > current:
                    best_keys[declaration.name] = key
                    winners[declaration.name] = declaration
        return winners
