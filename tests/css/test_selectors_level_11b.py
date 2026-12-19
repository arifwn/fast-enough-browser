"""Step 11b: shadow and state selectors, ``:lang()``, ``:dir()``, highlight
pseudo-elements, the new media features and ``@namespace``."""

from __future__ import annotations

import pytest

from fastenough import css
from fastenough.css import selectors, serialize
from fastenough.css.media import MediaContext, parse_media_query_list
from fastenough.css.selectors import Namespaces, SelectorError
from fastenough.css.supports import parse_supports_condition
from fastenough.dom import parse

SVG = "http://www.w3.org/2000/svg"
XLINK = "http://www.w3.org/1999/xlink"
HTML = "http://www.w3.org/1999/xhtml"
RED = css.values.Color(255, 0, 0, 1)
BLUE = css.values.Color(0, 0, 255, 1)


def select(document, text, namespaces=None):
    compiled = selectors.compile(text, namespaces=namespaces)
    return [
        element.get_attribute("id")
        for element in compiled.select(document)
        if element.get_attribute("id")
    ]


def round_trip(text, namespaces=None):
    compiled = selectors.compile(text, namespaces=namespaces, strict=True)
    written = serialize.serialize_selector(compiled)
    again = selectors.compile(written, namespaces=namespaces, strict=True)
    assert again.selectors == compiled.selectors
    assert serialize.serialize_selector(again) == written
    return written


@pytest.mark.parametrize(
    "text",
    [
        ":host",
        ":host(.a)",
        ":host-context(div.a)",
        "::slotted(*)",
        "x::slotted(.a)::before",
        "::part(a b)",
        "::part(a):hover::after",
        ":playing",
        ":paused",
        ":seeking",
        ":buffering",
        ":stalled",
        ":muted",
        ":volume-locked",
        ":picture-in-picture",
        ":active-view-transition",
        ":state(--on)",
        ":-webkit-any(.a, b)",
        ":-webkit-any-link",
        ":-webkit-full-screen",
        ":indeterminate",
        ":lang(en, fr)",
        r':lang(\*-CH, "*-1996")',
        ":dir(rtl)",
        ":dir(sideways)",
        "::selection",
        "p::selection:window-inactive",
        "::target-text",
        "::spelling-error",
        "::grammar-error",
        "::highlight(Note)",
    ],
)
def test_accepted_selectors_round_trip_and_are_supported(text):
    round_trip(text)
    condition = parse_supports_condition(
        css.parser.parse_component_value_list(f"selector({text})")
    )
    assert condition.matches


@pytest.mark.parametrize(
    "text",
    [
        ":host()",
        ":host(a b)",
        ":host(.a, .b)",
        ":host(::before)",
        ":host-context",
        "::slotted",
        "::slotted(a b)",
        "::slotted(a):hover",
        "::slotted(a)::first-line",
        "::part()",
        "::part(a, b)",
        "::part(a):first-child",
        "::part(a)::part(b)",
        ":state()",
        ":state(1)",
        ":-webkit-any()",
        ":-webkit-any(a b)",
        ":-webkit-any(a, :nope)",
        ":-webkit-any(a, ::before)",
        ":lang()",
        ":lang(en fr)",
        ":dir()",
        ':dir("ltr")',
        "::highlight()",
        "::highlight(a b)",
        "::selection:hover",
        ":window-inactive",
        "::selection::before",
        "::-moz-selection",
        "::details-content",
        ":target-within",
    ],
)
def test_invalid_selectors(text):
    with pytest.raises(SelectorError):
        selectors.compile(text, strict=True)


@pytest.mark.parametrize(
    ("text", "specificity"),
    [
        (":host", (0, 1, 0)),
        (":host(#a.b)", (1, 2, 0)),
        (":host-context(div)", (0, 1, 1)),
        ("::slotted(.a)", (0, 1, 1)),
        ("x::part(a)", (0, 0, 2)),
        # Unlike :is(), the alias counts as one pseudo-class, as in Chrome.
        (":-webkit-any(#a)", (0, 1, 0)),
        (":is(:host(.a), b)", (0, 2, 0)),
    ],
)
def test_specificity(text, specificity):
    assert selectors.compile(text).selectors[0].specificity == specificity


def test_shadow_selectors_match_nothing_in_a_document():
    document = parse("<div id=a class=x></div>")
    for text in (":host", ":host(.x)", ":host-context(div)", "div:host"):
        assert select(document, text) == []
    assert "a" in select(document, ":not(:host)")
    element = document.query_selector("div")
    part = selectors.compile("div::part(a)")
    assert not part.matches(element, pseudo_element="part")


def test_a_host_selector_does_not_drop_its_list():
    sheet = css.parse_stylesheet(":root, :host { --x: 1px } div { width: var(--x) }")
    element = parse("<div></div>").query_selector("div")
    assert sheet.dropped_rules == 0
    assert css.StyleResolver([sheet]).computed_style(element)["width"] == 1


class Hooked:
    local_name = "x-y"
    parent_element = previous_element_sibling = next_element_sibling = None

    def __init__(self, *states):
        self.states = states

    def get_attribute(self, name):
        return None

    def element_children(self):
        return []

    def pseudo_class_state(self, name):
        return True if name in self.states else None


def test_states_ask_the_hook():
    element = Hooked("playing", "state(--on)")
    assert selectors.compile(":playing:state(--on)").matches(element)
    assert not selectors.compile(":state(off)").matches(element)
    assert not selectors.compile(":seeking").matches(element)


def test_paused_and_muted_come_from_the_element():
    document = parse("<video id=v></video><audio id=a muted></audio><p id=p muted>")
    assert select(document, ":paused") == ["v", "a"]
    assert select(document, ":muted") == ["a"]


def test_indeterminate():
    document = parse(
        "<progress id=p></progress><progress value=1></progress>"
        "<input type=radio name=q id=a><input type=radio name=q id=b>"
        "<form id=f><input type=radio name=q></form>"
        "<input type=radio name=q checked form=f>"
        "<input type=radio id=c><input type=checkbox id=d>"
    )
    # The last button joins the form's group through its form attribute.
    assert select(document, ":indeterminate") == ["p", "a", "b", "c"]


@pytest.mark.parametrize(
    ("ranges", "expected"),
    [
        ("de", ["a", "b"]),
        ("de-DE", ["a", "b"]),
        ('"*-DE"', ["a", "b"]),
        ("de-1996", ["a"]),
        ('""', ["c"]),
        ("fr, it", ["d"]),
    ],
)
def test_lang(ranges, expected):
    document = parse(
        "<div lang=de-DE-1996 id=a></div><div lang=de-Latn-DE id=b></div>"
        '<div lang="" id=c></div><div lang=it id=d></div>'
    )
    assert select(document, f"div:lang({ranges})") == expected


def test_lang_from_xml_lang_and_the_pragma():
    document = parse(
        "<meta http-equiv=Content-Language content=' it '>"
        "<div id=a xml:lang=fr></div><svg xml:lang=de><g id=b></g></svg>"
    )
    # xml:lang means nothing on an HTML element.
    assert select(document, "[id]:lang(it)") == ["a"]
    assert select(document, "[id]:lang(de)") == ["b"]


@pytest.mark.parametrize(
    ("html", "expected"),
    [
        ("<p id=x>abc", "ltr"),
        ("<p id=x dir=RTL>abc", "rtl"),
        ("<div dir=rtl><p id=x dir=junk>abc", "rtl"),
        ("<p id=x dir=auto>12 אבג abc", "rtl"),
        ("<p id=x dir=auto>12", "ltr"),
        ("<p id=x dir=auto><span>a</span>א", "ltr"),
        ("<p id=x dir=auto><span></span>א<b>a</b>", "rtl"),
        # Elements with their own direction, and these four, are skipped.
        ("<p id=x dir=auto><i dir=ltr>a</i><bdi>a</bdi><style>a</style>א", "rtl"),
        ("<div dir=rtl><bdi id=x>abc</bdi>", "ltr"),
        ("<div dir=rtl><input id=x type=tel>", "ltr"),
        ("<div dir=rtl><input id=x>", "rtl"),
        ("<input id=x dir=auto value=אבג>", "rtl"),
        ("<textarea id=x dir=auto>אבג</textarea>", "rtl"),
    ],
)
def test_dir(html, expected):
    document = parse(html)
    assert select(document, f"#x:dir({expected})") == ["x"]
    other = "ltr" if expected == "rtl" else "rtl"
    assert select(document, f"#x:dir({other})") == []


def test_dir_attribute_sets_direction():
    document = parse("<div dir=rtl><p>a</p><bdo dir=ltr>b</bdo></div>")
    resolver = css.StyleResolver([css.default_stylesheet()])
    style = resolver.computed_style(document.query_selector("p"))
    assert (style["direction"], style["unicode-bidi"]) == ("rtl", "isolate")
    style = resolver.computed_style(document.query_selector("bdo"))
    assert (style["direction"], style["unicode-bidi"]) == ("ltr", "isolate-override")


def test_highlight_inheritance():
    document = parse("<p><em>x</em></p><div></div>")
    sheet = css.parse_stylesheet(
        "p { --c: rgb(1, 2, 3) }"
        "p::selection { color: var(--c); background-color: lime;"
        " text-decoration: underline; font-size: 99px; margin: 3px }"
        "em { font-size: 30px; color: blue }"
        "em::selection { text-underline-offset: 1em }"
        "em::highlight(Note) { color: red }"
    )
    resolver = css.StyleResolver([sheet])
    paragraph = document.query_selector("p")
    emphasis = document.query_selector("em")
    outer = resolver.computed_style(paragraph, "::selection")
    inner = resolver.computed_style(emphasis, "::SELECTION")
    # Only applicable properties count; the rest is the element's own.
    assert outer["font-size"] == 16
    assert outer["margin-top"] == resolver.computed_style(paragraph)["margin-top"]
    # Everything applicable inherits from the parent's highlight.
    assert inner["color"] == outer["color"]
    assert inner["background-color"] == outer["background-color"]
    assert inner["text-decoration-line"] == frozenset({"underline"})
    assert inner["font-size"] == 30
    assert inner["text-underline-offset"] == 30
    named = resolver.computed_style(emphasis, "::highlight(Note)")
    assert named["color"] == RED
    # No rule matches: the originating element's color.
    other = document.query_selector("div")
    assert resolver.computed_style(other, "::selection")["color"] == css.values.Color(
        0, 0, 0, 1
    )
    with pytest.raises(ValueError, match="unsupported"):
        resolver.computed_style(other, "::highlight()")


HIGHLIGHT_PAGE = (
    '<div style="color: rgb(0, 0, 9)"><p style="color: rgb(9, 0, 0)"><i>x</i></p></div>'
)


def _highlight(sheet, selector, name="::selection"):
    document = parse(HIGHLIGHT_PAGE)
    resolver = css.StyleResolver([css.parse_stylesheet(sheet)])
    return resolver.computed_style(document.query_selector(selector), name)


@pytest.mark.parametrize(
    "sheet",
    [
        "::selection { background: yellow }",
        ":root::selection { background: yellow }",
        "::selection { color: inherit }",
        "div::selection { color: currentcolor }",
        "p::selection { color: unset }",
        "::selection { color: var(--missing) }",
    ],
)
@pytest.mark.parametrize(
    ("selector", "color"), [("div", (0, 0, 9)), ("p", (9, 0, 0)), ("i", (9, 0, 0))]
)
def test_highlight_without_a_color_keeps_each_elements_own(sheet, selector, color):
    # The root's highlight starts with currentcolor, which is inherited as
    # the keyword: a selected link stays blue inside black text.
    style = _highlight(sheet, selector)
    expected = css.values.Color(*color, 1)
    assert style["color"] == expected
    assert style["text-decoration-color"] == expected


def test_highlight_decoration_follows_the_highlights_own_color():
    sheet = (
        "div::selection { text-decoration: underline }"
        "p::selection { color: red; background: currentcolor }"
        "i::selection { color: lime }"
    )
    style = _highlight(sheet, "p")
    assert style["text-decoration-line"] == frozenset({"underline"})
    assert style["text-decoration-color"] == style["background-color"] == RED
    inner = _highlight(sheet, "i")
    assert inner["background-color"] == css.values.Color(0, 255, 0, 1)


def test_highlight_color_is_inherited_once_it_is_set():
    assert _highlight("div::selection { color: red }", "i")["color"] == RED
    initial = _highlight("div::selection { color: initial }", "i")["color"]
    assert initial == css.values.Color(0, 0, 0, 1)


def test_highlight_custom_properties_inherit_from_the_element():
    # The example of css-pseudo-4, "Cascading and Per-Element Highlight
    # Styles": a custom property counts on the highlight that declares it and
    # is not passed on to the highlights of descendants.
    sheet = (
        ":root { --a: lime; --b: lime; --c: lime }"
        "div::selection { --a: red }"
        "p::selection { --b: red; --c: initial; color: var(--a);"
        " background-color: var(--b); text-decoration-color: var(--c, red) }"
    )
    style = _highlight(sheet, "p")
    lime = css.values.Color(0, 255, 0, 1)
    assert style["color"] == lime
    assert style["background-color"] == RED
    assert style["text-decoration-color"] == RED
    assert "--c" not in style
    assert "--c" in _highlight(sheet, "i")


def test_form_isolates_bidirectional_text():
    document = parse("<form></form>")
    resolver = css.StyleResolver([css.default_stylesheet()])
    style = resolver.computed_style(document.query_selector("form"))
    assert style["unicode-bidi"] == "isolate"


def test_default_namespace_does_not_apply_inside_has():
    sheet = css.parse_stylesheet(
        '@namespace "urn:x"; *|div:has(.a) { color: red } *|div:has(p) { color: lime }'
    )
    document = parse("<div><p class=a></p></div>")
    style = css.StyleResolver([sheet]).computed_style(document.query_selector("div"))
    assert style["color"] == RED


@pytest.mark.parametrize(
    ("query", "screen", "printed"),
    [
        ("(any-pointer: fine)", True, True),
        ("(color-gamut: srgb)", True, True),
        ("(color-gamut: p3)", False, False),
        ("(dynamic-range: standard)", True, True),
        ("(prefers-contrast)", False, False),
        ("(forced-colors: none)", True, True),
        ("(prefers-reduced-transparency: no-preference)", True, True),
        ("(display-mode: browser)", True, True),
        ("(overflow-block: scroll)", True, False),
        ("(overflow-block: paged)", False, True),
        ("(overflow-inline: none)", False, True),
        ("(update: fast)", True, False),
        ("(scan: progressive)", False, False),
        ("(horizontal-viewport-segments: 1)", True, True),
        ("(device-posture: continuous)", True, True),
        ("(-webkit-device-pixel-ratio: 1)", True, True),
        ("(-webkit-min-device-pixel-ratio: 1.5)", False, False),
        ("(-webkit-max-device-pixel-ratio: 2)", True, True),
        ("(-webkit-transform-3d)", False, False),
        ("(min-width: calc(1px + 1em))", True, True),
        ("(min-resolution: calc(1dppx * 2))", False, False),
        ("(aspect-ratio: calc(16) / calc(9))", True, True),
        ("(color: calc(4 * 2))", True, True),
    ],
)
def test_media_features(query, screen, printed):
    parsed = parse_media_query_list(query)
    assert parsed.matches(MediaContext()) is screen
    assert parsed.matches(MediaContext(media_type="print")) is printed
    assert str(parse_media_query_list(str(parsed))) == str(parsed)


@pytest.mark.parametrize(
    "query",
    [
        "(video-dynamic-range: standard)",
        "(inverted-colors: none)",
        "(prefers-reduced-data)",
        "(environment-blending)",
        "(min--webkit-device-pixel-ratio: 1)",
        "(min-horizontal-viewport-segments: 1)",
        "(min-width: calc(1px + 10%))",
    ],
)
def test_unknown_media_features_stay_unknown(query):
    context = MediaContext()
    assert not parse_media_query_list(query).matches(context)
    assert not parse_media_query_list(f"not all and {query}").matches(context)


NAMESPACES = Namespaces(SVG, (("h", HTML), ("x", XLINK)))


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("a", ["s"]),
        ("*", ["g", "s"]),
        (".c", ["s"]),
        ("h|a", ["a"]),
        ("*|a", ["a", "s"]),
        ("|a", []),
        ("[x|href]", ["s"]),
        ("*|*[*|href]", ["a", "s"]),
        ("*|*[|href]", ["a"]),
        # The implied universal inside :is() and :not() has no namespace.
        ("h|a:is(.c)", ["a"]),
        ("*|a:not(.zz)", ["a", "s"]),
        ("*|a:is(a)", ["s"]),
    ],
)
def test_namespace_selectors(text, expected):
    document = parse(
        "<a id=a class=c href=1></a><svg id=g><a id=s class=c xlink:href=2></a></svg>"
    )
    assert sorted(select(document, text, NAMESPACES)) == sorted(expected)
    round_trip(text, NAMESPACES)


def test_namespace_prefixes_need_a_declaration():
    for text in ("svg|a", "[x|href]"):
        with pytest.raises(SelectorError, match="undeclared"):
            selectors.compile(text)
    round_trip("*|a[*|href]")
    round_trip("|a")


def test_namespace_rules():
    sheet = css.parse_stylesheet(
        '@import "a.css";'
        f' @namespace url("{HTML}"); @namespace s "old"; @namespace s url({SVG});'
        " s|a { color: red } .c { color: blue }"
        " @media screen { s|a { top: 0 } @namespace m 'u'; }"
        " @namespace late 'u';"
    )
    # The nested and the late rule are dropped.
    assert sheet.dropped_rules == 2
    written = "\n".join(serialize.serialize_rule(rule) for rule in sheet.rules)
    assert f'@namespace s url("{SVG}");' in written
    again = css.parse_stylesheet(written)
    assert again.dropped_rules == 0
    document = parse("<a class=c></a><svg><a class=c></a></svg>")
    link, other = document.query_selector_all("a")
    resolver = css.StyleResolver([again])
    assert resolver.computed_style(link)["color"] == BLUE
    assert resolver.computed_style(other)["color"] == RED
    # A declaration never reaches another sheet.
    assert css.parse_stylesheet("s|a { top: 0 }").dropped_rules == 1
