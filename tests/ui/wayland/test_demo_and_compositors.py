"""Phase 4 tests: WaylandDemo on FakeCompositor and headless compositor checks."""

from __future__ import annotations

import io
import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from fastenough.ui.loop import EventLoop
from fastenough.ui.wayland import BTN_LEFT, Display, ResizeEdge
from fastenough.ui.wayland.demo import WaylandDemo

_DATA = Path(__file__).resolve().parent / "data"


def test_demo_interaction_against_fake_compositor(display_factory) -> None:
    disp, comp = display_factory(seat_capabilities=3)
    out = io.StringIO()

    with EventLoop() as loop:
        disp.attach(loop)
        demo = WaylandDemo(disp, loop, out=out)
        comp.process()

        # Send initial configure.
        comp.send_event(demo.window.toplevel_oid, "configure", 640, 420, b"")
        comp.send_event(demo.window.xdg_surface_oid, "configure", 1)
        disp.handle()
        demo.draw()
        comp.process()
        assert demo.frames_drawn == 1

        # Load a keymap so key events decode.
        km_bytes = (_DATA / "us.xkb").read_bytes() + b"\x00"
        km_fd = os.memfd_create("demo-km")
        try:
            os.ftruncate(km_fd, len(km_bytes))
            os.write(km_fd, km_bytes)
            os.lseek(km_fd, 0, os.SEEK_SET)
            comp.send_event(
                disp.seat.keyboard_oid, "keymap", 1, km_fd, len(km_bytes), fds=(km_fd,)
            )
        finally:
            os.close(km_fd)
        comp.send_event(
            disp.seat.keyboard_oid, "enter", 10, demo.window.surface_oid, b""
        )
        comp.send_event(disp.seat.keyboard_oid, "modifiers", 11, 0, 0, 0, 0)
        comp.send_event(disp.seat.keyboard_oid, "key", 12, 100, 30, 1)  # 'a'
        disp.handle()
        assert demo.typed == "a"
        assert demo.color_index == 1

        # Fire frame callback so demo can redraw after key press.
        frame_cb = [r.args[0] for r in comp.requests if r.name == "frame"][-1]
        comp.send_event(frame_cb, "done", 0)
        disp.handle()
        demo.draw()
        comp.process()
        assert demo.frames_drawn == 2

        # Pointer drag on titlebar -> move; click on right margin -> resize;
        # click maximize button -> set_maximized; click close button -> stop.
        ptr_oid = disp.seat.pointer_oid
        assert ptr_oid is not None
        # Title bar center: margin=16, visible x=100 -> sx=116, sy=16+20=36
        comp.send_event(ptr_oid, "enter", 20, demo.window.surface_oid, 116.0, 36.0)
        comp.send_event(ptr_oid, "button", 21, 101, BTN_LEFT, 1)
        comp.send_event(ptr_oid, "button", 22, 102, BTN_LEFT, 0)
        comp.send_event(ptr_oid, "frame")
        # Right resize edge: vx1 = 16 + 640 = 656, inside [648..664] -> sx=656, sy=200
        comp.send_event(ptr_oid, "motion", 103, 656.0, 200.0)
        comp.send_event(ptr_oid, "button", 23, 104, BTN_LEFT, 1)
        comp.send_event(ptr_oid, "button", 24, 105, BTN_LEFT, 0)
        comp.send_event(ptr_oid, "frame")
        # Maximize button: close_x = 640 - 8 - 24 = 608, max_x = 608 - 8 - 24 = 576
        # sx = 16 + 576 + 12 = 604, sy = 16 + 20 = 36
        comp.send_event(ptr_oid, "motion", 106, 604.0, 36.0)
        comp.send_event(ptr_oid, "button", 25, 107, BTN_LEFT, 1)
        comp.send_event(ptr_oid, "button", 26, 108, BTN_LEFT, 0)
        comp.send_event(ptr_oid, "frame")
        # Close button: sx = 16 + 608 + 12 = 636, sy = 36
        comp.send_event(ptr_oid, "motion", 109, 636.0, 36.0)
        comp.send_event(ptr_oid, "button", 27, 110, BTN_LEFT, 1)
        comp.send_event(ptr_oid, "frame")

        loop.call_later(0.05, loop.stop)
        loop.run()
        comp.process()

    assert any(r.name == "move" for r in comp.requests)
    assert any(
        r.name == "resize" and r.args[2] == int(ResizeEdge.RIGHT) for r in comp.requests
    )
    assert any(r.name == "set_maximized" for r in comp.requests)
    text_out = out.getvalue()
    assert "typed='a'" in text_out
    assert "pointer:" in text_out
    assert "close button clicked" in text_out


def _wait_for_socket(path: Path, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if path.exists():
            return
        time.sleep(0.05)
    raise TimeoutError(f"headless compositor socket {path} did not appear")


def _run_headless_client_smoke(runtime_dir: Path, display_name: str) -> None:
    old_runtime = os.environ.get("XDG_RUNTIME_DIR")
    old_display = os.environ.get("WAYLAND_DISPLAY")
    os.environ["XDG_RUNTIME_DIR"] = str(runtime_dir)
    os.environ["WAYLAND_DISPLAY"] = display_name
    try:
        disp = Display.connect()
        try:
            win = disp.create_window(width=320, height=240, title="compositor-smoke")
            with EventLoop() as loop:
                disp.attach(loop)

                def _on_cfg(_cfg) -> None:
                    bw, bh = win.buffer_size()
                    if win.present(b"\x40\x80\xc0\xff" * (bw * bh), bw, bh):
                        disp.flush()
                        loop.call_later(0.05, loop.stop)

                win.on_configure = _on_cfg
                loop.call_later(2.0, loop.stop)
                loop.run()
            assert win.configured
        finally:
            disp.close()
    finally:
        if old_runtime is None:
            os.environ.pop("XDG_RUNTIME_DIR", None)
        else:
            os.environ["XDG_RUNTIME_DIR"] = old_runtime
        if old_display is None:
            os.environ.pop("WAYLAND_DISPLAY", None)
        else:
            os.environ["WAYLAND_DISPLAY"] = old_display


@pytest.mark.compositor
@pytest.mark.slow
@pytest.mark.skipif(shutil.which("weston") is None, reason="weston is not installed")
def test_headless_weston_compositor(tmp_path: Path) -> None:
    runtime = tmp_path / "run"
    runtime.mkdir(mode=0o700)
    sock_name = "wayland-fastenough-test"
    env = dict(os.environ, XDG_RUNTIME_DIR=str(runtime))
    proc = subprocess.Popen(
        ["weston", "--backend=headless", f"--socket={sock_name}", "--no-config"],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    try:
        _wait_for_socket(runtime / sock_name)
        _run_headless_client_smoke(runtime, sock_name)
    finally:
        proc.terminate()
        proc.wait(timeout=5)


@pytest.mark.compositor
@pytest.mark.slow
@pytest.mark.skipif(shutil.which("sway") is None, reason="sway is not installed")
def test_headless_sway_compositor(tmp_path: Path) -> None:
    runtime = tmp_path / "run"
    runtime.mkdir(mode=0o700)
    cfg = tmp_path / "sway.cfg"
    cfg.write_text("output HEADLESS-1 resolution 800x600\n", encoding="utf-8")
    env = dict(
        os.environ,
        XDG_RUNTIME_DIR=str(runtime),
        WLR_BACKENDS="headless",
        WLR_LIBINPUT_NO_DEVICES="1",
    )
    proc = subprocess.Popen(
        ["sway", "-c", str(cfg)],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    try:
        deadline = time.monotonic() + 5.0
        sock_name = ""
        while time.monotonic() < deadline:
            sockets = sorted(runtime.glob("wayland-*"))
            if sockets:
                sock_name = sockets[0].name
                break
            time.sleep(0.05)
        assert sock_name, "sway headless socket did not appear"
        _run_headless_client_smoke(runtime, sock_name)
    finally:
        proc.terminate()
        proc.wait(timeout=5)
