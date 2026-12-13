"""Serialization of values: the CSSOM idioms, numbers, math functions.

Covers ``fastenough.css.serialize`` (roadmap step 7a) at the value level:
the spec's idiom rules as tables, the WPT ``calc-serialization`` examples,
round trips for every longhand (hand tables plus a randomized generator),
idempotence, the user-agent sheet, and the CSS Syntax 3 comment rule for
computed custom property values.
"""

import random
import sys

import pytest

from fastenough import css
from fastenough.css import _calc, parser, properties, serialize, tokenizer, values
from fastenough.dom import parse

# -- The CSSOM idioms ----------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("foobar", "foobar"),
        ("foo bar", "foo\\ bar"),
        ("-moz-example", "-moz-example"),
        ("--x", "--x"),
        ("9lives", "\\39 lives"),
        ("-9", "-\\39 "),
        ("-", "\\-"),
        ("foo.d", "foo\\.d"),
        ("a\\b", "a\\\\b"),
        ("Ünïcödé", "Ünïcödé"),
        ("with\u0000null", "with\ufffdnull"),
        ("ctrl\u0001x", "ctrl\\1 x"),
        ("del\u007f", "del\\7f "),
        ("1st", "\\31 st"),
    ],
)
def test_serialize_identifier(text, expected):
    assert serialize.serialize_identifier(text) == expected
    # The result reads back as one identifier with the same value.
    tokens = [token for token in tokenizer.tokenize(expected)]
    assert len(tokens) == 1
    assert tokens[0].type == "ident"
    assert tokens[0].value == text.replace("\u0000", "\ufffd")


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("simple", '"simple"'),
        ('he said "hi"', '"he said \\"hi\\""'),
        ("back\\slash", '"back\\\\slash"'),
        ("single'quote", '"single\'quote"'),
        ("tab\tinside", '"tab\\9 inside"'),
        ("null\u0000end", '"null\ufffdend"'),
        ("", '""'),
    ],
)
def test_serialize_string(text, expected):
    assert serialize.serialize_string(text) == expected


def test_serialize_url():
    assert serialize.serialize_url("http://example.com/a b.png") == (
        'url("http://example.com/a b.png")'
    )


# -- Numbers --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (2.0, "2"),
        (2, "2"),
        (1.5, "1.5"),
        (-2.5, "-2.5"),
        (0.0, "0"),
        (-0.0, "0"),
        (0.1, "0.1"),
        (400, "400"),
        (1e30, "1e+30"),
        (1e21, "1e+21"),
        (5e-324, "5e-324"),
        (1e-5, "1e-05"),
        (sys.float_info.max, "1.7976931348623157e+308"),
    ],
)
def test_serialize_number(value, expected):
    assert serialize.serialize_number(value) == expected


@pytest.mark.parametrize("value", [float("inf"), float("-inf"), float("nan")])
def test_serialize_number_rejects_non_finite(value):
    with pytest.raises(ValueError, match="CSS number"):
        serialize.serialize_number(value)


@pytest.mark.parametrize("seed", range(300))
def test_serialize_number_round_trips_random(seed):
    """The shortest text must tokenize as one number with the same value,
    including subnormals and both extremes."""
    rng = random.Random(seed)
    for _ in range(60):
        pick = rng.randrange(6)
        if pick == 0:
            value = rng.uniform(-1e6, 1e6)
        elif pick == 1:
            value = rng.random() * 10 ** rng.randint(-320, -300)
        elif pick == 2:
            value = rng.choice(
                (5e-324, 1e-308, sys.float_info.max, -sys.float_info.max)
            )
        elif pick == 3:
            value = float(rng.randrange(-(10**6), 10**6))
        elif pick == 4:
            value = rng.random() ** 10
        else:
            value = (rng.random() - 0.5) * 10 ** rng.randint(-20, 20)
        text = serialize.serialize_number(value)
        tokens = [token for token in tokenizer.tokenize(text)]
        assert len(tokens) == 1
        assert tokens[0].type == "number"
        assert float(tokens[0].value) == value


# -- Math functions: the spec and WPT examples -----------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # The draft's examples under "Serialization".
        ("calc(20px + 30px)", "calc(50px)"),
        ("calc(20px + 0%)", "calc(0% + 20px)"),
        ("calc(20px + 2em)", "calc(2em + 20px)"),
        # WPT css-values/calc-serialization.html.
        ("calc(10px + 1vmin + 10%)", "calc(10% + 10px + 1vmin)"),
        ("calc(10px + 1vmin)", "calc(10px + 1vmin)"),
        ("calc(10px + 1em)", "calc(1em + 10px)"),
        ("calc(1vmin - 10px)", "calc(-10px + 1vmin)"),
        ("calc(-10px + 1em)", "calc(1em - 10px)"),
        ("calc(-10px)", "calc(-10px)"),
        # WPT css-values/calc-serialization-002.html, "12 additions".
        ("calc(1vh + 2px + 3%)", "calc(3% + 2px + 1vh)"),
        ("calc(4px + 1vh)", "calc(4px + 1vh)"),
        ("calc(5px + 6em + 1vh)", "calc(6em + 5px + 1vh)"),
        ("calc(-8px + 9em + 1vh)", "calc(9em - 8px + 1vh)"),
        ("calc(1pc + 1in + 1vh + 10%)", "calc(10% + 112px + 1vh)"),
        ("calc(25.4q + 1vh + 12%)", "calc(12% + 24px + 1vh)"),
        ("calc(1em + 1.27cm + 13% + 3em)", "calc(13% + 4em + 48px)"),
        ("calc(15vw + 16vmin - 17vh)", "calc(-17vh + 16vmin + 15vw)"),
        ("calc(9pt + calc(9rem + 10px))", "calc(22px + 9rem)"),
        ("calc(5pt + 5em + 4pt + 3em)", "calc(8em + 12px)"),
        ("calc(4vmin + 0pt + 3pc)", "calc(48px + 4vmin)"),
        ("calc(4vmin + 0pt)", "calc(0px + 4vmin)"),
        # "6 subtractions".
        ("calc(100% - 100% + 1em)", "calc(0% + 1em)"),
        ("calc(100% + 1em - 100%)", "calc(0% + 1em)"),
        ("calc(1vh - 7px)", "calc(-7px + 1vh)"),
        ("calc(5ex - 9ex)", "calc(-4ex)"),
        ("calc(-80px + 25.4mm)", "calc(16px)"),
        # "1 multiplication and division", and the distribute rule.
        ("calc(2 * (10px + 1rem))", "calc(20px + 2rem)"),
        ("calc(2 * (10px - 1rem))", "calc(20px - 2rem)"),
        ("calc((10px + 1rem) / 2)", "calc(5px + 0.5rem)"),
        (
            "calc(2 * (min(10px, 20%) + max(1rem, 2%)))",
            "calc(2 * (min(10px, 20%) + max(1rem, 2%)))",
        ),
        (
            "calc((min(10px, 20%) + max(1rem, 2%)) * 2)",
            "calc(2 * (min(10px, 20%) + max(1rem, 2%)))",
        ),
        ("calc(4 * 3px + 4pc / 8)", "calc(20px)"),
        ("calc(1vmin - 14%)", "calc(-14% + 1vmin)"),
    ],
)
def test_math_function_spec_examples(text, expected):
    parsed = properties.parse_declaration("width", text)
    assert serialize.serialize_specified("width", parsed["width"]) == expected


@pytest.mark.parametrize(
    ("name", "text", "expected"),
    [
        ("width", "calc(infinity * 1px)", "calc(infinity * 1px)"),
        ("width", "calc(infinity * 1px + 1px)", "calc(infinity * 1px)"),
        ("width", "calc(infinity * 1px - infinity * 1px)", "calc(NaN * 1px)"),
        ("width", "calc(infinity * 1px + 50%)", "calc(50% + infinity * 1px)"),
        ("font-weight", "calc(0 * infinity)", "calc(NaN)"),
        ("line-height", "calc(1 / 0)", "calc(infinity)"),
        ("line-height", "calc(1px / 1px)", "calc(1)"),
        ("line-height", "min(1.5, 2)", "calc(1.5)"),
        ("line-height", "calc(2)", "calc(2)"),
        ("width", "clamp(1px, 50%, 10px)", "clamp(1px, 50%, 10px)"),
        ("width", "clamp(1px, 2px, 3px)", "calc(2px)"),
        ("width", "min(1px, 2px)", "calc(1px)"),
        # Same-unit children fold in place; the percentage blocks the rest.
        ("width", "min(1px, 50%, 2px)", "min(1px, 50%)"),
        ("width", "calc(100% - 38px)", "calc(100% - 38px)"),
        # The percentage sorts first, so it leads with its sign.
        ("width", "calc(-100% + 38px)", "calc(-100% + 38px)"),
        ("width", "min(50%, 60%)", "min(50%, 60%)"),
    ],
)
def test_math_function_shapes(name, text, expected):
    parsed = properties.parse_declaration(name, text)
    assert serialize.serialize_specified(name, parsed[name]) == expected


# -- Specified values ------------------------------------------------------------


def _is_cursor_tuple(value):
    """Whether a value is ``cursor``'s ``(sources, keyword)`` shape, whose
    sources hold URL tokens that do not compare by value."""
    return (
        isinstance(value, tuple)
        and len(value) == 2
        and isinstance(value[0], tuple)
        and isinstance(value[1], str)
        and bool(value[0])
        and all(isinstance(item, tuple) and len(item) == 3 for item in value[0])
    )


def _equal_values(first, second):
    """Round-trip equality: math functions compare after specified-time
    simplification, pending values through their source text, and colors
    through their serialization (CSS Color 4 rounds alpha to six decimals,
    so the round trip is exact up to the serialized form), and a cursor's
    image list through its serialized text."""
    if isinstance(first, values.Calc) and isinstance(second, values.Calc):
        return _calc.simplify_specified(first.expression) == _calc.simplify_specified(
            second.expression
        )
    if isinstance(first, properties.PendingSubstitution) and isinstance(
        second, properties.PendingSubstitution
    ):
        return first.property == second.property and parser.source_text(
            first.value
        ) == parser.source_text(second.value)
    if isinstance(first, values.Color) and isinstance(second, values.Color):
        return values.serialize_color(first) == values.serialize_color(second)
    if isinstance(first, values.Position) and isinstance(second, values.Position):
        return _equal_values(first.x, second.x) and _equal_values(first.y, second.y)
    if isinstance(first, values.TransformFunction) and isinstance(
        second, values.TransformFunction
    ):
        return first.name == second.name and _equal_values(
            first.arguments, second.arguments
        )
    if isinstance(first, values.FilterFunction) and isinstance(
        second, values.FilterFunction
    ):
        return first.name == second.name and _equal_values(
            first.arguments, second.arguments
        )
    if isinstance(first, values.ContentWithAlt) and isinstance(
        second, values.ContentWithAlt
    ):
        return _equal_values(first.items, second.items) and _equal_values(
            first.alt, second.alt
        )
    if isinstance(first, values.ScrollbarColor) and isinstance(
        second, values.ScrollbarColor
    ):
        return _equal_values(first.thumb, second.thumb) and _equal_values(
            first.track, second.track
        )
    if isinstance(first, values.OverflowClipMargin) and isinstance(
        second, values.OverflowClipMargin
    ):
        return first.box == second.box and _equal_values(first.length, second.length)
    if type(first) is type(second) and type(first) in (
        values.InsetShape,
        values.RectShape,
        values.XywhShape,
        values.CircleShape,
        values.EllipseShape,
        values.PolygonShape,
        values.BasicShapeBox,
    ):
        return all(
            _equal_values(getattr(first, f), getattr(second, f))
            for f in type(first).__dataclass_fields__
        )
    if isinstance(first, values.ColorStop) and isinstance(second, values.ColorStop):
        return _equal_values(first.color, second.color) and _equal_values(
            first.positions, second.positions
        )
    if isinstance(first, values.ColorHint) and isinstance(second, values.ColorHint):
        return _equal_values(first.position, second.position)
    for kind in (
        values.LinearGradient,
        values.RadialGradient,
        values.ConicGradient,
        values.TrackMinMax,
        values.TrackFitContent,
        values.TrackRepeat,
        values.GridTrackList,
        values.GridSubgrid,
        values.GridLine,
    ):
        if isinstance(first, kind) and isinstance(second, kind):
            return all(
                _equal_values(getattr(first, name), getattr(second, name))
                for name in kind.__dataclass_fields__
            )
    if _is_cursor_tuple(first) or _is_cursor_tuple(second):
        return serialize.serialize_specified("cursor", first) == (
            serialize.serialize_specified("cursor", second)
        )
    if isinstance(first, tuple) and isinstance(second, tuple):
        # Radius pairs and shadow lists: element-wise, so a math function
        # inside one element still compares through its simplification.
        return len(first) == len(second) and all(
            _equal_values(one, other) for one, other in zip(first, second, strict=True)
        )
    return first == second


def _round_trip(name, value):
    text = serialize.serialize_specified(name, value)
    parsed = properties.parse_declaration(name, text)
    return text, parsed


SPECIFIED = [
    ("display", "inline-block", "inline-block"),
    ("width", "50%", "50%"),
    ("width", "min-content", "min-content"),
    ("margin-top", "-2.5em", "-2.5em"),
    ("margin-top", "10px", "10px"),
    ("padding-left", "0", "0px"),
    ("top", "auto", "auto"),
    ("height", "calc(1px + 2px)", "calc(3px)"),
    ("width", "min(50%, 200px)", "min(50%, 200px)"),
    ("color", "red", "rgb(255, 0, 0)"),
    ("color", "#abc", "rgb(170, 187, 204)"),
    ("border-top-color", "currentcolor", "currentcolor"),
    ("background-color", "rgba(1, 2, 3, 0.5)", "rgba(1, 2, 3, 0.5)"),
    ("font-family", "'Times New Roman', serif", "Times New Roman, serif"),
    ("font-family", "'21st Century', fantasy", '"21st Century", fantasy'),
    # A name whose spaces are not single separators keeps its quotes.
    ("font-family", '""', '""'),
    ("font-family", "'Times  New'", '"Times  New"'),
    ("font-family", "' a', 'b '", '" a", "b "'),
    ("font-family", "Segoe UI Emoji", "Segoe UI Emoji"),
    ("font-family", "'Emoji One'", '"Emoji One"'),
    ("font-family", '"Serif"', '"Serif"'),
    ("font-family", "system-ui", "system-ui"),
    ("font-size", "200%", "200%"),
    ("font-weight", "bold", "bold"),
    ("font-weight", "400", "400"),
    ("font-weight", "min(200, 400.5)", "calc(200)"),
    ("line-height", "2", "2"),
    ("line-height", "1.5", "1.5"),
    ("line-height", "normal", "normal"),
    (
        "text-decoration-line",
        "underline overline line-through",
        "underline overline line-through",
    ),
    ("text-decoration-line", "line-through underline", "underline line-through"),
    ("text-decoration-line", "none", "none"),
    ("border-spacing", "2px 4px", "2px 4px"),
    ("border-spacing", "0 0", "0px"),
    ("border-spacing", "calc(2px) calc(2px)", "calc(2px)"),
    # content: the keywords alone, then a list of strings, quote keywords
    # (as bare idents) and attr() (roadmap step 8a).
    ("content", "normal", "normal"),
    ("content", "none", "none"),
    ("content", "open-quote", "open-quote"),
    (
        "content",
        '"Note: " attr(data-x) no-close-quote',
        ('"Note: " attr(data-x) no-close-quote'),
    ),
    ("content", '"a" "b"', '"a" "b"'),
    ("content", 'close-quote "x"', 'close-quote "x"'),
    # quotes: keywords and pairs of strings, both spellings kept.
    ("quotes", "auto", "auto"),
    ("quotes", "none", "none"),
    ("quotes", "'«' '»'", '"«" "»"'),
    (
        "quotes",
        "'\\2018' '\\2019' '«' '»'",
        '"' + "\u2018" + '" "' + "\u2019" + '" "' + "\u00ab" + '" "' + "\u00bb" + '"',
    ),
    ("list-style-type", "lower-roman", "lower-roman"),
    ("list-style-position", "inside", "inside"),
    ("width", "inherit", "inherit"),
    ("margin-top", "unset", "unset"),
    ("margin-top", "var(--m, 4px)", "var(--m, 4px)"),
    ("letter-spacing", "calc(2 * (10px + 1rem))", "calc(20px + 2rem)"),
    # Roadmap step 9a: the common properties.
    ("opacity", "0.5", "0.5"),
    ("opacity", "50%", "50%"),
    ("opacity", "3", "3"),
    ("z-index", "auto", "auto"),
    ("z-index", "5", "5"),
    ("z-index", "calc(1 + 1)", "calc(2)"),
    ("order", "-2", "-2"),
    ("pointer-events", "none", "none"),
    ("cursor", "pointer", "pointer"),
    ("cursor", "url(a.png) 2 3, url(b.svg), wait", "url(a.png) 2 3, url(b.svg), wait"),
    ("outline-style", "auto", "auto"),
    ("outline-color", "auto", "auto"),
    ("outline-color", "red", "rgb(255, 0, 0)"),
    ("outline-width", "thin", "thin"),
    ("outline-offset", "inset", "inset"),
    ("font-variant-caps", "small-caps", "small-caps"),
    ("font-width", "condensed", "condensed"),
    ("font-width", "50%", "50%"),
    ("flex-direction", "column-reverse", "column-reverse"),
    ("flex-wrap", "wrap-reverse", "wrap-reverse"),
    ("flex-grow", "2", "2"),
    ("flex-basis", "content", "content"),
    ("row-gap", "thin", "thin"),
    ("row-gap", "normal", "normal"),
    ("justify-content", "space-evenly", "space-evenly"),
    ("justify-content", "safe center", "safe center"),
    ("align-content", "baseline first", "baseline"),
    ("align-content", "first baseline", "baseline"),
    ("align-content", "last baseline", "last baseline"),
    ("align-self", "safe normal", "safe normal"),
    ("justify-items", "left legacy", "legacy left"),
    ("justify-items", "legacy left", "legacy left"),
    ("justify-self", "unsafe end", "unsafe end"),
    # The stretch items.
    ("border-top-left-radius", "5%", "5%"),
    ("border-top-left-radius", "55pt 25pt", "55pt 25pt"),
    ("border-bottom-right-radius", "10px 10px", "10px"),
    ("box-shadow", "1px 2px", "1px 2px"),
    (
        "box-shadow",
        "inset red 1px 2px 3px -4px, 0 0 5px",
        ("rgb(255, 0, 0) 1px 2px 3px -4px inset, 0px 0px 5px"),
    ),
    ("text-shadow", "red 1px 2px 3px", "rgb(255, 0, 0) 1px 2px 3px"),
    ("text-shadow", "none", "none"),
    # Roadmap step 9b: images, gradients and the full background.
    ("background-image", "url(a.png)", 'url("a.png")'),
    ("background-image", "none", "none"),
    (
        "background-image",
        "url(a.png), none, url(b.svg)",
        'url("a.png"), none, url("b.svg")',
    ),
    (
        "background-image",
        "linear-gradient(to right, red 10%, blue)",
        "linear-gradient(to right, rgb(255, 0, 0) 10%, rgb(0, 0, 255))",
    ),
    (
        "background-image",
        "repeating-linear-gradient(to top left, red, 50%, blue)",
        "repeating-linear-gradient(to left top, rgb(255, 0, 0), 50%, rgb(0, 0, 255))",
    ),
    (
        "background-image",
        "linear-gradient(in oklch longer hue, red, blue)",
        "linear-gradient(in oklch longer hue, rgb(255, 0, 0), rgb(0, 0, 255))",
    ),
    (
        "background-image",
        "linear-gradient(calc(45deg + 10deg), red, blue)",
        "linear-gradient(calc(55deg), rgb(255, 0, 0), rgb(0, 0, 255))",
    ),
    (
        "background-image",
        "radial-gradient(circle 10px at center, red, blue)",
        "radial-gradient(circle 10px at center center, rgb(255, 0, 0), rgb(0, 0, 255))",
    ),
    (
        "background-image",
        "radial-gradient(10px 20px, red, blue)",
        "radial-gradient(10px 20px, rgb(255, 0, 0), rgb(0, 0, 255))",
    ),
    (
        "background-image",
        "conic-gradient(red 0deg 30deg, blue 30deg 60deg)",
        "conic-gradient(rgb(255, 0, 0) 0deg 30deg, rgb(0, 0, 255) 30deg 60deg)",
    ),
    ("background-position", "left", "left center"),
    ("background-position", "top left", "left top"),
    ("background-position", "10px top", "10px top"),
    ("background-position", "right 10px bottom 2em", "right 10px bottom 2em"),
    ("background-position", "left 10px top, center", "left 10px top, center center"),
    ("background-size", "10px", "10px"),
    ("background-size", "auto 50%", "auto 50%"),
    ("background-size", "cover, 10px auto", "cover, 10px"),
    ("background-repeat", "repeat-x", "repeat-x"),
    ("background-repeat", "repeat-y, no-repeat space", "repeat-y, no-repeat space"),
    ("background-attachment", "fixed, local", "fixed, local"),
    ("background-origin", "content-box", "content-box"),
    ("background-clip", "text", "text"),
    ("list-style-image", "none", "none"),
    ("list-style-image", "url(a.png)", 'url("a.png")'),
    (
        "list-style-image",
        "linear-gradient(red, blue)",
        "linear-gradient(rgb(255, 0, 0), rgb(0, 0, 255))",
    ),
    ("object-fit", "contain", "contain"),
    ("object-position", "right 10px bottom 2em", "right 10px bottom 2em"),
    # Roadmap step 9d: transforms and the remaining common properties.
    ("transform", "none", "none"),
    (
        "transform",
        "TRANSLATEX(1px) rotate(0.5turn) scale(2, 50%)",
        "translatex(1px) rotate(0.5turn) scale(2, 50%)",
    ),
    (
        "transform",
        "translate3d(1px, 2%, 3px) rotate3d(1, 2, 3, 30deg)",
        "translate3d(1px, 2%, 3px) rotate3d(1, 2, 3, 30deg)",
    ),
    ("transform", "perspective(none)", "perspective(none)"),
    ("transform-origin", "left", "left center"),
    ("transform-origin", "right top 2em", "right top 2em"),
    ("transform-origin", "50% 25% 5px", "50% 25% 5px"),
    ("transform-box", "content-box", "content-box"),
    ("transform-style", "preserve-3d", "preserve-3d"),
    ("backface-visibility", "hidden", "hidden"),
    ("perspective", "none", "none"),
    ("perspective", "1000px", "1000px"),
    ("perspective-origin", "right 10px bottom 2em", "right 10px bottom 2em"),
    ("translate", "10px", "10px"),
    ("translate", "10% 20px", "10% 20px"),
    ("translate", "10px 20px 5px", "10px 20px 5px"),
    ("rotate", "z 30deg", "30deg"),
    ("rotate", "x 45deg", "x 45deg"),
    ("rotate", "1 2 3 0.5turn", "1 2 3 0.5turn"),
    # Only a positive principal axis folds: a negative one turns the other
    # way and a zero vector is no rotation, so both keep their numbers.
    ("rotate", "0 0 2 30deg", "30deg"),
    ("rotate", "0 0 -1 30deg", "0 0 -1 30deg"),
    ("rotate", "-1 0 0 30deg", "-1 0 0 30deg"),
    ("rotate", "0 -0.5 0 30deg", "0 -0.5 0 30deg"),
    ("rotate", "0 0 0 30deg", "0 0 0 30deg"),
    ("scale", "2", "2"),
    ("scale", "50%", "50%"),
    ("scale", "1 2", "1 2"),
    ("scale", "1 2 3", "1 2 3"),
    ("word-break", "break-word", "break-word"),
    ("overflow-wrap", "anywhere", "anywhere"),
    ("hyphens", "auto", "auto"),
    ("tab-size", "3", "3"),
    ("tab-size", "2em", "2em"),
    ("text-overflow", "clip", "clip"),
    ("text-overflow", "'...' ellipsis", '"..." ellipsis'),
    ("text-overflow", "fade(10px) fade", "fade(10px) fade"),
    ("direction", "rtl", "rtl"),
    ("unicode-bidi", "isolate-override", "isolate-override"),
    ("writing-mode", "vertical-rl", "vertical-rl"),
    ("user-select", "contain", "contain"),
    ("resize", "block", "block"),
    ("caret-color", "auto", "auto"),
    ("caret-color", "red auto", "rgb(255, 0, 0) auto"),
    ("accent-color", "transparent", "rgba(0, 0, 0, 0)"),
    ("appearance", "base-select", "base-select"),
    ("touch-action", "pan-y pan-left", "pan-left pan-y"),
    ("table-layout", "fixed", "fixed"),
    ("empty-cells", "hide", "hide"),
    ("isolation", "isolate", "isolate"),
    ("mix-blend-mode", "plus-lighter", "plus-lighter"),
    ("aspect-ratio", "16/9", "16 / 9"),
    ("aspect-ratio", "auto 4/3", "auto 4 / 3"),
    ("will-change", "scroll-position, transform", "scroll-position, transform"),
    # Roadmap step 9e: transitions and animations.
    ("transition-property", "opacity, TRANSFORM", "opacity, TRANSFORM"),
    ("transition-property", "ALL", "all"),
    ("transition-duration", "1s, 200ms", "1s, 200ms"),
    ("transition-duration", "calc(1s + 200ms)", "calc(1.2s)"),
    ("transition-timing-function", "ease, step-end", "ease, steps(1)"),
    (
        "transition-timing-function",
        "cubic-bezier(0.1, 0.2, 0.8, 0.9)",
        "cubic-bezier(0.1, 0.2, 0.8, 0.9)",
    ),
    ("transition-timing-function", "steps(4, jump-start)", "steps(4, jump-start)"),
    (
        "transition-timing-function",
        "linear(0, 0.25 25% 75%, 1)",
        "linear(0, 0.25 25%, 0.25 75%, 1)",
    ),
    (
        "transition-timing-function",
        "linear(0 20%, 0.5 10%, 1)",
        "linear(0 20%, 0.5 20%, 1)",
    ),
    ("transition-delay", "-1s, 0s", "-1s, 0s"),
    ("transition-behavior", "NORMAL, allow-discrete", "normal, allow-discrete"),
    ("animation-name", "none, slide, 'my name'", 'none, slide, "my name"'),
    ("animation-name", '"initial", "none"', '"initial", "none"'),
    ("animation-duration", "auto, 2s", "auto, 2s"),
    ("animation-timing-function", "ease, step-start", "ease, steps(1, start)"),
    ("animation-delay", "1s", "1s"),
    ("animation-iteration-count", "infinite, calc(5 / 2), 0", "infinite, calc(2.5), 0"),
    ("animation-direction", "alternate-reverse", "alternate-reverse"),
    ("animation-fill-mode", "both", "both"),
    ("animation-play-state", "paused", "paused"),
    ("animation-composition", "add", "add"),
    # Roadmap step 9f: grid layout.
    ("grid-template-columns", "none", "none"),
    ("grid-template-columns", "1fr 2fr", "1fr 2fr"),
    (
        "grid-template-columns",
        "[a b] 100px [c] repeat(2, [d] 1fr)",
        "[a b] 100px [c] repeat(2, [d] 1fr)",
    ),
    ("grid-template-columns", "[] 10px []", "10px"),
    (
        "grid-template-columns",
        "minmax(10px, 1fr) fit-content(50%)",
        "minmax(10px, 1fr) fit-content(50%)",
    ),
    ("grid-template-columns", "subgrid", "subgrid"),
    (
        "grid-template-columns",
        "subgrid [] [a] repeat(auto-fill, [b])",
        "subgrid [] [a] repeat(auto-fill, [b])",
    ),
    ("grid-template-rows", "0 0px 0fr", "0px 0px 0fr"),
    ("grid-template-areas", "none", "none"),
    ("grid-template-areas", "'a  a'  'b  ....'", '"a a" "b ."'),
    ("grid-auto-columns", "auto", "auto"),
    (
        "grid-auto-columns",
        "100px 1fr minmax(10px, auto)",
        "100px 1fr minmax(10px, auto)",
    ),
    ("grid-auto-rows", "fit-content(20px)", "fit-content(20px)"),
    ("grid-auto-flow", "row", "row"),
    ("grid-auto-flow", "row dense", "dense"),
    ("grid-auto-flow", "dense column", "column dense"),
    ("grid-row-start", "auto", "auto"),
    ("grid-row-start", "header", "header"),
    ("grid-row-start", "2 header", "2 header"),
    ("grid-row-start", "header 2", "2 header"),
    ("grid-row-start", "span 1 header", "span header"),
    ("grid-row-start", "header 2 span", "span 2 header"),
    ("--x", "red green", "red green"),
    ("--x", " 12px ", "12px"),
    ("--x", "inherit", "inherit"),
]


@pytest.mark.parametrize(("name", "text", "expected"), SPECIFIED)
def test_serialize_specified(name, text, expected):
    parsed = properties.parse_declaration(name, text)
    if name in properties.SHORTHANDS:
        assert serialize.serialize_shorthand(name, parsed) == expected
    else:
        assert serialize.serialize_specified(name, parsed[name]) == expected


@pytest.mark.parametrize(("name", "text", "expected"), SPECIFIED)
def test_specified_round_trip(name, text, expected):
    if name.startswith("--"):
        return  # parse_declaration of a custom name is covered below
    parsed = properties.parse_declaration(name, text)
    if name in properties.SHORTHANDS:
        out = serialize.serialize_shorthand(name, parsed)
        assert properties.parse_declaration(name, out) == parsed, (name, out)
        return
    out, again = _round_trip(name, parsed[name])
    assert again is not None, (name, out)
    assert _equal_values(parsed[name], again[name]), (name, out)


def test_custom_property_round_trip():
    for text in ("red green", " 12px ", "a{b:c}d", "url(x)y", "inherit"):
        parsed = properties.parse_declaration("--x", text)
        out = serialize.serialize_specified("--x", parsed["--x"])
        again = properties.parse_declaration("--x", out)
        assert again is not None
        if isinstance(parsed["--x"], str):
            assert again["--x"] == parsed["--x"]
        else:
            assert parser.source_text(again["--x"]) == parser.source_text(parsed["--x"])


def test_shorthand_sourced_pending_serializes_as_empty():
    parsed = properties.parse_declaration("margin", "var(--m)")
    for name in parsed:
        assert serialize.serialize_specified(name, parsed[name]) == ""


def test_unknown_property_raises():
    with pytest.raises(ValueError, match="unknown property"):
        serialize.serialize_specified("nosuch", "red")
    with pytest.raises(ValueError, match="unknown property"):
        serialize.serialize_specified("margin", "1px")


# -- The randomized round trip -----------------------------------------------------


_UNITS = (
    "px",
    "cm",
    "mm",
    "q",
    "in",
    "pt",
    "pc",
    "em",
    "rem",
    "ex",
    "ch",
    "vw",
    "vh",
    "vmin",
    "vmax",
)
_NUMBERS = ("0", "1", "2", "0.5", "1.5", "-1", "-2.5", "10", "3.25", "1000", "12")
_KEYWORDS = (
    "auto",
    "none",
    "visible",
    "hidden",
    "solid",
    "dotted",
    "wavy",
    "underline",
    "medium",
    "thin",
    "thick",
    "italic",
    "oblique",
    "bold",
    "normal",
    "separate",
    "collapse",
    "outside",
    "inside",
    "disc",
    "circle",
    "top",
    "bottom",
    "baseline",
    "sub",
    "super",
    "middle",
    "block",
    "inline",
    "static",
    "left",
    "uppercase",
    "nowrap",
    "pre-wrap",
    "large",
    "larger",
    "start",
    "inline-start",
    "inline-end",
    "inherit",
    "unset",
    "revert",
    "revert-layer",
    "initial",
    # Roadmap step 9b: the background, image and list-style keywords.
    "cover",
    "contain",
    "fill",
    "scale-down",
    "repeat",
    "no-repeat",
    "space",
    "round",
    "scroll",
    "fixed",
    "local",
    "border-box",
    "padding-box",
    "content-box",
    "text",
)
_COLORS = (
    "red",
    "#abc",
    "#a0b1c2",
    "#a0b1c280",
    "rgb(1, 2, 3)",
    "rgba(1, 2, 3, 0.5)",
    "hsl(120 50% 50%)",
    "currentcolor",
    "transparent",
    "CanvasText",
    # Roadmap step 9c: the modern color functions and color-mix().
    "lab(50% 20 -30)",
    "lch(50% 40 200)",
    "oklab(50% -0.1 0.1)",
    "oklch(50% 0.1 200)",
    "hwb(120 20% 30%)",
    "color(display-p3 1 0.5 0 / 0.5)",
    "color(srgb none 0 0)",
    "color-mix(in srgb, red, blue)",
    "color-mix(in oklch longer hue, red, blue)",
)
_FAMILIES = (
    "Arial",
    "Times New Roman",
    "'New Century Schoolbook'",
    "serif",
    "sans-serif",
    '"21st Century"',
    "system-ui",
    "'Ahem!'",
)


def _length(rng):
    return f"{rng.choice(_NUMBERS)}{rng.choice(_UNITS)}"


def _percent(rng):
    return f"{rng.choice(_NUMBERS)}%"


def _math_lp(rng):
    left = f"{rng.choice(_NUMBERS)}{rng.choice(_UNITS)}"
    right = f"{rng.choice(_NUMBERS)}%"
    shape = rng.randrange(4)
    if shape == 0:
        return f"calc({left} + {right})"
    if shape == 1:
        return f"calc({left} * {rng.choice(('2', '0.5'))})"
    if shape == 2:
        return f"min({left}, {right})"
    return f"max({right}, {left})"


def _math_number(rng):
    first, second = rng.choice(_NUMBERS), rng.choice(_NUMBERS)
    shape = rng.randrange(3)
    if shape == 0:
        return f"calc({first} + {second})"
    if shape == 1:
        return f"min({first}, {second})"
    return f"clamp({first}, {second}, {min(first, second)})"


def _family(rng):
    return ", ".join(rng.sample(_FAMILIES, rng.randrange(1, 4)))


def _var(rng):
    return rng.choice(("var(--gap)", "var(--gap, 10px)", "var(--c, red)"))


def _custom(rng):
    return rng.choice(("12px", "red green", "a, b", "1 2 3", "solid"))


_IMAGES = (
    "url(a.png)",
    'url("b.svg")',
    "linear-gradient(red, blue)",
    "repeating-linear-gradient(45deg, red 10%, blue)",
    "radial-gradient(circle at center, red, blue)",
    "conic-gradient(from 45deg at right 10px bottom 2em, red 0deg, blue 90deg)",
    "linear-gradient(calc(45deg + 10deg), red, blue)",
)
_POSITIONS = (
    "left",
    "10px 20px",
    "right 10px bottom 2em",
    "50% top",
    "left 10px top",
)
_BG_SIZES = ("auto", "cover", "contain", "10px", "auto 50%", "10px 20px")
_REPEATS = ("repeat", "repeat-x", "repeat-y", "no-repeat space", "space round")
_BOXES = ("border-box", "padding-box", "content-box")
_ATTACHMENTS = ("scroll", "fixed", "local")


_TRANSFORMS = (
    "translateX(1px)",
    "translate(10px, 20%)",
    "translate3d(1px, 2%, 3px)",
    "scale(2, 50%)",
    "scale3d(1, 2, 3)",
    "rotate(30deg)",
    "rotate3d(1, 2, 3, 0.5turn)",
    "skew(10deg, 20deg)",
    "matrix(1, 0, 0, 1, 10, 20)",
    "matrix3d(1,0,0,0,0,1,0,0,0,0,1,0,0,0,0,1)",
    "perspective(100px)",
    "translateX(calc(1px + 2%)) rotate(calc(10deg + 5deg))",
    "translateX(1px) translateY(2px) scale(3)",
)
_TRANSFORM_ORIGINS = (
    "left",
    "10px 20px",
    "center bottom",
    "right top 2em",
    "50% 25% 5px",
)
_TRANSLATES = ("10px", "10% 20px", "10px 20px 5px", "calc(1px + 2%)")
_ROTATES = ("30deg", "x 45deg", "0 0 1 0.5turn", "1 1 0 30deg")
_SCALES = ("2", "50%", "1 2", "1 2 3", "50% 2")
_ASPECT_RATIOS = ("auto", "16/9", "auto 4/3", "4/3 auto", "calc(16/9)")
_TEXT_OVERFLOWS = (
    "clip",
    "ellipsis",
    "clip ellipsis",
    "'...'",
    "fade",
    "fade(10px) '...'",
)
_WILL_CHANGES = ("auto", "transform", "scroll-position, contents", "transform, opacity")
_TAB_SIZES = ("3", "0", "2em", "calc(1 + 2)", "calc(2em * 2)")


_CATEGORY_PROBES = (
    ("length", "10px", _length),
    ("percentage", "50%", _percent),
    ("number", "2", lambda rng: rng.choice(_NUMBERS)),
    ("color", "red", lambda rng: rng.choice(_COLORS)),
    ("math-lp", "calc(1px + 2%)", _math_lp),
    ("math-number", "calc(1 + 2)", _math_number),
    ("var", "var(--gap, 4px)", _var),
    ("family", "Arial, serif", _family),
    ("spacing", "1px 2px", lambda rng: f"{_length(rng)} {_length(rng)}"),
    (
        "line",
        "underline",
        lambda rng: " ".join(
            rng.sample(("underline", "overline", "line-through"), rng.randrange(1, 4))
        ),
    ),
    ("image", "url(a.png)", lambda rng: rng.choice(_IMAGES)),
    ("position", "left top", lambda rng: rng.choice(_POSITIONS)),
    ("bg-size", "cover", lambda rng: rng.choice(_BG_SIZES)),
    ("repeat", "repeat", lambda rng: rng.choice(_REPEATS)),
    ("visual-box", "border-box", lambda rng: rng.choice(_BOXES)),
    ("attachment", "scroll", lambda rng: rng.choice(_ATTACHMENTS)),
    # Roadmap step 9d: transforms and the remaining common properties.
    ("transform", "translateX(1px)", lambda rng: rng.choice(_TRANSFORMS)),
    (
        "transform-origin",
        "10px 20px",
        lambda rng: rng.choice(_TRANSFORM_ORIGINS),
    ),
    ("translate", "10px", lambda rng: rng.choice(_TRANSLATES)),
    ("rotate", "30deg", lambda rng: rng.choice(_ROTATES)),
    ("scale", "2", lambda rng: rng.choice(_SCALES)),
    ("aspect-ratio", "16/9", lambda rng: rng.choice(_ASPECT_RATIOS)),
    ("text-overflow", "ellipsis", lambda rng: rng.choice(_TEXT_OVERFLOWS)),
    ("will-change", "transform", lambda rng: rng.choice(_WILL_CHANGES)),
    ("tab-size", "2", lambda rng: rng.choice(_TAB_SIZES)),
    (
        "touch-action",
        "pan-x pan-y",
        lambda rng: rng.choice(
            ("auto", "none", "pan-x", "pan-left pan-y", "manipulation")
        ),
    ),
    # Roadmap step 9e: transitions and animations.
    (
        "time",
        "1s",
        lambda rng: rng.choice(
            ("0s", "1s", "200ms", "-1.5s", "calc(1s + 200ms)", "calc(1s / 4)")
        ),
    ),
    (
        "easing",
        "ease",
        lambda rng: rng.choice(
            (
                "linear",
                "ease-in-out",
                "step-start",
                "step-end",
                "cubic-bezier(0.1, 0.2, 0.8, 0.9)",
                "cubic-bezier(0, -2, 1, 3)",
                "steps(2, jump-none)",
                "steps(4, start)",
                "linear(0, 0.5 25% 75%, 1)",
            )
        ),
    ),
    ("ident", "opacity", lambda rng: rng.choice(("opacity", "transform", "--x"))),
    (
        "keyframes-name",
        "slide",
        lambda rng: rng.choice(("slide", "Slide", "my-name", "'my name'")),
    ),
    (
        "animation-play-state",
        "running",
        lambda rng: rng.choice(("running", "paused")),
    ),
    (
        "animation-composition",
        "replace",
        lambda rng: rng.choice(("replace", "add", "accumulate")),
    ),
    (
        "transition-behavior",
        "allow-discrete",
        lambda rng: rng.choice(("normal", "allow-discrete")),
    ),
    (
        "grid-template-columns",
        "1fr",
        lambda rng: rng.choice(
            (
                "none",
                "1fr 2fr",
                f"[a] {_length(rng)} [b]",
                f"minmax({_length(rng)}, 1fr)",
                f"fit-content({rng.choice((_length, _percent))(rng)})",
                "repeat(2, [x] 1fr)",
                "repeat(auto-fill, 50px)",
                "subgrid [] [a] repeat(auto-fill, [b])",
            )
        ),
    ),
    (
        "grid-template-areas",
        "'a'",
        lambda rng: rng.choice(
            (
                "none",
                '"a a" "b ."',
                '"head" "main"',
            )
        ),
    ),
    (
        "grid-auto-columns",
        "10px",
        lambda rng: rng.choice(
            (
                "auto",
                "1fr 2fr",
                f"minmax({_length(rng)}, 1fr)",
                f"fit-content({rng.choice((_length, _percent))(rng)})",
            )
        ),
    ),
    (
        "grid-auto-flow",
        "column",
        lambda rng: rng.choice(("row", "column", "dense", "row dense", "column dense")),
    ),
    (
        "grid-row-start",
        "span 2",
        lambda rng: rng.choice(
            (
                "auto",
                "1",
                "-2",
                "header",
                "2 header",
                "span 2",
                "span header",
                "span 2 header",
            )
        ),
    ),
    # Roadmap step 9h: filters, counters and font longhands.
    (
        "filter",
        "blur(1px)",
        lambda rng: rng.choice(
            (
                "none",
                "blur()",
                f"blur({_length(rng)})",
                "brightness(150%)",
                "contrast(0.5)",
                "grayscale(50%)",
                "hue-rotate(90deg)",
                "invert()",
                "opacity(0.8)",
                "saturate(200%)",
                "sepia(0.25)",
                "drop-shadow(1px 2px 3px red)",
                "url(#f) blur(2px)",
            )
        ),
    ),
    (
        "counter-reset",
        "reversed(section)",
        lambda rng: rng.choice(
            ("none", "section", "section 2", "reversed(item)", "reversed(item) 5 a 1")
        ),
    ),
    (
        "counter-pairs",
        "section 2",
        lambda rng: rng.choice(("none", "section", "section 2", "a 1 b -2")),
    ),
    (
        "content-9h",
        "counter(c)",
        lambda rng: rng.choice(
            (
                "counter(c)",
                "counter(c, upper-roman)",
                'counters(c, ".")',
                'counters(c, ".", lower-alpha)',
                "url(a.png)",
                '"x" / "alt"',
                'url(a.png) / "icon" counter(c)',
            )
        ),
    ),
    (
        "list-style-string",
        '"- "',
        lambda rng: rng.choice(('"- "', '"★"', "disc", "none")),
    ),
    (
        "font-variant-ligatures",
        "common-ligatures",
        lambda rng: rng.choice(
            (
                "normal",
                "none",
                "common-ligatures",
                "no-common-ligatures contextual",
                "discretionary-ligatures no-historical-ligatures",
            )
        ),
    ),
    (
        "font-variant-position",
        "sub",
        lambda rng: rng.choice(("normal", "sub", "super")),
    ),
    (
        "font-variant-numeric",
        "tabular-nums",
        lambda rng: rng.choice(
            (
                "normal",
                "lining-nums tabular-nums",
                "oldstyle-nums diagonal-fractions ordinal slashed-zero",
            )
        ),
    ),
    (
        "font-variant-east-asian",
        "jis78",
        lambda rng: rng.choice(
            ("normal", "jis78", "simplified proportional-width ruby")
        ),
    ),
    (
        "font-variant-alternates",
        "historical-forms",
        lambda rng: rng.choice(
            (
                "normal",
                "historical-forms",
                "stylistic(alt1) styleset(a, b) swash(fancy)",
            )
        ),
    ),
    (
        "font-variant-emoji",
        "emoji",
        lambda rng: rng.choice(("normal", "text", "emoji", "unicode")),
    ),
    (
        "font-feature-settings",
        '"liga" 1',
        lambda rng: rng.choice(("normal", '"liga"', '"smcp" 0, "kern" 2')),
    ),
    (
        "font-variation-settings",
        '"wght" 700',
        lambda rng: rng.choice(("normal", '"wght" 700', '"slnt" -12.5, "opsz" 16')),
    ),
    (
        "font-synthesis-style",
        "oblique-only",
        lambda rng: rng.choice(("auto", "none", "oblique-only")),
    ),
    (
        "font-size-adjust",
        "cap-height 0.5",
        lambda rng: rng.choice(("none", "0.5", "cap-height 0.5", "ch-width from-font")),
    ),
    (
        "font-language-override",
        '"ENG"',
        lambda rng: rng.choice(("normal", '"ENG"', '"SRB "', '"normal"')),
    ),
    (
        "font-palette",
        "--my-palette",
        lambda rng: rng.choice(("normal", "light", "dark", "--my-palette")),
    ),
    # Roadmap step 9i: overflow/scroll, clip-path/shapes, masks.
    (
        "overflow-clip-margin",
        "border-box 4px",
        lambda rng: rng.choice(
            ("0px", "content-box", f"padding-box {_length(rng)}", "border-box 4px")
        ),
    ),
    (
        "scroll-snap-type",
        "x mandatory",
        lambda rng: rng.choice(("none", "x", "y mandatory", "both proximity")),
    ),
    (
        "scroll-snap-align",
        "start center",
        lambda rng: rng.choice(("none", "start", "center end", "start end")),
    ),
    (
        "scrollbar-gutter",
        "stable both-edges",
        lambda rng: rng.choice(("auto", "stable", "stable both-edges")),
    ),
    (
        "scrollbar-color",
        "red blue",
        lambda rng: rng.choice(
            ("auto", f"{rng.choice(_COLORS)} {rng.choice(_COLORS)}")
        ),
    ),
    (
        "scroll-behavior",
        "smooth",
        lambda rng: rng.choice(("auto", "smooth")),
    ),
    (
        "scroll-snap-stop",
        "always",
        lambda rng: rng.choice(("normal", "always")),
    ),
    (
        "overscroll-behavior",
        "chain",
        lambda rng: rng.choice(("auto", "contain", "none", "chain")),
    ),
    (
        "scrollbar-width",
        "thin",
        lambda rng: rng.choice(("auto", "thin", "none")),
    ),
    (
        "text-orientation",
        "upright",
        lambda rng: rng.choice(("mixed", "upright", "sideways")),
    ),
    (
        "basic-shape",
        "inset(10px)",
        lambda rng: rng.choice(
            (
                "inset(10px 20px round 4px)",
                "circle(50% at left 10px top 20px)",
                "ellipse(10px 20px at center)",
                "polygon(evenodd, 0px 0px, 100% 0px, 50% 100%)",
                'path("M 0 0 L 10 10 Z")',
                "rect(10px auto 20px 5px)",
                "xywh(10% 20% 30% 40%)",
                "border-box",
                "inset(4px) padding-box",
            )
        ),
    ),
    (
        "mask-mode",
        "alpha",
        lambda rng: rng.choice(
            ("alpha", "luminance", "match-source", "alpha, luminance")
        ),
    ),
    (
        "mask-clip",
        "no-clip",
        lambda rng: rng.choice(("border-box", "no-clip", "content-box, view-box")),
    ),
    (
        "mask-origin",
        "fill-box",
        lambda rng: rng.choice(("border-box", "padding-box", "fill-box, stroke-box")),
    ),
    (
        "mask-composite",
        "intersect",
        lambda rng: rng.choice(("add", "subtract", "intersect, exclude")),
    ),
    (
        "mask-type",
        "alpha",
        lambda rng: rng.choice(("luminance", "alpha")),
    ),
)


def _categories():
    """The categories that can parse for each longhand, probed once."""
    table = {}
    for name in properties.LONGHANDS:
        found = []
        for _kind, probe, generate in _CATEGORY_PROBES:
            if properties.parse_declaration(name, probe) is not None:
                found.append(generate)
        keywords = [
            keyword
            for keyword in _KEYWORDS
            if properties.parse_declaration(name, keyword) is not None
        ]
        if keywords:
            found.append(lambda rng, keywords=keywords: rng.choice(keywords))
        table[name] = found
    return table


_CATEGORIES = _categories()


@pytest.mark.parametrize("seed", range(300))
def test_specified_round_trip_random(seed):
    """Every longhand round-trips over values built from its grammar
    pieces: lengths with every unit, percentages, keywords, colors, math
    functions and ``var()``."""
    rng = random.Random(seed * 7919 + 13)
    for name, generators in _CATEGORIES.items():
        assert generators, name
        text = rng.choice(generators)(rng)
        parsed = properties.parse_declaration(name, text)
        if parsed is None:
            continue
        out, again = _round_trip(name, parsed[name])
        assert again is not None, (name, text, out)
        assert _equal_values(parsed[name], again[name]), (name, text, out)
        # Idempotence: serializing the parsed serialization changes nothing.
        assert serialize.serialize_specified(name, again[name]) == out


@pytest.mark.parametrize("seed", range(50))
def test_custom_property_round_trip_random(seed):
    rng = random.Random(seed)
    for _ in range(20):
        text = _custom(rng)
        parsed = properties.parse_declaration("--x", text)
        out = serialize.serialize_specified("--x", parsed["--x"])
        again = properties.parse_declaration("--x", out)
        assert parser.source_text(again["--x"]) == parser.source_text(parsed["--x"])
        assert serialize.serialize_specified("--x", again["--x"]) == out


def test_user_agent_sheet_longhands_round_trip():
    sheet = css.default_stylesheet()
    seen = 0
    for rule in sheet.style_rules():
        for declaration in rule.longhands:
            text = serialize.serialize_specified(declaration.name, declaration.value)
            parsed = properties.parse_user_agent_declaration(declaration.name, text)
            assert parsed is not None, (declaration.name, text)
            assert _equal_values(parsed[declaration.name], declaration.value), (
                declaration.name,
                text,
            )
            assert (
                serialize.serialize_specified(
                    declaration.name, parsed[declaration.name]
                )
                == text
            )
            seen += 1
    assert seen > 200


# -- Computed values ---------------------------------------------------------------


def _computed(sheet, html="<p>x</p>"):
    document = parse(html)
    resolver = css.StyleResolver(user_agent=(), author=css.parse_stylesheet(sheet))
    return resolver.computed_style(document.query_selector("p"))


@pytest.mark.parametrize(
    ("sheet", "name", "expected"),
    [
        ("p { width: 50% }", "width", "50%"),
        ("p { width: calc(100% - 38px) }", "width", "calc(100% - 38px)"),
        ("p { margin-top: 10px }", "margin-top", "10px"),
        ("p { margin-top: 1e300em }", "margin-top", "1.6e+301px"),
        ("p { line-height: 1.5 }", "line-height", "1.5"),
        ("p { line-height: 20px }", "line-height", "20px"),
        ("p { line-height: 150% }", "line-height", "24px"),
        ("p { line-height: normal }", "line-height", "normal"),
        ("p { font-weight: bold }", "font-weight", "700"),
        ("p { font-weight: 400.5 }", "font-weight", "400.5"),
        ("p { color: currentcolor }", "color", "rgb(0, 0, 0)"),
        ("p { font-family: serif }", "font-family", "serif"),
        (
            "p { font-family: 'Times New Roman', monospace }",
            "font-family",
            "Times New Roman, monospace",
        ),
        ("p { border-spacing: 2px 3px }", "border-spacing", "2px 3px"),
        ("p { border-spacing: 0 }", "border-spacing", "0px"),
        ("p { max-width: min(50%, 200px) }", "max-width", "min(50%, 200px)"),
        ("p { text-decoration-line: none }", "text-decoration-line", "none"),
        ("p { font-size: 2em }", "font-size", "32px"),
        # content: a list keeps its strings and quote keywords, and attr()
        # has become the attribute's text (the empty string when missing).
        ("p { content: 'x' }", "content", '"x"'),
        (
            'p { content: "a" open-quote attr(data-x) }',
            "content",
            '"a" open-quote ""',
        ),
        ("p { quotes: '«' '»' }", "quotes", '"«" "»"'),
        # Roadmap step 9a: the common properties.
        ("p { opacity: 50% }", "opacity", "0.5"),
        ("p { opacity: 3 }", "opacity", "1"),
        ("p { z-index: 5 }", "z-index", "5"),
        ("p { z-index: calc(1.5) }", "z-index", "2"),
        ("p { order: -2 }", "order", "-2"),
        ("p { cursor: url(a.png) 2 3, pointer }", "cursor", "url(a.png) 2 3, pointer"),
        ("p { outline: 2px solid red }", "outline-width", "2px"),
        ("p { outline: 2px none }", "outline-width", "0px"),
        ("p { outline-offset: 3px }", "outline-offset", "3px"),
        ("p { font-width: condensed }", "font-width", "75%"),
        ("p { flex-grow: 2 }", "flex-grow", "2"),
        ("p { flex: 1 }", "flex-basis", "0px"),
        ("p { row-gap: thin }", "row-gap", "1px"),
        ("p { gap: 1px 2em }", "column-gap", "32px"),
        ("p { align-content: first baseline }", "align-content", "baseline"),
        ("p { align-content: last baseline }", "align-content", "last baseline"),
        ("p { justify-items: left legacy }", "justify-items", "legacy left"),
        # The stretch items.
        ("p { box-shadow: 1px 2px 1em }", "box-shadow", "rgb(0, 0, 0) 1px 2px 16px"),
        ("p { border-top-left-radius: 2em 10% }", "border-top-left-radius", "32px 10%"),
        ("p { border-radius: 4em }", "border-bottom-right-radius", "64px"),
        ("p { text-shadow: red 1px 2px }", "text-shadow", "rgb(255, 0, 0) 1px 2px"),
        # Roadmap step 9b: images, gradients and the full background.
        ("p { background-image: url(a.png) }", "background-image", 'url("a.png")'),
        ("p { background-image: none, url(b) }", "background-image", 'none, url("b")'),
        (
            (
                "p { color: red; background-image:"
                " linear-gradient(0.25turn, currentcolor 10%, blue 2em) }"
            ),
            "background-image",
            "linear-gradient(90deg, rgb(255, 0, 0) 10%, rgb(0, 0, 255) 32px)",
        ),
        (
            (
                "p { background-image:"
                " conic-gradient(from 0.5turn at right 10px bottom 2em, red 90deg,"
                " blue 50%) }"
            ),
            "background-image",
            (
                "conic-gradient(from 180deg at calc(100% - 10px)"
                " calc(100% - 32px), rgb(255, 0, 0) 90deg, rgb(0, 0, 255) 50%)"
            ),
        ),
        (
            "p { background-position: left top, right 10px bottom 2em, 50% 25% }",
            "background-position",
            "0% 0%, calc(100% - 10px) calc(100% - 32px), 50% 25%",
        ),
        (
            "p { background-size: cover, 2em 50%, auto 10% }",
            "background-size",
            "cover, 32px 50%, auto 10%",
        ),
        (
            "p { background-repeat: repeat-x, no-repeat space }",
            "background-repeat",
            "repeat-x, no-repeat space",
        ),
        (
            "p { background-attachment: fixed, local }",
            "background-attachment",
            "fixed, local",
        ),
        ("p { background-origin: content-box }", "background-origin", "content-box"),
        ("p { background-clip: text }", "background-clip", "text"),
        ("p { object-fit: scale-down }", "object-fit", "scale-down"),
        (
            "p { object-position: right 10px bottom 2em }",
            "object-position",
            "calc(100% - 10px) calc(100% - 32px)",
        ),
        (
            "p { list-style-image: linear-gradient(red, blue) }",
            "list-style-image",
            "linear-gradient(rgb(255, 0, 0), rgb(0, 0, 255))",
        ),
        # Roadmap step 9d: transforms and the remaining common properties.
        (
            "p { transform: translateX(2em) rotate(0.5turn) scale(2, 50%) }",
            "transform",
            "translatex(32px) rotate(180deg) scale(2, 50%)",
        ),
        (
            "p { transform: matrix(calc(1 + 1), 0, 0, 1, 2, 0) }",
            "transform",
            "matrix(2, 0, 0, 1, 2, 0)",
        ),
        (
            "p { transform-origin: left top 5px }",
            "transform-origin",
            "0% 0% 5px",
        ),
        (
            "p { perspective-origin: right 10px bottom 2em }",
            "perspective-origin",
            "calc(100% - 10px) calc(100% - 32px)",
        ),
        ("p { perspective: 2em }", "perspective", "32px"),
        ("p { translate: 10% 2em 5px }", "translate", "10% 32px 5px"),
        ("p { rotate: 0 0 2 0.5turn }", "rotate", "180deg"),
        ("p { scale: 50% 2 3 }", "scale", "0.5 2 3"),
        ("p { tab-size: 3 }", "tab-size", "3"),
        ("p { tab-size: 2em }", "tab-size", "32px"),
        (
            "p { text-overflow: fade(2em) ellipsis }",
            "text-overflow",
            "fade(32px) ellipsis",
        ),
        (
            "p { caret-color: red auto; color: blue }",
            "caret-color",
            "rgb(255, 0, 0) auto",
        ),
        (
            "p { accent-color: currentcolor; color: blue }",
            "accent-color",
            "rgb(0, 0, 255)",
        ),
        ("p { aspect-ratio: auto 4/3 }", "aspect-ratio", "auto 4 / 3"),
        ("p { touch-action: pan-y pan-left }", "touch-action", "pan-left pan-y"),
        (
            (
                "p { background-image: conic-gradient(red calc(50% + 10deg),"
                " blue calc(50%)) }"
            ),
            "background-image",
            ("conic-gradient(rgb(255, 0, 0) 190deg, rgb(0, 0, 255) 50%)"),
        ),
    ],
)
def test_serialize_computed(sheet, name, expected):
    style = _computed(sheet)
    if name == "background-position":
        # A shorthand since step 11a: join its two computed longhands.
        value = tuple(
            values.Position(x, y)
            for x, y in zip(
                style["background-position-x"],
                style["background-position-y"],
                strict=True,
            )
        )
        assert serialize.serialize_computed("mask-position", value) == expected
        return
    assert serialize.serialize_computed(name, style[name]) == expected


def test_serialize_computed_custom_property_uses_the_comment_rule():
    style = _computed("p { --a: 4px; --x: var(--a)5 }")
    assert serialize.serialize_computed("--x", style["--x"]) == "4px/**/5"
    assert serialize.serialize_computed("--a", style["--a"]) == "4px"


def test_serialize_computed_never_prints_unbounded_numbers():
    style = _computed("p { margin-top: 1e300em; width: calc(infinity% * 1px) }")
    for name in ("margin-top", "width"):
        text = serialize.serialize_computed(name, style[name])
        assert "inf" not in text
        assert "nan" not in text


# -- The CSS Syntax 3 comment rule --------------------------------------------------


@pytest.mark.parametrize(
    ("first", "second", "comment"),
    [
        ("foo", "bar", True),
        ("foo", "12", True),
        ("foo", "12px", True),
        ("foo", "12%", True),
        ("foo", "-", True),
        ("foo", "-->", True),
        ("foo", "bar()", True),
        ("foo", "url(x)", True),
        ("12", "foo", True),
        ("12", "12", True),
        ("12", "%", True),
        ("12", "-", False),
        ("-", "-", True),
        ("-", "12", True),
        ("#", "x", True),
        ("@x", "y", True),
        ("@", "12", False),
        (".", "5", True),
        ("+", "5", True),
        ("/", "*", True),
        ("12px", "url(x)", True),
        ("url(x)", "y", False),
    ],
)
def test_component_values_comment_rule(first, second, comment):
    tokens = [
        token for token in tokenizer.tokenize(first) if token.type != "whitespace"
    ] + [token for token in tokenizer.tokenize(second) if token.type != "whitespace"]
    text = serialize.component_values_text(tokens)
    assert ("/**/" in text) is comment
    # The result always re-tokenizes to the same tokens.
    again = [token for token in tokenizer.tokenize(text) if token.type != "whitespace"]
    assert [token.source_text for token in again] == [
        token.source_text for token in tokens
    ]


def test_substituted_tokens_get_the_comment_rule():
    def lookup(name):
        assert name == "--a"
        items = tuple(parser.parse_component_value_list("12px"))
        return items, len(items)

    items = parser.parse_component_value_list("var(--a)5")
    substituted, _ = properties.substitute_vars(items, lookup)
    assert serialize.component_values_text(substituted) == "12px/**/5"


def test_deeply_nested_component_values_do_not_recurse():
    nesting = "[" * 10_000 + "]" * 10_000
    items = parser.parse_component_value_list(nesting)
    assert serialize.component_values_text(items) == nesting


def test_serialize_computed_content_depends_on_the_pseudo_element():
    """``normal`` computes to ``none`` on ::before and ::after and stays
    ``normal`` elsewhere, and the serialization shows both."""
    document = parse("<p data-x='v'>x</p>")
    resolver = css.StyleResolver(
        user_agent=(),
        author=css.parse_stylesheet(
            'p::before { content: "a" attr(data-x) } p::marker { quotes: none }'
        ),
    )
    paragraph = document.query_selector("p")

    before = resolver.computed_style(paragraph, "::before")
    assert serialize.serialize_computed("content", before["content"]) == ('"a" "v"')
    marker = resolver.computed_style(paragraph, "::marker")
    assert serialize.serialize_computed("quotes", marker["quotes"]) == "none"
    assert serialize.serialize_computed("content", marker["content"]) == "normal"


def test_grid_computed_serialization():
    style = _computed(
        "p { font-size: 16px;"
        " grid-template-columns: [a] 2em 1fr repeat(calc(1 + 1), 1em);"
        " grid-template-rows: subgrid repeat(calc(1 + 1), [x]);"
        " grid-template-areas: 'a  a' 'b  ..';"
        " grid-auto-columns: minmax(1em, 1fr) fit-content(2em);"
        " grid-auto-flow: row dense;"
        " grid-row-start: calc(0);"
        " grid-column-start: span calc(1 + 1) foo; }"
    )
    assert (
        serialize.serialize_computed(
            "grid-template-columns", style["grid-template-columns"]
        )
        == "[a] 32px 1fr repeat(2, 16px)"
    )
    assert (
        serialize.serialize_computed("grid-template-rows", style["grid-template-rows"])
        == "subgrid repeat(2, [x])"
    )
    assert (
        serialize.serialize_computed(
            "grid-template-areas", style["grid-template-areas"]
        )
        == '"a a" "b ."'
    )
    assert (
        serialize.serialize_computed("grid-auto-columns", style["grid-auto-columns"])
        == "minmax(16px, 1fr) fit-content(32px)"
    )
    assert (
        serialize.serialize_computed("grid-auto-flow", style["grid-auto-flow"])
        == "dense"
    )
    assert (
        serialize.serialize_computed("grid-row-start", style["grid-row-start"]) == "1"
    )
    assert (
        serialize.serialize_computed("grid-column-start", style["grid-column-start"])
        == "span 2 foo"
    )


@pytest.mark.parametrize(
    ("name", "source", "expected_specified", "expected_computed"),
    [
        ("filter", "blur()", "blur()", "blur(0px)"),
        ("filter", "brightness(50%)", "brightness(50%)", "brightness(0.5)"),
        ("filter", "grayscale(200%)", "grayscale(200%)", "grayscale(1)"),
        ("filter", "hue-rotate(0)", "hue-rotate(0deg)", "hue-rotate(0deg)"),
        (
            "filter",
            "drop-shadow(1em 2px)",
            "drop-shadow(1em 2px)",
            "drop-shadow(rgb(0, 0, 0) 16px 2px 0px)",
        ),
        ("backdrop-filter", "opacity()", "opacity()", "opacity(1)"),
        (
            "counter-reset",
            "section reversed(item)",
            "section 0 reversed(item)",
            "section 0 reversed(item)",
        ),
        (
            "counter-increment",
            "section",
            "section 1",
            "section 1",
        ),
        (
            "counter-set",
            "section calc(1.5 + 1)",
            "section calc(2.5)",
            "section 3",
        ),
        (
            "content",
            'counter(c) / "alt"',
            'counter(c) / "alt"',
            'counter(c) / "alt"',
        ),
        (
            "list-style-type",
            '"- "',
            '"- "',
            '"- "',
        ),
        (
            "font-feature-settings",
            '"smcp" on, "liga" off, "smcp" 2',
            '"smcp", "liga" 0, "smcp" 2',
            '"liga" 0, "smcp" 2',
        ),
        (
            "font-variation-settings",
            '"wght" 700, "opsz" 16, "wght" 500',
            '"wght" 700, "opsz" 16, "wght" 500',
            '"opsz" 16, "wght" 500',
        ),
        ("font-size-adjust", "0.5", "0.5", "0.5"),
        ("font-size-adjust", "cap-height 0.5", "cap-height 0.5", "cap-height 0.5"),
        ("font-language-override", '"normal"', '"normal"', '"normal"'),
        ("font-palette", "--MyPalette", "--MyPalette", "--MyPalette"),
    ],
)
def test_9h_specified_and_computed_serialization(
    name, source, expected_specified, expected_computed
):
    parsed = properties.parse_declaration(name, source)
    assert parsed is not None
    assert serialize.serialize_specified(name, parsed[name]) == expected_specified
    style = _computed(f"p {{ {name}: {source}; }}")
    assert serialize.serialize_computed(name, style[name]) == expected_computed
