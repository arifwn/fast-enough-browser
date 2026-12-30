"""``%TypedArray%``, its prototype and the twelve constructors
(``sec-typedarray-objects``). The exotic object is
``runtime/typed_arrays.py``.

A method re-reads the length (:meth:`TypedArrayObject.length`) where the
specification takes a new buffer witness record, since a callback or a
conversion before that point may have detached or resized the buffer. Bulk
work that runs no JS goes over the bytes in chunks and charges the agent for
each, so the step budget and ``interrupt()`` still reach it.
"""

from __future__ import annotations

import math
from bisect import bisect_left, bisect_right
from collections.abc import Iterator
from typing import Any

from fastenough.js.api.values import BigInt, Undefined
from fastenough.js.python.runtime import (
    bigints,
    comparison,
    conversions,
    numbers,
    operations,
)
from fastenough.js.python.runtime.buffers import (
    ELEMENT_TYPES,
    ArrayBufferObject,
    ElementType,
    allocate_array_buffer,
)
from fastenough.js.python.runtime.descriptors import PropertyDescriptor
from fastenough.js.python.runtime.errors import throw_range_error, throw_type_error
from fastenough.js.python.runtime.exotics import ArrayObject
from fastenough.js.python.runtime.functions import (
    active_function,
    arg,
    create_builtin_function,
)
from fastenough.js.python.runtime.objects import JSObject
from fastenough.js.python.runtime.strings import check_string_length
from fastenough.js.python.runtime.surrounding import current_agent, current_realm
from fastenough.js.python.runtime.symbols import ITERATOR, SPECIES, TO_STRING_TAG
from fastenough.js.python.runtime.typed_arrays import MAX_KEYS, TypedArrayObject

from ._install import constructor, getter, method
from .array import ArrayIterator, _merge_sort, iterator_next
from .array_buffer import clamped_index

#: The elements handled between two charges of bulk work.
_CHUNK = 4096

#: ``Constructor Name`` and element type (``table-the-typedarray-constructors``).
_TYPES = (
    ("Int8Array", "Int8"),
    ("Uint8Array", "Uint8"),
    ("Uint8ClampedArray", "Uint8C"),
    ("Int16Array", "Int16"),
    ("Uint16Array", "Uint16"),
    ("Int32Array", "Int32"),
    ("Uint32Array", "Uint32"),
    ("BigInt64Array", "BigInt64"),
    ("BigUint64Array", "BigUint64"),
    ("Float16Array", "Float16"),
    ("Float32Array", "Float32"),
    ("Float64Array", "Float64"),
)


# Bytes of a typed array, for work that runs no JS


def _chunks(start: int, end: int) -> Iterator[tuple[int, int]]:
    """``start`` to ``end`` in runs of at most ``_CHUNK``, each charged."""
    agent = current_agent()
    for low in range(start, end, _CHUNK):
        high = min(low + _CHUNK, end)
        agent.charge((high - low) >> 6)
        yield low, high


def _bytes(ta: TypedArrayObject, start: int, end: int) -> memoryview:
    """The storage of elements ``start`` to ``end``, which must be valid."""
    size = ta.element.size
    offset = ta.byte_offset
    return ta.buffer.view[offset + start * size : offset + end * size]


def _values(ta: TypedArrayObject, start: int, end: int) -> list[Any]:
    values: list[Any] = []
    for low, high in _chunks(start, end):
        values += ta.element.read_all(_bytes(ta, low, high))
    return values


def _short(length: int, what: str) -> None:
    """Refuse to make a Python object of each of too many elements."""
    if length > MAX_KEYS:
        raise throw_range_error(f"Typed array is too long to {what}")


def _convert(
    element: ElementType, data: memoryview, target: TypedArrayObject, start: int
) -> None:
    """Write the ``element`` values in ``data`` from ``target``'s element
    ``start``, a chunk at a time.
    """
    size = element.size
    for low, high in _chunks(0, len(data) // size):
        _write(target, start + low, element.read_all(data[low * size : high * size]))


def _write(ta: TypedArrayObject, start: int, values: list[Any]) -> None:
    """Write converted values from element ``start``, all in bounds."""
    pack = ta.element.pack
    for low, high in _chunks(0, len(values)):
        data = b"".join(map(pack, values[low:high]))
        _bytes(ta, start + low, start + high)[:] = data


def _copy_bytes(
    target: memoryview, to: int, source: memoryview, start: int, count: int
) -> None:
    """Copy bytes, charged; ``source`` must not overlap the target."""
    for low, high in _chunks(0, count):
        target[to + low : to + high] = source[start + low : start + high]


# Creating


def _require(this: Any) -> TypedArrayObject:
    """``RequireInternalSlot(this, [[TypedArrayName]])``."""
    if not isinstance(this, TypedArrayObject):
        raise throw_type_error("this is not a typed array")
    return this


def _bounds(ta: TypedArrayObject) -> int:
    """``ValidateTypedArrayBounds``: the length."""
    length = ta.length()
    if length is None:
        raise throw_type_error(
            "Cannot perform operation on a detached or out of bounds ArrayBuffer"
        )
    return length


def _validate(this: Any) -> tuple[TypedArrayObject, int]:
    """``ValidateTypedArray``."""
    ta = _require(this)
    return ta, _bounds(ta)


def _allocate(new_target: Any, name: str) -> Any:
    """``AllocateTypedArray`` without the buffer."""
    prototype = yield operations.get_prototype_from_constructor(
        new_target, f"%{name}.prototype%"
    )
    return TypedArrayObject(prototype, name, _ELEMENT_OF[name])


def _new_buffer(length: int) -> ArrayBufferObject:
    realm = current_realm()
    prototype = realm.intrinsics["%ArrayBuffer.prototype%"]
    return allocate_array_buffer(realm, prototype, length)


def _allocate_buffer(ta: TypedArrayObject, length: int) -> None:
    """``AllocateTypedArrayBuffer``."""
    ta.view_buffer(_new_buffer(length * ta.element.size), 0, length)


def _create(ctor: Any, args: list[Any]) -> Any:
    """``TypedArrayCreateFromConstructor``."""
    result = yield operations.construct(ctor, args)
    _, length = _validate(result)
    if len(args) == 1 and type(args[0]) is float and length < args[0]:
        raise throw_type_error("Derived TypedArray constructor created a short array")
    return result


def _species_create(exemplar: TypedArrayObject, args: list[Any]) -> Any:
    """``TypedArraySpeciesCreate``."""
    default = current_realm().intrinsics[f"%{exemplar.name}%"]
    ctor = yield operations.species_constructor(exemplar, default)
    result = yield _create(ctor, args)
    if result.element.content != exemplar.element.content:
        raise throw_type_error("Content type mismatch")
    return result


def _create_same_type(exemplar: TypedArrayObject, length: int) -> Any:
    """``TypedArrayCreateSameType``."""
    ctor = current_realm().intrinsics[f"%{exemplar.name}%"]
    return _create(ctor, [float(length)])


def _from_typed_array(ta: TypedArrayObject, source: TypedArrayObject) -> None:
    """``InitializeTypedArrayFromTypedArray``."""
    length = _bounds(source)
    element = ta.element
    if element is not source.element and element.content != source.element.content:
        # The specification allocates first, which a script can tell only by
        # the error it gets when both fail.
        _new_buffer(length * element.size)
        raise throw_type_error("Content type mismatch")
    _allocate_buffer(ta, length)
    if element is source.element:
        _copy_bytes(
            ta.buffer.view,
            0,
            source.buffer.view,
            source.byte_offset,
            length * element.size,
        )
    else:
        _convert(source.element, _bytes(source, 0, length), ta, 0)


def _from_buffer(
    ta: TypedArrayObject, buffer: ArrayBufferObject, byte_offset: Any, length: Any
) -> Any:
    """``InitializeTypedArrayFromArrayBuffer``."""
    size = ta.element.size
    offset = yield conversions.to_index(byte_offset)
    if offset % size:
        raise throw_range_error(f"Start offset should be a multiple of {size}")
    fixed = buffer.max_byte_length is None
    new_length = None
    if length is not Undefined:
        new_length = yield conversions.to_index(length)
    if buffer.data is None:
        raise throw_type_error("Cannot construct on a detached ArrayBuffer")
    available = buffer.byte_length
    if new_length is None and not fixed:
        if offset > available:
            raise throw_range_error("Start offset is outside the bounds of the buffer")
        ta.view_buffer(buffer, offset, None)
        return
    if new_length is None:
        if available % size:
            raise throw_range_error(f"Byte length should be a multiple of {size}")
        if offset > available:
            raise throw_range_error("Start offset is outside the bounds of the buffer")
        new_length = (available - offset) // size
    elif offset + new_length * size > available:
        raise throw_range_error("Invalid typed array length")
    ta.view_buffer(buffer, offset, new_length)


def _iterate(source: Any, iterator_method: Any) -> Any:
    """``IteratorToList`` of ``source``, bounded as element keys are."""
    iterator = yield operations.call(iterator_method, source)
    if not isinstance(iterator, JSObject):
        raise throw_type_error("Iterator is not an object")
    record = operations.IteratorRecord(
        iterator, (yield operations.get(iterator, "next"))
    )
    values: list[Any] = []
    while (value := (yield operations.iterator_step_value(record))) is not None:
        values.append(value)
        if len(values) > MAX_KEYS:
            raise throw_range_error("Invalid typed array length")
    return values


def _array_elements(source: Any, iterator_method: Any) -> list[Any] | None:
    """What iterating ``source`` gives, read at once, where no script can tell:
    a dense Array of data properties and the built-in iterator. ``None``
    otherwise.
    """
    if type(source) is not ArrayObject:
        return None
    intrinsics = current_realm().intrinsics
    if iterator_method is not intrinsics["%Array.prototype.values%"]:
        return None
    next_method = intrinsics["%ArrayIteratorPrototype%"].properties.get("next")
    if getattr(getattr(next_method, "value", None), "behaviour", None) is not (
        iterator_next
    ):
        return None
    properties = source.properties
    length = int(properties["length"].value)
    if length > min(len(properties), MAX_KEYS):
        return None
    values = []
    for low, high in _chunks(0, length):
        for k in range(low, high):
            prop = properties.get(str(k))
            if prop is None or prop.value is None:
                return None
            values.append(prop.value)
    return values


def _from_elements(ta: TypedArrayObject, source: Any) -> Any:
    """``InitializeTypedArrayFromElements``."""
    iterator_method = yield operations.get_method(source, ITERATOR)
    if iterator_method is not Undefined:
        values = _array_elements(source, iterator_method)
        if values is None:
            values = yield _iterate(source, iterator_method)
        length = len(values)
        _allocate_buffer(ta, length)
        if ta.element.content == "number" and all(type(v) is float for v in values):
            _write(ta, 0, values)  # no conversion runs JS
            return
    else:
        values = None
        length = yield operations.length_of_array_like(source)
        _allocate_buffer(ta, length)
    for k in range(length):
        if values is None:
            value = yield operations.get(source, str(k))
        else:
            value = values[k]
        yield ta.set_element(float(k), value)


def _typed_array_constructor(name: str) -> Any:
    """``sec-typedarray``, for one of the twelve."""

    def behaviour(this: Any, args: list[Any], new_target: Any) -> Any:
        if new_target is Undefined:
            raise throw_type_error(f"Constructor {name} requires 'new'")
        first = arg(args, 0)
        if not isinstance(first, JSObject):
            length = yield conversions.to_index(first)
            ta = yield _allocate(new_target, name)
            _allocate_buffer(ta, length)
            return ta
        ta = yield _allocate(new_target, name)
        if isinstance(first, TypedArrayObject):
            _from_typed_array(ta, first)
        elif isinstance(first, ArrayBufferObject):
            yield _from_buffer(ta, first, arg(args, 1), arg(args, 2))
        else:
            yield _from_elements(ta, first)
        return ta

    return behaviour


def abstract_constructor(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-%typedarray%``."""
    raise throw_type_error(
        f"Abstract class {active_function().initial_name} not directly constructable"
    )


def species(this: Any, args: list[Any], new_target: Any) -> Any:
    """``get %TypedArray% [ %Symbol.species% ]``."""
    return this


def from_(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-%typedarray%.from``."""
    if not comparison.is_constructor(this):
        raise throw_type_error("this is not a constructor")
    source = arg(args, 0)
    mapper = arg(args, 1)
    this_arg = arg(args, 2)
    mapping = mapper is not Undefined
    if mapping and not comparison.is_callable(mapper):
        raise throw_type_error("The mapper is not a function")
    iterator_method = yield operations.get_method(source, ITERATOR)
    if iterator_method is not Undefined:
        values = yield _iterate(source, iterator_method)
        array_like = None
        length = len(values)
    else:
        array_like = conversions.to_object(source)
        length = yield operations.length_of_array_like(array_like)
    target = yield _create(this, [float(length)])
    for k in range(length):
        if array_like is None:
            value = values[k]
        else:
            value = yield operations.get(array_like, str(k))
        if mapping:
            value = yield operations.call(mapper, this_arg, [value, float(k)])
        yield target.set_element(float(k), value)
    return target


def of(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-%typedarray%.of``."""
    if not comparison.is_constructor(this):
        raise throw_type_error("this is not a constructor")
    target = yield _create(this, [float(len(args))])
    for k, value in enumerate(args):
        yield target.set_element(float(k), value)
    return target


# Accessors


def buffer_getter(this: Any, args: list[Any], new_target: Any) -> Any:
    return _require(this).buffer


def byte_length(this: Any, args: list[Any], new_target: Any) -> Any:
    ta = _require(this)
    return float((ta.length() or 0) * ta.element.size)


def byte_offset(this: Any, args: list[Any], new_target: Any) -> Any:
    ta = _require(this)
    return 0.0 if ta.length() is None else float(ta.byte_offset)


def length_getter(this: Any, args: list[Any], new_target: Any) -> Any:
    return float(_require(this).length() or 0)


TypedArrayObject.own_getters.update(
    (buffer_getter, byte_length, byte_offset, length_getter)
)


def to_string_tag(this: Any, args: list[Any], new_target: Any) -> Any:
    return this.name if isinstance(this, TypedArrayObject) else Undefined


# Methods


def _callback(args: list[Any]) -> Any:
    callback = arg(args, 0)
    if not comparison.is_callable(callback):
        raise throw_type_error("Callback is not a function")
    return callback


def _relative(value: Any, length: int) -> Any:
    """A relative index that may be out of range (``ToAbsoluteIndex``)."""
    relative = yield conversions.to_integer_or_infinity(value)
    return relative if relative >= 0 else length + relative


def at(this: Any, args: list[Any], new_target: Any) -> Any:
    ta, length = _validate(this)
    k = yield _relative(arg(args, 0), length)
    if not 0 <= k < length:
        return Undefined
    return ta.element_at(int(k))


def copy_within(this: Any, args: list[Any], new_target: Any) -> Any:
    ta, length = _validate(this)
    to = yield clamped_index(arg(args, 0), length)
    start = yield clamped_index(arg(args, 1), length)
    end = arg(args, 2)
    final = length if end is Undefined else (yield clamped_index(end, length))
    count = min(final - start, length - to)
    if count > 0:
        length = _bounds(ta)
        count = min(count, length - start, length - to)
        if count > 0:
            current_agent().charge(count * ta.element.size >> 10)
            # memmove, as the specification's direction rule gives.
            source = bytes(_bytes(ta, start, start + count))
            _bytes(ta, to, to + count)[:] = source
    return ta


def entries(this: Any, args: list[Any], new_target: Any) -> Any:
    return _iterator(this, "entry")


def keys(this: Any, args: list[Any], new_target: Any) -> Any:
    return _iterator(this, "key")


def values(this: Any, args: list[Any], new_target: Any) -> Any:
    return _iterator(this, "value")


def _iterator(this: Any, kind: str) -> ArrayIterator:
    ta, _ = _validate(this)
    prototype = current_realm().intrinsics["%ArrayIteratorPrototype%"]
    return ArrayIterator(prototype, ta, kind)


def _test(this: Any, args: list[Any], wanted: bool) -> Any:
    ta, length = _validate(this)
    callback = _callback(args)
    for k in range(length):
        result = yield operations.call(
            callback, arg(args, 1), [ta.element_at(k), float(k), ta]
        )
        if conversions.to_boolean(result) is wanted:
            return True
    return False


def every(this: Any, args: list[Any], new_target: Any) -> Any:
    return not (yield _test(this, args, False))


def some(this: Any, args: list[Any], new_target: Any) -> Any:
    return (yield _test(this, args, True))


def fill(this: Any, args: list[Any], new_target: Any) -> Any:
    ta, length = _validate(this)
    element = ta.element
    value = yield element.convert(arg(args, 0))
    start = yield clamped_index(arg(args, 1), length)
    end = arg(args, 2)
    final = length if end is Undefined else (yield clamped_index(end, length))
    length = _bounds(ta)
    final = min(final, length)
    packed = element.pack(value)
    for low, high in _chunks(start, final):
        _bytes(ta, low, high)[:] = packed * (high - low)
    return ta


def filter_(this: Any, args: list[Any], new_target: Any) -> Any:
    ta, length = _validate(this)
    callback = _callback(args)
    kept = []
    for k in range(length):
        value = ta.element_at(k)
        selected = yield operations.call(callback, arg(args, 1), [value, float(k), ta])
        if conversions.to_boolean(selected):
            kept.append(value)
            _short(len(kept), "filter")
    result = yield _species_create(ta, [float(len(kept))])
    for n, value in enumerate(kept):
        yield result.set_element(float(n), value)
    return result


def _find(this: Any, args: list[Any], backwards: bool) -> Any:
    """``FindViaPredicate``: ``(index, value)``."""
    ta, length = _validate(this)
    predicate = _callback(args)
    for k in range(length - 1, -1, -1) if backwards else range(length):
        value = ta.element_at(k)
        found = yield operations.call(predicate, arg(args, 1), [value, float(k), ta])
        if conversions.to_boolean(found):
            return float(k), value
    return -1.0, Undefined


def find(this: Any, args: list[Any], new_target: Any) -> Any:
    return (yield _find(this, args, False))[1]


def find_index(this: Any, args: list[Any], new_target: Any) -> Any:
    return (yield _find(this, args, False))[0]


def find_last(this: Any, args: list[Any], new_target: Any) -> Any:
    return (yield _find(this, args, True))[1]


def find_last_index(this: Any, args: list[Any], new_target: Any) -> Any:
    return (yield _find(this, args, True))[0]


def for_each(this: Any, args: list[Any], new_target: Any) -> Any:
    ta, length = _validate(this)
    callback = _callback(args)
    for k in range(length):
        yield operations.call(
            callback, arg(args, 1), [ta.element_at(k), float(k), ta]
        )  # fmt: skip
    return Undefined


def _position(
    ta: TypedArrayObject, wanted: Any, start: int, end: int, zero: bool
) -> int:
    """The first index in ``start`` to ``end`` (all valid) whose element is
    ``wanted``, or -1. ``zero`` is SameValueZero, else strict equality. A
    ``wanted`` of another type than the elements matches none.
    """
    kind = BigInt if ta.element.content == "bigint" else float
    if type(wanted) is not kind:
        return -1
    nan = zero and kind is float and math.isnan(wanted)
    for low, high in _chunks(start, end):
        found = ta.element.read_all(_bytes(ta, low, high))
        for offset, value in enumerate(found):
            if value == wanted or (nan and math.isnan(value)):
                return low + offset
    return -1


def _search_start(args: list[Any], length: int) -> Any:
    """``fromIndex`` of ``indexOf`` and ``includes``."""
    n = yield conversions.to_integer_or_infinity(arg(args, 1))
    if n >= length:
        return length
    return int(n) if n >= 0 else int(max(length + n, 0))


def includes(this: Any, args: list[Any], new_target: Any) -> Any:
    ta, length = _validate(this)
    if length == 0:
        return False
    k = yield _search_start(args, length)
    wanted = arg(args, 0)
    valid = min(length, ta.length() or 0)
    # Past the elements that are left, ``Get`` gives undefined.
    if wanted is Undefined:
        return max(k, valid) < length
    return _position(ta, wanted, k, valid, True) >= 0


def index_of(this: Any, args: list[Any], new_target: Any) -> Any:
    ta, length = _validate(this)
    if length == 0:
        return -1.0
    k = yield _search_start(args, length)
    valid = min(length, ta.length() or 0)
    return float(_position(ta, arg(args, 0), k, valid, False))


def last_index_of(this: Any, args: list[Any], new_target: Any) -> Any:
    ta, length = _validate(this)
    if length == 0:
        return -1.0
    k = length - 1
    if len(args) > 1:
        relative = yield _relative(args[1], length)
        if relative < 0:
            return -1.0
        k = int(min(relative, length - 1))
    k = min(k, (ta.length() or 0) - 1)
    wanted = arg(args, 0)
    while k >= 0:
        low = max(k - _CHUNK + 1, 0)
        current_agent().charge((k + 1 - low) >> 6)
        found = ta.element.read_all(_bytes(ta, low, k + 1))
        for offset in range(len(found) - 1, -1, -1):
            if comparison.is_strictly_equal(wanted, found[offset]):
                return float(low + offset)
        k = low - 1
    return -1.0


def _text(value: Any) -> str:
    """``ToString`` of an element."""
    if type(value) is BigInt:
        return bigints.bigint_to_string(value)
    return numbers.number_to_string(value)


def join(this: Any, args: list[Any], new_target: Any) -> Any:
    ta, length = _validate(this)
    separator = arg(args, 0)
    separator = (
        "," if separator is Undefined else (yield conversions.to_string(separator))
    )
    check_string_length(max(length - 1, 0) * len(separator))
    _short(length, "join")
    valid = min(length, ta.length() or 0)
    parts: list[str] = []
    size = 0
    for low, high in _chunks(0, valid):
        texts = [_text(value) for value in ta.element.read_all(_bytes(ta, low, high))]
        size += sum(map(len, texts)) + (high - low) * len(separator)
        check_string_length(size - len(separator))
        parts += texts
    # The elements past the end read as undefined, which is empty.
    parts += [""] * (length - valid)
    return separator.join(parts)


def to_locale_string(this: Any, args: list[Any], new_target: Any) -> Any:
    ta, length = _validate(this)
    _short(length, "join")
    parts: list[str] = []
    size = 0
    for k in range(length):
        value = ta.element_at(k)
        text = ""
        if value is not Undefined:
            result = yield operations.invoke(value, "toLocaleString")
            text = yield conversions.to_string(result)
        size += len(text) + 1
        check_string_length(size - 1)
        parts.append(text)
    return ",".join(parts)


def map_(this: Any, args: list[Any], new_target: Any) -> Any:
    ta, length = _validate(this)
    callback = _callback(args)
    result = yield _species_create(ta, [float(length)])
    for k in range(length):
        mapped = yield operations.call(
            callback, arg(args, 1), [ta.element_at(k), float(k), ta]
        )
        yield result.set_element(float(k), mapped)
    return result


def _reduce(this: Any, args: list[Any], backwards: bool) -> Any:
    ta, length = _validate(this)
    callback = _callback(args)
    if length == 0 and len(args) < 2:
        raise throw_type_error("Reduce of empty array with no initial value")
    indices = iter(range(length - 1, -1, -1) if backwards else range(length))
    accumulator = args[1] if len(args) > 1 else ta.element_at(next(indices))
    for k in indices:
        accumulator = yield operations.call(
            callback, Undefined, [accumulator, ta.element_at(k), float(k), ta]
        )
    return accumulator


def reduce(this: Any, args: list[Any], new_target: Any) -> Any:
    return _reduce(this, args, False)


def reduce_right(this: Any, args: list[Any], new_target: Any) -> Any:
    return _reduce(this, args, True)


def _copy_reversed(
    source: TypedArrayObject, target: TypedArrayObject, length: int
) -> None:
    """Write ``source`` into ``target`` backwards; they may be the same."""
    size = source.element.size
    data = bytearray()
    for low, high in _chunks(0, length):
        data += _bytes(source, low, high)
    view = memoryview(data)
    for low, high in _chunks(0, length):
        _bytes(target, low, high)[:] = b"".join(
            view[(length - 1 - k) * size : (length - k) * size]
            for k in range(low, high)
        )


def reverse(this: Any, args: list[Any], new_target: Any) -> Any:
    ta, length = _validate(this)
    _copy_reversed(ta, ta, length)
    return ta


def to_reversed(this: Any, args: list[Any], new_target: Any) -> Any:
    ta, length = _validate(this)
    result = yield _create_same_type(ta, length)
    _copy_reversed(ta, result, length)
    return result


def _set_from_typed_array(
    target: TypedArrayObject, offset: float, source: TypedArrayObject
) -> None:
    """``SetTypedArrayFromTypedArray``."""
    target_length = _bounds(target)
    length = _bounds(source)
    if offset == numbers.INF or length + offset > target_length:
        raise throw_range_error("offset is out of bounds")
    if target.element.content != source.element.content:
        raise throw_type_error("Content type mismatch")
    start = int(offset)
    # A copy, so that writing cannot change what is still to be read.
    data = bytearray()
    for low, high in _chunks(0, length):
        data += _bytes(source, low, high)
    view = memoryview(data)
    element = target.element
    if element is source.element:
        _copy_bytes(_bytes(target, start, start + length), 0, view, 0, len(data))
    else:
        _convert(source.element, view, target, start)


def set_(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-%typedarray%.prototype.set``."""
    target = _require(this)
    offset = yield conversions.to_integer_or_infinity(arg(args, 1))
    if offset < 0:
        raise throw_range_error("offset is out of bounds")
    source = arg(args, 0)
    if isinstance(source, TypedArrayObject):
        _set_from_typed_array(target, offset, source)
        return Undefined
    target_length = _bounds(target)
    source = conversions.to_object(source)
    length = yield operations.length_of_array_like(source)
    if offset == numbers.INF or length + offset > target_length:
        raise throw_range_error("offset is out of bounds")
    for k in range(length):
        value = yield operations.get(source, str(k))
        yield target.set_element(offset + k, value)
    return Undefined


def slice_(this: Any, args: list[Any], new_target: Any) -> Any:
    ta, length = _validate(this)
    start = yield clamped_index(arg(args, 0), length)
    end = arg(args, 1)
    final = length if end is Undefined else (yield clamped_index(end, length))
    count = max(final - start, 0)
    result = yield _species_create(ta, [float(count)])
    if count <= 0:
        return result
    final = min(final, _bounds(ta))
    count = max(final - start, 0)
    element = ta.element
    if element is not result.element:
        if result.buffer is not ta.buffer:
            _convert(element, _bytes(ta, start, final), result, 0)
            return result
        # One at a time: each write may change what is read next.
        for low, high in _chunks(0, count):
            for n in range(low, high):
                result.store(n, ta.element_at(start + n))
        return result
    size = element.size
    source = ta.byte_offset + start * size
    target = result.byte_offset
    total = count * size
    if result.buffer is ta.buffer and source < target < source + total:
        # Byte by byte upwards, the specification repeats the first bytes:
        # copy a gap's width at a time.
        view = ta.buffer.view
        gap = target - source
        for low in range(0, total, gap):
            high = min(low + gap, total)
            current_agent().charge(1 + (gap >> 10))
            view[target + low : target + high] = view[source + low : source + high]
    else:
        # The copy does not overlap upwards, so it is a memmove.
        data = bytearray()
        for low, high in _chunks(0, total):
            data += ta.buffer.view[source + low : source + high]
        _copy_bytes(result.buffer.view, target, memoryview(data), 0, total)
    return result


def _sort_numbers(items: list[float]) -> list[float]:
    """``CompareTypedArrayElements`` without a comparator: -0 before +0, NaN
    last.
    """
    nans: list[float] = []
    if any(map(math.isnan, items)):
        nans = [value for value in items if math.isnan(value)]
        items = [value for value in items if not math.isnan(value)]
    items.sort()
    low, high = bisect_left(items, 0.0), bisect_right(items, 0.0)
    negative = sum(math.copysign(1.0, items[k]) < 0 for k in range(low, high))
    items[low:high] = [-0.0] * negative + [0.0] * (high - low - negative)
    return items + nans


def _sorted(ta: TypedArrayObject, length: int, comparator: Any) -> Any:
    items = _values(ta, 0, length)
    if comparator is not Undefined:
        return (yield _merge_sort(items, comparator))
    # Nothing can see the comparisons.
    current_agent().charge(length >> 3)
    if ta.element.content == "number":
        return _sort_numbers(items)
    items.sort()
    return items


def _comparator(args: list[Any]) -> Any:
    comparator = arg(args, 0)
    if comparator is not Undefined and not comparison.is_callable(comparator):
        raise throw_type_error("The comparison function must be a function")
    return comparator


def sort(this: Any, args: list[Any], new_target: Any) -> Any:
    comparator = _comparator(args)
    ta, length = _validate(this)
    _short(length, "sort")
    items = yield _sorted(ta, length, comparator)
    # A comparator may have detached or shrunk the buffer.
    _write(ta, 0, items[: ta.length() or 0])
    return ta


def to_sorted(this: Any, args: list[Any], new_target: Any) -> Any:
    comparator = _comparator(args)
    ta, length = _validate(this)
    _short(length, "sort")
    result = yield _create_same_type(ta, length)
    items = yield _sorted(ta, length, comparator)
    _write(result, 0, items)
    return result


def subarray(this: Any, args: list[Any], new_target: Any) -> Any:
    ta = _require(this)
    length = ta.length() or 0
    start = yield clamped_index(arg(args, 0), length)
    offset = float(ta.byte_offset + start * ta.element.size)
    end = arg(args, 1)
    if ta.fixed_length is None and end is Undefined:
        return (yield _species_create(ta, [ta.buffer, offset]))
    final = length if end is Undefined else (yield clamped_index(end, length))
    count = float(max(final - start, 0))
    return (yield _species_create(ta, [ta.buffer, offset, count]))


def with_(this: Any, args: list[Any], new_target: Any) -> Any:
    ta, length = _validate(this)
    index = yield _relative(arg(args, 0), length)
    value = yield ta.element.convert(arg(args, 1))
    current = ta.length()
    if current is None or not 0 <= index < current:
        raise throw_range_error("Invalid typed array index")
    result = yield _create_same_type(ta, length)
    k = int(index)
    for i in range(length):
        yield result.set_element(float(i), value if i == k else ta.element_at(i))
    return result


_ELEMENT_OF = {name: ELEMENT_TYPES[element] for name, element in _TYPES}


def install(realm: Any) -> None:
    intrinsics = realm.intrinsics
    object_prototype = intrinsics["%Object.prototype%"]
    prototype = JSObject(object_prototype)
    # ``%TypedArray%`` is no global property.
    typed_array = create_builtin_function(
        abstract_constructor, 0, "TypedArray", realm=realm, constructor=True
    )
    typed_array.properties["prototype"] = PropertyDescriptor(
        prototype, False, False, False
    )
    prototype.define_hidden("constructor", typed_array)
    intrinsics["%TypedArray%"] = typed_array
    intrinsics["%TypedArray.prototype%"] = prototype
    method(realm, typed_array, "from", from_, 1)
    method(realm, typed_array, "of", of, 0)
    getter(realm, typed_array, SPECIES, species)
    for name, behaviour in (
        ("buffer", buffer_getter),
        ("byteLength", byte_length),
        ("byteOffset", byte_offset),
        ("length", length_getter),
    ):
        getter(realm, prototype, name, behaviour)
    getter(realm, prototype, TO_STRING_TAG, to_string_tag)
    for name, behaviour, length in (
        ("at", at, 1),
        ("copyWithin", copy_within, 2),
        ("entries", entries, 0),
        ("every", every, 1),
        ("fill", fill, 1),
        ("filter", filter_, 1),
        ("find", find, 1),
        ("findIndex", find_index, 1),
        ("findLast", find_last, 1),
        ("findLastIndex", find_last_index, 1),
        ("forEach", for_each, 1),
        ("includes", includes, 1),
        ("indexOf", index_of, 1),
        ("join", join, 1),
        ("keys", keys, 0),
        ("lastIndexOf", last_index_of, 1),
        ("map", map_, 1),
        ("reduce", reduce, 1),
        ("reduceRight", reduce_right, 1),
        ("reverse", reverse, 0),
        ("set", set_, 1),
        ("slice", slice_, 2),
        ("some", some, 1),
        ("sort", sort, 1),
        ("subarray", subarray, 2),
        ("toLocaleString", to_locale_string, 0),
        ("toReversed", to_reversed, 0),
        ("toSorted", to_sorted, 1),
        ("with", with_, 2),
    ):
        method(realm, prototype, name, behaviour, length)
    # The same function object as ``Array.prototype.toString``.
    array_to_string = intrinsics["%Array.prototype%"].properties["toString"].value
    prototype.define_hidden("toString", array_to_string)
    function = method(realm, prototype, "values", values, 0)
    prototype.define_hidden(ITERATOR, function)

    for name, element in _TYPES:
        own = JSObject(prototype)
        intrinsics[f"%{name}.prototype%"] = own
        concrete = constructor(
            realm,
            name,
            _typed_array_constructor(name),
            3,
            own,
            parent=typed_array,
        )
        size = PropertyDescriptor(
            float(ELEMENT_TYPES[element].size), False, False, False
        )
        concrete.properties["BYTES_PER_ELEMENT"] = size
        own.properties["BYTES_PER_ELEMENT"] = size.copy()
