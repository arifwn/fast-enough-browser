"""Phase 2 tests: wl_pointer frames, cursor shape protocol and Xcursor themes."""

from __future__ import annotations

import mmap
import struct
from pathlib import Path

import pytest

from fastenough.ui.wayland import (
    AXIS_HORIZONTAL,
    AXIS_SOURCE_FINGER,
    AXIS_SOURCE_WHEEL,
    AXIS_VERTICAL,
    BTN_LEFT,
    CursorManager,
    PointerFrame,
    builtin_arrow_cursor,
    find_cursor_file,
    parse_xcursor,
)
from tests.ui.wayland.conftest import DEFAULT_GLOBALS, GlobalSpec


def _build_xcursor_bytes(
    entries: list[tuple[int, int, int, int, int, bytes]],
    *,
    include_comment: bool = False,
) -> bytes:
    """Build a valid Xcursor binary file.

    Each entry is ``(nominal, width, height, xhot, yhot, pixels_argb)``.
    """
    toc_entries: list[tuple[int, int, bytes]] = []
    if include_comment:
        comment = b"test"
        c_hdr = struct.pack("<IIII", 20, 0xFFFE0001, 1, 1) + struct.pack(
            "<I", len(comment)
        )
        toc_entries.append((0xFFFE0001, 1, c_hdr + comment))
    for nominal, w, h, xh, yh, px in entries:
        assert len(px) == w * h * 4
        img_hdr = struct.pack("<9I", 36, 0xFFFD0002, nominal, 1, w, h, xh, yh, 50)
        toc_entries.append((0xFFFD0002, nominal, img_hdr + px))

    header_size = 16
    ntoc = len(toc_entries)
    pos = header_size + ntoc * 12
    toc_bytes = bytearray()
    body = bytearray()
    for etype, sub, chunk in toc_entries:
        toc_bytes.extend(struct.pack("<3I", etype, sub, pos))
        body.extend(chunk)
        pos += len(chunk)

    header = struct.pack("<4sIII", b"Xcur", header_size, 0x10000, ntoc)
    return bytes(header + toc_bytes + body)


def test_pointer_frames_and_axis_value120(display_factory) -> None:
    disp, comp = display_factory(seat_capabilities=1)
    assert disp.seat.pointer_oid is not None
    ptr_oid = disp.seat.pointer_oid

    frames: list[PointerFrame] = []
    disp.seat.on_pointer_frame = frames.append

    win = disp.create_window(width=400, height=300)
    comp.process()

    # Enter + motion + button press grouped in one frame.
    comp.send_event(ptr_oid, "enter", 101, win.surface_oid, 12.5, 24.25)
    comp.send_event(ptr_oid, "motion", 1000, 15.0, 26.5)
    comp.send_event(ptr_oid, "button", 102, 1001, BTN_LEFT, 1)
    disp.handle()
    assert frames == []  # held until wl_pointer.frame

    comp.send_event(ptr_oid, "frame")
    disp.handle()
    assert len(frames) == 1
    f = frames[0]
    assert f.surface_oid == win.surface_oid
    assert f.entered
    assert f.enter_serial == 101
    assert f.moved
    assert f.motion_time == 1000
    assert (f.x, f.y) == (15.0, 26.5)
    assert len(f.buttons) == 1
    assert f.buttons[0].button == BTN_LEFT
    assert f.buttons[0].pressed

    # Scroll frame with axis_source, vertical + horizontal axis_value120 and stop.
    comp.send_event(ptr_oid, "axis_source", AXIS_SOURCE_FINGER)
    comp.send_event(ptr_oid, "axis", 1010, AXIS_VERTICAL, 15.0)
    comp.send_event(ptr_oid, "axis_value120", AXIS_VERTICAL, 120)
    comp.send_event(ptr_oid, "axis", 1010, AXIS_HORIZONTAL, -5.0)
    comp.send_event(ptr_oid, "axis_stop", 1010, AXIS_HORIZONTAL)
    comp.send_event(ptr_oid, "frame")
    disp.handle()

    f2 = frames[1]
    assert f2.axis_source == AXIS_SOURCE_FINGER
    by_axis = {a.axis: a for a in f2.axes}
    assert by_axis[AXIS_VERTICAL].value == 15.0
    assert by_axis[AXIS_VERTICAL].value120 == 120
    assert not by_axis[AXIS_VERTICAL].stopped
    assert by_axis[AXIS_HORIZONTAL].value == -5.0
    assert by_axis[AXIS_HORIZONTAL].stopped

    # Leave frame clears focus.
    comp.send_event(ptr_oid, "leave", 103, win.surface_oid)
    comp.send_event(ptr_oid, "frame")
    disp.handle()
    f3 = frames[2]
    assert f3.left
    assert f3.leave_serial == 103
    assert f3.left_surface_oid == win.surface_oid
    assert f3.surface_oid is None

    # Losing pointer capability releases wl_pointer.
    comp.send_event(disp.seat_oid, "capabilities", 0)
    disp.handle()
    comp.process()
    assert disp.seat.pointer_oid is None
    assert any(r.oid == ptr_oid and r.name == "release" for r in comp.requests)


def test_pointer_axis_discrete_on_older_seat(display_factory) -> None:
    globals_v5 = [
        GlobalSpec(g.name, g.interface, 5 if g.interface == "wl_seat" else g.version)
        for g in DEFAULT_GLOBALS
    ]
    disp, comp = display_factory(globals_v5, seat_capabilities=1)
    ptr_oid = disp.seat.pointer_oid
    assert ptr_oid is not None

    frames: list[PointerFrame] = []
    disp.seat.on_pointer_frame = frames.append

    comp.send_event(ptr_oid, "axis_source", AXIS_SOURCE_WHEEL)
    comp.send_event(ptr_oid, "axis", 500, AXIS_VERTICAL, 15.0)
    comp.send_event(ptr_oid, "axis_discrete", AXIS_VERTICAL, 1)
    comp.send_event(ptr_oid, "frame")
    disp.handle()

    assert len(frames) == 1
    assert frames[0].axis_source == AXIS_SOURCE_WHEEL
    assert frames[0].axes[0].discrete == 1


def test_cursor_shape_protocol_path(display_factory) -> None:
    disp, comp = display_factory(seat_capabilities=1)
    assert disp.has_cursor_shape
    assert disp.seat.cursor is not None
    assert disp.seat.cursor.uses_shape_protocol

    ptr_oid = disp.seat.pointer_oid
    assert ptr_oid is not None
    win = disp.create_window(width=200, height=200)
    comp.process()

    comp.send_event(ptr_oid, "enter", 77, win.surface_oid, 10.0, 10.0)
    comp.send_event(ptr_oid, "frame")
    disp.handle()

    disp.seat.set_cursor("pointer")
    disp.seat.set_cursor("unknown_cursor_falls_back_to_default")
    comp.process()

    set_shapes = [r for r in comp.requests if r.name == "set_shape"]
    assert [r.args for r in set_shapes] == [(77, 4), (77, 1)]


def test_xcursor_reader_and_invalid_inputs() -> None:
    px24 = b"\x00\x00\xff\xff" * (24 * 24)
    px48 = b"\xff\x00\x00\xff" * (48 * 48)
    raw = _build_xcursor_bytes(
        [
            (24, 24, 24, 3, 2, px24),
            (48, 48, 48, 6, 4, px48),
        ],
        include_comment=True,
    )
    images = parse_xcursor(raw)
    assert len(images) == 2
    assert (images[0].nominal_size, images[0].hotspot_x, images[0].hotspot_y) == (
        24,
        3,
        2,
    )
    assert images[0].pixels_argb == px24
    assert images[1].pixels_argb == px48

    with pytest.raises(ValueError, match="magic"):
        parse_xcursor(b"NOT_XCUR" + b"\x00" * 16)
    with pytest.raises(ValueError, match="truncated"):
        parse_xcursor(b"Xcur")


def test_xcursor_theme_inheritance_scaling_and_fallback(
    tmp_path: Path, monkeypatch, display_factory
) -> None:
    # Build two themes: child theme inherits parent theme; parent has pointer cursor.
    child = tmp_path / "MyTheme"
    (child / "cursors").mkdir(parents=True)
    (child / "index.theme").write_text(
        "[Icon Theme]\nInherits=ParentTheme,Cycle\n", encoding="utf-8"
    )

    parent = tmp_path / "ParentTheme"
    (parent / "cursors").mkdir(parents=True)
    # Also test cycle handling in Inherits.
    (parent / "index.theme").write_text(
        "[Icon Theme]\nInherits=MyTheme\n", encoding="utf-8"
    )

    px24 = b"\x11\x22\x33\xff" * (4 * 4)
    px48 = b"\x44\x55\x66\xff" * (8 * 8)
    (parent / "cursors/hand2").write_bytes(
        _build_xcursor_bytes(
            [
                (24, 4, 4, 2, 2, px24),
                (48, 8, 8, 4, 4, px48),
            ]
        )
    )

    found = find_cursor_file(
        ("pointer", "hand2"), theme="MyTheme", search_dirs=[tmp_path]
    )
    assert found == parent / "cursors/hand2"

    # Display without wp_cursor_shape_manager_v1 and without wp_viewporter.
    no_shape_globals = [
        g
        for g in DEFAULT_GLOBALS
        if g.interface not in ("wp_cursor_shape_manager_v1", "wp_viewporter")
    ]
    monkeypatch.setenv("XCURSOR_THEME", "MyTheme")
    monkeypatch.setenv("XCURSOR_SIZE", "24")
    disp, comp = display_factory(no_shape_globals, seat_capabilities=1)
    assert not disp.has_cursor_shape
    ptr_oid = disp.seat.pointer_oid
    assert ptr_oid is not None

    # Inject our tmp_path search dir into the CursorManager.
    assert disp.seat.cursor is not None
    disp.seat.cursor.close()
    disp.seat.cursor = CursorManager(
        disp, ptr_oid, theme="MyTheme", base_size=24, search_dirs=[tmp_path]
    )
    win = disp.create_window(width=200, height=200)
    comp.process()
    comp.send_event(ptr_oid, "enter", 55, win.surface_oid, 5.0, 5.0)
    comp.send_event(ptr_oid, "frame")
    disp.handle()

    # Scale 2.0 picks the 48-size image (8x8 pixels, hotspot 4,4 -> 2,2 logical).
    disp.seat.set_cursor("pointer", scale=2.0)
    comp.process()

    set_cursors = [r for r in comp.requests if r.name == "set_cursor"]
    assert len(set_cursors) == 1
    serial, cursor_surf, hot_x, hot_y = set_cursors[0].args
    assert (serial, hot_x, hot_y) == (55, 2, 2)
    assert cursor_surf is not None
    assert any(
        r.oid == cursor_surf and r.name == "set_buffer_scale" and r.args == (2,)
        for r in comp.requests
    )

    pool_reqs = [r for r in comp.requests if r.name == "create_pool"]
    with mmap.mmap(pool_reqs[-1].fds[0], len(px48), prot=mmap.PROT_READ) as mm:
        assert mm[: len(px48)] == px48

    # Missing theme falls back to the built-in arrow cursor.
    disp.seat.cursor.close()
    disp.seat.cursor = CursorManager(
        disp,
        ptr_oid,
        theme="NoSuchTheme",
        base_size=24,
        search_dirs=[tmp_path / "empty"],
    )
    disp.seat.set_cursor("default", scale=1.0)
    comp.process()
    arrow = builtin_arrow_cursor(1)
    pool_reqs2 = [r for r in comp.requests if r.name == "create_pool"]
    with mmap.mmap(
        pool_reqs2[-1].fds[0], len(arrow.pixels_argb), prot=mmap.PROT_READ
    ) as mm:
        assert mm[: len(arrow.pixels_argb)] == arrow.pixels_argb
