"""Which image an ``<img>`` shows, and how large it is by itself.

This is the HTML Standard's "Images" section: parsing ``srcset`` and ``sizes``,
the ``<source>`` elements of a ``<picture>``, and the density-corrected natural
size. Nothing here lays anything out or loads anything.
"""

from __future__ import annotations

import math
import re
from typing import Any

from fastenough.css.media import (
    MediaContext,
    parse_media_condition,
    parse_media_query_list,
    resolve_media_length,
)
from fastenough.css.parser import (
    parse_comma_separated_component_values,
    parse_component_value_list,
)
from fastenough.utils.microsyntax import is_valid_floating_point, parse_floating_point

from .geometry import NaturalSize

__all__ = [
    "ImageSources",
    "apply_density",
    "corrected_size",
    "image_urls",
    "parse_srcset",
    "source_size",
]

_HTML_NAMESPACE = "http://www.w3.org/1999/xhtml"
_SPACE = "\t\n\f\r "
_BETWEEN = re.compile("[\t\n\f\r ,]*")
_URL = re.compile("[^\t\n\f\r ]*")
_SPACES = re.compile("[\t\n\f\r ]*")
_DESCRIPTOR = re.compile("[^\t\n\f\r ,(]*")
_DIGITS = re.compile("[0-9]+")
# A small density, such as ``1e-9x``, would otherwise make a box of billions of
# pixels.
_MAX_NATURAL = 100_000.0

# (URL, width descriptor, density descriptor)
Candidate = tuple[str, "float | None", "float | None"]


def _descriptors(text: str, position: int) -> tuple[list[str], int]:
    """The descriptors of one candidate and where the next one starts."""
    found: list[str] = []
    current: list[str] = []
    length = len(text)
    position = _SPACES.match(text, position).end()  # type: ignore[union-attr]
    while True:
        run = _DESCRIPTOR.match(text, position)
        assert run is not None
        current.append(run.group())
        position = run.end()
        character = text[position] if position < length else ""
        if character == "(":
            end = text.find(")", position)
            end = length if end < 0 else end + 1
            current.append(text[position:end])
            position = end
            continue
        token = "".join(current)
        current = []
        if token:
            found.append(token)
        if not character or character == ",":
            return found, position + 1
        position = _SPACES.match(text, position).end()  # type: ignore[union-attr]


def _candidate(url: str, descriptors: list[str]) -> Candidate | None:
    """The image candidate string of ``url``, or ``None`` for a parse error."""
    width: float | None = None
    density: float | None = None
    height: float | None = None
    for descriptor in descriptors:
        number, unit = descriptor[:-1], descriptor[-1]
        if unit == "w" and _DIGITS.fullmatch(number):
            if width is not None or density is not None:
                return None
            # ``float``, because ``int`` refuses thousands of digits.
            width = float(number)
            if width == 0:
                return None
        elif unit == "x" and is_valid_floating_point(number):
            if width is not None or density is not None or height is not None:
                return None
            density = parse_floating_point(number)
            if density is None or density < 0:
                return None
        elif unit == "h" and _DIGITS.fullmatch(number):
            if height is not None or density is not None:
                return None
            height = float(number)
            if height == 0:
                return None
        else:
            return None
    if height is not None and width is None:
        return None
    return url, width, density


def parse_srcset(text: str) -> list[Candidate]:
    """The image candidates of a ``srcset`` attribute, in linear time.

    A URL runs to the next white space, so it may hold commas, as ``data:``
    URLs do. A candidate with an invalid descriptor is left out.
    """
    candidates: list[Candidate] = []
    position = 0
    length = len(text)
    while True:
        position = _BETWEEN.match(text, position).end()  # type: ignore[union-attr]
        if position >= length:
            return candidates
        run = _URL.match(text, position)
        assert run is not None
        url = run.group()
        position = run.end()
        if url.endswith(","):
            candidate = _candidate(url.rstrip(","), [])
        else:
            descriptors, position = _descriptors(text, position)
            candidate = _candidate(url, descriptors)
        if candidate is not None:
            candidates.append(candidate)


def source_size(sizes: str | None, context: MediaContext) -> float:
    """The source size of a ``sizes`` attribute in CSS pixels.

    The first entry whose media condition matches and whose length is valid
    wins, else the width of the viewport. ``auto`` needs the layout width,
    which is not known when images load, so it is passed over like any other
    entry that is not a length.
    """
    if sizes is not None:
        for group in parse_comma_separated_component_values(
            parse_component_value_list(sizes)
        ):
            end = len(group)
            while end and getattr(group[end - 1], "type", None) == "whitespace":
                end -= 1
            if not end:
                continue
            size = resolve_media_length(group[end - 1 : end], context)
            if size is None or size < 0:
                continue
            rest = group[: end - 1]
            if all(getattr(item, "type", None) == "whitespace" for item in rest):
                return size
            condition = parse_media_condition(rest)
            if condition is not None and condition.matches(context):
                return size
    return context.width


def corrected_size(width: int, height: int, density: float) -> NaturalSize:
    """The natural size of ``width`` by ``height`` pixels at ``density``."""
    size = NaturalSize(width, height, width / height if height else None)
    return apply_density(size, density)


def apply_density(size: NaturalSize, density: float) -> NaturalSize:
    """``size``, of which some parts may be missing, at ``density``.

    A density of 0 (a ``0x`` descriptor) asks for an infinite box and counts
    as 1. An infinite one (``sizes="0px"``) gives an empty box.
    """
    density = density or 1.0
    return NaturalSize(
        None if size.width is None else min(size.width / density, _MAX_NATURAL),
        None if size.height is None else min(size.height / density, _MAX_NATURAL),
        size.ratio,
    )


def image_urls(
    document: Any, context: MediaContext, types: frozenset[str]
) -> list[str]:
    """The URL each HTML ``<img>`` of ``document`` shows, as written.

    The choice ``Page`` makes from ``src``, ``srcset``, ``sizes`` and
    ``<picture>`` for ``context``, for a caller that fetches ahead. Template
    contents are not searched.
    """
    sources = ImageSources(context, types)
    found = []
    stack = [document]
    while stack:
        element = stack.pop()
        name = getattr(element, "local_name", None)
        namespace = getattr(element, "namespace_uri", _HTML_NAMESPACE)
        if namespace in (None, _HTML_NAMESPACE):
            if name == "picture":
                sources.enter_picture(element)
            elif name == "img":
                chosen = sources.select(element)
                if chosen is not None:
                    found.append(chosen[0])
        stack.extend(reversed(list(element.element_children())))
    return found


class ImageSources:
    """The image choices of one box tree build."""

    def __init__(self, context: MediaContext, types: frozenset[str]) -> None:
        self._context = context
        self._types = types
        # What a ``<source>`` decided, by the ``id`` of an ``<img>``.
        self._picked: dict[int, tuple[str, float]] = {}

    def enter_picture(self, picture: Any) -> None:
        """Decide for the ``<img>`` children of a ``<picture>``.

        The children are walked once, so a picture with many of both stays
        linear.
        """
        picked: tuple[str, float] | None = None
        for child in picture.element_children():
            namespace = getattr(child, "namespace_uri", _HTML_NAMESPACE)
            if namespace is not None and namespace != _HTML_NAMESPACE:
                continue
            if child.local_name == "source" and picked is None:
                picked = self._from_source(child)
            elif child.local_name == "img" and picked is not None:
                self._picked[id(child)] = picked

    def select(self, image: Any) -> tuple[str, float] | None:
        """The URL an ``<img>`` shows, as written, and its pixel density."""
        picked = self._picked.get(id(image))
        if picked is not None:
            return picked
        src = image.get_attribute("src")
        srcset = image.get_attribute("srcset")
        if srcset is None:
            return (src, 1.0) if src else None
        candidates = parse_srcset(srcset)
        if src and not any(
            width is not None or density is None or density == 1.0
            for _, width, density in candidates
        ):
            candidates.append((src, None, 1.0))
        return self._choose(candidates, image.get_attribute("sizes"))

    def _from_source(self, source: Any) -> tuple[str, float] | None:
        srcset = source.get_attribute("srcset")
        if srcset is None:
            return None
        candidates = parse_srcset(srcset)
        if not candidates:
            return None
        media = source.get_attribute("media")
        if media is not None and not parse_media_query_list(media).matches(
            self._context
        ):
            return None
        type_ = source.get_attribute("type")
        if type_ is not None:
            essence = type_.partition(";")[0].strip(_SPACE)
            # An empty type says nothing, and browsers accept it.
            if essence and not (essence.isascii() and essence.lower() in self._types):
                return None
        return self._choose(candidates, source.get_attribute("sizes"))

    def _choose(
        self, candidates: list[Candidate], sizes: str | None
    ) -> tuple[str, float] | None:
        """The candidate of the lowest density that is enough, else the highest.

        Of candidates with one density the first counts, as ``min`` and
        ``max`` have it.
        """
        if not candidates:
            return None
        size: float | None = None
        found: list[tuple[str, float]] = []
        for url, width, density in candidates:
            if width is not None:
                if size is None:
                    size = source_size(sizes, self._context)
                density = width / size if size > 0 else math.inf
            found.append((url, 1.0 if density is None else density))
        enough = [item for item in found if item[1] >= self._context.resolution]
        if enough:
            return min(enough, key=lambda item: item[1])
        return max(found, key=lambda item: item[1])
