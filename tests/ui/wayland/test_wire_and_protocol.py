"""Phase 0 tests: protocol tables, wire format, fds and Connection."""

from __future__ import annotations

import array
import importlib.util
import os
import random
import socket
import struct
import sys
from collections import deque
from pathlib import Path

import pytest

from fastenough.ui.loop import EventLoop
from fastenough.ui.wayland import (
    CLIENT_ID_MIN,
    DISPLAY_ID,
    INTERFACES,
    SERVER_ID_MIN,
    Arg,
    Connection,
    ConnectionClosedError,
    DisplayError,
    Message,
    ProtocolError,
    WaylandError,
)
from fastenough.ui.wayland._wire import (
    HEADER_SIZE,
    marshal_message,
    pack_header,
    unmarshal_message,
    unpack_header,
)

_ROOT = Path(__file__).resolve().parents[3]


def _load_scanner():
    spec = importlib.util.spec_from_file_location(
        "wayland_scanner", _ROOT / "tools/wayland_scanner.py"
    )
    assert spec is not None
    assert spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    # Python 3.11 to 3.13 dataclasses look the module up in sys.modules.
    sys.modules[spec.name] = mod
    try:
        spec.loader.exec_module(mod)
    finally:
        del sys.modules[spec.name]
    return mod


def test_generated_protocol_matches_scanner() -> None:
    scanner = _load_scanner()
    expected = scanner.build(_ROOT / "tools/wayland-protocols")
    actual = (_ROOT / "src/fastenough/ui/wayland/_protocol.py").read_text(
        encoding="utf-8"
    )
    assert actual == expected


def test_protocol_tables_have_expected_interfaces_and_details() -> None:
    for name in (
        "wl_display",
        "wl_registry",
        "wl_callback",
        "wl_compositor",
        "wl_shm",
        "wl_shm_pool",
        "wl_buffer",
        "wl_surface",
        "wl_region",
        "wl_seat",
        "wl_pointer",
        "wl_keyboard",
        "wl_output",
        "xdg_wm_base",
        "xdg_surface",
        "xdg_toplevel",
        "wp_viewporter",
        "wp_viewport",
        "wp_fractional_scale_manager_v1",
        "wp_fractional_scale_v1",
        "wp_cursor_shape_manager_v1",
        "wp_cursor_shape_device_v1",
        "zxdg_decoration_manager_v1",
        "zxdg_toplevel_decoration_v1",
    ):
        assert name in INTERFACES

    bind = INTERFACES["wl_registry"].request("bind")
    assert bind.opcode == 0
    assert bind.args[1].type == "new_id"
    assert bind.args[1].interface is None

    attach = INTERFACES["wl_surface"].request("attach")
    assert attach.args[0].allow_null is True

    axis_120 = INTERFACES["wl_pointer"].event("axis_value120")
    assert axis_120.since == 8

    cursor_shape_req = INTERFACES["wp_cursor_shape_manager_v1"].request(
        "get_tablet_tool_v2"
    )
    assert cursor_shape_req.args[1].interface == "zwp_tablet_tool_v2"

    assert INTERFACES["wl_shm"].enum("format")["abgr8888"] == 0x34324241


def test_wire_roundtrip_every_argument_type() -> None:
    r_fd, w_fd = os.pipe()
    try:
        msg = Message(
            "everything",
            3,
            (
                Arg("i", "int"),
                Arg("u", "uint"),
                Arg("f", "fixed"),
                Arg("s", "string"),
                Arg("ns", "string", allow_null=True),
                Arg("o", "object", interface="wl_surface"),
                Arg("no", "object", interface="wl_surface", allow_null=True),
                Arg("nid", "new_id", interface="wl_callback"),
                Arg("unid", "new_id"),
                Arg("arr", "array"),
                Arg("fd", "fd"),
            ),
            fd_count=1,
        )
        args = (
            -42,
            0xCAFEBABE,
            12.25,
            "hello, wayland ✓",
            None,
            7,
            None,
            9,
            ("wl_compositor", 4, 10),
            b"\x01\x02\x03\x04\x05",
            r_fd,
        )
        wire, fds = marshal_message(42, msg, args)
        assert fds == (r_fd,)
        oid, opcode, size = unpack_header(wire, 0)
        assert (oid, opcode, size) == (42, 3, len(wire))
        assert size % 4 == 0

        decoded, rx_fds = unmarshal_message(msg, wire[HEADER_SIZE:], deque([w_fd]))
        assert len(rx_fds) == 1
        taken = rx_fds[0].take()
        assert taken == w_fd
        assert decoded[:-1] == args[:-1]
    finally:
        os.close(r_fd)
        os.close(w_fd)


@pytest.mark.parametrize(
    ("bad_body", "fds"),
    [
        # Truncated string length / huge string length
        (struct.pack("=III", 1, 0, 99999) + b"abcd", ()),
        # String missing NUL terminator
        (struct.pack("=III", 1, 0, 3) + b"abc\x00", ()),
        # Null string when allow_null is False
        (struct.pack("=III", 1, 0, 0), ()),
        # Null object when allow_null is False
        (struct.pack("=III", 0, 0, 2) + b"x\x00\x00\x00", ()),
        # Trailing unconsumed bytes (size mismatch)
        (struct.pack("=III", 1, 0, 2) + b"x\x00\x00\x00" + b"\x00\x00\x00\x00", ()),
        # Invalid UTF-8 in string
        (struct.pack("=III", 1, 0, 3) + b"\xff\xfe\x00\x00", ()),
    ],
)
def test_wire_validation_rejects_malformed_messages(bad_body, fds) -> None:
    err_msg = INTERFACES["wl_display"].event("error")
    with pytest.raises(ProtocolError):
        unmarshal_message(err_msg, bad_body, deque(fds))


def test_wire_rejects_missing_fd() -> None:
    keymap_msg = INTERFACES["wl_keyboard"].event("keymap")
    body = struct.pack("=II", 1, 100)
    with pytest.raises(ProtocolError, match="fd"):
        unmarshal_message(keymap_msg, body, deque())


def test_connection_roundtrip_and_object_lifecycle(compositor_pair) -> None:
    conn, comp = compositor_pair
    seen_globals: list[tuple[int, str, int]] = []

    comp.globals.append(
        # wl_compositor v4
        type(
            "G",
            (),
            {"name": 1, "interface": "wl_compositor", "version": 4},
        )()
    )

    def on_reg(event: str, args: tuple) -> None:
        if event == "global":
            seen_globals.append(args)

    with comp.serving():
        reg = conn.allocate_id("wl_registry", handler=on_reg)
        assert reg == CLIENT_ID_MIN
        conn.send(DISPLAY_ID, "get_registry", reg)
        conn.roundtrip(timeout=2.0)

        assert seen_globals == [(1, "wl_compositor", 4)]

        # Bind and then destroy a surface; delete_id recycles its client id.
        comp_id = conn.allocate_id("wl_compositor", version=4)
        conn.send(reg, "bind", 1, ("wl_compositor", 4, comp_id))
        surf_id = conn.allocate_id("wl_surface", version=4)
        conn.send(comp_id, "create_surface", surf_id)
        conn.send(surf_id, "destroy")
        conn.roundtrip(timeout=2.0)

        reused = conn.allocate_id("wl_surface", version=4)
        assert reused == surf_id


def test_connection_display_error_names_object_and_interface(compositor_pair) -> None:
    conn, comp = compositor_pair
    comp_id = conn.allocate_id("wl_compositor", version=4)
    comp.objects[comp_id] = (INTERFACES["wl_compositor"], 4)
    comp.send_event(DISPLAY_ID, "error", comp_id, 7, "bad surface request")

    with pytest.raises(DisplayError) as exc_info:
        conn.handle()
    assert str(comp_id) in str(exc_info.value)
    assert "wl_compositor" in str(exc_info.value)
    assert "bad surface request" in str(exc_info.value)
    assert conn.closed


def test_message_split_at_every_byte(compositor_pair) -> None:
    conn, comp = compositor_pair
    reg_events: list[tuple] = []
    reg = conn.allocate_id(
        "wl_registry", handler=lambda e, a: reg_events.append((e, a))
    )

    msg = INTERFACES["wl_registry"].event("global")
    wire, _ = marshal_message(reg, msg, (12, "xdg_wm_base", 5))

    for split in range(1, len(wire)):
        reg_events.clear()
        comp.send_raw(wire[:split])
        assert conn.handle() == 0
        comp.send_raw(wire[split:])
        assert conn.handle() == 1
        assert reg_events == [("global", (12, "xdg_wm_base", 5))]


@pytest.mark.parametrize("mode", ["before", "inside", "after"])
def test_fds_before_inside_and_after_message(compositor_pair, mode: str) -> None:
    conn, comp = compositor_pair
    received: list[bytes] = []

    seat = conn.allocate_id("wl_seat", version=5)
    kb = conn.allocate_id("wl_keyboard", version=5)
    comp.objects[seat] = (INTERFACES["wl_seat"], 5)
    comp.objects[kb] = (INTERFACES["wl_keyboard"], 5)

    def on_kb(event: str, args: tuple) -> None:
        if event == "keymap":
            fmt, fd_box, size = args
            assert fmt == 1
            with fd_box as fd:
                received.append(os.read(fd, size))

    conn.set_handler(kb, on_kb)

    r_fd, w_fd = os.pipe()
    os.write(w_fd, b"xkb_keymap{}")
    os.close(w_fd)

    keymap_wire, _ = marshal_message(
        kb, INTERFACES["wl_keyboard"].event("keymap"), (1, r_fd, 12)
    )
    ping_wire, _ = marshal_message(
        seat, INTERFACES["wl_seat"].event("name"), ("seat0",)
    )

    try:
        if mode == "before":
            # Fd arrives on an earlier message in the stream before keymap.
            comp.send_raw(ping_wire, fds=(r_fd,))
            assert conn.handle() == 1
            comp.send_raw(keymap_wire)
            assert conn.handle() == 1
        elif mode == "inside":
            # Keymap split in two; fd attached to the second half.
            mid = len(keymap_wire) // 2
            comp.send_raw(keymap_wire[:mid])
            assert conn.handle() == 0
            comp.send_raw(keymap_wire[mid:], fds=(r_fd,))
            assert conn.handle() == 1
        else:
            # Keymap bytes arrive first, fd arrives with the immediately following message.
            comp.sock.send(keymap_wire)
            comp.sock.sendmsg(
                [ping_wire],
                [(socket.SOL_SOCKET, socket.SCM_RIGHTS, array.array("i", [r_fd]))],
            )
            assert conn.handle() == 2
        assert received == [b"xkb_keymap{}"]
    finally:
        os.close(r_fd)


def test_unclaimed_received_fds_are_closed(compositor_pair) -> None:
    conn, comp = compositor_pair
    kb = conn.allocate_id("wl_keyboard", version=5)
    comp.objects[kb] = (INTERFACES["wl_keyboard"], 5)
    # Handler inspects nothing and does not call take().
    held_boxes = []
    conn.set_handler(kb, lambda _e, args: held_boxes.append(args[1]))

    r_fd, w_fd = os.pipe()
    try:
        comp.send_event(kb, "keymap", 1, r_fd, 4, fds=(r_fd,))
    finally:
        os.close(r_fd)

    conn.handle()
    assert len(held_boxes) == 1
    assert held_boxes[0].closed
    # Closing the write end wouldn't fail; reading EOF proves r_fd was closed?
    # Writing to w_fd must raise BrokenPipeError because the read end in conn was closed!
    try:
        with pytest.raises(BrokenPipeError):
            os.write(w_fd, b"x")
    finally:
        os.close(w_fd)


def test_server_created_new_id_registered(compositor_pair) -> None:
    conn, comp = compositor_pair
    dd = conn.allocate_id("wl_data_device", version=3)
    comp.objects[dd] = (INTERFACES["wl_data_device"], 3)
    offered: list[int] = []
    conn.set_handler(
        dd, lambda e, a: offered.append(a[0]) if e == "data_offer" else None
    )

    offer_id = SERVER_ID_MIN
    comp.send_event(dd, "data_offer", offer_id)
    conn.handle()
    assert offered == [offer_id]
    assert conn.interface_of(offer_id) == "wl_data_offer"


def test_partial_writes_buffered_and_event_loop(compositor_pair) -> None:
    conn, comp = compositor_pair
    reg = conn.allocate_id("wl_registry")
    conn.send(DISPLAY_ID, "get_registry", reg)
    # Force buffering by shrinking send buffer and sending many requests, or
    # testing EventLoop integration directly.
    with EventLoop() as loop:
        comp.globals.append(
            type("G", (), {"name": 1, "interface": "wl_compositor", "version": 4})()
        )
        seen: list[tuple] = []
        conn.set_handler(
            reg,
            lambda e, a: (seen.append((e, a)), loop.stop()) if e == "global" else None,
        )
        conn.attach(loop)
        comp.process()
        loop.run()
        assert seen == [("global", (1, "wl_compositor", 4))]


def test_partial_write_queue_flushes(monkeypatch, compositor_pair) -> None:
    conn, comp = compositor_pair
    calls = 0

    def flaky_send(data: bytes) -> int:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise BlockingIOError
        if calls == 2:
            return real_sock.send(data[:4])
        return real_sock.send(data)

    # Exercise _enqueue_write + flush() on partial writes via monkeypatched sock.
    real_sock = conn._sock
    assert real_sock is not None

    class WrapperSock:
        def __getattr__(self, name: str):
            return getattr(real_sock, name)

        def send(self, data: bytes) -> int:
            return flaky_send(data)

    conn._sock = WrapperSock()  # type: ignore[assignment]
    cb = conn.allocate_id("wl_callback")
    conn.send(DISPLAY_ID, "sync", cb)
    assert conn.has_pending_writes
    assert not conn.flush()  # wrote 4 bytes, 8 left before BlockingIOError
    assert conn.has_pending_writes
    assert conn.flush()  # wrote remaining 8 bytes
    assert not conn.has_pending_writes
    assert comp.process() == 1


@pytest.mark.parametrize(
    "payload",
    [
        # Huge size > available bytes + EOF
        pack_header(DISPLAY_ID, 0, 1024) + b"\x00" * 16,
        # Size < 8
        struct.pack("=II", DISPLAY_ID, (4 << 16) | 0),
        # Unaligned size
        struct.pack("=II", DISPLAY_ID, (10 << 16) | 0) + b"\x00\x00",
        # Unknown object id
        pack_header(99999, 0, 8),
        # Unknown opcode on wl_display
        pack_header(DISPLAY_ID, 99, 8),
        # Wrong size for wl_display.delete_id (expects 12, given 8)
        pack_header(DISPLAY_ID, 1, 8),
        # Garbage bytes
        b"\xff" * 64,
    ],
)
def test_hostile_input_closes_connection_cleanly(payload: bytes) -> None:
    c_sock, s_sock = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
    conn = Connection(c_sock)
    try:
        s_sock.sendall(payload)
        s_sock.close()
        with pytest.raises(WaylandError):
            conn.handle()
        assert conn.closed
    finally:
        conn.close()
        s_sock.close()


def test_random_bytes_never_raise_non_wayland_error() -> None:
    rng = random.Random(20261225)
    for _ in range(100):
        c_sock, s_sock = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
        conn = Connection(c_sock)
        try:
            s_sock.sendall(rng.randbytes(rng.randint(1, 256)))
            s_sock.close()
            try:
                while not conn.closed:
                    conn.handle()
            except WaylandError:
                pass
            assert conn.closed
        finally:
            conn.close()
            s_sock.close()


def test_connect_requires_xdg_runtime_dir_when_no_socket(monkeypatch) -> None:
    monkeypatch.delenv("WAYLAND_SOCKET", raising=False)
    monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)
    with pytest.raises(WaylandError, match="XDG_RUNTIME_DIR"):
        Connection.connect()


def test_clean_eof_raises_connection_closed(compositor_pair) -> None:
    conn, comp = compositor_pair
    comp.sock.close()
    with pytest.raises(ConnectionClosedError):
        conn.handle()
    assert conn.closed


def test_a_server_uses_a_destroyed_id_again(compositor_pair):
    conn, comp = compositor_pair
    device = conn.allocate_id("wl_data_device", version=3)
    seen: list[int] = []
    conn.set_handler(device, lambda event, args: seen.append(args[0]))
    comp.objects[device] = (INTERFACES["wl_data_device"], 3)
    offer = comp.allocate_server_id("wl_data_offer", 3)
    for _ in range(3):
        comp.send_event(device, "data_offer", offer)
        conn.handle()
        conn.send(offer, "destroy")  # no delete_id follows for a server's id
    assert seen == [offer] * 3
