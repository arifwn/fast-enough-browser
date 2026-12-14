"""CSS Syntax Level 3 tokenizer.

Implements "4.3. Tokenizer Algorithms" from the Editor's Draft of CSS Syntax
Level 3 (https://drafts.csswg.org/css-syntax-3/). Every algorithm here is named
after the spec's term, with a comment at the step that names it.

The public entry point is :func:`tokenize`, which preprocesses the input stream
("3.3. Preprocessing the input stream") and returns a flat list of tokens. Every
token keeps ``source_text``, the exact slice of the preprocessed input it was
consumed from, so concatenating the tokens' source text reproduces comment-free
input. A comment is not a token: like the spec's tokenizer, comments are
consumed and dropped. The tokenizer can also yield :class:`ParseError` nodes for
tokenizer-level parse errors that the suite represents as nodes next to the
token that triggered them (an unterminated string or unquoted URL at EOF).

The tokenizer never raises for a string input, and every loop advances the
position, so tokenization is linear in the input length.
"""

from __future__ import annotations

import re
import sys
from itertools import repeat

from fastenough.utils.progress import _stride

__all__ = [
    "AtKeywordToken",
    "BadStringToken",
    "BadURLToken",
    "CDCToken",
    "CDOToken",
    "CloseCurlyToken",
    "CloseParenToken",
    "CloseSquareToken",
    "ColonToken",
    "CommaToken",
    "DelimToken",
    "DimensionToken",
    "FunctionToken",
    "HashToken",
    "IdentToken",
    "NumberToken",
    "OpenCurlyToken",
    "OpenParenToken",
    "OpenSquareToken",
    "ParseError",
    "PercentageToken",
    "SemicolonToken",
    "StringToken",
    "Token",
    "URLToken",
    "UnicodeRangeToken",
    "WhitespaceToken",
    "preprocess",
    "tokenize",
]

# Characters that make up an ident sequence, excluding non-ASCII code points.
_IDENT_CHARS = frozenset(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_"
)
_HEX_DIGITS = frozenset("0123456789abcdefABCDEF")
_DIGITS = frozenset("0123456789")
_WHITESPACE = frozenset(" \n\t")
_NEWLINE = "\n"
_FFFD = "\ufffd"

# Input preprocessing only runs when one of these characters is present.
_NEEDS_PREPROCESS = re.compile("[\r\f\0\ud800-\udfff]")
_CRLF = re.compile("\r\n")
_CR_OR_FF = re.compile("[\r\f]")
_NULL_OR_SURROGATE = re.compile("[\0\ud800-\udfff]")

# ``int()`` refuses very long strings (``sys.int_info.default_max_str_digits``).
# Above this many characters the numeric value falls back to ``float``; the
# token's type flag still says "integer".
_MAX_INT_DIGITS = 4000

# Numeric values are clamped to the finite float range. Without this a literal
# such as ``1e400`` becomes ``inf``, and later arithmetic (``em`` chains,
# ``hsl()`` hue rotation) turns it into ``inf`` or ``nan``. The bound matches
# the largest finite float, which browsers exceed only slightly.
_MAX_NUMBER = sys.float_info.max
_MAX_INTEGER = int(_MAX_NUMBER)


def _clamp_number(value):
    """Clamp a numeric token value to the finite float range."""
    if value > _MAX_NUMBER:
        return _MAX_NUMBER if isinstance(value, float) else _MAX_INTEGER
    if value < -_MAX_NUMBER:
        return -_MAX_NUMBER if isinstance(value, float) else -_MAX_INTEGER
    return value


# The ending token for each opening token, used by the parser.
MIRRORED = {"{": "}", "[": "]", "(": ")"}


class ParseError:
    """A parse error that the algorithms recover from.

    The spec reports parse errors to the user but continues parsing. Keeping
    them as nodes in the result lets callers (conformance tests, a CSSOM
    diagnostics list, the cascade) see exactly where invalid syntax was
    dropped. ``kind`` is a short machine-readable string; the parser uses
    ``"empty"``, ``"invalid"`` and ``"extra-input"``, the tokenizer uses
    ``"eof-in-string"`` and ``"eof-in-url"``.
    """

    __slots__ = ("kind",)

    type = "error"

    def __init__(self, kind):
        self.kind = kind

    def __repr__(self):
        return f"ParseError({self.kind!r})"

    def __eq__(self, other):
        return isinstance(other, ParseError) and other.kind == self.kind

    def __hash__(self):
        return hash((ParseError, self.kind))


class Token:
    """Base class for CSS tokens.

    ``source_text`` is the exact slice of the preprocessed input that the token
    was consumed from ("4.2. Definitions"). Concatenating the source text of
    every token gives back the preprocessed input, except for comments, which
    the tokenizer consumes and drops as the spec does.

    The numeric tokens (``NumberToken``, ``PercentageToken`` and
    ``DimensionToken``) also keep ``representation`` with the spec's meaning:
    the number part as written, which is only the whole token's source text
    for a number. ``5%`` has the representation ``"5"`` and the source text
    ``"5%"``.

    Tokens produced directly by an algorithm, rather than by the tokenizer,
    have an empty source text.
    """

    __slots__ = ("source_text",)

    type = None

    def __init__(self, source_text=""):
        self.source_text = source_text

    def __repr__(self):
        return f"{type(self).__name__}({self.source_text!r})"


class WhitespaceToken(Token):
    __slots__ = ()
    type = "whitespace"


class IdentToken(Token):
    __slots__ = ("value",)
    type = "ident"

    def __init__(self, value, source_text=""):
        super().__init__(source_text)
        self.value = value

    def __repr__(self):
        return f"IdentToken({self.value!r})"


class FunctionToken(Token):
    __slots__ = ("value",)
    type = "function"

    def __init__(self, value, source_text=""):
        super().__init__(source_text)
        self.value = value

    def __repr__(self):
        return f"FunctionToken({self.value!r})"


class AtKeywordToken(Token):
    __slots__ = ("value",)
    type = "at-keyword"

    def __init__(self, value, source_text=""):
        super().__init__(source_text)
        self.value = value

    def __repr__(self):
        return f"AtKeywordToken({self.value!r})"


class HashToken(Token):
    __slots__ = ("is_id", "value")
    type = "hash"

    def __init__(self, value, is_id, source_text=""):
        super().__init__(source_text)
        self.value = value
        self.is_id = is_id

    def __repr__(self):
        return f"HashToken({self.value!r}, is_id={self.is_id})"


class StringToken(Token):
    __slots__ = ("value",)
    type = "string"

    def __init__(self, value, source_text=""):
        super().__init__(source_text)
        self.value = value

    def __repr__(self):
        return f"StringToken({self.value!r})"


class BadStringToken(Token):
    __slots__ = ()
    type = "bad-string"


class URLToken(Token):
    __slots__ = ("value",)
    type = "url"

    def __init__(self, value, source_text=""):
        super().__init__(source_text)
        self.value = value

    def __repr__(self):
        return f"URLToken({self.value!r})"


class BadURLToken(Token):
    __slots__ = ()
    type = "bad-url"


class DelimToken(Token):
    __slots__ = ("value",)
    type = "delim"

    def __init__(self, value, source_text=""):
        super().__init__(source_text)
        self.value = value

    def __repr__(self):
        return f"DelimToken({self.value!r})"


class NumberToken(Token):
    __slots__ = ("is_integer", "representation", "value")
    type = "number"

    def __init__(self, value, is_integer, representation="", source_text=""):
        super().__init__(source_text)
        self.value = value
        self.is_integer = is_integer
        self.representation = representation

    def __repr__(self):
        return f"NumberToken({self.representation!r}, value={self.value!r})"


class PercentageToken(Token):
    __slots__ = ("is_integer", "representation", "value")
    type = "percentage"

    def __init__(self, value, is_integer, representation="", source_text=""):
        super().__init__(source_text)
        self.value = value
        self.is_integer = is_integer
        self.representation = representation

    def __repr__(self):
        return f"PercentageToken({self.representation!r}, value={self.value!r})"


class DimensionToken(Token):
    __slots__ = ("is_integer", "representation", "unit", "value")
    type = "dimension"

    def __init__(self, value, is_integer, unit, representation="", source_text=""):
        super().__init__(source_text)
        self.value = value
        self.is_integer = is_integer
        self.unit = unit
        self.representation = representation

    def __repr__(self):
        return f"DimensionToken({self.representation!r}, unit={self.unit!r})"


class UnicodeRangeToken(Token):
    __slots__ = ("end", "start")
    type = "unicode-range"

    def __init__(self, start, end, source_text=""):
        super().__init__(source_text)
        self.start = start
        self.end = end

    def __repr__(self):
        return f"UnicodeRangeToken({self.start}, {self.end})"


class CDOToken(Token):
    __slots__ = ()
    type = "CDO"


class CDCToken(Token):
    __slots__ = ()
    type = "CDC"


class ColonToken(Token):
    __slots__ = ()
    type = "colon"


class SemicolonToken(Token):
    __slots__ = ()
    type = "semicolon"


class CommaToken(Token):
    __slots__ = ()
    type = "comma"


class OpenSquareToken(Token):
    __slots__ = ()
    type = "["


class CloseSquareToken(Token):
    __slots__ = ()
    type = "]"


class OpenParenToken(Token):
    __slots__ = ()
    type = "("


class CloseParenToken(Token):
    __slots__ = ()
    type = ")"


class OpenCurlyToken(Token):
    __slots__ = ()
    type = "{"


class CloseCurlyToken(Token):
    __slots__ = ()
    type = "}"


def preprocess(text):
    """Filter code points from an input string.

    "3.3. Preprocessing the input stream": CRLF, CR and FF become a single LF,
    and NULL and surrogate code points become U+FFFD. A fast path returns the
    input unchanged when no replacement is needed.
    """
    if _NEEDS_PREPROCESS.search(text) is None:
        return text
    text = _CRLF.sub("\n", text)
    text = _CR_OR_FF.sub("\n", text)
    return _NULL_OR_SURROGATE.sub(_FFFD, text)


def tokenize(text, *, unicode_ranges_allowed=False):
    """Tokenize ``text`` into a list of tokens and :class:`ParseError` nodes.

    ``unicode_ranges_allowed`` is the ``consume a token`` parameter of the same
    name. It is false everywhere except "consume the value of a unicode-range
    descriptor", so an ordinary ``u+1`` is an ident and a number.
    """
    if not isinstance(text, str):
        raise TypeError("tokenize() expects a string")
    return _Tokenizer(preprocess(text), unicode_ranges_allowed).tokenize()


def _is_ident_start(char):
    """Whether ``char`` is an ident-start code point."""
    return (char in _IDENT_CHARS and (char not in _DIGITS and char != "-")) or (
        char != "" and ord(char) >= 0x80
    )


def _is_ident_char(char):
    """Whether ``char`` is an ident code point."""
    return char in _IDENT_CHARS or (char != "" and ord(char) >= 0x80)


def _is_non_printable(char):
    """Whether ``char`` is a non-printable code point."""
    if char == "":
        return False
    codepoint = ord(char)
    return (
        codepoint <= 0x08
        or codepoint == 0x0B
        or 0x0E <= codepoint <= 0x1F
        or codepoint == 0x7F
    )


def _ascii_lower(value):
    """ASCII-only lowercase; no Unicode case folding."""
    if value.isascii():
        return value.lower()
    return value


class _Tokenizer:
    """Holds the filtered input stream and the consuming position."""

    __slots__ = ("error", "length", "pos", "text", "unicode_ranges_allowed")

    def __init__(self, text, unicode_ranges_allowed):
        self.text = text
        self.length = len(text)
        self.pos = 0
        self.unicode_ranges_allowed = unicode_ranges_allowed
        self.error = None

    def tokenize(self, tick=None):
        """All tokens; ``tick`` is called now and then on the way."""
        tokens = []
        every = 1000 if tick is None else _stride(1000)
        while True:
            for _ in repeat(None, every):
                token = self.consume_token()
                if token is None:
                    return tokens
                tokens.append(token)
                if self.error is not None:
                    tokens.append(ParseError(self.error))
                    self.error = None
            if tick is not None:
                tick()

    def peek(self, offset=0):
        index = self.pos + offset
        if index < self.length:
            return self.text[index]
        return ""

    def starts_with(self, value):
        return self.text.startswith(value, self.pos)

    # -- 4.3.1 Consume a token ------------------------------------------------

    def consume_token(self):
        self.consume_comments()
        if self.pos >= self.length:
            return None
        start = self.pos
        char = self.text[self.pos]
        if char in _WHITESPACE:
            return self.consume_whitespace()
        if char == '"' or char == "'":
            return self.consume_string_token(char)
        if char == "#":
            return self.consume_hash_token(start)
        if char == "(":
            self.pos += 1
            return OpenParenToken(self.source_text(start))
        if char == ")":
            self.pos += 1
            return CloseParenToken(self.source_text(start))
        if char == "+":
            if self.starts_number():
                return self.consume_numeric_token()
            return self.consume_delim_token()
        if char == ",":
            self.pos += 1
            return CommaToken(",")
        if char == "-":
            if self.starts_number():
                return self.consume_numeric_token()
            if self.starts_with("-->"):
                self.pos += 3
                return CDCToken("-->")
            if self.starts_ident_sequence():
                return self.consume_ident_like_token(start)
            return self.consume_delim_token()
        if char == ".":
            if self.starts_number():
                return self.consume_numeric_token()
            return self.consume_delim_token()
        if char == ":":
            self.pos += 1
            return ColonToken(":")
        if char == ";":
            self.pos += 1
            return SemicolonToken(";")
        if char == "<":
            if self.starts_with("<!--"):
                self.pos += 4
                return CDOToken("<!--")
            return self.consume_delim_token()
        if char == "@":
            if self.starts_ident_sequence(self.pos + 1):
                self.pos += 1
                value = self.consume_ident_sequence()
                return AtKeywordToken(value, self.source_text(start))
            return self.consume_delim_token()
        if char == "[":
            self.pos += 1
            return OpenSquareToken("[")
        if char == "\\":
            if self.valid_escape():
                return self.consume_ident_like_token(start)
            return self.consume_delim_token()
        if char == "]":
            self.pos += 1
            return CloseSquareToken("]")
        if char == "{":
            self.pos += 1
            return OpenCurlyToken("{")
        if char == "}":
            self.pos += 1
            return CloseCurlyToken("}")
        if char in _DIGITS:
            return self.consume_numeric_token()
        if char == "u" or char == "U":
            if self.unicode_ranges_allowed and self.starts_unicode_range():
                return self.consume_unicode_range_token(start)
            return self.consume_ident_like_token(start)
        if _is_ident_start(char):
            return self.consume_ident_like_token(start)
        return self.consume_delim_token()

    def source_text(self, start):
        """The preprocessed input slice consumed since ``start``."""
        return self.text[start : self.pos]

    def consume_whitespace(self):
        start = self.pos
        text = self.text
        length = self.length
        pos = start
        while pos < length and text[pos] in _WHITESPACE:
            pos += 1
        self.pos = pos
        return WhitespaceToken(text[start:pos])

    def consume_delim_token(self):
        start = self.pos
        char = self.text[self.pos]
        self.pos += 1
        return DelimToken(char, self.source_text(start))

    # -- 4.3.2 Consume comments ----------------------------------------------

    def consume_comments(self):
        while self.text.startswith("/*", self.pos):
            end = self.text.find("*/", self.pos + 2)
            if end == -1:
                # Unterminated comment: a parse error, then EOF.
                self.pos = self.length
                return
            self.pos = end + 2

    # -- 4.3.3 Consume a numeric token ---------------------------------------

    def consume_numeric_token(self):
        start = self.pos
        value, is_integer, representation = self.consume_number()
        if self.starts_ident_sequence():
            unit = self.consume_ident_sequence()
            return DimensionToken(
                value, is_integer, unit, representation, self.source_text(start)
            )
        if self.peek() == "%":
            self.pos += 1
            return PercentageToken(
                value, is_integer, representation, self.source_text(start)
            )
        return NumberToken(value, is_integer, representation, self.source_text(start))

    # -- 4.3.4 Consume an ident-like token -----------------------------------

    def consume_ident_like_token(self, start):
        value = self.consume_ident_sequence()
        if _ascii_lower(value) == "url" and self.peek() == "(":
            self.pos += 1
            # "While the next two input code points are whitespace, consume
            # the next input code point."
            while self.is_whitespace(self.pos) and self.is_whitespace(self.pos + 1):
                self.pos += 1
            first = self.peek()
            second = self.peek(1)
            if (first != "" and first in "\"'") or (
                first in _WHITESPACE and second != "" and second in "\"'"
            ):
                return FunctionToken(value, self.source_text(start))
            return self.consume_url_token(start)
        if self.peek() == "(":
            self.pos += 1
            return FunctionToken(value, self.source_text(start))
        return IdentToken(value, self.source_text(start))

    def is_whitespace(self, index):
        if index < self.length:
            return self.text[index] in _WHITESPACE
        return False

    # -- 4.3.5 Consume a string token ----------------------------------------

    def consume_string_token(self, ending):
        start = self.pos
        self.pos += 1
        chunks = []
        chunk_start = self.pos
        text = self.text
        length = self.length
        while self.pos < length:
            char = text[self.pos]
            if char == ending:
                chunks.append(text[chunk_start : self.pos])
                self.pos += 1
                return StringToken("".join(chunks), self.source_text(start))
            if char == _NEWLINE:
                # Reconsume the newline; a whitespace token follows.
                return BadStringToken(self.source_text(start))
            if char == "\\":
                chunks.append(text[chunk_start : self.pos])
                self.pos += 1
                if self.pos >= length:
                    # Escaped EOF: "do nothing"; the EOF step reports it.
                    self.error = "eof-in-string"
                    return StringToken("".join(chunks), self.source_text(start))
                if text[self.pos] == _NEWLINE:
                    self.pos += 1
                else:
                    chunks.append(self.consume_escaped_code_point())
                chunk_start = self.pos
                continue
            self.pos += 1
        # EOF in a string: a parse error, but the string token is returned.
        chunks.append(text[chunk_start : self.pos])
        self.error = "eof-in-string"
        return StringToken("".join(chunks), self.source_text(start))

    # -- 4.3.6 Consume a url token -------------------------------------------

    def consume_url_token(self, start):
        # "Consume as much whitespace as possible."
        while self.is_whitespace(self.pos):
            self.pos += 1
        chunks = []
        chunk_start = self.pos
        text = self.text
        length = self.length
        while self.pos < length:
            char = text[self.pos]
            if char == ")":
                chunks.append(text[chunk_start : self.pos])
                self.pos += 1
                return URLToken("".join(chunks), self.source_text(start))
            if char in _WHITESPACE:
                chunks.append(text[chunk_start : self.pos])
                while self.is_whitespace(self.pos):
                    self.pos += 1
                if self.pos >= length:
                    self.error = "eof-in-url"
                    return URLToken("".join(chunks), self.source_text(start))
                if text[self.pos] == ")":
                    self.pos += 1
                    return URLToken("".join(chunks), self.source_text(start))
                self.consume_remnants_of_bad_url()
                return BadURLToken(self.source_text(start))
            if char in "\"'(" or _is_non_printable(char):
                self.consume_remnants_of_bad_url()
                return BadURLToken(self.source_text(start))
            if char == "\\":
                if self.valid_escape():
                    chunks.append(text[chunk_start : self.pos])
                    self.pos += 1
                    chunks.append(self.consume_escaped_code_point())
                    chunk_start = self.pos
                    continue
                self.consume_remnants_of_bad_url()
                return BadURLToken(self.source_text(start))
            self.pos += 1
        # EOF in a url: a parse error, but the url token is returned.
        chunks.append(text[chunk_start : self.pos])
        self.error = "eof-in-url"
        return URLToken("".join(chunks), self.source_text(start))

    # -- 4.3.7 Consume an escaped code point ---------------------------------

    def consume_escaped_code_point(self):
        if self.pos >= self.length:
            return _FFFD
        char = self.text[self.pos]
        if char in _HEX_DIGITS:
            start = self.pos
            while (
                self.pos < self.length
                and self.pos - start < 6
                and self.text[self.pos] in _HEX_DIGITS
            ):
                self.pos += 1
            value = int(self.text[start : self.pos], 16)
            if self.is_whitespace(self.pos):
                self.pos += 1
            if value == 0 or 0xD800 <= value <= 0xDFFF or value > 0x10FFFF:
                return _FFFD
            return chr(value)
        self.pos += 1
        return char

    # -- 4.3.8 through 4.3.11: checks ----------------------------------------

    def valid_escape(self, index=None):
        """Check if two code points are a valid escape."""
        if index is None:
            index = self.pos
        if index >= self.length or self.text[index] != "\\":
            return False
        if index + 1 >= self.length:
            return True
        return self.text[index + 1] != _NEWLINE

    def starts_ident_sequence(self, index=None):
        """Check if three code points would start an ident sequence."""
        if index is None:
            index = self.pos
        if index >= self.length:
            return False
        first = self.text[index]
        if first == "-":
            if index + 1 >= self.length:
                return False
            second = self.text[index + 1]
            if _is_ident_start(second) or second == "-":
                return True
            return self.valid_escape(index + 1)
        if _is_ident_start(first):
            return True
        if first == "\\":
            return self.valid_escape(index)
        return False

    def starts_number(self):
        """Check if three code points would start a number."""
        index = self.pos
        if index >= self.length:
            return False
        first = self.text[index]
        if first == "+" or first == "-":
            if index + 1 >= self.length:
                return False
            second = self.text[index + 1]
            if second in _DIGITS:
                return True
            return (
                second == "."
                and index + 2 < self.length
                and self.text[index + 2] in _DIGITS
            )
        if first == ".":
            return index + 1 < self.length and self.text[index + 1] in _DIGITS
        return first in _DIGITS

    def starts_unicode_range(self):
        """Check if three code points would start a unicode-range."""
        return (
            self.pos + 2 < self.length
            and self.text[self.pos] in "uU"
            and self.text[self.pos + 1] == "+"
            and (
                self.text[self.pos + 2] == "?" or self.text[self.pos + 2] in _HEX_DIGITS
            )
        )

    # -- 4.3.12 Consume an ident sequence ------------------------------------

    def consume_ident_sequence(self):
        chunks = []
        text = self.text
        length = self.length
        start = self.pos
        while self.pos < length:
            char = text[self.pos]
            if char in _IDENT_CHARS or ord(char) >= 0x80:
                self.pos += 1
            elif char == "\\" and self.valid_escape():
                chunks.append(text[start : self.pos])
                self.pos += 1
                chunks.append(self.consume_escaped_code_point())
                start = self.pos
            else:
                break
        if chunks:
            chunks.append(text[start : self.pos])
            return "".join(chunks)
        return text[start : self.pos]

    # -- 4.3.13 Consume a number ---------------------------------------------

    def consume_number(self):
        start = self.pos
        text = self.text
        length = self.length
        if self.pos < length and text[self.pos] in "+-":
            self.pos += 1
        while self.pos < length and text[self.pos] in _DIGITS:
            self.pos += 1
        is_integer = True
        if (
            self.pos + 1 < length
            and text[self.pos] == "."
            and text[self.pos + 1] in _DIGITS
        ):
            is_integer = False
            self.pos += 1
            while self.pos < length and text[self.pos] in _DIGITS:
                self.pos += 1
        if self.pos < length and text[self.pos] in "eE":
            exponent = self.pos + 1
            if exponent < length and text[exponent] in "+-":
                exponent += 1
            if exponent < length and text[exponent] in _DIGITS:
                is_integer = False
                self.pos = exponent
                while self.pos < length and text[self.pos] in _DIGITS:
                    self.pos += 1
        representation = text[start : self.pos]
        if is_integer:
            if len(representation) <= _MAX_INT_DIGITS:
                return _clamp_number(int(representation)), True, representation
            return _clamp_number(float(representation)), True, representation
        return _clamp_number(float(representation)), False, representation

    # -- 4.3.14 Consume a unicode-range token --------------------------------

    def consume_unicode_range_token(self, start):
        self.pos += 2  # "U+"
        first_start = self.pos
        digits = 0
        while (
            digits < 6 and self.pos < self.length and self.text[self.pos] in _HEX_DIGITS
        ):
            digits += 1
            self.pos += 1
        first = self.text[first_start : self.pos]
        questions = 0
        while (
            digits + questions < 6
            and self.pos < self.length
            and self.text[self.pos] == "?"
        ):
            questions += 1
            self.pos += 1
        if questions:
            range_start = int(first + "0" * questions, 16)
            range_end = int(first + "F" * questions, 16)
        else:
            range_start = int(first, 16) if first else 0
            if (
                self.pos + 1 < self.length
                and self.text[self.pos] == "-"
                and self.text[self.pos + 1] in _HEX_DIGITS
            ):
                self.pos += 1
                second_start = self.pos
                digits = 0
                while (
                    digits < 6
                    and self.pos < self.length
                    and self.text[self.pos] in _HEX_DIGITS
                ):
                    digits += 1
                    self.pos += 1
                range_end = int(self.text[second_start : self.pos], 16)
            else:
                range_end = range_start
        return UnicodeRangeToken(range_start, range_end, self.source_text(start))

    # -- 4.3.15 Consume the remnants of a bad url ----------------------------

    def consume_remnants_of_bad_url(self):
        while self.pos < self.length:
            if self.text[self.pos] == ")":
                self.pos += 1
                return
            if self.valid_escape():
                self.pos += 1
                self.consume_escaped_code_point()
                continue
            self.pos += 1

    # -- Hash token helper ---------------------------------------------------

    def consume_hash_token(self, start):
        next_char = self.peek(1)
        if _is_ident_char(next_char) or self.valid_escape(self.pos + 1):
            is_id = self.starts_ident_sequence(self.pos + 1)
            self.pos += 1
            value = self.consume_ident_sequence()
            return HashToken(value, is_id, self.source_text(start))
        return self.consume_delim_token()
