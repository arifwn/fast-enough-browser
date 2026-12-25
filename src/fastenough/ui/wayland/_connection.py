"""Non-blocking Wayland client connection and object registry."""

from __future__ import annotations

import array
import os
import selectors
import socket
import time
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from ._protocol import INTERFACES, Interface, Message
from ._wire import (
    HEADER_SIZE,
    ProtocolError,
    ReceivedFd,
    WaylandError,
    marshal_message,
    unmarshal_message,
    unpack_header,
)

if TYPE_CHECKING:
    from ..loop import EventLoop

__all__ = [
    "CLIENT_ID_MAX",
    "CLIENT_ID_MIN",
    "DISPLAY_ID",
    "SERVER_ID_MAX",
    "SERVER_ID_MIN",
    "Connection",
    "ConnectionClosedError",
    "DisplayError",
    "EventHandler",
]

DISPLAY_ID = 1
CLIENT_ID_MIN = 2
CLIENT_ID_MAX = 0xFEFFFFFF
SERVER_ID_MIN = 0xFF000000
SERVER_ID_MAX = 0xFFFFFFFF

_MAX_FDS_PER_RECV = 64
_RECV_CHUNK = 65536

EventHandler = Callable[[str, tuple[Any, ...]], object]


class ConnectionClosedError(WaylandError):
    """The Wayland socket was closed."""


class DisplayError(WaylandError):
    """Fatal error reported by the compositor via ``wl_display.error``."""

    def __init__(self, object_id: int, interface: str, code: int, detail: str) -> None:
        self.object_id = object_id
        self.interface = interface
        self.code = code
        self.detail = detail
        super().__init__(
            f"wl_display error on {interface}#{object_id} (code {code}): {detail}"
        )


@dataclass(slots=True)
class _ObjectEntry:
    oid: int
    interface: Interface
    version: int
    handler: EventHandler | None = None


@dataclass(slots=True)
class _PendingWrite:
    data: bytes
    fds: tuple[int, ...]
    owns_fds: bool


def _min_message_size(msg: Message) -> int:
    total = HEADER_SIZE
    for arg in msg.args:
        if arg.type == "fd":
            continue
        if arg.type == "new_id" and arg.interface is None:
            total += 12
        else:
            total += 4
    return total


def _has_variable_args(msg: Message) -> bool:
    return any(
        arg.type in ("string", "array")
        or (arg.type == "new_id" and arg.interface is None)
        for arg in msg.args
    )


class Connection:
    """A non-blocking Wayland wire connection with object tracking."""

    def __init__(self, sock: socket.socket) -> None:
        self._sock: socket.socket | None = sock
        self._sock.setblocking(False)
        self._closed = False
        self._loop: EventLoop | None = None
        self._on_error: Callable[[Exception], object] | None = None
        self._watching_writer = False

        self._objects: dict[int, _ObjectEntry] = {
            DISPLAY_ID: _ObjectEntry(DISPLAY_ID, INTERFACES["wl_display"], 1)
        }
        self._zombies: dict[int, Interface] = {}
        self._next_client_id = CLIENT_ID_MIN
        self._free_client_ids: deque[int] = deque()

        self._recv_buf = bytearray()
        self._recv_fds: deque[int] = deque()
        self._send_queue: deque[_PendingWrite] = deque()

    @classmethod
    def connect(cls, display: str | None = None) -> Connection:
        """Open a connection using ``WAYLAND_SOCKET`` or ``WAYLAND_DISPLAY``."""
        socket_env = os.environ.get("WAYLAND_SOCKET") if display is None else None
        if socket_env:
            os.environ.pop("WAYLAND_SOCKET", None)
            try:
                fd = int(socket_env)
            except ValueError as exc:
                raise WaylandError(f"invalid WAYLAND_SOCKET {socket_env!r}") from exc
            try:
                sock = socket.socket(fileno=fd)
            except OSError as exc:
                raise WaylandError(f"invalid WAYLAND_SOCKET fd {fd}: {exc}") from exc
            return cls(sock)

        name = display or os.environ.get("WAYLAND_DISPLAY") or "wayland-0"
        if os.path.isabs(name):
            path = name
        else:
            runtime_dir = os.environ.get("XDG_RUNTIME_DIR")
            if not runtime_dir:
                raise WaylandError("XDG_RUNTIME_DIR is not set")
            path = os.path.join(runtime_dir, name)

        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            sock.connect(path)
        except OSError as exc:
            sock.close()
            raise WaylandError(
                f"cannot connect to Wayland display {path!r}: {exc}"
            ) from exc
        return cls(sock)

    @property
    def closed(self) -> bool:
        return self._closed

    @property
    def has_pending_writes(self) -> bool:
        return bool(self._send_queue)

    def fileno(self) -> int:
        """File descriptor for :class:`fastenough.ui.loop.EventLoop`."""
        if self._sock is None:
            raise ConnectionClosedError("connection is closed")
        return self._sock.fileno()

    def attach(
        self,
        loop: EventLoop,
        *,
        on_error: Callable[[Exception], object] | None = None,
    ) -> None:
        """Register this connection on ``loop`` for non-blocking reads and writes."""
        if self._closed:
            raise ConnectionClosedError("connection is closed")
        self.detach()
        self._loop = loop
        self._on_error = on_error
        loop.add_reader(self.fileno(), self._loop_read)
        if self._send_queue:
            loop.add_writer(self.fileno(), self._loop_write)
            self._watching_writer = True

    def detach(self) -> None:
        """Unregister this connection from its attached :class:`EventLoop`."""
        if self._loop is not None and self._sock is not None:
            fd = self._sock.fileno()
            if fd >= 0:
                self._loop.remove_reader(fd)
                if self._watching_writer:
                    self._loop.remove_writer(fd)
        self._loop = None
        self._on_error = None
        self._watching_writer = False

    def _loop_read(self) -> None:
        try:
            self.handle()
        except Exception as exc:
            if self._on_error is not None:
                self._on_error(exc)
            else:
                raise

    def _loop_write(self) -> None:
        try:
            self.flush()
        except Exception as exc:
            if self._on_error is not None:
                self._on_error(exc)
            else:
                raise

    def _update_writer_watch(self) -> None:
        if self._loop is None or self._sock is None:
            return
        want = bool(self._send_queue)
        if want == self._watching_writer:
            return
        fd = self._sock.fileno()
        if fd < 0:
            return
        if want:
            self._loop.add_writer(fd, self._loop_write)
        else:
            self._loop.remove_writer(fd)
        self._watching_writer = want

    def close(self) -> None:
        """Close the socket and release any buffered or unclaimed fds."""
        if self._closed:
            return
        self._closed = True
        self.detach()
        if self._sock is not None:
            try:
                self._sock.close()
            finally:
                self._sock = None
        while self._recv_fds:
            os.close(self._recv_fds.popleft())
        while self._send_queue:
            chunk = self._send_queue.popleft()
            if chunk.owns_fds:
                for fd in chunk.fds:
                    os.close(fd)
        self._recv_buf.clear()

    def allocate_id(
        self,
        interface_name: str,
        *,
        version: int = 1,
        handler: EventHandler | None = None,
    ) -> int:
        """Allocate a client object id for ``interface_name``."""
        if self._closed:
            raise ConnectionClosedError("connection is closed")
        iface = INTERFACES.get(interface_name)
        if iface is None:
            raise WaylandError(f"unknown Wayland interface {interface_name!r}")
        if not (1 <= version <= iface.version):
            raise WaylandError(
                f"invalid version {version} for {interface_name} (max {iface.version})"
            )
        if self._free_client_ids:
            oid = self._free_client_ids.popleft()
        else:
            oid = self._next_client_id
            if oid > CLIENT_ID_MAX:
                raise WaylandError("exhausted client object ids")
            self._next_client_id += 1
        self._objects[oid] = _ObjectEntry(oid, iface, version, handler)
        return oid

    def set_handler(self, oid: int, handler: EventHandler | None) -> None:
        """Assign or replace the event handler for live object ``oid``."""
        entry = self._objects.get(oid)
        if entry is None:
            raise WaylandError(f"unknown or destroyed object id {oid}")
        entry.handler = handler

    def interface_of(self, oid: int) -> str | None:
        entry = self._objects.get(oid)
        if entry is not None:
            return entry.interface.name
        zombie = self._zombies.get(oid)
        return zombie.name if zombie is not None else None

    def version_of(self, oid: int) -> int | None:
        entry = self._objects.get(oid)
        return entry.version if entry is not None else None

    def send(self, oid: int, request_name: str, *args: Any) -> None:
        """Marshal and send a request on live object ``oid``."""
        if self._closed or self._sock is None:
            raise ConnectionClosedError("connection is closed")
        entry = self._objects.get(oid)
        if entry is None:
            raise WaylandError(f"unknown or destroyed object id {oid}")
        msg = entry.interface.request(request_name)
        if msg.since > entry.version:
            raise WaylandError(
                f"{entry.interface.name}.{request_name} requires version {msg.since}, "
                f"bound at {entry.version}"
            )
        wire_bytes, fds = marshal_message(oid, msg, args)
        self._enqueue_write(wire_bytes, fds)
        if msg.is_destructor:
            del self._objects[oid]
            self._zombies[oid] = entry.interface

    def _enqueue_write(self, data: bytes, fds: tuple[int, ...]) -> None:
        assert self._sock is not None
        if not self._send_queue:
            sent = self._try_send(data, fds)
            if sent == len(data):
                return
            if sent > 0:
                # Ancillary fds were sent with the first byte(s).
                self._send_queue.append(_PendingWrite(data[sent:], (), False))
            else:
                duped = tuple(os.dup(fd) for fd in fds)
                self._send_queue.append(_PendingWrite(data, duped, bool(duped)))
            self._update_writer_watch()
            return

        if not fds and not self._send_queue[-1].fds:
            last = self._send_queue[-1]
            last.data += data
            return
        duped = tuple(os.dup(fd) for fd in fds)
        self._send_queue.append(_PendingWrite(data, duped, bool(duped)))
        self._update_writer_watch()

    def _try_send(self, data: bytes, fds: Sequence[int]) -> int:
        assert self._sock is not None
        while True:
            try:
                if fds:
                    anc = [
                        (
                            socket.SOL_SOCKET,
                            socket.SCM_RIGHTS,
                            array.array("i", fds),
                        )
                    ]
                    return self._sock.sendmsg([data], anc)
                return self._sock.send(data)
            except InterruptedError:
                continue
            except BlockingIOError:
                return 0
            except OSError as exc:
                self.close()
                raise ConnectionClosedError(f"socket write failed: {exc}") from exc

    def flush(self) -> bool:
        """Write as much buffered outgoing data as possible without blocking."""
        if self._closed or self._sock is None:
            raise ConnectionClosedError("connection is closed")
        while self._send_queue:
            chunk = self._send_queue[0]
            sent = self._try_send(chunk.data, chunk.fds)
            if sent == 0:
                break
            if chunk.owns_fds:
                for fd in chunk.fds:
                    os.close(fd)
                chunk.fds = ()
                chunk.owns_fds = False
            if sent == len(chunk.data):
                self._send_queue.popleft()
            else:
                chunk.data = chunk.data[sent:]
                break
        self._update_writer_watch()
        return not self._send_queue

    def handle(self) -> int:
        """Read available bytes/fds and dispatch all complete incoming events.

        Returns the number of dispatched events. Closes the connection and
        raises :class:`WaylandError` on protocol errors, display errors or EOF.
        """
        if self._closed or self._sock is None:
            raise ConnectionClosedError("connection is closed")

        saw_eof = False
        while True:
            try:
                data, ancdata, flags, _addr = self._sock.recvmsg(
                    _RECV_CHUNK, socket.CMSG_SPACE(_MAX_FDS_PER_RECV * 4)
                )
            except InterruptedError:
                continue
            except BlockingIOError:
                break
            except OSError as exc:
                self.close()
                raise ConnectionClosedError(f"socket read failed: {exc}") from exc

            for cmsg_level, cmsg_type, cmsg_data in ancdata:
                if cmsg_level == socket.SOL_SOCKET and cmsg_type == socket.SCM_RIGHTS:
                    arr = array.array("i")
                    usable = len(cmsg_data) - (len(cmsg_data) % arr.itemsize)
                    if usable:
                        arr.frombytes(cmsg_data[:usable])
                        self._recv_fds.extend(arr)
            if flags & socket.MSG_CTRUNC:
                self.close()
                raise ProtocolError("ancillary fd data was truncated")
            if not data:
                saw_eof = True
                break
            self._recv_buf.extend(data)

        dispatched = self._drain_messages()
        if saw_eof:
            if self._recv_buf or self._recv_fds:
                self.close()
                raise ProtocolError("unexpected EOF with partial message or unused fd")
            self.close()
            raise ConnectionClosedError("compositor closed the connection")
        return dispatched

    def _drain_messages(self) -> int:
        dispatched = 0
        while not self._closed and len(self._recv_buf) >= HEADER_SIZE:
            try:
                oid, opcode, size = unpack_header(self._recv_buf, 0)
            except ProtocolError:
                self.close()
                raise

            entry = self._objects.get(oid)
            zombie_iface = None if entry is not None else self._zombies.get(oid)
            if entry is None and zombie_iface is None:
                self.close()
                raise ProtocolError(f"event for unknown object id {oid}")

            iface = entry.interface if entry is not None else zombie_iface
            assert iface is not None
            if opcode >= len(iface.events):
                self.close()
                raise ProtocolError(
                    f"unknown event opcode {opcode} on {iface.name}#{oid}"
                )

            msg = iface.events[opcode]
            min_size = _min_message_size(msg)
            if _has_variable_args(msg):
                if size < min_size:
                    self.close()
                    raise ProtocolError(
                        f"size {size} too small for {iface.name}.{msg.name} "
                        f"(minimum {min_size})"
                    )
            elif size != min_size:
                self.close()
                raise ProtocolError(
                    f"size {size} mismatch for {iface.name}.{msg.name} "
                    f"(expected {min_size})"
                )

            if len(self._recv_buf) < size:
                break

            body = bytes(self._recv_buf[HEADER_SIZE:size])
            del self._recv_buf[:size]

            try:
                args, received_fds = unmarshal_message(msg, body, self._recv_fds)
            except ProtocolError:
                self.close()
                raise

            self._dispatch_message(oid, entry, iface, msg, args, received_fds)
            dispatched += 1
        return dispatched

    def _dispatch_message(
        self,
        oid: int,
        entry: _ObjectEntry | None,
        iface: Interface,
        msg: Message,
        args: tuple[Any, ...],
        received_fds: tuple[ReceivedFd, ...],
    ) -> None:
        try:
            if entry is None:
                return
            if oid == DISPLAY_ID:
                self._handle_display_event(msg.name, args)
                return

            for arg, val in zip(msg.args, args, strict=True):
                if arg.type == "new_id" and arg.interface is not None:
                    if not (SERVER_ID_MIN <= val <= SERVER_ID_MAX):
                        self.close()
                        raise ProtocolError(
                            f"server-created new_id {val:#x} out of server range"
                        )
                    if val in self._objects:
                        self.close()
                        raise ProtocolError(f"duplicate server object id {val:#x}")
                    # A server gets no delete_id from us: once it has seen our
                    # destructor it uses the id again, so a new object takes
                    # the place of the zombie.
                    self._zombies.pop(val, None)
                    self._objects[val] = _ObjectEntry(
                        val, INTERFACES[arg.interface], entry.version
                    )

            if entry.handler is not None:
                entry.handler(msg.name, args)

            if msg.is_destructor and oid in self._objects:
                del self._objects[oid]
                self._zombies[oid] = iface
        finally:
            for fd_box in received_fds:
                fd_box.close()

    def _handle_display_event(self, event_name: str, args: tuple[Any, ...]) -> None:
        if event_name == "error":
            err_oid, code, message = args
            iface_name = self.interface_of(err_oid) or "<unknown>"
            self.close()
            raise DisplayError(err_oid, iface_name, code, message)
        if event_name == "delete_id":
            (deleted_oid,) = args
            self._zombies.pop(deleted_oid, None)
            self._objects.pop(deleted_oid, None)
            if CLIENT_ID_MIN <= deleted_oid <= CLIENT_ID_MAX:
                self._free_client_ids.append(deleted_oid)

    def sync(self, callback: Callable[[int], object] | None = None) -> int:
        """Issue ``wl_display.sync`` and return the ``wl_callback`` object id."""

        def _on_callback(event_name: str, args: tuple[Any, ...]) -> None:
            if event_name == "done" and callback is not None:
                callback(args[0])

        cb_id = self.allocate_id("wl_callback", handler=_on_callback)
        self.send(DISPLAY_ID, "sync", cb_id)
        return cb_id

    def roundtrip(self, timeout: float | None = None) -> None:
        """Flush outgoing requests and wait for a ``wl_display.sync`` callback."""
        done = False

        def _on_done(_serial: int) -> None:
            nonlocal done
            done = True

        self.sync(_on_done)
        deadline = None if timeout is None else time.monotonic() + timeout
        with selectors.DefaultSelector() as sel:
            while not done:
                if self._closed or self._sock is None:
                    raise ConnectionClosedError("connection closed during roundtrip")
                self.flush()
                events = selectors.EVENT_READ | (
                    selectors.EVENT_WRITE if self._send_queue else 0
                )
                key = sel.register(self._sock, events)
                try:
                    wait = (
                        None
                        if deadline is None
                        else max(0.0, deadline - time.monotonic())
                    )
                    if deadline is not None and wait == 0.0:
                        ready = sel.select(0.0)
                        if not ready:
                            raise TimeoutError("Wayland roundtrip timed out")
                    else:
                        ready = sel.select(wait)
                        if not ready and deadline is not None:
                            raise TimeoutError("Wayland roundtrip timed out")
                finally:
                    sel.unregister(key.fileobj)

                for _k, mask in ready:
                    if mask & selectors.EVENT_WRITE:
                        self.flush()
                    if mask & selectors.EVENT_READ:
                        self.handle()
