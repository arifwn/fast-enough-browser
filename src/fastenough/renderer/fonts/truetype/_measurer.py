"""``TrueTypeMeasurer`` implementing ``TextMeasurer`` (step 6g, ADR 0028)."""

from __future__ import annotations

import math
import unicodedata
from collections import OrderedDict
from collections.abc import Mapping
from typing import Any

from fastenough.css import values
from fastenough.renderer.display_list import FontSpec
from fastenough.renderer.fonts.metrics import TextMetrics

from ._font import TrueTypeFont, VectorFont, register_font

MAX_FONT_SIZE = 10_000.0
_ZERO_WIDTH_CATEGORIES = frozenset({"Mn", "Me", "Cf"})
_WIDTH_CACHE_CAP = 4096
_METRICS_CACHE_CAP = 256
_WIDTH_CACHE_MAX_LEN = 128


def _font_size_from_style(style: Mapping[str, Any]) -> float:
    raw = style.get("font-size", 16.0)
    if isinstance(raw, (int, float)) and math.isfinite(raw) and raw >= 0.0:
        return min(float(raw), MAX_FONT_SIZE)
    return 16.0


class TrueTypeMeasurer:
    """``TextMeasurer`` backed by one :class:`VectorFont` (e.g. :class:`TrueTypeFont`).

    Uses Chrome-on-Linux vertical metrics (``OS/2`` typo metrics when
    ``USE_TYPO_METRICS`` is set, otherwise ``hhea`` ascender, descender and
    lineGap), ``kern`` format 0 pair kerning, and glyph 0 (``.notdef``) for
    missing code points. Layout snapping is the identity, matching
    :class:`BitmapFontMeasurer`.
    """

    def __init__(self, font: VectorFont) -> None:
        self.font = font
        register_font(font)
        self._metrics_cache: dict[float, TextMetrics] = {}
        self._width_cache: OrderedDict[tuple[float, str], float] = OrderedDict()
        self._space_adv: int | None = None
        self._gid_cache: dict[int, int] = {}
        self._adv_cache: dict[int, int] = {}

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, TrueTypeMeasurer):
            return NotImplemented
        return self.font is other.font or self.font == other.font

    def __hash__(self) -> int:
        return hash(self.font)

    def _glyph_id(self, codepoint: int) -> int:
        cached = self._gid_cache.get(codepoint)
        if cached is not None:
            return cached
        gid = self.font.glyph_id(codepoint)
        if len(self._gid_cache) < 16_384:
            self._gid_cache[codepoint] = gid
        return gid

    def _advance(self, glyph_id: int) -> int:
        cached = self._adv_cache.get(glyph_id)
        if cached is not None:
            return cached
        adv = self.font.advance_width(glyph_id)
        if len(self._adv_cache) < 16_384:
            self._adv_cache[glyph_id] = adv
        return adv

    def font_spec(self, style: Mapping[str, Any]) -> FontSpec:
        """Return the :class:`FontSpec` emitted onto :class:`DrawText` commands."""
        size = _font_size_from_style(style)
        raw_weight = style.get("font-weight", 400)
        weight = int(raw_weight) if isinstance(raw_weight, (int, float)) else 400
        fstyle = str(style.get("font-style", "normal"))
        return FontSpec(size=size, weight=weight, style=fstyle, key=self.font.key)

    def decoration_thickness(self, style: Mapping[str, Any]) -> float:
        """Return default underline/overline thickness in CSS pixels for ``style``."""
        size = _font_size_from_style(style)
        thick = self.font.underline_thickness
        if thick > 0:
            return max(1.0, thick * size / self.font.units_per_em)
        return max(1.0, size / 16.0)

    def measure_width(self, text: str, style: Mapping[str, Any]) -> float:
        """Return the advance width of ``text`` in CSS pixels."""
        if not text:
            return 0.0
        size = _font_size_from_style(style)
        if size == 0.0:
            return 0.0

        use_cache = len(text) <= _WIDTH_CACHE_MAX_LEN
        if use_cache:
            key = (size, text)
            cached = self._width_cache.get(key)
            if cached is not None:
                self._width_cache.move_to_end(key)
                return cached

        font = self.font
        scale = size / font.units_per_em
        total_units = 0
        has_kern = font.has_kerning

        if isinstance(font, TrueTypeFont) and text.isascii():
            gids, advs = font._ensure_ascii()
            if not has_kern:
                for ch in text:
                    total_units += advs[ord(ch)]
            else:
                kern_pairs = font._kern_pairs
                prev_gid = -1
                for ch in text:
                    gid = gids[ord(ch)]
                    if prev_gid >= 0:
                        total_units += kern_pairs.get((prev_gid << 16) | gid, 0)
                    total_units += advs[ord(ch)]
                    prev_gid = gid
        else:
            prev_gid = -1
            for ch in text:
                code = ord(ch)
                if (code >= 0x7F or code < 0x20) and (
                    unicodedata.category(ch) in _ZERO_WIDTH_CATEGORIES
                ):
                    gid = self._glyph_id(code)
                    if gid == 0:
                        continue
                else:
                    gid = self._glyph_id(code)
                if has_kern and prev_gid >= 0:
                    total_units += font.kerning(prev_gid, gid)
                total_units += self._advance(gid)
                prev_gid = gid

        width = float(total_units * scale)
        if use_cache:
            self._width_cache[(size, text)] = width
            if len(self._width_cache) > _WIDTH_CACHE_CAP:
                self._width_cache.popitem(last=False)
        return width

    def space_width(self, style: Mapping[str, Any]) -> float:
        """Return the advance width of a single space in CSS pixels."""
        size = _font_size_from_style(style)
        if size == 0.0:
            return 0.0
        if self._space_adv is None:
            self._space_adv = self._advance(self._glyph_id(32))
        return float(self._space_adv * (size / self.font.units_per_em))

    def font_metrics(self, style: Mapping[str, Any]) -> TextMetrics:
        """Return font ascent, descent, normal line height, and x-height in CSS pixels."""
        size = _font_size_from_style(style)
        cached = self._metrics_cache.get(size)
        if cached is not None:
            return cached
        font = self.font
        scale = size / font.units_per_em
        ascent = max(0.0, font.ascender * scale)
        descent = max(0.0, -font.descender * scale)
        line_gap = max(0.0, font.line_gap * scale)
        xh = font.x_height
        x_height = float(xh * scale) if xh is not None and xh > 0 else None
        metrics = TextMetrics(
            width=self.space_width(style),
            height=float(ascent + descent + line_gap),
            ascent=float(ascent),
            descent=float(descent),
            x_height=x_height,
        )
        if len(self._metrics_cache) < _METRICS_CACHE_CAP:
            self._metrics_cache[size] = metrics
        return metrics

    def line_height(self, style: Mapping[str, Any]) -> float:
        """Return the resolved CSS ``line-height`` in CSS pixels."""
        lh = style.get("line-height", "normal")
        if lh == "normal":
            return self.font_metrics(style).height
        font_size = _font_size_from_style(style)
        if isinstance(lh, values.Number):
            return max(0.0, float(lh.value) * font_size)
        if isinstance(lh, (int, float)):
            return max(0.0, float(lh))
        if isinstance(lh, values.Percentage):
            return max(0.0, lh.value / 100.0 * font_size)
        if isinstance(lh, values.Calc):
            return max(0.0, float(lh.resolve(font_size)))
        return self.font_metrics(style).height

    def snap_inline(self, px: float) -> float:
        """Identity snapping for raster layout."""
        return float(px)

    def snap_block(self, px: float) -> float:
        """Identity snapping for raster layout."""
        return float(px)
