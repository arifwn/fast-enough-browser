"""Node's system errors for bindings: what an ``OSError`` becomes in JS.

Node reports a failed system call as an ``Error`` whose message is
``CODE: description, syscall 'path'`` and whose enumerable own properties
are ``errno`` (negative, as libuv gives it), ``code``, ``syscall`` and, when
given, ``path`` and ``dest``. The descriptions are libuv's
(``uv_strerror``), not the C library's: add a code to ``_MESSAGES`` when a
binding can meet it.
"""

from __future__ import annotations

import errno as errno_codes
from typing import TYPE_CHECKING, Any

import fastenough.js.api as js

if TYPE_CHECKING:
    from .runtime import Runtime

__all__ = ["system_error", "throw_system_error"]

#: libuv's descriptions, by errno name.
_MESSAGES = {
    "E2BIG": "argument list too long",
    "EACCES": "permission denied",
    "EADDRINUSE": "address already in use",
    "EAGAIN": "resource temporarily unavailable",
    "EBADF": "bad file descriptor",
    "EBUSY": "resource busy or locked",
    "ECONNREFUSED": "connection refused",
    "ECONNRESET": "connection reset by peer",
    "EEXIST": "file already exists",
    "EFBIG": "file too large",
    "EINVAL": "invalid argument",
    "EIO": "i/o error",
    "EISDIR": "illegal operation on a directory",
    "ELOOP": "too many symbolic links encountered",
    "EMFILE": "too many open files",
    "ENAMETOOLONG": "name too long",
    "ENOENT": "no such file or directory",
    "ENOSPC": "no space left on device",
    "ENOTDIR": "not a directory",
    "ENOTEMPTY": "directory not empty",
    "ENOTSUP": "operation not supported on socket",
    "EPERM": "operation not permitted",
    "EPIPE": "broken pipe",
    "EROFS": "read-only file system",
    "ESPIPE": "invalid seek",
    "ETIMEDOUT": "connection timed out",
    "EXDEV": "cross-device link not permitted",
}


def system_error(
    runtime: Runtime,
    error: OSError,
    syscall: str,
    path: str | None = None,
    dest: str | None = None,
) -> js.Object:
    """The JS ``Error`` Node makes for ``error`` from ``syscall``."""
    number = error.errno or 0
    code = errno_codes.errorcode.get(number, "UNKNOWN")
    description = _MESSAGES.get(code, (error.strerror or "unknown error").lower())
    message = f"{code}: {description}, {syscall}"
    if path is not None:
        message += f" '{path}'"
        if dest is not None:
            message += f" -> '{dest}'"
    realm = runtime.realm
    value = realm.global_object.get("Error").construct(message)
    value.set("errno", float(-number))
    value.set("code", code)
    value.set("syscall", syscall)
    if path is not None:
        value.set("path", path)
    if dest is not None:
        value.set("dest", dest)
    return value


def throw_system_error(
    runtime: Runtime,
    error: OSError,
    syscall: str,
    path: str | None = None,
    dest: str | None = None,
) -> Any:
    """Raise :func:`system_error` into JS from a host function."""
    raise js.ThrowError(system_error(runtime, error, syscall, path, dest))
