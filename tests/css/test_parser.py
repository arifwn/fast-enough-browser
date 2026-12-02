"""Unit tests for the CSS Syntax parser.

The conformance suite covers the bulk of the parser; these tests focus on
behaviour it represents poorly: !important details, nested rules in block
contents, custom properties containing blocks, ParseError placement, very
deep nesting and linear-time scaling.
"""

import random
import time
from importlib.resources import files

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


def test_user_agent_stylesheet_parses():
    path = files("fastenough") / "css" / "data" / "default_css" / "html.css"
    rules = parser.parse_stylesheet(path.read_text(encoding="utf-8"))

    errors = [rule for rule in rules if isinstance(rule, ParseError)]
    assert errors == []
    assert len(rules) > 100


def _best_time(operation, text, runs=3):
    best = None
    for _ in range(runs):
        start = time.perf_counter()
        operation(text)
        elapsed = time.perf_counter() - start
        if best is None or elapsed < best:
            best = elapsed
    return best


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
        pytest.param(tokenizer.tokenize, _long_string, 20_000, id="long-string"),
        pytest.param(tokenizer.tokenize, _long_comment, 20_000, id="long-comment"),
        pytest.param(tokenizer.tokenize, _long_ident, 20_000, id="long-ident"),
        pytest.param(tokenizer.tokenize, _long_unterminated_url, 20_000, id="long-url"),
        pytest.param(parser.parse_stylesheet, _many_rules, 2_000, id="many-rules"),
        pytest.param(
            parser.parse_declaration_list,
            _many_declarations,
            2_000,
            id="many-declarations",
        ),
        pytest.param(
            parser.parse_component_value_list,
            _nested_blocks,
            5_000,
            id="nested-blocks",
        ),
    ],
)
def test_parsing_time_grows_linearly(operation, build, size):
    small_time = _best_time(operation, build(size))
    large_time = _best_time(operation, build(size * 4))

    assert large_time < small_time * 6, (
        f"parsing 4x the input took {large_time / small_time:.1f}x as long"
    )
