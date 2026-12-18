"""Transformed content in the raster backend (step 6d-2c-2, ADR 0026).

:func:`lower` rewrites a display list with ``PushTransform`` pairs into one
whose commands are already where they are drawn, so the rest of the backend
knows nothing of matrices:

- Under a move by whole pixels or an axis aligned scale with positive factors,
  each command's coordinates are mapped. Boxes, borders, radii, images and
  gradients are computed at their final size, so a box at ``scale(4)`` is
  sharp, and a whole-pixel translation gives exactly the pixels of the same
  offset by ``position: relative``. Edges are snapped to pixels as everywhere
  else; Chrome anti-aliases the fractional edges of a scaled box.
- Under anything else (rotation, skew, a flip, or a move by a fraction of a
  pixel, which Chrome does not snap), the content becomes a :class:`Turn`: it
  is drawn into a layer in its own space, scaled by the lengths of the
  matrix's columns so that it is sharp, and the layer is resampled through the
  rest of the matrix with bilinear sampling, which anti-aliases the edges.
- Text, ``background-clip: text`` and linear and conic gradients under unequal
  scales cannot be mapped, so each becomes a :class:`Turn` of its own.

Turns are flat: a rotation inside a rotation is resampled once, through the
product, when nothing else is drawn between the two.
"""

from __future__ import annotations

import math
from dataclasses import replace

from fastenough.utils.progress import _Work

from ..display_list import (
    DrawBorder,
    DrawGradient,
    DrawImage,
    DrawLine,
    DrawPath,
    DrawShadow,
    DrawText,
    DrawTextClip,
    DrawTiledImage,
    FillRect,
    PopClip,
    PopGroup,
    PopTransform,
    PushClip,
    PushGroup,
    PushTransform,
)
from ..geometry import Edges, Point, Rect, Size
from ..vector.transform import Transform

__all__ = ["EndTurn", "Turn", "lower", "resample"]

#: Coordinates are kept inside this, so that snapping stays finite.
_FAR = 1e12
#: A translation this close to a whole pixel is one.
_WHOLE = 1.0 / 512.0
_TEXT = (DrawText, DrawTextClip)


class Turn:
    """Stands in a lowered list for the start of a resampled layer.

    ``matrix`` takes the coordinates of the commands up to the matching
    :class:`EndTurn` to those around it. ``length`` commands follow up to and
    including that one, which is at ``end`` in the list; ``bounds``, in the
    coordinates inside, is filled in by the planning pass.
    """

    __slots__ = ("bounds", "end", "groups", "length", "matrix", "turns")

    def __init__(self, matrix: Transform) -> None:
        self.matrix = matrix
        self.end = 0
        self.length = 0
        #: Groups and turns inside, to skip their plans with the content.
        self.groups = 0
        self.turns = 0
        self.bounds: tuple[float, float, float, float] | None = None


class EndTurn:
    """Stands for the end of the innermost :class:`Turn`."""

    __slots__ = ()


_END = EndTurn()


def _near(value: float) -> float:
    return max(-_FAR, min(_FAR, value))


class _Map:
    """An axis aligned scale with positive factors, and a move."""

    __slots__ = ("e", "f", "sx", "sy")

    def __init__(self, t: Transform) -> None:
        self.sx, self.sy, self.e, self.f = t.a, t.d, t.e, t.f

    @property
    def scales(self) -> bool:
        return self.sx != 1.0 or self.sy != 1.0

    def x(self, x: float) -> float:
        return _near(self.sx * x + self.e)

    def y(self, y: float) -> float:
        return _near(self.sy * y + self.f)

    def point(self, p: Point) -> Point:
        return Point(self.x(p.x), self.y(p.y))

    def rect(self, r: Rect) -> Rect:
        return Rect(
            self.x(r.x),
            self.y(r.y),
            _near(self.sx * r.width),
            _near(self.sy * r.height),
        )

    def radii(self, radii):
        if radii is None or not self.scales:
            return radii
        return tuple((_near(rx * self.sx), _near(ry * self.sy)) for rx, ry in radii)

    def length(self, value: float) -> float:
        """A length with no direction, as a blur."""
        if not self.scales:
            return value
        return _near(value * math.sqrt(self.sx) * math.sqrt(self.sy))

    def apply(self, cmd):
        """``cmd`` where it is drawn, or ``None`` when it cannot be mapped."""
        kind = type(cmd)
        if kind is FillRect:
            return replace(cmd, rect=self.rect(cmd.rect), radii=self.radii(cmd.radii))
        if kind is PushClip:
            return PushClip(self.rect(cmd.rect), self.radii(cmd.radii))
        if kind is DrawBorder:
            w = cmd.widths
            return replace(
                cmd,
                rect=self.rect(cmd.rect),
                widths=Edges(
                    _near(w.top * self.sy),
                    _near(w.right * self.sx),
                    _near(w.bottom * self.sy),
                    _near(w.left * self.sx),
                ),
                radii=self.radii(cmd.radii),
            )
        if kind is DrawImage:
            return replace(
                cmd,
                rect=self.rect(cmd.rect),
                clip_rect=None if cmd.clip_rect is None else self.rect(cmd.clip_rect),
                radii=self.radii(cmd.radii),
            )
        if kind is DrawPath:
            matrix = Transform(self.sx, 0.0, 0.0, self.sy, self.e, self.f)
            return replace(cmd, transform=matrix @ cmd.transform)
        if kind is DrawShadow:
            return replace(
                cmd,
                rect=self.rect(cmd.rect),
                offset=Point(
                    _near(cmd.offset.x * self.sx), _near(cmd.offset.y * self.sy)
                ),
                blur=self.length(cmd.blur),
                spread=self.length(cmd.spread),
                radii=self.radii(cmd.radii),
            )
        if kind is DrawLine:
            if self.scales and (cmd.shadows or cmd.start.y != cmd.end.y):
                return None
            return replace(
                cmd,
                start=self.point(cmd.start),
                end=self.point(cmd.end),
                thickness=_near(cmd.thickness * self.sy),
            )
        if kind is DrawText:
            if self.scales:
                return None
            return replace(cmd, origin=self.point(cmd.origin))
        if kind is DrawTiledImage or kind is DrawGradient:
            changes = {}
            if kind is DrawGradient and self.scales:
                g = cmd.gradient
                if g.kind != "radial" and self.sx != self.sy:
                    return None  # its lines of one colour would turn
                if g.kind == "conic":
                    cx, cy, degrees = g.geometry
                    geometry = (cx * self.sx, cy * self.sy, degrees)
                else:
                    x0, y0, x1, y1 = g.geometry
                    geometry = (x0 * self.sx, y0 * self.sy, x1 * self.sx, y1 * self.sy)
                changes["gradient"] = replace(g, geometry=tuple(map(_near, geometry)))
            return replace(
                cmd,
                clip_rect=None if cmd.clip_rect is None else self.rect(cmd.clip_rect),
                origin=self.point(cmd.origin),
                tile_size=Size(
                    _near(cmd.tile_size.width * self.sx),
                    _near(cmd.tile_size.height * self.sy),
                ),
                spacing=Size(
                    _near(cmd.spacing.width * self.sx),
                    _near(cmd.spacing.height * self.sy),
                ),
                radii=self.radii(cmd.radii),
                **changes,
            )
        if kind is DrawTextClip:
            if self.scales:
                return None
            return DrawTextClip(
                tuple(self.apply(c) for c in cmd.content),
                tuple(self.apply(c) for c in cmd.mask),
            )
        return cmd  # PopClip, the groups


def _classify(t: Transform) -> tuple[Transform | None, Transform | None]:
    """``(turn, inner)`` for content under ``t``: the matrix to resample it
    through, or ``None`` when its commands can be mapped instead, and the map
    to apply to them."""
    if t.b == 0.0 and t.c == 0.0 and t.a > 0.0 and t.d > 0.0:
        if t.a != 1.0 or t.d != 1.0:
            return None, t
        x, y = round(t.e), round(t.f)
        if abs(t.e - x) <= _WHOLE and abs(t.f - y) <= _WHOLE:
            return None, Transform.translate(x, y) if x or y else None
        return t, None
    # Scale the content by the lengths of the columns, turn it by the rest.
    sx, sy = math.hypot(t.a, t.b), math.hypot(t.c, t.d)
    if not (0.0 < sx < _FAR and 0.0 < sy < _FAR):
        return t, None
    rest = Transform(t.a / sx, t.b / sx, t.c / sy, t.d / sy, t.e, t.f)
    return rest, None if sx == sy == 1.0 else Transform.scale(sx, sy)


def lower(commands, work: _Work | None = None) -> list:
    """``commands`` with every ``PushTransform`` pair resolved (see the module
    docstring)."""
    out: list = []
    current: Transform | None = None  # applies to the commands being read
    mapping: _Map | None = None
    open_pairs: list[tuple[Transform | None, _Map | None, int]] = []
    pushes = []  # number of groups and turns seen at each open turn
    groups = turns = 0
    for at, cmd in enumerate(commands):
        if work is not None and not at & 255:
            work.tick()
        kind = type(cmd)
        if kind is PushTransform:
            total = cmd.matrix if current is None else current @ cmd.matrix
            turn, inner = _classify(total)
            if turn is None:
                open_pairs.append((current, mapping, -1))
            else:
                open_pairs.append((current, mapping, len(out)))
                pushes.append((groups, turns))
                turns += 1
                out.append(Turn(turn))
            current = inner
            mapping = None if current is None else _Map(current)
        elif kind is PopTransform:
            if not open_pairs:
                continue
            current, mapping, start = open_pairs.pop()
            if start >= 0:
                before = pushes.pop()
                _close(out, start, groups - before[0], turns - before[1] - 1)
        else:
            if kind is PushGroup:
                groups += 1
            if mapping is None or kind is PopClip or kind is PushGroup:
                out.append(cmd)
                continue
            if kind is PopGroup:
                out.append(cmd)
                continue
            mapped = mapping.apply(cmd)
            if mapped is None:
                assert current is not None
                turn = Turn(current)
                out.append(turn)
                out.append(cmd)
                _close(out, len(out) - 2, 0, 0)
                turns += 1
            else:
                out.append(mapped)
    while open_pairs:  # an unbalanced list
        current, mapping, start = open_pairs.pop()
        if start >= 0:
            before = pushes.pop()
            _close(out, start, groups - before[0], turns - before[1] - 1)
    if any(c is None for c in out):
        # Merged pairs left holes: renumber the ends.
        kept: list = []
        starts: list[tuple[Turn, int]] = []
        for cmd in out:
            if cmd is None:
                continue
            if type(cmd) is Turn:
                starts.append((cmd, len(kept)))
            elif cmd is _END:
                turn, start = starts.pop()
                turn.end, turn.length = len(kept), len(kept) - start
            kept.append(cmd)
        return kept
    return out


def _close(out: list, start: int, groups: int, turns: int) -> None:
    """End the turn at ``out[start]``, merging a turn that is all it holds."""
    turn = out[start]
    turn.groups, turn.turns = groups, turns
    child = out[start + 1] if len(out) > start + 1 else None
    if type(child) is Turn and child.end == len(out) - 1:
        merged = turn.matrix @ child.matrix
        if merged.inverse() is not None:
            turn.matrix = merged
            turn.turns -= 1
            out[start + 1] = None
            out[child.end] = None
    turn.end = len(out)
    turn.length = len(out) - start
    out.append(_END)


# -- resampling ----------------------------------------------------------------


def resample(
    layer: bytearray,
    width: int,
    height: int,
    inverse: Transform,
    out_box: tuple[int, int, int, int],
    sharp: tuple[float, float],
    work: _Work | None = None,
) -> bytearray:
    """The straight-alpha pixels of ``out_box`` of a picture of ``layer``.

    ``inverse`` takes a point of the output (pixel corners as coordinates) to
    one of the layer. Sampling is bilinear, premultiplied, and transparent
    outside the layer; ``sharp`` narrows the blend along each axis of the
    layer by the factor it is enlarged by, so that an enlarged layer keeps
    crisp, anti-aliased edges.
    """
    x0, y0, x1, y1 = out_box
    w, h = x1 - x0, y1 - y0
    out = bytearray(w * h * 4)
    if w <= 0 or h <= 0 or width <= 0 or height <= 0:
        return out
    # A transparent pixel all round: sampling needs no bounds checks.
    pw, ph = width + 2, height + 2
    padded = bytearray(pw * ph * 4)
    row = width * 4
    for j in range(height):
        at = ((j + 1) * pw + 1) * 4
        padded[at : at + row] = layer[j * row : (j + 1) * row]
    source = memoryview(bytes(padded)).cast("I")
    data = source.cast("B")
    target = memoryview(out).cast("I")
    du, dv = inverse.a, inverse.b
    kx, ky = sharp
    memo: dict[tuple, int] = {}
    pack = memoryview(bytearray(4))
    word = pack.cast("I")
    for j in range(h):
        if work is not None and not j & 15:
            work.tick()
        # In the padded layer, the sample of pixel (i, j) is at u + i * du.
        u, v = inverse.apply(x0 + 0.5, y0 + j + 0.5)
        u += 0.5
        v += 0.5
        first, last = 0, w
        for start, step, limit in ((u, du, pw - 1), (v, dv, ph - 1)):
            if step > 1e-12 or step < -1e-12:
                a, b = -start / step, (limit - start) / step
                if a > b:
                    a, b = b, a
                first = max(first, math.floor(max(-1.0, min(a, w + 1.0))))
                last = min(last, math.ceil(max(-1.0, min(b, w + 1.0))) + 1)
            elif not 0.0 <= start < limit:
                last = 0
        base = j * w
        u += first * du
        v += first * dv
        for i in range(first, last):
            if 0.0 <= u < pw - 1 and 0.0 <= v < ph - 1:
                iu, iv = int(u), int(v)
                at = iv * pw + iu
                p = source[at]
                q = source[at + 1]
                r = source[at + pw]
                s = source[at + pw + 1]
                if p == q == r == s:
                    target[base + i] = p
                else:
                    fx, fy = u - iu, v - iv
                    if kx > 1.0:
                        fx = min(1.0, max(0.0, (fx - 0.5) * kx + 0.5))
                    if ky > 1.0:
                        fy = min(1.0, max(0.0, (fy - 0.5) * ky + 0.5))
                    wx, wy = int(fx * 64.0 + 0.5), int(fy * 64.0 + 0.5)
                    key = (p, q, r, s, wx, wy)
                    value = memo.get(key)
                    if value is None:
                        _mix(data, at * 4, pw * 4, wx, wy, pack)
                        value = word[0]
                        if len(memo) < 1 << 16:
                            memo[key] = value
                    target[base + i] = value
            u += du
            v += dv
    return out


def _mix(
    data: memoryview, at: int, stride: int, wx: int, wy: int, out: memoryview
) -> None:
    """The blend of the four pixels at ``at`` into ``out``."""
    red = green = blue = alpha = 0
    for offset, weight in (
        (0, (64 - wx) * (64 - wy)),
        (4, wx * (64 - wy)),
        (stride, (64 - wx) * wy),
        (stride + 4, wx * wy),
    ):
        i = at + offset
        a = data[i + 3] * weight
        if a:
            red += data[i] * a
            green += data[i + 1] * a
            blue += data[i + 2] * a
            alpha += a
    if not alpha:
        out[0] = out[1] = out[2] = out[3] = 0
        return
    half = alpha // 2
    out[0] = (red + half) // alpha
    out[1] = (green + half) // alpha
    out[2] = (blue + half) // alpha
    out[3] = (alpha + 2048) >> 12
