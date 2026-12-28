"""``Error`` and the native errors (``sec-error-objects``), with V8's
``stack`` and ``Error.captureStackTrace``.
"""

from __future__ import annotations

import re
from typing import Any

from fastenough.js.api.strings import to_code_units
from fastenough.js.api.values import BigInt, Null, Undefined
from fastenough.js.python.interpreter.classes import _ElementFunction
from fastenough.js.python.parser import nodes
from fastenough.js.python.runtime import conversions, operations
from fastenough.js.python.runtime.descriptors import PropertyDescriptor
from fastenough.js.python.runtime.environments import FunctionEnvironment
from fastenough.js.python.runtime.error_stack import (
    KEY,
    StackRecord,
    define_stack,
    find_record,
    stack_property,
)
from fastenough.js.python.runtime.errors import throw_type_error
from fastenough.js.python.runtime.functions import (
    active_function,
    arg,
    create_builtin_function,
)
from fastenough.js.python.runtime.objects import ErrorObject, JSObject
from fastenough.js.python.runtime.proxy import ProxyObject
from fastenough.js.python.runtime.symbols import Symbol

from ._install import constructor, method

NATIVE_ERRORS = (
    "EvalError",
    "RangeError",
    "ReferenceError",
    "SyntaxError",
    "TypeError",
    "URIError",
)


def install_error_cause(obj: Any, options: Any) -> Any:
    """``InstallErrorCause`` (``sec-installerrorcause``)."""
    if isinstance(options, JSObject) and (yield options.has_property("cause")):
        cause = yield operations.get(options, "cause")
        yield operations.create_non_enumerable_data_property_or_throw(
            obj, "cause", cause
        )


def _create(new_target: Any, message: Any, options: Any, name: str) -> Any:
    if new_target is Undefined:
        new_target = active_function()
    error = yield operations.ordinary_create_from_constructor(
        new_target, f"%{name}.prototype%", ErrorObject
    )
    # V8 leaves out every frame down to the constructor the program called
    # (a subclass's included), so the first line is where ``new`` is.
    realm = active_function().realm
    if define_stack(error, realm, skip_until=new_target) is not None:
        error.properties["stack"] = stack_property(realm)
    if message is not Undefined:
        error.define_hidden("message", (yield conversions.to_string(message)))
    yield install_error_cause(error, options)
    return error


def _error_behaviour(name: str) -> Any:
    def behaviour(this: Any, args: list[Any], new_target: Any) -> Any:
        return _create(new_target, arg(args, 0), arg(args, 1), name)

    return behaviour


def aggregate_error(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-aggregate-error``."""
    error = yield _create(new_target, arg(args, 1), arg(args, 2), "AggregateError")
    record = yield operations.get_iterator(arg(args, 0))
    errors = yield operations.iterator_to_list(record)
    desc = PropertyDescriptor(
        operations.create_array_from_list(errors), True, False, True
    )
    yield operations.define_property_or_throw(error, "errors", desc)
    return error


def error_to_string(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-error.prototype.tostring``."""
    if not isinstance(this, JSObject):
        raise throw_type_error("Error.prototype.toString called on non-object")
    name = yield operations.get(this, "name")
    name = "Error" if name is Undefined else (yield conversions.to_string(name))
    message = yield operations.get(this, "message")
    message = "" if message is Undefined else (yield conversions.to_string(message))
    if not name:
        return message
    if not message:
        return name
    return f"{name}: {message}"


_LINE_END = re.compile("\r\n|[\n\r\u2028\u2029]")


def _data(obj: Any, key: str) -> Any:
    """The data property ``key`` of ``obj`` or of its prototypes, without
    running JS; ``None`` when there is none.
    """
    while isinstance(obj, JSObject) and not isinstance(obj, ProxyObject):
        prop = obj.properties.get(key)
        if prop is not None:
            return None if prop.is_accessor() else prop.value
        obj = obj.prototype
    return None


def _primitive_type(value: Any) -> str | None:
    if type(value) is bool:
        return "Boolean"
    if type(value) is BigInt:
        return "BigInt"
    if type(value) is str:
        return "String"
    if type(value) in (float, int):
        return "Number"
    return "Symbol" if type(value) is Symbol else None


def _type_name(this: Any) -> str:
    """V8's type name of a method's receiver (``Foo`` of ``Foo.bar``)."""
    found = _primitive_type(this)
    if found is not None:
        return found
    if this.call is not None:  # a static method: the class's own name
        prop = this.properties.get("name")
        name = None if prop is None or prop.is_accessor() else prop.value
    else:
        maker = _data(this, "constructor")
        name = _data(maker, "name") if isinstance(maker, JSObject) else None
    return name if type(name) is str and name else "Object"


def _frame_name(function: Any, env: Any) -> str:
    """What a frame calls its function, in code units; ``""`` for none."""
    if function is None:
        return ""
    if isinstance(function, _ElementFunction):  # a class field or static block
        if getattr(function.node, "static", True):
            return "<static_initializer>"
        return "<instance_members_initializer>"
    name = _data(function, "name")
    name = name if type(name) is str else ""
    while env is not None and not (
        type(env) is FunctionEnvironment and env.function is function
    ):
        env = env.outer
    if env is None:
        return name
    if env.new_target is not Undefined:
        return f"new {name or '<anonymous>'}"
    if env.this_status != "initialized":
        return name
    this = env.this_value
    if this is Undefined or this is Null or this is None:
        return name
    if this is function.realm.intrinsics["%GlobalEnv%"].global_this:
        return name
    # V8 writes accessors, private and symbol-named methods without a type.
    if name.startswith(("get ", "set ", "#", "[")):
        return name
    return f"{_type_name(this)}.{name or '<anonymous>'}"


def _position(node: Any, source: str) -> tuple[int, int]:
    """Where V8 puts a frame stopped at ``node`` (line, column from 0): at the
    name of a property read or method call, at the ``(`` of a call of
    anything that is not a name, otherwise at the start.
    """
    if type(node) is nodes.CallExpression:
        callee = node.callee
        kind = type(callee)
        if kind is nodes.MemberExpression and not callee.computed:
            if type(callee.property) is not nodes.PrivateIdentifier:
                return callee.property.loc.start
        elif kind is nodes.Identifier or kind is nodes.Super:
            return node.loc.start
        return _paren(source, callee.loc.end) or node.loc.start
    if type(node) is nodes.MemberExpression and not node.computed:
        return node.property.loc.start
    return node.loc.start


def _paren(source: str, after: tuple[int, int]) -> tuple[int, int] | None:
    """The first ``(`` at or after a position, on its line."""
    line, column = after
    lines = _LINE_END.split(source, line)
    if len(lines) < line:
        return None
    found = lines[line - 1].find("(", column)
    return None if found < 0 else (line, found)


def format_frames(frames: tuple[Any, ...]) -> str:
    """The ``at`` lines of ``stack``, in code units."""
    lines = []
    for function, script, node, env in frames:
        url = to_code_units(script.url or "<anonymous>")
        if node is not None:
            line, column = _position(node, script.source)
            place = f"{url}:{line}:{column + 1}"
        elif function is None:  # a script, before its first noted node
            place = f"{url}:1:1"
        else:
            place = "<anonymous>"
        name = _frame_name(function, env)
        lines.append(f"\n    at {name} ({place})" if name else f"\n    at {place}")
    return "".join(lines)


def stack_get(this: Any, args: list[Any], new_target: Any) -> Any:
    """The getter of ``stack``: the header as it is on the first read."""
    record = find_record(this) if isinstance(this, JSObject) else None
    if record is None:
        return Undefined
    if record.text is None:
        frames = record.frames
        header = yield error_to_string(record.holder, [], Undefined)
        if record.text is None:  # the header's getters may have read it
            record.text = header + format_frames(frames)
            record.frames = record.holder = None
    return record.text


def stack_set(this: Any, args: list[Any], new_target: Any) -> Any:
    """The setter of ``stack``: the value it gives from then on."""
    if isinstance(this, JSObject):
        elements = this.private_elements
        if elements is None:
            elements = this.private_elements = {}
        elements[KEY] = StackRecord(None, None, arg(args, 0))
    return Undefined


def capture_stack_trace(this: Any, args: list[Any], new_target: Any) -> Any:
    """``Error.captureStackTrace(object, constructorOpt)``."""
    target = arg(args, 0)
    if not isinstance(target, JSObject) or isinstance(target, ProxyObject):
        raise throw_type_error("invalid_argument")
    skip = arg(args, 1)
    skip = skip if isinstance(skip, JSObject) and skip.call is not None else None
    realm = active_function().realm
    if not target.extensible and "stack" not in target.properties:
        raise throw_type_error("Cannot define property stack, object is not extensible")
    define_stack(target, realm, skip_until=skip)
    yield operations.define_property_or_throw(target, "stack", stack_property(realm))
    return Undefined


def _add(
    realm: Any,
    name: str,
    parent: Any,
    parent_prototype: Any,
    behaviour: Any = None,
    length: int = 1,
) -> Any:
    prototype = JSObject(parent_prototype)
    realm.intrinsics[f"%{name}.prototype%"] = prototype
    prototype.define_hidden("name", name)
    prototype.define_hidden("message", "")
    return constructor(
        realm,
        name,
        behaviour or _error_behaviour(name),
        length,
        prototype,
        parent=parent,
    )


def install(realm: Any) -> None:
    object_prototype = realm.intrinsics["%Object.prototype%"]
    error = _add(realm, "Error", None, object_prototype)
    error_prototype = realm.intrinsics["%Error.prototype%"]
    for name in NATIVE_ERRORS:
        _add(realm, name, error, error_prototype)
    _add(realm, "AggregateError", error, error_prototype, aggregate_error, 2)
    method(realm, error_prototype, "toString", error_to_string, 0)
    for name, behaviour in (("Getter", stack_get), ("Setter", stack_set)):
        realm.intrinsics[f"%ErrorStack{name}%"] = create_builtin_function(
            behaviour, 0 if behaviour is stack_get else 1, "", realm=realm
        )
    method(realm, error, "captureStackTrace", capture_stack_trace, 2)
    error.properties["stackTraceLimit"] = PropertyDescriptor(10.0, True, True, True)
