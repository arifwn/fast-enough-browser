"""Set objects (``sec-set-objects``); the entries are kept in ``map.py``'s
:class:`~.map.Table`.
"""

from __future__ import annotations

import math
from typing import Any

from fastenough.js.api.values import Null, Undefined
from fastenough.js.python.runtime import comparison, conversions, operations
from fastenough.js.python.runtime.completion import JSThrow
from fastenough.js.python.runtime.descriptors import PropertyDescriptor
from fastenough.js.python.runtime.errors import throw_range_error, throw_type_error
from fastenough.js.python.runtime.functions import arg
from fastenough.js.python.runtime.objects import JSObject
from fastenough.js.python.runtime.surrounding import current_agent, current_realm
from fastenough.js.python.runtime.symbols import ITERATOR, SPECIES, TO_STRING_TAG

from ._install import constructor, getter, method
from .map import Table

__all__ = ["SetObject"]


class SetObject(JSObject):
    """An object with ``[[SetData]]``."""

    __slots__ = ("table",)

    def __init__(self, prototype: Any, table: Table | None = None) -> None:
        super().__init__(prototype)
        self.table = Table() if table is None else table


class SetIterator(JSObject):
    """A ``%SetIteratorPrototype%`` instance; ``table`` is ``None`` when done."""

    __slots__ = ("cursor", "pairs", "table")

    def __init__(self, prototype: Any, table: Table, pairs: bool) -> None:
        super().__init__(prototype)
        self.table: Table | None = table
        self.cursor = table.cursor()
        self.pairs = pairs


def set_constructor(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-set-iterable``."""
    if new_target is Undefined:
        raise throw_type_error("Constructor Set requires 'new'")
    prototype = yield operations.get_prototype_from_constructor(
        new_target, "%Set.prototype%"
    )
    obj = SetObject(prototype)
    iterable = arg(args, 0)
    if iterable is Undefined or iterable is Null:
        return obj
    adder = yield operations.get(obj, "add")
    if not comparison.is_callable(adder):
        raise throw_type_error("Set.prototype.add is not a function")
    record = yield operations.get_iterator(iterable)
    while (value := (yield operations.iterator_step_value(record))) is not None:
        try:
            yield operations.call(adder, obj, [value])
        except JSThrow as error:
            thrown = error
        else:
            continue
        yield operations.iterator_close(record, thrown)
    return obj


def species(this: Any, args: list[Any], new_target: Any) -> Any:
    """``get Set [ %Symbol.species% ]``."""
    return this


def _set(value: Any) -> SetObject:
    if not isinstance(value, SetObject):
        raise throw_type_error("Not a Set")
    return value


def add(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-set.prototype.add``."""
    _set(this).table.set(arg(args, 0))
    return this


def clear(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-set.prototype.clear``."""
    _set(this).table.clear()
    return Undefined


def delete(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-set.prototype.delete``."""
    return _set(this).table.delete(arg(args, 0))


def has(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-set.prototype.has``."""
    return _set(this).table.has(arg(args, 0))


def size(this: Any, args: list[Any], new_target: Any) -> Any:
    """``get Set.prototype.size``."""
    return float(len(_set(this).table))


def for_each(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-set.prototype.foreach``."""
    table = _set(this).table
    callback = arg(args, 0)
    if not comparison.is_callable(callback):
        raise throw_type_error("Callback is not a function")
    cursor = table.cursor()
    while (entry := table.next_entry(cursor)) is not None:
        yield operations.call(callback, arg(args, 1), [entry[0], entry[0], this])
    return Undefined


def _iterator(value: Any, pairs: bool) -> SetIterator:
    """``CreateSetIterator`` (``sec-createsetiterator``)."""
    table = _set(value).table
    prototype = current_realm().intrinsics["%SetIteratorPrototype%"]
    return SetIterator(prototype, table, pairs)


def entries(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-set.prototype.entries``."""
    return _iterator(this, True)


def values(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-set.prototype.values``."""
    return _iterator(this, False)


def iterator_next(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-%setiteratorprototype%.next``."""
    if not isinstance(this, SetIterator):
        raise throw_type_error("Not a Set Iterator")
    table = this.table
    entry = None if table is None else table.next_entry(this.cursor)
    if entry is None:
        this.table = None
        if table is not None:
            table.cursors.discard(this.cursor)
        return (yield operations.create_iter_result_object(Undefined, True))
    value = entry[0]
    if this.pairs:
        value = operations.create_array_from_list([value, value])
    return (yield operations.create_iter_result_object(value, False))


# The set methods


class _SetRecord:
    """A Set Record (``sec-set-records``) of another set-like object."""

    __slots__ = ("has", "keys", "object", "size")

    def __init__(self, obj: Any, size: float, has: Any, keys: Any) -> None:
        self.object = obj
        self.size = size
        self.has = has
        self.keys = keys


def _set_record(obj: Any) -> Any:
    """``GetSetRecord`` (``sec-getsetrecord``)."""
    if not isinstance(obj, JSObject):
        raise throw_type_error("The argument must be a set-like object")
    number = yield conversions.to_number((yield operations.get(obj, "size")))
    if math.isnan(number):
        raise throw_type_error("The size of the argument is not a number")
    size = yield conversions.to_integer_or_infinity(number)
    if size < 0:
        raise throw_range_error("The size of the argument is negative")
    functions = []
    for name in ("has", "keys"):
        function = yield operations.get(obj, name)
        if not comparison.is_callable(function):
            raise throw_type_error(f"The argument has no {name} method")
        functions.append(function)
    return _SetRecord(obj, size, *functions)


def _keys_iterator(other: _SetRecord) -> Any:
    """``GetIteratorFromMethod`` of the other set's ``keys``."""
    iterator = yield operations.call(other.keys, other.object)
    if not isinstance(iterator, JSObject):
        raise throw_type_error("keys did not return an object")
    next_method = yield operations.get(iterator, "next")
    return operations.IteratorRecord(iterator, next_method)


def _in_other(other: _SetRecord, value: Any) -> Any:
    found = yield operations.call(other.has, other.object, [value])
    return conversions.to_boolean(found)


def _new_set(table: Table) -> SetObject:
    current_agent().charge(len(table) >> 6)  # the copy of this set
    return SetObject(current_realm().intrinsics["%Set.prototype%"], table)


def union(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-set.prototype.union``."""
    table = _set(this).table
    other = yield _set_record(arg(args, 0))
    record = yield _keys_iterator(other)
    result = table.copy()
    while (value := (yield operations.iterator_step_value(record))) is not None:
        result.set(value)
    return _new_set(result)


def intersection(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-set.prototype.intersection``."""
    table = _set(this).table
    other = yield _set_record(arg(args, 0))
    result = Table()
    if len(table) <= other.size:
        cursor = table.cursor()
        while (entry := table.next_entry(cursor)) is not None:
            if (yield _in_other(other, entry[0])):
                result.set(entry[0])
    else:
        record = yield _keys_iterator(other)
        while (value := (yield operations.iterator_step_value(record))) is not None:
            if table.has(value):
                result.set(value)
    return _new_set(result)


def difference(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-set.prototype.difference``."""
    table = _set(this).table
    other = yield _set_record(arg(args, 0))
    result = table.copy()
    if len(table) <= other.size:
        # A snapshot: ``has`` can change this set, but not the result.
        snapshot = table.copy()
        cursor = snapshot.cursor()
        while (entry := snapshot.next_entry(cursor)) is not None:
            if (yield _in_other(other, entry[0])):
                result.delete(entry[0])
    else:
        record = yield _keys_iterator(other)
        while (value := (yield operations.iterator_step_value(record))) is not None:
            result.delete(value)
    return _new_set(result)


def symmetric_difference(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-set.prototype.symmetricdifference``."""
    table = _set(this).table
    other = yield _set_record(arg(args, 0))
    record = yield _keys_iterator(other)
    result = table.copy()
    while (value := (yield operations.iterator_step_value(record))) is not None:
        if table.has(value):
            result.delete(value)
        elif not result.has(value):
            result.set(value)
    return _new_set(result)


def is_subset_of(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-set.prototype.issubsetof``."""
    table = _set(this).table
    other = yield _set_record(arg(args, 0))
    if len(table) > other.size:
        return False
    cursor = table.cursor()
    while (entry := table.next_entry(cursor)) is not None:
        if not (yield _in_other(other, entry[0])):
            return False
    return True


def is_superset_of(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-set.prototype.issupersetof``."""
    table = _set(this).table
    other = yield _set_record(arg(args, 0))
    if len(table) < other.size:
        return False
    record = yield _keys_iterator(other)
    while (value := (yield operations.iterator_step_value(record))) is not None:
        if not table.has(value):
            yield operations.iterator_close(record)
            return False
    return True


def is_disjoint_from(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-set.prototype.isdisjointfrom``."""
    table = _set(this).table
    other = yield _set_record(arg(args, 0))
    if len(table) <= other.size:
        cursor = table.cursor()
        while (entry := table.next_entry(cursor)) is not None:
            if (yield _in_other(other, entry[0])):
                return False
    else:
        record = yield _keys_iterator(other)
        while (value := (yield operations.iterator_step_value(record))) is not None:
            if table.has(value):
                yield operations.iterator_close(record)
                return False
    return True


def install(realm: Any) -> None:
    intrinsics = realm.intrinsics
    prototype = JSObject(intrinsics["%Object.prototype%"])
    intrinsics["%Set.prototype%"] = prototype
    function = constructor(realm, "Set", set_constructor, 0, prototype)
    getter(realm, function, SPECIES, species)
    for name, behaviour, length in (
        ("add", add, 1),
        ("clear", clear, 0),
        ("delete", delete, 1),
        ("difference", difference, 1),
        ("entries", entries, 0),
        ("forEach", for_each, 1),
        ("has", has, 1),
        ("intersection", intersection, 1),
        ("isDisjointFrom", is_disjoint_from, 1),
        ("isSubsetOf", is_subset_of, 1),
        ("isSupersetOf", is_superset_of, 1),
        ("symmetricDifference", symmetric_difference, 1),
        ("union", union, 1),
    ):
        method(realm, prototype, name, behaviour, length)
    function = method(realm, prototype, "values", values, 0)
    prototype.define_hidden("keys", function)
    prototype.define_hidden(ITERATOR, function)
    getter(realm, prototype, "size", size)
    prototype.properties[TO_STRING_TAG] = PropertyDescriptor("Set", False, False, True)

    iterator = JSObject(intrinsics["%IteratorPrototype%"])
    method(realm, iterator, "next", iterator_next, 0)
    iterator.properties[TO_STRING_TAG] = PropertyDescriptor(
        "Set Iterator", False, False, True
    )
    intrinsics["%SetIteratorPrototype%"] = iterator
