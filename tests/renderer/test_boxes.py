"""Tests for ``fastenough.renderer.boxes``."""

from __future__ import annotations

import pytest

from fastenough import css, dom, renderer
from fastenough.renderer.boxes import build_box_tree


def _build(html: str) -> renderer.BlockBox:
    doc = dom.parse(html)
    resolver = css.StyleResolver(
        user_agent=css.default_stylesheet(),
        author=css.document_stylesheets(doc),
    )
    return build_box_tree(doc, resolver)


def test_display_none_omits_subtree() -> None:
    root = _build(
        "<style>.hide { display: none }</style><div class='hide'><p>no</p></div><p>yes</p>"
    )
    body = root.children[0]
    assert isinstance(body, renderer.BlockBox)
    assert len(body.children) == 1
    assert body.children[0].element.local_name == "p"


def test_display_contents_promotes_children() -> None:
    root = _build(
        "<style>.wrap { display: contents }</style><div class='wrap'><p>a</p><p>b</p></div>"
    )
    body = root.children[0]
    assert [c.element.local_name for c in body.children] == ["p", "p"]


def test_anonymous_block_boxes_around_inline_beside_block() -> None:
    root = _build("<div>before<p>mid</p>after</div>")
    div = root.children[0].children[0]
    assert isinstance(div, renderer.BlockBox)
    assert len(div.children) == 3
    assert isinstance(div.children[0], renderer.BlockBox)
    assert div.children[0].is_anonymous
    assert div.children[0].element is None
    assert div.children[1].element.local_name == "p"
    assert isinstance(div.children[2], renderer.BlockBox)
    assert div.children[2].is_anonymous


def test_whitespace_only_inline_run_between_blocks_is_dropped() -> None:
    root = _build("<div>  <p>a</p>  <p>b</p>  </div>")
    div = root.children[0].children[0]
    assert [c.element.local_name for c in div.children] == ["p", "p"]


def test_inline_containing_block_splits_inline_box() -> None:
    root = _build("<span>left<p>mid</p>right</span>")
    body = root.children[0]
    assert len(body.children) == 3
    assert body.children[0].is_anonymous
    assert body.children[1].element.local_name == "p"
    assert body.children[2].is_anonymous


def test_br_and_img_alt() -> None:
    root = _build(
        "<p>a<br><img src='x.png' alt='logo'><img src='y.png' alt=''><img src='z.png'></p>"
    )
    p = root.children[0].children[0]
    assert isinstance(p.children[0], renderer.TextBox)
    assert p.children[0].text == "a"
    assert isinstance(p.children[1], renderer.LineBreakBox)
    assert isinstance(p.children[2], renderer.TextBox)
    assert p.children[2].text == "[logo]"
    assert len(p.children) == 3


def test_before_after_attr_and_nested_quotes() -> None:
    html = """
    <style>
      .tag::before { content: "[" attr(data-k) "] "; }
      .tag::after { content: "!"; }
      q { quotes: "«" "»" "\u2039" "\u203a"; }
    </style>
    <p class="tag" data-k="v"><q>outer <q>inner</q></q></p>
    """
    root = _build(html)
    p = root.children[0].children[0]
    assert isinstance(p.children[0], renderer.InlineBox)
    assert p.children[0].pseudo_element == "::before"
    assert p.children[0].children[0].text == "[v] "
    assert isinstance(p.children[-1], renderer.InlineBox)
    assert p.children[-1].pseudo_element == "::after"
    assert p.children[-1].children[0].text == "!"

    # Check quote depth on inner <q>
    outer_q = p.children[1]
    assert outer_q.children[0].children[0].text == "«"
    inner_q = outer_q.children[2]
    assert inner_q.children[0].children[0].text == "\u2039"
    assert inner_q.children[2].children[0].text == "\u203a"
    assert outer_q.children[3].children[0].text == "»"


@pytest.mark.parametrize(
    ("list_style", "expected"),
    [
        ("disc", "• "),
        ("circle", "◦ "),
        ("square", "▪ "),
        ("decimal", "2. "),
        ("lower-alpha", "b. "),
        ("upper-alpha", "B. "),
        ("lower-roman", "ii. "),
        ("upper-roman", "II. "),
        ("georgian", "ბ. "),
        ("cjk-decimal", "二、"),
        ("no-such-style", "2. "),
    ],
)
def test_marker_list_style_types(list_style: str, expected: str) -> None:
    html = f"<ol style='list-style-type: {list_style}'><li>one</li><li>two</li></ol>"
    root = _build(html)
    ol = root.children[0].children[0]
    li2 = ol.children[1]
    assert li2.marker is not None
    assert li2.marker.is_outside is True
    assert li2.marker.text == expected


def test_marker_inside_and_custom_content() -> None:
    html = """
    <style>
      li.in { list-style-position: inside; }
      li.custom::marker { content: ">> "; }
    </style>
    <ul><li class="in">a</li><li class="custom">b</li></ul>
    """
    root = _build(html)
    ul = root.children[0].children[0]
    li_in, li_custom = ul.children
    assert li_in.marker is None
    assert isinstance(li_in.children[0], renderer.MarkerBox)
    assert li_in.children[0].text == "• "
    assert li_custom.marker is not None
    assert li_custom.marker.text == ">> "
    assert li_custom.marker.custom_content is True


def test_content_with_alt_text_keeps_pseudo_and_marker_boxes() -> None:
    html = """
    <style>
      p::before { content: "X" / "alt"; }
      li::marker { content: "Y" / "alt"; }
    </style>
    <p>body</p>
    <ul><li>item</li></ul>
    """
    root = _build(html)
    body = root.children[0]
    p, ul = body.children[0], body.children[1]
    assert isinstance(p.children[0], renderer.InlineBox)
    assert p.children[0].pseudo_element == "::before"
    assert p.children[0].children[0].text == "X"
    li = ul.children[0]
    assert li.marker is not None
    assert li.marker.text == "Y"
    assert li.marker.custom_content is True


@pytest.mark.parametrize(
    "display", ["table", "flex", "grid", "flow-root", "inline-block", "inline-flex"]
)
def test_fallback_display_types(display: str) -> None:
    root = _build(f"<div style='display: {display}'>x</div>")
    el = root.children[0].children[0]
    assert isinstance(el, renderer.BlockBox)
    assert el.is_inline_block is display.startswith("inline")


def test_inline_svg_is_an_empty_replaced_box_with_default_and_attribute_sizes():
    doc = dom.parse(
        '<!doctype html><p><svg id="a"><title>secret</title><text>invisible</text></svg><svg id="b" width="40" height="20"></svg></p>'
    )
    page = renderer.Page(doc)
    tree = page.layout()
    found = {}
    stack = [tree]
    while stack:
        box = stack.pop()
        if box.element is not None and box.element.get_attribute("id"):
            found[box.element.get_attribute("id")] = box
        stack.extend(box.children)
    assert isinstance(found["a"], renderer.ReplacedBox)
    assert (found["a"].border_box.width, found["a"].border_box.height) == (300, 150)
    assert (found["b"].border_box.width, found["b"].border_box.height) == (40, 20)
    output = renderer.TextBackend(columns=80).render(page).to_string()
    assert "secret" not in output
    assert "invisible" not in output
