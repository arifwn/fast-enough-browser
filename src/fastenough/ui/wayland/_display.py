"""Wayland registry, global binding, outputs and window factory."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from ._clipboard import Clipboard
from ._connection import DISPLAY_ID, Connection
from ._protocol import INTERFACES
from ._seat import Seat
from ._shm import FORMAT_ABGR8888, FORMAT_ARGB8888
from ._window import Window
from ._wire import WaylandError

if TYPE_CHECKING:
    from ..loop import EventLoop

__all__ = [
    "REQUIRED_GLOBALS",
    "Display",
    "MissingGlobalError",
    "OutputInfo",
]

REQUIRED_GLOBALS = ("wl_compositor", "wl_shm", "xdg_wm_base", "wl_seat")

# Maximum protocol versions this client implements.
_DESIRED_VERSIONS: dict[str, int] = {
    "wl_compositor": 6,
    "wl_shm": 1,
    "xdg_wm_base": 6,
    "wl_seat": 8,
    "wl_output": 4,
    "wp_viewporter": 1,
    "wp_fractional_scale_manager_v1": 1,
    "wp_cursor_shape_manager_v1": 2,
    "zxdg_decoration_manager_v1": 1,
    "wl_data_device_manager": 3,
}


class MissingGlobalError(WaylandError):
    """One or more required Wayland globals were not advertised."""

    def __init__(self, missing: list[str]) -> None:
        self.missing = tuple(missing)
        super().__init__(f"missing required Wayland global(s): {', '.join(missing)}")


@dataclass(slots=True)
class OutputInfo:
    """State tracked for a bound ``wl_output``."""

    global_name: int
    oid: int
    version: int
    scale: int = 1
    name: str = ""
    description: str = ""


class Display:
    """High-level Wayland client owning the registry, globals and windows."""

    def __init__(self, conn: Connection) -> None:
        self.connection = conn
        self._globals_by_iface: dict[str, tuple[int, int]] = {}
        self._outputs_by_global: dict[int, OutputInfo] = {}
        self._outputs_by_oid: dict[int, OutputInfo] = {}
        self._windows: list[Window] = []
        self._shm_formats: set[int] = set()
        self._closed = False

        self.registry_oid = conn.allocate_id(
            "wl_registry", version=1, handler=self._on_registry_event
        )
        conn.send(DISPLAY_ID, "get_registry", self.registry_oid)
        conn.roundtrip()

        missing = [
            name for name in REQUIRED_GLOBALS if name not in self._globals_by_iface
        ]
        if missing:
            raise MissingGlobalError(missing)

        self.compositor_oid, self.compositor_version = self._bind_required(
            "wl_compositor"
        )
        self.shm_oid, self.shm_version = self._bind_required(
            "wl_shm", handler=self._on_shm_event
        )
        self.wm_base_oid, self.wm_base_version = self._bind_required(
            "xdg_wm_base", handler=self._on_wm_base_event
        )
        self.seat_oid, self.seat_version = self._bind_required("wl_seat")

        self.viewporter_oid, _ = self._bind_optional("wp_viewporter")
        self.fractional_scale_manager_oid, _ = self._bind_optional(
            "wp_fractional_scale_manager_v1"
        )
        self.cursor_shape_manager_oid, self.cursor_shape_version = self._bind_optional(
            "wp_cursor_shape_manager_v1"
        )
        self.decoration_manager_oid, _ = self._bind_optional(
            "zxdg_decoration_manager_v1"
        )
        self.seat = Seat(self)
        conn.set_handler(self.seat_oid, self.seat._on_seat_event)
        manager, _ = self._bind_optional("wl_data_device_manager")
        self.clipboard = Clipboard(self, manager)

        # Roundtrip to collect wl_shm.format, wl_seat.capabilities and wl_output.scale.
        conn.roundtrip()

    @classmethod
    def connect(cls, display: str | None = None) -> Display:
        """Connect to the compositor and bind Wayland globals."""
        conn = Connection.connect(display)
        try:
            return cls(conn)
        except Exception:
            conn.close()
            raise

    @property
    def closed(self) -> bool:
        return self._closed or self.connection.closed

    @property
    def shm_formats(self) -> frozenset[int]:
        return frozenset(self._shm_formats)

    @property
    def preferred_shm_format(self) -> int:
        if FORMAT_ABGR8888 in self._shm_formats:
            return FORMAT_ABGR8888
        if FORMAT_ARGB8888 in self._shm_formats:
            return FORMAT_ARGB8888
        raise WaylandError("compositor offered neither ABGR8888 nor ARGB8888")

    @property
    def has_fractional_scale(self) -> bool:
        return (
            self.fractional_scale_manager_oid is not None
            and self.viewporter_oid is not None
        )

    @property
    def has_viewporter(self) -> bool:
        return self.viewporter_oid is not None

    @property
    def has_cursor_shape(self) -> bool:
        return self.cursor_shape_manager_oid is not None

    @property
    def has_decoration_manager(self) -> bool:
        return self.decoration_manager_oid is not None

    @property
    def outputs(self) -> tuple[OutputInfo, ...]:
        return tuple(self._outputs_by_oid.values())

    def output_scale(self, output_oid: int) -> int:
        info = self._outputs_by_oid.get(output_oid)
        return info.scale if info is not None else 1

    def _bind_global(
        self,
        global_name: int,
        interface: str,
        offered_version: int,
        handler: Callable[[str, tuple[Any, ...]], object] | None = None,
    ) -> tuple[int, int]:
        max_desired = _DESIRED_VERSIONS.get(interface, INTERFACES[interface].version)
        version = min(max_desired, offered_version, INTERFACES[interface].version)
        oid = self.connection.allocate_id(interface, version=version, handler=handler)
        self.connection.send(
            self.registry_oid, "bind", global_name, (interface, version, oid)
        )
        return oid, version

    def _bind_required(
        self,
        interface: str,
        handler: Callable[[str, tuple[Any, ...]], object] | None = None,
    ) -> tuple[int, int]:
        global_name, offered = self._globals_by_iface[interface]
        return self._bind_global(global_name, interface, offered, handler)

    def _bind_optional(
        self,
        interface: str,
        handler: Callable[[str, tuple[Any, ...]], object] | None = None,
    ) -> tuple[int | None, int]:
        entry = self._globals_by_iface.get(interface)
        if entry is None:
            return None, 0
        return self._bind_global(entry[0], interface, entry[1], handler)

    def _on_registry_event(self, event: str, args: tuple[Any, ...]) -> None:
        if event == "global":
            global_name, interface, version = args
            if interface == "wl_output":
                self._bind_output(global_name, version)
            else:
                self._globals_by_iface[interface] = (global_name, version)
        elif event == "global_remove":
            (global_name,) = args
            info = self._outputs_by_global.pop(global_name, None)
            if info is not None:
                self._outputs_by_oid.pop(info.oid, None)
                if info.version >= 3 and not self.connection.closed:
                    self.connection.send(info.oid, "release")
                for win in list(self._windows):
                    if info.oid in win._entered_outputs:
                        win._entered_outputs.discard(info.oid)
                        win._recompute_output_scale()

    def _bind_output(self, global_name: int, offered_version: int) -> None:
        max_desired = _DESIRED_VERSIONS["wl_output"]
        version = min(max_desired, offered_version)
        oid = self.connection.allocate_id("wl_output", version=version)
        info = OutputInfo(global_name=global_name, oid=oid, version=version)
        self._outputs_by_global[global_name] = info
        self._outputs_by_oid[oid] = info
        self.connection.set_handler(
            oid, lambda event, args, out=info: self._on_output_event(out, event, args)
        )
        self.connection.send(
            self.registry_oid, "bind", global_name, ("wl_output", version, oid)
        )

    def _on_output_event(
        self, info: OutputInfo, event: str, args: tuple[Any, ...]
    ) -> None:
        if event == "scale":
            (factor,) = args
            if factor > 0 and factor != info.scale:
                info.scale = factor
                for win in list(self._windows):
                    if info.oid in win._entered_outputs:
                        win._recompute_output_scale()
        elif event == "name":
            (info.name,) = args
        elif event == "description":
            (info.description,) = args

    def _on_shm_event(self, event: str, args: tuple[Any, ...]) -> None:
        if event == "format":
            (fmt,) = args
            self._shm_formats.add(fmt)

    def _on_wm_base_event(self, event: str, args: tuple[Any, ...]) -> None:
        if event == "ping":
            (serial,) = args
            self.connection.send(self.wm_base_oid, "pong", serial)

    def create_window(
        self,
        *,
        width: int = 800,
        height: int = 600,
        title: str = "",
        app_id: str = "",
        min_size: tuple[int, int] | None = None,
        max_size: tuple[int, int] | None = None,
        margin: int = 0,
        resize_border: int = 8,
    ) -> Window:
        """Create a new toplevel :class:`Window`."""
        win = Window(
            self,
            width=width,
            height=height,
            title=title,
            app_id=app_id,
            min_size=min_size,
            max_size=max_size,
            margin=margin,
            resize_border=resize_border,
        )
        self._windows.append(win)
        return win

    def _unregister_window(self, window: Window) -> None:
        if window in self._windows:
            self._windows.remove(window)

    def roundtrip(self, timeout: float | None = None) -> None:
        self.connection.roundtrip(timeout=timeout)

    def attach(
        self,
        loop: EventLoop,
        *,
        on_error: Callable[[Exception], object] | None = None,
    ) -> None:
        self.connection.attach(loop, on_error=on_error)
        self.seat.set_loop(loop)
        self.clipboard.set_loop(loop)

    def handle(self) -> int:
        return self.connection.handle()

    def flush(self) -> bool:
        return self.connection.flush()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        for win in list(self._windows):
            win.close()
        self.clipboard.close()
        self.seat.close()
        if not self.connection.closed:
            if self.cursor_shape_manager_oid is not None:
                self.connection.send(self.cursor_shape_manager_oid, "destroy")
            if self.fractional_scale_manager_oid is not None:
                self.connection.send(self.fractional_scale_manager_oid, "destroy")
            if self.viewporter_oid is not None:
                self.connection.send(self.viewporter_oid, "destroy")
            if self.decoration_manager_oid is not None:
                self.connection.send(self.decoration_manager_oid, "destroy")
            self.connection.send(self.wm_base_oid, "destroy")
            self.connection.flush()
        self.connection.close()
