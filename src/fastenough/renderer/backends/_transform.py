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
import re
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
    PopMask,
    PopPathClip,
    PopTransform,
    PushClip,
    PushGroup,
    PushMask,
    PushPathClip,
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
_RUN = re.compile(rb"(.{4})\1*", re.DOTALL)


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
        if kind is PushPathClip:
            matrix = Transform(self.sx, 0.0, 0.0, self.sy, self.e, self.f)
            return PushPathClip(
                tuple((p, matrix @ t, rule) for p, t, rule in cmd.paths)
            )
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
        if kind is PushMask:
            layers = []
            for layer in cmd.layers:
                image = layer.image
                if image is not None:
                    image = self.apply(image)
                    if image is None:
                        return None
                layers.append(replace(layer, image=image))
            return PushMask(tuple(layers))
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


class _Layer:
    """An enclosing layer whose clip stack is non-empty."""

    __slots__ = (
        "inv",
        "scopes",
        "turn_inner",
        "turn_map",
        "turn_matrix",
        "turn_start",
    )

    def __init__(
        self,
        inv: Transform | None,
        turn_start: int = -1,
        turn_matrix: Transform | None = None,
        turn_inner: Transform | None = None,
        turn_map: _Map | None = None,
    ) -> None:
        self.inv = inv
        self.turn_start = turn_start
        self.turn_matrix = turn_matrix
        self.turn_inner = turn_inner
        self.turn_map = turn_map
        self.scopes: list[str] = []


def lower(commands, work: _Work | None = None) -> list:
    """``commands`` with every ``PushTransform`` pair resolved (see the module
    docstring).

    Nested transforms are composed and flattened into the enclosing layer so
    each level's content is resampled at most once into the coordinate space it
    is finally composited in. A ``Turn`` is only kept open as an enclosing
    layer while a ``PushClip`` is open inside it.
    """
    out: list = []
    full: Transform | None = None
    full_ok = True
    transform_stack: list[tuple[Transform | None, bool]] = []
    layers: list[_Layer] = [_Layer(None)]
    pushes: list[tuple[int, int]] = []
    groups = turns = 0
    singular_groups = singular_clips = 0

    turn_start = -1
    turn_matrix: Transform | None = None
    turn_inner: Transform | None = None
    turn_map: _Map | None = None

    want_rel: Transform | None = None
    want_turn: Transform | None = None
    want_inner: Transform | None = None
    want_map: _Map | None = None

    def _update_want() -> None:
        nonlocal want_rel, want_turn, want_inner, want_map
        inv = layers[-1].inv
        if inv is None:
            want_rel = full
        elif full is None:
            want_rel = inv
        else:
            want_rel = inv @ full
        if want_rel is None:
            want_turn = want_inner = want_map = None
        else:
            want_turn, want_inner = _classify(want_rel)
            want_map = None if want_inner is None else _Map(want_inner)

    def _open_turn(
        matrix: Transform, inner: Transform | None, mapping: _Map | None
    ) -> None:
        nonlocal turn_start, turn_matrix, turn_inner, turn_map, turns
        turn_start = len(out)
        turn_matrix = matrix
        turn_inner = inner
        turn_map = mapping
        pushes.append((groups, turns))
        turns += 1
        out.append(Turn(matrix))

    def _close_turn() -> None:
        nonlocal turn_start, turn_matrix, turn_inner, turn_map
        if turn_start < 0:
            return
        before = pushes.pop()
        _close(out, turn_start, groups - before[0], turns - before[1] - 1)
        turn_start = -1
        turn_matrix = None
        turn_inner = None
        turn_map = None

    for at, cmd in enumerate(commands):
        if work is not None and not at & 255:
            work.tick()
        kind = type(cmd)
        if kind is PushTransform:
            transform_stack.append((full, full_ok))
            full = cmd.matrix if full is None else full @ cmd.matrix
            full_ok = full.inverse() is not None
            if full_ok:
                _update_want()
        elif kind is PopTransform:
            if not transform_stack:
                continue
            full, full_ok = transform_stack.pop()
            if full_ok:
                _update_want()
        elif kind is PushGroup:
            if not full_ok:
                singular_groups += 1
                continue
            _close_turn()
            layers[-1].scopes.append("group")
            groups += 1
            out.append(cmd)
        elif kind is PopGroup:
            if not full_ok and singular_groups:
                singular_groups -= 1
                continue
            _close_turn()
            if layers[-1].scopes and layers[-1].scopes[-1] == "group":
                layers[-1].scopes.pop()
            out.append(cmd)
        elif kind is PushClip or kind is PushPathClip or kind is PushMask:
            if not full_ok:
                singular_clips += 1
                continue
            turning, inner, mapping = want_turn, want_inner, want_map
            mapped = cmd if mapping is None else mapping.apply(cmd)
            if mapped is None:
                # A mask with a gradient that this map would distort: what it
                # masks is resampled with it.
                turning, inner, mapping, mapped = want_rel, None, None, cmd
            if turning is None:
                _close_turn()
                layers[-1].scopes.append("clip")
                out.append(mapped)
                groups += kind is PushMask
            else:
                if turn_start < 0 or turn_matrix != turning or turn_inner != inner:
                    _close_turn()
                    _open_turn(turning, inner, mapping)
                out.append(mapped)
                groups += kind is PushMask
                t_inv = turning.inverse()
                assert t_inv is not None
                prev_inv = layers[-1].inv
                new_inv = t_inv if prev_inv is None else t_inv @ prev_inv
                layers.append(
                    _Layer(new_inv, turn_start, turn_matrix, turn_inner, turn_map)
                )
                layers[-1].scopes.append("clip")
                turn_start = -1
                turn_matrix = None
                turn_inner = None
                turn_map = None
                _update_want()
        elif kind is PopClip or kind is PopPathClip or kind is PopMask:
            if not full_ok and singular_clips:
                singular_clips -= 1
                continue
            _close_turn()
            out.append(cmd)
            if layers[-1].scopes and layers[-1].scopes[-1] == "clip":
                layers[-1].scopes.pop()
            if len(layers) > 1 and not layers[-1].scopes:
                frame = layers.pop()
                turn_start = frame.turn_start
                turn_matrix = frame.turn_matrix
                turn_inner = frame.turn_inner
                turn_map = frame.turn_map
                _update_want()
        else:
            if not full_ok:
                continue
            mapped = cmd if want_map is None else want_map.apply(cmd)
            if mapped is None:
                assert want_rel is not None
                if turn_start < 0 or turn_matrix != want_rel or turn_inner is not None:
                    _close_turn()
                    _open_turn(want_rel, None, None)
                out.append(cmd)
            elif want_turn is None:
                _close_turn()
                out.append(mapped)
            else:
                if (
                    turn_start < 0
                    or turn_matrix != want_turn
                    or turn_inner != want_inner
                ):
                    _close_turn()
                    _open_turn(want_turn, want_inner, want_map)
                out.append(mapped)
    _close_turn()
    while len(layers) > 1:
        frame = layers.pop()
        turn_start = frame.turn_start
        _close_turn()
    return out


def _close(out: list, start: int, groups: int, turns: int) -> None:
    """End the turn at ``out[start]``."""
    turn = out[start]
    turn.groups, turn.turns = groups, turns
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
    row = width * 4
    sx0 = sx1 = sy0 = sy1 = 0
    solid_px = b""
    if width >= 4 and height >= 4:
        mid_y = height // 2
        mid_row = bytes(layer[mid_y * row : (mid_y + 1) * row])
        best_len = 0
        for m in _RUN.finditer(mid_row):
            mlen = m.end() - m.start()
            if mlen > best_len:
                best_len = mlen
                sx0, sx1 = m.start() // 4, m.end() // 4
                solid_px = m.group(1)
        if sx1 - sx0 >= 16:
            span = solid_px * (sx1 - sx0)
            sy0 = mid_y
            while (
                sy0 > 0
                and layer[(sy0 - 1) * row + sx0 * 4 : (sy0 - 1) * row + sx1 * 4] == span
            ):
                sy0 -= 1
            sy1 = mid_y + 1
            while (
                sy1 < height
                and layer[sy1 * row + sx0 * 4 : sy1 * row + sx1 * 4] == span
            ):
                sy1 += 1
            if sy1 - sy0 < 4:
                sx0 = sx1 = sy0 = sy1 = 0
        else:
            sx0 = sx1 = 0
    if sx0 == 0 and sy0 == 0 and sx1 == width and sy1 == height and solid_px[3] == 0:
        return out
    # A transparent pixel all round: sampling needs no bounds checks.
    pw, ph = width + 2, height + 2
    padded = bytearray(pw * ph * 4)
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
        if sx1 - sx0 >= 2 and sy1 - sy0 >= 2 and first < last:
            inf, inl = first, last
            u_lo, u_hi = float(sx0 + 1), float(sx1)
            v_lo, v_hi = float(sy0 + 1), float(sy1)
            for start, step, lo, hi in ((u, du, u_lo, u_hi), (v, dv, v_lo, v_hi)):
                if step > 1e-12 or step < -1e-12:
                    a, b = (lo - start) / step, (hi - start) / step
                    if a > b:
                        a, b = b, a
                    inf = max(inf, math.ceil(max(-1.0, min(a, w + 1.0))))
                    inl = min(inl, math.floor(max(-1.0, min(b, w + 1.0))) + 1)
                elif not (lo <= start < hi):
                    inl = 0
            while inf < inl:
                uu, vv = u + inf * du, v + inf * dv
                if u_lo <= uu < u_hi and v_lo <= vv < v_hi:
                    break
                inf += 1
            while inl > inf:
                uu, vv = u + (inl - 1) * du, v + (inl - 1) * dv
                if u_lo <= uu < u_hi and v_lo <= vv < v_hi:
                    break
                inl -= 1
            if inl > inf:
                if solid_px[3]:
                    out[(base + inf) * 4 : (base + inl) * 4] = solid_px * (inl - inf)
                spans = ((first, inf), (inl, last))
            else:
                spans = ((first, last),)
        else:
            spans = ((first, last),)
        u0, v0 = u, v
        for s_first, s_last in spans:
            if s_first >= s_last:
                continue
            u = u0 + s_first * du
            v = v0 + s_first * dv
            for i in range(s_first, s_last):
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
