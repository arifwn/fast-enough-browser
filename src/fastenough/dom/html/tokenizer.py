"""A pure Python implementation of the WHATWG HTML tokenizer.

The tokenizer is a state machine, as described in "Tokenization" of the HTML
standard. It is independent of the tree builder: iterate over a :class:`Tokenizer`
to get tokens, and change :attr:`Tokenizer.state` between tokens to put the
tokenizer into RCDATA, RAWTEXT, script data or PLAINTEXT mode. The tree builder
must also set :attr:`Tokenizer.last_start_tag` (for the "appropriate end tag"
checks) and :attr:`Tokenizer.allow_cdata` (true only in foreign content).
:attr:`Tokenizer.has_cdata_marker` is true when the input contains a CDATA
section start marker, so the tree builder can skip maintaining
``allow_cdata`` for input that cannot have one.

Parse errors are reported through the ``on_error`` callback using the spec's
error code names. They never stop tokenization and no input makes the tokenizer
raise.

Character data is merged into one :class:`Character` token per run instead of
one token per code point, and ordinary text is consumed in runs rather than one
character at a time.
"""

from __future__ import annotations

import re
from bisect import bisect_left
from collections import deque
from enum import Enum, auto

from .entities import MAX_NAMED_REFERENCE_LENGTH, NAMED_CHARACTER_REFERENCES


class State(Enum):
    """Tokenizer states, in the order the standard defines them."""

    DATA = auto()
    RCDATA = auto()
    RAWTEXT = auto()
    SCRIPT_DATA = auto()
    PLAINTEXT = auto()
    TAG_OPEN = auto()
    END_TAG_OPEN = auto()
    TAG_NAME = auto()
    RCDATA_LESS_THAN_SIGN = auto()
    RCDATA_END_TAG_OPEN = auto()
    RCDATA_END_TAG_NAME = auto()
    RAWTEXT_LESS_THAN_SIGN = auto()
    RAWTEXT_END_TAG_OPEN = auto()
    RAWTEXT_END_TAG_NAME = auto()
    SCRIPT_DATA_LESS_THAN_SIGN = auto()
    SCRIPT_DATA_END_TAG_OPEN = auto()
    SCRIPT_DATA_END_TAG_NAME = auto()
    SCRIPT_DATA_ESCAPE_START = auto()
    SCRIPT_DATA_ESCAPE_START_DASH = auto()
    SCRIPT_DATA_ESCAPED = auto()
    SCRIPT_DATA_ESCAPED_DASH = auto()
    SCRIPT_DATA_ESCAPED_DASH_DASH = auto()
    SCRIPT_DATA_ESCAPED_LESS_THAN_SIGN = auto()
    SCRIPT_DATA_ESCAPED_END_TAG_OPEN = auto()
    SCRIPT_DATA_ESCAPED_END_TAG_NAME = auto()
    SCRIPT_DATA_DOUBLE_ESCAPE_START = auto()
    SCRIPT_DATA_DOUBLE_ESCAPED = auto()
    SCRIPT_DATA_DOUBLE_ESCAPED_DASH = auto()
    SCRIPT_DATA_DOUBLE_ESCAPED_DASH_DASH = auto()
    SCRIPT_DATA_DOUBLE_ESCAPED_LESS_THAN_SIGN = auto()
    SCRIPT_DATA_DOUBLE_ESCAPE_END = auto()
    BEFORE_ATTRIBUTE_NAME = auto()
    ATTRIBUTE_NAME = auto()
    AFTER_ATTRIBUTE_NAME = auto()
    BEFORE_ATTRIBUTE_VALUE = auto()
    ATTRIBUTE_VALUE_DOUBLE_QUOTED = auto()
    ATTRIBUTE_VALUE_SINGLE_QUOTED = auto()
    ATTRIBUTE_VALUE_UNQUOTED = auto()
    AFTER_ATTRIBUTE_VALUE_QUOTED = auto()
    SELF_CLOSING_START_TAG = auto()
    BOGUS_COMMENT = auto()
    MARKUP_DECLARATION_OPEN = auto()
    COMMENT_START = auto()
    COMMENT_START_DASH = auto()
    COMMENT = auto()
    COMMENT_LESS_THAN_SIGN = auto()
    COMMENT_LESS_THAN_SIGN_BANG = auto()
    COMMENT_LESS_THAN_SIGN_BANG_DASH = auto()
    COMMENT_LESS_THAN_SIGN_BANG_DASH_DASH = auto()
    COMMENT_END_DASH = auto()
    COMMENT_END = auto()
    COMMENT_END_BANG = auto()
    DOCTYPE = auto()
    BEFORE_DOCTYPE_NAME = auto()
    DOCTYPE_NAME = auto()
    AFTER_DOCTYPE_NAME = auto()
    AFTER_DOCTYPE_PUBLIC_KEYWORD = auto()
    BEFORE_DOCTYPE_PUBLIC_IDENTIFIER = auto()
    DOCTYPE_PUBLIC_IDENTIFIER_DOUBLE_QUOTED = auto()
    DOCTYPE_PUBLIC_IDENTIFIER_SINGLE_QUOTED = auto()
    AFTER_DOCTYPE_PUBLIC_IDENTIFIER = auto()
    BETWEEN_DOCTYPE_PUBLIC_AND_SYSTEM_IDENTIFIERS = auto()
    AFTER_DOCTYPE_SYSTEM_KEYWORD = auto()
    BEFORE_DOCTYPE_SYSTEM_IDENTIFIER = auto()
    DOCTYPE_SYSTEM_IDENTIFIER_DOUBLE_QUOTED = auto()
    DOCTYPE_SYSTEM_IDENTIFIER_SINGLE_QUOTED = auto()
    AFTER_DOCTYPE_SYSTEM_IDENTIFIER = auto()
    BOGUS_DOCTYPE = auto()
    CDATA_SECTION = auto()
    CDATA_SECTION_BRACKET = auto()
    CDATA_SECTION_END = auto()
    CHARACTER_REFERENCE = auto()
    NAMED_CHARACTER_REFERENCE = auto()
    AMBIGUOUS_AMPERSAND = auto()
    NUMERIC_CHARACTER_REFERENCE = auto()
    HEXADECIMAL_CHARACTER_REFERENCE_START = auto()
    HEXADECIMAL_CHARACTER_REFERENCE = auto()
    DECIMAL_CHARACTER_REFERENCE = auto()


# States that start a content mode and can therefore be entered between tokens.
# Every other state is internal: it needs the tag, attribute, comment or DOCTYPE
# the tokenizer was in the middle of, so entering it from outside would crash on
# the next step.
_ENTRY_STATES = frozenset(
    {
        State.DATA,
        State.RCDATA,
        State.RAWTEXT,
        State.SCRIPT_DATA,
        State.PLAINTEXT,
        State.CDATA_SECTION,
    }
)

# ``auto()`` gives the states dense values starting at 1, so this maps the
# internal integer state back to the enum for the public property.
_STATE_BY_VALUE = [None, *list(State)]


class StartTag:
    """A start tag token."""

    __slots__ = ("attributes", "name", "self_closing")

    def __init__(self, name, attributes, self_closing=False):
        self.name = name
        self.attributes = attributes
        self.self_closing = self_closing

    def __eq__(self, other):
        if type(other) is not type(self):
            return NotImplemented
        return (
            self.name == other.name
            and self.attributes == other.attributes
            and self.self_closing == other.self_closing
        )

    __hash__ = None

    def __repr__(self):
        return (
            f"StartTag({self.name!r}, {self.attributes!r}, "
            f"self_closing={self.self_closing!r})"
        )


class EndTag:
    """An end tag token."""

    __slots__ = ("name",)

    def __init__(self, name):
        self.name = name

    def __eq__(self, other):
        if type(other) is not type(self):
            return NotImplemented
        return self.name == other.name

    __hash__ = None

    def __repr__(self):
        return f"EndTag({self.name!r})"


class Character:
    """A run of character data."""

    __slots__ = ("data",)

    def __init__(self, data):
        self.data = data

    def __eq__(self, other):
        if type(other) is not type(self):
            return NotImplemented
        return self.data == other.data

    __hash__ = None

    def __repr__(self):
        return f"Character({self.data!r})"


class Comment:
    """A comment token."""

    __slots__ = ("data",)

    def __init__(self, data):
        self.data = data

    def __eq__(self, other):
        if type(other) is not type(self):
            return NotImplemented
        return self.data == other.data

    __hash__ = None

    def __repr__(self):
        return f"Comment({self.data!r})"


class Doctype:
    """A DOCTYPE token. Missing identifiers are ``None``."""

    __slots__ = ("force_quirks", "name", "public_id", "system_id")

    def __init__(self, name, public_id, system_id, force_quirks):
        self.name = name
        self.public_id = public_id
        self.system_id = system_id
        self.force_quirks = force_quirks

    def __eq__(self, other):
        if type(other) is not type(self):
            return NotImplemented
        return (
            self.name == other.name
            and self.public_id == other.public_id
            and self.system_id == other.system_id
            and self.force_quirks == other.force_quirks
        )

    __hash__ = None

    def __repr__(self):
        return (
            f"Doctype({self.name!r}, {self.public_id!r}, {self.system_id!r}, "
            f"force_quirks={self.force_quirks!r})"
        )


class _Parts:
    """A string buffer that appends without copying the text built so far.

    ``text += more`` on an object attribute copies the whole string every time,
    because CPython only optimizes ``+=`` for locals. A long run built one piece
    at a time is therefore quadratic. Keeping the pieces in a list and joining
    them once, when the token is emitted, keeps it linear.
    """

    __slots__ = ("_pieces",)

    def __init__(self, text=""):
        self._pieces = [text] if text else []

    def __bool__(self):
        return bool(self._pieces)

    def append(self, text):
        if text:
            self._pieces.append(text)

    def clear(self):
        self._pieces.clear()

    def value(self):
        return "".join(self._pieces)


class _Attribute:
    __slots__ = ("name", "value")

    def __init__(self):
        self.name = _Parts()
        self.value = _Parts()


class _EOFType(str):
    """End-of-file sentinel.

    It subclasses ``str`` so that the state handlers can use the same membership
    tests for ordinary characters and for EOF without special-casing every one.
    The value is never a prefix of any character the tokenizer looks for.
    """

    __slots__ = ()


_EOF = _EOFType("\x00<EOF>")

_WHITESPACE = "\t\n\f "
_UPPER_ALPHA = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZ")
_LOWER_ALPHA = frozenset("abcdefghijklmnopqrstuvwxyz")
_ALPHA = _UPPER_ALPHA | _LOWER_ALPHA
_DIGITS = frozenset("0123456789")
_ALNUM = _ALPHA | _DIGITS
_HEX_DIGITS = frozenset("0123456789abcdefABCDEF")

# Lowercasing a whole run with ``str.lower`` would also change non-ASCII
# characters, and the state machine only folds ASCII upper-case letters. This
# translation table does exactly that, one code point at a time.
_ASCII_LOWER = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")

# ASCII controls other than ASCII whitespace and NULL, see "Preprocessing the
# input stream". DEL and the C1 controls are controls too.
_CONTROL_CODEPOINTS = frozenset(
    [code for code in range(0x20) if code not in (0x09, 0x0A, 0x0C, 0x0D, 0x00)]
    + list(range(0x7F, 0xA0))
)

# Characters that the input stream reports as errors: controls other than the
# allowed whitespace and NULL, surrogates, and noncharacters. A single regular
# expression finds them, so ordinary input costs no per-character Python loop.
_NONCHARACTER_RANGES = "\ufdd0-\ufdef\ufffe\uffff" + "".join(
    chr((plane << 16) + 0xFFFE) + chr((plane << 16) + 0xFFFF)
    for plane in range(1, 0x11)
)
_STREAM_ERROR_CLASS = "\x01-\x08\x0b\x0e-\x1f\x7f-\x9f\ud800-\udfff" + (
    _NONCHARACTER_RANGES
)
_STREAM_ERROR_PATTERN = re.compile("[" + _STREAM_ERROR_CLASS + "]")

# Fast path for ordinary tags: a precompiled regex matches a whole simple start
# or end tag in one step, so the tag name, attribute name and attribute value
# states only run for unusual markup (character references, NULLs, strange
# names, duplicate attributes, ...). The fast path only accepts input on which
# the state machine would produce exactly one token and no parse error.
_FAST_TAG_NAME = r"[A-Za-z][A-Za-z0-9:_-]*"
_FAST_ATTRIBUTE_NAME = r"[A-Za-z_:][A-Za-z0-9:_.-]*"
_FAST_DOUBLE_QUOTED_VALUE = rf'"[^"&\x00{_STREAM_ERROR_CLASS}]*"'
_FAST_SINGLE_QUOTED_VALUE = rf"'[^'&\x00{_STREAM_ERROR_CLASS}]*'"
_FAST_UNQUOTED_VALUE = rf"[^\t\n\f &>\x00\"'<=`{_STREAM_ERROR_CLASS}]+"
_FAST_ATTRIBUTE = (
    rf"[ \t\n\f]+{_FAST_ATTRIBUTE_NAME}"
    rf"(?:[ \t\n\f]*=[ \t\n\f]*(?:{_FAST_DOUBLE_QUOTED_VALUE}|"
    rf"{_FAST_SINGLE_QUOTED_VALUE}|{_FAST_UNQUOTED_VALUE}))?"
)
_FAST_START_TAG = re.compile(
    rf"<(?P<name>{_FAST_TAG_NAME})(?P<attrs>(?:{_FAST_ATTRIBUTE})*)"
    r"[ \t\n\f]*(?P<slash>/)?>"
)
_FAST_END_TAG = re.compile(rf"</(?P<name>{_FAST_TAG_NAME})[ \t\n\f]*>")
_FAST_ATTRIBUTE_PATTERN = re.compile(
    rf"[ \t\n\f]+(?P<name>{_FAST_ATTRIBUTE_NAME})"
    rf"(?:[ \t\n\f]*=[ \t\n\f]*(?P<value>{_FAST_DOUBLE_QUOTED_VALUE}|"
    rf"{_FAST_SINGLE_QUOTED_VALUE}|{_FAST_UNQUOTED_VALUE}))?"
)

# How much of the following input a refill takes, so that neither many small
# chunks nor one large one costs more than the characters in it.
_REFILL_SIZE = 1 << 16

# Numeric character references in the C1 range are remapped, see "Numeric
# character reference end state".
_C1_REPLACEMENTS = {
    0x80: 0x20AC,
    0x82: 0x201A,
    0x83: 0x0192,
    0x84: 0x201E,
    0x85: 0x2026,
    0x86: 0x2020,
    0x87: 0x2021,
    0x88: 0x02C6,
    0x89: 0x2030,
    0x8A: 0x0160,
    0x8B: 0x2039,
    0x8C: 0x0152,
    0x8E: 0x017D,
    0x91: 0x2018,
    0x92: 0x2019,
    0x93: 0x201C,
    0x94: 0x201D,
    0x95: 0x2022,
    0x96: 0x2013,
    0x97: 0x2014,
    0x98: 0x02DC,
    0x99: 0x2122,
    0x9A: 0x0161,
    0x9B: 0x203A,
    0x9C: 0x0153,
    0x9E: 0x017E,
    0x9F: 0x0178,
}

# Runs of ordinary characters for the states that would otherwise consume one
# character at a time. The match stops at the first character with special
# meaning in that state, so the state machine still handles every special case.
_RUN_PATTERNS = {
    State.DATA: re.compile(r"[&<\x00]"),
    State.RCDATA: re.compile(r"[&<\x00]"),
    State.RAWTEXT: re.compile(r"[<\x00]"),
    State.SCRIPT_DATA: re.compile(r"[<\x00]"),
    State.PLAINTEXT: re.compile(r"[\x00]"),
    State.CDATA_SECTION: re.compile(r"\]"),
    State.TAG_NAME: re.compile(r"[ \t\n\f/>\x00]"),
    State.ATTRIBUTE_NAME: re.compile(r"[ \t\n\f/=>\x00\"'<]"),
    State.ATTRIBUTE_VALUE_DOUBLE_QUOTED: re.compile(r'["&\x00]'),
    State.ATTRIBUTE_VALUE_SINGLE_QUOTED: re.compile(r"['&\x00]"),
    State.ATTRIBUTE_VALUE_UNQUOTED: re.compile(r"[\t\n\f &>\x00\"'<=`]"),
    State.RCDATA_END_TAG_NAME: re.compile(r"[^A-Za-z]"),
    State.RAWTEXT_END_TAG_NAME: re.compile(r"[^A-Za-z]"),
    State.SCRIPT_DATA_END_TAG_NAME: re.compile(r"[^A-Za-z]"),
    State.SCRIPT_DATA_ESCAPED: re.compile(r"[<\-\x00]"),
    State.SCRIPT_DATA_ESCAPED_END_TAG_NAME: re.compile(r"[^A-Za-z]"),
    State.SCRIPT_DATA_DOUBLE_ESCAPE_START: re.compile(r"[^A-Za-z]"),
    State.SCRIPT_DATA_DOUBLE_ESCAPED: re.compile(r"[<\-\x00]"),
    State.SCRIPT_DATA_DOUBLE_ESCAPE_END: re.compile(r"[^A-Za-z]"),
    State.BOGUS_COMMENT: re.compile(r"[>\x00]"),
    State.COMMENT: re.compile(r"[<\-\x00]"),
    State.DOCTYPE_NAME: re.compile(r"[ \t\n\f>\x00]"),
    State.DOCTYPE_PUBLIC_IDENTIFIER_DOUBLE_QUOTED: re.compile(r'["\x00>]'),
    State.DOCTYPE_PUBLIC_IDENTIFIER_SINGLE_QUOTED: re.compile(r"['\x00>]"),
    State.DOCTYPE_SYSTEM_IDENTIFIER_DOUBLE_QUOTED: re.compile(r'["\x00>]'),
    State.DOCTYPE_SYSTEM_IDENTIFIER_SINGLE_QUOTED: re.compile(r"['\x00>]"),
}

# Index the per-state tables by ``State.value``: an enum hash is a surprising
# share of the tokenizer's running time, and the values are dense integers.
_RUN_PATTERNS_BY_VALUE = [None] * (len(State) + 1)
for _state, _pattern in _RUN_PATTERNS.items():
    _RUN_PATTERNS_BY_VALUE[_state.value] = _pattern
del _state, _pattern

_ATTRIBUTE_RETURN_STATES = frozenset(
    {
        State.ATTRIBUTE_VALUE_DOUBLE_QUOTED,
        State.ATTRIBUTE_VALUE_SINGLE_QUOTED,
        State.ATTRIBUTE_VALUE_UNQUOTED,
    }
)


def _is_alpha(char):
    return char in _ALPHA


def _is_upper_alpha(char):
    return char in _UPPER_ALPHA


def _is_lower_alpha(char):
    return char in _LOWER_ALPHA


def _is_digit(char):
    return char in _DIGITS


def _is_alnum(char):
    return char in _ALNUM


def _is_hex_digit(char):
    return char in _HEX_DIGITS


def _is_noncharacter(code):
    return 0xFDD0 <= code <= 0xFDEF or (code & 0xFFFF) in (0xFFFE, 0xFFFF)


def _is_control(code):
    return code in _CONTROL_CODEPOINTS


class Tokenizer:
    """Tokenize an HTML string.

    ``Tokenizer(text)`` is iterable and yields :class:`StartTag`, :class:`EndTag`,
    :class:`Character`, :class:`Comment` and :class:`Doctype` tokens. Parsing can
    be paused between tokens: the state machine only reads more input when the
    next token is requested, so ``state``, ``last_start_tag`` and ``allow_cdata``
    may be changed before asking for the next token.
    """

    __slots__ = (
        "_base",
        "_char_ref_buffer",
        "_char_ref_code",
        "_current",
        "_doctype_name",
        "_doctype_public_id",
        "_doctype_system_id",
        "_done",
        "_final",
        "_input",
        "_more",
        "_out",
        "_pos",
        "_reconsume",
        "_skip_lf",
        "_starved",
        "_state",
        "_stream_error_positions",
        "_stream_errors",
        "_text",
        "allow_cdata",
        "attr",
        "attr_checked",
        "comment_data",
        "doctype",
        "has_cdata_marker",
        "last_start_tag",
        "on_error",
        "return_state",
        "tag_attrs",
        "tag_is_end",
        "tag_name",
        "tag_seen",
        "tag_self_closing",
        "temp_buffer",
    )

    def __init__(self, text, on_error=None):
        if not isinstance(text, str):
            raise TypeError("text must be a string")
        self._input, self._stream_errors = _preprocess(text)
        self._stream_error_positions = sorted(self._stream_errors)
        self._pos = 0
        # Input over several chunks (see "Input in chunks" below). Unless
        # ``_final``, the end of the input is not the end of the file: the
        # tokenizer stops there and can be given more. ``_more`` holds what
        # follows ``_input``, as ``[text, start]`` pairs, ``_base`` counts the
        # characters dropped from the front of ``_input`` and ``_starved`` is
        # set while the iteration stopped for lack of input.
        self._final = True
        self._more = deque()
        self._base = 0
        self._starved = False
        self._skip_lf = False
        self._current = _EOF
        self._reconsume = False
        self._out = deque()
        self._text = _Parts()
        self._done = False
        self.on_error = on_error

        self._state = State.DATA.value
        self.last_start_tag = None
        self.allow_cdata = False
        # Whether the input contains a CDATA section start marker at all. The
        # tree builder can skip maintaining ``allow_cdata`` when it cannot
        # matter.
        self.has_cdata_marker = "<![CDATA[" in self._input

        self._char_ref_buffer = ""
        self._char_ref_code = 0
        self.return_state = State.DATA
        self.temp_buffer = _Parts()

        self.tag_name = _Parts()
        self.tag_attrs = []
        self.tag_seen = set()
        self.tag_self_closing = False
        self.tag_is_end = False
        self.attr = None
        self.attr_checked = False

        self.comment_data = _Parts()
        self.doctype = None
        self._doctype_name = None
        self._doctype_public_id = None
        self._doctype_system_id = None

    @property
    def state(self):
        """The current tokenizer state.

        Between tokens, only the states that start a content mode may be entered:
        :attr:`State.DATA`, :attr:`State.RCDATA`, :attr:`State.RAWTEXT`,
        :attr:`State.SCRIPT_DATA`, :attr:`State.PLAINTEXT` and
        :attr:`State.CDATA_SECTION`. The other states are internal and need a
        token in progress, so setting one raises :class:`ValueError`.
        """
        return _STATE_BY_VALUE[self._state]

    @state.setter
    def state(self, value):
        if not isinstance(value, State) or value not in _ENTRY_STATES:
            raise ValueError(
                f"cannot enter the tokenizer in state {value!r}; use DATA, "
                "RCDATA, RAWTEXT, SCRIPT_DATA, PLAINTEXT or CDATA_SECTION"
            )
        self._state = value.value

    # Input in chunks, for dom.Parser. A tokenizer made by ``_open`` suspends
    # where its input ends: iteration stops, all state stays, and the next
    # iteration goes on once ``_append`` has added input.

    @classmethod
    def _open(cls, on_error=None):
        """A tokenizer with no input yet, whose input is not known to end."""
        tokenizer = cls("", on_error)
        tokenizer._final = False
        # A CDATA start marker may still arrive.
        tokenizer.has_cdata_marker = True
        return tokenizer

    def _append(self, text):
        """Add ``text`` after all the input there is."""
        if not text:
            return
        if self._skip_lf and text[0] == "\n":
            text = text[1:]
        self._skip_lf = text.endswith("\r")
        if "\r" in text:
            text = text.replace("\r\n", "\n").replace("\r", "\n")
        if text:
            self._more.append([text, 0])
            self._resume()

    def _finish(self):
        """The input ends where it ends now."""
        self._final = True
        self._resume()

    def _resume(self):
        if self._starved:
            self._starved = False
            self._done = False

    def _starve(self):
        self._starved = True
        self._done = True

    def _refill(self):
        """Move some of the following input into ``_input``; False if none."""
        more = self._more
        if not more:
            return False
        pieces = []
        length = 0
        while more and length < _REFILL_SIZE:
            entry = more[0]
            text, start = entry
            end = start + _REFILL_SIZE - length
            if end >= len(text):
                pieces.append(text[start:] if start else text)
                length += len(text) - start
                more.popleft()
            else:
                pieces.append(text[start:end])
                length = _REFILL_SIZE
                entry[1] = end
        kept = self._input[self._pos :]
        if self.on_error is not None:
            self._move_stream_errors(kept, pieces)
        self._base += self._pos
        self._input = kept + "".join(pieces)
        self._pos = 0
        return True

    def _move_stream_errors(self, kept, pieces):
        """Keep the input stream errors at their positions across a refill."""
        errors = {
            index - self._pos: code
            for index, code in self._stream_errors.items()
            if index >= self._pos
        }
        offset = len(kept)
        for piece in pieces:
            for index, code in _preprocess(piece)[1].items():
                errors[offset + index] = code
            offset += len(piece)
        self._stream_errors = errors
        self._stream_error_positions = sorted(errors)

    def _exhausted(self):
        """Whether every character there is has been read."""
        return self._pos >= len(self._input) and not self._more

    def _push_insertion_point(self):
        """Set the insertion point before the next input character.

        Until :meth:`_pop_insertion_point`, the input is only what is appended
        from now on. Returns what to give that method.
        """
        saved = (
            self._input,
            self._pos,
            self._more,
            self._final,
            self._base,
            self._skip_lf,
        )
        self._input = ""
        self._pos = 0
        self._more = deque()
        self._final = False
        self._base = 0
        self._skip_lf = False
        self._resume()
        return saved

    def _pop_insertion_point(self, saved):
        """Put the input from before the insertion point back after what is left."""
        left = self._input[self._pos :] + "".join(
            text[start:] for text, start in self._more
        )
        inserted_lf = self._skip_lf
        (
            text,
            pos,
            self._more,
            self._final,
            self._base,
            self._skip_lf,
        ) = saved
        if inserted_lf:
            # A CR that ended the written text takes a following LF with it,
            # even one that has not arrived yet.
            if pos < len(text):
                pos += text[pos] == "\n"
            elif self._more:
                entry = self._more[0]
                entry[1] += entry[0].startswith("\n", entry[1])
            else:
                self._skip_lf = True
        if not left:
            self._input = text
            self._pos = pos
        else:
            # Do not copy the rest of the document: it goes behind what is left.
            if pos < len(text):
                self._more.appendleft([text, pos])
            self._input = left
            self._pos = 0
        self._resume()

    def _need_more(self, length, is_prefix):
        """Whether to wait before looking ``length`` characters ahead.

        The current character is the last one read. It waits only while what
        there is still is a proper prefix that ``is_prefix`` accepts, and then
        the current character is read again.
        """
        start = self._pos - 1
        if len(self._input) - start >= length:
            return False
        if self._final and not self._more:
            return False
        if not is_prefix(self._input[start:]):
            return False
        self._pos = start
        self._reconsume = False
        if not self._refill():
            self._starve()
        return True

    # Iteration

    def __iter__(self):
        while True:
            while self._out:
                yield self._out.popleft()
            if self._done:
                if self._text:
                    text = self._text.value()
                    self._text.clear()
                    yield Character(text)
                return
            self._step()

    def _step(self):
        handlers = _STATE_HANDLERS_BY_VALUE
        if self._reconsume:
            self._reconsume = False
            handlers[self._state](self, self._current)
            return

        state_value = self._state
        pattern = _RUN_PATTERNS_BY_VALUE[state_value]
        if pattern is not None:
            match = pattern.search(self._input, self._pos)
            end = match.start() if match is not None else len(self._input)
            if end > self._pos:
                self._report_stream_errors(self._pos, end)
                run = self._input[self._pos : end]
                _RUN_APPENDERS_BY_VALUE[state_value](self, run)
                self._pos = end
                return

        if self._pos >= len(self._input):
            if self._more:
                self._refill()
                return
            if not self._final:
                self._starve()
                return
            self._current = _EOF
            handlers[state_value](self, _EOF)
            return

        char = self._input[self._pos]
        if self._stream_errors:
            self._report_stream_error(self._pos)
        self._current = char
        self._pos += 1
        handlers[state_value](self, char)

    # Output helpers

    def _error(self, code):
        if self.on_error is not None:
            self.on_error(code)

    def _chars(self, text):
        self._text.append(text)

    def _emit(self, token):
        if self._text:
            text = self._text.value()
            self._text.clear()
            self._out.append(Character(text))
        self._out.append(token)

    def _emit_eof(self):
        self._done = True

    def _reconsume_in(self, state):
        self._state = state.value
        self._reconsume = True

    def _report_stream_error(self, index):
        code = self._stream_errors.get(index)
        if code is not None:
            self._error(code)

    def _report_stream_errors(self, start, end):
        if not self._stream_errors:
            return
        positions = self._stream_error_positions
        index = bisect_left(positions, start)
        while index < len(positions) and positions[index] < end:
            self._error(self._stream_errors[positions[index]])
            index += 1

    # Tags and attributes

    def _new_tag(self, is_end):
        self.tag_is_end = is_end
        self.tag_name = _Parts()
        self.tag_attrs = []
        self.tag_seen = set()
        self.tag_self_closing = False
        self.attr = None
        self.attr_checked = False

    def _new_attribute(self):
        self.attr = _Attribute()
        self.attr_checked = False
        self.tag_attrs.append(self.attr)

    def _append_attribute_value(self, text):
        if self.attr is not None:
            self.attr.value.append(text)

    def _append_text(self, text):
        self._chars(text)

    def _append_comment(self, text):
        self.comment_data.append(text)

    def _append_tag_name(self, text):
        self.tag_name.append(text.translate(_ASCII_LOWER))

    def _append_attribute_name(self, text):
        self.attr.name.append(text.translate(_ASCII_LOWER))

    def _append_end_tag_name(self, text):
        self.tag_name.append(text.translate(_ASCII_LOWER))
        self.temp_buffer.append(text)

    def _append_doctype_name(self, text):
        self._doctype_name.append(text.translate(_ASCII_LOWER))

    def _append_doctype_public_id(self, text):
        self._doctype_public_id.append(text)

    def _append_doctype_system_id(self, text):
        self._doctype_system_id.append(text)

    def _append_double_escape_name(self, text):
        self.temp_buffer.append(text.translate(_ASCII_LOWER))
        self._chars(text)

    def _check_attribute(self):
        if self.attr is None or self.attr_checked:
            return
        self.attr_checked = True
        name = self.attr.name.value()
        if name in self.tag_seen:
            self._error("duplicate-attribute")
            self.tag_attrs.remove(self.attr)
        else:
            self.tag_seen.add(name)

    def _appropriate_end_tag(self):
        return (
            self.last_start_tag is not None
            and self.tag_name.value() == self.last_start_tag
        )

    def _emit_tag(self):
        self._check_attribute()
        attributes = {}
        for attribute in self.tag_attrs:
            attributes[attribute.name.value()] = attribute.value.value()
        name = self.tag_name.value()
        if self.tag_is_end:
            if self.tag_attrs:
                self._error("end-tag-with-attributes")
            if self.tag_self_closing:
                self._error("end-tag-with-trailing-solidus")
            self._emit(EndTag(name))
        else:
            self._emit(StartTag(name, attributes, self.tag_self_closing))
            self.last_start_tag = name

    # Comments and DOCTYPEs

    def _new_comment(self, data=""):
        self.comment_data = _Parts(data)

    def _emit_comment(self):
        self._emit(Comment(self.comment_data.value()))

    def _new_doctype(self, name=None):
        self.doctype = Doctype(name, None, None, False)
        self._doctype_name = _Parts(name) if name is not None else None
        self._doctype_public_id = None
        self._doctype_system_id = None

    def _emit_doctype(self):
        if self._doctype_name is not None:
            self.doctype.name = self._doctype_name.value()
        if self._doctype_public_id is not None:
            self.doctype.public_id = self._doctype_public_id.value()
        if self._doctype_system_id is not None:
            self.doctype.system_id = self._doctype_system_id.value()
        self._emit(self.doctype)
        self.doctype = None

    # Character references

    def _start_character_reference(self, return_state):
        self.return_state = return_state
        self._char_ref_buffer = "&"
        self._state = State.CHARACTER_REFERENCE.value

    def _in_attribute(self):
        return self.return_state in _ATTRIBUTE_RETURN_STATES

    def _flush_character_reference(self):
        text = self._char_ref_buffer
        self._char_ref_buffer = ""
        if not text:
            return
        if self._in_attribute():
            self._append_attribute_value(text)
        else:
            self._chars(text)

    # 13.2.5.1 Data state

    def _try_fast_start_tag(self):
        """Emit a whole simple start tag in one step, or return ``False``."""
        match = _FAST_START_TAG.match(self._input, self._pos - 1)
        if match is None:
            return False
        attributes = {}
        for attribute_match in _FAST_ATTRIBUTE_PATTERN.finditer(match.group("attrs")):
            name = attribute_match.group("name").lower()
            if name in attributes:
                # Fall back so the state machine reports duplicate-attribute
                # and keeps the first value, exactly as it does.
                return False
            value = attribute_match.group("value")
            if value is None:
                value = ""
            elif value[0] in "\"'":
                value = value[1:-1]
            attributes[name] = value
        name = match.group("name").lower()
        self._pos = match.end()
        self._emit(StartTag(name, attributes, match.group("slash") is not None))
        self.last_start_tag = name
        return True

    def _try_fast_end_tag(self):
        """Emit a whole simple end tag in one step, or return ``False``."""
        match = _FAST_END_TAG.match(self._input, self._pos - 1)
        if match is None:
            return False
        self._pos = match.end()
        self._emit(EndTag(match.group("name").lower()))
        return True

    def _data_state(self, char):
        if char is _EOF:
            self._emit_eof()
        elif char == "&":
            self._start_character_reference(State.DATA)
        elif char == "<":
            if self._input.startswith("/", self._pos):
                if not self._try_fast_end_tag():
                    self._state = State.TAG_OPEN.value
            elif not self._try_fast_start_tag():
                self._state = State.TAG_OPEN.value
        elif char == "\x00":
            self._error("unexpected-null-character")
            self._chars("\x00")
        else:
            self._chars(char)

    # 13.2.5.2 RCDATA state

    def _rcdata_state(self, char):
        if char is _EOF:
            self._emit_eof()
        elif char == "&":
            self._start_character_reference(State.RCDATA)
        elif char == "<":
            self._state = State.RCDATA_LESS_THAN_SIGN.value
        elif char == "\x00":
            self._error("unexpected-null-character")
            self._chars("\ufffd")
        else:
            self._chars(char)

    # 13.2.5.3 RAWTEXT state

    def _rawtext_state(self, char):
        if char is _EOF:
            self._emit_eof()
        elif char == "<":
            self._state = State.RAWTEXT_LESS_THAN_SIGN.value
        elif char == "\x00":
            self._error("unexpected-null-character")
            self._chars("\ufffd")
        else:
            self._chars(char)

    # 13.2.5.4 Script data state

    def _script_data_state(self, char):
        if char is _EOF:
            self._emit_eof()
        elif char == "<":
            self._state = State.SCRIPT_DATA_LESS_THAN_SIGN.value
        elif char == "\x00":
            self._error("unexpected-null-character")
            self._chars("\ufffd")
        else:
            self._chars(char)

    # 13.2.5.5 PLAINTEXT state

    def _plaintext_state(self, char):
        if char is _EOF:
            self._emit_eof()
        elif char == "\x00":
            self._error("unexpected-null-character")
            self._chars("\ufffd")
        else:
            self._chars(char)

    # 13.2.5.6 Tag open state

    def _tag_open_state(self, char):
        if char is _EOF:
            self._error("eof-before-tag-name")
            self._chars("<")
            self._emit_eof()
        elif char == "!":
            self._state = State.MARKUP_DECLARATION_OPEN.value
        elif char == "/":
            self._state = State.END_TAG_OPEN.value
        elif _is_alpha(char):
            self._new_tag(False)
            self._reconsume_in(State.TAG_NAME)
        elif char == "?":
            # The tokenizer suite and browsers still treat "<?...>" as a bogus
            # comment; the live standard has since added processing-instruction
            # states. See docs/modules/dom.md.
            self._error("unexpected-question-mark-instead-of-tag-name")
            self._new_comment()
            self._reconsume_in(State.BOGUS_COMMENT)
        else:
            self._error("invalid-first-character-of-tag-name")
            self._chars("<")
            self._reconsume_in(State.DATA)

    # 13.2.5.7 End tag open state

    def _end_tag_open_state(self, char):
        if char is _EOF:
            self._error("eof-before-tag-name")
            self._chars("</")
            self._emit_eof()
        elif _is_alpha(char):
            self._new_tag(True)
            self._reconsume_in(State.TAG_NAME)
        elif char == ">":
            self._error("missing-end-tag-name")
            self._state = State.DATA.value
        else:
            self._error("invalid-first-character-of-tag-name")
            self._new_comment()
            self._reconsume_in(State.BOGUS_COMMENT)

    # 13.2.5.8 Tag name state

    def _tag_name_state(self, char):
        if char in _WHITESPACE:
            self._state = State.BEFORE_ATTRIBUTE_NAME.value
        elif char == "/":
            self._state = State.SELF_CLOSING_START_TAG.value
        elif char == ">":
            self._state = State.DATA.value
            self._emit_tag()
        elif char is _EOF:
            self._error("eof-in-tag")
            self._emit_eof()
        elif _is_upper_alpha(char):
            self.tag_name.append(char.lower())
        elif char == "\x00":
            self._error("unexpected-null-character")
            self.tag_name.append("\ufffd")
        else:
            self.tag_name.append(char)

    # 13.2.5.9 RCDATA less-than sign state

    def _rcdata_less_than_sign_state(self, char):
        if char == "/":
            self.temp_buffer.clear()
            self._state = State.RCDATA_END_TAG_OPEN.value
        else:
            self._chars("<")
            self._reconsume_in(State.RCDATA)

    # 13.2.5.10 RCDATA end tag open state

    def _rcdata_end_tag_open_state(self, char):
        if _is_alpha(char):
            self._new_tag(True)
            self._reconsume_in(State.RCDATA_END_TAG_NAME)
        else:
            self._chars("</")
            self._reconsume_in(State.RCDATA)

    # 13.2.5.11 RCDATA end tag name state

    def _rcdata_end_tag_name_state(self, char):
        self._end_tag_name_state(char, State.RCDATA)

    # 13.2.5.12 RAWTEXT less-than sign state

    def _rawtext_less_than_sign_state(self, char):
        if char == "/":
            self.temp_buffer.clear()
            self._state = State.RAWTEXT_END_TAG_OPEN.value
        else:
            self._chars("<")
            self._reconsume_in(State.RAWTEXT)

    # 13.2.5.13 RAWTEXT end tag open state

    def _rawtext_end_tag_open_state(self, char):
        if _is_alpha(char):
            self._new_tag(True)
            self._reconsume_in(State.RAWTEXT_END_TAG_NAME)
        else:
            self._chars("</")
            self._reconsume_in(State.RAWTEXT)

    # 13.2.5.14 RAWTEXT end tag name state

    def _rawtext_end_tag_name_state(self, char):
        self._end_tag_name_state(char, State.RAWTEXT)

    # 13.2.5.15 Script data less-than sign state

    def _script_data_less_than_sign_state(self, char):
        if char == "/":
            self.temp_buffer.clear()
            self._state = State.SCRIPT_DATA_END_TAG_OPEN.value
        elif char == "!":
            self._state = State.SCRIPT_DATA_ESCAPE_START.value
            self._chars("<!")
        else:
            self._chars("<")
            self._reconsume_in(State.SCRIPT_DATA)

    # 13.2.5.16 Script data end tag open state

    def _script_data_end_tag_open_state(self, char):
        if _is_alpha(char):
            self._new_tag(True)
            self._reconsume_in(State.SCRIPT_DATA_END_TAG_NAME)
        else:
            self._chars("</")
            self._reconsume_in(State.SCRIPT_DATA)

    # 13.2.5.17 Script data end tag name state

    def _script_data_end_tag_name_state(self, char):
        self._end_tag_name_state(char, State.SCRIPT_DATA)

    # 13.2.5.18 Script data escape start state

    def _script_data_escape_start_state(self, char):
        if char == "-":
            self._state = State.SCRIPT_DATA_ESCAPE_START_DASH.value
            self._chars("-")
        else:
            self._reconsume_in(State.SCRIPT_DATA)

    # 13.2.5.19 Script data escape start dash state

    def _script_data_escape_start_dash_state(self, char):
        if char == "-":
            self._state = State.SCRIPT_DATA_ESCAPED_DASH_DASH.value
            self._chars("-")
        else:
            self._reconsume_in(State.SCRIPT_DATA)

    # 13.2.5.20 Script data escaped state

    def _script_data_escaped_state(self, char):
        if char == "-":
            self._state = State.SCRIPT_DATA_ESCAPED_DASH.value
            self._chars("-")
        elif char == "<":
            self._state = State.SCRIPT_DATA_ESCAPED_LESS_THAN_SIGN.value
        elif char == "\x00":
            self._error("unexpected-null-character")
            self._chars("\ufffd")
        elif char is _EOF:
            self._error("eof-in-script-html-comment-like-text")
            self._emit_eof()
        else:
            self._chars(char)

    # 13.2.5.21 Script data escaped dash state

    def _script_data_escaped_dash_state(self, char):
        if char == "-":
            self._state = State.SCRIPT_DATA_ESCAPED_DASH_DASH.value
            self._chars("-")
        elif char == "<":
            self._state = State.SCRIPT_DATA_ESCAPED_LESS_THAN_SIGN.value
        elif char == "\x00":
            self._error("unexpected-null-character")
            self._state = State.SCRIPT_DATA_ESCAPED.value
            self._chars("\ufffd")
        elif char is _EOF:
            self._error("eof-in-script-html-comment-like-text")
            self._emit_eof()
        else:
            self._state = State.SCRIPT_DATA_ESCAPED.value
            self._chars(char)

    # 13.2.5.22 Script data escaped dash dash state

    def _script_data_escaped_dash_dash_state(self, char):
        if char == "-":
            self._chars("-")
        elif char == "<":
            self._state = State.SCRIPT_DATA_ESCAPED_LESS_THAN_SIGN.value
        elif char == ">":
            self._state = State.SCRIPT_DATA.value
            self._chars(">")
        elif char == "\x00":
            self._error("unexpected-null-character")
            self._state = State.SCRIPT_DATA_ESCAPED.value
            self._chars("\ufffd")
        elif char is _EOF:
            self._error("eof-in-script-html-comment-like-text")
            self._emit_eof()
        else:
            self._state = State.SCRIPT_DATA_ESCAPED.value
            self._chars(char)

    # 13.2.5.23 Script data escaped less-than sign state

    def _script_data_escaped_less_than_sign_state(self, char):
        if char == "/":
            self.temp_buffer.clear()
            self._state = State.SCRIPT_DATA_ESCAPED_END_TAG_OPEN.value
        elif _is_alpha(char):
            self.temp_buffer.clear()
            self._chars("<")
            self._reconsume_in(State.SCRIPT_DATA_DOUBLE_ESCAPE_START)
        else:
            self._chars("<")
            self._reconsume_in(State.SCRIPT_DATA_ESCAPED)

    # 13.2.5.24 Script data escaped end tag open state

    def _script_data_escaped_end_tag_open_state(self, char):
        if _is_alpha(char):
            self._new_tag(True)
            self._reconsume_in(State.SCRIPT_DATA_ESCAPED_END_TAG_NAME)
        else:
            self._chars("</")
            self._reconsume_in(State.SCRIPT_DATA_ESCAPED)

    # 13.2.5.25 Script data escaped end tag name state

    def _script_data_escaped_end_tag_name_state(self, char):
        self._end_tag_name_state(char, State.SCRIPT_DATA_ESCAPED)

    # 13.2.5.26 Script data double escape start state

    def _script_data_double_escape_start_state(self, char):
        if char in _WHITESPACE or char in "/>":
            if self.temp_buffer.value() == "script":
                self._state = State.SCRIPT_DATA_DOUBLE_ESCAPED.value
            else:
                self._state = State.SCRIPT_DATA_ESCAPED.value
            self._chars(char)
        elif _is_upper_alpha(char):
            self.temp_buffer.append(char.lower())
            self._chars(char)
        elif _is_lower_alpha(char):
            self.temp_buffer.append(char)
            self._chars(char)
        else:
            self._reconsume_in(State.SCRIPT_DATA_ESCAPED)

    # 13.2.5.27 Script data double escaped state

    def _script_data_double_escaped_state(self, char):
        if char == "-":
            self._state = State.SCRIPT_DATA_DOUBLE_ESCAPED_DASH.value
            self._chars("-")
        elif char == "<":
            self._state = State.SCRIPT_DATA_DOUBLE_ESCAPED_LESS_THAN_SIGN.value
            self._chars("<")
        elif char == "\x00":
            self._error("unexpected-null-character")
            self._chars("\ufffd")
        elif char is _EOF:
            self._error("eof-in-script-html-comment-like-text")
            self._emit_eof()
        else:
            self._chars(char)

    # 13.2.5.28 Script data double escaped dash state

    def _script_data_double_escaped_dash_state(self, char):
        if char == "-":
            self._state = State.SCRIPT_DATA_DOUBLE_ESCAPED_DASH_DASH.value
            self._chars("-")
        elif char == "<":
            self._state = State.SCRIPT_DATA_DOUBLE_ESCAPED_LESS_THAN_SIGN.value
            self._chars("<")
        elif char == "\x00":
            self._error("unexpected-null-character")
            self._state = State.SCRIPT_DATA_DOUBLE_ESCAPED.value
            self._chars("\ufffd")
        elif char is _EOF:
            self._error("eof-in-script-html-comment-like-text")
            self._emit_eof()
        else:
            self._state = State.SCRIPT_DATA_DOUBLE_ESCAPED.value
            self._chars(char)

    # 13.2.5.29 Script data double escaped dash dash state

    def _script_data_double_escaped_dash_dash_state(self, char):
        if char == "-":
            self._chars("-")
        elif char == "<":
            self._state = State.SCRIPT_DATA_DOUBLE_ESCAPED_LESS_THAN_SIGN.value
            self._chars("<")
        elif char == ">":
            self._state = State.SCRIPT_DATA.value
            self._chars(">")
        elif char == "\x00":
            self._error("unexpected-null-character")
            self._state = State.SCRIPT_DATA_DOUBLE_ESCAPED.value
            self._chars("\ufffd")
        elif char is _EOF:
            self._error("eof-in-script-html-comment-like-text")
            self._emit_eof()
        else:
            self._state = State.SCRIPT_DATA_DOUBLE_ESCAPED.value
            self._chars(char)

    # 13.2.5.30 Script data double escaped less-than sign state

    def _script_data_double_escaped_less_than_sign_state(self, char):
        if char == "/":
            self.temp_buffer.clear()
            self._state = State.SCRIPT_DATA_DOUBLE_ESCAPE_END.value
            self._chars("/")
        else:
            self._reconsume_in(State.SCRIPT_DATA_DOUBLE_ESCAPED)

    # 13.2.5.31 Script data double escape end state

    def _script_data_double_escape_end_state(self, char):
        if char in _WHITESPACE or char in "/>":
            if self.temp_buffer.value() == "script":
                self._state = State.SCRIPT_DATA_ESCAPED.value
            else:
                self._state = State.SCRIPT_DATA_DOUBLE_ESCAPED.value
            self._chars(char)
        elif _is_upper_alpha(char):
            self.temp_buffer.append(char.lower())
            self._chars(char)
        elif _is_lower_alpha(char):
            self.temp_buffer.append(char)
            self._chars(char)
        else:
            self._reconsume_in(State.SCRIPT_DATA_DOUBLE_ESCAPED)

    # 13.2.5.32 Before attribute name state

    def _before_attribute_name_state(self, char):
        if char in _WHITESPACE:
            return
        if char in "/>" or char is _EOF:
            self._reconsume_in(State.AFTER_ATTRIBUTE_NAME)
        elif char == "=":
            self._error("unexpected-equals-sign-before-attribute-name")
            self._new_attribute()
            self.attr.name = _Parts("=")
            self._state = State.ATTRIBUTE_NAME.value
        else:
            self._new_attribute()
            self._reconsume_in(State.ATTRIBUTE_NAME)

    # 13.2.5.33 Attribute name state

    def _attribute_name_state(self, char):
        if char in _WHITESPACE or char in "/>" or char is _EOF:
            self._check_attribute()
            self._reconsume_in(State.AFTER_ATTRIBUTE_NAME)
        elif char == "=":
            self._check_attribute()
            self._state = State.BEFORE_ATTRIBUTE_VALUE.value
        elif _is_upper_alpha(char):
            self.attr.name.append(char.lower())
        elif char == "\x00":
            self._error("unexpected-null-character")
            self.attr.name.append("\ufffd")
        elif char in "\"'<":
            self._error("unexpected-character-in-attribute-name")
            self.attr.name.append(char)
        else:
            self.attr.name.append(char)

    # 13.2.5.34 After attribute name state

    def _after_attribute_name_state(self, char):
        if char in _WHITESPACE:
            return
        if char == "/":
            self._state = State.SELF_CLOSING_START_TAG.value
        elif char == "=":
            self._state = State.BEFORE_ATTRIBUTE_VALUE.value
        elif char == ">":
            self._state = State.DATA.value
            self._emit_tag()
        elif char is _EOF:
            self._error("eof-in-tag")
            self._emit_eof()
        else:
            self._new_attribute()
            self._reconsume_in(State.ATTRIBUTE_NAME)

    # 13.2.5.35 Before attribute value state

    def _before_attribute_value_state(self, char):
        if char in _WHITESPACE:
            return
        if char == '"':
            self._state = State.ATTRIBUTE_VALUE_DOUBLE_QUOTED.value
        elif char == "'":
            self._state = State.ATTRIBUTE_VALUE_SINGLE_QUOTED.value
        elif char == ">":
            self._error("missing-attribute-value")
            self._state = State.DATA.value
            self._emit_tag()
        else:
            self._reconsume_in(State.ATTRIBUTE_VALUE_UNQUOTED)

    # 13.2.5.36 Attribute value (double-quoted) state

    def _attribute_value_double_quoted_state(self, char):
        if char == '"':
            self._state = State.AFTER_ATTRIBUTE_VALUE_QUOTED.value
        elif char == "&":
            self._start_character_reference(State.ATTRIBUTE_VALUE_DOUBLE_QUOTED)
        elif char == "\x00":
            self._error("unexpected-null-character")
            self._append_attribute_value("\ufffd")
        elif char is _EOF:
            self._error("eof-in-tag")
            self._emit_eof()
        else:
            self._append_attribute_value(char)

    # 13.2.5.37 Attribute value (single-quoted) state

    def _attribute_value_single_quoted_state(self, char):
        if char == "'":
            self._state = State.AFTER_ATTRIBUTE_VALUE_QUOTED.value
        elif char == "&":
            self._start_character_reference(State.ATTRIBUTE_VALUE_SINGLE_QUOTED)
        elif char == "\x00":
            self._error("unexpected-null-character")
            self._append_attribute_value("\ufffd")
        elif char is _EOF:
            self._error("eof-in-tag")
            self._emit_eof()
        else:
            self._append_attribute_value(char)

    # 13.2.5.38 Attribute value (unquoted) state

    def _attribute_value_unquoted_state(self, char):
        if char in _WHITESPACE:
            self._state = State.BEFORE_ATTRIBUTE_NAME.value
        elif char == "&":
            self._start_character_reference(State.ATTRIBUTE_VALUE_UNQUOTED)
        elif char == ">":
            self._state = State.DATA.value
            self._emit_tag()
        elif char == "\x00":
            self._error("unexpected-null-character")
            self._append_attribute_value("\ufffd")
        elif char in "\"'<=`":
            self._error("unexpected-character-in-unquoted-attribute-value")
            self._append_attribute_value(char)
        elif char is _EOF:
            self._error("eof-in-tag")
            self._emit_eof()
        else:
            self._append_attribute_value(char)

    # 13.2.5.39 After attribute value (quoted) state

    def _after_attribute_value_quoted_state(self, char):
        if char in _WHITESPACE:
            self._state = State.BEFORE_ATTRIBUTE_NAME.value
        elif char == "/":
            self._state = State.SELF_CLOSING_START_TAG.value
        elif char == ">":
            self._state = State.DATA.value
            self._emit_tag()
        elif char is _EOF:
            self._error("eof-in-tag")
            self._emit_eof()
        else:
            self._error("missing-whitespace-between-attributes")
            self._reconsume_in(State.BEFORE_ATTRIBUTE_NAME)

    # 13.2.5.40 Self-closing start tag state

    def _self_closing_start_tag_state(self, char):
        if char == ">":
            self.tag_self_closing = True
            self._state = State.DATA.value
            self._emit_tag()
        elif char is _EOF:
            self._error("eof-in-tag")
            self._emit_eof()
        else:
            self._error("unexpected-solidus-in-tag")
            self._reconsume_in(State.BEFORE_ATTRIBUTE_NAME)

    # 13.2.5.41 Bogus comment state

    def _bogus_comment_state(self, char):
        if char == ">":
            self._state = State.DATA.value
            self._emit_comment()
        elif char is _EOF:
            self._emit_comment()
            self._emit_eof()
        elif char == "\x00":
            self._error("unexpected-null-character")
            self.comment_data.append("\ufffd")
        else:
            self.comment_data.append(char)

    # 13.2.5.42 Markup declaration open state

    def _markup_declaration_open_state(self, char):
        if (not self._final or self._more) and self._need_more(
            7, _is_declaration_prefix
        ):
            return
        text = self._input
        start = self._pos - 1
        if text.startswith("--", start):
            self._pos = start + 2
            self._new_comment()
            self._state = State.COMMENT_START.value
        elif text[start : start + 7].lower() == "doctype":
            self._pos = start + 7
            self._state = State.DOCTYPE.value
        elif text.startswith("[CDATA[", start):
            self._pos = start + 7
            if self.allow_cdata:
                self._state = State.CDATA_SECTION.value
            else:
                self._error("cdata-in-html-content")
                self._new_comment("[CDATA[")
                self._state = State.BOGUS_COMMENT.value
        else:
            self._error("incorrectly-opened-comment")
            self._new_comment()
            self._reconsume_in(State.BOGUS_COMMENT)

    # 13.2.5.43 Comment start state

    def _comment_start_state(self, char):
        if char == "-":
            self._state = State.COMMENT_START_DASH.value
        elif char == ">":
            self._error("abrupt-closing-of-empty-comment")
            self._state = State.DATA.value
            self._emit_comment()
        else:
            self._reconsume_in(State.COMMENT)

    # 13.2.5.44 Comment start dash state

    def _comment_start_dash_state(self, char):
        if char == "-":
            self._state = State.COMMENT_END.value
        elif char == ">":
            self._error("abrupt-closing-of-empty-comment")
            self._state = State.DATA.value
            self._emit_comment()
        elif char is _EOF:
            self._error("eof-in-comment")
            self._emit_comment()
            self._emit_eof()
        else:
            self.comment_data.append("-")
            self._reconsume_in(State.COMMENT)

    # 13.2.5.45 Comment state

    def _comment_state(self, char):
        if char == "<":
            self.comment_data.append("<")
            self._state = State.COMMENT_LESS_THAN_SIGN.value
        elif char == "-":
            self._state = State.COMMENT_END_DASH.value
        elif char == "\x00":
            self._error("unexpected-null-character")
            self.comment_data.append("\ufffd")
        elif char is _EOF:
            self._error("eof-in-comment")
            self._emit_comment()
            self._emit_eof()
        else:
            self.comment_data.append(char)

    # 13.2.5.46 Comment less-than sign state

    def _comment_less_than_sign_state(self, char):
        if char == "!":
            self.comment_data.append("!")
            self._state = State.COMMENT_LESS_THAN_SIGN_BANG.value
        elif char == "<":
            self.comment_data.append("<")
        else:
            self._reconsume_in(State.COMMENT)

    # 13.2.5.47 Comment less-than sign bang state

    def _comment_less_than_sign_bang_state(self, char):
        if char == "-":
            self._state = State.COMMENT_LESS_THAN_SIGN_BANG_DASH.value
        else:
            self._reconsume_in(State.COMMENT)

    # 13.2.5.48 Comment less-than sign bang dash state

    def _comment_less_than_sign_bang_dash_state(self, char):
        if char == "-":
            self._state = State.COMMENT_LESS_THAN_SIGN_BANG_DASH_DASH.value
        else:
            self._reconsume_in(State.COMMENT_END_DASH)

    # 13.2.5.49 Comment less-than sign bang dash dash state

    def _comment_less_than_sign_bang_dash_dash_state(self, char):
        if char is _EOF or char == ">":
            self._reconsume_in(State.COMMENT_END)
        else:
            self._error("nested-comment")
            self._reconsume_in(State.COMMENT_END)

    # 13.2.5.50 Comment end dash state

    def _comment_end_dash_state(self, char):
        if char == "-":
            self._state = State.COMMENT_END.value
        elif char is _EOF:
            self._error("eof-in-comment")
            self._emit_comment()
            self._emit_eof()
        else:
            self.comment_data.append("-")
            self._reconsume_in(State.COMMENT)

    # 13.2.5.51 Comment end state

    def _comment_end_state(self, char):
        if char == ">":
            self._state = State.DATA.value
            self._emit_comment()
        elif char == "!":
            self._state = State.COMMENT_END_BANG.value
        elif char == "-":
            self.comment_data.append("-")
        elif char is _EOF:
            self._error("eof-in-comment")
            self._emit_comment()
            self._emit_eof()
        else:
            self.comment_data.append("--")
            self._reconsume_in(State.COMMENT)

    # 13.2.5.52 Comment end bang state

    def _comment_end_bang_state(self, char):
        if char == "-":
            self.comment_data.append("--!")
            self._state = State.COMMENT_END_DASH.value
        elif char == ">":
            self._error("incorrectly-closed-comment")
            self._state = State.DATA.value
            self._emit_comment()
        elif char is _EOF:
            self._error("eof-in-comment")
            self._emit_comment()
            self._emit_eof()
        else:
            self.comment_data.append("--!")
            self._reconsume_in(State.COMMENT)

    # 13.2.5.53 DOCTYPE state

    def _doctype_state(self, char):
        if char in _WHITESPACE:
            self._state = State.BEFORE_DOCTYPE_NAME.value
        elif char == ">":
            self._reconsume_in(State.BEFORE_DOCTYPE_NAME)
        elif char is _EOF:
            self._error("eof-in-doctype")
            self._new_doctype()
            self.doctype.force_quirks = True
            self._emit_doctype()
            self._emit_eof()
        else:
            self._error("missing-whitespace-before-doctype-name")
            self._reconsume_in(State.BEFORE_DOCTYPE_NAME)

    # 13.2.5.54 Before DOCTYPE name state

    def _before_doctype_name_state(self, char):
        if char in _WHITESPACE:
            return
        if _is_upper_alpha(char):
            self._new_doctype(char.lower())
            self._state = State.DOCTYPE_NAME.value
        elif char == "\x00":
            self._error("unexpected-null-character")
            self._new_doctype("\ufffd")
            self._state = State.DOCTYPE_NAME.value
        elif char == ">":
            self._error("missing-doctype-name")
            self._new_doctype()
            self.doctype.force_quirks = True
            self._state = State.DATA.value
            self._emit_doctype()
        elif char is _EOF:
            self._error("eof-in-doctype")
            self._new_doctype()
            self.doctype.force_quirks = True
            self._emit_doctype()
            self._emit_eof()
        else:
            self._new_doctype(char)
            self._state = State.DOCTYPE_NAME.value

    # 13.2.5.55 DOCTYPE name state

    def _doctype_name_state(self, char):
        if char in _WHITESPACE:
            self._state = State.AFTER_DOCTYPE_NAME.value
        elif char == ">":
            self._state = State.DATA.value
            self._emit_doctype()
        elif _is_upper_alpha(char):
            self._doctype_name.append(char.lower())
        elif char == "\x00":
            self._error("unexpected-null-character")
            self._doctype_name.append("\ufffd")
        elif char is _EOF:
            self._error("eof-in-doctype")
            self.doctype.force_quirks = True
            self._emit_doctype()
            self._emit_eof()
        else:
            self._doctype_name.append(char)

    # 13.2.5.56 After DOCTYPE name state

    def _after_doctype_name_state(self, char):
        if char in _WHITESPACE:
            return
        if char == ">":
            self._state = State.DATA.value
            self._emit_doctype()
        elif char is _EOF:
            self._error("eof-in-doctype")
            self.doctype.force_quirks = True
            self._emit_doctype()
            self._emit_eof()
        else:
            if (not self._final or self._more) and self._need_more(
                6, _is_keyword_prefix
            ):
                return
            keyword = char + self._input[self._pos : self._pos + 5]
            if keyword.lower() == "public":
                self._pos += 5
                self._state = State.AFTER_DOCTYPE_PUBLIC_KEYWORD.value
            elif keyword.lower() == "system":
                self._pos += 5
                self._state = State.AFTER_DOCTYPE_SYSTEM_KEYWORD.value
            else:
                self._error("invalid-character-sequence-after-doctype-name")
                self.doctype.force_quirks = True
                self._reconsume_in(State.BOGUS_DOCTYPE)

    # 13.2.5.57 After DOCTYPE public keyword state

    def _after_doctype_public_keyword_state(self, char):
        if char in _WHITESPACE:
            self._state = State.BEFORE_DOCTYPE_PUBLIC_IDENTIFIER.value
        elif char == '"':
            self._error("missing-whitespace-after-doctype-public-keyword")
            self._doctype_public_id = _Parts()
            self._state = State.DOCTYPE_PUBLIC_IDENTIFIER_DOUBLE_QUOTED.value
        elif char == "'":
            self._error("missing-whitespace-after-doctype-public-keyword")
            self._doctype_public_id = _Parts()
            self._state = State.DOCTYPE_PUBLIC_IDENTIFIER_SINGLE_QUOTED.value
        elif char == ">":
            self._error("missing-doctype-public-identifier")
            self.doctype.force_quirks = True
            self._state = State.DATA.value
            self._emit_doctype()
        elif char is _EOF:
            self._error("eof-in-doctype")
            self.doctype.force_quirks = True
            self._emit_doctype()
            self._emit_eof()
        else:
            self._error("missing-quote-before-doctype-public-identifier")
            self.doctype.force_quirks = True
            self._reconsume_in(State.BOGUS_DOCTYPE)

    # 13.2.5.58 Before DOCTYPE public identifier state

    def _before_doctype_public_identifier_state(self, char):
        if char in _WHITESPACE:
            return
        if char == '"':
            self._doctype_public_id = _Parts()
            self._state = State.DOCTYPE_PUBLIC_IDENTIFIER_DOUBLE_QUOTED.value
        elif char == "'":
            self._doctype_public_id = _Parts()
            self._state = State.DOCTYPE_PUBLIC_IDENTIFIER_SINGLE_QUOTED.value
        elif char == ">":
            self._error("missing-doctype-public-identifier")
            self.doctype.force_quirks = True
            self._state = State.DATA.value
            self._emit_doctype()
        elif char is _EOF:
            self._error("eof-in-doctype")
            self.doctype.force_quirks = True
            self._emit_doctype()
            self._emit_eof()
        else:
            self._error("missing-quote-before-doctype-public-identifier")
            self.doctype.force_quirks = True
            self._reconsume_in(State.BOGUS_DOCTYPE)

    # 13.2.5.59 DOCTYPE public identifier (double-quoted) state

    def _doctype_public_identifier_double_quoted_state(self, char):
        if char == '"':
            self._state = State.AFTER_DOCTYPE_PUBLIC_IDENTIFIER.value
        elif char == "\x00":
            self._error("unexpected-null-character")
            self._doctype_public_id.append("\ufffd")
        elif char == ">":
            self._error("abrupt-doctype-public-identifier")
            self.doctype.force_quirks = True
            self._state = State.DATA.value
            self._emit_doctype()
        elif char is _EOF:
            self._error("eof-in-doctype")
            self.doctype.force_quirks = True
            self._emit_doctype()
            self._emit_eof()
        else:
            self._doctype_public_id.append(char)

    # 13.2.5.60 DOCTYPE public identifier (single-quoted) state

    def _doctype_public_identifier_single_quoted_state(self, char):
        if char == "'":
            self._state = State.AFTER_DOCTYPE_PUBLIC_IDENTIFIER.value
        elif char == "\x00":
            self._error("unexpected-null-character")
            self._doctype_public_id.append("\ufffd")
        elif char == ">":
            self._error("abrupt-doctype-public-identifier")
            self.doctype.force_quirks = True
            self._state = State.DATA.value
            self._emit_doctype()
        elif char is _EOF:
            self._error("eof-in-doctype")
            self.doctype.force_quirks = True
            self._emit_doctype()
            self._emit_eof()
        else:
            self._doctype_public_id.append(char)

    # 13.2.5.61 After DOCTYPE public identifier state

    def _after_doctype_public_identifier_state(self, char):
        if char in _WHITESPACE:
            self._state = State.BETWEEN_DOCTYPE_PUBLIC_AND_SYSTEM_IDENTIFIERS.value
        elif char == ">":
            self._state = State.DATA.value
            self._emit_doctype()
        elif char == '"':
            self._error(
                "missing-whitespace-between-doctype-public-and-system-identifiers"
            )
            self._doctype_system_id = _Parts()
            self._state = State.DOCTYPE_SYSTEM_IDENTIFIER_DOUBLE_QUOTED.value
        elif char == "'":
            self._error(
                "missing-whitespace-between-doctype-public-and-system-identifiers"
            )
            self._doctype_system_id = _Parts()
            self._state = State.DOCTYPE_SYSTEM_IDENTIFIER_SINGLE_QUOTED.value
        elif char is _EOF:
            self._error("eof-in-doctype")
            self.doctype.force_quirks = True
            self._emit_doctype()
            self._emit_eof()
        else:
            self._error("missing-quote-before-doctype-system-identifier")
            self.doctype.force_quirks = True
            self._reconsume_in(State.BOGUS_DOCTYPE)

    # 13.2.5.62 Between DOCTYPE public and system identifiers state

    def _between_doctype_public_and_system_identifiers_state(self, char):
        if char in _WHITESPACE:
            return
        if char == ">":
            self._state = State.DATA.value
            self._emit_doctype()
        elif char == '"':
            self._doctype_system_id = _Parts()
            self._state = State.DOCTYPE_SYSTEM_IDENTIFIER_DOUBLE_QUOTED.value
        elif char == "'":
            self._doctype_system_id = _Parts()
            self._state = State.DOCTYPE_SYSTEM_IDENTIFIER_SINGLE_QUOTED.value
        elif char is _EOF:
            self._error("eof-in-doctype")
            self.doctype.force_quirks = True
            self._emit_doctype()
            self._emit_eof()
        else:
            self._error("missing-quote-before-doctype-system-identifier")
            self.doctype.force_quirks = True
            self._reconsume_in(State.BOGUS_DOCTYPE)

    # 13.2.5.63 After DOCTYPE system keyword state

    def _after_doctype_system_keyword_state(self, char):
        if char in _WHITESPACE:
            self._state = State.BEFORE_DOCTYPE_SYSTEM_IDENTIFIER.value
        elif char == '"':
            self._error("missing-whitespace-after-doctype-system-keyword")
            self._doctype_system_id = _Parts()
            self._state = State.DOCTYPE_SYSTEM_IDENTIFIER_DOUBLE_QUOTED.value
        elif char == "'":
            self._error("missing-whitespace-after-doctype-system-keyword")
            self._doctype_system_id = _Parts()
            self._state = State.DOCTYPE_SYSTEM_IDENTIFIER_SINGLE_QUOTED.value
        elif char == ">":
            self._error("missing-doctype-system-identifier")
            self.doctype.force_quirks = True
            self._state = State.DATA.value
            self._emit_doctype()
        elif char is _EOF:
            self._error("eof-in-doctype")
            self.doctype.force_quirks = True
            self._emit_doctype()
            self._emit_eof()
        else:
            self._error("missing-quote-before-doctype-system-identifier")
            self.doctype.force_quirks = True
            self._reconsume_in(State.BOGUS_DOCTYPE)

    # 13.2.5.64 Before DOCTYPE system identifier state

    def _before_doctype_system_identifier_state(self, char):
        if char in _WHITESPACE:
            return
        if char == '"':
            self._doctype_system_id = _Parts()
            self._state = State.DOCTYPE_SYSTEM_IDENTIFIER_DOUBLE_QUOTED.value
        elif char == "'":
            self._doctype_system_id = _Parts()
            self._state = State.DOCTYPE_SYSTEM_IDENTIFIER_SINGLE_QUOTED.value
        elif char == ">":
            self._error("missing-doctype-system-identifier")
            self.doctype.force_quirks = True
            self._state = State.DATA.value
            self._emit_doctype()
        elif char is _EOF:
            self._error("eof-in-doctype")
            self.doctype.force_quirks = True
            self._emit_doctype()
            self._emit_eof()
        else:
            self._error("missing-quote-before-doctype-system-identifier")
            self.doctype.force_quirks = True
            self._reconsume_in(State.BOGUS_DOCTYPE)

    # 13.2.5.65 DOCTYPE system identifier (double-quoted) state

    def _doctype_system_identifier_double_quoted_state(self, char):
        if char == '"':
            self._state = State.AFTER_DOCTYPE_SYSTEM_IDENTIFIER.value
        elif char == "\x00":
            self._error("unexpected-null-character")
            self._doctype_system_id.append("\ufffd")
        elif char == ">":
            self._error("abrupt-doctype-system-identifier")
            self.doctype.force_quirks = True
            self._state = State.DATA.value
            self._emit_doctype()
        elif char is _EOF:
            self._error("eof-in-doctype")
            self.doctype.force_quirks = True
            self._emit_doctype()
            self._emit_eof()
        else:
            self._doctype_system_id.append(char)

    # 13.2.5.66 DOCTYPE system identifier (single-quoted) state

    def _doctype_system_identifier_single_quoted_state(self, char):
        if char == "'":
            self._state = State.AFTER_DOCTYPE_SYSTEM_IDENTIFIER.value
        elif char == "\x00":
            self._error("unexpected-null-character")
            self._doctype_system_id.append("\ufffd")
        elif char == ">":
            self._error("abrupt-doctype-system-identifier")
            self.doctype.force_quirks = True
            self._state = State.DATA.value
            self._emit_doctype()
        elif char is _EOF:
            self._error("eof-in-doctype")
            self.doctype.force_quirks = True
            self._emit_doctype()
            self._emit_eof()
        else:
            self._doctype_system_id.append(char)

    # 13.2.5.67 After DOCTYPE system identifier state

    def _after_doctype_system_identifier_state(self, char):
        if char in _WHITESPACE:
            return
        if char == ">":
            self._state = State.DATA.value
            self._emit_doctype()
        elif char is _EOF:
            self._error("eof-in-doctype")
            self.doctype.force_quirks = True
            self._emit_doctype()
            self._emit_eof()
        else:
            self._error("unexpected-character-after-doctype-system-identifier")
            self._reconsume_in(State.BOGUS_DOCTYPE)

    # 13.2.5.68 Bogus DOCTYPE state

    def _bogus_doctype_state(self, char):
        if char == ">":
            self._state = State.DATA.value
            self._emit_doctype()
        elif char == "\x00":
            self._error("unexpected-null-character")
        elif char is _EOF:
            self._emit_doctype()
            self._emit_eof()

    # 13.2.5.69 CDATA section state

    def _cdata_section_state(self, char):
        if char == "]":
            self._state = State.CDATA_SECTION_BRACKET.value
        elif char is _EOF:
            self._error("eof-in-cdata")
            self._emit_eof()
        else:
            self._chars(char)

    # 13.2.5.70 CDATA section bracket state

    def _cdata_section_bracket_state(self, char):
        if char == "]":
            self._state = State.CDATA_SECTION_END.value
        else:
            self._chars("]")
            self._reconsume_in(State.CDATA_SECTION)

    # 13.2.5.71 CDATA section end state

    def _cdata_section_end_state(self, char):
        if char == "]":
            self._chars("]")
        elif char == ">":
            self._state = State.DATA.value
        else:
            self._chars("]]")
            self._reconsume_in(State.CDATA_SECTION)

    # 13.2.5.77 Character reference state

    def _character_reference_state(self, char):
        if _is_alnum(char):
            self._reconsume_in(State.NAMED_CHARACTER_REFERENCE)
        elif char == "#":
            self._char_ref_buffer += "#"
            self._char_ref_code = 0
            self._state = State.NUMERIC_CHARACTER_REFERENCE.value
        else:
            self._flush_character_reference()
            self._reconsume_in(self.return_state)

    # 13.2.5.78 Named character reference state

    def _named_character_reference_state(self, char):
        # Only the next MAX_NAMED_REFERENCE_LENGTH characters can take part in
        # the longest match, so do not copy the rest of the input here.
        if (not self._final or self._more) and self._need_more(
            MAX_NAMED_REFERENCE_LENGTH, _is_reference_prefix
        ):
            return
        remaining = (
            char + self._input[self._pos : self._pos + MAX_NAMED_REFERENCE_LENGTH - 1]
        )
        limit = min(len(remaining), MAX_NAMED_REFERENCE_LENGTH)
        match = None
        for length in range(limit, 0, -1):
            candidate = remaining[:length]
            if candidate in NAMED_CHARACTER_REFERENCES:
                match = candidate
                break

        if match is None:
            self._flush_character_reference()
            self._reconsume_in(State.AMBIGUOUS_AMPERSAND)
            return

        self._char_ref_buffer += match
        self._pos += len(match) - 1
        if (
            self._in_attribute()
            and not match.endswith(";")
            and self._next_is_equals_or_alnum()
        ):
            self._flush_character_reference()
            self._state = self.return_state.value
            return

        if not match.endswith(";"):
            self._error("missing-semicolon-after-character-reference")
        self._char_ref_buffer = NAMED_CHARACTER_REFERENCES[match]
        self._flush_character_reference()
        self._state = self.return_state.value

    def _next_is_equals_or_alnum(self):
        if self._pos >= len(self._input):
            return False
        char = self._input[self._pos]
        return char == "=" or _is_alnum(char)

    # 13.2.5.79 Ambiguous ampersand state

    def _ambiguous_ampersand_state(self, char):
        if _is_alnum(char):
            if self._in_attribute():
                self._append_attribute_value(char)
            else:
                self._chars(char)
        elif char == ";":
            self._error("unknown-named-character-reference")
            self._reconsume_in(self.return_state)
        else:
            self._reconsume_in(self.return_state)

    # 13.2.5.80 Numeric character reference state

    def _numeric_character_reference_state(self, char):
        if char in "xX":
            self._char_ref_buffer += char
            self._state = State.HEXADECIMAL_CHARACTER_REFERENCE_START.value
        elif _is_digit(char):
            self._reconsume_in(State.DECIMAL_CHARACTER_REFERENCE)
        else:
            self._error("absence-of-digits-in-numeric-character-reference")
            self._flush_character_reference()
            self._reconsume_in(self.return_state)

    # 13.2.5.81 Hexadecimal character reference start state

    def _hexadecimal_character_reference_start_state(self, char):
        if _is_hex_digit(char):
            self._reconsume_in(State.HEXADECIMAL_CHARACTER_REFERENCE)
        else:
            self._error("absence-of-digits-in-numeric-character-reference")
            self._flush_character_reference()
            self._reconsume_in(self.return_state)

    # 13.2.5.82 Hexadecimal character reference state

    def _hexadecimal_character_reference_state(self, char):
        if _is_digit(char):
            self._char_ref_code = self._char_ref_code * 16 + ord(char) - 0x30
        elif char in "ABCDEF":
            self._char_ref_code = self._char_ref_code * 16 + ord(char) - 0x37
        elif char in "abcdef":
            self._char_ref_code = self._char_ref_code * 16 + ord(char) - 0x57
        elif char == ";":
            self._numeric_character_reference_end()
        else:
            self._error("missing-semicolon-after-character-reference")
            self._numeric_character_reference_end()
            self._reconsume = True

    # 13.2.5.83 Decimal character reference state

    def _decimal_character_reference_state(self, char):
        if _is_digit(char):
            self._char_ref_code = self._char_ref_code * 10 + ord(char) - 0x30
        elif char == ";":
            self._numeric_character_reference_end()
        else:
            self._error("missing-semicolon-after-character-reference")
            self._numeric_character_reference_end()
            self._reconsume = True

    # 13.2.5.84 Numeric character reference end state

    def _numeric_character_reference_end(self):
        code = self._char_ref_code
        if code == 0:
            self._error("null-character-reference")
            code = 0xFFFD
        elif code > 0x10FFFF:
            self._error("character-reference-outside-unicode-range")
            code = 0xFFFD
        elif 0xD800 <= code <= 0xDFFF:
            self._error("surrogate-character-reference")
            code = 0xFFFD
        elif _is_noncharacter(code):
            self._error("noncharacter-character-reference")

        if code == 0x0D or (_is_control(code) and code not in (0x09, 0x0A, 0x0C)):
            self._error("control-character-reference")
            code = _C1_REPLACEMENTS.get(code, code)

        self._char_ref_buffer = chr(code)
        self._flush_character_reference()
        self._state = self.return_state.value

    # Shared by the RCDATA, RAWTEXT and script data end tag name states.

    def _end_tag_name_state(self, char, return_state):
        if char in _WHITESPACE and self._appropriate_end_tag():
            self._check_attribute()
            self._state = State.BEFORE_ATTRIBUTE_NAME.value
        elif char == "/" and self._appropriate_end_tag():
            self._check_attribute()
            self._state = State.SELF_CLOSING_START_TAG.value
        elif char == ">" and self._appropriate_end_tag():
            self._state = State.DATA.value
            self._emit_tag()
        elif _is_upper_alpha(char):
            self.tag_name.append(char.lower())
            self.temp_buffer.append(char)
        elif _is_lower_alpha(char):
            self.tag_name.append(char)
            self.temp_buffer.append(char)
        else:
            self._chars("</")
            self._chars(self.temp_buffer.value())
            self.temp_buffer.clear()
            self._reconsume_in(return_state)


_STATE_HANDLERS = {
    State.DATA: Tokenizer._data_state,
    State.RCDATA: Tokenizer._rcdata_state,
    State.RAWTEXT: Tokenizer._rawtext_state,
    State.SCRIPT_DATA: Tokenizer._script_data_state,
    State.PLAINTEXT: Tokenizer._plaintext_state,
    State.TAG_OPEN: Tokenizer._tag_open_state,
    State.END_TAG_OPEN: Tokenizer._end_tag_open_state,
    State.TAG_NAME: Tokenizer._tag_name_state,
    State.RCDATA_LESS_THAN_SIGN: Tokenizer._rcdata_less_than_sign_state,
    State.RCDATA_END_TAG_OPEN: Tokenizer._rcdata_end_tag_open_state,
    State.RCDATA_END_TAG_NAME: Tokenizer._rcdata_end_tag_name_state,
    State.RAWTEXT_LESS_THAN_SIGN: Tokenizer._rawtext_less_than_sign_state,
    State.RAWTEXT_END_TAG_OPEN: Tokenizer._rawtext_end_tag_open_state,
    State.RAWTEXT_END_TAG_NAME: Tokenizer._rawtext_end_tag_name_state,
    State.SCRIPT_DATA_LESS_THAN_SIGN: Tokenizer._script_data_less_than_sign_state,
    State.SCRIPT_DATA_END_TAG_OPEN: Tokenizer._script_data_end_tag_open_state,
    State.SCRIPT_DATA_END_TAG_NAME: Tokenizer._script_data_end_tag_name_state,
    State.SCRIPT_DATA_ESCAPE_START: Tokenizer._script_data_escape_start_state,
    State.SCRIPT_DATA_ESCAPE_START_DASH: Tokenizer._script_data_escape_start_dash_state,
    State.SCRIPT_DATA_ESCAPED: Tokenizer._script_data_escaped_state,
    State.SCRIPT_DATA_ESCAPED_DASH: Tokenizer._script_data_escaped_dash_state,
    State.SCRIPT_DATA_ESCAPED_DASH_DASH: Tokenizer._script_data_escaped_dash_dash_state,
    State.SCRIPT_DATA_ESCAPED_LESS_THAN_SIGN: (
        Tokenizer._script_data_escaped_less_than_sign_state
    ),
    State.SCRIPT_DATA_ESCAPED_END_TAG_OPEN: (
        Tokenizer._script_data_escaped_end_tag_open_state
    ),
    State.SCRIPT_DATA_ESCAPED_END_TAG_NAME: (
        Tokenizer._script_data_escaped_end_tag_name_state
    ),
    State.SCRIPT_DATA_DOUBLE_ESCAPE_START: (
        Tokenizer._script_data_double_escape_start_state
    ),
    State.SCRIPT_DATA_DOUBLE_ESCAPED: Tokenizer._script_data_double_escaped_state,
    State.SCRIPT_DATA_DOUBLE_ESCAPED_DASH: (
        Tokenizer._script_data_double_escaped_dash_state
    ),
    State.SCRIPT_DATA_DOUBLE_ESCAPED_DASH_DASH: (
        Tokenizer._script_data_double_escaped_dash_dash_state
    ),
    State.SCRIPT_DATA_DOUBLE_ESCAPED_LESS_THAN_SIGN: (
        Tokenizer._script_data_double_escaped_less_than_sign_state
    ),
    State.SCRIPT_DATA_DOUBLE_ESCAPE_END: Tokenizer._script_data_double_escape_end_state,
    State.BEFORE_ATTRIBUTE_NAME: Tokenizer._before_attribute_name_state,
    State.ATTRIBUTE_NAME: Tokenizer._attribute_name_state,
    State.AFTER_ATTRIBUTE_NAME: Tokenizer._after_attribute_name_state,
    State.BEFORE_ATTRIBUTE_VALUE: Tokenizer._before_attribute_value_state,
    State.ATTRIBUTE_VALUE_DOUBLE_QUOTED: (
        Tokenizer._attribute_value_double_quoted_state
    ),
    State.ATTRIBUTE_VALUE_SINGLE_QUOTED: (
        Tokenizer._attribute_value_single_quoted_state
    ),
    State.ATTRIBUTE_VALUE_UNQUOTED: Tokenizer._attribute_value_unquoted_state,
    State.AFTER_ATTRIBUTE_VALUE_QUOTED: (Tokenizer._after_attribute_value_quoted_state),
    State.SELF_CLOSING_START_TAG: Tokenizer._self_closing_start_tag_state,
    State.BOGUS_COMMENT: Tokenizer._bogus_comment_state,
    State.MARKUP_DECLARATION_OPEN: Tokenizer._markup_declaration_open_state,
    State.COMMENT_START: Tokenizer._comment_start_state,
    State.COMMENT_START_DASH: Tokenizer._comment_start_dash_state,
    State.COMMENT: Tokenizer._comment_state,
    State.COMMENT_LESS_THAN_SIGN: Tokenizer._comment_less_than_sign_state,
    State.COMMENT_LESS_THAN_SIGN_BANG: Tokenizer._comment_less_than_sign_bang_state,
    State.COMMENT_LESS_THAN_SIGN_BANG_DASH: (
        Tokenizer._comment_less_than_sign_bang_dash_state
    ),
    State.COMMENT_LESS_THAN_SIGN_BANG_DASH_DASH: (
        Tokenizer._comment_less_than_sign_bang_dash_dash_state
    ),
    State.COMMENT_END_DASH: Tokenizer._comment_end_dash_state,
    State.COMMENT_END: Tokenizer._comment_end_state,
    State.COMMENT_END_BANG: Tokenizer._comment_end_bang_state,
    State.DOCTYPE: Tokenizer._doctype_state,
    State.BEFORE_DOCTYPE_NAME: Tokenizer._before_doctype_name_state,
    State.DOCTYPE_NAME: Tokenizer._doctype_name_state,
    State.AFTER_DOCTYPE_NAME: Tokenizer._after_doctype_name_state,
    State.AFTER_DOCTYPE_PUBLIC_KEYWORD: Tokenizer._after_doctype_public_keyword_state,
    State.BEFORE_DOCTYPE_PUBLIC_IDENTIFIER: (
        Tokenizer._before_doctype_public_identifier_state
    ),
    State.DOCTYPE_PUBLIC_IDENTIFIER_DOUBLE_QUOTED: (
        Tokenizer._doctype_public_identifier_double_quoted_state
    ),
    State.DOCTYPE_PUBLIC_IDENTIFIER_SINGLE_QUOTED: (
        Tokenizer._doctype_public_identifier_single_quoted_state
    ),
    State.AFTER_DOCTYPE_PUBLIC_IDENTIFIER: (
        Tokenizer._after_doctype_public_identifier_state
    ),
    State.BETWEEN_DOCTYPE_PUBLIC_AND_SYSTEM_IDENTIFIERS: (
        Tokenizer._between_doctype_public_and_system_identifiers_state
    ),
    State.AFTER_DOCTYPE_SYSTEM_KEYWORD: Tokenizer._after_doctype_system_keyword_state,
    State.BEFORE_DOCTYPE_SYSTEM_IDENTIFIER: (
        Tokenizer._before_doctype_system_identifier_state
    ),
    State.DOCTYPE_SYSTEM_IDENTIFIER_DOUBLE_QUOTED: (
        Tokenizer._doctype_system_identifier_double_quoted_state
    ),
    State.DOCTYPE_SYSTEM_IDENTIFIER_SINGLE_QUOTED: (
        Tokenizer._doctype_system_identifier_single_quoted_state
    ),
    State.AFTER_DOCTYPE_SYSTEM_IDENTIFIER: (
        Tokenizer._after_doctype_system_identifier_state
    ),
    State.BOGUS_DOCTYPE: Tokenizer._bogus_doctype_state,
    State.CDATA_SECTION: Tokenizer._cdata_section_state,
    State.CDATA_SECTION_BRACKET: Tokenizer._cdata_section_bracket_state,
    State.CDATA_SECTION_END: Tokenizer._cdata_section_end_state,
    State.CHARACTER_REFERENCE: Tokenizer._character_reference_state,
    State.NAMED_CHARACTER_REFERENCE: Tokenizer._named_character_reference_state,
    State.AMBIGUOUS_AMPERSAND: Tokenizer._ambiguous_ampersand_state,
    State.NUMERIC_CHARACTER_REFERENCE: Tokenizer._numeric_character_reference_state,
    State.HEXADECIMAL_CHARACTER_REFERENCE_START: (
        Tokenizer._hexadecimal_character_reference_start_state
    ),
    State.HEXADECIMAL_CHARACTER_REFERENCE: (
        Tokenizer._hexadecimal_character_reference_state
    ),
    State.DECIMAL_CHARACTER_REFERENCE: Tokenizer._decimal_character_reference_state,
}

_STATE_HANDLERS_BY_VALUE = [None] * (len(State) + 1)
for _state, _handler in _STATE_HANDLERS.items():
    _STATE_HANDLERS_BY_VALUE[_state.value] = _handler
del _state, _handler

# Where each run pattern's match goes: the method that appends the run to the
# buffer the per-character state would use.
_RUN_APPENDERS = {
    State.DATA: Tokenizer._append_text,
    State.RCDATA: Tokenizer._append_text,
    State.RAWTEXT: Tokenizer._append_text,
    State.SCRIPT_DATA: Tokenizer._append_text,
    State.PLAINTEXT: Tokenizer._append_text,
    State.CDATA_SECTION: Tokenizer._append_text,
    State.TAG_NAME: Tokenizer._append_tag_name,
    State.ATTRIBUTE_NAME: Tokenizer._append_attribute_name,
    State.ATTRIBUTE_VALUE_DOUBLE_QUOTED: Tokenizer._append_attribute_value,
    State.ATTRIBUTE_VALUE_SINGLE_QUOTED: Tokenizer._append_attribute_value,
    State.ATTRIBUTE_VALUE_UNQUOTED: Tokenizer._append_attribute_value,
    State.RCDATA_END_TAG_NAME: Tokenizer._append_end_tag_name,
    State.RAWTEXT_END_TAG_NAME: Tokenizer._append_end_tag_name,
    State.SCRIPT_DATA_END_TAG_NAME: Tokenizer._append_end_tag_name,
    State.SCRIPT_DATA_ESCAPED: Tokenizer._append_text,
    State.SCRIPT_DATA_ESCAPED_END_TAG_NAME: Tokenizer._append_end_tag_name,
    State.SCRIPT_DATA_DOUBLE_ESCAPE_START: Tokenizer._append_double_escape_name,
    State.SCRIPT_DATA_DOUBLE_ESCAPED: Tokenizer._append_text,
    State.SCRIPT_DATA_DOUBLE_ESCAPE_END: Tokenizer._append_double_escape_name,
    State.BOGUS_COMMENT: Tokenizer._append_comment,
    State.COMMENT: Tokenizer._append_comment,
    State.DOCTYPE_NAME: Tokenizer._append_doctype_name,
    State.DOCTYPE_PUBLIC_IDENTIFIER_DOUBLE_QUOTED: (
        Tokenizer._append_doctype_public_id
    ),
    State.DOCTYPE_PUBLIC_IDENTIFIER_SINGLE_QUOTED: (
        Tokenizer._append_doctype_public_id
    ),
    State.DOCTYPE_SYSTEM_IDENTIFIER_DOUBLE_QUOTED: (
        Tokenizer._append_doctype_system_id
    ),
    State.DOCTYPE_SYSTEM_IDENTIFIER_SINGLE_QUOTED: (
        Tokenizer._append_doctype_system_id
    ),
}

_RUN_APPENDERS_BY_VALUE = [None] * (len(State) + 1)
for _state, _appender in _RUN_APPENDERS.items():
    _RUN_APPENDERS_BY_VALUE[_state.value] = _appender
del _state, _appender


def _is_declaration_prefix(text):
    return (
        "--".startswith(text)
        or "doctype".startswith(text.lower())
        or "[CDATA[".startswith(text)
    ) and len(text) < 7


def _is_keyword_prefix(text):
    lower = text.lower()
    return "public".startswith(lower) or "system".startswith(lower)


_reference_prefixes = None


def _is_reference_prefix(text):
    """Whether ``text`` is a proper prefix of a named character reference."""
    global _reference_prefixes
    prefixes = _reference_prefixes
    if prefixes is None:
        prefixes = _reference_prefixes = frozenset(
            name[:length]
            for name in NAMED_CHARACTER_REFERENCES
            for length in range(1, len(name))
        )
    return text in prefixes


def _preprocess(text):
    """Normalize newlines and collect input-stream parse errors by position."""
    if "\r" in text:
        text = text.replace("\r\n", "\n").replace("\r", "\n")
    errors = {}
    if _STREAM_ERROR_PATTERN.search(text):
        for match in _STREAM_ERROR_PATTERN.finditer(text):
            code = ord(match.group())
            if 0xD800 <= code <= 0xDFFF:
                code_name = "surrogate-in-input-stream"
            elif _is_noncharacter(code):
                code_name = "noncharacter-in-input-stream"
            else:
                code_name = "control-character-in-input-stream"
            errors[match.start()] = code_name
    return text, errors


__all__ = [
    "Character",
    "Comment",
    "Doctype",
    "EndTag",
    "StartTag",
    "State",
    "Tokenizer",
]
