"""``Error`` and the native errors (``sec-error-objects``), with V8's
``stack``, ``Error.captureStackTrace``, ``Error.prepareStackTrace`` and
CallSites.
"""

from __future__ import annotations

import re
from typing import Any

from fastenough.js.api.strings import from_code_units, to_code_units
from fastenough.js.api.values import BigInt, Null, Undefined
from fastenough.js.python.interpreter.classes import _ElementFunction
from fastenough.js.python.parser import nodes
from fastenough.js.python.runtime import conversions, operations
from fastenough.js.python.runtime.completion import JSThrow
from fastenough.js.python.runtime.descriptors import PropertyDescriptor
from fastenough.js.python.runtime.environments import FunctionEnvironment
from fastenough.js.python.runtime.error_stack import (
    KEY,
    StackRecord,
    define_stack,
    find_record,
    stack_property,
)
from fastenough.js.python.runtime.errors import throw_error, throw_type_error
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


class _CallSiteKey:
    __slots__ = ()


_CALLSITE_KEY = _CallSiteKey()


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


def _find_fn_env(function: Any, env: Any) -> Any:
    while env is not None and not (
        type(env) is FunctionEnvironment and env.function is function
    ):
        env = env.outer
    return env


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
    env = _find_fn_env(function, env)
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


def _frame_place(function: Any, script: Any, node: Any) -> str:
    url = to_code_units(script.url or "<anonymous>")
    if node is not None:
        line, column = _position(node, script.source)
        return f"{url}:{line}:{column + 1}"
    if function is None:  # a script, before its first noted node
        return f"{url}:1:1"
    return "<anonymous>"


def _frame_text(frame: tuple[Any, ...]) -> str:
    function, script, node, env = frame[:4]
    place = _frame_place(function, script, node)
    name = _frame_name(function, env)
    return f"{name} ({place})" if name else place


def format_frames(frames: tuple[Any, ...]) -> str:
    """The ``at`` lines of ``stack``, in code units."""
    return "".join(f"\n    at {_frame_text(frame)}" for frame in frames)


# CallSite objects (V8 stack trace API) --------------------------------


def _callsite_frame(this: Any, method_name: str) -> tuple[Any, ...]:
    if isinstance(this, JSObject):
        elements = this.private_elements
        if elements is not None:
            frame = elements.get(_CALLSITE_KEY)
            if frame is not None:
                return frame
    raise throw_type_error(
        f"Method CallSite.prototype.{method_name} called on incompatible receiver"
    )


def _callsite_file_name(frame: tuple[Any, ...]) -> Any:
    script = frame[1]
    if hasattr(script, "referrer") or not script.url:
        return Undefined
    return to_code_units(script.url)


def _callsite_line_col(frame: tuple[Any, ...]) -> tuple[Any, Any]:
    function, script, node = frame[:3]
    if node is not None:
        line, column = _position(node, script.source)
        return float(line), float(column + 1)
    if function is None:
        return 1.0, 1.0
    return Null, Null


def _callsite_function_name(frame: tuple[Any, ...]) -> Any:
    function, script = frame[:2]
    if function is None:
        return "eval" if hasattr(script, "referrer") else Null
    if isinstance(function, _ElementFunction):
        return Null
    name = _data(function, "name")
    return name if type(name) is str and name else Null


def _callsite_this(frame: tuple[Any, ...]) -> Any:
    function, script, _node, env, strict, _eval_caller = frame
    if strict:
        return Undefined
    if function is None:
        return script.realm.intrinsics["%GlobalEnv%"].global_this
    fenv = _find_fn_env(function, env)
    while fenv is not None:
        if fenv.this_status == "initialized":
            return fenv.this_value
        if fenv.this_status == "lexical":
            fenv = fenv.outer
            while fenv is not None and type(fenv) is not FunctionEnvironment:
                fenv = fenv.outer
            continue
        return Undefined
    return script.realm.intrinsics["%GlobalEnv%"].global_this


def _callsite_type_name(frame: tuple[Any, ...]) -> Any:
    function, _script, _node, env = frame[:4]
    if function is None or isinstance(function, _ElementFunction):
        return Null
    fenv = _find_fn_env(function, env)
    if (
        fenv is None
        or fenv.new_target is not Undefined
        or fenv.this_status != "initialized"
    ):
        return Null
    this = fenv.this_value
    if this is Undefined or this is Null or this is None:
        return Null
    if this is function.realm.intrinsics["%GlobalEnv%"].global_this:
        return Null
    return _type_name(this)


def _callsite_method_name(frame: tuple[Any, ...]) -> Any:
    function, _script, _node, env = frame[:4]
    if function is None or isinstance(function, _ElementFunction):
        return Null
    fenv = _find_fn_env(function, env)
    if (
        fenv is None
        or fenv.new_target is not Undefined
        or fenv.this_status != "initialized"
    ):
        return Null
    this = fenv.this_value
    if not isinstance(this, JSObject) or isinstance(this, ProxyObject):
        return Null
    raw_name = _data(function, "name")
    candidate = None
    if type(raw_name) is str and raw_name:
        if raw_name.startswith(("get ", "set ")):
            candidate = raw_name[4:]
        else:
            candidate = raw_name
    obj: Any = this
    while isinstance(obj, JSObject) and not isinstance(obj, ProxyObject):
        if candidate is not None:
            prop = obj.properties.get(candidate)
            if prop is not None:
                if prop.is_accessor():
                    if prop.get is function or prop.set is function:
                        return candidate
                elif prop.value is function:
                    return candidate
        for key, prop in obj.properties.items():
            if not isinstance(key, str):
                continue
            if prop.is_accessor():
                if prop.get is function or prop.set is function:
                    return key
            elif prop.value is function:
                return key
        obj = obj.prototype
    return Null


def _callsite_is_toplevel(frame: tuple[Any, ...]) -> bool:
    function, _script, _node, env = frame[:4]
    if function is None:
        return True
    fenv = _find_fn_env(function, env)
    if fenv is None:
        return True
    if fenv.new_target is not Undefined:
        return False
    if fenv.this_status != "initialized":
        return True
    this = fenv.this_value
    if this is Undefined or this is Null or this is None:
        return True
    return this is function.realm.intrinsics["%GlobalEnv%"].global_this


def _callsite_is_constructor(frame: tuple[Any, ...]) -> bool:
    function, _script, _node, env = frame[:4]
    if function is None:
        return False
    fenv = _find_fn_env(function, env)
    return fenv is not None and fenv.new_target is not Undefined


def _callsite_eval_origin(frame: tuple[Any, ...]) -> Any:
    script = frame[1]
    if not hasattr(script, "referrer"):
        return Undefined
    caller = frame[5]
    if caller is None:
        return "eval at <anonymous>"
    c_fn, c_script, c_node, c_env = caller
    name = _frame_name(c_fn, c_env) or "<anonymous>"
    place = _frame_place(c_fn, c_script, c_node)
    return f"eval at {name} ({place})"


def _callsite_script_hash(frame: tuple[Any, ...]) -> str:
    source = from_code_units(frame[1].source)
    import hashlib  # only for getScriptHash: OpenSSL is slow to load

    return hashlib.sha256(source.encode("utf-8", "replace")).hexdigest()


def _install_callsite_prototype(realm: Any) -> JSObject:
    prototype = JSObject(realm.intrinsics["%Object.prototype%"])
    realm.intrinsics["%CallSite.prototype%"] = prototype

    # As V8's: a constructor whose prototype is the CallSites' (so they
    # inspect as ``CallSite {}``) and that no script can call.
    def _forbidden(this: Any, args: list[Any], new_target: Any) -> Any:
        raise throw_error("Error", "Not supported")

    ctor = create_builtin_function(
        _forbidden, 0, "CallSite", realm=realm, constructor=True
    )
    ctor.properties["prototype"] = PropertyDescriptor(prototype, False, False, False)
    prototype.define_hidden("constructor", ctor)

    def _wrap(name: str, fn: Any) -> None:
        def behaviour(this: Any, args: list[Any], new_target: Any) -> Any:
            return fn(_callsite_frame(this, name))

        method(realm, prototype, name, behaviour, 0)

    _wrap("getFileName", _callsite_file_name)
    _wrap("getLineNumber", lambda f: _callsite_line_col(f)[0])
    _wrap("getColumnNumber", lambda f: _callsite_line_col(f)[1])
    _wrap("getFunctionName", _callsite_function_name)
    _wrap(
        "getFunction",
        lambda f: Undefined if f[4] or f[0] is None else f[0],
    )
    _wrap("getThis", _callsite_this)
    _wrap("getTypeName", _callsite_type_name)
    _wrap("getMethodName", _callsite_method_name)
    _wrap("isNative", lambda _f: False)
    _wrap("isToplevel", _callsite_is_toplevel)
    _wrap("isEval", lambda f: hasattr(f[1], "referrer"))
    _wrap("isConstructor", _callsite_is_constructor)
    _wrap("isAsync", lambda _f: False)
    _wrap("isPromiseAll", lambda _f: False)
    _wrap("getPromiseIndex", lambda _f: Null)
    _wrap("getScriptNameOrSourceURL", _callsite_file_name)
    _wrap("getEvalOrigin", _callsite_eval_origin)
    _wrap("getScriptHash", _callsite_script_hash)
    _wrap("toString", _frame_text)
    return prototype


def _build_call_sites(realm: Any, frames: tuple[Any, ...]) -> Any:
    proto = realm.intrinsics["%CallSite.prototype%"]
    items: list[Any] = []
    for frame in frames:
        site = JSObject(proto)
        site.private_elements = {_CALLSITE_KEY: frame}
        items.append(site)
    return operations.create_array_from_list(items)


def _prepare_stack_trace(realm: Any) -> Any:
    """``Error.prepareStackTrace``, read without running JS."""
    error = realm.intrinsics.get("%Error%")
    prop = None if error is None else error.properties.get("prepareStackTrace")
    if prop is None or prop.is_accessor():
        return None
    value = prop.value
    return value if isinstance(value, JSObject) and value.call is not None else None


def stack_get(this: Any, args: list[Any], new_target: Any) -> Any:
    """The getter of ``stack``: runs ``Error.prepareStackTrace`` or formats
    the default string on first read.
    """
    record = find_record(this) if isinstance(this, JSObject) else None
    if record is None:
        return Undefined
    if record.text is None:
        frames = record.frames
        realm = record.realm
        prepare_fn = (
            None if record.preparing or realm is None else _prepare_stack_trace(realm)
        )
        if prepare_fn is not None:
            call_sites = _build_call_sites(realm, frames)
            holder = record.holder
            record.preparing = True
            try:
                prepared = yield operations.call(
                    prepare_fn, Undefined, [holder, call_sites]
                )
            except JSThrow:
                record.preparing = False
                raise
            record.preparing = False
            if record.text is None:
                record.text = prepared
                record.frames = record.holder = None
        else:
            header = yield error_to_string(record.holder, [], Undefined)
            if record.text is None:  # the header's getters may have read it
                text = header + format_frames(frames)
                if record.preparing:
                    return text
                record.text = text
                record.frames = record.holder = None
    return record.text


def stack_set(this: Any, args: list[Any], new_target: Any) -> Any:
    """The setter of ``stack``: the value it gives from then on."""
    if isinstance(this, JSObject):
        elements = this.private_elements
        if elements is None:
            elements = this.private_elements = {}
        elements[KEY] = StackRecord(None, None, None, arg(args, 0))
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
    _install_callsite_prototype(realm)
    method(realm, error, "captureStackTrace", capture_stack_trace, 2)
    error.properties["stackTraceLimit"] = PropertyDescriptor(10.0, True, True, True)
    error.properties["prepareStackTrace"] = PropertyDescriptor(
        Undefined, True, False, True
    )
