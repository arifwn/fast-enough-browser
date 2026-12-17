"""``RasterBackend``: deterministic software rasterizer into an RGBA ``bytearray``.

Consumes a :class:`~fastenough.renderer.display_list.DisplayList` and writes
straight (non-premultiplied) 8-bit RGBA pixels into ``buf.rgba``.

Coordinate and rasterization rules:

- **Pixel snapping**: edge coordinates (after subtracting scroll ``offset``)
  are snapped with ``math.floor(v + 0.5)``.
- **Clipping**: every command is clipped to the intersection of the buffer
  bounds and the active :class:`PushClip` / :class:`PopClip` stack before any
  pixel loop runs, so off-screen boxes of arbitrary size (e.g. ``1e9px``)
  cost O(1).
- **Alpha blending**: opaque fills use ``bytearray`` slice assignment of a
  pre-built row pattern; translucent fills blend source-over in pure integer
  arithmetic with no floating point in per-pixel loops.
- **Borders**: square boxes whose sides are solid and whose adjacent sides
  have one colour are drawn as rectangles, top and bottom sides covering the
  corners. Every other border (other styles, two colours meeting at a corner,
  rounded corners) is built from coverage masks of the ``path_rasterizer``;
  ``backends/_borders.py`` describes what each style looks like.
- **Rounded corners**: a rounded ``FillRect`` is a filled path. An image with
  radii is drawn as usual and then taken back, in proportion to the missing
  coverage, on the pixels outside the rounded rectangle. A ``PushClip`` with
  ``radii`` works the same way for everything drawn until its ``PopClip``: the
  pixels outside the curve are saved at the push and mixed back at the pop, so
  only the corners cost anything, and clips nest.
- **Opacity groups** (``PushGroup`` / ``PopGroup``, step 6d-2c): one pass over
  the list works out each group's bounds (generous, never short). A group is
  drawn into a transparent layer of the bounds, the clip and the buffer, which
  is blended source-over with the group's alpha when it ends, in runs of one
  colour; the arithmetic is that of :func:`_blend_pixels`. A group that cannot
  overlap itself (one simple command, or text and lines of one colour) has no
  layer and its alpha is multiplied into the colours, to the same pixels.
  Layers alive at once are held to ``LAYER_BUDGET`` pixels, and a group past
  that is drawn faded command by command (images, gradients and paths are
  then not faded). A group that shows nothing is skipped with what is inside.
- **Gradients and shadows**: gradient pixels are computed, not resampled
  (``_gradients.py``); box and text shadows are blurred coverage masks
  (``_shadows.py``, ``_effects.py``), and ``background-clip: text`` takes the
  content back outside the glyphs (ADR 0024).
- **Text**: glyphs from the bundled Spleen bitmap font are blitted from cached
  per-row horizontal bit spans at the baseline, with synthetic bold (each row
  smeared right by one stroke width: one font pixel up to the 24px font, two
  at 32px, four at 64px) and synthetic italic (each glyph row
  ``r`` shifted right by ``((glyph.y_offset + glyph.height - r) // 4) * scale``,
  matching ``(ascent - row) // 4`` for full-height glyphs).
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from itertools import chain

from fastenough.utils.progress import _stride, _Work

from ..display_list import (
    RGBA,
    DisplayList,
    DrawBorder,
    DrawGradient,
    DrawImage,
    DrawLine,
    DrawPath,
    DrawShadow,
    DrawText,
    DrawTextClip,
    DrawTiledImage,
    FillCanvas,
    FillRect,
    PopClip,
    PopGroup,
    PushClip,
    PushGroup,
)
from ..fonts.bitmap import BitmapFont, BitmapGlyph, load_spleen_font, parse_font_key
from ..geometry import Radii, Rect, fit_radii
from ..images import Image
from ..images.scale import _resample_region
from ..vector import (
    BuiltinPathRasterizer,
    Mask,
    Path,
    PathRasterizer,
    Stroke,
    Transform,
    check_mask,
)
from ._borders import Painter, border_layers, normalize_side
from ._effects import Effects
from ._gradients import gradient_pixels

__all__ = ["RasterBackend"]

_NO_BORDER_STYLES = frozenset({"none", "hidden"})
_ZERO_WIDTH_CATEGORIES = frozenset({"Mn", "Me", "Cf"})
_WIDE_EAST_ASIAN = frozenset({"W", "F"})
_GlyphSpans = tuple[tuple[tuple[int, int], ...], ...]
_GLYPH_SPAN_CACHE: dict[tuple[int, int, int, bool], _GlyphSpans] = {}


def _snap(v: float) -> int:
    return math.floor(v + 0.5)


def _glyph_spans(
    bundled_h: int,
    glyph: BitmapGlyph,
    scale: int,
    bold: bool,
) -> _GlyphSpans:
    """Return cached scaled horizontal ``(x0, x1)`` bit runs per glyph row."""
    cache_key = (bundled_h, glyph.encoding, scale, bold)
    cached = _GLYPH_SPAN_CACHE.get(cache_key)
    if cached is not None:
        return cached

    # Synthetic bold smears each glyph right by one stroke width, which in
    # Spleen grows with the size (1 font pixel up to 24px, 2 at 32px, 4 at
    # 64px), so bold stays visible on the large bundled sizes.
    smear = max(1, bundled_h // 16) if bold else 0
    ew = glyph.width + smear
    row_runs: list[tuple[tuple[int, int], ...]] = []
    for raw_bits in glyph.rows:
        bits = raw_bits
        for k in range(1, smear + 1):
            bits |= raw_bits << k
        if bits == 0:
            row_runs.append(())
            continue
        runs: list[tuple[int, int]] = []
        x = 0
        while x < ew:
            bit_pos = ew - 1 - x
            if (bits >> bit_pos) & 1:
                x0 = x
                x += 1
                while x < ew and ((bits >> (ew - 1 - x)) & 1):
                    x += 1
                runs.append((x0 * scale, x * scale))
            else:
                x += 1
        row_runs.append(tuple(runs))

    result = tuple(row_runs)
    _GLYPH_SPAN_CACHE[cache_key] = result
    return result


def _blit_row(
    dst: bytearray,
    d_start: int,
    row_slice: bytes | bytearray,
    rw: int,
    opaque_alpha: bytes,
) -> None:
    """Blit or source-over blend ``rw`` RGBA pixels from ``row_slice`` into ``dst``."""
    row_bytes = rw * 4
    if row_slice[3::4] == opaque_alpha:
        dst[d_start : d_start + row_bytes] = row_slice
        return
    for px in range(rw):
        sp = px * 4
        sa = row_slice[sp + 3]
        if sa == 0:
            continue
        dp = d_start + px * 4
        sr = row_slice[sp]
        sg = row_slice[sp + 1]
        sb = row_slice[sp + 2]
        if sa == 255:
            dst[dp] = sr
            dst[dp + 1] = sg
            dst[dp + 2] = sb
            dst[dp + 3] = 255
            continue
        da = dst[dp + 3]
        if da == 0:
            dst[dp] = sr
            dst[dp + 1] = sg
            dst[dp + 2] = sb
            dst[dp + 3] = sa
        elif da == 255:
            inv_sa = 255 - sa
            dst[dp] = (sr * sa + dst[dp] * inv_sa + 127) // 255
            dst[dp + 1] = (sg * sa + dst[dp + 1] * inv_sa + 127) // 255
            dst[dp + 2] = (sb * sa + dst[dp + 2] * inv_sa + 127) // 255
        else:
            inv_sa = 255 - sa
            da_inv = da * inv_sa
            sa_255 = sa * 255
            out_a_255 = sa_255 + da_inv
            half = out_a_255 >> 1
            dst[dp] = (sr * sa_255 + dst[dp] * da_inv + half) // out_a_255
            dst[dp + 1] = (sg * sa_255 + dst[dp + 1] * da_inv + half) // out_a_255
            dst[dp + 2] = (sb * sa_255 + dst[dp + 2] * da_inv + half) // out_a_255
            dst[dp + 3] = (out_a_255 + 127) // 255


def _mix_back(rgba: bytearray, start: int, cover: bytes, old: bytes) -> None:
    """Keep ``cover``/255 of what was drawn over ``old``, pixel by pixel."""
    for i, c in enumerate(cover):
        p = start + i * 4
        o = i * 4
        if c == 255:
            continue
        if c == 0:
            rgba[p : p + 4] = old[o : o + 4]
            continue
        keep = rgba[p + 3] * c
        back = old[o + 3] * (255 - c)
        alpha = keep + back
        if not alpha:
            rgba[p : p + 4] = old[o : o + 4]
            continue
        half = alpha // 2
        for k in range(3):
            rgba[p + k] = (rgba[p + k] * keep + old[o + k] * back + half) // alpha
        rgba[p + 3] = (alpha + 127) // 255


def _slices(
    display_list: DisplayList, work: _Work, listed: list[object] | None = None
) -> Iterator[list[object]]:
    """The commands in pieces, with a report after each.

    Looping over them through ``chain`` costs nothing per command.
    """
    commands = list(display_list) if listed is None else listed
    size = _stride(32)
    for first in range(0, len(commands), size):
        part = commands[first : first + size]
        yield part
        work.step(first + len(part))


_DEFAULT_PATH_RASTERIZER: BuiltinPathRasterizer | None = None


def _default_path_rasterizer() -> BuiltinPathRasterizer:
    global _DEFAULT_PATH_RASTERIZER
    if _DEFAULT_PATH_RASTERIZER is None:
        _DEFAULT_PATH_RASTERIZER = BuiltinPathRasterizer()
    return _DEFAULT_PATH_RASTERIZER


def _blend_pixels(
    rgba: bytearray, idx: int, cover: bytes, sr: int, sg: int, sb: int, sa: int
) -> None:
    """Source-over blend colour ``(sr, sg, sb, sa)`` scaled by each coverage byte, from byte ``idx``."""
    for c in cover:
        if c:
            a = sa if c == 255 else (sa * c + 127) // 255
            if a:
                da = rgba[idx + 3]
                if a == 255:
                    rgba[idx] = sr
                    rgba[idx + 1] = sg
                    rgba[idx + 2] = sb
                    rgba[idx + 3] = 255
                elif da == 255:
                    inv = 255 - a
                    rgba[idx] = (sr * a + rgba[idx] * inv + 127) // 255
                    rgba[idx + 1] = (sg * a + rgba[idx + 1] * inv + 127) // 255
                    rgba[idx + 2] = (sb * a + rgba[idx + 2] * inv + 127) // 255
                elif da == 0:
                    rgba[idx] = sr
                    rgba[idx + 1] = sg
                    rgba[idx + 2] = sb
                    rgba[idx + 3] = a
                else:
                    da_inv = da * (255 - a)
                    out_a_255 = a * 255 + da_inv
                    half = out_a_255 >> 1
                    rgba[idx] = (sr * a * 255 + rgba[idx] * da_inv + half) // out_a_255
                    rgba[idx + 1] = (
                        sg * a * 255 + rgba[idx + 1] * da_inv + half
                    ) // out_a_255
                    rgba[idx + 2] = (
                        sb * a * 255 + rgba[idx + 2] * da_inv + half
                    ) // out_a_255
                    rgba[idx + 3] = (out_a_255 + 127) // 255
        idx += 4


# -- transparency groups (step 6d-2c) -----------------------------------------

#: Pixels of all layers alive at once, at most (a layer is 4 bytes a pixel);
#: groups past it are not made into a layer but drawn with their alpha
#: multiplied into each command, which is exact unless commands overlap.
LAYER_BUDGET = 24_000_000
#: Whether a group of commands that cannot overlap skips the layer. A test
#: turns it off to see that both ways give the same pixels.
_FAST_GROUPS = True
_RUN = re.compile(rb"(.{4})\1*", re.DOTALL)


def _over(src: bytes, dst: bytes, a: int) -> bytes:
    """The straight RGBA ``src`` colour at alpha ``a`` over ``dst``: the blend of
    :func:`_blend_pixels`, for one pixel."""
    sr, sg, sb = src[0], src[1], src[2]
    if a == 255:
        return bytes((sr, sg, sb, 255))
    da = dst[3]
    if da == 255:
        inv = 255 - a
        return bytes(
            (
                (sr * a + dst[0] * inv + 127) // 255,
                (sg * a + dst[1] * inv + 127) // 255,
                (sb * a + dst[2] * inv + 127) // 255,
                255,
            )
        )
    if da == 0:
        return bytes((sr, sg, sb, a))
    da_inv = da * (255 - a)
    total = a * 255 + da_inv
    half = total >> 1
    return bytes(
        (
            (sr * a * 255 + dst[0] * da_inv + half) // total,
            (sg * a * 255 + dst[1] * da_inv + half) // total,
            (sb * a * 255 + dst[2] * da_inv + half) // total,
            (total + 127) // 255,
        )
    )


def _fade(color: RGBA, alpha: int) -> RGBA:
    """``color`` with its alpha scaled by ``alpha`` / 255."""
    return (color[0], color[1], color[2], (color[3] * alpha + 127) // 255)


def _faded(cmd: object, alpha: int) -> object:
    """``cmd`` drawn with ``alpha`` / 255 of its opacity, where that is just a
    colour (images, gradients and paths are drawn as they are)."""
    kind = type(cmd)
    if kind is FillRect or kind is DrawShadow or kind is DrawPath:
        return replace(cmd, color=_fade(cmd.color, alpha))  # type: ignore[type-var,attr-defined]
    if kind is DrawText or kind is DrawLine:
        return replace(  # type: ignore[type-var]
            cmd,
            color=_fade(cmd.color, alpha),  # type: ignore[attr-defined]
            shadows=tuple(
                replace(sh, color=_fade(sh.color, alpha))
                for sh in cmd.shadows  # type: ignore[attr-defined]
            ),
        )
    if kind is DrawBorder:
        return replace(  # type: ignore[type-var]
            cmd,
            colors=tuple(  # type: ignore[attr-defined]
                None if c is None else _fade(c, alpha)
                for c in cmd.colors  # type: ignore[attr-defined]
            ),
        )
    return cmd


@dataclass(slots=True)
class _Group:
    """What the backend works out about one :class:`PushGroup` before drawing."""

    opacity: float
    #: Page rectangle that can hold what the group draws, ``None`` when it is
    #: not known (the group fills what is visible).
    bounds: tuple[float, float, float, float] | None = None
    #: Commands drawn inside, the nested groups' included, and groups inside.
    commands: int = 0
    inner: int = 0
    #: Commands that are not groups, directly inside.
    direct: int = 0
    #: Every direct command is one that a colour's alpha can stand in for.
    simple: bool = True
    #: Every direct command is text or a line, in these colours.
    colors: set | None = None
    #: The group holds nothing but one group: the two are one with the product.
    wraps: bool = False

    @property
    def cannot_overlap(self) -> bool:
        """One simple command, or text and lines of one colour, nothing else."""
        if self.inner or not self.simple or not self.direct:
            return False
        return self.direct == 1 or (self.colors is not None and len(self.colors) == 1)


def _union(
    a: tuple[float, float, float, float] | None,
    b: tuple[float, float, float, float] | None,
    a_known: bool,
) -> tuple[float, float, float, float] | None:
    """``a`` and ``b`` together (``None`` is everything), where ``a_known`` is
    false while nothing has been added."""
    if not a_known:
        return b
    if a is None or b is None:
        return None
    return (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))


def _command_bounds(cmd: object) -> tuple[float, float, float, float] | None:
    """A page rectangle that holds everything ``cmd`` draws (``None``: unknown).

    Generous, never short: text is as wide as a line of wide characters.
    """
    kind = type(cmd)
    if kind is FillRect or kind is DrawBorder:
        r = cmd.rect  # type: ignore[attr-defined]
        return (r.x - 1.0, r.y - 1.0, r.right + 1.0, r.bottom + 1.0)
    if kind is DrawText:
        size = cmd.font.size  # type: ignore[attr-defined]
        advance = 1.2 * size + abs(cmd.letter_spacing or 0.0)  # type: ignore[attr-defined]
        width = len(cmd.text) * advance + size  # type: ignore[attr-defined]
        o = cmd.origin  # type: ignore[attr-defined]
        box = (o.x - size, o.y - 1.5 * size, o.x + width, o.y + size)
        return _with_shadows(box, cmd.shadows)  # type: ignore[attr-defined]
    if kind is DrawLine:
        a, b = cmd.start, cmd.end  # type: ignore[attr-defined]
        t = cmd.thickness + 2.0  # type: ignore[attr-defined]
        box = (
            min(a.x, b.x) - t,
            min(a.y, b.y) - t,
            max(a.x, b.x) + t,
            max(a.y, b.y) + t,
        )
        return _with_shadows(box, cmd.shadows)  # type: ignore[attr-defined]
    if kind is DrawImage:
        r = cmd.clip_rect or cmd.rect  # type: ignore[attr-defined]
        i = cmd.rect  # type: ignore[attr-defined]
        return (
            max(r.x, i.x) - 1.0,
            max(r.y, i.y) - 1.0,
            min(r.right, i.right) + 1.0,
            min(r.bottom, i.bottom) + 1.0,
        )
    if kind is DrawTiledImage or kind is DrawGradient:
        r = cmd.clip_rect  # type: ignore[attr-defined]
        return (
            None if r is None else (r.x - 1.0, r.y - 1.0, r.right + 1.0, r.bottom + 1.0)
        )
    if kind is DrawShadow:
        r = cmd.rect  # type: ignore[attr-defined]
        o = cmd.offset  # type: ignore[attr-defined]
        grow = 2.0 * cmd.blur + abs(cmd.spread) + 2.0  # type: ignore[attr-defined]
        if cmd.inset:  # type: ignore[attr-defined]
            return (r.x - 1.0, r.y - 1.0, r.right + 1.0, r.bottom + 1.0)
        return (
            r.x + o.x - grow,
            r.y + o.y - grow,
            r.right + o.x + grow,
            r.bottom + o.y + grow,
        )
    if kind is DrawTextClip:
        found: tuple[float, float, float, float] | None = None
        known = False
        for part in cmd.mask:  # type: ignore[attr-defined]
            found = _union(found, _command_bounds(part), known)
            known = True
        return found if known else (0.0, 0.0, 0.0, 0.0)
    return None


def _with_shadows(
    box: tuple[float, float, float, float], shadows: tuple
) -> tuple[float, float, float, float]:
    for sh in shadows:
        grow = 2.0 * sh.blur + 2.0
        box = (
            min(box[0], box[0] + sh.offset.x - grow),
            min(box[1], box[1] + sh.offset.y - grow),
            max(box[2], box[2] + sh.offset.x + grow),
            max(box[3], box[3] + sh.offset.y + grow),
        )
    return box


def _plan_groups(commands: list[object]) -> list[_Group]:
    """The :class:`_Group` of every ``PushGroup``, in the order they occur."""
    plans: list[_Group] = []
    open_groups: list[tuple[_Group, int, int]] = []
    seen: list[bool] = []  # whether something was drawn in each open group
    for at, cmd in enumerate(commands):
        kind = type(cmd)
        if kind is PushGroup:
            group = _Group(cmd.opacity)
            plans.append(group)
            open_groups.append((group, len(plans), at))
            seen.append(False)
            continue
        if kind is PopGroup:
            if not open_groups:
                continue
            group, mark, start = open_groups.pop()
            seen.pop()
            group.commands = at - start - 1
            group.inner = len(plans) - mark
            group.wraps = group.direct == 0 and group.inner == 1
            if group.direct == 0 and group.inner == 0:
                group.bounds = (0.0, 0.0, 0.0, 0.0)
            if open_groups:
                outer = open_groups[-1][0]
                outer.bounds = _union(outer.bounds, group.bounds, seen[-1])
                seen[-1] = True
                outer.simple = False
            continue
        if not open_groups:
            continue
        if kind is PushClip or kind is PopClip:
            continue
        group = open_groups[-1][0]
        group.direct += 1
        group.bounds = _union(group.bounds, _command_bounds(cmd), seen[-1])
        seen[-1] = True
        if kind not in _SIMPLE or getattr(cmd, "shadows", None):
            group.simple = False
        if kind is DrawText or kind is DrawLine:
            if group.direct == 1:
                group.colors = set()
            if group.colors is not None:
                group.colors.add(cmd.color)  # type: ignore[attr-defined]
        else:
            group.colors = None
    return plans


_SIMPLE = frozenset({FillRect, DrawShadow, DrawText, DrawLine})
_STRUCTURE = frozenset({PushClip, PopClip, PushGroup, PopGroup})


class RasterBackend:
    """Software RGBA rasterizer consuming :class:`DisplayList`s."""

    __slots__ = ("height", "path_rasterizer", "rgba", "width")

    def __init__(
        self,
        width: int,
        height: int,
        background: RGBA = (255, 255, 255, 255),
        path_rasterizer: PathRasterizer | None = None,
    ) -> None:
        if width < 0 or height < 0:
            raise ValueError(
                f"RasterBackend dimensions must be >= 0, got {width}x{height}"
            )
        self.width = int(width)
        self.height = int(height)
        bg = bytes(background)
        if len(bg) != 4:
            raise ValueError(f"background must be a 4-tuple RGBA, got {background!r}")
        self.rgba = bytearray(bg * (self.width * self.height))
        #: Fills and strokes paths (ADR 0022); the built-in one, shared so that
        #: its mask cache serves every backend, unless the caller gives another.
        self.path_rasterizer: PathRasterizer = (
            path_rasterizer
            if path_rasterizer is not None
            else _default_path_rasterizer()
        )

    def to_image(self) -> Image:
        """Return a snapshot of the raster buffer as an immutable :class:`Image`."""
        return Image(self.width, self.height, bytes(self.rgba))

    def _fill_rect_clipped(
        self,
        x0: int,
        y0: int,
        x1: int,
        y1: int,
        color: RGBA,
        clip: tuple[int, int, int, int],
    ) -> None:
        cx0, cy0, cx1, cy1 = clip
        x0 = max(x0, cx0)
        y0 = max(y0, cy0)
        x1 = min(x1, cx1)
        y1 = min(y1, cy1)
        if x1 <= x0 or y1 <= y0:
            return

        sr, sg, sb, sa = color
        if sa <= 0:
            return

        rgba = self.rgba
        stride = self.width * 4
        span_px = x1 - x0

        if sa >= 255:
            row_bytes = bytes((sr, sg, sb, 255)) * span_px
            byte_len = span_px * 4
            row_offset = x0 * 4
            for y in range(y0, y1):
                start = y * stride + row_offset
                rgba[start : start + byte_len] = row_bytes
            return

        inv_sa = 255 - sa
        sr_sa = sr * sa
        sg_sa = sg * sa
        sb_sa = sb * sa
        sr_sa_255 = sr_sa * 255
        sg_sa_255 = sg_sa * 255
        sb_sa_255 = sb_sa * 255
        sa_255 = sa * 255

        for y in range(y0, y1):
            base = y * stride + x0 * 4
            end = base + span_px * 4
            idx = base
            while idx < end:
                da = rgba[idx + 3]
                if da == 255:
                    rgba[idx] = (sr_sa + rgba[idx] * inv_sa + 127) // 255
                    rgba[idx + 1] = (sg_sa + rgba[idx + 1] * inv_sa + 127) // 255
                    rgba[idx + 2] = (sb_sa + rgba[idx + 2] * inv_sa + 127) // 255
                elif da == 0:
                    rgba[idx] = sr
                    rgba[idx + 1] = sg
                    rgba[idx + 2] = sb
                    rgba[idx + 3] = sa
                else:
                    da_inv = da * inv_sa
                    out_a_255 = sa_255 + da_inv
                    half = out_a_255 >> 1
                    rgba[idx] = (sr_sa_255 + rgba[idx] * da_inv + half) // out_a_255
                    rgba[idx + 1] = (
                        sg_sa_255 + rgba[idx + 1] * da_inv + half
                    ) // out_a_255
                    rgba[idx + 2] = (
                        sb_sa_255 + rgba[idx + 2] * da_inv + half
                    ) // out_a_255
                    rgba[idx + 3] = (out_a_255 + 127) // 255
                idx += 4

    def _draw_text(
        self,
        cmd: DrawText,
        ox: float,
        oy: float,
        clip: tuple[int, int, int, int],
        fonts: dict[int, BitmapFont],
    ) -> None:
        if cmd.color[3] <= 0 or not cmd.text:
            return
        bundled_h, scale = parse_font_key(cmd.font.key)
        font = fonts.get(bundled_h)
        if font is None:
            font = load_spleen_font(bundled_h)
            fonts[bundled_h] = font

        cx0, cy0, cx1, cy1 = clip
        if cx1 <= cx0 or cy1 <= cy0:
            return

        bx = _snap(cmd.origin.x - ox)
        by = _snap(cmd.origin.y - oy)
        if (
            by - (font.ascent + 2) * scale >= cy1
            or by + (font.descent + 2) * scale <= cy0
        ):
            return

        bold = cmd.font.weight >= 600
        italic = cmd.font.style in ("italic", "oblique")
        cursor_x = bx
        color = cmd.color
        default_glyph = font.replacement_glyph
        glyphs = font.glyphs
        # The integer 0 keeps the pen on whole pixels.
        spacing = cmd.letter_spacing or 0

        for ch in cmd.text:
            code = ord(ch)
            if code >= 0x7F or code < 0x20:
                if unicodedata.category(ch) in _ZERO_WIDTH_CATEGORIES:
                    continue
                is_wide = unicodedata.east_asian_width(ch) in _WIDE_EAST_ASIAN
            else:
                is_wide = False

            glyph = glyphs.get(code, default_glyph)
            adv = (2 * font.cell_width if is_wide else glyph.dwidth) * scale
            top_rel = glyph.y_offset + glyph.height
            gx_base = cursor_x + glyph.x_offset * scale
            if spacing:
                gx_base = _snap(gx_base)
            shear_max = (max(0, top_rel) // 4) * scale if italic else 0

            if gx_base + (glyph.width + 1) * scale + shear_max <= cx0:
                cursor_x += adv + spacing
                continue
            if gx_base - shear_max >= cx1:
                if spacing >= 0.0:
                    break
                cursor_x += adv + spacing
                continue

            row_spans = _glyph_spans(bundled_h, glyph, scale, bold)
            gy_top = by - top_rel * scale
            for r, spans in enumerate(row_spans):
                if not spans:
                    continue
                ry0 = gy_top + r * scale
                ry1 = ry0 + scale
                if ry1 <= cy0 or ry0 >= cy1:
                    continue
                shear = ((top_rel - r) // 4) * scale if italic else 0
                rx_base = gx_base + shear
                for sx0, sx1 in spans:
                    self._fill_rect_clipped(
                        rx_base + sx0, ry0, rx_base + sx1, ry1, color, clip
                    )
            cursor_x += adv + spacing

    def _draw_image(
        self,
        cmd: DrawImage,
        ox: float,
        oy: float,
        clip: tuple[int, int, int, int],
        scale_cache: dict[tuple[int, int, int, tuple[int, int, int, int]], bytes],
        tick: Callable[[], object] | None = None,
    ) -> None:
        r = cmd.rect
        dx0 = _snap(r.x - ox)
        dy0 = _snap(r.y - oy)
        dx1 = _snap(r.right - ox)
        dy1 = _snap(r.bottom - oy)
        dw = dx1 - dx0
        dh = dy1 - dy0
        if dw <= 0 or dh <= 0:
            return

        cx0, cy0, cx1, cy1 = clip
        vx0 = max(dx0, cx0)
        vy0 = max(dy0, cy0)
        vx1 = min(dx1, cx1)
        vy1 = min(dy1, cy1)
        if vx1 <= vx0 or vy1 <= vy0:
            return

        img = cmd.image
        if img.width <= 0 or img.height <= 0:
            return
        if cmd.source_rect is not None:
            sr = cmd.source_rect
            sx0 = max(0, min(img.width, _snap(sr.x)))
            sy0 = max(0, min(img.height, _snap(sr.y)))
            sx1 = max(sx0, min(img.width, _snap(sr.right)))
            sy1 = max(sy0, min(img.height, _snap(sr.bottom)))
        else:
            sx0, sy0, sx1, sy1 = 0, 0, img.width, img.height
        sw = sx1 - sx0
        sh = sy1 - sy0
        if sw <= 0 or sh <= 0:
            return

        rx0 = vx0 - dx0
        ry0 = vy0 - dy0
        rw = vx1 - vx0
        rh = vy1 - vy0

        max_cache_pixels = max(65_536, self.width * self.height * 2)
        if dw * dh <= max_cache_pixels:
            ckey = (id(img), dw, dh, (sx0, sy0, sw, sh))
            full_scaled = scale_cache.get(ckey)
            if full_scaled is None:
                full_scaled = bytes(
                    _resample_region(
                        img.rgba,
                        img.width,
                        sx0,
                        sy0,
                        sw,
                        sh,
                        dw,
                        dh,
                        0,
                        0,
                        dw,
                        dh,
                        tick,
                    )
                )
                scale_cache[ckey] = full_scaled
            src_buf: bytes | bytearray = full_scaled
            src_stride = dw * 4
            src_x0 = rx0 * 4
            src_y0 = ry0
        else:
            src_buf = _resample_region(
                img.rgba,
                img.width,
                sx0,
                sy0,
                sw,
                sh,
                dw,
                dh,
                rx0,
                ry0,
                rw,
                rh,
                tick,
            )
            src_stride = rw * 4
            src_x0 = 0
            src_y0 = 0

        dst = self.rgba
        dst_stride = self.width * 4
        dst_x0 = vx0 * 4
        row_bytes = rw * 4
        opaque_alpha = b"\xff" * rw

        for row_i in range(rh):
            if tick is not None:
                tick()
            s_start = (src_y0 + row_i) * src_stride + src_x0
            s_end = s_start + row_bytes
            d_start = (vy0 + row_i) * dst_stride + dst_x0
            _blit_row(dst, d_start, src_buf[s_start:s_end], rw, opaque_alpha)

    def _draw_tiled_image(
        self,
        cmd: DrawTiledImage,
        ox: float,
        oy: float,
        clip: tuple[int, int, int, int],
        scale_cache: dict[tuple[int, int, int, tuple[int, int, int, int]], bytes],
        tick: Callable[[], object] | None = None,
    ) -> None:
        """Tile an image or a gradient (the latter computed, not resampled)."""
        vx0, vy0, vx1, vy1 = clip
        if cmd.clip_rect is not None:
            cr = cmd.clip_rect
            vx0 = max(vx0, _snap(cr.x - ox))
            vy0 = max(vy0, _snap(cr.y - oy))
            vx1 = min(vx1, _snap(cr.right - ox))
            vy1 = min(vy1, _snap(cr.bottom - oy))
        if vx1 <= vx0 or vy1 <= vy0:
            return

        if cmd.tile_size.width <= 0.0 or cmd.tile_size.height <= 0.0:
            return
        tw = max(1, _snap(cmd.tile_size.width))
        th = max(1, _snap(cmd.tile_size.height))
        if type(cmd) is DrawGradient:
            gradient = cmd.gradient
            scale_x = tw / cmd.tile_size.width
            scale_y = th / cmd.tile_size.height
            if not (scale_x > 0.0 and scale_y > 0.0):
                return
            key = (gradient, tw, th, (scale_x, scale_y))

            def sample(x: int, y: int, w: int, h: int) -> bytes:
                return gradient_pixels(gradient, scale_x, scale_y, x, y, w, h, tick)

        else:
            img = cmd.image
            iw, ih = img.width, img.height
            if iw <= 0 or ih <= 0:
                return
            key = (id(img), tw, th, (0, 0, iw, ih))

            def sample(x: int, y: int, w: int, h: int) -> bytes:
                return bytes(
                    _resample_region(
                        img.rgba, iw, 0, 0, iw, ih, tw, th, x, y, w, h, tick
                    )
                )

        tx0 = _snap(cmd.origin.x - ox)
        ty0 = _snap(cmd.origin.y - oy)
        sx = max(0, _snap(cmd.spacing.width))
        sy = max(0, _snap(cmd.spacing.height))

        if not cmd.repeat_x:
            vx0 = max(vx0, tx0)
            vx1 = min(vx1, tx0 + tw)
        if not cmd.repeat_y:
            vy0 = max(vy0, ty0)
            vy1 = min(vy1, ty0 + th)
        if vx1 <= vx0 or vy1 <= vy0:
            return

        step_x = tw + sx
        step_y = th + sy
        vw = vx1 - vx0
        dst = self.rgba
        dst_stride = self.width * 4
        dst_x0 = vx0 * 4
        max_cache_pixels = max(65_536, self.width * self.height * 2)

        # A gradient that shows only in part is computed for that part.
        if tw * th <= max_cache_pixels and (
            type(cmd) is not DrawGradient
            or tw * th <= max(65_536, 4 * vw * (vy1 - vy0))
        ):
            scaled = scale_cache.get(key)
            if scaled is None:
                scaled = scale_cache[key] = sample(0, 0, tw, th)

            opaque_alpha = b"\xff" * vw
            row_strips: dict[int, tuple[bytes, bool]] = {}
            tile_stride = tw * 4
            gap_bytes = b"\x00" * (sx * 4) if sx > 0 else b""
            phase = (vx0 - tx0) % step_x if cmd.repeat_x else (vx0 - tx0)

            for y in range(vy0, vy1):
                if tick is not None:
                    tick()
                dy_mod = (y - ty0) % step_y if cmd.repeat_y else (y - ty0)
                if dy_mod >= th:
                    continue
                cached_row = row_strips.get(dy_mod)
                if cached_row is None:
                    t_start = dy_mod * tile_stride
                    tile_row = scaled[t_start : t_start + tile_stride]
                    if not cmd.repeat_x:
                        strip = tile_row[phase * 4 : (phase + vw) * 4]
                    else:
                        period = tile_row + gap_bytes
                        reps = (phase + vw + step_x - 1) // step_x
                        strip = (period * reps)[phase * 4 : (phase + vw) * 4]
                    cached_row = (strip, strip[3::4] == opaque_alpha)
                    row_strips[dy_mod] = cached_row
                strip, is_opaque = cached_row
                d_start = y * dst_stride + dst_x0
                if is_opaque:
                    dst[d_start : d_start + vw * 4] = strip
                else:
                    _blit_row(dst, d_start, strip, vw, opaque_alpha)
            return

        # Huge tile: resample only the visible sub-region(s).
        if cmd.repeat_x:
            kx_start = (vx0 - tx0) // step_x
            kx_end = (vx1 - 1 - tx0) // step_x
        else:
            kx_start = kx_end = 0
        if cmd.repeat_y:
            ky_start = (vy0 - ty0) // step_y
            ky_end = (vy1 - 1 - ty0) // step_y
        else:
            ky_start = ky_end = 0

        # Rows of tiles that show the same part of the tile are computed once:
        # a 1e9px by 3px tile is a hundred of these in a viewport.
        parts: dict[tuple[int, int, int, int], bytes] = {}
        for ky in range(ky_start, ky_end + 1):
            tile_y0 = ty0 + ky * step_y
            iy0 = max(vy0, tile_y0)
            iy1 = min(vy1, tile_y0 + th)
            if iy1 <= iy0:
                continue
            rh = iy1 - iy0
            for kx in range(kx_start, kx_end + 1):
                tile_x0 = tx0 + kx * step_x
                ix0 = max(vx0, tile_x0)
                ix1 = min(vx1, tile_x0 + tw)
                if ix1 <= ix0:
                    continue
                rw = ix1 - ix0
                part = (ix0 - tile_x0, iy0 - tile_y0, rw, rh)
                src_buf = parts.get(part)
                if src_buf is None:
                    src_buf = sample(*part)
                    if len(parts) < 64 and len(src_buf) <= 1 << 20:
                        parts[part] = src_buf
                opaque_alpha = b"\xff" * rw
                src_stride = rw * 4
                row_bytes = rw * 4
                for row_i in range(rh):
                    if tick is not None:
                        tick()
                    s_start = row_i * src_stride
                    d_start = (iy0 + row_i) * dst_stride + ix0 * 4
                    _blit_row(
                        dst,
                        d_start,
                        src_buf[s_start : s_start + row_bytes],
                        rw,
                        opaque_alpha,
                    )

    def _draw_path(
        self,
        cmd: DrawPath,
        ox: float,
        oy: float,
        clip: tuple[int, int, int, int],
        work: _Work | None,
    ) -> None:
        """Fill or stroke a path: ask the rasterizer for a mask, then blend it whole.

        The rasterizer may be cancelled through ``tick`` (the built-in one is),
        which leaves the buffer as it was. Once there is a mask nothing
        reports, so the buffer only ever gets whole masks.
        """
        color = cmd.color
        if color[3] <= 0 or clip[2] <= clip[0] or clip[3] <= clip[1]:
            return
        stroke = cmd.stroke
        if stroke is not None and not stroke.is_visible:
            return
        transform = Transform(1.0, 0.0, 0.0, 1.0, -ox, -oy) @ cmd.transform
        rasterizer = self.path_rasterizer
        kwargs = {}
        if work is not None:
            work.step()
            if getattr(rasterizer, "reports_progress", False):
                kwargs["tick"] = work.tick
        if stroke is None:
            mask = rasterizer.fill(cmd.path, transform, cmd.fill_rule, clip, **kwargs)
        else:
            mask = rasterizer.stroke(cmd.path, transform, stroke, clip, **kwargs)
        if work is not None:
            work.step()
        mask = check_mask(mask, clip)
        if mask is not None:
            self._blend_mask(mask, color, clip)

    def _blend_mask(
        self,
        mask,
        color: RGBA,
        clip: tuple[int, int, int, int],
        memo: dict[tuple, bytes] | None = None,
    ) -> None:
        """Source-over blend ``color`` through the coverage of ``mask``.

        Runs of constant coverage that repeat on consecutive rows become one
        :meth:`_fill_rect_clipped`, which for a fully covered run of an opaque
        colour is the existing slice assignment.
        """
        sr, sg, sb, sa = color
        rgba = self.rgba
        stride = self.width * 4
        mx, my = mask.x, mask.y
        open_runs: dict[tuple[int, int, int], int] = {}
        fill = self._fill_rect_clipped
        for ry, row in enumerate(mask.rows):
            y = my + ry
            here: set[tuple[int, int, int]] = set()
            for rx, n, cov in row or ():
                if type(cov) is int:
                    key = (mx + rx, n, cov)
                    here.add(key)
                    if key not in open_runs:
                        open_runs[key] = y
                elif memo is None:
                    _blend_pixels(rgba, y * stride + (mx + rx) * 4, cov, sr, sg, sb, sa)
                else:
                    start = y * stride + (mx + rx) * 4
                    end = start + n * 4
                    seen = (bytes(rgba[start:end]), cov, color)
                    done = memo.get(seen)
                    if done is None:
                        _blend_pixels(rgba, start, cov, sr, sg, sb, sa)
                        memo[seen] = bytes(rgba[start:end])
                    else:
                        rgba[start:end] = done
            if open_runs:
                for key in [k for k in open_runs if k not in here]:
                    self._fill_run(key, open_runs.pop(key), y, color, clip)
        end = my + len(mask.rows)
        for key, start in open_runs.items():
            self._fill_run(key, start, end, color, clip)
        del fill

    def _fill_run(
        self,
        key: tuple[int, int, int],
        y0: int,
        y1: int,
        color: RGBA,
        clip: tuple[int, int, int, int],
    ) -> None:
        x, n, cov = key
        sa = color[3] if cov == 255 else (color[3] * cov + 127) // 255
        if sa:
            self._fill_rect_clipped(
                x, y0, x + n, y1, (color[0], color[1], color[2], sa), clip
            )

    # -- borders and rounded corners ------------------------------------

    def _painter(
        self,
        x: int,
        y: int,
        clip: tuple[int, int, int, int],
        work: _Work | None,
    ) -> Painter:
        """Masks of shapes on the box at ``(x, y)``, from the path rasterizer."""
        rasterizer = self.path_rasterizer
        kwargs = {}
        if work is not None and getattr(rasterizer, "reports_progress", False):
            kwargs["tick"] = work.tick

        def fill(
            path: Path, px: int, py: int, rule: str, stroke: Stroke | None
        ) -> Mask | None:
            if work is not None:
                work.tick()
            transform = Transform(1.0, 0.0, 0.0, 1.0, float(px), float(py))
            if stroke is None:
                mask = rasterizer.fill(path, transform, rule, clip, **kwargs)
            else:
                mask = rasterizer.stroke(path, transform, stroke, clip, **kwargs)
            return check_mask(mask, clip)

        return Painter(fill, x, y, clip, None if work is None else work.tick)

    def _draw_square_border(
        self,
        cmd: DrawBorder,
        ox: float,
        oy: float,
        clip: tuple[int, int, int, int],
        colors: tuple[RGBA | None, ...],
    ) -> None:
        """A square border of solid sides as four rectangles."""
        r = cmd.rect
        x0 = _snap(r.x - ox)
        y0 = _snap(r.y - oy)
        x1 = _snap(r.right - ox)
        y1 = _snap(r.bottom - oy)
        wt = _snap(cmd.widths.top)
        wr = _snap(cmd.widths.right)
        wb = _snap(cmd.widths.bottom)
        wl = _snap(cmd.widths.left)
        ct, cr, cb, cl = colors
        st, sr, sb, sl = cmd.styles

        y_top_end = min(y1, y0 + wt)
        y_bot_start = max(y_top_end, y1 - wb)
        if wt > 0 and ct is not None and st not in _NO_BORDER_STYLES:
            self._fill_rect_clipped(x0, y0, x1, y_top_end, ct, clip)
        if wb > 0 and cb is not None and sb not in _NO_BORDER_STYLES:
            self._fill_rect_clipped(x0, y_bot_start, x1, y1, cb, clip)
        if wl > 0 and cl is not None and sl not in _NO_BORDER_STYLES:
            self._fill_rect_clipped(
                x0, y_top_end, min(x1, x0 + wl), y_bot_start, cl, clip
            )
        if wr > 0 and cr is not None and sr not in _NO_BORDER_STYLES:
            self._fill_rect_clipped(
                max(x0 + wl, x1 - wr), y_top_end, x1, y_bot_start, cr, clip
            )

    def _draw_border(
        self,
        cmd: DrawBorder,
        ox: float,
        oy: float,
        clip: tuple[int, int, int, int],
        work: _Work | None,
    ) -> None:
        """A border with corners to join: other styles, two colours or radii."""
        r = cmd.rect
        x0 = _snap(r.x - ox)
        y0 = _snap(r.y - oy)
        x1 = _snap(r.right - ox)
        y1 = _snap(r.bottom - oy)
        inner = (
            max(clip[0], x0),
            max(clip[1], y0),
            min(clip[2], x1),
            min(clip[3], y1),
        )
        if inner[2] <= inner[0] or inner[3] <= inner[1]:
            return
        w, h = x1 - x0, y1 - y0
        e = cmd.widths
        widths = (_snap(e.top), _snap(e.right), _snap(e.bottom), _snap(e.left))
        radii = None if cmd.radii is None else fit_radii(cmd.radii, w, h)
        if radii is None:
            # Sides that come out solid, in one colour wherever two of them
            # meet, need no joins.
            colors = list(cmd.colors)
            for side, (style, color) in enumerate(
                zip(cmd.styles, cmd.colors, strict=True)
            ):
                if color is None or widths[side] <= 0 or style in _NO_BORDER_STYLES:
                    colors[side] = None
                    continue
                kind, shade, _ = normalize_side(style, widths[side], color, side)
                if kind != "solid":
                    break
                colors[side] = shade
            else:
                if all(
                    colors[a] == colors[b]
                    for a, b in ((0, 1), (1, 2), (2, 3), (3, 0))
                    if widths[a] > 0 and widths[b] > 0
                ):
                    self._draw_square_border(cmd, ox, oy, clip, tuple(colors))
                    return
        tick = None if work is None else work.tick
        layers = border_layers(
            w,
            h,
            widths,
            cmd.colors,
            cmd.styles,
            radii,
            self._painter(x0, y0, inner, work),
            (inner[0] - x0, inner[1] - y0, inner[2] - x0, inner[3] - y0),
            tick,
        )
        # Every mask is made by now, so the buffer gets all of the border.
        self._composite(layers, inner)

    def _composite(
        self, layers: list[tuple[RGBA, Mask]], clip: tuple[int, int, int, int]
    ) -> None:
        """Blend masks whose coverage adds up, such as the two sides of a corner.

        Where masks overlap, their coverage is summed before blending, so a
        seam lets no background through and a colour is not applied twice.
        """
        if len(layers) == 1:
            self._blend_mask(layers[0][1], layers[0][0], clip)
            return
        rows: dict[int, list] = {}
        for color, mask in layers:
            for ry, row in enumerate(mask.rows):
                if row:
                    runs = rows.setdefault(mask.y + ry, [])
                    for rx, n, cov in row:
                        runs.append((mask.x + rx, n, cov, color))
        rgba = self.rgba
        stride = self.width * 4
        for y, runs in rows.items():
            runs.sort(key=lambda run: run[0])
            first = 0
            while first < len(runs):
                start, end = runs[first][0], runs[first][0] + runs[first][1]
                last = first + 1
                while last < len(runs) and runs[last][0] < end:
                    end = max(end, runs[last][0] + runs[last][1])
                    last += 1
                if last == first + 1:
                    x, n, cov, color = runs[first]
                    if type(cov) is int:
                        self._fill_run((x, n, cov), y, y + 1, color, clip)
                    else:
                        _blend_pixels(rgba, y * stride + x * 4, cov, *color)
                else:
                    self._blend_sum(
                        y * stride + start * 4, start, end, runs[first:last]
                    )
                first = last

    def _blend_sum(self, index: int, start: int, end: int, runs: list) -> None:
        """Blend one stretch of a row where several runs add up."""
        sums = [[0, 0, 0, 0] for _ in range(end - start)]
        for x, n, cov, color in runs:
            r, g, b, a = color
            for i in range(n):
                c = cov if type(cov) is int else cov[i]
                weight = c * a
                total = sums[x - start + i]
                total[0] += weight * r
                total[1] += weight * g
                total[2] += weight * b
                total[3] += weight
        for offset, (r, g, b, a) in enumerate(sums):
            if a:
                half = a // 2
                _blend_pixels(
                    self.rgba,
                    index + offset * 4,
                    b"\xff",
                    (r + half) // a,
                    (g + half) // a,
                    (b + half) // a,
                    min(255, (a + 127) // 255),
                )

    def _rounded_mask(
        self,
        rect: Rect,
        radii: Radii,
        ox: float,
        oy: float,
        clip: tuple[int, int, int, int],
        work: _Work | None,
    ) -> tuple[Mask | None, tuple[int, int, int, int]]:
        """The coverage of a rounded rectangle and its box inside ``clip``."""
        x0 = _snap(rect.x - ox)
        y0 = _snap(rect.y - oy)
        x1 = _snap(rect.right - ox)
        y1 = _snap(rect.bottom - oy)
        inner = (
            max(clip[0], x0),
            max(clip[1], y0),
            min(clip[2], x1),
            min(clip[3], y1),
        )
        if inner[2] <= inner[0] or inner[3] <= inner[1]:
            return None, (inner[0], inner[1], inner[0], inner[1])
        w, h = x1 - x0, y1 - y0
        painter = self._painter(x0, y0, inner, work)
        return painter.rounded(0, 0, w, h, fit_radii(radii, w, h)), inner

    def _fill_rounded(
        self,
        rect: Rect,
        radii: Radii,
        color: RGBA,
        ox: float,
        oy: float,
        clip: tuple[int, int, int, int],
        work: _Work | None,
    ) -> None:
        if color[3] <= 0:
            return
        mask, inner = self._rounded_mask(rect, radii, ox, oy, clip, work)
        if mask is not None:
            self._blend_mask(mask, color, inner)

    def _rounded_begin(
        self,
        rect: Rect,
        radii: Radii,
        ox: float,
        oy: float,
        clip: tuple[int, int, int, int],
        work: _Work | None,
    ) -> tuple[tuple[int, int, int, int], list[tuple[int, int | bytes, bytes]]]:
        """Start clipping to a rounded rectangle: ``(rectangle to draw in, saved)``.

        The pixels that the curve leaves out, wholly or partly, are saved, to
        be mixed back by :meth:`_rounded_end` once everything is drawn, so
        however much is drawn inside, only the corners cost anything.
        """
        mask, inner = self._rounded_mask(rect, radii, ox, oy, clip, work)
        rgba = self.rgba
        stride = self.width * 4
        saved: list[tuple[int, int | bytes, bytes]] = []
        x0, y0, x1, y1 = inner
        for y in range(y0, y1):
            if work is not None and not y & 31:
                work.tick()
            row = None
            if mask is not None and mask.y <= y < mask.y + mask.height:
                row = mask.rows[y - mask.y]
            at = x0
            for rx, n, cov in row or ():
                x = mask.x + rx  # type: ignore[union-attr]
                if x > at:
                    start = y * stride + at * 4
                    saved.append((start, 0, bytes(rgba[start : start + (x - at) * 4])))
                if cov != 255:
                    start = y * stride + x * 4
                    part = cov if type(cov) is bytes else bytes((cov,)) * n
                    saved.append((start, part, bytes(rgba[start : start + n * 4])))
                at = x + n
            if x1 > at:
                start = y * stride + at * 4
                saved.append((start, 0, bytes(rgba[start : start + (x1 - at) * 4])))
        return inner, saved

    def _rounded_end(self, saved: list[tuple[int, int | bytes, bytes]]) -> None:
        """Put back what the rounded clip kept out (see :meth:`_rounded_begin`)."""
        rgba = self.rgba
        for start, cov, old in saved:
            if type(cov) is int:
                rgba[start : start + len(old)] = old
            else:
                _mix_back(rgba, start, cov, old)

    @contextmanager
    def _rounded_clip(
        self,
        rect: Rect,
        radii: Radii,
        ox: float,
        oy: float,
        clip: tuple[int, int, int, int],
        work: _Work | None,
    ) -> Iterator[tuple[int, int, int, int]]:
        """Clip what is drawn inside the block to a rounded rectangle.

        Yields the rectangle to clip to while drawing.
        """
        inner, saved = self._rounded_begin(rect, radii, ox, oy, clip, work)
        try:
            yield inner
        finally:
            self._rounded_end(saved)

    def _composite_layer(
        self,
        layer: bytes,
        w: int,
        h: int,
        x0: int,
        y0: int,
        alpha: int,
        work: _Work | None = None,
    ) -> None:
        """Blend the straight-alpha ``layer`` (``w`` by ``h``, at ``(x0, y0)``)
        source-over onto the buffer with ``alpha`` / 255 of its opacity.

        Runs of one colour are blended once, and the blend of a colour over a
        colour is remembered, so a flat card costs a row at a time.
        """
        dst = self.rgba
        stride = self.width * 4
        row_bytes = w * 4
        blank = bytes(row_bytes)
        memo: dict[tuple[bytes, bytes], bytes] = {}
        for j in range(h):
            if work is not None and not j & 15:
                work.tick()
            row = bytes(layer[j * row_bytes : (j + 1) * row_bytes])
            if row == blank:
                continue
            base = (y0 + j) * stride + x0 * 4
            for run in _RUN.finditer(row):
                px = run.group(1)
                a = (px[3] * alpha + 127) // 255
                if not a:
                    continue
                start = base + run.start()
                n = (run.end() - run.start()) // 4
                seg = bytes(dst[start : start + n * 4])
                first = seg[:4]
                if seg == first * n:
                    key = (px, first)
                    out = memo.get(key)
                    if out is None:
                        out = memo[key] = _over(px, first, a)
                    dst[start : start + n * 4] = out * n
                    continue
                for k in range(n):
                    here = seg[k * 4 : k * 4 + 4]
                    out = memo.get((px, here))
                    if out is None:
                        out = _over(px, here, a)
                        if len(memo) < 1 << 16:
                            memo[px, here] = out
                    dst[start + k * 4 : start + k * 4 + 4] = out

    def _draw_fill(
        self,
        cmd: FillRect,
        ox: float,
        oy: float,
        clip: tuple[int, int, int, int],
        work: _Work | None,
    ) -> None:
        r = cmd.rect
        if cmd.radii is not None:
            self._fill_rounded(r, cmd.radii, cmd.color, ox, oy, clip, work)
            return
        self._fill_rect_clipped(
            _snap(r.x - ox),
            _snap(r.y - oy),
            _snap(r.right - ox),
            _snap(r.bottom - oy),
            cmd.color,
            clip,
        )

    def _draw_background(
        self,
        cmd: DrawTiledImage | DrawGradient,
        ox: float,
        oy: float,
        clip: tuple[int, int, int, int],
        scale_cache: dict,
        work: _Work | None,
    ) -> None:
        tick = None if work is None else work.tick
        if cmd.radii is None or cmd.clip_rect is None:
            self._draw_tiled_image(cmd, ox, oy, clip, scale_cache, tick)
        else:
            with self._rounded_clip(
                cmd.clip_rect, cmd.radii, ox, oy, clip, work
            ) as inner:
                self._draw_tiled_image(cmd, ox, oy, inner, scale_cache, tick)

    def draw(
        self,
        display_list: DisplayList,
        offset: tuple[float, float] = (0.0, 0.0),
    ) -> None:
        """Replay ``display_list`` onto the buffer with scroll ``offset`` subtracted."""
        self._draw(display_list, offset, None)

    def _draw(
        self,
        display_list: DisplayList,
        offset: tuple[float, float],
        work: _Work | None,
    ) -> None:
        """:meth:`draw`, reporting the commands drawn to ``work``."""
        if self.width == 0 or self.height == 0:
            return
        ox = float(offset[0])
        oy = float(offset[1])
        clip_stack: list[tuple[int, int, int, int]] = [(0, 0, self.width, self.height)]
        # What each rounded clip keeps out (``None`` for a square one).
        rounded: list[list[tuple[int, int | bytes, bytes]] | None] = []
        # Open groups: ``("fade", fade before)`` for one drawn with its alpha
        # in each command's colour, ``("layer", ...)`` for one drawn apart.
        frames: list[tuple] = []
        fade = 255  # alpha of the groups drawn without a layer, out of 255
        live = 0  # pixels of the layers open
        fonts: dict[int, BitmapFont] = {}
        scale_cache: dict[tuple[int, int, int, tuple[int, int, int, int]], bytes] = {}

        tick = None
        commands: Iterable[object] = display_list
        listed: list[object] | None = None
        if any(type(c) is PushGroup for c in display_list):
            listed = list(display_list)
        plans = iter(_plan_groups(listed) if listed is not None else ())
        if work is not None:
            tick = work.tick
            work.every(16)
            work.step(0, len(display_list))
            commands = chain.from_iterable(_slices(display_list, work, listed))
        effects = Effects(self, work)

        def clipped_content(command: object, clip: tuple[int, int, int, int]) -> None:
            if isinstance(command, FillRect):
                self._draw_fill(command, ox, oy, clip, work)
            else:
                self._draw_background(command, ox, oy, clip, scale_cache, work)

        try:
            stream = iter(commands)
            for cmd in stream:
                clip = clip_stack[-1]
                if fade != 255 and type(cmd) not in _STRUCTURE:
                    cmd = _faded(cmd, fade)
                if isinstance(cmd, FillCanvas):
                    self._fill_rect_clipped(
                        0, 0, self.width, self.height, cmd.color, clip
                    )
                elif isinstance(cmd, FillRect):
                    self._draw_fill(cmd, ox, oy, clip, work)
                elif isinstance(cmd, DrawBorder):
                    st, sr, sb, sl = cmd.styles
                    ct, cr, cb, cl = cmd.colors
                    if (
                        cmd.radii is None
                        and st == sr == sb == sl == "solid"
                        and ct == cr == cb == cl
                    ):
                        self._draw_square_border(cmd, ox, oy, clip, cmd.colors)
                    else:
                        self._draw_border(cmd, ox, oy, clip, work)
                elif isinstance(cmd, DrawLine):
                    x0 = _snap(cmd.start.x - ox)
                    x1 = _snap(cmd.end.x - ox)
                    th = max(1, _snap(cmd.thickness))
                    y0 = _snap(cmd.start.y - oy - th * 0.5)
                    if cmd.shadows:
                        effects.line_shadows(cmd, ox, oy, clip)
                    self._fill_rect_clipped(x0, y0, x1, y0 + th, cmd.color, clip)
                elif isinstance(cmd, DrawText):
                    if cmd.shadows:
                        effects.text_shadows(cmd, ox, oy, clip, fonts)
                    self._draw_text(cmd, ox, oy, clip, fonts)
                elif isinstance(cmd, DrawImage):
                    if cmd.radii is None:
                        self._draw_image(cmd, ox, oy, clip, scale_cache, tick)
                    else:
                        with self._rounded_clip(
                            cmd.clip_rect or cmd.rect, cmd.radii, ox, oy, clip, work
                        ) as inner:
                            self._draw_image(cmd, ox, oy, inner, scale_cache, tick)
                elif isinstance(cmd, DrawTiledImage | DrawGradient):
                    self._draw_background(cmd, ox, oy, clip, scale_cache, work)
                elif isinstance(cmd, DrawShadow):
                    effects.shadow(cmd, ox, oy, clip)
                elif isinstance(cmd, DrawTextClip):
                    effects.text_clip(cmd, ox, oy, clip, fonts, clipped_content)
                elif isinstance(cmd, DrawPath):
                    self._draw_path(cmd, ox, oy, clip, work)
                elif isinstance(cmd, PushClip):
                    r = cmd.rect
                    nx0 = max(clip[0], _snap(r.x - ox))
                    ny0 = max(clip[1], _snap(r.y - oy))
                    nx1 = min(clip[2], _snap(r.right - ox))
                    ny1 = min(clip[3], _snap(r.bottom - oy))
                    nx1 = max(nx1, nx0)
                    ny1 = max(ny1, ny0)
                    new_clip = (nx0, ny0, nx1, ny1)
                    if cmd.radii is None or nx1 <= nx0 or ny1 <= ny0:
                        clip_stack.append(new_clip)
                        rounded.append(None)
                    else:
                        # Drawn square inside, the corners put back at the pop.
                        new_clip, saved = self._rounded_begin(
                            r, cmd.radii, ox, oy, clip, work
                        )
                        clip_stack.append(new_clip)
                        rounded.append(saved)
                elif isinstance(cmd, PushGroup):
                    plan = next(plans)
                    alpha = math.floor(plan.opacity * 255.0 + 0.5)
                    total = (fade * alpha + 127) // 255
                    skip = alpha == 0 or total == 0
                    region = clip
                    if not skip and plan.bounds is not None:
                        bx0, by0, bx1, by1 = plan.bounds
                        region = (
                            max(clip[0], math.floor(bx0 - ox) - 1),
                            max(clip[1], math.floor(by0 - oy) - 1),
                            min(clip[2], math.ceil(bx1 - ox) + 1),
                            min(clip[3], math.ceil(by1 - oy) + 1),
                        )
                    if skip or region[2] <= region[0] or region[3] <= region[1]:
                        # Nothing of it shows: skip it, and the groups inside.
                        for _ in range(plan.commands + 1):
                            next(stream, None)
                        for _ in range(plan.inner):
                            next(plans, None)
                        continue
                    area = (region[2] - region[0]) * (region[3] - region[1])
                    if plan.wraps or (_FAST_GROUPS and plan.cannot_overlap):
                        frames.append(("fade", fade))
                        fade = total
                    elif live + area > LAYER_BUDGET:
                        # Too much is open already: draw it as it is, faded.
                        frames.append(("fade", fade))
                        fade = total
                    else:
                        rx0, ry0, rx1, ry1 = region
                        frames.append(
                            (
                                "layer",
                                self.rgba,
                                self.width,
                                self.height,
                                ox,
                                oy,
                                clip_stack,
                                rounded,
                                region,
                                total,
                                fade,
                            )
                        )
                        live += area
                        self.rgba = bytearray(area * 4)
                        self.width = rx1 - rx0
                        self.height = ry1 - ry0
                        ox += rx0
                        oy += ry0
                        clip_stack = [(0, 0, self.width, self.height)]
                        rounded = []
                        fade = 255
                elif isinstance(cmd, PopGroup):
                    if frames:
                        frame = frames.pop()
                        if frame[0] == "fade":
                            fade = frame[1]
                        else:
                            layer, lw, lh = self.rgba, self.width, self.height
                            (
                                _,
                                self.rgba,
                                self.width,
                                self.height,
                                ox,
                                oy,
                                clip_stack,
                                rounded,
                                region,
                                total,
                                fade,
                            ) = frame
                            live -= lw * lh
                            self._composite_layer(
                                layer, lw, lh, region[0], region[1], total, work
                            )
                elif isinstance(cmd, PopClip):
                    if len(clip_stack) > 1:
                        clip_stack.pop()
                        saved = rounded.pop()
                        if saved is not None:
                            self._rounded_end(saved)
                else:
                    raise TypeError(
                        f"unknown display list command {type(cmd).__name__}"
                    )
        finally:
            # Layers left open (an unbalanced list, or a cancelled draw) are
            # dropped, so that the buffer is the one that was drawn on.
            while frames:
                frame = frames.pop()
                if frame[0] == "layer":
                    self.rgba, self.width, self.height = frame[1:4]
                    rounded = frame[7]
            # Clips left open (an unbalanced list, or a cancelled draw) are
            # closed, so that no corner stays drawn square.
            while rounded:
                saved = rounded.pop()
                if saved is not None:
                    self._rounded_end(saved)
