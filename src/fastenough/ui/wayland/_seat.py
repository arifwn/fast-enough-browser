"""Wayland seat and pointer frame handling."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from ._cursor import CursorManager
from ._protocol import INTERFACES

if TYPE_CHECKING:
    from ._display import Display

__all__ = [
    "AXIS_HORIZONTAL",
    "AXIS_SOURCE_CONTINUOUS",
    "AXIS_SOURCE_FINGER",
    "AXIS_SOURCE_WHEEL",
    "AXIS_SOURCE_WHEEL_TILT",
    "AXIS_VERTICAL",
    "BTN_LEFT",
    "BTN_MIDDLE",
    "BTN_RIGHT",
    "PointerAxis",
    "PointerButton",
    "PointerFrame",
    "Seat",
]

_CAP_ENUM = INTERFACES["wl_seat"].enum("capability")
_CAP_POINTER = _CAP_ENUM["pointer"]

_AXIS_ENUM = INTERFACES["wl_pointer"].enum("axis")
AXIS_VERTICAL: int = _AXIS_ENUM["vertical_scroll"]
AXIS_HORIZONTAL: int = _AXIS_ENUM["horizontal_scroll"]

_SOURCE_ENUM = INTERFACES["wl_pointer"].enum("axis_source")
AXIS_SOURCE_WHEEL: int = _SOURCE_ENUM["wheel"]
AXIS_SOURCE_FINGER: int = _SOURCE_ENUM["finger"]
AXIS_SOURCE_CONTINUOUS: int = _SOURCE_ENUM["continuous"]
AXIS_SOURCE_WHEEL_TILT: int = _SOURCE_ENUM["wheel_tilt"]

# Linux input-event-codes.h mouse buttons.
BTN_LEFT = 0x110
BTN_RIGHT = 0x111
BTN_MIDDLE = 0x112


@dataclass(frozen=True, slots=True)
class PointerButton:
    """One mouse button transition within a pointer frame."""

    serial: int
    time: int
    button: int
    pressed: bool


@dataclass(frozen=True, slots=True)
class PointerAxis:
    """Accumulated scroll axis state within a pointer frame."""

    axis: int
    value: float = 0.0
    discrete: int = 0
    value120: int = 0
    stopped: bool = False
    time: int = 0


@dataclass(frozen=True, slots=True)
class PointerFrame:
    """Atomic pointer update delivered at ``wl_pointer.frame``."""

    surface_oid: int | None
    x: float
    y: float
    entered: bool = False
    left: bool = False
    left_surface_oid: int | None = None
    enter_serial: int | None = None
    leave_serial: int | None = None
    moved: bool = False
    motion_time: int | None = None
    buttons: tuple[PointerButton, ...] = ()
    axes: tuple[PointerAxis, ...] = ()
    axis_source: int | None = None


class Seat:
    """Manages ``wl_seat`` capabilities, ``wl_pointer`` frames and cursors."""

    def __init__(self, display: Display) -> None:
        self._display = display
        self._conn = display.connection
        self.seat_name: str = ""
        self.capabilities: int = 0

        self.pointer_oid: int | None = None
        self.cursor: CursorManager | None = None
        self.on_pointer_frame: Callable[[PointerFrame], object] | None = None

        self._focus_surface_oid: int | None = None
        self._x = 0.0
        self._y = 0.0
        self._last_enter_serial: int | None = None
        self._reset_pending_pointer()

    def _reset_pending_pointer(self) -> None:
        self._pending_entered = False
        self._pending_left = False
        self._pending_left_surface: int | None = None
        self._pending_enter_serial: int | None = None
        self._pending_leave_serial: int | None = None
        self._pending_moved = False
        self._pending_motion_time: int | None = None
        self._pending_buttons: list[PointerButton] = []
        self._pending_axes: dict[int, dict[str, Any]] = {}
        self._pending_axis_source: int | None = None

    @property
    def pointer_focus_surface(self) -> int | None:
        return self._focus_surface_oid

    @property
    def pointer_position(self) -> tuple[float, float]:
        return (self._x, self._y)

    @property
    def last_pointer_enter_serial(self) -> int | None:
        return self._last_enter_serial

    def set_cursor(
        self,
        shape: str = "default",
        *,
        serial: int | None = None,
        scale: float = 1.0,
    ) -> None:
        """Set the pointer cursor image/shape for the latest enter serial."""
        if self.cursor is None:
            return
        use_serial = self._last_enter_serial if serial is None else serial
        if use_serial is None:
            return
        self.cursor.set_cursor(use_serial, shape, scale=scale)

    def _on_seat_event(self, event: str, args: tuple[Any, ...]) -> None:
        if event == "name":
            (self.seat_name,) = args
        elif event == "capabilities":
            (caps,) = args
            self.capabilities = caps
            if caps & _CAP_POINTER:
                if self.pointer_oid is None:
                    self._bind_pointer()
            elif self.pointer_oid is not None:
                self._release_pointer()

    def _bind_pointer(self) -> None:
        ver = self._display.seat_version
        self.pointer_oid = self._conn.allocate_id(
            "wl_pointer", version=ver, handler=self._on_pointer_event
        )
        self._conn.send(self._display.seat_oid, "get_pointer", self.pointer_oid)
        self.cursor = CursorManager(self._display, self.pointer_oid)

    def _release_pointer(self) -> None:
        if self.cursor is not None:
            self.cursor.close()
            self.cursor = None
        if self.pointer_oid is not None:
            if self._display.seat_version >= 3 and not self._conn.closed:
                self._conn.send(self.pointer_oid, "release")
            self._pointer_cleanup_state()
            self.pointer_oid = None

    def _pointer_cleanup_state(self) -> None:
        self._focus_surface_oid = None
        self._last_enter_serial = None
        self._reset_pending_pointer()

    def _ensure_axis(self, axis: int) -> dict[str, Any]:
        entry = self._pending_axes.get(axis)
        if entry is None:
            entry = {
                "value": 0.0,
                "discrete": 0,
                "value120": 0,
                "stopped": False,
                "time": 0,
            }
            self._pending_axes[axis] = entry
        return entry

    def _on_pointer_event(self, event: str, args: tuple[Any, ...]) -> None:
        if event == "enter":
            serial, surface_oid, sx, sy = args
            self._focus_surface_oid = surface_oid
            self._x = sx
            self._y = sy
            self._last_enter_serial = serial
            self._pending_entered = True
            self._pending_enter_serial = serial
        elif event == "leave":
            serial, surface_oid = args
            self._pending_left = True
            self._pending_left_surface = surface_oid
            self._pending_leave_serial = serial
            if self._focus_surface_oid == surface_oid:
                self._focus_surface_oid = None
        elif event == "motion":
            time_ms, sx, sy = args
            self._x = sx
            self._y = sy
            self._pending_moved = True
            self._pending_motion_time = time_ms
        elif event == "button":
            serial, time_ms, button, state = args
            self._pending_buttons.append(
                PointerButton(serial, time_ms, button, state == 1)
            )
        elif event == "axis_source":
            (source,) = args
            self._pending_axis_source = source
        elif event == "axis":
            time_ms, axis, value = args
            entry = self._ensure_axis(axis)
            entry["value"] += value
            entry["time"] = time_ms
        elif event == "axis_discrete":
            axis, discrete = args
            entry = self._ensure_axis(axis)
            entry["discrete"] += discrete
        elif event == "axis_value120":
            axis, value120 = args
            entry = self._ensure_axis(axis)
            entry["value120"] += value120
        elif event == "axis_stop":
            time_ms, axis = args
            entry = self._ensure_axis(axis)
            entry["stopped"] = True
            entry["time"] = time_ms
        elif event == "frame":
            self._flush_pointer_frame()
            return
        elif event == "warp":
            sx, sy = args
            self._x = sx
            self._y = sy
            self._pending_moved = True

        # wl_pointer < version 5 has no frame event: deliver each event at once.
        if self._display.seat_version < 5:
            self._flush_pointer_frame()

    def _flush_pointer_frame(self) -> None:
        axes = tuple(
            PointerAxis(
                axis=axis,
                value=data["value"],
                discrete=data["discrete"],
                value120=data["value120"],
                stopped=data["stopped"],
                time=data["time"],
            )
            for axis, data in self._pending_axes.items()
        )
        frame = PointerFrame(
            surface_oid=self._focus_surface_oid,
            x=self._x,
            y=self._y,
            entered=self._pending_entered,
            left=self._pending_left,
            left_surface_oid=self._pending_left_surface,
            enter_serial=self._pending_enter_serial,
            leave_serial=self._pending_leave_serial,
            moved=self._pending_moved,
            motion_time=self._pending_motion_time,
            buttons=tuple(self._pending_buttons),
            axes=axes,
            axis_source=self._pending_axis_source,
        )
        self._reset_pending_pointer()
        if self.on_pointer_frame is not None:
            self.on_pointer_frame(frame)

    def close(self) -> None:
        self._release_pointer()
        if self._display.seat_version >= 5 and not self._conn.closed:
            self._conn.send(self._display.seat_oid, "release")
