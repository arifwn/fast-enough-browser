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


def test_no_break_inside_word_across_element_boundaries(
    render_text: Callable[..., str],
) -> None:
    assert render_text("<p>aaaaaaaaaaaa bbbb<b>cccc</b>dd</p>", 20) == (
        "\n aaaaaaaaaaaa\n bbbbccccdd"
    )
    assert render_text("<p>aaaaaaaaaaaaaaa (<i>x</i>)</p>", 20) == (
        "\n aaaaaaaaaaaaaaa\n (x)"
    )


def test_break_opportunity_uses_spaces_white_space(
    render_text: Callable[..., str],
) -> None:
    html = "<p>abc <span style='white-space:nowrap'>no wrap here please</span> end</p>"
    assert render_text(html, 20) == "\n abc\n no wrap here please\n end"
    html2 = "<p>aaaaaaaaaaaaaaa <span style='white-space:nowrap'>abc </span>def</p>"
    assert render_text(html2, 20) == "\n aaaaaaaaaaaaaaa\n abc def"


def test_cjk_line_breaking_and_punctuation_rules(
    render_text: Callable[..., str],
) -> None:
    han30 = "漢" * 30
    out = render_text(f"<style>body {{ margin: 0; }}</style><p>{han30}</p>", 20)
    assert out == f"\n{'漢' * 10}\n{'漢' * 10}\n{'漢' * 10}"

    # Do not break before CL/CP/NS punctuation (U+3002, U+3001, U+300D, U+FF09, U+30FC, small kana)
    # 9 Han chars = 18 cols; adding another char + 。 would exceed 20 cols,
    # so the char before 。 must stay with 。 on the next line.
    out_cl = render_text(
        "<style>body { margin: 0; }</style><p>一二三四五六七八九十。</p>", 20
    )
    assert out_cl == "\n一二三四五六七八九\n十。"

    out_ns = render_text(
        "<style>body { margin: 0; }</style><p>一二三四五六七八九十ー</p>", 20
    )
    assert out_ns == "\n一二三四五六七八九\n十ー"

    out_kana = render_text(
        "<style>body { margin: 0; }</style><p>あいうえおかきくけこっ</p>", 20
    )
    assert out_kana == "\nあいうえおかきくけ\nこっ"

    # Do not break after OP (U+300C, U+FF08)
    out_op = render_text(
        "<style>body { margin: 0; }</style><p>一二三四五六七八九「十</p>", 20
    )
    assert out_op == "\n一二三四五六七八九\n「十"

    # word-break: keep-all suppresses ID opportunities
    out_keep = render_text(
        "<style>body { margin: 0; } p { word-break: keep-all; }</style>"
        f"<p>{han30}</p>",
        20,
    )
    assert out_keep == f"\n{han30}"


def test_soft_hyphen_and_zwsp(render_text: Callable[..., str]) -> None:
    # Soft hyphen not broken: invisible, takes 0 cells
    assert (
        render_text("<style>body { margin: 0; }</style><p>su\u00adper</p>", 20)
        == "\nsuper"
    )
    # Soft hyphen broken: visible '-' at line end
    assert (
        render_text(
            "<style>body { margin: 0; }</style><p>super\u00adcalifragilistic</p>", 10
        )
        == "\nsuper-\ncalifragilistic"
    )
    # Soft hyphen where word fits without '-' but word + '-' exceeds line: wraps word
    assert (
        render_text("<style>body { margin: 0; }</style><p>aa 1234567\u00adabc</p>", 10)
        == "\naa\n1234567abc"
    )
    # ZWSP: invisible, 0 cells, breaks without '-'
    assert (
        render_text("<style>body { margin: 0; }</style><p>a\u200bb</p>", 20) == "\nab"
    )
    assert (
        render_text(
            "<style>body { margin: 0; }</style><p>super\u200bcalifragilistic</p>", 10
        )
        == "\nsuper\ncalifragilistic"
    )


def test_trailing_collapsible_spaces_trimmed_across_elements(
    render_text: Callable[..., str],
) -> None:
    html = "<style>body { margin: 0; }</style><p>aaaa <span>bbbb </span>cccc</p>"
    assert render_text(html, 10) == "\naaaa bbbb\ncccc"
