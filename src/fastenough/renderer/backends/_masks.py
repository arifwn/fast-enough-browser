"""Coverage mask arithmetic for the raster backend (steps 6d and 6d-2a).

Masks come from a :class:`~fastenough.renderer.vector.PathRasterizer`, so this
works on the runs a replacement rasterizer returns too.
"""

from __future__ import annotations

from collections.abc import Callable

from ..vector import Mask

__all__ = ["intersect", "subtract"]


def intersect(
    a: Mask, b: Mask, tick: Callable[[], object] | None = None
) -> Mask | None:
    """The product of two masks' coverage, or ``None`` if nothing is left."""
    x0, y0 = max(a.x, b.x), max(a.y, b.y)
    x1 = min(a.x + a.width, b.x + b.width)
    y1 = min(a.y + a.height, b.y + b.height)
    if x1 <= x0 or y1 <= y0:
        return None
    rows: list[tuple | None] = []
    covered = False
    for y in range(y0, y1):
        if tick is not None and not y & 63:
            tick()
        ra, rb = a.rows[y - a.y], b.rows[y - b.y]
        if not ra or not rb:
            rows.append(None)
            continue
        row: list[tuple] = []
        i = j = 0
        while i < len(ra) and j < len(rb):
            ax, an, ac = ra[i]
            bx, bn, bc = rb[j]
            ax += a.x
            bx += b.x
            lo, hi = max(ax, bx, x0), min(ax + an, bx + bn, x1)
            if hi > lo:
                n = hi - lo
                if type(ac) is bytes:
                    ac = ac[lo - ax : hi - ax]
                if type(bc) is bytes:
                    bc = bc[lo - bx : hi - bx]
                row.append((lo - x0, n, _product(ac, bc, n)))
            if ax + an <= bx + bn:
                i += 1
            else:
                j += 1
        if row:
            covered = True
            rows.append(tuple(row))
        else:
            rows.append(None)
    if not covered:
        return None
    return Mask(x0, y0, x1 - x0, y1 - y0, rows)


def _product(a: int | bytes, b: int | bytes, n: int) -> int | bytes:
    if type(a) is int:
        if a == 255:
            return b
        if type(b) is int:
            return (a * b + 127) // 255
        return bytes((a * c + 127) // 255 for c in b)
    if type(b) is int:
        if b == 255:
            return a
        return bytes((b * c + 127) // 255 for c in a)
    return bytes((c * d + 127) // 255 for c, d in zip(a, b, strict=True))


def subtract(
    a: Mask, b: Mask | None, tick: Callable[[], object] | None = None
) -> Mask | None:
    """The coverage of ``a`` less that of a shape ``b`` that lies inside it."""
    if b is None:
        return a
    rows: list[tuple | None] = []
    covered = False
    for ry, ra in enumerate(a.rows):
        if tick is not None and not ry & 63:
            tick()
        by = a.y + ry - b.y
        rb = b.rows[by] if 0 <= by < b.height else None
        if not ra or not rb:
            rows.append(ra)
            covered = covered or bool(ra)
            continue
        row: list[tuple] = []
        for ax, an, ac in ra:
            start, end = a.x + ax, a.x + ax + an
            at = start
            for bx, bn, bc in rb:
                lo, hi = max(at, b.x + bx), min(end, b.x + bx + bn)
                if hi <= lo:
                    continue
                if lo > at:
                    part = ac if type(ac) is int else ac[at - start : lo - start]
                    row.append((at - a.x, lo - at, part))
                ca = ac if type(ac) is int else ac[lo - start : hi - start]
                cb = bc if type(bc) is int else bc[lo - b.x - bx : hi - b.x - bx]
                rest = _difference(ca, cb, hi - lo)
                if rest != 0:
                    row.append((lo - a.x, hi - lo, rest))
                at = hi
            if end > at:
                part = ac if type(ac) is int else ac[at - start :]
                row.append((at - a.x, end - at, part))
        covered = covered or bool(row)
        rows.append(tuple(row) or None)
    if not covered:
        return None
    return Mask(a.x, a.y, a.width, a.height, rows)


def _difference(a: int | bytes, b: int | bytes, n: int) -> int | bytes:
    if type(a) is int:
        if type(b) is int:
            return max(0, a - b)
        return bytes(max(0, a - c) for c in b)
    if type(b) is int:
        return bytes(max(0, c - b) for c in a)
    return bytes(max(0, c - d) for c, d in zip(a, b, strict=True))
