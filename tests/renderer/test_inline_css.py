"""Inline text CSS (step 6c-4): ``vertical-align``, spacing, ellipses, line
clamping and balanced wrapping.

The measurer has the numbers Chrome uses for DejaVu Sans Mono, so the
expected positions are the ones measured in Chrome.
"""

from __future__ import annotations

import random

import pytest

from fastenough import css, dom, renderer
from fastenough.renderer.display_list import DrawLine, DrawText, FillRect
from fastenough.renderer.fonts.metrics import TextMetrics, text_cell_width

ADVANCE = 20 * 1233 / 2048  # of one character at 20px, about 12.04


class Fixed:
    """A monospaced measurer; ``calls`` counts the texts it measured."""

    def __init__(self, x_height: bool = True) -> None:
        self.x_height = x_height
        self.calls = 0

    def measure_width(self, text, style):
        self.calls += 1
        return text_cell_width(text) * style["font-size"] * 1233 / 2048

    def space_width(self, style):
        return style["font-size"] * 1233 / 2048

    def font_metrics(self, style):
        size = style["font-size"]
        ascent = float(int(size * 0.928 + 0.5))
        descent = float(int(size * 0.236 + 0.5))
        x = float(int(size * 0.546 + 0.5)) if self.x_height else None
        return TextMetrics(
            self.space_width(style), ascent + descent, ascent, descent, x
        )

    def line_height(self, style):
        height = style["line-height"]
        if height == "normal":
            metrics = self.font_metrics(style)
            return metrics.ascent + metrics.descent
        if isinstance(height, css.values.Number):
            return height.value * style["font-size"]
        return float(height)

    def snap_inline(self, px):
        return px

    def snap_block(self, px):
        return px


BASE = (
    "<!DOCTYPE html><style>body{margin:0;font:20px/30px monospace}"
    "i{display:inline-block;width:10px;line-height:20px}"
    ".e{width:100px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}"
    ".c{width:100px;display:-webkit-box;-webkit-box-orient:vertical;"
    "-webkit-line-clamp:2;overflow:hidden}</style>"
)


def _layout(html, width=600, measurer=None):
    measurer = measurer or Fixed()
    page = renderer.Page(dom.parse(BASE + html), measurer=measurer)
    return page, page.layout(width=width, measurer=measurer)


def _boxes(root):
    stack = [root]
    while stack:
        box = stack.pop()
        yield box
        stack.extend(reversed(box.children))


def _lines(html, width=600, measurer=None):
    _page, root = _layout(html, width, measurer)
    return [line for box in _boxes(root) for line in getattr(box, "lines", ())]


def _line_texts(html, width=600):
    return ["".join(f.text for f in line.fragments) for line in _lines(html, width)]


def _commands(html, width=600, measurer=None):
    measurer = measurer or Fixed()
    page = renderer.Page(dom.parse(BASE + html), measurer=measurer)
    return list(page.display_list(width=width, measurer=measurer))


def _drawn(html, width=600):
    return [
        (command.text, round(command.origin.x, 1), round(command.origin.y, 1))
        for command in _commands(html, width)
        if isinstance(command, DrawText)
    ]


def _height(attributes, width=600):
    _page, root = _layout(f"<div id=t class=c {attributes}", width)
    for box in _boxes(root):
        element = box.element
        if element is not None and element.get_attribute("id") == "t":
            return box.border_box.height
    raise AssertionError("no box")


def _text(html, columns=30, **options):
    page = renderer.Page(dom.parse(BASE + html))
    return renderer.TextBackend(columns=columns, **options).render(page).to_string()


# -- vertical-align -----------------------------------------------------------

# (value, then for a 10px and a 60px box: how far its bottom is above the
# baseline, the line's height and the baseline's distance from its top)
_ALIGNMENTS = [
    ("baseline", (0, 30, 22), (0, 68, 60)),
    ("sub", (-5, 30, 22), (-5, 63, 55)),
    ("super", (7.67, 30, 22), (7.67, 75.67, 67.67)),
    ("middle", (0.5, 30, 22), (-24.5, 60, 35.5)),
    ("text-top", (9, 30, 22), (-41, 63, 22)),
    ("text-bottom", (-5, 30, 22), (-5, 63, 55)),
    ("top", (12, 30, 22), (-38, 60, 22)),
    ("bottom", (-8, 30, 22), (-8, 60, 52)),
    ("5px", (5, 30, 22), (5, 73, 65)),
    ("50%", (10, 30, 22), (10, 78, 70)),
    ("-50%", (-10, 32, 22), (-10, 60, 50)),
]


@pytest.mark.parametrize(("value", "small", "large"), _ALIGNMENTS)
def test_vertical_align_of_an_inline_block(value, small, large):
    for height, expected in ((10, small), (60, large)):
        style = f"height:{height}px;vertical-align:{value}"
        (line,) = _lines(f"<div>x<i style='{style}'></i></div>")
        box = next(f for f in line.fragments if not f.text)
        got = (
            line.baseline - box.rect.bottom,
            line.rect.height,
            line.baseline - line.rect.y,
        )
        assert got == pytest.approx(expected, abs=0.01)


@pytest.mark.parametrize(
    ("boxes", "height", "baseline"),
    [
        ([(70, "top"), (50, "bottom")], 70, 22),
        ([(50, "top"), (70, "bottom")], 70, 62),
        ([(70, "top"), (50, "bottom"), (40, "baseline")], 70, 40),
        ([(70, "bottom"), (40, "baseline")], 70, 62),
        ([(70, "top"), (70, "bottom"), (40, "baseline")], 70, 40),
    ],
)
def test_the_tallest_group_places_the_baseline(boxes, height, baseline):
    inner = "".join(
        f"<i style='height:{h}px;vertical-align:{value}'></i>" for h, value in boxes
    )
    (line,) = _lines(f"<div>x{inner}</div>")
    assert (line.rect.height, line.baseline - line.rect.y) == (height, baseline)


def test_shifts_add_up_through_nested_inline_boxes():
    span = "<span style='vertical-align:5px'>"
    (line,) = _lines(f"<div>a{span}b{span}c</span></span></div>")
    offsets = {f.text: line.baseline - f.baseline for f in line.fragments}
    assert offsets == {"a": 0, "b": 5, "c": 10}
    assert [line.baseline - ib.baseline for ib in line.inline_boxes] == [5, 10]


def test_a_top_group_holds_its_descendants_and_nests():
    (line,) = _lines(
        "<div>a<span style='vertical-align:top'>b"
        "<span style='vertical-align:10px'>c</span>"
        "<span style='vertical-align:bottom'>d</span></span></div>"
    )
    tops = {f.text: f.baseline - line.rect.y for f in line.fragments}
    assert line.rect.height == 40
    assert tops["b"] - tops["c"] == 10
    assert tops["d"] == line.rect.height - 8


@pytest.mark.parametrize(
    ("html", "top", "height"),
    [
        # Chrome sizes the line without the parent's shift, then moves the
        # group by it, so the box sticks out of the line.
        (
            (
                "<span style='vertical-align:5px;font-size:14px'>"
                "<i style='height:55px;vertical-align:bottom'></i>x</span>"
            ),
            -5,
            55,
        ),
        (
            (
                "<span style='vertical-align:5px'>"
                "<i style='height:55px;vertical-align:top'></i>x</span>"
            ),
            -5,
            55,
        ),
        (
            (
                "<span style='vertical-align:5px;font-size:14px'>"
                "<i style='height:55px;margin:5px 0;vertical-align:bottom'></i>x</span>"
            ),
            0,
            65,
        ),
        (
            (
                "<span style='vertical-align:bottom;font-size:14px;line-height:normal'>"
                "<span style='vertical-align:sub'>"
                "<i style='height:36px;vertical-align:bottom'></i>x</span></span>"
            ),
            3.8,
            36,
        ),
    ],
)
def test_a_top_or_bottom_box_keeps_its_parents_shift(html, top, height):
    (line,) = _lines(f"<div style='line-height:1'>{html}</div>")
    box = next(f for f in line.fragments if not f.text)
    assert box.box.border_box.y - line.rect.y == pytest.approx(top, abs=0.01)
    assert line.rect.height == pytest.approx(height, abs=0.01)


@pytest.mark.parametrize("value", ["1e308px", "-1e308px", "1e300%"])
def test_a_huge_shift_stays_finite(value):
    html = (
        f"<p>a<span style='vertical-align:{value}'>b"
        f"<span style='vertical-align:{value}'>c</span></span></p><p>d</p>"
    )
    for line in _lines(html):
        for fragment in line.fragments:
            assert abs(fragment.baseline) < 1e9


def test_middle_without_an_x_height_takes_half_the_font_size():
    html = "<div>x<i style='height:10px;vertical-align:middle'></i></div>"
    (line,) = _lines(html, measurer=Fixed(x_height=False))
    box = next(f for f in line.fragments if not f.text)
    assert line.baseline - box.rect.bottom == 0


def test_a_parents_underline_stays_below_a_raised_child():
    commands = _commands("<div><u>a<span style='vertical-align:8px'>b</span></u></div>")
    texts = {c.text: c.origin.y for c in commands if isinstance(c, DrawText)}
    lines = [c.start.y for c in commands if isinstance(c, DrawLine)]
    assert texts["a"] - texts["b"] == 8
    assert len(set(lines)) == 1


def test_an_inline_background_follows_its_baseline():
    (red,) = [
        c
        for c in _commands(
            "<div>a<span style='vertical-align:8px;background:red'>b</span></div>"
        )
        if isinstance(c, FillRect) and c.color[:3] == (255, 0, 0)
    ]
    (line,) = _lines("<div>a<span style='vertical-align:8px'>b</span></div>")
    assert red.rect.y == line.baseline - 8 - 19


@pytest.mark.parametrize(
    "html",
    [
        "a<sup>1</sup> b<sub>2</sub> c<span style='vertical-align:3px'>d</span>",
        "<h1>T<sup>1</sup><sub>2</sub></h1>",
        "x<sup><sup><sup>3</sup></sup></sup>",
    ],
)
def test_text_mode_keeps_a_line_of_text_on_one_row(html):
    page = renderer.Page(dom.parse("<body style='margin:0'>" + html))
    assert "\n" not in renderer.TextBackend(columns=30).render(page).to_string()


@pytest.mark.parametrize(
    "html",
    [
        "<div style='display:flex'><div>a<sup>b</sup></div></div>",
        "<table><tr><td>a<sup>b</sup></td><td>c</td></tr></table>",
        "<ul><li>a<sup>b</sup></li></ul>",
        "<div style='float:left;height:9px;width:9px'></div><p>a<sup>b</sup></p>",
        "<p>a<sup style='position:relative;top:0'>b</sup></p>",
    ],
)
def test_vertical_align_inside_other_layouts(html):
    drawn = {text: y for text, _x, y in _drawn(html)}
    assert drawn["a"] - drawn["b"] == pytest.approx(20 / 3 + 1, abs=0.1)


def test_controls_in_a_line():
    (line, *_) = _lines("<div>x<progress></progress><textarea rows=1></textarea></div>")
    progress, area = [f for f in line.fragments if not f.text]
    assert progress.rect.bottom - line.baseline == pytest.approx(0.2 * 20, abs=0.01)
    # Chrome's textarea stays on the baseline.
    assert area.rect.bottom - line.baseline == pytest.approx(0, abs=0.01)


@pytest.mark.slow
def test_a_deep_nest_of_spans():
    html = "<span style='vertical-align:1px'>a " * 2000
    lines = _lines(html, 800)
    assert sum(f.text == "a" for line in lines for f in line.fragments) == 2000


# -- letter-spacing and word-spacing ------------------------------------------


def _fragments(html, width=600):
    return [
        (f.text, round(f.rect.x, 2), round(f.rect.width, 2))
        for line in _lines(html, width)
        for f in line.fragments
    ]


def test_letter_spacing_follows_every_cluster():
    assert _fragments("<div style='letter-spacing:5px'>abc</div>") == [
        ("abc", 0, round(3 * (ADVANCE + 5), 2))
    ]
    right = "<div style='letter-spacing:5px;text-align:right'>abc</div>"
    ((_, x, width),) = _fragments(right)
    assert x + width == pytest.approx(600, abs=0.01)


def test_a_combining_mark_adds_no_spacing():
    ((_, _, width),) = _fragments("<div style='letter-spacing:5px'>é</div>")
    assert width == round(ADVANCE + 5, 2)


def test_a_hyphen_at_a_soft_hyphen_gets_none():
    lines = _lines("<div style='letter-spacing:5px;width:60px'>abc&shy;def</div>")
    hyphen = lines[0].fragments[-1]
    assert hyphen.text == "abc-" or hyphen.rect.width == pytest.approx(
        ADVANCE, abs=0.01
    )


def test_negative_letter_spacing_never_makes_a_negative_width():
    _page, root = _layout(
        "<div id=t style='width:max-content;letter-spacing:-30px'>abc</div>"
    )
    assert all(box.border_box.width >= 0 for box in _boxes(root))


def test_a_removed_trailing_space_takes_its_spacing():
    html = "<div style='letter-spacing:5px;text-align:right'>ab </div>"
    ((_, x, width),) = _fragments(html)
    assert x + width == pytest.approx(600, abs=0.01)


@pytest.mark.parametrize(
    ("text", "spaces"),
    [("a b", 1), ("a\u00a0b", 1), ("a\u3000b", 0), ("a\u2003b", 0)],
)
def test_word_spacing_goes_to_spaces_and_no_break_spaces(text, spaces):
    def width(spacing):
        html = f"<div style='word-spacing:{spacing}px'>{text}</div>"
        return sum(w for _text_, _x, w in _fragments(html))

    assert width(10) == pytest.approx(width(0) + 10 * spaces, abs=0.02)


def test_a_letter_spaced_space_gets_both():
    html = "<div style='letter-spacing:5px;word-spacing:10px'>a b</div>"
    assert _fragments(html)[1][2] == round(ADVANCE + 15, 2)


@pytest.mark.parametrize(
    ("spacing", "stop"),
    [("letter-spacing:5px", 136.34), ("word-spacing:10px", 176.34)],
)
def test_tab_stops_include_the_spacing_of_a_space(spacing, stop):
    html = f"<div style='{spacing};white-space:pre'>a\tb</div>"
    assert _fragments(html)[-1][1] == pytest.approx(stop, abs=0.01)


def test_percentages_of_spacing_refer_to_the_font_size():
    fragments = _fragments("<div style='letter-spacing:10%'>ab</div>")
    assert fragments[0][2] == round(2 * (ADVANCE + 2), 2)
    fragments = _fragments("<div style='word-spacing:50%'>a b</div>")
    assert fragments[1][2] == round(ADVANCE + 10, 2)


def test_draw_text_carries_the_letter_spacing():
    commands = _commands("<p style='letter-spacing:2px;word-spacing:10px'>ab cd ef</p>")
    drawn = [c for c in commands if isinstance(c, DrawText)]
    assert {c.letter_spacing for c in drawn} == {2}
    # Each widened space ends a run, so every word starts where layout put it.
    step = 2 * (ADVANCE + 2) + ADVANCE + 12
    assert [c.origin.x for c in drawn] == pytest.approx([0, step, 2 * step])
    assert all(c.letter_spacing == 0 for c in _commands("<p>ab</p>")[1:])


def test_raster_draws_letter_spacing():
    def ink(spacing):
        html = f"<body style='margin:0;letter-spacing:{spacing}px'>ll</body>"
        image = renderer.Page(dom.parse(html)).display_list(width=60)
        buffer = renderer.RasterBackend(60, 20)
        buffer.draw(image)
        picture = buffer.to_image()
        columns = [
            x
            for x in range(60)
            if any(picture.rgba[4 * (y * 60 + x)] < 128 for y in range(20))
        ]
        return columns[-1] - columns[0]

    assert ink(10) == ink(0) + 10


@pytest.mark.parametrize(
    ("html", "rows"),
    [
        ("<p style='letter-spacing:1px'>ab cd</p>", "ab cd"),
        ("<p style='letter-spacing:8px'>ab cd</p>", "a b   c d"),
        ("<p style='word-spacing:16px'>ab cd</p>", "ab   cd"),
    ],
)
def test_text_mode_snaps_spacing(html, rows):
    assert _text(html).strip("\n") == rows


@pytest.mark.slow
@pytest.mark.parametrize("value", ["1e308px", "-1e308px", "1e300%", "1e8px"])
@pytest.mark.parametrize("name", ["letter-spacing", "word-spacing"])
def test_a_huge_spacing_renders(name, value):
    html = (
        f"<p style='{name}:{value}'>abc def</p>"
        f"<p style='text-align:justify;{name}:{value}'>{'a b ' * 30}</p>"
    )
    page = renderer.Page(dom.parse(html))
    grid = renderer.TextBackend(columns=30).render(page)
    assert grid.width <= 10_000
    canvas = renderer.RasterBackend(300, 100)
    canvas.draw(page.display_list(width=300))


def test_max_content_never_wraps_its_text():
    generator = random.Random(64)
    modes = ["normal", "pre", "nowrap", "pre-wrap", "pre-line", "break-spaces"]
    for _ in range(150):
        # No soft hyphens: a line reserves the hyphen of one that ends it.
        words = ["a", "bb", "ccc", " ", "  ", "-", "\u4e2d", "e\u0301"]
        text = "".join(generator.choices(words, k=generator.randint(1, 12)))
        if not text.strip():
            continue
        style = (
            f"width:max-content;white-space:{generator.choice(modes)};"
            f"letter-spacing:{generator.choice([-2, 0, 0.5, 7])}px;"
            f"word-spacing:{generator.choice([-3, 0, 9])}px"
        )
        lines = _lines(f"<div style='{style}'>{text}</div>")
        assert len(lines) <= 1, (style, text)


# -- text-overflow ------------------------------------------------------------


def test_ellipsis_drops_characters_and_leaves_layout_alone():
    html = "<div class=e>abcdefghijklmnop</div>"
    assert _drawn(html) == [("abcdefg…", 0, 22)]
    (line,) = _lines(html)
    assert line.fragments[0].text == "abcdefghijklmnop"


@pytest.mark.parametrize(
    ("html", "texts"),
    [
        ("<div class=e>abcdefgh</div>", ["abcdefgh"]),
        ("<div class=e style='width:5px'>abc</div>", ["a…"]),
        ("<div class=e>abcd <i style='width:50px'></i></div>", ["abcd …"]),
        (
            "<div class=e>abcdefghijk<div>qrstuvwxyzabc</div>defghijklmnop</div>",
            ["abcdefg…", "qrstuvwxyzabc", "defghij…"],
        ),
        ("<div class=e style='display:flex'>abcdefghijk</div>", ["abcdefghijk"]),
        ("<div class=e style='overflow:visible'>abcdefghijk</div>", ["abcdefghijk"]),
        ("<div class=e style='white-space:pre'>abcdefgh   </div>", ["abcdefg…"]),
        (
            "<div class=e style='white-space:normal'>abcdefghijk lm</div>",
            ["abcdefg…", "lm"],
        ),
        (
            "<div class=e style='text-overflow:clip \"~\"'>abcdefghijk</div>",
            ["abcdefg~"],
        ),
        (
            "<div style='display:flex'><div class=e>abcdefghijk</div></div>",
            ["abcdefg…"],
        ),
        ("<table><tr><td><div class=e>abcdefghijk</div></table>", ["abcdefg…"]),
        (
            (
                "<button class=e style='font:inherit;padding:0;border:0'>"
                "abcdefghijk</button>"
            ),
            ["abcdefg…"],
        ),
        (
            "<input class=e value=abcdefghijk style='font:inherit;padding:0'>",
            ["abcdefg…"],
        ),
    ],
)
def test_where_an_ellipsis_appears(html, texts):
    assert [text for text, _x, _y in _drawn(html)] == texts


def test_the_ellipsis_takes_the_blocks_style():
    commands = _commands(
        "<div class=e><u style='color:red;background:blue'>abcdefghijk</u></div>"
    )
    drawn = [c for c in commands if isinstance(c, DrawText)]
    assert [(c.text, c.color[:3]) for c in drawn] == [
        ("abcdefg", (255, 0, 0)),
        ("…", (0, 0, 0)),
    ]
    underlines = [c for c in commands if isinstance(c, DrawLine)]
    assert {round(c.end.x, 2) for c in underlines} == {round(7 * ADVANCE, 2)}
    backgrounds = [
        c for c in commands if isinstance(c, FillRect) and c.color[:3] == (0, 0, 255)
    ]
    assert backgrounds[-1].rect.width > 100


def test_a_right_to_left_line_is_cut_at_the_left():
    drawn = _drawn("<div class=e style='direction:rtl'>abcdefghijklmnop</div>")
    assert [text for text, _x, _y in drawn] == ["jklmnop", "…"]
    assert drawn[1][1] < drawn[0][1]


@pytest.mark.parametrize(
    ("options", "expected"),
    [
        ({}, "abcdefghi…"),
        ({"ascii": True}, "abcdefg..."),
        ({"overflow": "wrap"}, "abcdefghij\nklmnop"),
    ],
)
def test_text_backend_ellipsis(options, expected):
    html = "<div class=e style='width:80px'>abcdefghijklmnop</div>"
    assert _text(html, **options).strip("\n") == expected


def test_a_long_line_of_spans_takes_linear_time():
    def calls(count):
        measurer = Fixed()
        html = "<span>a</span>" * count
        _commands(
            f"<div class=e style='letter-spacing:1px'>{html}</div>", 600, measurer
        )
        return measurer.calls

    assert calls(2000) <= 2 * calls(1000) + 50


# -- line clamping ------------------------------------------------------------

_FIVE = "aaaa<br>bbbb<br>cccc<br>dddd<br>eeee"


@pytest.mark.parametrize(
    ("markup", "height"),
    [
        (f">{_FIVE}", 60),
        (f"style='padding:10px'>{_FIVE}", 80),
        (f"style='height:200px'>{_FIVE}", 200),
        (f"style='min-height:80px'>{_FIVE}", 80),
        (f"style='max-height:45px'>{_FIVE}", 45),
        ("><p style='margin:20px 0'>a<br>b</p><p style='margin:20px 0'>c<br>d</p>", 80),
        (
            (
                "style='-webkit-line-clamp:3'><p style='margin:0'>a<br>b</p>"
                "<p style='margin:0 0 20px;padding-bottom:7px'>c<br>d</p><p>e<br>f</p>"
            ),
            97,
        ),
        ("><p style='margin:0 0 20px'>a<br>b</p>", 80),
        ("><div style='display:flow-root'>a<br>b</div>c", 90),
        ("><div style='padding-bottom:3px'>a<br>b</div><div></div>", 63),
        (">a<br>b<br>", 60),
        (">a<br>b<div></div>", 60),
        (">a<br>b<div style='float:left;width:10px;height:10px'></div>", 60),
        ("style='display:block'>a<br>b<br>c", 90),
        ("style='display:flow-root'>a<br>b<br>c", 90),
        (">a<div style='float:left;width:9px;height:9px'></div><br>b<br>c", 60),
    ],
)
def test_clamped_height(markup, height):
    assert _height(markup) == height


def test_the_clamped_line_gets_an_ellipsis_and_the_rest_is_still_painted():
    drawn = [t for t, _x, _y in _drawn("<div class=c>aaaa bbbb<br>cc</div>")]
    assert drawn == ["aaaa", "bbbb…", "cc"]


@pytest.mark.parametrize(
    ("html", "texts"),
    [
        ("<div class=c>a<br>b<br></div>", ["a", "b"]),
        ("<div class=c>a<br>b<div></div></div>", ["a", "b…"]),
        ("<div class=c>a<br>b <div>c</div></div>", ["a", "b…", "c"]),
        ("<div class=c>a<br>bbbbbbbb c</div>", ["a", "bbbbbbb…", "c"]),
        (
            "<div class=c style='text-overflow:clip'>a<br>b<br>c</div>",
            ["a", "b…", "c"],
        ),
        (
            "<div class=c><div style='display:flow-root'>x<br>y<br>z</div>a</div>",
            ["x", "y", "z", "a"],
        ),
    ],
)
def test_which_line_is_clamped(html, texts):
    assert [t for t, _x, _y in _drawn(html)] == texts


def test_intrinsic_widths_ignore_the_clamp():
    html = "<div class=c style='width:max-content'>a<br>b<br>cccccccc</div>"
    _page, root = _layout(html)
    widths = [box.border_box.width for box in _boxes(root) if box.element is not None]
    assert max(w for w in widths if w < 600) == pytest.approx(8 * ADVANCE)


def test_text_mode_clamps_in_wrap_mode_too():
    html = "<div class=c style='width:80px'>aaaa bbbb cccc dddd eeee ffff</div>"
    assert _text(html, overflow="wrap").strip("\n") == "aaaa bbbb\ncccc dddd…"


def test_a_webkit_box_without_a_clamp_is_a_flex_line():
    html = (
        "<div style='display:-webkit-box'><span>aa</span><span>bb</span></div>"
        "<div style='display:-webkit-box;-webkit-box-orient:vertical'>"
        "<span>cc</span><span>dd</span></div>"
    )
    drawn = _drawn(html)
    assert drawn[0][2] == drawn[1][2]
    assert drawn[2][2] < drawn[3][2]


# -- text-wrap: balance -------------------------------------------------------

_SENTENCE = "The quick brown fox jumps over the lazy dog and then rests well"


@pytest.mark.parametrize(
    ("width", "style", "lines"),
    [
        (
            300,
            "balance",
            ["The quick brown fox", "jumps over the lazy", "dog and then rests well"],
        ),
        (
            300,
            "auto",
            ["The quick brown fox", "jumps over the lazy dog", "and then rests well"],
        ),
        (
            500,
            "balance",
            ["The quick brown fox jumps over", "the lazy dog and then rests well"],
        ),
        (
            500,
            "pretty",
            ["The quick brown fox jumps over the lazy", "dog and then rests well"],
        ),
        (
            500,
            "stable",
            ["The quick brown fox jumps over the lazy", "dog and then rests well"],
        ),
    ],
)
def test_balance(width, style, lines):
    html = f"<div style='width:{width}px;text-wrap:{style}'>{_SENTENCE}</div>"
    assert _line_texts(html) == lines


def test_each_part_between_forced_breaks_is_balanced():
    html = f"<div style='width:500px;text-wrap:balance'>{_SENTENCE}<br>{_SENTENCE}"
    assert _line_texts(html)[1::2] == ["the lazy dog and then rests well"] * 2


def test_balance_leaves_long_blocks_and_floats_alone():
    for html in (
        f"<div style='width:130px;text-wrap:balance'>{_SENTENCE}</div>",
        (
            "<div style='width:300px;text-wrap:balance'>"
            f"<div style='float:left;width:9px;height:9px'></div>{_SENTENCE}</div>"
        ),
    ):
        assert _line_texts(html) == _line_texts(html.replace("balance", "auto"))


def test_balanced_text_keeps_its_alignment_and_indent():
    html = (
        "<div style='width:500px;text-wrap:balance;text-align:right;"
        f"text-indent:100px'>{_SENTENCE}</div>"
    )
    lines = _lines(html)
    assert [line.rect.right for line in lines] == pytest.approx([500, 500])
    assert lines[0].fragments[0].rect.x >= 100


@pytest.mark.parametrize("display", ["flow-root", "flex", "grid", "table"])
def test_clamping_beside_floats_passes_over_formatting_contexts(display: str) -> None:
    # The float pass positions blocks, but not those laid out on their own.
    html = (
        "<div style='display:-webkit-box;-webkit-box-orient:vertical;"
        "-webkit-line-clamp:1'><div style='float:left;width:9px;height:9px'></div>"
        f"<div><p>a</p><div style='display:{display}'>b</div></div></div>"
    )
    assert _line_texts(html)[0] == "a"
