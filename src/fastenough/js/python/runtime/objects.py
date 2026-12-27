"""Ordinary objects (``sec-ordinary-object-internal-methods-and-internal-slots``).

The methods of :class:`JSObject` are the internal methods. Each is a
generator (or returns one), because an exotic object's version can run JS; the
driver calls it: ``value = yield obj.get(key, receiver)``. A property key is an
engine string or a :class:`~.symbols.Symbol`; a property is only ever looked up
in ``properties``, never as a Python attribute (ADR 0040, security rule 1).

``prototype`` is a :class:`JSObject` or ``Null``.

``call`` and ``construct`` are ``None`` on objects that are not functions or
not constructors.
"""

from __future__ import annotations

from collections.abc import Generator
from typing import Any

from fastenough.js.api.values import Null, Undefined

from .descriptors import PropertyDescriptor, validate_and_apply_property_descriptor

__all__ = [
    "ErrorObject",
    "ImmutablePrototypeObject",
    "JSObject",
    "array_index",
    "ordinary_object_create",
    "ordinary_own_property_keys",
]

Internal = Generator[Any, Any, Any]


def array_index(key: Any) -> int | None:
    """The array index ``key`` is (``sec-array-index``), or ``None``."""
    if type(key) is not str or not 0 < len(key) <= 10:
        return None
    if not (key.isascii() and key.isdigit()) or (key[0] == "0" and key != "0"):
        return None
    index = int(key)
    return index if index < 0xFFFFFFFF else None


class JSObject:
    """An ordinary object."""

    __slots__ = (
        "__weakref__",
        "extensible",
        "private_elements",
        "properties",
        "prototype",
    )
    builtin_tag = "Object"
    call: Any = None
    construct: Any = None

    def __init__(self, prototype: Any = Null) -> None:
        self.prototype = prototype
        self.properties: dict[Any, PropertyDescriptor] = {}
        self.extensible = True
        #: ``[[PrivateElements]]`` (``runtime/private.py``), once there are any.
        self.private_elements: dict[Any, Any] | None = None

    def define_hidden(self, key: Any, value: Any) -> None:
        """Set a writable, configurable, non-enumerable data property on a new
        object, as the built-ins' properties are. Only for objects no script
        has seen yet, or intrinsics being set up.
        """
        self.properties[key] = PropertyDescriptor(value, True, False, True)

    def get_prototype_of(self) -> Internal:
        """``[[GetPrototypeOf]]``."""
        yield from ()
        return self.prototype

    def set_prototype_of(self, prototype: Any) -> Internal:
        """``[[SetPrototypeOf]]`` (``OrdinarySetPrototypeOf``)."""
        yield from ()
        if prototype is self.prototype:
            return True
        if not self.extensible:
            return False
        parent = prototype
        while parent is not Null:
            if parent is self:
                return False
            if type(parent).get_prototype_of is not JSObject.get_prototype_of:
                break
            parent = parent.prototype
        self.prototype = prototype
        return True

    def is_extensible(self) -> Internal:
        """``[[IsExtensible]]``."""
        yield from ()
        return self.extensible

    def prevent_extensions(self) -> Internal:
        """``[[PreventExtensions]]``."""
        yield from ()
        self.extensible = False
        return True

    def get_own_property(self, key: Any) -> Internal:
        """``[[GetOwnProperty]]``: a copy of the property, or ``None``."""
        yield from ()
        prop = self.properties.get(key)
        return None if prop is None else prop.copy()

    def define_own_property(self, key: Any, desc: PropertyDescriptor) -> Internal:
        """``[[DefineOwnProperty]]`` (``OrdinaryDefineOwnProperty``)."""
        yield from ()
        return self._define(key, desc)

    def _define(self, key: Any, desc: PropertyDescriptor) -> bool:
        return validate_and_apply_property_descriptor(
            self.properties, key, self.extensible, desc, self.properties.get(key)
        )

    def has_property(self, key: Any) -> Internal:
        """``[[HasProperty]]`` (``OrdinaryHasProperty``)."""
        obj = self
        while True:
            if type(obj).get_own_property is JSObject.get_own_property:
                if key in obj.properties:
                    return True
            elif (yield obj.get_own_property(key)) is not None:
                return True
            if type(obj).get_prototype_of is JSObject.get_prototype_of:
                parent = obj.prototype
            else:
                parent = yield obj.get_prototype_of()
            if parent is Null:
                return False
            if type(parent).has_property is not JSObject.has_property:
                return (yield parent.has_property(key))
            obj = parent

    def get(self, key: Any, receiver: Any) -> Internal:
        """``[[Get]]`` (``OrdinaryGet``).

        The walk up ordinary prototypes is a loop that reads their property
        dicts directly, which no script can tell from the specification's
        recursion.
        """
        obj = self
        while True:
            if type(obj).get_own_property is JSObject.get_own_property:
                prop = obj.properties.get(key)
            else:
                prop = yield obj.get_own_property(key)
            if prop is not None:
                break
            if type(obj).get_prototype_of is JSObject.get_prototype_of:
                parent = obj.prototype
            else:
                parent = yield obj.get_prototype_of()
            if parent is Null:
                return Undefined
            if type(parent).get is not JSObject.get:
                return (yield parent.get(key, receiver))
            obj = parent
        if prop.value is not None:
            return prop.value
        getter = prop.get
        if getter is Undefined:
            return Undefined
        return (yield getter.call(receiver, []))

    def set(self, key: Any, value: Any, receiver: Any) -> Internal:
        """``[[Set]]`` (``OrdinarySet`` and ``OrdinarySetWithOwnDescriptor``)."""
        own = yield self.get_own_property(key)
        if own is None:
            parent = yield self.get_prototype_of()
            if parent is not Null:
                return (yield parent.set(key, value, receiver))
            own = PropertyDescriptor(Undefined, True, True, True)
        if not own.is_accessor():
            if not own.writable or not isinstance(receiver, JSObject):
                return False
            existing = yield receiver.get_own_property(key)
            if existing is None:
                new = PropertyDescriptor(value, True, True, True)
            else:
                if existing.is_accessor() or not existing.writable:
                    return False
                new = PropertyDescriptor(value)
            return (yield receiver.define_own_property(key, new))
        if own.set is Undefined:
            return False
        yield own.set.call(receiver, [value])
        return True

    def delete(self, key: Any) -> Internal:
        """``[[Delete]]`` (``OrdinaryDelete``)."""
        desc = yield self.get_own_property(key)
        if desc is None:
            return True
        if desc.configurable:
            del self.properties[key]
            return True
        return False

    def own_property_keys(self) -> Internal:
        """``[[OwnPropertyKeys]]``."""
        yield from ()
        return ordinary_own_property_keys(self)


def ordinary_own_property_keys(obj: JSObject) -> list[Any]:
    """``OrdinaryOwnPropertyKeys``: array indices ascending, then strings,
    then symbols, each in creation order.
    """
    indices: list[tuple[int, str]] = []
    strings: list[Any] = []
    symbols: list[Any] = []
    for key in obj.properties:
        if type(key) is not str:
            symbols.append(key)
        elif (index := array_index(key)) is None:
            strings.append(key)
        else:
            indices.append((index, key))
    indices.sort()
    return [key for _, key in indices] + strings + symbols


class ImmutablePrototypeObject(JSObject):
    """``%Object.prototype%`` (``sec-immutable-prototype-exotic-objects``)."""

    __slots__ = ()

    def set_prototype_of(self, prototype: Any) -> Internal:
        yield from ()
        return prototype is self.prototype


class ErrorObject(JSObject):
    """An object with ``[[ErrorData]]``."""

    __slots__ = ()
    builtin_tag = "Error"


def ordinary_object_create(prototype: Any) -> JSObject:
    """``OrdinaryObjectCreate`` (``sec-ordinaryobjectcreate``)."""
    return JSObject(prototype)
