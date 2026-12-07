"""Typed CSS values and parsers for the standalone value syntaxes.

The parsers here take *component values* (the objects returned by
:mod:`fastenough.css.parser`) and return one of the small immutable value
types below, or ``None`` when the input does not match the grammar. They are
public API: an HTML sanitizer can ask whether a declaration's value is
syntactically valid without running the cascade.

Types:

- :class:`Length` is a specified length: a number and a unit. Computed
  lengths are plain ``float`` pixels (see :mod:`fastenough.css.cascade`).
- :class:`Percentage` is a percentage; the renderer resolves it against the
  containing block.
- :class:`Calc` is a math function value (``calc()``, ``min()``, ``max()``,
  ``clamp()``): an immutable calculation tree plus the property's value
  range. The private :mod:`fastenough.css._calc` parses, type-checks,
  simplifies and evaluates it; a computed ``Calc`` that still contains a
  percentage resolves against a basis through :meth:`Calc.resolve`.
- :class:`Color` holds sRGB channels as floats in 0-255 and alpha in 0-1.
  Channels stay floats until serialization; the CSSOM serialization rounds
  them (see :func:`serialize_color`).
- :class:`Number` is the computed form of a ``<number>`` where the property
  also accepts lengths; today that is only ``line-height``. A number is a
  multiplier each child applies to its own font size, so a renderer must
  tell it from computed pixels.
- :class:`Angle` is a specified angle: a number and an angle unit (``deg``,
  ``grad``, ``rad``, ``turn``). Computed angles are plain ``float`` degrees.
- :class:`URL` is a ``url()`` resource reference (unquoted ``URLToken`` or
  quoted ``url("...")`` function).
- :class:`Position` is a 2D ``<position>`` / ``<bg-position>`` value (two
  axis components, horizontal then vertical).
- :class:`ColorStop` and :class:`ColorHint` represent gradient stops (with
  0-2 positions) and transition hints; :class:`LinearGradient`,
  :class:`RadialGradient` and :class:`ConicGradient` represent the CSS
  Images 3/4 gradient functions (including ``repeating-`` forms), with the
  normalized ``in ...`` interpolation text. :func:`parse_position` accepts
  the three- and four-value edge-offset forms; :func:`parse_image` accepts
  ``url()`` and those six gradient functions, rejecting ``image-set()``,
  ``cross-fade()`` and any stop color the ``<color>`` parser does not know.
- :class:`GenericFamily` is a generic font family keyword (``serif``,
  ``sans-serif``, ...); every other family name stays a ``str``.
- Keywords are lowercase ``str`` and numbers are ``int``/``float``.

Supported length units are the absolute units (``px``, ``cm``, ``mm``, ``q``,
``in``, ``pt``, ``pc``), the font-relative units (``em``, ``rem``, ``ex``,
``ch``) and the viewport units (``vw``, ``vh``, ``vmin``, ``vmax``). Unit
names are ASCII case-insensitive. A unitless zero is a valid length. Inside
a math function there is no unitless zero (``calc(0 + 1px)`` is invalid),
because numbers and lengths have different types there.

Colors cover CSS Color 4's sRGB subset: the named colors and ``transparent``,
3/4/6/8-digit hex notation, ``rgb()``/``rgba()`` and ``hsl()``/``hsla()``,
both the legacy comma syntax and the modern space syntax with ``/ alpha``
(including ``none`` where the spec allows it). ``currentcolor`` parses to the
keyword string ``"currentcolor"``; the cascade resolves it. System colors are
fixed light-scheme values (a documented choice, there is no theme support
yet). Other color spaces (``lab()``, ``hwb()``, ``color()`` and so on) are out
of scope.

This module must not import ``dom``; it reads the component-value classes from
:mod:`fastenough.css.parser` and the token classes from
:mod:`fastenough.css.tokenizer`.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from . import parser as _parser
from . import tokenizer as _tokens

__all__ = [
    "URL",
    "Angle",
    "AttrValue",
    "Calc",
    "Color",
    "ColorHint",
    "ColorStop",
    "ConicGradient",
    "GenericFamily",
    "Length",
    "LinearGradient",
    "Number",
    "Percentage",
    "Position",
    "QuoteKeyword",
    "RadialGradient",
    "angle_to_degrees",
    "parse_angle",
    "parse_angle_percentage",
    "parse_color",
    "parse_image",
    "parse_length",
    "parse_length_percentage",
    "parse_number",
    "parse_position",
    "serialize_color",
]


@dataclass(frozen=True, slots=True)
class Length:
    """A specified length: ``value`` in ``unit`` (lowercase unit name)."""

    value: float
    unit: str

    def __repr__(self):
        return f"Length({self.value}, {self.unit!r})"


@dataclass(frozen=True, slots=True)
class Percentage:
    """A percentage value; ``value`` is the number before the percent sign."""

    value: float

    def __repr__(self):
        return f"Percentage({self.value})"


@dataclass(frozen=True, slots=True)
class Number:
    """The computed form of a ``<number>`` where the property also accepts
    lengths; today that is only ``line-height``.

    A number is a multiplier each child applies to its own font size, while a
    length is fixed pixels, so a renderer must tell them apart. ``value`` is a
    ``float`` in every code path, and a number inherits as the number, never
    as pixels.
    """

    value: float

    def __repr__(self):
        return f"Number({self.value})"


def _signed_key(node):
    """A comparison key for a calculation tree that tells ``-0.0`` from
    ``0.0``: inside a calculation the sign of a zero is observable
    (``1 / -0`` is negative infinity), while plain ``==`` and ``hash`` treat
    the two zeros as equal."""
    if isinstance(node, float):
        return (node, math.copysign(1.0, node))
    if isinstance(node, Percentage):
        return ("%", node.value, math.copysign(1.0, node.value))
    if isinstance(node, Length):
        return (node.unit, node.value, math.copysign(1.0, node.value))
    if isinstance(node, Angle):
        return ("angle", node.unit, node.value, math.copysign(1.0, node.value))
    if isinstance(node, tuple):
        return tuple(_signed_key(child) for child in node)
    return node


@dataclass(frozen=True, slots=True, eq=False)
class Calc:
    """A math function value: ``calc()``, ``min()``, ``max()`` or ``clamp()``.

    ``expression`` is an immutable calculation tree built by the private
    :mod:`fastenough.css._calc`: leaves are :class:`Length` (any unit),
    :class:`Percentage` or a ``float`` in a specified value, and ``float``
    pixels plus :class:`Percentage` in a computed one; operators are tuples
    such as ``("sum", children)``. ``minimum`` and ``maximum`` are the
    property's value range: a math function is never out of range at parse
    time, the value is clamped when it resolves (:meth:`resolve`, or the
    compute step when it resolves fully).

    A specified value keeps the parse tree as written. A computed value is
    simplified: it is a plain ``float`` when every length unit and (where
    the property resolves them) every percentage is resolved, a
    :class:`Percentage` when only a percentage remains, and a computed
    ``Calc`` only when percentages are still mixed with lengths.

    The class is frozen and every number in the tree is a ``float``, so
    computed ``Calc`` values hash and compare by value and the cascade's
    style sharing keeps working with them. Equality tells ``-0.0`` from
    ``0.0`` inside the tree, because the sign of a zero changes what a
    calculation resolves to.
    """

    expression: tuple
    minimum: float | None = None
    maximum: float | None = None

    def resolve(self, basis: float) -> float:
        """Return the pixel value against a percentage ``basis``.

        The basis is what only layout knows, typically the containing block
        size. Applies the property's range carried by this value, and the
        top-level rules (a NaN result becomes 0, infinities clamp to the
        finite range). Meant for a computed ``Calc``; a specified one holds
        lengths with units and raises ``TypeError``.
        """
        from . import _calc

        return _calc.resolve_calc(self, basis)

    def _key(self):
        return (_signed_key(self.expression), self.minimum, self.maximum)

    def __eq__(self, other):
        # Equality and hashing keep the sign of every zero in the tree, so
        # the cascade's style sharing never merges two values that resolve
        # differently, such as ``1px * 1px / min(0%, 0px * -1)`` and
        # ``1px * 1px / min(0%, 0px)``.
        if not isinstance(other, Calc):
            return NotImplemented
        return self._key() == other._key()

    def __hash__(self):
        return hash(self._key())

    def __repr__(self):
        return (
            f"Calc({self.expression!r}, "
            f"minimum={self.minimum!r}, maximum={self.maximum!r})"
        )


@dataclass(frozen=True, slots=True)
class Color:
    """An sRGB color: channels in 0-255, alpha in 0-1 (floats)."""

    r: float
    g: float
    b: float
    alpha: float = 1.0

    def __post_init__(self):
        # Channels are floats in every code path (named colors and system
        # colors are written as integers above); serialization and equality do
        # not care, but a single type keeps downstream arithmetic predictable.
        object.__setattr__(self, "r", float(self.r))
        object.__setattr__(self, "g", float(self.g))
        object.__setattr__(self, "b", float(self.b))
        object.__setattr__(self, "alpha", float(self.alpha))

    def __repr__(self):
        return f"Color({self.r}, {self.g}, {self.b}, alpha={self.alpha})"


@dataclass(frozen=True, slots=True)
class GenericFamily:
    """A generic font family keyword, such as ``serif`` or ``system-ui``.

    ``font-family`` stores one of these for an unquoted generic keyword (so a
    serializer writes it bare), while every family name, quoted or not, stays
    a plain ``str``: ``"serif"`` (a family literally named "serif") and ``serif``
    (the generic family) are different values.
    """

    keyword: str

    def __repr__(self):
        return f"GenericFamily({self.keyword!r})"


@dataclass(frozen=True, slots=True)
class QuoteKeyword:
    """A ``content`` quote keyword: ``open-quote``, ``close-quote``,
    ``no-open-quote`` or ``no-close-quote``.

    ``content`` stores one of these for each unquoted quote keyword, while a
    CSS ``<string>`` stays a plain ``str``: ``"open-quote"`` (a string) and
    ``open-quote`` (the keyword) are different values.
    """

    keyword: str

    def __repr__(self):
        return f"QuoteKeyword({self.keyword!r})"


@dataclass(frozen=True, slots=True)
class AttrValue:
    """The specified form of an ``attr(<ident>)`` item of ``content``.

    ``name`` is the attribute name as written. The cascade computes it to the
    originating element's attribute value as a plain ``str`` (the empty string
    when the attribute is missing), lowercased for the lookup on an HTML
    element, so a computed ``content`` value never holds one.
    """

    name: str

    def __repr__(self):
        return f"AttrValue({self.name!r})"


@dataclass(frozen=True, slots=True)
class Angle:
    """A specified angle: ``value`` in ``unit`` (``deg``, ``grad``, ``rad``, ``turn``)."""

    value: float
    unit: str

    def __repr__(self):
        return f"Angle({self.value}, {self.unit!r})"


@dataclass(frozen=True, slots=True)
class URL:
    """A CSS ``url()`` resource reference; ``value`` is the URL string as written."""

    value: str

    def __repr__(self):
        return f"URL({self.value!r})"


@dataclass(frozen=True, slots=True)
class Position:
    """A 2D ``<position>`` or ``<bg-position>``: ``(x, y)`` axis components.

    In a specified value each axis is a keyword (``"left"``/``"center"``/``"right"``
    or ``"top"``/``"center"``/``"bottom"``), a ``<length-percentage>``, or an
    ``(edge, offset)`` pair from a three- or four-value edge-offset form. In a
    computed value each axis is a computed ``<length-percentage>`` from the top
    left origin (``float`` pixels, :class:`Percentage` or :class:`Calc`).
    """

    x: object
    y: object

    def __repr__(self):
        return f"Position({self.x!r}, {self.y!r})"


@dataclass(frozen=True, slots=True)
class ColorStop:
    """One gradient color stop: ``color`` and 0, 1 or 2 ``positions``."""

    color: Color | str
    positions: tuple = ()

    def __repr__(self):
        return f"ColorStop({self.color!r}, {self.positions!r})"


@dataclass(frozen=True, slots=True)
class ColorHint:
    """A gradient transition hint between two stops: its ``position``."""

    position: object

    def __repr__(self):
        return f"ColorHint({self.position!r})"


@dataclass(frozen=True, slots=True)
class LinearGradient:
    """A ``linear-gradient()`` or ``repeating-linear-gradient()`` value.

    ``direction`` is ``None`` for the default ``to bottom``, a canonical
    ``"to ..."`` string, a specified :class:`Angle` / :class:`Calc`, or a
    computed ``float`` in degrees.
    """

    direction: object
    stops: tuple
    interpolation: str | None = None
    repeating: bool = False


@dataclass(frozen=True, slots=True)
class RadialGradient:
    """A ``radial-gradient()`` or ``repeating-radial-gradient()`` value."""

    shape: str
    size: tuple
    position: Position | None
    stops: tuple
    interpolation: str | None = None
    repeating: bool = False


@dataclass(frozen=True, slots=True)
class ConicGradient:
    """A ``conic-gradient()`` or ``repeating-conic-gradient()`` value."""

    angle: object
    position: Position | None
    stops: tuple
    interpolation: str | None = None
    repeating: bool = False


# Length units. Conversion factors are applied by the cascade; this table is
# only the set of units the value syntax accepts.
ABSOLUTE_LENGTH_UNITS = frozenset({"px", "cm", "mm", "q", "in", "pt", "pc"})
FONT_RELATIVE_LENGTH_UNITS = frozenset({"em", "rem", "ex", "ch"})
VIEWPORT_LENGTH_UNITS = frozenset({"vw", "vh", "vmin", "vmax"})
LENGTH_UNITS = (
    ABSOLUTE_LENGTH_UNITS | FONT_RELATIVE_LENGTH_UNITS | VIEWPORT_LENGTH_UNITS
)
ANGLE_UNITS = frozenset({"deg", "grad", "rad", "turn"})


def _ascii_lower(value: str) -> str:
    return value.lower() if value.isascii() else value


def _strip(values):
    """Return ``values`` without leading and trailing whitespace tokens."""
    start, end = 0, len(values)
    while start < end and getattr(values[start], "type", None) == "whitespace":
        start += 1
    while end > start and getattr(values[end - 1], "type", None) == "whitespace":
        end -= 1
    return values[start:end]


def _significant(values):
    """Return the non-whitespace component values, in order."""
    return [item for item in values if getattr(item, "type", None) != "whitespace"]


def parse_number(component_values):
    """Parse a single ``<number>``; return ``int``/``float`` or ``None``.

    A math function that type-checks as a ``<number>`` returns a
    :class:`Calc` (with no range; the property table attaches its own).
    """
    if component_values is None:
        return None
    values_ = _strip(list(component_values))
    if len(values_) != 1:
        return None
    token = values_[0]
    if isinstance(token, _tokens.NumberToken):
        return token.value
    if isinstance(token, _parser.Function):
        from . import _calc

        return _calc.parse(token, _calc.NUMBER)
    return None


def parse_length(component_values):
    """Parse a ``<length>``; unitless zero is a length. Return ``Length``,
    a :class:`Calc` math function, or ``None``."""
    if component_values is None:
        return None
    values_ = _strip(list(component_values))
    if len(values_) != 1:
        return None
    token = values_[0]
    if isinstance(token, _parser.Function):
        from . import _calc

        return _calc.parse(token, _calc.LENGTH)
    if isinstance(token, _tokens.DimensionToken):
        unit = _ascii_lower(token.unit)
        if unit in LENGTH_UNITS:
            return Length(float(token.value), unit)
        return None
    if isinstance(token, _tokens.NumberToken) and token.value == 0:
        return Length(0.0, "px")
    return None


def parse_length_percentage(component_values):
    """Parse a ``<length-percentage>``; return ``Length``, ``Percentage``,
    a :class:`Calc` math function, or ``None``."""
    if component_values is None:
        return None
    values_ = _strip(list(component_values))
    if len(values_) == 1 and isinstance(values_[0], _tokens.PercentageToken):
        return Percentage(float(values_[0].value))
    if len(values_) == 1 and isinstance(values_[0], _parser.Function):
        from . import _calc

        return _calc.parse(values_[0], _calc.LENGTH_PERCENTAGE)
    return parse_length(values_)


# Named colors from CSS Color 4 section 6.1. Values are generated from the
# spec's table (148 entries), not typed from memory.
NAMED_COLORS = {
    "aliceblue": Color(240, 248, 255),
    "antiquewhite": Color(250, 235, 215),
    "aqua": Color(0, 255, 255),
    "aquamarine": Color(127, 255, 212),
    "azure": Color(240, 255, 255),
    "beige": Color(245, 245, 220),
    "bisque": Color(255, 228, 196),
    "black": Color(0, 0, 0),
    "blanchedalmond": Color(255, 235, 205),
    "blue": Color(0, 0, 255),
    "blueviolet": Color(138, 43, 226),
    "brown": Color(165, 42, 42),
    "burlywood": Color(222, 184, 135),
    "cadetblue": Color(95, 158, 160),
    "chartreuse": Color(127, 255, 0),
    "chocolate": Color(210, 105, 30),
    "coral": Color(255, 127, 80),
    "cornflowerblue": Color(100, 149, 237),
    "cornsilk": Color(255, 248, 220),
    "crimson": Color(220, 20, 60),
    "cyan": Color(0, 255, 255),
    "darkblue": Color(0, 0, 139),
    "darkcyan": Color(0, 139, 139),
    "darkgoldenrod": Color(184, 134, 11),
    "darkgray": Color(169, 169, 169),
    "darkgreen": Color(0, 100, 0),
    "darkgrey": Color(169, 169, 169),
    "darkkhaki": Color(189, 183, 107),
    "darkmagenta": Color(139, 0, 139),
    "darkolivegreen": Color(85, 107, 47),
    "darkorange": Color(255, 140, 0),
    "darkorchid": Color(153, 50, 204),
    "darkred": Color(139, 0, 0),
    "darksalmon": Color(233, 150, 122),
    "darkseagreen": Color(143, 188, 143),
    "darkslateblue": Color(72, 61, 139),
    "darkslategray": Color(47, 79, 79),
    "darkslategrey": Color(47, 79, 79),
    "darkturquoise": Color(0, 206, 209),
    "darkviolet": Color(148, 0, 211),
    "deeppink": Color(255, 20, 147),
    "deepskyblue": Color(0, 191, 255),
    "dimgray": Color(105, 105, 105),
    "dimgrey": Color(105, 105, 105),
    "dodgerblue": Color(30, 144, 255),
    "firebrick": Color(178, 34, 34),
    "floralwhite": Color(255, 250, 240),
    "forestgreen": Color(34, 139, 34),
    "fuchsia": Color(255, 0, 255),
    "gainsboro": Color(220, 220, 220),
    "ghostwhite": Color(248, 248, 255),
    "gold": Color(255, 215, 0),
    "goldenrod": Color(218, 165, 32),
    "gray": Color(128, 128, 128),
    "green": Color(0, 128, 0),
    "greenyellow": Color(173, 255, 47),
    "grey": Color(128, 128, 128),
    "honeydew": Color(240, 255, 240),
    "hotpink": Color(255, 105, 180),
    "indianred": Color(205, 92, 92),
    "indigo": Color(75, 0, 130),
    "ivory": Color(255, 255, 240),
    "khaki": Color(240, 230, 140),
    "lavender": Color(230, 230, 250),
    "lavenderblush": Color(255, 240, 245),
    "lawngreen": Color(124, 252, 0),
    "lemonchiffon": Color(255, 250, 205),
    "lightblue": Color(173, 216, 230),
    "lightcoral": Color(240, 128, 128),
    "lightcyan": Color(224, 255, 255),
    "lightgoldenrodyellow": Color(250, 250, 210),
    "lightgray": Color(211, 211, 211),
    "lightgreen": Color(144, 238, 144),
    "lightgrey": Color(211, 211, 211),
    "lightpink": Color(255, 182, 193),
    "lightsalmon": Color(255, 160, 122),
    "lightseagreen": Color(32, 178, 170),
    "lightskyblue": Color(135, 206, 250),
    "lightslategray": Color(119, 136, 153),
    "lightslategrey": Color(119, 136, 153),
    "lightsteelblue": Color(176, 196, 222),
    "lightyellow": Color(255, 255, 224),
    "lime": Color(0, 255, 0),
    "limegreen": Color(50, 205, 50),
    "linen": Color(250, 240, 230),
    "magenta": Color(255, 0, 255),
    "maroon": Color(128, 0, 0),
    "mediumaquamarine": Color(102, 205, 170),
    "mediumblue": Color(0, 0, 205),
    "mediumorchid": Color(186, 85, 211),
    "mediumpurple": Color(147, 112, 219),
    "mediumseagreen": Color(60, 179, 113),
    "mediumslateblue": Color(123, 104, 238),
    "mediumspringgreen": Color(0, 250, 154),
    "mediumturquoise": Color(72, 209, 204),
    "mediumvioletred": Color(199, 21, 133),
    "midnightblue": Color(25, 25, 112),
    "mintcream": Color(245, 255, 250),
    "mistyrose": Color(255, 228, 225),
    "moccasin": Color(255, 228, 181),
    "navajowhite": Color(255, 222, 173),
    "navy": Color(0, 0, 128),
    "oldlace": Color(253, 245, 230),
    "olive": Color(128, 128, 0),
    "olivedrab": Color(107, 142, 35),
    "orange": Color(255, 165, 0),
    "orangered": Color(255, 69, 0),
    "orchid": Color(218, 112, 214),
    "palegoldenrod": Color(238, 232, 170),
    "palegreen": Color(152, 251, 152),
    "paleturquoise": Color(175, 238, 238),
    "palevioletred": Color(219, 112, 147),
    "papayawhip": Color(255, 239, 213),
    "peachpuff": Color(255, 218, 185),
    "peru": Color(205, 133, 63),
    "pink": Color(255, 192, 203),
    "plum": Color(221, 160, 221),
    "powderblue": Color(176, 224, 230),
    "purple": Color(128, 0, 128),
    "rebeccapurple": Color(102, 51, 153),
    "red": Color(255, 0, 0),
    "rosybrown": Color(188, 143, 143),
    "royalblue": Color(65, 105, 225),
    "saddlebrown": Color(139, 69, 19),
    "salmon": Color(250, 128, 114),
    "sandybrown": Color(244, 164, 96),
    "seagreen": Color(46, 139, 87),
    "seashell": Color(255, 245, 238),
    "sienna": Color(160, 82, 45),
    "silver": Color(192, 192, 192),
    "skyblue": Color(135, 206, 235),
    "slateblue": Color(106, 90, 205),
    "slategray": Color(112, 128, 144),
    "slategrey": Color(112, 128, 144),
    "snow": Color(255, 250, 250),
    "springgreen": Color(0, 255, 127),
    "steelblue": Color(70, 130, 180),
    "tan": Color(210, 180, 140),
    "teal": Color(0, 128, 128),
    "thistle": Color(216, 191, 216),
    "tomato": Color(255, 99, 71),
    "turquoise": Color(64, 224, 208),
    "violet": Color(238, 130, 238),
    "wheat": Color(245, 222, 179),
    "white": Color(255, 255, 255),
    "whitesmoke": Color(245, 245, 245),
    "yellow": Color(255, 255, 0),
    "yellowgreen": Color(154, 205, 50),
}

# Fixed light-scheme values for the CSS Color 4 system colors. There is no
# theme or OS palette support yet, so these are our choice, matching common
# browser light-mode defaults. The deprecated ThreeDFace is included because
# the user-agent stylesheet uses it (fieldset borders).
SYSTEM_COLORS = {
    "canvas": Color(255, 255, 255),
    "canvastext": Color(0, 0, 0),
    "linktext": Color(0, 0, 238),
    "visitedtext": Color(85, 26, 139),
    "activetext": Color(238, 0, 0),
    "buttonface": Color(240, 240, 240),
    "buttontext": Color(0, 0, 0),
    "buttonborder": Color(118, 118, 118),
    "field": Color(255, 255, 255),
    "fieldtext": Color(0, 0, 0),
    "graytext": Color(118, 118, 118),
    "highlight": Color(0, 120, 215),
    "highlighttext": Color(255, 255, 255),
    "mark": Color(255, 255, 0),
    "marktext": Color(0, 0, 0),
    "selecteditem": Color(0, 120, 215),
    "selecteditemtext": Color(255, 255, 255),
    "accentcolor": Color(0, 120, 215),
    "accentcolortext": Color(255, 255, 255),
    "threedface": Color(240, 240, 240),
}


def _clamp(value: float, low: float, high: float) -> float:
    return low if value < low else min(value, high)


def _alpha(token):
    """Parse an ``<alpha-value>`` token (number or percentage), clamped to 0-1."""
    if isinstance(token, _tokens.NumberToken):
        return _clamp(float(token.value), 0.0, 1.0)
    if isinstance(token, _tokens.PercentageToken):
        return _clamp(float(token.value) / 100.0, 0.0, 1.0)
    return None


def _rgb_channel(token):
    """Parse an ``rgb()`` channel (number or percentage), clamped to 0-255."""
    if isinstance(token, _tokens.NumberToken):
        return _clamp(float(token.value), 0.0, 255.0)
    if isinstance(token, _tokens.PercentageToken):
        return _clamp(float(token.value) * 255.0 / 100.0, 0.0, 255.0)
    return None


def _is_none(token):
    return isinstance(token, _tokens.IdentToken) and _ascii_lower(token.value) == "none"


def _hue(token):
    """Parse a ``<hue>`` (number or angle) into degrees, or ``None``."""
    if isinstance(token, _tokens.NumberToken):
        return float(token.value)
    if isinstance(token, _tokens.DimensionToken):
        unit = _ascii_lower(token.unit)
        if unit == "deg":
            return float(token.value)
        if unit == "grad":
            return float(token.value) * 0.9
        if unit == "rad":
            return math.degrees(float(token.value))
        if unit == "turn":
            return float(token.value) * 360.0
    return None


def _hsl_to_rgb(hue: float, saturation: float, lightness: float):
    """Convert clamped HSL to sRGB channels in 0-255, per CSS Color 4's sample code."""
    # A non-finite hue makes ``hue % 360`` a ``nan``. The tokenizer clamps
    # numbers, but this function is public within the package, so guard here.
    if not math.isfinite(hue):
        hue = 0.0
    hue = hue % 360.0
    saturation = _clamp(saturation, 0.0, 100.0) / 100.0
    lightness = _clamp(lightness, 0.0, 100.0) / 100.0
    amount = saturation * min(lightness, 1.0 - lightness)

    def channel(n):
        k = (n + hue / 30.0) % 12.0
        return lightness - amount * max(-1.0, min(k - 3.0, 9.0 - k, 1.0))

    return channel(0) * 255.0, channel(8) * 255.0, channel(4) * 255.0


def _legacy_arguments(arguments):
    """Split legacy comma-separated arguments into stripped segments, or ``None``."""
    segments = [[]]
    for item in arguments:
        if getattr(item, "type", None) == "comma":
            segments.append([])
        else:
            segments[-1].append(item)
    segments = [_strip(segment) for segment in segments]
    if any(len(segment) != 1 for segment in segments):
        return None
    return [segment[0] for segment in segments]


def _modern_arguments(arguments):
    """Split modern space-separated arguments into tokens, checking the ``/``."""
    tokens = _significant(arguments)
    if len(tokens) == 3:
        return tokens, None
    if len(tokens) == 5:
        separator = tokens[3]
        if isinstance(separator, _tokens.DelimToken) and separator.value == "/":
            return tokens[:3], tokens[4]
    return None


def _parse_rgb(function):
    arguments = function.arguments
    has_comma = any(getattr(item, "type", None) == "comma" for item in arguments)
    if has_comma:
        components = _legacy_arguments(arguments)
        if components is None or len(components) not in (3, 4):
            return None
        channels = components[:3]
        # The legacy grammar uses either three numbers or three percentages.
        all_numbers = all(isinstance(item, _tokens.NumberToken) for item in channels)
        all_percentages = all(
            isinstance(item, _tokens.PercentageToken) for item in channels
        )
        if not (all_numbers or all_percentages):
            return None
        alpha = 1.0
        if len(components) == 4:
            alpha = _alpha(components[3])
            if alpha is None:
                return None
    else:
        parsed = _modern_arguments(arguments)
        if parsed is None:
            return None
        channels, alpha_token = parsed
        alpha = 1.0 if alpha_token is None else _alpha(alpha_token)
        if alpha is None and not _is_none(alpha_token):
            return None
        if alpha is None:
            alpha = 0.0

    values = []
    for item in channels:
        if _is_none(item):
            values.append(0.0)
        else:
            value = _rgb_channel(item)
            if value is None:
                return None
            values.append(value)
    return Color(*values, alpha=alpha)


def _parse_hsl(function):
    arguments = function.arguments
    has_comma = any(getattr(item, "type", None) == "comma" for item in arguments)
    if has_comma:
        components = _legacy_arguments(arguments)
        if components is None or len(components) not in (3, 4):
            return None
        hue_token, saturation_token, lightness_token = components[:3]
        if not isinstance(saturation_token, _tokens.PercentageToken):
            return None
        if not isinstance(lightness_token, _tokens.PercentageToken):
            return None
        hue = _hue(hue_token)
        if hue is None:
            return None
        saturation = float(saturation_token.value)
        lightness = float(lightness_token.value)
        alpha = 1.0
        if len(components) == 4:
            alpha = _alpha(components[3])
            if alpha is None:
                return None
    else:
        parsed = _modern_arguments(arguments)
        if parsed is None:
            return None
        components, alpha_token = parsed
        hue_token, saturation_token, lightness_token = components
        if _is_none(hue_token):
            hue = 0.0
        else:
            hue = _hue(hue_token)
        if hue is None:
            return None
        saturation = _hsl_component(saturation_token)
        lightness = _hsl_component(lightness_token)
        if saturation is None or lightness is None:
            return None
        alpha = 1.0 if alpha_token is None else _alpha(alpha_token)
        if alpha is None and not _is_none(alpha_token):
            return None
        if alpha is None:
            alpha = 0.0

    r, g, b = _hsl_to_rgb(hue, saturation, lightness)
    return Color(
        _clamp(r, 0.0, 255.0),
        _clamp(g, 0.0, 255.0),
        _clamp(b, 0.0, 255.0),
        alpha,
    )


def _hsl_component(token):
    """Parse a modern HSL saturation/lightness: number or percentage, or none."""
    if _is_none(token):
        return 0.0
    if isinstance(token, _tokens.NumberToken):
        return float(token.value)
    if isinstance(token, _tokens.PercentageToken):
        return float(token.value)
    return None


def _parse_hex(value):
    """Parse the digits of a 3/4/6/8-digit hex color, or return ``None``."""
    if len(value) not in (3, 4, 6, 8):
        return None
    if any(char not in "0123456789abcdefABCDEF" for char in value):
        return None
    if len(value) in (3, 4):
        channels = [int(char * 2, 16) for char in value]
    else:
        channels = [int(value[i : i + 2], 16) for i in range(0, len(value), 2)]
    if len(channels) == 4:
        return Color(*channels[:3], alpha=channels[3] / 255.0)
    return Color(*channels)


def parse_color(component_values):
    """Parse a ``<color>``; return ``Color``, ``"currentcolor"`` or ``None``.

    ``currentcolor`` is returned as the keyword string because it depends on
    the element's computed ``color``; the cascade resolves it.
    """
    if component_values is None:
        return None
    values = _strip(list(component_values))
    if len(values) != 1:
        return None
    item = values[0]
    if isinstance(item, _tokens.IdentToken):
        name = _ascii_lower(item.value)
        if name == "transparent":
            return Color(0, 0, 0, 0)
        if name == "currentcolor":
            return "currentcolor"
        found = NAMED_COLORS.get(name) or SYSTEM_COLORS.get(name)
        return found
    if isinstance(item, _tokens.HashToken):
        return _parse_hex(item.value)
    if isinstance(item, _parser.Function):
        name = _ascii_lower(item.name)
        if name in ("rgb", "rgba"):
            return _parse_rgb(item)
        if name in ("hsl", "hsla"):
            return _parse_hsl(item)
    return None


def _rounded(value: float) -> float:
    """Round half up to six decimals, avoiding binary tie artifacts."""
    return math.floor(value * 1e6 + 0.5) / 1e6


def _format_number(value: float) -> str:
    if value == int(value):
        return str(int(value))
    return f"{value:.6f}".rstrip("0").rstrip(".")


def serialize_color(color) -> str:
    """Serialize a color the way CSSOM serializes an sRGB value.

    Integer channels print without a decimal point; alpha 1 uses ``rgb()``,
    any other alpha uses ``rgba()``. The ``"currentcolor"`` marker serializes
    back to the keyword.
    """
    if color == "currentcolor":
        return "currentcolor"
    r, g, b = (
        _format_number(_rounded(_clamp(channel, 0.0, 255.0)))
        for channel in (color.r, color.g, color.b)
    )
    alpha = _rounded(_clamp(color.alpha, 0.0, 1.0))
    if alpha >= 1.0:
        return f"rgb({r}, {g}, {b})"
    return f"rgba({r}, {g}, {b}, {_format_number(alpha)})"


# -- Angles, positions and images ------------------------------------------------
#
# CSS Values 4's <position> (roadmap step 9b) and CSS Images 3/4's <image>:
# ``url()`` and the six gradient functions. The value types live above with the
# other value types; this section holds their parsers.

_POSITION_HORIZONTAL = frozenset({"left", "right"})
_POSITION_VERTICAL = frozenset({"top", "bottom"})

_RADIAL_EXTENTS = frozenset(
    {"closest-side", "closest-corner", "farthest-side", "farthest-corner"}
)

# css-color-4 section 12.1: the color spaces of <color-interpolation-method>.
_RECTANGULAR_COLOR_SPACES = frozenset(
    {
        "srgb",
        "srgb-linear",
        "display-p3",
        "a98-rgb",
        "prophoto-rgb",
        "rec2020",
        "lab",
        "oklab",
        "xyz",
        "xyz-d50",
        "xyz-d65",
    }
)
_POLAR_COLOR_SPACES = frozenset({"hsl", "hwb", "lch", "oklch"})
_HUE_INTERPOLATION_METHODS = frozenset(
    {"shorter", "longer", "increasing", "decreasing"}
)

# Functions parsed as gradients, and their ``(kind, repeating)`` shape. The
# legacy ``-webkit-`` spellings are deliberately absent: css-images-4 defines
# no compatibility requirement for them, and no modern stylesheet needs them.
_GRADIENT_FUNCTIONS = {
    "linear-gradient": ("linear", False),
    "repeating-linear-gradient": ("linear", True),
    "radial-gradient": ("radial", False),
    "repeating-radial-gradient": ("radial", True),
    "conic-gradient": ("conic", False),
    "repeating-conic-gradient": ("conic", True),
}


def angle_to_degrees(angle: Angle) -> float:
    """A specified :class:`Angle` in degrees, the computed angle unit."""
    if angle.unit == "deg":
        return float(angle.value)
    if angle.unit == "grad":
        return float(angle.value) * 0.9
    if angle.unit == "rad":
        return math.degrees(float(angle.value))
    if angle.unit == "turn":
        return float(angle.value) * 360.0
    raise AssertionError(f"unknown angle unit {angle.unit!r}")


def _angle_token(item):
    """One specified angle: an angle dimension or a unitless zero."""
    if isinstance(item, _tokens.DimensionToken):
        unit = _ascii_lower(item.unit)
        if unit in ANGLE_UNITS:
            return Angle(float(item.value), unit)
    if isinstance(item, _tokens.NumberToken) and item.value == 0:
        return Angle(0.0, "deg")
    return None


def parse_angle(component_values):
    """Parse one ``<angle>`` (a unitless zero included); return :class:`Angle`
    or ``None``. Math functions are not accepted as angles yet."""
    if component_values is None:
        return None
    items = _strip(list(component_values))
    if len(items) != 1:
        return None
    return _angle_token(items[0])


def _angle_percentage_token(item):
    """One ``<angle-percentage>`` or unitless zero, for conic gradient stops."""
    angle = _angle_token(item)
    if angle is not None:
        return angle
    if isinstance(item, _tokens.PercentageToken):
        return Percentage(float(item.value))
    return None


def parse_angle_percentage(component_values):
    """Parse one ``<angle-percentage>`` (a unitless zero included)."""
    if component_values is None:
        return None
    items = _strip(list(component_values))
    if len(items) != 1:
        return None
    return _angle_percentage_token(items[0])


def _position_axis(item):
    """Classify one ``<position>`` component.

    Returns ``("edge", keyword)``, ``("center",)`` or ``("lp", value)``, or
    ``None``. A keyword that is not a position keyword is not a length either.
    """
    if isinstance(item, _tokens.IdentToken):
        name = _ascii_lower(item.value)
        if name in _POSITION_HORIZONTAL or name in _POSITION_VERTICAL:
            return ("edge", name)
        if name == "center":
            return ("center",)
        return None
    value = parse_length_percentage([item])
    if value is None:
        return None
    return ("lp", value)


def _position_single(axis):
    if axis[0] == "lp":
        return Position(axis[1], "center")
    if axis[0] == "center":
        return Position("center", "center")
    if axis[1] in _POSITION_HORIZONTAL:
        return Position(axis[1], "center")
    return Position("center", axis[1])


def _position_pair(first, second):
    """The two-value form, where a lone length takes the free axis."""
    if first[0] == "lp" and second[0] == "lp":
        return Position(first[1], second[1])
    if first[0] == "lp":
        if second[0] == "edge" and second[1] in _POSITION_VERTICAL:
            return Position(first[1], second[1])
        if second[0] == "center":
            return Position(first[1], "center")
        return None
    if first[0] == "edge":
        if second[0] == "lp":
            # Only a horizontal keyword may come first: ``top 10px`` is
            # invalid, as ``10px left`` is.
            if first[1] in _POSITION_HORIZONTAL:
                return Position(first[1], second[1])
            return None
        if second[0] == "edge":
            first_horizontal = first[1] in _POSITION_HORIZONTAL
            second_horizontal = second[1] in _POSITION_HORIZONTAL
            if first_horizontal and not second_horizontal:
                return Position(first[1], second[1])
            if second_horizontal and not first_horizontal:
                return Position(second[1], first[1])
            return None
        if second[0] == "center":
            if first[1] in _POSITION_HORIZONTAL:
                return Position(first[1], "center")
            return Position("center", first[1])
        return None
    # first is center
    if second[0] == "lp":
        return Position("center", second[1])
    if second[0] == "edge":
        if second[1] in _POSITION_HORIZONTAL:
            return Position(second[1], "center")
        return Position("center", second[1])
    if second[0] == "center":
        return Position("center", "center")
    return None


def _position_edge_form(items):
    """The three- and four-value edge-offset form (Backgrounds 3 section 2.4).

    Two groups, one per axis, each ``center`` or an edge keyword with an
    optional offset; a length must follow its edge keyword.
    """
    groups = []
    index = 0
    while index < len(items):
        axis = _position_axis(items[index])
        if axis is None:
            return None
        if axis[0] == "center":
            groups.append((None, None))
            index += 1
            continue
        if axis[0] != "edge":
            return None
        offset = None
        if index + 1 < len(items):
            following = _position_axis(items[index + 1])
            if following is not None and following[0] == "lp":
                offset = following[1]
                index += 1
        groups.append((axis[1], offset))
        index += 1
    if len(groups) != 2:
        return None
    horizontal = [group for group in groups if group[0] in _POSITION_HORIZONTAL]
    vertical = [group for group in groups if group[0] in _POSITION_VERTICAL]
    centers = [group for group in groups if group[0] is None]
    if len(horizontal) > 1 or len(vertical) > 1:
        return None
    if horizontal:
        x_group = horizontal[0]
    elif centers:
        x_group = centers.pop()
    else:
        return None
    if vertical:
        y_group = vertical[0]
    elif centers:
        y_group = centers.pop()
    else:
        return None
    if centers:
        return None

    def axis_value(group):
        if group[0] is None:
            return "center"
        if group[1] is None:
            return group[0]
        return (group[0], group[1])

    return Position(axis_value(x_group), axis_value(y_group))


def _parse_position_prefix(items, *, background=False):
    """Parse the greediest valid ``<position>`` prefix of ``items``.

    Returns ``(Position, consumed)`` or ``(None, 0)``. Three or more
    components are only the edge-offset form, as Values 4's greedy parsing
    requires; a two-component prefix is the two-value form. The three-value
    form is ``<bg-position>`` only (``background=True``): Values 4 disallows
    it in ``<position>``, so ``object-position`` and gradients reject it.
    """
    for count in range(min(4, len(items)), 0, -1):
        if count == 3 and not background:
            continue
        part = items[:count]
        if count >= 3:
            position = _position_edge_form(part)
        elif count == 2:
            first = _position_axis(part[0])
            second = _position_axis(part[1])
            position = (
                None
                if first is None or second is None
                else _position_pair(first, second)
            )
        else:
            axis = _position_axis(part[0])
            position = None if axis is None else _position_single(axis)
        if position is not None:
            return position, count
    return None, 0


def parse_position(component_values, *, background=False):
    """Parse a complete ``<position>``, or ``<bg-position>`` (which adds the
    three-value form) with ``background=True``.

    Returns a :class:`Position` whose axes are keywords, length-percentages
    or ``(edge, offset)`` pairs, or ``None``. The shorthand parser uses
    :func:`_parse_position_prefix` to consume a prefix greedily.
    """
    if component_values is None:
        return None
    items = _significant(component_values)
    if not items:
        return None
    position, consumed = _parse_position_prefix(items, background=background)
    if position is None or consumed != len(items):
        return None
    return position


def _gradient_segments(arguments):
    """Split gradient arguments at top-level commas, dropping whitespace."""
    segments = [[]]
    for item in arguments:
        if getattr(item, "type", None) == "comma":
            segments.append([])
        else:
            segments[-1].append(item)
    return [_significant(segment) for segment in segments]


def _keyword(item):
    if isinstance(item, _tokens.IdentToken):
        return _ascii_lower(item.value)
    return None


def _parse_interpolation(items, index):
    """Parse ``in <color-space> [<hue-interpolation-method>]?``.

    Returns ``(normalized text, next index)`` or ``(None, index)``.
    """
    if index + 1 >= len(items):
        return None, index
    space = _keyword(items[index + 1])
    if space not in _RECTANGULAR_COLOR_SPACES and space not in _POLAR_COLOR_SPACES:
        return None, index
    text = "in " + space
    index += 2
    if space in _POLAR_COLOR_SPACES and index < len(items):
        method = _keyword(items[index])
        if method in _HUE_INTERPOLATION_METHODS:
            if index + 1 >= len(items) or _keyword(items[index + 1]) != "hue":
                return None, index
            text += " " + method + " hue"
            index += 2
    return text, index


def _parse_direction(items):
    """``to <side-or-corner>``, canonicalized horizontal then vertical."""
    if len(items) < 2 or len(items) > 3:
        return None
    sides = [_keyword(item) for item in items[1:]]
    if any(side is None for side in sides):
        return None
    if any(side not in _POSITION_HORIZONTAL | _POSITION_VERTICAL for side in sides):
        return None
    horizontal = [side for side in sides if side in _POSITION_HORIZONTAL]
    vertical = [side for side in sides if side in _POSITION_VERTICAL]
    if len(horizontal) > 1 or len(vertical) > 1 or not (horizontal or vertical):
        return None
    return "to " + " ".join(horizontal + vertical)


def _parse_linear_prelude(items):
    direction = None
    interpolation = None
    index = 0
    while index < len(items):
        name = _keyword(items[index])
        if name == "to" and direction is None:
            end = index + 1
            while (
                end < len(items)
                and _keyword(items[end]) in _POSITION_HORIZONTAL | _POSITION_VERTICAL
            ):
                end += 1
            direction = _parse_direction(items[index:end])
            if direction is None:
                return None
            index = end
            continue
        if name == "in" and interpolation is None:
            interpolation, index = _parse_interpolation(items, index)
            if interpolation is None:
                return None
            continue
        if direction is None:
            angle = _angle_token(items[index])
            if angle is not None:
                direction = angle
                index += 1
                continue
        return None
    return direction, interpolation


def _radial_size_value(item, allow_percentage=True):
    """One explicit radial size: a non-negative length-percentage."""
    if isinstance(item, _tokens.IdentToken):
        return None
    calc = _calc_parse(item, minimum=0.0)
    if calc is not None:
        return calc
    value = parse_length_percentage([item])
    if value is None or value.value < 0:
        return None
    if not allow_percentage and isinstance(value, Percentage):
        return None
    return value


def _calc_parse(item, *, minimum=None):
    from . import _calc

    return _calc.parse(item, _calc.LENGTH_PERCENTAGE, minimum=minimum)


def _parse_radial_prelude(items):
    shape = None
    size = None
    position = None
    interpolation = None
    index = 0
    while index < len(items):
        name = _keyword(items[index])
        if name in ("circle", "ellipse"):
            if shape is not None or position is not None:
                return None
            shape = name
            index += 1
            continue
        if name in _RADIAL_EXTENTS:
            if size is not None or position is not None:
                return None
            size = name
            index += 1
            continue
        if name == "at":
            if position is not None:
                return None
            position, consumed = _parse_position_prefix(items[index + 1 :])
            if position is None:
                return None
            index += 1 + consumed
            continue
        if name == "in":
            if interpolation is not None:
                return None
            started = shape is not None or size is not None or position is not None
            interpolation, index = _parse_interpolation(items, index)
            # The method goes before or after the whole shape, size and
            # position group, never inside it.
            if interpolation is None or (started and index < len(items)):
                return None
            continue
        if size is not None or position is not None:
            return None
        first = _radial_size_value(items[index])
        if first is None:
            return None
        if index + 1 < len(items):
            second = _radial_size_value(items[index + 1])
            if second is not None:
                size = (first, second)
                index += 2
                continue
        size = (first,)
        index += 1
    if not _radial_shape_allows(shape, size):
        return None
    return shape, size, position, interpolation


def _radial_shape_allows(shape, size):
    """Check the shape/size combinations CSS Images 3 leaves invalid."""
    if not isinstance(size, tuple):
        return True
    if len(size) == 1:
        if _length_percentage_has_percentage(size[0]):
            return False
        return shape != "ellipse"
    # Two explicit values: an ellipse only.
    return shape != "circle"


def _length_percentage_has_percentage(value):
    """Whether a length-percentage value involves a percentage at all."""
    if isinstance(value, Percentage):
        return True
    if isinstance(value, Calc):
        stack = [value.expression]
        while stack:
            node = stack.pop()
            if isinstance(node, Percentage):
                return True
            if isinstance(node, tuple):
                if node and node[0] in ("sum", "product", "min", "max", "clamp"):
                    stack.extend(node[1])
                else:
                    stack.append(node[1])
        return False
    return False


def _parse_conic_prelude(items):
    angle = None
    position = None
    interpolation = None
    index = 0
    while index < len(items):
        name = _keyword(items[index])
        if name == "from":
            if angle is not None or position is not None or index + 1 >= len(items):
                return None
            angle = _angle_token(items[index + 1])
            if angle is None:
                return None
            index += 2
            continue
        if name == "at":
            if position is not None:
                return None
            position, consumed = _parse_position_prefix(items[index + 1 :])
            if position is None:
                return None
            index += 1 + consumed
            continue
        if name == "in":
            if interpolation is not None:
                return None
            started = angle is not None or position is not None
            interpolation, index = _parse_interpolation(items, index)
            # Before or after the whole ``from``/``at`` group, never inside.
            if interpolation is None or (started and index < len(items)):
                return None
            continue
        return None
    return angle, position, interpolation


def _stop_position(item, angular):
    if angular:
        return _angle_percentage_token(item)
    return parse_length_percentage([item])


def _parse_stops(segments, *, angular):
    """Parse a ``<color-stop-list>``; hints must sit between two stops."""
    stops = []
    after_stop = False
    for segment in segments:
        color = parse_color([segment[0]])
        if color is not None:
            positions = []
            for item in segment[1:]:
                position = _stop_position(item, angular)
                if position is None:
                    return None
                positions.append(position)
            if len(positions) > 2:
                return None
            stops.append(ColorStop(color, tuple(positions)))
            after_stop = True
            continue
        if not after_stop or len(segment) != 1:
            return None
        position = _stop_position(segment[0], angular)
        if position is None:
            return None
        stops.append(ColorHint(position))
        after_stop = False
    if not stops or not isinstance(stops[-1], ColorStop):
        return None
    return tuple(stops)


def _parse_gradient(function, name):
    spec = _GRADIENT_FUNCTIONS.get(name)
    # An unclosed function (cut off at the end of input) is closed by the
    # parser's rules, as browsers accept it.
    if spec is None:
        return None
    kind, repeating = spec
    segments = _gradient_segments(function.arguments)
    if not segments or any(not segment for segment in segments):
        return None
    prelude = []
    if parse_color([segments[0][0]]) is None:
        prelude = segments[0]
        segments = segments[1:]
        if not segments:
            return None

    if kind == "linear":
        parsed = _parse_linear_prelude(prelude)
        if parsed is None:
            return None
        direction, interpolation = parsed
        stops = _parse_stops(segments, angular=False)
        if stops is None:
            return None
        return LinearGradient(direction, stops, interpolation, repeating)

    if kind == "radial":
        parsed = _parse_radial_prelude(prelude)
        if parsed is None:
            return None
        shape, size, position, interpolation = parsed
        stops = _parse_stops(segments, angular=False)
        if stops is None:
            return None
        return RadialGradient(shape, size, position, stops, interpolation, repeating)

    parsed = _parse_conic_prelude(prelude)
    if parsed is None:
        return None
    angle, position, interpolation = parsed
    stops = _parse_stops(segments, angular=True)
    if stops is None:
        return None
    return ConicGradient(angle, position, stops, interpolation, repeating)


def parse_image(component_values):
    """Parse one ``<image>``: ``url()`` or a CSS Images 3/4 gradient.

    Returns :class:`URL`, :class:`LinearGradient`, :class:`RadialGradient` or
    :class:`ConicGradient`, or ``None``. ``image-set()`` and ``cross-fade()``
    are not supported yet. A stop color this engine cannot parse (``oklch()``,
    ``color-mix()``) makes the whole value invalid.
    """
    if component_values is None:
        return None
    items = _significant(component_values)
    if len(items) != 1:
        return None
    item = items[0]
    if isinstance(item, _tokens.IdentToken):
        return "none" if _ascii_lower(item.value) == "none" else None
    if isinstance(item, _tokens.URLToken):
        return URL(item.value)
    if isinstance(item, _parser.Function):
        name = _ascii_lower(item.name)
        if name == "url":
            arguments = _strip(item.arguments)
            if len(arguments) == 1 and isinstance(arguments[0], _tokens.StringToken):
                return URL(arguments[0].value)
            return None
        return _parse_gradient(item, name)
    return None
