"""``internalBinding('stream_wrap')``: a pipe, FIFO, socket or terminal file
descriptor, read and written without blocking on the event loop.

JS (``lib/internal/stream_base.js``) holds a handle number. A descriptor is
watched only while JS wants data or a write is unfinished, so a paused stream
stops reading and lets the program end. No host function here calls JS: what
is finished at once is returned, the rest arrives from the loop's poll phase.
"""

from __future__ import annotations

import atexit
import errno as errno_codes
import itertools
import os
import selectors
import socket
import stat
from collections import deque
from typing import TYPE_CHECKING, Any

import fastenough.js.api as js

if TYPE_CHECKING:
    from fastenough.js.node.runtime import Runtime

__all__ = ["create", "system_error", "write_at_once"]

_CHUNK = 65536

#: Descriptors this process made non-blocking that others may share (the
#: standard ones): put back at the end, or a shell would be left with them.
_made_non_blocking: set[int] = set()


def _restore_blocking() -> None:
    for fd in list(_made_non_blocking):
        _make_blocking(fd)


def _make_blocking(fd: int) -> None:
    _made_non_blocking.discard(fd)
    try:
        os.set_blocking(fd, True)
    except OSError:
        pass


atexit.register(_restore_blocking)


def system_error(runtime: Runtime, number: int, syscall: str) -> js.Object:
    """The error Node gives for a stream's system call: ``write EPIPE``."""
    code = errno_codes.errorcode.get(number, "UNKNOWN")
    value = runtime.realm.global_object.get("Error").construct(f"{syscall} {code}")
    value.set("errno", float(-number))
    value.set("code", code)
    value.set("syscall", syscall)
    return value


def write_at_once(runtime: Runtime) -> None:
    """What is written shows now, as in Node, from the time the program waits
    for something outside it: a pipe would hold a block of output back.
    """
    for stream in (runtime.stdout, runtime.stderr):
        try:
            reconfigure = getattr(stream, "reconfigure", None)
            if reconfigure is not None:
                reconfigure(line_buffering=True, write_through=True)
            stream.flush()
        except (OSError, ValueError):
            pass


class _Handle:
    def __init__(self, fd: int, shared: bool) -> None:
        self.fd = fd
        #: Whether other descriptors share the open file (a dup of 0, 1 or 2).
        self.shared = shared
        self.ref = True
        self.on_read: Any = None
        self.writes: deque[list[Any]] = deque()  # [memoryview, done]
        self.watch: Any = None
        self.prepared = False


def create(runtime: Runtime) -> js.Object:
    realm = runtime.realm
    loop = runtime.loop
    binding: Any = realm.evaluate_script("({})")
    handles: dict[int, _Handle] = {}
    numbers = itertools.count(1)

    def std_fd(fd: int) -> int | None:
        stream = (runtime.stdin, runtime.stdout, runtime.stderr)[fd]
        try:
            return int(stream.fileno())
        except (AttributeError, OSError, ValueError):
            return None

    def kind(fd: Any) -> str:
        """``"tty"``, ``"pipe"`` (a FIFO or a socket), ``"file"`` or, for a
        standard stream without a descriptor, ``"none"``.
        """
        real = std_fd(int(fd)) if fd in (0, 1, 2) else int(fd)
        if real is None:
            return "none"
        try:
            mode = os.fstat(real).st_mode
            if os.isatty(real):
                return "tty"
        except OSError:
            return "none"
        return "pipe" if stat.S_ISFIFO(mode) or stat.S_ISSOCK(mode) else "file"

    def open_(fd: Any) -> float:
        number = int(fd)
        shared = False
        if number in (0, 1, 2):  # the program's stream, which may be elsewhere
            standard = number
            real = std_fd(number)
            if real is None:
                raise js.ThrowError(system_error(runtime, errno_codes.EBADF, "open"))
            number = -1
            # A terminal is opened again, as libuv does, so that making it
            # non-blocking does not reach what shares standard input's.
            if standard == 0 and os.isatty(real):
                try:
                    number = os.open(
                        os.ttyname(real), os.O_RDONLY | os.O_NOCTTY | os.O_CLOEXEC
                    )
                except OSError:
                    pass
            if number < 0:
                number = os.dup(real)
                shared = True
        else:
            try:
                os.set_inheritable(number, False)
            except OSError as error:
                raise js.ThrowError(
                    system_error(runtime, error.errno or errno_codes.EBADF, "open")
                ) from None
        write_at_once(runtime)
        handle = next(numbers)
        handles[handle] = _Handle(number, shared)
        return float(handle)

    def prepare(state: _Handle) -> None:
        if state.prepared:
            return
        state.prepared = True
        try:
            if os.get_blocking(state.fd):
                os.set_blocking(state.fd, False)
                if state.shared:
                    _made_non_blocking.add(state.fd)
        except OSError:
            pass

    def update(number: int, state: _Handle) -> None:
        events = 0
        if state.on_read is not None:
            events |= selectors.EVENT_READ
        if state.writes:
            events |= selectors.EVENT_WRITE
        if not events:
            if state.watch is not None:
                state.watch.close()
                state.watch = None
            return
        if state.watch is None:
            try:
                state.watch = loop.add_io(
                    state.fd, events, lambda mask: ready(number, mask)
                )
            except (OSError, ValueError) as error:
                state.on_read = None
                state.writes.clear()
                number_ = getattr(error, "errno", None) or errno_codes.EINVAL
                raise js.ThrowError(system_error(runtime, number_, "poll")) from None
        else:
            state.watch.update(events)
        # An unfinished write keeps the loop alive, as a libuv request does.
        if state.ref or state.writes:
            state.watch.ref()
        else:
            state.watch.unref()

    def push(view: memoryview, fd: int) -> memoryview:
        """Write what ``fd`` takes now; what is left."""
        while view:
            try:
                written = os.write(fd, view)
            except BlockingIOError:
                break
            view = view[written:]
        return view

    def ready(number: int, mask: int) -> None:
        state = handles.get(number)
        if state is None:
            return
        # One callback an event: what a throwing one leaves is still watched.
        if mask & selectors.EVENT_WRITE and state.writes:
            entry = state.writes[0]
            failure = None
            try:
                entry[0] = push(entry[0], state.fd)
            except OSError as error:
                failure = system_error(runtime, error.errno or 0, "write")
            if failure is not None or not entry[0]:
                state.writes.popleft()
                update(number, state)
                realm.call(entry[1], None, failure if failure else js.Null)
                return
        if not mask & selectors.EVENT_READ or state.on_read is None:
            return
        callback = state.on_read
        try:
            data = os.read(state.fd, _CHUNK)
        except BlockingIOError:
            return
        except OSError as error:
            # A terminal whose other side has gone says EIO: the end of it.
            if error.errno != errno_codes.EIO or not os.isatty(state.fd):
                state.on_read = None
                update(number, state)
                failure = system_error(runtime, error.errno or 0, "read")
                realm.call(callback, None, failure, js.Null)
                return
            data = b""
        if not data:
            state.on_read = None
            update(number, state)
            realm.call(callback, None, js.Null, js.Null)
            return
        realm.call(callback, None, js.Null, realm.create_array_buffer(data))

    def read_start(handle: Any, callback: Any) -> None:
        state = handles.get(int(handle))
        if state is None or state.on_read is not None:
            return
        prepare(state)
        runtime.stdout.flush()  # a prompt without a newline
        state.on_read = callback
        update(int(handle), state)

    def read_stop(handle: Any) -> None:
        state = handles.get(int(handle))
        if state is None or state.on_read is None:
            return
        state.on_read = None
        update(int(handle), state)

    def write(handle: Any, chunk: Any, done: Any) -> bool:
        """``True`` when all of ``chunk`` is written; else ``done(error)`` is
        called when it is.
        """
        state = handles.get(int(handle))
        if state is None:
            raise js.ThrowError(system_error(runtime, errno_codes.EBADF, "write"))
        prepare(state)
        view = memoryview(bytes(realm.buffer_view(chunk)))
        if not state.writes:
            try:
                view = push(view, state.fd)
            except OSError as error:
                raise js.ThrowError(
                    system_error(runtime, error.errno or 0, "write")
                ) from None
            if not view:
                return True
        state.writes.append([view, done])
        update(int(handle), state)
        return False

    def shutdown(handle: Any, readable: Any) -> None:
        """Close the write side."""
        state = handles.get(int(handle))
        if state is None:
            return
        try:
            if stat.S_ISSOCK(os.fstat(state.fd).st_mode):
                with socket.socket(fileno=os.dup(state.fd)) as duplicate:
                    duplicate.shutdown(socket.SHUT_WR)
            elif readable is not True:
                close(handle)
        except OSError as error:
            if error.errno != errno_codes.ENOTCONN:
                raise js.ThrowError(
                    system_error(runtime, error.errno or 0, "shutdown")
                ) from None

    def close(handle: Any) -> None:
        state = handles.pop(int(handle), None)
        if state is None:
            return
        state.on_read = None
        state.writes.clear()
        update(int(handle), state)
        if state.fd in _made_non_blocking:
            _make_blocking(state.fd)
        try:
            os.close(state.fd)
        except OSError:
            pass

    def set_ref(handle: Any, ref: Any) -> None:
        state = handles.get(int(handle))
        if state is not None:
            state.ref = bool(ref)
            update(int(handle), state)

    def fileno(handle: Any) -> float:
        state = handles.get(int(handle))
        return -1.0 if state is None else float(state.fd)

    for name, function, length in (
        ("kind", kind, 1),
        ("open", open_, 1),
        ("readStart", read_start, 2),
        ("readStop", read_stop, 1),
        ("write", write, 3),
        ("shutdown", shutdown, 2),
        ("close", close, 1),
        ("setRef", set_ref, 2),
        ("fileno", fileno, 1),
    ):
        binding.set(name, realm.host_function(function, name, length))
    return binding
