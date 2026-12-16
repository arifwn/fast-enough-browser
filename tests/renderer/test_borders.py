"""Border styles, rounded corners and outlines (step 6d-2a).

Expected pixels were measured in headless Google Chrome 158.0.8127.107 or are
worked out by hand; the tests never call Chrome.
"""

from __future__ import annotations

import base64

import pytest

from fastenough import dom, renderer
from fastenough.renderer.geometry import Edges, Rect, fit_radii, shrink_radii
from fastenough.renderer.vector import BuiltinPathRasterizer

WHITE = (255, 255, 255)
BLUE = (100, 150, 200)
DARK = (58, 87, 116)  # Chrome's shades of rgb(100, 150, 200)
LIGHT = (127, 191, 255)
HEAD = "<!DOCTYPE html><style>body{margin:0;background:#fff}</style>"


def _page(body: str, width: int = 200, height: int = 100) -> renderer.Page:
    return renderer.Page(
        dom.parse(HEAD + body),
        viewport_width=float(width),
        viewport_height=float(height),
    )


def _render(body: str, width: int = 200, height: int = 100) -> renderer.RasterBackend:
    buf = renderer.RasterBackend(width, height)
    _page(body, width, height).paint(buf)
    return buf


def _px(buf: renderer.RasterBackend, x: int, y: int) -> tuple[int, int, int]:
    i = (y * buf.width + x) * 4
    return tuple(buf.rgba[i : i + 3])


def _close(got: tuple, want: tuple, tolerance: int = 2) -> bool:
    return all(abs(g - w) <= tolerance for g, w in zip(got, want, strict=True))


def _box(css: str, width: int = 40, height: int = 30, inner: str = "") -> str:
    return (
        f'<div style="position:absolute;left:20px;top:20px;width:{width}px;'
        f'height:{height}px;{css}">{inner}</div>'
    )


def _commands(body: str, kind: type) -> list:
    return [c for c in _page(body).display_list() if isinstance(c, kind)]


# ----------------------------------------------------------------------
# Styles


def _profile(style: str, width: int, color: str = "rgb(100,150,200)"):
    """The pixels across the top and bottom sides, from the outside in and out."""
    buf = _render(_box(f"border:{width}px {style} {color}"))
    x = 20 + width + 20
    top = [_px(buf, x, 20 + k) for k in range(width)]
    bottom = [_px(buf, x, 20 + width + 30 + k) for k in range(width)]
    return top, bottom


@pytest.mark.parametrize(
    ("width", "pattern"),
    [
        (1, "#"),
        (2, "##"),
        (3, "#.#"),
        (4, "#..#"),
        (5, "##.##"),
        (6, "##..##"),
        (7, "##...##"),
        (9, "###...###"),
    ],
)
def test_double_is_two_bands_of_a_third(width: int, pattern: str) -> None:
    top, bottom = _profile("double", width)
    for side in (top, bottom):
        assert "".join("#" if p == BLUE else "." for p in side) == pattern
        assert set(side) <= {BLUE, WHITE}


@pytest.mark.parametrize("width", [2, 3, 4, 5, 9])
@pytest.mark.parametrize("style", ["groove", "ridge"])
def test_groove_and_ridge_bands(style: str, width: int) -> None:
    # Measured: the split is ceil(width / 2) from the low edge of either side.
    top, bottom = _profile(style, width)
    first = DARK if style == "groove" else LIGHT
    second = LIGHT if style == "groove" else DARK
    expected = [first] * ((width + 1) // 2) + [second] * (width // 2)
    assert top == expected
    assert bottom == expected


@pytest.mark.parametrize("style", ["groove", "ridge"])
def test_one_pixel_groove_keeps_the_colour(style: str) -> None:
    assert _profile(style, 1) == ([BLUE], [BLUE])


@pytest.mark.parametrize("width", [1, 3, 7])
def test_inset_and_outset_shades(width: int) -> None:
    assert _profile("inset", width) == ([DARK] * width, [LIGHT] * width)
    assert _profile("outset", width) == ([LIGHT] * width, [DARK] * width)


@pytest.mark.parametrize(
    ("color", "top", "bottom"),
    [
        ("#000", (84, 84, 84), (168, 168, 168)),
        ("#fff", (171, 171, 171), WHITE),
        ("rgb(30,30,30)", (114, 114, 114), (198, 198, 198)),
        ("rgb(32,32,32)", (116, 116, 116), (200, 200, 200)),
        ("rgb(33,33,33)", (0, 0, 0), (117, 117, 117)),
        ("rgb(0,0,55)", (0, 0, 139), (0, 0, 224)),
        ("rgb(0,70,0)", (0, 0, 0), (0, 154, 0)),
    ],
)
def test_shades_of_dark_and_extreme_colours(color, top, bottom) -> None:
    got_top, got_bottom = _profile("inset", 4, color)
    assert got_top == [top] * 4
    assert got_bottom == [bottom] * 4


def test_translucent_shade_keeps_alpha_and_transparent_draws_nothing() -> None:
    # Chrome: (155, 170, 184) over white for a half transparent blue.
    top, _ = _profile("inset", 4, "rgba(100,150,200,.5)")
    assert _close(top[0], (155, 170, 184))
    for style in ("inset", "groove", "double", "dashed", "dotted"):
        top, bottom = _profile(style, 6, "transparent")
        assert set(top + bottom) == {WHITE}


@pytest.mark.parametrize(
    ("width", "length", "dashes"),
    [
        # dash 6, gap 3.8 (10 dashes and 11 give gaps of 4.9 and 3.8)
        (2, 104, {0: 0, 5: 0, 6: 255, 8: 255, 9: 204, 11: 0}),
        # dash 6, gap 34/11
        (3, 106, {0: 0, 5: 0, 6: 255, 8: 255, 9: 23, 11: 0}),
        # dash 8, gap 4.5
        (4, 108, {7: 0, 8: 255, 11: 255, 12: 128, 14: 0}),
    ],
)
def test_dash_positions(width: int, length: int, dashes: dict) -> None:
    buf = _render(_box(f"border-top:{width}px dashed #000", length, 10))
    for x, value in dashes.items():
        assert _close(_px(buf, 20 + x, 20), (value,) * 3, 3), x


def test_short_dashed_sides() -> None:
    # A side of two dashes is solid; one between has two of (length - gap) / 2.
    buf = _render(_box("border-top:5px dashed #000", 20, 10))
    assert {_px(buf, 20 + x, 22) for x in range(20)} == {(0, 0, 0)}
    buf = _render(_box("border-top:5px dashed #000", 24, 10))
    row = [_px(buf, 20 + x, 22)[0] for x in range(24)]
    assert row[:9] == [0] * 9
    assert row[10:14] == [255] * 4
    assert row[15:] == [0] * 9
    assert 120 <= row[9] <= 136
    assert 120 <= row[14] <= 136


@pytest.mark.parametrize(
    ("width", "pattern"),
    [
        (1, "#.#.#.#"),
        (1, "##.#.#.#"),
        (2, "##.##"),
        (2, "##...##"),
        (2, "##.##..##.##"),
        (2, "##.##..##..##..##"),
        (2, "##..##..##..##..##"),
        (3, "###..###...###"),
        (3, "###....###....###"),
        (3, "####...###....####"),
        (3, "####....####"),
    ],
)
def test_thin_dotted_squares(width: int, pattern: str) -> None:
    # Copied from Chrome's screenshots, one line per length.
    buf = _render(_box(f"border-top:{width}px dotted #000", len(pattern), 10))
    for row in range(width):
        got = "".join(
            "#" if _px(buf, 20 + x, 20 + row) == (0, 0, 0) else "."
            for x in range(len(pattern))
        )
        assert got == pattern


@pytest.mark.parametrize(
    ("width", "length", "centres"),
    [(4, 15, (2, 7.5, 13)), (4, 22, (2, 11, 20)), (8, 34, (4, 17, 30))],
)
def test_round_dot_centres(width: int, length: int, centres: tuple) -> None:
    buf = _render(_box(f"border-top:{width}px dotted #000", length, 10))
    ink = [
        sum(255 - _px(buf, 20 + x, 20 + r)[0] for r in range(width)) / 255
        for x in range(length)
    ]
    # The mean position of the ink of each dot.
    found, total, moment = [], 0.0, 0.0
    for x, value in enumerate([*ink, 0.0]):
        if value > 0.05:
            total += value
            moment += value * (x + 0.5)
        elif total:
            found.append(moment / total)
            total = moment = 0.0
    assert found == pytest.approx(centres, abs=0.1)


# ----------------------------------------------------------------------
# Corners


def test_four_colours_join_on_the_diagonal() -> None:
    buf = _render(
        _box("border:6px solid;border-color:red blue green black", width=10, height=10)
    )
    # Top left: red above the diagonal, black below, half each on it.
    assert _px(buf, 24, 20) == (255, 0, 0)
    assert _px(buf, 20, 24) == (0, 0, 0)
    assert _close(_px(buf, 20, 20), (127, 0, 0))
    assert _close(_px(buf, 23, 23), (127, 0, 0))
    # Top right: red and blue. Bottom left: green and black.
    assert _close(_px(buf, 41, 20), (127, 0, 128))
    assert _close(_px(buf, 20, 41), (0, 64, 0))
    assert _px(buf, 30, 38) == (0, 128, 0)


def test_unequal_widths_slope_the_join() -> None:
    buf = _render(_box("border-style:solid;border-width:4px 12px;"
                       "border-color:red blue"))  # fmt: skip
    # The line runs from (20, 20) to (32, 24): slope 1 in 3.
    assert _px(buf, 28, 20) == (255, 0, 0)
    assert _px(buf, 22, 22) == (0, 0, 255)


def test_translucent_colours_are_not_doubled_at_the_corner() -> None:
    buf = _render(
        _box("border:8px solid;border-color:rgba(255,0,0,.5) rgba(0,0,255,.5)")
    )
    assert _close(_px(buf, 40, 22), (255, 126, 126))
    assert _close(_px(buf, 22, 40), (126, 126, 255))
    assert _close(_px(buf, 22, 22), (190, 126, 191))
    same = _render(_box("border:6px dotted rgba(100,150,200,.5)"))
    assert _close(_px(same, 23, 23), (177, 202, 227))


def test_dashed_side_meets_a_solid_one() -> None:
    buf = _render(_box("border-width:10px;border-style:solid dashed;"
                       "border-color:red blue", 30, 30))  # fmt: skip
    assert _px(buf, 45, 25) == (255, 0, 0)
    assert _px(buf, 25, 35) == (0, 0, 255)


# ----------------------------------------------------------------------
# Radii


def test_overlap_factor() -> None:
    radii = ((40.0, 40.0),) * 4
    # Sides of 60 and 40 hold 80: the factor is min(60 / 80, 40 / 80).
    assert fit_radii(radii, 60.0, 40.0) == ((20.0, 20.0),) * 4
    fits = ((40.0, 10.0), (10.0, 30.0), (40.0, 10.0), (10.0, 30.0))
    assert fit_radii(fits, 60.0, 40.0) == fits
    assert fit_radii(((0.0, 9.0),) * 4, 60.0, 40.0) is None


def test_inner_radii_never_go_below_zero() -> None:
    radii = ((20.0, 20.0),) * 4
    assert shrink_radii(radii, 8, 8, 8, 25) == (
        (0.0, 0.0),
        (12.0, 12.0),
        (12.0, 12.0),
        (0.0, 0.0),
    )


def test_percentages_and_huge_radii_are_resolved_on_the_border_box() -> None:
    (fill,) = _commands(_box("background:#000;border-radius:50%", 60, 40),
                        renderer.FillRect)  # fmt: skip
    assert fill.radii == ((30.0, 20.0),) * 4
    (fill,) = _commands(_box("background:#000;border-radius:1e9px", 60, 40),
                        renderer.FillRect)  # fmt: skip
    assert fill.radii == ((20.0, 20.0),) * 4


@pytest.mark.parametrize(
    ("clip", "radius", "rect"),
    [
        # Half way under the opaque border, as Chrome avoids bleeding.
        ("border-box", 16.0, Rect(24, 24, 60, 50)),
        ("padding-box", 12.0, Rect(28, 28, 52, 42)),
        ("content-box", 6.0, Rect(34, 34, 40, 30)),
    ],
)
def test_background_clip_radii(clip: str, radius: float, rect: Rect) -> None:
    css = f"border:8px solid #000;padding:6px;border-radius:20px;background-clip:{clip};background-color:red"
    (fill,) = _commands(_box(css), renderer.FillRect)
    assert fill.rect == rect
    assert fill.radii == ((radius, radius),) * 4


@pytest.mark.parametrize(
    ("border", "rect", "radius"),
    [
        # Chrome 158 shows no red in the outer edge of these two.
        ("6px solid #000", Rect(23, 23, 74, 54), 17.0),
        ("6px groove #444", Rect(23, 23, 74, 54), 17.0),
        # A sixth of the width under a double side, as in Chromium.
        ("6px double #000", Rect(21, 21, 78, 58), 19.0),
        # A dashed side or a translucent colour shows the background anyway.
        ("6px dashed #000", Rect(20, 20, 80, 60), 20.0),
        ("6px solid rgba(0,0,0,.5)", Rect(20, 20, 80, 60), 20.0),
    ],
)
def test_background_stops_under_an_opaque_rounded_border(
    border: str, rect: Rect, radius: float
) -> None:
    css = f"border:{border};border-radius:20px;background:red"
    (fill,) = _commands(_box(css, 68, 48), renderer.FillRect)
    assert fill.rect == rect
    assert fill.radii == ((radius, radius),) * 4


def test_background_bleed_needs_a_radius() -> None:
    (fill,) = _commands(_box("border:6px solid #000;background:red"), renderer.FillRect)
    assert fill.rect == Rect(20, 20, 52, 42)
    assert fill.radii is None


def test_opaque_rounded_border_edge_shows_no_background() -> None:
    buf = _render(_box("border:6px solid #000;border-radius:20px;background:red"))
    for y in range(20, 80):
        for x in range(20, 80):
            r, g, _ = _px(buf, x, y)
            assert r - g <= 1 or (26 <= x < 66 and 26 <= y < 56), (x, y)


def test_dump_writes_radii_on_the_same_line() -> None:
    dl = _page(_box("background:#000;border-radius:4px 2px")).display_list()
    assert dl.dump() == (
        "FillCanvas rgba(255, 255, 255, 255)\n"
        "FillRect (20, 20, 40, 30) rgba(0, 0, 0, 255)"
        " radii=(4 4, 2 2, 4 4, 2 2)"
    )


def _png(width: int, height: int, color: tuple) -> str:
    data = renderer.encode_png(width, height, bytes(color) * (width * height))
    return "data:image/png;base64," + base64.b64encode(data).decode("ascii")


def test_round_avatar() -> None:
    src = _png(8, 8, (255, 0, 0, 255))
    body = f'<img src="{src}" style="display:block;width:32px;height:32px;border-radius:50%">'
    buf = _render(body)
    assert _px(buf, 16, 16) == (255, 0, 0)
    for corner in ((0, 0), (31, 0), (0, 31), (31, 31)):
        assert _px(buf, *corner) == WHITE
    # The circle of radius 16 crosses pixel (4, 4): partly covered.
    assert 0 < _px(buf, 4, 4)[1] < 255
    (image,) = _commands(body, renderer.DrawImage)
    assert image.clip_rect == Rect(0, 0, 32, 32)
    assert image.radii == ((16.0, 16.0),) * 4


def test_image_in_a_rounded_box_keeps_the_page_behind_the_corners() -> None:
    src = _png(4, 4, (255, 0, 0, 255))
    body = (
        '<div style="background:#00f;width:40px;height:40px">'
        f'<img src="{src}" style="display:block;width:40px;height:40px;border-radius:20px"></div>'
    )
    buf = _render(body)
    assert _px(buf, 0, 0) == (0, 0, 255)
    assert _px(buf, 20, 20) == (255, 0, 0)


@pytest.mark.parametrize("repeat", ["repeat", "no-repeat"])
def test_background_image_is_clipped_to_the_curve(repeat: str) -> None:
    src = _png(40, 30, (255, 0, 0, 255))
    buf = _render(_box(f"background:url({src}) {repeat};border-radius:12px"))
    assert _px(buf, 20, 20) == WHITE
    assert _px(buf, 59, 49) == WHITE
    assert _px(buf, 40, 35) == (255, 0, 0)


def test_rounded_border_and_its_hollow() -> None:
    buf = _render(_box("border:4px solid #000;border-radius:14px"))
    assert _px(buf, 20, 20) == WHITE
    assert _px(buf, 44, 21) == (0, 0, 0)
    assert _px(buf, 44, 40) == WHITE


def test_inline_slice_rounds_only_the_ends() -> None:
    body = (
        '<div style="width:80px"><span style="background:#000;border-radius:6px">'
        "aaaaaa bbbbbb</span></div>"
    )
    first, last = _commands(body, renderer.FillRect)
    assert [h > 0 for h, _ in first.radii] == [True, False, False, True]
    assert [h > 0 for h, _ in last.radii] == [False, True, True, False]


# ----------------------------------------------------------------------
# Outlines


def test_outline_offset_out_and_in() -> None:
    buf = _render(_box("outline:3px solid red;outline-offset:7px"))
    assert [_px(buf, 40, y) == (255, 0, 0) for y in range(9, 14)] == [
        False,
        True,
        True,
        True,
        False,
    ]
    buf = _render(_box("outline:3px solid red;outline-offset:-10px"))
    assert _px(buf, 40, 27) == (255, 0, 0)
    assert _px(buf, 40, 20) == WHITE


def test_outline_offset_cannot_pass_the_centre() -> None:
    # Chrome: a 6px square at the centre of the box.
    (border,) = _commands(
        _box("outline:3px solid red;outline-offset:-100px"), renderer.DrawBorder
    )
    assert border.rect == Rect(37, 32, 6, 6)


@pytest.mark.parametrize(
    ("css", "radius"),
    [
        ("outline:4px solid red;border-radius:14px", 18.0),
        ("outline:4px solid red;outline-offset:5px;border-radius:14px", 23.0),
        ("outline:4px solid red;outline-offset:-6px;border-radius:4px", 2.0),
    ],
)
def test_outline_radius_follows_offset_and_width(css: str, radius: float) -> None:
    (border,) = _commands(_box(css), renderer.DrawBorder)
    assert border.radii == ((radius, radius),) * 4


def test_outline_of_a_square_box_stays_square() -> None:
    (border,) = _commands(
        _box("outline:4px solid red;outline-offset:6px"), renderer.DrawBorder
    )
    assert border.radii is None
    assert border.rect == Rect(10, 10, 60, 50)
    assert border.widths == Edges(4, 4, 4, 4)


@pytest.mark.parametrize("width", ["1px", "10px"])
def test_auto_outline_is_a_ring_in_the_text_colour(width: str) -> None:
    # Measured in Chrome 158: 2px at rows 19 and 20 whatever the width, in
    # the element's colour.
    buf = _render(_box(f"outline:auto {width};color:rgb(16,96,48)"))
    assert [_px(buf, 40, y) for y in (18, 19, 20, 21)] == [
        WHITE,
        (16, 96, 48),
        (16, 96, 48),
        WHITE,
    ]
    assert _px(buf, 19, 19) == WHITE  # the ring has rounded corners
    buf = _render(_box("outline:auto rgb(200,200,200)"))
    assert _px(buf, 40, 19) == (200, 200, 200)


@pytest.mark.parametrize("style", ["solid", "dashed", "double"])
def test_outline_changes_no_layout(style: str) -> None:
    body = '<div style="width:40px;height:20px;outline:{}"></div><p>after</p>'
    plain = _page(body.format("none"))
    outlined = _page(body.format(f"30px {style} red;outline-offset:50px"))
    assert outlined.content_size() == plain.content_size()
    text = [c for c in outlined.display_list() if isinstance(c, renderer.DrawText)]
    assert text == [c for c in plain.display_list() if isinstance(c, renderer.DrawText)]


def test_outline_paints_over_flow_content_and_under_positioned_boxes() -> None:
    body = (
        '<div style="width:60px;height:20px;outline:5px solid red"></div>'
        '<div style="width:60px;height:20px;background:blue"></div>'
    )
    assert _px(_render(body), 10, 22) == (255, 0, 0)
    body += (
        '<div style="position:absolute;left:0;top:0;width:60px;height:40px;'
        'background:#0f0"></div>'
    )
    assert _px(_render(body), 10, 22) == (0, 255, 0)


@pytest.mark.parametrize("position", ["static", "relative"])
def test_outline_is_clipped_by_the_ancestors_of_its_box(position: str) -> None:
    body = (
        f'<div style="position:{position};overflow:hidden;width:60px;height:40px">'
        '<div style="margin-top:30px;width:40px;height:20px;outline:5px solid red">'
        "</div></div>"
    )
    buf = _render(body)
    assert _px(buf, 20, 28) == (255, 0, 0)
    assert _px(buf, 20, 42) == WHITE
    commands = list(_page(body).display_list())
    pushes = sum(isinstance(c, renderer.PushClip) for c in commands)
    assert pushes == sum(isinstance(c, renderer.PopClip) for c in commands)


def test_hidden_and_inline_outlines() -> None:
    hidden = _box("outline:4px solid red;visibility:hidden")
    assert _commands(hidden, renderer.DrawBorder) == []
    lines = (
        '<div style="width:80px"><span style="outline:2px solid red">'
        "aaaaaa bbbbbb</span></div>"
    )
    assert len(_commands(lines, renderer.DrawBorder)) == 2


# ----------------------------------------------------------------------
# Fieldsets, tables and the unchanged common case


@pytest.mark.parametrize(
    "style",
    ["solid", "double", "groove", "ridge", "inset", "outset", "dashed", "dotted"],
)
@pytest.mark.parametrize("radius", [0, 12])
def test_fieldset_legend_gap(style: str, radius: int) -> None:
    body = (
        f'<fieldset style="margin:0;width:80px;height:40px;border:6px {style} #888;'
        f'border-radius:{radius}px"><legend style="width:30px;height:20px;padding:0">'
        "</legend></fieldset>"
    )
    buf = _render(body)
    info = _page(body).display_list()
    borders = [c for c in info if isinstance(c, renderer.DrawBorder)]
    top = int(borders[0].rect.y)
    assert top == 7  # half of the 20px legend less half of the 6px border
    gap_start = 18  # 6px border and 0.75em of padding
    rows = range(top, top + 6)
    assert all(
        _px(buf, x, y) == WHITE for x in range(gap_start, gap_start + 30) for y in rows
    )
    beyond = range(gap_start + 30, int(borders[0].rect.right) - 6)
    assert any(_px(buf, x, y) != WHITE for x in beyond for y in rows)


def test_collapsed_inset_and_outset_become_ridge_and_groove() -> None:
    body = (
        '<table style="border-collapse:collapse"><tr>'
        '<td style="border:4px inset #888">a</td>'
        '<td style="border:6px outset #888">b</td></tr></table>'
    )
    styles = {s for c in _commands(body, renderer.DrawBorder) for s in c.styles}
    assert styles == {"ridge", "groove"}


class _NoPaths:
    def fill(self, *args):
        raise AssertionError("a plain solid border needs no path")

    stroke = fill


def test_solid_one_colour_borders_are_unchanged() -> None:
    body = _box("border:3px solid red;border-bottom-width:5px", 10, 6)
    assert _page(body).display_list().dump() == (
        "FillCanvas rgba(255, 255, 255, 255)\n"
        "DrawBorder (20, 20, 16, 14) widths=(3, 3, 5, 3) colors=(rgba(255, 0, 0, 255), "
        "rgba(255, 0, 0, 255), rgba(255, 0, 0, 255), rgba(255, 0, 0, 255)) "
        "styles=(solid, solid, solid, solid)"
    )
    buf = renderer.RasterBackend(40, 40, path_rasterizer=_NoPaths())
    _page(body, 40, 40).paint(buf)
    for y in range(40):
        for x in range(40):
            outer = 20 <= x < 36 and 20 <= y < 34
            inner = 23 <= x < 33 and 23 <= y < 29
            assert _px(buf, x, y) == ((255, 0, 0) if outer and not inner else WHITE)


def test_one_side_and_thin_shaded_borders_need_no_paths() -> None:
    buf = renderer.RasterBackend(100, 100, path_rasterizer=_NoPaths())
    _page(
        _box("border-top:4px solid red;border-bottom:4px solid blue"), 100, 100
    ).paint(buf)
    _page(_box("border:1px groove red"), 100, 100).paint(buf)


# ----------------------------------------------------------------------
# Replaceable rasterizer and its cache


def _many(css: str, count: int) -> str:
    return "".join(
        f'<div style="position:absolute;left:{(i % 10) * 20}px;top:{(i // 10) * 20}px;'
        f'width:10px;height:10px;{css}"></div>'
        for i in range(count)
    )


@pytest.mark.parametrize(
    "css",
    [
        "border:3px dotted #000;border-radius:6px",
        "border:2px solid #000;border-radius:6px",
        "border:4px dashed #000",
        "border:4px groove #888",
    ],
)
def test_repeated_shapes_are_rasterized_once(css: str) -> None:
    misses = []
    for count in (1, 50):
        rasterizer = BuiltinPathRasterizer()
        buf = renderer.RasterBackend(200, 100, path_rasterizer=rasterizer)
        _page(_many(css, count)).paint(buf)
        _, _, hits, miss = rasterizer.cache_info()
        misses.append(miss)
    assert misses[0] == misses[1] > 0
    assert hits > 0


def test_borders_go_through_the_path_rasterizer() -> None:
    class Recording(BuiltinPathRasterizer):
        calls = 0

        def fill(self, *args, **kwargs):
            self.calls += 1
            return super().fill(*args, **kwargs)

    rasterizer = Recording()
    buf = renderer.RasterBackend(100, 100, path_rasterizer=rasterizer)
    _page(_box("border:6px groove red")).paint(buf)
    assert rasterizer.calls > 0


@pytest.mark.parametrize("style", ["dashed", "dotted"])
@pytest.mark.parametrize("radius", [1, 2, 3, 6])
def test_small_radius_dashes_follow_the_square_rule(style: str, radius: int) -> None:
    # Measured in Chrome 158: while the inner edge of the border stays square
    # (radius at most the 6px width), each side is dashed or dotted as on a
    # square box and only cut to the outer curve, so every corner is inked.
    css = f"border:6px {style} #000;border-radius:{radius}px"
    square = _render(_box(f"border:6px {style} #000", 100, 60), 160, 100)
    rounded = _render(_box(css, 100, 60), 160, 100)
    for y in (23, 89):
        for x in range(20 + radius, 132 - radius):
            assert _px(rounded, x, y) == _px(square, x, y), (x, y)
    for x in (23, 129):
        for y in range(20 + radius, 92 - radius):
            assert _px(rounded, x, y) == _px(square, x, y), (x, y)
    for x, y in ((24, 24), (127, 24), (127, 87), (24, 87)):
        assert _px(rounded, x, y) == (0, 0, 0), (x, y)


def test_large_radius_dashes_follow_the_closed_curve() -> None:
    # Above the width, Chrome strokes the middle of the border as one closed
    # path. Measured in Chrome 158 along the middle of the top side: dashes
    # end at 12 and run from 20 to 31, where the square rule has a gap at 29
    # to 32 and a dash from 33.
    buf = _render(_box("border:6px dashed #000;border-radius:20px", 100, 60), 160, 100)
    assert [_px(buf, 20 + x, 23) for x in (10, 16, 30, 35)] == [
        (0, 0, 0),
        WHITE,
        (0, 0, 0),
        WHITE,
    ]


@pytest.mark.parametrize("radius", ["20px", "17.5px / 9px", "50%", "40px / 12px"])
def test_large_rounded_boxes_equal_the_whole_path(radius: str) -> None:
    # A large box is assembled from corner tiles; it must be the same shape as
    # the one path, which is mirrored left to right and top to bottom.
    buf = _render(_box(f"background:#000;border-radius:{radius}", 101, 77))
    for y in range(77):
        for x in range(101):
            value = _px(buf, 20 + x, 20 + y)[0]
            assert abs(value - _px(buf, 120 - x, 20 + y)[0]) <= 8
            assert abs(value - _px(buf, 20 + x, 96 - y)[0]) <= 8
    assert _px(buf, 20, 20) == WHITE
    assert _px(buf, 70, 20)[0] <= 8
    assert _px(buf, 20, 58)[0] <= 8


def test_large_circle_corner_coverage() -> None:
    # Radius 50 on a 100px square: the area is pi * 50 * 50.
    buf = _render(_box("background:#000;border-radius:50%", 100, 100), 200, 150)
    area = sum(255 - buf.rgba[i] for i in range(0, len(buf.rgba), 4)) / 255
    assert area == pytest.approx(7854, rel=0.005)
