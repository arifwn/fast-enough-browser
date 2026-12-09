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
    html = (
        "<body style='margin:0'><p>hello <img src='missing.png' alt='logo'></p></body>"
    )
    g_default = renderer.TextBackend(columns=40).render(
        renderer.Page(dom.parse(html), loader=lambda _u: None)
    )
    g_alt = renderer.TextBackend(columns=40, images="alt").render(
        renderer.Page(dom.parse(html), loader=lambda _u: None)
    )
    assert g_default.to_string() == "\nhello [logo]"
    assert g_default.rows == g_alt.rows
    assert g_default.images == []
