"""Tests of ``fastenough.utils.progress``: the rules all modules share."""

import dataclasses

import pytest

from fastenough.utils import progress as progress_module
from fastenough.utils.progress import (
    ProgressCancelled,
    ProgressEvent,
    ProgressLog,
    _Guard,
    _reporter,
)


class Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock(monkeypatch):
    clock = Clock()
    monkeypatch.setattr(progress_module, "_clock", clock)
    return clock


def event(phase, id_, parent=None, elapsed=0.0, work="layout", error=None):
    return ProgressEvent(
        phase, work, id_, parent, "u", elapsed=elapsed, error=error, done=None
    )


def test_no_callback_no_reporter():
    assert _reporter(None) is None


def test_events_are_frozen_and_cancel_is_not_an_exception():
    with pytest.raises(dataclasses.FrozenInstanceError):
        event("start", 1).work = "x"
    assert not issubclass(ProgressCancelled, Exception)
    assert issubclass(ProgressCancelled, BaseException)


def test_nesting_and_ids(make_events):
    events = make_events()
    reporter = _reporter(events)
    with reporter.start("style", "page"):
        with reporter.start("fetch", "a"):
            pass
        with reporter.start("decode-image", "a"):
            pass
    with reporter.start("layout", "page"):
        pass
    events.finish()
    ids = [e.id for e in events.events if e.phase == "start"]
    assert len(set(ids)) == 4
    parents = [e.parent for e in events.events if e.phase == "start"]
    assert parents == [None, ids[0], ids[0], None]


def test_steps_are_limited_in_time(make_events, clock):
    events = make_events()
    with _reporter(events).start("layout") as work:
        for i in range(1000):
            clock.now += 0.001
            work.step(i)
    steps = [e for e in events.finish() if e.phase == "step"]
    assert 8 <= len(steps) <= 10
    assert events.events[-1].elapsed == pytest.approx(1.0)


def test_done_never_goes_down_nor_past_total(make_events, every_report):
    events = make_events()
    with _reporter(events).start("decode-image") as work:
        work.step(5, 10)
        work.step(3)
        work.step(99, 1000)
        work.step()
        work.tick()
    events.finish()
    steps = [(e.done, e.total) for e in events.events if e.phase == "step"]
    assert steps == [(5, 10), (5, 10), (10, 10), (10, 10), (10, 10)]


def test_advance_and_visit_count_each_key_once(make_events, every_report):
    events = make_events()
    with _reporter(events).start("layout") as work:
        work.visit(1)
        work.visit(2)
        work.visit(1)
    assert [e.done for e in events.events if e.phase == "step"] == [1, 2, 2]


def test_failing_work_ends_innermost_first(make_events):
    events = make_events()
    reporter = _reporter(events)
    error = ValueError("bug")
    with pytest.raises(ValueError, match="bug") as caught, reporter.start("style"):  # noqa: PT012
        reporter.start("parse-stylesheet")
        reporter.start("parse-stylesheet")
        raise error
    assert caught.value is error
    ends = [e for e in events.finish() if e.phase == "end"]
    assert [e.error for e in ends] == [error] * 3
    assert [e.work for e in ends] == ["parse-stylesheet"] * 2 + ["style"]


@pytest.mark.parametrize("error", [ProgressCancelled, KeyboardInterrupt, GeneratorExit])
def test_no_end_after_what_is_not_an_exception(make_events, error):
    events = make_events()
    reporter = _reporter(events)
    with pytest.raises(error), reporter.start("style"):  # noqa: PT012
        reporter.start("fetch")
        raise error
    assert [e.phase for e in events.events] == ["start", "start"]
    # The record of open work is gone, so the next call has no stale parent.
    with reporter.start("layout"):
        pass
    assert events.events[-1].parent is None


@pytest.mark.parametrize("error", [ProgressCancelled, ValueError])
@pytest.mark.parametrize("cancel_at", [1, 2, 3, 4])
def test_nothing_follows_a_callback_that_raised(make_events, error, cancel_at):
    events = make_events(cancel_at, error)
    reporter = _reporter(events)
    with (
        pytest.raises(error) as caught,
        reporter.start("style"),
        reporter.start("fetch"),
    ):
        pass
    assert caught.value is events.raised
    assert len(events.events) == cancel_at
    events.cancel_at = None
    events.ids.clear()
    with reporter.start("layout"):
        pass
    assert events.events[-1].parent is None


def test_check_raises_only_what_the_callback_raised(make_events):
    reporter = _reporter(make_events(1, ValueError))
    with pytest.raises(ValueError, match="cancel") as caught:
        reporter.start("style")
    reporter.check(ValueError("other"))
    with pytest.raises(ValueError, match="cancel"):
        reporter.check(caught.value)


def test_guard_passes_on_only_sense():
    calls = []
    guard = _Guard(lambda done, total: calls.append((done, total)))
    for args in [(1, 10), (2.7, None), ("x",), (None,), (-1, 5), (float("nan"), 1)]:
        guard(*args)
    guard(float("inf"), 1)
    guard(3, -4)
    guard(4, object())
    assert calls == [(1, 10), (2, None), (3, None)]
    guard.close()
    guard(9, 9)
    assert len(calls) == 3


def test_guard_raises_again_what_a_decoder_swallowed():
    error = ProgressCancelled()

    def cancel(done, total):
        raise error

    guard = _Guard(cancel)
    for _ in range(3):
        try:
            guard(1, 2)
        except BaseException:  # noqa: BLE001, S110 - a decoder that swallows
            pass
    with pytest.raises(ProgressCancelled) as caught:
        guard.close()
    assert caught.value is error


def test_log_own_time_slowest_and_forwarding():
    seen = []
    log = ProgressLog(seen.append)
    events = [
        event("start", 1, work="layout"),
        event("start", 2, parent=1, work="fetch"),
        event("end", 2, parent=1, elapsed=3.0, work="fetch"),
        event("start", 3, parent=1, work="decode-image"),
        event("end", 3, parent=1, elapsed=1.0, work="decode-image"),
        event("end", 1, elapsed=5.5, work="layout"),
    ]
    for item in events:
        log(item)
    assert seen == events
    assert [(e.work, e.elapsed, e.own) for e in log.slowest()] == [
        ("fetch", 3.0, 3.0),
        ("layout", 5.5, 1.5),
        ("decode-image", 1.0, 1.0),
    ]
    assert [e.work for e in log.slowest(1)] == ["fetch"]
    assert log.slowest(0) == []


def test_log_interleaved_and_own_time_not_below_zero():
    log = ProgressLog()
    for item in [
        event("start", 1),
        event("start", 2),
        event("start", 3, parent=1),
        event("start", 4, parent=2),
        event("end", 4, parent=2, elapsed=1.0),
        event("end", 3, parent=1, elapsed=9.0),
        event("end", 2, elapsed=4.0),
        event("end", 1, elapsed=2.0),
    ]:
        log(item)
    own = {e.id: e.own for e in log.entries}
    assert own == {4: 1.0, 3: 9.0, 2: 3.0, 1: 0.0}


def test_log_with_a_cancel_and_several_calls(make_events):
    log = ProgressLog()

    seen = []

    def cancel_at_third(item):
        log(item)
        seen.append(item)
        if len(seen) == 3:
            raise ProgressCancelled

    reporter = _reporter(cancel_at_third)
    with pytest.raises(ProgressCancelled), reporter.start("style"):  # noqa: SIM117
        with reporter.start("fetch"):
            assert log.slowest() == []
    with reporter.start("layout"):
        pass
    assert [e.work for e in log.entries] == ["fetch", "layout"]
