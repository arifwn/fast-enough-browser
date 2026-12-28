"""``AsyncGeneratorFunction``, ``%AsyncGeneratorPrototype%``,
``%AsyncIteratorPrototype%`` and ``%AsyncFromSyncIteratorPrototype%``
(``sec-asyncgeneratorfunction-objects``, ``sec-asyncgenerator-objects``,
``sec-asynciteratorprototype``, ``sec-async-from-sync-iterator-objects``).
"""

from __future__ import annotations

from typing import Any

from fastenough.js.api.values import Undefined
from fastenough.js.python.interpreter.async_generators import async_generator_request
from fastenough.js.python.runtime import operations
from fastenough.js.python.runtime.completion import GeneratorReturn, JSThrow
from fastenough.js.python.runtime.descriptors import PropertyDescriptor
from fastenough.js.python.runtime.errors import make_error
from fastenough.js.python.runtime.functions import arg, create_builtin_function
from fastenough.js.python.runtime.objects import JSObject
from fastenough.js.python.runtime.promises import (
    new_intrinsic_promise_capability,
    perform_promise_then,
    promise_resolve,
)
from fastenough.js.python.runtime.surrounding import current_realm
from fastenough.js.python.runtime.symbols import ASYNC_ITERATOR, TO_STRING_TAG

from ._install import method
from .function import async_generator_function_constructor


def async_generator_next(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-asyncgenerator-prototype-next``."""
    return async_generator_request(this, arg(args, 0), None)


def async_generator_return(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-asyncgenerator-prototype-return``."""
    return async_generator_request(this, None, GeneratorReturn(arg(args, 0)))


def async_generator_throw(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-asyncgenerator-prototype-throw``."""
    return async_generator_request(this, None, JSThrow(arg(args, 0)))


def async_iterator(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-%asynciteratorprototype%-%symbol.asynciterator%``."""
    return this


# %AsyncFromSyncIteratorPrototype%. Scripts never see these methods, so
# ``this`` is always an ``AsyncFromSyncIterator``.


def from_sync_next(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-%asyncfromsynciteratorprototype%.next``."""
    capability = new_intrinsic_promise_capability(current_realm())
    record = this.record
    failed = None
    try:
        result = yield operations.iterator_next(record, args[0] if args else None)
    except JSThrow as thrown:
        failed = thrown
    if failed is not None:
        yield operations.call(capability.reject, Undefined, [failed.value])
    else:
        yield _continuation(result, capability, record, True)
    return capability.promise


def from_sync_return(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-%asyncfromsynciteratorprototype%.return``."""
    capability = new_intrinsic_promise_capability(current_realm())
    record = this.record
    failed = result = None
    try:
        function = yield operations.get_method(record.iterator, "return")
        if function is not Undefined:
            result = yield operations.call(function, record.iterator, list(args[:1]))
    except JSThrow as thrown:
        failed = thrown
    if failed is not None:
        yield operations.call(capability.reject, Undefined, [failed.value])
    elif function is Undefined:
        done = yield operations.create_iter_result_object(arg(args, 0), True)
        yield operations.call(capability.resolve, Undefined, [done])
    elif not isinstance(result, JSObject):
        reason = make_error("TypeError", "Iterator result is not an object")
        yield operations.call(capability.reject, Undefined, [reason])
    else:
        yield _continuation(result, capability, record, False)
    return capability.promise


def from_sync_throw(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-%asyncfromsynciteratorprototype%.throw``."""
    capability = new_intrinsic_promise_capability(current_realm())
    record = this.record
    failed = result = None
    try:
        function = yield operations.get_method(record.iterator, "throw")
        if function is Undefined:
            yield operations.iterator_close(record)
        else:
            result = yield operations.call(function, record.iterator, list(args[:1]))
    except JSThrow as thrown:
        failed = thrown
    if failed is not None:
        yield operations.call(capability.reject, Undefined, [failed.value])
    elif function is Undefined:
        reason = make_error(
            "TypeError", "The iterator does not provide a 'throw' method"
        )
        yield operations.call(capability.reject, Undefined, [reason])
    elif not isinstance(result, JSObject):
        reason = make_error("TypeError", "Iterator result is not an object")
        yield operations.call(capability.reject, Undefined, [reason])
    else:
        yield _continuation(result, capability, record, True)
    return capability.promise


def _continuation(
    result: Any, capability: Any, record: Any, close_on_rejection: bool
) -> Any:
    """``AsyncFromSyncIteratorContinuation``
    (``sec-asyncfromsynciteratorcontinuation``).
    """
    realm = current_realm()
    failed = None
    try:
        done = yield operations.iterator_complete(result)
        value = yield operations.iterator_value(result)
    except JSThrow as thrown:
        failed = thrown
    if failed is None:
        try:
            wrapper = yield promise_resolve(realm.intrinsics["%Promise%"], value)
        except JSThrow as thrown:
            failed = thrown
        if failed is not None and not done and close_on_rejection:
            try:
                yield operations.iterator_close(record, failed)
            except JSThrow as thrown:
                failed = thrown
    if failed is not None:
        yield operations.call(capability.reject, Undefined, [failed.value])
        return

    def unwrap(this: Any, args: list[Any], new_target: Any) -> Any:
        return operations.create_iter_result_object(arg(args, 0), done)

    def close(this: Any, args: list[Any], new_target: Any) -> Any:
        return operations.iterator_close(record, JSThrow(arg(args, 0)))

    on_rejected: Any = Undefined
    if not done and close_on_rejection:
        on_rejected = create_builtin_function(close, 1, "", realm=realm)
    perform_promise_then(
        wrapper,
        create_builtin_function(unwrap, 1, "", realm=realm),
        on_rejected,
        capability,
    )


def _tag(value: str) -> PropertyDescriptor:
    return PropertyDescriptor(value, False, False, True)


def install(realm: Any) -> None:
    """``%AsyncGeneratorFunction%``, its prototype,
    ``%AsyncGeneratorPrototype%`` and the two iterator prototypes; none of
    them is a global.
    """
    intrinsics = realm.intrinsics
    iterator_prototype = JSObject(intrinsics["%Object.prototype%"])
    method(realm, iterator_prototype, ASYNC_ITERATOR, async_iterator, 0)

    from_sync = JSObject(iterator_prototype)
    method(realm, from_sync, "next", from_sync_next, 0)
    method(realm, from_sync, "return", from_sync_return, 0)
    method(realm, from_sync, "throw", from_sync_throw, 0)

    prototype = JSObject(iterator_prototype)
    function_prototype = JSObject(intrinsics["%Function.prototype%"])
    function = create_builtin_function(
        async_generator_function_constructor,
        1,
        "AsyncGeneratorFunction",
        realm=realm,
        prototype=intrinsics["%Function%"],
        constructor=True,
    )
    function.properties["prototype"] = PropertyDescriptor(
        function_prototype, False, False, False
    )
    function_prototype.properties["constructor"] = PropertyDescriptor(
        function, False, False, True
    )
    function_prototype.properties["prototype"] = PropertyDescriptor(
        prototype, False, False, True
    )
    function_prototype.properties[TO_STRING_TAG] = _tag("AsyncGeneratorFunction")
    prototype.properties["constructor"] = PropertyDescriptor(
        function_prototype, False, False, True
    )
    method(realm, prototype, "next", async_generator_next, 1)
    method(realm, prototype, "return", async_generator_return, 1)
    method(realm, prototype, "throw", async_generator_throw, 1)
    prototype.properties[TO_STRING_TAG] = _tag("AsyncGenerator")
    intrinsics["%AsyncIteratorPrototype%"] = iterator_prototype
    intrinsics["%AsyncFromSyncIteratorPrototype%"] = from_sync
    intrinsics["%AsyncGeneratorFunction%"] = function
    intrinsics["%AsyncGeneratorFunction.prototype%"] = function_prototype
    intrinsics["%AsyncGeneratorPrototype%"] = prototype
