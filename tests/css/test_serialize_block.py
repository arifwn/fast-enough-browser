"""Serialization of shorthand forms and declaration blocks.

Covers ``serialize_shorthand`` and ``serialize_declaration_block`` (roadmap
step 7a, phase B): CSSOM's "serialize into a shorthand form" and "serialize
a CSS declaration block" over ``LonghandDeclaration`` objects, the WPT
shorthand-serialization expectations, block round trips (hand tables plus a
randomized generator mixing longhands, shorthands, importance and
``var()``), and the user-agent sheet.
"""

import random

import pytest

from fastenough import css
from fastenough.css import _calc, parser, properties, serialize, values
from fastenough.css.stylesheet import normalize_property_name
from fastenough.dom import parse


def _is_component_tuple(value):
    """Whether a tuple value is a custom property's component values
    (tokens do not compare by value, so they need their source text)."""
    return isinstance(value, tuple) and any(
        hasattr(item, "source_text")
        or isinstance(item, (parser.Function, parser.SimpleBlock))
        for item in value
    )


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


def _equal(first, second):
    """Round-trip equality, as in test_serialize.py: math functions compare
    after specified-time simplification, pending values through their source
    text, colors through their serialized form, custom property tuples and
    cursor images through their source text."""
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
        return _equal(first.x, second.x) and _equal(first.y, second.y)
    if isinstance(first, values.ColorStop) and isinstance(second, values.ColorStop):
        return _equal(first.color, second.color) and _equal(
            first.positions, second.positions
        )
    if isinstance(first, values.ColorHint) and isinstance(second, values.ColorHint):
        return _equal(first.position, second.position)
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
                _equal(getattr(first, name), getattr(second, name))
                for name in kind.__dataclass_fields__
            )
    if _is_cursor_tuple(first) or _is_cursor_tuple(second):
        return serialize.serialize_specified("cursor", first) == (
            serialize.serialize_specified("cursor", second)
        )
    if _is_component_tuple(first) or _is_component_tuple(second):
        return parser.source_text(first) == parser.source_text(second)
    if isinstance(first, tuple) and isinstance(second, tuple):
        # Radius pairs and shadow lists: element-wise, so a math function
        # inside one element still compares through its simplification.
        return len(first) == len(second) and all(
            _equal(one, other) for one, other in zip(first, second, strict=True)
        )
    return first == second


def _longhands(text):
    """Parse a declaration block the way the stylesheet and the inline style
    do: normalize names, expand to ``LonghandDeclaration``, drop invalid."""
    result = []
    for position, item in enumerate(parser.parse_declaration_list(text)):
        if not isinstance(item, parser.Declaration):
            continue
        parsed = properties.parse_declaration(
            normalize_property_name(item.name), item.value
        )
        if parsed is None:
            continue
        for name, value in parsed.items():
            result.append(
                properties.LonghandDeclaration(name, value, item.important, position)
            )
    return tuple(result)


def _mapping(longhands):
    """The winner per name inside one block: the last declaration, unless an
    earlier one is important and it is not (the cascade's rule)."""
    result = {}
    for declaration in longhands:
        previous = result.get(declaration.name)
        if previous is not None and previous[1] and not declaration.important:
            continue
        result[declaration.name] = (declaration.value, declaration.important)
    return result


def _assert_block_round_trips(text):
    longhands = _longhands(text)
    out = serialize.serialize_declaration_block(longhands)
    again = _longhands(out)
    first, second = _mapping(longhands), _mapping(again)
    assert set(first) == set(second), (text, out)
    for name in first:
        assert first[name][1] == second[name][1], (text, out, name)
        assert _equal(first[name][0], second[name][0]), (text, out, name)
    # The serialization is a fixed point.
    assert serialize.serialize_declaration_block(again) == out
    return out


# -- Shorthand values -------------------------------------------------------------


def _shorthand_values(name, text):
    parsed = properties.parse_declaration(name, text)
    assert parsed is not None
    return parsed


@pytest.mark.parametrize(
    ("name", "text", "expected"),
    [
        # Box shorthands collapse to the shortest form that round-trips.
        ("margin", "1px", "1px"),
        ("margin", "1px 2px", "1px 2px"),
        ("margin", "1px 2px 3px", "1px 2px 3px"),
        ("margin", "1px 2px 3px 4px", "1px 2px 3px 4px"),
        ("margin", "2px 1px 1px 1px", "2px 1px 1px"),
        ("padding", "0 0", "0px"),
        ("inset", "auto", "auto"),
        ("border-width", "thin 2px", "thin 2px"),
        ("border-style", "solid", "solid"),
        ("border-color", "red", "rgb(255, 0, 0)"),
        # The border shorthand needs four equal sides.
        ("border", "1px solid black", "1px solid rgb(0, 0, 0)"),
        ("border", "1px solid red", "1px solid rgb(255, 0, 0)"),
        ("border", "1px solid", "1px solid"),
        ("border", "medium none currentcolor", "none"),
        # A side shorthand omits initial components.
        ("border-top", "1px solid black", "1px solid rgb(0, 0, 0)"),
        ("border-top", "1px solid currentcolor", "1px solid"),
        ("border-top", "1px none currentcolor", "1px"),
        ("border-top", "medium none red", "rgb(255, 0, 0)"),
        ("border-top", "medium none currentcolor", "none"),
        # overflow collapses when both axes agree.
        ("overflow", "hidden hidden", "hidden"),
        ("overflow", "visible hidden", "visible hidden"),
        # The || grammars omit initial components in grammar order.
        ("list-style", "square inside", "square inside"),
        ("list-style", "square outside", "square"),
        ("list-style", "disc inside", "inside"),
        ("list-style", "disc outside", "disc"),
        ("text-decoration", "underline wavy red", "underline wavy rgb(255, 0, 0)"),
        ("text-decoration", "underline solid currentcolor", "underline"),
        ("text-decoration", "none solid red", "rgb(255, 0, 0)"),
        ("text-decoration", "none solid currentcolor", "none"),
        ("background", "red", "rgb(255, 0, 0)"),
        ("background", "transparent", "none"),
        # Roadmap step 9b: the full background and the list-style image.
        (
            "background",
            "url(a) no-repeat center / cover",
            'url("a") center center / cover no-repeat',
        ),
        (
            "background",
            "linear-gradient(red, blue) left top",
            "linear-gradient(rgb(255, 0, 0), rgb(0, 0, 255)) left top",
        ),
        ("background", "none, none", "none, none"),
        ("background", "url(a), red", 'url("a"), rgb(255, 0, 0)'),
        ("background", "center / 50%", "center center / 50%"),
        ("background", "10px 20px", "10px 20px"),
        ("background", "fixed", "fixed"),
        ("background", "repeat-x", "repeat-x"),
        ("background", "content-box", "content-box"),
        ("background", "padding-box content-box", "padding-box content-box"),
        # Backgrounds 4's clip-only value, with and without an origin.
        ("background", "text", "text"),
        ("background", "border-box text", "text"),
        ("background", "text padding-box", "padding-box text"),
        ("list-style", "none disc", "disc"),
        ("list-style", "none url(a.png)", 'none url("a.png")'),
        ("list-style", "square url(a.png)", 'square url("a.png")'),
        ("list-style", "url(a.png)", 'url("a.png")'),
        # Roadmap step 9a: the new shorthands, shortest forms first.
        ("outline", "2px solid red", "2px solid rgb(255, 0, 0)"),
        ("outline", "solid", "solid"),
        ("outline", "auto", "auto"),
        ("outline", "2px auto", "2px auto"),
        # A style and color both auto collapse into one auto.
        ("outline", "auto auto", "auto"),
        # The color's auto is the initial value, so it is omitted.
        ("outline", "auto solid", "solid"),
        ("outline", "2px dotted", "2px dotted"),
        ("outline", "medium none auto", "none"),
        ("font", "12px serif", "12px serif"),
        ("font", "12px/1.5 serif", "12px/1.5 serif"),
        (
            "font",
            "bold italic large Palatino, serif",
            "italic bold large Palatino, serif",
        ),
        ("font", "normal small-caps 120%/120% fantasy", "small-caps 120%/120% fantasy"),
        # A system font expansion writes its fixed values.
        ("font", "menu", "13px system-ui"),
        ("font", "caption", "13px system-ui"),
        ("flex", "1", "1"),
        ("flex", "none", "none"),
        ("flex", "auto", "auto"),
        ("flex", "0 1 auto", "0 auto"),
        ("flex", "1 2 30px", "1 2 30px"),
        ("flex", "2 1 0px", "2"),
        ("flex-flow", "row wrap", "wrap"),
        ("flex-flow", "column nowrap", "column"),
        ("flex-flow", "row nowrap", "row"),
        ("gap", "1px", "1px"),
        ("gap", "1px 2px", "1px 2px"),
        ("gap", "normal normal", "normal"),
        ("place-content", "center", "center"),
        ("place-content", "center start", "center start"),
        # The align side serializes "first baseline" as "baseline", and the
        # omitted justify side defaults to start.
        ("place-content", "first baseline", "baseline"),
        ("place-content", "last baseline center", "last baseline center"),
        ("place-items", "center", "center"),
        ("place-items", "safe center legacy left", "safe center legacy left"),
        ("place-self", "auto", "auto"),
        ("place-self", "first baseline", "baseline"),
        ("place-self", "baseline left", "baseline left"),
        # The stretch items.
        ("border-radius", "4em", "4em"),
        ("border-radius", "1px 2px 1px 2px", "1px 2px"),
        ("border-radius", "1px 2px 3px 4px", "1px 2px 3px 4px"),
        ("border-radius", "2em 1em 4em / 0.5em 3em", "2em 1em 4em / 0.5em 3em"),
        ("border-radius", "10% / 5%", "10% / 5%"),
        ("border-radius", "5px 5px 5px 5px / 2px", "5px / 2px"),
        # Roadmap step 9e: transitions and animations.
        ("transition", "opacity 1s", "1s opacity"),
        ("transition", "opacity 1s 2s", "1s 2s opacity"),
        (
            "transition",
            "opacity 1s ease-in 2s allow-discrete",
            "1s ease-in 2s allow-discrete opacity",
        ),
        (
            "transition",
            "opacity 1s, transform 2s linear",
            "1s opacity, 2s linear transform",
        ),
        # A property named like an easing keyword needs the timing written.
        ("transition", "1s ease linear", "1s ease linear"),
        ("transition", "1s ease ease", "1s ease ease"),
        ("transition", "none 1s", "1s none"),
        ("transition", "all", "all"),
        ("animation", "slide 3s", "3s slide"),
        (
            "animation",
            "slide 3s linear 1s 2 alternate both paused",
            "3s linear 1s 2 alternate both paused slide",
        ),
        # The name is written after its would-be property is consumed.
        ("animation", "3s none backwards", "3s none backwards"),
        ("animation", "none", "none"),
        ("animation", "normal normal", "normal normal"),
        ("animation", "1s infinite", "1s infinite"),
        ("animation", '"none"', 'none "none"'),
        # An all-default item in a list still writes a word.
        ("transition", "all, opacity", "all, opacity"),
        ("transition", "0s, 1s", "all, 1s"),
        ("animation", "none, slide", "none, slide"),
        ("animation", "auto, 2", "none, 2"),
        # A negative time is the delay, so the duration is written first.
        ("transition", "-1s", "0s -1s"),
        ("animation", "-1s slide", "auto -1s slide"),
        # Roadmap step 9f: grid shorthands.
        ("grid-row", "auto", "auto"),
        ("grid-row", "1 / auto", "1"),
        ("grid-row", "foo / foo", "foo"),
        ("grid-row", "foo / auto", "foo / auto"),
        ("grid-column", "1 / span 2", "1 / span 2"),
        ("grid-area", "foo / foo / foo / foo", "foo"),
        ("grid-area", "1 / auto / auto / auto", "1"),
        ("grid-area", "1 / foo / auto / foo", "1 / foo"),
        ("grid-area", "1 / 2 / 3 / auto", "1 / 2 / 3"),
        ("grid-area", "1 / 2 / 3 / 4", "1 / 2 / 3 / 4"),
        ("grid-template", "none", "none"),
        ("grid-template", "1fr / 2fr", "1fr / 2fr"),
        (
            "grid-template",
            '[top] "a a" 50px "b ." [bot] / 1fr 2fr',
            '[top] "a a" 50px "b ." [bot] / 1fr 2fr',
        ),
        ("grid-template", '"a" auto', '"a"'),
        ("grid", "none", "none"),
        ("grid", "auto-flow / 100px", "none / 100px"),
        ("grid", "auto-flow dense 1fr / 100px", "auto-flow dense 1fr / 100px"),
        ("grid", "100px / dense auto-flow 1fr", "100px / auto-flow dense 1fr"),
    ],
)
def test_serialize_shorthand(name, text, expected):
    parsed = _shorthand_values(name, text)
    assert serialize.serialize_shorthand(name, parsed) == expected


def test_serialize_shorthand_keywords():
    for name in (
        "margin",
        "border",
        "overflow",
        "list-style",
        "background",
        "outline",
        "font",
        "flex",
        "flex-flow",
        "gap",
        "place-content",
        "place-items",
        "place-self",
        "border-radius",
    ):
        for keyword in ("initial", "inherit", "unset", "revert", "revert-layer"):
            parsed = _shorthand_values(name, keyword)
            assert serialize.serialize_shorthand(name, parsed) == keyword


def test_serialize_shorthand_keyword_disagreement_has_no_form():
    parsed = _shorthand_values("margin", "initial")
    parsed["margin-top"] = "inherit"
    assert serialize.serialize_shorthand("margin", parsed) == ""

    parsed = _shorthand_values("margin", "1px")
    parsed["margin-top"] = "initial"
    assert serialize.serialize_shorthand("margin", parsed) == ""


def test_serialize_shorthand_pending_values():
    # One pending value shared by every longhand is its source text.
    parsed = _shorthand_values("margin", "var(--m)")
    assert serialize.serialize_shorthand("margin", parsed) == "var(--m)"
    parsed = _shorthand_values("background", "var(--a)")
    assert serialize.serialize_shorthand("background", parsed) == "var(--a)"

    # A pending value from another shorthand, or mixed with plain values,
    # has no form.
    padding_pending = _shorthand_values("padding", "var(--p)")["padding-top"]
    wrong = {
        name: padding_pending for name in properties.SHORTHANDS["margin"].longhands
    }
    assert serialize.serialize_shorthand("margin", wrong) == ""
    mixed = _shorthand_values("margin", "var(--m)")
    mixed["margin-top"] = "1px"
    assert serialize.serialize_shorthand("margin", mixed) == ""


def test_serialize_shorthand_confusable_components_have_no_form():
    # A list-style type spelled like a position keyword would re-parse as
    # the position, so the shorthand refuses the form.
    parsed = _shorthand_values("list-style", "inside")
    parsed["list-style-type"] = "outside"
    assert serialize.serialize_shorthand("list-style", parsed) == ""


def test_background_layers_of_different_counts_have_no_shorthand():
    parsed = _shorthand_values("background", "red")
    parsed["background-image"] = ("none", "none")
    assert serialize.serialize_shorthand("background", parsed) == ""

    parsed = _shorthand_values("background", "url(a), url(b)")
    parsed["background-position-x"] = ("center",)
    assert serialize.serialize_shorthand("background", parsed) == ""


def test_serialize_shorthand_unequal_sides_have_no_border_form():
    parsed = _shorthand_values("border", "1px solid red")
    parsed["border-left-color"] = "blue"
    assert serialize.serialize_shorthand("border", parsed) == ""


def test_serialize_shorthand_missing_longhand_raises():
    with pytest.raises(ValueError, match="needs its longhand"):
        serialize.serialize_shorthand("margin", {"margin-top": "1px"})
    with pytest.raises(ValueError, match="unknown shorthand"):
        serialize.serialize_shorthand("margin-top", {"margin-top": "1px"})


# -- Declaration blocks -------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("", ""),
        ("color: red", "color: rgb(255, 0, 0);"),
        ("margin: 1px", "margin: 1px;"),
        # WPT shorthand-serialization.html: the collapsed and keyword forms.
        ("margin: 20px 20px 20px 20px", "margin: 20px;"),
        ("margin: initial", "margin: initial;"),
        (
            (
                "margin-right: 10px; margin-left: 10px; margin-top: 10px;"
                " margin-bottom: 10px"
            ),
            "margin: 10px;",
        ),
        # Mixed importance keeps the longhands, in first-position order.
        (
            (
                "margin-right: 10px; margin-left: 10px; margin-top: 10px;"
                " margin-bottom: 10px !important"
            ),
            (
                "margin-right: 10px; margin-left: 10px; margin-top: 10px;"
                " margin-bottom: 10px !important;"
            ),
        ),
        ("margin: 10px !important", "margin: 10px !important;"),
        # A later declaration wins, at the first occurrence's position.
        ("margin: 1px; margin: 2px", "margin: 2px;"),
        ("margin: 1px; color: red; margin: 2px", "margin: 2px; color: rgb(255, 0, 0);"),
        ("margin: 1px; margin-top: 2px", "margin: 2px 1px 1px;"),
        # The shorthand prefers the form covering more longhands.
        (
            (
                "border-top-width: 1px; border-top-style: solid;"
                " border-top-color: currentcolor; border-right-width: 1px;"
                " border-right-style: solid; border-right-color: currentcolor;"
                " border-bottom-width: 1px; border-bottom-style: solid;"
                " border-bottom-color: currentcolor; border-left-width: 1px;"
                " border-left-style: solid; border-left-color: currentcolor"
            ),
            "border: 1px solid;",
        ),
        ("border: 1px solid red", "border: 1px solid rgb(255, 0, 0);"),
        ("border-top: 1px solid", "border-top: 1px solid;"),
        (
            (
                "border-top-width: medium; border-top-style: none;"
                " border-top-color: currentcolor"
            ),
            # Every component initial: the shorthand still has a form.
            "border-top: none;",
        ),
        ("overflow: visible hidden", "overflow: visible hidden;"),
        ("list-style: square inside", "list-style: square inside;"),
        ("list-style-type: square", "list-style-type: square;"),
        ("text-decoration: underline", "text-decoration: underline;"),
        ("background-color: red", "background-color: rgb(255, 0, 0);"),
        # Custom properties keep their name case and pass through.
        ("--X: 1px; color: red", "--X: 1px; color: rgb(255, 0, 0);"),
        # Pending values: the shorthand form when every longhand shares it.
        ("margin: var(--m)", "margin: var(--m);"),
        ("background: var(--a)", "background: var(--a);"),
        ("margin-top: var(--m-top)", "margin-top: var(--m-top);"),
        # Mixed pending and plain: the source declaration is restored first,
        # and the plain longhand overrides it, as in the source.
        ("margin: var(--m); margin-top: 1px", "margin: var(--m); margin-top: 1px;"),
        (
            "margin: var(--m) !important; margin-top: 1px",
            "margin: var(--m) !important;",
        ),
        (
            "margin: var(--m); margin-top: var(--m2); margin-right: 1px",
            "margin: var(--m); margin-top: var(--m2); margin-right: 1px;",
        ),
        (
            "margin: var(--m); padding: var(--p); margin-top: 1px",
            "margin: var(--m); margin-top: 1px; padding: var(--p);",
        ),
    ],
)
def test_serialize_declaration_block(text, expected):
    assert serialize.serialize_declaration_block(_longhands(text)) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("font-stretch: 50%", "font-stretch: 50%;"),
        ("font-width: condensed", "font-stretch: condensed;"),
        ("font-width: 50% !important", "font-stretch: 50% !important;"),
    ],
)
def test_font_width_is_written_as_font_stretch(text, expected):
    # css-fonts-4 calls the property font-width, but only Safari reads that
    # name yet; every browser reads the legacy alias font-stretch, so the
    # text keeps it while the cascade and ComputedStyle use font-width.
    assert serialize.serialize_declaration_block(_longhands(text)) == expected
    assert set(properties.parse_declaration("font-stretch", "50%")) == {"font-width"}


@pytest.mark.parametrize(
    "text",
    [
        "color: red",
        "margin: 1px",
        "margin: 1px 2px",
        "margin: 1px 2px 3px 4px",
        "margin: 1px; margin-top: 2px",
        "margin: 1px !important",
        (
            "margin-top: 1px !important; margin-right: 1px; margin-bottom: 1px;"
            " margin-left: 1px"
        ),
        "margin: initial",
        (
            "margin-top: initial !important; margin-right: initial;"
            " margin-bottom: initial; margin-left: initial"
        ),
        "border: 1px solid red",
        "border-top: thin dashed blue",
        "border-width: 1px 2px 3px 4px",
        "overflow: auto",
        "overflow-x: auto; overflow-y: hidden",
        "list-style: square inside",
        "text-decoration: overline dotted blue",
        "background: teal",
        "inset: 0 auto",
        "padding: 0",
        "--x: 1px 2px; --x: 3px",
        "margin: var(--m)",
        "padding: var(--p); padding-top: 2px",
        "color: var(--c, red) !important",
        # Roadmap step 9a: the new shorthands and longhands.
        "outline: 2px solid red",
        "outline: auto",
        "outline-width: 2px; outline-style: solid; outline-color: red",
        "font: 12px/1.5 Arial, serif",
        "font: bold small-caps 12px/1.5 serif",
        "font: menu",
        "font: 12px serif; font-weight: bold",
        "flex: 1",
        "flex: 1 2 30px",
        "flex-flow: column wrap",
        "gap: 1px 2em",
        "place-content: center start",
        "place-items: center legacy left",
        "place-self: first baseline",
        "z-index: 3",
        "opacity: 0.5",
        "cursor: url(a.png) 2 3, pointer",
        # The stretch items.
        "border-radius: 2em 1em 4em / 0.5em 3em",
        "border-top-left-radius: 5px 10%",
        "box-shadow: inset 1px 2px 3px red, 0 0 5px",
        "text-shadow: red 1px 2px",
    ],
)
def test_block_round_trip(text):
    _assert_block_round_trips(text)


def test_empty_value_from_a_shorthand_sourced_pending():
    # The degenerate CSSOM letter: a pending longhand whose shorthand is not
    # in the block at all serializes as "name: ;".
    longhands = _longhands("margin: var(--m)")
    partial = tuple(
        declaration for declaration in longhands if declaration.name != "margin-top"
    )
    text = serialize.serialize_declaration_block(partial)
    assert text == ("margin-right: ; margin-bottom: ; margin-left: ;")


def test_inline_style_longhands_serialize():
    document = parse('<p style="margin: 1px 2px; --x: 3px; color: red !important"></p>')
    resolver = css.StyleResolver(user_agent=())
    rules = resolver.matched_rules(document.query_selector("p"))
    inline = rules[-1]
    assert inline.inline
    assert serialize.serialize_declaration_block(inline.longhands) == (
        "margin: 1px 2px; --x: 3px; color: rgb(255, 0, 0) !important;"
    )


# -- The randomized block round trip ---------------------------------------------------


_A = (
    "1px",
    "2px",
    "0",
    "auto",
    "50%",
    "none",
    "hidden",
    "visible",
    "red",
    "calc(1px + 2%)",
    "medium",
    "thin",
    "solid",
    "underline",
    "outside",
    "inside",
    "wavy",
    # Roadmap step 9a: alignment and flex keywords that fit many slots.
    "center",
    "start",
    "normal",
    "dotted",
    "auto",
)
_N = ("1", "1.5", "2")
_POOL = (
    "margin: {a}",
    "margin-top: {a}",
    "margin: {a} {b}",
    "padding: {a}",
    "padding-left: {a}",
    "border: {a} solid red",
    "border-top: {a} solid",
    "border-width: {a} {b}",
    "border-style: {a}",
    "border-color: {a}",
    "overflow: {a}",
    "overflow-x: {a}",
    "list-style: {a} inside",
    "list-style-type: {a}",
    "text-decoration: underline {a}",
    "background: {a}",
    "inset: {a} {b}",
    "color: {a}",
    "width: {a}",
    "width: calc(100% - {a})",
    "font-family: Arial, serif",
    "line-height: {n}",
    "font-weight: {n}",
    "margin: var(--m)",
    "margin-top: var(--mt, 1px)",
    "padding: var(--p)",
    "--x: {a}",
    "--y: var(--x)",
    # Roadmap step 9a.
    "outline: {a} solid red",
    "outline-width: {a}",
    "outline-style: {a}",
    "outline-offset: {a}",
    "outline: auto",
    "font: 12px/1.5 Arial, serif",
    "font: bold small-caps 12px/1.5 serif",
    "font: {n} 12px serif",
    "font-width: {a}",
    "font-variant-caps: small-caps",
    "flex: {n}",
    "flex: {n} 2 30px",
    "flex: {a}",
    "flex-grow: {n}",
    "flex-shrink: {n}",
    "flex-basis: {a}",
    "flex-flow: column {a}",
    "flex-direction: {a}",
    "order: {n}",
    "gap: {a} {b}",
    "row-gap: {a}",
    "column-gap: {a}",
    "justify-content: {a}",
    "align-content: {a}",
    "align-items: {a}",
    "align-self: {a}",
    "justify-items: {a}",
    "justify-self: {a}",
    "place-content: center {a}",
    "place-items: {a} center",
    "place-self: {a} start",
    "z-index: {n}",
    "opacity: {n}",
    "pointer-events: {a}",
    "cursor: {a}",
    # The stretch items.
    "border-radius: {a} {b}",
    "border-radius: {a} {b} / {a} {b}",
    "border-top-left-radius: {a} {b}",
    "box-shadow: {a} {b} inset",
    "box-shadow: red {a} {b}",
    "text-shadow: red {a} {b}",
    # Roadmap step 9d: transforms and the remaining common properties.
    "transform: none",
    "transform: translateX(1px) rotate(30deg)",
    "transform: translate3d(1px, 2%, 3px) scale(2, 50%)",
    "transform-origin: 10px 20px 5px",
    "transform-origin: left top",
    "perspective: 100px",
    "perspective-origin: center",
    "translate: 10px 20%",
    "rotate: 30deg",
    "rotate: x 45deg",
    "scale: 2 3",
    "word-break: break-all",
    "overflow-wrap: {a}",
    "hyphens: auto",
    "tab-size: {n}",
    "tab-size: 2em",
    "text-overflow: ellipsis",
    "text-overflow: fade(10px) '...'",
    "direction: rtl",
    "unicode-bidi: isolate",
    "writing-mode: vertical-rl",
    "user-select: {a}",
    "resize: both",
    "caret-color: red auto",
    "accent-color: {a}",
    "appearance: {a}",
    "touch-action: pan-x pan-y",
    "table-layout: fixed",
    "empty-cells: hide",
    "isolation: isolate",
    "mix-blend-mode: multiply",
    "aspect-ratio: 16/9",
    "aspect-ratio: auto 4/3",
    "will-change: transform, opacity",
    # Roadmap step 9f: grid layout.
    "grid-template-columns: [a] {a} repeat(2, 1fr)",
    "grid-template-rows: subgrid [x]",
    "grid-template-areas: 'a a' 'b .'",
    "grid-auto-columns: {a} 1fr",
    "grid-auto-rows: minmax({a}, 1fr)",
    "grid-auto-flow: column dense",
    "grid-row: 1 / span 2",
    "grid-column: main",
    "grid-area: 1 / main / span 2 / main",
    "grid-template: 'a a' {a} / 1fr 2fr",
    "grid: auto-flow dense {a} / 100px",
    "grid-gap: {a} {b}",
    # Roadmap step 9g: logical shorthands.
    "margin-block: {a}",
    "margin-block: {a} {b}",
    "margin-inline: {a} {b}",
    "margin-inline-start: {a}",
    "padding-block: {a} {b}",
    "padding-inline: {a}",
    "padding-inline-end: {a}",
    "inset-block: {a} {b}",
    "inset-inline: {a}",
    "inset-inline-start: {a}",
    "border-block: {a} solid {a}",
    "border-inline: solid",
    "border-block-start: {a} solid",
    "border-inline-end: {a} dotted red",
    "border-block-width: {a} {b}",
    "border-inline-style: {a} solid",
    "border-block-color: red {a}",
    # Roadmap step 9h: filters, counters and font longhands.
    "filter: blur({a}) brightness(150%)",
    "backdrop-filter: opacity(0.5)",
    "counter-reset: sec reversed(item)",
    "counter-increment: sec {n}",
    "counter-set: sec 0",
    'content: counter(sec) / "alt"',
    'list-style-type: "- "',
    "font-variant: small-caps tabular-nums",
    "font-synthesis: weight oblique-only",
    'font-feature-settings: "liga" 1',
    'font-variation-settings: "wght" 700',
    "font-kerning: none",
    "font-optical-sizing: none",
    "font-size-adjust: cap-height 0.5",
    'font-language-override: "ENG"',
    "font-palette: --brand",
    # Roadmap step 9i: overflow/scroll, clip-path/shapes, masks.
    "overflow-block: scroll",
    "overflow-inline: clip",
    "overflow-clip-margin: content-box 4px",
    "scroll-margin: {a} {b}",
    "scroll-margin-top: {a}",
    "scroll-margin-block: {a} {b}",
    "scroll-margin-inline-start: {a}",
    "scroll-padding: {a} {b}",
    "scroll-padding-left: auto",
    "scroll-padding-inline: {a} auto",
    "scroll-padding-block-end: {a}",
    "scroll-behavior: smooth",
    "scroll-snap-type: x mandatory",
    "scroll-snap-align: center end",
    "scroll-snap-stop: always",
    "overscroll-behavior: contain chain",
    "overscroll-behavior-block: none",
    "scrollbar-gutter: stable both-edges",
    "scrollbar-width: thin",
    "scrollbar-color: red blue",
    "text-orientation: upright",
    "clip-path: inset({a} {b} round 4px)",
    "shape-outside: circle(50% at center) margin-box",
    "shape-margin: {a}",
    "shape-image-threshold: 0.5",
    "mask: url(m.png) center / cover no-repeat border-box no-clip intersect alpha",
    "mask-image: none, url(a.png)",
    "mask-composite: subtract, exclude",
    "mask-type: alpha",
)


def _random_block(rng):
    parts = []
    for _ in range(rng.randrange(1, 7)):
        template = rng.choice(_POOL)
        text = template.format(a=rng.choice(_A), b=rng.choice(_A), n=rng.choice(_N))
        if rng.random() < 0.25:
            text += " !important"
        parts.append(text)
    return "; ".join(parts)


@pytest.mark.parametrize("seed", range(300))
def test_block_round_trip_random(seed):
    rng = random.Random(seed * 104729 + 7)
    for _ in range(6):
        _assert_block_round_trips(_random_block(rng))


_TIMES = ("1s", "-1s", "0s", "200ms", "-0s", "calc(-1s)", "calc(1s + 1ms)")
_EASINGS = (
    "ease",
    "linear",
    "ease-in",
    "step-start",
    "step-end",
    "steps(3)",
    "steps(2, jump-none)",
    "cubic-bezier(0, 1, 1, 0)",
    "linear(0, 0.5 50%, 1)",
)
_TRANSITION_WORDS = (
    "all",
    "none",
    "opacity",
    "normal",
    "allow-discrete",
    "Foo",
    "linear",
    "step-end",
)
_ANIMATION_WORDS = (
    "none",
    "slide",
    '"none"',
    '"ease"',
    '"auto"',
    "infinite",
    "Infinite",
    "2",
    "0.5",
    "calc(2 * 1.5)",
    "auto",
    "normal",
    "reverse",
    "alternate",
    "forwards",
    "backwards",
    "both",
    "paused",
    "running",
)


@pytest.mark.parametrize("seed", range(40))
def test_transition_and_animation_shorthands_round_trip_random(seed):
    # Words that fit several longhands, negative times and all-default
    # items in lists are where the shorthand forms go wrong.
    rng = random.Random(seed * 7919 + 3)
    checked = 0
    for _ in range(200):
        name = rng.choice(("transition", "animation"))
        words = _TIMES + _EASINGS
        words += _TRANSITION_WORDS if name == "transition" else _ANIMATION_WORDS
        items = [
            " ".join(rng.choice(words) for _ in range(rng.randint(1, 4)))
            for _ in range(rng.choice((1, 1, 2)))
        ]
        text = f"{name}: {', '.join(items)}"
        if not _longhands(text):
            continue
        out = _assert_block_round_trips(text)
        assert out.startswith(name + ":"), (text, out)
        checked += 1
    assert checked > 20


def test_user_agent_sheet_blocks_round_trip():
    sheet = css.default_stylesheet()
    seen = 0
    for rule in sheet.style_rules():
        # The user-agent-only internal keywords are rejected by the public
        # parser the round trip re-reads with, by design.
        longhands = [
            item
            for item in rule.longhands
            if item.value
            not in (properties.INTERNAL_TH_CENTER, properties.INTERNAL_TABLE_ALIGN)
        ]
        out = serialize.serialize_declaration_block(longhands)
        again = _longhands(out)
        first, second = _mapping(longhands), _mapping(again)
        assert set(first) == set(second), (rule.selector_text, out)
        for name in first:
            assert first[name][1] == second[name][1], (rule.selector_text, out, name)
            assert _equal(first[name][0], second[name][0]), (
                rule.selector_text,
                out,
                name,
            )
        assert serialize.serialize_declaration_block(again) == out
        seen += 1
    assert seen > 100


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("margin-top: 1px !important; margin-top: 2px", "margin-top: 1px !important;"),
        (
            "margin-top: 1px !important; margin: 2px",
            (
                "margin-top: 1px !important; margin-right: 2px; "
                "margin-bottom: 2px; margin-left: 2px;"
            ),
        ),
        ("color: red; color: blue !important", "color: rgb(0, 0, 255) !important;"),
        ("--x: a !important; --x: b", "--x: a !important;"),
    ],
)
def test_an_earlier_important_declaration_beats_a_later_normal_one(text, expected):
    # The cascade keeps the important declaration, so the block must too.
    longhands = _longhands(text)
    assert serialize.serialize_declaration_block(longhands) == expected


def test_grid_shorthands_unexpressible_return_empty():
    # Mismatched areas and repeat() rows cannot serialize as grid-template.
    mapping = {
        "grid-template-rows": properties.parse_declaration(
            "grid-template-rows", "repeat(2, 1fr)"
        )["grid-template-rows"],
        "grid-template-columns": "none",
        "grid-template-areas": ("a", "b"),
    }
    assert serialize.serialize_shorthand("grid-template", mapping) == ""

    # Areas + non-initial auto-flow cannot serialize as grid.
    grid_mapping = {
        **mapping,
        "grid-auto-rows": ("auto",),
        "grid-auto-columns": ("auto",),
        "grid-auto-flow": "dense",
    }
    assert serialize.serialize_shorthand("grid", grid_mapping) == ""


_GRID_LINE_TOKENS = (
    "auto",
    "1",
    "-1",
    "2",
    "0",
    "span",
    "header",
    "main",
    "calc(1 + 1)",
)
_TRACK_SIZES = (
    "auto",
    "min-content",
    "max-content",
    "10px",
    "50%",
    "1fr",
    "0fr",
    "minmax(10px, 1fr)",
    "fit-content(20px)",
    "repeat(2, 1fr)",
    "repeat(auto-fill, 10px)",
)
_LINE_NAMES = ("", "[a]", "[a b]", "[]")
_AREA_STRINGS = ('"a a"', '"b ."', '"a b"')


@pytest.mark.parametrize("seed", range(40))
def test_grid_shorthands_round_trip_random(seed):
    rng = random.Random(seed * 7919 + 17)
    checked = 0
    for _ in range(150):
        kind = rng.choice(
            ("grid-row", "grid-column", "grid-area", "grid-template", "grid")
        )
        if kind in ("grid-row", "grid-column"):
            n_parts = rng.randint(1, 2)
            parts = [
                " ".join(
                    rng.choice(_GRID_LINE_TOKENS) for _ in range(rng.randint(1, 3))
                )
                for _ in range(n_parts)
            ]
            text = f"{kind}: {' / '.join(parts)}"
        elif kind == "grid-area":
            n_parts = rng.randint(1, 4)
            parts = [
                " ".join(
                    rng.choice(_GRID_LINE_TOKENS) for _ in range(rng.randint(1, 3))
                )
                for _ in range(n_parts)
            ]
            text = f"grid-area: {' / '.join(parts)}"
        elif kind == "grid-template":
            form = rng.randint(0, 2)
            if form == 0:
                text = "grid-template: none"
            elif form == 1:
                left = " ".join(
                    rng.choice(_TRACK_SIZES) for _ in range(rng.randint(1, 2))
                )
                right = " ".join(
                    rng.choice(_TRACK_SIZES) for _ in range(rng.randint(1, 2))
                )
                text = f"grid-template: {left} / {right}"
            else:
                rows = []
                for _ in range(rng.randint(1, 2)):
                    row_parts = [
                        rng.choice(_LINE_NAMES),
                        rng.choice(_AREA_STRINGS),
                        rng.choice(("", "10px", "1fr", "auto")),
                        rng.choice(_LINE_NAMES),
                    ]
                    rows.append(" ".join(p for p in row_parts if p))
                text = "grid-template: " + " ".join(rows)
                if rng.random() < 0.5:
                    cols = " ".join(
                        rng.choice(("10px", "1fr", "auto")) for _ in range(2)
                    )
                    text += " / " + cols
        else:
            form = rng.randint(0, 2)
            if form == 0:
                text = "grid: none"
            elif form == 1:
                af = rng.choice(("auto-flow", "auto-flow dense", "dense auto-flow"))
                extra = rng.choice(("", "10px", "1fr 2fr"))
                cols = " ".join(
                    rng.choice(_TRACK_SIZES) for _ in range(rng.randint(1, 2))
                )
                text = f"grid: {af} {extra} / {cols}"
            else:
                rows = " ".join(
                    rng.choice(_TRACK_SIZES) for _ in range(rng.randint(1, 2))
                )
                af = rng.choice(("auto-flow", "auto-flow dense", "dense auto-flow"))
                extra = rng.choice(("", "10px", "1fr"))
                text = f"grid: {rows} / {af} {extra}"
        if not _longhands(text):
            continue
        out = _assert_block_round_trips(text)
        assert out.startswith(kind + ":") or kind in out, (text, out)
        checked += 1
    assert checked > 20


_FONT_VARIANT_FRAGMENTS = (
    "common-ligatures",
    "no-contextual",
    "small-caps",
    "petite-caps",
    "historical-forms",
    "stylistic(a)",
    "styleset(a, b)",
    "lining-nums",
    "tabular-nums",
    "ordinal",
    "jis78",
    "ruby",
    "sub",
    "emoji",
)


@pytest.mark.parametrize("seed", range(40))
def test_font_shorthands_round_trip_random(seed):
    rng = random.Random(seed * 7919 + 31)
    checked = 0
    for _ in range(120):
        kind = rng.choice(("font-variant", "font-synthesis", "font"))
        if kind == "font-variant":
            if rng.random() < 0.2:
                text = f"font-variant: {rng.choice(('normal', 'none'))}"
            else:
                frags = rng.sample(_FONT_VARIANT_FRAGMENTS, rng.randint(1, 4))
                text = f"font-variant: {' '.join(frags)}"
        elif kind == "font-synthesis":
            if rng.random() < 0.2:
                text = "font-synthesis: none"
            else:
                frags = rng.sample(
                    (
                        "weight",
                        rng.choice(("style", "oblique-only")),
                        "small-caps",
                        "position",
                    ),
                    rng.randint(1, 4),
                )
                text = f"font-synthesis: {' '.join(frags)}"
        else:
            prefix = [
                rng.choice(("", "italic", "oblique")),
                rng.choice(("", "small-caps")),
                rng.choice(("", "bold", "700")),
                rng.choice(("", "condensed")),
            ]
            size = rng.choice(("12px", "1.5em"))
            lh = rng.choice(("", "/1.4"))
            fam = rng.choice(("serif", "Arial, sans-serif"))
            extra = rng.choice(
                ("", "; font-kerning: none", "; font-variant-caps: petite-caps")
            )
            head = " ".join(p for p in prefix if p)
            text = f"font: {head + ' ' if head else ''}{size}{lh} {fam}{extra}"
        if not _longhands(text):
            continue
        _assert_block_round_trips(text)
        checked += 1
    assert checked > 20


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # Two-value logical shorthands collapse when start == end.
        ("margin-block: 1px 1px", "margin-block: 1px;"),
        ("margin-block: 1px 2px", "margin-block: 1px 2px;"),
        ("margin-inline: 10px 10px", "margin-inline: 10px;"),
        ("padding-block: 1em 2em", "padding-block: 1em 2em;"),
        ("padding-inline: 0 0", "padding-inline: 0px;"),
        ("inset-block: auto 0", "inset-block: auto 0px;"),
        ("inset-inline: 5px 5px", "inset-inline: 5px;"),
        ("border-block-width: thin 2px", "border-block-width: thin 2px;"),
        ("border-inline-width: 3px 3px", "border-inline-width: 3px;"),
        ("border-block-style: solid dotted", "border-block-style: solid dotted;"),
        ("border-inline-style: solid solid", "border-inline-style: solid;"),
        (
            "border-block-color: red blue",
            "border-block-color: rgb(255, 0, 0) rgb(0, 0, 255);",
        ),
        ("border-inline-color: red red", "border-inline-color: rgb(255, 0, 0);"),
        # Logical border side and axis shorthands.
        (
            "border-block-start: 1px solid red",
            "border-block-start: 1px solid rgb(255, 0, 0);",
        ),
        ("border-block-start: medium none currentcolor", "border-block-start: none;"),
        ("border-block: 1px solid red", "border-block: 1px solid rgb(255, 0, 0);"),
        ("border-inline: medium none currentcolor", "border-inline: none;"),
        # CSSOM intermixed-properties rule: an intermixed declaration of the
        # same logical property group with different mapping logic blocks folding.
        (
            "margin-top: 1px; margin-block-start: 2px; margin-right: 1px; margin-bottom: 1px; margin-left: 1px",
            "margin-top: 1px; margin-block-start: 2px; margin-right: 1px; margin-bottom: 1px; margin-left: 1px;",
        ),
        (
            "margin-block-start: 1px; margin-top: 2px; margin-block-end: 1px",
            "margin-block-start: 1px; margin-top: 2px; margin-block-end: 1px;",
        ),
        # Duplicate after an intervening opposite-logic declaration moves after it.
        (
            "margin-top: 1px; margin-block-start: 2px; margin-top: 3px",
            "margin-block-start: 2px; margin-top: 3px;",
        ),
        # Unintermixed opposite-logic declaration outside the span still folds.
        (
            "margin-block-start: 2px; margin-top: 1px; margin-right: 1px; margin-bottom: 1px; margin-left: 1px",
            "margin-block-start: 2px; margin: 1px;",
        ),
    ],
)
def test_logical_declaration_blocks_and_intermixed_rule(text, expected):
    assert serialize.serialize_declaration_block(_longhands(text)) == expected


def test_logical_shorthands_round_trip_random():
    rng = random.Random(20260907)
    lengths = ("0", "1px", "2em", "10%", "auto")
    pad_lengths = ("0", "1px", "2em", "10%")
    widths = ("thin", "medium", "thick", "0", "2px")
    styles = ("none", "solid", "dotted", "dashed")
    colors = ("currentcolor", "red", "blue", "rgb(1, 2, 3)")
    shorthands = (
        "margin-block",
        "margin-inline",
        "padding-block",
        "padding-inline",
        "inset-block",
        "inset-inline",
        "border-block-width",
        "border-inline-width",
        "border-block-style",
        "border-inline-style",
        "border-block-color",
        "border-inline-color",
        "border-block-start",
        "border-block-end",
        "border-inline-start",
        "border-inline-end",
        "border-block",
        "border-inline",
    )
    checked = 0
    for _ in range(300):
        kind = rng.choice(shorthands)
        if kind.startswith(("margin-", "inset-")):
            vals = [rng.choice(lengths) for _ in range(rng.randint(1, 2))]
            text = f"{kind}: {' '.join(vals)}"
        elif kind.startswith("padding-"):
            vals = [rng.choice(pad_lengths) for _ in range(rng.randint(1, 2))]
            text = f"{kind}: {' '.join(vals)}"
        elif kind.endswith("-width"):
            vals = [rng.choice(widths) for _ in range(rng.randint(1, 2))]
            text = f"{kind}: {' '.join(vals)}"
        elif kind.endswith("-style"):
            vals = [rng.choice(styles) for _ in range(rng.randint(1, 2))]
            text = f"{kind}: {' '.join(vals)}"
        elif kind.endswith("-color"):
            vals = [rng.choice(colors) for _ in range(rng.randint(1, 2))]
            text = f"{kind}: {' '.join(vals)}"
        else:
            parts = []
            if rng.random() < 0.7:
                parts.append(rng.choice(widths))
            if rng.random() < 0.7:
                parts.append(rng.choice(styles))
            if rng.random() < 0.7:
                parts.append(rng.choice(colors))
            if not parts:
                parts.append(rng.choice(styles))
            rng.shuffle(parts)
            text = f"{kind}: {' '.join(parts)}"
        if not _longhands(text):
            continue
        out = _assert_block_round_trips(text)
        assert out.startswith(kind + ":"), (text, out)
        checked += 1
    assert checked > 100


@pytest.mark.parametrize("seed", range(40))
def test_scroll_shorthands_round_trip_random(seed):
    rng = random.Random(seed * 7919 + 41)
    lengths = ("0px", "10px", "-5px", "2em", "calc(10px + 1em)")
    pos_lps = ("0px", "10px", "25%", "auto", "calc(10px + 5%)")
    ob_vals = ("auto", "contain", "none", "chain")
    for _ in range(100):
        kind = rng.choice(
            (
                "scroll-margin",
                "scroll-margin-block",
                "scroll-margin-inline",
                "scroll-padding",
                "scroll-padding-block",
                "scroll-padding-inline",
                "overscroll-behavior",
            )
        )
        if kind == "scroll-margin":
            vals = [rng.choice(lengths) for _ in range(rng.randint(1, 4))]
            text = f"scroll-margin: {' '.join(vals)}"
        elif kind in ("scroll-margin-block", "scroll-margin-inline"):
            vals = [rng.choice(lengths) for _ in range(rng.randint(1, 2))]
            text = f"{kind}: {' '.join(vals)}"
        elif kind == "scroll-padding":
            vals = [rng.choice(pos_lps) for _ in range(rng.randint(1, 4))]
            text = f"scroll-padding: {' '.join(vals)}"
        elif kind in ("scroll-padding-block", "scroll-padding-inline"):
            vals = [rng.choice(pos_lps) for _ in range(rng.randint(1, 2))]
            text = f"{kind}: {' '.join(vals)}"
        else:
            vals = [rng.choice(ob_vals) for _ in range(rng.randint(1, 2))]
            text = f"overscroll-behavior: {' '.join(vals)}"
        _assert_block_round_trips(text)


@pytest.mark.parametrize("seed", range(40))
def test_mask_shorthand_round_trip_random(seed):
    rng = random.Random(seed * 7919 + 43)
    images = ("none", "url(a.png)", "linear-gradient(red, blue)")
    positions = ("0% 0%", "center", "left 10px top 20px")
    sizes = ("", "/ cover", "/ contain", "/ 50% auto", "/ 10px 20px")
    repeats = ("repeat", "no-repeat", "repeat-x", "space round")
    boxes = ("border-box", "padding-box", "content-box", "fill-box", "view-box")
    composites = ("add", "subtract", "intersect", "exclude")
    modes = ("match-source", "alpha", "luminance")
    for _ in range(60):
        layers = []
        for _ in range(rng.randint(1, 3)):
            parts = [rng.choice(images)]
            if rng.random() < 0.7:
                pos = rng.choice(positions)
                sz = rng.choice(sizes)
                parts.append(f"{pos} {sz}".strip())
            if rng.random() < 0.5:
                parts.append(rng.choice(repeats))
            if rng.random() < 0.5:
                parts.append(rng.choice(boxes))
                if rng.random() < 0.4:
                    parts.append("no-clip" if rng.random() < 0.5 else rng.choice(boxes))
            elif rng.random() < 0.3:
                parts.append("no-clip")
            if rng.random() < 0.5:
                parts.append(rng.choice(composites))
            if rng.random() < 0.5:
                parts.append(rng.choice(modes))
            layers.append(" ".join(parts))
        extra = rng.choice(("", "; mask-mode: alpha", "; mask-composite: add"))
        text = f"mask: {', '.join(layers)}{extra}"
        _assert_block_round_trips(text)
