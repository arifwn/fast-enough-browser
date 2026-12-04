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
