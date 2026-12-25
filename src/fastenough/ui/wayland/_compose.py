"""The window's pixels: shadow and margin, the parts blitted into it, corners.

Premultiplied RGBA throughout. Everything here works on whole rows with slices,
so composing a full window costs a few milliseconds in pure Python.
"""

from __future__ import annotations

from math import hypot

__all__ = ["Canvas"]

_SHADOW = 90  # alpha of the shadow next to the window
_OUTLINE = 70
_INVERT = bytes(255 - value for value in range(256))


class Canvas:
    """A window of ``width`` x ``height`` device pixels.

    ``margins`` (left, top, right, bottom) surround the visible window with a
    shadow; ``radius`` rounds its corners. Call :meth:`begin`, blit the parts,
    then :meth:`finish`.
    """

    def __init__(
        self,
        width: int,
        height: int,
        margins: tuple[int, int, int, int],
        radius: int,
        background: tuple[int, int, int],
    ) -> None:
        self.width = width
        self.height = height
        left, top, right, bottom = margins
        self.left = left
        self.top = top
        self.right = max(left, width - right)
        self.bottom = max(top, height - bottom)
        self.radius = min(
            radius if any(margins) else 0,
            (self.right - self.left) // 2,
            (self.bottom - self.top) // 2,
        )
        self._template = self._make_template(margins, background)
        self.pixels = bytearray(self._template)

    def _make_template(
        self, margins: tuple[int, int, int, int], background: tuple[int, int, int]
    ) -> bytes:
        width, height = self.width, self.height
        stride = width * 4
        out = bytearray(stride * height)
        size = max(margins) or 1

        def alpha(distance: float) -> int:
            if distance <= 0:
                return _SHADOW
            if distance <= 1:
                return _OUTLINE
            fade = max(0.0, 1.0 - distance / size)
            return int(_SHADOW * 0.6 * fade * fade)

        def dx(x: int) -> int:
            return max(self.left - x, x - self.right + 1, 0)

        across = [dx(x) for x in range(width)]
        inside = bytes((*background, 255)) * (self.right - self.left)
        side_alphas = {x: alpha(d) for x, d in enumerate(across) if d}
        middle = bytearray(stride)
        for x, value in side_alphas.items():
            middle[x * 4 + 3] = value
        middle[self.left * 4 : self.right * 4] = inside
        rows: dict[int, bytes] = {}
        for y in range(height):
            dy = max(self.top - y, y - self.bottom + 1, 0)
            if not dy:
                row = middle
            else:
                row = rows.get(dy)
                if row is None:
                    built = bytearray(stride)
                    built[3::4] = bytes(
                        alpha(hypot(d, dy) if d else dy) for d in across
                    )
                    row = rows[dy] = bytes(built)
            out[y * stride : (y + 1) * stride] = row
        return bytes(out)

    def begin(self) -> None:
        """The shadow and an empty window."""
        self.pixels[:] = self._template

    def blit(
        self,
        source: bytes | bytearray | memoryview,
        source_width: int,
        source_area: tuple[int, int, int, int],
        x: int,
        y: int,
    ) -> None:
        """Copy ``source_area`` (x, y, width, height) of ``source`` to ``(x, y)``,
        cut to the visible window and to the source."""
        sx, sy, width, height = source_area
        source_height = len(source) // (source_width * 4) if source_width else 0
        width = min(width, source_width - sx, self.right - x)
        height = min(height, source_height - sy, self.bottom - y)
        if width <= 0 or height <= 0 or x < self.left or y < self.top:
            return
        view = memoryview(source)
        out = self.pixels
        length = width * 4
        for row in range(height):
            start = ((sy + row) * source_width + sx) * 4
            at = ((y + row) * self.width + x) * 4
            out[at : at + length] = view[start : start + length]

    def invert(self, x: int, y: int, width: int, height: int) -> None:
        """Invert the colours of a rectangle: the caret."""
        x0, x1 = max(x, self.left), min(x + width, self.right)
        for row in range(max(y, self.top), min(y + height, self.bottom)):
            start = (row * self.width + x0) * 4
            end = (row * self.width + x1) * 4
            if start >= end:
                continue
            piece = self.pixels[start:end]
            alphas = piece[3::4]
            piece = piece.translate(_INVERT)
            piece[3::4] = alphas
            self.pixels[start:end] = piece

    def finish(self) -> None:
        """Round the corners, letting the shadow show."""
        radius = self.radius
        out, under = self.pixels, self._template
        outside = self._outside_pixel
        for corner_x, step_x in ((self.left, 1), (self.right - 1, -1)):
            for corner_y, step_y in ((self.top, 1), (self.bottom - 1, -1)):
                for i in range(radius):
                    for j in range(radius):
                        cover = radius + 0.5 - hypot(radius - i - 0.5, radius - j - 0.5)
                        if cover >= 1:
                            continue
                        cover = max(0.0, cover)
                        x = corner_x + step_x * i
                        y = corner_y + step_y * j
                        at = (y * self.width + x) * 4
                        behind = outside(under, x, y)
                        for c in range(4):
                            out[at + c] = int(
                                out[at + c] * cover + behind[c] * (1 - cover) + 0.5
                            )

    def _outside_pixel(self, template: bytes, x: int, y: int) -> tuple[int, ...]:
        """The shadow just outside the corner at ``(x, y)``."""
        if x < self.left + self.radius:
            x = max(0, self.left - 1)
        else:
            x = min(self.width - 1, self.right)
        at = (y * self.width + x) * 4
        return tuple(template[at : at + 4])
