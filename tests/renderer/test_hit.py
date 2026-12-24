"""Hit testing, element rectangles, find in page and overlays."""

import base64

from fastenough import dom
from fastenough.dom import forms
from fastenough.renderer import (
    CellMeasurer,
    DisplayList,
    Page,
    RasterBackend,
    TextBackend,
    encode_png,
    overlay_commands,
    reverse_cells,
)


def page(html, width=400):
    return Page(
        dom.parse(f"<!DOCTYPE html><style>body{{margin:0}}</style>{html}"), width
    )


def q(p, selector):
    element = p.document.query_selector(selector)
    assert element is not None
    return element


def center(p, selector):
    rect = p.hit_index().rects_of(q(p, selector))[0]
    return rect.x + rect.width / 2, rect.y + rect.height / 2


def hit_id(p, x, y):
    result = p.hit_test(x, y)
    return None if result is None else result.element.get_attribute("id")


def box(identifier, style):
    return f'<div id={identifier} style="{style}"></div>'


def test_block_and_canvas():
    p = page(box("a", "width:50px;height:50px"))
    assert hit_id(p, 10, 10) == "a"
    assert p.hit_test(200, 300) is None


def test_painting_order_positioned_and_z_index():
    p = page(
        box("a", "position:absolute;top:0;left:0;width:50px;height:50px;z-index:2")
        + box("b", "position:absolute;top:0;left:0;width:50px;height:50px;z-index:1")
        + box("c", "width:50px;height:50px")
    )
    assert hit_id(p, 10, 10) == "a"


def test_float_and_later_positioned_wins():
    p = page(
        box("f", "float:left;width:40px;height:40px")
        + box("r", "position:relative;left:0;top:0;width:40px;height:40px")
    )
    assert hit_id(p, 10, 10) == "r"


def test_negative_z_index_is_below_in_flow():
    p = page(
        box("n", "position:absolute;z-index:-1;top:0;left:0;width:50px;height:50px")
        + box("s", "width:50px;height:20px;background:red")
    )
    assert hit_id(p, 10, 10) == "s"
    assert hit_id(p, 10, 40) == "n"


def test_pointer_events_none_visibility_and_opacity():
    over = "position:absolute;top:0;left:0;width:50px;height:50px;"
    p = page(
        box("u", "width:50px;height:50px")
        + box("n", over + "pointer-events:none")
        + box("h", over + "visibility:hidden")
    )
    assert hit_id(p, 10, 10) == "u"
    p = page(box("u", "width:50px;height:50px") + box("o", over + "opacity:0"))
    assert hit_id(p, 10, 10) == "o"


def test_overflow_clip_and_transform():
    p = page(
        '<div id=c style="width:20px;height:20px;overflow:hidden">'
        + box("i", "width:100px;height:100px")
        + "</div>"
    )
    assert hit_id(p, 10, 10) == "i"
    assert hit_id(p, 50, 10) is None
    p = page(box("t", "width:20px;height:20px;transform:translate(100px, 50px)"))
    assert hit_id(p, 110, 60) == "t"
    assert hit_id(p, 10, 10) is None


def test_text_offset_and_link():
    p = page("<p id=p>ab  <a id=a href=x>cd <b id=b>ef</b></a> gh</p>")
    index = p.hit_index()
    rect = index.rects_of(q(p, "#b"))[0]
    result = p.hit_test(rect.x + 1, rect.y + rect.height / 2)
    assert result.element is q(p, "#b")
    assert result.text.data == "ef"
    assert result.offset == 0
    assert result.link is q(p, "#a")
    first = p.hit_test(1, center(p, "#p")[1])
    assert (first.text.data, first.offset, first.link) == ("ab  ", 0, None)


def test_link_image_and_inline_rects():
    pixels = encode_png(1, 1, bytes((255, 0, 0, 255)))
    src = "data:image/png;base64," + base64.b64encode(pixels).decode()
    p = page(f'<a id=a href=x><img id=i src="{src}" width=20 height=20></a>')
    result = p.hit_test(5, 5)
    assert result.element is q(p, "#i")
    assert result.link is q(p, "#a")
    wrapped = page("<p><a id=a href=x>" + "word " * 20 + "</a></p>", width=100)
    assert len(wrapped.hit_index().rects_of(q(wrapped, "#a"))) > 1


def test_display_contents_rects_cover_content():
    p = page("<div id=d style='display:contents'><p>x</p></div>")
    assert p.hit_index().rects_of(q(p, "#d"))


def test_text_mode_cell():
    p = page("<p style='margin:0'><a href=x id=a>link</a> text</p>")
    result = p.hit_test_cell(1, 0, columns=40)
    assert result.link is q(p, "#a")
    assert p.hit_test_cell(5, 0, columns=40).link is None


def test_find_across_inline_boxes_and_lines():
    p = page("<p>Hello <b>Wor</b>ld, hello\n  world</p><p style=display:none>hello</p>")
    index = p.hit_index()
    assert len(index.find("HELLO WORLD")) == 2
    assert len(index.find("o wor")) == 2
    assert index.find("nothing") == []
    assert index.find("   ") == []
    wrapped = page("<p>" + "alpha beta " * 5 + "</p>", width=80)
    matches = wrapped.hit_index().find("beta alpha")
    assert len(matches) == 4
    assert any(len(m.rects) > 1 for m in matches)


def test_find_skips_hidden_and_generated_text():
    p = page(
        "<style>p::before{content:'ghost '}</style>"
        "<p>a<span style=visibility:hidden>secret</span></p>"
    )
    index = p.hit_index()
    assert index.find("secret") == []
    assert index.find("ghost") == []


def test_overlays_raster_and_cells():
    p = page("<p style='margin:0'><a href=x id=a>link</a></p>", width=100)
    index = p.hit_index()
    rects = index.rects_of(q(p, "#a"))
    matches = [r for m in index.find("link") for r in m.rects]
    backend = RasterBackend(100, 40)
    commands = list(p.display_list(100)) + overlay_commands(rects, matches, matches)
    backend.draw(DisplayList(commands))
    image = backend.to_image()
    assert len(set(image.rgba)) > 1
    assert len(p.display_list(100)) < len(commands)  # the cached list is untouched

    measurer = CellMeasurer()
    grid = TextBackend(columns=20).render(p)
    cells = p.hit_index(160, measurer=measurer).rects_of(q(p, "#a"))
    reverse_cells(grid, cells)
    assert [c.reverse for c in grid.rows[0][:6]] == [True] * 4 + [False, False]
    assert "\x1b[4;7m" in grid.to_ansi("none")


def test_inline_block_beside_a_float_is_searched_once():
    p = page(
        "<p><span><b style=float:left>x</b>"
        "<i style=display:inline-block>word</i></span></p>"
    )
    assert len(p.hit_index().find("word")) == 1


def test_offsets_survive_changed_and_dropped_characters():
    p = page("<p id=p style='text-transform:uppercase'>aß\xadb  cd</p>")
    index = p.hit_index()
    match = index.find("cd")[0]
    rect = match.rects[0]
    result = p.hit_test(rect.x + 1, rect.y + rect.height / 2)
    assert result.text.data[result.offset :] == "cd"


def test_live_control_state_is_drawn():
    p = page(
        "<input id=t><textarea id=a>old</textarea><input type=number id=n>"
        "<input type=password id=w>"
    )
    forms.set_value(q(p, "#t"), "typed")
    forms.set_value(q(p, "#a"), "area")
    forms.set_user_value(q(p, "#n"), "1.")
    forms.set_value(q(p, "#w"), "ab")
    text = TextBackend(columns=80).render(p).to_string()
    for shown in ("typed", "area", "1.", "**"):
        assert shown in text
    assert "old" not in text
    assert forms.value(q(p, "#n")) == ""


def test_to_ansi_numbers_the_links_as_to_string_does():
    page = Page(dom.parse("<p><a href=a>one</a> <a href=b>two</a>"))
    grid = TextBackend(20).render(page)
    assert "one[1] two[2]" in grid.to_string(references=True)
    ansi = grid.to_ansi("none", references=True)
    assert "[1]" in ansi
    assert ansi.endswith("References\n\n1. a\n2. b")
    # The grid itself is left as it was.
    assert "[1]" not in grid.to_ansi("none")
