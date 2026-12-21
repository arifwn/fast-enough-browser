"""Media queries: parsing, evaluation and serialization.

Implements the ``@media`` grammar from Media Queries Level 4 and 5 and a
three-valued evaluation. A query evaluates to true, false or unknown:
``<general-enclosed>`` and unknown features are unknown, and ``not unknown``
stays unknown. At the top level of a query unknown counts as false, so a
query whose value is unknown becomes ``not all`` in effect.

:func:`parse_media_query_list` accepts a string or component values and
returns a :class:`MediaQueryList`. Parsing follows the spec's error recovery:
a query that does not match the grammar becomes ``not all`` on its own, and
the other entries of the comma list are kept. An empty list matches, and a
prelude made only of whitespace (comments are dropped by the tokenizer) is the
empty list, so ``@media { ... }`` applies.

Conditions nest only up to :data:`MAX_CONDITION_DEPTH` levels, counting one
level per ``( ... )`` term and per ``not``. A deeper query is invalid and
becomes ``not all``, which keeps the recursive descent bounded on hostile
input. This is an implementation limit, like the ones browsers have.

Evaluation reads a single :class:`MediaContext`, supplied by the caller. This
module never imports the cascade; it depends on the parser, the typed values
and the unit factors in :mod:`fastenough.css.properties`.
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from . import _calc, parser, properties, tokenizer, values

__all__ = [
    "MediaContext",
    "MediaQueryList",
    "parse_media_condition",
    "parse_media_query_list",
    "resolve_media_length",
]

# How deep conditions may nest. Each ``( ... )`` term and each ``not`` counts
# one level; deeper input is invalid, as an implementation limit.
MAX_CONDITION_DEPTH = 32


@dataclass(frozen=True, slots=True)
class MediaContext:
    """The device and viewport a media query is evaluated against.

    The defaults describe a plain screen: 1280 by 720 CSS pixels at 1 dppx,
    8 bits per color channel, no scripting and a fine hovering pointer.
    ``scripting`` defaults to ``"none"`` because there is no JavaScript engine
    yet, so the user-agent sheet's ``(scripting)`` block does not apply.
    """

    media_type: str = "screen"
    width: float = 1280.0
    height: float = 720.0
    resolution: float = 1.0
    color_bits: int = 8
    monochrome_bits: int = 0
    grid: bool = False
    scripting: str = "none"
    hover: str = "hover"
    pointer: str = "fine"
    update: str = "fast"
    prefers_color_scheme: str = "light"
    prefers_reduced_motion: str = "no-preference"
    color_gamut: str = "srgb"
    dynamic_range: str = "standard"
    prefers_contrast: str = "no-preference"
    forced_colors: str = "none"
    prefers_reduced_transparency: str = "no-preference"
    display_mode: str = "browser"
    scan: str = "progressive"
    horizontal_viewport_segments: int = 1
    vertical_viewport_segments: int = 1
    device_posture: str = "continuous"
    any_hover: str = "hover"
    any_pointer: str = "fine"
    # ``-webkit-transform-3d``: no transform is drawn yet, 3D or not, so
    # claiming support would make pages hide their flat fallback.
    transform_3d: bool = False


# ---------------------------------------------------------------------------
# Evaluation nodes
# ---------------------------------------------------------------------------


def _and(left, right):
    """Kleene AND: false wins, then unknown, then true."""
    if left is False or right is False:
        return False
    if left is None or right is None:
        return None
    return True


def _or(left, right):
    """Kleene OR: true wins, then unknown, then false."""
    if left is True or right is True:
        return True
    if left is None or right is None:
        return None
    return False


def _not(value):
    if value is None:
        return None
    return not value


class _Parens:
    """A ``( ... )`` term wrapping a feature or a nested condition."""

    __slots__ = ("child",)

    def __init__(self, child):
        self.child = child

    def __str__(self):
        return f"({self.child})"

    def __repr__(self):
        return f"_Parens({self.child!r})"

    def evaluate(self, context):
        return self.child.evaluate(context)


class _GeneralEnclosed:
    """An unrecognized parenthesized or functional term; always unknown."""

    __slots__ = ("text",)

    def __init__(self, text):
        self.text = text

    def __str__(self):
        return self.text

    def __repr__(self):
        return f"_GeneralEnclosed({self.text!r})"

    def evaluate(self, context):
        return None


class _Not:
    __slots__ = ("term",)

    def __init__(self, term):
        self.term = term

    def __str__(self):
        return f"not {self.term}"

    def __repr__(self):
        return f"_Not({self.term!r})"

    def evaluate(self, context):
        return _not(self.term.evaluate(context))


class _And:
    __slots__ = ("terms",)

    def __init__(self, terms):
        self.terms = tuple(terms)

    def __str__(self):
        return " and ".join(str(term) for term in self.terms)

    def __repr__(self):
        return f"_And({self.terms!r})"

    def evaluate(self, context):
        result = True
        for term in self.terms:
            result = _and(result, term.evaluate(context))
        return result


class _Or:
    __slots__ = ("terms",)

    def __init__(self, terms):
        self.terms = tuple(terms)

    def __str__(self):
        return " or ".join(str(term) for term in self.terms)

    def __repr__(self):
        return f"_Or({self.terms!r})"

    def evaluate(self, context):
        result = False
        for term in self.terms:
            result = _or(result, term.evaluate(context))
        return result


# ---------------------------------------------------------------------------
# Feature definitions
# ---------------------------------------------------------------------------


def _lower(value):
    return value.lower() if value.isascii() else value


def _length_to_pixels(length, context):
    """Resolve a media-query length against the initial font size, not a document."""
    if isinstance(length, values.Calc):
        return _calc.compute(
            length, lambda leaf: _length_to_pixels(leaf, context), None
        )
    unit = length.unit
    factor = properties._PX_PER_UNIT.get(unit)
    if factor is not None:
        return properties.clamp_number(length.value * factor)
    ratio = properties.FONT_UNIT_RATIOS.get(unit.removeprefix("r"))
    if ratio is not None:
        return properties.clamp_number(length.value * 16.0 * ratio)
    if unit in ("lh", "rlh"):
        line_height = 16.0 * properties.LINE_HEIGHT_NORMAL
        return properties.clamp_number(length.value * line_height)
    # Media queries see the initial writing mode, horizontal.
    return properties.viewport_length(length.value, unit, context.width, context.height)


def _math(items, context):
    """The parsed math function of a one-item value, or ``None``."""
    if len(items) != 1 or not isinstance(items[0], parser.Function):
        return None
    return _calc.parse(items[0], context)


def _number(items):
    """A ``<number>``, written plainly or as a math function of constants."""
    if len(items) != 1:
        return None
    if isinstance(items[0], tokenizer.NumberToken):
        return float(items[0].value)
    calc = _math(items, _calc.NUMBER)
    if calc is None or not _calc.is_constant(calc):
        return None
    return _calc.numeric_value(calc)


def _parse_length_value(items):
    if any(isinstance(item, parser.Function) for item in items):
        # Lengths in a math function may need the viewport, so the function
        # is kept and resolved by :func:`_length_to_pixels`.
        return _math(items, _calc.LENGTH)
    return values.parse_length(list(items))


def _parse_ratio_value(items):
    slash = [
        index
        for index, item in enumerate(items)
        if isinstance(item, tokenizer.DelimToken) and item.value == "/"
    ]
    if not slash and len(items) == 1:
        numerator, denominator = _number(items), 1.0
    elif slash == [1] and len(items) == 3:
        numerator, denominator = _number(items[:1]), _number(items[2:])
    else:
        return None
    if numerator is None or denominator is None:
        return None
    if numerator < 0 or denominator < 0:
        return None
    if numerator == 0 or denominator == 0:
        return math.nan
    if not (math.isfinite(numerator) and math.isfinite(denominator)):
        return math.nan
    return numerator / denominator


def _parse_resolution_value(items):
    if len(items) != 1:
        return None
    item = items[0]
    if isinstance(item, tokenizer.IdentToken):
        return math.inf if _lower(item.value) == "infinite" else None
    if isinstance(item, parser.Function):
        # A math function's result is not range checked, as in Chrome.
        parsed = values._parse_resolution(item)
        return None if parsed is None else parsed[0]
    if not isinstance(item, tokenizer.DimensionToken):
        return None
    factor = values._RESOLUTION_UNITS.get(_lower(item.unit))
    if factor is None or item.value < 0:
        return None
    return float(item.value) * factor


def _parse_integer_value(items):
    if len(items) != 1:
        return None
    if isinstance(items[0], parser.Function):
        number = _number(items)
        if number is None or not math.isfinite(number):
            return None
        return math.floor(number + 0.5)
    if not isinstance(items[0], tokenizer.NumberToken):
        return None
    if not items[0].is_integer:
        return None
    return int(items[0].value)


def _parse_grid_value(items):
    value = _parse_integer_value(items)
    if value not in (0, 1):
        return None
    return value


def _parse_keyword_value(allowed):
    def parse(items):
        if len(items) != 1 or not isinstance(items[0], tokenizer.IdentToken):
            return None
        value = _lower(items[0].value)
        return value if value in allowed else None

    return parse


def _numeric_boolean(current):
    if isinstance(current, float) and math.isnan(current):
        return False
    return current != 0


def _keyword_boolean(current):
    return current != "none"


def _ratio_current(context):
    if context.width == 0 or context.height == 0:
        return math.nan
    return context.width / context.height


def _orientation_current(context):
    return "portrait" if context.height >= context.width else "landscape"


def _identity(current, context):
    return current


@dataclass(frozen=True, slots=True)
class _FeatureDef:
    kind: str
    parse: object
    current: object
    boolean: object
    resolve: object = _identity


_FEATURES = {
    "width": _FeatureDef(
        "range",
        _parse_length_value,
        lambda c: c.width,
        _numeric_boolean,
        _length_to_pixels,
    ),
    "height": _FeatureDef(
        "range",
        _parse_length_value,
        lambda c: c.height,
        _numeric_boolean,
        _length_to_pixels,
    ),
    "device-width": _FeatureDef(
        "range",
        _parse_length_value,
        lambda c: c.width,
        _numeric_boolean,
        _length_to_pixels,
    ),
    "device-height": _FeatureDef(
        "range",
        _parse_length_value,
        lambda c: c.height,
        _numeric_boolean,
        _length_to_pixels,
    ),
    "aspect-ratio": _FeatureDef(
        "range", _parse_ratio_value, _ratio_current, _numeric_boolean
    ),
    "device-aspect-ratio": _FeatureDef(
        "range", _parse_ratio_value, _ratio_current, _numeric_boolean
    ),
    "orientation": _FeatureDef(
        "discrete",
        _parse_keyword_value(("portrait", "landscape")),
        _orientation_current,
        _keyword_boolean,
    ),
    "resolution": _FeatureDef(
        "range", _parse_resolution_value, lambda c: c.resolution, _numeric_boolean
    ),
    "color": _FeatureDef(
        "range", _parse_integer_value, lambda c: c.color_bits, _numeric_boolean
    ),
    "color-index": _FeatureDef(
        "range", _parse_integer_value, lambda c: 0, _numeric_boolean
    ),
    "monochrome": _FeatureDef(
        "range", _parse_integer_value, lambda c: c.monochrome_bits, _numeric_boolean
    ),
    "grid": _FeatureDef(
        "discrete", _parse_grid_value, lambda c: int(c.grid), _numeric_boolean
    ),
    "hover": _FeatureDef(
        "discrete",
        _parse_keyword_value(("none", "hover")),
        lambda c: c.hover,
        _keyword_boolean,
    ),
    "any-hover": _FeatureDef(
        "discrete",
        _parse_keyword_value(("none", "hover")),
        lambda c: c.any_hover,
        _keyword_boolean,
    ),
    "pointer": _FeatureDef(
        "discrete",
        _parse_keyword_value(("none", "coarse", "fine")),
        lambda c: c.pointer,
        _keyword_boolean,
    ),
    "any-pointer": _FeatureDef(
        "discrete",
        _parse_keyword_value(("none", "coarse", "fine")),
        lambda c: c.any_pointer,
        _keyword_boolean,
    ),
    "update": _FeatureDef(
        "discrete",
        _parse_keyword_value(("none", "slow", "fast")),
        lambda c: "none" if c.media_type == "print" else c.update,
        _keyword_boolean,
    ),
    "scripting": _FeatureDef(
        "discrete",
        _parse_keyword_value(("none", "initial-only", "enabled")),
        lambda c: c.scripting,
        _keyword_boolean,
    ),
    "prefers-color-scheme": _FeatureDef(
        "discrete",
        _parse_keyword_value(("light", "dark")),
        lambda c: c.prefers_color_scheme,
        _keyword_boolean,
    ),
    "prefers-reduced-motion": _FeatureDef(
        "discrete",
        _parse_keyword_value(("no-preference", "reduce")),
        lambda c: c.prefers_reduced_motion,
        _keyword_boolean,
    ),
}


def _discrete(keywords, current, boolean=_keyword_boolean):
    return _FeatureDef("discrete", _parse_keyword_value(keywords), current, boolean)


def _paged(context):
    return context.media_type == "print"


def _nested_gamut(context):
    # A display of a wider gamut also covers the narrower ones, so the
    # current value is the set of keywords that match.
    order = ("srgb", "p3", "rec2020")
    return _Among(order[: order.index(context.color_gamut) + 1])


class _Among(frozenset):
    """A current value that equals every keyword it holds."""

    def __eq__(self, other):
        return other in self

    __hash__ = frozenset.__hash__


def _segments(attribute):
    return _FeatureDef(
        # Range features, but Chrome has no min-/max- spelling of them.
        "discrete",
        _parse_integer_value,
        lambda c: getattr(c, attribute),
        _numeric_boolean,
    )


_FEATURES.update(
    {
        "color-gamut": _discrete(
            ("srgb", "p3", "rec2020"), _nested_gamut, lambda current: True
        ),
        "dynamic-range": _discrete(
            ("standard", "high"),
            lambda c: _Among(
                ("standard", "high") if c.dynamic_range == "high" else ("standard",)
            ),
            lambda current: True,
        ),
        "prefers-contrast": _discrete(
            ("no-preference", "more", "less", "custom"),
            lambda c: c.prefers_contrast,
            lambda current: current != "no-preference",
        ),
        "forced-colors": _discrete(("none", "active"), lambda c: c.forced_colors),
        "prefers-reduced-transparency": _discrete(
            ("no-preference", "reduce"),
            lambda c: c.prefers_reduced_transparency,
            lambda current: current != "no-preference",
        ),
        "display-mode": _discrete(
            (
                "browser",
                "minimal-ui",
                "standalone",
                "fullscreen",
                "window-controls-overlay",
                "picture-in-picture",
            ),
            lambda c: c.display_mode,
        ),
        "overflow-block": _discrete(
            ("none", "scroll", "paged"),
            lambda c: "paged" if _paged(c) else "scroll",
        ),
        "overflow-inline": _discrete(
            ("none", "scroll"), lambda c: "none" if _paged(c) else "scroll"
        ),
        # Scanning describes television screens only.
        "scan": _discrete(
            ("interlace", "progressive"),
            lambda c: c.scan if c.media_type == "tv" else "none",
        ),
        "horizontal-viewport-segments": _segments("horizontal_viewport_segments"),
        "vertical-viewport-segments": _segments("vertical_viewport_segments"),
        "device-posture": _discrete(
            ("continuous", "folded"), lambda c: c.device_posture, lambda current: True
        ),
        "-webkit-transform-3d": _FeatureDef(
            "discrete",
            _parse_grid_value,
            lambda c: int(c.transform_3d),
            _numeric_boolean,
        ),
    }
)
# The Compatibility Standard spells the prefixes inside the name.
for _prefix in ("", "min-", "max-"):
    _FEATURES[f"-webkit-{_prefix}device-pixel-ratio"] = _FeatureDef(
        "discrete" if _prefix else "range",
        lambda items: _number(items),
        lambda c: c.resolution,
        _numeric_boolean,
    )
_OPERATORS = {
    "-webkit-min-device-pixel-ratio": ">=",
    "-webkit-max-device-pixel-ratio": "<=",
}

_DISCRETE_FEATURES = frozenset(
    name for name, definition in _FEATURES.items() if definition.kind == "discrete"
)


def _compare(current, operator, target):
    if isinstance(current, float) and math.isnan(current):
        return False
    if isinstance(target, float) and math.isnan(target):
        return False
    if operator == "=":
        return current == target
    if operator == "<":
        return current < target
    if operator == "<=":
        return current <= target
    if operator == ">":
        return current > target
    if operator == ">=":
        return current >= target
    raise AssertionError(f"unknown comparison {operator!r}")


class _Feature:
    """A media feature inside parentheses, stripped of the parentheses."""

    __slots__ = ("boolean", "constraints", "invalid", "name", "text")
    _features = _FEATURES
    _operators = _OPERATORS

    def __init__(self, name, constraints=(), boolean=False, invalid=False, text=""):
        self.name = name
        self.constraints = tuple(constraints)
        self.boolean = boolean
        self.invalid = invalid
        self.text = text

    def __str__(self):
        return self.text

    def __repr__(self):
        return f"_Feature({self.text!r})"

    def evaluate(self, context):
        if self.invalid:
            return None
        definition = self._features.get(self.name)
        if definition is None:
            return None
        current = definition.current(context)
        if self.boolean:
            return definition.boolean(current)
        if not self.constraints:
            return None
        if (
            definition.kind == "discrete"
            and self.name not in self._operators
            and any(operator != "=" for operator, _ in self.constraints)
        ):
            return None
        for operator, value in self.constraints:
            target = definition.resolve(value, context)
            if not _compare(current, operator, target):
                return False
        return True


# ---------------------------------------------------------------------------
# Media query parsing
# ---------------------------------------------------------------------------


class MediaQuery:
    """One ``<media-query>``: an optional type and negation, and a condition."""

    __slots__ = ("condition", "media_type", "negated")

    def __init__(self, media_type=None, condition=None, negated=False):
        self.media_type = media_type
        self.condition = condition
        self.negated = negated

    def __str__(self):
        if self.media_type is None:
            return str(self.condition)
        text = _serialize_identifier(self.media_type)
        if self.condition is not None:
            text = f"{text} and {self.condition}"
        if self.negated:
            text = f"not {text}"
        return text

    def __repr__(self):
        return f"MediaQuery({self!s})"

    def matches(self, context):
        if self.media_type is None:
            result = self.condition.evaluate(context)
        else:
            matches_type = (
                self.media_type == "all" or self.media_type == context.media_type
            )
            if self.condition is None:
                result = matches_type
            else:
                result = _and(matches_type, self.condition.evaluate(context))
        if self.negated:
            result = _not(result)
        return result is True


_NOT_ALL = MediaQuery("all", None, negated=True)
# Sentinel returned by the condition parser when the depth limit is hit. It
# must not be treated as <general-enclosed>: the whole query is invalid.
_TOO_DEEP = object()

_RESERVED_TYPES = frozenset({"only", "not", "and", "or", "layer"})


def _is_ident(item, name):
    return isinstance(item, tokenizer.IdentToken) and _lower(item.value) == name


def _is_term(item):
    return (isinstance(item, parser.SimpleBlock) and item.type == "()") or isinstance(
        item, parser.Function
    )


def _significant(values):
    return [item for item in values if getattr(item, "type", None) != "whitespace"]


def _serialize_identifier(value):
    """Serialize ``value`` as an identifier, CSSOM's "serialize an identifier".

    A media type is kept decoded for matching, so ``a\\ b`` is the type
    ``"a b"``; writing it back without escapes would give two identifiers and
    a different query.
    """
    parts = []
    for index, character in enumerate(value):
        code = ord(character)
        leading_digit = "0" <= character <= "9" and (
            index == 0 or (index == 1 and value[0] == "-")
        )
        if code == 0:
            parts.append("\ufffd")
        elif 0x1 <= code <= 0x1F or code == 0x7F or leading_digit:
            parts.append(f"\\{code:x} ")
        elif index == 0 and character == "-" and len(value) == 1:
            parts.append("\\-")
        elif (
            code >= 0x80
            or character in "-_"
            or (character.isascii() and character.isalnum())
        ):
            parts.append(character)
        else:
            parts.append("\\" + character)
    return "".join(parts)


def _normalized_source(items):
    """Serialize ``<general-enclosed>`` component values, keeping their meaning.

    A run of whitespace becomes one space, identifiers, function names and
    dimension units are lowercased from their source text (so escapes stay),
    and strings and every other token keep their source text. Blocks and
    functions are always closed, which is what the parser does at the end of
    the input. The walk uses an explicit stack, so deep nesting is no limit.
    """
    parts = []
    stack = [[items, 0, None]]
    while stack:
        frame = stack[-1]
        values, position, closing = frame
        if position >= len(values):
            stack.pop()
            if closing is not None:
                parts.append(closing)
            continue
        frame[1] += 1
        value = values[position]
        if isinstance(value, parser.SimpleBlock):
            parts.append(value.type[0])
            stack.append([value.content, 0, value.type[1]])
        elif isinstance(value, parser.Function):
            parts.append(_lower(value.name_source_text) + "(")
            stack.append([value.arguments, 0, ")"])
        elif getattr(value, "type", None) == "whitespace":
            parts.append(" ")
        elif isinstance(value, tokenizer.IdentToken):
            parts.append(_lower(_token_text(value)))
        elif isinstance(value, tokenizer.DimensionToken):
            parts.append(_dimension_text(value))
        elif isinstance(value, parser.ParseError):
            continue
        else:
            parts.append(_token_text(value))
    return "".join(parts)


def _token_text(token):
    """A token's source text, safe to write before any other character.

    A ``\\`` delim only exists before a newline or the end of the input; any
    other character after it (a space or a closing bracket that serialization
    adds) would turn it into an escape, so it is written with its newline.
    """
    if isinstance(token, tokenizer.DelimToken) and token.value == "\\":
        return "\\\n"
    if isinstance(token, tokenizer.StringToken):
        # An unclosed string at the end of the input would swallow the
        # brackets written after it.
        return _serialize_string(token.value)
    if isinstance(token, tokenizer.BadStringToken):
        # A bad string ended at a newline; a space would continue it.
        return token.source_text + "\n"
    if isinstance(token, (tokenizer.URLToken, tokenizer.BadURLToken)):
        # A URL cut off by the end of the input would take the next ``)``.
        text = token.source_text
        if text.endswith(")") and not _ends_with_backslash(text[:-1]):
            return text
        return _close_escape(text) + ")"
    return _close_escape(token.source_text or getattr(token, "value", ""))


def _ends_with_backslash(text):
    """Whether ``text`` ends with a backslash that escapes what follows."""
    return (len(text) - len(text.rstrip("\\"))) % 2 == 1


_OPEN_HEX_ESCAPE = re.compile(r"(?<!\\)(?:\\\\)*\\[0-9a-fA-F]{1,6}\Z")


def _close_escape(text):
    """Replace a backslash escape cut off by the end of the input.

    At the end of the input ``\\`` is a valid escape for U+FFFD, but any
    character written after it would be escaped instead.
    """
    if _ends_with_backslash(text):
        return text[:-1] + "\ufffd"
    if _OPEN_HEX_ESCAPE.search(text):
        # A hex escape that ended with the input would absorb a space
        # written after it, so it gets its own terminating space.
        return text + " "
    return text


def _serialize_string(value):
    """CSSOM's "serialize a string", with double quotes."""
    parts = ['"']
    for character in value:
        code = ord(character)
        if code == 0:
            parts.append("\ufffd")
        elif 0x1 <= code <= 0x1F or code == 0x7F:
            parts.append(f"\\{code:x} ")
        elif character in '"\\':
            parts.append("\\" + character)
        else:
            parts.append(character)
    parts.append('"')
    return "".join(parts)


def _dimension_text(token):
    """A dimension's number as written and its unit lowercased from source."""
    if token.source_text.startswith(token.representation):
        unit = token.source_text[len(token.representation) :]
    else:
        unit = token.unit
    return f"{token.representation}{_lower(_close_escape(unit))}"


def _serialize_feature_items(items, format_function=None):
    """Serialize raw feature contents with CSSOM's normalized spacing.

    Whitespace between two value tokens becomes one space; whitespace around
    a colon, a comparison operator or a ratio slash is absorbed. Names and
    dimension units are lowercased from their source text, so escapes stay
    intact, and numbers keep their written form. Anything that is not a
    token is serialized from its source text.
    """
    parts = []
    index = 0
    length = len(items)
    while index < length:
        item = items[index]
        if getattr(item, "type", None) == "whitespace":
            parts.append(("space", ""))
        elif isinstance(item, tokenizer.ColonToken):
            parts.append(("colon", ":"))
        elif isinstance(item, tokenizer.DelimToken) and item.value in ("<", ">"):
            operator = item.value
            following = items[index + 1] if index + 1 < length else None
            if isinstance(following, tokenizer.DelimToken) and following.value == "=":
                operator += "="
                index += 1
            parts.append(("operator", operator))
        elif isinstance(item, tokenizer.DelimToken) and item.value == "=":
            parts.append(("operator", "="))
        elif isinstance(item, tokenizer.DelimToken) and item.value == "/":
            parts.append(("slash", "/"))
        elif isinstance(item, tokenizer.IdentToken):
            parts.append(("value", _lower(_token_text(item))))
        elif isinstance(item, tokenizer.DimensionToken):
            parts.append(("value", _dimension_text(item)))
        elif hasattr(item, "source_text"):
            parts.append(("value", _token_text(item)))
        elif format_function is not None and isinstance(item, parser.Function):
            formatted = format_function(item)
            parts.append(
                (
                    "value",
                    formatted if formatted is not None else _normalized_source([item]),
                )
            )
        else:
            parts.append(("value", _normalized_source([item])))
        index += 1

    output = []
    previous_kind = None
    space_seen = False
    for kind, text in parts:
        if kind == "space":
            space_seen = True
            continue
        if previous_kind is None or kind == "colon":
            separator = ""
        elif kind in ("operator", "slash") or previous_kind in (
            "colon",
            "operator",
            "slash",
        ):
            separator = " "
        else:
            separator = " " if space_seen else ""
        if separator:
            output.append(separator)
        output.append(text)
        previous_kind = kind
        space_seen = False
    return "".join(output)


def _split_operators(items):
    """Drop whitespace and fuse adjacent comparison delimiters.

    ``<`` and ``>`` only combine with a following ``=`` when there is no
    whitespace between them, as the grammar requires. Operators become plain
    strings in the returned list; every other entry is a component value.
    """
    result = []
    index = 0
    length = len(items)
    while index < length:
        item = items[index]
        if getattr(item, "type", None) == "whitespace":
            index += 1
            continue
        if isinstance(item, tokenizer.DelimToken) and item.value in ("<", ">"):
            operator = item.value
            following = items[index + 1] if index + 1 < length else None
            if isinstance(following, tokenizer.DelimToken) and following.value == "=":
                operator += "="
                index += 1
            result.append(operator)
        elif isinstance(item, tokenizer.DelimToken) and item.value == "=":
            result.append("=")
        else:
            result.append(item)
        index += 1
    return result


def _flip(operator):
    return {"<": ">", "<=": ">=", ">": "<", ">=": "<=", "=": "="}[operator]


def _parse_feature_from(
    raw,
    features,
    discrete,
    operators=(),
    *,
    feature_cls=_Feature,
    format_function=None,
):
    """Parse the inside of a ``( ... )`` block as a feature, or return ``None``."""
    items = _split_operators(raw)
    text = _serialize_feature_items(raw)
    if not items:
        return None

    if len(items) == 1 and isinstance(items[0], tokenizer.IdentToken):
        name = _lower(items[0].value)
        if name.startswith(("min-", "max-")):
            # A prefixed feature in a boolean context is a syntax error.
            return feature_cls(name, invalid=True, text=text)
        return feature_cls(name, boolean=True, text=text)

    if (
        len(items) >= 3
        and isinstance(items[0], tokenizer.IdentToken)
        and isinstance(items[1], tokenizer.ColonToken)
    ):
        name = _lower(items[0].value)
        value_items = items[2:]
        operator = "="
        if name.startswith(("min-", "max-")):
            base = name[4:]
            if base in discrete:
                return feature_cls(name, invalid=True, text=text)
            operator = ">=" if name.startswith("min-") else "<="
            if base not in features or base.startswith("-webkit-"):
                return feature_cls(name, invalid=True, text=text)
            name = base
        definition = features.get(name)
        if definition is None:
            # An unknown feature name is syntactically valid and unknown.
            return feature_cls(name, invalid=True, text=text)
        parsed = definition.parse(value_items)
        if parsed is None:
            return feature_cls(name, invalid=True, text=text)
        operator = operators.get(name, operator) if operators else operator
        if format_function is not None:
            text = _serialize_feature_items(raw, format_function)
        return feature_cls(name, ((operator, parsed),), text=text)

    operator_positions = [
        index for index, item in enumerate(items) if isinstance(item, str)
    ]
    if len(operator_positions) == 1:
        position = operator_positions[0]
        left = items[:position]
        right = items[position + 1 :]
        operator = items[position]
        if len(left) == 1 and isinstance(left[0], tokenizer.IdentToken):
            name_items, value_items = left, right
        elif len(right) == 1 and isinstance(right[0], tokenizer.IdentToken):
            name_items, value_items = right, left
            operator = _flip(operator)
        else:
            return None
        constraints = [(operator, value_items)]
    elif len(operator_positions) == 2:
        first, second = operator_positions
        if second != first + 2 or not isinstance(
            items[first + 1], tokenizer.IdentToken
        ):
            return None
        left = items[:first]
        right = items[second + 1 :]
        first_operator = items[first]
        second_operator = items[second]
        if (first_operator.startswith("<") and second_operator.startswith("<")) or (
            first_operator.startswith(">") and second_operator.startswith(">")
        ):
            constraints = [
                (_flip(first_operator), left),
                (second_operator, right),
            ]
        else:
            # Mixed directions do not match <mf-range>.
            return None
        name_items = [items[first + 1]]
    else:
        return None

    name = _lower(name_items[0].value)
    if name.startswith(("min-", "max-")) or name not in features:
        return feature_cls(name, invalid=True, text=text)
    definition = features[name]
    if definition.kind == "discrete":
        return feature_cls(name, invalid=True, text=text)
    parsed_constraints = []
    for operator, value_items in constraints:
        parsed = definition.parse(value_items)
        if parsed is None:
            return feature_cls(name, invalid=True, text=text)
        parsed_constraints.append((operator, parsed))
    if format_function is not None:
        text = _serialize_feature_items(raw, format_function)
    return feature_cls(name, parsed_constraints, text=text)


def _parse_feature(raw):
    """Parse the inside of a ``( ... )`` block as a feature, or return ``None``."""
    return _parse_feature_from(raw, _FEATURES, _DISCRETE_FEATURES, _OPERATORS)


def _parse_in_parens_with(
    item,
    depth,
    parse_feature,
    parse_function,
    *,
    allow_bare_feature_condition=False,
):
    if depth > MAX_CONDITION_DEPTH:
        return _TOO_DEEP
    if isinstance(item, parser.SimpleBlock) and item.type == "()":
        feature = parse_feature(item.content)
        if feature is not None:
            return _Parens(feature)
        condition = _parse_condition_with(
            _significant(item.content),
            True,
            lambda inner, d: _parse_in_parens_with(
                inner,
                d,
                parse_feature,
                parse_function,
                allow_bare_feature_condition=allow_bare_feature_condition,
            ),
            depth,
        )
        if condition is _TOO_DEEP:
            return _TOO_DEEP
        if condition is not None:
            return _Parens(condition)
        return _GeneralEnclosed(_normalized_source([item]))
    if isinstance(item, parser.Function):
        return parse_function(item, depth)
    return None


def _parse_in_parens(item, depth=0):
    return _parse_in_parens_with(
        item,
        depth,
        _parse_feature,
        lambda fn, _d: _GeneralEnclosed(_normalized_source([fn])),
    )


def _parse_condition_with(items, allow_or, parse_in_parens, depth=0):
    if not items:
        return None
    if _is_ident(items[0], "not"):
        if len(items) != 2 or not _is_term(items[1]):
            return None
        term = parse_in_parens(items[1], depth + 1)
        if term is _TOO_DEEP:
            return _TOO_DEEP
        return None if term is None else _Not(term)
    if not _is_term(items[0]):
        return None
    terms = [parse_in_parens(items[0], depth + 1)]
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
        term = parse_in_parens(items[index + 1], depth + 1)
        if term is _TOO_DEEP:
            return _TOO_DEEP
        terms.append(term)
        index += 2
    if mode == "and":
        return _And(terms)
    if mode == "or":
        return _Or(terms)
    return terms[0]


def _parse_condition(items, allow_or, depth=0):
    return _parse_condition_with(items, allow_or, _parse_in_parens, depth)


def _valid_type(item):
    if not isinstance(item, tokenizer.IdentToken):
        return None
    name = _lower(item.value)
    if name in _RESERVED_TYPES:
        return None
    return name


def _parse_media_query(items):
    """Parse one media query, or return ``None`` when it does not match."""
    items = _significant(items)
    if not items:
        return None
    first = items[0]
    if _is_ident(first, "not") and len(items) > 1 and _is_term(items[1]):
        if len(items) != 2:
            return None
        term = _parse_in_parens(items[1])
        if term is _TOO_DEEP:
            return None
        return MediaQuery(condition=_Not(term)) if term is not None else None
    if _is_ident(first, "only"):
        if len(items) < 2:
            return None
        media_type = _valid_type(items[1])
        rest = items[2:]
        negated = False
    elif _is_ident(first, "not"):
        if len(items) < 2:
            return None
        media_type = _valid_type(items[1])
        rest = items[2:]
        negated = True
    elif isinstance(first, tokenizer.IdentToken) and not _is_term(first):
        media_type = _valid_type(first)
        rest = items[1:]
        negated = False
    else:
        condition = _parse_condition(items, allow_or=True)
        if condition is _TOO_DEEP:
            return None
        return MediaQuery(condition=condition) if condition is not None else None
    if media_type is None:
        return None
    condition = None
    if rest:
        if not _is_ident(rest[0], "and"):
            return None
        condition = _parse_condition(rest[1:], allow_or=False)
        if condition is _TOO_DEEP or condition is None:
            return None
    return MediaQuery(media_type, condition, negated)


class MediaQueryList:
    """A parsed media query list."""

    __slots__ = ("queries",)

    def __init__(self, queries: Iterable[MediaQuery]) -> None:
        self.queries = tuple(queries)

    def __str__(self) -> str:
        return ", ".join(str(query) for query in self.queries)

    def __repr__(self) -> str:
        return f"MediaQueryList({self!s})"

    def matches(self, context: MediaContext) -> bool:
        """Whether any query matches; an empty list matches.

        A query that evaluates to unknown counts as false, per the spec.
        """
        if not self.queries:
            return True
        return any(query.matches(context) for query in self.queries)


def parse_media_query_list(source: str | Iterable[Any]) -> MediaQueryList:
    """Parse a string or component values into a :class:`MediaQueryList`.

    Each comma-separated entry is parsed independently. An entry that does
    not match the grammar is replaced by ``not all``; the rest are kept. A
    source with no component value other than whitespace is the empty list,
    which matches.
    """
    items = parser.parse_component_value_list(source)
    significant = _significant(items)
    if not significant:
        return MediaQueryList(())
    groups = parser.parse_comma_separated_component_values(items)
    queries = []
    for group in groups:
        query = _parse_media_query(group)
        queries.append(_NOT_ALL if query is None else query)
    if isinstance(items[-1], tokenizer.CommaToken):
        # The comma list algorithm drops an empty trailing group only when the
        # comma is the very last item, whitespace included; CSSOM serializes
        # that dropped empty query as ``not all``. A whitespace-only group
        # after a comma is already in ``queries``.
        queries.append(_NOT_ALL)
    return MediaQueryList(queries)


def parse_media_condition(source: str | Iterable[Any]) -> MediaQuery | None:
    """Parse one ``<media-condition>``, or return ``None``.

    This is the condition of a media query without a media type, as the
    ``sizes`` attribute uses it. The result's ``matches(context)`` is false
    for an unknown condition.
    """
    items = _significant(parser.parse_component_value_list(source))
    condition = _parse_condition(items, allow_or=True)
    if condition is None or condition is _TOO_DEEP:
        return None
    return MediaQuery(condition=condition)


def resolve_media_length(
    source: str | Iterable[Any], context: MediaContext
) -> float | None:
    """The pixels of one ``<length>`` as a media query reads it, or ``None``.

    Font-relative units use the initial font size and viewport units use
    ``context``. A plain length keeps its sign, so the caller can reject a
    negative one; the result of a math function is clamped to zero, the low
    end of the range of the places that use this. Percentages are not lengths.
    """
    items = _significant(parser.parse_component_value_list(source))
    if len(items) != 1:
        return None
    length = _parse_length_value(items)
    if length is None:
        return None
    pixels = _length_to_pixels(length, context)
    if isinstance(length, values.Calc):
        return max(0.0, pixels)
    return pixels
