"""Binding values to identifiers and patterns, in declarations, parameters,
``catch`` clauses, loop heads and assignments
(``sec-destructuring-binding-patterns``, ``sec-destructuring-assignment``).

The same walk serves binding and assignment: ``env`` is the environment whose
bindings are initialized, or ``None`` for ``PutValue``. In the second case a
simple target's reference is evaluated before the value that goes into it,
as the specification orders it.
"""

from __future__ import annotations

from types import GeneratorType
from typing import Any

from fastenough.js.api.values import Null, Undefined
from fastenough.js.python.parser import nodes
from fastenough.js.python.runtime import conversions, operations
from fastenough.js.python.runtime.completion import GeneratorReturn, JSThrow
from fastenough.js.python.runtime.errors import throw_range_error, throw_type_error
from fastenough.js.python.runtime.objects import JSObject

from .core import evaluate
from .expressions import evaluate_named, property_name, reference_of

__all__ = ["bind", "bind_parameters", "copy_data_properties"]


def bind(pattern: Any, value: Any, cx: Any, env: Any) -> Any:
    """Bind ``value`` to ``pattern``; a generator."""
    default = None
    if type(pattern) is nodes.AssignmentPattern:
        pattern, default = pattern.left, pattern.right
    reference = yield _target(pattern, cx, env)
    if default is not None and value is Undefined:
        value = yield _default(pattern, default, cx)
    yield _store(pattern, reference, value, cx, env)


def _target(target: Any, cx: Any, env: Any) -> Any:
    """The reference of a simple target, when it is assigned to."""
    kind = type(target)
    if kind is nodes.MemberExpression or (env is None and kind is nodes.Identifier):
        return (yield reference_of(target, cx))
    return None


def _default(target: Any, default: Any, cx: Any) -> Any:
    if type(target) is nodes.Identifier and not target.parens:
        value = evaluate_named(default, target.name, cx)
    else:
        value = evaluate(default, cx)
    if type(value) is GeneratorType:
        value = yield value
    return value


def _store(target: Any, reference: Any, value: Any, cx: Any, env: Any) -> Any:
    kind = type(target)
    if reference is not None:
        pending = reference.put(value, cx)
    elif kind is nodes.Identifier:
        pending = env.initialize_binding(target.name, value)
    elif kind is nodes.ObjectPattern:
        pending = _object_pattern(target, value, cx, env)
    elif kind is nodes.ArrayPattern:
        pending = _array_pattern(target, value, cx, env)
    else:
        pending = bind(target, value, cx, env)
    if pending is not None:
        yield pending


def copy_data_properties(target: JSObject, source: Any, excluded: Any) -> Any:
    """``CopyDataProperties`` (``sec-copydataproperties``); ``target`` is a
    new object.
    """
    if source is Undefined or source is Null:
        return
    source = conversions.to_object(source)
    keys = yield source.own_property_keys()
    for key in keys:
        if key in excluded:
            continue
        desc = yield source.get_own_property(key)
        if desc is not None and desc.enumerable:
            value = yield source.get(key, source)
            yield operations.create_data_property_or_throw(target, key, value)


def _object_pattern(pattern: Any, value: Any, cx: Any, env: Any) -> Any:
    if value is Undefined or value is Null:
        cx.node = pattern
        kind = "undefined" if value is Undefined else "null"
        raise throw_type_error(f"Cannot destructure '{kind}' as it is {kind}.")
    excluded: set[Any] = set()
    for prop in pattern.properties:
        if type(prop) is nodes.RestElement:
            argument = prop.argument
            reference = yield _target(argument, cx, env)
            rest = JSObject(cx.realm.intrinsics["%Object.prototype%"])
            yield copy_data_properties(rest, value, excluded)
            yield _store(argument, reference, rest, cx, env)
            return
        key = property_name(prop, cx)
        if type(key) is GeneratorType:
            key = yield key
        excluded.add(key)
        target, default = prop.value, None
        if type(target) is nodes.AssignmentPattern:
            target, default = target.left, target.right
        reference = yield _target(target, cx, env)
        element = yield operations.get_v(value, key)
        if default is not None and element is Undefined:
            element = yield _default(target, default, cx)
        yield _store(target, reference, element, cx, env)


def _array_pattern(pattern: Any, value: Any, cx: Any, env: Any) -> Any:
    record = yield operations.get_iterator(value)
    thrown = returning = None
    try:
        yield _array_elements(pattern.elements, record, cx, env)
    except JSThrow as error:
        thrown = error
    except GeneratorReturn as signal:  # ``return`` through a ``yield``
        returning = signal
    if not record.done:
        yield operations.iterator_close(record, thrown)
    if thrown is not None:
        raise thrown
    if returning is not None:
        raise returning


def _array_elements(elements: list[Any], record: Any, cx: Any, env: Any) -> Any:
    for element in elements:
        if element is None:
            if not record.done:
                yield operations.iterator_step(record)
            continue
        if type(element) is nodes.RestElement:
            argument = element.argument
            reference = yield _target(argument, cx, env)
            values = []
            while not record.done:
                item = yield operations.iterator_step_value(record)
                if item is None:
                    record.done = True
                    break
                if len(values) >= operations.MAX_ARGUMENTS * 16:
                    raise throw_range_error("Invalid array length")
                values.append(item)
            rest = operations.create_array_from_list(values, cx.realm)
            yield _store(argument, reference, rest, cx, env)
            continue
        target, default = element, None
        if type(target) is nodes.AssignmentPattern:
            target, default = target.left, target.right
        reference = yield _target(target, cx, env)
        item = None
        if not record.done:
            item = yield operations.iterator_step_value(record)
            if item is None:
                record.done = True
        if item is None:
            item = Undefined
        if default is not None and item is Undefined:
            item = yield _default(target, default, cx)
        yield _store(target, reference, item, cx, env)


def bind_parameters(params: list[Any], args: list[Any], cx: Any, env: Any) -> Any:
    """``IteratorBindingInitialization`` of formal parameters from the
    arguments, which are an iterator no script can see.
    """
    count = len(args)
    for index, param in enumerate(params):
        kind = type(param)
        if env is not None:
            # A name in the function's own record: binding it runs no JS.
            if kind is nodes.Identifier:
                value = args[index] if index < count else Undefined
                env.initialize_binding(param.name, value)
                continue
            if kind is nodes.AssignmentPattern:
                name = param.left
                if type(name) is nodes.Identifier:
                    value = args[index] if index < count else Undefined
                    if value is Undefined:
                        value = evaluate_named(param.right, name.name, cx)
                        if type(value) is GeneratorType:
                            value = yield value
                    env.initialize_binding(name.name, value)
                    continue
            elif kind is nodes.RestElement:
                name = param.argument
                if type(name) is nodes.Identifier:
                    rest = operations.create_array_from_list(args[index:], cx.realm)
                    env.initialize_binding(name.name, rest)
                    continue
        if kind is nodes.RestElement:
            argument = param.argument
            reference = yield _target(argument, cx, env)
            rest = operations.create_array_from_list(args[index:], cx.realm)
            yield _store(argument, reference, rest, cx, env)
        else:
            value = args[index] if index < count else Undefined
            yield bind(param, value, cx, env)
