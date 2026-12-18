"""``<fieldset>`` and its rendered ``<legend>`` (roadmap step 6c-3).

The expected rectangles were compared with Chrome. Sizes are fixed by the
style sheet so that they do not depend on a font.
"""

from __future__ import annotations

import time

import pytest

from fastenough import dom, renderer
from fastenough.renderer.backends.raster import RasterBackend
from fastenough.renderer.backends.text import TextBackend
from fastenough.renderer.boxes import BlockBox, ReplacedBox
from fastenough.renderer.fonts.metrics import CellMeasurer

BASE = (
    "<!DOCTYPE html><style>*{margin:0;padding:0}body{width:400px}"
    "fieldset{border:0 solid;margin:0;padding:0}legend{padding:0}"
    "#c{height:10px}</style>"
)
F = "border:4px solid;padding:10px 30px;"
L = "width:30px;height:20px;"
C = "<div id=c></div>"


def layout(html: str) -> BlockBox:
    page = renderer.Page(dom.parse(BASE + "<body>" + html))
    return page.layout(width=800.0)


def rects(html: str) -> dict[str, tuple[float, float, float, float]]:
    """The border boxes of the elements with an ``id``."""
    found: dict[str, tuple[float, float, float, float]] = {}
    stack = [layout(html)]
    while stack:
        box = stack.pop()
        stack.extend(reversed(box.children))
        for line in getattr(box, "lines", ()):
            stack.extend(
                f.box for f in line.fragments if isinstance(f.box, ReplacedBox)
            )
        element = box.element
        if (
            isinstance(box, (BlockBox, ReplacedBox))
            and hasattr(element, "get_attribute")
            and not getattr(box, "pseudo_element", None)
        ):
            name = element.get_attribute("id")
            if name and name not in found:
                r = box.border_box
                found[name] = (r.x, r.y, r.width, r.height)
    return found


def fieldset(
    style: str = F,
    legend: str = L,
    content: str = C,
    *,
    attributes: str = "",
    before: str = "",
) -> dict[str, tuple[float, float, float, float]]:
    return rects(
        f"<fieldset id=f style='{style}'>{before}"
        f"<legend id=l {attributes} style='{legend}'>ab</legend>"
        f"{content}</fieldset><div id=n style=height:5px></div>"
    )


@pytest.mark.parametrize(
    ("border", "height", "legend_y", "content_y"),
    [
        (0, 30, 0, 20),
        (4, 30, 0, 20),
        (20, 30, 0, 20),
        (30, 40, 5, 30),
        (50, 60, 15, 50),
    ],
)
def test_a_legend_is_centred_on_the_top_border(border, height, legend_y, content_y):
    found = fieldset(f"border-top:{border}px solid")
    assert found["f"] == (0, 0, 400, height)
    assert found["l"] == (0, legend_y, 30, 20)
    assert found["c"] == (0, content_y, 400, 10)
    assert found["n"] == (0, height, 400, 5)


@pytest.mark.parametrize(
    ("border", "margins", "legend_y", "content_y"),
    [
        (4, "margin-top:6px", 0, 20),
        (4, "margin-bottom:6px", 0, 26),
        (40, "margin-top:6px", 10, 40),
        (4, "margin-top:6px;margin-bottom:2px", 0, 22),
        (4, "margin-bottom:-6px", 0, 14),
    ],
)
def test_only_the_bottom_margin_of_a_legend_counts(
    border, margins, legend_y, content_y
):
    found = fieldset(f"border-top:{border}px solid", L + margins)
    assert found["l"][1] == legend_y
    assert found["c"][1] == content_y


def test_padding_is_around_the_content_and_beside_the_legend():
    found = fieldset()
    assert found["f"] == (0, 0, 400, 54)
    assert found["l"] == (34, 0, 30, 20)
    assert found["c"] == (34, 30, 332, 10)


@pytest.mark.parametrize(
    ("style", "height"),
    [
        ("height:200px", 208),
        ("height:200px;box-sizing:border-box", 200),
        ("height:5px", 24),
        ("height:5px;box-sizing:border-box", 24),
        ("min-height:100px", 108),
        ("min-height:100px;box-sizing:border-box", 100),
        ("max-height:12px", 24),
    ],
)
def test_the_legend_comes_off_the_height(style, height):
    found = fieldset("border:4px solid;" + style)
    assert found["f"][3] == height
    assert found["c"][1] == 20


def test_percentages_inside_are_of_what_is_left_of_the_height():
    found = fieldset(F + "height:100px", content="<div id=c style=height:50%></div>")
    assert found["f"][3] == 128
    assert found["c"][3] == 42


def test_percentage_padding_is_of_the_containing_block():
    found = fieldset("border:4px solid;padding:10%", "width:50%;height:20px")
    assert found["l"] == (44, 0, 156, 20)
    assert found["c"] == (44, 60, 312, 10)
    assert found["f"][3] == 114


@pytest.mark.parametrize(
    ("attributes", "legend", "x"),
    [
        ("align=left", "", 34),
        ("align=center", "", 185),
        ("align=right", "", 336),
        ("align=justify", "", 34),
        ("align=center", "margin:0 7px 0 3px", 188),
        ("align=right", "margin:0 7px 0 3px", 332),
        ("", "justify-self:center", 34),
        ("", "justify-self:right", 34),
        ("", "text-align:center", 185),
        ("", "text-align:right", 336),
        ("align=center", "text-align:right", 336),
        ("", "margin-left:auto", 336),
        ("", "margin-right:auto", 34),
        ("", "margin:0 auto", 185),
        ("", "margin-left:5px", 39),
    ],
)
def test_where_a_legend_is_in_the_line(attributes, legend, x):
    found = fieldset(legend=L + legend, attributes=attributes)
    assert found["l"][0] == x


@pytest.mark.parametrize("align", ["center", "right"])
def test_a_legend_inherits_text_align(align):
    x = {"center": 185, "right": 336}[align]
    assert fieldset(F + f"text-align:{align}")["l"][0] == x


def test_a_legend_from_right_to_left():
    assert fieldset(F + "direction:rtl")["l"][0] == 336
    assert fieldset(F + "direction:rtl", attributes="align=left")["l"][0] == 34


def test_a_legend_shrinks_to_fit():
    found = fieldset(legend="height:20px")
    assert found["l"][2] == 16


def test_a_relative_legend_moves():
    found = fieldset(legend=L + "position:relative;top:7px;left:3px")
    assert found["l"] == (37, 7, 30, 20)
    assert found["c"][1] == 30


@pytest.mark.parametrize("display", ["inline", "flex", "grid", "table", "list-item"])
def test_a_legend_is_blockified(display):
    found = fieldset(legend=L + f"display:{display}")
    assert found["l"] == (34, 0, 30, 20)
    assert found["f"][3] == 54


def test_a_legend_wider_than_the_fieldset_widens_it():
    found = fieldset(legend="width:600px;height:20px")
    assert found["f"][2] == 668
    assert found["l"] == (34, 0, 600, 20)
    assert found["c"][2] == 600


def test_min_inline_size_can_be_turned_off():
    found = fieldset(F + "width:10px", "width:90px;height:20px")
    assert found["f"][2] == 158
    found = fieldset(F + "width:10px;min-inline-size:0", "width:90px;height:20px")
    assert found["f"][2] == 78


@pytest.mark.parametrize(
    "legend", ["<legend id=l></legend>", "<legend id=l><!-- --></legend>"]
)
def test_an_empty_legend(legend):
    found = rects(f"<fieldset id=f style='border:4px solid;padding:10px'>{legend}{C}")
    assert found["f"] == (0, 0, 400, 38)
    assert found["l"] == (14, 2, 0, 0)


def test_an_empty_fieldset():
    assert rects("<fieldset id=f style='border:4px solid;padding:10px'>")["f"] == (
        0,
        0,
        400,
        28,
    )


@pytest.mark.parametrize(
    "legend",
    ["float:left;width:100%;height:20px", "position:absolute;height:20px", ""],
)
def test_a_floated_or_positioned_legend_is_an_ordinary_box(legend):
    if not legend:
        html = "<fieldset id=f style='border:4px solid'><legend style=display:none>"
        assert rects(html + "a</legend><div id=c></div>")["c"][1] == 4
        return
    found = fieldset(legend=legend)
    assert found["l"][1] == 14
    assert found["c"][1] == 14


def test_bootstrap_floated_legend():
    found = fieldset(legend="float:left;width:100%;height:20px")
    assert found["f"] == (0, 0, 400, 48)
    assert found["l"] == (34, 14, 332, 20)


def test_the_first_suitable_legend_is_the_rendered_one():
    found = fieldset(before="<legend id=x style='float:right;width:20px'></legend>")
    assert found["l"] == (34, 0, 30, 20)
    assert found["x"][1] == 30
    found = fieldset(content="<legend id=x style=height:20px></legend>" + C)
    assert found["x"] == (34, 30, 332, 20)
    found = fieldset(before="<div id=x style=height:10px></div>text")
    assert found["l"] == (34, 0, 30, 20)
    assert found["x"] == (34, 30, 332, 10)


def test_a_legend_with_display_contents_is_not_rendered():
    found = fieldset(legend="display:contents")
    assert "l" not in found


def test_pseudo_elements_go_into_the_content_box():
    html = (
        "<style>fieldset::before{content:'';display:block;height:7px}"
        "fieldset::after{content:'';display:block;height:9px}</style>"
    )
    found = rects(html + f"<fieldset id=f style='{F}'><legend style='{L}'></legend>{C}")
    assert found["c"][1] == 37
    assert found["f"][3] == 70


def test_nested_fieldsets():
    inner = "<fieldset id=c style='border:4px solid;padding:10px'>"
    inner += "<legend id=x style='width:40px;height:20px'></legend></fieldset>"
    found = fieldset(content=inner)
    assert found["c"] == (34, 30, 332, 44)
    assert found["x"] == (48, 30, 40, 20)
    assert found["f"][3] == 88


def test_content_margins_stay_inside():
    found = fieldset(content="<div id=c style='margin:30px 0'></div>")
    assert found["c"][1] == 60
    assert found["f"][3] == 114


W = "width:90px;height:20px"
P = "border:4px solid;padding:10px;"
I = "<div id=c style=width:50px></div>"


@pytest.mark.parametrize("display", ["inline", "inline-block"])
def test_an_inline_fieldset(display):
    found = fieldset(P + f"display:{display}", W, I)
    assert found["f"][2:] == (118, 54)


@pytest.mark.parametrize(
    "style", ["float:left", "position:absolute;top:50px;left:7px", "display:table"]
)
def test_a_floated_positioned_or_table_fieldset(style):
    found = fieldset(P + style, W, I)
    assert found["f"][3] == 54
    assert found["l"][2:] == (90, 20)
    assert found["f"][2] == (400 if "table" in style else 118)


@pytest.mark.parametrize(
    "parent",
    [
        "display:flex;width:300px",
        "display:grid;grid-template-columns:50px 1fr;width:300px",
    ],
)
def test_a_fieldset_as_a_flex_or_grid_item(parent):
    html = (
        f"<div style='{parent}'><fieldset id=f style='{P}'>"
        f"<legend style='{W}'></legend>{I}</fieldset>"
        "<div style=width:400px></div></div>"
    )
    assert rects(html)["f"] == (0, 0, 118, 54)


def test_a_stretched_fieldset_has_a_definite_height():
    html = (
        f"<div style=display:flex;flex-direction:column;height:100px>"
        f"<fieldset id=f style='{P}flex:1'><legend style='{W}'></legend>"
        "<div id=c style=height:100%></div></fieldset></div>"
    )
    found = rects(html)
    assert found["f"] == (0, 0, 400, 100)
    assert found["c"] == (14, 30, 372, 56)


def test_a_fieldset_in_a_table_cell():
    html = (
        f"<table style=border-spacing:0><tr><td><fieldset id=f style='{P}'>"
        f"<legend style='{W}'></legend>{I}</fieldset></table>"
    )
    assert rects(html)["f"] == (0, 0, 118, 54)


TWO = "<div id=c style=width:50px></div><div id=d style=width:50px></div>"


@pytest.mark.parametrize(
    ("style", "second_x"),
    [
        ("display:flex;gap:5px", 69),
        ("display:inline-flex;gap:5px", 69),
        ("display:grid;grid-template-columns:1fr 2fr", 138),
        ("display:inline-grid;grid-template-columns:60px 60px", 74),
    ],
)
def test_flex_and_grid_apply_to_the_content(style, second_x):
    found = fieldset(P + style, W, TWO)
    assert found["l"] == (14, 0, 90, 20)
    assert found["c"][:2] == (14, 30)
    assert found["d"][:2] == (second_x, 30)


def test_flex_alignment_in_a_fixed_height():
    style = P + "display:flex;flex-direction:column;align-items:center;"
    found = fieldset(style + "height:100px;justify-content:flex-end", W, I)
    assert found["c"][:2] == (175, 104)
    assert found["f"][3] == 128


def test_overflow_applies_to_the_content():
    found = fieldset(
        P + "overflow:hidden;height:60px", W, "<div id=c style=height:200px></div>"
    )
    assert found["f"][3] == 88
    box = layout("<fieldset style=overflow:hidden><legend>a</legend>b</fieldset>")
    outer = box.children[0].children[0]
    assert outer.overflow_clip == 0
    assert outer.children[1].overflow_clip == 3


def test_positioned_descendants_use_the_padding_box_below_the_legend():
    content = "<div id=c style='position:absolute;top:0;left:0;width:10px'></div>"
    found = fieldset(P + "position:relative", W, content)
    assert found["c"][:2] == (4, 20)
    content = (
        "<div id=c style='position:absolute;bottom:0;right:0;width:50%;"
        "height:50%'></div>"
    )
    found = fieldset(P + "position:relative;height:100px", W, content)
    assert found["c"] == (200, 72, 196, 52)


def test_the_baseline_is_that_of_the_content():
    def line(box: BlockBox):
        while not box.lines:
            box = box.children[0]
        return box.lines[0].rect.y + box.lines[0].baseline

    page = layout(
        "<div style=display:flex;align-items:baseline><div>x</div>"
        f"<fieldset style='{P}'><legend style='{W}'>q</legend><div>y</div>"
        "</fieldset></div>"
    )
    flex = page.children[0].children[0]
    text, fields = flex.children
    assert line(text) == line(fields.children[1])


# Painting

RED = (255, 0, 0, 255)


def pixels(html: str, height: int = 80):
    page = renderer.Page(dom.parse(BASE + "<body style=background:#fff>" + html))
    backend = RasterBackend(400, height)
    page.paint(backend)
    data = backend.to_image().rgba

    def at(x: int, y: int) -> tuple[int, ...]:
        start = (y * 400 + x) * 4
        return tuple(data[start : start + 4])

    return at


def red_pixels(at, x0: int, x1: int, y0: int, y1: int) -> int:
    return sum(at(x, y) == RED for x in range(x0, x1) for y in range(y0, y1))


STYLE = "border:4px solid #f00;width:92px;background:#0f0;height:30px"


@pytest.mark.parametrize(
    ("top", "offset", "bottom"),
    [(0, 10, 10), (4, 8, 12), (8, 6, 14), (30, 0, 30)],
)
def test_the_border_is_not_painted_behind_the_legend(top, offset, bottom):
    at = pixels(
        f"<fieldset style='{STYLE};border-top-width:{top}px'>"
        "<legend style='width:30px;height:20px;margin-left:30px'></legend>"
    )
    green = (0, 255, 0, 255)
    # The legend is from x=34 to 64. Nothing red is behind it.
    assert red_pixels(at, 34, 64, 0, max(bottom, 20)) == 0
    if top:
        assert red_pixels(at, 4, 34, offset, offset + top) == 30 * top
        assert red_pixels(at, 64, 96, offset, offset + top) == 32 * top
        assert at(40, bottom - 1) == green
    # The background starts with the border, under the legend too.
    assert at(10, offset + top) == green
    if offset:
        assert at(10, offset - 1) == (255, 255, 255, 255)
        assert at(40, offset - 1) == (255, 255, 255, 255)


def test_side_borders_under_a_wide_legend():
    at = pixels(
        "<fieldset style='border:4px solid #f00;width:40px;min-width:0'>"
        "<legend style='width:100px;height:20px'></legend>"
    )
    # Only the corner left of the legend is still painted.
    assert red_pixels(at, 0, 48, 0, 12) == 4 * 4
    assert at(1, 14) == RED


def test_the_legend_is_painted_after_the_border():
    html = (
        f"<fieldset style='{STYLE}'><legend style='width:30px;height:20px;"
        "background:#00f'></legend>"
    )
    at = pixels(html)
    assert at(10, 9) == (0, 0, 255, 255)


def test_border_zero_paints_no_border():
    at = pixels("<fieldset style='background:#0f0'><legend>a</legend>b</fieldset>")
    assert red_pixels(at, 0, 400, 0, 40) == 0


def test_hidden_fieldset_paints_nothing():
    at = pixels(
        f"<fieldset style='{STYLE};visibility:hidden'><legend>a</legend></fieldset>"
    )
    assert red_pixels(at, 0, 100, 0, 40) == 0


def test_the_content_box_does_not_repeat_what_the_fieldset_does():
    page = layout(
        "<fieldset style='filter:blur(1px);isolation:isolate;opacity:.5;"
        "text-decoration:underline;background:red'><legend>a</legend>b</fieldset>"
    )
    fields = page.children[0].children[0]
    content = fields.children[1]
    assert content.style["filter"] == "none"
    assert content.style["isolation"] == "auto"
    assert content.style["opacity"] == 1.0
    assert content.style["text-decoration-line"] == "none"
    assert content.style["background-color"].alpha == 0.0


# Text mode


def grid(html: str, columns: int = 40, **options) -> list[str]:
    page = renderer.Page(dom.parse("<!DOCTYPE html><body>" + html))
    text = TextBackend(columns=columns, **options).render(page).to_string()
    return [line.strip() for line in text.split("\n") if line.strip()]


@pytest.mark.parametrize("ascii_only", [True, False])
def test_text_mode_keeps_the_legend_on_its_own_row(ascii_only):
    html = "<p>before<fieldset><legend>Title</legend>body</fieldset>after"
    assert grid(html, ascii=ascii_only) == ["before", "Title", "body", "after"]


def test_text_mode_puts_the_legend_first():
    html = "<fieldset>body<legend>Title</legend></fieldset>"
    assert grid(html) == ["Title", "body"]


def test_text_mode_gives_the_border_and_the_legend_their_own_rows():
    html = (
        "<fieldset id=f style='border:16px solid'><legend id=l>T</legend>"
        "<div id=c>b</div></fieldset>"
    )
    page = renderer.Page(dom.parse("<!DOCTYPE html><body style=margin:0>" + html))
    root = page.layout(width=320.0, measurer=CellMeasurer())
    fields = root.children[0].children[0]
    legend, content = fields.children
    assert legend.border_box.y - fields.border_box.y == 16.0
    assert content.children[0].border_box.y >= legend.border_box.bottom


# Hostile input


@pytest.mark.slow
def test_deeply_nested_fieldsets():
    html = "<fieldset><legend>a</legend>" * 2000
    start = time.perf_counter()
    page = renderer.Page(dom.parse(html))
    page.display_list(width=800.0)
    TextBackend(columns=40).render(page).to_string()
    assert time.perf_counter() - start < 30


def test_huge_values():
    html = (
        "<fieldset style=border-width:1e9px;height:1e308px>"
        "<legend style='margin:1e9px;width:1e308px'>x</legend>y</fieldset>"
        "<fieldset style=margin:-1e9px;padding:1e9px><legend align=right></legend>"
    )
    renderer.Page(dom.parse(html)).display_list(width=800.0)
    grid(html)
