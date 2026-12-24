"""The natural size of an SVG image, read from its root element alone.

Nothing is drawn, fetched or built. Only the text up to the first start tag is
parsed, with ``expat``.
"""

from __future__ import annotations

import math
import re
from typing import Any
from xml.parsers import expat

from fastenough.css.media import MediaContext, resolve_media_length
from fastenough.css.parser import parse_component_value_list
from fastenough.css.tokenizer import NumberToken

from .geometry import NaturalSize

__all__ = ["svg_natural_size"]

_ROOT = "http://www.w3.org/2000/svg svg"
# How far the root's start tag may end.
_MAX_PROLOG = 1 << 20
# How much the entities of one file may expand to, at worst.
_MAX_EXPANSION = 1 << 20
# No real ``width``, ``height`` or ``viewBox`` is longer.
_MAX_ATTRIBUTE = 1024
_SPACE = "\t\n\f\r "
_NUMBER = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
_SEPARATOR = re.compile("[\t\n\f\r ]*,[\t\n\f\r ]*|[\t\n\f\r ]+")
# Font sizes are the initial ones, and viewport units have no viewport.
_LENGTHS = MediaContext(width=0.0, height=0.0)


class _Stop(Exception):
    """The root was found, or the file is not worth reading further."""


def _root_attributes(data: bytes) -> dict[str, str] | None:
    """The attributes of the root element of an SVG document, else ``None``.

    A file that declares entities that could grow large is refused: a parameter
    entity, an entity that refers to another, or one whose size times the
    number of ``&`` in the file is too much. External entities are not read.
    """
    # Cheap check, so that other data never reaches the XML parser.
    head = data[:256]
    if not (
        head.startswith((b"\xff\xfe", b"\xfe\xff"))
        or head.removeprefix(b"\xef\xbb\xbf").lstrip().startswith(b"<")
        or (head and not head.removeprefix(b"\xef\xbb\xbf").strip())
    ):
        return None
    prolog = data[:_MAX_PROLOG]
    references = prolog.count(b"&")
    found: dict[str, str] | None = None

    def entity(name: str, is_parameter: int, value: str | None, *rest: Any) -> None:
        if is_parameter or (
            value is not None
            and ("&" in value or len(value) * references > _MAX_EXPANSION)
        ):
            raise _Stop

    def start(name: str, attributes: dict[str, str]) -> None:
        nonlocal found
        if name == _ROOT:
            found = attributes
        raise _Stop

    parser = expat.ParserCreate(namespace_separator=" ")
    parser.EntityDeclHandler = entity
    parser.StartElementHandler = start
    try:
        parser.Parse(prolog, len(data) <= _MAX_PROLOG)
    except _Stop:
        return found
    # ValueError: an encoding that expat cannot read.
    except (expat.ExpatError, ValueError, LookupError):
        return None
    return None


def _length(value: str | None) -> float | None:
    """A ``width`` or ``height`` attribute in pixels, ``None`` without one."""
    if value is None or len(value) > _MAX_ATTRIBUTE:
        return None
    items = [
        item
        for item in parse_component_value_list(value)
        if getattr(item, "type", None) != "whitespace"
    ]
    if len(items) != 1:
        return None
    if isinstance(items[0], NumberToken):
        pixels: float | None = float(items[0].value)
    else:
        pixels = resolve_media_length(items, _LENGTHS)
    # A negative size is an empty one, as in Chrome.
    return None if pixels is None else max(0.0, pixels)


def _view_box_ratio(value: str | None) -> float | None:
    if value is None or len(value) > _MAX_ATTRIBUTE:
        return None
    parts = _SEPARATOR.split(value.strip(_SPACE), maxsplit=4)
    if len(parts) != 4 or not all(_NUMBER.fullmatch(part) for part in parts):
        return None
    width, height = float(parts[2]), float(parts[3])
    if not (width > 0 and height > 0):
        return None
    ratio = width / height
    return ratio if 0 < ratio < math.inf else None


def svg_natural_size(data: bytes) -> NaturalSize | None:
    """The natural size of an SVG image, or ``None`` if ``data`` is none."""
    attributes = _root_attributes(data)
    if attributes is None:
        return None
    width = _length(attributes.get("width"))
    height = _length(attributes.get("height"))
    if width and height:
        ratio: float | None = width / height
    else:
        from .svg._geometry import parse_preserve_aspect_ratio

        par = parse_preserve_aspect_ratio(attributes.get("preserveAspectRatio"))
        ratio = None if par[0] == "none" else _view_box_ratio(attributes.get("viewBox"))
        # One of two given sizes is 0: as in Chrome, the ratio of the
        # ``viewBox`` then gives the height.
        if ratio is not None and width is not None:
            height = None
    if ratio is not None and not 0 < ratio < math.inf:
        ratio = None
    return NaturalSize(width, height, ratio)
