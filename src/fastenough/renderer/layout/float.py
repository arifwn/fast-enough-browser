"""Float exclusions and placement (CSS 2.2 §9.5, §9.5.1, §9.5.2).

A :class:`FloatContext` belongs to one block formatting context and holds the
floats placed in it, in the coordinates of the BFC root's content box. Each
side keeps a *profile*: a sorted list of non-overlapping ``(top, bottom,
edge)`` segments giving the furthest edge any float of that side reaches at
each height. A new float always starts at or below every earlier float
(rule 5) and, on its own side, never reaches less far than the profile it is
placed against, so adding one replaces the segments it covers by a single
one: adding is amortized constant time. Segments above the queried height
are dropped as the layout moves down, so a query only ever sees the floats
that are still alive at the current position, never every float placed so
far. A negative margin that moves content above an earlier query can miss an
expired float (a documented gap).
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right

__all__ = ["FloatContext", "FloatEnv", "logical_float_side"]

_INF = float("inf")
_EPS = 1e-6


def logical_float_side(value: str, direction: str) -> str:
    """Map a computed ``float`` or ``clear`` value to a physical side.

    ``inline-start``/``inline-end`` follow ``direction`` of the containing
    block. ``none``, ``both``, ``left`` and ``right`` map to themselves.
    """
    if value == "inline-start":
        return "right" if direction == "rtl" else "left"
    if value == "inline-end":
        return "left" if direction == "rtl" else "right"
    return value


class _Profile:
    """Piecewise-constant maximum of ``edge`` over vertical segments."""

    __slots__ = ("ends", "lo", "starts", "vals")

    def __init__(self) -> None:
        self.starts: list[float] = []
        self.ends: list[float] = []
        self.vals: list[float] = []
        self.lo = 0

    def drop_before(self, y: float) -> None:
        """Forget segments that end at or above ``y``."""
        ends = self.ends
        lo = self.lo
        n = len(ends)
        while lo < n and ends[lo] <= y:
            lo += 1
        if lo > 64 and lo * 2 > n:
            del self.starts[:lo]
            del ends[:lo]
            del self.vals[:lo]
            lo = 0
        self.lo = lo

    def query(self, y0: float, y1: float) -> float:
        """Largest edge over ``[y0, y1)`` (``[y0, y0]`` when empty), or ``-inf``."""
        ends = self.ends
        n = len(ends)
        if self.lo >= n or ends[-1] <= y0:
            return -_INF
        starts = self.starts
        i = bisect_right(ends, y0, self.lo)
        best = -_INF
        vals = self.vals
        if y1 <= y0:
            if i < n and starts[i] <= y0:
                return vals[i]
            return best
        while i < n and starts[i] < y1:
            best = max(best, vals[i])
            i += 1
        return best

    def next_end(self, y0: float, y1: float) -> float:
        """Smallest segment end above ``y0`` among segments touching the band."""
        ends = self.ends
        n = len(ends)
        if self.lo >= n or ends[-1] <= y0:
            return _INF
        starts = self.starts
        i = bisect_right(ends, y0, self.lo)
        if i < n and (starts[i] < y1 or starts[i] <= y0):
            return ends[i]
        return _INF

    def add(self, top: float, bottom: float, val: float) -> None:
        """Raise the profile to at least ``val`` over ``[top, bottom)``."""
        if bottom <= top:
            return
        starts = self.starts
        ends = self.ends
        vals = self.vals
        n = len(ends)
        if self.lo >= n or ends[-1] <= top:
            if self.lo < n and ends[-1] == top and vals[-1] == val:
                ends[-1] = bottom
            else:
                starts.append(top)
                ends.append(bottom)
                vals.append(val)
            return
        i0 = bisect_right(ends, top, self.lo)
        i1 = bisect_left(starts, bottom, i0)
        new: list[tuple[float, float, float]] = []
        cur = top
        for k in range(i0, i1):
            s, e, v = starts[k], ends[k], vals[k]
            if s < top:
                new.append((s, top, v))
            lo_edge = max(cur, s)
            if s > cur:
                new.append((cur, s, val))
            hi_edge = min(bottom, e)
            new.append((lo_edge, hi_edge, max(val, v)))
            if e > bottom:
                new.append((bottom, e, v))
            cur = hi_edge
        if cur < bottom:
            new.append((cur, bottom, val))
        merged: list[tuple[float, float, float]] = []
        for seg in new:
            if merged and merged[-1][2] == seg[2] and merged[-1][1] == seg[0]:
                merged[-1] = (merged[-1][0], seg[1], seg[2])
            else:
                merged.append(seg)
        starts[i0:i1] = [m[0] for m in merged]
        ends[i0:i1] = [m[1] for m in merged]
        vals[i0:i1] = [m[2] for m in merged]


class FloatContext:
    """The floats of one block formatting context (``width`` is its content width)."""

    __slots__ = (
        "_left",
        "_right",
        "count",
        "last_top",
        "left_bottom",
        "right_bottom",
        "width",
    )

    def __init__(self, width: float) -> None:
        self.width = width
        self._left = _Profile()
        self._right = _Profile()
        self.last_top = -_INF
        self.left_bottom = -_INF
        self.right_bottom = -_INF
        self.count = 0

    @property
    def max_bottom(self) -> float:
        """Bottom of the lowest float placed so far (``-inf`` when none)."""
        return max(self.left_bottom, self.right_bottom)

    def prune(self, y: float) -> None:
        """Forget segments that end at or above ``y``."""
        self._left.drop_before(y)
        self._right.drop_before(y)

    def band(self, y: float, height: float) -> tuple[float, float]:
        """Return ``(left_edge, right_edge)`` of the free space over a band.

        ``left_edge`` is ``-inf`` and ``right_edge`` is ``inf`` when no float
        intersects ``[y, y + height)``.
        """
        lx = self._left.query(y, y + height)
        rx = -self._right.query(y, y + height)
        return lx, rx

    def next_change(self, y: float, height: float) -> float:
        """Next height at which a float intersecting the band ends, or ``inf``."""
        return min(
            self._left.next_end(y, y + height),
            self._right.next_end(y, y + height),
        )

    def clear_y(self, clear: str) -> float:
        """Lowest bottom edge of the floats that ``clear`` (a physical side) clears."""
        if clear == "left":
            return self.left_bottom
        if clear == "right":
            return self.right_bottom
        if clear == "both":
            return max(self.left_bottom, self.right_bottom)
        return -_INF

    def place(
        self,
        side: str,
        margin_w: float,
        margin_h: float,
        cb_left: float,
        cb_right: float,
        y_min: float,
    ) -> tuple[float, float]:
        """Place a float's margin box and return its top-left corner.

        ``side`` is ``"left"`` or ``"right"``. ``y_min`` is the lowest of the
        constraints the caller knows (the line or block position, and
        clearance); the float is also never above an earlier float (§9.5.1
        rule 5). The result follows rules 1 to 9: as high as possible, then as
        far to its side as possible; a float that does not fit beside earlier
        floats moves down, and one wider than the containing block still goes
        to its edge.
        """
        y = max(self.last_top, y_min)
        while True:
            lx, rx = self.band(y, margin_h)
            left = max(lx, cb_left)
            right = min(rx, cb_right)
            if lx <= cb_left and rx >= cb_right:
                break
            if margin_w <= right - left + _EPS:
                break
            ny = self.next_change(y, margin_h)
            if ny == _INF or ny <= y:
                break
            y = ny
        x = left if side == "left" else right - margin_w
        self.last_top = y
        bottom = y + margin_h
        if side == "left":
            self._left.add(y, bottom, x + margin_w)
            self.left_bottom = max(self.left_bottom, bottom)
        else:
            self._right.add(y, bottom, -x)
            self.right_bottom = max(self.right_bottom, bottom)
        self.count += 1
        return x, y


class FloatEnv:
    """What an inline formatting context needs to place the floats it meets.

    ``origin_x``/``origin_y`` are the BFC coordinates of the block's content
    box; ``cb_left``/``cb_right`` bound the containing block (also BFC
    coordinates). Floats placed during layout are appended to ``placed`` as
    ``(box, x, y)``, the top-left corner of the float's margin box in BFC
    coordinates.
    """

    __slots__ = ("cb_left", "cb_right", "context", "origin_x", "origin_y", "placed")

    def __init__(
        self,
        context: FloatContext,
        origin_x: float,
        origin_y: float,
        cb_left: float,
        cb_right: float,
    ) -> None:
        self.context = context
        self.origin_x = origin_x
        self.origin_y = origin_y
        self.cb_left = cb_left
        self.cb_right = cb_right
        self.placed: list[tuple[object, float, float]] = []
