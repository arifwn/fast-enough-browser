"""Input events and the decoder for what a terminal sends.

:class:`Decoder` turns bytes into events. It does no I/O and keeps no timer:
when :attr:`Decoder.pending` is true, the caller waits
:attr:`Decoder.timeout` seconds and calls :meth:`Decoder.flush` if nothing
more came, which is how a lone Escape key is told from the start of a
sequence.

Everything a terminal sends is treated as hostile. The decoder never raises on
garbage, and holds a bounded number of bytes: a control sequence over
:data:`MAX_SEQUENCE` bytes or a control string over :data:`MAX_STRING` bytes
is skipped to its end without being kept, and a paste keeps at most
:data:`MAX_PASTE` bytes.

Columns and rows are cells counted from 0.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntFlag

__all__ = [
    "Decoder",
    "Event",
    "FocusEvent",
    "KeyEvent",
    "Modifiers",
    "MouseEvent",
    "PasteEvent",
    "Reply",
    "ResizeEvent",
]

MAX_SEQUENCE = 64
MAX_STRING = 1024
MAX_PASTE = 1 << 20
# How much of an oversized sequence is skipped before giving up on its end.
_MAX_DISCARD = 1 << 16
# Seconds: after a lone Escape, inside a sequence and inside a paste.
ESCAPE_TIMEOUT = 0.05
SEQUENCE_TIMEOUT = 0.5
PASTE_TIMEOUT = 2.0

_ESC = 0x1B
_PASTE_END = b"\x1b[201~"


class Modifiers(IntFlag):
    """The bits of xterm's modifier parameter, less one."""

    NONE = 0
    SHIFT = 1
    ALT = 2
    CTRL = 4
    SUPER = 8


@dataclass(frozen=True, slots=True)
class KeyEvent:
    """A key press.

    ``name`` is the character for a printable key (``"a"``, ``"?"``), else one
    of ``"space"``, ``"enter"``, ``"tab"``, ``"escape"``, ``"backspace"``,
    ``"delete"``, ``"insert"``, ``"up"``, ``"down"``, ``"left"``,
    ``"right"``, ``"home"``, ``"end"``, ``"pageup"``, ``"pagedown"`` or
    ``"f1"`` to ``"f35"``. ``text`` is what the key types, empty for keys
    that type nothing. Compare ``name.lower()`` for Ctrl and Alt combinations:
    terminals differ in the case they report.
    """

    name: str
    text: str = ""
    modifiers: Modifiers = Modifiers.NONE


@dataclass(frozen=True, slots=True)
class MouseEvent:
    """``button`` is ``"left"``, ``"middle"``, ``"right"``, ``"back"``,
    ``"forward"``, ``"none"``, or ``"wheelup"``, ``"wheeldown"``,
    ``"wheelleft"``, ``"wheelright"``; ``action`` is ``"press"``,
    ``"release"``, ``"move"`` or ``"wheel"``."""

    button: str
    action: str
    column: int
    row: int
    modifiers: Modifiers = Modifiers.NONE


@dataclass(frozen=True, slots=True)
class PasteEvent:
    """Pasted text, line ends as ``"\\n"``. It may hold any other character."""

    text: str


@dataclass(frozen=True, slots=True)
class FocusEvent:
    focused: bool


@dataclass(frozen=True, slots=True)
class ResizeEvent:
    rows: int
    columns: int


@dataclass(frozen=True, slots=True)
class Reply:
    """The terminal's answer to a query, read by ``capabilities``.

    ``kind`` is ``"da1"``, ``"da2"``, ``"kitty-keyboard"``, ``"mode"``,
    ``"window"`` (the ``CSI ... t`` reports), ``"xtversion"`` or
    ``"kitty-graphics"``.
    """

    kind: str
    params: tuple[int, ...] = ()
    data: str = ""


Event = KeyEvent | MouseEvent | PasteEvent | FocusEvent | ResizeEvent | Reply


def _key(name: str, modifiers: Modifiers = Modifiers.NONE, text: str = "") -> KeyEvent:
    return KeyEvent(name, text, modifiers)


def _character(char: str, modifiers: Modifiers = Modifiers.NONE) -> KeyEvent:
    typed = "" if modifiers & (Modifiers.ALT | Modifiers.CTRL) else char
    return KeyEvent("space" if char == " " else char, typed, modifiers)


def _control(byte: int) -> KeyEvent:
    """The key for a C0 control or DEL."""
    if byte == 0x0D:
        return _key("enter")
    if byte == 0x09:
        return _key("tab", text="\t")
    if byte == 0x7F:
        return _key("backspace")
    if byte == 0x08:  # what most terminals send for Ctrl+Backspace
        return _key("backspace", Modifiers.CTRL)
    if byte == _ESC:
        return _key("escape")
    if byte == 0:
        return _key("space", Modifiers.CTRL)
    if byte <= 26:
        return _key(chr(byte + 0x60), Modifiers.CTRL)
    return _key("\\]^_"[byte - 28], Modifiers.CTRL)


# CSI and SS3 final bytes.
_LETTER_KEYS = {
    "A": "up",
    "B": "down",
    "C": "right",
    "D": "left",
    "F": "end",
    "H": "home",
    "P": "f1",
    "Q": "f2",
    "R": "f3",
    "S": "f4",
}
# The application keypad in SS3.
_KEYPAD = dict(zip("jklmnopqrstuvwxyX", "*+,-./0123456789=", strict=True))
# CSI number ~.
_TILDE_KEYS = {
    1: "home",
    2: "insert",
    3: "delete",
    4: "end",
    5: "pageup",
    6: "pagedown",
    7: "home",
    8: "end",
} | {
    number: f"f{index}"
    for index, number in enumerate(
        (
            11,
            12,
            13,
            14,
            15,
            17,
            18,
            19,
            20,
            21,
            23,
            24,
            25,
            26,
            28,
            29,
            31,
            32,
            33,
            34,
        ),
        start=1,
    )
}
# The kitty keyboard protocol's codes (CSI code u).
_KITTY_KEYS = {
    9: "tab",
    13: "enter",
    27: "escape",
    127: "backspace",
    57414: "enter",
    57417: "left",
    57418: "right",
    57419: "up",
    57420: "down",
    57421: "pageup",
    57422: "pagedown",
    57423: "home",
    57424: "end",
    57425: "insert",
    57426: "delete",
} | {57376 + i: f"f{13 + i}" for i in range(23)}
_KITTY_CHARS = dict(zip(range(57399, 57417), "0123456789./*-+\n=,", strict=True))
del _KITTY_CHARS[57414]


def _number(text: str) -> int | None:
    if not text or not text.isascii() or not text.isdigit():
        return None
    return min(int(text[:12]), 1 << 31)


def _modifiers(parameter: int | None) -> Modifiers:
    if not parameter:
        return Modifiers.NONE
    bits = parameter - 1
    result = Modifiers(bits & 15)
    if bits & 32:  # kitty's "meta"
        result |= Modifiers.SUPER
    return result


def _osc_reply(body: str, events: list[Event]) -> None:
    """The reply to ``OSC 11 ; ?``, the only OSC that is used."""
    if body.startswith("11;"):
        events.append(Reply("background", data=body[3:]))


class Decoder:
    """Bytes from a terminal in, events out, a chunk at a time."""

    def __init__(self) -> None:
        self._buffer = bytearray()
        self._paste: bytearray | None = None
        self._discard: str | None = None  # "csi" or "string"
        self._discarded = 0

    @property
    def pending(self) -> bool:
        """Whether part of something is held, waiting for the rest."""
        return bool(self._buffer) or self._paste is not None or bool(self._discard)

    @property
    def timeout(self) -> float | None:
        """How long to wait for the rest before calling :meth:`flush`."""
        if self._paste is not None:
            return PASTE_TIMEOUT
        if self._discard:
            return SEQUENCE_TIMEOUT
        if not self._buffer:
            return None
        lone = len(self._buffer) <= 2 or (
            len(self._buffer) == 3 and self._buffer[1] == _ESC
        )
        return ESCAPE_TIMEOUT if lone else SEQUENCE_TIMEOUT

    def feed(self, data: bytes) -> list[Event]:
        events: list[Event] = []
        buffer = self._buffer
        buffer += data
        position = 0
        while position < len(buffer):
            if self._paste is not None:
                used = self._in_paste(position, events)
            elif self._discard:
                used = self._in_discard(position)
            else:
                used = self._parse(position, events)
            if used is None:  # needs more
                break
            position += used
        del buffer[:position]
        return events

    def flush(self) -> list[Event]:
        """Nothing more is coming: resolve or drop what is held."""
        events: list[Event] = []
        held = bytes(self._buffer)
        self._buffer.clear()
        if self._paste is not None:
            self._paste += held[: MAX_PASTE - len(self._paste)]
            self._end_paste(events)
        elif self._discard:
            self._discard = None
        elif held == b"\x1b":
            events.append(_key("escape"))
        elif held == b"\x1b\x1b":
            events.append(_key("escape", Modifiers.ALT))
        elif len(held) == 2 and held[0] == _ESC and held[1] < 0x80:
            # Alt+[, Alt+O and the like, which looked like a sequence's start.
            events.append(_character(chr(held[1]), Modifiers.ALT))
        return events

    # One item at ``position``: return the bytes used, or None to wait.

    def _parse(self, position: int, events: list[Event]) -> int | None:
        byte = self._buffer[position]
        if byte == _ESC:
            return self._escape(position, events)
        if byte < 0x20 or byte == 0x7F:
            events.append(_control(byte))
            return 1
        used, char = self._utf8(position)
        if char:
            events.append(_character(char))
        return used

    def _utf8(self, position: int) -> tuple[int | None, str]:
        buffer = self._buffer
        lead = buffer[position]
        if lead < 0x80:
            return 1, chr(lead)
        if 0xC2 <= lead <= 0xDF:
            length = 2
        elif 0xE0 <= lead <= 0xEF:
            length = 3
        elif 0xF0 <= lead <= 0xF4:
            length = 4
        else:
            return 1, ""
        chunk = buffer[position : position + length]
        if any(byte & 0xC0 != 0x80 for byte in chunk[1:]):
            return 1, ""
        if len(chunk) < length:
            return None, ""
        try:
            char = chunk.decode("utf-8")
        except UnicodeDecodeError:
            return 1, ""
        # C1 controls are not typed by anyone.
        return length, "" if "\x80" <= char <= "\x9f" else char

    def _escape(self, position: int, events: list[Event]) -> int | None:
        buffer = self._buffer
        if position + 1 >= len(buffer):
            return None
        byte = buffer[position + 1]
        if byte == ord("["):
            return self._csi(position, events)
        if byte == ord("O"):
            return self._ss3(position, events)
        if byte in b"P]_":
            third = buffer[position + 2 : position + 3]
            if not third:
                return None
            # Only the strings a terminal answers with; else it is Alt+key.
            starts = {ord("P"): b">012!", ord("]"): b"0123456789", ord("_"): b"G"}
            if third[0] in starts[byte]:
                return self._string(position, events)
        if byte == _ESC:
            third = buffer[position + 2 : position + 3]
            if not third:
                return None
            if third in (b"[", b"O"):
                # Alt with a special key, as some terminals send it.
                start = len(events)
                used = self._escape(position + 1, events)
                if used is None:
                    return None
                for i in range(start, len(events)):
                    event = events[i]
                    if isinstance(event, KeyEvent):
                        events[i] = KeyEvent(
                            event.name, "", event.modifiers | Modifiers.ALT
                        )
                return used + 1
            events.append(_key("escape"))
            return 1
        if byte < 0x20 or byte == 0x7F:
            key = _control(byte)
            events.append(KeyEvent(key.name, "", key.modifiers | Modifiers.ALT))
            return 2
        used, char = self._utf8(position + 1)
        if used is None:
            return None
        if char:
            events.append(_character(char, Modifiers.ALT))
        return 1 + used

    def _csi(self, position: int, events: list[Event]) -> int | None:
        buffer = self._buffer
        end = position + 2
        limit = min(len(buffer), position + MAX_SEQUENCE)
        while end < limit and 0x20 <= buffer[end] <= 0x3F:
            end += 1
        if end == limit:
            if limit == len(buffer) and limit < position + MAX_SEQUENCE:
                return None
            self._start_discard("csi")
            return end - position
        final = buffer[end]
        if not 0x40 <= final <= 0x7E:
            return end - position  # broken: the byte is read again
        body = buffer[position + 2 : end].decode("ascii")
        used = end + 1 - position
        if not body and final == ord("["):  # the Linux console's F1 to F5
            if end + 1 >= len(buffer):
                return None
            index = "ABCDE".find(chr(buffer[end + 1]))
            if index >= 0:
                events.append(_key(f"f{index + 1}"))
            return used + 1
        if not body and final == ord("M"):
            # X10 mouse reporting, from a terminal without mode 1006: skip it.
            return used + 3 if end + 3 < len(buffer) else None
        if body == "200" and final == ord("~"):
            self._paste = bytearray()
            return used
        self._dispatch_csi(body, chr(final), events)
        return used

    def _dispatch_csi(self, body: str, final: str, events: list[Event]) -> None:
        prefix = body[:1] if body[:1] in ("<", "=", ">", "?") else ""
        body = body[len(prefix) :]
        intermediate = ""
        while body and " " <= body[-1] <= "/":
            intermediate = body[-1] + intermediate
            body = body[:-1]
        fields = [field.split(":") for field in body.split(";")] if body else []
        numbers = tuple(_number(field[0]) or 0 for field in fields)

        if prefix == "<" and final in "Mm" and not intermediate:
            self._mouse(numbers, final, events)
        elif prefix == "?":
            if final == "c":
                events.append(Reply("da1", numbers))
            elif final == "u":
                events.append(Reply("kitty-keyboard", numbers))
            elif final == "y" and intermediate == "$":
                events.append(Reply("mode", numbers))
        elif prefix == ">":
            if final == "c":
                events.append(Reply("da2", numbers))
        elif prefix or intermediate:
            return
        elif final == "t":
            events.append(Reply("window", numbers))
        elif final in "IO" and not fields:
            events.append(FocusEvent(final == "I"))
        elif final == "Z":
            events.append(_key("tab", Modifiers.SHIFT))
        elif final == "u":
            self._kitty_key(fields, events)
        elif final == "~":
            first = numbers[0] if numbers else 0
            second = numbers[1] if len(numbers) > 1 else None
            if first == 27 and len(numbers) > 2:  # xterm's modifyOtherKeys
                self._code_key(numbers[2], _modifiers(second), events)
            elif first in _TILDE_KEYS:
                events.append(_key(_TILDE_KEYS[first], _modifiers(second)))
        elif final in _LETTER_KEYS:
            # "CSI row ; column R" is a cursor report, not F3.
            if final == "R" and fields and (len(numbers) != 2 or numbers[0] != 1):
                return
            second = numbers[1] if len(numbers) > 1 else None
            events.append(_key(_LETTER_KEYS[final], _modifiers(second)))

    def _kitty_key(self, fields: list[list[str]], events: list[Event]) -> None:
        if not fields:
            return
        code = _number(fields[0][0])
        if code is None:
            return
        second = fields[1] if len(fields) > 1 else [""]
        if len(second) > 1 and _number(second[1]) == 3:
            return  # a release
        self._code_key(code, _modifiers(_number(second[0])), events)

    def _code_key(self, code: int, modifiers: Modifiers, events: list[Event]) -> None:
        name = _KITTY_KEYS.get(code)
        if name is not None:
            events.append(_key(name, modifiers, "\t" if name == "tab" else ""))
            return
        char = _KITTY_CHARS.get(code)
        if char is None:
            # Controls, surrogates and the private use keys not listed above.
            if not (32 <= code < 0x110000) or 0x7F <= code < 0xA0:
                return
            if 0xD800 <= code <= 0xF8FF:
                return
            char = chr(code)
        if modifiers == Modifiers.SHIFT:
            char = char.upper() if len(char.upper()) == 1 else char
        events.append(_character(char, modifiers))

    def _mouse(self, numbers: tuple[int, ...], final: str, events: list[Event]) -> None:
        if len(numbers) != 3:
            return
        bits, column, row = numbers
        modifiers = Modifiers.NONE
        for bit, modifier in (
            (4, Modifiers.SHIFT),
            (8, Modifiers.ALT),
            (16, Modifiers.CTRL),
        ):
            if bits & bit:
                modifiers |= modifier
        which = bits & 3
        if bits & 64:
            button = ("wheelup", "wheeldown", "wheelleft", "wheelright")[which]
            action = "wheel"
        else:
            if bits & 128:
                button = ("back", "forward", "none", "none")[which]
            else:
                button = ("left", "middle", "right", "none")[which]
            if bits & 32:
                action = "move"
            else:
                action = "press" if final == "M" else "release"
        events.append(
            MouseEvent(button, action, max(0, column - 1), max(0, row - 1), modifiers)
        )

    def _ss3(self, position: int, events: list[Event]) -> int | None:
        buffer = self._buffer
        end = position + 2
        limit = min(len(buffer), position + MAX_SEQUENCE)
        while end < limit and 0x30 <= buffer[end] <= 0x3B:
            end += 1
        if end == limit:
            if limit == len(buffer) and limit < position + MAX_SEQUENCE:
                return None
            self._start_discard("csi")
            return end - position
        final = chr(buffer[end])
        if not "@" <= final <= "~":
            return end - position
        parameters = buffer[position + 2 : end].decode("ascii").split(";")
        modifiers = _modifiers(_number(parameters[-1]))
        if final in _LETTER_KEYS:
            events.append(_key(_LETTER_KEYS[final], modifiers))
        elif final == "M":
            events.append(_key("enter", modifiers))
        elif final in _KEYPAD:
            events.append(_character(_KEYPAD[final], modifiers))
        return end + 1 - position

    def _string(self, position: int, events: list[Event]) -> int | None:
        """DCS, OSC or APC: up to ``ESC \\``, or BEL for OSC."""
        buffer = self._buffer
        kind = chr(buffer[position + 1])
        limit = position + MAX_STRING
        escape = buffer.find(_ESC, position + 2, limit)
        bell = buffer.find(0x07, position + 2, limit) if kind == "]" else -1
        if bell >= 0 and (escape < 0 or bell < escape):
            body = buffer[position + 2 : bell].decode("utf-8", "replace")
            _osc_reply(body, events)
            return bell + 1 - position
        if escape < 0:
            if len(buffer) < limit:
                return None
            self._start_discard("string")
            return limit - position
        if escape + 1 >= len(buffer):
            return None
        if buffer[escape + 1] != ord("\\"):
            return escape - position  # broken off: read the Escape again
        body = buffer[position + 2 : escape].decode("utf-8", "replace")
        if kind == "P" and body.startswith(">|"):
            events.append(Reply("xtversion", data=body[2:]))
        elif kind == "_" and body.startswith("G"):
            events.append(Reply("kitty-graphics", data=body[1:]))
        elif kind == "]":
            _osc_reply(body, events)
        return escape + 2 - position

    def _start_discard(self, kind: str) -> None:
        self._discard = kind
        self._discarded = 0

    def _in_discard(self, position: int) -> int | None:
        buffer = self._buffer
        end = position
        # Past this many bytes there is no end: what follows is input again.
        stop = min(len(buffer), position + _MAX_DISCARD - self._discarded)
        if self._discard == "csi":
            while end < stop and 0x20 <= buffer[end] <= 0x3F:
                end += 1
            if end < stop:
                if 0x40 <= buffer[end] <= 0x7E:
                    end += 1
                self._discard = None
        else:
            while end < stop:
                if buffer[end] == 0x07:
                    end += 1
                    self._discard = None
                    break
                if buffer[end] == _ESC:
                    if end + 1 >= len(buffer):
                        if end == position:
                            return None
                        break
                    if buffer[end + 1] == ord("\\"):
                        end += 2
                    self._discard = None
                    break
                end += 1
        self._discarded += end - position
        if self._discarded >= _MAX_DISCARD:
            self._discard = None
        return end - position

    def _in_paste(self, position: int, events: list[Event]) -> int | None:
        assert self._paste is not None
        buffer = self._buffer
        found = buffer.find(_PASTE_END, position)
        # Without the end marker, keep what could be the start of one.
        end = found if found >= 0 else len(buffer) - len(_PASTE_END) + 1
        if end > position:
            room = MAX_PASTE - len(self._paste)
            self._paste += buffer[position : min(end, position + room)]
        if found >= 0:
            self._end_paste(events)
            return found + len(_PASTE_END) - position
        return end - position if end > position else None

    def _end_paste(self, events: list[Event]) -> None:
        assert self._paste is not None
        text = self._paste.decode("utf-8", "replace")
        self._paste = None
        events.append(PasteEvent(text.replace("\r\n", "\n").replace("\r", "\n")))
