"""The terminal input decoder, and POSIX input through a pseudo-terminal."""

import random

import pytest

from fastenough.ui.loop import EventLoop
from fastenough.ui.term.input import (
    MAX_PASTE,
    MAX_SEQUENCE,
    MAX_STRING,
    Decoder,
    FocusEvent,
    KeyEvent,
    Modifiers,
    MouseEvent,
    PasteEvent,
    Reply,
)
from fastenough.ui.term.input_posix import PosixInput
from fastenough.ui.term.output import PosixMode

SHIFT, ALT, CTRL = Modifiers.SHIFT, Modifiers.ALT, Modifiers.CTRL


def decode(data):
    decoder = Decoder()
    return decoder.feed(data) + decoder.flush()


def key(name, modifiers=Modifiers.NONE, text=""):
    return KeyEvent(name, text, modifiers)


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        (b"a", key("a", text="a")),
        (b" ", key("space", text=" ")),
        ("\u00e9".encode(), key("\u00e9", text="\u00e9")),
        ("\U0001f600".encode(), key("\U0001f600", text="\U0001f600")),
        (b"\r", key("enter")),
        (b"\t", key("tab", text="\t")),
        (b"\x7f", key("backspace")),
        (b"\x08", key("backspace", CTRL)),
        (b"\x00", key("space", CTRL)),
        (b"\x01", key("a", CTRL)),
        (b"\n", key("j", CTRL)),
        (b"\x1f", key("_", CTRL)),
        (b"\x1b", key("escape")),
        (b"\x1b\x1b", key("escape", ALT)),
        (b"\x1bb", key("b", ALT)),
        (b"\x1b\x7f", key("backspace", ALT)),
        (b"\x1b\x01", key("a", ALT | CTRL)),
        (b"\x1b[", key("[", ALT)),
        (b"\x1bO", key("O", ALT)),
        (b"\x1bP", key("P", ALT)),
        (b"\x1b]", key("]", ALT)),
        (b"\x1b_", key("_", ALT)),
        (b"\x1b[A", key("up")),
        (b"\x1b[1;5C", key("right", CTRL)),
        (b"\x1b[1;4D", key("left", SHIFT | ALT)),
        (b"\x1b[H", key("home")),
        (b"\x1b[F", key("end")),
        (b"\x1b[3~", key("delete")),
        (b"\x1b[5;2~", key("pageup", SHIFT)),
        (b"\x1b[15~", key("f5")),
        (b"\x1b[24;5~", key("f12", CTRL)),
        (b"\x1b[Z", key("tab", SHIFT)),
        (b"\x1b[1;2R", key("f3", SHIFT)),
        (b"\x1b[[B", key("f2")),
        (b"\x1bOP", key("f1")),
        (b"\x1bOA", key("up")),
        (b"\x1bOM", key("enter")),
        (b"\x1bOp", key("0", text="0")),
        (b"\x1b\x1b[A", key("up", ALT)),
        # xterm's modifyOtherKeys.
        (b"\x1b[27;5;9~", key("tab", CTRL, "\t")),
        # The kitty keyboard protocol.
        (b"\x1b[27u", key("escape")),
        (b"\x1b[105;5u", key("i", CTRL)),
        (b"\x1b[9;1u", key("tab", text="\t")),
        (b"\x1b[98;4u", key("b", SHIFT | ALT)),
        (b"\x1b[13;2u", key("enter", SHIFT)),
        (b"\x1b[97;129u", key("a", text="a")),  # num lock
        (b"\x1b[57400;5u", key("1", CTRL)),
        (b"\x1b[57376u", key("f13")),
        (b"\x1b[I", FocusEvent(True)),
        (b"\x1b[O", FocusEvent(False)),
        (b"\x1b[<0;3;2M", MouseEvent("left", "press", 2, 1)),
        (b"\x1b[<0;3;2m", MouseEvent("left", "release", 2, 1)),
        (b"\x1b[<2;1;1M", MouseEvent("right", "press", 0, 0)),
        (b"\x1b[<32;4;5M", MouseEvent("left", "move", 3, 4)),
        (b"\x1b[<35;4;5M", MouseEvent("none", "move", 3, 4)),
        (b"\x1b[<64;1;1M", MouseEvent("wheelup", "wheel", 0, 0)),
        (b"\x1b[<81;1;1M", MouseEvent("wheeldown", "wheel", 0, 0, CTRL)),
        (b"\x1b[<128;1;1M", MouseEvent("back", "press", 0, 0)),
        (b"\x1b[200~a\r\nb\x1b[Ac\x1b[201~", PasteEvent("a\nb\x1b[Ac")),
        (b"\x1b[?62;4;22c", Reply("da1", (62, 4, 22))),
        (b"\x1b[>41;354;0c", Reply("da2", (41, 354, 0))),
        (b"\x1b[?1u", Reply("kitty-keyboard", (1,))),
        (b"\x1b[?2026;2$y", Reply("mode", (2026, 2))),
        (b"\x1b[6;18;9t", Reply("window", (6, 18, 9))),
        (b"\x1bP>|XTerm(390)\x1b\\", Reply("xtversion", data="XTerm(390)")),
        (b"\x1b_Gi=31;OK\x1b\\", Reply("kitty-graphics", data="i=31;OK")),
        (b"\x1b]11;rgb:1e1e/2/0ff\x07", Reply("background", data="rgb:1e1e/2/0ff")),
        (b"\x1b]11;rgb:f/f/f\x1b\\", Reply("background", data="rgb:f/f/f")),
    ],
)
def test_decodes(data, expected):
    assert decode(data) == [expected]
    # The same whatever way the bytes are split across reads.
    decoder = Decoder()
    events = []
    for i in range(len(data)):
        events += decoder.feed(data[i : i + 1])
    assert events + decoder.flush() == [expected]
    assert not decoder.pending


@pytest.mark.parametrize(
    "data",
    [
        b"\x1b[?99z",
        b"\x1b[12;40R",  # a cursor position report
        b"\x1b[<0;1M",
        b"\x1b[M abc"[:6],  # X10 mouse
        b"\x1b[57441u",  # a modifier key
        b"\x1b[97;1:3u",  # a release
        b"\x1b[55296u",
        b"\x1b]10;rgb:0/0/0\x07",  # the foreground, which is not asked for
        b"\x1b]10;rgb:0/0/0\x1b\\",
        b"\xff\xfe\x80",
        b"\xc2\x9b",  # a C1 control
        b"\xed\xa0\x80",  # a surrogate
        b"\x1b[201~",
        b"\x1b[12;",  # broken off, and dropped by flush
        b"\x1b]0;never ends",
    ],
)
def test_drops(data):
    assert decode(data) == []


def test_broken_sequence_does_not_eat_what_follows():
    assert decode(b"\x1b[1\rx") == [key("enter"), key("x", text="x")]
    assert decode(b"\xc3x") == [key("x", text="x")]
    assert decode(b"\x1b]1\x1b[A") == [key("up")]


@pytest.mark.parametrize(
    ("start", "filler", "end"),
    [
        (b"\x1b[", b"1;", b"A"),
        (b"\x1bO", b"1", b"A"),
        (b"\x1b]0", b"a", b"\x07"),
        (b"\x1b_G", b"a", b"\x1b\\"),
    ],
)
def test_long_sequences_are_dropped_and_not_kept(start, filler, end):
    decoder = Decoder()
    assert decoder.feed(start) == []
    for _ in range(100):
        assert decoder.feed(filler * 100) == []
        assert len(decoder._buffer) <= max(MAX_SEQUENCE, MAX_STRING)
    assert decoder.feed(end + b"x") == [key("x", text="x")]


def test_endless_sequence_gives_up():
    decoder = Decoder()
    decoder.feed(b"\x1b]0")
    events = decoder.feed(b"a" * 200_000)
    assert events  # input is not swallowed for ever
    assert not decoder.pending


def test_paste_is_bounded():
    decoder = Decoder()
    decoder.feed(b"\x1b[200~")
    for _ in range(40):
        assert decoder.feed(b"a" * 65536) == []
        assert len(decoder._buffer) < 10
    (paste, typed) = decoder.feed(b"\x1b[20" + b"1~z")
    assert paste == PasteEvent("a" * MAX_PASTE)
    assert typed == key("z", text="z")


def test_unterminated_paste_ends_at_the_timeout():
    decoder = Decoder()
    decoder.feed(b"\x1b[200~hello\x1b[2")
    assert decoder.timeout == 2.0
    assert decoder.flush() == [PasteEvent("hello\x1b[2")]
    assert decoder.timeout is None


def test_never_raises_on_garbage():
    source = random.Random(1)
    pieces = [b"\x1b", b"[", b"O", b"<", b"?", b";", b":", b"1", b"200~", b"P>|"]
    pieces += [b"M", b"u", b"~", b"R", b"\\", b"\x07", b"_G", b"]", b"\xe2", b"\x80"]
    pieces += [bytes([i]) for i in range(256)]
    for _ in range(2000):
        decoder = Decoder()
        for _ in range(source.randrange(1, 6)):
            chunk = b"".join(source.choices(pieces, k=source.randrange(1, 12)))
            decoder.feed(chunk)
        decoder.flush()
        assert not decoder.pending


@pytest.fixture
def terminal(pty):
    mode = PosixMode(pty.slave)
    mode.enter()
    with EventLoop() as loop:
        loop.call_later(5, loop.stop)
        events = []

        def on_event(event):
            events.append(event)
            if event == KeyEvent("q", "q"):
                loop.stop()

        source = PosixInput(pty.slave, loop, on_event, on_eof=loop.stop)
        source.start()
        yield pty, loop, events
        source.stop()
    mode.leave()


def test_reads_a_pseudo_terminal(terminal):
    pty, loop, events = terminal
    pty.send(b"a\x03\x1b[1;5A\x1b[<0;2;2M\x1b[200~p\x1b[201~q")
    loop.run()
    assert events == [
        key("a", text="a"),
        key("c", CTRL),  # raw mode: no signal
        key("up", CTRL),
        MouseEvent("left", "press", 1, 1),
        PasteEvent("p"),
        key("q", text="q"),
    ]


def test_escape_alone_after_a_timeout(terminal):
    pty, loop, events = terminal
    pty.send(b"\x1b")
    loop.call_later(0.3, pty.send, b"q")
    loop.run()
    assert events == [key("escape"), key("q", text="q")]


def test_sequence_split_across_reads(terminal):
    pty, loop, events = terminal
    pty.send(b"\x1b[1;")
    loop.call_later(0.1, pty.send, b"5Bq")
    loop.run()
    assert events == [key("down", CTRL), key("q", text="q")]


def test_handler_error_does_not_lose_events(pty, caplog):
    mode = PosixMode(pty.slave)
    mode.enter()
    with EventLoop() as loop:
        loop.call_later(5, loop.stop)
        events = []

        def on_event(event):
            events.append(event.name)
            if event.name == "b":
                loop.stop()
            else:
                raise RuntimeError("handler")

        source = PosixInput(pty.slave, loop, on_event)
        source.start()
        pty.send(b"ab")
        loop.run()
        source.stop()
    mode.leave()
    assert events == ["a", "b"]
    assert "RuntimeError" in caplog.text


def test_end_of_file(pty_factory):
    pty = pty_factory()
    PosixMode(pty.slave).enter()
    with EventLoop() as loop:
        loop.call_later(5, pytest.fail, "no end of file")
        source = PosixInput(pty.slave, loop, print, on_eof=loop.stop)
        source.start()
        import os

        # The master going away hangs the terminal up.
        master, pty.master = pty.master, os.open(os.devnull, os.O_RDWR)
        os.close(master)
        loop.run()
