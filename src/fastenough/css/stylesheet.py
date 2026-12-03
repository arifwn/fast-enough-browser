"""The stylesheet object model.

A :class:`StyleSheet` wraps the rules returned by :mod:`fastenough.css.parser`
and compiles each qualified rule's prelude into a selector. Rules whose
selector is invalid or unsupported by the selector engine are dropped, as a
browser drops them, and counted in ``StyleSheet.dropped_rules`` for tests and
diagnostics.

``@media`` and ``@supports`` rules become :class:`MediaRule` and
:class:`SupportsRule` objects holding their compiled child rules, so the
cascade can evaluate the condition and index the block once per resolver.
``@layer`` blocks and statements become :class:`LayerBlockRule` and
:class:`LayerStatementRule` objects. Other at-rules stay in the rule list as
their raw parser objects, so nothing is lost when a sheet is serialized later.

Every rule carries a ``source_order``: one counter that increases in document
order (pre-order) across the whole sheet, nested rules included. The cascade
sorts by it, so a rule inside ``@media`` and a later top-level rule compare
correctly. ``index`` remains the position in the containing rule list.

Every style rule carries a ``layer``: the full layer path it belongs to, as a
tuple of name segments and :class:`AnonymousLayer` instances, or ``()`` when
it is unlayered. Conditional rules do not change the path, so a style rule
inside ``@layer a { @media print { ... } }`` has ``("a",)``. The resolver
turns these paths into a per-origin order, because a layer declared inside a
false condition does not take part in that order.
"""

from __future__ import annotations

import functools
from enum import Enum
from importlib.resources import files

from . import media, parser, properties, selectors, supports, tokenizer

__all__ = [
    "AnonymousLayer",
    "LayerBlockRule",
    "LayerStatementRule",
    "MediaRule",
    "Origin",
    "StyleRule",
    "StyleSheet",
    "SupportsRule",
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


class AnonymousLayer:
    """One anonymous ``@layer { ... }`` segment.

    Anonymous layers are not identified by a name, so every occurrence is a
    separate layer even when the contents and the position are identical.
    Instances compare by identity, which is what the resolver's layer tree
    needs.
    """

    __slots__ = ()

    def __repr__(self):
        return "<anonymous layer>"


class StyleRule:
    """A parsed style rule, ready for the cascade.

     ``selector`` is the compiled :class:`~fastenough.css.selectors.Selector`,
    ``selector_text`` the prelude's source text (stripped), ``declarations``
    the declarations of the block in source order (duplicates included),
    ``longhands`` the validated, expanded
    :class:`~fastenough.css.properties.LonghandDeclaration` objects that the
    cascade uses (unknown properties and invalid values are dropped from this
    list only), ``index`` the rule's position in its containing rule list
    (at-rules and dropped rules count), ``source_order`` its document-order
    number in the whole sheet, ``parent_rule`` the enclosing conditional or
    layer rule (:class:`MediaRule`, :class:`SupportsRule` or
    :class:`LayerBlockRule`) or ``None``, ``layer`` the full cascade layer
    path (``()`` when unlayered), and ``raw`` the original parser
    :class:`~fastenough.css.parser.QualifiedRule` for serialization.

    Nested rules inside a declaration block are ignored in this version.
    """

    __slots__ = (
        "declarations",
        "index",
        "layer",
        "longhands",
        "parent_rule",
        "raw",
        "selector",
        "selector_text",
        "source_order",
    )

    def __init__(
        self,
        selector,
        selector_text,
        declarations,
        index,
        raw,
        longhands=(),
        source_order=None,
        parent_rule=None,
        layer=(),
    ):
        self.selector = selector
        self.selector_text = selector_text
        self.declarations = declarations
        self.longhands = longhands
        self.index = index
        self.source_order = index if source_order is None else source_order
        self.parent_rule = parent_rule
        self.layer = layer
        self.raw = raw

    def __repr__(self):
        return (
            f"StyleRule({self.selector_text!r}, index={self.index},"
            f" source_order={self.source_order})"
        )


class MediaRule:
    """An ``@media`` rule with its compiled child rules.

    ``media`` is the parsed :class:`~fastenough.css.media.MediaQueryList`,
    ``media_text`` the prelude's source text (stripped), ``rules`` the child
    rules in source order, ``index`` the position in the containing rule list,
    ``source_order`` the document-order number, ``parent_rule`` the enclosing
    conditional rule or ``None``, and ``raw`` the parser
    :class:`~fastenough.css.parser.AtRule`.
    """

    __slots__ = (
        "index",
        "media",
        "media_text",
        "parent_rule",
        "raw",
        "rules",
        "source_order",
    )

    def __init__(self, media, media_text, rules, index, source_order, parent_rule, raw):
        self.media = media
        self.media_text = media_text
        self.rules = rules
        self.index = index
        self.source_order = source_order
        self.parent_rule = parent_rule
        self.raw = raw

    def __repr__(self):
        return f"MediaRule({self.media_text!r}, {len(self.rules)} rules)"


class SupportsRule:
    """An ``@supports`` rule with its compiled child rules.

    ``condition`` is the parsed
    :class:`~fastenough.css.supports.SupportsCondition`,
    ``condition_text`` the prelude's source text (stripped), ``rules`` the
    child rules in source order, ``index`` the position in the containing rule
    list, ``source_order`` the document-order number, ``parent_rule`` the
    enclosing conditional rule or ``None``, and ``raw`` the parser
    :class:`~fastenough.css.parser.AtRule`. ``matches`` mirrors
    ``condition.matches``.
    """

    __slots__ = (
        "condition",
        "condition_text",
        "index",
        "parent_rule",
        "raw",
        "rules",
        "source_order",
    )

    def __init__(
        self, condition, condition_text, rules, index, source_order, parent_rule, raw
    ):
        self.condition = condition
        self.condition_text = condition_text
        self.rules = rules
        self.index = index
        self.source_order = source_order
        self.parent_rule = parent_rule
        self.raw = raw

    @property
    def matches(self):
        return self.condition.matches

    def __repr__(self):
        return f"SupportsRule({self.condition_text!r}, {len(self.rules)} rules)"


class LayerBlockRule:
    """An ``@layer`` block with its compiled child rules.

    ``name`` is the name as written, a tuple of segments, or ``None`` for an
    anonymous block. ``layer`` is the full path including the enclosing
    layers, so a block ``@layer b`` inside ``@layer a`` has
    ``layer == ("a", "b")``. ``rules`` holds the child rules in source order,
    ``index`` is the position in the containing rule list, ``source_order``
    the document-order number, ``parent_rule`` the enclosing conditional or
    layer rule, and ``raw`` the parser :class:`~fastenough.css.parser.AtRule`.
    """

    __slots__ = (
        "index",
        "layer",
        "name",
        "parent_rule",
        "raw",
        "rules",
        "source_order",
    )

    def __init__(self, name, layer, rules, index, source_order, parent_rule, raw):
        self.name = name
        self.layer = layer
        self.rules = rules
        self.index = index
        self.source_order = source_order
        self.parent_rule = parent_rule
        self.raw = raw

    def __repr__(self):
        return f"LayerBlockRule({self.name!r}, {len(self.rules)} rules)"


class LayerStatementRule:
    """An ``@layer a, b;`` statement declaring layers without rules.

    ``names`` holds the names as written, a tuple of segment tuples.
    ``layers`` holds the full paths, including any enclosing layers, in the
    order the statement lists them, so the resolver can fix their order.
    ``index``, ``source_order``, ``parent_rule`` and ``raw`` follow the other
    rule objects.
    """

    __slots__ = ("index", "layers", "names", "parent_rule", "raw", "source_order")

    def __init__(self, names, layers, index, source_order, parent_rule, raw):
        self.names = names
        self.layers = layers
        self.index = index
        self.source_order = source_order
        self.parent_rule = parent_rule
        self.raw = raw

    def __repr__(self):
        return f"LayerStatementRule({self.names!r})"


class StyleSheet:
    """A stylesheet: an origin and its rules in source order.

    ``rules`` holds :class:`StyleRule`, :class:`MediaRule`,
    :class:`SupportsRule`, :class:`LayerBlockRule`,
    :class:`LayerStatementRule` and the raw
    :class:`~fastenough.css.parser.AtRule` objects, in source order. Rules
    dropped because their selector did not compile, ``@supports`` rules with
    an invalid condition, and invalid ``@layer`` rules are not in the list;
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

    def style_rules(self):
        """Iterate every style rule in document order, conditionals included.

        Rules inside an ``@media``, ``@supports`` or ``@layer`` block are
        yielded whether or not a condition matches; evaluation belongs to the
        resolver.
        """
        stack = list(reversed(self.rules))
        while stack:
            rule = stack.pop()
            if isinstance(rule, StyleRule):
                yield rule
            elif isinstance(rule, (MediaRule, SupportsRule, LayerBlockRule)):
                stack.extend(reversed(rule.rules))


def _compile_style_rule(raw, index, source_order, parent_rule, layer=()):
    """Compile one qualified rule, or return ``None`` when its selector fails."""
    selector_text = parser.source_text(raw.prelude).strip()
    try:
        selector = selectors.compile(selector_text)
    except selectors.SelectorError:
        return None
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
    return StyleRule(
        selector,
        selector_text,
        declarations,
        index,
        raw,
        tuple(longhands),
        source_order,
        parent_rule,
        layer,
    )


def _is_media_at_rule(raw):
    return (
        isinstance(raw, parser.AtRule)
        and raw.name.isascii()
        and raw.name.lower() == "media"
    )


def _is_media_rule(raw):
    return _is_media_at_rule(raw) and raw.content is not None


def _is_supports_at_rule(raw):
    return (
        isinstance(raw, parser.AtRule)
        and raw.name.isascii()
        and raw.name.lower() == "supports"
    )


def _is_supports_rule(raw):
    return _is_supports_at_rule(raw) and raw.content is not None


def _is_layer_at_rule(raw):
    return (
        isinstance(raw, parser.AtRule)
        and raw.name.isascii()
        and raw.name.lower() == "layer"
    )


_CSS_WIDE_KEYWORDS = frozenset(
    {"initial", "inherit", "unset", "revert", "revert-layer"}
)


def _is_css_wide_keyword(identifier):
    """Whether an identifier is one of the reserved CSS-wide keywords."""
    return identifier.isascii() and identifier.lower() in _CSS_WIDE_KEYWORDS


def _skip_whitespace(components, index):
    while index < len(components) and isinstance(
        components[index], tokenizer.WhitespaceToken
    ):
        index += 1
    return index


def _layer_name_at(components, index):
    """Parse one ``<layer-name>`` at ``index``.

    Returns ``(segments, next_index)`` or ``None`` when the component values
    there are not ``<ident> [ '.' <ident> ]*`` with no intervening
    whitespace. A CSS-wide keyword segment makes the name invalid.
    """
    if index >= len(components) or not isinstance(
        components[index], tokenizer.IdentToken
    ):
        return None
    segments = [components[index].value]
    index += 1
    while (
        index + 1 < len(components)
        and isinstance(components[index], tokenizer.DelimToken)
        and components[index].value == "."
        and isinstance(components[index + 1], tokenizer.IdentToken)
    ):
        segments.append(components[index + 1].value)
        index += 2
    if any(_is_css_wide_keyword(segment) for segment in segments):
        return None
    return tuple(segments), index


def _parse_layer_block_name(prelude):
    """Parse an ``@layer`` block prelude.

    Returns ``(name, valid)``, where ``name`` is ``None`` for an anonymous
    block and a tuple of segments otherwise. A missing name is valid; a name
    followed by anything other than whitespace, such as a comma-separated
    list, is not.
    """
    index = _skip_whitespace(prelude, 0)
    if index >= len(prelude):
        return None, True
    parsed = _layer_name_at(prelude, index)
    if parsed is None:
        return None, False
    name, index = parsed
    index = _skip_whitespace(prelude, index)
    if index != len(prelude):
        return None, False
    return name, True


def _parse_layer_statement_names(prelude):
    """Parse the comma-separated names of an ``@layer`` statement."""
    index = _skip_whitespace(prelude, 0)
    names = []
    while True:
        parsed = _layer_name_at(prelude, index)
        if parsed is None:
            return None
        name, index = parsed
        names.append(name)
        index = _skip_whitespace(prelude, index)
        if index >= len(prelude):
            return tuple(names)
        if not isinstance(prelude[index], tokenizer.CommaToken):
            return None
        index = _skip_whitespace(prelude, index + 1)
        if index >= len(prelude):
            return None


def parse_stylesheet(text, origin=Origin.AUTHOR):
    """Parse ``text`` into a :class:`StyleSheet` for ``origin``.

    Each qualified rule's prelude is turned into selector text with
    :func:`fastenough.css.parser.source_text` and compiled. A rule whose
    selector raises :class:`~fastenough.css.selectors.SelectorError` is
    dropped and counted; a top-level parse error stays in the rule list.
    Property names are lowercased here, except custom properties.

    ``@media``, ``@supports`` and ``@layer`` rules with a block are expanded
    into :class:`MediaRule`, :class:`SupportsRule` and :class:`LayerBlockRule`
    objects, and their children are compiled the same way. Nested blocks are
    walked with one explicit stack, so deep nesting does not recurse. An
    ``@supports`` rule whose condition is invalid is dropped with its
    contents and counted; the same happens to an ``@layer`` rule with an
    invalid name, including a comma-separated list in a block prelude. A
    statement ``@media ...;`` or ``@supports ...;`` without a block is
    invalid CSS and is dropped, but a valid ``@layer a, b;`` statement is kept
    as a :class:`LayerStatementRule` because it fixes the layer order. Every
    other at-rule stays raw.
    """
    top_level = []
    dropped = 0
    source_order = 0
    stack = [[list(parser.parse_stylesheet(text)), 0, top_level, None, ()]]
    while stack:
        frame = stack[-1]
        raw_rules, position, output, parent, layer = frame
        if position >= len(raw_rules):
            stack.pop()
            continue
        frame[1] += 1
        raw = raw_rules[position]
        if isinstance(raw, parser.QualifiedRule):
            compiled = _compile_style_rule(raw, position, source_order, parent, layer)
            source_order += 1
            if compiled is None:
                dropped += 1
            else:
                output.append(compiled)
        elif _is_media_rule(raw):
            media_text = parser.source_text(raw.prelude).strip()
            rule = MediaRule(
                media.parse_media_query_list(raw.prelude),
                media_text,
                [],
                position,
                source_order,
                parent,
                raw,
            )
            source_order += 1
            output.append(rule)
            stack.append(
                [list(parser.parse_rule_list(raw.content)), 0, rule.rules, rule, layer]
            )
        elif _is_supports_rule(raw):
            condition = supports.parse_supports_condition(raw.prelude)
            if condition is None:
                # An invalid condition drops the rule and everything in it.
                source_order += 1
                dropped += 1
                continue
            rule = SupportsRule(
                condition,
                parser.source_text(raw.prelude).strip(),
                [],
                position,
                source_order,
                parent,
                raw,
            )
            source_order += 1
            output.append(rule)
            stack.append(
                [list(parser.parse_rule_list(raw.content)), 0, rule.rules, rule, layer]
            )
        elif _is_layer_at_rule(raw) and raw.content is not None:
            name, valid = _parse_layer_block_name(raw.prelude)
            if not valid:
                # An invalid name drops the rule and everything in it.
                source_order += 1
                dropped += 1
                continue
            if name is None:
                path = (*layer, AnonymousLayer())
            else:
                path = layer + name
            rule = LayerBlockRule(name, path, [], position, source_order, parent, raw)
            source_order += 1
            output.append(rule)
            stack.append(
                [list(parser.parse_rule_list(raw.content)), 0, rule.rules, rule, path]
            )
        elif _is_layer_at_rule(raw):
            names = _parse_layer_statement_names(raw.prelude)
            if names is None:
                source_order += 1
                dropped += 1
                continue
            rule = LayerStatementRule(
                names,
                tuple(layer + name for name in names),
                position,
                source_order,
                parent,
                raw,
            )
            source_order += 1
            output.append(rule)
        else:
            # Raw at-rules do not take part in the cascade, but they still
            # advance the document-order counter so ordering stays stable.
            source_order += 1
            if _is_media_at_rule(raw) or _is_supports_at_rule(raw):
                # A statement @media or @supports without a block is invalid.
                continue
            output.append(raw)
    return StyleSheet(origin, top_level, dropped)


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
