"""The ``Reflect`` object (``sec-reflect-object``)."""

from __future__ import annotations

from typing import Any

from fastenough.js.api.values import Null
from fastenough.js.python.runtime import comparison, conversions, operations
from fastenough.js.python.runtime.descriptors import PropertyDescriptor
from fastenough.js.python.runtime.errors import throw_type_error
from fastenough.js.python.runtime.functions import arg
from fastenough.js.python.runtime.objects import JSObject
from fastenough.js.python.runtime.symbols import TO_STRING_TAG

from ._install import method


def _object(value: Any, name: str) -> JSObject:
    if not isinstance(value, JSObject):
        raise throw_type_error(f"Reflect.{name} called on a non-object")
    return value


def reflect_apply(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-reflect.apply``."""
    target = arg(args, 0)
    if not comparison.is_callable(target):
        raise throw_type_error("Reflect.apply called on a non-function")
    arguments = yield operations.create_list_from_array_like(arg(args, 2))
    return (yield operations.call(target, arg(args, 1), arguments))


def construct(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-reflect.construct``."""
    target = arg(args, 0)
    if not comparison.is_constructor(target):
        raise throw_type_error("Reflect.construct target is not a constructor")
    new = args[2] if len(args) > 2 else target
    if not comparison.is_constructor(new):
        raise throw_type_error("Reflect.construct newTarget is not a constructor")
    arguments = yield operations.create_list_from_array_like(arg(args, 1))
    return (yield operations.construct(target, arguments, new))


def define_property(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-reflect.defineproperty``."""
    target = _object(arg(args, 0), "defineProperty")
    key = yield conversions.to_property_key(arg(args, 1))
    desc = yield operations.to_property_descriptor(arg(args, 2))
    return (yield target.define_own_property(key, desc))


def delete_property(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-reflect.deleteproperty``."""
    target = _object(arg(args, 0), "deleteProperty")
    key = yield conversions.to_property_key(arg(args, 1))
    return (yield target.delete(key))


def reflect_get(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-reflect.get``."""
    target = _object(arg(args, 0), "get")
    key = yield conversions.to_property_key(arg(args, 1))
    receiver = args[2] if len(args) > 2 else target
    return (yield target.get(key, receiver))


def get_own_property_descriptor(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-reflect.getownpropertydescriptor``."""
    target = _object(arg(args, 0), "getOwnPropertyDescriptor")
    key = yield conversions.to_property_key(arg(args, 1))
    return operations.from_property_descriptor((yield target.get_own_property(key)))


def get_prototype_of(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-reflect.getprototypeof``."""
    target = _object(arg(args, 0), "getPrototypeOf")
    return (yield target.get_prototype_of())


def has(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-reflect.has``."""
    target = _object(arg(args, 0), "has")
    key = yield conversions.to_property_key(arg(args, 1))
    return (yield target.has_property(key))


def is_extensible(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-reflect.isextensible``."""
    target = _object(arg(args, 0), "isExtensible")
    return (yield target.is_extensible())


def own_keys(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-reflect.ownkeys``."""
    target = _object(arg(args, 0), "ownKeys")
    keys = yield target.own_property_keys()
    return operations.create_array_from_list(keys)


def prevent_extensions(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-reflect.preventextensions``."""
    target = _object(arg(args, 0), "preventExtensions")
    return (yield target.prevent_extensions())


def reflect_set(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-reflect.set``."""
    target = _object(arg(args, 0), "set")
    key = yield conversions.to_property_key(arg(args, 1))
    receiver = args[3] if len(args) > 3 else target
    return (yield target.set(key, arg(args, 2), receiver))


def set_prototype_of(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-reflect.setprototypeof``."""
    target = _object(arg(args, 0), "setPrototypeOf")
    prototype = arg(args, 1)
    if prototype is not Null and not isinstance(prototype, JSObject):
        raise throw_type_error("Object prototype may only be an Object or null")
    return (yield target.set_prototype_of(prototype))


def install(realm: Any) -> None:
    reflect = JSObject(realm.intrinsics["%Object.prototype%"])
    realm.intrinsics["%Reflect%"] = reflect
    realm.global_object.define_hidden("Reflect", reflect)
    for name, behaviour, length in (
        ("apply", reflect_apply, 3),
        ("construct", construct, 2),
        ("defineProperty", define_property, 3),
        ("deleteProperty", delete_property, 2),
        ("get", reflect_get, 2),
        ("getOwnPropertyDescriptor", get_own_property_descriptor, 2),
        ("getPrototypeOf", get_prototype_of, 1),
        ("has", has, 2),
        ("isExtensible", is_extensible, 1),
        ("ownKeys", own_keys, 1),
        ("preventExtensions", prevent_extensions, 1),
        ("set", reflect_set, 3),
        ("setPrototypeOf", set_prototype_of, 2),
    ):
        method(realm, reflect, name, behaviour, length)
    reflect.properties[TO_STRING_TAG] = PropertyDescriptor(
        "Reflect", False, False, True
    )
