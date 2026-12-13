"""Tests for inline layout: wrapping, alignment, text-indent, and white-space."""

from __future__ import annotations

from collections.abc import Callable

import pytest

from fastenough import dom, renderer


def test_wrapping_at_20_and_40_columns(render_text: Callable[..., str]) -> None:
    html = "<!DOCTYPE html><style>body { margin: 0; }</style><p>alpha beta gamma delta epsilon</p>"
    assert render_text(html, columns=20) == "\nalpha beta gamma\ndelta epsilon"
    assert render_text(html, columns=40) == "\nalpha beta gamma delta epsilon"


def test_forced_br_and_hyphen_wrapping(render_text: Callable[..., str]) -> None:
    html = (
        "<!DOCTYPE html><style>body { margin: 0; }</style><p>one<br>two-three-four</p>"
    )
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
    html = "<!DOCTYPE html><style>body { margin: 0; } p { text-indent: 24px; }</style><p>hello world here</p>"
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
    out = render_text(
        f"<!DOCTYPE html><style>body {{ margin: 0; }}</style><p>{han30}</p>", 20
    )
    assert out == f"\n{'漢' * 10}\n{'漢' * 10}\n{'漢' * 10}"

    # Do not break before CL/CP/NS punctuation (U+3002, U+3001, U+300D, U+FF09, U+30FC, small kana)
    # 9 Han chars = 18 cols; adding another char + 。 would exceed 20 cols,
    # so the char before 。 must stay with 。 on the next line.
    out_cl = render_text(
        "<!DOCTYPE html><style>body { margin: 0; }</style><p>一二三四五六七八九十。</p>",
        20,
    )
    assert out_cl == "\n一二三四五六七八九\n十。"

    out_ns = render_text(
        "<!DOCTYPE html><style>body { margin: 0; }</style><p>一二三四五六七八九十ー</p>",
        20,
    )
    assert out_ns == "\n一二三四五六七八九\n十ー"

    out_kana = render_text(
        "<!DOCTYPE html><style>body { margin: 0; }</style><p>あいうえおかきくけこっ</p>",
        20,
    )
    assert out_kana == "\nあいうえおかきくけ\nこっ"

    # Do not break after OP (U+300C, U+FF08)
    out_op = render_text(
        "<!DOCTYPE html><style>body { margin: 0; }</style><p>一二三四五六七八九「十</p>",
        20,
    )
    assert out_op == "\n一二三四五六七八九\n「十"

    # word-break: keep-all suppresses ID opportunities
    out_keep = render_text(
        "<!DOCTYPE html><style>body { margin: 0; } p { word-break: keep-all; }</style>"
        f"<p>{han30}</p>",
        20,
    )
    assert out_keep == f"\n{han30}"


def test_soft_hyphen_and_zwsp(render_text: Callable[..., str]) -> None:
    # Soft hyphen not broken: invisible, takes 0 cells
    assert (
        render_text(
            "<!DOCTYPE html><style>body { margin: 0; }</style><p>su\u00adper</p>", 20
        )
        == "\nsuper"
    )
    # Soft hyphen broken: visible '-' at line end
    assert (
        render_text(
            "<!DOCTYPE html><style>body { margin: 0; }</style><p>super\u00adcalifragilistic</p>",
            10,
        )
        == "\nsuper-\ncalifragilistic"
    )
    # Soft hyphen where word fits without '-' but word + '-' exceeds line: wraps word
    assert (
        render_text(
            "<!DOCTYPE html><style>body { margin: 0; }</style><p>aa 1234567\u00adabc</p>",
            10,
        )
        == "\naa\n1234567abc"
    )
    # ZWSP: invisible, 0 cells, breaks without '-'
    assert (
        render_text(
            "<!DOCTYPE html><style>body { margin: 0; }</style><p>a\u200bb</p>", 20
        )
        == "\nab"
    )
    assert (
        render_text(
            "<!DOCTYPE html><style>body { margin: 0; }</style><p>super\u200bcalifragilistic</p>",
            10,
        )
        == "\nsuper\ncalifragilistic"
    )


def test_trailing_collapsible_spaces_trimmed_across_elements(
    render_text: Callable[..., str],
) -> None:
    html = "<!DOCTYPE html><style>body { margin: 0; }</style><p>aaaa <span>bbbb </span>cccc</p>"
    assert render_text(html, 10) == "\naaaa bbbb\ncccc"


def test_line_box_baselines_mixed_font_sizes() -> None:
    from fastenough.renderer.fonts.bitmap import BitmapFontMeasurer

    # Default body has 8px margin; p has 16px top margin; font-size 16px (ascent 12, descent 4).
    # <big> = 1.2em -> 19.2px -> 8x16 (ascent 12, descent 4).
    # Use explicit 32px span (ascent 26, descent 6) and 12px small (ascent 9, descent 3).
    html = (
        "<body style='margin:0'>"
        "<p style='margin:10px 0 0 0;font-size:16px'>"
        "a<span style='font-size:32px'>b</span><small style='font-size:12px'>c</small>"
        "</p></body>"
    )
    doc = dom.parse(html)
    page = renderer.Page(doc, viewport_width=640, measurer=BitmapFontMeasurer())
    root = page.layout()
    p_box = root.children[0].children[0]
    assert len(p_box.lines) == 1
    line = p_box.lines[0]
    # Strut: ascent=12, descent=4. Span: ascent=26, descent=6. Small: ascent=9, descent=3.
    # Line height = 26 + 6 = 32; top of line is y=10 -> baseline = 10 + 26 = 36.
    assert line.rect.height == 32.0
    assert line.baseline == 36.0
    assert len(line.fragments) == 3
    assert all(frag.baseline == 36.0 for frag in line.fragments)


def test_line_box_baselines_line_height_variants() -> None:
    from fastenough.renderer.fonts.bitmap import BitmapFontMeasurer

    html = (
        "<body style='margin:0'>"
        "<p id='n' style='margin:0;font-size:16px;line-height:2'>x</p>"
        "<p id='px' style='margin:0;font-size:16px;line-height:24px'>x</p>"
        "</body>"
    )
    doc = dom.parse(html)
    page = renderer.Page(doc, viewport_width=640, measurer=BitmapFontMeasurer())
    root = page.layout()
    p_n = root.children[0].children[0]
    p_px = root.children[0].children[1]
    # line-height: 2 * 16 = 32; font ascent=12, descent=4 -> half-leading = (32 - 16) / 2 = 8.
    # baseline = 0 + 12 + 8 = 20.
    assert p_n.lines[0].rect.height == 32.0
    assert p_n.lines[0].baseline == 20.0
    # line-height: 24px; half-leading = (24 - 16) / 2 = 4.
    # baseline = 32 + 12 + 4 = 48.
    assert p_px.lines[0].rect.height == 24.0
    assert p_px.lines[0].baseline == 48.0


def test_inline_box_model_padding_border_margin_and_vertical_no_line_height() -> None:
    from fastenough.renderer.fonts.bitmap import BitmapFontMeasurer

    html = (
        "<body style='margin:0'>"
        "<p style='margin:0;font-size:16px'>"
        "a<span style='margin:20px 4px;border:2px solid #000;padding:10px 6px'>b</span>c"
        "</p></body>"
    )
    doc = dom.parse(html)
    page = renderer.Page(doc, viewport_width=400, measurer=BitmapFontMeasurer())
    root = page.layout()
    p = root.children[0].children[0]
    assert len(p.lines) == 1
    line = p.lines[0]
    # Vertical padding/border/margin on inline box do NOT change line box height (16px).
    assert line.rect.height == 16.0
    # 'a' at x=0 (8px); span margin-left=4, border-left=2, padding-left=6 => 'b' at x=20 (8px);
    # span padding-right=6, border-right=2, margin-right=4 => 'c' at x=40 (8px).
    assert [f.text for f in line.fragments] == ["a", "b", "c"]
    assert [f.rect.x for f in line.fragments] == [0.0, 20.0, 40.0]
    assert len(line.inline_boxes) == 1
    ibf = line.inline_boxes[0]
    assert ibf.is_first is True
    assert ibf.is_last is True
    # border box: x = 8 + 4 = 12, width = 2 + 6 + 8 + 6 + 2 = 24;
    # y = baseline(12) - ascent(12) - pad_t(10) - bor_t(2) = -12, height = 16 + 20 + 4 = 40.
    assert ibf.rect.x == 12.0
    assert ibf.rect.width == 24.0
    assert ibf.rect.y == -12.0
    assert ibf.rect.height == 40.0


def test_inline_box_broken_across_two_lines_and_nested() -> None:
    from fastenough.renderer.fonts.bitmap import BitmapFontMeasurer

    html = (
        "<body style='margin:0'>"
        "<p style='margin:0;width:96px'>"
        "<span style='padding:0 8px;border:2px solid red'>"
        "hello <span style='padding:0 4px'>world</span>"
        "</span>"
        "</p></body>"
    )
    doc = dom.parse(html)
    page = renderer.Page(doc, viewport_width=200, measurer=BitmapFontMeasurer())
    root = page.layout()
    p = root.children[0].children[0]
    assert len(p.lines) == 2
    outer0 = p.lines[0].inline_boxes[0]
    assert outer0.is_first is True
    assert outer0.is_last is False
    assert len(p.lines[1].inline_boxes) == 2
    outer1, inner1 = p.lines[1].inline_boxes
    assert outer1.is_first is False
    assert outer1.is_last is True
    assert inner1.is_first is True
    assert inner1.is_last is True
    # Inner span starts at x=0 (padding-left=4 -> 'world' at x=4),
    # outer span ends after inner's padding-right(4) + outer's padding-right(8) + border-right(2).
    assert p.lines[1].fragments[0].rect.x == 4.0
    assert outer1.rect.right == 4.0 + 40.0 + 4.0 + 8.0 + 2.0


def test_inline_box_snaps_in_text_mode() -> None:
    html = (
        "<body style='margin:0'>"
        "<p style='margin:0'>"
        "a<span style='padding-left:2px;padding-right:8px;background:#ccc'>b</span>c"
        "</p></body>"
    )
    grid = renderer.TextBackend(columns=20).render(renderer.Page(dom.parse(html)))
    # 2px snaps to 0 cols; 8px snaps to 1 col -> "ab c"
    assert grid.to_string() == "ab c"
    assert grid.rows[0][1].bg == (204, 204, 204)
    assert grid.rows[0][2].bg == (204, 204, 204)
    assert grid.rows[0][3].bg is None


@pytest.mark.parametrize(
    "box",
    [
        '<table style="width:400px"><tr><td>x</table>',
        '<div style="display:flex"><div style="width:400px">x</div></div>',
        '<div style="display:grid;width:400px"><div>x</div></div>',
        '<div style="display:inline-block;width:400px">x</div>',
        '<div style="float:left;width:400px">x</div>',
        '<div style="position:absolute;width:400px">x</div>',
    ],
)
@pytest.mark.parametrize("align", ["center", "right"])
def test_match_parent_reaches_every_box_type_in_a_list_item(
    box: str, align: str
) -> None:
    def text_x(style: str) -> float:
        html = f'<!doctype html><ul style="{style}"><li style="width:400px">{box}</ul>'
        return next(
            cmd.origin.x
            for cmd in renderer.Page(dom.parse(html)).display_list()
            if isinstance(cmd, renderer.DrawText) and cmd.text == "x"
        )

    # One 8px character in a 400px box; a table cell loses 3px on each side.
    inset = 3 if "<table" in box else 0
    free = 400 - 2 * inset - 8
    shift = free if align == "right" else free / 2
    assert text_x(f"text-align:{align}") - text_x("") == shift
