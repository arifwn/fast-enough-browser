"""Property descriptors (``sec-property-descriptor-specification-type``).

One class serves as the specification's Property Descriptor and as the stored
property record. An absent field is ``None``, which is never an engine value
(never test an engine value for truth: ``undefined``, ``""`` and ``0.0`` are
all false). A stored property is fully populated: ``value`` and ``writable``
for a data property, ``get`` and ``set`` (functions or ``undefined``) for an
accessor. Nothing outside the object that owns it holds a stored record.
"""

from __future__ import annotations

from typing import Any

from fastenough.js.api.values import Undefined

from .samevalue import same_value

__all__ = ["PropertyDescriptor", "validate_and_apply_property_descriptor"]


class PropertyDescriptor:
    """A Property Descriptor, or a property as an object stores it."""

    __slots__ = ("configurable", "enumerable", "get", "set", "value", "writable")

    def __init__(
        self,
        value: Any = None,
        writable: bool | None = None,
        enumerable: bool | None = None,
        configurable: bool | None = None,
        get: Any = None,
        set: Any = None,
    ) -> None:
        self.value = value
        self.writable = writable
        self.enumerable = enumerable
        self.configurable = configurable
        self.get = get
        self.set = set

    def copy(self) -> PropertyDescriptor:
        return PropertyDescriptor(
            self.value,
            self.writable,
            self.enumerable,
            self.configurable,
            self.get,
            self.set,
        )

    def is_accessor(self) -> bool:
        """``IsAccessorDescriptor`` (``sec-isaccessordescriptor``)."""
        return self.get is not None or self.set is not None

    def is_data(self) -> bool:
        """``IsDataDescriptor`` (``sec-isdatadescriptor``)."""
        return self.value is not None or self.writable is not None

    def is_generic(self) -> bool:
        """``IsGenericDescriptor`` (``sec-isgenericdescriptor``)."""
        return not (self.is_accessor() or self.is_data())

    def complete(self) -> PropertyDescriptor:
        """``CompletePropertyDescriptor`` (``sec-completepropertydescriptor``)."""
        if not self.is_accessor():
            if self.value is None:
                self.value = Undefined
            if self.writable is None:
                self.writable = False
        else:
            if self.get is None:
                self.get = Undefined
            if self.set is None:
                self.set = Undefined
        if self.enumerable is None:
            self.enumerable = False
        if self.configurable is None:
            self.configurable = False
        return self

    def __repr__(self) -> str:
        fields = ", ".join(
            f"{name}={getattr(self, name)!r}"
            for name in (
                "value",
                "writable",
                "enumerable",
                "configurable",
                "get",
                "set",
            )
            if getattr(self, name) is not None
        )
        return f"PropertyDescriptor({fields})"


def _new_property(desc: PropertyDescriptor) -> PropertyDescriptor:
    return desc.copy().complete()


def validate_and_apply_property_descriptor(
    properties: dict[Any, PropertyDescriptor] | None,
    key: Any,
    extensible: bool,
    desc: PropertyDescriptor,
    current: PropertyDescriptor | None,
) -> bool:
    """``ValidateAndApplyPropertyDescriptor``
    (``sec-validateandapplypropertydescriptor``).

    ``properties`` is the object's property dict, or ``None`` to only
    validate. ``current`` may be the stored record itself; it is replaced, not
    changed in place.
    """
    if current is None:
        if not extensible:
            return False
        if properties is not None:
            properties[key] = _new_property(desc)
        return True
    if current.configurable is False:
        if desc.configurable is True:
            return False
        if desc.enumerable is not None and desc.enumerable != current.enumerable:
            return False
        if not desc.is_generic() and desc.is_accessor() != current.is_accessor():
            return False
        if current.is_accessor():
            if desc.get is not None and not same_value(desc.get, current.get):
                return False
            if desc.set is not None and not same_value(desc.set, current.set):
                return False
        elif current.writable is False:
            if desc.writable is True:
                return False
            if desc.value is not None:
                return same_value(desc.value, current.value)
    if properties is None:
        return True
    if current.is_data() and desc.is_accessor():
        replacement = PropertyDescriptor(
            get=desc.get,
            set=desc.set,
            enumerable=current.enumerable,
            configurable=current.configurable,
        )
    elif current.is_accessor() and desc.is_data():
        replacement = PropertyDescriptor(
            value=desc.value,
            writable=desc.writable,
            enumerable=current.enumerable,
            configurable=current.configurable,
        )
    else:
        replacement = current.copy()
        for name in ("value", "writable", "get", "set"):
            field = getattr(desc, name)
            if field is not None:
                setattr(replacement, name, field)
    if desc.enumerable is not None:
        replacement.enumerable = desc.enumerable
    if desc.configurable is not None:
        replacement.configurable = desc.configurable
    properties[key] = replacement.complete()
    return True
