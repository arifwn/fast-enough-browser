"""Presentational hints (HTML section 15, CSS Cascade 5 section 6.5)."""

import pytest

from fastenough import dom
from fastenough.css import StyleResolver, document_stylesheets, values


def resolver_for(html):
    document = dom.parse(html)
    return document, StyleResolver(author=document_stylesheets(document))


def style(html, selector):
    document, resolver = resolver_for(html)
    return resolver.computed_style(document.query_selector(selector))


RED = values.Color(255, 0, 0)
TRANSPARENT = values.Color(0, 0, 0, 0)


@pytest.mark.parametrize(
    ("html", "selector", "prop", "expected"),
    [
        ("<body bgcolor=red>", "body", "background-color", RED),
        (
            "<body bgcolor=chucknorris>",
            "body",
            "background-color",
            values.Color(192, 0, 0),
        ),
        ("<body bgcolor=transparent>", "body", "background-color", TRANSPARENT),
        ("<body text=red>", "body", "color", RED),
        ("<body marginwidth=0>", "body", "margin-left", 0.0),
        ("<body marginwidth=0>", "body", "margin-top", 8.0),
        ("<body topmargin=3 marginheight=x>", "body", "margin-top", 8.0),
        ("<body leftmargin=4>", "body", "margin-right", 4.0),
        ("<div align=CENTER>x</div>", "div", "text-align", "-webkit-center"),
        ("<div align=middle>x</div>", "div", "text-align", "-webkit-center"),
        ("<div align=bogus>x</div>", "div", "text-align", "start"),
        ("<center>x</center>", "center", "text-align", "-webkit-center"),
        ("<font color=red>x</font>", "font", "color", RED),
        ("<font size=1>x</font>", "font", "font-size", 12.0),
        ("<font size=+1>x</font>", "font", "font-size", 19.2),
        ("<font size=-9>x</font>", "font", "font-size", 12.0),
        ("<font size=99>x</font>", "font", "font-size", 48.0),
        ("<font size=x>x</font>", "font", "font-size", 16.0),
        (
            "<table width=50%><tr><td>x</table>",
            "table",
            "width",
            values.Percentage(50.0),
        ),
        ("<table width=0><tr><td>x</table>", "table", "width", "auto"),
        ("<table height=0><tr><td>x</table>", "table", "height", 0.0),
        (
            "<table cellspacing=4><tr><td>x</table>",
            "table",
            "border-spacing",
            (4.0, 4.0),
        ),
        ("<table bordercolor=red><tr><td>x</table>", "table", "border-top-color", RED),
        ("<table border=3><tr><td>x</table>", "table", "border-left-width", 3.0),
        ("<table border=3><tr><td>x</table>", "table", "border-left-style", "outset"),
        ("<table border=x><tr><td>x</table>", "table", "border-left-width", 1.0),
        ("<table border=0><tr><td>x</table>", "table", "border-left-width", 0.0),
        ("<table border=2><tr><td>x</table>", "td", "border-left-style", "inset"),
        ("<table border=0><tr><td>x</table>", "td", "border-left-style", "none"),
        ("<table border=0><tr><td>x</table>", "td", "border-left-width", 0.0),
        (
            "<table border=0 rules=all><tr><td>x</table>",
            "td",
            "border-left-style",
            "solid",
        ),
        ("<table cellpadding=6><tr><td>x</table>", "td", "padding-bottom", 6.0),
        ("<table cellpadding=6><thead><tr><th>x</table>", "th", "padding-left", 6.0),
        ("<table><tr><td width=30 height=0>x</table>", "td", "width", 30.0),
        ("<table><tr><td width=30 height=0>x</table>", "td", "height", "auto"),
        ("<table><tr><td align=right>x</table>", "td", "text-align", "-webkit-right"),
        ("<table><tr bgcolor=red><td>x</table>", "tr", "background-color", RED),
        ("<table><tbody height=40><tr><td>x</table>", "tbody", "height", 40.0),
        (
            "<table><col width=25%><tr><td>x</table>",
            "col",
            "width",
            values.Percentage(25.0),
        ),
        ("<hr width=50%>", "hr", "width", values.Percentage(50.0)),
        ("<hr color=red>", "hr", "color", RED),
        ("<hr size=1>", "hr", "border-bottom-width", 0.0),
        ("<hr size=10>", "hr", "height", 8.0),
        ("<hr noshade size=6>", "hr", "border-top-width", 3.0),
        ("<img width=100 height=50>", "img", "width", 100.0),
        ("<img width=100 height=50>", "img", "aspect-ratio", (True, 100.0, 50.0)),
        ("<img width=50% height=50>", "img", "aspect-ratio", "auto"),
        ("<img hspace=3 vspace=4>", "img", "margin-right", 3.0),
        ("<img hspace=3 vspace=4>", "img", "margin-bottom", 4.0),
        ("<img border=2>", "img", "border-top-style", "solid"),
        ("<img border=0>", "img", "border-top-style", "none"),
        ("<img align=middle>", "img", "vertical-align", "middle"),
        ("<iframe frameborder=0></iframe>", "iframe", "border-top-width", 0.0),
        ("<input type=IMAGE width=20>", "input", "width", 20.0),
        ("<input type=text width=20>", "input", "width", "auto"),
        ("<canvas width=4 height=3></canvas>", "canvas", "aspect-ratio", (True, 4, 3)),
        ("<ol type=a><li>x</ol>", "ol", "list-style-type", "lower-alpha"),
        ("<ol type=A><li>x</ol>", "ol", "list-style-type", "upper-alpha"),
        ("<ol type=disc><li>x</ol>", "ol", "list-style-type", "decimal"),
        ("<ul type=SQUARE><li>x</ul>", "ul", "list-style-type", "square"),
        ("<ul type=I><li>x</ul>", "ul", "list-style-type", "disc"),
        ("<ul><li type=I>x</ul>", "li", "list-style-type", "upper-roman"),
        ("<ol start=5><li>x</ol>", "ol", "counter-reset", (("list-item", 4, False),)),
        (
            "<ol reversed><li>x</ol>",
            "ol",
            "counter-reset",
            (("list-item", None, True),),
        ),
        (
            "<ol reversed start=3><li>x</ol>",
            "ol",
            "counter-reset",
            (("list-item", 4, True),),
        ),
        ("<ol><li value=7>x</ol>", "li", "counter-set", (("list-item", 7),)),
        ("<br clear=all>", "br", "clear", "both"),
    ],
)
def test_hint(html, selector, prop, expected):
    assert style(html, selector)[prop] == expected


def test_font_face_is_one_value_never_injected():
    computed = style('<font face="x; color: red">t</font>', "font")
    assert computed["color"] == values.Color(0, 0, 0)
    assert computed["font-family"] == (values.GenericFamily("serif"),)
    computed = style('<font face="Times New Roman, serif">t</font>', "font")
    assert computed["font-family"] == ("Times New Roman", values.GenericFamily("serif"))


def test_background_attribute_is_escaped():
    computed = style("<body background='a\").png'>", "body")
    assert computed["background-image"] == (values.URL('a").png'),)


def test_hint_beats_user_agent_rules():
    # td, th { padding: 1px } in the UA sheet has a higher specificity than
    # nothing at all, but the hint origin sits above the user-agent origin.
    computed = style("<table cellpadding=0><tr><td>x</table>", "td")
    assert computed["padding-top"] == 0.0


def test_hint_beats_user_agent_logical_declaration():
    # The UA sheet gives ul padding-inline-start: 40px; a hint on the
    # physical twin must still win after logical pairing.
    computed = style("<img hspace=3>", "img")
    assert computed["margin-left"] == 3.0


@pytest.mark.parametrize("layered", [False, True])
def test_author_rules_beat_hints(layered):
    css = (
        "td { padding: 0 } td.b { padding: revert } td.c { padding-inline-start: 9px }"
    )
    if layered:
        css = "@layer x { " + css + " }"
    document, resolver = resolver_for(
        f"<style>{css}</style><table cellpadding=5><tr>"
        "<td class=a>a<td class=b>b<td class=c>c<td>d</table>"
    )
    q = document.query_selector
    a = resolver.computed_style(q(".a"))
    b = resolver.computed_style(q(".b"))
    c = resolver.computed_style(q(".c"))
    assert a["padding-left"] == 0.0
    # revert rolls back past the author and hint origins to the UA 1px.
    assert b["padding-left"] == 1.0
    assert c["padding-left"] == 9.0
    assert c["padding-right"] == 0.0


def test_logical_author_declaration_beats_physical_hint():
    computed = style("<style>img { margin-inline: 7px }</style><img hspace=3>", "img")
    assert computed["margin-left"] == 7.0
    assert computed["margin-right"] == 7.0


def test_user_agent_important_beats_hint():
    computed = style("<input type=hidden>", "input")
    assert computed["display"] == "none"


def test_cascaded_values_include_hints():
    document, resolver = resolver_for("<table cellpadding=2><tr><td>x</table>")
    cascaded = resolver.cascaded_values(document.query_selector("td"))
    assert "padding-left" in cascaded


def test_hints_do_not_apply_to_pseudo_elements():
    document, resolver = resolver_for(
        "<style>font::before { content: 'x' }</style><font color=red>t</font>"
    )
    before = resolver.computed_style(document.query_selector("font"), "::before")
    # Inherited from the element, not set on the pseudo-element itself.
    assert before["color"] == RED
    assert (
        resolver.cascaded_values(document.query_selector("font"), "::before").get(
            "color"
        )
        is None
    )


def test_sharing_caches_tell_attribute_values_apart():
    document, resolver = resolver_for(
        "<table cellpadding=1><tr><td bgcolor=red>a<td bgcolor=blue>b</table>"
        "<table cellpadding=9><tr><td bgcolor=red>c</table>"
    )
    cells = document.query_selector_all("td")
    styles = [resolver.computed_style(cell) for cell in cells]
    assert styles[0]["background-color"] == RED
    assert styles[1]["background-color"] == values.Color(0, 0, 255)
    assert styles[0]["padding-left"] == 1.0
    assert styles[2]["padding-left"] == 9.0
    assert styles[2]["background-color"] == RED


def test_identical_hints_still_share_a_style():
    document, resolver = resolver_for(
        "<table><tr><td bgcolor=red>a<td bgcolor=red>b</table>"
    )
    a, b = document.query_selector_all("td")
    assert resolver.computed_style(a) is resolver.computed_style(b)


def test_foreign_elements_get_no_hints():
    document, resolver = resolver_for("<svg><td bgcolor=red></td></svg>")
    cell = document.query_selector("td")
    assert cell.namespace_uri != "http://www.w3.org/1999/xhtml"
    assert resolver.computed_style(cell)["background-color"] == TRANSPARENT


def ua_resolver(html, user_agent_css, user_css=None):
    from fastenough.css import Origin, parse_stylesheet

    document = dom.parse(html)
    user = () if user_css is None else (parse_stylesheet(user_css, Origin.USER),)
    resolver = StyleResolver(
        user_agent=(parse_stylesheet(user_agent_css, Origin.USER_AGENT),),
        user=user,
        author=document_stylesheets(document),
    )
    return document, resolver


@pytest.mark.parametrize("direction", ["ltr", "rtl"])
def test_hint_beats_user_agent_logical_rule_after_pairing(direction):
    # The re-apply step in _compute_style: a UA margin-inline maps onto the
    # hint's physical margins after logical pairing and must still lose.
    document, resolver = ua_resolver(
        f"<img hspace=3 style='direction: {direction}'>",
        "img { margin-inline: 1px; margin-block-start: 2px }",
    )
    style = resolver.computed_style(document.query_selector("img"))
    assert style["margin-left"] == 3.0
    assert style["margin-right"] == 3.0
    assert style["margin-top"] == 2.0


def test_user_normal_loses_and_user_important_wins():
    document, resolver = ua_resolver(
        "<img hspace=3 vspace=4>",
        "",
        "img { margin-left: 1px; margin-top: 1px !important }",
    )
    style = resolver.computed_style(document.query_selector("img"))
    assert style["margin-left"] == 3.0
    assert style["margin-top"] == 1.0


def test_hostile_numbers_do_not_raise():
    big = "9" * 5000
    document, resolver = resolver_for(
        f"<table width={big} cellpadding={big} border={big}><tr><td width={big}>x"
        f"</table><ol start={big}><li value={big}>a</ol><font size=+{big}>f</font>"
        f"<hr noshade size={big}><img hspace={'9' * 400} width={'9' * 400}>"
    )
    for element in document.query_selector_all("*"):
        resolver.computed_style(element)
    font = resolver.computed_style(document.query_selector("font"))
    assert font["font-size"] == 48.0
