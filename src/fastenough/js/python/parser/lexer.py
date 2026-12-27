"""The lexical grammar: ECMA-262 chapter 12 and Annex B.1.

The lexer works on demand: :meth:`Lexer.lex` returns the token starting at or
after an offset and keeps no state, so the parser can look ahead and rescan.
``/`` and ``}`` are always lexed as punctuators; where the parser's goal
symbol allows a regular expression or a template continuation it asks for
:meth:`Lexer.regexp` or :meth:`Lexer.template_part` instead.

Source text is an engine string (UTF-16 code units, ``js.api.strings``), so an
astral character in an identifier is a surrogate pair decoded here.

Rules that depend on strict mode (legacy octal literals and escapes) are not
errors here: the token records the offending offset in ``legacy`` and the
parser rejects it where the code is strict.
"""

from __future__ import annotations

import re
import unicodedata

from fastenough.js.python.parser.errors import JSSyntaxError, SourceLines

__all__ = ["Lexer", "Token", "is_id_continue", "is_id_start"]

# ECMA-262 sec-white-space: TAB, VT, FF, ZWNBSP and category Zs.
_WHITE_SPACE = "\t\x0b\x0c \xa0\ufeff\u1680\u2000-\u200a\u202f\u205f\u3000"
_TRIVIA = re.compile(f"[{_WHITE_SPACE}]+")
_LINE_END = re.compile("[\r\n\u2028\u2029]")

# Punctuators, longest first (sec-punctuators).
_PUNCTUATORS = sorted(
    """{ ( ) [ ] . ... ; , < > <= >= == != === !== + - * % ** ++ -- << >> >>>
    & | ^ ! ~ && || ?? ? ?. : = += -= *= %= **= <<= >>= >>>= &= |= ^= &&= ||=
    ??= => / /= }""".split(),  # noqa: SIM905 (reads better than a list)
    key=len,
    reverse=True,
)
_PUNCTUATOR = re.compile("|".join(map(re.escape, _PUNCTUATORS)))

_ASCII_NAME = re.compile(r"[A-Za-z_$][A-Za-z0-9_$]*")


def _digits(chars: str) -> str:
    return f"[{chars}](?:_?[{chars}])*"


_DEC = _digits("0-9")
_EXPONENT = rf"[eE][+-]?{_DEC}"
_NUMBER = re.compile(
    rf"0[xX](?P<hex>{_digits('0-9a-fA-F')})(?P<hexn>n)?"
    rf"|0[oO](?P<oct>{_digits('0-7')})(?P<octn>n)?"
    rf"|0[bB](?P<bin>{_digits('01')})(?P<binn>n)?"
    # Legacy octal and non-octal decimal (no separators, no BigInt).
    rf"|(?P<legacy>0[0-9]+)(?P<legacyfrac>(?:\.(?:{_DEC})?)?(?:{_EXPONENT})?)"
    rf"|(?P<dec>(?:0|[1-9](?:_?[0-9])*)(?P<frac>\.(?:{_DEC})?)?(?P<exp>{_EXPONENT})?"
    rf"|(?P<dotfrac>\.{_DEC}(?:{_EXPONENT})?))(?P<decn>n)?"
)

_STRING_PLAIN = {
    '"': re.compile(r'[^"\\\r\n]+'),
    "'": re.compile(r"[^'\\\r\n]+"),
}
_TEMPLATE_PLAIN = re.compile(r"[^`\\$]+")
_HEX2 = re.compile(r"[0-9a-fA-F]{2}")
_HEX4 = re.compile(r"[0-9a-fA-F]{4}")
_HEXBRACE = re.compile(r"\{([0-9a-fA-F]+)\}")
_SIMPLE_ESCAPES = {
    "b": "\b",
    "t": "\t",
    "n": "\n",
    "v": "\x0b",
    "f": "\x0c",
    "r": "\r",
}
_REGEXP_FLAGS = "dgimsuvy"

# Other_ID_Start and Other_ID_Continue (PropList.txt).
_OTHER_ID_START = frozenset("\u1885\u1886\u2118\u212e\u309b\u309c")
_OTHER_ID_CONTINUE = frozenset(
    "\xb7\u0387\u1369\u136a\u136b\u136c\u136d\u136e\u136f\u1370\u1371\u19da"
    "\u200c\u200d\u30fb\uff65"
)


def is_id_start(code_point: int) -> bool:
    """Whether a code point has the ID_Start property.

    Derived from ``unicodedata`` for now (round 2 can swap in the generated
    table). Of the letters, only U+2E2F is Pattern_Syntax.
    """
    char = chr(code_point)
    if char in _OTHER_ID_START:
        return True
    category = unicodedata.category(char)
    return category in ("Lu", "Ll", "Lt", "Lm", "Lo", "Nl") and code_point != 0x2E2F


def is_id_continue(code_point: int) -> bool:
    """Whether a code point has ID_Continue, or is ZWNJ or ZWJ."""
    if is_id_start(code_point) or chr(code_point) in _OTHER_ID_CONTINUE:
        return True
    return unicodedata.category(chr(code_point)) in ("Mn", "Mc", "Nd", "Pc")


def _units(code_point: int) -> str:
    if code_point <= 0xFFFF:
        return chr(code_point)
    offset = code_point - 0x10000
    return chr(0xD800 + (offset >> 10)) + chr(0xDC00 + (offset & 0x3FF))


def _decimal_to_int(digits: str) -> int:
    # int() refuses more than sys.get_int_max_str_digits() digits at once.
    value = 0
    for i in range(0, len(digits), 600):
        chunk = digits[i : i + 600]
        value = value * 10 ** len(chunk) + int(chunk)
    return value


def _int_to_decimal(value: int) -> str:
    # str() has the same limit: split off the low digits first.
    base = 10**600
    chunks = []
    while value >= base:
        value, low = divmod(value, base)
        chunks.append(str(low).zfill(600))
    chunks.append(str(value))
    return "".join(reversed(chunks))


class Token:
    """One input element of the syntactic grammar.

    ``kind`` is ``"eof"``, ``"name"`` (IdentifierName, keywords included),
    ``"private"``, ``"punct"``, ``"num"``, ``"bigint"``, ``"string"``,
    ``"template"`` or ``"regexp"``.
    """

    __slots__ = (
        "digits",
        "end",
        "escaped",
        "flags",
        "kind",
        "legacy",
        "nl_before",
        "raw",
        "start",
        "tail",
        "value",
    )

    kind: str
    value: object
    start: int
    end: int
    nl_before: bool
    escaped: bool
    legacy: int | None  # offset of a legacy octal literal or escape
    raw: str  # templates: the raw value
    tail: bool  # templates: ends with a backquote
    flags: str  # regexps
    digits: str  # BigInts: decimal digits

    def __init__(self, kind: str, value: object, start: int, end: int) -> None:
        self.kind = kind
        self.value = value
        self.start = start
        self.end = end
        self.nl_before = False
        self.escaped = False
        self.legacy = None

    def is_punct(self, value: str) -> bool:
        return self.value == value and self.kind == "punct"

    def is_word(self, word: str) -> bool:
        """Whether this is the unescaped IdentifierName ``word``."""
        return self.value == word and self.kind == "name" and not self.escaped

    def __repr__(self) -> str:
        return f"Token({self.kind!r}, {self.value!r}, {self.start}, {self.end})"


class Lexer:
    """Tokens of one source text. ``module`` turns off HTML-like comments."""

    def __init__(self, source: str, *, module: bool = False) -> None:
        self.source = source
        self.module = module
        self._lines: SourceLines | None = None

    @property
    def lines(self) -> SourceLines:
        if self._lines is None:
            self._lines = SourceLines(self.source)
        return self._lines

    def error(self, message: str, offset: int) -> JSSyntaxError:
        line, column = self.lines.position(offset)
        return JSSyntaxError(message, offset, line, column)

    def skip_trivia(self, pos: int) -> tuple[int, bool]:
        """Skip white space and comments; return the offset and newline flag.

        Implements sec-white-space, sec-line-terminators, sec-comments,
        sec-hashbang and sec-html-like-comments.
        """
        source = self.source
        length = len(source)
        newline = False
        start_of_input = pos == 0
        if pos == 0 and source.startswith("#!"):
            match = _LINE_END.search(source)
            pos = match.start() if match else length
        while pos < length:
            char = source[pos]
            if char == " " or char == "\t":
                pos += 1
                continue
            if char in "\r\n\u2028\u2029":
                newline = True
                pos += 1
            elif char == "/" and pos + 1 < length and source[pos + 1] == "/":
                match = _LINE_END.search(source, pos)
                pos = match.start() if match else length
            elif char == "/" and pos + 1 < length and source[pos + 1] == "*":
                close = source.find("*/", pos + 2)
                if close < 0:
                    raise self.error("unterminated comment", pos)
                if _LINE_END.search(source, pos + 2, close):
                    newline = True
                pos = close + 2
            elif self.module:
                match = _TRIVIA.match(source, pos)
                if not match:
                    break
                pos = match.end()
            elif source.startswith("<!--", pos) or (
                (newline or start_of_input) and source.startswith("-->", pos)
            ):
                match = _LINE_END.search(source, pos)
                pos = match.start() if match else length
            else:
                match = _TRIVIA.match(source, pos)
                if not match:
                    break
                pos = match.end()
        return pos, newline

    def lex(self, pos: int) -> Token:
        """The next token at or after ``pos`` (goal InputElementDiv)."""
        source = self.source
        pos, newline = self.skip_trivia(pos)
        if pos >= len(source):
            token = Token("eof", "", pos, pos)
        else:
            char = source[pos]
            if "a" <= char <= "z" or "A" <= char <= "Z" or char == "_" or char == "$":
                token = self._name(pos)
            elif "0" <= char <= "9":
                token = self._number(pos)
            elif char == '"' or char == "'":
                token = self._string(pos)
            elif char == ".":
                if pos + 1 < len(source) and "0" <= source[pos + 1] <= "9":
                    token = self._number(pos)
                else:
                    token = self._punctuator(pos)
            elif char == "`":
                token = self.template_part(pos)
            elif char == "#":
                token = self._private(pos)
            elif char == "\\" or (char > "\x7f" and self._code_point(pos)[0] > 0x7F):
                token = self._name(pos)
            else:
                token = self._punctuator(pos)
        token.nl_before = newline
        return token

    def _punctuator(self, pos: int) -> Token:
        match = _PUNCTUATOR.match(self.source, pos)
        if not match:
            raise self.error("invalid character", pos)
        value = match.group()
        if value == "?." and "0" <= self.source[pos + 2 : pos + 3] <= "9":
            value = "?"
        return Token("punct", value, pos, pos + len(value))

    def _code_point(self, pos: int) -> tuple[int, int]:
        """The code point at ``pos`` and its length in code units."""
        source = self.source
        code = ord(source[pos])
        if 0xD800 <= code <= 0xDBFF and pos + 1 < len(source):
            low = ord(source[pos + 1])
            if 0xDC00 <= low <= 0xDFFF:
                return 0x10000 + ((code - 0xD800) << 10) + (low - 0xDC00), 2
        return code, 1

    def _unicode_escape(self, pos: int) -> tuple[int, int] | None:
        """``uXXXX`` or ``u{X}`` at ``pos`` (after the backslash)."""
        source = self.source
        if not source.startswith("u", pos):
            return None
        match = _HEXBRACE.match(source, pos + 1)
        if match:
            digits = match.group(1).lstrip("0") or "0"
            if len(digits) > 6 or int(digits, 16) > 0x10FFFF:
                return None
            return int(digits, 16), match.end()
        match = _HEX4.match(source, pos + 1)
        if match:
            return int(match.group(), 16), match.end()
        return None

    def _name(self, pos: int) -> Token:
        """IdentifierName (sec-names-and-keywords)."""
        source = self.source
        match = _ASCII_NAME.match(source, pos)
        end = match.end() if match else pos
        if match and (
            end >= len(source) or not (source[end] == "\\" or source[end] > "\x7f")
        ):
            return Token("name", match.group(), pos, end)
        parts = [match.group()] if match else []
        escaped = False
        first = not match
        while end < len(source):
            char = source[end]
            if char == "\\":
                escape = self._unicode_escape(end + 1)
                check = is_id_start if first else is_id_continue
                if escape is None:
                    raise self.error("invalid Unicode escape in identifier", end)
                code, new_end = escape
                if code != 0x24 and code != 0x5F and not check(code):
                    raise self.error("invalid identifier character escape", end)
                parts.append(_units(code))
                escaped = True
                end = new_end
            elif char <= "\x7f":
                ascii_part = _ASCII_NAME.match(source, end)
                if first:
                    if not ascii_part:
                        break
                elif not (char.isalnum() or char in "_$"):
                    break
                if ascii_part:
                    parts.append(ascii_part.group())
                    end = ascii_part.end()
                else:
                    parts.append(char)
                    end += 1
            else:
                code, size = self._code_point(end)
                if not (is_id_start(code) if first else is_id_continue(code)):
                    break
                parts.append(source[end : end + size])
                end += size
            first = False
        if first:
            raise self.error("invalid character", pos)
        token = Token("name", "".join(parts), pos, end)
        token.escaped = escaped
        return token

    def _private(self, pos: int) -> Token:
        source = self.source
        next_pos = pos + 1
        if next_pos < len(source):
            char = source[next_pos]
            if (
                _ASCII_NAME.match(source, next_pos)
                or char == "\\"
                or (char > "\x7f" and is_id_start(self._code_point(next_pos)[0]))
            ):
                token = self._name(next_pos)
                token.kind = "private"
                token.start = pos
                return token
        raise self.error("invalid private name", pos)

    def _number(self, pos: int) -> Token:
        """NumericLiteral (sec-literals-numeric-literals, sec-numeric-literals-early-errors)."""
        source = self.source
        match = _NUMBER.match(source, pos)
        assert match is not None
        end = match.end()
        legacy = match.group("legacy")
        if legacy is not None and match.group("legacyfrac") and max(legacy) < "8":
            end = pos + len(legacy)  # 07.a is the literal 07, then .a
        if end < len(source):
            char = source[end]
            if (
                "0" <= char <= "9"
                or char in "_$\\"
                or (char.isascii() and char.isalpha())
                or (char > "\x7f" and is_id_start(self._code_point(end)[0]))
            ):
                raise self.error("identifier or digit directly after a number", end)
        for group, base in (("hex", 16), ("oct", 8), ("bin", 2)):
            digits = match.group(group)
            if digits is not None:
                number = int(digits.replace("_", ""), base)
                return self._numeric(number, match.group(group + "n"), pos, end, None)
        if legacy is not None:
            fraction = match.group("legacyfrac")
            if all(c < "8" for c in legacy):
                value = float(int(legacy, 8)) if len(legacy) < 300 else float("inf")
                token = Token("num", value, pos, end)
            else:
                token = Token("num", float(legacy + fraction), pos, end)
            token.legacy = pos
            return token
        text = match.group("dec").replace("_", "")
        if match.group("decn"):
            if match.group("frac") or match.group("exp") or match.group("dotfrac"):
                raise self.error("invalid BigInt literal", pos)
            token = Token("bigint", _decimal_to_int(text), pos, end)
            token.digits = text
            return token
        return Token("num", float(text), pos, end)

    def _numeric(
        self, number: int, bigint: str | None, pos: int, end: int, legacy: int | None
    ) -> Token:
        if bigint:
            token = Token("bigint", number, pos, end)
            token.digits = _int_to_decimal(number)
        else:
            try:
                value = float(number)
            except OverflowError:
                value = float("inf")
            token = Token("num", value, pos, end)
        token.legacy = legacy
        return token

    def _string(self, pos: int) -> Token:
        """StringLiteral (sec-literals-string-literals)."""
        source = self.source
        quote = source[pos]
        plain = _STRING_PLAIN[quote]
        parts = []
        legacy = None
        end = pos + 1
        while True:
            match = plain.match(source, end)
            if match:
                parts.append(match.group())
                end = match.end()
            char = source[end : end + 1]
            if char == quote:
                break
            if char != "\\":
                raise self.error("unterminated string", pos)
            value, new_end, legacy_here = self._escape(end, template=False)
            if value is None:
                raise self.error("invalid escape sequence", end)
            if legacy_here and legacy is None:
                legacy = end
            parts.append(value)
            end = new_end
        token = Token("string", "".join(parts), pos, end + 1)
        token.legacy = legacy
        return token

    def _escape(self, pos: int, *, template: bool) -> tuple[str | None, int, bool]:
        """The escape at ``pos`` (a backslash): value, end, legacy flag.

        The value is ``None`` for an escape that is invalid here (in a template
        this includes legacy octal and ``\\8``).
        """
        source = self.source
        char = source[pos + 1 : pos + 2]
        end = pos + 2
        if not char:
            return None, pos + 1, False
        if char in _SIMPLE_ESCAPES:
            return _SIMPLE_ESCAPES[char], end, False
        if "0" <= char <= "9":
            follow = source[end : end + 1]
            if char == "0" and not ("0" <= follow <= "9"):
                return "\0", end, False
            if template:
                return None, end, True
            if char in "89":
                return char, end, True
            if char == "0" and follow in "89":
                return "\0", end, True
            limit = 3 if char <= "3" else 2
            while end < pos + 1 + limit and "0" <= source[end : end + 1] <= "7":
                end += 1
            return chr(int(source[pos + 1 : end], 8)), end, True
        if char == "x":
            match = _HEX2.match(source, end)
            if not match:
                return None, end, False
            return chr(int(match.group(), 16)), match.end(), False
        if char == "u":
            escape = self._unicode_escape(pos + 1)
            if escape is None:
                return None, end, False
            return _units(escape[0]), escape[1], False
        if char == "\r":
            if source.startswith("\n", end):
                end += 1
            return "", end, False
        if char in "\n\u2028\u2029":
            return "", end, False
        return char, end, False

    def template_part(self, pos: int) -> Token:
        """A template piece from a backquote or ``}`` at ``pos``.

        sec-template-literal-lexical-components; the parser calls this for the
        ``}`` that closes a substitution.
        """
        source = self.source
        end = pos + 1
        parts: list[str] | None = []
        while True:
            match = _TEMPLATE_PLAIN.match(source, end)
            if match:
                if parts is not None:
                    text = match.group()
                    if "\r" in text:
                        text = text.replace("\r\n", "\n").replace("\r", "\n")
                    parts.append(text)
                end = match.end()
            char = source[end : end + 1]
            if char == "`":
                tail = True
                raw_end = end
                end += 1
                break
            if char == "$":
                if source.startswith("{", end + 1):
                    tail = False
                    raw_end = end
                    end += 2
                    break
                if parts is not None:
                    parts.append("$")
                end += 1
                continue
            if char != "\\":
                raise self.error("unterminated template", pos)
            value, new_end, _ = self._escape(end, template=True)
            if value is None:
                parts = None
                # Only the backslash and the next character are certainly part
                # of the invalid escape; anything after stays plain text.
                new_end = min(end + 2, len(source))
            elif parts is not None:
                parts.append(value)
            end = new_end
        raw = source[pos + 1 : raw_end]
        if "\r" in raw:
            raw = raw.replace("\r\n", "\n").replace("\r", "\n")
        token = Token("template", None if parts is None else "".join(parts), pos, end)
        token.raw = raw
        token.tail = tail
        token.nl_before = False
        return token

    def regexp(self, pos: int) -> Token:
        """A RegularExpressionLiteral starting with the ``/`` at ``pos``.

        sec-literals-regular-expression-literals: only the body and the flags
        are read here; the flags are checked, the pattern is not.
        """
        source = self.source
        length = len(source)
        end = pos + 1
        in_class = False
        while True:
            if end >= length or source[end] in "\r\n\u2028\u2029":
                raise self.error("unterminated regular expression", pos)
            char = source[end]
            if char == "\\":
                end += 1
                if end >= length or source[end] in "\r\n\u2028\u2029":
                    raise self.error("unterminated regular expression", pos)
            elif in_class:
                if char == "]":
                    in_class = False
            elif char == "[":
                in_class = True
            elif char == "/":
                break
            end += 1
        body = source[pos + 1 : end]
        end += 1
        start_flags = end
        while end < length:
            char = source[end]
            if char == "\\":
                raise self.error("invalid regular expression flags", end)
            if char.isascii():
                if not (char.isalnum() or char in "_$"):
                    break
                end += 1
            else:
                code, size = self._code_point(end)
                if not is_id_continue(code):
                    break
                end += size
        flags = source[start_flags:end]
        if (
            any(flag not in _REGEXP_FLAGS for flag in flags)
            or len(set(flags)) != len(flags)
            or ("u" in flags and "v" in flags)
        ):
            raise self.error("invalid regular expression flags", start_flags)
        token = Token("regexp", body, pos, end)
        token.flags = flags
        return token
