"""Built-in and bound function objects (``sec-built-in-function-objects``,
``sec-bound-function-exotic-objects``).

A built-in's behaviour is called as ``behaviour(this, args, new_target)``,
``args`` being a list of engine values and ``new_target`` ``undefined`` in a
``[[Call]]``. It is a generator function where it can run JS and a plain
function where it never can.
"""

from __future__ import annotations

from collections.abc import Callable
from types import GeneratorType
from typing import Any

from fastenough.js.api.values import Undefined

from .descriptors import PropertyDescriptor
from .objects import Internal, JSObject
from .surrounding import current_agent, current_realm
from .symbols import Symbol

__all__ = [
    "BoundFunction",
    "BuiltinFunction",
    "arg",
    "bound_function_create",
    "create_builtin_function",
]


def arg(args: list[Any], index: int) -> Any:
    """Argument ``index``, or ``undefined`` if it was not given."""
    return args[index] if index < len(args) else Undefined


def active_function() -> Any:
    """The active function object (``sec-active-function-object``)."""
    return current_agent().contexts[-1].function


class FunctionObject(JSObject):
    __slots__ = ()
    builtin_tag = "Function"


class BuiltinFunction(FunctionObject):
    """A built-in function object that is not a constructor."""

    __slots__ = ("behaviour", "initial_name", "realm")

    def __init__(self, prototype: Any, behaviour: Callable[..., Any], realm: Any):
        super().__init__(prototype)
        self.behaviour = behaviour
        self.realm = realm
        #: The name it was made with, for ``Function.prototype.toString``.
        self.initial_name = ""

    def call(self, this: Any, args: list[Any]) -> Internal:
        """``sec-built-in-function-objects-call-thisargument-argumentslist``."""
        agent = self.realm.agent
        agent.push_context(self, self.realm)
        try:
            result = self.behaviour(this, args, Undefined)
            if type(result) is GeneratorType:
                result = yield result
            return result
        finally:  # bookkeeping: must run on termination too
            agent.pop_context()


class BuiltinConstructor(BuiltinFunction):
    """A built-in function object with ``[[Construct]]``."""

    __slots__ = ()

    def construct(self, args: list[Any], new_target: Any) -> Internal:
        """``sec-built-in-function-objects-construct-argumentslist-newtarget``."""
        agent = self.realm.agent
        agent.push_context(self, self.realm)
        try:
            result = self.behaviour(Undefined, args, new_target)
            if type(result) is GeneratorType:
                result = yield result
            return result
        finally:  # bookkeeping: must run on termination too
            agent.pop_context()


def create_builtin_function(
    behaviour: Callable[..., Any],
    length: int,
    name: Any,
    *,
    realm: Any = None,
    prototype: Any = None,
    prefix: str | None = None,
    constructor: bool = False,
) -> BuiltinFunction:
    """``CreateBuiltinFunction`` (``sec-createbuiltinfunction``)."""
    if realm is None:
        realm = current_realm()
    if prototype is None:
        prototype = realm.intrinsics["%Function.prototype%"]
    kind = BuiltinConstructor if constructor else BuiltinFunction
    function = kind(prototype, behaviour, realm)
    set_function_length(function, length)
    set_function_name(function, name, prefix)
    function.initial_name = function.properties["name"].value
    return function


def set_function_name(function: JSObject, name: Any, prefix: str | None = None) -> None:
    """``SetFunctionName`` (``sec-setfunctionname``)."""
    if isinstance(name, Symbol):
        description = name.description_units
        name = "" if description is None else f"[{description}]"
    if prefix is not None:
        name = f"{prefix} {name}"
    function.properties["name"] = PropertyDescriptor(name, False, False, True)


def set_function_length(function: JSObject, length: float) -> None:
    """``SetFunctionLength`` (``sec-setfunctionlength``)."""
    function.properties["length"] = PropertyDescriptor(
        float(length), False, False, True
    )


class BoundFunction(FunctionObject):
    """A bound function exotic object."""

    __slots__ = ("bound_arguments", "bound_this", "target")

    def __init__(
        self, prototype: Any, target: Any, this: Any, arguments: list[Any]
    ) -> None:
        super().__init__(prototype)
        self.target = target
        self.bound_this = this
        self.bound_arguments = arguments

    def call(self, this: Any, args: list[Any]) -> Internal:
        return (yield self.target.call(self.bound_this, [*self.bound_arguments, *args]))


class BoundConstructor(BoundFunction):
    __slots__ = ()

    def construct(self, args: list[Any], new_target: Any) -> Internal:
        if new_target is self:
            new_target = self.target
        return (yield self.target.construct([*self.bound_arguments, *args], new_target))


def bound_function_create(target: Any, this: Any, arguments: list[Any]) -> Internal:
    """``BoundFunctionCreate`` (``sec-boundfunctioncreate``)."""
    prototype = yield target.get_prototype_of()
    kind = BoundFunction if target.construct is None else BoundConstructor
    return kind(prototype, target, this, arguments)


def get_function_realm(function: Any) -> Any:
    """``GetFunctionRealm`` (``sec-getfunctionrealm``)."""
    from . import proxy  # it imports this module

    while True:
        if isinstance(function, BoundFunction):
            function = function.target
        elif isinstance(function, proxy.ProxyObject):
            function = function.validate()[0]
        else:
            break
    # Built-ins and ECMAScript functions have a ``realm``; a Python attribute
    # of the engine's own classes, not a JS property.
    realm = getattr(function, "realm", None)
    return current_realm() if realm is None else realm
