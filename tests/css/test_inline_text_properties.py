"""The ``white-space`` and ``text-wrap`` shorthands, the line clamping
properties and the spacing properties (renderer step 6c-4)."""

from __future__ import annotations

import pytest

from fastenough import css, dom
from fastenough.css import serialize, values
from fastenough.css.properties import parse_declaration
from fastenough.css.supports import supports


def _style(declarations: str, markup: str = "<div id=t></div>") -> css.ComputedStyle:
    document = dom.parse(markup)
    target = document.query_selector("#t")
    target.set_attribute("style", declarations)
    resolver = css.StyleResolver(user_agent=css.default_stylesheet())
    return resolver.computed_style(target)


_OLD_KEYWORDS = {
    "normal": ("collapse", "wrap"),
    "pre": ("preserve", "nowrap"),
    "nowrap": ("collapse", "nowrap"),
    "pre-wrap": ("preserve", "wrap"),
    "pre-line": ("preserve-breaks", "wrap"),
    "break-spaces": ("break-spaces", "wrap"),
}


@pytest.mark.parametrize("collapse", ["collapse", "preserve", "preserve-breaks"])
@pytest.mark.parametrize("mode", ["wrap", "nowrap"])
def test_white_space_takes_the_longhand_values_in_any_order(
    collapse: str, mode: str
) -> None:
    expected = {"white-space-collapse": collapse, "text-wrap-mode": mode}
    assert parse_declaration("white-space", f"{collapse} {mode}") == expected
    assert parse_declaration("white-space", f"{mode} {collapse}") == expected


@pytest.mark.parametrize(("keyword", "pair"), _OLD_KEYWORDS.items())
def test_old_white_space_keywords_round_trip(
    keyword: str, pair: tuple[str, str]
) -> None:
    parsed = parse_declaration("white-space", keyword)
    assert (parsed["white-space-collapse"], parsed["text-wrap-mode"]) == pair
    assert serialize.serialize_shorthand("white-space", parsed) == keyword


@pytest.mark.parametrize(
    ("value", "text"),
    [
        ("preserve-breaks nowrap", "preserve-breaks nowrap"),
        ("break-spaces nowrap", "break-spaces nowrap"),
        ("break-spaces", "break-spaces"),
        ("nowrap preserve", "pre"),
        ("wrap", "normal"),
        ("preserve", "pre-wrap"),
        ("preserve-breaks", "pre-line"),
    ],
)
def test_white_space_serialization(value: str, text: str) -> None:
    parsed = parse_declaration("white-space", value)
    assert serialize.serialize_shorthand("white-space", parsed) == text
    assert parse_declaration("white-space", text) == parsed


@pytest.mark.parametrize(
    "value",
    ["preserve-spaces", "discard", "pre nowrap", "normal wrap", "wrap wrap", "pre pre"],
)
def test_invalid_white_space(value: str) -> None:
    assert parse_declaration("white-space", value) is None
    assert not supports("white-space", value)


@pytest.mark.parametrize(
    ("value", "text"),
    [
        ("wrap", "wrap"),
        ("auto", "wrap"),
        ("wrap auto", "wrap"),
        ("balance", "balance"),
        ("balance wrap", "balance"),
        ("nowrap balance", "nowrap balance"),
        ("nowrap", "nowrap"),
        ("pretty", "pretty"),
        ("stable nowrap", "nowrap stable"),
    ],
)
def test_text_wrap(value: str, text: str) -> None:
    parsed = parse_declaration("text-wrap", value)
    assert serialize.serialize_shorthand("text-wrap", parsed) == text
    assert supports("text-wrap", value)


def test_text_wrap_balance_wraps_and_white_space_keeps_the_style() -> None:
    style = _style("white-space: nowrap; text-wrap: balance")
    assert style["text-wrap-mode"] == "wrap"
    style = _style("text-wrap: balance; white-space: pre")
    assert style["text-wrap-mode"] == "nowrap"
    assert style["text-wrap-style"] == "balance"
    assert "white-space" not in style


def test_var_inherit_and_revert() -> None:
    style = _style("--w: preserve nowrap; white-space: var(--w)")
    assert style["white-space-collapse"] == "preserve"
    assert style["text-wrap-mode"] == "nowrap"
    markup = "<div style='white-space: pre'><div id=t></div></div>"
    assert _style("white-space: inherit", markup)["text-wrap-mode"] == "nowrap"
    assert _style("white-space: normal", markup)["text-wrap-mode"] == "wrap"
    reverted = _style("white-space: revert", "<pre id=t></pre>")
    assert reverted["white-space-collapse"] == "preserve"


@pytest.mark.parametrize(
    ("markup", "pair"),
    [
        ("<pre id=t></pre>", ("preserve", "nowrap")),
        ("<textarea id=t></textarea>", ("preserve", "wrap")),
        ("<nobr id=t></nobr>", ("collapse", "nowrap")),
        ("<table><td nowrap id=t></td></table>", ("collapse", "nowrap")),
    ],
)
def test_default_stylesheet(markup: str, pair: tuple[str, str]) -> None:
    style = _style("", markup)
    assert (style["white-space-collapse"], style["text-wrap-mode"]) == pair


@pytest.mark.parametrize(
    ("declarations", "display", "clamp"),
    [
        ("display: -webkit-box", "-webkit-box", 0),
        ("display: -webkit-inline-box", "-webkit-inline-box", 0),
        ("display: -webkit-box; -webkit-box-orient: vertical", "-webkit-box", 0),
        ("display: -webkit-box; -webkit-line-clamp: 2", "-webkit-box", 0),
        (
            "display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 2",
            "flow-root",
            2,
        ),
        (
            (
                "display: -webkit-box; -webkit-box-orient: block-axis;"
                "-webkit-line-clamp: 3"
            ),
            "flow-root",
            3,
        ),
        (
            (
                "display: -webkit-inline-box; -webkit-box-orient: vertical;"
                "-webkit-line-clamp: 2"
            ),
            "inline-block",
            2,
        ),
        ("float: left; display: -webkit-inline-box", "-webkit-box", 0),
        (
            (
                "float: left; display: -webkit-inline-box;"
                "-webkit-box-orient: vertical; -webkit-line-clamp: 2"
            ),
            "flow-root",
            2,
        ),
        (
            "display: flow-root; -webkit-box-orient: vertical; -webkit-line-clamp: 2",
            "flow-root",
            0,
        ),
    ],
)
def test_webkit_box_display(declarations: str, display: str, clamp: int) -> None:
    style = _style(declarations)
    assert style["display"] == display
    assert style._line_clamp == clamp


@pytest.mark.parametrize(
    ("name", "value", "valid"),
    [
        ("-webkit-line-clamp", "3", True),
        ("-webkit-line-clamp", "none", True),
        ("-webkit-line-clamp", "0", False),
        ("-webkit-line-clamp", "-1", False),
        ("line-clamp", "3", False),
        ("-webkit-box-orient", "inline-axis", True),
        ("-webkit-box-orient", "diagonal", False),
        ("-webkit-box-flex", "1", False),
        ("text-overflow", "ellipsis", True),
        ("text-overflow", "clip ellipsis", True),
        ("text-overflow", '"--"', True),
        ("text-overflow", "fade", False),
        ("text-overflow", "fade(2px)", False),
        ("letter-spacing", "10%", True),
        ("letter-spacing", "calc(10% + 1px)", True),
        ("word-spacing", "50%", True),
    ],
)
def test_supports_is_honest(name: str, value: str, valid: bool) -> None:
    assert supports(name, value) is valid


def test_spacing_percentages_stay_percentages() -> None:
    style = _style("font-size: 20px; letter-spacing: 10%; word-spacing: 50%")
    assert style["letter-spacing"] == values.Percentage(10.0)
    assert style["word-spacing"] == values.Percentage(50.0)
