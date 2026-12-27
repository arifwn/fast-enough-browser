"""Private names and elements (``sec-private-names``,
``sec-privatefieldadd`` and the other private element operations).

An object's ``private_elements`` maps a :class:`PrivateName` to its
:class:`PrivateElement`. No internal method sees them, so they skip a proxy's
traps.
"""

from __future__ import annotations

from typing import Any

from fastenough.js.api.strings import from_code_units

from .errors import throw_type_error
from .objects import JSObject

__all__ = [
    "PrivateElement",
    "PrivateName",
    "private_add",
    "private_get",
    "private_has",
    "private_set",
]


class PrivateName:
    __slots__ = ("description",)

    def __init__(self, description: str) -> None:
        #: With its ``#``, as an engine string.
        self.description = description


class PrivateElement:
    """A field, a method or an accessor. A method or accessor is one record
    shared by every object that has it; a field is one object's own.
    """

    __slots__ = ("get", "key", "kind", "set", "value")

    def __init__(
        self, key: PrivateName, kind: str, value: Any = None, get: Any = None,
        set: Any = None,
    ) -> None:  # fmt: skip
        self.key = key
        self.kind = kind
        self.value = value
        self.get = get
        self.set = set

    def add_to(self, obj: JSObject) -> None:
        private_add(obj, self)


def _describe(name: PrivateName) -> str:
    return from_code_units(name.description)


def _find(obj: Any, name: PrivateName, verb: str) -> PrivateElement:
    if not isinstance(obj, JSObject):
        raise throw_type_error(
            f"Cannot {verb} private member {_describe(name)} of a non-object"
        )
    elements = obj.private_elements
    element = None if elements is None else elements.get(name)
    if element is None:
        preposition = "from" if verb == "read" else "to"
        raise throw_type_error(
            f"Cannot {verb} private member {preposition} an object whose class "
            "did not declare it"
        )
    return element


def private_add(obj: JSObject, element: PrivateElement) -> None:
    """``PrivateFieldAdd`` and ``PrivateMethodOrAccessorAdd``."""
    if obj.private_elements is None:
        obj.private_elements = {}
    elif element.key in obj.private_elements:
        what = "private field" if element.kind == "field" else "private methods"
        raise throw_type_error(
            f"Cannot initialize {what} of the same class twice on the same object"
        )
    obj.private_elements[element.key] = element


def private_has(obj: JSObject, name: PrivateName) -> bool:
    return obj.private_elements is not None and name in obj.private_elements


def private_get(obj: Any, name: PrivateName) -> Any:
    """``PrivateGet`` (``sec-privateget``): a value, or a generator."""
    element = _find(obj, name, "read")
    if element.kind != "accessor":
        return element.value
    if element.get is None:
        raise throw_type_error(f"'{_describe(name)}' was defined without a getter")
    return element.get.call(obj, [])


def private_set(obj: Any, name: PrivateName, value: Any) -> Any:
    """``PrivateSet`` (``sec-privateset``): ``None``, or a generator."""
    element = _find(obj, name, "write")
    if element.kind == "field":
        element.value = value
        return None
    if element.kind == "method":
        raise throw_type_error("Private method is not writable")
    if element.set is None:
        raise throw_type_error(f"'{_describe(name)}' was defined without a setter")
    return element.set.call(obj, [value])
