"""Fake Wayland compositor over a Unix socket pair for tests."""

from __future__ import annotations

import array
import contextlib
import os
import selectors
import socket
import threading
from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import pytest

from fastenough.ui.wayland import Connection
from fastenough.ui.wayland._protocol import INTERFACES, Interface
from fastenough.ui.wayland._wire import (
    HEADER_SIZE,
    marshal_message,
    unmarshal_message,
    unpack_header,
)


@dataclass
class RecordedRequest:
    oid: int
    interface: str
    name: str
    args: tuple[Any, ...]
    fds: tuple[int, ...] = ()


@dataclass
class GlobalSpec:
    name: int
    interface: str
    version: int


DEFAULT_GLOBALS: tuple[GlobalSpec, ...] = (
    GlobalSpec(1, "wl_compositor", 6),
    GlobalSpec(2, "wl_shm", 1),
    GlobalSpec(3, "xdg_wm_base", 6),
    GlobalSpec(4, "wl_seat", 8),
    GlobalSpec(5, "wl_output", 4),
    GlobalSpec(6, "wp_viewporter", 1),
    GlobalSpec(7, "wp_fractional_scale_manager_v1", 1),
    GlobalSpec(8, "wp_cursor_shape_manager_v1", 2),
    GlobalSpec(9, "wl_data_device_manager", 3),
)


class FakeCompositor:
    """Minimal in-process Wayland compositor talking over one end of a socketpair."""

    def __init__(
        self,
        sock: socket.socket,
        *,
        globals_list: list[GlobalSpec] | None = None,
    ) -> None:
        self.sock = sock
        self.sock.setblocking(False)
        self.objects: dict[int, tuple[Interface, int]] = {
            1: (INTERFACES["wl_display"], 1)
        }
        self.requests: list[RecordedRequest] = []
        self.globals: list[GlobalSpec] = list(globals_list or [])
        self._buf = bytearray()
        self._fds: deque[int] = deque()
        self._next_server_id = 0xFF000000
        self._free_server_ids: list[int] = []
        # The clipboard: the seat's data device, what each source offers, who
        # answers for each offer, and the source that is the selection.
        self.data_device = 0
        self.sources: dict[int, list[str]] = {}
        self.offers: dict[int, Any] = {}
        self.selection_source = 0
        self.serials: list[int] = []  # of each set_selection
        self._lock = threading.Lock()
        self._stop = False
        self._thread: threading.Thread | None = None
        self._wake_r, self._wake_w = socket.socketpair()
        self._wake_r.setblocking(False)
        self._wake_w.setblocking(False)
        self.auto_reply = True
        self.shm_formats: list[int] = [0, 1, 0x34324241]  # ARGB8888, XRGB8888, ABGR8888
        self.output_scales: dict[int, int] = {}
        self.seat_capabilities: int = 0
        self.on_request: Any = None
        self._opened_fds: list[int] = []

    def allocate_server_id(self, interface_name: str, version: int = 1) -> int:
        if self._free_server_ids:  # as libwayland does, at once
            oid = self._free_server_ids.pop()
        else:
            oid = self._next_server_id
            self._next_server_id += 1
        self.objects[oid] = (INTERFACES[interface_name], version)
        return oid

    def send_event(
        self, oid: int, event_name: str, *args: Any, fds: Sequence[int] = ()
    ) -> None:
        with self._lock:
            iface, _ = self.objects[oid]
            msg = iface.event(event_name)
            wire_bytes, wire_fds = marshal_message(oid, msg, args)
            send_fds = tuple(fds) or wire_fds
            self._send_raw(wire_bytes, send_fds)

    def send_raw(self, data: bytes, fds: tuple[int, ...] = ()) -> None:
        with self._lock:
            self._send_raw(data, fds)

    def _send_raw(self, data: bytes, fds: tuple[int, ...] = ()) -> None:
        # Socketpair buffers are large enough for test messages; spin briefly if needed.
        view = memoryview(data)
        sent_fds = False
        while view:
            try:
                if fds and not sent_fds:
                    n = self.sock.sendmsg(
                        [view],
                        [(socket.SOL_SOCKET, socket.SCM_RIGHTS, array.array("i", fds))],
                    )
                    sent_fds = True
                else:
                    n = self.sock.send(view)
                view = view[n:]
            except BlockingIOError:
                selectors.DefaultSelector().select(0.01)

    def process(self) -> int:
        """Read and handle all currently available requests from the client."""
        while True:
            try:
                data, anc, _flags, _addr = self.sock.recvmsg(
                    65536, socket.CMSG_SPACE(64 * 4)
                )
            except BlockingIOError:
                break
            except OSError:
                return 0
            for level, kind, cdata in anc:
                if level == socket.SOL_SOCKET and kind == socket.SCM_RIGHTS:
                    arr = array.array("i")
                    usable = len(cdata) - (len(cdata) % arr.itemsize)
                    arr.frombytes(cdata[:usable])
                    self._fds.extend(arr)
                    self._opened_fds.extend(arr)
            if not data:
                break
            self._buf.extend(data)

        handled = 0
        while len(self._buf) >= HEADER_SIZE:
            oid, opcode, size = unpack_header(self._buf, 0)
            if len(self._buf) < size:
                break
            body = bytes(self._buf[HEADER_SIZE:size])
            del self._buf[:size]

            iface, version = self.objects[oid]
            msg = iface.requests[opcode]
            args, fd_boxes = unmarshal_message(msg, body, self._fds)
            raw_fds = tuple(box.take() for box in fd_boxes)
            req = RecordedRequest(oid, iface.name, msg.name, args, raw_fds)
            self.requests.append(req)
            self._handle_builtin(oid, iface, version, msg.name, args)
            if self.auto_reply:
                self._handle_data(req)
            if msg.is_destructor:
                self.objects.pop(oid, None)
                # libwayland sends delete_id for the client's ids only.
                if self.auto_reply and oid < 0xFF000000:
                    self.send_event(1, "delete_id", oid)
            if self.on_request is not None:
                self.on_request(self, req)
            handled += 1
        return handled

    def _handle_builtin(
        self,
        oid: int,
        iface: Interface,
        version: int,
        req_name: str,
        args: tuple[Any, ...],
    ) -> None:
        if not self.auto_reply:
            return
        if iface.name == "wl_display":
            if req_name == "sync":
                (cb_id,) = args
                self.objects[cb_id] = (INTERFACES["wl_callback"], 1)
                self.send_event(cb_id, "done", 0)
                self.objects.pop(cb_id, None)
                self.send_event(1, "delete_id", cb_id)
            elif req_name == "get_registry":
                (reg_id,) = args
                self.objects[reg_id] = (INTERFACES["wl_registry"], 1)
                for g in self.globals:
                    self.send_event(reg_id, "global", g.name, g.interface, g.version)
        elif iface.name == "wl_registry" and req_name == "bind":
            global_name, (new_iface, new_ver, new_oid) = args
            self.objects[new_oid] = (INTERFACES[new_iface], new_ver)
            if new_iface == "wl_shm":
                for fmt in self.shm_formats:
                    self.send_event(new_oid, "format", fmt)
            elif new_iface == "wl_output":
                scale = self.output_scales.get(global_name, 1)
                self.send_event(new_oid, "scale", scale)
                if new_ver >= 2:
                    self.send_event(new_oid, "done")
            elif new_iface == "wl_seat" and self.seat_capabilities:
                self.send_event(new_oid, "capabilities", self.seat_capabilities)
        else:
            msg = iface.request(req_name)
            for arg, val in zip(msg.args, args, strict=True):
                if arg.type == "new_id" and arg.interface is not None:
                    self.objects[val] = (INTERFACES[arg.interface], version)

    def offer_selection(self, mime_types: Sequence[str], owner: Any) -> int:
        """Announce a selection. ``owner`` is a source of the client, or a
        callable ``(mime_type, fd)`` that stands for another client."""
        offer = self.allocate_server_id("wl_data_offer", 3)
        self.offers[offer] = owner
        self.send_event(self.data_device, "data_offer", offer)
        for mime_type in mime_types:
            self.send_event(offer, "offer", mime_type)
        self.send_event(self.data_device, "selection", offer)
        return offer

    def _handle_data(self, request: RecordedRequest) -> None:
        name, args = request.name, request.args
        if name == "get_data_device":
            self.data_device = args[0]
        elif name == "create_data_source":
            self.sources[args[0]] = []
        elif request.interface == "wl_data_source" and name == "offer":
            self.sources[request.oid].append(args[0])
        elif request.interface == "wl_data_source" and name == "destroy":
            self.sources.pop(request.oid, None)
        elif name == "set_selection":
            source, serial = args
            self.serials.append(serial)
            old, self.selection_source = self.selection_source, source
            if old in self.sources:
                self.send_event(old, "cancelled")
            self.offer_selection(self.sources[source], source)
        elif request.interface == "wl_data_offer" and name == "destroy":
            self.offers.pop(request.oid, None)
            self._free_server_ids.append(request.oid)
        elif request.interface == "wl_data_offer" and name == "receive":
            mime_type, fd = args[0], request.fds[0]
            self._opened_fds.remove(fd)  # passed on or closed here
            owner = self.offers.get(request.oid)
            if callable(owner):
                owner(mime_type, fd)
                return
            if owner in self.sources:
                self.send_event(owner, "send", mime_type, fd, fds=(fd,))
            os.close(fd)

    @contextlib.contextmanager
    def serving(self):
        """Serve requests on a background thread for blocking calls like roundtrip()."""
        self._stop = False

        def _run() -> None:
            with selectors.DefaultSelector() as sel:
                sel.register(self.sock, selectors.EVENT_READ, "sock")
                sel.register(self._wake_r, selectors.EVENT_READ, "wake")
                while not self._stop:
                    for key, _mask in sel.select(0.05):
                        if key.data == "wake":
                            with contextlib.suppress(OSError):
                                self._wake_r.recv(1024)
                        elif key.data == "sock":
                            self.process()

        self._thread = threading.Thread(target=_run, daemon=True)
        self._thread.start()
        try:
            yield self
        finally:
            self._stop = True
            with contextlib.suppress(OSError):
                self._wake_w.send(b"x")
            self._thread.join(timeout=2.0)
            self._thread = None

    def close(self) -> None:
        self._stop = True
        with contextlib.suppress(OSError):
            self._wake_w.send(b"x")
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
        for s in (self.sock, self._wake_r, self._wake_w):
            with contextlib.suppress(OSError):
                s.close()
        for fd in self._opened_fds:
            with contextlib.suppress(OSError):
                os.close(fd)
        self._opened_fds.clear()


@pytest.fixture
def compositor_pair():
    """Return ``(Connection, FakeCompositor)`` connected over a socketpair."""
    client_sock, server_sock = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
    conn = Connection(client_sock)
    comp = FakeCompositor(server_sock)
    try:
        yield conn, comp
    finally:
        conn.close()
        comp.close()


@pytest.fixture
def display_factory():
    """Factory creating ``(Display, FakeCompositor)`` with customizable globals."""
    from fastenough.ui.wayland import Display

    created: list[tuple[Display, FakeCompositor]] = []

    def make(
        globals_list: Sequence[GlobalSpec] = DEFAULT_GLOBALS,
        *,
        shm_formats: list[int] | None = None,
        output_scales: dict[int, int] | None = None,
        seat_capabilities: int = 0,
    ) -> tuple[Display, FakeCompositor]:
        client_sock, server_sock = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
        conn = Connection(client_sock)
        comp = FakeCompositor(server_sock, globals_list=list(globals_list))
        if shm_formats is not None:
            comp.shm_formats = list(shm_formats)
        if output_scales is not None:
            comp.output_scales = dict(output_scales)
        comp.seat_capabilities = seat_capabilities
        with comp.serving():
            disp = Display(conn)
        created.append((disp, comp))
        return disp, comp

    yield make
    for disp, comp in created:
        disp.close()
        comp.close()
