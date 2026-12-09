"""Tests for ``fastenough.renderer.layout.text`` and text processing."""

from __future__ import annotations

import pytest

from fastenough.css import values
from fastenough.renderer.fonts.metrics import (
    CellMeasurer,
    char_cell_width,
    text_cell_width,
)
from fastenough.renderer.layout.text import (
    apply_text_transform,
    collapse_inline_text,
    split_clusters,
    tab_advance,
)


def test_cell_measurer_widths_and_snapping() -> None:
    m = CellMeasurer()
    assert m.snap_inline(0.0) == 0.0
    assert m.snap_inline(4.0) == 8.0
    assert m.snap_inline(5.0) == 8.0
    assert m.snap_inline(3.9) == 0.0
    assert m.snap_inline(1.0) == 0.0
    assert m.snap_block(8.0) == 16.0
    assert m.snap_block(16.0) == 16.0
    assert m.snap_block(7.9) == 0.0


def test_cjk_and_combining_mark_widths() -> None:
    assert char_cell_width("a") == 1
    assert char_cell_width("あ") == 2
    assert char_cell_width("中") == 2
    assert char_cell_width("\u0301") == 0  # combining acute accent
    assert text_cell_width("e\u0301") == 1
    assert text_cell_width("中文a") == 5
    assert split_clusters("e\u0301x") == ["e\u0301", "x"]


@pytest.mark.parametrize(
    ("ws", "raw", "expected"),
    [
        ("normal", "  a   b\n  c  ", "a b c "),
        ("nowrap", "  a\t\tb\nc  ", "a b c "),
        ("pre", "  a  \n  b  ", "  a  \n  b  "),
        ("pre-wrap", "  a  \n  b  ", "  a  \n  b  "),
        ("pre-line", "  a   b \n  c  ", "a b\nc "),
        ("break-spaces", "a   b", "a   b"),
    ],
)
def test_collapse_inline_text(ws: str, raw: str, expected: str) -> None:
    out, _ = collapse_inline_text(raw, ws, prev_was_space=True)
    assert out == expected


def test_segment_break_cjk_removal() -> None:
    out, _ = collapse_inline_text("日本\n語", "normal", prev_was_space=True)
    assert out == "日本語"


@pytest.mark.parametrize(
    ("transform", "text", "expected"),
    [
        ("none", "Hello World", "Hello World"),
        ("uppercase", "Hello World", "HELLO WORLD"),
        ("lowercase", "Hello World", "hello world"),
        ("capitalize", "hello world-foo", "Hello World-Foo"),
        ("full-width", "abc!", "\uff41\uff42\uff43\uff01"),
    ],
)
def test_text_transform(transform: str, text: str, expected: str) -> None:
    assert apply_text_transform(text, transform) == expected


def test_tab_advance() -> None:
    assert tab_advance(0.0, values.Number(4.0), 8.0) == 32.0
    assert tab_advance(8.0, values.Number(4.0), 8.0) == 24.0
    assert tab_advance(0.0, 24.0, 8.0) == 24.0
    assert tab_advance(16.0, 24.0, 8.0) == 8.0
