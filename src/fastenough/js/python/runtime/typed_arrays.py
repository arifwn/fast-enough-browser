"""The TypedArray exotic object (``sec-typedarray-exotic-objects``).

Its internal methods treat every *canonical numeric string* key as an
element (or as nothing, when it is no valid index), and every other key as
an ordinary property. Ordinary objects are not touched by this.

No length is cached: :meth:`TypedArrayObject.length` computes it from the
buffer each time, which is the specification's "with buffer witness record"
taken at that moment. A callback that detaches or resizes the buffer is so
seen by whatever asks next.
"""

from __future__ import annotations

import math
from typing import Any, ClassVar

from fastenough.js.api.values import Null, Undefined

from . import conversions
from .buffers import ArrayBufferObject, ElementType
from .descriptors import PropertyDescriptor
from .errors import throw_range_error
from .objects import Internal, JSObject, array_index, ordinary_own_property_keys
from .surrounding import current_agent

__all__ = ["MAX_KEYS", "TypedArrayObject", "numeric_key"]

#: The most element keys ``[[OwnPropertyKeys]]`` makes strings of.
MAX_KEYS = 1 << 24
_DIGITS = frozenset("0123456789")


def numeric_key(key: Any) -> float | None:
    """``CanonicalNumericIndexString`` of a property key, ``None`` for a
    symbol and for a string that is not one.
    """
    if type(key) is not str or not key:
        return None
    first = key[0]
    if first in _DIGITS:
        if (
            len(key) <= 15
            and key.isascii()
            and key.isdigit()
            and (first != "0" or len(key) == 1)
        ):
            return float(int(key))
    elif first not in "-IN":
        return None
    return conversions.canonical_numeric_index_string(key)


class TypedArrayObject(JSObject):
    """A TypedArray. ``fixed_length`` is ``None`` for one that tracks the
    length of its resizable buffer (``auto``).
    """

    __slots__ = ("buffer", "byte_offset", "element", "fixed_length", "name")

    #: The getters of ``%TypedArray%.prototype`` that run no JS and never
    #: throw for a typed array (``builtins/typed_array.py`` fills it).
    own_getters: ClassVar[set[Any]] = set()

    def __init__(self, prototype: Any, name: str, element: ElementType) -> None:
        super().__init__(prototype)
        #: ``[[TypedArrayName]]``.
        self.name = name
        self.element = element
        self.buffer: ArrayBufferObject
        self.byte_offset = 0
        self.fixed_length: int | None = 0

    def view_buffer(
        self, buffer: ArrayBufferObject, byte_offset: int, length: int | None
    ) -> None:
        self.buffer = buffer
        self.byte_offset = byte_offset
        self.fixed_length = length

    def length(self) -> int | None:
        """``TypedArrayLength``, or ``None`` when ``IsTypedArrayOutOfBounds``
        (a detached buffer included).
        """
        buffer = self.buffer
        if buffer.data is None:
            return None
        available = buffer.byte_length - self.byte_offset
        fixed = self.fixed_length
        if fixed is None:
            return available // self.element.size if available >= 0 else None
        return fixed if fixed * self.element.size <= available else None

    def is_fixed_length(self) -> bool:
        """``IsTypedArrayFixedLength``."""
        return (
            self.fixed_length is not None and self.buffer.max_byte_length is None
        )  # fmt: skip

    def index_of_key(self, number: float) -> int | None:
        """``IsValidIntegerIndex``: the index, or ``None``."""
        length = self.length()
        if (
            length is None
            or not 0 <= number < length
            or number != int(number)
            or (number == 0 and math.copysign(1.0, number) < 0)
        ):
            return None
        return int(number)

    def element_at(self, index: int) -> Any:
        """``TypedArrayGetElement`` of an integer index."""
        length = self.length()
        if length is None or not 0 <= index < length:
            return Undefined
        element = self.element
        return element.read(
            self.buffer.view, self.byte_offset + index * element.size
        )  # fmt: skip

    def store(self, index: int, value: Any) -> None:
        """Write a converted value, if ``index`` is (still) valid."""
        length = self.length()
        if length is not None and 0 <= index < length:
            element = self.element
            start = self.byte_offset + index * element.size
            self.buffer.view[start : start + element.size] = element.pack(value)

    def set_element(self, number: float, value: Any) -> Internal:
        """``TypedArraySetElement``."""
        element = self.element
        if type(value) is not float or element.content != "number":
            value = yield element.convert(value)
        index = self.index_of_key(number)
        if index is not None:
            self.store(index, value)

    def _element_property(self, number: float) -> PropertyDescriptor | None:
        index = self.index_of_key(number)
        if index is None:
            return None
        return PropertyDescriptor(self.element_at(index), True, True, True)

    # Internal methods

    def prevent_extensions(self) -> Internal:
        yield from ()
        if not self.is_fixed_length():
            return False
        self.extensible = False
        return True

    def get_own_property(self, key: Any) -> Internal:
        yield from ()
        number = numeric_key(key)
        if number is not None:
            return self._element_property(number)
        prop = self.properties.get(key)
        return None if prop is None else prop.copy()

    def has_property(self, key: Any) -> Internal:
        number = numeric_key(key)
        if number is not None:
            return self.index_of_key(number) is not None
        return (yield JSObject.has_property(self, key))

    def define_own_property(self, key: Any, desc: PropertyDescriptor) -> Internal:
        number = numeric_key(key)
        if number is None:
            return self._define(key, desc)
        if (
            self.index_of_key(number) is None
            or desc.configurable is False
            or desc.enumerable is False
            or desc.is_accessor()
            or desc.writable is False
        ):
            return False
        if desc.value is not None:
            yield self.set_element(number, desc.value)
        return True

    def get_exotic_now(self, key: Any) -> Any:
        """An element, a data property, or what a getter in
        :attr:`own_getters` gives.
        """
        index = array_index(key)
        if index is not None:
            return self.element_at(index)
        if numeric_key(key) is not None:
            return None
        obj: Any = self
        while True:
            prop = obj.properties.get(key)
            if prop is not None:
                break
            obj = obj.prototype
            if obj is Null:
                return Undefined
            if not obj.plain_get:
                return None
        value = prop.value
        if value is None:
            behaviour = getattr(prop.get, "behaviour", None)
            if behaviour in self.own_getters:
                return behaviour(self, [], Undefined)
        return value

    def get(self, key: Any, receiver: Any) -> Internal:
        number = numeric_key(key)
        if number is not None:
            index = self.index_of_key(number)
            if index is None:
                return Undefined
            element = self.element
            return element.read(
                self.buffer.view, self.byte_offset + index * element.size
            )  # fmt: skip
        # A shortcut for what a new typed array does not have itself, such as
        # ``length``: straight to the prototype.
        if key not in self.properties and self.prototype is not Null:
            return (yield self.prototype.get(key, receiver))
        return (yield JSObject.get(self, key, receiver))

    def set(self, key: Any, value: Any, receiver: Any) -> Internal:
        number = numeric_key(key)
        if number is not None:
            if receiver is self:
                element = self.element
                if type(value) is not float or element.content != "number":
                    value = yield element.convert(value)
                index = self.index_of_key(number)
                if index is not None:
                    start = self.byte_offset + index * element.size
                    self.buffer.view[start : start + element.size] = element.pack(value)
                return True
            if self.index_of_key(number) is None:
                return True
        return (yield JSObject.set(self, key, value, receiver))

    def delete(self, key: Any) -> Internal:
        number = numeric_key(key)
        if number is not None:
            yield from ()
            return self.index_of_key(number) is None
        return (yield JSObject.delete(self, key))

    def own_property_keys(self) -> Internal:
        yield from ()
        length = self.length() or 0
        if length > MAX_KEYS:
            raise throw_range_error("Too many properties to enumerate")
        agent = current_agent()
        keys: list[Any] = []
        for start in range(0, length, 4096):
            end = min(start + 4096, length)
            agent.charge((end - start) >> 6)
            keys.extend(map(str, range(start, end)))
        return keys + ordinary_own_property_keys(self)
