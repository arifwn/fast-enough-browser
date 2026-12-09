"""Tests for ``TextGrid.to_ansi`` across all color depths."""

from __future__ import annotations

import pytest

from fastenough import dom, renderer


def test_plain_text_emits_no_escape_sequences_at_any_depth() -> None:
    doc = dom.parse("<p>hello</p>")
    grid = renderer.TextBackend(columns=40).render(renderer.Page(doc))
    plain = grid.to_string()
    for depth in ("truecolor", "256", "16", "none"):
        ansi = grid.to_ansi(depth=depth)
        assert "\x1b" not in ansi
        assert ansi == plain


def test_unknown_depth_raises_value_error() -> None:
    doc = dom.parse("<p>hello</p>")
    grid = renderer.TextBackend(columns=40).render(renderer.Page(doc))
    with pytest.raises(ValueError, match="Unknown color depth"):
        grid.to_ansi(depth="4bit")


def test_ansi_depths_golden() -> None:
    html = """
    <style>
      body { margin: 0; }
      .a { color: #ff0000; font-weight: 700; }
      .b { color: #00cd00; background-color: #0000ee; font-style: italic; text-decoration: underline line-through; }
    </style>
    <p style="margin:0"><span class="a">R</span><span class="b">G</span> plain</p>
    """
    doc = dom.parse(html)
    grid = renderer.TextBackend(columns=40).render(renderer.Page(doc))

    assert (
        grid.to_ansi(depth="truecolor")
        == "\x1b[1;38;2;255;0;0mR\x1b[0;3;4;9;38;2;0;205;0;48;2;0;0;238mG\x1b[0m plain"
    )
    assert (
        grid.to_ansi(depth="256")
        == "\x1b[1;38;5;196mR\x1b[0;3;4;9;38;5;40;48;5;21mG\x1b[0m plain"
    )
    assert grid.to_ansi(depth="16") == "\x1b[1;91mR\x1b[0;3;4;9;32;44mG\x1b[0m plain"
    assert grid.to_ansi(depth="none") == "\x1b[1mR\x1b[0;3;4;9mG\x1b[0m plain"


def test_to_ansi_none_trims_trailing_spaces_with_background() -> None:
    doc = dom.parse("<body style='background:black;color:white'><p>hi</p></body>")
    grid = renderer.TextBackend(columns=20).render(renderer.Page(doc))
    assert grid.to_ansi(depth="none") == "\n hi"
