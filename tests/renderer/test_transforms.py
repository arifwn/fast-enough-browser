"""2D transforms (step 6d-2c-2).

Expected numbers are worked out by hand, or measured from headless screenshots
of Google Chrome 158.0.8127.107 (noted as "Chrome").
"""

from __future__ import annotations

import pytest

from fastenough import dom, renderer

WHITE = (255, 255, 255)
BLACK = (0, 0, 0)
RED = (255, 0, 0)
BLUE = (0, 0, 255)


def page_of(body: str, width: int = 200, height: int = 160) -> renderer.Page:
    return renderer.Page(
        dom.parse(f"<body style='margin:0'>{body}"),
        viewport_width=width,
        viewport_height=height,
    )


def paint(body: str, width: int = 200, height: int = 160):
    """The pixel at ``(x, y)`` of ``body`` on a white page with no margins."""
    target = renderer.RasterBackend(width, height)
    page_of(body, width, height).paint(target)

    def pixel(x: int, y: int) -> tuple[int, ...]:
        at = (y * width + x) * 4
        return tuple(target.rgba[at : at + 3])

    pixel.data = bytes(target.rgba)  # type: ignore[attr-defined]
    return pixel


def box(
    style: str,
    x: int = 50,
    y: int = 50,
    w: int = 40,
    h: int = 20,
    color: str = "black",
    inner: str = "",
) -> str:
    return (
        f"<div style='position:absolute;left:{x}px;top:{y}px;width:{w}px;"
        f"height:{h}px;background:{color};{style}'>{inner}</div>"
    )


def extent(pixel, width: int = 200, height: int = 160, color=BLACK):
    """``(x0, y0, x1, y1)`` around the pixels of ``color``, or ``None``."""
    found = [
        (x, y) for y in range(height) for x in range(width) if pixel(x, y) == color
    ]
    if not found:
        return None
    xs, ys = zip(*found, strict=True)
    return (min(xs), min(ys), max(xs) + 1, max(ys) + 1)


# -- where things go -----------------------------------------------------------


def test_a_quarter_turn_about_the_centre() -> None:
    # 40 by 20 at (50, 50) has its centre at (70, 60); turned it is 20 by 40.
    pixel = paint(box("transform:rotate(90deg)"))
    assert extent(pixel) == (60, 40, 80, 80)
    assert pixel(70, 60) == BLACK


def test_a_rotation_of_45_degrees() -> None:
    # A 40px square centred on (70, 70) becomes a diamond whose corners are
    # 20 * sqrt(2) = 28.3 from the centre.
    pixel = paint(box("transform:rotate(45deg)", h=40))
    assert pixel(70, 70) == BLACK
    assert pixel(70, 44) == BLACK
    assert pixel(70, 95) == BLACK
    assert pixel(44, 70) == BLACK
    assert pixel(95, 70) == BLACK
    assert pixel(52, 52) == WHITE
    assert pixel(88, 88) == WHITE
    x0, y0, x1, y1 = extent(pixel)
    assert 41 <= x0 <= 43
    assert 41 <= y0 <= 43
    assert 97 <= x1 <= 99
    assert 97 <= y1 <= 99


def test_translate_rotate_scale_and_transform_apply_in_that_order() -> None:
    # From the centre (80, 70): a point moves 5 right (transform), is scaled
    # by 2 in x, turned a quarter and moved 10 right (translate). The box
    # (-20..20, -10..10) ends at x 0..20, y -30..50.
    style = "translate:10px 0;rotate:90deg;scale:2 1;transform:translateX(5px)"
    assert extent(paint(box(style, x=60, y=60))) == (80, 40, 100, 120)


@pytest.mark.parametrize(
    ("origin", "expected"),
    [
        ("top left", (30, 50, 50, 90)),
        ("100% 100%", (90, 30, 110, 70)),
        ("10px 5px", (45, 45, 65, 85)),
        ("left bottom", (50, 70, 70, 110)),
    ],
)
def test_transform_origin(origin: str, expected) -> None:
    style = f"transform:rotate(90deg);transform-origin:{origin}"
    assert extent(paint(box(style))) == expected


@pytest.mark.parametrize(
    "style",
    [
        "transform:translate(50%,-100%)",
        "translate:50% -100%",
        "transform:translate(calc(25% + 10px),-20px)",
    ],
)
def test_percentages_are_of_the_box(style: str) -> None:
    assert extent(paint(box(style))) == (70, 30, 110, 50)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("content-box", (20, 10, 60, 40)),
        ("fill-box", (20, 10, 60, 40)),
        ("border-box", (40, 30, 80, 60)),
        ("stroke-box", (40, 30, 80, 60)),
        ("view-box", (40, 30, 80, 60)),
    ],
)
def test_transform_box_is_the_reference_of_percentages(value, expected) -> None:
    # Chrome. The content box is 20 by 10, the border box 40 by 30.
    style = (
        f"transform-box:{value};transform:translate(100%,100%);width:20px;"
        "height:10px;padding:5px;border:5px solid;background:black"
    )
    assert extent(paint(f"<div style='{style}'></div>")) == expected


_RICH = (
    "width:80px;height:50px;border:4px solid #246;border-radius:12px;"
    "box-shadow:3px 3px 5px #000;background:linear-gradient(45deg,red,blue);"
    "font-size:16px;color:white;overflow:hidden;opacity:.8"
)


@pytest.mark.parametrize(
    "move", ["transform:translate(13px,7px)", "translate:13px 7px"]
)
def test_a_whole_pixel_translation_is_position_relative(move: str) -> None:
    inner = (
        "Some text<div style='width:200px;height:9px;background:green'></div>"
        "<a style='text-decoration:underline'>more</a>"
    )
    moved = paint(f"<div style='{_RICH};{move}'>{inner}</div>")
    offset = paint(
        f"<div style='{_RICH};position:relative;left:13px;top:7px'>{inner}</div>"
    )
    assert moved.data == offset.data


def test_a_fraction_of_a_pixel_is_not_snapped() -> None:
    # Chrome: a quarter pixel right covers a quarter of the pixel at 80 and
    # leaves three quarters of the one at 50.
    pixel = paint(box("transform:translate(.25px,0)"))
    assert abs(pixel(50, 60)[0] - 63) <= 1, pixel(50, 60)
    assert abs(pixel(90, 60)[0] - 191) <= 1, pixel(90, 60)
    assert pixel(70, 60) == BLACK
    assert pixel(70, 49) == WHITE  # and nothing moves up or down


def test_scaled_boxes_stay_sharp() -> None:
    # 30 by 20 with a 2px border at scale 4 about (115, 110): 136 by 96 from
    # (47, 62), an 8px border, and no other colour anywhere.
    style = "transform:scale(4);border:2px solid red"
    pixel = paint(box(style, x=98, y=98, w=30, h=20, color="blue"), 240, 200)
    seen = {pixel(x, y) for y in range(200) for x in range(240)}
    assert seen == {WHITE, RED, BLUE}
    assert extent(pixel, 240, 200, BLUE) == (55, 70, 175, 150)
    assert extent(pixel, 240, 200, RED) == (47, 62, 183, 158)


def test_a_flipped_image() -> None:
    from fastenough.renderer import encode_png

    data = encode_png(2, 1, bytes((255, 0, 0, 255, 0, 0, 255, 255)))
    import base64

    url = "data:image/png;base64," + base64.b64encode(data).decode()
    img = f"<img src='{url}' style='display:block;width:40px;height:20px;{{}}'>"
    plain = paint(img.format(""))
    flipped = paint(img.format("transform:scaleX(-1)"))
    assert plain(5, 10) == RED
    assert plain(35, 10) == BLUE
    assert flipped(5, 10) == BLUE
    assert flipped(35, 10) == RED


def test_a_skew() -> None:
    # skewX(45deg) about (70, 70) moves a row as far right as it is below the
    # centre: the row at y = 52.5 is at x 32.5..72.5, at y = 87.5 at
    # 67.5..107.5.
    pixel = paint(box("transform:skewX(45deg)", h=40))
    assert pixel(35, 52) == BLACK
    assert pixel(75, 52) == WHITE
    assert pixel(105, 87) == BLACK
    assert pixel(65, 87) == WHITE


def test_a_3d_rotation_is_flattened() -> None:
    # Chrome: rotateY(60deg) halves the width, about the centre.
    pixel = paint(box("transform:rotateY(60deg)", w=40, h=40))
    assert extent(pixel) == (60, 50, 80, 90)


def test_perspective_alone_changes_nothing() -> None:
    pixel = paint(box("transform:perspective(100px)"))
    assert extent(pixel) == (50, 50, 90, 70)


def test_a_hidden_back_face() -> None:
    hidden = "backface-visibility:hidden;transform:"
    assert extent(paint(box(hidden + "rotateY(180deg)"))) is None  # Chrome
    assert extent(paint(box(hidden + "scaleX(-1)"))) == (50, 50, 90, 70)  # Chrome


def test_nested_transforms_compose() -> None:
    # The child turns a quarter about its centre, inside a parent moved by
    # (30, 10) and turned a half about its own.
    child = box("transform:rotate(90deg)", x=0, y=0, w=20, h=10, color="blue")
    parent = box(
        "transform:translate(30px,10px) rotate(180deg)",
        w=60,
        h=40,
        color="#ddd",
        inner=child,
    )
    pixel = paint(parent)
    # Child alone: x 5..15, y -5..15 of the parent's box. The parent turns
    # that about (30, 20) to x 45..55, y 25..45, at (50, 50) moved (30, 10).
    assert extent(pixel, color=BLUE) == (125, 85, 135, 105)


def test_nested_rotations_resample_once() -> None:
    alone = box(
        "border:3px solid black;transform:rotate(20deg)",
        x=50,
        y=50,
        w=80,
        h=40,
        color="white",
        inner="Hello",
    )
    nested = (
        "<div style='position:absolute;left:50px;top:50px;width:80px;height:40px;"
        "border:3px solid transparent;transform:rotate(5deg)'>"
        "<div style='position:absolute;left:-3px;top:-3px;width:80px;height:40px;"
        "border:3px solid transparent;transform:rotate(5deg)'>"
        "<div style='position:absolute;left:-3px;top:-3px;width:80px;height:40px;"
        "border:3px solid transparent;transform:rotate(5deg)'>"
        "<div style='position:absolute;left:-3px;top:-3px;width:80px;height:40px;"
        "border:3px solid black;background:white;transform:rotate(5deg)'>Hello</div>"
        "</div></div></div>"
    )
    expected = paint(alone)
    actual = paint(nested)
    assert actual.data == expected.data


def test_nested_transforms_with_opacity_group_between() -> None:
    # An opacity group between rotated levels blends its children together
    # before compositing over the outer rotated box.
    overlapping = (
        "<div style='opacity:.5'>"
        + box("transform:rotate(10deg)", x=10, y=10, w=40, h=40, color="red")
        + box("transform:rotate(10deg)", x=10, y=10, w=40, h=40, color="blue")
        + "</div>"
    )
    outer = box(
        "transform:rotate(10deg)",
        x=20,
        y=20,
        w=100,
        h=100,
        color="white",
        inner=overlapping,
    )
    pixel = paint(outer)
    # Blue covers red inside the 0.5 group, then 0.5 blue over white = (127, 127, 255).
    c = pixel(50, 50)
    assert c[0] in (127, 128), c
    assert c[1] in (127, 128), c
    assert c[2] == 255, c


def test_nested_cancelling_rotations_stay_sharp() -> None:
    inner = box(
        "transform:rotate(-90deg)", x=0, y=0, w=60, h=30, color="white", inner="Hi"
    )
    outer = box(
        "transform:rotate(90deg)", x=40, y=40, w=60, h=30, color="white", inner=inner
    )
    pixel = paint(outer)
    # Unresampled bitmap text has only pure black and white pixels.
    colors = {pixel(x, y) for y in range(160) for x in range(200)}
    assert colors == {WHITE, BLACK}


def test_a_clip_around_a_transform_stays_as_it_is() -> None:
    clip = "<div style='width:100px;height:100px;overflow:hidden'>{}</div>"
    inner = "<div style='width:100px;height:100px;background:black;{}'></div>"
    pixel = paint(clip.format(inner.format("transform:rotate(45deg)")))
    assert extent(pixel) == (0, 0, 100, 100)
    assert pixel(2, 2) == WHITE  # the turned box does not reach the corner


def test_a_clip_inside_a_transform_turns_with_it() -> None:
    child = "<div style='width:200px;height:200px;background:black'></div>"
    pixel = paint(box("overflow:hidden;transform:rotate(45deg)", h=40, inner=child))
    x0, y0, x1, y1 = extent(pixel)
    assert 41 <= x0 <= 43
    assert 97 <= x1 <= 99
    assert 41 <= y0 <= 43
    assert 97 <= y1 <= 99
    assert pixel(52, 52) == WHITE


def test_positioned_descendants_of_a_transform_are_transformed_and_clipped() -> None:
    child = box("", x=10, y=10, w=100, h=100, color="red")
    pixel = paint(box("overflow:hidden;transform:translate(20px,0)", inner=child))
    assert extent(pixel, color=RED) == (80, 60, 110, 70)


def test_opacity_fades_the_transformed_result() -> None:
    inner = box("", x=0, y=0, color="black")
    pixel = paint(box("opacity:.5;transform:rotate(90deg)", inner=inner))
    assert pixel(70, 45) == (127, 127, 127) or pixel(70, 45) == (128, 128, 128)


def test_a_group_with_transforms_is_not_a_chain_of_groups() -> None:
    # A tiled image can only be faded in a layer; the group around it also
    # holds another group, which must not make it pass its alpha down.
    import base64

    data = renderer.encode_png(1, 1, bytes((0, 0, 0, 255)))
    url = "data:image/png;base64," + base64.b64encode(data).decode()
    moved = box(f"transform:translate(0,30px);background:url({url})", color="")
    group = "<div style='opacity:.5'><div style='opacity:.5'>x</div></div>"
    pixel = paint(f"<div style='opacity:.5'>{moved}{group}</div>")
    assert abs(pixel(70, 90)[0] - 127) <= 1, pixel(70, 90)


def test_a_transformed_table_row_moves_with_its_cells() -> None:
    table = (
        "<table style='border-spacing:4px'><tr style='transform:translate(50px,50px)'>"
        "<td style='width:30px;height:20px;background:black;padding:1px'></td></tr>"
        "<tr><td style='height:10px'></td></tr></table>"
    )
    assert extent(paint(table)) == (54, 54, 86, 76)  # Chrome


def test_a_percentage_of_a_table_includes_its_caption() -> None:
    table = (
        "<table style='border-spacing:4px;background:black;transform:translate(100%,100%)'>"
        "<caption style='height:30px;background:black;color:black;padding:0'>x</caption>"
        "<tr><td style='width:30px;height:20px'></td></tr></table>"
    )
    assert extent(paint(table)) == (40, 60, 80, 120)  # Chrome


@pytest.mark.parametrize(
    "html",
    [
        "<span style='background:black;color:black;{}'>MMMM</span>",
        (
            "<table style='border-spacing:4px'><col style='background:black;{}'>"
            "<tr><td style='width:30px;height:20px'></table>"
        ),
    ],
    ids=["inline-box", "column"],
)
def test_boxes_that_cannot_be_transformed(html: str) -> None:
    plain = paint(html.format(""))
    styled = paint(html.format("transform:translate(50px,50px)"))
    assert plain.data == styled.data
    assert (
        page_of(html.format("rotate:45deg")).display_list().dump().count("Transform")
        == 0
    )


@pytest.mark.parametrize(
    "value",
    [
        "transform:scale(0)",
        "transform:scale(1,0)",
        "scale:0",
        "transform:matrix(1,1,1,1,0,0)",
        "transform:rotateX(90deg)",
    ],
)
def test_a_matrix_without_an_inverse_paints_nothing(value: str) -> None:
    child = box("", x=60, y=0, color="black")
    pixel = paint(box(value, inner=child))
    assert extent(pixel) is None


# -- containing blocks ---------------------------------------------------------


@pytest.mark.parametrize("position", ["absolute", "fixed"])
@pytest.mark.parametrize("value", ["translate:0px", "rotate:0deg", "scale:1"])
def test_the_individual_properties_make_a_containing_block(position, value) -> None:
    child = (
        f"<div style='position:{position};left:0;top:0;width:10px;height:10px;"
        "background:black'></div>"
    )
    html = f"<div style='margin:40px;width:50px;height:50px;{value}'>{child}</div>"
    assert extent(paint(html)) == (40, 40, 50, 50)  # Chrome


def test_a_transform_on_an_inline_box_makes_no_containing_block() -> None:
    html = (
        "<div style='margin:40px'><span style='transform:rotate(9deg)'>MM"
        "<div style='position:fixed;left:0;top:0;width:10px;height:10px;"
        "background:black'></div></span></div>"
    )
    pixel = paint(html)
    assert pixel(2, 2) == BLACK


def test_the_display_list_has_the_matrix() -> None:
    lines = page_of(box("transform:rotate(90deg)")).display_list().dump().splitlines()
    assert "PushTransform matrix(0, 1, -1, 0, 130, -10)" in lines
    assert lines.index("PushTransform matrix(0, 1, -1, 0, 130, -10)") < lines.index(
        "PopTransform"
    )


def test_content_past_the_budget_is_left_out(monkeypatch) -> None:
    from fastenough.renderer.backends import raster

    body = box("transform:rotate(30deg)") + box("transform:rotate(30deg)", x=120)
    assert paint(body)(140, 60) == BLACK
    monkeypatch.setattr(raster, "TRANSFORM_BUDGET", 4000)
    pixel = paint(body)
    assert pixel(70, 60) == BLACK
    assert pixel(140, 60) == WHITE


# -- text mode -------------------------------------------------------------


def text_of(body: str, columns: int = 40) -> list[str]:
    page = page_of(body, columns * 8, 160)
    return renderer.TextBackend(columns=columns).render(page).to_string().split("\n")


def test_text_mode_centres_a_translated_box() -> None:
    html = (
        "<div style='position:absolute;left:50%;top:80px;width:80px;"
        "transform:translate(-50%,-50%)'>centered!!</div>"
    )
    # Column 20 less half of ten; the row moves by half a row, to itself.
    assert text_of(html)[5] == " " * 15 + "centered!!"


def test_text_mode_does_not_scale_or_rotate() -> None:
    assert text_of("<div style='width:160px;transform:scale(.9)'>card</div>") == [
        "card"
    ]
    assert text_of("<div style='width:80px;transform:rotate(90deg)'>x")[0] == "x"


def test_text_mode_adds_nested_moves_and_moves_clips() -> None:
    html = (
        "<div style='transform:translate(40px,32px)'>"
        "<div style='transform:translate(8px,16px)'>nest</div></div>"
    )
    assert text_of(html) == ["", "", "", "      nest"]
    clipped = (
        "<div style='transform:translate(16px,0);overflow:hidden;width:40px;"
        "height:16px'>abcdefghij</div>"
    )
    assert text_of(clipped) == ["  abcde"]


def test_text_mode_hides_what_cannot_be_inverted() -> None:
    html = "<div style='transform:scale(0)'>gone</div><div>stays</div>"
    assert text_of(html) == ["", "stays"]


def test_text_mode_reaches_to_where_boxes_are_moved() -> None:
    html = "<div style='width:80px;transform:translate(400px,0)'>moved</div>"
    assert text_of(html, 20) == [" " * 50 + "moved"]
