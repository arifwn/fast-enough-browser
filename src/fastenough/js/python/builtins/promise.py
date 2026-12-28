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
from fastenough.js.python.runtime.errors import throw_type_error
from fastenough.js.python.runtime.functions import arg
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
    getter(realm, promise, SPECIES, species)
    method(realm, prototype, "then", promise_then, 2)
    prototype.properties[TO_STRING_TAG] = PropertyDescriptor(
        "Promise", False, False, True
    )
