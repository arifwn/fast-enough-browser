"""Work that can run no JS, done at once (``docs/modules/js.md``, "Short
paths").

Every function here either does exactly what the specification's steps would,
or gives :data:`MISS` having changed nothing a script can see, and the caller
then takes the full path from the start. So a read may be done twice (it has
no effect), and no error is raised here that the full path would not raise at
the same ``cx.node``.

Nothing here recurses, so no chain of operators or members nests on the Python
stack: :func:`load` walks a member chain in a loop, :func:`operand` puts one
operator over loads, and :func:`condition` puts ``&&``, ``||`` and ``??`` over
operands. A chain longer than :data:`MAX_CHAIN` misses at once: each node of
one would otherwise walk the whole rest of it again on the full path.
"""

from __future__ import annotations

from types import GeneratorType
from typing import Any

from fastenough.js.api.values import BigInt, Null, Undefined
from fastenough.js.python.parser import nodes
from fastenough.js.python.runtime import conversions, numbers
from fastenough.js.python.runtime.objects import (
    JSObject,
    array_index,
    get_now,
    set_now,
)
from fastenough.js.python.runtime.symbols import Symbol

from .core import literal_value
from .operators import BINARY
from .references import identifier, resolve, this_environment

__all__ = [
    "MISS",
    "assign",
    "condition",
    "load",
    "member",
    "operand",
    "property_key",
    "short_circuits",
    "typeof_name",
    "update",
]

#: "Take the full path." Never an engine value.
MISS: Any = object()

#: The longest chain of members or of logical operators tried.
MAX_CHAIN = 8


def _leaf(node: Any, cx: Any) -> Any:
    kind = type(node)
    if kind is nodes.Identifier:
        value = identifier(node, cx)
        # A generator not started has done nothing.
        return MISS if type(value) is GeneratorType else value
    if kind is nodes.Literal:
        return literal_value(node) if node.regex is None else MISS
    if kind is nodes.ThisExpression:
        cx.node = node
        return this_environment(cx).get_this_binding()
    return MISS


def property_key(node: Any, cx: Any) -> Any:
    """The key of the ``MemberExpression`` ``node``: its name, or a computed
    one that is a leaf and needs no conversion that runs JS.
    """
    prop = node.property
    if node.computed:
        key = _leaf(prop, cx)
        if type(key) is str or key is MISS or isinstance(key, Symbol):
            return key
        if type(key) is float:  # ``ToString`` of a Number runs no JS.
            return numbers.number_to_string(key)
        return MISS
    return prop.name if type(prop) is nodes.Identifier else MISS  # ``#private``


def member(node: Any, base: Any, cx: Any) -> Any:
    """The read of the ``MemberExpression`` ``node`` from the value of its
    object: a data property, or one that is not there.
    """
    if node.computed:
        key = property_key(node, cx)
        if key is MISS:
            return MISS
    else:
        prop = node.property
        if type(prop) is not nodes.Identifier:  # ``#private``
            return MISS
        key = prop.name
    if isinstance(base, JSObject):
        # The start of ``get_now``: most reads are of an own data property.
        prop = base.properties.get(key) if base.plain_get else None
        value = None if prop is None else prop.value
        if value is None:
            value = get_now(base, key)
    elif base is Undefined or base is Null:
        return MISS  # an error, or an optional chain that stops
    elif type(base) is str:
        if key == "length":
            value = float(len(base))
        else:
            index = array_index(key)
            if index is not None and index < len(base):
                value = base[index]
            else:
                value = get_now(cx.realm.intrinsics["%String.prototype%"], key)
    else:
        return MISS
    if value is None:
        return MISS
    cx.node = node
    return value


def load(node: Any, cx: Any) -> Any:
    """A literal, ``this``, an identifier, or a chain of members of one."""
    kind = type(node)
    if kind is nodes.Identifier:  # as ``_leaf``, one call shorter
        value = identifier(node, cx)
        return MISS if type(value) is GeneratorType else value
    if kind is not nodes.MemberExpression:
        return _leaf(node, cx)
    target = node.object
    if type(target) is nodes.MemberExpression:
        chain = [node]
        while type(target) is nodes.MemberExpression:
            if len(chain) == MAX_CHAIN:
                return MISS
            chain.append(target)
            target = target.object
        value = _leaf(target, cx)
        for step in reversed(chain):
            if value is MISS:
                break
            value = member(step, value, cx)
        return value
    if type(target) is nodes.Identifier:  # as ``_leaf``
        value = identifier(target, cx)
        return MISS if type(value) is GeneratorType else member(node, value, cx)
    value = _leaf(target, cx)
    return value if value is MISS else member(node, value, cx)


def operand(node: Any, cx: Any) -> Any:
    """A load, or one operator over loads."""
    kind = type(node)
    if kind is nodes.BinaryExpression:
        left = node.left
        if type(left) is nodes.UnaryExpression:
            value = _unary(left, cx)
        elif type(left) is nodes.PrivateIdentifier:  # ``#x in obj``
            return MISS
        else:
            value = load(left, cx)
        if value is MISS:
            return MISS
        other = load(node.right, cx)
        if other is MISS:
            return MISS
        result = BINARY[node.operator](value, other)
        return MISS if type(result) is GeneratorType else result
    if kind is nodes.UnaryExpression:
        return _unary(node, cx)
    return load(node, cx)


def _unary(node: Any, cx: Any) -> Any:
    operator = node.operator
    if operator == "!":
        value = load(node.argument, cx)
        if type(value) is bool:
            return not value
        return value if value is MISS else not conversions.to_boolean(value)
    if operator == "typeof":
        argument = node.argument
        if type(argument) is nodes.Identifier:
            # ``typeof`` of a name that resolves to nothing does not throw.
            env = resolve(argument.name, cx)
            if env is None:
                return "undefined"
            if type(env) is GeneratorType:
                return MISS
        value = load(argument, cx)
        return value if value is MISS else typeof_name(value)
    if operator == "-":
        value = load(node.argument, cx)
        if type(value) is float:
            return numbers.unary_minus(value)
    return MISS


def typeof_name(value: Any) -> str:
    kind = type(value)
    if value is Undefined:
        return "undefined"
    if value is Null:
        return "object"
    if kind is bool:
        return "boolean"
    if kind is float:
        return "number"
    if kind is str:
        return "string"
    if kind is BigInt:
        return "bigint"
    if isinstance(value, Symbol):
        return "symbol"
    return "object" if value.call is None else "function"


def short_circuits(operator: str, value: Any) -> bool:
    if operator == "&&":
        return not conversions.to_boolean(value)
    if operator == "||":
        return conversions.to_boolean(value)
    return not (value is Undefined or value is Null)  # ??


def condition(node: Any, cx: Any) -> Any:
    """An operand, or operands joined by ``&&``, ``||`` and ``??``."""
    kind = type(node)
    if kind is not nodes.LogicalExpression:
        if kind is nodes.MemberExpression:
            return load(node, cx)
        return operand(node, cx)
    spine = []
    while type(node) is nodes.LogicalExpression:
        if len(spine) == MAX_CHAIN:
            return MISS
        spine.append(node)
        node = node.left
    value = operand(node, cx)
    for logical in reversed(spine):
        if value is MISS:
            break
        if type(value) is bool and logical.operator != "??":
            if value is (logical.operator == "||"):
                continue
        elif short_circuits(logical.operator, value):
            continue
        value = operand(logical.right, cx)
    return value


def assign(node: Any, cx: Any) -> Any:
    """``=`` and the arithmetic compound assignments, to a name in a
    declarative record or to a data property (:func:`~...objects.set_now`).
    """
    left = node.left
    operator = node.operator
    if type(left) is nodes.Identifier:
        env = resolve(left.name, cx)
        if env is None or type(env) is GeneratorType or env.runs_js:
            return MISS
        if operator == "=":
            value = condition(node.right, cx)
            if value is MISS:
                return MISS
        else:
            if operator in _LOGICAL:
                return MISS
            cx.node = node
            old = env.get_binding_value(left.name, cx.strict)
            value = _compound(node, old, cx)
            if value is MISS:
                return MISS
        cx.node = node
        env.set_mutable_binding(left.name, value, cx.strict)
        return value
    if type(left) is not nodes.MemberExpression or operator in _LOGICAL:
        return MISS
    base = load(left.object, cx)
    if base is MISS or not isinstance(base, JSObject):
        return MISS
    key = property_key(left, cx)
    if key is MISS:
        return MISS
    cx.node = left
    if operator == "=":
        value = condition(node.right, cx)
    else:
        cx.node = node
        old = get_now(base, key)
        value = MISS if old is None else _compound(node, old, cx)
    if value is MISS:
        return MISS
    cx.node = node
    return value if set_now(base, key, value) else MISS


#: The assignments that may not evaluate their right side.
_LOGICAL = frozenset({"&&=", "||=", "??="})


def _compound(node: Any, old: Any, cx: Any) -> Any:
    other = operand(node.right, cx)
    if other is MISS:
        return MISS
    cx.node = node
    value = BINARY[node.operator[:-1]](old, other)
    return MISS if type(value) is GeneratorType else value


def update(node: Any, cx: Any) -> Any:
    """``++`` and ``--`` of a Number in a declarative record or a data
    property.
    """
    target = node.argument
    delta = 1.0 if node.operator == "++" else -1.0
    if type(target) is nodes.Identifier:
        env = resolve(target.name, cx)
        if env is None or type(env) is GeneratorType or env.runs_js:
            return MISS
        # A mutable declarative binding holding a number: nothing to run.
        binding = env.bindings[target.name]
        value = binding.value
        if type(value) is not float or not binding.mutable:
            return MISS
        binding.value = value + delta
    elif type(target) is nodes.MemberExpression:
        base = load(target.object, cx)
        if base is MISS or not isinstance(base, JSObject):
            return MISS
        key = property_key(target, cx)
        if key is MISS:
            return MISS
        cx.node = node
        value = get_now(base, key)
        if type(value) is not float or not set_now(base, key, value + delta):
            return MISS
    else:
        return MISS
    return value + delta if node.prefix else value
