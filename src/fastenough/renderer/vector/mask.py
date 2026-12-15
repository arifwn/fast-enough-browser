"""Coverage masks (step 6d).

A :class:`Mask` is the result of filling or stroking a path: how much of each
device pixel the shape covers, 0 to 255, for a rectangle of pixels. It is the
only thing a :class:`~fastenough.renderer.vector.PathRasterizer` hands back, so
a later step can use one as a clip.

Rows are sparse, because a large shape is mostly full or empty. A row is
``None`` (nothing covered) or a tuple of runs in increasing order, each
``(x, length, coverage)`` with ``x`` counted from the left of the mask and
``coverage`` either an ``int`` (the same for all ``length`` pixels, 255 for a
fully covered run) or ``bytes`` of ``length`` values. Pixels that no run names
are not covered. A native library that produces plain rows of bytes uses
:meth:`Mask.from_bytes`.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

__all__ = ["Mask"]

Run = tuple[int, int, "int | bytes"]
Row = "tuple[Run, ...] | None"

_SOLID = re.compile(rb"\xff{8,}")
_NONZERO = re.compile(rb"[\x01-\xff]+")


def _encode_row(row: bytes | bytearray | memoryview) -> tuple[Run, ...] | None:
    """The runs of one row of plain coverage bytes."""
    row = bytes(row)
    if not any(row):
        return None
    runs: list[Run] = []
    at = 0
    for solid in _SOLID.finditer(row):
        for part in _NONZERO.finditer(row, at, solid.start()):
            runs.append((part.start(), part.end() - part.start(), part.group()))
        runs.append((solid.start(), solid.end() - solid.start(), 255))
        at = solid.end()
    for part in _NONZERO.finditer(row, at):
        runs.append((part.start(), part.end() - part.start(), part.group()))
    return tuple(runs)


class Mask:
    """Coverage of the pixel rectangle ``(x, y, width, height)``; see the module docstring."""

    __slots__ = ("cost", "height", "rows", "width", "x", "y")

    def __init__(
        self,
        x: int,
        y: int,
        width: int,
        height: int,
        rows: Sequence[Row],
        cost: int | None = None,
    ) -> None:
        self.x = x
        self.y = y
        self.width = width
        self.height = height
        self.rows = tuple(rows)
        #: A rough number of bytes the mask holds, for caches.
        self.cost = cost if cost is not None else self._cost()

    def _cost(self) -> int:
        total = 96 + 8 * len(self.rows)
        for row in self.rows:
            if row:
                total += 64 + 72 * len(row)
                for run in row:
                    if type(run[2]) is bytes:
                        total += len(run[2])
        return total

    @classmethod
    def from_bytes(
        cls,
        x: int,
        y: int,
        width: int,
        height: int,
        data: bytes | bytearray | memoryview,
        stride: int | None = None,
    ) -> Mask:
        """A mask from plain 8-bit coverage rows, ``height`` rows of ``width`` bytes (``stride`` apart)."""
        stride = width if stride is None else stride
        if width < 0 or height < 0 or stride < width:
            raise ValueError("bad mask size")
        need = stride * (height - 1) + width if height else 0
        if len(data) < need:
            raise ValueError(
                f"a {width}x{height} mask needs {need} bytes, got {len(data)}"
            )
        view = memoryview(data)
        rows = [
            _encode_row(view[i * stride : i * stride + width]) for i in range(height)
        ]
        return cls(x, y, width, height, rows)

    def to_bytes(self) -> bytes:
        """The mask as ``width * height`` plain coverage bytes."""
        out = bytearray(self.width * self.height)
        for ry, row in enumerate(self.rows):
            base = ry * self.width
            for x, n, cov in row or ():
                out[base + x : base + x + n] = (
                    cov if type(cov) is bytes else bytes((cov,)) * n
                )
        return bytes(out)

    def translated(self, dx: int, dy: int) -> Mask:
        """The same mask ``dx`` and ``dy`` pixels away (rows are shared)."""
        return Mask(
            self.x + dx, self.y + dy, self.width, self.height, self.rows, self.cost
        )

    def cropped(self, x0: int, y0: int, x1: int, y1: int) -> Mask | None:
        """The part inside the device rectangle ``(x0, y0, x1, y1)``, or ``None`` if there is none."""
        nx0, ny0 = max(self.x, x0), max(self.y, y0)
        nx1, ny1 = min(self.x + self.width, x1), min(self.y + self.height, y1)
        if nx1 <= nx0 or ny1 <= ny0:
            return None
        if (nx0, ny0, nx1, ny1) == (
            self.x,
            self.y,
            self.x + self.width,
            self.y + self.height,
        ):
            return self
        left, right = nx0 - self.x, nx1 - self.x
        rows: list[Row] = []
        for row in self.rows[ny0 - self.y : ny1 - self.y]:
            if not row:
                rows.append(None)
                continue
            if row[0][0] >= left and row[-1][0] + row[-1][1] <= right:
                rows.append(tuple((x - left, n, c) for x, n, c in row))
                continue
            kept: list[Run] = []
            for x, n, cov in row:
                a, b = max(x, left), min(x + n, right)
                if b <= a:
                    continue
                if type(cov) is bytes and (a, b) != (x, x + n):
                    cov = cov[a - x : b - x]
                kept.append((a - left, b - a, cov))
            rows.append(tuple(kept) if kept else None)
        return Mask(nx0, ny0, nx1 - nx0, ny1 - ny0, rows)

    def __repr__(self) -> str:
        return f"Mask(x={self.x}, y={self.y}, {self.width}x{self.height})"
