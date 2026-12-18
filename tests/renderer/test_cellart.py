"""Tests for character-cell art (``cellart.py``) and ``TextBackend`` image modes."""

from __future__ import annotations

import pytest

from fastenough import dom, renderer
from fastenough.renderer.backends.cellart import _SEXTANT_CHARS, render_image_cells
from fastenough.renderer.images import Image, encode_png


def _checker_image() -> Image:
    # 2x2: TL=red, TR=white, BL=white, BR=blue
    rgba = bytes(
        [
            255,
            0,
            0,
            255,
            255,
            255,
            255,
            255,
            255,
            255,
            255,
            255,
            0,
            0,
            255,
            255,
        ]
    )
    return Image(2, 2, rgba)


def _transparent_corner_image() -> Image:
    # 2x2: TL=transparent, TR=red, BL=green, BR=blue
    rgba = bytes(
        [
            0,
            0,
            0,
            0,
            255,
            0,
            0,
            255,
            0,
            255,
            0,
            255,
            0,
            0,
            255,
            255,
        ]
    )
    return Image(2, 2, rgba)


def _gradient_image(w: int = 8, h: int = 8) -> Image:
    rgba = bytearray(w * h * 4)
    for y in range(h):
        for x in range(w):
            v = ((x + y) * 255) // (w + h - 2)
            i = (y * w + x) * 4
            rgba[i : i + 4] = bytes((v, v, v, 255))
    return Image(w, h, bytes(rgba))


def test_sextant_table_covers_all_64_patterns() -> None:
    assert len(_SEXTANT_CHARS) == 64
    assert _SEXTANT_CHARS[0] == " "
    assert _SEXTANT_CHARS[21] == "\u258c"
    assert _SEXTANT_CHARS[42] == "\u2590"
    assert _SEXTANT_CHARS[63] == "\u2588"
    legacy = [ch for i, ch in enumerate(_SEXTANT_CHARS) if i not in (0, 21, 42, 63)]
    assert [ord(ch) for ch in legacy] == list(range(0x1FB00, 0x1FB3C))


def test_cellart_halfblocks_checker_and_transparent_corner() -> None:
    # 1x2 image -> 1x1 halfblocks cell
    top_red_bot_blue = Image(1, 2, bytes([255, 0, 0, 255, 0, 0, 255, 255]))
    cells = render_image_cells(top_red_bot_blue, 1, 1, method="halfblocks")
    assert cells[0][0].char == "\u2580"
    assert cells[0][0].fg == (255, 0, 0)
    assert cells[0][0].bg == (0, 0, 255)

    # Top transparent, bottom green -> '▄' with bg preserved
    top_trans = Image(1, 2, bytes([0, 0, 0, 0, 0, 200, 0, 255]))
    cells2 = render_image_cells(
        top_trans, 1, 1, method="halfblocks", background=(250, 250, 250)
    )
    assert cells2[0][0].char == "\u2584"
    assert cells2[0][0].fg == (0, 200, 0)
    assert cells2[0][0].bg == (250, 250, 250)


def test_cellart_quadrants_sextants_braille_ascii() -> None:
    chk = _checker_image()
    q = render_image_cells(chk, 1, 1, method="quadrants")
    # TR and BL are white (lum 255 >= mean), TL red & BR blue are darker -> '▞'
    assert q[0][0].char == "\u259e"
    assert q[0][0].fg == (255, 255, 255)

    # Transparent TL corner: TR, BL, BR are opaque (mask = 2 | 4 | 8 = 14 -> '▟'), bg stays None
    tc = _transparent_corner_image()
    q_tc = render_image_cells(tc, 1, 1, method="quadrants")
    assert q_tc[0][0].char == "\u259f"
    assert q_tc[0][0].bg is None

    # Sextants: 2x3 image with left column white, right column black -> mask 21 ('▌')
    sx_img = Image(
        2,
        3,
        bytes(
            [
                255,
                255,
                255,
                255,
                0,
                0,
                0,
                255,
                255,
                255,
                255,
                255,
                0,
                0,
                0,
                255,
                255,
                255,
                255,
                255,
                0,
                0,
                0,
                255,
            ]
        ),
    )
    sx = render_image_cells(sx_img, 1, 1, method="sextants")
    assert sx[0][0].char == "\u258c"
    assert sx[0][0].fg == (255, 255, 255)
    assert sx[0][0].bg == (0, 0, 0)

    # Braille on black 2x4 image -> all 8 dots set (U+28FF)
    blk = Image(2, 4, bytes([0, 0, 0, 255] * 8))
    br = render_image_cells(blk, 1, 1, method="braille")
    assert br[0][0].char == "\u28ff"
    assert br[0][0].fg == (0, 0, 0)
    assert br[0][0].bg is None

    # ASCII on gradient: dark -> '@', bright -> ' '
    grad = _gradient_image(4, 1)
    asc = render_image_cells(grad, 4, 1, method="ascii")
    assert asc[0][0].char == "@"
    assert asc[0][3].char == " "


def test_text_backend_images_modes_placements_and_ascii_default() -> None:
    png = encode_png(16, 32, bytes([200, 50, 50, 255]) * (16 * 32))
    html = "<body style='margin:0'><img src='a.png' alt='pic'></body>"
    page = renderer.Page(dom.parse(html), loader=lambda _u: png)

    # Default unicode mode -> halfblocks, 2 cols x 2 rows
    g_half = renderer.TextBackend(columns=10).render(page)
    assert len(g_half.images) == 1
    pl = g_half.images[0]
    assert (pl.row, pl.column, pl.rows, pl.columns) == (0, 0, 2, 2)
    assert pl.image.width == 16
    assert pl.image.height == 32
    assert g_half.rows[0][0].char == "\u2580"

    # ascii=True defaults to "ascii" and never emits non-ASCII characters
    tb_ascii = renderer.TextBackend(columns=10, ascii=True)
    assert tb_ascii.images == "ascii"
    g_asc = tb_ascii.render(page)
    assert len(g_asc.images) == 1
    assert g_asc.to_string().isascii()

    # ascii=True overrides Unicode art method to stay pure ASCII
    g_asc_forced = renderer.TextBackend(
        columns=10, ascii=True, images="braille"
    ).render(page)
    assert g_asc_forced.to_string().isascii()

    # "alt" and "none" produce no ImagePlacements
    g_alt = renderer.TextBackend(columns=10, images="alt").render(page)
    assert g_alt.to_string() == "[pic]"
    assert g_alt.images == []

    g_none = renderer.TextBackend(columns=10, images="none").render(page)
    assert g_none.to_string() == ""
    assert g_none.images == []

    with pytest.raises(ValueError, match="Unknown images mode"):
        renderer.TextBackend(images="sixel")


def test_text_backend_all_failed_images_matches_step_1b() -> None:
    html = "<!DOCTYPE html><body style='margin:0'><p>hello <img src='missing.png' alt='logo'></p></body>"
    g_default = renderer.TextBackend(columns=40).render(
        renderer.Page(dom.parse(html), loader=lambda _u: None)
    )
    g_alt = renderer.TextBackend(columns=40, images="alt").render(
        renderer.Page(dom.parse(html), loader=lambda _u: None)
    )
    assert g_default.to_string() == "\nhello [logo]"
    assert g_default.rows == g_alt.rows
    assert g_default.images == []


@pytest.mark.parametrize(
    "method", ["halfblocks", "quadrants", "sextants", "braille", "ascii"]
)
def test_cellart_window_is_a_slice_of_the_full_render(method: str) -> None:
    # A clipped image is cropped, not squeezed: the window renders exactly
    # the cells the full image has there (same scale, same dither phase).
    img = _gradient_image(23, 17)
    full = render_image_cells(img, 9, 7, method=method)
    for window in ((0, 0, 9, 7), (3, 2, 4, 3), (8, 6, 1, 1), (1, 5, 7, 2)):
        wc, wr, cols, rows = window
        part = render_image_cells(img, 9, 7, method=method, window=window)
        assert part == [row[wc : wc + cols] for row in full[wr : wr + rows]], window


def test_cellart_window_outside_the_cell_box_raises() -> None:
    img = _gradient_image()
    for window in ((-1, 0, 2, 2), (0, 0, 10, 1), (5, 5, 5, 1), (0, 0, 0, 1)):
        with pytest.raises(ValueError, match="window"):
            render_image_cells(img, 9, 7, window=window)


def _image_page(html: str, image: Image) -> renderer.Page:
    png = encode_png(image.width, image.height, image.rgba)
    return renderer.Page(dom.parse(html), loader=lambda _u: png)


def test_text_beside_a_tall_inline_image_sits_on_the_baseline() -> None:
    # The image is 3 rows tall; the line's text and the span's background
    # share its baseline, the bottom row, as in the raster backend.
    html = (
        "<body style='margin:0'><p style='margin:0'>A <span style='background:red'>"
        "s</span> <img src=a.png width=32 height=48> B</p>"
    )
    grid = renderer.TextBackend(columns=20, images="ascii").render(
        _image_page(html, _gradient_image(16, 24))
    )
    lines = grid.to_string().splitlines()
    assert lines[2].startswith("A s ")
    assert lines[2].rstrip().endswith(" B")
    assert lines[0][:4] == lines[1][:4] == "    "
    assert grid.rows[2][2].bg == (255, 0, 0)
    assert grid.rows[0][2].bg is None


def test_clipped_image_is_cropped_and_its_placement_says_which_part() -> None:
    html = "<body style='margin:0'><img src=a.png width=320 height=64>"
    img = _gradient_image(160, 96)
    wide = renderer.TextBackend(columns=60, images="braille").render(
        _image_page(html, img)
    )
    narrow = renderer.TextBackend(columns=20, max_width=20, images="braille").render(
        _image_page(html, img)
    )
    assert narrow.truncated
    assert [r[:20] for r in narrow.rows[:4]] == [r[:20] for r in wide.rows[:4]]
    (placement,) = narrow.images
    assert (placement.row, placement.column, placement.rows, placement.columns) == (
        0,
        0,
        4,
        20,
    )
    assert placement.source == renderer.Rect(0.0, 0.0, 80.0, 96.0)
    assert wide.images[0].source == renderer.Rect(0.0, 0.0, 160.0, 96.0)


def test_object_fit_contain_places_the_image_inside_the_box() -> None:
    html = (
        "<body style='margin:0'>"
        "<img src=a.png style='width:160px;height:160px;object-fit:contain'>"
    )
    grid = renderer.TextBackend(columns=40).render(
        _image_page(html, _gradient_image(160, 96))
    )
    (placement,) = grid.images
    # 160x96 fits 160x160 as 160x96, centered: rows 2..7 of the 10-row box.
    assert (placement.row, placement.column, placement.rows, placement.columns) == (
        2,
        0,
        6,
        20,
    )


@pytest.mark.slow
def test_image_cell_budget_bounds_a_huge_image() -> None:
    html = "<img src=a.png style='width:1e9px;height:1e9px'>"
    page = _image_page(html, _gradient_image(16, 16))
    grid = renderer.TextBackend(columns=80, max_image_cells=1000).render(page)
    assert grid.truncated
    art = sum(1 for row in grid.rows for cell in row if cell.char not in (" ", ""))
    assert 0 < art <= 1000
    (placement,) = grid.images
    assert placement.rows * placement.columns > 1000
    with pytest.raises(ValueError, match="max_image_cells"):
        renderer.TextBackend(max_image_cells=-1)
