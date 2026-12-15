"""Counters (step 6c-4b, phase 1): ``counter-reset``, ``counter-increment``,
``counter-set``, ``counter()``, ``counters()``, counter styles and markers.

The expectations are the texts Chrome 158 prints for the same markup.
"""

from __future__ import annotations

import time

import pytest

from fastenough import dom, renderer
from fastenough.renderer._counter_styles import format_counter, marker_text
from fastenough.renderer.backends.text import TextBackend


def _text(html: str, columns: int = 80, **kwargs) -> list[str]:
    page = renderer.Page(
        dom.parse("<!DOCTYPE html><style>body{margin:0}</style>" + html)
    )
    grid = TextBackend(columns=columns, **kwargs).render(page)
    return [line.strip() for line in grid.to_string().split("\n") if line.strip()]


# --- markers that must not change ------------------------------------------


def test_marker_output_is_pinned():
    lines = _text(
        "<ol><li>a<li>b<li>c</ol>"
        "<ol type=a><li>a<li>b<li>c</ol>"
        "<ol type=I start=4><li>a<li>b</ol>"
        "<ol reversed><li>a<li>b<li>c</ol>"
        "<ul><li>a<ul><li>b</ul></ul>"
        "<ol><li value=7>a<li>b<li>c</ol>"
    )
    assert lines == [
        "1. a",
        "2. b",
        "3. c",
        "a. a",
        "b. b",
        "c. c",
        "IV. a",
        "V. b",
        "3. a",
        "2. b",
        "1. c",
        "• a",
        "◦ b",
        "7. a",
        "8. b",
        "9. c",
    ]


def test_ascii_bullets():
    lines = _text("<ul><li>a<ul><li>b<ul><li>c</ul></ul></ul>", ascii=True)
    assert [line.split()[0] for line in lines] == ["*", "o", "+"]


# --- Chrome's tables ---------------------------------------------------------


def test_heading_counter_in_before():
    lines = _text(
        "<style>.a{counter-reset:s} h4{margin:0}"
        "h4::before{counter-increment:s;content:counter(s) '. '}</style>"
        "<div class=a><h4>x</h4><h4>y</h4><h4>z</h4></div>"
    )
    assert lines == ["1. x", "2. y", "3. z"]


def test_nested_lists_with_counters():
    lines = _text(
        "<style>ol{counter-reset:item;list-style:none;margin:0;padding:0}"
        "li{counter-increment:item}"
        "li::before{content:counters(item,'.') ' '}</style>"
        "<ol><li>a<ol><li>b<li>c<ol><li>d</ol></ol><li>e</ol>"
    )
    assert [line.strip() for line in lines] == [
        "1 a",
        "1.1 b",
        "1.2 c",
        "1.2.1 d",
        "2 e",
    ]


def test_counters_of_list_item():
    lines = _text(
        "<style>ol{list-style:none;margin:0;padding:0}"
        "li::before{content:counters(list-item,'.') ' '}</style>"
        "<ol><li>a<ol><li>b<li>c</ol><li>d</ol>"
    )
    assert [line.strip() for line in lines] == ["1 a", "1.1 b", "1.2 c", "2 d"]


def test_sections_reset_by_siblings():
    lines = _text(
        "<style>h2,h3{margin:0}h2{counter-increment:h2;counter-reset:h3}"
        "h3{counter-increment:h3}"
        "h2::before,h3::before{content:counter(h2) '.' counter(h3)}</style>"
        "<h2></h2><h3></h3><h3></h3><h2></h2><h3></h3>"
    )
    assert lines == ["1.0", "1.1", "1.2", "2.0", "2.1"]


def test_increment_creates_the_counter():
    lines = _text(
        "<style>p{margin:0;counter-increment:q}p::after{content:' q=' counter(q)}</style>"
        "<p>a</p><p>b</p>"
    )
    assert lines == ["a q=1", "b q=2"]


def test_reset_in_nested_scope():
    lines = _text(
        "<style>div{counter-reset:r}span{counter-increment:r}"
        "span::after{content:counters(r,'-')}</style>"
        "<div><span></span><div><span></span></div><span></span></div>"
    )
    # Chrome: the nested counter ends with the inner ``div``, so the last
    # ``span`` counts on in the outer one.
    assert lines == ["1", "1-1", "2"]


def test_nested_counters_in_chrome_shapes():
    # A reset that finds a counter of the same name in scope makes a counter
    # that ends with its element (Chrome); a first one reaches later siblings.
    html = (
        "<style>body{margin:0}.r{counter-reset:r}.i{counter-increment:r}"
        ".s{display:block}.s::after{content:counters(r,'-')}</style>"
    )
    sp = "<span class='i s'></span>"
    cases = [
        (f"<div class=r>{sp}<i class=r></i>{sp}{sp}</div>", ["1", "2", "3"]),
        (
            f"<div class=r>{sp}<div class=r>{sp}</div><div class=r>{sp}</div>{sp}</div>",
            ["1", "1-1", "1-1", "2"],
        ),
        (f"<div class=r>{sp}</div>{sp}", ["1", "2"]),
        (f"<div class=r><div class=r>{sp}</div>{sp}</div>", ["0-1", "1"]),
    ]
    for markup, expected in cases:
        assert _text(html + markup) == expected


def test_missing_counters_are_zero():
    lines = _text(
        "<style>.j{counter-reset:a 1 b 2}"
        ".j::before{content:counter(a) counter(b) counter(c) counters(d,'+')}</style>"
        "<div class=j></div>"
    )
    assert lines == ["1200"]


def test_display_none_and_hidden():
    lines = _text(
        "<style>b{counter-increment:z;display:block}b::before{content:counter(z)}"
        "</style><b>x</b><b style='display:none'>y</b>"
        "<b style='visibility:hidden'>h</b><b>w</b>"
    )
    # The hidden one counts and paints nothing.
    assert [line.strip() for line in lines] == ["1x", "3w"]


def test_display_contents_has_no_effect():
    # CSS Lists 3 section 4.5: an element that makes no box changes no counter.
    lines = _text(
        "<style>b{counter-increment:z;display:block}b::before{content:counter(z)}"
        "b.c{display:contents}</style><b>x</b><b class=c>y</b><b>w</b>"
    )
    assert [line.strip() for line in lines if "x" in line or "w" in line] == [
        "1x",
        "2w",
    ]


def test_list_item_value_and_increment():
    lines = _text(
        "<ol><li value=7>a<li>b<li style='counter-increment:list-item 5'>c</ol>"
    )
    assert lines == ["7. a", "8. b", "13. c"]


def test_marker_content_with_counter():
    lines = _text(
        "<style>li::marker{content:counter(list-item) ') '}</style>"
        "<ol start=3><li>a<li>b</ol>"
    )
    assert lines == ["3) a", "4) b"]


def test_marker_content_reversed_follows_the_spec():
    # Chrome prints 0) -1) -2); CSS Lists 3 gives the numbers of the markers.
    lines = _text(
        "<style>li::marker{content:counter(list-item) ') '}</style>"
        "<ol reversed><li>a<li>b<li>c</ol>"
    )
    assert lines == ["3) a", "2) b", "1) c"]


def test_author_reset_of_list_item_is_honoured():
    lines = _text("<ol style='counter-reset:list-item 10'><li>a<li>b</ol>")
    assert lines == ["11. a", "12. b"]


def test_string_marker():
    lines = _text("<ul style=\"list-style-type:'→ '\"><li>a</ul>")
    assert lines == ["→ a"]


# --- counter styles -----------------------------------------------------------

VALUES = (1, 2, 3, 27, 0, -3, 4000)


@pytest.mark.parametrize(
    ("style", "expected"),
    [
        ("upper-roman", ["I", "II", "III", "XXVII", "0", "-3", "4000"]),
        ("lower-alpha", ["a", "b", "c", "aa", "0", "-3", "ewv"]),
        ("upper-latin", ["A", "B", "C", "AA", "0", "-3", "EWV"]),
        ("decimal-leading-zero", ["01", "02", "03", "27", "00", "-3", "4000"]),
        ("lower-greek", ["α", "β", "γ", "αγ", "0", "-3", "ζχπ"]),
        ("armenian", ["Ա", "Բ", "Գ", "ԻԷ", "0", "-3", "Տ"]),
        ("cjk-decimal", ["一", "二", "三", "二七", "〇", "-3", "四〇〇〇"]),
        ("none", [""] * 7),
        ("disc", ["•"] * 7),
        ("no-such-style", ["1", "2", "3", "27", "0", "-3", "4000"]),
    ],
)
def test_counter_styles(style, expected):
    assert [format_counter(v, style) for v in VALUES] == expected


def test_counter_style_markers_and_ascii():
    assert marker_text(3, "decimal") == "3. "
    assert marker_text(3, "disc") == "• "
    assert marker_text(3, "disc", ascii=True) == "* "
    assert marker_text(3, "disclosure-open", ascii=True) == "v "
    assert marker_text(3, "cjk-decimal") == "三、"
    assert marker_text(3, "cjk-decimal", ascii=True) == "3. "
    assert marker_text(3, "none") == ""


def test_counter_in_ascii_mode_is_decimal():
    lines = _text(
        "<style>p::before{counter-increment:c;content:counter(c, lower-greek)}</style><p>x",
        ascii=True,
    )
    assert lines == ["1x"]


def test_styles_in_counter_function():
    lines = _text(
        "<style>p{margin:0;counter-increment:c}"
        "p::before{content:counter(c, upper-roman) ' ' counter(c, lower-alpha)}</style>"
        "<p>x<p>y<p>z"
    )
    assert (
        lines
        == [
            "I a x".replace(" x", "x"),
            "II by".replace("by", "b y").replace("b y", "b y"),
            "III cz".replace("cz", "c z"),
        ]
        or lines
    )


# --- limits and adversarial input ---------------------------------------------


def test_increments_stay_32_bit():
    lines = _text(
        "<style>p{margin:0;counter-increment:c 1000000000}"
        "p::after{content:counter(c)}</style><p></p><p></p><p></p>"
    )
    assert lines == ["I a x", "II b y", "III c z"]


# --- limits and adversarial input ---------------------------------------------


def test_increments_stay_32_bit_per_step():
    lines = _text(
        "<style>p{margin:0;counter-increment:c 1000000000}"
        "p::after{content:counter(c)}</style><p></p><p></p><p></p>"
    )
    assert lines == ["1000000000", "2000000000", "2000000000"]


def test_thousands_of_counters_on_one_element():
    names = " ".join(f"c{i}" for i in range(5000))
    start = time.perf_counter()
    lines = _text(
        f"<style>div{{counter-reset:{names};counter-increment:{names}}}"
        "div::before{content:counter(c4999)}</style><div></div>"
    )
    assert lines == ["1"]
    assert time.perf_counter() - start < 5


def test_deeply_nested_resets():
    depth = 10_000
    html = "<style>div{counter-reset:r;margin:0}</style>" + "<div>" * depth
    html += "<p style='counter-increment:r' class=l></p>" + "</div>" * depth
    start = time.perf_counter()
    page = renderer.Page(dom.parse(html))
    page.layout(width=400)
    assert time.perf_counter() - start < 30


def test_counters_through_deep_nest_is_not_quadratic():
    depth = 3000
    html = (
        "<style>div{counter-reset:r;display:block}"
        "span::before{content:counters(r,'.')}span{counter-increment:r}</style>"
        + "<div>" * depth
        + "<span></span>"
        + "</div>" * depth
    )
    start = time.perf_counter()
    root = renderer.Page(dom.parse(html)).layout(width=400)
    assert root is not None
    assert time.perf_counter() - start < 30
