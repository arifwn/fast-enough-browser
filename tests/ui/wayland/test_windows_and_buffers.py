"""Phase 1 tests: registry globals, SHM double-buffering, Window and scaling."""

from __future__ import annotations

import mmap
import socket
import struct

import pytest

from fastenough.ui.wayland import (
    FORMAT_ABGR8888,
    FORMAT_ARGB8888,
    Connection,
    Display,
    MissingGlobalError,
    ResizeEdge,
    ToplevelState,
)
from tests.ui.wayland.conftest import DEFAULT_GLOBALS, FakeCompositor, GlobalSpec


def _configure_window(
    disp: Display,
    comp: FakeCompositor,
    win,
    *,
    serial: int,
    width: int,
    height: int,
    states: tuple[int, ...] = (),
) -> None:
    states_bytes = struct.pack(f"={len(states)}I", *states) if states else b""
    comp.send_event(win.toplevel_oid, "configure", width, height, states_bytes)
    comp.send_event(win.xdg_surface_oid, "configure", serial)
    disp.handle()


def test_registry_binds_min_versions_and_records_optionals(display_factory) -> None:
    # Offer versions higher and lower than client's desired max, omit decoration mgr.
    globals_list = [
        GlobalSpec(1, "wl_compositor", 4),  # lower than client's 6
        GlobalSpec(2, "wl_shm", 2),  # higher than client's 1
        GlobalSpec(3, "xdg_wm_base", 7),  # higher than client's 6
        GlobalSpec(4, "wl_seat", 5),
        GlobalSpec(5, "wl_output", 4),
    ]
    disp, comp = display_factory(globals_list)
    assert disp.compositor_version == 4
    assert disp.shm_version == 1
    assert disp.wm_base_version == 6
    assert disp.seat_version == 5
    assert not disp.has_fractional_scale
    assert not disp.has_viewporter
    assert not disp.has_cursor_shape
    assert not disp.has_decoration_manager

    # xdg_wm_base.ping is answered with pong.
    comp.send_event(disp.wm_base_oid, "ping", 12345)
    disp.handle()
    comp.process()
    pongs = [r for r in comp.requests if r.name == "pong"]
    assert len(pongs) == 1
    assert pongs[0].args == (12345,)


def test_missing_required_globals_raises_with_names() -> None:
    c_sock, s_sock = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
    conn = Connection(c_sock)
    # Only wl_compositor present; wl_shm, xdg_wm_base, wl_seat missing.
    comp = FakeCompositor(s_sock, globals_list=[GlobalSpec(1, "wl_compositor", 4)])
    try:
        with comp.serving(), pytest.raises(MissingGlobalError) as exc_info:
            Display(conn)
        msg = str(exc_info.value)
        assert "wl_shm" in msg
        assert "xdg_wm_base" in msg
        assert "wl_seat" in msg
        assert "wl_compositor" not in msg
    finally:
        conn.close()
        comp.close()


@pytest.mark.parametrize(
    ("shm_formats", "expected_fmt", "expected_pixels"),
    [
        # ABGR8888: RGBA bytes (0x10, 0x20, 0x30, 0xff) kept verbatim.
        ([0, 1, FORMAT_ABGR8888], FORMAT_ABGR8888, b"\x10\x20\x30\xff" * 4),
        # ARGB8888 fallback: RGBA swapped to BGRA.
        ([0, 1], FORMAT_ARGB8888, b"\x30\x20\x10\xff" * 4),
    ],
)
def test_shm_format_selection_and_pixel_layout(
    display_factory, shm_formats, expected_fmt, expected_pixels
) -> None:
    disp, comp = display_factory(shm_formats=shm_formats)
    assert disp.preferred_shm_format == expected_fmt

    win = disp.create_window(width=2, height=2)
    comp.process()
    _configure_window(disp, comp, win, serial=1, width=2, height=2)

    rgba = b"\x10\x20\x30\xff" * 4
    assert win.present(rgba, 2, 2)
    comp.process()

    pool_reqs = [r for r in comp.requests if r.name == "create_pool"]
    assert len(pool_reqs) == 1
    fd = pool_reqs[0].fds[0]
    buf_reqs = [r for r in comp.requests if r.name == "create_buffer"]
    assert buf_reqs[0].args[5] == expected_fmt
    with mmap.mmap(fd, 2 * 2 * 4 * 2, prot=mmap.PROT_READ) as mm:
        assert mm[: len(expected_pixels)] == expected_pixels


def test_double_buffer_release_and_frame_callback_throttling(display_factory) -> None:
    disp, comp = display_factory()
    win = disp.create_window(width=4, height=4)
    comp.process()

    # Unconfigured window refuses present().
    rgba = b"\x01\x02\x03\xff" * 16
    assert not win.present(rgba, 4, 4)

    _configure_window(disp, comp, win, serial=10, width=4, height=4)
    assert win.present(rgba, 4, 4, damage=[(1, 1, 2, 2), (0, 0, 0, 0)])
    comp.process()

    # Frame callback pending -> cannot draw faster than compositor shows it.
    assert win.frame_pending
    assert not win.present(rgba, 4, 4)

    # Check damage_buffer sent only the non-empty clamped rectangle.
    dmg_reqs = [r for r in comp.requests if r.name == "damage_buffer"]
    assert [r.args for r in dmg_reqs] == [(1, 1, 2, 2)]

    # Fire frame callback while buffer 0 is NOT yet released -> uses buffer 1.
    frame_cbs = [r.args[0] for r in comp.requests if r.name == "frame"]
    assert len(frame_cbs) == 1
    comp.send_event(frame_cbs[0], "done", 0)
    disp.handle()
    assert not win.frame_pending

    attaches_before = [r.args[0] for r in comp.requests if r.name == "attach"]
    assert win.present(rgba, 4, 4)
    comp.process()
    attaches_after = [r.args[0] for r in comp.requests if r.name == "attach"]
    buf0, buf1 = attaches_after[0], attaches_after[1]
    assert buf0 != buf1
    assert len(attaches_before) == 1

    # Now BOTH buf0 and buf1 are busy! Even after frame callback fires,
    # present() must refuse to touch either buffer until a release arrives.
    frame_cbs2 = [r.args[0] for r in comp.requests if r.name == "frame"]
    comp.send_event(frame_cbs2[1], "done", 0)
    disp.handle()
    assert not win.frame_pending
    assert not win.can_present(4, 4)
    assert not win.present(rgba, 4, 4)

    # Release buf0 -> now present() succeeds and reuses buf0.
    comp.send_event(buf0, "release")
    disp.handle()
    assert win.can_present(4, 4)
    assert win.present(rgba, 4, 4)
    comp.process()
    attaches_final = [r.args[0] for r in comp.requests if r.name == "attach"]
    assert attaches_final[-1] == buf0


def test_configure_storm_and_resize_to_zero(display_factory) -> None:
    disp, comp = display_factory()
    win = disp.create_window(width=640, height=480)
    comp.process()

    # Send 5 configure events in a single burst (configure storm).
    for i in range(1, 5):
        comp.send_event(
            win.toplevel_oid,
            "configure",
            300 + i * 50,
            200 + i * 40,
            struct.pack("=I", ToplevelState.RESIZING),
        )
        comp.send_event(win.xdg_surface_oid, "configure", 100 + i)
    # Final configure with width=0, height=0 (client keeps last size 500x360)
    # and MAXIMIZED | ACTIVATED | TILED_LEFT states.
    states = (
        ToplevelState.MAXIMIZED,
        ToplevelState.ACTIVATED,
        ToplevelState.TILED_LEFT,
    )
    comp.send_event(
        win.toplevel_oid, "configure", 0, 0, struct.pack(f"={len(states)}I", *states)
    )
    comp.send_event(win.xdg_surface_oid, "configure", 105)
    disp.handle()

    assert (win.width, win.height) == (500, 360)
    cfg = win.configure_state
    assert cfg is not None
    assert cfg.serial == 105
    assert cfg.maximized
    assert cfg.activated
    assert cfg.tiled_left
    assert not cfg.fullscreen
    assert cfg.tiled_edges == frozenset({"left"})

    # Only the latest serial (105) is acked when presenting.
    rgba = b"\x00\x00\x00\xff" * (500 * 360)
    assert win.present(rgba, 500, 360)
    comp.process()
    acks = [r.args[0] for r in comp.requests if r.name == "ack_configure"]
    assert acks == [105]


def test_window_geometry_input_region_and_wm_requests(display_factory) -> None:
    disp, comp = display_factory()
    closed_events: list[bool] = []
    win = disp.create_window(
        width=400,
        height=300,
        title="Fastenough",
        app_id="org.fastenough.Browser",
        min_size=(200, 150),
        margin=16,
        resize_border=8,
    )
    win.on_close = lambda: closed_events.append(True)
    comp.process()

    assert any(
        r.name == "set_title" and r.args == ("Fastenough",) for r in comp.requests
    )
    assert any(
        r.name == "set_app_id" and r.args == ("org.fastenough.Browser",)
        for r in comp.requests
    )
    assert any(r.name == "set_min_size" and r.args == (200, 150) for r in comp.requests)

    _configure_window(disp, comp, win, serial=1, width=400, height=300)
    assert win.margins == (16, 16, 16, 16)
    assert win.surface_size == (432, 332)
    bw, bh = win.buffer_size()
    assert win.present(b"\xff\xff\xff\xff" * (bw * bh), bw, bh)
    comp.process()

    geoms = [r.args for r in comp.requests if r.name == "set_window_geometry"]
    assert geoms[-1] == (16, 16, 400, 300)
    # Input region covers visible window + 8px resize border inside the 16px margin.
    region_adds = [r.args for r in comp.requests if r.name == "add"]
    assert region_adds[-1] == (8, 8, 416, 316)

    # Maximizing drops transparent margins and resets input region to full surface.
    _configure_window(
        disp,
        comp,
        win,
        serial=2,
        width=800,
        height=600,
        states=(ToplevelState.MAXIMIZED,),
    )
    assert win.margins == (0, 0, 0, 0)
    assert win.surface_size == (800, 600)
    frame_cb = [r.args[0] for r in comp.requests if r.name == "frame"][-1]
    comp.send_event(frame_cb, "done", 0)
    disp.handle()
    assert win.present(b"\xff\xff\xff\xff" * (800 * 600), 800, 600)
    comp.process()
    assert [r.args for r in comp.requests if r.name == "set_window_geometry"][-1] == (
        0,
        0,
        800,
        600,
    )
    assert [r.args for r in comp.requests if r.name == "set_input_region"][-1] == (
        None,
    )

    # Interactive requests with input serial.
    win.move(42)
    win.resize(43, ResizeEdge.BOTTOM_RIGHT)
    win.set_maximized()
    win.unset_maximized()
    win.set_minimized()
    win.show_window_menu(44, 20, 10)
    comp.process()

    names_and_args = [(r.name, r.args) for r in comp.requests[-6:]]
    assert names_and_args == [
        ("move", (disp.seat_oid, 42)),
        ("resize", (disp.seat_oid, 43, int(ResizeEdge.BOTTOM_RIGHT))),
        ("set_maximized", ()),
        ("unset_maximized", ()),
        ("set_minimized", ()),
        ("show_window_menu", (disp.seat_oid, 44, 20, 10)),
    ]

    comp.send_event(win.toplevel_oid, "close")
    disp.handle()
    assert win.close_requested
    assert closed_events == [True]


def test_fractional_scaling_and_scale_change(display_factory) -> None:
    disp, comp = display_factory()
    assert disp.has_fractional_scale
    win = disp.create_window(width=100, height=50)
    scales: list[float] = []
    win.on_scale_change = scales.append
    comp.process()

    fs_reqs = [r for r in comp.requests if r.name == "get_fractional_scale"]
    vp_reqs = [r for r in comp.requests if r.name == "get_viewport"]
    assert len(fs_reqs) == 1
    assert len(vp_reqs) == 1
    fs_oid = fs_reqs[0].args[0]

    # Compositor sets 1.5x scale (180 / 120).
    comp.send_event(fs_oid, "preferred_scale", 180)
    _configure_window(disp, comp, win, serial=1, width=100, height=50)
    assert win.scale == pytest.approx(1.5)
    assert win.buffer_size() == (150, 75)
    assert scales == [1.5]

    assert win.present(b"\x00\x00\x00\xff" * (150 * 75), 150, 75)
    comp.process()
    assert any(
        r.name == "set_destination" and r.args == (100, 50) for r in comp.requests
    )
    assert any(r.name == "set_buffer_scale" and r.args == (1,) for r in comp.requests)

    # Scale changes to 1.25x (150 / 120) -> new buffer size 125x63 (rounded).
    comp.send_event(fs_oid, "preferred_scale", 150)
    disp.handle()
    assert win.scale == pytest.approx(1.25)
    assert win.buffer_size() == (125, 63)
    assert scales == [1.5, 1.25]


def test_integer_output_scaling_fallback(display_factory) -> None:
    globals_without_fractional = [
        g
        for g in DEFAULT_GLOBALS
        if g.interface not in ("wp_fractional_scale_manager_v1", "wp_viewporter")
    ]
    globals_without_fractional.append(GlobalSpec(9, "wl_output", 4))
    disp, comp = display_factory(globals_without_fractional, output_scales={5: 1, 9: 2})
    assert not disp.has_fractional_scale

    win = disp.create_window(width=100, height=50)
    scales: list[float] = []
    win.on_scale_change = scales.append
    comp.process()

    out1, out2 = disp.outputs[0].oid, disp.outputs[1].oid
    comp.send_event(win.surface_oid, "enter", out1)
    _configure_window(disp, comp, win, serial=1, width=100, height=50)
    assert win.scale == 1.0
    assert win.buffer_size() == (100, 50)

    # Window enters 2x output -> scale becomes 2 and set_buffer_scale(2) sent.
    comp.send_event(win.surface_oid, "enter", out2)
    disp.handle()
    assert win.scale == 2.0
    assert win.buffer_size() == (200, 100)
    assert scales == [2.0]

    assert win.present(b"\x00\x00\x00\xff" * (200 * 100), 200, 100)
    comp.process()
    assert any(r.name == "set_buffer_scale" and r.args == (2,) for r in comp.requests)

    # Output 2's scale dynamically changes to 3 -> window scale updates to 3.
    comp.send_event(out2, "scale", 3)
    disp.handle()
    assert win.scale == 3.0
    assert win.buffer_size() == (300, 150)

    # Surface leaves output 2 -> drops back to output 1's scale (1).
    comp.send_event(win.surface_oid, "leave", out2)
    disp.handle()
    assert win.scale == 1.0
    assert win.buffer_size() == (100, 50)
