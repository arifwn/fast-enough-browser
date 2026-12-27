"""Map objects (``sec-map-objects``), and the list that ``Map`` and ``Set``
keep their entries in.

:class:`Table` is the specification's ``[[MapData]]``: parallel lists of keys
and values in insertion order, where a deleted entry leaves a hole, so that an
iteration in progress keeps its place; a dict finds a key's position. Holes are
squeezed out once they outnumber the entries, and every live :class:`Cursor`
is moved with them.
"""

from __future__ import annotations

import bisect
import math
import weakref
from typing import Any

from fastenough.js.api.values import BigInt, Null, Undefined
from fastenough.js.python.runtime import comparison, operations
from fastenough.js.python.runtime.completion import JSThrow
from fastenough.js.python.runtime.descriptors import PropertyDescriptor
from fastenough.js.python.runtime.errors import throw_type_error
from fastenough.js.python.runtime.functions import arg
from fastenough.js.python.runtime.objects import JSObject
from fastenough.js.python.runtime.surrounding import current_agent, current_realm
from fastenough.js.python.runtime.symbols import ITERATOR, SPECIES, TO_STRING_TAG

from ._install import constructor, getter, method

__all__ = ["Cursor", "MapObject", "Table", "add_entries_from_iterable"]

_HOLE = object()
_NAN = object()


def _lookup_key(value: Any) -> Any:
    """What stands for ``value`` in a dict, so that two values are one key
    exactly when ``SameValueZero`` holds.
    """
    kind = type(value)
    if kind is float:
        return _NAN if math.isnan(value) else value  # -0.0 == 0.0 already
    if kind is bool or kind is BigInt:
        return (kind, int(value))  # not the Numbers 1.0 and 0.0
    return value  # strings, and symbols and objects by identity


def canonicalize(value: Any) -> Any:
    """``CanonicalizeKeyedCollectionKey``: ``-0`` becomes ``+0``."""
    return 0.0 if type(value) is float and value == 0 else value


class Cursor:
    """The position of one iteration over a :class:`Table`."""

    __slots__ = ("__weakref__", "index")

    def __init__(self) -> None:
        self.index = 0


class Table:
    """The entries of a Map or a Set (a Set's values are ``None``)."""

    __slots__ = ("cursors", "holes", "index", "keys", "values")

    def __init__(self) -> None:
        self.keys: list[Any] = []
        self.values: list[Any] = []
        self.index: dict[Any, int] = {}
        self.holes = 0
        self.cursors: weakref.WeakSet[Cursor] = weakref.WeakSet()

    def __len__(self) -> int:
        return len(self.index)

    def has(self, key: Any) -> bool:
        return _lookup_key(key) in self.index

    def get(self, key: Any) -> Any:
        position = self.index.get(_lookup_key(key))
        return Undefined if position is None else self.values[position]

    def set(self, key: Any, value: Any = None) -> None:
        lookup = _lookup_key(key)
        position = self.index.get(lookup)
        if position is None:
            self.index[lookup] = len(self.keys)
            self.keys.append(canonicalize(key))
            self.values.append(value)
        else:
            self.values[position] = value

    def delete(self, key: Any) -> bool:
        position = self.index.pop(_lookup_key(key), None)
        if position is None:
            return False
        self.keys[position] = _HOLE
        self.values[position] = None
        self.holes += 1
        # Only when there are more holes than entries and cursors to move, so
        # that the cost is constant per deletion.
        if self.holes > max(8, len(self.index), len(self.cursors)):
            self._compact()
        return True

    def clear(self) -> None:
        # Charged first: a termination here leaves the table as it was.
        current_agent().charge(len(self.cursors) >> 6)
        self.keys, self.values, self.index, self.holes = [], [], {}, 0
        for cursor in self.cursors:
            cursor.index = 0

    def _compact(self) -> None:
        holes = [i for i, key in enumerate(self.keys) if key is _HOLE]
        for cursor in self.cursors:
            cursor.index -= bisect.bisect_left(holes, cursor.index)
        live = [i for i, key in enumerate(self.keys) if key is not _HOLE]
        self.keys = [self.keys[i] for i in live]
        self.values = [self.values[i] for i in live]
        self.index = {_lookup_key(key): i for i, key in enumerate(self.keys)}
        self.holes = 0

    def copy(self) -> Table:
        other = Table()
        other.keys, other.values = self.keys.copy(), self.values.copy()
        other.index, other.holes = self.index.copy(), self.holes
        return other

    def cursor(self) -> Cursor:
        cursor = Cursor()
        self.cursors.add(cursor)
        return cursor

    def next_entry(self, cursor: Cursor) -> tuple[Any, Any] | None:
        """The next entry from ``cursor``, or ``None`` at the end. Entries
        added later are found by a later call.
        """
        keys = self.keys
        position = start = cursor.index
        length = len(keys)
        while position < length and keys[position] is _HOLE:
            position += 1
        if position - start >= 1000:
            current_agent().charge(position - start)
        if position >= length:
            cursor.index = position
            return None
        cursor.index = position + 1
        return keys[position], self.values[position]


class MapObject(JSObject):
    """An object with ``[[MapData]]``."""

    __slots__ = ("table",)

    def __init__(self, prototype: Any) -> None:
        super().__init__(prototype)
        self.table = Table()


class MapIterator(JSObject):
    """A ``%MapIteratorPrototype%`` instance; ``table`` is ``None`` when done."""

    __slots__ = ("cursor", "kind", "table")

    def __init__(self, prototype: Any, table: Table, kind: str) -> None:
        super().__init__(prototype)
        self.table: Table | None = table
        self.cursor = table.cursor()
        self.kind = kind


def add_entries_from_iterable(target: Any, iterable: Any, adder: Any) -> Any:
    """``AddEntriesFromIterable`` (``sec-add-entries-from-iterable``)."""
    record = yield operations.get_iterator(iterable)
    while (item := (yield operations.iterator_step_value(record))) is not None:
        try:
            if not isinstance(item, JSObject):
                raise throw_type_error("Iterator value is not an entry object")
            key = yield operations.get(item, "0")
            value = yield operations.get(item, "1")
            yield operations.call(adder, target, [key, value])
        except JSThrow as error:
            thrown = error
        else:
            continue
        yield operations.iterator_close(record, thrown)
    return target


def map_constructor(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-map-iterable``."""
    if new_target is Undefined:
        raise throw_type_error("Constructor Map requires 'new'")
    prototype = yield operations.get_prototype_from_constructor(
        new_target, "%Map.prototype%"
    )
    obj = MapObject(prototype)
    iterable = arg(args, 0)
    if iterable is Undefined or iterable is Null:
        return obj
    adder = yield operations.get(obj, "set")
    if not comparison.is_callable(adder):
        raise throw_type_error("Map.prototype.set is not a function")
    return (yield add_entries_from_iterable(obj, iterable, adder))


def group_by(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-map.groupby``, with ``GroupBy`` for a collection."""
    items = operations.require_object_coercible(arg(args, 0))
    callback = arg(args, 1)
    if not comparison.is_callable(callback):
        raise throw_type_error("Callback is not a function")
    record = yield operations.get_iterator(items)
    groups = Table()
    k = 0
    while (value := (yield operations.iterator_step_value(record))) is not None:
        try:
            key = yield operations.call(callback, Undefined, [value, float(k)])
        except JSThrow as error:
            thrown = error
        else:
            if groups.has(key):
                groups.get(key).append(value)
            else:
                groups.set(key, [value])
            k += 1
            continue
        yield operations.iterator_close(record, thrown)
    result = MapObject(current_realm().intrinsics["%Map.prototype%"])
    for key, elements in zip(groups.keys, groups.values, strict=True):
        result.table.set(key, operations.create_array_from_list(elements))
    return result


def species(this: Any, args: list[Any], new_target: Any) -> Any:
    """``get Map [ %Symbol.species% ]``."""
    return this


def _map(value: Any) -> MapObject:
    if not isinstance(value, MapObject):
        raise throw_type_error("Not a Map")
    return value


def clear(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-map.prototype.clear``."""
    _map(this).table.clear()
    return Undefined


def delete(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-map.prototype.delete``."""
    return _map(this).table.delete(arg(args, 0))


def for_each(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-map.prototype.foreach``."""
    table = _map(this).table
    callback = arg(args, 0)
    if not comparison.is_callable(callback):
        raise throw_type_error("Callback is not a function")
    cursor = table.cursor()
    while (entry := table.next_entry(cursor)) is not None:
        yield operations.call(callback, arg(args, 1), [entry[1], entry[0], this])
    return Undefined


def get(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-map.prototype.get``."""
    return _map(this).table.get(arg(args, 0))


def has(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-map.prototype.has``."""
    return _map(this).table.has(arg(args, 0))


def set_entry(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-map.prototype.set``."""
    _map(this).table.set(arg(args, 0), arg(args, 1))
    return this


def size(this: Any, args: list[Any], new_target: Any) -> Any:
    """``get Map.prototype.size``."""
    return float(len(_map(this).table))


def _iterator(value: Any, kind: str) -> MapIterator:
    """``CreateMapIterator`` (``sec-createmapiterator``)."""
    table = _map(value).table
    prototype = current_realm().intrinsics["%MapIteratorPrototype%"]
    return MapIterator(prototype, table, kind)


def entries(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-map.prototype.entries``."""
    return _iterator(this, "key+value")


def keys(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-map.prototype.keys``."""
    return _iterator(this, "key")


def values(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-map.prototype.values``."""
    return _iterator(this, "value")


def iterator_next(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-%mapiteratorprototype%.next``."""
    if not isinstance(this, MapIterator):
        raise throw_type_error("Not a Map Iterator")
    table = this.table
    entry = None if table is None else table.next_entry(this.cursor)
    if entry is None:
        this.table = None
        if table is not None:
            table.cursors.discard(this.cursor)
        return (yield operations.create_iter_result_object(Undefined, True))
    key, value = entry
    if this.kind == "key":
        result = key
    elif this.kind == "value":
        result = value
    else:
        result = operations.create_array_from_list([key, value])
    return (yield operations.create_iter_result_object(result, False))


def install(realm: Any) -> None:
    intrinsics = realm.intrinsics
    prototype = JSObject(intrinsics["%Object.prototype%"])
    intrinsics["%Map.prototype%"] = prototype
    function = constructor(realm, "Map", map_constructor, 0, prototype)
    method(realm, function, "groupBy", group_by, 2)
    getter(realm, function, SPECIES, species)
    for name, behaviour, length in (
        ("clear", clear, 0),
        ("delete", delete, 1),
        ("forEach", for_each, 1),
        ("get", get, 1),
        ("has", has, 1),
        ("keys", keys, 0),
        ("set", set_entry, 2),
        ("values", values, 0),
    ):
        method(realm, prototype, name, behaviour, length)
    prototype.define_hidden(ITERATOR, method(realm, prototype, "entries", entries, 0))
    getter(realm, prototype, "size", size)
    prototype.properties[TO_STRING_TAG] = PropertyDescriptor("Map", False, False, True)

    iterator = JSObject(intrinsics["%IteratorPrototype%"])
    method(realm, iterator, "next", iterator_next, 0)
    iterator.properties[TO_STRING_TAG] = PropertyDescriptor(
        "Map Iterator", False, False, True
    )
    intrinsics["%MapIteratorPrototype%"] = iterator
