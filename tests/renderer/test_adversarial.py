"""Adversarial and linear-scaling tests for ``fastenough.renderer``."""

from __future__ import annotations

import gc
import math
import random
import re
import time
from pathlib import Path

import pytest

from fastenough import dom, renderer


@pytest.mark.slow
def test_deep_nesting_10000_divs() -> None:
    html = "<div>" * 10_000 + "deep" + "</div>" * 10_000
    doc = dom.parse(html)
    grid = renderer.TextBackend(columns=40).render(renderer.Page(doc))
    assert "deep" in grid.to_string()


@pytest.mark.slow
def test_100000_word_paragraph() -> None:
    words = " ".join(["word"] * 100_000)
    doc = dom.parse(f"<p>{words}</p>")
    grid = renderer.TextBackend(columns=80).render(renderer.Page(doc))
    out = grid.to_string()
    assert out.count("word") == 100_000


@pytest.mark.slow
def test_10000_sibling_paragraphs() -> None:
    body = "".join("<p>hi</p>" for _ in range(10_000))
    doc = dom.parse(body)
    grid = renderer.TextBackend(columns=40).render(renderer.Page(doc))
    assert grid.to_string().count("hi") == 10_000


@pytest.mark.slow
def test_10000_list_items() -> None:
    items = "".join("<li>item</li>" for _ in range(10_000))
    doc = dom.parse(f"<ol style='padding-left:64px'>{items}</ol>")
    grid = renderer.TextBackend(columns=40).render(renderer.Page(doc))
    out = grid.to_string()
    assert "10000. item" in out


def _best_times(fn, small_arg, large_arg, runs: int = 5) -> tuple[float, float]:
    best_small: float | None = None
    best_large: float | None = None
    gc.disable()
    try:
        for _ in range(runs):
            for arg, is_small in ((small_arg, True), (large_arg, False)):
                gc.collect()
                t0 = time.perf_counter()
                fn(arg)
                dt = time.perf_counter() - t0
                if is_small:
                    if best_small is None or dt < best_small:
                        best_small = dt
                elif best_large is None or dt < best_large:
                    best_large = dt
    finally:
        gc.enable()
    assert best_small is not None
    assert best_large is not None
    return best_small, best_large


@pytest.mark.slow
def test_layout_and_text_render_scale_linearly() -> None:
    def make_doc(n: int) -> dom.Document:
        parts = [
            f"<p>Paragraph {i} with some words to wrap nicely.</p>" for i in range(n)
        ]
        return dom.parse("".join(parts))

    small_doc = make_doc(1_000)
    large_doc = make_doc(4_000)

    def run(doc: dom.Document) -> None:
        page = renderer.Page(doc)
        renderer.TextBackend(columns=80).render(page).to_string()

    small_t, large_t = _best_times(run, small_doc, large_doc)
    assert large_t < small_t * 6.0, f"4x elements took {large_t / small_t:.2f}x as long"


@pytest.mark.slow
def test_50000_inline_elements_without_spaces() -> None:
    body = "".join("<b>a</b>" for _ in range(50_000))
    doc = dom.parse(f"<p>{body}</p>")
    grid = renderer.TextBackend(columns=40, overflow="wrap").render(renderer.Page(doc))
    assert grid.to_string().count("a") == 50_000


@pytest.mark.slow
def test_100000_char_cjk_paragraph() -> None:
    text = "漢" * 100_000
    doc = dom.parse(f"<p>{text}</p>")
    grid = renderer.TextBackend(columns=40).render(renderer.Page(doc))
    assert grid.to_string().count("漢") == 100_000


@pytest.mark.slow
def test_inline_unbreakable_run_scales_linearly() -> None:
    def make_doc(n: int) -> dom.Document:
        return dom.parse("<p>" + "".join("<b>a</b>" for _ in range(n)) + "</p>")

    small_doc = make_doc(5_000)
    large_doc = make_doc(20_000)

    def run(doc: dom.Document) -> None:
        renderer.TextBackend(columns=80).render(renderer.Page(doc)).to_string()

    small_t, large_t = _best_times(run, small_doc, large_doc)
    assert large_t < small_t * 6.0, (
        f"4x inline boxes took {large_t / small_t:.2f}x as long"
    )


def test_one_wide_line_on_a_long_page_stays_linear_in_cells() -> None:
    n = 4_000
    html = "<p>" + "a" * n + "</p>" + "<p>x</p>" * n
    grid = renderer.TextBackend(columns=80).render(renderer.Page(dom.parse(html)))
    assert grid.width > n
    assert sum(len(row) for row in grid.rows) < 80 * len(grid.rows) + 2 * n


@pytest.mark.slow
@pytest.mark.parametrize(
    "style",
    [
        "height:1000000000px",
        "height:1000000000px;background:red",
        "width:1000000000px;background:red",
    ],
)
def test_text_backend_1e9px_box_bounded_and_fast(style: str) -> None:
    doc = dom.parse(f"<body style='margin:0'><div style='{style}'>x</div></body>")
    t0 = time.perf_counter()
    grid = renderer.TextBackend(columns=80).render(renderer.Page(doc))
    dt = time.perf_counter() - t0
    assert grid.truncated is True
    assert len(grid.rows) <= 100_000
    assert grid.width <= 10_000
    assert "x" in grid.to_string()
    assert dt < 1.0, f"1e9px box took {dt:.3f}s"


@pytest.mark.parametrize(
    "style",
    [
        "height:1000000000px;background:red",
        "width:1000000000px;background:red",
    ],
)
def test_raster_backend_1e9px_box_bounded_and_fast(style: str) -> None:
    doc = dom.parse(f"<body style='margin:0'><div style='{style}'>x</div></body>")
    buf = renderer.RasterBackend(200, 100)
    t0 = time.perf_counter()
    renderer.Page(doc, viewport_width=200).paint(buf)
    dt = time.perf_counter() - t0
    assert buf.rgba[0:4] == bytearray((255, 0, 0, 255))
    assert dt < 0.5, f"1e9px raster took {dt:.3f}s"


@pytest.mark.slow
def test_deep_nesting_10000_divs_raster() -> None:
    html = "<div>" * 10_000 + "deep" + "</div>" * 10_000
    page = renderer.Page(dom.parse(html), viewport_width=1024)
    buf = renderer.RasterBackend(1024, 768)
    page.paint(buf)
    assert len(buf.rgba) == 1024 * 768 * 4


@pytest.mark.slow
def test_100000_word_paragraph_raster() -> None:
    words = " ".join(["word"] * 100_000)
    page = renderer.Page(dom.parse(f"<p>{words}</p>"), viewport_width=1024)
    buf = renderer.RasterBackend(1024, 768)
    page.paint(buf)
    assert len(buf.rgba) == 1024 * 768 * 4


@pytest.mark.slow
def test_display_list_construction_scales_linearly() -> None:
    def make_page(n: int) -> renderer.Page:
        parts = [f"<p>Paragraph {i} with some words.</p>" for i in range(n)]
        doc = dom.parse("".join(parts))
        page = renderer.Page(doc, viewport_width=800)
        page.layout()
        return page

    small_page = make_page(1_000)
    large_page = make_page(4_000)

    def run(page: renderer.Page) -> None:
        page._display_lists.clear()
        page.display_list()

    small_t, large_t = _best_times(run, small_page, large_page)
    assert large_t < small_t * 6.0, (
        f"4x elements display_list took {large_t / small_t:.2f}x as long"
    )


def _png_chunk(ctype: bytes, body: bytes) -> bytes:
    import struct
    import zlib

    return (
        struct.pack(">I", len(body))
        + ctype
        + body
        + struct.pack(">I", zlib.crc32(ctype + body) & 0xFFFFFFFF)
    )


def test_png_100000x100000_rejected_without_allocation() -> None:
    import struct
    import tracemalloc

    ihdr = struct.pack(">IIBBBBB", 100_000, 100_000, 8, 6, 0, 0, 0)
    png = b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", ihdr) + _png_chunk(b"IEND", b"")
    tracemalloc.start()
    try:
        with pytest.raises(renderer.ImageDecodeError):
            renderer.decode_png(png)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert peak < 1_000_000


def test_png_decompression_bomb_rejected_fast() -> None:
    import struct
    import zlib

    bomb = zlib.compress(b"\x00" * (20 * 1024 * 1024), level=9)
    ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 6, 0, 0, 0)
    png = (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", bomb)
        + _png_chunk(b"IEND", b"")
    )
    t0 = time.perf_counter()
    with pytest.raises(renderer.ImageDecodeError):
        renderer.decode_png(png)
    assert time.perf_counter() - t0 < 0.2


def test_1000_imgs_sharing_one_url_load_and_decode_once() -> None:
    png = renderer.encode_png(2, 2, bytes([10, 20, 30, 255]) * 4)
    loads = 0

    def loader(_url: str) -> bytes:
        nonlocal loads
        loads += 1
        return png

    html = "<body style='margin:0'>" + ("<img src='shared.png'>" * 1_000) + "</body>"
    page = renderer.Page(dom.parse(html), viewport_width=200, loader=loader)
    root = page.layout()
    assert loads == 1
    assert root is not None


def test_1e9px_image_bounded_in_both_backends() -> None:
    png = renderer.encode_png(2, 2, bytes([255, 0, 0, 255]) * 4)
    html = "<body style='margin:0'><img src='a.png' style='display:block;width:1e9px;height:1e9px'></body>"
    page = renderer.Page(dom.parse(html), viewport_width=200, loader=lambda _u: png)

    t0 = time.perf_counter()
    grid = renderer.TextBackend(
        columns=40, max_rows=200, max_width=200, max_cells=10_000
    ).render(page)
    assert time.perf_counter() - t0 < 0.5
    assert grid.truncated is True
    assert sum(len(row) for row in grid.rows) <= 10_000

    buf = renderer.RasterBackend(100, 100)
    t1 = time.perf_counter()
    page.paint(buf)
    assert time.perf_counter() - t1 < 0.5
    assert buf.rgba[0:4] == bytearray((255, 0, 0, 255))


@pytest.mark.slow
def test_decode_png_scales_linearly_with_area() -> None:
    def make_png(w: int, h: int) -> bytes:
        rgba = bytes((i & 0xFF) for i in range(w * h * 4))
        return renderer.encode_png(w, h, rgba, compress_level=1)

    small = make_png(128, 128)
    large = make_png(256, 256)
    small_t, large_t = _best_times(renderer.decode_png, small, large)
    assert large_t < small_t * 6.0, (
        f"4x PNG area decode took {large_t / small_t:.2f}x as long"
    )


@pytest.mark.slow
def test_cellart_scales_linearly_with_cells() -> None:
    from fastenough.renderer.backends.cellart import render_image_cells
    from fastenough.renderer.images import Image

    img = Image(256, 256, bytes((i & 0xFF) for i in range(256 * 256 * 4)))
    small_t, large_t = _best_times(
        lambda dims: render_image_cells(img, dims[0], dims[1], method="halfblocks"),
        (20, 20),
        (40, 40),
    )
    assert large_t < small_t * 6.0, (
        f"4x cell count cellart took {large_t / small_t:.2f}x as long"
    )


def test_sixel_100000x100000_rejected_without_allocation() -> None:
    import tracemalloc

    from fastenough.renderer.images import Image
    from fastenough.renderer.terminal import encode_sixel

    img = Image(2, 2, bytes([255, 0, 0, 255]) * 4)
    tracemalloc.start()
    try:
        with pytest.raises(ValueError, match="max_pixels"):
            encode_sixel(img, 100_000, 100_000)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert peak < 1_000_000


def test_1000_placements_sharing_one_image_transmits_once_in_kitty() -> None:
    from fastenough.renderer.backends.text import Cell, ImagePlacement, TextGrid
    from fastenough.renderer.geometry import Rect
    from fastenough.renderer.images import Image
    from fastenough.renderer.terminal import grid_to_terminal

    img = Image(4, 4, bytes([10, 20, 30, 255]) * 16)
    rows = [[Cell(" ") for _ in range(4)] for _ in range(1_000)]
    placements = [
        ImagePlacement(
            row=r, column=0, rows=1, columns=2, image=img, source=Rect(0, 0, 4, 4)
        )
        for r in range(1_000)
    ]
    grid = TextGrid(rows, columns=4, images=placements)
    out = grid_to_terminal(grid, protocol="kitty")
    assert out.count(b"a=T") == 1
    assert out.count(b"a=p") == 999


@pytest.mark.slow
def test_terminal_encoders_scale_linearly_with_pixels() -> None:
    from fastenough.renderer.images import Image
    from fastenough.renderer.terminal import encode_kitty, encode_sixel

    def make_photo(w: int, h: int) -> Image:
        rgba = bytearray(w * h * 4)
        for y in range(h):
            for x in range(w):
                p = (y * w + x) * 4
                noise = ((x * 73856093) ^ (y * 19349663)) & 0x1F
                rgba[p] = ((x * 3) + noise) & 0xFF
                rgba[p + 1] = ((y * 3) + noise) & 0xFF
                rgba[p + 2] = ((x + y) + noise) & 0xFF
                rgba[p + 3] = 255
        return Image(w, h, bytes(rgba))

    small = make_photo(64, 64)
    large = make_photo(128, 128)

    k_small, k_large = _best_times(lambda im: encode_kitty(im, 8, 4), small, large)
    assert k_large < k_small * 8.0, (
        f"4x pixel kitty took {k_large / k_small:.2f}x as long"
    )

    s_small, s_large = _best_times(
        lambda im: encode_sixel(im, im.width, im.height), small, large
    )
    assert s_large < s_small * 8.0, (
        f"4x pixel sixel took {s_large / s_small:.2f}x as long"
    )


@pytest.mark.slow
def test_hostile_presentational_numbers_render():
    """Huge attribute numbers parse as errors or clamp; both backends finish."""
    import time

    from fastenough.renderer.backends.raster import RasterBackend

    big = "9" * 5000
    html = (
        f"<body marginwidth={big} bgcolor={'f' * 100_000}>"
        f"<table width={big} height={'9' * 300} cellpadding={big} border={big}"
        f" cellspacing={big}><tr><td width={big}>x</table>"
        f"<ol start={big} reversed><li value={big}>a</ol>"
        f"<font size=+{big}>f</font><hr noshade size={big}>"
        f"<img hspace={'9' * 300} width={'9' * 300} height=1>"
        "<table width=99999999999999999 cellpadding=999999999999999999>"
        "<tr><td>y</table>"
    )
    start = time.perf_counter()
    page = renderer.Page(dom.parse(html))
    renderer.TextBackend().render(page)
    page.paint(RasterBackend(400, 300))
    assert time.perf_counter() - start < 10


@pytest.mark.slow
def test_10000_nested_inline_blocks_and_bfcs() -> None:
    ib_html = "<div style='display:inline-block'>" * 10_000 + "ok" + "</div>" * 10_000
    doc_ib = dom.parse(ib_html)
    page_ib = renderer.Page(doc_ib)
    grid_ib = renderer.TextBackend(columns=40).render(page_ib)
    assert "ok" in grid_ib.to_string()
    dl_ib = page_ib.display_list(width=320.0)
    assert len(dl_ib) > 0

    bfc_html = "<div style='display:flow-root'>" * 10_000 + "bfc" + "</div>" * 10_000
    doc_bfc = dom.parse(bfc_html)
    page_bfc = renderer.Page(doc_bfc)
    grid_bfc = renderer.TextBackend(columns=40).render(page_bfc)
    assert "bfc" in grid_bfc.to_string()


@pytest.mark.slow
def test_nested_shrink_to_fit_scales_linearly() -> None:
    def make_doc(n: int) -> dom.Document:
        html = "<div style='display:inline-block'>" * n + "word " + "</div>" * n
        return dom.parse(html)

    small_doc = make_doc(500)
    large_doc = make_doc(2_000)

    def run(doc: dom.Document) -> None:
        renderer.Page(doc).layout(width=640.0)

    small_t, large_t = _best_times(run, small_doc, large_doc)
    assert large_t < small_t * 6.0, (
        f"4x nested shrink-to-fit took {large_t / small_t:.2f}x as long"
    )


def test_1x1_background_tile_over_large_page_fast() -> None:
    from fastenough.renderer.images import encode_png

    tile = encode_png(1, 1, b"\x10\x20\x30\xff")
    html = (
        "<style>body{margin:0}"
        "div{width:1024px;height:16384px;background-image:url('https://ex/p.png')}"
        "</style><div></div>"
    )
    doc = dom.parse(html)
    page = renderer.Page(doc, viewport_width=1024.0, loader=lambda _u: tile)
    dl = page.display_list(width=1024.0)
    assert len(dl) < 10
    buf = renderer.RasterBackend(1024, 16_384)
    t0 = time.perf_counter()
    buf.draw(dl)
    dt = time.perf_counter() - t0
    assert buf.rgba[0:4] == bytearray((0x10, 0x20, 0x30, 255))
    assert dt < 2.0, f"1x1 tile over 1024x16384 took {dt:.3f}s"


def test_huge_background_size_and_position_bounded() -> None:
    from fastenough.renderer.images import encode_png

    tile = encode_png(2, 2, b"\xff\x00\x00\xff" * 4)
    html = (
        "<style>body{margin:0}"
        "div{width:200px;height:200px;background-image:url('https://ex/p.png');"
        "background-size:1000000000px 1000000000px;"
        "background-position:-500000px -500000px;background-repeat:no-repeat}"
        "</style><div></div>"
    )
    doc = dom.parse(html)
    page = renderer.Page(doc, viewport_width=200.0, loader=lambda _u: tile)
    buf = renderer.RasterBackend(200, 200)
    t0 = time.perf_counter()
    page.paint(buf)
    dt = time.perf_counter() - t0
    assert buf.rgba[0:4] == bytearray((255, 0, 0, 255))
    assert dt < 0.5, f"1e9px background-size took {dt:.3f}s"


@pytest.mark.slow
def test_10000_left_floats_in_one_paragraph_linear() -> None:
    def make_doc(n: int) -> dom.Document:
        floats = '<span style="float:left;width:20px;height:10px"></span>' * n
        return dom.parse(f"<p style='width:200px'>{floats}end</p>")

    small_doc = make_doc(1_000)
    large_doc = make_doc(4_000)

    def run(doc: dom.Document) -> None:
        renderer.Page(doc).layout(width=200.0)

    small_t, large_t = _best_times(run, small_doc, large_doc)
    assert large_t < small_t * 8.0, f"4x floats took {large_t / small_t:.2f}x as long"

    doc_10k = make_doc(10_000)
    page = renderer.Page(doc_10k)
    root = page.layout(width=200.0)
    assert page.content_size(width=200.0).height >= 10_000.0
    assert root is not None


@pytest.mark.slow
def test_10000_lines_beside_one_tall_float_linear() -> None:
    def make_doc(n: int) -> dom.Document:
        lines = "<br>".join(["line"] * n)
        return dom.parse(
            f"<div style='float:left;width:40px;height:{n * 20}px'></div>"
            f"<p style='margin:0'>{lines}</p>"
        )

    small_doc = make_doc(1_000)
    large_doc = make_doc(4_000)

    def run(doc: dom.Document) -> None:
        renderer.Page(doc).layout(width=200.0)

    small_t, large_t = _best_times(run, small_doc, large_doc)
    assert large_t < small_t * 8.0, (
        f"4x lines beside float took {large_t / small_t:.2f}x as long"
    )

    doc_10k = make_doc(10_000)
    root = renderer.Page(doc_10k).layout(width=200.0)
    assert root is not None


@pytest.mark.slow
def test_10000_nested_blocks_each_with_float_linear() -> None:
    def make_doc(n: int) -> dom.Document:
        open_tag = '<div><div style="float:left;width:10px;height:10px"></div>'
        return dom.parse(open_tag * n + "x" + "</div>" * n)

    small_doc = make_doc(1_000)
    large_doc = make_doc(4_000)

    def run(doc: dom.Document) -> None:
        renderer.Page(doc).layout(width=200.0)

    small_t, large_t = _best_times(run, small_doc, large_doc)
    assert large_t < small_t * 8.0, (
        f"4x nested float blocks took {large_t / small_t:.2f}x as long"
    )

    doc_10k = make_doc(10_000)
    root = renderer.Page(doc_10k).layout(width=200.0)
    assert root is not None


def test_10000_deep_nesting_inside_float() -> None:
    html = (
        '<div style="float:left;width:100px">'
        + "<div>" * 10_000
        + "deep"
        + "</div>" * 10_000
        + "</div>"
    )
    doc = dom.parse(html)
    grid = renderer.TextBackend(columns=40).render(renderer.Page(doc))
    assert "deep" in grid.to_string()


@pytest.mark.slow
def test_10000_abs_pos_siblings_random_z_linear() -> None:
    rng = random.Random(2026)

    def make_doc(n: int) -> dom.Document:
        items = "".join(
            f'<div style="position:absolute;left:{i % 100}px;top:0;width:20px;height:16px;'
            f'z-index:{rng.randint(-1000, 1000)}">a</div>'
            for i in range(n)
        )
        return dom.parse(
            f'<body style="margin:0"><div style="position:relative">{items}</div></body>'
        )

    small_doc = make_doc(1_000)
    large_doc = make_doc(4_000)

    def run(doc: dom.Document) -> None:
        p = renderer.Page(doc)
        p.display_list(width=400.0)
        renderer.TextBackend(columns=50).render(p)

    small_t, large_t = _best_times(run, small_doc, large_doc)
    assert large_t < small_t * 10.0, (
        f"4x abs-pos siblings took {large_t / small_t:.2f}x as long"
    )

    doc_10k = make_doc(10_000)
    p10k = renderer.Page(doc_10k)
    dl = p10k.display_list(width=400.0)
    assert len(dl) > 0


@pytest.mark.slow
def test_10000_deep_relative_nesting_linear() -> None:
    def make_doc(n: int) -> dom.Document:
        open_tag = '<div style="position:relative;left:1px;top:1px">'
        return dom.parse(open_tag * n + "x" + "</div>" * n)

    small_doc = make_doc(1_000)
    large_doc = make_doc(4_000)

    def run(doc: dom.Document) -> None:
        p = renderer.Page(doc)
        p.layout(width=400.0)
        p.display_list(width=400.0)

    small_t, large_t = _best_times(run, small_doc, large_doc)
    assert large_t < small_t * 8.0, (
        f"4x deep relative nesting took {large_t / small_t:.2f}x as long"
    )

    doc_10k = make_doc(10_000)
    grid = renderer.TextBackend(columns=40).render(renderer.Page(doc_10k))
    assert "x" in grid.to_string()


@pytest.mark.slow
def test_10000_deep_abs_pos_chain_linear() -> None:
    def make_doc(n: int) -> dom.Document:
        open_tag = (
            '<div style="position:absolute;left:1px;top:1px;width:100px;height:20px">'
        )
        return dom.parse(open_tag * n + "deep" + "</div>" * n)

    small_doc = make_doc(1_000)
    large_doc = make_doc(4_000)

    def run(doc: dom.Document) -> None:
        p = renderer.Page(doc)
        p.layout(width=400.0)

    small_t, large_t = _best_times(run, small_doc, large_doc)
    assert large_t < small_t * 8.0, (
        f"4x deep abs-pos chain took {large_t / small_t:.2f}x as long"
    )

    doc_10k = make_doc(10_000)
    root = renderer.Page(doc_10k).layout(width=400.0)
    assert root is not None


@pytest.mark.slow
def test_10000_nested_stacking_contexts_linear() -> None:
    def make_doc(n: int) -> dom.Document:
        opens = "".join(
            f'<div style="position:relative;z-index:{-1 if i % 2 else 1}">'
            for i in range(n)
        )
        return dom.parse(opens + "leaf" + "</div>" * n)

    small_doc = make_doc(1_000)
    large_doc = make_doc(4_000)

    def run(doc: dom.Document) -> None:
        p = renderer.Page(doc)
        p.display_list(width=400.0)
        renderer.TextBackend(columns=40).render(p)

    small_t, large_t = _best_times(run, small_doc, large_doc)
    assert large_t < small_t * 8.0, (
        f"4x nested stacking contexts took {large_t / small_t:.2f}x as long"
    )

    doc_10k = make_doc(10_000)
    grid = renderer.TextBackend(columns=40).render(renderer.Page(doc_10k))
    assert "leaf" in grid.to_string()


def test_hostile_position_values_bounded() -> None:
    html = """
    <body style="margin:0">
      <div style="position:relative;width:100px;height:100px">
        <div style="position:absolute;z-index:2147483647;top:1e9px;left:0;width:20px;height:20px;background:#f00">hi</div>
        <div style="position:absolute;z-index:-2147483648;left:-1e9px;top:0;width:20px;height:20px;background:#0f0">lo</div>
        <div style="position:absolute;inset:0;width:1e9px;height:20px;background:#00f">wide</div>
      </div>
    </body>
    """
    t0 = time.monotonic()
    page = renderer.Page(dom.parse(html), viewport_width=200.0, viewport_height=200.0)
    buf = renderer.RasterBackend(200, 200)
    page.paint(buf)
    grid = renderer.TextBackend(
        columns=40, max_rows=200, max_width=200, max_cells=10_000
    ).render(page)
    elapsed = time.monotonic() - t0
    assert elapsed < 2.0
    assert grid.truncated
    assert len(grid.rows) <= 200


@pytest.mark.slow
@pytest.mark.parametrize("wrap_mode", ["nowrap", "wrap"])
def test_10000_flex_items_in_one_row_linear(wrap_mode: str) -> None:
    def make_doc(n: int) -> dom.Document:
        items = "".join(
            '<div style="flex:0 1 20px;height:10px"></div>' for _ in range(n)
        )
        return dom.parse(
            f'<body style="margin:0"><div style="display:flex;flex-wrap:{wrap_mode};width:400px">{items}</div></body>'
        )

    small_doc = make_doc(1_000)
    large_doc = make_doc(4_000)

    def run(doc: dom.Document) -> None:
        page = renderer.Page(doc, viewport_width=400.0, viewport_height=400.0)
        page.layout(width=400.0)
        page.display_list(width=400.0)

    small_t, large_t = _best_times(run, small_doc, large_doc)
    assert large_t < small_t * 8.0, (
        f"4x flex items ({wrap_mode}) took {large_t / small_t:.2f}x as long"
    )
    run(make_doc(10_000))


@pytest.mark.slow
@pytest.mark.parametrize("mode", ["row", "column", "alternating"])
def test_10000_nested_flex_containers_linear(mode: str) -> None:
    def make_doc(n: int) -> dom.Document:
        parts = ['<body style="margin:0">']
        for i in range(n):
            fdir = (
                "row"
                if mode == "row"
                else (
                    "column"
                    if mode == "column"
                    else ("row" if i % 2 == 0 else "column")
                )
            )
            parts.append(
                f'<div style="display:flex;flex-direction:{fdir};align-items:stretch;flex:1">'
            )
        parts.append('<div style="flex:1;height:10px">leaf</div>')
        parts.append("</div>" * n + "</body>")
        return dom.parse("".join(parts))

    small_doc = make_doc(1_000)
    large_doc = make_doc(4_000)

    def run(doc: dom.Document) -> None:
        page = renderer.Page(doc, viewport_width=400.0, viewport_height=400.0)
        page.layout(width=400.0)
        page.display_list(width=400.0)

    small_t, large_t = _best_times(run, small_doc, large_doc)
    assert large_t < small_t * 8.0, (
        f"4x nested flex ({mode}) took {large_t / small_t:.2f}x as long"
    )
    doc_10k = make_doc(10_000)
    grid = renderer.TextBackend(columns=40).render(renderer.Page(doc_10k))
    assert "leaf" in grid.to_string()


@pytest.mark.slow
def test_10000_flex_items_random_order_and_z_index_linear() -> None:
    import random

    def make_doc(n: int) -> dom.Document:
        rng = random.Random(20261211)
        items = "".join(
            f'<div style="order:{rng.randint(-50, 50)};z-index:{rng.randint(-10, 10)};width:10px;height:10px"></div>'
            for _ in range(n)
        )
        return dom.parse(
            f'<body style="margin:0"><div style="display:flex;flex-wrap:wrap;width:400px">{items}</div></body>'
        )

    small_doc = make_doc(1_000)
    large_doc = make_doc(4_000)

    def run(doc: dom.Document) -> None:
        page = renderer.Page(doc, viewport_width=400.0, viewport_height=400.0)
        page.layout(width=400.0)
        page.display_list(width=400.0)

    small_t, large_t = _best_times(run, small_doc, large_doc)
    assert large_t < small_t * 8.0, (
        f"4x random order/z-index flex took {large_t / small_t:.2f}x as long"
    )
    run(make_doc(10_000))


def test_hostile_flex_values_bounded_and_finite() -> None:
    import math

    html = """
    <body style="margin:0">
      <div style="display:flex;width:200px;gap:1e9px">
        <div style="flex-grow:1e300;flex-basis:10px;order:2147483647;height:20px">a</div>
        <div style="flex-shrink:1e-300;flex-basis:1e9px;order:-2147483648;height:20px">b</div>
        <div style="flex:1;height:20px">c</div>
      </div>
    </body>
    """
    t0 = time.monotonic()
    page = renderer.Page(dom.parse(html), viewport_width=200.0, viewport_height=200.0)
    root = page.layout(width=200.0)
    stack = [root]
    while stack:
        box = stack.pop()
        bb = box.border_box
        assert all(math.isfinite(v) for v in (bb.x, bb.y, bb.width, bb.height))
        if hasattr(box, "children"):
            stack.extend(box.children)
    buf = renderer.RasterBackend(200, 200)
    page.paint(buf)
    grid = renderer.TextBackend(
        columns=40, max_rows=200, max_width=200, max_cells=10_000
    ).render(page)
    elapsed = time.monotonic() - t0
    assert elapsed < 2.0
    assert len(grid.rows) <= 200


# ---------------------------------------------------------------------------
# Step 4: Table linear scaling & hostile values
# ---------------------------------------------------------------------------


@pytest.mark.slow
def test_10000_table_rows_3_cells_linear() -> None:
    def make_doc(n: int) -> dom.Document:
        rows = "<tr><td>a</td><td>b</td><td>c</td></tr>" * n
        return dom.parse(f'<body style="margin:0"><table>{rows}</table></body>')

    small_doc = make_doc(1_000)
    large_doc = make_doc(4_000)

    def run(doc: dom.Document) -> None:
        page = renderer.Page(doc)
        page.layout(width=400.0)
        page.display_list(width=400.0)

    small_t, large_t = _best_times(run, small_doc, large_doc)
    assert large_t < small_t * 8.0, (
        f"4x table rows took {large_t / small_t:.2f}x as long"
    )
    run(make_doc(10_000))


@pytest.mark.slow
def test_1_row_10000_table_cells_linear() -> None:
    def make_doc(n: int) -> dom.Document:
        cells = "<td>x</td>" * n
        return dom.parse(
            f'<body style="margin:0"><table><tr>{cells}</tr></table></body>'
        )

    small_doc = make_doc(1_000)
    large_doc = make_doc(4_000)

    def run(doc: dom.Document) -> None:
        page = renderer.Page(doc)
        page.layout(width=400.0)
        page.display_list(width=400.0)

    small_t, large_t = _best_times(run, small_doc, large_doc)
    assert large_t < small_t * 8.0, (
        f"4x table cells in one row took {large_t / small_t:.2f}x as long"
    )
    run(make_doc(10_000))


@pytest.mark.slow
def test_10000_nested_tables_linear() -> None:
    def make_doc(n: int) -> dom.Document:
        return dom.parse(
            '<body style="margin:0">'
            + "<table><tr><td>" * n
            + "leaf"
            + "</td></tr></table>" * n
            + "</body>"
        )

    small_doc = make_doc(1_000)
    large_doc = make_doc(4_000)

    def run(doc: dom.Document) -> None:
        renderer.Page(doc).layout(width=400.0)

    small_t, large_t = _best_times(run, small_doc, large_doc)
    assert large_t < small_t * 8.0, (
        f"4x nested tables took {large_t / small_t:.2f}x as long"
    )
    grid = renderer.TextBackend(columns=40).render(renderer.Page(make_doc(10_000)))
    assert "leaf" in grid.to_string()


@pytest.mark.slow
def test_2000_rows_colspan_1000_and_1000_cells_rowspan_65534_bounded() -> None:
    t0 = time.monotonic()
    rows_cs = '<tr><td colspan="1000">x</td></tr>' * 2_000
    doc_cs = dom.parse(f'<body style="margin:0"><table>{rows_cs}</table></body>')
    p_cs = renderer.Page(doc_cs)
    p_cs.layout(width=400.0)
    p_cs.display_list(width=400.0)

    cells_rs = '<td rowspan="65534">y</td>' * 1_000
    doc_rs = dom.parse(
        f'<body style="margin:0"><table><tr>{cells_rs}</tr><tr><td>z</td></tr></table></body>'
    )
    p_rs = renderer.Page(doc_rs)
    p_rs.layout(width=400.0)
    p_rs.display_list(width=400.0)
    assert time.monotonic() - t0 < 5.0


@pytest.mark.slow
def test_10000_table_cells_random_spans_linear() -> None:
    def make_doc(n: int) -> dom.Document:
        rng = random.Random(20261212)
        rows = []
        count = 0
        while count < n:
            row_cells = []
            for _ in range(5):
                if count >= n:
                    break
                cs = rng.randint(1, 5)
                rs = rng.randint(1, 5)
                row_cells.append(f'<td colspan="{cs}" rowspan="{rs}">c</td>')
                count += 1
            rows.append(f"<tr>{''.join(row_cells)}</tr>")
        return dom.parse(
            f'<body style="margin:0"><table>{"".join(rows)}</table></body>'
        )

    small_doc = make_doc(1_000)
    large_doc = make_doc(4_000)

    def run(doc: dom.Document) -> None:
        page = renderer.Page(doc)
        page.layout(width=400.0)
        page.display_list(width=400.0)

    small_t, large_t = _best_times(run, small_doc, large_doc)
    assert large_t < small_t * 8.0, (
        f"4x random-span table took {large_t / small_t:.2f}x as long"
    )
    run(make_doc(10_000))


def test_hostile_table_values_bounded_and_finite() -> None:
    import math

    html = """
    <body style="margin:0">
      <table width="100000000" style="border-spacing: 1e9px;">
        <tr style="height: 1e9px;">
          <td style="width: 1e9px;">big</td>
        </tr>
      </table>
      <table style="border-collapse: collapse; border: 1e9px solid #000;">
        <tr><td style="border: 1e9px solid #f00;">huge-border</td></tr>
      </table>
    </body>
    """
    t0 = time.monotonic()
    page = renderer.Page(dom.parse(html), viewport_width=200.0, viewport_height=200.0)
    root = page.layout(width=200.0)
    stack = [root]
    while stack:
        box = stack.pop()
        bb = box.border_box
        assert all(math.isfinite(v) for v in (bb.x, bb.y, bb.width, bb.height))
        if hasattr(box, "children"):
            stack.extend(box.children)
    buf = renderer.RasterBackend(200, 200)
    page.paint(buf)
    grid = renderer.TextBackend(
        columns=40, max_rows=200, max_width=200, max_cells=10_000
    ).render(page)
    elapsed = time.monotonic() - t0
    assert elapsed < 2.0
    assert grid.truncated is True
    assert len(grid.rows) <= 200


@pytest.mark.slow
@pytest.mark.parametrize("flow", ["row", "row dense"])
def test_grid_auto_placed_items_scale_linearly(flow: str) -> None:
    def make_doc(n: int) -> dom.Document:
        items = "".join(f"<div>{i}</div>" for i in range(n))
        return dom.parse(
            f'<body style="margin:0"><div style="display:grid;grid-template-columns:repeat(3,1fr);grid-auto-flow:{flow}">{items}</div></body>'
        )

    small_doc = make_doc(1_000)
    large_doc = make_doc(4_000)

    def run(doc: dom.Document) -> None:
        page = renderer.Page(doc)
        page.layout(width=300.0)
        page.display_list(width=300.0)

    small_t, large_t = _best_times(run, small_doc, large_doc)
    assert large_t < small_t * 8.0, (
        f"4x grid ({flow}) took {large_t / small_t:.2f}x as long"
    )
    run(make_doc(10_000))


@pytest.mark.slow
def test_grid_auto_fill_scales_linearly() -> None:
    def make_doc(n: int) -> dom.Document:
        items = "".join(f"<div>{i}</div>" for i in range(n))
        return dom.parse(
            f'<body style="margin:0"><div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(100px,1fr))">{items}</div></body>'
        )

    small_doc = make_doc(1_000)
    large_doc = make_doc(4_000)

    def run(doc: dom.Document) -> None:
        page = renderer.Page(doc)
        page.layout(width=500.0)
        page.display_list(width=500.0)

    small_t, large_t = _best_times(run, small_doc, large_doc)
    assert large_t < small_t * 8.0, (
        f"4x auto-fill grid took {large_t / small_t:.2f}x as long"
    )
    run(make_doc(10_000))


@pytest.mark.slow
def test_nested_grids_scale_linearly() -> None:
    def make_doc(n: int) -> dom.Document:
        open_tags = '<div style="display:grid;grid-template-columns:1fr">' * n
        close_tags = "</div>" * n
        return dom.parse(f'<body style="margin:0">{open_tags}leaf{close_tags}</body>')

    small_doc = make_doc(1_000)
    large_doc = make_doc(4_000)

    def run(doc: dom.Document) -> None:
        page = renderer.Page(doc)
        page.layout(width=400.0)
        page.display_list(width=400.0)

    small_t, large_t = _best_times(run, small_doc, large_doc)
    assert large_t < small_t * 8.0, (
        f"4x nested grids took {large_t / small_t:.2f}x as long"
    )
    run(make_doc(10_000))


@pytest.mark.slow
def test_grid_random_spans_and_order_scale_linearly() -> None:
    import random

    def make_doc(n: int) -> dom.Document:
        rng = random.Random(20261211)
        items = []
        for _ in range(n):
            cs = rng.randint(1, 5)
            rs = rng.randint(1, 5)
            ord_v = rng.randint(-50, 50)
            items.append(
                f'<div style="grid-column:span {cs};grid-row:span {rs};order:{ord_v}">c</div>'
            )
        return dom.parse(
            f'<body style="margin:0"><div style="display:grid;grid-template-columns:repeat(8,1fr)">{"".join(items)}</div></body>'
        )

    small_doc = make_doc(1_000)
    large_doc = make_doc(4_000)

    def run(doc: dom.Document) -> None:
        page = renderer.Page(doc)
        page.layout(width=400.0)
        page.display_list(width=400.0)

    small_t, large_t = _best_times(run, small_doc, large_doc)
    assert large_t < small_t * 8.0, (
        f"4x random-span/order grid took {large_t / small_t:.2f}x as long"
    )
    run(make_doc(10_000))


def test_grid_1000_full_span_items_in_1000_cols() -> None:
    items = "".join('<div style="grid-column:1 / -1">x</div>' for _ in range(1_000))
    doc = dom.parse(
        f'<body style="margin:0"><div style="display:grid;grid-template-columns:repeat(1000,1fr)">{items}</div></body>'
    )
    t0 = time.monotonic()
    page = renderer.Page(doc)
    page.layout(width=1000.0)
    page.display_list(width=1000.0)
    assert time.monotonic() - t0 < 2.0


def test_hostile_grid_values_bounded_and_finite() -> None:
    import math

    html = """
    <body style="margin:0">
      <div style="display:grid;grid-template-columns:repeat(100000, 1px);grid-auto-rows:1e9px;gap:1e9px">
        <div style="grid-row:100000;grid-column:-100000 / 100000">a</div>
        <div style="grid-area:1 / 1 / 10001 / 10001">b</div>
        <div style="grid-column:span 100000">c</div>
      </div>
      <div style="display:grid;grid-template-columns:1e9px 1e300fr 1e-300fr">
        <div>d</div><div>e</div><div>f</div>
      </div>
      <div style="display:grid;grid-template-columns:repeat(auto-fill, 0.001px);width:200px">
        <div>g</div>
      </div>
    </body>
    """
    t0 = time.monotonic()
    page = renderer.Page(dom.parse(html), viewport_width=200.0, viewport_height=200.0)
    root = page.layout(width=200.0)
    stack = [root]
    while stack:
        box = stack.pop()
        bb = box.border_box
        assert all(math.isfinite(v) for v in (bb.x, bb.y, bb.width, bb.height))
        if hasattr(box, "children"):
            stack.extend(box.children)
    buf = renderer.RasterBackend(200, 200)
    page.paint(buf)
    grid = renderer.TextBackend(
        columns=40, max_rows=200, max_width=200, max_cells=10_000
    ).render(page)
    elapsed = time.monotonic() - t0
    assert elapsed < 3.0
    assert len(grid.rows) <= 200


def _grid_scaling(make_html, small_n: int, large_n: int, label: str, width=400.0):
    def make_doc(n: int) -> dom.Document:
        return dom.parse(f'<body style="margin:0">{make_html(n)}</body>')

    small_doc = make_doc(small_n)
    large_doc = make_doc(large_n)

    def run(doc: dom.Document) -> None:
        page = renderer.Page(doc)
        page.layout(width=width)
        page.display_list(width=width)

    small_t, large_t = _best_times(run, small_doc, large_doc, runs=3)
    assert large_t < small_t * 8.0, f"4x {label} took {large_t / small_t:.2f}x as long"


@pytest.mark.slow
@pytest.mark.parametrize("axis", ["row", "column"])
def test_grid_huge_spans_placement_scales_linearly(axis: str) -> None:
    # Three items spanning N lines of the primary axis in a 2-track grid.
    flow = "row" if axis == "row" else "column"
    tracks = "columns" if axis == "row" else "rows"

    def html(n: int) -> str:
        item = f'<div style="grid-{axis}:span {n}">x</div>'
        return (
            f'<div style="display:grid;grid-auto-flow:{flow};'
            f'grid-template-{tracks}:1fr 1fr">{item * 3}</div>'
        )

    _grid_scaling(lambda n: html(n), 2_500, 10_000, f"span-N ({axis})")


@pytest.mark.slow
@pytest.mark.parametrize("axis", ["row", "column"])
def test_grid_many_big_spans_placement_scales_linearly(axis: str) -> None:
    flow = "row" if axis == "row" else "column"
    tracks = "columns" if axis == "row" else "rows"

    def html(n: int) -> str:
        item = f'<div style="grid-{axis}:span 100">x</div>'
        return (
            f'<div style="display:grid;grid-auto-flow:{flow};'
            f'grid-template-{tracks}:repeat(3,1fr)">{item * n}</div>'
        )

    _grid_scaling(html, 500, 2_000, f"span-100 items ({axis})")


@pytest.mark.slow
@pytest.mark.parametrize("axis", ["row", "column"])
def test_grid_dense_locked_items_scale_linearly(axis: str) -> None:
    # Items locked to a secondary line in dense flow restart at line 0.
    flow = "row dense" if axis == "row" else "column dense"
    lock = "column" if axis == "row" else "row"

    def html(n: int) -> str:
        item = f'<div style="grid-{lock}:2">x</div>'
        return f'<div style="display:grid;grid-auto-flow:{flow}">{item * n}</div>'

    _grid_scaling(html, 1_000, 4_000, f"dense locked items ({axis})")


@pytest.mark.slow
def test_grid_dense_primary_locked_items_scale_linearly() -> None:
    def html(n: int) -> str:
        item = '<div style="grid-row:1">x</div>'
        return f'<div style="display:grid;grid-auto-flow:row dense">{item * n}</div>'

    _grid_scaling(html, 1_000, 4_000, "dense row-locked items")


def _tile_jpeg(data: bytes, copies: int) -> bytes:
    """Stack ``copies`` of a JPEG that has a restart marker after each MCU row.

    A progressive file has them in every scan, and each scan is tiled.
    """
    frame = next(i for i in (data.find(b"\xff\xc0"), data.find(b"\xff\xc2")) if i >= 0)
    height = int.from_bytes(data[frame + 5 : frame + 7], "big")
    tiled = bytearray()
    done = 0
    while (scan := data.find(b"\xff\xda", done)) >= 0:
        start = scan + 2 + int.from_bytes(data[scan + 2 : scan + 4], "big")
        end = re.compile(rb"\xff[^\x00\xd0-\xd7\xff]").search(data, start)
        assert end is not None
        intervals = re.split(rb"\xff[\xd0-\xd7]", data[start : end.start()])
        tiled += data[done:start]
        for index, interval in enumerate(intervals * copies):
            if index:
                tiled += bytes((0xFF, 0xD0 + (index - 1) % 8))
            tiled += interval
        done = end.start()
    tiled += data[done:]
    tiled[frame + 5 : frame + 7] = (height * copies).to_bytes(2, "big")
    return bytes(tiled)


@pytest.mark.slow
def test_decode_jpeg_scales_linearly_with_area() -> None:
    photo = (Path(__file__).parent / "data" / "jpeg" / "photo.jpg").read_bytes()
    small = _tile_jpeg(photo, 1)
    large = _tile_jpeg(photo, 4)
    assert renderer.decode_jpeg(large).height == 4 * renderer.decode_jpeg(small).height
    small_t, large_t = _best_times(renderer.decode_jpeg, small, large, runs=3)
    assert large_t < small_t * 6.0, (
        f"4x JPEG area decode took {large_t / small_t:.2f}x as long"
    )


@pytest.mark.slow
def test_decode_progressive_jpeg_scales_linearly_with_area() -> None:
    photo = (Path(__file__).parent / "data" / "jpeg" / "p-photo.jpg").read_bytes()
    small = _tile_jpeg(photo, 1)
    large = _tile_jpeg(photo, 4)
    assert renderer.decode_jpeg(large).height == 4 * renderer.decode_jpeg(small).height
    small_t, large_t = _best_times(renderer.decode_jpeg, small, large, runs=3)
    assert large_t < small_t * 6.0, (
        f"4x progressive JPEG area decode took {large_t / small_t:.2f}x as long"
    )


def _literal_gif(width: int, height: int, frames: int = 1) -> bytes:
    """A GIF of noise in literal codes, with a partly transparent second frame."""
    rng = random.Random(width * height)
    # With a clear code every 254 pixels all codes stay 9 bits wide.
    pixels = rng.randbytes(width * height)
    codes: list[int] = []
    for start in range(0, len(pixels), 254):
        codes.append(256)
        codes.extend(pixels[start : start + 254])
    codes.append(257)
    bits = count = 0
    stream = bytearray()
    for code in codes:
        bits |= code << count
        count += 9
        while count >= 8:
            stream.append(bits & 0xFF)
            bits >>= 8
            count -= 8
    stream.append(bits)
    size = width.to_bytes(2, "little") + height.to_bytes(2, "little")
    image = bytearray(b"," + bytes(4) + size + b"\x00\x08")
    for start in range(0, len(stream), 255):
        block = stream[start : start + 255]
        image.append(len(block))
        image += block
    image.append(0)
    control = b"!\xf9\x04\x01\x00\x00\x00\x00"
    header = b"GIF89a" + size + b"\xf7\x00\x00" + rng.randbytes(768)
    return header + bytes(image) + (control + bytes(image)) * (frames - 1) + b";"


@pytest.mark.slow
def test_decode_gif_scales_linearly_with_area() -> None:
    small = _literal_gif(256, 128, frames=2)
    large = _literal_gif(256, 512, frames=2)
    assert renderer.decode_gif(large).height == 512
    small_t, large_t = _best_times(renderer.decode_gif, small, large, runs=3)
    assert large_t < small_t * 6.0, (
        f"4x GIF area decode took {large_t / small_t:.2f}x as long"
    )


@pytest.mark.slow
def test_decode_gif_scales_linearly_with_frames() -> None:
    small = _literal_gif(16, 16, frames=500)
    large = _literal_gif(16, 16, frames=2000)
    assert len(renderer.decode_gif(large).frames) == 2000
    small_t, large_t = _best_times(renderer.decode_gif, small, large, runs=3)
    assert large_t < small_t * 6.0, (
        f"4x GIF frames took {large_t / small_t:.2f}x as long"
    )


def _riff_webp(tag: bytes, payload: bytes) -> bytes:
    body = b"WEBP" + tag + len(payload).to_bytes(4, "little") + payload
    body += bytes(len(payload) & 1)
    return b"RIFF" + len(body).to_bytes(4, "little") + body


def _noise_vp8l(width: int, height: int) -> bytes:
    """A lossless picture of two colours at random, one bit a pixel."""
    value = 0
    count = 0
    fields = [(width - 1, 14), (height - 1, 14), (0, 4), (0, 3)]
    # Green has the symbols 10 and 200, red, blue, alpha and distance one each.
    fields += [(1, 1), (1, 1), (1, 1), (10, 8), (200, 8)]
    fields += [(1, 1), (0, 1), (1, 1), (7, 8)] * 3 + [(1, 1), (0, 1), (0, 1), (0, 1)]
    for field, bits in fields:
        value |= field << count
        count += bits
    value |= random.Random(1).getrandbits(width * height) << count
    body = value.to_bytes((count + width * height + 7) // 8, "little")
    return _riff_webp(b"VP8L", b"\x2f" + body)


def _zero_vp8(width: int, height: int) -> bytes:
    """A lossy picture from partitions of zeros: every boolean reads as 0.

    That is subblock prediction in every macroblock, without coefficients.
    """
    size = width * height // 4 + 1000
    tag = (1 << 4 | size << 5).to_bytes(3, "little")
    dimensions = width.to_bytes(2, "little") + height.to_bytes(2, "little")
    return _riff_webp(b"VP8 ", tag + b"\x9d\x01\x2a" + dimensions + bytes(2 * size))


@pytest.mark.slow
@pytest.mark.parametrize("make", [_noise_vp8l, _zero_vp8], ids=["vp8l", "vp8"])
def test_decode_webp_scales_linearly_with_area(make) -> None:
    small = make(256, 128)
    large = make(256, 512)
    assert renderer.decode_webp(large).height == 512
    small_t, large_t = _best_times(renderer.decode_webp, small, large, runs=3)
    assert large_t < small_t * 6.0, (
        f"4x WebP area decode took {large_t / small_t:.2f}x as long"
    )


# --- path filling (step 6d): hostile input -----------------------------------------------
def _paint_path(path, transform=None, stroke=None, rule="nonzero", size=(1024, 768)):
    from fastenough.renderer import DisplayList, DrawPath, RasterBackend, Transform

    target = RasterBackend(*size)
    t0 = time.perf_counter()
    target.draw(
        DisplayList(
            [DrawPath(path, transform or Transform(), (0, 0, 0, 255), rule, stroke)]
        )
    )
    return target, time.perf_counter() - t0


def _inked(target) -> int:
    return sum(1 for i in range(0, len(target.rgba), 4) if target.rgba[i] != 255)


def test_non_finite_numbers_draw_nothing():
    from fastenough.renderer import Path, Stroke, Transform

    nan, inf = float("nan"), float("inf")
    for bad in (nan, inf, -inf):
        poly = Path.polygon([(0, 0), (bad, 5), (10, 10)])
        assert _inked(_paint_path(poly, size=(32, 32))[0]) == 0
        assert _inked(_paint_path(poly, stroke=Stroke(3), size=(32, 32))[0]) == 0
        assert (
            _inked(
                _paint_path(
                    Path.rect(0, 0, 9, 9), Transform(bad, 0, 0, 1, 0, 0), size=(32, 32)
                )[0]
            )
            == 0
        )
        assert (
            _inked(
                _paint_path(
                    Path.rect(0, 0, 9, 9), Transform(1, 0, 0, 1, bad, 0), size=(32, 32)
                )[0]
            )
            == 0
        )
        assert (
            _inked(
                _paint_path(Path.rect(0, 0, 9, 9), stroke=Stroke(bad), size=(32, 32))[0]
            )
            == 0
        )
        assert (
            _inked(
                _paint_path(
                    Path.rect(0, 0, 9, 9),
                    stroke=Stroke(2, dashes=(bad, 1)),
                    size=(32, 32),
                )[0]
            )
            > 0
        )


def test_huge_coordinates_and_singular_transforms_are_fast_and_safe():
    from fastenough.renderer import Path, Stroke, Transform

    tri = Path.polygon([(0, 0), (1e30, 1e30), (-1e30, 5e29)])
    target, dt = _paint_path(tri, size=(256, 256))
    assert dt < 2.0
    assert _inked(target) > 0
    _, dt = _paint_path(
        Path.polygon([(0, 0), (1e30, 1e29), (100, 200)], closed=False),
        stroke=Stroke(4, cap="round"),
        size=(256, 256),
    )
    assert dt < 3.0
    _, dt = _paint_path(
        Path.rect(0, 0, 1e300, 1e300),
        Transform(1e300, 0, 0, 1e300, 0, 0),
        size=(64, 64),
    )
    assert dt < 2.0
    for t in (
        Transform(1, 1, 1, 1, 0, 0),
        Transform(0, 0, 0, 0, 5, 5),
        Transform(1e-200, 0, 0, 1e-200, 0, 0),
    ):
        for stroke in (None, Stroke(3)):
            target, dt = _paint_path(Path.rect(0, 0, 50, 50), t, stroke, size=(64, 64))
            assert dt < 1.0
    assert (
        _inked(
            _paint_path(
                Path.rect(0, 0, 50, 50), Transform(1, 1, 1, 1, 0, 0), size=(64, 64)
            )[0]
        )
        == 0
    )


@pytest.mark.slow
def test_a_million_segment_path_takes_linear_time():
    from fastenough.renderer import Path

    n = 1_000_000
    coords = [800.0, 380.0]
    for i in range(n):
        a = i / n * 2 * math.pi
        r = 300 * (1 + 0.1 * math.sin(a * 50))
        coords += (500 + r * math.cos(a), 380 + r * math.sin(a))
    ring = Path(bytes([0]) + bytes([1]) * n, coords)
    del coords
    for rule in ("nonzero", "evenodd"):
        target, dt = _paint_path(ring, rule=rule)
        assert dt < 40.0
        assert _inked(target) > 100_000


@pytest.mark.slow
def test_a_stroke_of_a_hundred_thousand_segments():
    from fastenough.renderer import Path, Stroke

    rng = random.Random(3)
    n = 100_000
    coords = []
    for _ in range(n + 1):
        coords += (rng.uniform(0, 1000), rng.uniform(0, 700))
    _, dt = _paint_path(Path(bytes([0]) + bytes([1]) * n, coords), stroke=Stroke(2))
    assert dt < 40.0


def test_tiny_dashes_on_a_huge_line_are_capped_and_only_the_visible_part_is_dashed():
    from fastenough.renderer import Path, Stroke

    line = Path.polygon([(0, 10), (1e9, 10)], closed=False)
    _, dt = _paint_path(line, stroke=Stroke(3, dashes=(1e-9, 1e-9)), size=(128, 64))
    assert dt < 3.0
    target, dt = _paint_path(line, stroke=Stroke(3, dashes=(5, 5)), size=(128, 64))
    assert dt < 1.0
    assert 0 < _inked(target) < 128 * 3
    _, dt = _paint_path(
        Path.polygon([(0, 10), (1e300, 10)], closed=False),
        stroke=Stroke(3, dashes=(5, 5)),
        size=(128, 64),
    )
    assert dt < 1.0


def test_a_huge_stroke_width_and_a_huge_circle():
    from fastenough.renderer import Path, Stroke, Transform

    tri = Path.polygon([(100, 100), (200, 300), (300, 120)], closed=False)
    for join in ("miter", "round", "bevel"):
        target, dt = _paint_path(
            tri,
            stroke=Stroke(1e9, join=join, cap="round", miter_limit=1e9),
            size=(256, 256),
        )
        assert dt < 2.0
        assert _inked(target) == 256 * 256
    _, dt = _paint_path(
        Path.ellipse(0, 0, 1e8), Transform.translate(500, -1e8 + 300), size=(1024, 768)
    )
    assert dt < 2.0
    _, dt = _paint_path(
        Path.ellipse(0, 0, 1e8),
        Transform.translate(500, -1e8 + 300),
        Stroke(5, dashes=(7, 3)),
        size=(1024, 768),
    )
    assert dt < 5.0


@pytest.mark.slow
def test_thousands_of_overlapping_subpaths_in_one_place():
    from fastenough.renderer import Path, Stroke

    verbs, coords = bytearray(), []
    for i in range(5000):
        verbs += bytes([0, 1, 1, 4])
        coords += [100, 100, 300 + (i % 7), 120, 200, 300 + (i % 5)]
    tris = Path(bytes(verbs), coords)
    target, dt = _paint_path(tris, size=(512, 512))
    assert dt < 30.0
    assert _inked(target) > 10_000
    _, dt = _paint_path(tris, stroke=Stroke(3, join="round"), size=(512, 512))
    assert dt < 30.0


def test_work_outside_the_clip_costs_next_to_nothing():
    from fastenough.renderer import Path, Stroke, Transform

    for stroke in (None, Stroke(2, join="miter", miter_limit=1e9, dashes=(1, 1))):
        icon = Path.ellipse(10, 10, 8)
        best = min(
            _paint_path(icon, Transform.translate(0, 100_000), stroke, size=(64, 64))[1]
            for _ in range(3)
        )
        assert best < 0.02
    big = Path.polygon([(i, (i * 37) % 11) for i in range(100_000)])
    _, dt = _paint_path(big, Transform.translate(0, 1e6), size=(64, 64))
    assert dt < 3.0  # the bounding box is the one pass over the numbers


def test_the_edge_and_work_limits_cut_a_shape_off_instead_of_failing(monkeypatch):
    from fastenough.renderer import (
        BuiltinPathRasterizer,
        DisplayList,
        DrawPath,
        Path,
        RasterBackend,
        Transform,
    )
    from fastenough.renderer.vector import fill

    zigzag = Path.polygon([(i % 50, (i * 7) % 60) for i in range(2000)])

    def inked() -> int:
        target = RasterBackend(
            64, 64, path_rasterizer=BuiltinPathRasterizer(cache_bytes=0)
        )
        target.draw(DisplayList([DrawPath(zigzag, Transform(), (0, 0, 0, 255))]))
        return _inked(target)

    whole = inked()
    monkeypatch.setattr(fill, "MAX_EDGES", 50)
    few_edges = inked()
    monkeypatch.undo()
    monkeypatch.setattr(fill, "MAX_WORK", 2000)
    little_work = inked()
    assert 0 < few_edges < whole
    assert 0 < little_work < whole


def test_stroke_stops_building_pieces_once_the_edges_are_full(monkeypatch):
    # 200,000 wide round joins used to take minutes: the stroker kept computing
    # joins after MAX_EDGES had been reached, only for each edge to be dropped.
    from fastenough.renderer.vector import fill
    from fastenough.renderer.vector.fill import EdgeBuilder
    from fastenough.renderer.vector.stroke import stroke_edges

    monkeypatch.setattr(fill, "MAX_EDGES", 20_000)
    rng = random.Random(1)
    b = renderer.PathBuilder().move_to(500, 500)
    for _ in range(200_000):
        b.line_to(rng.uniform(0, 1000), rng.uniform(0, 1000))
    path = b.build()
    eb = EdgeBuilder(1000, 1000)
    t0 = time.perf_counter()
    stroke_edges(
        path,
        1.0,
        0.0,
        0.0,
        1.0,
        0,
        0,
        eb,
        renderer.Stroke(300, join="round", cap="round"),
        0.02,
        None,
    )
    assert time.perf_counter() - t0 < 5.0
    assert eb.full
    assert len(eb.yt) == 20_000


def test_dash_values_whose_sum_overflows_draw_a_solid_line():
    from fastenough.renderer import Path, Stroke

    huge = Stroke(4, dashes=(1e308, 1e308))
    assert huge.dash_pattern() is None
    assert Stroke(4, dashes=(1e308,)).dash_pattern() is None
    rect = Path.rect(8, 8, 40, 40)
    solid, _ = _paint_path(rect, stroke=Stroke(4), size=(64, 64))
    dashed, _ = _paint_path(rect, stroke=huge, size=(64, 64))
    assert dashed.rgba == solid.rgba


def test_an_infinite_miter_limit_still_draws():
    from fastenough.renderer import Path, PathBuilder, Stroke

    # A square's corners have a miter ratio of sqrt(2), under any limit >= 4,
    # so an infinite limit draws exactly what the default does.
    square = Path.rect(10, 10, 40, 40)
    default, _ = _paint_path(square, stroke=Stroke(4), size=(64, 64))
    inf, _ = _paint_path(
        square, stroke=Stroke(4, miter_limit=float("inf")), size=(64, 64)
    )
    assert _inked(default) > 0
    assert inf.rgba == default.rgba
    # A 2 degree spike: ratio 1 / sin(1 deg) = 57.3, so any limit above that
    # draws the same miter, about 115 px past the vertex at x = 100.
    th = math.radians(2.0)
    spike = (
        PathBuilder()
        .move_to(0, 50)
        .line_to(100, 50)
        .line_to(0, 50 + 100 * math.tan(th))
        .build()
    )
    big, _ = _paint_path(spike, stroke=Stroke(4, miter_limit=1e300), size=(400, 100))
    inf, _ = _paint_path(
        spike, stroke=Stroke(4, miter_limit=float("inf")), size=(400, 100)
    )
    assert inf.rgba == big.rgba
    # 50 px past the vertex the tip is centred near y = 50.9, about 1.1 px each
    # side; it ends near x = 214.6, centred near y = 52.
    assert inf.rgba[(50 * 400 + 150) * 4] != 255
    assert inf.rgba[(51 * 400 + 230) * 4] == 255
    assert inf.rgba[(52 * 400 + 230) * 4] == 255


# --- borders, radii and outlines (step 6d-2a): hostile input ------------------------------
def _paint_page(body: str, size=(1024, 768)) -> float:
    doc = dom.parse("<!DOCTYPE html><style>body{margin:0}</style>" + body)
    page = renderer.Page(doc, viewport_width=float(size[0]))
    target = renderer.RasterBackend(*size)
    t0 = time.perf_counter()
    page.paint(target)
    return time.perf_counter() - t0


@pytest.mark.parametrize(
    "css",
    [
        "width:100px;height:100px;background:red;border-radius:1e9px",
        "width:100px;height:1e9px;background:red;border:5px solid;border-radius:40px",
        "width:1e9px;height:1e9px;background:red;border-radius:50%",
        "width:1e9px;height:1e9px;border:8px dotted;border-radius:1e9px",
        "width:1e9px;height:100px;border:1e9px solid red",
        "width:100px;height:100px;border:1e9px dotted red",
        "width:100px;height:100px;border:1e9px double red;border-radius:1e9px",
        "width:100px;height:100px;border:1e9px groove red",
        "width:100px;height:100px;outline:1e9px dashed red",
        "width:100px;height:100px;outline:5px solid red;outline-offset:1e9px",
        "width:100px;height:100px;outline:5px dotted red;outline-offset:-1e9px",
        "width:100px;height:100px;outline:auto;outline-offset:1e9px;border-radius:9px",
    ]
    + [
        f"width:1e9px;height:30px;border:{width}px {style} red"
        for style in ("dotted", "dashed")
        for width in (1, 3, 9)
    ],
)
def test_huge_borders_radii_and_outlines(css: str) -> None:
    assert _paint_page(f'<div style="{css}"></div>') < 5.0


@pytest.mark.slow
def test_10000_nested_rounded_dotted_borders() -> None:
    style = (
        "<style>div{border:1px dotted red;border-radius:8px;outline:1px solid}</style>"
    )
    assert _paint_page(style + "<div>" * 10_000 + "</div>" * 10_000) < 90.0


def test_10000_nested_clipped_outlines_stay_linear() -> None:
    body = "<style>div{overflow:hidden;position:relative;outline:1px solid red}</style>"
    body += "<div>" * 5_000 + "x" + "</div>" * 5_000
    doc = dom.parse(body)
    t0 = time.perf_counter()
    commands = renderer.Page(doc).display_list()
    assert time.perf_counter() - t0 < 10.0
    assert len(commands) < 60_000


_HUGE_BOX = "width:100px;height:100px;"
_MANY = ",".join(f"{i % 50}px 2px {i % 20}px red" for i in range(10_000))
_STOPS = ",".join(["red,blue"] * 5_000)


@pytest.mark.slow
@pytest.mark.parametrize(
    "style",
    [
        _HUGE_BOX + "box-shadow:0 0 1e9px black",
        _HUGE_BOX + "box-shadow:0 0 4px 1e9px black,inset 0 0 4px 1e9px red",
        _HUGE_BOX + "box-shadow:0 0 4px -1e9px black,inset 0 0 4px -1e9px red",
        _HUGE_BOX + "box-shadow:1e9px 1e9px 4px red,inset -1e9px 1e9px 4px red",
        _HUGE_BOX + "border-radius:9px;box-shadow:" + _MANY,
        _HUGE_BOX + "box-shadow:" + ",".join(["1px 1px 1e9px red"] * 100),
        (
            "width:1e9px;height:1e9px;border-radius:1e9px;"
            "box-shadow:0 0 1e9px red,inset 0 0 1e9px red"
        ),
        _HUGE_BOX + f"background:linear-gradient(45deg,{_STOPS})",
        _HUGE_BOX + f"background:radial-gradient({_STOPS})",
        _HUGE_BOX + "background:repeating-linear-gradient(45deg,red,blue 1e-9px),"
        "repeating-radial-gradient(red,blue 1e-9px),"
        "repeating-conic-gradient(red,blue 1e-9deg)",
        _HUGE_BOX + "background:linear-gradient(33deg,red,blue);"
        "background-size:1e9px 1e9px",
        _HUGE_BOX + "background:radial-gradient(circle 1e9px,red,blue),"
        "radial-gradient(circle 0px,red,blue)",
        "width:1e9px;height:1e9px;background:conic-gradient(red,blue)",
    ],
    ids=[
        "blur",
        "spread",
        "negative-spread",
        "offset",
        "10000-shadows",
        "100-huge-shadows",
        "huge-box",
        "linear-stops",
        "radial-stops",
        "tiny-period",
        "huge-tile",
        "radial-sizes",
        "huge-canvas",
    ],
)
def test_hostile_gradients_and_shadows_are_bounded(style: str) -> None:
    t0 = time.perf_counter()
    page = renderer.Page(
        dom.parse(f"<div style='{style}'>x</div>"),
        viewport_width=400,
        viewport_height=300,
    )
    page.paint(renderer.RasterBackend(400, 300))
    assert time.perf_counter() - t0 < 60.0


@pytest.mark.slow
@pytest.mark.parametrize(
    "shadow",
    [
        "0 0 1e9px black",
        ",".join(["0 0 3px red"] * 10_000),
        "1e9px 1e9px 3px red,-1e9px 0 1e9px red",
    ],
    ids=["huge-blur", "10000-shadows", "huge-offset"],
)
def test_hostile_text_shadows_on_a_long_paragraph(shadow: str) -> None:
    t0 = time.perf_counter()
    page = renderer.Page(
        dom.parse(f"<p style='text-shadow:{shadow}'>{'word ' * 3000}</p>"),
        viewport_width=400,
        viewport_height=300,
    )
    page.paint(renderer.RasterBackend(400, 300))
    # 10,000 shadows over 3,000 words take about a minute: the bound
    # catches a hang, not ordinary slowness.
    assert time.perf_counter() - t0 < 120.0


@pytest.mark.slow
def test_nested_clipped_text_is_bounded() -> None:
    t0 = time.perf_counter()
    open_tag = "<div style='background:red;background-clip:text'>x "
    page = renderer.Page(dom.parse(open_tag * 2000), viewport_width=400)
    page.paint(renderer.RasterBackend(400, 300))
    assert time.perf_counter() - t0 < 60.0


@pytest.mark.parametrize(
    "color",
    [
        "red",
        "transparent",
        "currentcolor",
        "#abcd",
        "hsl(1 2% 3%)",
        "hwb(1 2% 3%)",
        "lab(50 1 2)",
        "lch(50 1 2)",
        "oklab(0.5 0.1 0.1)",
        "oklch(0.5 0.1 2)",
        "color(display-p3 1 0 none)",
        "color-mix(in oklab, red, currentcolor)",
        "rgb(from red r g b)",
        "contrast-color(red)",
        "light-dark(red, blue)",
    ],
)
def test_text_fill_color_takes_every_colour_syntax(color: str) -> None:
    html = f"<div style='-webkit-text-fill-color:{color};text-shadow:1px 1px'>a"
    page = renderer.Page(dom.parse(html))
    page.paint(renderer.RasterBackend(40, 20))
    renderer.TextBackend().render(page)


def test_thin_huge_conic_tile_is_computed_once_per_visible_part() -> None:
    """A conic tile of 1e9px by 3px at -5e8px is a hundred tiles in the
    viewport, all showing the same 400 by 3 pixels; they used to be computed
    one by one (4 to 7 s) and take a tenth of a second now."""
    html = (
        "<body style='margin:0'><div style='width:400px;height:300px;"
        "background:conic-gradient(red,blue,red) -5e8px 0 / 1e9px 3px repeat'></div>"
    )
    page = renderer.Page(dom.parse(html), viewport_width=400, viewport_height=300)
    target = renderer.RasterBackend(400, 300)
    t0 = time.perf_counter()
    page.paint(target)
    assert time.perf_counter() - t0 < 2.0
    rows = [bytes(target.rgba[y * 1600 : (y + 1) * 1600]) for y in (0, 3, 150)]
    assert rows[0] == rows[1] == rows[2]  # every tile row shows the same part


# -- layers (step 6d-2c) -----------------------------------------------------


def _nested(depth: int, style: str) -> str:
    return f"<div style='{style}'>" * depth + "x" + "</div>" * depth


_LAYER_CASES = {
    "10000-opacity": _nested(
        10_000, "opacity:.99;background:rgba(0,0,255,.1);padding:1px"
    ),
    "10000-rounded-clips": _nested(
        10_000, "overflow:hidden;border-radius:8px;background:#fdd;padding:1px"
    ),
    "huge-rounded-clip": (
        "<div style='width:1e9px;height:1e9px;overflow:hidden;border-radius:1e9px;"
        "background:red'><div style='width:1e9px;height:1e9px;background:blue'></div></div>"
    ),
    "huge-group": (
        "<div style='width:300px;height:1e9px;opacity:.5;background:red'>"
        "<div style='width:100px;height:1e9px;background:blue'></div></div>"
    ),
    "huge-nested-groups": _nested(
        50, "opacity:.5;width:1e9px;height:1e9px;background:red"
    ),
}


@pytest.mark.slow
@pytest.mark.parametrize("name", list(_LAYER_CASES))
def test_hostile_layers_are_bounded_in_time_and_memory(name: str) -> None:
    import tracemalloc

    html = _LAYER_CASES[name]
    # Memory is watched where layers are made (it slows a run down a lot).
    watch = "opacity" in name or "group" in name

    page = renderer.Page(
        dom.parse(f"<body style='margin:0'>{html}"),
        viewport_width=200,
        viewport_height=150,
    )
    target = renderer.RasterBackend(200, 150)
    if watch:
        tracemalloc.start()
    t0 = time.perf_counter()
    try:
        page.paint(target)
        peak = tracemalloc.get_traced_memory()[1] if watch else 0
    finally:
        if watch:
            tracemalloc.stop()
    # The ten thousand groups take 46 s here, the others at most 4 s.
    assert time.perf_counter() - t0 < (100.0 if name == "10000-opacity" else 25.0)
    # Layers are kept to 24M pixels (96MB) alive at once; the rest is the page.
    assert peak < 600 * 1024 * 1024


def _transformed(value: str, extra: str = "") -> str:
    return (
        "<div style='width:200px;height:100px;background:red;"
        f"{extra}transform:{value}'>hello</div>"
    )


_TRANSFORM_CASES = {
    "10000-rotations": _nested(10_000, "transform:rotate(1deg)"),
    "50-rotations-300": _nested(
        50, "width:300px;height:300px;background:red;transform:rotate(1deg)"
    ),
    "10000-translations": _nested(10_000, "transform:translate(1px)"),
    "10000-painted-rotations": _nested(
        10_000, "transform:rotate(1deg);background:rgba(0,0,255,.1);padding:1px"
    ),
    **{
        value: _transformed(value)
        for value in (
            "scale(1e9)",
            "scale(1e-9)",
            "scale(0)",
            "scale(1e9, 1)",
            "scale(1e-7, 1)",
            "translate(1e9px)",
            "rotate(1e9deg)",
            "skew(89.9999deg)",
            "matrix(1e300,1e300,1e300,1e300,1e300,1e300)",
            "matrix(1e300,0,0,1e300,0,0)",
            "matrix(1e-300,0,0,1e-300,0,0)",
            "matrix(0,0,0,0,0,0)",
            "matrix(1e8,1e8,-1e8,1e8,0,0)",
        )
    },
    "10000-functions": _transformed("rotate(1deg) translate(1px) " * 5000),
    "huge-turned-box": (
        "<div style='width:1e9px;height:1e9px;transform:rotate(30deg);"
        "background:red;border:5px dashed blue;border-radius:1e8px'></div>"
    ),
    "huge-effects": _transformed(
        "rotate(20deg) scale(1000)",
        "box-shadow:0 0 30px black;border:2px dashed black;border-radius:20px;"
        "background:linear-gradient(red,blue);",
    ),
    "huge-tiles": _transformed(
        "rotate(20deg) scale(1000)",
        "background:url(data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAA"
        "fFcSJAAAADUlEQVR4nGP4z8DwHwAFAAH/iZk9HQAAAABJRU5ErkJggg==);",
    ),
    "500-turned-groups": _nested(
        500,
        "transform:rotate(3deg);opacity:.9;overflow:hidden;border-radius:6px;"
        "background:#9cf;padding:1px",
    ),
    "2000-scaled": "".join(
        "<div style='transform:rotate(30deg) scale(30);width:100px;height:20px;"
        f"background:red'>a{i}</div>"
        for i in range(2000)
    ),
}
# Seconds at 1024 by 768 on an idle machine: about 16 for the ten thousand
# painted rotations, 14 for the 2000 scaled boxes, 10 for the 500 groups, and
# under 4 for every other case.
_SLOW_TRANSFORMS = {"10000-painted-rotations", "2000-scaled", "500-turned-groups"}


@pytest.mark.slow
@pytest.mark.parametrize("size", [(200, 150), (1024, 768)], ids=["small", "large"])
@pytest.mark.parametrize("name", list(_TRANSFORM_CASES))
def test_hostile_transforms_are_bounded_in_time(name: str, size) -> None:
    width, height = size
    t0 = time.perf_counter()
    page = renderer.Page(
        dom.parse(f"<body style='margin:0'>{_TRANSFORM_CASES[name]}"),
        viewport_width=width,
        viewport_height=height,
    )
    page.paint(renderer.RasterBackend(width, height))
    renderer.TextBackend().render(page)
    assert time.perf_counter() - t0 < (
        3.0
        if name == "50-rotations-300" and size == (1024, 768)
        else 45.0
        if name in _SLOW_TRANSFORMS
        else 15.0
    )


# Paints the page read from stdin and prints how much the peak resident size
# grew. tracemalloc made this test take over ten minutes, so the peak is
# measured by the operating system in a process of its own.
_PEAK_SCRIPT = """
import resource, sys
from fastenough import dom, renderer
page = renderer.Page(
    dom.parse(sys.stdin.read()), viewport_width=1024, viewport_height=768
)
target = renderer.RasterBackend(1024, 768)
before = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
page.paint(target)
after = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
# Kilobytes on Linux, bytes on macOS.
print((after - before) * (1 if sys.platform == "darwin" else 1024))
"""


@pytest.mark.slow
@pytest.mark.parametrize("name", ["huge-effects", "huge-tiles", "500-turned-groups"])
def test_hostile_turned_pictures_are_bounded_in_memory(name: str) -> None:
    pytest.importorskip("resource")
    import subprocess
    import sys

    proc = subprocess.run(
        [sys.executable, "-c", _PEAK_SCRIPT],
        input=f"<body style='margin:0'>{_TRANSFORM_CASES[name]}",
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert int(proc.stdout) < 600 * 1024 * 1024


_ROUNDED_BOX = "width:1000px;border-radius:8px;overflow:hidden"
_CHILD = "<div style='position:relative;height:5px;background:#369'></div>"


@pytest.mark.slow
@pytest.mark.parametrize(
    ("html", "height", "limit"),
    [
        # 17.9 s before the corners alone were looked at (0.2 s now).
        (f"<div style='{_ROUNDED_BOX}'>{_CHILD * 2000}</div>", 10001, 4.0),
        # Over 70 s before (3 s now).
        (
            "<div style='position:relative;overflow:hidden;border-radius:8px'>" * 200
            + _CHILD * 2000
            + "</div>" * 200,
            768,
            30.0,
        ),
    ],
    ids=["2000-children", "200-nested"],
)
def test_many_positioned_boxes_in_rounded_clips_are_quick(html, height, limit) -> None:
    page = renderer.Page(
        dom.parse(f"<body style='margin:0'>{html}"),
        viewport_width=1024,
        viewport_height=height,
    )
    page.layout()
    target = renderer.RasterBackend(1024, height)
    t0 = time.perf_counter()
    page.paint(target)
    assert time.perf_counter() - t0 < limit
    assert bytes(target.rgba[1024 * 4 * 2 + 500 * 4 :][:3]) == bytes((0x33, 0x66, 0x99))


@pytest.mark.slow
def test_hostile_content_and_marker_images_are_bounded() -> None:
    import base64

    def png_data(r: int, g: int, b: int) -> str:
        raw = renderer.encode_png(2, 2, bytes((r, g, b, 255)) * 4)
        return "data:image/png;base64," + base64.b64encode(raw).decode("ascii")

    # 2,000 list items with 2,000 distinct data: URLs.
    lis_diff = "".join(
        f"<li style='list-style-image:url({png_data(i & 255, (i >> 8) & 255, 0)})'>x"
        for i in range(2_000)
    )
    t0 = time.perf_counter()
    p1 = renderer.Page(
        dom.parse(f"<body style='margin:0'><ul>{lis_diff}</ul>"),
        viewport_width=1024,
        viewport_height=768,
    )
    p1.paint(renderer.RasterBackend(1024, 768))
    assert time.perf_counter() - t0 < 12.0

    # 2,000 list items with the same data: URL.
    same_url = png_data(255, 0, 0)
    lis_same = (
        f"<style>li{{list-style-image:url({same_url})}}</style>"
        + "<ul>"
        + "<li>x" * 2_000
        + "</ul>"
    )
    t0 = time.perf_counter()
    p2 = renderer.Page(
        dom.parse(f"<body style='margin:0'>{lis_same}"),
        viewport_width=1024,
        viewport_height=768,
    )
    p2.paint(renderer.RasterBackend(1024, 768))
    assert time.perf_counter() - t0 < 4.0

    # 2,000 different failing URLs: loader is called once per URL.
    calls: dict[str, int] = {}

    def failing_loader(u: str) -> None:
        calls[u] = calls.get(u, 0) + 1

    lis_fail = "".join(
        f"<li style='list-style-image:url(https://ex.test/{i}.png)'>x"
        for i in range(2_000)
    )
    t0 = time.perf_counter()
    p3 = renderer.Page(
        dom.parse(f"<body style='margin:0'><ul>{lis_fail}</ul>"),
        viewport_width=1024,
        viewport_height=768,
        loader=failing_loader,
    )
    p3.paint(renderer.RasterBackend(1024, 768))
    assert len(calls) == 2_000
    assert all(c == 1 for c in calls.values())
    assert time.perf_counter() - t0 < 12.0

    # One ::before with 1,000 images in its content.
    items_1000 = " ".join(f"url({same_url})" for _ in range(1000))
    t0 = time.perf_counter()
    p4 = renderer.Page(
        dom.parse(
            f"<body style='margin:0'><style>p::before{{content:{items_1000}}}</style><p></p>"
        ),
        viewport_width=1024,
        viewport_height=768,
    )
    p4.paint(renderer.RasterBackend(1024, 768))
    assert time.perf_counter() - t0 < 5.0

    # A gradient content image on a pseudo-element with width and height of 1e9px.
    t0 = time.perf_counter()
    p5 = renderer.Page(
        dom.parse(
            "<body style='margin:0'><style>p::before{display:block;width:1e9px;"
            "height:1e9px;content:linear-gradient(red,blue)}</style><p></p>"
        ),
        viewport_width=1024,
        viewport_height=768,
    )
    p5.paint(renderer.RasterBackend(1024, 768))
    assert time.perf_counter() - t0 < 5.0

    # An image-set() with 1,000 options.
    opts = ", ".join(f"url({same_url}) {i + 1}x" for i in range(1000))
    t0 = time.perf_counter()
    p6 = renderer.Page(
        dom.parse(
            f"<body style='margin:0'><style>p::before{{content:image-set({opts})}}</style><p></p>"
        ),
        viewport_width=1024,
        viewport_height=768,
    )
    p6.paint(renderer.RasterBackend(1024, 768))
    assert time.perf_counter() - t0 < 5.0


def _time_layout(html: str, width: int = 1000) -> float:
    doc = dom.parse(html)
    t0 = time.perf_counter()
    page = renderer.Page(doc, viewport_width=width, viewport_height=800)
    page.layout()
    return time.perf_counter() - t0


@pytest.mark.slow
def test_container_nested_scaling():
    def build(depth: int) -> str:
        head = (
            "<style>body{margin:0}"
            ".c{container-type:inline-size;width:90cqi;min-height:1px}"
            "@container (width > 10px){.c{padding-left:1px}}</style>"
        )
        return head + ("<div class='c'>" * depth) + ("</div>" * depth)

    t_small = _time_layout(build(200))
    t_large = _time_layout(build(4_000))
    assert t_large < max(t_small, 0.05) * 90.0
    assert t_large < 8.0


@pytest.mark.slow
def test_container_sibling_scaling():
    def build(count: int) -> str:
        head = (
            "<style>body{margin:0}"
            ".c{container-type:inline-size;width:200px}"
            ".k{width:50cqi;height:2px}"
            "@container (width > 100px){.k{height:4px}}</style>"
        )
        return head + "<div class='c'><div class='k'></div></div>" * count

    t_small = _time_layout(build(200))
    t_large = _time_layout(build(10_000))
    assert t_large < max(t_small, 0.05) * 90.0
    assert t_large < 8.0


@pytest.mark.slow
def test_container_column_flex_relayout_scaling():
    def build(count: int) -> str:
        head = (
            "<style>body{margin:0}"
            ".col{display:flex;flex-direction:column;width:300px}"
            ".item{container-type:inline-size}"
            ".k{width:50cqi;height:2px}"
            "@container (width >= 200px){.k{height:4px}}</style>"
        )
        items = "<div class='item'><div class='k'></div></div>" * count
        return f"{head}<div class='col'>{items}</div>"

    t_small = _time_layout(build(200))
    t_large = _time_layout(build(2_000))
    assert t_large < max(t_small, 0.03) * 20.0
    assert t_large < 6.0


@pytest.mark.slow
def test_container_grid_auto_rows_scaling():
    def build(count: int) -> str:
        head = (
            "<style>body{margin:0}"
            ".g{display:grid;grid-template-columns:250px;grid-auto-rows:auto}"
            ".item{container-type:inline-size}"
            ".k{width:50cqi;height:2px}"
            "@container (width >= 200px){.k{height:4px}}</style>"
        )
        items = "<div class='item'><div class='k'></div></div>" * count
        return f"{head}<div class='g'>{items}</div>"

    t_small = _time_layout(build(100))
    t_large = _time_layout(build(1_000))
    assert t_large < max(t_small, 0.03) * 20.0
    assert t_large < 6.0


def _nested_column_wrap_html(depth: int, container_css: str) -> str:
    head = (
        "<style>"
        ".f{display:flex;flex-direction:column;flex-wrap:wrap;height:400px}"
        f"{container_css}"
        ".k{width:50cqi;height:2px}"
        "</style>"
    )
    return (
        head
        + ("<div class='f'><div class='c'><div class='k'></div>" * depth)
        + ("</div></div>" * depth)
    )


@pytest.mark.slow
def test_container_nested_column_wrap_flex_scaling() -> None:
    small_doc = dom.parse(
        _nested_column_wrap_html(16, ".c{container-type:inline-size}")
    )
    large_doc = dom.parse(
        _nested_column_wrap_html(200, ".c{container-type:inline-size}")
    )

    def run(doc: dom.Document) -> None:
        renderer.Page(doc, viewport_width=800, viewport_height=600).layout()

    t_small, t_large = _best_times(run, small_doc, large_doc, runs=2)
    assert t_small < 0.5
    assert t_large < 5.0
    assert t_large < max(t_small, 0.05) * 40.0


@pytest.mark.parametrize(
    ("container_css", "max_per_container"),
    [
        (".c{container-type:inline-size}", 4),
        (".c{container-type:size;height:50%}", 2),
    ],
)
def test_container_nested_column_wrap_builds_linear(
    monkeypatch: pytest.MonkeyPatch, container_css: str, max_per_container: int
) -> None:
    from fastenough.renderer.layout import block as block_mod

    orig_build = block_mod.build_container_subtree
    counts: list[int] = []
    for depth in (4, 8, 16):
        doc = dom.parse(_nested_column_wrap_html(depth, container_css))
        calls = 0

        def counting_build(*args, **kwargs):
            nonlocal calls
            calls += 1
            return orig_build(*args, **kwargs)

        monkeypatch.setattr(block_mod, "build_container_subtree", counting_build)
        renderer.Page(doc, viewport_width=800, viewport_height=600).layout()
        counts.append(calls)
        assert calls <= max_per_container * depth
    assert counts[2] <= counts[0] * 5
