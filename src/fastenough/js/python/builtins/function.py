"""``Function`` and ``Function.prototype`` (``sec-function-objects``)."""

from __future__ import annotations

import math
from typing import Any

from fastenough.js.api.values import Null, Undefined
from fastenough.js.python.runtime import comparison, conversions, operations
from fastenough.js.python.runtime.descriptors import PropertyDescriptor
from fastenough.js.python.runtime.errors import throw_eval_error, throw_type_error
from fastenough.js.python.runtime.functions import (
    arg,
    bound_function_create,
    create_builtin_function,
    set_function_length,
    set_function_name,
)
from fastenough.js.python.runtime.symbols import HAS_INSTANCE

from ._install import constructor, method


def function_constructor(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-function-p1-p2-pn-body``: needs evaluation (round 2)."""
    raise throw_eval_error("Function() is not supported yet")


def _require_callable(value: Any) -> None:
    if not comparison.is_callable(value):
        raise throw_type_error("Function.prototype method called on non-function")


def call(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-function.prototype.call``."""
    _require_callable(this)
    return operations.call(this, arg(args, 0), args[1:])


def apply(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-function.prototype.apply``."""
    _require_callable(this)
    array = arg(args, 1)
    arguments = []
    if array is not Undefined and array is not Null:
        arguments = yield operations.create_list_from_array_like(array)
    return (yield operations.call(this, arg(args, 0), arguments))


def bind(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-function.prototype.bind``."""
    _require_callable(this)
    bound_args = args[1:]
    function = yield bound_function_create(this, arg(args, 0), bound_args)
    length: float = 0.0
    if (yield operations.has_own_property(this, "length")):
        target_length = yield operations.get(this, "length")
        if type(target_length) is float:
            if target_length == math.inf:
                length = math.inf
            elif target_length != -math.inf:
                integer = yield conversions.to_integer_or_infinity(target_length)
                length = max(integer - len(bound_args), 0.0)
    set_function_length(function, length)
    name = yield operations.get(this, "name")
    set_function_name(function, name if type(name) is str else "", "bound")
    return function


def throw_type_error_function(this: Any, args: list[Any], new_target: Any) -> Any:
    """``%ThrowTypeError%`` (``sec-%throwtypeerror%``)."""
    raise throw_type_error(
        "'caller', 'callee', and 'arguments' properties may not be accessed on "
        "strict mode functions or the arguments objects for calls to them"
    )


def _restricted_properties(realm: Any, prototype: Any) -> None:
    """``%ThrowTypeError%`` and ``AddRestrictedFunctionProperties``."""
    thrower = create_builtin_function(throw_type_error_function, 0, "", realm=realm)
    thrower.properties["length"].configurable = False
    thrower.properties["name"].configurable = False
    thrower.extensible = False
    realm.intrinsics["%ThrowTypeError%"] = thrower
    for name in ("caller", "arguments"):
        prototype.properties[name] = PropertyDescriptor(
            get=thrower, set=thrower, enumerable=False, configurable=True
        )


def has_instance(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-function.prototype-%symbol.hasinstance%``."""
    return operations.ordinary_has_instance(this, arg(args, 0))


def install(realm: Any) -> None:
    prototype = realm.intrinsics["%Function.prototype%"]
    _restricted_properties(realm, prototype)
    constructor(realm, "Function", function_constructor, 1, prototype)
    method(realm, prototype, "apply", apply, 2)
    method(realm, prototype, "bind", bind, 1)
    method(realm, prototype, "call", call, 1)
    function = create_builtin_function(has_instance, 1, HAS_INSTANCE, realm=realm)
    prototype.properties[HAS_INSTANCE] = PropertyDescriptor(
        function, False, False, False
    )
