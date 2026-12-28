"""The promise abstract operations (``sec-promise-abstract-operations``,
``sec-promise-jobs``).

These signatures are a contract of JS round 3: async functions and await
(wave 2) and module evaluation (the js-modules step) call them. Keep the
names and parameters; add to the module freely.

Generator functions are driver calls (``value = yield op(...)``); plain
functions never run JS. Jobs and hooks go through the running agent
(``Agent.enqueue_job``, ``make_job_callback``, ``call_job_callback``,
``track_promise_rejection``), so all but :func:`is_promise` and
:func:`new_intrinsic_promise_capability` need a run.
"""

from __future__ import annotations

from collections.abc import Generator
from dataclasses import dataclass
from typing import Any

from fastenough.js.api.values import Undefined

from . import comparison, operations
from .completion import JSThrow
from .errors import make_error, throw_type_error
from .functions import arg, create_builtin_function, get_function_realm
from .objects import JSObject
from .surrounding import current_agent, current_realm

__all__ = [
    "PromiseCapability",
    "PromiseObject",
    "PromiseReaction",
    "create_resolving_functions",
    "fulfill_promise",
    "is_promise",
    "new_intrinsic_promise_capability",
    "new_promise_capability",
    "perform_promise_then",
    "promise_resolve",
    "reject_promise",
]

PENDING = "pending"
FULFILLED = "fulfilled"
REJECTED = "rejected"


@dataclass(slots=True)
class PromiseCapability:
    """A PromiseCapability Record (``sec-promisecapability-records``)."""

    promise: Any
    resolve: Any
    reject: Any


class PromiseReaction:
    """A PromiseReaction Record (``sec-promisereaction-records``).

    ``handler`` is the JobCallback Record as ``(callback, host_defined)``, or
    ``None`` for the spec's *empty*.
    """

    __slots__ = ("capability", "fulfill", "handler")

    def __init__(
        self,
        capability: PromiseCapability | None,
        fulfill: bool,
        handler: tuple[Any, Any] | None,
    ) -> None:
        self.capability = capability
        self.fulfill = fulfill
        self.handler = handler


class PromiseObject(JSObject):
    """A promise instance (``sec-properties-of-promise-instances``), pending
    when made. The reaction lists are ``None`` once it has settled.
    """

    __slots__ = ("fulfill_reactions", "handled", "reject_reactions", "result", "state")

    def __init__(self, prototype: Any) -> None:
        super().__init__(prototype)
        self.state = PENDING
        self.result: Any = Undefined
        self.fulfill_reactions: list[PromiseReaction] | None = []
        self.reject_reactions: list[PromiseReaction] | None = []
        self.handled = False


def is_promise(value: Any) -> bool:
    """``IsPromise`` (``sec-ispromise``). Plain: runs no JS."""
    return isinstance(value, PromiseObject)


# Settling


def _settle(promise: PromiseObject, state: str, value: Any) -> None:
    reactions = (
        promise.fulfill_reactions if state == FULFILLED else promise.reject_reactions
    )
    # Charged before anything changes: a script sets the length of the list.
    current_agent().charge(len(reactions))
    promise.result = value
    promise.fulfill_reactions = promise.reject_reactions = None
    promise.state = state
    if state == REJECTED and not promise.handled:
        current_agent().track_promise_rejection(promise, "reject")
    for reaction in reactions:
        _enqueue_reaction_job(reaction, value)


def fulfill_promise(promise: PromiseObject, value: Any) -> None:
    """``FulfillPromise`` (``sec-fulfillpromise``); ``promise`` is pending."""
    _settle(promise, FULFILLED, value)


def reject_promise(promise: PromiseObject, reason: Any) -> None:
    """``RejectPromise`` (``sec-rejectpromise``), with
    ``TriggerPromiseReactions``; ``promise`` is pending.
    """
    _settle(promise, REJECTED, reason)


# Jobs


def _handler_realm(callback: Any) -> Any:
    try:
        return get_function_realm(callback)
    except JSThrow:  # a revoked proxy
        return current_realm()


def _enqueue_reaction_job(reaction: PromiseReaction, argument: Any) -> None:
    """``NewPromiseReactionJob`` (``sec-newpromisereactionjob``) and
    ``HostEnqueuePromiseJob``. The job's realm is the handler's, or the
    current one when there is none (the spec's *null*: no script can tell).
    """
    handler = reaction.handler
    realm = current_realm() if handler is None else _handler_realm(handler[0])
    current_agent().enqueue_job(lambda: _reaction_job(reaction, argument), realm)


def _reaction_job(
    reaction: PromiseReaction, argument: Any
) -> Generator[Any, Any, None]:
    handler = reaction.handler
    if handler is None:
        result, abrupt = argument, not reaction.fulfill
    else:
        callback, host_defined = handler
        try:
            result = yield current_agent().call_job_callback(
                host_defined, callback, Undefined, [argument]
            )
            abrupt = False
        except JSThrow as thrown:
            result, abrupt = thrown.value, True
    capability = reaction.capability
    if capability is None:
        # Only the engine's own reactions have none, and they never throw; an
        # error would be reported rather than lost.
        if abrupt:
            raise JSThrow(result)
        return
    function = capability.reject if abrupt else capability.resolve
    yield operations.call(function, Undefined, [result])


def _enqueue_resolve_thenable_job(
    promise: PromiseObject, thenable: Any, then: Any
) -> None:
    """``NewPromiseResolveThenableJob`` (``sec-newpromiseresolvethenablejob``)."""
    agent = current_agent()
    host_defined = agent.make_job_callback(then)

    def job() -> Generator[Any, Any, None]:
        resolve, reject = create_resolving_functions(promise)
        thrown = None
        try:
            yield agent.call_job_callback(
                host_defined, then, thenable, [resolve, reject]
            )
        except JSThrow as error:
            thrown = error
        if thrown is not None:
            yield operations.call(reject, Undefined, [thrown.value])

    agent.enqueue_job(job, _handler_realm(then))


# Resolving functions


def _resolve_object(
    promise: PromiseObject, resolution: JSObject
) -> Generator[Any, Any, Any]:
    """The part of a resolve function that reads ``resolution.then``."""
    failed = None
    try:
        then = yield operations.get(resolution, "then")
    except JSThrow as error:
        failed = error
    if failed is not None:
        reject_promise(promise, failed.value)
    elif not comparison.is_callable(then):
        fulfill_promise(promise, resolution)
    else:
        _enqueue_resolve_thenable_job(promise, resolution, then)
    return Undefined


def _resolving_functions(promise: PromiseObject, realm: Any) -> tuple[Any, Any]:
    pending = [promise]  # emptied by the first of the two to be called

    def resolve(this: Any, args: list[Any], new_target: Any) -> Any:
        if not pending:
            return Undefined
        target = pending.pop()
        resolution = arg(args, 0)
        if resolution is target:
            reject_promise(
                target,
                make_error("TypeError", "Chaining cycle detected for promise"),
            )
            return Undefined
        if not isinstance(resolution, JSObject):
            fulfill_promise(target, resolution)
            return Undefined
        return _resolve_object(target, resolution)  # may run JS

    def reject(this: Any, args: list[Any], new_target: Any) -> Any:
        if pending:
            reject_promise(pending.pop(), arg(args, 0))
        return Undefined

    return (
        create_builtin_function(resolve, 1, "", realm=realm),
        create_builtin_function(reject, 1, "", realm=realm),
    )


def create_resolving_functions(promise: Any) -> tuple[Any, Any]:
    """``CreateResolvingFunctions`` (``sec-createresolvingfunctions``):
    the ``(resolve, reject)`` built-in functions of ``promise``. Plain.
    """
    return _resolving_functions(promise, current_realm())


# Capabilities


def new_intrinsic_promise_capability(realm: Any) -> PromiseCapability:
    """A pending ``%Promise%`` of ``realm`` and its resolving functions,
    without running JS and without needing a run. A shortcut no script can
    tell from ``NewPromiseCapability(%Promise%)``: ``%Promise.prototype%`` is
    what the constructor would read, and the executor is never seen.
    """
    promise = PromiseObject(realm.intrinsics["%Promise.prototype%"])
    return PromiseCapability(promise, *_resolving_functions(promise, realm))


def new_promise_capability(c: Any) -> Generator[Any, Any, PromiseCapability]:
    """``NewPromiseCapability(C)`` (``sec-newpromisecapability``).

    Calls ``C`` as a constructor, so it may run JS. With ``C`` the current
    realm's ``%Promise%`` no script can tell a shortcut from the spec's steps.
    """
    realm = current_realm()
    if c is realm.intrinsics["%Promise%"]:
        return new_intrinsic_promise_capability(realm)
    if not comparison.is_constructor(c):
        raise throw_type_error("Promise resolve or reject function is not callable")
    functions: list[Any] = [Undefined, Undefined]

    def executor(this: Any, args: list[Any], new_target: Any) -> Any:
        if functions[0] is not Undefined or functions[1] is not Undefined:
            raise throw_type_error("Promise executor has already been invoked")
        functions[:] = arg(args, 0), arg(args, 1)
        return Undefined

    promise = yield operations.construct(
        c, [create_builtin_function(executor, 2, "", realm=realm)]
    )
    resolve, reject = functions
    if not (comparison.is_callable(resolve) and comparison.is_callable(reject)):
        raise throw_type_error("Promise resolve or reject function is not callable")
    return PromiseCapability(promise, resolve, reject)


def promise_resolve(c: Any, x: Any) -> Generator[Any, Any, Any]:
    """``PromiseResolve(C, x)`` (``sec-promise-resolve``): may run JS (it
    reads ``x.constructor``).
    """
    if isinstance(x, PromiseObject) and (yield operations.get(x, "constructor")) is c:
        return x
    capability = yield new_promise_capability(c)
    yield operations.call(capability.resolve, Undefined, [x])
    return capability.promise


def perform_promise_then(
    promise: Any,
    on_fulfilled: Any,
    on_rejected: Any,
    result_capability: PromiseCapability | None = None,
) -> Any:
    """``PerformPromiseThen`` (``sec-performpromisethen``). Plain: it only
    records reactions or queues jobs. ``on_fulfilled``/``on_rejected`` are JS
    values (a non-callable means the default handler); ``result_capability``
    ``None`` is the spec's ``undefined``. Returns the capability's promise, or
    ``Undefined`` without one.
    """
    agent = current_agent()
    fulfill, reject = (
        (handler, agent.make_job_callback(handler))
        if comparison.is_callable(handler)
        else None
        for handler in (on_fulfilled, on_rejected)
    )
    fulfill_reaction = PromiseReaction(result_capability, True, fulfill)
    reject_reaction = PromiseReaction(result_capability, False, reject)
    if promise.state == PENDING:
        promise.fulfill_reactions.append(fulfill_reaction)
        promise.reject_reactions.append(reject_reaction)
    elif promise.state == FULFILLED:
        _enqueue_reaction_job(fulfill_reaction, promise.result)
    else:
        if not promise.handled:
            agent.track_promise_rejection(promise, "handle")
        _enqueue_reaction_job(reject_reaction, promise.result)
    promise.handled = True
    return Undefined if result_capability is None else result_capability.promise
