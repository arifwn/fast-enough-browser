"""Terminal input and console modes on Windows, through ``ctypes``.

The console reports keys, mouse, focus and size changes as ``INPUT_RECORD``
structures, read with ``ReadConsoleInputW``. ``select`` cannot wait for a
console handle, so :class:`WindowsInput` reads on a thread and posts events to
the loop.

Importing this module needs nothing of Windows: ``ctypes`` and ``kernel32``
are loaded when a console object is made. The structures use fixed width
types, so their layout is the same everywhere.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from functools import cache
from typing import Any

from ..loop import EventLoop
from .input import Event, FocusEvent, KeyEvent, Modifiers, MouseEvent, ResizeEvent

__all__ = ["RecordTranslator", "WindowsConsoleMode", "WindowsInput"]

_STD_INPUT, _STD_OUTPUT = -10, -11
_KEY_EVENT, _MOUSE_EVENT, _SIZE_EVENT, _FOCUS_EVENT = 0x1, 0x2, 0x4, 0x10

# Console modes (SetConsoleMode).
_ENABLE_WINDOW_INPUT = 0x8
_ENABLE_MOUSE_INPUT = 0x10
_ENABLE_EXTENDED_FLAGS = 0x80  # without ENABLE_QUICK_EDIT_MODE, turns it off
_ENABLE_PROCESSED_OUTPUT = 0x1
_ENABLE_VIRTUAL_TERMINAL_PROCESSING = 0x4
_DISABLE_NEWLINE_AUTO_RETURN = 0x8
_UTF8_CODE_PAGE = 65001

_VIRTUAL_KEYS = {
    0x08: "backspace",
    0x09: "tab",
    0x0D: "enter",
    0x1B: "escape",
    0x20: "space",
    0x21: "pageup",
    0x22: "pagedown",
    0x23: "end",
    0x24: "home",
    0x25: "left",
    0x26: "up",
    0x27: "right",
    0x28: "down",
    0x2D: "insert",
    0x2E: "delete",
} | {0x70 + i: f"f{i + 1}" for i in range(24)}
_MODIFIER_KEYS = {0x10, 0x11, 0x12, 0x14, 0x5B, 0x5C, 0x90, 0x91} | set(
    range(0xA0, 0xA6)
)
_ALT_KEY = 0x12

_RIGHT_ALT, _LEFT_ALT, _RIGHT_CTRL, _LEFT_CTRL, _SHIFT = 0x1, 0x2, 0x4, 0x8, 0x10

_BUTTONS = (
    (0x1, "left"),
    (0x2, "right"),
    (0x4, "middle"),
    (0x8, "back"),
    (0x10, "forward"),
)


def _modifiers(state: int) -> Modifiers:
    result = Modifiers.NONE
    if state & _SHIFT:
        result |= Modifiers.SHIFT
    if state & (_LEFT_ALT | _RIGHT_ALT):
        result |= Modifiers.ALT
    if state & (_LEFT_CTRL | _RIGHT_CTRL):
        result |= Modifiers.CTRL
    return result


class RecordTranslator:
    """``INPUT_RECORD``s to events. Holds the buttons down and half a pair."""

    def __init__(self) -> None:
        self._buttons = 0
        self._high_surrogate = 0

    def translate(self, record: Any) -> list[Event]:
        kind = record.EventType
        if kind == _KEY_EVENT:
            return self._key(record.Event.KeyEvent)
        if kind == _MOUSE_EVENT:
            return self._mouse(record.Event.MouseEvent)
        if kind == _SIZE_EVENT:
            size = record.Event.WindowBufferSizeEvent.dwSize
            return [ResizeEvent(size.Y, size.X)]
        if kind == _FOCUS_EVENT:
            return [FocusEvent(bool(record.Event.FocusEvent.bSetFocus))]
        return []

    def _key(self, key: Any) -> list[Event]:
        code, unit = key.wVirtualKeyCode, key.UnicodeChar
        if not key.bKeyDown:
            # Alt with digits of the keypad delivers its character on release.
            if not (code == _ALT_KEY and unit):
                return []
            state = 0
        else:
            state = key.dwControlKeyState
        if code in _MODIFIER_KEYS and key.bKeyDown:
            return []
        repeat = max(1, min(key.wRepeatCount, 100))

        if 0xD800 <= unit <= 0xDBFF:
            self._high_surrogate = unit
            return []
        high, self._high_surrogate = self._high_surrogate, 0
        if 0xDC00 <= unit <= 0xDFFF:
            if not high:
                return []
            unit = 0x10000 + ((high - 0xD800) << 10) + (unit - 0xDC00)

        modifiers = _modifiers(state)
        char = chr(unit) if unit >= 0x20 and not 0x7F <= unit < 0xA0 else ""
        name = _VIRTUAL_KEYS.get(code)
        if name is not None:
            text = {"space": " ", "tab": "\t"}.get(name, "")
            if modifiers & (Modifiers.ALT | Modifiers.CTRL):
                text = ""
            event = KeyEvent(name, text, modifiers)
        elif char and state & _RIGHT_ALT and state & _LEFT_CTRL:
            event = KeyEvent(char, char)  # AltGr
        elif modifiers & (Modifiers.CTRL | Modifiers.ALT):
            # With Ctrl the character is a control: name the key instead.
            if 0x41 <= code <= 0x5A:
                char = chr(code + 0x20)
            elif 0x30 <= code <= 0x39:
                char = chr(code)
            if not char:
                return []
            event = KeyEvent(char, "", modifiers)
        elif char:
            event = KeyEvent(char, char, modifiers & ~Modifiers.SHIFT)
        else:
            return []
        return [event] * repeat

    def _mouse(self, mouse: Any) -> list[Event]:
        column = max(0, mouse.dwMousePosition.X)
        row = max(0, mouse.dwMousePosition.Y)
        modifiers = _modifiers(mouse.dwControlKeyState)
        flags, buttons = mouse.dwEventFlags, mouse.dwButtonState
        if flags & 0xC:  # wheel, vertical (4) or horizontal (8)
            positive = not buttons & 0x8000_0000
            if flags & 0x4:
                button = "wheelup" if positive else "wheeldown"
            else:
                button = "wheelright" if positive else "wheelleft"
            return [MouseEvent(button, "wheel", column, row, modifiers)]
        if flags & 0x1:  # moved
            held = next((name for bit, name in _BUTTONS if buttons & bit), "none")
            return [MouseEvent(held, "move", column, row, modifiers)]
        events: list[Event] = []
        changed = buttons ^ self._buttons
        for bit, name in _BUTTONS:
            if changed & bit:
                action = "press" if buttons & bit else "release"
                events.append(MouseEvent(name, action, column, row, modifiers))
        self._buttons = buttons & 0x1F
        return events


@cache
def _structures() -> type:
    """The ``INPUT_RECORD`` type."""
    import ctypes

    u16, u32, i16, i32 = (
        ctypes.c_uint16,
        ctypes.c_uint32,
        ctypes.c_int16,
        ctypes.c_int32,
    )

    class Coord(ctypes.Structure):
        _fields_ = [("X", i16), ("Y", i16)]

    class KeyRecord(ctypes.Structure):
        _fields_ = [
            ("bKeyDown", i32),
            ("wRepeatCount", u16),
            ("wVirtualKeyCode", u16),
            ("wVirtualScanCode", u16),
            ("UnicodeChar", u16),
            ("dwControlKeyState", u32),
        ]

    class MouseRecord(ctypes.Structure):
        _fields_ = [
            ("dwMousePosition", Coord),
            ("dwButtonState", u32),
            ("dwControlKeyState", u32),
            ("dwEventFlags", u32),
        ]

    class SizeRecord(ctypes.Structure):
        _fields_ = [("dwSize", Coord)]

    class FocusRecord(ctypes.Structure):
        _fields_ = [("bSetFocus", i32)]

    class Union(ctypes.Union):
        _fields_ = [
            ("KeyEvent", KeyRecord),
            ("MouseEvent", MouseRecord),
            ("WindowBufferSizeEvent", SizeRecord),
            ("FocusEvent", FocusRecord),
        ]

    class InputRecord(ctypes.Structure):
        _fields_ = [("EventType", u16), ("Event", Union)]

    return InputRecord


def _kernel32() -> Any:
    import ctypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetStdHandle.restype = ctypes.c_void_p
    for name in ("GetConsoleMode", "SetConsoleMode", "ReadConsoleInputW"):
        getattr(kernel32, name).restype = ctypes.c_int32
    kernel32.GetConsoleMode.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    kernel32.SetConsoleMode.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    kernel32.ReadConsoleInputW.argtypes = [
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.c_void_p,
    ]
    return kernel32


class WindowsConsoleMode:
    """Raw console input, and virtual terminal processing for output.

    The modes and code page found on the first :meth:`enter` are restored.
    Ctrl+C arrives as a key, as processed input is off.
    """

    def __init__(self, kernel32: Any = None) -> None:
        self.kernel32 = _kernel32() if kernel32 is None else kernel32
        self._saved: tuple[int, int, int] | None = None

    def _mode(self, handle: Any) -> int:
        import ctypes

        mode = ctypes.c_uint32()
        if not self.kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            raise OSError("not a console")
        return mode.value

    def enter(self) -> None:
        kernel32 = self.kernel32
        keyboard = kernel32.GetStdHandle(_STD_INPUT)
        screen = kernel32.GetStdHandle(_STD_OUTPUT)
        if self._saved is None:
            self._saved = (
                self._mode(keyboard),
                self._mode(screen),
                kernel32.GetConsoleOutputCP(),
            )
        kernel32.SetConsoleMode(
            keyboard,
            _ENABLE_WINDOW_INPUT | _ENABLE_MOUSE_INPUT | _ENABLE_EXTENDED_FLAGS,
        )
        wanted = (
            self._saved[1]
            | _ENABLE_PROCESSED_OUTPUT
            | _ENABLE_VIRTUAL_TERMINAL_PROCESSING
            | _DISABLE_NEWLINE_AUTO_RETURN
        )
        if not kernel32.SetConsoleMode(screen, wanted):
            raise OSError("the console has no virtual terminal processing")
        kernel32.SetConsoleOutputCP(_UTF8_CODE_PAGE)

    def leave(self) -> None:
        if self._saved is None:
            return
        keyboard_mode, screen_mode, code_page = self._saved
        kernel32 = self.kernel32
        # The extended flags bit makes the saved quick edit setting count.
        kernel32.SetConsoleMode(
            kernel32.GetStdHandle(_STD_INPUT), keyboard_mode | _ENABLE_EXTENDED_FLAGS
        )
        kernel32.SetConsoleMode(kernel32.GetStdHandle(_STD_OUTPUT), screen_mode)
        kernel32.SetConsoleOutputCP(code_page)


class _ConsoleReader:
    def __init__(self) -> None:
        self.kernel32 = _kernel32()
        self.handle = self.kernel32.GetStdHandle(_STD_INPUT)

    def read(self, timeout: float) -> list[Any]:
        import ctypes

        waited = self.kernel32.WaitForSingleObject(self.handle, int(timeout * 1000))
        if waited == 0x102:  # WAIT_TIMEOUT
            return []
        if waited != 0:
            raise OSError("waiting for console input failed")
        records = (_structures() * 64)()
        count = ctypes.c_uint32()
        if not self.kernel32.ReadConsoleInputW(
            self.handle, records, len(records), ctypes.byref(count)
        ):
            raise OSError("reading console input failed")
        return list(records[: count.value])


class WindowsInput:
    """Call ``on_event`` on the loop for each console event.

    ``reader`` has ``read(timeout) -> list of records``; the default reads
    the console. Paste arrives as key events: the console API has no
    bracketed paste.
    """

    def __init__(
        self,
        loop: EventLoop,
        on_event: Callable[[Event], object],
        *,
        reader: Any = None,
        on_eof: Callable[[], object] | None = None,
    ) -> None:
        self.loop = loop
        self.on_event = on_event
        self.on_eof = on_eof
        self.reader = _ConsoleReader() if reader is None else reader
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run, name="console-input", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join()
            self._thread = None

    def _run(self) -> None:
        translator = RecordTranslator()
        while not self._stop.is_set():
            try:
                records = self.reader.read(0.1)
            except OSError:
                if self.on_eof is not None:
                    self.loop.call_soon_threadsafe(self.on_eof)
                return
            for record in records:
                for event in translator.translate(record):
                    self.loop.call_soon_threadsafe(self._deliver, event)

    def _deliver(self, event: Event) -> None:
        if not self._stop.is_set():
            self.on_event(event)
