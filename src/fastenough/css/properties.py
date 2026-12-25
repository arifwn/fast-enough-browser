"""The property table: supported longhands, shorthands and value grammars.

This is a public module. It answers two questions that other tools need:

- :func:`is_supported` tells whether a property name is in the table;
- :func:`parse_declaration` validates one declaration and returns it expanded
  to longhands, or ``None`` when the declaration is invalid and should be
  dropped.

A third question sits between them: :func:`declaration_status` says *why*
a declaration does not validate, so a sanitizer can drop and report while the
serializer (which wants the full text) can keep it.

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
- math functions (``calc()``, ``min()``, ``round()`` and the rest) are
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
  ``(<open string>, <close string>)`` pairs;
- since roadmap step 9b: a background image is a layer tuple of ``none``,
  :class:`~fastenough.css.values.URL`, a gradient or an
  :class:`~fastenough.css.values.ImageSet`, ``background-position-x`` and
  ``-y`` are layer tuples of computed length-percentages,
  ``background-size`` a layer tuple of ``(width, height)`` pairs (or
  ``cover``/``contain``), ``background-repeat`` a layer tuple of
  ``(horizontal, vertical)`` keyword pairs, the attachment/origin/clip
  longhands layer tuples of keywords, ``list-style-image`` is a single
  image or ``none``, and ``object-position`` a ``Position``;
- since roadmap step 9a: ``opacity`` is a number or a percentage that
  computes to a clamped number; ``z-index`` and ``order`` are ``auto``
  (where allowed) or ``int`` (a math function rounds to the nearest
  integer, ties towards +infinity); ``cursor`` is the keyword, or
  ``(sources, keyword)`` with each source ``(<url token>, x, y)`` kept
  as written; the alignment properties hold one keyword, or two joined
  by one space in the grammar's fixed order (``"safe center"``, and a
  ``first baseline`` stored as the equivalent ``baseline``);
  ``font-width``'s keywords compute to their table percentages;
  ``row-gap``/``column-gap`` accept the ``<line-width>`` keywords, which
  compute to 1/3/5 pixels; a ``border-*-radius`` corner is a
  ``(horizontal, vertical)`` pair of length-percentages, the vertical
  copied from the horizontal when omitted; a shadow list is the keyword
  ``none`` or a tuple of items, each holding the two offsets plus the
  blur (and for ``box-shadow`` the spread, omitted lengths stored as
  ``0px``), then the color (the ``currentcolor`` marker when omitted)
  and, for ``box-shadow``, the ``inset`` flag.

Legacy property-name aliases (:data:`PROPERTY_ALIASES`) validate as
their canonical longhand, which is what the result carries, so
``font-stretch`` never appears as a cascading longhand (css-fonts-4
keeps it as a legacy alias of ``font-width``).

Custom properties (``--*``) are not in the table. :func:`parse_declaration`
keeps them with their raw component values, and the cascade inherits them.
A normal declaration whose value contains a well-formed ``var()`` or
``env()`` function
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

import math
import sys
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Any

from . import _calc, parser, tokenizer, values
from ._states import is_html
from ._svg_path import parse_path

__all__ = [
    "LOGICAL_GROUP",
    "LOGICAL_LONGHANDS",
    "LOGICAL_TO_PHYSICAL",
    "LONGHANDS",
    "MAX_SUBSTITUTION_LENGTH",
    "PROPERTY_ALIASES",
    "SHORTHANDS",
    "ComputeContext",
    "LonghandDeclaration",
    "PendingSubstitution",
    "Property",
    "Shorthand",
    "declaration_status",
    "is_supported",
    "parse_declaration",
    "parse_font_face_descriptor",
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


def _length_percentage(
    allow_auto=False, allow_negative=True, keywords=(), *, allow_unitless=False
):
    allowed = frozenset(keywords)

    def parse(items, *, quirks=False):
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
                _calc.NUMBER_OR_LENGTH_PERCENTAGE
                if allow_unitless
                else _calc.LENGTH_PERCENTAGE,
                minimum=None if allow_negative else 0.0,
            )
            if calc is not None:
                return calc
        value = values.parse_length_percentage(
            [item] if item is not None else items, quirks=quirks or allow_unitless
        )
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


def _parse_color_value(items, *, quirks=False):
    return values.parse_color(items, quirks=quirks)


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


def _parse_font_family(items, allow_system_font_names=False):
    """Parse ``<font-family>``.

    The shorthand's family part passes ``allow_system_font_names=True``:
    css-fonts-4's ``font`` section treats a system font keyword outside
    the initial position as a family name (``font: large menu`` is a
    family named "menu"), while the longhand rejects it.
    """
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
        # family is invalid as the first word (``cursive serif``, the WPT
        # invalid case), where a browser reads it as the keyword and then
        # fails on the rest; a system font keyword is equally invalid as
        # the first word, except in the ``font`` shorthand's family part.
        # Later in the sequence a generic or system word is an ordinary
        # word, as browsers accept it, so common unquoted names such as
        # ``Segoe UI Emoji`` and ``Noto Sans Math`` stay valid.
        if lowered[0] in _GENERIC_FAMILIES or (
            lowered[0] in _SYSTEM_FONT_NAMES and not allow_system_font_names
        ):
            return None
        if any(word in _CUSTOM_IDENT_EXCLUDED for word in lowered):
            return None
        families.append(" ".join(words))
    return tuple(families)


def _parse_font_size(items, *, quirks=False):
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
    value = values.parse_length_percentage([item], quirks=quirks)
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


def _parse_vertical_align(items, *, quirks=False):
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
    return values.parse_length_percentage(
        [item] if item is not None else items, quirks=quirks
    )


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
    if isinstance(item, tokenizer.StringToken):
        return values.MarkerString(item.value)
    return None


def _parse_border_spacing(items, *, quirks=False):
    components = _significant(items)
    if not 1 <= len(components) <= 2:
        return None
    lengths = []
    for item in components:
        calc = _calc.parse(item, _calc.LENGTH, minimum=0.0)
        if calc is not None:
            lengths.append(calc)
            continue
        value = values.parse_length([item], quirks=quirks)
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


def _parse_counter_name(component):
    """A case-sensitive ``<counter-name>``: ``<custom-ident>`` excluding ``none``."""
    if not isinstance(component, tokenizer.IdentToken):
        return None
    lower = _ascii_lower(component.value)
    if lower == "none" or lower == "default" or lower in CSS_WIDE_KEYWORDS:
        return None
    return component.value


def _split_comma_segments(items):
    """Split component values on commas; return ``None`` if any segment is empty."""
    segments = [[]]
    for item in items:
        if getattr(item, "type", None) == "comma":
            segments.append([])
        else:
            segments[-1].append(item)
    for segment in segments:
        if not _significant(segment):
            return None
    return segments


def _parse_counter_style_arg(segment):
    item = _single(segment)
    if not isinstance(item, tokenizer.IdentToken):
        return None
    lower = _ascii_lower(item.value)
    if lower == "default" or lower in CSS_WIDE_KEYWORDS:
        return None
    return lower


def _parse_counter_function(component):
    name = _ascii_lower(component.name)
    if name == "counter":
        segments = _split_comma_segments(component.arguments)
        if segments is None or not (1 <= len(segments) <= 2):
            return None
        counter_name = _parse_counter_name(_single(segments[0]))
        if counter_name is None:
            return None
        style = (
            "decimal" if len(segments) == 1 else _parse_counter_style_arg(segments[1])
        )
        if style is None:
            return None
        return values.CounterValue(counter_name, style)
    if name == "counters":
        segments = _split_comma_segments(component.arguments)
        if segments is None or not (2 <= len(segments) <= 3):
            return None
        counter_name = _parse_counter_name(_single(segments[0]))
        separator = _single(segments[1])
        if counter_name is None or not isinstance(separator, tokenizer.StringToken):
            return None
        style = (
            "decimal" if len(segments) == 2 else _parse_counter_style_arg(segments[2])
        )
        if style is None:
            return None
        return values.CountersValue(counter_name, separator.value, style)
    return None


def _parse_content_item(item, *, allow_quote_and_image):
    if isinstance(item, tokenizer.StringToken):
        return item.value
    if isinstance(item, tokenizer.IdentToken):
        if not allow_quote_and_image:
            return None
        name = _ascii_lower(item.value)
        if name not in _CONTENT_QUOTE_KEYWORDS:
            return None
        return values.QuoteKeyword(name)
    if isinstance(item, parser.Function):
        fname = _ascii_lower(item.name)
        if fname == "attr":
            ident = _single(item.arguments)
            if not isinstance(ident, tokenizer.IdentToken):
                return None
            return values.AttrValue(ident.value)
        if fname in ("counter", "counters"):
            return _parse_counter_function(item)
    if allow_quote_and_image:
        image = values.parse_image([item])
        if image is not None and image != "none":
            return image
    return None


def _parse_content(items):
    """Parse ``content`` per CSS Content 3 §1.

    ``normal | none | [ <content-replacement> | <content-list> ] [/ <alt-text> ]?``.
    """
    components = _significant(items)
    if not components:
        return None
    slash_indices = [
        i
        for i, item in enumerate(components)
        if isinstance(item, tokenizer.DelimToken) and item.value == "/"
    ]
    if len(slash_indices) > 1:
        return None
    if not slash_indices:
        if len(components) == 1 and isinstance(components[0], tokenizer.IdentToken):
            name = _ascii_lower(components[0].value)
            if name in ("normal", "none"):
                return name
        parsed = []
        for item in components:
            value = _parse_content_item(item, allow_quote_and_image=True)
            if value is None:
                return None
            parsed.append(value)
        return tuple(parsed)
    slash = slash_indices[0]
    left = components[:slash]
    right = components[slash + 1 :]
    if not left or not right:
        return None
    parsed_left = []
    for item in left:
        value = _parse_content_item(item, allow_quote_and_image=True)
        if value is None:
            return None
        parsed_left.append(value)
    parsed_right = []
    for item in right:
        value = _parse_content_item(item, allow_quote_and_image=False)
        if value is None:
            return None
        parsed_right.append(value)
    return values.ContentWithAlt(tuple(parsed_left), tuple(parsed_right))


def _parse_counter_reset(items):
    """``[ <counter-name> <integer>? | <reversed-counter-name> <integer>? ]+ | none``."""
    components = _significant(items)
    if not components:
        return None
    if (
        len(components) == 1
        and isinstance(components[0], tokenizer.IdentToken)
        and _ascii_lower(components[0].value) == "none"
    ):
        return "none"
    result = []
    index = 0
    count = len(components)
    while index < count:
        item = components[index]
        is_reversed = False
        if isinstance(item, parser.Function) and _ascii_lower(item.name) == "reversed":
            arg = _single(item.arguments)
            name = _parse_counter_name(arg) if arg is not None else None
            if name is None:
                return None
            is_reversed = True
        else:
            name = _parse_counter_name(item)
            if name is None:
                return None
        index += 1
        val = None if is_reversed else 0
        if index < count:
            maybe_int = _parse_integer([components[index]])
            if maybe_int is not None:
                val = maybe_int
                index += 1
        result.append((name, val, is_reversed))
    return tuple(result)


def _parse_counter_pairs(default_value):
    """``[ <counter-name> <integer>? ]+ | none`` for increment/set."""

    def parse(items):
        components = _significant(items)
        if not components:
            return None
        if (
            len(components) == 1
            and isinstance(components[0], tokenizer.IdentToken)
            and _ascii_lower(components[0].value) == "none"
        ):
            return "none"
        result = []
        index = 0
        count = len(components)
        while index < count:
            name = _parse_counter_name(components[index])
            if name is None:
                return None
            index += 1
            val = default_value
            if index < count:
                maybe_int = _parse_integer([components[index]])
                if maybe_int is not None:
                    val = maybe_int
                    index += 1
            result.append((name, val))
        return tuple(result)

    return parse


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


def _parse_border_width(items, *, quirks=False):
    item = _single(items)
    if isinstance(item, tokenizer.IdentToken):
        name = _ascii_lower(item.value)
        return name if name in ("thin", "medium", "thick") else None
    if item is not None:
        calc = _calc.parse(item, _calc.LENGTH, minimum=0.0)
        if calc is not None:
            return calc
    value = values.parse_length([item] if item is not None else items, quirks=quirks)
    if value is None or value.value < 0:
        return None
    return value


# -- Roadmap step 9a: the common properties ---------------------------------------


def _parse_number(minimum=None, maximum=None):
    """A ``<number>`` (with an optional range), math functions included."""

    def parse(items):
        item = _single(items)
        if isinstance(item, tokenizer.NumberToken):
            if minimum is not None and item.value < minimum:
                return None
            if maximum is not None and item.value > maximum:
                return None
            return item.value
        if item is not None:
            return _calc.parse(item, _calc.NUMBER, minimum=minimum, maximum=maximum)
        return None

    return parse


def _parse_integer(items):
    """An ``<integer>``; a math function is rounded at computed-value time
    (CSS Values 4: nearest integer, ties in the direction of +infinity)."""
    item = _single(items)
    if isinstance(item, tokenizer.NumberToken):
        return int(item.value) if item.is_integer else None
    if item is not None:
        return _calc.parse(item, _calc.NUMBER)
    return None


def _parse_z_index(items):
    """``auto | <integer>``: the auto keyword plus the integer grammar."""
    item = _single(items)
    if isinstance(item, tokenizer.IdentToken):
        return "auto" if _ascii_lower(item.value) == "auto" else None
    return _parse_integer(items)


def _parse_line_clamp(items):
    """``none | <integer [1,inf]>``."""
    item = _single(items)
    if isinstance(item, tokenizer.IdentToken):
        return "none" if _ascii_lower(item.value) == "none" else None
    value = _parse_integer(items)
    if isinstance(value, int) and value < 1:
        return None
    return value


def _compute_line_clamp(value, context):
    value = _compute_integer(value, context)
    return value if value == "none" else max(1, value)


def _parse_white_space(items):
    """One of the six old keywords, or a ``white-space-collapse`` and a
    ``text-wrap-mode`` value in either order, each at most once."""
    components = _significant(items)
    if not 1 <= len(components) <= 2 or not all(
        isinstance(item, tokenizer.IdentToken) for item in components
    ):
        return None
    names = [_ascii_lower(item.value) for item in components]
    if len(names) == 1 and names[0] in _WHITE_SPACE_KEYWORDS:
        collapse, mode = _WHITE_SPACE_KEYWORDS[names[0]]
    else:
        collapse = mode = None
        for name in names:
            if name in _WHITE_SPACE_COLLAPSES and collapse is None:
                collapse = name
            elif name in _TEXT_WRAP_MODES and mode is None:
                mode = name
            else:
                return None
    return {
        "white-space-collapse": collapse or "collapse",
        "text-wrap-mode": mode or "wrap",
    }


def _parse_text_wrap(items):
    """``<'text-wrap-mode'> || <'text-wrap-style'>``."""
    components = _significant(items)
    if not 1 <= len(components) <= 2:
        return None
    mode = style = None
    for component in components:
        if not isinstance(component, tokenizer.IdentToken):
            return None
        name = _ascii_lower(component.value)
        if name in _TEXT_WRAP_MODES and mode is None:
            mode = name
        elif name in _TEXT_WRAP_STYLES and style is None:
            style = name
        else:
            return None
    return {"text-wrap-mode": mode or "wrap", "text-wrap-style": style or "auto"}


def _parse_opacity(items):
    """``<opacity-value>``: a number or a percentage (CSS Color 4).

    Values outside ``[0, 1]`` are not invalid; they are clamped at
    computed-value time. A math function is typed as a plain number here,
    so a percentage inside one is rejected: the type system has no
    context where a percentage means a number (documented as a gap).
    """
    item = _single(items)
    if isinstance(item, tokenizer.PercentageToken):
        return values.Percentage(item.value)
    if isinstance(item, tokenizer.NumberToken):
        return item.value
    if item is not None:
        return _calc.parse(item, _calc.NUMBER, minimum=0.0, maximum=1.0)
    return None


def _svg_keywords(*names):
    return _keyword_set(*names)


def _parse_svg_paint(items):
    """SVG paint, retaining URL fallbacks as a small immutable tuple."""
    parts = _significant(items)
    if len(parts) == 1 and isinstance(parts[0], tokenizer.IdentToken):
        word = _ascii_lower(parts[0].value)
        if word in {"none", "context-fill", "context-stroke"}:
            return word
    if len(parts) == 1:
        color = values.parse_color(parts)
        if color is not None:
            return color
    parsed_url = values.parse_image(parts[:1]) if parts else None
    if isinstance(parsed_url, values.URL):
        url = parsed_url
        if len(parts) == 1:
            return (url, None)
        if (
            len(parts) == 2
            and isinstance(parts[1], tokenizer.IdentToken)
            and _ascii_lower(parts[1].value) == "none"
        ):
            return (url, "none")
        color = values.parse_color(parts[1:])
        return (url, color) if color is not None else None
    return None


def _compute_svg_paint(value, context):
    if isinstance(value, tuple):
        url, fallback = value
        if fallback not in (None, "none"):
            fallback = _compute_text_fill_color(fallback, context)
        return (url, fallback)
    if isinstance(value, str) and value != "currentcolor":
        return value
    return _compute_text_fill_color(value, context)


def _parse_svg_number(items):
    value = _single(items)
    if isinstance(value, tokenizer.NumberToken) and value.value >= 1:
        return value.value
    return None


def _parse_paint_order(items):
    parts = _significant(items)
    if len(parts) == 1 and isinstance(parts[0], tokenizer.IdentToken):
        name = _ascii_lower(parts[0].value)
        if name == "normal":
            return "normal"
    if not parts or len(parts) > 3:
        return None
    names = []
    for part in parts:
        if not isinstance(part, tokenizer.IdentToken):
            return None
        name = _ascii_lower(part.value)
        if name not in ("fill", "stroke", "markers") or name in names:
            return None
        names.append(name)
    default = ("fill", "stroke", "markers")
    order = tuple(names) + tuple(name for name in default if name not in names)
    if order == default:
        return "normal"
    for count in (1, 2, 3):
        prefix = order[:count]
        if prefix + tuple(name for name in default if name not in prefix) == order:
            return prefix
    return order


def _parse_marker_value(items):
    value = _parse_svg_paint(items)
    if value == "none" or (isinstance(value, tuple) and value[1] is None):
        return value
    return None


def _parse_marker(items):
    value = _parse_marker_value(items)
    return (
        None
        if value is None
        else {name: value for name in ("marker-start", "marker-mid", "marker-end")}
    )


def _parse_svg_dasharray(items):
    parts = _significant(items)
    if (
        len(parts) == 1
        and isinstance(parts[0], tokenizer.IdentToken)
        and _ascii_lower(parts[0].value) == "none"
    ):
        return "none"
    if not parts:
        return None
    result = []
    comma = False
    for part in parts:
        if isinstance(part, tokenizer.CommaToken):
            if not result or comma:
                return None
            comma = True
            continue
        comma = False
        if isinstance(part, tokenizer.NumberToken):
            if part.value < 0:
                return None
            result.append(part.value)
        elif isinstance(part, parser.Function):
            calc = _calc.parse(part, _calc.NUMBER_OR_LENGTH_PERCENTAGE, minimum=0.0)
            if calc is None:
                return None
            result.append(calc)
        else:
            value = values.parse_length_percentage([part])
            if value is None or (
                isinstance(value, (values.Length, values.Percentage))
                and value.value < 0
            ):
                return None
            result.append(value)
    return None if comma else tuple(result)


def _parse_svg_d(items):
    parts = _significant(items)
    if (
        len(parts) == 1
        and isinstance(parts[0], tokenizer.IdentToken)
        and _ascii_lower(parts[0].value) == "none"
    ):
        return "none"
    if (
        len(parts) == 1
        and isinstance(parts[0], parser.Function)
        and _ascii_lower(parts[0].name) == "path"
    ):
        args = _significant(parts[0].arguments)
        if len(args) == 1 and isinstance(args[0], tokenizer.StringToken):
            return parse_path(args[0].value)
    return None


def _compute_svg_dasharray(value, context):
    if value == "none":
        return value
    return tuple(_compute_length_percentage(item, context) for item in value)


def _compute_svg_baseline_shift(value, context):
    if value == "baseline":
        return 0.0
    return _compute_length_percentage(value, context)


# The pointer-events keyword set of CSS UI 4: the SVG 2 variant of the
# property (visiblePainted, fill, stroke and friends) is a different
# grammar for a different element model, and stays unsupported.
_POINTER_EVENTS = ("auto", "none")

# The <cursor-predefined> keywords of CSS UI 4 section 5.1.1.1.
_CURSOR_KEYWORDS = (
    "auto",
    "default",
    "none",
    "context-menu",
    "help",
    "pointer",
    "progress",
    "wait",
    "cell",
    "crosshair",
    "text",
    "vertical-text",
    "alias",
    "copy",
    "move",
    "no-drop",
    "not-allowed",
    "grab",
    "grabbing",
    "e-resize",
    "n-resize",
    "ne-resize",
    "nw-resize",
    "s-resize",
    "se-resize",
    "sw-resize",
    "w-resize",
    "ew-resize",
    "ns-resize",
    "nesw-resize",
    "nwse-resize",
    "col-resize",
    "row-resize",
    "all-scroll",
    "zoom-in",
    "zoom-out",
    "-webkit-grab",
    "-webkit-grabbing",
    "-webkit-zoom-in",
    "-webkit-zoom-out",
)


def _compute_cursor(value, context):
    if isinstance(value, str):
        return value.removeprefix("-webkit-")
    sources, keyword = value
    return sources, keyword.removeprefix("-webkit-")


def _parse_cursor(items):
    """``[<cursor-image>,]* <cursor-predefined>`` (CSS UI 4 section 5.1.1).

    A keyword-only value is the keyword string. With images the value is
    ``(sources, keyword)`` where each source is ``(items, x, y)``: the
    component values of one ``<cursor-image>`` (a ``url()`` token, as
    written), plus the hotspot's two ``<number>``s or two ``None``s. The
    image list is kept as component values so serialization can rebase a
    relative URL; ``<url-set>`` (a cursor-restricted ``image-set()``) is
    not supported and stays an invalid value.
    """
    segments = [[]]
    for item in items:
        if getattr(item, "type", None) == "comma":
            segments.append([])
        else:
            segments[-1].append(item)
    keyword_parse = _keyword_set(*_CURSOR_KEYWORDS)
    if len(segments) == 1:
        return keyword_parse(segments[0])
    sources = []
    for segment in segments[:-1]:
        components = _significant(segment)
        if len(components) not in (1, 3):
            return None
        if not isinstance(components[0], tokenizer.URLToken):
            return None
        hotspot = (None, None)
        if len(components) == 3:
            coordinates = []
            for component in components[1:]:
                if isinstance(component, tokenizer.NumberToken):
                    coordinates.append(component.value)
                    continue
                calc = _calc.parse(component, _calc.NUMBER)
                if calc is None:
                    return None
                coordinates.append(calc)
            hotspot = (coordinates[0], coordinates[1])
        sources.append(((components[0],), *hotspot))
    keyword = keyword_parse(segments[-1])
    if keyword is None:
        return None
    return (tuple(sources), keyword)


# ``outline-offset``: ``<length> | inset``. The keyword keeps its name as
# computed value, as the ED's anti-fingerprinting rule requires.


def _parse_outline_offset(items):
    item = _single(items)
    if isinstance(item, tokenizer.IdentToken):
        return "inset" if _ascii_lower(item.value) == "inset" else None
    if item is not None:
        calc = _calc.parse(item, _calc.LENGTH)
        if calc is not None:
            return calc
    return values.parse_length([item] if item is not None else items)


def _parse_font_width(items):
    """``font-width``: the nine keywords or a percentage (CSS Fonts 4
    section 2.3). The keywords compute to their table percentages; a math
    function is rejected because its percentages are typed against
    lengths everywhere else, not against plain numbers."""
    item = _single(items)
    if isinstance(item, tokenizer.IdentToken):
        name = _ascii_lower(item.value)
        return name if name in _FONT_WIDTH_PERCENTAGES else None
    if isinstance(item, tokenizer.PercentageToken):
        return values.Percentage(item.value) if item.value >= 0 else None
    return None


def _parse_outline_color(items):
    """``auto | <color>``: auto plus everything border colors accept."""
    item = _single(items)
    if isinstance(item, tokenizer.IdentToken) and _ascii_lower(item.value) == "auto":
        return "auto"
    return values.parse_color(items)


_FONT_WIDTH_PERCENTAGES = {
    "ultra-condensed": 50.0,
    "extra-condensed": 62.5,
    "condensed": 75.0,
    "semi-condensed": 87.5,
    "normal": 100.0,
    "semi-expanded": 112.5,
    "expanded": 125.0,
    "extra-expanded": 150.0,
    "ultra-expanded": 200.0,
}

# The <font-variant-css2> subset the font shorthand accepts, and the full
# css-fonts-4 keyword set of the longhand.
_FONT_VARIANT_CAPS = (
    "normal",
    "small-caps",
    "all-small-caps",
    "petite-caps",
    "all-petite-caps",
    "unicase",
    "titling-caps",
)

# The <font-width-css3> keywords the font shorthand accepts: percentages
# are not allowed in the shorthand for font-width (CSS Fonts 4 section 2.7).
_FONT_WIDTH_SHORTHAND_KEYWORDS = frozenset(_FONT_WIDTH_PERCENTAGES)

# Font longhands (CSS Fonts 4 & 5).
_FONT_VARIANT_LIGATURES_GROUPS = (
    ("common-ligatures", "no-common-ligatures"),
    ("discretionary-ligatures", "no-discretionary-ligatures"),
    ("historical-ligatures", "no-historical-ligatures"),
    ("contextual", "no-contextual"),
)
_FONT_VARIANT_LIGATURES_INDEX = {
    kw: idx for idx, group in enumerate(_FONT_VARIANT_LIGATURES_GROUPS) for kw in group
}

_FONT_VARIANT_NUMERIC_GROUPS = (
    ("lining-nums", "oldstyle-nums"),
    ("proportional-nums", "tabular-nums"),
    ("diagonal-fractions", "stacked-fractions"),
    ("ordinal",),
    ("slashed-zero",),
)
_FONT_VARIANT_NUMERIC_INDEX = {
    kw: idx for idx, group in enumerate(_FONT_VARIANT_NUMERIC_GROUPS) for kw in group
}

_FONT_VARIANT_EAST_ASIAN_GROUPS = (
    ("jis78", "jis83", "jis90", "jis04", "simplified", "traditional"),
    ("full-width", "proportional-width"),
    ("ruby",),
)
_FONT_VARIANT_EAST_ASIAN_INDEX = {
    kw: idx for idx, group in enumerate(_FONT_VARIANT_EAST_ASIAN_GROUPS) for kw in group
}

_FONT_VARIANT_ALTERNATES_ORDER = (
    "stylistic",
    "historical-forms",
    "styleset",
    "character-variant",
    "swash",
    "ornaments",
    "annotation",
)
_FONT_VARIANT_ALTERNATES_SINGLE = frozenset(
    {"stylistic", "swash", "ornaments", "annotation"}
)
_FONT_VARIANT_ALTERNATES_MULTI = frozenset({"styleset", "character-variant"})
_FONT_VARIANT_ALTERNATES_INDEX = {
    name: idx for idx, name in enumerate(_FONT_VARIANT_ALTERNATES_ORDER)
}

_FONT_VARIANT_POSITION_KEYWORDS = frozenset({"sub", "super"})
_FONT_VARIANT_EMOJI_KEYWORDS = frozenset({"text", "emoji", "unicode"})
_FONT_SIZE_ADJUST_METRICS = frozenset(
    {"ex-height", "cap-height", "ch-width", "ic-width", "ic-height"}
)


def _parse_font_variant_alternates_item(component):
    if isinstance(component, tokenizer.IdentToken):
        if _ascii_lower(component.value) == "historical-forms":
            return _FONT_VARIANT_ALTERNATES_INDEX[
                "historical-forms"
            ], "historical-forms"
        return None
    if isinstance(component, parser.Function):
        fname = _ascii_lower(component.name)
        if fname in _FONT_VARIANT_ALTERNATES_SINGLE:
            ident = _single(component.arguments)
            if not isinstance(ident, tokenizer.IdentToken):
                return None
            return _FONT_VARIANT_ALTERNATES_INDEX[fname], (fname, (ident.value,))
        if fname in _FONT_VARIANT_ALTERNATES_MULTI:
            segments = _split_comma_segments(component.arguments)
            if segments is None:
                return None
            names = []
            for seg in segments:
                ident = _single(seg)
                if not isinstance(ident, tokenizer.IdentToken):
                    return None
                names.append(ident.value)
            return _FONT_VARIANT_ALTERNATES_INDEX[fname], (fname, tuple(names))
    return None


def _parse_grouped_keywords(items, index_map):
    components = _significant(items)
    if not components:
        return None
    if (
        len(components) == 1
        and isinstance(components[0], tokenizer.IdentToken)
        and _ascii_lower(components[0].value) == "normal"
    ):
        return "normal"
    slots = {}
    for component in components:
        if not isinstance(component, tokenizer.IdentToken):
            return None
        name = _ascii_lower(component.value)
        idx = index_map.get(name)
        if idx is None or idx in slots:
            return None
        slots[idx] = name
    return tuple(slots[i] for i in sorted(slots))


def _parse_font_variant_ligatures(items):
    components = _significant(items)
    if (
        len(components) == 1
        and isinstance(components[0], tokenizer.IdentToken)
        and _ascii_lower(components[0].value) == "none"
    ):
        return "none"
    return _parse_grouped_keywords(items, _FONT_VARIANT_LIGATURES_INDEX)


def _parse_font_variant_numeric(items):
    return _parse_grouped_keywords(items, _FONT_VARIANT_NUMERIC_INDEX)


def _parse_font_variant_east_asian(items):
    return _parse_grouped_keywords(items, _FONT_VARIANT_EAST_ASIAN_INDEX)


def _parse_font_variant_alternates(items):
    components = _significant(items)
    if not components:
        return None
    if (
        len(components) == 1
        and isinstance(components[0], tokenizer.IdentToken)
        and _ascii_lower(components[0].value) == "normal"
    ):
        return "normal"
    slots = {}
    for component in components:
        parsed = _parse_font_variant_alternates_item(component)
        if parsed is None:
            return None
        idx, value = parsed
        if idx in slots:
            return None
        slots[idx] = value
    return tuple(slots[i] for i in sorted(slots))


def _is_opentype_tag(component):
    if not isinstance(component, tokenizer.StringToken):
        return False
    tag = component.value
    return len(tag) == 4 and all(0x20 <= ord(ch) <= 0x7E for ch in tag)


def _parse_font_feature_settings(items):
    components = _significant(items)
    if (
        len(components) == 1
        and isinstance(components[0], tokenizer.IdentToken)
        and _ascii_lower(components[0].value) == "normal"
    ):
        return "normal"
    segments = _split_comma_segments(items)
    if segments is None:
        return None
    result = []
    for segment in segments:
        args = _significant(segment)
        if not (1 <= len(args) <= 2) or not _is_opentype_tag(args[0]):
            return None
        tag = args[0].value
        if len(args) == 1:
            val = 1
        else:
            arg = args[1]
            if isinstance(arg, tokenizer.IdentToken):
                kw = _ascii_lower(arg.value)
                if kw == "on":
                    val = 1
                elif kw == "off":
                    val = 0
                else:
                    return None
            elif isinstance(arg, tokenizer.NumberToken):
                if not arg.is_integer or arg.value < 0:
                    return None
                val = int(arg.value)
            else:
                val = _calc.parse(arg, _calc.NUMBER, minimum=0.0)
                if val is None:
                    return None
        result.append((tag, val))
    return tuple(result)


def _compute_font_feature_settings(value, context):
    if value == "normal":
        return "normal"
    dedup = {}
    for tag, val in value:
        if isinstance(val, values.Calc):
            num = _calc.compute(val, _length_resolver(context), None)
            val = max(0, math.floor(num + 0.5))
        dedup[tag] = val
    return tuple(sorted(dedup.items()))


def _parse_font_variation_settings(items):
    components = _significant(items)
    if (
        len(components) == 1
        and isinstance(components[0], tokenizer.IdentToken)
        and _ascii_lower(components[0].value) == "normal"
    ):
        return "normal"
    segments = _split_comma_segments(items)
    if segments is None:
        return None
    result = []
    for segment in segments:
        args = _significant(segment)
        if len(args) != 2 or not _is_opentype_tag(args[0]):
            return None
        tag = args[0].value
        arg = args[1]
        if isinstance(arg, tokenizer.NumberToken):
            val = float(arg.value)
        else:
            val = _calc.parse(arg, _calc.NUMBER)
            if val is None:
                return None
        result.append((tag, val))
    return tuple(result)


def _compute_font_variation_settings(value, context):
    if value == "normal":
        return "normal"
    dedup = {}
    for tag, val in value:
        if isinstance(val, values.Calc):
            val = _calc.compute(val, _length_resolver(context), None)
        dedup[tag] = val
    return tuple(sorted(dedup.items()))


def _parse_font_size_adjust(items):
    components = _significant(items)
    if not components or len(components) > 2:
        return None
    if len(components) == 1:
        item = components[0]
        if (
            isinstance(item, tokenizer.IdentToken)
            and _ascii_lower(item.value) == "none"
        ):
            return "none"
        metric = "ex-height"
        val_tok = item
    else:
        if not isinstance(components[0], tokenizer.IdentToken):
            return None
        metric = _ascii_lower(components[0].value)
        if metric not in _FONT_SIZE_ADJUST_METRICS:
            return None
        val_tok = components[1]
    if (
        isinstance(val_tok, tokenizer.IdentToken)
        and _ascii_lower(val_tok.value) == "from-font"
    ):
        return (metric, "from-font")
    if isinstance(val_tok, tokenizer.NumberToken):
        if val_tok.value < 0:
            return None
        return (metric, float(val_tok.value))
    calc = _calc.parse(val_tok, _calc.NUMBER, minimum=0.0)
    if calc is not None:
        return (metric, calc)
    return None


def _compute_font_size_adjust(value, context):
    if value == "none":
        return "none"
    metric, val = value
    if isinstance(val, values.Calc):
        num = _calc.compute(val, _length_resolver(context), None)
        return (metric, max(0.0, num))
    return value


def _parse_font_language_override(items):
    item = _single(items)
    if isinstance(item, tokenizer.IdentToken):
        return "normal" if _ascii_lower(item.value) == "normal" else None
    if isinstance(item, tokenizer.StringToken):
        return (item.value,)
    return None


def _parse_font_palette(items):
    item = _single(items)
    if not isinstance(item, tokenizer.IdentToken):
        return None
    if item.value.startswith("--"):
        return item.value
    lower = _ascii_lower(item.value)
    return lower if lower in ("normal", "light", "dark") else None


def _parse_font_variant(items):
    components = _significant(items)
    if not components:
        return None
    if len(components) == 1 and isinstance(components[0], tokenizer.IdentToken):
        kw = _ascii_lower(components[0].value)
        if kw == "normal":
            return {
                "font-variant-ligatures": "normal",
                "font-variant-caps": "normal",
                "font-variant-alternates": "normal",
                "font-variant-numeric": "normal",
                "font-variant-east-asian": "normal",
                "font-variant-position": "normal",
                "font-variant-emoji": "normal",
            }
        if kw == "none":
            return {
                "font-variant-ligatures": "none",
                "font-variant-caps": "normal",
                "font-variant-alternates": "normal",
                "font-variant-numeric": "normal",
                "font-variant-east-asian": "normal",
                "font-variant-position": "normal",
                "font-variant-emoji": "normal",
            }
    lig = {}
    caps = _MISSING
    alt = {}
    num = {}
    ea = {}
    pos = _MISSING
    emoji = _MISSING
    for component in components:
        if isinstance(component, tokenizer.IdentToken):
            name = _ascii_lower(component.value)
            if name in _FONT_VARIANT_LIGATURES_INDEX:
                idx = _FONT_VARIANT_LIGATURES_INDEX[name]
                if idx in lig:
                    return None
                lig[idx] = name
                continue
            if name in _FONT_VARIANT_CAPS and name != "normal":
                if caps is not _MISSING:
                    return None
                caps = name
                continue
            if name == "historical-forms":
                idx = _FONT_VARIANT_ALTERNATES_INDEX["historical-forms"]
                if idx in alt:
                    return None
                alt[idx] = "historical-forms"
                continue
            if name in _FONT_VARIANT_NUMERIC_INDEX:
                idx = _FONT_VARIANT_NUMERIC_INDEX[name]
                if idx in num:
                    return None
                num[idx] = name
                continue
            if name in _FONT_VARIANT_EAST_ASIAN_INDEX:
                idx = _FONT_VARIANT_EAST_ASIAN_INDEX[name]
                if idx in ea:
                    return None
                ea[idx] = name
                continue
            if name in _FONT_VARIANT_POSITION_KEYWORDS:
                if pos is not _MISSING:
                    return None
                pos = name
                continue
            if name in _FONT_VARIANT_EMOJI_KEYWORDS:
                if emoji is not _MISSING:
                    return None
                emoji = name
                continue
            return None
        parsed_alt = _parse_font_variant_alternates_item(component)
        if parsed_alt is not None:
            idx, value = parsed_alt
            if idx in alt:
                return None
            alt[idx] = value
            continue
        return None
    return {
        "font-variant-ligatures": (
            tuple(lig[i] for i in sorted(lig)) if lig else "normal"
        ),
        "font-variant-caps": "normal" if caps is _MISSING else caps,
        "font-variant-alternates": (
            tuple(alt[i] for i in sorted(alt)) if alt else "normal"
        ),
        "font-variant-numeric": (
            tuple(num[i] for i in sorted(num)) if num else "normal"
        ),
        "font-variant-east-asian": (
            tuple(ea[i] for i in sorted(ea)) if ea else "normal"
        ),
        "font-variant-position": "normal" if pos is _MISSING else pos,
        "font-variant-emoji": "normal" if emoji is _MISSING else emoji,
    }


def _parse_font_synthesis(items):
    components = _significant(items)
    if not components:
        return None
    if (
        len(components) == 1
        and isinstance(components[0], tokenizer.IdentToken)
        and _ascii_lower(components[0].value) == "none"
    ):
        return {
            "font-synthesis-weight": "none",
            "font-synthesis-style": "none",
            "font-synthesis-small-caps": "none",
            "font-synthesis-position": "none",
        }
    weight = style = small_caps = position = _MISSING
    for component in components:
        if not isinstance(component, tokenizer.IdentToken):
            return None
        name = _ascii_lower(component.value)
        if name == "weight" and weight is _MISSING:
            weight = "auto"
        elif name == "style" and style is _MISSING:
            style = "auto"
        elif name == "oblique-only" and style is _MISSING:
            style = "oblique-only"
        elif name == "small-caps" and small_caps is _MISSING:
            small_caps = "auto"
        elif name == "position" and position is _MISSING:
            position = "auto"
        else:
            return None
    return {
        "font-synthesis-weight": "none" if weight is _MISSING else weight,
        "font-synthesis-style": "none" if style is _MISSING else style,
        "font-synthesis-small-caps": "none" if small_caps is _MISSING else small_caps,
        "font-synthesis-position": "none" if position is _MISSING else position,
    }


_FONT_RESET_DEFAULTS = {
    "font-variant-ligatures": "normal",
    "font-variant-position": "normal",
    "font-variant-numeric": "normal",
    "font-variant-east-asian": "normal",
    "font-variant-alternates": "normal",
    "font-variant-emoji": "normal",
    "font-feature-settings": "normal",
    "font-variation-settings": "normal",
    "font-kerning": "auto",
    "font-optical-sizing": "auto",
    "font-size-adjust": "none",
    "font-language-override": "normal",
}

# The fixed expansion of the <system-font-family-name> keywords. This
# engine has no operating-system font model, so every keyword expands to
# the same fixed values, the way system colors are fixed light-scheme
# values here: 13px system-ui, everything else at its initial value.
_SYSTEM_FONT_VALUES = {
    "font-style": "normal",
    "font-variant-caps": "normal",
    "font-weight": "normal",
    "font-width": "normal",
    "font-size": values.Length(13.0, "px"),
    "line-height": "normal",
    "font-family": (values.GenericFamily("system-ui"),),
    **_FONT_RESET_DEFAULTS,
}


def _parse_font(items):
    """The ``font`` shorthand (CSS Fonts 4 section 2.7).

    ``[ [ <'font-style'> || <font-variant-css2> || <'font-weight'> ||
    <font-width-css3> ]? <'font-size'> [ / <'line-height'> ]?
    <'font-family'># ] | <system-font-family-name>``.

    The four prefix groups may appear once each in any order, and
    ``normal``, which belongs to all four grammars, fills the first group
    still unset (so ``normal normal 12px serif`` sets the style and the
    variant), following the ``||`` grammar rather than rejecting a
    repeated ``normal`` outright. The system font keywords count only in
    the initial position and alone; a system keyword in the family
    position is a family name (the spec's own ``font: large menu``
    example), so the shorthand's family part allows them where the
    ``font-family`` longhand does not.
    """
    components = _significant(items)
    if not components:
        return None
    if (
        len(components) == 1
        and isinstance(components[0], tokenizer.IdentToken)
        and _ascii_lower(components[0].value) in _SYSTEM_FONT_NAMES
    ):
        return dict(_SYSTEM_FONT_VALUES)
    style = variant = weight = width = _MISSING
    position = 0
    while position < len(components):
        component = components[position]
        if isinstance(component, tokenizer.IdentToken):
            name = _ascii_lower(component.value)
            if name == "normal":
                # Fills the first unset group of the four.
                if style is _MISSING:
                    style = "normal"
                elif variant is _MISSING:
                    variant = "normal"
                elif weight is _MISSING:
                    weight = "normal"
                elif width is _MISSING:
                    width = "normal"
                else:
                    break
                position += 1
                continue
            if name in ("italic", "oblique") and style is _MISSING:
                style = name
                position += 1
                continue
            if name == "small-caps" and variant is _MISSING:
                variant = name
                position += 1
                continue
            if name in ("bold", "bolder", "lighter") and weight is _MISSING:
                weight = name
                position += 1
                continue
            if name in _FONT_WIDTH_SHORTHAND_KEYWORDS and width is _MISSING:
                width = name
                position += 1
                continue
            break
        if isinstance(component, tokenizer.NumberToken) and weight is _MISSING:
            if 1 <= component.value <= 1000:
                weight = component.value
                position += 1
                continue
            # A number that is not a weight must be the font size's
            # neighborhood; leave it to the size below.
            break
        break
    if position >= len(components):
        return None
    size = _parse_font_size([components[position]])
    if size is None:
        return None
    position += 1
    line_height = _MISSING
    if position < len(components):
        slash = components[position]
        if isinstance(slash, tokenizer.DelimToken) and slash.value == "/":
            position += 1
            if position >= len(components):
                return None
            line_height = _parse_line_height([components[position]])
            if line_height is None:
                return None
            position += 1
    if position >= len(components):
        return None
    family = _parse_font_family(components[position:], allow_system_font_names=True)
    if family is None:
        return None
    return {
        "font-style": "normal" if style is _MISSING else style,
        "font-variant-caps": "normal" if variant is _MISSING else variant,
        "font-weight": "normal" if weight is _MISSING else weight,
        "font-width": "normal" if width is _MISSING else width,
        "font-size": size,
        "line-height": "normal" if line_height is _MISSING else line_height,
        "font-family": family,
        **_FONT_RESET_DEFAULTS,
    }


# Flexbox (CSS Flexbox 1 sections 4 and 7, plus CSS Display 3's order).
_FLEX_DIRECTIONS = ("row", "row-reverse", "column", "column-reverse")
_FLEX_WRAPS = ("nowrap", "wrap", "wrap-reverse")


def _parse_flex_number(items):
    return _parse_number(minimum=0.0)(items)


def _is_number_component(component):
    return _parse_flex_number([component]) is not None


def _is_zero_number(component):
    return (
        isinstance(component, tokenizer.NumberToken)
        and component.value == 0
        and component.is_integer
    )


def _parse_flex_basis(items):
    return _length_percentage(
        allow_auto=True,
        allow_negative=False,
        keywords=(
            "min-content",
            "max-content",
            "fit-content",
            "content",
            *_STRETCH_KEYWORDS,
        ),
    )(items)


def _parse_flex_flow(items):
    components = _significant(items)
    if not 1 <= len(components) <= 2:
        return None
    direction = wrap = _MISSING
    for component in components:
        if not isinstance(component, tokenizer.IdentToken):
            return None
        name = _ascii_lower(component.value)
        if name in _FLEX_DIRECTIONS and direction is _MISSING:
            direction = name
        elif name in _FLEX_WRAPS and wrap is _MISSING:
            wrap = name
        else:
            return None
    return {
        "flex-direction": "row" if direction is _MISSING else direction,
        "flex-wrap": "nowrap" if wrap is _MISSING else wrap,
    }


def _parse_flex(items):
    """The ``flex`` shorthand (CSS Flexbox 1 section 7.1).

    ``none | [ <'flex-grow'> <'flex-shrink'>? || <'flex-basis'> ]``, with
    omitted components defaulting to ``1 1 0px`` (the spec's prose says
    the omitted basis is ``0``; browsers compute ``0px``, as the WPT
    ``flex-one-sets-flex-basis-to-zero-px`` case pins). ``flex: none`` is
    ``0 0 auto``. A unitless zero right after two flex factors may be the
    basis (the spec's "precede it by two flex factors" rule), so
    ``flex: 1 2 0`` sets the basis to ``0px`` while ``flex: 1 2 3`` is
    invalid.
    """
    components = _significant(items)
    if not components:
        return None
    if len(components) == 1:
        component = components[0]
        if (
            isinstance(component, tokenizer.IdentToken)
            and _ascii_lower(component.value) == "none"
        ):
            return {"flex-grow": 0.0, "flex-shrink": 0.0, "flex-basis": "auto"}
        grow = _parse_flex_number([component])
        if grow is not None:
            return {
                "flex-grow": grow,
                "flex-shrink": 1.0,
                "flex-basis": values.Length(0.0, "px"),
            }
        basis = _parse_flex_basis([component])
        if basis is not None:
            return {"flex-grow": 1.0, "flex-shrink": 1.0, "flex-basis": basis}
        return None
    if len(components) == 2:
        first, second = components
        if _is_number_component(first):
            if _is_number_component(second):
                return {
                    "flex-grow": _parse_flex_number([first]),
                    "flex-shrink": _parse_flex_number([second]),
                    "flex-basis": values.Length(0.0, "px"),
                }
            if _is_zero_number(second):
                return None
            basis = _parse_flex_basis([second])
            if basis is not None:
                grow = _parse_flex_number([first])
                return {"flex-grow": grow, "flex-shrink": 1.0, "flex-basis": basis}
            return None
        if _is_number_component(second) and not _is_zero_number(first):
            basis = _parse_flex_basis([first])
            if basis is not None:
                return {
                    "flex-grow": _parse_flex_number([second]),
                    "flex-shrink": 1.0,
                    "flex-basis": basis,
                }
        return None
    if len(components) != 3:
        return None
    first, second, third = components
    if _is_number_component(first) and _is_number_component(second):
        # The basis is last: <grow> <shrink> <basis>, where a unitless
        # zero is allowed as the basis after the two factors.
        if _is_zero_number(third):
            basis = values.Length(0.0, "px")
        elif not _is_number_component(third):
            basis = _parse_flex_basis([third])
        else:
            return None
        if basis is not None:
            return {
                "flex-grow": _parse_flex_number([first]),
                "flex-shrink": _parse_flex_number([second]),
                "flex-basis": basis,
            }
        return None
    if (
        not _is_number_component(first)
        and not _is_zero_number(first)
        and _is_number_component(second)
        and _is_number_component(third)
    ):
        # The basis is first: <basis> <grow> <shrink>.
        basis = _parse_flex_basis([first])
        if basis is not None:
            return {
                "flex-grow": _parse_flex_number([second]),
                "flex-shrink": _parse_flex_number([third]),
                "flex-basis": basis,
            }
    return None


# Box alignment (CSS Box Alignment 3 sections 5 to 8) and the gaps
# (CSS Gaps 1 section 2).
_ALIGN_OVERFLOW = ("safe", "unsafe")
_ALIGN_DISTRIBUTIONS = ("space-between", "space-around", "space-evenly", "stretch")
_ALIGN_CONTENT_POSITIONS = (
    "center",
    "start",
    "end",
    "flex-start",
    "flex-end",
    "flow-start",
    "flow-end",
)
_ALIGN_SELF_POSITIONS = (
    "center",
    "start",
    "end",
    "self-start",
    "self-end",
    "flex-start",
    "flex-end",
    "flow-start",
    "flow-end",
)
_ALIGN_JUSTIFY_SIDES = ("left", "right")


def _parse_align_value(items, singles, pairs, unordered):
    """Match a one- or two-keyword alignment value.

    ``singles`` are the keywords that stand alone; ``pairs`` maps a first
    word to the words that may follow it in that fixed order (the
    ``<overflow-position>?`` prefixes); ``unordered`` maps a word to the
    words it may appear with in either order (the ``&&`` forms:
    ``first baseline`` and ``legacy left``), and the returned text uses
    the canonical order. ``first baseline`` is stored as ``baseline``
    already: the two are equivalent by definition and css-align-3 follows
    CSSOM in serializing the shorter spelling, so canonicalizing at parse
    time keeps the round trip exact.
    """
    components = _significant(items)
    if not 1 <= len(components) <= 2:
        return None
    words = []
    for component in components:
        if not isinstance(component, tokenizer.IdentToken):
            return None
        words.append(_ascii_lower(component.value))
    if len(words) == 1:
        return words[0] if words[0] in singles else None
    if words[1] in pairs.get(words[0], ()):
        return words[0] + " " + words[1]
    forward = unordered.get(words[0])
    if forward is not None and words[1] in forward:
        return _canonical_align_pair(words[0], words[1])
    reverse = unordered.get(words[1])
    if reverse is not None and words[0] in reverse:
        return _canonical_align_pair(words[1], words[0])
    return None


def _canonical_align_pair(first, second):
    text = first + " " + second
    return "baseline" if text == "first baseline" else text


_ALIGN_BASELINE_UNORDERED = {
    "first": frozenset({"baseline"}),
    "last": frozenset({"baseline"}),
}


def _is_baseline_value(value):
    return value == "baseline" or value in ("first baseline", "last baseline")


def _parse_align_content(items):
    return _parse_align_value(
        items,
        frozenset({"normal", "baseline"} | set(_ALIGN_DISTRIBUTIONS))
        | frozenset(_ALIGN_CONTENT_POSITIONS),
        {
            "safe": frozenset(_ALIGN_CONTENT_POSITIONS),
            "unsafe": frozenset(_ALIGN_CONTENT_POSITIONS),
        },
        _ALIGN_BASELINE_UNORDERED,
    )


def _parse_justify_content(items):
    return _parse_align_value(
        items,
        frozenset({"normal"} | set(_ALIGN_DISTRIBUTIONS))
        | frozenset(_ALIGN_CONTENT_POSITIONS)
        | frozenset(_ALIGN_JUSTIFY_SIDES),
        {
            "safe": frozenset(_ALIGN_CONTENT_POSITIONS + _ALIGN_JUSTIFY_SIDES),
            "unsafe": frozenset(_ALIGN_CONTENT_POSITIONS + _ALIGN_JUSTIFY_SIDES),
        },
        {},
    )


def _parse_align_items(items):
    return _parse_align_value(
        items,
        frozenset({"normal", "stretch", "baseline"}) | frozenset(_ALIGN_SELF_POSITIONS),
        {
            "safe": frozenset(_ALIGN_SELF_POSITIONS),
            "unsafe": frozenset(_ALIGN_SELF_POSITIONS),
        },
        _ALIGN_BASELINE_UNORDERED,
    )


def _parse_align_self(items):
    return _parse_align_value(
        items,
        frozenset({"auto", "normal", "stretch", "baseline"})
        | frozenset(_ALIGN_SELF_POSITIONS),
        {
            "safe": frozenset(("normal", *_ALIGN_SELF_POSITIONS)),
            "unsafe": frozenset(("normal", *_ALIGN_SELF_POSITIONS)),
        },
        _ALIGN_BASELINE_UNORDERED,
    )


def _parse_justify_items(items):
    return _parse_align_value(
        items,
        frozenset({"normal", "stretch", "baseline", "legacy"})
        | frozenset(_ALIGN_SELF_POSITIONS)
        | frozenset(_ALIGN_JUSTIFY_SIDES),
        {
            "safe": frozenset(_ALIGN_SELF_POSITIONS + _ALIGN_JUSTIFY_SIDES),
            "unsafe": frozenset(_ALIGN_SELF_POSITIONS + _ALIGN_JUSTIFY_SIDES),
        },
        {
            "first": frozenset({"baseline"}),
            "last": frozenset({"baseline"}),
            "legacy": frozenset({"left", "right", "center"}),
        },
    )


def _parse_justify_self(items):
    return _parse_align_value(
        items,
        frozenset({"auto", "normal", "stretch", "baseline"})
        | frozenset(_ALIGN_SELF_POSITIONS)
        | frozenset(_ALIGN_JUSTIFY_SIDES),
        {
            "safe": frozenset(
                ("normal", *_ALIGN_SELF_POSITIONS, *_ALIGN_JUSTIFY_SIDES)
            ),
            "unsafe": frozenset(
                ("normal", *_ALIGN_SELF_POSITIONS, *_ALIGN_JUSTIFY_SIDES)
            ),
        },
        _ALIGN_BASELINE_UNORDERED,
    )


def _parse_place(align_parse, justify_parse, default):
    """``<'align-*'> <'justify-*'>?``: the shared shape of the three
    ``place-*`` shorthands, with ``default(first)`` deciding what an
    omitted second value becomes."""

    def parse(items):
        components = _significant(items)
        if not 1 <= len(components) <= 4:
            return None
        for split in range(1, len(components) + 1):
            first = align_parse(components[:split])
            if first is None:
                continue
            if split == len(components):
                return {"a": first, "j": default(first)}
            second = justify_parse(components[split:])
            if second is not None:
                return {"a": first, "j": second}
        return None

    return parse


def _parse_place_content(items):
    parsed = _parse_place(
        _parse_align_content,
        _parse_justify_content,
        # place-content defaults the second value to the first, except
        # that a <baseline-position> becomes start for justify-content.
        lambda first: "start" if _is_baseline_value(first) else first,
    )(items)
    if parsed is None:
        return None
    return {"align-content": parsed["a"], "justify-content": parsed["j"]}


def _parse_place_items(items):
    parsed = _parse_place(
        _parse_align_items, _parse_justify_items, lambda first: first
    )(items)
    if parsed is None:
        return None
    return {"align-items": parsed["a"], "justify-items": parsed["j"]}


def _parse_place_self(items):
    parsed = _parse_place(_parse_align_self, _parse_justify_self, lambda first: first)(
        items
    )
    if parsed is None:
        return None
    return {"align-self": parsed["a"], "justify-self": parsed["j"]}


def _parse_gap_value(items):
    """``normal | <length-percentage [0,∞]> | <line-width>`` (CSS Gaps 1)."""
    item = _single(items)
    if isinstance(item, tokenizer.IdentToken):
        name = _ascii_lower(item.value)
        if name == "normal":
            return name
        if name in ("thin", "medium", "thick"):
            return name
        return None
    if item is not None:
        calc = _calc.parse(item, _calc.LENGTH_PERCENTAGE, minimum=0.0)
        if calc is not None:
            return calc
    value = values.parse_length_percentage([item] if item is not None else items)
    if value is None or value.value < 0:
        return None
    return value


def _parse_gap(items):
    components = _significant(items)
    if not 1 <= len(components) <= 2:
        return None
    first = _parse_gap_value([components[0]])
    if first is None:
        return None
    if len(components) == 1:
        second = first
    else:
        second = _parse_gap_value([components[1]])
        if second is None:
            return None
    return {"row-gap": first, "column-gap": second}


# The stretch items of roadmap step 9a: border-radius and the shadows.

_BORDER_RADIUS_CORNERS = (
    "border-top-left-radius",
    "border-top-right-radius",
    "border-bottom-right-radius",
    "border-bottom-left-radius",
)


def _parse_radius_component(component):
    calc = _calc.parse(component, _calc.LENGTH_PERCENTAGE, minimum=0.0)
    if calc is not None:
        return calc
    value = values.parse_length_percentage([component])
    if value is None or value.value < 0:
        return None
    return value


def _parse_border_radius_corner(items):
    """``<length-percentage [0,∞]>{1,2}``: a ``(horizontal, vertical)``
    pair, the vertical copied from the horizontal when omitted."""
    components = _significant(items)
    if not 1 <= len(components) <= 2:
        return None
    parsed = [_parse_radius_component(component) for component in components]
    if any(value is None for value in parsed):
        return None
    if len(parsed) == 1:
        parsed.append(parsed[0])
    return tuple(parsed)


def _parse_border_radius(items):
    """The ``border-radius`` shorthand (CSS Backgrounds 3 section 5.1):
    one to four horizontal radii, an optional slash and one to four
    vertical radii, each list expanded to the corners in the top-left,
    top-right, bottom-right, bottom-left order with the usual omission
    rules."""
    components = _significant(items)
    slash = None
    for index, component in enumerate(components):
        if isinstance(component, tokenizer.DelimToken) and component.value == "/":
            if slash is not None:
                return None
            slash = index
    if slash is None:
        horizontal = _expand_four(components)
        vertical = horizontal
    else:
        horizontal = _expand_four(components[:slash])
        vertical = _expand_four(components[slash + 1 :])
    if not 1 <= len(horizontal) <= 4 or not 1 <= len(vertical) <= 4:
        return None
    pairs = []
    for h_component, v_component in zip(horizontal, vertical, strict=True):
        h = _parse_radius_component(h_component)
        v = _parse_radius_component(v_component)
        if h is None or v is None:
            return None
        pairs.append((h, v))
    return dict(zip(_BORDER_RADIUS_CORNERS, pairs, strict=True))


def _parse_shadow_segment(items, *, allow_spread, allow_inset):
    """One ``<shadow>`` (CSS Backgrounds 3) or text-shadow item.

    The lengths must be contiguous, as the grammar's bracketed term
    requires (``1px red 2px`` is not a shadow). Stored as a tuple: the
    two offsets, the blur and (for box-shadow) the spread with omitted
    lengths as ``0px``, the color (the ``currentcolor`` marker when
    omitted) and (for box-shadow) the ``inset`` flag.
    """
    components = _significant(items)
    max_lengths = 4 if allow_spread else 3
    lengths = []
    color = None
    inset = False
    run_closed = False
    for component in components:
        # The third length is the blur radius, which cannot be negative.
        minimum = 0.0 if len(lengths) == 2 else None
        calc = _calc.parse(component, _calc.LENGTH, minimum=minimum)
        if calc is not None:
            if run_closed:
                return None
            lengths.append(calc)
            continue
        value = values.parse_length([component])
        if value is not None and (len(lengths) != 2 or value.value >= 0):
            if run_closed:
                return None
            lengths.append(value)
            continue
        if (
            allow_inset
            and isinstance(component, tokenizer.IdentToken)
            and _ascii_lower(component.value) == "inset"
        ):
            if inset:
                return None
            inset = True
            if lengths:
                run_closed = True
            continue
        if color is None:
            candidate = values.parse_color([component])
            if candidate is not None:
                color = candidate
                if lengths:
                    run_closed = True
                continue
        return None
    if not 2 <= len(lengths) <= max_lengths:
        return None
    while len(lengths) < max_lengths:
        lengths.append(values.Length(0.0, "px"))
    if color is None:
        color = "currentcolor"
    if allow_inset:
        return (*lengths, color, inset)
    return (*lengths, color)


def _parse_shadow_list(allow_spread, allow_inset):
    """``none | <shadow>#``: the shared shape of box-shadow and
    text-shadow."""

    def parse(items):
        components = _significant(items)
        if not components:
            return None
        if (
            len(components) == 1
            and isinstance(components[0], tokenizer.IdentToken)
            and _ascii_lower(components[0].value) == "none"
        ):
            return "none"
        segments = [[]]
        for item in items:
            if getattr(item, "type", None) == "comma":
                segments.append([])
            else:
                segments[-1].append(item)
        shadows = []
        for segment in segments:
            shadow = _parse_shadow_segment(
                segment, allow_spread=allow_spread, allow_inset=allow_inset
            )
            if shadow is None:
                return None
            shadows.append(shadow)
        return tuple(shadows)

    return parse


def _compute_border_radius_corner(value, context):
    """A pair of computed <length-percentage> values."""
    return (
        _compute_length_percentage(value[0], context),
        _compute_length_percentage(value[1], context),
    )


def _compute_box_shadow(value, context):
    if value == "none":
        return value
    items = []
    for x, y, blur, spread, color, inset in value:
        items.append(
            (
                _compute_length(x, context),
                _compute_length(y, context),
                _compute_length(blur, context),
                _compute_length(spread, context),
                _compute_color(color, context),
                inset,
            )
        )
    return tuple(items)


def _compute_text_shadow(value, context):
    if value == "none":
        return value
    items = []
    for x, y, blur, color in value:
        items.append(
            (
                _compute_length(x, context),
                _compute_length(y, context),
                _compute_length(blur, context),
                _compute_color(color, context),
            )
        )
    return tuple(items)


# Filter Effects 1 & 2 (``filter`` and ``backdrop-filter``).
_FILTER_NUMBER_PERCENT_CLAMPED = frozenset({"grayscale", "invert", "opacity", "sepia"})
_FILTER_NUMBER_PERCENT_UNCLAMPED = frozenset({"brightness", "contrast", "saturate"})
_FILTER_NUMBER_PERCENT = (
    _FILTER_NUMBER_PERCENT_CLAMPED | _FILTER_NUMBER_PERCENT_UNCLAMPED
)


def _parse_filter_number_percentage(item):
    if isinstance(item, tokenizer.NumberToken):
        return float(item.value) if item.value >= 0 else None
    if isinstance(item, tokenizer.PercentageToken):
        return values.Percentage(item.value) if item.value >= 0 else None
    return _calc.parse(item, _calc.NUMBER_OR_PERCENTAGE, minimum=0.0)


def _parse_filter_function(component):
    name = _ascii_lower(component.name)
    args = _significant(component.arguments)
    if name == "blur":
        if not args:
            return values.FilterFunction(name, ())
        if len(args) != 1:
            return None
        arg = args[0]
        calc = _calc.parse(arg, _calc.LENGTH, minimum=0.0)
        if calc is not None:
            return values.FilterFunction(name, (calc,))
        length = values.parse_length([arg])
        if length is None or length.value < 0:
            return None
        return values.FilterFunction(name, (length,))
    if name in _FILTER_NUMBER_PERCENT:
        if not args:
            return values.FilterFunction(name, ())
        if len(args) != 1:
            return None
        val = _parse_filter_number_percentage(args[0])
        if val is None:
            return None
        return values.FilterFunction(name, (val,))
    if name == "hue-rotate":
        if not args:
            return values.FilterFunction(name, ())
        if len(args) != 1:
            return None
        arg = args[0]
        calc = _calc.parse(arg, _calc.ANGLE)
        if calc is not None:
            return values.FilterFunction(name, (calc,))
        angle = values.parse_angle([arg])
        if angle is not None:
            return values.FilterFunction(name, (angle,))
        if isinstance(arg, tokenizer.NumberToken) and arg.value == 0:
            return values.FilterFunction(name, (values.Angle(0.0, "deg"),))
        return None
    if name == "drop-shadow":
        if not args:
            return None
        shadow = _parse_shadow_segment(
            component.arguments, allow_spread=False, allow_inset=False
        )
        if shadow is None:
            return None
        return values.FilterFunction(name, shadow)
    return None


def _parse_filter(items):
    components = _significant(items)
    if not components:
        return None
    if (
        len(components) == 1
        and isinstance(components[0], tokenizer.IdentToken)
        and _ascii_lower(components[0].value) == "none"
    ):
        return "none"
    parsed = []
    for item in components:
        url = values.parse_url([item])
        if url is not None:
            parsed.append(url)
            continue
        if isinstance(item, parser.Function):
            fn = _parse_filter_function(item)
            if fn is not None:
                parsed.append(fn)
                continue
        return None
    return tuple(parsed)


def _compute_filter(value, context):
    if value == "none":
        return "none"
    result = []
    for item in value:
        if isinstance(item, values.URL):
            result.append(item)
            continue
        name = item.name
        args = item.arguments
        if name == "blur":
            if not args:
                result.append(values.FilterFunction(name, (0.0,)))
            else:
                result.append(
                    values.FilterFunction(name, (_compute_length(args[0], context),))
                )
        elif name in _FILTER_NUMBER_PERCENT:
            if not args:
                num = 1.0
            else:
                arg = args[0]
                if isinstance(arg, values.Percentage):
                    num = arg.value / 100.0
                elif isinstance(arg, values.Calc):
                    num = _calc.compute(arg, _length_resolver(context), 1.0)
                else:
                    num = float(arg)
                if num < 0.0:
                    num = 0.0
                elif name in _FILTER_NUMBER_PERCENT_CLAMPED and num > 1.0:
                    num = 1.0
            result.append(values.FilterFunction(name, (num,)))
        elif name == "hue-rotate":
            if not args:
                deg = 0.0
            else:
                arg = args[0]
                if isinstance(arg, values.Angle):
                    deg = values.angle_to_degrees(arg)
                elif isinstance(arg, values.Calc):
                    deg = _calc.compute(arg, _length_resolver(context), None)
                else:
                    deg = float(arg)
            result.append(values.FilterFunction(name, (deg,)))
        elif name == "drop-shadow":
            ox, oy, blur, color = args
            result.append(
                values.FilterFunction(
                    name,
                    (
                        _compute_length(ox, context),
                        _compute_length(oy, context),
                        _compute_length(blur, context),
                        _compute_color(color, context),
                    ),
                )
            )
    return tuple(result)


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


# ``line-height: normal`` has no number without font metrics: the factor of
# the font size that ``lh`` and ``rlh`` use for it.
LINE_HEIGHT_NORMAL = 1.2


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
    # Set by the ``display`` computation of a clamped ``-webkit-box``.
    line_clamp: int = 0
    # The user's preferred color scheme is dark (``MediaContext``); with the
    # computed ``color-scheme`` it decides what ``light-dark()`` picks.
    prefers_dark: bool = False
    # The root element's used line height in pixels, the reference of
    # ``rlh``; the initial line height until the root has computed its own.
    root_line_height: float = 16.0 * LINE_HEIGHT_NORMAL
    # Optional callback ``(axis, vertical) -> float`` returning the 100% size
    # in CSS pixels for ``cqw``/``cqh``/``cqi``/``cqb``; ``None`` falls back to
    # the small viewport. ``cq_axes`` records which axes were read.
    container_unit_size: Any = None
    cq_axes: int = 0
    legacy_bitmap_font_sizes: bool = False

    @property
    def line_height(self) -> float:
        """The used line height in pixels, the reference of ``lh``.

        Until this element's ``line-height`` is computed (so in
        ``line-height`` itself and in the font properties) it is the
        parent's, or the initial one without a parent (CSS Values 4).
        """
        value = self.computed.get("line-height")
        if value is not None:
            return used_line_height(value, self.font_size)
        if self.parent is None:
            return 16.0 * LINE_HEIGHT_NORMAL
        return used_line_height(self.parent["line-height"], self.parent["font-size"])

    @property
    def vertical(self) -> bool:
        """Whether the element's inline axis is vertical, for ``vi``/``vb``."""
        return self.computed.get("writing-mode", "horizontal-tb") != "horizontal-tb"

    @property
    def dark(self) -> bool:
        """Whether the element's used color scheme is dark (CSS Color Adjust 1).

        The used scheme is the user's preference when the computed
        ``color-scheme`` lists it, otherwise the first scheme it lists;
        ``normal`` (and a list naming neither ``light`` nor ``dark``) is
        light, this engine's only page scheme.
        """
        scheme = self.computed.get("color-scheme")
        if scheme is None:
            scheme = (
                self.parent["color-scheme"] if self.parent is not None else "normal"
            )
        return used_scheme_is_dark(scheme, self.prefers_dark)

    @property
    def _canvas_text(self) -> values.Color:
        color = values.SYSTEM_COLORS["canvastext"]
        return values.resolve_color(color, dark=self.dark)

    @property
    def font_size(self) -> float:
        return self.computed.get("font-size", 16.0)

    @property
    def color(self) -> values.Color:
        if "color" in self.computed:
            return self.computed["color"]
        if self.parent is not None:
            return self.parent["color"]
        return self._canvas_text

    @property
    def parent_color(self) -> values.Color:
        if self.parent is not None:
            return self.parent["color"]
        return self._canvas_text


def used_scheme_is_dark(scheme: Any, prefers_dark: bool) -> bool:
    """Whether a computed ``color-scheme`` gives a dark used color scheme."""
    if not isinstance(scheme, tuple):
        return False
    supported = [item for item in scheme if item in ("light", "dark")]
    if not supported:
        return False
    if prefers_dark and "dark" in supported:
        return True
    if not prefers_dark and "light" in supported:
        return False
    return supported[0] == "dark"


# ``css`` has no font metrics, so the font-relative units use the fallbacks of
# CSS Values 4: ``ex`` and ``ch`` are half an em and ``ic`` one em. ``cap``
# falls back to the font's ascent, taken here as 0.8em. Each ``r`` form is the
# same ratio of the root element's font size.
FONT_UNIT_RATIOS = {"em": 1.0, "ex": 0.5, "ch": 0.5, "cap": 0.8, "ic": 1.0}
_ROOT_FONT_UNIT_RATIOS = {"r" + unit: ratio for unit, ratio in FONT_UNIT_RATIOS.items()}


def used_line_height(line_height, font_size: float) -> float:
    """A computed ``line-height`` in pixels; ``normal`` has a fixed factor."""
    if isinstance(line_height, str):
        return clamp_number(font_size * LINE_HEIGHT_NORMAL)
    if isinstance(line_height, values.Number):
        return clamp_number(line_height.value * font_size)
    return line_height


def viewport_length(value, unit, width, height, vertical=False) -> float:
    """Pixels for a viewport-percentage ``unit`` (CSS Values 4).

    There is no moving browser toolbar, so the small, large and dynamic forms
    are all the viewport size. ``vertical`` is the writing mode that decides
    ``vi`` and ``vb``.
    """
    if unit[0] != "v":
        unit = unit[1:]
    if unit == "vw":
        size = width
    elif unit == "vh":
        size = height
    elif unit == "vmin":
        size = min(width, height)
    elif unit == "vmax":
        size = max(width, height)
    elif unit in ("vi", "vb"):
        size = height if (unit == "vi") == vertical else width
    else:
        raise AssertionError(f"unknown length unit {unit!r}")
    return clamp_number(value * size / 100.0)


_CQ_W = 1
_CQ_H = 2
_CQ_I = 4
_CQ_B = 8
_CQ_AXIS_INFO = {
    "cqw": ("w", _CQ_W, False),
    "cqh": ("h", _CQ_H, False),
    "cqi": ("i", _CQ_I, True),
    "cqb": ("b", _CQ_B, True),
    "cqmin": ("min", _CQ_I | _CQ_B, True),
    "cqmax": ("max", _CQ_I | _CQ_B, True),
}


def length_to_pixels(length: values.Length, context: ComputeContext) -> float:
    """Compute a specified length to pixels using ``context``.

    The result is clamped to the finite float range, because large values and
    unit factors can overflow during the multiplication.
    """
    unit = length.unit
    factor = _PX_PER_UNIT.get(unit)
    if factor is not None:
        return clamp_number(length.value * factor)
    ratio = FONT_UNIT_RATIOS.get(unit)
    if ratio is not None:
        return clamp_number(length.value * context.font_size * ratio)
    ratio = _ROOT_FONT_UNIT_RATIOS.get(unit)
    if ratio is not None:
        return clamp_number(length.value * context.root_font_size * ratio)
    if unit == "lh":
        return clamp_number(length.value * context.line_height)
    if unit == "rlh":
        return clamp_number(length.value * context.root_line_height)
    cq = _CQ_AXIS_INFO.get(unit)
    if cq is not None:
        axis, bit, uses_vertical = cq
        context.cq_axes |= bit
        lookup = context.container_unit_size
        if lookup is not None:
            vertical = context.vertical if uses_vertical else False
            if axis == "min":
                size = min(lookup("i", vertical), lookup("b", vertical))
            elif axis == "max":
                size = max(lookup("i", vertical), lookup("b", vertical))
            else:
                size = lookup(axis, vertical)
            return clamp_number(length.value * size / 100.0)
        width, height = context.viewport
        return viewport_length(
            length.value, "v" + unit[2:], width, height, context.vertical
        )
    width, height = context.viewport
    return viewport_length(length.value, unit, width, height, context.vertical)


def _length_resolver(context):
    """Resolve a ``Calc``'s length leaves with this element's rules."""

    def resolve(length):
        return length_to_pixels(length, context)

    return resolve


def _compute_identity(value, context):
    return value


def _compute_text_align(value, context):
    """Resolve the keywords that depend on the parent's computed value.

    ``match-parent`` (CSS Text 4) inherits, except that ``start`` and ``end``
    become ``left`` or ``right`` by the parent's direction; on the root
    element it computes to ``start``.

    The user-agent-only ``-internal-th-center`` (HTML 15.3.8) centres ``th``
    when its parent's computed ``text-align`` is the initial value, and
    otherwise takes the parent's value (what inheritance gives).

    The user-agent-only ``-internal-table-align`` is on ``table``: it inherits,
    but the alignment of ``<center>`` and ``align`` ends there and becomes
    ``start``, as in Chrome.
    """
    if value not in ("match-parent", INTERNAL_TH_CENTER, INTERNAL_TABLE_ALIGN):
        return value
    parent = context.parent
    parent_value = "start" if parent is None else parent["text-align"]
    if value == INTERNAL_TABLE_ALIGN:
        return "start" if parent_value.startswith("-webkit-") else parent_value
    if value == INTERNAL_TH_CENTER:
        return "center" if parent_value == "start" else parent_value
    if parent is None or parent_value not in ("start", "end"):
        return parent_value
    is_left = (parent_value == "start") == (parent["direction"] == "ltr")
    return "left" if is_left else "right"


def _compute_length(value, context):
    if isinstance(value, values.Length):
        return length_to_pixels(value, context)
    if isinstance(value, values.Calc):
        # A length-only context: no percentage can survive, so the value
        # always resolves to a float.
        return _calc.compute(value, _length_resolver(context), None)
    return value


# CSS Sizing 4's stretch-fit size, and the name Chrome gave it first: two
# keywords, each kept as written (``-moz-available`` is not one of them).
_STRETCH_KEYWORDS = ("stretch", "-webkit-fill-available")

_SIZE_ALIASES = (
    "-webkit-min-content",
    "-webkit-max-content",
    "-webkit-fit-content",
)


def _compute_length_percentage(value, context):
    if isinstance(value, values.Length):
        return length_to_pixels(value, context)
    if isinstance(value, values.Calc):
        return _calc.compute(value, _length_resolver(context), None)
    if value in _SIZE_ALIASES:
        return value.removeprefix("-webkit-")
    return value


def _compute_own_color(value, context):
    if value == "currentcolor":
        return context.parent_color
    if isinstance(value, values.DEFERRED_COLOR_TYPES):
        return values.resolve_color(value, context.parent_color, dark=context.dark)
    return value


def _compute_color(value, context):
    if value == "currentcolor":
        return context.color
    if isinstance(value, values.DEFERRED_COLOR_TYPES):
        return values.resolve_color(value, context.color, dark=context.dark)
    return value


def _parse_text_fill_color(items):
    return values.parse_color(items)


def _compute_text_fill_color(value, context):
    if value == "currentcolor":
        return value
    return _compute_color(value, context)


def _compute_gradient_stops(stops, context, angular):
    result = []
    for stop in stops:
        if isinstance(stop, values.ColorStop):
            color = _compute_color(stop.color, context)
            positions = tuple(
                _compute_gradient_stop_position(position, context, angular)
                for position in stop.positions
            )
            result.append(values.ColorStop(color, positions))
        else:
            result.append(
                values.ColorHint(
                    _compute_gradient_stop_position(stop.position, context, angular)
                )
            )
    return tuple(result)


def _compute_gradient_stop_position(position, context, angular):
    if angular and isinstance(position, values.Angle):
        return values.angle_to_degrees(position)
    if angular and isinstance(position, values.Calc):
        # A conic stop's <angle-percentage> resolves a percentage against a
        # full turn. A calculation that is only a percentage stays a
        # Percentage, the same computed form a literal ``50%`` has; a mixed
        # angle-percentage cannot stay a percentage, so it resolves to
        # degrees here (``calc(50% + 10deg)`` -> ``190deg``).
        computed = _calc.compute(position, _length_resolver(context), None)
        if isinstance(computed, values.Percentage):
            return computed
        return _calc.compute(position, _length_resolver(context), 360.0)
    return _compute_length_percentage(position, context)


def _compute_image(value, context):
    """Compute one ``<image>``: URLs as written, gradient internals resolved
    and ``image-set()`` resolutions in ``dppx``."""
    if isinstance(value, values.ImageSet):
        return values.ImageSet(
            tuple(
                values.ImageSetOption(
                    _compute_image(option.image, context),
                    option.dppx,
                    "dppx",
                    option.type,
                )
                for option in value.options
            )
        )
    if isinstance(value, values.LinearGradient):
        direction = value.direction
        if isinstance(direction, values.Angle):
            direction = values.angle_to_degrees(direction)
        elif isinstance(direction, values.Calc):
            direction = _calc.compute(direction, _length_resolver(context), None)
        return values.LinearGradient(
            direction,
            _compute_gradient_stops(value.stops, context, False),
            value.interpolation,
            value.repeating,
        )
    if isinstance(value, values.RadialGradient):
        size = value.size
        if isinstance(size, tuple):
            size = tuple(_compute_length_percentage(item, context) for item in size)
        position = (
            None
            if value.position is None
            else _compute_position(value.position, context)
        )
        return values.RadialGradient(
            value.shape,
            size,
            position,
            _compute_gradient_stops(value.stops, context, False),
            value.interpolation,
            value.repeating,
        )
    if isinstance(value, values.ConicGradient):
        angle = value.angle
        if isinstance(angle, values.Angle):
            angle = values.angle_to_degrees(angle)
        elif isinstance(angle, values.Calc):
            # A ``from`` math function may mix a percentage with an angle;
            # a percentage is a fraction of the full turn.
            angle = _calc.compute(angle, _length_resolver(context), 360.0)
        position = (
            None
            if value.position is None
            else _compute_position(value.position, context)
        )
        return values.ConicGradient(
            angle,
            position,
            _compute_gradient_stops(value.stops, context, True),
            value.interpolation,
            value.repeating,
        )
    return value


def _compute_image_list(value, context):
    return tuple(_compute_image(item, context) for item in value)


def _compute_position_list(value, context):
    return tuple(_compute_position(item, context) for item in value)


def _compute_background_size(value, context):
    return tuple(
        item
        if isinstance(item, str)
        else tuple(_compute_length_percentage(part, context) for part in item)
        for item in value
    )


def _zero_length_percentage(value):
    if isinstance(value, (int, float)):
        return value == 0
    return isinstance(value, values.Percentage) and value.value == 0


def _compute_position_axis(axis, context):
    if isinstance(axis, str):
        if axis in ("left", "top"):
            return values.Percentage(0.0)
        if axis in ("right", "bottom"):
            return values.Percentage(100.0)
        return values.Percentage(50.0)
    if isinstance(axis, tuple):
        edge, offset = axis
        computed = _compute_length_percentage(offset, context)
        if edge in ("left", "top"):
            return computed
        if _zero_length_percentage(computed):
            return values.Percentage(100.0)
        expression = (
            computed.expression
            if isinstance(computed, values.Calc)
            else (_calc.Px(computed) if isinstance(computed, float) else computed)
        )
        calc = values.Calc(("sum", (values.Percentage(100.0), ("negate", expression))))
        return _calc.compute(calc, _length_resolver(context), None)
    return _compute_length_percentage(axis, context)


def _compute_position(value, context):
    return values.Position(
        _compute_position_axis(value.x, context),
        _compute_position_axis(value.y, context),
    )


def _compute_font_size(value, context):
    parent_size = context.parent["font-size"] if context.parent is not None else 16.0
    if (
        context.parent is not None
        and context.parent._font_medium
        and not context.legacy_bitmap_font_sizes
        and _is_default_monospace(context.parent)
        != _is_default_monospace(context.computed)
        # Only these follow the 13px/16px switch in Chrome 158; a math
        # function such as calc(1em + 2px) uses the parent's size as is.
        and (
            (isinstance(value, str) and value in ("larger", "smaller"))
            or isinstance(value, values.Percentage)
            or (isinstance(value, values.Length) and value.unit == "em")
        )
    ):
        parent_size *= (
            13.0 / 16.0 if _is_default_monospace(context.computed) else 16.0 / 13.0
        )
    if isinstance(value, str):
        if value in _ABSOLUTE_SIZES:
            if (
                value == "medium"
                and not context.legacy_bitmap_font_sizes
                and _is_default_monospace(context.computed)
            ):
                return 13.0
            return _ABSOLUTE_SIZES[value]
        if value == "larger":
            return clamp_number(parent_size * 1.2)
        if value == "smaller":
            return clamp_number(parent_size / 1.2)
        raise AssertionError(f"unknown font-size keyword {value!r}")

    def resolve(length):
        # Font-relative units in font-size are relative to the parent's font
        # size and line height.
        computed = {"font-size": parent_size}
        if "writing-mode" in context.computed:
            computed["writing-mode"] = context.computed["writing-mode"]
        if context.parent is not None:
            computed["line-height"] = context.parent["line-height"]
        return length_to_pixels(length, replace(context, computed=computed))

    if isinstance(value, values.Calc):
        # Percentages resolve against the parent's font size here, so a
        # math function always computes to a float.
        return _calc.compute(value, resolve, parent_size)
    if isinstance(value, values.Percentage):
        return clamp_number(parent_size * value.value / 100.0)
    if isinstance(value, values.Length):
        return resolve(value)
    return clamp_number(float(value))


def _is_default_monospace(computed):
    family = computed.get("font-family", ())
    return (
        len(family) == 1
        and isinstance(family[0], values.GenericFamily)
        and family[0].keyword == "monospace"
    )


def _compute_font_weight(value, context):
    parent_weight = context.parent["font-weight"] if context.parent is not None else 400
    if isinstance(value, values.Calc):
        # A number context: no length leaf can have passed type checking.
        return _calc.compute(value, _length_resolver(context), None)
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


def _compute_content_items(items, context):
    element = context.element
    result = []
    for item in items:
        if isinstance(item, values.AttrValue):
            if element is None:
                result.append("")
            else:
                name = _ascii_lower(item.name) if is_html(element) else item.name
                attribute = element.get_attribute(name)
                result.append("" if attribute is None else attribute)
        elif isinstance(item, values.IMAGE_TYPES):
            result.append(_compute_image(item, context))
        else:
            result.append(item)
    return tuple(result)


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
    if isinstance(value, values.ContentWithAlt):
        return values.ContentWithAlt(
            _compute_content_items(value.items, context),
            _compute_content_items(value.alt, context),
        )
    if not isinstance(value, tuple):
        if value == "normal":
            if context.pseudo_element in ("before", "after"):
                return "none"
            return "normal"
        if value == "none" and context.pseudo_element is None:
            return "normal"
        return value
    return _compute_content_items(value, context)


def _compute_counter_reset(value, context):
    if value == "none":
        return "none"
    return tuple(
        (name, None if val is None else _compute_integer(val, context), is_rev)
        for name, val, is_rev in value
    )


def _compute_counter_pairs(value, context):
    if value == "none":
        return "none"
    return tuple((name, _compute_integer(val, context)) for name, val in value)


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


_WIDTH_KEYWORDS = {"thin": 1.0, "medium": 3.0, "thick": 5.0}


def _compute_number(value, context):
    """A ``<number>`` (or a number-typed math function), as is."""
    if isinstance(value, values.Calc):
        return _calc.compute(value, _length_resolver(context), None)
    return value


def _compute_integer(value, context):
    """An ``<integer>``: a math function rounds to the nearest integer,
    ties in the direction of +infinity (CSS Values 4's rule for an
    ``<integer>`` position)."""
    if isinstance(value, values.Calc):
        number = _calc.compute(value, _length_resolver(context), None)
        return math.floor(number + 0.5)
    return value


def _compute_opacity(value, context):
    """``<opacity-value>``: a percentage maps to the number it stands for
    (CSS Color 4: 0% to 0, 100% to 1), and the number is clamped to
    ``[0, 1]``."""
    if isinstance(value, values.Percentage):
        number = value.value / 100.0
    elif isinstance(value, values.Calc):
        # The calc's range is the clamp itself.
        return _calc.compute(value, _length_resolver(context), None)
    else:
        number = value
    if number < 0.0:
        return 0.0
    if number > 1.0:
        return 1.0
    return float(number)


def _compute_outline_width(value, context):
    """``outline-width`` computes as border-width does: the keyword or
    length to pixels, but zero when the style is ``none`` (the border
    rule css-ui-4 points at) or ``auto`` (css-ui-4: "the outline-width
    property is ignored when outline-style is auto", made observable here
    through the computed value, since there is no renderer yet)."""
    style = context.computed.get("outline-style", "none")
    if style in ("none", "auto"):
        return 0.0
    if isinstance(value, str):
        return _WIDTH_KEYWORDS[value]
    if isinstance(value, values.Length):
        return length_to_pixels(value, context)
    return _calc.compute(value, _length_resolver(context), None)


def _compute_outline_color(value, context):
    """``auto`` computes to itself while the style is ``auto`` (it stands
    for the platform's accent color) and to ``currentColor`` otherwise,
    as css-ui-4 resolves it (CSS Color 4 section 15)."""
    if value == "auto":
        if context.computed.get("outline-style", "none") == "auto":
            return "auto"
        return context.color
    return _compute_color(value, context)


def _compute_font_width(value, context):
    """A keyword computes to its table percentage; a percentage computes
    to itself (css-fonts-4: "getComputedStyle() always serializes its
    value as a <percentage>")."""
    if isinstance(value, str):
        return values.Percentage(_FONT_WIDTH_PERCENTAGES[value])
    return value


def _compute_gap(value, context):
    """``normal`` stays a keyword (its used value is 0px here, 1em only
    for multi-column, and used values do not exist yet); a ``<line-width>``
    keyword takes the border-width meaning, and lengths compute to
    pixels."""
    if isinstance(value, str):
        if value == "normal":
            return value
        return _WIDTH_KEYWORDS[value]
    if isinstance(value, values.Length):
        return length_to_pixels(value, context)
    if isinstance(value, values.Calc):
        return _calc.compute(value, _length_resolver(context), None)
    return value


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
    "inline list-item": "list-item",
    "inline flow-root list-item": "flow-root list-item",
}


def _compute_float(value, context):
    if context.computed.get("position") in ("absolute", "fixed"):
        return "none"
    return value


_BLOCKIFYING_CONTAINERS = frozenset({"flex", "inline-flex", "grid", "inline-grid"})


_DISPLAY_OUTSIDE = frozenset({"block", "inline"})
_DISPLAY_INSIDE = frozenset({"flow", "flow-root", "table", "flex", "grid", "ruby"})
# The short forms of "<display-outside> <display-inside>" (CSS Display 3),
# ``(block, inline)`` by inner type.
_DISPLAY_SHORT = {
    "flow": ("block", "inline"),
    "flow-root": ("flow-root", "inline-block"),
    "table": ("table", "inline-table"),
    "flex": ("flex", "inline-flex"),
    "grid": ("grid", "inline-grid"),
    "ruby": ("block ruby", "ruby"),
}
# Prefixed keywords that are specified as written and computed as their
# standard form, as Chrome does.
_DISPLAY_ALIASES = {"-webkit-flex": "flex", "-webkit-inline-flex": "inline-flex"}


def _parse_display(items):
    """One ``display`` keyword, or CSS Display 3's multi-keyword syntax,
    which is stored in its short form."""
    words = []
    for item in _significant(items):
        if not isinstance(item, tokenizer.IdentToken):
            return None
        words.append(_ascii_lower(item.value))
    if len(words) == 1 and (
        words[0] in _DISPLAY_KEYWORDS or words[0] in _DISPLAY_ALIASES
    ):
        return words[0]
    outside = [word for word in words if word in _DISPLAY_OUTSIDE]
    inside = [word for word in words if word in _DISPLAY_INSIDE]
    list_item = words.count("list-item")
    if (
        not words
        or len(outside) + len(inside) + list_item != len(words)
        or len(outside) > 1
        or len(inside) > 1
        or list_item > 1
    ):
        return None
    inner = inside[0] if inside else "flow"
    inline = outside == ["inline"]
    if not list_item:
        return _DISPLAY_SHORT[inner][inline]
    if inner not in ("flow", "flow-root"):
        return None
    parts = ["inline"] if inline else []
    if inner == "flow-root":
        parts.append("flow-root")
    return " ".join((*parts, "list-item"))


def _compute_display(value, context):
    value = _DISPLAY_ALIASES.get(value, value)
    if value in _WEBKIT_BOXES:
        return _compute_webkit_box(value, context)
    if value not in _BLOCKIFY:
        return value
    out_of_flow = context.computed.get("position") in ("absolute", "fixed")
    floating = context.computed.get("float", "none") != "none"
    in_flex_or_grid = (
        context.parent is not None
        and getattr(context.parent, "_layout_display", None) in _BLOCKIFYING_CONTAINERS
    )
    if context.is_root or out_of_flow or floating or in_flex_or_grid:
        return _BLOCKIFY[value]
    return value


_WEBKIT_BOXES = frozenset({"-webkit-box", "-webkit-inline-box"})
_VERTICAL_ORIENTS = frozenset({"vertical", "block-axis"})


def _compute_webkit_box(value, context):
    """``-webkit-box`` and ``-webkit-inline-box``. One that clamps its lines
    (a vertical ``-webkit-box-orient`` and a ``-webkit-line-clamp``) computes
    to ``flow-root`` or ``inline-block``, as in Chrome, and leaves the count
    in ``context.line_clamp``."""
    if value == "-webkit-inline-box" and (
        context.is_root
        or context.computed.get("position") in ("absolute", "fixed")
        or context.computed.get("float", "none") != "none"
        or (
            context.parent is not None
            and getattr(context.parent, "_layout_display", None)
            in _BLOCKIFYING_CONTAINERS
        )
    ):
        value = "-webkit-box"
    clamp = context.computed.get("-webkit-line-clamp", "none")
    if (
        clamp == "none"
        or context.computed.get("-webkit-box-orient") not in _VERTICAL_ORIENTS
    ):
        return value
    context.line_clamp = int(clamp)
    return "flow-root" if value == "-webkit-box" else "inline-block"


# -- Roadmap step 9d: transforms and the common missing properties ----------------


def _parse_transform(items):
    return values.parse_transform_list(items)


def _parse_transform_origin(items):
    return values.parse_transform_origin(items)


def _parse_perspective(items):
    item = _single(items)
    if isinstance(item, tokenizer.IdentToken):
        return "none" if _ascii_lower(item.value) == "none" else None
    if item is not None:
        calc = _calc.parse(item, _calc.LENGTH, minimum=0.0)
        if calc is not None:
            return calc
    value = values.parse_length([item] if item is not None else items)
    if value is None or value.value < 0:
        return None
    return value


def _parse_translate(items):
    """``none | <length-percentage> [<length-percentage> <length>?]?``."""
    components = _significant(items)
    if len(components) == 1 and isinstance(components[0], tokenizer.IdentToken):
        return "none" if _ascii_lower(components[0].value) == "none" else None
    if not 1 <= len(components) <= 3:
        return None
    values_ = []
    for index, component in enumerate(components):
        if index == 2:
            value = values.parse_length([component])
            if isinstance(component, parser.Function):
                value = _calc.parse(component, _calc.LENGTH)
        else:
            value = values.parse_length_percentage([component])
            if isinstance(component, parser.Function):
                value = _calc.parse(component, _calc.LENGTH_PERCENTAGE)
        if value is None:
            return None
        values_.append(value)
    while len(values_) < 3:
        values_.append(values.Length(0.0, "px"))
    return tuple(values_)


def _parse_axis_numbers(components):
    """Three ``<number>`` axis components, or ``None``."""
    if len(components) != 3:
        return None
    axis = []
    for component in components:
        if isinstance(component, tokenizer.NumberToken):
            axis.append(float(component.value))
        elif isinstance(component, parser.Function):
            calc = _calc.parse(component, _calc.NUMBER)
            if calc is None:
                return None
            axis.append(calc)
        else:
            return None
    return tuple(axis)


def _parse_rotate(items):
    """``none | <angle> | [ x | y | z | <number>{3} ] && <angle>``."""
    components = _significant(items)
    if len(components) == 1 and isinstance(components[0], tokenizer.IdentToken):
        return "none" if _ascii_lower(components[0].value) == "none" else None
    if not components:
        return None

    def axis_keyword(component):
        if isinstance(component, tokenizer.IdentToken):
            name = _ascii_lower(component.value)
            if name in ("x", "y", "z"):
                return {
                    "x": (1.0, 0.0, 0.0),
                    "y": (0.0, 1.0, 0.0),
                    "z": (0.0, 0.0, 1.0),
                }[name]
        return None

    def angle(component):
        return values.parse_angle([component])

    def canonical(axis, value):
        # A positive multiple of a principal axis is the same rotation as the
        # unit vector, and serializes as the bare angle or an axis keyword.
        if all(isinstance(item, float) for item in axis):
            x, y, z = axis
            if x == 0 and y == 0 and z > 0:
                axis = (0.0, 0.0, 1.0)
            elif y == 0 and z == 0 and x > 0:
                axis = (1.0, 0.0, 0.0)
            elif x == 0 and z == 0 and y > 0:
                axis = (0.0, 1.0, 0.0)
        return axis, value

    if len(components) == 1:
        value = angle(components[0])
        return None if value is None else canonical((0.0, 0.0, 1.0), value)

    if len(components) == 2:
        first_axis = axis_keyword(components[0])
        if first_axis is not None:
            value = angle(components[1])
            return None if value is None else canonical(first_axis, value)
        second_axis = axis_keyword(components[1])
        if second_axis is not None:
            value = angle(components[0])
            return None if value is None else canonical(second_axis, value)
        return None

    if len(components) == 4:
        # The numbers may come before or after the angle (``&&``).
        axis = _parse_axis_numbers(components[:3])
        value = angle(components[3])
        if axis is not None and value is not None:
            return canonical(axis, value)
        value = angle(components[0])
        axis = _parse_axis_numbers(components[1:])
        if axis is not None and value is not None:
            return canonical(axis, value)
    return None


def _parse_scale(items):
    """``none | [<number> | <percentage>]{1,3}`` with the spec's defaults."""
    components = _significant(items)
    if len(components) == 1 and isinstance(components[0], tokenizer.IdentToken):
        return "none" if _ascii_lower(components[0].value) == "none" else None
    if not 1 <= len(components) <= 3:
        return None
    numbers = []
    for component in components:
        if isinstance(component, tokenizer.NumberToken):
            numbers.append(float(component.value))
        elif isinstance(component, tokenizer.PercentageToken):
            numbers.append(values.Percentage(float(component.value)))
        elif isinstance(component, parser.Function):
            value = _calc.parse(component, _calc.NUMBER_OR_PERCENTAGE)
            if value is None:
                return None
            numbers.append(value)
        else:
            return None
    if len(numbers) == 1:
        numbers.append(numbers[0])
    if len(numbers) == 2:
        numbers.append(1.0)
    return tuple(numbers)


def _parse_ratio(items):
    """``<ratio>``: a non-negative number, optionally ``/`` a second one."""
    components = _significant(items)
    if not 1 <= len(components) <= 3:
        return None
    first = _parse_number(minimum=0.0)([components[0]])
    if first is None:
        return None
    if len(components) == 1:
        return first, 1.0
    if (
        len(components) != 3
        or not isinstance(components[1], tokenizer.DelimToken)
        or components[1].value != "/"
    ):
        return None
    second = _parse_number(minimum=0.0)([components[2]])
    if second is None:
        return None
    return first, second


def _parse_aspect_ratio(items):
    """``auto || <ratio>``; the value keeps ``auto`` and the two numbers."""
    components = _significant(items)
    if not components:
        return None
    if len(components) == 1 and isinstance(components[0], tokenizer.IdentToken):
        return "auto" if _ascii_lower(components[0].value) == "auto" else None
    is_auto = False
    if isinstance(components[0], tokenizer.IdentToken):
        if _ascii_lower(components[0].value) != "auto":
            return None
        is_auto = True
        components = components[1:]
    elif isinstance(components[-1], tokenizer.IdentToken):
        if _ascii_lower(components[-1].value) != "auto":
            return None
        is_auto = True
        components = components[:-1]
    ratio = _parse_ratio(components)
    if ratio is None:
        return None
    return (is_auto, ratio[0], ratio[1])


def _parse_caret_color(items):
    """``auto | <color> [auto | <color>]?`` (css-ui-4)."""
    components = _significant(items)
    if (
        len(components) == 1
        and isinstance(components[0], tokenizer.IdentToken)
        and _ascii_lower(components[0].value) == "auto"
    ):
        return "auto"
    if not 1 <= len(components) <= 2:
        return None
    parts = []
    for index, component in enumerate(components):
        if isinstance(component, tokenizer.IdentToken) and (
            _ascii_lower(component.value) == "auto"
        ):
            # Only the second component may be ``auto``; a lone ``auto`` was
            # handled above (the grammar's first alternative takes no pair).
            if index == 0:
                return None
            parts.append("auto")
            continue
        color = values.parse_color([component])
        if color is None:
            return None
        parts.append(color)
    return tuple(parts)


def _parse_auto_color(items):
    item = _single(items)
    if isinstance(item, tokenizer.IdentToken) and (_ascii_lower(item.value) == "auto"):
        return "auto"
    return values.parse_color([item] if item is not None else items)


def _parse_text_overflow(items):
    """``[clip | ellipsis | <string>]{1,2}``."""
    components = _significant(items)
    if not 1 <= len(components) <= 2:
        return None
    parsed = []
    for component in components:
        if isinstance(component, tokenizer.IdentToken):
            name = _ascii_lower(component.value)
            if name not in ("clip", "ellipsis"):
                return None
            parsed.append(name)
        elif isinstance(component, tokenizer.StringToken):
            parsed.append(("string", component.value))
        else:
            return None
    return tuple(parsed)


def _parse_touch_action(items):
    """``auto | none | [ [pan-x | pan-left | pan-right] || [pan-y | pan-up |
    pan-down] || pinch-zoom ] | manipulation``.

    Pointer Events defines the pan values; the WHATWG Compat Standard adds
    ``pinch-zoom``, which every browser accepts. The value is stored in the
    canonical order: horizontal, vertical, then ``pinch-zoom``.
    """
    components = _significant(items)
    if not components or not all(
        isinstance(component, tokenizer.IdentToken) for component in components
    ):
        return None
    names = [_ascii_lower(component.value) for component in components]
    if len(names) == 1 and names[0] in ("auto", "none", "manipulation"):
        return names[0]
    horizontal = [name for name in names if name in _TOUCH_HORIZONTAL]
    vertical = [name for name in names if name in _TOUCH_VERTICAL]
    pinch = [name for name in names if name == "pinch-zoom"]
    if (
        len(horizontal) > 1
        or len(vertical) > 1
        or len(pinch) > 1
        or len(horizontal) + len(vertical) + len(pinch) != len(names)
    ):
        return None
    return " ".join(horizontal + vertical + pinch)


_TOUCH_HORIZONTAL = frozenset({"pan-x", "pan-left", "pan-right"})
_TOUCH_VERTICAL = frozenset({"pan-y", "pan-up", "pan-down"})


_CONTAINER_NAME_EXCLUDED = CSS_WIDE_KEYWORDS | {
    "default",
    "none",
    "and",
    "not",
    "or",
}


def _parse_container_type(items):
    """``normal | [ [ size | inline-size ] || scroll-state || anchored ]``."""
    components = _significant(items)
    if not components or not all(
        isinstance(item, tokenizer.IdentToken) for item in components
    ):
        return None
    words = [_ascii_lower(item.value) for item in components]
    if words == ["normal"]:
        return "normal"
    if "normal" in words or len(words) != len(set(words)):
        return None
    axis = None
    flags = set()
    for word in words:
        if word in ("size", "inline-size"):
            if axis is not None:
                return None
            axis = word
        elif word in ("scroll-state", "anchored"):
            flags.add(word)
        else:
            return None
    parts = []
    if axis is not None:
        parts.append(axis)
    for flag in ("scroll-state", "anchored"):
        if flag in flags:
            parts.append(flag)
    return " ".join(parts)


def _parse_container_name(items):
    """``none | <custom-ident>+`` (excluding ``none``, ``and``, ``not``, ``or``)."""
    components = _significant(items)
    if not components or not all(
        isinstance(item, tokenizer.IdentToken) for item in components
    ):
        return None
    if len(components) == 1 and _ascii_lower(components[0].value) == "none":
        return "none"
    names = []
    for item in components:
        word = item.value
        if _ascii_lower(word) in _CONTAINER_NAME_EXCLUDED:
            return None
        names.append(word)
    return tuple(names)


def _parse_container_shorthand(items):
    """``<'container-name'> [ / <'container-type'> ]?``."""
    slash_positions = [
        index
        for index, item in enumerate(items)
        if isinstance(item, tokenizer.DelimToken) and item.value == "/"
    ]
    if not slash_positions:
        name = _parse_container_name(items)
        if name is None:
            return None
        return {"container-name": name, "container-type": "normal"}
    if len(slash_positions) != 1:
        return None
    pos = slash_positions[0]
    name = _parse_container_name(items[:pos])
    ctype = _parse_container_type(items[pos + 1 :])
    if name is None or ctype is None:
        return None
    return {"container-name": name, "container-type": ctype}


_WILL_CHANGE_KEYWORDS = frozenset({"scroll-position", "contents"})
_WILL_CHANGE_EXCLUDED = (
    CSS_WIDE_KEYWORDS
    | {"default", "will-change", "none", "all", "auto"}
    | _WILL_CHANGE_KEYWORDS
)


def _parse_will_change(items):
    """``auto | <animateable-feature>#``."""
    components = _significant(items)
    if (
        len(components) == 1
        and isinstance(components[0], tokenizer.IdentToken)
        and _ascii_lower(components[0].value) == "auto"
    ):
        return "auto"
    features = []
    for segment in _comma_layers(items):
        if len(segment) != 1 or not isinstance(segment[0], tokenizer.IdentToken):
            return None
        word = segment[0].value
        lowered = _ascii_lower(word)
        if lowered in _WILL_CHANGE_KEYWORDS:
            features.append(lowered)
            continue
        if lowered in _WILL_CHANGE_EXCLUDED:
            return None
        features.append(word)
    if not features:
        return None
    return tuple(features)


_COLOR_SCHEME_EXCLUDED = CSS_WIDE_KEYWORDS | {"default", "normal", "only"}


def _parse_color_scheme(items):
    """``normal | [ light | dark | <custom-ident> ]+ && only?`` (Color Adjust 1).

    The computed value is ``"normal"`` or the tuple of scheme names in order
    (``light`` and ``dark`` lowercased, custom idents as written), with
    ``"only"`` last when given.
    """
    components = _significant(items)
    if not components or not all(
        isinstance(item, tokenizer.IdentToken) for item in components
    ):
        return None
    words = [item.value for item in components]
    lowered = [_ascii_lower(word) for word in words]
    if lowered == ["normal"]:
        return "normal"
    only = lowered.count("only")
    if only > 1 or (only and lowered[0] != "only" and lowered[-1] != "only"):
        return None
    schemes = []
    for word, low in zip(words, lowered, strict=True):
        if low == "only":
            continue
        if low in ("light", "dark"):
            schemes.append(low)
        elif low in _COLOR_SCHEME_EXCLUDED:
            return None
        else:
            schemes.append(word)
    if not schemes:
        return None
    if only:
        schemes.append("only")
    return tuple(schemes)


_APPEARANCE_KEYWORDS = (
    "none",
    "auto",
    "base",
    "base-select",
    "searchfield",
    "textarea",
    "checkbox",
    "radio",
    "menulist",
    "listbox",
    "meter",
    "progress-bar",
    "button",
    "textfield",
    "menulist-button",
)


_WORD_BREAKS = (
    "normal",
    "break-all",
    "keep-all",
    "manual",
    "auto-phrase",
    "break-word",
)
_OVERFLOW_WRAPS = ("normal", "break-word", "anywhere")
_HYPHENS = ("none", "manual", "auto")
_DIRECTIONS = ("ltr", "rtl")
_UNICODE_BIDIS = (
    "normal",
    "embed",
    "isolate",
    "bidi-override",
    "isolate-override",
    "plaintext",
)
_WRITING_MODES = (
    "horizontal-tb",
    "vertical-rl",
    "vertical-lr",
    "sideways-rl",
    "sideways-lr",
)
_USER_SELECTS = ("auto", "text", "none", "contain", "all")
_RESIZES = ("none", "both", "horizontal", "vertical", "block", "inline")
_TABLE_LAYOUTS = ("auto", "fixed")
_EMPTY_CELLS = ("show", "hide")
_ISOLATIONS = ("auto", "isolate")
_BLEND_MODES = (
    "normal",
    "darken",
    "multiply",
    "color-burn",
    "lighten",
    "screen",
    "color-dodge",
    "overlay",
    "soft-light",
    "hard-light",
    "difference",
    "exclusion",
    "hue",
    "saturation",
    "color",
    "luminosity",
    "plus-lighter",
)
_TRANSFORM_BOXES = ("content-box", "border-box", "fill-box", "stroke-box", "view-box")
_TRANSFORM_STYLES = ("flat", "preserve-3d")
_BACKFACE_VISIBILITIES = ("visible", "hidden")


def _parse_tab_size(items):
    """``<number [0,∞]> | <length [0,∞]>``; a number stays a number."""
    item = _single(items)
    if isinstance(item, tokenizer.NumberToken):
        if item.value < 0:
            return None
        return values.Number(float(item.value))
    if item is not None:
        calc = _calc.parse(item, _calc.NUMBER, minimum=0.0)
        if calc is not None:
            return calc
        calc = _calc.parse(item, _calc.LENGTH, minimum=0.0)
        if calc is not None:
            return calc
    value = values.parse_length([item] if item is not None else items)
    if value is None or value.value < 0:
        return None
    return value


def _compute_tab_size(value, context):
    """A number computes as a number (``values.Number``), a length to px."""
    if isinstance(value, values.Length):
        return length_to_pixels(value, context)
    if isinstance(value, values.Calc):
        if _calc.number_category(value.expression):
            return values.Number(_calc.compute(value, _length_resolver(context), None))
        return _calc.compute(value, _length_resolver(context), None)
    return value


def _compute_transform_function(function, context):
    arguments = tuple(
        _compute_transform_argument(argument, context)
        for argument in function.arguments
    )
    return values.TransformFunction(function.name, arguments)


def _compute_transform_argument(argument, context):
    # A number calc may still hold a length leaf (``calc(1px / 1px)``), so
    # every math function goes through the element's length resolver.
    if isinstance(argument, values.Length):
        return length_to_pixels(argument, context)
    if isinstance(argument, values.Angle):
        return values.angle_to_degrees(argument)
    if isinstance(argument, values.Calc):
        return _calc.compute(argument, _length_resolver(context), None)
    return argument


def _compute_transform(value, context):
    if value == "none":
        return value
    return tuple(_compute_transform_function(function, context) for function in value)


def _compute_transform_origin(value, context):
    position, z = value
    return _compute_position(position, context), _compute_length(z, context)


def _compute_translate(value, context):
    if value == "none":
        return value
    x = _compute_length_percentage(value[0], context)
    y = _compute_length_percentage(value[1], context)
    z = _compute_length(value[2], context)
    return x, y, z


def _compute_rotate(value, context):
    if value == "none":
        return value
    axis, angle = value
    axis = tuple(
        _calc.compute(item, _length_resolver(context), None)
        if isinstance(item, values.Calc)
        else float(item)
        for item in axis
    )
    if isinstance(angle, values.Angle):
        angle = values.angle_to_degrees(angle)
    elif isinstance(angle, values.Calc):
        angle = _calc.compute(angle, _length_resolver(context), None)
    return axis, angle


def _compute_scale_number(value, context):
    if isinstance(value, values.Percentage):
        return value.value / 100.0
    if isinstance(value, values.Calc):
        computed = _calc.compute(value, _length_resolver(context), None)
        if isinstance(computed, values.Percentage):
            return computed.value / 100.0
        return float(computed)
    return float(value)


def _compute_scale(value, context):
    if value == "none":
        return value
    return tuple(_compute_scale_number(item, context) for item in value)


def _compute_aspect_ratio(value, context):
    if value == "auto":
        return value
    is_auto, first, second = value
    return (
        is_auto,
        _compute_scale_number(first, context),
        _compute_scale_number(second, context),
    )


def _compute_caret_color(value, context):
    if value == "auto":
        return value
    return tuple(
        "auto" if item == "auto" else _compute_color(item, context) for item in value
    )


# -- Roadmap step 9e: transitions, animations and @keyframes --------------------


_TRANSITION_BEHAVIORS = ("normal", "allow-discrete")
_ANIMATION_DIRECTIONS = ("normal", "reverse", "alternate", "alternate-reverse")
_ANIMATION_FILL_MODES = ("none", "forwards", "backwards", "both")
_ANIMATION_PLAY_STATES = ("running", "paused")
_ANIMATION_COMPOSITIONS = ("replace", "add", "accumulate")

# A <single-transition-property> and a <keyframes-name> are <custom-ident>s,
# which exclude the CSS-wide keywords, ``default`` and (for these two
# grammars) ``none``.
_NONE_EXCLUDED = _CUSTOM_IDENT_EXCLUDED | {"none"}


def _parse_time_component(item, minimum=None):
    """One ``<time>`` component (no unitless zero), math included."""
    if isinstance(item, tokenizer.DimensionToken):
        unit = _ascii_lower(item.unit)
        if unit not in values.TIME_UNITS:
            return None
        number = float(item.value)
        if minimum is not None and number < minimum:
            return None
        return values.Time(number, unit)
    if isinstance(item, parser.Function):
        return _calc.parse(item, _calc.TIME, minimum=minimum)
    return None


def _parse_time_list(minimum=None):
    def parse(items):
        result = []
        for segment in _comma_layers(items):
            if len(segment) != 1:
                return None
            value = _parse_time_component(segment[0], minimum)
            if value is None:
                return None
            result.append(value)
        return tuple(result)

    return parse


def _parse_transition_property(items):
    segments = _comma_layers(items)
    if len(segments) == 1 and len(segments[0]) == 1:
        item = segments[0][0]
        if (
            isinstance(item, tokenizer.IdentToken)
            and _ascii_lower(item.value) == "none"
        ):
            return ("none",)
    result = []
    for segment in segments:
        if len(segment) != 1 or not isinstance(segment[0], tokenizer.IdentToken):
            return None
        name = segment[0].value
        lowered = _ascii_lower(name)
        if lowered in _NONE_EXCLUDED:
            return None
        # ``all`` is a keyword, not a <custom-ident>, so its spelling is
        # case-insensitive; every other name stays as written.
        result.append("all" if lowered == "all" else name)
    return tuple(result)


def _parse_keyword_list(keywords):
    def parse(items):
        result = []
        for segment in _comma_layers(items):
            if len(segment) != 1 or not isinstance(segment[0], tokenizer.IdentToken):
                return None
            name = _ascii_lower(segment[0].value)
            if name not in keywords:
                return None
            result.append(name)
        return tuple(result)

    return parse


def _parse_easing_list(items):
    result = []
    for segment in _comma_layers(items):
        if len(segment) != 1:
            return None
        value = values.parse_easing_function(segment[0])
        if value is None:
            return None
        result.append(value)
    return tuple(result)


def _parse_animation_name_item(item):
    if isinstance(item, tokenizer.IdentToken):
        name = _ascii_lower(item.value)
        if name == "none":
            return None
        if name in _CUSTOM_IDENT_EXCLUDED:
            return _MISSING
        return item.value
    if isinstance(item, tokenizer.StringToken):
        return item.value if item.value else _MISSING
    return _MISSING


def _parse_animation_name(items):
    result = []
    for segment in _comma_layers(items):
        if len(segment) != 1:
            return None
        value = _parse_animation_name_item(segment[0])
        if value is _MISSING:
            return None
        result.append(value)
    return tuple(result)


def _parse_iteration_count_item(item):
    if isinstance(item, tokenizer.IdentToken):
        if _ascii_lower(item.value) == "infinite":
            return "infinite"
        return _MISSING
    if isinstance(item, tokenizer.NumberToken):
        if item.value < 0:
            return _MISSING
        return int(item.value) if item.is_integer else float(item.value)
    if isinstance(item, parser.Function):
        value = _calc.parse(item, _calc.NUMBER, minimum=0.0)
        return _MISSING if value is None else value
    return _MISSING


def _parse_iteration_count(items):
    result = []
    for segment in _comma_layers(items):
        if len(segment) != 1:
            return None
        value = _parse_iteration_count_item(segment[0])
        if value is _MISSING:
            return None
        result.append(value)
    return tuple(result)


def _parse_animation_duration_item(item):
    if isinstance(item, tokenizer.IdentToken) and _ascii_lower(item.value) == "auto":
        return "auto"
    return _parse_time_component(item, minimum=0.0)


def _parse_animation_duration(items):
    result = []
    for segment in _comma_layers(items):
        if len(segment) != 1:
            return None
        value = _parse_animation_duration_item(segment[0])
        if value is None:
            return None
        result.append(value)
    return tuple(result)


def _shorthand_time(component, duration_free, delay_free):
    """Place one ``<time>`` of a ``transition`` or ``animation`` item.

    Returns ``None`` when ``component`` is not a time, ``_MISSING`` when it
    is one with no free slot, else ``("duration", value)`` or
    ``("delay", value)``. The duration grammar is ``<time [0,inf]>``, so the
    first time goes there only when it fits: a negative literal can only be
    the delay (``transition: -1s`` delays by one second, as in browsers),
    while a math function is parsed with the duration's range and clamped,
    exactly as the longhand stores it.
    """
    time = _parse_time_component(component)
    if time is None:
        return None
    if duration_free:
        duration = _parse_time_component(component, minimum=0.0)
        if duration is not None:
            return ("duration", duration)
    if delay_free:
        return ("delay", time)
    return _MISSING


def _parse_single_transition(segment, total_segments):
    """One ``<single-transition>`` (CSS Transitions 2 section 2.6).

    The first time is the duration and the second the delay, except that a
    negative time cannot be a duration (see :func:`_shorthand_time`); an ident that
    matches an easing keyword is the timing function while that is unset,
    then a property name, so ``transition: ease 1s`` is the timing function
    with the default property list.
    """
    prop = duration = timing = delay = behavior = _MISSING
    for component in segment:
        slot = _shorthand_time(component, duration is _MISSING, delay is _MISSING)
        if slot is not None:
            if slot is _MISSING:
                return None
            if slot[0] == "duration":
                duration = slot[1]
            else:
                delay = slot[1]
            continue
        easing = values.parse_easing_function(component)
        if easing is not None:
            if timing is _MISSING:
                timing = easing
                continue
            if not isinstance(component, tokenizer.IdentToken):
                # A function cannot be a property name; an ident can, and
                # falls through (``transition: 1s ease step-start``).
                return None
        if isinstance(component, tokenizer.IdentToken):
            name = _ascii_lower(component.value)
            if name == "none":
                # Valid as the property only in a one-item list (CSS
                # Transitions 1 section 2.5); the other values may follow.
                if total_segments != 1 or prop is not _MISSING:
                    return None
                prop = "none"
                continue
            if name in _TRANSITION_BEHAVIORS and behavior is _MISSING:
                behavior = name
                continue
            if prop is _MISSING and name not in _NONE_EXCLUDED:
                prop = "all" if name == "all" else component.value
                continue
        return None
    return (
        "all" if prop is _MISSING else prop,
        values.Time(0.0, "s") if duration is _MISSING else duration,
        "ease" if timing is _MISSING else timing,
        values.Time(0.0, "s") if delay is _MISSING else delay,
        "normal" if behavior is _MISSING else behavior,
    )


def _parse_transition(items):
    segments = _comma_layers(items)
    if not segments or any(not segment for segment in segments):
        return None
    if len(segments) > 1:
        # ``none`` is a <single-transition-property> only in a one-item list.
        for segment in segments:
            if (
                len(segment) == 1
                and isinstance(segment[0], tokenizer.IdentToken)
                and _ascii_lower(segment[0].value) == "none"
            ):
                return None
    parsed = [_parse_single_transition(segment, len(segments)) for segment in segments]
    if any(item is None for item in parsed):
        return None
    return {
        "transition-property": tuple(item[0] for item in parsed),
        "transition-duration": tuple(item[1] for item in parsed),
        "transition-timing-function": tuple(item[2] for item in parsed),
        "transition-delay": tuple(item[3] for item in parsed),
        "transition-behavior": tuple(item[4] for item in parsed),
    }


def _parse_single_animation(segment):
    """One ``<single-animation>`` (CSS Animations 1 section 4.9 and 2).

    A keyword belongs to a non-name property while that property is unset
    and to the animation name otherwise, which is the spec's disambiguation
    rule (``animation: 3s none backwards`` has fill-mode ``none`` and name
    ``backwards``).
    """
    name = duration = timing = delay = iteration = _MISSING
    direction = fill = play = _MISSING
    for component in segment:
        slot = _shorthand_time(component, duration is _MISSING, delay is _MISSING)
        if slot is not None:
            if slot is _MISSING:
                return None
            if slot[0] == "duration":
                duration = slot[1]
            else:
                delay = slot[1]
            continue
        if isinstance(component, tokenizer.IdentToken):
            word = _ascii_lower(component.value)
            if word == "auto":
                if duration is _MISSING:
                    duration = "auto"
                    continue
            elif word == "infinite":
                if iteration is _MISSING:
                    iteration = "infinite"
                    continue
            elif word in _ANIMATION_DIRECTIONS and direction is _MISSING:
                direction = word
                continue
            elif word in _ANIMATION_FILL_MODES and fill is _MISSING:
                fill = word
                continue
            elif word in _ANIMATION_PLAY_STATES and play is _MISSING:
                play = word
                continue
            easing = values.parse_easing_function(component)
            if easing is not None and timing is _MISSING:
                timing = easing
                continue
            value = _parse_animation_name_item(component)
            if value is not _MISSING and name is _MISSING:
                name = value
                continue
            return None
        if isinstance(component, tokenizer.StringToken):
            value = _parse_animation_name_item(component)
            if value is not _MISSING and name is _MISSING:
                name = value
                continue
            return None
        if isinstance(component, parser.Function):
            easing = values.parse_easing_function(component)
            if easing is not None:
                if timing is not _MISSING:
                    return None
                timing = easing
                continue
            value = _parse_iteration_count_item(component)
            if value is not _MISSING and iteration is _MISSING:
                iteration = value
                continue
            return None
        if isinstance(component, tokenizer.NumberToken):
            value = _parse_iteration_count_item(component)
            if value is not _MISSING and iteration is _MISSING:
                iteration = value
                continue
            return None
        return None
    return (
        None if name is _MISSING else name,
        "auto" if duration is _MISSING else duration,
        "ease" if timing is _MISSING else timing,
        values.Time(0.0, "s") if delay is _MISSING else delay,
        1 if iteration is _MISSING else iteration,
        "normal" if direction is _MISSING else direction,
        "none" if fill is _MISSING else fill,
        "running" if play is _MISSING else play,
    )


def _parse_animation(items):
    segments = _comma_layers(items)
    if not segments or any(not segment for segment in segments):
        return None
    parsed = [_parse_single_animation(segment) for segment in segments]
    if any(item is None for item in parsed):
        return None
    # ``animation-composition`` is not in the shorthand grammar but the
    # shorthand resets it to its initial value.
    return {
        "animation-name": tuple(item[0] for item in parsed),
        "animation-duration": tuple(item[1] for item in parsed),
        "animation-timing-function": tuple(item[2] for item in parsed),
        "animation-delay": tuple(item[3] for item in parsed),
        "animation-iteration-count": tuple(item[4] for item in parsed),
        "animation-direction": tuple(item[5] for item in parsed),
        "animation-fill-mode": tuple(item[6] for item in parsed),
        "animation-play-state": tuple(item[7] for item in parsed),
        "animation-composition": ("replace",) * len(parsed),
    }


def _compute_time(value, context):
    if isinstance(value, values.Calc):
        return _calc.compute(value, _length_resolver(context), None)
    if isinstance(value, values.Time):
        return values.time_to_seconds(value)
    return value


def _compute_time_list(value, context):
    return tuple(_compute_time(item, context) for item in value)


def _compute_number_list(value, context):
    return tuple(_compute_number(item, context) for item in value)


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


# The functions that are replaced at computed-value time.
_SUBSTITUTION_FUNCTIONS = frozenset({"var", "env"})

# The UA-defined environment variables (CSS Environment Variables 1). There is
# no notch or overlay here, so the safe-area insets are zero.
_ENVIRONMENT = {
    f"safe-area-inset-{side}": tuple(parser.parse_component_value_list("0px"))
    for side in ("top", "right", "bottom", "left")
}


def _split_env(item):
    """Split ``env( <custom-ident> <integer>* , <declaration-value>? )``.

    Returns ``(name, indices, fallback)``, with ``fallback`` ``None`` when
    there is no comma, or ``None`` for a malformed ``env()``.
    """
    name = None
    indices = 0
    arguments = item.arguments
    for position, argument in enumerate(arguments):
        if argument.type == "whitespace":
            continue
        if isinstance(argument, tokenizer.CommaToken):
            if name is None:
                return None
            return name, indices, arguments[position + 1 :]
        if name is None:
            if not isinstance(argument, tokenizer.IdentToken):
                return None
            name = argument.value
            lowered = _ascii_lower(name)
            if lowered in CSS_WIDE_KEYWORDS or lowered == "default":
                return None
        else:
            if not (
                isinstance(argument, tokenizer.NumberToken)
                and argument.is_integer
                and argument.value >= 0
            ):
                return None
            indices += 1
    return None if name is None else (name, indices, None)


def _valid_var_syntax(items):
    """Whether every ``var()`` and ``env()`` in ``items`` follows its grammar.

    Walks the tree with an explicit stack, fallbacks included. Hostile nesting
    cannot raise ``RecursionError``.
    """
    stack = [items]
    while stack:
        current = stack.pop()
        for item in current:
            if isinstance(item, parser.Function):
                function = _ascii_lower(item.name)
                if function == "var" and _var_name(item) is None:
                    return False
                if function == "env" and _split_env(item) is None:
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
    """Replace every ``var()`` and ``env()``, returning ``(values, size)``.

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
        elif isinstance(item, parser.Function) and _ascii_lower(item.name) == "env":
            parts = _split_env(item)
            if parts is None:
                return None
            name, indices, fallback = parts
            # Names are case-sensitive, and the safe-area insets take no
            # indices; anything else is unknown here.
            values = None if indices else _ENVIRONMENT.get(name)
            if values is None:
                if fallback is None:
                    return None
                stack.append([fallback, 0, target, None])
            else:
                total += len(values)
                if total > limit:
                    return None
                target.extend(values)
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
    "-webkit-box",
    "-webkit-inline-box",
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
_FLOATS = ("none", "left", "right", "inline-start", "inline-end")
_CLEARS = ("none", "left", "right", "both", "inline-start", "inline-end")
_VISIBILITIES = ("visible", "hidden", "collapse")
_BOX_SIZINGS = ("content-box", "border-box")
# "overlay" is the legacy spelling of "auto" (CSS Overflow 3).
_OVERFLOWS = ("visible", "hidden", "clip", "scroll", "auto", "overlay")


def _compute_overflow(value, context):
    return "auto" if value == "overlay" else value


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
# The outline styles (CSS UI 4 section 3.3): auto plus the border line
# styles except hidden, which is not a legal outline style.
_OUTLINE_STYLES = (
    "auto",
    *(style for style in _BORDER_STYLES if style != "hidden"),
)
_TEXT_ALIGNS = (
    "start",
    "end",
    "left",
    "right",
    "center",
    "justify",
    "match-parent",
    # Alignment that also moves block descendants (HTML 15.3.3 "align
    # descendants"): what ``<center>`` and ``<div align>`` compute to.
    "-webkit-left",
    "-webkit-right",
    "-webkit-center",
)
_TEXT_TRANSFORMS = (
    "none",
    "capitalize",
    "uppercase",
    "lowercase",
    "full-width",
)
_TEXT_DECORATION_STYLES = ("solid", "double", "dotted", "dashed", "wavy")
# The six old ``white-space`` keywords as ``(white-space-collapse,
# text-wrap-mode)`` pairs (CSS Text 4).
_WHITE_SPACE_KEYWORDS = {
    "normal": ("collapse", "wrap"),
    "pre": ("preserve", "nowrap"),
    "nowrap": ("collapse", "nowrap"),
    "pre-wrap": ("preserve", "wrap"),
    "pre-line": ("preserve-breaks", "wrap"),
    "break-spaces": ("break-spaces", "wrap"),
}
_WHITE_SPACE_COLLAPSES = ("collapse", "preserve", "preserve-breaks", "break-spaces")
_TEXT_WRAP_MODES = ("wrap", "nowrap")
_TEXT_WRAP_STYLES = ("auto", "balance", "pretty", "stable")
_BOX_ORIENTS = ("horizontal", "vertical", "inline-axis", "block-axis")
_LIST_STYLE_POSITIONS = ("inside", "outside")
_OBJECT_FITS = ("fill", "contain", "cover", "none", "scale-down")
_CAPTION_SIDES = ("top", "bottom", "inline-start", "inline-end")
_BORDER_COLLAPSES = ("collapse", "separate")


# -- Roadmap step 9f: grid layout --------------------------------------------------

_GRID_LINE_EXCLUDED = _CUSTOM_IDENT_EXCLUDED | {"span", "auto"}
_GRID_TRACK_KEYWORDS = frozenset({"min-content", "max-content", "auto"})
_ASCII_WHITESPACE = frozenset(" \t\n\r\f")


def _is_ident_codepoint(ch: str) -> bool:
    code = ord(ch)
    return (
        code >= 0x80
        or ("a" <= ch <= "z")
        or ("A" <= ch <= "Z")
        or ("0" <= ch <= "9")
        or ch == "_"
        or ch == "-"
    )


def _parse_line_names(item):
    """Parse ``[ <custom-ident>* ]``; return ``tuple[str, ...]`` or ``None``."""
    if not isinstance(item, parser.SimpleBlock) or item.type != "[]":
        return None
    names = []
    for inner in item.content:
        if isinstance(inner, tokenizer.WhitespaceToken):
            continue
        if not isinstance(inner, tokenizer.IdentToken):
            return None
        if _ascii_lower(inner.value) in _GRID_LINE_EXCLUDED:
            return None
        names.append(inner.value)
    return tuple(names)


def _parse_positive_int_or_calc(item):
    """Parse ``<integer [1,∞]>`` (literal int >= 1 or NUMBER Calc)."""
    if isinstance(item, tokenizer.NumberToken):
        if item.is_integer and item.value >= 1:
            return int(item.value)
        return None
    if isinstance(item, parser.Function):
        return _calc.parse(item, _calc.NUMBER, minimum=1.0)
    return None


def _parse_non_negative_length_percentage(item):
    """Parse ``<length-percentage [0,∞]>`` from one component value."""
    if isinstance(item, parser.Function):
        return _calc.parse(item, _calc.LENGTH_PERCENTAGE, minimum=0.0)
    value = values.parse_length_percentage([item])
    if value is None or value.value < 0:
        return None
    return value


def _parse_track_breadth(item, *, allow_flex: bool):
    """Parse ``<track-breadth>`` (or ``<inflexible-breadth>`` when not allow_flex)."""
    if isinstance(item, tokenizer.IdentToken):
        name = _ascii_lower(item.value)
        return name if name in _GRID_TRACK_KEYWORDS else None
    if isinstance(item, tokenizer.DimensionToken):
        unit = _ascii_lower(item.unit)
        if unit == "fr":
            if not allow_flex:
                return None
            number = float(item.value)
            if number < 0.0:
                return None
            return values.Flex(number)
        return _parse_non_negative_length_percentage(item)
    if isinstance(item, parser.Function):
        context = (
            _calc.LENGTH_PERCENTAGE_OR_FLEX if allow_flex else _calc.LENGTH_PERCENTAGE
        )
        return _calc.parse(item, context, minimum=0.0)
    return _parse_non_negative_length_percentage(item)


def _parse_track_size(item):
    """Parse ``<track-size>``."""
    if isinstance(item, parser.Function):
        name = _ascii_lower(item.name)
        if name == "minmax":
            segments = _comma_layers(item.arguments)
            if len(segments) != 2 or len(segments[0]) != 1 or len(segments[1]) != 1:
                return None
            min_b = _parse_track_breadth(segments[0][0], allow_flex=False)
            if min_b is None:
                return None
            max_b = _parse_track_breadth(segments[1][0], allow_flex=True)
            if max_b is None:
                return None
            return values.TrackMinMax(min_b, max_b)
        if name == "fit-content":
            args = _significant(item.arguments)
            if len(args) != 1:
                return None
            limit = _parse_non_negative_length_percentage(args[0])
            if limit is None:
                return None
            return values.TrackFitContent(limit)
    return _parse_track_breadth(item, allow_flex=True)


def _is_fixed_breadth(value) -> bool:
    if isinstance(value, (values.Length, values.Percentage)):
        return True
    if isinstance(value, values.Calc):
        return not _calc.is_flex(value)
    return False


def _is_fixed_size(value) -> bool:
    if _is_fixed_breadth(value):
        return True
    if isinstance(value, values.TrackMinMax):
        return _is_fixed_breadth(value.min) or _is_fixed_breadth(value.max)
    return False


def _parse_track_list(items, *, allow_repeat=True, allow_auto_repeat=True):
    """Parse ``<track-list>``, ``<auto-track-list>``, or ``<explicit-track-list>``."""
    if not items:
        return None
    line_names = []
    tracks = []
    idx = 0
    n = len(items)
    saw_auto_repeat = False
    all_fixed = True

    while idx < n:
        names = _parse_line_names(items[idx])
        if names is not None:
            line_names.append(names)
            idx += 1
        else:
            line_names.append(())
        if idx >= n:
            if not tracks:
                return None
            break
        item = items[idx]
        if isinstance(item, parser.Function) and _ascii_lower(item.name) == "repeat":
            if not allow_repeat:
                return None
            segments = _comma_layers(item.arguments)
            if len(segments) != 2 or len(segments[0]) != 1 or not segments[1]:
                return None
            rep_arg = segments[0][0]
            if isinstance(rep_arg, tokenizer.IdentToken):
                rep_kw = _ascii_lower(rep_arg.value)
                if rep_kw not in ("auto-fill", "auto-fit"):
                    return None
                if not allow_auto_repeat or saw_auto_repeat:
                    return None
                saw_auto_repeat = True
                count = rep_kw
                inner = _parse_track_list(
                    segments[1], allow_repeat=False, allow_auto_repeat=False
                )
                if inner is None:
                    return None
                if not all(_is_fixed_size(t) for t in inner.tracks):
                    return None
            else:
                count = _parse_positive_int_or_calc(rep_arg)
                if count is None:
                    return None
                inner = _parse_track_list(
                    segments[1], allow_repeat=False, allow_auto_repeat=False
                )
                if inner is None:
                    return None
                if not all(_is_fixed_size(t) for t in inner.tracks):
                    all_fixed = False
            tracks.append(values.TrackRepeat(count, inner))
        else:
            ts = _parse_track_size(item)
            if ts is None:
                return None
            if not _is_fixed_size(ts):
                all_fixed = False
            tracks.append(ts)
        idx += 1

    if not tracks:
        return None
    if len(line_names) == len(tracks):
        line_names.append(())
    if saw_auto_repeat and not all_fixed:
        return None
    return values.GridTrackList(tuple(line_names), tuple(tracks))


def _parse_subgrid(items):
    """Parse ``<line-name-list>?`` after the ``subgrid`` keyword."""
    if not items:
        return values.GridSubgrid(())
    entries = []
    saw_auto_fill = False
    for item in items:
        names = _parse_line_names(item)
        if names is not None:
            entries.append(names)
            continue
        if isinstance(item, parser.Function) and _ascii_lower(item.name) == "repeat":
            segments = _comma_layers(item.arguments)
            if len(segments) != 2 or len(segments[0]) != 1 or not segments[1]:
                return None
            rep_arg = segments[0][0]
            if isinstance(rep_arg, tokenizer.IdentToken):
                if _ascii_lower(rep_arg.value) != "auto-fill" or saw_auto_fill:
                    return None
                saw_auto_fill = True
                count = "auto-fill"
            else:
                count = _parse_positive_int_or_calc(rep_arg)
                if count is None:
                    return None
            inner_names = []
            for inner_item in segments[1]:
                parsed_names = _parse_line_names(inner_item)
                if parsed_names is None:
                    return None
                inner_names.append(parsed_names)
            entries.append(values.TrackRepeat(count, tuple(inner_names)))
            continue
        return None
    return values.GridSubgrid(tuple(entries))


def _parse_grid_template_tracks(items):
    """Parse ``none | <track-list> | <auto-track-list> | subgrid <line-name-list>?``."""
    items = _significant(items)
    if not items:
        return None
    first = items[0]
    if isinstance(first, tokenizer.IdentToken):
        kw = _ascii_lower(first.value)
        if kw == "none" and len(items) == 1:
            return "none"
        if kw == "subgrid":
            return _parse_subgrid(items[1:])
    return _parse_track_list(items, allow_repeat=True, allow_auto_repeat=True)


def _tokenize_area_string(text: str):
    """Tokenize one ``grid-template-areas`` string (CSS Grid 2 §7.3)."""
    tokens = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch in _ASCII_WHITESPACE:
            i += 1
            while i < n and text[i] in _ASCII_WHITESPACE:
                i += 1
        elif ch == ".":
            i += 1
            while i < n and text[i] == ".":
                i += 1
            tokens.append(".")
        elif _is_ident_codepoint(ch):
            start = i
            i += 1
            while i < n and _is_ident_codepoint(text[i]):
                i += 1
            tokens.append(text[start:i])
        else:
            return None
    return tokens


def _parse_grid_template_areas(items):
    """Parse ``none | <string>+`` with rectangular area validation."""
    items = _significant(items)
    if len(items) == 1 and isinstance(items[0], tokenizer.IdentToken):
        return "none" if _ascii_lower(items[0].value) == "none" else None
    if not items:
        return None
    rows = []
    num_cols = None
    # Track [min_r, max_r, min_c, max_c, count] per area name in O(rows * cols).
    bounds = {}
    for row_idx, item in enumerate(items):
        if not isinstance(item, tokenizer.StringToken):
            return None
        row = _tokenize_area_string(item.value)
        if not row:
            return None
        if num_cols is None:
            num_cols = len(row)
        elif len(row) != num_cols:
            return None
        for col_idx, cell in enumerate(row):
            if cell == ".":
                continue
            info = bounds.get(cell)
            if info is None:
                bounds[cell] = [row_idx, row_idx, col_idx, col_idx, 1]
            else:
                if row_idx < info[0]:
                    info[0] = row_idx
                elif row_idx > info[1]:
                    info[1] = row_idx
                if col_idx < info[2]:
                    info[2] = col_idx
                elif col_idx > info[3]:
                    info[3] = col_idx
                info[4] += 1
        rows.append(" ".join(row))
    for min_r, max_r, min_c, max_c, count in bounds.values():
        if count != (max_r - min_r + 1) * (max_c - min_c + 1):
            return None
    return tuple(rows)


def _parse_grid_auto_tracks(items):
    """Parse ``<track-size>+`` for ``grid-auto-columns`` / ``grid-auto-rows``."""
    items = _significant(items)
    if not items:
        return None
    tracks = []
    for item in items:
        ts = _parse_track_size(item)
        if ts is None:
            return None
        tracks.append(ts)
    return tuple(tracks)


def _parse_grid_auto_flow(items):
    """Parse ``[ row | column ] || dense``."""
    items = _significant(items)
    if not (1 <= len(items) <= 2):
        return None
    axis = None
    dense = False
    for item in items:
        if not isinstance(item, tokenizer.IdentToken):
            return None
        kw = _ascii_lower(item.value)
        if kw in ("row", "column"):
            if axis is not None:
                return None
            axis = kw
        elif kw == "dense":
            if dense:
                return None
            dense = True
        else:
            return None
    if axis == "column":
        return "column dense" if dense else "column"
    return "dense" if dense else "row"


def _parse_grid_line(items):
    """Parse ``<grid-line>``."""
    items = _significant(items)
    if not items or len(items) > 3:
        return None
    if len(items) == 1:
        item = items[0]
        if isinstance(item, tokenizer.IdentToken):
            kw = _ascii_lower(item.value)
            if kw == "auto":
                return "auto"
            if kw in _GRID_LINE_EXCLUDED:
                return None
            return values.GridLine(False, None, item.value)
        if isinstance(item, tokenizer.NumberToken):
            if not item.is_integer or item.value == 0:
                return None
            return values.GridLine(False, int(item.value), None)
        if isinstance(item, parser.Function):
            calc = _calc.parse(item, _calc.NUMBER)
            return values.GridLine(False, calc, None) if calc is not None else None
        return None

    # Check if ``span`` is present: in 2- or 3-token forms it must be first or last.
    span_first = (
        isinstance(items[0], tokenizer.IdentToken)
        and _ascii_lower(items[0].value) == "span"
    )
    span_last = (
        isinstance(items[-1], tokenizer.IdentToken)
        and _ascii_lower(items[-1].value) == "span"
    )
    if span_first and span_last:
        return None
    if span_first or span_last:
        rest = items[1:] if span_first else items[:-1]
        integer = None
        ident = None
        for part in rest:
            if isinstance(part, tokenizer.IdentToken):
                if ident is not None or _ascii_lower(part.value) in _GRID_LINE_EXCLUDED:
                    return None
                ident = part.value
            else:
                if integer is not None:
                    return None
                integer = _parse_positive_int_or_calc(part)
                if integer is None:
                    return None
        if integer == 1 and ident is not None:
            integer = None
        return values.GridLine(True, integer, ident)

    # Without ``span``, only 2 items are possible: ``<integer != 0> && <custom-ident>``.
    if len(items) != 2:
        return None
    integer = None
    ident = None
    for part in items:
        if isinstance(part, tokenizer.IdentToken):
            if ident is not None or _ascii_lower(part.value) in _GRID_LINE_EXCLUDED:
                return None
            ident = part.value
        elif isinstance(part, tokenizer.NumberToken):
            if integer is not None or not part.is_integer or part.value == 0:
                return None
            integer = int(part.value)
        elif isinstance(part, parser.Function):
            if integer is not None:
                return None
            integer = _calc.parse(part, _calc.NUMBER)
            if integer is None:
                return None
        else:
            return None
    if integer is None or ident is None:
        return None
    return values.GridLine(False, integer, ident)


def _is_custom_ident_grid_line(value) -> bool:
    return (
        isinstance(value, values.GridLine)
        and not value.span
        and value.integer is None
        and value.ident is not None
    )


def _compute_track_breadth(value, context):
    if isinstance(value, values.Length):
        return length_to_pixels(value, context)
    if isinstance(value, values.Flex):
        return values.Flex(value.value + 0.0)
    if isinstance(value, values.Calc):
        if _calc.is_flex(value):
            return values.Flex(_calc.compute(value, _length_resolver(context), None))
        return _calc.compute(value, _length_resolver(context), None)
    return value


def _compute_track_size(value, context):
    if isinstance(value, values.TrackMinMax):
        return values.TrackMinMax(
            _compute_track_breadth(value.min, context),
            _compute_track_breadth(value.max, context),
        )
    if isinstance(value, values.TrackFitContent):
        return values.TrackFitContent(_compute_length_percentage(value.limit, context))
    return _compute_track_breadth(value, context)


def _compute_repeat_count(count, context):
    if isinstance(count, values.Calc):
        return _compute_integer(count, context)
    return count


def _compute_track_list(value, context):
    if value == "none":
        return "none"
    if isinstance(value, values.GridSubgrid):
        entries = []
        changed = False
        for entry in value.line_names:
            if isinstance(entry, values.TrackRepeat):
                count = _compute_repeat_count(entry.count, context)
                if count is not entry.count:
                    changed = True
                entries.append(values.TrackRepeat(count, entry.tracks))
            else:
                entries.append(entry)
        return values.GridSubgrid(tuple(entries)) if changed else value
    tracks = []
    for item in value.tracks:
        if isinstance(item, values.TrackRepeat):
            count = _compute_repeat_count(item.count, context)
            inner = _compute_track_list(item.tracks, context)
            tracks.append(values.TrackRepeat(count, inner))
        else:
            tracks.append(_compute_track_size(item, context))
    return values.GridTrackList(value.line_names, tuple(tracks))


def _compute_grid_auto_tracks(value, context):
    return tuple(_compute_track_size(item, context) for item in value)


def _compute_grid_line(value, context):
    if value == "auto":
        return "auto"
    if isinstance(value.integer, values.Calc):
        n = _compute_integer(value.integer, context)
        if not value.span and n == 0:
            n = 1
        if value.span and value.ident is not None and n == 1:
            n = None
        return values.GridLine(value.span, n, value.ident)
    return value


def _build_longhands():
    props = {}

    def add(prop):
        props[prop.name] = prop

    add(
        _property(
            "display",
            False,
            "inline",
            _parse_display,
            _compute_display,
        )
    )
    add(_property("position", False, "static", _keyword_set(*_POSITIONS)))
    add(_property("float", False, "none", _keyword_set(*_FLOATS), _compute_float))
    add(_property("clear", False, "none", _keyword_set(*_CLEARS)))
    add(_property("visibility", True, "visible", _keyword_set(*_VISIBILITIES)))
    add(_property("box-sizing", False, "content-box", _keyword_set(*_BOX_SIZINGS)))
    add(
        _property(
            "overflow-x",
            False,
            "visible",
            _keyword_set(*_OVERFLOWS),
            _compute_overflow,
        )
    )
    add(
        _property(
            "overflow-y",
            False,
            "visible",
            _keyword_set(*_OVERFLOWS),
            _compute_overflow,
        )
    )

    size = _length_percentage(
        allow_auto=True,
        allow_negative=False,
        keywords=(
            "min-content",
            "max-content",
            "fit-content",
            *_STRETCH_KEYWORDS,
            *_SIZE_ALIASES,
        ),
    )
    max_size = _length_percentage(
        allow_negative=False,
        keywords=(
            "none",
            "min-content",
            "max-content",
            "fit-content",
            *_STRETCH_KEYWORDS,
            *_SIZE_ALIASES,
        ),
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
            "background-image",
            False,
            ("none",),
            _parse_background_image,
            _compute_image_list,
        )
    )
    for axis, edges in (("x", ("left", "right")), ("y", ("top", "bottom"))):
        add(
            _property(
                f"background-position-{axis}",
                False,
                (values.Percentage(0.0),),
                _position_axis_parser(edges),
                _compute_position_axis_list,
            )
        )
    add(
        _property(
            "background-size",
            False,
            (("auto", "auto"),),
            _parse_background_size,
            _compute_background_size,
        )
    )
    add(
        _property(
            "background-repeat",
            False,
            (("repeat", "repeat"),),
            _parse_background_repeat,
        )
    )
    add(
        _property(
            "background-attachment",
            False,
            ("scroll",),
            _parse_background_attachment,
        )
    )
    add(
        _property(
            "background-origin",
            False,
            ("padding-box",),
            _parse_background_origin,
        )
    )
    add(
        _property(
            "background-clip",
            False,
            ("border-box",),
            _parse_background_clip,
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
    add(
        _property(
            "text-align",
            True,
            "start",
            _keyword_set(*_TEXT_ALIGNS),
            _compute_text_align,
        )
    )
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
    add(
        _property(
            "text-decoration-thickness",
            False,
            "auto",
            _parse_text_decoration_thickness,
            _compute_length_percentage,
        )
    )
    add(
        _property(
            "text-underline-offset",
            True,
            "auto",
            _length_percentage(allow_auto=True),
            _compute_length_percentage,
        )
    )
    add(
        _property(
            "text-decoration-skip-ink",
            True,
            "auto",
            _keyword_set("auto", "none", "all"),
        )
    )
    add(
        _property(
            "text-underline-position", True, "auto", _parse_text_underline_position
        )
    )
    add(
        _property(
            "white-space-collapse",
            True,
            "collapse",
            _keyword_set(*_WHITE_SPACE_COLLAPSES),
        )
    )
    add(
        _property("text-wrap-mode", True, "wrap", _keyword_set(*_TEXT_WRAP_MODES)),
    )
    add(
        _property("text-wrap-style", True, "auto", _keyword_set(*_TEXT_WRAP_STYLES)),
    )
    add(
        _property(
            "-webkit-line-clamp",
            False,
            "none",
            _parse_line_clamp,
            _compute_line_clamp,
        )
    )
    add(
        _property(
            "-webkit-box-orient", False, "horizontal", _keyword_set(*_BOX_ORIENTS)
        )
    )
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
            _length_percentage(keywords=("normal",)),
            _compute_length_percentage,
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
        _property(
            "list-style-image",
            True,
            "none",
            _parse_list_style_image,
            _compute_image,
        )
    )
    add(
        _property(
            "object-fit",
            False,
            "fill",
            _keyword_set(*_OBJECT_FITS),
        )
    )
    add(
        _property(
            "object-position",
            False,
            values.Position(values.Percentage(50.0), values.Percentage(50.0)),
            _parse_position_value,
            _compute_position,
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

    # Roadmap step 9a: the common properties.
    add(_property("opacity", False, 1.0, _parse_opacity, _compute_opacity))
    # SVG 2 presentation properties. These values are consumed by the later
    # SVG renderer step; the CSS layer owns their syntax and inheritance.
    add(
        _property(
            "fill", True, values.Color(0, 0, 0), _parse_svg_paint, _compute_svg_paint
        )
    )
    add(_property("stroke", True, "none", _parse_svg_paint, _compute_svg_paint))
    for name in ("fill-opacity", "stroke-opacity", "stop-opacity", "flood-opacity"):
        add(
            _property(
                name,
                name in ("fill-opacity", "stroke-opacity"),
                1.0,
                _parse_opacity,
                _compute_opacity,
            )
        )
    for name, initial, keywords, inherited in (
        ("fill-rule", "nonzero", ("nonzero", "evenodd"), True),
        ("clip-rule", "nonzero", ("nonzero", "evenodd"), True),
        ("stroke-linecap", "butt", ("butt", "round", "square"), True),
        (
            "stroke-linejoin",
            "miter",
            ("miter", "miter-clip", "round", "bevel", "arcs"),
            True,
        ),
        ("vector-effect", "none", ("none", "non-scaling-stroke"), False),
        ("color-interpolation", "srgb", ("auto", "srgb", "linearrgb"), True),
        (
            "color-interpolation-filters",
            "linearrgb",
            ("auto", "srgb", "linearrgb"),
            True,
        ),
        (
            "shape-rendering",
            "auto",
            ("auto", "optimizespeed", "crispedges", "geometricprecision"),
            True,
        ),
        (
            "text-rendering",
            "auto",
            ("auto", "optimizespeed", "optimizelegibility", "geometricprecision"),
            True,
        ),
        (
            "dominant-baseline",
            "auto",
            (
                "auto",
                "use-script",
                "no-change",
                "reset-size",
                "ideographic",
                "alphabetic",
                "hanging",
                "mathematical",
                "central",
                "middle",
                "text-before-edge",
                "text-after-edge",
            ),
            True,
        ),
        (
            "alignment-baseline",
            "auto",
            (
                "auto",
                "baseline",
                "文字-top",
                "文字-bottom",
                "sub",
                "super",
                "top",
                "text-top",
                "middle",
                "central",
                "bottom",
                "text-bottom",
                "ideographic",
                "alphabetic",
                "hanging",
                "mathematical",
            ),
            False,
        ),
        ("text-anchor", "start", ("start", "middle", "end"), True),
    ):
        add(_property(name, inherited, initial, _keyword_set(*keywords)))
    add(
        _property(
            "stroke-width",
            True,
            values.Length(1, "px"),
            _length_percentage(allow_negative=False, allow_unitless=True),
            _compute_length_percentage,
        )
    )
    add(
        _property(
            "stroke-dashoffset",
            True,
            values.Length(0, "px"),
            _length_percentage(allow_unitless=True),
            _compute_length_percentage,
        )
    )
    add(_property("stroke-miterlimit", True, 4.0, _parse_svg_number, _compute_number))
    add(
        _property(
            "stroke-dasharray",
            True,
            "none",
            _parse_svg_dasharray,
            _compute_svg_dasharray,
        )
    )
    add(_property("paint-order", True, "normal", _parse_paint_order))
    add(
        _property(
            "baseline-shift",
            False,
            values.Length(0, "px"),
            _length_percentage(
                keywords=("baseline", "sub", "super"), allow_unitless=True
            ),
            _compute_svg_baseline_shift,
        )
    )
    for name in ("stop-color", "flood-color", "lighting-color"):
        initial = (
            values.Color(0, 0, 0)
            if name != "lighting-color"
            else values.Color(255, 255, 255)
        )
        add(
            _property(
                name, False, initial, _parse_color_value, _compute_text_fill_color
            )
        )
    for name in ("cx", "cy", "r", "rx", "ry", "x", "y"):
        add(
            _property(
                name,
                False,
                "auto" if name in ("rx", "ry") else values.Length(0, "px"),
                _length_percentage(
                    allow_auto=name in ("rx", "ry"),
                    allow_negative=name not in ("r", "rx", "ry"),
                    allow_unitless=True,
                ),
                _compute_length_percentage,
            )
        )
    add(_property("d", False, "none", _parse_svg_d))
    for name in ("marker-start", "marker-mid", "marker-end"):
        add(_property(name, True, "none", _parse_marker_value, _compute_svg_paint))
    add(_property("z-index", False, "auto", _parse_z_index, _compute_integer))
    add(_property("pointer-events", True, "auto", _keyword_set(*_POINTER_EVENTS)))
    add(_property("cursor", True, "auto", _parse_cursor, _compute_cursor))
    # outline-style is inserted first: outline-color and outline-width
    # compute from the computed outline-style.
    add(_property("outline-style", False, "none", _keyword_set(*_OUTLINE_STYLES)))
    add(
        _property(
            "outline-color", False, "auto", _parse_outline_color, _compute_outline_color
        )
    )
    add(
        _property(
            "outline-width",
            False,
            "medium",
            _parse_border_width,
            _compute_outline_width,
        )
    )
    add(
        _property(
            "outline-offset",
            False,
            values.Length(0.0, "px"),
            _parse_outline_offset,
            _compute_length,
        )
    )
    add(
        _property(
            "font-variant-caps",
            True,
            "normal",
            _keyword_set(*_FONT_VARIANT_CAPS),
        )
    )
    add(_property("font-width", True, "normal", _parse_font_width, _compute_font_width))

    # Roadmap step 9h: the remaining font longhands (CSS Fonts 4 & 5).
    add(
        _property(
            "font-variant-ligatures", True, "normal", _parse_font_variant_ligatures
        )
    )
    add(
        _property(
            "font-variant-position",
            True,
            "normal",
            _keyword_set("normal", "sub", "super"),
        )
    )
    add(_property("font-variant-numeric", True, "normal", _parse_font_variant_numeric))
    add(
        _property(
            "font-variant-east-asian", True, "normal", _parse_font_variant_east_asian
        )
    )
    add(
        _property(
            "font-variant-alternates", True, "normal", _parse_font_variant_alternates
        )
    )
    add(
        _property(
            "font-variant-emoji",
            True,
            "normal",
            _keyword_set("normal", "text", "emoji", "unicode"),
        )
    )
    add(
        _property(
            "font-feature-settings",
            True,
            "normal",
            _parse_font_feature_settings,
            _compute_font_feature_settings,
        )
    )
    add(
        _property(
            "font-variation-settings",
            True,
            "normal",
            _parse_font_variation_settings,
            _compute_font_variation_settings,
        )
    )
    add(_property("font-kerning", True, "auto", _keyword_set("auto", "normal", "none")))
    add(_property("font-optical-sizing", True, "auto", _keyword_set("auto", "none")))
    add(_property("font-synthesis-weight", True, "auto", _keyword_set("auto", "none")))
    add(
        _property(
            "font-synthesis-style",
            True,
            "auto",
            _keyword_set("auto", "none", "oblique-only"),
        )
    )
    add(
        _property(
            "font-synthesis-small-caps", True, "auto", _keyword_set("auto", "none")
        )
    )
    add(
        _property("font-synthesis-position", True, "auto", _keyword_set("auto", "none"))
    )
    add(
        _property(
            "font-size-adjust",
            True,
            "none",
            _parse_font_size_adjust,
            _compute_font_size_adjust,
        )
    )
    add(
        _property(
            "font-language-override", True, "normal", _parse_font_language_override
        )
    )
    add(_property("font-palette", True, "normal", _parse_font_palette))

    add(_property("flex-direction", False, "row", _keyword_set(*_FLEX_DIRECTIONS)))
    add(_property("flex-wrap", False, "nowrap", _keyword_set(*_FLEX_WRAPS)))
    add(_property("flex-grow", False, 0.0, _parse_number(minimum=0.0), _compute_number))
    add(
        _property(
            "flex-shrink", False, 1.0, _parse_number(minimum=0.0), _compute_number
        )
    )
    add(
        _property(
            "flex-basis", False, "auto", _parse_flex_basis, _compute_length_percentage
        )
    )
    add(_property("order", False, 0, _parse_integer, _compute_integer))
    add(_property("row-gap", False, "normal", _parse_gap_value, _compute_gap))
    add(_property("column-gap", False, "normal", _parse_gap_value, _compute_gap))

    add(_property("justify-content", False, "normal", _parse_justify_content))
    add(_property("align-content", False, "normal", _parse_align_content))
    add(_property("align-items", False, "normal", _parse_align_items))
    add(_property("align-self", False, "auto", _parse_align_self))
    add(_property("justify-items", False, "legacy", _parse_justify_items))
    add(_property("justify-self", False, "auto", _parse_justify_self))

    # The stretch items of roadmap step 9a.
    for corner in _BORDER_RADIUS_CORNERS:
        add(
            _property(
                corner,
                False,
                (values.Length(0.0, "px"), values.Length(0.0, "px")),
                _parse_border_radius_corner,
                _compute_border_radius_corner,
            )
        )
    add(
        _property(
            "box-shadow",
            False,
            "none",
            _parse_shadow_list(allow_spread=True, allow_inset=True),
            _compute_box_shadow,
        )
    )
    add(
        _property(
            "text-shadow",
            True,
            "none",
            _parse_shadow_list(allow_spread=False, allow_inset=False),
            _compute_text_shadow,
        )
    )

    # Roadmap step 9d: transforms.
    add(_property("transform", False, "none", _parse_transform, _compute_transform))
    add(
        _property(
            "transform-origin",
            False,
            (
                values.Position(values.Percentage(50.0), values.Percentage(50.0)),
                values.Length(0.0, "px"),
            ),
            _parse_transform_origin,
            _compute_transform_origin,
        )
    )
    add(_property("transform-box", False, "view-box", _keyword_set(*_TRANSFORM_BOXES)))
    add(_property("transform-style", False, "flat", _keyword_set(*_TRANSFORM_STYLES)))
    add(
        _property(
            "backface-visibility",
            False,
            "visible",
            _keyword_set(*_BACKFACE_VISIBILITIES),
        )
    )
    add(_property("perspective", False, "none", _parse_perspective, _compute_length))
    add(
        _property(
            "perspective-origin",
            False,
            values.Position(values.Percentage(50.0), values.Percentage(50.0)),
            _parse_position_value,
            _compute_position,
        )
    )
    add(_property("translate", False, "none", _parse_translate, _compute_translate))
    add(_property("rotate", False, "none", _parse_rotate, _compute_rotate))
    add(_property("scale", False, "none", _parse_scale, _compute_scale))

    # Roadmap step 9d: the remaining common missing properties.
    add(_property("word-break", True, "normal", _keyword_set(*_WORD_BREAKS)))
    add(_property("overflow-wrap", True, "normal", _keyword_set(*_OVERFLOW_WRAPS)))
    add(_property("hyphens", True, "manual", _keyword_set(*_HYPHENS)))
    add(
        _property(
            "tab-size", True, values.Number(8.0), _parse_tab_size, _compute_tab_size
        )
    )
    add(
        _property(
            "text-overflow",
            False,
            ("clip",),
            _parse_text_overflow,
        )
    )
    add(_property("direction", True, "ltr", _keyword_set(*_DIRECTIONS)))
    add(_property("unicode-bidi", False, "normal", _keyword_set(*_UNICODE_BIDIS)))
    add(_property("writing-mode", True, "horizontal-tb", _keyword_set(*_WRITING_MODES)))
    add(_property("user-select", False, "auto", _keyword_set(*_USER_SELECTS)))
    add(_property("resize", False, "none", _keyword_set(*_RESIZES)))
    add(
        _property("caret-color", True, "auto", _parse_caret_color, _compute_caret_color)
    )
    add(_property("accent-color", True, "auto", _parse_auto_color, _compute_color))
    # Compat Standard: inherited as the keyword, so that a child's
    # ``currentcolor`` is its own colour.
    add(
        _property(
            "-webkit-text-fill-color",
            True,
            "currentcolor",
            _parse_text_fill_color,
            _compute_text_fill_color,
        )
    )
    add(_property("color-scheme", True, "normal", _parse_color_scheme))
    add(_property("appearance", False, "none", _keyword_set(*_APPEARANCE_KEYWORDS)))
    add(_property("touch-action", False, "auto", _parse_touch_action))
    add(_property("table-layout", False, "auto", _keyword_set(*_TABLE_LAYOUTS)))
    add(_property("empty-cells", True, "show", _keyword_set(*_EMPTY_CELLS)))
    add(_property("isolation", False, "auto", _keyword_set(*_ISOLATIONS)))
    add(_property("mix-blend-mode", False, "normal", _keyword_set(*_BLEND_MODES)))
    add(
        _property(
            "aspect-ratio", False, "auto", _parse_aspect_ratio, _compute_aspect_ratio
        )
    )
    add(_property("will-change", False, "auto", _parse_will_change))
    add(_property("container-type", False, "normal", _parse_container_type))
    add(_property("container-name", False, "none", _parse_container_name))

    # Roadmap step 9h: filters (Filter Effects 1 & 2).
    add(_property("filter", False, "none", _parse_filter, _compute_filter))
    add(_property("backdrop-filter", False, "none", _parse_filter, _compute_filter))

    # Roadmap step 9h: counters (CSS Lists 3).
    add(
        _property(
            "counter-reset", False, "none", _parse_counter_reset, _compute_counter_reset
        )
    )
    add(
        _property(
            "counter-increment",
            False,
            "none",
            _parse_counter_pairs(1),
            _compute_counter_pairs,
        )
    )
    add(
        _property(
            "counter-set",
            False,
            "none",
            _parse_counter_pairs(0),
            _compute_counter_pairs,
        )
    )

    # Roadmap step 9e: transitions and animations (CSS Transitions 1 and 2,
    # CSS Animations 1 and 2). Every longhand is a comma-separated list kept
    # at its specified length; repeating a short list to the matching
    # property or name count is the used-value step this engine does not have.
    add(_property("transition-property", False, ("all",), _parse_transition_property))
    add(
        _property(
            "transition-duration",
            False,
            (values.Time(0.0, "s"),),
            _parse_time_list(minimum=0.0),
            _compute_time_list,
        )
    )
    add(
        _property(
            "transition-timing-function",
            False,
            ("ease",),
            _parse_easing_list,
        )
    )
    add(
        _property(
            "transition-delay",
            False,
            (values.Time(0.0, "s"),),
            _parse_time_list(),
            _compute_time_list,
        )
    )
    add(
        _property(
            "transition-behavior",
            False,
            ("normal",),
            _parse_keyword_list(_TRANSITION_BEHAVIORS),
        )
    )
    add(_property("animation-name", False, (None,), _parse_animation_name))
    add(
        _property(
            "animation-duration",
            False,
            ("auto",),
            _parse_animation_duration,
            _compute_time_list,
        )
    )
    add(
        _property(
            "animation-timing-function",
            False,
            ("ease",),
            _parse_easing_list,
        )
    )
    add(
        _property(
            "animation-delay",
            False,
            (values.Time(0.0, "s"),),
            _parse_time_list(),
            _compute_time_list,
        )
    )
    add(
        _property(
            "animation-iteration-count",
            False,
            (1,),
            _parse_iteration_count,
            _compute_number_list,
        )
    )
    add(
        _property(
            "animation-direction",
            False,
            ("normal",),
            _parse_keyword_list(_ANIMATION_DIRECTIONS),
        )
    )
    add(
        _property(
            "animation-fill-mode",
            False,
            ("none",),
            _parse_keyword_list(_ANIMATION_FILL_MODES),
        )
    )
    add(
        _property(
            "animation-play-state",
            False,
            ("running",),
            _parse_keyword_list(_ANIMATION_PLAY_STATES),
        )
    )
    add(
        _property(
            "animation-composition",
            False,
            ("replace",),
            _parse_keyword_list(_ANIMATION_COMPOSITIONS),
        )
    )

    # Roadmap step 9f: grid layout (CSS Grid Layout 2).
    add(
        _property(
            "grid-template-columns",
            False,
            "none",
            _parse_grid_template_tracks,
            _compute_track_list,
        )
    )
    add(
        _property(
            "grid-template-rows",
            False,
            "none",
            _parse_grid_template_tracks,
            _compute_track_list,
        )
    )
    add(
        _property(
            "grid-template-areas",
            False,
            "none",
            _parse_grid_template_areas,
        )
    )
    add(
        _property(
            "grid-auto-columns",
            False,
            ("auto",),
            _parse_grid_auto_tracks,
            _compute_grid_auto_tracks,
        )
    )
    add(
        _property(
            "grid-auto-rows",
            False,
            ("auto",),
            _parse_grid_auto_tracks,
            _compute_grid_auto_tracks,
        )
    )
    add(
        _property(
            "grid-auto-flow",
            False,
            "row",
            _parse_grid_auto_flow,
        )
    )
    add(
        _property(
            "grid-row-start",
            False,
            "auto",
            _parse_grid_line,
            _compute_grid_line,
        )
    )
    add(
        _property(
            "grid-row-end",
            False,
            "auto",
            _parse_grid_line,
            _compute_grid_line,
        )
    )
    add(
        _property(
            "grid-column-start",
            False,
            "auto",
            _parse_grid_line,
            _compute_grid_line,
        )
    )
    add(
        _property(
            "grid-column-end",
            False,
            "auto",
            _parse_grid_line,
            _compute_grid_line,
        )
    )

    # Roadmap step 9i: overflow, scroll and writing-mode longhands.
    add(_property("overflow-block", False, "visible", _keyword_set(*_OVERFLOWS)))
    add(_property("overflow-inline", False, "visible", _keyword_set(*_OVERFLOWS)))
    add(
        _property(
            "overflow-clip-margin",
            False,
            values.OverflowClipMargin("padding-box", values.Length(0.0, "px")),
            _parse_overflow_clip_margin,
            _compute_overflow_clip_margin,
        )
    )
    scroll_margin_parser = _length(allow_negative=True)
    scroll_padding_parser = _length_percentage(allow_auto=True, allow_negative=False)
    for side in ("top", "right", "bottom", "left"):
        add(
            _property(
                f"scroll-margin-{side}",
                False,
                values.Length(0.0, "px"),
                scroll_margin_parser,
                _compute_length,
            )
        )
        add(
            _property(
                f"scroll-padding-{side}",
                False,
                "auto",
                scroll_padding_parser,
                _compute_length_percentage,
            )
        )
    for side in ("block-start", "block-end", "inline-start", "inline-end"):
        add(
            _property(
                f"scroll-margin-{side}",
                False,
                values.Length(0.0, "px"),
                scroll_margin_parser,
                _compute_length,
            )
        )
        add(
            _property(
                f"scroll-padding-{side}",
                False,
                "auto",
                scroll_padding_parser,
                _compute_length_percentage,
            )
        )
    add(_property("scroll-behavior", False, "auto", _keyword_set(*_SCROLL_BEHAVIORS)))
    add(_property("scroll-snap-type", False, "none", _parse_scroll_snap_type))
    add(
        _property(
            "scroll-snap-align",
            False,
            values.ScrollSnapAlign("none", "none"),
            _parse_scroll_snap_align,
        )
    )
    add(
        _property(
            "scroll-snap-stop", False, "normal", _keyword_set(*_SCROLL_SNAP_STOPS)
        )
    )
    for axis in ("x", "y", "block", "inline"):
        add(
            _property(
                f"overscroll-behavior-{axis}",
                False,
                "auto",
                _keyword_set(*_OVERSCROLL_BEHAVIORS),
            )
        )
    add(_property("scrollbar-gutter", False, "auto", _parse_scrollbar_gutter))
    add(_property("scrollbar-width", False, "auto", _keyword_set(*_SCROLLBAR_WIDTHS)))
    add(
        _property(
            "scrollbar-color",
            True,
            "auto",
            _parse_scrollbar_color,
            _compute_scrollbar_color,
        )
    )
    add(_property("text-orientation", True, "mixed", _keyword_set(*_TEXT_ORIENTATIONS)))

    # Roadmap step 9i: clip-path and shapes.
    add(_property("clip-path", False, "none", _parse_clip_path, _compute_clip_path))
    add(
        _property(
            "shape-outside", False, "none", _parse_shape_outside, _compute_shape_outside
        )
    )
    add(
        _property(
            "shape-margin",
            False,
            values.Length(0.0, "px"),
            _length_percentage(allow_negative=False),
            _compute_nonneg_lp,
        )
    )
    add(
        _property(
            "shape-image-threshold",
            False,
            0.0,
            _parse_opacity,
            _compute_opacity,
        )
    )

    # Roadmap step 9i: masks (CSS Masking 1).
    add(
        _property(
            "mask-image",
            False,
            ("none",),
            _parse_background_image,
            _compute_image_list,
        )
    )
    add(_property("mask-mode", False, ("match-source",), _keyword_list(_MASK_MODES)))
    add(
        _property(
            "mask-repeat",
            False,
            (("repeat", "repeat"),),
            _parse_background_repeat,
        )
    )
    add(
        _property(
            "mask-position",
            False,
            (values.Position(values.Percentage(0.0), values.Percentage(0.0)),),
            _parse_background_position,
            _compute_position_list,
        )
    )
    add(_property("mask-clip", False, ("border-box",), _keyword_list(_MASK_CLIPS)))
    add(_property("mask-origin", False, ("border-box",), _keyword_list(_COORD_BOXES)))
    add(
        _property(
            "mask-size",
            False,
            (("auto", "auto"),),
            _parse_background_size,
            _compute_background_size,
        )
    )
    add(_property("mask-composite", False, ("add",), _keyword_list(_MASK_COMPOSITES)))
    add(_property("mask-type", False, "luminance", _keyword_set(*_MASK_TYPES)))

    # Roadmap step 9g: logical properties (CSS Logical Properties 1).
    add(_property("inline-size", False, "auto", size, _compute_length_percentage))
    add(_property("block-size", False, "auto", size, _compute_length_percentage))
    add(_property("min-inline-size", False, "auto", size, _compute_length_percentage))
    add(_property("min-block-size", False, "auto", size, _compute_length_percentage))
    add(
        _property(
            "max-inline-size", False, "none", max_size, _compute_length_percentage
        )
    )
    add(
        _property("max-block-size", False, "none", max_size, _compute_length_percentage)
    )

    logical_sides = ("block-start", "block-end", "inline-start", "inline-end")
    for side in logical_sides:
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
        add(
            _property(
                f"inset-{side}",
                False,
                "auto",
                offset,
                _compute_length_percentage,
            )
        )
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

    for corner in (
        "border-start-start-radius",
        "border-start-end-radius",
        "border-end-start-radius",
        "border-end-end-radius",
    ):
        add(
            _property(
                corner,
                False,
                (values.Length(0.0, "px"), values.Length(0.0, "px")),
                _parse_border_radius_corner,
                _compute_border_radius_corner,
            )
        )

    return props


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
    def parse(items, *, quirks=False):
        components = _significant(items)
        if not 1 <= len(components) <= 4:
            return None
        parsed = []
        for component in components:
            value = (
                parse_one([component], quirks=quirks)
                if quirks
                else parse_one([component])
            )
            if value is None:
                return None
            parsed.append(value)
        return dict(zip(names, _expand_four(parsed), strict=True))

    return parse


def _pair_shorthand(names, parse_one):
    """One or two values expanding to ``(start, end)`` logical longhands."""

    def parse(items):
        components = _significant(items)
        if not 1 <= len(components) <= 2:
            return None
        first = parse_one([components[0]])
        if first is None:
            return None
        if len(components) == 1:
            second = first
        else:
            second = parse_one([components[1]])
            if second is None:
                return None
        return {names[0]: first, names[1]: second}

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


_VISUAL_BOXES = frozenset({"content-box", "padding-box", "border-box"})
_OVERSCROLL_BEHAVIORS = ("auto", "contain", "none", "chain")
_SCROLL_BEHAVIORS = ("auto", "smooth")
_SCROLL_SNAP_AXES = frozenset({"x", "y", "block", "inline", "both", "pair"})
_SCROLL_SNAP_STRICTNESS = frozenset({"mandatory", "proximity"})
_SCROLL_SNAP_ALIGNS = frozenset({"none", "start", "end", "center"})
_SCROLL_SNAP_STOPS = ("normal", "always")
_SCROLLBAR_WIDTHS = ("auto", "thin", "none")
_TEXT_ORIENTATIONS = ("mixed", "upright", "sideways")


def _parse_overflow_clip_margin(items):
    components = _significant(items)
    if not 1 <= len(components) <= 2:
        return None
    box = None
    length = None
    length_parser = _length(allow_negative=False)
    for comp in components:
        if isinstance(comp, tokenizer.IdentToken):
            kw = _ascii_lower(comp.value)
            if kw in _VISUAL_BOXES and box is None:
                box = kw
                continue
            return None
        parsed_len = length_parser([comp])
        if parsed_len is not None and length is None:
            length = parsed_len
            continue
        return None
    return values.OverflowClipMargin(
        "padding-box" if box is None else box,
        values.Length(0.0, "px") if length is None else length,
    )


def _compute_overflow_clip_margin(value, context):
    return values.OverflowClipMargin(
        value.box,
        max(0.0, _compute_length(value.length, context)),
    )


def _parse_scroll_snap_type(items):
    components = _significant(items)
    if not 1 <= len(components) <= 2:
        return None
    if not all(isinstance(c, tokenizer.IdentToken) for c in components):
        return None
    first = _ascii_lower(components[0].value)
    if len(components) == 1:
        if first == "none":
            return "none"
        if first in _SCROLL_SNAP_AXES:
            return values.ScrollSnapType(first, "proximity")
        return None
    if first not in _SCROLL_SNAP_AXES:
        return None
    second = _ascii_lower(components[1].value)
    if second not in _SCROLL_SNAP_STRICTNESS:
        return None
    return values.ScrollSnapType(first, second)


def _parse_scroll_snap_align(items):
    components = _significant(items)
    if not 1 <= len(components) <= 2:
        return None
    if not all(isinstance(c, tokenizer.IdentToken) for c in components):
        return None
    first = _ascii_lower(components[0].value)
    if first not in _SCROLL_SNAP_ALIGNS:
        return None
    second = _ascii_lower(components[1].value) if len(components) == 2 else first
    if second not in _SCROLL_SNAP_ALIGNS:
        return None
    return values.ScrollSnapAlign(first, second)


def _parse_scrollbar_gutter(items):
    components = _significant(items)
    if not 1 <= len(components) <= 2:
        return None
    if not all(isinstance(c, tokenizer.IdentToken) for c in components):
        return None
    kws = [_ascii_lower(c.value) for c in components]
    if len(kws) == 1:
        return kws[0] if kws[0] in ("auto", "stable") else None
    if set(kws) == {"stable", "both-edges"}:
        return "stable both-edges"
    return None


def _parse_scrollbar_color(items):
    components = _significant(items)
    if len(components) == 1 and isinstance(components[0], tokenizer.IdentToken):
        return "auto" if _ascii_lower(components[0].value) == "auto" else None
    if len(components) != 2:
        return None
    thumb = values.parse_color([components[0]])
    track = values.parse_color([components[1]])
    if thumb is None or track is None:
        return None
    return values.ScrollbarColor(thumb, track)


def _compute_scrollbar_color(value, context):
    if value == "auto":
        return "auto"
    return values.ScrollbarColor(
        _compute_color(value.thumb, context),
        _compute_color(value.track, context),
    )


def _parse_overscroll_behavior(items):
    components = _significant(items)
    if not 1 <= len(components) <= 2:
        return None
    parse_one = _keyword_set(*_OVERSCROLL_BEHAVIORS)
    vals = [parse_one([c]) for c in components]
    if any(v is None for v in vals):
        return None
    x = vals[0]
    y = vals[1] if len(vals) == 2 else x
    return {"overscroll-behavior-x": x, "overscroll-behavior-y": y}


_RADIAL_EXTENTS = frozenset(
    {"closest-side", "closest-corner", "farthest-side", "farthest-corner"}
)
_GEOMETRY_BOXES = frozenset(
    {
        "content-box",
        "padding-box",
        "border-box",
        "margin-box",
        "fill-box",
        "stroke-box",
        "view-box",
    }
)
_SHAPE_BOXES = frozenset({"content-box", "padding-box", "border-box", "margin-box"})


def _compute_nonneg_lp(value, context):
    computed = _compute_length_percentage(value, context)
    if isinstance(computed, float):
        return max(0.0, computed)
    if isinstance(computed, values.Percentage):
        return values.Percentage(max(0.0, computed.value))
    return computed


def _one_hundred_percent_minus(terms):
    """Compute ``100% - sum(terms)`` where each term is float, Percentage, or Calc."""
    negated = [
        (
            "negate",
            t.expression
            if isinstance(t, values.Calc)
            else (_calc.Px(t) if isinstance(t, float) else t),
        )
        for t in terms
    ]
    expr = ("sum", (values.Percentage(100.0), *negated))
    return _calc.compute(values.Calc(expr), None, None)


def _compute_shape_radii(radii, context):
    if radii is None:
        return None
    out = tuple(
        (_compute_nonneg_lp(rx, context), _compute_nonneg_lp(ry, context))
        for rx, ry in radii
    )
    if all(
        isinstance(rx, float) and rx == 0.0 and isinstance(ry, float) and ry == 0.0
        for rx, ry in out
    ):
        return None
    return out


def _split_round_radii(components):
    """Split ``[... round <border-radius>]``; returns ``(before, radii)`` or ``None`` on invalid round."""
    round_idx = None
    for idx, comp in enumerate(components):
        if (
            isinstance(comp, tokenizer.IdentToken)
            and _ascii_lower(comp.value) == "round"
        ):
            if round_idx is not None:
                return None
            round_idx = idx
    if round_idx is None:
        return components, None
    radii_tokens = components[round_idx + 1 :]
    if not radii_tokens:
        return None
    radii = _parse_border_radius(radii_tokens)
    if radii is None:
        return None
    return components[:round_idx], tuple(
        radii[corner] for corner in _BORDER_RADIUS_CORNERS
    )


def _parse_radial_size_arg(token, lp_nonneg):
    if isinstance(token, tokenizer.IdentToken):
        kw = _ascii_lower(token.value)
        return kw if kw in _RADIAL_EXTENTS else None
    return lp_nonneg([token])


def _parse_basic_shape(fn):
    if not isinstance(fn, parser.Function):
        return None
    name = _ascii_lower(fn.name)
    args = _significant(fn.arguments)
    lp_any = _length_percentage(allow_negative=True)
    lp_nonneg = _length_percentage(allow_negative=False)

    if name == "inset":
        split = _split_round_radii(args)
        if split is None:
            return None
        edge_tokens, radii = split
        if not 1 <= len(edge_tokens) <= 4:
            return None
        edges = [lp_any([tok]) for tok in edge_tokens]
        if any(e is None for e in edges):
            return None
        t, r, b, l = _expand_four(edges)
        return values.InsetShape(t, r, b, l, radii)

    if name == "rect":
        split = _split_round_radii(args)
        if split is None:
            return None
        edge_tokens, radii = split
        if len(edge_tokens) != 4:
            return None
        lp_auto = _length_percentage(allow_auto=True, allow_negative=True)
        edges = [lp_auto([tok]) for tok in edge_tokens]
        if any(e is None for e in edges):
            return None
        return values.RectShape(edges[0], edges[1], edges[2], edges[3], radii)

    if name == "xywh":
        split = _split_round_radii(args)
        if split is None:
            return None
        edge_tokens, radii = split
        if len(edge_tokens) != 4:
            return None
        x = lp_any([edge_tokens[0]])
        y = lp_any([edge_tokens[1]])
        w = lp_nonneg([edge_tokens[2]])
        h = lp_nonneg([edge_tokens[3]])
        if x is None or y is None or w is None or h is None:
            return None
        return values.XywhShape(x, y, w, h, radii)

    if name in ("circle", "ellipse"):
        at_idx = None
        for idx, comp in enumerate(args):
            if (
                isinstance(comp, tokenizer.IdentToken)
                and _ascii_lower(comp.value) == "at"
            ):
                if at_idx is not None:
                    return None
                at_idx = idx
        if at_idx is None:
            size_tokens = args
            pos = values.Position(values.Percentage(50.0), values.Percentage(50.0))
        else:
            size_tokens = args[:at_idx]
            pos_tokens = args[at_idx + 1 :]
            if not pos_tokens:
                return None
            pos = values.parse_position(pos_tokens)
            if pos is None:
                return None
        if name == "circle":
            if len(size_tokens) == 0:
                r = "closest-side"
            elif len(size_tokens) == 1:
                r = _parse_radial_size_arg(size_tokens[0], lp_nonneg)
                if r is None:
                    return None
            else:
                return None
            return values.CircleShape(r, pos)
        # ellipse
        if len(size_tokens) == 0:
            rx = ry = "closest-side"
        elif len(size_tokens) == 2:
            rx = _parse_radial_size_arg(size_tokens[0], lp_nonneg)
            ry = _parse_radial_size_arg(size_tokens[1], lp_nonneg)
            if rx is None or ry is None:
                return None
        else:
            return None
        return values.EllipseShape(rx, ry, pos)

    if name == "polygon":
        segments = _split_comma_segments(fn.arguments)
        if not segments:
            return None
        first_args = _significant(segments[0])
        if (
            len(first_args) == 1
            and isinstance(first_args[0], tokenizer.IdentToken)
            and _ascii_lower(first_args[0].value) in ("nonzero", "evenodd")
        ):
            fill_rule = _ascii_lower(first_args[0].value)
            point_segments = segments[1:]
        else:
            fill_rule = "nonzero"
            point_segments = segments
        if not point_segments:
            return None
        points = []
        for seg in point_segments:
            pts = _significant(seg)
            if len(pts) != 2:
                return None
            px = lp_any([pts[0]])
            py = lp_any([pts[1]])
            if px is None or py is None:
                return None
            points.append((px, py))
        return values.PolygonShape(fill_rule, tuple(points))

    if name == "path":
        segments = _split_comma_segments(fn.arguments)
        if not segments or len(segments) > 2:
            return None
        if len(segments) == 1:
            fill_rule = "nonzero"
            str_args = _significant(segments[0])
        else:
            rule_args = _significant(segments[0])
            if (
                len(rule_args) != 1
                or not isinstance(rule_args[0], tokenizer.IdentToken)
                or _ascii_lower(rule_args[0].value) not in ("nonzero", "evenodd")
            ):
                return None
            fill_rule = _ascii_lower(rule_args[0].value)
            str_args = _significant(segments[1])
        if len(str_args) != 1 or not isinstance(str_args[0], tokenizer.StringToken):
            return None
        return values.PathShape(fill_rule, str_args[0].value)

    return None


def _compute_basic_shape(shape, context):
    if isinstance(shape, values.InsetShape):
        return values.InsetShape(
            _compute_length_percentage(shape.top, context),
            _compute_length_percentage(shape.right, context),
            _compute_length_percentage(shape.bottom, context),
            _compute_length_percentage(shape.left, context),
            _compute_shape_radii(shape.radii, context),
        )
    if isinstance(shape, values.RectShape):
        top = (
            values.Percentage(0.0)
            if shape.top == "auto"
            else _compute_length_percentage(shape.top, context)
        )
        left = (
            values.Percentage(0.0)
            if shape.left == "auto"
            else _compute_length_percentage(shape.left, context)
        )
        right = (
            values.Percentage(0.0)
            if shape.right == "auto"
            else _one_hundred_percent_minus(
                [_compute_length_percentage(shape.right, context)]
            )
        )
        bottom = (
            values.Percentage(0.0)
            if shape.bottom == "auto"
            else _one_hundred_percent_minus(
                [_compute_length_percentage(shape.bottom, context)]
            )
        )
        return values.InsetShape(
            top, right, bottom, left, _compute_shape_radii(shape.radii, context)
        )
    if isinstance(shape, values.XywhShape):
        cx = _compute_length_percentage(shape.x, context)
        cy = _compute_length_percentage(shape.y, context)
        cw = _compute_nonneg_lp(shape.width, context)
        ch = _compute_nonneg_lp(shape.height, context)
        return values.InsetShape(
            cy,
            _one_hundred_percent_minus([cx, cw]),
            _one_hundred_percent_minus([cy, ch]),
            cx,
            _compute_shape_radii(shape.radii, context),
        )
    if isinstance(shape, values.CircleShape):
        radius = (
            shape.radius
            if isinstance(shape.radius, str)
            else _compute_nonneg_lp(shape.radius, context)
        )
        return values.CircleShape(radius, _compute_position(shape.position, context))
    if isinstance(shape, values.EllipseShape):
        rx = (
            shape.rx
            if isinstance(shape.rx, str)
            else _compute_nonneg_lp(shape.rx, context)
        )
        ry = (
            shape.ry
            if isinstance(shape.ry, str)
            else _compute_nonneg_lp(shape.ry, context)
        )
        return values.EllipseShape(rx, ry, _compute_position(shape.position, context))
    if isinstance(shape, values.PolygonShape):
        return values.PolygonShape(
            shape.fill_rule,
            tuple(
                (
                    _compute_length_percentage(x, context),
                    _compute_length_percentage(y, context),
                )
                for x, y in shape.points
            ),
        )
    return shape


def _parse_shape_and_box(items, box_set):
    components = _significant(items)
    if not 1 <= len(components) <= 2:
        return None
    shape = None
    box = None
    for comp in components:
        if isinstance(comp, tokenizer.IdentToken):
            kw = _ascii_lower(comp.value)
            if kw in box_set and box is None:
                box = kw
                continue
            return None
        parsed_shape = _parse_basic_shape(comp)
        if parsed_shape is not None and shape is None:
            shape = parsed_shape
            continue
        return None
    if shape is not None and box is not None:
        return values.BasicShapeBox(shape, box)
    return shape if shape is not None else box


def _parse_clip_path(items):
    components = _significant(items)
    if len(components) == 1:
        item = components[0]
        if (
            isinstance(item, tokenizer.IdentToken)
            and _ascii_lower(item.value) == "none"
        ):
            return "none"
        url = values.parse_url([item])
        if url is not None:
            return url
    return _parse_shape_and_box(components, _GEOMETRY_BOXES)


def _compute_clip_path(value, context):
    if isinstance(value, (str, values.URL)):
        return value
    if isinstance(value, values.BasicShapeBox):
        return values.BasicShapeBox(
            _compute_basic_shape(value.shape, context), value.box
        )
    return _compute_basic_shape(value, context)


def _parse_shape_outside(items):
    components = _significant(items)
    if len(components) == 1:
        item = components[0]
        if (
            isinstance(item, tokenizer.IdentToken)
            and _ascii_lower(item.value) == "none"
        ):
            return "none"
        img = values.parse_image([item])
        if img is not None:
            return img
    return _parse_shape_and_box(components, _SHAPE_BOXES)


def _compute_shape_outside(value, context):
    if isinstance(value, str):
        return value
    if isinstance(value, values.IMAGE_TYPES):
        return _compute_image(value, context)
    if isinstance(value, values.BasicShapeBox):
        return values.BasicShapeBox(
            _compute_basic_shape(value.shape, context), value.box
        )
    return _compute_basic_shape(value, context)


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
    """``<'list-style-position'> || <'list-style-image'> || <'list-style-type'>``.

    CSS Lists 3's ambiguity rule: a ``none`` applies to whichever of
    ``list-style-image`` and ``list-style-type`` the shorthand does not
    otherwise set, so a lone ``none`` sets both and ``none url(x)`` is type
    none with the image.
    """
    components = _significant(items)
    if not components:
        return None
    type_value = position = image = _MISSING
    none_count = 0
    for component in components:
        if isinstance(component, tokenizer.IdentToken):
            name = _ascii_lower(component.value)
            if name in _LIST_STYLE_POSITIONS:
                if position is not _MISSING:
                    return None
                position = name
                continue
            if name == "none":
                none_count += 1
                continue
            if type_value is not _MISSING:
                return None
            type_value = name
            continue
        if isinstance(component, tokenizer.StringToken):
            if type_value is not _MISSING:
                return None
            type_value = values.MarkerString(component.value)
            continue
        image_value = values.parse_image([component])
        if image_value is None or image_value == "none" or image is not _MISSING:
            return None
        image = image_value

    if none_count:
        unset = int(image is _MISSING) + int(type_value is _MISSING)
        if none_count == 1:
            if unset == 0:
                return None
            if unset == 2:
                image = type_value = "none"
            elif image is _MISSING:
                image = "none"
            else:
                type_value = "none"
        elif none_count == 2 and unset == 2:
            image = type_value = "none"
        else:
            return None

    return {
        "list-style-type": "disc" if type_value is _MISSING else type_value,
        "list-style-position": "outside" if position is _MISSING else position,
        "list-style-image": "none" if image is _MISSING else image,
    }


def _parse_text_decoration_thickness(items):
    return _length_percentage(allow_auto=True, keywords=("from-font",))(items)


def _parse_text_underline_position(items):
    """``auto | [ from-font | under ] || [ left | right ]``, stored as one
    string with the side last."""
    words = []
    for item in _significant(items):
        if not isinstance(item, tokenizer.IdentToken):
            return None
        words.append(_ascii_lower(item.value))
    if words == ["auto"]:
        return "auto"
    line = [word for word in words if word in ("from-font", "under")]
    side = [word for word in words if word in ("left", "right")]
    if not words or len(line) > 1 or len(side) > 1:
        return None
    if len(line) + len(side) != len(words):
        return None
    return " ".join(line + side)


def _parse_text_decoration(items):
    line = set()
    none = False
    style = color = thickness = _MISSING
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
        if thickness is _MISSING:
            parsed = _parse_text_decoration_thickness([component])
            if parsed is not None:
                thickness = parsed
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
        "text-decoration-thickness": "auto" if thickness is _MISSING else thickness,
        "text-decoration-style": "solid" if style is _MISSING else style,
        "text-decoration-color": "currentcolor" if color is _MISSING else color,
    }


_BACKGROUND_VISUAL_BOXES = ("border-box", "padding-box", "content-box")
_BACKGROUND_REPEATS = ("repeat", "space", "round", "no-repeat")
_BACKGROUND_ATTACHMENTS = ("scroll", "fixed", "local")
_BACKGROUND_EXTENTS = ("cover", "contain")


def _comma_layers(items):
    """Split a comma-separated list into its non-whitespace segments."""
    segments = [[]]
    for item in items:
        if getattr(item, "type", None) == "comma":
            segments.append([])
        else:
            segments[-1].append(item)
    return [_significant(segment) for segment in segments]


def _parse_background_image(items):
    layers = []
    for segment in _comma_layers(items):
        image = values.parse_image(segment)
        if image is None:
            return None
        layers.append(image)
    return tuple(layers)


def _parse_background_position(items, *, quirks=False):
    layers = []
    for segment in _comma_layers(items):
        position = values.parse_position(segment, background=True, quirks=quirks)
        if position is None:
            return None
        layers.append(position)
    return tuple(layers)


def _position_axis_parser(edges):
    """One layer of ``background-position-x``/``-y``: ``center``, or an edge,
    a length-percentage, or an edge followed by the offset from it."""

    def parse_layer(components):
        if not 1 <= len(components) <= 2:
            return None
        first = components[0]
        edge = None
        if isinstance(first, tokenizer.IdentToken):
            edge = _ascii_lower(first.value)
            if len(components) == 1:
                return edge if edge == "center" or edge in edges else None
            if edge not in edges:
                return None
        elif len(components) != 1:
            return None
        offset = components[-1]
        value = _calc.parse(offset, _calc.LENGTH_PERCENTAGE)
        if value is None:
            value = values.parse_length_percentage([offset])
        if value is None:
            return None
        return value if edge is None else (edge, value)

    def parse(items):
        layers = []
        for segment in _comma_layers(items):
            axis = parse_layer(_significant(segment))
            if axis is None:
                return None
            layers.append(axis)
        return tuple(layers)

    return parse


def _compute_position_axis_list(value, context):
    return tuple(_compute_position_axis(item, context) for item in value)


def _split_positions(positions):
    return {
        "background-position-x": tuple(position.x for position in positions),
        "background-position-y": tuple(position.y for position in positions),
    }


def _parse_background_position_shorthand(items, *, quirks=False):
    positions = _parse_background_position(items, quirks=quirks)
    return None if positions is None else _split_positions(positions)


def _background_size_value(item):
    if isinstance(item, tokenizer.IdentToken):
        return "auto" if _ascii_lower(item.value) == "auto" else None
    calc = _calc.parse(item, _calc.LENGTH_PERCENTAGE, minimum=0.0)
    if calc is not None:
        return calc
    value = values.parse_length_percentage([item])
    if value is None or value.value < 0:
        return None
    return value


def _parse_background_size_layer(components):
    if len(components) == 1:
        name = (
            _ascii_lower(components[0].value)
            if isinstance(components[0], tokenizer.IdentToken)
            else None
        )
        if name in _BACKGROUND_EXTENTS:
            return name
    if not 1 <= len(components) <= 2:
        return None
    values_ = []
    for component in components:
        value = _background_size_value(component)
        if value is None:
            return None
        values_.append(value)
    if len(values_) == 1:
        return (values_[0], "auto")
    return (values_[0], values_[1])


def _parse_background_size(items):
    layers = []
    for segment in _comma_layers(items):
        layer = _parse_background_size_layer(segment)
        if layer is None:
            return None
        layers.append(layer)
    return tuple(layers)


def _parse_background_repeat(items):
    layers = []
    for segment in _comma_layers(items):
        if len(segment) == 1 and isinstance(segment[0], tokenizer.IdentToken):
            name = _ascii_lower(segment[0].value)
            if name == "repeat-x":
                layers.append(("repeat", "no-repeat"))
                continue
            if name == "repeat-y":
                layers.append(("no-repeat", "repeat"))
                continue
            if name in _BACKGROUND_REPEATS:
                layers.append((name, name))
                continue
            return None
        if len(segment) != 2:
            return None
        keywords = []
        for component in segment:
            if not isinstance(component, tokenizer.IdentToken):
                return None
            name = _ascii_lower(component.value)
            if name not in _BACKGROUND_REPEATS:
                return None
            keywords.append(name)
        layers.append((keywords[0], keywords[1]))
    return tuple(layers)


def _parse_background_attachment(items):
    layers = []
    for segment in _comma_layers(items):
        if len(segment) != 1 or not isinstance(segment[0], tokenizer.IdentToken):
            return None
        name = _ascii_lower(segment[0].value)
        if name not in _BACKGROUND_ATTACHMENTS:
            return None
        layers.append(name)
    return tuple(layers)


def _background_box_layers(items, allowed):
    layers = []
    for segment in _comma_layers(items):
        if len(segment) != 1 or not isinstance(segment[0], tokenizer.IdentToken):
            return None
        name = _ascii_lower(segment[0].value)
        if name not in allowed:
            return None
        layers.append(name)
    return tuple(layers)


def _parse_background_origin(items):
    return _background_box_layers(items, _BACKGROUND_VISUAL_BOXES)


def _parse_background_clip(items):
    # css-backgrounds-4 adds ``text``; ``border-area`` and the combination
    # of the two are not implemented.
    return _background_box_layers(items, (*_BACKGROUND_VISUAL_BOXES, "text"))


def _parse_list_style_image(items):
    return values.parse_image(items)


def _parse_position_value(items):
    return values.parse_position(items)


# The initial value of each background longhand, in the shorthand's order.
_BACKGROUND_INITIAL_VALUES = {
    "background-image": ("none",),
    "background-position-x": (values.Percentage(0.0),),
    "background-position-y": (values.Percentage(0.0),),
    "background-size": (("auto", "auto"),),
    "background-repeat": (("repeat", "repeat"),),
    "background-attachment": ("scroll",),
    "background-origin": ("padding-box",),
    "background-clip": ("border-box",),
}
_BACKGROUND_INITIAL_COLOR = values.Color(0, 0, 0, 0)


def _is_slash(component):
    return isinstance(component, tokenizer.DelimToken) and component.value == "/"


def _repeat_prefix(components, index):
    """One ``<repeat-style>`` starting at ``index``; returns (used, value)."""
    component = components[index]
    if not isinstance(component, tokenizer.IdentToken):
        return 0, None
    name = _ascii_lower(component.value)
    if name == "repeat-x":
        return 1, ("repeat", "no-repeat")
    if name == "repeat-y":
        return 1, ("no-repeat", "repeat")
    if name not in _BACKGROUND_REPEATS:
        return 0, None
    if index + 1 < len(components) and isinstance(
        components[index + 1], tokenizer.IdentToken
    ):
        following = _ascii_lower(components[index + 1].value)
        if following in _BACKGROUND_REPEATS:
            return 2, (name, following)
    return 1, (name, name)


_MASK_MODES = frozenset({"alpha", "luminance", "match-source"})
_COORD_BOXES = frozenset(
    {"content-box", "padding-box", "border-box", "fill-box", "stroke-box", "view-box"}
)
_MASK_CLIPS = _COORD_BOXES | {"no-clip"}
_MASK_COMPOSITES = frozenset({"add", "subtract", "intersect", "exclude"})
_MASK_TYPES = ("luminance", "alpha")


def _keyword_list(allowed):
    return lambda items: _background_box_layers(items, allowed)


def _parse_mask_layer(components):
    """One ``<mask-layer>``; ``None`` when invalid."""
    image = position = size = repeat = composite = mode = None
    boxes = []
    no_clip = False
    index = 0
    count = len(components)
    while index < count:
        component = components[index]
        if image is None:
            parsed = values.parse_image([component])
            if parsed is not None:
                image = parsed
                index += 1
                continue
        if position is None:
            prefix = None
            for length in range(min(4, count - index), 0, -1):
                candidate = values.parse_position(
                    components[index : index + length], background=True
                )
                if candidate is not None:
                    prefix = (candidate, length)
                    break
            if prefix is not None:
                position, used = prefix
                index += used
                if index < count and _is_slash(components[index]):
                    index += 1
                    size_components = []
                    if index < count:
                        first = components[index]
                        name = (
                            _ascii_lower(first.value)
                            if isinstance(first, tokenizer.IdentToken)
                            else None
                        )
                        if name in _BACKGROUND_EXTENTS:
                            size_components.append(first)
                            index += 1
                        else:
                            while (
                                index < count
                                and len(size_components) < 2
                                and _background_size_value(components[index])
                                is not None
                            ):
                                size_components.append(components[index])
                                index += 1
                    size = _parse_background_size_layer(size_components)
                    if size is None:
                        return None
                continue
        if repeat is None:
            used, value = _repeat_prefix(components, index)
            if value is not None:
                repeat = value
                index += used
                continue
        if isinstance(component, tokenizer.IdentToken):
            name = _ascii_lower(component.value)
            if name in _COORD_BOXES and len(boxes) + no_clip < 2:
                boxes.append(name)
                index += 1
                continue
            if name == "no-clip" and not no_clip and len(boxes) < 2:
                no_clip = True
                index += 1
                continue
            if composite is None and name in _MASK_COMPOSITES:
                composite = name
                index += 1
                continue
            if mode is None and name in _MASK_MODES:
                mode = name
                index += 1
                continue
        return None

    if no_clip:
        origin = boxes[0] if boxes else "border-box"
        clip = "no-clip"
    elif len(boxes) == 1:
        origin = clip = boxes[0]
    elif len(boxes) == 2:
        origin, clip = boxes
    else:
        origin = clip = "border-box"

    return (
        "none" if image is None else image,
        values.Position(values.Percentage(0.0), values.Percentage(0.0))
        if position is None
        else position,
        ("auto", "auto") if size is None else size,
        ("repeat", "repeat") if repeat is None else repeat,
        origin,
        clip,
        "add" if composite is None else composite,
        "match-source" if mode is None else mode,
    )


def _parse_mask(items):
    segments = _split_comma_segments(items)
    if segments is None:
        return None
    images = []
    positions = []
    sizes = []
    repeats = []
    origins = []
    clips = []
    composites = []
    modes = []
    for segment in segments:
        components = _significant(segment)
        if not components:
            return None
        layer = _parse_mask_layer(components)
        if layer is None:
            return None
        image, position, size, repeat, origin, clip, composite, mode = layer
        images.append(image)
        positions.append(position)
        sizes.append(size)
        repeats.append(repeat)
        origins.append(origin)
        clips.append(clip)
        composites.append(composite)
        modes.append(mode)
    return {
        "mask-image": tuple(images),
        "mask-position": tuple(positions),
        "mask-size": tuple(sizes),
        "mask-repeat": tuple(repeats),
        "mask-origin": tuple(origins),
        "mask-clip": tuple(clips),
        "mask-composite": tuple(composites),
        "mask-mode": tuple(modes),
    }


def _parse_background_layer(components, final):
    """One ``<bg-layer>`` or ``<final-bg-layer>``; ``None`` when invalid."""
    image = position = size = repeat = attachment = None
    boxes = []
    clip_only = False
    color = None
    index = 0
    count = len(components)
    while index < count:
        component = components[index]
        if image is None:
            parsed = values.parse_image([component])
            if parsed is not None:
                image = parsed
                index += 1
                continue
        if position is None:
            prefix = None
            for length in range(min(4, count - index), 0, -1):
                candidate = values.parse_position(
                    components[index : index + length], background=True
                )
                if candidate is not None:
                    prefix = (candidate, length)
                    break
            if prefix is not None:
                position, used = prefix
                index += used
                if index < count and _is_slash(components[index]):
                    index += 1
                    size_components = []
                    if index < count:
                        first = components[index]
                        name = (
                            _ascii_lower(first.value)
                            if isinstance(first, tokenizer.IdentToken)
                            else None
                        )
                        if name in _BACKGROUND_EXTENTS:
                            size_components.append(first)
                            index += 1
                        else:
                            while (
                                index < count
                                and len(size_components) < 2
                                and _background_size_value(components[index])
                                is not None
                            ):
                                size_components.append(components[index])
                                index += 1
                    size = _parse_background_size_layer(size_components)
                    if size is None:
                        return None
                continue
        if repeat is None:
            used, value = _repeat_prefix(components, index)
            if value is not None:
                repeat = value
                index += used
                continue
        if attachment is None and isinstance(component, tokenizer.IdentToken):
            name = _ascii_lower(component.value)
            if name in _BACKGROUND_ATTACHMENTS:
                attachment = name
                index += 1
                continue
        if isinstance(component, tokenizer.IdentToken):
            name = _ascii_lower(component.value)
            if name in _BACKGROUND_VISUAL_BOXES and len(boxes) + clip_only < 2:
                boxes.append(name)
                index += 1
                continue
            if name == "text" and not clip_only and len(boxes) < 2:
                clip_only = True
                index += 1
                continue
        if final and color is None:
            parsed = values.parse_color([component])
            if parsed is not None:
                color = parsed
                index += 1
                continue
        return None

    if clip_only:
        # Backgrounds 4: a value only background-clip takes sets the clip,
        # and the origin to border-box unless a <visual-box> sets it.
        origin = boxes[0] if boxes else "border-box"
        clip = "text"
    else:
        origin = boxes[0] if boxes else "padding-box"
        clip = boxes[1] if len(boxes) == 2 else (boxes[0] if boxes else "border-box")
    return {
        "background-image": "none" if image is None else image,
        "background-position-x": values.Percentage(0.0)
        if position is None
        else position.x,
        "background-position-y": values.Percentage(0.0)
        if position is None
        else position.y,
        "background-size": size if size is not None else ("auto", "auto"),
        "background-repeat": repeat if repeat is not None else ("repeat", "repeat"),
        "background-attachment": attachment if attachment is not None else "scroll",
        "background-origin": origin,
        "background-clip": clip,
        "background-color": color,
    }


def _parse_background(items):
    """The ``background`` shorthand (CSS Backgrounds 3 section 2.10).

    ``<bg-layer>#, <final-bg-layer>``: a list of layers, the color only in
    the last one, one visual box setting origin and clip and two setting
    them in that order (Backgrounds 4 adds ``text``, which sets the clip and,
    with no visual box, the origin to border-box). Every background longhand
    is reset.
    """
    segments = []
    current = []
    for item in items:
        if getattr(item, "type", None) == "comma":
            segments.append(current)
            current = []
        else:
            current.append(item)
    segments.append(current)
    layers = []
    for segment in segments:
        components = _significant(segment)
        if not components:
            return None
        layers.append(components)
    parsed_layers = []
    for index, components in enumerate(layers):
        layer = _parse_background_layer(components, index == len(layers) - 1)
        if layer is None:
            return None
        parsed_layers.append(layer)

    result = {}
    for name in _BACKGROUND_INITIAL_VALUES:
        result[name] = tuple(layer.pop(name) for layer in parsed_layers)
    color = parsed_layers[-1].pop("background-color")
    for layer in parsed_layers[:-1]:
        if layer.pop("background-color") is not None:
            return None
    result["background-color"] = _BACKGROUND_INITIAL_COLOR if color is None else color
    return result


def _is_auto(component):
    return (
        isinstance(component, tokenizer.IdentToken)
        and _ascii_lower(component.value) == "auto"
    )


def _parse_outline(items):
    """The ``outline`` shorthand (CSS UI 4 section 3.1).

    ``<'outline-width'> || <'outline-style'> || <'outline-color'>``, with
    css-ui-4's ambiguous-``auto`` rule: a lone ``auto``, or an ``auto``
    given with a width but without an explicit style or color, sets both
    outline-style and outline-color to ``auto``. A second ``auto``
    explicitly covers the other of the two, so ``outline: auto auto`` is
    the same as ``outline: auto``; with both a style and a color already
    given, an ``auto`` has no group left and the declaration is invalid.
    """
    components = _significant(items)
    if not 1 <= len(components) <= 3:
        return None
    width = style = color = _MISSING
    autos = 0
    for component in components:
        if _is_auto(component):
            autos += 1
            if autos > 2:
                return None
            continue
        value = _parse_border_width([component])
        if value is not None and width is _MISSING:
            width = value
            continue
        value = _keyword_set(*_OUTLINE_STYLES)([component])
        if value is not None and style is _MISSING:
            style = value
            continue
        value = _parse_outline_color([component])
        if value is not None and color is _MISSING:
            color = value
            continue
        return None
    if autos:
        if style is not _MISSING and color is not _MISSING:
            return None
        if style is _MISSING:
            style = "auto"
        if color is _MISSING:
            color = "auto"
    return {
        "outline-width": "medium" if width is _MISSING else width,
        "outline-style": "none" if style is _MISSING else style,
        "outline-color": "auto" if color is _MISSING else color,
    }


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
        ("list-style-type", "list-style-position", "list-style-image"),
        _parse_list_style,
    )
    shorthands["text-decoration"] = Shorthand(
        "text-decoration",
        (
            "text-decoration-line",
            "text-decoration-thickness",
            "text-decoration-style",
            "text-decoration-color",
        ),
        _parse_text_decoration,
    )
    shorthands["background-position"] = Shorthand(
        "background-position",
        ("background-position-x", "background-position-y"),
        _parse_background_position_shorthand,
    )
    shorthands["background"] = Shorthand(
        "background",
        (
            "background-image",
            "background-position-x",
            "background-position-y",
            "background-size",
            "background-repeat",
            "background-attachment",
            "background-origin",
            "background-clip",
            "background-color",
        ),
        _parse_background,
    )

    # Roadmap step 9a: the common properties.
    shorthands["outline"] = Shorthand(
        "outline",
        ("outline-width", "outline-style", "outline-color"),
        _parse_outline,
    )
    shorthands["font"] = Shorthand(
        "font",
        (
            "font-style",
            "font-variant-caps",
            "font-weight",
            "font-width",
            "font-size",
            "line-height",
            "font-family",
            "font-variant-ligatures",
            "font-variant-position",
            "font-variant-numeric",
            "font-variant-east-asian",
            "font-variant-alternates",
            "font-variant-emoji",
            "font-feature-settings",
            "font-variation-settings",
            "font-kerning",
            "font-optical-sizing",
            "font-size-adjust",
            "font-language-override",
        ),
        _parse_font,
    )
    shorthands["font-variant"] = Shorthand(
        "font-variant",
        (
            "font-variant-ligatures",
            "font-variant-caps",
            "font-variant-alternates",
            "font-variant-numeric",
            "font-variant-east-asian",
            "font-variant-position",
            "font-variant-emoji",
        ),
        _parse_font_variant,
    )
    shorthands["font-synthesis"] = Shorthand(
        "font-synthesis",
        (
            "font-synthesis-weight",
            "font-synthesis-style",
            "font-synthesis-small-caps",
            "font-synthesis-position",
        ),
        _parse_font_synthesis,
    )
    shorthands["white-space"] = Shorthand(
        "white-space",
        ("white-space-collapse", "text-wrap-mode"),
        _parse_white_space,
    )
    shorthands["text-wrap"] = Shorthand(
        "text-wrap", ("text-wrap-mode", "text-wrap-style"), _parse_text_wrap
    )
    shorthands["flex-flow"] = Shorthand(
        "flex-flow", ("flex-direction", "flex-wrap"), _parse_flex_flow
    )
    shorthands["flex"] = Shorthand(
        "flex", ("flex-grow", "flex-shrink", "flex-basis"), _parse_flex
    )
    shorthands["gap"] = Shorthand("gap", ("row-gap", "column-gap"), _parse_gap)
    shorthands["place-content"] = Shorthand(
        "place-content", ("align-content", "justify-content"), _parse_place_content
    )
    shorthands["place-items"] = Shorthand(
        "place-items", ("align-items", "justify-items"), _parse_place_items
    )
    shorthands["place-self"] = Shorthand(
        "place-self", ("align-self", "justify-self"), _parse_place_self
    )
    shorthands["border-radius"] = Shorthand(
        "border-radius", _BORDER_RADIUS_CORNERS, _parse_border_radius
    )

    # Roadmap step 9e. The shorthand also resets the level 2 longhands this
    # engine does not support yet (animation-timeline and animation-range-*)
    # the way ``font`` leaves out the font longhands it does not track.
    shorthands["transition"] = Shorthand(
        "transition",
        (
            "transition-property",
            "transition-duration",
            "transition-timing-function",
            "transition-delay",
            "transition-behavior",
        ),
        _parse_transition,
    )
    shorthands["animation"] = Shorthand(
        "animation",
        (
            "animation-name",
            "animation-duration",
            "animation-timing-function",
            "animation-delay",
            "animation-iteration-count",
            "animation-direction",
            "animation-fill-mode",
            "animation-play-state",
            "animation-composition",
        ),
        _parse_animation,
    )

    # Roadmap step 9f: grid shorthands.
    shorthands["grid-row"] = Shorthand(
        "grid-row", ("grid-row-start", "grid-row-end"), _parse_grid_row
    )
    shorthands["grid-column"] = Shorthand(
        "grid-column", ("grid-column-start", "grid-column-end"), _parse_grid_column
    )
    shorthands["grid-area"] = Shorthand(
        "grid-area",
        ("grid-row-start", "grid-column-start", "grid-row-end", "grid-column-end"),
        _parse_grid_area,
    )
    shorthands["grid-template"] = Shorthand(
        "grid-template",
        ("grid-template-rows", "grid-template-columns", "grid-template-areas"),
        _parse_grid_template,
    )
    shorthands["grid"] = Shorthand(
        "grid",
        (
            "grid-template-rows",
            "grid-template-columns",
            "grid-template-areas",
            "grid-auto-rows",
            "grid-auto-columns",
            "grid-auto-flow",
        ),
        _parse_grid,
    )

    # Roadmap step 9g: logical shorthands (CSS Logical Properties 1).
    for prefix, item_parser in (
        ("margin", _length_percentage(allow_auto=True)),
        ("padding", _length_percentage(allow_negative=False)),
        ("inset", _length_percentage(allow_auto=True)),
    ):
        for axis in ("block", "inline"):
            shorthand_name = f"{prefix}-{axis}"
            pair = (f"{prefix}-{axis}-start", f"{prefix}-{axis}-end")
            shorthands[shorthand_name] = Shorthand(
                shorthand_name, pair, _pair_shorthand(pair, item_parser)
            )

    for suffix, item_parser in (
        ("width", _parse_border_width),
        ("style", _keyword_set(*_BORDER_STYLES)),
        ("color", _parse_color_value),
    ):
        for axis in ("block", "inline"):
            shorthand_name = f"border-{axis}-{suffix}"
            pair = (f"border-{axis}-start-{suffix}", f"border-{axis}-end-{suffix}")
            shorthands[shorthand_name] = Shorthand(
                shorthand_name, pair, _pair_shorthand(pair, item_parser)
            )

    for name, sides in (
        ("border-block", ("block-start", "block-end")),
        ("border-inline", ("inline-start", "inline-end")),
        ("border-block-start", ("block-start",)),
        ("border-block-end", ("block-end",)),
        ("border-inline-start", ("inline-start",)),
        ("border-inline-end", ("inline-end",)),
    ):
        names = []
        for side in sides:
            names.extend(
                (f"border-{side}-width", f"border-{side}-style", f"border-{side}-color")
            )
        shorthands[name] = Shorthand(name, tuple(names), _border_shorthand(sides))

    shorthands["marker"] = Shorthand(
        "marker", ("marker-start", "marker-mid", "marker-end"), _parse_marker
    )
    shorthands["mask"] = Shorthand(
        "mask",
        (
            "mask-image",
            "mask-position",
            "mask-size",
            "mask-repeat",
            "mask-origin",
            "mask-clip",
            "mask-composite",
            "mask-mode",
        ),
        _parse_mask,
    )
    shorthands["container"] = Shorthand(
        "container",
        ("container-name", "container-type"),
        _parse_container_shorthand,
    )

    # Roadmap step 9i: scroll and overscroll shorthands.
    shorthands["scroll-margin"] = Shorthand(
        "scroll-margin",
        (
            "scroll-margin-top",
            "scroll-margin-right",
            "scroll-margin-bottom",
            "scroll-margin-left",
        ),
        _box_shorthand(
            (
                "scroll-margin-top",
                "scroll-margin-right",
                "scroll-margin-bottom",
                "scroll-margin-left",
            ),
            _length(allow_negative=True),
        ),
    )
    shorthands["scroll-padding"] = Shorthand(
        "scroll-padding",
        (
            "scroll-padding-top",
            "scroll-padding-right",
            "scroll-padding-bottom",
            "scroll-padding-left",
        ),
        _box_shorthand(
            (
                "scroll-padding-top",
                "scroll-padding-right",
                "scroll-padding-bottom",
                "scroll-padding-left",
            ),
            _length_percentage(allow_auto=True, allow_negative=False),
        ),
    )
    for axis in ("block", "inline"):
        sm_pair = (f"scroll-margin-{axis}-start", f"scroll-margin-{axis}-end")
        shorthands[f"scroll-margin-{axis}"] = Shorthand(
            f"scroll-margin-{axis}",
            sm_pair,
            _pair_shorthand(sm_pair, _length(allow_negative=True)),
        )
        sp_pair = (f"scroll-padding-{axis}-start", f"scroll-padding-{axis}-end")
        shorthands[f"scroll-padding-{axis}"] = Shorthand(
            f"scroll-padding-{axis}",
            sp_pair,
            _pair_shorthand(
                sp_pair, _length_percentage(allow_auto=True, allow_negative=False)
            ),
        )
    shorthands["overscroll-behavior"] = Shorthand(
        "overscroll-behavior",
        ("overscroll-behavior-x", "overscroll-behavior-y"),
        _parse_overscroll_behavior,
    )

    # CSS Cascade 5: every longhand but direction and unicode-bidi, custom
    # properties aside. It takes only the CSS-wide keywords and var(), which
    # parse_declaration handles for every shorthand.
    shorthands["all"] = Shorthand(
        "all",
        tuple(name for name in LONGHANDS if name not in ("direction", "unicode-bidi")),
        lambda items: None,
    )

    return shorthands


def _split_top_slashes(items):
    """Split component values on top-level ``/`` delimiters."""
    parts = [[]]
    for item in items:
        if _is_slash(item):
            parts.append([])
        else:
            parts[-1].append(item)
    return [_significant(part) for part in parts]


def _parse_grid_axis_pair(start_name, end_name):
    def parse(items):
        parts = _split_top_slashes(items)
        if len(parts) > 2 or any(not part for part in parts):
            return None
        start = _parse_grid_line(parts[0])
        if start is None:
            return None
        if len(parts) == 2:
            end = _parse_grid_line(parts[1])
            if end is None:
                return None
        else:
            end = start if _is_custom_ident_grid_line(start) else "auto"
        return {start_name: start, end_name: end}

    return parse


_parse_grid_row = _parse_grid_axis_pair("grid-row-start", "grid-row-end")
_parse_grid_column = _parse_grid_axis_pair("grid-column-start", "grid-column-end")


def _parse_grid_area(items):
    parts = _split_top_slashes(items)
    if not (1 <= len(parts) <= 4) or any(not part for part in parts):
        return None
    parsed = []
    for part in parts:
        line = _parse_grid_line(part)
        if line is None:
            return None
        parsed.append(line)
    row_start = parsed[0]
    col_start = (
        parsed[1]
        if len(parsed) >= 2
        else (row_start if _is_custom_ident_grid_line(row_start) else "auto")
    )
    row_end = (
        parsed[2]
        if len(parsed) >= 3
        else (row_start if _is_custom_ident_grid_line(row_start) else "auto")
    )
    col_end = (
        parsed[3]
        if len(parsed) == 4
        else (col_start if _is_custom_ident_grid_line(col_start) else "auto")
    )
    return {
        "grid-row-start": row_start,
        "grid-column-start": col_start,
        "grid-row-end": row_end,
        "grid-column-end": col_end,
    }


def _parse_grid_template(items):
    items = _significant(items)
    if len(items) == 1 and isinstance(items[0], tokenizer.IdentToken):
        if _ascii_lower(items[0].value) == "none":
            return {
                "grid-template-rows": "none",
                "grid-template-columns": "none",
                "grid-template-areas": "none",
            }
        return None
    parts = _split_top_slashes(items)
    if len(parts) > 2 or any(not part for part in parts):
        return None
    if len(parts) == 2:
        rows = _parse_grid_template_tracks(parts[0])
        cols = _parse_grid_template_tracks(parts[1])
        if rows is not None and cols is not None:
            return {
                "grid-template-rows": rows,
                "grid-template-columns": cols,
                "grid-template-areas": "none",
            }

    # ASCII-art form: [ <line-names>? <string> <track-size>? <line-names>? ]+ [ / <explicit-track-list> ]?
    left = parts[0]
    row_line_names = []
    row_tracks = []
    row_strings = []
    pending_names = ()
    idx = 0
    n = len(left)
    if idx < n:
        names = _parse_line_names(left[idx])
        if names is not None:
            pending_names = names
            idx += 1
    while idx < n:
        row_line_names.append(pending_names)
        if not isinstance(left[idx], tokenizer.StringToken):
            return None
        row_strings.append(left[idx])
        idx += 1
        if (
            idx < n
            and not isinstance(left[idx], tokenizer.StringToken)
            and _parse_line_names(left[idx]) is None
        ):
            if (
                isinstance(left[idx], parser.Function)
                and _ascii_lower(left[idx].name) == "repeat"
            ):
                return None
            ts = _parse_track_size(left[idx])
            if ts is None:
                return None
            row_tracks.append(ts)
            idx += 1
        else:
            row_tracks.append("auto")
        after_names = ()
        if idx < n:
            names = _parse_line_names(left[idx])
            if names is not None:
                after_names = names
                idx += 1
        if idx < n:
            before_next = ()
            names = _parse_line_names(left[idx])
            if names is not None:
                before_next = names
                idx += 1
            pending_names = after_names + before_next
        else:
            row_line_names.append(after_names)

    if not row_strings:
        return None
    areas = _parse_grid_template_areas(row_strings)
    if areas is None:
        return None
    rows = values.GridTrackList(tuple(row_line_names), tuple(row_tracks))
    if len(parts) == 2:
        cols = _parse_track_list(parts[1], allow_repeat=False, allow_auto_repeat=False)
        if cols is None:
            return None
    else:
        cols = "none"
    return {
        "grid-template-rows": rows,
        "grid-template-columns": cols,
        "grid-template-areas": areas,
    }


def _parse_auto_flow_prefix(items):
    """Parse ``[ auto-flow && dense? ]`` at the start of one side of ``grid``."""
    if not items:
        return None, 0
    saw_auto_flow = False
    saw_dense = False
    idx = 0
    while idx < min(2, len(items)):
        item = items[idx]
        if not isinstance(item, tokenizer.IdentToken):
            break
        kw = _ascii_lower(item.value)
        if kw == "auto-flow" and not saw_auto_flow:
            saw_auto_flow = True
            idx += 1
        elif kw == "dense" and not saw_dense:
            saw_dense = True
            idx += 1
        else:
            break
    if not saw_auto_flow:
        return None, 0
    return saw_dense, idx


def _parse_grid(items):
    template = _parse_grid_template(items)
    if template is not None:
        template["grid-auto-rows"] = ("auto",)
        template["grid-auto-columns"] = ("auto",)
        template["grid-auto-flow"] = "row"
        return template

    parts = _split_top_slashes(items)
    if len(parts) != 2 or not parts[0] or not parts[1]:
        return None
    left, right = parts

    dense, used = _parse_auto_flow_prefix(left)
    if dense is not None:
        auto_rows = (
            ("auto",) if used == len(left) else _parse_grid_auto_tracks(left[used:])
        )
        if auto_rows is None:
            return None
        cols = _parse_grid_template_tracks(right)
        if cols is None:
            return None
        return {
            "grid-template-rows": "none",
            "grid-template-columns": cols,
            "grid-template-areas": "none",
            "grid-auto-rows": auto_rows,
            "grid-auto-columns": ("auto",),
            "grid-auto-flow": "dense" if dense else "row",
        }

    dense, used = _parse_auto_flow_prefix(right)
    if dense is not None:
        rows = _parse_grid_template_tracks(left)
        if rows is None:
            return None
        auto_cols = (
            ("auto",) if used == len(right) else _parse_grid_auto_tracks(right[used:])
        )
        if auto_cols is None:
            return None
        return {
            "grid-template-rows": rows,
            "grid-template-columns": "none",
            "grid-template-areas": "none",
            "grid-auto-rows": ("auto",),
            "grid-auto-columns": auto_cols,
            "grid-auto-flow": "column dense" if dense else "column",
        }

    return None


LONGHANDS = _build_longhands()
SHORTHANDS = _build_shorthands()


def _build_logical_metadata():
    """Logical property groups and Writing Modes 4 §6.4 mapping tables."""
    group = {
        "width": ("size", False),
        "height": ("size", False),
        "inline-size": ("size", True),
        "block-size": ("size", True),
        "min-width": ("min-size", False),
        "min-height": ("min-size", False),
        "min-inline-size": ("min-size", True),
        "min-block-size": ("min-size", True),
        "max-width": ("max-size", False),
        "max-height": ("max-size", False),
        "max-inline-size": ("max-size", True),
        "max-block-size": ("max-size", True),
    }
    phys_sides = ("top", "right", "bottom", "left")
    log_sides = ("block-start", "block-end", "inline-start", "inline-end")
    group["overflow-x"] = ("overflow", False)
    group["overflow-y"] = ("overflow", False)
    group["overflow-block"] = ("overflow", True)
    group["overflow-inline"] = ("overflow", True)
    group["overscroll-behavior-x"] = ("overscroll-behavior", False)
    group["overscroll-behavior-y"] = ("overscroll-behavior", False)
    group["overscroll-behavior-block"] = ("overscroll-behavior", True)
    group["overscroll-behavior-inline"] = ("overscroll-behavior", True)
    for side in phys_sides:
        group[f"margin-{side}"] = ("margin", False)
        group[f"scroll-margin-{side}"] = ("scroll-margin", False)
        group[f"scroll-padding-{side}"] = ("scroll-padding", False)
        group[f"padding-{side}"] = ("padding", False)
        group[side] = ("inset", False)
        group[f"border-{side}-width"] = ("border-width", False)
        group[f"border-{side}-style"] = ("border-style", False)
        group[f"border-{side}-color"] = ("border-color", False)
    for side in log_sides:
        group[f"margin-{side}"] = ("margin", True)
        group[f"scroll-margin-{side}"] = ("scroll-margin", True)
        group[f"scroll-padding-{side}"] = ("scroll-padding", True)
        group[f"padding-{side}"] = ("padding", True)
        group[f"inset-{side}"] = ("inset", True)
        group[f"border-{side}-width"] = ("border-width", True)
        group[f"border-{side}-style"] = ("border-style", True)
        group[f"border-{side}-color"] = ("border-color", True)
    for corner in _BORDER_RADIUS_CORNERS:
        group[corner] = ("border-radius", False)
    for corner in (
        "border-start-start-radius",
        "border-start-end-radius",
        "border-end-start-radius",
        "border-end-end-radius",
    ):
        group[corner] = ("border-radius", True)

    # Writing Modes 4 §6.4: (writing-mode, direction) ->
    # (inline_dim, block_dim, block_start, block_end, inline_start, inline_end)
    axis_table = {
        ("horizontal-tb", "ltr"): ("width", "height", "top", "bottom", "left", "right"),
        ("horizontal-tb", "rtl"): ("width", "height", "top", "bottom", "right", "left"),
        ("vertical-rl", "ltr"): ("height", "width", "right", "left", "top", "bottom"),
        ("vertical-rl", "rtl"): ("height", "width", "right", "left", "bottom", "top"),
        ("sideways-rl", "ltr"): ("height", "width", "right", "left", "top", "bottom"),
        ("sideways-rl", "rtl"): ("height", "width", "right", "left", "bottom", "top"),
        ("vertical-lr", "ltr"): ("height", "width", "left", "right", "top", "bottom"),
        ("vertical-lr", "rtl"): ("height", "width", "left", "right", "bottom", "top"),
        ("sideways-lr", "ltr"): ("height", "width", "left", "right", "bottom", "top"),
        ("sideways-lr", "rtl"): ("height", "width", "left", "right", "top", "bottom"),
    }

    to_physical = {}
    for key, (inline_dim, block_dim, bs, be, is_, ie) in axis_table.items():
        mapping = {
            "inline-size": inline_dim,
            "block-size": block_dim,
            "min-inline-size": f"min-{inline_dim}",
            "min-block-size": f"min-{block_dim}",
            "max-inline-size": f"max-{inline_dim}",
            "max-block-size": f"max-{block_dim}",
        }
        side_map = {
            "block-start": bs,
            "block-end": be,
            "inline-start": is_,
            "inline-end": ie,
        }
        if inline_dim == "width":
            mapping["overflow-inline"] = "overflow-x"
            mapping["overflow-block"] = "overflow-y"
            mapping["overscroll-behavior-inline"] = "overscroll-behavior-x"
            mapping["overscroll-behavior-block"] = "overscroll-behavior-y"
        else:
            mapping["overflow-inline"] = "overflow-y"
            mapping["overflow-block"] = "overflow-x"
            mapping["overscroll-behavior-inline"] = "overscroll-behavior-y"
            mapping["overscroll-behavior-block"] = "overscroll-behavior-x"
        for log_side, phys_side in side_map.items():
            mapping[f"margin-{log_side}"] = f"margin-{phys_side}"
            mapping[f"scroll-margin-{log_side}"] = f"scroll-margin-{phys_side}"
            mapping[f"scroll-padding-{log_side}"] = f"scroll-padding-{phys_side}"
            mapping[f"padding-{log_side}"] = f"padding-{phys_side}"
            mapping[f"inset-{log_side}"] = phys_side
            mapping[f"border-{log_side}-width"] = f"border-{phys_side}-width"
            mapping[f"border-{log_side}-style"] = f"border-{phys_side}-style"
            mapping[f"border-{log_side}-color"] = f"border-{phys_side}-color"

        for b_key, b_phys in (("start", bs), ("end", be)):
            for i_key, i_phys in (("start", is_), ("end", ie)):
                v = b_phys if b_phys in ("top", "bottom") else i_phys
                h = i_phys if i_phys in ("left", "right") else b_phys
                mapping[f"border-{b_key}-{i_key}-radius"] = f"border-{v}-{h}-radius"

        to_physical[key] = mapping

    return group, frozenset(n for n, (_, l) in group.items() if l), to_physical


LOGICAL_GROUP, LOGICAL_LONGHANDS, LOGICAL_TO_PHYSICAL = _build_logical_metadata()


def is_supported(name: str) -> bool:
    """Whether ``name`` (case-insensitive) is a supported property or shorthand."""
    name = _canonical_name(name)
    return name in LONGHANDS or name in SHORTHANDS


def _normalize_name(name: str) -> str:
    if name.startswith("--"):
        return name
    return _ascii_lower(name)


# Legacy property-name aliases. The current Editor's Draft keeps the old name
# as a legacy alias of the new property, so a declaration under it expands to
# the canonical longhand and the cascade only ever sees one name.
PROPERTY_ALIASES = {
    "font-stretch": "font-width",
    # css-text-4 keeps ``word-wrap`` as a legacy name of ``overflow-wrap``,
    # and css-ui-4 requires the two ``-webkit-`` legacy spellings.
    "word-wrap": "overflow-wrap",
    "-webkit-appearance": "appearance",
    "-webkit-user-select": "user-select",
    # The Compat Standard's legacy transition and animation names.
    "-webkit-transition": "transition",
    "-webkit-transition-property": "transition-property",
    "-webkit-transition-duration": "transition-duration",
    "-webkit-transition-timing-function": "transition-timing-function",
    "-webkit-transition-delay": "transition-delay",
    "-webkit-animation": "animation",
    "-webkit-animation-name": "animation-name",
    "-webkit-animation-duration": "animation-duration",
    "-webkit-animation-timing-function": "animation-timing-function",
    "-webkit-animation-delay": "animation-delay",
    "-webkit-animation-iteration-count": "animation-iteration-count",
    "-webkit-animation-direction": "animation-direction",
    "-webkit-animation-fill-mode": "animation-fill-mode",
    "-webkit-animation-play-state": "animation-play-state",
    # CSS Box Alignment 3 / CSS Gaps 1 legacy grid-gap names.
    "grid-gap": "gap",
    "grid-row-gap": "row-gap",
    "grid-column-gap": "column-gap",
    # Compat Standard legacy filter and mask names.
    "-webkit-filter": "filter",
    "-webkit-mask": "mask",
    "-webkit-mask-image": "mask-image",
    "-webkit-mask-position": "mask-position",
    "-webkit-mask-repeat": "mask-repeat",
    "-webkit-mask-size": "mask-size",
    "-webkit-mask-origin": "mask-origin",
    "-webkit-mask-clip": "mask-clip",
    "-webkit-mask-composite": "mask-composite",
}

# The Compat Standard's other ``-webkit-`` names, and the older logical ones,
# that Chrome treats as aliases of a property this engine supports.
_PLAIN_WEBKIT_NAMES = [
    "align-content",
    "align-items",
    "align-self",
    "animation-delay",
    "animation-direction",
    "animation-fill-mode",
    "backface-visibility",
    "background-clip",
    "background-origin",
    "background-size",
    "border-bottom-left-radius",
    "border-bottom-right-radius",
    "border-radius",
    "border-top-left-radius",
    "border-top-right-radius",
    "box-shadow",
    "box-sizing",
    "clip-path",
    "column-gap",
    "filter",
    "flex",
    "flex-basis",
    "flex-direction",
    "flex-flow",
    "flex-grow",
    "flex-shrink",
    "flex-wrap",
    "font-feature-settings",
    "justify-content",
    "mask",
    "mask-clip",
    "mask-composite",
    "mask-image",
    "mask-origin",
    "mask-position",
    "mask-repeat",
    "mask-size",
    "opacity",
    "order",
    "perspective",
    "perspective-origin",
    "shape-image-threshold",
    "shape-margin",
    "shape-outside",
    "transform",
    "transform-origin",
    "transform-style",
    "writing-mode",
]
PROPERTY_ALIASES.update({f"-webkit-{name}": name for name in _PLAIN_WEBKIT_NAMES})
PROPERTY_ALIASES.update(
    {
        f"-webkit-{box}-{old}": f"{box}-{new}"
        for box in ("margin", "padding", "border")
        for old, new in (
            ("start", "inline-start"),
            ("end", "inline-end"),
            ("before", "block-start"),
            ("after", "block-end"),
        )
    }
)
PROPERTY_ALIASES.update(
    {
        f"-webkit-border-{old}-{part}": f"border-{new}-{part}"
        for old, new in (
            ("start", "inline-start"),
            ("end", "inline-end"),
            ("before", "block-start"),
            ("after", "block-end"),
        )
        for part in ("color", "style", "width")
    }
)
PROPERTY_ALIASES.update(
    {
        f"-webkit-{limit}logical-{old}": f"{limit}{new}"
        for limit in ("", "min-", "max-")
        for old, new in (("width", "inline-size"), ("height", "block-size"))
    }
)


def _space():
    return tokenizer.WhitespaceToken(" ")


def _legacy_border_radius(items):
    """Two values without a slash are the horizontal and vertical radius."""
    words = _significant(items)
    if len(words) != 2 or any(
        isinstance(word, tokenizer.DelimToken) and word.value == "/" for word in words
    ):
        return items
    return [words[0], tokenizer.DelimToken("/"), words[1]]


def _legacy_background_size(items):
    """A single length-percentage sets both axes, in every layer."""
    result = []
    layer = []
    for item in [*items, None]:
        if item is not None and item.type != "comma":
            layer.append(item)
            continue
        words = _significant(layer)
        if len(words) == 1 and not isinstance(words[0], tokenizer.IdentToken):
            layer = [words[0], _space(), words[0]]
        result.extend(layer)
        if item is not None:
            result.append(item)
        layer = []
    return result


def _legacy_perspective(items):
    """A unitless number is a length in pixels."""
    words = _significant(items)
    if len(words) == 1 and isinstance(words[0], tokenizer.NumberToken):
        return parser.parse_component_value_list(f"{words[0].value}px")
    return items


_LEGACY_COMPOSITE_OPERATORS = {
    "source-over": "add",
    "source-in": "intersect",
    "source-out": "subtract",
    "xor": "exclude",
}


def _legacy_mask_composite(items):
    """The old compositing operator names of the prefixed property."""
    result = []
    for item in items:
        if isinstance(item, tokenizer.IdentToken):
            name = _LEGACY_COMPOSITE_OPERATORS.get(_ascii_lower(item.value))
            if name is not None:
                item = tokenizer.IdentToken(name)
        result.append(item)
    return result


def _legacy_background_origin(items):
    """``content``, ``padding`` and ``border`` name the three boxes."""
    result = []
    for item in items:
        if isinstance(item, tokenizer.IdentToken):
            name = _ascii_lower(item.value)
            if name in ("content", "padding", "border"):
                item = tokenizer.IdentToken(f"{name}-box")
        result.append(item)
    return result


_LEGACY_VALUE_FORMS = {
    "-webkit-background-origin": _legacy_background_origin,
    "-webkit-border-radius": _legacy_border_radius,
    "-webkit-background-size": _legacy_background_size,
    "-webkit-perspective": _legacy_perspective,
    "-webkit-mask-composite": _legacy_mask_composite,
}


def _canonical_name(name: str) -> str:
    """The canonical table name: lowercased, and a legacy alias resolved."""
    name = _normalize_name(name)
    return PROPERTY_ALIASES.get(name, name)


def _contains_var(items):
    """Whether a component value list needs substitution: it contains a
    ``var()`` or an ``env()`` at any depth.

    Walks the tree with an explicit stack, so hostile nesting cannot raise
    ``RecursionError``.
    """
    stack = [items]
    while stack:
        current = stack.pop()
        for item in current:
            if isinstance(item, parser.Function):
                if _ascii_lower(item.name) in _SUBSTITUTION_FUNCTIONS:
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


# CSS Color 4 §B and CSS Values 4 §C: the properties that accept hashless hex
# colors or unitless lengths when parsed in quirks mode.
_QUIRKY_VALUE_PROPERTIES = frozenset(
    {
        # CSS Color 4 §B
        "background-color",
        "border-color",
        "border-top-color",
        "border-right-color",
        "border-bottom-color",
        "border-left-color",
        "color",
        # CSS Values 4 §C (clip is not supported)
        "background-position",
        "border-spacing",
        "border-top-width",
        "border-right-width",
        "border-bottom-width",
        "border-left-width",
        "border-width",
        "bottom",
        "font-size",
        "height",
        "left",
        "letter-spacing",
        "margin-right",
        "margin-left",
        "margin-top",
        "margin-bottom",
        "margin",
        "max-height",
        "max-width",
        "min-height",
        "min-width",
        "padding-top",
        "padding-right",
        "padding-bottom",
        "padding-left",
        "padding",
        "right",
        "text-indent",
        "top",
        "vertical-align",
        "width",
        "word-spacing",
    }
)


def parse_declaration(
    name: str, value: str | Sequence[Any], *, quirks: bool = False
) -> dict[str, Any] | None:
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

    A legacy alias name (:data:`PROPERTY_ALIASES`) validates as its canonical
    property, and the result carries the canonical longhand name, so
    ``font-stretch`` never appears as a cascading longhand.

    A supported normal property whose value contains a well-formed ``var()``
    returns one shared :class:`PendingSubstitution` for every longhand it
    covers. A malformed ``var()`` is invalid at parse time and returns
    ``None``, for custom properties too.
    """
    legacy_form = _LEGACY_VALUE_FORMS.get(_normalize_name(name))
    name = _canonical_name(name)
    items = _component_list(value)
    if legacy_form is not None and not _contains_var(items):
        items = legacy_form(list(items))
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

    use_quirks = quirks and name in _QUIRKY_VALUE_PROPERTIES
    shorthand = SHORTHANDS.get(name)
    if shorthand is not None:
        return (
            shorthand.parse(items, quirks=True)
            if use_quirks
            else shorthand.parse(items)
        )

    prop = LONGHANDS.get(name)
    if prop is not None:
        parsed = prop.parse(items, quirks=True) if use_quirks else prop.parse(items)
        if parsed is None:
            return None
        return {name: parsed}

    return None


# Internal keywords that only a user-agent sheet may write. They are not in
# any public keyword set; ``parse_user_agent_declaration`` is the one entry
# point that accepts them, and the compute step resolves each to an ordinary
# value, so no computed value is ever one of these.
INTERNAL_TH_CENTER = "-internal-th-center"
INTERNAL_TABLE_ALIGN = "-internal-table-align"
_INTERNAL_TEXT_ALIGNS = frozenset({INTERNAL_TH_CENTER, INTERNAL_TABLE_ALIGN})


_NEGATIVE_SVG_HINT_LENGTH = _length_percentage(
    allow_auto=False, allow_negative=True, allow_unitless=True
)


def parse_presentational_hint(
    name: str, value: str | Sequence[Any]
) -> dict[str, Any] | None:
    """Parse one presentational hint declaration.

    Matches :func:`parse_declaration`, except SVG ``rx``/``ry`` presentation
    attributes preserve negative ``<length-percentage>`` values in computed
    style (Chrome treats them as ``auto`` at draw time while still exposing
    the negative computed value).
    """
    parsed = parse_declaration(name, value)
    if parsed is None and _canonical_name(name) in ("rx", "ry"):
        hint_val = _NEGATIVE_SVG_HINT_LENGTH(_component_list(value))
        if hint_val is not None:
            return {_canonical_name(name): hint_val}
    return parsed


def parse_user_agent_declaration(
    name: str, value: str | Sequence[Any], *, quirks: bool = False
) -> dict[str, Any] | None:
    """:func:`parse_declaration` plus the user-agent-only internal keywords.

    Only the stylesheet parser calls this, and only for ``Origin.USER_AGENT``
    sheets. ``text-align: -internal-th-center`` is HTML section 15.3.8's
    rule for ``th``, which cannot be a selector, and
    ``-internal-table-align`` is where ``align`` stops at a ``table``.
    """
    if _canonical_name(name) == "text-align":
        item = _single(_strip(list(_component_list(value))))
        if (
            isinstance(item, tokenizer.IdentToken)
            and _ascii_lower(item.value) in _INTERNAL_TEXT_ALIGNS
        ):
            return {"text-align": _ascii_lower(item.value)}
    return parse_declaration(name, value, quirks=quirks)


def collapse_all(name: str, parsed: dict) -> dict:
    """An expanded ``all`` as the single ``{"all": value}`` entry that the
    stylesheet, the cascade and block serialization keep, so a rule with
    ``all`` costs what one declaration does rather than hundreds."""
    return {"all": next(iter(parsed.values()))} if name == "all" else parsed


def declaration_status(name: str, value: str | Sequence[Any]) -> str | None:
    """Why one declaration does not validate, or ``None`` when it does.

    Takes the same arguments as :func:`parse_declaration` and classifies the
    failure the same way, without changing what ``parse_declaration`` does:

    - ``"unknown property"``: the name is not in the table (nor a custom
      property, nor a legacy alias);
    - ``"invalid value"``: the name is known, but this engine rejects the
      value.

    An ``"invalid value"`` answer does not mean the CSS is wrong: it can be
    valid CSS that is newer or richer than this engine (``color:
    oklch(50% 0.1 200)``, a gradient, a ``var()`` whose fallback hides the
    problem). That is exactly why the serializer can keep such a declaration
    as written (``serialize_declaration_list`` with
    ``include_unsupported=True``) while a sanitizer drops and reports it.

    A custom property whose ``var()`` is malformed is an ``"invalid value"``
    (the name is known); a ``var()`` that is merely well-formed never fails
    here, because substitution happens later, per element.
    """
    declared = _normalize_name(name)
    name = _canonical_name(name)
    if parse_declaration(declared, value) is not None:
        return None
    if name.startswith("--") or name in LONGHANDS or name in SHORTHANDS:
        return "invalid value"
    return "unknown property"


_FONT_FACE_DISPLAY_KEYWORDS = frozenset(
    {"auto", "block", "swap", "fallback", "optional"}
)
_FONT_FACE_STYLE_KEYWORDS = frozenset(
    {"auto", "normal", "italic", "left", "right", "oblique"}
)
_FONT_FACE_FORMATS = frozenset(
    {
        "collection",
        "embedded-opentype",
        "opentype",
        "svg",
        "truetype",
        "woff",
        "woff2",
    }
)
_FONT_FACE_FORMAT_STRINGS = {
    "collection": ("collection", ()),
    "embedded-opentype": ("embedded-opentype", ()),
    "opentype": ("opentype", ()),
    "svg": ("svg", ()),
    "truetype": ("truetype", ()),
    "woff": ("woff", ()),
    "woff2": ("woff2", ()),
    "woff2-variations": ("woff2", ("variations",)),
    "woff-variations": ("woff", ("variations",)),
    "truetype-variations": ("truetype", ("variations",)),
    "opentype-variations": ("opentype", ("variations",)),
}
_FONT_FACE_TECHS = frozenset(
    {
        "features-opentype",
        "features-aat",
        "features-graphite",
        "color-colrv0",
        "color-colrv1",
        "color-svg",
        "color-sbix",
        "color-cbdt",
        "variations",
        "palettes",
        "incremental",
    }
)
_FONT_FACE_OVERRIDE_DESCRIPTORS = frozenset(
    {"ascent-override", "descent-override", "line-gap-override"}
)


def _parse_single_font_family_name(items):
    """Parse one ``<font-family-name>`` (no generic or system keywords)."""
    components = _significant(items)
    if not components:
        return None
    if len(components) == 1 and isinstance(components[0], tokenizer.StringToken):
        return components[0].value
    words = []
    for component in components:
        if not isinstance(component, tokenizer.IdentToken):
            return None
        words.append(component.value)
    lowered = [_ascii_lower(word) for word in words]
    if lowered[0] in _GENERIC_FAMILIES or lowered[0] in _SYSTEM_FONT_NAMES:
        return None
    if any(word in _CUSTOM_IDENT_EXCLUDED for word in lowered):
        return None
    return " ".join(words)


def _parse_font_face_src_item(components):
    """Parse one ``<font-src>`` item, or ``None`` if invalid or unsupported."""
    if not components:
        return None
    if (
        len(components) == 1
        and isinstance(components[0], parser.Function)
        and _ascii_lower(components[0].name) == "local"
    ):
        family = _parse_single_font_family_name(components[0].arguments)
        return values.FontSrcLocal(family) if family is not None else None
    url = values.parse_url([components[0]])
    if url is None:
        return None
    idx = 1
    fmt = None
    techs = []
    if (
        idx < len(components)
        and isinstance(components[idx], parser.Function)
        and _ascii_lower(components[idx].name) == "format"
    ):
        args = _significant(components[idx].arguments)
        if len(args) != 1:
            return None
        arg = args[0]
        if isinstance(arg, tokenizer.IdentToken):
            kw = _ascii_lower(arg.value)
            if kw not in _FONT_FACE_FORMATS:
                return None
            fmt = kw
        elif isinstance(arg, tokenizer.StringToken):
            mapped = _FONT_FACE_FORMAT_STRINGS.get(
                arg.value.lower() if arg.value.isascii() else arg.value
            )
            if mapped is None:
                return None
            fmt, extra_tech = mapped
            for t in extra_tech:
                if t not in techs:
                    techs.append(t)
        else:
            return None
        idx += 1
    if (
        idx < len(components)
        and isinstance(components[idx], parser.Function)
        and _ascii_lower(components[idx].name) == "tech"
    ):
        segments = _split_comma_segments(components[idx].arguments)
        if not segments:
            return None
        for seg in segments:
            args = _significant(seg)
            if len(args) != 1 or not isinstance(args[0], tokenizer.IdentToken):
                return None
            kw = _ascii_lower(args[0].value)
            if kw not in _FONT_FACE_TECHS:
                return None
            if kw not in techs:
                techs.append(kw)
        idx += 1
    if idx != len(components):
        return None
    return values.FontSrcUrl(url, fmt, tuple(techs))


def _parse_font_face_src(items):
    """Parse ``<font-src-list>``, dropping invalid/unsupported items."""
    segments = [[]]
    for item in items:
        if getattr(item, "type", None) == "comma":
            segments.append([])
        else:
            segments[-1].append(item)
    result = []
    for seg in segments:
        parsed = _parse_font_face_src_item(_significant(seg))
        if parsed is not None:
            result.append(parsed)
    return tuple(result) if result else None


def _parse_font_face_angle(token):
    parsed = values.parse_angle([token])
    if isinstance(parsed, values.Angle):
        deg = values.angle_to_degrees(parsed)
        return deg if -90.0 <= deg <= 90.0 else None
    if isinstance(parsed, values.Calc) and _calc.is_constant(parsed):
        deg = _calc.compute(parsed, None, None)
        return max(-90.0, min(90.0, deg))
    return None


def _parse_font_face_style(items):
    components = _significant(items)
    if not components or len(components) > 3:
        return None
    first = components[0]
    if not isinstance(first, tokenizer.IdentToken):
        return None
    kw = _ascii_lower(first.value)
    if len(components) == 1:
        return kw if kw in _FONT_FACE_STYLE_KEYWORDS else None
    if kw != "oblique":
        return None
    a1 = _parse_font_face_angle(components[1])
    if a1 is None:
        return None
    if len(components) == 2:
        return values.FontStyleRange(a1, a1)
    a2 = _parse_font_face_angle(components[2])
    if a2 is None:
        return None
    return values.FontStyleRange(a1, a2) if a1 <= a2 else values.FontStyleRange(a2, a1)


def _parse_font_face_weight_one(token):
    if isinstance(token, tokenizer.IdentToken):
        kw = _ascii_lower(token.value)
        if kw == "normal":
            return 400.0
        if kw == "bold":
            return 700.0
        return None
    if isinstance(token, tokenizer.NumberToken):
        return float(token.value) if 1.0 <= token.value <= 1000.0 else None
    calc = _calc.parse(token, _calc.NUMBER, minimum=1.0, maximum=1000.0, constant=True)
    if calc is not None:
        return max(1.0, min(1000.0, _calc.compute(calc, None, None)))
    return None


def _parse_font_face_weight(items):
    components = _significant(items)
    if not components or len(components) > 2:
        return None
    if (
        len(components) == 1
        and isinstance(components[0], tokenizer.IdentToken)
        and _ascii_lower(components[0].value) == "auto"
    ):
        return "auto"
    w1 = _parse_font_face_weight_one(components[0])
    if w1 is None:
        return None
    if len(components) == 1:
        return w1
    w2 = _parse_font_face_weight_one(components[1])
    if w2 is None:
        return None
    return (
        values.FontDescriptorRange(w1, w2)
        if w1 <= w2
        else values.FontDescriptorRange(w2, w1)
    )


def _parse_font_face_percentage_nonneg(token):
    if isinstance(token, tokenizer.PercentageToken):
        return values.Percentage(float(token.value)) if token.value >= 0 else None
    calc = _calc.parse(token, _calc.PERCENTAGE, minimum=0.0, constant=True)
    if calc is not None:
        return values.Percentage(max(0.0, _calc.compute(calc, None, None)))
    return None


def _parse_font_face_width_one(token):
    if isinstance(token, tokenizer.IdentToken):
        pct = _FONT_WIDTH_PERCENTAGES.get(_ascii_lower(token.value))
        return values.Percentage(pct) if pct is not None else None
    return _parse_font_face_percentage_nonneg(token)


def _parse_font_face_width(items):
    components = _significant(items)
    if not components or len(components) > 2:
        return None
    if (
        len(components) == 1
        and isinstance(components[0], tokenizer.IdentToken)
        and _ascii_lower(components[0].value) == "auto"
    ):
        return "auto"
    w1 = _parse_font_face_width_one(components[0])
    if w1 is None:
        return None
    if len(components) == 1:
        return w1
    w2 = _parse_font_face_width_one(components[1])
    if w2 is None:
        return None
    return (
        values.FontDescriptorRange(w1, w2)
        if w1.value <= w2.value
        else values.FontDescriptorRange(w2, w1)
    )


def _parse_font_face_unicode_range(items):
    reparsed = parser.parse_unicode_range_descriptor(parser.source_text(items))
    segments = _split_comma_segments(reparsed)
    if not segments:
        return None
    ranges = []
    for seg in segments:
        args = _significant(seg)
        if len(args) != 1 or not isinstance(args[0], tokenizer.UnicodeRangeToken):
            return None
        tok = args[0]
        if tok.start < 0 or tok.end > 0x10FFFF or tok.start > tok.end:
            return None
        ranges.append((tok.start, tok.end))
    return tuple(ranges)


def parse_font_face_descriptor(
    name: str, value: str | Sequence[Any]
) -> tuple[str, Any] | None:
    """Validate one ``@font-face`` descriptor declaration.

    Returns ``(canonical_name, parsed_value)`` or ``None`` if invalid.
    ``font-stretch`` is aliased to ``font-width``. CSS-wide keywords and
    ``var()`` are rejected on every descriptor (CSS Fonts 4 §4).
    """
    canon = _ascii_lower(name)
    if canon == "font-stretch":
        canon = "font-width"
    items = _component_list(value)
    if _contains_var(items) or _is_css_wide(items) is not None:
        return None
    if canon == "font-family":
        parsed = _parse_single_font_family_name(items)
    elif canon == "src":
        parsed = _parse_font_face_src(items)
    elif canon == "font-style":
        parsed = _parse_font_face_style(items)
    elif canon == "font-weight":
        parsed = _parse_font_face_weight(items)
    elif canon == "font-width":
        parsed = _parse_font_face_width(items)
    elif canon == "unicode-range":
        parsed = _parse_font_face_unicode_range(items)
    elif canon == "font-display":
        item = _single(items)
        if isinstance(item, tokenizer.IdentToken):
            kw = _ascii_lower(item.value)
            parsed = kw if kw in _FONT_FACE_DISPLAY_KEYWORDS else None
        else:
            parsed = None
    elif canon == "font-feature-settings":
        parsed = _parse_font_feature_settings(items)
        if parsed is not None:
            parsed = _compute_font_feature_settings(parsed, None)
    elif canon == "font-variation-settings":
        parsed = _parse_font_variation_settings(items)
        if parsed is not None:
            parsed = _compute_font_variation_settings(parsed, None)
    elif canon == "font-language-override":
        parsed = _parse_font_language_override(items)
    elif canon in _FONT_FACE_OVERRIDE_DESCRIPTORS:
        item = _single(items)
        if (
            isinstance(item, tokenizer.IdentToken)
            and _ascii_lower(item.value) == "normal"
        ):
            parsed = "normal"
        elif item is not None:
            parsed = _parse_font_face_percentage_nonneg(item)
        else:
            parsed = None
    elif canon == "size-adjust":
        item = _single(items)
        parsed = _parse_font_face_percentage_nonneg(item) if item is not None else None
    else:
        return None
    if parsed is None:
        return None
    return (canon, parsed)
