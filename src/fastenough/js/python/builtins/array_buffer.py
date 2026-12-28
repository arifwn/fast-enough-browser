"""``ArrayBuffer`` (``sec-arraybuffer-objects``), with resizable buffers and
``transfer``. The buffer itself is ``runtime/buffers.py``.

``SharedArrayBuffer`` and ``Atomics`` are not here: they need workers.
"""

from __future__ import annotations

from typing import Any

from fastenough.js.api.values import Undefined
from fastenough.js.python.runtime import conversions, operations
from fastenough.js.python.runtime.buffers import (
    ArrayBufferObject,
    DataViewObject,
    allocate_array_buffer,
    reallocate_array_buffer,
)
from fastenough.js.python.runtime.descriptors import PropertyDescriptor
from fastenough.js.python.runtime.errors import throw_range_error, throw_type_error
from fastenough.js.python.runtime.functions import arg
from fastenough.js.python.runtime.objects import JSObject
from fastenough.js.python.runtime.surrounding import current_agent, current_realm
from fastenough.js.python.runtime.symbols import SPECIES, TO_STRING_TAG
from fastenough.js.python.runtime.typed_arrays import TypedArrayObject

from ._install import constructor, getter, method


def _buffer(this: Any, method_name: str) -> ArrayBufferObject:
    """``RequireInternalSlot(this, [[ArrayBufferData]])``."""
    if not isinstance(this, ArrayBufferObject):
        raise throw_type_error(f"{method_name} requires an ArrayBuffer")
    return this


def array_buffer_constructor(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-arraybuffer-length``."""
    if new_target is Undefined:
        raise throw_type_error("Constructor ArrayBuffer requires 'new'")
    length = yield conversions.to_index(arg(args, 0))
    max_length = None
    options = arg(args, 1)
    if isinstance(options, JSObject):
        requested = yield operations.get(options, "maxByteLength")
        if requested is not Undefined:
            max_length = yield conversions.to_index(requested)
    if max_length is not None and length > max_length:
        raise throw_range_error("Invalid array buffer max length")
    prototype = yield operations.get_prototype_from_constructor(
        new_target, "%ArrayBuffer.prototype%"
    )
    return allocate_array_buffer(current_realm(), prototype, length, max_length)


def is_view(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-arraybuffer.isview``."""
    return isinstance(arg(args, 0), (TypedArrayObject, DataViewObject))


def species(this: Any, args: list[Any], new_target: Any) -> Any:
    """``get ArrayBuffer [ %Symbol.species% ]``."""
    return this


def byte_length(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-get-arraybuffer.prototype.bytelength``; 0 when detached."""
    return float(_buffer(this, "byteLength").byte_length)


def max_byte_length(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-get-arraybuffer.prototype.maxbytelength``."""
    buffer = _buffer(this, "maxByteLength")
    if buffer.data is None:
        return 0.0
    if buffer.max_byte_length is None:
        return float(buffer.byte_length)
    return float(buffer.max_byte_length)


def resizable(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-get-arraybuffer.prototype.resizable``."""
    return _buffer(this, "resizable").max_byte_length is not None


def detached(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-get-arraybuffer.prototype.detached``."""
    return _buffer(this, "detached").data is None


def resize(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-arraybuffer.prototype.resize``."""
    buffer = _buffer(this, "resize")
    if buffer.max_byte_length is None:
        raise throw_type_error("resize requires a resizable ArrayBuffer")
    length = yield conversions.to_index(arg(args, 0))
    if buffer.data is None:
        raise throw_type_error("Cannot resize a detached ArrayBuffer")
    if length > buffer.max_byte_length:
        raise throw_range_error("Invalid length parameter")
    current_agent().charge(abs(length - buffer.byte_length) >> 10)
    buffer.resize(length)
    return Undefined


def array_buffer_slice(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-arraybuffer.prototype.slice``."""
    buffer = _buffer(this, "slice")
    if buffer.data is None:
        raise throw_type_error("Cannot slice a detached ArrayBuffer")
    length = buffer.byte_length
    first = yield clamped_index(arg(args, 0), length)
    end = arg(args, 1)
    final = length if end is Undefined else (yield clamped_index(end, length))
    new_length = max(final - first, 0)
    intrinsic = current_realm().intrinsics["%ArrayBuffer%"]
    ctor = yield operations.species_constructor(buffer, intrinsic)
    new = yield operations.construct(ctor, [float(new_length)])
    if not isinstance(new, ArrayBufferObject):
        raise throw_type_error("Species constructor did not return an ArrayBuffer")
    if new.data is None:
        raise throw_type_error("Species constructor returned a detached buffer")
    if new is buffer:
        raise throw_type_error("Species constructor returned the same ArrayBuffer")
    if new.byte_length < new_length:
        raise throw_type_error("Species constructor returned a buffer too small")
    if buffer.data is None:
        raise throw_type_error("Cannot slice a detached ArrayBuffer")
    current = buffer.byte_length
    if first < current:
        count = min(new_length, current - first)
        current_agent().charge(count >> 10)
        new.view[0:count] = buffer.view[first : first + count]
    return new


def clamped_index(value: Any, length: int) -> Any:
    """``ToClampedIndex``: a relative index held within ``0`` and ``length``."""
    relative = yield conversions.to_integer_or_infinity(value)
    if relative < 0:
        return int(max(length + relative, 0))
    return int(min(relative, length))


def _copy_and_detach(this: Any, new_length: Any, preserve: bool) -> Any:
    """``ArrayBufferCopyAndDetach`` (``sec-arraybuffercopyanddetach``). The
    bytes are copied, so a view a host holds does not alias the new buffer.
    """
    buffer = _buffer(this, "transfer")
    if new_length is Undefined:
        length = buffer.byte_length
    else:
        length = yield conversions.to_index(new_length)
    if buffer.data is None:
        raise throw_type_error("Cannot transfer a detached ArrayBuffer")
    max_length = buffer.max_byte_length if preserve else None
    if max_length is not None and length > max_length:
        raise throw_range_error("Invalid array buffer max length")
    realm = current_realm()
    prototype = realm.intrinsics["%ArrayBuffer.prototype%"]
    return reallocate_array_buffer(realm, buffer, prototype, length, max_length)


def transfer(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-arraybuffer.prototype.transfer``."""
    return (yield _copy_and_detach(this, arg(args, 0), True))


def transfer_to_fixed_length(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-arraybuffer.prototype.transfertofixedlength``."""
    return (yield _copy_and_detach(this, arg(args, 0), False))


def install(realm: Any) -> None:
    intrinsics = realm.intrinsics
    prototype = JSObject(intrinsics["%Object.prototype%"])
    intrinsics["%ArrayBuffer.prototype%"] = prototype
    buffer = constructor(realm, "ArrayBuffer", array_buffer_constructor, 1, prototype)
    method(realm, buffer, "isView", is_view, 1)
    getter(realm, buffer, SPECIES, species)
    for name, behaviour in (
        ("byteLength", byte_length),
        ("detached", detached),
        ("maxByteLength", max_byte_length),
        ("resizable", resizable),
    ):
        getter(realm, prototype, name, behaviour)
    for name, behaviour, length in (
        ("resize", resize, 1),
        ("slice", array_buffer_slice, 2),
        ("transfer", transfer, 0),
        ("transferToFixedLength", transfer_to_fixed_length, 0),
    ):
        method(realm, prototype, name, behaviour, length)
    prototype.properties[TO_STRING_TAG] = PropertyDescriptor(
        "ArrayBuffer", False, False, True
    )
