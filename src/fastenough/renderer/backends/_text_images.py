"""Images that text mode has to rasterize before it can place them.

A raster ``<img>`` is already pixels; an SVG image is rasterized here, at the
size it is drawn, by the same ``SvgImage`` (and its cache) that
:class:`~fastenough.renderer.backends.raster.RasterBackend` draws it with.
"""

from __future__ import annotations

import math
from contextlib import AbstractContextManager, nullcontext

from fastenough.utils.progress import _reporter, _Work

from ..geometry import Rect
from ..images import Image
from ..svg import SvgImage

#: A box drawn larger than this many pixels is rasterized only where the grid
#: shows it (``rasterize_region``), so ``width=100000`` costs what is seen.
_WHOLE_PIXELS = 4_000_000
#: No image is drawn larger than this on one axis.
_MAX_SIDE = 10_000_000


class PixelBudget:
    """The pixels one frame may rasterize (``None`` is no limit)."""

    __slots__ = ("remaining", "truncated")

    def __init__(self, remaining: int | None) -> None:
        self.remaining = remaining
        self.truncated = False

    def take(self, pixels: int, *, flag: bool = True) -> bool:
        """Spend ``pixels``; ``flag`` marks the frame truncated when it cannot."""
        if self.remaining is not None:
            if pixels > self.remaining:
                self.truncated = self.truncated or flag
                return False
            self.remaining -= pixels
        return True


def work_of_its_own(work: _Work | None) -> AbstractContextManager[_Work | None]:
    """A work to rasterize inside, so that the commands drawn there are not
    counted as the paint's; each of its reports looks for a cancel."""
    if work is None:
        return nullcontext()
    return _reporter(lambda _event: work.step()).start("paint", None)


class SvgRasters:
    """The SVG images of one frame as :class:`Image`, one per size drawn."""

    __slots__ = ("_budget", "_images", "_work")

    def __init__(self, budget: PixelBudget, work: _Work | None) -> None:
        self._budget = budget
        self._work = work
        self._images: dict[tuple, Image] = {}

    def raster(
        self,
        svg: SvgImage,
        dest: Rect,
        full: tuple[int, int],
        window: tuple[int, int, int, int],
    ) -> tuple[Image, tuple[int, int], tuple[int, int]] | None:
        """Pixels of ``svg`` drawn into ``dest``, which covers ``full`` cells.

        ``window`` is ``(column, row, columns, rows)`` of those cells that the
        grid shows. Returns the image, the cells it stands for and where the
        window starts in them, or ``None`` when the frame's pixels are spent.
        """
        full_cols, full_rows = full
        wc, wr, cols, rows = window
        width = max(1, min(_MAX_SIDE, round(dest.width)))
        height = max(1, min(_MAX_SIDE, round(dest.height)))
        work = self._work
        tick = None if work is None else work.step
        if width * height <= _WHOLE_PIXELS:
            key = (id(svg), width, height)
            image = self._images.get(key)
            if image is None:
                if not self._budget.take(width * height):
                    return None
                rgba = svg.rasterize(width, height, tick=tick)
                image = self._images[key] = Image(width, height, rgba)
            return image, full, (wc, wr)
        x0 = math.floor(wc * width / full_cols)
        y0 = math.floor(wr * height / full_rows)
        w = max(1, min(width, math.ceil((wc + cols) * width / full_cols)) - x0)
        h = max(1, min(height, math.ceil((wr + rows) * height / full_rows)) - y0)
        key = (id(svg), width, height, x0, y0, w, h)
        image = self._images.get(key)
        if image is None:
            if not self._budget.take(w * h):
                return None
            rgba = svg.rasterize_region(width, height, x0, y0, w, h, tick=tick)
            image = self._images[key] = Image(w, h, rgba)
        return image, (cols, rows), (0, 0)
