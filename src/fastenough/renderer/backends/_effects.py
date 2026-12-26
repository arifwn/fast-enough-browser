"""What the raster backend draws with shadows and clips by text (6d-2b).

Every function takes the :class:`~.raster.RasterBackend` it draws on. Blurred
coverage is cached by its shape, relative to the box or the pen, so that the
same card shadow on a thousand boxes is computed once. One ``draw`` call
spends at most :data:`SHADOW_BUDGET` pixels on shadows; the rest are left out,
which only a page made to be hostile reaches.
"""

from __future__ import annotations

import math
import threading
import unicodedata
from collections import OrderedDict
from collections.abc import Callable, Hashable, Iterator
from dataclasses import replace
from typing import TYPE_CHECKING

from fastenough.utils.progress import _Work

from ..display_list import (
    RGBA,
    DrawLine,
    DrawShadow,
    DrawText,
    DrawTextClip,
)
from ..fonts.bitmap import BitmapFont, load_spleen_font, parse_font_key
from ..geometry import Point, Radii, fit_radii
from ..vector import Mask, PathBuilder
from ._borders import _add_rounded_rect
from ._shadows import MAX_SIGMA, blur_coverage, box_coverage, radius_after_spread
from ._text_tt import tt_run_width

if TYPE_CHECKING:
    from .raster import RasterBackend

__all__ = ["SHADOW_BUDGET", "Effects"]

#: Pixels of shadow one ``draw`` call composites at most.
SHADOW_BUDGET = 60_000_000
#: A shadow no larger than this is computed whole, so that boxes that are
#: clipped differently share it.
_WHOLE = 1 << 20
_CACHE_BYTES = 8 << 20
_ZERO_WIDTH = frozenset({"Mn", "Me", "Cf"})
_WIDE = frozenset({"W", "F"})

Clip = tuple[int, int, int, int]


class _Cache:
    """Masks by key, least recently used first out."""

    def __init__(self) -> None:
        self.items: OrderedDict[Hashable, Mask] = OrderedDict()
        self.size = 0
        self.lock = threading.Lock()

    def get(self, key: Hashable) -> Mask | None:
        with self.lock:
            mask = self.items.get(key)
            if mask is not None:
                self.items.move_to_end(key)
            return mask

    def put(self, key: Hashable, mask: Mask) -> None:
        if mask.cost > _CACHE_BYTES // 4:
            return
        with self.lock:
            old = self.items.pop(key, None)
            if old is not None:
                self.size -= old.cost
            self.items[key] = mask
            self.size += mask.cost
            while self.size > _CACHE_BYTES:
                self.size -= self.items.popitem(last=False)[1].cost

    def clear(self) -> None:
        with self.lock:
            self.items.clear()
            self.size = 0


_CACHE = _Cache()


def _snap(v: float) -> int:
    return math.floor(v + 0.5)


def _intersect(a: Clip, b: Clip) -> Clip | None:
    x0, y0 = max(a[0], b[0]), max(a[1], b[1])
    x1, y1 = min(a[2], b[2]), min(a[3], b[3])
    return (x0, y0, x1, y1) if x1 > x0 and y1 > y0 else None


class Effects:
    """The state of the effects of one ``draw`` call."""

    def __init__(self, backend: RasterBackend, work: _Work | None) -> None:
        self.backend = backend
        self.work = work
        self.tick: Callable[[], object] | None = None if work is None else work.tick
        self.budget = SHADOW_BUDGET
        #: Blended spans by (what was there, coverage), for one colour.
        self.blends: dict[tuple, bytes] = {}

    # -- shapes -----------------------------------------------------------

    def _shape(self, x0: float, y0: float, x1: float, y1: float, radii, width, height):
        """Coverage rows of a rounded rectangle on a canvas."""
        blank = bytes(width)
        if x1 <= x0 or y1 <= y0:
            return [blank] * height
        if radii is None and isinstance(x0 + y0 + x1 + y1, int):
            left, right = max(0, min(width, x0)), max(0, min(width, x1))
            row = bytes(left) + b"\xff" * (right - left) + bytes(width - right)
            top, bottom = max(0, min(height, y0)), max(0, min(height, y1))
            return [blank] * top + [row] * (bottom - top) + [blank] * (height - bottom)
        painter = self.backend._painter(0, 0, (0, 0, width, height), self.work)
        if isinstance(x0 + y0 + x1 + y1, int):
            mask = painter.rounded(x0, y0, x1 - x0, y1 - y0, radii)
        else:
            builder = PathBuilder()
            _add_rounded_rect(
                builder, x0, y0, x1 - x0, y1 - y0, radii or ((0.0, 0.0),) * 4
            )
            mask = painter._fill(builder.build(), 0, 0, "nonzero", None)
        return _mask_rows(mask, width, height)

    # -- box shadows ------------------------------------------------------

    def shadow(self, cmd: DrawShadow, ox: float, oy: float, clip: Clip) -> None:
        if cmd.color[3] <= 0:
            return
        r = cmd.rect
        x0, y0 = _snap(r.x - ox), _snap(r.y - oy)
        width = _snap(r.right - ox) - x0
        height = _snap(r.bottom - oy) - y0
        if width <= 0 or height <= 0:
            return
        sigma = min(MAX_SIGMA, max(0.0, cmd.blur) / 2.0)
        reach = math.ceil(3.0 * sigma)
        dx, dy = cmd.offset.x, cmd.offset.y
        spread = -cmd.spread if cmd.inset else cmd.spread
        # The shadow's shape, or the hole of an inset one, from the box.
        sx0 = _snap(r.x - ox + dx - spread) - x0
        sy0 = _snap(r.y - oy + dy - spread) - y0
        sx1 = _snap(r.right - ox + dx + spread) - x0
        sy1 = _snap(r.bottom - oy + dy + spread) - y0
        box_radii = shape_radii = None
        if cmd.radii is not None:
            box_radii = fit_radii(cmd.radii, width, height)
            if sx1 > sx0 and sy1 > sy0 and box_radii is not None:
                if cmd.inset:
                    grown = tuple(
                        (max(0.0, h - cmd.spread), max(0.0, v - cmd.spread))
                        if h > 0.0 and v > 0.0
                        else (0.0, 0.0)
                        for h, v in box_radii
                    )
                else:
                    grown = tuple(
                        (
                            radius_after_spread(h, cmd.spread),
                            radius_after_spread(v, cmd.spread),
                        )
                        for h, v in box_radii
                    )
                shape_radii = fit_radii(grown, sx1 - sx0, sy1 - sy0)  # type: ignore[arg-type]
        if cmd.inset:
            full = (0, 0, width, height)
        else:
            full = (sx0 - reach, sy0 - reach, sx1 + reach, sy1 + reach)
            if sx1 <= sx0 or sy1 <= sy0:
                return
        visible = _intersect(
            full, (clip[0] - x0, clip[1] - y0, clip[2] - x0, clip[3] - y0)
        )
        if visible is None:
            return
        window = visible
        if (full[2] - full[0]) * (full[3] - full[1]) <= _WHOLE:
            window = full
        cost = (visible[2] - visible[0]) * (visible[3] - visible[1])
        if cost > self.budget:
            self.budget = 0
            return
        self.budget -= cost
        key = (
            "box",
            width,
            height,
            (sx0, sy0, sx1, sy1),
            box_radii,
            shape_radii,
            sigma,
            window,
            cmd.inset,
        )
        mask = _CACHE.get(key)
        if mask is None:
            mask = self._box_mask(
                window,
                (sx0, sy0, sx1, sy1),
                shape_radii,
                sigma,
                (width, height),
                box_radii,
                cmd.inset,
            )
            _CACHE.put(key, mask)
        self.blend(mask.translated(x0, y0), cmd.color, clip)

    def _box_mask(
        self,
        window: Clip,
        rect: Clip,
        radii: Radii | None,
        sigma: float,
        box: tuple[int, int],
        box_radii: Radii | None,
        inset: bool,
    ) -> Mask:
        wx0, wy0, wx1, wy1 = window
        width, height = wx1 - wx0, wy1 - wy0
        rows = box_coverage(
            window,
            rect,
            radii,
            sigma,
            self._shape,
            self.tick,
        )
        # The box itself, over the window: what an outer shadow leaves out
        # and an inset one stays inside.
        painter = self.backend._painter(0, 0, window, self.work)
        inside = painter.rounded(0, 0, box[0], box[1], box_radii)
        out: list[bytes] = []
        for j, row in enumerate(rows):
            if self.tick is not None and not j & 63:
                self.tick()
            y = wy0 + j
            runs = ()
            if inside is not None and inside.y <= y < inside.y + inside.height:
                runs = inside.rows[y - inside.y] or ()
            if inset:
                cut = bytearray(width)
                for rx, n, cov in runs:
                    at = inside.x + rx - wx0  # type: ignore[union-attr]
                    part = row[at : at + n]
                    if type(cov) is int and cov == 255:
                        cut[at : at + n] = part.translate(_INVERT)
                    else:
                        covs = cov if type(cov) is bytes else bytes((cov,)) * n
                        cut[at : at + n] = bytes(
                            [
                                ((255 - v) * c + 127) // 255
                                for v, c in zip(part, covs, strict=True)
                            ]
                        )
            else:
                cut = bytearray(row)
                for rx, n, cov in runs:
                    at = inside.x + rx - wx0  # type: ignore[union-attr]
                    if type(cov) is int and cov == 255:
                        cut[at : at + n] = bytes(n)
                    else:
                        covs = cov if type(cov) is bytes else bytes((cov,)) * n
                        cut[at : at + n] = bytes(
                            [
                                (v * (255 - c) + 127) // 255
                                for v, c in zip(cut[at : at + n], covs, strict=True)
                            ]
                        )
            out.append(bytes(cut))
        return Mask.from_bytes(wx0, wy0, width, height, b"".join(out))

    # -- compositing ------------------------------------------------------

    def blend(self, mask: Mask, color: RGBA, clip: Clip) -> None:
        """Source-over ``color`` through ``mask``; spans that repeat, as the
        sides of equal shadows on an even background do, are blended once."""
        cropped = mask.cropped(*clip)
        if cropped is not None:
            if len(self.blends) > 4096:
                self.blends.clear()
            self.backend._blend_mask(cropped, color, clip, self.blends)

    # -- text -------------------------------------------------------------

    def line_shadows(self, cmd: DrawLine, ox: float, oy: float, clip: Clip) -> None:
        for shadow in reversed(cmd.shadows):
            if shadow.color[3] <= 0:
                continue
            thick = max(1, _snap(cmd.thickness))
            x0 = _snap(cmd.start.x - ox + shadow.offset.x)
            x1 = _snap(cmd.end.x - ox + shadow.offset.x)
            y0 = _snap(cmd.start.y - oy - thick * 0.5 + shadow.offset.y)
            sigma = min(MAX_SIGMA, max(0.0, shadow.blur) / 2.0)
            if sigma <= 0.0:
                self.backend._fill_rect_clipped(
                    x0, y0, x1, y0 + thick, shadow.color, clip
                )
                continue
            reach = math.ceil(3.0 * sigma)
            window = _intersect(
                (x0 - reach, y0 - reach, x1 + reach, y0 + thick + reach), clip
            )
            if window is None:
                continue
            cost = (window[2] - window[0]) * (window[3] - window[1])
            if cost > self.budget:
                self.budget = 0
                return
            self.budget -= cost
            rows = box_coverage(
                window, (x0, y0, x1, y0 + thick), None, sigma, self._shape, self.tick
            )
            mask = Mask.from_bytes(
                window[0],
                window[1],
                window[2] - window[0],
                window[3] - window[1],
                b"".join(rows),
            )
            self.blend(mask, shadow.color, clip)

    def text_shadows(
        self,
        cmd: DrawText,
        ox: float,
        oy: float,
        clip: Clip,
        fonts: dict[int, BitmapFont],
    ) -> None:
        if not cmd.text:
            return
        backend = self.backend
        for shadow in reversed(cmd.shadows):
            if shadow.color[3] <= 0:
                continue
            origin = Point(
                cmd.origin.x + shadow.offset.x, cmd.origin.y + shadow.offset.y
            )
            sigma = min(MAX_SIGMA, max(0.0, shadow.blur) / 2.0)
            moved = replace(cmd, origin=origin, color=shadow.color, shadows=())
            if sigma <= 0.0:
                backend._draw_text(moved, ox, oy, clip, fonts)
            else:
                self._blurred_text(moved, sigma, ox, oy, clip, fonts)

    def _blurred_text(
        self,
        cmd: DrawText,
        sigma: float,
        ox: float,
        oy: float,
        clip: Clip,
        fonts: dict[int, BitmapFont],
    ) -> None:
        if cmd.font.key.startswith("spleen-"):
            bundled_h, scale = parse_font_key(cmd.font.key)
            font = fonts.get(bundled_h)
            if font is None:
                font = fonts[bundled_h] = load_spleen_font(bundled_h)
            zoomed = scale * cmd.font.zoom
            pad = math.ceil(8 * zoomed)
            top = -math.ceil((font.ascent + 2) * zoomed) - math.ceil(3.0 * sigma)
            bottom = math.ceil((font.descent + 2) * zoomed) + math.ceil(3.0 * sigma)
            run_w = _run_width(cmd, font, zoomed)
        else:
            tt_font = self.backend._resolve_tt_font(cmd.font.key)
            size = max(0.0, cmd.font.size)
            if size <= 0.0:
                return
            tscale = size / tt_font.units_per_em
            pad = math.ceil(size * 0.5) + 4
            top = (
                -math.ceil(max(size, tt_font.ascender * tscale))
                - 4
                - math.ceil(3.0 * sigma)
            )
            bottom = (
                math.ceil(max(size, -tt_font.descender * tscale))
                + 4
                + math.ceil(3.0 * sigma)
            )
            run_w = tt_run_width(cmd, tt_font)
        bx = _snap(cmd.origin.x - ox)
        by = _snap(cmd.origin.y - oy)
        reach = math.ceil(3.0 * sigma)
        if by + bottom <= clip[1] or by + top >= clip[3]:
            return
        right = pad + math.ceil(run_w) + reach
        full = (-pad - reach, top, right, bottom)
        visible = _intersect(
            full, (clip[0] - bx, clip[1] - by, clip[2] - bx, clip[3] - by)
        )
        if visible is None:
            return
        cost = (visible[2] - visible[0]) * (visible[3] - visible[1])
        if cost > self.budget:
            self.budget = 0
            return
        self.budget -= cost
        whole = (full[2] - full[0]) * (full[3] - full[1]) <= _WHOLE
        window = full if whole else visible
        key = (
            "text",
            cmd.font.key,
            cmd.font.weight,
            cmd.font.style,
            cmd.font.zoom,
            cmd.text,
            cmd.letter_spacing,
            sigma,
            window,
        )
        mask = _CACHE.get(key)
        if mask is None:
            # Ink up to the blur's reach outside the window shows in it.
            x0, y0 = window[0] - reach, window[1] - reach
            width = window[2] - window[0] + 2 * reach
            height = window[3] - window[1] + 2 * reach
            opaque = replace(
                cmd, origin=Point(float(-x0), float(-y0)), color=(0, 0, 0, 255)
            )
            alpha = self._coverage((opaque,), width, height, 0.0, 0.0, fonts)
            rows = blur_coverage(alpha, sigma, self.tick)
            data = b"".join(
                row[reach : width - reach] for row in rows[reach : height - reach]
            )
            mask = Mask.from_bytes(
                window[0],
                window[1],
                window[2] - window[0],
                window[3] - window[1],
                data,
            )
            _CACHE.put(key, mask)
        self.blend(mask.translated(bx, by), cmd.color, clip)

    def _coverage(
        self,
        commands: tuple[DrawText | DrawLine, ...],
        width: int,
        height: int,
        ox: float,
        oy: float,
        fonts: dict[int, BitmapFont],
    ) -> list[bytes]:
        """Coverage rows of text and lines drawn opaque on an empty canvas."""
        scratch = type(self.backend)(
            width,
            height,
            (0, 0, 0, 0),
            self.backend.path_rasterizer,
            fonts=self.backend._explicit_fonts,
        )
        whole = (0, 0, width, height)
        for cmd in commands:
            if self.tick is not None:
                self.tick()
            if isinstance(cmd, DrawText):
                scratch._draw_text(
                    replace(cmd, color=(0, 0, 0, 255), shadows=()),
                    ox,
                    oy,
                    whole,
                    fonts,
                    tick=self.tick,
                )
            else:
                thick = max(1, _snap(cmd.thickness))
                y0 = _snap(cmd.start.y - oy - thick * 0.5)
                scratch._fill_rect_clipped(
                    _snap(cmd.start.x - ox),
                    y0,
                    _snap(cmd.end.x - ox),
                    y0 + thick,
                    (0, 0, 0, 255),
                    whole,
                )
        alpha = bytes(scratch.rgba[3::4])
        return [alpha[y * width : (y + 1) * width] for y in range(height)]

    # -- background-clip: text --------------------------------------------

    def text_clip(
        self,
        cmd: DrawTextClip,
        ox: float,
        oy: float,
        clip: Clip,
        fonts: dict[int, BitmapFont],
        content: Callable[[object, Clip], None],
    ) -> None:
        """Draw ``content`` and take it back where the mask does not cover."""
        bounds = _content_bounds(cmd, ox, oy, clip)
        if bounds is None:
            return
        x0, y0, x1, y1 = bounds
        cover = self._coverage(cmd.mask, x1 - x0, y1 - y0, ox + x0, oy + y0, fonts)
        if not any(map(any, cover)):
            return
        rgba = self.backend.rgba
        stride = self.backend.width * 4
        saved = [
            bytes(rgba[y * stride + x0 * 4 : y * stride + x1 * 4])
            for y in range(y0, y1)
        ]
        drawn = False
        try:
            for command in cmd.content:
                content(command, bounds)
            drawn = True
        finally:
            # Cancelled half way, the command leaves nothing behind.
            blank = bytes(x1 - x0)
            for y, row, old in zip(range(y0, y1), cover, saved, strict=True):
                _restore(rgba, y * stride + x0 * 4, row if drawn else blank, old)


_INVERT = bytes(range(255, -1, -1))


def _restore(rgba: bytearray, start: int, cover: bytes, old: bytes) -> None:
    """Keep what was drawn over ``old`` only as far as ``cover`` says."""
    from .raster import _mix_back

    if not any(cover):
        rgba[start : start + len(old)] = old
    else:
        _mix_back(rgba, start, cover, old)


def _content_bounds(cmd: DrawTextClip, ox: float, oy: float, clip: Clip) -> Clip | None:
    """The part of ``clip`` that the content of a text clip can paint."""
    bounds: list[Clip] = []
    for command in cmd.content:
        rect = getattr(command, "rect", None) or getattr(command, "clip_rect", None)
        if rect is None:
            return clip
        bounds.append(
            (
                _snap(rect.x - ox),
                _snap(rect.y - oy),
                _snap(rect.right - ox),
                _snap(rect.bottom - oy),
            )
        )
    if not bounds:
        return None
    union = (
        min(b[0] for b in bounds),
        min(b[1] for b in bounds),
        max(b[2] for b in bounds),
        max(b[3] for b in bounds),
    )
    return _intersect(union, clip)


def _run_width(cmd: DrawText, font: BitmapFont, scale: float) -> float:
    total = 0.0
    spacing = cmd.letter_spacing
    for ch in _characters(cmd.text):
        if ch is None:
            total += 2 * font.cell_width * scale + spacing
        else:
            total += font.glyphs.get(ord(ch), font.replacement_glyph).dwidth * scale
            total += spacing
    return max(0.0, min(total, 1e7))


def _characters(text: str) -> Iterator[str | None]:
    """The advancing characters of ``text``, ``None`` for a wide one."""
    for ch in text:
        if ord(ch) >= 0x7F or ord(ch) < 0x20:
            if unicodedata.category(ch) in _ZERO_WIDTH:
                continue
            if unicodedata.east_asian_width(ch) in _WIDE:
                yield None
                continue
        yield ch


def _mask_rows(mask: Mask | None, width: int, height: int) -> list[bytes]:
    blank = bytes(width)
    rows = [blank] * height
    if mask is None:
        return rows
    for ry, runs in enumerate(mask.rows):
        y = mask.y + ry
        if not runs or not 0 <= y < height:
            continue
        line = bytearray(width)
        for x, n, cov in runs:
            at = mask.x + x
            line[at : at + n] = cov if type(cov) is bytes else bytes((cov,)) * n
        rows[y] = bytes(line)
    return rows
