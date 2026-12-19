"""Quirks Mode values and selectors (Quirks Mode §3-4, CSS Color 4 §B, CSS Values 4 §C)."""

from __future__ import annotations

import pytest

from fastenough import css, dom
from fastenough.css import properties, selectors, serialize, supports, values


def _resolve(html: str, selector: str = "#t", mode: str | None = None):
    document = dom.parse(html)
    sheets = css.document_stylesheets(document)
    resolver = css.StyleResolver(
        author=sheets,
        document_mode=document.mode if mode is None else mode,
    )
    return resolver.computed_style(document.query_selector(selector))


# -- Hashless hex colors (CSS Color 4 §B) --------------------------------------


@pytest.mark.parametrize(
    ("prop", "raw", "expected"),
    [
        # Three- and six-digit idents
        ("color", "ff0000", "rgb(255, 0, 0)"),
        ("color", "f0a", "rgb(255, 0, 170)"),
        ("background-color", "333", "rgb(0, 3, 51)"),
        ("border-top-color", "00ff00", "rgb(0, 255, 0)"),
        ("border-right-color", "123", "rgb(0, 1, 35)"),
        ("border-bottom-color", "12ab", "rgb(0, 18, 171)"),
        ("border-left-color", "000012ab", "rgb(0, 18, 171)"),
        # Integer numbers and dimensions with leading zeros / + / -0
        ("color", "0000000", "rgb(0, 0, 0)"),
        ("color", "+123", "rgb(0, 1, 35)"),
        ("color", "-0", "rgb(0, 0, 0)"),
        ("color", "-0ab", "rgb(0, 0, 171)"),
    ],
)
def test_hashless_hex_color_quirk_accepted_in_quirks_mode(prop, raw, expected):
    # Measured on Chrome 158: only quirks mode accepts these forms.
    quirks = _resolve(f"<style>#t{{border-style:solid;{prop}:{raw}}}</style><div id=t>")
    assert serialize.serialize_computed(prop, quirks[prop]) == expected

    # Limited-quirks and no-quirks reject hashless hex colors.
    for prefix, expected_mode in (
        (
            '<!DOCTYPE HTML PUBLIC "-//W3C//DTD HTML 4.01 Transitional//EN" '
            + '"http://www.w3.org/TR/html4/loose.dtd">',
            "limited-quirks",
        ),
        ("<!DOCTYPE html>", "no-quirks"),
    ):
        doc = dom.parse(
            f"{prefix}<style>#t{{border-style:solid;{prop}:{raw}}}</style><div id=t>"
        )
        assert doc.mode == expected_mode
        strict = css.StyleResolver(
            author=css.document_stylesheets(doc), document_mode=doc.mode
        ).computed_style(doc.query_selector("#t"))
        assert serialize.serialize_computed(prop, strict[prop]) != expected or (
            raw in ("0000000", "-0") and prop == "color"
        )


@pytest.mark.parametrize(
    ("prop", "raw"),
    [
        # Invalid lengths / signs / floats / scientific notation
        ("color", "ff00"),
        ("color", "1234567"),
        ("color", "123px"),
        ("color", "-123"),
        ("color", "12.0"),
        ("color", "1e2"),
        # Properties outside CSS Color 4 §B's list stay strict
        ("outline-color", "ff0000"),
        ("text-decoration-color", "ff0000"),
        ("caret-color", "ff0000"),
        ("border-block-start-color", "ff0000"),
        ("background", "333"),
        ("border", "1px solid 333"),
        ("color", "color-mix(in srgb, ff0000, 00ff00)"),
    ],
)
def test_hashless_hex_color_quirk_rejected_for_invalid_forms_and_other_properties(
    prop, raw
):
    assert properties.parse_declaration(prop, raw, quirks=True) is None


def test_border_color_shorthand_accepts_hashless_hex_in_quirks():
    style = _resolve(
        "<style>#t{border-style:solid;border-color:333 f00 00f 12ab}</style><div id=t>"
    )
    assert (
        serialize.serialize_computed("border-top-color", style["border-top-color"])
        == "rgb(0, 3, 51)"
    )
    assert (
        serialize.serialize_computed("border-right-color", style["border-right-color"])
        == "rgb(255, 0, 0)"
    )
    assert (
        serialize.serialize_computed(
            "border-bottom-color", style["border-bottom-color"]
        )
        == "rgb(0, 0, 15)"
    )
    assert (
        serialize.serialize_computed("border-left-color", style["border-left-color"])
        == "rgb(0, 18, 171)"
    )


# -- Unitless lengths (CSS Values 4 §C) ----------------------------------------


@pytest.mark.parametrize(
    ("prop", "raw", "longhand", "expected"),
    [
        ("width", "100", "width", "100px"),
        ("height", "42", "height", "42px"),
        ("min-width", "10", "min-width", "10px"),
        ("min-height", "10", "min-height", "10px"),
        ("max-width", "200", "max-width", "200px"),
        ("max-height", "200", "max-height", "200px"),
        ("top", "-15", "top", "-15px"),
        ("right", "5", "right", "5px"),
        ("bottom", "5", "bottom", "5px"),
        ("left", "5", "left", "5px"),
        ("margin-top", "-10", "margin-top", "-10px"),
        ("padding-left", "12.5", "padding-left", "12.5px"),
        ("border-top-width", "4", "border-top-width", "4px"),
        ("font-size", "20", "font-size", "20px"),
        ("text-indent", "-8", "text-indent", "-8px"),
        ("vertical-align", "6", "vertical-align", "6px"),
        ("letter-spacing", "2", "letter-spacing", "2px"),
        ("word-spacing", "3", "word-spacing", "3px"),
        ("border-spacing", "4 8", "border-spacing", "4px 8px"),
        ("background-position", "10 20", "background-position-x", "10px"),
        ("background-position", "left 10 top 20", "background-position-y", "20px"),
        ("margin", "10 20", "margin-right", "20px"),
        ("padding", "10 20", "padding-bottom", "10px"),
        ("border-width", "2 4", "border-right-width", "4px"),
    ],
)
def test_unitless_length_quirk_accepted_only_in_quirks_mode(
    prop, raw, longhand, expected
):
    quirks = _resolve(f"<style>#t{{border-style:solid;{prop}:{raw}}}</style><div id=t>")
    assert serialize.serialize_computed(longhand, quirks[longhand]) == expected

    # Limited-quirks and no-quirks reject unitless non-zero lengths.
    for mode in ("limited-quirks", "no-quirks"):
        assert (
            properties.parse_declaration(prop, raw, quirks=(mode == "quirks")) is None
        )


@pytest.mark.parametrize(
    ("prop", "raw"),
    [
        # Math functions and non-listed shorthands/logical properties stay strict.
        ("width", "calc(100)"),
        ("background", "10 20"),
        ("background-position-x", "10"),
        ("border", "10 solid red"),
        ("outline-width", "10"),
        ("inset", "10"),
        ("margin-inline-start", "10"),
        ("padding-block-start", "10"),
        ("border-block-start-width", "10"),
        # Negative restrictions still hold.
        ("padding", "-10"),
        ("border-width", "-10"),
        ("font-size", "-10"),
        ("width", "-10"),
        ("min-width", "-10"),
        ("max-width", "-10"),
        ("border-spacing", "-10"),
    ],
)
def test_unitless_length_quirk_rejected_outside_allowed_forms(prop, raw):
    assert properties.parse_declaration(prop, raw, quirks=True) is None


def test_line_height_stays_a_number_in_quirks_mode():
    style = _resolve("<style>#t{font-size:20px;line-height:10}</style><div id=t>")
    assert isinstance(style["line-height"], values.Number)
    assert style["line-height"].value == 10.0


# -- Inline style, @import, var(), @supports, CSS.supports(), serializer -------


def test_style_attribute_and_var_follow_document_mode():
    doc = dom.parse(
        "<div id=t style='width: 100; color: ff0000; --m: 12; margin-top: var(--m)'>"
    )
    resolver = css.StyleResolver(document_mode=doc.mode)
    style = resolver.computed_style(doc.query_selector("#t"))
    assert style["width"] == 100.0
    assert serialize.serialize_computed("color", style["color"]) == "rgb(255, 0, 0)"
    assert style["margin-top"] == 12.0

    strict_doc = dom.parse(
        "<!DOCTYPE html><div id=t style='width: 100; color: ff0000; --m: 12; margin-top: var(--m)'>"
    )
    strict = css.StyleResolver(document_mode=strict_doc.mode).computed_style(
        strict_doc.query_selector("#t")
    )
    assert strict["width"] == "auto"
    assert strict["margin-top"] == 0.0


def test_imported_stylesheet_inherits_importing_document_mode():
    imported = "p { width: 100; color: 333 }"
    doc = dom.parse("<link rel=stylesheet href=main.css><p>x</p>")
    sheets = css.document_stylesheets(
        doc,
        url="https://example.com/",
        loader=lambda u: "@import 'sub.css';" if u.endswith("main.css") else imported,
    )
    style = css.StyleResolver(author=sheets, document_mode=doc.mode).computed_style(
        doc.query_selector("p")
    )
    assert style["width"] == 100.0
    assert serialize.serialize_computed("color", style["color"]) == "rgb(0, 3, 51)"


def test_supports_declaration_status_and_serializer_stay_strict():
    assert supports.supports("width", "100") is False
    assert supports.supports("color", "ff0000") is False
    assert supports.parse_supports_condition("(width: 100)").matches is False
    assert supports.parse_supports_condition("(color: ff0000)").matches is False
    assert properties.declaration_status("width", "100") == "invalid value"
    assert properties.declaration_status("color", "ff0000") == "invalid value"

    # A quirky declaration serializes in its standard form.
    sheet = css.parse_stylesheet(
        "p { width: 100; color: ff0000 }", document_mode="quirks"
    )
    rule = sheet.rules[0]
    assert (
        serialize.serialize_rule(rule) == "p { width: 100px; color: rgb(255, 0, 0); }"
    )


# -- Case-insensitive class and id selectors, rule index, ancestor filter, memo


@pytest.mark.parametrize(
    ("doctype", "expected"),
    [
        ("", True),
        (
            '<!DOCTYPE HTML PUBLIC "-//W3C//DTD HTML 4.01 Transitional//EN" '
            + '"http://www.w3.org/TR/html4/loose.dtd">',
            False,
        ),
        ("<!DOCTYPE html>", False),
    ],
)
def test_class_and_id_case_sensitivity_by_document_mode(doctype, expected):
    html = f"{doctype}<div id='MyBox'><section class='One Two'><p id='Target' class='FooBar'></p></section></div>"
    doc = dom.parse(html)
    target = doc.query_selector("p")

    assert target.matches("#target.foobar") is expected
    assert target.matches("#mybox .two #TARGET.FOOBAR") is expected
    assert (doc.query_selector("#TARGET.FOOBAR") is target) is expected
    assert (len(doc.query_selector_all(".foobar")) == 1) is expected
    # Attribute selectors on [id=] and [class=] remain case-sensitive in quirks.
    assert target.matches("[id='target']") is False
    assert target.matches("[class='foobar']") is False

    # Cascade rule index and ancestor filter agree with DOM matching.
    sheet = css.parse_stylesheet("#MYBOX .TWO #target.foobar { color: rgb(1, 2, 3) }")
    resolver = css.StyleResolver(user_agent=(), author=sheet, document_mode=doc.mode)
    style = resolver.computed_style(target)
    assert (
        serialize.serialize_computed("color", style["color"]) == "rgb(1, 2, 3)"
    ) is expected


def test_class_and_id_case_insensitivity_is_ascii_only():
    doc = dom.parse("<div id='İ' class='Ä'></div>")
    el = doc.query_selector("div")
    # ASCII only: non-ASCII uppercase stays distinct from lowercase.
    assert el.matches("#i") is False
    assert el.matches(".ä") is False


def test_selector_memo_rejects_mixing_quirks_and_no_quirks():
    doc = dom.parse("<div class='Foo'><span></span></div>")
    span = doc.query_selector("span")
    sel = selectors.compile(":is(.foo) span")
    cache = {}
    assert sel.matches(span, cache, quirks=True) is True
    with pytest.raises(ValueError, match="different quirks"):
        sel.matches(span, cache, quirks=False)


# -- The :active and :hover quirk (Quirks Mode §4.1) ---------------------------


class _HoverElement:
    def __init__(self, local_name, attrs=None, children=()):
        self.local_name = local_name
        self.attrs = dict(attrs or {})
        self.parent_element = None
        self.previous_element_sibling = None
        self.next_element_sibling = None
        self._children = list(children)
        for idx, ch in enumerate(self._children):
            ch.parent_element = self
            if idx > 0:
                ch.previous_element_sibling = self._children[idx - 1]
                self._children[idx - 1].next_element_sibling = ch

    def get_attribute(self, name):
        return self.attrs.get(name)

    def element_children(self):
        return iter(self._children)

    def pseudo_class_state(self, name):
        return name in ("hover", "active", "focus")


@pytest.mark.parametrize(
    ("selector", "tag", "attrs", "quirks_expected"),
    [
        (":hover", "div", {}, False),
        (":active", "div", {}, False),
        ("*:hover", "div", {}, False),
        (":hover:active", "div", {}, False),
        (":hover", "a", {}, False),  # <a> without href is not :any-link
        (":hover", "a", {"href": "#"}, True),
        (":active", "area", {"href": "#"}, True),
        # Type, class, id, attribute, other pseudo-class, or inside :is() disables quirk.
        ("div:hover", "div", {}, True),
        (".a:hover", "div", {"class": "a"}, True),
        ("#x:active", "div", {"id": "x"}, True),
        ("[data-x]:hover", "div", {"data-x": "1"}, True),
        (":hover:focus", "div", {}, True),
        (":is(:hover)", "div", {}, True),
        (":not(:not(:hover))", "div", {}, True),
    ],
)
def test_active_and_hover_quirk(selector, tag, attrs, quirks_expected):
    el = _HoverElement(tag, attrs)
    compiled = selectors.compile(selector)
    assert compiled.matches(el, quirks=False) is True
    assert compiled.matches(el, quirks=True) is quirks_expected


def test_active_and_hover_quirk_with_pseudo_element():
    el = _HoverElement("div")
    # :hover::before has a pseudo-element on the compound -> quirk does NOT apply.
    # (User-action pseudo-classes after ::before still match nothing today; test
    # :hover before ::before where the compound uses the pseudo-element.)
    sel = selectors.compile(":hover::before")
    assert sel.matches(el, pseudo_element="before", quirks=True) is True
    # div > :hover::before -> same; :hover > ::before -> :hover is its own compound.
    _HoverElement("div", children=(el,))
    assert (
        selectors.compile(":hover > ::before").matches(
            el, pseudo_element="before", quirks=True
        )
        is False
    )
    assert (
        selectors.compile(":hover > ::before").matches(
            el, pseudo_element="before", quirks=False
        )
        is True
    )
