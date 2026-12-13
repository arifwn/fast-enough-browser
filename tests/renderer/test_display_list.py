"""Golden tests for ``DisplayList`` and ``paint_box_tree``."""

from __future__ import annotations

import pytest

from fastenough import dom, renderer
from fastenough.css import parser, values
from fastenough.renderer.display_list import (
    DisplayList,
    DrawLine,
    DrawText,
    FillCanvas,
    FillRect,
    PopClip,
    PushClip,
    color_to_rgba,
)


@pytest.mark.parametrize(
    ("text", "rgba"),
    [
        ("rgb(1.5 2.5 3.5)", (2, 3, 4, 255)),
        ("rgb(0.5 4.5 254.5)", (1, 5, 255, 255)),
        ("rgb(12.49 12.5 12.51)", (12, 13, 13, 255)),
        ("rgb(-4 0 300)", (0, 0, 255, 255)),
        ("hwb(20 10% 10%)", (230, 94, 26, 255)),
        ("hsl(33 41% 50%)", (180, 133, 75, 255)),
        ("rgb(10 20 30 / .3)", (10, 20, 30, 77)),
        ("rgb(10 20 30 / 0)", None),
    ],
)
def test_color_channels_round_halves_up(text, rgba) -> None:
    """The bytes Chrome paints, not Python's round-half-to-even."""
    color = values.parse_color(parser.parse_component_value_list(text))
    assert color_to_rgba(color) == rgba


def _dump(html: str, width: float = 200.0) -> str:
    doc = dom.parse(html)
    page = renderer.Page(doc, viewport_width=width)
    return page.display_list().dump()


def test_canvas_background_propagates_from_body_and_is_not_repeated() -> None:
    html = "<body style='margin:0;background:#112233'><p style='margin:0'>hi</p></body>"
    dl = renderer.Page(dom.parse(html), viewport_width=200).display_list()
    canvas = [cmd for cmd in dl if isinstance(cmd, FillCanvas)]
    assert canvas == [FillCanvas((0x11, 0x22, 0x33, 255))]
    assert next(iter(dl)) == canvas[0]
    # The body box itself is not painted again.
    assert [cmd for cmd in dl if isinstance(cmd, FillRect)] == []

    # When html has a non-transparent background, body paints its own box separately.
    html2 = (
        "<html style='background:#010203'>"
        "<body style='margin:0;background:#112233'><p style='margin:0'>hi</p></body>"
        "</html>"
    )
    dl2 = renderer.Page(dom.parse(html2), viewport_width=200).display_list()
    assert [cmd for cmd in dl2 if isinstance(cmd, FillCanvas)] == [
        FillCanvas((1, 2, 3, 255))
    ]
    fills2 = [cmd for cmd in dl2 if isinstance(cmd, FillRect)]
    assert [f.color for f in fills2] == [(0x11, 0x22, 0x33, 255)]


def test_golden_dump_backgrounds_and_borders() -> None:
    html = (
        "<body style='margin:0'>"
        "<div style='width:100px;height:20px;background:#ff0000;border:2px solid #0000ff'>"
        "hi"
        "</div></body>"
    )
    assert _dump(html, width=200.0) == (
        "FillRect (0, 0, 104, 24) rgba(255, 0, 0, 255)\n"
        "DrawBorder (0, 0, 104, 24) widths=(2, 2, 2, 2) "
        "colors=(rgba(0, 0, 255, 255), rgba(0, 0, 255, 255), rgba(0, 0, 255, 255), rgba(0, 0, 255, 255)) "
        "styles=(solid, solid, solid, solid)\n"
        "DrawText (2, 14) 'hi' font=(spleen-8x16@1, 16, w=400, normal) rgba(0, 0, 0, 255)"
    )


def test_golden_dump_mixed_font_sizes_and_inline_background() -> None:
    html = (
        "<body style='margin:0'>"
        "<p style='margin:0;font-size:16px'>"
        "a<span style='font-size:32px;background:#eeeeee'>b</span>"
        "</p></body>"
    )
    assert _dump(html, width=200.0) == (
        "DrawText (0, 26) 'a' font=(spleen-8x16@1, 16, w=400, normal) rgba(0, 0, 0, 255)\n"
        "FillRect (8, 0, 16, 32) rgba(238, 238, 238, 255)\n"
        "DrawText (8, 26) 'b' font=(spleen-16x32@1, 32, w=400, normal) rgba(0, 0, 0, 255)"
    )


def test_golden_dump_text_decorations_order_and_propagation() -> None:
    html = (
        "<body style='margin:0'>"
        "<p style='margin:0;text-decoration:underline overline line-through #123456'>"
        "<span>ab</span>"
        "</p></body>"
    )
    dl = renderer.Page(dom.parse(html), viewport_width=200).display_list()
    kinds = [type(c) for c in dl]
    # Overline and underline before DrawText; line-through after DrawText.
    assert kinds == [DrawLine, DrawLine, DrawText, DrawLine]
    assert dl.dump() == (
        "DrawLine (0, 0.5)->(16, 0.5) thickness=1 solid rgba(18, 52, 86, 255)\n"
        "DrawLine (0, 14)->(16, 14) thickness=1 solid rgba(18, 52, 86, 255)\n"
        "DrawText (0, 12) 'ab' font=(spleen-8x16@1, 16, w=400, normal) rgba(0, 0, 0, 255)\n"
        "DrawLine (0, 7.8)->(16, 7.8) thickness=1 solid rgba(18, 52, 86, 255)"
    )


def test_overflow_clip_and_visibility_hidden() -> None:
    html = (
        "<body style='margin:0'>"
        "<div style='width:50px;height:20px;padding:4px;overflow:hidden;visibility:hidden;background:red'>"
        "<span style='visibility:visible'>ok</span>"
        "</div></body>"
    )
    dl = renderer.Page(dom.parse(html), viewport_width=200).display_list()
    # Hidden div does not emit FillRect, but visible child still paints inside PushClip/PopClip.
    assert not any(isinstance(c, FillRect) for c in dl)
    assert any(isinstance(c, PushClip) for c in dl)
    assert any(isinstance(c, PopClip) for c in dl)
    texts = [c for c in dl if isinstance(c, DrawText)]
    assert len(texts) == 1
    assert texts[0].text == "ok"


def test_display_list_is_cached_and_hashable() -> None:
    page = renderer.Page(dom.parse("<p>hello</p>"), viewport_width=320)
    dl1 = page.display_list()
    dl2 = page.display_list(width=320.0)
    assert dl1 is dl2
    assert isinstance(dl1, DisplayList)
    assert hash(dl1) == hash(dl2)
    assert len(dl1) == len(list(dl1))


def test_text_runs_merge_and_split() -> None:
    html = (
        "<body style='margin:0'>"
        "<p style='margin:0'>hello <span>world</span> today</p>"
        "<p style='margin:0'>a <strong style='font-weight:700'>b</strong> c</p>"
        "<p style='margin:0;width:120px;text-align:justify'>one two three four</p>"
        "</body>"
    )
    dl = renderer.Page(dom.parse(html), viewport_width=400).display_list()
    texts = [c for c in dl if isinstance(c, DrawText)]
    assert texts[0].text == "hello world today"
    assert [t.text for t in texts[1:4]] == ["a ", "b", " c"]
    # Justified line splits around widened spaces.
    justified = [t.text for t in texts[4:] if t.origin.y == texts[4].origin.y]
    assert justified == ["one ", "two ", "three"]


def test_golden_dump_bordered_inline_span() -> None:
    html = (
        "<body style='margin:0'>"
        "<p style='margin:0;width:80px'>"
        "<span style='background:#eeeeee;border:2px solid #112233;padding:2px 4px;margin:10px 4px'>"
        "hi there"
        "</span>"
        "</p></body>"
    )
    assert _dump(html, width=200.0) == (
        "FillRect (4, -4, 22, 24) rgba(238, 238, 238, 255)\n"
        "DrawBorder (4, -4, 22, 24) widths=(2, 0, 2, 2) "
        "colors=(rgba(17, 34, 51, 255), rgba(17, 34, 51, 255), rgba(17, 34, 51, 255), rgba(17, 34, 51, 255)) "
        "styles=(solid, solid, solid, solid)\n"
        "DrawText (10, 12) 'hi' font=(spleen-8x16@1, 16, w=400, normal) rgba(0, 0, 0, 255)\n"
        "FillRect (0, 12, 46, 24) rgba(238, 238, 238, 255)\n"
        "DrawBorder (0, 12, 46, 24) widths=(2, 2, 2, 0) "
        "colors=(rgba(17, 34, 51, 255), rgba(17, 34, 51, 255), rgba(17, 34, 51, 255), rgba(17, 34, 51, 255)) "
        "styles=(solid, solid, solid, solid)\n"
        "DrawText (0, 28) 'there' font=(spleen-8x16@1, 16, w=400, normal) rgba(0, 0, 0, 255)"
    )
