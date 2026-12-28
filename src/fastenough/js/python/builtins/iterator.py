"""The Iterator constructor and the iterator helpers (``sec-iterator-objects``,
``sec-iterator.prototype``); ``%IteratorPrototype%`` itself is made in
``array.py``.

The specification writes each helper as a generator. An
:class:`IteratorHelper` is a state machine instead, written before the engine
had JS generators and kept since no script can tell: ``step`` is the body of
the closure between two ``Yield``\\ s, and ``next`` and ``return`` do what
``GeneratorResume`` and ``GeneratorResumeAbrupt`` do.
"""

from __future__ import annotations

import math
from typing import Any

from fastenough.js.api.values import Undefined
from fastenough.js.python.runtime import comparison, conversions, operations
from fastenough.js.python.runtime.completion import JSThrow
from fastenough.js.python.runtime.descriptors import PropertyDescriptor
from fastenough.js.python.runtime.errors import throw_range_error, throw_type_error
from fastenough.js.python.runtime.functions import (
    active_function,
    arg,
    create_builtin_function,
)
from fastenough.js.python.runtime.objects import JSObject
from fastenough.js.python.runtime.surrounding import current_realm
from fastenough.js.python.runtime.symbols import ITERATOR, TO_STRING_TAG

from ._install import constructor, method

__all__ = ["IteratorHelper"]

_DONE = object()

_START = "suspended-start"
_YIELD = "suspended-yield"
_EXECUTING = "executing"
_COMPLETED = "completed"


class IteratorHelper(JSObject):
    """An Iterator Helper object."""

    __slots__ = (
        "counter",
        "function",
        "inner",
        "iterated",
        "remaining",
        "state",
        "step",
    )

    def __init__(
        self,
        prototype: Any,
        step: Any,
        iterated: Any,
        function: Any = None,
        remaining: float = 0.0,
    ) -> None:
        super().__init__(prototype)
        self.step = step
        self.iterated = iterated
        self.function = function
        self.remaining = remaining
        self.counter = 0
        self.inner: Any = None
        self.state = _START


class WrappedIterator(JSObject):
    """A ``%WrapForValidIteratorPrototype%`` instance."""

    __slots__ = ("iterated",)

    def __init__(self, prototype: Any, iterated: Any) -> None:
        super().__init__(prototype)
        self.iterated = iterated


def _closing(record: Any, operation: Any) -> Any:
    """Run ``operation``; if it throws, close ``record``
    (``IfAbruptCloseIterator``).
    """
    try:
        result = yield operation
    except JSThrow as error:
        thrown = error
    else:
        return result
    yield operations.iterator_close(record, thrown)


def _direct(obj: Any) -> Any:
    """``GetIteratorDirect`` (``sec-getiteratordirect``)."""
    return operations.IteratorRecord(obj, (yield operations.get(obj, "next")))


def _flattenable(value: Any, strings: bool) -> Any:
    """``GetIteratorFlattenable`` (``sec-getiteratorflattenable``)."""
    if not isinstance(value, JSObject) and not (strings and type(value) is str):
        raise throw_type_error("Value is not an iterator or an iterable")
    function = yield operations.get_method(value, ITERATOR)
    if function is Undefined:
        iterator = value
    else:
        iterator = yield operations.call(function, value)
    if not isinstance(iterator, JSObject):
        raise throw_type_error("Iterator is not an object")
    return (yield _direct(iterator))


def iterator_constructor(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-iterator``."""
    if new_target is Undefined or new_target is active_function():
        raise throw_type_error("Iterator is an abstract class")
    return (
        yield operations.ordinary_create_from_constructor(
            new_target, "%IteratorPrototype%"
        )
    )


def iterator_from(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-iterator.from``."""
    record = yield _flattenable(arg(args, 0), True)
    realm = current_realm()
    if (
        yield operations.ordinary_has_instance(
            realm.intrinsics["%Iterator%"], record.iterator
        )
    ):
        return record.iterator
    prototype = realm.intrinsics["%WrapForValidIteratorPrototype%"]
    return WrappedIterator(prototype, record)


def _wrapped(value: Any) -> WrappedIterator:
    if not isinstance(value, WrappedIterator):
        raise throw_type_error("Not a wrapped iterator")
    return value


def wrapped_next(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-%wrapforvaliditeratorprototype%.next``."""
    record = _wrapped(this).iterated
    return (yield operations.call(record.next_method, record.iterator))


def wrapped_return(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-%wrapforvaliditeratorprototype%.return``."""
    iterator = _wrapped(this).iterated.iterator
    function = yield operations.get_method(iterator, "return")
    if function is Undefined:
        return (yield operations.create_iter_result_object(Undefined, True))
    return (yield operations.call(function, iterator))


# Iterator helpers


def _helper(value: Any) -> IteratorHelper:
    if not isinstance(value, IteratorHelper):
        raise throw_type_error("Not an Iterator Helper")
    if value.state == _EXECUTING:
        raise throw_type_error("Iterator Helper is already running")
    return value


def helper_next(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-%iteratorhelperprototype%.next``."""
    helper = _helper(this)
    if helper.state == _COMPLETED:
        return (yield operations.create_iter_result_object(Undefined, True))
    helper.state = _EXECUTING
    try:
        value = yield helper.step(helper)
        helper.state = _COMPLETED if value is _DONE else _YIELD
    finally:  # bookkeeping: a throw or termination completes the generator
        if helper.state == _EXECUTING:
            helper.state = _COMPLETED
    done = value is _DONE
    return (
        yield operations.create_iter_result_object(Undefined if done else value, done)
    )


def helper_return(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-%iteratorhelperprototype%.return``."""
    helper = _helper(this)
    state = helper.state
    if state == _START:
        helper.state = _COMPLETED
        yield operations.iterator_close(helper.iterated)
    elif state == _YIELD:
        helper.state = _EXECUTING
        try:
            if helper.inner is not None:
                yield _closing(helper.iterated, operations.iterator_close(helper.inner))
            yield operations.iterator_close(helper.iterated)
        finally:  # bookkeeping: must run on termination too
            helper.state = _COMPLETED
    return (yield operations.create_iter_result_object(Undefined, True))


def _call_back(helper: IteratorHelper, value: Any) -> Any:
    """Call the helper's function with a value and the counter."""
    result = yield _closing(
        helper.iterated,
        operations.call(helper.function, Undefined, [value, float(helper.counter)]),
    )
    helper.counter += 1
    return result


def _map_step(helper: IteratorHelper) -> Any:
    value = yield operations.iterator_step_value(helper.iterated)
    if value is None:
        return _DONE
    return (yield _call_back(helper, value))


def _filter_step(helper: IteratorHelper) -> Any:
    while (
        value := (yield operations.iterator_step_value(helper.iterated))
    ) is not None:
        if conversions.to_boolean((yield _call_back(helper, value))):
            return value
    return _DONE


def _take_step(helper: IteratorHelper) -> Any:
    if helper.remaining == 0:
        yield operations.iterator_close(helper.iterated)
        return _DONE
    helper.remaining -= 1  # infinity stays infinity
    value = yield operations.iterator_step_value(helper.iterated)
    return _DONE if value is None else value


def _drop_step(helper: IteratorHelper) -> Any:
    while helper.remaining > 0:
        helper.remaining -= 1
        if (yield operations.iterator_step(helper.iterated)) is None:
            return _DONE
    value = yield operations.iterator_step_value(helper.iterated)
    return _DONE if value is None else value


def _flat_map_step(helper: IteratorHelper) -> Any:
    while True:
        if helper.inner is None:
            value = yield operations.iterator_step_value(helper.iterated)
            if value is None:
                return _DONE
            mapped = yield _call_back(helper, value)
            helper.inner = yield _closing(helper.iterated, _flattenable(mapped, False))
        value = yield _closing(
            helper.iterated, operations.iterator_step_value(helper.inner)
        )
        if value is not None:
            return value
        helper.inner = None


def _object(value: Any) -> JSObject:
    if not isinstance(value, JSObject):
        raise throw_type_error("Iterator method called on a non-object")
    return value


def _unstarted(obj: Any) -> Any:
    """The record of ``obj`` before its ``next`` is read, to close it."""
    return operations.IteratorRecord(obj, Undefined)


def _require_callable(obj: Any, function: Any) -> Any:
    if not comparison.is_callable(function):
        yield operations.iterator_close(
            _unstarted(obj), throw_type_error("Argument is not a function")
        )


def _new_helper(step: Any, iterated: Any, **state: Any) -> IteratorHelper:
    prototype = current_realm().intrinsics["%IteratorHelperPrototype%"]
    return IteratorHelper(prototype, step, iterated, **state)


def _with_function(this: Any, args: list[Any], step: Any) -> Any:
    obj = _object(this)
    function = arg(args, 0)
    yield _require_callable(obj, function)
    return _new_helper(step, (yield _direct(obj)), function=function)


def iterator_map(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-iterator.prototype.map``."""
    return _with_function(this, args, _map_step)


def iterator_filter(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-iterator.prototype.filter``."""
    return _with_function(this, args, _filter_step)


def flat_map(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-iterator.prototype.flatmap``."""
    return _with_function(this, args, _flat_map_step)


def _with_limit(this: Any, args: list[Any], step: Any) -> Any:
    obj = _object(this)
    record = _unstarted(obj)
    number = yield _closing(record, conversions.to_number(arg(args, 0)))
    limit = -1.0
    if not math.isnan(number) and not 2.0**53 - 1 < number < math.inf:
        limit = yield conversions.to_integer_or_infinity(number)
    if limit < 0:
        yield operations.iterator_close(
            record, throw_range_error("The limit must be a non-negative number")
        )
    return _new_helper(step, (yield _direct(obj)), remaining=limit)


def take(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-iterator.prototype.take``."""
    return _with_limit(this, args, _take_step)


def drop(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-iterator.prototype.drop``."""
    return _with_limit(this, args, _drop_step)


# The methods that consume the iterator


def _consume(this: Any, args: list[Any]) -> Any:
    """The checks of a method that calls ``args[0]`` on every value."""
    obj = _object(this)
    function = arg(args, 0)
    yield _require_callable(obj, function)
    return (yield _direct(obj)), function


def _call_each(record: Any, function: Any, arguments: list[Any]) -> Any:
    return _closing(record, operations.call(function, Undefined, arguments))


def _search(this: Any, args: list[Any], stop_on: bool) -> Any:
    """The loop of ``some``, ``every`` and ``find``: the value at which the
    predicate's result is ``stop_on``, with the iterator closed, or ``None``.
    """
    record, predicate = yield _consume(this, args)
    counter = 0.0
    while (value := (yield operations.iterator_step_value(record))) is not None:
        result = yield _call_each(record, predicate, [value, counter])
        if conversions.to_boolean(result) is stop_on:
            yield operations.iterator_close(record)
            return value
        counter += 1
    return None


def some(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-iterator.prototype.some``."""
    return (yield _search(this, args, True)) is not None


def every(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-iterator.prototype.every``."""
    return (yield _search(this, args, False)) is None


def find(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-iterator.prototype.find``."""
    value = yield _search(this, args, True)
    return Undefined if value is None else value


def for_each(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-iterator.prototype.foreach``."""
    record, function = yield _consume(this, args)
    counter = 0.0
    while (value := (yield operations.iterator_step_value(record))) is not None:
        yield _call_each(record, function, [value, counter])
        counter += 1
    return Undefined


def reduce(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-iterator.prototype.reduce``."""
    record, reducer = yield _consume(this, args)
    if len(args) < 2:
        total = yield operations.iterator_step_value(record)
        if total is None:
            raise throw_type_error("Reduce of an empty iterator with no initial value")
        counter = 1.0
    else:
        total = args[1]
        counter = 0.0
    while (value := (yield operations.iterator_step_value(record))) is not None:
        total = yield _call_each(record, reducer, [total, value, counter])
        counter += 1
    return total


def to_array(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-iterator.prototype.toarray``."""
    record = yield _direct(_object(this))
    items = []
    while (value := (yield operations.iterator_step_value(record))) is not None:
        items.append(value)
    return operations.create_array_from_list(items)


# The accessors that ignore writes to the prototype itself


def _ignoring_prototype_setter(this: Any, key: Any, value: Any) -> Any:
    """``SetterThatIgnoresPrototypeProperties``
    (``sec-SetterThatIgnoresPrototypeProperties``).
    """
    if not isinstance(this, JSObject):
        raise throw_type_error("Cannot set a property of a non-object")
    if this is current_realm().intrinsics["%IteratorPrototype%"]:
        raise throw_type_error("Cannot assign to a property of Iterator.prototype")
    if (yield this.get_own_property(key)) is None:
        yield operations.create_data_property_or_throw(this, key, value)
    else:
        yield operations.set(this, key, value)
    return Undefined


def _accessor(realm: Any, prototype: Any, key: Any, value_of: Any) -> None:
    def get(this: Any, args: list[Any], new_target: Any) -> Any:
        return value_of()

    def set_(this: Any, args: list[Any], new_target: Any) -> Any:
        return _ignoring_prototype_setter(this, key, arg(args, 0))

    getter = create_builtin_function(get, 0, key, realm=realm, prefix="get")
    setter = create_builtin_function(set_, 1, key, realm=realm, prefix="set")
    prototype.properties[key] = PropertyDescriptor(
        get=getter, set=setter, enumerable=False, configurable=True
    )


def install(realm: Any) -> None:
    intrinsics = realm.intrinsics
    prototype = intrinsics["%IteratorPrototype%"]
    function = constructor(realm, "Iterator", iterator_constructor, 0, prototype)
    method(realm, function, "from", iterator_from, 1)
    _accessor(realm, prototype, "constructor", lambda: function)
    _accessor(realm, prototype, TO_STRING_TAG, lambda: "Iterator")
    for name, behaviour, length in (
        ("drop", drop, 1),
        ("every", every, 1),
        ("filter", iterator_filter, 1),
        ("find", find, 1),
        ("flatMap", flat_map, 1),
        ("forEach", for_each, 1),
        ("map", iterator_map, 1),
        ("reduce", reduce, 1),
        ("some", some, 1),
        ("take", take, 1),
        ("toArray", to_array, 0),
    ):
        method(realm, prototype, name, behaviour, length)

    wrapper = JSObject(prototype)
    method(realm, wrapper, "next", wrapped_next, 0)
    method(realm, wrapper, "return", wrapped_return, 0)
    intrinsics["%WrapForValidIteratorPrototype%"] = wrapper

    helper = JSObject(prototype)
    method(realm, helper, "next", helper_next, 0)
    method(realm, helper, "return", helper_return, 0)
    helper.properties[TO_STRING_TAG] = PropertyDescriptor(
        "Iterator Helper", False, False, True
    )
    intrinsics["%IteratorHelperPrototype%"] = helper
