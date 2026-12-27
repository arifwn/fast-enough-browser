"""The URI functions (``sec-uri-handling-functions``) and Annex B's
``escape`` and ``unescape`` (``sec-additional-properties-of-the-global-object``).

They are loops over a string, so they charge the step budget as they go.
"""

from __future__ import annotations

import string
from typing import Any

from fastenough.js.api.strings import to_code_units
from fastenough.js.python.runtime import conversions
from fastenough.js.python.runtime.errors import throw_uri_error
from fastenough.js.python.runtime.functions import arg
from fastenough.js.python.runtime.strings import check_string_length
from fastenough.js.python.runtime.surrounding import current_agent

from ._install import method

#: Characters between two charges of the budget.
_CHUNK = 4096
_HEX = frozenset(string.hexdigits)
_ALNUM = string.ascii_letters + string.digits
_UNRESERVED = _ALNUM + "-_.!~*'()"
_RESERVED = ";/?:@&=+$,#"
_ESCAPE_SAFE = frozenset(_ALNUM + "@*_+-./")


def _encode(text: str, unescaped: str) -> str:
    """``Encode`` (``sec-encode``)."""
    safe = frozenset(unescaped)
    agent = current_agent()
    result: list[str] = []
    size = k = 0
    length = len(text)
    check = _CHUNK
    while k < length:
        if k >= check:
            agent.charge(_CHUNK)
            check_string_length(size)
            check = k + _CHUNK
        char = text[k]
        if char in safe:
            piece = char
        else:
            code = ord(char)
            if 0xD800 <= code <= 0xDFFF:
                low = text[k + 1] if k + 1 < length else ""
                if code >= 0xDC00 or not "\udc00" <= low <= "\udfff":
                    raise throw_uri_error("URI malformed")
                code = 0x10000 + ((code - 0xD800) << 10) + (ord(low) - 0xDC00)
                k += 1
            piece = "".join(f"%{byte:02X}" for byte in chr(code).encode())
        result.append(piece)
        size += len(piece)
        k += 1
    check_string_length(size)
    return "".join(result)


def _octet(text: str, k: int) -> int:
    """The byte of the escape at ``k``."""
    digits = text[k + 1 : k + 3]
    if text[k : k + 1] != "%" or len(digits) != 2 or not _HEX.issuperset(digits):
        raise throw_uri_error("URI malformed")
    return int(digits, 16)


def _decode(text: str, preserved: str) -> str:
    """``Decode`` (``sec-decode``)."""
    agent = current_agent()
    result: list[str] = []
    k = 0
    length = len(text)
    check = _CHUNK
    while k < length:
        if k >= check:
            agent.charge(_CHUNK)
            check = k + _CHUNK
        start = text.find("%", k, check)
        if start < 0:
            end = min(check, length)
            result.append(text[k:end])
            k = end
            continue
        result.append(text[k:start])
        k = start
        byte = _octet(text, k)
        k += 3
        if byte < 0x80:
            char = chr(byte)
            result.append(text[start:k] if char in preserved else char)
            continue
        count = 8 - (byte ^ 0xFF).bit_length()  # the leading one bits
        if not 2 <= count <= 4:
            raise throw_uri_error("URI malformed")
        octets = [byte]
        for _ in range(count - 1):
            octets.append(_octet(text, k))
            k += 3
        try:
            char = bytes(octets).decode()  # strict: no overlongs or surrogates
        except UnicodeDecodeError:
            raise throw_uri_error("URI malformed") from None
        result.append(to_code_units(char))
    return "".join(result)


def encode_uri(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-encodeuri-uri``."""
    text = yield conversions.to_string(arg(args, 0))
    return _encode(text, _UNRESERVED + _RESERVED)


def encode_uri_component(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-encodeuricomponent-uricomponent``."""
    text = yield conversions.to_string(arg(args, 0))
    return _encode(text, _UNRESERVED)


def decode_uri(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-decodeuri-encodeduri``."""
    text = yield conversions.to_string(arg(args, 0))
    return _decode(text, _RESERVED)


def decode_uri_component(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-decodeuricomponent-encodeduricomponent``."""
    text = yield conversions.to_string(arg(args, 0))
    return _decode(text, "")


def escape(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-escape-string``."""
    text = yield conversions.to_string(arg(args, 0))
    agent = current_agent()
    result: list[str] = []
    size = 0
    for start in range(0, len(text), _CHUNK):
        if start:
            agent.charge(_CHUNK)
            check_string_length(size)
        for char in text[start : start + _CHUNK]:
            if char not in _ESCAPE_SAFE:
                code = ord(char)
                char = f"%{code:02X}" if code < 256 else f"%u{code:04X}"
            result.append(char)
            size += len(char)
    check_string_length(size)
    return "".join(result)


def unescape(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-unescape-string``."""
    text = yield conversions.to_string(arg(args, 0))
    agent = current_agent()
    result: list[str] = []
    k = 0
    length = len(text)
    check = _CHUNK
    while k < length:
        if k >= check:
            agent.charge(_CHUNK)
            check = k + _CHUNK
        char = text[k]
        if char == "%":
            four = text[k + 2 : k + 6]
            two = text[k + 1 : k + 3]
            if text[k + 1 : k + 2] == "u" and len(four) == 4 and _HEX.issuperset(four):
                char = chr(int(four, 16))
                k += 5
            elif len(two) == 2 and _HEX.issuperset(two):
                char = chr(int(two, 16))
                k += 2
        result.append(char)
        k += 1
    return "".join(result)


def install(realm: Any) -> None:
    global_object = realm.global_object
    for name, behaviour in (
        ("decodeURI", decode_uri),
        ("decodeURIComponent", decode_uri_component),
        ("encodeURI", encode_uri),
        ("encodeURIComponent", encode_uri_component),
        ("escape", escape),
        ("unescape", unescape),
    ):
        method(realm, global_object, name, behaviour, 1)
