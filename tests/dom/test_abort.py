"""AbortController and AbortSignal (DOM Standard §3), with ports of
web-platform-tests ``dom/abort``. The ``onabort`` handler attribute belongs to
the script bindings, so ``add_event_listener("abort", ...)`` stands for it.
"""

from __future__ import annotations

import pytest

from fastenough import dom
from fastenough.dom import AbortController, AbortError, AbortSignal


def _on_abort(signal, callback):
    signal.add_event_listener("abort", callback)


# AbortSignal.any.js (event.any.js in the current tree)
def test_wpt_abort_fires_synchronously_once():
    controller = AbortController()
    signal = controller.signal
    seen = []
    assert not signal.aborted
    assert signal.reason is None
    _on_abort(signal, lambda e: seen.append(e))
    controller.abort()
    assert signal.aborted
    assert len(seen) == 1
    assert isinstance(signal.reason, AbortError)
    assert signal.reason.name == "AbortError"
    controller.abort()
    assert len(seen) == 1
    assert controller.signal is signal
    event = seen[0]
    assert (event.type, event.target, event.bubbles, event.is_trusted) == (
        "abort",
        signal,
        False,
        True,
    )


def test_wpt_listener_added_after_abort_is_not_called():
    controller = AbortController()
    controller.abort()
    calls = []
    _on_abort(controller.signal, calls.append)
    assert calls == []


def test_wpt_static_abort():
    signal = AbortSignal.abort()
    assert signal.aborted
    assert isinstance(signal.reason, AbortError)
    assert signal.reason is signal.reason
    reason = ValueError("hello")
    assert AbortSignal.abort(reason).reason is reason


@pytest.mark.parametrize("reason", [None, "hello", 0])
def test_wpt_explicit_reasons_are_kept(reason):
    controller = AbortController()
    controller.abort(reason)
    assert controller.signal.aborted
    assert controller.signal.reason == reason
    with pytest.raises(AbortError) as info:
        controller.signal.throw_if_aborted()
    assert info.value.reason == reason


def test_wpt_throw_if_aborted():
    AbortController().signal.throw_if_aborted()
    reason = ValueError("boom")
    signal = AbortSignal.abort(reason)
    with pytest.raises(ValueError, match="boom") as info:
        signal.throw_if_aborted()
    assert info.value is reason
    with pytest.raises(AbortError):
        AbortSignal.abort().throw_if_aborted()


def test_wpt_default_reason_is_the_same_object():
    controller = AbortController()
    controller.abort()
    assert controller.signal.reason is controller.signal.reason


# abort-signal-any.any.js with resources/abort-signal-any-tests.js
def test_wpt_any_of_nothing():
    assert not AbortSignal.any([]).aborted


def test_wpt_any_follows_a_single_signal():
    controller = AbortController()
    combined = AbortSignal.any([controller.signal])
    assert combined is not controller.signal
    assert combined.reason is None
    seen = []
    _on_abort(combined, lambda e: seen.append(e.target))
    controller.abort("reason string")
    assert combined.aborted
    assert combined.reason == "reason string"
    assert seen == [combined]


@pytest.mark.parametrize("which", [0, 1, 2])
def test_wpt_any_follows_multiple_signals(which):
    controllers = [AbortController() for _ in range(3)]
    combined = AbortSignal.any(c.signal for c in controllers)
    fired = []
    _on_abort(combined, fired.append)
    controllers[which].abort()
    assert fired
    assert combined.aborted
    assert combined.reason.name == "AbortError"


def test_wpt_any_of_aborted_signals_takes_the_first_reason():
    controllers = [AbortController() for _ in range(3)]
    controllers[1].abort("reason 1")
    controllers[2].abort("reason 2")
    signals = [c.signal for c in controllers]
    for combined in (
        AbortSignal.any(signals),
        AbortSignal.any([signals[1], signals[2], signals[1]]),
    ):
        assert combined.aborted
        assert combined.reason == "reason 1"


def test_wpt_any_with_the_same_signal_twice():
    controller = AbortController()
    combined = AbortSignal.any([controller.signal, controller.signal])
    calls = []
    _on_abort(combined, calls.append)
    controller.abort("reason")
    assert combined.reason == "reason"
    assert len(calls) == 1


@pytest.mark.parametrize("which", [0, 1, 2])
def test_wpt_any_signals_compose(which):
    controllers = [AbortController() for _ in range(3)]
    first = AbortSignal.any([controllers[0].signal, controllers[1].signal])
    second = AbortSignal.any([first, controllers[2].signal])
    fired = []
    _on_abort(second, fired.append)
    controllers[which].abort()
    assert fired
    assert second.reason.name == "AbortError"


def test_wpt_any_with_intermediate_signals():
    controller = AbortController()
    combined = AbortSignal.any([controller.signal])
    for _ in range(3):
        combined = AbortSignal.any([combined])
    fired = []
    _on_abort(combined, fired.append)
    assert not combined.aborted
    controller.abort("the reason")
    assert fired
    assert combined.reason == "the reason"


def test_wpt_any_events_fire_in_order():
    controller = AbortController()
    signals = [controller.signal]
    signals.append(AbortSignal.any([controller.signal]))
    signals.append(AbortSignal.any([controller.signal]))
    signals.append(AbortSignal.any([signals[0]]))
    signals.append(AbortSignal.any([signals[1]]))
    result = []
    for number, signal in enumerate(signals):
        _on_abort(signal, lambda e, number=number: result.append(number))
    controller.abort()
    assert result == [0, 1, 2, 3, 4]


def test_wpt_dependents_are_aborted_before_any_event_fires():
    controller = AbortController()
    first = AbortSignal.any([controller.signal])
    second = AbortSignal.any([first])
    seen = []

    def check(event):
        third = AbortSignal.any([second])
        seen.append(
            (controller.signal.aborted, first.aborted, second.aborted, third.aborted)
        )

    _on_abort(controller.signal, check)
    controller.abort()
    assert seen == [(True, True, True, True)]


def test_wpt_reentrant_abort_of_a_dependent():
    controller1, controller2 = AbortController(), AbortController()
    combined = AbortSignal.any([controller1.signal, controller2.signal])
    count = []
    _on_abort(controller1.signal, lambda e: controller2.abort("reason 2"))
    _on_abort(combined, count.append)
    controller1.abort("reason 1")
    assert len(count) == 1
    assert combined.reason == "reason 1"


def test_wpt_any_uses_the_same_reason_object():
    source = AbortSignal.abort()
    assert AbortSignal.any([source]).reason is source.reason
    controller = AbortController()
    dependent = AbortSignal.any([controller.signal])
    controller.abort()
    assert dependent.reason is controller.signal.reason


# abort-signal-any-crash.html: a dependent nobody refers to must not crash.
def test_wpt_unreferenced_dependents():
    controller = AbortController()
    AbortSignal.any([AbortSignal.any([controller.signal])])
    controller.abort()


def test_any_rejects_non_signals():
    with pytest.raises(TypeError):
        AbortSignal.any([AbortController()])


def test_abort_is_not_an_event_listener_exception():
    controller = AbortController()
    errors = []
    previous = dom.set_exception_reporter(lambda error, cb: errors.append(error))
    try:
        _on_abort(controller.signal, lambda e: 1 / 0)
        controller.abort()
    finally:
        dom.set_exception_reporter(previous)
    assert len(errors) == 1
    assert controller.signal.aborted
