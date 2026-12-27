"""``Array`` and ``Array.prototype`` (``sec-array-objects``)."""

from __future__ import annotations

from typing import Any

from fastenough.js.api.values import Undefined
from fastenough.js.python.runtime import conversions, operations
from fastenough.js.python.runtime.comparison import same_value_zero
from fastenough.js.python.runtime.errors import throw_range_error
from fastenough.js.python.runtime.exotics import array_create
from fastenough.js.python.runtime.functions import active_function
from fastenough.js.python.runtime.symbols import SPECIES

from ._install import constructor, getter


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
            if not same_value_zero(float(size), length):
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


def install(realm: Any) -> None:
    prototype = realm.intrinsics["%Array.prototype%"]
    array = constructor(realm, "Array", array_constructor, 1, prototype)
    getter(realm, array, SPECIES, species)
