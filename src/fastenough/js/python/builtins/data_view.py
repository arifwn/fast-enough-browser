"""``DataView`` (``sec-dataview-objects``). The object is
``runtime/buffers.py``.
"""

from __future__ import annotations

from typing import Any

from fastenough.js.api.values import Undefined
from fastenough.js.python.runtime import conversions, operations
from fastenough.js.python.runtime.buffers import (
    ELEMENT_TYPES,
    ArrayBufferObject,
    DataViewObject,
    ElementType,
)
from fastenough.js.python.runtime.descriptors import PropertyDescriptor
from fastenough.js.python.runtime.errors import throw_range_error, throw_type_error
from fastenough.js.python.runtime.functions import arg
from fastenough.js.python.runtime.objects import JSObject
from fastenough.js.python.runtime.symbols import TO_STRING_TAG

from ._install import constructor, getter, method

#: The names of the getters and setters, and their element types.
_ACCESSORS = (
    "BigInt64",
    "BigUint64",
    "Float16",
    "Float32",
    "Float64",
    "Int16",
    "Int32",
    "Int8",
    "Uint16",
    "Uint32",
    "Uint8",
)


def data_view_constructor(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-dataview-buffer-byteoffset-bytelength``."""
    if new_target is Undefined:
        raise throw_type_error("Constructor DataView requires 'new'")
    buffer = arg(args, 0)
    if not isinstance(buffer, ArrayBufferObject):
        raise throw_type_error("First argument to DataView must be an ArrayBuffer")
    offset = yield conversions.to_index(arg(args, 1))
    _check_attached(buffer)
    if offset > buffer.byte_length:
        raise throw_range_error("Start offset is outside the bounds of the buffer")
    byte_length = arg(args, 2)
    length: int | None
    if byte_length is Undefined:
        length = (
            None
            if buffer.max_byte_length is not None
            else buffer.byte_length - offset
        )  # fmt: skip
    else:
        length = yield conversions.to_index(byte_length)
        if offset + length > buffer.byte_length:
            raise throw_range_error("Invalid DataView length")
    prototype = yield operations.get_prototype_from_constructor(
        new_target, "%DataView.prototype%"
    )
    # Reading ``prototype`` may have run JS.
    _check_attached(buffer)
    if offset > buffer.byte_length:
        raise throw_range_error("Start offset is outside the bounds of the buffer")
    if byte_length is not Undefined and offset + length > buffer.byte_length:
        raise throw_range_error("Invalid DataView length")
    return DataViewObject(prototype, buffer, offset, length)


def _check_attached(buffer: ArrayBufferObject) -> None:
    if buffer.data is None:
        raise throw_type_error("Cannot perform DataView on a detached ArrayBuffer")


def _require(this: Any) -> DataViewObject:
    """``RequireInternalSlot(this, [[DataView]])``."""
    if not isinstance(this, DataViewObject):
        raise throw_type_error("this is not a DataView")
    return this


def _view_length(view: DataViewObject) -> int:
    length = view.length()
    if length is None:
        raise throw_type_error(
            "Cannot perform operation on a detached or out of bounds ArrayBuffer"
        )
    return length


def _position(view: DataViewObject, index: int, size: int) -> int:
    """The offset in the buffer of ``size`` bytes at ``index`` of the view."""
    if index + size > _view_length(view):
        raise throw_range_error("Offset is outside the bounds of the DataView")
    return view.byte_offset + index


def _get_value(element: ElementType) -> Any:
    """``GetViewValue`` (``sec-getviewvalue``), as a method."""

    def behaviour(this: Any, args: list[Any], new_target: Any) -> Any:
        view = _require(this)
        index = yield conversions.to_index(arg(args, 0))
        little = conversions.to_boolean(arg(args, 1))
        position = _position(view, index, element.size)
        return element.read(view.buffer.view, position, little)

    return behaviour


def _set_value(element: ElementType) -> Any:
    """``SetViewValue`` (``sec-setviewvalue``), as a method."""

    def behaviour(this: Any, args: list[Any], new_target: Any) -> Any:
        view = _require(this)
        index = yield conversions.to_index(arg(args, 0))
        value = yield element.convert(arg(args, 1))
        little = conversions.to_boolean(arg(args, 2))
        position = _position(view, index, element.size)
        view.buffer.view[position : position + element.size] = element.pack(
            value, little
        )
        return Undefined

    return behaviour


def buffer_getter(this: Any, args: list[Any], new_target: Any) -> Any:
    return _require(this).buffer


# Both give 0 for a view out of bounds, as the current draft and test262 have
# it; ES2025 and V8 throw a TypeError.


def byte_length(this: Any, args: list[Any], new_target: Any) -> Any:
    return float(_require(this).length() or 0)


def byte_offset(this: Any, args: list[Any], new_target: Any) -> Any:
    view = _require(this)
    return 0.0 if view.length() is None else float(view.byte_offset)


def install(realm: Any) -> None:
    intrinsics = realm.intrinsics
    prototype = JSObject(intrinsics["%Object.prototype%"])
    intrinsics["%DataView.prototype%"] = prototype
    constructor(realm, "DataView", data_view_constructor, 1, prototype)
    for name, behaviour in (
        ("buffer", buffer_getter),
        ("byteLength", byte_length),
        ("byteOffset", byte_offset),
    ):
        getter(realm, prototype, name, behaviour)
    for name in _ACCESSORS:
        element = ELEMENT_TYPES[name]
        method(realm, prototype, f"get{name}", _get_value(element), 1)
        method(realm, prototype, f"set{name}", _set_value(element), 2)
    prototype.properties[TO_STRING_TAG] = PropertyDescriptor(
        "DataView", False, False, True
    )
