"""TrueType ``loca`` and ``glyf`` parsing and Path conversion (step 6g, ADR 0028)."""

from __future__ import annotations

import struct

from fastenough.renderer.vector.path import CLOSE, LINE, MOVE, QUAD, Path

from ._tables import FontError

MAX_COMPOSITE_DEPTH = 32
MAX_COMPOSITE_COMPONENTS = 4096
MAX_GLYPH_POINTS = 100_000

_U16 = struct.Struct(">H")
_I16 = struct.Struct(">h")
_U32 = struct.Struct(">I")
_GLYPH_HEADER = struct.Struct(">5h")
_COMP_HEADER = struct.Struct(">HH")
_WORDS_SIGNED = struct.Struct(">hh")
_WORDS_UNSIGNED = struct.Struct(">HH")
_BYTES_SIGNED = struct.Struct(">bb")
_BYTES_UNSIGNED = struct.Struct(">BB")
_SCALE_2X2 = struct.Struct(">4h")

# Simple glyph flags
_ON_CURVE = 0x01
_X_SHORT = 0x02
_Y_SHORT = 0x04
_REPEAT = 0x08
_X_SAME_OR_POS = 0x10
_Y_SAME_OR_POS = 0x20

# Composite glyph flags
_ARG_WORDS = 0x0001
_ARGS_XY = 0x0002
_WE_HAVE_SCALE = 0x0008
_MORE_COMPONENTS = 0x0020
_WE_HAVE_XY_SCALE = 0x0040
_WE_HAVE_2X2 = 0x0080
_SCALED_OFFSET = 0x0800
_UNSCALED_OFFSET = 0x1000


def glyph_bounds_from_coords(
    coords: tuple[float, ...],
) -> tuple[float, float, float, float] | None:
    """Return ``(min_x, min_y, max_x, max_y)`` of ``Path.coords`` or ``None``."""
    if not coords:
        return None
    xs = coords[0::2]
    ys = coords[1::2]
    return (min(xs), min(ys), max(xs), max(ys))


def read_glyph_contours(
    glyf: bytes,
    loca: bytes,
    index_to_loc_format: int,
    num_glyphs: int,
    glyph_id: int,
) -> tuple[list[tuple[float, float]], list[int], list[bool]]:
    """Decode and flatten ``glyph_id`` into ``(points, end_pts, on_curve)``."""
    if glyph_id < 0 or glyph_id >= num_glyphs:
        raise FontError(f"glyph id {glyph_id} out of range (numGlyphs={num_glyphs})")
    return _decode_glyph(
        glyf,
        loca,
        index_to_loc_format,
        num_glyphs,
        glyph_id,
        depth=0,
        visiting=set(),
        budget=[MAX_COMPOSITE_COMPONENTS],
    )


def glyph_header_bounds(
    glyf: bytes,
    loca: bytes,
    index_to_loc_format: int,
    num_glyphs: int,
    glyph_id: int,
) -> tuple[int, int, int, int] | None:
    """Return ``(xMin, yMin, xMax, yMax)`` from the glyph header, or ``None`` if empty."""
    if glyph_id < 0 or glyph_id >= num_glyphs:
        raise FontError(f"glyph id {glyph_id} out of range (numGlyphs={num_glyphs})")
    start, end = _glyph_span(glyf, loca, index_to_loc_format, glyph_id)
    if start == end:
        return None
    if end - start < 10:
        raise FontError(f"glyph {glyph_id} record truncated")
    _, xmin, ymin, xmax, ymax = _GLYPH_HEADER.unpack_from(glyf, start)
    return xmin, ymin, xmax, ymax


def contours_to_path(
    points: list[tuple[float, float]],
    end_pts: list[int],
    on_curve: list[bool],
) -> Path:
    """Convert TrueType contours into a :class:`Path` in font units."""
    if not end_pts:
        return Path()
    verbs = bytearray()
    coords: list[float] = []
    add_verb = verbs.append
    add_coords = coords.extend

    start = 0
    for end in end_pts:
        n = end - start + 1
        if n <= 1:
            start = end + 1
            continue
        pts = points[start : end + 1]
        on = on_curve[start : end + 1]
        start = end + 1

        if on[0]:
            p0 = pts[0]
            add_verb(MOVE)
            add_coords(p0)
            i = 1
            while i < n:
                if on[i]:
                    add_verb(LINE)
                    add_coords(pts[i])
                    i += 1
                else:
                    cx, cy = pts[i]
                    if i + 1 < n:
                        nx, ny = pts[i + 1]
                        if on[i + 1]:
                            add_verb(QUAD)
                            add_coords((cx, cy, nx, ny))
                            i += 2
                        else:
                            add_verb(QUAD)
                            add_coords((cx, cy, (cx + nx) * 0.5, (cy + ny) * 0.5))
                            i += 1
                    else:
                        add_verb(QUAD)
                        add_coords((cx, cy, p0[0], p0[1]))
                        i += 1
            add_verb(CLOSE)
        elif on[n - 1]:
            p_start = pts[n - 1]
            add_verb(MOVE)
            add_coords(p_start)
            i = 0
            last = n - 1
            while i < last:
                if on[i]:
                    add_verb(LINE)
                    add_coords(pts[i])
                    i += 1
                else:
                    cx, cy = pts[i]
                    nx, ny = pts[i + 1]
                    if on[i + 1]:
                        add_verb(QUAD)
                        add_coords((cx, cy, nx, ny))
                        i += 2
                    else:
                        add_verb(QUAD)
                        add_coords((cx, cy, (cx + nx) * 0.5, (cy + ny) * 0.5))
                        i += 1
            add_verb(CLOSE)
        else:
            p0 = pts[0]
            plast = pts[n - 1]
            sx = (plast[0] + p0[0]) * 0.5
            sy = (plast[1] + p0[1]) * 0.5
            add_verb(MOVE)
            add_coords((sx, sy))
            i = 0
            while i < n:
                if on[i]:
                    add_verb(LINE)
                    add_coords(pts[i])
                    i += 1
                else:
                    cx, cy = pts[i]
                    if i + 1 < n:
                        nx, ny = pts[i + 1]
                        if on[i + 1]:
                            add_verb(QUAD)
                            add_coords((cx, cy, nx, ny))
                            i += 2
                        else:
                            add_verb(QUAD)
                            add_coords((cx, cy, (cx + nx) * 0.5, (cy + ny) * 0.5))
                            i += 1
                    else:
                        add_verb(QUAD)
                        add_coords((cx, cy, sx, sy))
                        i += 1
            add_verb(CLOSE)

    return Path(verbs, coords)


def _glyph_span(
    glyf: bytes, loca: bytes, index_to_loc_format: int, glyph_id: int
) -> tuple[int, int]:
    if index_to_loc_format == 0:
        off = glyph_id * 2
        start = _U16.unpack_from(loca, off)[0] * 2
        end = _U16.unpack_from(loca, off + 2)[0] * 2
    else:
        off = glyph_id * 4
        start = _U32.unpack_from(loca, off)[0]
        end = _U32.unpack_from(loca, off + 4)[0]
    if start > end or end > len(glyf):
        raise FontError(f"glyph {glyph_id} loca span ({start}, {end}) out of bounds")
    return start, end


def _decode_glyph(
    glyf: bytes,
    loca: bytes,
    index_to_loc_format: int,
    num_glyphs: int,
    glyph_id: int,
    *,
    depth: int,
    visiting: set[int],
    budget: list[int],
) -> tuple[list[tuple[float, float]], list[int], list[bool]]:
    start, end = _glyph_span(glyf, loca, index_to_loc_format, glyph_id)
    if start == end:
        return [], [], []
    if end - start < 10:
        raise FontError(f"glyph {glyph_id} header truncated")

    num_contours = _GLYPH_HEADER.unpack_from(glyf, start)[0]
    pos = start + 10
    if num_contours == 0:
        return [], [], []
    if num_contours > 0:
        return _decode_simple(glyf, pos, end, num_contours, glyph_id)

    if depth >= MAX_COMPOSITE_DEPTH:
        raise FontError(
            f"composite glyph {glyph_id} exceeds maximum recursion depth {MAX_COMPOSITE_DEPTH}"
        )
    if glyph_id in visiting:
        raise FontError(f"cycle in composite glyph {glyph_id}")

    visiting.add(glyph_id)
    try:
        return _decode_composite(
            glyf,
            pos,
            end,
            loca,
            index_to_loc_format,
            num_glyphs,
            depth=depth,
            visiting=visiting,
            budget=budget,
        )
    finally:
        visiting.remove(glyph_id)


def _decode_simple(
    glyf: bytes, pos: int, end: int, num_contours: int, glyph_id: int
) -> tuple[list[tuple[float, float]], list[int], list[bool]]:
    end_pts_bytes = num_contours * 2
    if pos + end_pts_bytes + 2 > end:
        raise FontError(f"simple glyph {glyph_id} endPtsOfContours truncated")
    end_pts = list(struct.unpack_from(f">{num_contours}H", glyf, pos))
    pos += end_pts_bytes

    prev = -1
    for ep in end_pts:
        if ep <= prev:
            raise FontError(f"simple glyph {glyph_id} endPtsOfContours not increasing")
        prev = ep
    num_points = end_pts[-1] + 1
    if num_points > MAX_GLYPH_POINTS:
        raise FontError(
            f"glyph {glyph_id} has {num_points} points, exceeding {MAX_GLYPH_POINTS}"
        )

    instr_len = _U16.unpack_from(glyf, pos)[0]
    pos += 2
    if pos + instr_len > end:
        raise FontError(f"simple glyph {glyph_id} instructions truncated")
    pos += instr_len

    flags: list[int] = []
    append_flag = flags.append
    extend_flags = flags.extend
    while len(flags) < num_points:
        if pos >= end:
            raise FontError(f"simple glyph {glyph_id} flags truncated")
        flag = glyf[pos]
        pos += 1
        append_flag(flag)
        if flag & _REPEAT:
            if pos >= end:
                raise FontError(f"simple glyph {glyph_id} repeat count truncated")
            count = glyf[pos]
            pos += 1
            if len(flags) + count > num_points:
                raise FontError(f"simple glyph {glyph_id} flag repeat exceeds points")
            extend_flags([flag] * count)

    xs: list[float] = [0.0] * num_points
    ys: list[float] = [0.0] * num_points
    cur = 0
    for i, flag in enumerate(flags):
        if flag & _X_SHORT:
            if pos >= end:
                raise FontError(f"simple glyph {glyph_id} x coordinates truncated")
            dx = glyf[pos]
            pos += 1
            cur += dx if (flag & _X_SAME_OR_POS) else -dx
        elif not (flag & _X_SAME_OR_POS):
            if pos + 2 > end:
                raise FontError(f"simple glyph {glyph_id} x coordinates truncated")
            cur += _I16.unpack_from(glyf, pos)[0]
            pos += 2
        xs[i] = float(cur)

    cur = 0
    for i, flag in enumerate(flags):
        if flag & _Y_SHORT:
            if pos >= end:
                raise FontError(f"simple glyph {glyph_id} y coordinates truncated")
            dy = glyf[pos]
            pos += 1
            cur += dy if (flag & _Y_SAME_OR_POS) else -dy
        elif not (flag & _Y_SAME_OR_POS):
            if pos + 2 > end:
                raise FontError(f"simple glyph {glyph_id} y coordinates truncated")
            cur += _I16.unpack_from(glyf, pos)[0]
            pos += 2
        ys[i] = float(cur)

    points = list(zip(xs, ys, strict=True))
    on_curve = [bool(f & _ON_CURVE) for f in flags]
    return points, end_pts, on_curve


def _decode_composite(
    glyf: bytes,
    pos: int,
    end: int,
    loca: bytes,
    index_to_loc_format: int,
    num_glyphs: int,
    *,
    depth: int,
    visiting: set[int],
    budget: list[int],
) -> tuple[list[tuple[float, float]], list[int], list[bool]]:
    all_points: list[tuple[float, float]] = []
    all_ends: list[int] = []
    all_on: list[bool] = []

    more = True
    while more:
        budget[0] -= 1
        if budget[0] < 0:
            raise FontError("composite glyph exceeds component limit")
        if pos + 4 > end:
            raise FontError("composite glyph component header truncated")
        flags, child_gid = _COMP_HEADER.unpack_from(glyf, pos)
        pos += 4
        if child_gid >= num_glyphs:
            raise FontError(f"composite component glyph id {child_gid} out of range")

        args_are_xy = bool(flags & _ARGS_XY)
        if flags & _ARG_WORDS:
            if pos + 4 > end:
                raise FontError("composite glyph component word args truncated")
            arg1, arg2 = (
                _WORDS_SIGNED if args_are_xy else _WORDS_UNSIGNED
            ).unpack_from(glyf, pos)
            pos += 4
        else:
            if pos + 2 > end:
                raise FontError("composite glyph component byte args truncated")
            arg1, arg2 = (
                _BYTES_SIGNED if args_are_xy else _BYTES_UNSIGNED
            ).unpack_from(glyf, pos)
            pos += 2

        has_xform = False
        xx = yy = 1.0
        xy = yx = 0.0
        if flags & _WE_HAVE_SCALE:
            if pos + 2 > end:
                raise FontError("composite glyph scale truncated")
            s = _I16.unpack_from(glyf, pos)[0] / 16384.0
            pos += 2
            xx = yy = s
            has_xform = True
        elif flags & _WE_HAVE_XY_SCALE:
            if pos + 4 > end:
                raise FontError("composite glyph xy scale truncated")
            sx, sy = _WORDS_SIGNED.unpack_from(glyf, pos)
            pos += 4
            xx = sx / 16384.0
            yy = sy / 16384.0
            has_xform = True
        elif flags & _WE_HAVE_2X2:
            if pos + 8 > end:
                raise FontError("composite glyph 2x2 matrix truncated")
            a, b, c, d = _SCALE_2X2.unpack_from(glyf, pos)
            pos += 8
            xx = a / 16384.0
            xy = b / 16384.0
            yx = c / 16384.0
            yy = d / 16384.0
            has_xform = True

        child_pts, child_ends, child_on = _decode_glyph(
            glyf,
            loca,
            index_to_loc_format,
            num_glyphs,
            child_gid,
            depth=depth + 1,
            visiting=visiting,
            budget=budget,
        )

        if len(all_points) + len(child_pts) > MAX_GLYPH_POINTS:
            raise FontError(
                f"composite glyph exceeds maximum point count {MAX_GLYPH_POINTS}"
            )

        if args_are_xy:
            if has_xform:
                scale_offset = bool(flags & _SCALED_OFFSET) and not bool(
                    flags & _UNSCALED_OFFSET
                )
                if scale_offset:
                    dx = arg1 * xx + arg2 * yx
                    dy = arg1 * xy + arg2 * yy
                else:
                    dx = float(arg1)
                    dy = float(arg2)
                transformed = [
                    (x * xx + y * yx + dx, x * xy + y * yy + dy) for x, y in child_pts
                ]
            else:
                dx = float(arg1)
                dy = float(arg2)
                transformed = [(x + dx, y + dy) for x, y in child_pts]
        else:
            if arg1 >= len(all_points) or arg2 >= len(child_pts):
                raise FontError("composite anchor point index out of range")
            if has_xform:
                transformed = [(x * xx + y * yx, x * xy + y * yy) for x, y in child_pts]
            else:
                transformed = list(child_pts)
            px, py = all_points[arg1]
            cx, cy = transformed[arg2]
            dx = px - cx
            dy = py - cy
            transformed = [(x + dx, y + dy) for x, y in transformed]

        base = len(all_points)
        all_points.extend(transformed)
        all_ends.extend(e + base for e in child_ends)
        all_on.extend(child_on)
        more = bool(flags & _MORE_COMPONENTS)

    return all_points, all_ends, all_on
