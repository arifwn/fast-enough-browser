"""Unit tests for the CSS Syntax parser.

The conformance suite covers the bulk of the parser; these tests focus on
behaviour it represents poorly: !important details, nested rules in block
contents, custom properties containing blocks, ParseError placement, very
deep nesting and linear-time scaling.
"""

import gc
import random
import time

import pytest

from fastenough.css import parser, tokenizer
from fastenough.css.parser import (
    AtRule,
    Declaration,
    ParseError,
    QualifiedRule,
)


def _value_shapes(declaration):
    return [
        (type(component).__name__, getattr(component, "value", None))
        for component in declaration.value
    ]


def test_parse_declaration_happy_path():
    declaration = parser.parse_declaration("color: red")

    assert isinstance(declaration, Declaration)
    assert declaration.name == "color"
    assert declaration.important is False
    assert _value_shapes(declaration) == [("IdentToken", "red")]


@pytest.mark.parametrize(
    "text",
    [
        pytest.param("color: ", id="space"),
        pytest.param("color:\t", id="tab"),
        pytest.param("color:", id="nothing"),
    ],
)
def test_declaration_value_is_trimmed(text):
    assert parser.parse_declaration(text).value == []


def test_declaration_value_trimmed_at_both_ends():
    declaration = parser.parse_declaration("color:  red  ")

    assert _value_shapes(declaration) == [("IdentToken", "red")]


@pytest.mark.parametrize(
    ("text", "important"),
    [
        pytest.param("color: red !important", True, id="plain"),
        pytest.param("color: red !IMPORTANT", True, id="uppercase"),
        pytest.param("color: red ! important", True, id="space-after-bang"),
        pytest.param("color: red /**/ ! /**/ important", True, id="comments-around"),
        pytest.param("color: red !important!", False, id="trailing-bang"),
        pytest.param("color: red important", False, id="missing-bang"),
        pytest.param("color: red !\u0130mportant", False, id="non-ascii"),
    ],
)
def test_important(text, important):
    declaration = parser.parse_declaration(text)

    assert declaration.important is important


def test_important_is_removed_from_the_value():
    declaration = parser.parse_declaration("color: red /**/ ! /**/ important")

    assert _value_shapes(declaration) == [("IdentToken", "red")]


def test_parse_declaration_stops_at_semicolon():
    # "Parse a declaration" consumes one declaration; a semicolon and a second
    # declaration are extra input. (The suite's tinycss2 reference consumes
    # both, which is why one_declaration-12 and -14 are expected failures.)
    assert parser.parse_declaration("color: red; margin: 0") == ParseError(
        "extra-input"
    )


def test_parse_declaration_list_drops_at_rules():
    declarations = parser.parse_declaration_list(
        "@import 'x.css'; color: red; @media screen { a { b: c } }"
    )

    assert [type(declaration).__name__ for declaration in declarations] == [
        "Declaration"
    ]
    assert declarations[0].name == "color"


def test_parse_block_contents_returns_declarations_and_nested_rules():
    result = parser.parse_block_contents(
        "a{color:red} color: blue; @media screen { b { x: y } }"
    )

    assert [type(item).__name__ for item in result] == [
        "QualifiedRule",
        "Declaration",
        "AtRule",
    ]


def test_rule_content_is_raw_component_values():
    rule = parser.parse_rule("a { color: red; margin: 0 }")

    assert isinstance(rule, QualifiedRule)
    assert [type(item).__name__ for item in rule.content][:1] == ["WhitespaceToken"]
    declarations = parser.parse_block_contents(rule.content)

    assert [declaration.name for declaration in declarations] == [
        "color",
        "margin",
    ]


def test_nested_rule_inside_rule_block():
    outer = parser.parse_block_contents("a { b { color: red } }")[0]
    inner_rules = parser.parse_block_contents(outer.content)

    assert isinstance(inner_rules[0], QualifiedRule)
    assert inner_rules[0].prelude[0].value == "b"


def test_at_rule_content_is_raw_component_values():
    at_rule = parser.parse_rule("@media screen { a { b: c } }")

    assert isinstance(at_rule, AtRule)
    assert at_rule.content is not None
    rules = parser.parse_block_contents(at_rule.content)

    assert isinstance(rules[0], QualifiedRule)


@pytest.mark.parametrize(
    ("text", "valid"),
    [
        pytest.param("--foo: { a: b }", True, id="custom-property"),
        pytest.param("foo: { a: b }", True, id="block-only-value"),
        pytest.param("foo: { a: b } x", False, id="block-and-more"),
        pytest.param("foo: x { a: b }", False, id="more-and-block"),
    ],
)
def test_curly_block_value_rule(text, valid):
    declaration = parser.parse_declaration(text)

    assert isinstance(declaration, Declaration) is valid


def test_parse_rule_shapes():
    assert isinstance(parser.parse_rule("a{x:y}"), QualifiedRule)
    assert isinstance(parser.parse_rule("@media screen{}"), AtRule)
    assert parser.parse_rule("") == ParseError("empty")
    assert parser.parse_rule("a{x:y} b{}") == ParseError("extra-input")
    assert parser.parse_rule("foo") == ParseError("invalid")


def test_parse_error_placement_in_stylesheet():
    rules = parser.parse_stylesheet("a { color: red } foo")

    assert [type(rule).__name__ for rule in rules] == [
        "QualifiedRule",
        "ParseError",
    ]
    assert rules[1] == ParseError("invalid")


def test_parse_error_placement_in_declaration_list():
    items = parser.parse_declaration_list("z;a:b")

    assert [type(item).__name__ for item in items] == [
        "ParseError",
        "Declaration",
    ]
    assert items[0] == ParseError("invalid")


def test_parse_error_placement_in_block_contents():
    items = parser.parse_block_contents("z;a:b")

    assert [type(item).__name__ for item in items] == [
        "ParseError",
        "Declaration",
    ]


@pytest.mark.parametrize(
    ("function", "text", "kind"),
    [
        pytest.param(
            parser.parse_component_value, "", "empty", id="component-value-empty"
        ),
        pytest.param(
            parser.parse_component_value,
            "a b",
            "extra-input",
            id="component-value-extra",
        ),
        pytest.param(parser.parse_declaration, "", "empty", id="declaration-empty"),
        pytest.param(
            parser.parse_declaration, "foo", "invalid", id="declaration-invalid"
        ),
    ],
)
def test_single_item_entry_points_return_errors(function, text, kind):
    assert function(text) == ParseError(kind)


def test_entry_points_accept_token_lists():
    tokens = tokenizer.tokenize("color: red")

    assert isinstance(parser.parse_declaration(tokens), Declaration)
    assert len(parser.parse_stylesheet(tokenizer.tokenize("a{color:red}"))) == 1


def test_comma_separated_component_values():
    groups = parser.parse_comma_separated_component_values("a, b c,")

    assert len(groups) == 2
    assert groups[1][1].value == "b"


def test_unicode_range_descriptor_entry_point():
    values = parser.parse_unicode_range_descriptor("u+1-2")

    assert isinstance(values[0], tokenizer.UnicodeRangeToken)
    assert (values[0].start, values[0].end) == (1, 2)


def test_deeply_nested_blocks_do_not_recurse():
    text = "(" * 100_000 + ")" * 100_000

    values = parser.parse_component_value_list(text)

    assert len(values) == 1
    assert isinstance(values[0], parser.SimpleBlock)


@pytest.mark.parametrize(
    "text",
    [
        pytest.param("a { color: red }", id="rule"),
        pytest.param('input[type="hidden" i]', id="attribute-selector"),
        pytest.param("calc(1px + 2%)", id="function"),
        pytest.param("url( foo )", id="url"),
        pytest.param("a{b:c", id="unclosed-block"),
        pytest.param("calc(1px", id="unclosed-function"),
        pytest.param("[](){}", id="empty-blocks"),
        pytest.param("a\\41 b", id="escape"),
        pytest.param("\\28 x(a) \\66 oo(b)", id="escaped-function-name"),
        pytest.param("\\28 x(a", id="escaped-unclosed-function"),
        pytest.param("", id="empty"),
    ],
)
def test_parser_source_text_round_trips(text):
    values = parser.parse_component_value_list(text)

    assert parser.source_text(values) == tokenizer.preprocess(text)


def test_function_keeps_its_name_as_written():
    (function,) = parser.parse_component_value_list("\\28 x(a)")

    assert function.name == "(x"
    assert function.name_source_text == "\\28 x"
    assert parser.source_text([function]) == "\\28 x(a)"


def test_hand_built_function_writes_its_name():
    function = parser.Function("calc", [])

    assert function.name_source_text == "calc"
    assert parser.source_text([function]) == "calc()"


def test_no_input_raises():
    entry_points = [
        tokenizer.tokenize,
        parser.parse_stylesheet,
        parser.parse_stylesheet_contents,
        parser.parse_rule_list,
        parser.parse_rule,
        parser.parse_declaration,
        parser.parse_declaration_list,
        parser.parse_block_contents,
        parser.parse_component_value,
        parser.parse_component_value_list,
        parser.parse_comma_separated_component_values,
    ]
    alphabet = "ab{}[]()'\"\\/*;:!#@ \n\r\f\0-+.,%0123456789uU?~|^$=<>&\ud800\u00e9"
    random_source = random.Random(20261202)
    for _ in range(200):
        text = "".join(
            random_source.choice(alphabet) for _ in range(random_source.randrange(60))
        )
        for entry_point in entry_points:
            try:
                entry_point(text)
            except Exception as error:
                raise AssertionError(
                    f"{entry_point.__name__}({text!r}) raised {error!r}"
                ) from error


def _best_times(operation, small_text, large_text, runs=5):
    """Best-of-``runs`` timings for both sizes, measured alternately.

    The inputs take tens of milliseconds, so a collection during a run can
    dominate the measurement. Interleaving the sizes also keeps the two runs
    under comparable machine load; measuring all small runs first and then all
    large ones made the ratio swing between about 2x and 7x on a noisy machine.
    """
    best_small = best_large = None
    gc.disable()
    try:
        for _ in range(runs):
            for text, small in ((small_text, True), (large_text, False)):
                gc.collect()
                start = time.perf_counter()
                operation(text)
                elapsed = time.perf_counter() - start
                if small:
                    if best_small is None or elapsed < best_small:
                        best_small = elapsed
                elif best_large is None or elapsed < best_large:
                    best_large = elapsed
    finally:
        gc.enable()
    return best_small, best_large


def _long_string(size):
    return "'" + "a" * size + "'"


def _long_comment(size):
    return "/*" + "a" * size + "*/"


def _long_ident(size):
    return "a" * size


def _long_unterminated_url(size):
    return "url(" + "a" * size


def _many_rules(size):
    return "a{color:red;}" * size


def _many_declarations(size):
    return "color:red;" * size


def _nested_blocks(size):
    return "{" * size + "}" * size


@pytest.mark.slow
@pytest.mark.parametrize(
    ("operation", "build", "size"),
    [
        pytest.param(tokenizer.tokenize, _long_string, 500_000, id="long-string"),
        pytest.param(tokenizer.tokenize, _long_comment, 10_000_000, id="long-comment"),
        pytest.param(tokenizer.tokenize, _long_ident, 700_000, id="long-ident"),
        pytest.param(
            tokenizer.tokenize, _long_unterminated_url, 200_000, id="long-url"
        ),
        pytest.param(parser.parse_stylesheet, _many_rules, 10_000, id="many-rules"),
        pytest.param(
            parser.parse_declaration_list,
            _many_declarations,
            10_000,
            id="many-declarations",
        ),
        pytest.param(
            parser.parse_component_value_list,
            _nested_blocks,
            20_000,
            id="nested-blocks",
        ),
    ],
)
def test_parsing_time_grows_linearly(operation, build, size):
    small_time, large_time = _best_times(operation, build(size), build(size * 4))

    assert large_time < small_time * 6, (
        f"parsing 4x the input took {large_time / small_time:.1f}x as long"
    )


# The speculative early exits must not change what parse_block_contents returns.


def _reference_block_contents(input):
    """Today's algorithm: a declaration attempt without the early exits.

    Mirrors ``parse_block_contents`` but calls ``_consume_declaration``
    without the speculative mode, so a failed attempt consumes the remnants
    of a bad declaration up to the stop token, as before the early exits.
    """
    stream = parser._normalize(input)
    result = []
    while not stream.empty:
        item = stream.next_token
        if item.type == "}":
            break
        if item.type in ("whitespace", "semicolon"):
            stream.consume()
            continue
        if item.type == "at-keyword":
            result.append(parser._consume_at_rule(stream, nested=True))
            continue
        stream.mark()
        declaration = parser._consume_declaration(stream, nested=True)
        if declaration is not None:
            stream.discard_mark()
            result.append(declaration)
            continue
        stream.restore_mark()
        rule = parser._consume_qualified_rule(
            stream, stop_type="semicolon", nested=True
        )
        if rule is not None:
            result.append(rule)
        elif stream.next_token is not None and stream.next_token.type == "}":
            break
        else:
            result.append(ParseError("invalid"))
    return result


def _dump_component_values(values):
    """A structural dump: types, names, source text and closed flags."""
    dumped = []
    for value in values:
        if isinstance(value, parser.SimpleBlock):
            dumped.append(
                (
                    "block",
                    value.type,
                    value.closed,
                    _dump_component_values(value.content),
                )
            )
        elif isinstance(value, parser.Function):
            dumped.append(
                (
                    "function",
                    value.name,
                    value.closed,
                    _dump_component_values(value.arguments),
                )
            )
        elif isinstance(value, ParseError):
            dumped.append(("error", value.kind))
        else:
            dumped.append((value.type, parser.source_text([value])))
    return dumped


def _dump_block_contents(items):
    """A structural dump of declarations, rules and ParseError nodes."""
    dumped = []
    for item in items:
        if isinstance(item, Declaration):
            dumped.append(
                (
                    "declaration",
                    item.name,
                    item.important,
                    _dump_component_values(item.value),
                )
            )
        elif isinstance(item, QualifiedRule):
            dumped.append(
                (
                    "qualified rule",
                    _dump_component_values(item.prelude),
                    _dump_component_values(item.content),
                )
            )
        elif isinstance(item, AtRule):
            dumped.append(
                (
                    "at-rule",
                    item.name,
                    item.content is None,
                    _dump_component_values(item.prelude),
                    None
                    if item.content is None
                    else _dump_component_values(item.content),
                )
            )
        else:
            dumped.append(("error", item.kind))
    return dumped


# Token soup for the randomized inputs: names, custom property names,
# separators, !important in its spellings (including a non-ASCII lookalike),
# blocks closed and unclosed, nested blocks, functions, strings, numbers,
# comments, at-rules, and cut-off text via the trailing slice below.
_SOUP = [
    "a",
    "b",
    "x",
    "color",
    "font",
    "hover",
    "important",
    "IMPORTANT",
    "\u0131mportant",
    "--x",
    "--a",
    "--",
    "red",
    "12",
    "0.5",
    "50%",
    "1px",
    ":",
    ";",
    "!",
    " ",
    "\n",
    ",",
    "(",
    ")",
    "[",
    "]",
    "{",
    "}",
    "{}",
    "{x}",
    "{ }",
    "{{}}",
    "{(}",
    "{[}",
    "f(",
    "func(a)",
    "calc(1 +",
    "var(--x)",
    '"s"',
    "'t'",
    "/*c*/",
    "@media",
    "@x",
    "@;",
    "u+1-2",
    "&",
    ">",
    "+",
    "~",
    ".",
    "#",
    "*",
    "=",
]
_NAMES = ["a", "b", "x", "color", "font", "hover", "important", "--x", "--a", "--"]
_VALUES = [
    "red",
    "12",
    "1px 2px",
    "{}",
    "{x}",
    "(a)",
    "[a]",
    "f(1)",
    "!",
    "!important",
    "!IMPORTANT",
    "! important",
    "red !important",
    "{} !important",
    "{} {}",
    "red {}",
    "{} !",
    "{} ! junk",
]


def _random_block_text(rng):
    """Half token soup, half declarations with block values and tails."""
    if rng.random() < 0.5:
        text = "".join(rng.choice(_SOUP) for _ in range(rng.randrange(1, 30)))
    else:
        text = " ".join(
            f"{rng.choice(_NAMES)}:{rng.choice(_VALUES)}"
            for _ in range(rng.randrange(1, 8))
        )
        if rng.random() < 0.3:
            text += rng.choice([";", " !important", "}", "}}"])
    if rng.random() < 0.3:
        text = text[: rng.randrange(len(text) + 1)]
    return text


def test_block_contents_early_exits_match_the_old_algorithm():
    rng = random.Random(20261205)
    string_mismatches = []
    content_mismatches = []
    cases = 0

    while cases < 2400:
        cases += 1
        text = _random_block_text(rng)
        new = _dump_block_contents(parser.parse_block_contents(text))
        old = _dump_block_contents(_reference_block_contents(text))
        if new != old:
            string_mismatches.append(text)
        rule = parser.parse_rule("x{" + text + "}")
        if isinstance(rule, ParseError):
            continue
        new = _dump_block_contents(parser.parse_block_contents(rule.content))
        old = _dump_block_contents(_reference_block_contents(rule.content))
        if new != old:
            content_mismatches.append(text)

    assert not string_mismatches, (
        f"{len(string_mismatches)} mismatching strings, first: {string_mismatches[0]!r}"
    )
    assert not content_mismatches, (
        f"{len(content_mismatches)} mismatching contents, "
        f"first: {content_mismatches[0]!r}"
    )
