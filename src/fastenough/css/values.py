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
- :class:`Calc` is a math function value (``calc()``, ``min()``,
  ``round()``, ``sin()`` and the rest): an immutable calculation tree plus the property's value
  range. The private :mod:`fastenough.css._calc` parses, type-checks,
  simplifies and evaluates it; a computed ``Calc`` that still contains a
  percentage resolves against a basis through :meth:`Calc.resolve`.
- :class:`Color` holds sRGB channels as floats in 0-255 and alpha in 0-1.
  Channels stay floats until serialization; the CSSOM serialization rounds
  them (see :func:`serialize_color`).
- :class:`ColorFunction` holds a color in a non-legacy space as that space's
  name, three channel values (``None`` for a missing component) and an alpha
  that may be ``None``; :class:`ColorMix` holds a specified ``color-mix()``
  until it is resolved.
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
  ``url()`` and those six gradient functions, plus ``image-set()``, rejecting
  ``cross-fade()`` and any stop color the ``<color>`` parser does not know.
- :class:`GenericFamily` is a generic font family keyword (``serif``,
  ``sans-serif``, ...); every other family name stays a ``str``.
- Keywords are lowercase ``str`` and numbers are ``int``/``float``.

Supported length units are the absolute units (``px``, ``cm``, ``mm``, ``q``,
``in``, ``pt``, ``pc``), the font-relative units (``em``, ``ex``, ``cap``,
``ch``, ``ic``, ``lh`` and their root forms ``rem`` and so on) and the
viewport units (``vw``, ``vh``, ``vi``, ``vb``, ``vmin``, ``vmax``, also with
an ``s``, ``l`` or ``d`` prefix). Unit
names are ASCII case-insensitive. A unitless zero is a valid length. Inside
a math function there is no unitless zero (``calc(0 + 1px)`` is invalid),
because numbers and lengths have different types there.

Colors cover the named colors and ``transparent``, 3/4/6/8-digit hex
notation, ``rgb()``/``rgba()``, ``hsl()``/``hsla()`` and ``hwb()``, both the
legacy comma syntax and the modern space syntax with ``/ alpha`` (including
``none`` where the spec allows it), plus CSS Color 4's ``lab()``, ``lch()``,
``oklab()``, ``oklch()`` and ``color()`` (the ten predefined spaces) and CSS
Color 5's ``color-mix()``. Every color stays in its own space: a legacy sRGB
value is a :class:`Color` (channels 0-255), anything else is a
:class:`ColorFunction` whose channels use that space's units and whose
``None`` marks a missing component; a ``color-mix()`` is a
:class:`ColorMix` until computed-value time. :func:`convert_color` implements
the CSS Color 4 conversions, :func:`mix_colors` the CSS Color 5 mix, and
:func:`resolve_color` replaces ``currentcolor`` and mixes. ``currentcolor``
parses to the keyword string ``"currentcolor"``; the cascade resolves it.
System colors are fixed light-scheme values (a documented choice, there is no
theme support yet).

This module must not import ``dom``; it reads the component-value classes from
:mod:`fastenough.css.parser` and the token classes from
:mod:`fastenough.css.tokenizer`.
"""

from __future__ import annotations

import math
import sys
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from typing import Any

from . import parser as _parser
from . import tokenizer as _tokens

__all__ = [
    "IMAGE_TYPES",
    "URL",
    "Angle",
    "AttrValue",
    "BasicShapeBox",
    "Calc",
    "CircleShape",
    "Color",
    "ColorFunction",
    "ColorHint",
    "ColorMix",
    "ColorStop",
    "ConicGradient",
    "ContentWithAlt",
    "CounterValue",
    "CountersValue",
    "CubicBezier",
    "EllipseShape",
    "FilterFunction",
    "Flex",
    "FontDescriptorRange",
    "FontSrcLocal",
    "FontSrcUrl",
    "FontStyleRange",
    "GenericFamily",
    "GridLine",
    "GridSubgrid",
    "GridTrackList",
    "ImageSet",
    "ImageSetOption",
    "InsetShape",
    "Length",
    "LightDark",
    "LinearEasing",
    "LinearGradient",
    "MarkerString",
    "Number",
    "OverflowClipMargin",
    "PathShape",
    "Percentage",
    "PolygonShape",
    "Position",
    "QuoteKeyword",
    "RadialGradient",
    "RectShape",
    "RelativeColor",
    "ScrollSnapAlign",
    "ScrollSnapType",
    "ScrollbarColor",
    "Steps",
    "SystemColor",
    "Time",
    "TrackFitContent",
    "TrackMinMax",
    "TrackRepeat",
    "TransformFunction",
    "XywhShape",
    "angle_to_degrees",
    "color_channels",
    "convert_color",
    "interpolate_colors",
    "is_color",
    "mix_colors",
    "parse_angle",
    "parse_angle_percentage",
    "parse_color",
    "parse_easing_function",
    "parse_image",
    "parse_length",
    "parse_length_percentage",
    "parse_number",
    "parse_position",
    "parse_time",
    "parse_transform_function",
    "parse_transform_list",
    "parse_transform_origin",
    "parse_url",
    "resolve_color",
    "select_image_option",
    "serialize_color",
    "time_to_seconds",
]


@dataclass(frozen=True, slots=True)
class Length:
    """A specified length: ``value`` in ``unit`` (lowercase unit name)."""

    value: float
    unit: str

    def __repr__(self) -> str:
        return f"Length({self.value}, {self.unit!r})"


@dataclass(frozen=True, slots=True)
class Percentage:
    """A percentage value; ``value`` is the number before the percent sign."""

    value: float

    def __repr__(self) -> str:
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

    def __repr__(self) -> str:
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
    if isinstance(node, Time):
        return ("time", node.unit, node.value, math.copysign(1.0, node.value))
    if isinstance(node, Flex):
        return ("fr", node.value, math.copysign(1.0, node.value))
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

    def __eq__(self, other: object) -> bool:
        # Equality and hashing keep the sign of every zero in the tree, so
        # the cascade's style sharing never merges two values that resolve
        # differently, such as ``1px * 1px / min(0%, 0px * -1)`` and
        # ``1px * 1px / min(0%, 0px)``.
        if not isinstance(other, Calc):
            return NotImplemented
        return self._key() == other._key()

    def __hash__(self) -> int:
        return hash(self._key())

    def __repr__(self) -> str:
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

    def __repr__(self) -> str:
        return f"Color({self.r}, {self.g}, {self.b}, alpha={self.alpha})"


@dataclass(frozen=True, slots=True, eq=False)
class SystemColor(Color):
    """The specified value of a system color keyword (CSS Color 4).

    As a :class:`Color` it is the light-scheme value, so specified values and
    their serialization do not depend on any color scheme. ``dark`` is the
    value under a dark used color scheme. :func:`resolve_color` turns it into
    a plain :class:`Color`, so a computed value is never a ``SystemColor``.
    """

    dark: Color | None = None

    def __eq__(self, other: object) -> bool:
        if other.__class__ is Color:
            return (self.r, self.g, self.b, self.alpha) == (
                other.r,
                other.g,
                other.b,
                other.alpha,
            )
        if other.__class__ is SystemColor:
            return self == other.light and self.dark == other.dark
        return NotImplemented

    __hash__ = Color.__hash__

    @property
    def light(self) -> Color:
        return Color(self.r, self.g, self.b, self.alpha)


@dataclass(frozen=True, slots=True)
class ColorFunction:
    """A color kept in a non-legacy color space (step 9c).

    ``space`` is the lowercase function or color-space name: ``"lab"``,
    ``"lch"``, ``"oklab"``, ``"oklch"``, ``"hwb"``, ``"hsl"`` (only as an
    interpolation result) or one of ``color()``'s predefined spaces
    (``"srgb"``, ``"srgb-linear"``, ``"display-p3"``, ``"a98-rgb"``,
    ``"prophoto-rgb"``, ``"rec2020"``, ``"xyz"``, ``"xyz-d50"``,
    ``"xyz-d65"``). ``channels`` holds the three channel values in that
    space's own units after percentage conversion (``lab``: L 0-100, a/b
    numbers; ``lch``: L 0-100, C, hue degrees; ``oklab``/``oklch``: L 0-1
    and the other channels; ``color()``: numbers); ``None`` marks a
    missing component (``none``), which is not the same as zero. ``alpha``
    is in 0-1, or ``None`` when it is missing.

    Unlike :class:`Color`, this type is never converted at computed-value
    time: ``lab(...)`` computes to ``lab(...)``, as CSS Color 4 requires.
    """

    space: str
    channels: tuple
    alpha: float | None = 1.0

    def __post_init__(self):
        object.__setattr__(
            self,
            "channels",
            tuple(None if item is None else float(item) for item in self.channels),
        )
        if self.alpha is not None:
            object.__setattr__(self, "alpha", float(self.alpha))

    def __repr__(self) -> str:
        return f"ColorFunction({self.space!r}, {self.channels!r}, alpha={self.alpha})"


@dataclass(frozen=True, slots=True)
class ColorMix:
    """The specified value of ``color-mix()`` (CSS Color 5, road map step 9c).

    It cannot be reduced until computed-value time because an argument may be
    ``currentcolor`` or contain ``var()``. ``space`` is the interpolation
    space (``"oklab"`` when the ``in`` clause is omitted), ``hue`` one of
    ``shorter``/``longer``/``increasing``/``decreasing``, and ``items`` a
    tuple of ``(color, percentage)`` pairs where ``percentage`` is a float in
    0-100 or ``None`` when omitted. The computed value is a plain
    :class:`Color` or :class:`ColorFunction`.
    """

    space: str
    hue: str
    items: tuple

    def __repr__(self) -> str:
        return f"ColorMix({self.space!r}, {self.hue!r}, {self.items!r})"


@dataclass(frozen=True, slots=True)
class RelativeColor:
    """The specified value of a relative color or of ``contrast-color()``
    (CSS Color 5), resolved at computed-value time by :func:`resolve_color`.

    ``function`` is ``"rgb"``, ``"hsl"``, ``"hwb"``, ``"lab"``, ``"lch"``,
    ``"oklab"``, ``"oklch"``, ``"color"`` or ``"contrast-color"``, and
    ``space`` the predefined space of ``color()``, else ``None``. ``origin``
    is a specified color. ``channels`` holds three entries, each a channel
    keyword or ``"none"`` (a ``str``), a ``float``, a :class:`Percentage`, an
    :class:`Angle` or a :class:`Calc` that may use the channel keywords;
    ``alpha`` is such an entry, or ``None`` when omitted (the origin's alpha).
    ``contrast-color()`` has no channels.
    """

    function: str
    space: str | None
    origin: Any
    channels: tuple = ()
    alpha: Any = None

    def __repr__(self) -> str:
        return (
            f"RelativeColor({self.function!r}, {self.space!r}, {self.origin!r}, "
            f"{self.channels!r}, alpha={self.alpha!r})"
        )


@dataclass(frozen=True, slots=True)
class LightDark:
    """The specified value of ``light-dark(<color>, <color>)`` (CSS Color 5).

    ``light`` and ``dark`` are specified colors (possibly ``currentcolor``,
    a :class:`ColorMix` or another ``LightDark``). The computed value is the
    one the element's used color scheme picks, which depends on the
    ``color-scheme`` property and the user's preference, so it is resolved
    at computed-value time by :func:`resolve_color`.
    """

    light: Any
    dark: Any

    def __repr__(self) -> str:
        return f"LightDark({self.light!r}, {self.dark!r})"


# The specified colors resolved at computed-value time, and every specified
# color type that is not a plain ``Color``.
DEFERRED_COLOR_TYPES = (ColorMix, LightDark, RelativeColor, SystemColor)
MODERN_COLOR_TYPES = (ColorFunction, *DEFERRED_COLOR_TYPES)


@dataclass(frozen=True, slots=True)
class GenericFamily:
    """A generic font family keyword, such as ``serif`` or ``system-ui``.

    ``font-family`` stores one of these for an unquoted generic keyword (so a
    serializer writes it bare), while every family name, quoted or not, stays
    a plain ``str``: ``"serif"`` (a family literally named "serif") and ``serif``
    (the generic family) are different values.
    """

    keyword: str

    def __repr__(self) -> str:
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

    def __repr__(self) -> str:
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

    def __repr__(self) -> str:
        return f"AttrValue({self.name!r})"


@dataclass(frozen=True, slots=True)
class Angle:
    """A specified angle: ``value`` in ``unit`` (``deg``, ``grad``, ``rad``, ``turn``)."""

    value: float
    unit: str

    def __repr__(self) -> str:
        return f"Angle({self.value}, {self.unit!r})"


@dataclass(frozen=True, slots=True)
class Time:
    """A specified time: ``value`` in ``unit`` (``s`` or ``ms``)."""

    value: float
    unit: str

    def __repr__(self) -> str:
        return f"Time({self.value}, {self.unit!r})"


@dataclass(frozen=True, slots=True)
class CubicBezier:
    """A ``cubic-bezier(x1, y1, x2, y2)`` easing function.

    ``x1`` and ``x2`` are in ``[0, 1]`` (the parser clamps a math
    function's result, as browsers do); the y values are unrestricted.
    """

    x1: float
    y1: float
    x2: float
    y2: float

    def __repr__(self) -> str:
        return f"CubicBezier({self.x1}, {self.y1}, {self.x2}, {self.y2})"


@dataclass(frozen=True, slots=True)
class Steps:
    """A ``steps(count, position)`` easing function.

    ``position`` is one of ``jump-start``, ``jump-end``, ``jump-none``,
    ``jump-both``, ``start`` or ``end``, as written. ``end`` and
    ``jump-end`` are the same, so ``jump-end`` is stored as ``end`` (the
    spec's serialization omits both).
    """

    count: int
    position: str

    def __repr__(self) -> str:
        return f"Steps({self.count}, {self.position!r})"


@dataclass(frozen=True, slots=True)
class LinearEasing:
    """A ``linear()`` easing function.

    ``points`` holds ``(output, input)`` control points: ``input`` is a
    percentage as a number (``50%`` is ``50.0``) or ``None`` when the
    argument supplied no percentage, which serialization preserves. An
    argument with two percentages becomes two control points.
    """

    points: tuple

    def __repr__(self) -> str:
        return f"LinearEasing({self.points!r})"


@dataclass(frozen=True, slots=True)
class TransformFunction:
    """One ``<transform-function>``: its lowercase ``name`` and its
    ``arguments`` in grammar order.

    Arguments keep their specified types (``float`` numbers, :class:`Length`,
    :class:`Percentage`, :class:`Angle`, :class:`Calc`, or the keyword
    ``"none"`` for ``perspective(none)``). The computed form resolves relative
    lengths to pixels and angles to degrees, but keeps each function as
    written; folding a list into one matrix needs the reference box and is a
    layout step this engine does not have.
    """

    name: str
    arguments: tuple

    def __repr__(self) -> str:
        return f"TransformFunction({self.name!r}, {self.arguments!r})"


@dataclass(frozen=True, slots=True)
class URL:
    """A CSS ``url()`` resource reference; ``value`` is the URL string as written.

    ``base`` is the URL of the style sheet the reference was declared in,
    when that sheet had one (``parse_stylesheet`` sets it from the sheet's
    base URL), so a consumer can resolve ``value`` against the right base:
    CSS Values 4 resolves a ``url()`` against its style sheet, not the
    document. It is ``None`` for an inline ``style`` attribute, a
    presentational hint, a value produced by ``var()`` substitution and a
    sheet without a URL; resolve those against the document's base URL.
    Serialization always writes ``value``.
    """

    value: str
    base: str | None = None

    def __repr__(self) -> str:
        if self.base is None:
            return f"URL({self.value!r})"
        return f"URL({self.value!r}, base={self.base!r})"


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

    def __repr__(self) -> str:
        return f"Position({self.x!r}, {self.y!r})"


@dataclass(frozen=True, slots=True)
class ColorStop:
    """One gradient color stop: ``color`` and 0, 1 or 2 ``positions``."""

    color: Color | str
    positions: tuple = ()

    def __repr__(self) -> str:
        return f"ColorStop({self.color!r}, {self.positions!r})"


@dataclass(frozen=True, slots=True)
class ColorHint:
    """A gradient transition hint between two stops: its ``position``."""

    position: object

    def __repr__(self) -> str:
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


@dataclass(frozen=True, slots=True)
class Flex:
    """A non-negative ``<flex>`` value (``fr`` unit)."""

    value: float

    def __repr__(self) -> str:
        return f"Flex({self.value})"


@dataclass(frozen=True, slots=True)
class TrackMinMax:
    """A ``minmax(min, max)`` track sizing function."""

    min: object
    max: object

    def __repr__(self) -> str:
        return f"TrackMinMax({self.min!r}, {self.max!r})"


@dataclass(frozen=True, slots=True)
class TrackFitContent:
    """A ``fit-content(<length-percentage [0,∞]>)`` track sizing function."""

    limit: object

    def __repr__(self) -> str:
        return f"TrackFitContent({self.limit!r})"


@dataclass(frozen=True, slots=True)
class TrackRepeat:
    """A ``repeat(count, tracks)`` entry in a track list or subgrid name list.

    ``count`` is an ``int`` (>= 1), a :class:`Calc` (integer math function),
    ``"auto-fill"``, or ``"auto-fit"``. ``tracks`` is a :class:`GridTrackList`
    for track/fixed/auto-repeats, or a ``tuple[tuple[str, ...], ...]`` for a
    subgrid ``<name-repeat>``.
    """

    count: object
    tracks: object

    def __repr__(self) -> str:
        return f"TrackRepeat({self.count!r}, {self.tracks!r})"


@dataclass(frozen=True, slots=True)
class GridTrackList:
    """A standalone grid track list: alternating line-name tuples and tracks.

    ``len(line_names) == len(tracks) + 1`` with ``len(tracks) >= 1``.
    """

    line_names: tuple
    tracks: tuple

    def __repr__(self) -> str:
        return f"GridTrackList({self.line_names!r}, {self.tracks!r})"


@dataclass(frozen=True, slots=True)
class GridSubgrid:
    """A ``subgrid <line-name-list>?`` value.

    Each item in ``line_names`` is either a ``tuple[str, ...]`` (possibly empty
    ``()``) or a :class:`TrackRepeat` holding line-name tuples.
    """

    line_names: tuple = ()

    def __repr__(self) -> str:
        return f"GridSubgrid({self.line_names!r})"


@dataclass(frozen=True, slots=True)
class GridLine:
    """A non-``auto`` ``<grid-line>`` placement value."""

    span: bool
    integer: object
    ident: str | None

    def __repr__(self) -> str:
        return f"GridLine({self.span!r}, {self.integer!r}, {self.ident!r})"


@dataclass(frozen=True, slots=True)
class FilterFunction:
    """One ``<filter-function>``: its lowercase ``name`` and ``arguments``."""

    name: str
    arguments: tuple

    def __repr__(self) -> str:
        return f"FilterFunction({self.name!r}, {self.arguments!r})"


@dataclass(frozen=True, slots=True)
class CounterValue:
    """A ``counter(<counter-name>, <counter-style>?)`` item in ``content``."""

    name: str
    style: str = "decimal"

    def __repr__(self) -> str:
        return f"CounterValue({self.name!r}, {self.style!r})"


@dataclass(frozen=True, slots=True)
class CountersValue:
    """A ``counters(<counter-name>, <string>, <counter-style>?)`` item."""

    name: str
    separator: str
    style: str = "decimal"

    def __repr__(self) -> str:
        return f"CountersValue({self.name!r}, {self.separator!r}, {self.style!r})"


@dataclass(frozen=True, slots=True)
class ContentWithAlt:
    """A ``content`` list or replacement paired with ``/ <alt-text>``."""

    items: tuple
    alt: tuple

    def __repr__(self) -> str:
        return f"ContentWithAlt({self.items!r}, {self.alt!r})"


@dataclass(frozen=True, slots=True)
class MarkerString:
    """A ``<string>`` value for ``list-style-type`` (distinct from counter-style idents)."""

    value: str

    def __repr__(self) -> str:
        return f"MarkerString({self.value!r})"


@dataclass(frozen=True, slots=True)
class FontSrcUrl:
    """One ``url()`` entry in a ``@font-face`` ``src`` descriptor."""

    url: URL
    format: str | None = None
    tech: tuple[str, ...] = ()

    def __repr__(self) -> str:
        return f"FontSrcUrl({self.url!r}, {self.format!r}, {self.tech!r})"


@dataclass(frozen=True, slots=True)
class FontSrcLocal:
    """One ``local()`` entry in a ``@font-face`` ``src`` descriptor."""

    name: str

    def __repr__(self) -> str:
        return f"FontSrcLocal({self.name!r})"


@dataclass(frozen=True, slots=True)
class FontStyleRange:
    """An oblique angle or angle range (in degrees) for ``@font-face`` ``font-style``."""

    start: float
    end: float

    def __repr__(self) -> str:
        return f"FontStyleRange({self.start}, {self.end})"


@dataclass(frozen=True, slots=True)
class FontDescriptorRange:
    """A two-value range for ``@font-face`` ``font-weight`` or ``font-width``."""

    start: float | Percentage
    end: float | Percentage

    def __repr__(self) -> str:
        return f"FontDescriptorRange({self.start!r}, {self.end!r})"


@dataclass(frozen=True, slots=True)
class OverflowClipMargin:
    """``overflow-clip-margin``: ``<visual-box>`` paired with a non-negative length."""

    box: str
    length: Length | float | Calc

    def __repr__(self) -> str:
        return f"OverflowClipMargin({self.box!r}, {self.length!r})"


@dataclass(frozen=True, slots=True)
class ScrollSnapType:
    """Non-``none`` ``scroll-snap-type``: axis keyword and strictness."""

    axis: str
    strictness: str = "proximity"

    def __repr__(self) -> str:
        return f"ScrollSnapType({self.axis!r}, {self.strictness!r})"


@dataclass(frozen=True, slots=True)
class ScrollSnapAlign:
    """``scroll-snap-align``: block and inline alignment keywords."""

    block: str
    inline: str

    def __repr__(self) -> str:
        return f"ScrollSnapAlign({self.block!r}, {self.inline!r})"


@dataclass(frozen=True, slots=True)
class ScrollbarColor:
    """Non-``auto`` ``scrollbar-color``: thumb and track colors."""

    thumb: Any
    track: Any

    def __repr__(self) -> str:
        return f"ScrollbarColor({self.thumb!r}, {self.track!r})"


@dataclass(frozen=True, slots=True)
class InsetShape:
    """``inset(...)`` basic shape (CSS Shapes 1)."""

    top: Any
    right: Any
    bottom: Any
    left: Any
    radii: tuple | None = None

    def __repr__(self) -> str:
        return (
            f"InsetShape({self.top!r}, {self.right!r}, {self.bottom!r},"
            f" {self.left!r}, {self.radii!r})"
        )


@dataclass(frozen=True, slots=True)
class RectShape:
    """Specified ``rect(...)`` basic shape (computes to :class:`InsetShape`)."""

    top: Any
    right: Any
    bottom: Any
    left: Any
    radii: tuple | None = None

    def __repr__(self) -> str:
        return (
            f"RectShape({self.top!r}, {self.right!r}, {self.bottom!r},"
            f" {self.left!r}, {self.radii!r})"
        )


@dataclass(frozen=True, slots=True)
class XywhShape:
    """Specified ``xywh(...)`` basic shape (computes to :class:`InsetShape`)."""

    x: Any
    y: Any
    width: Any
    height: Any
    radii: tuple | None = None

    def __repr__(self) -> str:
        return (
            f"XywhShape({self.x!r}, {self.y!r}, {self.width!r},"
            f" {self.height!r}, {self.radii!r})"
        )


@dataclass(frozen=True, slots=True)
class CircleShape:
    """``circle(...)`` basic shape (CSS Shapes 1)."""

    radius: Any
    position: Position

    def __repr__(self) -> str:
        return f"CircleShape({self.radius!r}, {self.position!r})"


@dataclass(frozen=True, slots=True)
class EllipseShape:
    """``ellipse(...)`` basic shape (CSS Shapes 1)."""

    rx: Any
    ry: Any
    position: Position

    def __repr__(self) -> str:
        return f"EllipseShape({self.rx!r}, {self.ry!r}, {self.position!r})"


@dataclass(frozen=True, slots=True)
class PolygonShape:
    """``polygon(...)`` basic shape (CSS Shapes 1)."""

    fill_rule: str
    points: tuple[tuple[Any, Any], ...]

    def __repr__(self) -> str:
        return f"PolygonShape({self.fill_rule!r}, {self.points!r})"


@dataclass(frozen=True, slots=True)
class PathShape:
    """``path(...)`` basic shape (CSS Shapes 1/2)."""

    fill_rule: str
    path: str

    def __repr__(self) -> str:
        return f"PathShape({self.fill_rule!r}, {self.path!r})"


@dataclass(frozen=True, slots=True)
class BasicShapeBox:
    """A ``<basic-shape>`` paired with a reference box keyword."""

    shape: Any
    box: str

    def __repr__(self) -> str:
        return f"BasicShapeBox({self.shape!r}, {self.box!r})"


# Length units. Conversion factors are applied by the cascade; this table is
# only the set of units the value syntax accepts.
ABSOLUTE_LENGTH_UNITS = frozenset({"px", "cm", "mm", "q", "in", "pt", "pc"})
FONT_RELATIVE_LENGTH_UNITS = frozenset(
    {"em", "rem", "ex", "rex", "cap", "rcap", "ch", "rch", "ic", "ric", "lh", "rlh"}
)
# The viewport units, with their small (``s``), large (``l``) and dynamic
# (``d``) forms (CSS Values 4).
VIEWPORT_LENGTH_UNITS = frozenset(
    size + unit
    for size in ("", "s", "l", "d")
    for unit in ("vw", "vh", "vi", "vb", "vmin", "vmax")
)
CONTAINER_LENGTH_UNITS = frozenset({"cqw", "cqh", "cqi", "cqb", "cqmin", "cqmax"})
LENGTH_UNITS = (
    ABSOLUTE_LENGTH_UNITS
    | FONT_RELATIVE_LENGTH_UNITS
    | VIEWPORT_LENGTH_UNITS
    | CONTAINER_LENGTH_UNITS
)
ANGLE_UNITS = frozenset({"deg", "grad", "rad", "turn"})
TIME_UNITS = frozenset({"s", "ms"})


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


def parse_number(component_values: Sequence[Any]) -> float | Calc | None:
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


def parse_length(
    component_values: Sequence[Any], *, quirks: bool = False
) -> Length | Calc | None:
    """Parse a ``<length>``; unitless zero is a length. Return ``Length``,
    a :class:`Calc` math function, or ``None``.

    With ``quirks=True``, any unitless number token parses as ``px`` (CSS
    Values 4 §C); math functions stay strict.
    """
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
    if isinstance(token, _tokens.NumberToken) and (quirks or token.value == 0):
        return Length(float(token.value), "px")
    return None


def parse_length_percentage(
    component_values: Sequence[Any], *, quirks: bool = False
) -> Length | Percentage | Calc | None:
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
    return parse_length(values_, quirks=quirks)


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

# The CSS Color 4 system colors, light and dark. There is no theme or OS
# palette support. The light values are our choice, matching common browser
# defaults; the dark ones are Chrome 158's on Linux (docs/modules/css.md,
# "Dark system colors"). The deprecated ThreeDFace is included because the
# user-agent stylesheet uses it (fieldset borders).
SYSTEM_COLORS = {
    "canvas": SystemColor(255, 255, 255, dark=Color(18, 18, 18)),
    "canvastext": SystemColor(0, 0, 0, dark=Color(255, 255, 255)),
    "linktext": SystemColor(0, 0, 238, dark=Color(158, 158, 255)),
    "visitedtext": SystemColor(85, 26, 139, dark=Color(208, 173, 240)),
    "activetext": SystemColor(238, 0, 0, dark=Color(255, 0, 0)),
    "buttonface": SystemColor(240, 240, 240, dark=Color(107, 107, 107)),
    "buttontext": SystemColor(0, 0, 0, dark=Color(255, 255, 255)),
    "buttonborder": SystemColor(118, 118, 118, dark=Color(255, 255, 255)),
    "field": SystemColor(255, 255, 255, dark=Color(59, 59, 59)),
    "fieldtext": SystemColor(0, 0, 0, dark=Color(255, 255, 255)),
    "graytext": SystemColor(118, 118, 118, dark=Color(128, 128, 128)),
    "highlight": SystemColor(0, 120, 215, dark=Color(0, 65, 198, 0.8)),
    "highlighttext": SystemColor(255, 255, 255, dark=Color(255, 255, 255)),
    "mark": SystemColor(255, 255, 0, dark=Color(255, 255, 0)),
    "marktext": SystemColor(0, 0, 0, dark=Color(0, 0, 0)),
    "selecteditem": SystemColor(0, 120, 215, dark=Color(153, 200, 255)),
    "selecteditemtext": SystemColor(255, 255, 255, dark=Color(59, 59, 59)),
    "accentcolor": SystemColor(0, 120, 215, dark=Color(0, 117, 255)),
    "accentcolortext": SystemColor(255, 255, 255, dark=Color(255, 255, 255)),
    "threedface": SystemColor(240, 240, 240, dark=Color(107, 107, 107)),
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
    """Parse an ``rgb()`` channel (number, percentage or math function),
    clamped to 0-255."""
    if isinstance(token, _tokens.NumberToken):
        return _clamp(float(token.value), 0.0, 255.0)
    if isinstance(token, _tokens.PercentageToken):
        return _clamp(float(token.value) * 255.0 / 100.0, 0.0, 255.0)
    if isinstance(token, _parser.Function):
        return _math_value(token, 255.0, 0.0, 255.0)
    return None


def _is_none(token):
    return isinstance(token, _tokens.IdentToken) and _ascii_lower(token.value) == "none"


# A channel token that is not a number, percentage, hue, math function or
# ``none``, as opposed to ``none`` itself, which is a valid missing component.
_INVALID = object()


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
            alpha = _alpha_value(components[3])
            if alpha is None:
                return None
    else:
        parsed = _modern_arguments(arguments)
        if parsed is None:
            return None
        channels, alpha_token = parsed
        alpha = 1.0 if alpha_token is None else _alpha_value(alpha_token)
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
        hue = _hue_channel(hue_token)
        if hue is None or hue is _INVALID:
            return None
        saturation = float(saturation_token.value)
        lightness = float(lightness_token.value)
        alpha = 1.0
        if len(components) == 4:
            alpha = _alpha_value(components[3])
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
            hue = _hue_channel(hue_token)
        if hue is None or hue is _INVALID:
            return None
        saturation = _hsl_component(saturation_token)
        lightness = _hsl_component(lightness_token)
        if saturation is None or lightness is None:
            return None
        alpha = 1.0 if alpha_token is None else _alpha_value(alpha_token)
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
    """Parse a modern HSL saturation/lightness: number, percentage, math
    function, or none (read as zero, as before)."""
    if _is_none(token):
        return 0.0
    if isinstance(token, _tokens.NumberToken):
        return float(token.value)
    if isinstance(token, _tokens.PercentageToken):
        return float(token.value)
    if isinstance(token, _parser.Function):
        return _math_value(token, 100.0)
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


def _parse_quirky_hex(token):
    """CSS Color 4 §B: parse a hashless hex color token, or return ``None``."""
    if isinstance(token, _tokens.IdentToken):
        text = token.value
        if len(text) not in (3, 6):
            return None
        return _parse_hex(text)
    if isinstance(token, _tokens.NumberToken):
        if not token.is_integer or token.value < 0:
            return None
        text = str(int(token.value))
    elif isinstance(token, _tokens.DimensionToken):
        if not token.is_integer or token.value < 0:
            return None
        text = str(int(token.value)) + token.unit
    else:
        return None
    if len(text) > 6:
        return None
    return _parse_hex(text.zfill(6))


MAX_COLOR_FUNCTION_DEPTH = 32


def parse_color(
    component_values: Sequence[Any],
    _depth: int = 0,
    *,
    quirks: bool = False,
) -> Color | ColorFunction | ColorMix | LightDark | str | None:
    """Parse a ``<color>``; return ``Color``, ``ColorFunction``, ``ColorMix``,
    ``LightDark``, ``"currentcolor"`` or ``None``.

    ``currentcolor`` is returned as the keyword string because it depends on
    the element's computed ``color``; the cascade resolves it. Nested color
    functions (``color-mix()`` arguments) are capped at
    ``MAX_COLOR_FUNCTION_DEPTH`` levels so a hostile sheet cannot exhaust the
    Python stack. With ``quirks=True`` and ``_depth == 0``, hashless hex
    colors (CSS Color 4 §B) are accepted.
    """
    if component_values is None or _depth > MAX_COLOR_FUNCTION_DEPTH:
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
        if found is not None:
            return found
        if quirks and _depth == 0:
            return _parse_quirky_hex(item)
        return None
    if isinstance(item, _tokens.HashToken):
        return _parse_hex(item.value)
    if (
        quirks
        and _depth == 0
        and isinstance(item, (_tokens.NumberToken, _tokens.DimensionToken))
    ):
        return _parse_quirky_hex(item)
    if isinstance(item, _parser.Function):
        name = _ascii_lower(item.name)
        if name in _RELATIVE_FUNCTIONS:
            arguments = _significant(item.arguments)
            if arguments and _keyword(arguments[0]) == "from":
                function_name = _RELATIVE_FUNCTIONS[name]
                return _parse_relative(function_name, arguments[1:], _depth)
        if name == "contrast-color":
            origin = parse_color(item.arguments, _depth + 1)
            if origin is None:
                return None
            return RelativeColor("contrast-color", None, origin)
        if name in ("rgb", "rgba"):
            return _parse_rgb(item)
        if name in ("hsl", "hsla"):
            return _parse_hsl(item)
        if name == "hwb":
            return _parse_hwb(item)
        if name in ("lab", "lch", "oklab", "oklch"):
            return _parse_lab_like(item, name)
        if name == "color":
            return _parse_color_function(item)
        if name == "color-mix":
            return _parse_color_mix(item, _depth)
        if name == "light-dark":
            return _parse_light_dark(item, _depth)
    return None


def _parse_light_dark(function, depth):
    """``light-dark(<color>, <color>)``; nesting counts against the depth cap."""
    arguments = []
    current = []
    for token in function.arguments:
        if getattr(token, "type", None) == "comma":
            arguments.append(current)
            current = []
        else:
            current.append(token)
    arguments.append(current)
    if len(arguments) != 2:
        return None
    light = parse_color(arguments[0], depth + 1)
    dark = parse_color(arguments[1], depth + 1)
    if light is None or dark is None:
        return None
    return LightDark(light, dark)


# -- Relative colors (CSS Color 5 section 4) ------------------------------------

_RELATIVE_FUNCTIONS = {
    "rgb": "rgb",
    "rgba": "rgb",
    "hsl": "hsl",
    "hsla": "hsl",
    "hwb": "hwb",
    "lab": "lab",
    "lch": "lch",
    "oklab": "oklab",
    "oklch": "oklch",
    "color": "color",
}

# function -> its channels as (keyword, percentage reference, minimum,
# maximum); a reference of None marks a <hue>. The keyword's value is the
# origin channel on the same scale. Unlike an absolute rgb(), a relative one is
# not clamped to its gamut.
_RELATIVE_CHANNELS = {
    "rgb": (
        ("r", 255.0, None, None),
        ("g", 255.0, None, None),
        ("b", 255.0, None, None),
    ),
    "hsl": (
        ("h", None, None, None),
        ("s", 100.0, 0.0, None),
        ("l", 100.0, None, None),
    ),
    "hwb": (
        ("h", None, None, None),
        ("w", 100.0, None, None),
        ("b", 100.0, None, None),
    ),
    "lab": (
        ("l", 100.0, 0.0, 100.0),
        ("a", 125.0, None, None),
        ("b", 125.0, None, None),
    ),
    "lch": (
        ("l", 100.0, 0.0, 100.0),
        ("c", 150.0, 0.0, None),
        ("h", None, None, None),
    ),
    "oklab": (
        ("l", 1.0, 0.0, 1.0),
        ("a", 0.4, None, None),
        ("b", 0.4, None, None),
    ),
    "oklch": (
        ("l", 1.0, 0.0, 1.0),
        ("c", 0.4, 0.0, None),
        ("h", None, None, None),
    ),
    "color": (
        ("r", 1.0, None, None),
        ("g", 1.0, None, None),
        ("b", 1.0, None, None),
    ),
}
_XYZ_CHANNELS = (
    ("x", 1.0, None, None),
    ("y", 1.0, None, None),
    ("z", 1.0, None, None),
)
_ALPHA_CHANNEL = ("alpha", 1.0, 0.0, 1.0)


def _relative_channels(function, space):
    if space is not None and space.startswith("xyz"):
        return _XYZ_CHANNELS
    return _RELATIVE_CHANNELS[function]


def _parse_relative(function, tokens, depth):
    """``<function>(from <color> ...)`` after the ``from``."""
    if not tokens:
        return None
    origin = parse_color([tokens[0]], depth + 1)
    if origin is None:
        return None
    rest = tokens[1:]
    space = None
    if function == "color":
        if not rest or _keyword(rest[0]) not in _COLOR_FUNCTION_SPACES_IMPLEMENTED:
            return None
        space = _keyword(rest[0])
        if space == "xyz":
            space = "xyz-d65"
        rest = rest[1:]
    alpha_token = None
    if len(rest) == 5:
        separator = rest[3]
        if not (isinstance(separator, _tokens.DelimToken) and separator.value == "/"):
            return None
        alpha_token = rest[4]
        rest = rest[:3]
    if len(rest) != 3:
        return None
    specs = _relative_channels(function, space)
    names = {spec[0] for spec in specs} | {"alpha"}
    channels = [
        _relative_entry(token, names, hue=spec[1] is None)
        for token, spec in zip(rest, specs, strict=True)
    ]
    alpha = None
    if alpha_token is not None:
        alpha = _relative_entry(alpha_token, names, hue=False)
        if alpha is None:
            return None
    if any(entry is None for entry in channels):
        return None
    return RelativeColor(function, space, origin, tuple(channels), alpha)


def _relative_entry(token, names, *, hue):
    """One specified channel of a relative color, or ``None``."""
    if isinstance(token, _tokens.IdentToken):
        name = _ascii_lower(token.value)
        return name if name == "none" or name in names else None
    if isinstance(token, _tokens.NumberToken):
        return float(token.value)
    if isinstance(token, _tokens.PercentageToken):
        return None if hue else Percentage(float(token.value))
    if isinstance(token, _tokens.DimensionToken):
        unit = _ascii_lower(token.unit)
        return Angle(float(token.value), unit) if hue and unit in ANGLE_UNITS else None
    if isinstance(token, _parser.Function):
        from . import _calc

        bound = _calc.bind_channels(token, names)
        contexts = (_calc.ANGLE, _calc.NUMBER) if hue else (_calc.NUMBER_OR_PERCENTAGE,)
        for context in contexts:
            calc = _calc.parse(bound, context, constant=True)
            if calc is not None:
                return calc
    return None


def _relative_value(entry, origin, reference, minimum, maximum):
    """Evaluate one channel against the origin's ``{keyword: value}``."""
    if isinstance(entry, str):
        # A keyword alone carries a missing component forward.
        if entry == "none" or origin[entry] is None:
            return None
        value = origin[entry]
    elif isinstance(entry, float):
        value = entry
    elif isinstance(entry, Percentage):
        value = entry.value * reference / 100.0
    elif isinstance(entry, Angle):
        value = angle_to_degrees(entry)
    else:
        from . import _calc

        # In a math function a missing component is zero.
        known = {name: item or 0.0 for name, item in origin.items()}
        value = _calc.numeric_value(entry, known)
        if _calc.result_category(entry) == "percentage":
            value = value * reference / 100.0
    if minimum is not None and value < minimum:
        value = minimum
    if maximum is not None and value > maximum:
        value = maximum
    return max(-sys.float_info.max, min(value, sys.float_info.max))


def _contrast_color(color):
    """Black or white, whichever contrasts more (WCAG 2.1), white on a tie."""
    channels, _alpha = _channels_in_space(color, "srgb-linear")
    red, green, blue = (min(max(item or 0.0, 0.0), 1.0) for item in channels)
    luminance = 0.2126 * red + 0.7152 * green + 0.0722 * blue
    if 1.05 / (luminance + 0.05) >= (luminance + 0.05) / 0.05:
        return Color(255, 255, 255)
    return Color(0, 0, 0)


def _resolve_relative(color, origin):
    """The computed color of a :class:`RelativeColor` with a resolved origin."""
    if color.function == "contrast-color":
        return _contrast_color(origin)
    function = color.function
    target = "srgb" if function == "rgb" else color.space or function
    specs = _relative_channels(function, color.space)
    channels, origin_alpha = _channels_in_space(origin, target)
    scale = 255.0 if function == "rgb" else 1.0
    known = {
        spec[0]: None if item is None else item * scale
        for spec, item in zip(specs, channels, strict=True)
    }
    known["alpha"] = origin_alpha
    hue = known.get("h")
    if hue is not None and 360.0 - hue < 1e-6:
        # Rounding noise of a hue of zero.
        known["h"] = 0.0
    result = [
        _relative_value(entry, known, *spec[1:])
        for entry, spec in zip(color.channels, specs, strict=True)
    ]
    if color.alpha is None:
        alpha = origin_alpha
    else:
        alpha = _relative_value(color.alpha, known, *_ALPHA_CHANNEL[1:])
    if function == "rgb":
        channels = tuple(None if item is None else item / 255.0 for item in result)
        return ColorFunction("srgb", channels, alpha)
    # A missing component keeps hsl() and hwb() in their own space.
    if function in ("hsl", "hwb") and None not in (*result, alpha):
        convert = _hsl_to_srgb if function == "hsl" else _hwb_to_srgb
        return ColorFunction("srgb", convert(*map(_convertible, result)), alpha)
    if function in ("lch", "oklch") and result[2] is not None:
        result[2] %= 360.0
    return ColorFunction(target, tuple(result), alpha)


# -- CSS Color 4 and 5: modern colors and color-mix() (road map step 9c) --------
#
# A non-legacy color is kept in its own space as a ColorFunction. only the
# legacy sRGB forms (named colors, hex, rgb(), hsl() and hwb()) convert to
# Color; `color(srgb ...)` stays a ColorFunction, as its serialization differs.
# The conversions are the CSS Color 4 sample code (section 19), rewritten with
# the standard library. No gamut mapping happens here: out-of-gamut values are
# kept, as the spec requires for computed values and interpolation.

# color()'s predefined spaces (CSS Color 4 section 10). Custom @color-profile
# spaces (`color(--foo ...)`) are not supported and are listed as a gap.
_COLOR_FUNCTION_SPACES = frozenset(
    {
        "srgb",
        "srgb-linear",
        "display-p3",
        "display-p3-linear",
        "a98-rgb",
        "prophoto-rgb",
        "rec2020",
        "xyz",
        "xyz-d50",
        "xyz-d65",
        "rec2100-pq",
        "rec2100-hlg",
        "rec2100-linear",
    }
)
# CSS Color 4 section 10.1's predefined spaces. The rec2100 HDR spaces are
# listed in the current draft but need absolute luminance and headroom, which
# this engine has no model for; parse them as invalid and record the gap.
_COLOR_FUNCTION_SPACES_IMPLEMENTED = frozenset(
    {
        "srgb",
        "srgb-linear",
        "display-p3",
        "display-p3-linear",
        "a98-rgb",
        "prophoto-rgb",
        "rec2020",
        "xyz",
        "xyz-d50",
        "xyz-d65",
    }
)

_POLAR_SPACES = frozenset({"hsl", "hwb", "lch", "oklch"})
_RECTANGULAR_SPACES = frozenset(
    {
        "srgb",
        "srgb-linear",
        "display-p3",
        "display-p3-linear",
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
_HUE_INDEX = {"hsl": 0, "hwb": 0, "lch": 2, "oklch": 2}

# Analogous component categories (CSS Color 4 section 13.4).
_COMPONENT_CATEGORIES = {
    "srgb": ("red", "green", "blue"),
    "srgb-linear": ("red", "green", "blue"),
    "display-p3": ("red", "green", "blue"),
    "display-p3-linear": ("red", "green", "blue"),
    "a98-rgb": ("red", "green", "blue"),
    "prophoto-rgb": ("red", "green", "blue"),
    "rec2020": ("red", "green", "blue"),
    "xyz": ("red", "green", "blue"),
    "xyz-d50": ("red", "green", "blue"),
    "xyz-d65": ("red", "green", "blue"),
    "lab": ("lightness", "opponent-a", "opponent-b"),
    "lch": ("lightness", "colorful", "hue"),
    "oklab": ("lightness", "opponent-a", "opponent-b"),
    "oklch": ("lightness", "colorful", "hue"),
    "hsl": ("hue", "colorful", "lightness"),
    "hwb": ("hue", None, None),
}

_D50 = (0.3457 / 0.3585, 1.0, (1.0 - 0.3457 - 0.3585) / 0.3585)
_D65 = (0.3127 / 0.3290, 1.0, (1.0 - 0.3127 - 0.3290) / 0.3290)

_MATRICES = {
    "srgb_to_xyz": (
        (506752 / 1228815, 87881 / 245763, 12673 / 70218),
        (87098 / 409605, 175762 / 245763, 12673 / 175545),
        (7918 / 409605, 87881 / 737289, 1001167 / 1053270),
    ),
    "xyz_to_srgb": (
        (12831 / 3959, -329 / 214, -1974 / 3959),
        (-851781 / 878810, 1648619 / 878810, 36519 / 878810),
        (705 / 12673, -2585 / 12673, 705 / 667),
    ),
    "p3_to_xyz": (
        (608311 / 1250200, 189793 / 714400, 198249 / 1000160),
        (35783 / 156275, 247089 / 357200, 198249 / 2500400),
        (0.0, 32229 / 714400, 5220557 / 5000800),
    ),
    "xyz_to_p3": (
        (446124 / 178915, -333277 / 357830, -72051 / 178915),
        (-14852 / 17905, 63121 / 35810, 423 / 17905),
        (11844 / 330415, -50337 / 660830, 316169 / 330415),
    ),
    "prophoto_to_xyz": (
        (0.7977666449006423, 0.13518129740053308, 0.0313477341283922),
        (0.2880748288194013, 0.711835234241873, 0.00008993693872564),
        (0.0, 0.0, 0.8251046025104602),
    ),
    "xyz_to_prophoto": (
        (1.3457868816471583, -0.25557208737979464, -0.05110186497554526),
        (-0.5446307051249019, 1.5082477428451468, 0.02052744743642139),
        (0.0, 0.0, 1.2119675456389452),
    ),
    "a98_to_xyz": (
        (573536 / 994567, 263643 / 1420810, 187206 / 994567),
        (591459 / 1989134, 6239551 / 9945670, 374412 / 4972835),
        (53769 / 1989134, 351524 / 4972835, 4929758 / 4972835),
    ),
    "xyz_to_a98": (
        (1829569 / 896150, -506331 / 896150, -308931 / 896150),
        (-851781 / 878810, 1648619 / 878810, 36519 / 878810),
        (16779 / 1248040, -147721 / 1248040, 1266979 / 1248040),
    ),
    "rec2020_to_xyz": (
        (63426534 / 99577255, 20160776 / 139408157, 47086771 / 278816314),
        (26158966 / 99577255, 472592308 / 697040785, 8267143 / 139408157),
        (0.0, 19567812 / 697040785, 295819943 / 278816314),
    ),
    "xyz_to_rec2020": (
        (30757411 / 17917100, -6372589 / 17917100, -4539589 / 17917100),
        (-19765991 / 29648200, 47925759 / 29648200, 467509 / 29648200),
        (792561 / 44930125, -1921689 / 44930125, 42328811 / 44930125),
    ),
    "d65_to_d50": (
        (1.0479297925449969, 0.022946870601609652, -0.05019226628920524),
        (0.02962780877005599, 0.9904344267538799, -0.017073799063418826),
        (-0.009243040646204504, 0.015055191490298152, 0.7518742814281371),
    ),
    "d50_to_d65": (
        (0.955473421488075, -0.02309845494876471, 0.06325924320057072),
        (-0.0283697093338637, 1.0099953980813041, 0.021041441191917323),
        (0.012314014864481998, -0.020507649298898964, 1.330365926242124),
    ),
    "xyz_to_lms": (
        (0.819022437996703, 0.3619062600528904, -0.1288737815209879),
        (0.0329836539323885, 0.9292868615863434, 0.0361446663506424),
        (0.0481771893596242, 0.2642395317527308, 0.6335478284694309),
    ),
    "lms_to_xyz": (
        (1.2268798758459243, -0.5578149944602171, 0.2813910456659647),
        (-0.0405757452148008, 1.112286803280317, -0.0717110580655164),
        (-0.0763729366746601, -0.4214933324022432, 1.5869240198367816),
    ),
    "lms_to_oklab": (
        (0.210454268309314, 0.7936177747023054, -0.0040720430116193),
        (1.9779985324311684, -2.4285922420485799, 0.450593709617411),
        (0.0259040424655478, 0.7827717124575296, -0.8086757549230774),
    ),
    "oklab_to_lms": (
        (1.0, 0.3963377773761749, 0.2158037573099136),
        (1.0, -0.1055613458156586, -0.0638541728258133),
        (1.0, -0.0894841775298119, -1.2914855480194092),
    ),
}


def _multiply(matrix, vector):
    return tuple(
        row[0] * vector[0] + row[1] * vector[1] + row[2] * vector[2] for row in matrix
    )


def _sign(value):
    return -1.0 if value < 0 else 1.0


def _lin_srgb(channels):
    result = []
    for value in channels:
        sign = _sign(value)
        absolute = abs(value)
        if absolute <= 0.04045:
            result.append(value / 12.92)
        else:
            result.append(sign * ((absolute + 0.055) / 1.055) ** 2.4)
    return tuple(result)


def _gam_srgb(channels):
    result = []
    for value in channels:
        sign = _sign(value)
        absolute = abs(value)
        if absolute > 0.0031308:
            result.append(sign * (1.055 * absolute ** (1 / 2.4) - 0.055))
        else:
            result.append(12.92 * value)
    return tuple(result)


def _lin_a98(channels):
    return tuple(_sign(v) * abs(v) ** (563 / 256) for v in channels)


def _gam_a98(channels):
    return tuple(_sign(v) * abs(v) ** (256 / 563) for v in channels)


def _lin_prophoto(channels):
    result = []
    for value in channels:
        absolute = abs(value)
        if absolute <= 16 / 512:
            result.append(value / 16)
        else:
            result.append(_sign(value) * absolute**1.8)
    return tuple(result)


def _gam_prophoto(channels):
    result = []
    for value in channels:
        absolute = abs(value)
        if absolute >= 1 / 512:
            result.append(_sign(value) * absolute ** (1 / 1.8))
        else:
            result.append(16 * value)
    return tuple(result)


def _lin_rec2020(channels):
    return tuple(_sign(v) * abs(v) ** 2.4 for v in channels)


def _gam_rec2020(channels):
    return tuple(_sign(v) * abs(v) ** (1 / 2.4) for v in channels)


def _xyz_to_lab(xyz):
    epsilon = 216 / 24389
    kappa = 24389 / 27
    scaled = [xyz[i] / _D50[i] for i in range(3)]
    f = [
        value ** (1 / 3) if value > epsilon else (kappa * value + 16) / 116
        for value in scaled
    ]
    return (116 * f[1] - 16, 500 * (f[0] - f[1]), 200 * (f[1] - f[2]))


def _lab_to_xyz(lab):
    kappa = 24389 / 27
    epsilon = 216 / 24389
    lightness = lab[0] / 116
    a = lab[1] / 500
    b = lab[2] / 200
    f1 = lightness + 16 / 116
    f0 = f1 + a
    f2 = f1 - b
    xyz = (
        f0**3 if f0**3 > epsilon else (lightness + a) * (116 / kappa),
        ((lab[0] + 16) / 116) ** 3 if lab[0] > kappa * epsilon else lab[0] / kappa,
        f2**3 if f2**3 > epsilon else (lightness - b) * (116 / kappa),
    )
    return tuple(xyz[i] * _D50[i] for i in range(3))


def _xyz_to_oklab(xyz):
    lms = _multiply(_MATRICES["xyz_to_lms"], xyz)
    return _multiply(_MATRICES["lms_to_oklab"], tuple(math.cbrt(v) for v in lms))


def _oklab_to_xyz(oklab):
    lms = _multiply(_MATRICES["oklab_to_lms"], oklab)
    return _multiply(_MATRICES["lms_to_xyz"], tuple(v**3 for v in lms))


def _hsl_to_srgb(hue, saturation, lightness):
    # CSS Color 4's sample code, working in 0-1 rather than 0-100.
    hue = (hue % 360.0) / 360.0
    saturation /= 100.0
    lightness /= 100.0

    def channel(n):
        k = (n + hue * 12.0) % 12.0
        amount = saturation * min(lightness, 1 - lightness)
        return lightness - amount * max(-1.0, min(k - 3.0, 9.0 - k, 1.0))

    return channel(0), channel(8), channel(4)


def _srgb_to_hsl(channels):
    red, green, blue = channels
    maximum = max(channels)
    minimum = min(channels)
    lightness = (maximum + minimum) / 2
    delta = maximum - minimum
    # A gray that went through XYZ differs between its channels only by the
    # rounding noise, and must stay achromatic (its hue is then missing).
    if delta < 1e-9:
        return (0.0, 0.0, lightness)
    # Out of gamut, a color can have the lightness of white or black and still
    # not be gray; CSS Color 4's sample code gives it no saturation.
    divisor = 1 - abs(2 * lightness - 1)
    saturation = delta / divisor if divisor else 0.0
    if maximum == red:
        hue = ((green - blue) / delta) % 6
    elif maximum == green:
        hue = (blue - red) / delta + 2
    else:
        hue = (red - green) / delta + 4
    if saturation < 0:
        # Out of gamut: the same color has a positive saturation on the
        # opposite hue (CSS Color 4's sample code).
        saturation = -saturation
        hue += 3
    return ((hue * 60.0) % 360.0, saturation, lightness)


def _hwb_to_srgb(hue, white, black):
    white /= 100.0
    black /= 100.0
    if white + black >= 1:
        gray = white / (white + black) if white + black else 0.0
        return gray, gray, gray
    return tuple(
        value * (1 - white - black) + white for value in _hsl_to_srgb(hue, 100, 50)
    )


def _srgb_to_hwb(channels):
    hue, _saturation, _lightness = _srgb_to_hsl(channels)
    white = min(channels)
    black = 1 - max(channels)
    return (hue, white, black)


def _to_xyz(channels, space):
    """Channels in ``space`` to CIE XYZ (D65, or D50 for lab and prophoto)."""
    if space == "srgb":
        return _multiply(_MATRICES["srgb_to_xyz"], _lin_srgb(channels))
    if space == "srgb-linear":
        return _multiply(_MATRICES["srgb_to_xyz"], channels)
    if space == "display-p3":
        return _multiply(_MATRICES["p3_to_xyz"], _lin_srgb(channels))
    if space == "display-p3-linear":
        return _multiply(_MATRICES["p3_to_xyz"], channels)
    if space == "a98-rgb":
        return _multiply(_MATRICES["a98_to_xyz"], _lin_a98(channels))
    if space == "prophoto-rgb":
        xyz = _multiply(_MATRICES["prophoto_to_xyz"], _lin_prophoto(channels))
        return _multiply(_MATRICES["d50_to_d65"], xyz)
    if space == "rec2020":
        return _multiply(_MATRICES["rec2020_to_xyz"], _lin_rec2020(channels))
    if space in ("xyz", "xyz-d65"):
        return tuple(channels)
    if space == "xyz-d50":
        return _multiply(_MATRICES["d50_to_d65"], channels)
    if space == "lab":
        return _multiply(_MATRICES["d50_to_d65"], _lab_to_xyz(channels))
    if space == "lch":
        lab = (
            channels[0],
            channels[1] * math.cos(math.radians(channels[2])),
            channels[1] * math.sin(math.radians(channels[2])),
        )
        return _multiply(_MATRICES["d50_to_d65"], _lab_to_xyz(lab))
    if space == "oklab":
        return _oklab_to_xyz(channels)
    if space == "oklch":
        oklab = (
            channels[0],
            channels[1] * math.cos(math.radians(channels[2])),
            channels[1] * math.sin(math.radians(channels[2])),
        )
        return _oklab_to_xyz(oklab)
    if space == "hsl":
        return _to_xyz(_hsl_to_srgb(*channels), "srgb")
    if space == "hwb":
        return _to_xyz(_hwb_to_srgb(*channels), "srgb")
    raise AssertionError(f"unknown color space {space!r}")


def _from_xyz(xyz, space):
    """CIE XYZ (D65 / D50 as above) to channels in ``space``."""
    if space == "srgb":
        return _gam_srgb(_multiply(_MATRICES["xyz_to_srgb"], xyz))
    if space == "srgb-linear":
        return _multiply(_MATRICES["xyz_to_srgb"], xyz)
    if space == "display-p3":
        return _gam_srgb(_multiply(_MATRICES["xyz_to_p3"], xyz))
    if space == "display-p3-linear":
        return _multiply(_MATRICES["xyz_to_p3"], xyz)
    if space == "a98-rgb":
        return _gam_a98(_multiply(_MATRICES["xyz_to_a98"], xyz))
    if space == "prophoto-rgb":
        xyz = _multiply(_MATRICES["d65_to_d50"], xyz)
        return _gam_prophoto(_multiply(_MATRICES["xyz_to_prophoto"], xyz))
    if space == "rec2020":
        return _gam_rec2020(_multiply(_MATRICES["xyz_to_rec2020"], xyz))
    if space in ("xyz", "xyz-d65"):
        return tuple(xyz)
    if space == "xyz-d50":
        return _multiply(_MATRICES["d65_to_d50"], xyz)
    if space == "lab":
        return _xyz_to_lab(_multiply(_MATRICES["d65_to_d50"], xyz))
    if space == "lch":
        lightness, a, b = _xyz_to_lab(_multiply(_MATRICES["d65_to_d50"], xyz))
        chroma = math.hypot(a, b)
        hue = math.degrees(math.atan2(b, a)) % 360.0
        if chroma <= 0.0015:
            return (lightness, 0.0 if 0 < chroma else chroma, None)
        return (lightness, chroma, hue)
    if space == "oklab":
        return _xyz_to_oklab(xyz)
    if space == "oklch":
        lightness, a, b = _xyz_to_oklab(xyz)
        chroma = math.hypot(a, b)
        hue = math.degrees(math.atan2(b, a)) % 360.0
        if chroma <= 0.000004:
            return (lightness, 0.0 if 0 < chroma else chroma, None)
        return (lightness, chroma, hue)
    if space == "hsl":
        hue, saturation, lightness = _srgb_to_hsl(
            _gam_srgb(_multiply(_MATRICES["xyz_to_srgb"], xyz))
        )
        if saturation <= 0.001:
            return (
                None,
                0.0 if saturation > 0 else saturation * 100.0,
                lightness * 100.0,
            )
        return (hue, saturation * 100.0, lightness * 100.0)
    if space == "hwb":
        hue, white, black = _srgb_to_hwb(
            _gam_srgb(_multiply(_MATRICES["xyz_to_srgb"], xyz))
        )
        white *= 100.0
        black *= 100.0
        if white + black >= 99.999:
            hue = None
            if white + black < 100:
                black = 100.0 - white
        return (hue, white, black)
    raise AssertionError(f"unknown color space {space!r}")


def _convertible(channel):
    """``channel`` within a range that no conversion can overflow from."""
    return max(-1e12, min(channel, 1e12))


def _channels_in_space(color, space):
    """The channels of ``color`` in ``space``, with missing components.

    A color already in ``space`` keeps its channels and missing components as
    authored (a manually specified powerless component acts normally). A
    conversion replaces missing components with zero, converts, applies the
    spec's powerless-hue rule for polar destinations, and re-inserts the
    analogous missing components (§13.4).
    """
    if isinstance(color, Color):
        srgb = (color.r / 255.0, color.g / 255.0, color.b / 255.0)
        alpha = color.alpha
        if space == "srgb":
            return srgb, alpha
        channels = _from_xyz(_to_xyz(srgb, "srgb"), space)
        return channels, alpha
    assert isinstance(color, ColorFunction)
    if color.space == space:
        return tuple(color.channels), color.alpha
    # A specified or relative channel has no upper bound.
    source = tuple(
        0.0 if item is None else _convertible(item) for item in color.channels
    )
    if color.space in ("lch", "oklch") and color.channels[2] is None:
        source = (source[0], source[1], 0.0)
    if color.space in ("hwb", "hsl") and color.channels[0] is None:
        source = (0.0, source[1], source[2])
    channels = _from_xyz(_to_xyz(source, color.space), space)
    channels = _carry_missing(color, space, channels)
    return channels, color.alpha


def _carry_missing(color, space, converted):
    """Re-insert analogous missing components after a conversion (§13.4)."""
    if isinstance(color, Color):
        return converted
    source_categories = _COMPONENT_CATEGORIES.get(color.space, ())
    target_categories = _COMPONENT_CATEGORIES.get(space, ())
    result = list(converted)
    for target_index, category in enumerate(target_categories):
        if category is None:
            continue
        for source_index, source_category in enumerate(source_categories):
            if source_category is not None and source_category == category:
                if color.channels[source_index] is None:
                    result[target_index] = None
                break
    # The components left after removing the individual analogs form one
    # analogous set: if all of them are missing, all target ones are missing.
    source_remaining = [
        (color.channels[index], category)
        for index, category in enumerate(source_categories)
        if category is None or category not in target_categories
    ]
    target_remaining = [
        index
        for index, category in enumerate(target_categories)
        if category is None or category not in source_categories
    ]
    if (
        any(category is not None for _value, category in source_remaining)
        and source_remaining
        and all(value is None for value, _category in source_remaining)
    ):
        for index in target_remaining:
            result[index] = None
    return tuple(result)


def color_channels(
    color: Color | ColorFunction, space: str
) -> tuple[tuple[float | None, ...], float | None]:
    """The three channels of ``color`` in ``space`` and its alpha, ``None``
    for a missing component, as interpolation takes them (CSS Color 4 §13)."""
    channels, alpha = _channels_in_space(color, space)
    return tuple(channels), alpha


def interpolate_colors(
    a: tuple[tuple[float | None, ...], float | None],
    b: tuple[tuple[float | None, ...], float | None],
    progress: float,
    space: str,
    hue: str = "shorter",
) -> tuple[tuple[float | None, ...], float | None]:
    """Premultiplied interpolation of two :func:`color_channels` results."""
    return _interpolate(a, b, progress, space, hue)


def convert_color(color: Color | ColorFunction, space: str) -> Color | ColorFunction:
    """Convert ``color`` (a :class:`Color` or :class:`ColorFunction`) to
    ``space``. Returns a :class:`ColorFunction` for non-legacy spaces and a
    :class:`Color` for the legacy sRGB forms when every component is present.
    """
    if space not in _RECTANGULAR_SPACES and space not in _POLAR_SPACES:
        raise ValueError(f"unknown color space {space!r}")
    channels, alpha = _channels_in_space(color, space)
    return _from_space(channels, alpha, space)


def _from_space(channels, alpha, space):
    if space == "srgb":
        if all(item is not None for item in channels):
            return Color(
                channels[0] * 255.0,
                channels[1] * 255.0,
                channels[2] * 255.0,
                alpha if alpha is not None else 1.0,
            )
        return ColorFunction("srgb", channels, alpha)
    if space == "hsl":
        if all(item is not None for item in channels) and alpha is not None:
            rgb = _hsl_to_srgb(*channels)
            return Color(*(item * 255.0 for item in rgb), alpha)
        return ColorFunction("hsl", channels, alpha)
    if space == "hwb":
        if all(item is not None for item in channels) and alpha is not None:
            rgb = _hwb_to_srgb(*channels)
            return Color(*(item * 255.0 for item in rgb), alpha)
        return ColorFunction("hwb", channels, alpha)
    return ColorFunction(space, channels, alpha)


def is_color(value: Any) -> bool:
    """Whether ``value`` is a color this engine understands."""
    return isinstance(value, (Color, *MODERN_COLOR_TYPES)) or (value == "currentcolor")


def _hue_interpolation(start, end, method):
    """The hue endpoints for one interpolation, per CSS Color 4 §13.6."""
    if method == "shorter":
        if end - start > 180:
            start += 360
        elif end - start < -180:
            end += 360
    elif method == "longer":
        if 0 < end - start < 180:
            start += 360
        elif -180 < end - start <= 0:
            end += 360
    elif method == "increasing" and end < start:
        end += 360
    elif method == "decreasing" and start < end:
        start += 360
    return start, end


def _normalize_mix(items):
    """Normalize color-mix() percentages and return ``(items, alpha_mult)``.

    Follows ``normalize mix percentages`` with forced normalization.
    """
    specified = [percent for _color, percent in items if percent is not None]
    specified_sum = min(sum(specified), 100.0) if specified else 0.0
    omitted = sum(1 for _color, percent in items if percent is None)
    share = (100.0 - specified_sum) / omitted if omitted else 0.0
    percentages = [share if percent is None else percent for _color, percent in items]
    total = sum(percentages)
    leftover = 100.0 - total if total < 100 else 0.0
    # color-mix() always sets the forced-normalization flag, so any non-zero
    # total scales to 100%; the leftover still comes from the unscaled sum, so
    # ``purple 30%, plum 30%`` mixes 50-50 at alpha 0.6.
    if total > 0:
        percentages = [percent * (100.0 / total) for percent in percentages]
    return percentages, 1.0 - leftover / 100.0


def _interpolate(a, b, progress, space, hue_method):
    """Premultiplied interpolation of two colors already in ``space``.

    ``a`` and ``b`` are ``(channels, alpha)`` pairs; the result is the same
    shape. Missing components are carried forward or taken from the other
    operand, and two missing components stay missing.
    """
    channels_a, alpha_a = a
    channels_b, alpha_b = b
    hue_index = _HUE_INDEX.get(space)
    channels_a = list(channels_a)
    channels_b = list(channels_b)
    for index in range(3):
        if channels_a[index] is None:
            channels_a[index] = channels_b[index]
        elif channels_b[index] is None:
            channels_b[index] = channels_a[index]
    if alpha_a is None:
        alpha_a = alpha_b
    elif alpha_b is None:
        alpha_b = alpha_a
    factor_a = 1.0 if alpha_a is None else alpha_a
    factor_b = 1.0 if alpha_b is None else alpha_b
    result = []
    for index in range(3):
        if channels_a[index] is None or channels_b[index] is None:
            result.append(None)
            continue
        if hue_index == index:
            start, end = _hue_interpolation(
                channels_a[index], channels_b[index], hue_method
            )
            result.append((start + (end - start) * progress) % 360.0)
            continue
        result.append(
            channels_a[index] * factor_a * (1 - progress)
            + channels_b[index] * factor_b * progress
        )
    if alpha_a is None and alpha_b is None:
        alpha = None
    else:
        alpha = factor_a * (1 - progress) + factor_b * progress
    if alpha:
        # Un-premultiply; the hue was never premultiplied (CSS Color 4 §13.3).
        result = [
            value if value is None or index == hue_index else value / alpha
            for index, value in enumerate(result)
        ]
    del space
    return tuple(result), alpha


def mix_colors(
    mix: ColorMix, currentcolor: Color | None = None, *, dark: bool = False
) -> Color | ColorFunction | None:
    """Resolve a :class:`ColorMix` to a plain color (CSS Color 5 §3.3).

    ``dark`` picks the second color of any ``light-dark()`` argument.
    """
    assert isinstance(mix, ColorMix)
    items = []
    for color, percent in mix.items:
        color = resolve_color(color, currentcolor, dark=dark)
        if isinstance(color, ColorMix):
            color = mix_colors(color, currentcolor, dark=dark)
        items.append((color, percent))
    percentages, alpha_mult = _normalize_mix(items)
    prepared = [_channels_in_space(color, mix.space) for color, _percent in items]
    if len(prepared) == 1:
        channels, alpha = prepared[0]
    else:
        # The item stack, with the first item on top (the end of the list),
        # so each pop and push is O(1) and a wide mix stays linear.
        stack = list(zip(prepared, percentages, strict=True))
        stack.reverse()
        while len(stack) >= 2:
            (a, percent_a), (b, percent_b) = stack.pop(), stack.pop()
            combined = percent_a + percent_b
            progress = percent_b / combined if combined > 0 else 0.5
            channels, alpha = _interpolate(a, b, progress, mix.space, mix.hue)
            stack.append(((channels, alpha), combined))
        ((channels, alpha), _percent) = stack[0]
    if alpha is not None:
        alpha *= alpha_mult
    return _mix_result(channels, alpha, mix.space)


def _mix_result(channels, alpha, space):
    """The color a mix in ``space`` produces (CSS Color 5 §11.1's table).

    A mix never yields a legacy :class:`Color`: srgb, hsl and hwb results are
    ``color(srgb ...)``, unless an hsl or hwb result has a missing component
    or alpha, which keeps its own function so ``none`` survives. ``xyz`` is
    written as its ``xyz-d65`` alias. Out-of-gamut channels are kept.
    """
    if space in ("hsl", "hwb"):
        if all(item is not None for item in channels) and alpha is not None:
            convert = _hsl_to_srgb if space == "hsl" else _hwb_to_srgb
            return ColorFunction("srgb", convert(*channels), alpha)
        return ColorFunction(space, channels, alpha)
    if space == "xyz":
        space = "xyz-d65"
    return ColorFunction(space, channels, alpha)


def resolve_color(
    color: Any, currentcolor: Color | None = None, *, dark: bool = False
) -> Color | ColorFunction | None:
    """The computed form of a specified color.

    ``currentcolor`` becomes the element's computed color, a
    :class:`LightDark` picks its light color, or its dark one when ``dark``
    is true (the element's used color scheme is dark), and a
    :class:`ColorMix` is mixed. Legacy colors and :class:`ColorFunction`
    values are returned unchanged.
    """
    while isinstance(color, LightDark):
        color = color.dark if dark else color.light
    if color.__class__ is SystemColor:
        return color.dark if dark else color.light
    if color == "currentcolor":
        return currentcolor
    if isinstance(color, ColorMix):
        return mix_colors(color, currentcolor, dark=dark)
    if isinstance(color, RelativeColor):
        origin = resolve_color(color.origin, currentcolor, dark=dark)
        if origin is None:
            return None
        return _resolve_relative(color, origin)
    return color


# -- Modern color parsing --------------------------------------------------------


def _split_modern(arguments, count):
    """Split space-separated modern color arguments, rejecting commas."""
    tokens = _significant(arguments)
    if any(getattr(token, "type", None) == "comma" for token in tokens):
        return None
    if len(tokens) == count:
        return tokens, None
    if len(tokens) == count + 2:
        separator = tokens[count]
        if isinstance(separator, _tokens.DelimToken) and separator.value == "/":
            return tokens[:count], tokens[count + 1]
    return None


def _math_value(token, reference, minimum=None, maximum=None):
    """A math function in a color channel; percentages use ``reference``."""
    from . import _calc

    calc = _calc.parse(token, _calc.NUMBER_OR_PERCENTAGE, constant=True)
    if calc is None:
        return None
    category = _calc.result_category(calc)
    if category not in ("number", "percentage"):
        return None
    value = _calc.numeric_value(calc)
    if category == "percentage":
        value = value * reference / 100.0
    if minimum is not None and value < minimum:
        value = minimum
    if maximum is not None and value > maximum:
        value = maximum
    return value


def _channel(token, reference, minimum=None, maximum=None):
    """One color channel: number, percentage or none, percentages scaled."""
    if _is_none(token):
        return None
    if isinstance(token, _tokens.NumberToken):
        value = float(token.value)
    elif isinstance(token, _tokens.PercentageToken):
        value = float(token.value) * reference / 100.0
    elif isinstance(token, _parser.Function):
        value = _math_value(token, reference, minimum, maximum)
        return _INVALID if value is None else value
    else:
        return _INVALID
    if minimum is not None and value < minimum:
        value = minimum
    if maximum is not None and value > maximum:
        value = maximum
    return value


def _hue_channel(token):
    """A ``<hue>`` channel: angle, number or none (no normalization)."""
    if _is_none(token):
        return None
    value = _hue(token)
    if value is not None:
        return value
    if isinstance(token, _parser.Function):
        from . import _calc

        calc = _calc.parse(token, _calc.ANGLE, constant=True)
        if calc is not None:
            return _calc.numeric_value(calc)
        calc = _calc.parse(token, _calc.NUMBER, constant=True)
        if calc is not None:
            return _calc.numeric_value(calc)
    return _INVALID


def _alpha_value(token):
    """An ``<alpha-value>``: number, percentage, math function or none."""
    if _is_none(token):
        return None
    value = _alpha(token)
    if value is not None:
        return value
    if isinstance(token, _parser.Function):
        return _math_value(token, 1.0, 0.0, 1.0)
    return None


def _parse_hwb(function):
    parsed = _split_modern(function.arguments, 3)
    if parsed is None:
        return None
    channels, alpha_token = parsed
    hue = _hue_channel(channels[0])
    white = _channel(channels[1], 100.0)
    black = _channel(channels[2], 100.0)
    alpha = 1.0 if alpha_token is None else _alpha_value(alpha_token)
    if _INVALID in (hue, white, black, alpha):
        return None
    if alpha is None and not _is_none(alpha_token):
        return None
    if hue is None or white is None or black is None or alpha is None:
        return ColorFunction("hwb", (hue, white, black), alpha)
    return _from_space((hue, white, black), alpha, "hwb")


def _parse_lab_like(function, space):
    parsed = _split_modern(function.arguments, 3)
    if parsed is None:
        return None
    channels, alpha_token = parsed
    if space == "lab":
        first = _channel(channels[0], 100.0, 0.0, 100.0)
        second = _channel(channels[1], 125.0)
        third = _channel(channels[2], 125.0)
    elif space == "lch":
        first = _channel(channels[0], 100.0, 0.0, 100.0)
        second = _channel(channels[1], 150.0, 0.0)
        third = _hue_channel(channels[2])
    elif space == "oklab":
        first = _channel(channels[0], 1.0, 0.0, 1.0)
        second = _channel(channels[1], 0.4)
        third = _channel(channels[2], 0.4)
    else:
        first = _channel(channels[0], 1.0, 0.0, 1.0)
        second = _channel(channels[1], 0.4, 0.0)
        third = _hue_channel(channels[2])
    alpha = 1.0 if alpha_token is None else _alpha_value(alpha_token)
    if _INVALID in (first, second, third, alpha):
        return None
    if alpha is None and not _is_none(alpha_token):
        return None
    return ColorFunction(space, (first, second, third), alpha)


def _parse_color_function(function):
    tokens = _significant(function.arguments)
    if not tokens or any(getattr(token, "type", None) == "comma" for token in tokens):
        return None
    if not isinstance(tokens[0], _tokens.IdentToken):
        return None
    space = _ascii_lower(tokens[0].value)
    if space not in _COLOR_FUNCTION_SPACES_IMPLEMENTED:
        return None
    rest = tokens[1:]
    if len(rest) == 3:
        channels, alpha_token = rest, None
    elif len(rest) == 5:
        separator = rest[3]
        if not (isinstance(separator, _tokens.DelimToken) and separator.value == "/"):
            return None
        channels, alpha_token = rest[:3], rest[4]
    else:
        return None
    channels_values = [_channel(token, 1.0) for token in channels]
    alpha = 1.0 if alpha_token is None else _alpha_value(alpha_token)
    if any(item is _INVALID for item in channels_values) or alpha is _INVALID:
        return None
    if alpha is None and not _is_none(alpha_token):
        return None
    return ColorFunction(space, tuple(channels_values), alpha)


def _percentage_value(token):
    """A color-mix() ``<percentage [0,100]>``: a bare percentage or a
    percentage math function, or ``None`` when the token is not one.

    A literal outside 0-100% is invalid, while a math function's result is
    clamped into the range, as CSS Values 4 does for range-restricted values.
    """
    if isinstance(token, _tokens.PercentageToken):
        value = float(token.value)
        if not 0.0 <= value <= 100.0:
            return None
        return value
    if isinstance(token, _parser.Function):
        from . import _calc

        name = _ascii_lower(token.name)
        if name not in _calc.MATH_FUNCTIONS:
            return None
        calc = _calc.parse(token, _calc.PERCENTAGE, constant=True)
        if calc is None:
            return None
        return _clamp(_calc.numeric_value(calc), 0.0, 100.0)
    return None


def _parse_color_mix(function, depth=0):
    tokens = _significant(function.arguments)
    position = 0
    space = "oklab"
    hue = "shorter"
    if (
        tokens
        and isinstance(tokens[0], _tokens.IdentToken)
        and _ascii_lower(tokens[0].value) == "in"
    ):
        if len(tokens) < 2 or not isinstance(tokens[1], _tokens.IdentToken):
            return None
        space = _ascii_lower(tokens[1].value)
        if space not in _RECTANGULAR_SPACES and space not in _POLAR_SPACES:
            return None
        position = 2
        if (
            position < len(tokens)
            and isinstance(tokens[position], _tokens.IdentToken)
            and _ascii_lower(tokens[position].value) in _HUE_INTERPOLATION_METHODS
        ):
            if space not in _POLAR_SPACES or position + 1 >= len(tokens):
                return None
            if not (
                isinstance(tokens[position + 1], _tokens.IdentToken)
                and _ascii_lower(tokens[position + 1].value) == "hue"
            ):
                return None
            hue = _ascii_lower(tokens[position].value)
            position += 2
        if (
            position >= len(tokens)
            or getattr(tokens[position], "type", None) != "comma"
        ):
            return None
        position += 1
    items = []
    current = []
    for token in tokens[position:]:
        if getattr(token, "type", None) == "comma":
            if not current:
                return None
            items.append(current)
            current = []
        else:
            current.append(token)
    if not current:
        return None
    items.append(current)
    parsed_items = []
    for item in items:
        color = None
        percent = None
        for token in item:
            value = _percentage_value(token)
            if value is not None:
                if percent is not None:
                    return None
                percent = value
                continue
            candidate = parse_color([token], depth + 1)
            if candidate is None or color is not None:
                return None
            color = candidate
        if color is None:
            return None
        parsed_items.append((color, percent))
    return ColorMix(space, hue, tuple(parsed_items))


def _rounded(value: float) -> float:
    """Round half up to six decimals, avoiding binary tie artifacts."""
    if abs(value) >= 1e15:
        # No decimals to round, and the product could overflow.
        return value
    return math.floor(value * 1e6 + 0.5) / 1e6


def _format_number(value: float) -> str:
    if value == int(value):
        return str(int(value))
    return f"{value:.6f}".rstrip("0").rstrip(".")


def _color_channel_text(value):
    if value is None:
        return "none"
    return _format_number(_rounded(value))


def _alpha_text(alpha):
    """The `` / ...`` suffix of a color function, or the empty string."""
    if alpha is None:
        return " / none"
    if _rounded(alpha) >= 1.0:
        return ""
    return " / " + _format_number(_rounded(alpha))


def _serialize_color_function(color) -> str:
    space = color.space
    channels = color.channels
    alpha = _alpha_text(color.alpha)
    if space in ("lab", "lch", "oklab", "oklch"):
        parts = [_color_channel_text(value) for value in channels]
        return f"{space}({' '.join(parts)}{alpha})"
    if space in ("hsl", "hwb"):
        hue = (
            "none"
            if channels[0] is None
            else _format_number(_rounded(channels[0] % 360.0))
        )
        first = (
            "none"
            if channels[1] is None
            else (_format_number(_rounded(channels[1])) + "%")
        )
        second = (
            "none"
            if channels[2] is None
            else (_format_number(_rounded(channels[2])) + "%")
        )
        return f"{space}({hue} {first} {second}{alpha})"
    parts = [_color_channel_text(value) for value in channels]
    return f"color({space} {' '.join(parts)}{alpha})"


def _serialize_color_mix(mix) -> str:
    items = mix.items
    count = len(items)
    specified = [percent for _color, percent in items if percent is not None]
    specified_sum = min(sum(specified), 100.0) if specified else 0.0
    omitted = count - len(specified)
    share = (100.0 - specified_sum) / omitted if omitted else 0.0
    effective = [share if percent is None else percent for _color, percent in items]
    average = 100.0 / count
    omit_percentages = all(
        abs(percent - average) <= 0.0000005 for percent in effective
    ) or (
        all(percent == effective[0] for percent in effective) and effective[0] > average
    )
    arguments = []
    for (color, percent), value in zip(items, effective, strict=True):
        text = serialize_color(color)
        if not omit_percentages:
            number = percent if percent is not None else value
            text += " " + _format_number(_rounded(number)) + "%"
        arguments.append(text)
    prefix = ""
    if mix.space != "oklab":
        prefix = "in " + mix.space
        if mix.hue != "shorter":
            prefix += " " + mix.hue + " hue"
        prefix += ", "
    return f"color-mix({prefix}{', '.join(arguments)})"


def _relative_entry_text(entry):
    if isinstance(entry, str):
        return entry
    if isinstance(entry, float):
        return _format_number(entry)
    if isinstance(entry, Percentage):
        return _format_number(entry.value) + "%"
    if isinstance(entry, Angle):
        return _format_number(entry.value) + entry.unit
    from . import serialize

    return serialize.serialize_math_function(entry)


def _serialize_relative(color):
    if color.function == "contrast-color":
        return f"contrast-color({serialize_color(color.origin)})"
    parts = ["from", serialize_color(color.origin)]
    if color.space is not None:
        parts.append(color.space)
    parts.extend(_relative_entry_text(entry) for entry in color.channels)
    if color.alpha is not None:
        parts.extend(("/", _relative_entry_text(color.alpha)))
    return f"{color.function}({' '.join(parts)})"


def serialize_color(
    color: Color | ColorFunction | ColorMix | LightDark | RelativeColor | str,
) -> str:
    """Serialize a color the way CSSOM serializes an sRGB value.

    Integer channels print without a decimal point; alpha 1 uses ``rgb()``,
    any other alpha uses ``rgba()``. The ``"currentcolor"`` marker serializes
    back to the keyword. A :class:`ColorFunction` stays in its own space
    (``lab(56.2 0 83.6)``, ``color(display-p3 0.96 0.76 0.79)``), and a
    :class:`ColorMix` writes the function form.
    """
    if color == "currentcolor":
        return "currentcolor"
    if isinstance(color, ColorFunction):
        return _serialize_color_function(color)
    if isinstance(color, ColorMix):
        return _serialize_color_mix(color)
    if isinstance(color, RelativeColor):
        return _serialize_relative(color)
    if isinstance(color, LightDark):
        return (
            f"light-dark({serialize_color(color.light)}, {serialize_color(color.dark)})"
        )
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
        degrees = float(angle.value)
    elif angle.unit == "grad":
        degrees = float(angle.value) * 0.9
    elif angle.unit == "rad":
        degrees = math.degrees(float(angle.value))
    elif angle.unit == "turn":
        degrees = float(angle.value) * 360.0
    else:
        raise AssertionError(f"unknown angle unit {angle.unit!r}")
    # The factor can overflow a huge literal.
    return max(-sys.float_info.max, min(degrees, sys.float_info.max))


def _angle_token(item):
    """One specified angle: an angle dimension or a unitless zero."""
    if isinstance(item, _tokens.DimensionToken):
        unit = _ascii_lower(item.unit)
        if unit in ANGLE_UNITS:
            return Angle(float(item.value), unit)
    if isinstance(item, _tokens.NumberToken) and item.value == 0:
        return Angle(0.0, "deg")
    return None


def parse_angle(component_values: Sequence[Any]) -> Angle | Calc | None:
    """Parse one ``<angle>`` (a unitless zero included); return :class:`Angle`,
    a :class:`Calc` for a math function (step 9c) or ``None``."""
    if component_values is None:
        return None
    items = _strip(list(component_values))
    if len(items) != 1:
        return None
    angle = _angle_token(items[0])
    if angle is not None:
        return angle
    if isinstance(items[0], _parser.Function):
        from . import _calc

        return _calc.parse(items[0], _calc.ANGLE)
    return None


def _angle_percentage_token(item):
    """One ``<angle-percentage>`` or unitless zero, for conic gradient stops."""
    angle = _angle_token(item)
    if angle is not None:
        return angle
    if isinstance(item, _tokens.PercentageToken):
        return Percentage(float(item.value))
    if isinstance(item, _parser.Function):
        from . import _calc

        # An <angle-percentage> types a percentage against an angle, so a
        # math function may mix the two: ``calc(50% + 10deg)`` is valid.
        return _calc.parse(item, _calc.ANGLE_PERCENTAGE)
    return None


def parse_angle_percentage(
    component_values: Sequence[Any],
) -> Angle | Percentage | Calc | None:
    """Parse one ``<angle-percentage>`` (a unitless zero included)."""
    if component_values is None:
        return None
    items = _strip(list(component_values))
    if len(items) != 1:
        return None
    return _angle_percentage_token(items[0])


def time_to_seconds(time: Time) -> float:
    """A specified :class:`Time` in seconds, the computed time unit."""
    if time.unit == "s":
        return float(time.value)
    if time.unit == "ms":
        return float(time.value) / 1000.0
    raise AssertionError(f"unknown time unit {time.unit!r}")


def _time_token(item):
    """One specified time: a ``s`` or ``ms`` dimension; no unitless zero."""
    if isinstance(item, _tokens.DimensionToken):
        unit = _ascii_lower(item.unit)
        if unit in TIME_UNITS:
            return Time(float(item.value), unit)
    return None


def parse_time(component_values: Sequence[Any]) -> Time | Calc | None:
    """Parse one ``<time>``; return :class:`Time`, a :class:`Calc` for a
    math function, or ``None``. CSS Values 4 has no unitless zero."""
    if component_values is None:
        return None
    items = _strip(list(component_values))
    if len(items) != 1:
        return None
    time = _time_token(items[0])
    if time is not None:
        return time
    if isinstance(items[0], _parser.Function):
        from . import _calc

        return _calc.parse(items[0], _calc.TIME)
    return None


# -- Easing functions (CSS Easing 2, roadmap step 9e) -----------------------------

_EASING_KEYWORDS = frozenset({"linear", "ease", "ease-in", "ease-out", "ease-in-out"})
_STEP_POSITIONS = frozenset(
    {"jump-start", "jump-end", "jump-none", "jump-both", "start", "end"}
)


def _easing_number(item, minimum=None, maximum=None):
    """One ``<number>`` argument of an easing function, math included.

    A math function is evaluated now: an easing function has no element
    context, so nothing waits for computed-value time (the same rule the
    color channels follow). Its result is clamped to the grammar's range.
    """
    if isinstance(item, _tokens.NumberToken):
        value = float(item.value)
        if minimum is not None and value < minimum:
            return None
        if maximum is not None and value > maximum:
            return None
        return value
    if isinstance(item, _parser.Function):
        from . import _calc

        calc = _calc.parse(
            item, _calc.NUMBER, minimum=minimum, maximum=maximum, constant=True
        )
        if calc is None:
            return None
        return _calc.numeric_value(calc) + 0.0
    return None


def _easing_integer(item, minimum):
    """One ``<integer>`` argument: a math function rounds to nearest,
    ties towards +infinity, then the minimum applies."""
    if isinstance(item, _tokens.NumberToken):
        if not item.is_integer or item.value < minimum:
            return None
        return int(item.value)
    if isinstance(item, _parser.Function):
        from . import _calc

        calc = _calc.parse(item, _calc.NUMBER, constant=True)
        if calc is None:
            return None
        value = math.floor(_calc.numeric_value(calc) + 0.5)
        return max(value, minimum)
    return None


def _easing_percentage(item):
    """One ``<percentage>`` linear() input progress, math included."""
    if isinstance(item, _tokens.PercentageToken):
        return float(item.value) + 0.0
    if isinstance(item, _parser.Function):
        from . import _calc

        calc = _calc.parse(item, _calc.PERCENTAGE, constant=True)
        if calc is None:
            return None
        return _calc.numeric_value(calc) + 0.0
    return None


def _easing_segments(arguments):
    """Split a function's arguments at top-level commas into non-empty
    whitespace-separated segments, or ``None``."""
    segments = [[]]
    for item in arguments:
        kind = getattr(item, "type", None)
        if kind == "comma":
            segments.append([])
        elif kind != "whitespace":
            segments[-1].append(item)
    if any(not segment for segment in segments):
        return None
    return segments


def _parse_cubic_bezier(function):
    segments = _split_arguments(function.arguments)
    if segments is None or len(segments) != 4:
        return None
    arguments = []
    for index, segment in enumerate(segments):
        # x1 and x2 are restricted to [0, 1]; y1 and y2 are free.
        low, high = (0.0, 1.0) if index in (0, 2) else (None, None)
        value = _easing_number(segment, low, high)
        if value is None:
            return None
        arguments.append(value)
    return CubicBezier(*arguments)


def _parse_steps(function):
    segments = _split_arguments(function.arguments)
    if segments is None or len(segments) not in (1, 2):
        return None
    position = "end"
    if len(segments) == 2:
        item = segments[1]
        if not isinstance(item, _tokens.IdentToken):
            return None
        position = _ascii_lower(item.value)
        if position not in _STEP_POSITIONS:
            return None
    # jump-none needs at least two steps; every other position at least one.
    minimum = 2 if position == "jump-none" else 1
    count = _easing_integer(segments[0], minimum)
    if count is None:
        return None
    if position == "jump-end":
        position = "end"
    return Steps(count, position)


def _parse_linear(function):
    segments = _easing_segments(function.arguments)
    if segments is None:
        return None
    points = []
    for segment in segments:
        output = None
        inputs = []
        # <number> && <percentage>{0,2}: the percentages are one run, so a
        # percentage after a number that followed percentages is invalid.
        closed = False
        for item in segment:
            if output is None:
                value = _easing_number(item)
                if value is not None:
                    output = value
                    closed = bool(inputs)
                    continue
            value = _easing_percentage(item)
            if value is None or len(inputs) == 2 or closed:
                return None
            inputs.append(value)
        if output is None:
            return None
        if inputs:
            points.extend((output, input_) for input_ in inputs)
        else:
            points.append((output, None))
    if not points:
        return None
    # CSS Easing 2 section 2.1 canonicalizes a non-monotonic input value to
    # the largest preceding one at used-value time. This engine has no used
    # values, so it stores the canonical form: serialization then writes
    # ascending percentages and is a fixed point, as the spec requires.
    last = None
    canonical = []
    for output, input_ in points:
        if input_ is not None:
            if last is not None and input_ < last:
                input_ = last
            last = input_
        canonical.append((output, input_))
    return LinearEasing(tuple(canonical))


def parse_easing_function(
    component: Any,
) -> str | CubicBezier | Steps | LinearEasing | None:
    """Parse one ``<easing-function>`` (CSS Easing 2 section 2).

    ``linear`` and the four cubic-bezier keywords stay keywords;
    ``step-start`` and ``step-end`` compute to ``steps(1, start)`` and
    ``steps(1, end)`` (section 2.3), so they parse to :class:`Steps`
    directly. Returns a keyword string, :class:`CubicBezier`,
    :class:`Steps`, :class:`LinearEasing` or ``None``.
    """
    if isinstance(component, _tokens.IdentToken):
        name = _ascii_lower(component.value)
        if name in _EASING_KEYWORDS:
            return name
        if name == "step-start":
            return Steps(1, "start")
        if name == "step-end":
            return Steps(1, "end")
        return None
    if not isinstance(component, _parser.Function):
        return None
    name = _ascii_lower(component.name)
    if name == "cubic-bezier":
        return _parse_cubic_bezier(component)
    if name == "steps":
        return _parse_steps(component)
    if name == "linear":
        return _parse_linear(component)
    return None


# -- Transform functions (CSS Transforms 1 and 2, roadmap step 9d) ---------------

# name -> (minimum arguments, maximum arguments, argument kinds). The kinds
# drive parsing and computed-value serialization.
_TRANSFORM_FUNCTIONS = {
    "matrix": (6, 6, ("number",) * 6),
    "matrix3d": (16, 16, ("number",) * 16),
    "translate": (1, 2, ("length-percentage", "length-percentage")),
    "translatex": (1, 1, ("length-percentage",)),
    "translatey": (1, 1, ("length-percentage",)),
    "translate3d": (3, 3, ("length-percentage", "length-percentage", "length")),
    "translatez": (1, 1, ("length",)),
    "scale": (1, 2, ("number-or-percentage", "number-or-percentage")),
    "scalex": (1, 1, ("number-or-percentage",)),
    "scaley": (1, 1, ("number-or-percentage",)),
    "scale3d": (
        3,
        3,
        ("number-or-percentage",) * 3,
    ),
    "scalez": (1, 1, ("number-or-percentage",)),
    "rotate": (1, 1, ("angle",)),
    "rotate3d": (4, 4, ("number", "number", "number", "angle")),
    "rotatex": (1, 1, ("angle",)),
    "rotatey": (1, 1, ("angle",)),
    "rotatez": (1, 1, ("angle",)),
    "skew": (1, 2, ("angle", "angle")),
    "skewx": (1, 1, ("angle",)),
    "skewy": (1, 1, ("angle",)),
    "perspective": (1, 1, ("perspective",)),
}


def _split_arguments(items):
    """Split a function's arguments on top-level commas; no empty segment."""
    segments = [[]]
    for item in items:
        kind = getattr(item, "type", None)
        if kind == "comma":
            segments.append([])
        elif kind != "whitespace":
            segments[-1].append(item)
    if any(not segment for segment in segments):
        return None
    return [segment[0] if len(segment) == 1 else None for segment in segments]


def _transform_number(item):
    if isinstance(item, _tokens.NumberToken):
        return float(item.value)
    if isinstance(item, _parser.Function):
        from . import _calc

        return _calc.parse(item, _calc.NUMBER)
    return None


def _transform_angle(item):
    angle = _angle_token(item)
    if angle is not None:
        return angle
    if isinstance(item, _parser.Function):
        from . import _calc

        return _calc.parse(item, _calc.ANGLE)
    return None


def _transform_length(item, minimum=None):
    if isinstance(item, _parser.Function):
        from . import _calc

        return _calc.parse(item, _calc.LENGTH, minimum=minimum)
    value = parse_length([item])
    if value is None or (minimum is not None and value.value < minimum):
        return None
    return value


def _transform_length_percentage(item, minimum=None):
    if isinstance(item, _parser.Function):
        from . import _calc

        return _calc.parse(item, _calc.LENGTH_PERCENTAGE, minimum=minimum)
    value = parse_length_percentage([item])
    if value is None or (minimum is not None and value.value < minimum):
        return None
    return value


def _transform_number_or_percentage(item):
    if isinstance(item, _tokens.PercentageToken):
        return Percentage(float(item.value))
    if isinstance(item, _tokens.NumberToken):
        return float(item.value)
    if isinstance(item, _parser.Function):
        from . import _calc

        return _calc.parse(item, _calc.NUMBER_OR_PERCENTAGE)
    return None


_TRANSFORM_ARGUMENT_PARSERS = {
    "number": _transform_number,
    "angle": _transform_angle,
    "length": _transform_length,
    "length-percentage": _transform_length_percentage,
    "number-or-percentage": _transform_number_or_percentage,
    # perspective() takes a non-negative length or the keyword none.
    "perspective": lambda item: (
        "none"
        if isinstance(item, _tokens.IdentToken) and _ascii_lower(item.value) == "none"
        else _transform_length(item, minimum=0.0)
    ),
}


def transform_argument_kind(name, index):
    """The grammar kind of one ``<transform-function>`` argument.

    Returns one of ``"number"``, ``"angle"``, ``"length"``,
    ``"length-percentage"``, ``"number-or-percentage"`` or ``"perspective"``,
    or ``None`` when the name or index is not a known function argument.
    Serialization uses it to know whether a computed ``float`` is a plain
    number, pixels or degrees.
    """
    spec = _TRANSFORM_FUNCTIONS.get(name)
    if spec is None or index >= len(spec[2]):
        return None
    return spec[2][index]


def parse_transform_function(component: Any) -> TransformFunction | None:
    """Parse one ``<transform-function>`` of CSS Transforms 1 or 2.

    Function names and their commas are grammar, not whitespace: every
    function takes its arguments comma-separated, an optional argument may
    be omitted only where the grammar says so, and math functions work in
    every numeric argument. Returns :class:`TransformFunction` or ``None``.
    """
    if not isinstance(component, _parser.Function):
        return None
    name = _ascii_lower(component.name)
    spec = _TRANSFORM_FUNCTIONS.get(name)
    if spec is None:
        return None
    minimum, maximum, kinds = spec
    arguments = _split_arguments(component.arguments)
    if arguments is None or not minimum <= len(arguments) <= maximum:
        return None
    parsed = []
    for index, item in enumerate(arguments):
        if item is None:
            return None
        kind = kinds[index]
        parser = _TRANSFORM_ARGUMENT_PARSERS[kind]
        value = parser(item)
        if value is None:
            return None
        parsed.append(value)
    return TransformFunction(name, tuple(parsed))


def parse_transform_list(
    component_values: Sequence[Any],
) -> tuple[TransformFunction, ...] | str | None:
    """Parse ``none | <transform-list>``: ``"none"`` or a tuple of
    :class:`TransformFunction` in source order."""
    if component_values is None:
        return None
    items = _significant(component_values)
    if not items:
        return None
    if len(items) == 1 and isinstance(items[0], _tokens.IdentToken):
        return "none" if _ascii_lower(items[0].value) == "none" else None
    functions = []
    for item in items:
        function = parse_transform_function(item)
        if function is None:
            return None
        functions.append(function)
    return tuple(functions)


def _position_axis(item, *, quirks=False):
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
    value = parse_length_percentage([item], quirks=quirks)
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


def _position_edge_form(items, *, quirks=False):
    """The three- and four-value edge-offset form (Backgrounds 3 section 2.4).

    Two groups, one per axis, each ``center`` or an edge keyword with an
    optional offset; a length must follow its edge keyword.
    """
    groups = []
    index = 0
    while index < len(items):
        axis = _position_axis(items[index], quirks=quirks)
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
            following = _position_axis(items[index + 1], quirks=quirks)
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


def _parse_position_prefix(items, *, background=False, quirks=False):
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
            position = _position_edge_form(part, quirks=quirks)
        elif count == 2:
            first = _position_axis(part[0], quirks=quirks)
            second = _position_axis(part[1], quirks=quirks)
            position = (
                None
                if first is None or second is None
                else _position_pair(first, second)
            )
        else:
            axis = _position_axis(part[0], quirks=quirks)
            position = None if axis is None else _position_single(axis)
        if position is not None:
            return position, count
    return None, 0


def parse_position(
    component_values: Sequence[Any], *, background: bool = False, quirks: bool = False
) -> Position | None:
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
    position, consumed = _parse_position_prefix(
        items, background=background, quirks=quirks
    )
    if position is None or consumed != len(items):
        return None
    return position


def parse_transform_origin(
    component_values: Sequence[Any],
) -> tuple[Any, ...] | None:
    """Parse ``transform-origin``: a two-axis :class:`Position` and a Z
    :class:`Length` (the default ``0px``).

    The two- and three-value forms share the ``<position>`` grammar, except
    that a third component is always a plain ``<length>`` (never a
    percentage or the three-value edge-offset form). Returns
    ``(Position, Length-or-Calc)`` or ``None``.
    """
    if component_values is None:
        return None
    items = _significant(component_values)
    if not items or len(items) > 3:
        return None
    if len(items) == 3:
        # The third component is always a plain <length>; the first two are
        # the one- or two-value <position> form, never an edge-offset form.
        position, consumed = _parse_position_prefix(items[:2], background=False)
        if position is None or consumed != 2:
            return None
        z = parse_length([items[2]])
        if isinstance(items[2], _parser.Function):
            from . import _calc

            z = _calc.parse(items[2], _calc.LENGTH)
        if z is None:
            return None
        return position, z
    position, consumed = _parse_position_prefix(items, background=False)
    if position is None or consumed != len(items):
        return None
    return position, Length(0.0, "px")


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
            angle = parse_angle([items[index]])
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
                if node and node[0] in ("negate", "invert"):
                    stack.append(node[1])
                else:
                    stack.extend(node[1])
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
            angle = parse_angle([items[index + 1]])
            if angle is None and isinstance(items[index + 1], _parser.Function):
                # A math function may mix a percentage with an angle (step
                # 9d's angle-percentage context); a literal percentage is
                # still not an angle.
                from . import _calc

                angle = _calc.parse(items[index + 1], _calc.ANGLE_PERCENTAGE)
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


def parse_url(component_values: Sequence[Any]) -> URL | None:
    """Parse one ``<url>`` token or ``url(<string>)`` function."""
    if component_values is None:
        return None
    items = _significant(component_values)
    if len(items) != 1:
        return None
    item = items[0]
    if isinstance(item, _tokens.URLToken):
        return URL(item.value)
    if isinstance(item, _parser.Function) and _ascii_lower(item.name) == "url":
        arguments = _strip(item.arguments)
        if len(arguments) == 1 and isinstance(arguments[0], _tokens.StringToken):
            return URL(arguments[0].value)
    return None


# Resolution units, in dots per CSS pixel.
_RESOLUTION_UNITS = {"x": 1.0, "dppx": 1.0, "dpi": 1 / 96.0, "dpcm": 2.54 / 96.0}
_IMAGE_SET_NAMES = frozenset({"image-set", "-webkit-image-set"})


@dataclass(frozen=True, slots=True)
class ImageSetOption:
    """One ``image-set()`` option.

    ``image`` is a :class:`URL` (also for an option written as a string) or a
    gradient. ``resolution`` is in ``unit`` (``"x"``, ``"dppx"``, ``"dpi"``
    or ``"dpcm"``) as written, and in ``dppx`` in a computed value; an
    option without one is ``1x``. ``calc`` marks a resolution written as a
    math function, which is evaluated at parse time, to ``dppx``. ``type``
    is the ``type()`` string or ``None``.
    """

    image: object
    resolution: float = 1.0
    unit: str = "x"
    type: str | None = None
    calc: bool = False

    @property
    def dppx(self) -> float:
        """The resolution in dots per CSS pixel, never negative."""
        return max(0.0, self.resolution * _RESOLUTION_UNITS[self.unit])


@dataclass(frozen=True, slots=True)
class ImageSet:
    """An ``image-set()`` (CSS Images 4): its options, in the order written."""

    options: tuple[ImageSetOption, ...]


def select_image_option(
    image_set: ImageSet,
    resolution: float = 1.0,
    supported_types: Collection[str] = (),
) -> ImageSetOption | None:
    """The option of ``image_set`` to show at ``resolution`` dots per pixel.

    CSS Images 4 leaves the choice to the user agent. Options with a
    ``type()`` not in ``supported_types`` (MIME types, compared without
    parameters and ASCII case-insensitively) are dropped, as are options of
    resolution 0. Of the rest, the one with the lowest resolution that is at
    least ``resolution`` wins, else the one with the highest; the first of
    equals wins. ``None`` when nothing is left.
    """
    supported = {_ascii_lower(name) for name in supported_types}
    best = None
    best_key = None
    for option in image_set.options:
        if option.type is not None:
            essence = _ascii_lower(option.type.partition(";")[0].strip(" \t\n\r\f"))
            if essence not in supported:
                continue
        density = option.dppx
        if density <= 0.0:
            continue
        enough = density >= resolution
        key = (not enough, density if enough else -density)
        if best_key is None or key < best_key:
            best, best_key = option, key
    return best


def _parse_resolution(item):
    """``(value, unit, is_math)`` for a ``<resolution>``, or ``None``."""
    if isinstance(item, _tokens.DimensionToken):
        unit = _ascii_lower(item.unit)
        if unit not in _RESOLUTION_UNITS or item.value < 0:
            return None
        return float(item.value), unit, False
    if not isinstance(item, _parser.Function):
        return None
    from . import _calc

    if _ascii_lower(item.name) not in _calc.MATH_FUNCTIONS:
        return None
    converted = _as_angles(item, 0)
    if converted is None:
        return None
    calc = _calc.parse(converted, _calc.ANGLE, constant=True)
    if calc is None:
        return None
    return _calc.numeric_value(calc), "dppx", True


def _as_angles(item, depth):
    """``item`` with its resolutions rewritten as ``deg`` in ``dppx`` units.

    Resolutions are constants, so a math function over them is type checked
    and evaluated as one over angles. Real angles and other dimensions are
    not allowed, and give ``None``.
    """
    if isinstance(item, _tokens.DimensionToken):
        factor = _RESOLUTION_UNITS.get(_ascii_lower(item.unit))
        if factor is None:
            return None
        value = item.value * factor
        return _tokens.DimensionToken(value, False, "deg", repr(value))
    if isinstance(item, _parser.Function | _parser.SimpleBlock):
        if depth > 32:
            return None
        children = (
            item.arguments if isinstance(item, _parser.Function) else item.content
        )
        converted = []
        for child in children:
            child = _as_angles(child, depth + 1)
            if child is None:
                return None
            converted.append(child)
        if isinstance(item, _parser.Function):
            return _parser.Function(item.name, converted)
        return _parser.SimpleBlock(item.type, converted)
    return item


def _parse_image_set(function):
    """``image-set([ <image> | <string> ] [ <resolution> || type() ]?#)``."""
    options = []
    segments = [[]]
    for item in function.arguments:
        if getattr(item, "type", None) == "comma":
            segments.append([])
        else:
            segments[-1].append(item)
    for segment in segments:
        parts = _significant(segment)
        if not 1 <= len(parts) <= 3:
            return None
        first = parts[0]
        if isinstance(first, _tokens.StringToken):
            image = URL(first.value)
        elif (
            isinstance(first, _parser.Function)
            and _ascii_lower(first.name) in _IMAGE_SET_NAMES
        ):
            return None
        else:
            image = parse_image([first])
            if image is None or image == "none":
                return None
        resolution = None
        mime = None
        for part in parts[1:]:
            if isinstance(part, _parser.Function) and _ascii_lower(part.name) == "type":
                arguments = _strip(part.arguments)
                if (
                    mime is not None
                    or len(arguments) != 1
                    or not isinstance(arguments[0], _tokens.StringToken)
                ):
                    return None
                mime = arguments[0].value
            else:
                if resolution is not None:
                    return None
                resolution = _parse_resolution(part)
                if resolution is None:
                    return None
        value, unit, is_math = resolution or (1.0, "x", False)
        options.append(ImageSetOption(image, value, unit, mime, is_math))
    return ImageSet(tuple(options))


def parse_image(
    component_values: Sequence[Any],
) -> URL | LinearGradient | RadialGradient | ConicGradient | ImageSet | str | None:
    """Parse one ``<image>``: ``url()``, ``image-set()`` or a gradient.

    Returns :class:`URL`, :class:`LinearGradient`, :class:`RadialGradient`,
    :class:`ConicGradient` or :class:`ImageSet`, or ``None``.
    ``cross-fade()`` is not supported yet. A stop color this engine cannot parse (``oklch()``,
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
    url = parse_url(items)
    if url is not None:
        return url
    if isinstance(item, _parser.Function):
        name = _ascii_lower(item.name)
        if name in _IMAGE_SET_NAMES:
            return _parse_image_set(item)
        return _parse_gradient(item, name)
    return None


IMAGE_TYPES = (URL, LinearGradient, RadialGradient, ConicGradient, ImageSet)
