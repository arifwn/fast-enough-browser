"""``Promise`` (``sec-promise-objects``).

The abstract operations other code calls are in
:mod:`fastenough.js.python.runtime.promises`.
"""

from __future__ import annotations

from typing import Any

from fastenough.js.api.values import Undefined
from fastenough.js.python.runtime import comparison, operations, promises
from fastenough.js.python.runtime.completion import JSThrow
from fastenough.js.python.runtime.descriptors import PropertyDescriptor
from fastenough.js.python.runtime.errors import make_error, throw_type_error
from fastenough.js.python.runtime.functions import arg, create_builtin_function
from fastenough.js.python.runtime.objects import JSObject
from fastenough.js.python.runtime.surrounding import current_realm
from fastenough.js.python.runtime.symbols import SPECIES, TO_STRING_TAG

from ._install import constructor, getter, method


def _intrinsic_promise() -> Any:
    return current_realm().intrinsics["%Promise%"]


def promise_constructor(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-promise-executor``."""
    if new_target is Undefined:
        raise throw_type_error("Promise constructor cannot be invoked without 'new'")
    executor = arg(args, 0)
    if not comparison.is_callable(executor):
        raise throw_type_error("Promise resolver is not a function")
    promise = yield operations.ordinary_create_from_constructor(
        new_target, "%Promise.prototype%", promises.PromiseObject
    )
    resolve, reject = promises.create_resolving_functions(promise)
    failed = None
    try:
        yield operations.call(executor, Undefined, [resolve, reject])
    except JSThrow as thrown:
        failed = thrown
    if failed is not None:
        yield operations.call(reject, Undefined, [failed.value])
    return promise


def promise_then(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-promise.prototype.then``."""
    if not promises.is_promise(this):
        raise throw_type_error("Method Promise.prototype.then called on non-promise")
    c = yield operations.species_constructor(this, _intrinsic_promise())
    capability = yield promises.new_promise_capability(c)
    return promises.perform_promise_then(this, arg(args, 0), arg(args, 1), capability)


def promise_resolve(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-promise.resolve``."""
    if not isinstance(this, JSObject):
        raise throw_type_error("Promise.resolve called on non-object")
    return (yield promises.promise_resolve(this, arg(args, 0)))


def promise_reject(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-promise.reject``."""
    capability = yield promises.new_promise_capability(this)
    yield operations.call(capability.reject, Undefined, [arg(args, 0)])
    return capability.promise


def promise_catch(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-promise.prototype.catch``."""
    return (yield operations.invoke(this, "then", [Undefined, arg(args, 0)]))


def _anonymous(behaviour: Any, length: int) -> Any:
    return create_builtin_function(behaviour, length, "", realm=current_realm())


def _finally_reaction(c: Any, on_finally: Any, throws: bool) -> Any:
    """``thenFinally`` (``throws`` false) or ``catchFinally``: call
    ``onFinally``, wait for what it returns, then give the value or throw the
    reason on.
    """

    def reaction(this: Any, args: list[Any], new_target: Any) -> Any:
        outcome = arg(args, 0)

        def settle(this: Any, args: list[Any], new_target: Any) -> Any:
            if throws:
                raise JSThrow(outcome)
            return outcome

        result = yield operations.call(on_finally, Undefined)
        promise = yield promises.promise_resolve(c, result)
        return (yield operations.invoke(promise, "then", [_anonymous(settle, 0)]))

    return _anonymous(reaction, 1)


def promise_finally(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-promise.prototype.finally``."""
    if not isinstance(this, JSObject):
        raise throw_type_error("Promise.prototype.finally called on non-object")
    c = yield operations.species_constructor(this, _intrinsic_promise())
    on_finally = arg(args, 0)
    if comparison.is_callable(on_finally):
        fulfilled = _finally_reaction(c, on_finally, False)
        rejected = _finally_reaction(c, on_finally, True)
    else:
        fulfilled = rejected = on_finally
    return (yield operations.invoke(this, "then", [fulfilled, rejected]))


def promise_try(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-promise.try``, as the current specification and test262 have it:
    a promise that the callback returns is not wrapped.
    """
    if not isinstance(this, JSObject):
        raise throw_type_error("Promise.try called on non-object")
    failed = None
    try:
        status = yield operations.call(arg(args, 0), Undefined, args[1:])
    except JSThrow as thrown:
        failed = thrown
    if failed is None:
        return (yield promises.promise_resolve(this, status))
    capability = yield promises.new_promise_capability(this)
    yield operations.call(capability.reject, Undefined, [failed.value])
    return capability.promise


def promise_with_resolvers(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-promise.withResolvers``."""
    capability = yield promises.new_promise_capability(this)
    result = JSObject(current_realm().intrinsics["%Object.prototype%"])
    for name in ("promise", "resolve", "reject"):
        yield operations.create_data_property_or_throw(
            result, name, getattr(capability, name)
        )
    return result


# The combinators. Each ``_perform_*`` walks the iterator of an argument, and
# ``_combinator`` adds what they share: the capability, ``GetPromiseResolve``,
# ``IteratorClose`` and ``IfAbruptRejectPromise``. The ``[[AlreadyCalled]]``
# of an element function and ``remainingElementsCount`` are Python values in
# closures: no script can tell.


def _combinator(perform: Any) -> Any:
    def behaviour(this: Any, args: list[Any], new_target: Any) -> Any:
        capability = yield promises.new_promise_capability(this)
        failed = record = None
        try:
            resolve = yield operations.get(this, "resolve")
            if not comparison.is_callable(resolve):
                raise throw_type_error("Promise resolve function is not callable")
            record = yield operations.get_iterator(arg(args, 0))
        except JSThrow as thrown:
            failed = thrown
        if failed is None:
            try:
                return (yield perform(record, this, capability, resolve))
            except JSThrow as thrown:
                failed = thrown
            if not record.done:
                try:
                    yield operations.iterator_close(record, failed)
                except JSThrow as thrown:
                    failed = thrown
        yield operations.call(capability.reject, Undefined, [failed.value])
        return capability.promise

    return behaviour


class _Elements:
    """The values of ``all``, ``allSettled`` or ``any`` and how many are
    still to come, one more while the iteration runs.
    """

    def __init__(self) -> None:
        self.values: list[Any] = []
        self.remaining = 1

    def add(self) -> int:
        self.values.append(Undefined)
        self.remaining += 1
        return len(self.values) - 1

    def done(self) -> bool:
        self.remaining -= 1
        return self.remaining == 0


def _array(values: list[Any]) -> Any:
    return operations.create_array_from_list(values)


def _aggregate_error(errors: list[Any]) -> Any:
    error = make_error("AggregateError", None)
    error.define_hidden("errors", _array(errors))
    return error


def _element(
    elements: _Elements,
    index: int,
    called: list[bool],
    finish: Any,
    convert: Any = None,
) -> Any:
    """An element function: store its argument (through ``convert``), and
    settle with ``finish`` if it was the last.
    """

    def behaviour(this: Any, args: list[Any], new_target: Any) -> Any:
        if called:
            return Undefined
        called.append(True)
        value = arg(args, 0)
        elements.values[index] = value if convert is None else convert(value)
        return finish() if elements.done() else Undefined

    return _anonymous(behaviour, 1)


def _perform_all(record: Any, c: Any, capability: Any, resolve: Any) -> Any:
    """``sec-performpromiseall``."""
    elements = _Elements()

    def finish() -> Any:
        return operations.call(capability.resolve, Undefined, [_array(elements.values)])

    while (value := (yield operations.iterator_step_value(record))) is not None:
        index = elements.add()
        promise = yield operations.call(resolve, c, [value])
        yield operations.invoke(
            promise,
            "then",
            [_element(elements, index, [], finish), capability.reject],
        )
    if elements.done():
        yield finish()
    return capability.promise


def _outcome(status: str, key: str) -> Any:
    def convert(value: Any) -> Any:
        result = JSObject(current_realm().intrinsics["%Object.prototype%"])
        result.properties["status"] = PropertyDescriptor(status, True, True, True)
        result.properties[key] = PropertyDescriptor(value, True, True, True)
        return result

    return convert


def _perform_all_settled(record: Any, c: Any, capability: Any, resolve: Any) -> Any:
    """``sec-performpromiseallsettled``."""
    elements = _Elements()

    def finish() -> Any:
        return operations.call(capability.resolve, Undefined, [_array(elements.values)])

    while (value := (yield operations.iterator_step_value(record))) is not None:
        index = elements.add()
        promise = yield operations.call(resolve, c, [value])
        called: list[bool] = []  # shared by the two
        yield operations.invoke(
            promise,
            "then",
            [
                _element(
                    elements, index, called, finish, _outcome("fulfilled", "value")
                ),
                _element(
                    elements, index, called, finish, _outcome("rejected", "reason")
                ),
            ],
        )
    if elements.done():
        yield finish()
    return capability.promise


def _perform_any(record: Any, c: Any, capability: Any, resolve: Any) -> Any:
    """``sec-performpromiseany``."""
    elements = _Elements()

    def finish() -> Any:
        error = _aggregate_error(elements.values)
        return operations.call(capability.reject, Undefined, [error])

    while (value := (yield operations.iterator_step_value(record))) is not None:
        index = elements.add()
        promise = yield operations.call(resolve, c, [value])
        yield operations.invoke(
            promise,
            "then",
            [capability.resolve, _element(elements, index, [], finish)],
        )
    if elements.done():
        yield finish()
    return capability.promise


def _perform_race(record: Any, c: Any, capability: Any, resolve: Any) -> Any:
    """``sec-performpromiserace``."""
    while (value := (yield operations.iterator_step_value(record))) is not None:
        promise = yield operations.call(resolve, c, [value])
        yield operations.invoke(
            promise, "then", [capability.resolve, capability.reject]
        )
    return capability.promise


def species(this: Any, args: list[Any], new_target: Any) -> Any:
    """``get Promise [ %Symbol.species% ]``."""
    return this


def install(realm: Any) -> None:
    """Add ``Promise`` to ``realm``."""
    prototype = JSObject(realm.intrinsics["%Object.prototype%"])
    realm.intrinsics["%Promise.prototype%"] = prototype
    promise = constructor(realm, "Promise", promise_constructor, 1, prototype)
    method(realm, promise, "resolve", promise_resolve, 1)
    method(realm, promise, "reject", promise_reject, 1)
    method(realm, promise, "all", _combinator(_perform_all), 1)
    method(realm, promise, "allSettled", _combinator(_perform_all_settled), 1)
    method(realm, promise, "any", _combinator(_perform_any), 1)
    method(realm, promise, "race", _combinator(_perform_race), 1)
    method(realm, promise, "try", promise_try, 1)
    method(realm, promise, "withResolvers", promise_with_resolvers, 0)
    getter(realm, promise, SPECIES, species)
    method(realm, prototype, "then", promise_then, 2)
    method(realm, prototype, "catch", promise_catch, 1)
    method(realm, prototype, "finally", promise_finally, 1)
    prototype.properties[TO_STRING_TAG] = PropertyDescriptor(
        "Promise", False, False, True
    )
