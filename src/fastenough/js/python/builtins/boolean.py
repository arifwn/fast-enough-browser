"""Boolean objects (``sec-boolean-objects``)."""

from __future__ import annotations

from typing import Any

from fastenough.js.api.values import Undefined
from fastenough.js.python.runtime import conversions, operations
from fastenough.js.python.runtime.errors import throw_type_error
from fastenough.js.python.runtime.exotics import PrimitiveObject
from fastenough.js.python.runtime.functions import arg

from ._install import constructor, method


def boolean_constructor(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-boolean-constructor-boolean-value``."""
    value = conversions.to_boolean(arg(args, 0))
    if new_target is Undefined:
        return value
    prototype = yield operations.get_prototype_from_constructor(
        new_target, "%Boolean.prototype%"
    )
    return PrimitiveObject(prototype, value, "Boolean")


def this_boolean_value(value: Any) -> bool:
    """``ThisBooleanValue`` (``sec-thisbooleanvalue``)."""
    if type(value) is bool:
        return value
    if isinstance(value, PrimitiveObject) and type(value.primitive) is bool:
        return value.primitive
    raise throw_type_error("Not a boolean")


def to_string(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-boolean.prototype.tostring``."""
    return "true" if this_boolean_value(this) else "false"


def value_of(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-boolean.prototype.valueof``."""
    return this_boolean_value(this)


def install(realm: Any) -> None:
    prototype = realm.intrinsics["%Boolean.prototype%"]
    constructor(realm, "Boolean", boolean_constructor, 1, prototype)
    method(realm, prototype, "toString", to_string, 0)
    method(realm, prototype, "valueOf", value_of, 0)
