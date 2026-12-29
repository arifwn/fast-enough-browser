"""Identifier resolution and Reference Records
(``sec-reference-record-specification-type``).

Most nodes need no record: an identifier's reference is its environment, and
a property read is one ``[[Get]]``. :class:`Reference` is what assignment,
update and ``delete`` of a property keep between their steps.
"""

from __future__ import annotations

from types import GeneratorType
from typing import Any

from fastenough.js.api.strings import from_code_units
from fastenough.js.api.values import BigInt, Null, Undefined
from fastenough.js.python.parser import nodes
from fastenough.js.python.runtime import conversions, numbers, operations
from fastenough.js.python.runtime.environments import GlobalEnvironment, not_defined
from fastenough.js.python.runtime.errors import (
    throw_reference_error,
    throw_type_error,
)
from fastenough.js.python.runtime.objects import (
    JSObject,
    array_index,
    get_now,
    set_now,
)
from fastenough.js.python.runtime.private import private_get, private_set
from fastenough.js.python.runtime.symbols import Symbol

from .core import evaluate

__all__ = [
    "Reference",
    "get_binding",
    "get_value",
    "identifier",
    "member_reference",
    "put_binding",
    "resolve",
    "this_environment",
]


def identifier(node: Any, cx: Any) -> Any:
    """The value of an identifier: at once from a declarative record, else a
    generator.
    """
    name = node.name
    env = cx.lexical_environment
    while env is not None:
        # The global record's declarative bindings run no JS either, nor do
        # the global object's own data properties.
        if env.runs_js:
            if type(env) is not GlobalEnvironment:
                return _look_up(env, node, cx)
            if name not in env.bindings:
                prop = env.own_data_property(name)
                return _look_up(env, node, cx) if prop is None else prop.value
        binding = env.bindings.get(name)
        if binding is not None:
            value = binding.value
            if value is None:
                cx.node = node
                return env.get_binding_value(name, True)  # throws
            return value
        env = env.outer
    cx.node = node
    raise not_defined(name)


def _look_up(env: Any, node: Any, cx: Any) -> Any:
    name = node.name
    while env is not None:
        if type(env) is GlobalEnvironment:
            prop = env.own_data_property(name)
            if prop is not None and name not in env.bindings:
                return prop.value
        if env.runs_js:
            if (yield env.has_binding(name)):
                cx.node = node
                return (yield env.get_binding_value(name, cx.strict))
        elif env.has_binding(name):
            cx.node = node
            return env.get_binding_value(name, cx.strict)
        env = env.outer
    cx.node = node
    raise not_defined(name)


def resolve(name: str, cx: Any) -> Any:
    """``ResolveBinding``: the environment holding ``name``, ``None`` if
    unresolvable, or a generator that gives one of those.
    """
    env = cx.lexical_environment
    while env is not None:
        if env.runs_js:
            if type(env) is GlobalEnvironment and (
                name in env.bindings or env.own_data_property(name) is not None
            ):
                return env
            return _resolve(env, name)
        if name in env.bindings:
            return env
        env = env.outer
    return None


def _resolve(env: Any, name: str) -> Any:
    while env is not None:
        if env.runs_js:
            if (yield env.has_binding(name)):
                return env
        elif env.has_binding(name):
            return env
        env = env.outer
    return None


def get_binding(env: Any, name: str, cx: Any) -> Any:
    """``GetValue`` of an environment reference: a value or a generator."""
    if env is None:
        raise not_defined(name)
    return env.get_binding_value(name, cx.strict)


def put_binding(env: Any, name: str, value: Any, cx: Any) -> Any:
    """``PutValue`` to an environment reference: ``None`` or a generator."""
    if env is None:
        if cx.strict:
            raise not_defined(name)
        global_object = cx.realm.global_object
        return operations.set(global_object, name, value, False)
    return env.set_mutable_binding(name, value, cx.strict)


def this_environment(cx: Any) -> Any:
    """``GetThisEnvironment`` (``sec-getthisenvironment``)."""
    env = cx.lexical_environment
    while not env.has_this_binding():
        env = env.outer
    return env


def key_text(key: Any) -> str:
    """A property key, or a value used as one, for an error message."""
    if type(key) is str:
        return from_code_units(key)
    if isinstance(key, Symbol):
        return from_code_units(key.descriptive_string())
    if isinstance(key, JSObject):
        return "[object Object]"
    generator = conversions.to_string(key)
    try:
        next(generator)
    except StopIteration as stop:
        return from_code_units(stop.value)
    raise AssertionError("a primitive conversion yielded")


def nullish_error(base: Any, key: Any, verb: str) -> Any:
    kind = "undefined" if base is Undefined else "null"
    doing = "reading" if verb == "read" else "setting"
    return throw_type_error(
        f"Cannot {verb} properties of {kind} ({doing} '{key_text(key)}')"
    )


def get_value(base: Any, key: Any, cx: Any) -> Any:
    """``GetValue`` of a property reference: a value or a generator. ``key``
    need not be a property key yet.
    """
    if base is Undefined or base is Null:
        raise nullish_error(base, key, "read")
    if type(key) is not str:
        if type(key) is float:  # ``ToString`` of a Number runs no JS.
            key = numbers.number_to_string(key)
        elif not isinstance(key, Symbol):
            return _get_converted(base, key, cx)
    kind = type(base)
    if kind is str:
        # A String wrapper's own properties are just these.
        if key == "length":
            return float(len(base))
        index = array_index(key)
        if index is not None and index < len(base):
            return base[index]
        return cx.realm.intrinsics["%String.prototype%"].get(key, base)
    if isinstance(base, JSObject):
        value = get_now(base, key)
        return base.get(key, base) if value is None else value
    if kind is float:
        name = "%Number.prototype%"
    elif kind is bool:
        name = "%Boolean.prototype%"
    elif kind is BigInt:
        name = "%BigInt.prototype%"
    else:
        name = "%Symbol.prototype%"
    return cx.realm.intrinsics[name].get(key, base)


def _get_converted(base: Any, key: Any, cx: Any) -> Any:
    key = yield conversions.to_property_key(key)
    value = get_value(base, key, cx)
    if type(value) is GeneratorType:
        value = yield value
    return value


ENV = 0
PROPERTY = 1
SUPER = 2
PRIVATE = 3


class Reference:
    """``base`` is an environment (or ``None``), a value, or for ``super``
    the object to look in; ``this`` is only ``super``'s.
    """

    __slots__ = ("base", "key", "kind", "this")

    def __init__(self, kind: int, base: Any, key: Any, this: Any = None) -> None:
        self.kind = kind
        self.base = base
        self.key = key
        self.this = this

    def get(self, cx: Any) -> Any:
        """A value or a generator. Converts a property's key for good, so that
        a following :meth:`put` does not convert it again.
        """
        kind = self.kind
        if kind == PROPERTY:
            key = self.key
            if type(key) is not str and not isinstance(key, Symbol):
                return self._converting_get(cx)
            return get_value(self.base, key, cx)
        if kind == ENV:
            return get_binding(self.base, self.key, cx)
        if kind == PRIVATE:
            return private_get(self.base, self.key)
        return self._super_get()

    def _converting_get(self, cx: Any) -> Any:
        if self.base is Undefined or self.base is Null:
            raise nullish_error(self.base, self.key, "read")
        self.key = yield conversions.to_property_key(self.key)
        value = get_value(self.base, self.key, cx)
        if type(value) is GeneratorType:
            value = yield value
        return value

    def _super_get(self) -> Any:
        key = self.key = yield conversions.to_property_key(self.key)
        if self.base is Null:
            raise nullish_error(self.base, key, "read")
        return (yield self.base.get(key, self.this))

    def put(self, value: Any, cx: Any) -> Any:
        """``PutValue``: ``None`` or a generator."""
        kind = self.kind
        if kind == ENV:
            return put_binding(self.base, self.key, value, cx)
        if kind == PRIVATE:
            return private_set(self.base, self.key, value)
        if (
            kind == PROPERTY
            and isinstance(self.base, JSObject)
            and (type(self.key) is str or isinstance(self.key, Symbol))
            and set_now(self.base, self.key, value)
        ):
            return None
        return self._put_property(value, cx)

    def _put_property(self, value: Any, cx: Any) -> Any:
        base = self.base
        if base is Undefined or base is Null:
            raise nullish_error(base, self.key, "set")
        obj = conversions.to_object(base)
        key = self.key
        if type(key) is not str and not isinstance(key, Symbol):
            key = self.key = yield conversions.to_property_key(key)
        receiver = base if self.kind == PROPERTY else self.this
        if not (yield obj.set(key, value, receiver)) and cx.strict:
            if isinstance(base, JSObject):
                message = f"Cannot assign to read only property '{key_text(key)}'"
            else:
                message = f"Cannot create property '{key_text(key)}'"
            raise throw_type_error(message)


def member_reference(node: Any, cx: Any) -> Any:
    """Evaluate a ``MemberExpression`` as far as its Reference; a generator."""
    prop = node.property
    if type(node.object) is nodes.Super:
        env = this_environment(cx)
        this = env.get_this_binding()
        if node.computed:
            key = evaluate(prop, cx)
            if type(key) is GeneratorType:
                key = yield key
        else:
            key = prop.name
        base = yield env.get_super_base()
        cx.node = node
        return Reference(SUPER, base, key, this)
    base = evaluate(node.object, cx)
    if type(base) is GeneratorType:
        base = yield base
    if node.computed:
        key = evaluate(prop, cx)
        if type(key) is GeneratorType:
            key = yield key
    else:
        key = prop.name
    cx.node = node
    if type(prop) is nodes.PrivateIdentifier:
        return Reference(PRIVATE, base, cx.private_environment.resolve(key))
    return Reference(PROPERTY, base, key)


def reference_error(message: str) -> Any:
    return throw_reference_error(message)
