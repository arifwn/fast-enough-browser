"""``Object`` and ``Object.prototype`` (``sec-object-objects``)."""

from __future__ import annotations

from typing import Any

from fastenough.js.api.values import Null, Undefined
from fastenough.js.python.runtime import conversions, operations
from fastenough.js.python.runtime.functions import active_function, arg
from fastenough.js.python.runtime.objects import JSObject
from fastenough.js.python.runtime.surrounding import current_realm

from ._install import constructor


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


def install(realm: Any) -> None:
    prototype = realm.intrinsics["%Object.prototype%"]
    constructor(realm, "Object", object_constructor, 1, prototype)
