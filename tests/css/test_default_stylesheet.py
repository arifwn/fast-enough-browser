"""Tests for the user-agent stylesheet derived from the HTML Standard."""

from importlib.resources import files

from fastenough import css
from fastenough.css import parser, values
from fastenough.css.stylesheet import Origin, StyleRule


def test_sheet_has_no_top_level_parse_errors():
    path = files("fastenough") / "css" / "data" / "default_css" / "html.css"
    rules = parser.parse_stylesheet(path.read_text(encoding="utf-8"))

    assert [rule for rule in rules if isinstance(rule, parser.ParseError)] == []


def test_compiled_and_dropped_rule_counts_are_pinned():
    sheet = css.default_stylesheet()

    assert sheet.origin is Origin.USER_AGENT
    # 180 top-level style rules: 25 are our own form control defaults (13 from
    # step 6c-2, 12 from 6c-3); of the other 155, the six state-pseudo-class rules
    # (dialog:modal, [popover]:not(:popover-open):not(dialog[open]),
    # dialog:popover-open, :any-link:active, :focus-visible, :autofill)
    # compile since the selector engine knows the state pseudo-classes, and
    # the five pseudo-element rules (dialog::backdrop,
    # :popover-open::backdrop, q::before, q::after,
    # ::file-selector-button) since it knows pseudo-elements (step 8a).
    # @media (scripting) is a MediaRule, and style_rules() sees the one rule
    # inside it.
    assert len([rule for rule in sheet.rules if isinstance(rule, StyleRule)]) == 188
    assert len(list(sheet.style_rules())) == 189
    assert sheet.dropped_rules == 0


def test_display_values_through_the_computed_style():
    from fastenough.dom import parse

    document = parse(
        "<!DOCTYPE html><html><head><title>x</title></head><body>"
        "<div><p>x</p><span>x</span></div>"
        "<table><tbody><tr><td>x</td></tr></tbody></table>"
        "<ul><li>x</li></ul>"
        "<script>x</script><b hidden>x</b>"
        "</body></html>"
    )
    style_resolver = css.StyleResolver()

    def display(selector):
        return style_resolver.computed_style(document.query_selector(selector))[
            "display"
        ]

    assert display("div") == "block"
    assert display("p") == "block"
    assert display("span") == "inline"
    assert display("head") == "none"
    assert display("script") == "none"
    assert display("[hidden]") == "none"
    assert display("li") == "list-item"
    assert display("table") == "table"


def test_headings_get_their_spec_styles():
    from fastenough.dom import parse

    document = parse("<!DOCTYPE html><html><body><h1>x</h1><h6>x</h6></body></html>")
    style_resolver = css.StyleResolver()
    h1 = style_resolver.computed_style(document.query_selector("h1"))
    h6 = style_resolver.computed_style(document.query_selector("h6"))

    assert h1["display"] == "block"
    assert h1["font-size"] == 32.0
    assert 0.67 * 32 == h1["margin-top"] == h1["margin-bottom"]
    assert h1["margin-left"] == 0.0
    assert h1["font-weight"] == 700

    assert h6["display"] == "block"
    assert h6["font-size"] == 0.67 * 16
    assert h6["margin-top"] == 2.33 * 0.67 * 16
    assert h6["font-weight"] == 700


def test_body_has_the_browser_default_margin():
    from fastenough.dom import parse

    document = parse("<!DOCTYPE html><html><body><p>x</p></body></html>")
    style_resolver = css.StyleResolver()
    body = style_resolver.computed_style(document.query_selector("body"))

    assert body["margin-top"] == 8.0
    assert body["margin-right"] == 8.0
    assert body["margin-bottom"] == 8.0
    assert body["margin-left"] == 8.0


def test_link_colors_come_from_the_new_link_pseudo_classes():
    from fastenough.dom import parse

    document = parse(
        '<!DOCTYPE html><html><body><a href="/x">x</a><a>y</a></body></html>'
    )
    style_resolver = css.StyleResolver()
    linked, plain = document.query_selector_all("a")

    assert style_resolver.computed_style(linked)["color"] == values.Color(0, 0, 238)
    assert style_resolver.computed_style(plain)["color"] == values.Color(0, 0, 0)


def test_a_modal_dialogs_size_computes_to_a_calc():
    class ModalDialog:
        """A minimal ``dialog`` whose ``pseudo_class_state`` says it is modal."""

        local_name = "dialog"
        parent_element = None

        def get_attribute(self, name):
            return None

        def element_children(self):
            return iter(())

        @property
        def previous_element_sibling(self):
            return None

        @property
        def next_element_sibling(self):
            return None

        def pseudo_class_state(self, name):
            return True if name == "modal" else None

    style = css.StyleResolver().computed_style(ModalDialog())

    # The two dialog:modal size declarations parse now that the value
    # grammar knows calc() (step 6a): max-width is 100% - 6px - 2em, and
    # 2em is 32px at the 16px default font size.
    expected = values.Calc(("sum", (values.Percentage(100.0), -38.0)), minimum=0.0)
    assert style["max-width"] == expected
    assert style["max-height"] == expected
    assert style["max-width"].resolve(200) == 162.0
    assert style["max-width"].resolve(1000) == 962.0
    assert style["position"] == "fixed"


def test_svg_namespace_defaults_do_not_apply_html_rules():
    from fastenough.dom import parse

    document = parse(
        '<!doctype html><title>html</title><svg><title>svg</title><style></style><script></script><defs></defs><foreignObject></foreignObject><text></text><a href="#"></a></svg>'
    )
    resolver = css.StyleResolver()
    svg = document.query_selector("svg")
    for element in svg.children:
        style = resolver.computed_style(element)
        assert style["display"] == (
            "block" if element.local_name in ("text", "foreignObject") else "inline"
        )
    link = resolver.computed_style(svg.query_selector("a"))
    assert link["color"] == values.Color(0, 0, 0)
    assert link["text-decoration-line"] == frozenset()
    assert (
        resolver.computed_style(document.query_selector("head title"))["display"]
        == "none"
    )
