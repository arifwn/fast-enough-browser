"""Convert parsed CSS objects to the css-parsing-tests JSON representation.

The representation is documented in tests/data/css-parsing-tests/README.rst
("Result representation"). A parse error is ``["error", kind]``; whitespace is
a single space; a simple block is its bracket pair followed by its contents;
a function is ``["function", name, ...arguments]``. Numbers are compared as
JSON numbers, so integer-type values are ints.
"""

from fastenough.css import parser, tokenizer


def to_json(value):
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, (list, tuple)):
        return [to_json(item) for item in value]
    if isinstance(value, tokenizer.ParseError):
        return ["error", value.kind]
    if isinstance(value, tokenizer.WhitespaceToken):
        return " "
    if isinstance(value, tokenizer.IdentToken):
        return ["ident", value.value]
    if isinstance(value, tokenizer.AtKeywordToken):
        return ["at-keyword", value.value]
    if isinstance(value, tokenizer.HashToken):
        return ["hash", value.value, "id" if value.is_id else "unrestricted"]
    if isinstance(value, tokenizer.StringToken):
        return ["string", value.value]
    if isinstance(value, tokenizer.BadStringToken):
        return ["error", "bad-string"]
    if isinstance(value, tokenizer.URLToken):
        return ["url", value.value]
    if isinstance(value, tokenizer.BadURLToken):
        return ["error", "bad-url"]
    if isinstance(value, tokenizer.DelimToken):
        return value.value
    if isinstance(value, tokenizer.NumberToken):
        return _numeric("number", value)
    if isinstance(value, tokenizer.PercentageToken):
        return _numeric("percentage", value)
    if isinstance(value, tokenizer.DimensionToken):
        return [*_numeric("dimension", value), value.unit]
    if isinstance(value, tokenizer.UnicodeRangeToken):
        return ["unicode-range", value.start, value.end]
    if isinstance(value, tokenizer.CDOToken):
        return "<!--"
    if isinstance(value, tokenizer.CDCToken):
        return "-->"
    if isinstance(value, tokenizer.ColonToken):
        return ":"
    if isinstance(value, tokenizer.SemicolonToken):
        return ";"
    if isinstance(value, tokenizer.CommaToken):
        return ","
    if isinstance(value, tokenizer.OpenSquareToken):
        return "["
    if isinstance(value, tokenizer.CloseSquareToken):
        return "]"
    if isinstance(value, tokenizer.OpenParenToken):
        return "("
    if isinstance(value, tokenizer.CloseParenToken):
        return ")"
    if isinstance(value, tokenizer.OpenCurlyToken):
        return "{"
    if isinstance(value, tokenizer.CloseCurlyToken):
        return "}"
    if isinstance(value, parser.SimpleBlock):
        return [value.type, *to_json(value.content)]
    if isinstance(value, parser.Function):
        return ["function", value.name, *to_json(value.arguments)]
    if isinstance(value, parser.Declaration):
        return ["declaration", value.name, to_json(value.value), value.important]
    if isinstance(value, parser.AtRule):
        return [
            "at-rule",
            value.name,
            to_json(value.prelude),
            to_json(value.content),
        ]
    if isinstance(value, parser.QualifiedRule):
        return ["qualified rule", to_json(value.prelude), to_json(value.content)]
    raise TypeError(f"cannot convert {type(value).__name__}")


def _numeric(kind, token):
    return [
        kind,
        token.representation,
        token.value,
        "integer" if token.is_integer else "number",
    ]
