"""Quirks mode in the cascade (HTML section 15)."""

from __future__ import annotations

import pytest

from fastenough import css, dom
from fastenough.css import serialize, supports


def _style(html: str, selector: str = "#t", mode: str | None = None):
    document = dom.parse(html)
    resolver = css.StyleResolver(
        author=css.document_stylesheets(document),
        document_mode=document.mode if mode is None else mode,
    )
    return resolver.computed_style(document.query_selector(selector))


@pytest.mark.parametrize(
    ("body", "name", "quirks", "standard"),
    [
        ("<form id=t></form>", "margin-bottom", 16.0, 0.0),
        ("<ul><li id=t>x</ul>", "list-style-position", "outside", "outside"),
        ("<li id=t>x</li>", "list-style-position", "inside", "outside"),
        ("<input id=t>", "box-sizing", "border-box", "content-box"),
        ("<textarea id=t></textarea>", "box-sizing", "border-box", "content-box"),
        ("<img id=t align=left>", "margin-right", 3.0, 0.0),
        ("<img id=t align=right>", "margin-left", 3.0, 0.0),
    ],
)
def test_user_agent_rules(body, name, quirks, standard):
    assert _style(body)[name] == quirks
    assert _style("<!DOCTYPE html>" + body)[name] == standard


@pytest.mark.parametrize(
    ("name", "quirks", "standard"),
    [
        ("font-size", 16.0, 20.0),
        ("font-weight", 400, 700),
        ("font-style", "normal", "italic"),
        ("text-wrap-mode", "wrap", "nowrap"),
        ("line-height", "normal", 40.0),
        ("text-align", "start", "center"),
    ],
)
def test_table_resets_inherited_text_properties(name, quirks, standard):
    page = (
        "<style>body { font: italic bold 20px/40px serif; white-space: nowrap;"
        " text-align: center }</style><table id=t><tr><td>x</table>"
    )
    assert _style(page)[name] == quirks
    assert _style("<!DOCTYPE html>" + page)[name] == standard


def test_table_inherits_color_as_in_chrome():
    quirks = _style("<body style=color:red><table id=t></table>")
    assert quirks["color"] == _style("<p id=t style=color:red>")["color"]


@pytest.mark.parametrize("mode", ["no-quirks", "limited-quirks"])
def test_only_quirks_mode_has_the_rules(mode):
    assert _style("<form id=t></form>", mode=mode)["margin-bottom"] == 0.0


def test_no_quirks_rules_without_the_default_user_agent_sheet():
    document = dom.parse("<form id=t></form>")
    resolver = css.StyleResolver(user_agent=(), document_mode="quirks")
    form = document.query_selector("form")
    assert resolver.computed_style(form)["margin-bottom"] == 0.0


# Layout applies the margin quirks (tests/renderer/test_quirks.py); the computed
# values keep the margins, as getComputedStyle does in browsers.
@pytest.mark.parametrize("body", ["<p id=t>x</p>", "<table><tr><td><p id=t></p>"])
def test_margin_quirks_leave_computed_values(body):
    style = _style(body)
    assert (style["margin-top"], style["margin-bottom"]) == (16.0, 16.0)


@pytest.mark.parametrize("keyword", ["-webkit-left", "-webkit-right", "-webkit-center"])
def test_descendant_alignment_keywords_parse_and_serialize(keyword):
    assert supports.supports("text-align", keyword)
    style = _style(f"<div style='text-align:{keyword}'><p id=t>x</p></div>")
    assert serialize.serialize_computed("text-align", style["text-align"]) == keyword


@pytest.mark.parametrize(
    ("page", "expected"),
    [
        ("<center><table id=t></table></center>", "start"),
        ("<div align=right><table><tr><td id=t>x</table></div>", "start"),
        ("<center><table><tr align=right><td id=t>x</table></center>", "-webkit-right"),
        # A plain alignment from a sheet is inherited into the table.
        ("<div style=text-align:center><table id=t></table></div>", "center"),
        # Only the element, not the display type, ends it.
        ("<center><div id=t style=display:table>x</div></center>", "-webkit-center"),
    ],
)
def test_descendant_alignment_ends_at_a_table(page, expected):
    assert _style("<!DOCTYPE html>" + page)["text-align"] == expected


@pytest.mark.parametrize("doctype", ["<!DOCTYPE html>", ""])
def test_id_and_class_case_in_both_modes(doctype):
    """The resolver matches ``#ID``/``.Class`` exactly, or ignoring case in
    quirks mode, for the subject, an ancestor and inside ``:not()``."""
    document = dom.parse(
        f"{doctype}<body><div id=Outer class=Box><p id=Item class='One Two'>x</p>"
    )
    rules = [
        "#Item",
        "#item",
        ".Two",
        ".two",
        "#Outer p",
        "#outer p",
        ".Box > p",
        ".box > p",
        "p:not(.one)",
    ]
    sheet = css.parse_stylesheet(
        "".join(f"{rule} {{ color: red }}" for rule in rules),
        document_mode=document.mode,
    )
    resolver = css.StyleResolver(
        user_agent=(), author=sheet, document_mode=document.mode
    )
    matched = resolver.matched_rules(document.query_selector("p"))
    found = sorted(css.serialize.serialize_selector(m.rule.selector) for m in matched)
    exact = ["#Item", ".Two", "#Outer p", ".Box > p"]
    if doctype:
        assert found == sorted([*exact, "p:not(.one)"])
    else:
        assert found == sorted([*exact, "#item", ".two", "#outer p", ".box > p"])
