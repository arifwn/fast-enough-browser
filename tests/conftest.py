"""Fixtures for the tests of progress reports (ADR 0020), used by every module."""

import pytest

from fastenough.utils import progress as progress_module
from fastenough.utils.progress import ProgressCancelled


class Events:
    """A progress callback that keeps the events and checks the rules on each.

    ``cancel_at=n`` raises ``error`` at the n-th event. :meth:`finish` checks
    that every piece of work has ended.
    """

    def __init__(self, cancel_at=None, error=ProgressCancelled):
        self.events = []
        self.cancel_at = cancel_at
        self.error = error
        self.raised = None
        # The running works by id: parent, last done, total and elapsed.
        self.open = {}
        self.ids = set()

    def __call__(self, event):
        self.check(event)
        self.events.append(event)
        if len(self.events) == self.cancel_at:
            # The call is over: its open work gets no end.
            self.open.clear()
            self.raised = self.error("cancel")
            raise self.raised

    def check(self, event):
        assert event.phase in ("start", "step", "end")
        if event.phase == "start":
            assert event.id not in self.ids, event
            self.ids.add(event.id)
            assert event.parent is None or event.parent in self.open, event
            assert event.done is None
            assert event.error is None
            assert event.elapsed == 0.0
            self.open[event.id] = [event, 0, event.total, 0.0]
            return
        start, done, total, elapsed = self.open[event.id]
        assert (event.work, event.parent) == (start.work, start.parent)
        assert event.resource == start.resource
        assert event.elapsed >= elapsed, event
        if total is not None:
            assert event.total == total, event
        if event.phase == "step":
            assert event.error is None
            assert event.done is not None
            assert event.done >= done, event
            assert event.total is None or event.done <= event.total, event
            self.open[event.id] = [start, event.done, event.total, event.elapsed]
        else:
            assert event.done is None
            assert not any(s[0].parent == event.id for s in self.open.values()), event
            del self.open[event.id]

    def finish(self):
        assert not self.open, self.open
        return self.events

    def summary(self):
        """``(phase, work, resource)`` of every start and end."""
        return [(e.phase, e.work, e.resource) for e in self.events if e.phase != "step"]


@pytest.fixture
def make_events():
    return Events


@pytest.fixture
def every_report(monkeypatch):
    """Send a ``step`` at every look at the clock, and look after every unit."""
    monkeypatch.setattr(progress_module, "_INTERVAL", 0.0)
    monkeypatch.setattr(progress_module, "_STRIDE_LIMIT", 1)


def _gif_pixels(indices: list[int]) -> bytes:
    """``indices`` (0 to 3) as GIF image data: a clear code before every other
    pixel keeps every code three bits wide."""
    codes: list[int] = []
    for position, index in enumerate(indices):
        if position % 2 == 0:
            codes.append(4)
        codes.append(index)
    codes.append(5)
    packed = bytearray()
    bits = count = 0
    for code in codes:
        bits |= code << count
        count += 3
        while count >= 8:
            packed.append(bits & 0xFF)
            bits >>= 8
            count -= 8
    if count:
        packed.append(bits)
    data = bytes(packed)
    blocks = b"".join(
        bytes((len(data[i : i + 255]),)) + data[i : i + 255]
        for i in range(0, len(data), 255)
    )
    return b"\x02" + blocks + b"\x00"


@pytest.fixture
def make_gif():
    """Build a GIF: ``make_gif(width, height, frames, delays=10, loops=0)``.

    Each frame is a colour number or a list of one per pixel: 0 red, 1 green,
    2 blue, 3 transparent. ``delays`` are centiseconds; ``loops`` is the
    NETSCAPE repeat count, ``None`` for no such extension.
    """

    def build(width, height, frames, delays=10, loops=0, disposal=2):
        if isinstance(delays, int):
            delays = [delays] * len(frames)
        header = b"GIF89a" + width.to_bytes(2, "little")
        header += height.to_bytes(2, "little") + b"\x81\x00\x00"
        parts = [header, bytes((255, 0, 0, 0, 255, 0, 0, 0, 255, 0, 0, 0))]
        if loops is not None:
            parts.append(
                b"!\xff\x0bNETSCAPE2.0\x03\x01" + loops.to_bytes(2, "little") + b"\x00"
            )
        for frame, delay in zip(frames, delays, strict=True):
            indices = [frame] * (width * height) if isinstance(frame, int) else frame
            parts.append(
                b"!\xf9\x04"
                + bytes((disposal << 2 | 1,))
                + delay.to_bytes(2, "little")
                + b"\x03\x00"
            )
            parts.append(b",\x00\x00\x00\x00" + header[6:10] + b"\x00")
            parts.append(_gif_pixels(indices))
        parts.append(b";")
        return b"".join(parts)

    return build
