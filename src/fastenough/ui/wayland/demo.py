"""Interactive Wayland layer demo: ``python -m fastenough.ui.wayland.demo``.

Opens a window with a pure-Python RGBA test pattern (no engine), supports
moving by dragging the title bar, resizing from the window edges, maximizing
and closing, changes colour on each key press while printing typed text and
pointer coordinates to the terminal, and tracks compositor scale changes.
"""

from __future__ import annotations

import argparse
import logging
import signal
import sys

from ..loop import EventLoop
from . import (
    BTN_LEFT,
    BTN_RIGHT,
    Display,
    KeyEvent,
    PointerFrame,
    ResizeEdge,
    WaylandError,
    WindowConfigure,
)

__all__ = ["WaylandDemo", "main"]

_KEYSYM_ESCAPE = 0xFF1B
_KEYSYM_BACKSPACE = 0xFF08
_KEYSYM_RETURN = 0xFF0D
_KEYSYM_TAB = 0xFF09

_PALETTE: tuple[tuple[int, int, int], ...] = (
    (46, 125, 210),
    (210, 92, 56),
    (54, 168, 112),
    (168, 84, 196),
    (214, 154, 42),
    (42, 166, 184),
)

_EDGE_CURSORS: dict[ResizeEdge, str] = {
    ResizeEdge.TOP: "n_resize",
    ResizeEdge.BOTTOM: "s_resize",
    ResizeEdge.LEFT: "w_resize",
    ResizeEdge.RIGHT: "e_resize",
    ResizeEdge.TOP_LEFT: "nw_resize",
    ResizeEdge.TOP_RIGHT: "ne_resize",
    ResizeEdge.BOTTOM_LEFT: "sw_resize",
    ResizeEdge.BOTTOM_RIGHT: "se_resize",
}

_TITLEBAR_HEIGHT = 40
_BUTTON_SIZE = 24


def _fill_rect(
    buf: bytearray,
    stride: int,
    width: int,
    height: int,
    x0: int,
    y0: int,
    rw: int,
    rh: int,
    rgba: bytes,
) -> None:
    cx0 = max(0, x0)
    cy0 = max(0, y0)
    cx1 = min(width, x0 + rw)
    cy1 = min(height, y0 + rh)
    if cx0 >= cx1 or cy0 >= cy1:
        return
    row_bytes = rgba * (cx1 - cx0)
    start_off = cx0 * 4
    end_off = cx1 * 4
    for y in range(cy0, cy1):
        base = y * stride
        buf[base + start_off : base + end_off] = row_bytes


def render_test_pattern(
    buf_w: int,
    buf_h: int,
    *,
    margins: tuple[int, int, int, int],
    scale: float,
    accent: tuple[int, int, int],
    pointer_xy: tuple[float, float] | None,
    activated: bool,
) -> bytearray:
    """Draw a pure-Python premultiplied RGBA test pattern into a fresh buffer."""
    buf = bytearray(buf_w * buf_h * 4)
    stride = buf_w * 4
    lm = round(margins[0] * scale)
    tm = round(margins[1] * scale)
    rm = round(margins[2] * scale)
    bm = round(margins[3] * scale)

    vx0 = lm
    vy0 = tm
    vx1 = max(vx0 + 1, buf_w - rm)
    vy1 = max(vy0 + 1, buf_h - bm)
    vw = vx1 - vx0
    vh = vy1 - vy0

    # Translucent drop shadow in the outer margin (premultiplied RGBA).
    shadow_pad = min(lm, tm, rm, bm)
    if shadow_pad > 0:
        steps = min(8, shadow_pad)
        for step in range(steps):
            pad = round((steps - step) * shadow_pad / steps)
            alpha = int(40 * (step + 1) / steps)
            sx0 = max(0, vx0 - pad)
            sy0 = max(0, vy0 - pad)
            sx1 = min(buf_w, vx1 + pad)
            sy1 = min(buf_h, vy1 + pad)
            _fill_rect(
                buf,
                stride,
                buf_w,
                buf_h,
                sx0,
                sy0,
                sx1 - sx0,
                sy1 - sy0,
                bytes((0, 0, 0, alpha)),
            )

    # Window background.
    _fill_rect(buf, stride, buf_w, buf_h, vx0, vy0, vw, vh, b"\xf4\xf5\xf7\xff")

    # Title bar.
    bar_h = min(vh, max(1, round(_TITLEBAR_HEIGHT * scale)))
    bar_col = b"\xe2\xe5\xea\xff" if activated else b"\xd2\xd5\xda\xff"
    _fill_rect(buf, stride, buf_w, buf_h, vx0, vy0, vw, bar_h, bar_col)
    _fill_rect(
        buf, stride, buf_w, buf_h, vx0, vy0 + bar_h - 1, vw, 1, b"\xb8\xbc\xc4\xff"
    )

    # Accent pill on the left of the title bar.
    pill_pad = max(2, round(8 * scale))
    pill_w = min(max(8, vw // 4), round(120 * scale))
    pill_h = max(4, bar_h - pill_pad * 2)
    _fill_rect(
        buf,
        stride,
        buf_w,
        buf_h,
        vx0 + pill_pad,
        vy0 + pill_pad,
        pill_w,
        pill_h,
        bytes((*accent, 255)),
    )

    # Maximize and close buttons on the right of the title bar.
    btn_s = max(6, round(_BUTTON_SIZE * scale))
    btn_y = vy0 + max(0, (bar_h - btn_s) // 2)
    close_x = vx1 - pill_pad - btn_s
    max_x = close_x - pill_pad - btn_s
    if max_x > vx0 + pill_pad + pill_w:
        _fill_rect(
            buf, stride, buf_w, buf_h, max_x, btn_y, btn_s, btn_s, b"\x58\x86\xc4\xff"
        )
        _fill_rect(
            buf,
            stride,
            buf_w,
            buf_h,
            max_x + max(1, btn_s // 4),
            btn_y + max(1, btn_s // 4),
            max(1, btn_s - 2 * max(1, btn_s // 4)),
            max(1, btn_s - 2 * max(1, btn_s // 4)),
            b"\xe2\xe5\xea\xff",
        )
    if close_x > vx0:
        _fill_rect(
            buf, stride, buf_w, buf_h, close_x, btn_y, btn_s, btn_s, b"\xd0\x50\x50\xff"
        )

    # Checkerboard test pattern in body.
    body_y0 = vy0 + bar_h
    body_h = max(0, vy1 - body_y0)
    tile = max(8, round(32 * scale))
    ar, ag, ab = accent
    c1 = bytes(
        (min(255, ar // 3 + 170), min(255, ag // 3 + 170), min(255, ab // 3 + 170), 255)
    )
    c2 = bytes(
        (min(255, ar // 2 + 120), min(255, ag // 2 + 120), min(255, ab // 2 + 120), 255)
    )
    for ty in range(0, body_h, tile):
        rh = min(tile, body_h - ty)
        row_idx = ty // tile
        for tx in range(0, vw, tile):
            rw = min(tile, vw - tx)
            col = c1 if ((tx // tile + row_idx) & 1) == 0 else c2
            _fill_rect(buf, stride, buf_w, buf_h, vx0 + tx, body_y0 + ty, rw, rh, col)

    # Accent border inside the visible window bounds.
    bw = max(1, round(2 * scale))
    acc = bytes((*accent, 255))
    _fill_rect(buf, stride, buf_w, buf_h, vx0, vy0, vw, bw, acc)
    _fill_rect(buf, stride, buf_w, buf_h, vx0, vy1 - bw, vw, bw, acc)
    _fill_rect(buf, stride, buf_w, buf_h, vx0, vy0, bw, vh, acc)
    _fill_rect(buf, stride, buf_w, buf_h, vx1 - bw, vy0, bw, vh, acc)

    # Pointer marker in buffer pixels.
    if pointer_xy is not None:
        px = round(pointer_xy[0] * scale)
        py = round(pointer_xy[1] * scale)
        half = max(4, round(8 * scale))
        thick = max(1, round(2 * scale))
        _fill_rect(
            buf,
            stride,
            buf_w,
            buf_h,
            px - half,
            py - thick // 2,
            half * 2,
            thick,
            b"\x14\x14\x14\xff",
        )
        _fill_rect(
            buf,
            stride,
            buf_w,
            buf_h,
            px - thick // 2,
            py - half,
            thick,
            half * 2,
            b"\x14\x14\x14\xff",
        )

    return buf


class WaylandDemo:
    """Interactive demo controller connecting :class:`Display`, :class:`Window` and :class:`EventLoop`."""

    def __init__(
        self,
        display: Display,
        loop: EventLoop,
        *,
        out: object = None,
    ) -> None:
        self.display = display
        self.loop = loop
        self._out = sys.stdout if out is None else out
        self.window = display.create_window(
            width=640,
            height=420,
            title="fastenough Wayland Demo",
            app_id="org.fastenough.WaylandDemo",
            min_size=(320, 220),
            margin=16,
            resize_border=8,
        )
        self.typed = ""
        self.color_index = 0
        self.pointer_xy: tuple[float, float] | None = None
        self.current_cursor = "default"
        self.frames_drawn = 0
        self._draw_queued = False
        self._dirty = False

        self.window.on_configure = self._on_configure
        self.window.on_close = self._on_close
        self.window.on_frame = self._on_frame
        self.window.on_scale_change = self._on_scale_change
        self.display.seat.on_pointer_frame = self._on_pointer_frame
        self.display.seat.on_key = self._on_key

    def _emit(self, line: str) -> None:
        print(line, file=self._out, flush=True)  # type: ignore[arg-type]

    def _resize_edge_at(self, sx: float, sy: float) -> ResizeEdge:
        left, top, right, bottom = self.window.margins
        if left == 0 and top == 0 and right == 0 and bottom == 0:
            return ResizeEdge.NONE
        vx0, vy0 = left, top
        vx1, vy1 = left + self.window.width, top + self.window.height
        zone = 8.0
        if sx < vx0 - zone or sx > vx1 + zone or sy < vy0 - zone or sy > vy1 + zone:
            return ResizeEdge.NONE
        edge = 0
        if sy < vy0 + zone:
            edge |= ResizeEdge.TOP
        elif sy > vy1 - zone:
            edge |= ResizeEdge.BOTTOM
        if sx < vx0 + zone:
            edge |= ResizeEdge.LEFT
        elif sx > vx1 - zone:
            edge |= ResizeEdge.RIGHT
        return ResizeEdge(edge)

    def _hit_titlebar_region(self, sx: float, sy: float) -> str | None:
        left, top, _, _ = self.window.margins
        lx = sx - left
        ly = sy - top
        if not (0 <= lx < self.window.width and 0 <= ly < _TITLEBAR_HEIGHT):
            return None
        pad = 8
        close_x = self.window.width - pad - _BUTTON_SIZE
        max_x = close_x - pad - _BUTTON_SIZE
        btn_top = (_TITLEBAR_HEIGHT - _BUTTON_SIZE) / 2
        btn_bot = btn_top + _BUTTON_SIZE
        if btn_top <= ly <= btn_bot:
            if close_x <= lx <= close_x + _BUTTON_SIZE:
                return "close"
            if max_x <= lx <= max_x + _BUTTON_SIZE:
                return "maximize"
        return "drag"

    def _on_configure(self, cfg: WindowConfigure) -> None:
        self._emit(
            f"configure: {cfg.width}x{cfg.height} scale={self.window.scale:.2f} "
            f"states={[s.name for s in sorted(cfg.states)]}"
        )
        self.request_draw()

    def _on_scale_change(self, scale: float) -> None:
        self._emit(f"scale changed: {scale:.3f} (buffer {self.window.buffer_size()})")
        self.request_draw()

    def _on_frame(self) -> None:
        if self._dirty:
            self.request_draw()

    def _on_close(self) -> None:
        self._emit("window closed by compositor")
        self.loop.stop()

    def _on_pointer_frame(self, frame: PointerFrame) -> None:
        if frame.left and frame.surface_oid is None:
            self.pointer_xy = None
            self.request_draw()
            return

        if frame.surface_oid == self.window.surface_oid:
            self.pointer_xy = (frame.x, frame.y)
            edge = self._resize_edge_at(frame.x, frame.y)
            desired_cursor = _EDGE_CURSORS.get(edge, "default")
            if frame.entered or desired_cursor != self.current_cursor:
                self.current_cursor = desired_cursor
                self.display.seat.set_cursor(desired_cursor, scale=self.window.scale)
            if frame.moved:
                self._emit(f"pointer: ({frame.x:.1f}, {frame.y:.1f})")
                self.request_draw()

            for btn in frame.buttons:
                if not btn.pressed:
                    continue
                if btn.button == BTN_LEFT:
                    if edge != ResizeEdge.NONE:
                        self._emit(f"resize requested: {edge.name}")
                        self.window.resize(btn.serial, edge)
                        continue
                    zone = self._hit_titlebar_region(frame.x, frame.y)
                    if zone == "close":
                        self._emit("close button clicked")
                        self.loop.stop()
                        return
                    if zone == "maximize":
                        if (
                            self.window.configure_state is not None
                            and self.window.configure_state.maximized
                        ):
                            self._emit("unset_maximized")
                            self.window.unset_maximized()
                        else:
                            self._emit("set_maximized")
                            self.window.set_maximized()
                    elif zone == "drag":
                        self._emit("move requested")
                        self.window.move(btn.serial)
                elif btn.button == BTN_RIGHT:
                    zone = self._hit_titlebar_region(frame.x, frame.y)
                    if zone == "drag":
                        self.window.show_window_menu(
                            btn.serial, round(frame.x), round(frame.y)
                        )

    def _on_key(self, ev: KeyEvent) -> None:
        if not ev.pressed:
            return
        self.color_index = (self.color_index + 1) % len(_PALETTE)
        if ev.keysym == _KEYSYM_ESCAPE:
            self._emit("Escape pressed, quitting")
            self.loop.stop()
            return
        if ev.keysym == _KEYSYM_BACKSPACE:
            self.typed = self.typed[:-1]
        elif ev.keysym == _KEYSYM_RETURN:
            self.typed += "\n"
        elif ev.keysym == _KEYSYM_TAB:
            self.typed += "\t"
        elif ev.text and ev.text.isprintable():
            self.typed += ev.text
        self._emit(
            f"key code={ev.keycode} group={ev.group} "
            f"sym={ev.keysym_name or hex(ev.keysym)} text={ev.text!r} "
            f"typed={self.typed!r}"
        )
        self.request_draw()

    def request_draw(self) -> None:
        self._dirty = True
        if not self._draw_queued:
            self._draw_queued = True
            self.loop.call_soon(self.draw)

    def draw(self) -> None:
        self._draw_queued = False
        if not self._dirty or self.window.closed:
            return
        bw, bh = self.window.buffer_size()
        if not self.window.can_present(bw, bh):
            return
        activated = (
            self.window.configure_state.activated
            if self.window.configure_state is not None
            else True
        )
        rgba = render_test_pattern(
            bw,
            bh,
            margins=self.window.margins,
            scale=self.window.scale,
            accent=_PALETTE[self.color_index],
            pointer_xy=self.pointer_xy,
            activated=activated,
        )
        if self.window.present(rgba, bw, bh):
            self._dirty = False
            self.frames_drawn += 1
            self.display.flush()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--seconds",
        type=float,
        default=None,
        help="exit cleanly after N seconds",
    )
    args = parser.parse_args(argv)

    try:
        display = Display.connect()
    except WaylandError as exc:
        print(f"cannot connect to Wayland display: {exc}", file=sys.stderr)
        return 1

    with EventLoop() as loop:
        WaylandDemo(display, loop)

        def _on_error(exc: Exception) -> None:
            logging.getLogger("fastenough.ui").error(
                "Wayland connection ended: %s", exc
            )
            loop.stop()

        display.attach(loop, on_error=_on_error)
        for sig in (signal.SIGINT, signal.SIGTERM):
            loop.add_signal(sig, loop.stop)
        if args.seconds is not None:
            loop.call_later(max(0.0, args.seconds), loop.stop)
        try:
            loop.run()
        finally:
            display.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
