"""The messages between the browser process and an engine process (ADR 0021).

A message is eight bytes of header (the length of the JSON and of the raw
bytes, both big-endian), a UTF-8 JSON object with a ``type``, and the raw
bytes its fields refer to (long strings and the cells of a frame among them).
Never ``pickle``. Every type is in
:data:`TO_ENGINE` or :data:`FROM_ENGINE` with the shape of its fields, and
:class:`MessageReader` refuses anything else with a :class:`MessageError`,
before it has allocated more than the limits in the header allow.

The browser process imports this module, so it uses only the standard library.
"""

from __future__ import annotations

import json
import struct
from typing import Any

from ._api import MAX_PIXELS, MAX_TEXT, MAX_URL, METHODS
from ._schema import (
    Blob,
    Bool,
    Bytes,
    Check,
    Choice,
    Float,
    Int,
    List,
    MessageError,
    Null,
    Obj,
    Opt,
    Str,
    Tup,
)

__all__ = [
    "FROM_ENGINE",
    "MAX_BLOB",
    "MAX_ENGINE_JSON",
    "MAX_ENGINE_VALUES",
    "MAX_JSON",
    "TO_ENGINE",
    "MessageError",
    "MessageReader",
    "encode",
]

HEADER = struct.Struct(">II")
MAX_JSON = 128 * 1024 * 1024  # to the engine
# From the engine, which is not trusted. JSON can take thirty times its size in
# memory, so both its bytes and the values in it are bounded.
MAX_ENGINE_JSON = 4 * 1024 * 1024
MAX_ENGINE_VALUES = 300_000
MAX_BLOB = MAX_PIXELS * 4 + 64 * 1024 * 1024

# A font file, the same limit as the font code's own.
MAX_FONT = 64 * 1024 * 1024
# A subresource (a picture, a style sheet).
MAX_RESOURCE = 256 * 1024 * 1024
MAX_FONT_FACES = 100_000

_ID = Int(0, 2**53)
_URL = Str(MAX_URL)
_ERROR = Str(10_000)

_HEADERS = List(Tup(Str(10_000), Str(1_000_000)), 10_000)

# The system fonts: faces in the order the matcher ranks them, the files they
# are in (by number, never by path) and their coverage tables.
FONTS = Obj(
    {
        "files": Int(0, MAX_FONT_FACES),
        "tables": List(Tup(Bytes(MAX_FONT), Bytes(MAX_FONT)), MAX_FONT_FACES),
        "faces": List(
            Obj(
                {
                    "family": Str(10_000),
                    "weight": Int(-(2**31), 2**31),
                    "width": Int(-(2**31), 2**31),
                    "style": Choice("normal", "italic", "oblique"),
                    "file": Int(0, MAX_FONT_FACES),
                    "index": Int(0, MAX_FONT_FACES),
                    "names": List(Str(10_000), 8),
                    "coverage": Opt(Int(0, MAX_FONT_FACES)),
                }
            ),
            MAX_FONT_FACES,
        ),
    }
)

_REPORT = Obj(
    {
        "platform": Str(100),
        "sufficient": Bool(),
        "no_new_privs": Bool(),
        "landlock_abi": Opt(Int(0, 1000)),
        "landlock_handled": List(Str(100), 1000),
        "landlock_missing": List(Str(100), 1000),
        "seccomp": Bool(),
        "seccomp_arch": Opt(Str(100)),
        "limits": List(Tup(Str(100), Int(-1, 2**64), Int(-1, 2**64)), 100),
        "not_applied": List(Tup(Str(100), Str(1000)), 100),
    }
)


class _Call(Check):
    """``call``: the arguments must fit the method."""

    def _shape(self, value: Any) -> Obj:
        if not isinstance(value, dict):
            raise MessageError("expected an object")
        method = value.get("method")
        if type(method) is not str or method not in METHODS:
            raise MessageError("unknown method")
        return Obj(
            {
                "type": Choice("call"),
                "id": _ID,
                "method": Str(100),
                "args": METHODS[method].arguments(),
            }
        )

    def enc(self, value: Any, blob: Blob) -> Any:
        return self._shape(value).enc(value, blob)

    def dec(self, value: Any, blob: Blob) -> Any:
        return self._shape(value).dec(value, blob)


class _Result(Check):
    """``result``: the value must fit the method it answers."""

    def _shape(self, value: Any) -> Obj:
        if not isinstance(value, dict):
            raise MessageError("expected an object")
        method = value.get("method")
        ok = value.get("ok")
        if method == "open" or ok is False:
            check: Check = Null()
        elif type(method) is str and method in METHODS:
            check = METHODS[method].result
        else:
            raise MessageError("unknown method")
        return Obj(
            {
                "type": Choice("result"),
                "id": _ID,
                "method": Str(100),
                "ok": Bool(),
                "value": check,
                "error": Opt(_ERROR),
                "cancelled": Bool(),
                "memory": Bool(),
            }
        )

    def enc(self, value: Any, blob: Blob) -> Any:
        return self._shape(value).enc(value, blob)

    def dec(self, value: Any, blob: Blob) -> Any:
        return self._shape(value).dec(value, blob)


def _message(message_type: str, /, **fields: Check) -> Obj:
    return Obj({"type": Choice(message_type), **fields})


TO_ENGINE: dict[str, Check] = {
    "init": _message("init", fonts=Opt(FONTS), memory_limit=Opt(Int(1, 2**62))),
    "open": _message(
        "open",
        id=_ID,
        url=_URL,
        status=Int(0, 999),
        headers=_HEADERS,
        width=Float(1.0, 1e6),
        height=Float(1.0, 1e6),
        color_scheme=Choice("light", "dark"),
    ),
    "body": _message("body", data=Bytes(MAX_RESOURCE)),
    "body_end": _message("body_end"),
    "call": _Call(),
    "response": _message(
        "response",
        id=_ID,
        kind=Choice(
            "resource",
            "resource_text",
            "tuple",
            "bytes",
            "str",
            "none",
            "pending",
            "error",
        ),
        data=Opt(Bytes(MAX_RESOURCE)),
        content_type=Opt(Str(1_000_000)),
        error=Opt(_ERROR),
    ),
    "font": _message("font", id=_ID, data=Opt(Bytes(MAX_FONT)), error=Opt(_ERROR)),
    "cancel": _message("cancel", id=_ID),
    "quit": _message("quit"),
}

FROM_ENGINE: dict[str, Check] = {
    "ready": _message("ready", report=_REPORT),
    "result": _Result(),
    "fetch": _message("fetch", id=_ID, url=_URL),
    "font": _message("font", id=_ID, file=Int(0, MAX_FONT_FACES)),
    "progress": _message(
        "progress",
        phase=Choice("start", "step", "end"),
        work=Str(100),
        work_id=_ID,
        parent=Opt(_ID),
        resource=Opt(Str(4096)),
        done=Opt(Int(0, 2**62)),
        total=Opt(Int(0, 2**62)),
        elapsed=Float(0.0, 1e9),
        error=Opt(_ERROR),
        cached=Bool(),
    ),
    "error": _message("error", text=Str(MAX_TEXT)),
}


def encode(table: dict[str, Check], message: dict[str, Any]) -> bytes:
    """``message`` as bytes, after checking it against ``table``."""
    kind = message.get("type")
    check = table.get(kind) if type(kind) is str else None
    if check is None:
        raise MessageError(f"unknown message type {kind!r}")
    blob = Blob()
    body = check.enc(message, blob)
    try:
        text = json.dumps(
            body, ensure_ascii=False, allow_nan=False, separators=(",", ":")
        ).encode("utf-8", "surrogatepass")
    except (ValueError, TypeError, RecursionError) as error:
        raise MessageError(str(error)) from None
    if table is FROM_ENGINE:
        too_large = len(text) > MAX_ENGINE_JSON or _values(text) > MAX_ENGINE_VALUES
    else:
        too_large = len(text) > MAX_JSON
    if too_large or blob.offset > MAX_BLOB:
        raise MessageError("message too large")
    return b"".join((HEADER.pack(len(text), blob.offset), text, *blob.parts))


def _values(text: bytes) -> int:
    """At least the number of values in ``text``: each one follows one of these."""
    return text.count(b",") + text.count(b"[") + text.count(b"{")


def _refuse_constant(name: str) -> Any:
    raise MessageError(f"{name} is not allowed")


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise MessageError("a key twice")
    return result


class MessageReader:
    """Turns bytes, however they are cut, into checked messages.

    ``max_json`` and ``max_blob`` bound the lengths a header may announce. A
    header over them is refused before any of the message is kept, so what is
    buffered never exceeds them by more than one piece that was fed. Messages
    of the :data:`FROM_ENGINE` table have the engine's smaller limit on JSON
    and a limit on the number of values in it.
    """

    def __init__(
        self,
        table: dict[str, Check],
        *,
        max_json: int | None = None,
        max_blob: int = MAX_BLOB,
    ) -> None:
        self.table = table
        self.max_values = MAX_ENGINE_VALUES if table is FROM_ENGINE else None
        if max_json is None:
            max_json = MAX_ENGINE_JSON if table is FROM_ENGINE else MAX_JSON
        self.max_json = max_json
        self.max_blob = max_blob
        self._buffer = bytearray()
        self._lengths: tuple[int, int] | None = None

    @property
    def buffered(self) -> int:
        return len(self._buffer)

    def feed(self, data: bytes) -> list[dict[str, Any]]:
        """The messages that ``data`` completes."""
        self._buffer += data
        messages: list[dict[str, Any]] = []
        while True:
            message = self._next()
            if message is None:
                return messages
            messages.append(message)

    def _next(self) -> dict[str, Any] | None:
        buffer = self._buffer
        if self._lengths is None:
            if len(buffer) < HEADER.size:
                return None
            json_length, blob_length = HEADER.unpack_from(buffer)
            if not 0 < json_length <= self.max_json or blob_length > self.max_blob:
                raise MessageError(
                    f"a message of {json_length} and {blob_length} bytes"
                )
            self._lengths = (json_length, blob_length)
        json_length, blob_length = self._lengths
        end = HEADER.size + json_length + blob_length
        if len(buffer) < end:
            return None
        start = HEADER.size + json_length
        with memoryview(buffer) as view:
            text = bytes(view[HEADER.size : start])
        # The buffer itself becomes the message's bytes, so that a large one
        # is not held twice; what follows it starts a new buffer.
        self._buffer = buffer[end:]
        del buffer[end:]
        del buffer[:start]
        data = buffer
        self._lengths = None
        return self._decode(text, data)

    def _decode(self, text: bytes, data: bytearray) -> dict[str, Any]:
        if self.max_values is not None and _values(text) > self.max_values:
            raise MessageError("too many values")
        try:
            body = json.loads(
                text.decode("utf-8", "surrogatepass"),
                parse_constant=_refuse_constant,
                object_pairs_hook=_unique,
            )
        except MessageError:
            raise
        except (ValueError, RecursionError) as error:
            raise MessageError(f"bad JSON: {type(error).__name__}") from None
        if not isinstance(body, dict):
            raise MessageError("a message is an object")
        kind = body.get("type")
        check = self.table.get(kind) if type(kind) is str else None
        if check is None:
            raise MessageError("unknown message type")
        blob = Blob(data)
        try:
            message = check.dec(body, blob)
            blob.finish()
        except MessageError:
            raise
        except Exception as error:  # noqa: BLE001 - nothing else may pass
            raise MessageError(f"bad message: {type(error).__name__}") from None
        return message
