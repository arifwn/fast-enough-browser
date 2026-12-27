"""``Array``, ``Array.prototype`` and array iterators (``sec-array-objects``).

Every loop calls an internal method of the array in each turn, so the step
budget and ``interrupt()`` reach it however long the array claims to be.
"""

from __future__ import annotations

from typing import Any

from fastenough.js.api.values import Null, Undefined
from fastenough.js.python.runtime import comparison, conversions, operations
from fastenough.js.python.runtime.descriptors import PropertyDescriptor
from fastenough.js.python.runtime.errors import throw_range_error, throw_type_error
from fastenough.js.python.runtime.exotics import array_create
from fastenough.js.python.runtime.functions import active_function, arg
from fastenough.js.python.runtime.objects import JSObject
from fastenough.js.python.runtime.surrounding import current_realm
from fastenough.js.python.runtime.symbols import ITERATOR, SPECIES, TO_STRING_TAG

from ._install import constructor, getter, method

#: The longest string ``join`` makes, in code units.
MAX_STRING = 1 << 28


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


def join(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-array.prototype.join``."""
    obj, length = yield _array_like(this)
    separator = arg(args, 0)
    separator = (
        "," if separator is Undefined else (yield conversions.to_string(separator))
    )
    parts = []
    size = 0
    for k in range(length):
        element = yield operations.get(obj, str(k))
        part = separator if k else ""
        if element is not Undefined and element is not Null:
            part += yield conversions.to_string(element)
        size += len(part)
        if size > MAX_STRING:
            raise throw_range_error("Invalid string length")
        parts.append(part)
    return "".join(parts)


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
    """An iterator over an array-like (``sec-createarrayiterator``), for
    values only.
    """

    __slots__ = ("iterated", "next_index")

    def __init__(self, prototype: Any, iterated: Any) -> None:
        super().__init__(prototype)
        self.iterated = iterated
        self.next_index = 0


def values(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-array.prototype.values``."""
    prototype = current_realm().intrinsics["%ArrayIteratorPrototype%"]
    return ArrayIterator(prototype, conversions.to_object(this))


def _iter_result(value: Any, done: bool) -> Any:
    """``CreateIteratorResultObject``."""
    result = JSObject(current_realm().intrinsics["%Object.prototype%"])
    yield operations.create_data_property(result, "value", value)
    yield operations.create_data_property(result, "done", done)
    return result


def iterator_next(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-%arrayiteratorprototype%.next``."""
    if not isinstance(this, ArrayIterator):
        raise throw_type_error("Not an array iterator")
    array = this.iterated
    if array is None:
        return (yield _iter_result(Undefined, True))
    index = this.next_index
    if index >= (yield operations.length_of_array_like(array)):
        this.iterated = None
        return (yield _iter_result(Undefined, True))
    this.next_index = index + 1
    value = yield operations.get(array, str(index))
    return (yield _iter_result(value, False))


def iterator_self(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-%iteratorprototype%-%symbol.iterator%``."""
    return this


def install(realm: Any) -> None:
    intrinsics = realm.intrinsics
    prototype = intrinsics["%Array.prototype%"]
    array = constructor(realm, "Array", array_constructor, 1, prototype)
    getter(realm, array, SPECIES, species)
    method(realm, array, "isArray", is_array, 1)
    method(realm, array, "of", of, 0)
    for name, behaviour, length in (
        ("filter", array_filter, 1),
        ("forEach", for_each, 1),
        ("includes", includes, 1),
        ("indexOf", index_of, 1),
        ("join", join, 1),
        ("map", array_map, 1),
        ("pop", pop, 0),
        ("push", push, 1),
        ("slice", array_slice, 2),
        ("toString", to_string, 0),
    ):
        method(realm, prototype, name, behaviour, length)
    function = method(realm, prototype, "values", values, 0)
    prototype.define_hidden(ITERATOR, function)

    iterator_prototype = JSObject(intrinsics["%Object.prototype%"])
    method(realm, iterator_prototype, ITERATOR, iterator_self, 0)
    intrinsics["%IteratorPrototype%"] = iterator_prototype
    array_iterator = JSObject(iterator_prototype)
    method(realm, array_iterator, "next", iterator_next, 0)
    array_iterator.properties[TO_STRING_TAG] = PropertyDescriptor(
        "Array Iterator", False, False, True
    )
    intrinsics["%ArrayIteratorPrototype%"] = array_iterator
