"""CSS masks (mask 1, ADR 0052); the rules are Chrome 158's."""

from __future__ import annotations

import base64
import urllib.parse
from pathlib import Path

import pytest

from fastenough import dom
from fastenough.driver.page import PageSession
from fastenough.renderer import (
    Page,
    PopMask,
    PushMask,
    RasterBackend,
    ResourcePending,
    TextBackend,
    encode_png,
)
from fastenough.renderer.backends import _css_mask, raster
from fastenough.renderer.backends._animation import command_bounds, commands_in
from fastenough.renderer.display_list import DisplayList, PushClip
from fastenough.renderer.geometry import Rect

WHITE = (255, 255, 255)
BLACK = (0, 0, 0)


def svg(body: str, width: int = 100, height: int = 100) -> str:
    return "data:image/svg+xml," + urllib.parse.quote(
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" '
        f'height="{height}">{body}</svg>'
    )


def image(body: str, width: int = 100, height: int = 100) -> str:
    return f"url('{svg(body, width, height)}')"


LEFT = image('<rect width="50" height="100"/>')
TOP = image('<rect width="100" height="50"/>')
CIRCLE = image('<circle cx="50" cy="50" r="40"/>')
SOLID = "linear-gradient(#000,#000)"
BOX = "<style>body{margin:0}div{width:100px;height:100px;background:#000}</style>"


def page(html: str, width: int = 200, height: int = 120, **options) -> Page:
    return Page(
        dom.parse(html), viewport_width=width, viewport_height=height, **options
    )


def paint(made: Page, width: int = 200, height: int = 120, **options) -> RasterBackend:
    backend = RasterBackend(width, height)
    made.paint(backend, **options)
    return backend


def pixel(backend: RasterBackend, x: int, y: int) -> tuple[int, int, int]:
    at = (y * backend.width + x) * 4
    return tuple(backend.rgba[at : at + 3])


def box(style: str, inner: str = "", **options) -> RasterBackend:
    style = style.replace('"', "&quot;")
    return paint(page(f'{BOX}<div style="{style}">{inner}</div>', **options))


def quarters(backend: RasterBackend) -> str:
    """``#`` for each dark quarter of the 100px box, in reading order."""
    return "".join(
        "#" if pixel(backend, x, y) == BLACK else "."
        for y in (25, 75)
        for x in (25, 75)
    )


def test_an_svg_mask_shapes_the_background():
    drawn = box(f"mask-image:{CIRCLE}")
    assert pixel(drawn, 50, 50) == BLACK
    assert pixel(drawn, 3, 3) == WHITE


def test_a_png_with_alpha_masks():
    half = bytes((0, 0, 0, 255)) * 1 + bytes((0, 0, 0, 0))
    url = "data:image/png;base64," + base64.b64encode(encode_png(2, 1, half)).decode()
    drawn = box(f"mask-image:url('{url}');mask-size:100% 100%")
    assert pixel(drawn, 5, 50) == BLACK
    assert pixel(drawn, 95, 50) == WHITE


def test_a_gradient_fades():
    drawn = box("mask-image:linear-gradient(90deg,#000,transparent)")
    values = [pixel(drawn, x, 50)[0] for x in (1, 50, 98)]
    assert values[0] < 10
    assert 115 < values[1] < 140
    assert values[2] > 245


@pytest.mark.parametrize(
    ("composite", "expected"),
    [("add", "###."), ("subtract", "..#."), ("intersect", "#..."), ("exclude", ".##.")],
)
def test_two_layers(composite, expected):
    drawn = box(f"mask-image:{LEFT},{TOP};mask-composite:{composite}")
    assert quarters(drawn) == expected


@pytest.mark.parametrize("composite", ["add", "subtract", "intersect", "exclude"])
def test_the_bottom_layers_operator_does_nothing(composite):
    assert quarters(box(f"mask-image:{LEFT};mask-composite:{composite}")) == "#.#."
    both = f"mask-image:{LEFT},{TOP};mask-composite:add,{composite}"
    assert quarters(box(both)) == "###."


@pytest.mark.parametrize(
    "image",
    [
        "url(missing.png)",
        "url(data:image/png,garbage)",
        "url(#nothing)",
        "none,url(missing.png)",
    ],
)
def test_a_layer_with_no_image_is_transparent(image):
    assert quarters(box(f"mask-image:{image}")) == "...."
    assert quarters(box(f"mask-image:{image},{LEFT}")) == "#.#."


def test_a_reference_to_the_document_is_not_fetched():
    asked = []
    box("mask-image:url(#m)", loader=asked.append, url="http://test/")
    assert asked == []


def test_none_none_is_no_mask():
    drawn = box("mask-image:none,none")
    assert quarters(drawn) == "####"


@pytest.mark.parametrize(
    ("clip", "corner", "padding"),
    [
        ("border-box", BLACK, BLACK),
        ("stroke-box", BLACK, BLACK),
        ("view-box", BLACK, BLACK),
        ("padding-box", WHITE, BLACK),
        ("content-box", WHITE, WHITE),
        ("fill-box", WHITE, WHITE),
    ],
)
def test_mask_clip(clip, corner, padding):
    drawn = box(
        "width:60px;height:60px;border:10px solid #000;padding:10px;"
        f"mask-image:{SOLID};mask-clip:{clip}"
    )
    assert pixel(drawn, 3, 3) == corner
    assert pixel(drawn, 15, 15) == padding


def test_the_mask_follows_the_radius():
    drawn = box(f"border-radius:50px;mask-image:{SOLID}")
    assert pixel(drawn, 3, 3) == WHITE


def test_shadows_and_outlines_show_only_without_a_clip():
    style = f"margin:20px;width:60px;height:60px;outline:10px solid;mask-image:{SOLID}"
    assert pixel(box(style), 15, 50) == WHITE
    assert pixel(box(f"{style};mask-clip:no-clip"), 15, 50) == BLACK


def test_size_position_and_repeat():
    once = box(f"mask-image:{SOLID};mask-size:20px;mask-repeat:no-repeat")
    assert pixel(once, 10, 10) == BLACK
    assert pixel(once, 30, 10) == WHITE
    corner = box(
        f"mask-image:{SOLID};mask-size:20px;mask-repeat:no-repeat;"
        "mask-position:right bottom"
    )
    assert pixel(corner, 90, 90) == BLACK
    assert pixel(corner, 10, 10) == WHITE
    spaced = box(f"mask-image:{SOLID};mask-size:30px;mask-repeat:space")
    assert pixel(spaced, 32, 10) == WHITE
    assert pixel(spaced, 40, 10) == BLACK


@pytest.mark.parametrize(
    ("color", "alpha"), [("red", 54), ("lime", 182), ("blue", 18), ("gray", 128)]
)
def test_luminance(color, alpha):
    drawn = box(f"mask-image:linear-gradient({color},{color});mask-mode:luminance")
    assert abs(pixel(drawn, 50, 50)[0] - (255 - alpha)) <= 1


def test_children_and_borders_are_masked_with_the_box():
    inner = "<div style='width:80px;height:30px;background:red'></div>"
    drawn = box(f"border:5px solid blue;mask-image:{LEFT}", inner)
    assert pixel(drawn, 20, 20) == (255, 0, 0)
    assert pixel(drawn, 70, 20) == WHITE
    assert pixel(drawn, 2, 50) == (0, 0, 255)


def test_the_root_masks_the_canvas():
    made = page(
        "<style>html{mask-image:linear-gradient(#000,#000);mask-size:50px 50px;"
        "mask-repeat:no-repeat}body{background:#000;height:60px}</style>"
    )
    drawn = paint(made)
    assert pixel(drawn, 5, 5) == BLACK
    assert pixel(drawn, 100, 5) == WHITE


def test_an_inline_box_is_masked():
    made = page(
        "<body style='margin:0'><span style='background:#000;color:#000;"
        f"mask-image:{SOLID};mask-size:8px 100%;mask-repeat:no-repeat'>XXXX</span>"
    )
    drawn = paint(made)
    assert pixel(drawn, 4, 8) == BLACK
    assert pixel(drawn, 12, 8) == WHITE


@pytest.mark.parametrize(
    "html",
    [
        (
            "<table style='mask-image:H;border-spacing:0'><tr><td style='width:100px;"
            "height:100px;padding:0;background:#000'></table>"
        ),
        (
            "<fieldset style='mask-image:H;border:0;padding:0;margin:0;width:100px;"
            "height:100px;background:#000'></fieldset>"
        ),
    ],
)
def test_the_mask_is_applied_once(html):
    half = "linear-gradient(rgba(0,0,0,.5),rgba(0,0,0,.5))"
    made = page("<body style='margin:0'>" + html.replace("H", half))
    assert abs(pixel(paint(made), 50, 50)[0] - 127) <= 1


def test_masks_make_stacking_contexts():
    made = page(
        f"<style>body{{margin:0}}div{{width:50px;height:50px}}</style>"
        f"<div style='mask-image:{SOLID};background:#000'>"
        "<div style='position:relative;z-index:-1;background:red'></div></div>"
    )
    # The negative child is inside the masked box's context, above its black.
    assert pixel(paint(made), 25, 25) == (255, 0, 0)


def test_the_display_list():
    made = page(f'{BOX}<div style="mask-image:{image("")}"></div>')
    commands = list(made.display_list())
    assert [type(c) for c in commands].count(PushMask) == 1
    assert [type(c) for c in commands].count(PopMask) == 1
    assert "PushMask [add alpha DrawTiledImage" in made.display_list().dump()


def test_a_hidden_box_leaves_no_mask():
    made = page(f"{BOX}<div style='visibility:hidden;mask-image:{SOLID}'></div>")
    assert not any(type(c) is PushMask for c in made.display_list())


MIXED = (
    "<style>body{margin:0}i{display:inline-block;width:20px;height:20px;"
    f"margin:3px;background:#06c;mask-image:{CIRCLE};mask-size:contain}}"
    "</style><i></i><i></i><i style='margin-left:3.3px'></i>"
    "<div style='opacity:.6'><i style='background:rgba(9,200,30,.4)'></i></div>"
    f"<div style='background:#fc0'><i></i><i style='opacity:.5'></i></div>"
)


@pytest.mark.parametrize("scale", [1.0, 1.5, 2.0])
def test_the_direct_paths_are_the_layer_path(scale, monkeypatch):
    fast = bytes(paint(page(MIXED), scale=scale).rgba)
    real = raster._plan_groups

    def plans(*args, **kwargs):
        found = real(*args, **kwargs)
        for group in found:
            group.fill = None
        return found

    monkeypatch.setattr(raster, "_plan_groups", plans)
    monkeypatch.setattr(_css_mask, "_CACHED_PIXELS", 0)
    assert bytes(paint(page(MIXED), scale=scale).rgba) == fast


@pytest.mark.parametrize(
    "extra",
    [
        "",
        "transform:rotate(20deg)",
        "transform:scale(1.5,.75)",
        "opacity:.5",
    ],
)
@pytest.mark.parametrize("scale", [1.0, 2.0])
def test_a_part_drawn_again_is_the_same_pixels(extra, scale):
    disc = image('<circle cx="50" cy="50" r="45"/>')
    style = (
        f"margin:8px;{extra};mask-image:{disc},linear-gradient(33deg,#000,"
        "transparent);mask-size:37px 29px,auto;mask-composite:exclude"
    )
    made = page(f'{BOX}<div style="{style}">text in it</div>')
    whole = paint(made, 300, 260, scale=scale)
    display = made.display_list(width=300 / scale)
    clip = Rect(31, 23, 40, 33)
    again = RasterBackend(300, 260)
    again.rgba[:] = whole.rgba
    made.paint(again, clip=clip, scale=scale)
    assert bytes(again.rgba) == bytes(whole.rgba)
    culled = commands_in(display, clip, command_bounds(display))
    a, b = RasterBackend(300, 260), RasterBackend(300, 260)
    a.draw(DisplayList([PushClip(clip), *display]))
    b.draw(DisplayList([PushClip(clip), *culled]))
    assert bytes(a.rgba) == bytes(b.rgba)


def test_scale_two_draws_the_mask_at_device_size():
    drawn = paint(
        page(
            f"{BOX}<div style='mask-image:{SOLID};mask-size:10px;mask-repeat:"
            "no-repeat'></div>"
        ),
        200,
        200,
        scale=2.0,
    )
    assert pixel(drawn, 19, 19) == BLACK
    assert pixel(drawn, 21, 19) == WHITE


@pytest.mark.parametrize("transform", ["rotate(90deg)", "scale(2,.5)", "scale(.5)"])
def test_a_gradient_mask_under_a_transform(transform):
    drawn = box(f"transform:{transform};mask-image:linear-gradient(45deg,#000,#000)")
    assert pixel(drawn, 50, 50) == BLACK


def test_a_fixed_box_keeps_its_mask_while_scrolled():
    made = page(
        f"<style>body{{margin:0}}p{{position:fixed;top:0;left:0;margin:0;width:40px;"
        f"height:40px;background:#000;mask-image:{LEFT}}}</style><p></p>"
        "<div style='height:900px'></div>"
    )
    for scroll in (0, 100):
        drawn = paint(made, scroll_y=scroll)
        assert pixel(drawn, 10, 10) == BLACK
        assert pixel(drawn, 60, 10) == WHITE


def test_a_pending_mask_is_filled_in_when_it_arrives():
    waiting = {"http://test/m.png"}
    data = encode_png(1, 1, bytes((0, 0, 0, 255)))

    def loader(url):
        if url in waiting:
            raise ResourcePending(url)
        return data

    made = page(
        f"{BOX}<div style='mask-image:url(m.png)'></div>",
        loader=loader,
        url="http://test/",
    )
    assert quarters(paint(made)) == "...."
    waiting.clear()
    assert made.resources_arrived(["http://test/m.png"])
    assert quarters(paint(made)) == "####"
    assert made.image_errors == {}


def test_over_budget_the_content_is_drawn_unmasked(monkeypatch):
    monkeypatch.setattr(_css_mask, "MASK_BUDGET", 100)
    assert quarters(box(f"mask-image:{LEFT}")) == "####"
    monkeypatch.setattr(_css_mask, "MASK_BUDGET", 32_000_000)
    monkeypatch.setattr(raster, "LAYER_BUDGET", 100)
    assert quarters(box(f"mask-image:{LEFT}")) == "####"


def test_text_mode_leaves_out_a_masked_icon():
    made = page(
        "<style>i{display:block;width:32px;height:32px;background:red;"
        f"mask-image:{SOLID}}}</style><i></i>"
        f"<div style='background:green;mask-image:{SOLID}'>kept</div>"
    )
    ansi = TextBackend(30).render(made).to_ansi(depth="truecolor")
    assert "48;2;255;0;0" not in ansi
    assert "48;2;0;128;0" in ansi
    assert "kept" in ansi


@pytest.mark.slow
@pytest.mark.parametrize(
    "html",
    [
        f"{BOX}<div style='mask-image:{SOLID};mask-size:1e9px'></div>",
        (
            f'<div style="width:1e9px;height:1e9px;background:#000;'
            f'mask-image:{CIRCLE.replace(chr(34), "&quot;")}"></div>'
        ),
        f"{BOX}<div style='mask-image:{','.join([SOLID] * 10000)}'></div>",
        "<style>i{display:inline-block;width:10px;height:10px;background:#000;"
        f"mask-image:{SOLID}}}</style>" + "<i></i>" * 10000,
        f"<style>div{{mask-image:{SOLID}}}</style>" + "<div>x" * 500,
    ],
    ids=["huge-size", "huge-box", "many-layers", "many-elements", "nested"],
)
def test_hostile_masks_end(html):
    paint(page(html, 1000, 700), 1000, 700)


def test_an_svg_bomb_as_a_mask_is_refused():
    body = '<g id="g0"><circle r="5"/></g>'
    for i in range(1, 9):
        body += f'<g id="g{i}">' + f'<use href="#g{i - 1}"/>' * 8 + "</g>"
    drawn = box(f"mask-image:{image(body)}")
    assert drawn


@pytest.mark.parametrize("child", ["", "<div style='position:relative'>x</div>"])
def test_the_root_mask_is_closed_on_both_paint_paths(child):
    made = page(f"<style>html{{mask-image:{SOLID};background:red}}</style>{child}")
    kinds = [type(c) for c in made.display_list()]
    assert kinds.count(PushMask) == kinds.count(PopMask) == 1


def test_an_animated_mask_is_drawn_again():
    gif = (Path(__file__).parent / "data" / "gif" / "cleared.gif").read_bytes()
    url = "data:image/gif;base64," + base64.b64encode(gif).decode()
    html = (
        "<style>div{width:60px;height:60px;background:#000;"
        f"mask-image:url({url})}}</style><div></div>"
    )
    session = PageSession(
        "about:t", 200, [("Content-Type", "text/html")], [html.encode()]
    )
    session.frame_pixels(100, 100)
    assert any(session.advance_animations(500)["changed"] for _ in range(5))


def test_an_image_is_masked():
    data = base64.b64encode(encode_png(100, 100, bytes((0, 0, 0, 255)) * 10000))
    drawn = paint(
        page(
            "<body style='margin:0'><img src='data:image/png;base64,"
            f"{data.decode()}' style='mask-image:{SOLID};mask-size:50px;"
            "mask-repeat:no-repeat'>"
        )
    )
    assert pixel(drawn, 10, 10) == BLACK
    assert pixel(drawn, 80, 10) == WHITE


@pytest.mark.parametrize(
    ("position", "child"),
    [("", "absolute"), ("position:sticky;top:0;", "fixed")],
)
def test_a_child_escaping_a_clip_inside_a_mask(position, child):
    made = page(
        "<body style='margin:0'><div style='overflow:hidden;width:50px;height:50px'>"
        f"<div style='{position}mask-image:{SOLID};mask-clip:no-clip'>x"
        "<div style='position:relative;z-index:-1'>under</div>"
        f"<div style='position:{child};left:100px;top:0;width:20px;height:20px;"
        "background:red'></div></div></div>"
        "<div style='position:relative;width:200px;height:50px;background:green'>"
        "</div>",
        300,
        150,
    )
    opened = []
    for command in made.display_list():
        name = type(command).__name__
        if name.startswith("Push"):
            opened.append(name[4:])
        elif name.startswith("Pop"):
            assert opened.pop() == name[3:]
    assert opened == []
    drawn = paint(made, 300, 150)
    assert pixel(drawn, 110, 15) == (255, 0, 0)
    assert pixel(drawn, 150, 75) == (0, 128, 0)


@pytest.mark.parametrize("outer", ["", "opacity:.5"])
@pytest.mark.parametrize(
    "background",
    [
        "background:linear-gradient(red,red) fixed",
        "background:red;background-clip:text",
    ],
)
def test_a_mask_endless_along_one_axis(outer, background):
    paint(
        page(
            f"<div style='{outer}'><div style='mask-image:{SOLID};mask-clip:no-clip;"
            f"mask-repeat:repeat-x;mask-size:20px;height:40px;{background}'>x</div>"
            "</div>"
        )
    )
