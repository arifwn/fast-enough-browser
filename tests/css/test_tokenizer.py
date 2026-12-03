"""Unit tests for the CSS Syntax tokenizer.

The conformance suite covers the bulk of the tokenizer; these tests focus on
the corners it represents poorly: preprocessing, escapes at EOF, URLs, number
representations, unicode ranges, comments and the source text round trip.
"""

import math
import random
import sys

import pytest

from fastenough.css import tokenizer
from fastenough.css.tokenizer import (
    BadStringToken,
    BadURLToken,
    DimensionToken,
    IdentToken,
    NumberToken,
    ParseError,
    PercentageToken,
    UnicodeRangeToken,
    URLToken,
    WhitespaceToken,
)


def _types(text, **kwargs):
    return [type(token).__name__ for token in tokenizer.tokenize(text, **kwargs)]


def _single(text, cls, **kwargs):
    tokens = tokenizer.tokenize(text, **kwargs)

    assert len(tokens) == 1
    assert isinstance(tokens[0], cls)
    return tokens[0]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        pytest.param(
            "a\r\nb", ["IdentToken", "WhitespaceToken", "IdentToken"], id="crlf"
        ),
        pytest.param("a\rb", ["IdentToken", "WhitespaceToken", "IdentToken"], id="cr"),
        pytest.param("a\fb", ["IdentToken", "WhitespaceToken", "IdentToken"], id="ff"),
        pytest.param("\0", ["IdentToken"], id="null"),
        pytest.param("\ud800", ["IdentToken"], id="surrogate"),
        pytest.param("a\u0000b", ["IdentToken"], id="null-inside-ident"),
    ],
)
def test_input_preprocessing(text, expected):
    assert _types(text) == expected


def test_input_preprocessing_values():
    assert tokenizer.tokenize("a\r\nb")[1].source_text == "\n"
    assert tokenizer.tokenize("\0")[0].value == "\ufffd"
    assert tokenizer.tokenize("\ud800")[0].value == "\ufffd"


@pytest.mark.parametrize(
    ("text", "value"),
    [
        pytest.param("\\41", "A", id="hex"),
        pytest.param("\\26 B", "&B", id="hex-followed-by-space"),
        pytest.param("\\\u00e9", "\u00e9", id="non-hex"),
        pytest.param("\\110000", "\ufffd", id="too-large"),
        pytest.param("\\d800", "\ufffd", id="surrogate"),
        pytest.param("\\0", "\ufffd", id="zero"),
        pytest.param("\\", "\ufffd", id="escaped-eof"),
    ],
)
def test_escaped_code_points(text, value):
    assert _single(text, IdentToken).value == value


def test_string_escape_at_eof():
    tokens = tokenizer.tokenize('"abc\\')

    assert isinstance(tokens[0], tokenizer.StringToken)
    assert tokens[0].value == "abc"
    assert tokens[1] == ParseError("eof-in-string")


def test_bad_string_reconsumes_newline():
    tokens = tokenizer.tokenize("'a\nb")

    assert isinstance(tokens[0], BadStringToken)
    assert isinstance(tokens[1], WhitespaceToken)
    assert tokens[2].value == "b"


def test_escaped_newline_in_string_is_dropped():
    assert _single("'a\\\nb'", tokenizer.StringToken).value == "ab"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        pytest.param("url(foo)", [URLToken], id="unquoted"),
        pytest.param("url( foo )", [URLToken], id="whitespace"),
        pytest.param(
            'url("foo")',
            [tokenizer.FunctionToken, tokenizer.StringToken, tokenizer.CloseParenToken],
            id="quoted-is-function",
        ),
        pytest.param(
            "url( 'foo' )",
            [
                tokenizer.FunctionToken,
                tokenizer.WhitespaceToken,
                tokenizer.StringToken,
                tokenizer.WhitespaceToken,
                tokenizer.CloseParenToken,
            ],
            id="space-quoted",
        ),
        pytest.param("URL(foo)", [URLToken], id="case-insensitive"),
        pytest.param("url(foo bar)", [BadURLToken], id="bad-url"),
        pytest.param("url(a(b)", [BadURLToken], id="open-paren"),
        pytest.param("url(a\\ b)", [URLToken], id="escaped-space"),
        pytest.param("url(foo", [URLToken, ParseError], id="eof"),
        pytest.param("url()", [URLToken], id="empty"),
    ],
)
def test_url_tokens(text, expected):
    tokens = tokenizer.tokenize(text)

    assert [type(token) for token in tokens] == expected


def test_url_values():
    assert tokenizer.tokenize("url( foo )")[0].value == "foo"
    assert tokenizer.tokenize("url(a\\ b)")[0].value == "a b"
    assert tokenizer.tokenize("url(foo")[1] == ParseError("eof-in-url")


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        pytest.param("12", (12, True, "12"), id="integer"),
        pytest.param("+.5e-3", (0.0005, False, "+.5e-3"), id="decimal-exponent"),
        pytest.param("1E3", (1000.0, False, "1E3"), id="capital-exponent"),
        pytest.param("-0", (0, True, "-0"), id="negative-zero"),
        pytest.param(".5", (0.5, False, ".5"), id="leading-dot"),
        pytest.param("4e+2", (400.0, False, "4e+2"), id="explicit-plus"),
    ],
)
def test_number_representation(text, expected):
    token = _single(text, NumberToken)

    assert (token.value, token.is_integer, token.representation) == expected


def test_dimension_unit_and_representation():
    token = _single("12px", DimensionToken)

    assert (token.value, token.is_integer, token.unit) == (12, True, "px")
    assert token.representation == "12"


def test_escaped_dimension_unit():
    token = _single("3\\65-2", DimensionToken)

    assert token.unit == "e-2"
    assert token.representation == "3"


def test_percentage_representation():
    token = _single("50%", PercentageToken)

    assert (token.value, token.is_integer, token.representation) == (50, True, "50")


def test_very_long_number_does_not_raise():
    tokens = tokenizer.tokenize("9" * 5000)

    assert isinstance(tokens[0], NumberToken)
    assert tokens[0].is_integer is True


def test_huge_exponent_is_clamped_to_a_finite_number():
    token = _single("1e999999999", NumberToken)

    assert token.value == sys.float_info.max
    assert math.isfinite(token.value)


def test_unicode_range_needs_the_opt_in():
    default = tokenizer.tokenize("u+1")
    allowed = tokenizer.tokenize("u+1", unicode_ranges_allowed=True)

    assert [type(token) for token in default] == [IdentToken, NumberToken]
    assert isinstance(allowed[0], UnicodeRangeToken)
    assert (allowed[0].start, allowed[0].end) == (1, 1)


@pytest.mark.parametrize(
    ("text", "start", "end"),
    [
        pytest.param("u+1", 1, 1, id="single"),
        pytest.param("U+10-2F", 16, 47, id="range"),
        pytest.param("u+??", 0, 255, id="wildcards"),
        pytest.param("u+1??", 256, 511, id="mixed"),
    ],
)
def test_unicode_range_values(text, start, end):
    token = _single(text, UnicodeRangeToken, unicode_ranges_allowed=True)

    assert (token.start, token.end) == (start, end)


def test_unicode_range_stops_at_six_digits():
    tokens = tokenizer.tokenize("u+1000000-2", unicode_ranges_allowed=True)

    assert isinstance(tokens[0], UnicodeRangeToken)
    assert (tokens[0].start, tokens[0].end) == (0x100000, 0x100000)
    assert isinstance(tokens[1], NumberToken)
    assert tokens[1].value == 0


def test_unicode_range_requires_u_plus():
    tokens = tokenizer.tokenize("u +1", unicode_ranges_allowed=True)

    assert [type(token) for token in tokens] == [
        IdentToken,
        WhitespaceToken,
        NumberToken,
    ]


def test_comments_are_dropped():
    assert _types("a/**/b") == ["IdentToken", "IdentToken"]


def test_unterminated_comment_ends_input():
    assert _types("a/*") == ["IdentToken"]


def test_cdo_and_cdc():
    assert _types("<!-- -->") == [
        "CDOToken",
        "WhitespaceToken",
        "CDCToken",
    ]


@pytest.mark.parametrize(
    ("text", "kwargs"),
    [
        pytest.param("a", {}, id="ident"),
        pytest.param("foo(", {}, id="function"),
        pytest.param("@media", {}, id="at-keyword"),
        pytest.param("#id", {}, id="hash"),
        pytest.param('"text"', {}, id="string"),
        pytest.param("'a\nb'", {}, id="bad-string"),
        pytest.param("url(foo)", {}, id="url"),
        pytest.param("url(foo bar)", {}, id="bad-url"),
        pytest.param("+", {}, id="delim"),
        pytest.param("-12.5e2", {}, id="number"),
        pytest.param("50%", {}, id="percentage"),
        pytest.param("3px", {}, id="dimension"),
        pytest.param("u+1-2f", {"unicode_ranges_allowed": True}, id="unicode-range"),
        pytest.param(" \n\t", {}, id="whitespace"),
        pytest.param("<!--", {}, id="cdo"),
        pytest.param("-->", {}, id="cdc"),
        pytest.param(":;,[](){}", {}, id="punctuation"),
        pytest.param("\\41 b", {}, id="escape"),
        pytest.param("url(foo", {}, id="url-at-eof"),
        pytest.param('"text', {}, id="string-at-eof"),
    ],
)
def test_source_text_round_trips(text, kwargs):
    tokens = tokenizer.tokenize(text, **kwargs)
    source = "".join(
        token.source_text
        for token in tokens
        if not isinstance(token, tokenizer.ParseError)
    )

    assert source == tokenizer.preprocess(text)


def test_source_text_of_numeric_tokens_is_the_whole_token():
    percentage = _single("50%", PercentageToken)
    dimension = _single("3px", DimensionToken)
    number = _single("12", NumberToken)

    assert (percentage.representation, percentage.source_text) == ("50", "50%")
    assert (dimension.representation, dimension.source_text) == ("3", "3px")
    assert (number.representation, number.source_text) == ("12", "12")


def test_source_text_round_trips_random_input():
    # No "/" or "*": comments would be dropped and the comparison would fail.
    alphabet = "ab{}[]()'\"\\;:!#@ \n\r\f\0-+.,%0123456789uU?~|^$=<>&\ud800\u00e9"
    random_source = random.Random(20261203)
    for _ in range(500):
        text = "".join(
            random_source.choice(alphabet) for _ in range(random_source.randrange(60))
        )
        tokens = tokenizer.tokenize(text)
        source = "".join(
            token.source_text
            for token in tokens
            if not isinstance(token, tokenizer.ParseError)
        )
        assert source == tokenizer.preprocess(text), repr(text)


def test_selector_operators_are_delims_not_tokens():
    # CSS Syntax 3 has no ~= / |= / ^= / $= / *= / || tokens; the suite adds
    # them for its selector users, which is why those cases are expected
    # failures.
    tokens = tokenizer.tokenize("~=|=")

    assert [(type(token).__name__, token.value) for token in tokens] == [
        ("DelimToken", "~"),
        ("DelimToken", "="),
        ("DelimToken", "|"),
        ("DelimToken", "="),
    ]
