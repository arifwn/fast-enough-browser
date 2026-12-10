"""Tests for intrinsic size contributions and sizing keywords (step 2a)."""

from __future__ import annotations

import base64

import pytest

from fastenough import dom, renderer
from fastenough.renderer.fonts.bitmap import BitmapFontMeasurer
from fastenough.renderer.fonts.metrics import CellMeasurer
from fastenough.renderer.images import encode_png
from fastenough.renderer.layout.intrinsic import (
    IntrinsicSizes,
    compute_intrinsic_contribution,
    compute_intrinsic_sizes,
    resolve_fit_content,
)


def _measure_first_div(
    html: str,
    *,
    measurer: renderer.TextMeasurer | None = None,
    loader: object | None = None,
) -> tuple[IntrinsicSizes, IntrinsicSizes]:
    doc = dom.parse(f"<style>body {{ margin: 0; }}</style>{html}")
    m = CellMeasurer() if measurer is None else measurer
    page = renderer.Page(doc, measurer=m, loader=loader)  # type: ignore[arg-type]
    root = page.layout(width=640.0, measurer=m)
    target = root.children[0].children[0]
    cache: dict[int, IntrinsicSizes] = {}
    inner = compute_intrinsic_sizes(target, m, cache)
    outer = compute_intrinsic_contribution(target, m, cache)
    return inner, outer


@pytest.mark.parametrize(
    ("name", "html", "expected_min", "expected_max"),
    [
        ("plain_words", "<div>hello world</div>", 40.0, 88.0),
        ("no_break_word", "<div>superlongword</div>", 104.0, 104.0),
        (
            "nowrap",
            "<div style='white-space:nowrap'>hello world</div>",
            88.0,
            88.0,
        ),
        ("forced_br", "<div>hi<br>longestword</div>", 88.0, 88.0),
        (
            "forced_br_multi",
            "<div>one two three<br>four</div>",
            40.0,
            104.0,
        ),
        (
            "preserved_newline",
            "<div style='white-space:pre'>a b\ncdef</div>",
            32.0,
            32.0,
        ),
        (
            "hyphen_break",
            "<div>foo-bar</div>",
            32.0,
            56.0,
        ),
        (
            "soft_hyphen",
            "<div>ab\u00adcd</div>",
            24.0,
            32.0,
        ),
        (
            "zero_width_space",
            "<div>ab\u200bcd</div>",
            16.0,
            32.0,
        ),
        (
            "nested_inlines_chrome",
            "<div><span style='padding:0 8px;border-left:8px solid;margin-right:8px'>ab</span> cd</div>",
            48.0,
            72.0,
        ),
        (
            "overflow_wrap_anywhere",
            "<div style='overflow-wrap:anywhere'>hello</div>",
            8.0,
            40.0,
        ),
        (
            "overflow_wrap_break_word_does_not_shrink_min",
            "<div style='overflow-wrap:break-word'>hello</div>",
            40.0,
            40.0,
        ),
        (
            "word_break_break_all",
            "<div style='word-break:break-all'>hello</div>",
            8.0,
            40.0,
        ),
        (
            "cjk_break",
            "<div>日本語</div>",
            16.0,
            48.0,
        ),
        (
            "cjk_keep_all",
            "<div style='word-break:keep-all'>日本語</div>",
            48.0,
            48.0,
        ),
        (
            "block_children_max",
            "<div><p style='margin:0'>hi</p><p style='margin:0'>hello world</p></div>",
            40.0,
            88.0,
        ),
        (
            "text_indent",
            "<div style='text-indent:16px'>hello ab</div>",
            56.0,
            80.0,
        ),
    ],
)
def test_intrinsic_sizes_table(
    name: str,
    html: str,
    expected_min: float,
    expected_max: float,
) -> None:
    inner, _ = _measure_first_div(html)
    assert inner.min_content == expected_min, name
    assert inner.max_content == expected_max, name


def test_intrinsic_replaced_and_outer_contribution() -> None:
    png = encode_png(24, 16, b"\xff\x00\x00\xff" * (24 * 16))
    inner, outer = _measure_first_div(
        "<div style='padding:8px;margin:16px;border-left:8px solid black'>"
        "<img src='https://x/a.png'> <img src='https://x/a.png' style='width:40px'>"
        "</div>",
        loader=lambda _u: png,
    )
    assert inner == IntrinsicSizes(40.0, 72.0)
    assert outer == IntrinsicSizes(96.0, 128.0)


def test_intrinsic_replaced_auto_width_with_definite_height() -> None:
    png = encode_png(40, 20, b"\xff\x00\x00\xff" * (40 * 20))
    doc = dom.parse("<img src='https://x/a.png' style='height:32px'>")
    m = CellMeasurer()
    page = renderer.Page(doc, measurer=m, loader=lambda _u: png)
    root = page.layout(width=640.0, measurer=m)
    img_box = root.children[0].children[0]
    assert compute_intrinsic_sizes(img_box, m) == IntrinsicSizes(64.0, 64.0)


def test_intrinsic_bitmap_measurer() -> None:
    m = BitmapFontMeasurer()
    inner, _ = _measure_first_div("<div>hi there</div>", measurer=m)
    assert inner.min_content == m.measure_width(
        "there", {"font-size": 16.0, "font-weight": 400, "font-style": "normal"}
    )
    assert inner.max_content == m.measure_width(
        "hi there", {"font-size": 16.0, "font-weight": 400, "font-style": "normal"}
    )


def test_resolve_fit_content_clamping() -> None:
    intr = IntrinsicSizes(40.0, 200.0)
    assert resolve_fit_content(intr, 20.0) == 40.0
    assert resolve_fit_content(intr, 120.0) == 120.0
    assert resolve_fit_content(intr, 500.0) == 200.0


@pytest.mark.parametrize(
    ("style", "expected_w", "expected_h"),
    [
        ("width:min-content", 40.0, 32.0),
        ("width:max-content", 88.0, 16.0),
        ("width:fit-content", 88.0, 16.0),
        ("width:24px;min-width:min-content", 40.0, 32.0),
        ("width:200px;max-width:max-content", 88.0, 16.0),
        ("width:max-content;height:min-content", 88.0, 16.0),
    ],
)
def test_sizing_keywords_in_block_layout(
    style: str, expected_w: float, expected_h: float
) -> None:
    doc = dom.parse(
        f"<style>body{{margin:0}}</style><div id='t' style='{style}'>hello world</div>"
    )
    root = renderer.Page(doc).layout(width=640.0, measurer=CellMeasurer())
    t = root.children[0].children[0]
    assert t.border_box.width == expected_w
    assert t.border_box.height == expected_h


def test_fit_content_clamps_to_narrow_container() -> None:
    doc = dom.parse(
        "<style>body{margin:0}</style>"
        "<div style='width:64px'><div id='t' style='width:fit-content'>hi there</div></div>"
    )
    root = renderer.Page(doc).layout(width=640.0, measurer=CellMeasurer())
    t = root.children[0].children[0].children[0]
    assert t.border_box.width == 64.0


def test_calc_with_percentage_in_inline_block_img_does_not_crash() -> None:
    b64 = base64.b64encode(encode_png(10, 10, b"\xff\x00\x00\xff" * 100)).decode(
        "ascii"
    )
    html = (
        '<span style="display:inline-block">'
        f'<img src="data:image/png;base64,{b64}" '
        'style="height:40px;box-sizing:border-box;padding-top:calc(10% + 1px)">'
        "</span>"
    )
    page = renderer.Page(dom.parse(html))
    dl = page.display_list()
    assert len(dl) > 0
    grid = renderer.TextBackend(columns=40).render(page)
    assert len(grid.rows) >= 1


@pytest.mark.parametrize("box_sizing", ["content-box", "border-box"])
@pytest.mark.parametrize(
    "container_style",
    [
        "display:inline-block",
        "width:fit-content",
        "display:block",
    ],
)
def test_calc_percentage_all_layout_length_properties(
    container_style: str, box_sizing: str
) -> None:
    b64 = base64.b64encode(encode_png(8, 8, b"\x00\xff\x00\xff" * 64)).decode("ascii")
    calc_props = (
        f"box-sizing:{box_sizing};"
        "padding-top:calc(10% + 1px);padding-right:calc(10% + 1px);"
        "padding-bottom:calc(10% + 1px);padding-left:calc(10% + 1px);"
        "margin-top:calc(10% + 1px);margin-right:calc(10% + 1px);"
        "margin-bottom:calc(10% + 1px);margin-left:calc(10% + 1px);"
        "width:calc(10% + 1px);height:calc(10% + 1px);"
        "min-width:calc(10% + 1px);max-width:calc(10% + 1px);"
        "min-height:calc(10% + 1px);max-height:calc(10% + 1px);"
        "text-indent:calc(10% + 1px)"
    )
    html = (
        f'<div style="{container_style};{calc_props}">'
        f'hello <img src="data:image/png;base64,{b64}" style="{calc_props}">'
        "</div>"
        f'<span style="{container_style};{calc_props}">world</span>'
    )
    page = renderer.Page(dom.parse(html))
    page.display_list()
    renderer.TextBackend(columns=40).render(page)
