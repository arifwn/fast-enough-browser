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


@pytest.mark.parametrize(
    ("text", "rgba"),
    [
        ("color(srgb none 1 0)", (0, 255, 0, 255)),
        ("color(xyz none 0 0)", (0, 0, 0, 255)),
        ("rgb(from red none 200 b)", (0, 200, 0, 255)),
        ("color(srgb 1 0 0 / none)", None),
        ("rgb(from red r g b / none)", None),
    ],
)
def test_missing_color_components_are_drawn_as_zero(text, rgba) -> None:
    color = values.parse_color(parser.parse_component_value_list(text))
    assert color_to_rgba(values.resolve_color(color, None)) == rgba


def test_dump_includes_synthetic_font_operations() -> None:
    spec = renderer.FontSpec(16, 700, "italic", "custom", 14, True)
    command = DrawText(renderer.Point(0, 16), "A", spec, (0, 0, 0, 255))
    assert "synthetic-oblique=14 synthetic-bold" in DisplayList([command]).dump()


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


@pytest.mark.parametrize(
    ("declarations", "y", "thickness"),
    [
        # "auto": max(1, descent / 2) below the baseline, 1px thick.
        ("", 14.0, 1.0),
        # A thickness alone does not move the line.
        ("text-decoration-thickness: 4px", 14.0, 4.0),
        ("text-decoration: underline 4px", 14.0, 4.0),
        # Percentages and em refer to the 16px font size.
        ("text-decoration-thickness: 25%", 14.0, 4.0),
        ("text-decoration-thickness: calc(25% - 1px)", 14.0, 3.0),
        ("text-decoration-thickness: from-font", 14.0, 1.0),
        # With an offset, the top of the line is that far below the baseline.
        ("text-underline-offset: 5px", 17.5, 1.0),
        ("text-underline-offset: 0.5em; text-decoration-thickness: 2px", 21.0, 2.0),
        ("text-underline-offset: 25%", 16.5, 1.0),
    ],
)
def test_underline_thickness_and_offset(declarations, y, thickness):
    document = dom.parse(
        f"<body style='margin:0'><p style='margin:0; text-decoration-line: underline;"
        f" {declarations}'>ab</p>"
    )
    commands = renderer.Page(document, viewport_width=200).display_list()
    lines = [command for command in commands if isinstance(command, DrawLine)]
    assert {(line.start.y, line.thickness) for line in lines} == {(y, thickness)}


def test_underline_offset_is_inherited_from_the_decorating_box():
    document = dom.parse(
        "<body style='margin:0'><div style='text-underline-offset: 5px'><u>ab</u></div>"
    )
    commands = renderer.Page(document, viewport_width=200).display_list()
    lines = [command for command in commands if isinstance(command, DrawLine)]
    assert {line.start.y for line in lines} == {17.5}


# --- DrawPath (step 6d) -------------------------------------------------------------
def test_draw_path_dump_is_one_deterministic_line():
    from fastenough.renderer import DrawPath, Path, Stroke, Transform

    fill = DrawPath(
        Path.polygon([(0, 0), (10, 0), (5.5, 8)]),
        Transform(),
        (1, 2, 3, 255),
        "evenodd",
    )
    assert fill.__class__ is DrawPath
    assert DisplayList([fill]).dump() == (
        "DrawPath [M 0 0; L 10 0; L 5.5 8; Z] (4 segments) matrix=(1, 0, 0, 1, 0, 0) "
        "fill=evenodd rgba(1, 2, 3, 255)"
    )
    stroked = DrawPath(
        Path.rect(0, 0, 1, 1),
        Transform(2, 0, 0, 3, 4, 5),
        (0, 0, 0, 128),
        stroke=Stroke(2.5, "round", "square", 3, (4, 1), 0.5),
    )
    assert DisplayList([stroked]).dump() == (
        "DrawPath [M 0 0; L 1 0; L 1 1; L 0 1; Z] (5 segments) matrix=(2, 0, 0, 3, 4, 5) "
        "stroke(width=2.5 join=round cap=square miter=3 dash=[4, 1] offset=0.5) rgba(0, 0, 0, 128)"
    )


def test_a_long_path_is_shortened_with_its_segment_count():
    from fastenough.renderer import DrawPath, Path, Transform

    long_path = Path.polygon([(i, i % 7) for i in range(1000)])
    line = DisplayList([DrawPath(long_path, Transform(), (0, 0, 0, 255))]).dump()
    assert "\n" not in line
    assert len(line) < 300
    assert "...+" in line
    assert "(1001 segments)" in line


def test_draw_path_is_value_equal_and_validates_its_fill_rule():
    from fastenough.renderer import DrawPath, Path, Transform

    a = DrawPath(Path.rect(0, 0, 4, 4), Transform(), (0, 0, 0, 255))
    b = DrawPath(Path.rect(0, 0, 4, 4), Transform(), (0, 0, 0, 255))
    assert a == b
    assert hash(a) == hash(b)
    assert DisplayList([a]) == DisplayList([b])
    with pytest.raises(ValueError):  # noqa: PT011
        DrawPath(Path.rect(0, 0, 4, 4), Transform(), (0, 0, 0, 255), "winding")
