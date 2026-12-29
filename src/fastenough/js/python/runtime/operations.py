"""Operations on objects (ECMA-262 7.3) and a few from elsewhere that build on
them.

An operation that is one internal method call returns that method's generator,
so ``yield get(o, key)`` costs no extra step.
"""

from __future__ import annotations

from collections.abc import Generator
from typing import Any

from fastenough.js.api.values import Null, Undefined

from . import comparison, conversions, exotics, functions, objects
from .completion import JSThrow
from .descriptors import PropertyDescriptor
from .errors import throw_range_error, throw_type_error
from .surrounding import current_realm
from .symbols import HAS_INSTANCE, ITERATOR, SPECIES

Operation = Generator[Any, Any, Any]

#: The most elements ``CreateListFromArrayLike`` makes, as browsers limit the
#: arguments of one call.
MAX_ARGUMENTS = 1 << 20


def require_object_coercible(value: Any) -> Any:
    """``RequireObjectCoercible`` (``sec-requireobjectcoercible``)."""
    if value is Undefined or value is Null:
        raise throw_type_error("Cannot convert undefined or null to object")
    return value


def make_basic_object(prototype: Any) -> objects.JSObject:
    """``MakeBasicObject`` (``sec-makebasicobject``)."""
    return objects.JSObject(prototype)


def get(o: Any, key: Any) -> Operation:
    """``Get`` (``sec-get-o-p``)."""
    return o.get(key, o)


def get_v(value: Any, key: Any) -> Operation:
    """``GetV`` (``sec-getv``)."""
    return conversions.to_object(value).get(key, value)


def set(o: Any, key: Any, value: Any, throw: bool = True) -> Operation:
    """``Set`` (``sec-set-o-p-v-throw``)."""
    success = yield o.set(key, value, o)
    if not success and throw:
        raise throw_type_error("Cannot assign to read only property")


def create_data_property(o: Any, key: Any, value: Any) -> Operation:
    """``CreateDataProperty`` (``sec-createdataproperty``)."""
    return o.define_own_property(key, PropertyDescriptor(value, True, True, True))


def create_data_property_or_throw(o: Any, key: Any, value: Any) -> Operation:
    """``CreateDataPropertyOrThrow``."""
    if not (yield create_data_property(o, key, value)):
        raise throw_type_error("Cannot create property")


def create_non_enumerable_data_property_or_throw(
    o: Any, key: Any, value: Any
) -> Operation:
    """``CreateNonEnumerableDataPropertyOrThrow``."""
    desc = PropertyDescriptor(value, True, False, True)
    return define_property_or_throw(o, key, desc)


def define_property_or_throw(o: Any, key: Any, desc: PropertyDescriptor) -> Operation:
    """``DefinePropertyOrThrow`` (``sec-definepropertyorthrow``)."""
    if not (yield o.define_own_property(key, desc)):
        raise throw_type_error("Cannot define property")


def delete_property_or_throw(o: Any, key: Any) -> Operation:
    """``DeletePropertyOrThrow`` (``sec-deletepropertyorthrow``)."""
    if not (yield o.delete(key)):
        raise throw_type_error("Cannot delete property")


def get_method(value: Any, key: Any) -> Operation:
    """``GetMethod`` (``sec-getmethod``)."""
    function = yield get_v(value, key)
    if function is Undefined or function is Null:
        return Undefined
    if not comparison.is_callable(function):
        raise throw_type_error("Value is not a function")
    return function


def has_property(o: Any, key: Any) -> Operation:
    """``HasProperty`` (``sec-hasproperty``)."""
    return o.has_property(key)


def has_own_property(o: Any, key: Any) -> Operation:
    """``HasOwnProperty`` (``sec-hasownproperty``)."""
    return (yield o.get_own_property(key)) is not None


def call(function: Any, this: Any, args: list[Any] | None = None) -> Operation:
    """``Call`` (``sec-call``)."""
    if not comparison.is_callable(function):
        raise throw_type_error("Value is not a function")
    return function.call(this, [] if args is None else args)


def construct(
    function: Any, args: list[Any] | None = None, new_target: Any = None
) -> Operation:
    """``Construct`` (``sec-construct``); both arguments must be constructors."""
    return function.construct(
        [] if args is None else args, function if new_target is None else new_target
    )


def set_integrity_level(o: Any, level: str) -> Operation:
    """``SetIntegrityLevel``; ``level`` is ``"sealed"`` or ``"frozen"``."""
    if not (yield o.prevent_extensions()):
        return False
    keys = yield o.own_property_keys()
    for key in keys:
        desc = PropertyDescriptor(configurable=False)
        if level == "frozen":
            current = yield o.get_own_property(key)
            if current is None:
                continue
            if not current.is_accessor():
                desc.writable = False
        yield define_property_or_throw(o, key, desc)
    return True


def test_integrity_level(o: Any, level: str) -> Operation:
    """``TestIntegrityLevel``."""
    if (yield o.is_extensible()):
        return False
    keys = yield o.own_property_keys()
    for key in keys:
        current = yield o.get_own_property(key)
        if current is None:
            continue
        if current.configurable:
            return False
        if level == "frozen" and current.is_data() and current.writable:
            return False
    return True


def create_array_from_list(elements: list[Any], realm: Any = None) -> Any:
    """``CreateArrayFromList`` (``sec-createarrayfromlist``)."""
    prototype = (realm or current_realm()).intrinsics["%Array.prototype%"]
    array = exotics.ArrayObject(prototype, len(elements))
    properties = array.properties
    for index, element in enumerate(elements):
        properties[str(index)] = PropertyDescriptor(element, True, True, True)
    return array


def length_of_array_like(o: Any) -> Operation:
    """``LengthOfArrayLike`` (``sec-lengthofarraylike``), as an ``int``."""
    length = yield o.get("length", o)
    return (yield conversions.to_length(length))


def create_list_from_array_like(value: Any, element_types: str = "all") -> Operation:
    """``CreateListFromArrayLike``; ``element_types`` is ``"all"`` or
    ``"property-key"``.
    """
    if not isinstance(value, objects.JSObject):
        raise throw_type_error("Expected an array-like object")
    length = yield length_of_array_like(value)
    if length > MAX_ARGUMENTS:
        raise throw_range_error("Too many arguments")
    elements = []
    for index in range(length):
        element = yield value.get(str(index), value)
        if element_types == "property-key" and not comparison.is_property_key(element):
            raise throw_type_error("Value is not a property key")
        elements.append(element)
    return elements


def invoke(value: Any, key: Any, args: list[Any] | None = None) -> Operation:
    """``Invoke`` (``sec-invoke``)."""
    function = yield get_v(value, key)
    return (yield call(function, value, args))


def has_instance(this: Any, args: list[Any], new_target: Any) -> Any:
    """The behaviour of ``%Function.prototype[@@hasInstance]%``
    (``sec-function.prototype-%symbol.hasinstance%``).
    """
    return ordinary_has_instance(this, functions.arg(args, 0))


def instanceof_now(value: Any, target: Any) -> Any:
    """``InstanceofOperator`` where it can run no JS: the answer, or ``None``
    for :func:`instanceof_operator` to give. That is for a function whose
    ``Symbol.hasInstance`` is :func:`has_instance` or absent,
    with a ``prototype`` data property, and a chain of ordinary prototypes.
    """
    if not (isinstance(target, functions.FunctionObject) and target.plain_get):
        return None
    handler = objects.get_now(target, HAS_INSTANCE)
    if handler is not Undefined and (
        getattr(handler, "behaviour", None) is not has_instance
    ):
        return None
    if isinstance(target, functions.BoundFunction):
        return None
    if not isinstance(value, objects.JSObject):
        return False
    prototype = objects.get_now(target, "prototype")
    if not isinstance(prototype, objects.JSObject):
        return None
    while True:
        if type(value).get_prototype_of is not objects.JSObject.get_prototype_of:
            return None
        value = value.prototype
        if value is Null:
            return False
        if value is prototype:
            return True


def ordinary_has_instance(constructor: Any, o: Any) -> Operation:
    """``OrdinaryHasInstance`` (``sec-ordinaryhasinstance``)."""
    if not comparison.is_callable(constructor):
        return False
    if isinstance(constructor, functions.BoundFunction):
        return (yield instanceof_operator(o, constructor.target))
    if not isinstance(o, objects.JSObject):
        return False
    prototype = yield get(constructor, "prototype")
    if not isinstance(prototype, objects.JSObject):
        raise throw_type_error("Function has a non-object prototype")
    while True:
        o = yield o.get_prototype_of()
        if o is Null:
            return False
        if o is prototype:
            return True


def instanceof_operator(value: Any, target: Any) -> Operation:
    """``InstanceofOperator`` (``sec-instanceofoperator``)."""
    if not isinstance(target, objects.JSObject):
        raise throw_type_error("Right-hand side of 'instanceof' is not an object")
    handler = yield get_method(target, HAS_INSTANCE)
    if handler is not Undefined:
        return conversions.to_boolean((yield handler.call(target, [value])))
    if not comparison.is_callable(target):
        raise throw_type_error("Right-hand side of 'instanceof' is not callable")
    return (yield ordinary_has_instance(target, value))


def species_constructor(o: Any, default: Any) -> Operation:
    """``SpeciesConstructor`` (``sec-speciesconstructor``)."""
    constructor = yield get(o, "constructor")
    if constructor is Undefined:
        return default
    if not isinstance(constructor, objects.JSObject):
        raise throw_type_error("Constructor is not an object")
    species = yield get(constructor, SPECIES)
    if species is Undefined or species is Null:
        return default
    if comparison.is_constructor(species):
        return species
    raise throw_type_error("Species is not a constructor")


def array_species_create(original: Any, length: int) -> Operation:
    """``ArraySpeciesCreate`` (``sec-arrayspeciescreate``)."""
    if not comparison.is_array(original):
        return exotics.array_create(length)
    constructor = yield get(original, "constructor")
    if comparison.is_constructor(constructor):
        realm = current_realm()
        other = functions.get_function_realm(constructor)
        if other is not realm and constructor is other.intrinsics["%Array%"]:
            constructor = Undefined
    if isinstance(constructor, objects.JSObject):
        constructor = yield get(constructor, SPECIES)
        if constructor is Null:
            constructor = Undefined
    if constructor is Undefined:
        return exotics.array_create(length)
    if not comparison.is_constructor(constructor):
        raise throw_type_error("Species is not a constructor")
    return (yield construct(constructor, [float(length)]))


def get_prototype_from_constructor(constructor: Any, intrinsic: str) -> Operation:
    """``GetPrototypeFromConstructor``."""
    prototype = yield get(constructor, "prototype")
    if not isinstance(prototype, objects.JSObject):
        realm = functions.get_function_realm(constructor)
        prototype = realm.intrinsics[intrinsic]
    return prototype


def ordinary_create_from_constructor(
    constructor: Any, intrinsic: str, kind: type = objects.JSObject
) -> Operation:
    """``OrdinaryCreateFromConstructor``."""
    return kind((yield get_prototype_from_constructor(constructor, intrinsic)))


def enumerable_own_properties(o: Any, kind: str) -> Operation:
    """``EnumerableOwnProperties``; ``kind`` is ``"key"``, ``"value"`` or
    ``"key+value"``.
    """
    keys = yield o.own_property_keys()
    results = []
    for key in keys:
        if type(key) is not str:
            continue
        desc = yield o.get_own_property(key)
        if desc is None or not desc.enumerable:
            continue
        if kind == "key":
            results.append(key)
            continue
        value = yield get(o, key)
        results.append(
            value if kind == "value" else create_array_from_list([key, value])
        )
    return results


def from_property_descriptor(desc: PropertyDescriptor | None) -> Any:
    """``FromPropertyDescriptor`` (``sec-frompropertydescriptor``)."""
    if desc is None:
        return Undefined
    obj = objects.JSObject(current_realm().intrinsics["%Object.prototype%"])
    for name in ("value", "writable", "get", "set", "enumerable", "configurable"):
        field = getattr(desc, name)
        if field is not None:
            obj.properties[name] = PropertyDescriptor(field, True, True, True)
    return obj


def to_property_descriptor(value: Any) -> Operation:
    """``ToPropertyDescriptor`` (``sec-topropertydescriptor``)."""
    if not isinstance(value, objects.JSObject):
        raise throw_type_error("Property description must be an object")
    desc = PropertyDescriptor()
    for name in ("enumerable", "configurable", "value", "writable", "get", "set"):
        if not (yield value.has_property(name)):
            continue
        field = yield get(value, name)
        if name in ("enumerable", "configurable", "writable"):
            field = conversions.to_boolean(field)
        elif (
            name != "value"
            and field is not Undefined
            and not comparison.is_callable(field)
        ):
            raise throw_type_error("Getter and setter must be functions")
        setattr(desc, name, field)
    if desc.is_accessor() and desc.is_data():
        raise throw_type_error("Cannot both specify accessors and a value or writable")
    return desc


class IteratorRecord:
    """An Iterator Record (``sec-iterator-records``)."""

    __slots__ = ("done", "iterator", "next_method")

    def __init__(self, iterator: Any, next_method: Any) -> None:
        self.iterator = iterator
        self.next_method = next_method
        self.done = False


def get_iterator(value: Any) -> Operation:
    """``GetIterator`` for a synchronous iterator."""
    method = yield get_method(value, ITERATOR)
    if method is Undefined:
        raise throw_type_error("Value is not iterable")
    iterator = yield call(method, value)
    if not isinstance(iterator, objects.JSObject):
        raise throw_type_error("Iterator is not an object")
    return IteratorRecord(iterator, (yield get(iterator, "next")))


def iterator_next(record: IteratorRecord, value: Any = None) -> Operation:
    """``IteratorNext`` (``sec-iteratornext``); ``value=None`` passes none.

    A failing ``next`` or a result that is not an object marks the record done.
    """
    record.done = True
    args = [] if value is None else [value]
    result = yield call(record.next_method, record.iterator, args)
    if not isinstance(result, objects.JSObject):
        raise throw_type_error("Iterator result is not an object")
    record.done = False
    return result


def iterator_complete(result: Any) -> Operation:
    """``IteratorComplete`` (``sec-iteratorcomplete``)."""
    return conversions.to_boolean((yield get(result, "done")))


def iterator_value(result: Any) -> Operation:
    """``IteratorValue`` (``sec-iteratorvalue``)."""
    return get(result, "value")


def iterator_step(record: IteratorRecord) -> Operation:
    """``IteratorStep`` (``sec-iteratorstep``): the result object, or ``None``
    when the iterator is done.
    """
    result = yield iterator_next(record)
    try:
        done = yield iterator_complete(result)
    except JSThrow:
        record.done = True
        raise
    if done:
        record.done = True
        return None
    return result


def iterator_close(record: IteratorRecord, thrown: JSThrow | None = None) -> Operation:
    """``IteratorClose`` (``sec-iteratorclose``).

    ``thrown`` is the throw completion that ends the iteration, or ``None``
    for a normal one (``break``, ``return``, a destructuring that is done).
    With a throw, any error from ``return`` is dropped and ``thrown`` is
    raised; otherwise ``return``'s own error, or a result that is not an
    object, is raised. A normal close returns ``None``: the caller goes on
    with its own completion.
    """
    iterator = record.iterator
    try:
        method = yield get_method(iterator, "return")
        if method is not Undefined:
            result = yield call(method, iterator)
        else:
            result = None
    except JSThrow as inner:
        error: JSThrow | None = inner
    else:
        error = None
    if thrown is not None:
        raise thrown
    if error is not None:
        raise error
    if result is not None and not isinstance(result, objects.JSObject):
        raise throw_type_error("Iterator result is not an object")
    return None


def create_iter_result_object(value: Any, done: bool) -> Operation:
    """``CreateIteratorResultObject`` (``sec-createiterresultobject``)."""
    result = objects.JSObject(current_realm().intrinsics["%Object.prototype%"])
    yield create_data_property(result, "value", value)
    yield create_data_property(result, "done", done)
    return result


def iterator_step_value(record: IteratorRecord) -> Operation:
    """``IteratorStepValue``; ``None`` when the iterator is done.

    A failing ``next``, ``done`` or ``value`` marks the record done.
    """
    record.done = True
    result = yield call(record.next_method, record.iterator)
    if not isinstance(result, objects.JSObject):
        raise throw_type_error("Iterator result is not an object")
    if conversions.to_boolean((yield get(result, "done"))):
        return None
    value = yield get(result, "value")
    record.done = False
    return value


def iterator_to_list(record: IteratorRecord) -> Operation:
    """``IteratorToList``."""
    values = []
    while (value := (yield iterator_step_value(record))) is not None:
        values.append(value)
        if len(values) > MAX_ARGUMENTS:
            raise throw_range_error("Too many values")
    return values
