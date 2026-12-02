"""Tests for the user-agent stylesheet derived from the HTML Standard."""

from importlib.resources import files

from fastenough import css
from fastenough.css import parser
from fastenough.css.stylesheet import Origin, StyleRule


def test_sheet_has_no_top_level_parse_errors():
    path = files("fastenough") / "css" / "data" / "default_css" / "html.css"
    rules = parser.parse_stylesheet(path.read_text(encoding="utf-8"))

    assert [rule for rule in rules if isinstance(rule, parser.ParseError)] == []


def test_compiled_and_dropped_rule_counts_are_pinned():
    sheet = css.default_stylesheet()

    assert sheet.origin is Origin.USER_AGENT
    assert len([rule for rule in sheet.rules if isinstance(rule, StyleRule)]) == 127
    assert sheet.dropped_rules == 19


def _display(element, style_resolver):
    declaration = style_resolver.cascaded_values(element).get("display")
    return None if declaration is None else parser.source_text(declaration.value)


def test_display_values_through_the_cascade():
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

    assert _display(document.query_selector("div"), style_resolver) == "block"
    assert _display(document.query_selector("p"), style_resolver) == "block"
    assert _display(document.query_selector("span"), style_resolver) is None
    assert _display(document.query_selector("head"), style_resolver) == "none"
    assert _display(document.query_selector("script"), style_resolver) == "none"
    assert _display(document.query_selector("[hidden]"), style_resolver) == "none"
    assert _display(document.query_selector("li"), style_resolver) == "list-item"
    assert _display(document.query_selector("table"), style_resolver) == "table"


def test_link_colors_come_from_the_new_link_pseudo_classes():
    from fastenough.dom import parse

    document = parse(
        '<!DOCTYPE html><html><body><a href="/x">x</a><a>y</a></body></html>'
    )
    style_resolver = css.StyleResolver()
    linked, plain = document.query_selector_all("a")

    assert (
        parser.source_text(style_resolver.cascaded_values(linked)["color"].value)
        == "LinkText"
    )
    assert "color" not in style_resolver.cascaded_values(plain)
