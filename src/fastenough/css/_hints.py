"""Presentational hints: HTML attributes that style an element.

Private helper behind ``css.cascade``. HTML section 15 ("Rendering") maps
attributes such as ``bgcolor``, ``width``, ``cellpadding`` and ``<font
size>`` to CSS declarations, and CSS Cascade 5 section 6.5 places those in
their own "author presentational hint origin", between the user origin and
the author origin. The hints whose selectors CSS can express (``p[align]``,
``td[valign]``, ``table[rules]``, ``hr[noshade]``) live in the user-agent
sheet; this module computes the ones that depend on parsing an attribute
value (legacy colors, dimensions, integers) or on an ancestor (a cell's
``cellpadding`` and ``border`` come from its table).

:func:`presentational_hints` returns a tuple of ``(property, value text)``
pairs, which the cascade uses both as a cache key and, parsed once per
distinct tuple, as declarations. Every value is built here from parsed
numbers and colors, never by splicing attribute text into CSS, except
``<font face>``, whose raw text goes to ``properties.parse_declaration`` as
one value and is dropped when it does not parse as a family list.

The element is read through the selector protocol (``local_name``,
``get_attribute``, ``parent_element``, optional ``namespace_uri``), so this
module never imports ``dom``.

Not covered: the body's ``link``/``vlink``/``alink`` (they set system colors,
which this engine has as fixed values), a frame's margins inherited by its
document (no frames), and quirks-mode-only hints. Layout behaviours that are
not CSS declarations, such as "align descendants" for ``<center>`` and
``<div align>``, are the renderer's business.
"""

from __future__ import annotations

from ..utils.microsyntax import (
    parse_dimension,
    parse_integer,
    parse_legacy_color,
    parse_non_negative_integer,
    parse_nonzero_dimension,
)
from . import values
from ._states import HTML_NAMESPACE, element_namespace

__all__ = ["presentational_hints"]

_NAMED = {
    name: (round(color.r), round(color.g), round(color.b))
    for name, color in values.NAMED_COLORS.items()
    if isinstance(color, values.Color)
}

_SIDES = ("top", "right", "bottom", "left")
_BORDER_WIDTHS = tuple(f"border-{side}-width" for side in _SIDES)
_BORDER_STYLES = tuple(f"border-{side}-style" for side in _SIDES)
_BORDER_COLORS = tuple(f"border-{side}-color" for side in _SIDES)
_PADDINGS = tuple(f"padding-{side}" for side in _SIDES)

# The ``align`` of a ``div``, a row or a cell also moves its block descendants.
_TEXT_ALIGN = {
    "center": "-webkit-center",
    "middle": "-webkit-center",
    "left": "-webkit-left",
    "right": "-webkit-right",
    "justify": "justify",
}
_FONT_SIZES = (
    None,
    "x-small",
    "small",
    "medium",
    "large",
    "x-large",
    "xx-large",
    "xxx-large",
)
# ol/li ``type`` is case-sensitive (``type=a`` and ``type=A`` differ); the
# ul/li keywords are ASCII case-insensitive (HTML section 15.3.7).
_OL_TYPES = {
    "1": "decimal",
    "a": "lower-alpha",
    "A": "upper-alpha",
    "i": "lower-roman",
    "I": "upper-roman",
}
_UL_TYPES = ("none", "disc", "circle", "square")
_BR_CLEAR = {"left": "left", "right": "right", "all": "both", "both": "both"}

_SECTIONS = frozenset(("thead", "tbody", "tfoot"))
_EMBEDDED = frozenset(("embed", "img", "object"))
_SIZED = frozenset(("embed", "iframe", "object", "video"))

# Every element this module can produce a hint for; anything else returns at
# the first check, so the cascade's hot path pays one set lookup.
HINT_ELEMENTS = frozenset(
    (
        "body",
        "br",
        "canvas",
        "center",
        "col",
        "div",
        "embed",
        "font",
        "hr",
        "iframe",
        "img",
        "input",
        "li",
        "object",
        "ol",
        "table",
        "tbody",
        "td",
        "tfoot",
        "th",
        "thead",
        "tr",
        "ul",
        "video",
    )
)


def _lower(text):
    return "".join(c.lower() if c.isascii() else c for c in text)


def _number(value):
    """Format a float for CSS text: ``10`` rather than ``10.0``."""
    if value == int(value):
        return str(int(value))
    return repr(value)


def _px(value):
    return f"{_number(value)}px"


def _dimension_text(result):
    number, percentage = result
    return f"{_number(number)}%" if percentage else _px(number)


def _color_text(rgb):
    return f"rgb({rgb[0]}, {rgb[1]}, {rgb[2]})"


def _url_text(url):
    """A CSS ``url("...")`` with the string escaped, never raw attribute text."""
    escaped = []
    for char in url:
        if char in ('"', "\\"):
            escaped.append("\\" + char)
        elif char < " " or char == "\x7f":
            escaped.append(f"\\{ord(char):x} ")
        else:
            escaped.append(char)
    return 'url("' + "".join(escaped) + '")'


def _is_html_element(element, name):
    return (
        element is not None
        and element.local_name == name
        and element_namespace(element) == HTML_NAMESPACE
    )


def _cell_table(cell):
    """The table a ``td``/``th`` belongs to: ``table > (section >)? tr > cell``."""
    row = cell.parent_element
    if not _is_html_element(row, "tr"):
        return None
    parent = row.parent_element
    if parent is None or element_namespace(parent) != HTML_NAMESPACE:
        return None
    if parent.local_name in _SECTIONS:
        parent = parent.parent_element
    return parent if _is_html_element(parent, "table") else None


def _table_border(table):
    """The table's ``border`` attribute as a pixel width, or ``None`` if absent.

    A present but unparsable value means 1px (HTML section 15.3.8).
    """
    raw = table.get_attribute("border")
    if raw is None:
        return None
    number = parse_non_negative_integer(raw)
    return 1 if number is None else number


def _add_color(hints, element, attribute, names):
    raw = element.get_attribute(attribute)
    if raw is None:
        return
    rgb = parse_legacy_color(raw, _NAMED)
    if rgb is not None:
        text = _color_text(rgb)
        hints.extend((name, text) for name in names)


def _add_background(hints, element):
    raw = element.get_attribute("background")
    if raw:
        hints.append(("background-image", _url_text(raw)))


def _add_dimension(hints, element, attribute, names, *, nonzero=False):
    raw = element.get_attribute(attribute)
    if raw is None:
        return
    result = (parse_nonzero_dimension if nonzero else parse_dimension)(raw)
    if result is not None:
        text = _dimension_text(result)
        hints.extend((name, text) for name in names)


def _add_text_align(hints, element):
    raw = element.get_attribute("align")
    if raw is not None:
        align = _TEXT_ALIGN.get(_lower(raw))
        if align is not None:
            hints.append(("text-align", align))


def _add_aspect_ratio(hints, element):
    """``width``/``height`` mapped to ``aspect-ratio`` using dimension rules."""
    width = element.get_attribute("width")
    height = element.get_attribute("height")
    if width is None or height is None:
        return
    w = parse_dimension(width)
    h = parse_dimension(height)
    if w is None or h is None or w[1] or h[1]:
        return
    hints.append(("aspect-ratio", f"auto {_number(w[0])} / {_number(h[0])}"))


def _font_size(raw):
    """The rules for parsing a legacy font size, as a keyword or ``None``."""
    text = raw.lstrip(" \t\n\f\r")
    mode = 0
    if text[:1] == "+":
        mode = 1
        text = text[1:]
    elif text[:1] == "-":
        mode = -1
        text = text[1:]
    end = 0
    while end < len(text) and "0" <= text[end] <= "9":
        end += 1
    if end == 0:
        return None
    digits = text[:end].lstrip("0")
    # Anything past three digits clamps to 7 below; never call int() on a
    # huge run (CPython limits int conversion to 4,300 digits).
    value = int(digits[:4] or "0")
    if mode == 1:
        value += 3
    elif mode == -1:
        value = 3 - value
    return _FONT_SIZES[min(7, max(1, value))]


def _is_image_button(element):
    raw = element.get_attribute("type")
    return raw is not None and _lower(raw.strip(" \t\n\f\r")) == "image"


def presentational_hints(element) -> tuple[tuple[str, str], ...] | None:
    """The element's presentational hints as ``(property, value)`` pairs.

    Returns ``None`` when there are none, which is the common case and keeps
    the cascade signature unchanged. A later pair for the same property
    wins, like a later declaration in one rule.
    """
    name = element.local_name
    namespace = element_namespace(element)
    if namespace != HTML_NAMESPACE:
        if namespace != "http://www.w3.org/2000/svg":
            return None
        return _svg_hints(element, name)
    if name not in HINT_ELEMENTS:
        return None
    hints = []
    if name in ("td", "th"):
        table = _cell_table(element)
        if table is not None:
            # The UA sheet's ``table[border] > tr > td`` rule gives cells a
            # 1px inset border "only if border is not equivalent to zero",
            # which a selector cannot say; undo it for ``border=0`` unless a
            # ``rules`` attribute styles the cells instead.
            if _table_border(table) == 0 and table.get_attribute("rules") is None:
                hints.extend((side, "none") for side in _BORDER_STYLES)
            raw = table.get_attribute("cellpadding")
            if raw is not None:
                padding = parse_non_negative_integer(raw)
                if padding is not None:
                    hints.extend((side, _px(padding)) for side in _PADDINGS)
        _add_color(hints, element, "bgcolor", ("background-color",))
        _add_background(hints, element)
        _add_text_align(hints, element)
        _add_dimension(hints, element, "width", ("width",), nonzero=True)
        _add_dimension(hints, element, "height", ("height",), nonzero=True)
    elif name == "tr" or name in _SECTIONS:
        _add_color(hints, element, "bgcolor", ("background-color",))
        _add_background(hints, element)
        _add_text_align(hints, element)
        _add_dimension(hints, element, "height", ("height",))
    elif name == "table":
        border = _table_border(element)
        if border is not None:
            # The outset style comes from the UA sheet's ``table[border]``
            # rule, so its ``frame`` rules can still override it; with
            # ``border=0`` the zero width hides it.
            hints.extend((side, _px(border)) for side in _BORDER_WIDTHS)
        raw = element.get_attribute("cellspacing")
        if raw is not None:
            spacing = parse_non_negative_integer(raw)
            if spacing is not None:
                hints.append(("border-spacing", _px(spacing)))
        _add_color(hints, element, "bgcolor", ("background-color",))
        _add_color(hints, element, "bordercolor", _BORDER_COLORS)
        _add_background(hints, element)
        _add_dimension(hints, element, "width", ("width",), nonzero=True)
        _add_dimension(hints, element, "height", ("height",))
    elif name == "body":
        for names, attributes in (
            (("margin-top", "margin-bottom"), ("marginheight", "topmargin")),
            (("margin-left", "margin-right"), ("marginwidth", "leftmargin")),
        ):
            for attribute in attributes:
                raw = element.get_attribute(attribute)
                if raw is not None:
                    number = parse_non_negative_integer(raw)
                    if number is not None:
                        hints.extend((side, _px(number)) for side in names)
                    break
        _add_background(hints, element)
        _add_color(hints, element, "bgcolor", ("background-color",))
        _add_color(hints, element, "text", ("color",))
    elif name == "font":
        _add_color(hints, element, "color", ("color",))
        face = element.get_attribute("face")
        if face is not None:
            hints.append(("font-family", face))
        raw = element.get_attribute("size")
        if raw is not None:
            size = _font_size(raw)
            if size is not None:
                hints.append(("font-size", size))
    elif name in ("center", "div"):
        if name == "center":
            hints.append(("text-align", "-webkit-center"))
        else:
            _add_text_align(hints, element)
    elif name == "hr":
        has_color = element.get_attribute("color") is not None
        shaded = not has_color and element.get_attribute("noshade") is None
        raw = element.get_attribute("size")
        size = None if raw is None else parse_non_negative_integer(raw)
        if size is not None:
            if not shaded:
                hints.extend((side, _px(size / 2)) for side in _BORDER_WIDTHS)
            elif size == 1:
                hints.append(("border-bottom-width", "0px"))
            elif size > 1:
                hints.append(("height", _px(size - 2)))
        _add_dimension(hints, element, "width", ("width",))
        _add_color(hints, element, "color", ("color",))
    elif name in ("ol", "ul", "li"):
        raw = element.get_attribute("type")
        if raw is not None:
            keyword = None
            if name != "ul":
                keyword = _OL_TYPES.get(raw)
            if keyword is None and name != "ol" and _lower(raw) in _UL_TYPES:
                keyword = _lower(raw)
            if keyword is not None:
                hints.append(("list-style-type", keyword))
        if name == "li":
            raw = element.get_attribute("value")
            number = None if raw is None else parse_integer(raw)
            if number is not None:
                hints.append(("counter-set", f"list-item {number}"))
        elif name == "ol":
            raw = element.get_attribute("start")
            start = None if raw is None else parse_integer(raw)
            if element.get_attribute("reversed") is not None:
                hints.append(
                    (
                        "counter-reset",
                        "reversed(list-item)"
                        if start is None
                        else f"reversed(list-item) {start + 1}",
                    )
                )
            elif start is not None:
                hints.append(("counter-reset", f"list-item {start - 1}"))
    elif name == "br":
        raw = element.get_attribute("clear")
        if raw is not None:
            clear = _BR_CLEAR.get(_lower(raw))
            if clear is not None:
                hints.append(("clear", clear))
    elif name == "col":
        _add_dimension(hints, element, "width", ("width",))
    elif name == "canvas":
        width = element.get_attribute("width")
        height = element.get_attribute("height")
        if width is not None and height is not None:
            w = parse_non_negative_integer(width)
            h = parse_non_negative_integer(height)
            if w is not None and h is not None:
                hints.append(("aspect-ratio", f"auto {w} / {h}"))
    else:
        image_button = name == "input" and _is_image_button(element)
        if name == "input" and not image_button:
            return None
        if name in _EMBEDDED or image_button:
            if name != "embed":
                raw = element.get_attribute("border")
                border = None if raw is None else parse_non_negative_integer(raw)
                if border:
                    hints.extend((side, _px(border)) for side in _BORDER_WIDTHS)
                    hints.extend((side, "solid") for side in _BORDER_STYLES)
            _add_dimension(hints, element, "hspace", ("margin-left", "margin-right"))
            _add_dimension(hints, element, "vspace", ("margin-top", "margin-bottom"))
        if name == "iframe":
            raw = element.get_attribute("frameborder")
            if raw is not None and not parse_integer(raw):
                hints.extend((side, "0px") for side in _BORDER_WIDTHS)
        if name in ("embed", "iframe", "img", "object") or image_button:
            raw = element.get_attribute("align")
            if raw is not None and _lower(raw) in ("center", "middle"):
                hints.append(("vertical-align", "middle"))
        _add_dimension(hints, element, "width", ("width",))
        _add_dimension(hints, element, "height", ("height",))
        if name in ("img", "video") or image_button:
            _add_aspect_ratio(hints, element)
    return tuple(hints) if hints else None


_SVG_PRESENTATION = frozenset(
    [
        "alignment-baseline",
        "baseline-shift",
        "clip-path",
        "clip-rule",
        "color",
        "color-interpolation",
        "color-interpolation-filters",
        "color-rendering",
        "cursor",
        "direction",
        "display",
        "dominant-baseline",
        "fill",
        "fill-opacity",
        "fill-rule",
        "filter",
        "flood-color",
        "flood-opacity",
        "font-family",
        "font-size",
        "font-size-adjust",
        "font-stretch",
        "font-style",
        "font-variant",
        "font-weight",
        "image-rendering",
        "letter-spacing",
        "lighting-color",
        "marker-end",
        "marker-mid",
        "marker-start",
        "mask",
        "opacity",
        "overflow",
        "paint-order",
        "pointer-events",
        "shape-rendering",
        "stop-color",
        "stop-opacity",
        "stroke",
        "stroke-dasharray",
        "stroke-dashoffset",
        "stroke-linecap",
        "stroke-linejoin",
        "stroke-miterlimit",
        "stroke-opacity",
        "stroke-width",
        "text-anchor",
        "text-decoration",
        "text-rendering",
        "transform",
        "transform-origin",
        "unicode-bidi",
        "vector-effect",
        "visibility",
        "word-spacing",
        "writing-mode",
    ]
)
_SVG_GEOMETRY = {
    "circle": {"cx", "cy", "r"},
    "ellipse": {"cx", "cy", "rx", "ry"},
    "rect": {"x", "y", "width", "height", "rx", "ry"},
    "image": {"x", "y", "width", "height"},
    "svg": {"x", "y", "width", "height"},
    "use": {"x", "y", "width", "height"},
    "foreignObject": {"x", "y", "width", "height"},
    "line": {"x1", "y1", "x2", "y2"},
    "path": {"d"},
}


def _svg_hints(element, name):
    from . import properties
    from ._svg_path import parse_path
    from ._svg_transform import transform_css

    hints = []
    getter_ns = getattr(element, "get_attribute_ns", None)
    xml_space = (
        getter_ns("http://www.w3.org/XML/1998/namespace", "space")
        if getter_ns is not None
        else None
    )
    if xml_space is None:
        xml_space = element.get_attribute("xml:space")
    if xml_space == "preserve":
        hints.append(("white-space", "pre"))
    elif xml_space == "default":
        hints.append(("white-space", "normal"))
    names = _SVG_PRESENTATION | _SVG_GEOMETRY.get(name, set())
    if name == "stop":
        names |= {"offset"}
    if name == "marker":
        names |= {
            "markerWidth",
            "markerHeight",
            "refX",
            "refY",
            "orient",
            "markerUnits",
        }
    if name in ("pattern",):
        names |= {
            "x",
            "y",
            "width",
            "height",
            "patternTransform",
            "patternUnits",
            "patternContentUnits",
        }
    if name in (
        "filter",
        "feGaussianBlur",
        "feOffset",
        "feFlood",
        "feColorMatrix",
        "feBlend",
        "feComposite",
        "feMerge",
        "feMorphology",
    ):
        names |= {
            "x",
            "y",
            "width",
            "height",
            "result",
            "in",
            "in2",
            "stdDeviation",
            "dx",
            "dy",
            "values",
            "type",
            "operator",
            "radius",
            "mode",
        }
    for prop in names:
        if prop == "transform" and name in ("linearGradient", "radialGradient", "stop"):
            continue
        raw = element.get_attribute(prop)
        if raw is None:
            continue
        if prop == "d":
            from .serialize import serialize_specified

            path = parse_path(raw, partial=True)
            if path is None:
                continue
            raw = serialize_specified("d", path)
        elif prop == "transform":
            raw = transform_css(raw)
            if raw is None:
                continue
        elif prop in {
            "x",
            "y",
            "cx",
            "cy",
            "r",
            "rx",
            "ry",
            "x1",
            "y1",
            "x2",
            "y2",
            "fx",
            "fy",
            "fr",
            "width",
            "height",
            "stroke-width",
            "stroke-dashoffset",
            "font-size",
            "letter-spacing",
            "word-spacing",
            "baseline-shift",
        }:
            import re

            if re.fullmatch(r"\s*[+-]?(?:\d+\.\d*|\.\d+|\d+)(?:[eE][+-]?\d+)?\s*", raw):
                raw = raw.strip() + "px"
        parsed = (
            properties.parse_presentational_hint(prop, raw)
            if prop in ("rx", "ry") and name in ("rect", "ellipse")
            else properties.parse_declaration(prop, raw)
        )
        if (
            (prop in ("width", "height") and name in ("rect", "image", "foreignObject"))
            or (prop in ("rx", "ry") and name in ("rect", "ellipse"))
        ) and (parsed is None or parsed.get(prop) == "auto"):
            raw = "0px"
            parsed = properties.parse_declaration(prop, raw)
        if parsed is not None:
            hints.append((prop, raw))
    return tuple(hints) if hints else None
