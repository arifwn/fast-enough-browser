"""``internalBinding('stdio')``: writing text to ``runtime.stdout`` and
``runtime.stderr`` (a lone surrogate as U+FFFD), and what is known of the
streams.
"""

from __future__ import annotations

import errno
import os
import re
from typing import TYPE_CHECKING, Any

import fastenough.js.api as js

if TYPE_CHECKING:
    from fastenough.js.node.runtime import Runtime

__all__ = ["create"]

_SURROGATE = re.compile("[\ud800-\udfff]")


def _text(value: str) -> str:
    # A pair of surrogates is one code point; a lone one is U+FFFD.
    if _SURROGATE.search(value) is None:
        return value
    return value.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")


def create(runtime: Runtime) -> js.Object:
    realm = runtime.realm
    binding: Any = realm.evaluate_script("({})")

    def stream(fd: Any) -> Any:
        if fd == 1:
            return runtime.stdout
        return runtime.stderr if fd == 2 else runtime.stdin

    def flush(fd: Any) -> None:
        try:
            stream(fd).flush()
        except (OSError, ValueError):
            pass

    def write(fd: Any, text: Any) -> None:
        # Node writes at once (synchronously, on a pipe too): flushed here, so
        # the text comes before what the program writes to the fd itself or a
        # child writes, and shows during a busy loop or a kill.
        target = stream(fd)
        try:
            try:
                target.write(_text(text))
            except UnicodeEncodeError:  # a stream that is not UTF-8
                encoding = getattr(target, "encoding", None) or "utf-8"
                target.write(_text(text).encode(encoding, "replace").decode(encoding))
            target.flush()
        except BrokenPipeError:
            raise js.ThrowError(_broken_pipe(target)) from None
        except (OSError, ValueError):
            pass

    def _broken_pipe(target: Any) -> js.Object:
        """Node's ``write EPIPE`` when the reader is gone (it ends a program
        that does not handle it). What is still buffered can never be written:
        the fd goes to ``/dev/null`` so that nothing tries again at the exit.
        """
        try:
            null = os.open(os.devnull, os.O_WRONLY)
            try:
                os.dup2(null, target.fileno())
            finally:
                os.close(null)
        except (OSError, ValueError, AttributeError):
            pass
        from .stream_wrap import system_error

        return system_error(runtime, errno.EPIPE, "write")

    def is_tty(fd: Any) -> bool:
        try:
            return bool(stream(fd).isatty())
        except (AttributeError, OSError, ValueError):
            return False

    def size(fd: Any) -> Any:
        try:
            found = os.get_terminal_size(stream(fd).fileno())
        except (AttributeError, OSError, ValueError):
            return js.Undefined
        return float(found.columns)

    for name, fn, length in (
        ("write", write, 2),
        ("flush", flush, 1),
        ("isTTY", is_tty, 1),
        ("columns", size, 1),
    ):
        binding.set(name, realm.host_function(fn, name, length))
    binding.set("env", realm.host_function(lambda key: runtime.env.get(key), "env", 1))
    return binding
