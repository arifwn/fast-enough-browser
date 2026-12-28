"""``Function`` and ``Function.prototype`` (``sec-function-objects``)."""

from __future__ import annotations

import math
from types import SimpleNamespace
from typing import Any

from fastenough.js.api.values import Null, Undefined
from fastenough.js.python.interpreter.core import ScriptRecord
from fastenough.js.python.interpreter.dynamic_import import EvalRecord
from fastenough.js.python.interpreter.functions import (
    ESAsyncFunction,
    ESAsyncGeneratorFunction,
    ESConstructor,
    ESFunction,
    ESGeneratorFunction,
    make_constructor,
    make_generator_prototype,
)
from fastenough.js.python.interpreter.static import function_info
from fastenough.js.python.parser.errors import JSSyntaxError
from fastenough.js.python.parser.parser import (
    parse_dynamic_function,
    parse_function_body,
)
from fastenough.js.python.runtime import comparison, conversions, operations
from fastenough.js.python.runtime.descriptors import PropertyDescriptor
from fastenough.js.python.runtime.errors import throw_syntax_error, throw_type_error
from fastenough.js.python.runtime.functions import (
    BuiltinFunction,
    arg,
    bound_function_create,
    create_builtin_function,
    set_function_length,
    set_function_name,
)
from fastenough.js.python.runtime.operations import get_prototype_from_constructor
from fastenough.js.python.runtime.strings import check_string_length
from fastenough.js.python.runtime.surrounding import current_realm
from fastenough.js.python.runtime.symbols import HAS_INSTANCE

from ._install import constructor, method


def function_constructor(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-function-p1-p2-pn-body``."""
    return _create_dynamic_function(args, new_target, "normal")


def generator_function_constructor(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-generatorfunction``."""
    return _create_dynamic_function(args, new_target, "generator")


def async_function_constructor(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-async-function-constructor-arguments``."""
    return _create_dynamic_function(args, new_target, "async")


def async_generator_function_constructor(
    this: Any, args: list[Any], new_target: Any
) -> Any:
    """``sec-asyncgeneratorfunction``."""
    return _create_dynamic_function(args, new_target, "async generator")


#: The constructor, the fallback prototype and the class of each kind.
_KINDS = {
    "normal": ("%Function%", "%Function.prototype%", ESConstructor),
    "generator": (
        "%GeneratorFunction%",
        "%GeneratorFunction.prototype%",
        ESGeneratorFunction,
    ),
    "async": ("%AsyncFunction%", "%AsyncFunction.prototype%", ESAsyncFunction),
    "async generator": (
        "%AsyncGeneratorFunction%",
        "%AsyncGeneratorFunction.prototype%",
        ESAsyncGeneratorFunction,
    ),
}


def _create_dynamic_function(args: list[Any], new_target: Any, kind: str) -> Any:
    """``CreateDynamicFunction`` (``sec-createdynamicfunction``)."""
    realm = current_realm()
    texts = []
    for value in args:
        texts.append((yield conversions.to_string(value)))
    body = texts.pop() if texts else ""
    parameters = ",".join(texts)
    check_string_length(len(parameters) + len(body))
    realm.agent.charge(1 + (len(parameters) + len(body)) // 64)
    try:
        source, node = parse_dynamic_function(
            parameters,
            body,
            generator=kind.endswith("generator"),
            asynchronous=kind.startswith("async"),
        )
    except JSSyntaxError as error:
        raise throw_syntax_error(error.message) from None
    name, fallback, function_class = _KINDS[kind]
    if new_target is Undefined:
        new_target = realm.intrinsics[name]
    prototype = yield get_prototype_from_constructor(new_target, fallback)
    cx = SimpleNamespace(realm=realm, script=EvalRecord(realm, source, ""))
    env = realm.intrinsics["%GlobalEnv%"]
    function = function_class(prototype, node, cx, env, None)
    set_function_length(function, function_info(node).length)
    set_function_name(function, "anonymous")
    if kind.endswith("generator"):
        make_generator_prototype(function)
    elif kind == "normal":
        make_constructor(function)
    return function


class _CompiledFunction(ESConstructor):
    """A function made by :func:`compile_function`, whose source text is its
    body alone.
    """

    __slots__ = ("header",)

    def source_text(self) -> str:
        return f"{self.header}{self.script.source}\n}}"


def compile_function(
    realm: Any, parameters: list[str], body: str, url: str | None
) -> ESFunction:
    """A function in ``realm``'s global scope with these parameters and this
    body, all engine strings; a ``JSSyntaxError`` if the body does not parse
    by itself. The embedder's ``Realm.compile_function``, not ``Function``:
    frames and positions are those of ``body``, under ``url``.
    """
    node = parse_function_body(parameters, body)
    cx = SimpleNamespace(realm=realm, script=ScriptRecord(realm, body, url))
    env = realm.intrinsics["%GlobalEnv%"]
    prototype = realm.intrinsics["%Function.prototype%"]
    function = _CompiledFunction(prototype, node, cx, env, None)
    function.header = f"function ({', '.join(parameters)}) {{\n"
    set_function_length(function, function_info(node).length)
    set_function_name(function, "")
    make_constructor(function)
    return function


def to_source(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-function.prototype.tostring``."""
    if isinstance(this, ESFunction):
        return this.source_text()
    if comparison.is_callable(this):
        name = this.initial_name if isinstance(this, BuiltinFunction) else ""
        return f"function {name}() {{ [native code] }}"
    raise throw_type_error(
        "Function.prototype.toString requires that 'this' be a Function"
    )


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
    method(realm, prototype, "toString", to_source, 0)
    function = create_builtin_function(has_instance, 1, HAS_INSTANCE, realm=realm)
    prototype.properties[HAS_INSTANCE] = PropertyDescriptor(
        function, False, False, False
    )
