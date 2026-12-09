"""Tests for inline layout: wrapping, alignment, text-indent, and white-space."""

from __future__ import annotations

from collections.abc import Callable


def test_wrapping_at_20_and_40_columns(render_text: Callable[..., str]) -> None:
    html = "<style>body { margin: 0; }</style><p>alpha beta gamma delta epsilon</p>"
    assert render_text(html, columns=20) == "\nalpha beta gamma\ndelta epsilon"
    assert render_text(html, columns=40) == "\nalpha beta gamma delta epsilon"


def test_forced_br_and_hyphen_wrapping(render_text: Callable[..., str]) -> None:
    html = "<style>body { margin: 0; }</style><p>one<br>two-three-four</p>"
    assert render_text(html, columns=10) == "\none\ntwo-three-\nfour"


def test_text_align_variants(render_text: Callable[..., str]) -> None:
    html = """
    <style>
      body { margin: 0; }
      .l { text-align: left; }
      .r { text-align: right; }
      .c { text-align: center; }
      .j { text-align: justify; }
      .rtl { direction: rtl; text-align: start; }
      ul { margin: 0; padding: 0; text-align: right; }
      li { list-style-type: none; }
    </style>
    <div class="l">hi</div>
    <div class="r">hi</div>
    <div class="c">hi</div>
    <div class="j">aa bb cc dd ee</div>
    <div class="rtl">hi</div>
    <ul><li>hi</li></ul>
    """
    out = render_text(html, columns=10)
    lines = out.split("\n")
    assert lines[0] == "hi"
    assert lines[1] == "        hi"
    assert lines[2] == "    hi"
    # Justified first line spreads spaces across 10 cols: "aa  bb  cc"
    assert lines[3] == "aa  bb  cc"
    assert lines[4] == "dd ee"
    assert lines[5] == "        hi"
    # li has text-align: match-parent in UA sheet, inherits right from ul
    assert lines[6] == "        hi"


def test_text_indent(render_text: Callable[..., str]) -> None:
    html = "<style>body { margin: 0; } p { text-indent: 24px; }</style><p>hello world here</p>"
    assert render_text(html, columns=12) == "\n   hello\nworld here"


def test_white_space_modes_and_overflow_wrap(render_text: Callable[..., str]) -> None:
    html = """
    <style>
      body { margin: 0; }
      .pre { white-space: pre; }
      .preline { white-space: pre-line; }
      .wrap { overflow-wrap: anywhere; }
      .breakall { word-break: break-all; }
    </style>
    <div class="pre">a  b
c</div>
    <div class="preline">  a   b
  c  </div>
    <div class="wrap">abcdefghij</div>
    <div class="breakall">ab cdefgh</div>
    """
    out = render_text(html, columns=6)
    assert out == "a  b\nc\na b\nc\nabcdef\nghij\nab cde\nfgh"


def test_tab_size(render_text: Callable[..., str]) -> None:
    html = "<style>body { margin: 0; } pre { tab-size: 4; margin: 0; }</style><pre>a\tb</pre>"
    assert render_text(html, columns=20) == "a   b"
