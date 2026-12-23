"""Events and event targets (DOM Standard §2).

Shadow trees do not exist yet, so retargeting is the identity function: an
event's ``target`` is the same for every item of its path, and
``composed_path()`` is the whole path.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from types import BuiltinMethodType, MethodType, ModuleType
from typing import Any, Protocol, runtime_checkable

from ._agent import agent, report_exception
from .errors import InvalidStateError

_ORIGIN = time.perf_counter()

_PASSIVE_BY_DEFAULT = frozenset({"touchstart", "touchmove", "wheel", "mousewheel"})
_LEGACY_TYPES = {
    "animationend": "webkitAnimationEnd",
    "animationiteration": "webkitAnimationIteration",
    "animationstart": "webkitAnimationStart",
    "transitionend": "webkitTransitionEnd",
}


@runtime_checkable
class EventListener(Protocol):
    """A listener object with ``handle_event``; a callable also works."""

    def handle_event(self, event: Event) -> object: ...


class ActivationBehavior(Protocol):
    """The activation behavior of an element (``a``, checkbox, ...).

    ``activate(target, event)`` runs after a click that was not canceled. Two
    optional methods are used if present: ``pre_activate(target)`` before
    dispatch (legacy-pre-activation behavior) and ``cancel(target)`` when the
    click was canceled (legacy-canceled-activation behavior).
    """

    def activate(self, target: EventTarget, event: Event) -> None: ...


class Event:
    """A DOM event. ``init`` arguments are those of ``EventInit``."""

    NONE = 0
    CAPTURING_PHASE = 1
    AT_TARGET = 2
    BUBBLING_PHASE = 3

    # Whether a "click" of this class runs activation behavior (MouseEvent).
    _activates = False

    __slots__ = (
        "_bubbles",
        "_cancelable",
        "_canceled",
        "_composed",
        "_current_target",
        "_dispatching",
        "_in_passive_listener",
        "_initialized",
        "_path",
        "_phase",
        "_stop",
        "_stop_immediate",
        "_target",
        "_time_stamp",
        "_trusted",
        "_type",
    )

    def __init__(
        self,
        type: str,
        *,
        bubbles: bool = False,
        cancelable: bool = False,
        composed: bool = False,
    ) -> None:
        self._composed = bool(composed)
        self._time_stamp = (time.perf_counter() - _ORIGIN) * 1000
        self._dispatching = False
        self._in_passive_listener = False
        self._current_target: EventTarget | None = None
        self._phase = 0
        self._path: list[EventTarget] = []
        self._initialize(type, bubbles, cancelable)

    def _initialize(self, type: str, bubbles: bool, cancelable: bool) -> None:
        self._initialized = True
        self._stop = self._stop_immediate = self._canceled = False
        self._trusted = False
        self._target: EventTarget | None = None
        self._type = str(type)
        self._bubbles = bool(bubbles)
        self._cancelable = bool(cancelable)

    def __repr__(self) -> str:
        return f"<{type(self).__name__} {self._type!r}>"

    def init_event(
        self, type: str, bubbles: bool = False, cancelable: bool = False
    ) -> None:
        """Reinitialize the event (legacy). Does nothing while dispatching."""
        if not self._dispatching:
            self._initialize(type, bubbles, cancelable)

    @property
    def type(self) -> str:
        return self._type

    @property
    def bubbles(self) -> bool:
        return self._bubbles

    @property
    def cancelable(self) -> bool:
        return self._cancelable

    @property
    def composed(self) -> bool:
        return self._composed

    @property
    def time_stamp(self) -> float:
        """Milliseconds since this module was loaded."""
        return self._time_stamp

    @property
    def event_phase(self) -> int:
        return self._phase

    @property
    def target(self) -> EventTarget | None:
        return self._target

    @property
    def src_element(self) -> EventTarget | None:
        """Legacy alias of ``target``."""
        return self._target

    @property
    def current_target(self) -> EventTarget | None:
        return self._current_target

    @property
    def default_prevented(self) -> bool:
        return self._canceled

    @property
    def is_trusted(self) -> bool:
        return self._trusted

    @property
    def return_value(self) -> bool:
        return not self._canceled

    @return_value.setter
    def return_value(self, value: bool) -> None:
        if not value:
            self.prevent_default()

    @property
    def cancel_bubble(self) -> bool:
        return self._stop

    @cancel_bubble.setter
    def cancel_bubble(self, value: bool) -> None:
        if value:
            self._stop = True

    def composed_path(self) -> list[EventTarget]:
        """The targets the event visits, or ``[]`` outside dispatch."""
        return list(self._path)

    def stop_propagation(self) -> None:
        self._stop = True

    def stop_immediate_propagation(self) -> None:
        self._stop = self._stop_immediate = True

    def prevent_default(self) -> None:
        """Cancel, if ``cancelable`` and not in a passive listener."""
        if self._cancelable and not self._in_passive_listener:
            self._canceled = True


class CustomEvent(Event):
    """An event carrying ``detail``."""

    __slots__ = ("_detail",)

    def __init__(
        self,
        type: str,
        *,
        bubbles: bool = False,
        cancelable: bool = False,
        composed: bool = False,
        detail: object = None,
    ) -> None:
        super().__init__(
            type, bubbles=bubbles, cancelable=cancelable, composed=composed
        )
        self._detail = detail

    @property
    def detail(self) -> object:
        return self._detail

    def init_custom_event(
        self,
        type: str,
        bubbles: bool = False,
        cancelable: bool = False,
        detail: object = None,
    ) -> None:
        """Reinitialize the event (legacy). Does nothing while dispatching."""
        if not self._dispatching:
            self._initialize(type, bubbles, cancelable)
            self._detail = detail


class MouseEvent(Event):
    """The base of mouse events: a ``click`` of one runs activation behavior.

    It has no coordinates or buttons yet; ``ui`` subclasses it.
    """

    _activates = True
    __slots__ = ()


class _Listener:
    __slots__ = (
        "callback",
        "capture",
        "key",
        "once",
        "passive",
        "removed",
        "signal",
        "type",
    )


class _State:
    """What an EventTarget allocates on its first listener or behavior."""

    __slots__ = ("activation", "listeners")

    def __init__(self) -> None:
        self.activation: ActivationBehavior | None = None
        # type -> {key: listener}, in the order added.
        self.listeners: dict[str, dict[tuple[object, ...], _Listener]] = {}


def _listener_key(callback: object, capture: bool) -> tuple[object, ...]:
    """Identify a callback: ``obj.method`` is a new object at each access."""
    if isinstance(callback, MethodType):
        return (id(callback.__self__), id(callback.__func__), capture)
    if isinstance(callback, BuiltinMethodType) and not isinstance(
        callback.__self__, ModuleType
    ):
        return (id(callback.__self__), callback.__name__, capture)
    return (id(callback), capture)


class EventTarget:
    """Something events can be dispatched to.

    Nothing is allocated until the first listener is added, so tree nodes
    cost nothing until then.
    """

    __slots__ = ("_event_state",)

    def _get_the_parent(self, event: Event) -> EventTarget | None:
        return None

    def _is_default_passive_target(self) -> bool:
        return False

    def _state(self) -> _State:
        state = getattr(self, "_event_state", None)
        if state is None:
            state = self._event_state = _State()
        return state

    @property
    def activation_behavior(self) -> ActivationBehavior | None:
        """This target's own activation behavior, or ``None``."""
        state = getattr(self, "_event_state", None)
        return None if state is None else state.activation

    @activation_behavior.setter
    def activation_behavior(self, behavior: ActivationBehavior | None) -> None:
        self._state().activation = behavior

    def add_event_listener(
        self,
        type: str,
        callback: Callable[[Event], object] | EventListener | None,
        capture: bool = False,
        *,
        once: bool = False,
        passive: bool | None = None,
        signal: Any = None,
    ) -> None:
        """Listen for ``type`` events.

        ``capture`` is the boolean form of the DOM's options argument. A
        listener equal in type, callback and capture to an existing one is
        ignored, as is one whose ``signal`` is already aborted.
        """
        if signal is not None:
            if not hasattr(signal, "_add_algorithm"):
                raise TypeError("signal must be an AbortSignal")
            if signal.aborted:
                return
        if callback is None:
            return
        type = str(type)
        capture = bool(capture)
        if passive is None:
            passive = type in _PASSIVE_BY_DEFAULT and self._is_default_passive_target()
        key = _listener_key(callback, capture)
        listeners = self._state().listeners.setdefault(type, {})
        if key in listeners:
            return
        listener = _Listener()
        listener.type = type
        listener.callback = callback
        listener.capture = capture
        listener.once = bool(once)
        listener.passive = bool(passive)
        listener.signal = signal
        listener.removed = False
        listener.key = key
        listeners[key] = listener
        if signal is not None:
            signal._add_algorithm(listener, lambda: self._remove_listener(listener))

    def remove_event_listener(
        self,
        type: str,
        callback: Callable[[Event], object] | EventListener | None,
        capture: bool = False,
    ) -> None:
        """Remove the listener with this type, callback and capture, if any."""
        state = getattr(self, "_event_state", None)
        if state is None or callback is None:
            return
        listeners = state.listeners.get(str(type))
        if listeners:
            listener = listeners.get(_listener_key(callback, bool(capture)))
            if listener is not None:
                self._remove_listener(listener)

    def _remove_listener(self, listener: _Listener) -> None:
        state = self._state()
        listeners = state.listeners.get(listener.type)
        if listeners is None or listeners.get(listener.key) is not listener:
            return
        del listeners[listener.key]
        if not listeners:
            del state.listeners[listener.type]
        listener.removed = True
        if listener.signal is not None:
            listener.signal._remove_algorithm(listener)

    def dispatch_event(self, event: Event) -> bool:
        """Dispatch ``event`` here; return ``False`` if it was canceled.

        Raises ``InvalidStateError`` while the event is already being
        dispatched or before it is initialized. Listener exceptions are
        reported, not raised.
        """
        if not isinstance(event, Event):
            raise TypeError("expected an Event")
        if event._dispatching or not event._initialized:
            raise InvalidStateError("the event is being dispatched or uninitialized")
        event._trusted = False
        return _dispatch(self, event)


def fire_event(
    target: EventTarget,
    type: str,
    event_class: type[Event] = Event,
    **init: Any,
) -> bool:
    """The DOM's "fire an event": dispatch a new, trusted event.

    Hosts such as ``ui`` use this for events that come from the user or the
    platform. ``init`` is passed to ``event_class``. Returns ``False`` if the
    event was canceled.
    """
    event = event_class(type, **init)
    event._trusted = True
    return _dispatch(target, event)


def _behavior_of(target: EventTarget) -> ActivationBehavior | None:
    state = getattr(target, "_event_state", None)
    if state is not None and state.activation is not None:
        return state.activation
    provider = agent.activation_provider
    return None if provider is None else provider(target)


def _dispatch(target: EventTarget, event: Event) -> bool:
    """DOM §2.9 "dispatch", without shadow trees. No recursion per node."""
    event._dispatching = True
    activation_target = None
    behavior = None
    try:
        event._target = target
        path = [target]
        parent = target._get_the_parent(event)
        while parent is not None:
            path.append(parent)
            parent = parent._get_the_parent(event)
        event._path = path
        if event._activates and event._type == "click":
            for item in path if event._bubbles else path[:1]:
                behavior = _behavior_of(item)
                if behavior is not None:
                    activation_target = item
                    pre_activate = getattr(behavior, "pre_activate", None)
                    if pre_activate is not None:
                        pre_activate(item)
                    break

        for index in range(len(path) - 1, -1, -1):
            event._phase = 2 if index == 0 else 1
            _invoke(path[index], event, True)
        for index, item in enumerate(path):
            if index == 0:
                event._phase = 2
            elif not event._bubbles:
                break
            else:
                event._phase = 3
            _invoke(item, event, False)
    finally:
        event._phase = 0
        event._current_target = None
        event._path = []
        event._dispatching = event._stop = event._stop_immediate = False

    if activation_target is not None:
        if not event._canceled:
            behavior.activate(activation_target, event)
        else:
            cancel = getattr(behavior, "cancel", None)
            if cancel is not None:
                cancel(activation_target)
    return not event._canceled


def _invoke(target: EventTarget, event: Event, capturing: bool) -> None:
    if event._stop:
        return
    event._current_target = target
    try:
        state = target._event_state
    except AttributeError:
        # Reading None later is much cheaper than reading an unset slot.
        state = target._event_state = None
    if state is None:
        return
    listeners = state.listeners.get(event._type)
    if listeners:
        _inner_invoke(target, event, list(listeners.values()), capturing)
        return
    # Only a trusted event with no listener of its own tries the legacy name.
    legacy = _LEGACY_TYPES.get(event._type) if event._trusted else None
    if legacy is not None and state.listeners.get(legacy):
        original = event._type
        event._type = legacy
        try:
            _inner_invoke(
                target, event, list(state.listeners[legacy].values()), capturing
            )
        finally:
            event._type = original


def _inner_invoke(
    target: EventTarget,
    event: Event,
    listeners: list[_Listener],
    capturing: bool,
) -> None:
    for listener in listeners:
        if listener.removed or listener.capture is not capturing:
            continue
        if listener.once:
            target._remove_listener(listener)
        callback = listener.callback
        if listener.passive:
            event._in_passive_listener = True
        try:
            if callable(callback):
                callback(event)
            else:
                callback.handle_event(event)
        except Exception as error:  # noqa: BLE001
            report_exception(error, callback)
        finally:
            event._in_passive_listener = False
        if event._stop_immediate:
            return
