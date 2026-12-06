"""The property table: supported longhands, shorthands and value grammars.

This is a public module. It answers two questions that other tools need:

- :func:`is_supported` tells whether a property name is in the table;
- :func:`parse_declaration` validates one declaration and returns it expanded
  to longhands, or ``None`` when the declaration is invalid and should be
  dropped.

Only longhands have entries in :data:`LONGHANDS`; each :class:`Property`
records whether it is inherited, its initial value, a parse function
(component values to a specified value) and a compute function (specified
value to computed value, used by the cascade).

Shorthands in :data:`SHORTHANDS` expand to longhands. The five CSS-wide
keywords (``initial``, ``inherit``, ``unset``, ``revert`` and
``revert-layer``) are accepted for every property and shorthand and produce
the keyword for every longhand involved. ``revert`` rolls back to an earlier
origin in the cascade and ``revert-layer`` rolls back to an earlier cascade
layer (or to an earlier origin when there is none). The cascade applies the
rollback and leaves a keyword that survives to the user-agent origin for
defaulting.
The same keywords work on custom properties when the whole value is exactly
one of them.

Value representation is intentionally small:

- keywords are lowercase strings;
- lengths are :class:`~fastenough.css.values.Length` (computed lengths are
  ``float`` pixels) and percentages are
  :class:`~fastenough.css.values.Percentage`;
- math functions (``calc()``, ``min()``, ``max()``, ``clamp()``) are
  :class:`~fastenough.css.values.Calc`, parsed and type-checked by the
  private :mod:`fastenough.css._calc`; a computed value keeps today's type
  (``float`` pixels or ``Percentage``) whenever it resolves fully, and a
  computed ``Calc`` carries the property's range for
  :meth:`~fastenough.css.values.Calc.resolve`;
- numbers are ``int``/``float``, except that a computed ``line-height``
  number is :class:`~fastenough.css.values.Number` (a multiplier each child
  applies to its own font size, unlike computed pixels);
- colors are :class:`~fastenough.css.values.Color`, or the ``"currentcolor"``
  marker;
- ``font-family`` is a tuple of family names; an unquoted generic keyword is
  :class:`~fastenough.css.values.GenericFamily` while every family name,
  quoted or not, is a ``str``;
- ``text-decoration-line`` is a ``frozenset`` of line keywords (empty for
  ``none``);
- ``border-spacing`` is a pair of lengths;
- ``content`` is the keyword ``normal`` or ``none``, or a tuple of items:
  a ``<string>`` stays a ``str``, an unquoted quote keyword is
  :class:`~fastenough.css.values.QuoteKeyword` (so ``"open-quote"`` the
  string and ``open-quote`` the keyword are different values), and
  ``attr(name)`` is :class:`~fastenough.css.values.AttrValue` until the
  cascade computes it to the attribute's text;
- ``quotes`` is the keyword ``none`` or ``auto``, or a tuple of
  ``(<open string>, <close string>)`` pairs.

Custom properties (``--*``) are not in the table. :func:`parse_declaration`
keeps them with their raw component values, and the cascade inherits them.
A normal declaration whose value contains a well-formed ``var()`` function
cannot be validated until substitution, so every longhand it covers gets a
:class:`PendingSubstitution`. A malformed ``var()`` makes the declaration
invalid at parse time. The token-level substitution walk lives here; the
cascade owns the dependency graph and the per-element caching.

The syntax check follows the Level 1 grammar browsers use today::

    var( <custom-property-name> [ , <declaration-value>? ]? )

so the first argument is one ident starting with ``--``, and everything after
the first comma is the fallback.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass

from . import _calc, parser, tokenizer, values
from ._states import is_html

__all__ = [
    "LONGHANDS",
    "MAX_SUBSTITUTION_LENGTH",
    "SHORTHANDS",
    "ComputeContext",
    "LonghandDeclaration",
    "PendingSubstitution",
    "Property",
    "Shorthand",
    "is_supported",
    "parse_declaration",
]

CSS_WIDE_KEYWORDS = frozenset({"initial", "inherit", "unset", "revert", "revert-layer"})

# The longest component value stream a substitution may produce. Counting
# tokens, blocks and functions at every depth keeps the billion-laughs chain
# bounded, while 100,000 components is far above a legitimate 50 KB value.
MAX_SUBSTITUTION_LENGTH = 100_000


def _ascii_lower(value: str) -> str:
    return value.lower() if value.isascii() else value


def _strip(items):
    start, end = 0, len(items)
    while start < end and getattr(items[start], "type", None) == "whitespace":
        start += 1
    while end > start and getattr(items[end - 1], "type", None) == "whitespace":
        end -= 1
    return items[start:end]


def _significant(items):
    return [item for item in items if getattr(item, "type", None) != "whitespace"]


def _single(items):
    items = _strip(list(items))
    return items[0] if len(items) == 1 else None


def _component_list(value):
    """Normalize a declaration value: a string or an iterable of components."""
    if isinstance(value, str):
        return parser.parse_component_value_list(value)
    return list(value)


# Parsers for shared value shapes.


def _keyword_set(*names):
    allowed = frozenset(names)

    def parse(items):
        item = _single(items)
        if isinstance(item, tokenizer.IdentToken):
            name = _ascii_lower(item.value)
            if name in allowed:
                return name
        return None

    return parse


def _length_percentage(allow_auto=False, allow_negative=True, keywords=()):
    allowed = frozenset(keywords)

    def parse(items):
        item = _single(items)
        if isinstance(item, tokenizer.IdentToken):
            name = _ascii_lower(item.value)
            if allow_auto and name == "auto":
                return "auto"
            if name in allowed:
                return name
            return None
        if item is not None:
            # A math function's range travels with the value instead of
            # being checked here: it is clamped when the value resolves.
            calc = _calc.parse(
                item,
                _calc.LENGTH_PERCENTAGE,
                minimum=None if allow_negative else 0.0,
            )
            if calc is not None:
                return calc
        value = values.parse_length_percentage([item] if item is not None else items)
        if value is None:
            return None
        if not allow_negative and value.value < 0:
            return None
        return value

    return parse


def _length(allow_negative=True, keywords=()):
    allowed = frozenset(keywords)

    def parse(items):
        item = _single(items)
        if isinstance(item, tokenizer.IdentToken):
            name = _ascii_lower(item.value)
            return name if name in allowed else None
        if item is not None:
            calc = _calc.parse(
                item,
                _calc.LENGTH,
                minimum=None if allow_negative else 0.0,
            )
            if calc is not None:
                return calc
        value = values.parse_length([item] if item is not None else items)
        if value is None:
            return None
        if not allow_negative and value.value < 0:
            return None
        return value

    return parse


def _parse_color_value(items):
    return values.parse_color(items)


_ABSOLUTE_SIZES = {
    "xx-small": 16.0 * 3 / 5,
    "x-small": 16.0 * 3 / 4,
    "small": 16.0 * 8 / 9,
    "medium": 16.0,
    "large": 16.0 * 6 / 5,
    "x-large": 16.0 * 3 / 2,
    "xx-large": 16.0 * 2,
    "xxx-large": 16.0 * 3,
}

_GENERIC_FAMILIES = frozenset(
    {
        "serif",
        "sans-serif",
        "cursive",
        "fantasy",
        "monospace",
        "system-ui",
        "ui-serif",
        "ui-sans-serif",
        "ui-monospace",
        "ui-rounded",
        "math",
        "emoji",
        "fangsong",
    }
)

# css-fonts-4 section 2.1.3: the <system-font-family-name> keywords are valid
# only in the ``font`` shorthand, so unquoted they cannot be family names.
_SYSTEM_FONT_NAMES = frozenset(
    {
        "caption",
        "icon",
        "menu",
        "message-box",
        "small-caption",
        "status-bar",
    }
)

# Words that are never a <custom-ident>, so never part of an unquoted family
# name: the CSS-wide keywords and ``default``.
_CUSTOM_IDENT_EXCLUDED = CSS_WIDE_KEYWORDS | {"default"}


def _parse_font_family(items):
    segments = [[]]
    for item in items:
        if getattr(item, "type", None) == "comma":
            segments.append([])
        else:
            segments[-1].append(item)
    families = []
    for segment in segments:
        components = _significant(segment)
        if not components:
            return None
        if len(components) == 1 and isinstance(components[0], tokenizer.StringToken):
            # A quoted string is a family name even when it spells a
            # keyword: "serif" is a family literally named "serif".
            families.append(components[0].value)
            continue
        words = []
        for component in components:
            if not isinstance(component, tokenizer.IdentToken):
                return None
            words.append(component.value)
        lowered = [_ascii_lower(word) for word in words]
        if len(lowered) == 1 and lowered[0] in _GENERIC_FAMILIES:
            families.append(values.GenericFamily(lowered[0]))
            continue
        # An unquoted name is a sequence of <custom-ident>s, so the CSS-wide
        # keywords and ``default`` are invalid anywhere in it. A generic
        # family or system font keyword is invalid as the first word
        # (``cursive serif``, the WPT invalid case), where a browser reads it
        # as the keyword and then fails on the rest; later in the sequence it
        # is an ordinary word, as browsers accept it, so common unquoted
        # names such as ``Segoe UI Emoji`` and ``Noto Sans Math`` stay valid.
        if lowered[0] in _GENERIC_FAMILIES or lowered[0] in _SYSTEM_FONT_NAMES:
            return None
        if any(word in _CUSTOM_IDENT_EXCLUDED for word in lowered):
            return None
        families.append(" ".join(words))
    return tuple(families)


def _parse_font_size(items):
    item = _single(items)
    if item is None:
        return None
    if isinstance(item, tokenizer.IdentToken):
        name = _ascii_lower(item.value)
        if name in _ABSOLUTE_SIZES or name in ("larger", "smaller"):
            return name
        return None
    calc = _calc.parse(item, _calc.LENGTH_PERCENTAGE, minimum=0.0)
    if calc is not None:
        return calc
    value = values.parse_length_percentage([item])
    if value is None or value.value < 0:
        return None
    return value


def _parse_font_weight(items):
    item = _single(items)
    if item is None:
        return None
    if isinstance(item, tokenizer.IdentToken):
        name = _ascii_lower(item.value)
        return name if name in ("normal", "bold", "bolder", "lighter") else None
    if isinstance(item, tokenizer.NumberToken):
        number = item.value
        if 1 <= number <= 1000:
            return number
        return None
    return _calc.parse(item, _calc.NUMBER, minimum=1.0, maximum=1000.0)


def _parse_line_height(items):
    item = _single(items)
    if item is None:
        return None
    if isinstance(item, tokenizer.IdentToken):
        return "normal" if _ascii_lower(item.value) == "normal" else None
    if isinstance(item, tokenizer.NumberToken):
        return item.value if item.value >= 0 else None
    # <number> or <length-percentage>, never a mix of the two: the context
    # types the percentages against the length resolution and the result's
    # category picks the branch.
    calc = _calc.parse(item, _calc.NUMBER_OR_LENGTH_PERCENTAGE, minimum=0.0)
    if calc is not None:
        return calc
    value = values.parse_length_percentage([item])
    if value is None or value.value < 0:
        return None
    return value


def _parse_vertical_align(items):
    keywords = frozenset(
        {
            "baseline",
            "sub",
            "super",
            "text-top",
            "text-bottom",
            "middle",
            "top",
            "bottom",
        }
    )
    item = _single(items)
    if isinstance(item, tokenizer.IdentToken):
        name = _ascii_lower(item.value)
        return name if name in keywords else None
    if item is not None:
        calc = _calc.parse(item, _calc.LENGTH_PERCENTAGE)
        if calc is not None:
            return calc
    return values.parse_length_percentage([item] if item is not None else items)


def _parse_text_decoration_line(items):
    keywords = frozenset({"underline", "overline", "line-through"})
    components = _significant(items)
    if not components:
        return None
    if len(components) == 1:
        item = components[0]
        if isinstance(item, tokenizer.IdentToken):
            name = _ascii_lower(item.value)
            if name == "none":
                return frozenset()
            if name in keywords:
                return frozenset({name})
        return None
    lines = set()
    for item in components:
        if not isinstance(item, tokenizer.IdentToken):
            return None
        name = _ascii_lower(item.value)
        if name not in keywords:
            return None
        lines.add(name)
    return frozenset(lines)


def _parse_list_style_type(items):
    item = _single(items)
    if isinstance(item, tokenizer.IdentToken):
        # Any identifier is a valid <counter-style> name; case is folded for
        # the predefined keywords and kept simple.
        return _ascii_lower(item.value)
    return None


def _parse_border_spacing(items):
    components = _significant(items)
    if not 1 <= len(components) <= 2:
        return None
    lengths = []
    for item in components:
        calc = _calc.parse(item, _calc.LENGTH, minimum=0.0)
        if calc is not None:
            lengths.append(calc)
            continue
        value = values.parse_length([item])
        if value is None or value.value < 0:
            return None
        lengths.append(value)
    if len(lengths) == 1:
        lengths.append(lengths[0])
    return tuple(lengths)


# The quote keywords of the content property (CSS Content 3 §1.1).
_CONTENT_QUOTE_KEYWORDS = frozenset(
    {"open-quote", "close-quote", "no-open-quote", "no-close-quote"}
)


def _parse_content(items):
    """Parse ``content`` for this step's grammar, CSS Content 3 §1.

    ``normal | none | [ <string> | open-quote | close-quote | no-open-quote
    | no-close-quote | attr(<ident>) ]+``. ``counter()``, ``counters()``,
    images, ``url()`` and the ``/ <alt-text>`` part are later work, so a
    declaration using one is invalid and drops.
    """
    components = _significant(items)
    if not components:
        return None
    if len(components) == 1 and isinstance(components[0], tokenizer.IdentToken):
        name = _ascii_lower(components[0].value)
        if name in ("normal", "none"):
            return name
    parsed = []
    for item in components:
        if isinstance(item, tokenizer.StringToken):
            parsed.append(item.value)
        elif isinstance(item, tokenizer.IdentToken):
            name = _ascii_lower(item.value)
            if name not in _CONTENT_QUOTE_KEYWORDS:
                return None
            parsed.append(values.QuoteKeyword(name))
        elif isinstance(item, parser.Function) and _ascii_lower(item.name) == "attr":
            ident = _single(item.arguments)
            if not isinstance(ident, tokenizer.IdentToken):
                return None
            parsed.append(values.AttrValue(ident.value))
        else:
            return None
    return tuple(parsed)


def _parse_quotes(items):
    """Parse ``quotes``: ``none | auto | [ <string> <string> ]+``."""
    components = _significant(items)
    if not components:
        return None
    if len(components) == 1:
        item = components[0]
        if isinstance(item, tokenizer.IdentToken):
            name = _ascii_lower(item.value)
            if name in ("none", "auto"):
                return name
        return None
    if len(components) % 2:
        return None
    for item in components:
        if not isinstance(item, tokenizer.StringToken):
            return None
    return tuple(
        (components[index].value, components[index + 1].value)
        for index in range(0, len(components), 2)
    )


# Longhand parsers, tied to their value shapes.


def _parse_border_width(items):
    item = _single(items)
    if isinstance(item, tokenizer.IdentToken):
        name = _ascii_lower(item.value)
        return name if name in ("thin", "medium", "thick") else None
    if item is not None:
        calc = _calc.parse(item, _calc.LENGTH, minimum=0.0)
        if calc is not None:
            return calc
    value = values.parse_length([item] if item is not None else items)
    if value is None or value.value < 0:
        return None
    return value


# Compute functions.


_PX_PER_UNIT = dict(_calc.ABSOLUTE_LENGTH_FACTORS)

_MAX_NUMBER = sys.float_info.max


def clamp_number(value: float) -> float:
    """Clamp a computed number to the finite float range.

    The tokenizer clamps literals, but computed-value arithmetic can overflow
    again: ``em`` chains multiply, absolute units multiply by their factor and
    ``larger`` multiplies by 1.2. Every computed length or font size goes
    through here so a ``ComputedStyle`` never holds ``inf`` or ``nan``.
    """
    if value > _MAX_NUMBER:
        return _MAX_NUMBER
    if value < -_MAX_NUMBER:
        return -_MAX_NUMBER
    return float(value)


@dataclass(slots=True)
class ComputeContext:
    """Inputs a compute function needs for one element.

    ``computed`` holds the values already computed for this element (the
    cascade fills it in dependency order), ``parent`` the parent's
    :class:`~fastenough.css.cascade.ComputedStyle` or ``None`` at the root,
    ``root_font_size`` the root element's computed ``font-size``,
    ``viewport`` the ``(width, height)`` in pixels and ``is_root`` whether the
    element is the root.

    ``element`` is the value being computed for: a real element, or the
    originating element when the cascade computes a pseudo-element's style,
    with ``pseudo_element`` its lowercase name (``"before"``) or ``None``.
    Only ``content`` reads them today, for ``attr()`` and the
    pseudo-element-dependent computed value of ``normal`` (CSS Content 3
    §1); every other property computes the same way on a pseudo-element.
    """

    computed: dict
    parent: object
    root_font_size: float
    viewport: tuple[float, float]
    is_root: bool
    element: object = None
    pseudo_element: str | None = None

    @property
    def font_size(self) -> float:
        return self.computed.get("font-size", 16.0)

    @property
    def color(self):
        if "color" in self.computed:
            return self.computed["color"]
        if self.parent is not None:
            return self.parent["color"]
        return values.SYSTEM_COLORS["canvastext"]

    @property
    def parent_color(self):
        if self.parent is not None:
            return self.parent["color"]
        return values.SYSTEM_COLORS["canvastext"]


def length_to_pixels(length: values.Length, context: ComputeContext) -> float:
    """Compute a specified length to pixels using ``context``.

    The result is clamped to the finite float range, because large values and
    unit factors can overflow during the multiplication.
    """
    unit = length.unit
    factor = _PX_PER_UNIT.get(unit)
    if factor is not None:
        return clamp_number(length.value * factor)
    if unit == "em":
        return clamp_number(length.value * context.font_size)
    if unit == "rem":
        return clamp_number(length.value * context.root_font_size)
    if unit == "ex":
        # No font metrics yet: the spec's fallback for an unknown x-height.
        return clamp_number(length.value * context.font_size * 0.5)
    if unit == "ch":
        # No font metrics yet: approximate the advance of "0" as half an em.
        return clamp_number(length.value * context.font_size * 0.5)
    width, height = context.viewport
    if unit == "vw":
        return clamp_number(length.value * width / 100.0)
    if unit == "vh":
        return clamp_number(length.value * height / 100.0)
    if unit == "vmin":
        return clamp_number(length.value * min(width, height) / 100.0)
    if unit == "vmax":
        return clamp_number(length.value * max(width, height) / 100.0)
    raise AssertionError(f"unknown length unit {unit!r}")


def _length_resolver(context):
    """Resolve a ``Calc``'s length leaves with this element's rules."""

    def resolve(length):
        return length_to_pixels(length, context)

    return resolve


def _compute_identity(value, context):
    return value


def _compute_length(value, context):
    if isinstance(value, values.Length):
        return length_to_pixels(value, context)
    if isinstance(value, values.Calc):
        # A length-only context: no percentage can survive, so the value
        # always resolves to a float.
        return _calc.compute(value, _length_resolver(context), None)
    return value


def _compute_length_percentage(value, context):
    if isinstance(value, values.Length):
        return length_to_pixels(value, context)
    if isinstance(value, values.Calc):
        return _calc.compute(value, _length_resolver(context), None)
    return value


def _compute_own_color(value, context):
    if value == "currentcolor":
        return context.parent_color
    return value


def _compute_color(value, context):
    if value == "currentcolor":
        return context.color
    return value


def _compute_font_size(value, context):
    parent_size = context.parent["font-size"] if context.parent is not None else 16.0
    if isinstance(value, str):
        if value in _ABSOLUTE_SIZES:
            return _ABSOLUTE_SIZES[value]
        if value == "larger":
            return clamp_number(parent_size * 1.2)
        if value == "smaller":
            return clamp_number(parent_size / 1.2)
        raise AssertionError(f"unknown font-size keyword {value!r}")

    def resolve(length):
        # Font-relative units in font-size are relative to the parent's size.
        unit = length.unit
        if unit == "em":
            return clamp_number(length.value * parent_size)
        if unit == "ex":
            return clamp_number(length.value * parent_size * 0.5)
        if unit == "ch":
            return clamp_number(length.value * parent_size * 0.5)
        if unit == "rem":
            return clamp_number(length.value * context.root_font_size)
        return length_to_pixels(length, context)

    if isinstance(value, values.Calc):
        # Percentages resolve against the parent's font size here, so a
        # math function always computes to a float.
        return _calc.compute(value, resolve, parent_size)
    if isinstance(value, values.Percentage):
        return clamp_number(parent_size * value.value / 100.0)
    if isinstance(value, values.Length):
        return resolve(value)
    return clamp_number(float(value))


def _compute_font_weight(value, context):
    parent_weight = context.parent["font-weight"] if context.parent is not None else 400
    if isinstance(value, values.Calc):
        # A number context: no length leaf can have passed type checking.
        return _calc.compute(value, None, None)
    if not isinstance(value, str):
        return value
    if value == "normal":
        return 400
    if value == "bold":
        return 700
    if value == "bolder":
        if parent_weight < 350:
            return 400
        if parent_weight < 550:
            return 700
        if parent_weight < 900:
            return 900
        return parent_weight
    if value == "lighter":
        if parent_weight < 100:
            return parent_weight
        if parent_weight < 550:
            return 100
        if parent_weight < 750:
            return 400
        return 700
    raise AssertionError(f"unknown font-weight keyword {value!r}")


def _compute_line_height(value, context):
    if isinstance(value, values.Percentage):
        return clamp_number(context.font_size * value.value / 100.0)
    if isinstance(value, values.Length):
        return length_to_pixels(value, context)
    if isinstance(value, values.Calc):
        # Percentages resolve against the element's own font size, so a
        # math function always resolves. A number-typed one (``calc(2)``,
        # but also ``calc(1px / 1px)``) computes to a multiplier, which a
        # renderer must tell from pixels.
        computed = _calc.compute(value, _length_resolver(context), context.font_size)
        if _calc.number_category(value.expression):
            return values.Number(computed)
        return computed
    if isinstance(value, (int, float)):
        return values.Number(float(value))
    return value


def _compute_border_spacing(value, context):
    resolver = _length_resolver(context)
    return tuple(
        length_to_pixels(length, context)
        if isinstance(length, values.Length)
        else _calc.compute(length, resolver, None)
        for length in value
    )


def _compute_content(value, context):
    """Compute ``content`` (CSS Content 3 §1).

    ``normal`` computes to ``none`` on ``::before`` and ``::after`` and to
    itself everywhere else; ``none`` behaves as ``normal`` on a regular
    element and stays on a pseudo-element. An ``attr(name)`` item becomes
    the originating element's attribute value as a string, the empty string
    when the attribute is missing (the name is lowercased for the lookup on
    an HTML element, whose attribute names are ASCII case-insensitive, and
    kept as written on a foreign one).

    A regular element's ``content`` is almost always the initial value
    ``normal``, so the keyword path is two comparisons.
    """
    if not isinstance(value, tuple):
        if value == "normal":
            if context.pseudo_element in ("before", "after"):
                return "none"
            return "normal"
        if value == "none" and context.pseudo_element is None:
            return "normal"
        return value
    element = context.element
    items = []
    for item in value:
        if not isinstance(item, values.AttrValue):
            items.append(item)
            continue
        if element is None:
            # No originating element to read: the attribute is missing.
            items.append("")
            continue
        name = _ascii_lower(item.name) if is_html(element) else item.name
        attribute = element.get_attribute(name)
        items.append("" if attribute is None else attribute)
    return tuple(items)


def _compute_border_width(side):
    def compute(value, context):
        style = context.computed.get(f"border-{side}-style", "none")
        if style in ("none", "hidden"):
            return 0.0
        if isinstance(value, str):
            return {"thin": 1.0, "medium": 3.0, "thick": 5.0}[value]
        if isinstance(value, values.Length):
            return length_to_pixels(value, context)
        return _calc.compute(value, _length_resolver(context), None)

    return compute


_BLOCKIFY = {
    "inline": "block",
    "inline-block": "block",
    "inline-table": "table",
    "inline-flex": "flex",
    "inline-grid": "grid",
    "table-row-group": "block",
    "table-header-group": "block",
    "table-footer-group": "block",
    "table-row": "block",
    "table-cell": "block",
    "table-column-group": "block",
    "table-column": "block",
    "table-caption": "block",
    "ruby": "block",
    "ruby-text": "block",
    "ruby-base": "block",
    "ruby-base-container": "block",
    "ruby-text-container": "block",
}


def _compute_display(value, context):
    if value not in _BLOCKIFY:
        return value
    out_of_flow = context.computed.get("position") in ("absolute", "fixed")
    floating = context.computed.get("float", "none") != "none"
    if context.is_root or out_of_flow or floating:
        return _BLOCKIFY[value]
    return value


# Longhand definitions. Initial values are specified values; the cascade
# computes them like any other value.


def _property(name, inherited, initial, parse, compute=_compute_identity):
    return Property(name, inherited, initial, parse, compute)


@dataclass(frozen=True, slots=True)
class Property:
    """One supported longhand."""

    name: str
    inherited: bool
    initial: object
    parse: object
    compute: object


@dataclass(frozen=True, slots=True)
class LonghandDeclaration:
    """A validated longhand declaration, as used by the cascade.

    ``value`` is a specified value, ``important`` the declaration's
    importance, and ``index`` its position among the source declarations of
    the rule (or of the inline style attribute) for source-order ties.
    """

    name: str
    value: object
    important: bool
    index: int


@dataclass(frozen=True, slots=True)
class PendingSubstitution:
    """A declaration value that still contains ``var()`` functions.

    ``property`` is the declared name, which may be a shorthand, and ``value``
    the raw component values. One pending value is shared by every longhand a
    shorthand expands to; the cascade substitutes and parses it once per
    element. A sanitizer that wants to reject ``var()`` must look for this
    type.
    """

    property: str
    value: tuple


def _var_name(item):
    """The custom property name of a well-formed ``var()``, or ``None``."""
    arguments = item.arguments
    count = len(arguments)
    index = 0
    while index < count and arguments[index].type == "whitespace":
        index += 1
    if index >= count:
        return None
    first = arguments[index]
    if not isinstance(first, tokenizer.IdentToken):
        return None
    name = first.value
    if not name.startswith("--") or name == "--":
        return None
    index += 1
    while index < count and arguments[index].type == "whitespace":
        index += 1
    if index == count:
        return name
    if isinstance(arguments[index], tokenizer.CommaToken):
        return name
    return None


def _split_var(item):
    """Split a well-formed ``var()`` into ``(name, fallback)``.

    ``fallback`` is ``None`` when there is no comma and a list (possibly
    empty) otherwise.
    """
    arguments = item.arguments
    count = len(arguments)
    index = 0
    while index < count and arguments[index].type == "whitespace":
        index += 1
    if index >= count:
        return None, None
    name = arguments[index].value
    index += 1
    while index < count and arguments[index].type == "whitespace":
        index += 1
    if index < count and isinstance(arguments[index], tokenizer.CommaToken):
        return name, arguments[index + 1 :]
    return name, None


def _valid_var_syntax(items):
    """Whether every ``var()`` in ``items`` follows the Level 1 grammar.

    Walks the tree with an explicit stack, fallbacks included. Hostile nesting
    cannot raise ``RecursionError``.
    """
    stack = [items]
    while stack:
        current = stack.pop()
        for item in current:
            if isinstance(item, parser.Function):
                if _ascii_lower(item.name) == "var" and _var_name(item) is None:
                    return False
                stack.append(item.arguments)
            elif isinstance(item, parser.SimpleBlock):
                stack.append(item.content)
    return True


def var_references(items):
    """Return the custom property names ``items`` references with ``var()``.

    References inside fallbacks count too, because the dependency graph is
    built from every ``var()`` at every depth. Iterative, so nesting is no
    limit.
    """
    names = set()
    stack = [items]
    while stack:
        current = stack.pop()
        for item in current:
            if isinstance(item, parser.Function):
                if _ascii_lower(item.name) == "var":
                    name = _var_name(item)
                    if name is not None:
                        names.add(name)
                stack.append(item.arguments)
            elif isinstance(item, parser.SimpleBlock):
                stack.append(item.content)
    return names


def component_size(items):
    """Count the component values in ``items``, at every depth.

    A block or function counts as one, plus its contents.
    """
    total = 0
    stack = [items]
    while stack:
        current = stack.pop()
        for item in current:
            total += 1
            if isinstance(item, parser.Function):
                stack.append(item.arguments)
            elif isinstance(item, parser.SimpleBlock):
                stack.append(item.content)
    return total


def substitute_vars(items, lookup, limit=MAX_SUBSTITUTION_LENGTH):
    """Replace every ``var()`` in ``items``, returning ``(values, size)``.

    ``values`` is a tuple. ``lookup(name)`` returns ``(values, size)`` for a
    valid custom property or ``None`` for the guaranteed-invalid value.
    Substitution is token-level: lists and changed blocks are rebuilt, never
    re-tokenized, and source lists are not mutated. Returns ``None`` when a
    reference is invalid without a fallback or the result would exceed
    ``limit``. A reference that exists but would push the result past ``limit``
    makes the whole substitution invalid; its fallback does not apply.
    """
    output = []
    total = 0
    # Frames are [source, position, output list, container description].
    # A container is None at the top level and inside a spliced fallback, and
    # otherwise describes the block or function whose contents are being
    # collected.
    stack = [[items, 0, output, None]]
    while stack:
        frame = stack[-1]
        source, position, target, container = frame
        if position >= len(source):
            stack.pop()
            if container is not None:
                if container[0] == "function":
                    node = parser.Function(
                        container[1], target, container[2], container[3]
                    )
                else:
                    node = parser.SimpleBlock(container[1], target, container[2])
                stack[-1][2].append(node)
                total += 1
                if total > limit:
                    return None
            continue
        frame[1] += 1
        item = source[position]
        if isinstance(item, parser.Function) and _ascii_lower(item.name) == "var":
            name, fallback = _split_var(item)
            if name is None:
                return None
            entry = lookup(name)
            if entry is None:
                # Only a missing property is the guaranteed-invalid value that
                # a fallback may replace.
                if fallback is not None:
                    stack.append([fallback, 0, target, None])
                else:
                    return None
            else:
                values, size = entry
                if total + size > limit:
                    # A reference that exists but is too long makes the whole
                    # substitution invalid; the fallback must not rescue it.
                    return None
                target.extend(values)
                total += size
        elif isinstance(item, parser.Function):
            stack.append(
                [
                    item.arguments,
                    0,
                    [],
                    ("function", item.name, item.closed, item.name_source_text),
                ]
            )
        elif isinstance(item, parser.SimpleBlock):
            stack.append([item.content, 0, [], ("block", item.type, item.closed)])
        else:
            target.append(item)
            total += 1
            if total > limit:
                return None
    return tuple(output), total


_DISPLAY_KEYWORDS = (
    "block",
    "inline",
    "inline-block",
    "list-item",
    "none",
    "contents",
    "flow-root",
    "table",
    "table-row-group",
    "table-header-group",
    "table-footer-group",
    "table-row",
    "table-column-group",
    "table-column",
    "table-caption",
    "table-cell",
    "inline-table",
    "flex",
    "inline-flex",
    "grid",
    "inline-grid",
    "ruby",
    "ruby-base",
    "ruby-text",
    "ruby-base-container",
    "ruby-text-container",
)

_POSITIONS = ("static", "relative", "absolute", "fixed", "sticky")
_FLOATS = ("none", "left", "right")
_CLEARS = ("none", "left", "right", "both")
_VISIBILITIES = ("visible", "hidden", "collapse")
_BOX_SIZINGS = ("content-box", "border-box")
_OVERFLOWS = ("visible", "hidden", "clip", "scroll", "auto")
_BORDER_STYLES = (
    "none",
    "hidden",
    "dotted",
    "dashed",
    "solid",
    "double",
    "groove",
    "ridge",
    "inset",
    "outset",
)
_TEXT_ALIGNS = (
    "start",
    "end",
    "left",
    "right",
    "center",
    "justify",
    "match-parent",
)
_TEXT_TRANSFORMS = (
    "none",
    "capitalize",
    "uppercase",
    "lowercase",
    "full-width",
)
_TEXT_DECORATION_STYLES = ("solid", "double", "dotted", "dashed", "wavy")
_WHITE_SPACES = (
    "normal",
    "pre",
    "nowrap",
    "pre-wrap",
    "pre-line",
    "break-spaces",
)
_LIST_STYLE_POSITIONS = ("inside", "outside")
_CAPTION_SIDES = ("top", "bottom")
_BORDER_COLLAPSES = ("collapse", "separate")


def _build_longhands():
    props = {}

    def add(prop):
        props[prop.name] = prop

    add(
        _property(
            "display",
            False,
            "inline",
            _keyword_set(*_DISPLAY_KEYWORDS),
            _compute_display,
        )
    )
    add(_property("position", False, "static", _keyword_set(*_POSITIONS)))
    add(_property("float", False, "none", _keyword_set(*_FLOATS)))
    add(_property("clear", False, "none", _keyword_set(*_CLEARS)))
    add(_property("visibility", True, "visible", _keyword_set(*_VISIBILITIES)))
    add(_property("box-sizing", False, "content-box", _keyword_set(*_BOX_SIZINGS)))
    add(_property("overflow-x", False, "visible", _keyword_set(*_OVERFLOWS)))
    add(_property("overflow-y", False, "visible", _keyword_set(*_OVERFLOWS)))

    size = _length_percentage(
        allow_auto=True,
        allow_negative=False,
        keywords=("min-content", "max-content", "fit-content"),
    )
    max_size = _length_percentage(
        allow_negative=False,
        keywords=("none", "min-content", "max-content", "fit-content"),
    )
    add(_property("width", False, "auto", size, _compute_length_percentage))
    add(_property("height", False, "auto", size, _compute_length_percentage))
    add(_property("min-width", False, "auto", size, _compute_length_percentage))
    add(_property("min-height", False, "auto", size, _compute_length_percentage))
    add(_property("max-width", False, "none", max_size, _compute_length_percentage))
    add(_property("max-height", False, "none", max_size, _compute_length_percentage))

    offset = _length_percentage(allow_auto=True)
    for side in ("top", "right", "bottom", "left"):
        add(_property(side, False, "auto", offset, _compute_length_percentage))

    margin = _length_percentage(allow_auto=True)
    padding = _length_percentage(allow_negative=False)
    for side in ("top", "right", "bottom", "left"):
        add(
            _property(
                f"margin-{side}",
                False,
                values.Length(0.0, "px"),
                margin,
                _compute_length_percentage,
            )
        )
        add(
            _property(
                f"padding-{side}",
                False,
                values.Length(0.0, "px"),
                padding,
                _compute_length_percentage,
            )
        )

    for side in ("top", "right", "bottom", "left"):
        add(
            _property(
                f"border-{side}-width",
                False,
                "medium",
                _parse_border_width,
                _compute_border_width(side),
            )
        )
        add(
            _property(
                f"border-{side}-style",
                False,
                "none",
                _keyword_set(*_BORDER_STYLES),
            )
        )
        add(
            _property(
                f"border-{side}-color",
                False,
                "currentcolor",
                _parse_color_value,
                _compute_color,
            )
        )

    add(
        _property(
            "color",
            True,
            values.SYSTEM_COLORS["canvastext"],
            _parse_color_value,
            _compute_own_color,
        )
    )
    add(
        _property(
            "background-color",
            False,
            values.Color(0, 0, 0, 0),
            _parse_color_value,
            _compute_color,
        )
    )

    add(
        _property(
            "font-family",
            True,
            (values.GenericFamily("serif"),),
            _parse_font_family,
        )
    )
    add(_property("font-size", True, "medium", _parse_font_size, _compute_font_size))
    add(
        _property(
            "font-style", True, "normal", _keyword_set("normal", "italic", "oblique")
        )
    )
    add(
        _property(
            "font-weight", True, "normal", _parse_font_weight, _compute_font_weight
        )
    )
    add(
        _property(
            "line-height", True, "normal", _parse_line_height, _compute_line_height
        )
    )
    add(_property("text-align", True, "start", _keyword_set(*_TEXT_ALIGNS)))
    add(
        _property(
            "text-indent",
            True,
            values.Length(0.0, "px"),
            _length_percentage(),
            _compute_length_percentage,
        )
    )
    add(
        _property(
            "text-transform",
            True,
            "none",
            _keyword_set(*_TEXT_TRANSFORMS),
        )
    )
    add(
        _property(
            "text-decoration-line",
            False,
            frozenset(),
            _parse_text_decoration_line,
        )
    )
    add(
        _property(
            "text-decoration-style",
            False,
            "solid",
            _keyword_set(*_TEXT_DECORATION_STYLES),
        )
    )
    add(
        _property(
            "text-decoration-color",
            False,
            "currentcolor",
            _parse_color_value,
            _compute_color,
        )
    )
    add(_property("white-space", True, "normal", _keyword_set(*_WHITE_SPACES)))
    add(
        _property(
            "vertical-align",
            False,
            "baseline",
            _parse_vertical_align,
            _compute_length_percentage,
        )
    )
    add(
        _property(
            "letter-spacing",
            True,
            "normal",
            _length(keywords=("normal",)),
            _compute_length,
        )
    )
    add(
        _property(
            "word-spacing",
            True,
            "normal",
            _length_percentage(keywords=("normal",)),
            _compute_length_percentage,
        )
    )

    add(
        _property(
            "list-style-type",
            True,
            "disc",
            _parse_list_style_type,
        )
    )
    add(
        _property(
            "list-style-position",
            True,
            "outside",
            _keyword_set(*_LIST_STYLE_POSITIONS),
        )
    )
    add(
        _property("border-collapse", True, "separate", _keyword_set(*_BORDER_COLLAPSES))
    )
    add(
        _property(
            "border-spacing",
            True,
            (values.Length(0.0, "px"), values.Length(0.0, "px")),
            _parse_border_spacing,
            _compute_border_spacing,
        )
    )
    add(_property("caption-side", True, "top", _keyword_set(*_CAPTION_SIDES)))
    add(_property("content", False, "normal", _parse_content, _compute_content))
    add(_property("quotes", True, "auto", _parse_quotes))

    return props


LONGHANDS = _build_longhands()


# Shorthands.


def _expand_four(items):
    if len(items) == 1:
        return items * 4
    if len(items) == 2:
        return [items[0], items[1], items[0], items[1]]
    if len(items) == 3:
        return [items[0], items[1], items[2], items[1]]
    return items


def _box_shorthand(names, parse_one):
    def parse(items):
        components = _significant(items)
        if not 1 <= len(components) <= 4:
            return None
        parsed = []
        for component in components:
            value = parse_one([component])
            if value is None:
                return None
            parsed.append(value)
        return dict(zip(names, _expand_four(parsed), strict=True))

    return parse


def _parse_border_components(items):
    components = _significant(items)
    if not 1 <= len(components) <= 3:
        return None
    width = style = color = _MISSING
    for component in components:
        value = _parse_border_width([component])
        if value is not None and width is _MISSING:
            width = value
            continue
        value = _keyword_set(*_BORDER_STYLES)([component])
        if value is not None and style is _MISSING:
            style = value
            continue
        value = values.parse_color([component])
        if value is not None and color is _MISSING:
            color = value
            continue
        return None
    return width, style, color


_MISSING = object()


def _border_shorthand(sides):
    def parse(items):
        parsed = _parse_border_components(items)
        if parsed is None:
            return None
        width, style, color = parsed
        result = {}
        for side in sides:
            result[f"border-{side}-width"] = "medium" if width is _MISSING else width
            result[f"border-{side}-style"] = "none" if style is _MISSING else style
            result[f"border-{side}-color"] = (
                "currentcolor" if color is _MISSING else color
            )
        return result

    return parse


def _parse_overflow(items):
    components = _significant(items)
    if not 1 <= len(components) <= 2:
        return None
    parse_one = _keyword_set(*_OVERFLOWS)
    values_ = [parse_one([component]) for component in components]
    if any(value is None for value in values_):
        return None
    x = values_[0]
    y = values_[1] if len(values_) == 2 else x
    return {"overflow-x": x, "overflow-y": y}


def _parse_list_style(items):
    components = _significant(items)
    if not components:
        return None
    type_value = position = _MISSING
    none_seen = False
    for component in components:
        if not isinstance(component, tokenizer.IdentToken):
            # An image part other than none is out of scope.
            return None
        name = _ascii_lower(component.value)
        if name in _LIST_STYLE_POSITIONS:
            if position is not _MISSING:
                return None
            position = name
        elif name == "none":
            none_seen = True
        else:
            if type_value is not _MISSING:
                return None
            type_value = name
    if type_value is _MISSING:
        type_value = "none" if none_seen else "disc"
    return {
        "list-style-type": type_value,
        "list-style-position": "outside" if position is _MISSING else position,
    }


def _parse_text_decoration(items):
    line = set()
    none = False
    style = color = _MISSING
    components = _significant(items)
    if not components:
        return None
    for component in components:
        if isinstance(component, tokenizer.IdentToken):
            name = _ascii_lower(component.value)
            if name in ("underline", "overline", "line-through"):
                line.add(name)
                continue
            if name == "none":
                none = True
                continue
            if name in _TEXT_DECORATION_STYLES and style is _MISSING:
                style = name
                continue
        value = (
            values.parse_color([component])
            if len(_significant([component])) == 1
            else None
        )
        if value is not None and color is _MISSING:
            color = value
            continue
        return None
    if none and line:
        return None
    return {
        "text-decoration-line": frozenset() if none else frozenset(line),
        "text-decoration-style": "solid" if style is _MISSING else style,
        "text-decoration-color": "currentcolor" if color is _MISSING else color,
    }


def _parse_background(items):
    components = _significant(items)
    if len(components) != 1:
        return None
    color = values.parse_color(components)
    if color is None:
        return None
    return {"background-color": color}


@dataclass(frozen=True, slots=True)
class Shorthand:
    """A shorthand: its expanded longhands and a parse function."""

    name: str
    longhands: tuple[str, ...]
    parse: object


def _build_shorthands():
    shorthands = {}

    box_sides = ("top", "right", "bottom", "left")
    for name, prefix, item_parser in (
        ("margin", "margin", _length_percentage(allow_auto=True)),
        ("padding", "padding", _length_percentage(allow_negative=False)),
        ("inset", "", _length_percentage(allow_auto=True)),
    ):
        names = [f"{prefix}-{side}" if prefix else side for side in box_sides]
        shorthands[name] = Shorthand(
            name, tuple(names), _box_shorthand(tuple(names), item_parser)
        )

    for suffix, item_parser in (
        ("width", _parse_border_width),
        ("style", _keyword_set(*_BORDER_STYLES)),
        ("color", _parse_color_value),
    ):
        names = [f"border-{side}-{suffix}" for side in box_sides]
        shorthands[f"border-{suffix}"] = Shorthand(
            f"border-{suffix}", tuple(names), _box_shorthand(tuple(names), item_parser)
        )

    for name, sides in (
        ("border", box_sides),
        ("border-top", ("top",)),
        ("border-right", ("right",)),
        ("border-bottom", ("bottom",)),
        ("border-left", ("left",)),
    ):
        names = []
        for side in sides:
            names.extend(
                (f"border-{side}-width", f"border-{side}-style", f"border-{side}-color")
            )
        shorthands[name] = Shorthand(name, tuple(names), _border_shorthand(sides))

    shorthands["overflow"] = Shorthand(
        "overflow", ("overflow-x", "overflow-y"), _parse_overflow
    )
    shorthands["list-style"] = Shorthand(
        "list-style",
        ("list-style-type", "list-style-position"),
        _parse_list_style,
    )
    shorthands["text-decoration"] = Shorthand(
        "text-decoration",
        ("text-decoration-line", "text-decoration-style", "text-decoration-color"),
        _parse_text_decoration,
    )
    shorthands["background"] = Shorthand(
        "background", ("background-color",), _parse_background
    )
    return shorthands


SHORTHANDS = _build_shorthands()


def is_supported(name: str) -> bool:
    """Whether ``name`` (case-insensitive) is a supported property or shorthand."""
    name = _ascii_lower(name)
    return name in LONGHANDS or name in SHORTHANDS


def _normalize_name(name: str) -> str:
    if name.startswith("--"):
        return name
    return _ascii_lower(name)


def _contains_var(items):
    """Whether a component value list contains a ``var()`` at any depth.

    Walks the tree with an explicit stack, so hostile nesting cannot raise
    ``RecursionError``.
    """
    stack = [items]
    while stack:
        current = stack.pop()
        for item in current:
            if isinstance(item, parser.Function):
                if _ascii_lower(item.name) == "var":
                    return True
                stack.append(item.arguments)
            elif isinstance(item, parser.SimpleBlock):
                stack.append(item.content)
    return False


def _is_css_wide(items):
    components = _significant(items)
    if len(components) != 1:
        return None
    item = components[0]
    if isinstance(item, tokenizer.IdentToken):
        name = _ascii_lower(item.value)
        if name in CSS_WIDE_KEYWORDS:
            return name
    return None


def parse_declaration(name, value):
    """Validate one declaration and return it expanded to longhands.

    ``name`` is a property or shorthand name; ``value`` is a list of
    component values or a string. The result maps longhand names to specified
    values, or is ``None`` when the declaration is invalid and should be
    dropped. CSS-wide keywords set every expanded longhand to the keyword.
    ``revert`` and ``revert-layer`` are returned as written; the cascade
    rolls them back to an earlier origin or cascade layer.

    Custom property declarations (``--*``) return ``{name: (component
    values,)}``, a new tuple; their case is preserved, and leading and
    trailing whitespace is trimmed whether the input was a string or a list.
    The tuple is never the caller's list, so computed values can share it
    without aliasing the stylesheet. A custom property whose whole value is a
    CSS-wide keyword returns ``{name: keyword}`` instead, with the keyword
    lowercased.

    A supported normal property whose value contains a well-formed ``var()``
    returns one shared :class:`PendingSubstitution` for every longhand it
    covers. A malformed ``var()`` is invalid at parse time and returns
    ``None``, for custom properties too.
    """
    name = _normalize_name(name)
    items = _component_list(value)
    if name.startswith("--"):
        items = _strip(list(items))
        if _contains_var(items) and not _valid_var_syntax(items):
            return None
        wide = _is_css_wide(items)
        if wide is not None:
            return {name: wide}
        return {name: tuple(items)}

    if _contains_var(items):
        if not _valid_var_syntax(items):
            return None
        pending = PendingSubstitution(name, tuple(items))
        shorthand = SHORTHANDS.get(name)
        if shorthand is not None:
            return {longhand: pending for longhand in shorthand.longhands}
        if name in LONGHANDS:
            return {name: pending}
        return None

    wide = _is_css_wide(items)
    if wide is not None:
        shorthand = SHORTHANDS.get(name)
        if shorthand is not None:
            return {longhand: wide for longhand in shorthand.longhands}
        if name in LONGHANDS:
            return {name: wide}
        return None

    shorthand = SHORTHANDS.get(name)
    if shorthand is not None:
        return shorthand.parse(items)

    prop = LONGHANDS.get(name)
    if prop is not None:
        parsed = prop.parse(items)
        if parsed is None:
            return None
        return {name: parsed}

    return None
