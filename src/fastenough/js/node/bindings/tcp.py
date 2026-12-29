"""``internalBinding('tcp')``: non-blocking TCP and Unix stream sockets on the
event loop's poll phase.

JS holds a socket as a number. Every socket has one JS function,
``onEvent(kind, value, status)``, called only from the loop:

* ``('connect', undefined, status)``: a connection finished;
* ``('read', ArrayBuffer | undefined, status)``: data, or the end of the
  stream (``undefined``), or a failed read (``status < 0``);
* ``('wrote', undefined, status)``: the queued rest of a write is gone, or
  failed;
* ``('connection', number, status)``: a server accepted a socket, which has
  no function until ``setHandler``.

``status`` is ``0`` or a negated errno, as libuv's. Functions that can fail at
once return such a number and never call ``onEvent`` themselves.

A descriptor is watched only while something is wanted from it, so that a
paused socket with nothing to write does not keep the program alive, as in
Node. A pending connection or write keeps it alive even after ``unref()``,
as a libuv request does.
"""

from __future__ import annotations

import errno as errno_codes
import os
import selectors
import socket
import struct
import weakref
from typing import TYPE_CHECKING, Any

import fastenough.js.api as js
from fastenough.js.node.errors import _MESSAGES

if TYPE_CHECKING:
    from fastenough.js.node.runtime import Runtime

__all__ = ["create"]

_READ_SIZE = 64 * 1024
#: Connections accepted in one turn, so that a flood cannot stall the loop.
_ACCEPTS = 1024
#: ``send`` must report a broken pipe as an error, never as ``SIGPIPE``.
_SEND_FLAGS = getattr(socket, "MSG_NOSIGNAL", 0)
_FAMILIES = {4: socket.AF_INET, 6: socket.AF_INET6}

#: libuv's descriptions that ``errors.py`` does not have.
_SOCKET_MESSAGES = {
    "EADDRNOTAVAIL": "address not available",
    "EAFNOSUPPORT": "address family not supported",
    "ECONNABORTED": "software caused connection abort",
    "EHOSTUNREACH": "host is unreachable",
    "EMSGSIZE": "message too long",
    "ENETDOWN": "network is down",
    "ENETUNREACH": "network is unreachable",
    "ENFILE": "file table overflow",
    "ENOBUFS": "no buffer space available",
    "ENOMEM": "not enough memory",
    "ENOTCONN": "socket is not connected",
    "ENOTSOCK": "socket operation on non-socket",
    "ENXIO": "no such device or address",
    "EALREADY": "connection already in progress",
    "EISCONN": "socket is already connected",
}


class _Socket:
    __slots__ = (
        "connecting",
        "handler",
        "io",
        "listening",
        "path",
        "pending",
        "reading",
        "ref",
        "sock",
    )

    def __init__(self, handler: Any = None) -> None:
        self.handler = handler
        self.sock: socket.socket | None = None
        self.io: Any = None
        self.connecting = False
        self.listening = False
        #: The file of a Unix server.
        self.path: str | None = None
        self.reading = False
        #: What is left of the write in flight.
        self.pending: memoryview | None = None
        self.ref = True


def _status(error: OSError) -> float:
    # A path too long for ``AF_UNIX`` is an ``OSError`` without a number.
    return float(-(error.errno or errno_codes.EINVAL))


def _close_all(sockets: set[socket.socket], paths: set[str]) -> None:
    for sock in sockets:
        sock.close()
    for path in paths:
        try:
            os.unlink(path)
        except OSError:
            pass


class _Sockets:
    """The sockets of one runtime."""

    def __init__(self, runtime: Runtime) -> None:
        self.runtime = runtime
        self.loop = runtime.loop
        self.table: dict[int, _Socket] = {}
        self.last = 0
        # What is left open at the end. These sets hold no JS value, so that
        # the finalizer does not keep the runtime alive.
        self.open: set[socket.socket] = set()
        self.paths: set[str] = set()
        weakref.finalize(runtime, _close_all, self.open, self.paths)
        #: A descriptor to give up when a server has none left to accept with.
        self.spare = -1

    def add(self, handler: Any = None) -> int:
        self.last += 1
        self.table[self.last] = _Socket(handler)
        return self.last

    def get(self, number: Any) -> _Socket:
        return self.table[int(number)]

    def make(self, entry: _Socket, family: int) -> socket.socket:
        if entry.sock is None:
            entry.sock = socket.socket(family, socket.SOCK_STREAM)
            entry.sock.setblocking(False)
            self.open.add(entry.sock)
        return entry.sock

    def path(self, raw: str) -> str:
        """``raw`` against the program's working directory."""
        if raw.startswith("\0") or os.path.isabs(raw):
            return raw
        if self.runtime.cwd == os.getcwd():
            return raw
        return os.path.join(self.runtime.cwd, raw)

    def watch(self, entry: _Socket) -> None:
        """Watch what is wanted from ``entry`` now."""
        events = 0
        if entry.connecting or entry.pending is not None:
            events |= selectors.EVENT_WRITE
        if entry.reading or entry.listening:
            events |= selectors.EVENT_READ
        if not events:
            if entry.io is not None:
                entry.io.close()
                entry.io = None
            return
        assert entry.sock is not None
        if entry.io is None:
            entry.io = self.loop.add_io(
                entry.sock.fileno(), events, lambda mask: self.ready(entry, mask)
            )
        else:
            entry.io.update(events)
        if entry.ref or entry.connecting or entry.pending is not None:
            entry.io.ref()
        else:
            entry.io.unref()

    def emit(self, entry: _Socket, kind: str, value: Any, status: float) -> None:
        self.loop._call(entry.handler, kind, value, status)

    def ready(self, entry: _Socket, mask: int) -> None:
        if mask & selectors.EVENT_WRITE:
            if entry.connecting:
                self.connected(entry)
            elif entry.pending is not None:
                self.flush(entry)
        # A callback may have closed the socket or paused it.
        if mask & selectors.EVENT_READ and entry.sock is not None:
            if entry.listening:
                self.accept(entry)
            elif entry.reading:
                self.read(entry)

    def accept(self, entry: _Socket) -> None:
        for _ in range(_ACCEPTS):
            if not entry.listening:  # a listener closed the server
                return
            assert entry.sock is not None
            try:
                sock, _address = entry.sock.accept()
            except BlockingIOError:
                return
            except OSError as error:
                if error.errno in (errno_codes.EMFILE, errno_codes.ENFILE):
                    self.shed(entry.sock)
                self.emit(entry, "connection", js.Undefined, _status(error))
                return
            sock.setblocking(False)
            self.open.add(sock)
            number = self.add()
            self.table[number].sock = sock
            self.emit(entry, "connection", float(number), 0.0)

    def shed(self, listener: socket.socket) -> None:
        """Accept and close one connection, as libuv does when there is no
        descriptor left, so that the listener does not stay readable.
        """
        if self.spare < 0:
            return
        os.close(self.spare)
        self.spare = -1
        try:
            listener.accept()[0].close()
            self.spare = os.open(os.devnull, os.O_RDONLY)
        except OSError:
            pass

    def connected(self, entry: _Socket) -> None:
        assert entry.sock is not None
        number = entry.sock.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR)
        entry.connecting = False
        self.watch(entry)
        self.emit(entry, "connect", js.Undefined, float(-number))

    def flush(self, entry: _Socket) -> None:
        assert entry.sock is not None
        assert entry.pending is not None
        status = 0.0
        try:
            sent = entry.sock.send(entry.pending, _SEND_FLAGS)
        except BlockingIOError:
            return
        except OSError as error:
            status = _status(error)
        else:
            if sent < len(entry.pending):
                entry.pending = entry.pending[sent:]
                return
        entry.pending = None
        self.watch(entry)
        self.emit(entry, "wrote", js.Undefined, status)

    def read(self, entry: _Socket) -> None:
        assert entry.sock is not None
        try:
            data = entry.sock.recv(_READ_SIZE)
        except BlockingIOError:
            return
        except OSError as error:
            entry.reading = False
            self.watch(entry)
            self.emit(entry, "read", js.Undefined, _status(error))
            return
        if not data:
            entry.reading = False
            self.watch(entry)
            self.emit(entry, "read", js.Undefined, 0.0)
            return
        buffer = self.runtime.realm.create_array_buffer(data)
        self.emit(entry, "read", buffer, 0.0)

    def close(self, number: Any, *, reset: bool = False) -> None:
        entry = self.table.pop(int(number), None)
        if entry is None:
            return
        if entry.io is not None:
            entry.io.close()
            entry.io = None
        sock, entry.sock = entry.sock, None
        entry.pending = None
        entry.reading = entry.connecting = entry.listening = False
        if sock is None:
            return
        if reset:
            try:
                sock.setsockopt(
                    socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0)
                )
            except OSError:
                pass
        if entry.path is not None:
            # libuv removes a Unix server's file when it closes it.
            self.paths.discard(entry.path)
            try:
                os.unlink(entry.path)
            except OSError:
                pass
        self.open.discard(sock)
        sock.close()


def create(runtime: Runtime) -> js.Object:
    realm = runtime.realm
    sockets = _Sockets(runtime)

    def new(handler: Any) -> float:
        return float(sockets.add(handler))

    def open_fd(number: Any, fd: Any) -> float:
        entry = sockets.get(number)
        try:
            sock = socket.socket(fileno=int(fd))
        except OSError as error:
            return _status(error)
        if sock.type != socket.SOCK_STREAM:
            sock.detach()
            return float(-errno_codes.EINVAL)
        sock.setblocking(False)
        sockets.open.add(sock)
        entry.sock = sock
        return 0.0

    def bind(number: Any, family: Any, host: Any, port: Any) -> float:
        entry = sockets.get(number)
        try:
            sock = sockets.make(entry, _FAMILIES[int(family)])
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind((str(host), int(port)))
        except OSError as error:
            return _status(error)
        return 0.0

    def connect(number: Any, family: Any, host: Any, port: Any) -> float:
        entry = sockets.get(number)
        try:
            if int(family) == 0:  # a Unix socket
                sock = sockets.make(entry, socket.AF_UNIX)
                failed = sock.connect_ex(sockets.path(str(host)))
            else:
                sock = sockets.make(entry, _FAMILIES[int(family)])
                failed = sock.connect_ex((str(host), int(port)))
        except OSError as error:
            return _status(error)
        if failed not in (0, errno_codes.EINPROGRESS):
            return float(-failed)
        entry.connecting = True
        sockets.watch(entry)
        return 0.0

    def listen(
        number: Any, family: Any, host: Any, port: Any, backlog: Any, only6: Any
    ) -> float:
        entry = sockets.get(number)
        try:
            if int(family) == 0:  # a Unix socket
                sock = sockets.make(entry, socket.AF_UNIX)
                path = sockets.path(str(host))
                sock.bind(path)
                entry.path = path
                sockets.paths.add(path)
            else:
                sock = sockets.make(entry, _FAMILIES[int(family)])
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                if int(family) == 6:
                    sock.setsockopt(
                        socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, bool(only6)
                    )
                sock.bind((str(host), int(port)))
            sock.listen(int(backlog))
        except OSError as error:
            # libuv says EACCES for a missing directory.
            if int(family) == 0 and error.errno == errno_codes.ENOENT:
                return float(-errno_codes.EACCES)
            return _status(error)
        if sockets.spare < 0:
            sockets.spare = os.open(os.devnull, os.O_RDONLY)
        entry.listening = True
        sockets.watch(entry)
        return 0.0

    def set_handler(number: Any, handler: Any) -> None:
        sockets.get(number).handler = handler

    def read_start(number: Any) -> None:
        entry = sockets.get(number)
        entry.reading = True
        sockets.watch(entry)

    def read_stop(number: Any) -> None:
        entry = sockets.get(number)
        entry.reading = False
        sockets.watch(entry)

    def write(number: Any, data: Any) -> float:
        """``0`` when all of it was taken, ``1`` when the rest is queued."""
        entry = sockets.get(number)
        assert entry.sock is not None
        view = realm.buffer_view(data)
        try:
            sent = entry.sock.send(view, _SEND_FLAGS)
        except BlockingIOError:
            sent = 0
        except OSError as error:
            return _status(error)
        if sent == len(view):
            return 0.0
        # Copied: the program may reuse or detach the buffer.
        entry.pending = memoryview(bytes(view[sent:]))
        sockets.watch(entry)
        return 1.0

    def queued(number: Any) -> float:
        pending = sockets.get(number).pending
        return 0.0 if pending is None else float(len(pending))

    def shutdown(number: Any) -> float:
        entry = sockets.get(number)
        assert entry.sock is not None
        try:
            entry.sock.shutdown(socket.SHUT_WR)
        except OSError as error:
            return _status(error)
        return 0.0

    def close(number: Any) -> None:
        sockets.close(number)

    def reset(number: Any) -> None:
        sockets.close(number, reset=True)

    def ref(number: Any, flag: Any) -> None:
        entry = sockets.get(number)
        entry.ref = bool(flag)
        if entry.io is not None:
            sockets.watch(entry)

    def set_no_delay(number: Any, enable: Any) -> None:
        sock = sockets.get(number).sock
        if sock is not None and sock.family != socket.AF_UNIX:
            try:
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, bool(enable))
            except OSError:
                pass

    def set_keep_alive(number: Any, enable: Any, delay: Any) -> None:
        sock = sockets.get(number).sock
        if sock is None or sock.family == socket.AF_UNIX:
            return
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, bool(enable))
            if enable and delay > 0 and hasattr(socket, "TCP_KEEPIDLE"):
                seconds = min(int(delay), 32767)
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPIDLE, seconds)
        except OSError:
            pass

    def name(number: Any, peer: Any) -> Any:
        """``[address, family, port]``, or ``undefined``."""
        sock = sockets.get(number).sock
        if sock is None or sock.family not in (socket.AF_INET, socket.AF_INET6):
            return js.Undefined
        try:
            address = sock.getpeername() if peer else sock.getsockname()
        except OSError:
            return js.Undefined
        family = "IPv6" if sock.family == socket.AF_INET6 else "IPv4"
        result: Any = realm.evaluate_script("[]")
        push = result.get("push")
        for item in (address[0], family, float(address[1])):
            realm.call(push, result, item)
        return result

    def error_name(status: Any) -> str:
        return errno_codes.errorcode.get(-int(status), "UNKNOWN")

    def status_of(code: Any) -> float:
        return float(-getattr(errno_codes, str(code)))

    def error_text(status: Any) -> str:
        code = error_name(status)
        found = _MESSAGES.get(code) or _SOCKET_MESSAGES.get(code)
        return found or os.strerror(-int(status)).lower()

    binding: Any = realm.evaluate_script("({})")
    for function, js_name in (
        (new, "create"),
        (open_fd, "open"),
        (bind, "bind"),
        (connect, "connect"),
        (listen, "listen"),
        (set_handler, "setHandler"),
        (read_start, "readStart"),
        (read_stop, "readStop"),
        (write, "write"),
        (queued, "queued"),
        (shutdown, "shutdown"),
        (close, "close"),
        (reset, "reset"),
        (ref, "ref"),
        (set_no_delay, "setNoDelay"),
        (set_keep_alive, "setKeepAlive"),
        (name, "name"),
        (error_name, "errorName"),
        (error_text, "errorText"),
        (status_of, "status"),
    ):
        binding.set(js_name, realm.host_function(function, js_name, 0))
    return binding
