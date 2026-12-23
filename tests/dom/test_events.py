"""Events and event targets (DOM Standard §2), with ports of web-platform-tests.

The ports cite the file and, where it has one, the test name. There is no
``window``, so chains end at the Document.
"""

from __future__ import annotations

import logging

import pytest

from fastenough import dom
from fastenough.dom import Event, EventTarget

TABLE = (
    "<!DOCTYPE html><body><table id=table><tbody id=table-body>"
    "<tr id=table-row><td id=table-cell>Shady Grove</td></tr>"
    "<tr id=parent><td id=target>Over the river</td></tr>"
    "</tbody></table></body>"
)


@pytest.fixture
def chain():
    """document, html, body, table, tbody, tr, td (the target)."""
    document = dom.parse(TABLE)
    targets = [document, document.document_element, document.body]
    targets += [
        document.query_selector(f"#{name}")
        for name in ("table", "table-body", "parent", "target")
    ]
    return targets


@pytest.fixture
def reported():
    errors = []
    previous = dom.set_exception_reporter(lambda error, cb: errors.append(error))
    yield errors
    dom.set_exception_reporter(previous)


def _listen_both(targets, type, callback):
    for target in targets:
        target.add_event_listener(type, callback, True)
        target.add_event_listener(type, callback, False)


def _record(log):
    return lambda event: log.append((event.current_target, event.event_phase))


def test_event_defaults():
    event = Event("x")
    assert (event.type, event.bubbles, event.cancelable, event.composed) == (
        "x",
        False,
        False,
        False,
    )
    assert event.target is event.current_target is None
    assert event.event_phase == Event.NONE
    assert event.is_trusted is False
    assert event.return_value is True
    assert event.composed_path() == []
    assert Event("y").time_stamp >= event.time_stamp >= 0


def test_custom_event_detail():
    detail = {"a": 1}
    assert dom.CustomEvent("x", detail=detail).detail is detail
    assert dom.CustomEvent("x").detail is None
    event = dom.CustomEvent("x")
    event.init_custom_event("y", True, False, 5)
    assert (event.type, event.bubbles, event.detail) == ("y", True, 5)


# wpt dom/events/Event-dispatch-order.html
def test_wpt_event_phases_order():
    document = dom.parse("<div id=parent><div id=child></div></div>")
    parent = document.query_selector("#parent")
    child = document.query_selector("#child")
    order = []
    parent.add_event_listener("click", lambda e: order.append(1), True)
    child.add_event_listener("click", lambda e: order.append(2))
    parent.add_event_listener("click", lambda e: order.append(3))
    child.dispatch_event(Event("click", bubbles=True))
    assert order == [1, 2, 3]


# wpt dom/events/Event-dispatch-order-at-target.html (Window, MessagePort skipped)
@pytest.mark.parametrize(
    "factory",
    [
        lambda: dom.parse("").create_element("div"),
        EventTarget,
        lambda: dom.parse(""),
    ],
    ids=["element", "event-target", "document"],
)
def test_wpt_capture_listeners_run_first_at_target(factory):
    target = factory()
    order = []

    def bubbling(event):
        assert event.event_phase == Event.AT_TARGET
        order.append("bubbling")

    def capturing(event):
        assert event.event_phase == Event.AT_TARGET
        order.append("capturing")

    target.add_event_listener("test", bubbling)
    target.add_event_listener("test", capturing, True)
    for bubbles in (True, False):
        order.clear()
        target.dispatch_event(Event("test", bubbles=bubbles))
        assert order == ["capturing", "bubbling"]


# wpt Event-dispatch-bubbles-true.html / -bubbles-false.html
@pytest.mark.parametrize("bubbles", [True, False])
def test_wpt_bubbles_attribute(chain, bubbles):
    log = []
    _listen_both(chain, "foo", _record(log))
    chain[-1].dispatch_event(Event("foo", bubbles=bubbles, cancelable=True))
    expected = [(t, Event.CAPTURING_PHASE) for t in chain[:-1]]
    expected += [(chain[-1], Event.AT_TARGET)] * 2
    if bubbles:
        expected += [(t, Event.BUBBLING_PHASE) for t in chain[-2::-1]]
    assert log == expected


# wpt Event-dispatch-propagation-stopped.html, -bubble-canceled.html and
# -propagation-stopped-non-node.html
@pytest.mark.parametrize(
    "stop",
    [
        lambda e: e.stop_propagation(),
        lambda e: e.stop_immediate_propagation(),
        lambda e: setattr(e, "cancel_bubble", True),
    ],
    ids=["stop", "stop-immediate", "cancel-bubble"],
)
def test_wpt_stopping_before_dispatch(chain, stop):
    log = []
    _listen_both(chain, "foo", _record(log))
    event = Event("foo", bubbles=True)
    stop(event)
    chain[-1].dispatch_event(event)
    assert log == []
    chain[-1].dispatch_event(event)  # The first dispatch unset the flags.
    assert len(log) == 2 * len(chain)


# wpt Event-dispatch-handlers-changed.html
def test_wpt_listeners_changed_during_dispatch(chain):
    handlers = []
    marks = {}
    seen = []

    def make(number):
        def handler(event):
            target = event.current_target
            seen.append((target, number))
            if event.event_phase != Event.BUBBLING_PHASE and marks.get(target) != 1:
                target.remove_event_listener("bar", handlers[0], True)
                target.add_event_listener("bar", handlers[2], True)
                marks[target] = 1
            if event.event_phase != Event.CAPTURING_PHASE and marks.get(target) != 3:
                target.remove_event_listener("bar", handlers[0], False)
                target.add_event_listener("bar", handlers[3], False)
                marks[target] = 3

        return handler

    handlers.extend(make(i) for i in range(4))
    for target in chain:
        target.add_event_listener("bar", handlers[0], True)
        target.add_event_listener("bar", handlers[1], False)
    chain[-1].dispatch_event(Event("bar", bubbles=True, cancelable=True))

    target = chain[-1]
    expected = [(t, 0) for t in chain[:-1]] + [(target, 0), (target, 1), (target, 3)]
    expected += [(t, 1) for t in chain[-2::-1]]
    assert seen == expected


# wpt Event-dispatch-reenter.html
def test_wpt_dispatch_from_a_listener(chain):
    log = []
    target = chain[-1]
    table = chain[3]

    def listener(event):
        log.append((event.current_target, event.type))
        if event.current_target is table and event.type == "foo":
            target.dispatch_event(Event("bar", bubbles=True, cancelable=True))

    for item in chain:
        item.add_event_listener("foo", listener, True)
        item.add_event_listener("bar", listener)
    target.dispatch_event(Event("foo", cancelable=True))

    nested = [(t, "bar") for t in reversed(chain)]
    expected = [(t, "foo") for t in chain[:4]] + nested
    expected += [(t, "foo") for t in chain[4:]]
    assert log == expected


# wpt Event-dispatch-target-removed.html and -target-moved.html
@pytest.mark.parametrize("move", [False, True], ids=["removed", "moved"])
def test_wpt_path_is_fixed_when_the_tree_changes(chain, move):
    target, parent = chain[-1], chain[-2]
    row = chain[0].query_selector("#table-row")
    log = []

    def listener(event):
        if target.parent is parent:
            target.remove()
            if move:
                row.append(target)
        log.append((event.current_target, event.event_phase))

    _listen_both(chain, "foo", listener)
    target.dispatch_event(Event("foo", bubbles=True))
    assert [t for t, _ in log] == chain + chain[::-1]
    assert [phase for _, phase in log] == [1] * 6 + [2, 2] + [3] * 6


# wpt Event-dispatch-omitted-capture.html
def test_wpt_capture_omitted(chain):
    log = []
    listener = _record(log)
    for item in chain:
        item.add_event_listener("foo", listener)
    event = Event("foo", bubbles=True)
    chain[-1].dispatch_event(event)
    for item in chain:
        item.remove_event_listener("foo", listener)
    chain[-1].dispatch_event(event)
    assert [t for t, _ in log] == chain[::-1]
    assert [phase for _, phase in log] == [2] + [3] * 6


# wpt Event-dispatch-multiple-stopPropagation.html / -cancelBubble.html
@pytest.mark.parametrize("how", ["stop_propagation", "cancel_bubble"])
def test_wpt_multiple_dispatch_and_stopping(how):
    document = dom.parse("<div id=parent><input id=target type=hidden></div>")
    target = document.query_selector("#target")
    parent = document.query_selector("#parent")
    log = []

    def listener(event):
        log.append(event.current_target)
        if event.current_target is parent:
            if how == "stop_propagation":
                event.stop_propagation()
            else:
                event.cancel_bubble = True

    for item in (target, parent, document):
        item.add_event_listener("foo", listener)
    event = Event("foo", bubbles=True, cancelable=True)
    target.dispatch_event(event)
    assert log == [target, parent]
    log.clear()
    parent.dispatch_event(event)
    assert log == [parent]
    log.clear()
    document.dispatch_event(event)
    assert log == [document]


# wpt Event-stopImmediatePropagation.html
def test_wpt_stop_immediate_propagation():
    target = EventTarget()
    calls = []

    def first(event):
        calls.append(1)
        event.stop_immediate_propagation()
        assert event.cancel_bubble is True

    target.add_event_listener("test", first)
    target.add_event_listener("test", lambda e: calls.append(2))
    target.dispatch_event(Event("test"))
    assert calls == [1]


# wpt Event-cancelBubble.html
def test_wpt_cancel_bubble():
    event = Event("foo")
    assert event.cancel_bubble is False
    for bubbles in (True, False):
        event.cancel_bubble = True
        event.init_event("foo", bubbles)
        assert event.cancel_bubble is False
    event.stop_propagation()
    assert event.cancel_bubble is True
    event.cancel_bubble = False
    assert event.cancel_bubble is True
    other = Event("foo")
    other.stop_immediate_propagation()
    assert other.cancel_bubble is True


def test_wpt_cancel_bubble_unset_after_dispatch_and_stops_propagation(chain):
    event = Event("foo", bubbles=True, cancelable=True)
    chain[-1].dispatch_event(event)
    assert event.cancel_bubble is False

    log = []

    def stop(e):
        e.cancel_bubble = True

    chain[2].add_event_listener("foo", stop, True)
    chain[-1].add_event_listener("foo", lambda e: log.append("target"))
    chain[1].add_event_listener("foo", lambda e: log.append("html bubble"))
    chain[-1].dispatch_event(event)
    assert log == []


# wpt Event-dispatch-detached-click.html
def test_wpt_detached_target():
    element = dom.parse("").create_element("somerandomelement")
    seen = []
    element.add_event_listener(
        "click", lambda e: seen.append((e.target, e.src_element)), True
    )
    element.dispatch_event(Event("click", bubbles=True))
    assert seen == [(element, element)]


# wpt Event-dispatch-throwing.html and EventTarget-dispatchEvent.html
# "Exceptions from event listeners must not be propagated."
def test_wpt_exceptions_are_reported_not_raised(reported):
    target = EventTarget()
    calls = []

    def boom(event):
        calls.append(1)
        raise RuntimeError("boom")

    target.add_event_listener("x", boom)
    target.add_event_listener("x", lambda e: calls.append(2))
    assert target.dispatch_event(Event("x")) is True
    assert calls == [1, 2]
    assert [str(error) for error in reported] == ["boom"]


def test_default_report_logs(caplog):
    target = EventTarget()
    target.add_event_listener("x", lambda e: 1 / 0)
    with caplog.at_level(logging.ERROR, logger="fastenough.dom"):
        target.dispatch_event(Event("x"))
    assert caplog.records[0].exc_info[0] is ZeroDivisionError


def test_base_exception_propagates_and_leaves_the_event_reusable():
    target = EventTarget()

    def interrupt(event):
        raise KeyboardInterrupt

    target.add_event_listener("x", interrupt, passive=True)
    event = Event("x", cancelable=True)
    with pytest.raises(KeyboardInterrupt):
        target.dispatch_event(event)
    target.remove_event_listener("x", interrupt)
    assert event.current_target is None
    assert event.event_phase == Event.NONE
    event.prevent_default()  # The passive flag did not stick.
    assert event.default_prevented
    target.dispatch_event(event)


# wpt EventTarget-dispatchEvent.html
def test_wpt_dispatch_event_argument_must_be_an_event():
    with pytest.raises(TypeError):
        dom.parse("").dispatch_event(None)


@pytest.mark.parametrize(
    "interface", ["Event", "Events", "HTMLEvents", "CustomEvent", "MouseEvent"]
)
def test_wpt_uninitialized_event(interface):
    document = dom.parse("")
    event = document.create_event(interface)
    assert event.type == ""
    with pytest.raises(dom.InvalidStateError):
        document.dispatch_event(event)
    event.init_event("x")
    assert document.dispatch_event(event) is True


def test_create_event_unknown_interface():
    with pytest.raises(dom.NotSupportedError):
        dom.parse("").create_event("TouchEvent")


def test_wpt_dispatch_of_a_dispatching_event():
    document = dom.parse("")
    target = document.create_element("div")
    event = Event("type")

    def listener(e):
        for other in (target, document):
            with pytest.raises(dom.InvalidStateError):
                other.dispatch_event(event)
        event.init_event("other")  # Ignored while dispatching.

    failures = []
    previous = dom.set_exception_reporter(lambda error, cb: failures.append(error))
    try:
        target.add_event_listener("type", listener)
        assert target.dispatch_event(event) is True
    finally:
        dom.set_exception_reporter(previous)
    assert failures == []
    assert event.type == "type"


def test_wpt_listeners_added_on_later_path_items_are_called():
    document = dom.parse("")
    outer = document.create_element("b")
    middle = outer.append(document.create_element("b"))
    inner = middle.append(document.create_element("b"))
    results = []

    def on_outer(event):
        middle.add_event_listener("x", lambda e: results.append("middle"), True)
        results.append("outer")

    outer.add_event_listener("x", on_outer, True)
    inner.dispatch_event(Event("x"))
    assert results == ["outer", "middle"]


def test_wpt_capturing_listeners_before_non_capturing():
    target = EventTarget()
    results = []
    target.add_event_listener("x", lambda e: results.append(1), True)
    target.add_event_listener("x", lambda e: results.append(2))
    target.add_event_listener("x", lambda e: results.append(3), True)
    target.dispatch_event(Event("x"))
    assert results == [1, 3, 2]


# wpt EventTarget-dispatchEvent-returnvalue.html
@pytest.mark.parametrize("cancelable", [True, False])
def test_wpt_return_value_and_prevent_default(cancelable):
    target = EventTarget()
    target.add_event_listener("x", lambda e: e.prevent_default())
    event = Event("x", cancelable=cancelable)
    assert target.dispatch_event(event) is not cancelable
    assert event.default_prevented is cancelable
    assert event.return_value is not cancelable


def test_return_value_setter_only_cancels():
    event = Event("x", cancelable=True)
    event.return_value = True
    assert not event.default_prevented
    event.return_value = False
    event.return_value = True
    assert event.default_prevented


# wpt AddEventListenerOptions-once.any.js
def test_wpt_once():
    target = EventTarget()
    calls = []

    def once(event):
        calls.append("once")

    def normal(event):
        calls.append("normal")

    target.add_event_listener("test", once, once=True)
    target.add_event_listener("test", normal)
    target.dispatch_event(Event("test"))
    target.dispatch_event(Event("test"))
    assert calls == ["once", "normal", "normal"]


def test_wpt_once_nested_dispatch():
    target = EventTarget()
    count = []

    def handler(event):
        count.append(1)
        if len(count) == 1:
            target.dispatch_event(Event("test"))

    target.add_event_listener("test", handler, once=True)
    target.dispatch_event(Event("test"))
    assert len(count) == 1

    def again(event):
        count.append(1)
        if len(count) == 1:
            target.add_event_listener("test", again, once=True)
        if len(count) <= 2:
            target.dispatch_event(Event("test"))

    count.clear()
    target.add_event_listener("test", again, once=True)
    target.dispatch_event(Event("test"))
    assert len(count) == 2


def test_wpt_once_added_and_removed_like_normal_listeners():
    target = EventTarget()
    calls = []

    def handler(event):
        calls.append(1)

    target.add_event_listener("test", handler, once=True)
    target.add_event_listener("test", handler)
    target.dispatch_event(Event("test"))
    target.dispatch_event(Event("test"))
    assert len(calls) == 1
    target.add_event_listener("test", handler, once=True)
    target.remove_event_listener("test", handler)
    target.dispatch_event(Event("test"))
    assert len(calls) == 1


def test_wpt_once_with_stop_immediate_propagation():
    target = EventTarget()
    calls = []
    for _ in range(4):
        target.add_event_listener(
            "test",
            lambda e: (calls.append(1), e.stop_immediate_propagation()),
            once=True,
        )
    for _ in range(4):
        target.dispatch_event(Event("test"))
    assert len(calls) == 4


# wpt AddEventListenerOptions-signal.any.js ("signal: null" has no Python form)
def test_wpt_signal_removes_and_blocks_listeners():
    target = EventTarget()
    controller = dom.AbortController()
    calls = []

    def handler(event):
        calls.append(1)

    target.add_event_listener("test", handler, signal=controller.signal)
    target.dispatch_event(Event("test"))
    target.dispatch_event(Event("test"))
    assert len(calls) == 2
    controller.abort()
    target.dispatch_event(Event("test"))
    target.add_event_listener("test", handler, signal=controller.signal)
    target.dispatch_event(Event("test"))
    assert len(calls) == 2


@pytest.mark.parametrize("options", [{}, {"once": True}, {"capture": True}])
def test_wpt_signal_with_other_options(options):
    target = EventTarget()
    controller = dom.AbortController()
    calls = []
    for type in ("first", "second"):
        target.add_event_listener(
            type, calls.append, signal=controller.signal, **options
        )
    controller.abort()
    target.dispatch_event(Event("first"))
    target.dispatch_event(Event("second"))
    assert calls == []


@pytest.mark.parametrize("once", [False, True])
def test_wpt_signal_does_not_prevent_removal(once):
    target = EventTarget()
    controller = dom.AbortController()
    calls = []
    target.add_event_listener("test", calls.append, once=once, signal=controller.signal)
    target.remove_event_listener("test", calls.append)
    target.dispatch_event(Event("test"))
    controller.abort()
    assert calls == []


def test_wpt_abort_from_a_listener_skips_later_ones():
    target = EventTarget()
    controller = dom.AbortController()
    calls = []

    def later(event):
        calls.append(1)

    def adds_and_aborts(event):
        target.add_event_listener("test", later, signal=controller.signal)
        controller.abort()

    target.add_event_listener("test", adds_and_aborts, signal=controller.signal)
    target.add_event_listener("test", later, signal=controller.signal)
    target.dispatch_event(Event("test"))
    assert calls == []


def test_wpt_abort_from_a_nested_listener():
    target = EventTarget()
    controller = dom.AbortController()
    count = []

    def outer(event):
        def inner(e):
            count.append(1)
            if len(count) > 5:
                controller.abort()
            target.dispatch_event(Event("foo"))

        target.add_event_listener("foo", inner, signal=controller.signal)
        target.dispatch_event(Event("foo"))

    target.add_event_listener("foo", outer, once=True)
    target.dispatch_event(Event("foo"))
    assert len(count) == 6


def test_duplicate_with_signal_does_not_let_it_remove_the_first():
    target = EventTarget()
    controller = dom.AbortController()
    calls = []
    target.add_event_listener("x", calls.append)
    target.add_event_listener("x", calls.append, signal=controller.signal)
    controller.abort()
    target.dispatch_event(Event("x"))
    assert len(calls) == 1


def test_signal_must_be_a_signal():
    with pytest.raises(TypeError):
        EventTarget().add_event_listener("x", print, signal=object())


# wpt AddEventListenerOptions-passive.any.js (the options dictionary probe has
# no Python form)
@pytest.mark.parametrize("passive", [None, False, True, 0, 1])
@pytest.mark.parametrize("how", ["prevent_default", "return_value"])
def test_wpt_passive(passive, how):
    target = EventTarget()
    seen = []

    def handler(event):
        if how == "prevent_default":
            event.prevent_default()
        else:
            event.return_value = False
        seen.append(event.default_prevented)

    target.add_event_listener("test", handler, passive=passive)
    uncanceled = target.dispatch_event(Event("test", bubbles=True, cancelable=True))
    assert seen == [not passive]
    assert uncanceled is bool(passive)


def test_wpt_passive_listeners_do_not_affect_others():
    target = EventTarget()
    target.add_event_listener("test", lambda e: None, passive=True)
    target.add_event_listener("test", lambda e: e.prevent_default())
    assert target.dispatch_event(Event("test", cancelable=True)) is False


@pytest.mark.parametrize(
    ("first", "second", "equal"),
    [
        ({"capture": True}, {"passive": False}, False),
        ({"capture": True}, {"passive": True}, False),
        ({}, {"passive": False}, True),
        ({"passive": True}, {"passive": False}, True),
        ({"capture": True, "passive": False}, {"capture": True}, True),
    ],
)
def test_wpt_option_equivalence(first, second, equal):
    target = EventTarget()
    calls = []
    target.add_event_listener("test", calls.append, **first)
    target.add_event_listener("test", calls.append, **second)
    target.dispatch_event(Event("test"))
    assert len(calls) == (1 if equal else 2)


@pytest.mark.parametrize("type", ["touchstart", "wheel"])
def test_default_passive_for_scrolling_events_at_the_top(type):
    document = dom.parse("<body><p>x</p></body>")
    targets = [document, document.document_element, document.body]
    for target in [*targets, document.query_selector("p"), EventTarget()]:
        target.add_event_listener(type, lambda e: e.prevent_default())
        event = Event(type, cancelable=True)
        assert target.dispatch_event(event) is (target in targets)
        target._event_state = None


class _Handler:
    def __init__(self):
        self.seen = []

    def handle_event(self, event):
        self.seen.append(event.type)


def test_handle_event_objects_and_bound_methods():
    target = EventTarget()
    handler = _Handler()
    target.add_event_listener("x", handler)
    target.add_event_listener("x", handler)
    target.add_event_listener("x", handler.seen.append)
    target.add_event_listener("x", handler.seen.append)
    target.dispatch_event(Event("x"))
    assert len(handler.seen) == 2
    target.remove_event_listener("x", handler)
    target.remove_event_listener("x", handler.seen.append)
    target.dispatch_event(Event("x"))
    assert len(handler.seen) == 2


def test_none_callback_and_unknown_removal_do_nothing():
    target = EventTarget()
    target.remove_event_listener("x", print)
    target.add_event_listener("x", None)
    target.add_event_listener("x", print)
    target.remove_event_listener("x", print, True)
    assert list(target._event_state.listeners) == ["x"]


def test_composed_path_during_dispatch(chain):
    seen = []
    chain[0].add_event_listener("x", lambda e: seen.append(e.composed_path()), True)
    event = Event("x")
    chain[-1].dispatch_event(event)
    assert seen == [chain[::-1]]
    assert event.composed_path() == []
    assert event.target is chain[-1]


def test_template_contents_path_ends_at_the_fragment():
    document = dom.parse("<template><p>x</p></template>")
    template = document.query_selector("template")
    paragraph = template.content.children[0]
    seen = []
    paragraph.add_event_listener("x", lambda e: seen.extend(e.composed_path()))
    paragraph.dispatch_event(Event("x"))
    assert seen == [paragraph, template.content]


def test_dispatch_is_untrusted_and_fire_event_trusted():
    target = EventTarget()
    seen = []
    target.add_event_listener("x", lambda e: seen.append(e.is_trusted))
    assert dom.fire_event(target, "x") is True
    event = Event("x")
    target.dispatch_event(event)
    assert seen == [True, False]


def test_legacy_animation_names_for_trusted_events_only():
    target = EventTarget()
    seen = []
    target.add_event_listener("webkitAnimationEnd", lambda e: seen.append(e.type))
    target.dispatch_event(Event("animationend"))
    event = Event("animationend")
    event._trusted = True
    dom.fire_event(target, "animationend")
    assert seen == ["webkitAnimationEnd"]


# Activation behavior, with a checkbox as the hook's test.
class _Checkbox:
    """HTML's checkbox activation behaviour, on the ``checked`` attribute."""

    def __init__(self, log=None):
        self.log = [] if log is None else log
        self._previous = {}

    def pre_activate(self, element):
        self._previous[element] = element.has_attribute("checked")
        _set_checked(element, not self._previous[element])

    def cancel(self, element):
        _set_checked(element, self._previous.pop(element))

    def activate(self, element, event):
        self.log.append(element)


def _set_checked(element, checked):
    if checked:
        element.set_attribute("checked", "")
    else:
        element.remove_attribute("checked")


def _checkbox():
    element = dom.parse("").create_element("input")
    element.set_attribute("type", "checkbox")
    element.activation_behavior = _Checkbox()
    return element


# wpt Event-dispatch-click.html "basic with click()", "pre-activation" tests
def test_wpt_checkbox_is_toggled_before_listeners_run():
    box = _checkbox()
    seen = []
    box.add_event_listener(
        "click", lambda e: seen.append(box.has_attribute("checked")), True
    )
    assert box.dispatch_event(dom.MouseEvent("click")) is True
    assert seen == [True]
    assert box.has_attribute("checked")
    assert box.activation_behavior.log == [box]


def test_wpt_canceled_click_restores_the_checkbox():
    box = _checkbox()
    box.add_event_listener("click", lambda e: e.prevent_default())
    assert box.dispatch_event(dom.MouseEvent("click", cancelable=True)) is False
    assert not box.has_attribute("checked")
    assert box.activation_behavior.log == []


@pytest.mark.parametrize("event", [Event("click"), dom.MouseEvent("mousedown")])
def test_only_mouse_clicks_activate(event):
    box = _checkbox()
    box.dispatch_event(event)
    assert not box.has_attribute("checked")


# wpt Event-dispatch-single-activation-behavior.html
def test_wpt_only_the_nearest_activation_behavior_runs():
    log = []
    document = dom.parse("<a><div><span></span></div></a>")
    link = document.query_selector("a")
    span = document.query_selector("span")
    div = document.query_selector("div")
    link.activation_behavior = _Checkbox(log)
    div.activation_behavior = _Checkbox(log)
    span.dispatch_event(dom.MouseEvent("click", bubbles=True))
    assert log == [div]
    log.clear()
    span.dispatch_event(dom.MouseEvent("click"))  # No bubbling: target only.
    assert log == []


def test_activation_provider_reaches_detached_elements():
    element = dom.parse("").create_element("input")
    behavior = _Checkbox()
    previous = dom.set_activation_behavior_provider(
        lambda target: behavior if target is element else None
    )
    try:
        element.dispatch_event(dom.MouseEvent("click"))
    finally:
        dom.set_activation_behavior_provider(previous)
    assert behavior.log == [element]
