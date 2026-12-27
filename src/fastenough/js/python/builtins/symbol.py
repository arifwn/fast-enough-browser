"""Symbol objects (``sec-symbol-objects``)."""

from __future__ import annotations

from typing import Any

from fastenough.js.api.values import Undefined
from fastenough.js.python.runtime import conversions, symbols
from fastenough.js.python.runtime.descriptors import PropertyDescriptor
from fastenough.js.python.runtime.errors import throw_type_error
from fastenough.js.python.runtime.exotics import PrimitiveObject
from fastenough.js.python.runtime.functions import arg
from fastenough.js.python.runtime.surrounding import current_agent
from fastenough.js.python.runtime.symbols import Symbol

from ._install import constructor, getter, method

#: The well-known symbols as properties of the ``Symbol`` constructor.
WELL_KNOWN = {
    "asyncIterator": symbols.ASYNC_ITERATOR,
    "hasInstance": symbols.HAS_INSTANCE,
    "isConcatSpreadable": symbols.IS_CONCAT_SPREADABLE,
    "iterator": symbols.ITERATOR,
    "match": symbols.MATCH,
    "matchAll": symbols.MATCH_ALL,
    "replace": symbols.REPLACE,
    "search": symbols.SEARCH,
    "species": symbols.SPECIES,
    "split": symbols.SPLIT,
    "toPrimitive": symbols.TO_PRIMITIVE,
    "toStringTag": symbols.TO_STRING_TAG,
    "unscopables": symbols.UNSCOPABLES,
}


def symbol_constructor(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-symbol-description``."""
    if new_target is not Undefined:
        raise throw_type_error("Symbol is not a constructor")
    description = arg(args, 0)
    if description is Undefined:
        return Symbol(None)
    return Symbol((yield conversions.to_string(description)))


def symbol_for(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-symbol.for``. The GlobalSymbolRegistry belongs to the agent."""
    key = yield conversions.to_string(arg(args, 0))
    registry = current_agent().symbol_registry
    found = registry.get(key)
    if found is None:
        found = registry[key] = Symbol(key)
    return found


def key_for(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-symbol.keyfor``."""
    sym = arg(args, 0)
    if not isinstance(sym, Symbol):
        raise throw_type_error("Not a symbol")
    key = sym.description_units
    if key is not None and current_agent().symbol_registry.get(key) is sym:
        return key
    return Undefined


def this_symbol_value(value: Any) -> Symbol:
    """``ThisSymbolValue`` (``sec-thissymbolvalue``)."""
    if isinstance(value, Symbol):
        return value
    if isinstance(value, PrimitiveObject) and isinstance(value.primitive, Symbol):
        return value.primitive
    raise throw_type_error("Not a symbol")


def to_string(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-symbol.prototype.tostring``."""
    return this_symbol_value(this).descriptive_string()


def value_of(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-symbol.prototype.valueof``, and
    ``sec-symbol.prototype-%symbol.toprimitive%``.
    """
    return this_symbol_value(this)


def description(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-symbol.prototype.description``."""
    units = this_symbol_value(this).description_units
    return Undefined if units is None else units


def install(realm: Any) -> None:
    prototype = realm.intrinsics["%Symbol.prototype%"]
    function = constructor(realm, "Symbol", symbol_constructor, 0, prototype)
    for name, sym in WELL_KNOWN.items():
        function.properties[name] = PropertyDescriptor(sym, False, False, False)
    method(realm, function, "for", symbol_for, 1)
    method(realm, function, "keyFor", key_for, 1)
    method(realm, prototype, "toString", to_string, 0)
    method(realm, prototype, "valueOf", value_of, 0)
    getter(realm, prototype, "description", description)
    to_primitive = method(realm, prototype, symbols.TO_PRIMITIVE, value_of, 1)
    prototype.properties[symbols.TO_PRIMITIVE] = PropertyDescriptor(
        to_primitive, False, False, True
    )
    prototype.properties[symbols.TO_STRING_TAG] = PropertyDescriptor(
        "Symbol", False, False, True
    )
