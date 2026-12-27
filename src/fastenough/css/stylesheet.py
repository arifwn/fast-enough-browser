"""The stylesheet object model.

A :class:`StyleSheet` wraps the rules returned by :mod:`fastenough.css.parser`
and compiles each qualified rule's prelude into a selector. Rules whose
selector is invalid or unsupported by the selector engine are dropped, as a
browser drops them, and counted in ``StyleSheet.dropped_rules`` for tests and
diagnostics.

Nested rules inside a style rule are kept in :attr:`StyleRule.rules` in source
order. A nested style rule's prelude is a relative selector list compiled
against the nearest ancestor style rule's selector, so ``&`` and a leading
combinator refer to that ancestor. ``@media``, ``@supports`` and ``@layer``
may nest too, and their blocks are parsed as block contents, so declarations
inside them become child :class:`NestedDeclarationsRule` objects. Declarations
after the first nested rule become a nested declarations rule as well, which is
why a style rule's own ``declarations`` and ``longhands`` are only its leading
run. A nested declarations rule subclasses :class:`StyleRule` and shares the
ancestor's selector object, so it matches the same elements with the same
specificity and the cascade needs no special case.

``@media`` and ``@supports`` rules become :class:`MediaRule` and
:class:`SupportsRule` objects holding their compiled child rules, so the
cascade can evaluate the condition and index the block once per resolver.
``@layer`` blocks and statements become :class:`LayerBlockRule` and
:class:`LayerStatementRule` objects. Other at-rules stay in the rule list as
their raw parser objects, so nothing is lost when a sheet is serialized later.

``@import`` becomes an :class:`ImportRule`. Its target is read through the
caller-supplied ``loader``, never by this module, and parsed into its own
:class:`StyleSheet` with the same explicit stack as nested blocks. An imported
sheet's rules continue the importing sheet's ``source_order`` at the import's
position, and its ``owner_rule`` points back at the :class:`ImportRule`.

Every rule carries a ``source_order``: one counter that increases in document
order (pre-order) across the whole sheet, nested rules included. The cascade
sorts by it, so a rule inside ``@media`` and a later top-level rule compare
correctly. ``index`` remains the position in the containing rule list.

Every style rule carries a ``layer``: the full layer path it belongs to, as a
tuple of name segments and :class:`AnonymousLayer` instances, or ``()`` when
it is unlayered. Conditional rules do not change the path, so a style rule
inside ``@layer a { @media print { ... } }`` has ``("a",)``. The resolver
turns these paths into a per-origin order, because a layer declared inside a
false condition does not take part in that order. Paths are capped at
:data:`MAX_LAYER_DEPTH` segments so hostile nesting cannot make every prefix
store a quadratic number of names.
"""

from __future__ import annotations

import dataclasses
import functools
from collections.abc import Callable, Iterator, Sequence
from contextlib import nullcontext
from enum import Enum
from importlib.resources import files
from typing import Any
from urllib.parse import urljoin

from fastenough.utils.encoding import bom_sniff, decode, get_encoding
from fastenough.utils.progress import ProgressEvent, _reporter
from fastenough.utils.resource import Resource, mime_charset

from . import (
    _container,
    _registered,
    media,
    parser,
    properties,
    selectors,
    supports,
    tokenizer,
    values,
)
from .protocols import StylesheetLoader

__all__ = [
    "IMPORT_REPEAT_ALLOWANCE",
    "MAX_IMPORTS",
    "MAX_LAYER_DEPTH",
    "AnonymousLayer",
    "ContainerRule",
    "FontFaceRule",
    "ImportRule",
    "KeyframeRule",
    "KeyframesRule",
    "LayerBlockRule",
    "LayerStatementRule",
    "MediaRule",
    "NamespaceRule",
    "NestedDeclarationsRule",
    "Origin",
    "PropertyRule",
    "ScopeRule",
    "StyleRule",
    "StyleSheet",
    "SupportsRule",
    "default_stylesheet",
    "normalize_property_name",
    "parse_stylesheet",
]

# A layer path is the enclosing path plus the name's segments, so this bounds
# both nesting and the number of segments in one name. It follows the nesting
# limit of the media and selector parsers and keeps hostile input from making
# every path store a quadratic number of prefixes.
MAX_LAYER_DEPTH = 32

# The most imported sheets one top-level ``parse_stylesheet`` call parses.
MAX_IMPORTS = 256

# How many extra characters one top-level ``parse_stylesheet`` call may parse
# for a URL it already parsed. The first parse of each URL is free; together
# with the distinct text this bounds repeated parses of the same sheet.
IMPORT_REPEAT_ALLOWANCE = 262_144
# The distinct ``@namespace`` prefixes one sheet may declare. Every selector is
# compiled with all of them, so a hostile sheet could otherwise make parsing
# quadratic; a declaration past the limit is dropped.
MAX_NAMESPACE_PREFIXES = 256


class Origin(Enum):
    """Where a stylesheet comes from, in cascade precedence."""

    USER_AGENT = "user-agent"
    USER = "user"
    AUTHOR = "author"


def normalize_property_name(name: str) -> str:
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

    def __repr__(self) -> str:
        return "<anonymous layer>"


class StyleRule:
    """A parsed style rule, ready for the cascade.

    ``selector`` is the compiled :class:`~fastenough.css.selectors.Selector`,
    ``selector_text`` the prelude's source text (stripped), ``declarations``
    the declarations of the block's leading run in source order (duplicates
    included), ``longhands`` the validated, expanded
    :class:`~fastenough.css.properties.LonghandDeclaration` objects that the
    cascade uses (unknown properties and invalid values are dropped from this
    list only), ``index`` the rule's position in its containing rule list
    (at-rules and dropped rules count), ``source_order`` its document-order
    number in the whole sheet, ``parent_rule`` the enclosing style, conditional
    or layer rule (or ``None``), ``layer`` the full cascade layer path (``()``
    when unlayered), and ``raw`` the original parser
    :class:`~fastenough.css.parser.QualifiedRule` for serialization.

    ``rules`` holds the nested rules of the block in source order: nested
    :class:`StyleRule` objects (including
    :class:`NestedDeclarationsRule`), :class:`MediaRule`,
    :class:`SupportsRule`, :class:`LayerBlockRule`,
    :class:`LayerStatementRule` objects and raw at-rules. Declarations after
    the first nested rule become a :class:`NestedDeclarationsRule`, so
    ``declarations`` only ever holds the leading run.
    """

    __slots__ = (
        "declarations",
        "index",
        "layer",
        "longhands",
        "parent_rule",
        "raw",
        "rules",
        "selector",
        "selector_text",
        "source_order",
    )

    def __init__(
        self,
        selector: selectors.Selector,
        selector_text: str,
        declarations: Sequence[parser.Declaration],
        index: int,
        raw: parser.QualifiedRule | None,
        longhands: Sequence[
            properties.LonghandDeclaration | properties.PendingSubstitution
        ] = (),
        source_order: int | None = None,
        parent_rule: Any = None,
        layer: tuple[str | AnonymousLayer, ...] = (),
        rules: list[Any] | None = None,
    ) -> None:
        self.selector = selector
        self.selector_text = selector_text
        self.declarations = declarations
        self.longhands = longhands
        self.index = index
        self.source_order = index if source_order is None else source_order
        self.parent_rule = parent_rule
        self.layer = layer
        self.raw = raw
        self.rules = [] if rules is None else rules

    def __repr__(self) -> str:
        return (
            f"StyleRule({self.selector_text!r}, index={self.index},"
            f" source_order={self.source_order})"
        )


class NestedDeclarationsRule(StyleRule):
    """Declarations that follow a nested rule inside a style rule or ``@scope``.

    It is a :class:`StyleRule` so the cascade, ``style_rules()`` and
    ``matched_rules`` need no special case. Inside a style rule, its
    ``selector`` is the nearest ancestor style rule's selector object (not
    ``&`` and not ``:is()``), so it matches exactly the same elements with
    the same specificity per complex selector. Directly inside ``@scope``,
    ``style_rule`` is ``None`` and its ``selector`` matches ``:where(:scope)``
    with zero specificity. ``raw`` is ``None`` because there is no source
    rule, and ``rules`` is empty.
    """

    __slots__ = ()

    def __init__(
        self,
        style_rule: StyleRule | None,
        declarations: Sequence[parser.Declaration],
        index: int,
        longhands: Sequence[
            properties.LonghandDeclaration | properties.PendingSubstitution
        ],
        source_order: int,
        parent_rule: Any,
        layer: tuple[str | AnonymousLayer, ...],
    ) -> None:
        if style_rule is None:
            selector = _scope_declarations_selector()
            selector_text = ":where(:scope)"
        else:
            selector = style_rule.selector
            selector_text = style_rule.selector_text
        super().__init__(
            selector,
            selector_text,
            declarations,
            index,
            None,
            longhands,
            source_order,
            parent_rule,
            layer,
        )

    def __repr__(self) -> str:
        return (
            f"NestedDeclarationsRule({len(self.declarations)} declarations,"
            f" index={self.index}, source_order={self.source_order})"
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

    def __init__(
        self,
        media: media.MediaQueryList,
        media_text: str,
        rules: list[Any],
        index: int,
        source_order: int,
        parent_rule: Any,
        raw: parser.AtRule,
    ) -> None:
        self.media = media
        self.media_text = media_text
        self.rules = rules
        self.index = index
        self.source_order = source_order
        self.parent_rule = parent_rule
        self.raw = raw

    def __repr__(self) -> str:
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
        self,
        condition: supports.SupportsCondition,
        condition_text: str,
        rules: list[Any],
        index: int,
        source_order: int,
        parent_rule: Any,
        raw: parser.AtRule,
    ) -> None:
        self.condition = condition
        self.condition_text = condition_text
        self.rules = rules
        self.index = index
        self.source_order = source_order
        self.parent_rule = parent_rule
        self.raw = raw

    @property
    def matches(self) -> bool:
        return self.condition.matches

    def __repr__(self) -> str:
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

    def __init__(
        self,
        name: tuple[str, ...] | None,
        layer: tuple[str | AnonymousLayer, ...],
        rules: list[Any],
        index: int,
        source_order: int,
        parent_rule: Any,
        raw: parser.AtRule,
    ) -> None:
        self.name = name
        self.layer = layer
        self.rules = rules
        self.index = index
        self.source_order = source_order
        self.parent_rule = parent_rule
        self.raw = raw

    def __repr__(self) -> str:
        return f"LayerBlockRule({self.name!r}, {len(self.rules)} rules)"


class ScopeRule:
    """An ``@scope`` rule with its compiled start/end selectors and children.

    ``start`` and ``end`` are the compiled
    :class:`~fastenough.css.selectors.Selector` lists for ``<scope-start>``
    and ``<scope-end>``, either of which may be ``None``. ``rules`` holds
    the child rules in source order, ``layer`` the enclosing cascade layer
    path, ``index`` the position in the containing rule list,
    ``source_order`` the document-order number, ``parent_rule`` the
    enclosing rule (or ``None``), and ``raw`` the parser
    :class:`~fastenough.css.parser.AtRule`.
    """

    __slots__ = (
        "end",
        "index",
        "layer",
        "parent_rule",
        "raw",
        "rules",
        "source_order",
        "start",
    )

    def __init__(
        self,
        start: selectors.Selector | None,
        end: selectors.Selector | None,
        rules: list[Any],
        index: int,
        source_order: int,
        parent_rule: Any,
        layer: tuple[str | AnonymousLayer, ...],
        raw: parser.AtRule,
    ) -> None:
        self.start = start
        self.end = end
        self.rules = rules
        self.index = index
        self.source_order = source_order
        self.parent_rule = parent_rule
        self.layer = layer
        self.raw = raw

    def __repr__(self) -> str:
        start_text = None if self.start is None else self.start.text
        end_text = None if self.end is None else self.end.text
        return f"ScopeRule(start={start_text!r}, end={end_text!r}, {len(self.rules)} rules)"


class ContainerRule:
    """An ``@container`` rule with its parsed condition list and children.

    ``conditions`` is the parsed ``ContainerConditionList``,
    ``condition_text`` its CSSOM-normalized string, ``rules`` the child rules
    in source order, ``index`` the position in the containing rule list,
    ``source_order`` the document-order number, ``parent_rule`` the enclosing
    rule (or ``None``), ``layer`` the enclosing cascade layer path, and
    ``raw`` the parser :class:`~fastenough.css.parser.AtRule`.
    """

    __slots__ = (
        "conditions",
        "index",
        "layer",
        "parent_rule",
        "raw",
        "rules",
        "source_order",
    )

    def __init__(
        self,
        conditions: _container.ContainerConditionList,
        rules: list[Any],
        index: int,
        source_order: int,
        parent_rule: Any,
        layer: tuple[str | AnonymousLayer, ...],
        raw: parser.AtRule,
    ) -> None:
        self.conditions = conditions
        self.rules = rules
        self.index = index
        self.source_order = source_order
        self.parent_rule = parent_rule
        self.layer = layer
        self.raw = raw

    @property
    def condition_text(self) -> str:
        return str(self.conditions)

    @property
    def container_name(self) -> str:
        if len(self.conditions) == 1:
            return self.conditions[0].name or ""
        return ""

    @property
    def container_query(self) -> str:
        if len(self.conditions) == 1 and self.conditions[0].query is not None:
            return str(self.conditions[0].query)
        return ""

    def __repr__(self) -> str:
        return f"ContainerRule({self.condition_text!r}, {len(self.rules)} rules)"


class NamespaceRule:
    """An ``@namespace`` rule (CSS Namespaces 3).

    ``prefix`` is ``None`` for the default namespace. ``index``,
    ``source_order``, ``parent_rule`` (always ``None``) and ``raw`` follow the
    other rule objects. The declarations only affect the selectors of the
    sheet that holds the rule.
    """

    __slots__ = ("index", "parent_rule", "prefix", "raw", "source_order", "uri")

    def __init__(
        self,
        prefix: str | None,
        uri: str,
        index: int,
        source_order: int,
        raw: parser.AtRule,
    ) -> None:
        self.prefix = prefix
        self.uri = uri
        self.index = index
        self.source_order = source_order
        self.parent_rule = None
        self.raw = raw

    def __repr__(self) -> str:
        return f"NamespaceRule({self.prefix!r}, {self.uri!r})"


def _is_namespace_at_rule(raw):
    return (
        isinstance(raw, parser.AtRule)
        and raw.name.isascii()
        and raw.name.lower() == "namespace"
    )


def _parse_namespace_prelude(prelude):
    """``(prefix or None, uri)``, or ``None`` when the prelude is invalid."""
    items = [
        item for item in prelude if not isinstance(item, tokenizer.WhitespaceToken)
    ]
    prefix = None
    if items and isinstance(items[0], tokenizer.IdentToken):
        prefix = items.pop(0).value
    if len(items) != 1:
        return None
    item = items[0]
    if isinstance(item, (tokenizer.StringToken, tokenizer.URLToken)):
        return prefix, item.value
    if isinstance(item, parser.Function) and item.name.lower() == "url":
        arguments = [
            argument
            for argument in item.arguments
            if not isinstance(argument, tokenizer.WhitespaceToken)
        ]
        if len(arguments) == 1 and isinstance(arguments[0], tokenizer.StringToken):
            return prefix, arguments[0].value
    return None


class LayerStatementRule:
    """An ``@layer a, b;`` statement declaring layers without rules.

    ``names`` holds the names as written, a tuple of segment tuples.
    ``layers`` holds the full paths, including any enclosing layers, in the
    order the statement lists them, so the resolver can fix their order.
    ``index``, ``source_order``, ``parent_rule`` and ``raw`` follow the other
    rule objects.
    """

    __slots__ = ("index", "layers", "names", "parent_rule", "raw", "source_order")

    def __init__(
        self,
        names: tuple[tuple[str, ...], ...],
        layers: tuple[tuple[str | AnonymousLayer, ...], ...],
        index: int,
        source_order: int,
        parent_rule: Any,
        raw: parser.AtRule,
    ) -> None:
        self.names = names
        self.layers = layers
        self.index = index
        self.source_order = source_order
        self.parent_rule = parent_rule
        self.raw = raw

    def __repr__(self) -> str:
        return f"LayerStatementRule({self.names!r})"


class KeyframeRule:
    """One keyframe block inside a :class:`KeyframesRule`.

    ``offsets`` holds the keyframe selector's percentages as floats in the
    order written, with ``from``/``to`` mapped to 0 and 100 (CSSOM's
    ``CSSKeyframeRule.keyText`` writes them as percentages). ``declarations``
    are the non-important declarations in source order; ``!important`` ones
    are invalid inside keyframes and are dropped (CSS Animations 1 §3).
    ``longhands`` are their validated expansions, ``index`` the position in
    the keyframes rule's block and ``parent_rule`` the owning
    :class:`KeyframesRule`.
    """

    __slots__ = (
        "declarations",
        "index",
        "longhands",
        "offsets",
        "parent_rule",
        "raw",
    )

    def __init__(
        self,
        offsets: tuple[float, ...],
        declarations: Sequence[parser.Declaration],
        longhands: Sequence[
            properties.LonghandDeclaration | properties.PendingSubstitution
        ],
        index: int,
        parent_rule: KeyframesRule,
        raw: parser.QualifiedRule,
    ) -> None:
        self.offsets = offsets
        self.declarations = declarations
        self.longhands = longhands
        self.index = index
        self.parent_rule = parent_rule
        self.raw = raw

    def __repr__(self) -> str:
        return f"KeyframeRule({self.offsets!r}, index={self.index})"


class KeyframesRule:
    """A parsed ``@keyframes`` rule (CSS Animations 1 section 3).

    ``name`` is the keyframes name's codepoint text (idents and strings are
    equivalent, and comparison is case-sensitive). ``rules`` holds the
    :class:`KeyframeRule` children in source order. ``layer`` is the full
    cascade layer path (``()`` when unlayered), which the resolver uses to
    pick the winning definition across layers; ``source_order``,
    ``parent_rule`` and ``raw`` follow the other rule objects. A
    ``@-webkit-keyframes`` rule parses to the same object, as the Compat
    Standard aliases it (and the source spelling is not kept).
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

    def __init__(
        self,
        name: str,
        layer: tuple[str | AnonymousLayer, ...],
        rules: list[KeyframeRule],
        index: int,
        source_order: int,
        parent_rule: Any,
        raw: parser.AtRule,
    ) -> None:
        self.name = name
        self.layer = layer
        self.rules = rules
        self.index = index
        self.source_order = source_order
        self.parent_rule = parent_rule
        self.raw = raw

    def __repr__(self) -> str:
        return (
            f"KeyframesRule({self.name!r}, {len(self.rules)} keyframes,"
            f" source_order={self.source_order})"
        )


class PropertyRule:
    """A valid ``@property`` rule (CSS Properties and Values API 1 §3).

    ``name`` is the custom property, ``--`` included. ``syntax`` is the syntax
    string as written, ``inherits`` a boolean, and ``initial_value`` the
    component values of ``initial-value``, or ``None`` when a rule with
    ``syntax: "*"`` has none. ``layer``, ``source_order``, ``parent_rule`` and
    ``raw`` follow the other rule objects. Which rule of a name applies is up
    to :meth:`~fastenough.css.StyleResolver.registered_property`.
    """

    __slots__ = (
        "_definition",
        "index",
        "inherits",
        "initial_value",
        "layer",
        "name",
        "parent_rule",
        "raw",
        "source_order",
        "syntax",
    )

    def __init__(
        self,
        name: str,
        syntax: str,
        inherits: bool,
        initial_value: tuple | None,
        definition: tuple,
        layer: tuple[str | AnonymousLayer, ...],
        index: int,
        source_order: int,
        parent_rule: Any,
        raw: parser.AtRule,
    ) -> None:
        self.name = name
        self.syntax = syntax
        self.inherits = inherits
        self.initial_value = initial_value
        self._definition = definition
        self.layer = layer
        self.index = index
        self.source_order = source_order
        self.parent_rule = parent_rule
        self.raw = raw

    def __repr__(self) -> str:
        return (
            f"PropertyRule({self.name!r}, syntax={self.syntax!r},"
            f" inherits={self.inherits}, source_order={self.source_order})"
        )


class FontFaceRule:
    """A parsed ``@font-face`` rule (CSS Fonts 4 section 4.1).

    ``declarations`` holds the raw :class:`~fastenough.css.parser.Declaration`
    list (filtering out parse errors) in source order; ``descriptors`` maps
    each valid canonical descriptor name to its parsed value (last valid
    declaration wins; ``!important`` declarations and unsupported descriptors
    are ignored). A rule missing ``font-family`` or ``src`` is still kept in
    the stylesheet, as Fonts 4 requires, and excluded by
    :meth:`~fastenough.css.StyleResolver.font_faces`.
    """

    __slots__ = (
        "declarations",
        "descriptors",
        "index",
        "layer",
        "parent_rule",
        "raw",
        "source_order",
    )

    def __init__(
        self,
        layer: tuple[str | AnonymousLayer, ...],
        declarations: list[parser.Declaration],
        descriptors: dict[str, Any],
        index: int,
        source_order: int,
        parent_rule: Any,
        raw: parser.AtRule,
    ) -> None:
        self.layer = layer
        self.declarations = declarations
        self.descriptors = descriptors
        self.index = index
        self.source_order = source_order
        self.parent_rule = parent_rule
        self.raw = raw

    def __repr__(self) -> str:
        family = self.descriptors.get("font-family")
        return (
            f"FontFaceRule({family!r}, {len(self.descriptors)} descriptors,"
            f" source_order={self.source_order})"
        )


class ImportRule:
    """An ``@import`` rule and, when it was loaded, the imported sheet.

    ``href`` is the URL as written, ``url`` the resolved URL, and ``layer``
    the full cascade layer path of the imported contents (``None`` when the
    import is not layered). ``supports`` is the parsed
    :class:`~fastenough.css.supports.SupportsCondition` or ``None``, with the
    condition's source text in ``supports_text``; ``media`` is the parsed
    :class:`~fastenough.css.media.MediaQueryList` and ``media_text`` its source
    text. ``stylesheet`` is the imported :class:`StyleSheet` or ``None`` when
    the import was not loaded (no loader, a false ``supports`` condition, a
    cycle, the import or repeat limit, a failed load or an invalid load
    result).
    ``load_error`` holds the exception a loader raised for this import, if
    any. ``index``, ``source_order``, ``parent_rule`` and ``raw`` follow the
    other rule objects; ``parent_rule`` is always ``None`` because imports are
    only valid at the top level of a sheet.
    """

    __slots__ = (
        "href",
        "index",
        "layer",
        "load_error",
        "media",
        "media_text",
        "parent_rule",
        "raw",
        "source_order",
        "stylesheet",
        "supports",
        "supports_text",
        "url",
    )

    def __init__(
        self,
        href: str,
        url: str,
        layer: tuple[str | AnonymousLayer, ...] | None,
        supports: supports.SupportsCondition | None,
        supports_text: str | None,
        media: media.MediaQueryList,
        media_text: str,
        stylesheet: StyleSheet | None,
        load_error: BaseException | None,
        index: int,
        source_order: int,
        parent_rule: Any,
        raw: parser.AtRule,
    ) -> None:
        self.href = href
        self.url = url
        self.layer = layer
        self.supports = supports
        self.supports_text = supports_text
        self.media = media
        self.media_text = media_text
        self.stylesheet = stylesheet
        self.load_error = load_error
        self.index = index
        self.source_order = source_order
        self.parent_rule = parent_rule
        self.raw = raw

    def __repr__(self) -> str:
        return f"ImportRule({self.url!r})"


class StyleSheet:
    """A stylesheet: an origin and its rules in source order.

    ``rules`` holds :class:`StyleRule`, :class:`MediaRule`,
    :class:`SupportsRule`, :class:`LayerBlockRule`,
    :class:`LayerStatementRule`, :class:`ImportRule` and the raw
    :class:`~fastenough.css.parser.AtRule` objects, in source order. Rules
    dropped because their selector did not compile, ``@supports`` rules with
    an invalid condition, invalid ``@layer`` rules and invalid ``@import``
    rules are not in the list; ``dropped_rules`` counts them.

    ``url`` is the sheet's base URL: the root's ``base_url`` or an imported
    sheet's resolved URL, and ``None`` for a sheet parsed without one.
    ``owner_rule`` is the :class:`ImportRule` that loaded an imported sheet,
    the CSSOM ``ownerRule``, and ``None`` for a root sheet.
    ``owner_node`` is the owning element (for example a ``<style>`` or
    ``<link>``), ``href`` is the resolved link URL (``None`` for ``<style>``),
    ``title`` is the style sheet title (empty string normalized to ``None``),
    ``alternate`` is whether the sheet is an alternate style sheet,
    ``disabled`` is whether the sheet is disabled (writable per CSSOM;
    toggling it takes effect in a new :class:`StyleResolver`), ``media`` is
    the :class:`~fastenough.css.media.MediaQueryList` (or ``None`` for all),
    and ``load_error`` holds the exception when a linked sheet failed to load.
    """

    __slots__ = (
        "alternate",
        "disabled",
        "document_mode",
        "dropped_rules",
        "href",
        "load_error",
        "media",
        "origin",
        "owner_node",
        "owner_rule",
        "rules",
        "title",
        "url",
    )

    def __init__(
        self,
        origin: Origin,
        rules: list[Any],
        dropped_rules: int = 0,
        *,
        url: str | None = None,
        owner_rule: ImportRule | None = None,
        owner_node: Any = None,
        href: str | None = None,
        title: str | None = None,
        alternate: bool = False,
        disabled: bool = False,
        media: media.MediaQueryList | None = None,
        load_error: BaseException | None = None,
        document_mode: str = "no-quirks",
    ) -> None:
        self.origin = origin
        self.rules = rules
        self.dropped_rules = dropped_rules
        self.url = url
        self.owner_rule = owner_rule
        self.owner_node = owner_node
        self.href = href
        self.title = title
        self.alternate = bool(alternate)
        self.disabled = bool(disabled)
        self.media = media
        self.load_error = load_error
        self.document_mode = document_mode

    def __repr__(self) -> str:
        return (
            f"StyleSheet({self.origin}, {len(self.rules)} rules,"
            f" {self.dropped_rules} dropped)"
        )

    def style_rules(self) -> Iterator[StyleRule]:
        """Iterate every style rule in document order, conditionals included.

        Nested rules come after their containing style rule, in source order.
        Rules inside an ``@media``, ``@supports`` or ``@layer`` block are
        yielded whether or not a condition matches; evaluation belongs to the
        resolver. Imported sheets are descended into in place, so their rules
        appear where the ``@import`` is.
        """
        stack = list(reversed(self.rules))
        while stack:
            rule = stack.pop()
            if isinstance(rule, StyleRule):
                yield rule
                stack.extend(reversed(rule.rules))
            elif isinstance(rule, ImportRule):
                if rule.stylesheet is not None:
                    stack.extend(reversed(rule.stylesheet.rules))
            elif isinstance(
                rule,
                (MediaRule, SupportsRule, LayerBlockRule, ScopeRule, ContainerRule),
            ):
                stack.extend(reversed(rule.rules))


class _DeclarationRun:
    """One run of adjacent declarations inside a block-contents list."""

    __slots__ = ("declarations",)

    def __init__(self, declarations):
        self.declarations = declarations


def _group_block_contents(items):
    """Group ``parse_block_contents`` output into runs and rules.

    Adjacent declarations become one :class:`_DeclarationRun`; a
    :class:`~fastenough.css.parser.ParseError` is ignored and does not end a
    run. Every qualified rule and at-rule ends the current run, whether or not
    it turns out valid, as the spec requires.
    """
    groups = []
    run = []
    for item in items:
        if isinstance(item, parser.Declaration):
            run.append(item)
        elif isinstance(item, parser.ParseError):
            continue
        else:
            if run:
                groups.append(_DeclarationRun(tuple(run)))
                run = []
            groups.append(item)
    if run:
        groups.append(_DeclarationRun(tuple(run)))
    return groups


def _mentions_url(component_values):
    """Whether a declaration value contains a ``url()`` anywhere, iteratively."""
    stack = [component_values]
    while stack:
        for item in stack.pop():
            if isinstance(item, tokenizer.URLToken):
                return True
            if isinstance(item, parser.Function):
                # An image-set() option may name its URL as a plain string.
                if item.name.lower() in (
                    "url",
                    "src",
                    "image-set",
                    "-webkit-image-set",
                ):
                    return True
                stack.append(item.arguments)
            elif isinstance(item, parser.SimpleBlock):
                stack.append(item.content)
    return False


def _with_base(value, base):
    """``value`` with every :class:`values.URL` inside it given ``base``.

    Walks tuples and frozen dataclasses (gradients, content items, font
    sources) and rebuilds only the containers that changed.
    """
    if isinstance(value, values.URL):
        return value if value.base is not None else values.URL(value.value, base)
    if type(value) is tuple:
        rebuilt = tuple(_with_base(item, base) for item in value)
        return (
            value
            if all(a is b for a, b in zip(rebuilt, value, strict=True))
            else rebuilt
        )
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        changes = {}
        for field in dataclasses.fields(value):
            current = getattr(value, field.name)
            rebuilt = _with_base(current, base)
            if rebuilt is not current:
                changes[field.name] = rebuilt
        return dataclasses.replace(value, **changes) if changes else value
    return value


def _prepare_declarations(declarations, base=None, *, user_agent=False, quirks=False):
    """Lowercase property names and expand declarations into longhands.

    With ``base`` (the sheet's base URL), every ``url()`` in a longhand
    value records it, so the reference resolves against its own sheet.

    ``user_agent`` is true only for a user-agent sheet: it alone may use the
    internal keywords (``text-align: -internal-th-center``).
    """
    parse = (
        properties.parse_user_agent_declaration
        if user_agent
        else properties.parse_declaration
    )
    for declaration in declarations:
        declaration.name = normalize_property_name(declaration.name)
    longhands = []
    for position, declaration in enumerate(declarations):
        parsed = (
            parse(declaration.name, declaration.value, quirks=True)
            if quirks
            else parse(declaration.name, declaration.value)
        )
        if parsed is None:
            continue
        parsed = properties.collapse_all(declaration.name, parsed)
        if base is not None and _mentions_url(declaration.value):
            parsed = {name: _with_base(value, base) for name, value in parsed.items()}
        for longhand_name, longhand_value in parsed.items():
            longhands.append(
                properties.LonghandDeclaration(
                    longhand_name,
                    longhand_value,
                    declaration.important,
                    position,
                )
            )
    return tuple(longhands)


def _block_contents(content, work):
    """``parser.parse_block_contents``, ticking ``work`` when it is reported."""
    if work is not None:
        content = parser.TokenStream(content)
        content.tick = work.tick
    return parser.parse_block_contents(content)


def _block_items(raw, style_rule, work):
    """The items of a block: rule list at the top, block contents when nested."""
    if style_rule is None:
        content = raw.content
        if work is not None:
            content = parser.TokenStream(content)
            content.tick = work.tick
        return list(parser.parse_rule_list(content))
    return _group_block_contents(_block_contents(raw.content, work))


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


def _is_scope_at_rule(raw):
    return (
        isinstance(raw, parser.AtRule)
        and raw.name.isascii()
        and raw.name.lower() == "scope"
    )


def _is_container_at_rule(raw):
    return (
        isinstance(raw, parser.AtRule)
        and raw.name.isascii()
        and raw.name.lower() == "container"
    )


@functools.cache
def _scope_declarations_selector():
    """The ``:where(:scope)`` selector used for declarations directly in ``@scope``."""
    return selectors.compile(":where(:scope)")


def _parse_scope_prelude(prelude, style_rule, in_scope, namespaces):
    """Parse ``[ ( <scope-start> ) ]? [ to ( <scope-end> ) ]?``; None if invalid."""
    items = [
        item for item in prelude if not isinstance(item, tokenizer.WhitespaceToken)
    ]
    index = 0
    start_text = None
    end_text = None
    if (
        index < len(items)
        and isinstance(items[index], parser.SimpleBlock)
        and items[index].type == "()"
    ):
        if not items[index].closed:
            return None
        start_text = parser.source_text(items[index].content).strip()
        if not start_text:
            return None
        index += 1
    if index < len(items):
        tok = items[index]
        if not (
            isinstance(tok, tokenizer.IdentToken)
            and tok.value.isascii()
            and tok.value.lower() == "to"
        ):
            return None
        index += 1
        if (
            index >= len(items)
            or not isinstance(items[index], parser.SimpleBlock)
            or items[index].type != "()"
            or not items[index].closed
        ):
            return None
        end_text = parser.source_text(items[index].content).strip()
        if not end_text:
            return None
        index += 1
    if index != len(items):
        return None
    try:
        if start_text is None:
            start = None
        elif style_rule is not None:
            start = selectors.compile_relative(
                start_text, style_rule.selector, namespaces=namespaces
            )
        elif in_scope:
            start = selectors._compile_scope_relative(start_text, namespaces=namespaces)
        else:
            start = selectors.compile(start_text, namespaces=namespaces)
        if start is not None and any(
            s.pseudo_element is not None for s in start.selectors
        ):
            return None
        if end_text is None:
            end = None
        else:
            end = selectors._compile_scope_relative(end_text, namespaces=namespaces)
            if any(s.pseudo_element is not None for s in end.selectors):
                return None
    except selectors.SelectorError:
        return None
    return (start, end)


def _is_import_at_rule(raw):
    return (
        isinstance(raw, parser.AtRule)
        and raw.name.isascii()
        and raw.name.lower() == "import"
    )


def _is_keyframes_at_rule(raw):
    return (
        isinstance(raw, parser.AtRule)
        and raw.name.isascii()
        and raw.name.lower() in ("keyframes", "-webkit-keyframes")
    )


def _is_font_face_at_rule(raw):
    return (
        isinstance(raw, parser.AtRule)
        and raw.name.isascii()
        and raw.name.lower() == "font-face"
    )


def _is_property_at_rule(raw):
    return (
        isinstance(raw, parser.AtRule)
        and raw.name.isascii()
        and raw.name.lower() == "property"
    )


def _parse_property_rule(raw, layer, position, source_order, parent):
    """Compile one ``@property`` at-rule, or ``None`` if invalid."""
    if raw.content is None:
        return None
    prelude = [
        item for item in raw.prelude if not isinstance(item, tokenizer.WhitespaceToken)
    ]
    # One <dashed-ident>; the draft's comma list is not in Chrome 158.
    if len(prelude) != 1 or not isinstance(prelude[0], tokenizer.IdentToken):
        return None
    name = prelude[0].value
    if not name.startswith("--") or name == "--":
        return None
    descriptors = _registered.parse_descriptors(raw.content)
    if descriptors is None:
        return None
    return PropertyRule(
        name,
        descriptors.syntax,
        descriptors.inherits,
        descriptors.initial_value,
        descriptors.definition,
        layer,
        position,
        source_order,
        parent,
        raw,
    )


def _parse_font_face_rule(raw, layer, position, source_order, parent, base):
    """Compile one ``@font-face`` at-rule, or ``None`` if structurally invalid."""
    if raw.content is None:
        return None
    for item in raw.prelude:
        if getattr(item, "type", None) != "whitespace":
            return None
    declarations = [
        item
        for item in parser.parse_declaration_list(raw.content)
        if isinstance(item, parser.Declaration)
    ]
    descriptors = {}
    for decl in declarations:
        if decl.important:
            continue
        parsed = properties.parse_font_face_descriptor(decl.name, decl.value)
        if parsed is not None:
            canon, value = parsed
            if canon == "src" and base is not None:
                value = _with_base(value, base)
            descriptors[canon] = value
    return FontFaceRule(
        layer, declarations, descriptors, position, source_order, parent, raw
    )


def _parse_keyframes_name(prelude):
    """The name of an ``@keyframes`` rule, or ``None`` when invalid.

    ``<keyframes-name> = <custom-ident> | <string>``: an ident excludes the
    CSS-wide keywords, ``default`` and ``none``; a string must not be empty.
    The name is kept exactly as written because names are case-sensitive.
    """
    index = _skip_whitespace(prelude, 0)
    if index >= len(prelude):
        return None
    item = prelude[index]
    index = _skip_whitespace(prelude, index + 1)
    if index != len(prelude):
        return None
    if isinstance(item, tokenizer.IdentToken):
        lowered = item.value.lower() if item.value.isascii() else item.value
        if _is_css_wide_keyword(item.value) or lowered in ("none", "default"):
            return None
        return item.value
    if isinstance(item, tokenizer.StringToken):
        return item.value or None
    return None


def _parse_keyframe_selector(prelude):
    """The percentages of one keyframe block's selector list, or ``None``.

    ``<keyframe-selector> = from | to | <percentage [0,100]>``, comma
    separated. ``from`` is 0 and ``to`` is 100; a value outside the range
    or a unitless number makes the whole keyframe block invalid (CSS
    Animations 1 section 3).
    """
    offsets = []
    for segment in _comma_segments(prelude):
        if len(segment) != 1:
            return None
        item = segment[0]
        if isinstance(item, tokenizer.IdentToken):
            name = item.value.lower() if item.value.isascii() else item.value
            if name == "from":
                offsets.append(0.0)
                continue
            if name == "to":
                offsets.append(100.0)
                continue
            return None
        if isinstance(item, tokenizer.PercentageToken):
            value = float(item.value)
            if not 0.0 <= value <= 100.0:
                return None
            offsets.append(value + 0.0)
            continue
        return None
    return tuple(offsets) if offsets else None


def _comma_segments(items):
    """Split component values at top-level commas, trimming whitespace."""
    segments = [[]]
    for item in items:
        if isinstance(item, tokenizer.CommaToken):
            segments.append([])
        elif not isinstance(item, tokenizer.WhitespaceToken):
            segments[-1].append(item)
    return segments


def _parse_keyframe_block(raw, keyframes_rule, index, *, quirks=False):
    """One keyframe block, or ``None`` when its selector is invalid."""
    offsets = _parse_keyframe_selector(raw.prelude)
    if offsets is None:
        return None
    declarations = []
    longhands = []
    position = 0
    for item in parser.parse_block_contents(raw.content):
        if not isinstance(item, parser.Declaration):
            continue
        item.name = normalize_property_name(item.name)
        if item.important:
            # CSS Animations 1 section 3: !important declarations inside
            # keyframes are invalid and ignored.
            continue
        declarations.append(item)
        parsed = properties.parse_declaration(item.name, item.value, quirks=quirks)
        if parsed is None:
            continue
        for longhand_name, longhand_value in parsed.items():
            longhands.append(
                properties.LonghandDeclaration(
                    longhand_name, longhand_value, False, position
                )
            )
        position += 1
    return KeyframeRule(
        offsets, declarations, tuple(longhands), index, keyframes_rule, raw
    )


# Raw at-rules that end the import section when they appear before an
# ``@import``. The decision is by name only, not by validating the at-rule's
# grammar: an unknown at-rule is ignored, so it does not end the section, as
# browsers do. ``media``, ``supports`` and ``layer`` have their own branches,
# and ``charset`` and ``supports-condition`` never end the section.
_IMPORT_ENDING_AT_RULES = frozenset(
    {
        "namespace",
        "font-face",
        "keyframes",
        "-webkit-keyframes",
        "page",
        "counter-style",
        "property",
        "font-feature-values",
        "font-palette-values",
        "container",
        "scope",
        "starting-style",
        "view-transition",
        "position-try",
    }
)


def _ends_import_section(raw):
    """Whether a kept raw at-rule ends the import section, by name only."""
    return (
        isinstance(raw, parser.AtRule)
        and raw.name.isascii()
        and raw.name.lower() in _IMPORT_ENDING_AT_RULES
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


def _layer_name_at(components, index, max_segments=MAX_LAYER_DEPTH):
    """Parse one ``<layer-name>`` at ``index``.

    Returns ``(segments, next_index)`` or ``None`` when the component values
    there are not ``<ident> [ '.' <ident> ]*`` with no intervening
    whitespace. A CSS-wide keyword segment makes the name invalid. Once the
    name has ``max_segments`` segments and another one follows, it returns
    ``None`` immediately instead of building a longer tuple.
    """
    if index >= len(components) or not isinstance(
        components[index], tokenizer.IdentToken
    ):
        return None
    if max_segments < 1:
        return None
    segments = [components[index].value]
    index += 1
    while (
        index + 1 < len(components)
        and isinstance(components[index], tokenizer.DelimToken)
        and components[index].value == "."
        and isinstance(components[index + 1], tokenizer.IdentToken)
    ):
        if len(segments) >= max_segments:
            return None
        segments.append(components[index + 1].value)
        index += 2
    if any(_is_css_wide_keyword(segment) for segment in segments):
        return None
    return tuple(segments), index


def _parse_layer_block_name(prelude, max_segments=MAX_LAYER_DEPTH):
    """Parse an ``@layer`` block prelude.

    Returns ``(name, valid)``, where ``name`` is ``None`` for an anonymous
    block and a tuple of segments otherwise. A missing name is valid; a name
    followed by anything other than whitespace, such as a comma-separated
    list, is not. ``max_segments`` is how many segments the enclosing path
    still has room for.
    """
    index = _skip_whitespace(prelude, 0)
    if index >= len(prelude):
        return None, True
    parsed = _layer_name_at(prelude, index, max_segments)
    if parsed is None:
        return None, False
    name, index = parsed
    index = _skip_whitespace(prelude, index)
    if index != len(prelude):
        return None, False
    return name, True


def _parse_layer_statement_names(prelude, max_segments=MAX_LAYER_DEPTH):
    """Parse the comma-separated names of an ``@layer`` statement."""
    index = _skip_whitespace(prelude, 0)
    names = []
    while True:
        parsed = _layer_name_at(prelude, index, max_segments)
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


_INVALID_IMPORT = object()


def _import_url_at(components, index):
    """The URL of an ``@import`` prelude, or ``None`` when it is invalid.

    The three forms are a ``URLToken``, a ``url()`` function whose argument is
    exactly one string, and a bare string.
    """
    if index >= len(components):
        return None
    item = components[index]
    if isinstance(item, (tokenizer.URLToken, tokenizer.StringToken)):
        return item.value, index + 1
    if not (
        isinstance(item, parser.Function)
        and item.name.isascii()
        and item.name.lower() == "url"
    ):
        return None
    arguments = item.arguments
    inner = _skip_whitespace(arguments, 0)
    if inner >= len(arguments) or not isinstance(
        arguments[inner], tokenizer.StringToken
    ):
        return None
    value = arguments[inner].value
    inner = _skip_whitespace(arguments, inner + 1)
    if inner != len(arguments):
        return None
    return value, index + 1


def _import_layer_at(components, index, max_segments):
    """The optional layer of an ``@import`` prelude.

    Returns ``(None, index)`` when no layer is present, ``_INVALID_IMPORT``
    when it is invalid, and ``(segments, index)`` otherwise. ``segments`` is
    ``(AnonymousLayer(),)`` for a bare ``layer`` keyword.
    """
    if index >= len(components):
        return None, index
    item = components[index]
    if (
        isinstance(item, tokenizer.IdentToken)
        and item.value.isascii()
        and item.value.lower() == "layer"
    ):
        return (AnonymousLayer(),), index + 1
    if not (
        isinstance(item, parser.Function)
        and item.name.isascii()
        and item.name.lower() == "layer"
    ):
        return None, index
    arguments = item.arguments
    inner = _skip_whitespace(arguments, 0)
    parsed = _layer_name_at(arguments, inner, max_segments)
    if parsed is None:
        return _INVALID_IMPORT
    name, inner = parsed
    inner = _skip_whitespace(arguments, inner)
    if inner != len(arguments):
        return _INVALID_IMPORT
    return name, index + 1


def _import_supports_at(components, index):
    """The optional ``supports()`` condition of an ``@import`` prelude.

    Returns ``(None, index)`` when absent, ``_INVALID_IMPORT`` when both the
    condition and the implied-parentheses declaration form are invalid, and
    ``((condition, text), index)`` otherwise.
    """
    if index >= len(components):
        return None, index
    item = components[index]
    if not (
        isinstance(item, parser.Function)
        and item.name.isascii()
        and item.name.lower() == "supports"
    ):
        return None, index
    text = parser.source_text(item.arguments).strip()
    condition = supports.parse_supports_condition(item.arguments)
    if condition is None:
        condition = supports.parse_supports_condition("(" + text + ")")
    if condition is None:
        return _INVALID_IMPORT
    return (condition, text), index + 1


def _parse_import_prelude(prelude, layer, max_segments):
    """Parse an ``@import`` prelude into its parts, or return ``None``.

    The parts are ``(href, layer_segments, supports, supports_text, media,
    media_text)``. ``layer_segments`` is ``None`` when the import is not
    layered; the caller prefixes it with the importing sheet's layer.
    """
    index = _skip_whitespace(prelude, 0)
    parsed = _import_url_at(prelude, index)
    if parsed is None:
        return None
    href, index = parsed
    index = _skip_whitespace(prelude, index)
    layer_result = _import_layer_at(prelude, index, max_segments)
    if layer_result is _INVALID_IMPORT:
        return None
    layer_segments, index = layer_result
    index = _skip_whitespace(prelude, index)
    parsed = _import_supports_at(prelude, index)
    if parsed is _INVALID_IMPORT:
        return None
    value, index = parsed
    if value is None:
        condition = None
        condition_text = ""
    else:
        condition, condition_text = value
    media_text = parser.source_text(prelude[index:]).strip()
    media_list = media.parse_media_query_list(prelude[index:])
    return href, layer_segments, condition, condition_text, media_list, media_text


_CHARSET_PREFIX = b'@charset "'
_CHARSET_PRESCAN_LIMIT = 1024


def _sniff_charset_at_rule(data):
    """Return the encoding named by an exact ``@charset "...";`` prefix, or ``None``."""
    buf = bytes(data[:_CHARSET_PRESCAN_LIMIT])
    if not buf.startswith(_CHARSET_PREFIX):
        return None
    end = buf.find(b'"', len(_CHARSET_PREFIX))
    if end == -1 or end + 1 >= len(buf) or buf[end + 1] != 0x3B:  # ';'
        return None
    label_bytes = buf[len(_CHARSET_PREFIX) : end]
    if not all(b < 0x80 for b in label_bytes):
        return None
    encoding = get_encoding(label_bytes.decode("ascii"))
    if encoding in ("UTF-16BE", "UTF-16LE"):
        return "UTF-8"
    return encoding


def _decode_stylesheet_bytes(
    data,
    *,
    protocol_encoding=None,
    environment_encoding=None,
):
    """Decode stylesheet bytes per CSS Syntax Level 3 §3.2.

    Returns ``(text, encoding)`` where ``encoding`` is the canonical WHATWG
    encoding name actually used to decode ``data``.
    """
    bom = bom_sniff(data)
    if bom is not None:
        offset = 3 if bom == "UTF-8" else 2
        payload = (
            memoryview(data)[offset:] if not isinstance(data, bytes) else data[offset:]
        )
        return decode(payload, bom), bom

    fallback = None
    if protocol_encoding is not None:
        fallback = get_encoding(protocol_encoding)
    if fallback is None:
        fallback = _sniff_charset_at_rule(data)
    if fallback is None and environment_encoding is not None:
        fallback = get_encoding(environment_encoding)
    if fallback is None:
        fallback = "UTF-8"
    return decode(data, fallback), fallback


def decode_stylesheet(loaded: object) -> str | None:
    """The text of what a loader returned for a style sheet (a ``str``,
    ``bytes``, ``(bytes, protocol_encoding)`` or
    :class:`~fastenough.utils.resource.Resource`), decoded per CSS Syntax 3
    §3.2; ``None`` when it is none of these."""
    loaded = _unwrap_resource(loaded)
    if isinstance(loaded, str):
        return loaded
    encoding = None
    if isinstance(loaded, tuple) and len(loaded) == 2:
        loaded, encoding = loaded
    if not isinstance(loaded, (bytes, bytearray, memoryview)):
        return None
    return _decode_stylesheet_bytes(bytes(loaded), protocol_encoding=encoding)[0]


class _LoadBudget:
    """Shared load cache and parse budget across a document or stylesheet."""

    __slots__ = (
        "decoded_cache",
        "distinct_chars",
        "load_cache",
        "missing",
        "parsed_urls",
        "repeat_chars",
        "sheets_parsed",
    )

    def __init__(self):
        self.sheets_parsed = 0
        self.distinct_chars = 0
        self.repeat_chars = 0
        self.parsed_urls = set()
        self.load_cache = {}
        self.decoded_cache = {}
        # The error of a ``fetch`` whose loader returned ``None``, by URL.
        self.missing = {}


def _resolve_url(base_url, href):
    """Resolve ``href`` against ``base_url`` the way ``@import`` does."""
    if base_url is not None:
        return urljoin(base_url, href)
    return href


def _unwrap_resource(loaded):
    """A :class:`Resource` as the plain loader result it stands for."""
    if isinstance(loaded, Resource):
        # The charset of the Content-Type is the protocol encoding.
        if isinstance(loaded.data, str):
            return loaded.data
        return loaded.data, mime_charset(loaded.content_type)
    return loaded


def _result_error(loaded):
    """A ``TypeError`` when ``loaded`` is not something a loader may return."""
    if isinstance(loaded, (str, bytes, bytearray, memoryview)) or (
        isinstance(loaded, tuple)
        and len(loaded) == 2
        and isinstance(loaded[0], (bytes, bytearray, memoryview))
        and (loaded[1] is None or isinstance(loaded[1], str))
    ):
        return None
    return TypeError(
        "stylesheet loader returned "
        f"{type(loaded).__name__}, not str, bytes, "
        "(bytes, protocol_encoding), Resource or None"
    )


def _fetch(resolved, loader, budget, reporter):
    """Call ``loader`` as ``fetch`` work, returning its result or its error."""
    with reporter.start("fetch", resolved) as work:
        try:
            loaded = _unwrap_resource(loader(resolved))
        except Exception as error:  # noqa: BLE001 - a load failure is data
            # ``net`` reports from inside the loader.
            reporter.check(error)
            loaded = error
        if isinstance(loaded, BaseException):
            problem = loaded
        elif loaded is None:
            problem = budget.missing[resolved] = LookupError(
                f"stylesheet loader returned None for {resolved!r}"
            )
        else:
            problem = _result_error(loaded)
            if problem is not None:
                loaded = problem
        work.end(problem)
    return loaded


def _load_url(resolved, loader, environment_encoding, budget, reporter=None):
    """Fetch and decode ``resolved`` once per URL in ``budget``.

    Returns ``(text, encoding, error)`` where at most one of ``text`` and
    ``error`` is non-``None``; ``(None, None, None)`` means the loader returned
    ``None``.
    """
    if resolved in budget.load_cache:
        loaded = budget.load_cache[resolved]
    else:
        if reporter is None:
            try:
                loaded = loader(resolved)
            except Exception as error:  # noqa: BLE001 - a load failure is data
                loaded = error
        else:
            loaded = _fetch(resolved, loader, budget, reporter)
        budget.load_cache[resolved] = loaded
    if isinstance(loaded, BaseException):
        return None, None, loaded
    if loaded is None:
        return None, None, None
    loaded = _unwrap_resource(loaded)
    if isinstance(loaded, (bytes, bytearray, memoryview)):
        cache_key = (resolved, environment_encoding)
        cached = budget.decoded_cache.get(cache_key)
        if cached is None:
            cached = _decode_stylesheet_bytes(
                loaded, environment_encoding=environment_encoding
            )
            budget.decoded_cache[cache_key] = cached
        text, child_encoding = cached
        return text, child_encoding, None
    if (
        isinstance(loaded, tuple)
        and len(loaded) == 2
        and isinstance(loaded[0], (bytes, bytearray, memoryview))
        and (loaded[1] is None or isinstance(loaded[1], str))
    ):
        cache_key = (resolved, environment_encoding)
        cached = budget.decoded_cache.get(cache_key)
        if cached is None:
            cached = _decode_stylesheet_bytes(
                loaded[0],
                protocol_encoding=loaded[1],
                environment_encoding=environment_encoding,
            )
            budget.decoded_cache[cache_key] = cached
        text, child_encoding = cached
        return text, child_encoding, None
    if isinstance(loaded, str):
        return loaded, environment_encoding, None
    return None, None, _result_error(loaded)


def _charge_repeat_budget(resolved, length, budget):
    """Account for parsing ``resolved`` of ``length`` characters.

    Returns ``False`` when parsing it again would exceed
    :data:`IMPORT_REPEAT_ALLOWANCE`.
    """
    if resolved in budget.parsed_urls:
        if (
            budget.repeat_chars + length
            > budget.distinct_chars + IMPORT_REPEAT_ALLOWANCE
        ):
            return False
        budget.repeat_chars += length
    else:
        budget.parsed_urls.add(resolved)
        budget.distinct_chars += length
    budget.sheets_parsed += 1
    return True


class _SheetState:
    """The per-stylesheet state of one ``parse_stylesheet`` frame."""

    __slots__ = (
        "base_url",
        "chain",
        "dropped",
        "encoding",
        "href",
        "imports_ended",
        "imports_started",
        "namespaces",
        "namespaces_ended",
        "namespaces_scanned",
        "owner_rule",
        "url",
        "work",
    )

    def __init__(
        self, base_url, url, owner_rule, chain, encoding="UTF-8", *, href=None
    ):
        self.base_url = base_url
        self.url = url
        self.owner_rule = owner_rule
        self.chain = chain
        self.encoding = encoding
        self.href = href
        self.dropped = 0
        # The ``parse-stylesheet`` work of this sheet, when it is reported.
        self.work = None
        self.imports_started = False
        self.imports_ended = False
        self.namespaces = None
        self.namespaces_ended = False
        # How many top-level rules have been checked for one that ends the
        # place where ``@namespace`` may stand.
        self.namespaces_scanned = 0

    def allows_namespace(self, rules):
        """Whether only ``@import`` and ``@namespace`` count before here."""
        for rule in rules[self.namespaces_scanned :]:
            if not isinstance(
                rule,
                (
                    ImportRule,
                    NamespaceRule,
                    LayerStatementRule,
                    parser.AtRule,
                    parser.ParseError,
                ),
            ):
                self.namespaces_ended = True
        self.namespaces_scanned = len(rules)
        return not self.namespaces_ended

    def declare_namespace(self, prefix, uri):
        """Record a declaration; ``False`` when there are too many prefixes."""
        # The last declaration of a prefix wins.
        namespaces = self.namespaces or selectors.Namespaces()
        if prefix is None:
            self.namespaces = dataclasses.replace(namespaces, default=uri)
            return True
        prefixes = dict(namespaces.prefixes)
        if prefix not in prefixes and len(prefixes) >= MAX_NAMESPACE_PREFIXES:
            return False
        prefixes[prefix] = uri
        self.namespaces = dataclasses.replace(
            namespaces, prefixes=tuple(sorted(prefixes.items()))
        )
        return True


def parse_stylesheet(
    text: str | bytes | bytearray | memoryview,
    origin: Origin = Origin.AUTHOR,
    *,
    base_url: str | None = None,
    loader: StylesheetLoader | None = None,
    protocol_encoding: str | None = None,
    environment_encoding: str | None = None,
    progress: Callable[[ProgressEvent], object] | None = None,
    document_mode: str = "no-quirks",
) -> StyleSheet:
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
    invalid name, including a comma-separated list in a block prelude, and to
    a layer path longer than :data:`MAX_LAYER_DEPTH`. A statement
    ``@media ...;`` or ``@supports ...;`` without a block is invalid CSS and
    is dropped, but a valid ``@layer a, b;`` statement is kept as a
    :class:`LayerStatementRule` because it fixes the layer order. Every other
    at-rule stays raw.

    A qualified rule inside a style rule is a nested style rule: its prelude
    is compiled with :func:`fastenough.css.selectors.compile_relative` against
    the nearest ancestor style rule's selector. A nested selector error drops
    that rule with its contents (which are not parsed) and counts once, while
    the parent and siblings survive. Inside a style rule, ``@media``,
    ``@supports`` and ``@layer`` blocks are parsed as block contents, so
    declarations there become :class:`NestedDeclarationsRule` children.
    ``@container`` and ``@scope`` stay raw and unindexed, and ``@import`` is
    invalid inside a style rule and counted.

    ``@import`` is resolved against ``base_url`` with
    :func:`urllib.parse.urljoin` when a base URL is given, and its target is
    read through ``loader(url)``. Without a loader nothing is fetched and the
    :class:`ImportRule` is kept with ``stylesheet`` set to ``None``. The loader
    is called at most once per resolved URL per call, in document order, and
    may return ``str``, ``bytes``, ``(bytes, protocol_encoding)``, a
    :class:`~fastenough.utils.resource.Resource` (the ``charset`` of its
    ``content_type`` is the protocol encoding; the type itself is not checked)
    or ``None``; an exception it raises is stored on the rule and parsing
    continues. Bytes
    are decoded per CSS Syntax 3 §3.2 using the sheet's ``protocol_encoding``,
    ``@charset``, and ``environment_encoding`` (for ``@import``, the importing
    sheet's encoding). A false ``supports()`` condition forbids loading. Each
    loaded sheet is parsed into its own
    :class:`StyleSheet`, depth-first through the same explicit stack, at most
    :data:`MAX_IMPORTS` sheets per call, and its rules continue this sheet's
    ``source_order`` at the import's position. A cycle back to an ancestor URL
    is not loaded.

    A URL's first parse is free, but parsing the same URL again is charged
    against :data:`IMPORT_REPEAT_ALLOWANCE`: the total repeated text may not
    exceed the distinct imported text plus that allowance. An occurrence over
    the budget is skipped exactly like one past :data:`MAX_IMPORTS`: its
    :class:`ImportRule` stays with ``stylesheet`` and ``load_error`` set to
    ``None``. Both limits apply, and every parsed occurrence is its own
    :class:`StyleSheet` with fresh rule objects.

    ``progress`` is told how far it is (:mod:`fastenough.utils.progress`): one
    ``parse-stylesheet`` work per sheet, counted in rules at every depth with no
    total, imported sheets nested in their importer's, and one ``fetch`` around
    each call of ``loader``.
    """
    return _parse_stylesheet(
        text,
        origin,
        base_url=base_url,
        loader=loader,
        protocol_encoding=protocol_encoding,
        environment_encoding=environment_encoding,
        reporter=_reporter(progress),
        document_mode=document_mode,
    )


def _syntax_rules(text, work):
    """The rules of the syntax parser, reporting "still working" for ``work``."""
    if work is None:
        return list(parser.parse_stylesheet(text))
    stream = parser.TokenStream(
        tokenizer._Tokenizer(tokenizer.preprocess(text), False).tokenize(work.step)
    )
    stream.tick = work.tick
    return list(parser.parse_stylesheet(stream))


def _parse_stylesheet(
    text,
    origin=Origin.AUTHOR,
    *,
    base_url=None,
    loader=None,
    protocol_encoding=None,
    environment_encoding=None,
    budget=None,
    owner_node=None,
    href=None,
    title=None,
    alternate=False,
    disabled=False,
    sheet_media=None,
    reporter=None,
    document_mode="no-quirks",
):
    """Internal entry point shared by ``parse_stylesheet`` and ``document_stylesheets``."""
    resource = href if owner_node is not None else base_url
    with (
        nullcontext()
        if reporter is None
        else reporter.start("parse-stylesheet", resource)
    ) as work:
        return _parse_sheets(
            text,
            origin,
            base_url=base_url,
            loader=loader,
            protocol_encoding=protocol_encoding,
            environment_encoding=environment_encoding,
            budget=budget,
            owner_node=owner_node,
            href=href,
            title=title,
            alternate=alternate,
            disabled=disabled,
            sheet_media=sheet_media,
            reporter=reporter,
            work=work,
            document_mode=document_mode,
        )


def _parse_sheets(
    text,
    origin,
    *,
    base_url,
    loader,
    protocol_encoding,
    environment_encoding,
    budget,
    owner_node,
    href,
    title,
    alternate,
    disabled,
    sheet_media,
    reporter,
    work,
    document_mode,
):
    """Parse ``text`` and what it imports, as ``work`` when it is reported."""
    if isinstance(text, str):
        root_encoding = (
            get_encoding(environment_encoding)
            if environment_encoding is not None
            else None
        ) or "UTF-8"
    elif isinstance(text, (bytes, bytearray, memoryview)):
        text, root_encoding = _decode_stylesheet_bytes(
            text,
            protocol_encoding=protocol_encoding,
            environment_encoding=environment_encoding,
        )
    else:
        raise TypeError(
            f"stylesheet source must be str or bytes, not {type(text).__name__}"
        )

    quirks = document_mode == "quirks"
    if budget is None:
        budget = _LoadBudget()
    source_order = 0
    root_state = _SheetState(
        base_url,
        base_url,
        None,
        (base_url,) if base_url is not None else (),
        root_encoding,
        href=href,
    )
    root_state.work = work
    top_level = []
    stack = [[_syntax_rules(text, work), 0, top_level, None, (), root_state, None, 0]]
    root_sheet = None
    while stack:
        frame = stack[-1]
        (
            raw_rules,
            position,
            output,
            parent,
            layer,
            state,
            style_rule,
            scope_depth,
        ) = frame
        if position >= len(raw_rules):
            stack.pop()
            if parent is None:
                # Only the root and imported sheets have no parent rule.
                # Conditional and layer block frames pop without building a
                # throwaway sheet for their half-filled output.
                if state.owner_rule is None:
                    root_sheet = StyleSheet(
                        origin,
                        output,
                        state.dropped,
                        url=state.url,
                        owner_rule=None,
                        owner_node=owner_node,
                        href=state.href,
                        title=title,
                        alternate=alternate,
                        disabled=disabled,
                        media=sheet_media,
                        document_mode=document_mode,
                    )
                else:
                    state.owner_rule.stylesheet = StyleSheet(
                        origin,
                        output,
                        state.dropped,
                        url=state.url,
                        owner_rule=state.owner_rule,
                        href=state.href,
                        document_mode=document_mode,
                    )
                    if state.work is not None:
                        state.work.end()
            continue
        frame[1] += 1
        raw = raw_rules[position]
        if state.work is not None:
            if isinstance(raw, (parser.QualifiedRule, parser.AtRule)):
                state.work.advance()
            else:
                state.work.tick()
        if isinstance(raw, parser.QualifiedRule):
            selector_text = parser.source_text(raw.prelude).strip()
            try:
                if style_rule is None:
                    if scope_depth > 0:
                        selector = selectors._compile_scope_relative(
                            selector_text, namespaces=state.namespaces
                        )
                    else:
                        selector = selectors.compile(
                            selector_text, namespaces=state.namespaces
                        )
                else:
                    selector = selectors.compile_relative(
                        selector_text,
                        style_rule.selector,
                        namespaces=state.namespaces,
                    )
            except selectors.SelectorError:
                # An invalid nested rule is dropped with its contents; an
                # invalid top-level rule likewise. The parent survives.
                source_order += 1
                state.dropped += 1
                continue
            rule = StyleRule(
                selector,
                selector_text,
                [],
                position,
                raw,
                (),
                source_order,
                parent,
                layer,
            )
            source_order += 1
            output.append(rule)
            state.imports_ended = True
            groups = _group_block_contents(_block_contents(raw.content, state.work))
            # The leading declaration run belongs to the rule itself; every
            # later run becomes a nested declarations rule.
            if groups and isinstance(groups[0], _DeclarationRun):
                run = groups.pop(0)
                rule.declarations = list(run.declarations)
                rule.longhands = _prepare_declarations(
                    rule.declarations,
                    state.base_url,
                    user_agent=origin is Origin.USER_AGENT,
                    quirks=quirks,
                )
            if groups:
                stack.append(
                    [groups, 0, rule.rules, rule, layer, state, rule, scope_depth]
                )
        elif _is_keyframes_at_rule(raw) and style_rule is None:
            name = None if raw.content is None else _parse_keyframes_name(raw.prelude)
            state.imports_ended = True
            if name is None:
                source_order += 1
                state.dropped += 1
                continue
            rule = KeyframesRule(name, layer, [], position, source_order, parent, raw)
            source_order += 1
            output.append(rule)
            for child_index, child in enumerate(parser.parse_rule_list(raw.content)):
                if isinstance(child, parser.QualifiedRule):
                    keyframe = _parse_keyframe_block(
                        child, rule, child_index, quirks=quirks
                    )
                    if keyframe is not None:
                        rule.rules.append(keyframe)
                source_order += 1
        elif _is_property_at_rule(raw) and style_rule is None:
            state.imports_ended = True
            rule = _parse_property_rule(raw, layer, position, source_order, parent)
            source_order += 1
            if rule is None:
                state.dropped += 1
                continue
            output.append(rule)
        elif _is_font_face_at_rule(raw) and style_rule is None:
            state.imports_ended = True
            rule = _parse_font_face_rule(
                raw, layer, position, source_order, parent, state.base_url
            )
            source_order += 1
            if rule is None:
                state.dropped += 1
                continue
            output.append(rule)
        elif isinstance(raw, _DeclarationRun):
            declarations = list(raw.declarations)
            rule = NestedDeclarationsRule(
                style_rule,
                declarations,
                position,
                _prepare_declarations(
                    declarations,
                    state.base_url,
                    user_agent=origin is Origin.USER_AGENT,
                    quirks=quirks,
                ),
                source_order,
                parent,
                layer,
            )
            source_order += 1
            output.append(rule)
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
            state.imports_ended = True
            stack.append(
                [
                    _block_items(raw, style_rule, state.work),
                    0,
                    rule.rules,
                    rule,
                    layer,
                    state,
                    style_rule,
                    scope_depth,
                ]
            )
        elif _is_supports_rule(raw):
            condition = supports.parse_supports_condition(raw.prelude)
            if condition is None:
                # An invalid condition drops the rule and everything in it.
                source_order += 1
                state.dropped += 1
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
            state.imports_ended = True
            stack.append(
                [
                    _block_items(raw, style_rule, state.work),
                    0,
                    rule.rules,
                    rule,
                    layer,
                    state,
                    style_rule,
                    scope_depth,
                ]
            )
        elif _is_scope_at_rule(raw):
            if raw.content is None:
                source_order += 1
                state.dropped += 1
                continue
            style_depth = (
                max((s.depth for s in style_rule.selector.selectors), default=0)
                if style_rule is not None
                else 0
            )
            if scope_depth + style_depth >= selectors.MAX_NESTING_DEPTH:
                source_order += 1
                state.dropped += 1
                continue
            parsed_scope = _parse_scope_prelude(
                raw.prelude, style_rule, scope_depth > 0, state.namespaces
            )
            if parsed_scope is None:
                source_order += 1
                state.dropped += 1
                continue
            start, end = parsed_scope
            rule = ScopeRule(start, end, [], position, source_order, parent, layer, raw)
            source_order += 1
            output.append(rule)
            state.imports_ended = True
            stack.append(
                [
                    _group_block_contents(_block_contents(raw.content, state.work)),
                    0,
                    rule.rules,
                    rule,
                    layer,
                    state,
                    None,
                    scope_depth + 1,
                ]
            )
        elif _is_container_at_rule(raw):
            if raw.content is None:
                source_order += 1
                state.dropped += 1
                continue
            conditions = _container.parse_container_prelude(raw.prelude)
            if conditions is None:
                source_order += 1
                state.dropped += 1
                continue
            rule = ContainerRule(
                conditions, [], position, source_order, parent, layer, raw
            )
            source_order += 1
            output.append(rule)
            state.imports_ended = True
            stack.append(
                [
                    _block_items(raw, style_rule, state.work),
                    0,
                    rule.rules,
                    rule,
                    layer,
                    state,
                    style_rule,
                    scope_depth,
                ]
            )
        elif _is_layer_at_rule(raw) and raw.content is not None:
            name, valid = _parse_layer_block_name(
                raw.prelude, MAX_LAYER_DEPTH - len(layer)
            )
            if not valid:
                # An invalid name drops the rule and everything in it.
                source_order += 1
                state.dropped += 1
                continue
            if name is None:
                path = (*layer, AnonymousLayer())
            else:
                path = layer + name
            if len(path) > MAX_LAYER_DEPTH:
                # A path past the limit drops the rule and its contents.
                source_order += 1
                state.dropped += 1
                continue
            rule = LayerBlockRule(name, path, [], position, source_order, parent, raw)
            source_order += 1
            output.append(rule)
            state.imports_ended = True
            stack.append(
                [
                    _block_items(raw, style_rule, state.work),
                    0,
                    rule.rules,
                    rule,
                    path,
                    state,
                    style_rule,
                    scope_depth,
                ]
            )
        elif _is_layer_at_rule(raw):
            names = _parse_layer_statement_names(
                raw.prelude, MAX_LAYER_DEPTH - len(layer)
            )
            if names is None:
                source_order += 1
                state.dropped += 1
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
            if state.imports_started:
                state.imports_ended = True
        elif _is_namespace_at_rule(raw):
            parsed = None
            if (
                raw.content is None
                and parent is None
                and state.allows_namespace(output)
            ):
                parsed = _parse_namespace_prelude(raw.prelude)
            if parsed is None or not state.declare_namespace(*parsed):
                source_order += 1
                state.dropped += 1
                continue
            state.imports_ended = True
            output.append(NamespaceRule(*parsed, position, source_order, raw))
            source_order += 1
        elif _is_import_at_rule(raw):
            valid = raw.content is None and parent is None and not state.imports_ended
            parsed = None
            if valid:
                parsed = _parse_import_prelude(
                    raw.prelude, layer, MAX_LAYER_DEPTH - len(layer)
                )
            if parsed is None:
                source_order += 1
                state.dropped += 1
                continue
            href, layer_segments, condition, condition_text, media_list, media_text = (
                parsed
            )
            if layer_segments is None:
                import_layer = None
            else:
                import_layer = layer + layer_segments
                if len(import_layer) > MAX_LAYER_DEPTH:
                    source_order += 1
                    state.dropped += 1
                    continue
            resolved = _resolve_url(state.base_url, href)
            rule = ImportRule(
                href,
                resolved,
                import_layer,
                condition,
                condition_text,
                media_list,
                media_text,
                None,
                None,
                position,
                source_order,
                None,
                raw,
            )
            source_order += 1
            output.append(rule)
            state.imports_started = True
            if loader is None or (condition is not None and not condition.matches):
                continue
            if resolved in state.chain or budget.sheets_parsed >= MAX_IMPORTS:
                continue
            imported_text, child_encoding, load_error = _load_url(
                resolved, loader, state.encoding, budget, reporter
            )
            if load_error is not None:
                rule.load_error = load_error
                continue
            if imported_text is None:
                continue
            if not _charge_repeat_budget(resolved, len(imported_text), budget):
                # Over the repeat budget: keep the rule as a skipped load
                # and try later occurrences, which may be smaller.
                continue
            imported_layer = import_layer if import_layer is not None else layer
            child_state = _SheetState(
                resolved,
                resolved,
                rule,
                (*state.chain, resolved),
                child_encoding,
                href=resolved,
            )
            if reporter is not None:
                child_state.work = reporter.start("parse-stylesheet", resolved)
            stack.append(
                [
                    _syntax_rules(imported_text, child_state.work),
                    0,
                    [],
                    None,
                    imported_layer,
                    child_state,
                    None,
                    0,
                ]
            )
        else:
            # Raw at-rules do not take part in the cascade, but they still
            # advance the document-order counter so ordering stays stable.
            source_order += 1
            if _is_media_at_rule(raw) or _is_supports_at_rule(raw):
                # A statement @media or @supports without a block is invalid.
                continue
            output.append(raw)
            if _ends_import_section(raw):
                state.imports_ended = True
    return root_sheet


@functools.cache
def default_stylesheet() -> StyleSheet:
    """The user-agent stylesheet, parsed once and cached.

    Loaded through :mod:`importlib.resources` so it works from a wheel, not
    only from a source checkout.
    """
    text = (
        files("fastenough") / "css" / "data" / "default_css" / "html.css"
    ).read_text(encoding="utf-8")
    return parse_stylesheet(text, origin=Origin.USER_AGENT)
