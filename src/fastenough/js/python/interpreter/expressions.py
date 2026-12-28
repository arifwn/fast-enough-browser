"""Evaluation of expressions (ECMA-262 13).

A plain function here may only evaluate *leaf* nodes (literals, identifiers
and ``this``), which never evaluate another node: anything deeper is left to
a generator, so that no chain of operators or member accesses nests on the
Python stack.
"""

from __future__ import annotations

from types import GeneratorType
from typing import Any

from fastenough.js.api.strings import to_code_units
from fastenough.js.api.values import BigInt, Null, Undefined
from fastenough.js.python.parser import nodes
from fastenough.js.python.runtime import (
    bigints,
    conversions,
    numbers,
    operations,
)
from fastenough.js.python.runtime.descriptors import PropertyDescriptor
from fastenough.js.python.runtime.errors import (
    throw_reference_error,
    throw_syntax_error,
    throw_type_error,
)
from fastenough.js.python.runtime.exotics import ArrayObject
from fastenough.js.python.runtime.objects import JSObject
from fastenough.js.python.runtime.private import private_get, private_has
from fastenough.js.python.runtime.symbols import Symbol

from .core import EVAL, evaluate, literal_value
from .functions import (
    define_method_function,
    instantiate_function,
    is_anonymous_function_definition,
)
from .operators import BINARY
from .references import (
    ENV,
    Reference,
    get_binding,
    get_value,
    identifier,
    key_text,
    member_reference,
    put_binding,
    resolve,
    this_environment,
)

__all__ = ["NAMED", "SHORT", "evaluate_arguments", "evaluate_named"]


class _Short:
    """What an optional chain that stopped short gives, up to its
    ``ChainExpression``.
    """


SHORT = _Short()

#: Nodes whose evaluation evaluates no other node.
LEAVES = frozenset({nodes.Identifier, nodes.Literal, nodes.ThisExpression})

#: Class -> ``NamedEvaluation`` of an anonymous definition of that class.
NAMED: dict[type, Any] = {}


def _named_function(node: Any, name: Any, cx: Any) -> Any:
    function = instantiate_function(node, cx, cx.lexical_environment)
    # The name may be a symbol, so it is set afterwards.
    from fastenough.js.python.runtime.functions import set_function_name

    set_function_name(function, name)
    return function


NAMED[nodes.FunctionExpression] = _named_function
NAMED[nodes.ArrowFunctionExpression] = _named_function


def evaluate_named(node: Any, name: Any, cx: Any) -> Any:
    """``NamedEvaluation`` if ``node`` is an anonymous function or class, else
    plain evaluation; a value or a generator.
    """
    if is_anonymous_function_definition(node):
        return NAMED[type(node)](node, name, cx)
    return evaluate(node, cx)


# Primary expressions


def _literal(node: Any, cx: Any) -> Any:
    if node.regex is None:
        return literal_value(node)
    return _regexp(node, cx)


def _regexp(node: Any, cx: Any) -> Any:
    """``sec-regular-expression-literals-runtime-semantics-evaluation``."""
    constructor = cx.realm.intrinsics.get("%RegExp%")
    if constructor is None:
        raise NotImplementedError("RegExp")
    pattern = node.regex["pattern"]
    flags = node.regex["flags"]
    return operations.construct(constructor, [pattern, flags])


def _this(node: Any, cx: Any) -> Any:
    cx.node = node
    return this_environment(cx).get_this_binding()


def _array(node: Any, cx: Any) -> Any:
    """``sec-array-initializer-runtime-semantics-evaluation``."""
    array = ArrayObject(cx.realm.intrinsics["%Array.prototype%"])
    properties = array.properties
    index = 0
    for element in node.elements:
        if element is not None:
            if type(element) is nodes.SpreadElement:
                from .iteration import spread_into_array

                index = yield spread_into_array(element, array, index, cx)
                continue
            value = evaluate(element, cx)
            if type(value) is GeneratorType:
                value = yield value
            properties[str(index)] = PropertyDescriptor(value, True, True, True)
        index += 1
    # A new array nothing has seen: its length can be written directly.
    if index > 0xFFFFFFFF:
        raise throw_syntax_error("Too many elements")
    properties["length"].value = float(index)
    return array


def property_name(prop: Any, cx: Any) -> Any:
    """The property key of a ``Property``, method or field: a key, or a
    generator for a computed one.
    """
    key = prop.key
    if prop.computed:
        return _computed_key(key, cx)
    if type(key) is nodes.Identifier:
        return key.name
    value = key.value
    if type(value) is str:
        return value
    if type(value) is float:
        return numbers.number_to_string(value)
    return bigints.bigint_to_string(BigInt(value))


def _computed_key(node: Any, cx: Any) -> Any:
    value = evaluate(node, cx)
    if type(value) is GeneratorType:
        value = yield value
    return (yield conversions.to_property_key(value))


def _object(node: Any, cx: Any) -> Any:
    """``sec-object-initializer-runtime-semantics-evaluation``."""
    obj = JSObject(cx.realm.intrinsics["%Object.prototype%"])
    for prop in node.properties:
        if type(prop) is nodes.SpreadElement:
            from .iteration import spread_into_object

            yield spread_into_object(prop, obj, cx)
            continue
        key = property_name(prop, cx)
        if type(key) is GeneratorType:
            key = yield key
        value_node = prop.value
        if prop.kind != "init":
            function = define_method_function(value_node, cx, obj, key, prop.kind)
            desc = PropertyDescriptor(enumerable=True, configurable=True)
            setattr(desc, prop.kind, function)
            yield operations.define_property_or_throw(obj, key, desc)
            continue
        if prop.method:
            value = define_method_function(value_node, cx, obj, key)
        elif (
            key == "__proto__"
            and not prop.computed
            and not prop.shorthand
        ):  # fmt: skip
            value = evaluate(value_node, cx)
            if type(value) is GeneratorType:
                value = yield value
            if isinstance(value, JSObject) or value is Null:
                yield obj.set_prototype_of(value)
            continue
        else:
            value = evaluate_named(value_node, key, cx)
            if type(value) is GeneratorType:
                value = yield value
        yield obj.define_own_property(key, PropertyDescriptor(value, True, True, True))
    return obj


def _sequence(node: Any, cx: Any) -> Any:
    value: Any = Undefined
    for expression in node.expressions:
        value = evaluate(expression, cx)
        if type(value) is GeneratorType:
            value = yield value
    return value


def _conditional(node: Any, cx: Any) -> Any:
    test = evaluate(node.test, cx)
    if type(test) is GeneratorType:
        test = yield test
    branch = node.consequent if conversions.to_boolean(test) else node.alternate
    value = evaluate(branch, cx)
    if type(value) is GeneratorType:
        value = yield value
    return value


# Member access and calls


def _member(node: Any, cx: Any) -> Any:
    target = node.object
    if type(target) not in LEAVES:
        if type(target) is nodes.Super:
            return _super_member(node, cx)
        return _member_of(node, None, cx)
    base = evaluate(target, cx)
    if type(base) is GeneratorType:
        return _member_of(node, base, cx)
    prop = node.property
    if node.optional and (base is Undefined or base is Null):
        return SHORT
    if not node.computed and type(prop) is nodes.Identifier:
        cx.node = node
        return get_value(base, prop.name, cx)
    return _member_of(node, None, cx, base)


def _member_of(node: Any, pending: Any, cx: Any, base: Any = None) -> Any:
    if base is None:
        if pending is None:
            pending = evaluate(node.object, cx)
        base = pending
        if type(base) is GeneratorType:
            base = yield base
    if base is SHORT:
        return SHORT
    if node.optional and (base is Undefined or base is Null):
        return SHORT
    prop = node.property
    if node.computed:
        key = evaluate(prop, cx)
        if type(key) is GeneratorType:
            key = yield key
    else:
        key = prop.name
    cx.node = node
    if type(prop) is nodes.PrivateIdentifier:
        value = private_get(base, cx.private_environment.resolve(key))
    else:
        value = get_value(base, key, cx)
    if type(value) is GeneratorType:
        value = yield value
    return value


def _super_member(node: Any, cx: Any) -> Any:
    reference = yield member_reference(node, cx)
    return (yield reference.get(cx))


def _chain(node: Any, cx: Any) -> Any:
    value = evaluate(node.expression, cx)
    if type(value) is GeneratorType:
        value = yield value
    return Undefined if value is SHORT else value


def evaluate_arguments(arguments: list[Any], cx: Any) -> Any:
    """``ArgumentListEvaluation`` (``sec-runtime-semantics-argumentlistevaluation``)."""
    values: list[Any] = []
    for argument in arguments:
        if type(argument) is nodes.SpreadElement:
            from .iteration import spread_into_list

            yield spread_into_list(argument, values, cx)
            continue
        value = evaluate(argument, cx)
        if type(value) is GeneratorType:
            value = yield value
        values.append(value)
    return values


def describe(node: Any) -> str:
    """Roughly the text of a callee, for ``x is not a function``."""
    parts: list[str] = []
    while True:
        kind = type(node)
        if kind is nodes.MemberExpression:
            prop = node.property
            if not node.computed:
                hash_ = "#" if type(prop) is nodes.PrivateIdentifier else ""
                parts.append(f".{hash_}{_text(prop.name)}")
            elif type(prop) is nodes.Literal and prop.regex is None:
                parts.append(f"[{prop.raw and _text(prop.raw)}]")
            else:
                parts.append("[...]")
            node = node.object
        elif kind is nodes.CallExpression:
            parts.append("(...)")
            node = node.callee
        else:
            break
    if kind is nodes.Identifier:
        parts.append(_text(node.name))
    elif kind is nodes.ThisExpression:
        parts.append("this")
    elif kind is nodes.Super:
        parts.append("super")
    elif kind is nodes.Literal:
        parts.append(_text(node.raw))
    else:
        parts.append("(intermediate value)")
    return "".join(reversed(parts))


def _text(units: str) -> str:
    from fastenough.js.api.strings import from_code_units

    return from_code_units(units)


def evaluate_callee(node: Any, cx: Any) -> Any:
    """The function a call or tag names and the ``this`` value it gets, as a
    pair; ``SHORT`` when an optional chain stopped.
    """
    parenthesized = type(node) is nodes.ChainExpression
    if parenthesized:  # ``(a?.b)()`` keeps ``a`` as ``this``.
        node = node.expression
    kind = type(node)
    if kind is nodes.MemberExpression:
        if type(node.object) is nodes.Super:
            reference = yield member_reference(node, cx)
            return (yield reference.get(cx)), reference.this
        base = evaluate(node.object, cx)
        if type(base) is GeneratorType:
            base = yield base
        if base is not SHORT and not (
            node.optional and (base is Undefined or base is Null)
        ):
            prop = node.property
            if node.computed:
                key = evaluate(prop, cx)
                if type(key) is GeneratorType:
                    key = yield key
            else:
                key = prop.name
            cx.node = node
            if type(prop) is nodes.PrivateIdentifier:
                function = private_get(base, cx.private_environment.resolve(key))
            else:
                function = get_value(base, key, cx)
            if type(function) is GeneratorType:
                function = yield function
            return function, base
        return (Undefined, Undefined) if parenthesized else SHORT
    if kind is nodes.Identifier:
        env = resolve(node.name, cx)
        if type(env) is GeneratorType:
            env = yield env
        cx.node = node
        if env is None:
            raise throw_reference_error(f"{_text(node.name)} is not defined")
        function = env.get_binding_value(node.name, cx.strict)
        if type(function) is GeneratorType:
            function = yield function
        return function, env.with_base_object()
    function = evaluate(node, cx)
    if type(function) is GeneratorType:
        function = yield function
    if function is SHORT:
        return (Undefined, Undefined) if parenthesized else SHORT
    return function, Undefined


def _call(node: Any, cx: Any) -> Any:
    """``sec-function-calls-runtime-semantics-evaluation``."""
    callee = node.callee
    if type(callee) is nodes.Super:
        from .classes import super_call

        return (yield super_call(node, cx))
    pair = yield evaluate_callee(callee, cx)
    if pair is SHORT:
        return SHORT
    function, this = pair
    if node.optional and (function is Undefined or function is Null):
        return SHORT
    if node.arguments:
        args = yield evaluate_arguments(node.arguments, cx)
    else:
        args = []
    cx.node = node
    if not (isinstance(function, JSObject) and function.call is not None):
        raise throw_type_error(f"{describe(callee)} is not a function")
    if (
        type(callee) is nodes.Identifier
        and callee.name == "eval"
        and not node.optional
        and function is cx.realm.intrinsics.get("%eval%")
    ):
        from fastenough.js.python.builtins.global_eval import direct_eval

        return (yield direct_eval(args, cx))
    return (yield function.call(this, args))


def _new(node: Any, cx: Any) -> Any:
    """``EvaluateNew`` (``sec-evaluatenew``)."""
    constructor = evaluate(node.callee, cx)
    if type(constructor) is GeneratorType:
        constructor = yield constructor
    if node.arguments:
        args = yield evaluate_arguments(node.arguments, cx)
    else:
        args = []
    cx.node = node
    if not (isinstance(constructor, JSObject) and constructor.construct is not None):
        raise throw_type_error(f"{describe(node.callee)} is not a constructor")
    return (yield constructor.construct(args, constructor))


def _meta_property(node: Any, cx: Any) -> Any:
    if node.meta.name == to_code_units("new"):
        return this_environment(cx).new_target
    from .modules import import_meta  # the module imports this one

    return import_meta(cx)


# Unary and update operators


def _typeof_name(value: Any) -> str:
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


def _unary(node: Any, cx: Any) -> Any:
    operator = node.operator
    if operator == "delete":
        return _delete(node, cx)
    argument = node.argument
    if type(argument) in LEAVES:
        if operator == "typeof" and type(argument) is nodes.Identifier:
            return _typeof_identifier(argument, cx)
        value = evaluate(argument, cx)
        if type(value) is not GeneratorType:
            return _apply_unary(operator, value)
        return _unary_of(operator, value, cx, argument)
    return _unary_of(operator, None, cx, argument)


def _unary_of(operator: str, value: Any, cx: Any, argument: Any) -> Any:
    if value is None:
        value = evaluate(argument, cx)
    if type(value) is GeneratorType:
        value = yield value
    result = _apply_unary(operator, value)
    if type(result) is GeneratorType:
        result = yield result
    return result


def _apply_unary(operator: str, value: Any) -> Any:
    if operator == "!":
        return not conversions.to_boolean(value)
    if operator == "typeof":
        return _typeof_name(value)
    if operator == "void":
        return Undefined
    if operator == "+":
        return value if type(value) is float else conversions.to_number(value)
    if type(value) is float:
        if operator == "-":
            return numbers.unary_minus(value)
        return numbers.bitwise_not(value)
    return _negate(operator, value)


def _negate(operator: str, value: Any) -> Any:
    value = yield conversions.to_numeric(value)
    if type(value) is BigInt:
        if operator == "-":
            return bigints.unary_minus(value)
        return bigints.bitwise_not(value)
    if operator == "-":
        return numbers.unary_minus(value)
    return numbers.bitwise_not(value)


def _typeof_identifier(node: Any, cx: Any) -> Any:
    env = resolve(node.name, cx)
    if type(env) is GeneratorType:
        return _typeof_resolved(node, env, cx)
    if env is None:
        return "undefined"
    value = env.get_binding_value(node.name, cx.strict)
    if type(value) is GeneratorType:
        return _typeof_value(value)
    return _typeof_name(value)


def _typeof_value(pending: Any) -> Any:
    return _typeof_name((yield pending))


def _typeof_resolved(node: Any, pending: Any, cx: Any) -> Any:
    env = yield pending
    if env is None:
        return "undefined"
    value = env.get_binding_value(node.name, cx.strict)
    if type(value) is GeneratorType:
        value = yield value
    return _typeof_name(value)


def _delete(node: Any, cx: Any) -> Any:
    """``sec-delete-operator-runtime-semantics-evaluation``."""
    target = node.argument
    chain = type(target) is nodes.ChainExpression
    if chain:
        target = target.expression
    kind = type(target)
    if kind is nodes.Identifier:
        env = resolve(target.name, cx)
        if type(env) is GeneratorType:
            env = yield env
        if env is None:
            return True
        result = env.delete_binding(target.name)
        if type(result) is GeneratorType:
            result = yield result
        return result
    if kind is not nodes.MemberExpression:
        value = evaluate(target, cx)
        if type(value) is GeneratorType:
            yield value
        return True
    if type(target.object) is nodes.Super:
        yield member_reference(target, cx)
        raise throw_reference_error("Unsupported reference to 'super'")
    base = evaluate(target.object, cx)
    if type(base) is GeneratorType:
        base = yield base
    if base is SHORT or (target.optional and (base is Undefined or base is Null)):
        return True
    if target.computed:
        key = evaluate(target.property, cx)
        if type(key) is GeneratorType:
            key = yield key
    else:
        key = target.property.name
    cx.node = node
    if base is Undefined or base is Null:
        raise throw_type_error(
            f"Cannot convert undefined or null to object ('{key_text(key)}')"
        )
    obj = conversions.to_object(base)
    key = yield conversions.to_property_key(key)
    deleted = yield obj.delete(key)
    if not deleted and cx.strict:
        raise throw_type_error(f"Cannot delete property '{key_text(key)}'")
    return deleted


def reference_of(node: Any, cx: Any) -> Any:
    """The Reference of a simple assignment target; a generator."""
    if type(node) is nodes.Identifier:
        env = resolve(node.name, cx)
        if type(env) is GeneratorType:
            env = yield env
        return Reference(ENV, env, node.name)
    if type(node) is nodes.MemberExpression:
        return (yield member_reference(node, cx))
    # Annex B: ``f() = 1`` is a ReferenceError after the call.
    value = evaluate(node, cx)
    if type(value) is GeneratorType:
        yield value
    raise throw_reference_error("Invalid left-hand side in assignment")


def _update(node: Any, cx: Any) -> Any:
    target = node.argument
    delta = 1.0 if node.operator == "++" else -1.0
    if type(target) is nodes.Identifier:
        env = resolve(target.name, cx)
        if env is not None and type(env) is not GeneratorType and not env.runs_js:
            # A mutable declarative binding holding a number: nothing to run.
            binding = env.bindings[target.name]
            value = binding.value
            if type(value) is float and binding.mutable:
                binding.value = value + delta
                return value + delta if node.prefix else value
    return _update_reference(node, target, delta, cx)


def _update_reference(node: Any, target: Any, delta: float, cx: Any) -> Any:
    reference = yield reference_of(target, cx)
    cx.node = node
    old = reference.get(cx)
    if type(old) is GeneratorType:
        old = yield old
    old = yield conversions.to_numeric(old)
    if type(old) is BigInt:
        new: Any = bigints.add(old, BigInt(int(delta)))
    else:
        new = old + delta
    pending = reference.put(new, cx)
    if pending is not None:
        yield pending
    return new if node.prefix else old


# Binary, logical and assignment operators


def _binary(node: Any, cx: Any) -> Any:
    left = node.left
    if type(left) not in LEAVES:
        return _binary_both(node, cx)
    value = evaluate(left, cx)
    if type(value) is GeneratorType:
        return _binary_after_left(node, value, cx)
    right = node.right
    if type(right) in LEAVES:
        other = evaluate(right, cx)
        if type(other) is not GeneratorType:
            return BINARY[node.operator](value, other)
        return _binary_after_right(node, value, other)
    return _binary_right(node, value, cx)


def _binary_both(node: Any, cx: Any) -> Any:
    if node.left.__class__ is nodes.PrivateIdentifier:  # ``#x in obj``
        obj = evaluate(node.right, cx)
        if type(obj) is GeneratorType:
            obj = yield obj
        if not isinstance(obj, JSObject):
            raise throw_type_error("Cannot use 'in' operator on a non-object")
        return private_has(obj, cx.private_environment.resolve(node.left.name))
    left = evaluate(node.left, cx)
    if type(left) is GeneratorType:
        left = yield left
    right = evaluate(node.right, cx)
    if type(right) is GeneratorType:
        right = yield right
    result = BINARY[node.operator](left, right)
    if type(result) is GeneratorType:
        result = yield result
    return result


def _binary_after_left(node: Any, pending: Any, cx: Any) -> Any:
    left = yield pending
    right = evaluate(node.right, cx)
    if type(right) is GeneratorType:
        right = yield right
    result = BINARY[node.operator](left, right)
    if type(result) is GeneratorType:
        result = yield result
    return result


def _binary_right(node: Any, left: Any, cx: Any) -> Any:
    right = evaluate(node.right, cx)
    if type(right) is GeneratorType:
        right = yield right
    result = BINARY[node.operator](left, right)
    if type(result) is GeneratorType:
        result = yield result
    return result


def _binary_after_right(node: Any, left: Any, pending: Any) -> Any:
    right = yield pending
    result = BINARY[node.operator](left, right)
    if type(result) is GeneratorType:
        result = yield result
    return result


def _short_circuits(operator: str, value: Any) -> bool:
    if operator == "&&":
        return not conversions.to_boolean(value)
    if operator == "||":
        return conversions.to_boolean(value)
    return not (value is Undefined or value is Null)  # ??


def _logical(node: Any, cx: Any) -> Any:
    value = evaluate(node.left, cx)
    if type(value) is GeneratorType:
        value = yield value
    if _short_circuits(node.operator, value):
        return value
    value = evaluate(node.right, cx)
    if type(value) is GeneratorType:
        value = yield value
    return value


def _assignment(node: Any, cx: Any) -> Any:
    """``sec-assignment-operators-runtime-semantics-evaluation``."""
    left = node.left
    if type(left) in (nodes.ObjectPattern, nodes.ArrayPattern):
        return _destructuring_assignment(node, cx)
    return _assign(node, cx)


def _destructuring_assignment(node: Any, cx: Any) -> Any:
    from .patterns import bind

    value = evaluate(node.right, cx)
    if type(value) is GeneratorType:
        value = yield value
    yield bind(node.left, value, cx, None)
    return value


def _assign(node: Any, cx: Any) -> Any:
    operator = node.operator
    left = node.left
    right = node.right
    if type(left) is nodes.Identifier:
        env = resolve(left.name, cx)
        if type(env) is GeneratorType:
            env = yield env
        reference = None
    else:
        reference = yield reference_of(left, cx)
    if operator == "=":
        if reference is None and not left.parens:
            value = evaluate_named(right, left.name, cx)
        else:
            value = evaluate(right, cx)
        if type(value) is GeneratorType:
            value = yield value
    else:
        cx.node = node
        if reference is None:
            old = get_binding(env, left.name, cx)
        else:
            old = reference.get(cx)
        if type(old) is GeneratorType:
            old = yield old
        operator = operator[:-1]
        if operator in ("&&", "||", "??"):
            if _short_circuits(operator, old):
                return old
            if reference is None and not left.parens:
                value = evaluate_named(right, left.name, cx)
            else:
                value = evaluate(right, cx)
            if type(value) is GeneratorType:
                value = yield value
        else:
            other = evaluate(right, cx)
            if type(other) is GeneratorType:
                other = yield other
            cx.node = node
            value = BINARY[operator](old, other)
            if type(value) is GeneratorType:
                value = yield value
    cx.node = node
    if reference is None:
        pending = put_binding(env, left.name, value, cx)
    else:
        pending = reference.put(value, cx)
    if pending is not None:
        yield pending
    return value


def _template(node: Any, cx: Any) -> Any:
    from .iteration import template_literal

    return template_literal(node, cx)


def _tagged_template(node: Any, cx: Any) -> Any:
    from .iteration import tagged_template

    return tagged_template(node, cx)


def _await(node: Any, cx: Any) -> Any:
    raise NotImplementedError("async functions")


def _yield(node: Any, cx: Any) -> Any:
    raise NotImplementedError("generators")


def _import(node: Any, cx: Any) -> Any:
    raise NotImplementedError("modules")


EVAL.update(
    {
        nodes.Identifier: identifier,
        nodes.Literal: _literal,
        nodes.ThisExpression: _this,
        nodes.ArrayExpression: _array,
        nodes.ObjectExpression: _object,
        nodes.SequenceExpression: _sequence,
        nodes.ConditionalExpression: _conditional,
        nodes.MemberExpression: _member,
        nodes.ChainExpression: _chain,
        nodes.CallExpression: _call,
        nodes.NewExpression: _new,
        nodes.MetaProperty: _meta_property,
        nodes.UnaryExpression: _unary,
        nodes.UpdateExpression: _update,
        nodes.BinaryExpression: _binary,
        nodes.LogicalExpression: _logical,
        nodes.AssignmentExpression: _assignment,
        nodes.TemplateLiteral: _template,
        nodes.TaggedTemplateExpression: _tagged_template,
        nodes.AwaitExpression: _await,
        nodes.YieldExpression: _yield,
        nodes.ImportExpression: _import,
    }
)

__all__ += ["describe", "evaluate_callee", "property_name", "reference_of"]
