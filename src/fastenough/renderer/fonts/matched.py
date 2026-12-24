"""Text measurement using CSS font matching and per-character fallback."""

from __future__ import annotations

import unicodedata
from collections import OrderedDict
from collections.abc import Iterator, Mapping
from dataclasses import replace
from typing import Any

from fastenough.css.cascade import ComputedStyle

from ..display_list import FontSpec
from .matching import FontMatch, FontMatcher
from .metrics import TextMetrics
from .truetype import TrueTypeMeasurer, VectorFont
from .truetype._measurer import _font_size_from_style

__all__ = ["MatchingMeasurer"]


class MatchingMeasurer:
    """Measure each run with its selected face and the first face's metrics."""

    def __init__(self, matcher: FontMatcher) -> None:
        self.matcher = matcher
        self._measurers: dict[int, TrueTypeMeasurer] = {}
        self.font_mapping: dict[str, VectorFont] = {}
        self._long_widths: OrderedDict[tuple[int, float, str], float] = OrderedDict()
        self._long_width_chars = 0
        self._text_extents: OrderedDict[
            tuple[int, str], tuple[Mapping[str, Any], tuple[float, float]]
        ] = OrderedDict()

    def _measurer(self, match: FontMatch) -> TrueTypeMeasurer:
        key = id(match.face)
        if key not in self._measurers:
            self._measurers[key] = TrueTypeMeasurer(match.face.open())
            font = self._measurers[key].font
            self.font_mapping[font.key] = font
        return self._measurers[key]

    def runs(
        self, text: str, style: Mapping[str, Any]
    ) -> Iterator[tuple[str, FontMatch]]:
        """Yield consecutive text runs and their matching face."""
        current = None
        base = None
        start = 0
        for i, char in enumerate(text):
            mark = unicodedata.category(char).startswith("M")
            match = self.matcher.match(style, ord(char), base=base if mark else None)
            if not mark:
                base = match
            if current is not None and (
                match.face is not current.face
                or match.synthetic_oblique != current.synthetic_oblique
                or match.synthetic_bold != current.synthetic_bold
                or match.oblique_angle != current.oblique_angle
            ):
                yield text[start:i], current
                start = i
            current = match
        if current is not None:
            yield text[start:], current

    def measure_width(self, text: str, style: Mapping[str, Any]) -> float:
        return sum(
            self.measure_run_width(run, style, match)
            for run, match in self.runs(text, style)
        )

    def font_spec(self, style: Mapping[str, Any]) -> FontSpec:
        """Return the first available face's paint specification."""
        return self.run_font_spec(style, self.matcher.first(style))

    def measure_run_width(
        self, text: str, style: Mapping[str, Any], match: FontMatch
    ) -> float:
        """Measure text already assigned to one face."""
        if len(text) <= 128 or len(text) > 1_000_000:
            return self._measurer(match).measure_width(text, style)
        key = (id(match.face), _font_size_from_style(style), text)
        cached = self._long_widths.get(key)
        if cached is not None:
            self._long_widths.move_to_end(key)
            return cached
        result = self._measurer(match).measure_width(text, style)
        self._long_widths[key] = result
        self._long_width_chars += len(text)
        while self._long_width_chars > 1_000_000 or len(self._long_widths) > 4096:
            evicted, _ = self._long_widths.popitem(last=False)
            self._long_width_chars -= len(evicted[2])
        return result

    def run_font_spec(self, style: Mapping[str, Any], match: FontMatch) -> FontSpec:
        """Return the paint specification for one selected face."""
        spec = self._measurer(match).font_spec(style)
        return replace(
            spec,
            synthetic_oblique=match.oblique_angle if match.synthetic_oblique else 0.0,
            synthetic_bold=match.synthetic_bold,
        )

    def decoration_thickness(self, style: Mapping[str, Any]) -> float:
        return self._measurer(self.matcher.first(style)).decoration_thickness(style)

    def font_metrics(self, style: Mapping[str, Any]) -> TextMetrics:
        return self._measurer(self.matcher.first(style)).font_metrics(style)

    def line_height(self, style: Mapping[str, Any]) -> float:
        return self._measurer(self.matcher.first(style)).line_height(style)

    def text_extents(self, text: str, style: Mapping[str, Any]) -> tuple[float, float]:
        """Return line extents contributed by the faces actually used by text."""
        key = (id(style), text)
        cached = (
            self._text_extents.get(key) if isinstance(style, ComputedStyle) else None
        )
        if cached is not None and cached[0] is style:
            self._text_extents.move_to_end(key)
            return cached[1]
        above = below = 0.0
        for _, match in self.runs(text, style):
            measurer = self._measurer(match)
            metrics = measurer.font_metrics(style)
            leading = (
                measurer.line_height(style) - metrics.ascent - metrics.descent
            ) / 2
            above = max(above, metrics.ascent + leading)
            below = max(below, metrics.descent + leading)
        result = (above, below)
        if len(text) <= 128 and isinstance(style, ComputedStyle):
            self._text_extents[key] = (style, result)
            if len(self._text_extents) > 4096:
                self._text_extents.popitem(last=False)
        return result

    def space_width(self, style: Mapping[str, Any]) -> float:
        return self.measure_width(" ", style)

    def snap_inline(self, px: float) -> float:
        return float(px)

    def snap_block(self, px: float) -> float:
        return float(px)
