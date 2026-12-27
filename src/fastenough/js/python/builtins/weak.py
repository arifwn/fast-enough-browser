"""WeakMap, WeakSet, WeakRef and FinalizationRegistry objects
(``sec-weakmap-objects``, ``sec-weakset-objects``, ``sec-weak-ref-objects``,
``sec-finalization-registry-objects``).

What the specification leaves open, and what is done here:

- A ``WeakMap`` or ``WeakSet`` drops an entry when Python collects its key.
  It is not an ephemeron table: a value that refers to its own key keeps it
  alive as long as the map. Symbols cannot be referenced weakly, so an entry
  under one stays.
- A ``WeakRef`` holds its target strongly, which is as if every job kept it
  alive for ever.
- A ``FinalizationRegistry`` never calls its cleanup callback. It keeps only
  the unregister tokens, for ``unregister``'s result, and those weakly.
"""

from __future__ import annotations

import weakref
from typing import Any

from fastenough.js.api.values import Null, Undefined
from fastenough.js.python.runtime import comparison, operations
from fastenough.js.python.runtime.completion import JSThrow
from fastenough.js.python.runtime.descriptors import PropertyDescriptor
from fastenough.js.python.runtime.errors import throw_type_error
from fastenough.js.python.runtime.functions import arg
from fastenough.js.python.runtime.objects import JSObject
from fastenough.js.python.runtime.surrounding import current_agent
from fastenough.js.python.runtime.symbols import TO_STRING_TAG, Symbol

from ._install import constructor, method
from .map import add_entries_from_iterable

__all__ = ["can_be_held_weakly"]


def can_be_held_weakly(value: Any) -> bool:
    """``CanBeHeldWeakly`` (``sec-canbeheldweakly``): objects, and symbols
    that ``Symbol.for`` did not register.
    """
    if isinstance(value, JSObject):
        return True
    if not isinstance(value, Symbol):
        return False
    registry = current_agent().symbol_registry
    return registry.get(value.description_units) is not value


class WeakTable:
    """Values by objects and symbols, the objects held weakly."""

    __slots__ = ("objects", "symbols")

    def __init__(self) -> None:
        self.objects: weakref.WeakKeyDictionary[Any, Any] = weakref.WeakKeyDictionary()
        self.symbols: dict[Any, Any] = {}

    def _for(self, key: Any) -> Any:
        """The dict that would hold ``key``, or ``None``."""
        if isinstance(key, JSObject):
            return self.objects
        return self.symbols if isinstance(key, Symbol) else None

    def has(self, key: Any) -> bool:
        table = self._for(key)
        return table is not None and key in table

    def get(self, key: Any) -> Any:
        table = self._for(key)
        return Undefined if table is None else table.get(key, Undefined)

    def set(self, key: Any, value: Any) -> None:
        """``key`` must be one that can be held weakly."""
        self._for(key)[key] = value

    def delete(self, key: Any) -> bool:
        table = self._for(key)
        if table is None or key not in table:
            return False
        del table[key]
        return True


class WeakMapObject(JSObject):
    __slots__ = ("table",)

    def __init__(self, prototype: Any) -> None:
        super().__init__(prototype)
        self.table = WeakTable()


class WeakSetObject(JSObject):
    __slots__ = ("table",)

    def __init__(self, prototype: Any) -> None:
        super().__init__(prototype)
        self.table = WeakTable()


class WeakRefObject(JSObject):
    __slots__ = ("target",)

    def __init__(self, prototype: Any, target: Any) -> None:
        super().__init__(prototype)
        self.target = target


class FinalizationRegistryObject(JSObject):
    __slots__ = ("cleanup", "tokens")

    def __init__(self, prototype: Any, cleanup: Any) -> None:
        super().__init__(prototype)
        self.cleanup = cleanup
        self.tokens = WeakTable()


def _require_new(new_target: Any, name: str) -> None:
    if new_target is Undefined:
        raise throw_type_error(f"Constructor {name} requires 'new'")


def _require(value: Any, kind: type, name: str) -> Any:
    if not isinstance(value, kind):
        raise throw_type_error(f"Not a {name}")
    return value


def _weak(value: Any, what: str) -> None:
    if not can_be_held_weakly(value):
        raise throw_type_error(f"Invalid value used {what}")


def weak_map_constructor(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-weakmap-iterable``."""
    _require_new(new_target, "WeakMap")
    prototype = yield operations.get_prototype_from_constructor(
        new_target, "%WeakMap.prototype%"
    )
    obj = WeakMapObject(prototype)
    iterable = arg(args, 0)
    if iterable is Undefined or iterable is Null:
        return obj
    adder = yield operations.get(obj, "set")
    if not comparison.is_callable(adder):
        raise throw_type_error("WeakMap.prototype.set is not a function")
    return (yield add_entries_from_iterable(obj, iterable, adder))


def weak_map_delete(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-weakmap.prototype.delete``."""
    return _require(this, WeakMapObject, "WeakMap").table.delete(arg(args, 0))


def weak_map_get(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-weakmap.prototype.get``."""
    return _require(this, WeakMapObject, "WeakMap").table.get(arg(args, 0))


def weak_map_has(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-weakmap.prototype.has``."""
    return _require(this, WeakMapObject, "WeakMap").table.has(arg(args, 0))


def weak_map_set(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-weakmap.prototype.set``."""
    table = _require(this, WeakMapObject, "WeakMap").table
    key = arg(args, 0)
    _weak(key, "as weak map key")
    table.set(key, arg(args, 1))
    return this


def weak_set_constructor(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-weakset-iterable``."""
    _require_new(new_target, "WeakSet")
    prototype = yield operations.get_prototype_from_constructor(
        new_target, "%WeakSet.prototype%"
    )
    obj = WeakSetObject(prototype)
    iterable = arg(args, 0)
    if iterable is Undefined or iterable is Null:
        return obj
    adder = yield operations.get(obj, "add")
    if not comparison.is_callable(adder):
        raise throw_type_error("WeakSet.prototype.add is not a function")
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


def weak_set_add(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-weakset.prototype.add``."""
    table = _require(this, WeakSetObject, "WeakSet").table
    value = arg(args, 0)
    _weak(value, "in weak set")
    table.set(value, True)
    return this


def weak_set_delete(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-weakset.prototype.delete``."""
    return _require(this, WeakSetObject, "WeakSet").table.delete(arg(args, 0))


def weak_set_has(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-weakset.prototype.has``."""
    return _require(this, WeakSetObject, "WeakSet").table.has(arg(args, 0))


def weak_ref_constructor(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-weak-ref-target``."""
    _require_new(new_target, "WeakRef")
    target = arg(args, 0)
    _weak(target, "as weak reference target")
    prototype = yield operations.get_prototype_from_constructor(
        new_target, "%WeakRef.prototype%"
    )
    return WeakRefObject(prototype, target)


def deref(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-weak-ref.prototype.deref``."""
    return _require(this, WeakRefObject, "WeakRef").target


def registry_constructor(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-finalization-registry-cleanup-callback``."""
    _require_new(new_target, "FinalizationRegistry")
    cleanup = arg(args, 0)
    if not comparison.is_callable(cleanup):
        raise throw_type_error("The cleanup callback must be a function")
    prototype = yield operations.get_prototype_from_constructor(
        new_target, "%FinalizationRegistry.prototype%"
    )
    return FinalizationRegistryObject(prototype, cleanup)


def register(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-finalization-registry.prototype.register``."""
    registry = _require(this, FinalizationRegistryObject, "FinalizationRegistry")
    target, held, token = arg(args, 0), arg(args, 1), arg(args, 2)
    _weak(target, "as finalization target")
    if comparison.same_value(target, held):
        raise throw_type_error("target and holdings must not be the same")
    if token is not Undefined:
        _weak(token, "as unregister token")
        registry.tokens.set(token, True)
    return Undefined


def unregister(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-finalization-registry.prototype.unregister``."""
    registry = _require(this, FinalizationRegistryObject, "FinalizationRegistry")
    token = arg(args, 0)
    _weak(token, "as unregister token")
    return registry.tokens.delete(token)


def _family(realm: Any, name: str, behaviour: Any, length: int, methods: tuple) -> None:
    prototype = JSObject(realm.intrinsics["%Object.prototype%"])
    realm.intrinsics[f"%{name}.prototype%"] = prototype
    constructor(realm, name, behaviour, length, prototype)
    for key, function, count in methods:
        method(realm, prototype, key, function, count)
    prototype.properties[TO_STRING_TAG] = PropertyDescriptor(name, False, False, True)


def install(realm: Any) -> None:
    _family(
        realm,
        "WeakMap",
        weak_map_constructor,
        0,
        (
            ("delete", weak_map_delete, 1),
            ("get", weak_map_get, 1),
            ("has", weak_map_has, 1),
            ("set", weak_map_set, 2),
        ),
    )
    _family(
        realm,
        "WeakSet",
        weak_set_constructor,
        0,
        (
            ("add", weak_set_add, 1),
            ("delete", weak_set_delete, 1),
            ("has", weak_set_has, 1),
        ),
    )
    _family(realm, "WeakRef", weak_ref_constructor, 1, (("deref", deref, 0),))
    _family(
        realm,
        "FinalizationRegistry",
        registry_constructor,
        1,
        (("register", register, 2), ("unregister", unregister, 1)),
    )
