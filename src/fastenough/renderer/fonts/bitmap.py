"""The bundled Spleen bitmap font and ``BitmapFontMeasurer`` (ADR 0016).

Bundles Spleen 2.3.0 (by Frederic Cambus, BSD 2-Clause) in five sizes:
``6x12``, ``8x16``, ``12x24``, ``16x32``, and ``32x64``, stored as gzipped
BDF files under ``renderer/fonts/data/`` and loaded lazily on first use.

Unicode coverage:

- ``6x12`` (548 glyphs): Basic Latin (``U+0020-U+007F``), Latin-1 Supplement
  (``U+00A0-U+00FF``), Cyrillic subset (``U+0401-U+0491``), box drawing
  (``U+2500-U+253C``), Braille Patterns (``U+2800-U+28FF``), and Powerline
  symbols (``U+E0A2``, ``U+E0B0-U+E0B3``).
- ``8x16``, ``12x24``, ``16x32``, ``32x64`` (1,018 glyphs each): Basic Latin,
  Latin-1 Supplement, Latin Extended-A (``U+0100-U+017F``), Latin Extended-B
  subset, Greek (``U+0391-U+03C9``), Cyrillic subset, General Punctuation,
  Arrows, Mathematical Operators, Box Drawing and Block Elements
  (``U+2500-U+25A1``), Geometric Shapes, Miscellaneous Symbols, Braille
  Patterns (``U+2800-U+28FF``), and Powerline symbols.

Size selection follows ADR 0016 point 3 (see :func:`select_font_size`): the
largest rendered height ``bundled_height * scale`` that does not exceed the
computed ``font-size``, with the scale at most 2 below 128 px; sizes below
12 px use ``6x12``. ``font-family`` is ignored because only Spleen is bundled.
"""

from __future__ import annotations

import functools
import gzip
import threading
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass, replace
from importlib.resources import files
from typing import Any

from fastenough.css import values

from .metrics import TextMetrics

__all__ = [
    "BitmapFont",
    "BitmapFontMeasurer",
    "BitmapGlyph",
    "font_key",
    "load_spleen_font",
    "parse_font_key",
    "select_font_size",
]

_BUNDLED_SIZES: dict[int, int] = {
    12: 6,
    16: 8,
    24: 12,
    32: 16,
    64: 32,
}
_HEIGHTS_DESC = (64, 32, 24, 16, 12)
_ZERO_WIDTH_CATEGORIES = frozenset({"Mn", "Me", "Cf"})
_WIDE_EAST_ASIAN = frozenset({"W", "F"})

_FONT_CACHE: dict[int, BitmapFont] = {}
_FONT_METRICS_CACHE: dict[tuple[int, int], TextMetrics] = {}
_ASCII_UNIFORM_CACHE: dict[int, bool] = {}
_CACHE_LOCK = threading.Lock()


@dataclass(frozen=True, slots=True)
class BitmapGlyph:
    """One glyph in a :class:`BitmapFont`."""

    encoding: int
    width: int
    height: int
    x_offset: int
    y_offset: int
    dwidth: int
    rows: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class BitmapFont:
    """A loaded BDF bitmap font."""

    name: str
    cell_width: int
    cell_height: int
    ascent: int
    descent: int
    glyphs: Mapping[int, BitmapGlyph]
    replacement_glyph: BitmapGlyph

    def glyph(self, codepoint: int) -> BitmapGlyph:
        """Return the glyph for ``codepoint``, or ``replacement_glyph``."""
        return self.glyphs.get(codepoint, self.replacement_glyph)


def _make_replacement_glyph(cell_width: int, ascent: int) -> BitmapGlyph:
    """Build a 1-advance hollow box glyph for missing code points."""
    w = max(3, cell_width - 2)
    h = max(4, ascent - 2)
    full_row = (1 << w) - 1
    side_row = (1 << (w - 1)) | 1
    rows = tuple(full_row if (r == 0 or r == h - 1) else side_row for r in range(h))
    return BitmapGlyph(
        encoding=-1,
        width=w,
        height=h,
        x_offset=1,
        y_offset=1,
        dwidth=cell_width,
        rows=rows,
    )


# List markers Spleen lacks at some or all sizes.
_BULLET = 0x2022
_WHITE_BULLET = 0x25E6
_SMALL_SQUARE = 0x25AA


def _add_marker_glyphs(
    glyphs: dict[int, BitmapGlyph], cell_width: int, cell_height: int, descent: int
) -> None:
    """Draw the missing list marker glyphs from the font's own cell size.

    Each is half a cell wide (at least 4 pixels), centered across the cell
    and at the height of the font's own bullet, or of the middle of the
    lowercase ``o`` without one. Glyphs the font has stay.
    """
    size = max(4, cell_width // 2)
    ring = max(1, size // 6)
    guide = glyphs.get(_BULLET) or glyphs.get(ord("o"))
    inked = [i for i, row in enumerate(guide.rows) if row] if guide else []
    middle = (inked[0] + inked[-1] + 1) / 2.0 if inked else cell_height / 2.0
    top = max(0, min(cell_height - size, int(middle - size / 2.0 + 0.5)))
    left = (cell_width - size) // 2

    def inside(x: int, y: int, diameter: int) -> bool:
        # Twice the offset of the pixel center from the middle of the marker.
        dx, dy = 2 * x + 1 - size, 2 * y + 1 - size
        return dx * dx + dy * dy <= diameter * diameter

    shapes = {
        _BULLET: lambda x, y: inside(x, y, size),
        _WHITE_BULLET: lambda x, y: (
            inside(x, y, size) and not inside(x, y, size - 2 * ring)
        ),
        _SMALL_SQUARE: lambda x, y: True,
    }
    for codepoint, filled in shapes.items():
        if codepoint in glyphs:
            continue
        rows = [0] * cell_height
        for y in range(size):
            for x in range(size):
                if filled(x, y):
                    rows[top + y] |= 1 << (cell_width - 1 - left - x)
        glyphs[codepoint] = BitmapGlyph(
            encoding=codepoint,
            width=cell_width,
            height=cell_height,
            x_offset=0,
            y_offset=-descent,
            dwidth=cell_width,
            rows=tuple(rows),
        )


# Typographic characters a bundled size may lack, and the plainer one that
# stands in for them. The 12px font has none of these, not even the dashes.
_STAND_INS = {
    " ": "\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u202f\u205f",
    "-": "\u2010\u2011\u2012\u2013\u2212",
    "'": "\u2018\u2019\u201b\u2032",
    '"': "\u201c\u201d\u201e\u201f\u2033",
    ",": "\u201a",
    "<": "\u2039",
    ">": "\u203a",
}


def _add_punctuation_glyphs(glyphs: dict[int, BitmapGlyph], cell_width: int) -> None:
    """Fill in missing dashes, quotes, spaces and the ellipsis. Glyphs the font
    has stay."""
    for plain, missing in _STAND_INS.items():
        source = glyphs.get(ord(plain))
        if source is None:
            continue
        for char in missing:
            glyphs.setdefault(ord(char), replace(source, encoding=ord(char)))
    full = (1 << cell_width) - 1
    hyphen = glyphs.get(ord("-"))
    if hyphen is not None and hyphen.width == cell_width:
        rows = tuple(full if row else 0 for row in hyphen.rows)
        for codepoint in (0x2014, 0x2015):
            glyphs.setdefault(codepoint, replace(hyphen, encoding=codepoint, rows=rows))
    period = glyphs.get(ord("."))
    if period is not None and period.width == cell_width:
        # Three dots, each a third of the cell with a gap after it.
        third = cell_width // 3
        dots = 0
        for x in range(3 * third):
            if x % third < max(1, third // 2):
                dots |= 1 << (cell_width - 1 - x)
        rows = tuple(dots if row else 0 for row in period.rows)
        glyphs.setdefault(0x2026, replace(period, encoding=0x2026, rows=rows))


def _parse_bdf(text: str, name: str) -> BitmapFont:
    """Parse the subset of BDF used by Spleen into a :class:`BitmapFont`."""
    cell_width = 0
    cell_height = 0
    ascent = 0
    descent = 0
    glyphs: dict[int, BitmapGlyph] = {}

    in_char = False
    in_bitmap = False
    encoding = -1
    dwidth = 0
    gw = 0
    gh = 0
    gx = 0
    gy = 0
    rows: list[int] = []
    shift = 0

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue

        if in_bitmap:
            if line == "ENDCHAR":
                if encoding >= 0:
                    glyphs[encoding] = BitmapGlyph(
                        encoding=encoding,
                        width=gw,
                        height=gh,
                        x_offset=gx,
                        y_offset=gy,
                        dwidth=dwidth,
                        rows=tuple(rows),
                    )
                in_char = False
                in_bitmap = False
                continue
            val = int(line, 16)
            if shift > 0:
                val >>= shift
            rows.append(val)
            continue

        if not in_char:
            if line.startswith("FONTBOUNDINGBOX "):
                parts = line.split()
                cell_width = int(parts[1])
                cell_height = int(parts[2])
            elif line.startswith("FONT_ASCENT "):
                ascent = int(line.split()[1])
            elif line.startswith("FONT_DESCENT "):
                descent = int(line.split()[1])
            elif line.startswith("STARTCHAR "):
                in_char = True
                in_bitmap = False
                encoding = -1
                dwidth = cell_width
                gw = cell_width
                gh = cell_height
                gx = 0
                gy = 0
                rows = []
                shift = 0
        else:
            if line.startswith("ENCODING "):
                encoding = int(line.split()[1])
            elif line.startswith("DWIDTH "):
                dwidth = int(line.split()[1])
            elif line.startswith("BBX "):
                parts = line.split()
                gw = int(parts[1])
                gh = int(parts[2])
                gx = int(parts[3])
                gy = int(parts[4])
                padded_bits = ((gw + 7) // 8) * 8
                shift = max(0, padded_bits - gw)
            elif line == "BITMAP":
                in_bitmap = True
                rows = []

    if ascent == 0 and descent == 0:
        ascent = cell_height

    _add_marker_glyphs(glyphs, cell_width, cell_height, descent)
    _add_punctuation_glyphs(glyphs, cell_width)
    replacement = _make_replacement_glyph(cell_width, ascent)
    return BitmapFont(
        name=name,
        cell_width=cell_width,
        cell_height=cell_height,
        ascent=ascent,
        descent=descent,
        glyphs=glyphs,
        replacement_glyph=replacement,
    )


def load_spleen_font(height: int) -> BitmapFont:
    """Load and cache the bundled Spleen font for pixel ``height``."""
    cached = _FONT_CACHE.get(height)
    if cached is not None:
        return cached
    width = _BUNDLED_SIZES.get(height)
    if width is None:
        raise ValueError(
            f"Unsupported Spleen height {height!r}; expected one of {sorted(_BUNDLED_SIZES)}"
        )
    resource = (
        files("fastenough") / f"renderer/fonts/data/spleen-{width}x{height}.bdf.gz"
    )
    raw = gzip.decompress(resource.read_bytes()).decode("ascii")
    font = _parse_bdf(raw, f"spleen-{width}x{height}")
    with _CACHE_LOCK:
        existing = _FONT_CACHE.get(height)
        if existing is not None:
            return existing
        _FONT_CACHE[height] = font
    return font


# Glyphs are never drawn larger, as in Chrome, so that their sizes stay sane.
MAX_FONT_SIZE = 10_000.0


@functools.lru_cache(maxsize=64)
def select_font_size(font_size_px: float) -> tuple[int, int]:
    """Select ``(bundled_height, integer_scale)`` for ``font_size_px``.

    The rendered height is ``bundled_height * scale``, never more than the
    font size. Below 128px the scale is at most 2, since a bitmap scaled
    three times or more looks blocky; among those candidates the largest
    rendered height wins, and on a tie the larger bundled height (fewer
    scaled-up pixels): 20px is 16 x 1, 40px is 32 x 1, 48px is 24 x 2,
    96px is 64 x 1. From 128px the 64px font is scaled by
    ``font_size_px // 64``, up to :data:`MAX_FONT_SIZE`. Below 12px the 12px
    font is used unscaled.
    """
    if font_size_px < 12.0:
        return (12, 1)
    if font_size_px >= 128.0:
        return (64, int(min(font_size_px, MAX_FONT_SIZE) // 64))
    best = (12, 1)
    best_px = 12
    for h in _HEIGHTS_DESC:
        scale = min(2, int(font_size_px // h))
        if scale >= 1 and h * scale > best_px:
            best = (h, scale)
            best_px = h * scale
    return best


def font_key(bundled_height: int, scale: int) -> str:
    """The ``FontSpec.key`` for a bundled size and scale: ``"spleen-8x16@2"``.

    The ``WxH`` part is Spleen's own name for the bundled file (width by
    height in font pixels) and ``@N`` the integer scale.
    """
    return f"spleen-{_BUNDLED_SIZES[bundled_height]}x{bundled_height}@{scale}"


def parse_font_key(key: str) -> tuple[int, int]:
    """Parse a :func:`font_key` into ``(bundled_height, scale)``.

    Raises ``ValueError`` for a key this font did not produce.
    """
    name, sep, scale_s = key.partition("@")
    if name.startswith("spleen-") and sep and scale_s.isdigit():
        w_s, x, h_s = name[7:].partition("x")
        if x and h_s.isdigit() and _BUNDLED_SIZES.get(int(h_s)) == int(w_s or -1):
            return int(h_s), max(1, int(scale_s))
    raise ValueError(f"not a bundled Spleen font key: {key!r}")


def _font_size_from_style(style: Mapping[str, Any]) -> float:
    raw = style["font-size"]
    if isinstance(raw, (int, float)) and raw > 0.0:
        return float(raw)
    return 16.0


@functools.lru_cache(maxsize=64)
def _font_and_scale_for_size(font_size_px: float) -> tuple[BitmapFont, int]:
    bundled_h, scale = select_font_size(font_size_px)
    return load_spleen_font(bundled_h), scale


def _is_ascii_uniform(font: BitmapFont) -> bool:
    fid = id(font)
    cached = _ASCII_UNIFORM_CACHE.get(fid)
    if cached is not None:
        return cached
    cw = font.cell_width
    glyphs = font.glyphs
    uniform = all(
        (g.dwidth == cw if (g := glyphs.get(cp)) is not None else True)
        for cp in range(0x20, 0x7F)
    )
    _ASCII_UNIFORM_CACHE[fid] = uniform
    return uniform


def _x_height(font: BitmapFont, scale: int) -> float | None:
    """The height of the ink of ``x`` above the baseline, if the font has one."""
    glyph = font.glyphs.get(ord("x"))
    if glyph is None:
        return None
    for number, row in enumerate(glyph.rows):
        if row:
            return float((glyph.y_offset + glyph.height - number) * scale)
    return None


@dataclass(frozen=True, slots=True)
class BitmapFontMeasurer:
    """``TextMeasurer`` backed by the bundled Spleen bitmap font.

    ``font-family`` is ignored because only Spleen is bundled.
    """

    def font_and_scale(self, style: Mapping[str, Any]) -> tuple[BitmapFont, int]:
        """Return ``(BitmapFont, integer_scale)`` for ``style['font-size']``."""
        return _font_and_scale_for_size(_font_size_from_style(style))

    def measure_width(self, text: str, style: Mapping[str, Any]) -> float:
        """Return the advance width of ``text`` in CSS pixels."""
        font, scale = self.font_and_scale(style)
        if text.isascii():
            if _is_ascii_uniform(font):
                return float(len(text) * font.cell_width * scale)
            glyphs = font.glyphs
            default_adv = font.cell_width
            total = 0
            for ch in text:
                g = glyphs.get(ord(ch))
                total += g.dwidth if g is not None else default_adv
            return float(total * scale)

        glyphs = font.glyphs
        default_adv = font.cell_width
        total = 0

        for ch in text:
            code = ord(ch)
            if 0x20 <= code < 0x7F:
                g = glyphs.get(code)
                total += g.dwidth if g is not None else default_adv
            elif unicodedata.category(ch) in _ZERO_WIDTH_CATEGORIES:
                continue
            elif unicodedata.east_asian_width(ch) in _WIDE_EAST_ASIAN:
                total += 2 * default_adv
            else:
                g = glyphs.get(code)
                total += g.dwidth if g is not None else default_adv
        return float(total * scale)

    def line_height(self, style: Mapping[str, Any]) -> float:
        """Return the resolved CSS ``line-height`` in CSS pixels."""
        font, scale = self.font_and_scale(style)
        lh = style["line-height"]
        if lh == "normal":
            return float((font.ascent + font.descent) * scale)
        font_size = _font_size_from_style(style)
        if isinstance(lh, values.Number):
            return max(0.0, float(lh.value) * font_size)
        if isinstance(lh, (int, float)):
            return max(0.0, float(lh))
        if isinstance(lh, values.Percentage):
            return max(0.0, lh.value / 100.0 * font_size)
        if isinstance(lh, values.Calc):
            return max(0.0, float(lh.resolve(font_size)))
        return float((font.ascent + font.descent) * scale)

    def space_width(self, style: Mapping[str, Any]) -> float:
        """Return the advance width of a single space in CSS pixels."""
        font, scale = self.font_and_scale(style)
        g = font.glyphs.get(32)
        return float((g.dwidth if g is not None else font.cell_width) * scale)

    def font_metrics(self, style: Mapping[str, Any]) -> TextMetrics:
        """Return scaled font ascent, descent, and normal height in CSS pixels."""
        font, scale = self.font_and_scale(style)
        key = (font.cell_height, scale)
        cached = _FONT_METRICS_CACHE.get(key)
        if cached is not None:
            return cached
        ascent = float(font.ascent * scale)
        descent = float(font.descent * scale)
        metrics = TextMetrics(
            width=float(font.cell_width * scale),
            height=ascent + descent,
            ascent=ascent,
            descent=descent,
            x_height=_x_height(font, scale),
        )
        # Bounded: a hostile page can ask for any number of huge font
        # sizes (each its own scale), and this cache lives for the process.
        if len(_FONT_METRICS_CACHE) < 256:
            _FONT_METRICS_CACHE[key] = metrics
        return metrics

    def snap_inline(self, px: float) -> float:
        """Identity snapping for raster layout."""
        return float(px)

    def snap_block(self, px: float) -> float:
        """Identity snapping for raster layout."""
        return float(px)
