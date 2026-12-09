"""Adversarial and linear-scaling tests for ``fastenough.renderer``."""

from __future__ import annotations

import gc
import time

import pytest

from fastenough import dom, renderer


def test_deep_nesting_10000_divs() -> None:
    html = "<div>" * 10_000 + "deep" + "</div>" * 10_000
    doc = dom.parse(html)
    grid = renderer.TextBackend(columns=40).render(renderer.Page(doc))
    assert "deep" in grid.to_string()


def test_100000_word_paragraph() -> None:
    words = " ".join(["word"] * 100_000)
    doc = dom.parse(f"<p>{words}</p>")
    grid = renderer.TextBackend(columns=80).render(renderer.Page(doc))
    out = grid.to_string()
    assert out.count("word") == 100_000


def test_10000_sibling_paragraphs() -> None:
    body = "".join("<p>hi</p>" for _ in range(10_000))
    doc = dom.parse(body)
    grid = renderer.TextBackend(columns=40).render(renderer.Page(doc))
    assert grid.to_string().count("hi") == 10_000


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


def test_50000_inline_elements_without_spaces() -> None:
    body = "".join("<b>a</b>" for _ in range(50_000))
    doc = dom.parse(f"<p>{body}</p>")
    grid = renderer.TextBackend(columns=40, overflow="wrap").render(renderer.Page(doc))
    assert grid.to_string().count("a") == 50_000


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


def test_deep_nesting_10000_divs_raster() -> None:
    html = "<div>" * 10_000 + "deep" + "</div>" * 10_000
    page = renderer.Page(dom.parse(html), viewport_width=1024)
    buf = renderer.RasterBackend(1024, 768)
    page.paint(buf)
    assert len(buf.rgba) == 1024 * 768 * 4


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
