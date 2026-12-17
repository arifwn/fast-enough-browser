"""Gradients, box and text shadows and ``background-clip: text`` (step 6d-2b).

Expected numbers are worked out by hand, or measured from headless screenshots
of Google Chrome 158.0.8127.107 (noted as "Chrome"; Chrome dithers gradients,
so those are matched within a level or two).
"""

from __future__ import annotations

import hashlib
import math

import pytest

from fastenough import dom, renderer
from fastenough.renderer.backends import _effects

WHITE = (255, 255, 255)
BLACK = (0, 0, 0)
RED = (255, 0, 0)
BLUE = (0, 0, 255)


def paint(body: str, width: int = 200, height: int = 120):
    """The pixels of ``body`` on a white page with no margins."""
    page = renderer.Page(
        dom.parse(f"<body style='margin:0'>{body}"),
        viewport_width=width,
        viewport_height=height,
    )
    target = renderer.RasterBackend(width, height)
    page.paint(target)

    def pixel(x: int, y: int) -> tuple[int, ...]:
        at = (y * width + x) * 4
        return tuple(target.rgba[at : at + 3])

    return pixel


def dump(body: str) -> str:
    page = renderer.Page(dom.parse(f"<body style='margin:0'>{body}"))
    return page.display_list().dump()


def near(actual, expected, tolerance: int = 2) -> bool:
    return all(abs(a - e) <= tolerance for a, e in zip(actual, expected, strict=True))


def box(style: str, width: int = 100, height: int = 20) -> str:
    return f"<div style='width:{width}px;height:{height}px;{style}'></div>"


def gradient(value: str, width: int = 100, height: int = 20):
    return paint(box(f"background:{value}", width, height))


# -- gradients ---------------------------------------------------------------


@pytest.mark.parametrize("x", [0, 25, 49, 50, 99])
def test_linear_gradient_samples_pixel_centres(x):
    pixel = gradient("linear-gradient(to right, black, white)")
    level = round(255 * (x + 0.5) / 100)
    assert pixel(x, 10) == (level, level, level)


def test_vertical_gradient_is_the_default():
    pixel = gradient("linear-gradient(black, white)", 20, 100)
    assert pixel(3, 25) == pixel(17, 25) == (65, 65, 65)  # 255 * 25.5 / 100


def test_transparent_interpolates_premultiplied():
    # Over white, a red of alpha 1 - t leaves green at 255 t: never grey.
    pixel = gradient("linear-gradient(to right, red, transparent)")
    assert near(pixel(25, 10), (255, 65, 65), 1)
    assert near(pixel(75, 10), (255, 193, 193), 1)


def test_hard_stops_are_not_anti_aliased():
    pixel = gradient("linear-gradient(to right, red 50%, blue 50%)")
    assert (pixel(49, 10), pixel(50, 10)) == (RED, BLUE)


def test_hint_moves_the_half_way_point():
    # p = t ** (log .5 / log .3); Chrome draws 115 and 172 (dithered).
    pixel = gradient("linear-gradient(to right, black, 30%, white)")
    for x in (25, 50):
        level = 255 * ((x + 0.5) / 100) ** (math.log(0.5) / math.log(0.3))
        assert near(pixel(x, 10), (level,) * 3, 1)


def test_positions_are_fixed_up():
    # A position behind the one before moves up to it (CSS Images 4).
    pixel = gradient("linear-gradient(to right, red 60%, lime 10%, blue)")
    assert pixel(59, 10) == RED
    assert near(pixel(60, 10), (0, 252, 3))  # Chrome


def test_stops_outside_the_box():
    pixel = gradient("linear-gradient(to right, red -50%, blue 150%)")
    # t = .005 is (0.005 + 0.5) / 2 of the way from red to blue.
    assert near(pixel(0, 10), (191, 0, 64), 1)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        # Chrome: legacy colours mix in sRGB, a modern one switches to Oklab.
        ("linear-gradient(to right, red, lime)", (190, 65, 0)),
        ("linear-gradient(to right, red, color(srgb 0 1 0))", (236, 117, 0)),
        ("linear-gradient(to right in srgb, red, color(srgb 0 1 0))", (190, 65, 0)),
    ],
)
def test_interpolation_space(value, expected):
    assert near(gradient(value)(25, 10), expected)


def test_hue_method():
    # Red to red the long way round: at x=50 the hue is .505 * 360 = 181.8,
    # which is hsl(181.8 100% 50%) = (0, 247, 255).
    pixel = gradient("linear-gradient(to right in hsl longer hue, red, red)")
    assert near(pixel(50, 10), (0, 247, 255), 1)
    assert gradient("linear-gradient(to right in hsl, red, red)")(50, 10) == RED


def test_corner_direction_on_a_wide_box():
    # The middle of the line runs from the top left to the bottom right.
    pixel = gradient("linear-gradient(to top right, black, white)", 200, 100)
    assert near(pixel(0, 0), (127, 127, 127))
    assert near(pixel(199, 99), (128, 128, 128))
    assert pixel(0, 99)[0] < 5
    assert pixel(199, 0)[0] > 250


def test_angle():
    # 90deg is ``to right``; 270deg runs the other way.
    assert gradient("linear-gradient(90deg, black, white)")(0, 5)[0] == 1
    assert gradient("linear-gradient(270deg, black, white)")(0, 5)[0] == 254


def test_repeating_linear():
    pixel = gradient("repeating-linear-gradient(to right, red 0 10px, blue 10px 20px)")
    assert [pixel(x, 5) for x in (5, 15, 25, 35)] == [RED, BLUE, RED, BLUE]


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        # All of these measured in Chrome.
        ("repeating-linear-gradient(to right, red 20px, blue 20px)", BLUE),
        ("repeating-linear-gradient(to right, red 0px, blue 1px)", (128, 0, 128)),
        ("radial-gradient(0px at center, red, blue)", BLUE),
        ("radial-gradient(circle closest-side at 0 0, red, blue)", BLUE),
        ("radial-gradient(ellipse 0px 20px, red, lime, blue)", BLUE),
        ("radial-gradient(ellipse 20px 0px, red, lime, blue)", BLUE),
        ("repeating-radial-gradient(0px at center, red, blue)", (128, 0, 128)),
        (
            "repeating-radial-gradient(ellipse 0px 20px, red, lime, blue 90%)",
            (64, 128, 64),
        ),
        ("repeating-conic-gradient(red 10deg, lime, blue 10deg)", BLUE),
        ("linear-gradient(red)", RED),
    ],
)
def test_degenerate_gradients(value, expected):
    pixel = gradient(value)
    for point in ((0, 0), (37, 11), (99, 19)):
        assert near(pixel(*point), expected, 1)


@pytest.mark.parametrize(
    ("size", "radius"),
    [("circle closest-side", 30.0), ("circle", math.hypot(50, 30))],
)
def test_radial_extent(size, radius):
    pixel = gradient(f"radial-gradient({size}, red 50%, blue 50%)", 100, 60)
    edge = 50 + radius / 2
    assert pixel(int(edge - 1.5), 30) == RED
    assert pixel(int(edge + 1.5), 30) == BLUE


def test_radial_lengths_and_position():
    pixel = gradient(
        "radial-gradient(20px 10px at 30px 20px, red 100%, blue 0)", 80, 40
    )
    assert (pixel(48, 20), pixel(51, 20)) == (RED, BLUE)
    assert (pixel(30, 28), pixel(30, 31)) == (RED, BLUE)


def test_conic_angles():
    # Clockwise from the top: at (90, 50) the angle is 90.7 degrees, so the
    # red is 255 * (1 - .252) = 191 (Chrome: 190).
    pixel = gradient("conic-gradient(red, blue)", 100, 100)
    assert near(pixel(90, 50), (191, 0, 64), 1)
    assert near(pixel(50, 90), (128, 0, 127))
    assert near(pixel(10, 50), (64, 0, 190))


def test_conic_from_angle():
    pixel = gradient("conic-gradient(from 90deg, red 50%, blue 50%)", 100, 100)
    assert (pixel(50, 90), pixel(50, 10)) == (RED, BLUE)


def test_background_size_and_layers():
    pixel = paint(
        box(
            "background:linear-gradient(to right, red 50%, blue 50%) 0 0/20px 10px,"
            "linear-gradient(lime, lime)",
            60,
            10,
        )
        + box(
            "background:linear-gradient(to right, red 50%, transparent 50%),"
            "linear-gradient(blue, blue)",
            60,
            10,
        )
    )
    assert [pixel(x, 5) for x in (5, 15, 25)] == [RED, BLUE, RED]
    assert (pixel(5, 15), pixel(45, 15)) == (RED, BLUE)


def test_space_with_room_for_one_tile_keeps_the_position():
    # Chrome and CSS Backgrounds 3: ``background-position`` places it.
    pixel = paint(box("background:linear-gradient(red,red) 0 0/30px 10px space", 50))
    assert (pixel(2, 2), pixel(32, 2)) == (RED, WHITE)


def test_gradient_follows_the_rounded_clip():
    pixel = paint(box("background:linear-gradient(red,red);border-radius:20px", 60, 60))
    assert (pixel(1, 1), pixel(30, 30)) == (WHITE, RED)


def test_gradient_stays_a_gradient_in_the_display_list():
    text = dump(box("background:linear-gradient(to right, red, blue)"))
    assert text == (
        "DrawGradient linear(0, 10, 100, 10) srgb shorter [0: 1 0 0 / 1, "
        "1: 0 0 1 / 1] clip=(0, 0, 100, 20) origin=(0, 0) tile=(100, 20) "
        "spacing=(0, 0) repeat=(True, True)"
    )


def test_equal_tiles_are_computed_once(monkeypatch):
    from fastenough.renderer.backends import raster

    calls = []
    real = raster.gradient_pixels
    monkeypatch.setattr(
        raster, "gradient_pixels", lambda *a: calls.append(1) or real(*a)
    )
    paint(box("background:linear-gradient(30deg, red, blue)", 40, 10) * 8)
    assert len(calls) == 1


def test_a_huge_tile_is_computed_where_it_shows():
    pixel = paint(
        box(
            "background:linear-gradient(to right, red 50%, blue 50%);"
            "background-size:1000000000px 10px"
        )
    )
    assert pixel(99, 5) == RED


# -- box shadows ---------------------------------------------------------------


def shadow_box(shadow: str, extra: str = "", left: int = 50) -> str:
    return (
        f"<div style='margin:30px 0 0 {left}px;width:60px;height:40px;"
        f"box-shadow:{shadow};{extra}'></div>"
    )


def test_offset_and_nothing_inside_the_border_box():
    pixel = paint(shadow_box("10px 5px black"))
    # The box is x 50 to 110 and y 30 to 70, and transparent.
    assert pixel(60, 40) == WHITE
    assert pixel(109, 69) == WHITE
    assert (pixel(115, 40), pixel(119, 40), pixel(120, 40)) == (BLACK, BLACK, WHITE)
    assert (pixel(70, 72), pixel(70, 75)) == (BLACK, WHITE)
    assert pixel(115, 33) == WHITE  # above the moved shadow


@pytest.mark.parametrize("distance", [0, 5, 10])
def test_blur_profile(distance):
    # A Gaussian of sigma 5 seen from an edge; Chrome draws 118, 37, 4.
    pixel = paint(shadow_box("0 0 10px black", left=50))
    expected = 255 * 0.5 * math.erfc((distance + 0.5) / (5 * math.sqrt(2)))
    assert near(pixel(110 + distance, 50), (255 - expected,) * 3, 2)


def test_blur_is_capped():
    # A sigma of 128 at most: Chrome draws 233 at the centre of a 100px box's
    # shadow for any blur from 256px on.
    body = (
        "<div style='margin:100px;width:100px;height:100px;background:white;"
        "box-shadow:0 0 1000000000px black'></div>"
    )
    pixel = paint(body, 300, 300)
    assert near(pixel(99, 150), (233, 233, 233), 2)


@pytest.mark.parametrize(
    ("radius", "spread", "outer"),
    [(4, 20, 4 + 20 * (1 + (4 / 20 - 1) ** 3)), (20, 10, 30.0)],
)
def test_spread_grows_the_corner_radius(radius, spread, outer):
    pixel = paint(shadow_box(f"0 0 0 {spread}px black", f"border-radius:{radius}px"))
    # The shadow's corner box starts at (50, 30) less the spread; along its
    # diagonal the curve is at r (1 - 1/sqrt 2).
    edge = int(outer * (1 - math.sqrt(0.5)))
    x, y = 50 - spread, 30 - spread
    assert pixel(x + edge - 1, y + edge - 1) == WHITE
    assert pixel(x + edge + 1, y + edge + 1) == BLACK


def test_square_corners_stay_square_with_spread():
    pixel = paint(shadow_box("0 0 0 10px black"))
    assert (pixel(40, 20), pixel(39, 20)) == (BLACK, WHITE)


def test_negative_spread():
    pixel = paint(shadow_box("0 30px 0 -10px black"))
    # 40 by 20, moved down 30: x 60 to 100, y 70 to 90.
    assert (pixel(59, 75), pixel(60, 75), pixel(99, 89), pixel(100, 89)) == (
        WHITE,
        BLACK,
        BLACK,
        WHITE,
    )


def test_inset():
    pixel = paint(shadow_box("inset 0 0 0 10px black", "border:5px solid red"))
    # Inside the border: the padding box starts at (55, 35).
    assert pixel(52, 45) == RED
    assert (pixel(55, 45), pixel(64, 45), pixel(65, 45)) == (BLACK, BLACK, WHITE)
    assert pixel(45, 45) == WHITE  # nothing outside the box


def test_inset_offset_shades_one_side():
    pixel = paint(shadow_box("inset 8px 0 black"))
    assert (pixel(57, 50), pixel(58, 50), pixel(105, 50)) == (BLACK, WHITE, WHITE)


def test_inset_spread_shrinks_the_hole_radius():
    pixel = paint(shadow_box("inset 0 0 0 10px black", "border-radius:30px"))
    # The radius is 20 by the overlap rule (the box is 40 high), and the
    # hole's is 20 - 10, its corner starting at (60, 40).
    assert pixel(50, 30) == WHITE
    assert pixel(55, 50) == BLACK
    assert near(pixel(62, 42), BLACK, 3)
    assert pixel(64, 44) == WHITE


@pytest.mark.parametrize(
    ("shadow", "x", "expected"),
    [
        ("10px 0 red, 20px 0 blue", 115, RED),
        ("10px 0 red, 20px 0 blue", 125, BLUE),
        ("inset 10px 0 red, inset 20px 0 blue", 55, RED),
        ("inset 10px 0 red, inset 20px 0 blue", 65, BLUE),
    ],
)
def test_first_shadow_is_on_top(shadow, x, expected):
    assert paint(shadow_box(shadow))(x, 50) == expected


def test_outer_below_background_inset_above_it():
    text = dump(
        shadow_box(
            "1px 1px red, inset 1px 1px blue", "background:lime;border:1px solid black"
        )
    )
    assert [line.split()[0] for line in text.splitlines()] == [
        "DrawShadow",
        "FillRect",
        "DrawShadow",
        "DrawBorder",
    ]


def test_shadows_do_not_change_layout():
    def size(style):
        page = renderer.Page(dom.parse(f"<div style='{style}'>x</div>"))
        return page.layout().border_box

    assert size("box-shadow:100px 100px 50px 50px red") == size("")
    assert size("text-shadow:100px 100px 50px red") == size("")


def test_repeated_shadows_are_blurred_once(monkeypatch):
    calls = []
    real = _effects.box_coverage
    monkeypatch.setattr(
        _effects, "box_coverage", lambda *a: calls.append(1) or real(*a)
    )
    _effects._CACHE.clear()
    card = (
        "<div style='margin:4px;width:30px;height:8px;border-radius:3px;"
        "box-shadow:0 2px 4px black'></div>"
    )
    paint(card * 6)
    assert len(calls) == 1


def test_inline_boxes_have_shadows():
    pixel = paint("<span style='box-shadow:40px 0 red;background:blue'>abc</span>")
    assert pixel(1, 1) == BLUE
    assert pixel(45, 1) == RED


# -- text ----------------------------------------------------------------------


def text(style: str, content: str = "MW", width: int = 200, height: int = 60):
    return paint(f"<div style='font-size:32px;{style}'>{content}</div>", width, height)


def pixels_of(pixel, width: int = 100, height: int = 60):
    return {
        (x, y): pixel(x, y)
        for x in range(width)
        for y in range(height)
        if pixel(x, y) != WHITE
    }


def test_text_shadow_is_the_glyphs_moved():
    plain = pixels_of(text(""))
    assert plain
    pixel = text("text-shadow:100px 0 red")
    assert {(x, y): pixel(x, y) for x, y in plain} == plain
    assert all(pixel(x + 100, y) == RED for x, y in plain)


def test_text_shadow_without_blur_or_offset_shows_under_transparent_text():
    # Chrome paints the shadow of transparent text.
    plain = pixels_of(text(""))
    shadowed = pixels_of(text("color:transparent;text-shadow:0 0 red"))
    assert shadowed == dict.fromkeys(plain, RED)


def test_first_text_shadow_is_on_top():
    plain = pixels_of(text(""))
    pixel = text("color:transparent;text-shadow:100px 0 red, 100px 0 blue")
    assert all(pixel(x + 100, y) == RED for x, y in plain)


def test_blurred_text_shadow_keeps_the_ink():
    # A Gaussian spreads the coverage without changing its total.
    ink = sum(255 - p[1] for p in pixels_of(text("")).values())
    pixel = text("color:transparent;text-shadow:40px 30px 6px black", height=100)
    blurred = pixels_of(pixel, 140, 100)
    assert sum(255 - p[1] for p in blurred.values()) == pytest.approx(ink, rel=0.04)
    assert max(255 - p[1] for p in blurred.values()) < 250
    assert len(blurred) > 2 * len(pixels_of(text("")))


def test_decorations_and_the_ellipsis_have_the_shadow():
    plain = pixels_of(text("text-decoration:underline overline line-through"))
    pixel = text(
        "text-decoration:underline overline line-through;text-shadow:100px 0 red"
    )
    assert all(pixel(x + 100, y) == RED for x, y in plain)
    style = "width:40px;overflow:hidden;white-space:nowrap;text-overflow:ellipsis;"
    cut = dump(f"<div style='{style}text-shadow:1px 1px red'>abcdefghij</div>")
    lines = cut.splitlines()
    assert any("…" in line for line in lines)
    assert all(
        "shadows=[(1, 1) 0 rgba(255, 0, 0, 255)]" in s
        for s in lines
        if s.startswith("DrawText")
    )


def test_text_fill_color_fills_glyphs_and_their_decorations():
    plain = pixels_of(text("text-decoration:underline"))
    filled = pixels_of(
        text("color:red;-webkit-text-fill-color:blue;text-decoration:underline")
    )
    assert filled == dict.fromkeys(plain, BLUE)


def test_a_decoration_with_its_own_colour_keeps_it():
    pixel = text(
        "color:black;-webkit-text-fill-color:blue;text-decoration:underline red"
    )
    assert RED in pixels_of(pixel).values()


def test_background_clip_text():
    glyphs = pixels_of(text(""))
    pixel = text(
        "width:200px;background:linear-gradient(red, red);background-clip:text;"
        "-webkit-text-fill-color:transparent"
    )
    assert pixels_of(pixel, 200) == dict.fromkeys(glyphs, RED)


def test_background_clip_text_on_an_inline_box_and_a_descendant():
    for content in (
        "<span style='background:red;-webkit-background-clip:text'>MW</span>",
        (
            "<div style='background:red;background-clip:text'><p style='margin:0'>"
            "<b style='font-weight:400'>MW</b></p></div>"
        ),
    ):
        pixel = text("color:transparent", content)
        assert pixels_of(pixel) == dict.fromkeys(pixels_of(text("")), RED)


def test_clip_text_paints_the_text_over_the_background():
    pixel = text("background:blue;background-clip:text;color:rgba(255,0,0,.5)")
    assert set(pixels_of(pixel, 200).values()) == {(128, 0, 127)}


def test_clip_text_leaves_the_border_and_other_layers():
    body = (
        "<div style='border:4px solid black;height:10px;"
        "background:linear-gradient(red,red), linear-gradient(lime,lime);"
        "background-clip:text, border-box;'></div>"
    )
    pixel = paint(body)
    assert (pixel(1, 1), pixel(20, 8)) == (BLACK, (0, 255, 0))


# -- text mode -----------------------------------------------------------------


def cells(body: str):
    page = renderer.Page(dom.parse(f"<body style='margin:0'>{body}"))
    grid = renderer.TextBackend(columns=30).render(page)
    return {
        cell.char: (cell.fg, cell.bg)
        for row in grid.rows
        for cell in row
        if cell.char != " "
    }


@pytest.mark.parametrize(
    ("background", "expected"),
    [
        ("background:linear-gradient(90deg, red, blue)", (128, 0, 128)),
        ("background-color:green", (0, 128, 0)),
        # An image gives no colour: the terminal's own.
        ("background-image:url(x.png)", None),
    ],
)
def test_text_mode_never_hides_clipped_text(background, expected):
    found = cells(
        f"<div style='{background};-webkit-background-clip:text;"
        "-webkit-text-fill-color:transparent'><span>Q</span></div>"
    )
    assert found == {"Q": (expected, None)}


def test_text_mode_uses_the_fill_colour():
    found = cells("<div style='color:red;-webkit-text-fill-color:blue'>Q</div>")
    assert found == {"Q": (BLUE, None)}


# -- what did not change -------------------------------------------------------


def test_a_page_without_these_features_is_as_before():
    # The dump and the pixel hash of the code before step 6d-2b.
    page = renderer.Page(
        dom.parse(
            "<body style='margin:0;background:#eee'><div style='width:60px;"
            "height:20px;background:#08f;border:2px solid black;border-radius:4px'>"
            "</div><p style='margin:0;text-decoration:underline'>ab</p>"
        ),
        viewport_width=80,
        viewport_height=48,
    )
    target = renderer.RasterBackend(80, 48)
    page.paint(target)
    black = "rgba(0, 0, 0, 255)"
    line = f"DrawLine (0, 38)->(16, 38) thickness=1 solid {black}"
    assert page.display_list().dump().splitlines() == [
        "FillCanvas rgba(238, 238, 238, 255)",
        "FillRect (1, 1, 62, 22) rgba(0, 136, 255, 255) radii=(3 3, 3 3, 3 3, 3 3)",
        (
            f"DrawBorder (0, 0, 64, 24) widths=(2, 2, 2, 2) colors=({black}, "
            f"{black}, {black}, {black}) styles=(solid, solid, solid, solid) "
            "radii=(4 4, 4 4, 4 4, 4 4)"
        ),
        line,
        line,
        f"DrawText (0, 36) 'ab' font=(spleen-8x16@1, 16, w=400, normal) {black}",
    ]
    assert hashlib.sha256(bytes(target.rgba)).hexdigest() == (
        "50d836d749d9704b0afd1e424b16a9f08671c3a6ae8074b23be9811f3266ffd2"
    )


# -- shadow lists are not cut off (6d-2c review) --------------------------------


def test_box_shadow_pixel_art_draws_every_shadow() -> None:
    """200 sharp one-pixel shadows draw every cell. A cap of 32 shadows used to
    draw 31; Chrome 158 draws all 199 that are visible."""
    shadows = ",".join(f"{i}px 0 0 black" for i in range(1, 200))
    pixel = paint(box(f"box-shadow:{shadows}", 1, 1), width=210, height=4)
    drawn = sum(pixel(x, 0) == BLACK for x in range(210))
    assert drawn == 199
    assert pixel(150, 0) == BLACK
    assert pixel(0, 0) == WHITE  # the box itself has no background


def test_text_shadow_list_is_not_cut_off() -> None:
    shadows = ",".join(f"{i}px 0 0 red" for i in range(1, 41))
    page = renderer.Page(
        dom.parse(f"<body style='margin:0'><p style='margin:0;text-shadow:{shadows}'>a")
    )
    texts = [c for c in page.display_list() if isinstance(c, renderer.DrawText)]
    assert [len(t.shadows) for t in texts] == [40]


# -- transition hints are cut into stops as Chrome does (6d-2c review) ---------


def _hint_row(css: str, width: int):
    pixel = paint(box(f"background:{css}", width, 20), width=width, height=20)
    return pixel


def test_hint_near_the_start_is_nearly_a_step_like_chrome() -> None:
    # Chrome 158 on red, 15%, blue at 400px. The exact curve of the
    # specification gives 233 at x=0, and 159 at x=100.
    pixel = _hint_row("linear-gradient(90deg, red, 15%, blue)", 400)
    for x, want in ((0, (253, 0, 2)), (10, (210, 0, 45)), (60, (127, 0, 128))):
        assert near(pixel(x, 5), want, 3), (x, pixel(x, 5))
    assert near(pixel(300, 5), (28, 0, 227), 3)


@pytest.mark.parametrize(
    ("hint", "samples"),
    [
        (15, {0: 1, 50: 86, 100: 110, 300: 164, 600: 211}),
        (85, {100: 2, 500: 14, 700: 57, 840: 122, 900: 163, 950: 205}),
    ],
)
def test_hint_stops_follow_blinks_nine_pieces(hint: int, samples: dict) -> None:
    # Chrome 158, black to white over 1000px (it dithers, so 2 levels).
    pixel = _hint_row(
        f"linear-gradient(90deg, rgb(0,0,0), {hint}%, rgb(255,255,255))", 1000
    )
    for x, want in samples.items():
        assert abs(pixel(x, 5)[0] - want) <= 2, (x, pixel(x, 5))


def test_hint_stops_are_mixed_in_srgb_even_for_modern_colours() -> None:
    # Chrome 158: the added stops are sRGB mixes, the pieces oklab lines.
    # With the mix in oklab, x=100 is (68, 40, 240).
    pixel = _hint_row("linear-gradient(90deg, lab(50% 40 -60), 15%, blue)", 400)
    for x, want in ((30, (86, 59, 236)), (100, (56, 38, 242)), (300, (18, 12, 252))):
        assert near(pixel(x, 5), want, 3), (x, pixel(x, 5))
