"""``Array``, ``Array.prototype`` and array iterators (``sec-array-objects``).

Every loop calls an internal method of the array in each turn, so the step
budget and ``interrupt()`` reach it however long the array claims to be.

``join`` and ``toLocaleString`` of an array that is already being joined give
``""``, as V8 does; the specification would recurse until the stack is full.
"""

from __future__ import annotations

import math
from typing import Any
from weakref import WeakKeyDictionary

from fastenough.js.api.values import BigInt, Null, Undefined
from fastenough.js.python.runtime import (
    bigints,
    comparison,
    conversions,
    numbers,
    operations,
)
from fastenough.js.python.runtime.completion import JSThrow
from fastenough.js.python.runtime.descriptors import PropertyDescriptor
from fastenough.js.python.runtime.errors import throw_range_error, throw_type_error
from fastenough.js.python.runtime.exotics import array_create
from fastenough.js.python.runtime.functions import active_function, arg
from fastenough.js.python.runtime.objects import JSObject
from fastenough.js.python.runtime.strings import check_string_length
from fastenough.js.python.runtime.surrounding import current_agent, current_realm
from fastenough.js.python.runtime.symbols import (
    IS_CONCAT_SPREADABLE,
    ITERATOR,
    SPECIES,
    TO_STRING_TAG,
    UNSCOPABLES,
)
from fastenough.js.python.runtime.typed_arrays import TypedArrayObject

from ._install import constructor, getter, method

#: The arrays each agent is joining now.
_JOINING: WeakKeyDictionary[Any, set[JSObject]] = WeakKeyDictionary()


def array_constructor(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-array``."""
    if new_target is Undefined:
        new_target = active_function()
    prototype = yield operations.get_prototype_from_constructor(
        new_target, "%Array.prototype%"
    )
    if len(args) == 1:
        length = args[0]
        array = array_create(0, prototype)
        if type(length) is not float:
            yield operations.create_data_property_or_throw(array, "0", length)
            size = 1
        else:
            size = yield conversions.to_uint32(length)
            if not comparison.same_value_zero(float(size), length):
                raise throw_range_error("Invalid array length")
        yield operations.set(array, "length", float(size))
        return array
    array = array_create(len(args), prototype)
    for index, value in enumerate(args):
        yield operations.create_data_property_or_throw(array, str(index), value)
    return array


def species(this: Any, args: list[Any], new_target: Any) -> Any:
    """``get Array [ %Symbol.species% ]``."""
    return this


def is_array(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-array.isarray``."""
    return comparison.is_array(arg(args, 0))


def of(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-array.of``."""
    length = float(len(args))
    if comparison.is_constructor(this):
        array = yield operations.construct(this, [length])
    else:
        array = array_create(len(args))
    for index, value in enumerate(args):
        yield operations.create_data_property_or_throw(array, str(index), value)
    yield operations.set(array, "length", length)
    return array


def _array_like(value: Any) -> Any:
    """``ToObject`` and ``LengthOfArrayLike``."""
    obj = conversions.to_object(value)
    return obj, (yield operations.length_of_array_like(obj))


def push(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-array.prototype.push``."""
    obj, length = yield _array_like(this)
    if length + len(args) > conversions.MAX_SAFE_INTEGER:
        raise throw_type_error("Array length exceeds the largest safe integer")
    for value in args:
        yield operations.set(obj, str(length), value)
        length += 1
    yield operations.set(obj, "length", float(length))
    return float(length)


def pop(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-array.prototype.pop``."""
    obj, length = yield _array_like(this)
    if length == 0:
        yield operations.set(obj, "length", 0.0)
        return Undefined
    length -= 1
    key = str(length)
    element = yield operations.get(obj, key)
    yield operations.delete_property_or_throw(obj, key)
    yield operations.set(obj, "length", float(length))
    return element


def _callback(args: list[Any]) -> Any:
    callback = arg(args, 0)
    if not comparison.is_callable(callback):
        raise throw_type_error("Callback is not a function")
    return callback


def array_map(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-array.prototype.map``."""
    obj, length = yield _array_like(this)
    callback = _callback(args)
    result = yield operations.array_species_create(obj, length)
    for k in range(length):
        key = str(k)
        if (yield operations.has_property(obj, key)):
            value = yield operations.get(obj, key)
            mapped = yield operations.call(
                callback, arg(args, 1), [value, float(k), obj]
            )
            yield operations.create_data_property_or_throw(result, key, mapped)
    return result


def for_each(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-array.prototype.foreach``."""
    obj, length = yield _array_like(this)
    callback = _callback(args)
    for k in range(length):
        key = str(k)
        if (yield operations.has_property(obj, key)):
            value = yield operations.get(obj, key)
            yield operations.call(callback, arg(args, 1), [value, float(k), obj])
    return Undefined


def array_filter(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-array.prototype.filter``."""
    obj, length = yield _array_like(this)
    callback = _callback(args)
    result = yield operations.array_species_create(obj, 0)
    to = 0
    for k in range(length):
        key = str(k)
        if (yield operations.has_property(obj, key)):
            value = yield operations.get(obj, key)
            selected = yield operations.call(
                callback, arg(args, 1), [value, float(k), obj]
            )
            if conversions.to_boolean(selected):
                yield operations.create_data_property_or_throw(result, str(to), value)
                to += 1
    return result


def _start(value: Any, length: int) -> Any:
    """A relative index, as ``indexOf`` and ``slice`` take it."""
    relative = yield conversions.to_integer_or_infinity(value)
    if relative < 0:
        return int(max(length + relative, 0))
    return int(min(relative, length))


def index_of(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-array.prototype.indexof``."""
    obj, length = yield _array_like(this)
    if length == 0:
        return -1.0
    k = yield _start(arg(args, 1), length)
    wanted = arg(args, 0)
    for index in range(k, length):
        key = str(index)
        if (yield operations.has_property(obj, key)):
            element = yield operations.get(obj, key)
            if comparison.is_strictly_equal(wanted, element):
                return float(index)
    return -1.0


def includes(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-array.prototype.includes``."""
    obj, length = yield _array_like(this)
    if length == 0:
        return False
    k = yield _start(arg(args, 1), length)
    wanted = arg(args, 0)
    for index in range(k, length):
        element = yield operations.get(obj, str(index))
        if comparison.same_value_zero(wanted, element):
            return True
    return False


def _join(obj: Any, length: int, separator: str, locale: bool) -> Any:
    """``JoinIndexedProperties`` (``sec-joinindexedproperties``)."""
    agent = current_agent()
    joining = _JOINING.setdefault(agent, set())
    if obj in joining:
        return ""
    joining.add(obj)
    try:
        parts: list[str] = []
        size = pending = 0  # separators not yet written
        for k in range(length):
            element = yield operations.get(obj, str(k))
            if k:
                pending += 1
                check_string_length(size + pending * len(separator))
            if element is Undefined or element is Null:
                continue
            if locale:
                element = yield operations.invoke(element, "toLocaleString")
            text = yield conversions.to_string(element)
            if not text:
                continue
            text = separator * pending + text
            pending = 0
            size += len(text)
            check_string_length(size)
            parts.append(text)
        check_string_length(size + pending * len(separator))
        parts.append(separator * pending)
        return "".join(parts)
    finally:  # bookkeeping: must run on termination too
        joining.discard(obj)


def join(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-array.prototype.join``."""
    obj, length = yield _array_like(this)
    separator = arg(args, 0)
    separator = (
        "," if separator is Undefined else (yield conversions.to_string(separator))
    )
    return (yield _join(obj, length, separator, False))


def to_locale_string(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-array.prototype.tolocalestring`` without ``Intl``."""
    obj, length = yield _array_like(this)
    return (yield _join(obj, length, ",", True))


def to_string(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-array.prototype.tostring``."""
    obj = conversions.to_object(this)
    function = yield operations.get(obj, "join")
    if not comparison.is_callable(function):
        function = current_realm().intrinsics["%Object.prototype.toString%"]
    return (yield operations.call(function, obj))


def array_slice(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-array.prototype.slice``."""
    obj, length = yield _array_like(this)
    k = yield _start(arg(args, 0), length)
    end = arg(args, 1)
    final = length if end is Undefined else (yield _start(end, length))
    result = yield operations.array_species_create(obj, max(final - k, 0))
    n = 0
    for index in range(k, final):
        key = str(index)
        if (yield operations.has_property(obj, key)):
            value = yield operations.get(obj, key)
            yield operations.create_data_property_or_throw(result, str(n), value)
        n += 1
    yield operations.set(result, "length", float(n))
    return result


class ArrayIterator(JSObject):
    """An iterator over an array-like (``sec-createarrayiterator``); ``kind``
    is ``"key"``, ``"value"`` or ``"entry"``.
    """

    __slots__ = ("iterated", "kind", "next_index")

    def __init__(self, prototype: Any, iterated: Any, kind: str = "value") -> None:
        super().__init__(prototype)
        self.iterated = iterated
        self.kind = kind
        self.next_index = 0


def _iterator(this: Any, kind: str) -> ArrayIterator:
    prototype = current_realm().intrinsics["%ArrayIteratorPrototype%"]
    return ArrayIterator(prototype, conversions.to_object(this), kind)


def values(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-array.prototype.values``."""
    return _iterator(this, "value")


def keys(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-array.prototype.keys``."""
    return _iterator(this, "key")


def entries(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-array.prototype.entries``."""
    return _iterator(this, "entry")


def iterator_next(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-%arrayiteratorprototype%.next``."""
    if not isinstance(this, ArrayIterator):
        raise throw_type_error("Not an array iterator")
    array = this.iterated
    if array is None:
        return (yield operations.create_iter_result_object(Undefined, True))
    index = this.next_index
    if isinstance(array, TypedArrayObject):
        length = array.length()
        if length is None:
            raise throw_type_error("Cannot iterate a detached typed array")
    else:
        length = yield operations.length_of_array_like(array)
    if index >= length:
        this.iterated = None
        return (yield operations.create_iter_result_object(Undefined, True))
    this.next_index = index + 1
    if this.kind == "key":
        value = float(index)
    else:
        value = yield operations.get(array, str(index))
        if this.kind == "entry":
            value = operations.create_array_from_list([float(index), value])
    return (yield operations.create_iter_result_object(value, False))


def iterator_self(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-%iteratorprototype%-%symbol.iterator%``."""
    return this


def array_from(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-array.from``."""
    items = arg(args, 0)
    mapper = arg(args, 1)
    this_arg = arg(args, 2)
    mapping = mapper is not Undefined
    if mapping and not comparison.is_callable(mapper):
        raise throw_type_error("Array.from: the mapper is not a function")
    method_ = yield operations.get_method(items, ITERATOR)
    if method_ is not Undefined:
        if comparison.is_constructor(this):
            array = yield operations.construct(this)
        else:
            array = array_create(0)
        iterator = yield operations.call(method_, items)
        if not isinstance(iterator, JSObject):
            raise throw_type_error("Iterator is not an object")
        record = operations.IteratorRecord(
            iterator, (yield operations.get(iterator, "next"))
        )
        k = 0
        while True:
            if k >= conversions.MAX_SAFE_INTEGER:
                error = throw_type_error("Too many values")
                yield operations.iterator_close(record, error)
            value = yield operations.iterator_step_value(record)
            if value is None:
                yield operations.set(array, "length", float(k))
                return array
            try:
                if mapping:
                    value = yield operations.call(mapper, this_arg, [value, float(k)])
                yield operations.create_data_property_or_throw(array, str(k), value)
            except JSThrow as inner:
                thrown: JSThrow | None = inner
            else:
                thrown = None
            if thrown is not None:
                yield operations.iterator_close(record, thrown)
            k += 1
    obj, length = yield _array_like(items)
    if comparison.is_constructor(this):
        array = yield operations.construct(this, [float(length)])
    else:
        array = array_create(length)
    for k in range(length):
        value = yield operations.get(obj, str(k))
        if mapping:
            value = yield operations.call(mapper, this_arg, [value, float(k)])
        yield operations.create_data_property_or_throw(array, str(k), value)
    yield operations.set(array, "length", float(length))
    return array


def at(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-array.prototype.at``."""
    obj, length = yield _array_like(this)
    index = yield conversions.to_integer_or_infinity(arg(args, 0))
    if index < 0:
        index += length
    if not 0 <= index < length:
        return Undefined
    return (yield operations.get(obj, str(int(index))))


def _is_concat_spreadable(value: Any) -> Any:
    """``IsConcatSpreadable`` (``sec-isconcatspreadable``)."""
    if not isinstance(value, JSObject):
        return False
    spreadable = yield operations.get(value, IS_CONCAT_SPREADABLE)
    if spreadable is not Undefined:
        return conversions.to_boolean(spreadable)
    return comparison.is_array(value)


def concat(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-array.prototype.concat``."""
    obj = conversions.to_object(this)
    array = yield operations.array_species_create(obj, 0)
    n = 0
    for item in (obj, *args):
        if (yield _is_concat_spreadable(item)):
            length = yield operations.length_of_array_like(item)
            if n + length > conversions.MAX_SAFE_INTEGER:
                raise throw_type_error("Array length exceeds the largest safe integer")
            for k in range(length):
                key = str(k)
                if (yield operations.has_property(item, key)):
                    value = yield operations.get(item, key)
                    yield operations.create_data_property_or_throw(array, str(n), value)
                n += 1
        else:
            if n >= conversions.MAX_SAFE_INTEGER:
                raise throw_type_error("Array length exceeds the largest safe integer")
            yield operations.create_data_property_or_throw(array, str(n), item)
            n += 1
    yield operations.set(array, "length", float(n))
    return array


def _move(obj: Any, source: int, target: int) -> Any:
    """Copy one element, or the hole it is."""
    key = str(source)
    if (yield operations.has_property(obj, key)):
        value = yield operations.get(obj, key)
        yield operations.set(obj, str(target), value)
    else:
        yield operations.delete_property_or_throw(obj, str(target))


def copy_within(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-array.prototype.copywithin``."""
    obj, length = yield _array_like(this)
    to = yield _start(arg(args, 0), length)
    source = yield _start(arg(args, 1), length)
    end = arg(args, 2)
    final = length if end is Undefined else (yield _start(end, length))
    count = min(final - source, length - to)
    direction = 1
    if source < to < source + count:
        direction = -1
        source += count - 1
        to += count - 1
    while count > 0:
        yield _move(obj, source, to)
        source += direction
        to += direction
        count -= 1
    return obj


def fill(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-array.prototype.fill``."""
    obj, length = yield _array_like(this)
    k = yield _start(arg(args, 1), length)
    end = arg(args, 2)
    final = length if end is Undefined else (yield _start(end, length))
    value = arg(args, 0)
    for index in range(k, final):
        yield operations.set(obj, str(index), value)
    return obj


def _find(this: Any, args: list[Any], backwards: bool) -> Any:
    """``FindViaPredicate`` (``sec-findviapredicate``): ``(index, value)``."""
    obj, length = yield _array_like(this)
    predicate = _callback(args)
    indices = range(length - 1, -1, -1) if backwards else range(length)
    for k in indices:
        value = yield operations.get(obj, str(k))
        found = yield operations.call(predicate, arg(args, 1), [value, float(k), obj])
        if conversions.to_boolean(found):
            return float(k), value
    return -1.0, Undefined


def find(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-array.prototype.find``."""
    return (yield _find(this, args, False))[1]


def find_index(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-array.prototype.findindex``."""
    return (yield _find(this, args, False))[0]


def find_last(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-array.prototype.findlast``."""
    return (yield _find(this, args, True))[1]


def find_last_index(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-array.prototype.findlastindex``."""
    return (yield _find(this, args, True))[0]


def _test(this: Any, args: list[Any], wanted: bool) -> Any:
    """``some`` (``wanted`` true) and ``every`` (false): whether a present
    element's result is ``wanted``.
    """
    obj, length = yield _array_like(this)
    callback = _callback(args)
    for k in range(length):
        key = str(k)
        if (yield operations.has_property(obj, key)):
            value = yield operations.get(obj, key)
            result = yield operations.call(
                callback, arg(args, 1), [value, float(k), obj]
            )
            if conversions.to_boolean(result) is wanted:
                return True
    return False


def every(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-array.prototype.every``."""
    return not (yield _test(this, args, False))


def some(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-array.prototype.some``."""
    return (yield _test(this, args, True))


def _flatten(target: Any, source: Any, length: int, depth: float, mapper: Any,
             this_arg: Any) -> Any:  # fmt: skip
    """``FlattenIntoArray`` (``sec-flattenintoarray``) with its own stack, not
    recursion. An array that holds itself ends in a ``RangeError`` once the
    stack is as deep as the call stack may be.
    """
    limit = current_agent().limits.call_depth
    stack = [(source, length, 0, depth)]
    index = 0
    while stack:
        source, length, k, depth = stack.pop()
        if k >= length:
            continue
        stack.append((source, length, k + 1, depth))
        key = str(k)
        if not (yield operations.has_property(source, key)):
            continue
        element = yield operations.get(source, key)
        if mapper is not None and len(stack) == 1:
            element = yield operations.call(
                mapper, this_arg, [element, float(k), source]
            )
        if depth > 0 and comparison.is_array(element):
            if len(stack) >= limit:
                raise throw_range_error("Maximum call stack size exceeded")
            size = yield operations.length_of_array_like(element)
            stack.append((element, size, 0, depth - 1))
            continue
        if index >= conversions.MAX_SAFE_INTEGER:
            raise throw_type_error("Array length exceeds the largest safe integer")
        yield operations.create_data_property_or_throw(target, str(index), element)
        index += 1


def flat(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-array.prototype.flat``."""
    obj, length = yield _array_like(this)
    depth = 1.0
    if arg(args, 0) is not Undefined:
        depth = max((yield conversions.to_integer_or_infinity(args[0])), 0.0)
    array = yield operations.array_species_create(obj, 0)
    yield _flatten(array, obj, length, depth, None, Undefined)
    return array


def flat_map(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-array.prototype.flatmap``."""
    obj, length = yield _array_like(this)
    mapper = _callback(args)
    array = yield operations.array_species_create(obj, 0)
    yield _flatten(array, obj, length, 1.0, mapper, arg(args, 1))
    return array


def last_index_of(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-array.prototype.lastindexof``."""
    obj, length = yield _array_like(this)
    if length == 0:
        return -1.0
    n = float(length - 1)
    if len(args) > 1:
        n = yield conversions.to_integer_or_infinity(args[1])
    if n == -numbers.INF:
        return -1.0
    k = int(min(n, length - 1)) if n >= 0 else int(length + n)
    wanted = arg(args, 0)
    for index in range(k, -1, -1):
        key = str(index)
        if (yield operations.has_property(obj, key)):
            element = yield operations.get(obj, key)
            if comparison.is_strictly_equal(wanted, element):
                return float(index)
    return -1.0


def _reduce(this: Any, args: list[Any], backwards: bool) -> Any:
    obj, length = yield _array_like(this)
    callback = _callback(args)
    if length == 0 and len(args) < 2:
        raise throw_type_error("Reduce of empty array with no initial value")
    indices = iter(range(length - 1, -1, -1) if backwards else range(length))
    if len(args) > 1:
        accumulator = args[1]
    else:
        for k in indices:
            key = str(k)
            if (yield operations.has_property(obj, key)):
                accumulator = yield operations.get(obj, key)
                break
        else:
            raise throw_type_error("Reduce of empty array with no initial value")
    for k in indices:
        key = str(k)
        if (yield operations.has_property(obj, key)):
            value = yield operations.get(obj, key)
            accumulator = yield operations.call(
                callback, Undefined, [accumulator, value, float(k), obj]
            )
    return accumulator


def reduce(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-array.prototype.reduce``."""
    return _reduce(this, args, False)


def reduce_right(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-array.prototype.reduceright``."""
    return _reduce(this, args, True)


def reverse(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-array.prototype.reverse``."""
    obj, length = yield _array_like(this)
    for lower in range(length // 2):
        upper = length - lower - 1
        lower_key, upper_key = str(lower), str(upper)
        lower_exists = yield operations.has_property(obj, lower_key)
        if lower_exists:
            lower_value = yield operations.get(obj, lower_key)
        upper_exists = yield operations.has_property(obj, upper_key)
        if upper_exists:
            upper_value = yield operations.get(obj, upper_key)
        if upper_exists:
            yield operations.set(obj, lower_key, upper_value)
        elif lower_exists:
            yield operations.delete_property_or_throw(obj, lower_key)
        if lower_exists:
            yield operations.set(obj, upper_key, lower_value)
        elif upper_exists:
            yield operations.delete_property_or_throw(obj, upper_key)
    return obj


def shift(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-array.prototype.shift``."""
    obj, length = yield _array_like(this)
    if length == 0:
        yield operations.set(obj, "length", 0.0)
        return Undefined
    first = yield operations.get(obj, "0")
    for k in range(1, length):
        yield _move(obj, k, k - 1)
    yield operations.delete_property_or_throw(obj, str(length - 1))
    yield operations.set(obj, "length", float(length - 1))
    return first


def unshift(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-array.prototype.unshift``."""
    obj, length = yield _array_like(this)
    count = len(args)
    if count:
        if length + count > conversions.MAX_SAFE_INTEGER:
            raise throw_type_error("Array length exceeds the largest safe integer")
        for k in range(length, 0, -1):
            yield _move(obj, k - 1, k + count - 1)
        for index, value in enumerate(args):
            yield operations.set(obj, str(index), value)
    yield operations.set(obj, "length", float(length + count))
    return float(length + count)


def _splice_counts(args: list[Any], length: int) -> Any:
    """``start``, the number deleted and the new length, as ``splice`` and
    ``toSpliced`` compute them.
    """
    start = yield _start(arg(args, 0), length)
    if not args:
        deleted = 0
    elif len(args) == 1:
        deleted = length - start
    else:
        count = yield conversions.to_integer_or_infinity(args[1])
        deleted = int(max(0, min(count, length - start)))
    new_length = length + len(args[2:]) - deleted
    if new_length > conversions.MAX_SAFE_INTEGER:
        raise throw_type_error("Array length exceeds the largest safe integer")
    return start, deleted, new_length


def splice(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-array.prototype.splice``."""
    obj, length = yield _array_like(this)
    start, deleted, new_length = yield _splice_counts(args, length)
    items = args[2:]
    removed = yield operations.array_species_create(obj, deleted)
    for k in range(deleted):
        key = str(start + k)
        if (yield operations.has_property(obj, key)):
            value = yield operations.get(obj, key)
            yield operations.create_data_property_or_throw(removed, str(k), value)
    yield operations.set(removed, "length", float(deleted))
    count = len(items)
    if count < deleted:
        for k in range(start, length - deleted):
            yield _move(obj, k + deleted, k + count)
        for k in range(length, new_length, -1):
            yield operations.delete_property_or_throw(obj, str(k - 1))
    elif count > deleted:
        for k in range(length - deleted, start, -1):
            yield _move(obj, k + deleted - 1, k + count - 1)
    for index, item in enumerate(items):
        yield operations.set(obj, str(start + index), item)
    yield operations.set(obj, "length", float(new_length))
    return removed


# Sorting


def _primitive_string(value: Any) -> str | None:
    """``ToString`` of a primitive that needs no JS, or ``None``."""
    kind = type(value)
    if kind is str:
        return value
    if kind is float:
        return numbers.number_to_string(value)
    if kind is bool:
        return "true" if value else "false"
    if value is Null:
        return "null"
    if kind is BigInt:
        return bigints.bigint_to_string(value)
    return None


def _compare(x: Any, y: Any, comparator: Any) -> Any:
    """``CompareArrayElements`` (``sec-comparearrayelements``)."""
    if x is Undefined:
        return 0.0 if y is Undefined else 1.0
    if y is Undefined:
        return -1.0
    if comparator is not Undefined:
        result = yield operations.call(comparator, Undefined, [x, y])
        number = yield conversions.to_number(result)
        return 0.0 if math.isnan(number) else number
    a = yield conversions.to_string(x)
    b = yield conversions.to_string(y)
    return float((a > b) - (a < b))


def _merge_sort(items: list[Any], comparator: Any) -> Any:
    """A stable bottom-up merge sort that calls ``comparator`` through the
    driver. It ends after ``n log n`` comparisons whatever the comparator
    says.
    """
    agent = current_agent()
    length = len(items)
    source, target = items, items[:]
    width = 1
    while width < length:
        agent.charge(length >> 6)
        for low in range(0, length, 2 * width):
            middle = min(low + width, length)
            high = min(low + 2 * width, length)
            i, j, k = low, middle, low
            while i < middle and j < high:
                if (yield _compare(source[j], source[i], comparator)) < 0:
                    target[k] = source[j]
                    j += 1
                else:
                    target[k] = source[i]
                    i += 1
                k += 1
            target[k:high] = source[i:middle] if i < middle else source[j:high]
        source, target = target, source
        width *= 2
    return source


def _sorted_values(obj: Any, length: int, comparator: Any, holes: bool) -> Any:
    """``SortIndexedProperties`` (``sec-sortindexedproperties``); ``holes`` is
    whether to read through them.
    """
    items = []
    for k in range(length):
        key = str(k)
        if holes or (yield operations.has_property(obj, key)):
            items.append((yield operations.get(obj, key)))
    if comparator is Undefined:
        # With primitives only, no script can see the comparisons, so sort
        # their strings at once.
        defined = [value for value in items if value is not Undefined]
        current_agent().charge(len(defined))
        strings = [_primitive_string(value) for value in defined]
        if None not in strings:
            order = sorted(range(len(defined)), key=strings.__getitem__)
            result = [defined[i] for i in order]
            return result + [Undefined] * (len(items) - len(defined))
    return (yield _merge_sort(items, comparator))


def _comparator(args: list[Any]) -> Any:
    comparator = arg(args, 0)
    if comparator is not Undefined and not comparison.is_callable(comparator):
        raise throw_type_error("The comparison function must be a function")
    return comparator


def sort(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-array.prototype.sort``."""
    comparator = _comparator(args)
    obj, length = yield _array_like(this)
    if length <= 1:
        return obj
    items = yield _sorted_values(obj, length, comparator, False)
    for index, value in enumerate(items):
        yield operations.set(obj, str(index), value)
    for index in range(len(items), length):
        yield operations.delete_property_or_throw(obj, str(index))
    return obj


# The methods that copy


def _fill_new(array: Any, values_: list[Any]) -> Any:
    for index, value in enumerate(values_):
        yield operations.create_data_property_or_throw(array, str(index), value)
    return array


def to_sorted(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-array.prototype.tosorted``."""
    comparator = _comparator(args)
    obj, length = yield _array_like(this)
    array = array_create(length)
    items = yield _sorted_values(obj, length, comparator, True)
    return (yield _fill_new(array, items))


def to_reversed(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-array.prototype.toreversed``."""
    obj, length = yield _array_like(this)
    array = array_create(length)
    for k in range(length):
        value = yield operations.get(obj, str(length - k - 1))
        yield operations.create_data_property_or_throw(array, str(k), value)
    return array


def to_spliced(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-array.prototype.tospliced``."""
    obj, length = yield _array_like(this)
    start, deleted, new_length = yield _splice_counts(args, length)
    array = array_create(new_length)
    index = 0
    for index in range(start):
        value = yield operations.get(obj, str(index))
        yield operations.create_data_property_or_throw(array, str(index), value)
    index = start
    for item in args[2:]:
        yield operations.create_data_property_or_throw(array, str(index), item)
        index += 1
    for k in range(start + deleted, length):
        value = yield operations.get(obj, str(k))
        yield operations.create_data_property_or_throw(array, str(index), value)
        index += 1
    return array


def with_(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-array.prototype.with``."""
    obj, length = yield _array_like(this)
    position = yield conversions.to_integer_or_infinity(arg(args, 0))
    if position < 0:
        position += length
    if not 0 <= position < length:
        raise throw_range_error("Invalid index")
    array = array_create(length)
    for k in range(length):
        if k == position:
            value = arg(args, 1)
        else:
            value = yield operations.get(obj, str(k))
        yield operations.create_data_property_or_throw(array, str(k), value)
    return array


#: The names of ``Array.prototype[@@unscopables]``.
_UNSCOPABLE = (
    "at",
    "copyWithin",
    "entries",
    "fill",
    "find",
    "findIndex",
    "findLast",
    "findLastIndex",
    "flat",
    "flatMap",
    "includes",
    "keys",
    "toReversed",
    "toSorted",
    "toSpliced",
    "values",
)


def install(realm: Any) -> None:
    intrinsics = realm.intrinsics
    prototype = intrinsics["%Array.prototype%"]
    array = constructor(realm, "Array", array_constructor, 1, prototype)
    getter(realm, array, SPECIES, species)
    method(realm, array, "from", array_from, 1)
    method(realm, array, "isArray", is_array, 1)
    method(realm, array, "of", of, 0)
    for name, behaviour, length in (
        ("at", at, 1),
        ("concat", concat, 1),
        ("copyWithin", copy_within, 2),
        ("entries", entries, 0),
        ("every", every, 1),
        ("fill", fill, 1),
        ("filter", array_filter, 1),
        ("find", find, 1),
        ("findIndex", find_index, 1),
        ("findLast", find_last, 1),
        ("findLastIndex", find_last_index, 1),
        ("flat", flat, 0),
        ("flatMap", flat_map, 1),
        ("forEach", for_each, 1),
        ("includes", includes, 1),
        ("indexOf", index_of, 1),
        ("join", join, 1),
        ("keys", keys, 0),
        ("lastIndexOf", last_index_of, 1),
        ("map", array_map, 1),
        ("pop", pop, 0),
        ("push", push, 1),
        ("reduce", reduce, 1),
        ("reduceRight", reduce_right, 1),
        ("reverse", reverse, 0),
        ("shift", shift, 0),
        ("slice", array_slice, 2),
        ("some", some, 1),
        ("sort", sort, 1),
        ("splice", splice, 2),
        ("toLocaleString", to_locale_string, 0),
        ("toReversed", to_reversed, 0),
        ("toSorted", to_sorted, 1),
        ("toSpliced", to_spliced, 2),
        ("toString", to_string, 0),
        ("unshift", unshift, 1),
        ("with", with_, 2),
    ):
        method(realm, prototype, name, behaviour, length)
    function = method(realm, prototype, "values", values, 0)
    prototype.define_hidden(ITERATOR, function)
    intrinsics["%Array.prototype.values%"] = function
    unscopables = JSObject(Null)
    for name in _UNSCOPABLE:
        unscopables.properties[name] = PropertyDescriptor(True, True, True, True)
    prototype.properties[UNSCOPABLES] = PropertyDescriptor(
        unscopables, False, False, True
    )

    iterator_prototype = JSObject(intrinsics["%Object.prototype%"])
    method(realm, iterator_prototype, ITERATOR, iterator_self, 0)
    intrinsics["%IteratorPrototype%"] = iterator_prototype
    array_iterator = JSObject(iterator_prototype)
    method(realm, array_iterator, "next", iterator_next, 0)
    array_iterator.properties[TO_STRING_TAG] = PropertyDescriptor(
        "Array Iterator", False, False, True
    )
    intrinsics["%ArrayIteratorPrototype%"] = array_iterator
