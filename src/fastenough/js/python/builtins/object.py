"""``Object`` and ``Object.prototype`` (``sec-object-objects``)."""

from __future__ import annotations

from typing import Any

from fastenough.js.api.values import Null, Undefined
from fastenough.js.python.runtime import comparison, conversions, operations
from fastenough.js.python.runtime.completion import JSThrow
from fastenough.js.python.runtime.descriptors import PropertyDescriptor
from fastenough.js.python.runtime.errors import throw_type_error
from fastenough.js.python.runtime.functions import (
    active_function,
    arg,
    create_builtin_function,
)
from fastenough.js.python.runtime.objects import JSObject
from fastenough.js.python.runtime.surrounding import current_realm
from fastenough.js.python.runtime.symbols import TO_STRING_TAG, Symbol

from ._install import constructor, method

_BUILTIN_TAGS = frozenset(
    ("Arguments", "Function", "Error", "Boolean", "Number", "String", "Date", "RegExp")
)


def object_constructor(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-object-value``."""
    if new_target is not Undefined and new_target is not active_function():
        return (
            yield operations.ordinary_create_from_constructor(
                new_target, "%Object.prototype%"
            )
        )
    value = arg(args, 0)
    if value is Undefined or value is Null:
        return JSObject(current_realm().intrinsics["%Object.prototype%"])
    return conversions.to_object(value)


def _enumerate(value: Any, kind: str) -> Any:
    obj = conversions.to_object(value)
    found = yield operations.enumerable_own_properties(obj, kind)
    return operations.create_array_from_list(found)


def keys(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-object.keys``."""
    return _enumerate(arg(args, 0), "key")


def values(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-object.values``."""
    return _enumerate(arg(args, 0), "value")


def entries(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-object.entries``."""
    return _enumerate(arg(args, 0), "key+value")


def get_prototype_of(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-object.getprototypeof``."""
    return (yield conversions.to_object(arg(args, 0)).get_prototype_of())


def set_prototype_of(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-object.setprototypeof``."""
    obj = operations.require_object_coercible(arg(args, 0))
    prototype = arg(args, 1)
    if prototype is not Null and not isinstance(prototype, JSObject):
        raise throw_type_error("Object prototype may only be an Object or null")
    if not isinstance(obj, JSObject):
        return obj
    if not (yield obj.set_prototype_of(prototype)):
        raise throw_type_error("Cannot set the prototype of this object")
    return obj


def _define_properties(obj: Any, properties: Any) -> Any:
    """``ObjectDefineProperties`` (``sec-objectdefineproperties``)."""
    props = conversions.to_object(properties)
    own = yield props.own_property_keys()
    descriptors = []
    for key in own:
        found = yield props.get_own_property(key)
        if found is None or not found.enumerable:
            continue
        value = yield operations.get(props, key)
        descriptors.append((key, (yield operations.to_property_descriptor(value))))
    for key, desc in descriptors:
        yield operations.define_property_or_throw(obj, key, desc)
    return obj


def create(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-object.create``."""
    prototype = arg(args, 0)
    if prototype is not Null and not isinstance(prototype, JSObject):
        raise throw_type_error("Object prototype may only be an Object or null")
    obj = JSObject(prototype)
    if arg(args, 1) is not Undefined:
        yield _define_properties(obj, args[1])
    return obj


def define_property(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-object.defineproperty``."""
    obj = arg(args, 0)
    if not isinstance(obj, JSObject):
        raise throw_type_error("Object.defineProperty called on non-object")
    key = yield conversions.to_property_key(arg(args, 1))
    desc = yield operations.to_property_descriptor(arg(args, 2))
    yield operations.define_property_or_throw(obj, key, desc)
    return obj


def get_own_property_descriptor(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-object.getownpropertydescriptor``."""
    obj = conversions.to_object(arg(args, 0))
    key = yield conversions.to_property_key(arg(args, 1))
    return operations.from_property_descriptor((yield obj.get_own_property(key)))


def get_own_property_names(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-object.getownpropertynames``."""
    obj = conversions.to_object(arg(args, 0))
    own = yield obj.own_property_keys()
    return operations.create_array_from_list([k for k in own if type(k) is str])


def freeze(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-object.freeze``."""
    obj = arg(args, 0)
    if isinstance(obj, JSObject) and not (
        yield operations.set_integrity_level(obj, "frozen")
    ):
        raise throw_type_error("Cannot freeze this object")
    return obj


def is_frozen(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-object.isfrozen``."""
    obj = arg(args, 0)
    if not isinstance(obj, JSObject):
        return True
    return (yield operations.test_integrity_level(obj, "frozen"))


def assign(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-object.assign``."""
    target = conversions.to_object(arg(args, 0))
    for source in args[1:]:
        if source is Undefined or source is Null:
            continue
        origin = conversions.to_object(source)
        own = yield origin.own_property_keys()
        for key in own:
            desc = yield origin.get_own_property(key)
            if desc is not None and desc.enumerable:
                value = yield operations.get(origin, key)
                yield operations.set(target, key, value)
    return target


def has_own_property(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-object.prototype.hasownproperty``."""
    key = yield conversions.to_property_key(arg(args, 0))
    obj = conversions.to_object(this)
    return (yield operations.has_own_property(obj, key))


def is_prototype_of(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-object.prototype.isprototypeof``."""
    value = arg(args, 0)
    if not isinstance(value, JSObject):
        return False
    obj = conversions.to_object(this)
    while True:
        value = yield value.get_prototype_of()
        if value is Null:
            return False
        if comparison.same_value(obj, value):
            return True


def property_is_enumerable(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-object.prototype.propertyisenumerable``."""
    key = yield conversions.to_property_key(arg(args, 0))
    obj = conversions.to_object(this)
    desc = yield obj.get_own_property(key)
    return desc is not None and bool(desc.enumerable)


def to_string(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-object.prototype.tostring``."""
    if this is Undefined:
        return "[object Undefined]"
    if this is Null:
        return "[object Null]"
    obj = conversions.to_object(this)
    if comparison.is_array(obj):
        tag = "Array"
    else:
        tag = obj.builtin_tag if obj.builtin_tag in _BUILTIN_TAGS else "Object"
    custom = yield operations.get(obj, TO_STRING_TAG)
    if type(custom) is str:
        tag = custom
    return f"[object {tag}]"


def value_of(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-object.prototype.valueof``."""
    return conversions.to_object(this)


def to_locale_string(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-object.prototype.tolocalestring``."""
    return operations.invoke(this, "toString")


def define_properties(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-object.defineproperties``."""
    obj = arg(args, 0)
    if not isinstance(obj, JSObject):
        raise throw_type_error("Object.defineProperties called on non-object")
    return (yield _define_properties(obj, arg(args, 1)))


def get_own_property_descriptors(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-object.getownpropertydescriptors``."""
    obj = conversions.to_object(arg(args, 0))
    own = yield obj.own_property_keys()
    result = JSObject(current_realm().intrinsics["%Object.prototype%"])
    for key in own:
        desc = yield obj.get_own_property(key)
        if desc is not None:
            value = operations.from_property_descriptor(desc)
            yield operations.create_data_property(result, key, value)
    return result


def get_own_property_symbols(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-object.getownpropertysymbols``."""
    obj = conversions.to_object(arg(args, 0))
    own = yield obj.own_property_keys()
    return operations.create_array_from_list(
        [key for key in own if isinstance(key, Symbol)]
    )


def from_entries(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-object.fromentries`` (``AddEntriesFromIterable``)."""
    iterable = operations.require_object_coercible(arg(args, 0))
    result = JSObject(current_realm().intrinsics["%Object.prototype%"])
    record = yield operations.get_iterator(iterable)
    while (entry := (yield operations.iterator_step_value(record))) is not None:
        try:
            if not isinstance(entry, JSObject):
                raise throw_type_error("Iterator value is not an entry object")
            key = yield operations.get(entry, "0")
            value = yield operations.get(entry, "1")
            key = yield conversions.to_property_key(key)
            yield operations.create_data_property_or_throw(result, key, value)
        except JSThrow as inner:
            thrown: JSThrow | None = inner
        else:
            thrown = None
        if thrown is not None:
            yield operations.iterator_close(record, thrown)
    return result


def group_by_keys(items: Any, callback: Any) -> Any:
    """``GroupBy`` (``sec-groupby``) with property keys as the keys: a dict
    of key to list of values, in the order the keys first came.
    """
    operations.require_object_coercible(items)
    if not comparison.is_callable(callback):
        raise throw_type_error("Callback is not a function")
    record = yield operations.get_iterator(items)
    groups: dict[Any, list[Any]] = {}
    k = 0
    while True:
        if k >= conversions.MAX_SAFE_INTEGER:
            error = throw_type_error("Too many values")
            yield operations.iterator_close(record, error)
        value = yield operations.iterator_step_value(record)
        if value is None:
            return groups
        try:
            key = yield operations.call(callback, Undefined, [value, float(k)])
            key = yield conversions.to_property_key(key)
        except JSThrow as inner:
            thrown: JSThrow | None = inner
        else:
            thrown = None
        if thrown is not None:
            yield operations.iterator_close(record, thrown)
        groups.setdefault(key, []).append(value)
        k += 1


def group_by(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-object.groupby``."""
    groups = yield group_by_keys(arg(args, 0), arg(args, 1))
    result = JSObject(Null)
    for key, values_ in groups.items():
        array = operations.create_array_from_list(values_)
        yield operations.create_data_property(result, key, array)
    return result


def has_own(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-object.hasown``."""
    obj = conversions.to_object(arg(args, 0))
    key = yield conversions.to_property_key(arg(args, 1))
    return (yield operations.has_own_property(obj, key))


def is_(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-object.is``."""
    return comparison.same_value(arg(args, 0), arg(args, 1))


def is_extensible(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-object.isextensible``."""
    obj = arg(args, 0)
    if not isinstance(obj, JSObject):
        return False
    return (yield obj.is_extensible())


def prevent_extensions(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-object.preventextensions``."""
    obj = arg(args, 0)
    if isinstance(obj, JSObject) and not (yield obj.prevent_extensions()):
        raise throw_type_error("Cannot prevent extensions of this object")
    return obj


def seal(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-object.seal``."""
    obj = arg(args, 0)
    if isinstance(obj, JSObject) and not (
        yield operations.set_integrity_level(obj, "sealed")
    ):
        raise throw_type_error("Cannot seal this object")
    return obj


def is_sealed(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-object.issealed``."""
    obj = arg(args, 0)
    if not isinstance(obj, JSObject):
        return True
    return (yield operations.test_integrity_level(obj, "sealed"))


def get_proto(this: Any, args: list[Any], new_target: Any) -> Any:
    """``get Object.prototype.__proto__``."""
    return (yield conversions.to_object(this).get_prototype_of())


def set_proto(this: Any, args: list[Any], new_target: Any) -> Any:
    """``set Object.prototype.__proto__``."""
    obj = operations.require_object_coercible(this)
    prototype = arg(args, 0)
    if prototype is not Null and not isinstance(prototype, JSObject):
        return Undefined
    if isinstance(obj, JSObject) and not (yield obj.set_prototype_of(prototype)):
        raise throw_type_error("Cannot set the prototype of this object")
    return Undefined


def _define_accessor(this: Any, args: list[Any], field: str) -> Any:
    """``__defineGetter__`` and ``__defineSetter__``."""
    obj = conversions.to_object(this)
    function = arg(args, 1)
    if not comparison.is_callable(function):
        raise throw_type_error("Getter and setter must be functions")
    desc = PropertyDescriptor(enumerable=True, configurable=True)
    setattr(desc, field, function)
    key = yield conversions.to_property_key(arg(args, 0))
    yield operations.define_property_or_throw(obj, key, desc)
    return Undefined


def define_getter(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-object.prototype.__defineGetter__``."""
    return _define_accessor(this, args, "get")


def define_setter(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-object.prototype.__defineSetter__``."""
    return _define_accessor(this, args, "set")


def _lookup_accessor(this: Any, args: list[Any], field: str) -> Any:
    """``__lookupGetter__`` and ``__lookupSetter__``."""
    obj = conversions.to_object(this)
    key = yield conversions.to_property_key(arg(args, 0))
    while obj is not Null:
        desc = yield obj.get_own_property(key)
        if desc is not None:
            return getattr(desc, field) if desc.is_accessor() else Undefined
        obj = yield obj.get_prototype_of()
    return Undefined


def lookup_getter(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-object.prototype.__lookupGetter__``."""
    return _lookup_accessor(this, args, "get")


def lookup_setter(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-object.prototype.__lookupSetter__``."""
    return _lookup_accessor(this, args, "set")


def install(realm: Any) -> None:
    prototype = realm.intrinsics["%Object.prototype%"]
    obj = constructor(realm, "Object", object_constructor, 1, prototype)
    for name, behaviour, length in (
        ("assign", assign, 2),
        ("create", create, 2),
        ("defineProperties", define_properties, 2),
        ("defineProperty", define_property, 3),
        ("entries", entries, 1),
        ("freeze", freeze, 1),
        ("fromEntries", from_entries, 1),
        ("getOwnPropertyDescriptor", get_own_property_descriptor, 2),
        ("getOwnPropertyDescriptors", get_own_property_descriptors, 1),
        ("getOwnPropertyNames", get_own_property_names, 1),
        ("getOwnPropertySymbols", get_own_property_symbols, 1),
        ("getPrototypeOf", get_prototype_of, 1),
        ("groupBy", group_by, 2),
        ("hasOwn", has_own, 2),
        ("is", is_, 2),
        ("isExtensible", is_extensible, 1),
        ("isFrozen", is_frozen, 1),
        ("isSealed", is_sealed, 1),
        ("keys", keys, 1),
        ("preventExtensions", prevent_extensions, 1),
        ("seal", seal, 1),
        ("setPrototypeOf", set_prototype_of, 2),
        ("values", values, 1),
    ):
        method(realm, obj, name, behaviour, length)
    for name, behaviour, length in (
        ("__defineGetter__", define_getter, 2),
        ("__defineSetter__", define_setter, 2),
        ("__lookupGetter__", lookup_getter, 1),
        ("__lookupSetter__", lookup_setter, 1),
        ("hasOwnProperty", has_own_property, 1),
        ("isPrototypeOf", is_prototype_of, 1),
        ("propertyIsEnumerable", property_is_enumerable, 1),
        ("toLocaleString", to_locale_string, 0),
        ("toString", to_string, 0),
        ("valueOf", value_of, 0),
    ):
        function = method(realm, prototype, name, behaviour, length)
        if name == "toString":
            realm.intrinsics["%Object.prototype.toString%"] = function
    prototype.properties["__proto__"] = PropertyDescriptor(
        get=create_builtin_function(
            get_proto, 0, "__proto__", realm=realm, prefix="get"
        ),
        set=create_builtin_function(
            set_proto, 1, "__proto__", realm=realm, prefix="set"
        ),
        enumerable=False,
        configurable=True,
    )
