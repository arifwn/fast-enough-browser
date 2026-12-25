"""CSS background images in text mode.

A box with a ``url()``, gradient or SVG background is painted by the code that
paints it for :class:`~fastenough.renderer.backends.raster.RasterBackend`
(``paint._emit_background_layers``) into a canvas of the cells it covers.
While the grid is painted, each cell the image shows in gets the average
colour of the image under it, so text written later keeps that colour and
anything drawn over the cell replaces it. When all is painted,
:meth:`Backgrounds.finish` sees which cells are still bare: those get cell art
and the image itself (an ``ImagePlacement``), and text on the others gets a
readable colour.
"""

from __future__ import annotations

from collections import ChainMap
from collections.abc import Mapping
from dataclasses import replace
from typing import Any

from fastenough.css import values
from fastenough.utils.progress import _Work

from .._gradient_geometry import GRADIENT_TYPES
from ..boxes import BlockBox, Box, _AnonymousStyle, _OverrideStyle
from ..display_list import DisplayList, color_to_rgba
from ..geometry import Rect
from ..grid import Cell, ImagePlacement
from ..images import Image
from ..images.animation import AnimatedImage
from ..page import Page
from ..paint import (
    _box_radii,
    _emit_background_layers,
    _ImageSource,
    _resolve_canvas_background,
)
from ._text_images import PixelBudget, work_of_its_own
from .cellart import render_image_cells
from .raster import RasterBackend

#: A cell the image covers less than this much (mean alpha) is not the image's.
_MIN_ALPHA = 64
#: Placements of one background; bare cells past them keep their cell art.
_MAX_RECTS = 64
#: Text closer to the image's colour than this (WCAG) is drawn black or white.
_MIN_CONTRAST = 3.0
#: Cell art is sampled from the image shrunk by this on each axis.
_ART_STEP = 4


def _luminance(color: tuple[int, int, int]) -> float:
    total = 0.0
    for channel, weight in zip(color, (0.2126, 0.7152, 0.0722), strict=True):
        c = channel / 255.0
        total += weight * (c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4)
    return total


def _readable(cell: Cell) -> Cell:
    """``cell`` with a colour that can be read on its background."""
    bg = cell.bg
    fg = (0, 0, 0) if cell.fg is None else cell.fg
    assert bg is not None
    under = _luminance(bg) + 0.05
    over = _luminance(fg) + 0.05
    if max(under, over) / min(under, over) < _MIN_CONTRAST:
        # Black contrasts more than white above this (luminance + 0.05).
        fg = (0, 0, 0) if under > 0.229128 else (255, 255, 255)
    return cell if fg == cell.fg else replace(cell, fg=fg)


def _still(load: Any) -> Any:
    """``load`` with an animation's first frame in place of the animation.

    Text mode draws a background once: the shell's animation steps redraw
    only images in their own cells, so a background shows its first frame,
    as ``--dump`` does, and stays equal to a fresh render.
    """

    def still(src: str, base: str | None = None) -> Any:
        image = load(src, base)
        if isinstance(image, AnimatedImage):
            return image.first_frame()
        return image

    return still


def _anonymous(style: Mapping[str, Any]) -> bool:
    """Whether ``style`` takes its ``background-image`` from an anonymous box."""
    while isinstance(style, _OverrideStyle):
        if "background-image" in style._overrides:
            return False
        style = style._base
    return isinstance(style, _AnonymousStyle)


def _averages(
    rgba: bytes | bytearray,
    columns: int,
    rows: int,
    cw: int,
    ch: int,
    work: _Work | None,
) -> list[tuple[int, int, int, int]]:
    """``(r, g, b, alpha)`` of each cell of a ``columns * cw`` wide canvas.

    Colours are weighted by alpha.
    """
    out: list[tuple[int, int, int, int]] = []
    stride = columns * cw * 4
    span = cw * 4
    count = ch * cw
    opaque = 255 * cw
    for row in range(rows):
        if work is not None:
            work.tick()
        starts = [(row * ch + y) * stride for y in range(ch)]
        for column in range(columns):
            x = column * span
            r = g = b = a = 0
            for start in starts:
                part = rgba[start + x : start + x + span]
                alpha = part[3::4]
                total = sum(alpha)
                if total == opaque:
                    r += 255 * sum(part[0::4])
                    g += 255 * sum(part[1::4])
                    b += 255 * sum(part[2::4])
                elif total:
                    for i in range(0, span, 4):
                        weight = part[i + 3]
                        r += part[i] * weight
                        g += part[i + 1] * weight
                        b += part[i + 2] * weight
                a += total
            if a:
                half = a >> 1
                out.append(
                    ((r + half) // a, (g + half) // a, (b + half) // a, a // count)
                )
            else:
                out.append((0, 0, 0, 0))
    return out


class _Layer:
    """One box's background on the grid."""

    __slots__ = ("canvas", "cells", "columns", "image", "origin", "rows")

    def __init__(
        self,
        image: Image,
        origin: tuple[int, int],
        columns: int,
        rows: int,
        canvas: bool,
    ) -> None:
        self.canvas = canvas
        self.image = image
        self.origin = origin
        self.columns = columns
        self.rows = rows
        #: ``(row, column)`` of the grid to the placeholder cell written there.
        self.cells: dict[tuple[int, int], Cell] = {}


class Backgrounds:
    """The background images of one text render."""

    def __init__(
        self,
        page: Page,
        root: BlockBox,
        columns: int,
        cell: tuple[int, int],
        method: str,
        budget: PixelBudget,
        work: _Work | None,
    ) -> None:
        self._page = page
        self._columns = columns
        self._cw, self._ch = int(cell[0]), int(cell[1])
        self._method = method
        self._budget = budget
        self._pixel_limit = budget.remaining
        self._work = work
        self._source: _ImageSource | None = None
        self._styles: dict[int, Mapping[str, Any] | None] = {}
        self._cache: dict[tuple, tuple[Image, list] | None] = {}
        self._layers: list[_Layer] = []
        #: The topmost placeholder of each cell an image shows in.
        self._under: dict[tuple[int, int], tuple[_Layer, Cell]] = {}
        self._cells: dict[tuple[int, int, int], Cell] = {}
        _, self.canvas_box = _resolve_canvas_background(root)
        if (
            self.canvas_box is not None
            and self._drawable(self.canvas_box.style) is None
        ):
            self.canvas_box = None
        self._root = root

    def _drawable(self, style: Mapping[str, Any]) -> Mapping[str, Any] | None:
        """``style`` with only the layers text mode paints, or ``None``."""
        key = id(style)
        try:
            return self._styles[key]
        except KeyError:
            pass
        result = None
        # An anonymous box's style passes its parent's background-image on:
        # it has no background of its own (CSS 2.2 §9.2.1.1).
        images = () if _anonymous(style) else style.get("background-image", ())
        if isinstance(images, tuple) and any(item != "none" for item in images):
            clips = style["background-clip"]
            kept = []
            for i, item in enumerate(images):
                # A background clipped to text colours the text instead, and
                # a gradient in ASCII art is only filler around the words.
                if (
                    clips[i % len(clips)] == "text"
                    or (self._method == "ascii" and isinstance(item, GRADIENT_TYPES))
                    or not isinstance(
                        item, (values.URL, values.ImageSet, *GRADIENT_TYPES)
                    )
                ):
                    item = "none"
                kept.append(item)
            if any(item != "none" for item in kept):
                result = ChainMap({"background-image": tuple(kept)}, style)
        self._styles[key] = result
        return result

    def _image_source(self) -> _ImageSource:
        if self._source is None:
            page = self._page
            resolver = page.resolver_for_width(self._columns * self._cw)
            self._source = _ImageSource(
                _still(page._load_image_url),
                page._image_types(),
                resolver.media.resolution,
                {},
            )
        return self._source

    def _raster(
        self,
        box: BlockBox,
        style: Mapping[str, Any],
        window: tuple[int, int, int, int],
        offset: tuple[float, float],
        canvas: bool,
    ) -> tuple[Image, list] | None:
        """The image of ``window`` cells and their averages, from the cache
        when an equal box was painted; ``None`` if there is nothing to show."""
        _, _, columns, rows = window
        width, height = columns * self._cw, rows * self._ch
        bb: Rect = self._root.border_box if canvas else box.border_box
        key = (
            id(box.style),
            canvas,
            width,
            height,
            bb.x - offset[0],
            bb.y - offset[1],
            bb.width,
            bb.height,
            box.border,
            box.padding,
        )
        try:
            return self._cache[key]
        except KeyError:
            pass
        pixels = width * height
        # The canvas is painted first and can be as large as the page: it may
        # not leave the other boxes without pixels.
        if canvas and self._pixel_limit is not None and pixels > self._pixel_limit // 2:
            return None
        if not self._budget.take(pixels, flag=False):
            return None
        commands: list[Any] = []
        if canvas:
            _emit_background_layers(
                commands,
                box,
                style,
                self._image_source(),
                pos_box=self._root,
                is_canvas=True,
            )
        else:
            _emit_background_layers(
                commands,
                box,
                style,
                self._image_source(),
                radii=_box_radii(box.style, box.border_box),
            )
        result = None
        if commands:
            backend = RasterBackend(width, height, (0, 0, 0, 0))
            display = DisplayList(commands)
            self._draw(backend, display, offset)
            averages = _averages(
                backend.rgba, columns, rows, self._cw, self._ch, self._work
            )
            shown = [a for *_, a in averages if a >= _MIN_ALPHA]
            if shown:
                # Where the image lets the box's own colour through, that
                # colour is part of what a graphics protocol draws.
                color = color_to_rgba(box.style["background-color"])
                if color is not None and color[3] == 255 and min(shown) < 255:
                    backend = RasterBackend(width, height, color)
                    self._draw(backend, display, offset)
                result = backend.to_image(), averages
        self._cache[key] = result
        return result

    def _draw(
        self,
        backend: RasterBackend,
        display: DisplayList,
        offset: tuple[float, float],
    ) -> None:
        with work_of_its_own(self._work) as work:
            if work is None:
                backend.draw(display, offset)
            else:
                backend._draw(display, offset, work)

    def paint(
        self,
        box: Box,
        clip: tuple[int, int, int, int],
        shift: tuple[int, int],
        rows: list[list[Cell]],
        link_keys: list[list[int]],
        extend: Any,
        *,
        opaque_over: bool,
        canvas: bool = False,
    ) -> None:
        """Paint the background of ``box`` onto the cells of ``clip``.

        ``shift`` is what transforms move the box by, in cells.
        ``extend(row, column)`` widens a row and says how far it reaches.
        ``opaque_over`` clears the text under opaque image cells, as an opaque
        background colour does for a box drawn over others.
        """
        if (
            not isinstance(box, BlockBox)
            or box.style["visibility"] != "visible"
            or box.style["opacity"] == 0
        ):
            return
        style = self._drawable(box.style)
        cw, ch = self._cw, self._ch
        sdc, sdr = shift
        if style is None or (not canvas and box is self.canvas_box):
            return
        if canvas:
            c0, r0, c1, r1 = clip
        else:
            bb = box.border_box
            if bb.width <= 0 or bb.height <= 0:
                return
            c0 = max(clip[0], round(bb.x / cw) + sdc)
            c1 = min(clip[2], round(bb.right / cw) + sdc)
            r0 = max(clip[1], round(bb.y / ch) + sdr)
            r1 = min(clip[3], round(bb.bottom / ch) + sdr)
        if c1 <= c0 or r1 <= r0:
            return
        columns, height = c1 - c0, r1 - r0
        offset = (float((c0 - sdc) * cw), float((r0 - sdr) * ch))
        drawn = self._raster(box, style, (c0, r0, columns, height), offset, canvas)
        if drawn is None:
            return
        image, averages = drawn
        layer = _Layer(image, (r0, c0), columns, height, canvas)
        work = self._work
        for dr in range(height):
            if work is not None:
                work.tick()
            r = r0 + dr
            row, keys = rows[r], link_keys[r]
            reach = min(c1, extend(r, c1))
            for dc in range(reach - c0):
                red, green, blue, alpha = averages[dr * columns + dc]
                if alpha < _MIN_ALPHA:
                    continue
                c = c0 + dc
                prev = row[c]
                if alpha < 255 and prev.bg is not None:
                    under = 255 - alpha
                    red = (red * alpha + prev.bg[0] * under) // 255
                    green = (green * alpha + prev.bg[1] * under) // 255
                    blue = (blue * alpha + prev.bg[2] * under) // 255
                color = (red, green, blue)
                cell = self._cells.get(color)
                if cell is None:
                    cell = self._cells[color] = Cell(bg=color)
                blank = prev.char == " " and not (prev.underline or prev.strike)
                if not blank and opaque_over and alpha == 255:
                    # Half of a wide character cannot stay.
                    if prev.char == "" and c > 0:
                        row[c - 1] = replace(row[c - 1], char=" ")
                    elif c + 1 < len(row) and row[c + 1].char == "":
                        row[c + 1] = replace(row[c + 1], char=" ")
                    keys[c] = 0
                    blank = True
                if blank:
                    row[c] = cell
                    keys[c] = 0
                else:
                    row[c] = replace(prev, bg=cell.bg)
                layer.cells[r, c] = cell
                self._under[r, c] = layer, cell
        if layer.cells:
            self._layers.append(layer)

    def cover(
        self,
        box: Box,
        clip: tuple[int, int, int, int],
        shift: tuple[int, int],
        rows: list[list[Cell]],
    ) -> None:
        """A white box hides the images under it (white fills no cells)."""
        if not self._under:
            return
        rgba = color_to_rgba(box.style["background-color"])
        if (
            rgba is None
            or rgba[:3] != (255, 255, 255)
            or rgba[3] < 128
            or box.style["visibility"] != "visible"
            or box.style["background-clip"][-1] == "text"
        ):
            return
        cw, ch = self._cw, self._ch
        sdc, sdr = shift
        bb = box.border_box
        c0 = max(clip[0], round(bb.x / cw) + sdc)
        c1 = min(clip[2], round(bb.right / cw) + sdc)
        r0 = max(clip[1], round(bb.y / ch) + sdr)
        r1 = min(clip[3], round(bb.bottom / ch) + sdr)
        if c1 <= c0 or r1 <= r0:
            return
        under = self._under
        for r in range(r0, r1):
            row = rows[r]
            for c in range(c0, min(c1, len(row))):
                owned = under.get((r, c))
                if owned is not None and row[c].bg is owned[1].bg:
                    row[c] = replace(row[c], bg=None)

    def finish(
        self,
        rows: list[list[Cell]],
        placements: list[ImagePlacement],
        controls: dict[int, tuple[int, int, int, int, int, int]],
        art_budget: Any,
    ) -> list[ImagePlacement]:
        """Settle every painted background; returns the placements, the
        backgrounds' before the images drawn as content."""
        if not self._layers:
            return placements
        content: set[tuple[int, int]] = set()
        for placement in placements:
            for r in range(placement.row, placement.row + placement.rows):
                for c in range(placement.column, placement.column + placement.columns):
                    content.add((r, c))
        taken: set[tuple[int, int]] = set()
        # A text field is written again as it is typed in: no image there.
        for c0, r0, c1, r1, *_ in controls.values():
            for r in range(r0, r1):
                for c in range(c0, c1):
                    taken.add((r, c))
        result: list[ImagePlacement] = []
        for layer in self._layers:
            if self._work is not None:
                self._work.tick()
            self._settle(layer, rows, content, taken, result, art_budget)
        return result + placements

    def _settle(
        self,
        layer: _Layer,
        rows: list[list[Cell]],
        content: set[tuple[int, int]],
        taken: set[tuple[int, int]],
        result: list[ImagePlacement],
        art_budget: Any,
    ) -> None:
        bare: list[tuple[int, int]] = []
        text: list[tuple[int, int]] = []
        #: Under the clear parts of an image drawn as content.
        under_image: list[tuple[int, int]] = []
        for (r, c), cell in layer.cells.items():
            # A later layer may have taken the cell over.
            if self._under[r, c][0] is not layer:
                continue
            current = rows[r][c]
            if (r, c) in content:
                if current.bg is cell.bg:
                    under_image.append((r, c))
            elif current is cell:
                bare.append((r, c))
            elif current.bg is cell.bg:
                text.append((r, c))
        if layer.canvas:
            # A page's background under a column of text: judged by rows,
            # as the margins beside the column are no reason to patchwork it.
            mostly_text = len({r for r, _ in text}) * 4 > layer.rows
        else:
            mostly_text = len(text) > len(bare)
        if mostly_text:
            # Mostly text: one calm colour, not a mosaic behind the words.
            colors = [layer.cells[at].bg for at in (*bare, *text, *under_image)]
            total = len(colors)
            mean = tuple(sum(color[i] for color in colors) // total for i in range(3))
            flat = Cell(bg=mean)
            for r, c in under_image:
                rows[r][c] = replace(rows[r][c], bg=mean)
            for r, c in bare:
                rows[r][c] = flat
            for r, c in text:
                rows[r][c] = _readable(replace(rows[r][c], bg=mean))
            return
        for r, c in text:
            rows[r][c] = _readable(rows[r][c])
        free = [at for at in bare if at not in taken]
        if not free:
            return
        self._art(layer, rows, free, art_budget)
        self._place(layer, free, result)

    def _art(
        self,
        layer: _Layer,
        rows: list[list[Cell]],
        free: list[tuple[int, int]],
        art_budget: Any,
    ) -> None:
        top, left = layer.origin
        first = min(r for r, _ in free) - top
        count = max(r for r, _ in free) - top + 1 - first
        if art_budget.remaining is not None:
            fits = art_budget.remaining // layer.columns
            if fits < count:
                art_budget.truncated = True
                count = fits
            art_budget.remaining -= count * layer.columns
        if count <= 0:
            return
        image = layer.image
        cw, ch = self._cw, self._ch
        # Art needs a few samples a cell: take them, not every pixel.
        step = min(_ART_STEP, cw, ch)
        small_w = image.width // step
        source = memoryview(image.rgba).cast("I")
        lines = [
            source[y * image.width : y * image.width + small_w * step : step].tobytes()
            for y in range(first * ch + step // 2, (first + count) * ch, step)
        ]
        small = Image(small_w, len(lines), b"".join(lines))
        art = render_image_cells(
            small,
            layer.columns,
            count,
            method=self._method,
            tick=None if self._work is None else self._work.step,
        )
        seen: dict[Cell, Cell] = {}
        for r, c in free:
            dr = r - top - first
            if not (0 <= dr < count):
                continue
            cell = art[dr][c - left]
            under = rows[r][c].bg
            fg, bg, char = cell.fg, cell.bg, cell.char
            if char == "\u2580" and fg == bg:
                char, fg = " ", None
            cell = Cell(char, fg, under if bg is None else bg)
            rows[r][c] = seen.setdefault(cell, cell)

    def _place(
        self,
        layer: _Layer,
        free: list[tuple[int, int]],
        result: list[ImagePlacement],
    ) -> None:
        """Cover the free cells with rectangles: equal runs of rows that
        follow each other."""
        runs: dict[int, list[tuple[int, int]]] = {}
        for r, c in sorted(free):
            line = runs.setdefault(r, [])
            if line and line[-1][1] == c:
                line[-1] = (line[-1][0], c + 1)
            else:
                line.append((c, c + 1))
        rects: list[list[int]] = []
        open_rects: dict[tuple[int, int], list[int]] = {}
        for r, line in sorted(runs.items()):
            for run in line:
                rect = open_rects.get(run)
                if rect is not None and rect[1] == r:
                    rect[1] = r + 1
                else:
                    rect = open_rects[run] = [r, r + 1, *run]
                    rects.append(rect)
        rects.sort(key=lambda t: (t[0] - t[1]) * (t[3] - t[2]))
        top, left = layer.origin
        cw, ch = self._cw, self._ch
        for r0, r1, c0, c1 in rects[:_MAX_RECTS]:
            source = Rect(
                (c0 - left) * cw, (r0 - top) * ch, (c1 - c0) * cw, (r1 - r0) * ch
            )
            result.append(ImagePlacement(r0, c0, r1 - r0, c1 - c0, layer.image, source))
