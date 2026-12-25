"""Wayland seat and pointer frame handling."""

from __future__ import annotations

import mmap
import struct
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from ._cursor import CursorManager
from ._protocol import INTERFACES
from ._xkb import Keymap, XkbParseError, keysym_name

if TYPE_CHECKING:
    from ..loop import EventLoop, Timer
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
    "KeyEvent",
    "PointerAxis",
    "PointerButton",
    "PointerFrame",
    "Seat",
]

_CAP_ENUM = INTERFACES["wl_seat"].enum("capability")
_CAP_POINTER = _CAP_ENUM["pointer"]
_CAP_KEYBOARD = _CAP_ENUM["keyboard"]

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


@dataclass(frozen=True, slots=True)
class KeyEvent:
    """A keyboard press, release or repeat event."""

    surface_oid: int | None
    serial: int
    time: int
    keycode: int
    pressed: bool
    repeated: bool
    keysym: int
    text: str
    keysym_name: str | None
    group: int
    mods_depressed: int
    mods_latched: int
    mods_locked: int


class Seat:
    """Manages ``wl_seat`` capabilities, ``wl_pointer``, ``wl_keyboard`` and cursors."""

    def __init__(self, display: Display) -> None:
        self._display = display
        self._conn = display.connection
        self._loop: EventLoop | None = None
        self.seat_name: str = ""
        self.capabilities: int = 0

        self.pointer_oid: int | None = None
        self.cursor: CursorManager | None = None
        self.on_pointer_frame: Callable[[PointerFrame], object] | None = None

        self.keyboard_oid: int | None = None
        self.keymap: Keymap | None = None
        self.on_key: Callable[[KeyEvent], object] | None = None
        self.on_keyboard_enter: Callable[[int, tuple[int, ...]], object] | None = None
        self.on_keyboard_leave: Callable[[int], object] | None = None
        self.on_modifiers: Callable[[int, int, int, int], object] | None = None

        self._focus_surface_oid: int | None = None
        self._x = 0.0
        self._y = 0.0
        self._last_enter_serial: int | None = None
        self._reset_pending_pointer()

        self._kb_focus_surface_oid: int | None = None
        self._last_kb_enter_serial: int | None = None
        # The serial of the latest keyboard or pointer input: what a request
        # like ``wl_data_device.set_selection`` has to name.
        self.input_serial: int | None = None
        self._mods_depressed = 0
        self._mods_latched = 0
        self._mods_locked = 0
        self._group = 0
        self._repeat_rate = 0
        self._repeat_delay = 0
        self._repeat_key: int | None = None
        self._repeat_serial = 0
        self._repeat_time = 0
        self._repeat_delay_timer: Timer | None = None
        self._repeat_tick_timer: Timer | None = None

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

    def set_loop(self, loop: EventLoop | None) -> None:
        """Attach or detach the :class:`EventLoop` used for key repeat timers."""
        if loop is not self._loop:
            self._cancel_repeat()
            self._loop = loop

    @property
    def keyboard_focus_surface(self) -> int | None:
        return self._kb_focus_surface_oid

    @property
    def modifiers(self) -> tuple[int, int, int, int]:
        """Current ``(depressed, latched, locked, group)`` modifier state."""
        return (
            self._mods_depressed,
            self._mods_latched,
            self._mods_locked,
            self._group,
        )

    @property
    def repeat_info(self) -> tuple[int, int]:
        """Compositor ``(rate_hz, delay_ms)`` key repeat settings."""
        return (self._repeat_rate, self._repeat_delay)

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

            if caps & _CAP_KEYBOARD:
                if self.keyboard_oid is None:
                    self._bind_keyboard()
            elif self.keyboard_oid is not None:
                self._release_keyboard()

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
            self.input_serial = serial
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

    def _bind_keyboard(self) -> None:
        ver = self._display.seat_version
        self.keyboard_oid = self._conn.allocate_id(
            "wl_keyboard", version=ver, handler=self._on_keyboard_event
        )
        self._conn.send(self._display.seat_oid, "get_keyboard", self.keyboard_oid)

    def _release_keyboard(self) -> None:
        self._cancel_repeat()
        if self.keyboard_oid is not None:
            if self._display.seat_version >= 3 and not self._conn.closed:
                self._conn.send(self.keyboard_oid, "release")
            self.keyboard_oid = None
        self._kb_focus_surface_oid = None
        self._last_kb_enter_serial = None
        self._mods_depressed = 0
        self._mods_latched = 0
        self._mods_locked = 0
        self._group = 0

    def _cancel_repeat(self) -> None:
        if self._repeat_delay_timer is not None:
            self._repeat_delay_timer.cancel()
            self._repeat_delay_timer = None
        if self._repeat_tick_timer is not None:
            self._repeat_tick_timer.cancel()
            self._repeat_tick_timer = None
        self._repeat_key = None

    def _schedule_repeat(self, key: int, serial: int, time_ms: int) -> None:
        self._cancel_repeat()
        if self._loop is None or self._repeat_rate <= 0:
            return
        if self.keymap is not None and not self.keymap.key_repeats(key):
            return
        self._repeat_key = key
        self._repeat_serial = serial
        self._repeat_time = time_ms
        delay_s = max(0, self._repeat_delay) / 1000.0
        self._repeat_delay_timer = self._loop.call_later(
            delay_s, self._start_repeat_ticks, key
        )

    def _start_repeat_ticks(self, key: int) -> None:
        self._repeat_delay_timer = None
        if self._repeat_key != key or self._repeat_rate <= 0 or self._loop is None:
            return
        self._emit_repeat_tick(key)
        interval_s = 1.0 / self._repeat_rate
        self._repeat_tick_timer = self._loop.call_every(
            interval_s, self._emit_repeat_tick, key
        )

    def _emit_repeat_tick(self, key: int) -> None:
        if self._repeat_key != key:
            return
        self._emit_key_event(self._repeat_serial, self._repeat_time, key, 2)

    def _emit_key_event(self, serial: int, time_ms: int, key: int, state: int) -> None:
        if self.keymap is not None:
            res = self.keymap.lookup(
                key,
                group=self._group,
                depressed=self._mods_depressed,
                latched=self._mods_latched,
                locked=self._mods_locked,
            )
            ks, text, eff_group = res.keysym, res.text, res.group
        else:
            ks, text, eff_group = 0, "", self._group
        ev = KeyEvent(
            surface_oid=self._kb_focus_surface_oid,
            serial=serial,
            time=time_ms,
            keycode=key,
            pressed=(state != 0),
            repeated=(state == 2),
            keysym=ks,
            text=text,
            keysym_name=keysym_name(ks),
            group=eff_group,
            mods_depressed=self._mods_depressed,
            mods_latched=self._mods_latched,
            mods_locked=self._mods_locked,
        )
        if self.on_key is not None:
            self.on_key(ev)

    def _on_keyboard_event(self, event: str, args: tuple[Any, ...]) -> None:
        if event == "keymap":
            fmt, fd_box, size = args
            if fmt != 1:
                self.keymap = None
                return
            if size == 0:
                raise XkbParseError("empty XKB keymap")
            with (
                fd_box as fd,
                mmap.mmap(
                    fd,
                    size,
                    flags=mmap.MAP_PRIVATE,
                    prot=mmap.PROT_READ,
                ) as mm,
            ):
                self.keymap = Keymap.from_bytes(mm[:size])
        elif event == "enter":
            serial, surface_oid, keys_bytes = args
            self._cancel_repeat()
            self._kb_focus_surface_oid = surface_oid
            self._last_kb_enter_serial = serial
            self.input_serial = serial
            count = len(keys_bytes) // 4
            keys = struct.unpack(f"={count}I", keys_bytes) if count else ()
            if self.on_keyboard_enter is not None:
                self.on_keyboard_enter(surface_oid, keys)
        elif event == "leave":
            _serial, surface_oid = args
            self._cancel_repeat()
            if self._kb_focus_surface_oid == surface_oid:
                self._kb_focus_surface_oid = None
            self._mods_depressed = 0
            self._mods_latched = 0
            self._mods_locked = 0
            self._group = 0
            if self.on_keyboard_leave is not None:
                self.on_keyboard_leave(surface_oid)
        elif event == "key":
            serial, time_ms, key, state = args
            if state != 2:  # a compositor's repeat is not a new event
                self.input_serial = serial
            if state == 1:
                self._emit_key_event(serial, time_ms, key, 1)
                self._schedule_repeat(key, serial, time_ms)
            elif state == 0:
                if self._repeat_key == key:
                    self._cancel_repeat()
                self._emit_key_event(serial, time_ms, key, 0)
            elif state == 2:
                self._cancel_repeat()
                self._emit_key_event(serial, time_ms, key, 2)
        elif event == "modifiers":
            _serial, depressed, latched, locked, group = args
            self._mods_depressed = depressed
            self._mods_latched = latched
            self._mods_locked = locked
            self._group = group
            if self.on_modifiers is not None:
                self.on_modifiers(depressed, latched, locked, group)
        elif event == "repeat_info":
            rate, delay = args
            self._repeat_rate = max(0, rate)
            self._repeat_delay = max(0, delay)
            if self._repeat_rate == 0:
                self._cancel_repeat()

    def close(self) -> None:
        self._release_pointer()
        self._release_keyboard()
        if self._display.seat_version >= 5 and not self._conn.closed:
            self._conn.send(self._display.seat_oid, "release")
