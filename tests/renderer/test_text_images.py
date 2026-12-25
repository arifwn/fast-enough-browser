"""Images in text mode: SVG images and CSS backgrounds (text images 1)."""

from __future__ import annotations

import time

import pytest

from fastenough import dom, renderer
from fastenough.renderer.terminal import grid_to_terminal

RED = (255, 0, 0)
GREEN = (0, 128, 0)

# Left half red, right half green, twice as wide as high.
HALVES = (
    b'<svg xmlns="http://www.w3.org/2000/svg" width="32" height="16">'
    b'<rect width="16" height="16" fill="red"/>'
    b'<rect x="16" width="16" height="16" fill="green"/></svg>'
)


def _grid(
    html: str, files: dict[str, bytes], columns: int = 20, **options: object
) -> renderer.TextGrid:
    page = renderer.Page(
        dom.parse(f"<!DOCTYPE html><body style='margin:0'>{html}"),
        url="https://ex/",
        loader=lambda url: files.get(url.removeprefix("https://ex/")),
    )
    return renderer.TextBackend(columns, **options).render(page)


def _colors(grid: renderer.TextGrid, row: int, column: int) -> set[tuple | None]:
    """The colours one half-block cell shows."""
    cell = grid.rows[row][column]
    if cell.char == "\u2580":
        return {cell.fg, cell.bg}
    return {cell.bg}


def test_svg_img_is_placed_like_a_raster_image() -> None:
    grid = _grid("<img src=a.svg alt=logo style='display:block'>", {"a.svg": HALVES})
    assert "[logo]" not in grid.to_string()
    [placement] = grid.images
    assert (placement.row, placement.column) == (0, 0)
    assert (placement.rows, placement.columns) == (1, 4)
    assert (placement.image.width, placement.image.height) == (32, 16)
    assert _colors(grid, 0, 0) == {RED}
    assert _colors(grid, 0, 3) == {GREEN}


@pytest.mark.parametrize(
    "html",
    [
        "<img src=a.svg alt=logo>",
        "<picture><source srcset=a.svg><img src=x.png alt=logo></picture>",
        "<p style=\"content: url(a.svg) / 'logo'\"></p>",
        "<style>p::before { content: url(a.svg) / 'logo' }</style><p></p>",
    ],
)
def test_svg_is_drawn_wherever_a_box_holds_one(html: str) -> None:
    grid = _grid(html, {"a.svg": HALVES})
    assert len(grid.images) == 1
    assert "[logo]" not in grid.to_string()
    off = _grid(html, {"a.svg": HALVES}, images="alt")
    assert off.images == []
    assert "[logo]" in off.to_string()


def test_svg_object_fit_and_position() -> None:
    # Rasterized at the drawn rect, 32x16, in the middle of a 64x48 box.
    grid = _grid(
        "<img src=a.svg style='display:block; width:64px; height:48px;"
        " object-fit:none; object-position:50% 50%'>",
        {"a.svg": HALVES},
    )
    [placement] = grid.images
    assert (placement.row, placement.column) == (1, 2)
    assert (placement.rows, placement.columns) == (1, 4)


def test_svg_object_fit_cover_is_cropped_to_the_content_box() -> None:
    grid = _grid(
        "<img src=a.svg style='display:block; width:32px; height:32px;"
        " object-fit:cover'>",
        {"a.svg": HALVES},
    )
    [placement] = grid.images
    assert (placement.rows, placement.columns) == (2, 4)
    # A 64x32 drawing, of which the middle half shows.
    assert (placement.image.width, placement.source.x) == (64, 16.0)
    assert placement.source.width == 32.0


def test_huge_svg_is_rasterized_only_where_the_grid_shows_it() -> None:
    grid = _grid(
        "<div style='width:80px; height:32px; overflow:hidden'>"
        "<img src=a.svg style='display:block; width:100000px; height:50000px'></div>",
        {"a.svg": HALVES},
    )
    [placement] = grid.images
    assert (placement.image.width, placement.image.height) == (80, 32)
    assert _colors(grid, 0, 0) == {RED}


def test_svg_past_the_pixel_budget_stays_blank() -> None:
    grid = _grid("<img src=a.svg>", {"a.svg": HALVES}, max_image_pixels=10)
    assert grid.images == []
    assert grid.truncated


def test_broken_svg_still_shows_alt() -> None:
    grid = _grid("<img src=a.svg alt=logo>", {"a.svg": b"<svg xmlns='x'><rect"})
    assert grid.images == []
    assert "[logo]" in grid.to_string()


# -- CSS backgrounds ----------------------------------------------------------


def _png(width: int, height: int, *colors: tuple[int, int, int]) -> bytes:
    """Vertical stripes of ``colors``, equally wide."""
    row = b"".join(
        bytes((*colors[x * len(colors) // width], 255)) for x in range(width)
    )
    return renderer.encode_png(width, height, row * height)


BLUE = (0, 0, 255)
BLACK = (0, 0, 0)
WHITE = (255, 255, 255)
FILES = {
    "halves.png": _png(32, 16, RED, GREEN),
    "red.png": _png(1, 1, RED),
    "dark.png": _png(1, 1, (20, 20, 20)),
    "blue.png": _png(8, 16, BLUE),
    "halves.svg": HALVES,
}


def _box(style: str, content: str = "") -> str:
    return f"<div style='width:64px; height:32px; {style}'>{content}</div>"


@pytest.mark.parametrize(
    "image",
    ["url(halves.png)", "url(halves.svg)", "linear-gradient(90deg, red 50%, green 0)"],
)
def test_background_shows_in_bare_cells(image: str) -> None:
    grid = _grid(_box(f"background: {image}; background-size: 100% 100%"), FILES)
    [placement] = grid.images
    assert (placement.row, placement.column) == (0, 0)
    assert (placement.rows, placement.columns) == (2, 8)
    assert (placement.image.width, placement.image.height) == (64, 32)
    assert _colors(grid, 0, 0) == {RED}
    assert _colors(grid, 1, 7) == {GREEN}
    assert grid.rows[0][8].bg is None


def test_table_cell_background_and_cover() -> None:
    grid = _grid(
        "<table style='border-spacing:0'><tr><td style='width:64px; height:32px;"
        " padding:0; background: url(halves.png) center / cover'></td></tr></table>",
        FILES,
    )
    [placement] = grid.images
    # cover scales 32x16 to the cell's height, cut on both sides.
    assert (placement.rows, placement.columns) == (2, 8)
    assert _colors(grid, 0, 0) == {RED}
    assert _colors(grid, 0, 7) == {GREEN}


def test_background_repeat_position_and_clip() -> None:
    grid = _grid(_box("background: url(blue.png) no-repeat right bottom"), FILES)
    [placement] = grid.images
    assert (placement.row, placement.column) == (1, 7)
    assert (placement.rows, placement.columns) == (1, 1)
    grid = _grid(_box("background: url(blue.png) repeat-x"), FILES)
    [placement] = grid.images
    assert (placement.rows, placement.columns) == (1, 8)
    grid = _grid(
        _box(
            "background: url(blue.png); padding: 16px 8px; background-clip:content-box"
        ),
        FILES,
    )
    [placement] = grid.images
    assert (placement.row, placement.column) == (1, 1)
    assert (placement.rows, placement.columns) == (2, 8)


def test_several_layers_and_the_colour_under_them() -> None:
    grid = _grid(
        _box(
            "background: url(blue.png) no-repeat, url(red.png) no-repeat 8px 0, green"
        ),
        FILES,
    )
    assert _colors(grid, 0, 0) == {BLUE}
    assert _colors(grid, 0, 2) == {GREEN}
    assert _colors(grid, 1, 0) == {GREEN}


def test_text_over_an_image_takes_its_average_colour_and_stays_readable() -> None:
    grid = _grid(
        _box("background: url(dark.png); color: black", "ab"),
        FILES,
    )
    cell = grid.rows[0][0]
    assert (cell.char, cell.bg, cell.fg) == ("a", (20, 20, 20), WHITE)
    assert grid.to_string().startswith("ab")
    # A colour that reads well is left alone.
    grid = _grid(_box("background: url(dark.png); color: yellow", "ab"), FILES)
    assert grid.rows[0][0].fg == (255, 255, 0)
    # No placement covers a letter.
    covered = {
        (r, c)
        for p in grid.images
        for r in range(p.row, p.row + p.rows)
        for c in range(p.column, p.column + p.columns)
    }
    assert covered == {(r, c) for r in range(2) for c in range(8)} - {(0, 0), (0, 1)}


def test_mostly_text_makes_one_colour_and_no_image() -> None:
    grid = _grid(_box("background: url(halves.png); height:16px", "abcdefg"), FILES)
    assert grid.images == []
    assert len({cell.bg for cell in grid.rows[0][:8]}) == 1
    assert grid.rows[0][7].char == " "


def test_page_background_under_text_is_one_colour() -> None:
    text = "<p style='margin:0'>words and more words</p>"
    grid = _grid(
        f"<style>body {{ background: url(halves.png) }}</style>{text * 4}",
        FILES,
        columns=40,
    )
    assert grid.images == []
    assert len({cell.bg for row in grid.rows for cell in row}) == 1
    # Without text over it the picture is shown.
    grid = _grid(
        "<style>body { background: url(halves.png); height: 64px }</style>", FILES
    )
    assert grid.images
    assert _colors(grid, 0, 0) == {RED}
    assert _colors(grid, 0, 2) == {GREEN}


@pytest.mark.parametrize(
    "over",
    [
        "background: blue",
        "background: white",
        "background: url(blue.png)",
    ],
)
@pytest.mark.parametrize("position", ["", "position: relative;"])
def test_a_later_box_covers_the_background(over: str, position: str) -> None:
    grid = _grid(
        _box("background: url(red.png)")
        + f"<div style='{position} margin-top:-16px; width:32px; height:16px;"
        f" {over}'></div>",
        FILES,
    )
    expected = (
        {"white": None, "blue": BLUE}[over.split()[-1]] if "url" not in over else BLUE
    )
    assert _colors(grid, 1, 0) == {expected}
    assert _colors(grid, 1, 4) == {RED}
    for placement in grid.images:
        if placement.row + placement.rows > 1 and placement.column < 4:
            assert "url" in over


def test_hidden_and_text_clipped_backgrounds_are_not_painted() -> None:
    for style in (
        "visibility:hidden",
        "opacity:0",
        "-webkit-background-clip:text; background-clip:text",
    ):
        grid = _grid(_box(f"background: url(red.png); {style}"), FILES)
        assert grid.images == [], style
        assert grid.rows[0][0].bg is None, style


def test_images_off_keeps_the_colour_only() -> None:
    for mode in ("alt", "none"):
        grid = _grid(_box("background: url(red.png) green"), FILES, images=mode)
        assert grid.images == []
        assert grid.rows[0][0].bg == GREEN


def test_ascii_art_draws_images_but_no_gradients() -> None:
    grid = _grid(_box("background: linear-gradient(red, blue)"), FILES, ascii=True)
    assert grid.images == []
    grid = _grid(_box("background: url(halves.png)"), FILES, ascii=True)
    assert grid.images
    assert grid.rows[0][0].char != " "


def test_no_placement_covers_text_in_the_graphics_stream() -> None:
    grid = _grid(
        _box("background: url(red.png); height:64px", "hello<br><br>there"), FILES
    )
    stream = grid_to_terminal(grid, protocol="kitty")
    assert b"hello" in stream
    assert b"there" in stream
    for placement in grid.images:
        for row in grid.rows[placement.row : placement.row + placement.rows]:
            cells = row[placement.column : placement.column + placement.columns]
            assert all(cell.char in (" ", "\u2580") for cell in cells)


def test_past_the_pixel_budget_only_the_colour_shows() -> None:
    html = _box("background: url(red.png) green") + _box(
        "background: url(blue.png) green; margin-top:16px"
    )
    grid = _grid(html, FILES, max_image_pixels=64 * 32)
    assert not grid.truncated  # a background's colour is no missing content
    assert len(grid.images) == 1
    assert grid.rows[3][0].bg == GREEN
    # Equal boxes share one raster.
    grid = _grid(_box("background: url(red.png)") * 3, FILES, max_image_pixels=64 * 32)
    assert len({id(p.image) for p in grid.images}) == 1


@pytest.mark.slow
def test_many_background_boxes_stay_fast() -> None:
    box = "<span style='display:inline-block; width:8px; height:16px'></span>"
    page = "<style>span { background: url(red.png) }</style>" + box * 10_000
    start = time.perf_counter()
    grid = _grid(page, FILES, columns=80)
    elapsed = time.perf_counter() - start
    assert len(grid.images) > 1000
    plain = "<style>span { background: red }</style>" + box * 10_000
    start = time.perf_counter()
    _grid(plain, FILES, columns=80)
    assert elapsed < 4 * (time.perf_counter() - start) + 1.0


FILES["clear.png"] = renderer.encode_png(
    32, 32, (bytes((0, 0, 0, 0)) * 16 + bytes((0, 0, 0, 255)) * 16) * 32
)
FILES["gray.png"] = renderer.encode_png(1, 2, bytes((0, 0, 0, 255, 255, 255, 255, 255)))


def test_a_transparent_image_over_a_background_is_not_text() -> None:
    grid = _grid(
        _box("background: url(dark.png)", "<img src=clear.png style='display:block'>"),
        FILES,
    )
    # The background is still shown beside the image, and the image's clear
    # half shows the colour under it.
    assert len(grid.images) == 2
    assert grid.rows[0][0].fg != WHITE
    assert _colors(grid, 0, 0) == {(20, 20, 20)}
    assert _colors(grid, 0, 3) == {BLACK}


@pytest.mark.parametrize(("color", "expected"), [("blue", BLUE), ("white", None)])
def test_body_colour_covers_the_image_of_the_html_element(
    color: str, expected: tuple | None
) -> None:
    grid = _grid(
        f"<style>html {{ background: url(red.png) }} body {{ background: {color};"
        " height: 32px; width: 32px }</style>",
        FILES,
    )
    assert _colors(grid, 0, 0) == {expected}
    assert _colors(grid, 0, 8) == {RED}


def test_a_covered_layer_of_an_equal_colour_is_not_shown() -> None:
    files = {
        "a.png": _png(2, 1, BLACK, WHITE),
        "b.png": _png(2, 1, WHITE, BLACK),
    }
    style = "background: url({}); background-size: 8px 16px"
    grid = _grid(
        _box(style.format("a.png"))
        + f"<div style='margin-top:-32px; width:64px; height:32px;"
        f" {style.format('b.png')}'></div>",
        files,
    )
    [placement] = grid.images
    assert placement.image.rgba[:3] == bytes(WHITE)


def test_every_pixel_row_counts_in_the_average() -> None:
    grid = _grid(_box("background: url(gray.png)", "x"), FILES)
    assert grid.rows[0][0].bg == (128, 128, 128)


def test_a_control_with_a_gradient_is_painted_once() -> None:
    grid = _grid(
        "<button style='padding: 16px 32px; background: linear-gradient(red, blue)'>"
        "</button><button style='padding: 16px 32px; width: 96px; height: 48px;"
        " background: url(halves.png)'><b>a</b></button>",
        FILES,
        columns=40,
    )
    assert len({id(p.image) for p in grid.images}) == 2
