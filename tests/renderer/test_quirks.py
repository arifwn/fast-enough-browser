"""Quirks mode layout, the root's percentage height and ``opacity: 0``.

The positions were measured in Chrome 158.
"""

from __future__ import annotations

import pytest

from fastenough import dom, renderer


def _boxes(html: str, width: float = 800.0, height: float = 600.0):
    page = renderer.Page(dom.parse(html), viewport_width=width, viewport_height=height)
    found = {}
    stack = [page.layout()]
    while stack:
        box = stack.pop()
        read = getattr(box.element, "get_attribute", None)
        if read is not None and read("id"):
            found.setdefault(read("id"), box.border_box)
        stack.extend(reversed(box.children))
    return found


_FULL = "<!DOCTYPE html><style>html, body { height: 100%; margin: 0 }</style>"


@pytest.mark.parametrize(
    ("body", "y", "height"),
    [
        ("<div id=t style='height:50%'></div>", 0.0, 300.0),
        ("<div id=t style='height:calc(100% - 560px)'></div>", 0.0, 40.0),
        ("<div id=t style='float:left;width:1px;height:50%'></div>", 0.0, 300.0),
        (
            (
                "<style>body { display:flex; flex-direction:column }</style>"
                "<div style='flex:1'></div><div id=t style='height:20px'></div>"
            ),
            580.0,
            20.0,
        ),
        ("<div id=t style='position:absolute;width:1px;height:50%'></div>", 0.0, 300.0),
    ],
)
def test_percentages_below_the_root_resolve(body, y, height):
    box = _boxes(_FULL + body)["t"]
    assert (box.y, box.height) == (y, height)


@pytest.mark.parametrize(
    ("css", "height"),
    [("min-height:100%", 600.0), ("height:50%", 300.0), ("max-height:0%", 0.0)],
)
def test_root_percentage_height(css, height):
    page = f"<!DOCTYPE html><style>html {{ {css} }}</style><html id=t><body>x"
    assert _boxes(page)["t"].height == height


def test_full_height_adds_no_blank_lines_in_text_mode():
    plain = renderer.Page(dom.parse("<!DOCTYPE html><p>hi"))
    full = renderer.Page(dom.parse(_FULL + "<p>hi"))
    text = renderer.TextBackend(columns=20)
    assert text.render(full).to_string().strip() == "hi"
    assert text.render(plain).to_string().count("\n") <= 1


def test_quirks_html_and_body_fill_the_viewport():
    found = _boxes("<html id=h><body id=b>short")
    assert found["h"].height == 600.0
    assert (found["b"].y, found["b"].height) == (8.0, 584.0)


@pytest.mark.parametrize(
    ("page", "height"),
    [
        # The percentage looks past the auto-height parent to the body.
        ("<div><div id=t style='height:50%'></div></div>", 292.0),
        ("<div id=t style='height:100%'></div>", 584.0),
    ],
)
def test_quirks_percentage_height(page, height):
    assert _boxes(page)["t"].height == height
    standard = _boxes("<!DOCTYPE html>" + page)
    assert "t" not in standard or standard["t"].height == 0.0


_HIDDEN_CONTENT = (
    "<p style='background:red;border:1px solid;visibility:visible'>para"
    " <a href=x>link</a></p><ul><li>item</ul><hr><input value=abc><button>go</button>"
    "<table border=1 style='border-collapse:collapse'><caption>cap</caption>"
    "<tr><td>cell</table><table border=1><tr><td>cell</table>"
    "<span style='text-decoration:underline'>a<div>block</div>b</span>"
    "<div style='position:absolute'>abs</div><div style='float:left'>fl</div>"
)


@pytest.mark.parametrize(
    "page",
    [
        f"<style>.t {{ opacity: 0 }}</style><div class=t>{_HIDDEN_CONTENT}</div>",
        f"<style>html {{ opacity: 0; background: blue }}</style>{_HIDDEN_CONTENT}",
        (
            "<style>p::before { content: 'b'; opacity: 0 }"
            " p::after { content: 'a'; opacity: 0 }</style><p></p>"
        ),
        "<style>i { opacity: 0 } i::before { content: 'b' }</style><i>x</i>",
    ],
)
def test_opacity_zero_paints_nothing(page):
    document = renderer.Page(dom.parse("<!DOCTYPE html>" + page))
    assert renderer.TextBackend(columns=30).render(document).to_string() == ""
    assert not list(document.display_list(width=400))


def test_opacity_zero_keeps_layout_and_the_body_canvas_background():
    page = "<!DOCTYPE html><style>body {{ {} }}</style><p id=t>x</p>"
    clear = _boxes(page.format("background: red"))
    hidden = _boxes(page.format("background: red; opacity: 0"))
    assert clear["t"] == hidden["t"]
    document = renderer.Page(dom.parse(page.format("background: red; opacity: 0")))
    assert len(list(document.display_list(width=400))) == 1


def test_visibility_hidden_text_is_blank_in_text_mode():
    page = renderer.Page(
        dom.parse("<p style='visibility:hidden'>no <b>no</b></p><p>yes")
    )
    text = renderer.TextBackend(columns=20).render(page).to_string()
    assert text.split() == ["yes"]


@pytest.mark.parametrize(
    ("page", "x"),
    [
        ("<center><table width=300><tr><td><div id=t></div></table></center>", 253.0),
        ("<div align=right><table width=300><tr><td><div id=t></table></div>", 495.0),
        ("<center><div style=display:flex><div style=width:300px><div id=t>", 108.0),
        ("<center><div style=display:grid><div><div id=t>", 350.0),
        ("<table width=300><tr><td align=right style=padding:0><div id=t>", 206.0),
        ("<table width=300><caption><div id=t></div></caption></table>", 108.0),
    ],
)
def test_block_alignment(page, x):
    head = "<!DOCTYPE html><style>#t { width: 100px; height: 1px }</style>"
    assert _boxes(head + page)["t"].x == x


@pytest.mark.parametrize(
    ("css", "body", "half"),
    [
        # body's margins are 8px; the half is a height: 50% child of body.
        ("", (8.0, 584.0), 292.0),
        ("body { min-height: 100% }", (8.0, 600.0), 300.0),
        ("body { max-height: 100px }", (8.0, 100.0), 50.0),
        ("body { max-height: 100px; min-height: 50% }", (8.0, 300.0), 150.0),
    ],
)
def test_quirks_body_fill_follows_min_and_max_height(css, body, half) -> None:
    boxes = _boxes(
        f"<style>{css}</style><body id=b><div id=h style='height: 50%'></div>"
    )
    assert (boxes["b"].y, boxes["b"].height) == body
    assert boxes["h"].height == half


@pytest.mark.parametrize("extra", ["", "<div style='float: left'></div>"])
def test_quirks_body_fill_counts_collapsed_margins(extra) -> None:
    """Margins that collapse with those of body come off its height, so the
    page is exactly as high as the viewport."""
    boxes = _boxes(
        "<html id=r><body id=b>"
        f"<div style='margin: 40px 0 30px; height: 10px'></div>{extra}"
    )
    assert (boxes["b"].y, boxes["b"].height) == (40.0, 530.0)
    assert boxes["r"].height == 600.0


# The margin collapsing quirks. A default margin from the user-agent sheet is
# "quirky" and does not count at the start of body or a cell, or at the end of a
# cell. ``x`` is a block of 10 by 10 pixels.
_MARGINS = (
    "<style>body { margin: 0 } table { border-spacing: 0 }"
    " td { padding: 0; vertical-align: top }"
    " i { display: block; width: 10px; height: 10px }</style><body>"
)
_X = "<i id=x></i>"
# A float anywhere on the page takes the other margin collapsing code path.
_EXTRA = ["", "<b style='float: right; width: 1px; height: 1px'></b>"]


@pytest.mark.parametrize("extra", _EXTRA, ids=["no-float", "float"])
@pytest.mark.parametrize(
    ("body", "y"),
    [
        (f"<center><h1>{_X}</h1></center>", 0),
        # Through blank siblings and through parents.
        (f"<div></div><p>{_X}", 0),
        (f"<p></p><p>{_X}", 0),
        (f"<div><div><p>{_X}", 0),
        (f"<blockquote><ul><li><p>{_X}", 0),
        # An author margin is never quirky, even with the same value.
        (f"<style>p {{ margin: 1em 0 }}</style><p>{_X}", 16),
        (f"<p style='margin-top: 16px'>{_X}", 16),
        (f"<div style='margin-top: 5px'><p>{_X}", 5),
        (f"<div style='margin-top: -5px'><p>{_X}", -5),
        # revert rolls back to the user-agent margin.
        (f"<p style='margin-top: revert'>{_X}", 0),
        # A padding or border separates a div from its contents.
        (f"<div style='padding-top: 1px'><p>{_X}", 17),
        (f"<div style='border-top: 1px solid'><p>{_X}", 17),
        # body is a quirky container even with one (Chrome 158).
        (f"<style>body {{ padding-top: 1px }}</style><p>{_X}", 1),
        (f"<style>body {{ border-top: 1px solid }}</style><div></div><p>{_X}", 1),
        (f"<style>body {{ display: flow-root }}</style><p>{_X}", 0),
        # The margin stays inside a block formatting context, a float or a flex
        # item.
        (f"<div style='overflow: hidden'><p>{_X}", 16),
        (f"<p style='float: left'>{_X}", 16),
        (f"<style>body {{ display: flex }}</style><p>{_X}", 16),
        (f"<div style='position: absolute'><p>{_X}", 16),
        # The quirky margin of a block that is its own context still collapses.
        (f"<ul style='overflow: hidden'><li>{_X}", 0),
        # An element before it that is not blank keeps the margin.
        (f"<div style='height: 1px'></div><p>{_X}", 17),
        # body's own margin is not a default margin.
        (f"<style>body {{ margin: 8px }}</style><p>{_X}", 8),
        # In a cell, whatever its padding.
        (f"<table><tr><td><div><p>{_X}", 0),
        (f"<table><tr><td><div></div><p>{_X}", 0),
        (f"<table><tr><td style='padding: 5px'><p>{_X}", 5),
        (f"<table><tr><th style='text-align: left'><p>{_X}", 1),
        (f"<div style='display: table-cell'><p>{_X}", 0),
        # Both margins of an empty block with a quirky start margin are quirky.
        (f"<h1></h1>{_X}", 0),
        (f"<h1 style='margin-bottom: 30px'></h1>{_X}", 0),
        (f"<p style='margin-bottom: -5px'></p>{_X}", 0),
        # A list in a list has no margin of its own to drop.
        (f"<ol><dl style='margin-bottom: -5px'></dl></ol>{_X}", -5),
        # In the middle of a page quirky margins count.
        (f"<i></i><h1></h1>{_X}", pytest.approx(31.44)),
        (f"<i></i><p>{_X}", 26),
    ],
)
def test_quirky_margins_at_the_start(body, y, extra) -> None:
    assert _boxes(_MARGINS + body + extra)["x"].y == y


@pytest.mark.parametrize("extra", _EXTRA, ids=["no-float", "float"])
@pytest.mark.parametrize(
    ("cell", "height"),
    [
        # Only p, pre, listing, plaintext and xmp have a quirky end margin.
        ("<p><i></i></p>", 10),
        ("<i></i><pre><i></i></pre>", 36),
        ("<i></i><listing><i></i></listing>", 36),
        ("<div><p><i></i></p></div>", 10),
        ("<p><i></i></p><div></div>", 10),
        ("<i></i><h1></h1>", 10),
        ("<i></i><ul></ul>", 10),
        ("<i></i><h1><i></i></h1>", pytest.approx(62.88)),
        ("<i></i><blockquote><i></i></blockquote>", 52),
        # An author margin stays, negative ones of empty blocks too.
        ("<div style='margin-bottom: 5px'><p><i></i></p></div>", 15),
        ("<i></i><h1 style='margin-bottom: -5px'></h1>", 5),
    ],
)
def test_quirky_margins_at_the_end_of_a_cell(cell, height, extra) -> None:
    page = f"{_MARGINS}<table id=t><tr><td>{cell}</td></tr></table>{extra}"
    assert _boxes(page)["t"].height == height


def test_end_margins_of_body_count() -> None:
    boxes = _boxes("<style>body { margin: 0 }</style><body id=b><p>x</p>")
    assert boxes["b"].height == 584.0


@pytest.mark.parametrize("extra", _EXTRA, ids=["no-float", "float"])
def test_standard_mode_keeps_default_margins(extra) -> None:
    page = f"<!DOCTYPE html>{_MARGINS}<div></div><p>{_X}{extra}"
    assert _boxes(page)["x"].y == 16


def test_quirky_margins_do_not_leak_through_shared_styles() -> None:
    # blockquote and figure match the same user-agent margins.
    page = _MARGINS + "<figure><i id=f></i></figure>"
    assert _boxes(page)["f"].y == 16
    page = (
        _MARGINS + "<table><tr><td><figure><i id=f></i></figure></td></tr></table>"
        "<table><tr><td><blockquote><i id=q></i></blockquote></td></tr></table>"
    )
    boxes = _boxes(page)
    assert (boxes["f"].y, boxes["q"].y - boxes["f"].y) == (16, 26)
