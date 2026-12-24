"""Wayland wire-format marshalling, unmarshalling and message validation."""

from __future__ import annotations

import os
import struct
from collections import deque
from collections.abc import Sequence
from typing import Any

from ._protocol import Arg, Message

__all__ = [
    "HEADER_SIZE",
    "HEADER_STRUCT",
    "ProtocolError",
    "ReceivedFd",
    "WaylandError",
    "marshal_message",
    "pack_header",
    "unmarshal_message",
    "unpack_header",
]

HEADER_SIZE = 8
HEADER_STRUCT = struct.Struct("=II")
_INT32 = struct.Struct("=i")
_UINT32 = struct.Struct("=I")

_INT32_MIN = -(1 << 31)
_INT32_MAX = (1 << 31) - 1
_UINT32_MAX = (1 << 32) - 1
_MAX_MESSAGE_SIZE = 0xFFFF


class WaylandError(Exception):
    """Base error for the Wayland client layer."""


class ProtocolError(WaylandError):
    """Invalid wire message or protocol violation."""


class ReceivedFd:
    """A file descriptor received via ``SCM_RIGHTS``.

    Call :meth:`take` to transfer ownership of the raw integer descriptor to the
    caller, or use ``with fd_obj as fd:`` to borrow it for a block. Otherwise
    :class:`Connection` closes it after the event callback returns.
    """

    __slots__ = ("_fd",)

    def __init__(self, fd: int) -> None:
        self._fd: int | None = fd

    @property
    def closed(self) -> bool:
        return self._fd is None

    def fileno(self) -> int:
        if self._fd is None:
            raise ValueError("file descriptor already taken or closed")
        return self._fd

    def take(self) -> int:
        if self._fd is None:
            raise ValueError("file descriptor already taken or closed")
        fd = self._fd
        self._fd = None
        return fd

    def close(self) -> None:
        if self._fd is not None:
            fd = self._fd
            self._fd = None
            os.close(fd)

    def __enter__(self) -> int:
        return self.fileno()

    def __exit__(self, *exc: object) -> None:
        self.close()

    def __repr__(self) -> str:
        state = "closed" if self._fd is None else f"fd={self._fd}"
        return f"ReceivedFd({state})"


def pack_header(object_id: int, opcode: int, size: int) -> bytes:
    """Encode an 8-byte Wayland message header."""
    if not (0 <= object_id <= _UINT32_MAX):
        raise ProtocolError(f"object id out of range: {object_id}")
    if not (0 <= opcode <= 0xFFFF):
        raise ProtocolError(f"opcode out of range: {opcode}")
    if size < HEADER_SIZE or size > _MAX_MESSAGE_SIZE or size % 4 != 0:
        raise ProtocolError(f"invalid message size: {size}")
    return HEADER_STRUCT.pack(object_id, (size << 16) | opcode)


def unpack_header(
    buf: bytes | bytearray | memoryview, offset: int = 0
) -> tuple[int, int, int]:
    """Decode ``(object_id, opcode, size)`` from an 8-byte header."""
    object_id, word = HEADER_STRUCT.unpack_from(buf, offset)
    size = word >> 16
    opcode = word & 0xFFFF
    if size < HEADER_SIZE or size % 4 != 0:
        raise ProtocolError(
            f"invalid message size {size} for object {object_id} opcode {opcode}"
        )
    return object_id, opcode, size


def _pack_string(value: str | None, arg: Arg) -> bytes:
    if value is None:
        if not arg.allow_null:
            raise ProtocolError(f"null string for non-nullable argument {arg.name!r}")
        return _UINT32.pack(0)
    if "\x00" in value:
        raise ProtocolError(f"embedded NUL in string argument {arg.name!r}")
    raw = value.encode("utf-8") + b"\x00"
    pad = (-len(raw)) % 4
    return _UINT32.pack(len(raw)) + raw + (b"\x00" * pad)


def _pack_array(value: bytes | bytearray | memoryview) -> bytes:
    raw = bytes(value)
    pad = (-len(raw)) % 4
    return _UINT32.pack(len(raw)) + raw + (b"\x00" * pad)


def _pack_int32(value: int, name: str) -> bytes:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ProtocolError(f"expected int for {name!r}, got {type(value).__name__}")
    if not (_INT32_MIN <= value <= _INT32_MAX):
        raise ProtocolError(f"int32 out of range for {name!r}: {value}")
    return _INT32.pack(value)


def _pack_uint32(value: int, name: str) -> bytes:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ProtocolError(f"expected uint for {name!r}, got {type(value).__name__}")
    if not (0 <= value <= _UINT32_MAX):
        raise ProtocolError(f"uint32 out of range for {name!r}: {value}")
    return _UINT32.pack(value)


def marshal_message(
    object_id: int, msg: Message, args: Sequence[Any]
) -> tuple[bytes, tuple[int, ...]]:
    """Serialize ``msg`` with ``args`` into ``(wire_bytes, fds)``."""
    if len(args) != len(msg.args):
        raise ProtocolError(
            f"{msg.name} expects {len(msg.args)} arguments, got {len(args)}"
        )

    parts: list[bytes] = []
    fds: list[int] = []
    for arg, val in zip(msg.args, args, strict=True):
        kind = arg.type
        if kind == "int":
            parts.append(_pack_int32(val, arg.name))
        elif kind == "uint":
            parts.append(_pack_uint32(val, arg.name))
        elif kind == "fixed":
            if isinstance(val, bool) or not isinstance(val, (int, float)):
                raise ProtocolError(
                    f"expected fixed number for {arg.name!r}, got {type(val).__name__}"
                )
            scaled = round(val * 256)
            if not (_INT32_MIN <= scaled <= _INT32_MAX):
                raise ProtocolError(f"fixed out of range for {arg.name!r}: {val}")
            parts.append(_INT32.pack(scaled))
        elif kind == "string":
            if val is not None and not isinstance(val, str):
                raise ProtocolError(
                    f"expected str or None for {arg.name!r}, got {type(val).__name__}"
                )
            parts.append(_pack_string(val, arg))
        elif kind == "object":
            if val is None:
                if not arg.allow_null:
                    raise ProtocolError(
                        f"null object for non-nullable argument {arg.name!r}"
                    )
                parts.append(_UINT32.pack(0))
            else:
                if not isinstance(val, int) or isinstance(val, bool) or val == 0:
                    raise ProtocolError(f"invalid object id for {arg.name!r}: {val!r}")
                parts.append(_pack_uint32(val, arg.name))
        elif kind == "new_id":
            if arg.interface is not None:
                if not isinstance(val, int) or isinstance(val, bool) or val == 0:
                    raise ProtocolError(f"invalid new_id for {arg.name!r}: {val!r}")
                parts.append(_pack_uint32(val, arg.name))
            else:
                if not isinstance(val, tuple) or len(val) != 3:
                    raise ProtocolError(
                        f"untyped new_id {arg.name!r} expects (interface, version, id)"
                    )
                iface_name, version, new_oid = val
                if not isinstance(iface_name, str) or not iface_name:
                    raise ProtocolError(
                        f"invalid interface name in untyped new_id: {iface_name!r}"
                    )
                parts.append(_pack_string(iface_name, Arg(arg.name, "string")))
                parts.append(_pack_uint32(version, "version"))
                if (
                    not isinstance(new_oid, int)
                    or isinstance(new_oid, bool)
                    or new_oid == 0
                ):
                    raise ProtocolError(f"invalid new_id value: {new_oid!r}")
                parts.append(_pack_uint32(new_oid, arg.name))
        elif kind == "array":
            if not isinstance(val, (bytes, bytearray, memoryview)):
                raise ProtocolError(
                    f"expected bytes-like for array {arg.name!r}, "
                    f"got {type(val).__name__}"
                )
            parts.append(_pack_array(val))
        elif kind == "fd":
            fd = val.fileno() if hasattr(val, "fileno") else val
            if isinstance(fd, bool) or not isinstance(fd, int) or fd < 0:
                raise ProtocolError(f"invalid fd for {arg.name!r}: {val!r}")
            fds.append(fd)
        else:
            raise ProtocolError(f"unsupported argument type {kind!r}")

    payload = b"".join(parts)
    header = pack_header(object_id, msg.opcode, HEADER_SIZE + len(payload))
    return header + payload, tuple(fds)


def _unpack_string(body: memoryview, offset: int, arg: Arg) -> tuple[str | None, int]:
    if offset + 4 > len(body):
        raise ProtocolError(f"truncated string length for {arg.name!r}")
    (length,) = _UINT32.unpack_from(body, offset)
    offset += 4
    if length == 0:
        if not arg.allow_null:
            raise ProtocolError(f"null string for non-nullable argument {arg.name!r}")
        return None, offset
    padded = (length + 3) & ~3
    if padded > len(body) - offset:
        raise ProtocolError(
            f"string length {length} exceeds message body for {arg.name!r}"
        )
    if body[offset + length - 1] != 0:
        raise ProtocolError(f"string missing NUL terminator for {arg.name!r}")
    try:
        text = bytes(body[offset : offset + length - 1]).decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ProtocolError(f"invalid UTF-8 in string {arg.name!r}: {exc}") from exc
    return text, offset + padded


def _unpack_array(body: memoryview, offset: int, arg: Arg) -> tuple[bytes, int]:
    if offset + 4 > len(body):
        raise ProtocolError(f"truncated array length for {arg.name!r}")
    (length,) = _UINT32.unpack_from(body, offset)
    offset += 4
    padded = (length + 3) & ~3
    if padded > len(body) - offset:
        raise ProtocolError(
            f"array length {length} exceeds message body for {arg.name!r}"
        )
    return bytes(body[offset : offset + length]), offset + padded


def unmarshal_message(
    msg: Message, body: bytes | bytearray | memoryview, fds: deque[int]
) -> tuple[tuple[Any, ...], tuple[ReceivedFd, ...]]:
    """Decode and validate ``msg`` arguments from ``body`` and ``fds``.

    Returns ``(decoded_args, received_fds)``. Raises :class:`ProtocolError` on
    any size mismatch, missing fd, invalid string, or nullability violation.
    """
    if len(fds) < msg.fd_count:
        raise ProtocolError(
            f"{msg.name} requires {msg.fd_count} fd(s), only {len(fds)} available"
        )

    view = memoryview(body)
    offset = 0
    end = len(view)
    values: list[Any] = []
    taken_fds: list[ReceivedFd] = []

    try:
        for arg in msg.args:
            kind = arg.type
            if kind == "int":
                if offset + 4 > end:
                    raise ProtocolError(f"truncated int argument {arg.name!r}")
                values.append(_INT32.unpack_from(view, offset)[0])
                offset += 4
            elif kind == "uint":
                if offset + 4 > end:
                    raise ProtocolError(f"truncated uint argument {arg.name!r}")
                values.append(_UINT32.unpack_from(view, offset)[0])
                offset += 4
            elif kind == "fixed":
                if offset + 4 > end:
                    raise ProtocolError(f"truncated fixed argument {arg.name!r}")
                values.append(_INT32.unpack_from(view, offset)[0] / 256.0)
                offset += 4
            elif kind == "string":
                text, offset = _unpack_string(view, offset, arg)
                values.append(text)
            elif kind == "object":
                if offset + 4 > end:
                    raise ProtocolError(f"truncated object argument {arg.name!r}")
                (oid,) = _UINT32.unpack_from(view, offset)
                offset += 4
                if oid == 0:
                    if not arg.allow_null:
                        raise ProtocolError(
                            f"null object for non-nullable argument {arg.name!r}"
                        )
                    values.append(None)
                else:
                    values.append(oid)
            elif kind == "new_id":
                if arg.interface is not None:
                    if offset + 4 > end:
                        raise ProtocolError(f"truncated new_id argument {arg.name!r}")
                    (new_oid,) = _UINT32.unpack_from(view, offset)
                    offset += 4
                    if new_oid == 0:
                        raise ProtocolError(f"zero new_id for argument {arg.name!r}")
                    values.append(new_oid)
                else:
                    iface_name, offset = _unpack_string(
                        view, offset, Arg(arg.name, "string")
                    )
                    if offset + 8 > end:
                        raise ProtocolError(
                            f"truncated untyped new_id argument {arg.name!r}"
                        )
                    (version,) = _UINT32.unpack_from(view, offset)
                    (new_oid,) = _UINT32.unpack_from(view, offset + 4)
                    offset += 8
                    if not iface_name or new_oid == 0:
                        raise ProtocolError(
                            f"invalid untyped new_id for argument {arg.name!r}"
                        )
                    values.append((iface_name, version, new_oid))
            elif kind == "array":
                arr, offset = _unpack_array(view, offset, arg)
                values.append(arr)
            elif kind == "fd":
                fd_box = ReceivedFd(fds.popleft())
                taken_fds.append(fd_box)
                values.append(fd_box)
            else:
                raise ProtocolError(f"unsupported argument type {kind!r}")

        if offset != end:
            raise ProtocolError(
                f"size mismatch in {msg.name}: consumed {offset} of {end} bytes"
            )
    except Exception:
        for fd_box in taken_fds:
            fd_box.close()
        raise

    return tuple(values), tuple(taken_fds)
