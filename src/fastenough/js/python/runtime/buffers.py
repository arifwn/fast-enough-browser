"""ArrayBuffers and the element types of typed arrays and ``DataView``
(``sec-arraybuffer-objects``).

A buffer's bytes are a ``bytearray`` that is never resized: a resizable
buffer allocates ``maxByteLength`` bytes and keeps its length apart. So a
``memoryview`` of the storage can stay with the buffer and with a host
(``js.api``) without ``BufferError``. All bulk writes go through the
buffer's ``memoryview``, where a wrong length raises instead of resizing the
storage behind everyone's back.

The bytes of all buffers an agent holds are bounded by ``Limits.memory``, or
by :data:`MAX_BUFFER_MEMORY` without one: past it, allocating throws the
``RangeError`` V8 gives.
"""

from __future__ import annotations

import gc
import math
import struct
from typing import Any
from weakref import WeakKeyDictionary

from fastenough.js.api.values import BigInt

from . import conversions
from .errors import throw_range_error
from .objects import JSObject

__all__ = [
    "ELEMENT_TYPES",
    "MAX_BUFFER_MEMORY",
    "ArrayBufferObject",
    "DataViewObject",
    "ElementType",
    "allocate_array_buffer",
    "detach_array_buffer",
    "reallocate_array_buffer",
]

#: The bytes one agent's buffers may hold when ``Limits.memory`` is ``None``.
MAX_BUFFER_MEMORY = 1 << 30
#: Bytes zeroed at a time.
_BLOCK = 1 << 20

#: The bytes each agent's live buffers hold, as a one-item list.
_USED: WeakKeyDictionary[Any, list[int]] = WeakKeyDictionary()


class ArrayBufferObject(JSObject):
    """An ArrayBuffer. ``data`` is ``None`` once detached."""

    __slots__ = (
        "_accounted",
        "_used",
        "byte_length",
        "data",
        "max_byte_length",
        "view",
    )

    def __init__(
        self,
        prototype: Any,
        data: bytearray,
        byte_length: int,
        max_byte_length: int | None,
        used: list[int],
    ) -> None:
        super().__init__(prototype)
        self.data: bytearray | None = data
        self.view: memoryview | None = memoryview(data)
        self.byte_length = byte_length
        #: ``None`` for a buffer of fixed length.
        self.max_byte_length = max_byte_length
        self._used = used
        self._accounted = len(data)

    def __del__(self) -> None:
        used = getattr(self, "_used", None)
        if used is not None:
            used[0] -= self._accounted

    def resize(self, length: int) -> None:
        """Set the length of a resizable buffer, ``length`` within its
        maximum. New bytes and those cut off are zero.
        """
        view = self.view
        assert view is not None
        old = self.byte_length
        # Both ways: a host's view can write into the part that is cut off.
        low, high = min(old, length), max(old, length)
        zeros = memoryview(bytes(min(high - low, _BLOCK)))
        for start in range(low, high, _BLOCK):
            end = min(start + _BLOCK, high)
            view[start:end] = zeros[: end - start]
        self.byte_length = length


def allocate_array_buffer(
    realm: Any,
    prototype: Any,
    length: int,
    max_length: int | None = None,
    *,
    charge: bool = True,
) -> ArrayBufferObject:
    """A new zero-filled buffer, the memory part of ``AllocateArrayBuffer``
    (``sec-allocatearraybuffer``). ``charge`` is false outside a run.
    """
    capacity = length if max_length is None else max_length
    agent = realm.agent
    used = _USED.setdefault(agent, [0])
    limit = agent.limits.memory
    if limit is None:
        limit = MAX_BUFFER_MEMORY
    if used[0] + capacity > limit:
        if capacity <= limit:
            if charge:
                agent.charge(10_000)  # a full collection is not free
            gc.collect()  # dead buffers in cycles still count until collected
        if used[0] + capacity > limit:
            raise throw_range_error("Array buffer allocation failed", realm)
    if charge:
        agent.charge(capacity >> 12)
    try:
        data = bytearray(capacity)
    except (MemoryError, OverflowError):
        raise throw_range_error("Array buffer allocation failed", realm) from None
    used[0] += capacity
    return ArrayBufferObject(prototype, data, length, max_length, used)


def reallocate_array_buffer(
    realm: Any,
    buffer: ArrayBufferObject,
    prototype: Any,
    length: int,
    max_length: int | None,
) -> ArrayBufferObject:
    """A new buffer that starts with ``buffer``'s bytes, and ``buffer``
    detached. The old bytes stop counting against the limit first, so a
    buffer of over half the limit can be transferred.
    """
    held, buffer._accounted = buffer._accounted, 0
    buffer._used[0] -= held
    new = None
    try:
        new = allocate_array_buffer(realm, prototype, length, max_length)
    finally:  # bookkeeping: must run on termination too
        if new is None:
            buffer._accounted = held
            buffer._used[0] += held
    count = min(length, buffer.byte_length)
    new.view[0:count] = buffer.view[0:count]
    detach_array_buffer(buffer)
    return new


def detach_array_buffer(buffer: ArrayBufferObject) -> None:
    """``DetachArrayBuffer`` (``sec-detacharraybuffer``). Views a host holds
    keep the old bytes, which nothing else sees any more.
    """
    buffer.data = None
    buffer.view = None
    buffer.byte_length = 0
    buffer._used[0] -= buffer._accounted
    buffer._accounted = 0


class ElementType:
    """A row of the table of TypedArray constructors (``table-the-typedarray-
    constructors``): how an element is converted, read and written.

    Writing is ``pack(value)`` with a value that :meth:`convert` gave; reading
    gives an engine value, a Number (``float``) or a ``BigInt``.
    """

    __slots__ = ("_big", "_clamp", "_get", "_mask", "_put", "content", "name", "size")

    def __init__(
        self,
        name: str,
        get: str,
        put: str,
        *,
        content: str = "number",
        clamp: bool = False,
    ) -> None:
        self.name = name
        #: ``"number"`` or ``"bigint"`` (``[[ContentType]]``).
        self.content = content
        self._clamp = clamp
        self._get = (struct.Struct("<" + get), struct.Struct(">" + get))
        self._put = (struct.Struct("<" + put), struct.Struct(">" + put))
        self.size = self._get[0].size
        self._big = content == "bigint"
        #: The bits kept of an integer, or ``None`` for a float type.
        self._mask = None if put in "efd" else (1 << (8 * self.size)) - 1

    def read(self, view: Any, offset: int, little: bool = True) -> Any:
        """``GetValueFromBuffer`` (``sec-getvaluefrombuffer``)."""
        value = self._get[0 if little else 1].unpack_from(view, offset)[0]
        return BigInt(value) if self._big else float(value)

    def read_all(self, view: Any) -> list[Any]:
        """The elements of a ``memoryview`` of a whole number of them."""
        unpacked = self._get[0].iter_unpack(view)
        if self._big:
            return [BigInt(value) for (value,) in unpacked]
        return [float(value) for (value,) in unpacked]

    def convert(self, value: Any) -> Any:
        """``ToNumber`` or ``ToBigInt`` as the content type asks: a
        generator for the driver.
        """
        if self._big:
            return conversions.to_big_int(value)
        return conversions.to_number(value)

    def pack(self, value: Any, little: bool = True) -> bytes:
        """``NumericToRawBytes`` (``sec-numerictorawbytes``)."""
        put = self._put[0 if little else 1]
        mask = self._mask
        if mask is not None:
            if self._big:
                return put.pack(value & mask)
            if self._clamp:
                if not value > 0:  # NaN too
                    return put.pack(0)
                return put.pack(255 if value >= 255 else round(value))
            return put.pack(int(value) & mask if math.isfinite(value) else 0)
        try:
            return put.pack(value)
        except OverflowError:  # past the largest finite value of the format
            return put.pack(math.copysign(math.inf, value))


ELEMENT_TYPES: dict[str, ElementType] = {
    element.name: element
    for element in (
        ElementType("Int8", "b", "B"),
        ElementType("Uint8", "B", "B"),
        ElementType("Uint8C", "B", "B", clamp=True),
        ElementType("Int16", "h", "H"),
        ElementType("Uint16", "H", "H"),
        ElementType("Int32", "i", "I"),
        ElementType("Uint32", "I", "I"),
        ElementType("BigInt64", "q", "Q", content="bigint"),
        ElementType("BigUint64", "Q", "Q", content="bigint"),
        ElementType("Float16", "e", "e"),
        ElementType("Float32", "f", "f"),
        ElementType("Float64", "d", "d"),
    )
}


class DataViewObject(JSObject):
    """A DataView. ``fixed_length`` is ``None`` for one that tracks the
    length of its resizable buffer (``auto``).
    """

    __slots__ = ("buffer", "byte_offset", "fixed_length")

    def __init__(
        self,
        prototype: Any,
        buffer: ArrayBufferObject,
        byte_offset: int,
        fixed_length: int | None,
    ) -> None:
        super().__init__(prototype)
        self.buffer = buffer
        self.byte_offset = byte_offset
        self.fixed_length = fixed_length

    def length(self) -> int | None:
        """``GetViewByteLength``, or ``None`` if the view is out of bounds
        (``IsViewOutOfBounds``), a detached buffer included.
        """
        buffer = self.buffer
        if buffer.data is None:
            return None
        available = buffer.byte_length - self.byte_offset
        if self.fixed_length is None:
            return available if available >= 0 else None
        return self.fixed_length if self.fixed_length <= available else None
