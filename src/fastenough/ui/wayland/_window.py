"""Wayland toplevel window (``wl_surface``, ``xdg_surface``, ``xdg_toplevel``)."""

from __future__ import annotations

import struct
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import IntEnum
from typing import TYPE_CHECKING, Any

from ._protocol import INTERFACES
from ._shm import BufferChain

if TYPE_CHECKING:
    from ._connection import Connection
    from ._display import Display

__all__ = [
    "ResizeEdge",
    "ToplevelState",
    "Window",
    "WindowConfigure",
]

_EDGE_ENUM = INTERFACES["xdg_toplevel"].enum("resize_edge")
_STATE_ENUM = INTERFACES["xdg_toplevel"].enum("state")


class ResizeEdge(IntEnum):
    """Edges and corners for :meth:`Window.resize`."""

    NONE = _EDGE_ENUM["none"]
    TOP = _EDGE_ENUM["top"]
    BOTTOM = _EDGE_ENUM["bottom"]
    LEFT = _EDGE_ENUM["left"]
    TOP_LEFT = _EDGE_ENUM["top_left"]
    BOTTOM_LEFT = _EDGE_ENUM["bottom_left"]
    RIGHT = _EDGE_ENUM["right"]
    TOP_RIGHT = _EDGE_ENUM["top_right"]
    BOTTOM_RIGHT = _EDGE_ENUM["bottom_right"]


class ToplevelState(IntEnum):
    """States reported by ``xdg_toplevel.configure``."""

    MAXIMIZED = _STATE_ENUM["maximized"]
    FULLSCREEN = _STATE_ENUM["fullscreen"]
    RESIZING = _STATE_ENUM["resizing"]
    ACTIVATED = _STATE_ENUM["activated"]
    TILED_LEFT = _STATE_ENUM["tiled_left"]
    TILED_RIGHT = _STATE_ENUM["tiled_right"]
    TILED_TOP = _STATE_ENUM["tiled_top"]
    TILED_BOTTOM = _STATE_ENUM["tiled_bottom"]
    SUSPENDED = _STATE_ENUM["suspended"]
    CONSTRAINED_LEFT = _STATE_ENUM["constrained_left"]
    CONSTRAINED_RIGHT = _STATE_ENUM["constrained_right"]
    CONSTRAINED_TOP = _STATE_ENUM["constrained_top"]
    CONSTRAINED_BOTTOM = _STATE_ENUM["constrained_bottom"]


@dataclass(frozen=True, slots=True)
class WindowConfigure:
    """Latest committed configuration from the compositor."""

    serial: int
    width: int
    height: int
    states: frozenset[ToplevelState]
    bounds: tuple[int, int] | None = None

    @property
    def maximized(self) -> bool:
        return ToplevelState.MAXIMIZED in self.states

    @property
    def fullscreen(self) -> bool:
        return ToplevelState.FULLSCREEN in self.states

    @property
    def resizing(self) -> bool:
        return ToplevelState.RESIZING in self.states

    @property
    def activated(self) -> bool:
        return ToplevelState.ACTIVATED in self.states

    @property
    def suspended(self) -> bool:
        return ToplevelState.SUSPENDED in self.states

    @property
    def tiled_left(self) -> bool:
        return ToplevelState.TILED_LEFT in self.states

    @property
    def tiled_right(self) -> bool:
        return ToplevelState.TILED_RIGHT in self.states

    @property
    def tiled_top(self) -> bool:
        return ToplevelState.TILED_TOP in self.states

    @property
    def tiled_bottom(self) -> bool:
        return ToplevelState.TILED_BOTTOM in self.states

    @property
    def tiled_edges(self) -> frozenset[str]:
        edges: set[str] = set()
        if self.tiled_left:
            edges.add("left")
        if self.tiled_right:
            edges.add("right")
        if self.tiled_top:
            edges.add("top")
        if self.tiled_bottom:
            edges.add("bottom")
        return frozenset(edges)


def _decode_states(raw: bytes) -> frozenset[ToplevelState]:
    if len(raw) % 4 != 0:
        raise ValueError(f"xdg_toplevel.configure states length {len(raw)} not mod 4")
    count = len(raw) // 4
    values = struct.unpack(f"={count}I", raw) if count else ()
    states: set[ToplevelState] = set()
    for val in values:
        try:
            states.add(ToplevelState(val))
        except ValueError:
            pass
    return frozenset(states)


class Window:
    """An ``xdg_toplevel`` window with SHM double-buffering and scaling."""

    def __init__(
        self,
        display: Display,
        *,
        width: int = 800,
        height: int = 600,
        title: str = "",
        app_id: str = "",
        min_size: tuple[int, int] | None = None,
        max_size: tuple[int, int] | None = None,
        margin: int = 0,
        resize_border: int = 8,
    ) -> None:
        self._display = display
        self._conn: Connection = display.connection
        self._width = max(1, width)
        self._height = max(1, height)
        self._margin = max(0, margin)
        self._resize_border = max(0, resize_border)
        self._closed = False
        self.close_requested = False

        self.configured = False
        self._latest_configure: WindowConfigure | None = None
        self._pending_toplevel_width = 0
        self._pending_toplevel_height = 0
        self._pending_states: frozenset[ToplevelState] = frozenset()
        self._pending_bounds: tuple[int, int] | None = None
        self._unacked_serial: int | None = None

        self._frame_pending = False
        self._entered_outputs: set[int] = set()
        self._output_scale = 1
        self._fractional_scale_120 = 120
        self._last_buffer_scale: int | None = None
        self._last_viewport_size: tuple[int, int] | None = None
        self._last_geometry: tuple[int, int, int, int] | None = None
        self._custom_geometry: tuple[int, int, int, int] | None = None
        self._custom_input_region: tuple[tuple[int, int, int, int], ...] | None = None
        self._has_custom_input_region = False
        self._last_applied_input_region: (
            tuple[tuple[int, int, int, int], ...] | None
        ) = ()

        self.on_configure: Callable[[WindowConfigure], object] | None = None
        self.on_close: Callable[[], object] | None = None
        self.on_frame: Callable[[], object] | None = None
        self.on_scale_change: Callable[[float], object] | None = None

        self._buffers = BufferChain(
            self._conn, display.shm_oid, display.preferred_shm_format
        )

        # Core surface + role objects.
        comp_ver = display.compositor_version
        self.surface_oid = self._conn.allocate_id(
            "wl_surface", version=comp_ver, handler=self._on_surface_event
        )
        self._conn.send(display.compositor_oid, "create_surface", self.surface_oid)

        wm_ver = display.wm_base_version
        self.xdg_surface_oid = self._conn.allocate_id(
            "xdg_surface", version=wm_ver, handler=self._on_xdg_surface_event
        )
        self._conn.send(
            display.wm_base_oid,
            "get_xdg_surface",
            self.xdg_surface_oid,
            self.surface_oid,
        )

        self.toplevel_oid = self._conn.allocate_id(
            "xdg_toplevel", version=wm_ver, handler=self._on_toplevel_event
        )
        self._conn.send(self.xdg_surface_oid, "get_toplevel", self.toplevel_oid)

        # Optional fractional scaling + viewport.
        self._viewport_oid: int | None = None
        self._fractional_scale_oid: int | None = None
        if (
            display.fractional_scale_manager_oid is not None
            and display.viewporter_oid is not None
        ):
            self._viewport_oid = self._conn.allocate_id("wp_viewport", version=1)
            self._conn.send(
                display.viewporter_oid,
                "get_viewport",
                self._viewport_oid,
                self.surface_oid,
            )
            self._fractional_scale_oid = self._conn.allocate_id(
                "wp_fractional_scale_v1",
                version=1,
                handler=self._on_fractional_scale_event,
            )
            self._conn.send(
                display.fractional_scale_manager_oid,
                "get_fractional_scale",
                self._fractional_scale_oid,
                self.surface_oid,
            )

        if title:
            self.set_title(title)
        if app_id:
            self.set_app_id(app_id)
        if min_size is not None:
            self.set_min_size(*min_size)
        if max_size is not None:
            self.set_max_size(*max_size)

        # Initial commit without a buffer triggers the initial configure.
        self._conn.send(self.surface_oid, "commit")

    @property
    def closed(self) -> bool:
        return self._closed

    @property
    def width(self) -> int:
        """Visible window width in logical surface coordinates."""
        return self._width

    @property
    def height(self) -> int:
        """Visible window height in logical surface coordinates."""
        return self._height

    @property
    def configure_state(self) -> WindowConfigure | None:
        return self._latest_configure

    @property
    def states(self) -> frozenset[ToplevelState]:
        return (
            self._latest_configure.states
            if self._latest_configure is not None
            else frozenset()
        )

    @property
    def uses_fractional_scale(self) -> bool:
        return self._fractional_scale_oid is not None

    @property
    def scale_120(self) -> int:
        if self._fractional_scale_oid is not None:
            return self._fractional_scale_120
        return self._output_scale * 120

    @property
    def scale(self) -> float:
        if self._fractional_scale_oid is not None:
            return self._fractional_scale_120 / 120.0
        return float(self._output_scale)

    @property
    def margins(self) -> tuple[int, int, int, int]:
        """Effective ``(left, top, right, bottom)`` transparent margin."""
        if self._margin <= 0:
            return (0, 0, 0, 0)
        st = self.states
        if ToplevelState.MAXIMIZED in st or ToplevelState.FULLSCREEN in st:
            return (0, 0, 0, 0)
        return (
            0 if ToplevelState.TILED_LEFT in st else self._margin,
            0 if ToplevelState.TILED_TOP in st else self._margin,
            0 if ToplevelState.TILED_RIGHT in st else self._margin,
            0 if ToplevelState.TILED_BOTTOM in st else self._margin,
        )

    @property
    def surface_size(self) -> tuple[int, int]:
        """Full logical surface size including any transparent margins."""
        left, top, right, bottom = self.margins
        return (self._width + left + right, self._height + top + bottom)

    def buffer_size(self) -> tuple[int, int]:
        """Recommended buffer pixel size ``(width, height)`` for the current scale."""
        sw, sh = self.surface_size
        if self._fractional_scale_oid is not None:
            s120 = self._fractional_scale_120
            return (max(1, (sw * s120 + 60) // 120), max(1, (sh * s120 + 60) // 120))
        s = self._output_scale
        return (sw * s, sh * s)

    @property
    def frame_pending(self) -> bool:
        return self._frame_pending

    def can_present(
        self, buffer_width: int | None = None, buffer_height: int | None = None
    ) -> bool:
        """Whether a frame can be submitted now without violating throttling/release."""
        if self._closed or not self.configured or self._frame_pending:
            return False
        if buffer_width is None or buffer_height is None:
            buffer_width, buffer_height = self.buffer_size()
        return self._buffers.has_free_buffer(buffer_width, buffer_height)

    # Toplevel metadata & WM requests.

    def set_title(self, title: str) -> None:
        self._conn.send(self.toplevel_oid, "set_title", title)

    def set_app_id(self, app_id: str) -> None:
        self._conn.send(self.toplevel_oid, "set_app_id", app_id)

    def set_min_size(self, width: int, height: int) -> None:
        self._conn.send(
            self.toplevel_oid, "set_min_size", max(0, width), max(0, height)
        )

    def set_max_size(self, width: int, height: int) -> None:
        self._conn.send(
            self.toplevel_oid, "set_max_size", max(0, width), max(0, height)
        )

    def set_window_geometry(self, x: int, y: int, width: int, height: int) -> None:
        """Set explicit ``xdg_surface.set_window_geometry`` for the next commit."""
        self._custom_geometry = (x, y, width, height)

    def set_input_region(
        self, rects: Sequence[tuple[int, int, int, int]] | None
    ) -> None:
        """Set explicit surface input region rectangles, or ``None`` for full surface."""
        self._has_custom_input_region = True
        self._custom_input_region = (
            None if rects is None else tuple((x, y, w, h) for x, y, w, h in rects)
        )

    def move(self, serial: int) -> None:
        self._conn.send(self.toplevel_oid, "move", self._display.seat_oid, serial)

    def resize(self, serial: int, edges: ResizeEdge | int) -> None:
        self._conn.send(
            self.toplevel_oid, "resize", self._display.seat_oid, serial, int(edges)
        )

    def show_window_menu(self, serial: int, x: int, y: int) -> None:
        self._conn.send(
            self.toplevel_oid, "show_window_menu", self._display.seat_oid, serial, x, y
        )

    def set_maximized(self) -> None:
        self._conn.send(self.toplevel_oid, "set_maximized")

    def unset_maximized(self) -> None:
        self._conn.send(self.toplevel_oid, "unset_maximized")

    def set_minimized(self) -> None:
        self._conn.send(self.toplevel_oid, "set_minimized")

    def set_fullscreen(self, output_oid: int | None = None) -> None:
        self._conn.send(self.toplevel_oid, "set_fullscreen", output_oid)

    def unset_fullscreen(self) -> None:
        self._conn.send(self.toplevel_oid, "unset_fullscreen")

    def present(
        self,
        rgba: bytes | bytearray | memoryview,
        width: int,
        height: int,
        *,
        damage: Sequence[tuple[int, int, int, int]] | None = None,
    ) -> bool:
        """Upload ``rgba`` (``width`` x ``height``) to an idle SHM buffer and commit.

        Returns ``False`` if unconfigured, waiting on a frame callback, or if no
        released buffer is available yet.
        """
        if self._closed or not self.configured or self._frame_pending:
            return False
        buf = self._buffers.acquire(width, height)
        if buf is None:
            return False

        self._buffers.write_rgba(buf, rgba)

        # Acknowledge the latest configure serial before committing.
        if self._unacked_serial is not None:
            self._conn.send(self.xdg_surface_oid, "ack_configure", self._unacked_serial)
            self._unacked_serial = None

        self._apply_surface_state(width, height)

        self._conn.send(self.surface_oid, "attach", buf.oid, 0, 0)
        self._send_damage(width, height, damage)

        cb_oid = self._conn.allocate_id(
            "wl_callback", version=1, handler=self._on_frame_callback
        )
        self._frame_pending = True
        self._conn.send(self.surface_oid, "frame", cb_oid)
        self._buffers.mark_busy(buf)
        self._conn.send(self.surface_oid, "commit")
        return True

    def _apply_surface_state(self, buf_w: int, buf_h: int) -> None:
        sw, sh = self.surface_size
        if self._viewport_oid is not None:
            if self._last_buffer_scale != 1 and self._display.compositor_version >= 3:
                self._conn.send(self.surface_oid, "set_buffer_scale", 1)
                self._last_buffer_scale = 1
            if self._last_viewport_size != (sw, sh):
                self._conn.send(self._viewport_oid, "set_destination", sw, sh)
                self._last_viewport_size = (sw, sh)
        elif (
            self._display.compositor_version >= 3
            and self._last_buffer_scale != self._output_scale
        ):
            self._conn.send(self.surface_oid, "set_buffer_scale", self._output_scale)
            self._last_buffer_scale = self._output_scale

        if self._custom_geometry is not None:
            geom = self._custom_geometry
        else:
            left, top, _right, _bottom = self.margins
            geom = (left, top, self._width, self._height)
        if geom != self._last_geometry and geom[2] > 0 and geom[3] > 0:
            self._conn.send(self.xdg_surface_oid, "set_window_geometry", *geom)
            self._last_geometry = geom

        target_region: tuple[tuple[int, int, int, int], ...] | None
        if self._has_custom_input_region:
            target_region = self._custom_input_region
        elif self._margin > 0:
            left, top, right, bottom = self.margins
            if left or top or right or bottom:
                rx0 = max(0, left - min(left, self._resize_border))
                ry0 = max(0, top - min(top, self._resize_border))
                rx1 = min(sw, left + self._width + min(right, self._resize_border))
                ry1 = min(sh, top + self._height + min(bottom, self._resize_border))
                target_region = ((rx0, ry0, max(1, rx1 - rx0), max(1, ry1 - ry0)),)
            else:
                target_region = None
        else:
            target_region = None

        if target_region != self._last_applied_input_region:
            if target_region is None:
                self._conn.send(self.surface_oid, "set_input_region", None)
            else:
                region_oid = self._conn.allocate_id("wl_region", version=1)
                self._conn.send(
                    self._display.compositor_oid, "create_region", region_oid
                )
                for rx, ry, rw, rh in target_region:
                    self._conn.send(region_oid, "add", rx, ry, rw, rh)
                self._conn.send(self.surface_oid, "set_input_region", region_oid)
                self._conn.send(region_oid, "destroy")
            self._last_applied_input_region = target_region

    def _send_damage(
        self,
        buf_w: int,
        buf_h: int,
        damage: Sequence[tuple[int, int, int, int]] | None,
    ) -> None:
        use_buffer_damage = self._display.compositor_version >= 4
        rects = [(0, 0, buf_w, buf_h)] if damage is None else damage
        for x, y, w, h in rects:
            x0 = max(0, x)
            y0 = max(0, y)
            x1 = min(buf_w, x + w)
            y1 = min(buf_h, y + h)
            cw = x1 - x0
            ch = y1 - y0
            if cw <= 0 or ch <= 0:
                continue
            if use_buffer_damage:
                self._conn.send(self.surface_oid, "damage_buffer", x0, y0, cw, ch)
            else:
                # Fallback to surface-local damage when wl_compositor < v4.
                scale = max(1, round(self.scale))
                sx0 = x0 // scale
                sy0 = y0 // scale
                sx1 = (x1 + scale - 1) // scale
                sy1 = (y1 + scale - 1) // scale
                self._conn.send(
                    self.surface_oid, "damage", sx0, sy0, sx1 - sx0, sy1 - sy0
                )

    # Event handlers.

    def _on_frame_callback(self, event: str, _args: tuple[Any, ...]) -> None:
        if event == "done":
            self._frame_pending = False
            if self.on_frame is not None:
                self.on_frame()

    def _on_surface_event(self, event: str, args: tuple[Any, ...]) -> None:
        if event == "enter":
            (output_oid,) = args
            self._entered_outputs.add(output_oid)
            self._recompute_output_scale()
        elif event == "leave":
            (output_oid,) = args
            self._entered_outputs.discard(output_oid)
            self._recompute_output_scale()

    def _recompute_output_scale(self) -> None:
        if self._fractional_scale_oid is not None:
            return
        scales = [self._display.output_scale(oid) for oid in self._entered_outputs]
        new_scale = max(scales) if scales else 1
        if new_scale != self._output_scale:
            self._output_scale = new_scale
            if self.on_scale_change is not None:
                self.on_scale_change(self.scale)

    def _on_fractional_scale_event(self, event: str, args: tuple[Any, ...]) -> None:
        if event == "preferred_scale":
            (scale_120,) = args
            if scale_120 > 0 and scale_120 != self._fractional_scale_120:
                self._fractional_scale_120 = scale_120
                if self.on_scale_change is not None:
                    self.on_scale_change(self.scale)

    def _on_xdg_surface_event(self, event: str, args: tuple[Any, ...]) -> None:
        if event != "configure":
            return
        (serial,) = args
        if self._pending_toplevel_width > 0:
            self._width = self._pending_toplevel_width
        if self._pending_toplevel_height > 0:
            self._height = self._pending_toplevel_height
        cfg = WindowConfigure(
            serial=serial,
            width=self._width,
            height=self._height,
            states=self._pending_states,
            bounds=self._pending_bounds,
        )
        self._latest_configure = cfg
        self._unacked_serial = serial
        self.configured = True
        if self.on_configure is not None:
            self.on_configure(cfg)

    def _on_toplevel_event(self, event: str, args: tuple[Any, ...]) -> None:
        if event == "configure":
            w, h, states_bytes = args
            self._pending_toplevel_width = w
            self._pending_toplevel_height = h
            self._pending_states = _decode_states(states_bytes)
        elif event == "configure_bounds":
            bw, bh = args
            self._pending_bounds = (bw, bh) if (bw > 0 and bh > 0) else None
        elif event == "close":
            self.close_requested = True
            if self.on_close is not None:
                self.on_close()

    def close(self) -> None:
        """Destroy the Wayland objects and shared-memory buffers for this window."""
        if self._closed:
            return
        self._closed = True
        self._display._unregister_window(self)
        self._buffers.close()
        if not self._conn.closed:
            if self._fractional_scale_oid is not None:
                self._conn.send(self._fractional_scale_oid, "destroy")
            if self._viewport_oid is not None:
                self._conn.send(self._viewport_oid, "destroy")
            self._conn.send(self.toplevel_oid, "destroy")
            self._conn.send(self.xdg_surface_oid, "destroy")
            self._conn.send(self.surface_oid, "destroy")
