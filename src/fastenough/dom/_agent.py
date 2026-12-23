"""Per-thread state of the DOM Standard's "agent" (ADR 0031).

One agent per thread: the mutation observers waiting for delivery, the host's
microtask hook, the exception reporter and the activation behavior provider.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from typing import Any

_LOGGER = logging.getLogger("fastenough.dom")

ExceptionReporter = Callable[[Exception, object], None]
MicrotaskHook = Callable[[Callable[[], None]], None]


class _Agent(threading.local):
    def __init__(self) -> None:
        # An ordered set of observers with records or transient registrations.
        self.pending: dict[Any, None] = {}
        self.microtask_queued = False
        self.notifying = False
        self.microtask_hook: MicrotaskHook | None = None
        self.exception_reporter: ExceptionReporter | None = None
        self.activation_provider: Callable[[Any], Any] | None = None


agent = _Agent()


def report_exception(exception: Exception, context: object) -> None:
    """The DOM's "report an exception" for a listener or observer callback."""
    reporter = agent.exception_reporter
    if reporter is None:
        _LOGGER.error("Exception in DOM callback %r", context, exc_info=exception)
    else:
        reporter(exception, context)


def set_exception_reporter(
    reporter: ExceptionReporter | None,
) -> ExceptionReporter | None:
    """Set this thread's reporter of listener and observer exceptions.

    ``reporter(exception, callback)`` replaces the default, which logs to the
    ``fastenough.dom`` logger. ``None`` restores the default. Returns the
    previous reporter.
    """
    previous = agent.exception_reporter
    agent.exception_reporter = reporter
    return previous


def set_activation_behavior_provider(
    provider: Callable[[Any], Any] | None,
) -> Callable[[Any], Any] | None:
    """Set this thread's lookup of activation behaviors.

    ``provider(target)`` returns an ``ActivationBehavior`` or ``None`` for an
    ``EventTarget`` whose ``activation_behavior`` is unset. Returns the
    previous provider.
    """
    previous = agent.activation_provider
    agent.activation_provider = provider
    return previous
