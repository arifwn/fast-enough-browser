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


@pytest.mark.parametrize(
    "inner",
    [
        _box(10, 10, 60, 60, "rgba(255,0,0,.5)"),
        "<p style='margin:0;color:blue;position:absolute;left:5px;top:5px'>Hello world</p>",
        _box(10, 10, 60, 60, "red", "border-radius:20px"),
    ],
    ids=["translucent-box", "text", "rounded-box"],
)
def test_the_fast_path_and_the_layer_agree(monkeypatch, inner: str) -> None:
    """A group that cannot overlap itself fades its commands instead of making
    a layer; the pixels are those of the layer."""
    from fastenough.renderer.backends import raster

    body = _group("0.4", inner)
    fast = paint(body)
    monkeypatch.setattr(raster, "_FAST_GROUPS", False)
    layered = paint(body)
    for y in range(0, 160, 3):
        for x in range(0, 200, 3):
            assert fast(x, y) == layered(x, y), (x, y)


# -- pages without the new features are as they were --------------------------

_UNCHANGED = [
    "<body style='margin:8px'><h1>Title</h1><p>Some <b>bold</b> and <i>italic</i> text, <a href='#'>a link</a>.</p><ul><li>one<li>two</ul>",
    "<body style='margin:0'><div style='width:80px;height:50px;border:4px solid #246;border-radius:10px;background:#fc0;box-shadow:3px 3px 5px #000'></div><div style='width:60px;height:40px;overflow:hidden;background:#eee'><div style='width:100px;height:80px;background:linear-gradient(45deg,red,blue)'></div></div>",
    "<body style='margin:0'><div style='position:relative;width:100px;height:80px;background:#ddd'><div style='position:absolute;left:10px;top:10px;width:50px;height:40px;background:rgba(0,0,255,.5);z-index:2'></div><div style='position:absolute;left:30px;top:20px;width:50px;height:40px;background:#0a0;opacity:0'></div></div>",
    "<body style='margin:0'><table border=1 cellpadding=3><tr><td>a<td>b<tr><td>c<td>d</table><div style='transform:translate(5px,5px);width:30px;height:30px;background:#f0f'></div>",
]
#: SHA-256 prefixes of the display list dump and the pixels of each page,
#: taken at fd6b0bc (step 6d-2b), before this step.
_UNCHANGED_HASHES = [
    ("020dc9ccfc97baf2", "6a357d35c913e3e4"),
    ("86e7f6bd6fb4c274", "22b3baad5f08f8a4"),
    ("5dea2b3dab9df8b7", "20e3b8e6177c55f3"),
    ("42eba08657f3a120", "374f5346cc3d9d37"),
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
