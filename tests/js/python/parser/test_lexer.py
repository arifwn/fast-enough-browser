from __future__ import annotations

import sys

import pytest

from fastenough.js.api.strings import to_code_units
from fastenough.js.python.parser.errors import JSSyntaxError
from fastenough.js.python.parser.lexer import Lexer, is_id_continue, is_id_start


def tokens(source: str, *, module: bool = False):
    lexer = Lexer(to_code_units(source), module=module)
    pos = 0
    result = []
    while True:
        token = lexer.lex(pos)
        if token.kind == "eof":
            return result
        result.append(token)
        pos = token.end


def values(source: str, **kwargs):
    return [(t.kind, t.value) for t in tokens(source, **kwargs)]


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("a $b _c d1", ["a", "$b", "_c", "d1"]),
        ("\u00e9t\u00e9 \u2118x a\u200cb", ["\u00e9t\u00e9", "\u2118x", "a\u200cb"]),
        ("\\u0061b c\\u{64}", ["ab", "cd"]),
        ("\U00010000a x\U000e0100", ["\ud800\udc00a", "x\udb40\udd00"]),
        ("if else class", ["if", "else", "class"]),
    ],
)
def test_names(source, expected):
    assert values(source) == [("name", name) for name in expected]


def test_escaped_name_is_marked():
    (token,) = tokens("\\u0069f")
    assert token.value == "if"
    assert token.escaped
    assert not token.is_word("if")
    assert tokens("if")[0].is_word("if")


@pytest.mark.parametrize(
    "source",
    ["\\u0020", "a\\u002e", "\\u{110000}", "\\x41", "a\\", "@", "\u2e2f", "#1", "# a"],
)
def test_bad_names(source):
    with pytest.raises(JSSyntaxError):
        tokens(source)


def test_private_name():
    assert values("#x #\\u0079 a.#_z") == [
        ("private", "x"),
        ("private", "y"),
        ("name", "a"),
        ("punct", "."),
        ("private", "_z"),
    ]


def test_id_properties():
    assert is_id_start(ord("a"))
    assert is_id_start(0x212E)
    assert not is_id_start(ord("1"))
    assert not is_id_start(0x2E2F)
    assert is_id_continue(ord("1"))
    assert is_id_continue(0x200D)
    assert is_id_continue(0x30FB)
    assert not is_id_continue(ord("-"))


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (">>>= >>> >>= >> >= >", [">>>=", ">>>", ">>=", ">>", ">=", ">"]),
        ("**= ** *= *", ["**=", "**", "*=", "*"]),
        ("??= ?? ?. ? ...", ["??=", "??", "?.", "?", "..."]),
        ("=> === == = !== != !", ["=>", "===", "==", "=", "!==", "!=", "!"]),
        ("&&= ||= && || ++ --", ["&&=", "||=", "&&", "||", "++", "--"]),
        (
            "{}()[];,:~ / /= <<=",
            ["{", "}", "(", ")", "[", "]", ";", ",", ":", "~", "/", "/=", "<<="],
        ),
    ],
)
def test_punctuators(source, expected):
    assert values(source) == [("punct", p) for p in expected]


def test_optional_chain_before_a_digit_is_a_conditional():
    assert values("a?.5:0")[1:3] == [("punct", "?"), ("num", 0.5)]


@pytest.mark.parametrize(
    ("source", "value"),
    [
        ("0", 0.0),
        ("123", 123.0),
        ("1.", 1.0),
        (".5", 0.5),
        ("1.5e-3", 0.0015),
        ("1E+3", 1000.0),
        ("0x1F", 31.0),
        ("0X10", 16.0),
        ("0o17", 15.0),
        ("0b101", 5.0),
        ("1_000_000.000_1", 1000000.0001),
        ("9007199254740993", float("9007199254740993")),
        ("0x" + "f" * 300, float("inf")),
        ("1e400", float("inf")),
    ],
)
def test_numbers(source, value):
    (token,) = tokens(source)
    assert (token.kind, token.value, token.legacy) == ("num", value, None)


@pytest.mark.parametrize(
    ("source", "value"), [("017", 15.0), ("00", 0.0), ("08", 8.0), ("09.5", 9.5)]
)
def test_legacy_numbers_record_the_offset(source, value):
    (token,) = tokens(source)
    assert (token.value, token.legacy) == (value, 0)


@pytest.mark.parametrize(
    ("source", "value", "digits"),
    [
        ("0n", 0, "0"),
        ("12_345n", 12345, "12345"),
        ("0xffn", 255, "255"),
        ("1" * 5000 + "n", (10**5000 - 1) // 9, "1" * 5000),
    ],
    ids=["zero", "separators", "hex", "long"],
)
def test_bigints(source, value, digits):
    (token,) = tokens(source)
    assert (token.kind, token.value, token.digits) == ("bigint", value, digits)


def test_huge_hex_bigint_digits():
    (token,) = tokens("0x1" + "0" * 5000 + "n")
    assert token.value == 16**5000
    limit = sys.get_int_max_str_digits()
    sys.set_int_max_str_digits(0)
    try:
        assert token.digits == str(16**5000)
    finally:
        sys.set_int_max_str_digits(limit)


@pytest.mark.parametrize(
    "source",
    [
        "3in",
        "3a",
        "1_",
        "1__0",
        "0_1",
        "0x_1",
        "0x",
        "1._5",
        "1.5n",
        "1e3n",
        "01n",
        "09n",
        "07_1",
        "1e",
        "1.toString",
        "3\\u0061",
    ],
)
def test_bad_numbers(source):
    with pytest.raises(JSSyntaxError):
        tokens(source)


def test_legacy_octal_then_dot():
    assert values("07.5") == [("num", 7.0), ("num", 0.5)]


@pytest.mark.parametrize(
    ("source", "value"),
    [
        ("'a'", "a"),
        ('"a\\n\\t\\b\\f\\r\\v\\\\\\\'\\""', "a\n\t\b\f\r\x0b\\'\""),
        ("'\\x41\\u0042\\u{43}'", "ABC"),
        ("'\\u{1F600}'", "\ud83d\ude00"),
        ("'\\ud800'", "\ud800"),
        ("'\U0001f600'", "\ud83d\ude00"),
        ("'a\\\nb\\\r\nc\\\u2028d'", "abcd"),
        ("'\u2028\u2029'", "\u2028\u2029"),
        ("'\\0'", "\0"),
        ("'\\q'", "q"),
    ],
)
def test_strings(source, value):
    (token,) = tokens(source)
    assert (token.kind, token.value, token.legacy) == ("string", value, None)


@pytest.mark.parametrize(
    ("source", "value"),
    [
        ("'\\1'", "\x01"),
        ("'\\101'", "A"),
        ("'\\400'", "\x200"),
        ("'\\8\\9'", "89"),
        ("'\\08'", "\x008"),
        ("'\\00'", "\0"),
    ],
)
def test_legacy_escapes(source, value):
    (token,) = tokens(source)
    assert (token.value, token.legacy) == (value, 1)


@pytest.mark.parametrize(
    "source", ["'a", "'a\n'", "'\r'", "'\\x4'", "'\\u12'", "'\\u{110000}'", "'\\"]
)
def test_bad_strings(source):
    with pytest.raises(JSSyntaxError):
        tokens(source)


@pytest.mark.parametrize(
    ("source", "cooked", "raw", "tail"),
    [
        ("`a`", "a", "a", True),
        ("`a${", "a", "a", False),
        ("}b`", "b", "b", True),
        ("`$ {$}`", "$ {$}", "$ {$}", True),
        ("`a\r\nb\rc`", "a\nb\nc", "a\nb\nc", True),
        ("`\\n\\`\\${`", "\n`${", "\\n\\`\\${", True),
        ("`a\\\r\nb`", "ab", "a\\\nb", True),
        ("`\\01`", None, "\\01", True),
        ("`\\1`", None, "\\1", True),
        ("`\\8`", None, "\\8", True),
        ("`\\u{`", None, "\\u{", True),
        ("`\\x4`", None, "\\x4", True),
        ("`\\0`", "\0", "\\0", True),
    ],
)
def test_templates(source, cooked, raw, tail):
    token = Lexer(source).template_part(0)
    assert (token.value, token.raw, token.tail) == (cooked, raw, tail)
    assert token.end == len(source)


def test_unterminated_template():
    with pytest.raises(JSSyntaxError):
        tokens("`a")


@pytest.mark.parametrize(
    ("source", "body", "flags"),
    [
        ("/a/", "a", ""),
        ("/a[/]b/gi", "a[/]b", "gi"),
        ("/\\//y", "\\/", "y"),
        ("/=/dgimsuy", "=", "dgimsuy"),
        ("/[\\]]/v", "[\\]]", "v"),
    ],
)
def test_regexps(source, body, flags):
    token = Lexer(source).regexp(0)
    assert (token.value, token.flags, token.end) == (body, flags, len(source))


@pytest.mark.parametrize(
    "source",
    [
        "/a",
        "/a\n/",
        "/\\\n/",
        "/[/",
        "/a/gg",
        "/a/uv",
        "/a/x",
        "/a/\\u0067",
        "/a/\u00e9",
    ],
)
def test_bad_regexps(source):
    with pytest.raises(JSSyntaxError):
        Lexer(source).regexp(0)


@pytest.mark.parametrize(
    "source",
    [
        " \t\x0b\x0c\xa0\ufeff\u3000\u2003a",
        "// x\na",
        "/* x\ny */a",
        "#!/usr/bin/env node\na",
        "<!-- x\na",
        "--> x\na",
        "  /* c */ --> x\na",
        "\n --> x\na",
        "/*\n*/ --> x\na",
    ],
)
def test_trivia(source):
    assert values(source) == [("name", "a")]


def test_html_close_comment_only_at_line_start():
    assert [v for _, v in values("a --> b")] == ["a", "--", ">", "b"]
    assert [v for _, v in values("a <!-- b\nc")] == ["a", "c"]


def test_no_html_comments_in_modules():
    assert [v for _, v in values("a <!-- b", module=True)] == ["a", "<", "!", "--", "b"]
    assert [v for _, v in values("-->", module=True)] == ["--", ">"]


def test_hashbang_only_at_the_start():
    with pytest.raises(JSSyntaxError):
        tokens(" #!x")


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("a b", False),
        ("a\nb", True),
        ("a\r\nb", True),
        ("a\u2028b", True),
        ("a\u2029b", True),
        ("a /* \n */ b", True),
        ("a /* */ b", False),
        ("a //\nb", True),
    ],
)
def test_newline_before(source, expected):
    assert tokens(source)[1].nl_before is expected


@pytest.mark.parametrize(
    ("source", "line", "column"),
    [
        ("a\r\nb @", 2, 2),
        ("a\rb\r@", 3, 0),
        ("a\u2028\u2029  @", 3, 2),
        ("\U0001f600", 1, 0),
        ("a /* x", 1, 2),
    ],
)
def test_error_positions(source, line, column):
    with pytest.raises(JSSyntaxError) as info:
        tokens(source)
    assert (info.value.line, info.value.column) == (line, column)
    assert f"line {line}" in str(info.value)


def test_offsets_count_code_units():
    first, second = tokens("'\U0001f600' x")
    assert (first.start, first.end, second.start) == (0, 4, 5)


@pytest.mark.parametrize(
    ("code_point", "start", "part"),
    [
        (0x1C89, True, True),  # CYRILLIC CAPITAL LETTER TJE, new in Unicode 16.0
        (0x2E2F, False, False),  # VERTICAL TILDE: a letter, but Pattern_Syntax
        (0x1885, True, True),  # Other_ID_Start
        (0x00B7, False, True),  # Other_ID_Continue
        (0x200C, False, True),  # ZWNJ
        (0x0660, False, True),  # ARABIC-INDIC DIGIT ZERO
        (0x2118, True, True),  # Other_ID_Start
    ],
)
def test_identifier_tables_are_unicode_17(code_point, start, part):
    """The lexer reads the shipped Unicode 17.0.0 tables, not ``unicodedata``,
    so that every supported Python gives the same answers.
    """
    assert is_id_start(code_point) is start
    assert is_id_continue(code_point) is part
