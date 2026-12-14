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
