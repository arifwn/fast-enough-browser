"""The clipboard of the Wayland layer against the fake compositor."""

from __future__ import annotations

import contextlib
import os
import select
import threading
import time

import pytest

from fastenough.ui.loop import EventLoop
from fastenough.ui.wayland import MAX_CLIPBOARD, _clipboard
from tests.ui.wayland.conftest import DEFAULT_GLOBALS as _GLOBALS

_TYPES = ["text/plain;charset=utf-8", "UTF8_STRING", "text/plain", "TEXT", "STRING"]


class Session:
    """A display on a loop, with the compositor answering on its thread."""

    def __init__(self, display, compositor) -> None:
        self.display = display
        self.comp = compositor
        self.clipboard = display.clipboard
        self.loop = EventLoop()
        self.answers: list[tuple[str | None, bool]] = []
        self.serving = compositor.serving()
        self.serving.__enter__()
        display.attach(self.loop)

    def close(self) -> None:
        self.serving.__exit__(None, None, None)
        self.loop.close()

    def run(self, seconds: float = 0.02) -> None:
        self.loop.call_later(seconds, self.loop.stop)
        self.loop.run()

    def wait(self, condition, timeout: float = 10.0) -> None:
        end = time.monotonic() + timeout
        while not condition():
            assert time.monotonic() < end, "timed out"
            self.run()

    def paste(self) -> tuple[str | None, bool]:
        before = len(self.answers)
        self.clipboard.request_text(lambda *answer: self.answers.append(answer))
        self.wait(lambda: len(self.answers) > before)
        return self.answers[-1]

    def copy(self, text: str, serial: int = 7) -> None:
        sent = len(self.comp.serials)
        assert self.clipboard.set_text(text, serial)
        # Until the compositor has announced it back.
        self.wait(lambda: len(self.comp.serials) > sent)
        self.wait(lambda: self.comp.offers.get(self.clipboard._selection) is not None)
        self.wait(
            lambda: (
                self.comp.offers.get(self.clipboard._selection)
                == self.comp.selection_source
                and self.clipboard._offers.get(self.clipboard._selection) == _TYPES
            )
        )

    def foreign(self, types, data: bytes, *, hold: bool = False) -> list[int]:
        """Another client's selection; returns the pipes it was asked to fill."""
        asked: list[int] = []

        def write(fd: int) -> None:
            with contextlib.suppress(OSError):
                view = memoryview(data)
                while view:
                    view = view[os.write(fd, view) :]
            os.close(fd)

        def owner(mime_type: str, fd: int) -> None:
            asked.append(fd)
            self.types_asked.append(mime_type)
            if not hold:
                threading.Thread(target=write, args=(fd,), daemon=True).start()

        self.types_asked: list[str] = []
        offer = self.comp.offer_selection(types, owner)
        self.wait(
            lambda: (
                self.clipboard._selection == offer
                and len(self.clipboard._offers[offer]) == len(types)
            )
        )
        return asked

    def read_from_source(self) -> int:
        """Ask the current source to send; returns the pipe's read end."""
        read, write = os.pipe()
        self.comp.send_event(
            self.comp.selection_source, "send", "text/plain", write, fds=(write,)
        )
        os.close(write)
        return read


@pytest.fixture
def session(display_factory):
    display, compositor = display_factory()
    it = Session(display, compositor)
    yield it
    it.close()


def _drain(session: Session, read: int) -> bytes:
    """Everything written into the pipe, read while the loop runs."""
    os.set_blocking(read, False)
    data = bytearray()
    end = time.monotonic() + 10
    while True:
        assert time.monotonic() < end, "timed out"
        if not select.select([read], [], [], 0)[0]:
            session.run(0.005)
            continue
        chunk = os.read(read, 65536)
        if not chunk:
            os.close(read)
            return bytes(data)
        data += chunk


def _open_fds() -> int:
    return len(os.listdir("/proc/self/fd"))


def test_copies_and_pastes_back(session):
    session.copy("h\u00e9llo\nworld", serial=42)
    assert session.paste() == ("h\u00e9llo\nworld", False)
    assert session.comp.serials == [42]
    assert session.comp.sources[session.comp.selection_source] == _TYPES


def test_a_large_text_of_our_own_does_not_deadlock(session):
    text = "0123456789" * 80_000  # far more than a pipe holds
    session.copy(text)
    assert session.paste() == (text, False)


def test_texts_over_the_cap_are_cut_between_characters(session):
    session.copy("a" + "\u00e9" * MAX_CLIPBOARD)
    text, cut = session.paste()
    assert not cut
    assert text == "a" + "\u00e9" * ((MAX_CLIPBOARD - 1) // 2)
    session.foreign(["text/plain"], b"a" + "\u00e9".encode() * MAX_CLIPBOARD)
    text, cut = session.paste()
    assert cut
    assert text == "a" + "\u00e9" * ((MAX_CLIPBOARD - 1) // 2)


def test_offers_reuse_ids_and_descriptors_are_closed(session):
    session.copy("warm up")
    session.paste()
    before = _open_fds()
    for n in range(20):
        session.copy(f"text {n}" * 5000)
        assert session.paste() == (f"text {n}" * 5000, False)
    session.run(0.1)
    assert _open_fds() == before
    # Ids came round again, old offers and sources were destroyed.
    assert max(session.comp.offers) < 0xFF000004
    assert len(session.comp.offers) == 1
    assert len(session.comp.sources) == 1
    assert len(session.clipboard._sources) == 1


def test_a_cancelled_source_is_dropped(session):
    session.copy("mine")
    source = session.comp.selection_source
    session.comp.send_event(source, "cancelled")
    session.wait(lambda: source not in session.comp.sources)
    assert not session.clipboard._sources


def test_a_slow_reader_gets_it_all(session):
    text = "x" * 500_000
    session.copy(text)
    read = session.read_from_source()
    session.wait(lambda: session.clipboard._transfers)
    session.run(0.2)  # nothing is read, and the loop goes on
    assert _drain(session, read) == text.encode()
    assert not session.clipboard._transfers


def test_a_reader_that_stops_is_given_up(session, monkeypatch):
    monkeypatch.setattr(_clipboard, "_SEND_TIMEOUT", 0.2)
    session.copy("x" * 500_000)
    before = _open_fds()
    read = session.read_from_source()
    session.wait(lambda: session.clipboard._transfers)
    session.wait(lambda: not session.clipboard._transfers)
    assert len(_drain(session, read)) < 500_000
    assert _open_fds() == before


def test_a_closed_pipe_is_no_error(session):
    session.copy("x" * 500_000)
    before = _open_fds()
    read = session.read_from_source()
    session.wait(lambda: session.clipboard._transfers)
    os.close(read)
    session.wait(lambda: not session.clipboard._transfers)
    assert _open_fds() == before
    assert session.paste()[0] == "x" * 500_000


def test_another_clients_plain_text(session):
    session.foreign(["image/png", "text/plain"], b"from there \xff")
    assert session.paste() == ("from there \ufffd", False)
    assert session.types_asked == ["text/plain"]


def test_an_offer_with_no_text_and_no_selection(session):
    assert session.paste() == (None, False)
    session.foreign(["image/png"], b"")
    assert session.paste() == (None, False)
    session.foreign(["text/plain"], b"text")
    old = session.clipboard._selection
    session.comp.send_event(session.comp.data_device, "selection", None)
    session.wait(lambda: old not in session.comp.offers)
    assert session.paste() == (None, False)


def test_a_writer_that_never_ends_times_out(session, monkeypatch):
    monkeypatch.setattr(_clipboard, "_RECEIVE_TIMEOUT", 0.2)
    asked = session.foreign(["text/plain"], b"", hold=True)
    before = _open_fds()
    assert session.paste() == (None, False)
    os.close(asked[0])
    assert _open_fds() == before


def test_drag_offers_are_destroyed(session):
    comp = session.comp
    offer = comp.allocate_server_id("wl_data_offer", 3)
    comp.offers[offer] = None
    comp.send_event(comp.data_device, "data_offer", offer)
    comp.send_event(comp.data_device, "enter", 1, 1, 0.0, 0.0, offer)
    comp.send_event(comp.data_device, "leave")
    session.wait(lambda: offer not in comp.offers)


def test_close_gives_up_what_is_under_way(session):
    session.copy("x" * 500_000)
    before = _open_fds()
    read = session.read_from_source()
    session.wait(lambda: session.clipboard._transfers)
    session.clipboard.close()
    assert not session.clipboard._transfers
    os.close(read)
    assert _open_fds() == before
    assert not session.clipboard.set_text("late", 1)


def test_without_a_data_device_manager(display_factory):
    needed = ("wl_compositor", "wl_shm", "xdg_wm_base", "wl_seat")
    globals_list = [g for g in _GLOBALS if g.interface in needed]
    display, compositor = display_factory(globals_list)
    answers: list = []
    assert not display.clipboard.available
    assert not display.clipboard.set_text("text", 1)
    display.clipboard.request_text(lambda *answer: answers.append(answer))
    assert answers == [(None, False)]
    assert not compositor.data_device
