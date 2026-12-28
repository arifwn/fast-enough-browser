"""``for-in``, ``for-of``, spread and template literals."""

from __future__ import annotations

from types import GeneratorType
from typing import Any

from fastenough.js.api.values import Null, Undefined
from fastenough.js.python.parser import nodes
from fastenough.js.python.runtime import conversions, operations
from fastenough.js.python.runtime.completion import GeneratorReturn, JSThrow
from fastenough.js.python.runtime.descriptors import PropertyDescriptor
from fastenough.js.python.runtime.environments import DeclarativeEnvironment
from fastenough.js.python.runtime.errors import throw_range_error, throw_type_error
from fastenough.js.python.runtime.exotics import ArrayObject
from fastenough.js.python.runtime.objects import JSObject
from fastenough.js.python.runtime.strings import check_string_length

from .async_generators import (
    async_iterator_close,
    async_iterator_step_value,
    get_async_iterator,
)
from .core import EVAL, RETURN, Abrupt, evaluate
from .expressions import describe, evaluate_callee, evaluate_named, reference_of
from .patterns import bind, copy_data_properties
from .references import put_binding, resolve
from .statements import _continues, loop_completion
from .static import bound_names

__all__ = [
    "for_in_of",
    "spread_into_array",
    "spread_into_list",
    "spread_into_object",
    "tagged_template",
    "template_literal",
]


# for-in and for-of


class _Keys:
    """``EnumerateObjectProperties`` (``sec-enumerate-object-properties``):
    the string keys of an object and then of its prototypes, one at a time,
    skipping those that have been deleted or that an earlier object shadows.
    """

    __slots__ = ("index", "keys", "obj", "visited")

    def __init__(self, obj: Any) -> None:
        self.obj = obj
        self.keys: list[Any] | None = None
        self.index = 0
        self.visited: set[str] = set()

    def next(self, agent: Any) -> Any:
        """The next key, or ``None``."""
        while self.obj is not Null:
            obj = self.obj
            if self.keys is None:
                self.keys = yield obj.own_property_keys()
                self.index = 0
            while self.index < len(self.keys):
                key = self.keys[self.index]
                self.index += 1
                agent.charge(1)
                if type(key) is not str or key in self.visited:
                    continue
                desc = yield obj.get_own_property(key)
                if desc is None:
                    continue
                self.visited.add(key)
                if desc.enumerable:
                    return key
            self.obj = yield obj.get_prototype_of()
            self.keys = None
        return None


def for_in_of(node: Any, cx: Any, labels: frozenset[str]) -> Any:
    """``ForIn/OfHeadEvaluation`` and ``ForIn/OfBodyEvaluation``."""
    of = type(node) is nodes.ForOfStatement
    awaiting = of and getattr(node, "await")
    left = node.left
    declaration = type(left) is nodes.VariableDeclaration
    lexical = declaration and left.kind != "var"
    outer = cx.lexical_environment
    if declaration and not lexical:
        first = left.declarations[0]
        if first.init is not None:  # Annex B: ``for (var a = 0 in o)``.
            name = first.id.name
            env = resolve(name, cx)
            if type(env) is GeneratorType:
                env = yield env
            value = evaluate_named(first.init, name, cx)
            if type(value) is GeneratorType:
                value = yield value
            pending = put_binding(env, name, value, cx)
            if pending is not None:
                yield pending
    if lexical:  # the names are in their temporal dead zone for the head
        env = DeclarativeEnvironment(outer)
        for name in bound_names(left):
            env.create_mutable_binding(name)
        cx.lexical_environment = env
    try:
        value = evaluate(node.right, cx)
        if type(value) is GeneratorType:
            value = yield value
    finally:  # bookkeeping: must run on a throw too
        cx.lexical_environment = outer
    agent = cx.realm.agent
    cx.node = node
    if of:
        if awaiting:
            record = yield get_async_iterator(value)
            step, close = async_iterator_step_value, async_iterator_close
        else:
            record = yield operations.get_iterator(value)
            step, close = operations.iterator_step_value, operations.iterator_close
    else:
        if value is Undefined or value is Null:
            return Undefined
        keys = _Keys(conversions.to_object(value))
    target = left.declarations[0].id if declaration else left
    result_value: Any = Undefined
    body = node.body
    while True:
        agent.charge(1)
        if of:
            item = yield step(record)
        else:
            item = yield keys.next(agent)
        if item is None:
            return result_value
        thrown = None
        try:
            if lexical:
                env = DeclarativeEnvironment(outer)
                for name in bound_names(left):
                    if left.kind == "const":
                        env.create_immutable_binding(name, True)
                    else:
                        env.create_mutable_binding(name)
                cx.lexical_environment = env
                yield bind(target, item, cx, env)
            elif type(target) is nodes.CallExpression:  # Annex B
                yield reference_of(target, cx)
            else:
                yield bind(target, item, cx, None)
            result = EVAL[type(body)](body, cx)
            if type(result) is GeneratorType:
                result = yield result
        except JSThrow as error:
            thrown = error
        except GeneratorReturn as signal:  # ``return`` through a ``yield``
            result = Abrupt(RETURN, signal.value)
        cx.lexical_environment = outer
        if thrown is not None:
            if of:
                yield close(record, thrown)
            raise thrown
        if type(result) is Abrupt:
            if not _continues(result, labels):
                if of:
                    yield close(record)
                return loop_completion(result, result_value)
            result = result.value
        if result is not None:
            result_value = result


# Spread


def spread_into_array(node: Any, array: ArrayObject, index: int, cx: Any) -> Any:
    """``...iterable`` in an array literal: the next free index."""
    value = evaluate(node.argument, cx)
    if type(value) is GeneratorType:
        value = yield value
    cx.node = node
    record = yield operations.get_iterator(value)
    properties = array.properties
    while (item := (yield operations.iterator_step_value(record))) is not None:
        if index >= operations.MAX_ARGUMENTS * 16:
            raise throw_range_error("Invalid array length")
        properties[str(index)] = PropertyDescriptor(item, True, True, True)
        index += 1
    return index


def spread_into_list(node: Any, values: list[Any], cx: Any) -> Any:
    """``...iterable`` in an argument list."""
    value = evaluate(node.argument, cx)
    if type(value) is GeneratorType:
        value = yield value
    cx.node = node
    record = yield operations.get_iterator(value)
    while (item := (yield operations.iterator_step_value(record))) is not None:
        if len(values) >= operations.MAX_ARGUMENTS:
            raise throw_range_error("Too many arguments in function call")
        values.append(item)


def spread_into_object(node: Any, obj: JSObject, cx: Any) -> Any:
    """``...value`` in an object literal."""
    value = evaluate(node.argument, cx)
    if type(value) is GeneratorType:
        value = yield value
    yield copy_data_properties(obj, value, ())


# Template literals


def template_literal(node: Any, cx: Any) -> Any:
    """``sec-template-literals-runtime-semantics-evaluation``."""
    quasis = node.quasis
    parts = [quasis[0].value["cooked"]]
    length = len(parts[0])
    for expression, quasi in zip(node.expressions, quasis[1:], strict=True):
        value = evaluate(expression, cx)
        if type(value) is GeneratorType:
            value = yield value
        if type(value) is not str:
            cx.node = expression
            value = yield conversions.to_string(value)
        cooked = quasi.value["cooked"]
        length += len(value) + len(cooked)
        check_string_length(length)
        parts.append(value)
        parts.append(cooked)
    return "".join(parts)


def _frozen_array(values: list[Any], realm: Any) -> ArrayObject:
    """An array nothing has seen, made frozen."""
    array = operations.create_array_from_list(values, realm)
    for key, prop in array.properties.items():
        prop.configurable = False
        prop.writable = False
        if key != "length":
            prop.enumerable = True
    array.extensible = False
    return array


def _template_object(node: Any, cx: Any) -> ArrayObject:
    """``GetTemplateObject`` (``sec-gettemplateobject``): one object for each
    site of a script in its realm.
    """
    templates = cx.script.templates
    template = templates.get(node)
    if template is None:
        cooked = [
            Undefined if q.value["cooked"] is None else q.value["cooked"]
            for q in node.quasis
        ]
        raw = _frozen_array([q.value["raw"] for q in node.quasis], cx.realm)
        template = _frozen_array(cooked, cx.realm)
        template.properties["raw"] = PropertyDescriptor(raw, False, False, False)
        templates[node] = template
    return template


def tagged_template(node: Any, cx: Any) -> Any:
    """``sec-tagged-templates-runtime-semantics-evaluation``."""
    function, this = yield evaluate_callee(node.tag, cx)
    args = [_template_object(node.quasi, cx)]
    for expression in node.quasi.expressions:
        value = evaluate(expression, cx)
        if type(value) is GeneratorType:
            value = yield value
        args.append(value)
    cx.node = node
    if not (isinstance(function, JSObject) and function.call is not None):
        raise throw_type_error(f"{describe(node.tag)} is not a function")
    return (yield function.call(this, args))
