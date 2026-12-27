"""Binding values to identifiers and patterns, in declarations, parameters,
``catch`` clauses, loop heads and assignments.
"""

from __future__ import annotations

from types import GeneratorType
from typing import Any

from fastenough.js.api.values import Undefined
from fastenough.js.python.parser import nodes
from fastenough.js.python.runtime import operations

from .core import evaluate
from .expressions import evaluate_named, reference_of
from .references import put_binding, resolve

__all__ = ["bind", "bind_parameters"]


def bind(pattern: Any, value: Any, cx: Any, env: Any) -> Any:
    """Bind ``value`` to ``pattern``: initialize bindings of ``env``, or
    ``PutValue`` when ``env`` is ``None`` (``var`` and assignment).
    """
    kind = type(pattern)
    if kind is nodes.Identifier:
        name = pattern.name
        if env is None:
            target = resolve(name, cx)
            if type(target) is GeneratorType:
                target = yield target
            pending = put_binding(target, name, value, cx)
        else:
            pending = env.initialize_binding(name, value)
        if pending is not None:
            yield pending
    elif kind is nodes.MemberExpression:
        reference = yield reference_of(pattern, cx)
        pending = reference.put(value, cx)
        if pending is not None:
            yield pending
    elif kind is nodes.AssignmentPattern:
        target = pattern.left
        if value is Undefined:
            name = target.name if type(target) is nodes.Identifier else None
            if name is None or target.parens:
                value = evaluate(pattern.right, cx)
            else:
                value = evaluate_named(pattern.right, name, cx)
            if type(value) is GeneratorType:
                value = yield value
        yield bind(target, value, cx, env)
    else:
        raise NotImplementedError("destructuring")


def bind_parameters(params: list[Any], args: list[Any], cx: Any, env: Any) -> Any:
    """``IteratorBindingInitialization`` of formal parameters from the
    arguments, which are an iterator no script can see.
    """
    count = len(args)
    for index, param in enumerate(params):
        if type(param) is nodes.RestElement:
            rest = operations.create_array_from_list(args[index:], cx.realm)
            yield bind(param.argument, rest, cx, env)
        else:
            value = args[index] if index < count else Undefined
            yield bind(param, value, cx, env)
