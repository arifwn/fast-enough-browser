"""Media query parsing, evaluation and serialization."""

import random

import pytest

from fastenough.css.media import MediaContext, parse_media_query_list

SCREEN = MediaContext()


def matches(query, **overrides):
    return parse_media_query_list(query).matches(MediaContext(**overrides))


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("all", True),
        ("screen", True),
        ("print", False),
        ("tv", False),
        ("handheld", False),
        ("only screen", True),
        ("not screen", False),
        ("not print", True),
        ("SCREEN", True),
        ("Screen", True),
        ("screen and (min-width: 600px)", True),
        ("screen and (min-width: 2000px)", False),
    ],
)
def test_media_types(query, expected):
    assert matches(query) is expected


@pytest.mark.parametrize(
    "query", ["only", "not", "and", "or", "layer", "only and (color)"]
)
def test_reserved_words_are_not_media_types(query):
    media = parse_media_query_list(query)

    assert str(media) == "not all"
    assert media.matches(SCREEN) is False


def test_a_bad_query_does_not_wipe_out_the_rest_of_the_list():
    assert str(parse_media_query_list("layer, screen")) == "not all, screen"
    assert matches("layer, screen") is True
    assert str(parse_media_query_list("screen and foo bar, print")) == "not all, print"
    assert matches("screen and foo bar, print", media_type="print") is True


def test_empty_list_matches_and_not_all_does_not():
    assert matches("") is True
    assert matches("not all") is False


@pytest.mark.parametrize("source", [" ", "\t\n", "/* a comment */", " /* x */ \n"])
def test_a_whitespace_only_prelude_is_the_empty_list(source):
    parsed = parse_media_query_list(source)

    assert parsed.queries == ()
    assert str(parsed) == ""
    assert parsed.matches(SCREEN) is True


@pytest.mark.parametrize("depth", [1, 31, 32])
def test_media_conditions_nest_up_to_the_limit(depth):
    parsed = parse_media_query_list("(" * depth + "width" + ")" * depth)

    assert parsed.queries != ()
    assert parsed.matches(SCREEN) is True


@pytest.mark.parametrize("depth", [33, 1_000, 10_000])
def test_media_conditions_deeper_than_the_limit_are_invalid(depth):
    parsed = parse_media_query_list("(" * depth + "width" + ")" * depth)

    assert str(parsed) == "not all"
    assert parsed.matches(SCREEN) is False


@pytest.mark.parametrize(
    ("query", "width", "expected"),
    [
        ("(width >= 600px)", 599, False),
        ("(width >= 600px)", 600, True),
        ("(width >= 600px)", 601, True),
        ("(600px <= width)", 599, False),
        ("(600px <= width)", 600, True),
        ("(400px < width < 800px)", 400, False),
        ("(400px < width < 800px)", 401, True),
        ("(400px < width < 800px)", 799, True),
        ("(400px < width < 800px)", 800, False),
        ("(800px > width > 400px)", 401, True),
        ("(800px > width > 400px)", 800, False),
    ],
)
def test_range_syntax(query, width, expected):
    assert matches(query, width=width) is expected


@pytest.mark.parametrize(
    "query",
    [
        "(400px < width > 800px)",
        "(400px <= width >= 800px)",
        "(width = = 600px)",
    ],
)
def test_mixed_or_broken_ranges_do_not_match(query):
    assert matches(query) is False


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("(min-width: 40em)", True),
        ("(min-width: 40.1em)", False),
        ("(min-width: 640px)", True),
        ("(max-width: 639px)", False),
    ],
)
def test_relative_lengths_use_the_initial_font_size(query, expected):
    assert matches(query, width=640) is expected


@pytest.mark.parametrize(
    ("query", "width", "expected"),
    [
        ("(min-width: 50vw)", 1000, True),
        ("(min-width: 50vw)", 400, True),
        ("(min-width: 150vw)", 400, False),
        ("(max-width: 40vw)", 400, False),
        ("(max-width: 150vw)", 400, True),
    ],
)
def test_viewport_units_use_the_context(query, width, expected):
    assert matches(query, width=width) is expected


@pytest.mark.parametrize(
    "query",
    [
        "(min-width)",
        "(max-height)",
        "(min-hover: hover)",
        "(max-grid: 1)",
        "(min-width > 5px)",
    ],
)
def test_min_max_prefixes_are_limited_to_range_features(query):
    assert matches(query) is False


def test_min_max_prefix_on_a_range_feature_works():
    assert matches("(min-resolution: 96dpi)") is True
    assert matches("(min-color: 8)") is True
    assert matches("(min-width: 600px)", width=600) is True
    assert matches("(max-width: 600px)", width=601) is False


@pytest.mark.parametrize(
    "query",
    ["(foo: bar)", "(width: red)", "foo(bar)", "(not a feature at all)"],
)
def test_unknown_terms_are_false_at_the_top_level(query):
    assert matches(query) is False


def test_three_valued_logic():
    assert matches("not (foo: bar)") is False
    assert matches("(foo: bar) or (width > 0)") is True
    assert matches("(foo: bar) and (width > 0)") is False
    assert matches("(foo: bar) or (width < 0)") is False


@pytest.mark.parametrize(
    "query",
    [
        "(a) and (b) or (c)",
        "(a) or (b) and (c)",
        "not (a) and (b)",
        "(a) (b)",
        "screen (a)",
        "screen and",
    ],
)
def test_mixing_and_or_without_parentheses_is_invalid(query):
    assert str(parse_media_query_list(query)) == "not all"


def test_nested_conditions_and_extra_parentheses():
    assert matches("not ((width < 0) and (height > 0))") is True
    assert matches("((width > 0))") is True
    assert matches("not ((width > 0) or (height < 0))") is False


@pytest.mark.parametrize(
    ("query", "overrides", "expected"),
    [
        ("(aspect-ratio: 16/9)", {}, True),
        ("(aspect-ratio: 16 / 9)", {}, True),
        ("(aspect-ratio: 4/3)", {}, False),
        ("(min-aspect-ratio: 1/1)", {}, True),
        ("(max-aspect-ratio: 1/1)", {}, False),
        ("(orientation: landscape)", {}, True),
        ("(orientation: portrait)", {}, False),
        ("(orientation: landscape)", {"width": 600, "height": 800}, False),
        ("(orientation: portrait)", {"width": 600, "height": 800}, True),
        ("(resolution: 1dppx)", {}, True),
        ("(resolution: 96dpi)", {}, True),
        ("(resolution: 1x)", {}, True),
        ("(resolution: 37.8dpcm)", {}, False),
        ("(max-resolution: 38dpcm)", {}, True),
        ("(min-resolution: 96dpi)", {}, True),
        ("(resolution: infinite)", {}, False),
        ("(color)", {}, True),
        ("(color: 8)", {}, True),
        ("(color: 0)", {}, False),
        ("(min-color: 8)", {}, True),
        ("(monochrome)", {}, False),
        ("(color-index)", {}, False),
        ("(grid)", {}, False),
        ("(grid: 0)", {}, True),
        ("(grid: 1)", {}, False),
        ("(hover: hover)", {}, True),
        ("(hover)", {}, True),
        ("(any-hover: none)", {}, False),
        ("(pointer: fine)", {}, True),
        ("(pointer: coarse)", {}, False),
        ("(any-pointer: coarse)", {}, False),
        ("(update: fast)", {}, True),
        ("(update: none)", {}, False),
        ("(scripting)", {}, False),
        ("(scripting: none)", {}, True),
        ("(scripting: enabled)", {}, False),
        ("(prefers-color-scheme: light)", {}, True),
        ("(prefers-color-scheme: dark)", {}, False),
        ("(prefers-reduced-motion: no-preference)", {}, True),
        ("(prefers-reduced-motion: reduce)", {}, False),
        ("(device-width: 1280px)", {}, True),
        ("(device-height: 720px)", {}, True),
        ("(device-aspect-ratio: 16/9)", {}, True),
    ],
)
def test_feature_table(query, overrides, expected):
    assert matches(query, **overrides) is expected


def test_unknown_feature_values_are_unknown_not_invalid():
    media = parse_media_query_list("(hover: sideways)")

    assert str(media) == "(hover: sideways)"
    assert media.matches(SCREEN) is False


def test_tokens_are_ascii_case_insensitive():
    assert matches("(MIN-WIDTH: 600PX)") is True
    assert matches("(HOVER: HOVER)") is True
    assert matches("(ORIENTATION: LANDSCAPE)") is True


def test_serialization_normalizes_and_keeps_invalid_queries():
    media = parse_media_query_list(
        "SCREEN, not  PRINT, layer, (MIN-WIDTH: 600PX), ((width > 0)), (foo: bar)"
    )

    assert str(media) == (
        "screen, not print, not all, (min-width: 600px), ((width > 0)), (foo: bar)"
    )


def test_only_is_dropped_from_the_normalized_form():
    assert str(parse_media_query_list("only SCREEN")) == "screen"


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("screen,", "screen, not all"),
        ("screen,,print", "screen, not all, print"),
        ("(width:600px)", "(width: 600px)"),
        ("(WIDTH : 600PX)", "(width: 600px)"),
        ("(width>=600px)", "(width >= 600px)"),
        ("(400px<width<=800px)", "(400px < width <= 800px)"),
        ("(min-aspect-ratio:16/9)", "(min-aspect-ratio: 16 / 9)"),
        ("(aspect-ratio:16)", "(aspect-ratio: 16)"),
        ("(color)", "(color)"),
    ],
)
def test_serialization_matches_cssom(source, expected):
    assert str(parse_media_query_list(source)) == expected


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("(min-width: 600 px)", "(min-width: 600 px)"),
        ("(width > 1 px)", "(width > 1 px)"),
        ("(foo: bar baz)", "(foo: bar baz)"),
        ("(min-width: 1px 2px)", "(min-width: 1px 2px)"),
        ("(width:   10px    20px)", "(width: 10px 20px)"),
        ("(width < = 600px)", "(width < = 600px)"),
        ("(width <= 600px)", "(width <= 600px)"),
        ("(aspect-ratio: 16/ 9)", "(aspect-ratio: 16 / 9)"),
        (r"(orientation: a\ b)", r"(orientation: a\ b)"),
        (r"(\77 idth: 1px)", r"(\77 idth: 1px)"),
    ],
)
def test_serialization_keeps_whitespace_between_value_tokens(source, expected):
    assert str(parse_media_query_list(source)) == expected


@pytest.mark.parametrize("source", ["(min-width: 600 px)", "(width > 1 px)"])
def test_serialization_does_not_make_an_invalid_query_match(source):
    media = parse_media_query_list(source)

    assert media.matches(SCREEN) is False
    assert str(media) == source
    assert parse_media_query_list(str(media)).matches(SCREEN) is False


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("screen,", "screen, not all"),
        ("screen, ", "screen, not all"),
        ("screen , ", "screen, not all"),
        (",", "not all, not all"),
        (", ", "not all, not all"),
        ("screen,,print", "screen, not all, print"),
        ("a, ,b", "a, not all, b"),
    ],
)
def test_serialization_adds_one_not_all_for_a_trailing_comma(source, expected):
    assert str(parse_media_query_list(source)) == expected


_TYPES = ("screen", "print", "all", "SCREEN", "foo")
_GENERAL_ENCLOSED = (
    "(foo bar)",
    "foo(bar)",
    "(foo: bar baz)",
    "(not (hover))",
    "((width > 0))",
    "(width < = 600px)",
)
_FEATURE_NAMES = (
    "width",
    "min-width",
    "max-width",
    "WIDTH",
    "aspect-ratio",
    "orientation",
    "hover",
    "pointer",
    "color",
    "foo",
    r"\77 idth",
)
_FEATURE_VALUES = (
    "600px",
    "600 px",
    "600PX",
    "1e3px",
    "16/9",
    "16 / 9",
    "a b",
    "calc(1px + 2px)",
    "hover",
    r"\77 idth",
    r"a\ b",
    '"x y"',
    "landscape",
    "10px 20px",
)


def _random_spacing(rng):
    return rng.choice(("", " ", "  ", "   "))


def _random_feature(rng):
    if rng.random() < 0.15:
        return rng.choice(_GENERAL_ENCLOSED)
    name = rng.choice(_FEATURE_NAMES)
    if rng.random() < 0.2:
        return f"({name})"
    value = rng.choice(_FEATURE_VALUES)
    if rng.random() < 0.4:
        return f"({name}{_random_spacing(rng)}:{_random_spacing(rng)}{value})"
    operator = rng.choice(("<", "<=", ">", ">=", "=", "< =", "> ="))
    if rng.random() < 0.5:
        return f"({name}{_random_spacing(rng)}{operator}{_random_spacing(rng)}{value})"
    return f"({value}{_random_spacing(rng)}{operator}{_random_spacing(rng)}{name})"


def _random_query(rng):
    feature = _random_feature(rng)
    kind = rng.randrange(7)
    if kind == 0:
        return rng.choice(_TYPES)
    if kind == 1:
        return _random_spacing(rng).join(
            (rng.choice(("only", "not")), rng.choice(_TYPES))
        )
    if kind == 2:
        return feature
    if kind == 3:
        return _random_spacing(rng).join((rng.choice(_TYPES), "and", feature))
    if kind == 4:
        return _random_spacing(rng).join((feature, "and", _random_feature(rng)))
    if kind == 5:
        return _random_spacing(rng).join((feature, "or", _random_feature(rng)))
    return _random_spacing(rng).join(("not", feature))


def _random_media_query_list(rng):
    queries = [_random_query(rng) for _ in range(rng.randint(1, 4))]
    separator = rng.choice((",", ", ", " ,", " , ", ",,", ", ,", ",, ", ", , "))
    source = separator.join(queries)
    if rng.random() < 0.3:
        source = rng.choice((",", ", ", " ,", " , ")) + source
    if rng.random() < 0.3:
        source += rng.choice((",", ", ", " , ", " ,"))
    return source


def test_serialization_round_trip_preserves_meaning():
    rng = random.Random(20261204)
    contexts = (
        SCREEN,
        MediaContext(width=300, height=400),
        MediaContext(width=800, height=600),
        MediaContext(media_type="print"),
        MediaContext(hover="none", pointer="coarse"),
    )
    for _ in range(2000):
        source = _random_media_query_list(rng)
        media = parse_media_query_list(source)
        text = str(media)
        reparsed = parse_media_query_list(text)
        assert str(reparsed) == text, (source, text)
        for context in contexts:
            assert reparsed.matches(context) == media.matches(context), (source, text)


CONTEXTS = (
    SCREEN,
    MediaContext(width=300, height=400),
    MediaContext(width=800, height=600),
    MediaContext(media_type="print"),
    MediaContext(hover="none", pointer="coarse"),
)


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        # Media types keep their escapes: the decoded type "a b" is one
        # identifier, and "(orientation" is a type, not a feature.
        (r"screen, not a\ b", r"screen, not a\ b"),
        (r"\(orientation", r"\(orientation"),
        (r"\31 0", r"\31 0"),
        (r"\73 creen", "screen"),
        # A function named by a no-break space is not a feature in
        # parentheses; Python's str.split() would have dropped it.
        ("\u00a0(width)", "\u00a0(width)"),
        ("not \u00a0(width)", "not \u00a0(width)"),
        # Strings inside <general-enclosed> keep their case and spacing.
        ('(FOO "A  B")', '(foo "A  B")'),
        # An escaped function name keeps its escape.
        (r"(foo \28 x(a))", r"(foo \28 x(a))"),
        # Input cut off at the end is closed, as the parser closes it.
        ("(foo (bar", "(foo (bar))"),
        ("(foo url(x", "(foo url(x))"),
        ("(foo 'q", '(foo "q")'),
        ("(foo a\\", "(foo a\ufffd)"),
        ("(foo a\\31", "(foo a\\31 )"),
    ],
)
def test_serialization_keeps_escapes_and_closes_cut_off_input(source, expected):
    media = parse_media_query_list(source)
    text = str(media)

    assert text == expected
    reparsed = parse_media_query_list(text)
    assert str(reparsed) == text
    for context in CONTEXTS:
        assert reparsed.matches(context) == media.matches(context)


_SOUP = (
    "screen",
    "print",
    "all",
    "SCREEN",
    "foo",
    "only",
    "not",
    "and",
    "or",
    ",",
    ", ",
    " ",
    "  ",
    "\t",
    "\n",
    "\u00a0",
    "(",
    ")",
    "(width",
    "(min-width",
    "(max-width",
    "(WIDTH",
    "(height",
    "(orientation",
    "(hover",
    "(aspect-ratio",
    "(resolution",
    "(foo",
    ":",
    " : ",
    "<",
    "<=",
    ">",
    ">=",
    "=",
    " < = ",
    "600px",
    "600 px",
    "600PX",
    "1e3px",
    "16/9",
    "16 / 9",
    "a b",
    "calc(1px + 2px)",
    "hover",
    "none",
    "landscape",
    "2dppx",
    "2x",
    "/",
    "-",
    "+",
    "1",
    "0",
    "50%",
    "#abc",
    "foo(bar  Baz)",
    "[a]",
    "{b}",
    "%",
    ";",
    "!",
    r"\77 idth",
    r"a\ b",
    r"\31 0",
    r"\7f",
    r"\0",
    "\\",
    "\\\\",
    '"s  S"',
    "'q",
    '"abc',
    "url(x)",
    "url(x",
    "url( a b",
    "@x",
    r"#\31 a",
    "--x",
    "u+1f",
    "-.5",
)


def test_serialization_round_trip_of_token_soup():
    # Unstructured input reaches the corners the grammar-shaped generator
    # above does not: escapes in type position, no-break spaces, and
    # strings, URLs, escapes and blocks cut off by the end of the input.
    rng = random.Random(4)
    for _ in range(3000):
        source = "".join(rng.choice(_SOUP) for _ in range(rng.randint(1, 10)))
        media = parse_media_query_list(source)
        text = str(media)
        reparsed = parse_media_query_list(text)
        assert str(reparsed) == text, (source, text)
        for context in CONTEXTS:
            assert reparsed.matches(context) == media.matches(context), (source, text)


def test_media_query_list_accepts_component_values():
    from fastenough.css import parser

    component_values = parser.parse_component_value_list(
        "screen and (min-width: 600px)"
    )
    media = parse_media_query_list(component_values)

    assert media.matches(SCREEN) is True


@pytest.mark.parametrize(
    "query",
    [
        # Font-relative units use initial values: 16px and a 1.2 line height.
        "(width: 50rex)",
        "(width: 25cap)",
        "(width: 20rcap)",
        "(width: 25ric)",
        "(width: 20rlh)",
        "(width: 100dvw) and (height: 100svh)",
        "(width: 100lvi) and (height: 100vb)",
    ],
)
def test_the_new_units_in_media_queries(query):
    width = {"25cap": 320, "20rcap": 256, "25ric": 400, "20rlh": 384}
    size = next((px for unit, px in width.items() if unit in query), None)
    if size is None:
        size = 400
    assert matches(query, width=size, height=300)
