"""The export names of a CommonJS module, found without running it.

Node gives a CommonJS module named exports, beside ``default``, when an ES
module imports it: the names ``cjs-module-lexer`` finds in its source (Node
26.15.0 runs its C++ port, ``merve``). This is our own version of that scan,
with the same patterns and the same quirks, so that the same names come out.

``scan`` never runs code and never fails; a shape it does not know gives
fewer names, and source the lexer would reject gives none. The work is linear
in the length of the source: a regular expression finds the next character or
word that matters, and everything between is skipped.

The lexer tracks only brackets, strings, comments, template literals and
regular expression literals (telling ``/`` from division by the token before
it), and at a few words tries to match a fixed token pattern. Positions below
are indices into the source; a handler returns the index of the last character
it used up.
"""

from __future__ import annotations

import re
import string
from dataclasses import dataclass, field

__all__ = ["CjsExports", "scan"]


@dataclass(frozen=True)
class CjsExports:
    """What ``scan`` finds: the export names, and the requests of the modules
    whose exports are exported again (``module.exports = require('x')``).
    """

    names: tuple[str, ...] = field(default=())
    reexports: tuple[str, ...] = field(default=())


def scan(source: str) -> CjsExports:
    """The export names and reexports of a CommonJS module's source text."""
    try:
        return _Scanner(source).run()
    except _Rejected:
        return CjsExports()


class _Rejected(Exception):
    """The source is one the lexer gives up on."""


# The next thing the main loop has to look at.
_CANDIDATE = re.compile(
    r"[(){}'\"/`]|import|require|_(?:interopRequireWildcard|_export)"
    r"|export|class|module|Object"
)
# Spaces and comments between the tokens of a pattern.
_GAP = re.compile(
    r"(?:[\t-\r ]+|//[^\r\n]*[\r\n]?"
    r"|/\*[^*]*\*+(?:[^/*][^*]*\*+)*/|/\*.*)*",
    re.DOTALL,
)
_LINE_END = re.compile(r"[\r\n]|\Z")
_STRING = {
    quote: re.compile(
        rf"[^{quote}\\\r\n]*(?:\\(?:\r\n|.)[^{quote}\\\r\n]*)*{quote}", re.DOTALL
    )
    for quote in "'\""
}
_TEMPLATE = re.compile(r"[^`\\$]*(?:(?:\\.|\$(?!\{))[^`\\$]*)*(`|\$\{)", re.DOTALL)
_REGEXP = re.compile(
    r"[^/\\\[\r\n]*(?:(?:\\.|\[[^\]\\\r\n]*(?:\\.[^\]\\\r\n]*)*\])[^/\\\[\r\n]*)*/",
    re.DOTALL,
)
# An identifier: as in Node's lexer, every character past ASCII is part of one.
_IDENTIFIER = re.compile("[A-Za-z_$\x80-\U0010ffff][A-Za-z0-9_$\x80-\U0010ffff]*")
_SURROGATE_PAIR = re.compile("([\ud800-\udbff])([\udc00-\udfff])")
_SURROGATE = re.compile("[\ud800-\udfff]")
_ESCAPE = re.compile(
    r"\\(?:x([0-9a-fA-F]{2})|u([0-9a-fA-F]{4})|u\{([0-9a-fA-F]+)\}|([\s\S]))"
)
# Any other escaped character stands for itself, a digit or a line end too.
_SIMPLE_ESCAPES = {
    "n": "\n",
    "r": "\r",
    "t": "\t",
    "b": "\b",
    "f": "\f",
    "v": "\v",
    "0": "\0",
}

_SPACE = "\t\n\v\f\r "
_WORD = frozenset("$_0123456789" + string.ascii_letters)
# What may stand before a keyword: space, or punctuation other than a dot.
_BEFORE_KEYWORD = frozenset(_SPACE + "!%&()*+,-/:;<=>?[]^{|}~")
# After these, "/" starts a regular expression.
_EXPRESSION_PUNCTUATORS = frozenset("!%&(*+,-.:;<=>?[^{|~")
# The words after which "/" starts a regular expression.
_EXPRESSION_KEYWORDS = (
    "await",
    "case",
    "debugger",
    "delete",
    "do",
    "else",
    "in",
    "instanceof",
    "new",
    "return",
    "throw",
    "typeof",
    "void",
    "yield",
)
_KEYWORD_ENDS = frozenset(word[-1] for word in _EXPRESSION_KEYWORDS)


def _decode(text: str) -> str | None:
    """The name a slot stands for: an identifier as written, a string literal
    with its escapes; ``None`` if it is not a name (a lone surrogate, a bad
    escape).
    """
    if text[:1] not in ("'", '"'):
        return text
    body = text[1:-1]
    if "\\" in body:
        try:
            body = _ESCAPE.sub(_unescape, body)
        except ValueError:
            return None
    body = _SURROGATE_PAIR.sub(_join_pair, body)
    return None if _SURROGATE.search(body) else body


def _join_pair(match: re.Match[str]) -> str:
    high, low = ord(match[1]) - 0xD800, ord(match[2]) - 0xDC00
    return chr(0x10000 + (high << 10) + low)


def _unescape(match: re.Match[str]) -> str:
    hex2, hex4, braced, other = match.groups()
    if other is None:
        return chr(int(hex2 or hex4 or braced, 16))  # ValueError past 10FFFF
    if other in ("x", "u"):
        raise ValueError("bad escape")
    return _SIMPLE_ESCAPES.get(other, other)


class _Scanner:
    def __init__(self, source: str) -> None:
        self.source = source
        self.length = len(source)
        self.names: dict[str, None] = {}
        self.reexports: dict[str, None] = {}
        #: The variables bound to a ``require`` at the top level.
        self.stars: dict[str, str | None] = {}
        self.last_require: str | None = None
        #: What the last ``require`` matched asked for.
        self.required: str | None = None
        #: The open brackets: (position of the token before, a class body).
        self.opens: list[tuple[int, bool]] = []
        #: The same for the last one closed.
        self.closed: tuple[int, bool] = (-1, False)
        #: The bracket depth of each open ``${``.
        self.templates: list[int] = []
        self.class_next = False
        self.last = -1  # the position of the last token's last character
        self.division = -1  # that of the last "/" taken as division

    # -- characters ------------------------------------------------------

    def at(self, pos: int) -> str:
        return self.source[pos] if 0 <= pos < self.length else ""

    def gap(self, pos: int) -> int:
        """The first position from ``pos`` that is not space or comment."""
        return _GAP.match(self.source, pos).end()  # type: ignore[union-attr]

    def match(self, pos: int, *texts: str) -> int:
        """The position after ``texts``, each after any gap; -1 if they are
        not there, or ``pos`` is -1. Words are matched as prefixes, as the
        lexer does.
        """
        if pos < 0:
            return -1
        source = self.source
        for text in texts:
            pos = self.gap(pos)
            if not source.startswith(text, pos):
                return -1
            pos += len(text)
        return pos

    def optional(self, pos: int, text: str) -> int:
        end = self.match(pos, text)
        return pos if end < 0 else end

    def identifier(self, pos: int) -> int:
        """The position after the identifier at ``pos``, -1 if there is none.
        A ``\\`` escape is not part of one.
        """
        found = _IDENTIFIER.match(self.source, pos)
        return -1 if found is None else found.end()

    def word(self, pos: int) -> tuple[str, int]:
        """The identifier after the gap at ``pos`` and the position after it,
        or ``("", -1)``.
        """
        if pos < 0:
            return "", -1
        pos = self.gap(pos)
        end = self.identifier(pos)
        return (self.source[pos:end], end) if end >= 0 else ("", -1)

    def quoted(self, pos: int) -> int:
        """The position after the string literal at ``pos``; -1 if there is
        no quote there.
        """
        pattern = _STRING.get(self.at(pos))
        if pattern is None:
            return -1
        found = pattern.match(self.source, pos + 1)
        if found is None:
            raise _Rejected
        return found.end()

    def ends_with(self, pos: int, word: str) -> bool:
        start = pos - len(word) + 1
        return start >= 0 and self.source.startswith(word, start)

    def ends_with_keyword(self, pos: int, words: tuple[str, ...]) -> bool:
        """Whether one of ``words``, on its own, ends at ``pos``."""
        return any(
            self.ends_with(pos, word) and self.keyword_start(pos - len(word) + 1)
            for word in words
        )

    def keyword_start(self, pos: int) -> bool:
        return pos == 0 or self.source[pos - 1] in _BEFORE_KEYWORD

    def member_start(self, pos: int) -> bool:
        return self.keyword_start(pos) or self.source[pos - 1] == "."

    # -- the main loop ---------------------------------------------------

    def run(self) -> CjsExports:
        source = self.source
        pos = 0
        if source.startswith("#!"):
            pos = _LINE_END.search(source, 2).end()  # type: ignore[union-attr]
        search = _CANDIDATE.search
        while True:
            found = search(source, pos)
            start = found.start() if found else self.length
            back = start - 1
            while back >= pos and source[back] in _SPACE:
                back -= 1
            if back >= pos:
                self.last = back
            if found is None:
                break
            char = source[start]
            end = start
            if char == "(":
                self.opens.append((self.last, False))
            elif char == "{":
                self.opens.append((self.last, self.class_next))
                self.class_next = False
            elif char == ")" or char == "}":
                if not self.opens:
                    raise _Rejected
                depth = len(self.opens)
                self.closed = self.opens.pop()
                if char == "}" and self.templates:
                    if self.templates[-1] == depth:
                        self.templates.pop()
                        end = self.template(start + 1)
                    elif depth - 1 < self.templates[-1]:
                        raise _Rejected
            elif char == "'" or char == '"':
                end = self.quoted(start) - 1
            elif char == "`":
                end = self.template(start + 1)
            elif char == "/":
                after = source[start + 1 : start + 2]
                if after == "/":
                    pos = _LINE_END.search(source, start + 2).end()  # type: ignore[union-attr]
                    continue
                if after == "*":
                    close = source.find("*/", start + 2)
                    pos = self.length if close < 0 else close + 2
                    continue
                end = self.slash(start)
            else:
                end = self.keyword(start, found.group())
            self.last = end
            pos = end + 1
        if self.templates or self.opens:
            raise _Rejected
        return CjsExports(tuple(self.names), tuple(self.reexports))

    def template(self, pos: int) -> int:
        """Skip template text from ``pos``, to its end or a ``${``."""
        found = _TEMPLATE.match(self.source, pos)
        if found is None:
            raise _Rejected
        if found.group(1) != "`":
            self.opens.append((self.last, False))
            self.templates.append(len(self.opens))
        return found.end() - 1

    def slash(self, start: int) -> int:
        """A ``/`` that starts no comment: division, or a regular expression
        to skip.
        """
        if not self.starts_regexp():
            self.division = start
            return start
        found = _REGEXP.match(self.source, start + 1)
        if found is None:
            raise _Rejected
        self.division = -1
        return found.end() - 1

    def starts_regexp(self) -> bool:
        last = self.last
        if last < 0:
            return True
        char = self.source[last]
        before = self.at(last - 1)
        if char in _EXPRESSION_PUNCTUATORS:
            # Not after "1.", "++" or "--".
            number = char == "." and "0" <= before <= "9"
            if not number and not (char in "+-" and before == char):
                return True
        elif char == ")":
            token = self.closed[0]
            if self.ends_with_keyword(token, ("while", "for", "if")):
                return True
        elif char == "}":
            token, is_class = self.closed
            if is_class or self.opens_block(token):
                return True
        elif char == "/":
            return self.division == last
        return char in _KEYWORD_ENDS and self.ends_with_keyword(
            last, _EXPRESSION_KEYWORDS
        )

    def opens_block(self, pos: int) -> bool:
        """Whether a ``{`` after the token at ``pos`` opens a block."""
        if pos < 0 or self.at(pos) in (";", ")") or self.ends_with(pos, "=>"):
            return True
        return self.ends_with_keyword(pos, ("catch", "finally", "else"))

    # -- words -----------------------------------------------------------

    def keyword(self, start: int, word: str) -> int:
        """Handle a candidate word at ``start``; where it ends (``start`` when
        it means nothing here, so that the search goes on inside it).
        """
        top = not self.opens
        if word == "import":
            if top and self.keyword_start(start):
                return self.import_word(start)
        elif word == "require":
            if top:
                end = self.require(start)
                if end >= 0:
                    self.bind_require(start)
                    return end
        elif word == "_interopRequireWildcard":
            if top and self.member_start(start):
                return self.interop_wildcard(start)
        elif word == "__export":
            if top and self.member_start(start):
                return self.export_star(start)
        elif word == "export":
            if self.keyword_start(start):
                if self.at(start + 6) == "s":
                    return self.exports_member(start + 7, module=False)
                if top:
                    return self.export_word(start)
        elif word == "class":
            after = self.at(start + 5)
            if self.keyword_start(start) and after and after in _SPACE:
                self.class_next = True
        elif word == "module":
            if self.keyword_start(start):
                return self.module_word(start)
        elif self.keyword_start(start):
            return self.object_word(start, top)
        return start

    def import_word(self, start: int) -> int:
        """``import(`` is an expression; ``import.meta`` and a declaration are
        ES module code, which the lexer rejects.
        """
        pos = self.gap(start + 6)
        char = self.at(pos)
        if char == "(":
            self.opens.append((start, False))
            return pos
        if char == ".":
            end = self.match(pos + 1, "meta")
            if end >= 0 and self.identifier(end - 4) == end:  # not ``metadata``
                raise _Rejected
        elif char in ("'", '"', "{", "*") or pos != start + 6:
            raise _Rejected
        return pos

    def export_word(self, start: int) -> int:
        pos = self.gap(start + 6)
        char = self.at(pos)
        if pos == start + 6 and char != "." and char not in _BEFORE_KEYWORD:
            return pos
        raise _Rejected

    def require(self, start: int) -> int:
        """``require('x')`` at ``start``: the position of its ``)`` with
        ``self.required`` set, or -1.
        """
        if not self.source.startswith("require", start):
            return -1
        pos = self.match(start + 7, "(")
        if pos < 0:
            return -1
        pos = self.gap(pos)
        end = self.quoted(pos)
        if end < 0:
            return -1
        close = self.gap(end)
        if self.at(close) != ")":
            return -1
        self.required = _decode(self.source[pos:end])
        return close

    def add_reexport(self, request: str | None) -> None:
        if request is not None:
            self.reexports[request] = None

    def add_name(self, text: str) -> None:
        name = _decode(text)
        if name is not None:
            self.names[name] = None

    def bind_require(self, start: int) -> None:
        """A ``require`` at the top level: for ``var x = require(...)``,
        going back from ``start``, remember which module ``x`` is, for a
        later star export.
        """
        self.last_require = self.required
        if not self.keyword_start(start):
            return
        source = self.source
        pos = start - 1
        while pos >= 0 and source[pos] == " ":
            pos -= 1
        if pos < 0 or source[pos] != "=":
            return
        pos -= 1
        while pos >= 0 and source[pos] == " ":
            pos -= 1
        end = pos + 1
        while pos >= 0 and (source[pos] >= "\x80" or source[pos] in _WORD):
            pos -= 1
        name = source[pos + 1 : end]
        if not name or name[0] in "0123456789" or self.at(pos) != " ":
            return
        while pos >= 0 and source[pos] == " ":
            pos -= 1
        if self.ends_with_keyword(pos, ("var", "let", "const")):
            self.stars[name] = self.last_require

    def interop_wildcard(self, start: int) -> int:
        pos = start + len("_interopRequireWildcard")
        if self.at(pos) != "(":
            return pos
        pos += 1
        self.opens.append((self.last, False))
        end = self.require(pos)
        if end < 0:
            return pos
        self.bind_require(start)
        return end

    def export_star(self, start: int) -> int:
        """``__export(require('x'))`` and ``__exportStar(...)``."""
        pos = start + len("__export")
        if self.source.startswith("Star", pos):
            pos += 4
        if self.at(pos) != "(":
            return pos
        self.opens.append((self.last, False))
        if self.at(pos + 1) != "r":
            return pos
        end = self.require(pos + 1)
        if end < 0:
            return pos + 1
        self.add_reexport(self.required)
        return end

    def exports_member(self, pos: int, *, module: bool) -> int:
        """After ``exports``, or ``module.exports``: an assignment to a name,
        or to ``module.exports`` itself. ``pos`` is after the word.
        """
        resume = pos - 1
        pos = self.gap(pos)
        char = self.at(pos)
        if char == ".":
            name_start = self.gap(pos + 1)
            name_end = self.identifier(name_start)
            if name_end >= 0:
                pos = self.gap(name_end)
                if self.at(pos) == "=":
                    self.add_name(self.source[name_start:name_end])
                    return pos
        elif char == "[":
            name_start = self.gap(pos + 1)
            name_end = self.quoted(name_start)
            if name_end >= 0:
                pos = self.match(name_end, "]", "=")
                if pos >= 0:
                    self.add_name(self.source[name_start:name_end])
                    return pos - 1
        elif char == "=" and module:
            self.reexports.clear()
            pos = self.gap(pos + 1)
            if self.at(pos) == "{":
                return self.literal_exports(pos)
            if self.require(pos) >= 0:
                self.add_reexport(self.required)
        return resume

    def module_word(self, start: int) -> int:
        pos = self.match(start + 6, ".")
        if pos >= 0:
            pos = self.gap(pos)
            if self.source.startswith("exports", pos):
                return self.exports_member(pos + 7, module=True)
        return start + 5

    def literal_exports(self, brace: int) -> int:
        """``module.exports = {``: names until something that is not a name,
        a string key or a spread; then the ``{`` is read again as a block.
        """
        source = self.source
        bail = brace - 1
        pos = brace + 1
        while pos < self.length:
            pos = start = self.gap(pos)
            end = self.identifier(pos)
            if end >= 0:
                pos = self.gap(end)
                if self.at(pos) == ":":
                    pos = self.literal_value(pos + 1)
                    if pos < 0:
                        return bail
                self.add_name(source[start:end])
            elif source.startswith("...", pos):
                pos += 3
                end = self.require(pos)
                if end >= 0:
                    self.add_reexport(self.required)
                    pos = end + 1
                else:
                    pos = self.identifier(pos)
                    if pos < 0:
                        return bail
                pos = self.gap(pos)
            elif (end := self.quoted(pos)) >= 0:
                pos = self.gap(end)
                if self.at(pos) == ":":
                    pos = self.literal_value(pos + 1)
                    if pos < 0:
                        return bail
                    self.add_name(source[start:end])
            else:
                return bail
            # No gap is skipped after a value, as in the lexer.
            char = self.at(pos)
            if char == "}":
                return pos
            if char != ",":
                return bail
            pos += 1
        return self.length

    def literal_value(self, pos: int) -> int:
        """The position after the value of a key in the literal: a name. A
        ``require`` there is a reexport too, as in ``merve``, though the ``(``
        after it then ends the object.
        """
        pos = self.gap(pos)
        if self.require(pos) >= 0:
            self.add_reexport(self.required)
        return self.identifier(pos)

    # -- Object.defineProperty and Object.keys ---------------------------

    def exports_object(self, pos: int) -> int:
        """``exports`` or ``module.exports``; the position after it, or -1."""
        dotted = self.match(pos, "module", ".")
        return self.match(pos if dotted < 0 else dotted, "exports")

    def object_word(self, start: int, top: bool) -> int:
        resume = start + 5
        pos = self.match(start + 6, ".")
        if pos < 0:
            return resume
        pos = self.gap(pos)
        if self.source.startswith("defineProperty", pos):
            return self.define_property(pos + 14)
        if top and self.source.startswith("keys", pos):
            return self.object_keys(pos + 4)
        return resume

    def define_property(self, pos: int) -> int:
        """``Object.defineProperty(exports, 'name', {...`` from after the
        word: a name for a ``value`` or a simple getter, nothing otherwise.
        ``cjs-module-lexer`` also drops a name that another such call defines
        in another way; ``merve`` does not, and neither do we.
        """
        resume = pos - 1
        pos = self.match(self.exports_object(self.match(pos, "(")), ",")
        if pos < 0:
            return resume
        name_start = self.gap(pos)
        name_end = self.quoted(name_start)
        if name_end < 0:
            return resume
        name = _decode(self.source[name_start:name_end])
        if name is None:
            return resume
        pos = self.match(name_end, ",", "{")
        if pos >= 0 and self.source.startswith("enumerable", self.gap(pos)):
            pos = self.match(pos, "enumerable", ":", "true", ",")
        if pos >= 0:
            pos = self.gap(pos)
            if self.source.startswith("value", pos):
                if self.match(pos + 5, ":") >= 0:
                    self.names[name] = None
                    return resume
            elif self.source.startswith("get", pos):
                end = self.getter(pos + 3)
                if end >= 0:
                    self.names[name] = None
                    return end
        return resume

    def function_head(self, pos: int) -> int:
        """After ``get``: ``(`` or ``: function name? (``, then ``) { return``."""
        after = self.match(pos, ":")
        if after >= 0:
            pos = self.match(after, "function")
            if pos < 0:
                return -1
            name = self.gap(pos)
            if self.at(name) != "(":
                if name == pos:
                    return -1
                pos = self.identifier(name)
        return self.match(pos, "(", ")", "{", "return")

    def getter(self, pos: int) -> int:
        """A getter that returns a name or a member of one; the position of
        the ``)`` closing ``defineProperty``, or -1.
        """
        _, pos = self.word(self.function_head(pos))
        if pos < 0:
            return -1
        pos = self.gap(pos)
        if self.at(pos) == ".":
            _, pos = self.word(pos + 1)
        elif self.at(pos) == "[":
            pos = self.quoted(self.gap(pos + 1))
            pos = self.match(pos, "]")
        if pos < 0:
            return -1
        pos = self.match(self.optional(pos, ";"), "}")
        if pos < 0:
            return -1
        pos = self.match(self.optional(pos, ","), "}", ")")
        return -1 if pos < 0 else pos - 1

    def object_keys(self, pos: int) -> int:
        """The star export loop Babel writes, ``Object.keys(x).forEach(...)``,
        from after ``keys``.
        """
        resume = pos - 1
        source_name, pos = self.word(self.match(pos, "("))
        if pos < 0:
            return resume
        pos = self.gap(pos)
        if self.at(pos) != ")":
            return resume
        resume = pos
        pos = self.match(pos + 1, ".", "forEach")
        if pos < 0:
            return resume
        resume = self.gap(pos) - 1
        key, pos = self.word(self.match(pos, "(", "function", "("))
        pos = self.match(pos, ")", "{", "if", "(", key)
        if pos < 0:
            return resume
        pos = self.gap(pos)
        if self.at(pos) == "=":
            pos = self.skip_default(pos, source_name, key)
        elif self.at(pos) == "!":
            pos = self.not_default(pos, key)
        else:
            return resume
        if pos < 0:
            return resume
        pos = self.copy_key(pos, source_name, key)
        close = self.match(pos, "}", ")")
        if close < 0:
            return resume
        request = self.stars.get(source_name)
        if request is not None:
            self.add_reexport(request)
            return resume
        return close - 1

    def quoted_word(self, pos: int, text: str) -> int:
        """``'text'`` or ``"text"``, a gap allowed before the closing quote."""
        if pos < 0:
            return -1
        pos = self.gap(pos)
        quote = self.at(pos)
        if quote not in ("'", '"') or not self.source.startswith(text, pos + 1):
            return -1
        return self.match(pos + 1 + len(text), quote)

    def returns(self, pos: int) -> int:
        """``return;``, the semicolon optional."""
        pos = self.match(pos, "return")
        return -1 if pos < 0 else self.optional(pos, ";")

    def has_own(self, pos: int, key: str) -> int:
        """``Object[.prototype].hasOwnProperty.call(name, key)``."""
        pos = self.match(pos, "Object", ".")
        if pos < 0:
            return -1
        proto = self.match(pos, "prototype", ".")
        pos = pos if proto < 0 else proto
        _, pos = self.word(self.match(pos, "hasOwnProperty", ".", "call", "("))
        return self.match(pos, ",", key, ")")

    def skip_default(self, pos: int, source_name: str, key: str) -> int:
        """``=== 'default' || k === '__esModule') return;`` and what may
        follow it, up to the statement that copies the key.
        """
        pos = self.quoted_word(self.match(pos, "==="), "default")
        pos = self.quoted_word(self.match(pos, "||", key, "==="), "__esModule")
        pos = self.returns(self.match(pos, ")"))
        if pos < 0:
            return -1
        inner = self.match(pos, "if")
        if inner < 0:
            return pos
        inner = self.match(inner, "(")
        if inner < 0:
            return -1
        own = self.has_own(inner, key)
        if own >= 0:
            pos = self.returns(self.match(own, ")"))
            if pos < 0:
                return -1
            inner = self.match(pos, "if")
            if inner < 0:
                return pos
            inner = self.match(inner, "(")
        # `k in exports && exports[k] === x[k]) return;`
        pos = self.exports_object(self.match(inner, key, "in "))
        pos = self.exports_object(self.match(pos, "&&"))
        pos = self.match(pos, "[", key, "]", "===", source_name, "[", key, "]", ")")
        return self.returns(pos)

    def not_default(self, pos: int, key: str) -> int:
        """``!== 'default' [&& !has_own(k)])``."""
        pos = self.quoted_word(self.match(pos, "!=="), "default")
        more = self.match(pos, "&&")
        if more >= 0:
            pos = self.match(more, "!")
            if pos < 0:
                return -1
            start = self.gap(pos)
            if self.source.startswith("Object.", start):
                pos = self.has_own(start, key)
            else:
                _, pos = self.word(start)
                pos = self.match(pos, ".", "hasOwnProperty", "(", key, ")")
        return self.match(pos, ")")

    def copy_key(self, pos: int, source_name: str, key: str) -> int:
        """``exports[k] = x[k];`` or the getter that does the same."""
        value = (source_name, "[", key, "]")
        direct = self.exports_object(pos)
        if direct >= 0:
            pos = self.match(direct, "[", key, "]", "=", *value)
            return -1 if pos < 0 else self.optional(pos, ";")
        pos = self.match(pos, "Object", ".", "defineProperty", "(")
        pos = self.match(self.exports_object(pos), ",", key, ",", "{")
        pos = self.match(pos, "enumerable", ":", "true", ",", "get")
        if pos >= 0:
            pos = self.match(self.function_head(pos), *value)
        if pos >= 0:
            pos = self.match(self.optional(pos, ";"), "}")
        if pos >= 0:
            pos = self.match(self.optional(pos, ","), "}", ")")
        return -1 if pos < 0 else self.optional(pos, ";")
