"""Images in text mode: SVG images (text images 1)."""

from __future__ import annotations

import pytest

from fastenough import dom, renderer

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
