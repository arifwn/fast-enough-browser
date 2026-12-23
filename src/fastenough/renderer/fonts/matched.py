"""Text measurement using CSS font matching and per-character fallback."""

from __future__ import annotations

import unicodedata
from collections.abc import Iterator, Mapping
from typing import Any

from .matching import FontMatch, FontMatcher
from .metrics import TextMetrics
from .truetype import TrueTypeMeasurer

__all__ = ["MatchingMeasurer"]


class MatchingMeasurer:
    """Measure each run with its selected face and the first face's metrics."""

    def __init__(self, matcher: FontMatcher) -> None:
        self.matcher = matcher
        self._measurers: dict[int, TrueTypeMeasurer] = {}

    def _measurer(self, match: FontMatch) -> TrueTypeMeasurer:
        key = id(match.face)
        if key not in self._measurers:
            self._measurers[key] = TrueTypeMeasurer(match.face.open())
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
            self._measurer(match).measure_width(run, style)
            for run, match in self.runs(text, style)
        )

    def font_metrics(self, style: Mapping[str, Any]) -> TextMetrics:
        return self._measurer(self.matcher.first(style)).font_metrics(style)

    def line_height(self, style: Mapping[str, Any]) -> float:
        return self._measurer(self.matcher.first(style)).line_height(style)

    def space_width(self, style: Mapping[str, Any]) -> float:
        return self.measure_width(" ", style)

    def snap_inline(self, px: float) -> float:
        return float(px)

    def snap_block(self, px: float) -> float:
        return float(px)
