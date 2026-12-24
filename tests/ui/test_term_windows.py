"""The Windows console backend, with fake records and a fake kernel32."""

import ctypes
import threading
from types import SimpleNamespace as NS

import pytest

from fastenough.ui.loop import EventLoop
from fastenough.ui.term import input_windows
from fastenough.ui.term.input import (
    FocusEvent,
    KeyEvent,
    Modifiers,
    MouseEvent,
    ResizeEvent,
)
from fastenough.ui.term.input_windows import (
    RecordTranslator,
    WindowsConsoleMode,
    WindowsInput,
)

SHIFT, ALT, CTRL = Modifiers.SHIFT, Modifiers.ALT, Modifiers.CTRL


def key(code=0, char="", state=0, down=True, repeat=1):
    record = NS(
        bKeyDown=down,
        wRepeatCount=repeat,
        wVirtualKeyCode=code,
        UnicodeChar=ord(char) if char else 0,
        dwControlKeyState=state,
    )
    return NS(EventType=1, Event=NS(KeyEvent=record))


def mouse(x, y, buttons=0, flags=0, state=0):
    record = NS(
        dwMousePosition=NS(X=x, Y=y),
        dwButtonState=buttons,
        dwEventFlags=flags,
        dwControlKeyState=state,
    )
    return NS(EventType=2, Event=NS(MouseEvent=record))


@pytest.mark.parametrize(
    ("record", "expected"),
    [
        (key(0x41, "a"), KeyEvent("a", "a")),
        (key(0x41, "A", 0x10), KeyEvent("A", "A")),
        (key(0x41, "\x01", 0x8), KeyEvent("a", "", CTRL)),
        (key(0x42, "b", 0x2), KeyEvent("b", "", ALT)),
        (key(0x32, "@", 0x1 | 0x8), KeyEvent("@", "@")),  # AltGr
        (key(0x26), KeyEvent("up")),
        (key(0x25, state=0x4), KeyEvent("left", "", CTRL)),
        (key(0x09, "\t", 0x10), KeyEvent("tab", "\t", SHIFT)),
        (key(0x20, " "), KeyEvent("space", " ")),
        (key(0x1B, "\x1b"), KeyEvent("escape")),
        (key(0x0D, "\r"), KeyEvent("enter")),
        (key(0x74), KeyEvent("f5")),
        (key(0x12, "\u00e9", down=False), KeyEvent("\u00e9", "\u00e9")),
    ],
)
def test_keys(record, expected):
    assert RecordTranslator().translate(record) == [expected]


@pytest.mark.parametrize(
    "record",
    [
        key(0x41, "a", down=False),
        key(0x10, state=0x10),
        key(0x11, state=0x8),
        key(0, "\udc00"),
        NS(EventType=8),
    ],
)
def test_ignored(record):
    assert RecordTranslator().translate(record) == []


def test_repeat_and_surrogates():
    translator = RecordTranslator()
    assert translator.translate(key(0x41, "a", repeat=3)) == [KeyEvent("a", "a")] * 3
    assert translator.translate(key(0, "\ud83d")) == []
    assert translator.translate(key(0, "\ude00")) == [
        KeyEvent("\U0001f600", "\U0001f600")
    ]


def test_mouse():
    translator = RecordTranslator()
    events = []
    for record in (
        mouse(1, 2, buttons=1),
        mouse(2, 2, buttons=1, flags=1),
        mouse(2, 2),
        mouse(0, 0, buttons=0x0078_0000, flags=4),
        mouse(0, 0, buttons=0xFF88_0000, flags=4, state=0x10),
        mouse(3, 3, flags=1),
    ):
        events += translator.translate(record)
    assert events == [
        MouseEvent("left", "press", 1, 2),
        MouseEvent("left", "move", 2, 2),
        MouseEvent("left", "release", 2, 2),
        MouseEvent("wheelup", "wheel", 0, 0),
        MouseEvent("wheeldown", "wheel", 0, 0, SHIFT),
        MouseEvent("none", "move", 3, 3),
    ]


def test_size_and_focus():
    translator = RecordTranslator()
    size = NS(EventType=4, Event=NS(WindowBufferSizeEvent=NS(dwSize=NS(X=100, Y=30))))
    focus = NS(EventType=0x10, Event=NS(FocusEvent=NS(bSetFocus=1)))
    assert translator.translate(size) == [ResizeEvent(30, 100)]
    assert translator.translate(focus) == [FocusEvent(True)]


def test_record_structure_layout():
    record = input_windows._structures()()
    assert ctypes.sizeof(record) == 20
    record.EventType = 1
    record.Event.KeyEvent.bKeyDown = 1
    record.Event.KeyEvent.wVirtualKeyCode = 0x41
    record.Event.KeyEvent.UnicodeChar = ord("a")
    assert RecordTranslator().translate(record) == [KeyEvent("a", "a")]


class FakeKernel32:
    def __init__(self, virtual_terminal=True):
        self.modes = {-10: 0x1F7, -11: 0x3}
        self.code_page = 437
        self.virtual_terminal = virtual_terminal

    def GetStdHandle(self, number):
        return number

    def GetConsoleMode(self, handle, pointer):
        pointer._obj.value = self.modes[handle]
        return 1

    def SetConsoleMode(self, handle, mode):
        if handle == -11 and mode & 4 and not self.virtual_terminal:
            return 0
        self.modes[handle] = mode
        return 1

    def GetConsoleOutputCP(self):
        return self.code_page

    def SetConsoleOutputCP(self, code_page):
        self.code_page = code_page


def test_console_modes():
    kernel32 = FakeKernel32()
    mode = WindowsConsoleMode(kernel32)
    mode.enter()
    mode.enter()  # must not save the raw modes
    assert kernel32.modes == {-10: 0x98, -11: 0x3 | 0x1 | 0x4 | 0x8}
    assert kernel32.code_page == 65001
    mode.leave()
    assert kernel32.modes == {-10: 0x1F7, -11: 0x3}
    assert kernel32.code_page == 437
    with pytest.raises(OSError, match="virtual terminal"):
        WindowsConsoleMode(FakeKernel32(virtual_terminal=False)).enter()


class FakeReader:
    def __init__(self):
        self.batches = [[key(0x41, "a"), key(0x42, "b")]]
        self.idle = threading.Event()

    def read(self, timeout):
        if self.batches:
            return self.batches.pop()
        raise OSError("closed")


def test_input_thread_posts_to_the_loop():
    with EventLoop() as loop:
        loop.call_later(5, loop.stop)
        events = []
        threads = []

        def on_event(event):
            events.append(event.name)
            threads.append(threading.current_thread())

        source = WindowsInput(loop, on_event, reader=FakeReader(), on_eof=loop.stop)
        source.start()
        loop.run()
        source.stop()
    assert events == ["a", "b"]
    assert set(threads) == {threading.main_thread()}
