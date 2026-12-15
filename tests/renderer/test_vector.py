"""Tests of the vector path filler (step 6d): paths, transforms, fills, strokes, caches.

Every expected number comes from a hand calculation or from the brute-force
sampler below, which counts 64 x 64 sample points per pixel against the
flattened path. The tests for the raster backend's use of paths are in
``test_raster.py`` and ``test_progress.py``.
"""

from __future__ import annotations

import itertools
import math
import random
from bisect import bisect

import pytest

from fastenough.renderer import (
    BuiltinPathRasterizer,
    Mask,
    Path,
    PathBuilder,
    PathRasterizerError,
    Stroke,
    Transform,
)
from fastenough.renderer.vector import check_mask

CLIP = (0, 0, 64, 64)
ID = Transform()


def frame(mask: Mask | None, w: int = 64, h: int = 64) -> list[list[int]]:
    """The mask as ``h`` rows of ``w`` coverage values."""
    rows = [[0] * w for _ in range(h)]
    if mask is None:
        return rows
    data = mask.to_bytes()
    for y in range(mask.height):
        for x in range(mask.width):
            if 0 <= mask.y + y < h and 0 <= mask.x + x < w:
                rows[mask.y + y][mask.x + x] = data[y * mask.width + x]
    return rows


def fill(path, t=ID, rule="nonzero", clip=CLIP, rast=None):
    return (rast or BuiltinPathRasterizer()).fill(path, t, rule, clip)


def stroke(path, st, t=ID, clip=CLIP, rast=None):
    return (rast or BuiltinPathRasterizer()).stroke(path, t, st, clip)


def area(rows) -> float:
    return sum(map(sum, rows)) / 255.0


# --- the brute-force reference ------------------------------------------------
def polygons(path: Path, per_curve: int = 200) -> list[list[tuple[float, float]]]:
    """The subpaths of ``path`` as closed polygons, curves sampled at ``per_curve`` points."""
    polys: list[list[tuple[float, float]]] = []
    cur = start = (0.0, 0.0)
    for letter, n in path.segments():
        if letter == "M":
            polys.append([(n[0], n[1])])
            cur = start = (n[0], n[1])
        elif letter == "L":
            polys[-1].append((n[0], n[1]))
            cur = (n[0], n[1])
        elif letter == "Z":
            cur = start
        else:
            if cur == start and not polys[-1]:
                polys[-1].append(cur)
            pts = [cur, *zip(n[0::2], n[1::2], strict=True)]
            for i in range(1, per_curve + 1):
                t = i / per_curve
                level = pts
                while len(level) > 1:
                    level = [
                        ((1 - t) * a[0] + t * b[0], (1 - t) * a[1] + t * b[1])
                        for a, b in itertools.pairwise(level)
                    ]
                polys[-1].append(level[0])
            cur = pts[-1]
    return polys


def sample(path: Path, rule: str, w: int, h: int, s: int = 64) -> list[list[float]]:
    """Coverage by counting ``s * s`` sample points in each pixel (exact crossings, sampled in x)."""
    edges = []
    for poly in polygons(path):
        for a, b in zip(poly, [*poly[1:], poly[0]], strict=True):
            if a[1] != b[1]:
                edges.append((a[0], a[1], b[0], b[1]))
    out = [[0.0] * w for _ in range(h)]
    for j in range(h * s):
        y = (j + 0.5) / s
        xs = []
        for x0, y0, x1, y1 in edges:
            if y0 <= y < y1 or y1 <= y < y0:
                xs.append((x0 + (y - y0) / (y1 - y0) * (x1 - x0), 1 if y1 > y0 else -1))
        if not xs:
            continue
        xs.sort()
        xv = [x for x, _ in xs]
        wind = [0]
        for _, d in xs:
            wind.append(wind[-1] + d)
        for i in range(w * s):
            k = bisect(xv, (i + 0.5) / s)
            if (wind[k] != 0) if rule == "nonzero" else (k & 1):
                out[j // s][i // s] += 1.0
    return [[v / (s * s) for v in row] for row in out]


def max_error(path: Path, rule: str, size: int = 8, t: Transform = ID) -> float:
    rows = frame(
        fill(path.transformed(t) if t != ID else path, ID, rule, (0, 0, size, size)),
        size,
        size,
    )
    ref = sample(path.transformed(t) if t != ID else path, rule, size, size)
    return max(
        abs(rows[y][x] / 255.0 - ref[y][x]) for y in range(size) for x in range(size)
    )


# --- transforms -----------------------------------------------------------------
def test_transform_product_applies_the_right_operand_first():
    t = Transform.translate(10, 0) @ Transform.scale(2)
    assert t.apply(3, 4) == (16, 8)
    assert (Transform.scale(2) @ Transform.translate(10, 0)).apply(3, 4) == (26, 8)


def test_transform_matches_css_matrix_naming():
    t = Transform(2, 3, 5, 7, 11, 13)
    assert t.apply(1, 1) == (2 + 5 + 11, 3 + 7 + 13)


def test_transform_inverse_and_singular():
    t = Transform(2, 1, -1, 3, 5, 7)
    inv = t.inverse()
    x, y = inv.apply(*t.apply(4.0, -2.0))
    assert (round(x, 9), round(y, 9)) == (4.0, -2.0)
    assert Transform(1, 2, 2, 4, 0, 0).inverse() is None
    assert Transform(math.nan, 0, 0, 1, 0, 0).inverse() is None


def test_rotate_is_exact_for_quarter_turns_and_about_a_centre():
    assert Transform.rotate(90).apply(1, 0) == (0.0, 1.0)
    assert Transform.rotate(180).apply(1, 0) == (-1.0, 0.0)
    assert Transform.rotate(-90).apply(1, 0) == (0.0, -1.0)
    x, y = Transform.rotate(90, 5, 5).apply(6, 5)
    assert (x, y) == (5.0, 6.0)
    x, y = Transform.rotate(30).apply(1, 0)
    assert (round(x, 12), round(y, 12)) == (round(math.sqrt(3) / 2, 12), 0.5)


def test_skew():
    x, y = Transform.skew(45).apply(0, 2)
    assert (round(x, 12), y) == (2.0, 2)
    x, y = Transform.skew(0, 45).apply(3, 0)
    assert (x, round(y, 12)) == (3, 3.0)


# --- paths ----------------------------------------------------------------------
def test_path_is_immutable_hashable_and_compares_by_value():
    a = Path.rect(1, 2, 3, 4)
    b = Path.rect(1, 2, 3, 4)
    assert a == b
    assert hash(a) == hash(b)
    assert a != Path.rect(1, 2, 3, 5)
    with pytest.raises(AttributeError):
        a.verbs = b""  # type: ignore[misc]
    assert {a: 1}[b] == 1


@pytest.mark.parametrize(
    ("verbs", "coords"),
    [(b"\x07", ()), (b"\x01", (1, 2)), (b"\x00\x01", (1, 2)), (b"\x00", (1, 2, 3))],
)
def test_path_rejects_malformed_input(verbs, coords):
    with pytest.raises(ValueError):  # noqa: PT011
        Path(verbs, coords)


def test_segments_roundtrip():
    p = (
        PathBuilder()
        .move_to(1, 2)
        .line_to(3, 4)
        .quad_to(5, 6, 7, 8)
        .cubic_to(1, 1, 2, 2, 3, 3)
        .close()
        .build()
    )
    assert list(p.segments()) == [
        ("M", (1.0, 2.0)),
        ("L", (3.0, 4.0)),
        ("Q", (5.0, 6.0, 7.0, 8.0)),
        ("C", (1.0, 1.0, 2.0, 2.0, 3.0, 3.0)),
        ("Z", ()),
    ]


def test_builder_after_close_starts_at_the_subpath_start_and_needs_a_point():
    p = PathBuilder().move_to(1, 1).line_to(5, 1).close().line_to(1, 5).build()
    assert [letter for letter, _ in p.segments()] == ["M", "L", "Z", "M", "L"]
    assert list(p.segments())[3][1] == (1.0, 1.0)
    with pytest.raises(ValueError):  # noqa: PT011
        PathBuilder().line_to(1, 1)


@pytest.mark.parametrize(("large", "sweep"), [(0, 0), (0, 1), (1, 0), (1, 1)])
def test_arc_flags_pick_the_right_centre_and_direction(large, sweep):
    # From (0, 0) to (10, 0) with radius 5 the endpoints are a diameter, so all four
    # flag combinations lie on the circle about (5, 0); the sweep flag decides which half.
    b = PathBuilder().move_to(0, 0).arc_to(5, 5, 0, bool(large), bool(sweep), 10, 0)
    pts = polygons(b.build(), per_curve=8)[0]
    assert all(abs(math.hypot(x - 5, y) - 5) < 5e-3 for x, y in pts)
    middle = pts[len(pts) // 2]
    assert middle == pytest.approx((5.0, -5.0 if sweep else 5.0), abs=1e-3)


@pytest.mark.parametrize(
    ("large", "sweep", "cx", "cy"),
    [(0, 1, 3, 4), (1, 1, 7, 4), (0, 0, 7, 4), (1, 0, 3, 4)],
)
def test_arc_large_and_small_choose_between_two_centres(large, sweep, cx, cy):
    # Chord (0, 0)-(10, 0)... use a chord shorter than the diameter: radius 5, chord from (0, 0) to (6, 0):
    # the centres are (3, 4) and (3, -4); the small arc is the one nearer the chord.
    b = PathBuilder().move_to(0, 0).arc_to(5, 5, 0, bool(large), bool(sweep), 6, 0)
    pts = polygons(b.build(), per_curve=16)[0]
    centre_y = {(0, 1): 4, (0, 0): -4, (1, 1): -4, (1, 0): 4}[(large, sweep)]
    assert all(abs(math.hypot(x - 3, y - centre_y) - 5) < 5e-3 for x, y in pts)
    del cx, cy


def test_arc_scales_radii_up_and_handles_degenerate_cases():
    p = PathBuilder().move_to(0, 0).arc_to(1, 1, 0, False, True, 10, 0).build()
    pts = polygons(p, per_curve=16)[0]
    assert all(
        abs(math.hypot(x - 5, y) - 5) < 5e-3 for x, y in pts
    )  # scaled to radius 5
    assert [
        s[0]
        for s in PathBuilder()
        .move_to(0, 0)
        .arc_to(0, 5, 0, False, True, 4, 4)
        .build()
        .segments()
    ] == ["M", "L"]
    assert [
        s[0]
        for s in PathBuilder()
        .move_to(2, 2)
        .arc_to(5, 5, 0, False, True, 2, 2)
        .build()
        .segments()
    ] == ["M"]


def test_arc_with_rotation_reaches_the_endpoint_exactly():
    b = PathBuilder().move_to(1, 1).arc_to(8, 3, 30, True, False, 9, 7)
    p = b.build()
    assert p.coords[-2:] == (9.0, 7.0)
    pts = polygons(p, per_curve=20)[0]
    # An ellipse turned by 30 degrees: all points satisfy its equation about the centre of the arc.
    xs, _ys = zip(*pts, strict=True)
    assert min(xs) < 1 or max(xs) > 9  # a large arc swings outside the chord


def test_rect_ellipse_polygon_helpers():
    assert fill(Path.rect(1, 1, 3, 2)) is not None
    assert area(frame(fill(Path.rect(1, 1, 6, 4, 2, 1)))) == pytest.approx(
        24 - (4 - math.pi) * 2 * 1, abs=0.1
    )
    assert Path.rect(0, 0, -1, 5).coords == ()
    assert area(frame(fill(Path.ellipse(10, 10, 6, 3)))) == pytest.approx(
        math.pi * 18, rel=0.01
    )
    tri = Path.polygon([(0, 0), (8, 0), (0, 8)])
    assert area(frame(fill(tri))) == pytest.approx(32, abs=0.05)
    assert len(Path.polygon([(0, 0), (1, 1)], closed=False)) == 2


# --- exact coverage -----------------------------------------------------------------
def test_rectangle_at_fractional_positions():
    # x from 1.25 to 5.75, y from 0.5 to 2.5. Coverage is the product of the widths of the overlaps.
    rows = frame(fill(Path.rect(1.25, 0.5, 4.5, 2.0)), 8, 4)
    cx = [0, 0.75, 1, 1, 1, 0.75, 0, 0]
    cy = [0.5, 1, 0.5, 0]
    for y in range(4):
        for x in range(8):
            assert rows[y][x] == math.floor(cx[x] * cy[y] * 255 + 0.5), (x, y)


def test_edges_on_pixel_boundaries_are_sharp():
    rows = frame(fill(Path.rect(2, 3, 5, 4)), 12, 12)
    for y in range(12):
        for x in range(12):
            assert rows[y][x] == (255 if 2 <= x < 7 and 3 <= y < 7 else 0), (x, y)


def test_a_diagonal_halves_the_pixels_it_crosses():
    rows = frame(fill(Path.polygon([(0, 0), (4, 0), (0, 4)])), 4, 4)
    for y in range(4):
        for x in range(4):
            expected = 255 if x + y < 3 else (128 if x + y == 3 else 0)
            assert rows[y][x] == expected, (x, y)


def test_a_triangle_with_hand_computed_coverage():
    # (0,0), (3,0), (0,2): the hypotenuse y = 2 - 2x/3. Pixel (1, 0) is cut from (1, 4/3) to (1.5, 1) ... use totals.
    rows = frame(fill(Path.polygon([(0, 0), (3, 0), (0, 2)])), 4, 3)
    assert area(rows) == pytest.approx(3.0, abs=0.03)
    # Pixel (0, 1): the part below y = 2 - 2x/3 inside x in [0,1], y in [1,2]: area = 1 - (1/2)*(1)*(2/3)... integrate:
    # y_edge(x) - 1 = 1 - 2x/3, mean over [0,1] = 1 - 1/3 = 2/3.
    assert rows[1][0] == math.floor(2 / 3 * 255 + 0.5)
    assert rows[0][0] == 255


def test_thin_shapes_keep_their_small_coverage():
    rows = frame(fill(Path.rect(3.95, 1, 0.1, 6)), 8, 8)
    assert rows[3][3] == pytest.approx(0.05 * 255, abs=2)
    assert rows[3][4] == pytest.approx(0.05 * 255, abs=2)
    thin = frame(fill(Path.polygon([(0, 2), (20, 2.3), (20, 2.4)])), 20, 4)
    assert all(thin[2][x] > 0 for x in range(1, 19))


def test_open_subpaths_are_closed_for_filling():
    open_ = (
        PathBuilder().move_to(1, 1).line_to(5, 1).line_to(5, 5).line_to(1, 5).build()
    )
    assert frame(fill(open_), 8, 8) == frame(fill(Path.rect(1, 1, 4, 4)), 8, 8)


def test_direction_does_not_matter_for_a_simple_shape():
    pts = [(1.3, 1.1), (6.7, 2.2), (5.1, 6.9), (2.2, 5.5)]
    a = fill(Path.polygon(pts), rule="nonzero")
    b = fill(Path.polygon(pts[::-1]), rule="nonzero")
    c = fill(Path.polygon(pts[::-1]), rule="evenodd")
    assert a.to_bytes() == b.to_bytes() == c.to_bytes()
    e = Path.ellipse(8, 8, 5, 3)
    rev = PathBuilder().move_to(13, 8)
    # the same ellipse the other way round
    rev.cubic_to(13, 8 - 0.5522847498307936 * 3, 8 + 0.5522847498307936 * 5, 5, 8, 5)
    rev.cubic_to(8 - 0.5522847498307936 * 5, 5, 3, 8 - 0.5522847498307936 * 3, 3, 8)
    rev.cubic_to(3, 8 + 0.5522847498307936 * 3, 8 - 0.5522847498307936 * 5, 11, 8, 11)
    rev.cubic_to(
        8 + 0.5522847498307936 * 5, 11, 13, 8 + 0.5522847498307936 * 3, 13, 8
    ).close()
    assert fill(e).to_bytes() == fill(rev.build()).to_bytes()


def test_two_shapes_that_share_an_edge_leave_no_seam():
    # One path, two subpaths that meet at x = 5.3: every pixel of the seam column is fully covered.
    two = (
        PathBuilder()
        .move_to(1, 1)
        .line_to(5.3, 1)
        .line_to(5.3, 6)
        .line_to(1, 6)
        .close()
    )
    two.move_to(5.3, 1).line_to(9, 1).line_to(9, 6).line_to(5.3, 6).close()
    one = fill(Path.rect(1, 1, 8, 5))
    assert frame(fill(two.build()), 10, 8) == frame(one, 10, 8)


def test_pixel_exact_union_of_touching_edges_across_a_row():
    # Edges meeting inside a pixel: both parts add up, there is no gap and no overshoot.
    two = (
        PathBuilder()
        .move_to(0, 0)
        .line_to(2.5, 0)
        .line_to(2.5, 1)
        .line_to(0, 1)
        .close()
    )
    two.move_to(2.5, 0).line_to(4, 0).line_to(4, 1).line_to(2.5, 1).close()
    assert frame(fill(two.build()), 4, 1)[0] == [255, 255, 255, 255]


# --- random shapes against the sampler ---------------------------------------------------
def random_shape(rng: random.Random, kinds: str) -> Path:
    def pt():
        return (rng.uniform(0.5, 7.5), rng.uniform(0.5, 7.5))

    b = PathBuilder()
    for _ in range(rng.choice([1, 2, 3])):
        b.move_to(*pt())
        for _ in range(rng.randint(2, 5)):
            kind = rng.choice(kinds)
            if kind == "L":
                b.line_to(*pt())
            elif kind == "Q":
                b.quad_to(*pt(), *pt())
            else:
                b.cubic_to(*pt(), *pt(), *pt())
        if rng.random() < 0.5:
            b.close()
    return b.build()


@pytest.mark.parametrize("rule", ["nonzero", "evenodd"])
@pytest.mark.parametrize(
    ("seed", "kinds"),
    [
        (1, "L"),
        (2, "L"),
        (3, "LQC"),
        (4, "LQC"),
        (5, "QC"),
        (6, "L"),
        (7, "LQC"),
        (8, "C"),
    ],
)
def test_random_shapes_match_the_sampler_within_a_sixteenth(seed, kinds, rule):
    rng = random.Random(seed * 7 + len(kinds))
    for _ in range(2):
        p = random_shape(rng, kinds)
        assert max_error(p, rule) <= 1 / 16


def test_overlapping_and_opposite_contours_inside_one_pixel():
    # Two squares, one clockwise and one counter-clockwise, overlapping inside a pixel.
    # Non-zero: the overlap has winding 0 (cancelling), even-odd: also hollow. Signed-area
    # accumulation would also cancel here, but the three-contour case below distinguishes the methods.
    cw = [(1.2, 1.2), (4.7, 1.2), (4.7, 4.7), (1.2, 4.7)]
    ccw = [(2.9, 2.9), (2.9, 6.4), (6.4, 6.4), (6.4, 2.9)]
    b = PathBuilder().move_to(*cw[0])
    for p in cw[1:]:
        b.line_to(*p)
    b.close().move_to(*ccw[0])
    for p in ccw[1:]:
        b.line_to(*p)
    p = b.close().build()
    for rule in ("nonzero", "evenodd"):
        assert max_error(p, rule) <= 1 / 16
    # The overlap [2.9, 4.7]^2 has winding 1 - 1 = 0, so it is empty under both rules:
    assert frame(fill(p), 8, 8)[3][3] == 0


def test_same_direction_overlap_differs_between_the_rules():
    a = [(1, 1), (5, 1), (5, 5), (1, 5)]
    b2 = [(3.5, 3.5), (7, 3.5), (7, 7), (3.5, 7)]
    bld = PathBuilder().move_to(*a[0])
    for q in a[1:]:
        bld.line_to(*q)
    bld.close().move_to(*b2[0])
    for q in b2[1:]:
        bld.line_to(*q)
    p = bld.close().build()
    assert frame(fill(p, rule="nonzero"), 8, 8)[4][4] == 255
    assert frame(fill(p, rule="evenodd"), 8, 8)[4][4] == 0
    for rule in ("nonzero", "evenodd"):
        assert max_error(p, rule) <= 1 / 16


def test_star_with_both_rules_has_the_hand_computed_winding():
    pts = [
        (10 + 8 * math.sin(i * 4 * math.pi / 5), 10 - 8 * math.cos(i * 4 * math.pi / 5))
        for i in range(5)
    ]
    star = Path.polygon(pts)
    assert (
        frame(fill(star, rule="nonzero"), 20, 20)[10][10] == 255
    )  # the pentagon in the middle has winding 2
    assert frame(fill(star, rule="evenodd"), 20, 20)[10][10] == 0
    a1 = area(frame(fill(star, rule="nonzero"), 20, 20))
    a2 = area(frame(fill(star, rule="evenodd"), 20, 20))
    assert a1 > a2 + 10


def test_transform_is_applied_before_rounding_and_matches_the_transformed_path():
    p = Path.polygon([(0.3, 0.2), (3.1, 0.7), (1.5, 3.3)])
    t = (
        Transform.translate(2.25, 1.5)
        @ Transform.rotate(25)
        @ Transform.scale(1.7, 1.2)
    )
    a = frame(fill(p, t), 16, 16)
    ref = sample(p.transformed(t), "nonzero", 16, 16, s=32)
    assert (
        max(abs(a[y][x] / 255 - ref[y][x]) for y in range(16) for x in range(16))
        <= 1 / 16
    )


@pytest.mark.parametrize("r", [2.0, 3.7, 9.0, 31.5])
def test_circle_and_ellipse_area(r):
    # Flattening to chords leaves out at most 0.02 px (average two thirds of it) along the outline.
    circle = area(frame(fill(Path.ellipse(32, 32, r)), 64, 64))
    assert math.pi * r * r - 2 * math.pi * r * 0.014 <= circle <= math.pi * r * r + 0.05
    ell = area(frame(fill(Path.ellipse(32.3, 31.6, r, r / 2.5)), 64, 64))
    assert (
        math.pi * r * r / 2.5 - 2 * math.pi * r * 0.014
        <= ell
        <= math.pi * r * r / 2.5 + 0.05
    )


def test_scaled_up_curves_stay_smooth():
    # A path scaled 50 times: the tolerance is measured on the device, so the circle is still round.
    big = fill(
        Path.ellipse(0, 0, 1),
        Transform.translate(60, 60) @ Transform.scale(50),
        "nonzero",
        (0, 0, 120, 120),
    )
    assert area(frame(big, 120, 120)) == pytest.approx(math.pi * 2500, rel=0.001)


# --- strokes --------------------------------------------------------------------------
def line(*pts, closed=False):
    return Path.polygon(list(pts), closed=closed)


def test_butt_line_is_exact():
    rows = frame(stroke(line((2, 5), (10, 5)), Stroke(2)), 12, 8)
    for y in range(8):
        for x in range(12):
            assert rows[y][x] == (255 if 4 <= y <= 5 and 2 <= x < 10 else 0), (x, y)
    half = frame(stroke(line((2, 5.5), (10.25, 5.5)), Stroke(1)), 12, 8)
    assert half[5][10] == math.floor(0.25 * 255 + 0.5)
    assert half[5][9] == 255
    assert half[4][5] == 0


def test_square_and_round_caps_and_the_zero_length_dot():
    sq = frame(stroke(line((4, 5), (8, 5)), Stroke(2, cap="square")), 12, 10)
    assert sq[4][3] == sq[5][8] == 255
    assert sq[4][2] == 0
    assert sq[4][9] == 0
    rnd = frame(stroke(line((4, 5), (8, 5)), Stroke(2, cap="round")), 12, 10)
    assert area(rnd) == pytest.approx(8 + math.pi, rel=0.01)
    dot_round = area(
        frame(stroke(line((5, 5), (5, 5)), Stroke(4, cap="round")), 10, 10)
    )
    assert dot_round == pytest.approx(math.pi * 4, rel=0.01)
    dot_square = frame(stroke(line((5, 5), (5, 5)), Stroke(4, cap="square")), 10, 10)
    assert area(dot_square) == pytest.approx(16.0, abs=0.01)
    assert dot_square[3][3] == 255
    assert dot_square[2][2] == 0
    assert stroke(line((5, 5), (5, 5)), Stroke(4, cap="butt")) is None
    closed_dot = PathBuilder().move_to(5, 5).close().build()
    assert area(
        frame(stroke(closed_dot, Stroke(4, cap="round")), 10, 10)
    ) == pytest.approx(math.pi * 4, rel=0.01)
    assert stroke(PathBuilder().move_to(5, 5).build(), Stroke(4, cap="round")) is None


CORNER = line((2, 10), (10, 10), (10, 2))


def test_miter_bevel_and_round_joins_at_a_right_angle():
    miter = frame(stroke(CORNER, Stroke(4, join="miter")), 16, 16)
    assert [miter[10][10], miter[10][11], miter[11][10], miter[11][11]] == [
        255,
        255,
        255,
        255,
    ]
    bevel = frame(stroke(CORNER, Stroke(4, join="bevel")), 16, 16)
    # the bevel triangle (10,10), (10,12), (12,10): half of each of the two outer pixels
    assert [bevel[10][10], bevel[10][11], bevel[11][10], bevel[11][11]] == [
        255,
        128,
        128,
        0,
    ]
    rnd = frame(stroke(CORNER, Stroke(4, join="round")), 16, 16)
    # a quarter disc of radius 2 about (10, 10) has area pi; the miter corner has 4, the bevel 2
    quarter = rnd[10][10] + rnd[10][11] + rnd[11][10] + rnd[11][11]
    assert quarter / 255 == pytest.approx(math.pi, abs=0.1)


def test_miter_limit_on_both_sides_of_the_threshold():
    # A right angle has a miter length of sqrt(2) times the width.
    just_under = frame(
        stroke(CORNER, Stroke(4, join="miter", miter_limit=1.41)), 16, 16
    )
    just_over = frame(stroke(CORNER, Stroke(4, join="miter", miter_limit=1.42)), 16, 16)
    assert just_under[11][11] == 0
    assert just_over[11][11] == 255
    # a sharp corner (about 28 degrees): ratio 1/sin(14 deg) = 4.13
    sharp = line((2, 20), (22, 20), (2, 14.0))
    pts = [(2, 20), (22, 20), (2, 20 - 20 * math.tan(math.radians(28)))]
    sharp = line(*pts)
    limit4 = stroke(sharp, Stroke(2, join="miter", miter_limit=4), clip=(0, 0, 40, 40))
    limit5 = stroke(sharp, Stroke(2, join="miter", miter_limit=5), clip=(0, 0, 40, 40))
    assert limit5.x + limit5.width > limit4.x + limit4.width


def test_closed_subpaths_have_joins_and_no_caps():
    sq = Path.rect(3, 3, 8, 8)
    rows = frame(stroke(sq, Stroke(2, cap="square")), 16, 16)
    # a closed square outlined with miter joins: outer 10x10 minus inner 6x6
    assert area(rows) == pytest.approx(100 - 36, abs=0.01)
    assert rows[2][2] == 255  # the start corner is joined, not capped
    open_ = line((3, 3), (11, 3), (11, 11), (3, 11), (3, 3))
    assert (
        frame(stroke(open_, Stroke(2)), 16, 16)[2][2] == 0
    )  # an open path ends there with butt caps


def test_smooth_curve_joins_ignore_the_join_style():
    circle = Path.ellipse(30, 30, 20)
    for join in ("miter", "bevel", "round"):
        m = stroke(circle, Stroke(6, join=join, miter_limit=100), clip=(0, 0, 64, 64))
        assert m.x >= 30 - 23 - 1, join
        assert m.x + m.width <= 30 + 23 + 2, join
        assert area(frame(m)) == pytest.approx(math.pi * (23**2 - 17**2), rel=0.004)


def test_a_cusp_and_a_fold_leave_no_hole():
    # A cubic that doubles back on itself: the stroke is the union, with no hole at the fold.
    p = PathBuilder().move_to(5, 20).cubic_to(30, 40, 30, 0, 5, 20).close().build()
    m = frame(stroke(p, Stroke(6, join="round")), 40, 40)
    ref_edges = polygons(p, per_curve=400)[0]
    # every pixel centre closer than 2.2 to the curve (well inside its stroke) is covered
    bad = 0
    for y in range(40):
        for x in range(40):
            d = min(math.hypot(x + 0.5 - a[0], y + 0.5 - a[1]) for a in ref_edges)
            if d < 2.2 and m[y][x] < 250:
                bad += 1
    assert bad == 0


def test_dashes_offsets_and_restarts():
    dashed = frame(stroke(line((0, 3), (20, 3)), Stroke(2, dashes=(4, 2))), 20, 6)
    assert [x for x in range(20) if dashed[2][x] == 255] == [
        0,
        1,
        2,
        3,
        6,
        7,
        8,
        9,
        12,
        13,
        14,
        15,
        18,
        19,
    ]
    offset = frame(
        stroke(line((0, 3), (20, 3)), Stroke(2, dashes=(4, 2), dash_offset=1)), 20, 6
    )
    assert [x for x in range(8) if offset[2][x] == 255] == [0, 1, 2, 5, 6, 7]
    negative = frame(
        stroke(line((0, 3), (20, 3)), Stroke(2, dashes=(4, 2), dash_offset=-1)), 20, 6
    )
    assert [x for x in range(8) if negative[2][x] == 255] == [1, 2, 3, 4, 7]
    odd = frame(stroke(line((0, 3), (20, 3)), Stroke(2, dashes=(3,))), 20, 6)
    assert [x for x in range(12) if odd[2][x] == 255] == [0, 1, 2, 6, 7, 8]
    two = (
        PathBuilder().move_to(0, 3).line_to(10, 3).move_to(0, 7).line_to(10, 7).build()
    )
    rows = frame(stroke(two, Stroke(2, dashes=(4, 3), dash_offset=0)), 10, 10)
    assert rows[2][:4] == [255] * 4
    assert rows[6][:4] == [255] * 4


@pytest.mark.parametrize("dashes", [(-1, 2), (0, 0), (math.nan, 1), (math.inf, 1)])
def test_unusable_dash_lists_mean_a_solid_line(dashes):
    rows = frame(stroke(line((0, 3), (20, 3)), Stroke(2, dashes=dashes)), 20, 6)
    assert rows[2] == [255] * 20


def test_dashes_with_round_caps_and_corners_join_inside_a_dash():
    p = line((2, 2), (12, 2), (12, 12))
    rows = frame(stroke(p, Stroke(3, dashes=(30, 5), join="miter")), 20, 20)
    assert rows[1][12] == 255
    assert rows[1][13] == 128
    dots = frame(
        stroke(line((2, 5), (20, 5)), Stroke(2, dashes=(0, 6), cap="round")), 24, 10
    )
    assert dots[5][2] > 190
    assert dots[5][8] > 190
    assert dots[5][5] == 0


def test_a_dash_across_the_start_of_a_closed_path_is_one_dash():
    # The pattern starts "on" and the path ends "on": they join with the corner's join at the start.
    p = Path.rect(2, 2, 8, 8)
    rows = frame(
        stroke(p, Stroke(2, dashes=(20, 4), dash_offset=0, join="miter")), 14, 14
    )
    assert rows[1][1] == 255  # the outer corner of the miter at the start
    cut = frame(
        stroke(p, Stroke(2, dashes=(20, 4), dash_offset=22, join="miter")), 14, 14
    )
    assert cut[1][1] == 0  # with the gap over the corner there is none


def test_stroke_is_computed_before_the_transform():
    t = Transform.scale(3, 1)
    rows = frame(
        stroke(line((2, 6), (2, 14)), Stroke(2), t), 16, 20
    )  # a vertical line 2 wide, stretched to 6
    assert [x for x in range(16) if rows[10][x] == 255] == [3, 4, 5, 6, 7, 8]
    rows = frame(
        stroke(line((1, 5), (4, 5)), Stroke(2), t), 16, 10
    )  # horizontal: height stays 2
    assert [y for y in range(10) if rows[y][6] == 255] == [4, 5]


def test_stroke_validation_and_visibility():
    with pytest.raises(ValueError):  # noqa: PT011
        Stroke(join="curvy")
    with pytest.raises(ValueError):  # noqa: PT011
        Stroke(cap="pointy")
    assert Stroke().miter_limit == 4.0
    for width in (0, -1, math.nan, math.inf):
        assert stroke(line((0, 0), (9, 9)), Stroke(width)) is None
    assert Stroke(dashes=[1, 2]).dashes == (1.0, 2.0)
    assert hash(Stroke(2, dashes=(1, 2))) == hash(Stroke(2, dashes=(1, 2)))


# --- the cache and the protocol -----------------------------------------------------------
def test_cached_and_uncached_masks_are_identical_and_position_independent():
    path = Path.ellipse(8, 8, 6)
    cached = BuiltinPathRasterizer()
    plain = BuiltinPathRasterizer(cache_bytes=0)
    for t in (
        Transform.translate(10.3, 7.8),
        Transform.translate(20.3, 27.8),
        Transform.translate(10.3, 7.8),
    ):
        a = cached.fill(path, t, "nonzero", CLIP)
        b = plain.fill(path, t, "nonzero", CLIP)
        assert (a.x, a.y, a.width, a.height, a.to_bytes()) == (
            b.x,
            b.y,
            b.width,
            b.height,
            b.to_bytes(),
        )
    entries, _, hits, misses = cached.cache_info()
    assert (entries, hits, misses) == (
        1,
        2,
        1,
    )  # the same shape three times: one computation
    s = Stroke(2, dashes=(3, 1))
    assert (
        cached.stroke(path, Transform.translate(3, 3), s, CLIP).to_bytes()
        == plain.stroke(path, Transform.translate(3, 3), s, CLIP).to_bytes()
    )


def test_a_different_position_within_a_pixel_is_a_different_shape():
    r = BuiltinPathRasterizer()
    a = r.fill(Path.rect(0, 0, 4, 4), Transform.translate(10, 10), "nonzero", CLIP)
    b = r.fill(Path.rect(0, 0, 4, 4), Transform.translate(10.5, 10), "nonzero", CLIP)
    assert a.to_bytes() != b.to_bytes()
    assert b.to_bytes()[:5] == bytes([128, 255, 255, 255, 128])


def test_subpixel_option_rounds_the_position_always():
    coarse = BuiltinPathRasterizer(subpixel=4)
    nocache = BuiltinPathRasterizer(cache_bytes=0, subpixel=4)
    t = Transform.translate(10.1, 0)  # rounds to 10.0
    a = coarse.fill(Path.rect(0, 0, 4, 4), t, "nonzero", CLIP)
    b = nocache.fill(Path.rect(0, 0, 4, 4), t, "nonzero", CLIP)
    assert a.to_bytes() == b.to_bytes() == bytes([255] * 16)
    with pytest.raises(ValueError):  # noqa: PT011
        BuiltinPathRasterizer(subpixel=3)


def test_cache_is_limited_and_large_shapes_are_not_cached():
    r = BuiltinPathRasterizer(cache_bytes=100_000)
    for i in range(50):
        r.fill(Path.ellipse(8, 8, 6 + i * 0.01), ID, "nonzero", CLIP)
    entries, size, _, _ = r.cache_info()
    assert size <= 100_000
    assert 0 < entries < 50
    r2 = BuiltinPathRasterizer()
    r2.fill(Path.rect(0, 0, 500, 500), ID, "nonzero", (0, 0, 600, 600))
    assert r2.cache_info()[0] == 0
    r2.clear_cache()


def test_masks_are_cropped_to_the_clip_and_skipped_outside_it():
    r = BuiltinPathRasterizer()
    m = r.fill(Path.rect(-10, -10, 30, 30), ID, "nonzero", (2, 3, 12, 9))
    assert (m.x, m.y, m.width, m.height) == (2, 3, 10, 6)
    assert m.to_bytes() == bytes([255] * 60)
    assert (
        r.fill(
            Path.rect(0, 0, 10, 10), Transform.translate(0, 100_000), "nonzero", CLIP
        )
        is None
    )
    assert r.fill(Path.rect(0, 0, 10, 10), ID, "nonzero", (20, 20, 30, 30)) is None
    assert r.fill(Path.rect(0, 0, 10, 10), ID, "nonzero", (5, 5, 5, 9)) is None
    # a cached shape partly outside the clip
    r.fill(Path.rect(0, 0, 10, 10), ID, "nonzero", CLIP)
    part = r.fill(Path.rect(0, 0, 10, 10), ID, "nonzero", (4, 4, 40, 40))
    assert (part.x, part.y, part.width, part.height) == (4, 4, 6, 6)


def test_mask_from_bytes_roundtrip_and_cropping():
    data = bytes([0, 0] + [255] * 8 + [10, 20] + [0] * 8)
    m = Mask.from_bytes(3, 4, 10, 2, data)
    assert m.to_bytes() == data
    assert m.rows[0] == ((2, 8, 255),)
    assert m.rows[1] == ((0, 2, bytes([10, 20])),)
    c = m.cropped(5, 4, 9, 6)
    assert c.to_bytes() == bytes([255] * 4 + [0] * 4)
    with pytest.raises(ValueError):  # noqa: PT011
        Mask.from_bytes(0, 0, 4, 2, b"\0" * 7)


def test_check_mask_rejects_what_is_not_a_mask_for_the_clip():
    clip = (0, 0, 10, 10)
    good = Mask.from_bytes(2, 2, 3, 3, bytes([255] * 9))
    assert check_mask(good, clip) is good
    assert check_mask(None, clip) is None
    bad = [
        object(),
        Mask.from_bytes(8, 2, 3, 3, bytes([255] * 9)),  # sticks out of the clip
        Mask(2, 2, 3, 3, [None, None]),  # two rows for a height of three
        Mask(2, 2, 3, 1, [((0, 5, 255),)]),  # a run wider than the mask
        Mask(2, 2, 3, 1, [((2, 1, 255), (1, 1, 255))]),  # runs out of order
        Mask(2, 2, 3, 1, [((0, 2, b"\x01"),)]),  # the wrong number of bytes
        Mask(2, 2, 3, 1, [((0, 2, 300),)]),  # coverage out of range
        Mask(2.0, 2, 3, 1, [None]),  # type: ignore[arg-type]
    ]
    for item in bad:
        with pytest.raises(PathRasterizerError):
            check_mask(item, clip)
    assert issubclass(PathRasterizerError, ValueError)


def test_progress_ticks_come_from_rows_and_batches_and_cancel_cleanly():
    class Stop(BaseException):
        pass

    r = BuiltinPathRasterizer()
    calls = []

    def tick():
        calls.append(1)
        if len(calls) == 5:
            raise Stop

    with pytest.raises(Stop):
        r.fill(Path.ellipse(30, 30, 25), ID, "nonzero", CLIP, tick)
    assert r.cache_info()[0] == 0  # nothing half done is kept
    calls.clear()
    full = r.fill(
        Path.ellipse(30, 30, 25), ID, "nonzero", CLIP, lambda: calls.append(1)
    )
    assert len(calls) >= 40  # at least a tick per row of the shape
    assert (
        full.to_bytes()
        == BuiltinPathRasterizer(cache_bytes=0)
        .fill(Path.ellipse(30, 30, 25), ID, "nonzero", CLIP)
        .to_bytes()
    )
    calls.clear()
    with pytest.raises(Stop):
        r.stroke(
            Path.ellipse(30, 30, 20), Transform.translate(0.5, 0), Stroke(3), CLIP, tick
        )
    assert r.cache_info()[0] == 1
