"""Rounded overflow clips, group opacity and 2D transforms (step 6d-2c).

Expected numbers are worked out by hand, or measured from headless screenshots
of Google Chrome 158.0.8127.107 (noted as "Chrome").
"""

from __future__ import annotations

import pytest

from fastenough import dom, renderer

WHITE = (255, 255, 255)
RED = (255, 0, 0)
BLUE = (0, 0, 255)


def render(body: str, width: int = 200, height: int = 160):
    """``(pixel, display list text)`` of ``body`` on a white page with no margins."""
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

    return pixel, page.display_list().dump()


def paint(body: str, width: int = 200, height: int = 160):
    return render(body, width, height)[0]


def near(actual, expected, tolerance: int = 2) -> bool:
    return all(abs(a - e) <= tolerance for a, e in zip(actual, expected, strict=True))


BIG = "width:300px;height:300px;background:red"


def clipped(style: str, child: str = BIG, box: str = "width:100px;height:100px") -> str:
    return f"<div style='{box};{style}'><div style='{child}'></div></div>"


# -- rounded overflow clips ----------------------------------------------------


def test_rounded_overflow_cuts_a_child_by_the_curve() -> None:
    # The corner circle of a 40px radius is centred on (40, 40). The pixel
    # (5, 5) is 48.8px from it, (20, 20) is 27.6px.
    pixel = paint(clipped("overflow:hidden;border-radius:40px"))
    assert pixel(5, 5) == WHITE
    assert pixel(1, 1) == WHITE
    assert pixel(20, 20) == RED
    assert pixel(50, 50) == RED
    assert pixel(94, 5) == WHITE  # the top right corner is round too
    assert pixel(5, 94) == WHITE
    assert pixel(94, 94) == WHITE
    assert pixel(110, 50) == WHITE  # and the child does not leave the box


def test_the_curve_is_anti_aliased() -> None:
    # At x = 28.5 the 40px circle centred on (40, 40) is at
    # y = 40 - sqrt(1600 - 11.5**2) = 1.69, so the pixel (28, 1) is about 31%
    # red: green and blue stay near 255 * 0.69 = 176.
    pixel = paint(clipped("overflow:hidden;border-radius:40px"))
    r, g, b = pixel(28, 1)
    assert r == 255, pixel(28, 1)
    assert 150 < g < 205, pixel(28, 1)
    assert g == b, pixel(28, 1)


def test_inner_radius_follows_a_thick_border() -> None:
    # A 20px border on a 40px radius leaves an inner radius of 20 centred on
    # (40, 40): (21, 21) is 26px away, outside the clip, and shows the border;
    # (30, 30) is 14px away, inside.
    pixel = paint(
        clipped(
            "overflow:hidden;border:20px solid blue;border-radius:40px;"
            "box-sizing:border-box"
        )
    )
    assert pixel(21, 21) == BLUE
    assert pixel(30, 30) == RED
    assert pixel(50, 50) == RED


def test_one_clipped_axis_is_not_rounded() -> None:
    # Chrome 158 does not round ``overflow-x: clip`` with a visible y: the
    # child shows at the very corner and below the box.
    pixel = paint(clipped("overflow-x:clip;overflow-y:visible;border-radius:40px"))
    assert pixel(1, 1) == RED
    assert pixel(50, 130) == RED
    assert pixel(110, 50) == WHITE


def test_square_clips_are_square() -> None:
    pixel = paint(clipped("overflow:hidden"))
    assert pixel(0, 0) == RED
    assert pixel(99, 99) == RED
    assert pixel(100, 50) == WHITE


def test_clip_margin_grows_the_clip_and_its_radii() -> None:
    # Chrome 158: ``overflow: clip`` with ``overflow-clip-margin: 10px`` grows
    # the box by 10px, and a 40px radius to 50px. The box is at (20, 20), so
    # the circle's centre is (60, 60): (25, 25) is 49px away, inside the
    # grown clip and outside the 40px curve.
    box = "position:absolute;left:20px;top:20px;width:100px;height:100px"
    child = "margin:-80px 0 0 -80px;width:400px;height:400px;background:red"
    grown = paint(
        clipped(
            "overflow:clip;overflow-clip-margin:10px;border-radius:40px", child, box
        )
    )
    plain = paint(clipped("overflow:clip;border-radius:40px", child, box))
    assert grown(25, 25) == RED
    assert plain(25, 25) == WHITE
    assert grown(12, 60) == RED  # 8px left of the box, inside the margin
    assert plain(12, 60) == WHITE
    assert grown(8, 60) == WHITE  # past the margin
    # ``hidden`` ignores the margin.
    hidden = paint(
        clipped(
            "overflow:hidden;overflow-clip-margin:10px;border-radius:40px", child, box
        )
    )
    assert hidden(12, 60) == WHITE


def test_clip_margin_radius_of_a_small_corner_grows_by_less() -> None:
    # Chrome 158: a 10px radius grown by 30px is about 31px (CSS Backgrounds 3
    # §6.1), not 40px. The box at (40, 40) is clipped from (10, 10); the
    # circle's centre is (41, 41). (14, 14) is 38.2px away, so outside 31px
    # and inside 40px; (22, 22) is 26.9px away, inside.
    box = "position:absolute;left:40px;top:40px;width:100px;height:60px"
    child = "margin:-80px 0 0 -80px;width:400px;height:400px;background:red"
    pixel = paint(
        clipped(
            "overflow:clip;overflow-clip-margin:30px;border-radius:10px", child, box
        )
    )
    assert pixel(14, 14) == WHITE
    assert pixel(22, 22) == RED


def test_nested_rounded_clips_intersect() -> None:
    inner = (
        "<div style='position:absolute;left:30px;top:30px;width:60px;height:60px;"
        "overflow:hidden;border-radius:30px'><div style='" + BIG + "'></div></div>"
    )
    pixel = paint(
        f"<div style='position:relative;width:100px;height:100px;overflow:hidden;"
        f"border-radius:40px'>{inner}</div>"
    )
    assert pixel(60, 60) == RED
    assert pixel(32, 32) == WHITE  # inside the outer box, outside the inner curve
    assert pixel(88, 88) == WHITE  # inside the inner box, outside the outer curve


def test_positioned_descendants_are_clipped_by_the_curve() -> None:
    # The absolutely positioned child's containing block is the clipped box.
    pixel = paint(
        "<div style='position:relative;width:100px;height:100px;overflow:hidden;"
        "border-radius:40px'><div style='position:absolute;left:0;top:0;"
        "width:200px;height:200px;background:red'></div></div>"
    )
    assert pixel(5, 5) == WHITE
    assert pixel(50, 50) == RED
    assert pixel(150, 50) == WHITE


def test_floats_and_images_are_cut_by_the_curve() -> None:
    pixel = paint(
        clipped(
            "overflow:hidden;border-radius:40px",
            "float:left;width:300px;height:300px;background:red",
        )
    )
    assert pixel(5, 5) == WHITE
    assert pixel(50, 50) == RED


def test_the_display_list_says_which_clips_are_round() -> None:
    _, text = render(clipped("overflow:hidden;border-radius:40px"))
    assert "PushClip (0, 0, 100, 100) radii=(40 40, 40 40, 40 40, 40 40)" in text
    _, square = render(clipped("overflow:hidden"))
    assert "PushClip (0, 0, 100, 100)\n" in square + "\n"
    assert "radii" not in square


@pytest.mark.parametrize("radius", ["0", "0px 0px", "0 / 0"])
def test_zero_radii_make_a_square_clip(radius: str) -> None:
    _, text = render(clipped(f"overflow:hidden;border-radius:{radius}"))
    assert "radii" not in text


def _red_png_data_url() -> str:
    import base64

    from fastenough.renderer.images import encode_png

    data = encode_png(4, 4, bytes((*RED, 255)) * 16)
    return "data:image/png;base64," + base64.b64encode(data).decode()


@pytest.mark.parametrize(
    "child",
    [
        "width:300px;height:300px;background:linear-gradient(red,red)",
        (
            "width:300px;height:300px;border:5px solid red;box-sizing:border-box;"
            "background:red"
        ),
    ],
    ids=["gradient", "border"],
)
def test_gradients_and_borders_are_cut_by_the_curve(child: str) -> None:
    pixel = paint(clipped("overflow:hidden;border-radius:40px", child))
    assert pixel(2, 2) == WHITE
    assert pixel(60, 60) == RED


def test_images_are_cut_by_the_curve() -> None:
    img = f"<img src='{_red_png_data_url()}' style='display:block;width:300px;height:300px'>"
    pixel = paint(
        f"<div style='width:100px;height:100px;overflow:hidden;border-radius:40px'>{img}</div>"
    )
    assert pixel(2, 2) == WHITE
    assert pixel(60, 60) == RED
    assert pixel(28, 1)[1] > 100  # the edge is anti-aliased, not cut


# -- group opacity ---------------------------------------------------------------


def _group(opacity: str, inner: str, extra: str = "") -> str:
    return f"<div style='opacity:{opacity};{extra}'>{inner}</div>"


def _box(x: int, y: int, w: int, h: int, color: str, extra: str = "") -> str:
    return (
        f"<div style='position:absolute;left:{x}px;top:{y}px;width:{w}px;"
        f"height:{h}px;background:{color};{extra}'></div>"
    )


def test_overlapping_children_do_not_show_through_each_other() -> None:
    # Two overlapping boxes in an opacity .5 group: red, then blue on top. The
    # blue is as dark where it covers the red as where it covers the white:
    # blue at 50% over white is (128, 128, 255) and the red is hidden under it.
    pixel = paint(
        _group("0.5", _box(10, 10, 60, 60, "red") + _box(40, 40, 60, 60, "blue"))
    )
    assert near(pixel(20, 20), (255, 128, 128), 1)  # red alone
    assert near(pixel(90, 90), (128, 128, 255), 1)  # blue alone
    assert near(pixel(50, 50), (128, 128, 255), 1)  # the overlap is blue's, not darker
    assert pixel(150, 150) == WHITE


def test_without_a_group_the_children_would_add_up() -> None:
    # The same two boxes each at opacity .5 do show the red through the blue.
    pixel = paint(
        _box(10, 10, 60, 60, "red", "opacity:.5")
        + _box(40, 40, 60, 60, "blue", "opacity:.5")
    )
    assert near(pixel(50, 50), (128, 64, 191), 1)


def test_nested_groups_multiply() -> None:
    # .5 inside .5 is .25: red over white is (255, 191, 191).
    pixel = paint(_group("0.5", _group("0.5", _box(10, 10, 60, 60, "red"))))
    assert near(pixel(20, 20), (255, 191, 191), 1)


def test_group_covers_borders_text_and_positioned_descendants() -> None:
    pixel = paint(
        _group(
            "0.5",
            "<div style='width:80px;height:40px;background:red;border:10px solid blue'>"
            "</div>" + _box(10, 100, 50, 30, "blue", "z-index:3"),
        )
    )
    assert near(pixel(5, 5), (128, 128, 255), 1)  # the border
    assert near(pixel(40, 40), (255, 128, 128), 1)  # the background
    assert near(pixel(20, 110), (128, 128, 255), 1)  # a stacking descendant


def test_opacity_one_and_zero_are_as_before() -> None:
    one = paint(_group("1", _box(10, 10, 60, 60, "red")))
    assert one(20, 20) == RED
    zero = paint(_group("0", _box(10, 10, 60, 60, "red")))
    assert zero(20, 20) == WHITE


def test_the_display_list_has_a_group() -> None:
    _, text = render(_group("0.5", _box(10, 10, 60, 60, "red")))
    lines = text.splitlines()
    assert "PushGroup opacity=0.5" in lines
    assert lines.index("PushGroup opacity=0.5") < lines.index("PopGroup")
    assert not any(
        "PushGroup" in line for line in render(_box(1, 1, 5, 5, "red"))[1].splitlines()
    )


def _words(extra: str) -> str:
    return f"<a style='color:#000;{extra}'>gypsy jpq \u2588\u2588 gypsy jpq</a>"


@pytest.mark.parametrize(
    "inner",
    [
        _box(10, 10, 60, 60, "rgba(255,0,0,.5)"),
        "<p style='margin:0;color:blue;position:absolute;left:5px;top:5px'>Hello world</p>",
        _box(10, 10, 60, 60, "red", "border-radius:20px"),
        _words("text-decoration:underline;font-size:32px"),
        _words("text-decoration:line-through;font-size:32px"),
        _words("text-decoration:underline wavy;font-size:32px"),
        _words("line-height:8px;font-size:24px;width:80px"),
        _words("letter-spacing:-9px;font-size:32px"),
        _words("font-weight:bold;font-size:24px"),
        _words("font-style:italic;font-size:24px"),
        _words("font-size:3px"),
    ],
    ids=[
        "translucent-box",
        "text",
        "rounded-box",
        "underline",
        "line-through",
        "wavy",
        "tight-lines",
        "negative-spacing",
        "bold",
        "italic",
        "tiny",
    ],
)
def test_the_fast_path_and_the_layer_agree(monkeypatch, inner: str) -> None:
    """A group that cannot overlap itself fades its commands instead of making
    a layer; the pixels are those of the layer."""
    from fastenough.renderer.backends import raster

    body = _group("0.4" if inner.startswith("<div") else "0.5", inner)
    fast = paint(body)
    monkeypatch.setattr(raster, "_FAST_GROUPS", False)
    layered = paint(body)
    for y in range(160):
        for x in range(200):
            assert fast(x, y) == layered(x, y), (x, y)


# -- fixes from the 6d-2c review ---------------------------------------------

_CLIP = "<div style='overflow:hidden;width:100px;height:100px;background:#eee'>"
_ESCAPED = (
    "<div style='position:absolute;left:60px;top:60px;width:100px;height:100px;"
    "background:red'></div>"
)


@pytest.mark.parametrize(
    ("inner", "samples"),
    [
        # Chrome: the box has the page as its containing block, so the clip of
        # #eee does not apply to it, though it does to its faded parent.
        (
            "<div style='opacity:.5;height:80px'>" + _ESCAPED,
            {(80, 80): (247, 119, 119), (120, 120): (255, 127, 127)},
        ),
        # The float is still clipped at 100px.
        (
            "<div style='opacity:.5;height:80px'><div style='float:left;width:150px;"
            "height:30px;background:blue'></div>" + _ESCAPED,
            {(3, 3): (118, 118, 246), (130, 10): WHITE, (120, 120): (255, 127, 127)},
        ),
        # So is a positioned inline box.
        (
            "<div style='opacity:.5;height:80px'><span style='position:relative;"
            "background:lime;font-size:40px'>mmmmmmmmmmmmm</span>" + _ESCAPED,
            {(130, 10): WHITE, (120, 120): (255, 127, 127)},
        ),
        # Two groups, one inside the other.
        (
            "<div style='opacity:.5;height:80px;background:#0ff'><div style="
            "'opacity:.5;height:80px;width:150px;background:#ff0'>"
            + _ESCAPED
            + "</div>",
            {(30, 30): (182, 246, 181), (120, 120): (255, 191, 191)},
        ),
        # A positioned sibling of the escaping box stays clipped.
        (
            "<div style='opacity:.5;height:80px;width:200px;background:blue'>"
            "<div style='position:relative;left:30px;top:30px;width:200px;"
            "height:200px;background:lime'></div>" + _ESCAPED,
            {(30, 30): (118, 246, 118), (130, 10): WHITE, (120, 120): (255, 127, 127)},
        ),
        # The same with a negative z-index.
        (
            "<div style='opacity:.5;height:80px;background:rgba(0,0,255,.3)'>"
            + _ESCAPED.replace("background:red", "z-index:-1;background:red"),
            {(30, 30): (202, 202, 241), (120, 120): (255, 127, 127)},
        ),
    ],
    ids=["basic", "float", "inline", "nested", "relative-sibling", "negative"],
)
def test_a_faded_parent_does_not_trap_an_escaping_box(inner, samples) -> None:
    pixel = paint(_CLIP + inner + "</div></div>", 200, 200)
    for at, expected in samples.items():
        assert near(pixel(*at), expected), (at, pixel(*at))


def test_a_rounded_clip_stays_around_the_parent_of_an_escaping_box() -> None:
    body = (
        "<div style='overflow:hidden;width:100px;height:100px;border-radius:30px;"
        "background:#eee'>"
        "<div style='opacity:.5;height:80px;width:200px;background:blue'>"
        + _ESCAPED
        + "</div></div>"
    )
    pixel = paint(body, 200, 200)
    assert pixel(3, 3) == WHITE  # Chrome: rounded off
    assert near(pixel(30, 30), (118, 118, 246))
    assert near(pixel(120, 120), (255, 127, 127))


def test_the_square_clip_of_a_rounded_one_is_not_pushed_twice() -> None:
    _, text = render(
        "<div style='width:60px;height:60px;overflow:hidden;border-radius:8px'>"
        "<div style='height:9px;background:blue'></div>"
        "<div style='position:relative;height:9px;background:red'></div></div>"
    )
    pushes = [line for line in text.splitlines() if line.startswith("PushClip")]
    # One around the box's in-flow content, one around the positioned child.
    assert pushes == ["PushClip (0, 0, 60, 60) radii=(8 8, 8 8, 8 8, 8 8)"] * 2


def test_an_underline_through_descenders_is_not_blended_twice() -> None:
    # Black at .5 on white is 127 wherever there is any ink (Chrome and a
    # layer); blending the glyphs and the line one after the other gave 63.
    body = _group(
        "0.5",
        "<a style='font-size:32px;text-decoration:underline;color:#000'>gypsy jpq</a>",
    )
    pixel = paint(body)
    seen = {pixel(x, y)[0] for y in range(60) for x in range(200)}
    assert seen == {127, 255}


def test_plain_lines_of_text_need_no_layer() -> None:
    from fastenough.renderer.backends.raster import _plan_groups
    from fastenough.renderer.display_list import PushGroup

    html = _group("0.5", "<p>Some plain words<br>and more of them</p>")
    page = renderer.Page(dom.parse(html), viewport_width=200, viewport_height=160)
    commands = list(page.display_list())
    assert any(type(c) is PushGroup for c in commands)
    assert [g.cannot_overlap for g in _plan_groups(commands)] == [True]


def test_a_chain_of_groups_is_one_group() -> None:
    from fastenough.renderer.backends.raster import _plan_groups

    html = _group("0.9", _group("0.9", _group("0.9", _box(1, 1, 5, 5, "red"))))
    page = renderer.Page(dom.parse(html), viewport_width=40, viewport_height=40)
    plans = _plan_groups(list(page.display_list()))
    assert [g.wraps for g in plans] == [True, True, False]
    # .9 ** 3 = .729: 255 * (1 - .729) = 69.
    assert near(paint(html)(3, 3), (255, 69, 69), 1)


def test_tiny_text_is_not_cut_off_in_a_layer(monkeypatch) -> None:
    # A 2px font is drawn with the smallest bitmap one, 12px high.
    from fastenough.renderer.backends import raster

    monkeypatch.setattr(raster, "_FAST_GROUPS", False)
    text = "<div style='font-size:2px;line-height:30px;margin-left:5px'>MMMMMMMM</div>"
    grouped = paint(_group("0.5", text))
    plain = paint(text)
    inked = [(x, y) for y in range(60) for x in range(200) if plain(x, y) != WHITE]
    assert max(x for x, _ in inked) > 40
    for x, y in inked:
        assert grouped(x, y) != WHITE, (x, y)


_TABLE = (
    "<style>table{border-spacing:10px;background:#00f}td{width:40px;height:30px;"
    "background:#f00;padding:0}tr{background:#0f0}tbody{background:#ff0}</style>"
    "<table><tbody><tr><td></td><td></td></tr><tr><td></td><td></td></tr>"
    "</tbody></table>"
)


# Chrome, at the middle of the first cell, of the second and of the one below.
@pytest.mark.parametrize(
    ("style", "first", "second", "below"),
    [
        ("tr:first-child td:first-child{opacity:.5}", (128, 127, 0), BLUE, RED),
        ("tr:first-child{opacity:.5}", (255, 126, 0), BLUE, RED),
        ("tbody{opacity:.5}", (128, 0, 126), BLUE, (128, 0, 126)),
        (
            "tr:first-child,tr:first-child td:first-child{opacity:.5}",
            (191, 190, 0),
            BLUE,
            RED,
        ),
        (
            "tr:first-child{opacity:.5}td{background:none}",
            (126, 255, 0),
            BLUE,
            (0, 255, 0),
        ),
    ],
    ids=["cell", "row", "row-group", "cell-in-row", "row-only"],
)
def test_opacity_fades_the_background_of_a_table_part(
    style, first, second, below
) -> None:
    pixel = paint(f"{_TABLE}<style>{style}</style>")
    assert near(pixel(30, 25), first), pixel(30, 25)
    assert near(pixel(55, 25), second)  # the spacing keeps the table's colour
    assert near(pixel(30, 65), below), pixel(30, 65)


def test_cell_borders_fade_with_the_cell() -> None:
    style = "<style>td{border:6px solid #000}tr:first-child td{opacity:.5}</style>"
    pixel = paint(_TABLE + style)
    assert near(pixel(30, 13), (0, 126, 0))  # Chrome


def test_collapsed_borders_stay_on_top_of_a_faded_cell() -> None:
    style = (
        "<style>table{border-collapse:collapse}td{border:6px solid #000}"
        "tr:first-child td:first-child{opacity:.5}</style>"
    )
    pixel = paint(_TABLE + style)
    for y in (0, 2, 4):
        assert pixel(30, y) == (0, 0, 0), y  # Chrome
    assert near(pixel(30, 20), (128, 126, 0))


def test_a_transition_hint_in_the_middle_changes_nothing() -> None:
    bar = "<div style='width:200px;height:10px;background:linear-gradient({})'></div>"
    space = "90deg in hsl longer hue, red, {}blue"
    hinted = paint(bar.format(space.format("50%, ")))
    plain = paint(bar.format(space.format("")))
    assert [hinted(x, 5) for x in range(200)] == [plain(x, 5) for x in range(200)]


# -- pages without the new features are as they were --------------------------

_UNCHANGED = [
    "<body style='margin:8px'><h1>Title</h1><p>Some <b>bold</b> and <i>italic</i> text, <a href='#'>a link</a>.</p><ul><li>one<li>two</ul>",
    "<body style='margin:0'><div style='width:80px;height:50px;border:4px solid #246;border-radius:10px;background:#fc0;box-shadow:3px 3px 5px #000'></div><div style='width:60px;height:40px;overflow:hidden;background:#eee'><div style='width:100px;height:80px;background:linear-gradient(45deg,red,blue)'></div></div>",
    "<body style='margin:0'><div style='position:relative;width:100px;height:80px;background:#ddd'><div style='position:absolute;left:10px;top:10px;width:50px;height:40px;background:rgba(0,0,255,.5);z-index:2'></div><div style='position:absolute;left:30px;top:20px;width:50px;height:40px;background:#0a0;opacity:0'></div></div>",
    "<body style='margin:0'><table border=1 cellpadding=3><tr><td>a<td>b<tr><td>c<td>d</table>",
]
#: SHA-256 prefixes of the display list dump and the pixels of each page,
#: taken at fd6b0bc (step 6d-2b); the fourth page lost its `transform` box in
#: step 6d-2c-2, which draws it, and was taken again at 9c16a56.
_UNCHANGED_HASHES = [
    ("020dc9ccfc97baf2", "6a357d35c913e3e4"),
    ("86e7f6bd6fb4c274", "22b3baad5f08f8a4"),
    ("5dea2b3dab9df8b7", "20e3b8e6177c55f3"),
    ("300f75e67a32a267", "97705fd39c4e1632"),
]


@pytest.mark.parametrize("n", range(len(_UNCHANGED)))
def test_pages_without_layers_are_as_at_6d_2b(n: int) -> None:
    import hashlib

    page = renderer.Page(
        dom.parse(_UNCHANGED[n]), viewport_width=200, viewport_height=150
    )
    target = renderer.RasterBackend(200, 150)
    page.paint(target)
    seen = (
        hashlib.sha256(page.display_list().dump().encode()).hexdigest()[:16],
        hashlib.sha256(bytes(target.rgba)).hexdigest()[:16],
    )
    assert seen == _UNCHANGED_HASHES[n]
