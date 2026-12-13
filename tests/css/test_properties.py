"""Tests for the property table in ``fastenough.css.properties``."""

from collections import Counter

import pytest

from fastenough import css
from fastenough.css import properties, values
from fastenough.css.stylesheet import StyleRule
from fastenough.dom import parse

L = values.Length
P = values.Percentage
C = values.Color


def _background(color, **overrides):
    """The full ``background`` expansion, every omitted part at its initial."""
    base = {
        "background-image": ("none",),
        "background-position-x": (P(0.0),),
        "background-position-y": (P(0.0),),
        "background-size": (("auto", "auto"),),
        "background-repeat": (("repeat", "repeat"),),
        "background-attachment": ("scroll",),
        "background-origin": ("padding-box",),
        "background-clip": ("border-box",),
        "background-color": color,
    }
    base.update(overrides)
    return base


VALID = [
    ("display", "block", "block"),
    ("display", "inline-block", "inline-block"),
    ("position", "absolute", "absolute"),
    ("float", "left", "left"),
    ("clear", "both", "both"),
    ("visibility", "collapse", "collapse"),
    ("box-sizing", "border-box", "border-box"),
    ("overflow-x", "auto", "auto"),
    ("overflow-y", "clip", "clip"),
    ("width", "auto", "auto"),
    ("width", "min-content", "min-content"),
    ("height", "50%", P(50)),
    ("min-width", "0", L(0, "px")),
    ("min-height", "12px", L(12, "px")),
    ("max-width", "none", "none"),
    ("max-height", "fit-content", "fit-content"),
    ("top", "auto", "auto"),
    ("right", "-2em", L(-2, "em")),
    ("bottom", "10%", P(10)),
    ("left", "0", L(0, "px")),
    ("margin-top", "auto", "auto"),
    ("margin-right", "-1px", L(-1, "px")),
    ("margin-bottom", "1em", L(1, "em")),
    ("margin-left", "5%", P(5)),
    ("padding-top", "0", L(0, "px")),
    ("padding-right", "1px", L(1, "px")),
    ("padding-bottom", "2em", L(2, "em")),
    ("padding-left", "3%", P(3)),
    ("border-top-width", "thin", "thin"),
    ("border-right-width", "3px", L(3, "px")),
    ("border-bottom-width", "medium", "medium"),
    ("border-left-width", "thick", "thick"),
    ("border-top-style", "dotted", "dotted"),
    ("border-right-style", "hidden", "hidden"),
    ("border-bottom-style", "double", "double"),
    ("border-left-style", "none", "none"),
    ("border-top-color", "red", C(255, 0, 0)),
    ("border-right-color", "currentcolor", "currentcolor"),
    ("border-bottom-color", "#abc", C(170, 187, 204)),
    ("border-left-color", "transparent", C(0, 0, 0, 0)),
    ("color", "CanvasText", C(0, 0, 0)),
    ("background-color", "yellow", C(255, 255, 0)),
    (
        "font-family",
        "'Times New Roman', serif",
        ("Times New Roman", values.GenericFamily("serif")),
    ),
    ("font-family", "Arial Black", ("Arial Black",)),
    # A generic keyword after the first word is an ordinary word.
    ("font-family", "Segoe UI Emoji", ("Segoe UI Emoji",)),
    ("font-family", "Noto Sans Math", ("Noto Sans Math",)),
    ("font-family", "foo serif", ("foo serif",)),
    ("font-family", "MONOSPACE", (values.GenericFamily("monospace"),)),
    ("font-family", '"inherit", "serif"', ("inherit", "serif")),
    (
        "font-family",
        "Helvetica, Verdana, sans-serif",
        ("Helvetica", "Verdana", values.GenericFamily("sans-serif")),
    ),
    ("font-size", "2em", L(2, "em")),
    ("font-size", "large", "large"),
    ("font-style", "italic", "italic"),
    ("font-weight", "bold", "bold"),
    ("font-weight", "350", 350),
    ("line-height", "normal", "normal"),
    ("line-height", "1.5", 1.5),
    ("line-height", "20px", L(20, "px")),
    ("text-align", "match-parent", "match-parent"),
    ("text-indent", "2em", L(2, "em")),
    ("text-transform", "uppercase", "uppercase"),
    ("text-decoration-line", "underline", frozenset({"underline"})),
    (
        "text-decoration-line",
        "underline overline",
        frozenset({"underline", "overline"}),
    ),
    ("text-decoration-line", "none", frozenset()),
    ("text-decoration-style", "wavy", "wavy"),
    ("text-decoration-color", "currentColor", "currentcolor"),
    ("white-space", "pre-wrap", "pre-wrap"),
    ("vertical-align", "super", "super"),
    ("vertical-align", "-2px", L(-2, "px")),
    ("letter-spacing", "normal", "normal"),
    ("letter-spacing", "1px", L(1, "px")),
    ("word-spacing", "20%", P(20)),
    ("list-style-type", "upper-roman", "upper-roman"),
    ("list-style-position", "inside", "inside"),
    ("border-collapse", "collapse", "collapse"),
    ("border-spacing", "2px", (L(2, "px"), L(2, "px"))),
    ("border-spacing", "1px 2em", (L(1, "px"), L(2, "em"))),
    ("caption-side", "bottom", "bottom"),
    # Roadmap step 9a: the common properties.
    ("opacity", "0.5", 0.5),
    ("opacity", "50%", P(50)),
    ("opacity", "3", 3),  # preserved as specified, clamped when computed
    ("z-index", "auto", "auto"),
    ("z-index", "5", 5),
    ("z-index", "-2", -2),
    ("pointer-events", "none", "none"),
    ("pointer-events", "auto", "auto"),
    ("cursor", "pointer", "pointer"),
    ("cursor", "zoom-in", "zoom-in"),
    ("outline-style", "auto", "auto"),
    ("outline-style", "solid", "solid"),
    ("outline-color", "auto", "auto"),
    ("outline-color", "red", C(255, 0, 0)),
    ("outline-width", "thin", "thin"),
    ("outline-width", "2px", L(2, "px")),
    ("outline-offset", "2px", L(2, "px")),
    ("outline-offset", "inset", "inset"),
    ("font-variant-caps", "small-caps", "small-caps"),
    ("font-variant-caps", "titling-caps", "titling-caps"),
    ("font-width", "condensed", "condensed"),
    ("font-width", "50%", P(50)),
    ("flex-direction", "column-reverse", "column-reverse"),
    ("flex-wrap", "wrap-reverse", "wrap-reverse"),
    ("flex-grow", "2", 2),
    ("flex-grow", "0.5", 0.5),
    ("flex-shrink", "1", 1),
    ("flex-basis", "auto", "auto"),
    ("flex-basis", "content", "content"),
    ("flex-basis", "30%", P(30)),
    ("order", "2", 2),
    ("order", "-1", -1),
    ("row-gap", "normal", "normal"),
    ("row-gap", "8px", L(8, "px")),
    ("row-gap", "thin", "thin"),
    ("column-gap", "10%", P(10)),
    ("justify-content", "normal", "normal"),
    ("justify-content", "space-between", "space-between"),
    ("justify-content", "safe center", "safe center"),
    ("justify-content", "left", "left"),
    ("align-content", "unsafe center", "unsafe center"),
    ("align-content", "baseline", "baseline"),
    ("align-content", "first baseline", "baseline"),
    ("align-content", "baseline first", "baseline"),
    ("align-content", "last baseline", "last baseline"),
    ("align-items", "normal", "normal"),
    ("align-items", "stretch", "stretch"),
    ("align-items", "self-start", "self-start"),
    ("align-items", "safe self-end", "safe self-end"),
    ("align-self", "auto", "auto"),
    ("align-self", "safe normal", "safe normal"),
    ("justify-items", "legacy", "legacy"),
    ("justify-items", "legacy left", "legacy left"),
    ("justify-items", "left legacy", "legacy left"),
    ("justify-self", "right", "right"),
    ("justify-self", "unsafe start", "unsafe start"),
    # The stretch items: border-radius corners and the shadow lists.
    ("border-top-left-radius", "5%", (P(5), P(5))),
    (
        "border-bottom-right-radius",
        "55pt 25pt",
        (L(55, "pt"), L(25, "pt")),
    ),
    ("box-shadow", "none", "none"),
    (
        "box-shadow",
        "1px 2px",
        ((L(1, "px"), L(2, "px"), L(0, "px"), L(0, "px"), "currentcolor", False),),
    ),
    (
        "box-shadow",
        "inset red 1px 2px 3px -4px",
        ((L(1, "px"), L(2, "px"), L(3, "px"), L(-4, "px"), C(255, 0, 0), True),),
    ),
    ("text-shadow", "none", "none"),
    (
        "text-shadow",
        "red 1px 2px 3px",
        ((L(1, "px"), L(2, "px"), L(3, "px"), C(255, 0, 0)),),
    ),
    # Roadmap step 9d: transforms.
    ("transform", "none", "none"),
    (
        "transform",
        "translate(10px, 20%) rotate(0.5turn)",
        (
            values.TransformFunction("translate", (L(10, "px"), P(20))),
            values.TransformFunction("rotate", (values.Angle(0.5, "turn"),)),
        ),
    ),
    (
        "transform",
        "MATRIX3D(1,0,0,0, 0,1,0,0, 0,0,1,0, 0,0,0,1)",
        (
            values.TransformFunction(
                "matrix3d",
                (
                    1.0,
                    0.0,
                    0.0,
                    0.0,
                    0.0,
                    1.0,
                    0.0,
                    0.0,
                    0.0,
                    0.0,
                    1.0,
                    0.0,
                    0.0,
                    0.0,
                    0.0,
                    1.0,
                ),
            ),
        ),
    ),
    (
        "transform-origin",
        "left top",
        (values.Position("left", "top"), L(0, "px")),
    ),
    (
        "transform-origin",
        "10px 20% 5em",
        (values.Position(L(10, "px"), P(20)), L(5, "em")),
    ),
    ("transform-box", "content-box", "content-box"),
    ("transform-style", "preserve-3d", "preserve-3d"),
    ("backface-visibility", "hidden", "hidden"),
    ("perspective", "none", "none"),
    ("perspective", "1000px", L(1000, "px")),
    (
        "perspective-origin",
        "right 10px bottom 2em",
        values.Position(("right", L(10, "px")), ("bottom", L(2, "em"))),
    ),
    ("translate", "10px", (L(10, "px"), L(0, "px"), L(0, "px"))),
    ("translate", "10% 20px 5px", (P(10), L(20, "px"), L(5, "px"))),
    (
        "rotate",
        "z 30deg",
        ((0.0, 0.0, 1.0), values.Angle(30, "deg")),
    ),
    ("rotate", "1 2 3 30deg", ((1.0, 2.0, 3.0), values.Angle(30, "deg"))),
    ("scale", "2", (2.0, 2.0, 1.0)),
    ("scale", "50% 2", (P(50), 2.0, 1.0)),
    ("scale", "1 2 3", (1.0, 2.0, 3.0)),
    # Roadmap step 9d: the remaining common properties.
    ("word-break", "break-word", "break-word"),
    ("overflow-wrap", "anywhere", "anywhere"),
    ("hyphens", "auto", "auto"),
    ("tab-size", "3", values.Number(3.0)),
    ("tab-size", "2em", L(2, "em")),
    ("text-overflow", "clip", ("clip",)),
    ("text-overflow", "fade(10px) '...'", (("fade", L(10, "px")), ("string", "..."))),
    ("direction", "rtl", "rtl"),
    ("unicode-bidi", "isolate-override", "isolate-override"),
    ("writing-mode", "vertical-rl", "vertical-rl"),
    ("user-select", "contain", "contain"),
    ("resize", "block", "block"),
    ("caret-color", "auto", "auto"),
    ("caret-color", "red auto", (C(255, 0, 0), "auto")),
    ("accent-color", "transparent", C(0, 0, 0, 0)),
    ("appearance", "base-select", "base-select"),
    ("touch-action", "pan-left pan-y", "pan-left pan-y"),
    # The Compat Standard's pinch-zoom, in any order, stored canonically.
    ("touch-action", "pinch-zoom", "pinch-zoom"),
    ("touch-action", "pinch-zoom pan-y pan-x", "pan-x pan-y pinch-zoom"),
    ("touch-action", "pan-up pinch-zoom", "pan-up pinch-zoom"),
    ("table-layout", "fixed", "fixed"),
    ("empty-cells", "hide", "hide"),
    ("isolation", "isolate", "isolate"),
    ("mix-blend-mode", "plus-lighter", "plus-lighter"),
    ("aspect-ratio", "16/9", (False, 16, 9)),
    ("aspect-ratio", "auto 16/9", (True, 16, 9)),
    ("will-change", "auto", "auto"),
    ("will-change", "scroll-position, transform", ("scroll-position", "transform")),
]


@pytest.mark.parametrize(("name", "text", "expected"), VALID)
def test_valid_longhand_values(name, text, expected):
    assert properties.parse_declaration(name, text) == {name: expected}


INVALID = [
    ("display", "block inline"),
    ("display", "blockify"),
    ("position", "center"),
    ("float", "both"),
    ("clear", "up"),
    ("visibility", "none"),
    ("box-sizing", "padding-box"),
    ("overflow-x", "scroll auto"),
    ("overflow-y", "none"),
    ("width", "-1px"),
    ("height", "none"),
    ("min-width", "-1%"),
    ("min-height", "contents"),
    ("max-width", "-1px"),
    ("max-height", "-1px"),
    ("top", "none"),
    ("right", "auto auto"),
    ("bottom", "1px 2px"),
    ("left", "inherit initial"),
    ("margin-top", "none"),
    ("margin-right", "1px 2px"),
    ("margin-bottom", "auto auto"),
    ("margin-left", "1deg"),
    ("padding-top", "auto"),
    ("padding-right", "-1px"),
    ("padding-bottom", "-1%"),
    ("padding-left", "none"),
    ("border-top-width", "-1px"),
    ("border-right-width", "1%"),
    ("border-bottom-width", "auto"),
    ("border-left-width", "solid"),
    ("border-top-style", "none solid"),
    ("border-right-style", "dotted dashed"),
    ("border-bottom-style", "width"),
    ("border-left-style", "1px"),
    ("border-top-color", "notacolor"),
    ("border-right-color", "1px"),
    ("border-bottom-color", "red blue"),
    ("border-left-color", "solid"),
    ("color", "currentcolor currentcolor"),
    ("background-color", "none"),
    ("font-family", "serif, 1px"),
    ("font-family", "a, , b"),
    # An unquoted name cannot start with a generic or system font keyword,
    # and cannot contain a CSS-wide keyword or `default` anywhere
    # (css-fonts-4 section 2.1.1, as browsers read it).
    ("font-family", "cursive serif"),
    ("font-family", "Emoji One"),
    ("font-family", "caption Pro"),
    ("font-family", "Foo inherit"),
    ("font-family", "Foo default Bar"),
    ("font-family", "FirstName, inherit, LastName"),
    ("font-family", "FirstName, initial, LastName"),
    ("font-family", "FirstName, unset, LastName"),
    ("font-family", "FirstName, revert, LastName"),
    ("font-family", "FirstName, revert-layer, LastName"),
    ("font-family", "default, FirstName, LastName"),
    ("font-family", "caption"),
    ("font-family", "status-bar, serif"),
    ("font-family", '"Lucida" Grande, sans-serif'),
    ("font-family", "Ahem!, sans-serif"),
    ("font-family", "Hawaii 5-0, sans-serif"),
    ("font-size", "-1px"),
    ("font-size", "huge"),
    ("font-style", "oblique 10deg"),
    ("font-weight", "0"),
    ("font-weight", "1001"),
    ("font-weight", "heavy"),
    ("line-height", "-1"),
    ("line-height", "-1px"),
    ("text-align", "middle"),
    ("text-indent", "auto"),
    ("text-transform", "small-caps"),
    ("text-decoration-line", "underline none"),
    ("text-decoration-line", "wavy"),
    ("text-decoration-style", "none"),
    ("text-decoration-color", "1px"),
    ("white-space", "normal nowrap"),
    ("vertical-align", "auto"),
    ("letter-spacing", "10%"),
    ("word-spacing", "1deg"),
    ("list-style-type", "1"),
    ("list-style-position", "middle"),
    ("border-collapse", "none"),
    ("border-spacing", "-1px"),
    ("border-spacing", "1px 2px 3px"),
    ("caption-side", "left"),
    # Roadmap step 9a: the common properties.
    ("opacity", "red"),
    ("opacity", "50px"),
    ("opacity", "calc(50%)"),
    ("z-index", "1.5"),
    ("z-index", "none"),
    ("pointer-events", "visiblePainted"),  # SVG-only, unsupported
    ("pointer-events", "fill"),
    ("cursor", "pointer wait"),
    ("cursor", "url(a.png) 2, pointer"),
    ("cursor", "url(a.png), red"),
    ("cursor", "pointer, url(a.png)"),
    ("cursor", "src(a.png), auto"),  # <url-set> unsupported
    ("outline-style", "hidden"),  # not a legal outline style
    ("outline-color", "1px"),
    ("outline-width", "-1px"),
    ("outline-offset", "50%"),
    ("font-variant-caps", "small-caps normal"),
    ("font-width", "condenseder"),
    ("font-width", "calc(50%)"),
    ("font-width", "-1%"),
    ("flex-direction", "row-reversed"),
    ("flex-wrap", "no-wrap"),
    ("flex-grow", "-1"),
    ("flex-shrink", "-0.5"),
    ("flex-basis", "-1px"),
    ("order", "1.5"),
    ("row-gap", "-1px"),
    ("row-gap", "auto"),
    ("column-gap", "bogus"),
    ("justify-content", "safe baseline"),  # justify-* take no baseline
    ("justify-content", "baseline"),
    ("justify-content", "center safe"),  # fixed order after the overflow
    ("justify-content", "self-start"),  # not a content position
    ("align-content", "left"),  # left/right belong to the justify-* side
    ("align-content", "safe self-start"),
    ("align-items", "left"),
    ("align-items", "safe stretch"),  # stretch is not under the overflow
    ("align-self", "legacy"),
    ("justify-items", "legacy bogus"),
    ("justify-items", "left center"),
    ("justify-self", "flow-start left"),
    # The stretch items.
    ("border-top-left-radius", "-1px"),
    ("border-top-left-radius", "1px 2px 3px"),
    ("box-shadow", "1px"),
    ("box-shadow", "1px 2px -3px"),  # a negative blur radius
    ("box-shadow", "inset"),
    ("box-shadow", "none, 1px 2px"),
    ("box-shadow", "1px red 2px"),  # the length term is broken
    ("box-shadow", "1px 2px 3px 4px 5px"),
    ("box-shadow", "inset red inset 1px 2px"),
    ("text-shadow", "1px 2px 3px 4px"),
    ("text-shadow", "inset 1px 2px"),  # no inset for text
    ("text-shadow", "1px 2px -3px"),
    # Roadmap step 9d: transforms.
    ("transform", "none rotate(1deg)"),
    ("transform", "rotate(1deg), scale(2)"),
    ("transform", "translate(10px 20px)"),  # the grammar has a comma
    ("transform", "translate(10px, 20px, 30px)"),
    ("transform", "translateZ(10%)"),  # lengths only
    ("transform", "perspective(-1px)"),
    ("transform", "rotate(1)"),  # a unitless non-zero angle
    ("transform", "scale()"),
    ("transform", "bogus(1)"),
    ("transform-origin", "left top 10%"),  # the third value is a length
    ("transform-origin", "right 10px bottom"),  # not a two-value position
    ("transform-origin", "right 10px bottom 2em"),  # no edge-offset form
    ("perspective", "-1px"),
    ("perspective", "10%"),
    ("translate", "10px 20px 30%"),
    ("translate", "none 10px"),
    ("rotate", "1 2 30deg"),  # a three-number axis needs all three
    ("rotate", "30deg x y"),
    ("scale", "none 2"),
    ("scale", "1 2 3 4"),
    # Roadmap step 9d: the remaining common properties.
    ("word-break", "break"),
    ("overflow-wrap", "break-all"),
    ("hyphens", "none auto"),
    ("tab-size", "-1"),
    ("tab-size", "10%"),
    ("text-overflow", "clip ellipsis fade"),
    ("text-overflow", "bogus"),
    ("text-overflow", "fade(1px 2px)"),
    ("direction", "auto"),
    ("unicode-bidi", "bidi"),
    ("writing-mode", "horizontal"),
    ("user-select", "all text"),
    ("resize", "auto"),
    ("caret-color", "auto red"),
    ("caret-color", "red blue green"),
    ("accent-color", "red blue"),
    ("appearance", "search"),
    ("touch-action", "pan-x pan-left"),
    ("touch-action", "auto pan-x"),
    ("touch-action", "pinch-zoom pinch-zoom"),
    ("touch-action", "manipulation pinch-zoom"),
    ("touch-action", "pan-x pan-y pinch-zoom pan-left"),
    ("table-layout", "auto fixed"),
    ("empty-cells", "none"),
    ("isolation", "auto isolate"),
    ("mix-blend-mode", "scroll"),
    ("aspect-ratio", "auto auto"),
    ("aspect-ratio", "-1/2"),
    ("aspect-ratio", "16/"),
    ("will-change", "auto, transform"),
    ("will-change", "none"),
    ("will-change", "all"),
    ("background-image", "conic-gradient(from 50%, red, blue)"),
]


@pytest.mark.parametrize(("name", "text"), INVALID)
def test_invalid_longhand_values(name, text):
    assert properties.parse_declaration(name, text) is None


@pytest.mark.parametrize(
    ("name", "text", "expected"),
    [
        (
            "margin",
            "1px",
            {
                "margin-top": L(1, "px"),
                "margin-right": L(1, "px"),
                "margin-bottom": L(1, "px"),
                "margin-left": L(1, "px"),
            },
        ),
        (
            "margin",
            "1px 2px",
            {
                "margin-top": L(1, "px"),
                "margin-right": L(2, "px"),
                "margin-bottom": L(1, "px"),
                "margin-left": L(2, "px"),
            },
        ),
        (
            "margin",
            "1px 2px 3px",
            {
                "margin-top": L(1, "px"),
                "margin-right": L(2, "px"),
                "margin-bottom": L(3, "px"),
                "margin-left": L(2, "px"),
            },
        ),
        (
            "padding",
            "1px 2px 3px 4px",
            {
                "padding-top": L(1, "px"),
                "padding-right": L(2, "px"),
                "padding-bottom": L(3, "px"),
                "padding-left": L(4, "px"),
            },
        ),
        (
            "inset",
            "1px auto",
            {
                "top": L(1, "px"),
                "right": "auto",
                "bottom": L(1, "px"),
                "left": "auto",
            },
        ),
        (
            "border-width",
            "thin thick",
            {
                "border-top-width": "thin",
                "border-right-width": "thick",
                "border-bottom-width": "thin",
                "border-left-width": "thick",
            },
        ),
        (
            "overflow",
            "hidden",
            {"overflow-x": "hidden", "overflow-y": "hidden"},
        ),
        (
            "overflow",
            "hidden auto",
            {"overflow-x": "hidden", "overflow-y": "auto"},
        ),
        (
            "list-style",
            "square inside",
            {
                "list-style-type": "square",
                "list-style-position": "inside",
                "list-style-image": "none",
            },
        ),
        (
            "list-style",
            "none",
            {
                "list-style-type": "none",
                "list-style-position": "outside",
                "list-style-image": "none",
            },
        ),
        (
            "text-decoration",
            "underline wavy red",
            {
                "text-decoration-line": frozenset({"underline"}),
                "text-decoration-thickness": "auto",
                "text-decoration-style": "wavy",
                "text-decoration-color": C(255, 0, 0),
            },
        ),
        (
            "text-decoration",
            "none",
            {
                "text-decoration-line": frozenset(),
                "text-decoration-thickness": "auto",
                "text-decoration-style": "solid",
                "text-decoration-color": "currentcolor",
            },
        ),
        ("background", "red", _background(C(255, 0, 0))),
    ],
)
def test_shorthand_expansion(name, text, expected):
    assert properties.parse_declaration(name, text) == expected


BORDER_EXPECTED = {
    f"border-{side}-{part}": value
    for side in ("top", "right", "bottom", "left")
    for part, value in (
        ("width", L(1, "px")),
        ("style", "solid"),
        ("color", C(255, 0, 0)),
    )
}


def test_border_shorthand_expands_to_all_sides():
    assert properties.parse_declaration("border", "1px solid red") == BORDER_EXPECTED


def test_border_shorthand_fills_in_initial_components():
    parsed = properties.parse_declaration("border", "solid")

    assert parsed["border-top-width"] == "medium"
    assert parsed["border-top-style"] == "solid"
    assert parsed["border-top-color"] == "currentcolor"
    assert parsed["border-left-style"] == "solid"


def test_border_side_shorthand_expands_to_one_side():
    assert properties.parse_declaration("border-top", "2px dashed red") == {
        "border-top-width": L(2, "px"),
        "border-top-style": "dashed",
        "border-top-color": C(255, 0, 0),
    }


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("margin", "1px 2px 3px 4px 5px"),
        ("margin", "1px none"),
        ("padding", "-1px"),
        ("border", "1px 2px solid"),
        ("border", "solid dashed"),
        ("border", "notacolor"),
        ("list-style", "disc square"),
        ("text-decoration", "none underline"),
        ("background", "red blue"),
        ("overflow", "hidden auto scroll"),
    ],
)
def test_invalid_shorthands(name, text):
    assert properties.parse_declaration(name, text) is None


@pytest.mark.parametrize("keyword", ["initial", "inherit", "unset", "revert"])
def test_css_wide_keywords_on_a_longhand(keyword):
    assert properties.parse_declaration("color", keyword) == {"color": keyword}


@pytest.mark.parametrize("keyword", ["initial", "inherit", "unset", "revert"])
def test_css_wide_keywords_on_a_shorthand(keyword):
    assert properties.parse_declaration("margin", keyword) == {
        "margin-top": keyword,
        "margin-right": keyword,
        "margin-bottom": keyword,
        "margin-left": keyword,
    }


def test_css_wide_keywords_must_be_alone():
    assert properties.parse_declaration("margin", "1px inherit") is None


def test_var_gives_a_pending_substitution():
    from fastenough.css.properties import PendingSubstitution

    pending = properties.parse_declaration("color", "var(--x)")
    assert isinstance(pending["color"], PendingSubstitution)
    assert pending["color"].property == "color"

    margin = properties.parse_declaration("margin", "var(--m) 0")
    values = list(margin.values())
    assert len(values) == 4
    assert all(value is values[0] for value in values)

    assert properties.parse_declaration("margin", "calc(var(--x) + 1px)") is not None
    assert properties.parse_declaration("color", "var(--x, red)") is not None


@pytest.mark.parametrize("value", ["var(--a,)", "var(--a, red, blue)"])
def test_valid_var_fallbacks(value):
    assert properties.parse_declaration("color", value) is not None


@pytest.mark.parametrize(
    "value",
    ["var(foo)", "var()", "var(--a --b)", "var(1)", "var(--a, var(b))"],
)
def test_malformed_var_is_invalid(value):
    assert properties.parse_declaration("color", value) is None


def test_malformed_var_invalidates_a_custom_property():
    assert properties.parse_declaration("--x", "var(foo)") is None


def test_unknown_property_with_var_is_invalid():
    assert properties.parse_declaration("foo-unknown", "var(--x)") is None


def test_custom_properties_keep_raw_values():
    parsed = properties.parse_declaration("--Foo", "some raw value")

    assert list(parsed) == ["--Foo"]
    assert parsed["--Foo"][0].value == "some"


def test_unknown_properties_are_invalid():
    assert properties.parse_declaration("made-up", "value") is None
    assert properties.is_supported("made-up") is False


@pytest.mark.parametrize(
    ("name", "value", "status"),
    [
        ("color", "red", None),
        ("margin", "1px 2px", None),
        ("--x", "anything at all", None),
        # A well-formed var() is valid at parse time whatever it will find.
        ("color", "var(--x, blue)", None),
        ("made-up", "value", "unknown property"),
        ("CONTAIN", "layout", "unknown property"),
        ("CLIP-PATH", "inset(1deg)", "invalid value"),
        ("FILTER", "blur(1deg)", "invalid value"),
        ("-webkit-box-shadow", "1px", "invalid value"),
        ("-webkit-box-flex", "1", "unknown property"),
        # An unknown name is unknown even when its var() is well formed.
        ("made-up", "var(--x)", "unknown property"),
        # A known name with a value this engine rejects. The value can still
        # be valid CSS that is newer than this engine.
        ("color", "color(--foo 1 0 0)", "invalid value"),
        ("display", "flexy", "invalid value"),
        ("margin", "1px 2px 3px 4px 5px", "invalid value"),
        # A malformed var() is invalid at parse time, even for a custom
        # property, whose name is known.
        ("color", "var(--x --y)", "invalid value"),
        ("--x", "var(foo)", "invalid value"),
    ],
)
def test_declaration_status(name, value, status):
    assert properties.declaration_status(name, value) == status
    # The status classifies exactly what parse_declaration decides.
    assert (properties.parse_declaration(name, value) is not None) == (status is None)


@pytest.mark.parametrize(
    ("name", "supported"),
    [
        ("display", True),
        ("DISPLAY", True),
        ("margin", True),
        ("border-top-color", True),
        ("cursor", True),
        ("font-stretch", True),
        ("--custom", False),
        ("filter", True),
        ("clip-path", True),
        ("contain", False),
    ],
)
def test_is_supported(name, supported):
    assert properties.is_supported(name) is supported


def test_later_longhand_beats_an_earlier_shorthand():
    class Element:
        local_name = "p"
        parent_element = None
        previous_element_sibling = None
        next_element_sibling = None

        def __init__(self, style):
            self.style = style

        def get_attribute(self, name):
            return self.style if name == "style" else None

        def element_children(self):
            return iter(())

    def margin_top(style):
        resolver = css.StyleResolver(user_agent=())
        element = Element(style)
        return resolver.cascaded_values(element)["margin-top"].value

    assert margin_top("margin: 1px; margin-top: 5px") == L(5, "px")
    assert margin_top("margin-top: 5px; margin: 0") == L(0, "px")


def test_the_user_agent_sheet_drops_only_unsupported_declarations():
    sheet = css.default_stylesheet()
    dropped = Counter()
    total = 0
    for rule in sheet.rules:
        if not isinstance(rule, StyleRule):
            continue
        for declaration in rule.declarations:
            total += 1
            if (
                properties.parse_user_agent_declaration(
                    declaration.name, declaration.value
                )
                is None
            ):
                dropped[declaration.name] += 1

    assert total == 306
    assert sum(dropped.values()) == 6
    # Step 9a made ten of the 23 previously dropped declarations valid:
    # cursor (line 170), outline (171), the three align-content values
    # (437, 441, 444), the three justify-self values (480, 483, 486),
    # pointer-events (148) and text-shadow (406). Step 9b made object-fit
    # (491) valid, and step 9d made both appearance declarations (407, 429)
    # valid. Step 9g restored the HTML Standard's logical declarations,
    # collapsing 26 two-declaration physical pairs into 1-declaration
    # logical shorthands (245 -> 219). Step 9h made counter-reset and
    # counter-increment valid (10 -> 8). Step 9i made overflow-clip-margin
    # (393, 396) valid (8 -> 6). Everything still dropped is an
    # unsupported property name.
    # Step 2b added seven img[align] rules (219 -> 226 declarations).
    # The th text-align rule (HTML 15.3.8) made it 227; it is valid for the
    # user-agent parser, so the dropped count stays 6. Renderer step 6c-2
    # added 38 form control declarations (227 -> 265), all valid. Step 6c-3
    # added 36 more (265 -> 301), all valid.
    assert sorted(dropped) == [
        "contain",
        "contain-intrinsic-size",
        "content-visibility",
        "display-outside",
        "field-sizing",
    ]
    assert not any(properties.is_supported(name) for name in dropped)


# -- Roadmap step 9a: the common properties ----------------------------------------


class ComputeElement:
    """A bare element, root-less, for computed-value tests."""

    local_name = "p"
    parent_element = None
    previous_element_sibling = None
    next_element_sibling = None

    def __init__(self):
        self.style = ""

    def get_attribute(self, name):
        return self.style if name == "style" else None

    def element_children(self):
        return iter(())


def _computed(style, *names):
    """The computed values of ``names`` for one inline ``style``."""
    element = ComputeElement()
    element.style = style
    resolver = css.StyleResolver(user_agent=())
    computed = resolver.computed_style(element)
    return (
        computed[names[0]]
        if len(names) == 1
        else tuple(computed[name] for name in names)
    )


def test_cursor_keeps_images_as_written():
    parsed = properties.parse_declaration("cursor", "url(a.png) 2 3, pointer")
    (segments, keyword) = parsed["cursor"]

    assert keyword == "pointer"
    assert len(segments) == 1
    items, x, y = segments[0]
    assert len(items) == 1
    assert items[0].type == "url"
    assert items[0].value == "a.png"
    assert (x, y) == (2, 3)

    parsed = properties.parse_declaration("cursor", "url(a.svg), url(b.png) 1 2, wait")
    segments, keyword = parsed["cursor"]
    assert keyword == "wait"
    assert [(segment[1], segment[2]) for segment in segments] == [(None, None), (1, 2)]
    assert segments[0][0][0].value == "a.svg"


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("opacity", "calc(0.5 + 0.2)"),
        ("z-index", "calc(1 + 1)"),
        ("z-index", "calc(2.5)"),
        ("order", "calc(1 + 1)"),
        ("flex-grow", "clamp(0, 2, 4)"),
        ("flex-shrink", "calc(1 + 1)"),
        ("flex-basis", "calc(10% + 1px)"),
        ("row-gap", "calc(1px + 2px)"),
        ("outline-width", "calc(2px * 3)"),
        ("outline-offset", "calc(1px + 2em)"),
    ],
)
def test_math_functions_where_the_grammar_takes_a_number_or_length(name, text):
    assert properties.parse_declaration(name, text) is not None


def test_z_index_and_order_round_a_math_function_half_towards_infinity():
    # 1.5 rounds to 2 and -1.5 to -1 (CSS Values 4's rule).
    assert _computed("z-index: calc(1.5)", "z-index") == 2
    assert _computed("z-index: calc(-1.5)", "z-index") == -1
    assert _computed("order: calc(2.5)", "order") == 3
    assert _computed("z-index: 7", "z-index") == 7
    assert _computed("z-index: auto", "z-index") == "auto"


def test_opacity_computes_to_a_clamped_number():
    assert _computed("opacity: 0.5", "opacity") == 0.5
    assert _computed("opacity: 50%", "opacity") == 0.5
    assert _computed("opacity: 300%", "opacity") == 1.0
    assert _computed("opacity: -0.5", "opacity") == 0.0
    assert _computed("opacity: calc(0.5 + 0.5)", "opacity") == 1.0
    assert _computed("opacity: 2", "opacity") == 1.0


def test_outline_width_computes_to_zero_without_a_visible_style():
    assert _computed(
        "outline: 2px solid red", "outline-width", "outline-style", "outline-color"
    ) == (2.0, "solid", C(255, 0, 0))
    # css-ui-4: outline-width accepts border-width's values "with the same
    # meaning", and is ignored when the style is auto.
    assert _computed("outline: 2px none", "outline-width") == 0.0
    assert _computed(
        "outline: 2px auto", "outline-width", "outline-style", "outline-color"
    ) == (0.0, "auto", "auto")
    assert _computed("outline: thick dotted", "outline-width") == 5.0
    # outline-color: auto keeps the keyword with an auto style and resolves
    # to currentColor otherwise.
    assert _computed(
        "outline: solid", "outline-width", "outline-style", "outline-color"
    ) == (3.0, "solid", C(0, 0, 0))
    assert _computed(
        "outline: auto solid", "outline-width", "outline-style", "outline-color"
    ) == (3.0, "solid", C(0, 0, 0))
    # outline-offset computes to pixels, and inset keeps its name.
    assert _computed("outline-offset: 2px", "outline-offset") == 2.0
    assert _computed("outline-offset: inset", "outline-offset") == "inset"


def test_font_width_computes_to_a_percentage():
    assert _computed("font-width: condensed", "font-width") == P(75)
    assert _computed("font-width: normal", "font-width") == P(100)
    assert _computed("font-width: 50%", "font-width") == P(50)
    # The legacy alias validates and cascades as the same longhand.
    assert _computed("font-stretch: ultra-expanded", "font-width") == P(200)
    assert properties.parse_declaration("font-stretch", "condensed") == {
        "font-width": "condensed"
    }


def test_gap_properties_compute():
    assert _computed("row-gap: normal", "row-gap") == "normal"
    assert _computed("row-gap: thin", "row-gap") == 1.0
    assert _computed("gap: 8px 1em", "row-gap", "column-gap") == (8.0, 16.0)
    assert _computed("row-gap: 10%", "row-gap") == P(10)


def test_flex_factors_compute_as_numbers():
    assert _computed("flex-grow: 2", "flex-grow") == 2
    assert _computed("flex-grow: calc(1 + 1)", "flex-grow") == 2.0
    assert _computed("flex-basis: 10%", "flex-basis") == P(10)
    assert _computed("flex: 1", "flex-grow", "flex-shrink", "flex-basis") == (
        1,
        1.0,
        0.0,
    )


@pytest.mark.parametrize(
    ("name", "text", "expected"),
    [
        # The ambiguous auto: a lone auto, or an auto with a width but no
        # explicit style or color, sets both outline-style and
        # outline-color (CSS UI 4 section 3.1).
        (
            "outline",
            "auto",
            {
                "outline-width": "medium",
                "outline-style": "auto",
                "outline-color": "auto",
            },
        ),
        (
            "outline",
            "2px auto",
            {
                "outline-width": L(2, "px"),
                "outline-style": "auto",
                "outline-color": "auto",
            },
        ),
        (
            "outline",
            "auto auto",
            {
                "outline-width": "medium",
                "outline-style": "auto",
                "outline-color": "auto",
            },
        ),
        # With an explicit style, the auto is the color.
        (
            "outline",
            "auto solid",
            {
                "outline-width": "medium",
                "outline-style": "solid",
                "outline-color": "auto",
            },
        ),
        (
            "outline",
            "solid red",
            {
                "outline-width": "medium",
                "outline-style": "solid",
                "outline-color": C(255, 0, 0),
            },
        ),
        (
            "outline",
            "2px",
            {
                "outline-width": L(2, "px"),
                "outline-style": "none",
                "outline-color": "auto",
            },
        ),
    ],
)
def test_outline_shorthand_expansion(name, text, expected):
    assert properties.parse_declaration(name, text) == expected


@pytest.mark.parametrize(
    "text",
    [
        # A third auto has no group left, and an auto with both an explicit
        # style and color does not either.
        "auto auto auto",
        "auto solid red",
        "solid red auto",
        # A fourth component never fits the || grammar.
        "1px solid red blue",
    ],
)
def test_outline_shorthand_rejects_too_many_components(text):
    assert properties.parse_declaration("outline", text) is None


FONT_INITIAL = {
    "font-style": "normal",
    "font-variant-caps": "normal",
    "font-weight": "normal",
    "font-width": "normal",
    "line-height": "normal",
    "font-variant-ligatures": "normal",
    "font-variant-position": "normal",
    "font-variant-numeric": "normal",
    "font-variant-east-asian": "normal",
    "font-variant-alternates": "normal",
    "font-variant-emoji": "normal",
    "font-feature-settings": "normal",
    "font-variation-settings": "normal",
    "font-kerning": "auto",
    "font-optical-sizing": "auto",
    "font-size-adjust": "none",
    "font-language-override": "normal",
}


def _font_expansion(overrides):
    result = dict(FONT_INITIAL)
    result["font-size"] = "medium"
    result["font-family"] = (values.GenericFamily("serif"),)
    result.update(overrides)
    return result


@pytest.mark.parametrize(
    ("text", "overrides"),
    [
        # The prefix groups in any order; omitted ones reset to initial.
        ("12px serif", {"font-size": L(12, "px")}),
        (
            "bold italic large Palatino, serif",
            {
                "font-style": "italic",
                "font-weight": "bold",
                "font-size": "large",
                "font-family": ("Palatino", values.GenericFamily("serif")),
            },
        ),
        (
            "normal small-caps 120%/120% fantasy",
            {
                "font-variant-caps": "small-caps",
                "font-size": P(120),
                "line-height": P(120),
                "font-family": (values.GenericFamily("fantasy"),),
            },
        ),
        (
            'condensed oblique 12pt "Helvetica Neue", serif',
            {
                "font-style": "oblique",
                "font-width": "condensed",
                "font-size": L(12, "pt"),
                "font-family": ("Helvetica Neue", values.GenericFamily("serif")),
            },
        ),
        (
            "753 12px sans-serif",
            {
                "font-weight": 753,
                "font-size": L(12, "px"),
                "font-family": (values.GenericFamily("sans-serif"),),
            },
        ),
        # normal fills the first unset prefix group, so a repeated normal
        # is accepted by the || grammar and covers style then variant.
        (
            "normal normal 12px serif",
            {"font-size": L(12, "px")},
        ),
        (
            "italic small-caps bold normal 12px serif",
            {
                "font-style": "italic",
                "font-variant-caps": "small-caps",
                "font-weight": "bold",
                "font-width": "normal",
                "font-size": L(12, "px"),
            },
        ),
        # A zero with no unit is the size, not a weight.
        ("0 serif", {"font-size": L(0, "px")}),
        # A system font keyword outside the initial position is a family
        # name (the spec's own "font: large menu" example).
        (
            "large menu",
            {"font-size": "large", "font-family": ("menu",)},
        ),
    ],
)
def test_font_shorthand_expansion(text, overrides):
    assert properties.parse_declaration("font", text) == _font_expansion(overrides)


def test_font_shorthand_system_keywords_expand_to_fixed_values():
    # No operating-system font model exists, so each of the six keywords
    # expands to the same fixed values, documented in properties.py.
    expected = {
        **FONT_INITIAL,
        "font-size": L(13, "px"),
        "font-family": (values.GenericFamily("system-ui"),),
    }
    for keyword in (
        "caption",
        "icon",
        "menu",
        "message-box",
        "small-caption",
        "status-bar",
    ):
        assert properties.parse_declaration("font", keyword) == expected


@pytest.mark.parametrize(
    "text",
    [
        # No size: the shorthand requires one.
        "serif",
        "bold serif",
        # A system keyword is a keyword only alone in the first position.
        "menu serif",
        "caption 12px serif",
        # Percentages are css3-forbidden for font-width in the shorthand.
        "50% 12px serif",
        # A width keyword twice, a weight twice.
        "condensed condensed 12px serif",
        "bold bold 12px serif",
        # Two sizes.
        "12px 14px serif",
        # The slash without a line height, or a bad one.
        "12px/ serif",
        "12px/red serif",
        # A font-style angle is not supported anywhere yet.
        "oblique 25deg 12px serif",
        # A size keyword as the prefix's fifth wheel.
        "normal large 12px serif",
    ],
)
def test_font_shorthand_invalid_forms(text):
    assert properties.parse_declaration("font", text) is None


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("none", (0.0, 0.0, "auto")),
        ("1", (1, 1.0, L(0, "px"))),
        ("0", (0, 1.0, L(0, "px"))),
        ("2.5", (2.5, 1.0, L(0, "px"))),
        ("auto", (1.0, 1.0, "auto")),
        ("30px", (1.0, 1.0, L(30, "px"))),
        ("content", (1.0, 1.0, "content")),
        ("0% ", (1.0, 1.0, P(0))),
        ("1 2", (1, 2, L(0, "px"))),
        ("1 auto", (1, 1.0, "auto")),
        ("auto 1", (1, 1.0, "auto")),
        ("1 2 30px", (1, 2, L(30, "px"))),
        ("30px 1 2", (1, 2, L(30, "px"))),
        # A unitless zero after two flex factors may be the basis.
        ("1 2 0", (1, 2, L(0, "px"))),
    ],
)
def test_flex_shorthand_expansion(text, expected):
    grow, shrink, basis = expected
    assert properties.parse_declaration("flex", text) == {
        "flex-grow": grow,
        "flex-shrink": shrink,
        "flex-basis": basis,
    }


@pytest.mark.parametrize(
    "text",
    [
        "1 2 3",  # a bare number is never the basis
        "1 -2",  # negative factors are invalid
        "-1",
        "1 2 3px 4",
        "none solid",
        "30px 1 2px",
        "1 auto auto",
    ],
)
def test_flex_shorthand_invalid_forms(text):
    assert properties.parse_declaration("flex", text) is None


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("wrap", {"flex-direction": "row", "flex-wrap": "wrap"}),
        ("column", {"flex-direction": "column", "flex-wrap": "nowrap"}),
        ("column wrap", {"flex-direction": "column", "flex-wrap": "wrap"}),
        ("wrap column", {"flex-direction": "column", "flex-wrap": "wrap"}),
    ],
)
def test_flex_flow_shorthand_expansion(text, expected):
    assert properties.parse_declaration("flex-flow", text) == expected


def test_flex_flow_shorthand_rejects_two_of_a_kind():
    assert properties.parse_declaration("flex-flow", "row column") is None
    assert properties.parse_declaration("flex-flow", "wrap wrap") is None
    assert properties.parse_declaration("flex-flow", "row") == {
        "flex-direction": "row",
        "flex-wrap": "nowrap",
    }


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("8px", {"row-gap": L(8, "px"), "column-gap": L(8, "px")}),
        (
            "1px 2em",
            {"row-gap": L(1, "px"), "column-gap": L(2, "em")},
        ),
        ("normal", {"row-gap": "normal", "column-gap": "normal"}),
    ],
)
def test_gap_shorthand_expansion(text, expected):
    assert properties.parse_declaration("gap", text) == expected


@pytest.mark.parametrize(
    ("name", "text", "expected"),
    [
        # place-content copies the first value, except that a baseline
        # defaults justify-content to start.
        (
            "place-content",
            "center",
            {"align-content": "center", "justify-content": "center"},
        ),
        (
            "place-content",
            "center start",
            {"align-content": "center", "justify-content": "start"},
        ),
        (
            "place-content",
            "first baseline",
            {"align-content": "baseline", "justify-content": "start"},
        ),
        (
            "place-content",
            "last baseline center",
            {"align-content": "last baseline", "justify-content": "center"},
        ),
        (
            "place-content",
            "space-between unsafe end",
            {"align-content": "space-between", "justify-content": "unsafe end"},
        ),
        (
            "place-items",
            "center",
            {"align-items": "center", "justify-items": "center"},
        ),
        (
            "place-items",
            "safe center legacy left",
            {"align-items": "safe center", "justify-items": "legacy left"},
        ),
        (
            "place-self",
            "auto",
            {"align-self": "auto", "justify-self": "auto"},
        ),
        (
            "place-self",
            "first baseline",
            {"align-self": "baseline", "justify-self": "baseline"},
        ),
        (
            "place-self",
            "baseline left",
            {"align-self": "baseline", "justify-self": "left"},
        ),
    ],
)
def test_place_shorthand_expansion(name, text, expected):
    assert properties.parse_declaration(name, text) == expected


def test_place_content_rejects_what_its_parts_reject():
    assert properties.parse_declaration("place-content", "baseline") == {
        "align-content": "baseline",
        "justify-content": "start",
    }
    # justify-content takes no baseline, so a plain copy is impossible.
    assert properties.parse_declaration("place-content", "baseline baseline") is None
    assert properties.parse_declaration("place-content", "center bogus") is None
    assert properties.parse_declaration("place-items", "legacy left") is None


# -- The stretch items: border-radius and the shadows -------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            "4em",
            {
                "border-top-left-radius": (L(4, "em"), L(4, "em")),
                "border-top-right-radius": (L(4, "em"), L(4, "em")),
                "border-bottom-right-radius": (L(4, "em"), L(4, "em")),
                "border-bottom-left-radius": (L(4, "em"), L(4, "em")),
            },
        ),
        (
            "1px 2px",
            {
                "border-top-left-radius": (L(1, "px"), L(1, "px")),
                "border-top-right-radius": (L(2, "px"), L(2, "px")),
                "border-bottom-right-radius": (L(1, "px"), L(1, "px")),
                "border-bottom-left-radius": (L(2, "px"), L(2, "px")),
            },
        ),
        (
            "1px 2px 3px",
            {
                "border-top-left-radius": (L(1, "px"), L(1, "px")),
                "border-top-right-radius": (L(2, "px"), L(2, "px")),
                "border-bottom-right-radius": (L(3, "px"), L(3, "px")),
                "border-bottom-left-radius": (L(2, "px"), L(2, "px")),
            },
        ),
        # The spec's own example: values before the slash are horizontal,
        # values after it vertical, each list expanded on its own.
        (
            "2em 1em 4em / 0.5em 3em",
            {
                "border-top-left-radius": (L(2, "em"), L(0.5, "em")),
                "border-top-right-radius": (L(1, "em"), L(3, "em")),
                "border-bottom-right-radius": (L(4, "em"), L(0.5, "em")),
                "border-bottom-left-radius": (L(1, "em"), L(3, "em")),
            },
        ),
        (
            "10% / 5%",
            {
                "border-top-left-radius": (P(10), P(5)),
                "border-top-right-radius": (P(10), P(5)),
                "border-bottom-right-radius": (P(10), P(5)),
                "border-bottom-left-radius": (P(10), P(5)),
            },
        ),
    ],
)
def test_border_radius_shorthand_expansion(text, expected):
    assert properties.parse_declaration("border-radius", text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "1px 2px 3px 4px 5px",
        "-1px",
        "1px / -1px",
        "1px / 1px / 1px",
        "/ 1px",
        "1px /",
    ],
)
def test_border_radius_shorthand_invalid_forms(text):
    assert properties.parse_declaration("border-radius", text) is None


def test_shadows_compute_to_lengths_and_resolved_colors():
    assert _computed(
        "box-shadow: 1px 2px 1em",
        "box-shadow",
    ) == ((1.0, 2.0, 16.0, 0.0, C(0, 0, 0), False),)
    assert _computed(
        "box-shadow: inset red 1px 2px 3px -4px, 0 0 5px",
        "box-shadow",
    ) == (
        (1.0, 2.0, 3.0, -4.0, C(255, 0, 0), True),
        (0.0, 0.0, 5.0, 0.0, C(0, 0, 0), False),
    )
    # text-shadow inherits; box-shadow does not.
    assert _computed("text-shadow: red 1px 2px", "text-shadow") == (
        (1.0, 2.0, 0.0, C(255, 0, 0)),
    )
    assert _computed("box-shadow: none", "box-shadow") == "none"


def test_border_radius_corners_compute():
    assert _computed("border-top-left-radius: 2em 10%", "border-top-left-radius") == (
        32.0,
        P(10),
    )
    assert _computed("border-radius: 4em", "border-bottom-right-radius") == (64.0, 64.0)


# -- Roadmap step 9b: images, gradients and the full background --------------------


@pytest.mark.parametrize(
    "text",
    [
        "url(a.png)",
        'url("a.png")',
        "none",
        "url(a.png), none, url(b.png)",
        "linear-gradient(red, blue)",
        "repeating-linear-gradient(to right, red, blue)",
        "linear-gradient(45deg, red 10%, blue)",
        "linear-gradient(0, red, blue)",
        "linear-gradient(to top left, red, blue)",
        "linear-gradient(in srgb, red, blue)",
        "linear-gradient(in oklch longer hue, red, blue)",
        "linear-gradient(to right in hsl, red, blue)",
        "radial-gradient(red, blue)",
        "radial-gradient(circle, red, blue)",
        "radial-gradient(ellipse closest-side, red, blue)",
        "radial-gradient(farthest-corner at left top, red, blue)",
        "radial-gradient(circle 10px at center, red, blue)",
        "radial-gradient(circle calc(10px + 1em), red, blue)",
        "radial-gradient(10px 20px, red, blue)",
        "radial-gradient(ellipse 10% 20%, red, blue)",
        "repeating-radial-gradient(ellipse 50% 25%, red, blue)",
        "conic-gradient(red, blue)",
        "conic-gradient(from 45deg, red, blue)",
        "conic-gradient(from 0.25turn at right 10px bottom 2em, red, blue)",
        "conic-gradient(at center, red, blue)",
        "conic-gradient(red 10%, blue 20%)",
        "repeating-conic-gradient(red 0deg 30deg, blue 30deg 60deg)",
        "linear-gradient(red 10% 20%, 30%, blue)",
        "linear-gradient(red, 50%, blue)",
        "linear-gradient(red -10%, blue 110%)",
        "linear-gradient(red, blue 10%)",
        "linear-gradient(currentcolor, transparent)",
    ],
)
def test_valid_background_images(text):
    assert properties.parse_declaration("background-image", text) is not None


@pytest.mark.parametrize(
    "text",
    [
        "linear-gradient()",
        "linear-gradient(red, blue, )",
        "linear-gradient(, red, blue)",
        "linear-gradient(50%, red, blue)",
        "linear-gradient(red, 10%, 20%, blue)",
        "linear-gradient(10%, red, blue)",
        "linear-gradient(to left right, red, blue)",
        "linear-gradient(to, red, blue)",
        "linear-gradient(45deg to right, red, blue)",
        "linear-gradient(in, red, blue)",
        "linear-gradient(in bogus, red, blue)",
        "linear-gradient(in srgb longer hue, red, blue)",
        "linear-gradient(in srgb, red, 10%, 20%, blue)",
        "linear-gradient(red 0% 10% 20%, blue)",
        "linear-gradient(red 10px 10deg, blue)",
        "radial-gradient(circle 10px 20px, red, blue)",
        "radial-gradient(circle 50%, red, blue)",
        "radial-gradient(circle calc(10%), red, blue)",
        "radial-gradient(calc(10%), red, blue)",
        "radial-gradient(ellipse 10px, red, blue)",
        "radial-gradient(ellipse 10%, red, blue)",
        "radial-gradient(circle -10px, red, blue)",
        "radial-gradient(ellipse 10px -20px, red, blue)",
        "radial-gradient(10%, red, blue)",
        "radial-gradient(circle circle, red, blue)",
        "radial-gradient(at center cover, red, blue)",
        "radial-gradient(at center circle, red, blue)",
        "conic-gradient(at center from 45deg, red, blue)",
        "conic-gradient(from, red, blue)",
        "conic-gradient(from 10px, red, blue)",
        "repeating-conic-gradient(red 10px, blue)",
        "url(a.png), ",
        "url(a.png), 10px",
        "cross-fade(url(a.png), url(b.png), 50%)",
        "linear-gradient(red, color(--foo 1 0 0))",
        "-webkit-linear-gradient(red, blue)",
    ],
)
def test_invalid_background_images(text):
    assert properties.parse_declaration("background-image", text) is None


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("left", values.Position("left", "center")),
        ("top", values.Position("center", "top")),
        ("center", values.Position("center", "center")),
        ("10px", values.Position(L(10, "px"), "center")),
        ("10px 20px", values.Position(L(10, "px"), L(20, "px"))),
        ("top left", values.Position("left", "top")),
        ("left 10px", values.Position("left", L(10, "px"))),
        (
            "right 10px bottom 2em",
            values.Position(("right", L(10, "px")), ("bottom", L(2, "em"))),
        ),
        (
            "left 10px top",
            values.Position(("left", L(10, "px")), "top"),
        ),
        (
            "center top 10px",
            values.Position("center", ("top", L(10, "px"))),
        ),
        (
            "right 10% bottom 20%",
            values.Position(("right", P(10)), ("bottom", P(20))),
        ),
    ],
)
def test_background_position_forms(text, expected):
    assert properties.parse_declaration("background-position", text) == {
        "background-position-x": (expected.x,),
        "background-position-y": (expected.y,),
    }


@pytest.mark.parametrize(
    "text",
    [
        "left right",
        "top bottom",
        "50% left",
        "left 10px 20px",
        "left top 10px 20px",
        "10px 20px 30px",
        "left 10px right 20px",
        "center 10px top 20px",
        "top 10px top 20px",
        "left / cover",
        # Two values put the horizontal one first, as ``10px left`` shows.
        "top 10px",
        "bottom 10%",
        "10px left",
    ],
)
def test_invalid_background_positions(text):
    assert properties.parse_declaration("background-position", text) is None


@pytest.mark.parametrize(
    "text",
    [
        "object-position: left top 10px",
        "object-position: left 10px top",
        "object-position: center top 10px",
        "background-image: radial-gradient(at left top 10px, red, blue)",
        "background-image: conic-gradient(at left 10px top, red, blue)",
    ],
)
def test_the_three_value_position_is_for_backgrounds_only(text):
    # Values 4 section 8.3 disallows it generically; ``<bg-position>``
    # (the longhand and the shorthand) keeps it.
    name, _, value = text.partition(": ")
    assert properties.parse_declaration(name, value) is None


def test_four_value_positions_work_outside_backgrounds():
    assert properties.parse_declaration("object-position", "right 10px bottom 5px") == {
        "object-position": values.Position(
            ("right", L(10, "px")), ("bottom", L(5, "px"))
        )
    }
    background = properties.parse_declaration("background", "left top 10px / 5px")
    assert background["background-position-x"] == ("left",)
    assert background["background-position-y"] == (("top", L(10, "px")),)


@pytest.mark.parametrize(
    ("text", "valid"),
    [
        ("radial-gradient(in srgb circle at left, red, blue)", True),
        ("radial-gradient(circle at left in srgb, red, blue)", True),
        ("radial-gradient(circle in srgb at left, red, blue)", False),
        ("radial-gradient(circle in srgb 10px, red, blue)", False),
        ("conic-gradient(in srgb from 10deg at left, red, blue)", True),
        ("conic-gradient(from 10deg at left in srgb, red, blue)", True),
        ("conic-gradient(from 10deg in srgb at left, red, blue)", False),
    ],
)
def test_the_interpolation_method_sits_outside_the_prelude_group(text, valid):
    result = properties.parse_declaration("background-image", text)
    assert (result is not None) is valid


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("background-image", "linear-gradient(red, blue"),
        ("background-image", "conic-gradient(from 1turn, red, blue"),
        ("width", "calc(1px + 2px"),
        ("width", "calc((1px + 2px"),
        ("width", "min(1px, calc(2px"),
    ],
)
def test_functions_cut_off_at_the_end_of_input_are_closed(name, text):
    # CSS Syntax closes them, as browsers do; rejecting them broke the
    # serializer's one-pass fixed point, which writes them closed.
    assert properties.parse_declaration(name, text) is not None


@pytest.mark.parametrize(
    ("text", "origin", "clip"),
    [
        ("text", "border-box", "text"),
        ("url(x.png) text", "border-box", "text"),
        ("padding-box text", "padding-box", "text"),
        ("text content-box", "content-box", "text"),
    ],
)
def test_the_background_shorthand_takes_a_clip_only_value(text, origin, clip):
    # Backgrounds 4 section 2.12: a value only background-clip takes sets
    # the clip, and the origin to border-box unless a visual box sets it.
    result = properties.parse_declaration("background", text)
    assert result["background-origin"] == (origin,)
    assert result["background-clip"] == (clip,)


@pytest.mark.parametrize(
    "text", ["text text", "padding-box content-box text", "text border-box padding-box"]
)
def test_invalid_clip_only_backgrounds(text):
    assert properties.parse_declaration("background", text) is None


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("auto", (("auto", "auto"),)),
        ("10px", ((L(10, "px"), "auto"),)),
        ("10px 20%", ((L(10, "px"), P(20)),)),
        ("auto 50%", (("auto", P(50)),)),
        ("cover", ("cover",)),
        ("contain, cover", ("contain", "cover")),
    ],
)
def test_background_size_forms(text, expected):
    assert properties.parse_declaration("background-size", text) == {
        "background-size": expected
    }


@pytest.mark.parametrize(
    "text",
    ["10px 20px 30px", "-1px", "-10%", "cover auto", "cover contain", "10"],
)
def test_invalid_background_sizes(text):
    assert properties.parse_declaration("background-size", text) is None


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("repeat", (("repeat", "repeat"),)),
        ("repeat-x", (("repeat", "no-repeat"),)),
        ("repeat-y", (("no-repeat", "repeat"),)),
        ("space round", (("space", "round"),)),
        (
            "no-repeat, space round",
            (("no-repeat", "no-repeat"), ("space", "round")),
        ),
    ],
)
def test_background_repeat_forms(text, expected):
    assert properties.parse_declaration("background-repeat", text) == {
        "background-repeat": expected
    }


@pytest.mark.parametrize(
    "text", ["repeat repeat repeat", "repeat-x repeat-y", "round-x", "10px"]
)
def test_invalid_background_repeats(text):
    assert properties.parse_declaration("background-repeat", text) is None


@pytest.mark.parametrize(
    ("name", "text", "expected"),
    [
        ("background-attachment", "fixed", ("fixed",)),
        ("background-attachment", "fixed, local", ("fixed", "local")),
        ("background-origin", "content-box", ("content-box",)),
        (
            "background-origin",
            "border-box, padding-box",
            ("border-box", "padding-box"),
        ),
        ("background-clip", "text", ("text",)),
        ("background-clip", "border-box, text", ("border-box", "text")),
        ("object-fit", "cover", "cover"),
        ("object-fit", "scale-down", "scale-down"),
        (
            "list-style-image",
            "linear-gradient(red, blue)",
            None,
        ),
    ],
)
def test_more_background_longhands(name, text, expected):
    parsed = properties.parse_declaration(name, text)
    assert parsed is not None
    if expected is not None:
        assert parsed[name] == expected


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("background-attachment", "scroll fixed"),
        ("background-attachment", "auto"),
        ("background-origin", "text"),
        ("background-clip", "border-area"),
        ("background-clip", "text border-area"),
        ("object-fit", "auto"),
        ("object-position", "left right"),
        ("list-style-image", "10px"),
        ("background-image", "none none"),
    ],
)
def test_more_invalid_background_longhands(name, text):
    assert properties.parse_declaration(name, text) is None


def test_background_shorthand_layers_and_defaults():
    parsed = properties.parse_declaration(
        "background",
        "url(a.png) no-repeat center / cover fixed content-box padding-box,"
        " linear-gradient(red, blue) right 10px bottom 2em",
    )
    assert parsed["background-image"] == (
        values.URL("a.png"),
        parsed["background-image"][1],
    )
    assert parsed["background-position-x"] == ("center", ("right", L(10, "px")))
    assert parsed["background-position-y"] == ("center", ("bottom", L(2, "em")))
    assert parsed["background-size"] == ("cover", ("auto", "auto"))
    assert parsed["background-repeat"] == (
        ("no-repeat", "no-repeat"),
        ("repeat", "repeat"),
    )
    assert parsed["background-attachment"] == ("fixed", "scroll")
    assert parsed["background-origin"] == ("content-box", "padding-box")
    assert parsed["background-clip"] == ("padding-box", "border-box")
    assert parsed["background-color"] == C(0, 0, 0, 0)

    # A color only in the last layer.
    parsed = properties.parse_declaration("background", "url(a), red")
    assert parsed["background-image"] == (values.URL("a"), "none")
    assert parsed["background-color"] == C(255, 0, 0)

    # One visual box sets both origin and clip.
    parsed = properties.parse_declaration("background", "content-box")
    assert parsed["background-origin"] == ("content-box",)
    assert parsed["background-clip"] == ("content-box",)


@pytest.mark.parametrize(
    "text",
    [
        ", red",
        "red,",
        "red, blue",
        "url(a), red, url(b)",
        "url(a) url(b)",
        "center / cover / contain",
        "center /",
        "url(a) unknown",
        "repeat-x repeat-y",
        "border-box content-box padding-box",
    ],
)
def test_invalid_background_shorthands(text):
    assert properties.parse_declaration("background", text) is None


@pytest.mark.parametrize(
    ("text", "type_", "image"),
    [
        ("none", "none", "none"),
        ("none disc", "disc", "none"),
        ("none url(a.png)", "none", values.URL("a.png")),
        ("square", "square", "none"),
        ("square url(a.png)", "square", values.URL("a.png")),
        ("url(a.png)", "disc", values.URL("a.png")),
    ],
)
def test_list_style_none_rule(text, type_, image):
    parsed = properties.parse_declaration("list-style", text)
    assert parsed["list-style-type"] == type_
    assert parsed["list-style-image"] == image


def test_list_style_none_with_both_set_is_invalid():
    assert properties.parse_declaration("list-style", "none disc url(a.png)") is None


def test_list_style_image_inherits():
    parent = ComputeElement()
    parent.style = "list-style-image: linear-gradient(red, blue)"
    child = ComputeElement()
    child.parent_element = parent
    resolver = css.StyleResolver(user_agent=())
    style = resolver.computed_style(parent)
    child_style = resolver.computed_style(child)
    assert child_style["list-style-image"] == style["list-style-image"]
    assert isinstance(child_style["list-style-image"], values.LinearGradient)


# -- Roadmap step 9d: transforms and the common missing properties -----------------


@pytest.mark.parametrize(
    "text",
    [
        "matrix(1,0,0,1,0,0)",
        "matrix3d(1,0,0,0,0,1,0,0,0,0,1,0,0,0,0,1)",
        "translate(10px)",
        "translate(10px, 20%)",
        "translateX(1em)",
        "translateY(2vw)",
        "translate3d(1px, 2%, 3px)",
        "translateZ(4px)",
        "scale(2)",
        "scale(2, 50%)",
        "scaleX(2)",
        "scaleY(50%)",
        "scale3d(1, 2, 3)",
        "scaleZ(2)",
        "rotate(30deg)",
        "rotate(0)",
        "rotate3d(1, 2, 3, 30deg)",
        "rotateX(30deg)",
        "rotateY(30deg)",
        "rotateZ(30deg)",
        "skew(10deg)",
        "skew(10deg, 20deg)",
        "skewX(10deg)",
        "skewY(10deg)",
        "perspective(10px)",
        "perspective(none)",
        "translateX(calc(1px + 2px))",
        "rotate(calc(10deg + 5deg))",
        "scale(calc(1 + 1))",
        "perspective(calc(10px * 2))",
    ],
)
def test_every_transform_function_parses(text):
    parsed = properties.parse_declaration("transform", text)
    assert parsed is not None
    (function,) = parsed["transform"]
    assert function.name in text.lower()


def test_transform_function_names_are_ascii_case_insensitive():
    parsed = properties.parse_declaration("transform", "TRANSLATEX(1PX) RotateX(2DEG)")
    assert [function.name for function in parsed["transform"]] == [
        "translatex",
        "rotatex",
    ]


def test_transform_origin_computes_its_position_and_z():
    parent = ComputeElement()
    parent.style = "transform-origin: right 10px 5px"
    style = css.StyleResolver(user_agent=()).computed_style(parent)
    position, z = style["transform-origin"]
    assert position == values.Position(values.Percentage(100.0), 10.0)
    assert z == 5.0


def test_translate_scale_and_rotate_compute():
    parent = ComputeElement()
    parent.style = "translate: 10% 2em 5px; scale: 50% 2; rotate: 0 0 2 0.5turn"
    style = css.StyleResolver(user_agent=()).computed_style(parent)
    assert style["translate"] == (P(10), 32.0, 5.0)
    assert style["scale"] == (0.5, 2.0, 1.0)
    assert style["rotate"] == ((0.0, 0.0, 1.0), 180.0)


def test_tab_size_keeps_numbers_and_lengths_apart():
    parent = ComputeElement()
    parent.style = "tab-size: 3"
    style = css.StyleResolver(user_agent=()).computed_style(parent)
    assert style["tab-size"] == values.Number(3.0)
    parent.style = "tab-size: 2em"
    style = css.StyleResolver(user_agent=()).computed_style(parent)
    assert style["tab-size"] == 32.0


def test_text_overflow_fade_lengths_compute():
    parent = ComputeElement()
    parent.style = "text-overflow: fade(2em) ellipsis"
    style = css.StyleResolver(user_agent=()).computed_style(parent)
    assert style["text-overflow"] == (("fade", 32.0), "ellipsis")


def test_new_computed_values_are_hashable_and_compare_by_value():
    style_text = (
        "transform: translateX(2em) rotate(30deg);"
        " transform-origin: left top 5px; translate: 10% 2em;"
        " rotate: 0 0 1 45deg; scale: 50% 2; aspect-ratio: auto 16/9;"
        " text-overflow: fade(2em) ellipsis; caret-color: red auto;"
        " tab-size: 3; will-change: transform, opacity"
    )
    first = ComputeElement()
    first.style = style_text
    second = ComputeElement()
    second.style = style_text
    resolver = css.StyleResolver(user_agent=())
    one = resolver.computed_style(first)
    other = resolver.computed_style(second)
    for name in (
        "transform",
        "transform-origin",
        "translate",
        "rotate",
        "scale",
        "aspect-ratio",
        "text-overflow",
        "caret-color",
        "tab-size",
        "will-change",
    ):
        assert one[name] == other[name]
        hash(one[name])


def test_new_inherited_properties_inherit():
    parent = ComputeElement()
    parent.style = (
        "word-break: break-all; overflow-wrap: anywhere; hyphens: auto;"
        " tab-size: 2em; direction: rtl; writing-mode: vertical-rl;"
        " empty-cells: hide; caret-color: red auto; accent-color: blue"
    )
    child = ComputeElement()
    child.parent_element = parent
    resolver = css.StyleResolver(user_agent=())
    parent_style = resolver.computed_style(parent)
    child_style = resolver.computed_style(child)
    for name in (
        "word-break",
        "overflow-wrap",
        "hyphens",
        "tab-size",
        "direction",
        "writing-mode",
        "empty-cells",
        "caret-color",
        "accent-color",
    ):
        assert child_style[name] == parent_style[name]
    # Not inherited, as the specs say.
    assert child_style["unicode-bidi"] == "normal"
    assert child_style["appearance"] == "none"


def test_conic_angle_percentage_math_resolves_to_degrees():
    parent = ComputeElement()
    parent.style = (
        "background-image:"
        " conic-gradient(from calc(25% + 10deg), red calc(50% + 10deg),"
        " blue calc(50%))"
    )
    style = css.StyleResolver(user_agent=()).computed_style(parent)
    (gradient,) = style["background-image"]
    assert gradient.angle == 100.0
    assert gradient.stops[0].positions == (190.0,)
    # A purely percentage stop keeps the Percentage form of step 9b.
    assert gradient.stops[1].positions == (P(50),)
    text = css.serialize.serialize_computed(
        "background-image", style["background-image"]
    )
    assert text == (
        "conic-gradient(from 100deg, rgb(255, 0, 0) 190deg, rgb(0, 0, 255) 50%)"
    )


# -- Roadmap step 9e: transitions, animations and @keyframes --------------------

T = values.Time
E = values

TRANSITION_ANIMATION_VALID = [
    ("transition-property", "all", ("all",)),
    ("transition-property", "none", ("none",)),
    ("transition-property", "opacity, transform, --x", ("opacity", "transform", "--x")),
    ("transition-duration", "0s", (T(0.0, "s"),)),
    ("transition-duration", "1s, 200ms", (T(1.0, "s"), T(200.0, "ms"))),
    (
        "transition-timing-function",
        "ease, cubic-bezier(0.1, 0.2, 0.8, 0.9), steps(2, jump-none), linear(0, 0.5 25% 75%, 1)",
        (
            "ease",
            E.CubicBezier(0.1, 0.2, 0.8, 0.9),
            E.Steps(2, "jump-none"),
            E.LinearEasing(((0.0, None), (0.5, 25.0), (0.5, 75.0), (1.0, None))),
        ),
    ),
    ("transition-delay", "-1s, 0s", (T(-1.0, "s"), T(0.0, "s"))),
    ("transition-behavior", "normal, allow-discrete", ("normal", "allow-discrete")),
    ("animation-name", "none", (None,)),
    ("animation-name", "slide, 'my name', none", ("slide", "my name", None)),
    ("animation-duration", "auto, 2s", ("auto", T(2.0, "s"))),
    ("animation-timing-function", "ease, step-end", ("ease", E.Steps(1, "end"))),
    ("animation-delay", "1s, -2s", (T(1.0, "s"), T(-2.0, "s"))),
    ("animation-iteration-count", "infinite, 2, 1.5", ("infinite", 2, 1.5)),
    (
        "animation-direction",
        "normal, alternate-reverse",
        ("normal", "alternate-reverse"),
    ),
    ("animation-fill-mode", "none, both", ("none", "both")),
    ("animation-play-state", "running, paused", ("running", "paused")),
    ("animation-composition", "replace, add", ("replace", "add")),
]


@pytest.mark.parametrize(("name", "text", "expected"), TRANSITION_ANIMATION_VALID)
def test_transition_animation_longhands(name, text, expected):
    assert properties.parse_declaration(name, text) == {name: expected}


TRANSITION_ANIMATION_INVALID = [
    ("transition-property", "none, opacity"),
    ("transition-property", "opacity, inherit"),
    ("transition-property", "default"),
    ("transition-duration", "0"),
    ("transition-duration", "-1s"),
    ("transition-duration", "1s 2s"),
    ("transition-timing-function", "ease linear"),
    ("transition-timing-function", "steps(0)"),
    ("transition-behavior", "auto"),
    ("animation-name", "default"),
    ("animation-name", "''"),
    ("animation-name", "none, default"),
    ("animation-duration", "0"),
    ("animation-duration", "-1s"),
    ("animation-timing-function", "bogus"),
    ("animation-iteration-count", "-1"),
    ("animation-iteration-count", "infinite 2"),
    ("animation-direction", "up"),
    ("animation-fill-mode", "auto"),
    ("animation-play-state", "stopped"),
    ("animation-composition", "multiply"),
]


@pytest.mark.parametrize(("name", "text"), TRANSITION_ANIMATION_INVALID)
def test_transition_animation_invalid_longhands(name, text):
    assert properties.parse_declaration(name, text) is None


def test_animation_name_idents_are_case_sensitive_and_keep_their_case():
    parsed = properties.parse_declaration("animation-name", "Slide, slide")
    assert parsed["animation-name"] == ("Slide", "slide")


def test_animation_duration_auto_is_the_level_2_initial():
    assert properties.LONGHANDS["animation-duration"].initial == ("auto",)


def test_transition_shorthand_expands_every_item():
    parsed = properties.parse_declaration(
        "transition", "opacity 1s ease 0.5s allow-discrete, transform 2s linear"
    )
    assert parsed == {
        "transition-property": ("opacity", "transform"),
        "transition-duration": (T(1.0, "s"), T(2.0, "s")),
        "transition-timing-function": ("ease", "linear"),
        "transition-delay": (T(0.5, "s"), T(0.0, "s")),
        "transition-behavior": ("allow-discrete", "normal"),
    }


@pytest.mark.parametrize(
    ("text", "prop", "duration", "timing", "delay", "behavior"),
    [
        ("opacity 1s", "opacity", T(1.0, "s"), "ease", T(0.0, "s"), "normal"),
        # The first time is the duration, the second the delay.
        ("opacity 1s 2s", "opacity", T(1.0, "s"), "ease", T(2.0, "s"), "normal"),
        # An easing keyword is the timing function while it is unset.
        ("ease 1s", "all", T(1.0, "s"), "ease", T(0.0, "s"), "normal"),
        ("linear 1s", "all", T(1.0, "s"), "linear", T(0.0, "s"), "normal"),
        # ``none`` is valid in a one-item list, with other values after it.
        ("none 1s", "none", T(1.0, "s"), "ease", T(0.0, "s"), "normal"),
    ],
)
def test_transition_shorthand_ambiguity(text, prop, duration, timing, delay, behavior):
    parsed = properties.parse_declaration("transition", text)
    assert parsed["transition-property"] == (prop,)
    assert parsed["transition-duration"] == (duration,)
    assert parsed["transition-timing-function"] == (timing,)
    assert parsed["transition-delay"] == (delay,)
    assert parsed["transition-behavior"] == (behavior,)


@pytest.mark.parametrize(
    "text",
    [
        "none, opacity 1s",
        "none 1s, opacity 1s",
        "opacity 1s 2s 3s",
        "opacity 1s ease ease",
        "opacity 1s ease linear 1s",
        "none none",
        # Both negative: neither can be the duration.
        "-1s -2s",
    ],
)
def test_invalid_transition_shorthands(text):
    assert properties.parse_declaration("transition", text) is None


def test_animation_shorthand_resets_every_tracked_longhand():
    parsed = properties.parse_declaration(
        "animation", "slide 3s linear 1s 2 alternate both paused"
    )
    assert parsed == {
        "animation-name": ("slide",),
        "animation-duration": (T(3.0, "s"),),
        "animation-timing-function": ("linear",),
        "animation-delay": (T(1.0, "s"),),
        "animation-iteration-count": (2,),
        "animation-direction": ("alternate",),
        "animation-fill-mode": ("both",),
        "animation-play-state": ("paused",),
        "animation-composition": ("replace",),
    }


@pytest.mark.parametrize(
    ("text", "name", "fill", "timing", "iteration"),
    [
        ("3s none backwards", "backwards", "none", "ease", 1),
        ("ease infinite", None, "none", "ease", "infinite"),
        ("slide 2s", "slide", "none", "ease", 1),
        ("none", None, "none", "ease", 1),
        ("normal normal", "normal", "none", "ease", 1),
        ("both both", "both", "both", "ease", 1),
    ],
)
def test_animation_shorthand_ambiguity(text, name, fill, timing, iteration):
    parsed = properties.parse_declaration("animation", text)
    assert parsed["animation-name"] == (name,)
    assert parsed["animation-fill-mode"] == (fill,)
    assert parsed["animation-timing-function"] == (timing,)
    assert parsed["animation-iteration-count"] == (iteration,)


@pytest.mark.parametrize(
    "text",
    [
        "slide 1s 2s 3s",
        "slide 1s ease ease",
        "slide 1s -1",
        "slide 1s inherit",
        '1s ""',
    ],
)
def test_invalid_animation_shorthands(text):
    assert properties.parse_declaration("animation", text) is None


@pytest.mark.parametrize(
    ("alias", "canonical"),
    [
        ("-webkit-transition", "transition"),
        ("-webkit-transition-property", "transition-property"),
        ("-webkit-transition-duration", "transition-duration"),
        ("-webkit-transition-timing-function", "transition-timing-function"),
        ("-webkit-transition-delay", "transition-delay"),
        ("-webkit-animation", "animation"),
        ("-webkit-animation-name", "animation-name"),
        ("-webkit-animation-duration", "animation-duration"),
        ("-webkit-animation-timing-function", "animation-timing-function"),
        ("-webkit-animation-delay", "animation-delay"),
        ("-webkit-animation-iteration-count", "animation-iteration-count"),
        ("-webkit-animation-direction", "animation-direction"),
        ("-webkit-animation-fill-mode", "animation-fill-mode"),
        ("-webkit-animation-play-state", "animation-play-state"),
    ],
)
def test_webkit_transition_animation_aliases(alias, canonical):
    value = {
        "transition": "opacity 1s",
        "transition-property": "opacity",
        "transition-duration": "1s",
        "transition-timing-function": "ease",
        "transition-delay": "1s",
        "animation": "none",
        "animation-name": "none",
        "animation-duration": "1s",
        "animation-timing-function": "ease",
        "animation-delay": "1s",
        "animation-iteration-count": "1",
        "animation-direction": "normal",
        "animation-fill-mode": "none",
        "animation-play-state": "running",
    }[canonical]
    parsed = properties.parse_declaration(alias, value)
    assert parsed is not None
    if canonical in properties.SHORTHANDS:
        assert set(parsed) == set(properties.SHORTHANDS[canonical].longhands)
    else:
        assert set(parsed) == {canonical}


@pytest.mark.parametrize(
    ("name", "text", "duration", "delay"),
    [
        # The duration is <time [0,inf]>, so a negative time is the delay.
        ("transition", "-1s", "0s", "-1s"),
        ("transition", "-1s 2s", "2s", "-1s"),
        ("transition", "opacity 1s -1s", "1s", "-1s"),
        ("animation", "-1s", "auto", "-1s"),
        ("animation", "slide -1s 2s", "2s", "-1s"),
        # A math function fits the duration's range by clamping.
        ("transition", "calc(-1s)", "calc(-1s)", "0s"),
        ("animation", "calc(-1s) 1s", "calc(-1s)", "1s"),
    ],
)
def test_shorthand_negative_times_are_delays(name, text, duration, delay):
    parsed = properties.parse_declaration(name, text)
    duration_name, delay_name = f"{name}-duration", f"{name}-delay"
    expected_duration = properties.parse_declaration(duration_name, duration)
    expected_delay = properties.parse_declaration(delay_name, delay)
    assert parsed[duration_name] == expected_duration[duration_name]
    assert parsed[delay_name] == expected_delay[delay_name]


def test_animation_shorthand_auto_duration_takes_the_first_time_as_the_delay():
    parsed = properties.parse_declaration("animation", "auto 1s")
    assert parsed["animation-duration"] == ("auto",)
    assert parsed["animation-delay"] == (T(1.0, "s"),)
    assert properties.parse_declaration("animation", "auto 1s 2s") is None


# -- Roadmap step 9f: grid layout --------------------------------------------------


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("grid-template-columns", "none"),
        ("grid-template-columns", "1fr 2fr"),
        ("grid-template-columns", "100px 50% auto min-content max-content"),
        ("grid-template-columns", "[a b] 1fr [c] 2fr [d]"),
        ("grid-template-columns", "[] 10px []"),
        ("grid-template-columns", "minmax(100px, 1fr) fit-content(50%)"),
        ("grid-template-columns", "minmax(min-content, max-content)"),
        ("grid-template-columns", "calc(1fr + 2fr) calc(10px + 5%)"),
        ("grid-template-columns", "repeat(3, [a] 1fr [b])"),
        ("grid-template-columns", "repeat(calc(1 + 2), 50px)"),
        ("grid-template-columns", "repeat(auto-fill, 100px) 50px"),
        ("grid-template-columns", "repeat(auto-fit, minmax(100px, 1fr))"),
        (
            "grid-template-columns",
            "repeat(auto-fill, minmax(auto, 100px)) repeat(2, 50px)",
        ),
        ("grid-template-columns", "subgrid"),
        ("grid-template-columns", "subgrid [] [a] [b c]"),
        ("grid-template-columns", "subgrid repeat(2, [a] [b]) repeat(auto-fill, [c])"),
        ("grid-template-rows", "0 0px 0fr"),
        ("grid-template-areas", "none"),
        ("grid-template-areas", '"head head" "nav main" "foot ...."'),
        ("grid-template-areas", '"1st 2nd"'),
        ("grid-auto-columns", "auto"),
        ("grid-auto-columns", "100px 1fr minmax(10px, auto) fit-content(20px)"),
        ("grid-auto-rows", "min-content max-content"),
        ("grid-auto-flow", "row"),
        ("grid-auto-flow", "column"),
        ("grid-auto-flow", "dense"),
        ("grid-auto-flow", "row dense"),
        ("grid-auto-flow", "dense row"),
        ("grid-auto-flow", "column dense"),
        ("grid-auto-flow", "dense column"),
        ("grid-row-start", "auto"),
        ("grid-row-start", "header"),
        ("grid-row-start", "1"),
        ("grid-row-start", "-2"),
        ("grid-row-start", "2 header"),
        ("grid-row-start", "header -1"),
        ("grid-row-start", "span 2"),
        ("grid-row-start", "2 span"),
        ("grid-row-start", "span header"),
        ("grid-row-start", "header span"),
        ("grid-row-start", "span 2 header"),
        ("grid-row-start", "span header 2"),
        ("grid-row-start", "2 header span"),
        ("grid-row-start", "header 2 span"),
        ("grid-row-start", "calc(1 + 1)"),
        ("grid-row-start", "span calc(1 + 1) header"),
    ],
)
def test_grid_longhands_valid(name, value):
    parsed = properties.parse_declaration(name, value)
    assert parsed is not None
    assert name in parsed


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("grid-template-columns", ""),
        ("grid-template-columns", "[a]"),
        ("grid-template-columns", "[a] [b] 1fr"),
        ("grid-template-columns", "[span] 1fr"),
        ("grid-template-columns", "[auto] 1fr"),
        ("grid-template-columns", "[inherit] 1fr"),
        ("grid-template-columns", "-10px"),
        ("grid-template-columns", "-1fr"),
        ("grid-template-columns", "calc(1fr + 10px)"),
        ("grid-template-columns", "calc(1fr + 10%)"),
        ("grid-template-columns", "minmax(1fr, 100px)"),
        ("grid-template-columns", "minmax(10px)"),
        ("grid-template-columns", "fit-content(1fr)"),
        ("grid-template-columns", "fit-content(auto)"),
        ("grid-template-columns", "repeat(0, 1fr)"),
        ("grid-template-columns", "repeat(-1, 1fr)"),
        ("grid-template-columns", "repeat(1.5, 1fr)"),
        ("grid-template-columns", "repeat(2, repeat(2, 1fr))"),
        ("grid-template-columns", "repeat(auto-fill, 1fr)"),
        ("grid-template-columns", "repeat(auto-fill, auto)"),
        ("grid-template-columns", "repeat(auto-fill, minmax(auto, 1fr))"),
        ("grid-template-columns", "repeat(auto-fill, 10px) 1fr"),
        ("grid-template-columns", "repeat(auto-fill, 10px) repeat(2, 1fr)"),
        ("grid-template-columns", "repeat(auto-fill, 10px) repeat(auto-fit, 10px)"),
        ("grid-template-columns", "subgrid 1fr"),
        ("grid-template-columns", "subgrid repeat(auto-fit, [a])"),
        (
            "grid-template-columns",
            "subgrid repeat(auto-fill, [a]) repeat(auto-fill, [b])",
        ),
        ("grid-template-areas", '""'),
        ("grid-template-areas", '"   "'),
        ("grid-template-areas", '"a" "a b"'),
        ("grid-template-areas", '"a a" "a ."'),
        ("grid-template-areas", '"a . a"'),
        ("grid-template-areas", '"a b" "b a"'),
        ("grid-template-areas", '"a+b"'),
        ("grid-auto-columns", "none"),
        ("grid-auto-columns", "[a] 1fr"),
        ("grid-auto-columns", "repeat(2, 1fr)"),
        ("grid-auto-flow", "row column"),
        ("grid-auto-flow", "row row"),
        ("grid-auto-flow", "dense dense"),
        ("grid-row-start", "0"),
        ("grid-row-start", "1.5"),
        ("grid-row-start", "span"),
        ("grid-row-start", "span 0"),
        ("grid-row-start", "span -1"),
        ("grid-row-start", "span auto"),
        ("grid-row-start", "span span"),
        ("grid-row-start", "2 span a"),
        ("grid-row-start", "a span 2"),
        ("grid-row-start", "span 1 2"),
        ("grid-row-start", "span a b"),
    ],
)
def test_grid_longhands_invalid(name, value):
    assert properties.parse_declaration(name, value) is None


def test_grid_line_span_one_normalization():
    assert properties.parse_declaration("grid-row-start", "span 1 foo") == (
        properties.parse_declaration("grid-row-start", "span foo")
    )
    assert properties.parse_declaration("grid-row-start", "1 foo") != (
        properties.parse_declaration("grid-row-start", "foo")
    )


def test_grid_shorthands_and_legacy_aliases():
    assert properties.parse_declaration("grid-row", "foo") == {
        "grid-row-start": values.GridLine(False, None, "foo"),
        "grid-row-end": values.GridLine(False, None, "foo"),
    }
    assert properties.parse_declaration("grid-row", "1") == {
        "grid-row-start": values.GridLine(False, 1, None),
        "grid-row-end": "auto",
    }
    assert properties.parse_declaration("grid-column", "1 / span 2") == {
        "grid-column-start": values.GridLine(False, 1, None),
        "grid-column-end": values.GridLine(True, 2, None),
    }
    assert properties.parse_declaration("grid-area", "main") == {
        "grid-row-start": values.GridLine(False, None, "main"),
        "grid-column-start": values.GridLine(False, None, "main"),
        "grid-row-end": values.GridLine(False, None, "main"),
        "grid-column-end": values.GridLine(False, None, "main"),
    }
    assert properties.parse_declaration("grid-area", "1 / main") == {
        "grid-row-start": values.GridLine(False, 1, None),
        "grid-column-start": values.GridLine(False, None, "main"),
        "grid-row-end": "auto",
        "grid-column-end": values.GridLine(False, None, "main"),
    }
    tpl = properties.parse_declaration(
        "grid-template",
        '[top] "a a" 50px [mid] [mid2] "b ." [bot] / 100px 1fr',
    )
    assert tpl["grid-template-areas"] == ("a a", "b .")
    assert tpl["grid-template-rows"] == values.GridTrackList(
        (("top",), ("mid", "mid2"), ("bot",)),
        (L(50.0, "px"), "auto"),
    )
    assert tpl["grid-template-columns"] == values.GridTrackList(
        ((), (), ()), (L(100.0, "px"), values.Flex(1.0))
    )
    # Three adjacent line-name blocks or repeat() in ASCII-art are invalid.
    assert properties.parse_declaration("grid-template", '"a" [x] [y] [z] "b"') is None
    assert (
        properties.parse_declaration("grid-template", '"a" 1fr / repeat(2, 1fr)')
        is None
    )

    grid_auto = properties.parse_declaration("grid", "auto-flow dense 1fr / 100px")
    assert grid_auto == {
        "grid-template-rows": "none",
        "grid-template-columns": values.GridTrackList(((), ()), (L(100.0, "px"),)),
        "grid-template-areas": "none",
        "grid-auto-rows": (values.Flex(1.0),),
        "grid-auto-columns": ("auto",),
        "grid-auto-flow": "dense",
    }
    # ``grid`` does not reset the gutter properties.
    assert "row-gap" not in grid_auto
    assert "column-gap" not in grid_auto

    assert properties.parse_declaration("grid-gap", "10px 20px") == {
        "row-gap": L(10.0, "px"),
        "column-gap": L(20.0, "px"),
    }
    assert properties.parse_declaration("grid-row-gap", "10px") == {
        "row-gap": L(10.0, "px"),
    }
    assert properties.parse_declaration("grid-column-gap", "20px") == {
        "column-gap": L(20.0, "px"),
    }


def test_logical_properties_and_shorthands_parse():
    # Logical keyword values for float, clear, caption-side, text-align, resize.
    for prop, kw in (
        ("float", "inline-start"),
        ("float", "inline-end"),
        ("clear", "inline-start"),
        ("clear", "inline-end"),
        ("caption-side", "inline-start"),
        ("caption-side", "inline-end"),
        ("text-align", "start"),
        ("text-align", "end"),
        ("resize", "block"),
        ("resize", "inline"),
    ):
        assert properties.parse_declaration(prop, kw) == {prop: kw}

    # Sizing longhands.
    for prop in ("inline-size", "block-size", "min-inline-size", "min-block-size"):
        assert properties.parse_declaration(prop, "10px") == {prop: L(10.0, "px")}
        assert properties.parse_declaration(prop, "auto") == {prop: "auto"}
        assert properties.parse_declaration(prop, "fit-content") == {
            prop: "fit-content"
        }
        assert properties.parse_declaration(prop, "-5px") is None

    for prop in ("max-inline-size", "max-block-size"):
        assert properties.parse_declaration(prop, "none") == {prop: "none"}
        assert properties.parse_declaration(prop, "50%") == {
            prop: values.Percentage(50.0)
        }
        assert properties.parse_declaration(prop, "auto") is None

    # Margin, padding, inset longhands & shorthands.
    for prefix, valid, invalid in (
        ("margin", "auto", "solid"),
        ("padding", "10px", "-5px"),
        ("inset", "auto", "solid"),
    ):
        for side in ("block-start", "block-end", "inline-start", "inline-end"):
            prop = f"{prefix}-{side}"
            expected = valid if valid == "auto" else L(10.0, "px")
            assert properties.parse_declaration(prop, valid) == {prop: expected}
            assert properties.parse_declaration(prop, invalid) is None

        for axis in ("block", "inline"):
            sh = f"{prefix}-{axis}"
            s, e = f"{prefix}-{axis}-start", f"{prefix}-{axis}-end"
            assert properties.parse_declaration(sh, "10px") == {
                s: L(10.0, "px"),
                e: L(10.0, "px"),
            }
            assert properties.parse_declaration(sh, "10px 20px") == {
                s: L(10.0, "px"),
                e: L(20.0, "px"),
            }
            assert properties.parse_declaration(sh, "10px 20px 30px") is None

    # Logical border longhands & shorthands.
    for axis in ("block", "inline"):
        assert properties.parse_declaration(f"border-{axis}-width", "thin 4px") == {
            f"border-{axis}-start-width": "thin",
            f"border-{axis}-end-width": L(4.0, "px"),
        }
        assert properties.parse_declaration(f"border-{axis}-style", "solid dotted") == {
            f"border-{axis}-start-style": "solid",
            f"border-{axis}-end-style": "dotted",
        }
        assert properties.parse_declaration(f"border-{axis}-color", "red blue") == {
            f"border-{axis}-start-color": values.Color(255.0, 0.0, 0.0, 1.0),
            f"border-{axis}-end-color": values.Color(0.0, 0.0, 255.0, 1.0),
        }
        assert (
            properties.parse_declaration(f"border-{axis}-width", "1px 2px 3px") is None
        )

        assert properties.parse_declaration(f"border-{axis}", "2px solid red") == {
            f"border-{axis}-start-width": L(2.0, "px"),
            f"border-{axis}-start-style": "solid",
            f"border-{axis}-start-color": values.Color(255.0, 0.0, 0.0, 1.0),
            f"border-{axis}-end-width": L(2.0, "px"),
            f"border-{axis}-end-style": "solid",
            f"border-{axis}-end-color": values.Color(255.0, 0.0, 0.0, 1.0),
        }

    for side in ("block-start", "block-end", "inline-start", "inline-end"):
        assert properties.parse_declaration(f"border-{side}", "solid") == {
            f"border-{side}-width": "medium",
            f"border-{side}-style": "solid",
            f"border-{side}-color": "currentcolor",
        }

    # Logical border-radius corners.
    for corner in (
        "border-start-start-radius",
        "border-start-end-radius",
        "border-end-start-radius",
        "border-end-end-radius",
    ):
        assert properties.parse_declaration(corner, "5px 10%") == {
            corner: (L(5.0, "px"), values.Percentage(10.0))
        }
        assert properties.parse_declaration(corner, "-1px") is None

    # Physical shorthands do not expand to logical longhands, and the
    # unshipped §4.7 `logical` keyword is rejected.
    assert "margin-inline-start" not in properties.parse_declaration("margin", "1px")
    assert "border-inline-start-color" not in properties.parse_declaration(
        "border", "1px solid red"
    )
    assert properties.parse_declaration("margin", "logical 1px") is None
    assert properties.parse_declaration("padding", "logical 1px 2px") is None


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("filter", "none"),
        ("filter", "blur()"),
        ("filter", "blur(calc(1px + 1em))"),
        ("filter", "brightness()"),
        ("filter", "brightness(200%)"),
        ("filter", "contrast(0)"),
        ("filter", "grayscale(150%)"),
        ("filter", "hue-rotate()"),
        ("filter", "hue-rotate(0)"),
        ("filter", "hue-rotate(-45deg)"),
        ("filter", "invert(50%)"),
        ("filter", "opacity(0.25)"),
        ("filter", "saturate(3)"),
        ("filter", "sepia(1)"),
        ("filter", "drop-shadow(1px 2px)"),
        ("filter", "drop-shadow(red 1px 2px 3px)"),
        ("filter", "url(#f) blur(2px) brightness(1.2)"),
        ("-webkit-filter", "blur(2px)"),
        ("backdrop-filter", "blur(4px) saturate(1.5)"),
        ("counter-reset", "none"),
        ("counter-reset", "section"),
        ("counter-reset", "section -1 item 2"),
        ("counter-reset", "reversed(item)"),
        ("counter-reset", "reversed(item) 10"),
        ("counter-reset", "a calc(1 + 2)"),
        ("counter-increment", "none"),
        ("counter-increment", "section"),
        ("counter-increment", "section 2 section -1"),
        ("counter-set", "none"),
        ("counter-set", "section"),
        ("counter-set", "section 5"),
        ("content", "counter(c)"),
        ("content", "counter(c, upper-roman)"),
        ("content", "counter(c, none)"),
        ("content", 'counters(c, ".")'),
        ("content", 'counters(c, ".", lower-alpha)'),
        ("content", "url(a.png)"),
        ("content", "linear-gradient(red, blue)"),
        ("content", '"a" / "alt"'),
        ("content", 'url(a.png) / "icon" counter(c) attr(title)'),
        ("list-style-type", '"- "'),
        ("list-style-type", '"disc"'),
        ("list-style", '"- " inside'),
        ("list-style", 'none "- "'),
        ("font-variant-ligatures", "normal"),
        ("font-variant-ligatures", "none"),
        ("font-variant-ligatures", "common-ligatures no-contextual"),
        ("font-variant-position", "sub"),
        ("font-variant-numeric", "lining-nums tabular-nums ordinal slashed-zero"),
        ("font-variant-east-asian", "jis04 full-width ruby"),
        (
            "font-variant-alternates",
            "stylistic(s) historical-forms styleset(a, b) character-variant(c) swash(d) ornaments(e) annotation(f)",
        ),
        ("font-variant-emoji", "emoji"),
        ("font-feature-settings", "normal"),
        ("font-feature-settings", '"liga"'),
        (
            "font-feature-settings",
            '"smcp" on, "liga" off, "kern" 2, "aalt" calc(1 + 1)',
        ),
        ("font-variation-settings", "normal"),
        ("font-variation-settings", '"wght" 700, "slnt" -10.5'),
        ("font-kerning", "none"),
        ("font-optical-sizing", "none"),
        ("font-synthesis-weight", "none"),
        ("font-synthesis-style", "oblique-only"),
        ("font-synthesis-small-caps", "none"),
        ("font-synthesis-position", "none"),
        ("font-size-adjust", "none"),
        ("font-size-adjust", "0.5"),
        ("font-size-adjust", "cap-height 0.5"),
        ("font-size-adjust", "ch-width from-font"),
        ("font-size-adjust", "ic-height calc(0.2 + 0.3)"),
        ("font-language-override", "normal"),
        ("font-language-override", '"SRB "'),
        ("font-language-override", '"normal"'),
        ("font-palette", "normal"),
        ("font-palette", "light"),
        ("font-palette", "dark"),
        ("font-palette", "--MyPalette"),
    ],
)
def test_9h_valid_declarations(name, value):
    parsed = properties.parse_declaration(name, value)
    assert parsed is not None, (name, value)


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("filter", ""),
        ("filter", "none blur(1px)"),
        ("filter", "blur(-1px)"),
        ("filter", "blur(50%)"),
        ("filter", "blur(1px, 2px)"),
        ("filter", "brightness(-0.1)"),
        ("filter", "brightness(calc(50% + 0.1))"),
        ("filter", "hue-rotate(10)"),
        ("filter", "drop-shadow()"),
        ("filter", "drop-shadow(1px 2px 3px 4px)"),
        ("filter", "drop-shadow(1px 2px inset red)"),
        ("filter", "drop-shadow(1px 2px -3px)"),
        ("filter", "linear-gradient(red, blue)"),
        ("-webkit-backdrop-filter", "blur(1px)"),
        ("counter-reset", "none section"),
        ("counter-reset", "a inherit"),
        ("counter-reset", "default"),
        ("counter-reset", "reversed(none)"),
        ("counter-reset", "section 1.5"),
        ("counter-increment", "none a"),
        ("counter-set", "default"),
        ("content", "counter(none)"),
        ("content", "counter(c, decimal, extra)"),
        ("content", 'counters(c, ".", inherit)'),
        ("content", 'symbols(cyclic "a")'),
        ("content", '"a" / open-quote'),
        ("content", '"a" / url(a.png)'),
        ("content", '"a" / "b" / "c"'),
        ("content", '/ "alt"'),
        ("content", '"a" /'),
        ("font-variant-ligatures", "none common-ligatures"),
        ("font-variant-ligatures", "common-ligatures no-common-ligatures"),
        ("font-variant-numeric", "lining-nums oldstyle-nums"),
        ("font-variant-east-asian", "jis78 simplified"),
        ("font-variant-alternates", "styleset()"),
        ("font-variant-alternates", "stylistic(a, b)"),
        ("font-variant-alternates", "historical-forms historical-forms"),
        ("font-feature-settings", "liga 1"),
        ("font-feature-settings", '"lig" 1'),
        ("font-feature-settings", '"ligaa" 1'),
        ("font-feature-settings", '"lig\t" 1'),
        ("font-feature-settings", '"liga" -1'),
        ("font-feature-settings", '"liga" 1.5'),
        ("font-variation-settings", '"wght"'),
        ("font-variation-settings", '"wgt" 100'),
        ("font-size-adjust", "-0.5"),
        ("font-size-adjust", "ex-height"),
        ("font-size-adjust", "unknown-metric 0.5"),
        ("font-language-override", "ENG"),
        ("font-palette", "palette-mix(light, dark)"),
        ("font-palette", "custom-ident"),
        ("font-variant", "none small-caps"),
        ("font-variant", "small-caps petite-caps"),
        ("font-variant", "common-ligatures no-common-ligatures"),
        ("font-synthesis", "none weight"),
        ("font-synthesis", "style oblique-only"),
        ("font-synthesis", "weight weight"),
    ],
)
def test_9h_invalid_declarations(name, value):
    assert properties.parse_declaration(name, value) is None


def test_font_variant_and_font_synthesis_shorthands():
    assert properties.parse_declaration("font-variant", "none") == {
        "font-variant-ligatures": "none",
        "font-variant-caps": "normal",
        "font-variant-alternates": "normal",
        "font-variant-numeric": "normal",
        "font-variant-east-asian": "normal",
        "font-variant-position": "normal",
        "font-variant-emoji": "normal",
    }
    assert properties.parse_declaration(
        "font-variant", "common-ligatures small-caps tabular-nums no-contextual sub"
    ) == {
        "font-variant-ligatures": ("common-ligatures", "no-contextual"),
        "font-variant-caps": "small-caps",
        "font-variant-alternates": "normal",
        "font-variant-numeric": ("tabular-nums",),
        "font-variant-east-asian": "normal",
        "font-variant-position": "sub",
        "font-variant-emoji": "normal",
    }
    assert properties.parse_declaration("font-synthesis", "weight oblique-only") == {
        "font-synthesis-weight": "auto",
        "font-synthesis-style": "oblique-only",
        "font-synthesis-small-caps": "none",
        "font-synthesis-position": "none",
    }
    assert properties.parse_declaration("font-synthesis", "none") == {
        "font-synthesis-weight": "none",
        "font-synthesis-style": "none",
        "font-synthesis-small-caps": "none",
        "font-synthesis-position": "none",
    }


# -- Roadmap step 9i: overflow/scroll, clip-path/shapes, masks ---------------------


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("overflow-block", "scroll"),
        ("overflow-inline", "clip"),
        ("overflow-clip-margin", "10px"),
        ("overflow-clip-margin", "content-box"),
        ("overflow-clip-margin", "border-box 4px"),
        ("overflow-clip-margin", "8px padding-box"),
        ("scroll-margin", "-10px 20px"),
        ("scroll-margin-block", "1em 2em"),
        ("scroll-margin-inline", "5px"),
        ("scroll-padding", "auto 10px 5%"),
        ("scroll-padding-block", "10px auto"),
        ("scroll-padding-inline", "0px"),
        ("scroll-behavior", "smooth"),
        ("scroll-snap-type", "none"),
        ("scroll-snap-type", "x"),
        ("scroll-snap-type", "y mandatory"),
        ("scroll-snap-type", "both proximity"),
        ("scroll-snap-align", "start"),
        ("scroll-snap-align", "center end"),
        ("scroll-snap-stop", "always"),
        ("overscroll-behavior", "contain none"),
        ("overscroll-behavior-block", "chain"),
        ("overscroll-behavior-inline", "auto"),
        ("scrollbar-gutter", "auto"),
        ("scrollbar-gutter", "stable"),
        ("scrollbar-gutter", "both-edges stable"),
        ("scrollbar-width", "thin"),
        ("scrollbar-color", "auto"),
        ("scrollbar-color", "red blue"),
        ("text-orientation", "upright"),
        ("clip-path", "none"),
        ("clip-path", "url(#clip)"),
        ("clip-path", "fill-box"),
        ("clip-path", "inset(10px 20px round 5px / 10px)"),
        ("clip-path", "circle(50% at left 10px top 20px)"),
        ("clip-path", "ellipse(closest-side farthest-side at center)"),
        ("clip-path", "polygon(evenodd, 0 0, 100% 0, 50% 100%)"),
        ("clip-path", 'path(evenodd, "M 0 0 L 10 10 Z")'),
        ("clip-path", "rect(10px auto 20px 5px) border-box"),
        ("clip-path", "xywh(10% 20% 50% 40% round 4px)"),
        ("shape-outside", "none"),
        ("shape-outside", "margin-box"),
        ("shape-outside", "circle(10px) padding-box"),
        ("shape-outside", "linear-gradient(red, blue)"),
        ("shape-margin", "12px"),
        ("shape-image-threshold", "0.5"),
        ("mask-image", "none, url(a.png), linear-gradient(black, transparent)"),
        ("mask-mode", "alpha, luminance, match-source"),
        ("mask-repeat", "repeat-x, no-repeat space"),
        ("mask-position", "center, right 10px bottom 20px"),
        ("mask-clip", "border-box, no-clip, view-box"),
        ("mask-origin", "content-box, fill-box"),
        ("mask-size", "cover, 50% auto"),
        ("mask-composite", "add, subtract, intersect, exclude"),
        ("mask-type", "alpha"),
        ("mask", "none"),
        ("mask", "url(m.svg) center / contain no-repeat border-box no-clip add alpha"),
        ("-webkit-mask", "url(m.png) no-repeat"),
        ("-webkit-mask-image", "url(m.png)"),
        ("-webkit-mask-position", "10px 20px"),
        ("-webkit-mask-repeat", "no-repeat"),
        ("-webkit-mask-size", "cover"),
        ("-webkit-mask-origin", "padding-box"),
        ("-webkit-mask-clip", "no-clip"),
        ("-webkit-mask-composite", "intersect"),
    ],
)
def test_9i_valid_declarations(name, value):
    assert properties.parse_declaration(name, value) is not None


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("overflow-clip-margin", "-1px"),
        ("overflow-clip-margin", "margin-box"),
        ("scroll-margin", "10%"),
        ("scroll-padding", "-5px"),
        ("scroll-snap-type", "mandatory"),
        ("scroll-snap-type", "none mandatory"),
        ("scroll-snap-align", "start center end"),
        ("scrollbar-gutter", "both-edges"),
        ("scrollbar-color", "red"),
        ("text-orientation", "horizontal"),
        ("clip-path", "circle(10px 20px)"),
        ("clip-path", "ellipse(10px)"),
        ("clip-path", "circle(-5px)"),
        ("clip-path", "polygon(evenodd)"),
        ("clip-path", "xywh(0 0 -10px 10px)"),
        ("clip-path", "inset(10px) no-clip"),
        ("shape-outside", "fill-box"),
        ("shape-margin", "-1px"),
        ("mask-origin", "no-clip"),
        ("mask", "url(a.png) border-box padding-box content-box"),
        ("mask", "url(a.png) no-clip no-clip"),
    ],
)
def test_9i_invalid_declarations(name, value):
    assert properties.parse_declaration(name, value) is None


# -- Step 11a: prefixed names and keywords ------------------------------------


def test_every_alias_names_a_supported_property():
    for alias, target in properties.PROPERTY_ALIASES.items():
        assert target in properties.LONGHANDS or target in properties.SHORTHANDS, alias
        assert alias not in properties.LONGHANDS, alias
        assert css.supports.supports(alias, "inherit"), alias


@pytest.mark.parametrize(
    ("name", "value", "standard", "standard_value"),
    [
        ("-webkit-box-shadow", "1px 1px red", "box-shadow", "1px 1px red"),
        ("-webkit-box-sizing", "border-box", "box-sizing", "border-box"),
        ("-WEBKIT-Transform", "rotate(9deg)", "transform", "rotate(9deg)"),
        ("-webkit-flex", "1", "flex", "1"),
        ("-webkit-margin-start", "-5px", "margin-inline-start", "-5px"),
        ("-webkit-padding-before", "5px", "padding-block-start", "5px"),
        ("-webkit-border-after", "1px solid", "border-block-end", "1px solid"),
        ("-webkit-border-end-color", "red", "border-inline-end-color", "red"),
        ("-webkit-logical-width", "3px", "inline-size", "3px"),
        ("-webkit-max-logical-height", "3px", "max-block-size", "3px"),
        ("-webkit-writing-mode", "vertical-rl", "writing-mode", "vertical-rl"),
        ("-webkit-border-radius", "1px 2px 3px", "border-radius", "1px 2px 3px"),
        # Where Chrome reads the prefixed form differently.
        ("-webkit-border-radius", "1px 2px", "border-radius", "1px / 2px"),
        ("-webkit-background-size", "10px", "background-size", "10px 10px"),
        ("-webkit-background-origin", "content", "background-origin", "content-box"),
        ("-webkit-background-size", "cover, 1px", "background-size", "cover, 1px 1px"),
        ("-webkit-perspective", "100", "perspective", "100px"),
        ("-webkit-mask-composite", "xor", "mask-composite", "exclude"),
    ],
)
def test_prefixed_names(name, value, standard, standard_value):
    expected = properties.parse_declaration(standard, standard_value)
    assert expected is not None
    assert properties.parse_declaration(name, value) == expected
    assert properties.declaration_status(name, value) is None


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("-webkit-box-flex", "1"),
        ("-webkit-line-clamp", "2"),
        ("-webkit-text-fill-color", "transparent"),
        ("-webkit-text-stroke", "1px red"),
        ("-moz-box-sizing", "border-box"),
        ("display", "-webkit-box"),
        ("display", "run-in"),
        ("display", "block inline"),
        ("display", "list-item flex"),
        ("display", "flow flow"),
        ("display", "list-item list-item"),
        ("width", "-webkit-fill-available"),
        ("width", "stretch"),
        ("flex-basis", "-webkit-min-content"),
    ],
)
def test_prefixed_names_and_keywords_that_stay_invalid(name, value):
    assert properties.parse_declaration(name, value) is None
    assert not css.supports.supports(name, value)


@pytest.mark.parametrize(
    ("name", "value", "computed"),
    [
        ("display", "block flow", "block"),
        ("display", "flow", "block"),
        ("display", "block flow-root", "flow-root"),
        ("display", "inline flow", "inline"),
        ("display", "flow-root inline", "inline-block"),
        ("display", "block flex", "flex"),
        ("display", "inline grid", "inline-grid"),
        ("display", "inline table", "inline-table"),
        ("display", "block ruby", "block ruby"),
        ("display", "inline ruby", "ruby"),
        ("display", "block list-item flow", "list-item"),
        ("display", "list-item flow-root", "flow-root list-item"),
        ("display", "list-item inline", "inline list-item"),
        ("display", "-webkit-flex", "flex"),
        ("display", "-webkit-inline-flex", "inline-flex"),
        ("overflow-x", "overlay", "auto"),
        ("cursor", "-webkit-grab", "grab"),
        ("cursor", "-webkit-zoom-in", "zoom-in"),
        ("width", "-webkit-min-content", "min-content"),
        ("max-width", "-webkit-max-content", "max-content"),
        ("height", "-webkit-fit-content", "fit-content"),
    ],
)
def test_keyword_aliases_and_multi_keyword_display(name, value, computed):
    resolver = css.StyleResolver(
        author=css.parse_stylesheet(f"p {{ {name}: {value} }}")
    )
    document = parse("<div><p>x</p></div>")
    assert resolver.computed_style(document.query_selector("p"))[name] == computed
    assert properties.parse_declaration(name, computed) is not None


@pytest.mark.parametrize(
    ("value", "computed"),
    [
        ("inline list-item", "list-item"),
        ("inline flow-root list-item", "flow-root list-item"),
    ],
)
def test_multi_keyword_display_is_blockified(value, computed):
    resolver = css.StyleResolver(
        author=css.parse_stylesheet(f"p {{ float: left; display: {value} }}")
    )
    document = parse("<p>x</p>")
    assert resolver.computed_style(document.query_selector("p"))["display"] == computed


# -- Step 11a: background-position axes and text decoration -------------------


@pytest.mark.parametrize(
    ("declarations", "x", "y"),
    [
        ("background-position: 10px 20%", "10px", "20%"),
        ("background-position: left 10px top, center", "10px, 50%", "0%, 50%"),
        ("background-position-x: right", "100%", "0%"),
        ("background-position-x: right 5px, 20%", "calc(100% - 5px), 20%", "0%"),
        ("background-position-y: bottom", "0%", "100%"),
        ("background-position-y: -3px", "0%", "-3px"),
        ("background-position: 1px 2px; background-position-y: bottom", "1px", "100%"),
        ("--x: 7px; background-position-x: var(--x)", "7px", "0%"),
        ("--x: 7px 8px; background-position: var(--x)", "7px", "8px"),
        ("background: right 3px bottom 4px", "calc(100% - 3px)", "calc(100% - 4px)"),
        ("background-position: 5px; background: red", "0%", "0%"),
    ],
)
def test_background_position_longhands(declarations, x, y):
    sheet = css.parse_stylesheet(f"p {{ {declarations} }}")
    resolver = css.StyleResolver(author=sheet)
    style = resolver.computed_style(parse("<p>x</p>").query_selector("p"))
    for axis, expected in (("x", x), ("y", y)):
        name = f"background-position-{axis}"
        assert css.serialize.serialize_computed(name, style[name]) == expected
    text = css.serialize.serialize_rule(sheet.rules[0])
    again = css.parse_stylesheet(text).rules[0]
    assert css.serialize.serialize_rule(again) == text


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("background-position-x", "top"),
        ("background-position-y", "left"),
        ("background-position-x", "center 5px"),
        ("background-position-x", "5px left"),
        ("background-position-x", "5px 6px"),
        ("background-position-x", "x-start"),
        ("background-position-x", "1px,"),
        ("background-position", "top top"),
        ("text-decoration-thickness", "2"),
        ("text-decoration-thickness", "normal"),
        ("text-underline-offset", "from-font"),
        ("text-decoration-skip-ink", "some"),
        ("text-underline-position", "from-font under"),
        ("text-underline-position", "auto left"),
        ("text-underline-position", "left right"),
        ("text-decoration", "underline 2px 3px"),
    ],
)
def test_background_axis_and_decoration_invalid(name, value):
    assert properties.parse_declaration(name, value) is None
    assert not css.supports.supports(name, value)


@pytest.mark.parametrize(
    ("name", "value", "computed", "inherited"),
    [
        ("text-decoration-thickness", "from-font", "from-font", False),
        ("text-decoration-thickness", "0.5em", "10px", False),
        ("text-decoration-thickness", "-1px", "-1px", False),
        ("text-decoration-thickness", "10%", "10%", False),
        ("text-underline-offset", "0.5em", "10px", True),
        ("text-underline-offset", "calc(10% + 1px)", "calc(10% + 1px)", True),
        ("text-decoration-skip-ink", "all", "all", True),
        ("text-underline-position", "left under", "under left", True),
        ("text-underline-position", "from-font right", "from-font right", True),
    ],
)
def test_text_decoration_longhands(name, value, computed, inherited):
    sheet = css.parse_stylesheet(
        f"div {{ font-size: 20px; --v: {value}; {name}: var(--v) }}"
    )
    resolver = css.StyleResolver(author=sheet)
    document = parse("<div><p>x</p></div>")
    parent = resolver.computed_style(document.query_selector("div"))
    child = resolver.computed_style(document.query_selector("p"))
    assert css.serialize.serialize_computed(name, parent[name]) == computed
    assert child[name] == (parent[name] if inherited else "auto")
    assert css.supports.supports(name, value)


@pytest.mark.parametrize(
    ("value", "text"),
    [
        ("underline 2px red", "underline 2px rgb(255, 0, 0)"),
        ("red from-font underline", "underline from-font rgb(255, 0, 0)"),
        ("underline auto", "underline"),
        ("underline 10%", "underline 10%"),
        ("2px", "2px"),
        ("none", "none"),
    ],
)
def test_text_decoration_shorthand_takes_the_thickness(value, text):
    rule = css.parse_stylesheet(f"p {{ text-decoration: {value} }}").rules[0]
    assert css.serialize.serialize_rule(rule) == f"p {{ text-decoration: {text}; }}"
