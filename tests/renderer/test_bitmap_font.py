"""Tests for Spleen bitmap font loading, size selection, and ``BitmapFontMeasurer``."""

from __future__ import annotations

import threading

import pytest

from fastenough import css, dom
from fastenough.renderer.fonts.bitmap import (
    BitmapFontMeasurer,
    load_spleen_font,
    select_font_size,
)


@pytest.mark.parametrize(
    ("px", "expected"),
    [
        (10.0, (12, 1)),
        (12.0, (12, 1)),
        (16.0, (16, 1)),
        (20.0, (16, 1)),
        (24.0, (24, 1)),
        (30.0, (24, 1)),
        (32.0, (32, 1)),
        (40.0, (32, 1)),
        (48.0, (24, 2)),
        (60.0, (24, 2)),
        (64.0, (64, 1)),
        (96.0, (64, 1)),
        (127.0, (64, 1)),
        (128.0, (64, 2)),
        (192.0, (64, 3)),
        (1e308, (64, 156)),
    ],
)
def test_select_font_size(px: float, expected: tuple[int, int]) -> None:
    assert select_font_size(px) == expected


def test_glyph_lookups_and_replacement_box() -> None:
    font = load_spleen_font(16)
    assert font.cell_width == 8
    assert font.cell_height == 16
    assert font.ascent == 12
    assert font.descent == 4

    g_a = font.glyph(ord("A"))
    assert g_a.encoding == ord("A")
    assert g_a.dwidth == 8
    assert len(g_a.rows) == g_a.height
    assert any(r != 0 for r in g_a.rows)

    g_latin1 = font.glyph(ord("é"))
    assert g_latin1.encoding == ord("é")
    assert g_latin1.dwidth == 8

    # Missing code point (CJK) returns the replacement glyph of one advance.
    g_missing = font.glyph(0x4E2D)
    assert g_missing is font.replacement_glyph
    assert g_missing.dwidth == 8
    assert any(r != 0 for r in g_missing.rows)


def test_load_spleen_font_thread_safe_and_cached() -> None:
    results = []

    def worker() -> None:
        results.append(load_spleen_font(24))

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert len(results) == 8
    assert all(f is results[0] for f in results)


def _style_for(css_text: str):
    doc = dom.parse(f"<p style='{css_text}'>x</p>")
    r = css.StyleResolver(
        user_agent=css.default_stylesheet(), author=css.document_stylesheets(doc)
    )
    return r.computed_style(doc.query_selector("p"))


def test_bitmap_measurer_advance_widths() -> None:
    m = BitmapFontMeasurer()
    style_16 = _style_for("font-size: 16px")
    assert m.measure_width("Hello", style_16) == 40.0
    assert m.space_width(style_16) == 8.0
    # Wide (W/F) CJK characters take 2 advances.
    assert m.measure_width("漢", style_16) == 16.0
    # Zero-width combining mark takes 0 advance.
    assert m.measure_width("a\u0301", style_16) == 8.0
    # Missing non-wide code point takes 1 advance.
    assert m.measure_width("\u05d0", style_16) == 8.0
    # Identity snapping.
    assert m.snap_inline(12.5) == 12.5
    assert m.snap_block(7.25) == 7.25


def test_bitmap_measurer_line_height_variants() -> None:
    m = BitmapFontMeasurer()
    assert m.line_height(_style_for("font-size: 16px; line-height: normal")) == 16.0
    assert m.line_height(_style_for("font-size: 16px; line-height: 2")) == 32.0
    assert m.line_height(_style_for("font-size: 16px; line-height: 24px")) == 24.0
    assert m.line_height(_style_for("font-size: 20px; line-height: 150%")) == 30.0
    assert m.line_height(_style_for("font-size: 128px; line-height: normal")) == 128.0


def test_font_keys_name_the_bundled_file_and_scale() -> None:
    from fastenough.renderer.fonts.bitmap import font_key, parse_font_key

    assert font_key(16, 1) == "spleen-8x16@1"
    assert font_key(24, 2) == "spleen-12x24@2"
    assert parse_font_key("spleen-32x64@3") == (64, 3)
    for bad in ("spleen-16x1", "spleen-8x17@1", "spleen-9x16@1", "other-8x16@1", ""):
        with pytest.raises(ValueError, match="Spleen font key"):
            parse_font_key(bad)


def test_font_metrics_cache_stays_bounded() -> None:
    from fastenough.renderer.fonts import bitmap

    measurer = bitmap.BitmapFontMeasurer()
    for i in range(1, 2000):
        measurer.font_metrics({"font-size": 64.0 * i})
    assert len(bitmap._FONT_METRICS_CACHE) <= 256
    assert measurer.font_metrics({"font-size": 64.0 * 1999}).height > 0
