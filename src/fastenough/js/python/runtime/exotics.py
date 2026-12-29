"""Array and String exotic objects and the other primitive wrappers.

Arrays keep their elements as ordinary properties (not a dense list), which
needs no switching between representations.
"""

from __future__ import annotations

from typing import Any

from fastenough.js.api.values import Null

from . import conversions
from .comparison import same_value_zero
from .descriptors import PropertyDescriptor, validate_and_apply_property_descriptor
from .errors import throw_range_error
from .objects import Internal, JSObject, array_index, ordinary_own_property_keys
from .surrounding import current_realm

__all__ = ["ArrayObject", "PrimitiveObject", "StringObject", "array_create"]


class ArrayObject(JSObject):
    """An Array (``sec-array-exotic-objects``)."""

    __slots__ = ()
    builtin_tag = "Array"

    def __init__(self, prototype: Any = Null, length: int = 0) -> None:
        super().__init__(prototype)
        self.properties["length"] = PropertyDescriptor(
            float(length), True, False, False
        )

    def define_own_property(self, key: Any, desc: PropertyDescriptor) -> Internal:
        """``sec-array-exotic-objects-defineownproperty-p-desc``."""
        if type(key) is str:
            if key == "length":
                return (yield array_set_length(self, desc))
            index = array_index(key)
            if index is not None:
                length_desc = self.properties["length"]
                length = int(length_desc.value)
                if index >= length and not length_desc.writable:
                    return False
                if not self._define(key, desc):
                    return False
                if index >= length:
                    self._define("length", PropertyDescriptor(float(index + 1)))
                return True
        return self._define(key, desc)


# Ordinary but for ``define_own_property``, whose rules for indices
# ``set_now`` follows.
ArrayObject.plain_set = True
ArrayObject.array_length = True


def array_create(length: int, prototype: Any = None) -> ArrayObject:
    """``ArrayCreate`` (``sec-arraycreate``)."""
    if length > 0xFFFFFFFF:
        raise throw_range_error("Invalid array length")
    if prototype is None:
        prototype = current_realm().intrinsics["%Array.prototype%"]
    return ArrayObject(prototype, length)


def array_set_length(array: ArrayObject, desc: PropertyDescriptor) -> Internal:
    """``ArraySetLength`` (``sec-arraysetlength``)."""
    if desc.value is None:
        return array._define("length", desc)
    new = desc.copy()
    # The specification converts twice, and a script can tell.
    new_length = yield conversions.to_uint32(desc.value)
    number = yield conversions.to_number(desc.value)
    if not same_value_zero(float(new_length), number):
        raise throw_range_error("Invalid array length")
    new.value = float(new_length)
    old = array.properties["length"]
    old_length = int(old.value)
    if new_length >= old_length:
        return array._define("length", new)
    if not old.writable:
        return False
    writable = new.writable is not False
    new.writable = True
    if not array._define("length", new):
        return False
    # The specification deletes the indices from the old length down. Deleting
    # an absent property does nothing, so only existing ones are visited, and
    # a small cut does not scan the whole array.
    properties = array.properties
    if old_length - new_length <= len(properties):
        doomed = [
            str(i)
            for i in range(old_length - 1, new_length - 1, -1)
            if str(i) in properties
        ]
    else:
        found = []
        for key in properties:
            index = array_index(key)
            if index is not None and index >= new_length:
                found.append(index)
        doomed = [str(i) for i in sorted(found, reverse=True)]
    for key in doomed:
        if not properties[key].configurable:
            stop = PropertyDescriptor(float(int(key) + 1))
            if not writable:
                stop.writable = False
            array._define("length", stop)
            return False
        del properties[key]
    if not writable:
        array._define("length", PropertyDescriptor(writable=False))
    return True


class PrimitiveObject(JSObject):
    """A wrapper with ``[[NumberData]]``, ``[[BooleanData]]`` and the like."""

    __slots__ = ("builtin_tag", "primitive")

    def __init__(self, prototype: Any, primitive: Any, tag: str = "Object") -> None:
        super().__init__(prototype)
        self.primitive = primitive
        self.builtin_tag = tag


class StringObject(JSObject):
    """A String exotic object (``sec-string-exotic-objects``)."""

    __slots__ = ("primitive",)
    builtin_tag = "String"

    def __init__(self, prototype: Any, string: str) -> None:
        super().__init__(prototype)
        self.primitive = string
        self.properties["length"] = PropertyDescriptor(
            float(len(string)), False, False, False
        )

    def _character(self, key: Any) -> PropertyDescriptor | None:
        """``StringGetOwnProperty``."""
        index = array_index(key)
        if index is None or index >= len(self.primitive):
            return None
        return PropertyDescriptor(self.primitive[index], False, True, False)

    def get_own_property(self, key: Any) -> Internal:
        yield from ()
        prop = self.properties.get(key)
        return self._character(key) if prop is None else prop.copy()

    def define_own_property(self, key: Any, desc: PropertyDescriptor) -> Internal:
        yield from ()
        character = self._character(key)
        if character is None:
            return self._define(key, desc)
        return validate_and_apply_property_descriptor(
            None, key, self.extensible, desc, character
        )

    def delete(self, key: Any) -> Internal:
        if self._character(key) is not None:
            return False
        return (yield from super().delete(key))

    def own_property_keys(self) -> Internal:
        yield from ()
        characters = [str(i) for i in range(len(self.primitive))]
        return characters + ordinary_own_property_keys(self)
