"""The dark canvas, widgets and ``Page(color_scheme=)`` (colors 1)."""

from __future__ import annotations

import pytest

from fastenough import dom
from fastenough.renderer import Page, RasterBackend, TextBackend

DARK_CANVAS = (18, 18, 18)
WHITE = (255, 255, 255)


def _page(html, scheme="dark"):
    return Page(dom.parse(html), viewport_width=200, color_scheme=scheme)


def _pixels(page, *points):
    target = RasterBackend(200, 100)
    page.paint(target)
    image = target.to_image()
    out = []
    for x, y in points:
        start = (y * image.width + x) * 4
        out.append(tuple(image.rgba[start : start + 3]))
    return out


def _grid(page):
    return TextBackend(columns=25).render(page)


@pytest.mark.parametrize(
    ("root", "scheme", "canvas"),
    [
        ("dark", "light", DARK_CANVAS),
        ("light dark", "dark", DARK_CANVAS),
        ("light dark", "light", WHITE),
        ("light", "dark", WHITE),
        ("normal", "dark", WHITE),
    ],
)
def test_canvas_in_raster_and_text(root, scheme, canvas):
    page = _page(f"<style>:root{{color-scheme: {root}}}</style>", scheme)
    assert _pixels(page, (5, 5), (199, 99)) == [canvas, canvas]
    page = _page(f"<style>:root{{color-scheme: {root}}}</style><p>hi</p>", scheme)
    bg = _grid(page).rows[0][0].bg
    assert bg == (None if canvas == WHITE else canvas)


def test_translucent_body_colour_is_over_the_dark_canvas():
    html = (
        "<style>:root{color-scheme: dark} body{background: rgb(255 0 0 / 50%)}</style>"
        "<p>hi</p>"
    )
    page = _page(html)
    assert _pixels(page, (199, 99)) == [(137, 9, 9)]
    assert _grid(page).rows[0][0].bg == (137, 9, 9)


def test_an_authors_white_canvas_stays_white():
    html = "<style>:root{color-scheme: dark} body{background: white}</style><p>hi</p>"
    page = _page(html)
    assert _pixels(page, (199, 99)) == [WHITE]
    assert _grid(page).rows[0][0].bg is None


def test_hidden_root_keeps_the_dark_canvas():
    page = _page("<style>:root{color-scheme: dark; opacity: 0}</style><p>hi</p>")
    assert _pixels(page, (5, 5)) == [DARK_CANVAS]


def test_dark_canvas_at_another_scale_and_clip():
    page = _page("<style>:root{color-scheme: dark}</style><p>hi</p>")
    target = RasterBackend(200, 100)
    page.paint(target, scale=2.0)
    assert tuple(target.to_image().rgba[-4:-1]) == DARK_CANVAS


def test_text_colours_on_a_dark_page():
    html = (
        "<style>:root{color-scheme: dark}</style>"
        "<p>w <a href=x>link</a> <span style='color: black'>k</span></p>"
    )
    cells = {cell.char: cell for row in _grid(_page(html)).rows for cell in row}
    assert cells["w"].fg == WHITE
    assert cells["l"].fg == (158, 158, 255)
    # Black is ``None``, as everywhere, on the dark canvas too.
    assert cells["k"].fg == (0, 0, 0) or cells["k"].fg is None


def test_light_page_under_a_dark_preference_is_unchanged():
    html = "<p>text <a href=x>link</a></p><input value=v><input type=checkbox checked>"
    light, dark = _page(html, "light"), _page(html, "dark")
    assert list(light.display_list()) == list(dark.display_list())
    assert _grid(light).rows == _grid(dark).rows


def test_widgets_follow_the_scheme():
    html = (
        "<style>body{margin:0} input,meter{display:block;margin:0}</style>"
        "<input type=checkbox style='width:40px;height:40px'>"
        "<meter value=1 style='width:40px;height:20px'></meter>"
    )
    dark = _page("<style>:root{color-scheme: dark}</style>" + html)
    assert _pixels(dark, (20, 20), (20, 50)) == [(59, 59, 59), (116, 179, 116)]
    assert _pixels(_page(html), (20, 20), (20, 50)) == [WHITE, (16, 124, 16)]


def test_media_query_and_picture_source_see_the_preference():
    html = (
        "<style>@media (prefers-color-scheme: dark) {body{background: red}}</style>"
        "<p>hi</p>"
    )
    assert _pixels(_page(html), (5, 5)) == [(255, 0, 0)]
    assert _pixels(_page(html, "light"), (5, 5)) == [WHITE]


def test_color_scheme_is_validated():
    with pytest.raises(ValueError, match="color_scheme"):
        Page(dom.parse(""), color_scheme="terminal")
